import os
import json
import time
import logging
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import pandas as pd
import numpy as np

BASE_URL = "https://fapi.bitunix.com"
TOKEN = os.getenv("TELEGRAM_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
STATE_FILE = "expansion_state.json"
HISTORY_FILE = "expansion_candidates.jsonl"
MAX_SYMBOLS = int(os.getenv("EXPANSION_MAX_SYMBOLS", "100"))
MIN_QUOTE_VOL = float(os.getenv("EXPANSION_MIN_QUOTE_VOL", "150000"))
MAX_WORKERS = 5
TIMEOUT = 15
COOLDOWN_HOURS = 6
MAX_ALERTS_TOTAL = 6
MAX_ALERTS_PER_SIDE = 3
DEFAULT_EXCLUDED_BASES = "XAU,XAG,PAXG,QQQ,SPY,INTC,NVDA,TSLA,AAPL,AMZN,META,MSFT,GOOGL,COIN,MSTR"
EXCLUDED_BASES = {x.strip().upper() for x in os.getenv("EXPANSION_EXCLUDED_BASES", DEFAULT_EXCLUDED_BASES).split(",") if x.strip()}

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
session = requests.Session()
session.headers.update({"User-Agent": "BitunixExpansionRadar/1.0"})


def api_get(path, params=None):
    for attempt in range(3):
        try:
            r = session.get(BASE_URL + path, params=params, timeout=TIMEOUT)
            r.raise_for_status()
            payload = r.json()
            if str(payload.get("code")) != "0":
                raise ValueError(payload.get("msg", "API error"))
            return payload.get("data")
        except Exception as exc:
            if attempt == 2:
                logging.warning("API %s failed: %s", path, exc)
                return None
            time.sleep(0.7 * (attempt + 1))


def telegram(text):
    if not TOKEN or not CHAT_ID:
        logging.error("Telegram secrets missing")
        return False
    try:
        r = session.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        return bool(r.json().get("ok"))
    except Exception as exc:
        logging.error("Telegram delivery failed: %s", exc)
        return False


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def append_history(row):
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def prune_history(days=30):
    """Remove candidate-history rows older than the retention window."""
    cutoff = time.time() - days * 86400
    if not os.path.exists(HISTORY_FILE):
        return
    kept = []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    created = row.get("created")
                    if created:
                        stamp = datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
                        if stamp >= cutoff:
                            kept.append(json.dumps(row, ensure_ascii=False))
                except (ValueError, TypeError, json.JSONDecodeError):
                    continue
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            if kept:
                f.write("\\n".join(kept) + "\\n")
    except OSError as exc:
        logging.warning("No se pudo depurar historial: %s", exc)


def market_universe():
    contracts = api_get("/api/v1/futures/market/trading_pairs")
    tickers = api_get("/api/v1/futures/market/tickers")
    if not isinstance(contracts, list) or not isinstance(tickers, list):
        return []
    contract_by_symbol = {
        x.get("symbol"): x for x in contracts
        if x.get("symbolStatus") == "OPEN"
        and str(x.get("quote", "")).upper() == "USDT"
    }
    rows = []
    excluded_count = 0
    for t in tickers:
        symbol = t.get("symbol")
        contract = contract_by_symbol.get(symbol)
        if not contract:
            continue
        base = str(contract.get("base") or "").upper()
        # Exclude tokenized equities, indices and precious-metal references from
        # this crypto-expansion radar; the blocklist is configurable per workflow.
        if not base or base in EXCLUDED_BASES:
            excluded_count += 1
            continue
        try:
            qv = float(t.get("quoteVol") or 0)
            price = float(t.get("lastPrice") or 0)
        except (TypeError, ValueError):
            continue
        if symbol and price > 0 and qv >= MIN_QUOTE_VOL:
            rows.append({"symbol": symbol, "base": base, "price": price, "quoteVol24": qv})
    logging.info("Excluidos por filtro de activos no cripto/lista: %d", excluded_count)
    rows.sort(key=lambda x: x["quoteVol24"], reverse=True)
    return rows[:MAX_SYMBOLS]


def candles(symbol, interval, limit=200):
    data = api_get("/api/v1/futures/market/kline", {
        "symbol": symbol, "interval": interval, "limit": limit, "type": "LAST_PRICE"
    })
    minimum = 35 if interval == "1w" else 70
    if not isinstance(data, list) or len(data) < minimum:
        return None
    df = pd.DataFrame(data)
    needed = ["open", "high", "low", "close", "quoteVol", "time"]
    if any(c not in df.columns for c in needed):
        return None
    for c in needed:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=needed).sort_values("time").drop_duplicates("time").reset_index(drop=True)
    # API returns closed candles only; explicitly exclude any still-forming interval defensively.
    durations = {"1h": 3600000, "4h": 14400000, "1d": 86400000, "1w": 604800000}
    now_ms = int(time.time() * 1000)
    duration = durations[interval]
    df = df[df["time"] + duration <= now_ms]
    if len(df) < minimum:
        return None
    return add_indicators(df)


def add_indicators(df):
    d = df.copy()
    d["ema12"] = d["close"].ewm(span=12, adjust=False).mean()
    d["ema26"] = d["close"].ewm(span=26, adjust=False).mean()
    d["macd"] = d["ema12"] - d["ema26"]
    d["macd_signal"] = d["macd"].ewm(span=9, adjust=False).mean()
    d["macd_hist"] = d["macd"] - d["macd_signal"]
    prev = d["close"].shift()
    tr = pd.concat([(d["high"] - d["low"]), (d["high"] - prev).abs(), (d["low"] - prev).abs()], axis=1).max(axis=1)
    d["atr"] = tr.rolling(14).mean()
    d["atr_pct"] = d["atr"] / d["close"].replace(0, np.nan) * 100
    d["vol_med20"] = d["quoteVol"].shift(1).rolling(20).median()
    d["vol_ratio"] = d["quoteVol"] / d["vol_med20"].replace(0, np.nan)
    return d.replace([np.inf, -np.inf], np.nan).dropna().reset_index(drop=True)


def macd_context(df):
    if df is None or len(df) < 5:
        return {"bias": "SIN DATOS", "improving": False, "hist": 0.0, "slope": 0.0, "available": False}
    h = df["macd_hist"].tail(5).to_numpy(dtype=float)
    if len(h) < 5:
        return {"bias": "NEUTRAL", "improving": False, "hist": 0.0, "slope": 0.0}
    slope = float(np.polyfit(np.arange(len(h)), h, 1)[0])
    hist = float(h[-1])
    bias = "ALCISTA" if hist > 0 else "BAJISTA" if hist < 0 else "NEUTRAL"
    # Improving means momentum is moving upward, including a bearish histogram contracting toward zero.
    return {"bias": bias, "improving": slope > 0, "hist": hist, "slope": slope, "available": True}


def pressure_proxy(df):
    # OHLCV candle-location proxy only; not real aggressor delta/CVD.
    d = df.tail(20).copy()
    rng = (d["high"] - d["low"]).replace(0, np.nan)
    body = (d["close"] - d["open"]) / rng
    close_loc = ((d["close"] - d["low"]) / rng) * 2 - 1
    force = (0.65 * body + 0.35 * close_loc).clip(-1, 1).fillna(0)
    weighted = force * d["quoteVol"]
    first = weighted.iloc[:10].sum()
    last = weighted.iloc[10:].sum()
    scale = max(float(d["quoteVol"].sum()), 1.0)
    change = float((last - first) / scale * 100)
    buy = float(weighted.clip(lower=0).sum())
    sell = float((-weighted.clip(upper=0)).sum())
    total = buy + sell
    buy_pct = 50.0 if total <= 0 else buy / total * 100
    sell_pct = 100.0 - buy_pct
    return {"buy": buy_pct, "sell": sell_pct, "change": change}


def defended_levels(df, side, window=40):
    base = df.tail(window)
    atr = float(base["atr"].iloc[-1])
    tol = max(atr * 0.35, float(base["close"].iloc[-1]) * 0.0015)
    lows = base["low"].to_numpy(dtype=float)
    highs = base["high"].to_numpy(dtype=float)
    closes = base["close"].to_numpy(dtype=float)
    if side == "LONG":
        # Cluster nearby swing lows; select the support zone with the most
        # separate candle tests, rather than assuming a quantile is a level.
        best_level, best_hits = 0.0, 0
        for candidate in lows:
            hits = np.where(np.abs(lows - candidate) <= tol)[0]
            defended_hits = [i for i in hits if closes[i] > candidate + tol * 0.10]
            if len(defended_hits) > best_hits:
                best_level, best_hits = float(candidate), len(defended_hits)
        return best_level, int(best_hits)
    best_level, best_hits = 0.0, 0
    for candidate in highs:
        hits = np.where(np.abs(highs - candidate) <= tol)[0]
        defended_hits = [i for i in hits if closes[i] < candidate - tol * 0.10]
        if len(defended_hits) > best_hits:
            best_level, best_hits = float(candidate), len(defended_hits)
    return best_level, int(best_hits)


def compression_metrics(df, window=24):
    if len(df) < window + 35:
        return None
    recent = df.tail(window)
    prior = df.iloc[-(window + 30):-window]
    close = float(recent["close"].iloc[-1])
    base_high = float(recent["high"].max())
    base_low = float(recent["low"].min())
    width_pct = (base_high - base_low) / close * 100
    recent_atr = float(recent["atr_pct"].median())
    prior_atr = float(prior["atr_pct"].median())
    atr_ratio = recent_atr / prior_atr if prior_atr > 0 else 1.0
    candle_body_pct = float(((recent["close"] - recent["open"]).abs() / recent["close"]).median() * 100)
    small_bodies = float((((recent["close"] - recent["open"]).abs() / (recent["high"] - recent["low"]).replace(0, np.nan)) < 0.45).mean())
    vol_recent = float(recent["quoteVol"].median())
    vol_prior = float(prior["quoteVol"].median())
    vol_contraction = vol_recent / vol_prior if vol_prior > 0 else 1.0
    return {
        "high": base_high, "low": base_low, "width_pct": width_pct,
        "atr_ratio": atr_ratio, "body_pct": candle_body_pct,
        "small_bodies": small_bodies, "vol_contraction": vol_contraction,
        "close": close, "atr": float(recent["atr"].iloc[-1]),
    }


def score_side(symbol, price, qv24, h1, h4, d1, w1, side):
    # Primary setup is the 4H/1H base; daily/weekly are context rather than rigid blockers.
    c4 = compression_metrics(h4, 24)
    c1 = compression_metrics(h1, 36)
    cd = compression_metrics(d1, 20)
    if not c4 or not c1 or not cd:
        return None

    pressure = pressure_proxy(h1)
    md = macd_context(d1)
    mw = macd_context(w1)
    level, defended = defended_levels(h4, side, 40)

    points = 0
    evidence = []
    # Multi-timeframe compression and volatility contraction.
    if c4["atr_ratio"] < 0.78:
        points += 14; evidence.append("ATR 4H en contracción")
    elif c4["atr_ratio"] < 0.90:
        points += 8; evidence.append("ATR 4H moderándose")
    if c1["atr_ratio"] < 0.82:
        points += 8; evidence.append("compresión 1H")
    if cd["atr_ratio"] < 0.85:
        points += 10; evidence.append("volatilidad diaria contraída")
    if cd["width_pct"] < 25:
        points += 6; evidence.append("base diaria de rango contenido")
    if cd["vol_contraction"] < 0.80:
        points += 4; evidence.append("actividad diaria enfriándose dentro de la base")
    if c4["width_pct"] < 12:
        points += 8; evidence.append("rango 4H estrecho")
    elif c4["width_pct"] < 20:
        points += 4
    if c4["vol_contraction"] < 0.75:
        points += 6; evidence.append("volumen contraído en la base")
    if c4["small_bodies"] > 0.55:
        points += 4; evidence.append("velas de cuerpo pequeño")
    # Repeated defense, with no claim that this proves institutional accumulation.
    if defended >= 4:
        points += 12; evidence.append(f"nivel defendido {defended} veces")
    elif defended >= 2:
        points += 7; evidence.append(f"nivel defendido {defended} veces")
    # Directional pressure transition.
    if side == "LONG":
        if pressure["buy"] >= 55: points += 8; evidence.append("presión compradora dominante")
        if pressure["change"] >= 2.5: points += 8; evidence.append("presión girando hacia compradores")
        if md["improving"]: points += 7; evidence.append("MACD diario mejorando")
        if md["bias"] == "ALCISTA": points += 4
        if mw["available"] and mw["improving"]: points += 6; evidence.append("MACD semanal mejorando")
        if mw["available"] and mw["bias"] == "ALCISTA": points += 4
        dist = max(0.0, (cd["high"] - price) / price * 100)
        near_edge = dist <= max(2.0, cd["atr"] / price * 100 * 1.5)
        if near_edge: points += 8; evidence.append("cerca de resistencia de la base")
        if price > c4["high"] * 1.025: points -= 12
    else:
        if pressure["sell"] >= 55: points += 8; evidence.append("presión vendedora dominante")
        if pressure["change"] <= -2.5: points += 8; evidence.append("presión girando hacia vendedores")
        if not md["improving"]: points += 7; evidence.append("MACD diario deteriorándose")
        if md["bias"] == "BAJISTA": points += 4
        if mw["available"] and not mw["improving"]: points += 6; evidence.append("MACD semanal deteriorándose")
        if mw["available"] and mw["bias"] == "BAJISTA": points += 4
        dist = max(0.0, (price - cd["low"]) / price * 100)
        near_edge = dist <= max(2.0, cd["atr"] / price * 100 * 1.5)
        if near_edge: points += 8; evidence.append("cerca de soporte de la base")
        if price < c4["low"] * 0.975: points -= 12
    # Prefer the base before breakout; do not score a mature vertical move as a pre-expansion.
    if c4["width_pct"] > 30: points -= 10
    if c4["vol_contraction"] > 1.8: points -= 5
    points = max(0, min(100, points))
    trigger = cd["high"] if side == "LONG" else cd["low"]
    distance = abs(trigger - price) / price * 100
    status = "PREEXPANSION" if points >= 68 and distance <= 3.5 else "BASE EN OBSERVACION"
    return {
        "symbol": symbol, "side": side, "score": points, "status": status,
        "price": price, "trigger": trigger, "distance_pct": distance,
        "support_resistance": level, "defended": defended,
        "range_pct": cd["width_pct"], "atr_ratio_4h": c4["atr_ratio"],
        "vol_contraction": c4["vol_contraction"], "pressure": pressure,
        "macd_daily": md, "macd_weekly": mw, "quoteVol24": qv24,
        "evidence": evidence, "candle_id": int(h4["time"].iloc[-1]),
        "created": datetime.now(timezone.utc).isoformat(),
    }


def analyze_symbol(item):
    symbol = item["symbol"]
    try:
        frames = {}
        for tf in ("1h", "4h", "1d", "1w"):
            frames[tf] = candles(symbol, tf, 200)
            if frames[tf] is None and tf == "1w":
                # New listings may not have enough weekly history; retain the candidate
                # with neutral weekly context instead of excluding it outright.
                frames[tf] = None
            elif frames[tf] is None:
                return []
        rows = []
        for side in ("LONG", "SHORT"):
            result = score_side(symbol, item["price"], item["quoteVol24"],
                                frames["1h"], frames["4h"], frames["1d"], frames["1w"], side)
            if result:
                rows.append(result)
        return rows
    except Exception as exc:
        logging.warning("Analysis failed %s: %s", symbol, exc)
        return []


def format_alert(s):
    color = "🟢" if s["side"] == "LONG" else "🔴"
    pressure = s["pressure"]
    md, mw = s["macd_daily"], s["macd_weekly"]
    evidence = "\n".join("• " + x for x in s["evidence"][:8]) or "• Evidencia técnica mixta"
    return (
        f"🚨 <b>RADAR DE EXPANSIONES · {s['score']}/100</b>\n"
        f"{color} <b>{s['symbol']} · {s['side']}</b>\n"
        f"<b>{s['status']}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Precio: <code>{s['price']:.8g}</code>\n"
        f"Nivel de activación: <code>{s['trigger']:.8g}</code> ({s['distance_pct']:.2f}%)\n"
        f"Nivel defendido: <code>{s['support_resistance']:.8g}</code> · {s['defended']} defensas estimadas\n"
        f"Compresión 4H: rango {s['range_pct']:.2f}% · ATR relativo {s['atr_ratio_4h']:.2f}x\n"
        f"Volumen de base: {s['vol_contraction']:.2f}x mediana previa\n"
        f"Presión OHLCV 1H: compra {pressure['buy']:.1f}% / venta {pressure['sell']:.1f}%\n"
        f"Cambio de presión: {pressure['change']:+.2f}\n"
        f"MACD diario: {md['bias']} · hist {md['hist']:.6g} · pendiente {md['slope']:.6g}\n"
        f"MACD semanal: {mw['bias']} · hist {mw['hist']:.6g} · pendiente {mw['slope']:.6g}\n"
        f"━━━━━━━━━━━━━━━━━━\n<b>POR QUÉ ESTÁ EN EL TOP</b>\n{evidence}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Volumen 24H: {s['quoteVol24']:,.0f} USDT\n"
        f"🕒 {datetime.now().strftime('%Y-%m-%d %H:%M UTC')}\n"
        f"<i>Radar anticipatorio, no entrada garantizada. Presión estimada desde OHLCV; no es delta/CVD real. Esperar confirmación y controlar riesgo.</i>"
    )


def select_alert_candidates(results, max_total=MAX_ALERTS_TOTAL, max_per_side=MAX_ALERTS_PER_SIDE):
    """Select a balanced shortlist, retaining only the strongest side per symbol."""
    best_by_symbol = {}
    for row in sorted(results, key=lambda x: x["score"], reverse=True):
        best_by_symbol.setdefault(row["symbol"], row)
    eligible = [
        row for row in best_by_symbol.values()
        if row["score"] >= 72 and row["status"] == "PREEXPANSION"
    ]
    selected = []
    counts = {"LONG": 0, "SHORT": 0}
    for side in ("LONG", "SHORT"):
        for row in eligible:
            if row["side"] == side and counts[side] < max_per_side:
                selected.append(row)
                counts[side] += 1
    selected.sort(key=lambda x: x["score"], reverse=True)
    return selected[:max_total]


def main():
    logging.info("Iniciando RADAR DE EXPANSIONES")
    if not TOKEN or not CHAT_ID:
        logging.error("Configura TELEGRAM_TOKEN y TELEGRAM_CHAT_ID")
        return
    universe = market_universe()
    logging.info("Universo líquido: %d símbolos", len(universe))
    if not universe:
        return
    state = load_state()
    prune_history(days=30)
    results = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(analyze_symbol, item) for item in universe]
        for future in as_completed(futures):
            results.extend(future.result())
    results.sort(key=lambda x: x["score"], reverse=True)
    # Log the full ranked board every run so later research can evaluate early candidates.
    for rank, row in enumerate(results[:25], 1):
        row["rank"] = rank
        append_history(row)
    # Balanced shortlist: up to 3 LONG and 3 SHORT, never duplicate one symbol
    # with contradictory directions in the same Telegram batch.
    sent = 0
    now = time.time()
    shortlist = select_alert_candidates(results)
    logging.info("Candidatas elegibles equilibradas: %d (LONG %d | SHORT %d)",
                 len(shortlist),
                 sum(1 for x in shortlist if x["side"] == "LONG"),
                 sum(1 for x in shortlist if x["side"] == "SHORT"))
    for row in shortlist:
        key = row["symbol"] + "_" + row["side"]
        previous = state.get(key, {})
        last_sent = float(previous.get("sent_at", 0))
        same_candle = previous.get("candle_id") == row["candle_id"]
        if same_candle or now - last_sent < COOLDOWN_HOURS * 3600:
            continue
        if telegram(format_alert(row)):
            state[key] = {"sent_at": now, "candle_id": row["candle_id"], "score": row["score"]}
            sent += 1
    save_state(state)
    logging.info("Fin: %d símbolos | %d setups | %d alertas Telegram", len(universe), len(results), sent)


if __name__ == "__main__":
    main()

import os
import json
import csv
import time
import logging
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import pandas as pd
import numpy as np
from pullback_strategy import analyze_15m_pullback
from hype_strategy import analyze_hype_base
from risk_management import build_risk_plan

BITUNIX_URL = "https://fapi.bitunix.com"
COINGECKO_URL = "https://api.coingecko.com/api/v3"
CG_API_KEY = os.getenv("COINGECKO_DEMO_API_KEY", "").strip()
TOP_N = 20
MIN_QUOTE_VOL = float(os.getenv("TRENDING_MIN_QUOTE_VOL", "150000"))
MAX_WORKERS = 5
TIMEOUT = 18
HISTORY_FILE = "expansion_candidates.jsonl"
STATE_FILE = "expansion_state.json"
REPORT_DIR = Path("reports")
STABLE_BASES = {
    "USDT", "USDC", "BUSD", "FDUSD", "TUSD", "USDE", "DAI", "USDD",
    "USDP", "PYUSD", "EUR", "EURC", "USTC", "UST", "FRAX", "LUSD"
}
SYNTHETIC_BASES = {
    "XAU", "XAG", "PAXG", "XAUT", "QQQ", "SPY", "DIA", "INTC",
    "NVDA", "TSLA", "AAPL", "AMZN", "META", "MSFT", "GOOGL",
    "COIN", "MSTR", "USO", "UNG"
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
http = requests.Session()
http.headers.update({"User-Agent": "Bitunix-Trending-Long-Radar/2.0", "accept": "application/json"})


def get_json(url, params=None, headers=None, retries=2):
    for attempt in range(retries + 1):
        try:
            response = http.get(url, params=params, headers=headers, timeout=TIMEOUT)
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            if attempt >= retries:
                logging.warning("GET %s falló: %s", url, exc)
                return None
            time.sleep(1.0 + attempt)


def bitunix_get(path, params=None):
    payload = get_json(BITUNIX_URL + path, params=params)
    if not isinstance(payload, dict) or str(payload.get("code")) != "0":
        return None
    return payload.get("data")


def fetch_coingecko_trending():
    headers = {}
    if CG_API_KEY:
        headers["x-cg-demo-api-key"] = CG_API_KEY
    payload = get_json(COINGECKO_URL + "/search/trending", headers=headers)
    if not isinstance(payload, dict):
        return [], "unavailable"
    rows = []
    for rank, entry in enumerate(payload.get("coins", []), 1):
        coin = entry.get("item") or {}
        symbol = str(coin.get("symbol") or "").upper()
        if not symbol:
            continue
        rows.append({
            "symbol": symbol,
            "coin_name": coin.get("name", ""),
            "coin_id": coin.get("id", ""),
            "cg_rank": rank,
            "market_cap_rank": coin.get("market_cap_rank"),
            "source": "CoinGecko Trending Search 24h",
        })
    return rows, "ok" if rows else "empty"


def percentile_map(rows, key):
    values = []
    for row in rows:
        try:
            values.append((row["symbol"], float(row.get(key) or 0)))
        except (TypeError, ValueError):
            values.append((row["symbol"], 0.0))
    ordered = sorted(values, key=lambda x: x[1])
    count = len(ordered)
    return {symbol: (100.0 if count <= 1 else i * 100.0 / (count - 1))
            for i, (symbol, _) in enumerate(ordered)}


def market_universe():
    contracts = bitunix_get("/api/v1/futures/market/trading_pairs")
    tickers = bitunix_get("/api/v1/futures/market/tickers")
    if not isinstance(contracts, list) or not isinstance(tickers, list):
        raise RuntimeError("Bitunix no devolvió contratos y tickers; no se puede formar el universo.")
    valid = {
        row.get("symbol"): row for row in contracts
        if row.get("symbol")
        and str(row.get("symbolStatus", "OPEN")).upper() == "OPEN"
        and str(row.get("quote", "")).upper() == "USDT"
    }
    rows = []
    for ticker in tickers:
        symbol = ticker.get("symbol")
        contract = valid.get(symbol)
        if not contract:
            continue
        base = str(contract.get("base") or "").upper()
        if not base or base in STABLE_BASES or base in SYNTHETIC_BASES:
            continue
        try:
            last = float(ticker.get("lastPrice") or ticker.get("last") or 0)
            open_24h = float(ticker.get("open") or 0)
            qv = float(ticker.get("quoteVol") or 0)
            high = float(ticker.get("high") or 0)
            low = float(ticker.get("low") or 0)
        except (TypeError, ValueError):
            continue
        if last <= 0 or open_24h <= 0 or qv < MIN_QUOTE_VOL:
            continue
        change = (last / open_24h - 1.0) * 100.0
        range_pct = ((high - low) / last * 100.0) if high > low else 0.0
        rows.append({
            "symbol": symbol, "base": base, "price": last, "open24h": open_24h,
            "quoteVol24": qv, "change24h_pct": change, "high24h": high,
            "low24h": low, "range24h_pct": range_pct,
        })
    if not rows:
        raise RuntimeError("No hay contratos cripto USDT que superen el volumen mínimo.")
    qv_pct = percentile_map(rows, "quoteVol24")
    change_pct = percentile_map(rows, "change24h_pct")
    range_pct = percentile_map(rows, "range24h_pct")
    for row in rows:
        row["liquidity_percentile"] = qv_pct[row["symbol"]]
        row["momentum_percentile"] = change_pct[row["symbol"]]
        row["range_percentile"] = range_pct[row["symbol"]]
        # Exchange activity/momentum are a fallback discovery source, not social popularity.
        row["bitunix_activity_score"] = (
            0.55 * row["liquidity_percentile"]
            + 0.30 * max(0.0, row["momentum_percentile"])
            + 0.15 * row["range_percentile"]
        )
    return rows


def select_trending_top20(universe, cg_rows, cg_status):
    by_base = {}
    for row in universe:
        by_base.setdefault(row["base"], []).append(row)
    for values in by_base.values():
        values.sort(key=lambda x: x["quoteVol24"], reverse=True)

    candidates = {}
    for cg in cg_rows:
        matches = by_base.get(cg["symbol"], [])
        if not matches:
            continue
        market = matches[0]
        item = dict(market)
        item.update({
            "coin_name": cg.get("coin_name") or market["base"],
            "coin_id": cg.get("coin_id", ""),
            "coingecko_rank": cg.get("cg_rank"),
            "market_cap_rank": cg.get("market_cap_rank"),
            "trend_source": cg.get("source"),
            "trend_source_status": cg_status,
            "attention_score": max(0.0, 100.0 - (cg["cg_rank"] - 1) * (100.0 / 14.0)),
            "discovery_type": "EXTERNAL_TRENDING",
        })
        candidates[item["symbol"]] = item

    # Fill coverage to 20 with strongest positive Bitunix activity/momentum candidates.
    # This fallback is explicitly labelled as exchange trending, never social trending.
    fallback = sorted(
        [x for x in universe if x["change24h_pct"] > 0],
        key=lambda x: x["bitunix_activity_score"], reverse=True
    )
    for market in fallback:
        if len(candidates) >= TOP_N:
            break
        if market["symbol"] in candidates:
            continue
        item = dict(market)
        item.update({
            "coin_name": market["base"], "coin_id": "",
            "coingecko_rank": None, "market_cap_rank": None,
            "trend_source": "Bitunix 24h activity + positive momentum",
            "trend_source_status": cg_status,
            "attention_score": None, "discovery_type": "BITUNIX_TRENDING_FALLBACK",
        })
        candidates[item["symbol"]] = item

    result = list(candidates.values())
    if not result:
        raise RuntimeError("No se pudo emparejar trending externo ni actividad de Bitunix con contratos USDT.")
    for row in result:
        if row["attention_score"] is None:
            row["trending_score"] = row["bitunix_activity_score"]
        else:
            row["trending_score"] = (
                0.60 * row["attention_score"] + 0.40 * row["bitunix_activity_score"]
            )
    result.sort(key=lambda x: x["trending_score"], reverse=True)
    selected = result[:TOP_N]
    for rank, row in enumerate(selected, 1):
        row["trending_rank"] = rank
    return selected


def candles(symbol, interval, limit=200):
    duration = {"15m": 900000, "1h": 3600000, "4h": 14400000,
                "1d": 86400000, "1w": 604800000}[interval]
    minimum_raw = {"15m": 65, "1h": 92, "4h": 90, "1d": 76, "1w": 35}[interval]
    now_ms = int(time.time() * 1000)
    # Bitunix usa endTime como límite exclusivo alineado a la apertura del intervalo.
    end_time = (now_ms // duration) * duration
    params = {"symbol": symbol, "interval": interval, "endTime": end_time,
              "limit": min(int(limit), 200), "type": "LAST_PRICE"}
    data = bitunix_get("/api/v1/futures/market/kline", params=params)
    if not isinstance(data, list) or len(data) < minimum_raw:
        # Fallback documentado por Bitunix: sin endTime devuelve las últimas velas cerradas.
        fallback_params = {k: v for k, v in params.items() if k != "endTime"}
        fallback = bitunix_get("/api/v1/futures/market/kline", params=fallback_params)
        if isinstance(fallback, list) and len(fallback) > (len(data) if isinstance(data, list) else 0):
            data = fallback
    if not isinstance(data, list):
        logging.warning("Kline %s %s: respuesta vacía o formato inesperado (%s)", symbol, interval, type(data).__name__)
        return None
    frame = pd.DataFrame(data)
    cols = ["open", "high", "low", "close", "quoteVol", "time"]
    missing_cols = [col for col in cols if col not in frame.columns]
    if missing_cols:
        logging.warning("Kline %s %s: faltan campos %s; recibidos %s", symbol, interval, missing_cols, list(frame.columns))
        return None
    for col in cols:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna(subset=cols).sort_values("time").drop_duplicates("time").reset_index(drop=True)
    frame = frame[frame["time"] + duration <= now_ms]
    if len(frame) < minimum_raw:
        logging.info("Kline %s %s: %d velas cerradas; mínimo operativo %d", symbol, interval, len(frame), minimum_raw)
        return None
    return add_indicators(frame)


def add_indicators(frame):
    d = frame.copy()
    d["ema12"] = d["close"].ewm(span=12, adjust=False).mean()
    d["ema26"] = d["close"].ewm(span=26, adjust=False).mean()
    d["macd"] = d["ema12"] - d["ema26"]
    d["macd_signal"] = d["macd"].ewm(span=9, adjust=False).mean()
    d["macd_hist"] = d["macd"] - d["macd_signal"]
    prev = d["close"].shift()
    tr = pd.concat([
        d["high"] - d["low"], (d["high"] - prev).abs(), (d["low"] - prev).abs()
    ], axis=1).max(axis=1)
    d["atr"] = tr.rolling(14).mean()
    d["atr_pct"] = d["atr"] / d["close"].replace(0, np.nan) * 100.0
    d["vol_median20"] = d["quoteVol"].shift(1).rolling(20).median()
    d["vol_ratio"] = d["quoteVol"] / d["vol_median20"].replace(0, np.nan)
    return d.replace([np.inf, -np.inf], np.nan).dropna().reset_index(drop=True)


def macd_context(frame):
    if frame is None or len(frame) < 5:
        return {"bias": "SIN DATOS", "improving": False, "hist": 0.0, "slope": 0.0, "available": False}
    hist = frame["macd_hist"].tail(5).to_numpy(dtype=float)
    slope = float(np.polyfit(np.arange(len(hist)), hist, 1)[0])
    last = float(hist[-1])
    return {
        "bias": "ALCISTA" if last > 0 else "BAJISTA" if last < 0 else "NEUTRAL",
        "improving": slope > 0, "hist": last, "slope": slope, "available": True,
    }


def pressure_proxy(frame):
    # OHLCV candle-location proxy; this is not aggressor delta or CVD.
    d = frame.tail(20).copy()
    rng = (d["high"] - d["low"]).replace(0, np.nan)
    body = (d["close"] - d["open"]) / rng
    close_loc = ((d["close"] - d["low"]) / rng) * 2.0 - 1.0
    force = (0.65 * body + 0.35 * close_loc).clip(-1, 1).fillna(0)
    weighted = force * d["quoteVol"]
    first = float(weighted.iloc[:10].sum())
    last = float(weighted.iloc[10:].sum())
    scale = max(float(d["quoteVol"].sum()), 1.0)
    buy = float(weighted.clip(lower=0).sum())
    sell = float((-weighted.clip(upper=0)).sum())
    total = buy + sell
    buy_pct = 50.0 if total <= 0 else buy / total * 100.0
    return {"buy_pct": buy_pct, "sell_pct": 100.0 - buy_pct,
            "change": (last - first) / scale * 100.0}


def compression_metrics(frame, window):
    if frame is None or len(frame) < window + 35:
        return None
    recent = frame.tail(window)
    prior = frame.iloc[-(window + 30):-window]
    close = float(recent["close"].iloc[-1])
    hi, lo = float(recent["high"].max()), float(recent["low"].min())
    recent_atr = float(recent["atr_pct"].median())
    prior_atr = float(prior["atr_pct"].median())
    vol_recent = float(recent["quoteVol"].median())
    vol_prior = float(prior["quoteVol"].median())
    candle_range = (recent["high"] - recent["low"]).replace(0, np.nan)
    small = ((recent["close"] - recent["open"]).abs() / candle_range).mean()
    return {
        "high": hi, "low": lo, "close": close,
        "width_pct": (hi - lo) / close * 100.0,
        "atr_ratio": recent_atr / prior_atr if prior_atr > 0 else 1.0,
        "vol_ratio": vol_recent / vol_prior if vol_prior > 0 else 1.0,
        "small_bodies": float(small) if pd.notna(small) else 0.0,
        "atr": float(recent["atr"].iloc[-1]),
    }


def support_tests(frame, current_price=None, window=40):
    base = frame.tail(window)
    atr = float(base["atr"].iloc[-1])
    price = float(current_price or base["close"].iloc[-1])
    tolerance = max(atr * 0.35, price * 0.0015)
    lows = base["low"].to_numpy(dtype=float)
    closes = base["close"].to_numpy(dtype=float)
    pivots = []
    # Count distinct local swing lows, not every candle sitting on the same level.
    for i in range(1, len(lows)-1):
        local = ((lows[i] <= lows[i-1] and lows[i] < lows[i+1])
                 or (lows[i] < lows[i-1] and lows[i] <= lows[i+1]))
        if local and lows[i] < price and lows[i] >= price * 0.80:
            if closes[i] > lows[i] + tolerance * 0.1 and (not pivots or i-pivots[-1] >= 3):
                pivots.append(i)
    if not pivots:
        return 0.0, 0
    groups = []
    for i in pivots:
        candidate = float(lows[i])
        hits = [j for j in pivots if abs(float(lows[j])-candidate) <= tolerance]
        if hits:
            groups.append((len(hits), -abs(price-candidate), candidate))
    if not groups:
        return 0.0, 0
    best = max(groups)
    return best[2], int(best[0])


def analyze_long(item):
    symbol = item["symbol"]
    try:
        frames = {tf: candles(symbol, tf, 200) for tf in ("15m", "1h", "4h", "1d", "1w")}
        m15, h1, h4, d1, w1 = frames["15m"], frames["1h"], frames["4h"], frames["1d"], frames["1w"]
        # 15m/1h/4h forman el núcleo de entrada. 1D/1W enriquecen contexto,
        # pero no bloquean automáticamente proyectos con historial más corto.
        missing = [tf for tf in ("15m", "1h", "4h") if frames[tf] is None]
        if missing:
            return {**item, "technical_score": 0, "status": "DATOS INSUFICIENTES",
                    "entry_action": "DATOS_INSUFICIENTES", "technical_evidence": [],
                    "technical_warning": "Faltan velas cerradas en: " + ", ".join(missing)}
        c1 = compression_metrics(h1, 36)
        c4 = compression_metrics(h4, 24)
        cd = compression_metrics(d1, 20) if d1 is not None else None
        if not c1 or not c4:
            return {**item, "technical_score": 0, "status": "DATOS INSUFICIENTES",
                    "entry_action": "DATOS_INSUFICIENTES", "technical_evidence": [],
                    "technical_warning": "Historial intradía insuficiente para medir estructura 1H/4H."}
        pressure = pressure_proxy(h1)
        pullback = analyze_15m_pullback(m15, price=float(item["price"]))
        hype = analyze_hype_base(h4, current_price=float(item["price"]))
        md, mw = macd_context(d1), macd_context(w1)
        price = float(item["price"])
        h1_ma20_series = h1.close.rolling(20).mean()
        h4_ma20_series = h4.close.rolling(20).mean()
        h1_ma20 = float(h1_ma20_series.iloc[-1])
        h4_ma20 = float(h4_ma20_series.iloc[-1])
        h1_ma20_prev = float(h1_ma20_series.iloc[-6])
        h4_ma20_prev = float(h4_ma20_series.iloc[-6])
        h1_ma20_slope_pct = (h1_ma20 / h1_ma20_prev - 1.0) * 100.0 if h1_ma20_prev else 0.0
        h4_ma20_slope_pct = (h4_ma20 / h4_ma20_prev - 1.0) * 100.0 if h4_ma20_prev else 0.0
        h1_trend_ok = float(h1.close.iloc[-1]) > h1_ma20 and h1_ma20_slope_pct > 0
        h4_structure_ok = float(h4.close.iloc[-1]) >= h4_ma20 * 0.985 and h4_ma20_slope_pct > -0.02
        support, tests = support_tests(h4, price)
        score, evidence, warnings = 0, [], []
        if hype["hype_stage"] == "RETEST_BASE_DEFENDIDA":
            score += 18; evidence.append("Ruptura con volumen y retesteo de base defendida durante varias velas 4H")
        elif hype["hype_stage"] == "BASE_DEFENDIDA_ESPERAR_RECLAIM":
            score += 10; evidence.append("Base de varios días defendida; esperar recuperación de la ruptura")
        elif hype["hype_stage"] == "BASE_DEFENDIDA_PREBREAKOUT":
            score += 9; evidence.append("Base de varios días con mínimos defendidos; vigilar ruptura")
        elif hype["hype_stage"] == "RUPTURA_ESPERAR_RETEST":
            score += 5; evidence.append("Ruptura con volumen detectada; no perseguir, esperar retesteo")
        elif hype["hype_stage"] == "RUPTURA_FALLIDA_BASE_PERDIDA":
            score -= 20; warnings.append("Ruptura fallida: perdió el mínimo de la base defendida")
        if pullback["stage"] == "DESPERTANDO":
            score += 12; evidence.append("Inicio de impulso alcista detectado en 15m")
        elif pullback["stage"] == "PRIMER_RETROCESO":
            score += 18; evidence.append("Primer retroceso hacia MA20 con recuperación/confirmación")
        elif pullback["stage"] == "CONTINUACION":
            score += 7; evidence.append("Continuación alcista con medias alineadas en 15m")
        elif pullback["stage"] == "RIESGO_CAMBIO_TENDENCIA":
            score -= 18; warnings.append("MA20 perdida y estructura 15m deteriorada")

        if c4["atr_ratio"] < 0.78:
            score += 14; evidence.append("ATR 4H en contracción")
        elif c4["atr_ratio"] < 0.90:
            score += 8; evidence.append("ATR 4H moderándose")
        if c1["atr_ratio"] < 0.82:
            score += 8; evidence.append("Compresión 1H")
        if cd:
            if cd["atr_ratio"] < 0.85:
                score += 10; evidence.append("Volatilidad diaria contraída")
            if cd["width_pct"] < 25:
                score += 6; evidence.append("Rango diario contenido")
        else:
            warnings.append("Sin histórico diario suficiente; contexto 1D limitado")
        if c4["width_pct"] < 12:
            score += 8; evidence.append("Rango 4H estrecho")
        elif c4["width_pct"] < 20:
            score += 4
        if c4["vol_ratio"] < 0.75:
            score += 6; evidence.append("Volumen contraído en la base")
        if c4["small_bodies"] > 0.55:
            score += 4; evidence.append("Velas 4H de cuerpo pequeño")
        if tests >= 4:
            score += 12; evidence.append(f"Soporte probado/rechazado {tests} veces")
        elif tests >= 2:
            score += 7; evidence.append(f"Soporte probado/rechazado {tests} veces")
        if pressure["buy_pct"] >= 55:
            score += 8; evidence.append("Presión compradora estimada dominante")
        if pressure["change"] >= 2.5:
            score += 8; evidence.append("Presión estimada girando al alza")
        if md["improving"]:
            score += 7; evidence.append("MACD diario mejorando")
        if md["bias"] == "ALCISTA":
            score += 4
        if mw["available"] and mw["improving"]:
            score += 6; evidence.append("MACD semanal mejorando")
        if mw["available"] and mw["bias"] == "ALCISTA":
            score += 4
        # Distancia al máximo de la ventana diaria de compresión (20 velas), no al máximo de 24h.
        distance_20d_high = max(0.0, (cd["high"] - price) / price * 100.0) if cd else None
        distance_24h_high = max(0.0, (float(item["high24h"]) - price) / price * 100.0) if item.get("high24h") and price > 0 else None
        last_close_15m = float(m15["close"].iloc[-1])
        price_vs_last_closed_15m_pct = abs(price / last_close_15m - 1.0) * 100.0 if last_close_15m > 0 else None
        atr15_pct = float(m15["atr_pct"].iloc[-1])
        max_price_gap_pct = max(15.0, atr15_pct * 5.0)
        price_data_misaligned = bool(price_vs_last_closed_15m_pct is not None and price_vs_last_closed_15m_pct > max_price_gap_pct)
        if distance_20d_high is not None and distance_20d_high <= max(2.0, cd["atr"] / price * 150.0):
            score += 8; evidence.append("Precio próximo al techo de la ventana de compresión diaria")
        if price_data_misaligned:
            score -= 20
            warnings.append(f"Precio actual separado {price_vs_last_closed_15m_pct:.1f}% del último cierre 15m; revisar desfase/dato anómalo")
        if price > c4["high"] * 1.025:
            score -= 12; warnings.append("Precio ya se alejó de la base 4H")
        if item["change24h_pct"] > 25:
            score -= 15; warnings.append("Subida 24h muy extendida: riesgo de FOMO tardío")
        if item["change24h_pct"] < 0:
            score -= 8; warnings.append("Rendimiento 24h negativo")
        if item["range24h_pct"] > 45:
            score -= 6; warnings.append("Rango 24h extremo: volatilidad elevada")
        if c4["width_pct"] > 30:
            score -= 10; warnings.append("Base 4H demasiado amplia")
        score = max(0, min(100, int(round(score))))
        if price_data_misaligned:
            status = "DATOS DESALINEADOS"
        elif (score >= 70 and hype.get("hype_stage") == "BASE_DEFENDIDA_PREBREAKOUT"
              and (distance_20d_high is None or distance_20d_high <= 3.5)
              and item["change24h_pct"] <= 25):
            status = "PREEXPANSION"
        elif item["change24h_pct"] > 25:
            status = "EXTENDIDA"
        elif score >= 55:
            status = "VIGILAR"
        else:
            status = "OBSERVACION"

        # Separar puntuación técnica de una decisión práctica de entrada.
        entry_action = "VIGILAR"
        entry_reason = "Esperar una señal más clara en 4H y 15m."
        hype_stage = hype.get("hype_stage")
        pullback_stage = pullback.get("stage")
        ma20_distance = pullback.get("distance_to_ma20_pct")
        if hype_stage == "RUPTURA_FALLIDA_BASE_PERDIDA":
            entry_action, entry_reason = "DESCARTAR_BASE_PERDIDA", hype.get("hype_reason", "")
        elif item["change24h_pct"] > 35 or item["range24h_pct"] > 65:
            entry_action, entry_reason = "NO_PERSEGUIR_FOMO", "Movimiento demasiado extendido/volátil para una entrada temprana."
        elif hype_stage == "BASE_DEFENDIDA_PREBREAKOUT":
            entry_action, entry_reason = "VIGILAR_RUPTURA", hype.get("hype_reason", "")
        elif hype_stage == "BASE_DEFENDIDA_ESPERAR_RECLAIM":
            entry_action, entry_reason = "ESPERAR_RECLAIM_BASE", hype.get("hype_reason", "")
        elif hype_stage in ("RUPTURA_ESPERAR_RETEST", "RUPTURA_EN_OBSERVACION"):
            entry_action, entry_reason = "ESPERAR_RETEST_4H", hype.get("hype_reason", "")
        elif hype_stage == "RETEST_BASE_DEFENDIDA":
            if (hype.get("hype_confirmed") and pullback.get("confirmed")
                    and pullback_stage in ("PRIMER_RETROCESO", "CONTINUACION")
                    and ma20_distance is not None and abs(ma20_distance) <= 1.5
                    and h1_trend_ok and h4_structure_ok):
                entry_action, entry_reason = "CANDIDATA_ENTRADA_REVISION", (
                    "Retesteo 4H defendido + recuperación 15m cercana a MA20; revisar precio en vivo y stop."
                )
            else:
                entry_action, entry_reason = "ESPERAR_APOYO_MA20", (
                    "La base ya se defendió; esperar apoyo/recuperación de MA20 en 15m y sesgo 1H/4H favorable."
                )
        elif pullback_stage in ("EXTENDIDA_ESPERAR_MA20", "PRIMER_RETROCESO_EXTENDIDO",
                                "RUPTURA_EXTENDIDA_ESPERAR_RETEST"):
            entry_action, entry_reason = "NO_PERSEGUIR_ESPERAR_MA20", pullback.get("reason", "")
        elif pullback_stage == "RIESGO_CAMBIO_TENDENCIA":
            entry_action, entry_reason = "DESCARTAR_ESTRUCTURA", pullback.get("reason", "")
        elif pullback_stage == "PERDIDA_MA20_ESPERAR_RECUPERACION":
            entry_action, entry_reason = "ESPERAR_RECUPERACION_MA20", pullback.get("reason", "")
        elif pullback.get("confirmed"):
            entry_action, entry_reason = "ESPERAR_VALIDACION_BASE_4H", (
                "El patrón 15m es favorable, pero falta validar la base/ruptura 4H."
            )
        if price_data_misaligned:
            entry_action, entry_reason = "DATOS_DESALINEADOS_NO_ENTRAR", (
                "El precio actual se aleja demasiado del último cierre 15m; esperar velas nuevas y verificar el contrato."
            )
        risk_plan = build_risk_plan(
            entry_price=price, support_4h=support,
            base_low_4h=hype.get("base_low"),
            atr_4h=float(h4["atr"].iloc[-1]),
            technical_score=score,
            hype_confirmed=hype.get("hype_confirmed", False),
            pullback_confirmed=pullback.get("confirmed", False),
            h1_trend_ok=h1_trend_ok, h4_structure_ok=h4_structure_ok,
            entry_reviewable=(entry_action == "CANDIDATA_ENTRADA_REVISION"),
            max_risk_usdt=10.0,
        )
        return {
            **item, **risk_plan, "technical_score": score, "status": status,
            "entry_action": entry_action, "entry_reason": entry_reason,
            "daily_context_available": bool(cd), "weekly_context_available": bool(mw["available"]),
            "change_1h_pct": ((float(h1.close.iloc[-1]) / float(h1.close.iloc[-2]) - 1.0) * 100.0) if len(h1) > 1 else None,
            "change_4h_pct": ((float(h4.close.iloc[-1]) / float(h4.close.iloc[-2]) - 1.0) * 100.0) if len(h4) > 1 else None,
            "ma20_1h": h1_ma20, "ma20_slope_1h_pct": h1_ma20_slope_pct,
            "ma20_4h": h4_ma20, "ma20_slope_4h_pct": h4_ma20_slope_pct,
            "h1_trend_ok": bool(h1_trend_ok), "h4_structure_ok": bool(h4_structure_ok),
            "support_4h": support, "support_tests": tests,
            "hype_stage": hype.get("hype_stage"), "hype_reason": hype.get("hype_reason"),
            "base_hold_days_4h": hype.get("base_hold_days"), "base_floor_close_breach_4h": hype.get("base_floor_close_breach"),
            "base_sweep_wick_4h": hype.get("base_sweep_wick"), "breakout_close_location_4h": hype.get("breakout_close_location"),
            "breakout_body_ratio_4h": hype.get("breakout_body_ratio"),
            "hype_confirmed": hype.get("hype_confirmed"), "base_high_4h": hype.get("base_high"),
            "base_low_4h": hype.get("base_low"), "base_width_pct_4h": hype.get("base_width_pct"),
            "breakout_volume_ratio_4h": hype.get("breakout_volume_ratio"),
            "base_support_tests_4h": hype.get("base_support_tests"),
            "base_hold_bars_4h": hype.get("base_hold_bars"),
            "base_hold_low_4h": hype.get("base_hold_low"),
            "base_retested_4h": hype.get("base_retested"),
            "base_reclaimed_4h": hype.get("base_reclaimed"),
            "distance_to_base_high_pct_4h": hype.get("distance_to_base_high_pct"),
            "ma5_15m": pullback.get("ma5"), "ma10_15m": pullback.get("ma10"),
            "ma20_15m": pullback.get("ma20"), "ma20_slope_pct_15m": pullback.get("ma20_slope_pct"),
            "max_entry_extension_pct_15m": pullback.get("max_entry_extension_pct"),
            "bars_since_impulse_peak_15m": pullback.get("bars_since_impulse_peak"),
            "breakout_volume_ratio_15m": pullback.get("breakout_volume_ratio_15m"),
            "distance_to_ma20_pct_15m": pullback.get("distance_to_ma20_pct"),
            "pullback_stage": pullback.get("stage"), "pullback_reason": pullback.get("reason"),
            "pullback_confirmed": pullback.get("confirmed"), "impulse_pct_15m": pullback.get("impulse_pct"),
            "support_distance_pct": ((price - support) / price * 100.0) if support > 0 else None,
            "distance_to_20d_high_pct": distance_20d_high,
            "distance_to_24h_high_pct": distance_24h_high,
            "price_vs_last_closed_15m_pct": price_vs_last_closed_15m_pct,
            "price_data_misaligned": price_data_misaligned,
            "last_closed_15m": int(m15["time"].iloc[-1]),
            "last_closed_1h": int(h1["time"].iloc[-1]),
            "last_closed_4h": int(h4["time"].iloc[-1]),
            "compression_4h_pct": c4["width_pct"], "atr_ratio_4h": c4["atr_ratio"],
            "volume_contraction_4h": c4["vol_ratio"],
            "pressure_proxy_1h": pressure, "macd_daily": md, "macd_weekly": mw,
            "technical_evidence": evidence, "technical_warning": "; ".join(warnings),
        }
    except Exception as exc:
        logging.warning("Análisis fallido %s: %s", symbol, exc)
        return {**item, "technical_score": 0, "status": "ERROR DE DATOS",
                "technical_evidence": [], "technical_warning": str(exc)[:240]}


def json_safe(value):
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_safe(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (float, np.floating)) and not np.isfinite(value):
        return None
    return value


def write_reports(rows, cg_status, started_at):
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    generated = datetime.now(timezone.utc).isoformat()
    report = {
        "generated_utc": generated,
        "strategy": "TOP 20 TRENDING 24H - LONG ONLY",
        "trending_source_status": cg_status,
        "selection_note": (
            "CoinGecko aporta atención por búsquedas recientes (hasta 15 monedas en su endpoint). "
            "Se completa hasta 20 con actividad y momentum positivo de Bitunix, claramente etiquetados. "
            "Trending score no es probabilidad de subida."
        ),
        "started_at_utc": started_at,
        "count": len(rows),
        "candidates": [json_safe(row) for row in rows],
    }
    (REPORT_DIR / "latest_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    fields = [
        "trending_rank", "symbol", "coin_name", "discovery_type", "trend_source",
        "trending_score", "coingecko_rank", "attention_momentum_stage",
        "attention_history_6h", "attention_history_24h", "trend_age_hours",
        "coingecko_rank_improvement_6h", "change24h_pct", "change_1h_pct", "change_4h_pct", "ma20_1h", "ma20_slope_1h_pct", "ma20_4h", "ma20_slope_4h_pct", "h1_trend_ok", "h4_structure_ok", "quoteVol24",
        "technical_score", "status", "entry_action", "entry_reason", "price", "hype_stage", "hype_confirmed", "base_high_4h", "base_low_4h", "breakout_volume_ratio_4h", "base_support_tests_4h", "base_hold_bars_4h", "base_hold_days_4h", "base_floor_close_breach_4h", "base_sweep_wick_4h", "breakout_close_location_4h", "breakout_body_ratio_4h", "hype_reason", "pullback_stage", "ma5_15m", "ma10_15m", "ma20_15m", "distance_to_ma20_pct_15m", "max_entry_extension_pct_15m", "bars_since_impulse_peak_15m", "breakout_volume_ratio_15m", "pullback_reason", "support_4h", "support_tests",
        "support_distance_pct", "distance_to_20d_high_pct", "distance_to_24h_high_pct",
        "price_vs_last_closed_15m_pct", "price_data_misaligned", "last_closed_15m",
        "last_closed_1h", "last_closed_4h", "risk_plan_status", "risk_budget_usdt", "risk_leverage", "structural_support_used", "structural_stop", "stop_distance_pct", "position_notional_usdt", "position_margin_usdt", "position_quantity", "risk_note", "technical_warning"
    ]
    with (REPORT_DIR / "latest_report.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k) for k in fields})
    lines = [
        "# Radar Diario — TOP 20 Trending 24h (LONG only)", "",
        f"- Generado UTC: {generated}",
        f"- Estado CoinGecko: {cg_status}",
        f"- Candidatas: {len(rows)}",
        "- La puntuación trending mide descubrimiento/actividad, no probabilidad de ganar.",
        "- La puntuación técnica es una clasificación heurística, no una probabilidad calibrada.",
        "- La presión es un proxy OHLCV; no equivale a Delta/CVD real.", "",
        "| Puesto LONG | Puesto trending | Contrato | Origen trending | Cambio 24h | Volumen 24h USDT | Trending | Técnico | Estado |",
        "|---:|---:|---|---|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['long_opportunity_rank']} | {row['trending_rank']} | {row['symbol']} | {row['discovery_type']} | "
            f"{row['change24h_pct']:.2f}% | {row['quoteVol24']:.0f} | "
            f"{row['trending_score']:.1f} | {row.get('technical_score', 0)} | {row.get('status', '')} |"
        )
    lines.extend(["", "## Detalle por candidata", ""])
    for row in rows:
        lines.extend([
            f"### {row['long_opportunity_rank']}. {row['symbol']} — {row.get('status', '')} (trending #{row['trending_rank']})",
            f"- Nombre: {row.get('coin_name', row['base'])}",
            f"- Fuente: {row.get('trend_source', '')}",
            f"- Variación 24h: {row['change24h_pct']:.2f}%",
            f"- Volumen 24h: {row['quoteVol24']:.0f} USDT",
            f"- Score trending: {row['trending_score']:.1f}/100",
            f"- Score técnico LONG: {row.get('technical_score', 0)}/100",
            f"- Precio: {row['price']:.10g}",
            f"- Atención trending: {row.get('attention_momentum_stage')} | apariciones 6h/24h: {row.get('attention_history_6h')}/{row.get('attention_history_24h')} | edad: {row.get('trend_age_hours')} h | mejora ranking: {row.get('coingecko_rank_improvement_6h')}",
            f"- Decisión de entrada: {row.get('entry_action')} — {row.get('entry_reason')}",
            f"- Momentum precio 1h/4h: {row.get('change_1h_pct')}% / {row.get('change_4h_pct')}%",
            f"- Patrón hype/base 4H: {row.get('hype_stage', 'SIN DATOS')} — {row.get('hype_reason', '')}",
            f"- Base 4H: techo {row.get('base_high_4h')} / suelo {row.get('base_low_4h')} | defensa {row.get('base_support_tests_4h')} pruebas | volumen ruptura {row.get('breakout_volume_ratio_4h')}",
            f"- Etapa de entrada 15m: {row.get('pullback_stage', 'SIN DATOS')} — {row.get('pullback_reason', '')}",
            f"- MA5/MA10/MA20 15m: {row.get('ma5_15m')} / {row.get('ma10_15m')} / {row.get('ma20_15m')}",
            f"- Distancia a MA20 15m: {row.get('distance_to_ma20_pct_15m')}",
            f"- Soporte 4H cercano estimado: {row.get('support_4h', 0):.10g}",
            f"- Distancia al soporte cercano: {row.get('support_distance_pct') if row.get('support_distance_pct') is not None else 'Sin soporte cercano válido'}",
            f"- Distancia al máximo de ventana 20D: {row.get('distance_to_20d_high_pct') if row.get('distance_to_20d_high_pct') is not None else 'Sin contexto diario'}",
            f"- Distancia al máximo 24h: {row.get('distance_to_24h_high_pct') if row.get('distance_to_24h_high_pct') is not None else 'Sin dato 24h'}",
            f"- Plan de riesgo: {row.get('risk_plan_status')} | presupuesto máximo: {row.get('risk_budget_usdt')} USDT | apalancamiento sugerido: {row.get('risk_leverage')}x",
            f"- SL estructural referencial: {row.get('structural_stop')} | distancia: {row.get('stop_distance_pct')}%",
            f"- Posición estimada: nominal {row.get('position_notional_usdt')} USDT | margen {row.get('position_margin_usdt')} USDT | cantidad {row.get('position_quantity')}",
            f"- Nota de riesgo: {row.get('risk_note')}",
            f"- Desfase precio/último cierre 15m: {row.get('price_vs_last_closed_15m_pct')}% | datos desalineados: {row.get('price_data_misaligned')}",
            f"- Últimas velas cerradas UTC (15m/1h/4h): {row.get('last_closed_15m')} / {row.get('last_closed_1h')} / {row.get('last_closed_4h')}",
            f"- Evidencia: {', '.join(row.get('technical_evidence', [])) or 'Sin evidencia técnica destacable'}",
            f"- Advertencias: {row.get('technical_warning') or 'Ninguna detectada por reglas básicas'}",
            "",
        ])
    (REPORT_DIR / "latest_report.md").write_text("\n".join(lines), encoding="utf-8")
    (REPORT_DIR / "run_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def append_history(rows):
    cutoff = time.time() - 90 * 86400
    kept = []
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    stamp = datetime.fromisoformat(row["created"].replace("Z", "+00:00")).timestamp()
                    if stamp >= cutoff:
                        kept.append(json.dumps(row, ensure_ascii=False))
                except Exception:
                    continue
    now = datetime.now(timezone.utc).isoformat()
    for row in rows:
        entry = dict(row)
        entry["created"] = now
        kept.append(json.dumps(json_safe(entry), ensure_ascii=False))
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(kept) + ("\n" if kept else ""))


def enrich_trending_history(rows, history_file=HISTORY_FILE, now=None):
    """Mide persistencia y mejora de ranking externo a partir de snapshots previos."""
    now = now or datetime.now(timezone.utc)
    previous = []
    if os.path.exists(history_file):
        with open(history_file, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                    stamp = datetime.fromisoformat(str(obj["created"]).replace("Z", "+00:00"))
                    if (now - stamp).total_seconds() <= 24 * 3600:
                        previous.append((stamp, obj))
                except Exception:
                    continue
    for row in rows:
        if row.get("discovery_type") != "EXTERNAL_TRENDING":
            row.update({
                "attention_history_6h": 0, "attention_history_24h": 0,
                "trend_age_hours": None, "coingecko_rank_improvement_6h": None,
                "attention_momentum_stage": "BITUNIX_TRENDING_FALLBACK",
            })
            continue
        old = [(stamp, obj) for stamp, obj in previous
               if obj.get("symbol") == row.get("symbol")
               and obj.get("discovery_type") == "EXTERNAL_TRENDING"]
        recent6 = [(stamp, obj) for stamp, obj in old
                   if (now - stamp).total_seconds() <= 6 * 3600]
        current_rank = int(row.get("coingecko_rank") or 99)
        ranked = sorted(
            [(stamp, int(obj.get("coingecko_rank") or 99)) for stamp, obj in recent6],
            key=lambda item: item[0]
        )
        first_rank = ranked[0][1] if ranked else current_rank
        improvement = first_rank - current_rank
        first_seen = min([stamp for stamp, _ in old], default=now)
        age_hours = max(0.0, (now - first_seen).total_seconds() / 3600.0)
        hits6, hits24 = len(recent6) + 1, len(old) + 1
        if hits6 >= 3 and improvement >= 2:
            stage = "TRENDING_ACELERANDO"
        elif hits6 >= 3 and age_hours <= 6:
            stage = "TRENDING_EMERGENTE_CONFIRMADO"
        elif age_hours <= 2:
            stage = "NUEVO_TRENDING_SIN_CONFIRMAR"
        elif hits6 >= 12:
            stage = "TRENDING_SOSTENIDO"
        else:
            stage = "TRENDING_INTERMITENTE"
        row.update({
            "attention_history_6h": hits6,
            "attention_history_24h": hits24,
            "trend_age_hours": round(age_hours, 2),
            "coingecko_rank_improvement_6h": improvement,
            "attention_momentum_stage": stage,
        })
    return rows


def main():
    started = datetime.now(timezone.utc).isoformat()
    logging.info("Iniciando TOP 20 TRENDING 24H — LONG ONLY")
    cg_rows, cg_status = fetch_coingecko_trending()
    logging.info("CoinGecko trending: %s (%d monedas)", cg_status, len(cg_rows))
    universe = market_universe()
    logging.info("Contratos cripto USDT elegibles: %d", len(universe))
    top20 = select_trending_top20(universe, cg_rows, cg_status)
    top20 = enrich_trending_history(top20)
    logging.info("Top trending emparejado con Bitunix: %d", len(top20))

    analyzed = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(analyze_long, item) for item in top20]
        for future in as_completed(futures):
            analyzed.append(future.result())
    analyzed.sort(key=lambda x: (x.get("technical_score", 0), x["trending_score"]), reverse=True)
    # Keep the original trending rank as well as a separate LONG technical rank.
    for rank, row in enumerate(analyzed, 1):
        row["long_opportunity_rank"] = rank
    write_reports(analyzed, cg_status, started)
    append_history(analyzed)
    state = {
        "last_run_utc": datetime.now(timezone.utc).isoformat(),
        "trending_source_status": cg_status,
        "top20_symbols": [row["symbol"] for row in top20],
    }
    Path(STATE_FILE).write_text(json.dumps(state, indent=2), encoding="utf-8")
    pre = sum(1 for row in analyzed if row.get("status") == "PREEXPANSION")
    logging.info(
        "Fin correcto: %d/20 analizadas | %d PREEXPANSION | informes JSON/CSV/MD generados.",
        len(analyzed), pre
    )
    logging.info("No se envían alertas por cada moneda: el ranking completo se conserva como informe de ejecución.")


if __name__ == "__main__":
    main()

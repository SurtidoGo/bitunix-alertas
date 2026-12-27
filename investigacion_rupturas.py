import os, time, json, logging, re
from datetime import datetime, timezone
import requests
import pandas as pd
import numpy as np

BASE = "https://fapi.bitunix.com"
OUT = "resultados_rupturas"
DAYS = int(os.getenv("BACKTEST_DAYS", "30"))
MAX_SYMBOLS = int(os.getenv("MAX_SYMBOLS", "25"))
MIN_QUOTE_VOL = float(os.getenv("MIN_QUOTE_VOL", "1000000"))
HORIZON = int(os.getenv("FORWARD_BARS", "16"))
LOOKBACK = int(os.getenv("RANGE_LOOKBACK", "20"))
COST_PCT = float(os.getenv("FEE_ROUND_TRIP_PCT", "0.10")) + float(os.getenv("SLIPPAGE_ROUND_TRIP_PCT", "0.08"))
BREAK_COOLDOWN = HORIZON
RETEST_MAX_AGE = 8
PAUSE = 0.13
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
S = requests.Session()
S.headers.update({"User-Agent": "SurtidoGo-BreakoutResearch/2.0"})

# Exclusión conservadora de subyacentes que suelen representar acciones, índices o materias primas.
NON_CRYPTO_BASES = {
    "MSTR","TSLA","AAPL","NVDA","AMZN","GOOG","GOOGL","META","MSFT","COIN","NFLX",
    "AMD","INTC","BABA","ORCL","PLTR","HOOD","DIS","NKE","BA","JPM","GS","SPY","QQQ",
    "USO","GLD","SLV","XAU","XAG","WTI","BRENT","OIL","GOLD","SILVER","COPPER"
}
NON_CRYPTO_TEXT = re.compile(r"stock|equity|share|indice|index|commodity|commodities|metal|oil|gold|silver|tokenized|tokenised", re.I)

def api(path, params=None):
    for n in range(4):
        try:
            r = S.get(BASE + path, params=params, timeout=25)
            r.raise_for_status()
            p = r.json()
            if str(p.get("code")) != "0":
                raise RuntimeError(str(p))
            return p.get("data")
        except Exception as e:
            if n == 3:
                logging.warning("API %s: %s", path, e)
                return None
            time.sleep(n + 1)

def contract_is_crypto(c, symbol):
    base = re.sub(r"USDT$", "", symbol or "")
    if base in NON_CRYPTO_BASES:
        return False, "base_excluida"
    fields = []
    for k in ("base","baseCoin","baseAsset","underlying","underlyingAsset","category","productType","assetType","symbolName","name","description"):
        v = c.get(k)
        if v is not None:
            fields.append(str(v))
    meta = " ".join(fields)
    if NON_CRYPTO_TEXT.search(meta):
        return False, "metadata_no_crypto"
    # Si el contrato expone una clasificación explícita, exigir que no indique acciones/índices/commodities.
    kind = " ".join(str(c.get(k, "")) for k in ("category","productType","assetType")).lower()
    if any(w in kind for w in ("stock","equity","index","commodity","metal")):
        return False, "tipo_no_crypto"
    return True, "sin_indicio_no_crypto"

def universe():
    contracts = api("/api/v1/futures/market/trading_pairs") or []
    tickers = api("/api/v1/futures/market/tickers") or []
    contract_map = {x.get("symbol"): x for x in contracts if isinstance(x, dict)}
    opened = {x.get("symbol") for x in contracts
              if x.get("symbolStatus") == "OPEN" and x.get("quote") == "USDT"}
    rows, excluded = [], []
    for t in tickers:
        try:
            sym = t.get("symbol")
            if sym not in opened:
                continue
            ok, reason = contract_is_crypto(contract_map.get(sym, {}), sym)
            if not ok:
                excluded.append({"symbol": sym, "reason": reason})
                continue
            vol, price = float(t.get("quoteVol", 0)), float(t.get("lastPrice", 0))
            if vol >= MIN_QUOTE_VOL and price > 0:
                rows.append({"symbol": sym, "quoteVol24h": vol, "lastPrice": price,
                             "classification": "crypto_candidate"})
        except (TypeError, ValueError):
            pass
    return sorted(rows, key=lambda x: x["quoteVol24h"], reverse=True)[:MAX_SYMBOLS], excluded

def step_ms(interval):
    return {"15m": 900000, "1h": 3600000, "4h": 14400000}[interval]

def history(symbol, interval):
    step = step_ms(interval)
    end = (int(time.time() * 1000) // step) * step
    start = end - DAYS * 86400000
    cursor, chunks = end, []
    while cursor > start:
        data = api("/api/v1/futures/market/kline", {
            "symbol": symbol, "interval": interval, "limit": 200,
            "endTime": cursor, "type": "LAST_PRICE"
        })
        time.sleep(PAUSE)
        if not isinstance(data, list) or not data:
            break
        x = pd.DataFrame(data)
        if "time" not in x:
            break
        x["time"] = pd.to_numeric(x["time"], errors="coerce")
        x = x.dropna(subset=["time"])
        if x.empty:
            break
        chunks.append(x)
        oldest = int(x["time"].min())
        if oldest >= cursor:
            break
        cursor = oldest
        if len(x) < 2:
            break
    if not chunks:
        return None
    d = pd.concat(chunks, ignore_index=True)
    for c in ["open", "high", "low", "close", "quoteVol", "baseVol"]:
        if c in d:
            d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=["time", "open", "high", "low", "close", "quoteVol"])
    d = d.drop_duplicates("time").sort_values("time").reset_index(drop=True)
    d = d[(d.time >= start) & (d.time < end)].copy()
    if d.empty:
        return None
    d["time"] = d["time"].astype("int64")
    # Guardar únicamente velas cuyo intervalo ya terminó.
    d = d[d.time + step <= int(time.time() * 1000)].copy()
    return d.reset_index(drop=True) if not d.empty else None

def indicators(d):
    x = d.copy()
    x["ema20"] = x.close.ewm(span=20, adjust=False).mean()
    x["ema50"] = x.close.ewm(span=50, adjust=False).mean()
    prev = x.close.shift()
    tr = pd.concat([x.high-x.low, (x.high-prev).abs(), (x.low-prev).abs()], axis=1).max(axis=1)
    x["atr"] = tr.rolling(14, min_periods=14).mean()
    x["vol_ma20"] = x.quoteVol.rolling(20, min_periods=10).mean()
    x["vol_ratio"] = x.quoteVol / x.vol_ma20.replace(0, np.nan)
    x["body_ratio"] = (x.close-x.open).abs() / (x.high-x.low).replace(0, np.nan)
    x["close_pos"] = (x.close-x.low) / (x.high-x.low).replace(0, np.nan)
    return x

def with_context(m15, h1, h4):
    # La señal 15m se conoce al cierre de esa vela. Solo se permite contexto 1H/4H
    # cuya hora de cierre sea <= hora de cierre de la vela 15m evaluada.
    a = m15.sort_values("time").copy()
    a["signal_time"] = a.time + step_ms("15m")
    for tag, src, interval in [("h1", h1, "1h"), ("h4", h4, "4h")]:
        q = src[["time", "ema20", "ema50"]].copy()
        q["available_time"] = q.time + step_ms(interval)
        q = q[["available_time", "ema20", "ema50"]].sort_values("available_time").rename(
            columns={"available_time": tag+"_available_time", "ema20": tag+"_ema20", "ema50": tag+"_ema50"})
        a = pd.merge_asof(a.sort_values("signal_time"), q, left_on="signal_time",
                          right_on=tag+"_available_time", direction="backward")
        a[tag+"_trend"] = np.where(a[tag+"_ema20"] > a[tag+"_ema50"], "LONG",
                            np.where(a[tag+"_ema20"] < a[tag+"_ema50"], "SHORT", "NEUTRAL"))
    return a.sort_values("time").reset_index(drop=True)

def event_record(sym, d, i, typ, side, entry, level, atr, event_group):
    r = d.iloc[i]
    risk = max(float(atr) * 0.8, float(entry) * 0.0015)
    comp = (d.iloc[i-5:i].high.max()-d.iloc[i-5:i].low.min()) / max(
        d.iloc[i-20:i].high.max()-d.iloc[i-20:i].low.min(), 1e-12)
    return {
        "symbol": sym, "event_time": int(r.signal_time), "bar_open_time": int(r.time),
        "bar_index": i, "event_group": event_group, "type": typ, "side": side,
        "entry": float(entry), "level": float(level), "atr": float(atr),
        "stop": float(entry-risk if side=="LONG" else entry+risk),
        "risk_pct": float(risk/entry*100),
        "vol_ratio": float(r.vol_ratio) if np.isfinite(r.vol_ratio) else np.nan,
        "body_ratio": float(r.body_ratio) if np.isfinite(r.body_ratio) else np.nan,
        "atr_pct": float(atr/r.close*100),
        "h1_trend": r.h1_trend, "h4_trend": r.h4_trend,
        "h1_aligned": bool(r.h1_trend==side), "h4_aligned": bool(r.h4_trend==side),
        "range_compression": float(comp)
    }

def detect(sym, m15, h1, h4):
    d = with_context(indicators(m15), indicators(h1), indicators(h4))
    ev = []
    last_break = {(s,t):-99999 for s in ("LONG","SHORT")
                  for t in ("BREAK_WICK_PROXY","BREAK_CONFIRMED")}
    active = {"LONG": [], "SHORT": []}
    for i in range(max(LOOKBACK, 30), len(d)-HORIZON-1):
        r = d.iloc[i]
        atr = r.atr
        if not np.isfinite(atr) or atr <= 0:
            continue
        prev = d.iloc[i-LOOKBACK:i]
        res, sup = float(prev.high.max()), float(prev.low.min())
        buf = max(atr*0.05, float(r.close)*0.0002)
        for side in ("LONG","SHORT"):
            active[side] = [b for b in active[side] if not b["used"] and i-b["bar"] <= RETEST_MAX_AGE]

        # Dos etiquetas comparables e independientes. BREAK_WICK_PROXY NO es intravela real:
        # OHLCV solo dice que el máximo/mínimo de la vela cruzó el nivel.
        long_wick = r.high > res+buf
        short_wick = r.low < sup-buf
        long_close = r.close > res+buf and r.close > r.open
        short_close = r.close < sup-buf and r.close < r.open
        group = f"{sym}-{int(r.signal_time)}"

        if long_wick and i-last_break[("LONG","BREAK_WICK_PROXY")] >= BREAK_COOLDOWN:
            ev.append(event_record(sym,d,i,"BREAK_WICK_PROXY","LONG",res+buf,res,atr,group))
            last_break[("LONG","BREAK_WICK_PROXY")] = i
        if short_wick and i-last_break[("SHORT","BREAK_WICK_PROXY")] >= BREAK_COOLDOWN:
            ev.append(event_record(sym,d,i,"BREAK_WICK_PROXY","SHORT",sup-buf,sup,atr,group))
            last_break[("SHORT","BREAK_WICK_PROXY")] = i
        if long_close and i-last_break[("LONG","BREAK_CONFIRMED")] >= BREAK_COOLDOWN:
            ev.append(event_record(sym,d,i,"BREAK_CONFIRMED","LONG",float(r.close),res,atr,group))
            last_break[("LONG","BREAK_CONFIRMED")] = i
        if short_close and i-last_break[("SHORT","BREAK_CONFIRMED")] >= BREAK_COOLDOWN:
            ev.append(event_record(sym,d,i,"BREAK_CONFIRMED","SHORT",float(r.close),sup,atr,group))
            last_break[("SHORT","BREAK_CONFIRMED")] = i

        # Crear una sola referencia de ruptura para estudiar el retesteo; si hay cierre confirmado,
        # usar ese precio/nivel, sin duplicar la estructura por las dos etiquetas de ruptura.
        for side, broken, level in (("LONG", long_wick, res), ("SHORT", short_wick, sup)):
            if broken and not any(b["bar"] == i for b in active[side]):
                active[side].append({"bar":i,"level":level,"atr":float(atr),"used":False})

        for side in ("LONG","SHORT"):
            for br in active[side]:
                if i <= br["bar"]:
                    continue
                level = br["level"]
                tol = max(br["atr"]*0.18, level*0.001)
                if side == "LONG":
                    touched = r.low <= level+tol and r.low >= level-tol
                    held = r.close > level
                    rejection = held and r.close > r.open and r.close_pos >= 0.60
                    confirmed = rejection and r.close > d.iloc[i-1].high
                else:
                    touched = r.high >= level-tol and r.high <= level+tol
                    held = r.close < level
                    rejection = held and r.close < r.open and r.close_pos <= 0.40
                    confirmed = rejection and r.close < d.iloc[i-1].low
                if touched and rejection:
                    group = f"{sym}-RT-{int(r.signal_time)}-{br['bar']}"
                    # Ambas son reglas al cierre de 15m basadas en OHLCV. La primera es
                    # rechazo preliminar; la segunda añade ruptura del extremo previo.
                    typ = "RETEST_CONFIRMED" if confirmed else "RETEST_REJECTION_PROXY"
                    ev.append(event_record(sym,d,i,typ,side,float(r.close),level,float(atr),group))
                    br["used"] = True
                    break
    return ev

def evaluate(e, d):
    i, entry, stop, side = e["bar_index"], e["entry"], e["stop"], e["side"]
    risk = abs(entry-stop)
    f = d.iloc[i+1:i+1+HORIZON]
    if f.empty or risk <= 0:
        return None
    z = dict(e)
    z.update({"mfe_R":0.0,"mae_R":0.0,"bars_observed":len(f)})

    # MFE/MAE cubren TODO el horizonte, independientemente de la salida hipotética.
    if side == "LONG":
        z["mfe_R"] = max(0.0, float((f.high.max()-entry)/risk))
        z["mae_R"] = max(0.0, float((entry-f.low.min())/risk))
    else:
        z["mfe_R"] = max(0.0, float((entry-f.low.min())/risk))
        z["mae_R"] = max(0.0, float((f.high.max()-entry)/risk))

    # Objetivos independientes; SL prevalece si TP y SL aparecen en la misma vela.
    for target in (0.5, 1.0):
        label = str(target).replace(".","_")
        outcome, minutes, gross = "TIME_EXIT", np.nan, None
        for j, b in enumerate(f.itertuples(),1):
            if side == "LONG":
                sl, tp = b.low <= stop, b.high >= entry+target*risk
            else:
                sl, tp = b.high >= stop, b.low <= entry-target*risk
            if sl:
                outcome, gross = "SL_FIRST", -1.0
                break
            if tp:
                outcome, minutes, gross = "TP_FIRST", j*15, target
                break
        if gross is None:
            last_close = float(f.iloc[-1].close)
            gross = ((last_close-entry)/risk) if side=="LONG" else ((entry-last_close)/risk)
        z[f"outcome_{label}R"] = outcome
        z[f"minutes_to_{label}R"] = minutes
        z[f"gross_R_{label}R"] = gross

    cost_r = COST_PCT / max(float(e["risk_pct"]), 1e-12)
    for target in (0.5, 1.0):
        label = str(target).replace(".","_")
        z[f"net_R_{label}R"] = z[f"gross_R_{label}R"] - cost_r
    return z


def cluster_stability(df, n_boot=1000):
    """IC bootstrap de la media neta remuestreando clusters símbolo-día."""
    if df.empty:
        return pd.DataFrame()
    x = df.copy()
    x["cluster"] = x["symbol"].astype(str) + "|" + pd.to_datetime(
        x["event_time"], unit="ms", utc=True).dt.strftime("%Y-%m-%d")
    rows, rng = [], np.random.default_rng(20261226)
    for (period, typ, side), g in x.groupby(["period", "type", "side"]):
        clusters = g.groupby("cluster")["net_R_0_5R"].mean().to_numpy(dtype=float)
        if len(clusters) == 0:
            continue
        boots = np.empty(n_boot, dtype=float)
        for k in range(n_boot):
            boots[k] = rng.choice(clusters, size=len(clusters), replace=True).mean()
        rows.append({
            "period": period, "type": typ, "side": side,
            "events": len(g), "symbol_day_clusters": len(clusters),
            "mean_net_R_0.5R": float(g["net_R_0_5R"].mean()),
            "cluster_boot_ci95_low": float(np.quantile(boots, 0.025)),
            "cluster_boot_ci95_high": float(np.quantile(boots, 0.975))
        })
    return pd.DataFrame(rows)


def paired_event_comparison(df):
    """Diferencias pareadas entre modalidades que comparten grupo y lado."""
    rows = []
    if df.empty:
        return pd.DataFrame(rows)
    for period, p in df.groupby("period"):
        for target in ("net_R_0_5R", "net_R_1_0R"):
            wide = p.pivot_table(index=["event_group", "side"], columns="type",
                                 values=target, aggfunc="mean")
            cols = list(wide.columns)
            for a_i in range(len(cols)):
                for b_i in range(a_i+1, len(cols)):
                    a, b = cols[a_i], cols[b_i]
                    pair = wide[[a,b]].dropna()
                    if pair.empty:
                        continue
                    diff = pair[b] - pair[a]
                    rows.append({
                        "period": period, "metric": target, "type_a": a, "type_b": b,
                        "paired_groups": len(pair), "mean_b_minus_a_R": float(diff.mean()),
                        "median_b_minus_a_R": float(diff.median()),
                        "pct_groups_b_better": float((diff > 0).mean()*100)
                    })
    return pd.DataFrame(rows)


def summarize(df):
    rows=[]
    for (period,typ,side),g in df.groupby(["period","type","side"]):
        rows.append({
            "period":period,"type":typ,"side":side,"events":len(g),
            "tp_first_0.5R_pct":(g["outcome_0_5R"]=="TP_FIRST").mean()*100,
            "sl_first_0.5R_pct":(g["outcome_0_5R"]=="SL_FIRST").mean()*100,
            "time_exit_0.5R_pct":(g["outcome_0_5R"]=="TIME_EXIT").mean()*100,
            "tp_first_1R_pct":(g["outcome_1_0R"]=="TP_FIRST").mean()*100,
            "sl_first_1R_pct":(g["outcome_1_0R"]=="SL_FIRST").mean()*100,
            "time_exit_1R_pct":(g["outcome_1_0R"]=="TIME_EXIT").mean()*100,
            "mean_net_R_0.5R":g["net_R_0_5R"].mean(),
            "median_net_R_0.5R":g["net_R_0_5R"].median(),
            "mean_net_R_1R":g["net_R_1_0R"].mean(),
            "median_net_R_1R":g["net_R_1_0R"].median(),
            "median_mfe_R":g.mfe_R.median(),"median_mae_R":g.mae_R.median(),
            "median_minutes_0.5R":g["minutes_to_0_5R"].median(),
            "median_minutes_1R":g["minutes_to_1_0R"].median()
        })
    return pd.DataFrame(rows)

def filter_comparison(events):
    variants=[]
    for (period,typ,side),g in events.groupby(["period","type","side"]):
        masks=[
            ("base",pd.Series(True,index=g.index)),
            ("volumen_1.5x",g.vol_ratio>=1.5),
            ("alineacion_1h",g.h1_aligned),
            ("alineacion_4h",g.h4_aligned),
            ("alineacion_1h_4h",g.h1_aligned & g.h4_aligned),
            ("compresion_previa",g.range_compression<=0.55)]
        for label,mask in masks:
            sub=g[mask]
            if len(sub)>=10:
                variants.append({"period":period,"type":typ,"side":side,"filter":label,"n":len(sub),
                    "tp_first_0.5R_pct":(sub["outcome_0_5R"]=="TP_FIRST").mean()*100,
                    "sl_first_0.5R_pct":(sub["outcome_0_5R"]=="SL_FIRST").mean()*100,
                    "mean_net_R_0.5R":sub["net_R_0_5R"].mean(),
                    "mean_net_R_1R":sub["net_R_1_0R"].mean(),
                    "median_mfe_R":sub.mfe_R.median(),"median_mae_R":sub.mae_R.median()})
    return pd.DataFrame(variants)

def main():
    os.makedirs(OUT,exist_ok=True)
    logging.info("Investigación v2 | %s días | máximo %s contratos",DAYS,MAX_SYMBOLS)
    uni, excluded = universe()
    if not uni:
        raise RuntimeError("No se pudo obtener universo USDT abierto y elegible.")
    pd.DataFrame(uni).to_csv(OUT+"/universo.csv",index=False)
    pd.DataFrame(excluded).to_csv(OUT+"/contratos_excluidos.csv",index=False)
    all_events, errors=[],[]
    for n,item in enumerate(uni,1):
        sym=item["symbol"]; logging.info("[%s/%s] %s",n,len(uni),sym)
        m15,h1,h4=history(sym,"15m"),history(sym,"1h"),history(sym,"4h")
        if m15 is None or h1 is None or h4 is None or len(m15)<LOOKBACK+HORIZON+30:
            errors.append({"symbol":sym,"reason":"historial insuficiente"}); continue
        try:
            ev=detect(sym,m15,h1,h4)
            for e in ev:
                out=evaluate(e,m15)
                if out: all_events.append(out)
            logging.info("%s eventos: %s",sym,len(ev))
        except Exception as exc:
            logging.exception("Fallo %s",sym); errors.append({"symbol":sym,"reason":str(exc)})
    events=pd.DataFrame(all_events)
    split_time = None
    purged_count = 0
    if not events.empty:
        events=events.sort_values(["event_time","symbol","type"]).reset_index(drop=True)
        split_time=int(events.event_time.quantile(0.70))
        horizon_ms=HORIZON*step_ms("15m")
        valid_train=events.event_time+horizon_ms <= split_time
        valid_test=events.event_time >= split_time
        purged_count=int((~(valid_train|valid_test)).sum())
        events=events[valid_train|valid_test].copy()
        events["period"]=np.where(events.event_time<split_time,"TRAIN","TEST")
        events["event_datetime_utc"]=pd.to_datetime(events.event_time,unit="ms",utc=True)
        events.to_csv(OUT+"/eventos.csv",index=False)
        summarize(events).to_csv(OUT+"/resumen.csv",index=False)
        filter_comparison(events).to_csv(OUT+"/comparacion_filtros.csv",index=False)
        # Diagnóstico de dependencia: eventos que comparten vela/grupo no son observaciones independientes.
        events.groupby(["period","event_group"]).size().reset_index(name="rows_in_group").to_csv(
            OUT+"/grupos_eventos_solapados.csv",index=False)
        cluster_stability(events).to_csv(OUT+"/estabilidad_clusters.csv",index=False)
        paired_event_comparison(events).to_csv(OUT+"/comparacion_pareada.csv",index=False)
    else:
        for name in ["eventos.csv","resumen.csv","comparacion_filtros.csv",
                     "grupos_eventos_solapados.csv","estabilidad_clusters.csv",
                     "comparacion_pareada.csv"]:
            pd.DataFrame().to_csv(OUT+"/"+name,index=False)
    pd.DataFrame(errors).to_csv(OUT+"/errores.csv",index=False)
    report={
        "engine_version":"2.1",
        "created_utc":datetime.now(timezone.utc).isoformat(),
        "days_requested":DAYS,
        "timeframes":{"context":"4h","structure":"1h","signals":"15m"},
        "train_test_split":"70% TRAIN / 30% TEST por fecha de señal; purge de eventos cuyo horizonte cruza el corte",
        "split_time_utc":datetime.fromtimestamp(split_time/1000,timezone.utc).isoformat() if split_time else None,
        "max_symbols":MAX_SYMBOLS,"symbols_selected":len(uni),
        "symbols": [x["symbol"] for x in uni],
        "excluded_contracts":len(excluded),
        "events_after_purge":len(events) if not events.empty else 0,
        "events_removed_by_purge":purged_count,
        "errors":len(errors),
        "horizon_bars_15m":HORIZON,
        "round_trip_cost_assumption_pct":COST_PCT,
        "definitions":{
            "BREAK_WICK_PROXY":"máximo/mínimo de vela 15m cruza el rango previo; proxy retrospectivo, no alerta intravela real",
            "BREAK_CONFIRMED":"cierre de vela 15m confirma fuera del rango y dirección de vela",
            "RETEST_REJECTION_PROXY":"vela 15m toca zona y cierra rechazándola; señal preliminar al cierre, no intravela",
            "RETEST_CONFIRMED":"rechazo del nivel más cierre que supera el extremo de la vela 15m previa"
        },
        "limitations":[
            "OHLCV no reconstruye secuencia intravela, tick exacto, Delta/CVD ni flujo institucional.",
            "No existen señales intravela históricas reales en este backtest; BREAK_WICK_PROXY y RETEST_REJECTION_PROXY son aproximaciones etiquetadas.",
            "Los objetivos se evalúan con velas futuras de 15m; si TP y SL ocurren en la misma vela se asume SL primero.",
            "El precio de entrada proxy para ruptura por mecha se supone en el nivel; no garantiza que ese precio fuese ejecutable.",
            "Universo de contratos USDT abiertos actualmente; contratos retirados no se reconstruyen.",
            "Filtro de clasificación excluye símbolos/metadata conocidos como acciones, índices y materias primas, pero no puede garantizar clasificación perfecta si Bitunix no publica metadatos completos.",
            "Coste round-trip es supuesto configurable; no incluye funding ni costes individualizados por contrato.",
            "Eventos con mismo grupo o ventanas solapadas no son observaciones independientes; consultar grupos_eventos_solapados.csv y comparacion_pareada.csv.",
            "estabilidad_clusters.csv ofrece IC bootstrap por clusters símbolo-día; no elimina toda dependencia ni sustituye validación fuera de muestra.",
            "Resultados retrospectivos exploratorios; no prueban rentabilidad ni deben usarse como señal operativa sin validación adicional."
        ]
    }
    with open(OUT+"/informe.json","w",encoding="utf-8") as f:
        json.dump(report,f,ensure_ascii=False,indent=2)
    logging.info("TERMINADO | contratos=%s eventos=%s errores=%s purge=%s",
                 len(uni),len(events) if not events.empty else 0,len(errors),purged_count)

if __name__=="__main__":
    main()

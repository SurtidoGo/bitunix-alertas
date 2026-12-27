import os, time, json, logging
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
PAUSE = 0.13
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
S = requests.Session()
S.headers.update({"User-Agent": "SurtidoGo-BreakoutResearch/1.0"})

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

def universe():
    contracts = api("/api/v1/futures/market/trading_pairs") or []
    tickers = api("/api/v1/futures/market/tickers") or []
    opened = {x.get("symbol") for x in contracts if x.get("symbolStatus") == "OPEN" and x.get("quote") == "USDT"}
    rows = []
    for t in tickers:
        try:
            sym, vol, price = t.get("symbol"), float(t.get("quoteVol", 0)), float(t.get("lastPrice", 0))
            if sym in opened and vol >= MIN_QUOTE_VOL and price > 0:
                rows.append({"symbol": sym, "quoteVol24h": vol, "lastPrice": price})
        except (TypeError, ValueError):
            pass
    return sorted(rows, key=lambda x: x["quoteVol24h"], reverse=True)[:MAX_SYMBOLS]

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
    return d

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
    a = m15.sort_values("time").copy()
    for tag, src in [("h1", h1), ("h4", h4)]:
        q = src[["time", "ema20", "ema50"]].sort_values("time").rename(
            columns={"ema20": tag+"_ema20", "ema50": tag+"_ema50"})
        a = pd.merge_asof(a, q, on="time", direction="backward")
        a[tag+"_trend"] = np.where(a[tag+"_ema20"] > a[tag+"_ema50"], "LONG",
                            np.where(a[tag+"_ema20"] < a[tag+"_ema50"], "SHORT", "NEUTRAL"))
    return a

def event_record(sym, d, i, typ, side, entry, level, atr):
    r = d.iloc[i]
    risk = max(atr * 0.8, entry * 0.0015)
    comp = (d.iloc[i-5:i].high.max()-d.iloc[i-5:i].low.min()) / max(
        d.iloc[i-20:i].high.max()-d.iloc[i-20:i].low.min(), 1e-12)
    return {
        "symbol": sym, "event_time": int(r.time), "bar_index": i, "type": typ, "side": side,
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
    ev, last = [], {"LONG": -99999, "SHORT": -99999}
    active = {"LONG": [], "SHORT": []}
    for i in range(max(LOOKBACK, 30), len(d)-HORIZON-1):
        r = d.iloc[i]
        atr = r.atr
        if not np.isfinite(atr) or atr <= 0:
            continue
        prev = d.iloc[i-LOOKBACK:i]
        res, sup = float(prev.high.max()), float(prev.low.min())
        buf = max(atr*0.05, float(r.close)*0.0002)
        for side in ("LONG", "SHORT"):
            active[side] = [b for b in active[side] if not b.get("used", False) and i-b["bar"] <= 8]
        # Provisional breakout proxy: wick crosses range boundary. OHLCV cannot reveal exact intrabar sequence.
        if r.high > res+buf and i-last["LONG"] >= HORIZON:
            ev.append(event_record(sym,d,i,"BREAK_EARLY","LONG",res+buf,res,atr))
            active["LONG"].append({"bar":i,"level":res,"atr":atr}); last["LONG"]=i
        if r.low < sup-buf and i-last["SHORT"] >= HORIZON:
            ev.append(event_record(sym,d,i,"BREAK_EARLY","SHORT",sup-buf,sup,atr))
            active["SHORT"].append({"bar":i,"level":sup,"atr":atr}); last["SHORT"]=i
        if r.close > res+buf and r.close > r.open and i-last["LONG"] >= HORIZON:
            ev.append(event_record(sym,d,i,"BREAK_CONFIRMED","LONG",r.close,res,atr))
            active["LONG"].append({"bar":i,"level":res,"atr":atr}); last["LONG"]=i
        if r.close < sup-buf and r.close < r.open and i-last["SHORT"] >= HORIZON:
            ev.append(event_record(sym,d,i,"BREAK_CONFIRMED","SHORT",r.close,sup,atr))
            active["SHORT"].append({"bar":i,"level":sup,"atr":atr}); last["SHORT"]=i
        for side in ("LONG","SHORT"):
            for br in active[side]:
                if i <= br["bar"] or br["bar"] > i:
                    continue
                level, tol = br["level"], max(br["atr"]*0.18, br["level"]*0.001)
                if side == "LONG":
                    touched = r.low <= level+tol and r.low >= level-tol
                    held = r.close > level
                    reject = r.close > r.open and r.close_pos >= 0.60
                    confirm = reject and r.close > d.iloc[i-1].high
                else:
                    touched = r.high >= level-tol and r.high <= level+tol
                    held = r.close < level
                    reject = r.close < r.open and r.close_pos <= 0.40
                    confirm = reject and r.close < d.iloc[i-1].low
                if touched and held and reject:
                    ev.append(event_record(sym,d,i,"RETEST_CONFIRMED" if confirm else "RETEST_EARLY",
                                            side,r.close,level,float(r.atr)))
                    br["used"] = True
                    last[side] = i
                    break
    return ev

def evaluate(e, d):
    i, entry, stop, side = e["bar_index"], e["entry"], e["stop"], e["side"]
    risk = abs(entry-stop)
    f = d.iloc[i+1:i+1+HORIZON]
    if f.empty:
        return None
    z = dict(e)
    z.update({"mfe_R":0.0,"mae_R":0.0,"outcome_0.5R":"NO_HIT","outcome_1R":"NO_HIT",
              "minutes_to_0.5R":np.nan,"minutes_to_1R":np.nan,"bars_observed":len(f)})
    hit05 = hit1 = stopped = False
    for j, b in enumerate(f.itertuples(),1):
        if side=="LONG":
            mfe=(b.high-entry)/risk; mae=(entry-b.low)/risk
            sl=b.low<=stop; t05=b.high>=entry+0.5*risk; t1=b.high>=entry+risk
        else:
            mfe=(entry-b.low)/risk; mae=(b.high-entry)/risk
            sl=b.high>=stop; t05=b.low<=entry-0.5*risk; t1=b.low<=entry-risk
        z["mfe_R"]=max(z["mfe_R"],mfe); z["mae_R"]=max(z["mae_R"],mae)
        # Conservador: si TP y SL ocurren en la misma vela, asumir SL primero.
        if sl and not stopped:
            stopped=True
            if not hit05: z["outcome_0.5R"]="SL_FIRST"
            if not hit1: z["outcome_1R"]="SL_FIRST"
        if not stopped:
            if t05 and not hit05:
                hit05=True; z["outcome_0.5R"]="TP_FIRST"; z["minutes_to_0.5R"]=j*15
            if t1 and not hit1:
                hit1=True; z["outcome_1R"]="TP_FIRST"; z["minutes_to_1R"]=j*15
        if stopped or (hit05 and hit1):
            break
    z["net_0.5R_pct_if_tp"] = 0.5*z["risk_pct"]-COST_PCT
    z["net_1R_pct_if_tp"] = z["risk_pct"]-COST_PCT
    return z

def summarize(df):
    rows=[]
    for (period,typ,side),g in df.groupby(["period","type","side"]):
        rows.append({
            "period":period,"type":typ,"side":side,"events":len(g),
            "tp_first_0.5R_pct":(g["outcome_0.5R"]=="TP_FIRST").mean()*100,
            "sl_first_0.5R_pct":(g["outcome_0.5R"]=="SL_FIRST").mean()*100,
            "tp_first_1R_pct":(g["outcome_1R"]=="TP_FIRST").mean()*100,
            "sl_first_1R_pct":(g["outcome_1R"]=="SL_FIRST").mean()*100,
            "median_mfe_R":g.mfe_R.median(),"median_mae_R":g.mae_R.median(),
            "median_minutes_0.5R":g["minutes_to_0.5R"].median(),
            "median_minutes_1R":g["minutes_to_1R"].median()
        })
    return pd.DataFrame(rows)

def main():
    os.makedirs(OUT,exist_ok=True)
    logging.info("Investigación %s días | máximo %s contratos",DAYS,MAX_SYMBOLS)
    uni=universe()
    if not uni: raise RuntimeError("No se pudo obtener universo USDT abierto.")
    pd.DataFrame(uni).to_csv(OUT+"/universo.csv",index=False)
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
    if not events.empty:
        events=events.sort_values(["event_time","symbol"])
        split_time=int(events.event_time.quantile(0.70))
        purge_ms=HORIZON*900000
        events=events[(events.event_time<=split_time-purge_ms) | (events.event_time>=split_time+purge_ms)].copy()
        events["period"]=np.where(events.event_time<=split_time,"TRAIN","TEST")
        events["event_datetime_utc"]=pd.to_datetime(events.event_time,unit="ms",utc=True)
        events.to_csv(OUT+"/eventos.csv",index=False)
        summarize(events).to_csv(OUT+"/resumen.csv",index=False)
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
                        "tp_first_0.5R_pct":(sub["outcome_0.5R"]=="TP_FIRST").mean()*100,
                        "sl_first_0.5R_pct":(sub["outcome_0.5R"]=="SL_FIRST").mean()*100,
                        "median_mfe_R":sub.mfe_R.median(),"median_mae_R":sub.mae_R.median()})
        pd.DataFrame(variants).to_csv(OUT+"/comparacion_filtros.csv",index=False)
    else:
        for name in ["eventos.csv","resumen.csv","comparacion_filtros.csv"]:
            pd.DataFrame().to_csv(OUT+"/"+name,index=False)
    pd.DataFrame(errors).to_csv(OUT+"/errores.csv",index=False)
    report={
        "created_utc":datetime.now(timezone.utc).isoformat(),"days_requested":DAYS,"train_test_split":"70% TRAIN / 30% TEST por fecha de señal",
        "max_symbols":MAX_SYMBOLS,"symbols_selected":len(uni),"events":len(all_events),
        "errors":len(errors),"horizon_bars_15m":HORIZON,"round_trip_cost_assumption_pct":COST_PCT,
        "limitations":[
            "OHLCV no reconstruye secuencia intravela ni Delta/CVD real.",
            "BREAK_EARLY es una aproximación por máximo/mínimo de vela 15m, no una observación tick a tick.",
            "Si TP y SL aparecen en la misma vela se asume SL primero.",
            "Universo de contratos USDT abiertos actualmente; no incorpora automáticamente contratos retirados.",
            "No incluye funding ni costes reales individualizados; estudio retrospectivo exploratorio, no prueba rentabilidad."
        ]}
    with open(OUT+"/informe.json","w",encoding="utf-8") as f: json.dump(report,f,ensure_ascii=False,indent=2)
    logging.info("TERMINADO | contratos=%s eventos=%s errores=%s",len(uni),len(all_events),len(errors))

if __name__=="__main__":
    main()

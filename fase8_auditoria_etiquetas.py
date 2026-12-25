#!/usr/bin/env python3
# FASE 8 — auditoría de fuga temporal y etiquetas desde precio ejecutable.
# Proyecto independiente. No opera, no envía Telegram y no modifica V7.
import os, time, math
from datetime import datetime, timezone
import requests, numpy as np, pandas as pd

BASE = "https://fapi.bitunix.com"
DAYS = int(os.getenv("DAYS", "30"))
MAX_SYMBOLS = int(os.getenv("MAX_SYMBOLS", "0"))
MIN_QV = float(os.getenv("MIN_QUOTEVOL", "0"))
MAX_CAND = int(os.getenv("MAX_CANDIDATES", "1200"))
WINDOW_MIN = int(os.getenv("WINDOW_MIN", "90"))
PAUSE = float(os.getenv("PAUSE", "0.12"))
OUT = "resultados_fase8"
os.makedirs(OUT, exist_ok=True)
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 phase8-independent-audit"})

def get(path, params):
    for k in range(6):
        try:
            r = S.get(BASE + path, params=params, timeout=35)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (k + 1)); continue
            r.raise_for_status()
            j = r.json()
            if isinstance(j, dict) and j.get("code") not in (None, 0, "0", "00000"):
                raise RuntimeError(str(j))
            return j
        except Exception:
            if k == 5: raise
            time.sleep(k + 1)
    raise RuntimeError("API sin respuesta")

def rows(j):
    if isinstance(j, dict):
        d = j.get("data", [])
        if isinstance(d, dict):
            for k in ("list", "rows", "result", "klines"):
                if isinstance(d.get(k), list): return d[k]
        if isinstance(d, list): return d
    return j if isinstance(j, list) else []

def fetch(sym, interval, start, end):
    got, cursor = [], end
    for _ in range(500):
        rr = rows(get("/api/v1/futures/market/kline",
                      {"symbol": sym, "interval": interval, "limit": 200, "endTime": cursor}))
        page = []
        for x in rr:
            if not isinstance(x, dict): continue
            try:
                t = int(float(x.get("time", x.get("timestamp", x.get("openTime")))))
                o = float(x.get("open", x.get("o"))); h = float(x.get("high", x.get("h")))
                l = float(x.get("low", x.get("l"))); c = float(x.get("close", x.get("c")))
                q = float(x.get("quoteVol", x.get("quoteVolume", x.get("quote_vol",
                         x.get("turnover", x.get("amount", 0))))) or 0)
                page.append((t, o, h, l, c, q))
            except Exception: pass
        if not page: break
        got.extend(page)
        oldest = min(x[0] for x in page)
        if oldest <= start or oldest >= cursor: break
        cursor = oldest - 1
        time.sleep(PAUSE)
    cols = ["time", "open", "high", "low", "close", "quotevol"]
    if not got: return pd.DataFrame(columns=cols)
    return (pd.DataFrame(got, columns=cols).drop_duplicates("time")
            .sort_values("time").query("time>=@start and time<=@end").reset_index(drop=True))

def asset_class(sym):
    s = sym.upper()
    if any(k in s for k in ("XAU","XAG","GOLD","SILVER","OIL","BRENT","WTI","CLUSDT")):
        return "COMMODITY"
    if any(k in s for k in ("NVDA","AAPL","TSLA","MSFT","AMZN","META","GOOG","COIN","MSTR","SOXL","SOXS","SQQQ","QQQ","SPY","DOW","NASDAQ")):
        return "EQUITY_INDEX"
    return "CRYPTO_OR_OTHER"

def add_features(d):
    p = d.close.shift()
    tr = pd.concat([d.high-d.low, (d.high-p).abs(), (d.low-p).abs()], axis=1).max(axis=1)
    x = d.copy()
    x["atr"] = tr.rolling(14).mean()
    x["atr_slow"] = tr.rolling(56).mean()
    x["atr_ratio"] = x.atr / x.atr_slow.replace(0, np.nan)
    x["base_high"] = x.high.shift().rolling(16).max()
    x["base_low"] = x.low.shift().rolling(16).min()
    x["base_pct"] = (x.base_high / x.base_low - 1) * 100
    x["range_atr"] = (x.high-x.low) / x.atr.replace(0, np.nan)
    x["close_pos"] = (x.close-x.low) / (x.high-x.low).replace(0, np.nan)
    x["vol_ratio"] = x.quotevol / x.quotevol.shift().rolling(20).median().replace(0, np.nan)
    return x

def dedup_candidates(df, cap):
    if df.empty: return df
    kept = []
    for _, g in df.sort_values("signal_time").groupby(["symbol", "direction"]):
        last = -10**30
        for r in g.to_dict("records"):
            if r["signal_time"] - last >= 4*3600000:
                kept.append(r); last = r["signal_time"]
    z = pd.DataFrame(kept).sort_values("signal_time").reset_index(drop=True)
    if len(z) <= cap: return z
    # Muestreo temporal uniforme, sin seleccionar por resultado futuro.
    bins = min(24, max(1, cap // 25))
    z["_bin"] = pd.qcut(np.arange(len(z)), q=min(bins, len(z)), labels=False, duplicates="drop")
    per = max(1, math.ceil(cap / z["_bin"].nunique()))
    out = z.groupby("_bin", group_keys=False).head(per).drop(columns="_bin")
    return out.sort_values("signal_time").head(cap).reset_index(drop=True)

def classify_at_entry(entry, bh, bl, direction):
    # La clasificación usa el precio realmente ejecutable (open del primer 1m
    # que comienza en/después del cierre 15m), no el close previo ni el futuro.
    if entry > bh: return "BREAKOUT_ALREADY_OCCURRED"
    if entry < bl: return "BREAKDOWN_ALREADY_OCCURRED"
    return "PRE_BREAKOUT"

def first_touch(post, direction, target, stop):
    # Cada barra debe comenzar en o después de la entrada. Si TP y SL aparecen
    # en la misma vela OHLC, el orden es desconocido y se etiqueta ambiguo.
    for r in post.itertuples():
        good = r.high >= target if direction == "LONG" else r.low <= target
        bad  = r.low <= stop if direction == "LONG" else r.high >= stop
        if good and bad: return "AMBIGUO_MISMA_VELA"
        if good: return "TP_PRIMERO"
        if bad: return "SL_PRIMERO"
    return "NINGUNO_EN_VENTANA"

def pressure_proxy(m):
    # Proxy OHLCV únicamente; no es Delta/CVD real.
    if len(m) < 10: return {}
    a = m.tail(15)
    up = float(m.loc[m.close > m.open, "quotevol"].sum())
    dn = float(m.loc[m.close < m.open, "quotevol"].sum())
    total = up + dn
    prior = m.iloc[-30:-15] if len(m) >= 30 else m.iloc[:-15]
    vr = float(a.quotevol.mean()/prior.quotevol.mean()) if len(prior) and prior.quotevol.mean() > 0 else np.nan
    return {
        "pressure_proxy_pct": (up-dn)/total*100 if total else np.nan,
        "m1_volume_ratio": vr,
        "m1_return15_pct": (a.close.iloc[-1]/a.open.iloc[0]-1)*100,
        "pre_bars_1m": len(m)
    }

def main():
    universe = pd.read_csv("universo_contratos.csv")
    if "symbol" not in universe.columns: raise RuntimeError("Falta columna symbol en universo_contratos.csv")
    qcol = next((c for c in ("quoteVol24h_usdt","quoteVol24h","quote_volume_24h") if c in universe.columns), None)
    if qcol and MIN_QV > 0:
        universe = universe[pd.to_numeric(universe[qcol], errors="coerce").fillna(0) >= MIN_QV]
    if MAX_SYMBOLS: universe = universe.head(MAX_SYMBOLS)
    now = int(datetime.now(timezone.utc).timestamp()*1000)
    start = now - DAYS*86400000
    candidates, coverage, errors = [], [], []
    for ix, r in enumerate(universe.itertuples(index=False), 1):
        sym = str(getattr(r, "symbol"))
        try:
            d = fetch(sym, "15m", start, now)
            qv = float(getattr(r, qcol, 0) or 0) if qcol else 0
            coverage.append({"symbol":sym, "asset_class":asset_class(sym), "bars15m":len(d), "quotevol24h_usdt":qv})
            if len(d) < 120: continue
            f = add_features(d)
            for i in range(100, len(f)-2):
                z = f.iloc[i]
                vals = [z.base_high,z.base_low,z.atr,z.atr_ratio,z.base_pct,z.vol_ratio,z.range_atr,z.close_pos]
                if not np.isfinite(vals).all() or z.base_low <= 0 or z.atr <= 0: continue
                # Candidato en base comprimida; no exige volumen alto.
                if z.base_pct > 5.0 or z.atr_ratio > 1.15: continue
                signal_time = int(z.time) + 15*60000
                for direction in ("LONG","SHORT"):
                    near = (z.base_high-z.close <= 0.9*z.atr and z.close >= z.base_low) if direction=="LONG" else (z.close-z.base_low <= 0.9*z.atr and z.close <= z.base_high)
                    early_push = z.range_atr >= 0.70 and (z.close_pos >= 0.58 if direction=="LONG" else z.close_pos <= 0.42)
                    if not (near or early_push): continue
                    candidates.append({
                        "symbol":sym,"asset_class":asset_class(sym),"direction":direction,
                        "signal_time":signal_time,"base_high":float(z.base_high),"base_low":float(z.base_low),
                        "atr15":float(z.atr),"base_pct":float(z.base_pct),
                        "atr_compression_ratio":float(z.atr_ratio),"vol15_ratio":float(z.vol_ratio),
                        "range15_atr":float(z.range_atr),"close_position":float(z.close_pos),
                        "quotevol24h_usdt":qv
                    })
            if ix % 25 == 0: print(f"15m {ix}/{len(universe)}; candidatos={len(candidates)}")
        except Exception as e:
            errors.append({"symbol":sym,"stage":"15m","error":str(e)[:250]})
    cand = dedup_candidates(pd.DataFrame(candidates), MAX_CAND)
    if cand.empty: raise RuntimeError("No hay candidatos; revisar universo/API.")
    print(f"Candidatos seleccionados: {len(cand)}")
    records = []
    for ix, r in enumerate(cand.itertuples(index=False), 1):
        try:
            # Descarga solo histórico previo a señal y ventana posterior fija.
            m = fetch(r.symbol, "1min", max(start, r.signal_time-60*60000),
                      min(now, r.signal_time+WINDOW_MIN*60000))
            pre = m[m.time < r.signal_time]
            post_all = m[m.time >= r.signal_time]
            # Primera vela 1m que abre en/después de signal_time: su open es precio ejecutable.
            if post_all.empty:
                errors.append({"symbol":r.symbol,"stage":"entry_1m","error":"Sin vela 1m posterior a señal"}); continue
            entry_bar = post_all.iloc[0]
            entry_time = int(entry_bar.time)
            entry_price = float(entry_bar.open)
            if entry_time < r.signal_time:
                raise RuntimeError("Vela de entrada anterior a señal")
            # Las etiquetas usan exclusivamente barras posteriores a la vela de entrada,
            # incluyendo la vela de entrada desde su open, nunca velas pre-señal.
            future = post_all[(post_all.time >= entry_time) & (post_all.time < r.signal_time+WINDOW_MIN*60000)]
            state = classify_at_entry(entry_price, r.base_high, r.base_low, r.direction)
            # Objetivo/stop anclados al precio de entrada, no a un nivel histórico ya cruzado.
            target = entry_price + 0.5*r.atr15 if r.direction=="LONG" else entry_price - 0.5*r.atr15
            stop = entry_price - 0.5*r.atr15 if r.direction=="LONG" else entry_price + 0.5*r.atr15
            label = first_touch(future, r.direction, target, stop) if state=="PRE_BREAKOUT" else "SEPARATE_BREAKOUT_COHORT"
            # La presión solo usa velas 1m cerradas cuyo timestamp sea estrictamente anterior a señal.
            pressure = pressure_proxy(pre)
            rec = r._asdict()
            rec.update(pressure)
            rec.update({
                "entry_time":entry_time,"entry_price":entry_price,"entry_state":state,
                "target_price":target,"stop_price":stop,"label":label,
                "post_bars_1m":len(future),
                "last_post_bar_time":int(future.time.max()) if len(future) else np.nan,
                "window_complete": bool(len(future)>0 and int(future.time.max()) >= r.signal_time+(WINDOW_MIN-2)*60000),
                "target_previously_crossed_excluded":False
            })
            records.append(rec)
        except Exception as e:
            errors.append({"symbol":r.symbol,"stage":"1m","error":str(e)[:250]})
        if ix % 25 == 0: print(f"1m {ix}/{len(cand)}")
    raw = pd.DataFrame(records)
    if raw.empty: raise RuntimeError("No se procesaron ventanas 1m.")
    # Solo cohortes PRE_BREAKOUT participan en evaluación de anticipación.
    ts = np.sort(raw.signal_time.unique())
    c1 = ts[min(len(ts)-1, int(len(ts)*0.60))]
    c2 = ts[min(len(ts)-1, int(len(ts)*0.80))]
    raw["period"] = np.where(raw.signal_time<c1,"TRAIN",np.where(raw.signal_time<c2,"VALIDATION","TEST"))
    raw["R0_base"] = True
    raw["R1_pressure_aligned"] = np.where(raw.direction=="LONG", raw.pressure_proxy_pct>=15, raw.pressure_proxy_pct<=-15)
    raw["R2_volume"] = raw.m1_volume_ratio >= 1.30
    raw["R3_momentum"] = np.where(raw.direction=="LONG", raw.m1_return15_pct>0, raw.m1_return15_pct<0)
    raw["R4_combo"] = raw.R1_pressure_aligned.fillna(False) & raw.R2_volume.fillna(False) & raw.R3_momentum.fillna(False)
    raw.to_csv(f"{OUT}/muestras_fase8.csv", index=False)
    metrics = []
    for period in ("TRAIN","VALIDATION","TEST"):
      for cohort in ("PRE_BREAKOUT","BREAKOUT_ALREADY_OCCURRED","BREAKDOWN_ALREADY_OCCURRED"):
       for asset in sorted(raw.asset_class.dropna().unique()):
        for direction in ("LONG","SHORT"):
         sub = raw[(raw.period==period)&(raw.entry_state==cohort)&(raw.asset_class==asset)&(raw.direction==direction)]
         for rule in ("R0_base","R1_pressure_aligned","R2_volume","R3_momentum","R4_combo"):
          z = sub[sub[rule].fillna(False)]
          n = len(z)
          metrics.append({
            "period":period,"entry_state":cohort,"asset_class":asset,"direction":direction,"rule":rule,"n":n,
            "tp_first_rate":(z.label=="TP_PRIMERO").mean() if n else np.nan,
            "sl_first_rate":(z.label=="SL_PRIMERO").mean() if n else np.nan,
            "same_candle_ambiguous_rate":(z.label=="AMBIGUO_MISMA_VELA").mean() if n else np.nan,
            "no_touch_rate":(z.label=="NINGUNO_EN_VENTANA").mean() if n else np.nan,
            "incomplete_window_rate":(~z.window_complete.astype(bool)).mean() if n else np.nan,
            "symbols":z.symbol.nunique()
          })
    pd.DataFrame(metrics).to_csv(f"{OUT}/metricas_fase8.csv", index=False)
    raw.groupby(["period","asset_class","direction","entry_state","label"],dropna=False).agg(
        n=("symbol","size"),symbols=("symbol","nunique")).reset_index().to_csv(
        f"{OUT}/distribucion_fase8.csv",index=False)
    pd.DataFrame(coverage).to_csv(f"{OUT}/cobertura_contratos.csv",index=False)
    pd.DataFrame(errors,columns=["symbol","stage","error"]).to_csv(f"{OUT}/errores.csv",index=False)
    with open(f"{OUT}/LEEME_RESULTADOS.txt","w",encoding="utf-8") as w:
        w.write("FASE 8 — AUDITORÍA DE ETIQUETAS Y CORRECCIÓN DE FUGA TEMPORAL\n")
        w.write(f"UTC ejecución: {datetime.now(timezone.utc).isoformat()}\n")
        w.write(f"Contratos considerados: {len(universe)}; candidatos seleccionados: {len(cand)}; muestras procesadas: {len(raw)}; errores: {len(errors)}.\n")
        w.write(f"Ventana futura: {WINDOW_MIN} minutos; corte cronológico TRAIN < {datetime.fromtimestamp(c1/1000,timezone.utc).isoformat()}; VALIDATION < {datetime.fromtimestamp(c2/1000,timezone.utc).isoformat()}; TEST restante.\n")
        w.write("Precio de entrada: open de la primera vela 1m cuyo timestamp es igual o posterior al cierre de la vela 15m que genera la señal.\n")
        w.write("Las etiquetas usan exclusivamente velas 1m desde la entrada hasta el horizonte fijo; objetivo y stop están anclados al precio de entrada.\n")
        w.write("PRE_BREAKOUT se evalúa separadamente de rupturas/bajadas ya ocurridas al precio de entrada. Las cohortes ya rotas no cuentan como anticipación.\n")
        w.write("Si TP y SL aparecen en la misma vela 1m, se marca AMBIGUO_MISMA_VELA; no se inventa el orden. NINGUNO_EN_VENTANA se conserva explícitamente.\n")
        w.write("La presión es proxy OHLCV, NO Delta/CVD real ni prueba de actividad institucional. Reglas congeladas; no optimizar con TEST.\n")
        w.write("Clasificación de activos heurística. Universo de contratos OPEN actuales: posible sesgo de supervivencia. Sin fees, slippage, funding, OI ni libro de órdenes.\n")
        w.write("Muestras con ventana incompleta se marcan y deben excluirse de la evaluación principal. Esto no es un backtest de rentabilidad.\n")
        w.write("Investigación solamente: no opera, no envía Telegram, no usa claves privadas y no modifica V7.\n")
    print("FASE 8 COMPLETADA")
    print(pd.DataFrame(metrics).query("period=='TEST' and entry_state=='PRE_BREAKOUT'").to_string(index=False))

if __name__ == "__main__":
    main()

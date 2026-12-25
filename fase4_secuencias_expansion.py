#!/usr/bin/env python3
# FASE 4 — secuencias de base -> ruptura -> retesteo -> expansion.
# Investigación retrospectiva únicamente. No opera, no envía Telegram ni modifica V7.
import os, time
from datetime import datetime, timezone
import requests
import numpy as np
import pandas as pd

BASE_URL = "https://fapi.bitunix.com"
DAYS = int(os.getenv("DAYS", "30"))
MAX_SYMBOLS = int(os.getenv("MAX_SYMBOLS", "0"))
MIN_QUOTEVOL = float(os.getenv("MIN_QUOTEVOL", "0"))
PAUSE = float(os.getenv("PAUSE", "0.13"))
OUT = "resultados_fase4"
os.makedirs(OUT, exist_ok=True)
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 phase4-sequence-research"})

def get_json(path, params=None):
    r = S.get(BASE_URL + path, params=params, timeout=25)
    r.raise_for_status()
    j = r.json()
    if isinstance(j, dict) and j.get("code") not in (None, 0, "0", "00000"):
        raise RuntimeError(f"API code={j.get('code')} msg={j.get('msg')}")
    return j

def rows_from(j):
    if isinstance(j, dict):
        d = j.get("data", [])
        if isinstance(d, dict):
            for k in ("list", "rows", "result", "klines"):
                if isinstance(d.get(k), list): return d[k]
        if isinstance(d, list): return d
    return j if isinstance(j, list) else []

def val(x, *keys, default=None):
    for k in keys:
        if k in x and x[k] not in (None, ""):
            try: return float(x[k])
            except Exception: pass
    return default

def fetch(symbol, start):
    got = []
    end = int(datetime.now(timezone.utc).timestamp() * 1000)
    for _ in range(30):
        j = get_json("/api/v1/futures/market/kline",
                     {"symbol": symbol, "interval": "15m", "limit": 200, "endTime": end})
        rr = rows_from(j)
        if not rr: break
        page = []
        for x in rr:
            if not isinstance(x, dict): continue
            t = val(x, "time", "timestamp", "openTime")
            o = val(x, "open", "o"); h = val(x, "high", "h")
            l = val(x, "low", "l"); c = val(x, "close", "c")
            q = val(x, "quoteVol", "quoteVolume", "quote_vol", "turnover", "amount", default=0)
            if None not in (t, o, h, l, c):
                page.append((int(t), o, h, l, c, q or 0))
        if not page: break
        got.extend(page)
        oldest = min(x[0] for x in page)
        if oldest <= start: break
        end = oldest - 1
        time.sleep(PAUSE)
    if not got: return pd.DataFrame()
    d = pd.DataFrame(got, columns=["time", "open", "high", "low", "close", "quotevol"])
    return d.drop_duplicates("time").sort_values("time").query("time >= @start").reset_index(drop=True)

def features(d):
    prev = d.close.shift(1)
    tr = pd.concat([(d.high-d.low), (d.high-prev).abs(), (d.low-prev).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()
    atr_long = tr.rolling(56).mean()
    f = pd.DataFrame(index=d.index)
    f["atr_pct"] = atr / d.close * 100
    f["atr_ratio"] = atr / atr_long.replace(0, np.nan)
    # La base se mide usando únicamente las 16 velas COMPLETAS anteriores.
    f["base_high"] = d.high.shift(1).rolling(16).max()
    f["base_low"] = d.low.shift(1).rolling(16).min()
    f["base_range_pct"] = (f.base_high / f.base_low - 1) * 100
    f["base_mid"] = (f.base_high + f.base_low) / 2
    med = d.quotevol.shift(1).rolling(20).median()
    f["vol_ratio"] = d.quotevol / med.replace(0, np.nan)
    f["range_vs_atr"] = (d.high-d.low) / atr.replace(0, np.nan)
    span = (d.high-d.low).replace(0, np.nan)
    f["body_frac"] = (d.close-d.open).abs() / span
    f["close_pos"] = (d.close-d.low) / span
    f["upper_wick"] = (d.high-d[["open","close"]].max(axis=1)) / span
    f["lower_wick"] = (d[["open","close"]].min(axis=1)-d.low) / span
    # Compresión de volumen: promedio de últimas 4 velas vs 16 anteriores.
    f["vol_dryup"] = d.quotevol.shift(1).rolling(4).mean() / d.quotevol.shift(5).rolling(16).mean().replace(0, np.nan)
    # Expansión de rango: rango actual frente a ATR14.
    return f

def first_touch(future, direction, entry, tp_pct, sl_pct):
    tp = entry * (1 + tp_pct/100) if direction == "LONG" else entry * (1 - tp_pct/100)
    sl = entry * (1 - sl_pct/100) if direction == "LONG" else entry * (1 + sl_pct/100)
    for _, c in future.iterrows():
        if direction == "LONG":
            hit_tp = c.high >= tp; hit_sl = c.low <= sl
        else:
            hit_tp = c.low <= tp; hit_sl = c.high >= sl
        if hit_tp and hit_sl: return "AMBIGUO_MISMA_VELA"
        if hit_tp: return "TP_PRIMERO"
        if hit_sl: return "SL_PRIMERO"
    return "NINGUNO"

def classify_events(d, f):
    events = []
    # Recorre cierres de vela. La ruptura se confirma al cierre; entrada simulada
    # a la apertura de la vela siguiente, nunca al cierre ya conocido.
    for i in range(100, len(d)-17):
        z = f.iloc[i]
        if not np.isfinite(z[["base_high","base_low","base_range_pct","atr_pct","atr_ratio","vol_ratio","range_vs_atr"]]).all():
            continue
        # Filtro fijo de base: rango de 4h <= 4.5% y ATR14/ATR56 <= 1.05.
        base_ok = (z.base_range_pct <= 4.5 and z.atr_ratio <= 1.05)
        if not base_ok: continue
        close = float(d.close.iloc[i]); atr_abs = float(z.atr_pct) * close / 100
        pad = max(0.10 * atr_abs, close * 0.0005)
        for direction in ("LONG", "SHORT"):
            broke = close > z.base_high + pad if direction == "LONG" else close < z.base_low - pad
            if not broke: continue
            # Reglas de ruptura fijadas antes de observar TEST.
            vol_confirm = z.vol_ratio >= 1.30
            range_confirm = z.range_vs_atr >= 1.15
            strong_close = z.close_pos >= 0.70 if direction == "LONG" else z.close_pos <= 0.30
            wick_ok = z.upper_wick <= 0.45 if direction == "LONG" else z.lower_wick <= 0.45
            # Ruptura temprana: exige al menos volumen o expansión de rango.
            breakout = (vol_confirm or range_confirm) and strong_close and wick_ok
            # Anti-persecución: evita vela >2.5 ATR o cierre alejado >1.5 ATR del nivel.
            dist_atr = (close-z.base_high)/atr_abs if direction == "LONG" else (z.base_low-close)/atr_abs
            anti_chase = z.range_vs_atr <= 2.5 and dist_atr <= 1.5
            if not breakout: continue
            entry_i = i + 1
            entry = float(d.open.iloc[entry_i])
            if not np.isfinite(entry) or entry <= 0: continue
            # Retesteo: durante las siguientes 8 velas (2h), precio visita la zona
            # de nivel +/- 0.25 ATR y cierra nuevamente del lado de ruptura.
            level = float(z.base_high if direction == "LONG" else z.base_low)
            retest_idx = None
            for j in range(entry_i, min(entry_i+8, len(d))):
                c = d.iloc[j]
                near = (c.low <= level + 0.25*atr_abs and c.low >= level - 0.50*atr_abs) if direction == "LONG" else (c.high >= level - 0.25*atr_abs and c.high <= level + 0.50*atr_abs)
                held = c.close > level if direction == "LONG" else c.close < level
                if near and held:
                    retest_idx = j; break
            # Resultados desde entrada inicial, horizontes 1h y 4h.
            for horizon, bars in (("1h",4),("4h",16)):
                future = d.iloc[entry_i:entry_i+bars]
                if len(future) < bars: continue
                if direction == "LONG":
                    mfe = (future.high.max()/entry-1)*100
                    mae = (future.low.min()/entry-1)*100
                    endret = (future.close.iloc[-1]/entry-1)*100
                else:
                    mfe = (entry/future.low.min()-1)*100
                    mae = (entry/future.high.max()-1)*100
                    endret = (entry/future.close.iloc[-1]-1)*100
                events.append({
                    "symbol": None, "direction": direction, "horizon": horizon,
                    "candidate_i": i, "entry_i": entry_i, "candidate_time_ms": int(d.time.iloc[i]),
                    "entry_time_ms": int(d.time.iloc[entry_i]), "entry": entry,
                    "base_range_pct": float(z.base_range_pct), "atr_ratio": float(z.atr_ratio),
                    "vol_ratio": float(z.vol_ratio), "range_vs_atr": float(z.range_vs_atr),
                    "body_frac": float(z.body_frac), "close_pos": float(z.close_pos),
                    "upper_wick": float(z.upper_wick), "lower_wick": float(z.lower_wick),
                    "dist_atr": float(dist_atr), "base_ok": int(base_ok),
                    "vol_confirm": int(vol_confirm), "range_confirm": int(range_confirm),
                    "anti_chase": int(anti_chase), "retest": int(retest_idx is not None),
                    "retest_delay_bars": (retest_idx-entry_i) if retest_idx is not None else np.nan,
                    "mfe_pct": float(mfe), "mae_pct": float(mae), "close_return_pct": float(endret),
                    "hit5": int(mfe >= 5), "adverse2": int(mae <= -2),
                    "tp2_sl1_first": first_touch(future, direction, entry, 2, 1),
                    "tp5_sl2_first": first_touch(future, direction, entry, 5, 2),
                })
    return events

def summarize(raw, group, filename):
    if raw.empty: return
    g = raw.groupby(group, dropna=False).agg(
        n=("symbol","size"), symbols=("symbol","nunique"),
        hit5_rate=("hit5","mean"), adverse2_rate=("adverse2","mean"),
        median_mfe=("mfe_pct","median"), median_mae=("mae_pct","median"),
        tp2_sl1=("tp2_sl1_first", lambda x: (x=="TP_PRIMERO").mean()),
        sl1_first=("tp2_sl1_first", lambda x: (x=="SL_PRIMERO").mean()),
        ambiguous_2_1=("tp2_sl1_first", lambda x: (x=="AMBIGUO_MISMA_VELA").mean()),
        tp5_sl2=("tp5_sl2_first", lambda x: (x=="TP_PRIMERO").mean()),
        sl2_first=("tp5_sl2_first", lambda x: (x=="SL_PRIMERO").mean()),
    ).reset_index()
    g.to_csv(f"{OUT}/{filename}", index=False)

def main():
    u = pd.read_csv("universo_contratos.csv")
    u = u[(u.symbol.astype(str).str.endswith("USDT")) &
          (u.quoteVol24h_usdt.fillna(0) >= MIN_QUOTEVOL)]
    if MAX_SYMBOLS > 0: u = u.head(MAX_SYMBOLS)
    start = int(datetime.now(timezone.utc).timestamp()*1000) - DAYS*86400000
    all_events, errors, coverage = [], [], []
    total = len(u)
    for n, r in enumerate(u.itertuples(index=False), 1):
        sym = str(r.symbol)
        try:
            d = fetch(sym, start)
            coverage.append({"symbol":sym, "candles":len(d),
                             "quoteVol24h_usdt":getattr(r,"quoteVol24h_usdt",np.nan)})
            if len(d) < 120:
                print(f"[{n}/{total}] {sym}: histórico insuficiente {len(d)}")
                continue
            f = features(d)
            ev = classify_events(d, f)
            for x in ev:
                x["symbol"] = sym
                # Bucket de liquidez usando volumen 24h del universo.
                qv = float(getattr(r,"quoteVol24h_usdt",0) or 0)
                x["liquidity_bucket"] = ("baja" if qv < 300000 else
                                         "media" if qv < 2000000 else
                                         "alta" if qv < 10000000 else "muy_alta")
            all_events.extend(ev)
            print(f"[{n}/{total}] {sym}: {len(d)} velas; eventos={len(ev)}")
        except Exception as e:
            errors.append({"symbol":sym,"error":str(e)[:500]})
            print(f"[{n}/{total}] ERROR {sym}: {e}")
    raw = pd.DataFrame(all_events)
    if raw.empty: raise RuntimeError("No se detectaron eventos. Revisar API, universo o periodo.")
    unique = sorted(raw.candidate_time_ms.unique())
    cutoff = unique[max(0, min(len(unique)-1, int(len(unique)*0.70)))]
    raw["period"] = np.where(raw.candidate_time_ms < cutoff, "TRAIN", "TEST")
    raw["event_type"] = np.where(raw.retest==1, "ruptura_con_retesteo", "ruptura_sin_retesteo")
    raw["anti_chase_status"] = np.where(raw.anti_chase==1, "no_perseguida", "extendida")
    raw.to_csv(f"{OUT}/eventos_fase4.csv", index=False)
    summarize(raw, ["period","direction","horizon"], "resumen_train_test.csv")
    summarize(raw, ["period","direction","horizon","event_type"], "ruptura_vs_retesteo.csv")
    summarize(raw, ["period","direction","horizon","anti_chase_status"], "anti_persecucion.csv")
    summarize(raw, ["period","direction","horizon","liquidity_bucket"], "liquidez.csv")
    summarize(raw, ["period","direction","horizon","tp2_sl1_first"], "primer_toque_tp2_sl1.csv")
    pd.DataFrame(coverage).to_csv(f"{OUT}/cobertura.csv", index=False)
    pd.DataFrame(errors, columns=["symbol","error"]).to_csv(f"{OUT}/errores.csv", index=False)
    with open(f"{OUT}/LEEME_RESULTADOS.txt","w",encoding="utf-8") as w:
        w.write("FASE 4 — BASE -> RUPTURA -> RETESTEO -> EXPANSION\n")
        w.write(f"Contratos considerados: {total}; eventos: {len(raw)}; errores: {len(errors)}\n")
        w.write(f"Corte cronologico TRAIN/TEST UTC: {datetime.fromtimestamp(cutoff/1000,timezone.utc).isoformat()}\n")
        w.write("Reglas fijas: base = rango previo de 16 velas <=4.5% y ATR14/ATR56 <=1.05. "
                "Ruptura al cierre fuera del rango con margen 0.10 ATR; confirmacion por volumen >=1.30x "
                "o rango >=1.15 ATR, cierre direccional y mecha opuesta <=45%.\n")
        w.write("Anti-persecucion: rango de vela <=2.5 ATR y distancia al nivel <=1.5 ATR. "
                "Retesteo: visita nivel +/- tolerancia 0.25-0.50 ATR y cierre defendiendo dentro de 8 velas.\n")
        w.write("Entrada simulada a apertura de vela siguiente. Horizontes 1h/4h. TP/SL por primer toque: "
                "TP2/SL1 y TP5/SL2. Si TP y SL ocurren en la misma vela 15m, se marca AMBIGUO_MISMA_VELA "
                "porque OHLC no permite saber el orden; no se cuenta como TP ni SL primero.\n")
        w.write("TRAIN primeras fechas 70%, TEST ultimas 30%. Umbrales predefinidos, no optimizados en TEST. "
                "Eventos solapados pueden existir; los resultados no son una estrategia rentable demostrada.\n")
        w.write("Limitaciones: datos 15m, no captura el orden intravela; sin comisiones, slippage, funding, "
                "OI, liquidaciones ni libro. Universo de contratos OPEN actuales (sesgo de supervivencia). "
                "Los instrumentos pueden incluir derivados de activos no cripto; el bucket de liquidez no "
                "clasifica por clase de activo. Volumen OHLCV no demuestra actividad institucional.\n")
    print("FASE 4 COMPLETADA")
    print(pd.read_csv(f"{OUT}/resumen_train_test.csv").to_string(index=False))

if __name__ == "__main__":
    main()

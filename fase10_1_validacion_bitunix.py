#!/usr/bin/env python3
"""V10.1.2 — métricas corregidas, muestreo no solapado y solo cripto. Solo investigación."""
import argparse, time
from pathlib import Path
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import requests

BASE="https://fapi.bitunix.com"
OUT=Path("v10_1_2_resultados")
CACHE=OUT/"por_contrato_v10_1_2"
STEP=900_000
SESSION=requests.Session()
SESSION.headers["User-Agent"]="Bitunix-V10.1.2-Research/1.2"

def api(path, params=None):
    for attempt in range(7):
        try:
            r=SESSION.get(BASE+path, params=params or {}, timeout=35)
            if r.status_code==429 or r.status_code>=500:
                time.sleep(min(20, 1.5**attempt)); continue
            r.raise_for_status()
            obj=r.json()
            if str(obj.get("code","0")) not in ("0","200"):
                raise RuntimeError(f"Bitunix API {obj.get('code')}: {obj.get('msg')}")
            return obj.get("data")
        except Exception:
            if attempt==6: raise
            time.sleep(min(20, 1.5**attempt))
    return None

def as_list(x): return x if isinstance(x,list) else []
def number(x, default=np.nan):
    try: return float(x)
    except (TypeError,ValueError): return default

def get_universe(minvol, limit):
    pairs=as_list(api("/api/v1/futures/market/trading_pairs"))
    ticks=as_list(api("/api/v1/futures/market/tickers"))
    tickmap={x.get("symbol"):x for x in ticks}
    items=[]
    for p in pairs:
        symbol=p.get("symbol","")
        tick=tickmap.get(symbol,{})
        qvol=number(tick.get("quoteVol"),0)
        status=str(p.get("symbolStatus",p.get("status",""))).upper()
        base=str(p.get("base","")).upper()
        commodity_tokens=("XAU","XAG","GOLD","SILVER","OIL","WTI","BRENT","CRUDE","NATGAS","NGAS","COPPER")
        commodity_symbols=("PAXGUSDT","XAUTUSDT","XAUUSDT","XAGUSDT","XPTUSDT","XPDUSDT")
        is_commodity=(any(token in base for token in commodity_tokens) or symbol.upper() in commodity_symbols)
        if symbol.endswith("USDT") and status=="OPEN" and qvol>=minvol and not is_commodity:
            items.append({"symbol":symbol,"base":base,"quoteVol24h":qvol})
    items.sort(key=lambda x:x["quoteVol24h"],reverse=True)
    return items[:limit] if limit else items

def download_klines(symbol, days):
    now=(int(time.time()*1000)//STEP)*STEP
    start=now-days*86_400_000
    cursor=now
    records={}
    for _ in range(1000):
        if cursor<=start: break
        data=as_list(api("/api/v1/futures/market/kline",{
            "symbol":symbol,"interval":"15m","endTime":cursor,"limit":200}))
        if not data: break
        page_times=[]
        for item in data:
            try:
                ts=int(item["time"])
                if start<=ts<now:
                    page_times.append(ts)
                    records[ts]={"time":ts, **{k:number(item.get(k),0) for k in
                        ("open","high","low","close","quoteVol","baseVol")}}
            except (KeyError,TypeError,ValueError):
                continue
        if not page_times: break
        oldest=min(page_times)
        if oldest>=cursor: break
        cursor=oldest
        time.sleep(0.035)
    if not records: return pd.DataFrame()
    return pd.DataFrame(sorted(records.values(),key=lambda z:z["time"])).drop_duplicates("time").reset_index(drop=True)

def add_features(d):
    c,h,l,o,q=(d[k].to_numpy(dtype=float) for k in ("close","high","low","open","quoteVol"))
    prev=np.r_[np.nan,c[:-1]]
    tr=np.maximum.reduce([h-l,np.abs(h-prev),np.abs(l-prev)])
    d["atr14"]=pd.Series(tr).rolling(14).mean().to_numpy()
    d["atr56"]=pd.Series(tr).rolling(56).mean().to_numpy()
    d["atr_pct"]=100*d.atr14.to_numpy()/c
    d["atr_ratio"]=d.atr14.to_numpy()/d.atr56.to_numpy()
    d["ret15"]=100*pd.Series(c).pct_change().to_numpy()
    d["ret60"]=100*pd.Series(c).pct_change(4).to_numpy()
    d["ret240"]=100*pd.Series(c).pct_change(16).to_numpy()
    d["base_high"]=pd.Series(h).shift(1).rolling(16).max().to_numpy()
    d["base_low"]=pd.Series(l).shift(1).rolling(16).min().to_numpy()
    d["base_pct"]=100*(d.base_high.to_numpy()-d.base_low.to_numpy())/c
    d["vol_ratio"]=q/pd.Series(q).shift(1).rolling(20).median().replace(0,np.nan).to_numpy()
    d["close_location"]=(c-l)/np.where(h!=l,h-l,np.nan)
    signed=np.sign(c-o)*q
    d["pressure_proxy"]=pd.Series(signed).rolling(4).sum().to_numpy()/np.where(pd.Series(q).rolling(4).sum().to_numpy()==0,np.nan,pd.Series(q).rolling(4).sum().to_numpy())
    return d

def first_touch_codes(highs, lows, entry, side, target, stop):
    # Vectorized over decision timestamps; candle with both levels touched is conservatively SL.
    n=len(entry); code=np.zeros(n,dtype=np.int8); unresolved=np.ones(n,dtype=bool)
    for k in range(highs.shape[1]):
        if side=="LONG":
            hit_sl=lows[:,k] <= entry*(1-stop/100)
            hit_tp=highs[:,k] >= entry*(1+target/100)
        else:
            hit_sl=highs[:,k] >= entry*(1+stop/100)
            hit_tp=lows[:,k] <= entry*(1-target/100)
        both=unresolved & hit_sl & hit_tp
        sl=unresolved & hit_sl & ~hit_tp
        tp=unresolved & hit_tp & ~hit_sl
        code[both]=3; code[sl]=1; code[tp]=2
        unresolved &= ~(both|sl|tp)
    return code

def symbol_summary(d, symbol, asset, sl_pct, start_ms, end_ms):
    n=len(d)
    if n<100: return []
    # Every decision uses the just-closed 15m candle; future windows start on the next candle.
    idx=np.arange(80,n-16)
    c=d.close.to_numpy(float); h=d.high.to_numpy(float); lo=d.low.to_numpy(float)
    valid=np.isfinite(d.atr_pct.to_numpy(float)[idx]) & (c[idx]>0)
    idx=idx[valid]
    if not len(idx): return []
    future_h=np.lib.stride_tricks.sliding_window_view(h[1:],16)[idx]
    future_l=np.lib.stride_tricks.sliding_window_view(lo[1:],16)[idx]
    entry=c[idx]
    times=d.time.to_numpy(np.int64)[idx]
    # Fixed chronological calendar split, identical for every contract.
    cut1=start_ms+int((end_ms-start_ms)*0.60)
    cut2=start_ms+int((end_ms-start_ms)*0.80)
    purge=16*STEP
    split=np.where(times<cut1-purge,"TRAIN",
          np.where((times>=cut1+purge)&(times<cut2-purge),"VALIDATION",
          np.where(times>=cut2+purge,"TEST","PURGED")))
    feat_names=["atr_pct","atr_ratio","base_pct","vol_ratio","close_location","ret15","ret60","ret240","pressure_proxy"]
    feats={k:d[k].to_numpy(float)[idx] for k in feat_names}
    rows=[]
    for horizon in (4,16):
        fh=future_h[:,:horizon]; fl=future_l[:,:horizon]
        maxh=np.max(fh,axis=1); minl=np.min(fl,axis=1)
        for side in ("LONG","SHORT"):
            # Rendimiento SHORT medido simétricamente desde el precio de entrada.
            mfe=100*(maxh/entry-1) if side=="LONG" else 100*((entry-minl)/entry)
            mae=100*(minl/entry-1) if side=="LONG" else 100*((entry-maxh)/entry)
            mfe=np.maximum(0,mfe); mae=np.minimum(0,mae)
            for target in (3,5,10):
                if side=="LONG":
                    hitmask=fh>=entry[:,None]*(1+target/100)
                    favorable=fh
                else:
                    hitmask=fl<=entry[:,None]*(1-target/100)
                    favorable=fl
                event=hitmask.any(axis=1)
                firstbar=np.where(event,np.argmax(hitmask,axis=1)+1,np.nan)
                codes=first_touch_codes(fh,fl,entry,side,target,sl_pct)
                for sp in ("TRAIN","VALIDATION","TEST"):
                    # Una decisión cada horizonte de velas por símbolo/split:
                    # evita que las ventanas futuras se solapen entre muestras.
                    candidates=np.flatnonzero(split==sp)
                    if not len(candidates): continue
                    keep=np.zeros(len(idx),dtype=bool)
                    keep[candidates[::horizon]]=True
                    sub=keep
                    count=int(sub.sum())
                    if not count: continue
                    ev=event[sub]
                    row={"symbol":symbol,"asset_class":asset,"split":sp,"direction":side,
                         "horizon_bars":horizon,"target_pct":target,"samples":count,
                         "expansions":int(ev.sum()),"expansion_rate_pct":100*float(ev.mean()),
                         "sampling":"NON_OVERLAPPING","decision_spacing_bars":horizon,
                         "mean_mfe_pct":float(np.mean(mfe[sub])),"median_mfe_pct_symbol":float(np.median(mfe[sub])),
                         "mean_mae_pct":float(np.mean(mae[sub])),"median_mae_pct_symbol":float(np.median(mae[sub])),
                         "tp_first_pct":100*float(np.mean(codes[sub]==2)),
                         "sl_first_pct":100*float(np.mean((codes[sub]==1)|(codes[sub]==3))),
                         "ambiguous_pct":100*float(np.mean(codes[sub]==3)),
                         "mean_bars_to_target":float(np.nanmean(firstbar[sub])) if np.any(np.isfinite(firstbar[sub])) else np.nan}
                    for key,vals in feats.items():
                        row["mean_"+key+"_events"]=float(np.nanmean(vals[sub & event])) if np.any(sub & event & np.isfinite(vals)) else np.nan
                        row["mean_"+key+"_controls"]=float(np.nanmean(vals[sub & ~event])) if np.any(sub & ~event & np.isfinite(vals)) else np.nan
                    rows.append(row)
    return rows

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--days",type=int,default=60)
    p.add_argument("--min_quote_vol",type=float,default=0)
    p.add_argument("--max_symbols",type=int,default=0)
    p.add_argument("--sl_pct",type=float,default=2.0)
    a=p.parse_args()
    OUT.mkdir(exist_ok=True); CACHE.mkdir(exist_ok=True)
    universe=get_universe(a.min_quote_vol,a.max_symbols)
    if not universe: raise RuntimeError("No se encontraron contratos perpetuos OPEN USDT.")
    pd.DataFrame(universe).to_csv(OUT/"universo.csv",index=False)
    end_ms=(int(time.time()*1000)//STEP)*STEP
    start_ms=end_ms-a.days*86_400_000
    summaries=[]; coverage=[]; errors=[]; skipped=0
    for pos,item in enumerate(universe,1):
        symbol=item["symbol"]
        cache_file=CACHE/(symbol.replace("/","_")+".csv")
        if cache_file.exists():
            try:
                cached=pd.read_csv(cache_file)
                if not cached.empty:
                    summaries.extend(cached.to_dict("records")); skipped+=1
                    continue
            except Exception: cache_file.unlink(missing_ok=True)
        try:
            d=download_klines(symbol,a.days)
            expected=a.days*96
            pct=min(100,100*len(d)/max(1,expected))
            status="FULL" if pct>=95 else ("PARTIAL" if len(d)>=100 else "INSUFFICIENT")
            coverage.append({"symbol":symbol,"bars15m":len(d),"expected_bars":expected,
                             "coverage_pct":round(pct,2),"status":status})
            if len(d)<100: continue
            d=add_features(d)
            base=(item.get("base") or "").upper()
            asset="CRYPTO_PERPETUAL"
            rows=symbol_summary(d,symbol,asset,a.sl_pct,start_ms,end_ms)
            if rows:
                pd.DataFrame(rows).to_csv(cache_file,index=False)
                summaries.extend(rows)
        except Exception as exc:
            errors.append({"symbol":symbol,"error":str(exc)[:400]})
        if pos%10==0 or pos==len(universe):
            pd.DataFrame(summaries).to_csv(OUT/"metricas_incrementales.csv",index=False)
            pd.DataFrame(coverage).to_csv(OUT/"cobertura.csv",index=False)
            pd.DataFrame(errors).to_csv(OUT/"errores.csv",index=False)
            print(f"{pos}/{len(universe)} contratos | resumenes={len(summaries)} | cacheados={skipped} | errores={len(errors)}",flush=True)
    detail=pd.DataFrame(summaries)
    if not detail.empty:
        # Weighted rates/means are exact across contracts; median column is explicitly macro (median of symbol medians).
        group=["split","asset_class","direction","horizon_bars","target_pct"]
        agg=detail.groupby(group).apply(lambda g:pd.Series({
            "symbols":g.symbol.nunique(),"samples":int(g.samples.sum()),"expansions":int(g.expansions.sum()),
            "expansion_rate_pct":100*g.expansions.sum()/max(1,g.samples.sum()),
            "mean_mfe_pct":np.average(g.mean_mfe_pct,weights=g.samples),
            "median_mfe_pct_symbol_macro":g.median_mfe_pct_symbol.median(),
            "mean_mae_pct":np.average(g.mean_mae_pct,weights=g.samples),
            "median_mae_pct_symbol_macro":g.median_mae_pct_symbol.median(),
            "tp_first_pct":np.average(g.tp_first_pct,weights=g.samples),
            "sl_first_pct":np.average(g.sl_first_pct,weights=g.samples),
            "ambiguous_pct":np.average(g.ambiguous_pct,weights=g.samples),
            "mean_bars_to_target":(np.average(g.loc[g.mean_bars_to_target.notna(),"mean_bars_to_target"],weights=g.loc[g.mean_bars_to_target.notna(),"samples"]) if g.mean_bars_to_target.notna().any() else np.nan)
        }),include_groups=False).reset_index()
        agg.to_csv(OUT/"metricas_por_split.csv",index=False)
        detail.to_csv(OUT/"metricas_por_contrato.csv",index=False)
    pd.DataFrame(coverage).to_csv(OUT/"cobertura.csv",index=False)
    pd.DataFrame(errors).to_csv(OUT/"errores.csv",index=False)
    (OUT/"LEEME_RESULTADOS_V10_1_1.txt").write_text(
      f"""V10.1.2 UTC {datetime.now(timezone.utc).isoformat()}
Contratos universo: {len(universe)} | contratos con resumen: {detail.symbol.nunique() if not detail.empty else 0} | errores: {len(errors)}
Procesamiento incremental por contrato; caché nueva e independiente de V10.1.1.
No se guardan millones de filas individuales: métricas agregadas por símbolo y split.
No hay selección de muestras por MFE futuro. Decisiones no solapadas: cada 4 velas para 1h y cada 16 para 4h.
Primer cruce medido en velas 15m; MFE >= 0; MAE <= 0; vela ambigua TP/SL contada conservadoramente como SL.
TRAIN/VALIDATION/TEST usan cortes cronológicos fijos con purga de 4h.
Las medianas globales del resumen son medianas de medianas por símbolo (macro), no mediana exacta ponderada.
Limitaciones: solo contratos cripto OPEN actuales, excluyendo materias primas identificables; OHLCV no es Delta/CVD; no reconstruye trades/orderbook/OI/liquidaciones históricos;
sin costes de ejecución; no demuestra rentabilidad. No opera, no manda Telegram y no modifica V7/V10.
""",encoding="utf-8")
    print("V10.1.2 terminada.",flush=True)

if __name__=="__main__": main()

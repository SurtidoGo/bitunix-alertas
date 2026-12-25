#!/usr/bin/env python3
# FASE 9 — separación de características entre TP primero y SL primero.
# Proyecto independiente: no opera, no envía Telegram y no modifica V7.
import os, time, math
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import requests

BASE="https://fapi.bitunix.com"
DAYS=int(os.getenv("DAYS","30"))
MAX_SYMBOLS=int(os.getenv("MAX_SYMBOLS","0"))
MIN_QV=float(os.getenv("MIN_QUOTEVOL","0"))
MAX_CAND=int(os.getenv("MAX_CANDIDATES","1200"))
WINDOW_MIN=int(os.getenv("WINDOW_MIN","90"))
PAUSE=float(os.getenv("PAUSE","0.12"))
OUT="resultados_fase9"
os.makedirs(OUT,exist_ok=True)
S=requests.Session()
S.headers.update({"User-Agent":"Mozilla/5.0 phase9-independent-research"})

def get(path,params):
    for k in range(6):
        try:
            r=S.get(BASE+path,params=params,timeout=35)
            if r.status_code in (429,500,502,503,504):
                time.sleep(1.5*(k+1)); continue
            r.raise_for_status(); j=r.json()
            if isinstance(j,dict) and j.get("code") not in (None,0,"0","00000"):
                raise RuntimeError(str(j))
            return j
        except Exception:
            if k==5: raise
            time.sleep(k+1)
    raise RuntimeError("API sin respuesta")

def rows(j):
    if isinstance(j,dict):
        d=j.get("data",[])
        if isinstance(d,dict):
            for k in ("list","rows","result","klines"):
                if isinstance(d.get(k),list): return d[k]
        if isinstance(d,list): return d
    return j if isinstance(j,list) else []

def fetch(sym,interval,start,end):
    got=[]; cursor=end
    for _ in range(500):
        rr=rows(get("/api/v1/futures/market/kline",{"symbol":sym,"interval":interval,"limit":200,"endTime":cursor}))
        page=[]
        for x in rr:
            if not isinstance(x,dict): continue
            try:
                t=int(float(x.get("time",x.get("timestamp",x.get("openTime")))))
                o=float(x.get("open",x.get("o"))); h=float(x.get("high",x.get("h")))
                l=float(x.get("low",x.get("l"))); c=float(x.get("close",x.get("c")))
                q=float(x.get("quoteVol",x.get("quoteVolume",x.get("quote_vol",x.get("turnover",x.get("amount",0))))) or 0)
                page.append((t,o,h,l,c,q))
            except Exception: pass
        if not page: break
        got.extend(page); oldest=min(x[0] for x in page)
        if oldest<=start or oldest>=cursor: break
        cursor=oldest-1; time.sleep(PAUSE)
    cols=["time","open","high","low","close","quotevol"]
    if not got: return pd.DataFrame(columns=cols)
    return pd.DataFrame(got,columns=cols).drop_duplicates("time").sort_values("time").query("time>=@start and time<=@end").reset_index(drop=True)

def asset_class(sym):
    s=sym.upper()
    if any(k in s for k in ("XAU","XAG","GOLD","SILVER","OIL","BRENT","WTI","CLUSDT")): return "COMMODITY"
    if any(k in s for k in ("NVDA","AAPL","TSLA","MSFT","AMZN","META","GOOG","COIN","MSTR","SOXL","SOXS","SQQQ","QQQ","SPY","DOW","NASDAQ")): return "EQUITY_INDEX"
    return "CRYPTO_OR_OTHER"

def features(d):
    p=d.close.shift()
    tr=pd.concat([d.high-d.low,(d.high-p).abs(),(d.low-p).abs()],axis=1).max(axis=1)
    x=d.copy()
    x["atr"]=tr.rolling(14).mean(); x["atr_slow"]=tr.rolling(56).mean()
    x["atr_ratio"]=x.atr/x.atr_slow.replace(0,np.nan)
    x["base_high"]=x.high.shift().rolling(16).max()
    x["base_low"]=x.low.shift().rolling(16).min()
    x["base_pct"]=(x.base_high/x.base_low-1)*100
    x["range_atr"]=(x.high-x.low)/x.atr.replace(0,np.nan)
    x["close_pos"]=(x.close-x.low)/(x.high-x.low).replace(0,np.nan)
    x["vol_ratio"]=x.quotevol/x.quotevol.shift().rolling(20).median().replace(0,np.nan)
    x["ret15_pct"]=x.close.pct_change()*100
    x["ret60_pct"]=x.close.pct_change(4)*100
    x["edge_dist_long_atr"]=(x.base_high-x.close)/x.atr.replace(0,np.nan)
    x["edge_dist_short_atr"]=(x.close-x.base_low)/x.atr.replace(0,np.nan)
    return x

def dedup(df,cap):
    if df.empty: return df
    kept=[]
    for _,g in df.sort_values("signal_time").groupby(["symbol","direction"]):
        last=-10**30
        for r in g.to_dict("records"):
            if r["signal_time"]-last>=4*3600000:
                kept.append(r); last=r["signal_time"]
    z=pd.DataFrame(kept).sort_values("signal_time").reset_index(drop=True)
    if len(z)<=cap: return z
    bins=min(24,max(1,cap//25))
    z["_bin"]=pd.qcut(np.arange(len(z)),q=min(bins,len(z)),labels=False,duplicates="drop")
    per=max(1,math.ceil(cap/z["_bin"].nunique()))
    return z.groupby("_bin",group_keys=False).head(per).drop(columns="_bin").sort_values("signal_time").head(cap).reset_index(drop=True)

def entry_state(entry,bh,bl,direction):
    # Estado alineado y clasificación contraria son direccionales.
    if direction=="LONG":
        if entry>bh: return "ALIGNED_BREAKOUT_ALREADY_OCCURRED"
        if entry<bl: return "WRONG_SIDE_INVALIDATED"
    else:
        if entry<bl: return "ALIGNED_BREAKDOWN_ALREADY_OCCURRED"
        if entry>bh: return "WRONG_SIDE_INVALIDATED"
    return "PRE_BREAKOUT"

def first_touch(post,direction,target,stop):
    for r in post.itertuples():
        good=r.high>=target if direction=="LONG" else r.low<=target
        bad=r.low<=stop if direction=="LONG" else r.high>=stop
        if good and bad: return "AMBIGUOUS_SAME_1M"
        if good: return "TP_FIRST"
        if bad: return "SL_FIRST"
    return "NO_TOUCH"

def pressure(pre):
    # Proxy de velas 1m cerradas: compara últimos 15m contra 15m anteriores.
    if len(pre)<20: return {}
    a=pre.tail(15); prior=pre.iloc[-30:-15] if len(pre)>=30 else pre.iloc[:-15]
    up=float(a.loc[a.close>a.open,"quotevol"].sum())
    dn=float(a.loc[a.close<a.open,"quotevol"].sum())
    total=up+dn
    return {
      "pressure15_proxy_pct":(up-dn)/total*100 if total else np.nan,
      "m1_vol_ratio_15v15":float(a.quotevol.mean()/prior.quotevol.mean()) if len(prior) and prior.quotevol.mean()>0 else np.nan,
      "m1_return15_pct":float((a.close.iloc[-1]/a.open.iloc[0]-1)*100),
      "m1_range15_pct":float((a.high.max()/a.low.min()-1)*100),
      "pre_m1_bars":len(pre)
    }

def main():
    universe=pd.read_csv("universo_contratos.csv")
    if "symbol" not in universe.columns: raise RuntimeError("Falta symbol en universo_contratos.csv")
    qcol=next((c for c in ("quoteVol24h_usdt","quoteVol24h","quote_volume_24h") if c in universe.columns),None)
    if qcol and MIN_QV>0: universe=universe[pd.to_numeric(universe[qcol],errors="coerce").fillna(0)>=MIN_QV]
    if MAX_SYMBOLS: universe=universe.head(MAX_SYMBOLS)
    now=int(datetime.now(timezone.utc).timestamp()*1000); start=now-DAYS*86400000
    candidates=[]; coverage=[]; errors=[]
    for ix,r in enumerate(universe.itertuples(index=False),1):
      sym=str(getattr(r,"symbol"))
      try:
        d=fetch(sym,"15m",start,now); qv=float(getattr(r,qcol,0) or 0) if qcol else 0
        coverage.append({"symbol":sym,"asset_class":asset_class(sym),"bars15m":len(d),"quotevol24h_usdt":qv})
        if len(d)<120: continue
        f=features(d)
        for i in range(100,len(f)-2):
          z=f.iloc[i]
          vals=[z.base_high,z.base_low,z.atr,z.atr_ratio,z.base_pct,z.vol_ratio,z.range_atr,z.close_pos,z.ret15_pct,z.ret60_pct]
          if not np.isfinite(vals).all() or z.base_low<=0 or z.atr<=0: continue
          if z.base_pct>5.0 or z.atr_ratio>1.15: continue
          signal_time=int(z.time)+900000
          for direction in ("LONG","SHORT"):
            near=(z.base_high-z.close<=0.9*z.atr and z.close>=z.base_low) if direction=="LONG" else (z.close-z.base_low<=0.9*z.atr and z.close<=z.base_high)
            early=(z.range_atr>=0.70 and (z.close_pos>=0.58 if direction=="LONG" else z.close_pos<=0.42))
            if not (near or early): continue
            candidates.append({"symbol":sym,"asset_class":asset_class(sym),"direction":direction,"signal_time":signal_time,
              "base_high":float(z.base_high),"base_low":float(z.base_low),"atr15":float(z.atr),
              "base_pct":float(z.base_pct),"atr_compression_ratio":float(z.atr_ratio),"vol15_ratio":float(z.vol_ratio),
              "range15_atr":float(z.range_atr),"close_position":float(z.close_pos),"ret15_pct":float(z.ret15_pct),
              "ret60_pct":float(z.ret60_pct),"edge_dist_atr":float(z.edge_dist_long_atr if direction=="LONG" else z.edge_dist_short_atr),
              "quotevol24h_usdt":qv})
        if ix%25==0: print(f"15m {ix}/{len(universe)}; candidatos={len(candidates)}")
      except Exception as e: errors.append({"symbol":sym,"stage":"15m","error":str(e)[:250]})
    cand=dedup(pd.DataFrame(candidates),MAX_CAND)
    if cand.empty: raise RuntimeError("No hay candidatos; revisar universo/API.")
    print("Candidatos seleccionados:",len(cand))
    out=[]
    for ix,r in enumerate(cand.itertuples(index=False),1):
      try:
        m=fetch(r.symbol,"1min",max(start,r.signal_time-60*60000),min(now,r.signal_time+WINDOW_MIN*60000))
        pre=m[m.time<r.signal_time]; after=m[m.time>=r.signal_time]
        if after.empty: errors.append({"symbol":r.symbol,"stage":"entry","error":"Sin vela 1m posterior"}); continue
        eb=after.iloc[0]; et=int(eb.time); ep=float(eb.open)
        if et<r.signal_time: raise RuntimeError("Entrada anterior a señal")
        future=after[(after.time>=et)&(after.time<r.signal_time+WINDOW_MIN*60000)]
        state=entry_state(ep,r.base_high,r.base_low,r.direction)
        target=ep+0.5*r.atr15 if r.direction=="LONG" else ep-0.5*r.atr15
        stop=ep-0.5*r.atr15 if r.direction=="LONG" else ep+0.5*r.atr15
        label=first_touch(future,r.direction,target,stop) if state=="PRE_BREAKOUT" else "EXCLUDED_ALREADY_MOVED_OR_INVALIDATED"
        p=pressure(pre); rec=r._asdict(); rec.update(p)
        rec.update({"entry_time":et,"entry_price":ep,"entry_state":state,"target_price":target,"stop_price":stop,
          "label":label,"post_bars_1m":len(future),
          "window_complete":bool(len(future)>0 and int(future.time.max())>=r.signal_time+(WINDOW_MIN-2)*60000)})
        out.append(rec)
      except Exception as e: errors.append({"symbol":r.symbol,"stage":"1m","error":str(e)[:250]})
      if ix%25==0: print(f"1m {ix}/{len(cand)}")
    raw=pd.DataFrame(out)
    if raw.empty: raise RuntimeError("No se procesaron ventanas.")
    ts=np.sort(raw.signal_time.unique()); c1=ts[min(len(ts)-1,int(len(ts)*.60))]; c2=ts[min(len(ts)-1,int(len(ts)*.80))]
    raw["period"]=np.where(raw.signal_time<c1,"TRAIN",np.where(raw.signal_time<c2,"VALIDATION","TEST"))
    raw["pressure_aligned"]=np.where(raw.direction=="LONG",raw.pressure15_proxy_pct>=15,raw.pressure15_proxy_pct<=-15)
    raw["volume_confirmed"]=raw.m1_vol_ratio_15v15>=1.30
    raw["momentum_aligned"]=np.where(raw.direction=="LONG",raw.m1_return15_pct>0,raw.m1_return15_pct<0)
    raw["rule_pressure_volume"]=raw.pressure_aligned.fillna(False)&raw.volume_confirmed.fillna(False)
    raw["rule_pressure_momentum"]=raw.pressure_aligned.fillna(False)&raw.momentum_aligned.fillna(False)
    raw["rule_three_factors"]=raw.pressure_aligned.fillna(False)&raw.volume_confirmed.fillna(False)&raw.momentum_aligned.fillna(False)
    raw.to_csv(f"{OUT}/muestras_fase9.csv",index=False)
    # Descriptivos de características por resultado; sin optimizar umbrales con TEST.
    feats=["base_pct","atr_compression_ratio","vol15_ratio","range15_atr","close_position","ret15_pct","ret60_pct","edge_dist_atr",
           "pressure15_proxy_pct","m1_vol_ratio_15v15","m1_return15_pct","m1_range15_pct"]
    desc=[]
    for period in ("TRAIN","VALIDATION","TEST"):
      z=raw[(raw.period==period)&(raw.entry_state=="PRE_BREAKOUT")&(raw.asset_class=="CRYPTO_OR_OTHER")&raw.window_complete]
      for direction in ("LONG","SHORT"):
       for label in ("TP_FIRST","SL_FIRST","AMBIGUOUS_SAME_1M","NO_TOUCH"):
        g=z[(z.direction==direction)&(z.label==label)]
        row={"period":period,"direction":direction,"label":label,"n":len(g),"symbols":g.symbol.nunique()}
        for f in feats:
         row[f+"_median"]=g[f].median() if len(g) else np.nan
         row[f+"_q25"]=g[f].quantile(.25) if len(g) else np.nan
         row[f+"_q75"]=g[f].quantile(.75) if len(g) else np.nan
        desc.append(row)
    pd.DataFrame(desc).to_csv(f"{OUT}/separacion_caracteristicas.csv",index=False)
    rules=["BASE","PRESSURE_VOLUME","PRESSURE_MOMENTUM","THREE_FACTORS"]
    rulecols={"BASE":None,"PRESSURE_VOLUME":"rule_pressure_volume","PRESSURE_MOMENTUM":"rule_pressure_momentum","THREE_FACTORS":"rule_three_factors"}
    met=[]
    for period in ("TRAIN","VALIDATION","TEST"):
      for direction in ("LONG","SHORT"):
       z=raw[(raw.period==period)&(raw.entry_state=="PRE_BREAKOUT")&(raw.asset_class=="CRYPTO_OR_OTHER")&raw.window_complete&(raw.direction==direction)]
       for rule in rules:
        g=z if rulecols[rule] is None else z[z[rulecols[rule]].fillna(False)]
        n=len(g); met.append({"period":period,"direction":direction,"rule":rule,"n":n,"symbols":g.symbol.nunique(),
          "tp_first_rate":(g.label=="TP_FIRST").mean() if n else np.nan,
          "sl_first_rate":(g.label=="SL_FIRST").mean() if n else np.nan,
          "ambiguous_rate":(g.label=="AMBIGUOUS_SAME_1M").mean() if n else np.nan,
          "no_touch_rate":(g.label=="NO_TOUCH").mean() if n else np.nan})
    pd.DataFrame(met).to_csv(f"{OUT}/metricas_reglas_train_validation_test.csv",index=False)
    raw.groupby(["period","asset_class","direction","entry_state","label"],dropna=False).agg(n=("symbol","size"),symbols=("symbol","nunique")).reset_index().to_csv(f"{OUT}/distribucion_resultados.csv",index=False)
    pd.DataFrame(coverage).to_csv(f"{OUT}/cobertura_contratos.csv",index=False)
    pd.DataFrame(errors,columns=["symbol","stage","error"]).to_csv(f"{OUT}/errores.csv",index=False)
    with open(f"{OUT}/LEEME_RESULTADOS.txt","w",encoding="utf-8") as w:
      w.write("FASE 9 — SEPARACIÓN DE CARACTERÍSTICAS ENTRE TP PRIMERO Y SL PRIMERO\n")
      w.write(f"UTC ejecución: {datetime.now(timezone.utc).isoformat()}\n")
      w.write(f"Contratos considerados: {len(universe)}; candidatos: {len(cand)}; muestras: {len(raw)}; errores: {len(errors)}.\n")
      w.write(f"Ventana futura: {WINDOW_MIN}m; TRAIN < {datetime.fromtimestamp(c1/1000,timezone.utc).isoformat()}; VALIDATION < {datetime.fromtimestamp(c2/1000,timezone.utc).isoformat()}; TEST restante.\n")
      w.write("Señal al cierre 15m; entrada al open de la primera vela 1m posterior. Características de presión usan solo velas cerradas anteriores a señal.\n")
      w.write("Clasificación direccional: LONG sobre base_high = ruptura alineada; LONG bajo base_low = invalidación; SHORT bajo base_low = ruptura alineada; SHORT sobre base_high = invalidación.\n")
      w.write("Solo PRE_BREAKOUT se evalúa como anticipación. Objetivo/stop simétricos de 0.5 ATR desde entrada; misma vela TP/SL = ambiguo. Ventanas incompletas excluidas de métricas.\n")
      w.write("Las reglas son comparaciones predefinidas, no optimizadas con TEST. Descriptivos no prueban causalidad ni rentabilidad.\n")
      w.write("Presión OHLCV es proxy, no Delta/CVD real ni prueba institucional. Universo OPEN actual implica sesgo de supervivencia. Sin fees, slippage, funding, OI ni libro.\n")
      w.write("Investigación solamente: no opera, no envía Telegram, no usa claves privadas y no modifica V7.\n")
    print("FASE 9 COMPLETADA")
    print(pd.DataFrame(met).query("period=='TEST'").to_string(index=False))

if __name__=="__main__": main()

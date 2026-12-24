#!/usr/bin/env python3
# FASE 3: validación temporal y excursión favorable/adversa desde entrada ejecutable.
# Solo investigación con datos públicos; no opera ni envía alertas.
import os, time
from datetime import datetime, timezone
import requests
import numpy as np
import pandas as pd

BASE="https://fapi.bitunix.com"
DAYS=int(os.getenv("DAYS","30"))
MAX_SYMBOLS=int(os.getenv("MAX_SYMBOLS","0"))
MIN_QUOTEVOL=float(os.getenv("MIN_QUOTEVOL","0"))
PAUSE=float(os.getenv("PAUSE","0.13"))
OUT="resultados_fase3"; os.makedirs(OUT,exist_ok=True)
S=requests.Session(); S.headers.update({"User-Agent":"Mozilla/5.0 phase3-validation"})

def get_json(path,params=None):
    r=S.get(BASE+path,params=params,timeout=25); r.raise_for_status()
    j=r.json()
    if isinstance(j,dict) and j.get("code") not in (None,0,"0","00000"):
        raise RuntimeError(f"API code={j.get('code')} msg={j.get('msg')}")
    return j

def rows_from(j):
    if isinstance(j,dict):
        d=j.get("data",[])
        if isinstance(d,dict):
            for k in ("list","rows","result","klines"):
                if isinstance(d.get(k),list): return d[k]
        if isinstance(d,list): return d
    return j if isinstance(j,list) else []

def val(x,*keys,default=None):
    for k in keys:
        if k in x and x[k] not in (None,""):
            try:return float(x[k])
            except: pass
    return default

def fetch(symbol,start):
    got=[]; end=int(datetime.now(timezone.utc).timestamp()*1000)
    for _ in range(30):
        j=get_json("/api/v1/futures/market/kline",{"symbol":symbol,"interval":"15m","limit":200,"endTime":end})
        rr=rows_from(j)
        if not rr: break
        page=[]
        for x in rr:
            if not isinstance(x,dict): continue
            t=val(x,"time","timestamp","openTime"); o=val(x,"open","o")
            h=val(x,"high","h"); l=val(x,"low","l"); c=val(x,"close","c")
            q=val(x,"quoteVol","quoteVolume","quote_vol","turnover","amount",default=0)
            if None not in (t,o,h,l,c): page.append((int(t),o,h,l,c,q or 0))
        if not page: break
        got.extend(page); oldest=min(x[0] for x in page)
        if oldest<=start: break
        end=oldest-1; time.sleep(PAUSE)
    if not got:return pd.DataFrame()
    d=pd.DataFrame(got,columns=["time","open","high","low","close","quotevol"])
    return d.drop_duplicates("time").sort_values("time").query("time >= @start").reset_index(drop=True)

def build_features(d):
    prev=d.close.shift(1)
    tr=pd.concat([(d.high-d.low),(d.high-prev).abs(),(d.low-prev).abs()],axis=1).max(axis=1)
    atr14=tr.rolling(14).mean()
    atr56=tr.rolling(56).mean()
    f=pd.DataFrame(index=d.index)
    f["atr14_pct"]=atr14/d.close*100
    f["atr_compression_14_56"]=atr14/atr56
    for n,label in [(4,"1h"),(16,"4h"),(48,"12h"),(96,"24h")]:
        hi=d.high.rolling(n).max(); lo=d.low.rolling(n).min()
        f[f"range_{label}_pct"]=(hi/lo-1)*100
        f[f"return_{label}_pct"]=(d.close/d.close.shift(n-1)-1)*100
    med=d.quotevol.shift(1).rolling(20).median()
    f["vol_ratio_20"]=d.quotevol/med.replace(0,np.nan)
    f["volume_recent_vs_prior"]=d.quotevol.rolling(4).mean()/d.quotevol.shift(4).rolling(16).mean().replace(0,np.nan)
    span=(d.high-d.low).replace(0,np.nan)
    f["body_fraction"]=(d.close-d.open).abs()/span
    f["close_position"]=(d.close-d.low)/span
    f["upper_wick_fraction"]=(d.high-d[["open","close"]].max(axis=1))/span
    f["lower_wick_fraction"]=(d[["open","close"]].min(axis=1)-d.low)/span
    return f

def main():
    u=pd.read_csv("universo_contratos.csv")
    u=u[(u.symbol.astype(str).str.endswith("USDT")) & (u.quoteVol24h_usdt.fillna(0)>=MIN_QUOTEVOL)]
    if MAX_SYMBOLS>0:u=u.head(MAX_SYMBOLS)
    start=int(datetime.now(timezone.utc).timestamp()*1000)-DAYS*86400000
    records=[]; errors=[]; coverage=[]
    total=len(u)
    for n,r in enumerate(u.itertuples(index=False),1):
        sym=str(r.symbol)
        try:
            d=fetch(sym,start)
            coverage.append({"symbol":sym,"candles":len(d)})
            if len(d)<120:
                print(f"[{n}/{total}] {sym}: insuficiente {len(d)}"); continue
            f=build_features(d)
            for horizon,name,step in [(4,"1h",4),(16,"4h",16)]:
                # Candidato al cierre i; entrada conservadora en apertura de i+1.
                for i in range(96,len(d)-horizon,step):
                    entry_i=i+1; entry=float(d.open.iloc[entry_i])
                    if not np.isfinite(entry) or entry<=0: continue
                    future=d.iloc[entry_i:entry_i+horizon]
                    if len(future)<horizon: continue
                    feat=f.iloc[i]
                    if feat.isna().any(): continue
                    common={"symbol":sym,"horizon":name,"horizon_bars":horizon,
                      "candidate_time_ms":int(d.time.iloc[i]),
                      "candidate_time_utc":datetime.fromtimestamp(d.time.iloc[i]/1000,timezone.utc).isoformat(),
                      "entry_time_utc":datetime.fromtimestamp(d.time.iloc[entry_i]/1000,timezone.utc).isoformat(),
                      "entry_open":entry,**feat.to_dict()}
                    for direction in ("LONG","SHORT"):
                        if direction=="LONG":
                            mfe=(future.high.max()/entry-1)*100
                            mae=(future.low.min()/entry-1)*100
                            endret=(future.close.iloc[-1]/entry-1)*100
                        else:
                            mfe=(entry/future.low.min()-1)*100
                            mae=(entry/future.high.max()-1)*100
                            endret=(entry/future.close.iloc[-1]-1)*100
                        records.append({**common,"direction":direction,"mfe_pct":mfe,
                          "mae_pct":mae,"close_return_pct":endret,
                          "hit_2pct":int(mfe>=2),"hit_5pct":int(mfe>=5),
                          "hit_10pct":int(mfe>=10),
                          "adverse_1pct":int(mae<=-1),"adverse_2pct":int(mae<=-2),
                          "favorable_to_adverse":(mfe/abs(mae)) if mae<0 else np.nan})
            print(f"[{n}/{total}] {sym}: {len(d)} velas; muestras={len(records)}")
        except Exception as e:
            errors.append({"symbol":sym,"error":str(e)[:500]})
            print(f"[{n}/{total}] ERROR {sym}: {e}")
    raw=pd.DataFrame(records)
    if raw.empty: raise RuntimeError("No se generaron muestras; revisar endpoint/universo.")
    # Corte cronológico global: primeras 70% fechas train, últimas 30% test.
    unique=sorted(raw.candidate_time_ms.unique())
    cutoff=unique[int(len(unique)*0.70)]
    raw["period"]=np.where(raw.candidate_time_ms<cutoff,"TRAIN","TEST")
    raw["atr_regime"]=pd.cut(raw.atr_compression_14_56,
       bins=[-np.inf,0.75,0.9,1.05,1.25,np.inf],
       labels=["muy_comprimido","comprimido","neutral","expandido","muy_expandido"])
    raw["vol_regime"]=pd.cut(raw.vol_ratio_20,
       bins=[-np.inf,0.7,1.0,1.5,2.0,np.inf],
       labels=["bajo","normal_bajo","normal_alto","alto","muy_alto"])
    raw.to_csv(f"{OUT}/muestras_mfe_mae.csv",index=False)
    group=["period","direction","horizon"]
    summ=raw.groupby(group,observed=True).agg(
      n=("mfe_pct","size"),symbols=("symbol","nunique"),
      hit2_rate=("hit_2pct","mean"),hit5_rate=("hit_5pct","mean"),
      hit10_rate=("hit_10pct","mean"),adverse1_rate=("adverse_1pct","mean"),
      adverse2_rate=("adverse_2pct","mean"),median_mfe=("mfe_pct","median"),
      median_mae=("mae_pct","median"),median_close_return=("close_return_pct","median")
    ).reset_index()
    summ.to_csv(f"{OUT}/resumen_train_test.csv",index=False)
    regimes=raw.groupby(["period","direction","horizon","atr_regime"],observed=True).agg(
      n=("mfe_pct","size"),hit5_rate=("hit_5pct","mean"),
      adverse2_rate=("adverse_2pct","mean"),median_mfe=("mfe_pct","median"),
      median_mae=("mae_pct","median")).reset_index()
    regimes.to_csv(f"{OUT}/resultados_por_compresion_atr.csv",index=False)
    vols=raw.groupby(["period","direction","horizon","vol_regime"],observed=True).agg(
      n=("mfe_pct","size"),hit5_rate=("hit_5pct","mean"),
      adverse2_rate=("adverse_2pct","mean"),median_mfe=("mfe_pct","median"),
      median_mae=("mae_pct","median")).reset_index()
    vols.to_csv(f"{OUT}/resultados_por_volumen.csv",index=False)
    pd.DataFrame(coverage).to_csv(f"{OUT}/cobertura_fase3.csv",index=False)
    pd.DataFrame(errors,columns=["symbol","error"]).to_csv(f"{OUT}/errores_fase3.csv",index=False)
    with open(f"{OUT}/LEEME_RESULTADOS.txt","w") as f:
      f.write("FASE 3 — VALIDACION TEMPORAL Y MFE/MAE\n")
      f.write(f"Contratos: {total}; muestras: {len(raw)}; errores: {len(errors)}; corte train/test UTC: {datetime.fromtimestamp(cutoff/1000,timezone.utc).isoformat()}\n")
      f.write("La señal se observa al cierre de la vela candidata; entrada simulada a la apertura de la vela 15m siguiente. MFE y MAE se miden desde esa entrada durante 1h o 4h.\n")
      f.write("TRAIN usa el 70% inicial del tiempo; TEST el 30% final. Resultados por compresión ATR y volumen se reportan separados. No se optimizan umbrales sobre TEST.\n")
      f.write("Limitaciones: sin comisiones/slippage, sin ejecución intravela, sin funding, OI ni libro. MFE/MAE son excursiones, no probabilidad de ganar. La muestra temporal y los contratos actuales pueden introducir sesgo de supervivencia.\n")
    print("FASE 3 COMPLETADA")
    print(summ.to_string(index=False))
if __name__=="__main__": main()

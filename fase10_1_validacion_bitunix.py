#!/usr/bin/env python3
"""V10.1: evaluación retrospectiva sin selección por resultado. Solo investigación."""
import argparse,time
from pathlib import Path
from datetime import datetime,timezone
import numpy as np,pandas as pd,requests
BASE="https://fapi.bitunix.com"; OUT=Path("v10_1_resultados"); STEP=900000
S=requests.Session(); S.headers["User-Agent"]="Bitunix-V10.1-Research/1.1"
def api(path,params=None):
 for n in range(6):
  try:
   r=S.get(BASE+path,params=params or {},timeout=30)
   if r.status_code==429 or r.status_code>=500: time.sleep(min(30,2**n)); continue
   r.raise_for_status(); j=r.json()
   if str(j.get("code","0")) not in ("0","200"): raise RuntimeError(str(j))
   return j.get("data")
  except Exception:
   if n==5: raise
   time.sleep(min(30,2**n))
def arr(x): return x if isinstance(x,list) else []
def num(x,d=np.nan):
 try:return float(x)
 except:return d
def universe(minvol,limit):
 pairs=arr(api("/api/v1/futures/market/trading_pairs")); ticks=arr(api("/api/v1/futures/market/tickers")); tm={x.get("symbol"):x for x in ticks}; out=[]
 for p in pairs:
  s=p.get("symbol",""); t=tm.get(s,{}); q=num(t.get("quoteVol"),0)
  if s.endswith("USDT") and str(p.get("symbolStatus",p.get("status",""))).upper()=="OPEN" and q>=minvol: out.append({"symbol":s,"base":p.get("base",""),"quoteVol24h":q})
 out.sort(key=lambda x:x["quoteVol24h"],reverse=True); return out[:limit] if limit else out
def klines(sym,days):
 now=int(time.time()*1000)//STEP*STEP; start=now-days*86400000; cur=now; got={}
 for _ in range(3000):
  if cur<=start: break
  data=arr(api("/api/v1/futures/market/kline",{"symbol":sym,"interval":"15m","endTime":cur,"limit":200}))
  if not data: break
  ts=[]
  for x in data:
   try:
    t=int(x["time"])
    if start<=t<now:
     ts.append(t); got[t]={"time":t,**{k:num(x.get(k),0) for k in ("open","high","low","close","quoteVol","baseVol")}}
   except: pass
  if not ts or min(ts)>=cur: break
  cur=min(ts); time.sleep(.12)
 return pd.DataFrame(sorted(got.values(),key=lambda x:x["time"]))
def features(d):
 c,h,l,o,q=(d[k] for k in ("close","high","low","open","quoteVol")); prev=c.shift()
 tr=pd.concat([h-l,(h-prev).abs(),(l-prev).abs()],axis=1).max(axis=1)
 d["atr14"]=tr.rolling(14).mean(); d["atr56"]=tr.rolling(56).mean(); d["atr_pct"]=100*d.atr14/c; d["atr_ratio"]=d.atr14/d.atr56
 d["ret15"]=100*c.pct_change(); d["ret60"]=100*c.pct_change(4); d["ret240"]=100*c.pct_change(16)
 d["base_high"]=h.shift().rolling(16).max(); d["base_low"]=l.shift().rolling(16).min(); d["base_pct"]=100*(d.base_high-d.base_low)/c
 d["vol_ratio"]=q/q.shift(1).rolling(20).median().replace(0,np.nan); d["close_location"]=(c-l)/(h-l).replace(0,np.nan)
 d["pressure_proxy"]=((np.sign(c-o)*q).rolling(4).sum()/q.rolling(4).sum().replace(0,np.nan))
 return d
def first_touch(entry,side,fut,tp,sl):
 for k,r in enumerate(fut.itertuples(index=False),1):
  if side=="LONG": hs=r.low<=entry*(1-sl/100); ht=r.high>=entry*(1+tp/100)
  else: hs=r.high>=entry*(1+sl/100); ht=r.low<=entry*(1-tp/100)
  if hs and ht:return "AMBIGUOUS_SL",k
  if hs:return "SL",k
  if ht:return "TP",k
 return "NONE",len(fut)
def samples(d,sym,asset,sl):
 out=[]
 for i in range(80,len(d)-16):
  r=d.iloc[i]
  if not np.isfinite(r.atr_pct) or r.close<=0: continue
  for hz in (4,16):
   fut=d.iloc[i+1:i+1+hz]
   if len(fut)!=hz:continue
   for side in ("LONG","SHORT"):
    mfe=100*(fut.high.max()/r.close-1) if side=="LONG" else 100*(1-r.close/fut.low.min())
    mae=100*(fut.low.min()/r.close-1) if side=="LONG" else 100*(1-r.close/fut.high.max())
    for target in (3,5,10):
     hit=None
     for j,b in enumerate(fut.itertuples(index=False),1):
      if (b.high>=r.close*(1+target/100)) if side=="LONG" else (b.low<=r.close*(1-target/100)): hit=j; break
     touch,exitbars=first_touch(float(r.close),side,fut,target,sl)
     out.append({"symbol":sym,"asset_class":asset,"direction":side,"decision_time":int(r.time),"horizon_bars":hz,"target_pct":target,"event":int(hit is not None),"first_touch_time":int(r.time+hit*STEP) if hit else np.nan,"bars_to_target":hit if hit else np.nan,"mfe_pct":max(0,float(mfe)),"mae_pct":min(0,float(mae)),"tp_sl_result":touch,"bars_to_exit":exitbars,"atr_pct":r.atr_pct,"atr_ratio":r.atr_ratio,"base_pct":r.base_pct,"vol_ratio":r.vol_ratio,"close_location":r.close_location,"ret15":r.ret15,"ret60":r.ret60,"ret240":r.ret240,"pressure_proxy":r.pressure_proxy,"dist_base_high_atr":(r.base_high-r.close)/r.atr14 if r.atr14 else np.nan,"dist_base_low_atr":(r.close-r.base_low)/r.atr14 if r.atr14 else np.nan})
 return out
def main():
 p=argparse.ArgumentParser(); p.add_argument("--days",type=int,default=60); p.add_argument("--min_quote_vol",type=float,default=0); p.add_argument("--max_symbols",type=int,default=0); p.add_argument("--sl_pct",type=float,default=2.0); a=p.parse_args()
 OUT.mkdir(exist_ok=True); uni=universe(a.min_quote_vol,a.max_symbols)
 if not uni:raise RuntimeError("No se encontraron contratos OPEN USDT")
 pd.DataFrame(uni).to_csv(OUT/"universo.csv",index=False); allrows=[]; cov=[]; errs=[]
 for n,u in enumerate(uni,1):
  s=u["symbol"]
  try:
   d=klines(s,a.days)
   if len(d)<80:cov.append({"symbol":s,"bars15m":len(d),"status":"INSUFFICIENT"});continue
   d=features(d); b=(u.get("base") or "").upper(); asset="COMMODITY" if any(z in b for z in ("XAU","XAG","OIL")) else "CRYPTO_OR_OTHER"
   allrows.extend(samples(d,s,asset,a.sl_pct)); expected=a.days*96; pct=min(100,100*len(d)/max(1,expected))
   cov.append({"symbol":s,"bars15m":len(d),"expected_bars":expected,"coverage_pct":round(pct,2),"first_time":int(d.time.min()),"last_time":int(d.time.max()),"status":"FULL" if pct>=95 else "PARTIAL"})
  except Exception as e:errs.append({"symbol":s,"error":str(e)[:400]})
  if n%25==0 or n==len(uni):print(f"{n}/{len(uni)} | muestras {len(allrows)} | errores {len(errs)}")
 df=pd.DataFrame(allrows)
 if not df.empty:
  times=np.sort(df.decision_time.unique()); c1=int(times[int(.6*len(times))]); c2=int(times[int(.8*len(times))]); purge=16*STEP
  df["split"]=np.select([df.decision_time<c1-purge,(df.decision_time>=c1+purge)&(df.decision_time<c2-purge),df.decision_time>=c2+purge],["TRAIN","VALIDATION","TEST"],default="PURGED")
  df.to_csv(OUT/"muestras_eventos_y_controles.csv",index=False)
  df.groupby(["split","asset_class","direction","horizon_bars","target_pct"]).agg(samples=("event","size"),expansions=("event","sum"),expansion_rate_pct=("event",lambda x:100*x.mean()),median_mfe_pct=("mfe_pct","median"),median_mae_pct=("mae_pct","median"),tp_first_pct=("tp_sl_result",lambda x:100*(x=="TP").mean()),sl_first_pct=("tp_sl_result",lambda x:100*x.isin(["SL","AMBIGUOUS_SL"]).mean()),ambiguous_pct=("tp_sl_result",lambda x:100*(x=="AMBIGUOUS_SL").mean())).reset_index().to_csv(OUT/"metricas_por_split.csv",index=False)
  feats=["atr_pct","atr_ratio","base_pct","vol_ratio","close_location","ret15","ret60","ret240","pressure_proxy"]
  df.groupby(["split","direction","horizon_bars","target_pct","event"])[feats].median().reset_index().to_csv(OUT/"comparacion_features_eventos_controles.csv",index=False)
 pd.DataFrame(cov).to_csv(OUT/"cobertura.csv",index=False); pd.DataFrame(errs).to_csv(OUT/"errores.csv",index=False)
 (OUT/"LEEME_RESULTADOS_V10_1.txt").write_text(f"""V10.1 UTC {datetime.now(timezone.utc).isoformat()}\nContratos: {len(uni)} | muestras: {len(df)} | errores: {len(errs)}\n\nCorrecciones: no hay top-N por MFE futuro; todos los puntos temporales se etiquetan igual; positivos y negativos reciben MFE/MAE y TP/SL; primer cruce de objetivo guardado con precisión de vela 15m; MAE <= 0 y MFE >= 0; split cronológico con purga de 4h; features calculadas al cierre de decisión.\n\nLimitaciones: solo contratos OPEN actuales (sesgo de supervivencia); OHLCV 15m no es Delta/CVD; no hay histórico reconstruible de trades/orderbook/OI/liquidaciones; TP/SL sin comisiones/spread/slippage; no demuestra rentabilidad. No opera, no manda Telegram y no modifica V7/V10.\n""",encoding="utf-8")
 print("V10.1 finalizada; no activar alertas sin validación independiente.")
if __name__=="__main__":main()

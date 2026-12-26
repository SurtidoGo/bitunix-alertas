import argparse, time, random
from pathlib import Path
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import requests

BASE="https://fapi.bitunix.com"
S=requests.Session()
S.headers["User-Agent"]="Bitunix-V10-Research/1.0"
OUT=Path("v10_resultados"); OUT.mkdir(exist_ok=True)
STEP=900_000

def api(path, params=None):
    for k in range(5):
        try:
            r=S.get(BASE+path,params=params or {},timeout=25)
            if r.status_code==429 or r.status_code>=500:
                time.sleep(2**k); continue
            r.raise_for_status(); j=r.json()
            if str(j.get("code","0"))!="0": raise RuntimeError(f"{j.get('code')} {j.get('msg')}")
            return j.get("data")
        except Exception:
            if k==4: raise
            time.sleep(2**k)

def rows(x):
    return x if isinstance(x,list) else []

def num(x, default=np.nan):
    try:return float(x)
    except:return default

def universe(minvol, limit):
    pairs=rows(api("/api/v1/futures/market/trading_pairs"))
    ticks=rows(api("/api/v1/futures/market/tickers"))
    tm={x.get("symbol"):x for x in ticks}
    out=[]
    for p in pairs:
        s=p.get("symbol",""); t=tm.get(s,{})
        q=num(t.get("quoteVol"),0)
        if s.endswith("USDT") and p.get("symbolStatus")=="OPEN" and q>=minvol:
            out.append({"symbol":s,"base":p.get("base",""),"quoteVol24h":q,
                        "lastPrice":num(t.get("lastPrice")),"launchTime":p.get("launchTime")})
    out.sort(key=lambda x:x["quoteVol24h"],reverse=True)
    return out[:limit] if limit else out

def klines(symbol,days):
    end=(int(time.time()*1000)//STEP)*STEP
    start=end-days*86400000
    got={}
    for _ in range(2000):
        if end<=start:break
        d=api("/api/v1/futures/market/kline",{"symbol":symbol,"interval":"15m","endTime":end,"limit":200})
        if not d:break
        for x in d:
            ts=int(x["time"])
            if start<=ts<end:
                got[ts]={"time":ts,**{k:num(x.get(k),0) for k in ("open","high","low","close","quoteVol","baseVol")}}
        oldest=min(int(x["time"]) for x in d)
        if oldest>=end:break
        end=oldest
        time.sleep(.11)
    return pd.DataFrame(sorted(got.values(),key=lambda x:x["time"]))

def features(d):
    c,h,l,o,q=[d[x] for x in ("close","high","low","open","quoteVol")]
    prev=c.shift()
    tr=pd.concat([h-l,(h-prev).abs(),(l-prev).abs()],axis=1).max(axis=1)
    d["atr14"]=tr.rolling(14).mean()
    d["atr56"]=tr.rolling(56).mean()
    d["atr_pct"]=d.atr14/c*100
    d["atr_ratio"]=d.atr14/d.atr56
    d["ret15"]=c.pct_change()*100
    d["ret60"]=c.pct_change(4)*100
    d["ret240"]=c.pct_change(16)*100
    d["range_base_pct"]=(h.shift().rolling(16).max()-l.shift().rolling(16).min())/c*100
    d["vol_ratio"]=q/q.shift().rolling(20).median()
    d["close_location"]=(c-l)/(h-l).replace(0,np.nan)
    signed=np.sign(c-o)*q
    d["pressure15_proxy"]=signed.rolling(4).sum()/q.rolling(4).sum()
    d["pressure60_proxy"]=signed.rolling(16).sum()/q.rolling(16).sum()
    d["base_high"]=h.shift().rolling(16).max()
    d["base_low"]=l.shift().rolling(16).min()
    return d

def discover(d,symbol,asset):
    ev=[]
    # Future excursions: 1h (4 bars), 4h (16 bars), both directions.
    for i in range(80,len(d)-17):
        entry=float(d.close.iloc[i])
        if not np.isfinite(entry) or entry<=0:continue
        for hz in (4,16):
            f=d.iloc[i+1:i+1+hz]
            if len(f)<hz:continue
            up=(f.high.max()/entry-1)*100
            dn=(entry/f.low.min()-1)*100
            for side,mfe in (("LONG",up),("SHORT",dn)):
                for threshold in (3,5,10):
                    if mfe>=threshold:
                        ev.append({"symbol":symbol,"asset_class":asset,"direction":side,
                                   "event_time":int(d.time.iloc[i]),"horizon_bars":hz,
                                   "threshold_pct":threshold,"forward_mfe_pct":mfe})
    # Collapse nearby same-direction events into one episode per symbol/direction/horizon/threshold.
    ev.sort(key=lambda x:(x["direction"],x["horizon_bars"],x["threshold_pct"],x["event_time"]))
    keep=[]; last={}
    for e in ev:
        k=(e["direction"],e["horizon_bars"],e["threshold_pct"])
        if k not in last or e["event_time"]-last[k]>=e["horizon_bars"]*STEP:
            keep.append(e);last[k]=e["event_time"]
    return keep

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--days",type=int,default=60)
    p.add_argument("--min_quote_vol",type=float,default=0)
    p.add_argument("--max_symbols",type=int,default=0)
    p.add_argument("--max_events_per_symbol",type=int,default=80)
    a=p.parse_args()
    uni=universe(a.min_quote_vol,a.max_symbols)
    if not uni:raise RuntimeError("No hay contratos OPEN USDT.")
    pd.DataFrame(uni).to_csv(OUT/"universo.csv",index=False)
    funding=[]
    try:funding=rows(api("/api/v1/futures/market/funding_rate/batch"))
    except Exception as e:print("Funding no disponible:",e)
    if funding:pd.DataFrame(funding).to_csv(OUT/"funding_actual.csv",index=False)
    events=[]; snaps=[]; outcomes=[]; coverage=[]; errors=[]; controls=[]
    for n,u in enumerate(uni,1):
        s=u["symbol"]
        try:
            raw=klines(s,a.days)
            if len(raw)<120:
                coverage.append({"symbol":s,"bars15m":len(raw),"status":"HISTORY_SHORT"});continue
            d=features(raw.copy())
            b=(u.get("base") or "").upper()
            asset="COMMODITY" if any(x in b for x in ("XAU","XAG","OIL")) else ("EQUITY_INDEX" if b in ("AAPL","NVDA","TSLA","MSFT","AMZN","META","SOXL","QQQ","SPY") else "CRYPTO_OR_OTHER")
            es=discover(d,s,asset)
            es=sorted(es,key=lambda x:(x["threshold_pct"],x["forward_mfe_pct"]),reverse=True)[:a.max_events_per_symbol]
            ts=d.time.to_numpy()
            for e in es:
                events.append(e); ix=int(np.where(ts==e["event_time"])[0][0])
                fut=d.iloc[ix+1:ix+1+e["horizon_bars"]]
                entry=float(d.close.iloc[ix]); side=e["direction"]
                mfe=(fut.high.max()/entry-1)*100 if side=="LONG" else (entry/fut.low.min()-1)*100
                mae=(fut.low.min()/entry-1)*100 if side=="LONG" else (entry/fut.high.max()-1)*100
                outcomes.append({**e,"mfe_pct":mfe,"mae_pct":mae})
                for lead in (1,2,4,8,16):
                    j=ix-lead
                    if j<80:continue
                    r=d.iloc[j]
                    snaps.append({**e,"snapshot_time":int(r.time),"lead_minutes":lead*15,
                        "atr_pct":r.atr_pct,"atr_ratio":r.atr_ratio,"base_pct":r.range_base_pct,
                        "vol_ratio":r.vol_ratio,"close_location":r.close_location,
                        "ret15":r.ret15,"ret60":r.ret60,"ret240":r.ret240,
                        "pressure15_proxy":r.pressure15_proxy,"pressure60_proxy":r.pressure60_proxy,
                        "dist_high_atr":(r.base_high-r.close)/r.atr14,
                        "dist_low_atr":(r.close-r.base_low)/r.atr14})
            # Random temporal controls, not perfectly matched controls.
            eligible=list(range(80,max(81,len(d)-20)))
            random.Random(20261225).shuffle(eligible)
            for ix in eligible[:min(20,max(1,len(es)*2))]:
                r=d.iloc[ix]
                for side in ("LONG","SHORT"):
                    for lead in (1,2,4,8,16):
                        j=ix-lead
                        if j>=80:
                            z=d.iloc[j]
                            controls.append({"symbol":s,"direction":side,"event_time":int(r.time),
                                "lead_minutes":lead*15,"is_control":1,"atr_pct":z.atr_pct,
                                "atr_ratio":z.atr_ratio,"base_pct":z.range_base_pct,
                                "vol_ratio":z.vol_ratio,"close_location":z.close_location,
                                "ret15":z.ret15,"ret60":z.ret60,"ret240":z.ret240,
                                "pressure15_proxy":z.pressure15_proxy,"pressure60_proxy":z.pressure60_proxy})
            coverage.append({"symbol":s,"bars15m":len(d),"first_time":int(d.time.min()),
                             "last_time":int(d.time.max()),"events":len(es),"status":"OK"})
        except Exception as e:errors.append({"symbol":s,"error":str(e)[:400]})
        if n%25==0 or n==len(uni):print(f"{n}/{len(uni)} contratos; eventos {len(events)}; errores {len(errors)}")
    pd.DataFrame(events).to_csv(OUT/"expansiones_reales.csv",index=False)
    pd.DataFrame(snaps).to_csv(OUT/"caracteristicas_antes_expansion.csv",index=False)
    pd.DataFrame(outcomes).to_csv(OUT/"resultados_mfe_mae.csv",index=False)
    pd.DataFrame(controls).to_csv(OUT/"controles_temporales.csv",index=False)
    pd.DataFrame(coverage).to_csv(OUT/"cobertura.csv",index=False)
    pd.DataFrame(errors).to_csv(OUT/"errores.csv",index=False)
    if snaps:
        x=pd.DataFrame(snaps)
        q1,q2=x.event_time.quantile([.6,.8])
        x["period"]=np.where(x.event_time<q1,"TRAIN",np.where(x.event_time<q2,"VALIDATION","TEST"))
        x.to_csv(OUT/"caracteristicas_con_split.csv",index=False)
        x.groupby(["period","direction","lead_minutes","threshold_pct"]).agg(
            samples=("symbol","count"),atr_pct=("atr_pct","median"),base_pct=("base_pct","median"),
            atr_ratio=("atr_ratio","median"),vol_ratio=("vol_ratio","median"),
            pressure15=("pressure15_proxy","median")).reset_index().to_csv(OUT/"resumen_caracteristicas.csv",index=False)
    msg=f"""V10 RESULTADOS\nUTC: {datetime.now(timezone.utc).isoformat()}\nContratos: {len(uni)}\nEventos: {len(events)}\nSnapshots: {len(snaps)}\nControles: {len(controls)}\nErrores: {len(errors)}\n\nSOLO INVESTIGACION. No es una estrategia rentable demostrada.\nExpansiones etiquetadas por movimiento futuro; características capturadas antes del evento.\nPresión OHLCV es proxy, NO Delta/CVD real. Funding descargado es actual, no histórico.\nControles temporales aleatorios, no emparejados perfectamente.\nSolo contratos OPEN actuales: posible sesgo de supervivencia.\nMFE/MAE no incluye comisiones, spread, slippage ni funding neto.\nREST histórico aquí usa velas 15m; trade y depth son canales WebSocket en vivo y no reconstruyen el pasado.\nNo se ha incorporado OI/liquidaciones sin endpoint histórico público verificado.\nNo envía órdenes ni Telegram y no toca V7.\n"""
    (OUT/"LEEME_RESULTADOS.txt").write_text(msg,encoding="utf-8")
    print("V10 FINALIZADA. Revisar cobertura, errores y resultados antes de diseñar alertas.")

if __name__=="__main__":main()

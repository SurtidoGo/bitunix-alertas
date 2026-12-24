#!/usr/bin/env python3
# FASE 2: controles negativos y comparación causal de expansiones Bitunix.
# Solo usa velas 15m cerradas. No opera ni envía alertas.
import os, time, math, random, json
from datetime import datetime, timezone
import requests
import numpy as np
import pandas as pd

BASE="https://fapi.bitunix.com"
DAYS=int(os.getenv("DAYS","30"))
MAX_SYMBOLS=int(os.getenv("MAX_SYMBOLS","0"))
MIN_QUOTEVOL=float(os.getenv("MIN_QUOTEVOL","0"))
PAUSE=float(os.getenv("PAUSE","0.13"))
SEED=20261224
random.seed(SEED); np.random.seed(SEED)
OUT="resultados_fase2"; os.makedirs(OUT,exist_ok=True)
S=requests.Session(); S.headers.update({"User-Agent":"Mozilla/5.0 phase2-research"})

def get_json(path, params=None):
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
    if isinstance(j,list): return j
    return []

def num(d,*keys,default=None):
    for k in keys:
        if k in d and d[k] not in (None,""):
            try:return float(d[k])
            except:pass
    return default

def fetch_symbol(symbol, start_ms):
    allrows=[]; end=int(datetime.now(timezone.utc).timestamp()*1000)
    # Paginación hacia atrás, máximo 200 por solicitud.
    for _ in range(30):
        params={"symbol":symbol,"interval":"15m","limit":200,"endTime":end}
        j=get_json("/api/v1/futures/market/kline",params)
        rr=rows_from(j)
        if not rr: break
        parsed=[]
        for x in rr:
            if not isinstance(x,dict): continue
            t=num(x,"time","timestamp","openTime")
            o=num(x,"open","o"); h=num(x,"high","h"); l=num(x,"low","l"); c=num(x,"close","c")
            q=num(x,"quoteVol","quoteVolume","quote_vol","turnover","amount",default=0)
            if None not in (t,o,h,l,c): parsed.append((int(t),o,h,l,c,q or 0))
        if not parsed: break
        allrows.extend(parsed)
        oldest=min(x[0] for x in parsed)
        if oldest<=start_ms: break
        end=oldest-1
        time.sleep(PAUSE)
    if not allrows:return pd.DataFrame()
    df=pd.DataFrame(allrows,columns=["time","open","high","low","close","quotevol"])
    df=df.drop_duplicates("time").sort_values("time")
    return df[df.time>=start_ms].reset_index(drop=True)

def features(df,i):
    # Todas las características se calculan hasta el cierre de la vela candidata.
    c=df.close.iloc[i]; o=df.open.iloc[i]; h=df.high.iloc[i]; l=df.low.iloc[i]
    out={}
    for bars,label in [(4,"1h"),(16,"4h"),(48,"12h"),(96,"24h")]:
        w=df.iloc[max(0,i-bars+1):i+1]
        out[f"range_{label}_pct"]=(w.high.max()/w.low.min()-1)*100 if w.low.min()>0 else np.nan
        out[f"return_{label}_pct"]=(c/w.close.iloc[0]-1)*100 if w.close.iloc[0]>0 else np.nan
        out[f"quotevol_{label}"]=w.quotevol.sum()
        out[f"avg_quotevol_{label}"]=w.quotevol.mean()
    prev=df.quotevol.iloc[max(0,i-20):i]
    out["vol_ratio_20"]=df.quotevol.iloc[i]/prev.median() if len(prev) and prev.median()>0 else np.nan
    tr=[]
    for k in range(max(1,i-13),i+1):
        pc=df.close.iloc[k-1]
        tr.append(max(df.high.iloc[k]-df.low.iloc[k],abs(df.high.iloc[k]-pc),abs(df.low.iloc[k]-pc)))
    out["atr14_pct"]=(np.mean(tr)/c*100) if c>0 and tr else np.nan
    recent=np.mean(df.quotevol.iloc[max(0,i-3):i+1])
    prior=np.mean(df.quotevol.iloc[max(0,i-19):max(0,i-3)])
    out["volume_recent_vs_prior"]=recent/prior if prior>0 else np.nan
    span=h-l
    out["body_fraction"]=abs(c-o)/span if span>0 else 0
    out["close_position"]=(c-l)/span if span>0 else 0.5
    out["upper_wick_fraction"]=(h-max(o,c))/span if span>0 else 0
    out["lower_wick_fraction"]=(min(o,c)-l)/span if span>0 else 0
    return out

def favorable_excursion(df,i,horizon,direction):
    f=df.iloc[i+1:min(len(df),i+1+horizon)]
    if f.empty:return np.nan
    ref=df.close.iloc[i]
    if ref<=0:return np.nan
    return ((f.high.max()/ref)-1)*100 if direction=="LONG" else ((ref/f.low.min())-1)*100

def main():
    u=pd.read_csv("universo_contratos.csv")
    u=u[(u.symbol.astype(str).str.endswith("USDT")) & (u.quoteVol24h_usdt.fillna(0)>=MIN_QUOTEVOL)]
    if MAX_SYMBOLS>0:u=u.head(MAX_SYMBOLS)
    now=int(datetime.now(timezone.utc).timestamp()*1000); start=now-DAYS*86400000
    positives=[]; negatives=[]; ambiguous=[]; errors=[]; coverage=[]
    total=len(u)
    for n,rec in enumerate(u.itertuples(index=False),1):
        sym=str(rec.symbol)
        try:
            df=fetch_symbol(sym,start)
            coverage.append({"symbol":sym,"candles_15m":len(df),
              "first_utc":datetime.fromtimestamp(df.time.iloc[0]/1000,timezone.utc).isoformat() if len(df) else "",
              "last_utc":datetime.fromtimestamp(df.time.iloc[-1]/1000,timezone.utc).isoformat() if len(df) else ""})
            if len(df)<120:
                print(f"[{n}/{total}] {sym}: histórico insuficiente ({len(df)})"); continue
            for horizon,hname,step in [(4,"1h",4),(16,"4h",16)]:
                # Muestreo temporal no solapado para limitar duplicación.
                for i in range(96,len(df)-horizon,step):
                    feat=features(df,i)
                    t=int(df.time.iloc[i]); close=float(df.close.iloc[i])
                    for direction in ("LONG","SHORT"):
                        mfe=favorable_excursion(df,i,horizon,direction)
                        if not np.isfinite(mfe):continue
                        row={"symbol":sym,"direction":direction,"horizon":hname,
                             "horizon_bars_15m":horizon,"candidate_time_utc":
                             datetime.fromtimestamp(t/1000,timezone.utc).isoformat(),
                             "candidate_time_ms":t,"reference_close":close,
                             "future_mfe_pct":mfe,**feat}
                        if mfe>=5: positives.append(row)
                        elif mfe<=2: negatives.append(row)
                        else: ambiguous.append(row)
            print(f"[{n}/{total}] {sym}: {len(df)} velas; positivos={len(positives)} controles={len(negatives)}")
        except Exception as e:
            errors.append({"symbol":sym,"error":str(e)[:500]})
            print(f"[{n}/{total}] ERROR {sym}: {e}")
    # Control negativo: hasta 3 controles por positivo dentro de cada símbolo/dirección/horizonte.
    pos=pd.DataFrame(positives); neg=pd.DataFrame(negatives); amb=pd.DataFrame(ambiguous)
    if not neg.empty and not pos.empty:
        selected=[]
        keys=["symbol","direction","horizon"]
        pcounts=pos.groupby(keys).size().to_dict()
        for key,g in neg.groupby(keys):
            cap=min(len(g),max(3,3*pcounts.get(key,0)))
            if cap>0:selected.append(g.sample(n=cap,random_state=SEED))
        neg=pd.concat(selected,ignore_index=True) if selected else neg.iloc[0:0]
    else: neg=neg.iloc[0:0]
    if not pos.empty: pos["label"]="EXPANSION_5PCT_PLUS"
    if not neg.empty: neg["label"]="NO_EXPANSION_2PCT_OR_LESS"
    if not amb.empty: amb["label"]="AMBIGUOUS_2_TO_5PCT"
    cols=sorted(set().union(*(set(x.columns) for x in [pos,neg,amb] if not x.empty)))
    parts=[x.reindex(columns=cols) for x in [pos,neg,amb] if not x.empty]
    allcases=pd.concat(parts,ignore_index=True) if parts else pd.DataFrame()
    allcases.to_csv(f"{OUT}/muestra_comparativa.csv",index=False)
    if not pos.empty and not neg.empty:
        feats=[c for c in pos.columns if c not in {"symbol","direction","horizon","horizon_bars_15m","candidate_time_utc","candidate_time_ms","reference_close","future_mfe_pct","label"}]
        rows=[]
        for group,g in allcases[allcases.label!="AMBIGUOUS_2_TO_5PCT"].groupby(["direction","horizon"]):
            for f in feats:
                a=pd.to_numeric(g.loc[g.label=="EXPANSION_5PCT_PLUS",f],errors="coerce").dropna()
                b=pd.to_numeric(g.loc[g.label=="NO_EXPANSION_2PCT_OR_LESS",f],errors="coerce").dropna()
                if len(a) and len(b):
                    rows.append({"direction":group[0],"horizon":group[1],"feature":f,
                       "positive_n":len(a),"negative_n":len(b),"positive_median":a.median(),
                       "negative_median":b.median(),"median_difference":a.median()-b.median(),
                       "positive_q25":a.quantile(.25),"positive_q75":a.quantile(.75),
                       "negative_q25":b.quantile(.25),"negative_q75":b.quantile(.75)})
        pd.DataFrame(rows).to_csv(f"{OUT}/comparacion_caracteristicas.csv",index=False)
    pd.DataFrame(coverage).to_csv(f"{OUT}/cobertura_fase2.csv",index=False)
    pd.DataFrame(errors,columns=["symbol","error"]).to_csv(f"{OUT}/errores_fase2.csv",index=False)
    summary=[]
    for label,dfx in [("positivos",pos),("controles",neg),("ambiguos",amb)]:
        if not dfx.empty:
            for keys,g in dfx.groupby(["direction","horizon"]):
                summary.append({"tipo":label,"direction":keys[0],"horizon":keys[1],"n":len(g),
                    "symbols":g.symbol.nunique(),"median_mfe_pct":g.future_mfe_pct.median()})
    pd.DataFrame(summary).to_csv(f"{OUT}/resumen_fase2.csv",index=False)
    with open(f"{OUT}/LEEME_RESULTADOS.txt","w") as f:
        f.write("FASE 2 — COMPARACIÓN EXPANSIONES VS CONTROLES NEGATIVOS\n")
        f.write(f"Días solicitados: {DAYS}; contratos: {total}; positivos: {len(pos)}; controles seleccionados: {len(neg)}; ambiguos: {len(amb)}; errores: {len(errors)}\n")
        f.write("Positivo: MFE favorable >=5% en el horizonte. Control: MFE favorable <=2%. Entre 2% y 5% se excluye de la comparación principal y queda como ambiguo.\n")
        f.write("Los controles se muestrean por símbolo/dirección/horizonte, hasta 3 por positivo. Muestreo de candidatos no solapado (cada 1h para horizonte 1h y cada 4h para horizonte 4h). Características calculadas solo hasta el cierre candidato.\n")
        f.write("No es rentabilidad ni validación predictiva final. Se requiere validación temporal fuera de muestra, deduplicación por episodios y evaluación de costes/slippage antes de diseñar señales.\n")
    print("FASE 2 COMPLETADA")
    print(f"positivos={len(pos)} controles={len(neg)} ambiguos={len(amb)} errores={len(errors)}")
if __name__=="__main__": main()

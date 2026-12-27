import argparse
import json
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests

BASE = "https://fapi.bitunix.com"
FEE_ROUND_TRIP_PCT = 0.18
MAX_SYMBOLS = 120
MIN_PRICE = 0.0
MAX_PRICE = 1.0
MIN_QUOTE_VOL_24H = 300_000
ATR15_MIN_PCT = 0.20
ATR1H_MIN_PCT = 0.50
MIN_SCORE = 65
COOLDOWN_MS = 60 * 60 * 1000
HORIZON_BARS = 16
INTERVAL_MS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
S = requests.Session()
S.headers.update({"User-Agent": "Bitunix-PA-Volume-Backtest/1.0"})


def api(path, params=None):
    r = S.get(BASE + path, params=params, timeout=20)
    r.raise_for_status()
    j = r.json()
    if str(j.get("code")) != "0":
        raise RuntimeError(f"Bitunix API: {j.get('msg')}")
    return j.get("data")


def fetch_klines(symbol, interval, count, end_ms):
    step = INTERVAL_MS[interval]
    rows = []
    cursor = end_ms - (end_ms % step)
    while len(rows) < count:
        batch = api("/api/v1/futures/market/kline", {
            "symbol": symbol, "interval": interval, "limit": min(200, count-len(rows)),
            "endTime": cursor, "type": "LAST_PRICE"
        })
        if not isinstance(batch, list) or not batch:
            break
        rows.extend(batch)
        oldest = min(int(x["time"]) for x in batch)
        if oldest >= cursor or oldest <= 0:
            break
        cursor = oldest
        time.sleep(0.035)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows).drop_duplicates("time")
    for c in ["open", "high", "low", "close", "quoteVol", "baseVol", "time"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["open","high","low","close","quoteVol","time"])
    df = df.sort_values("time").reset_index(drop=True)
    # API solo entrega velas cerradas; reforzar corte por seguridad.
    return df[df.time + step <= end_ms].reset_index(drop=True)


def indicators(df):
    d = df.copy()
    d["ema20"] = d.close.ewm(span=20, adjust=False).mean()
    d["ema50"] = d.close.ewm(span=50, adjust=False).mean()
    d["ema200"] = d.close.ewm(span=200, adjust=False).mean()
    delta = d.close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    d["rsi"] = (100 - 100/(1+rs)).fillna(50)
    tr = pd.concat([d.high-d.low, (d.high-d.close.shift()).abs(),
                    (d.low-d.close.shift()).abs()], axis=1).max(axis=1)
    d["atr"] = tr.rolling(14).mean()
    d["vol_media"] = d.quoteVol.rolling(20).mean()
    d["vol_ratio"] = (d.quoteVol / d.vol_media.replace(0,np.nan)).fillna(1)
    return d


def direction(df):
    if len(df) < 55: return "NEUTRAL"
    x=df.iloc[-1]
    return "LONG" if x.ema20>x.ema50 else ("SHORT" if x.ema20<x.ema50 else "NEUTRAL")


def detect_fvg(df, side):
    if len(df)<5: return None
    atr=float(df.iloc[-1].atr)
    for i in range(len(df)-2, max(2,len(df)-30), -1):
        a,b,c=df.iloc[i-1],df.iloc[i],df.iloc[i+1]
        if abs(b.close-b.open)<atr*.8: continue
        if side=="LONG":
            if c.low<=a.high: continue
            lo,hi=float(a.high),float(c.low)
            if hi-lo<atr*.08 or df.iloc[i+2:].low.min()<=lo: continue
        else:
            if c.high>=a.low: continue
            lo,hi=float(c.high),float(a.low)
            if hi-lo<atr*.08 or df.iloc[i+2:].high.max()>=hi: continue
        return lo,hi
    return None


def detect_ob(df, side):
    if len(df)<5: return None
    atr=float(df.iloc[-1].atr)
    for i in range(len(df)-2,max(2,len(df)-25),-1):
        a,b=df.iloc[i],df.iloc[i+1]
        if abs(b.close-b.open)<atr*1.2: continue
        if side=="LONG" and a.close<a.open and b.close>b.open:
            lo,hi=float(a.low),float(a.high)
            if df.iloc[i+2:].close.min()>=lo: return lo,hi
        if side=="SHORT" and a.close>a.open and b.close<b.open:
            lo,hi=float(a.low),float(a.high)
            if df.iloc[i+2:].close.max()<=hi: return lo,hi
    return None


def near_zone(price, zone, atr):
    if zone is None: return False
    lo,hi=zone
    return max(lo-price,price-hi,0)<=atr*.8


def ema_confirm(m15, side):
    if len(m15)<10: return False
    prev=m15.iloc[-9:-1]; cur=m15.iloc[-1]
    if side=="LONG":
        return bool((prev.close<prev.ema20).any() and (prev.close>prev.ema20).any()
                    and cur.close>cur.ema20 and cur.close>cur.open)
    return bool((prev.close>prev.ema20).any() and (prev.close<prev.ema20).any()
                and cur.close<cur.ema20 and cur.close<cur.open)


def v7_candidate(d1,h4,h1,m15, ticker):
    side=direction(h4)
    if side=="NEUTRAL" or direction(h1)!=side: return None
    price=float(m15.iloc[-1].close)
    a15=float(m15.iloc[-1].atr); a1=float(h1.iloc[-1].atr)
    if price<=0 or a15<=0 or a1<=0: return None
    if a15/price*100<ATR15_MIN_PCT or a1/price*100<ATR1H_MIN_PCT: return None
    ob=detect_ob(h1,side); fvg=detect_fvg(h1,side)
    zone=near_zone(price,ob,a1) or near_zone(price,fvg,a1)
    prev=h1.iloc[-21:-1]
    cur=h1.iloc[-1]
    liq=((side=="LONG" and cur.low<prev.low.min() and cur.close>prev.low.min()) or
         (side=="SHORT" and cur.high>prev.high.max() and cur.close<prev.high.max()) or
         (side=="LONG" and cur.close>prev.high.max() and cur.close>cur.open) or
         (side=="SHORT" and cur.close<prev.low.min() and cur.close<cur.open))
    body=abs(cur.close-cur.open); rng=max(cur.high-cur.low,1e-12)
    favorable=cur.close>cur.open if side=="LONG" else cur.close<cur.open
    displacement=bool(favorable and body>=a1*1.2 and body/rng>=.60)
    vol_high=bool(cur.vol_ratio>=1.5)
    score=20 + (20 if zone else 0) + (15 if liq else 0) + (20 if displacement else 0) + (15 if vol_high else 0)
    ema=ema_confirm(m15,side)
    if not ema or score<MIN_SCORE: return None
    return {"side":side,"score":score,"entry":price,"atr":a15,
            "time":int(m15.iloc[-1].time)+INTERVAL_MS["15m"],
            "zone":zone,"liquidity":bool(liq),"displacement":displacement,
            "volume_high":vol_high}


def pa_volume_feature(m15,h1,h4,side,signal_time,entry,atr15):
    # Solo velas cerradas y disponibles en el instante de señal.
    cut15=m15[m15.time+INTERVAL_MS["15m"]<=signal_time].tail(160)
    cut1=h1[h1.time+INTERVAL_MS["1h"]<=signal_time].tail(180)
    cut4=h4[h4.time+INTERVAL_MS["4h"]<=signal_time].tail(60)
    if len(cut15)<30 or len(cut1)<48:
        return {"pass":False,"reason":"datos insuficientes","score":0}
    five=cut1[cut1.time>=signal_time-5*24*60*60*1000].copy()
    if len(five)<48:
        return {"pass":False,"reason":"menos de 5 días de velas 1H","score":0}

    # Niveles objetivos: máximo/mínimo del día anterior y semana anterior,
    # más pivotes locales 1H/4H confirmados antes de la señal.
    day_start=(signal_time//(24*60*60*1000))*(24*60*60*1000)
    week_start=day_start-((datetime.fromtimestamp(day_start/1000,timezone.utc).weekday())*24*60*60*1000)
    prev_day=cut1[(cut1.time>=day_start-24*60*60*1000)&(cut1.time<day_start)]
    prev_week=cut1[(cut1.time>=week_start-7*24*60*60*1000)&(cut1.time<week_start)]
    levels=[]
    if len(prev_day):
        levels += [("prev_day_low",float(prev_day.low.min())),("prev_day_high",float(prev_day.high.max()))]
    if len(prev_week):
        levels += [("prev_week_low",float(prev_week.low.min())),("prev_week_high",float(prev_week.high.max()))]
    for frame,label in [(cut1.tail(120),"1h"),(cut4.tail(30),"4h")]:
        # Pivote de tres barras: el pivote central queda confirmado dos barras después.
        for j in range(2,len(frame)-2):
            c=frame.iloc[j]
            if c.low<=frame.iloc[j-2:j+3].low.min():
                levels.append((label+"_swing_low",float(c.low)))
            if c.high>=frame.iloc[j-2:j+3].high.max():
                levels.append((label+"_swing_high",float(c.high)))
    # Deduplicar niveles próximos para evitar contar varias veces la misma zona.
    tol=max(atr15*.30,entry*.0015)
    merged=[]
    for name,price in sorted(levels,key=lambda x:abs(entry-x[1])):
        if all(abs(price-p)>tol for _,p in merged):
            merged.append((name,price))
    relevant=[x for x in merged if (x[1]<=entry+tol if side=="LONG" else x[1]>=entry-tol)]
    if not relevant:
        relevant=merged
    chosen=min(relevant,key=lambda x:abs(entry-x[1])) if relevant else (None,None)
    level_name,level=chosen
    near=level is not None and abs(entry-level)<=max(atr15*1.5,entry*.006)

    # Reacciones: toque + cierre de rechazo. Agrupa velas consecutivas en un solo evento.
    def reactions(df):
        hits=[]; last_hit=-10
        if level is None: return hits
        avg=df.quoteVol.rolling(20).mean()
        start=max(1,len(df)-48)
        for j in range(start,len(df)):
            c=df.iloc[j]
            vr=float(c.quoteVol/max(float(avg.iloc[j]) if pd.notna(avg.iloc[j]) else 0,1e-12))
            if side=="LONG":
                touched=c.low<=level+tol
                rejected=c.close>level+tol*.15 and c.close>c.open
                wick=(min(c.open,c.close)-c.low)/max(c.high-c.low,1e-12)
            else:
                touched=c.high>=level-tol
                rejected=c.close<level-tol*.15 and c.close<c.open
                wick=(c.high-max(c.open,c.close))/max(c.high-c.low,1e-12)
            if touched and rejected and j-last_hit>=3:
                hits.append({"volume_x":vr,"wick_ratio":float(wick),"time":int(c.time)})
                last_hit=j
        return hits
    r15=reactions(cut15); r1=reactions(cut1)
    all_reactions=r15+r1
    reaction_count=len(all_reactions)
    reaction_volume=max([x["volume_x"] for x in all_reactions],default=1.0)
    reaction_ok=reaction_count>=1

    # Esfuerzo vs resultado: volumen alto con poco desplazamiento/cuerpo y rechazo por mecha.
    last=cut15.iloc[-1]
    prior=cut15.quoteVol.tail(21).head(20).mean()
    relvol=float(last.quoteVol/max(float(prior),1e-12))
    rng=max(float(last.high-last.low),1e-12)
    body=abs(float(last.close-last.open))
    body_ratio=body/rng
    close_location=((float(last.close)-float(last.low))/rng)
    if side=="LONG":
        directional_close=close_location>=.65
        rejection_wick=(min(float(last.open),float(last.close))-float(last.low))/rng
    else:
        directional_close=close_location<=.35
        rejection_wick=(float(last.high)-max(float(last.open),float(last.close)))/rng
    effort_result=bool(relvol>=1.35 and (body_ratio<=.45 or rejection_wick>=.35) and directional_close)

    # Perfil de volumen aproximado 5D: distribuye quoteVol uniformemente por el
    # rango de cada vela 1H entre bins solapados; no lo concentra en un único típico.
    lo=float(five.low.min()); hi=float(five.high.max())
    poc=vah=val=None; poc_strength=0.0; profile_near=False; profile_ok=False
    if hi>lo:
        bins=np.linspace(lo,hi,41); hist=np.zeros(40,dtype=float)
        for _,c in five.iterrows():
            low=float(c.low); high=float(c.high); qv=float(c.quoteVol)
            if high<=low:
                k=int(np.clip(np.digitize((high+low)/2,bins)-1,0,39)); hist[k]+=qv; continue
            overlap=np.maximum(0,np.minimum(bins[1:],high)-np.maximum(bins[:-1],low))
            total=overlap.sum()
            if total>0: hist += qv*(overlap/total)
        k=int(np.argmax(hist)); poc=float((bins[k]+bins[k+1])/2)
        # 70% value area, expand from POC toward the larger adjacent volume.
        left=right=k; accumulated=hist[k]; target=hist.sum()*.70
        while accumulated<target and (left>0 or right<39):
            lv=hist[left-1] if left>0 else -1
            rv=hist[right+1] if right<39 else -1
            if rv>lv and right<39: right+=1; accumulated+=hist[right]
            elif left>0: left-=1; accumulated+=hist[left]
            else: break
        val=float(bins[left]); vah=float(bins[right+1])
        poc_strength=float(hist[k]/max(hist.mean(),1e-12))
        profile_near=(val<=entry<=vah) or abs(entry-poc)<=max(atr15*.75,entry*.003)
        profile_ok=profile_near or (poc_strength>=1.5 and abs(entry-poc)<=atr15*1.5)

    # Score informativo: no exige que todos los componentes coincidan.
    # Acepta 2/4, con al menos una evidencia de estructura/reacción/flujo.
    components={
        "near_level":bool(near),
        "price_reaction":bool(reaction_ok),
        "effort_result":bool(effort_result),
        "volume_profile":bool(profile_ok)
    }
    score=sum(components.values())
    passed=bool(score>=2 and (near or reaction_ok or effort_result))
    reason=("confluencia PA/volumen "+str(score)+"/4" if passed else
            "confluencia insuficiente "+str(score)+"/4")
    return {"pass":passed,"reason":reason,"score":score,"level":level,
            "level_name":level_name,"poc5d":poc,"vah5d":vah,"val5d":val,
            "reactions15m":len(r15),"reactions1h":len(r1),
            "reaction_volume_x":round(reaction_volume,3),
            "current_volume_x":round(relvol,3),"poc_near":profile_near,
            "profile_poc_strength":round(poc_strength,3),
            "effort_result":effort_result,"components":components}

def outcome(m15,i,side,entry,atr):
    risk=atr
    sl=entry-risk if side=="LONG" else entry+risk
    tp=entry+2*risk if side=="LONG" else entry-2*risk
    end=min(len(m15),i+1+HORIZON_BARS)
    result="TIMEOUT"; exit_r=0.0; exit_time=None
    for j in range(i+1,end):
        c=m15.iloc[j]
        stop=(c.low<=sl) if side=="LONG" else (c.high>=sl)
        target=(c.high>=tp) if side=="LONG" else (c.low<=tp)
        if stop and target: result="SL"; exit_r=-1.0; exit_time=int(c.time)+INTERVAL_MS["15m"]; break
        if stop: result="SL"; exit_r=-1.0; exit_time=int(c.time)+INTERVAL_MS["15m"]; break
        if target: result="TP"; exit_r=2.0; exit_time=int(c.time)+INTERVAL_MS["15m"]; break
    if result=="TIMEOUT":
        c=m15.iloc[end-1]
        move=(float(c.close)-entry)/risk*(1 if side=="LONG" else -1)
        exit_r=float(move); exit_time=int(c.time)+INTERVAL_MS["15m"]
    cost_r=(FEE_ROUND_TRIP_PCT/100)/(risk/entry)
    return {"result":result,"gross_R":exit_r,"net_R":exit_r-cost_r,
            "cost_R":cost_r,"sl":sl,"tp":tp,"exit_time":exit_time}


def get_universe():
    pairs=api("/api/v1/futures/market/trading_pairs")
    tickers=api("/api/v1/futures/market/tickers")
    open_symbols={x.get("symbol") for x in pairs or [] if x.get("symbolStatus")=="OPEN" and str(x.get("quote","USDT"))=="USDT"}
    out=[]
    for t in tickers or []:
        sym=t.get("symbol"); price=float(t.get("lastPrice") or 0); qv=float(t.get("quoteVol") or 0)
        if sym in open_symbols and 0<price<MAX_PRICE and qv>=MIN_QUOTE_VOL_24H:
            out.append({"symbol":sym,"price":price,"quoteVol24h":qv})
    out.sort(key=lambda x:x["quoteVol24h"],reverse=True)
    return out[:MAX_SYMBOLS]


def analyze_symbol(item,start_ms,end_ms):
    sym=item["symbol"]
    try:
        # Calentamiento de indicadores; se conservan 10 días + historia previa.
        m15=fetch_klines(sym,"15m",1200,end_ms)
        h1=fetch_klines(sym,"1h",360,end_ms)
        h4=fetch_klines(sym,"4h",220,end_ms)
        d1=fetch_klines(sym,"1d",200,end_ms)
        if len(m15)<700 or len(h1)<100 or len(h4)<55 or len(d1)<55:
            return [],{"symbol":sym,"status":"insufficient_history","n15":len(m15)}
        m15,h1,h4,d1=map(indicators,(m15,h1,h4,d1))
        m15=m15[m15.time>=start_ms-36*60*60*1000].reset_index(drop=True)
        trades=[]; last_signal=-10**18
        # Cada señal se decide con velas ya cerradas. HTF disponibles solo al cierre.
        for i in range(100,len(m15)-HORIZON_BARS-1):
            t=int(m15.iloc[i].time)+INTERVAL_MS["15m"]
            if t<start_ms or t>end_ms or t-last_signal<COOLDOWN_MS: continue
            def htf_at(df,interval):
                return df[df.time+INTERVAL_MS[interval]<=t].tail(220).reset_index(drop=True)
            a1=htf_at(d1,"1d"); a4=htf_at(h4,"4h"); aH=htf_at(h1,"1h")
            a15=m15.iloc[:i+1].tail(240).reset_index(drop=True)
            if min(len(a1),len(a4),len(aH),len(a15))<60: continue
            cand=v7_candidate(a1,a4,aH,a15,item)
            if not cand: continue
            last_signal=t
            feature=pa_volume_feature(m15.iloc[:i+1],h1[h1.time+INTERVAL_MS["1h"]<=t],h4[h4.time+INTERVAL_MS["4h"]<=t],
                                      cand["side"],t,cand["entry"],cand["atr"])
            # Backtest both: V7 baseline and V7 + action-price/5d-volume module.
            base=outcome(m15,i,cand["side"],cand["entry"],cand["atr"])
            augmented=outcome(m15,i,cand["side"],cand["entry"],cand["atr"]) if feature["pass"] else None
            row={"symbol":sym,"signal_time":t,"side":cand["side"],"score":cand["score"],
                 "entry":cand["entry"],"atr15":cand["atr"],"feature_pass":feature["pass"],
                 "feature_reason":feature["reason"],"level":feature["level"],"level_name":feature.get("level_name"),"poc5d":feature["poc5d"],\n                 "vah5d":feature.get("vah5d"),"val5d":feature.get("val5d"),"pa_volume_score":feature.get("score",0),\n                 "effort_result":feature.get("effort_result",False),"components":json.dumps(feature.get("components",{})),
                 "reactions15m":feature["reactions15m"],"reactions1h":feature["reactions1h"],
                 "reaction_volume_x":feature["reaction_volume_x"],"current_volume_x":feature["current_volume_x"],
                 "poc_near":feature["poc_near"],"baseline_result":base["result"],
                 "baseline_gross_R":base["gross_R"],"baseline_net_R":base["net_R"],
                 "augmented_result":augmented["result"] if augmented else "FILTERED",
                 "augmented_gross_R":augmented["gross_R"] if augmented else 0,
                 "augmented_net_R":augmented["net_R"] if augmented else 0,
                 "cost_R":base["cost_R"],"sl":base["sl"],"tp":base["tp"]}
            trades.append(row)
        return trades,{"symbol":sym,"status":"ok","n15":len(m15),"signals":len(trades)}
    except Exception as e:
        logging.warning("%s: %s",sym,e)
        return [],{"symbol":sym,"status":"error","error":str(e)[:250]}


def summarize(rows,field):
    vals=[r for r in rows if r.get(field) not in ("FILTERED",None)]
    if not vals: return {"trades":0}
    wins=sum(1 for r in vals if r[field]=="TP")
    losses=sum(1 for r in vals if r[field]=="SL")
    timeouts=sum(1 for r in vals if r[field]=="TIMEOUT")
    net_values=[float(r[field.replace("_result","_net_R")]) for r in vals]
    gross_field=field.replace("_result","_gross_R")
    net=sum(net_values)
    gross=sum(float(r[gross_field]) for r in vals)
    wins_net=sum(1 for x in net_values if x>0)
    losses_net=sum(1 for x in net_values if x<0)
    breakeven=len(vals)-wins_net-losses_net
    return {"trades":len(vals),"tp":wins,"sl":losses,"timeout":timeouts,
            "winning_trades_net":wins_net,"losing_trades_net":losses_net,"breakeven_net":breakeven,
            "win_rate_net_pct":round(wins_net/len(vals)*100,2),
            "tp_hit_rate_pct":round(wins/len(vals)*100,2),
            "gross_R":round(gross,3),"net_R_after_costs":round(net,3),
            "avg_net_R":round(net/len(vals),4),
            "profit_factor_R":round(sum(max(x,0) for x in net_values)/
                max(abs(sum(min(x,0) for x in net_values)),1e-12),3)}


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--days",type=int,default=10)
    ap.add_argument("--max-symbols",type=int,default=MAX_SYMBOLS)
    args=ap.parse_args()
    end=int(time.time()*1000); end-=end%INTERVAL_MS["15m"]
    start=end-args.days*24*60*60*1000
    universe=get_universe()[:args.max_symbols]
    logging.info("Universe=%s, window=%s days, start=%s end=%s",len(universe),args.days,start,end)
    all_rows=[]; statuses=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(analyze_symbol,x,start,end) for x in universe]
        for f in as_completed(futures):
            rows,status=f.result(); all_rows.extend(rows); statuses.append(status)
            logging.info("%s: %s signals=%s",status["symbol"],status["status"],status.get("signals",0))
    all_rows.sort(key=lambda x:x["signal_time"])
    base=summarize(all_rows,"baseline_result")
    aug=summarize(all_rows,"augmented_result")
    filtered=sum(1 for r in all_rows if not r["feature_pass"])
    summary={
        "engine":"PA_VOLUME_1_2R_V1","period_days":args.days,
        "start_utc":datetime.fromtimestamp(start/1000,timezone.utc).isoformat(),
        "end_utc":datetime.fromtimestamp(end/1000,timezone.utc).isoformat(),
        "symbols_requested":len(universe),"symbols_ok":sum(x["status"]=="ok" for x in statuses),
        "symbols_errors":sum(x["status"]=="error" for x in statuses),
        "signals_v7_baseline":base,"signals_with_pa_volume_filter":aug,
        "filtered_by_new_parameter":filtered,\n        "new_filter_pass_rate_pct":round((len(all_rows)-filtered)/max(len(all_rows),1)*100,2),\n        "new_filter_score_distribution":{str(k):sum(1 for r in all_rows if int(r.get("pa_volume_score",0))==k) for k in range(5)},
        "assumptions":{"entry":"15m close after V7-equivalent candidate is confirmed",
          "risk":"1 ATR(15m) stop; 2 ATR(15m) target = 1:2",
          "horizon":"16 following 15m candles (4 hours); TIMEOUT marked to market",
          "same_candle_sl_tp":"SL first, conservative",
          "cost_round_trip_pct":FEE_ROUND_TRIP_PCT,
          "universe":"currently OPEN USDT contracts, current price < 1 USDT and 24h quote volume >= 300k; top by quote volume, capped",
          "history":"Bitunix OHLCV; five-day 1h volume profile and 15m/1h/4h price reactions",
          "limitations":"not exact historical V7 alerts; current universe excludes delisted contracts; OHLCV cannot identify institutional intent or true buyer/seller aggressor flow; costs are assumed"}}
    with open("summary.json","w") as f: json.dump(summary,f,indent=2)
    pd.DataFrame(all_rows).to_csv("trades.csv",index=False)
    pd.DataFrame(statuses).to_csv("symbols.csv",index=False)
    print(json.dumps(summary,indent=2))
    logging.info("Saved summary.json, trades.csv, symbols.csv")


if __name__=="__main__": main()

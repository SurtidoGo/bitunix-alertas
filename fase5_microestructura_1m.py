#!/usr/bin/env python3
# FASE 5 — microestructura 1m alrededor de bases y pre-rupturas 15m.
# Investigación retrospectiva únicamente: no opera, no envía Telegram y no modifica V7.
import os, time, math
from datetime import datetime, timezone
import requests
import numpy as np
import pandas as pd

BASE_URL='https://fapi.bitunix.com'
DAYS=int(os.getenv('DAYS','30'))
MAX_SYMBOLS=int(os.getenv('MAX_SYMBOLS','0'))
MIN_QUOTEVOL=float(os.getenv('MIN_QUOTEVOL','0'))
MAX_CANDIDATES=int(os.getenv('MAX_CANDIDATES','500'))
MAX_PER_SYMBOL=int(os.getenv('MAX_PER_SYMBOL','3'))
WINDOW_MIN=int(os.getenv('WINDOW_MIN','90'))
PAUSE=float(os.getenv('PAUSE','0.12'))
OUT='resultados_fase5'; os.makedirs(OUT,exist_ok=True)
S=requests.Session(); S.headers.update({'User-Agent':'Mozilla/5.0 phase5-microstructure-research'})

def get_json(path,params=None):
    for attempt in range(5):
        try:
            r=S.get(BASE_URL+path,params=params,timeout=30)
            if r.status_code in (429,500,502,503,504):
                time.sleep(1.5*(attempt+1)); continue
            r.raise_for_status(); j=r.json()
            if isinstance(j,dict) and j.get('code') not in (None,0,'0','00000'):
                raise RuntimeError(f"API code={j.get('code')} msg={j.get('msg')}")
            return j
        except Exception:
            if attempt==4: raise
            time.sleep(1.0*(attempt+1))

def rows_from(j):
    if isinstance(j,dict):
        d=j.get('data',[])
        if isinstance(d,dict):
            for k in ('list','rows','result','klines'):
                if isinstance(d.get(k),list): return d[k]
        if isinstance(d,list): return d
    return j if isinstance(j,list) else []

def num(x,*keys,default=None):
    for k in keys:
        if isinstance(x,dict) and x.get(k) not in (None,''):
            try: return float(x[k])
            except: pass
    return default

def parse_rows(rr):
    out=[]
    for x in rr:
        if not isinstance(x,dict): continue
        t=num(x,'time','timestamp','openTime'); o=num(x,'open','o'); h=num(x,'high','h'); l=num(x,'low','l'); c=num(x,'close','c')
        q=num(x,'quoteVol','quoteVolume','quote_vol','turnover','amount',default=0)
        if None not in (t,o,h,l,c): out.append((int(t),o,h,l,c,q or 0))
    return out

def fetch_klines(symbol,interval,start,end):
    got=[]; cursor=end
    # Paginación hacia atrás; endpoint documentado limita a 200 velas por página.
    for _ in range(400):
        j=get_json('/api/v1/futures/market/kline',{'symbol':symbol,'interval':interval,'limit':200,'endTime':cursor})
        page=parse_rows(rows_from(j))
        if not page: break
        got.extend(page); oldest=min(x[0] for x in page)
        if oldest<=start: break
        if oldest>=cursor: break
        cursor=oldest-1; time.sleep(PAUSE)
    if not got: return pd.DataFrame(columns=['time','open','high','low','close','quotevol'])
    d=pd.DataFrame(got,columns=['time','open','high','low','close','quotevol'])
    return d.drop_duplicates('time').sort_values('time').query('time >= @start and time <= @end').reset_index(drop=True)

def add15_features(d):
    prev=d.close.shift(1); tr=pd.concat([(d.high-d.low),(d.high-prev).abs(),(d.low-prev).abs()],axis=1).max(axis=1)
    atr=tr.rolling(14).mean(); atr56=tr.rolling(56).mean()
    d=d.copy(); d['atr']=atr; d['atr_ratio']=atr/atr56.replace(0,np.nan)
    d['base_hi']=d.high.shift(1).rolling(16).max(); d['base_lo']=d.low.shift(1).rolling(16).min()
    d['base_pct']=(d.base_hi/d.base_lo-1)*100
    d['range_atr']=(d.high-d.low)/atr.replace(0,np.nan)
    d['close_pos']=(d.close-d.low)/(d.high-d.low).replace(0,np.nan)
    med=d.quotevol.shift(1).rolling(20).median(); d['vol_ratio']=d.quotevol/med.replace(0,np.nan)
    return d

def candidate_rows(sym,d,qv):
    f=add15_features(d); out=[]
    # Candidato se forma con información conocida al cierre de esta vela 15m.
    for i in range(100,len(f)-8):
        z=f.iloc[i]
        vals=[z.base_hi,z.base_lo,z.base_pct,z.atr,z.atr_ratio,z.range_atr,z.vol_ratio]
        if not np.isfinite(vals).all() or z.base_lo<=0: continue
        if z.base_pct>4.5 or z.atr_ratio>1.05: continue
        # Pre-ruptura: precio cerca del techo/suelo o primera expansión sin cierre 15m ya demasiado extendido.
        close=float(z.close); atr=float(z.atr)
        near_long=(z.base_hi-close)<=0.75*atr and close>=z.base_lo
        near_short=(close-z.base_lo)<=0.75*atr and close<=z.base_hi
        first_push=(z.range_atr>=0.75 and (z.close_pos>=0.60 or z.close_pos<=0.40))
        if not (near_long or near_short or first_push): continue
        for direction,near in [('LONG',near_long),('SHORT',near_short)]:
            # No exigir dirección ya confirmada; conservar candidatos de ambos lados para medir falsos positivos.
            if not near and not first_push: continue
            score=(1.0 if near else 0.0)+min(float(z.vol_ratio),3)/3+min(float(z.range_atr),2)/2+(1.0-float(z.atr_ratio))
            out.append({'symbol':sym,'direction':direction,'candidate_time_ms':int(z.time),'candidate_index':i,
                        'base_high':float(z.base_hi),'base_low':float(z.base_lo),'base_range_pct':float(z.base_pct),
                        'atr15':atr,'atr_ratio':float(z.atr_ratio),'vol15_ratio':float(z.vol_ratio),
                        'range15_atr':float(z.range_atr),'close_pos15':float(z.close_pos),
                        'near_boundary':int(near),'pre_score':float(score),'quoteVol24h_usdt':qv})
    if not out: return []
    # Espaciar candidatos del mismo símbolo/dirección para evitar ventanas casi duplicadas.
    out.sort(key=lambda x:(-x['pre_score'],x['candidate_time_ms']))
    chosen=[]
    for x in out:
        if all(y['direction']!=x['direction'] or abs(y['candidate_time_ms']-x['candidate_time_ms'])>=4*15*60*1000 for y in chosen):
            chosen.append(x)
        if len(chosen)>=MAX_PER_SYMBOL*2: break
    return chosen

def micro_features(m):
    if len(m)<30: return {}
    x=m.copy(); span=(x.high-x.low).replace(0,np.nan)
    body=x.close-x.open
    # Proxy OHLCV direccional, NO es delta/CVD real ni prueba de compras institucionales.
    signed=np.sign(body)*x.quotevol
    last15=x.tail(15); prev15=x.iloc[-30:-15] if len(x)>=30 else x.iloc[:-15]
    last60=x.tail(60); prev60=x.iloc[-120:-60] if len(x)>=120 else x.iloc[:-60]
    def ratio(a,b):
        av=float(a.mean()) if len(a) else np.nan; bv=float(b.mean()) if len(b) else np.nan
        return av/bv if np.isfinite(av) and np.isfinite(bv) and bv>0 else np.nan
    def pressure(z):
        total=float(z.quotevol.sum())
        return float((z.quotevol*(body.loc[z.index]>0)).sum()/total*100) if total>0 else np.nan
    # Tendencia de cierres en ventanas, rango y volatilidad relativa.
    ret15=(last15.close.iloc[-1]/last15.open.iloc[0]-1)*100 if len(last15) else np.nan
    ret60=(last60.close.iloc[-1]/last60.open.iloc[0]-1)*100 if len(last60) else np.nan
    rng15=float(((last15.high.max()/last15.low.min())-1)*100) if len(last15) and last15.low.min()>0 else np.nan
    rng60=float(((last60.high.max()/last60.low.min())-1)*100) if len(last60) and last60.low.min()>0 else np.nan
    up=float(x.loc[x.close>x.open,'quotevol'].sum()); dn=float(x.loc[x.close<x.open,'quotevol'].sum()); total=up+dn
    return {'m1_count':len(x),'m1_ret15_pct':ret15,'m1_ret60_pct':ret60,'m1_range15_pct':rng15,'m1_range60_pct':rng60,
            'm1_vol15_ratio':ratio(last15.quotevol,prev15.quotevol),'m1_vol60_ratio':ratio(last60.quotevol,prev60.quotevol),
            'm1_buyvol_proxy_pct':up/total*100 if total else np.nan,'m1_sellvol_proxy_pct':dn/total*100 if total else np.nan,
            'm1_signed_pressure_proxy_pct':(up-dn)/total*100 if total else np.nan,
            'm1_close_above_vwap_pct':float((x.close.iloc[-1]/((x.close*x.quotevol).sum()/max(x.quotevol.sum(),1e-12))-1)*100),
            'm1_max_1m_range_atr15':float(((x.high-x.low).max()/max(x.close.iloc[-1]*0.000001,1e-12))) if len(x) else np.nan}

def forward_outcome(m,direction,level,atr):
    # Primer toque del límite de base +/- 0.5 ATR tras el candidato; una vela no resuelve el orden interno.
    if m.empty: return ('SIN_DATOS',np.nan,np.nan)
    upper=level+0.5*atr; lower=level-0.5*atr
    for _,r in m.iterrows():
        if direction=='LONG': hit=(r.high>=upper); fail=(r.low<=lower)
        else: hit=(r.low<=lower); fail=(r.high>=upper)
        if hit and fail: return ('AMBIGUO_MISMA_VELA',np.nan,np.nan)
        if hit: return ('IMPULSO',int(r.time),np.nan)
        if fail: return ('FALLO',int(r.time),np.nan)
    return ('NINGUNO',np.nan,np.nan)

def main():
    u=pd.read_csv('universo_contratos.csv'); u=u[u.symbol.astype(str).str.endswith('USDT') & (u.quoteVol24h_usdt.fillna(0)>=MIN_QUOTEVOL)]
    if MAX_SYMBOLS>0: u=u.head(MAX_SYMBOLS)
    now=int(datetime.now(timezone.utc).timestamp()*1000); start=now-DAYS*86400000
    candidates=[]; coverage=[]; errors=[]
    for n,r in enumerate(u.itertuples(index=False),1):
        sym=str(r.symbol); qv=float(getattr(r,'quoteVol24h_usdt',0) or 0)
        try:
            d=fetch_klines(sym,'15m',start,now); coverage.append({'symbol':sym,'candles15m':len(d),'quoteVol24h_usdt':qv})
            if len(d)>=120: candidates.extend(candidate_rows(sym,d,qv))
            print(f'[15m {n}/{len(u)}] {sym}: {len(d)} velas; candidatos acumulados={len(candidates)}')
        except Exception as e: errors.append({'symbol':sym,'stage':'15m','error':str(e)[:400]})
    if not candidates: raise RuntimeError('No se generaron candidatos 15m; revisar cobertura/API.')
    c=pd.DataFrame(candidates).sort_values('pre_score',ascending=False)
    # Límite global explícito para que 1m no dispare decenas de miles de llamadas.
    c=c.head(MAX_CANDIDATES).copy()
    results=[]
    for n,row in enumerate(c.itertuples(index=False),1):
        sym=row.symbol; t=int(row.candidate_time_ms); a=max(start,t-WINDOW_MIN*60000); b=min(now,t+WINDOW_MIN*60000)
        try:
            m=fetch_klines(sym,'1min',a,b)
            # Sólo velas cerradas antes del instante candidato para las métricas de anticipación.
            pre=m[m.time<t].copy(); post=m[m.time>=t].copy()
            mf=micro_features(pre)
            level=row.base_high if row.direction=='LONG' else row.base_low
            outcome,ot,_=forward_outcome(post,row.direction,float(level),float(row.atr15))
            rec=row._asdict(); rec.update(mf); rec.update({'m1_bars_after':len(post),'micro_outcome':outcome,'outcome_time_ms':ot,
                    'lead_window_minutes':WINDOW_MIN,'proxy_warning':'OHLCV direccional; no es delta/CVD real'})
            results.append(rec)
            print(f'[1m {n}/{len(c)}] {sym} {row.direction}: pre={len(pre)} post={len(post)} {outcome}')
        except Exception as e: errors.append({'symbol':sym,'stage':'1m','error':str(e)[:400]})
    raw=pd.DataFrame(results)
    if raw.empty: raise RuntimeError('No se pudieron descargar ventanas 1m.')
    # Corte cronológico sobre tiempo del candidato; umbrales nunca se ajustan usando TEST.
    times=np.sort(raw.candidate_time_ms.unique()); cutoff=int(times[max(0,min(len(times)-1,int(len(times)*.70)))])
    raw['period']=np.where(raw.candidate_time_ms<cutoff,'TRAIN','TEST')
    raw.to_csv(f'{OUT}/candidatos_microestructura_1m.csv',index=False)
    raw.groupby(['period','direction','micro_outcome'],dropna=False).agg(n=('symbol','size'),symbols=('symbol','nunique'),
        median_pre_score=('pre_score','median'),median_pressure=('m1_signed_pressure_proxy_pct','median'),
        median_vol15_ratio=('m1_vol15_ratio','median'),median_ret15=('m1_ret15_pct','median')).reset_index().to_csv(f'{OUT}/resumen_microestructura.csv',index=False)
    raw.groupby(['period','direction']).agg(n=('symbol','size'),symbols=('symbol','nunique'),
        impulse_rate=('micro_outcome',lambda x:(x=='IMPULSO').mean()),failure_rate=('micro_outcome',lambda x:(x=='FALLO').mean()),
        ambiguous_rate=('micro_outcome',lambda x:(x=='AMBIGUO_MISMA_VELA').mean()),
        median_pressure=('m1_signed_pressure_proxy_pct','median'),median_vol15_ratio=('m1_vol15_ratio','median')).reset_index().to_csv(f'{OUT}/resumen_train_test.csv',index=False)
    pd.DataFrame(coverage).to_csv(f'{OUT}/cobertura_15m.csv',index=False); pd.DataFrame(errors,columns=['symbol','stage','error']).to_csv(f'{OUT}/errores.csv',index=False)
    with open(f'{OUT}/LEEME_RESULTADOS.txt','w',encoding='utf-8') as w:
        w.write('FASE 5 — MICROESTRUCTURA 1m ALREDEDOR DE BASES/PRE-RUPTURAS\n')
        w.write(f'Contratos: {len(u)}; candidatos 15m seleccionados: {len(c)}; ventanas 1m procesadas: {len(raw)}; errores: {len(errors)}\n')
        w.write(f'Días: {DAYS}; límite global de candidatos 1m: {MAX_CANDIDATES}; máximo por símbolo/dirección: {MAX_PER_SYMBOL}; ventana +/- {WINDOW_MIN} min.\n')
        w.write(f'Corte TRAIN/TEST UTC: {datetime.fromtimestamp(cutoff/1000,timezone.utc).isoformat()}\n')
        w.write('La base usa 16 velas 15m previas, rango <=4.5% y ATR14/ATR56 <=1.05. Se seleccionan candidatos cercanos a un límite o con primer empuje, sin exigir ruptura confirmada.\n')
        w.write('Las métricas 1m se calculan exclusivamente con velas anteriores al instante candidato. El resultado posterior mide primer toque de +/-0.5 ATR desde el nivel de base dentro de la ventana descargada.\n')
        w.write('ADVERTENCIA: la presión y compra/venta son proxies OHLCV por color de vela, NO delta/CVD real ni evidencia de instituciones. El volumen puede incluir actividad no direccional.\n')
        w.write('No es backtest de rentabilidad ni estrategia: no modela comisiones, slippage, funding, liquidaciones, OI ni libro. Si ambos límites aparecen en una vela 1m se marca ambiguo. Los candidatos solapados y el muestreo limitado pueden sesgar frecuencias.\n')
        w.write('Sólo usa contratos OPEN actuales del universo y puede incluir derivados de acciones, índices o materias primas. No opera, no envía Telegram y no modifica V7.\n')
    print('FASE 5 COMPLETADA'); print(pd.read_csv(f'{OUT}/resumen_train_test.csv').to_string(index=False))
if __name__=='__main__': main()

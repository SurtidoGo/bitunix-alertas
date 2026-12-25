#!/usr/bin/env python3
# FASE 7 — validación ampliada, segmentada y sin fuga temporal.
# Investigación solamente: no opera, no envía Telegram y no modifica V7.
import os, time, math
from datetime import datetime, timezone
import requests, numpy as np, pandas as pd

BASE='https://fapi.bitunix.com'
DAYS=int(os.getenv('DAYS','30'))
MAX_SYMBOLS=int(os.getenv('MAX_SYMBOLS','0'))
MIN_QV=float(os.getenv('MIN_QUOTEVOL','0'))
MAX_CAND=int(os.getenv('MAX_CANDIDATES','1200'))
PER_SYM=int(os.getenv('MAX_PER_SYMBOL','2'))
WINDOW=int(os.getenv('WINDOW_MIN','90'))
PAUSE=float(os.getenv('PAUSE','0.12'))
OUT='resultados_fase7'
os.makedirs(OUT,exist_ok=True)
S=requests.Session()
S.headers.update({'User-Agent':'Mozilla/5.0 phase7-independent-research'})

def get(path,params):
    for k in range(6):
        try:
            r=S.get(BASE+path,params=params,timeout=35)
            if r.status_code in (429,500,502,503,504):
                time.sleep(1.5*(k+1)); continue
            r.raise_for_status()
            j=r.json()
            if isinstance(j,dict) and j.get('code') not in (None,0,'0','00000'):
                raise RuntimeError(str(j))
            return j
        except Exception:
            if k==5: raise
            time.sleep(k+1)
    raise RuntimeError('API sin respuesta')

def rows(j):
    if isinstance(j,dict):
        d=j.get('data',[])
        if isinstance(d,dict):
            for k in ('list','rows','result','klines'):
                if isinstance(d.get(k),list): return d[k]
        if isinstance(d,list): return d
    return j if isinstance(j,list) else []

def fetch(sym,interval,start,end):
    got=[]; cursor=end
    for _ in range(500):
        rr=rows(get('/api/v1/futures/market/kline',
                    {'symbol':sym,'interval':interval,'limit':200,'endTime':cursor}))
        page=[]
        for x in rr:
            if not isinstance(x,dict): continue
            try:
                t=int(float(x.get('time',x.get('timestamp',x.get('openTime')))))
                o=float(x.get('open',x.get('o'))); h=float(x.get('high',x.get('h')))
                l=float(x.get('low',x.get('l'))); c=float(x.get('close',x.get('c')))
                q=float(x.get('quoteVol',x.get('quoteVolume',x.get('quote_vol',
                         x.get('turnover',x.get('amount',0))))) or 0)
                page.append((t,o,h,l,c,q))
            except Exception: pass
        if not page: break
        got.extend(page); oldest=min(x[0] for x in page)
        if oldest<=start or oldest>=cursor: break
        cursor=oldest-1; time.sleep(PAUSE)
    cols=['time','open','high','low','close','quotevol']
    if not got: return pd.DataFrame(columns=cols)
    return (pd.DataFrame(got,columns=cols).drop_duplicates('time')
            .sort_values('time').query('time>=@start and time<=@end').reset_index(drop=True))

def asset_class(sym):
    s=sym.upper()
    # Clasificación heurística y explícita; verificar símbolos en el CSV de cobertura.
    if any(k in s for k in ('XAU','XAG','GOLD','SILVER','OIL','BRENT','WTI')):
        return 'COMMODITY'
    if any(k in s for k in ('NVDA','AAPL','TSLA','MSFT','AMZN','META','GOOG','COIN','MSTR','SOXL','SQQQ','QQQ','SPY','DOW','NASDAQ')):
        return 'EQUITY_INDEX'
    return 'CRYPTO_OR_OTHER'

def add15(d):
    p=d.close.shift()
    tr=pd.concat([d.high-d.low,(d.high-p).abs(),(d.low-p).abs()],axis=1).max(axis=1)
    x=d.copy()
    x['atr']=tr.rolling(14).mean()
    x['atr_ratio']=x.atr/tr.rolling(56).mean()
    x['bh']=x.high.shift().rolling(16).max()
    x['bl']=x.low.shift().rolling(16).min()
    x['base_pct']=(x.bh/x.bl-1)*100
    x['range_atr']=(x.high-x.low)/x.atr
    x['close_pos']=(x.close-x.low)/(x.high-x.low).replace(0,np.nan)
    x['vol15_ratio']=x.quotevol/x.quotevol.shift().rolling(20).median().replace(0,np.nan)
    return x

def micro(m):
    if len(m)<30: return {}
    a=m.tail(15); b=m.iloc[-30:-15]; c=m.tail(60); d=m.iloc[-120:-60]
    up=float(m.loc[m.close>m.open,'quotevol'].sum())
    dn=float(m.loc[m.close<m.open,'quotevol'].sum()); total=up+dn
    def ratio(x,y):
        return float(x.mean())/float(y.mean()) if len(x) and len(y) and float(y.mean())>0 else np.nan
    return {
      'm1_pressure_proxy_pct':(up-dn)/total*100 if total else np.nan,
      'm1_buy_quote_pct':up/total*100 if total else np.nan,
      'm1_vol15_ratio':ratio(a.quotevol,b.quotevol),
      'm1_vol60_ratio':ratio(c.quotevol,d.quotevol),
      'm1_ret15_pct':(a.close.iloc[-1]/a.open.iloc[0]-1)*100,
      'm1_ret60_pct':(c.close.iloc[-1]/c.open.iloc[0]-1)*100,
      'm1_range15_pct':(a.high.max()/a.low.min()-1)*100 if a.low.min()>0 else np.nan
    }

def first_touch(m,direction,level,atr):
    # Mide primer toque en velas 1m. Si ambos límites aparecen en la misma vela,
    # no inventa el orden: queda AMBIGUO.
    target=level+0.5*atr if direction=='LONG' else level-0.5*atr
    adverse=level-0.5*atr if direction=='LONG' else level+0.5*atr
    for r in m.itertuples():
        good=(r.high>=target) if direction=='LONG' else (r.low<=target)
        bad=(r.low<=adverse) if direction=='LONG' else (r.high>=adverse)
        if good and bad: return 'AMBIGUO_MISMA_VELA'
        if good: return 'IMPULSO_PRIMERO'
        if bad: return 'RETROCESO_PRIMERO'
    return 'NINGUNO_EN_VENTANA'

def stratified_cap(df,cap):
    # Deduplicación por episodio: mismo símbolo/sentido con menos de 4h de separación.
    if df.empty: return df
    kept=[]
    for (sym,direction),g in df.sort_values('signal_time').groupby(['symbol','direction']):
        last=-10**30
        for r in g.to_dict('records'):
            if r['signal_time']-last>=4*3600000:
                kept.append(r); last=r['signal_time']
    z=pd.DataFrame(kept)
    if len(z)<=cap: return z
    # Reparte la muestra en el tiempo; no elige solo los mayores scores.
    z=z.sort_values('signal_time').reset_index(drop=True)
    bins=min(20,max(1,cap//20))
    z['time_bin']=pd.qcut(z.index,q=min(bins,len(z)),labels=False,duplicates='drop')
    chosen=[]
    per=max(1,math.ceil(cap/max(1,z.time_bin.nunique())))
    for _,g in z.groupby('time_bin'):
        chosen.extend(g.sort_values('score',ascending=False).head(per).index.tolist())
    out=z.loc[sorted(chosen)].drop(columns=['time_bin'])
    if len(out)>cap:
        out=out.sample(n=cap,random_state=7).sort_values('signal_time')
    return out.reset_index(drop=True)

def main():
    u=pd.read_csv('universo_contratos.csv')
    if 'symbol' not in u.columns: raise RuntimeError('universo_contratos.csv no tiene columna symbol')
    qcol=next((c for c in ('quoteVol24h_usdt','quoteVol24h','quote_volume_24h') if c in u.columns),None)
    if qcol and MIN_QV>0: u=u[pd.to_numeric(u[qcol],errors='coerce').fillna(0)>=MIN_QV]
    if MAX_SYMBOLS: u=u.head(MAX_SYMBOLS)
    now=int(datetime.now(timezone.utc).timestamp()*1000)
    start=now-DAYS*86400000
    candidates=[]; coverage=[]; errors=[]
    for ix,r in enumerate(u.itertuples(index=False),1):
        sym=str(getattr(r,'symbol'))
        try:
            d=fetch(sym,'15m',start,now)
            qv=float(getattr(r,qcol,0) or 0) if qcol else 0
            coverage.append({'symbol':sym,'asset_class':asset_class(sym),'bars15m':len(d),'quotevol24h_usdt':qv})
            if len(d)<120: continue
            f=add15(d)
            for i in range(100,len(f)-8):
                z=f.iloc[i]
                vals=[z.bh,z.bl,z.atr,z.atr_ratio,z.base_pct,z.vol15_ratio,z.range_atr,z.close_pos]
                if not np.isfinite(vals).all() or z.bl<=0 or z.atr<=0: continue
                # Base comprimida o primer empuje desde el borde; sin volumen obligatorio.
                if z.base_pct>5.0 or z.atr_ratio>1.15: continue
                for direction in ('LONG','SHORT'):
                    near=(z.bh-z.close<=0.9*z.atr and z.close>=z.bl) if direction=='LONG' else (z.close-z.bl<=0.9*z.atr and z.close<=z.bh)
                    push=z.range_atr>=0.70 and (z.close_pos>=0.58 if direction=='LONG' else z.close_pos<=0.42)
                    if not (near or push): continue
                    signal=int(z.time)+15*60000 # señal solo después del cierre de la vela 15m
                    score=float((1 if near else 0)+min(float(z.vol15_ratio),3)/3+
                                min(float(z.range_atr),2)/2+(1-float(z.atr_ratio)))
                    candidates.append({
                      'symbol':sym,'asset_class':asset_class(sym),'direction':direction,
                      'bar_open_time':int(z.time),'signal_time':signal,
                      'base_high':float(z.bh),'base_low':float(z.bl),'atr15':float(z.atr),
                      'base_pct':float(z.base_pct),'atr_compression_ratio':float(z.atr_ratio),
                      'vol15_ratio':float(z.vol15_ratio),'range15_atr':float(z.range_atr),
                      'close_position':float(z.close_pos),'quotevol24h_usdt':qv,'score_sampling_only':score
                    })
            if ix%25==0: print(f'15m {ix}/{len(u)} contratos; candidatos acumulados={len(candidates)}')
        except Exception as e:
            errors.append({'symbol':sym,'stage':'15m','error':str(e)[:250]})
    allc=pd.DataFrame(candidates)
    if allc.empty: raise RuntimeError('No se generaron candidatos; revisar universo/API')
    allc=allc.rename(columns={'score_sampling_only':'score'})
    allc=stratified_cap(allc,MAX_CAND)
    print(f'Candidatos tras deduplicar y muestrear por tiempo: {len(allc)}')
    results=[]
    for ix,r in enumerate(allc.itertuples(index=False),1):
        try:
            m=fetch(r.symbol,'1min',max(start,r.signal_time-WINDOW*60000),
                    min(now,r.signal_time+WINDOW*60000))
            pre=m[m.time<r.signal_time]
            post=m[m.time>=r.signal_time]
            pressure=micro(pre)
            level=r.base_high if r.direction=='LONG' else r.base_low
            label=first_touch(post,r.direction,level,r.atr15)
            rec=r._asdict(); rec.update(pressure)
            rec.update({'label':label,'pre_bars_1m':len(pre),'post_bars_1m':len(post)})
            results.append(rec)
        except Exception as e:
            errors.append({'symbol':r.symbol,'stage':'1m','error':str(e)[:250]})
        if ix%25==0: print(f'1m {ix}/{len(allc)}')
    raw=pd.DataFrame(results)
    if raw.empty: raise RuntimeError('No se pudieron procesar ventanas 1m')
    # Tres bloques estrictamente cronológicos; reglas congeladas antes de leer TEST.
    t=np.sort(raw.signal_time.unique())
    c1=t[min(len(t)-1,int(len(t)*0.60))]
    c2=t[min(len(t)-1,int(len(t)*0.80))]
    raw['period']=np.where(raw.signal_time<c1,'TRAIN',np.where(raw.signal_time<c2,'VALIDATION','TEST'))
    raw['R0_all_candidates']=True
    raw['R1_pressure_aligned']=np.where(raw.direction=='LONG',
        raw.m1_pressure_proxy_pct>=15,raw.m1_pressure_proxy_pct<=-15)
    raw['R2_volume_1m']=raw.m1_vol15_ratio>=1.30
    raw['R3_momentum_1m']=np.where(raw.direction=='LONG',raw.m1_ret15_pct>0,raw.m1_ret15_pct<0)
    raw['R4_pressure_volume_momentum']=raw.R1_pressure_aligned & raw.R2_volume_1m & raw.R3_momentum_1m
    raw.to_csv(f'{OUT}/muestras_fase7.csv',index=False)
    metrics=[]
    for period in ('TRAIN','VALIDATION','TEST'):
      for asset in sorted(raw.asset_class.dropna().unique()):
       for direction in ('LONG','SHORT'):
        sub=raw[(raw.period==period)&(raw.asset_class==asset)&(raw.direction==direction)]
        for rule in ('R0_all_candidates','R1_pressure_aligned','R2_volume_1m','R3_momentum_1m','R4_pressure_volume_momentum'):
         z=sub[sub[rule].fillna(False)]
         metrics.append({'period':period,'asset_class':asset,'direction':direction,'rule':rule,
          'n':len(z),'symbols':z.symbol.nunique(),
          'impulse_first_rate':(z.label=='IMPULSO_PRIMERO').mean() if len(z) else np.nan,
          'pullback_first_rate':(z.label=='RETROCESO_PRIMERO').mean() if len(z) else np.nan,
          'same_candle_ambiguous_rate':(z.label=='AMBIGUO_MISMA_VELA').mean() if len(z) else np.nan,
          'no_touch_rate':(z.label=='NINGUNO_EN_VENTANA').mean() if len(z) else np.nan,
          'median_pressure_proxy':z.m1_pressure_proxy_pct.median() if len(z) else np.nan,
          'median_m1_volume_ratio':z.m1_vol15_ratio.median() if len(z) else np.nan})
    pd.DataFrame(metrics).to_csv(f'{OUT}/metricas_segmentadas.csv',index=False)
    raw.groupby(['period','asset_class','direction','label'],dropna=False).agg(
      n=('symbol','size'),symbols=('symbol','nunique')).reset_index().to_csv(
      f'{OUT}/distribucion_resultados.csv',index=False)
    pd.DataFrame(coverage).to_csv(f'{OUT}/cobertura_contratos.csv',index=False)
    pd.DataFrame(errors,columns=['symbol','stage','error']).to_csv(f'{OUT}/errores.csv',index=False)
    with open(f'{OUT}/LEEME_RESULTADOS.txt','w',encoding='utf-8') as w:
      w.write('FASE 7 — VALIDACION AMPLIADA Y SEGMENTADA\\n')
      w.write(f'Fecha de ejecución UTC: {datetime.now(timezone.utc).isoformat()}\\n')
      w.write(f'Contratos incluidos: {len(u)}; candidatos finales: {len(raw)}; errores: {len(errors)}; histórico solicitado: {DAYS} días.\\n')
      w.write(f'Cortes cronológicos UTC: TRAIN < {datetime.fromtimestamp(c1/1000,timezone.utc).isoformat()}; VALIDATION < {datetime.fromtimestamp(c2/1000,timezone.utc).isoformat()}; TEST restante.\\n')
      w.write('Señal temporal: apertura de vela 15m + 15 minutos; microestructura previa usa solo velas 1m anteriores a ese instante.\\n')
      w.write('Muestreo: deduplicación por símbolo/sentido con separación mínima de 4h; selección repartida por bloques temporales, no solo por score.\\n')
      w.write('Etiquetas: primer toque de extensión +0.5 ATR desde borde de base frente a retroceso -0.5 ATR; si ambos aparecen en la misma vela 1m, AMBIGUO.\\n')
      w.write('Reglas congeladas: presión proxy alineada >=15%; volumen 1m relativo >=1.30x; momentum 1m alineado; combinación. No optimizar con TEST.\\n')
      w.write('La presión es aproximación OHLCV por velas verdes/rojas, NO Delta/CVD real ni prueba de actividad institucional.\\n')
      w.write('Clasificación de activos heurística: CRYPTO_OR_OTHER, EQUITY_INDEX, COMMODITY. Revisar cobertura_contratos.csv antes de interpretar segmentos.\\n')
      w.write('Limitaciones: contratos OPEN actuales (sesgo de supervivencia); ventana histórica solicitada puede no estar completa; selección limitada por MAX_CANDIDATES; OHLCV no resuelve el orden intravela; sin comisiones/slippage/funding/OI/orderbook. No es backtest de rentabilidad.\\n')
      w.write('No opera, no envía Telegram, no requiere claves privadas y no modifica V7.\\n')
    print('FASE 7 COMPLETADA')
    print(pd.DataFrame(metrics).query("period=='TEST'").to_string(index=False))
if __name__=='__main__': main()

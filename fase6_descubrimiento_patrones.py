#!/usr/bin/env python3
# FASE 6 — descubrimiento transparente de patrones, investigación solamente.
# No opera, no envía Telegram y no modifica V7.
import os,time
from datetime import datetime,timezone
import requests,numpy as np,pandas as pd
BASE='https://fapi.bitunix.com'; DAYS=int(os.getenv('DAYS','30')); MAX_SYMBOLS=int(os.getenv('MAX_SYMBOLS','0'))
MIN_QV=float(os.getenv('MIN_QUOTEVOL','0')); MAX_CAND=int(os.getenv('MAX_CANDIDATES','500')); PER_SYM=int(os.getenv('MAX_PER_SYMBOL','3'))
WINDOW=int(os.getenv('WINDOW_MIN','90')); PAUSE=float(os.getenv('PAUSE','0.12')); OUT='resultados_fase6'; os.makedirs(OUT,exist_ok=True)
S=requests.Session(); S.headers.update({'User-Agent':'Mozilla/5.0 phase6-pattern-research'})
def get(path,params):
 for k in range(5):
  try:
   r=S.get(BASE+path,params=params,timeout=30)
   if r.status_code in (429,500,502,503,504): time.sleep(1.2*(k+1)); continue
   r.raise_for_status(); j=r.json()
   if isinstance(j,dict) and j.get('code') not in (None,0,'0','00000'): raise RuntimeError(str(j))
   return j
  except Exception:
   if k==4: raise
   time.sleep(k+1)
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
 for _ in range(400):
  rr=rows(get('/api/v1/futures/market/kline',{'symbol':sym,'interval':interval,'limit':200,'endTime':cursor}))
  page=[]
  for x in rr:
   if not isinstance(x,dict): continue
   try:
    t=int(float(x.get('time',x.get('timestamp',x.get('openTime'))))); o=float(x.get('open',x.get('o'))); h=float(x.get('high',x.get('h'))); l=float(x.get('low',x.get('l'))); c=float(x.get('close',x.get('c'))); q=float(x.get('quoteVol',x.get('quoteVolume',x.get('quote_vol',x.get('turnover',x.get('amount',0))))) or 0)
    page.append((t,o,h,l,c,q))
   except Exception: pass
  if not page: break
  got.extend(page); oldest=min(x[0] for x in page)
  if oldest<=start or oldest>=cursor: break
  cursor=oldest-1; time.sleep(PAUSE)
 if not got: return pd.DataFrame(columns=['time','open','high','low','close','quotevol'])
 return pd.DataFrame(got,columns=['time','open','high','low','close','quotevol']).drop_duplicates('time').sort_values('time').query('time>=@start and time<=@end').reset_index(drop=True)
def add15(d):
 p=d.close.shift(); tr=pd.concat([d.high-d.low,(d.high-p).abs(),(d.low-p).abs()],axis=1).max(axis=1); d=d.copy(); d['atr']=tr.rolling(14).mean(); d['atr_ratio']=d.atr/tr.rolling(56).mean(); d['bh']=d.high.shift().rolling(16).max(); d['bl']=d.low.shift().rolling(16).min(); d['base_pct']=(d.bh/d.bl-1)*100; d['range_atr']=(d.high-d.low)/d.atr; d['close_pos']=(d.close-d.low)/(d.high-d.low).replace(0,np.nan); d['vol15_ratio']=d.quotevol/d.quotevol.shift().rolling(20).median().replace(0,np.nan); return d
def micro(m):
 if len(m)<30:return {}
 a=m.tail(15); b=m.iloc[-30:-15]; c=m.tail(60); d=m.iloc[-120:-60]
 up=float(m.loc[m.close>m.open,'quotevol'].sum()); dn=float(m.loc[m.close<m.open,'quotevol'].sum()); total=up+dn
 def rat(x,y):
  v=float(x.mean())/float(y.mean()) if len(x) and len(y) and float(y.mean())>0 else np.nan
  return v
 return {'m1_pressure':(up-dn)/total*100 if total else np.nan,'m1_buy_pct':up/total*100 if total else np.nan,'m1_vol15_ratio':rat(a.quotevol,b.quotevol),'m1_vol60_ratio':rat(c.quotevol,d.quotevol),'m1_ret15':(a.close.iloc[-1]/a.open.iloc[0]-1)*100,'m1_ret60':(c.close.iloc[-1]/c.open.iloc[0]-1)*100,'m1_range15':(a.high.max()/a.low.min()-1)*100 if a.low.min()>0 else np.nan}
def outcome(m,direction,level,atr):
 up=level+.5*atr; lo=level-.5*atr
 for r in m.itertuples():
  hit=(r.high>=up) if direction=='LONG' else (r.low<=lo)
  fail=(r.low<=lo) if direction=='LONG' else (r.high>=up)
  if hit and fail:return 'AMBIGUO'
  if hit:return 'IMPULSO'
  if fail:return 'FALLO'
 return 'NINGUNO'
def main():
 u=pd.read_csv('universo_contratos.csv'); u=u[u.symbol.astype(str).str.endswith('USDT')&(u.quoteVol24h_usdt.fillna(0)>=MIN_QV)]
 if MAX_SYMBOLS:u=u.head(MAX_SYMBOLS)
 now=int(datetime.now(timezone.utc).timestamp()*1000); start=now-DAYS*86400000; cand=[]; coverage=[]; errors=[]
 for ix,r in enumerate(u.itertuples(index=False),1):
  sym=str(r.symbol)
  try:
   d=fetch(sym,'15m',start,now); coverage.append({'symbol':sym,'bars15m':len(d)})
   if len(d)<120:continue
   f=add15(d); local=[]
   for i in range(100,len(f)-8):
    z=f.iloc[i]
    if not np.isfinite([z.bh,z.bl,z.atr,z.atr_ratio,z.base_pct,z.vol15_ratio,z.range_atr]).all() or z.bl<=0:continue
    if z.base_pct>4.5 or z.atr_ratio>1.05:continue
    for direction in ('LONG','SHORT'):
     near=(z.bh-z.close<=.75*z.atr and z.close>=z.bl) if direction=='LONG' else (z.close-z.bl<=.75*z.atr and z.close<=z.bh)
     push=z.range_atr>=.75 and (z.close_pos>=.60 if direction=='LONG' else z.close_pos<=.40)
     if not (near or push):continue
     local.append({'symbol':sym,'direction':direction,'time':int(z.time),'bh':float(z.bh),'bl':float(z.bl),'atr':float(z.atr),'base_pct':float(z.base_pct),'atr_ratio':float(z.atr_ratio),'vol15_ratio':float(z.vol15_ratio),'range15_atr':float(z.range_atr),'close_pos':float(z.close_pos),'qv':float(getattr(r,'quoteVol24h_usdt',0) or 0),'score':float((1 if near else 0)+min(z.vol15_ratio,3)/3+min(z.range_atr,2)/2+(1-z.atr_ratio))})
   local.sort(key=lambda x:-x['score']); picked=[]
   for x in local:
    if all(y['direction']!=x['direction'] or abs(y['time']-x['time'])>=3600000 for y in picked):picked.append(x)
    if len(picked)>=PER_SYM*2:break
   cand.extend(picked); print(f'{ix}/{len(u)} {sym}: {len(d)} velas; candidatos={len(cand)}')
  except Exception as e:errors.append({'symbol':sym,'stage':'15m','error':str(e)[:300]})
 c=pd.DataFrame(cand)
 if c.empty:raise RuntimeError('No se generaron candidatos')
 c=c.sort_values('score',ascending=False).head(MAX_CAND).copy(); results=[]
 for ix,r in enumerate(c.itertuples(index=False),1):
  try:
   m=fetch(r.symbol,'1min',max(start,r.time-WINDOW*60000),min(now,r.time+WINDOW*60000)); pre=m[m.time<r.time]; post=m[m.time>=r.time]
   mf=micro(pre); level=r.bh if r.direction=='LONG' else r.bl; label=outcome(post,r.direction,level,r.atr)
   rec=r._asdict(); rec.update(mf); rec.update({'label':label,'post_bars':len(post)}); results.append(rec)
  except Exception as e:errors.append({'symbol':r.symbol,'stage':'1m','error':str(e)[:300]})
  if ix%25==0:print(f'1m {ix}/{len(c)}')
 raw=pd.DataFrame(results)
 if raw.empty:raise RuntimeError('No se pudieron procesar ventanas 1m')
 times=np.sort(raw.time.unique()); cut=int(times[min(len(times)-1,int(len(times)*.70))]); raw['period']=np.where(raw.time<cut,'TRAIN','TEST')
 # Reglas predefinidas, transparentes y congeladas: no se optimizan sobre TEST.
 raw['R0_base']=True
 raw['R1_pressure']=np.where(raw.direction=='LONG',raw.m1_pressure>=15,raw.m1_pressure<=-15)
 raw['R2_volume']=raw.m1_vol15_ratio>=1.30
 raw['R3_momentum']=np.where(raw.direction=='LONG',raw.m1_ret15>0,raw.m1_ret15<0)
 raw['R4_combo']=raw.R1_pressure & raw.R2_volume & raw.R3_momentum
 raw['R5_tight_combo']=raw.R1_pressure & (raw.m1_vol15_ratio>=1.5) & raw.R3_momentum
 raw.to_csv(f'{OUT}/candidatos_fase6.csv',index=False)
 rowsout=[]
 for period in ('TRAIN','TEST'):
  for direction in ('LONG','SHORT'):
   sub=raw[(raw.period==period)&(raw.direction==direction)]
   for rule in ('R0_base','R1_pressure','R2_volume','R3_momentum','R4_combo','R5_tight_combo'):
    z=sub[sub[rule].fillna(False)]
    rowsout.append({'period':period,'direction':direction,'rule':rule,'n':len(z),'symbols':z.symbol.nunique(),'impulse_rate':(z.label=='IMPULSO').mean() if len(z) else np.nan,'failure_rate':(z.label=='FALLO').mean() if len(z) else np.nan,'ambiguous_rate':(z.label=='AMBIGUO').mean() if len(z) else np.nan,'none_rate':(z.label=='NINGUNO').mean() if len(z) else np.nan,'median_pressure':z.m1_pressure.median() if len(z) else np.nan,'median_vol15_ratio':z.m1_vol15_ratio.median() if len(z) else np.nan})
 pd.DataFrame(rowsout).to_csv(f'{OUT}/comparacion_reglas_train_test.csv',index=False)
 raw.groupby(['period','direction','label'],dropna=False).agg(n=('symbol','size'),symbols=('symbol','nunique')).reset_index().to_csv(f'{OUT}/distribucion_resultados.csv',index=False)
 pd.DataFrame(coverage).to_csv(f'{OUT}/cobertura.csv',index=False); pd.DataFrame(errors,columns=['symbol','stage','error']).to_csv(f'{OUT}/errores.csv',index=False)
 with open(f'{OUT}/LEEME_RESULTADOS.txt','w') as w:
  w.write(f'FASE 6 — patrones transparentes; contratos={len(u)}; candidatos procesados={len(raw)}; errores={len(errors)}; corte TRAIN/TEST UTC={datetime.fromtimestamp(cut/1000,timezone.utc).isoformat()}\n')
  w.write('Reglas congeladas: presión proxy alineada >=15%; volumen 1m relativo >=1.30x; momentum 15m alineado; combo y combo estricto >=1.5x. Resultados medidos en TEST sin ajustar umbrales.\n')
  w.write('Etiqueta: primer toque de extensión +0.5 ATR desde borde de base antes de retroceso -0.5 ATR; misma vela = ambiguo.\n')
  w.write('Limitaciones: muestra limitada a candidatos priorizados; 30 días; OHLCV no es delta real; sin comisiones/slippage/funding/OI/libro; eventos pueden solaparse; universo OPEN actual. No es prueba de rentabilidad. No opera, no envía Telegram, no toca V7.\n')
 print('FASE 6 COMPLETADA'); print(pd.DataFrame(rowsout).query("period=='TEST'").to_string(index=False))
if __name__=='__main__':main()

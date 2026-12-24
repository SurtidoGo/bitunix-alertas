#!/usr/bin/env python3
"""Backtest causal de módulos de prealerta, ruptura/retesteo y expansión.

Usa exclusivamente velas 1m ya cerradas. No simula señales intravela.
Las métricas posteriores se calculan DESPUÉS de fijar la señal y no intervienen
 en su generación. No es asesoramiento ni garantía de rendimiento.
"""
from pathlib import Path
import argparse, math
import pandas as pd
import numpy as np

HORIZONS = [5, 15, 30, 60, 120]
COOLDOWN = 30


def pct(a, b):
    return (a / b - 1.0) * 100.0 if b and np.isfinite(b) else np.nan


def load_data(path):
    df = pd.read_csv(path)
    df.columns = [str(c).replace('\ufeff','').strip() for c in df.columns]
    required = {'symbol','interval','time_ms','open','high','low','close','quote_vol'}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f'Faltan columnas: {sorted(missing)}')
    df = df[df.interval.astype(str).eq('1m')].copy()
    for c in ['time_ms','open','high','low','close','quote_vol']:
        df[c] = pd.to_numeric(df[c], errors='coerce')
    df = df.dropna(subset=['time_ms','open','high','low','close','quote_vol'])
    df = df.sort_values(['symbol','time_ms']).drop_duplicates(['symbol','time_ms'])
    return df


def enrich(g):
    g = g.copy().reset_index(drop=True)
    # Features at row i use only data through i, and historical baselines end at i-1.
    g['range_pct'] = (g.high - g.low) / g.close.replace(0,np.nan)
    g['body_frac'] = (g.close - g.open).abs() / (g.high - g.low).replace(0,np.nan)
    g['vol_mean_prev60'] = g.quote_vol.shift(1).rolling(60, min_periods=45).mean()
    g['range_med_prev60'] = g.range_pct.shift(1).rolling(60, min_periods=45).median()
    g['base_hi_prev60'] = g.high.shift(1).rolling(60, min_periods=60).max()
    g['base_lo_prev60'] = g.low.shift(1).rolling(60, min_periods=60).min()
    g['base_width60'] = (g.base_hi_prev60-g.base_lo_prev60) / g.close.shift(1).replace(0,np.nan)
    g['prev180_hi'] = g.high.shift(61).rolling(180, min_periods=120).max()
    g['prev180_lo'] = g.low.shift(61).rolling(180, min_periods=120).min()
    g['width180'] = (g.prev180_hi-g.prev180_lo) / g.close.shift(1).replace(0,np.nan)
    g['compression'] = g.base_width60 / g.width180.replace(0,np.nan)
    g['vol_ratio'] = g.quote_vol / g.vol_mean_prev60.replace(0,np.nan)
    g['range_ratio'] = g.range_pct / g.range_med_prev60.replace(0,np.nan)
    # Prior 60m high/low; do not include current candle.
    g['break_hi'] = g.high.shift(1).rolling(60, min_periods=60).max()
    g['break_lo'] = g.low.shift(1).rolling(60, min_periods=60).min()
    return g


def build_signals(g, symbol):
    rows=[]
    last_signal = {'PREALERTA':-10**9,'RUPTURA':-10**9,'RETESTEO':-10**9,'EXPANSION':-10**9}
    active_breaks=[]
    for i,r in g.iterrows():
        if i < 240: continue
        ts=int(r.time_ms)
        # 1) Prealerta de base: 60m estrechos frente a las 3h anteriores y volumen moderado.
        base_ok = (pd.notna(r.base_width60) and pd.notna(r.compression) and
                   r.base_width60 <= 0.025 and r.compression <= 0.65 and
                   pd.notna(r.vol_mean_prev60) and r.vol_mean_prev60 > 0)
        quiet_ratio = (g.quote_vol.iloc[max(0,i-59):i+1].mean() /
                       max(g.quote_vol.iloc[max(0,i-239):max(1,i-59)].mean(),1e-12))
        if base_ok and quiet_ratio <= 0.90 and i-last_signal['PREALERTA'] >= COOLDOWN:
            rows.append(signal_row(symbol,r,'PREALERTA','NEUTRAL',i,0.0,'Base comprimida; no es entrada'))
            last_signal['PREALERTA']=i
        # 2) Ruptura de rango: cierre cruza el extremo previo + buffer y hay expansión de volumen/rango.
        long_break = (pd.notna(r.break_hi) and r.close > r.break_hi*1.0015 and
                      r.vol_ratio >= 2.0 and r.range_ratio >= 1.5 and r.body_frac >= 0.50)
        short_break = (pd.notna(r.break_lo) and r.close < r.break_lo*0.9985 and
                       r.vol_ratio >= 2.0 and r.range_ratio >= 1.5 and r.body_frac >= 0.50)
        direction = 'LONG' if long_break else ('SHORT' if short_break else None)
        if direction and i-last_signal['RUPTURA'] >= COOLDOWN:
            lvl=float(r.break_hi if direction=='LONG' else r.break_lo)
            rows.append(signal_row(symbol,r,'RUPTURA',direction,i,lvl,'Cierre confirmado fuera del rango previo'))
            active_breaks.append({'i':i,'level':lvl,'direction':direction,'done':False})
            last_signal['RUPTURA']=i
        # 3) Retesteo: tras ruptura, vuelta al nivel y cierre recuperándolo, dentro de 30 velas.
        for b in active_breaks:
            age=i-b['i']
            if b['done'] or age < 1 or age > 30: continue
            lvl=b['level']
            if b['direction']=='LONG':
                touched = r.low <= lvl*1.003
                held = r.close >= lvl*1.001
            else:
                touched = r.high >= lvl*0.997
                held = r.close <= lvl*0.999
            if touched and held and i-last_signal['RETESTEO'] >= COOLDOWN:
                rows.append(signal_row(symbol,r,'RETESTEO',b['direction'],i,lvl,'Retesteo y cierre de recuperación del nivel'))
                b['done']=True; last_signal['RETESTEO']=i
        # 4) Expansión explosiva. Anti-persecución: no alertar si cierre ya está >8% del cierre de hace 60m.
        ref = g.close.iloc[i-60] if i>=60 else np.nan
        extension = abs(pct(r.close,ref)) if pd.notna(ref) and ref else np.nan
        up = (r.close > r.open and r.vol_ratio >= 3.0 and r.range_ratio >= 3.0 and
              r.body_frac >= 0.60 and (r.close-r.low)/max(r.high-r.low,1e-12) >= 0.75)
        dn = (r.close < r.open and r.vol_ratio >= 3.0 and r.range_ratio >= 3.0 and
              r.body_frac >= 0.60 and (r.high-r.close)/max(r.high-r.low,1e-12) >= 0.75)
        expdir='LONG' if up else ('SHORT' if dn else None)
        if expdir and (pd.isna(extension) or extension <= 8.0) and i-last_signal['EXPANSION'] >= COOLDOWN:
            rows.append(signal_row(symbol,r,'EXPANSION',expdir,i,0.0,'Expansión confirmada al cierre; filtro anti-persecución'))
            last_signal['EXPANSION']=i
    return rows


def signal_row(symbol,r,module,direction,i,level,note):
    return {'symbol':symbol,'module':module,'direction':direction,'signal_time_utc':r.time_utc if 'time_utc' in r else pd.to_datetime(r.time_ms,unit='ms',utc=True).isoformat(),
            'signal_time_ms':int(r.time_ms),'signal_close':float(r.close),'reference_level':float(level),
            'quote_vol':float(r.quote_vol),'vol_ratio':float(r.vol_ratio) if pd.notna(r.vol_ratio) else np.nan,
            'range_ratio':float(r.range_ratio) if pd.notna(r.range_ratio) else np.nan,
            'body_fraction':float(r.body_frac) if pd.notna(r.body_frac) else np.nan,'note':note,'index':int(i)}


def evaluate(g, sig):
    i=sig['index']; direction=sig['direction']; entry_i=i+1
    if entry_i >= len(g): return None
    entry=float(g.open.iloc[entry_i])
    out={k:v for k,v in sig.items() if k!='index'}
    out['entry_assumption']='siguiente_apertura_1m'
    out['entry_price']=entry
    for h in HORIZONS:
        end=min(len(g),entry_i+h)
        if end<=entry_i: continue
        future=g.iloc[entry_i:end]
        if direction=='LONG':
            mfe=(future.high.max()/entry-1)*100
            mae=(future.low.min()/entry-1)*100
        elif direction=='SHORT':
            mfe=(entry/future.low.min()-1)*100
            mae=(entry/future.high.max()-1)*100
        else:
            mfe=(future.high.max()/entry-1)*100
            mae=(future.low.min()/entry-1)*100
        out[f'mfe_{h}m_pct']=mfe
        out[f'mae_{h}m_pct']=mae
        out[f'close_{h}m_pct']=pct(float(future.close.iloc[-1]),entry)*(1 if direction!='SHORT' else -1) if direction!='NEUTRAL' else pct(float(future.close.iloc[-1]),entry)
    return out


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--input',default='datos/velas_historicas_bitunix.csv')
    ap.add_argument('--outdir',default='resultados_backtest')
    args=ap.parse_args()
    src=Path(args.input)
    if not src.exists(): raise SystemExit(f'No encuentro {src}. Coloca ahí velas_historicas_bitunix.csv')
    outdir=Path(args.outdir); outdir.mkdir(parents=True,exist_ok=True)
    df=load_data(src)
    signals=[]; evaluations=[]; coverage=[]
    for symbol,raw in df.groupby('symbol'):
        g=enrich(raw.sort_values('time_ms'))
        coverage.append({'symbol':symbol,'candles_1m':len(g),'first_utc':g.time_utc.iloc[0] if 'time_utc' in g else pd.to_datetime(g.time_ms.iloc[0],unit='ms',utc=True).isoformat(),'last_utc':g.time_utc.iloc[-1] if 'time_utc' in g else pd.to_datetime(g.time_ms.iloc[-1],unit='ms',utc=True).isoformat()})
        sigs=build_signals(g,symbol)
        for s in sigs:
            signals.append({k:v for k,v in s.items() if k!='index'})
            ev=evaluate(g,s)
            if ev: evaluations.append(ev)
    sigdf=pd.DataFrame(signals); evdf=pd.DataFrame(evaluations)
    sigdf.to_csv(outdir/'senales_backtest.csv',index=False)
    evdf.to_csv(outdir/'metricas_por_senal.csv',index=False)
    pd.DataFrame(coverage).to_csv(outdir/'cobertura.csv',index=False)
    if not evdf.empty:
        summary=evdf.groupby(['symbol','module','direction']).agg(
            signals=('signal_time_ms','count'),
            median_mfe_15m=('mfe_15m_pct','median'),median_mae_15m=('mae_15m_pct','median'),
            median_mfe_60m=('mfe_60m_pct','median'),median_mae_60m=('mae_60m_pct','median'),
            pct_mfe_ge_2_15m=('mfe_15m_pct',lambda x:(x>=2).mean()*100),
            pct_mfe_ge_5_60m=('mfe_60m_pct',lambda x:(x>=5).mean()*100)).reset_index()
    else: summary=pd.DataFrame()
    summary.to_csv(outdir/'resumen_modulos.csv',index=False)
    lines=['BACKTEST CAUSAL BITUNIX — SOLO VELAS 1M CERRADAS',
           'Señal calculada con datos disponibles hasta el cierre de esa vela.',
           'Entrada simulada en la apertura de la vela 1m siguiente.',
           'MFE/MAE son recorridos posteriores, no predictores ni garantías.',
           'PREALERTA es neutral y no es una entrada direccional.',
           'No se puede reconstruir el estado intravela con estas velas históricas.',
           f'Velas 1m: {len(df)}',f'Señales: {len(sigdf)}',
           f'Archivo de señales: senales_backtest.csv',f'Archivo de métricas: metricas_por_senal.csv',
           f'Archivo resumen: resumen_modulos.csv']
    (outdir/'LEEME_resultados.txt').write_text('\n'.join(lines),encoding='utf-8')
    print('\n'.join(lines))
    if not summary.empty: print('\n'+summary.to_string(index=False))

if __name__=='__main__': main()

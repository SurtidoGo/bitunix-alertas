"""Clasificador conservador de impulso y primer retroceso en velas 15m.

Calcula SMA(5/10/20), como las MA del gráfico del usuario. Solo usa velas
cerradas que entrega el escáner; no emite órdenes ni considera un toque de MA20
como señal por sí solo.
"""
import numpy as np
import pandas as pd


def analyze_15m_pullback(frame, price=None):
    empty = {"stage":"DATOS_INSUFICIENTES","confirmed":False,
             "reason":"No hay historial cerrado suficiente para MA5/MA10/MA20."}
    if frame is None or len(frame) < 35:
        return empty
    d=frame.copy().reset_index(drop=True)
    close=pd.to_numeric(d["close"],errors="coerce")
    for n in (5,10,20):
        d[f"ma{n}"]=close.rolling(n).mean()
    if "atr_pct" not in d:
        prev=close.shift()
        tr=pd.concat([(d["high"]-d["low"]),(d["high"]-prev).abs(),
                      (d["low"]-prev).abs()],axis=1).max(axis=1)
        d["atr_pct"]=tr.rolling(14).mean()/close*100
    d=d.dropna(subset=["ma5","ma10","ma20","atr_pct"]).reset_index(drop=True)
    if len(d)<25:
        return empty

    last=d.iloc[-1]
    p=float(price if price is not None else last.close)
    ma5,ma10,ma20=(float(last[f"ma{x}"]) for x in (5,10,20))
    prev_ma20=float(d.ma20.iloc[-6])
    slope=(ma20/prev_ma20-1)*100 if prev_ma20 else 0.0
    dist=(p/ma20-1)*100 if ma20 else 0.0
    atr_pct=float(last.atr_pct)
    max_extension=min(3.0,max(1.25,atr_pct*0.75))
    aligned=ma5>ma10>ma20
    rising=slope>0.03
    above=p>=ma20*0.997

    # Busca el máximo de impulso reciente y mide cuántas velas lleva corrigiendo.
    look=d.tail(16).reset_index(drop=True)
    peak_idx=int(look.high.astype(float).to_numpy().argmax())
    peak=float(look.high.iloc[peak_idx])
    bars_since_peak=len(look)-1-peak_idx
    start_idx=max(0,peak_idx-12)
    impulse_start=float(look.close.iloc[start_idx])
    impulse=(peak/impulse_start-1)*100 if impulse_start else 0.0
    pullback_from_peak=(p/peak-1)*100 if peak else 0.0

    pullback_window=look.iloc[max(peak_idx+1,len(look)-6):]
    if pullback_window.empty:
        pullback_window=look.tail(4)
    touched_ma20=bool(float(pullback_window.low.min())<=ma20*1.012)
    near_ma20=abs(dist)<=max_extension
    last_close=float(last.close)
    last_open=float(last.open)
    previous_close=float(d.close.iloc[-2])
    reclaimed=bool(last_close>=ma20 and p>=ma20*0.997 and
                   (last_close>last_open or last_close>previous_close))
    last3=d.tail(3)
    closes_below=int((last3.close.astype(float)<last3.ma20*0.995).sum())
    broken_structure=bool((p<ma20*0.985 and slope<=0) or
                          (closes_below>=2 and slope<=0))

    # Ruptura temprana de un rango de 20 velas, validada por cierre y volumen
    # relativo; si el precio se separó mucho de MA20 se espera retesteo.
    breakout_ref=float(d.high.iloc[-24:-4].max()) if len(d)>=24 else float(d.high.iloc[:-4].max())
    breakout_candle=False
    breakout_ratio=None
    for j in range(max(20,len(d)-4),len(d)):
        prev_high=float(d.high.iloc[max(0,j-20):j].max())
        row=d.iloc[j]
        rng=max(float(row.high)-float(row.low),1e-12)
        body_ratio=(float(row.close)-float(row.open))/rng
        vol_ratio=float(row.get("vol_ratio",0) or 0)
        if float(row.close)>prev_high*1.001 and body_ratio>=0.45 and vol_ratio>=1.8:
            breakout_candle=True
            breakout_ratio=vol_ratio

    stage="OBSERVAR"
    confirmed=False
    reason="No hay estructura de entrada temprana suficientemente clara."
    if broken_structure:
        stage="RIESGO_CAMBIO_TENDENCIA"
        reason="Dos cierres recientes bajo MA20 o pérdida clara de MA20 con pendiente no alcista."
    elif impulse>=2.0 and 1<=bars_since_peak<=8 and -5.0<=pullback_from_peak<=-0.5 and touched_ma20 and rising and aligned:
        if not near_ma20:
            stage="PRIMER_RETROCESO_EXTENDIDO"
            reason="Hubo primer retroceso hacia MA20, pero el precio ya se separó demasiado; no perseguir."
        else:
            stage="PRIMER_RETROCESO"
            confirmed=bool(reclaimed)
            reason=("Primer impulso + retroceso reciente a MA20 + recuperación en vela cerrada."
                    if confirmed else "Primer retroceso a MA20; esperar cierre de recuperación.")
    elif breakout_candle and aligned and rising:
        if dist>max_extension:
            stage="RUPTURA_EXTENDIDA_ESPERAR_RETEST"
            reason="Ruptura 15m con volumen relativo, pero demasiado lejos de MA20 para una entrada prudente."
        else:
            stage="DESPERTANDO"
            confirmed=bool(last_close>breakout_ref and dist<=max_extension)
            reason="Ruptura reciente de rango con vela de cuerpo amplio, volumen relativo y MA20 ascendente."
    elif aligned and rising and above:
        if dist>max_extension:
            stage="EXTENDIDA_ESPERAR_MA20"
            reason="Medias alineadas, pero precio demasiado alejado de MA20; esperar corrección."
        else:
            stage="CONTINUACION"
            confirmed=bool(near_ma20 and reclaimed and touched_ma20)
            reason="Tendencia alcista ordenada; solo considerar entrada tras apoyo/recuperación reciente de MA20."
    elif p<ma20 and rising:
        stage="PERDIDA_MA20_ESPERAR_RECUPERACION"
        reason="Precio bajo MA20 pero la media aún sube; exigir recuperación, no anticipar."
    return {
        "stage":stage,"confirmed":bool(confirmed),"reason":reason,
        "ma5":ma5,"ma10":ma10,"ma20":ma20,"ma20_slope_pct":slope,
        "distance_to_ma20_pct":dist,"max_entry_extension_pct":max_extension,
        "atr_pct_15m":atr_pct,"impulse_pct":impulse,
        "pullback_from_peak_pct":pullback_from_peak,"bars_since_impulse_peak":bars_since_peak,
        "aligned":bool(aligned),"ma20_rising":bool(rising),
        "touched_ma20":bool(touched_ma20),"recovered_ma20":bool(reclaimed),
        "recent_closes_below_ma20":closes_below,
        "breakout_volume_ratio_15m":breakout_ratio,
        "last_closed_15m":int(last.time) if "time" in last else None,
    }

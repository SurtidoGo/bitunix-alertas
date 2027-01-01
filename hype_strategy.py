"""Detección de base defendida y primera expansión en velas 4H cerradas."""
import numpy as np


def analyze_hype_base(frame, current_price=None):
    empty = {"hype_stage":"DATOS_INSUFICIENTES","base_high":None,"base_low":None,
             "breakout_volume_ratio":None,"base_support_tests":0,"base_hold_bars":0,
             "hype_confirmed":False,"hype_reason":"Historial insuficiente."}
    if frame is None or len(frame) < 70:
        return empty
    d=frame.reset_index(drop=True).copy()
    for col in ("open","high","low","close","quoteVol"):
        d[col]=d[col].astype(float)
    p=float(current_price if current_price is not None else d.close.iloc[-1])
    start=max(24,len(d)-42)
    found=None
    # Search recent 4H breakouts; each base is the 18 candles immediately before the break.
    for i in range(start,len(d)):
        base=d.iloc[i-18:i]
        candle=d.iloc[i]
        bh=float(base.high.max()); bl=float(base.low.min())
        width=(bh-bl)/max(bl,1e-12)*100
        prior_vol=float(base.quoteVol.median())
        vr=float(candle.quoteVol/prior_vol) if prior_vol>0 else 0
        if width<=18 and float(candle.close)>bh*1.002 and vr>=2.0:
            found=(i,bh,bl,vr,width)
    if found:
        i,bh,bl,vr,width=found
        after=d.iloc[i+1:]
        hold_bars=len(after)
        tolerance=max((bh-bl)*0.12,bl*0.008)
        min_after=float(after.low.min()) if len(after) else float(d.low.iloc[i])
        support_tests=sum(1 for _,r in after.iterrows()
                          if float(r.low)<=bl+tolerance and float(r.close)>bl)
        base_held=min_after>=bl-tolerance
        retested=bool(len(after) and float(after.low.min())<=bh*1.018)
        reclaimed=bool(len(after) and float(after.close.iloc[-1])>bh)
        dist_high=(p/bh-1)*100
        if not base_held:
            stage="RUPTURA_FALLIDA_BASE_PERDIDA"
            reason="La expansión perdió el mínimo de la base; no perseguir."
            confirmed=False
        elif len(after)>=6 and retested and reclaimed and -1.5<=dist_high<=5.0:
            stage="RETEST_BASE_DEFENDIDA"
            reason="Ruptura con volumen; retroceso posterior defendió el mínimo de la base y recuperó la zona rota."
            confirmed=True
        elif len(after)>=6 and retested and not reclaimed:
            stage="BASE_DEFENDIDA_ESPERAR_RECLAIM"
            reason="Volvió a la base y respetó su mínimo durante varias velas 4H; falta recuperar el nivel de ruptura."
            confirmed=False
        elif len(after)==0 or not retested:
            stage="RUPTURA_ESPERAR_RETEST"
            reason="Ruptura de base con volumen; todavía no hay retesteo suficiente."
            confirmed=False
        else:
            stage="RUPTURA_EN_SEGUIMIENTO"
            reason="Ruptura detectada; esperar más velas para validar defensa del mínimo."
            confirmed=False
        return {"hype_stage":stage,"base_high":bh,"base_low":bl,
                "breakout_volume_ratio":vr,"base_width_pct":width,
                "base_support_tests":support_tests,"base_hold_bars":hold_bars,
                "base_hold_low":base_held,"base_retested":retested,
                "base_reclaimed":reclaimed,"distance_to_base_high_pct":dist_high,
                "hype_confirmed":confirmed,"hype_reason":reason,
                "breakout_time":int(candle.time) if "time" in d else None}
    # No fresh breakout: identify a quiet, repeatedly defended multi-day base.
    base=d.tail(36)
    bh=float(base.high.max()); bl=float(base.low.min())
    width=(bh-bl)/max(bl,1e-12)*100
    tolerance=max((bh-bl)*0.12,bl*0.008)
    tests=sum(1 for _,r in base.iterrows()
              if float(r.low)<=bl+tolerance and float(r.close)>bl)
    if width<=14 and tests>=3 and p<=bh*1.025:
        return {"hype_stage":"BASE_DEFENDIDA_PREBREAKOUT","base_high":bh,"base_low":bl,
                "breakout_volume_ratio":None,"base_width_pct":width,
                "base_support_tests":tests,"base_hold_bars":len(base),
                "base_hold_low":True,"base_retested":False,"base_reclaimed":False,
                "distance_to_base_high_pct":(p/bh-1)*100,
                "hype_confirmed":False,
                "hype_reason":"Base de varios días con varios rechazos del mínimo; vigilar ruptura con volumen."}
    return {"hype_stage":"SIN_BASE_CLARA","base_high":bh,"base_low":bl,
            "breakout_volume_ratio":None,"base_width_pct":width,
            "base_support_tests":tests,"base_hold_bars":len(base),
            "base_hold_low":None,"base_retested":False,"base_reclaimed":False,
            "distance_to_base_high_pct":(p/bh-1)*100,
            "hype_confirmed":False,"hype_reason":"No se detectó una base defendida ni ruptura reciente válida."}

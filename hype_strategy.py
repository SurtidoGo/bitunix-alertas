"""Detector de trending temprano: base 4H, ruptura con volumen y defensa del suelo.

El volumen es quoteVol OHLCV (no delta/CVD). Se usa como confirmación auxiliar
de una ruptura cerrada, nunca como prueba de compras netas o de actividad institucional.
"""
def _pivot_lows(frame, floor, tolerance, min_spacing=3):
    lows=frame["low"].astype(float).to_numpy()
    closes=frame["close"].astype(float).to_numpy()
    pivots=[]
    for i in range(1,len(lows)-1):
        local=(lows[i]<=lows[i-1] and lows[i]<lows[i+1]) or (lows[i]<lows[i-1] and lows[i]<=lows[i+1])
        defended=(lows[i]<=floor+tolerance and closes[i]>floor+tolerance*0.1)
        if local and defended and (not pivots or i-pivots[-1]>=min_spacing):
            pivots.append(i)
    return pivots


def analyze_hype_base(frame, current_price=None):
    empty={"hype_stage":"DATOS_INSUFICIENTES","base_high":None,"base_low":None,
           "breakout_volume_ratio":None,"base_support_tests":0,"base_hold_bars":0,
           "hype_confirmed":False,"hype_reason":"No hay al menos 70 velas 4H válidas."}
    if frame is None or len(frame)<70:
        return empty
    d=frame.reset_index(drop=True).copy()
    for col in ("open","high","low","close","quoteVol"):
        d[col]=d[col].astype(float)
    p=float(current_price if current_price is not None else d.close.iloc[-1])

    # Encuentra la ruptura más reciente de una base de 18 velas (72 horas).
    found=None
    for i in range(max(18,len(d)-42),len(d)):
        base=d.iloc[i-18:i]
        candle=d.iloc[i]
        bh=float(base.high.max()); bl=float(base.low.min())
        width=(bh-bl)/max(bl,1e-12)*100
        median_vol=float(base.quoteVol.median())
        volume_ratio=float(candle.quoteVol/median_vol) if median_vol>0 else 0.0
        rng=max(float(candle.high)-float(candle.low),1e-12)
        close_location=(float(candle.close)-float(candle.low))/rng
        body_ratio=(float(candle.close)-float(candle.open))/rng
        bullish_close=float(candle.close)>float(candle.open)
        valid_break=(width<=18.0 and float(candle.close)>bh*1.002
                     and volume_ratio>=1.8 and bullish_close
                     and close_location>=0.68 and body_ratio>=0.45)
        if valid_break:
            found=(i,bh,bl,volume_ratio,width,close_location,body_ratio)

    if found:
        i,bh,bl,vr,width,close_loc,body_ratio=found
        after=d.iloc[i+1:]
        n=len(after)
        tolerance=max((bh-bl)*0.10,bl*0.006)
        min_after=float(after.low.min()) if n else float(d.low.iloc[i])
        # Una mecha aislada bajo el suelo puede ser barrida de liquidez:
        # invalidamos solo si una vela 4H cierra claramente por debajo.
        floor_breaches = bool(n and ((after.low < bl-tolerance) &
                                     (after.close < bl-tolerance*0.15)).any())
        held=not floor_breaches
        retest=bool(n and float(after.low.min())<=bh*1.015)
        reclaimed=bool(n and float(after.close.iloc[-1])>bh)
        pivots=_pivot_lows(after,bl,tolerance,min_spacing=3) if n>=3 else []
        tests=len(pivots)
        dist=(p/bh-1.0)*100.0
        hold_days=n*4.0/24.0

        if not held:
            stage,confirmed,reason="RUPTURA_FALLIDA_BASE_PERDIDA",False,(
                "Una vela 4H cerró claramente por debajo del mínimo de la base; estructura invalidada."
            )
        elif n>=12 and retest and reclaimed:
            stage="RETEST_BASE_DEFENDIDA"
            confirmed=bool(-2.0<=dist<=4.0)
            reason=("Ruptura cerrada con volumen, retesteo y suelo defendido durante al menos 2 días; "
                    "el precio recuperó el techo de la base."
                    if confirmed else
                    "La base fue defendida y recuperó el techo, pero el precio está demasiado separado del nivel.")
        elif n>=12 and retest and not reclaimed:
            stage,confirmed,reason="BASE_DEFENDIDA_ESPERAR_RECLAIM",False,(
                "El precio regresó a la base y no perdió su mínimo durante al menos 2 días; falta recuperar el techo."
            )
        elif n>=12 and not retest:
            stage,confirmed,reason="RUPTURA_ESPERAR_RETEST",False,(
                "Ruptura con volumen, pero todavía no volvió a comprobar la zona; no perseguir."
            )
        else:
            stage,confirmed,reason="RUPTURA_EN_OBSERVACION",False,(
                "Ruptura y suelo intacto, pero aún no hay suficiente tiempo (2 días) para validar la defensa."
            )
        return {
            "hype_stage":stage,"base_high":bh,"base_low":bl,
            "breakout_volume_ratio":vr,"breakout_close_location":close_loc,
            "breakout_body_ratio":body_ratio,"base_width_pct":width,
            "base_support_tests":tests,"base_hold_bars":n,"base_hold_days":hold_days,
            "base_hold_low":held,"base_floor_close_breach":floor_breaches,
            "base_sweep_wick":bool(n and min_after<bl-tolerance and held),
            "base_retested":retest,"base_reclaimed":reclaimed,
            "distance_to_base_high_pct":dist,"hype_confirmed":bool(confirmed),
            "hype_reason":reason,"breakout_time":int(candle.time) if "time" in d else None,
        }

    base=d.tail(36)
    bh=float(base.high.max()); bl=float(base.low.min())
    width=(bh-bl)/max(bl,1e-12)*100
    tolerance=max((bh-bl)*0.10,bl*0.006)
    pivots=_pivot_lows(base,bl,tolerance,min_spacing=3)
    tests=len(pivots)
    dist=(p/bh-1.0)*100
    floor_held=float(base.low.min())>=bl-tolerance
    if width<=16.0 and tests>=3 and floor_held and -1.0<=dist<=2.5:
        stage="BASE_DEFENDIDA_PREBREAKOUT"
        reason="Base de varios días, rango contenido y al menos 3 mínimos locales defendidos; esperar ruptura cerrada con volumen."
    else:
        stage="SIN_BASE_CLARA"
        reason="No se detecta base comprimida con varios rechazos separados ni ruptura reciente válida."
    return {
        "hype_stage":stage,"base_high":bh,"base_low":bl,
        "breakout_volume_ratio":None,"breakout_close_location":None,
        "breakout_body_ratio":None,"base_width_pct":width,
        "base_support_tests":tests,"base_hold_bars":len(base),
        "base_hold_days":len(base)*4.0/24.0,
        "base_hold_low":floor_held,"base_retested":False,"base_reclaimed":False,
        "distance_to_base_high_pct":dist,"hype_confirmed":False,"hype_reason":reason,
    }

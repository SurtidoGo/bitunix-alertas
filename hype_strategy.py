"""Detección de base defendida y primera expansión en velas 4H cerradas."""
def analyze_hype_base(frame, current_price=None):
    empty={"hype_stage":"DATOS_INSUFICIENTES","base_high":None,"base_low":None,
           "breakout_volume_ratio":None,"base_support_tests":0,"base_hold_bars":0,
           "hype_confirmed":False,"hype_reason":"Historial insuficiente."}
    if frame is None or len(frame)<70:return empty
    d=frame.reset_index(drop=True).copy()
    for c in ("open","high","low","close","quoteVol"): d[c]=d[c].astype(float)
    p=float(current_price if current_price is not None else d.close.iloc[-1])
    found=None
    for i in range(max(24,len(d)-42),len(d)):
        base=d.iloc[i-18:i]; candle=d.iloc[i]
        bh=float(base.high.max()); bl=float(base.low.min())
        width=(bh-bl)/max(bl,1e-12)*100
        med=float(base.quoteVol.median()); vr=float(candle.quoteVol/med) if med>0 else 0
        if width<=18 and float(candle.close)>bh*1.002 and vr>=2.0:
            found=(i,bh,bl,vr,width)
    if found:
        i,bh,bl,vr,width=found; after=d.iloc[i+1:]; n=len(after)
        tol=max((bh-bl)*.12,bl*.008)
        min_after=float(after.low.min()) if n else float(d.low.iloc[i])
        held=min_after>=bl-tol
        retest=bool(n and float(after.low.min())<=bh*1.018)
        reclaim=bool(n and float(after.close.iloc[-1])>bh)
        tests=sum(1 for _,r in after.iterrows() if float(r.low)<=bl+tol and float(r.close)>bl)
        dist=(p/bh-1)*100
        if not held: stage,confirmed,reason="RUPTURA_FALLIDA_BASE_PERDIDA",False,"La expansión perdió el mínimo de la base; descartar."
        elif n>=6 and retest and reclaim and -1.5<=dist<=5:
            stage,confirmed,reason="RETEST_BASE_DEFENDIDA",True,"Ruptura con volumen; retesteo, mínimo de base defendido y techo recuperado."
        elif n>=6 and retest and not reclaim:
            stage,confirmed,reason="BASE_DEFENDIDA_ESPERAR_RECLAIM",False,"Defendió el mínimo de la base durante varias velas 4H; falta recuperar el techo."
        elif n==0 or not retest:
            stage,confirmed,reason="RUPTURA_ESPERAR_RETEST",False,"Ruptura con volumen; esperar retesteo, no perseguir."
        else: stage,confirmed,reason="RUPTURA_EN_SEGUIMIENTO",False,"Esperar más velas para validar la defensa."
        return {"hype_stage":stage,"base_high":bh,"base_low":bl,"breakout_volume_ratio":vr,
                "base_width_pct":width,"base_support_tests":tests,"base_hold_bars":n,
                "base_hold_low":held,"base_retested":retest,"base_reclaimed":reclaim,
                "distance_to_base_high_pct":dist,"hype_confirmed":confirmed,"hype_reason":reason,
                "breakout_time":int(candle.time) if "time" in d else None}
    base=d.tail(36); bh=float(base.high.max()); bl=float(base.low.min())
    width=(bh-bl)/max(bl,1e-12)*100; tol=max((bh-bl)*.12,bl*.008)
    tests=sum(1 for _,r in base.iterrows() if float(r.low)<=bl+tol and float(r.close)>bl)
    if width<=14 and tests>=3 and p<=bh*1.025:
        return {"hype_stage":"BASE_DEFENDIDA_PREBREAKOUT","base_high":bh,"base_low":bl,
                "breakout_volume_ratio":None,"base_width_pct":width,"base_support_tests":tests,
                "base_hold_bars":len(base),"base_hold_low":True,"base_retested":False,
                "base_reclaimed":False,"distance_to_base_high_pct":(p/bh-1)*100,
                "hype_confirmed":False,"hype_reason":"Base de varios días con mínimos defendidos; vigilar ruptura con volumen."}
    return {"hype_stage":"SIN_BASE_CLARA","base_high":bh,"base_low":bl,"breakout_volume_ratio":None,
            "base_width_pct":width,"base_support_tests":tests,"base_hold_bars":len(base),
            "base_hold_low":None,"base_retested":False,"base_reclaimed":False,
            "distance_to_base_high_pct":(p/bh-1)*100,"hype_confirmed":False,
            "hype_reason":"No se detectó una base defendida ni ruptura reciente válida."}

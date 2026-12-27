"""V7.2 experimental: lecturas OHLCV informativas, sin afectar señales."""
def f(row, key, default=0.0):
    try:
        return float(row[key])
    except Exception:
        return default

def pivots(df, side, left=3, right=3):
    out=[]
    if df is None or len(df)<left+right+8: return out
    key="low" if side=="LONG" else "high"
    for i in range(max(left,len(df)-100),len(df)-right):
        w=df.iloc[i-left:i+right+1]
        v=f(df.iloc[i],key)
        if side=="LONG" and v==float(w[key].min()) and int((w[key]==v).sum())==1:
            out.append((i,v,f(df.iloc[i],"rsi")))
        if side=="SHORT" and v==float(w[key].max()) and int((w[key]==v).sum())==1:
            out.append((i,v,f(df.iloc[i],"rsi")))
    return out

def divergence(df, side, tf):
    p=pivots(df,side)
    if len(p)<2: return None
    a,b=p[-2],p[-1]
    if len(df)-1-b[0]>12: return None
    if side=="LONG":
        if b[1]<a[1] and b[2]>a[2]: return "REGULAR ALCISTA "+tf
        if b[1]>a[1] and b[2]<a[2]: return "OCULTA ALCISTA "+tf
    else:
        if b[1]>a[1] and b[2]<a[2]: return "REGULAR BAJISTA "+tf
        if b[1]<a[1] and b[2]>a[2]: return "OCULTA BAJISTA "+tf
    return None

def candle_pattern(df, side):
    if df is None or len(df)<2: return "No evaluable"
    c,p=df.iloc[-1],df.iloc[-2]
    o,h,l,cl=[f(c,k) for k in ("open","high","low","close")]
    po,pc=f(p,"open"),f(p,"close")
    span=max(h-l,1e-12); body=abs(cl-o); upper=h-max(o,cl); lower=min(o,cl)-l
    if body/span<=.10: return "DOJI · indecisión"
    if lower>=body*2 and upper<=body*.8 and cl>l+span*.60: return "MARTILLO / RECHAZO INFERIOR"
    if upper>=body*2 and lower<=body*.8 and cl<l+span*.40: return "ESTRELLA / RECHAZO SUPERIOR"
    if cl>o and pc<po and cl>=po and o<=pc: return "ENVOLVENTE ALCISTA"
    if cl<o and pc>po and cl<=po and o>=pc: return "ENVOLVENTE BAJISTA"
    if body/span>=.70: return "IMPULSO ALCISTA" if cl>o else "IMPULSO BAJISTA"
    return "Sin patrón destacado"

def defense(m15,h1,side):
    if m15 is None or h1 is None or len(m15)<1 or len(h1)<20: return "No evaluable"
    c=m15.iloc[-1]; atr=max(f(c,"atr"),1e-12); tol=atr*.25; w=h1.iloc[-40:-1]
    if side=="LONG":
        level=float(w["low"].min())
        if f(c,"low")<=level+tol and f(c,"close")>level and f(c,"close")>f(c,"open"):
            return f"SOPORTE DEFENDIDO {level:.8g}"
        if f(c,"close")<level-tol: return f"SOPORTE PERDIDO {level:.8g}"
        return f"Soporte sin defensa confirmada {level:.8g}"
    level=float(w["high"].max())
    if f(c,"high")>=level-tol and f(c,"close")<level and f(c,"close")<f(c,"open"):
        return f"RESISTENCIA DEFENDIDA {level:.8g}"
    if f(c,"close")>level+tol: return f"RESISTENCIA SUPERADA {level:.8g}"
    return f"Resistencia sin defensa confirmada {level:.8g}"

def volume_read(df,side,tf):
    if df is None or len(df)<21: return tf+": datos insuficientes"
    c=df.iloc[-1]; ratio=f(c,"vol_ratio",1); atr=max(f(c,"atr"),1e-12)
    rng=max(f(c,"high")-f(c,"low"),0); body=abs(f(c,"close")-f(c,"open"))
    favorable=(f(c,"close")>f(c,"open")) if side=="LONG" else (f(c,"close")<f(c,"open"))
    if ratio>=1.5 and rng/atr<.6: label="mucho volumen y poco avance (posible absorción)"
    elif ratio>=1.5 and favorable and body/max(rng,1e-12)>=.55: label="volumen elevado acompaña dirección"
    elif ratio>=1.5 and not favorable: label="volumen elevado contra dirección"
    elif ratio<.7: label="volumen débil"
    elif favorable: label="volumen normal acompaña dirección"
    else: label="volumen mixto"
    return f"{tf} {ratio:.2f}x · {label}"

def analizar_modulos_v72(m15,h1,h4,side):
    try:
        ds=[divergence(h4,side,"4H"),divergence(h1,side,"1H"),divergence(m15,side,"15M")]
        ds=[x for x in ds if x]
        return {"divergence":" / ".join(ds) if ds else "Sin divergencia reciente",
                "candle":candle_pattern(m15,side),"defense":defense(m15,h1,side),
                "volume15":volume_read(m15,side,"15M"),"volume1h":volume_read(h1,side,"1H")}
    except Exception:
        return {"divergence":"No disponible","candle":"No disponible","defense":"No disponible",
                "volume15":"No disponible","volume1h":"No disponible"}

def formatear_modulos_v72(d):
    if not d: return "No disponible"
    return ("Divergencia: "+d.get("divergence","No disponible")+"\n"+
            "Vela 15M: "+d.get("candle","No disponible")+"\n"+
            "Defensa 1H: "+d.get("defense","No disponible")+"\n"+
            "Volumen: "+d.get("volume15","No disponible")+" · "+d.get("volume1h","No disponible"))

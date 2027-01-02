"""Filtros conservadores de velas cerradas, estructura y niveles."""
import pandas as pd
import math

INTERVALOS_MS = {
    "1m": 60_000, "5m": 300_000, "15m": 900_000,
    "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000,
}


def filtrar_velas_cerradas(df, intervalo, ahora_ms):
    duracion = INTERVALOS_MS.get(intervalo)
    if duracion is None or df is None or df.empty:
        return None
    salida = df[df["time"] + duracion <= ahora_ms].copy()
    return salida.reset_index(drop=True)


def validar_regimen_4h(df, lado):
    """Exige alineación y pendiente de EMA50; reduce señales en rango."""
    if df is None or len(df) < 8:
        return False
    actual = df.iloc[-1]
    referencia = df.iloc[-5]
    if lado == "LONG":
        return bool(
            actual["ema20"] > actual["ema50"]
            and actual["close"] > actual["ema20"]
            and actual["ema50"] > referencia["ema50"]
        )
    return bool(
        actual["ema20"] < actual["ema50"]
        and actual["close"] < actual["ema20"]
        and actual["ema50"] < referencia["ema50"]
    )


def calidad_accion_precio(df, lado, atr):
    """Vela cerrada con cuerpo y cierre direccional, sin perseguir una vela extrema."""
    if df is None or len(df) < 1 or atr <= 0:
        return False, "SIN DATOS"
    v = df.iloc[-1]
    apertura, cierre = float(v["open"]), float(v["close"])
    alto, bajo = float(v["high"]), float(v["low"])
    rango = max(alto - bajo, 1e-12)
    cuerpo = abs(cierre - apertura)
    posicion_cierre = (cierre - bajo) / rango
    cuerpo_ratio = cuerpo / rango
    if cuerpo > atr * 1.8:
        return False, "VELA EXTENDIDA · POSIBLE FOMO"
    if lado == "LONG":
        ok = cierre > apertura and cuerpo_ratio >= 0.45 and posicion_cierre >= 0.68
    else:
        ok = cierre < apertura and cuerpo_ratio >= 0.45 and posicion_cierre <= 0.32
    return bool(ok), ("RECHAZO/CIERRE A FAVOR" if ok else "SIN RECHAZO CLARO")


def nivel_opuesto_mas_cercano(df, precio, lado, atr):
    """Detecta pivotes confirmados 2+2 y devuelve la barrera contraria más cercana."""
    if df is None or len(df) < 20 or atr <= 0 or precio <= 0:
        return {"level": None, "distance_atr": None, "touches": 0}
    pivotes = []
    inicio = max(2, len(df) - 100)
    for i in range(inicio, len(df) - 2):
        hi = float(df.iloc[i]["high"])
        lo = float(df.iloc[i]["low"])
        ventana = df.iloc[i-2:i+3]
        if hi == float(ventana["high"].max()) and (ventana["high"] == hi).sum() == 1:
            pivotes.append(("R", hi, i))
        if lo == float(ventana["low"].min()) and (ventana["low"] == lo).sum() == 1:
            pivotes.append(("S", lo, i))
    tipo = "R" if lado == "LONG" else "S"
    candidatos = [(p, i) for t, p, i in pivotes if t == tipo and
                  (p > precio if lado == "LONG" else p < precio)]

    # Los números redondos también concentran órdenes y decisiones psicológicas.
    magnitud = 10 ** math.floor(math.log10(precio))
    if lado == "LONG":
        psicologico = (math.floor(precio / magnitud) + 1) * magnitud
    else:
        psicologico = (math.ceil(precio / magnitud) - 1) * magnitud
    psicologico_resultado = None
    if psicologico > 0 and (
        (lado == "LONG" and psicologico > precio)
        or (lado == "SHORT" and psicologico < precio)
    ):
        psicologico_resultado = {
            "level": float(psicologico),
            "distance_atr": float(abs(psicologico - precio) / atr),
            "touches": 0,
            "kind": "NIVEL PSICOLÓGICO"
        }

    if not candidatos:
        return psicologico_resultado or {
            "level": None, "distance_atr": None, "touches": 0,
            "kind": "SIN NIVEL"
        }

    tolerancia = max(atr * 0.22, abs(precio) * 0.001)
    agrupados = []
    for nivel, indice in candidatos:
        grupo = next((g for g in agrupados if abs(g["level"] - nivel) <= tolerancia), None)
        if grupo is None:
            agrupados.append({"level": nivel, "indices": [indice]})
        else:
            grupo["indices"].append(indice)
            grupo["level"] = sum(
                float(df.iloc[j]["high"] if tipo == "R" else df.iloc[j]["low"])
                for j in grupo["indices"]
            ) / len(grupo["indices"])
    elegido = min(agrupados, key=lambda g: abs(g["level"] - precio))
    distancia = abs(elegido["level"] - precio) / atr
    if psicologico_resultado and psicologico_resultado["distance_atr"] < distancia:
        return psicologico_resultado

    return {
        "level": float(elegido["level"]),
        "distance_atr": float(distancia),
        "touches": len(elegido["indices"]),
        "kind": "PIVOTE"
    }


MAX_SPREAD_PCT = 0.35
MIN_PROFUNDIDAD_USDT = 1000.0


def evaluar_libro_ordenes(datos):
    """Control de ejecución con spread y profundidad top-5; no predice dirección."""
    if not isinstance(datos, dict):
        return None
    try:
        asks = [(float(x[0]), float(x[1])) for x in datos.get("asks", [])[:5]]
        bids = [(float(x[0]), float(x[1])) for x in datos.get("bids", [])[:5]]
        asks = [(p, q) for p, q in asks if p > 0 and q > 0]
        bids = [(p, q) for p, q in bids if p > 0 and q > 0]
        if not asks or not bids:
            return None
        mejor_venta = min(p for p, _ in asks)
        mejor_compra = max(p for p, _ in bids)
        if mejor_venta <= mejor_compra:
            return None
        medio = (mejor_venta + mejor_compra) / 2
        spread_pct = (mejor_venta - mejor_compra) / medio * 100
        profundidad_bid = sum(p * q for p, q in bids)
        profundidad_ask = sum(p * q for p, q in asks)
        valido = (
            spread_pct <= MAX_SPREAD_PCT
            and profundidad_bid >= MIN_PROFUNDIDAD_USDT
            and profundidad_ask >= MIN_PROFUNDIDAD_USDT
        )
        return {
            "valid": bool(valido),
            "spread_pct": float(spread_pct),
            "bid_depth_usdt": float(profundidad_bid),
            "ask_depth_usdt": float(profundidad_ask),
        }
    except (TypeError, ValueError, IndexError, KeyError):
        return None



def confirmar_volumen(df, lado, minimo=1.20):
    """Confirma que la última vela cerrada tiene RVOL suficiente."""
    if df is None or len(df) < 1 or lado not in ("LONG", "SHORT"):
        return False
    try:
        valor = float(df.iloc[-1].get("vol_ratio", 0.0))
        return bool(math.isfinite(valor) and valor >= float(minimo))
    except (TypeError, ValueError):
        return False

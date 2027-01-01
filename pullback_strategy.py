"""Clasificador de inicio de impulso y retrocesos saludables en 15m.

Las medias son SMA(5/10/20), equivalentes a la configuración visual habitual
MA5/MA10/MA20 del gráfico. No genera órdenes: clasifica escenarios para revisión.
"""
import numpy as np
import pandas as pd


def analyze_15m_pullback(frame, price=None):
    if frame is None or len(frame) < 35:
        return {"stage": "DATOS_INSUFICIENTES", "confirmed": False,
                "reason": "No hay al menos 35 velas cerradas de 15m."}
    d = frame.copy().reset_index(drop=True)
    close = pd.to_numeric(d["close"], errors="coerce")
    high = pd.to_numeric(d["high"], errors="coerce")
    low = pd.to_numeric(d["low"], errors="coerce")
    for n in (5, 10, 20):
        d[f"ma{n}"] = close.rolling(n).mean()
    d = d.dropna(subset=["ma5", "ma10", "ma20"]).reset_index(drop=True)
    if len(d) < 25:
        return {"stage": "DATOS_INSUFICIENTES", "confirmed": False,
                "reason": "Historial insuficiente para calcular medias."}

    last = d.iloc[-1]
    p = float(price if price is not None else last["close"])
    ma5, ma10, ma20 = (float(last[f"ma{x}"]) for x in (5, 10, 20))
    prev_ma20 = float(d["ma20"].iloc[-6])
    slope = (ma20 / prev_ma20 - 1.0) * 100.0 if prev_ma20 else 0.0
    dist = (p / ma20 - 1.0) * 100.0 if ma20 else 0.0
    aligned = ma5 > ma10 > ma20
    rising = slope > 0.03
    above = p >= ma20
    recent = d.tail(12)
    peak = float(recent["high"].max())
    trough = float(recent["low"].min())
    impulse = (peak / float(d["close"].iloc[-13]) - 1.0) * 100.0
    pullback_from_peak = (p / peak - 1.0) * 100.0 if peak else 0.0
    touched_ma20 = float(recent["low"].tail(5).min()) <= ma20 * 1.012
    dipped_below = float(recent["low"].tail(4).min()) < ma20
    recovered = above and float(last["close"]) > ma20 and (
        float(last["close"]) > float(last["open"]) or float(last["close"]) > ma5
    )
    near_ma20 = abs(dist) <= 1.25
    broken_structure = p < ma20 * 0.985 and slope <= 0
    breakout_ref = float(d["high"].iloc[-25:-3].max())
    breakout = p > breakout_ref and rising and aligned
    volume_ok = True
    if "vol_ratio" in d.columns and pd.notna(last.get("vol_ratio")):
        volume_ok = float(last["vol_ratio"]) >= 1.05

    stage, confirmed, reason = "OBSERVAR", False, "No hay configuración temprana suficientemente clara."
    if broken_structure:
        stage, reason = "RIESGO_CAMBIO_TENDENCIA", "Precio bajo MA20 más de 1.5% y pendiente MA20 no alcista."
    elif impulse >= 3.0 and pullback_from_peak <= -0.6 and pullback_from_peak >= -5.0 and touched_ma20 and rising and aligned:
        stage = "PRIMER_RETROCESO"
        confirmed = recovered and (near_ma20 or dipped_below)
        reason = "Primer impulso seguido de retroceso hacia MA20; " + ("recuperación confirmada." if confirmed else "esperar recuperación y cierre confirmado sobre MA20.")
    elif breakout and (p / ma20 - 1.0) * 100.0 <= 3.0 and (volume_ok or p > breakout_ref * 1.003):
        stage, confirmed = "DESPERTANDO", True
        reason = "Ruptura reciente de rango con MA20 ascendente y medias alineadas; inicio potencial, no perseguir si se extiende."
    elif aligned and rising and above and dist <= 3.0:
        stage = "CONTINUACION"
        confirmed = near_ma20 and recovered
        reason = "Estructura alcista y medias alineadas; buscar retroceso, no comprar extensión."
    elif not above and not rising:
        stage, reason = "RIESGO_CAMBIO_TENDENCIA", "Precio bajo MA20 y media sin pendiente positiva."

    return {
        "stage": stage, "confirmed": bool(confirmed), "reason": reason,
        "ma5": ma5, "ma10": ma10, "ma20": ma20,
        "ma20_slope_pct": slope, "distance_to_ma20_pct": dist,
        "impulse_pct": impulse, "pullback_from_peak_pct": pullback_from_peak,
        "aligned": bool(aligned), "ma20_rising": bool(rising),
        "touched_ma20": bool(touched_ma20), "recovered_ma20": bool(recovered),
        "last_closed_15m": int(last["time"]) if "time" in last else None,
    }

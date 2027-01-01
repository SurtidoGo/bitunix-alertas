"""Position sizing for the Diario LONG radar.

This is an estimate for manual review, not an order. It sizes the position from
a structural stop and a fixed USDT loss budget. Fees, slippage and funding are
not included and must be allowed for separately before execution.
"""


def build_risk_plan(entry_price, support_4h, base_low_4h, atr_4h,
                    technical_score=0, hype_confirmed=False,
                    pullback_confirmed=False, h1_trend_ok=False,
                    h4_structure_ok=False, entry_reviewable=False, max_risk_usdt=10.0):
    try:
        entry = float(entry_price)
        atr = float(atr_4h)
        levels = [float(x) for x in (support_4h, base_low_4h)
                  if x is not None and float(x) > 0 and float(x) < entry]
    except (TypeError, ValueError):
        levels, entry, atr = [], 0.0, 0.0

    unavailable = {
        "risk_plan_status": "SIN_STOP_ESTRUCTURAL",
        "risk_budget_usdt": float(max_risk_usdt),
        "risk_leverage": None, "structural_stop": None,
        "stop_distance_pct": None, "position_notional_usdt": None,
        "position_margin_usdt": None, "position_quantity": None,
        "risk_note": "No hay soporte/base válido por debajo de la entrada; no calcular tamaño ni inventar un SL."
    }
    if entry <= 0 or atr <= 0 or not levels:
        return unavailable

    # El nivel elegido es el soporte válido más cercano bajo el precio.
    # El margen bajo el nivel evita colocar el SL justo encima del soporte.
    structural_level = max(levels)
    buffer = max(atr * 0.50, entry * 0.003)
    stop = structural_level - buffer
    if stop <= 0 or stop >= entry:
        return unavailable

    stop_fraction = (entry - stop) / entry
    if stop_fraction <= 0:
        return unavailable

    score = int(technical_score or 0)
    very_clear = bool(score >= 80 and hype_confirmed and pullback_confirmed
                      and h1_trend_ok and h4_structure_ok and entry_reviewable)
    leverage = 3 if very_clear else (2 if entry_reviewable and score >= 55 else 1)
    notional = float(max_risk_usdt) / stop_fraction
    quantity = notional / entry
    margin = notional / leverage

    return {
        "risk_plan_status": "CALCULADO_REFERENCIAL",
        "risk_budget_usdt": float(max_risk_usdt),
        "risk_leverage": leverage,
        "structural_support_used": structural_level,
        "structural_stop": stop,
        "stop_distance_pct": stop_fraction * 100.0,
        "position_notional_usdt": notional,
        "position_margin_usdt": margin,
        "position_quantity": quantity,
        "risk_note": (
            "Riesgo teórico hasta SL: 10 USDT antes de comisiones, slippage y funding. "
            "Tamaño calculado desde el stop estructural; revisar precio y costes antes de ejecutar."
        ),
    }

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time as dt_time

import pandas as pd


INTERVALO_15M_MS = 15 * 60 * 1000
INTERVALO_1H_MS = 60 * 60 * 1000


def _cerradas(df, duracion_ms, ahora_ms):
    if df is None or df.empty:
        return None
    salida = df[df["time"] + duracion_ms <= ahora_ms].copy()
    return salida.reset_index(drop=True)


def _zona_reciente(df, tipo):
    """
    Detecta la última zona de demanda/supply nacida de una vela contraria
    seguida por desplazamiento >= 1.2 ATR. La zona se conserva después
    de romperse para poder vigilar su retesteo.
    """
    if df is None or len(df) < 30:
        return None

    inicio = max(2, len(df) - 65)
    for i in range(len(df) - 2, inicio - 1, -1):
        origen = df.iloc[i]
        impulso = df.iloc[i + 1]
        atr = float(impulso["atr"])
        if atr <= 0:
            continue

        cuerpo = abs(float(impulso["close"]) - float(impulso["open"]))
        if cuerpo < atr * 1.2:
            continue

        if tipo == "SUPPLY":
            valido = (
                float(origen["close"]) > float(origen["open"])
                and float(impulso["close"]) < float(impulso["open"])
            )
        else:
            valido = (
                float(origen["close"]) < float(origen["open"])
                and float(impulso["close"]) > float(impulso["open"])
            )

        if not valido:
            continue

        low = float(origen["low"])
        high = float(origen["high"])
        if high <= low:
            continue

        return {
            "type": tipo,
            "low": low,
            "high": high,
            "created": int(origen["time"]),
            "zone_id": f"{tipo}:{int(origen['time'])}:{low:.12g}:{high:.12g}",
            "displacement": cuerpo / atr
        }

    return None


def _dominancia_sesion(df, zona_horaria):
    if df is None or df.empty:
        return {"label": "SIN DATOS", "buy": 50.0, "sell": 50.0}

    ahora = datetime.now(zona_horaria)
    inicio = datetime.combine(ahora.date(), dt_time.min, tzinfo=zona_horaria)
    inicio_ms = int(inicio.timestamp() * 1000)
    sesion = df[df["time"] >= inicio_ms]

    if sesion.empty:
        return {"label": "SIN DATOS", "buy": 50.0, "sell": 50.0}

    compras = 0.0
    ventas = 0.0
    for _, v in sesion.iterrows():
        rango = max(float(v["high"]) - float(v["low"]), 1e-12)
        fuerza = max(-1.0, min(1.0, (float(v["close"]) - float(v["open"])) / rango))
        volumen = max(float(v["quoteVol"]), 0.0)
        compras += volumen * max(fuerza, 0.0)
        ventas += volumen * max(-fuerza, 0.0)

    total = compras + ventas
    if total <= 0:
        buy = sell = 50.0
    else:
        buy = compras / total * 100
        sell = ventas / total * 100

    if buy >= 55:
        label = "COMPRADORA"
    elif sell >= 55:
        label = "VENDEDORA"
    else:
        label = "EQUILIBRADA"

    return {"label": label, "buy": buy, "sell": sell}


def _analizar_uno(item, obtener_velas, zona_horaria, ahora_ms):
    symbol = item["symbol"]
    try:
        h1 = obtener_velas(symbol, "1h", 120)
        m15 = obtener_velas(symbol, "15m", 120)
        h1 = _cerradas(h1, INTERVALO_1H_MS, ahora_ms)
        m15 = _cerradas(m15, INTERVALO_15M_MS, ahora_ms)
        if h1 is None or m15 is None or len(h1) < 30 or len(m15) < 25:
            return []

        dominancia = _dominancia_sesion(m15, zona_horaria)
        actual = m15.iloc[-1]
        anterior = m15.iloc[-2]
        previa_anterior = m15.iloc[-3]
        atr = max(float(actual["atr"]), 1e-12)
        candle_id = str(int(actual["time"]))
        volume_ratio = float(actual.get("vol_ratio", 1.0))

        zonas = [
            _zona_reciente(h1, "SUPPLY"),
            _zona_reciente(h1, "DEMAND")
        ]
        salida = []

        for zona in [z for z in zonas if z]:
            state_key = f"{symbol}|{zona['zone_id']}"
            long_side = zona["type"] == "SUPPLY"
            side = "LONG" if long_side else "SHORT"
            boundary = zona["high"] if long_side else zona["low"]

            def rompe(v, cierre_previo):
                close = float(v["close"])
                open_ = float(v["open"])
                body = abs(close - open_)
                if long_side:
                    return (
                        cierre_previo <= zona["high"]
                        and close > zona["high"]
                        and close > open_
                        and body >= atr * 0.25
                    )
                return (
                    cierre_previo >= zona["low"]
                    and close < zona["low"]
                    and close < open_
                    and body >= atr * 0.25
                )

            registro = None
            # Buscar el registro de zona anterior lo hace el llamador mediante estado.
            # Se adjunta luego en escanear_eventos.
            salida.append({
                "_candidate": True,
                "symbol": symbol,
                "side": side,
                "zone": zona,
                "state_key": state_key,
                "candle_id": candle_id,
                "price": float(actual["close"]),
                "volume_ratio": volume_ratio,
                "dominance": dominancia,
                "low": float(actual["low"]),
                "high": float(actual["high"]),
                "open": float(actual["open"]),
                "close": float(actual["close"]),
                "atr": atr,
                "breaks_now": rompe(actual, float(anterior["close"])),
                "previous_breaks": rompe(anterior, float(previa_anterior["close"])),
                "previous_candle_id": str(int(anterior["time"])),
                "boundary": boundary
            })
        return salida
    except Exception as exc:
        logging.warning("%s: monitor OB/Supply: %s", symbol, exc)
        return []


def escanear_eventos(mercado, obtener_velas, estado, zona_horaria, max_workers=4):
    ahora_ms = int(pd.Timestamp.utcnow().timestamp() * 1000)
    candidatos = []

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [
            pool.submit(_analizar_uno, item, obtener_velas, zona_horaria, ahora_ms)
            for item in mercado
        ]
        for future in as_completed(futures):
            candidatos.extend(future.result() or [])

    monitor = estado.setdefault("zone_monitor", {})
    eventos = []

    for c in candidatos:
        key = c["state_key"]
        reg = monitor.get(key, {})
        zone = c["zone"]
        long_side = c["side"] == "LONG"

        # PREALERTA: ruptura recién confirmada al cierre de 15m.
        if not reg.get("prealert_sent"):
            if c["breaks_now"]:
                patch = {
                    "prealert_sent": True,
                    "phase": "BROKEN",
                    "break_candle": c["candle_id"],
                    "last_seen": c["candle_id"]
                }
                eventos.append(_evento(c, "PREALERTA", patch))
                continue
            # Si el cierre de ruptura ocurrió en la vela anterior, se conserva
            # la oportunidad solo durante un ciclo para no emitir alertas tardías.
            if c["previous_breaks"]:
                patch = {
                    "prealert_sent": True,
                    "phase": "BROKEN",
                    "break_candle": c["previous_candle_id"],
                    "last_seen": c["candle_id"]
                }
                eventos.append(_evento(c, "PREALERTA", patch))
                continue

        if not reg.get("prealert_sent"):
            continue

        # No contar como retesteo la misma vela que rompió la zona.
        if reg.get("break_candle") == c["candle_id"]:
            continue

        touched = (
            c["low"] <= zone["high"] + c["atr"] * 0.12
            and c["high"] >= zone["low"] - c["atr"] * 0.12
        )

        if touched and not reg.get("retest_sent"):
            patch = {
                "retest_sent": True,
                "phase": "RETESTED",
                "last_seen": c["candle_id"]
            }
            eventos.append(_evento(c, "RETESTEO", patch))

        # Rebote/rechazo: retesteo con cierre de vuelta fuera de la zona
        # y vela con cuerpo a favor del lado de la ruptura.
        cuerpo = abs(c["close"] - c["open"])
        if long_side:
            rebote = touched and c["close"] > zone["high"] and c["close"] > c["open"]
        else:
            rebote = touched and c["close"] < zone["low"] and c["close"] < c["open"]

        if rebote and cuerpo >= c["atr"] * 0.25 and not reg.get("bounce_sent"):
            patch = {
                "bounce_sent": True,
                "phase": "BOUNCED",
                "last_seen": c["candle_id"]
            }
            eventos.append(_evento(c, "REBOTE CONFIRMADO", patch))

    # Evitar estados obsoletos indefinidamente.
    limite = ahora_ms - 4 * 24 * 60 * 60 * 1000
    for key in list(monitor.keys()):
        try:
            created = int(key.split("|")[1].split(":")[1])
            if created < limite:
                del monitor[key]
        except Exception:
            pass

    return eventos


def _evento(c, etapa, patch):
    return {
        "symbol": c["symbol"],
        "side": c["side"],
        "stage": etapa,
        "zone_type": c["zone"]["type"],
        "zone_low": c["zone"]["low"],
        "zone_high": c["zone"]["high"],
        "price": c["price"],
        "volume_ratio": c["volume_ratio"],
        "dominance": c["dominance"],
        "state_key": c["state_key"],
        "state_patch": patch,
        "candle_id": c["candle_id"]
    }


def crear_mensaje_evento(e):
    color = "🟢" if e["side"] == "LONG" else "🔴"
    if e["stage"] == "PREALERTA":
        accion = "RUPTURA CONFIRMADA"
    elif e["stage"] == "RETESTEO":
        accion = "EL PRECIO VOLVIÓ A LA ZONA"
    else:
        accion = "RECHAZO Y CONTINUACIÓN CONFIRMADOS"

    return (
        f"<b>🟣 V7 INTEGRADA · {e['stage']}</b>\n"
        f"{color} <b>{e['side']} · {e['symbol']}</b>\n"
        f"<b>{accion}</b>\n"
        f"Zona {e['zone_type']} 1H: "
        f"<code>{e['zone_low']:.8g} – {e['zone_high']:.8g}</code>\n"
        f"Precio cierre 15M: <code>{e['price']:.8g}</code>\n"
        f"Volumen 15M: {e['volume_ratio']:.2f}x\n"
        f"Dominancia sesión: {e['dominance']['label']} "
        f"(Compras {e['dominance']['buy']:.1f}% / "
        f"Ventas {e['dominance']['sell']:.1f}%)\n"
        f"🕒 Confirmación al cierre 15M · Hora de Cuba\n"
        f"<i>Alerta informativa; verifica el precio antes de entrar.</i>"
    )

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time as dt_time

import pandas as pd


INTERVALO_15M_MS = 15 * 60 * 1000
INTERVALO_1H_MS = 60 * 60 * 1000
MIN_RVOL_CONFIRMACION = 1.20
MAX_VELAS_RETEST = 4
MAX_VELAS_ESPERA_RETEST = 8


def _cerradas(df, duracion_ms, ahora_ms):
    if df is None or df.empty:
        return None
    salida = df[df["time"] + duracion_ms <= ahora_ms].copy()
    return salida.reset_index(drop=True)


def _zona_reciente(df, tipo):
    """Última zona Supply/Demand nacida de vela contraria + desplazamiento."""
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

        # Una zona ya tocada después del impulso deja de considerarse fresca.
        posteriores = df.iloc[i + 2:]
        if len(posteriores):
            zona_mitigada = (
                (posteriores["high"] >= low)
                & (posteriores["low"] <= high)
            ).any()
            if zona_mitigada:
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


def _detectar_doble_techo_suelo(df):
    """
    Detecta patrones de 15m confirmados por ruptura fresca de neckline.
    Usa pivotes confirmados (2 velas a cada lado); no alerta solo por la forma.
    """
    if df is None or len(df) < 35:
        return None

    n = len(df)
    actual = df.iloc[-1]
    anterior = df.iloc[-2]
    atr = max(float(actual["atr"]), 1e-12)
    cierre = float(actual["close"])
    apertura = float(actual["open"])
    cuerpo = abs(cierre - apertura)
    if cuerpo < atr * 0.20:
        return None
    if float(actual.get("vol_ratio", 0.0)) < MIN_RVOL_CONFIRMACION:
        return None

    pivotes_high = []
    pivotes_low = []
    # Los dos últimos datos no pueden ser pivote confirmado: necesitan 2 velas a la derecha.
    for i in range(2, n - 2):
        ventana = df.iloc[i - 2:i + 3]
        hi = float(df.iloc[i]["high"])
        lo = float(df.iloc[i]["low"])
        if hi >= float(ventana["high"].max()) and (window_left := df.iloc[i - 2:i]["high"].max()) < hi:
            if hi > float(df.iloc[i + 1:i + 3]["high"].max()):
                pivotes_high.append(i)
        if lo <= float(ventana["low"].min()) and (window_left_low := df.iloc[i - 2:i]["low"].min()) > lo:
            if lo < float(df.iloc[i + 1:i + 3]["low"].min()):
                pivotes_low.append(i)

    tolerancia = max(atr * 0.35, abs(cierre) * 0.0025)

    # Doble techo: dos máximos similares, valle intermedio y ruptura bajista del cuello.
    candidatos = []
    recientes_high = [i for i in pivotes_high if n - 45 <= i <= n - 3]
    for pos, segundo in enumerate(recientes_high):
        for primero in reversed(recientes_high[:pos]):
            separacion = segundo - primero
            if separacion < 4 or separacion > 40:
                continue
            p1 = float(df.iloc[primero]["high"])
            p2 = float(df.iloc[segundo]["high"])
            if abs(p1 - p2) > tolerancia:
                continue
            cuello = float(df.iloc[primero + 1:segundo]["low"].min())
            if min(p1, p2) - cuello < atr * 0.60:
                continue
            cruce = float(anterior["close"]) >= cuello and cierre < cuello
            vela_bajista = cierre < apertura
            if cruce and vela_bajista:
                candidatos.append({
                    "pattern": "DOBLE TECHO",
                    "side": "SHORT",
                    "neckline": cuello,
                    "pivot1": int(df.iloc[primero]["time"]),
                    "pivot2": int(df.iloc[segundo]["time"]),
                    "price": cierre,
                    "volume_ratio": float(actual.get("vol_ratio", 1.0)),
                    "candle_id": str(int(actual["time"]))
                })
        if candidatos:
            break

    if candidatos:
        return candidatos[-1]

    # Doble suelo: dos mínimos similares, techo intermedio y ruptura alcista del cuello.
    recientes_low = [i for i in pivotes_low if n - 45 <= i <= n - 3]
    for pos, segundo in enumerate(recientes_low):
        for primero in reversed(recientes_low[:pos]):
            separacion = segundo - primero
            if separacion < 4 or separacion > 40:
                continue
            p1 = float(df.iloc[primero]["low"])
            p2 = float(df.iloc[segundo]["low"])
            if abs(p1 - p2) > tolerancia:
                continue
            cuello = float(df.iloc[primero + 1:segundo]["high"].max())
            if cuello - max(p1, p2) < atr * 0.60:
                continue
            cruce = float(anterior["close"]) <= cuello and cierre > cuello
            vela_alcista = cierre > apertura
            if cruce and vela_alcista:
                return {
                    "pattern": "DOBLE SUELO",
                    "side": "LONG",
                    "neckline": cuello,
                    "pivot1": int(df.iloc[primero]["time"]),
                    "pivot2": int(df.iloc[segundo]["time"]),
                    "price": cierre,
                    "volume_ratio": float(actual.get("vol_ratio", 1.0)),
                    "candle_id": str(int(actual["time"]))
                }
    return None


def _analizar_uno(item, obtener_velas, zona_horaria, ahora_ms):
    symbol = item["symbol"]
    try:
        h1 = obtener_velas(symbol, "1h", 120)
        m15 = obtener_velas(symbol, "15m", 120)
        h1 = _cerradas(h1, INTERVALO_1H_MS, ahora_ms)
        m15 = _cerradas(m15, INTERVALO_15M_MS, ahora_ms)
        if h1 is None or m15 is None or len(h1) < 30 or len(m15) < 35:
            return []

        dominancia = _dominancia_sesion(m15, zona_horaria)
        actual = m15.iloc[-1]
        anterior = m15.iloc[-2]
        previa_anterior = m15.iloc[-3]
        atr = max(float(actual["atr"]), 1e-12)
        candle_id = str(int(actual["time"]))
        volume_ratio = float(actual.get("vol_ratio", 1.0))

        salida = []
        patron = _detectar_doble_techo_suelo(m15)
        if patron:
            patron.update({
                "symbol": symbol,
                "dominance": dominancia,
                "state_key": f"double_pattern|{symbol}|{patron['pattern']}|{patron['pivot1']}|{patron['pivot2']}"
            })
            salida.append({"_pattern": True, **patron})

        zonas = [_zona_reciente(h1, "SUPPLY"), _zona_reciente(h1, "DEMAND")]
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
                        and float(v.get("vol_ratio", 0.0)) >= MIN_RVOL_CONFIRMACION
                    )
                return (
                    cierre_previo >= zona["low"]
                    and close < zona["low"]
                    and close < open_
                    and body >= atr * 0.25
                    and float(v.get("vol_ratio", 0.0)) >= MIN_RVOL_CONFIRMACION
                )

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
        if c.get("_pattern"):
            key = c["state_key"]
            if not monitor.get(key, {}).get("alert_sent"):
                eventos.append(_evento_patron(c))
            continue

        key = c["state_key"]
        reg = monitor.get(key, {})
        zone = c["zone"]
        long_side = c["side"] == "LONG"

        # La ruptura solo arma el seguimiento; no genera una notificación.
        if not reg.get("break_candle") or reg.get("phase") in ("INVALIDATED", "EXPIRED"):
            if c["breaks_now"]:
                monitor[key] = {
                    "phase": "BROKEN",
                    "break_candle": c["candle_id"]
                }
                reg = monitor[key]
            elif c["previous_breaks"]:
                monitor[key] = {
                    "phase": "BROKEN",
                    "break_candle": c["previous_candle_id"]
                }
                reg = monitor[key]
            else:
                continue

        if int(c["candle_id"]) <= int(reg.get("break_candle", "0")):
            continue

        # Evitar retesteos tardíos: una ruptura pierde vigencia tras 8 velas 15M.
        velas_desde_rotura = (
            int(c["candle_id"]) - int(reg.get("break_candle", "0"))
        ) // INTERVALO_15M_MS
        if velas_desde_rotura > MAX_VELAS_ESPERA_RETEST:
            reg["phase"] = "EXPIRED"
            continue

        # Invalidación: el precio atraviesa toda la zona antes de confirmar.
        if (long_side and c["close"] < zone["low"]) or (
            not long_side and c["close"] > zone["high"]
        ):
            reg["phase"] = "INVALIDATED"
            continue
        if reg.get("phase") in ("INVALIDATED", "EXPIRED") or reg.get("alert_sent"):
            continue

        touched = (
            c["low"] <= zone["high"] + c["atr"] * 0.12
            and c["high"] >= zone["low"] - c["atr"] * 0.12
        )
        favorable_close = (
            c["close"] > zone["high"] and c["close"] > c["open"]
            if long_side
            else c["close"] < zone["low"] and c["close"] < c["open"]
        )
        cuerpo = abs(c["close"] - c["open"])
        confirmacion = (
            favorable_close
            and cuerpo >= c["atr"] * 0.25
            and c["volume_ratio"] >= MIN_RVOL_CONFIRMACION
        )

        if not reg.get("retest_sent"):
            if not touched:
                continue
            if confirmacion:
                patch = {
                    "phase": "CONFIRMED",
                    "retest_sent": True,
                    "retest_candle": c["candle_id"],
                    "alert_sent": True
                }
                eventos.append(_evento(c, "ALERTA", patch))
            else:
                patch = {
                    "phase": "RETESTED",
                    "retest_sent": True,
                    "retest_candle": c["candle_id"]
                }
                eventos.append(_evento(c, "PREALERTA", patch))
            continue

        # Si el primer retesteo no confirmó, esperar una vela cerrada posterior.
        if int(c["candle_id"]) <= int(reg.get("retest_candle", "0")):
            continue
        velas_desde_retest = (
            int(c["candle_id"]) - int(reg.get("retest_candle", "0"))
        ) // INTERVALO_15M_MS
        if velas_desde_retest > MAX_VELAS_RETEST:
            reg["phase"] = "EXPIRED"
            continue
        if confirmacion:
            patch = {
                "phase": "CONFIRMED",
                "alert_sent": True,
                "last_seen": c["candle_id"]
            }
            eventos.append(_evento(c, "ALERTA", patch))

    # Limpiar estados antiguos sin borrar patrones recientes.
    limite = ahora_ms - 4 * 24 * 60 * 60 * 1000
    for key in list(monitor.keys()):
        try:
            if key.startswith("double_pattern|"):
                continue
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
        "pattern": None,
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


def _evento_patron(c):
    return {
        "symbol": c["symbol"],
        "side": c["side"],
        "stage": "ALERTA",
        "pattern": c["pattern"],
        "zone_type": "LINEA DE CUELLO",
        "zone_low": c["neckline"],
        "zone_high": c["neckline"],
        "price": c["price"],
        "volume_ratio": c["volume_ratio"],
        "dominance": c["dominance"],
        "state_key": c["state_key"],
        "state_patch": {"alert_sent": True, "confirmed_candle": c["candle_id"]},
        "candle_id": c["candle_id"]
    }


def crear_mensaje_evento(e):
    color = "🟢" if e["side"] == "LONG" else "🔴"
    if e.get("pattern"):
        titulo = e["pattern"] + " CONFIRMADO"
        detalle = "Ruptura confirmada de línea de cuello"
    elif e["stage"] == "PREALERTA":
        titulo = "RETESTEO DETECTADO"
        detalle = "Ruptura previa + regreso a la zona"
    else:
        titulo = "CONTINUACIÓN CONFIRMADA"
        detalle = "Ruptura + retesteo + confirmación"

    return (
        f"<b>🟣 V7 · {e['stage']}</b>\n"
        f"{color} <b>{e['side']} · {e['symbol']}</b>\n"
        f"<b>{titulo}</b>\n"
        f"{detalle}\n"
        f"{e['zone_type']}: <code>{e['zone_low']:.8g} – {e['zone_high']:.8g}</code>\n"
        f"Cierre 15M: <code>{e['price']:.8g}</code> · Vol: {e['volume_ratio']:.2f}x\n"
        f"Dominancia sesión: {e['dominance']['label']} "
        f"(C {e['dominance']['buy']:.0f}% / V {e['dominance']['sell']:.0f}%)\n"
        f"Spread libro: {e.get('orderbook', {}).get('spread_pct', 0):.3f}% · "
        f"Profundidad bid/ask: {e.get('orderbook', {}).get('bid_depth_usdt', 0):.0f}/"
        f"{e.get('orderbook', {}).get('ask_depth_usdt', 0):.0f} USDT\n"
        f"🕒 Confirmado al cierre 15M · Hora de Cuba\n"
        f"<i>Alerta informativa; no ejecuta operaciones.</i>"
    )


#!/usr/bin/env python3
# ============================================================
# BITUNIX - ESCANER DE PRESION HISTORICA V3
# 15 VELAS CERRADAS DE 1 MINUTO
#
# Presion estimada + MACD + direccion del precio
# INDEPENDIENTE DE V7
# SOLO LECTURA - NO EJECUTA OPERACIONES
# ============================================================

import time
import requests
from datetime import datetime, timezone

BASE_URL = "https://fapi.bitunix.com"

SYMBOLS = ["BASUSDT", "LABUSDT"]

INTERVAL = "1m"
CANDLE_COUNT = 15
TIMEOUT = 8


def obtener_velas(symbol):

    url = f"{BASE_URL}/api/v1/futures/market/kline"

    params = {
        "symbol": symbol,
        "interval": INTERVAL,
        "limit": CANDLE_COUNT + 2,
        "type": "LAST_PRICE"
    }

    response = requests.get(
        url,
        params=params,
        timeout=TIMEOUT
    )

    response.raise_for_status()
    payload = response.json()

    if str(payload.get("code")) != "0":
        raise RuntimeError(
            f"Bitunix: {payload.get('msg')}"
        )

    data = payload.get("data")

    if not isinstance(data, list):
        raise RuntimeError("Respuesta de velas no valida")

    velas = []

    for item in data:

        try:
            vela = {
                "time": int(item["time"]),
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "quoteVol": float(item["quoteVol"])
            }

            if (
                vela["high"] >= vela["low"]
                and vela["quoteVol"] >= 0
            ):
                velas.append(vela)

        except (KeyError, TypeError, ValueError):
            continue

    velas.sort(key=lambda x: x["time"])

    # Excluir la vela actual abierta.
    minuto_actual = int(time.time() // 60 * 60 * 1000)

    velas = [
        v for v in velas
        if v["time"] + 60000 <= minuto_actual
    ]

    if len(velas) < CANDLE_COUNT:
        raise RuntimeError(
            f"Solo hay {len(velas)} velas cerradas"
        )

    return velas[-CANDLE_COUNT:]


# ------------------------------------------------------------
# UTILIDADES
# ------------------------------------------------------------

def limitar(valor, minimo=-1, maximo=1):

    return max(minimo, min(maximo, valor))


def ema(valores, periodo):

    if not valores:
        return []

    alpha = 2 / (periodo + 1)

    resultado = [valores[0]]

    for valor in valores[1:]:

        nuevo = (
            alpha * valor
            + (1 - alpha) * resultado[-1]
        )

        resultado.append(nuevo)

    return resultado


# ------------------------------------------------------------
# PRESION ESTIMADA DE CADA VELA
# ------------------------------------------------------------

def calcular_presion_vela(vela):

    rango = vela["high"] - vela["low"]

    if rango <= 0:
        return 0.0

    cuerpo = (
        (vela["close"] - vela["open"]) / rango
    )

    posicion_cierre = (
        (vela["close"] - vela["low"]) / rango
    ) * 2 - 1

    fuerza = (
        0.65 * cuerpo
        + 0.35 * posicion_cierre
    )

    return limitar(fuerza)


# ------------------------------------------------------------
# DIRECCION DEL PRECIO Y VELAS
# ------------------------------------------------------------

def analizar_precio(velas):

    precio_inicial = velas[0]["open"]
    precio_final = velas[-1]["close"]

    if precio_inicial <= 0:
        raise RuntimeError("Precio inicial no valido")

    variacion = (
        (precio_final - precio_inicial)
        / precio_inicial
    ) * 100

    alcistas = sum(
        1 for v in velas
        if v["close"] > v["open"]
    )

    bajistas = sum(
        1 for v in velas
        if v["close"] < v["open"]
    )

    neutras = len(velas) - alcistas - bajistas

    if variacion > 0.03:

        direccion = "PRECIO ALCISTA"

    elif variacion < -0.03:

        direccion = "PRECIO BAJISTA"

    else:

        direccion = "PRECIO LATERAL"

    if alcistas >= 9:

        mayoria_velas = "MAYORIA ALCISTA"

    elif bajistas >= 9:

        mayoria_velas = "MAYORIA BAJISTA"

    else:

        mayoria_velas = "VELAS MIXTAS"

    return {
        "initial_price": precio_inicial,
        "final_price": precio_final,
        "variation": variacion,
        "bullish": alcistas,
        "bearish": bajistas,
        "neutral": neutras,
        "direction": direccion,
        "candle_majority": mayoria_velas
    }


# ------------------------------------------------------------
# ANALISIS COMPLETO DE PRESION
# ------------------------------------------------------------

def analizar_presion(velas):

    compras = 0.0
    ventas = 0.0

    serie = []

    for vela in velas:

        fuerza = calcular_presion_vela(vela)
        volumen = vela["quoteVol"]

        compras += volumen * max(fuerza, 0)
        ventas += volumen * max(-fuerza, 0)

        serie.append(fuerza)

    total = compras + ventas

    if total > 0:

        porcentaje_compra = compras / total * 100
        porcentaje_venta = ventas / total * 100

    else:

        porcentaje_compra = 50.0
        porcentaje_venta = 50.0

    # MACD de presion.
    media_rapida = ema(serie, 5)
    media_lenta = ema(serie, 13)

    macd = [
        rapida - lenta
        for rapida, lenta
        in zip(media_rapida, media_lenta)
    ]

    linea_senal = ema(macd, 4)

    histograma = macd[-1] - linea_senal[-1]

    promedio_presion = sum(
        abs(x) for x in serie
    ) / len(serie)

    umbral = max(
        0.02,
        promedio_presion * 0.10
    )

    # Direccion MACD.
    if macd[-1] > umbral:

        direccion_macd = "COMPRADORA"

    elif macd[-1] < -umbral:

        direccion_macd = "VENDEDORA"

    else:

        direccion_macd = "NEUTRAL"

    # Aceleracion del impulso.
    if histograma > umbral:

        aceleracion = "HACIA COMPRADORES"

    elif histograma < -umbral:

        aceleracion = "HACIA VENDEDORES"

    else:

        aceleracion = "SIN ACELERACION CLARA"

    # Dominio estimado.
    if porcentaje_venta >= 65:

        dominio = "PRESION VENDEDORA FUERTE"

    elif porcentaje_venta >= 55:

        dominio = "PRESION VENDEDORA MODERADA"

    elif porcentaje_compra >= 65:

        dominio = "PRESION COMPRADORA FUERTE"

    elif porcentaje_compra >= 55:

        dominio = "PRESION COMPRADORA MODERADA"

    else:

        dominio = "PRESION EQUILIBRADA"

    # Direccion del precio.
    precio = analizar_precio(velas)

    # Confirmacion conjunta de tres elementos:
    # 1. Dominio de presion.
    # 2. Direccion MACD.
    # 3. Direccion del precio y mayoria de velas.

    confirmaciones_long = 0
    confirmaciones_short = 0

    if porcentaje_compra >= 55:
        confirmaciones_long += 1

    if direccion_macd == "COMPRADORA":
        confirmaciones_long += 1

    if (
        precio["direction"] == "PRECIO ALCISTA"
        and precio["candle_majority"] == "MAYORIA ALCISTA"
    ):
        confirmaciones_long += 1

    if porcentaje_venta >= 55:
        confirmaciones_short += 1

    if direccion_macd == "VENDEDORA":
        confirmaciones_short += 1

    if (
        precio["direction"] == "PRECIO BAJISTA"
        and precio["candle_majority"] == "MAYORIA BAJISTA"
    ):
        confirmaciones_short += 1

    if confirmaciones_long == 3:

        lectura = "LONG - 3 DE 3 CONFIRMACIONES"

    elif confirmaciones_short == 3:

        lectura = "SHORT - 3 DE 3 CONFIRMACIONES"

    else:

        lectura = "MIXTO - SIN CONFIRMACION COMPLETA"

    return {
        "buy_pct": porcentaje_compra,
        "sell_pct": porcentaje_venta,
        "macd": macd[-1],
        "signal": linea_senal[-1],
        "histogram": histograma,
        "threshold": umbral,
        "dominance": dominio,
        "macd_direction": direccion_macd,
        "acceleration": aceleracion,
        "reading": lectura,
        "long_confirmations": confirmaciones_long,
        "short_confirmations": confirmaciones_short,
        "price": precio,
        "last_time": velas[-1]["time"],
        "candle_count": len(velas)
    }


# ------------------------------------------------------------
# EJECUCION
# ------------------------------------------------------------

def main():

    print("=" * 60)
    print("BITUNIX - ESCANER DE PRESION HISTORICA V3")
    print("15 VELAS CERRADAS DE 1 MINUTO")
    print("Solo lectura - No ejecuta operaciones")
    print("=" * 60)

    for symbol in SYMBOLS:

        inicio = time.monotonic()

        try:

            velas = obtener_velas(symbol)
            r = analizar_presion(velas)
            p = r["price"]

            hora = datetime.fromtimestamp(
                r["last_time"] / 1000,
                tz=timezone.utc
            ).strftime("%Y-%m-%d %H:%M:%S UTC")

            print("\n" + "=" * 60)
            print(f"MONEDA: {symbol}")
            print(f"VELAS ANALIZADAS: {r['candle_count']}")
            print(f"ULTIMA VELA: {hora}")

            print("-" * 60)
            print(
                f"PRESION COMPRADORA: {r['buy_pct']:.2f}%"
            )
            print(
                f"PRESION VENDEDORA: {r['sell_pct']:.2f}%"
            )
            print(f"DOMINIO: {r['dominance']}")

            print("-" * 60)
            print(f"MACD PRESION: {r['macd']:+.4f}")
            print(f"LINEA SENAL: {r['signal']:+.4f}")
            print(f"HISTOGRAMA: {r['histogram']:+.4f}")
            print(f"UMBRAL: {r['threshold']:.4f}")
            print(f"DIRECCION MACD: {r['macd_direction']}")
            print(f"ACELERACION: {r['acceleration']}")

            print("-" * 60)
            print(
                f"PRECIO INICIAL: {p['initial_price']}"
            )
            print(
                f"PRECIO FINAL: {p['final_price']}"
            )
            print(
                f"VARIACION: {p['variation']:+.4f}%"
            )
            print(f"DIRECCION PRECIO: {p['direction']}")

            print(
                f"VELAS ALCISTAS: {p['bullish']}"
            )
            print(
                f"VELAS BAJISTAS: {p['bearish']}"
            )
            print(
                f"VELAS NEUTRAS: {p['neutral']}"
            )
            print(
                f"MAYORIA: {p['candle_majority']}"
            )

            print("-" * 60)
            print(
                f"CONFIRMACIONES LONG: "
                f"{r['long_confirmations']}/3"
            )
            print(
                f"CONFIRMACIONES SHORT: "
                f"{r['short_confirmations']}/3"
            )

            print(f"LECTURA FINAL: {r['reading']}")

            print("-" * 60)
            print(
                f"TIEMPO: "
                f"{time.monotonic() - inicio:.2f} segundos"
            )

            print(
                "NOTA: Presion estimada mediante OHLCV. "
                "No es delta real de agresores."
            )

            print(
                "Resultado experimental; no es una orden "
                "ni garantiza la direccion futura."
            )

            print("=" * 60)

        except Exception as error:

            print(f"\nERROR EN {symbol}: {error}")


if __name__ == "__main__":
    main()

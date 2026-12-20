
#!/usr/bin/env python3
# ============================================================
# BITUNIX - ESCANER DE PRESION HISTORICA V2
# 15 VELAS CERRADAS DE 1 MINUTO
# MACD DE PRESION CON UMBRALES NORMALIZADOS
#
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
        raise RuntimeError("Respuesta de velas no válida")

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

    # Excluir vela todavía abierta.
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


def limitar(valor, minimo=-1, maximo=1):
    return max(minimo, min(maximo, valor))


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
# MEDIA EXPONENCIAL
# ------------------------------------------------------------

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
# ANALISIS DE PRESION
# ------------------------------------------------------------

def analizar_presion(velas):

    compras = 0.0
    ventas = 0.0

    # Escala normalizada entre -1 y +1.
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

    # MACD de presión normalizado.
    media_rapida = ema(serie, 5)
    media_lenta = ema(serie, 13)

    macd = [
        rapida - lenta
        for rapida, lenta
        in zip(media_rapida, media_lenta)
    ]

    linea_senal = ema(macd, 4)

    histograma = macd[-1] - linea_senal[-1]

    # Umbrales proporcionales a la presión observada.
    promedio_presion = sum(
        abs(x) for x in serie
    ) / len(serie)

    umbral = max(
        0.02,
        promedio_presion * 0.10
    )

    # Dirección del MACD.
    if macd[-1] > umbral:

        direccion_macd = "DIRECCION COMPRADORA"

    elif macd[-1] < -umbral:

        direccion_macd = "DIRECCION VENDEDORA"

    else:

        direccion_macd = "DIRECCION NEUTRAL"

    # Aceleración del impulso.
    if histograma > umbral:

        aceleracion = "ACELERANDO HACIA COMPRADORES"

    elif histograma < -umbral:

        aceleracion = "ACELERANDO HACIA VENDEDORES"

    else:

        aceleracion = "SIN ACELERACION CLARA"

    # Dominio por volumen y comportamiento de las velas.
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

    # Lectura conjunta: dominio + dirección MACD.
    if (
        porcentaje_venta >= 55
        and macd[-1] < -umbral
    ):

        lectura = "SHORT - PRESION ALINEADA"

    elif (
        porcentaje_compra >= 55
        and macd[-1] > umbral
    ):

        lectura = "LONG - PRESION ALINEADA"

    else:

        lectura = "MIXTO - SIN CONFIRMACION"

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
        "last_time": velas[-1]["time"],
        "candle_count": len(velas)
    }


# ------------------------------------------------------------
# EJECUCION
# ------------------------------------------------------------

def main():

    print("=" * 58)
    print("BITUNIX - ESCANER DE PRESION HISTORICA V2")
    print("15 VELAS CERRADAS DE 1 MINUTO")
    print("Solo lectura - No ejecuta operaciones")
    print("=" * 58)

    for symbol in SYMBOLS:

        inicio = time.monotonic()

        try:

            velas = obtener_velas(symbol)
            resultado = analizar_presion(velas)

            hora = datetime.fromtimestamp(
                resultado["last_time"] / 1000,
                tz=timezone.utc
            ).strftime("%Y-%m-%d %H:%M:%S UTC")

            print("\n" + "=" * 58)
            print(f"MONEDA: {symbol}")
            print(f"VELAS ANALIZADAS: {resultado['candle_count']}")
            print(f"ULTIMA VELA: {hora}")
            print("-" * 58)

            print(
                f"PRESION COMPRADORA: "
                f"{resultado['buy_pct']:.2f}%"
            )

            print(
                f"PRESION VENDEDORA: "
                f"{resultado['sell_pct']:.2f}%"
            )

            print("-" * 58)
            print(f"DOMINIO: {resultado['dominance']}")

            print(
                f"MACD PRESION: "
                f"{resultado['macd']:+.4f}"
            )

            print(
                f"LINEA SENAL: "
                f"{resultado['signal']:+.4f}"
            )

            print(
                f"HISTOGRAMA: "
                f"{resultado['histogram']:+.4f}"
            )

            print(
                f"UMBRAL ADAPTATIVO: "
                f"{resultado['threshold']:.4f}"
            )

            print("-" * 58)
            print(
                f"DIRECCION MACD: "
                f"{resultado['macd_direction']}"
            )

            print(
                f"ACELERACION: "
                f"{resultado['acceleration']}"
            )

            print("-" * 58)
            print(f"LECTURA: {resultado['reading']}")

            print("-" * 58)
            print(
                f"TIEMPO DE CONSULTA: "
                f"{time.monotonic() - inicio:.2f} segundos"
            )

            print(
                "NOTA: Presion estimada con OHLCV. "
                "No equivale a delta real de agresores."
            )

            print(
                "La lectura LONG/SHORT es orientativa, "
                "no una orden ni garantia de direccion."
            )

            print("=" * 58)

        except Exception as error:

            print(f"\nERROR EN {symbol}: {error}")


if __name__ == "__main__":
    main()

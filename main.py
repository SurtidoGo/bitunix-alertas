import os
import json
import time
import logging
import html
from datetime import datetime
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import pandas as pd
import numpy as np

from oro_giro import analizar_giro_tendencia
from v72_experimental import analizar_modulos_v72, formatear_modulos_v72


# ============================================================
# BITUNIX SCANNER V7
# 1D + 4H + 1H + 15M
# OB / FVG / LIQUIDEZ / VOLUMEN / EMA20
# SOLO ALERTAS TELEGRAM - NO EJECUTA OPERACIONES
# ============================================================

BASE_URL = "https://fapi.bitunix.com"
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

ZONA_HORARIA = ZoneInfo("America/Havana")

PRECIO_MAXIMO = 1.0
VOLUMEN_24H_MINIMO = 300_000

ATR15_MINIMO = 0.20
ATR1H_MINIMO = 0.50

PUNTUACION_MINIMA = 65
PUNTUACION_ALTA = 80

MAX_HILOS = 6
TIMEOUT = 15
STATE_FILE = "scanner_state.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


# ============================================================
# MODULO DE PRESION ESTIMADA V2
# 30 VELAS CERRADAS DE 1 MINUTO
# COMPARA 15 ANTERIORES VS 15 RECIENTES
# INFORMATIVO - NO MODIFICA LA ESTRATEGIA V7
# ============================================================

PRESION_VELAS = 30
PRESION_TIMEOUT = 6


def ema_presion(valores, periodo):
    if not valores:
        return []

    alpha = 2 / (periodo + 1)
    resultado = [valores[0]]

    for valor in valores[1:]:
        resultado.append(
            alpha * valor + (1 - alpha) * resultado[-1]
        )

    return resultado


def calcular_balance_presion(velas):
    compras = 0.0
    ventas = 0.0
    serie = []

    for v in velas:
        rango = v["high"] - v["low"]

        if rango <= 0:
            fuerza = 0.0
        else:
            cuerpo = (v["close"] - v["open"]) / rango
            posicion = (
                ((v["close"] - v["low"]) / rango) * 2 - 1
            )

            fuerza = max(
                -1,
                min(1, 0.65 * cuerpo + 0.35 * posicion)
            )

        volumen = v["quoteVol"]

        compras += volumen * max(fuerza, 0)
        ventas += volumen * max(-fuerza, 0)

        serie.append(fuerza)

    total = compras + ventas

    if total > 0:
        compra_pct = compras / total * 100
        venta_pct = ventas / total * 100
    else:
        compra_pct = 50.0
        venta_pct = 50.0

    return compra_pct, venta_pct, serie


def analizar_presion_rapida(simbolo, lado):
    try:
        respuesta = requests.get(
            BASE_URL + "/api/v1/futures/market/kline",
            params={
                "symbol": simbolo,
                "interval": "1m",
                "limit": PRESION_VELAS + 2,
                "type": "LAST_PRICE"
            },
            timeout=PRESION_TIMEOUT
        )

        respuesta.raise_for_status()
        payload = respuesta.json()

        if str(payload.get("code")) != "0":
            return None

        datos = payload.get("data")

        if not isinstance(datos, list):
            return None

        velas = []

        for item in datos:
            try:
                v = {
                    "time": int(item["time"]),
                    "open": float(item["open"]),
                    "high": float(item["high"]),
                    "low": float(item["low"]),
                    "close": float(item["close"]),
                    "quoteVol": float(item["quoteVol"])
                }

                if (
                    v["high"] >= v["low"]
                    and v["quoteVol"] >= 0
                ):
                    velas.append(v)

            except (KeyError, TypeError, ValueError):
                continue

        velas.sort(key=lambda x: x["time"])

        minuto_actual = int(time.time() // 60 * 60 * 1000)

        # Excluir siempre la vela que todavía está abierta.
        velas = [
            v for v in velas
            if v["time"] + 60000 <= minuto_actual
        ]

        velas = velas[-PRESION_VELAS:]

        if len(velas) < PRESION_VELAS:
            return None

        # Dos bloques: 15 minutos anteriores y 15 recientes.
        bloque_anterior = velas[:15]
        bloque_reciente = velas[15:]

        compra_ant, venta_ant, serie_ant = (
            calcular_balance_presion(bloque_anterior)
        )

        compra_rec, venta_rec, serie_rec = (
            calcular_balance_presion(bloque_reciente)
        )

        serie_completa = serie_ant + serie_rec

        # MACD estimado sobre las 30 velas.
        rapida = ema_presion(serie_completa, 5)
        lenta = ema_presion(serie_completa, 13)

        macd = [
            a - b for a, b in zip(rapida, lenta)
        ]

        senal = ema_presion(macd, 4)

        valor_macd = macd[-1]
        valor_senal = senal[-1]
        histograma = valor_macd - valor_senal

        promedio = (
            sum(abs(x) for x in serie_completa)
            / len(serie_completa)
        )

        umbral = max(0.02, promedio * 0.10)

        if valor_macd > umbral:
            direccion = "COMPRADORA"
        elif valor_macd < -umbral:
            direccion = "VENDEDORA"
        else:
            direccion = "NEUTRAL"

        if histograma > umbral:
            aceleracion = "HACIA COMPRADORES"
        elif histograma < -umbral:
            aceleracion = "HACIA VENDEDORES"
        else:
            aceleracion = "SIN ACELERACION CLARA"

        # Evolución del balance comprador-vendedor.
        balance_anterior = compra_ant - venta_ant
        balance_reciente = compra_rec - venta_rec

        cambio_presion = balance_reciente - balance_anterior

        if cambio_presion >= 10:
            evolucion = "AUMENTA PRESION COMPRADORA"
        elif cambio_presion <= -10:
            evolucion = "AUMENTA PRESION VENDEDORA"
        else:
            evolucion = "PRESION SIN CAMBIO SIGNIFICATIVO"

        # Confirmación informativa según el lado de la señal.
        direccion_ok = (
            (lado == "LONG" and direccion == "COMPRADORA")
            or
            (lado == "SHORT" and direccion == "VENDEDORA")
        )

        aceleracion_ok = (
            (lado == "LONG" and aceleracion == "HACIA COMPRADORES")
            or
            (lado == "SHORT" and aceleracion == "HACIA VENDEDORES")
        )

        direccion_contraria = (
            (lado == "LONG" and direccion == "VENDEDORA")
            or
            (lado == "SHORT" and direccion == "COMPRADORA")
        )

        aceleracion_contraria = (
            (lado == "LONG" and aceleracion == "HACIA VENDEDORES")
            or
            (lado == "SHORT" and aceleracion == "HACIA COMPRADORES")
        )

        if direccion_ok and aceleracion_ok:
            confirmacion = "CONFIRMACION FUERTE"
        elif direccion_ok or aceleracion_ok:
            confirmacion = "CONFIRMACION MODERADA"
        elif direccion_contraria and aceleracion_contraria:
            confirmacion = "PRESION CONTRARIA"
        else:
            confirmacion = "MIXTA / SIN CONFIRMACION"

        if venta_rec >= 65:
            dominio = "VENDEDORA FUERTE"
        elif venta_rec >= 55:
            dominio = "VENDEDORA MODERADA"
        elif compra_rec >= 65:
            dominio = "COMPRADORA FUERTE"
        elif compra_rec >= 55:
            dominio = "COMPRADORA MODERADA"
        else:
            dominio = "EQUILIBRADA"

        return {
            "buy_previous": compra_ant,
            "sell_previous": venta_ant,
            "buy_recent": compra_rec,
            "sell_recent": venta_rec,
            "pressure_change": cambio_presion,
            "evolution": evolucion,
            "macd": valor_macd,
            "signal": valor_senal,
            "histogram": histograma,
            "direction": direccion,
            "acceleration": aceleracion,
            "dominance": dominio,
            "confirmation": confirmacion
        }

    except Exception as error:
        logging.warning(
            "No se pudo calcular presión para %s: %s",
            simbolo,
            error
        )
        return None


# ============================================================
# HTTP Y TELEGRAM
# ============================================================

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "BitunixScannerV7/1.0"})


def get_json(endpoint, params=None):
    url = BASE_URL + endpoint

    for intento in range(3):
        try:
            respuesta = SESSION.get(
                url,
                params=params,
                timeout=TIMEOUT
            )
            respuesta.raise_for_status()
            contenido = respuesta.json()

            if str(contenido.get("code")) != "0":
                raise ValueError(
                    f"Bitunix respondió: {contenido.get('msg')}"
                )

            return contenido.get("data")

        except Exception as error:
            if intento == 2:
                logging.warning(
                    "Error consultando %s: %s", endpoint, error
                )
                return None

            time.sleep(1 + intento)


def enviar_telegram(mensaje):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error("Faltan los secretos de Telegram.")
        return False

    url = (
        f"https://api.telegram.org/bot"
        f"{TELEGRAM_TOKEN}/sendMessage"
    )

    try:
        respuesta = SESSION.post(
            url,
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": mensaje,
                "parse_mode": "HTML",
                "disable_web_page_preview": True
            },
            timeout=TIMEOUT
        )

        respuesta.raise_for_status()

        if not respuesta.json().get("ok"):
            logging.error("Telegram no confirmó el mensaje.")
            return False

        return True

    except Exception as error:
        logging.error("Error enviando Telegram: %s", error)
        return False


# ============================================================
# ESTADO PARA EVITAR REPETIR UNA SEÑAL
# ============================================================

def cargar_estado():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as archivo:
            return json.load(archivo)
    except Exception:
        return {}


def guardar_estado(estado):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as archivo:
            json.dump(estado, archivo, indent=2)
    except Exception as error:
        logging.error("No se pudo guardar estado: %s", error)


# ============================================================
# MERCADO
# ============================================================

def obtener_mercado():
    contratos = get_json(
        "/api/v1/futures/market/trading_pairs"
    )

    tickers = get_json(
        "/api/v1/futures/market/tickers"
    )

    if not isinstance(contratos, list):
        return []

    if not isinstance(tickers, list):
        return []

    contratos_abiertos = {
        x.get("symbol")
        for x in contratos
        if x.get("symbolStatus") == "OPEN"
    }

    candidatos = []

    for ticker in tickers:
        simbolo = ticker.get("symbol")

        if simbolo not in contratos_abiertos:
            continue

        try:
            precio = float(ticker.get("lastPrice", 0))
            volumen = float(ticker.get("quoteVol", 0))
            maximo = float(ticker.get("high", 0))
            minimo = float(ticker.get("low", 0))

            if precio <= 0 or precio >= PRECIO_MAXIMO:
                continue

            if volumen < VOLUMEN_24H_MINIMO:
                continue

            rango = (
                ((maximo - minimo) / precio) * 100
                if precio > 0 else 0
            )

            candidatos.append({
                "symbol": simbolo,
                "price": precio,
                "volume24": volumen,
                "range24": rango
            })

        except (ValueError, TypeError):
            continue

    return candidatos


# ============================================================
# VELAS E INDICADORES
# ============================================================

def obtener_velas(simbolo, intervalo, limite=120):
    datos = get_json(
        "/api/v1/futures/market/kline",
        {
            "symbol": simbolo,
            "interval": intervalo,
            "limit": limite,
            "type": "LAST_PRICE"
        }
    )

    if not isinstance(datos, list) or len(datos) < 60:
        return None

    df = pd.DataFrame(datos)

    columnas = [
        "open", "high", "low", "close",
        "quoteVol", "baseVol", "time"
    ]

    if not all(c in df.columns for c in columnas):
        return None

    for columna in columnas:
        df[columna] = pd.to_numeric(
            df[columna], errors="coerce"
        )

    df = df.dropna(subset=columnas)
    df = df.sort_values("time").drop_duplicates("time")
    df = df.reset_index(drop=True)

    if len(df) < 60:
        return None

    return indicadores(df)


def indicadores(df):
    df = df.copy()

    df["ema20"] = df["close"].ewm(
        span=20, adjust=False
    ).mean()

    df["ema50"] = df["close"].ewm(
        span=50, adjust=False
    ).mean()

    df["ema200"] = df["close"].ewm(
        span=200, adjust=False
    ).mean()

    cambio = df["close"].diff()

    ganancias = cambio.clip(lower=0)
    perdidas = -cambio.clip(upper=0)

    media_g = ganancias.ewm(
        alpha=1/14, adjust=False
    ).mean()

    media_p = perdidas.ewm(
        alpha=1/14, adjust=False
    ).mean()

    rs = media_g / media_p.replace(0, np.nan)

    df["rsi"] = 100 - (100 / (1 + rs))
    df["rsi"] = df["rsi"].fillna(50)

    rango = df["high"] - df["low"]

    rango1 = abs(df["high"] - df["close"].shift())
    rango2 = abs(df["low"] - df["close"].shift())

    tr = pd.concat(
        [rango, rango1, rango2], axis=1
    ).max(axis=1)

    df["atr"] = tr.rolling(14).mean()

    df["vol_media"] = df["quoteVol"].rolling(20).mean()

    df["vol_ratio"] = (
        df["quoteVol"] /
        df["vol_media"].replace(0, np.nan)
    ).fillna(1)

    return df.dropna().reset_index(drop=True)


def direccion(df):
    vela = df.iloc[-1]

    if vela["ema20"] > vela["ema50"]:
        return "LONG"

    if vela["ema20"] < vela["ema50"]:
        return "SHORT"

    return "NEUTRAL"


# ============================================================
# ESTRUCTURA DEL MERCADO
# ============================================================

def estructura(df):
    actual = df.iloc[-1]
    anteriores = df.iloc[-21:-1]

    maximo_anterior = anteriores["high"].max()
    minimo_anterior = anteriores["low"].min()

    if actual["close"] > maximo_anterior:
        return "RUPTURA ALCISTA"

    if actual["close"] < minimo_anterior:
        return "RUPTURA BAJISTA"

    return "RANGO / SIN RUPTURA"


# ============================================================
# FVG
# ============================================================

def detectar_fvg(df, lado):
    atr = float(df.iloc[-1]["atr"])

    for i in range(len(df) - 2, max(2, len(df) - 30), -1):
        primera = df.iloc[i - 1]
        impulso = df.iloc[i]
        tercera = df.iloc[i + 1]

        cuerpo = abs(impulso["close"] - impulso["open"])

        if cuerpo < atr * 0.8:
            continue

        if lado == "LONG":
            if tercera["low"] <= primera["high"]:
                continue

            inferior = float(primera["high"])
            superior = float(tercera["low"])

            if superior - inferior < atr * 0.08:
                continue

            zona = df.iloc[i + 2:]

            if len(zona) and zona["low"].min() <= inferior:
                continue

            return (inferior, superior)

        else:
            if tercera["high"] >= primera["low"]:
                continue

            inferior = float(tercera["high"])
            superior = float(primera["low"])

            if superior - inferior < atr * 0.08:
                continue

            zona = df.iloc[i + 2:]

            if len(zona) and zona["high"].max() >= superior:
                continue

            return (inferior, superior)

    return None


# ============================================================
# ORDER BLOCK
# ============================================================

def detectar_ob(df, lado):
    atr = float(df.iloc[-1]["atr"])

    for i in range(len(df) - 2, max(2, len(df) - 25), -1):
        vela = df.iloc[i]
        siguiente = df.iloc[i + 1]

        cuerpo = abs(
            siguiente["close"] - siguiente["open"]
        )

        desplazamiento = cuerpo >= atr * 1.2

        if not desplazamiento:
            continue

        if lado == "LONG":
            contraria = vela["close"] < vela["open"]
            impulso = siguiente["close"] > siguiente["open"]

            if not (contraria and impulso):
                continue

            inferior = float(vela["low"])
            superior = float(vela["high"])

            posteriores = df.iloc[i + 2:]

            if len(posteriores) and (
                posteriores["close"].min() < inferior
            ):
                continue

            return (inferior, superior)

        else:
            contraria = vela["close"] > vela["open"]
            impulso = siguiente["close"] < siguiente["open"]

            if not (contraria and impulso):
                continue

            inferior = float(vela["low"])
            superior = float(vela["high"])

            posteriores = df.iloc[i + 2:]

            if len(posteriores) and (
                posteriores["close"].max() > superior
            ):
                continue

            return (inferior, superior)

    return None


# ============================================================
# LIQUIDEZ: SWEEP Y CONTINUACIÓN
# ============================================================

def detectar_liquidez(df, lado):
    actual = df.iloc[-1]
    anteriores = df.iloc[-21:-1]

    maximo = float(anteriores["high"].max())
    minimo = float(anteriores["low"].min())

    if (
        lado == "LONG"
        and actual["low"] < minimo
        and actual["close"] > minimo
    ):
        return "BARRIDO BAJISTA"

    if (
        lado == "SHORT"
        and actual["high"] > maximo
        and actual["close"] < maximo
    ):
        return "BARRIDO ALCISTA"

    if (
        lado == "LONG"
        and actual["close"] > maximo
        and actual["close"] > actual["open"]
    ):
        return "RUPTURA ALCISTA"

    if (
        lado == "SHORT"
        and actual["close"] < minimo
        and actual["close"] < actual["open"]
    ):
        return "RUPTURA BAJISTA"

    return "SIN CONFIRMAR"


# ============================================================
# DESPLAZAMIENTO Y VOLUMEN
# ============================================================

def analizar_desplazamiento(df, lado):
    vela = df.iloc[-1]

    cuerpo = abs(vela["close"] - vela["open"])
    rango = max(vela["high"] - vela["low"], 1e-12)

    atr = float(vela["atr"])
    proporcion = cuerpo / rango

    favorable = (
        vela["close"] > vela["open"]
        if lado == "LONG"
        else vela["close"] < vela["open"]
    )

    fuerte = (
        favorable
        and cuerpo >= atr * 1.2
        and proporcion >= 0.60
    )

    volumen_alto = vela["vol_ratio"] >= 1.5

    posible_absorcion = (
        vela["vol_ratio"] >= 1.5
        and cuerpo < atr * 0.5
    )

    return fuerte, volumen_alto, posible_absorcion


# ============================================================
# CONFIRMACIÓN EMA20 EN 15M
# ============================================================

def confirmar_ema(df, lado):
    if len(df) < 10:
        return False

    ultimas = df.iloc[-9:-1]
    actual = df.iloc[-1]

    if lado == "LONG":
        hubo_retroceso = (
            (ultimas["close"] < ultimas["ema20"]).any()
            and (ultimas["close"] > ultimas["ema20"]).any()
        )

        recuperacion = (
            actual["close"] > actual["ema20"]
            and actual["close"] > actual["open"]
        )

        return bool(hubo_retroceso and recuperacion)

    hubo_retroceso = (
        (ultimas["close"] > ultimas["ema20"]).any()
        and (ultimas["close"] < ultimas["ema20"]).any()
    )

    recuperacion = (
        actual["close"] < actual["ema20"]
        and actual["close"] < actual["open"]
    )

    return bool(hubo_retroceso and recuperacion)


# ============================================================
# ZONAS Y DISTANCIAS
# ============================================================

def precio_en_zona(precio, zona, atr):
    if zona is None:
        return False

    inferior, superior = zona

    distancia = max(
        inferior - precio,
        precio - superior,
        0
    )

    return distancia <= atr * 0.8


def texto_zona(zona):
    if zona is None:
        return "No detectada"

    return f"{zona[0]:.8g} - {zona[1]:.8g}"




# ============================================================
# CAPA INFORMATIVA V7.1: RUPTURAS, RETESTEOS Y ANTI-PERSECUCION
# No cambia filtros, puntuacion ni condiciones que generan señales.
# Usa 15M para estructura; no utiliza 1M/5M para generar señales.
# ============================================================

def analizar_ruptura_retest(m15, lado):
    resultado = {
        "label": "SIN RUPTURA RELEVANTE",
        "level": None,
        "false_break": False,
        "confirmed": False,
        "retest": False
    }

    try:
        if m15 is None or len(m15) < 25:
            return resultado

        actual = m15.iloc[-1]
        anteriores = m15.iloc[-21:-1]
        tolerancia = max(float(actual["atr"]) * 0.20, 1e-12)

        if lado == "LONG":
            nivel = float(anteriores["high"].max())
            mecha = float(actual["high"]) > nivel
            cierre = float(actual["close"]) > nivel
            fallo = mecha and not cierre

            retesteo = False
            for i in range(max(20, len(m15) - 9), len(m15) - 1):
                previas = m15.iloc[max(0, i - 20):i]
                if len(previas) < 10:
                    continue
                nivel_previo = float(previas["high"].max())
                vela_rotura = m15.iloc[i]
                if float(vela_rotura["close"]) > nivel_previo:
                    retesteo = (
                        float(actual["low"]) <= nivel_previo + tolerancia
                        and float(actual["close"]) > nivel_previo
                    )
                    if retesteo:
                        nivel = nivel_previo
                        break
        else:
            nivel = float(anteriores["low"].min())
            mecha = float(actual["low"]) < nivel
            cierre = float(actual["close"]) < nivel
            fallo = mecha and not cierre

            retesteo = False
            for i in range(max(20, len(m15) - 9), len(m15) - 1):
                previas = m15.iloc[max(0, i - 20):i]
                if len(previas) < 10:
                    continue
                nivel_previo = float(previas["low"].min())
                vela_rotura = m15.iloc[i]
                if float(vela_rotura["close"]) < nivel_previo:
                    retesteo = (
                        float(actual["high"]) >= nivel_previo - tolerancia
                        and float(actual["close"]) < nivel_previo
                    )
                    if retesteo:
                        nivel = nivel_previo
                        break

        if retesteo:
            etiqueta = "RETESTEO DEFENDIDO"
        elif fallo:
            etiqueta = "INTENTO DE RUPTURA RECHAZADO"
        elif cierre:
            etiqueta = "RUPTURA CONFIRMADA AL CIERRE"
        elif mecha:
            etiqueta = "RUPTURA SOLO POR MECHA"
        else:
            etiqueta = "SIN RUPTURA RECIENTE"

        resultado.update({
            "label": etiqueta,
            "level": nivel,
            "false_break": bool(fallo),
            "confirmed": bool(cierre),
            "retest": bool(retesteo)
        })
        return resultado

    except Exception as error:
        logging.warning("Error analizando ruptura/retest: %s", error)
        return resultado


def analizar_extension_entrada(m15, lado, precio):
    resultado = {
        "state": "ENTRADA VIGENTE",
        "distance_atr": 0.0,
        "candle_range_atr": 0.0,
        "directional_streak": 0,
        "reasons": []
    }

    try:
        if m15 is None or len(m15) < 5:
            return resultado

        actual = m15.iloc[-1]
        atr = max(float(actual["atr"]), 1e-12)
        ema20 = float(actual["ema20"])

        distancia = (
            (float(precio) - ema20) / atr
            if lado == "LONG"
            else (ema20 - float(precio)) / atr
        )

        rango_vela = (
            float(actual["high"]) - float(actual["low"])
        ) / atr

        racha = 0
        for _, vela in m15.iloc[-4:].iloc[::-1].iterrows():
            favorable = (
                float(vela["close"]) > float(vela["open"])
                if lado == "LONG"
                else float(vela["close"]) < float(vela["open"])
            )
            if favorable:
                racha += 1
            else:
                break

        motivos = []
        if distancia >= 0.80:
            motivos.append("precio alejado de EMA20")
        if rango_vela >= 1.80:
            motivos.append("vela 15M demasiado amplia")
        if racha >= 3:
            motivos.append("3 o más velas seguidas en la dirección")

        if len(motivos) >= 2:
            estado = "MOVIMIENTO EXTENDIDO"
        elif len(motivos) == 1:
            estado = "ESPERAR RETROCESO"
        else:
            estado = "ENTRADA VIGENTE"

        resultado.update({
            "state": estado,
            "distance_atr": distancia,
            "candle_range_atr": rango_vela,
            "directional_streak": racha,
            "reasons": motivos
        })
        return resultado

    except Exception as error:
        logging.warning("Error analizando extension de entrada: %s", error)
        return resultado



# ============================================================
# ANÁLISIS COMPLETO DE UN CONTRATO
# ============================================================

def analizar_simbolo(mercado):
    simbolo = mercado["symbol"]

    try:
        d1 = obtener_velas(simbolo, "1d")
        h4 = obtener_velas(simbolo, "4h")
        h1 = obtener_velas(simbolo, "1h")
        m15 = obtener_velas(simbolo, "15m")

        if any(x is None for x in [d1, h4, h1, m15]):
            return None

        lado = direccion(h4)

        if lado == "NEUTRAL":
            return None

        if direccion(h1) != lado:
            return None

        precio = float(mercado["price"])

        atr15 = float(m15.iloc[-1]["atr"])
        atr1h = float(h1.iloc[-1]["atr"])

        if atr15 <= 0 or atr1h <= 0:
            return None

        atr15_pct = atr15 / precio * 100
        atr1h_pct = atr1h / precio * 100

        if atr15_pct < ATR15_MINIMO:
            return None

        if atr1h_pct < ATR1H_MINIMO:
            return None

        # Contexto diario: no bloquea la señal.
        contexto_1d = direccion(d1)

        # Zonas de 1H.
        ob = detectar_ob(h1, lado)
        fvg = detectar_fvg(h1, lado)

        zona_ob = precio_en_zona(precio, ob, atr1h)
        zona_fvg = precio_en_zona(precio, fvg, atr1h)

        # Liquidez y desplazamiento.
        liquidez = detectar_liquidez(h1, lado)

        desplazamiento, volumen_alto, absorcion = (
            analizar_desplazamiento(h1, lado)
        )

        # Confirmación de entrada.
        ema_ok = confirmar_ema(m15, lado)

        # Puntuación ponderada.
        score = 20  # Dirección 4H + alineación 1H.

        evidencias = []

        if zona_ob or zona_fvg:
            score += 20
            evidencias.append("Zona OB/FVG cercana")

        elif ob or fvg:
            evidencias.append("OB/FVG detectado, no cercano")

        if liquidez != "SIN CONFIRMAR":
            score += 15
            evidencias.append(liquidez)

        if desplazamiento:
            score += 20
            evidencias.append("Desplazamiento confirmado")

        if volumen_alto:
            score += 15
            evidencias.append("Volumen elevado")

        if absorcion:
            evidencias.append("Posible absorción")

        if ema_ok:
            score += 10
            evidencias.append("EMA20 confirmada")

        if contexto_1d != lado:
            evidencias.append("Advertencia: 1D en contra")

        # No se envían señales sin confirmación EMA20.
        if not ema_ok or score < PUNTUACION_MINIMA:
            return None

        vela = m15.iloc[-1]
        cierre_confirmacion = float(vela["close"])
        ema20 = float(vela["ema20"])

        # Entrada: no perseguir el precio si ya se alejó.
        distancia = abs(precio - cierre_confirmacion) / atr15

        estado_base = (
            "ENTRADA VIGENTE"
            if distancia <= 0.35
            else "ESPERAR RETROCESO"
        )

        extension = analizar_extension_entrada(m15, lado, precio)
        if extension["state"] == "MOVIMIENTO EXTENDIDO":
            entrada_estado = "MOVIMIENTO EXTENDIDO"
        elif (
            extension["state"] == "ESPERAR RETROCESO"
            or estado_base == "ESPERAR RETROCESO"
        ):
            entrada_estado = "ESPERAR RETROCESO"
        else:
            entrada_estado = "ENTRADA VIGENTE"

        # La lectura de ruptura/retest es informativa; no bloquea la señal.
        ruptura_retest = analizar_ruptura_retest(m15, lado)

        # Stop estructural con margen de volatilidad.
        if lado == "LONG":
            minimo_estructura = float(
                m15.iloc[-8:]["low"].min()
            )

            stop = min(
                minimo_estructura,
                precio - atr15 * 1.2
            )

            riesgo = precio - stop

            if riesgo <= 0:
                return None

            objetivo = precio + riesgo * 2

        else:
            maximo_estructura = float(
                m15.iloc[-8:]["high"].max()
            )

            stop = max(
                maximo_estructura,
                precio + atr15 * 1.2
            )

            riesgo = stop - precio

            if riesgo <= 0:
                return None

            objetivo = precio - riesgo * 2

        if riesgo / precio > 0.08:
            return None

        # Identificador de la vela que confirmó.
        candle_id = str(int(vela["time"]))

        # ORO GIRO: analizar solamente velas cerradas.
        ahora_ms = int(time.time() * 1000)

        m15_cerradas = m15[
            m15["time"] + 15 * 60 * 1000 <= ahora_ms
        ].reset_index(drop=True)

        h1_cerradas = h1[
            h1["time"] + 60 * 60 * 1000 <= ahora_ms
        ].reset_index(drop=True)

        h4_cerradas = h4[
            h4["time"] + 4 * 60 * 60 * 1000 <= ahora_ms
        ].reset_index(drop=True)

        oro_giro = analizar_giro_tendencia(
            m15_cerradas,
            h1_cerradas,
            lado
        )

        modulos_v72 = analizar_modulos_v72(
            m15_cerradas, h1_cerradas, h4_cerradas, lado
        )

        return {
            "symbol": simbolo,
            "side": lado,
            "score": min(score, 100),
            "price": precio,
            "entry_close": cierre_confirmacion,
            "stop": stop,
            "target": objetivo,
            "entry_state": entrada_estado,
            "entry_state_base": estado_base,
            "extension": extension,
            "breakout_retest": ruptura_retest,
            "volume_ratio_15m": float(m15.iloc[-1]["vol_ratio"]),
            "candle_id": candle_id,
            "context_1d": contexto_1d,
            "trend_4h": direccion(h4),
            "trend_1h": direccion(h1),
            "structure_1h": estructura(h1),
            "ob": texto_zona(ob),
            "fvg": texto_zona(fvg),
            "liquidity": liquidez,
            "volume_ratio": float(h1.iloc[-1]["vol_ratio"]),
            "atr15_pct": atr15_pct,
            "atr1h_pct": atr1h_pct,
            "rsi": float(m15.iloc[-1]["rsi"]),
            "ema20": ema20,
            "adx": 0.0,
            "range24": mercado["range24"],
            "volume24": mercado["volume24"],
            "evidence": evidencias,
            "oro_giro": oro_giro,
            "modulos_v72": modulos_v72
        }

    except Exception as error:
        logging.warning(
            "%s: error en análisis: %s", simbolo, error
        )
        return None


# ============================================================
# MENSAJE TELEGRAM
# ============================================================

def crear_mensaje(s):
    color = "🟢" if s["side"] == "LONG" else "🔴"
    nivel = "🔥 ALTA CONFLUENCIA" if s["score"] >= PUNTUACION_ALTA else "⭐ OPORTUNIDAD"

    hora = datetime.now(ZONA_HORARIA).strftime("%d/%m/%Y %H:%M:%S")

    # Resumen de presión: dato OHLCV estimado, no Delta/CVD real.
    presion = s.get("pressure")
    if presion:
        presion_resumen = (
            f"{presion['dominance']} · compras {presion['buy_recent']:.0f}% / "
            f"ventas {presion['sell_recent']:.0f}%\n"
            f"{presion['evolution'].replace('_', ' ').capitalize()} · "
            f"{presion['confirmation'].replace('_', ' ').lower()}"
        )
    else:
        presion_resumen = "No disponible en este ciclo"

    ruptura = s.get("breakout_retest") or {}
    extension = s.get("extension") or {}
    oro = s.get("oro_giro") or {}

    if oro:
        oro_resumen = html.escape(str(oro.get("label", "No disponible")))
        oro_detalle = (
            f"CHoCH {'sí' if oro.get('choch') else 'no'} · "
            f"BOS {'sí' if oro.get('bos') else 'no'} · "
            f"retest {'sí' if oro.get('retest') else 'no'} · "
            f"ADX {oro.get('adx', 0):.1f}"
        )
    else:
        oro_resumen = "No disponible"
        oro_detalle = ""

    razones = extension.get("reasons") or []
    razon_texto = "; ".join(razones) if razones else "sin señales claras de extensión"
    resumen_v72 = formatear_modulos_v72(s.get("modulos_v72"))

    return (
        f"<b>🟣 V7.2 EXPERIMENTAL</b>\n"
        f"{color} <b>{s['side']} · {html.escape(s['symbol'])}</b>\n"
        f"<b>{nivel} · {s['score']}/100</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>QUÉ HACER</b>\n"
        f"<b>{html.escape(s['entry_state'])}</b>\n"
        f"Precio actual: <code>{s['price']:.8g}</code>\n"
        f"Cierre 15M: <code>{s['entry_close']:.8g}</code>\n"
        f"SL: <code>{s['stop']:.8g}</code> · TP: <code>{s['target']:.8g}</code>\n"
        f"<i>{html.escape(razon_texto)}</i>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>TENDENCIA</b>\n"
        f"1D {s['context_1d']} · 4H {s['trend_4h']} · 1H {s['trend_1h']}\n"
        f"15M: EMA20 confirmada por V7\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>RUPTURA Y RETESTEO · 15M</b>\n"
        f"{html.escape(str(ruptura.get('label', 'No disponible')))}"
        + (f" · nivel <code>{ruptura['level']:.8g}</code>" if ruptura.get("level") is not None else "")
        + f"\nEstructura 1H: {html.escape(str(s['structure_1h']))}\n"
        f"OB: {html.escape(str(s['ob']))}\n"
        f"FVG: {html.escape(str(s['fvg']))}\n"
        f"Liquidez: {html.escape(str(s['liquidity']))}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>FUERZA Y ACTIVIDAD</b>\n"
        f"Volumen relativo: 1H {s['volume_ratio']:.2f}x · 15M {s.get('volume_ratio_15m', 0):.2f}x\n"
        f"Presión estimada 1M: {html.escape(presion_resumen)}\n"
        f"<i>La presión es una aproximación OHLCV, no Delta real.</i>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>PRECIO Y RIESGO</b>\n"
        f"Distancia EMA20: {extension.get('distance_atr', 0):+.2f} ATR · "
        f"rango vela: {extension.get('candle_range_atr', 0):.2f} ATR\n"
        f"RSI 15M: {s['rsi']:.1f} · ATR 15M: {s['atr15_pct']:.2f}% · ATR 1H: {s['atr1h_pct']:.2f}%\n"
        f"EMA20: <code>{s['ema20']:.8g}</code> · Rango 24H: {s['range24']:.2f}%\n"
        f"Volumen 24H: {s['volume24']:,.0f} USDT\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>CONFLUENCIAS V7</b>\n"
        f"{html.escape(', '.join(str(x) for x in s.get('evidence', [])) or 'Sin detalle adicional')}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>GIRO / ESTRUCTURA ORO</b>\n"
        f"{oro_resumen}\n{oro_detalle}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>V7.2 EXPERIMENTAL · SOLO INFORMATIVO</b>\n"
        f"{html.escape(resumen_v72)}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<i>Los módulos V7.2 no cambian score, filtros, señales ni SL/TP. "
        f"Confirma el precio en Bitunix antes de entrar.</i>\n"
        f"🕒 {hora} · Hora de Cuba"
    )


# ============================================================
# EJECUCIÓN
# ============================================================

def main():
    logging.info("Iniciando BITUNIX SCANNER V7.2 EXPERIMENTAL (base V7.1)")

    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error("Configura TELEGRAM_TOKEN y TELEGRAM_CHAT_ID.")
        return

    mercado = obtener_mercado()

    if not mercado:
        logging.warning("No se encontraron contratos candidatos.")
        return

    logging.info(
        "Contratos candidatos: %s", len(mercado)
    )

    estado = cargar_estado()
    resultados = []

    with ThreadPoolExecutor(max_workers=MAX_HILOS) as executor:
        tareas = [
            executor.submit(analizar_simbolo, item)
            for item in mercado
        ]

        for tarea in as_completed(tareas):
            resultado = tarea.result()

            if resultado:
                resultados.append(resultado)

    resultados.sort(
        key=lambda x: x["score"],
        reverse=True
    )

    enviados = 0

    for señal in resultados:
        simbolo = señal["symbol"]
        clave = f"{simbolo}_{señal['side']}"

        if estado.get(clave) == señal["candle_id"]:
            continue

        # Añade contexto; no filtra ni modifica la señal original.
        señal["pressure"] = analizar_presion_rapida(
            simbolo,
            señal["side"]
        )

        mensaje = crear_mensaje(señal)

        if enviar_telegram(mensaje):
            estado[clave] = señal["candle_id"]
            enviados += 1

    guardar_estado(estado)

    logging.info(
        "Análisis terminado. Candidatos: %s | "
        "Señales encontradas: %s | Avisos enviados: %s",
        len(mercado),
        len(resultados),
        enviados
    )


if __name__ == "__main__":
    main()

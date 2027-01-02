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
from monitor_ob_retest import escanear_eventos, crear_mensaje_evento
from strategy_filters import (filtrar_velas_cerradas, validar_regimen_4h, calidad_accion_precio, confirmar_volumen, nivel_opuesto_mas_cercano, evaluar_libro_ordenes)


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

PUNTUACION_MINIMA = 75
COOLDOWN_ALERTA_MS = 60 * 60 * 1000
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


def validar_telegram():
    """Comprueba token y acceso al chat sin enviar mensajes."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.critical(
            "Faltan TELEGRAM_TOKEN o TELEGRAM_CHAT_ID en GitHub Secrets."
        )
        return False

    base = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"
    try:
        me = SESSION.get(f"{base}/getMe", timeout=TIMEOUT)
        me_data = me.json()
        if me.status_code >= 400 or not me_data.get("ok"):
            logging.critical(
                "Telegram rechazó el token (HTTP %s): %s",
                me.status_code, me_data.get("description", "sin descripción")
            )
            return False

        chat = SESSION.get(
            f"{base}/getChat",
            params={"chat_id": TELEGRAM_CHAT_ID},
            timeout=TIMEOUT
        )
        chat_data = chat.json()
        if chat.status_code >= 400 or not chat_data.get("ok"):
            logging.critical(
                "Telegram no reconoce/accede al chat configurado (HTTP %s): %s",
                chat.status_code,
                chat_data.get("description", "sin descripción")
            )
            return False

        logging.info("Telegram validado. Bot: @%s", me_data["result"].get("username", "sin_usuario"))
        return True

    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        # No imprimir la excepción HTTP: su URL podría contener el token del bot.
        logging.critical(
            "No se pudo validar Telegram (%s).",
            type(error).__name__
        )
        return False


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
        try:
            payload = respuesta.json()
        except ValueError:
            payload = {}

        if respuesta.status_code >= 400 or not payload.get("ok"):
            logging.error(
                "Telegram rechazó el envío (HTTP %s): %s",
                respuesta.status_code,
                payload.get("description", "respuesta no válida")
            )
            return False

        return True

    except requests.RequestException as error:
        # Evita registrar la URL completa, que incluye el token del bot.
        logging.error(
            "Error de conexión enviando Telegram (%s).",
            type(error).__name__
        )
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

    # Toda la estrategia trabaja exclusivamente con velas ya cerradas.
    ahora_ms = int(time.time() * 1000)
    df = filtrar_velas_cerradas(df, intervalo, ahora_ms)
    if df is None or len(df) < 60:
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

            # Cualquier entrada posterior al hueco ya lo mitiga parcialmente.
            if len(zona) and (
                (zona["low"] <= superior)
                & (zona["high"] >= inferior)
            ).any():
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

            # Cualquier entrada posterior al hueco ya lo mitiga parcialmente.
            if len(zona) and (
                (zona["high"] >= inferior)
                & (zona["low"] <= superior)
            ).any():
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

            if len(posteriores):
                mitigado = (
                    (posteriores["low"] <= superior)
                    & (posteriores["high"] >= inferior)
                ).any()
                invalidado = posteriores["close"].min() < inferior
                if mitigado or invalidado:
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

            if len(posteriores):
                mitigado = (
                    (posteriores["high"] >= inferior)
                    & (posteriores["low"] <= superior)
                ).any()
                invalidado = posteriores["close"].max() > superior
                if mitigado or invalidado:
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

        if direccion(h1) != lado or not validar_regimen_4h(h1, lado):
            return None
        if not validar_regimen_4h(h4, lado):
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

        # Confirmación de entrada y lectura de acción del precio.
        ema_ok = confirmar_ema(m15, lado)
        accion_ok, accion_label = calidad_accion_precio(m15, lado, atr15)
        volumen_ratio_15m = float(m15.iloc[-1]["vol_ratio"])
        volumen_ok = confirmar_volumen(m15, lado, minimo=1.20)
        nivel_opuesto = nivel_opuesto_mas_cercano(h1, precio, lado, atr1h)
        distancia_nivel = nivel_opuesto["distance_atr"]
        # Un nivel que ya rechazó el precio varias veces se trata como barrera más fuerte.
        margen_nivel = 0.75 if nivel_opuesto["touches"] >= 2 else 0.45
        espacio_suficiente = (
            distancia_nivel is None
            or distancia_nivel >= max(margen_nivel, (atr15 * 1.25) / atr1h)
        )

        # Evitar perseguir movimientos ya extendidos desde la EMA20.
        vela_actual = m15.iloc[-1]
        extension_ema = abs(float(vela_actual["close"]) - float(vela_actual["ema20"])) / atr15
        sin_fomo = extension_ema <= 1.25

        # Puntuación: menos peso al volumen y más a estructura, nivel y precio.
        score = 20  # Tendencia 4H + 1H alineadas.
        evidencias = ["Régimen 4H alineado"]

        if zona_ob or zona_fvg:
            score += 15
            evidencias.append("OB/FVG cercano y vigente")
        elif ob or fvg:
            evidencias.append("OB/FVG detectado, no cercano")

        if liquidez != "SIN CONFIRMAR":
            score += 15
            evidencias.append(liquidez)

        if desplazamiento:
            score += 15
            evidencias.append("Desplazamiento confirmado")

        if volumen_alto:
            score += 5
            evidencias.append("Volumen 1H elevado · contexto")
        if volumen_ok:
            score += 5
            evidencias.append("Volumen 15M confirma el impulso")

        if ema_ok:
            score += 10
            evidencias.append("EMA20 recuperada")
        if accion_ok:
            score += 10
            evidencias.append(accion_label)
        if espacio_suficiente and distancia_nivel is not None:
            score += 10
            evidencias.append(
                f"Espacio hasta nivel opuesto: {distancia_nivel:.2f} ATR"
            )
        elif distancia_nivel is None:
            score += 5
            evidencias.append("Sin resistencia/soporte cercano detectado")

        if contexto_1d == lado:
            score += 5
            evidencias.append("Contexto 1D alineado")
        else:
            evidencias.append("Advertencia: 1D en contra")

        # Puertas duras: EMA, vela direccional, sin extensión FOMO,
        # espacio hasta la barrera y evidencia estructural/flujo de ruptura.
        evidencia_estructura = zona_ob or zona_fvg or liquidez != "SIN CONFIRMAR"
        evidencia_impulso = desplazamiento or liquidez != "SIN CONFIRMAR"
        if (
            not ema_ok or not accion_ok or not volumen_ok or not sin_fomo
            or not espacio_suficiente or not evidencia_estructura
            or not evidencia_impulso or score < PUNTUACION_MINIMA
        ):
            return None

        # Comprobar liquidez ejecutable real en el libro top-5 de Bitunix.
        libro_datos = get_json(
            "/api/v1/futures/market/depth",
            {"symbol": simbolo, "limit": "5"}
        )
        libro = evaluar_libro_ordenes(libro_datos)
        if libro is None or not libro["valid"]:
            return None

        vela = m15.iloc[-1]
        cierre_confirmacion = float(vela["close"])
        ema20 = float(vela["ema20"])

        # Entrada: no perseguir el precio si ya se alejó.
        distancia = abs(precio - cierre_confirmacion) / atr15

        entrada_estado = (
            "ENTRADA VIGENTE"
            if distancia <= 0.35
            else "ESPERAR RETROCESO"
        )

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

        oro_giro = analizar_giro_tendencia(
            m15_cerradas,
            h1_cerradas,
            lado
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
            "candle_id": candle_id,
            "context_1d": contexto_1d,
            "trend_4h": direccion(h4),
            "trend_1h": direccion(h1),
            "structure_1h": estructura(h1),
            "ob": texto_zona(ob),
            "fvg": texto_zona(fvg),
            "liquidity": liquidez,
            "volume_ratio": float(h1.iloc[-1]["vol_ratio"]),
            "volume_ratio_15m": volumen_ratio_15m,
            "atr15_pct": atr15_pct,
            "atr1h_pct": atr1h_pct,
            "rsi": float(m15.iloc[-1]["rsi"]),
            "ema20": ema20,
            "adx": 0.0,
            "range24": mercado["range24"],
            "volume24": mercado["volume24"],
            "evidence": evidencias,
            "opposite_level": nivel_opuesto["level"],
            "opposite_level_touches": nivel_opuesto["touches"],
            "opposite_level_kind": nivel_opuesto.get("kind", "PIVOTE"),
            "opposite_level_distance_atr": distancia_nivel,
            "price_action": accion_label,
            "orderbook_spread_pct": libro["spread_pct"],
            "orderbook_bid_depth": libro["bid_depth_usdt"],
            "orderbook_ask_depth": libro["ask_depth_usdt"],
            "oro_giro": oro_giro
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
    nivel = (
        "🔥 ALTA CONFLUENCIA"
        if s["score"] >= PUNTUACION_ALTA
        else "⭐ OPORTUNIDAD"
    )
    hora = datetime.now(ZONA_HORARIA).strftime("%d/%m/%Y %H:%M:%S")

    presion = s.get("pressure") or {}
    if presion:
        presion_texto = (
            f"Presión 1M: {presion.get('dominance', 'SIN DATOS')} | "
            f"Compras {presion.get('buy_recent', 0):.1f}% · "
            f"Ventas {presion.get('sell_recent', 0):.1f}%\n"
            f"Evolución: {presion.get('evolution', 'SIN DATOS')}"
        )
    else:
        presion_texto = "Presión: no disponible"

    return (
        f"<b>🔵 V7 INTEGRADA</b>\n"
        f"{color} <b>{s['side']} · {html.escape(s['symbol'])}</b>\n"
        f"<b>{nivel} · {s['score']}/100</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>ENTRADA</b>\n"
        f"Precio: <code>{s['price']:.8g}</code>\n"
        f"Cierre confirmado: <code>{s['entry_close']:.8g}</code>\n"
        f"Estado: <b>{s['entry_state']}</b>\n"
        f"SL: <code>{s['stop']:.8g}</code> · "
        f"TP: <code>{s['target']:.8g}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>TENDENCIA</b>\n"
        f"1D: {s['context_1d']} · 4H: {s['trend_4h']} · 1H: {s['trend_1h']}\n"
        f"15M: EMA20 confirmada\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>ZONAS</b>\n"
        f"OB: {s['ob']} · FVG: {s['fvg']}\n"
        f"Liquidez: {s['liquidity']}\n"
        f"Nivel opuesto: {s.get('opposite_level') if s.get('opposite_level') is not None else 'No detectado'} · "
        f"Distancia: {s.get('opposite_level_distance_atr') if s.get('opposite_level_distance_atr') is not None else 'N/D'} ATR · "
        f"Toques: {s.get('opposite_level_touches', 0)}\n"
        f"Acción del precio: {s.get('price_action', 'N/D')}\n"
        f"Spread libro: {s.get('orderbook_spread_pct', 0):.3f}% · "
        f"Profundidad bid/ask: {s.get('orderbook_bid_depth', 0):.0f}/"
        f"{s.get('orderbook_ask_depth', 0):.0f} USDT\n"
        f"Volumen 1H: {s['volume_ratio']:.2f}x · 15M: {s.get('volume_ratio_15m', 0):.2f}x\n"
        f"{presion_texto}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🕒 {hora} · Hora de Cuba\n"
        f"<i>Alerta informativa; no ejecuta operaciones. "
        f"Verifica el precio antes de entrar.</i>"
    )


# ============================================================
# EJECUCIÓN
# ============================================================

def main():
    logging.info("Iniciando BITUNIX SCANNER V7 INTEGRADA")

    if not validar_telegram():
        raise SystemExit("Telegram no está configurado o no es accesible. Revisa los Secrets.")

    mercado = obtener_mercado()

    if not mercado:
        logging.warning("No se encontraron contratos candidatos.")
        return

    logging.info(
        "Contratos candidatos: %s", len(mercado)
    )

    estado = cargar_estado()

    # Monitor independiente de rupturas OB/Supply/Demand y retesteos.
    # No depende de que la señal clásica V7 supere sus filtros.
    eventos_zonas = escanear_eventos(
        mercado,
        obtener_velas,
        estado,
        ZONA_HORARIA,
        max_workers=4
    )
    eventos_enviados = 0
    confirmaciones_zona = set()
    cooldowns = estado.setdefault("alert_cooldowns", {})
    for evento in eventos_zonas:
        zona_estado = estado.setdefault("zone_monitor", {})
        registro = zona_estado.setdefault(evento["state_key"], {})
        # PREALERTA queda registrada internamente, pero no molesta en Telegram.
        if evento["stage"] == "PREALERTA":
            registro.update(evento["state_patch"])
            continue
        clave_evento = f"{evento['symbol']}_{evento['side']}"
        ahora_evento = int(time.time() * 1000)
        ultimo_evento = int(cooldowns.get(clave_evento, 0) or 0)
        if ahora_evento - ultimo_evento < COOLDOWN_ALERTA_MS:
            # No marcar como enviada: el aviso sigue pendiente tras el cooldown.
            continue

        # El monitor de retesteos también debe respetar el régimen 4H.
        h4_evento = obtener_velas(evento["symbol"], "4h")
        if (
            h4_evento is None
            or direccion(h4_evento) != evento["side"]
            or not validar_regimen_4h(h4_evento, evento["side"])
        ):
            logging.info(
                "%s: evento %s bloqueado por régimen 4H",
                evento["symbol"], evento["side"]
            )
            # Mantener el evento pendiente; no fingir que fue enviado.
            continue

        libro_evento = evaluar_libro_ordenes(get_json(
            "/api/v1/futures/market/depth",
            {"symbol": evento["symbol"], "limit": "5"}
        ))
        if libro_evento is None or not libro_evento["valid"]:
            logging.info(
                "%s: evento %s bloqueado por spread/profundidad",
                evento["symbol"], evento["side"]
            )
            continue
        evento["orderbook"] = libro_evento
        if enviar_telegram(crear_mensaje_evento(evento)):
            eventos_enviados += 1
            registro.update(evento["state_patch"])
            cooldowns[clave_evento] = ahora_evento
            confirmaciones_zona.add((
                evento["symbol"], evento["side"], evento["candle_id"]
            ))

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
        if (simbolo, señal["side"], señal["candle_id"]) in confirmaciones_zona:
            continue
        ahora_alerta = int(time.time() * 1000)
        ultimo_aviso = int(cooldowns.get(clave, 0) or 0)
        if ahora_alerta - ultimo_aviso < COOLDOWN_ALERTA_MS:
            continue

        # Añade contexto; no filtra ni modifica la señal original.
        señal["pressure"] = analizar_presion_rapida(
            simbolo,
            señal["side"]
        )

        mensaje = crear_mensaje(señal)

        if enviar_telegram(mensaje):
            estado[clave] = señal["candle_id"]
            cooldowns[clave] = ahora_alerta
            enviados += 1

    guardar_estado(estado)

    logging.info(
        "Análisis terminado. Candidatos: %s | "
        "Señales clásicas: %s | Eventos zona detectados: %s | "
        "Avisos clásicos enviados: %s | Avisos de zona enviados: %s",
        len(mercado),
        len(resultados),
        len(eventos_zonas),
        enviados,
        eventos_enviados
    )


if __name__ == "__main__":
    main()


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

        # Identificador de la vela cerrada que confirmó.
        candle_id = str(int(vela["time"]))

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
            "atr15_pct": atr15_pct,
            "atr1h_pct": atr1h_pct,
            "rsi": float(m15.iloc[-1]["rsi"]),
            "ema20": ema20,
            "adx": 0.0,
            "range24": mercado["range24"],
            "volume24": mercado["volume24"],
            "evidence": evidencias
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

    evidencia = "\n".join(
        "• " + html.escape(x)
        for x in s["evidence"]
    )

    hora = datetime.now(ZONA_HORARIA).strftime(
        "%d/%m/%Y %H:%M:%S"
    )

    return (
        f"{color} <b>{s['side']} · "
        f"{html.escape(s['symbol'])}</b>\n"
        f"<b>{nivel} · {s['score']}/100</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>ENTRADA REFERENCIAL</b>\n"
        f"Precio actual: <code>{s['price']:.8g}</code>\n"
        f"Cierre confirmado: <code>{s['entry_close']:.8g}</code>\n"
        f"Estado: <b>{s['entry_state']}</b>\n"
        f"Stop Loss: <code>{s['stop']:.8g}</code>\n"
        f"Take Profit: <code>{s['target']:.8g}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>ANÁLISIS MULTITEMPORAL</b>\n"
        f"1D: {s['context_1d']}\n"
        f"4H: {s['trend_4h']}\n"
        f"1H: {s['trend_1h']}\n"
        f"15M: EMA20 confirmada\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>ZONAS Y LIQUIDEZ</b>\n"
        f"OB: {s['ob']}\n"
        f"FVG: {s['fvg']}\n"
        f"Liquidez: {s['liquidity']}\n"
        f"Estructura 1H: {s['structure_1h']}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>DATOS DEL MERCADO</b>\n"
        f"Volumen relativo: {s['volume_ratio']:.2f}x\n"
        f"ATR 15M: {s['atr15_pct']:.2f}%\n"
        f"ATR 1H: {s['atr1h_pct']:.2f}%\n"
        f"Rango 24H: {s['range24']:.2f}%\n"
        f"Volumen 24H: {s['volume24']:,.0f} USDT\n"
        f"RSI 15M: {s['rsi']:.1f}\n"
        f"EMA20 15M: {s['ema20']:.8g}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>¿POR QUÉ APARECE?</b>\n"
        f"{evidencia}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🕒 {hora} · Hora de Cuba\n"
        f"<i>Alerta informativa. No ejecuta operaciones. "
        f"Verifica el precio antes de entrar.</i>"
    )


# ============================================================
# EJECUCIÓN
# ============================================================

def main():
    logging.info("Iniciando BITUNIX SCANNER V7")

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


import logging
import pandas as pd


# ============================================================
# ORO_GIRO_TENDENCIA_V1
# DETECCION INFORMATIVA DE CAMBIOS DE TENDENCIA
# CHoCH / BOS / SPRING / UPTHRUST / VOLUMEN / RETEST
#
# MODULO INDEPENDIENTE
# NO MODIFICA SCORE, FILTROS NI SEÑALES DEL V7
# ============================================================

ORO_LOOKBACK_GIRO = 8
ORO_PIVOTE_IZQ = 2
ORO_PIVOTE_DER = 2
ORO_VOLUMEN_MINIMO = 1.50


def _pivotes(df, izquierda=2, derecha=2):
    altos = []
    bajos = []

    if len(df) < izquierda + derecha + 5:
        return altos, bajos

    for i in range(izquierda, len(df) - derecha):

        ventana = df.iloc[
            i - izquierda:i + derecha + 1
        ]

        alto = float(df.iloc[i]["high"])
        bajo = float(df.iloc[i]["low"])

        if alto >= float(ventana["high"].max()):
            if (ventana["high"] == alto).sum() == 1:
                altos.append((i, alto))

        if bajo <= float(ventana["low"].min()):
            if (ventana["low"] == bajo).sum() == 1:
                bajos.append((i, bajo))

    return altos, bajos


def _tendencia_estructural(altos, bajos):

    if len(altos) < 2 or len(bajos) < 2:
        return "RANGO"

    h1 = altos[-2][1]
    h2 = altos[-1][1]

    l1 = bajos[-2][1]
    l2 = bajos[-1][1]

    maximos_descendentes = h2 < h1
    minimos_descendentes = l2 < l1

    maximos_ascendentes = h2 > h1
    minimos_ascendentes = l2 > l1

    if maximos_descendentes and minimos_descendentes:
        return "SHORT"

    if maximos_ascendentes and minimos_ascendentes:
        return "LONG"

    return "RANGO"


def _calcular_di(df):

    if len(df) < 20:
        return None, None, None

    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)

    movimiento_alcista = high.diff()
    movimiento_bajista = -low.diff()

    dm_positivo = movimiento_alcista.where(
        (movimiento_alcista > movimiento_bajista)
        & (movimiento_alcista > 0),
        0.0
    )

    dm_negativo = movimiento_bajista.where(
        (movimiento_bajista > movimiento_alcista)
        & (movimiento_bajista > 0),
        0.0
    )

    tr1 = high - low
    tr2 = (high - close.shift()).abs()
    tr3 = (low - close.shift()).abs()

    tr = pd.concat(
        [tr1, tr2, tr3],
        axis=1
    ).max(axis=1)

    atr = tr.ewm(
        alpha=1 / 14,
        adjust=False
    ).mean()

    suavizado_positivo = dm_positivo.ewm(
        alpha=1 / 14,
        adjust=False
    ).mean()

    suavizado_negativo = dm_negativo.ewm(
        alpha=1 / 14,
        adjust=False
    ).mean()

    di_positivo = (
        100 * suavizado_positivo / atr.replace(0, float("nan"))
    )

    di_negativo = (
        100 * suavizado_negativo / atr.replace(0, float("nan"))
    )

    dx = (
        100
        * (di_positivo - di_negativo).abs()
        / (di_positivo + di_negativo).replace(0, float("nan"))
    )

    adx = dx.ewm(
        alpha=1 / 14,
        adjust=False
    ).mean()

    return (
        float(di_positivo.iloc[-1]),
        float(di_negativo.iloc[-1]),
        float(adx.iloc[-1])
    )


def _detectar_barrido(df, lado):

    if len(df) < 25:
        return False

    actual = df.iloc[-1]
    anteriores = df.iloc[-21:-1]

    minimo = float(anteriores["low"].min())
    maximo = float(anteriores["high"].max())

    volumen = float(actual["vol_ratio"])

    if lado == "LONG":

        spring = (
            float(actual["low"]) < minimo
            and float(actual["close"]) > minimo
            and float(actual["close"]) > float(actual["open"])
            and volumen >= 1.30
        )

        return bool(spring)

    upthrust = (
        float(actual["high"]) > maximo
        and float(actual["close"]) < maximo
        and float(actual["close"]) < float(actual["open"])
        and volumen >= 1.30
    )

    return bool(upthrust)


def analizar_giro_tendencia(m15, h1, lado):

    resultado_base = {
        "label": "SIN GIRO DETECTADO",
        "score": 0,
        "choch": False,
        "bos": False,
        "retest": False,
        "sweep": False,
        "volume": False,
        "di_aligned": False,
        "adx": 0.0,
        "di_plus": 0.0,
        "di_minus": 0.0,
        "details": []
    }

    try:

        if lado not in ("LONG", "SHORT"):
            return resultado_base

        if m15 is None or h1 is None:
            return resultado_base

        if len(m15) < 40 or len(h1) < 30:
            return resultado_base

        df = m15.copy().reset_index(drop=True)
        contexto = h1.copy().reset_index(drop=True)

        # ----------------------------------------------------
        # 1. ESTRUCTURA PREVIA
        # ----------------------------------------------------

        altos, bajos = _pivotes(
            df,
            ORO_PIVOTE_IZQ,
            ORO_PIVOTE_DER
        )

        tendencia_anterior = _tendencia_estructural(
            altos,
            bajos
        )

        # ----------------------------------------------------
        # 2. NIVEL ESTRUCTURAL A ROMPER
        # ----------------------------------------------------

        choch = False
        bos = False
        retest = False
        volumen = False
        indice_rotura = None
        nivel_roto = None

        ultimo_alto = None
        ultimo_bajo = None

        for indice, precio in reversed(altos):
            if indice < len(df) - 2:
                ultimo_alto = (indice, precio)
                break

        for indice, precio in reversed(bajos):
            if indice < len(df) - 2:
                ultimo_bajo = (indice, precio)
                break

        # Buscamos el primer cierre que rompa el nivel
        # durante las últimas velas observadas.

        inicio = max(
            0,
            len(df) - ORO_LOOKBACK_GIRO - 1
        )

        if lado == "LONG" and tendencia_anterior == "SHORT":

            if ultimo_alto is not None:

                indice_pivote, nivel = ultimo_alto

                for i in range(
                    max(inicio, indice_pivote + 1),
                    len(df)
                ):

                    if float(df.iloc[i]["close"]) > nivel:
                        choch = True
                        indice_rotura = i
                        nivel_roto = nivel
                        break

        elif lado == "SHORT" and tendencia_anterior == "LONG":

            if ultimo_bajo is not None:

                indice_pivote, nivel = ultimo_bajo

                for i in range(
                    max(inicio, indice_pivote + 1),
                    len(df)
                ):

                    if float(df.iloc[i]["close"]) < nivel:
                        choch = True
                        indice_rotura = i
                        nivel_roto = nivel
                        break

        # ----------------------------------------------------
        # 3. VOLUMEN DE LA VELA DE RUPTURA
        # ----------------------------------------------------

        if choch and indice_rotura is not None:

            vela_rotura = df.iloc[indice_rotura]

            volumen = (
                float(vela_rotura["vol_ratio"])
                >= ORO_VOLUMEN_MINIMO
            )

        # ----------------------------------------------------
        # 4. RETESTEO DEL NIVEL ROTO
        # ----------------------------------------------------

        if choch and indice_rotura is not None:

            posteriores = df.iloc[indice_rotura + 1:]

            if len(posteriores) > 0:

                atr = float(df.iloc[-1]["atr"])

                tolerancia = max(
                    atr * 0.25,
                    nivel_roto * 0.0005
                )

                if lado == "LONG":

                    testeo = (
                        (posteriores["low"] <= nivel_roto + tolerancia)
                        & (posteriores["close"] > nivel_roto)
                    )

                    retest = bool(testeo.any())

                else:

                    testeo = (
                        (posteriores["high"] >= nivel_roto - tolerancia)
                        & (posteriores["close"] < nivel_roto)
                    )

                    retest = bool(testeo.any())

        # ----------------------------------------------------
        # 5. BOS: CONTINUACION DESPUES DEL CHOCH
        # ----------------------------------------------------

        if choch and indice_rotura is not None:

            vela_rotura = df.iloc[indice_rotura]
            cierre_actual = float(df.iloc[-1]["close"])

            if lado == "LONG":

                bos = (
                    cierre_actual > float(vela_rotura["high"])
                    and len(df) - 1 > indice_rotura
                )

            else:

                bos = (
                    cierre_actual < float(vela_rotura["low"])
                    and len(df) - 1 > indice_rotura
                )

        # ----------------------------------------------------
        # 6. SPRING / UPTHRUST
        # ----------------------------------------------------

        sweep = _detectar_barrido(df, lado)

        # ----------------------------------------------------
        # 7. DI / ADX
        # ----------------------------------------------------

        di_plus, di_minus, adx = _calcular_di(contexto)

        if di_plus is not None:

            if lado == "LONG":
                di_aligned = di_plus > di_minus
            else:
                di_aligned = di_minus > di_plus

        else:
            di_aligned = False

        # ----------------------------------------------------
        # 8. CONTEXTO 1H
        # ----------------------------------------------------

        ultima_h1 = contexto.iloc[-1]

        if lado == "LONG":
            contexto_alineado = (
                float(ultima_h1["ema20"])
                > float(ultima_h1["ema50"])
            )
        else:
            contexto_alineado = (
                float(ultima_h1["ema20"])
                < float(ultima_h1["ema50"])
            )

        # ----------------------------------------------------
        # 9. CLASIFICACION INFORMATIVA
        # ----------------------------------------------------

        puntos = 0
        detalles = []

        if choch:
            puntos += 30
            detalles.append("CHoCH estructural detectado")

        if bos:
            puntos += 20
            detalles.append("BOS posterior confirmado")

        if retest:
            puntos += 20
            detalles.append("Retesteo del nivel roto")

        if volumen:
            puntos += 15
            detalles.append("Ruptura con volumen elevado")

        if sweep:
            puntos += 10
            detalles.append(
                "Spring alcista"
                if lado == "LONG"
                else "Upthrust bajista"
            )

        if di_aligned:
            puntos += 5
            detalles.append("DI alineado con la señal")

        if contexto_alineado:
            detalles.append("Contexto 1H alineado")

        if (
            choch
            and bos
            and retest
            and volumen
            and contexto_alineado
        ):

            etiqueta = (
                "ORO ALCISTA · GIRO CONFIRMADO"
                if lado == "LONG"
                else "ORO BAJISTA · GIRO CONFIRMADO"
            )

        elif choch and (volumen or sweep):

            etiqueta = (
                "GIRO TEMPRANO ALCISTA"
                if lado == "LONG"
                else "GIRO TEMPRANO BAJISTA"
            )

        elif sweep:

            etiqueta = (
                "POSIBLE GIRO ALCISTA · SPRING"
                if lado == "LONG"
                else "POSIBLE GIRO BAJISTA · UPTHRUST"
            )

        elif tendencia_anterior == lado:

            etiqueta = "CONTINUACION DE TENDENCIA"

        elif tendencia_anterior == "RANGO":

            etiqueta = "ESTRUCTURA SIN CONFIRMACION"

        else:

            etiqueta = "GIRO EN DUDA / SIN CONFIRMACION"

        resultado = {
            "label": etiqueta,
            "score": puntos,
            "choch": choch,
            "bos": bos,
            "retest": retest,
            "sweep": sweep,
            "volume": volumen,
            "di_aligned": di_aligned,
            "adx": round(adx or 0.0, 2),
            "di_plus": round(di_plus or 0.0, 2),
            "di_minus": round(di_minus or 0.0, 2),
            "details": detalles
        }

        return resultado

    except Exception as error:

        logging.warning(
            "Error en ORO_GIRO_TENDENCIA_V1: %s",
            error
        )

        return resultado_base

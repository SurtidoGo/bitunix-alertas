
import json
import time
from datetime import datetime, timezone

import websocket

SYMBOL = "BASUSDT"
WS_URL = "wss://fapi.bitunix.com/public/"
DURATION_SECONDS = 900

buy_volume = 0.0
sell_volume = 0.0
buy_trades = 0
sell_trades = 0
unknown_trades = 0


def procesar_mensaje(raw):
    global buy_volume, sell_volume
    global buy_trades, sell_trades, unknown_trades

    try:
        msg = json.loads(raw)
    except Exception:
        return

    if msg.get("ch") != "trade":
        return

    for trade in msg.get("data", []):
        try:
            price = float(trade["p"])
            amount = float(trade["v"])
            side = str(trade["s"]).lower()

            # Estimación del valor negociado en USDT
            value = price * amount

            if side == "buy":
                buy_volume += value
                buy_trades += 1
            elif side == "sell":
                sell_volume += value
                sell_trades += 1
            else:
                unknown_trades += 1

        except (KeyError, TypeError, ValueError):
            continue


def main():
    global buy_volume, sell_volume

    print(f"INICIANDO PRUEBA DELTA: {SYMBOL}")
    print("Duración: 90 segundos")
    print("Solo lectura de datos públicos. No opera.")

    ws = websocket.create_connection(
        WS_URL,
        timeout=5,
        enable_multithread=True
    )

    ws.send(json.dumps({
        "op": "subscribe",
        "args": [{"symbol": SYMBOL, "ch": "trade"}]
    }))

    inicio = time.monotonic()
    siguiente_ping = inicio + 20
    mensajes = 0

    try:
        while time.monotonic() - inicio < DURATION_SECONDS:
            ahora = time.monotonic()

            if ahora >= siguiente_ping:
                ws.send(json.dumps({
                    "op": "ping",
                    "ping": int(time.time())
                }))
                siguiente_ping = ahora + 20

            try:
                raw = ws.recv()
                if raw:
                    mensajes += 1
                    procesar_mensaje(raw)

            except websocket.WebSocketTimeoutException:
                continue

    finally:
        ws.close()

    total = buy_volume + sell_volume
    delta = buy_volume - sell_volume

    print("\n========== RESULTADO DELTA ==========")
    print(f"Símbolo: {SYMBOL}")
    print(f"Hora UTC: {datetime.now(timezone.utc).isoformat()}")
    print(f"Duración: {int(time.monotonic() - inicio)} segundos")
    print(f"Mensajes recibidos: {mensajes}")
    print(f"Operaciones BUY: {buy_trades}")
    print(f"Operaciones SELL: {sell_trades}")
    print(f"Operaciones sin clasificar: {unknown_trades}")
    print(f"Volumen BUY estimado: {buy_volume:.4f} USDT")
    print(f"Volumen SELL estimado: {sell_volume:.4f} USDT")
    print(f"DELTA: {delta:+.4f} USDT")

    if total > 0:
        print(f"Porcentaje BUY: {buy_volume / total * 100:.2f}%")
        print(f"Porcentaje SELL: {sell_volume / total * 100:.2f}%")
    else:
        print("No se recibieron operaciones suficientes.")

    print("=====================================")


if __name__ == "__main__":
    main()

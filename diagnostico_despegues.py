#!/usr/bin/env python3
"""
Diagnostico historico de despegues Bitunix.
SOLO LECTURA: no modifica main.py, V7 ni envia ordenes/Telegram.
Consulta hasta 200 velas recientes por simbolo/temporalidad y genera CSV + resumen.
"""
import csv
import json
import statistics
import time
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://fapi.bitunix.com"
SYMBOLS = ["DIAUSDT", "SKYAIUSDT", "HOMEUSDT"]
INTERVALS = ["1m", "5m", "15m", "1h", "4h", "1d"]
LIMIT = 200
OUT = "diagnostico_despegues.csv"


def api(path, params=None):
    url = BASE + path + (("?" + urlencode(params)) if params else "")
    req = Request(url, headers={"User-Agent": "Bitunix-Despegues-Diagnostic/1.0"})
    with urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def get_klines(symbol, interval):
    payload = api(
        "/api/v1/futures/market/kline",
        {"symbol": symbol, "interval": interval, "limit": LIMIT},
    )
    rows = payload.get("data", []) if isinstance(payload, dict) else []
    result = []
    for row in rows:
        try:
            timestamp = int(row.get("time", row.get("timestamp", 0)))
            if timestamp > 10**12:
                timestamp //= 1000
            volume = row.get(
                "quoteVol",
                row.get("quoteVolume", row.get("volume", row.get("baseVol", 0))),
            )
            result.append({
                "time": timestamp,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(volume),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(result, key=lambda item: item["time"])


def avg(values):
    return statistics.fmean(values) if values else 0.0


def analyze(symbol, interval, bars):
    events = []
    if len(bars) < 41:
        return events

    for index in range(40, len(bars)):
        current = bars[index]
        previous = bars[index - 20:index]
        volumes = [bar["volume"] for bar in previous]
        ranges = [bar["high"] - bar["low"] for bar in previous]
        average_volume = avg(volumes)
        average_range = avg(ranges)

        candle_range = current["high"] - current["low"]
        body = abs(current["close"] - current["open"])
        volume_ratio = current["volume"] / average_volume if average_volume else 0
        range_ratio = candle_range / average_range if average_range else 0

        prior_high = max(bar["high"] for bar in previous)
        prior_low = min(bar["low"] for bar in previous)
        direction = "LONG" if current["close"] >= current["open"] else "SHORT"
        breakout = (
            current["close"] > prior_high
            if direction == "LONG"
            else current["close"] < prior_low
        )

        short_window = bars[index - 10:index]
        long_window = bars[index - 40:index]
        short_range = max(x["high"] for x in short_window) - min(x["low"] for x in short_window)
        long_range = max(x["high"] for x in long_window) - min(x["low"] for x in long_window)
        compression = short_range / long_range if long_range else 0

        body_fraction = body / candle_range if candle_range else 0
        score = (
            (2 if breakout else 0)
            + (1 if volume_ratio >= 2 else 0)
            + (1 if range_ratio >= 1.8 else 0)
            + (1 if body_fraction >= 0.60 else 0)
        )

        if breakout or volume_ratio >= 2.5 or range_ratio >= 2.5:
            events.append({
                "symbol": symbol,
                "interval": interval,
                "time_utc": datetime.fromtimestamp(
                    current["time"], timezone.utc
                ).isoformat(),
                "direction": direction,
                "open": current["open"],
                "high": current["high"],
                "low": current["low"],
                "close": current["close"],
                "volume": current["volume"],
                "volume_ratio": round(volume_ratio, 2),
                "range_ratio": round(range_ratio, 2),
                "body_fraction": round(body_fraction, 2),
                "breakout_20": breakout,
                "compression_10v40": round(compression, 3),
                "candidate_score": score,
            })
    return events


def main():
    all_events = []
    errors = []

    for symbol in SYMBOLS:
        for interval in INTERVALS:
            try:
                bars = get_klines(symbol, interval)
                if not bars:
                    errors.append(f"{symbol} {interval}: sin velas/datos")
                    continue
                print(f"{symbol} {interval}: {len(bars)} velas")
                all_events.extend(analyze(symbol, interval, bars))
                time.sleep(0.15)
            except Exception as error:
                errors.append(f"{symbol} {interval}: {type(error).__name__}: {error}")

    fields = [
        "symbol", "interval", "time_utc", "direction", "open", "high",
        "low", "close", "volume", "volume_ratio", "range_ratio",
        "body_fraction", "breakout_20", "compression_10v40", "candidate_score",
    ]
    all_events.sort(key=lambda item: (item["time_utc"], item["symbol"], item["interval"]))

    with open(OUT, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_events)

    print("\n=== DIAGNOSTICO: EVENTOS CANDIDATOS, NO SEÑALES ===")
    print(f"Total de eventos: {len(all_events)}")
    for symbol in SYMBOLS:
        subset = [event for event in all_events if event["symbol"] == symbol]
        print(f"\n{symbol}: {len(subset)} eventos")
        for event in subset[-8:]:
            print(
                f" {event['interval']} {event['time_utc']} {event['direction']} "
                f"cierre={event['close']} volumen={event['volume_ratio']}x "
                f"rango={event['range_ratio']}x ruptura20={event['breakout_20']}"
            )

    if errors:
        print("\nADVERTENCIAS:")
        for error in errors:
            print(" - " + error)

    print(f"\nCSV generado: {OUT}")
    print(
        "\nLIMITACION: consulta las 200 velas mas recientes por intervalo. "
        "No reconstruye por si solo toda la historia de los dias 21-23."
    )


if __name__ == "__main__":
    main()

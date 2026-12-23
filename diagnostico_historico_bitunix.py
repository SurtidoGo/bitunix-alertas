#!/usr/bin/env python3
"""Historical, read-only Bitunix futures candle downloader and event reconstruction.
Does not access private endpoints, Telegram, trading, or the V7 scanner.
"""
import argparse
import csv
import datetime as dt
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict

BASE_URL = "https://fapi.bitunix.com/api/v1/futures/market/kline"
SYMBOLS = ["DIAUSDT", "SKYAIUSDT", "HOMEUSDT"]
INTERVALS = {"1m": 60_000, "5m": 300_000, "15m": 900_000,
             "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
FIELDS = ["symbol", "interval", "time_utc", "time_ms", "open", "high", "low", "close", "base_vol", "quote_vol"]


def parse_date(s):
    return dt.datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)


def request_page(symbol, interval, end_ms, limit=200):
    params = urllib.parse.urlencode({"symbol": symbol, "interval": interval,
                                     "endTime": int(end_ms), "limit": limit,
                                     "type": "LAST_PRICE"})
    req = urllib.request.Request(BASE_URL + "?" + params,
                                headers={"User-Agent": "BitunixHistoricalDiagnostics/1.0"})
    last_error = None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=25) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("code") != 0:
                raise RuntimeError(f"Bitunix code={payload.get('code')} msg={payload.get('msg')}")
            data = payload.get("data") or []
            return data if isinstance(data, list) else []
        except Exception as exc:
            last_error = exc
            time.sleep(1.0 + attempt)
    raise RuntimeError(f"No se pudo consultar {symbol} {interval}: {last_error}")


def download_series(symbol, interval, start_ms, end_ms):
    step = INTERVALS[interval]
    # Align end to the interval open. endTime is an exclusive bound.
    cursor = (end_ms // step) * step
    rows, seen = [], set()
    pages = 0
    while cursor > start_ms:
        data = request_page(symbol, interval, cursor, 200)
        pages += 1
        if not data:
            break
        page_times = []
        for item in data:
            try:
                t = int(item["time"])
                page_times.append(t)
                if start_ms <= t < end_ms and t not in seen:
                    seen.add(t)
                    rows.append({
                        "symbol": symbol, "interval": interval,
                        "time_utc": dt.datetime.fromtimestamp(t / 1000, tz=dt.timezone.utc).isoformat(),
                        "time_ms": t, "open": float(item["open"]),
                        "high": float(item["high"]), "low": float(item["low"]),
                        "close": float(item["close"]),
                        "base_vol": float(item.get("baseVol", 0) or 0),
                        "quote_vol": float(item.get("quoteVol", 0) or 0),
                    })
            except (KeyError, TypeError, ValueError):
                continue
        if not page_times:
            break
        oldest = min(page_times)
        if oldest <= start_ms or len(data) < 200:
            break
        new_cursor = oldest  # exclusive: next page ends before this candle
        if new_cursor >= cursor:
            break
        cursor = new_cursor
        time.sleep(0.13)  # stay comfortably below the documented 10 req/sec limit
    rows.sort(key=lambda r: r["time_ms"])
    return rows, pages


def reconstruct_events(all_rows):
    grouped = defaultdict(list)
    for r in all_rows:
        grouped[(r["symbol"], r["interval"])].append(r)
    events = []
    for (symbol, interval), rows in grouped.items():
        rows.sort(key=lambda x: x["time_ms"])
        for i, r in enumerate(rows):
            if i < 40:
                continue
            prior20 = rows[i-20:i]
            prior40 = rows[i-40:i]
            prior_vol = [x["quote_vol"] for x in prior20]
            avg_vol = sum(prior_vol) / len(prior_vol) if prior_vol else 0
            vol_ratio = r["quote_vol"] / avg_vol if avg_vol > 0 else 0
            prev_high = max(x["high"] for x in prior20)
            prev_low = min(x["low"] for x in prior20)
            candle_range = max(r["high"] - r["low"], 0)
            body_fraction = abs(r["close"] - r["open"]) / candle_range if candle_range else 0
            prior_ranges = [max(x["high"] - x["low"], 0) for x in prior40]
            recent_ranges = [max(x["high"] - x["low"], 0) for x in rows[i-10:i]]
            old_ranges = prior_ranges[:30]
            recent_avg = sum(recent_ranges) / len(recent_ranges) if recent_ranges else 0
            old_avg = sum(old_ranges) / len(old_ranges) if old_ranges else 0
            compression = recent_avg / old_avg if old_avg > 0 else 0
            direction = "LONG" if r["close"] >= r["open"] else "SHORT"
            breakout = r["close"] > prev_high or r["close"] < prev_low
            # Diagnostic labels only; not trade signals or a validated probability.
            score = 0
            if breakout: score += 1
            if vol_ratio >= 1.5: score += 1
            if candle_range > 0 and body_fraction >= 0.60: score += 1
            if compression <= 0.75: score += 1
            if candle_range > 0 and (candle_range / max(sum(prior_ranges)/len(prior_ranges), 1e-15)) >= 1.5: score += 1
            if score >= 2:
                events.append({
                    "symbol": symbol, "interval": interval, "time_utc": r["time_utc"],
                    "direction": direction, "open": r["open"], "high": r["high"],
                    "low": r["low"], "close": r["close"], "quote_vol": r["quote_vol"],
                    "volume_ratio_20": round(vol_ratio, 4),
                    "range_ratio_40": round(candle_range / old_avg, 4) if old_avg else 0,
                    "body_fraction": round(body_fraction, 4), "breakout_20_close": breakout,
                    "compression_10v30": round(compression, 4), "diagnostic_score_0_5": score,
                })
    events.sort(key=lambda x: (x["symbol"], x["interval"], x["time_utc"]))
    return events


def write_csv(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start-date", default="2026-12-17", help="UTC inclusive YYYY-MM-DD")
    args = parser.parse_args()
    start = parse_date(args.start_date)
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    all_rows, report = [], []
    print(f"Descargando velas Bitunix desde {start.isoformat()} hasta ahora (UTC)")
    for symbol in SYMBOLS:
        for interval in INTERVALS:
            rows, pages = download_series(symbol, interval, start_ms, end_ms)
            all_rows.extend(rows)
            report.append((symbol, interval, len(rows), pages,
                           rows[0]["time_utc"] if rows else "SIN DATOS",
                           rows[-1]["time_utc"] if rows else "SIN DATOS"))
            print(f"{symbol:10s} {interval:4s}: {len(rows):6d} velas en {pages} páginas")
    all_rows.sort(key=lambda r: (r["symbol"], INTERVALS[r["interval"]], r["time_ms"]))
    events = reconstruct_events(all_rows)
    write_csv("velas_historicas_bitunix.csv", all_rows, FIELDS)
    event_fields = ["symbol", "interval", "time_utc", "direction", "open", "high", "low", "close",
                    "quote_vol", "volume_ratio_20", "range_ratio_40", "body_fraction",
                    "breakout_20_close", "compression_10v30", "diagnostic_score_0_5"]
    write_csv("eventos_reconstruidos.csv", events, event_fields)
    with open("resumen_descarga.txt", "w", encoding="utf-8") as f:
        f.write("DIAGNÓSTICO HISTÓRICO BITUNIX — SOLO LECTURA\n")
        f.write(f"Inicio UTC inclusivo: {start.isoformat()}\n")
        f.write(f"Fin UTC exclusivo aproximado: {dt.datetime.fromtimestamp(end_ms/1000, tz=dt.timezone.utc).isoformat()}\n\n")
        f.write("symbol | intervalo | velas | páginas | primera | última\n")
        for row in report:
            f.write(" | ".join(map(str, row)) + "\n")
        f.write(f"\nTotal velas: {len(all_rows)}\nEventos candidatos (score >=2): {len(events)}\n")
        f.write("NOTA: el score es una etiqueta exploratoria, no probabilidad ni recomendación de entrada.\n")
        f.write("La API devuelve velas cerradas; no permite reconstruir el estado intravela histórico.\n")
    if not all_rows:
        print("ERROR: Bitunix no devolvió velas. Revisa símbolos o disponibilidad histórica.", file=sys.stderr)
        sys.exit(2)
    print(f"LISTO: {len(all_rows)} velas; {len(events)} eventos candidatos.")

if __name__ == "__main__":
    main()

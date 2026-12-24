#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
INVESTIGACION HISTORICA DE EXPANSIONES BITUNIX
Fase 1: escaneo amplio de contratos perpetuos USDT con velas 15m.
Solo consulta endpoints publicos. No opera, no envia Telegram y no modifica V7.
Las expansiones se etiquetan usando velas FUTURAS; las caracteristicas se calculan
solo con velas disponibles hasta el instante de cada candidato.
"""
import argparse
import csv
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

BASE = "https://fapi.bitunix.com"
INTERVAL_MS = 15 * 60 * 1000
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "BitunixExpansionResearch/1.0"})

def utc(ms):
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def get_json(path, params=None, retries=5):
    url = BASE + path
    last = None
    for attempt in range(retries):
        try:
            r = SESSION.get(url, params=params, timeout=25)
            r.raise_for_status()
            payload = r.json()
            if str(payload.get("code", "0")) not in ("0", "None"):
                raise RuntimeError(f"Bitunix code={payload.get('code')} msg={payload.get('msg')}")
            return payload.get("data") or []
        except Exception as exc:
            last = exc
            time.sleep(min(2 ** attempt, 12))
    raise RuntimeError(f"Fallo GET {url}: {last}")

def fetch_universe():
    pairs = get_json("/api/v1/futures/market/trading_pairs")
    tickers = get_json("/api/v1/futures/market/tickers")
    ticker_map = {x.get("symbol"): x for x in tickers if x.get("symbol")}
    out = []
    for p in pairs:
        symbol = p.get("symbol", "")
        if not symbol.endswith("USDT"):
            continue
        if p.get("quote") not in (None, "", "USDT"):
            continue
        if p.get("symbolStatus") not in (None, "", "OPEN"):
            continue
        t = ticker_map.get(symbol, {})
        try:
            qv = float(t.get("quoteVol") or 0)
        except Exception:
            qv = 0.0
        out.append({
            "symbol": symbol,
            "base": p.get("base", ""),
            "quoteVol24h_usdt": qv,
            "launchTime_ms": p.get("launchTime", ""),
            "symbolStatus": p.get("symbolStatus", "")
        })
    return sorted(out, key=lambda x: x["quoteVol24h_usdt"], reverse=True)

def fetch_klines(symbol, days, pause):
    target_ms = int(time.time() * 1000) - days * 24 * 60 * 60 * 1000
    end_ms = (int(time.time() * 1000) // INTERVAL_MS) * INTERVAL_MS
    rows = []
    pages = 0
    while end_ms > target_ms:
        data = get_json("/api/v1/futures/market/kline", {
            "symbol": symbol, "interval": "15m", "endTime": end_ms, "limit": 200
        })
        pages += 1
        if not data:
            break
        batch = []
        for x in data:
            try:
                batch.append({
                    "time": int(x["time"]),
                    "open": float(x["open"]),
                    "high": float(x["high"]),
                    "low": float(x["low"]),
                    "close": float(x["close"]),
                    "quoteVol": float(x.get("quoteVol") or 0),
                    "baseVol": float(x.get("baseVol") or 0),
                })
            except Exception:
                continue
        if not batch:
            break
        rows.extend(batch)
        oldest = min(x["time"] for x in batch)
        if oldest >= end_ms:
            break
        end_ms = oldest
        if len(batch) < 2:
            break
        time.sleep(pause)
    if not rows:
        return pd.DataFrame(), pages
    df = pd.DataFrame(rows).drop_duplicates("time").sort_values("time").reset_index(drop=True)
    df = df[df["time"] >= target_ms].reset_index(drop=True)
    return df, pages

def safe_div(a, b):
    return float(a / b) if b and np.isfinite(b) else np.nan

def features_at(df, i):
    row = df.iloc[i]
    close = row.close
    out = {}
    # Caracteristicas calculadas exclusivamente con pasado y vela actual cerrada.
    for bars, label in [(4, "1h"), (16, "4h"), (48, "12h"), (96, "24h")]:
        w = df.iloc[max(0, i-bars+1):i+1]
        if len(w) < min(bars, 4):
            continue
        hi, lo = w.high.max(), w.low.min()
        out[f"range_{label}_pct"] = safe_div(hi-lo, close) * 100
        out[f"return_{label}_pct"] = (close / w.open.iloc[0] - 1) * 100 if w.open.iloc[0] else np.nan
        out[f"quotevol_{label}"] = w.quoteVol.sum()
        out[f"avg_quotevol_{label}"] = w.quoteVol.mean()
    # Volumen relativo contra las 20 velas anteriores, excluyendo vela actual.
    prev = df.iloc[max(0, i-20):i]
    out["vol_ratio_20"] = safe_div(row.quoteVol, prev.quoteVol.median()) if len(prev) >= 5 else np.nan
    # ATR y compresion: rango verdadero medio reciente contra ventana anterior.
    tr = pd.concat([
        (df.high - df.low),
        (df.high - df.close.shift(1)).abs(),
        (df.low - df.close.shift(1)).abs()
    ], axis=1).max(axis=1)
    atr = tr.iloc[max(0, i-13):i+1].mean()
    atr_base = tr.iloc[max(0, i-53):max(0, i-13)].mean()
    out["atr14_pct"] = safe_div(atr, close) * 100
    out["atr_compression_ratio"] = safe_div(atr, atr_base)
    # Calidad de la vela actual.
    candle_range = row.high - row.low
    body = abs(row.close - row.open)
    out["body_fraction"] = safe_div(body, candle_range)
    out["close_position"] = safe_div(row.close-row.low, candle_range)
    out["upper_wick_fraction"] = safe_div(row.high-max(row.open,row.close), candle_range)
    out["lower_wick_fraction"] = safe_div(min(row.open,row.close)-row.low, candle_range)
    # Estabilidad de rango y pruebas aproximadas de extremos en 24h.
    w24 = df.iloc[max(0, i-95):i+1]
    tol = max(close * 0.002, 1e-12)
    out["near_24h_high_touches"] = int((abs(w24.high - w24.high.max()) <= tol).sum())
    out["near_24h_low_touches"] = int((abs(w24.low - w24.low.min()) <= tol).sum())
    # Volumen tendencial: ultimas 4 velas frente a las 16 anteriores.
    recent = df.quoteVol.iloc[max(0, i-3):i+1].mean()
    older = df.quoteVol.iloc[max(0, i-19):max(0, i-3)].mean()
    out["volume_recent_vs_prior"] = safe_div(recent, older)
    return out

def detect_events(symbol, df, min_history_bars, horizons, thresholds):
    events = []
    n = len(df)
    if n < min_history_bars + max(horizons):
        return events
    # Las etiquetas usan futuro para encontrar eventos; features_at usa solo pasado.
    for horizon in horizons:
        for direction in ("LONG", "SHORT"):
            last_kept = -10**9
            for i in range(min_history_bars-1, n-horizon):
                entry_ref = float(df.close.iloc[i])
                future = df.iloc[i+1:i+1+horizon]
                if direction == "LONG":
                    excursion = (float(future.high.max()) / entry_ref - 1) * 100
                else:
                    excursion = (entry_ref / float(future.low.min()) - 1) * 100 if float(future.low.min()) > 0 else 0
                matched = [th for th in thresholds if excursion >= th]
                if not matched:
                    continue
                # Desduplicar ventanas solapadas del mismo lado/horizonte:
                # conservar la primera oportunidad detectada en cada episodio.
                if i - last_kept <= horizon:
                    continue
                last_kept = i
                feats = features_at(df, i)
                ev = {
                    "symbol": symbol,
                    "direction": direction,
                    "horizon_bars_15m": horizon,
                    "horizon_hours": horizon * 0.25,
                    "candidate_time_utc": utc(int(df.time.iloc[i])),
                    "candidate_time_ms": int(df.time.iloc[i]),
                    "reference_close": entry_ref,
                    "max_forward_excursion_pct": round(excursion, 6),
                    "thresholds_reached_pct": ",".join(str(x) for x in matched),
                    "future_extreme_price": float(future.high.max() if direction == "LONG" else future.low.min()),
                    "future_extreme_time_utc": utc(int(future.loc[future.high.idxmax() if direction == "LONG" else future.low.idxmin(), "time"])),
                }
                ev.update(feats)
                events.append(ev)
    return events

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--min-quote-vol", type=float, default=0,
                    help="Filtro opcional de volumen 24h USDT. 0 incluye todos los contratos OPEN.")
    ap.add_argument("--pause", type=float, default=0.13)
    ap.add_argument("--max-symbols", type=int, default=0, help="0 = todos")
    ap.add_argument("--outdir", default="investigacion_expansiones")
    ap.add_argument("--min-history-bars", type=int, default=96)
    args = ap.parse_args()
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    print("INVESTIGACION BITUNIX — FASE 1: CATALOGO DE EXPANSIONES")
    print("Temporalidad: 15m | Solo contratos perpetuos USDT OPEN")
    print("Etiquetas: movimientos futuros >= 5%, 10%, 20%, 30%")
    print("Las caracteristicas previas NO usan velas futuras.")
    print("No envia Telegram, no opera y no modifica V7.")
    universe = fetch_universe()
    universe = [x for x in universe if x["quoteVol24h_usdt"] >= args.min_quote_vol]
    if args.max_symbols > 0:
        universe = universe[:args.max_symbols]
    pd.DataFrame(universe).to_csv(outdir / "universo_contratos.csv", index=False)
    print(f"Contratos incluidos: {len(universe)}")
    all_events, coverage, errors = [], [], []
    total = len(universe)
    for num, item in enumerate(universe, 1):
        symbol = item["symbol"]
        try:
            df, pages = fetch_klines(symbol, args.days, args.pause)
            if len(df):
                events = detect_events(symbol, df, args.min_history_bars, [4, 16], [5, 10, 20, 30])
                all_events.extend(events)
                coverage.append({
                    "symbol": symbol, "candles_15m": len(df), "pages": pages,
                    "first_utc": utc(int(df.time.iloc[0])),
                    "last_utc": utc(int(df.time.iloc[-1])),
                    "quoteVol24h_usdt": item["quoteVol24h_usdt"]
                })
            else:
                coverage.append({"symbol": symbol, "candles_15m": 0, "pages": pages,
                                 "first_utc": "", "last_utc": "",
                                 "quoteVol24h_usdt": item["quoteVol24h_usdt"]})
        except Exception as exc:
            errors.append({"symbol": symbol, "error": str(exc)})
        if num % 10 == 0 or num == total:
            print(f"[{num}/{total}] {symbol} | eventos acumulados: {len(all_events)}")
        time.sleep(args.pause)

    pd.DataFrame(all_events).to_csv(outdir / "expansiones_detectadas.csv", index=False)
    pd.DataFrame(coverage).to_csv(outdir / "cobertura_historica.csv", index=False)
    pd.DataFrame(errors).to_csv(outdir / "errores_descarga.csv", index=False)
    # Resumen de conteos por simbolo, direccion y horizonte.
    if all_events:
        evdf = pd.DataFrame(all_events)
        summary = (evdf.groupby(["symbol", "direction", "horizon_hours"], dropna=False)
                   .agg(events=("candidate_time_ms", "count"),
                        median_excursion_pct=("max_forward_excursion_pct", "median"),
                        max_excursion_pct=("max_forward_excursion_pct", "max"))
                   .reset_index())
        summary.to_csv(outdir / "resumen_expansiones.csv", index=False)
    else:
        pd.DataFrame(columns=["symbol","direction","horizon_hours","events",
                              "median_excursion_pct","max_excursion_pct"]).to_csv(
                                  outdir / "resumen_expansiones.csv", index=False)
    with open(outdir / "LEEME.txt", "w", encoding="utf-8") as f:
        f.write(
            "FASE 1 — CATALOGO DE EXPANSIONES BITUNIX\n"
            f"Ventana solicitada: {args.days} dias\n"
            f"Contratos incluidos: {len(universe)}\n"
            f"Eventos candidatos: {len(all_events)}\n"
            "Archivos: expansiones_detectadas.csv, resumen_expansiones.csv, "
            "cobertura_historica.csv, universo_contratos.csv, errores_descarga.csv\n\n"
            "IMPORTANTE: las expansiones se identifican mirando el recorrido futuro "
            "para crear etiquetas de investigacion. Las columnas de caracteristicas "
            "se calculan solo con datos disponibles hasta candidate_time_utc. "
            "Esto NO es una señal en vivo ni un backtest de rentabilidad. "
            "El siguiente paso será comparar estos eventos con ventanas sin expansión "
            "y descargar velas 1m alrededor de los eventos seleccionados.\n"
        )
    print(f"FINALIZADO. Eventos: {len(all_events)} | Errores: {len(errors)}")
    print(f"Resultados: {outdir}")

if __name__ == "__main__":
    main()

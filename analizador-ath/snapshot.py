#!/usr/bin/env python3
"""Bitunix-first market structure analyzer. Public data only; never places orders."""
import argparse
import json
import math
import statistics
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE_URL = "https://fapi.bitunix.com"
UA = "SurtidoGo-ATH-Analyzer/3.0"
INTERVAL_MS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
LIMIT = 200


class DataError(RuntimeError):
    pass


def get_json(path, params):
    url = BASE_URL + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or str(payload.get("code")) != "0":
        raise DataError("Bitunix API respondió con error: " + str(payload)[:300])
    return payload.get("data")


def fetch_klines(symbol, interval, days):
    """Paginate backwards with Bitunix's exclusive endTime until the window is covered
    or the exchange confirms there are no older candles (new listing / limited history).
    A short page is NOT treated as end-of-history: always try the next older page.
    """
    step = INTERVAL_MS[interval]
    wanted = max(1, math.ceil(days * 86_400_000 / step))
    now_ms = int(time.time() * 1000)
    cutoff = now_ms - days * 86_400_000
    end = (now_ms // step) * step
    rows = {}
    # Bound requests even when the exchange repeatedly returns tiny pages.
    # Short pages are still followed, but a pathological API response must not
    # turn a 7-day scan into hundreds of sequential requests. Coverage checks
    # below will mark an incomplete window rather than pretending it is complete.
    max_pages = min(20, max(6, math.ceil(wanted / LIMIT) * 2 + 4))

    for _ in range(max_pages):
        remaining = wanted - len(rows)
        if remaining <= 0:
            break
        batch_limit = min(LIMIT, remaining)
        data = get_json("/api/v1/futures/market/kline", {
            "symbol": symbol, "interval": interval, "endTime": end,
            "limit": batch_limit, "type": "LAST_PRICE"
        })
        if not isinstance(data, list) or not data:
            break

        parsed = []
        for item in data:
            try:
                candle = {
                    "time": int(item["time"]),
                    "open": float(item["open"]), "high": float(item["high"]),
                    "low": float(item["low"]), "close": float(item["close"]),
                    "base_volume": float(item.get("baseVol", 0) or 0),
                    "quote_volume": float(item.get("quoteVol", 0) or 0),
                }
                prices = [candle[k] for k in ("open", "high", "low", "close")]
                if (not all(math.isfinite(x) and x > 0 for x in prices) or
                    not math.isfinite(candle["base_volume"]) or candle["base_volume"] < 0 or
                    not math.isfinite(candle["quote_volume"]) or candle["quote_volume"] < 0 or
                    candle["high"] < max(candle["open"], candle["close"], candle["low"]) or
                    candle["low"] > min(candle["open"], candle["close"], candle["high"])):
                    continue
                parsed.append(candle)
            except (KeyError, TypeError, ValueError):
                continue
        if not parsed:
            break

        before = len(rows)
        for candle in parsed:
            rows[candle["time"]] = candle
        oldest = min(c["time"] for c in parsed)

        # Bitunix documents endTime as exclusive. If it does not move backwards,
        # stop rather than repeatedly downloading the same page.
        if oldest >= end or len(rows) == before:
            break
        if oldest <= cutoff:
            break
        end = oldest
        time.sleep(0.12)

    candles = sorted(rows.values(), key=lambda c: c["time"])
    now = int(time.time() * 1000)
    # The API returns closed candles; also reject malformed/future rows locally.
    candles = [c for c in candles if c["time"] + step <= now and c["time"] >= cutoff]
    if len(candles) < min(8, wanted):
        raise DataError(f"Histórico insuficiente {interval}: {len(candles)} velas")
    return candles


def sma(values, period):
    return sum(values[-period:]) / period if len(values) >= period else None


def ema_series(values, period):
    if len(values) < period:
        return [None] * len(values)
    result = [None] * len(values)
    alpha = 2 / (period + 1)
    result[period - 1] = sum(values[:period]) / period
    for i in range(period, len(values)):
        result[i] = values[i] * alpha + result[i - 1] * (1 - alpha)
    return result


def macd_summary(values, fast_period=12, slow_period=26, signal_period=9):
    fast = ema_series(values, fast_period)
    slow = ema_series(values, slow_period)
    line = [f - s if f is not None and s is not None else None for f, s in zip(fast, slow)]
    valid_line = [x for x in line if x is not None]
    signal = ema_series(valid_line, signal_period)
    valid_signal = [x for x in signal if x is not None]
    if len(valid_signal) < 2:
        return {"state": "INSUFFICIENT_DATA", "line": None, "signal": None,
                "histogram": None, "histogram_change": None}
    histogram = valid_line[-1] - valid_signal[-1]
    previous_histogram = valid_line[-2] - valid_signal[-2]
    line_value, signal_value = valid_line[-1], valid_signal[-1]
    state = "BULLISH" if line_value > 0 else "BEARISH" if line_value < 0 else "NEUTRAL"
    signal_state = "BULLISH" if line_value > signal_value else "BEARISH" if line_value < signal_value else "NEUTRAL"
    if line_value > 0:
        momentum = "BULLISH_MOMENTUM_STRENGTHENING" if histogram > previous_histogram else "BULLISH_MOMENTUM_COOLING"
    elif line_value < 0:
        momentum = "BEARISH_MOMENTUM_STRENGTHENING" if histogram < previous_histogram else "BEARISH_MOMENTUM_COOLING"
    else:
        momentum = "NEUTRAL"
    return {
        "state": state,
        "signal_state": signal_state,
        "line": round(line_value, 12),
        "signal": round(signal_value, 12),
        "histogram": round(histogram, 12),
        "histogram_change": round(histogram - previous_histogram, 12),
        "momentum": momentum,
        "parameters": {"fast": fast_period, "slow": slow_period, "signal": signal_period}
    }


def atr(candles, period=14):
    if len(candles) < period + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i - 1]
        trs.append(max(c["high"] - c["low"], abs(c["high"] - p["close"]), abs(c["low"] - p["close"])))
    return sum(trs[-period:]) / period


def pivots(candles, left=2, right=2):
    highs, lows = [], []
    for i in range(left, len(candles) - right):
        window = candles[i-left:i+right+1]
        c = candles[i]
        if c["high"] >= max(x["high"] for x in window):
            highs.append({"price": c["high"], "time": c["time"], "kind": "high"})
        if c["low"] <= min(x["low"] for x in window):
            lows.append({"price": c["low"], "time": c["time"], "kind": "low"})
    return highs, lows


def cluster_levels(points, tolerance_pct=0.0035):
    groups = []
    for point in sorted(points, key=lambda x: x["price"]):
        target = next((g for g in groups if abs(point["price"] - statistics.mean(g["prices"])) / max(statistics.mean(g["prices"]), 1e-12) <= tolerance_pct), None)
        if target is None:
            groups.append({"prices": [point["price"]], "touches": 1, "last_time": point["time"]})
        else:
            target["prices"].append(point["price"])
            target["touches"] += 1
            target["last_time"] = max(target["last_time"], point["time"])
    result = []
    for g in groups:
        result.append({
            "price": round(statistics.mean(g["prices"]), 12),
            "zone_low": round(min(g["prices"]), 12),
            "zone_high": round(max(g["prices"]), 12),
            "touches": g["touches"],
            "last_time": g["last_time"],
        })
    return result


def detect_order_blocks(candles):
    """Heuristic zones: last opposite candle before an outsized displacement."""
    vol = atr(candles, 14)
    if not vol or vol <= 0:
        return {"demand": [], "supply": []}
    demand, supply = [], []
    start = max(1, len(candles) - 80)
    for i in range(start, len(candles) - 1):
        c = candles[i]
        rng = c["high"] - c["low"]
        body = abs(c["close"] - c["open"])
        if rng < 1.35 * vol or body / max(rng, 1e-12) < 0.62:
            continue
        # The previous opposite candle becomes a candidate origin zone.
        prev = candles[i-1]
        if c["close"] > c["open"] and prev["close"] < prev["open"]:
            demand.append({"low": prev["low"], "high": max(prev["open"], prev["close"]),
                           "displacement_time": c["time"], "method": "last_bearish_candle_before_bullish_displacement"})
        elif c["close"] < c["open"] and prev["close"] > prev["open"]:
            supply.append({"low": min(prev["open"], prev["close"]), "high": prev["high"],
                           "displacement_time": c["time"], "method": "last_bullish_candle_before_bearish_displacement"})
    return {"demand": demand[-5:], "supply": supply[-5:]}


def structure(candles, reference_price=None):
    highs, lows = pivots(candles)
    last_closed_price = candles[-1]["close"]
    price = float(reference_price) if reference_price is not None else last_closed_price
    tolerance = max(0.0035, (atr(candles) or price * 0.01) / price * 0.35)
    supports = [x for x in cluster_levels(lows, tolerance) if x["price"] < price]
    resistances = [x for x in cluster_levels(highs, tolerance) if x["price"] > price]
    supports.sort(key=lambda x: (abs(price-x["price"]), -x["touches"]))
    resistances.sort(key=lambda x: (abs(x["price"]-price), -x["touches"]))
    recent = candles[-min(20, len(candles)):]
    return {
        "last_price": price,
        "last_closed_candle_close": last_closed_price,
        "live_vs_last_close_pct": round((price / last_closed_price - 1) * 100, 4) if last_closed_price else None,
        "price_reference": "LIVE_TICKER" if reference_price is not None else "LAST_CLOSED_CANDLE",
        "window_high": max(c["high"] for c in candles),
        "window_low": min(c["low"] for c in candles),
        "supports": supports[:6],
        "resistances": resistances[:6],
        "pivot_highs": highs[-8:],
        "pivot_lows": lows[-8:],
        "order_blocks": detect_order_blocks(candles),
        "liquidity_pools": {"equal_highs": [x for x in cluster_levels(highs, tolerance) if x["touches"] >= 2][-5:],
                            "equal_lows": [x for x in cluster_levels(lows, tolerance) if x["touches"] >= 2][-5:]},
        "atr": atr(candles),
        "range_pct_recent": (max(c["high"] for c in recent) / min(c["low"] for c in recent) - 1) * 100,
    }


def missing_interval_times(candles, interval, limit=100):
    step = INTERVAL_MS[interval]
    missing = []
    for previous, current in zip(candles, candles[1:]):
        count = max(0, (current["time"] - previous["time"]) // step - 1)
        for offset in range(1, count + 1):
            missing.append(datetime.fromtimestamp(
                (previous["time"] + step * offset) / 1000, timezone.utc
            ).isoformat())
            if len(missing) >= limit:
                return missing
    return missing


def count_recent_gaps(candles, interval, lookback_bars):
    """Count missing bars inside the most recent lookback window."""
    recent = candles[-max(2, lookback_bars):]
    step = INTERVAL_MS[interval]
    return sum(max(0, (recent[i]["time"] - recent[i-1]["time"]) // step - 1)
               for i in range(1, len(recent)))


def apply_recent_gap_guard(plan, recent_gap_counts):
    if any(recent_gap_counts.values()):
        plan["decision"] = "WAIT"
        plan["actionability"] = "BLOCKED_RECENT_DATA_GAPS"
        plan["entry_zone"] = None
        plan["stop_loss_reference"] = None
        plan["take_profit_1"] = None
        plan["take_profit_2"] = None
        plan["invalidation"] = None
        plan["reason"] = "Hay huecos en velas recientes de 15m/1h/4h; no publicar un plan operativo hasta recuperar continuidad."
    return plan


def _median(values):
    clean = [float(v) for v in values if math.isfinite(float(v)) and float(v) >= 0]
    return statistics.median(clean) if clean else 0.0


def _candle_volume_metrics(candle, previous_close=None, volume_baseline=0.0, atr_value=None):
    high, low = candle["high"], candle["low"]
    open_price, close = candle["open"], candle["close"]
    span = max(high - low, 1e-12)
    body = abs(close - open_price)
    clv = ((close - low) - (high - close)) / span
    quote_volume = max(0.0, candle.get("quote_volume", 0.0))
    rvol = quote_volume / volume_baseline if volume_baseline > 0 else None
    range_atr = span / atr_value if atr_value and atr_value > 0 else None
    return {
        "direction": "UP" if close > open_price else "DOWN" if close < open_price else "DOJI",
        "close_location_pct": round((clv + 1) * 50, 2),
        "clv": round(clv, 4),
        "body_to_range": round(body / span, 4),
        "upper_wick_pct": round((high - max(open_price, close)) / span * 100, 2),
        "lower_wick_pct": round((min(open_price, close) - low) / span * 100, 2),
        "quote_volume": quote_volume,
        "relative_volume": round(rvol, 4) if rvol is not None else None,
        "range_atr": round(range_atr, 4) if range_atr is not None else None,
        "close_change_pct": round((close / previous_close - 1) * 100, 4)
            if previous_close and previous_close > 0 else None,
    }


def volume_diagnostics(candles):
    """
    OHLCV volume context. Directional measures are candle-based proxies, never
    aggressor-side buy/sell volume, CVD, or institutional order flow.
    """
    minimum = 24
    if len(candles) < minimum:
        return {"status": "INSUFFICIENT_DATA", "method": "OHLCV_QUOTE_VOLUME"}

    recent = candles[-40:]
    quote_volumes = [max(0.0, float(c.get("quote_volume", 0) or 0)) for c in recent]
    if not any(v > 0 for v in quote_volumes):
        return {
            "status": "INVALID_VOLUME",
            "method": "OHLCV_QUOTE_VOLUME",
            "interpretation": "Bitunix no devolvió volumen cotizado útil; no evaluar señales de volumen."
        }

    # Baseline excludes the current candle to avoid self-inflating relative volume.
    baseline_values = quote_volumes[-21:-1]
    baseline_median = _median(baseline_values)
    baseline_mean = statistics.mean(baseline_values) if baseline_values else 0.0
    atr_value = atr(recent, 14)
    last = recent[-1]
    previous = recent[-2]
    last_metrics = _candle_volume_metrics(last, previous["close"], baseline_median, atr_value)

    metrics = []
    for i, candle in enumerate(recent):
        prior = recent[i - 1]["close"] if i else None
        local_baseline = _median([
            x["quote_volume"] for x in recent[max(0, i - 20):i]
        ])
        metrics.append(_candle_volume_metrics(candle, prior, local_baseline, atr_value))

    # Directional volume proxy: sign volume by candle close vs previous close.
    # It is not trade-side delta and must never be named buy/sell volume.
    signed = []
    for i, candle in enumerate(recent):
        if i == 0:
            signed.append(0.0)
        elif candle["close"] > recent[i - 1]["close"]:
            signed.append(candle["quote_volume"])
        elif candle["close"] < recent[i - 1]["close"]:
            signed.append(-candle["quote_volume"])
        else:
            signed.append(0.0)
    total_volume = sum(quote_volumes)
    obv_proxy = sum(signed)
    obv_proxy_pct = obv_proxy / total_volume * 100 if total_volume else 0.0

    # Chaikin Money Flow-style location-weighted volume proxy.
    cmf_window = recent[-20:]
    cmf_numerator = 0.0
    cmf_denominator = 0.0
    for candle in cmf_window:
        span = max(candle["high"] - candle["low"], 1e-12)
        multiplier = ((candle["close"] - candle["low"]) -
                      (candle["high"] - candle["close"])) / span
        vol = max(0.0, candle.get("quote_volume", 0.0))
        cmf_numerator += multiplier * vol
        cmf_denominator += vol
    cmf = cmf_numerator / cmf_denominator if cmf_denominator else 0.0

    last8 = recent[-8:]
    up_bar_volume = sum(c["quote_volume"] for i, c in enumerate(last8)
                        if c["close"] > c["open"])
    down_bar_volume = sum(c["quote_volume"] for i, c in enumerate(last8)
                          if c["close"] < c["open"])
    last8_total = up_bar_volume + down_bar_volume
    up_bar_share = up_bar_volume / last8_total if last8_total else None

    # Volume-spread interpretation: high effort with poor progress/rejection
    # is a warning of absorption/indecision, not proof of who absorbed it.
    rvol = last_metrics["relative_volume"]
    close_location = last_metrics["close_location_pct"]
    body_ratio = last_metrics["body_to_range"]
    range_atr = last_metrics["range_atr"]
    high_volume = rvol is not None and rvol >= 1.5
    if high_volume and last_metrics["direction"] == "UP" and close_location >= 70 and body_ratio >= 0.5:
        effort_result = "HIGH_VOLUME_BULLISH_PROGRESS"
    elif high_volume and last_metrics["direction"] == "DOWN" and close_location <= 30 and body_ratio >= 0.5:
        effort_result = "HIGH_VOLUME_BEARISH_PROGRESS"
    elif high_volume and close_location <= 40:
        effort_result = "HIGH_VOLUME_UPPER_REJECTION"
    elif high_volume and close_location >= 60 and last_metrics["direction"] == "DOWN":
        effort_result = "HIGH_VOLUME_LOWER_REJECTION"
    elif high_volume and (body_ratio < 0.3 or (range_atr is not None and range_atr < 0.65)):
        effort_result = "HIGH_VOLUME_LOW_PROGRESS"
    else:
        effort_result = "NO_EXTREME_EFFORT_RESULT"

    # Analyze a recent swing from the lowest low to highest high (or reverse).
    # This is deliberately labeled heuristic and only calls it a pullback if
    # price actually retraced after the impulse extreme.
    swing = {"status": "NO_CLEAR_SWING", "method": "RECENT_16_CANDLE_EXTREMES"}
    swing_rows = recent[-16:]
    low_i = min(range(len(swing_rows)), key=lambda i: swing_rows[i]["low"])
    high_i = max(range(len(swing_rows)), key=lambda i: swing_rows[i]["high"])
    if low_i < high_i:
        impulse_rows = swing_rows[low_i:high_i + 1]
        retrace_rows = swing_rows[high_i + 1:]
        impulse_move = (swing_rows[high_i]["high"] / max(swing_rows[low_i]["low"], 1e-12) - 1) * 100
        retraced = bool(retrace_rows and retrace_rows[-1]["close"] < swing_rows[high_i]["high"])
        direction = "LONG"
    elif high_i < low_i:
        impulse_rows = swing_rows[high_i:low_i + 1]
        retrace_rows = swing_rows[low_i + 1:]
        impulse_move = (swing_rows[low_i]["low"] / max(swing_rows[high_i]["high"], 1e-12) - 1) * 100
        retraced = bool(retrace_rows and retrace_rows[-1]["close"] > swing_rows[low_i]["low"])
        direction = "SHORT"
    else:
        impulse_rows, retrace_rows, impulse_move, retraced, direction = [], [], 0.0, False, "NONE"

    if len(impulse_rows) >= 3 and len(retrace_rows) >= 2 and retraced:
        impulse_volume = statistics.mean(c["quote_volume"] for c in impulse_rows)
        retrace_volume = statistics.mean(c["quote_volume"] for c in retrace_rows)
        ratio = retrace_volume / impulse_volume if impulse_volume > 0 else None
        swing = {
            "status": "PULLBACK_CANDIDATE",
            "direction": direction,
            "impulse_change_pct": round(impulse_move, 3),
            "impulse_candles": len(impulse_rows),
            "pullback_candles": len(retrace_rows),
            "impulse_avg_quote_volume": round(impulse_volume, 6),
            "pullback_avg_quote_volume": round(retrace_volume, 6),
            "pullback_to_impulse_volume_ratio": round(ratio, 4) if ratio is not None else None,
            "pullback_volume_contracting": bool(ratio is not None and ratio < 0.75),
            "interpretation": (
                "El retroceso tiene menor volumen medio que el impulso; posible pérdida de presión contraria, "
                "pero requiere defensa de nivel y confirmación de precio."
                if ratio is not None and ratio < 0.75 else
                "El retroceso no muestra contracción clara de volumen; no clasificarlo como saludable."
            )
        }

    # Detect a recent breakout, a lower-volume retest, and a separate confirmation.
    breakout_retest = {"status": "NO_RECENT_CONFIRMED_BREAKOUT"}
    n = len(candles)
    for i in range(max(20, n - 12), n - 1):
        prior_window = candles[i-20:i]
        if len(prior_window) < 20:
            continue
        level = max(c["high"] for c in prior_window)
        base = _median([c["quote_volume"] for c in candles[i-20:i]])
        breakout_rvol = candles[i]["quote_volume"] / base if base > 0 else 0.0
        breakout_span = max(candles[i]["high"] - candles[i]["low"], 1e-12)
        breakout_body = abs(candles[i]["close"] - candles[i]["open"]) / breakout_span
        breakout_clv = ((candles[i]["close"] - candles[i]["low"]) -
                        (candles[i]["high"] - candles[i]["close"])) / breakout_span
        if not (candles[i]["close"] > level and breakout_rvol >= 1.5 and
                breakout_body >= 0.45 and breakout_clv >= 0.30):
            continue
        retest_index = None
        for j in range(i + 1, min(i + 6, n - 1)):
            candidate = candles[j]
            if (candidate["low"] <= level * 1.005 and
                    candidate["close"] >= level * 0.995 and
                    candidate["quote_volume"] <= candles[i]["quote_volume"] * 0.85):
                retest_index = j
                break
        if retest_index is None:
            breakout_retest = {
                "status": "BREAKOUT_NO_RETEST_YET", "level": level,
                "breakout_time": candles[i]["time"],
                "breakout_relative_volume": round(breakout_rvol, 4)
            }
            continue
        retest_candle = candles[retest_index]
        confirmed = (
            candles[-1]["close"] > retest_candle["high"] and
            last_metrics["relative_volume"] is not None and
            last_metrics["relative_volume"] >= 1.2 and
            last_metrics["close_location_pct"] >= 65 and
            candles[-1]["close"] > candles[-1]["open"]
        )
        breakout_retest = {
            "status": "CONFIRMED" if confirmed else "RETEST_HELD_WAIT_CONFIRMATION",
            "level": level,
            "breakout_time": candles[i]["time"],
            "retest_time": retest_candle["time"],
            "breakout_relative_volume": round(breakout_rvol, 4),
            "retest_to_breakout_volume_ratio": round(
                retest_candle["quote_volume"] / max(candles[i]["quote_volume"], 1e-12), 4
            ),
            "confirmation_relative_volume": last_metrics["relative_volume"],
        }
    # A recovery is a candle-close condition, not a live-ticker condition.
    bullish_recovery = bool(
        last["close"] > last["open"] and
        last["close"] > previous["high"] and
        rvol is not None and rvol >= 1.2 and
        close_location >= 70 and body_ratio >= 0.45
    )
    bearish_recovery = bool(
        last["close"] < last["open"] and
        last["close"] < previous["low"] and
        rvol is not None and rvol >= 1.2 and
        close_location <= 30 and body_ratio >= 0.45
    )

    volume_state = "NEUTRAL"
    if cmf >= 0.15 and obv_proxy_pct >= 10:
        volume_state = "POSITIVE_PARTICIPATION_PROXY"
    elif cmf <= -0.15 and obv_proxy_pct <= -10:
        volume_state = "NEGATIVE_PARTICIPATION_PROXY"
    elif abs(cmf) < 0.05 and abs(obv_proxy_pct) < 5:
        volume_state = "BALANCED_OR_INDECISIVE"

    return {
        "status": "OK",
        "method": "BITUNIX_OHLCV_QUOTE_VOLUME",
        "baseline": {
            "lookback_candles": len(baseline_values),
            "quote_volume_median": round(baseline_median, 6),
            "quote_volume_mean": round(baseline_mean, 6),
            "relative_volume_reference": "current closed candle / median of prior 20 closed candles"
        },
        "latest_candle": last_metrics,
        "volume_state_proxy": volume_state,
        "obv_directional_proxy_pct": round(obv_proxy_pct, 3),
        "cmf20_proxy": round(cmf, 4),
        "last_8_candles_up_bar_volume_share": round(up_bar_share, 4) if up_bar_share is not None else None,
        "last_8_candles_up_bar_quote_volume": round(up_bar_volume, 6),
        "last_8_candles_down_bar_quote_volume": round(down_bar_volume, 6),
        "effort_vs_result": effort_result,
        "swing_volume_analysis": swing,
        "breakout_retest": breakout_retest,
        "bullish_recovery_confirmed": bullish_recovery,
        "bearish_recovery_confirmed": bearish_recovery,
        "recent_relative_volume": [
            {"time": c["time"], "relative_volume": metrics[i]["relative_volume"],
             "direction": metrics[i]["direction"], "close_location_pct": metrics[i]["close_location_pct"]}
            for i, c in enumerate(recent[-5:], start=len(recent)-5)
        ],
        "limitations": [
            "El volumen cotizado mide actividad negociada, no compras netas.",
            "OBV/CMF y volumen por color de vela son proxies OHLCV; no son CVD ni delta agresor.",
            "Volumen alto con poco avance puede sugerir absorción o indecisión, pero no identifica al participante.",
            "Los umbrales son filtros heurísticos, no probabilidades ni una ventaja estadística demostrada."
        ],
    }

def moving_average_cross_status(candles, fast_period=20, slow_period=50, recent_bars=5, near_pct=1.5):
    closes = [float(c['close']) for c in candles]
    if len(closes) < slow_period + 1:
        return {'status':'INSUFFICIENT_DATA','direction':None,'distance_pct':None,'bars_since_cross':None,'recent_cross':False,'near_cross':False}
    fast_values, slow_values = [], []
    for end in range(slow_period, len(closes) + 1):
        fast_values.append(sum(closes[end-fast_period:end]) / fast_period)
        slow_values.append(sum(closes[end-slow_period:end]) / slow_period)
    gaps = [(f / s - 1) * 100 for f, s in zip(fast_values, slow_values)]
    cross_index, cross_direction = None, None
    for i in range(1, len(gaps)):
        if gaps[i-1] <= 0 < gaps[i]: cross_index, cross_direction = i, 'BULLISH'
        elif gaps[i-1] >= 0 > gaps[i]: cross_index, cross_direction = i, 'BEARISH'
    bars_since = len(gaps) - 1 - cross_index if cross_index is not None else None
    recent = bars_since is not None and bars_since <= recent_bars
    prior_gap = gaps[-4] if len(gaps) >= 4 else gaps[0]
    narrowing = abs(gaps[-1]) < abs(prior_gap)
    rising = len(fast_values) >= 4 and fast_values[-1] > fast_values[-4]
    falling = len(fast_values) >= 4 and fast_values[-1] < fast_values[-4]
    near_bull = gaps[-1] <= 0 and abs(gaps[-1]) <= near_pct and narrowing and rising
    near_bear = gaps[-1] >= 0 and abs(gaps[-1]) <= near_pct and narrowing and falling
    if recent and cross_direction == 'BULLISH': status, direction = 'RECENT_BULLISH_CROSS', 'BULLISH'
    elif recent and cross_direction == 'BEARISH': status, direction = 'RECENT_BEARISH_CROSS', 'BEARISH'
    elif near_bull: status, direction = 'APPROACHING_BULLISH_CROSS', 'BULLISH'
    elif near_bear: status, direction = 'APPROACHING_BEARISH_CROSS', 'BEARISH'
    elif gaps[-1] > 0: status, direction = 'BULLISH_CROSS_ESTABLISHED', 'BULLISH'
    else: status, direction = 'NO_RECENT_CROSS', 'NEUTRAL'
    return {'status':status,'direction':direction,'fast_period':fast_period,'slow_period':slow_period,
            'fast_sma':fast_values[-1],'slow_sma':slow_values[-1],'distance_pct':round(gaps[-1],4),
            'bars_since_cross':bars_since,'recent_cross':bool(recent),'near_cross':bool(near_bull or near_bear),
            'recent_window_bars':recent_bars,'near_threshold_pct':near_pct,'gap_narrowing':narrowing,
            'fast_average_slope_direction':'UP' if rising else 'DOWN' if falling else 'FLAT',
            'method':'SMA20/SMA50 on closed candles; near-cross requires <=1.5% gap, narrowing gap and directional fast-SMA slope. Heuristic, not a forecast.'}

def trend_state(candles):
    closes = [c["close"] for c in candles]
    fast, slow = sma(closes, 20), sma(closes, 50)
    macd = macd_summary(closes)
    cross = moving_average_cross_status(candles)
    if fast is None or slow is None:
        return {"state": "INSUFFICIENT_DATA", "sma20": fast, "sma50": slow, "macd": macd,
                "macd_state": macd["state"], "moving_average_cross": cross}
    state = "BULLISH" if closes[-1] > fast > slow else "BEARISH" if closes[-1] < fast < slow else "MIXED"
    fast_prev = sma(closes[:-5], 20) if len(closes) > 24 else None
    slow_prev = sma(closes[:-10], 50) if len(closes) > 59 else None
    fast_slope = ((fast / fast_prev) - 1) * 100 if fast_prev else None
    slow_slope = ((slow / slow_prev) - 1) * 100 if slow_prev else None
    return {
        "state": state, "sma20": fast, "sma50": slow, "last_close": closes[-1],
        "price_vs_sma20_pct": round((closes[-1] / fast - 1) * 100, 3) if fast else None,
        "sma20_slope_pct_5_bars": round(fast_slope, 3) if fast_slope is not None else None,
        "sma50_slope_pct_10_bars": round(slow_slope, 3) if slow_slope is not None else None,
        "macd": macd, "macd_state": macd["state"],
        "macd_signal_state": macd.get("signal_state", "INSUFFICIENT_DATA"),
        "moving_average_cross": cross
    }


def make_plan(structures, trends, vol, vol_1h=None, vol_4h=None, funding=None, live_price=None):
    s1, s15 = structures["1h"], structures["15m"]
    price = s15["last_price"]
    nearest_support = s1["supports"][0] if s1["supports"] else None
    nearest_resistance = s1["resistances"][0] if s1["resistances"] else None
    directional_aligned = (
        trends["1d"]["state"] == "BULLISH" and trends["4h"]["state"] == "BULLISH" and
        trends["1d"].get("macd_state") == "BULLISH" and
        trends["4h"].get("macd_state") == "BULLISH" and
        trends["1d"].get("macd_signal_state") == "BULLISH" and
        trends["4h"].get("macd_signal_state") == "BULLISH"
    )
    # Extension must be measured from the same current ticker price across
    # timeframes, not each timeframe's older last candle close. This avoids
    # stale 4H closes falsely classifying a retraced price as severely extended.
    try:
        extension_reference_price = float(live_price) if live_price is not None else float(price)
        if not math.isfinite(extension_reference_price) or extension_reference_price <= 0:
            extension_reference_price = float(price)
    except (TypeError, ValueError):
        extension_reference_price = float(price)
    daily_sma20 = trends["1d"].get("sma20")
    four_hour_sma20 = trends["4h"].get("sma20")
    daily_extension_pct = (
        round((extension_reference_price / daily_sma20 - 1) * 100, 3)
        if daily_sma20 and daily_sma20 > 0 else (
            trends["1d"].get("price_vs_sma20_pct") if live_price is None else None
        )
    )
    four_hour_extension_pct = (
        round((extension_reference_price / four_hour_sma20 - 1) * 100, 3)
        if four_hour_sma20 and four_hour_sma20 > 0 else (
            trends["4h"].get("price_vs_sma20_pct") if live_price is None else None
        )
    )
    # Separate a normal/extended trend from a truly stretched move.
    # A moderate distance from 4H SMA20 is a watch condition, not an automatic block:
    # strong trends can remain above the average while building a healthy pullback.
    is_overextended = (
        (daily_extension_pct is not None and daily_extension_pct > 25) or
        (four_hour_extension_pct is not None and four_hour_extension_pct > 15)
    )
    extension_watch = (
        (daily_extension_pct is not None and daily_extension_pct > 15) or
        (four_hour_extension_pct is not None and four_hour_extension_pct > 8)
    )
    swing = vol.get("swing_volume_analysis", {})
    pullback_contracting = (
        swing.get("status") == "PULLBACK_CANDIDATE" and
        swing.get("direction") == "LONG" and
        swing.get("pullback_volume_contracting") is True
    )
    recovery_confirmed = vol.get("bullish_recovery_confirmed") is True
    breakout_retest_confirmed = vol.get("breakout_retest", {}).get("status") == "CONFIRMED"
    vol_1h = vol_1h or {}
    vol_4h = vol_4h or {}
    funding = funding or {}
    try:
        funding_rate = float(funding.get("current_funding_rate"))
        if not math.isfinite(funding_rate):
            funding_rate = None
    except (TypeError, ValueError):
        funding_rate = None
    high_positive_funding = funding_rate is not None and funding_rate >= 0.001
    higher_tf_volume_state = vol_1h.get("volume_state_proxy", "UNAVAILABLE")
    four_hour_volume_state = vol_4h.get("volume_state_proxy", "UNAVAILABLE")
    higher_tf_volume_not_bearish = (
        higher_tf_volume_state != "NEGATIVE_PARTICIPATION_PROXY" and
        four_hour_volume_state != "NEGATIVE_PARTICIPATION_PROXY"
    )
    plan = {
        "bias": "LONG" if directional_aligned else "MIXED_OR_NO_LONG_BIAS",
        "funding_guard": {
            "current_funding_rate": funding_rate,
            "current_funding_rate_pct": round(funding_rate * 100, 5) if funding_rate is not None else None,
            "funding_interval_hours": funding.get("funding_interval_hours"),
            "positioning_proxy": funding.get("positioning_proxy"),
            "high_positive_funding_blocks_long": high_positive_funding,
            "threshold_pct_per_interval": 0.1,
            "method": "High positive funding is a crowding/cost warning, not a standalone directional signal."
        },
        "extension_guard": {
            "is_overextended": is_overextended,
            "daily_price_vs_sma20_pct": daily_extension_pct,
            "daily_limit_pct": 25,
            "four_hour_price_vs_sma20_pct": four_hour_extension_pct,
            "four_hour_limit_pct": 15,
            "watch_only": extension_watch and not is_overextended,
            "watch_daily_limit_pct": 15,
            "watch_four_hour_limit_pct": 8,
            "reference_price": extension_reference_price,
            "reference_price_source": "LIVE_TICKER_OR_15M_LIVE_REFERENCE",
            "daily_sma20": daily_sma20,
            "four_hour_sma20": four_hour_sma20,
            "method": "Current ticker reference price compared with each timeframe SMA20; do not use stale timeframe candle closes for extension. Severe extension blocks chasing; moderate extension is a caution only."
        },
        "decision": "WAIT",
        "actionability": "NOT_ACTIONABLE_WAITING_FOR_CONFIRMATION",
        "entry_zone_role": "CONDITIONAL_REFERENCE_NOT_AN_ENTRY",
        "entry_zone": None, "stop_loss_reference": None, "take_profit_1": None,
        "take_profit_2": None, "invalidation": None,
        "conditions": [
            "Primero debe existir un impulso alcista identificable y un retroceso real; no comparar tramos arbitrarios.",
            "El retroceso debe mostrar volumen cotizado decreciente frente al impulso, sin tomarlo como señal suficiente.",
            "El soporte debe ser probado y defendido; exigir cierre 15m de recuperación con volumen relativo y avance de precio.",
            "No aceptar presión vendedora dominante en los proxies de volumen 1H o 4H.",
            "Para ruptura: exigir cierre por encima de resistencia con volumen relativo; preferir retest y confirmación, no perseguir la vela.",
            "Exigir estructura y MACD 1D/4H alineados; el MACD no es una señal autónoma.",
            "La extensión moderada (>15% sobre SMA20 diaria o >8% sobre SMA20 4H) es advertencia, no bloqueo automático; solo bloquear extensión severa (>25% diaria o >15% 4H), y aun así esperar retroceso.",
            "Evitar LONG si funding positivo supera 0.1% por liquidación: indica coste/crowding alto; revisar antes de mantener durante el settlement.",
            "No entrar si 1D/4H pierden alineación, la zona se invalida o el precio queda extendido."
        ],
        "volume_evidence": {
            "pullback_volume_contracting": pullback_contracting,
            "bullish_recovery_confirmed": recovery_confirmed,
            "breakout_retest_confirmed": breakout_retest_confirmed,
            "volume_state_proxy": vol.get("volume_state_proxy"),
            "effort_vs_result": vol.get("effort_vs_result"),
            "1h_volume_state_proxy": higher_tf_volume_state,
            "4h_volume_state_proxy": four_hour_volume_state,
            "higher_timeframe_volume_not_bearish": higher_tf_volume_not_bearish,
        },
        "reason": "No hay confirmación suficiente para recomendar entrada inmediata."
    }
    if not directional_aligned:
        plan["reason"] = "1D/4H no tienen estructura y MACD simultáneamente alcistas; no proponer compra por defecto."
        return plan
    if is_overextended:
        plan["decision"] = "WAIT_PULLBACK"
        plan["actionability"] = "NOT_ACTIONABLE_OVEREXTENDED_WAITING_FOR_PULLBACK"
        plan["reason"] = "Extensión severa respecto a SMA20 diaria/4H; esperar retroceso y nueva confirmación, no perseguir."
        return plan
    if high_positive_funding:
        plan["decision"] = "WAIT"
        plan["actionability"] = "NOT_ACTIONABLE_HIGH_POSITIVE_FUNDING"
        plan["reason"] = "Funding positivo extremo: los largos pagan y el posicionamiento puede estar congestionado; esperar normalización o evaluar el coste antes del settlement."
        return plan
    if not nearest_support:
        plan["reason"] = "No se identificó soporte 1H cercano con pivotes suficientes."
        return plan

    low, high = nearest_support["zone_low"], nearest_support["zone_high"]
    plan["entry_zone"] = {
        "low": low, "high": high,
        "basis": "zona de soporte 1H; solo candidata si hay retest defendido y confirmación 15m"
    }
    atr15 = s15["atr"] or price * 0.01
    plan["stop_loss_reference"] = round(low - 0.35 * atr15, 12)
    if nearest_resistance:
        plan["take_profit_1"] = nearest_resistance["zone_low"]
        further = [r for r in s1["resistances"][1:] if r["price"] > nearest_resistance["price"]]
        if further:
            plan["take_profit_2"] = further[0]["zone_low"]
    plan["invalidation"] = f"Cierre 1h por debajo de {low:.12g} y pérdida de la zona de soporte."

    distance_to_support_pct = (price / high - 1) * 100 if high > 0 else float("inf")
    support_retest_held = vol.get("support_retest_held") is True
    if price < low:
        plan["decision"] = "WAIT"
        plan["reason"] = "El precio vivo está por debajo de la zona de soporte candidata; no tratarla como soporte defendido."
    elif distance_to_support_pct > 2.5 and not breakout_retest_confirmed:
        plan["decision"] = "WAIT_PULLBACK"
        plan["reason"] = "Precio separado más de 2.5% del soporte; esperar retest, no perseguir."
    elif (
        trends["1h"]["state"] == "BULLISH" and higher_tf_volume_not_bearish and
        ((pullback_contracting and support_retest_held and recovery_confirmed) or breakout_retest_confirmed)
    ):
        plan["decision"] = "SETUP_IN_REVIEW"
        plan["actionability"] = "MANUAL_REVIEW_REQUIRED_NOT_AN_ORDER"
        plan["reason"] = "Contexto 1D/4H/1H alineado, retroceso con volumen menor y soporte defendido; revisar ejecución manual y riesgo."
    else:
        plan["reason"] = "Hay zona de soporte, pero falta evidencia conjunta de retest defendido, recuperación compradora y/o volumen de retroceso contraído."
    return plan


def aggregate_trade_flow(trades, sample_seconds):
    buy_quote = 0.0
    sell_quote = 0.0
    valid = []
    for trade in trades:
        try:
            price = float(trade.get("p"))
            quantity = float(trade.get("v"))
            side = str(trade.get("s", "")).lower()
            if not (math.isfinite(price) and math.isfinite(quantity) and price > 0 and quantity > 0):
                continue
            if side not in ("buy", "sell"):
                continue
            quote_amount = price * quantity
            if side == "buy":
                buy_quote += quote_amount
            else:
                sell_quote += quote_amount
            valid.append(trade)
        except (AttributeError, TypeError, ValueError):
            continue
    total = buy_quote + sell_quote
    delta = buy_quote - sell_quote
    delta_pct = delta / total * 100 if total else None
    count = len(valid)
    if count >= 20:
        state = "BUY_SIDE_DOMINANT" if delta_pct >= 10 else "SELL_SIDE_DOMINANT" if delta_pct <= -10 else "BALANCED"
        status = "OK"
    elif count:
        state = "LOW_SAMPLE"
        status = "LOW_SAMPLE"
    else:
        state = "NO_TRADES_IN_SAMPLE"
        status = "NO_TRADES"
    return {
        "status": status,
        "venue": "Bitunix Futures",
        "channel": "public trade",
        "sample_seconds_requested": sample_seconds,
        "trade_count": count,
        "buy_side_quote_volume": round(buy_quote, 6),
        "sell_side_quote_volume": round(sell_quote, 6),
        "net_side_delta_quote": round(delta, 6),
        "net_side_delta_pct": round(delta_pct, 3) if delta_pct is not None else None,
        "buy_side_share_pct": round(buy_quote / total * 100, 3) if total else None,
        "side_balance": state,
        "first_trade_time": valid[0].get("t") if valid else None,
        "last_trade_time": valid[-1].get("t") if valid else None,
        "interpretation": (
            "Muestra corta con menos de 20 operaciones; no inferir presión dominante."
            if count < 20 else
            "Predominó el lado buy en esta muestra local de Bitunix."
            if state == "BUY_SIDE_DOMINANT" else
            "Predominó el lado sell en esta muestra local de Bitunix."
            if state == "SELL_SIDE_DOMINANT" else
            "Flujo buy/sell relativamente equilibrado en esta muestra local."
        ),
        "limitations": [
            "Es una muestra en directo de Bitunix, no histórico ni flujo agregado de todos los exchanges.",
            "El campo side se conserva como lado reportado por Bitunix; no se afirma que represente por sí solo todo el flujo agresor del mercado.",
            "No es CVD histórico y no debe usarse como señal autónoma de entrada."
        ]
    }


def optional_market_source(fn):
    try:
        return {"status": "OK", "data": fn()}
    except Exception as exc:
        return {"status": "UNAVAILABLE", "error": type(exc).__name__,
                "detail": str(exc)[:240]}


def parse_exchange_time_ms(value):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000)
        except (TypeError, ValueError, OverflowError):
            return None


def funding_context(symbol, websocket_price=None, last_price=None):
    current_source = "SINGLE_SYMBOL_ENDPOINT"
    try:
        current_rows = get_json("/api/v1/futures/market/funding_rate", {"symbol": symbol})
    except Exception:
        current_rows = []
    current = next((x for x in current_rows if x.get("symbol") == symbol), None) if isinstance(current_rows, list) else None
    if current is None:
        current_source = "BATCH_ENDPOINT_FALLBACK"
        try:
            batch_rows = get_json("/api/v1/futures/market/funding_rate/batch", {})
            batch_rows = batch_rows if isinstance(batch_rows, list) else []
            current = next((x for x in batch_rows if x.get("symbol") == symbol), None)
        except Exception:
            current = None
    if current is None and websocket_price and websocket_price.get("fr") is not None:
        current_source = "PUBLIC_WEBSOCKET_PRICE_CHANNEL"
        current = {
            "symbol": symbol, "fundingRate": websocket_price.get("fr"),
            "markPrice": websocket_price.get("mp"), "indexPrice": websocket_price.get("ip"),
            "lastPrice": last_price,
            "nextFundingTime": parse_exchange_time_ms(websocket_price.get("nft")),
        }
        settlement_time = parse_exchange_time_ms(websocket_price.get("ft"))
        next_time = parse_exchange_time_ms(websocket_price.get("nft"))
        if settlement_time and next_time and next_time > settlement_time:
            current["fundingInterval"] = int((next_time - settlement_time) / 3_600_000)
    if current is None:
        raise DataError("FUNDING_RATE_NOT_RETURNED_FOR_SYMBOL")
    history_status = "OK"
    try:
        history = get_json("/api/v1/futures/market/get_funding_rate_history", {"symbol": symbol, "limit": 20})
        history = history if isinstance(history, list) else []
    except Exception:
        history = []
        history_status = "UNAVAILABLE"
    parsed = []
    for row in history:
        try:
            raw_rate_pct = float(row["fundingRate"])
            timestamp = int(row["fundingTime"])
            if math.isfinite(raw_rate_pct):
                parsed.append({
                    "funding_rate": raw_rate_pct / 100.0,
                    "funding_rate_pct": raw_rate_pct,
                    "funding_time_ms": timestamp
                })
        except (KeyError, TypeError, ValueError):
            continue
    parsed.sort(key=lambda x: x["funding_time_ms"])
    raw_rate_pct = float(current["fundingRate"])
    if not math.isfinite(raw_rate_pct):
        raise DataError("INVALID_FUNDING_RATE")
    # Bitunix current and historical fundingRate fields are percentage values.
    # Normalize to a decimal fraction for cost math: 0.027629 means 0.027629%, not 2.7629%.
    rate = raw_rate_pct / 100.0
    interval = int(current.get("fundingInterval") or 0)
    history_rates = [x["funding_rate"] for x in parsed]
    if rate >= 0.001:
        extremity = "HIGH_POSITIVE"
    elif rate <= -0.001:
        extremity = "HIGH_NEGATIVE"
    elif abs(rate) >= 0.0003:
        extremity = "MODERATE"
    else:
        extremity = "LOW"
    return {
        "symbol": symbol,
        "current_rate_source": current_source,
        "raw_funding_rate_pct_from_bitunix": raw_rate_pct,
        "current_funding_rate": rate,
        "current_funding_rate_pct": round(rate * 100, 7),
        "current_funding_rate_bps": round(rate * 10000, 5),
        "estimated_funding_cost_per_100_usdt_if_rate_unchanged": round(rate * 100, 6),
        "estimated_cost_by_notional_usdt_if_rate_unchanged": {
            str(notional): round(rate * notional, 4) for notional in (10, 20, 50, 100)
        },
        "rate_unit": "normalized decimal fraction per funding settlement; Bitunix raw fundingRate interpreted as percent and divided by 100",
        "funding_interval_hours": interval,
        "next_funding_time_utc": datetime.fromtimestamp(
            parse_exchange_time_ms(current.get("nextFundingTime")) / 1000, timezone.utc
        ).isoformat() if parse_exchange_time_ms(current.get("nextFundingTime")) else None,
        "mark_price": current.get("markPrice"),
        "index_price": current.get("indexPrice"),
        "last_price": current.get("lastPrice"),
        "positioning_proxy": "LONGS_PAY_SHORTS" if rate > 0 else "SHORTS_PAY_LONGS" if rate < 0 else "NEUTRAL",
        "extremity_heuristic": extremity,
        "history_status": history_status,
        "history_count": len(parsed),
        "history_average_rate": round(statistics.mean(history_rates), 10) if history_rates else None,
        "history_average_rate_pct": round(statistics.mean(x["funding_rate_pct"] for x in parsed), 7) if parsed else None,
        "history_min_rate": min(history_rates) if history_rates else None,
        "history_max_rate": max(history_rates) if history_rates else None,
        "history_min_rate_pct": min(x["funding_rate_pct"] for x in parsed) if parsed else None,
        "history_max_rate_pct": max(x["funding_rate_pct"] for x in parsed) if parsed else None,
        "source_documentation": "https://www.bitunix.com/api-docs/futures/market/get_funding_rate_batch.html",
        "history": parsed[-20:],
        "limitations": [
            "Funding es un proxy de coste/desequilibrio del posicionamiento en perpetuos, no un ratio real de cuentas long/short.",
            "El rate actual puede ser estimado hasta la liquidación; usar fundingInterval y nextFundingTime del contrato.",
            "Funding no es señal de entrada autónoma y puede cambiar rápidamente."
        ]
    }


def order_book_context(symbol):
    data = get_json("/api/v1/futures/market/depth", {"symbol": symbol, "limit": "50"})
    asks, bids = data.get("asks") or [], data.get("bids") or []
    parsed_asks, parsed_bids = [], []
    for row in asks:
        try:
            price, quantity = float(row[0]), float(row[1])
            if price > 0 and quantity >= 0 and math.isfinite(price) and math.isfinite(quantity):
                parsed_asks.append((price, quantity))
        except (TypeError, ValueError, IndexError):
            continue
    for row in bids:
        try:
            price, quantity = float(row[0]), float(row[1])
            if price > 0 and quantity >= 0 and math.isfinite(price) and math.isfinite(quantity):
                parsed_bids.append((price, quantity))
        except (TypeError, ValueError, IndexError):
            continue
    if not parsed_asks or not parsed_bids:
        raise DataError("ORDER_BOOK_SIDE_MISSING")
    best_ask = min(x[0] for x in parsed_asks)
    best_bid = max(x[0] for x in parsed_bids)
    mid = (best_ask + best_bid) / 2
    if mid <= 0 or best_ask < best_bid:
        raise DataError("ORDER_BOOK_CROSSED_OR_INVALID")
    bands = {}
    for band in (0.001, 0.01):
        bid_notional = sum(price * qty for price, qty in parsed_bids if price >= mid * (1 - band))
        ask_notional = sum(price * qty for price, qty in parsed_asks if price <= mid * (1 + band))
        total = bid_notional + ask_notional
        bands[f"{band * 100:g}_pct"] = {
            "bid_notional_usdt": round(bid_notional, 2),
            "ask_notional_usdt": round(ask_notional, 2),
            "total_notional_usdt": round(total, 2),
            "imbalance": round((bid_notional - ask_notional) / total, 4) if total else None,
            "side": "BID_DEPTH_DOMINANT" if bid_notional > ask_notional * 1.2 else
                    "ASK_DEPTH_DOMINANT" if ask_notional > bid_notional * 1.2 else "BALANCED"
        }
    return {
        "symbol": symbol, "best_bid": best_bid, "best_ask": best_ask,
        "mid_price": mid, "spread_pct": round((best_ask - best_bid) / mid * 100, 5),
        "levels_received": {"bids": len(parsed_bids), "asks": len(parsed_asks)},
        "depth_by_band": bands,
        "limitations": [
            "Es una instantánea del libro, no liquidez garantizada; las órdenes pueden cancelarse antes de ejecutarse.",
            "La profundidad de Bitunix no representa la liquidez spot global ni la profundidad de otros exchanges.",
            "Desequilibrio del libro no es por sí solo señal de compra/venta."
        ]
    }


def capture_public_trade_flow(symbol, duration_seconds=12):
    """Best-effort public trade stream snapshot; failure never invalidates OHLCV analysis."""
    try:
        import websocket
    except ImportError:
        return {"status": "UNAVAILABLE", "reason": "Falta la dependencia websocket-client."}
    trades = []
    price_channel_snapshot = None
    ws = None
    started = time.monotonic()
    sample_started_at = datetime.now(timezone.utc).isoformat()
    try:
        ws = websocket.create_connection(
            "wss://fapi.bitunix.com/public/", timeout=4, enable_multithread=True
        )
        ws.send(json.dumps({
            "op": "subscribe",
            "args": [{"symbol": symbol, "ch": "trade"}, {"symbol": symbol, "ch": "price"}]
        }))
        deadline = time.monotonic() + duration_seconds
        while time.monotonic() < deadline:
            ws.settimeout(min(1.0, max(0.2, deadline - time.monotonic())))
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            if not raw:
                continue
            try:
                message = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if message.get("symbol") != symbol:
                continue
            if message.get("ch") == "price":
                price_payload = message.get("data") or {}
                if isinstance(price_payload, dict):
                    price_channel_snapshot = price_payload
                continue
            if message.get("ch") != "trade":
                continue
            payload = message.get("data", [])
            if isinstance(payload, dict):
                payload = [payload]
            if isinstance(payload, list):
                trades.extend(x for x in payload if isinstance(x, dict))
    except Exception as exc:
        return {
            "status": "UNAVAILABLE",
            "reason": f"No se pudo completar la muestra pública de operaciones: {type(exc).__name__}: {exc}",
            "venue": "Bitunix Futures",
            "channel": "public trade",
            "sample_seconds_requested": duration_seconds,
        }
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
    result = aggregate_trade_flow(trades, duration_seconds)
    result["sample_seconds_elapsed"] = round(time.monotonic() - started, 2)
    result["sample_started_at"] = sample_started_at
    result["sample_finished_at"] = datetime.now(timezone.utc).isoformat()
    return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--out", default="ath_analysis.json")
    parser.add_argument("--days", type=int, default=7, help="Histórico solicitado; mínimo operativo 2 días")
    args = parser.parse_args()
    symbol = args.symbol.upper().replace("/", "").strip()
    if not symbol.endswith("USDT") or len(symbol) < 6:
        raise SystemExit("Usa un contrato perpetuo USDT, por ejemplo MAGMAUSDT.")
    days = max(2, min(args.days, 30))
    result = {
        "schema_version": "3.0",
        "analysis_model": "ATH_VOLUME_STRUCTURE_3.0",
        "requested_symbol": symbol,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "exchange": "Bitunix USDT perpetual",
        "historical_window_days_requested": days,
        "sources": {"market": "Bitunix public Futures API"},
        "status": "DATA_INSUFFICIENT",
        "warnings": [
            "Análisis informativo; no ejecuta operaciones ni garantiza resultados.",
            "Niveles son zonas técnicas calculadas, no órdenes ni precios garantizados.",
            "Order blocks son aproximaciones algorítmicas; no representan datos institucionales.",
            "Volumen OHLCV no equivale a CVD, delta ni flujo institucional."
        ]
    }
    try:
        ticker_data = get_json("/api/v1/futures/market/tickers", {"symbols": symbol})
        tickers = ticker_data if isinstance(ticker_data, list) else []
        ticker = next((x for x in tickers if x.get("symbol") == symbol), None)
        if not ticker:
            raise DataError(f"Bitunix no devolvió ticker para {symbol}; verifica el contrato.")
        result["ticker"] = ticker
        ticker_snapshot_ms = int(time.time() * 1000)
        live_price = float(ticker.get("lastPrice") or ticker.get("markPrice"))
        if not math.isfinite(live_price) or live_price <= 0:
            raise DataError("Ticker Bitunix sin lastPrice/markPrice válido.")
        result["ticker_snapshot_at"] = datetime.fromtimestamp(ticker_snapshot_ms / 1000, timezone.utc).isoformat()
        result["trade_flow_snapshot"] = capture_public_trade_flow(symbol, duration_seconds=12)
        result["derivatives_context"] = {
            "observed_at_utc": datetime.now(timezone.utc).isoformat(),
            "funding": optional_market_source(lambda: funding_context(
                symbol,
                websocket_price=result["trade_flow_snapshot"].get("price_channel_snapshot"),
                last_price=live_price
            )),
            "order_book": optional_market_source(lambda: order_book_context(symbol)),
            "open_interest": {
                "status": "NOT_INTEGRATED",
                "note": "No se estima open interest a partir del volumen; requiere una fuente pública documentada."
            }
        }
        if result["derivatives_context"]["funding"].get("status") != "OK":
            result["warnings"].append("Funding rate no disponible; no se usa como proxy de posicionamiento.")
        if result["derivatives_context"]["order_book"].get("status") != "OK":
            result["warnings"].append("Libro de órdenes no disponible; profundidad y spread no se han podido verificar.")
        if result["trade_flow_snapshot"].get("status") != "OK":
            result["warnings"].append(
                "La muestra de operaciones públicas no alcanzó el mínimo de calidad o no estuvo disponible; "
                "se excluye del diagnóstico direccional."
            )
        result["candles"] = {}
        history_days = {"15m": days, "1h": days, "4h": max(days, 14), "1d": max(days, 60)}
        result["history_days_by_interval"] = history_days
        for interval in ("15m", "1h", "4h", "1d"):
            result["candles"][interval] = fetch_klines(symbol, interval, history_days[interval])
        structures = {
            tf: structure(cs, reference_price=live_price if tf == "15m" else None)
            for tf, cs in result["candles"].items()
        }
        trends = {tf: trend_state(result["candles"][tf]) for tf in ("15m", "1h", "4h", "1d")}
        volume_by_timeframe = {
            tf: volume_diagnostics(result["candles"][tf])
            for tf in ("15m", "1h", "4h")
        }
        vol = volume_by_timeframe["15m"]
        nearest_1h_support = structures["1h"]["supports"][0] if structures["1h"]["supports"] else None
        if nearest_1h_support:
            zone_low = nearest_1h_support["zone_low"]
            zone_high = nearest_1h_support["zone_high"]
            recent_15m = result["candles"]["15m"][-8:]
            support_tested = any(c["low"] <= zone_high * 1.003 and c["high"] >= zone_low * 0.997
                                 for c in recent_15m)
            latest_15m = recent_15m[-1]
            vol["support_retest_held"] = bool(
                support_tested and latest_15m["close"] > zone_high and
                latest_15m["close"] > latest_15m["open"]
            )
        else:
            vol["support_retest_held"] = False
        result["market_structure"] = structures
        result["trend_alignment"] = trends
        result["impulse_pullback_volume"] = vol
        result["volume_analysis_by_timeframe"] = volume_by_timeframe
        gap_counts = {
            tf: sum(max(0, (result["candles"][tf][i]["time"] -
                            result["candles"][tf][i-1]["time"]) // INTERVAL_MS[tf] - 1)
                   for i in range(1, len(result["candles"][tf])))
            for tf in result["candles"]
        }
        recent_gap_counts = {
            "15m_last_16_bars": count_recent_gaps(result["candles"]["15m"], "15m", 16),
            "1h_last_6_bars": count_recent_gaps(result["candles"]["1h"], "1h", 6),
            "4h_last_3_bars": count_recent_gaps(result["candles"]["4h"], "4h", 3)
        }
        result["operational_plan"] = apply_recent_gap_guard(
            make_plan(
                structures, trends, vol, volume_by_timeframe["1h"], volume_by_timeframe["4h"],
                result["derivatives_context"]["funding"].get("data")
                if result["derivatives_context"]["funding"].get("status") == "OK" else None,
                live_price=live_price
            ),
            recent_gap_counts
        )
        result["data_quality"] = {
            "candles_by_interval": {tf: len(cs) for tf, cs in result["candles"].items()},
            "missing_interval_count": gap_counts,
            "missing_interval_times_utc": {
                tf: missing_interval_times(result["candles"][tf], tf)
                for tf in result["candles"]
            },
            "recent_missing_interval_count": recent_gap_counts,
            "oldest_15m_utc": datetime.fromtimestamp(result["candles"]["15m"][0]["time"]/1000, timezone.utc).isoformat(),
            "newest_15m_utc": datetime.fromtimestamp(result["candles"]["15m"][-1]["time"]/1000, timezone.utc).isoformat(),
            "history_15m_hours": round((result["candles"]["15m"][-1]["time"] - result["candles"]["15m"][0]["time"])/3_600_000, 2),
            "history_15m_days_actual": round((result["candles"]["15m"][-1]["time"] - result["candles"]["15m"][0]["time"])/86_400_000, 3),
            "history_15m_days_requested": days,
            "history_15m_window_complete": (
                result["candles"]["15m"][0]["time"] <= int(time.time() * 1000) - days * 86_400_000 + INTERVAL_MS["15m"]
                and gap_counts["15m"] == 0
            ),
            "latest_15m_candle_open_utc": datetime.fromtimestamp(result["candles"]["15m"][-1]["time"]/1000, timezone.utc).isoformat(),
            "latest_15m_candle_close_utc": datetime.fromtimestamp((result["candles"]["15m"][-1]["time"] + INTERVAL_MS["15m"])/1000, timezone.utc).isoformat(),
            "latest_15m_candle_age_minutes": round(max(0, (int(time.time() * 1000) - result["candles"]["15m"][-1]["time"] - INTERVAL_MS["15m"])/60_000), 2),
            "ticker_last_price": live_price,
            "last_closed_15m_price": result["candles"]["15m"][-1]["close"],
            "live_vs_last_closed_15m_pct": round((live_price / result["candles"]["15m"][-1]["close"] - 1) * 100, 4),
            "price_reference_note": "Ticker = precio vivo; cierre 15m = última vela cerrada. No son observaciones simultáneas.",
            "all_required_timeframes_present": True,
        }
        if not result["data_quality"]["history_15m_window_complete"]:
            result["warnings"].append(
                "El histórico 15m no es continuo o no cubre completamente la ventana solicitada; revisar missing_interval_count. "
                "Los huecos pueden reflejar intervalos no devueltos por la API; no asumir continuidad."
            )
        if result["data_quality"]["latest_15m_candle_age_minutes"] > 30:
            result["warnings"].append("La última vela 15m cerrada está retrasada más de 30 minutos; verificar frescura antes de operar.")
        if abs(result["data_quality"]["live_vs_last_closed_15m_pct"]) >= 2:
            result["warnings"].append(
                "El ticker en vivo difiere >=2% del último cierre 15m. Es una comparación entre momentos distintos; "
                "usar el ticker para precio actual y velas cerradas para estructura, sin mezclarlos."
            )
        if result["data_quality"]["history_15m_hours"] < 47:
            raise DataError("Bitunix devolvió menos de 48 horas reales de velas 15m.")
        result["status"] = (
            "ANALYSIS_READY_WITH_GAPS"
            if (not result["data_quality"]["history_15m_window_complete"] or
                any(gap_counts.values()))
            else "ANALYSIS_READY"
        )
    except Exception as exc:
        result["error"] = str(exc)
        result["status"] = "DATA_INSUFFICIENT"
        # Never leave a partial snapshot looking like a complete analysis.
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps({
        "symbol": symbol, "status": result["status"],
        "error": result.get("error"), "output": args.out
    }, ensure_ascii=False))
    if result["status"] not in ("ANALYSIS_READY", "ANALYSIS_READY_WITH_GAPS"):
        return 2


if __name__ == "__main__":
    sys.exit(main())

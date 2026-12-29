import argparse
from decimal import Decimal, InvalidOperation
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests

BASE = "https://fapi.bitunix.com"
INTERVAL_MS = {"15m": 900_000, "1h": 3_600_000}
DONCHIAN_N = 20
ATR_N = 14
HORIZON_BARS = 16
FEE_ROUND_TRIP_PCT = 0.18
MAX_SYMBOLS_DEFAULT = 40
MIN_QUOTE_VOL_24H = 1_000_000

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Bitunix-Donchian-Research/1.0"})


def api(path, params=None):
    last_error = None
    for attempt in range(6):
        try:
            response = SESSION.get(BASE + path, params=params, timeout=25)
            if response.status_code == 429:
                raise RuntimeError("HTTP 429 rate limit")
            response.raise_for_status()
            payload = response.json()
            if str(payload.get("code")) != "0":
                message = str(payload.get("msg", "unknown API error"))
                if "frequent" in message.lower() or "rate" in message.lower():
                    raise RuntimeError("Bitunix API rate limit: " + message)
                raise RuntimeError("Bitunix API: " + message)
            return payload.get("data")
        except Exception as exc:
            last_error = exc
            if attempt == 5:
                break
            time.sleep(min(2.0 * (attempt + 1), 10.0))
    raise RuntimeError(str(last_error))


def normalize_timestamp(value):
    """Convert Bitunix timestamps to Unix milliseconds using a plausible
    epoch range, rather than assuming a fixed maximum precision.
    Some API payloads have been observed with extra decimal places.
    """
    try:
        # Decimal avoids precision loss on long integer timestamps (especially
        # nanoseconds/picoseconds) returned by exchange APIs.
        stamp = int(Decimal(str(value).strip()))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"invalid candle timestamp: {value!r}") from exc
    # Current Unix milliseconds are around 1.8e12. Normalize higher
    # precision values (micro/nano/pico, or extra-scaled API values)
    # until they fall into the millisecond epoch range.
    while stamp > 4_102_444_800_000:
        stamp //= 1_000
    # Convert seconds (or smaller second-based representations) upward.
    while 0 < stamp < 100_000_000_000:
        stamp *= 1_000
    if not 1_000_000_000_000 <= stamp <= 4_102_444_800_000:
        raise ValueError(f"unrecognized candle timestamp after normalization: {value!r} -> {stamp}")
    return stamp


def utc_iso_from_ms(value):
    """Format an exchange candle time safely, normalizing its epoch unit again
    at the final datetime boundary. This protects against upstream unit drift.
    """
    stamp_ms = normalize_timestamp(value)
    return datetime.fromtimestamp(stamp_ms / 1000.0, timezone.utc).isoformat()


def fetch_klines(symbol, interval, count, end_ms):
    step = INTERVAL_MS[interval]
    rows = []
    cursor = end_ms - (end_ms % step)
    while len(rows) < count:
        batch = api("/api/v1/futures/market/kline", {
            "symbol": symbol,
            "interval": interval,
            "limit": min(200, count - len(rows)),
            "endTime": cursor,
            "type": "LAST_PRICE",
        })
        if not isinstance(batch, list) or not batch:
            break
        normalized_batch = []
        for item in batch:
            candle = dict(item)
            candle["time"] = normalize_timestamp(candle["time"])
            normalized_batch.append(candle)
        rows.extend(normalized_batch)
        oldest = min(int(item["time"]) for item in normalized_batch)
        if oldest <= 0 or oldest >= cursor:
            break
        cursor = oldest
        time.sleep(0.10)
    if not rows:
        return pd.DataFrame()
    frame = pd.DataFrame(rows).drop_duplicates("time")
    for column in ["open", "high", "low", "close", "quoteVol", "time"]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["open", "high", "low", "close", "quoteVol", "time"])
    frame = frame.sort_values("time").reset_index(drop=True)
    return frame[frame.time + step <= end_ms].reset_index(drop=True)


def add_indicators(frame):
    data = frame.copy()
    previous_close = data.close.shift(1)
    true_range = pd.concat([
        data.high - data.low,
        (data.high - previous_close).abs(),
        (data.low - previous_close).abs(),
    ], axis=1).max(axis=1)
    data["atr"] = true_range.rolling(ATR_N).mean()
    data["ema20"] = data.close.ewm(span=20, adjust=False).mean()
    data["ema50"] = data.close.ewm(span=50, adjust=False).mean()
    return data


def get_universe(max_symbols):
    pairs = api("/api/v1/futures/market/trading_pairs")
    tickers = api("/api/v1/futures/market/tickers")
    open_symbols = {
        item.get("symbol") for item in (pairs or [])
        if item.get("symbolStatus") == "OPEN"
        and str(item.get("quote", "USDT")).upper() == "USDT"
    }
    selected = []
    for ticker in tickers or []:
        symbol = ticker.get("symbol")
        price = float(ticker.get("lastPrice") or 0)
        quote_volume = float(ticker.get("quoteVol") or 0)
        if symbol in open_symbols and price > 0 and quote_volume >= MIN_QUOTE_VOL_24H:
            selected.append({
                "symbol": symbol,
                "price": price,
                "quoteVol24h": quote_volume,
            })
    selected.sort(key=lambda item: item["quoteVol24h"], reverse=True)
    return selected[:max_symbols]


def trend_at(h1, signal_time):
    available = h1[h1.time + INTERVAL_MS["1h"] <= signal_time]
    if len(available) < 55:
        return "NEUTRAL"
    last = available.iloc[-1]
    if last.ema20 > last.ema50:
        return "LONG"
    if last.ema20 < last.ema50:
        return "SHORT"
    return "NEUTRAL"


def crossed_donchian(m15, index):
    if index < DONCHIAN_N + ATR_N:
        return None
    current = m15.iloc[index]
    previous = m15.iloc[index - 1]
    prior_window = m15.iloc[index - DONCHIAN_N:index]
    prior_previous_window = m15.iloc[index - DONCHIAN_N - 1:index - 1]
    upper = float(prior_window.high.max())
    lower = float(prior_window.low.min())
    previous_upper = float(prior_previous_window.high.max())
    previous_lower = float(prior_previous_window.low.min())
    if float(current.close) > upper and float(previous.close) <= previous_upper:
        return {"side": "LONG", "level": upper}
    if float(current.close) < lower and float(previous.close) >= previous_lower:
        return {"side": "SHORT", "level": lower}
    return None


def find_retest(m15, breakout_index, side, level):
    end = min(len(m15) - 1, breakout_index + 4)
    for index in range(breakout_index + 1, end + 1):
        candle = m15.iloc[index]
        atr = float(candle.atr)
        if not np.isfinite(atr) or atr <= 0:
            continue
        tolerance = atr * 0.15
        if side == "LONG":
            touched = float(candle.low) <= level + tolerance
            defended = float(candle.close) > level and float(candle.close) > float(candle.open)
        else:
            touched = float(candle.high) >= level - tolerance
            defended = float(candle.close) < level and float(candle.close) < float(candle.open)
        if touched and defended and index + 1 < len(m15):
            return index, index + 1
    return None


def measure_trade(m15, entry_index, side, entry, atr, signal_time, symbol, variant):
    if entry_index >= len(m15) or not np.isfinite(atr) or atr <= 0 or entry <= 0:
        return None
    risk = atr
    stop = entry - risk if side == "LONG" else entry + risk
    target = entry + 2 * risk if side == "LONG" else entry - 2 * risk
    last_index = min(len(m15) - 1, entry_index + HORIZON_BARS - 1)
    result = "TIMEOUT"
    gross_r = 0.0
    exit_price = float(m15.iloc[last_index].close)
    exit_time = int(m15.iloc[last_index].time) + INTERVAL_MS["15m"]
    max_favorable = 0.0
    max_adverse = 0.0

    for index in range(entry_index, last_index + 1):
        candle = m15.iloc[index]
        high = float(candle.high)
        low = float(candle.low)
        if side == "LONG":
            favorable = (high - entry) / risk
            adverse = (entry - low) / risk
            stop_hit = low <= stop
            target_hit = high >= target
        else:
            favorable = (entry - low) / risk
            adverse = (high - entry) / risk
            stop_hit = high >= stop
            target_hit = low <= target
        max_favorable = max(max_favorable, favorable)
        max_adverse = max(max_adverse, adverse)
        if stop_hit and target_hit:
            result, gross_r, exit_price = "SL", -1.0, stop
            exit_time = int(candle.time) + INTERVAL_MS["15m"]
            break
        if stop_hit:
            result, gross_r, exit_price = "SL", -1.0, stop
            exit_time = int(candle.time) + INTERVAL_MS["15m"]
            break
        if target_hit:
            result, gross_r, exit_price = "TP", 2.0, target
            exit_time = int(candle.time) + INTERVAL_MS["15m"]
            break
    if result == "TIMEOUT":
        close = float(m15.iloc[last_index].close)
        gross_r = (close - entry) / risk * (1 if side == "LONG" else -1)
        exit_price = close
    cost_r = (FEE_ROUND_TRIP_PCT / 100.0) / (risk / entry)
    return {
        "symbol": symbol,
        "variant": variant,
        "side": side,
        "signal_time_utc": utc_iso_from_ms(signal_time),
        "entry_time_utc": utc_iso_from_ms(m15.iloc[entry_index].time),
        "entry": entry,
        "atr15": atr,
        "stop": stop,
        "target": target,
        "exit_price": exit_price,
        "exit_time_utc": utc_iso_from_ms(exit_time),
        "result": result,
        "gross_R": gross_r,
        "cost_R": cost_r,
        "net_R": gross_r - cost_r,
        "MFE_R": max_favorable,
        "MAE_R": max_adverse,
    }


def backtest_symbol(item, start_ms, end_ms, days):
    symbol = item["symbol"]
    try:
        # Warm-up history is fetched before the measured period to initialize ATR and EMA.
        m15_count = days * 96 + 320
        h1_count = days * 24 + 100
        m15 = fetch_klines(symbol, "15m", m15_count, end_ms)
        h1 = fetch_klines(symbol, "1h", h1_count, end_ms)
        if len(m15) < days * 96 + 80 or len(h1) < 60:
            return [], {"symbol": symbol, "status": "insufficient_history", "m15": len(m15), "h1": len(h1)}
        m15 = add_indicators(m15)
        h1 = add_indicators(h1)
        rows = {name: [] for name in ["BREAKOUT_RAW", "BREAKOUT_1H_TREND", "BREAKOUT_RETEST"]}
        next_allowed = {name: 0 for name in rows}
        first_index = max(DONCHIAN_N + ATR_N + 2, int(np.searchsorted(m15.time.values, start_ms)) - 1)
        final_index = min(len(m15) - HORIZON_BARS, int(np.searchsorted(m15.time.values, end_ms)))
        for index in range(first_index, final_index):
            signal_time = int(m15.iloc[index].time) + INTERVAL_MS["15m"]
            if signal_time < start_ms or signal_time > end_ms:
                continue
            breakout = crossed_donchian(m15, index)
            if not breakout:
                continue
            side = breakout["side"]
            level = breakout["level"]
            atr = float(m15.iloc[index].atr)
            if not np.isfinite(atr) or atr <= 0:
                continue
            # Variant 1: every confirmed close breakout.
            for variant in ["BREAKOUT_RAW"]:
                if index + 1 >= next_allowed[variant]:
                    entry = float(m15.iloc[index + 1].open)
                    trade = measure_trade(m15, index + 1, side, entry, atr, signal_time, symbol, variant)
                    if trade:
                        rows[variant].append(trade)
                        next_allowed[variant] = index + 1 + HORIZON_BARS
            # Variant 2: same breakout, but only with the last fully closed 1H EMA trend.
            variant = "BREAKOUT_1H_TREND"
            if index + 1 >= next_allowed[variant] and trend_at(h1, signal_time) == side:
                entry = float(m15.iloc[index + 1].open)
                trade = measure_trade(m15, index + 1, side, entry, atr, signal_time, symbol, variant)
                if trade:
                    rows[variant].append(trade)
                    next_allowed[variant] = index + 1 + HORIZON_BARS
            # Variant 3: breakout followed by a defended retest within the next four candles.
            variant = "BREAKOUT_RETEST"
            if index + 1 >= next_allowed[variant]:
                retest = find_retest(m15, index, side, level)
                if retest:
                    confirm_index, entry_index = retest
                    confirm_atr = float(m15.iloc[confirm_index].atr)
                    entry = float(m15.iloc[entry_index].open)
                    trade = measure_trade(m15, entry_index, side, entry, confirm_atr, signal_time, symbol, variant)
                    if trade:
                        trade["retest_confirm_time_utc"] = utc_iso_from_ms(int(m15.iloc[confirm_index].time) + INTERVAL_MS["15m"])
                        rows[variant].append(trade)
                        next_allowed[variant] = entry_index + HORIZON_BARS
        combined = [trade for trades in rows.values() for trade in trades]
        status = {
            "symbol": symbol,
            "status": "ok",
            "m15": len(m15),
            "h1": len(h1),
            "raw": len(rows["BREAKOUT_RAW"]),
            "trend": len(rows["BREAKOUT_1H_TREND"]),
            "retest": len(rows["BREAKOUT_RETEST"]),
        }
        return combined, status
    except Exception as exc:
        logging.exception("%s: processing failed", symbol)
        return [], {"symbol": symbol, "status": "error", "error": str(exc)[:250]}


def summarize(trades):
    if not trades:
        return {"trades": 0}
    net = [float(trade["net_R"]) for trade in trades]
    gross = [float(trade["gross_R"]) for trade in trades]
    wins = sum(value > 0 for value in net)
    losses = sum(value < 0 for value in net)
    tp = sum(trade["result"] == "TP" for trade in trades)
    sl = sum(trade["result"] == "SL" for trade in trades)
    timeout = sum(trade["result"] == "TIMEOUT" for trade in trades)
    positive = sum(max(value, 0) for value in net)
    negative = abs(sum(min(value, 0) for value in net))
    return {
        "trades": len(trades),
        "tp": tp,
        "sl": sl,
        "timeout": timeout,
        "wins_net": wins,
        "losses_net": losses,
        "win_rate_net_pct": round(wins / len(trades) * 100, 2),
        "tp_hit_rate_pct": round(tp / len(trades) * 100, 2),
        "gross_R": round(sum(gross), 3),
        "net_R_after_costs": round(sum(net), 3),
        "avg_net_R": round(sum(net) / len(net), 4),
        "profit_factor_R": round(positive / max(negative, 1e-12), 3),
        "avg_MFE_R": round(float(np.mean([x["MFE_R"] for x in trades])), 3),
        "avg_MAE_R": round(float(np.mean([x["MAE_R"] for x in trades])), 3),
        "long_trades": sum(x["side"] == "LONG" for x in trades),
        "short_trades": sum(x["side"] == "SHORT" for x in trades),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, choices=[5, 10], default=10)
    parser.add_argument("--max-symbols", type=int, default=MAX_SYMBOLS_DEFAULT)
    args = parser.parse_args()
    end_ms = int(time.time() * 1000)
    end_ms -= end_ms % INTERVAL_MS["15m"]
    start_ms = end_ms - args.days * 24 * 60 * 60 * 1000
    universe = get_universe(args.max_symbols)
    logging.info("Universe=%s; period=%s days; start=%s; end=%s",
                 len(universe), args.days, start_ms, end_ms)
    all_trades = []
    statuses = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(backtest_symbol, item, start_ms, end_ms, args.days) for item in universe]
        for future in as_completed(futures):
            trades, status = future.result()
            all_trades.extend(trades)
            statuses.append(status)
            logging.info("%s: %s raw=%s trend=%s retest=%s",
                         status["symbol"], status["status"], status.get("raw", 0),
                         status.get("trend", 0), status.get("retest", 0))
            time.sleep(0.15)
    all_trades.sort(key=lambda item: item["entry_time_utc"])
    variants = {}
    for name in ["BREAKOUT_RAW", "BREAKOUT_1H_TREND", "BREAKOUT_RETEST"]:
        selected = [trade for trade in all_trades if trade["variant"] == name]
        variants[name] = summarize(selected)
        variants[name]["by_side"] = {
            side: summarize([trade for trade in selected if trade["side"] == side])
            for side in ["LONG", "SHORT"]
        }
    summary = {
        "engine": "DONCHIAN_BREAKOUT_COMPARISON_V1",
        "period_days": args.days,
        "start_utc": datetime.fromtimestamp(start_ms / 1000, timezone.utc).isoformat(),
        "end_utc": datetime.fromtimestamp(end_ms / 1000, timezone.utc).isoformat(),
        "universe": {
            "symbols_requested": len(universe),
            "symbols_ok": sum(item["status"] == "ok" for item in statuses),
            "symbols_errors": sum(item["status"] == "error" for item in statuses),
            "symbols_insufficient_history": sum(item["status"] == "insufficient_history" for item in statuses),
            "selection": "currently OPEN USDT perpetual contracts, quote volume 24h >= 1,000,000 USDT, top by current quote volume; no price-under-1 restriction",
        },
        "variants": variants,
        "assumptions": {
            "signal": "15m candle CLOSE crosses beyond the prior 20-candle Donchian high/low; channel excludes signal candle",
            "entry": "next 15m candle OPEN; no same-close fill",
            "trend_filter": "last fully closed 1h EMA20 versus EMA50, aligned with breakout direction",
            "retest": "within next 4 candles price retests breakout level within 0.15 ATR and closes back beyond it in breakout direction; entry next candle open",
            "stop_target": "1 ATR(15m) stop and 2 ATR target, fixed at entry",
            "horizon": "16 entry-and-following 15m candles (up to 4 hours); TIMEOUT marked to market",
            "same_candle_stop_target": "stop counted first, conservative",
            "cost_round_trip_pct": FEE_ROUND_TRIP_PCT,
            "concurrency": "one open simulated trade per symbol per variant; no overlapping positions in that variant",
            "history": "Bitunix REST OHLCV only; all indicators use closed candles; no intrabar tick reconstruction",
            "limitations": "not a clone of V7 or V7.1; current universe is not point-in-time and excludes delisted contracts; 10-day sample is exploratory and may be too small; estimated costs may differ from actual account fees, funding and slippage",
        },
    }
    # Fail loudly instead of uploading a misleading "successful" empty run.
    if not universe:
        raise RuntimeError("No eligible USDT perpetual contracts returned by Bitunix.")
    if not any(item["status"] == "ok" for item in statuses):
        raise RuntimeError(
            "Backtest aborted: zero symbols processed successfully. "
            "Inspect symbols.csv/logs; no performance summary is valid."
        )

    with open("summary.json", "w", encoding="utf-8") as file:
        json.dump(summary, file, indent=2)
    pd.DataFrame(all_trades).to_csv("trades.csv", index=False)
    pd.DataFrame(statuses).to_csv("symbols.csv", index=False)
    print(json.dumps(summary, indent=2))
    logging.info("Saved summary.json, trades.csv, symbols.csv")


if __name__ == "__main__":
    main()

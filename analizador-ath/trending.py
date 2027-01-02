#!/usr/bin/env python3
"""Discover and analyze Bitunix USDT perpetual trending candidates using public endpoints."""
# Scanner version: 1.3.0
import argparse
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SNAPSHOT = os.path.join(HERE, "snapshot.py")


def as_float(value, default=0.0):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


# Explicit commodity-underlying aliases seen in derivatives markets. Keep this
# exact-base list conservative to avoid excluding unrelated crypto tickers.
COMMODITY_BASES = {
    "NATGAS", "NG", "GAS", "XAU", "XAG", "XPT", "XPD",
    "GOLD", "SILVER", "PLATINUM", "PALLADIUM",
    "OIL", "WTI", "BRENT", "CL", "BZ", "USOIL", "UKOIL",
    "COPPER", "HG", "ALUMINUM", "ALUMINIUM", "ZINC", "NICKEL",
    "LEAD", "TIN", "CORN", "WHEAT", "SOYBEAN", "SUGAR",
    "COFFEE", "COCOA", "COTTON", "LUMBER", "URANIUM"
}
COMMODITY_HINTS = (
    "COMMODITY", "PRECIOUS METAL", "CRUDE OIL", "NATURAL GAS",
    "GOLD", "SILVER", "PLATINUM", "PALLADIUM", "BRENT", "WTI"
)
# Bitunix may list tokenized equity/ETF/volatility products alongside crypto.
# These exact underlyings are not eligible for this crypto-only scanner.
NON_CRYPTO_FUND_BASES = {
    "SOXS", "SQQQ", "UVXY", "TQQQ", "SPXL", "SPXS",
    "SPY", "QQQ", "DIA", "IWM", "VIX", "VXX", "SVXY",
    "BOIL", "KOLD", "UNG", "USO", "TLT", "SH", "PSQ",
    "UUP", "ARKK", "GLD", "SLV", "GDX", "GDXJ"
}
NON_CRYPTO_HINTS = ("ETF", "ETN", "EQUITY", "STOCK", "INDEX", "LEVERAGED FUND", "VOLATILITY INDEX")
MIN_QUOTE_VOLUME_24H_USDT = 250_000


def is_commodity_contract(symbol, pair):
    """Exclude known commodity underlyings using exact symbols or pair metadata."""
    base = str(pair.get("base") or "").upper().strip()
    normalized_symbol = str(symbol or "").upper().strip()
    if not base and normalized_symbol.endswith("USDT"):
        base = normalized_symbol[:-4]
    if base in COMMODITY_BASES:
        return True, f"commodity_base:{base}"
    metadata = " ".join(str(pair.get(key, "")) for key in (
        "assetType", "asset_type", "category", "underlyingType",
        "underlying_type", "productType", "product_type", "name", "description"
    )).upper()
    if any(hint in metadata for hint in COMMODITY_HINTS):
        return True, "commodity_metadata"
    return False, None



def is_non_crypto_fund_contract(symbol, pair):
    base = str(pair.get("base") or "").upper().strip()
    normalized_symbol = str(symbol or "").upper().strip()
    if not base and normalized_symbol.endswith("USDT"):
        base = normalized_symbol[:-4]
    if base in NON_CRYPTO_FUND_BASES:
        return True, f"non_crypto_fund_base:{base}"
    metadata = " ".join(str(pair.get(key, "")) for key in (
        "assetType", "asset_type", "category", "underlyingType",
        "underlying_type", "productType", "product_type", "name", "description"
    )).upper()
    if any(hint in metadata for hint in NON_CRYPTO_HINTS):
        return True, "non_crypto_fund_metadata"
    return False, None

def discover_candidates(limit=20, universe=400):
    # Public Bitunix endpoints; no API key or account access is used.
    from snapshot import get_json

    tickers = get_json("/api/v1/futures/market/tickers", {})
    pairs = get_json("/api/v1/futures/market/trading_pairs", {})
    if not isinstance(tickers, list) or not isinstance(pairs, list):
        raise RuntimeError("Bitunix no devolvió listas válidas de tickers/contratos.")

    pair_by_symbol = {
        str(row.get("symbol", "")).upper(): row for row in pairs
        if isinstance(row, dict)
    }
    candidates = []
    excluded_commodities = []
    excluded_non_crypto_funds = []
    for row in tickers:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol", "")).upper()
        pair = pair_by_symbol.get(symbol, {})
        if not symbol.endswith("USDT") or not pair:
            continue
        if str(pair.get("symbolStatus", "OPEN")).upper() != "OPEN":
            continue
        commodity, commodity_reason = is_commodity_contract(symbol, pair)
        if commodity:
            excluded_commodities.append({"symbol": symbol, "reason": commodity_reason})
            continue
        non_crypto_fund, fund_reason = is_non_crypto_fund_contract(symbol, pair)
        if non_crypto_fund:
            excluded_non_crypto_funds.append({"symbol": symbol, "reason": fund_reason})
            continue
        last = as_float(row.get("lastPrice") or row.get("last") or row.get("markPrice"))
        opened = as_float(row.get("open"))
        turnover = as_float(row.get("quoteVol"))
        base_volume = as_float(row.get("baseVol"))
        high = as_float(row.get("high"))
        low = as_float(row.get("low"))
        if last <= 0 or opened <= 0 or turnover < MIN_QUOTE_VOLUME_24H_USDT:
            continue
        change_pct = (last / opened - 1.0) * 100.0
        # Long-oriented ranking: positive 24h momentum gets priority.
        # Negative movers remain visible only as context/fallback, never as
        # bullish candidates. This is a ranking heuristic, not a probability.
        score = max(change_pct, 0.0) * math.log10(turnover + 1.0)
        candidates.append({
            "symbol": symbol, "base": pair.get("base"), "quote": pair.get("quote"),
            "last_price": last, "open_24h": opened, "change_24h_pct": round(change_pct, 4),
            "quote_volume_24h_usdt": turnover, "base_volume_24h": base_volume,
            "high_24h": high, "low_24h": low,
            "score": round(score, 6),
            "momentum_side": "POSITIVE" if change_pct > 0 else "NEGATIVE" if change_pct < 0 else "FLAT",
            "long_momentum_eligible": change_pct > 0,
            "ranking_method": "positive_change_24h_pct * log10(quoteVol_24h_USDT + 1); negative and flat movers are excluded"
        })
    # Restrict to the most liquid universe first, then rank by movement x liquidity.
    liquid = sorted(candidates, key=lambda x: x["quote_volume_24h_usdt"], reverse=True)[:max(limit, universe)]
    # This scanner is explicitly LONG-oriented: do not fill the Top 20 with
    # falling/flat assets. If fewer than 20 qualify, report fewer candidates.
    positive = [x for x in liquid if x["long_momentum_eligible"]]
    ranked = sorted(positive, key=lambda x: (x["score"], x["quote_volume_24h_usdt"]), reverse=True)
    return ranked[:limit], len(candidates), len(liquid), excluded_commodities, excluded_non_crypto_funds, len(positive)


def compact_result(candidate, analysis):
    if analysis.get("status") not in ("ANALYSIS_READY", "ANALYSIS_READY_WITH_GAPS"):
        return {
            **candidate, "analysis_status": analysis.get("status", "DATA_INSUFFICIENT"),
            "error": analysis.get("error"), "decision": "WAIT",
            "reason": "No se completó el análisis técnico; no generar entrada."
        }
    trends = analysis.get("trend_alignment", {})
    plan = analysis.get("operational_plan", {})
    volume = analysis.get("impulse_pullback_volume", {})
    structure = analysis.get("market_structure", {})
    cross = {tf: (trends.get(tf, {}).get("moving_average_cross") or {}) for tf in ("1d", "4h", "1h", "15m")}
    states = {tf: trends.get(tf, {}).get("state") for tf in ("1d", "4h", "1h", "15m")}
    cross_statuses = {tf: cross[tf].get("status") for tf in cross}
    extension_guard = plan.get("extension_guard", {})
    price_vs_sma20 = {
        "1d": extension_guard.get("daily_price_vs_sma20_pct"),
        "4h": extension_guard.get("four_hour_price_vs_sma20_pct"),
        "1h": trends.get("1h", {}).get("price_vs_sma20_pct"),
        "15m": trends.get("15m", {}).get("price_vs_sma20_pct")
    }
    bullish_cross = any(
        cross[tf].get("status") in ("RECENT_BULLISH_CROSS", "APPROACHING_BULLISH_CROSS", "BULLISH_CROSS_ESTABLISHED")
        for tf in cross
    )
    nearest_support = (structure.get("1h", {}).get("supports") or [None])[0]
    nearest_resistance = (structure.get("1h", {}).get("resistances") or [None])[0]
    return {
        **candidate,
        "analysis_status": analysis.get("status"),
        "decision": plan.get("decision", "WAIT"),
        "actionability": plan.get("actionability"),
        "bias": plan.get("bias"),
        "reason": plan.get("reason"),
        "trend_states": states,
        "moving_average_cross": cross_statuses,
        "price_vs_sma20_pct": price_vs_sma20,
        "extension_state": (
            "SEVERE" if extension_guard.get("is_overextended") else
            "WATCH" if extension_guard.get("watch_only") else "NORMAL"
        ),
        "long_momentum_eligible": candidate.get("long_momentum_eligible", False),
        "bullish_cross_watch": bullish_cross,
        "pullback_volume": volume.get("swing_volume_analysis", {}),
        "breakout_retest": volume.get("breakout_retest", {}),
        "latest_15m_rvol": (volume.get("latest_candle") or {}).get("relative_volume"),
        "nearest_1h_support": nearest_support,
        "nearest_1h_resistance": nearest_resistance,
        "entry_zone": plan.get("entry_zone"),
        "stop_loss_reference": plan.get("stop_loss_reference"),
        "take_profit_1": plan.get("take_profit_1"),
        "take_profit_2": plan.get("take_profit_2"),
        "invalidation": plan.get("invalidation"),
        "data_quality": analysis.get("data_quality", {}),
        "warnings": analysis.get("warnings", []),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--out", default="ath_trending.json")
    parser.add_argument("--universe", type=int, default=400)
    parser.add_argument("--pause", type=float, default=0.25)
    args = parser.parse_args()
    if not 1 <= args.limit <= 50 or not 2 <= args.days <= 30 or args.universe < args.limit:
        parser.error("limit 1-50, days 2-30 y universe >= limit son obligatorios.")

    started = datetime.now(timezone.utc)
    candidates, exchange_count, liquid_count, excluded_commodities, excluded_non_crypto_funds, positive_in_liquid = discover_candidates(args.limit, args.universe)
    results = []
    for index, candidate in enumerate(candidates, 1):
        symbol = candidate["symbol"]
        output_path = f"ath_snapshot_{symbol}.json"
        command = [sys.executable, SNAPSHOT, "--symbol", symbol, "--days", str(args.days), "--out", output_path]
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=900, check=False)
            if os.path.exists(output_path):
                with open(output_path, encoding="utf-8") as handle:
                    analysis = json.load(handle)
            else:
                analysis = {"status": "DATA_INSUFFICIENT", "error": (completed.stderr or completed.stdout)[-1500:]}
            if completed.returncode not in (0, 2) and not analysis.get("error"):
                analysis["error"] = (completed.stderr or completed.stdout)[-1500:]
        except Exception as exc:
            analysis = {"status": "DATA_INSUFFICIENT", "error": str(exc)}
        results.append(compact_result(candidate, analysis))
        print(f"[{index}/{len(candidates)}] {symbol}: {results[-1]['analysis_status']} / {results[-1]['decision']}", flush=True)
        time.sleep(max(0.0, args.pause))

    # Rank actionable setups first, but retain all 20 and show WAIT reasons.
    priority = {"LONG": 0, "SETUP_IN_REVIEW": 1, "WAIT_PULLBACK": 2, "WAIT": 3}
    results.sort(key=lambda x: (
        not x.get("long_momentum_eligible", False),
        priority.get(x.get("decision"), 4),
        x.get("extension_state") == "SEVERE",
        not x.get("bullish_cross_watch", False),
        -x.get("score", 0)
    ))
    report = {
        "schema_version": "1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "started_at_utc": started.isoformat(),
        "source": "Bitunix public Futures API only; no CoinGecko, no private API key",
        "universe": {
            "eligible_open_usdt_crypto_contracts_above_min_volume": exchange_count,
            "liquid_universe_considered": liquid_count,
            "requested_top": args.limit,
            "analyzed": len(results),
            "ranking_method": "Top liquid universe by 24h quoteVol, then positive 24h price change % * log10(24h quoteVol USDT + 1). Negative and flat movers are excluded. Heuristic ranking, not probability.",
            "positive_momentum_candidates": sum(1 for x in results if x.get("long_momentum_eligible")),
            "negative_or_flat_fallbacks": 0,
            "requested_liquid_universe": args.universe,
            "minimum_quote_volume_24h_usdt": MIN_QUOTE_VOLUME_24H_USDT,
            "commodity_contracts_excluded": len(excluded_commodities),
            "excluded_commodity_symbols": excluded_commodities,
            "non_crypto_fund_contracts_excluded": len(excluded_non_crypto_funds),
            "excluded_non_crypto_fund_symbols": excluded_non_crypto_funds,
            "positive_momentum_in_liquid_universe": positive_in_liquid
        },
        "settings": {"history_days": args.days, "timeframes": ["15m", "1h", "4h", "1d"]},
        "results": results,
        "limitations": [
            "Top 20 LONG: solo contratos USDT abiertos, variación positiva de 24h y volumen cotizado mínimo de 250.000 USDT; excluye materias primas y productos ETF/índices conocidos. Si hay menos de 20, se publican menos, nunca se rellenan con activos bajistas/neutrales.",
            "Se excluyen materias primas mediante lista conservadora de subyacentes conocidos y metadatos del contrato; revisar la lista si Bitunix añade nuevos símbolos de commodities.",
            "Los cruces SMA20/SMA50 son detectores técnicos retrospectivos/proximidad, no predicciones.",
            "Los análisis individuales pueden quedar DATA_INSUFFICIENT; no se rellenan datos faltantes ni se inventan entradas.",
            "OHLCV y sus proxies no son CVD/delta agresor. Order blocks y pools de liquidez son heurísticos.",
            "No se ejecutan órdenes ni se accede a cuentas."
        ]
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(json.dumps({
        "output": args.out, "analyzed": len(results),
        "ready": sum(x.get("analysis_status") in ("ANALYSIS_READY", "ANALYSIS_READY_WITH_GAPS") for x in results),
        "generated_at_utc": report["generated_at_utc"]
    }, ensure_ascii=False))
    return 0 if results else 2


if __name__ == "__main__":
    sys.exit(main())

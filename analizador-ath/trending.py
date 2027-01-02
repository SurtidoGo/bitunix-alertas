#!/usr/bin/env python3
"""Discover and analyze Bitunix USDT perpetual trending candidates using public endpoints."""
# Scanner version: 1.4.1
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
    "NATGAS", "XAU", "XAG", "XPT", "XPD",
    "GOLD", "SILVER", "PLATINUM", "PALLADIUM",
    "WTI", "BRENT", "CL", "BZ", "USOIL", "UKOIL",
    "COPPER", "ALUMINUM", "ALUMINIUM", "ZINC", "NICKEL",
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

def discover_candidates(limit=20, universe=400, candidate_limit=None):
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
    return ranked[:(candidate_limit or limit)], len(candidates), len(liquid), excluded_commodities, excluded_non_crypto_funds, len(positive)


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
        "trend_details": {
            tf: {
                "state": trends.get(tf, {}).get("state"),
                "macd_state": trends.get(tf, {}).get("macd_state"),
                "macd_signal_state": trends.get(tf, {}).get("macd_signal_state"),
                "sma20_slope_pct": trends.get(tf, {}).get("sma20_slope_pct_5_bars")
            } for tf in ("1d", "4h", "1h", "15m")
        },
        "funding_guard": plan.get("funding_guard", {}),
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


def setup_quality(result):
    """Heuristic watchlist quality score; explicitly not a win probability."""
    if result.get("analysis_status") not in ("ANALYSIS_READY", "ANALYSIS_READY_WITH_GAPS"):
        return {"score": 0, "label": "DATA_INSUFFICIENT", "factors": ["Análisis incompleto; no clasificar como oportunidad."]}
    score = 25
    factors = []
    states = result.get("trend_states", {})
    details = result.get("trend_details", {})
    for tf, points in (("1d", 10), ("4h", 10), ("1h", 5), ("15m", 5)):
        state = states.get(tf)
        if state == "BULLISH":
            score += points
            factors.append(f"{tf}: estructura alcista (+{points})")
        elif state == "BEARISH":
            score -= min(points, 5)
            factors.append(f"{tf}: estructura bajista (-{min(points, 5)})")
        macd = details.get(tf, {})
        if tf in ("1d", "4h"):
            if macd.get("macd_state") == "BULLISH" and macd.get("macd_signal_state") == "BULLISH":
                score += 3
                factors.append(f"{tf}: MACD y señal alcistas (+3)")
            elif macd.get("macd_state") == "BEARISH" or macd.get("macd_signal_state") == "BEARISH":
                score -= 3
                factors.append(f"{tf}: MACD contrario (-3)")
    pullback = result.get("pullback_volume", {})
    if pullback.get("status") == "PULLBACK_CANDIDATE":
        ratio = pullback.get("pullback_to_impulse_volume_ratio")
        if pullback.get("direction") == "LONG" and pullback.get("pullback_volume_contracting") is True:
            score += 12
            factors.append("Retroceso LONG con volumen decreciente (+12)")
            if isinstance(ratio, (int, float)) and ratio <= 0.70:
                score += 3
                factors.append("Contracción de volumen marcada (+3)")
        elif pullback.get("direction") == "SHORT":
            score -= 12
            factors.append("El swing detectado es SHORT, no un retroceso LONG (-12)")
        else:
            score -= 7
            factors.append("El retroceso no confirma contracción de volumen (-7)")
    retest_status = result.get("breakout_retest", {}).get("status")
    if retest_status == "CONFIRMED":
        score += 14
        factors.append("Ruptura + retest + confirmación (+14)")
    elif retest_status == "RETEST_HELD_WAIT_CONFIRMATION":
        score += 7
        factors.append("Retest defendido, falta confirmación (+7)")
    extension = result.get("extension_state")
    if extension == "SEVERE":
        score -= 20
        factors.append("Extensión severa: penaliza perseguir precio (-20)")
    elif extension == "WATCH":
        score -= 7
        factors.append("Extensión moderada: cautela (-7)")
    recent_gaps = result.get("data_quality", {}).get("recent_missing_interval_count", {})
    gap_count = sum(int(v or 0) for v in recent_gaps.values())
    if gap_count:
        penalty = min(12, gap_count * 4)
        score -= penalty
        factors.append(f"Huecos recientes ({gap_count}) (-{penalty})")
    funding = result.get("funding_guard", {})
    if funding.get("high_positive_funding_blocks_long"):
        score -= 5
        factors.append("Funding positivo elevado (-5)")
    score = max(0, min(100, round(score)))
    label = "FAVORABLE_WATCH" if score >= 65 else "MIXED_WATCH" if score >= 45 else "LOW_PRIORITY"
    return {"score": score, "label": label, "factors": factors}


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
    # Analyze a wider positive-momentum pool, then select the best 20 by
    # structure, pullback quality, retest, extension and recent data continuity.
    candidate_pool = min(50, max(args.limit * 2, args.limit))
    candidates, exchange_count, liquid_count, excluded_commodities, excluded_non_crypto_funds, positive_in_liquid = discover_candidates(
        args.limit, args.universe, candidate_pool
    )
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

    # Rank by multi-factor setup quality. A severe WAIT_PULLBACK must not
    # outrank a healthy, aligned and contracting pullback simply by status.
    for item in results:
        quality = setup_quality(item)
        item["setup_quality_score"] = quality["score"]
        item["setup_quality_label"] = quality["label"]
        item["setup_quality_factors"] = quality["factors"]
    ready_results = [x for x in results if x.get("analysis_status") in ("ANALYSIS_READY", "ANALYSIS_READY_WITH_GAPS")]
    failed_results = [x for x in results if x not in ready_results]
    # A candidate with missing recent candles can remain visible for context,
    # but it must never displace a fully continuous candidate in the selected
    # Top 20. If fewer than 20 continuous candidates exist, fill only with
    # gap-affected WAIT/context entries and mark them explicitly.
    for item in ready_results:
        recent = item.get("data_quality", {}).get("recent_missing_interval_count", {})
        gaps = sum(int(v or 0) for v in recent.values())
        item["recent_data_gap_count"] = gaps
        item["data_continuity"] = "CONTINUOUS" if gaps == 0 else "GAPS_PRESENT"
        if gaps:
            item["setup_quality_score"] = max(0, item["setup_quality_score"] - min(25, gaps * 8))
            item["setup_quality_factors"].append(
                f"Penalización adicional por continuidad reciente: {gaps} huecos"
            )
    ready_results.sort(key=lambda x: (
        x.get("data_continuity") != "CONTINUOUS",
        -x.get("setup_quality_score", 0),
        x.get("extension_state") == "SEVERE",
        -x.get("score", 0)
    ))
    selected_results = ready_results[:args.limit]
    screened_out = [
        {"symbol": x.get("symbol"), "analysis_status": x.get("analysis_status"),
         "setup_quality_score": x.get("setup_quality_score"), "reason": x.get("reason")}
        for x in ready_results[args.limit:]
    ] + [
        {"symbol": x.get("symbol"), "analysis_status": x.get("analysis_status"),
         "setup_quality_score": 0, "reason": x.get("reason")}
        for x in failed_results
    ]
    report = {
        "schema_version": "1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "started_at_utc": started.isoformat(),
        "source": "Bitunix public Futures API only; no CoinGecko, no private API key",
        "universe": {
            "eligible_open_usdt_crypto_contracts_above_min_volume": exchange_count,
            "liquid_universe_considered": liquid_count,
            "requested_top": args.limit,
            "candidate_pool_target": candidate_pool,
            "candidate_pool_analyzed": len(results),
            "analyzed": len(results),
            "selected_after_quality_ranking": len(selected_results),
            "screened_out_after_quality_ranking": len(screened_out),
            "ranking_method": "First select positive 24h momentum with minimum liquidity, analyze up to 2x the requested count, then prioritize continuous recent candles before ranking by multi-timeframe trend/MACD, LONG pullback volume contraction, breakout-retest and extension. Heuristic watchlist score, not probability.",
            "positive_momentum_in_analyzed_pool": sum(1 for x in results if x.get("long_momentum_eligible")),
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
        "results": selected_results,
        "screened_out": screened_out,
        "limitations": [
            "Top 20 LONG: analiza hasta 40 candidatos positivos (para limit=20) y selecciona hasta 20 por calidad técnica. Si hay menos de 20 análisis utilizables, publica menos; nunca rellena con activos bajistas, neutrales o análisis fallidos.",
            "setup_quality_score es una puntuación heurística de ordenación, no una probabilidad de ganar ni una rentabilidad esperada.",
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
        "output": args.out, "candidate_pool": len(candidates),
        "analyzed": len(results), "selected": len(selected_results),
        "ready_in_selected": len(selected_results),
        "screened_out": len(screened_out),
        "generated_at_utc": report["generated_at_utc"]
    }, ensure_ascii=False))
    return 0 if results else 2


if __name__ == "__main__":
    sys.exit(main())

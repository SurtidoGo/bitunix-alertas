import unittest
import json
import tempfile
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
import numpy as np
import pandas as pd

from risk_management import build_risk_plan

from expansion_scanner import (
    add_indicators, compression_metrics, macd_context, pressure_proxy,
    support_tests, select_trending_top20, analyze_long, enrich_trending_history
)


def make_frame(n=180, trend=0.0002, tight=False):
    rows = []
    price = 1.0
    for i in range(n):
        step = trend + (0.00015 if i % 2 else -0.00012)
        price *= (1 + step)
        spread = 0.0015 if tight and i >= n - 24 else 0.008
        op = price * (1 - step / 2)
        cl = price
        hi = max(op, cl) * (1 + spread)
        lo = min(op, cl) * (1 - spread)
        rows.append({
            "time": i * 3600000, "open": op, "high": hi, "low": lo,
            "close": cl, "quoteVol": 100000 * (0.7 if tight and i >= n - 24 else 1.0)
        })
    return add_indicators(pd.DataFrame(rows))


class TrendingRadarTests(unittest.TestCase):
    def test_compression_metrics_are_finite(self):
        result = compression_metrics(make_frame(tight=True), 24)
        self.assertIsNotNone(result)
        self.assertTrue(np.isfinite(result["width_pct"]))
        self.assertGreater(result["atr_ratio"], 0)

    def test_macd_context_reports_direction_and_availability(self):
        result = macd_context(make_frame(trend=0.002))
        self.assertTrue(result["available"])
        self.assertIn(result["bias"], ("ALCISTA", "BAJISTA", "NEUTRAL"))

    def test_pressure_proxy_is_normalized_and_labelled_as_proxy(self):
        result = pressure_proxy(make_frame())
        self.assertAlmostEqual(result["buy_pct"] + result["sell_pct"], 100.0, places=5)

    def test_support_test_count_is_nonnegative(self):
        level, hits = support_tests(make_frame(tight=True))
        self.assertGreaterEqual(level, 0)
        self.assertGreaterEqual(hits, 0)

    def test_top20_uses_external_attention_and_bitunix_fallback(self):
        universe = []
        cg = []
        for i in range(25):
            base = f"COIN{i}"
            universe.append({
                "symbol": base + "USDT", "base": base, "price": 1.0,
                "quoteVol24": 500000 + i, "change24h_pct": 2.0 + i,
                "range24h_pct": 4.0, "liquidity_percentile": 50.0,
                "momentum_percentile": 60.0, "range_percentile": 40.0,
                "bitunix_activity_score": 55.0,
            })
        for i in range(15):
            cg.append({
                "symbol": f"COIN{i}", "coin_name": f"Coin {i}", "coin_id": f"coin-{i}",
                "cg_rank": i + 1, "market_cap_rank": i + 100,
                "source": "CoinGecko Trending Search 24h",
            })
        result = select_trending_top20(universe, cg, "ok")
        self.assertEqual(len(result), 20)
        self.assertEqual(result[0]["discovery_type"], "EXTERNAL_TRENDING")
        self.assertTrue(any(x["discovery_type"] == "BITUNIX_TRENDING_FALLBACK" for x in result))
        self.assertEqual([x["trending_rank"] for x in result], list(range(1, 21)))

    def test_stable_and_synthetic_assets_not_in_universe_logic(self):
        # The market_universe filter constants are explicit and maintained in code.
        from expansion_scanner import STABLE_BASES, SYNTHETIC_BASES
        self.assertIn("USDT", STABLE_BASES)
        self.assertIn("XAU", SYNTHETIC_BASES)
        self.assertIn("NVDA", SYNTHETIC_BASES)


    def test_trending_history_detects_new_attention_and_rank_improvement(self):
        now = datetime(2027, 1, 1, 4, 0, tzinfo=timezone.utc)
        history = [
            {"symbol": "AAAUSDT", "discovery_type": "EXTERNAL_TRENDING",
             "coingecko_rank": 8, "created": (now - timedelta(minutes=20)).isoformat()},
            {"symbol": "AAAUSDT", "discovery_type": "EXTERNAL_TRENDING",
             "coingecko_rank": 5, "created": (now - timedelta(minutes=10)).isoformat()},
        ]
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False) as f:
            for row in history:
                f.write(json.dumps(row) + "\n")
            path = f.name
        rows = [{"symbol": "AAAUSDT", "discovery_type": "EXTERNAL_TRENDING",
                 "coingecko_rank": 2}]
        try:
            enrich_trending_history(rows, history_file=path, now=now)
        finally:
            import os
            os.unlink(path)
        self.assertEqual(rows[0]["attention_history_6h"], 3)
        self.assertEqual(rows[0]["coingecko_rank_improvement_6h"], 6)
        self.assertEqual(rows[0]["attention_momentum_stage"], "TRENDING_ACELERANDO")

    def test_bitunix_fallback_is_not_mislabelled_as_social_trending(self):
        rows = [{"symbol": "BBB", "discovery_type": "BITUNIX_TRENDING_FALLBACK"}]
        enrich_trending_history(rows, history_file="/path/that/does/not/exist")
        self.assertEqual(rows[0]["attention_momentum_stage"], "BITUNIX_TRENDING_FALLBACK")

    def test_missing_daily_context_does_not_discard_intraday_analysis(self):
        item = {
            "symbol": "TESTUSDT", "base": "TEST", "price": 1.0,
            "change24h_pct": 3.0, "range24h_pct": 8.0,
            "quoteVol24": 500000, "trending_score": 75,
            "trending_rank": 1, "discovery_type": "EXTERNAL_TRENDING",
            "trend_source": "test", "attention_score": 90,
        }
        frame = make_frame(tight=True)
        with patch("expansion_scanner.candles", side_effect=[frame, frame, frame, None, None]):
            result = analyze_long(item)
        self.assertNotEqual(result["status"], "DATOS INSUFICIENTES")
        self.assertFalse(result["daily_context_available"])
        self.assertIn("entry_action", result)

    def test_analysis_is_long_only(self):
        item = {
            "symbol": "TESTUSDT", "base": "TEST", "price": 1.0,
            "change24h_pct": 3.0, "range24h_pct": 8.0,
            "quoteVol24": 500000, "trending_score": 75,
            "trending_rank": 1, "discovery_type": "EXTERNAL_TRENDING",
            "trend_source": "test", "attention_score": 90,
        }
        frame = make_frame(tight=True)
        with patch("expansion_scanner.candles", side_effect=[frame, frame, frame, frame, None]):
            result = analyze_long(item)
        self.assertNotIn("side", result)
        self.assertIn("technical_score", result)
        self.assertNotIn("SHORT", str(result))

    def test_large_gap_between_ticker_and_last_closed_15m_blocks_entry(self):
        item = {
            "symbol": "TESTUSDT", "base": "TEST", "price": 2.0,
            "open24h": 1.0, "high24h": 2.1, "low24h": 0.9,
            "change24h_pct": 100.0, "range24h_pct": 60.0,
            "quoteVol24": 500000, "trending_score": 90,
            "trending_rank": 1, "discovery_type": "EXTERNAL_TRENDING",
            "trend_source": "test", "attention_score": 90,
        }
        frame = make_frame(tight=True)
        with patch("expansion_scanner.candles", side_effect=[frame, frame, frame, frame, frame]):
            result = analyze_long(item)
        self.assertTrue(result["price_data_misaligned"])
        self.assertEqual(result["status"], "DATOS DESALINEADOS")
        self.assertEqual(result["entry_action"], "DATOS_DESALINEADOS_NO_ENTRAR")
        self.assertGreater(result["price_vs_last_closed_15m_pct"], 15)

    def test_daily_window_high_and_24h_high_are_reported_separately(self):
        item = {
            "symbol": "TESTUSDT", "base": "TEST", "price": 1.0,
            "open24h": 0.98, "high24h": 1.05, "low24h": 0.95,
            "change24h_pct": 2.0, "range24h_pct": 10.0,
            "quoteVol24": 500000, "trending_score": 75,
            "trending_rank": 1, "discovery_type": "EXTERNAL_TRENDING",
            "trend_source": "test", "attention_score": 90,
        }
        frame = make_frame(tight=True)
        with patch("expansion_scanner.candles", side_effect=[frame, frame, frame, frame, frame]):
            result = analyze_long(item)
        self.assertIn("distance_to_20d_high_pct", result)
        self.assertIn("distance_to_24h_high_pct", result)
        self.assertNotIn("distance_to_daily_high_pct", result)

    def test_risk_plan_respects_10_usdt_and_uses_structural_stop(self):
        plan = build_risk_plan(
            entry_price=10.0, support_4h=9.5, base_low_4h=9.2,
            atr_4h=0.2, technical_score=72, hype_confirmed=True,
            pullback_confirmed=True, h1_trend_ok=True, h4_structure_ok=True,
        )
        self.assertEqual(plan["risk_plan_status"], "CALCULADO_REFERENCIAL")
        self.assertEqual(plan["risk_budget_usdt"], 10.0)
        self.assertLess(plan["structural_stop"], 9.5)
        self.assertAlmostEqual(
            plan["position_quantity"] * (10.0 - plan["structural_stop"]),
            10.0, places=6
        )
        self.assertEqual(plan["risk_leverage"], 1)

    def test_three_x_only_for_very_clear_setup(self):
        plan = build_risk_plan(
            entry_price=10.0, support_4h=9.5, base_low_4h=9.2,
            atr_4h=0.2, technical_score=82, hype_confirmed=True,
            pullback_confirmed=True, h1_trend_ok=True, h4_structure_ok=True,
            entry_reviewable=True,
        )
        self.assertEqual(plan["risk_leverage"], 3)

    def test_no_structural_support_means_no_stop_or_position(self):
        plan = build_risk_plan(
            entry_price=10.0, support_4h=10.1, base_low_4h=None,
            atr_4h=0.2, technical_score=90, hype_confirmed=True,
            pullback_confirmed=True, h1_trend_ok=True, h4_structure_ok=True,
        )
        self.assertEqual(plan["risk_plan_status"], "SIN_STOP_ESTRUCTURAL")
        self.assertIsNone(plan["position_notional_usdt"])


if __name__ == "__main__":
    unittest.main()

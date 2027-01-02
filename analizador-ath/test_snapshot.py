import importlib.util
import pathlib
import unittest
from unittest.mock import patch

MODULE = pathlib.Path(__file__).with_name("snapshot.py")
SPEC = importlib.util.spec_from_file_location("ath_snapshot", MODULE)
ath = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ath)


def candle(i, o, h, l, c, v=1000):
    return {"time": i * 900000, "open": o, "high": h, "low": l, "close": c,
            "base_volume": v / max(c, 1), "quote_volume": v}


class AnalyzerTests(unittest.TestCase):
    def test_cluster_levels_groups_nearby_prices(self):
        levels = ath.cluster_levels([
            {"price": 100, "time": 1}, {"price": 100.2, "time": 2},
            {"price": 105, "time": 3}
        ], 0.005)
        self.assertEqual(len(levels), 2)
        self.assertEqual(levels[0]["touches"], 2)

    def test_macd_reports_bullish_and_bearish_momentum(self):
        rising = [float(i) for i in range(1, 80)]
        falling = [float(100 - i) for i in range(80)]
        self.assertEqual(ath.macd_summary(rising)["state"], "BULLISH")
        self.assertEqual(ath.macd_summary(falling)["state"], "BEARISH")
        self.assertIn(ath.macd_summary(rising)["signal_state"], ("BULLISH", "BEARISH", "NEUTRAL"))
        self.assertEqual(ath.macd_summary([1, 2, 3])["state"], "INSUFFICIENT_DATA")

    def test_trend_state_includes_macd_and_sma_slopes(self):
        rows = [candle(i, 10 + i, 11 + i, 9 + i, 10.5 + i) for i in range(80)]
        result = ath.trend_state(rows)
        self.assertEqual(result["state"], "BULLISH")
        self.assertEqual(result["macd_state"], "BULLISH")
        self.assertIn(result["macd_signal_state"], ("BULLISH", "BEARISH", "NEUTRAL"))
        self.assertIsNotNone(result["sma20_slope_pct_5_bars"])
        self.assertIsNotNone(result["macd"]["histogram"])

    def test_trend_state_exposes_recent_or_approaching_sma_cross(self):
        flat_then_rising = [candle(i, 100, 101, 99, 100) for i in range(80)]
        for i, close in enumerate([102, 104, 106, 108, 110], start=80):
            flat_then_rising.append(candle(i, close-0.2, close+0.5, close-0.5, close))
        result = ath.trend_state(flat_then_rising)
        cross = result['moving_average_cross']
        self.assertIn(cross['status'], ('RECENT_BULLISH_CROSS', 'BULLISH_CROSS_ESTABLISHED'))
        self.assertEqual(cross['direction'], 'BULLISH')
        self.assertTrue(cross['recent_cross'])
        self.assertLessEqual(cross['bars_since_cross'], 5)

    def test_moving_average_cross_reports_insufficient_history(self):
        rows = [candle(i, 10, 11, 9, 10) for i in range(40)]
        cross = ath.moving_average_cross_status(rows)
        self.assertEqual(cross['status'], 'INSUFFICIENT_DATA')
        self.assertFalse(cross['near_cross'])
    def test_structure_returns_support_and_resistance(self):
        rows = []
        prices = [10, 11, 10, 12, 10, 11, 10, 13, 11, 12, 11, 14]
        for i, p in enumerate(prices):
            rows.append(candle(i, p, p + .3, p - .3, p + .05))
        result = ath.structure(rows)
        self.assertIn("supports", result)
        self.assertIn("resistances", result)
        self.assertIn("order_blocks", result)
        self.assertIn("liquidity_pools", result)

    def test_volume_uses_robust_relative_volume_and_does_not_call_doji_buying(self):
        rows = [candle(i, 10, 10.2, 9.8, 10, 1000) for i in range(23)]
        rows.append(candle(23, 10, 11, 9, 10, 5000))
        result = ath.volume_diagnostics(rows)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["latest_candle"]["relative_volume"], 5.0)
        self.assertEqual(result["latest_candle"]["close_location_pct"], 50.0)
        self.assertFalse(result["bullish_recovery_confirmed"])
        self.assertEqual(result["effort_vs_result"], "HIGH_VOLUME_LOW_PROGRESS")
        self.assertIn("no son CVD", " ".join(result["limitations"]))

    def test_volume_identifies_lower_volume_retracement_candidate(self):
        rows = []
        for i in range(8):
            rows.append(candle(i, 10, 10.2, 9.8, 10.05, 1000))
        for i in range(8):
            rows.append(candle(8+i, 10, 10.2, 9.8, 10.05, 1000))
        for i in range(4):
            p = 10.0 + i * 0.8
            rows.append(candle(16+i, p, p+0.9, p-0.1, p+0.7, 3000))
        for i in range(4):
            p = 12.4 - i * 0.2
            rows.append(candle(20+i, p, p+0.1, p-0.5, p-0.3, 700))
        result = ath.volume_diagnostics(rows)
        self.assertEqual(result["swing_volume_analysis"]["status"], "PULLBACK_CANDIDATE")
        self.assertEqual(result["swing_volume_analysis"]["direction"], "LONG")
        self.assertTrue(result["swing_volume_analysis"]["pullback_volume_contracting"])

    def test_volume_rejects_missing_or_zero_quote_volume(self):
        rows = [candle(i, 10, 10.2, 9.8, 10.05, 0) for i in range(24)]
        result = ath.volume_diagnostics(rows)
        self.assertEqual(result["status"], "INVALID_VOLUME")

    def test_breakout_requires_high_volume_retest_and_follow_through(self):
        rows = [candle(i, 10, 10.2, 9.8, 10.05, 1000) for i in range(30)]
        rows.append(candle(30, 10.1, 11.2, 10.0, 11.0, 3000))
        rows.append(candle(31, 10.25, 10.45, 10.18, 10.3, 1000))
        rows.append(candle(32, 10.35, 10.7, 10.3, 10.65, 1800))
        result = ath.volume_diagnostics(rows)
        self.assertEqual(result["breakout_retest"]["status"], "CONFIRMED")
        self.assertGreaterEqual(result["breakout_retest"]["breakout_relative_volume"], 1.5)

    def test_funding_context_uses_current_rate_and_history_without_claiming_long_short_ratio(self):
        current = [{"symbol": "MAGMAUSDT", "fundingRate": "0.2",
                    "fundingInterval": 8, "nextFundingTime": "1800000000000",
                    "markPrice": "3.5", "indexPrice": "3.49", "lastPrice": "3.51"}]
        history = [{"fundingRate": "0.0004", "fundingTime": "1799990000000"},
                   {"fundingRate": "0.0008", "fundingTime": "1799995000000"}]
        with patch.object(ath, "get_json", side_effect=[current, history]):
            result = ath.funding_context("MAGMAUSDT")
        self.assertEqual(result["positioning_proxy"], "LONGS_PAY_SHORTS")
        self.assertEqual(result["extremity_heuristic"], "HIGH_POSITIVE")
        self.assertEqual(result["current_funding_rate"], 0.002)
        self.assertEqual(result["current_funding_rate_pct"], 0.2)
        self.assertEqual(result["estimated_funding_cost_per_100_usdt_if_rate_unchanged"], 0.2)
        self.assertEqual(result["estimated_cost_by_notional_usdt_if_rate_unchanged"]["20"], 0.04)
        self.assertEqual(result["history_count"], 2)
        self.assertEqual(result["history_max_rate_pct"], 0.0008)
        self.assertIn("bitunix.com/api-docs", result["source_documentation"])
        self.assertIn("ratio real", " ".join(result["limitations"]).lower())

    def test_bitunix_funding_percent_is_not_misread_as_decimal_fraction(self):
        current = [{"symbol": "MAGMAUSDT", "fundingRate": "0.027629",
                    "fundingInterval": 4, "nextFundingTime": "1800000000000"}]
        with patch.object(ath, "get_json", side_effect=[current, []]):
            result = ath.funding_context("MAGMAUSDT")
        self.assertEqual(result["raw_funding_rate_pct_from_bitunix"], 0.027629)
        self.assertAlmostEqual(result["current_funding_rate"], 0.00027629)
        self.assertAlmostEqual(result["current_funding_rate_pct"], 0.027629)
        self.assertAlmostEqual(result["estimated_funding_cost_per_100_usdt_if_rate_unchanged"], 0.027629)
        self.assertFalse(result["extremity_heuristic"] == "HIGH_POSITIVE")

    def test_funding_context_falls_back_to_batch_endpoint(self):
        batch = [{"symbol": "MAGMAUSDT", "fundingRate": "0.0004",
                  "fundingInterval": 8, "nextFundingTime": "1800000000000"}]
        with patch.object(ath, "get_json", side_effect=[
            ath.DataError("single endpoint unavailable"), batch, []
        ]) as request:
            result = ath.funding_context("MAGMAUSDT")
        self.assertEqual(result["current_rate_source"], "BATCH_ENDPOINT_FALLBACK")
        self.assertEqual(result["positioning_proxy"], "LONGS_PAY_SHORTS")
        self.assertEqual(request.call_count, 3)

    def test_funding_context_uses_public_websocket_price_channel_as_fallback(self):
        ws_price = {
            "fr": "0.0008", "mp": "3.4", "ip": "3.39",
            "ft": "2027-01-02T00:00:00Z", "nft": "2027-01-02T08:00:00Z"
        }
        with patch.object(ath, "get_json", side_effect=[
            ath.DataError("single down"), ath.DataError("batch down"),
            ath.DataError("history down")
        ]):
            result = ath.funding_context("MAGMAUSDT", websocket_price=ws_price, last_price=3.41)
        self.assertEqual(result["current_rate_source"], "PUBLIC_WEBSOCKET_PRICE_CHANNEL")
        self.assertEqual(result["funding_interval_hours"], 8)
        self.assertEqual(result["last_price"], 3.41)
        self.assertEqual(result["positioning_proxy"], "LONGS_PAY_SHORTS")
        self.assertEqual(result["history_status"], "UNAVAILABLE")

    def test_funding_context_keeps_current_rate_when_history_endpoint_fails(self):
        current = [{"symbol": "MAGMAUSDT", "fundingRate": "-0.0002",
                    "fundingInterval": 4, "nextFundingTime": "1800000000000"}]
        with patch.object(ath, "get_json", side_effect=[current, RuntimeError("history down")]):
            result = ath.funding_context("MAGMAUSDT")
        self.assertEqual(result["positioning_proxy"], "SHORTS_PAY_LONGS")
        self.assertEqual(result["history_status"], "UNAVAILABLE")
        self.assertEqual(result["history_count"], 0)

    def test_order_book_context_calculates_spread_and_depth_imbalance(self):
        book = {
            "asks": [[100.1, 5], [100.5, 10]],
            "bids": [[99.9, 10], [99.5, 5]]
        }
        with patch.object(ath, "get_json", return_value=book):
            result = ath.order_book_context("MAGMAUSDT")
        self.assertAlmostEqual(result["spread_pct"], 0.2, places=4)
        self.assertEqual(result["depth_by_band"]["0.1_pct"]["side"], "BID_DEPTH_DOMINANT")
        self.assertGreater(result["depth_by_band"]["0.1_pct"]["imbalance"], 0)

    def test_trade_flow_snapshot_aggregates_reported_buy_sell_sides(self):
        trades = []
        for i in range(15):
            trades.append({"p": "10", "v": "1", "s": "buy", "t": f"2027-01-01T00:00:{i:02d}Z"})
        for i in range(5):
            trades.append({"p": "10", "v": "1", "s": "sell", "t": f"2027-01-01T00:01:{i:02d}Z"})
        result = ath.aggregate_trade_flow(trades, 12)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["trade_count"], 20)
        self.assertEqual(result["buy_side_quote_volume"], 150.0)
        self.assertEqual(result["sell_side_quote_volume"], 50.0)
        self.assertEqual(result["side_balance"], "BUY_SIDE_DOMINANT")

    def test_trade_flow_marks_small_sample_as_unreliable(self):
        result = ath.aggregate_trade_flow([{"p": "2", "v": "3", "s": "buy"}], 12)
        self.assertEqual(result["status"], "LOW_SAMPLE")
        self.assertEqual(result["side_balance"], "LOW_SAMPLE")

    def test_extension_guard_uses_live_price_not_stale_timeframe_close(self):
        structures = {
            "1h": {"last_price": 115, "supports": [], "resistances": [], "atr": 1},
            "15m": {"last_price": 115, "supports": [], "resistances": [], "atr": 1}
        }
        trends = {
            "1d": {"state": "BULLISH", "sma20": 100, "price_vs_sma20_pct": 40},
            "4h": {"state": "BULLISH", "sma20": 100, "price_vs_sma20_pct": 40},
            "1h": {"state": "MIXED"}, "15m": {"state": "MIXED"}
        }
        plan = ath.make_plan(
            structures, trends, {"volume_state_proxy": "UNAVAILABLE"},
            live_price=115
        )
        guard = plan["extension_guard"]
        self.assertEqual(guard["daily_price_vs_sma20_pct"], 15.0)
        self.assertEqual(guard["four_hour_price_vs_sma20_pct"], 15.0)
        self.assertFalse(guard["is_overextended"])
        self.assertTrue(guard["watch_only"])

    def test_live_price_does_not_fall_back_to_stale_extension_when_sma_missing(self):
        structures = {
            "1h": {"last_price": 100, "supports": [], "resistances": [], "atr": 1},
            "15m": {"last_price": 100, "supports": [], "resistances": [], "atr": 1}
        }
        trends = {
            "1d": {"state": "BULLISH", "sma20": None, "price_vs_sma20_pct": 80},
            "4h": {"state": "BULLISH", "sma20": None, "price_vs_sma20_pct": 80},
            "1h": {"state": "MIXED"}, "15m": {"state": "MIXED"}
        }
        plan = ath.make_plan(
            structures, trends, {"volume_state_proxy": "UNAVAILABLE"},
            live_price=100
        )
        guard = plan["extension_guard"]
        self.assertIsNone(guard["daily_price_vs_sma20_pct"])
        self.assertIsNone(guard["four_hour_price_vs_sma20_pct"])
        self.assertFalse(guard["is_overextended"])

    def test_insufficient_history_does_not_produce_entry(self):
        structures = {
            "4h": {"last_price": 100, "supports": [], "resistances": [], "atr": 1},
            "1h": {"last_price": 100, "supports": [], "resistances": [], "atr": 1},
            "15m": {"last_price": 100, "supports": [], "resistances": [], "atr": 1},
            "1d": {"last_price": 100, "supports": [], "resistances": [], "atr": 1},
        }
        trends = {tf: {"state": "MIXED"} for tf in ("1d", "4h", "1h", "15m")}
        plan = ath.make_plan(structures, trends, {"pullback_volume_contracting": False})
        self.assertEqual(plan["decision"], "WAIT")
        self.assertIsNone(plan["entry_zone"])


    def test_plan_waits_when_sma_structure_is_bullish_but_macd_is_bearish(self):
        structures = {
            "1h": {"last_price": 100, "supports": [], "resistances": [], "atr": 1},
            "15m": {"last_price": 100, "supports": [], "resistances": [], "atr": 1}
        }
        trends = {
            "1d": {"state": "BULLISH", "macd_state": "BULLISH", "macd_signal_state": "BEARISH"},
            "4h": {"state": "BULLISH", "macd_state": "BULLISH", "macd_signal_state": "BULLISH"},
            "1h": {"state": "BULLISH"}, "15m": {"state": "BULLISH"}
        }
        plan = ath.make_plan(structures, trends, {"pullback_volume_contracting": False})
        self.assertEqual(plan["decision"], "WAIT")
        self.assertEqual(plan["bias"], "MIXED_OR_NO_LONG_BIAS")
        self.assertIn("MACD", plan["reason"])

    def test_plan_blocks_long_when_positive_funding_is_extreme(self):
        structures = {
            "1h": {"last_price": 100.5,
                   "supports": [{"zone_low": 99.5, "zone_high": 100.0}],
                   "resistances": [{"zone_low": 105, "zone_high": 106, "price": 105.5}],
                   "atr": 1},
            "15m": {"last_price": 100.5, "supports": [], "resistances": [], "atr": 1}
        }
        trends = {
            "1d": {"state": "BULLISH", "macd_state": "BULLISH",
                   "macd_signal_state": "BULLISH", "price_vs_sma20_pct": 5},
            "4h": {"state": "BULLISH", "macd_state": "BULLISH",
                   "macd_signal_state": "BULLISH", "price_vs_sma20_pct": 3},
            "1h": {"state": "BULLISH"}, "15m": {"state": "BULLISH"}
        }
        plan = ath.make_plan(
            structures, trends, {"volume_state_proxy": "POSITIVE_PARTICIPATION_PROXY"},
            {"volume_state_proxy": "POSITIVE_PARTICIPATION_PROXY"},
            {"volume_state_proxy": "POSITIVE_PARTICIPATION_PROXY"},
            {"current_funding_rate": 0.002, "funding_interval_hours": 4,
             "positioning_proxy": "LONGS_PAY_SHORTS"}
        )
        self.assertEqual(plan["decision"], "WAIT")
        self.assertEqual(plan["actionability"], "NOT_ACTIONABLE_HIGH_POSITIVE_FUNDING")
        self.assertTrue(plan["funding_guard"]["high_positive_funding_blocks_long"])

    def test_plan_blocks_long_review_when_4h_volume_proxy_is_bearish(self):
        structures = {
            "1h": {"last_price": 100.5,
                   "supports": [{"zone_low": 99.5, "zone_high": 100.0}],
                   "resistances": [{"zone_low": 105, "zone_high": 106, "price": 105.5}],
                   "atr": 1},
            "15m": {"last_price": 100.5, "supports": [], "resistances": [], "atr": 1}
        }
        trends = {
            "1d": {"state": "BULLISH", "macd_state": "BULLISH",
                   "macd_signal_state": "BULLISH", "price_vs_sma20_pct": 5},
            "4h": {"state": "BULLISH", "macd_state": "BULLISH",
                   "macd_signal_state": "BULLISH", "price_vs_sma20_pct": 3},
            "1h": {"state": "BULLISH"}, "15m": {"state": "BULLISH"}
        }
        vol = {
            "swing_volume_analysis": {"status": "PULLBACK_CANDIDATE", "direction": "LONG",
                                      "pullback_volume_contracting": True},
            "bullish_recovery_confirmed": True, "support_retest_held": True,
            "volume_state_proxy": "POSITIVE_PARTICIPATION_PROXY",
            "breakout_retest": {"status": "NOT_CONFIRMED"}
        }
        plan = ath.make_plan(
            structures, trends, vol,
            {"volume_state_proxy": "POSITIVE_PARTICIPATION_PROXY"},
            {"volume_state_proxy": "NEGATIVE_PARTICIPATION_PROXY"}
        )
        self.assertEqual(plan["decision"], "WAIT")
        self.assertFalse(plan["volume_evidence"]["higher_timeframe_volume_not_bearish"])
        self.assertEqual(plan["volume_evidence"]["4h_volume_state_proxy"], "NEGATIVE_PARTICIPATION_PROXY")

    def test_plan_waits_for_pullback_when_price_is_overextended_from_daily_sma20(self):
        structures = {
            "1h": {"last_price": 100, "supports": [], "resistances": [], "atr": 1},
            "15m": {"last_price": 100, "supports": [], "resistances": [], "atr": 1}
        }
        trends = {
            "1d": {"state": "BULLISH", "macd_state": "BULLISH",
                   "macd_signal_state": "BULLISH", "price_vs_sma20_pct": 35},
            "4h": {"state": "BULLISH", "macd_state": "BULLISH",
                   "macd_signal_state": "BULLISH", "price_vs_sma20_pct": 5},
            "1h": {"state": "BULLISH"}, "15m": {"state": "BULLISH"}
        }
        plan = ath.make_plan(structures, trends, {"pullback_volume_contracting": True})
        self.assertEqual(plan["decision"], "WAIT_PULLBACK")
        self.assertEqual(plan["actionability"], "NOT_ACTIONABLE_OVEREXTENDED_WAITING_FOR_PULLBACK")
        self.assertTrue(plan["extension_guard"]["is_overextended"])
        self.assertIsNone(plan["entry_zone"])

    def test_recent_gap_count_detects_missing_bars_in_latest_window(self):
        rows = [candle(i, 10, 11, 9, 10.5) for i in [0, 1, 2, 4, 5, 8]]
        self.assertEqual(ath.count_recent_gaps(rows, "15m", 6), 3)
        missing = ath.missing_interval_times(rows, "15m")
        self.assertEqual(len(missing), 3)
        self.assertTrue(missing[0].endswith("00:45:00+00:00"))

    def test_recent_data_gap_guard_clears_all_trade_levels(self):
        plan = {
            "decision": "SETUP_IN_REVIEW",
            "actionability": "MANUAL_REVIEW_REQUIRED_NOT_AN_ORDER",
            "entry_zone": {"low": 10, "high": 11},
            "stop_loss_reference": 9, "take_profit_1": 12,
            "take_profit_2": 13, "invalidation": "close below 9"
        }
        guarded = ath.apply_recent_gap_guard(plan, {
            "15m_last_16_bars": 1, "1h_last_6_bars": 0, "4h_last_3_bars": 0
        })
        self.assertEqual(guarded["decision"], "WAIT")
        self.assertEqual(guarded["actionability"], "BLOCKED_RECENT_DATA_GAPS")
        self.assertIsNone(guarded["entry_zone"])
        self.assertIsNone(guarded["stop_loss_reference"])
        self.assertIsNone(guarded["take_profit_1"])
        self.assertIsNone(guarded["take_profit_2"])

    def test_fetch_klines_continues_after_a_short_page(self):
        step = ath.INTERVAL_MS["15m"]
        now_ms = 1_800_000_000_000
        end = (now_ms // step) * step

        def api_rows(times):
            return [{
                "time": t, "open": "10", "high": "11", "low": "9",
                "close": "10.5", "baseVol": "100", "quoteVol": "1000"
            } for t in times]

        newest = api_rows([end - step * i for i in range(1, 6)])
        older_end = end - step * 5
        older = api_rows([older_end - step * i for i in range(1, 6)])

        with patch.object(ath.time, "time", return_value=now_ms / 1000), \
             patch.object(ath, "get_json", side_effect=[newest, older, []]) as request:
            candles = ath.fetch_klines("MAGMAUSDT", "15m", 7)

        self.assertEqual(len(candles), 10)
        self.assertEqual(request.call_count, 3)
        self.assertLess(candles[0]["time"], candles[-1]["time"])

    def test_fetch_klines_caps_pathological_short_page_responses(self):
        step = ath.INTERVAL_MS["15m"]
        now_ms = (1_800_000_000_000 // step) * step
        one_row = [{
            "time": now_ms - step, "open": "10", "high": "11", "low": "9",
            "close": "10.5", "baseVol": "100", "quoteVol": "1000"
        }]
        with patch.object(ath.time, "time", return_value=now_ms / 1000), \
             patch.object(ath, "get_json", return_value=one_row) as request:
            with self.assertRaises(ath.DataError):
                ath.fetch_klines("MAGMAUSDT", "15m", 2)
        self.assertLessEqual(request.call_count, 10)

    def test_fetch_klines_trims_rows_older_than_requested_window(self):
        step = ath.INTERVAL_MS["15m"]
        now_ms = (1_800_000_000_000 // step) * step
        cutoff = now_ms - 7 * 86_400_000
        times = [cutoff - step] + [cutoff + step * i for i in range(8)]
        rows = [{
            "time": ts, "open": "10", "high": "11", "low": "9",
            "close": "10.5", "baseVol": "100", "quoteVol": "1000"
        } for ts in times]
        with patch.object(ath.time, "time", return_value=now_ms / 1000), \
             patch.object(ath, "get_json", side_effect=[rows, []]):
            candles = ath.fetch_klines("MAGMAUSDT", "15m", 7)
        self.assertEqual(len(candles), 8)
        self.assertGreaterEqual(candles[0]["time"], cutoff)

    def test_structure_uses_live_reference_without_losing_closed_close(self):
        rows = [candle(i, 10 + i, 10.3 + i, 9.7 + i, 10.05 + i) for i in range(12)]
        result = ath.structure(rows, reference_price=30.0)
        self.assertEqual(result["last_price"], 30.0)
        self.assertEqual(result["last_closed_candle_close"], rows[-1]["close"])
        self.assertEqual(result["price_reference"], "LIVE_TICKER")
        self.assertIsNotNone(result["live_vs_last_close_pct"])


if __name__ == "__main__":
    unittest.main()

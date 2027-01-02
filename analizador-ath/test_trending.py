import unittest
import json
from unittest.mock import patch

import snapshot
import trending


class TrendingScannerTests(unittest.TestCase):
    def test_commodity_contracts_are_excluded_by_exact_underlying(self):
        for symbol, base in (
            ("NATGASUSDT", "NATGAS"), ("CLUSDT", "CL"),
            ("BZUSDT", "BZ"), ("XAUUSDT", "XAU"),
            ("GOLDUSDT", "GOLD"), ("BRENTUSDT", "BRENT")
        ):
            excluded, reason = trending.is_commodity_contract(symbol, {"base": base})
            self.assertTrue(excluded, symbol)
            self.assertTrue(reason)

    def test_commodity_metadata_is_excluded(self):
        excluded, reason = trending.is_commodity_contract(
            "ABCUSDT", {"base": "ABC", "category": "Precious Metal"}
        )
        self.assertTrue(excluded)
        self.assertEqual(reason, "commodity_metadata")

    def test_crypto_ticker_with_unrelated_name_is_not_excluded(self):
        excluded, reason = trending.is_commodity_contract(
            "BANUSDT", {"base": "BAN", "category": "Crypto"}
        )
        self.assertFalse(excluded)
        self.assertIsNone(reason)
        gas_excluded, gas_reason = trending.is_commodity_contract(
            "GASUSDT", {"base": "GAS", "category": "Crypto"}
        )
        self.assertFalse(gas_excluded)
        self.assertIsNone(gas_reason)

    def test_top20_never_fills_with_negative_or_flat_assets_and_excludes_commodities(self):
        tickers = [
            {"symbol": "BANUSDT", "lastPrice": "1.2", "open": "1.0", "quoteVol": "5000000", "baseVol": "1", "high": "1.3", "low": "0.9"},
            {"symbol": "BTCUSDT", "lastPrice": "101", "open": "100", "quoteVol": "9000000", "baseVol": "1", "high": "102", "low": "99"},
            {"symbol": "ETHUSDT", "lastPrice": "99", "open": "100", "quoteVol": "8000000", "baseVol": "1", "high": "101", "low": "98"},
            {"symbol": "NATGASUSDT", "lastPrice": "3", "open": "2.8", "quoteVol": "7000000", "baseVol": "1", "high": "3.1", "low": "2.7"},
            {"symbol": "CLUSDT", "lastPrice": "91", "open": "90", "quoteVol": "6000000", "baseVol": "1", "high": "92", "low": "89"},
            {"symbol": "SOXSUSDT", "lastPrice": "25", "open": "20", "quoteVol": "5000000", "baseVol": "1", "high": "26", "low": "19"},
            {"symbol": "LOWVOLUSDT", "lastPrice": "1.2", "open": "1.0", "quoteVol": "100000", "baseVol": "1", "high": "1.3", "low": "0.9"},
        ]
        pairs = [
            {"symbol": "BANUSDT", "base": "BAN", "quote": "USDT", "symbolStatus": "OPEN"},
            {"symbol": "BTCUSDT", "base": "BTC", "quote": "USDT", "symbolStatus": "OPEN"},
            {"symbol": "ETHUSDT", "base": "ETH", "quote": "USDT", "symbolStatus": "OPEN"},
            {"symbol": "NATGASUSDT", "base": "NATGAS", "quote": "USDT", "symbolStatus": "OPEN"},
            {"symbol": "CLUSDT", "base": "CL", "quote": "USDT", "symbolStatus": "OPEN"},
            {"symbol": "SOXSUSDT", "base": "SOXS", "quote": "USDT", "symbolStatus": "OPEN"},
            {"symbol": "LOWVOLUSDT", "base": "LOWVOL", "quote": "USDT", "symbolStatus": "OPEN"},
        ]
        with patch.object(snapshot, "get_json", side_effect=[tickers, pairs]):
            ranked, exchange_count, liquid_count, excluded, excluded_funds, positive_count = trending.discover_candidates(20, 100)
        self.assertEqual([x["symbol"] for x in ranked], ["BANUSDT", "BTCUSDT"])
        self.assertEqual(exchange_count, 3)
        self.assertEqual(liquid_count, 3)
        self.assertEqual([x["symbol"] for x in excluded], ["NATGASUSDT", "CLUSDT"])
        self.assertEqual([x["symbol"] for x in excluded_funds], ["SOXSUSDT"])
        self.assertEqual(positive_count, 2)
        self.assertTrue(all(x["change_24h_pct"] > 0 for x in ranked))
        self.assertTrue(all(x["long_momentum_eligible"] for x in ranked))

    def test_quality_prefers_healthy_long_pullback_over_severely_extended_wait(self):
        healthy = {
            "analysis_status": "ANALYSIS_READY",
            "trend_states": {"1d": "BULLISH", "4h": "BULLISH", "1h": "BULLISH", "15m": "BULLISH"},
            "trend_details": {
                "1d": {"macd_state": "BULLISH", "macd_signal_state": "BULLISH"},
                "4h": {"macd_state": "BULLISH", "macd_signal_state": "BULLISH"}
            },
            "pullback_volume": {
                "status": "PULLBACK_CANDIDATE", "direction": "LONG",
                "pullback_volume_contracting": True, "pullback_to_impulse_volume_ratio": 0.62
            },
            "breakout_retest": {"status": "RETEST_HELD_WAIT_CONFIRMATION"},
            "extension_state": "NORMAL",
            "data_quality": {"recent_missing_interval_count": {
                "15m_last_16_bars": 0, "1h_last_6_bars": 0, "4h_last_3_bars": 0
            }}
        }
        extended = {
            "analysis_status": "ANALYSIS_READY_WITH_GAPS",
            "trend_states": {"1d": "MIXED", "4h": "BULLISH", "1h": "MIXED", "15m": "MIXED"},
            "trend_details": {
                "1d": {"macd_state": "BEARISH", "macd_signal_state": "BEARISH"},
                "4h": {"macd_state": "MIXED", "macd_signal_state": "MIXED"}
            },
            "pullback_volume": {
                "status": "PULLBACK_CANDIDATE", "direction": "SHORT",
                "pullback_volume_contracting": True, "pullback_to_impulse_volume_ratio": 0.54
            },
            "breakout_retest": {"status": "NO_RECENT_CONFIRMED_BREAKOUT"},
            "extension_state": "SEVERE",
            "data_quality": {"recent_missing_interval_count": {
                "15m_last_16_bars": 0, "1h_last_6_bars": 0, "4h_last_3_bars": 0
            }}
        }
        self.assertGreater(
            trending.setup_quality(healthy)["score"],
            trending.setup_quality(extended)["score"]
        )
        self.assertEqual(trending.setup_quality(healthy)["label"], "FAVORABLE_WATCH")

    def test_quality_penalizes_recent_data_gaps(self):
        base = {
            "analysis_status": "ANALYSIS_READY",
            "trend_states": {"1d": "BULLISH", "4h": "BULLISH", "1h": "BULLISH", "15m": "BULLISH"},
            "trend_details": {},
            "pullback_volume": {}, "breakout_retest": {},
            "extension_state": "NORMAL",
            "data_quality": {"recent_missing_interval_count": {
                "15m_last_16_bars": 0, "1h_last_6_bars": 0, "4h_last_3_bars": 0
            }}
        }
        with_gaps = json.loads(json.dumps(base))
        with_gaps["data_quality"]["recent_missing_interval_count"]["15m_last_16_bars"] = 2
        self.assertGreater(
            trending.setup_quality(base)["score"],
            trending.setup_quality(with_gaps)["score"]
        )


if __name__ == "__main__":
    unittest.main()

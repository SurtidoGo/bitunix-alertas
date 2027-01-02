import unittest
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


if __name__ == "__main__":
    unittest.main()

import importlib.util
import pathlib
import unittest
from unittest.mock import patch

MODULE = pathlib.Path(__file__).with_name("research.py")
SPEC = importlib.util.spec_from_file_location("ath_research", MODULE)
research = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(research)


class ResearchTests(unittest.TestCase):
    def test_symbol_lookup_never_claims_verified_identity(self):
        payload = {"pairs": [
            {"chainId": "solana", "dexId": "raydium",
             "baseToken": {"symbol": "MAGMA", "address": "abc"},
             "quoteToken": {"symbol": "USDC"}, "liquidity": {"usd": 1000}},
            {"chainId": "ethereum", "baseToken": {"symbol": "OTHER"}}
        ]}
        with patch.object(research, "request_json", return_value=payload):
            result = research.dexscreener_search("MAGMA")
        self.assertEqual(result["identity_status"], "UNVERIFIED_SYMBOL_MATCHES")
        self.assertEqual(result["candidate_count"], 1)

    def test_bitunix_quote_settled_symbol_searches_base_ticker(self):
        payload = {"pairs": [
            {"chainId": "solana", "dexId": "raydium",
             "baseToken": {"symbol": "MAGMA", "address": "abc"},
             "quoteToken": {"symbol": "USDC"}, "liquidity": {"usd": 1000}}
        ]}
        with patch.object(research, "request_json", return_value=payload) as request:
            result = research.dexscreener_search("MAGMAUSDT")
        self.assertIn("q=MAGMA", request.call_args.args[0])
        self.assertEqual(result["requested_bitunix_symbol"], "MAGMAUSDT")
        self.assertEqual(result["searched_base_symbol"], "MAGMA")
        self.assertEqual(result["candidate_count"], 1)
        self.assertEqual(result["identity_status"], "UNVERIFIED_SYMBOL_MATCHES")

    def test_dex_candidates_rank_by_price_proximity_not_liquidity(self):
        payload = {"pairs": [
            {"chainId": "solana", "baseToken": {"symbol": "MAGMA", "address": "wrong-high-liq"},
             "quoteToken": {"symbol": "USDC"}, "priceUsd": "1.15", "liquidity": {"usd": 900000}},
            {"chainId": "sui", "baseToken": {"symbol": "MAGMA", "address": "candidate-close"},
             "quoteToken": {"symbol": "USDC"}, "priceUsd": "3.44", "liquidity": {"usd": 1000}}
        ]}
        with patch.object(research, "request_json", return_value=payload):
            result = research.dexscreener_search("MAGMAUSDT", reference_price=3.45)
        self.assertEqual(result["candidates"][0]["base_token"]["address"], "candidate-close")
        self.assertEqual(result["candidates"][0]["price_distance_from_bitunix_pct"], 0.29)
        self.assertEqual(result["ranking_method"], "PRICE_PROXIMITY_HEURISTIC_NOT_IDENTITY_PROOF")
        self.assertEqual(result["price_compatible_candidate_count"], 1)
        self.assertEqual(result["price_compatible_candidates"][0]["base_token"]["address"], "candidate-close")
        self.assertEqual(result["ticker_collision_count"], 1)
        self.assertEqual(result["identity_status"], "UNVERIFIED_SYMBOL_MATCHES")

    def test_dex_candidate_list_deduplicates_multiple_pools_for_same_token(self):
        payload = {"pairs": [
            {"chainId": "sui", "baseToken": {"symbol": "MAGMA", "address": "0xabc"},
             "quoteToken": {"symbol": "USDC"}, "priceUsd": "3.40", "liquidity": {"usd": 1000}},
            {"chainId": "sui", "baseToken": {"symbol": "MAGMA", "address": "0xabc"},
             "quoteToken": {"symbol": "USDC"}, "priceUsd": "3.44", "liquidity": {"usd": 500}},
            {"chainId": "solana", "baseToken": {"symbol": "MAGMA", "address": "different"},
             "quoteToken": {"symbol": "USDC"}, "priceUsd": "3.43", "liquidity": {"usd": 800}}
        ]}
        with patch.object(research, "request_json", return_value=payload):
            result = research.dexscreener_search("MAGMAUSDT", reference_price=3.45)
        self.assertEqual(result["pair_candidate_count"], 3)
        self.assertEqual(result["unique_token_candidate_count"], 2)
        self.assertEqual(result["candidate_count"], 2)
        self.assertEqual(result["candidates"][0]["base_token"]["address"], "0xabc")
        self.assertEqual(result["candidates"][0]["price_usd"], "3.44")

    def test_optional_sources_report_missing_configuration(self):
        with patch.dict(research.os.environ, {}, clear=True):
            report = research.build_report("MAGMA")
        self.assertNotIn("coingecko", report["sources"])
        self.assertEqual(report["sources"]["defillama"]["status"], "NOT_CONFIGURED")
        self.assertEqual(report["sources"]["cryptopanic_news"]["status"], "NOT_CONFIGURED")

    def test_contract_pair_requires_chain_and_address(self):
        with patch.object(research, "request_json", return_value=[]):
            result = research.dexscreener_contract("solana", "abc")
        self.assertEqual(result["identity_status"], "CONTRACT_LOOKUP")
        self.assertEqual(result["contract"], "abc")


if __name__ == "__main__":
    unittest.main()

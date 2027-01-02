import importlib.util
import io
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

    def test_optional_sources_report_missing_configuration_without_identity_guess(self):
        with patch.dict(research.os.environ, {}, clear=True), \
             patch.object(research, "bitunix_market_metadata", side_effect=RuntimeError()), \
             patch.object(research, "dexscreener_search", return_value={}), \
             patch.object(research, "google_news_rss", return_value={}):
            report = research.build_report("UNKNOWNCOIN")
        self.assertNotIn("coingecko", report["sources"])
        self.assertEqual(report["sources"]["defillama"]["status"], "NOT_CONFIGURED")
        self.assertEqual(report["sources"]["cryptopanic_news"]["status"], "NOT_CONFIGURED")
        self.assertEqual(report["project_identity"]["status"], "UNVERIFIED_SYMBOL_ONLY")
        self.assertEqual(report["sources"]["social_mentions"]["status"], "NOT_CONFIGURED")
        self.assertEqual(report["social_risk_flags"]["status"], "SOCIAL_SOURCE_NOT_CONFIGURED_OR_UNAVAILABLE")

    def test_magma_registry_contains_primary_source_identity_and_defillama_slug(self):
        asset = research.registry_asset("MAGMAUSDT")
        self.assertEqual(asset["project_name"], "Magma Finance")
        self.assertEqual(asset["chain"], "sui")
        self.assertIn("::magma::MAGMA", asset["contract"])
        self.assertEqual(asset["defillama_slug"], "magma")
        self.assertGreaterEqual(len(asset["identity_sources"]), 2)
        claims = asset["project_tokenomics_claims"]
        self.assertEqual(sum(x["share_pct"] for x in claims["allocation"]), 100)
        self.assertEqual(claims["unlock_schedule_status"], "RULES_PUBLISHED_EXACT_DATES_NOT_FULLY_VERIFIED")

    def test_bitunix_market_metadata_confirms_base_quote_not_token_address(self):
        payload = {"code": 0, "data": [{
            "symbol": "MAGMAUSDT", "base": "MAGMA", "quote": "USDT",
            "symbolStatus": "OPEN", "maxLeverage": 50
        }]}
        with patch.object(research, "request_json", return_value=payload):
            result = research.bitunix_market_metadata("MAGMAUSDT")
        self.assertEqual(result["base"], "MAGMA")
        self.assertEqual(result["quote"], "USDT")
        self.assertIn("not the blockchain token contract", result["identity_scope"])

    def test_registered_identity_requires_matching_bitunix_base(self):
        with patch.dict(research.os.environ, {}, clear=True), \
             patch.object(research, "bitunix_market_metadata", return_value={
                "base": "MAGMA", "quote": "USDT"}), \
             patch.object(research, "dexscreener_search", return_value={}), \
             patch.object(research, "dexscreener_contract", return_value={}), \
             patch.object(research, "sui_coin_metadata", return_value={}), \
             patch.object(research, "defillama_protocol", return_value={}), \
             patch.object(research, "google_news_rss", return_value={}), \
             patch.object(research, "cryptopanic_news", return_value={}):
            report = research.build_report("MAGMAUSDT", reference_price=3.5)
        self.assertEqual(report["project_identity"]["status"],
                         "SUPPORTED_CROSS_SOURCE_MAPPING_NOT_BITUNIX_CONTRACT_ATTESTATION")
        self.assertEqual(report["project_identity"]["token_contract_candidate"],
                         research.registry_asset("MAGMA")["contract"])

    def test_exact_contract_lookup_filters_to_requested_token(self):
        contract = "0xabc::magma::MAGMA"
        payload = [
            {"chainId": "sui", "baseToken": {"symbol": "MAGMA", "address": contract},
             "quoteToken": {"symbol": "USDC"}, "priceUsd": "3.5",
             "liquidity": {"usd": 5000}, "volume": {"h24": 10000}},
            {"chainId": "sui", "baseToken": {"symbol": "MAGMA", "address": "0xwrong"},
             "quoteToken": {"symbol": "USDC"}, "priceUsd": "3.5",
             "liquidity": {"usd": 900000}}
        ]
        with patch.object(research, "request_json", return_value=payload):
            result = research.dexscreener_contract("sui", contract, 3.5)
        self.assertEqual(result["pair_count"], 1)
        self.assertEqual(result["pairs"][0]["base_token"]["address"], contract)
        self.assertEqual(result["pairs"][0]["liquidity_quality"], "LOW_LIQUIDITY")
        self.assertEqual(result["pairs"][0]["volume_to_liquidity_multiple_24h"], 2.0)
        self.assertEqual(result["pairs"][0]["volume_liquidity_flag"], "NO_EXTREME_RATIO_DETECTED")

    def test_defillama_report_summarizes_tvl_instead_of_dumping_full_series(self):
        now = research.datetime.now(research.timezone.utc).timestamp()
        payload = {"name": "Magma", "symbol": "MAGMA", "chains": ["Sui"],
                   "tvl": [{"date": now - 31*86400, "totalLiquidityUSD": 1000000},
                           {"date": now - 7*86400, "totalLiquidityUSD": 1500000},
                           {"date": now, "totalLiquidityUSD": 1300000}],
                   "currentChainTvls": {"Sui": 1300000}}
        with patch.object(research, "request_json", return_value=payload):
            result = research.defillama_protocol("magma")
        self.assertEqual(result["current_tvl_usd"], 1300000)
        self.assertLessEqual(result["tvl_change_7d_pct"], 0)
        self.assertNotIn("tvl", result)

    def test_custom_contract_does_not_inherit_curated_registry_evidence(self):
        with patch.dict(research.os.environ, {}, clear=True), \
             patch.object(research, "bitunix_market_metadata", return_value={
                "base": "MAGMA", "quote": "USDT"}), \
             patch.object(research, "dexscreener_search", return_value={}), \
             patch.object(research, "dexscreener_contract", return_value={}), \
             patch.object(research, "sui_coin_metadata", return_value={}), \
             patch.object(research, "defillama_protocol", return_value={}), \
             patch.object(research, "google_news_rss", return_value={}), \
             patch.object(research, "cryptopanic_news", return_value={}):
            report = research.build_report("MAGMAUSDT", chain="sui", contract="0xother::coin::COIN",
                                           defillama_slug="other")
        self.assertEqual(report["project_identity"]["status"], "UNVERIFIED_SYMBOL_ONLY")
        self.assertEqual(report["project_identity"]["evidence"], [])
        self.assertEqual(report["known_audit_references"], [])

    def test_sui_coin_metadata_uses_graphql_and_converts_total_supply(self):
        payload = {"data": {"coinMetadata": {
            "name": "Magma Token", "symbol": "MAGMA", "decimals": 9,
            "description": "Magma token", "supply": "1000000000000000000",
            "supplyState": "FIXED"
        }}}
        with patch.object(research, "post_json", return_value=payload) as request:
            result = research.sui_coin_metadata("0xabc::magma::MAGMA")
        self.assertEqual(result["symbol"], "MAGMA")
        self.assertEqual(result["total_supply_tokens"], 1000000000.0)
        self.assertEqual(result["supply_state"], "FIXED")
        self.assertIn("graphql.mainnet.sui.io", request.call_args.args[0])
        self.assertIn("coinMetadata", request.call_args.args[1]["query"])

    def test_valuation_context_compares_market_cap_and_protocol_tvl_with_caveat(self):
        dex = {"status": "OK", "data": {"pairs": [
            {"url": "https://dex.example/pool", "liquidity_usd": 1000000,
             "market_cap_usd": "600000000", "fdv_usd": "3000000000"}
        ]}}
        llama = {"status": "OK", "data": {"current_tvl_usd": 1500000}}
        result = research.build_valuation_context(dex, llama)
        self.assertEqual(result["market_cap_to_protocol_tvl_multiple"], 400.0)
        self.assertEqual(result["fdv_to_protocol_tvl_multiple"], 2000.0)
        self.assertIn("no es por sí solo", result["interpretation"])

    def test_news_risk_flags_surface_unlock_manipulation_and_liquidity_headlines(self):
        source = {"status": "OK", "data": {"items": [
            {"title": "Magma token unlock schedule", "url": "https://example.com/unlock"},
            {"title": "Magma Finance manipulation concerns", "url": "https://example.com/risk"},
            {"title": "MAGMA pool reserves fall sharply after liquidity withdrawal", "url": "https://example.com/liquidity"},
            {"title": "General market update", "url": "https://example.com/market"}
        ]}}
        result = research.extract_news_risk_flags(source)
        self.assertEqual(len(result["unlock_mentions"]), 1)
        self.assertEqual(len(result["security_or_manipulation_mentions"]), 1)
        self.assertEqual(len(result["liquidity_or_concentration_mentions"]), 1)

    def test_unlock_schedule_assessment_detects_conflicting_dates_and_amounts(self):
        flags = {"unlock_mentions": [
            {"title": "Magma unlock Jan 1 23.89M tokens"},
            {"title": "Magma unlock Jan 16 23.12 million tokens"},
            {"title": "Magma unlock Feb 2027 23.12M tokens"}
        ]}
        result = research.assess_unlock_schedule(flags)
        self.assertEqual(result["status"], "CONFLICTING_THIRD_PARTY_UNLOCK_REPORTS_REQUIRES_PRIMARY_CONFIRMATION")
        self.assertEqual(result["reported_amounts_millions"], [23.12, 23.89])
        self.assertEqual(result["materially_distinct_amount_groups_millions"], [[23.12], [23.89]])
        self.assertEqual(result["reported_day_mentions"], ["Jan 1", "Jan 16", "Jan 2027"])

    def test_curated_unlock_references_surface_january_date_conflict(self):
        refs = [
            {"reported_date": "2027-01-01", "reported_amount_millions": 23.89},
            {"reported_date": "2027-01-16", "reported_amount_millions": 23.1}
        ]
        headlines = {"unlock_mentions": [
            {"title": "Magma unlock Jan 2027 23.12M"},
            {"title": "Magma unlock Jan 2027 23.13M"}
        ]}
        result = research.assess_unlock_schedule(headlines, refs)
        self.assertEqual(result["status"], "CONFLICTING_THIRD_PARTY_UNLOCK_REPORTS_REQUIRES_PRIMARY_CONFIRMATION")
        self.assertEqual(result["reported_day_mentions"], ["Feb 2027", "Jan 1", "Jan 16"])
        self.assertEqual(result["reported_amounts_millions"], [23.1, 23.12, 23.13, 23.89])
        self.assertEqual(result["materially_distinct_amount_groups_millions"], [[23.1, 23.12, 23.13], [23.89]])

    def test_month_year_unlock_dates_are_reported_without_false_date_conflict(self):
        headlines = {"unlock_mentions": [
            {"title": "Magma unlock Jan 2027 23.12M tokens"},
            {"title": "Magma unlock Feb 2027 23.12M tokens"}
        ]}
        result = research.assess_unlock_schedule(headlines)
        self.assertEqual(result["status"], "UNVERIFIED_REPORTS_FOUND")
        self.assertEqual(result["reported_day_mentions"], ["Feb 2027", "Jan 2027"])
        self.assertEqual(result["reported_amounts_millions"], [23.12])


    def test_dex_pool_liquidity_concentration_is_measured_only_across_returned_pools(self):
        source = {"status": "OK", "data": {"pairs": [
            {"url": "https://dex.example/1", "liquidity_usd": 1000000,
             "volume_to_liquidity_multiple_24h": 0.1},
            {"url": "https://dex.example/2", "liquidity_usd": 100000,
             "volume_to_liquidity_multiple_24h": 8},
            {"url": "https://dex.example/3", "liquidity_usd": 10000,
             "volume_to_liquidity_multiple_24h": 1}
        ]}}
        result = research.build_dex_liquidity_concentration(source)
        self.assertEqual(result["concentration_status"], "HIGH_SINGLE_POOL_CONCENTRATION")
        self.assertEqual(result["pools_with_24h_volume_over_5x_liquidity"], 1)
        self.assertEqual(result["pools_below_25000_usd_liquidity"], 1)
        self.assertIn("No mide concentración de holders", " ".join(result["limitations"]))

    def test_onchain_total_supply_is_compared_with_project_stated_max(self):
        result = research.compare_supply_to_project_max(950000000, 1000000000)
        self.assertEqual(result["status"], "WITHIN_PROJECT_CLAIM")
        self.assertEqual(result["onchain_supply_as_pct_of_project_max"], 95.0)
        over = research.compare_supply_to_project_max(1100000000, 1000000000)
        self.assertEqual(over["status"], "EXCEEDS_PROJECT_CLAIM")

    def test_x_social_search_uses_secret_and_returns_posts_without_sentiment_score(self):
        payload = {"data": [{
            "id": "123", "text": "Magma Finance liquidity concerns",
            "created_at": "2027-01-01T10:00:00Z", "author_id": "42",
            "lang": "en", "public_metrics": {"like_count": 10, "reply_count": 2}
        }]}
        with patch.dict(research.os.environ, {"X_BEARER_TOKEN": "test-token"}), \
             patch.object(research, "request_json", return_value=payload) as request:
            result = research.x_social_search("Magma Finance", "MAGMA", "Magma_Finance")
        self.assertEqual(result["result_count"], 1)
        self.assertIn("from:Magma_Finance", result["query"])
        self.assertEqual(request.call_args.kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertNotIn("sentiment_score", result)
        flags = research.extract_social_risk_flags({"status": "OK", "data": result})
        self.assertEqual(flags["status"], "SOCIAL_RISK_MENTIONS_FOUND_REQUIRES_VERIFICATION")

    def test_x_social_search_is_not_configured_without_secret(self):
        with patch.dict(research.os.environ, {}, clear=True):
            result = research.x_social_search("Magma Finance", "MAGMA", "Magma_Finance")
        self.assertEqual(result["status"], "NOT_CONFIGURED")

    def test_google_news_rss_parses_title_date_and_publisher(self):
        xml = b"""<?xml version='1.0'?><rss><channel>
        <item><title>Magma Finance update</title><link>https://example.com/news</link>
        <pubDate>Thu, 01 Jan 2027 10:00:00 GMT</pubDate><source>Example News</source></item>
        <item><title>Magma Finance later update</title><link>https://example.com/later</link>
        <pubDate>Fri, 02 Jan 2027 10:00:00 GMT</pubDate><source>Example News</source></item>
        <item><title>Pi Network token unlock</title><link>https://example.com/unrelated</link>
        <pubDate>Thu, 01 Jan 2027 09:00:00 GMT</pubDate><source>Other News</source></item>
        </channel></rss>"""
        with patch.object(research.urllib.request, "urlopen", side_effect=[
            io.BytesIO(xml), io.BytesIO(xml), io.BytesIO(xml),
            io.BytesIO(xml), io.BytesIO(xml), io.BytesIO(xml)
        ]):
            result = research.google_news_rss("Magma Finance", "MAGMA")
        self.assertEqual(result["result_count"], 2)
        self.assertEqual(len(result["queries"]), 6)
        self.assertIn('"Magma Finance"', result["queries"][0])
        self.assertIn('"MAGMA"', result["queries"][1])
        self.assertIn("unlock", result["queries"][2])
        self.assertIn("January", result["queries"][4])
        self.assertIn("January", result["queries"][5])
        self.assertEqual(result["items"][0]["url"], "https://example.com/later")
        self.assertEqual(result["items"][1]["publisher"], "Example News")

    def test_contract_pair_requires_chain_and_address(self):
        with patch.object(research, "request_json", return_value=[]):
            result = research.dexscreener_contract("solana", "abc")
        self.assertEqual(result["identity_status"], "EXACT_CONTRACT_QUERY_MATCH")
        self.assertEqual(result["contract"], "abc")
        self.assertEqual(result["pair_count"], 0)

    def test_contract_lookup_rejects_pairs_without_base_token_address(self):
        payload = [
            {"chainId": "sui", "baseToken": {"symbol": "MAGMA"},
             "quoteToken": {"symbol": "USDC"}, "liquidity": {"usd": 900000}},
            {"chainId": "sui", "baseToken": {"symbol": "MAGMA", "address": "0xwrong"},
             "quoteToken": {"symbol": "USDC"}, "liquidity": {"usd": 800000}},
            {"chainId": "sui", "baseToken": {"symbol": "MAGMA", "address": "abc"},
             "quoteToken": {"symbol": "USDC"}, "liquidity": {"usd": 1000}}
        ]
        with patch.object(research, "request_json", return_value=payload):
            result = research.dexscreener_contract("sui", "abc")
        self.assertEqual(result["pair_count"], 1)
        self.assertEqual(result["pairs"][0]["base_token"]["address"], "abc")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Bitunix-first project research. Identity is evidence-based; ticker matches are never proof."""
import argparse
import json
import os
import pathlib
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

BITUNIX_BASE = "https://fapi.bitunix.com"
SUI_GRAPHQL = os.getenv("SUI_GRAPHQL_URL", "https://graphql.mainnet.sui.io/graphql")
REGISTRY_PATH = pathlib.Path(__file__).with_name("asset_registry.json")


def request_json(url, headers=None, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "SurtidoGo-ATH-Research/2.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(url, payload, timeout=15):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"User-Agent": "SurtidoGo-ATH-Research/2.0", "Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def safe_call(fn):
    try:
        return {"status": "OK", "data": fn()}
    except urllib.error.HTTPError as exc:
        return {"status": "UNAVAILABLE", "error": f"HTTP_{exc.code}"}
    except Exception as exc:
        return {"status": "UNAVAILABLE", "error": type(exc).__name__}


def number_or_none(value):
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError):
        return None


def base_asset_symbol(symbol):
    value = str(symbol or "").strip().upper().replace("/", "").replace("-", "")
    for quote in ("USDT", "USDC", "BUSD", "FDUSD", "TUSD", "USD"):
        if value.endswith(quote) and len(value) > len(quote):
            return value[:-len(quote)]
    return value


def load_registry():
    try:
        with open(REGISTRY_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def registry_asset(symbol):
    return load_registry().get(base_asset_symbol(symbol), None)


def bitunix_market_metadata(symbol):
    url = BITUNIX_BASE + "/api/v1/futures/market/trading_pairs?" + urllib.parse.urlencode({"symbols": symbol.upper()})
    payload = request_json(url)
    if str(payload.get("code")) != "0":
        raise ValueError("BITUNIX_API_ERROR")
    rows = payload.get("data") or []
    row = next((x for x in rows if str(x.get("symbol", "")).upper() == symbol.upper()), None)
    if not row:
        raise ValueError("BITUNIX_SYMBOL_NOT_FOUND")
    return {
        "exchange": "Bitunix Futures",
        "symbol": row.get("symbol"),
        "base": row.get("base"),
        "quote": row.get("quote"),
        "symbol_status": row.get("symbolStatus"),
        "launch_time_ms": row.get("launchTime"),
        "max_leverage": row.get("maxLeverage"),
        "min_leverage": row.get("minLeverage"),
        "source": "Bitunix official public trading_pairs API",
        "identity_scope": "Confirms listed contract base/quote, not the blockchain token contract."
    }


def dexscreener_search(symbol, reference_price=None):
    requested_symbol = str(symbol or "").strip().upper()
    asset_symbol = base_asset_symbol(requested_symbol)
    url = "https://api.dexscreener.com/latest/dex/search?" + urllib.parse.urlencode({"q": asset_symbol})
    payload = request_json(url)
    pairs = payload.get("pairs") or []
    candidates = []
    for p in pairs:
        base = p.get("baseToken") or {}
        quote = p.get("quoteToken") or {}
        if str(base.get("symbol", "")).upper() != asset_symbol:
            continue
        price_usd = p.get("priceUsd")
        try:
            price_number = float(price_usd)
            if not (price_number > 0):
                price_number = None
        except (TypeError, ValueError):
            price_number = None
        distance_pct = abs(price_number / reference_price - 1) * 100 if reference_price and reference_price > 0 and price_number else None
        candidates.append({
            "chain_id": p.get("chainId"), "dex_id": p.get("dexId"),
            "base_token": base, "quote_token": quote,
            "pair_address": p.get("pairAddress"), "price_usd": price_usd,
            "price_distance_from_bitunix_pct": round(distance_pct, 3) if distance_pct is not None else None,
            "liquidity_usd": (p.get("liquidity") or {}).get("usd"),
            "volume_24h_usd": (p.get("volume") or {}).get("h24"),
            "fdv_usd": p.get("fdv"), "market_cap_usd": p.get("marketCap"),
            "pair_created_at": p.get("pairCreatedAt"), "url": p.get("url")
        })
    pair_candidate_count = len(candidates)
    unique = {}
    for candidate in candidates:
        token_address = str((candidate.get("base_token") or {}).get("address") or "").strip().lower()
        key = (str(candidate.get("chain_id") or "").lower(), token_address or str(candidate.get("pair_address") or ""))
        current = unique.get(key)
        def rank(item):
            distance = item.get("price_distance_from_bitunix_pct")
            try:
                liquidity = float(item.get("liquidity_usd") or 0)
            except (TypeError, ValueError):
                liquidity = 0
            return (distance is None, distance if distance is not None else float("inf"), -liquidity)
        if current is None or rank(candidate) < rank(current):
            unique[key] = candidate
    candidates = list(unique.values())
    if reference_price and reference_price > 0:
        candidates.sort(key=lambda x: (x["price_distance_from_bitunix_pct"] is None,
                                       x["price_distance_from_bitunix_pct"] if x["price_distance_from_bitunix_pct"] is not None else float("inf"),
                                       -(number_or_none(x.get("liquidity_usd")) or 0)))
        ranking_method = "PRICE_PROXIMITY_HEURISTIC_NOT_IDENTITY_PROOF"
    else:
        candidates.sort(key=lambda x: number_or_none(x.get("liquidity_usd")) or 0, reverse=True)
        ranking_method = "LIQUIDITY_DESCENDING_NO_PRICE_REFERENCE"
    compatible = [x for x in candidates if x.get("price_distance_from_bitunix_pct") is not None and x["price_distance_from_bitunix_pct"] <= 5.0]
    return {
        "identity_status": "UNVERIFIED_SYMBOL_MATCHES",
        "requested_bitunix_symbol": requested_symbol,
        "searched_base_symbol": asset_symbol,
        "reference_price_usd": reference_price,
        "ranking_method": ranking_method,
        "price_compatibility_threshold_pct": 5.0 if reference_price else None,
        "price_compatible_candidate_count": len(compatible),
        "price_compatible_candidates": compatible[:5],
        "warning": "Ticker y proximidad de precio solo descubren candidatos; no demuestran identidad ni contrato.",
        "pair_candidate_count": pair_candidate_count,
        "unique_token_candidate_count": len(candidates),
        "ticker_collision_count": max(0, len(candidates) - len(compatible)) if reference_price else None,
        "candidate_count": len(candidates), "candidates": candidates[:12]
    }


def dexscreener_contract(chain, contract, reference_price=None):
    url = "https://api.dexscreener.com/token-pairs/v1/" + urllib.parse.quote(chain, safe="") + "/" + urllib.parse.quote(contract, safe="")
    pairs = request_json(url)
    if not isinstance(pairs, list):
        raise ValueError("DEXSCREENER_INVALID_RESPONSE")
    normalized = contract.strip().lower()
    matched = []
    for p in pairs:
        base = p.get("baseToken") or {}
        address = str(base.get("address") or "").strip().lower()
        # Reject malformed rows that omit the base-token address; the row
        # cannot be verified as belonging to the requested exact contract.
        if not address or address != normalized:
            continue
        price = p.get("priceUsd")
        try:
            price_num = float(price)
        except (TypeError, ValueError):
            price_num = None
        distance = abs(price_num / reference_price - 1) * 100 if price_num and reference_price and reference_price > 0 else None
        liquidity = (p.get("liquidity") or {}).get("usd")
        liquidity_num = number_or_none(liquidity)
        volume_24h_num = number_or_none((p.get("volume") or {}).get("h24"))
        volume_liquidity_multiple = (
            volume_24h_num / liquidity_num
            if volume_24h_num is not None and liquidity_num and liquidity_num > 0 else None
        )
        matched.append({
            "chain_id": p.get("chainId"), "dex_id": p.get("dexId"),
            "base_token": base, "quote_token": p.get("quoteToken"),
            "pair_address": p.get("pairAddress"), "price_usd": price,
            "price_distance_from_bitunix_pct": round(distance, 3) if distance is not None else None,
            "liquidity_usd": liquidity_num,
            "volume_24h_usd": volume_24h_num,
            "volume_to_liquidity_multiple_24h": round(volume_liquidity_multiple, 3) if volume_liquidity_multiple is not None else None,
            "fdv_usd": p.get("fdv"), "market_cap_usd": p.get("marketCap"),
            "url": p.get("url"),
            "liquidity_quality": "LOW_LIQUIDITY" if liquidity_num is not None and liquidity_num < 25000 else "ABOVE_SCREENING_FLOOR" if liquidity_num is not None else "UNKNOWN",
            "volume_liquidity_flag": (
                "HIGH_REPORTED_VOLUME_RELATIVE_TO_LIQUIDITY_REVIEW"
                if volume_liquidity_multiple is not None and volume_liquidity_multiple > 5
                else "NO_EXTREME_RATIO_DETECTED"
                if volume_liquidity_multiple is not None else "NOT_ASSESSED"
            )
        })
    matched.sort(key=lambda x: float(x.get("liquidity_usd") or 0), reverse=True)
    return {
        "identity_status": "EXACT_CONTRACT_QUERY_MATCH",
        "chain": chain, "contract": contract,
        "pair_count": len(matched), "pairs": matched[:20],
        "warning": "El endpoint consulta el contrato exacto; la liquidez de cada pool debe evaluarse por separado."
    }


def sui_coin_metadata(coin_type):
    query = """
    query CoinMetadata($coinType: String!) {
      coinMetadata(coinType: $coinType) {
        name
        symbol
        decimals
        description
        iconUrl
        supply
        supplyState
      }
    }
    """
    payload = post_json(SUI_GRAPHQL, {"query": query, "variables": {"coinType": coin_type}})
    if payload.get("errors"):
        raise ValueError("SUI_GRAPHQL_QUERY_ERROR")
    result = (payload.get("data") or {}).get("coinMetadata")
    if not result:
        raise ValueError("SUI_COIN_METADATA_NOT_FOUND")
    decimals = int(result.get("decimals") or 0)
    raw_supply = result.get("supply")
    total_supply = None
    if raw_supply is not None:
        try:
            total_supply = int(raw_supply) / (10 ** decimals)
        except (TypeError, ValueError, OverflowError):
            total_supply = None
    return {
        "coin_type": coin_type, "name": result.get("name"),
        "symbol": result.get("symbol"), "decimals": decimals,
        "description": (result.get("description") or "")[:1000],
        "icon_url": result.get("iconUrl"),
        "total_supply_tokens": total_supply,
        "supply_state": result.get("supplyState"),
        "source": "Sui mainnet GraphQL RPC",
        "limitations": ["El suministro on-chain total no equivale al suministro circulante.",
                        "Este método no devuelve concentración de holders ni calendario de desbloqueos."]
    }

def defillama_protocol(slug):
    url = "https://api.llama.fi/protocol/" + urllib.parse.quote(slug, safe="")
    data = request_json(url)
    series = data.get("tvl") or []
    now = datetime.now(timezone.utc).timestamp()
    def nearest(days):
        target = now - days * 86400
        valid = [x for x in series if isinstance(x, dict) and isinstance(x.get("date"), (int, float)) and isinstance(x.get("totalLiquidityUSD"), (int, float))]
        if not valid:
            return None
        point = min(valid, key=lambda x: abs(x["date"] - target))
        return {"date_utc": datetime.fromtimestamp(point["date"], timezone.utc).isoformat(),
                "tvl_usd": point["totalLiquidityUSD"]}
    current = series[-1].get("totalLiquidityUSD") if series and isinstance(series[-1], dict) else None
    tvl_7d = nearest(7)
    tvl_30d = nearest(30)
    change_7d = ((current / tvl_7d["tvl_usd"]) - 1) * 100 if current and tvl_7d and tvl_7d["tvl_usd"] else None
    change_30d = ((current / tvl_30d["tvl_usd"]) - 1) * 100 if current and tvl_30d and tvl_30d["tvl_usd"] else None
    return {
        "name": data.get("name"), "symbol": data.get("symbol"),
        "category": data.get("category"), "chains": data.get("chains", []),
        "current_chain_tvls": data.get("currentChainTvls", {}),
        "current_tvl_usd": current, "tvl_7d_reference": tvl_7d,
        "tvl_30d_reference": tvl_30d,
        "tvl_change_7d_pct": round(change_7d, 2) if change_7d is not None else None,
        "tvl_change_30d_pct": round(change_30d, 2) if change_30d is not None else None,
        "description": (data.get("description") or "")[:2000],
        "url": data.get("url"), "twitter": data.get("twitter"),
        "audits": data.get("audits"), "audit_links": data.get("audit_links"),
        "source": "DeFiLlama API",
        "methodology_note": "TVL measures assets deposited in tracked protocol contracts; it is not token market capitalization or proof of token value."
    }


def build_dex_liquidity_concentration(dex_source):
    if dex_source.get("status") != "OK":
        return {"status": "UNAVAILABLE"}
    pairs = (dex_source.get("data") or {}).get("pairs") or []
    valid = []
    for pair in pairs:
        liquidity = number_or_none(pair.get("liquidity_usd"))
        if liquidity is not None and liquidity > 0:
            valid.append((liquidity, pair))
    if not valid:
        return {"status": "INSUFFICIENT_DATA"}
    valid.sort(key=lambda x: x[0], reverse=True)
    total = sum(x[0] for x in valid)
    largest_share = valid[0][0] / total * 100
    top3_share = sum(x[0] for x in valid[:3]) / total * 100
    low_count = sum(1 for value, _ in valid if value < 25000)
    high_turnover_count = sum(
        1 for _, pair in valid
        if (number_or_none(pair.get("volume_to_liquidity_multiple_24h")) or 0) > 5
    )
    return {
        "status": "OK",
        "pairs_with_reported_liquidity": len(valid),
        "total_reported_liquidity_usd_across_returned_pools": round(total, 2),
        "largest_pool_liquidity_usd": round(valid[0][0], 2),
        "largest_pool_share_pct": round(largest_share, 2),
        "top_3_pools_share_pct": round(top3_share, 2),
        "pools_below_25000_usd_liquidity": low_count,
        "pools_with_24h_volume_over_5x_liquidity": high_turnover_count,
        "concentration_status": "HIGH_SINGLE_POOL_CONCENTRATION" if largest_share >= 80 else
                                "MODERATE_POOL_CONCENTRATION" if largest_share >= 50 else "DISTRIBUTED_ACROSS_POOLS",
        "top_pool_urls": [pair.get("url") for _, pair in valid[:3]],
        "limitations": [
            "Concentración calculada solo sobre los pools devueltos por DexScreener para el contrato exacto.",
            "No mide concentración de holders ni profundidad del perpetuo Bitunix.",
            "Ratios extremos de volumen/liquidez requieren revisión; no prueban wash trading."
        ]
    }


def build_valuation_context(dex_source, defillama_source):
    if dex_source.get("status") != "OK" or defillama_source.get("status") != "OK":
        return {"status": "UNAVAILABLE"}
    pairs = (dex_source.get("data") or {}).get("pairs") or []
    tvl = number_or_none((defillama_source.get("data") or {}).get("current_tvl_usd"))
    if not pairs or not tvl or tvl <= 0:
        return {"status": "INSUFFICIENT_DATA"}
    pool = max(pairs, key=lambda x: number_or_none(x.get("liquidity_usd")) or 0)
    market_cap = number_or_none(pool.get("market_cap_usd"))
    fdv = number_or_none(pool.get("fdv_usd"))
    return {
        "status": "OK",
        "reference_pool": pool.get("url"),
        "dex_reported_market_cap_usd": market_cap,
        "dex_reported_fdv_usd": fdv,
        "defillama_protocol_tvl_usd": tvl,
        "market_cap_to_protocol_tvl_multiple": round(market_cap / tvl, 2) if market_cap is not None else None,
        "fdv_to_protocol_tvl_multiple": round(fdv / tvl, 2) if fdv is not None else None,
        "interpretation": "Contexto comparativo no estandarizado: capitalización/FDV del token y TVL del protocolo miden cosas distintas; no es por sí solo una señal de sobrevaloración ni una recomendación."
    }


def assess_unlock_schedule(news_flags, curated_references=None):
    mentions = news_flags.get("unlock_mentions") or []
    amounts = set()
    dates = set()
    for item in mentions:
        title = item.get("title") or ""
        for match in re.findall(r"\b(\d+(?:\.\d+)?)\s*(?:m|million)\b", title, flags=re.I):
            try:
                amounts.add(round(float(match), 4))
            except ValueError:
                pass
        month_pattern = (
            r"\\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\\s+(?:(\\d{1,2})(?:,?\\s+(20\\d{2}))?|(20\\d{2}))\\b"
        )
        for match in re.findall(month_pattern, title, flags=re.I):
            month, day, day_year, month_year = match
            if month_year:
                dates.add(f"{month} {month_year}")
            else:
                dates.add(f"{month} {int(day)}" + (f" {day_year}" if day_year else ""))
    curated_references = curated_references or []
    for reference in curated_references:
        amount = number_or_none(reference.get("reported_amount_millions"))
        if amount is not None:
            amounts.add(round(amount, 4))
        reported_date = reference.get("reported_date") or ""
        try:
            parsed_date = datetime.strptime(reported_date, "%Y-%m-%d")
            dates.add(parsed_date.strftime("%b ") + str(parsed_date.day))
        except ValueError:
            pass
    amount_groups = []
    for amount in sorted(amounts):
        if not amount_groups or amount - amount_groups[-1][-1] > 0.05:
            amount_groups.append([amount])
        else:
            amount_groups[-1].append(amount)
    amount_conflict = len(amount_groups) > 1
    # Different dates can be separate scheduled tranches, not a contradiction.\n    # Distinct reported amounts still require primary-source review.\n    conflict = amount_conflict
    return {
        "status": "CONFLICTING_THIRD_PARTY_UNLOCK_REPORTS_REQUIRES_PRIMARY_CONFIRMATION"
                  if conflict else "UNVERIFIED_REPORTS_FOUND"
                  if mentions or curated_references else "NO_RECENT_UNLOCK_HEADLINES_FOUND_NOT_PROOF_OF_ABSENCE",
        "reported_amounts_millions": sorted(amounts),
        "materially_distinct_amount_groups_millions": amount_groups,
        "reported_day_mentions": sorted(dates),
        "headline_count": len(mentions),
        "curated_reference_count": len(curated_references),
        "source_references": curated_references,
        "note": "No asumir que un unlock se vende. Resolver fechas y cantidades con el calendario oficial/plan presentado al exchange y verificar movimientos on-chain."
    }


def extract_news_risk_flags(news_source):
    if news_source.get("status") != "OK":
        return {"status": "NEWS_UNAVAILABLE", "unlock_mentions": [],
                "security_or_manipulation_mentions": [], "liquidity_or_concentration_mentions": []}
    items = (news_source.get("data") or {}).get("items") or []
    unlock_terms = ("unlock", "vesting", "token release", "tokenomics")
    risk_terms = ("exploit", "hack", "manipulation", "vulnerability", "security incident")
    liquidity_terms = ("reserve", "liquidity", "withdrawal", "pool", "concentration", "whale")
    unlocks = [x for x in items if any(term in (x.get("title") or "").lower() for term in unlock_terms)]
    risks = [x for x in items if any(term in (x.get("title") or "").lower() for term in risk_terms)]
    liquidity = [x for x in items if any(term in (x.get("title") or "").lower() for term in liquidity_terms)]
    found = bool(unlocks or risks or liquidity)
    return {
        "status": "MENTIONS_FOUND_REQUIRES_PRIMARY_SOURCE_CHECK" if found else "NO_MATCHING_RECENT_HEADLINES_FOUND_NOT_PROOF_OF_ABSENCE",
        "unlock_mentions": unlocks[:10],
        "security_or_manipulation_mentions": risks[:10],
        "liquidity_or_concentration_mentions": liquidity[:10],
        "note": "Titulares agregados; confirmar fechas, cantidades y hechos en documentos o canales primarios antes de atribuirles impacto."
    }


def compare_supply_to_project_max(total_supply, max_supply):
    if total_supply is None or max_supply is None or float(max_supply) <= 0:
        return {"status": "NOT_COMPARABLE"}
    total = float(total_supply)
    maximum = float(max_supply)
    return {
        "status": "WITHIN_PROJECT_CLAIM" if total <= maximum * 1.001 else "EXCEEDS_PROJECT_CLAIM",
        "onchain_total_supply_tokens": total,
        "project_stated_max_supply_tokens": maximum,
        "onchain_supply_as_pct_of_project_max": round(total / maximum * 100, 4),
        "note": "El suministro total on-chain no es el suministro circulante ni informa qué wallets pueden vender."
    }


def google_news_rss(project_name, symbol):
    queries = [
        # Search the project name and ticker independently: requiring both in
        # every query silently misses valid headlines that mention only one.
        f'"{project_name}" crypto when:30d',
        f'"{symbol}" crypto when:30d',
        f'"{project_name}" (unlock OR vesting OR tokenomics OR audit OR exploit OR liquidity OR reserves OR withdrawal) when:90d',
        f'"{symbol}" (unlock OR vesting OR tokenomics OR audit OR exploit OR liquidity OR reserves OR withdrawal) when:90d',
        f'"{project_name}" unlock January when:90d',
        f'"{symbol}" unlock January when:90d'
    ]
    unique = {}
    for query in queries:
        params = urllib.parse.urlencode({"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
        req = urllib.request.Request(
            "https://news.google.com/rss/search?" + params,
            headers={"User-Agent": "SurtidoGo-ATH-Research/2.0"}
        )
        with urllib.request.urlopen(req, timeout=15) as response:
            root = ET.fromstring(response.read())
        for item in root.findall("./channel/item")[:20]:
            url = item.findtext("link")
            title = item.findtext("title") or ""
            title_lower = title.lower()
            project_match = project_name.lower() in title_lower
            symbol_match = symbol.upper() in title.upper()
            if not url or not (project_match or symbol_match):
                continue
            unique[url] = {
                "title": title,
                "url": url,
                "published_at": item.findtext("pubDate"),
                "publisher": item.findtext("source"),
                "matched_query": query,
                "relevance": "PROJECT_NAME_MATCH" if project_match else "TICKER_ONLY_REVIEW"
            }
    items = list(unique.values())
    def publication_timestamp(item):
        try:
            return parsedate_to_datetime(item.get("published_at") or "").timestamp()
        except (TypeError, ValueError, OverflowError):
            return 0
    items.sort(key=publication_timestamp, reverse=True)
    return {
        "queries": queries,
        "result_count": len(items),
        "items": items[:30],
        "limitations": ["Agregador de noticias; revisar la fuente original.",
                        "Se descartan resultados sin coincidencia del nombre del proyecto o ticker, pero los resultados TICKER_ONLY_REVIEW aún pueden ser homónimos.",
                        "La consulta específica busca unlocks, vesting, tokenomics y seguridad, pero no sustituye un calendario oficial.",
                        "Una noticia o titular no demuestra que el evento haya ocurrido ni su impacto en precio."]
    }

def x_social_search(project_name, symbol, official_handle=None):
    token = os.getenv("X_BEARER_TOKEN", "").strip()
    if not token:
        return {"status": "NOT_CONFIGURED",
                "note": "X API requiere X_BEARER_TOKEN como GitHub Secret; no se acepta ni solicita el token por chat."}
    clauses = [f'"{project_name}"', symbol.upper()]
    if official_handle:
        clauses.append("from:" + official_handle.lstrip("@"))
    query = "(" + " OR ".join(clauses) + ") lang:en -is:retweet"
    params = urllib.parse.urlencode({
        "query": query, "max_results": 100,
        "tweet.fields": "created_at,public_metrics,lang,author_id"
    })
    payload = request_json(
        "https://api.x.com/2/tweets/search/recent?" + params,
        headers={"Authorization": "Bearer " + token}
    )
    tweets = payload.get("data") or []
    return {
        "query": query, "result_count": len(tweets),
        "tweets": [{
            "id": x.get("id"), "text": x.get("text"),
            "created_at": x.get("created_at"), "author_id": x.get("author_id"),
            "lang": x.get("lang"), "public_metrics": x.get("public_metrics", {})
        } for x in tweets[:100]],
        "limitations": [
            "La búsqueda reciente depende del nivel de acceso y límites de X API.",
            "Menciones y métricas no equivalen a sentimiento representativo ni verifican hechos.",
            "No se genera puntuación automática bullish/bearish."
        ]
    }


def extract_social_risk_flags(social_source):
    if social_source.get("status") != "OK":
        return {"status": "SOCIAL_SOURCE_NOT_CONFIGURED_OR_UNAVAILABLE", "items_for_review": []}
    tweets = (social_source.get("data") or {}).get("tweets") or []
    terms = ("scam", "rug", "exploit", "hack", "manipulation", "unlock", "vesting",
             "withdrawal", "liquidity", "reserve", "concentration")
    flagged = [x for x in tweets if any(term in (x.get("text") or "").lower() for term in terms)]
    return {
        "status": "SOCIAL_RISK_MENTIONS_FOUND_REQUIRES_VERIFICATION" if flagged else
                  "NO_FLAGGED_SOCIAL_TEXT_FOUND_NOT_PROOF_OF_ABSENCE",
        "items_for_review": flagged[:20],
        "note": "Publicaciones y métricas son opiniones/actividad de usuarios, no pruebas de hechos ni sentimiento global."
    }


def cryptopanic_news(symbol):
    token = os.getenv("CRYPTOPANIC_AUTH_TOKEN", "").strip()
    if not token:
        return {"status": "NOT_CONFIGURED", "note": "CryptoPanic requiere auth_token; configura CRYPTOPANIC_AUTH_TOKEN como GitHub Secret."}
    params = urllib.parse.urlencode({"auth_token": token, "currencies": symbol.upper(), "public": "true"})
    data = request_json("https://cryptopanic.com/api/developer/v2/posts/?" + params)
    posts = data.get("results") or []
    return [{"title": x.get("title"), "url": x.get("url"), "published_at": x.get("published_at"),
             "source": (x.get("source") or {}).get("title"), "kind": x.get("kind"), "votes": x.get("votes")}
            for x in posts[:20]]


def build_report(symbol, chain=None, contract=None, defillama_slug=None, reference_price=None):
    symbol = symbol.upper()
    base = base_asset_symbol(symbol)
    registry = registry_asset(symbol) or {}
    chain = chain or registry.get("chain")
    contract = contract or registry.get("contract")
    defillama_slug = defillama_slug or registry.get("defillama_slug")
    registry_mapping_matches = bool(
        registry and chain == registry.get("chain") and
        str(contract or "").lower() == str(registry.get("contract") or "").lower() and
        defillama_slug == registry.get("defillama_slug")
    )
    project_name = registry.get("project_name", base)
    report = {
        "schema_version": "2.0", "symbol": symbol,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "identity_policy": "No token identity is inferred from ticker or price proximity alone.",
        "bitunix_reference_price_usdt": reference_price,
        "project_identity": {
            "project_name_candidate": project_name,
            "base_symbol": base,
            "chain_candidate": chain,
            "token_contract_candidate": contract,
            "registry_match": registry_mapping_matches,
            "evidence": registry.get("identity_sources", []) if registry_mapping_matches else [],
            "status": "PENDING_CROSS_SOURCE_VALIDATION"
        },
        "sources": {}
    }
    bitunix = safe_call(lambda: bitunix_market_metadata(symbol))
    report["sources"]["bitunix_market_metadata"] = bitunix
    metadata = bitunix.get("data") if bitunix.get("status") == "OK" else None
    if metadata and str(metadata.get("base", "")).upper() == base and registry_mapping_matches:
        report["project_identity"]["status"] = "SUPPORTED_CROSS_SOURCE_MAPPING_NOT_BITUNIX_CONTRACT_ATTESTATION"
        report["project_identity"]["note"] = "Bitunix confirma el ticker base; el mapeo a proyecto/contrato se apoya además en las fuentes independientes del registro. Bitunix no publica aquí la dirección blockchain."
    elif metadata and str(metadata.get("base", "")).upper() != base:
        report["project_identity"]["status"] = "CONFLICT_BITUNIX_BASE_SYMBOL"
    elif registry_mapping_matches:
        report["project_identity"]["status"] = "REGISTRY_MATCH_EXCHANGE_NOT_VERIFIED"
    else:
        report["project_identity"]["status"] = "UNVERIFIED_SYMBOL_ONLY"

    report["sources"]["dexscreener_symbol_candidates"] = safe_call(lambda: dexscreener_search(symbol, reference_price))
    if chain and contract:
        report["sources"]["dexscreener_exact_contract_pools"] = safe_call(lambda: dexscreener_contract(chain, contract, reference_price))
    else:
        report["sources"]["dexscreener_exact_contract_pools"] = {"status": "NOT_CONFIGURED", "note": "Falta chain + contract exactos; no inferir por ticker."}
    if chain == "sui" and contract:
        report["sources"]["sui_coin_metadata"] = safe_call(lambda: sui_coin_metadata(contract))
    else:
        report["sources"]["sui_coin_metadata"] = {"status": "NOT_APPLICABLE", "note": "La consulta de metadata on-chain Sui requiere un coin type Sui exacto."}
    if defillama_slug:
        report["sources"]["defillama"] = safe_call(lambda: defillama_protocol(defillama_slug))
    else:
        report["sources"]["defillama"] = {"status": "NOT_CONFIGURED", "note": "Falta slug exacto del protocolo; no asociar por ticker."}
    report["sources"]["google_news_rss"] = safe_call(lambda: google_news_rss(project_name, base))
    if os.getenv("X_BEARER_TOKEN", "").strip():
        report["sources"]["social_mentions"] = safe_call(
            lambda: x_social_search(project_name, base, registry.get("x_handle"))
        )
    else:
        report["sources"]["social_mentions"] = {
            "status": "NOT_CONFIGURED",
            "note": "X API requiere X_BEARER_TOKEN como GitHub Secret. Reddit RSS público fue retirado; no se scrapea."
        }
    report["social_risk_flags"] = extract_social_risk_flags(report["sources"]["social_mentions"])
    if os.getenv("CRYPTOPANIC_AUTH_TOKEN", "").strip():
        report["sources"]["cryptopanic_news"] = safe_call(lambda: cryptopanic_news(base))
    else:
        report["sources"]["cryptopanic_news"] = {
            "status": "NOT_CONFIGURED",
            "note": "CryptoPanic requiere auth_token; configura CRYPTOPANIC_AUTH_TOKEN como GitHub Secret."
        }
    project_claims = registry.get("project_tokenomics_claims", {}) if registry_mapping_matches else {}
    report["project_tokenomics_claims"] = project_claims
    report["valuation_context"] = build_valuation_context(
        report["sources"]["dexscreener_exact_contract_pools"], report["sources"]["defillama"]
    )
    report["dex_liquidity_concentration"] = build_dex_liquidity_concentration(
        report["sources"]["dexscreener_exact_contract_pools"]
    )
    report["news_risk_flags"] = extract_news_risk_flags(report["sources"]["google_news_rss"])
    unlock_references = registry.get("unlock_schedule_references", []) if registry_mapping_matches else []
    report["known_unlock_schedule_references"] = unlock_references
    report["unlock_schedule_assessment"] = assess_unlock_schedule(
        report["news_risk_flags"], unlock_references
    )
    sui_result = report["sources"]["sui_coin_metadata"]
    if sui_result.get("status") == "OK" and project_claims.get("max_supply_tokens"):
        report["onchain_supply_check"] = compare_supply_to_project_max(
            (sui_result.get("data") or {}).get("total_supply_tokens"),
            project_claims.get("max_supply_tokens")
        )
    else:
        report["onchain_supply_check"] = {"status": "UNAVAILABLE_OR_NO_PROJECT_MAX_CLAIM"}
    report["known_project_references"] = registry.get("project_references", []) if registry_mapping_matches else []
    report["known_audit_references"] = registry.get("audit_references", []) if registry_mapping_matches else []
    report["not_yet_verified"] = [
        "Suministro circulante y distribución real entre holders: requiere un indexador on-chain con cobertura adecuada.",
        "Calendario de unlocks: contrastar calendario oficial del proyecto con fuentes independientes; no inferir ventas por un unlock.",
        "Sentimiento social no es representativo sin X_BEARER_TOKEN y muestreo adecuado; Reddit RSS público fue retirado y no se scrapea.",
        "Alcance y versión desplegada de cada auditoría: una auditoría no garantiza ausencia de vulnerabilidades.",
        "La correspondencia entre el ticker base del perpetuo Bitunix y el contrato blockchain no está atestada por la API de trading_pairs."
    ]
    report["limitations"] = [
        "Coincidencias por ticker o precio solo son candidatos y pueden pertenecer a otro activo.",
        "La liquidez de un pool DEX puede ser reducida y no equivale a profundidad del contrato perpetuo.",
        "TVL del protocolo no es capitalización ni valor atribuible directamente al token.",
        "Noticias y publicaciones sociales no demuestran veracidad ni causalidad del movimiento.",
        "Publicaciones sociales y sus métricas no prueban veracidad ni representan a toda la comunidad; no se calcula sentimiento automático.",
        "Ausencia de datos no significa ausencia de riesgo o de noticias.",
        "No se usa CoinGecko ni se requiere su API key."
    ]
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--chain")
    parser.add_argument("--contract")
    parser.add_argument("--defillama-slug")
    parser.add_argument("--reference-price", type=float)
    parser.add_argument("--out", default="ath_research.json")
    args = parser.parse_args()
    if bool(args.chain) != bool(args.contract):
        parser.error("--chain y --contract deben proporcionarse juntos")
    report = build_report(args.symbol, args.chain, args.contract, args.defillama_slug, args.reference_price)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({"symbol": args.symbol.upper(), "output": args.out,
                      "identity_status": report["project_identity"]["status"],
                      "sources": {k: v.get("status", "OK") for k, v in report["sources"].items()}},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Optional fundamental/on-chain/news research. Never identifies a token by ticker alone."""
import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


def request_json(url, headers=None, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "SurtidoGo-ATH-Research/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def safe_call(fn):
    try:
        return {"status": "OK", "data": fn()}
    except urllib.error.HTTPError as exc:
        return {"status": "UNAVAILABLE", "error": f"HTTP_{exc.code}"}
    except Exception as exc:
        return {"status": "UNAVAILABLE", "error": type(exc).__name__}


def base_asset_symbol(symbol):
    """Convert a Bitunix quote-settled contract (e.g. MAGMAUSDT) to its base ticker."""
    value = str(symbol or "").strip().upper().replace("/", "").replace("-", "")
    for quote in ("USDT", "USDC", "BUSD", "FDUSD", "TUSD", "USD"):
        if value.endswith(quote) and len(value) > len(quote):
            return value[:-len(quote)]
    return value


def dexscreener_search(symbol, reference_price=None):
    requested_symbol = str(symbol or "").strip().upper()
    asset_symbol = base_asset_symbol(requested_symbol)
    url = "https://api.dexscreener.com/latest/dex/search?" + urllib.parse.urlencode({"q": asset_symbol})
    payload = request_json(url)
    pairs = payload.get("pairs") or []
    # Symbol search is candidate discovery only; never claim identity from ticker match.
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
        distance_pct = (
            abs(price_number / reference_price - 1) * 100
            if reference_price and reference_price > 0 and price_number else None
        )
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
    # A token may have many pools. Keep one best representative per chain+contract
    # so a single asset cannot occupy the whole shortlist with duplicate pairs.
    unique = {}
    for candidate in candidates:
        token_address = str((candidate.get("base_token") or {}).get("address") or "").strip().lower()
        key = (str(candidate.get("chain_id") or "").lower(), token_address)
        if not token_address:
            key = (str(candidate.get("chain_id") or "").lower(), str(candidate.get("pair_address") or ""))
        current = unique.get(key)
        def rank(item):
            distance = item.get("price_distance_from_bitunix_pct")
            return (
                distance is None,
                distance if distance is not None else float("inf"),
                -float(item.get("liquidity_usd") or 0)
            )
        if current is None or rank(candidate) < rank(current):
            unique[key] = candidate
    candidates = list(unique.values())
    if reference_price and reference_price > 0:
        candidates.sort(key=lambda x: (
            x["price_distance_from_bitunix_pct"] is None,
            x["price_distance_from_bitunix_pct"] if x["price_distance_from_bitunix_pct"] is not None else float("inf"),
            -float(x.get("liquidity_usd") or 0)
        ))
        ranking_method = "PRICE_PROXIMITY_HEURISTIC_NOT_IDENTITY_PROOF"
    else:
        candidates.sort(key=lambda x: float(x.get("liquidity_usd") or 0), reverse=True)
        ranking_method = "LIQUIDITY_DESCENDING_NO_PRICE_REFERENCE"
    price_compatible = [
        item for item in candidates
        if item.get("price_distance_from_bitunix_pct") is not None
        and item["price_distance_from_bitunix_pct"] <= 5.0
    ]
    return {"identity_status": "UNVERIFIED_SYMBOL_MATCHES",
            "requested_bitunix_symbol": requested_symbol,
            "searched_base_symbol": asset_symbol,
            "reference_price_usd": reference_price,
            "ranking_method": ranking_method,
            "price_compatibility_threshold_pct": 5.0 if reference_price else None,
            "price_compatible_candidate_count": len(price_compatible),
            "price_compatible_candidates": price_compatible[:5],
            "warning": "Coincidencia de ticker base y proximidad de precio son solo filtros de candidatos; no demuestran que sea el mismo activo ni contrato que el perpetuo Bitunix.",
            "pair_candidate_count": pair_candidate_count,
            "unique_token_candidate_count": len(candidates),
            "ticker_collision_count": max(0, len(candidates) - len(price_compatible)) if reference_price else None,
            "candidate_count": len(candidates), "candidates": candidates[:12]}


def dexscreener_contract(chain, contract):
    url = "https://api.dexscreener.com/token-pairs/v1/" + urllib.parse.quote(chain, safe="") + "/" + urllib.parse.quote(contract, safe="")
    pairs = request_json(url)
    return {"identity_status": "CONTRACT_LOOKUP", "chain": chain, "contract": contract,
            "pairs": pairs[:20] if isinstance(pairs, list) else []}


def defillama_protocol(slug):
    url = "https://api.llama.fi/protocol/" + urllib.parse.quote(slug, safe="")
    data = request_json(url)
    return {
        "name": data.get("name"), "symbol": data.get("symbol"), "category": data.get("category"),
        "chains": data.get("chains", []), "tvl": data.get("tvl"),
        "description": (data.get("description") or "")[:2000],
        "url": data.get("url"), "twitter": data.get("twitter"),
        "audits": data.get("audits"), "audit_links": data.get("audit_links"),
        "source": "DefiLlama"
    }


def cryptopanic_news(symbol):
    token = os.getenv("CRYPTOPANIC_AUTH_TOKEN", "").strip()
    if not token:
        return {"status": "NOT_CONFIGURED", "note": "CryptoPanic requiere auth_token; configura CRYPTOPANIC_AUTH_TOKEN como GitHub Secret."}
    params = urllib.parse.urlencode({"auth_token": token, "currencies": symbol.upper(), "public": "true"})
    data = request_json("https://cryptopanic.com/api/developer/v2/posts/?" + params)
    posts = data.get("results") or []
    return [{"title": x.get("title"), "url": x.get("url"), "published_at": x.get("published_at"),
             "source": (x.get("source") or {}).get("title"),
             "kind": x.get("kind"), "votes": x.get("votes")}
            for x in posts[:20]]


def build_report(symbol, chain=None, contract=None, defillama_slug=None, reference_price=None):
    report = {
        "schema_version": "1.0", "symbol": symbol.upper(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "identity_policy": "No identity, tokenomics, or project claims are assigned from ticker alone.",
        "bitunix_reference_price_usdt": reference_price,
        "sources": {}
    }
    report["sources"]["dexscreener_symbol_candidates"] = safe_call(lambda: dexscreener_search(symbol, reference_price))
    if chain and contract:
        report["sources"]["dexscreener_contract"] = safe_call(lambda: dexscreener_contract(chain, contract))
    else:
        report["sources"]["dexscreener_contract"] = {"status": "NOT_CONFIGURED", "note": "Falta chain + contract exactos."}
    if defillama_slug:
        report["sources"]["defillama"] = safe_call(lambda: defillama_protocol(defillama_slug))
    else:
        report["sources"]["defillama"] = {"status": "NOT_CONFIGURED", "note": "Falta slug exacto del protocolo; no asociar por ticker."}
    if os.getenv("CRYPTOPANIC_AUTH_TOKEN", "").strip():
        report["sources"]["cryptopanic_news"] = safe_call(lambda: cryptopanic_news(symbol))
    else:
        report["sources"]["cryptopanic_news"] = {"status": "NOT_CONFIGURED",
            "note": "CryptoPanic requiere auth_token; configura CRYPTOPANIC_AUTH_TOKEN como GitHub Secret."}
    report["limitations"] = [
        "Coincidencias por ticker son candidatos y pueden pertenecer a otro activo.",
        "Los datos DEX no describen necesariamente el contrato perpetuo de Bitunix.",
        "No se infieren desbloqueos, concentración de holders, auditorías ni seguridad si la fuente no entrega evidencia.",
        "Noticias y votos sociales no demuestran veracidad ni causalidad del movimiento.",
        "Ausencia de datos no significa ausencia de riesgo o de noticias."
    ]
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--chain")
    parser.add_argument("--contract")
    parser.add_argument("--defillama-slug")
    parser.add_argument("--reference-price", type=float, help="Precio vivo Bitunix en USDT; solo para ordenar candidatos DEX por proximidad.")
    parser.add_argument("--out", default="ath_research.json")
    args = parser.parse_args()
    if bool(args.chain) != bool(args.contract):
        parser.error("--chain y --contract deben proporcionarse juntos")
    report = build_report(args.symbol, args.chain, args.contract, args.defillama_slug, args.reference_price)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({"symbol": args.symbol.upper(), "output": args.out,
                      "sources": {k: v.get("status", "OK") for k, v in report["sources"].items()}},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()

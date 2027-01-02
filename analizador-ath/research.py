#!/usr/bin/env python3
"""Optional fundamental/on-chain/news research. Never identifies a token by ticker alone."""
import argparse
import json
import os
import time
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


def dexscreener_search(symbol):
    url = "https://api.dexscreener.com/latest/dex/search?" + urllib.parse.urlencode({"q": symbol})
    payload = request_json(url)
    pairs = payload.get("pairs") or []
    # Symbol search is candidate discovery only; never claim identity from ticker match.
    candidates = []
    for p in pairs:
        base = p.get("baseToken") or {}
        quote = p.get("quoteToken") or {}
        if str(base.get("symbol", "")).upper() != symbol.upper():
            continue
        candidates.append({
            "chain_id": p.get("chainId"), "dex_id": p.get("dexId"),
            "base_token": base, "quote_token": quote,
            "pair_address": p.get("pairAddress"), "price_usd": p.get("priceUsd"),
            "liquidity_usd": (p.get("liquidity") or {}).get("usd"),
            "volume_24h_usd": (p.get("volume") or {}).get("h24"),
            "fdv_usd": p.get("fdv"), "market_cap_usd": p.get("marketCap"),
            "pair_created_at": p.get("pairCreatedAt"), "url": p.get("url")
        })
    candidates.sort(key=lambda x: float(x.get("liquidity_usd") or 0), reverse=True)
    return {"identity_status": "UNVERIFIED_SYMBOL_MATCHES",
            "warning": "Coincidencia de símbolo; no demuestra que sea el mismo activo del contrato perpetuo Bitunix.",
            "candidate_count": len(candidates), "candidates": candidates[:12]}


def dexscreener_contract(chain, contract):
    url = "https://api.dexscreener.com/token-pairs/v1/" + urllib.parse.quote(chain, safe="") + "/" + urllib.parse.quote(contract, safe="")
    pairs = request_json(url)
    return {"identity_status": "CONTRACT_LOOKUP", "chain": chain, "contract": contract,
            "pairs": pairs[:20] if isinstance(pairs, list) else []}


def coingecko_coin(coin_id):
    key = os.getenv("COINGECKO_DEMO_API_KEY", "").strip()
    if not key:
        return {"status": "NOT_CONFIGURED", "note": "CoinGecko requiere API key incluso en Demo; configura COINGECKO_DEMO_API_KEY como GitHub Secret."}
    url = "https://api.coingecko.com/api/v3/coins/" + urllib.parse.quote(coin_id, safe="")
    headers = {"x-cg-demo-api-key": key}
    data = request_json(url, headers)
    market = data.get("market_data") or {}
    return {
        "id": data.get("id"), "name": data.get("name"), "symbol": data.get("symbol"),
        "description": (data.get("description") or {}).get("en", "")[:2500],
        "homepage": (data.get("links") or {}).get("homepage", [])[:3],
        "blockchain_site": (data.get("links") or {}).get("blockchain_site", [])[:5],
        "official_twitter": (data.get("links") or {}).get("twitter_screen_name"),
        "categories": data.get("categories", [])[:20],
        "genesis_date": data.get("genesis_date"),
        "market_cap_usd": (market.get("market_cap") or {}).get("usd"),
        "fully_diluted_valuation_usd": (market.get("fully_diluted_valuation") or {}).get("usd"),
        "circulating_supply": market.get("circulating_supply"),
        "total_supply": market.get("total_supply"), "max_supply": market.get("max_supply"),
        "ath_usd": (market.get("ath") or {}).get("usd"),
        "ath_change_pct": (market.get("ath_change_percentage") or {}).get("usd"),
        "market_data_source": "CoinGecko"
    }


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


def build_report(symbol, chain=None, contract=None, coingecko_id=None, defillama_slug=None):
    report = {
        "schema_version": "1.0", "symbol": symbol.upper(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "identity_policy": "No identity, tokenomics, or project claims are assigned from ticker alone.",
        "sources": {}
    }
    report["sources"]["dexscreener_symbol_candidates"] = safe_call(lambda: dexscreener_search(symbol))
    if chain and contract:
        report["sources"]["dexscreener_contract"] = safe_call(lambda: dexscreener_contract(chain, contract))
    else:
        report["sources"]["dexscreener_contract"] = {"status": "NOT_CONFIGURED", "note": "Falta chain + contract exactos."}
    if coingecko_id:
        report["sources"]["coingecko"] = safe_call(lambda: coingecko_coin(coingecko_id))
    else:
        report["sources"]["coingecko"] = {"status": "NOT_CONFIGURED", "note": "Falta CoinGecko ID validado; no resolver automáticamente por símbolo."}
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
    parser.add_argument("--coingecko-id")
    parser.add_argument("--defillama-slug")
    parser.add_argument("--out", default="ath_research.json")
    args = parser.parse_args()
    if bool(args.chain) != bool(args.contract):
        parser.error("--chain y --contract deben proporcionarse juntos")
    report = build_report(args.symbol, args.chain, args.contract, args.coingecko_id, args.defillama_slug)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({"symbol": args.symbol.upper(), "output": args.out,
                      "sources": {k: v.get("status", "OK") for k, v in report["sources"].items()}},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()

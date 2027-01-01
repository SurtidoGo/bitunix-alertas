#!/usr/bin/env python3
"""Public-market snapshot for a crypto symbol; standard library only."""
import argparse
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UA = "SurtidoGo-ATH-Research/1.0"

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True, help="e.g. MAGMAUSDT")
    parser.add_argument("--out", default="ath_snapshot.json")
    args = parser.parse_args()
    symbol = args.symbol.upper().replace("/", "").strip()
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    result = {
        "requested_symbol": symbol,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sources": {},
        "warnings": [
            "Snapshot is not a trade signal.",
            "Binance futures data may differ from Bitunix prices.",
            "Candle-window highs are not guaranteed to be the token's all-time high."
        ],
    }

    try:
        search = get_json("https://api.coingecko.com/api/v3/search?" +
                          urllib.parse.urlencode({"query": base}))
        matches = [c for c in search.get("coins", [])
                   if c.get("symbol", "").upper() == base]
        result["coingecko_matches"] = matches[:5]
        result["sources"]["coingecko_search"] = "https://api.coingecko.com/api/v3/search"
    except Exception as exc:
        result["coingecko_error"] = str(exc)

    try:
        encoded = urllib.parse.quote(symbol, safe="")
        ticker = get_json(f"https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={encoded}")
        premium = get_json(f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={encoded}")
        result["binance_futures"] = {"ticker_24h": ticker, "premium_index": premium}
        result["sources"]["binance_futures"] = "https://fapi.binance.com"
        for interval in ("15m", "1h", "4h"):
            rows = get_json(
                "https://fapi.binance.com/fapi/v1/klines?" +
                urllib.parse.urlencode({"symbol": symbol, "interval": interval, "limit": 120})
            )
            candles = [{
                "open_time": row[0], "open": row[1], "high": row[2],
                "low": row[3], "close": row[4], "volume": row[5],
                "close_time": row[6], "quote_volume": row[7], "trades": row[8]
            } for row in rows]
            result.setdefault("candles", {})[interval] = candles
    except Exception as exc:
        result["binance_error"] = str(exc)

    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps({
        "symbol": symbol,
        "coingecko_matches": len(result.get("coingecko_matches", [])),
        "binance_data": "binance_futures" in result,
        "output": args.out
    }, ensure_ascii=False))

if __name__ == "__main__":
    main()

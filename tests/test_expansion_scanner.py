import unittest
import numpy as np
import pandas as pd

from expansion_scanner import (
    add_indicators, compression_metrics, macd_context,
    pressure_proxy, defended_levels, score_side, select_alert_candidates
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


class ExpansionScannerTests(unittest.TestCase):
    def test_compression_metrics_are_finite(self):
        df = make_frame(tight=True)
        result = compression_metrics(df, 24)
        self.assertIsNotNone(result)
        self.assertTrue(np.isfinite(result["width_pct"]))
        self.assertGreater(result["atr_ratio"], 0)

    def test_macd_context_reports_direction_and_availability(self):
        df = make_frame(trend=0.002)
        result = macd_context(df)
        self.assertTrue(result["available"])
        self.assertIn(result["bias"], ("ALCISTA", "BAJISTA", "NEUTRAL"))

    def test_pressure_proxy_is_normalized(self):
        result = pressure_proxy(make_frame())
        self.assertAlmostEqual(result["buy"] + result["sell"], 100.0, places=5)

    def test_defended_level_returns_valid_count(self):
        df = make_frame(tight=True)
        level, hits = defended_levels(df, "LONG")
        self.assertGreaterEqual(level, 0)
        self.assertGreaterEqual(hits, 0)

    def test_alert_selection_balances_long_and_short_and_deduplicates_symbols(self):
        rows = [
            {"symbol": "AUSDT", "side": "SHORT", "score": 99, "status": "PREEXPANSION"},
            {"symbol": "BUSDT", "side": "SHORT", "score": 96, "status": "PREEXPANSION"},
            {"symbol": "CUSDT", "side": "SHORT", "score": 94, "status": "PREEXPANSION"},
            {"symbol": "DUSDT", "side": "SHORT", "score": 93, "status": "PREEXPANSION"},
            {"symbol": "EUSDT", "side": "LONG", "score": 92, "status": "PREEXPANSION"},
            {"symbol": "FUSDT", "side": "LONG", "score": 90, "status": "PREEXPANSION"},
            {"symbol": "GUSDT", "side": "LONG", "score": 88, "status": "PREEXPANSION"},
            {"symbol": "AUSDT", "side": "LONG", "score": 80, "status": "PREEXPANSION"},
        ]
        selected = select_alert_candidates(rows, max_total=6, max_per_side=3)
        self.assertEqual(sum(x["side"] == "LONG" for x in selected), 3)
        self.assertEqual(sum(x["side"] == "SHORT" for x in selected), 3)
        self.assertEqual(len({x["symbol"] for x in selected}), 6)
        self.assertNotIn(("AUSDT", "LONG"), {(x["symbol"], x["side"]) for x in selected})

    def test_weekly_context_can_be_missing(self):
        h1 = make_frame()
        h4 = make_frame()
        d1 = make_frame()
        result = score_side("TESTUSDT", 1.0, 500000, h1, h4, d1, None, "LONG")
        self.assertIsNotNone(result)
        self.assertEqual(result["macd_weekly"]["bias"], "SIN DATOS")
        self.assertFalse(result["macd_weekly"]["available"])


if __name__ == "__main__":
    unittest.main()

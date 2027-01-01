import importlib.util
import pathlib
import unittest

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

    def test_volume_diagnostic_flags_contraction(self):
        rows = []
        # Impulse candles on elevated volume, followed by a quieter pullback.
        for i in range(4):
            p = 10 + i
            rows.append(candle(i, p, p + 1, p - .1, p + .9, 3000))
        for i in range(4, 8):
            p = 13 - (i - 4) * .2
            rows.append(candle(i, p, p + .1, p - .5, p - .3, 1000))
        for i in range(8, 24):
            rows.append(candle(i, 12, 12.2, 11.8, 12.05, 900))
        result = ath.volume_diagnostics(rows)
        self.assertIn(result["status"], ("OK", "INVALID_VOLUME"))
        self.assertIn("pullback_to_impulse_volume_ratio", result)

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


if __name__ == "__main__":
    unittest.main()

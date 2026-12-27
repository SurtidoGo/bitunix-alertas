import unittest
import numpy as np
import pandas as pd

import investigacion_rupturas as engine


def candles(times, closes):
    rows = []
    for t, c in zip(times, closes):
        rows.append({
            "time": int(t), "open": float(c), "high": float(c) + 0.2,
            "low": float(c) - 0.2, "close": float(c), "quoteVol": 1000.0,
            "baseVol": 10.0
        })
    return pd.DataFrame(rows)


class ResearchEngineTests(unittest.TestCase):
    def test_equity_token_is_excluded(self):
        ok, reason = engine.contract_is_crypto({}, "MSTRUSDT")
        self.assertFalse(ok)
        self.assertEqual(reason, "base_excluida")

    def test_regular_crypto_candidate_is_not_excluded_by_symbol(self):
        ok, _ = engine.contract_is_crypto({}, "BTCUSDT")
        self.assertTrue(ok)

    def test_htf_context_is_available_only_after_close(self):
        m15 = candles([0, 900000, 1800000, 2700000, 3600000],
                      [100, 100, 100, 100, 100])
        h1 = candles([0, 3600000, 7200000], [100, 110, 120])
        h4 = candles([0, 14400000], [100, 100])
        out = engine.with_context(engine.indicators(m15),
                                  engine.indicators(h1),
                                  engine.indicators(h4))
        # La primera vela 1H abre en 0, pero no está disponible hasta 3.600.000 ms.
        self.assertTrue(pd.isna(out.loc[0, "h1_available_time"]))
        self.assertEqual(int(out.loc[3, "h1_available_time"]), 3600000)

    def test_confirmed_breakout_is_not_blocked_by_wick_proxy(self):
        n = 130
        times = np.arange(n, dtype=np.int64) * 900000
        closes = np.full(n, 100.0)
        opens = closes.copy()
        highs = closes + 0.2
        lows = closes - 0.2
        # Ruptura amplia en una vela 15m: debe generar proxy y confirmación por cierre.
        opens[80], closes[80], highs[80], lows[80] = 100.0, 102.0, 102.5, 99.9
        m15 = pd.DataFrame({
            "time": times, "open": opens, "high": highs, "low": lows,
            "close": closes, "quoteVol": np.full(n, 1000.0),
            "baseVol": np.full(n, 10.0)
        })
        h1_times = np.arange(34, dtype=np.int64) * 3600000
        h4_times = np.arange(10, dtype=np.int64) * 14400000
        h1 = candles(h1_times, np.full(len(h1_times), 100.0))
        h4 = candles(h4_times, np.full(len(h4_times), 100.0))
        found = engine.detect("TESTUSDT", m15, h1, h4)
        same_bar = [x["type"] for x in found if x["bar_index"] == 80 and x["side"] == "LONG"]
        self.assertIn("BREAK_WICK_PROXY", same_bar)
        self.assertIn("BREAK_CONFIRMED", same_bar)

    def test_mfe_mae_use_full_horizon_after_early_take_profit(self):
        old_cost = engine.COST_PCT
        try:
            engine.COST_PCT = 0.0
            d = pd.DataFrame([
                {"time": i*900000, "open": 100.0, "high": h, "low": l,
                 "close": c, "quoteVol": 1000.0}
                for i,(h,l,c) in enumerate([
                    (100.2,99.8,100.0), (100.2,99.8,100.0),
                    (101.0,99.9,100.5), (102.5,99.5,101.0)
                ])
            ])
            event = {"bar_index":1,"entry":100.0,"stop":99.0,"side":"LONG","risk_pct":1.0}
            out = engine.evaluate(event,d)
            self.assertEqual(out["outcome_0_5R"],"TP_FIRST")
            self.assertAlmostEqual(out["mfe_R"],2.5)
            self.assertAlmostEqual(out["mae_R"],0.5)
        finally:
            engine.COST_PCT = old_cost

    def test_stop_has_priority_when_tp_and_sl_hit_same_candle(self):
        old_cost = engine.COST_PCT
        try:
            engine.COST_PCT = 0.0
            d = pd.DataFrame([
                {"time": i*900000, "open": 100.0, "high": h, "low": l,
                 "close": 100.0, "quoteVol": 1000.0}
                for i,(h,l) in enumerate([(100.2,99.8),(100.2,99.8),(101.0,98.9)])
            ])
            event = {"bar_index":1,"entry":100.0,"stop":99.0,"side":"LONG","risk_pct":1.0}
            out = engine.evaluate(event,d)
            self.assertEqual(out["outcome_0_5R"],"SL_FIRST")
            self.assertEqual(out["gross_R_0_5R"],-1.0)
        finally:
            engine.COST_PCT = old_cost


if __name__ == "__main__":
    unittest.main()

import unittest
import pandas as pd
from pullback_strategy import analyze_15m_pullback


class PullbackStrategyTests(unittest.TestCase):
    def make_frame(self, closes):
        rows = []
        for i, close in enumerate(closes):
            rows.append({"time": i * 900000, "open": close * 0.999,
                         "high": close * 1.002, "low": close * 0.998,
                         "close": close, "quoteVol": 1000})
        return pd.DataFrame(rows)

    def test_requires_enough_closed_candles(self):
        result = analyze_15m_pullback(self.make_frame([1.0] * 20))
        self.assertEqual(result["stage"], "DATOS_INSUFICIENTES")

    def test_returns_ma5_ma10_ma20_and_stage(self):
        closes = [1 + i * 0.001 for i in range(50)]
        result = analyze_15m_pullback(self.make_frame(closes))
        self.assertIn(result["stage"], {"DESPERTANDO", "PRIMER_RETROCESO",
                                        "CONTINUACION", "OBSERVAR",
                                        "RIESGO_CAMBIO_TENDENCIA"})
        self.assertGreater(result["ma5"], 0)
        self.assertGreater(result["ma10"], 0)
        self.assertGreater(result["ma20"], 0)

    def test_detects_ma20_breakdown_risk(self):
        closes = [1 + i * 0.002 for i in range(40)] + [1.01] * 10
        result = analyze_15m_pullback(self.make_frame(closes), price=0.98)
        self.assertEqual(result["stage"], "RIESGO_CAMBIO_TENDENCIA")


if __name__ == "__main__":
    unittest.main()

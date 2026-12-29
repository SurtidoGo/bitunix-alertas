import unittest
import pandas as pd
from strategy_filters import (
    filtrar_velas_cerradas, validar_regimen_4h,
    calidad_accion_precio, nivel_opuesto_mas_cercano
)


class StrategyFilterTests(unittest.TestCase):
    def test_excludes_open_15m_candle(self):
        df = pd.DataFrame({"time": [0, 900000, 1800000]})
        got = filtrar_velas_cerradas(df, "15m", 2600000)
        self.assertEqual(got["time"].tolist(), [0, 900000])

    def test_unknown_interval_fails_closed(self):
        self.assertIsNone(filtrar_velas_cerradas(pd.DataFrame({"time":[0]}), "2m", 999999))

    def test_regime_requires_ema50_slope(self):
        df = pd.DataFrame({
            "ema20": [12]*8, "ema50": [8,8.5,9,9.5,10,10.5,11,12],
            "close": [13]*8
        })
        self.assertTrue(validar_regimen_4h(df, "LONG"))
        df.loc[7, "ema50"] = 11
        self.assertFalse(validar_regimen_4h(df, "LONG"))

    def test_long_candle_quality_and_fomo(self):
        good = pd.DataFrame([{"open":10,"high":12,"low":9.8,"close":11.8}])
        self.assertTrue(calidad_accion_precio(good, "LONG", 2)[0])
        extended = pd.DataFrame([{"open":10,"high":13,"low":9.8,"close":12.8}])
        self.assertFalse(calidad_accion_precio(extended, "LONG", 1)[0])

    def test_opposite_level_detects_resistance(self):
        rows=[]
        for i in range(35):
            rows.append({"high": 10 + (2 if i in (10,20) else 0),
                         "low": 9, "close": 9.5})
        df=pd.DataFrame(rows)
        result=nivel_opuesto_mas_cercano(df, 10.5, "LONG", 1)
        self.assertIsNotNone(result["level"])
        self.assertGreater(result["distance_atr"], 0)


if __name__ == "__main__":
    unittest.main()

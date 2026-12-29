import unittest
import pandas as pd
from strategy_filters import (
    filtrar_velas_cerradas, validar_regimen_4h,
    calidad_accion_precio, nivel_opuesto_mas_cercano,
    evaluar_libro_ordenes
)
from monitor_ob_retest import _zona_reciente


class StrategyFilterTests(unittest.TestCase):
    def test_excludes_open_15m_candle(self):
        df = pd.DataFrame({"time": [0, 900000, 1800000]})
        got = filtrar_velas_cerradas(df, "15m", 2600000)
        self.assertEqual(got["time"].tolist(), [0, 900000])

    def test_unknown_interval_fails_closed(self):
        self.assertIsNone(filtrar_velas_cerradas(pd.DataFrame({"time":[0]}), "2m", 999999))

    def test_regime_requires_ema50_slope(self):
        df = pd.DataFrame({
            "ema20": [14]*8, "ema50": [8,8.5,9,9.5,10,10.5,11,12],
            "close": [15]*8
        })
        self.assertTrue(validar_regimen_4h(df, "LONG"))
        df.loc[7, "ema50"] = 9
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


    def test_supply_zone_is_not_fresh_after_revisit(self):
        rows = []
        for i in range(40):
            rows.append({
                "time": i * 3600000, "open": 8.5, "high": 8.6,
                "low": 8.4, "close": 8.5, "atr": 1.0
            })
        rows[30].update({"open": 10.2, "high": 10.6, "low": 9.9, "close": 10.5})
        rows[31].update({"open": 10.5, "high": 10.6, "low": 8.4, "close": 8.5})
        rows[35].update({"high": 10.2, "low": 9.95})
        self.assertIsNone(_zona_reciente(pd.DataFrame(rows), "SUPPLY"))

    def test_supply_zone_remains_fresh_without_revisit(self):
        rows = []
        for i in range(40):
            rows.append({
                "time": i * 3600000, "open": 8.5, "high": 8.6,
                "low": 8.4, "close": 8.5, "atr": 1.0
            })
        rows[30].update({"open": 10.2, "high": 10.6, "low": 9.9, "close": 10.5})
        rows[31].update({"open": 10.5, "high": 10.6, "low": 8.4, "close": 8.5})
        zona = _zona_reciente(pd.DataFrame(rows), "SUPPLY")
        self.assertIsNotNone(zona)


    def test_orderbook_accepts_tight_spread_and_depth(self):
        book = {
            "bids": [["1.000", "2000"], ["0.999", "1000"]],
            "asks": [["1.001", "2000"], ["1.002", "1000"]]
        }
        result = evaluar_libro_ordenes(book)
        self.assertTrue(result["valid"])
        self.assertLessEqual(result["spread_pct"], 0.35)

    def test_orderbook_rejects_wide_spread(self):
        book = {
            "bids": [["0.990", "5000"]],
            "asks": [["1.010", "5000"]]
        }
        result = evaluar_libro_ordenes(book)
        self.assertFalse(result["valid"])

    def test_orderbook_rejects_missing_depth(self):
        self.assertIsNone(evaluar_libro_ordenes({"bids": [], "asks": []}))


if __name__ == "__main__":
    unittest.main()

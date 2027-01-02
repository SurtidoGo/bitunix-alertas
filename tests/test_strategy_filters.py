import unittest
import pandas as pd
from strategy_filters import (
    filtrar_velas_cerradas, validar_regimen_4h,
    calidad_accion_precio, confirmar_volumen, nivel_opuesto_mas_cercano,
    evaluar_libro_ordenes
)
from monitor_ob_retest import _zona_reciente
from main import detectar_fvg
from strategy_filters import evaluar_libro_ordenes


class StrategyFilterTests(unittest.TestCase):
    def test_excludes_open_15m_candle(self):
        df = pd.DataFrame({"time": [0, 900000, 1800000]})
        got = filtrar_velas_cerradas(df, "15m", 2600000)
        self.assertEqual(got["time"].tolist(), [0, 900000])

    def test_unknown_interval_fails_closed(self):
        self.assertIsNone(filtrar_velas_cerradas(pd.DataFrame({"time":[0]}), "2m", 999999))

    def test_short_regime_requires_falling_ema50_and_price_below_ema20(self):
        df = pd.DataFrame({
            "ema20": [8]*8, "ema50": [12,11.5,11,10.5,10,9.5,9,8.5],
            "close": [7]*8
        })
        self.assertTrue(validar_regimen_4h(df, "SHORT"))
        df.loc[7, "close"] = 9
        self.assertFalse(validar_regimen_4h(df, "SHORT"))

    def test_volume_confirmation_uses_closed_candle_rvol(self):
        good = pd.DataFrame([{"vol_ratio": 1.25}])
        weak = pd.DataFrame([{"vol_ratio": 1.10}])
        self.assertTrue(confirmar_volumen(good, "LONG"))
        self.assertTrue(confirmar_volumen(good, "SHORT"))
        self.assertFalse(confirmar_volumen(weak, "LONG"))
        self.assertFalse(confirmar_volumen(None, "LONG"))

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


    def test_round_number_becomes_psychological_resistance(self):
        df = pd.DataFrame({
            "high": [0.046] * 30, "low": [0.044] * 30,
            "close": [0.045] * 30
        })
        result = nivel_opuesto_mas_cercano(df, 0.0472, "LONG", 0.001)
        self.assertAlmostEqual(result["level"], 0.05, places=8)
        self.assertEqual(result["kind"], "NIVEL PSICOLÓGICO")

    def test_orderbook_rejects_wide_spread(self):
        book = {
            "asks": [[100.5, 100], [100.6, 100]],
            "bids": [[99.5, 100], [99.4, 100]]
        }
        result = evaluar_libro_ordenes(book)
        self.assertFalse(result["valid"])

    def test_orderbook_accepts_tight_spread_and_depth(self):
        book = {
            "asks": [[100.01, 100], [100.02, 100]],
            "bids": [[100.00, 100], [99.99, 100]]
        }
        result = evaluar_libro_ordenes(book)
        self.assertTrue(result["valid"])

    def test_long_fvg_rejected_after_partial_mitigation(self):
        rows = []
        for i in range(42):
            rows.append({
                "open": 9.5, "high": 9.8, "low": 9.2,
                "close": 9.5, "atr": 1.0
            })
        rows[37].update({"open": 9.7, "high": 10.0, "low": 9.6, "close": 9.8})
        rows[38].update({"open": 10.1, "high": 12.2, "low": 10.1, "close": 12.0})
        rows[39].update({"open": 11.8, "high": 12.0, "low": 11.5, "close": 11.8})
        rows[40].update({"open": 11.7, "high": 11.9, "low": 11.2, "close": 11.5})
        self.assertIsNone(detectar_fvg(pd.DataFrame(rows), "LONG"))

    def test_long_fvg_kept_if_not_revisited(self):
        rows = []
        for i in range(42):
            rows.append({
                "open": 9.5, "high": 9.8, "low": 9.2,
                "close": 9.5, "atr": 1.0
            })
        rows[37].update({"open": 9.7, "high": 10.0, "low": 9.6, "close": 9.8})
        rows[38].update({"open": 10.1, "high": 12.2, "low": 10.1, "close": 12.0})
        rows[39].update({"open": 11.8, "high": 12.0, "low": 11.5, "close": 11.8})
        self.assertEqual(detectar_fvg(pd.DataFrame(rows), "LONG"), (10.0, 11.5))


if __name__ == "__main__":
    unittest.main()

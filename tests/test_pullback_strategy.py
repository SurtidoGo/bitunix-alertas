import unittest
import pandas as pd
from pullback_strategy import analyze_15m_pullback


class PullbackStrategyTests(unittest.TestCase):
    def make_frame(self, closes):
        rows=[]
        for i,c in enumerate(closes):
            rows.append({"time":i*900000,"open":c*0.999,"high":c*1.002,
                         "low":c*0.998,"close":c,"quoteVol":1000})
        return pd.DataFrame(rows)

    def test_requires_enough_closed_candles(self):
        self.assertEqual(analyze_15m_pullback(self.make_frame([1.0]*20))["stage"],
                         "DATOS_INSUFICIENTES")

    def test_returns_ma5_ma10_ma20_and_stage(self):
        r=analyze_15m_pullback(self.make_frame([1+i*.001 for i in range(60)]))
        self.assertIn(r["stage"],{"DESPERTANDO","PRIMER_RETROCESO",
            "PRIMER_RETROCESO_EXTENDIDO","CONTINUACION","EXTENDIDA_ESPERAR_MA20",
            "RUPTURA_EXTENDIDA_ESPERAR_RETEST","OBSERVAR","RIESGO_CAMBIO_TENDENCIA",
            "PERDIDA_MA20_ESPERAR_RECUPERACION"})
        self.assertGreater(r["ma5"],0); self.assertGreater(r["ma10"],0)
        self.assertGreater(r["ma20"],0)

    def test_rejects_stale_touch_when_current_price_is_extended(self):
        closes=[1+i*.001 for i in range(60)]
        r=analyze_15m_pullback(self.make_frame(closes),price=1.20)
        self.assertFalse(r["confirmed"])
        self.assertGreater(r["distance_to_ma20_pct"],r["max_entry_extension_pct"])

    def test_detects_ma20_breakdown_risk(self):
        closes=[1+i*.002 for i in range(40)]+[1.01]*10
        r=analyze_15m_pullback(self.make_frame(closes),price=.98)
        self.assertEqual(r["stage"],"RIESGO_CAMBIO_TENDENCIA")


if __name__=="__main__":
    unittest.main()

import unittest
import pandas as pd
from hype_strategy import analyze_hype_base


class HypeBaseTests(unittest.TestCase):
    def frame(self, break_floor=False):
        rows=[]
        for i in range(90):
            close=10.00 + (0.04 if i%2 else -0.02)
            rows.append({"time":i*14400000,"open":close-0.01,"high":10.20,
                         "low":9.80+(0.02 if i%5 else 0),"close":close,"quoteVol":100})
        rows[72].update({"open":10.0,"high":11.2,"low":9.8,"close":11.0,"quoteVol":350})
        for i in range(73,90):
            rows[i].update({"open":10.75,"high":11.0,"low":10.25,"close":10.70,"quoteVol":120})
        if break_floor:
            rows[82].update({"open":9.7,"high":9.9,"low":9.2,"close":9.4,"quoteVol":200})
        return pd.DataFrame(rows)

    def test_requires_history(self):
        self.assertEqual(analyze_hype_base(pd.DataFrame())["hype_stage"],"DATOS_INSUFICIENTES")

    def test_volume_breakout_then_retest_and_two_day_hold(self):
        r=analyze_hype_base(self.frame(),current_price=10.4)
        self.assertEqual(r["hype_stage"],"RETEST_BASE_DEFENDIDA")
        self.assertTrue(r["hype_confirmed"])
        self.assertGreaterEqual(r["base_hold_days"],2)

    def test_fails_if_base_floor_is_lost(self):
        r=analyze_hype_base(self.frame(True),current_price=9.4)
        self.assertEqual(r["hype_stage"],"RUPTURA_FALLIDA_BASE_PERDIDA")


    def test_single_wick_sweep_does_not_invalidate_defended_base(self):
        d=self.frame()
        d.loc[82,"low"]=9.2
        d.loc[82,"close"]=10.0
        d.loc[82,"open"]=9.7
        r=analyze_hype_base(d,current_price=10.4)
        self.assertEqual(r["hype_stage"],"RETEST_BASE_DEFENDIDA")
        self.assertTrue(r["base_sweep_wick"])
        self.assertFalse(r["base_floor_close_breach"])

    def test_retest_without_reclaim_waits(self):
        d=self.frame()
        d.loc[89,"close"]=10.0
        r=analyze_hype_base(d,current_price=10.0)
        self.assertEqual(r["hype_stage"],"BASE_DEFENDIDA_ESPERAR_RECLAIM")
        self.assertFalse(r["hype_confirmed"])


if __name__=="__main__":
    unittest.main()

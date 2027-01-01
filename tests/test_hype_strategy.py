import unittest
import pandas as pd
from hype_strategy import analyze_hype_base


def frame(rows):
    return pd.DataFrame(rows)


class HypeBaseTests(unittest.TestCase):
    def test_detects_volume_breakout_then_base_defense_and_reclaim(self):
        rows=[]
        for i in range(90):
            price=10 + (i%3)*0.02
            rows.append({"time":i*14400000,"open":price,"high":10.2,"low":9.8,
                         "close":10.05,"quoteVol":100})
        # Breakout above the preceding base with a volume spike.
        rows[72].update({"open":10.0,"high":11.2,"low":10.0,"close":11.0,"quoteVol":350})
        # Pullback retests breakout zone while the multi-day base low remains defended.
        for i in range(73,90):
            rows[i].update({"open":10.8,"high":11.0,"low":10.45,"close":10.7,"quoteVol":120})
        result=analyze_hype_base(frame(rows),current_price=10.9)
        self.assertEqual(result["hype_stage"],"RETEST_BASE_DEFENDIDA")
        self.assertTrue(result["hype_confirmed"])

    def test_does_not_confirm_if_base_low_breaks(self):
        rows=[]
        for i in range(90):
            rows.append({"time":i*14400000,"open":10,"high":10.2,"low":9.8,
                         "close":10.05,"quoteVol":100})
        rows[72].update({"open":10,"high":11.2,"low":10,"close":11,"quoteVol":350})
        rows[80].update({"open":9.7,"high":9.9,"low":9.2,"close":9.4,"quoteVol":200})
        result=analyze_hype_base(frame(rows),current_price=9.4)
        self.assertEqual(result["hype_stage"],"RUPTURA_FALLIDA_BASE_PERDIDA")

    def test_needs_sufficient_history(self):
        self.assertEqual(analyze_hype_base(frame([]))["hype_stage"],"DATOS_INSUFICIENTES")


if __name__=="__main__":
    unittest.main()

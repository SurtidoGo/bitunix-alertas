import unittest
import pandas as pd
from hype_strategy import analyze_hype_base

class HypeBaseTests(unittest.TestCase):
 def test_requires_history(self):
  self.assertEqual(analyze_hype_base(pd.DataFrame())["hype_stage"],"DATOS_INSUFICIENTES")
 def test_breakout_with_base_hold(self):
  rows=[{"time":i*14400000,"open":10,"high":10.2,"low":9.8,"close":10.05,"quoteVol":100} for i in range(90)]
  rows[72].update({"high":11.2,"close":11,"quoteVol":350})
  for i in range(73,90): rows[i].update({"open":10.8,"high":11,"low":10.25,"close":10.7,"quoteVol":120})
  r=analyze_hype_base(pd.DataFrame(rows),10.4)
  self.assertEqual(r["hype_stage"],"RETEST_BASE_DEFENDIDA")
  self.assertTrue(r["hype_confirmed"])
 def test_failed_base(self):
  rows=[{"time":i*14400000,"open":10,"high":10.2,"low":9.8,"close":10.05,"quoteVol":100} for i in range(90)]
  rows[72].update({"high":11.2,"close":11,"quoteVol":350})
  rows[80].update({"open":9.7,"high":9.9,"low":9.2,"close":9.4,"quoteVol":200})
  self.assertEqual(analyze_hype_base(pd.DataFrame(rows),9.4)["hype_stage"],"RUPTURA_FALLIDA_BASE_PERDIDA")
if __name__=="__main__": unittest.main()

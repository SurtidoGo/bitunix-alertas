import unittest

import pandas as pd

from monitor_ob_retest import _detectar_doble_techo_suelo


def make_frame(kind, confirmed=True):
    rows = []
    for i in range(50):
        rows.append({
            "time": i * 900000,
            "open": 100.0,
            "high": 105.0,
            "low": 95.0,
            "close": 101.0,
            "atr": 1.0,
            "vol_ratio": 1.2,
        })

    if kind == "top":
        for i in (10, 25):
            rows[i].update({"open": 108.0, "close": 109.0, "high": 110.0})
        # Valle entre los dos máximos: neckline = 95.
        rows[48].update({"open": 96.0, "close": 96.0})
        if confirmed:
            rows[49].update({"open": 96.0, "close": 94.0, "low": 93.0})
        else:
            rows[49].update({"open": 96.0, "close": 97.0})
    else:
        for i in (10, 25):
            rows[i].update({"open": 92.0, "close": 91.0, "low": 90.0})
        # Techo entre los dos mínimos: neckline = 105.
        rows[48].update({"open": 104.0, "close": 104.0})
        if confirmed:
            rows[49].update({"open": 104.0, "close": 106.0, "high": 107.0})
        else:
            rows[49].update({"open": 104.0, "close": 103.0})

    return pd.DataFrame(rows)


class DoublePatternTests(unittest.TestCase):
    def test_confirmed_double_top(self):
        result = _detectar_doble_techo_suelo(make_frame("top"))
        self.assertIsNotNone(result)
        self.assertEqual(result["pattern"], "DOBLE TECHO")
        self.assertEqual(result["side"], "SHORT")

    def test_confirmed_double_bottom(self):
        result = _detectar_doble_techo_suelo(make_frame("bottom"))
        self.assertIsNotNone(result)
        self.assertEqual(result["pattern"], "DOBLE SUELO")
        self.assertEqual(result["side"], "LONG")

    def test_double_pattern_without_relative_volume_is_not_alerted(self):
        frame = make_frame("top")
        frame.loc[49, "vol_ratio"] = 1.19
        self.assertIsNone(_detectar_doble_techo_suelo(frame))

    def test_pattern_without_neckline_break_is_not_alerted(self):
        self.assertIsNone(_detectar_doble_techo_suelo(make_frame("top", confirmed=False)))
        self.assertIsNone(_detectar_doble_techo_suelo(make_frame("bottom", confirmed=False)))


if __name__ == "__main__":
    unittest.main()

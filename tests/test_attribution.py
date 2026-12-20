import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import KLinePoint
from app.quant.attribution import BarRecord, _is_misjudged, run_attribution, summarize


def make_klines(n=300, trend=0.0, seed=11):
    import math, random
    rnd = random.Random(seed)
    out = []
    price = 10.0
    for i in range(n):
        price *= (1 + trend / 100.0 / 250.0 + 0.012 * math.sin(i / 10) + rnd.uniform(-0.01, 0.01))
        out.append(KLinePoint(
            date=f"2025-{1+i//30:02d}-{1+i%30:02d}", open=price, close=price,
            high=price * 1.01, low=price * 0.99, volume=1e6 + rnd.uniform(-2e5, 2e5),
        ))
    return out


class TestAttribution(unittest.TestCase):
    def test_misjudged(self):
        self.assertTrue(_is_misjudged("uptrend", -0.5))
        self.assertTrue(_is_misjudged("downtrend", 0.5))
        self.assertFalse(_is_misjudged("range", -5.0))
        self.assertFalse(_is_misjudged("uptrend", 0.5))

    def test_run_attribution(self):
        records = run_attribution("TEST", make_klines(300, trend=5.0))
        self.assertGreater(len(records), 100)
        self.assertTrue(all(r.cost >= 0 for r in records))
        self.assertTrue(all(0 <= r.final_pct <= 100 for r in records))

    def test_short_data(self):
        self.assertEqual(run_attribution("TEST", make_klines(50)), [])

    def test_summary_fields(self):
        records = run_attribution("TEST", make_klines(300, trend=5.0))
        s = summarize(records)
        for key in ("bars", "total_trades", "position_change_count", "total_cost",
                    "cost_pct_of_capital", "win_rate", "profit_factor",
                    "direction_wrong_pct", "scenario_misjudged_pct",
                    "avg_position_pct", "flat_pct", "guard_force_flat",
                    "down_value_contribution", "by_scenario"):
            self.assertIn(key, s)
        self.assertGreaterEqual(s["profit_factor"], 0)
        self.assertLessEqual(s["direction_wrong_pct"], 1.0)
        self.assertIn("uptrend", s["by_scenario"])

    def test_summary_empty(self):
        self.assertIn("error", summarize([]))


if __name__ == "__main__":
    unittest.main()

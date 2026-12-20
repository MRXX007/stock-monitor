import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.data.collector import DataCollector
from app.layers.intraday import market_state


class TestAutoEvaluate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataCollector(os.path.join(self.tmp.name, "m.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_insufficient_degrades(self):
        from tools.auto_evaluate import evaluate
        r = evaluate(self.store, "600519.SH", min_days=21)
        self.assertFalse(r["feasible"])
        self.assertIn("降级为提醒", r["verdict"])
        self.assertIn("保留原始数据", r["note"])

    def test_scenario_grouping(self):
        from tools.auto_evaluate import evaluate
        from app.core.models import MinutePoint
        import datetime as dt
        base = dt.date(2026, 1, 1)
        for d in range(21):
            day = (base + dt.timedelta(days=d)).isoformat()
            pts = []
            for i in range(240):
                price = 10.0 * (1 + 0.0002 * ((i % 20) - 10))
                pts.append(MinutePoint(f"{9+i//60:02d}:{i%60:02d}", price, 10.0, 1000.0))
            self.store.ingest_minutes("600519.SH", pts, trade_date=day)
        r = evaluate(self.store, "600519.SH", min_days=21)
        self.assertTrue(r["feasible"])
        self.assertIn("by_scenario", r)
        self.assertIn("verdict", r)
        # 无论达标与否都保留结论
        self.assertTrue(r["verdict"])

    def test_market_state_grouping(self):
        self.assertIn(market_state([10 + 0.01 * (i % 5) for i in range(30)], 0.5),
                      ("range", "biased"))
        self.assertEqual(market_state([10 * (1 + 0.001 * i) for i in range(30)], 3.5), "main_rally")


if __name__ == "__main__":
    unittest.main()

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.layers.intraday import THint
from app.layers.paper_trade import PaperTradeLog


class TestPaperTrade(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = PaperTradeLog(os.path.join(self.tmp.name, "paper.jsonl"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_no_order(self):
        h = THint("X", "positive_t", True, 10.0, "辅助提示", "风险", "成本", "range",
                  data_time="10:23", latency_ms=500, expected_space_pct=0.5,
                  cost_bps=15, net_margin_pct=0.35)
        r = self.log.record(h)
        self.assertTrue(r.simulated)
        self.assertIn("纸面", r.note)
        self.assertNotIn("下单", r.reason)

    def test_persistence(self):
        h = THint("X", "reverse_t", True, 10.0, "r", "risk", "cost", "range")
        self.log.record(h)
        log2 = PaperTradeLog(self.log.path)
        self.assertEqual(log2.summary()["total"], 1)

    def test_summary(self):
        for kind in ("positive_t", "reverse_t"):
            h = THint("X", kind, True, 10.0, "r", "risk", "cost", "range",
                      net_margin_pct=0.3)
            self.log.record(h)
        s = self.log.summary()
        self.assertEqual(s["enabled_hints"], 2)
        self.assertEqual(s["by_kind"]["positive_t"], 1)
        self.assertIn("不得外推", s["note"])


if __name__ == "__main__":
    unittest.main()

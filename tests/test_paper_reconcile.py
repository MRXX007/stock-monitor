import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.data.collector import DataCollector
from app.layers.intraday import THint
from app.layers.paper_trade import PaperTradeLog
from tools.paper_reconcile import load_paper, reconcile, summary


class TestPaperReconcile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.db = os.path.join(self.dir, "m.db")
        self.paper = os.path.join(self.dir, "paper.jsonl")
        self.store = DataCollector(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_paper_record_has_expired(self):
        log = PaperTradeLog(self.paper)
        h = THint("X", "positive_t", True, 10.0, "r", "risk", "cost", "range",
                  expired=True, net_margin_pct=0.3)
        rec = log.record(h)
        self.assertTrue(rec.expired)
        with open(self.paper, encoding="utf-8") as f:
            d = json.loads(f.readline())
        self.assertTrue(d["expired"])
        self.assertTrue(d["simulated"])

    def test_reconcile_win(self):
        # 事后价格上涨：正T低吸高抛盈利
        pts = [MinutePoint(f"10:{i:02d}", 10.0 + 0.01 * i, 10.0, 1000.0)
               for i in range(10)]
        self.store.ingest_minutes("X", pts, trade_date="2026-12-18")
        log = PaperTradeLog(self.paper)
        log.record(THint("X", "positive_t", True, 10.0, "r", "risk", "cost", "range",
                         data_time="2026-12-18 10:00", net_margin_pct=0.3, cost_bps=15))
        recs = load_paper(self.paper)
        res = reconcile(recs, self.db, horizon=5)
        self.assertTrue(res[0]["backfilled"])
        self.assertGreater(res[0]["net_pct"], 0)
        self.assertEqual(res[0]["result"], "win")

    def test_reconcile_stopped(self):
        # 事后价格暴跌：正T触发止损
        pts = [MinutePoint(f"10:{i:02d}", 10.0 - 0.05 * i, 10.0, 1000.0)
               for i in range(10)]
        self.store.ingest_minutes("X", pts, trade_date="2026-12-18")
        log = PaperTradeLog(self.paper)
        log.record(THint("X", "positive_t", True, 10.0, "r", "risk", "cost", "range",
                         data_time="2026-12-18 10:00", net_margin_pct=0.3, cost_bps=15))
        res = reconcile(load_paper(self.paper), self.db, horizon=5)
        self.assertTrue(res[0]["stopped"])
        self.assertEqual(res[0]["result"], "stopped")

    def test_summary_fields(self):
        s = summary([])
        for key in ("win_rate", "profit_factor", "avg_net_pct", "cost_pct_total",
                    "stopped_rate", "sample_enough", "min_samples", "win_rate_conclusion"):
            self.assertIn(key, s)
        self.assertFalse(s["sample_enough"])
        self.assertIn("样本不足30笔", s["win_rate_conclusion"])
        self.assertIn("不构成投资建议", s["note"])

    def test_original_unchanged(self):
        before = open(self.paper, encoding="utf-8").read() if os.path.exists(self.paper) else ""
        # 即使 reconcile 写出对账文件，原始 paper 不变
        out = os.path.join(self.dir, "reconcile.jsonl")
        reconcile(load_paper(self.paper), self.db, 5)
        after = open(self.paper, encoding="utf-8").read() if os.path.exists(self.paper) else ""
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()

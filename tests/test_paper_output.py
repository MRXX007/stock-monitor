"""纸面真实产出验证：合法形态 -> on_snapshot 产出 enabled 提示 -> paper.jsonl 字段完整。

形态来自已验证的 assist 触发路径（缩量企稳），非调信号参数。
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.layers.live_t import LiveTEngine
from app.layers.paper_trade import PaperTradeLog
from tools.paper_reconcile import summary


def make_trigger_points():
    """急跌后缩量企稳形态（已验证 assist 可触发正T）。"""
    pts = []
    for i in range(180):
        if i < 176:
            price, vol = 10.0 - 0.002 * i, 1000.0
        elif i < 179:
            price, vol = 9.65 - 0.01 * (i - 176), 100.0
        else:
            price, vol = 9.67, 100.0
        pts.append(MinutePoint(f"{9+i//60:02d}:{i%60:02d}", price, 10.0, vol))
    return pts


class TestPaperOutput(unittest.TestCase):
    def test_snapshot_emits_enabled_hint(self):
        eng = LiveTEngine()
        h = eng.on_snapshot("X", make_trigger_points(), base_shares=10000,
                            t_tradable_shares=5000, change_pct=0.5, latency_ms=200)
        self.assertTrue(h.enabled, h.reason)
        self.assertEqual(h.kind, "positive_t")

    def test_paper_record_fields_complete(self):
        eng = LiveTEngine()
        h = eng.on_snapshot("X", make_trigger_points(), base_shares=10000,
                            t_tradable_shares=5000, change_pct=0.5, latency_ms=200)
        with tempfile.TemporaryDirectory() as d:
            log = PaperTradeLog(os.path.join(d, "paper.jsonl"))
            log.record(h)
            with open(log.path, encoding="utf-8") as f:
                rec = json.loads(f.readline())
        for key in ("data_time", "latency_ms", "kind", "price", "cost_bps",
                    "net_margin_pct", "expired", "simulated"):
            self.assertIn(key, rec)
        self.assertTrue(rec["simulated"])
        self.assertFalse(rec["expired"])

    def test_summary_small_sample(self):
        eng = LiveTEngine()
        h = eng.on_snapshot("X", make_trigger_points(), base_shares=10000,
                            t_tradable_shares=5000, change_pct=0.5, latency_ms=200)
        recs = [{"enabled": True, "backfilled": False}]
        s = summary(recs)
        self.assertFalse(s["sample_enough"])
        self.assertIn("样本不足30笔", s["win_rate_conclusion"])


if __name__ == "__main__":
    unittest.main()

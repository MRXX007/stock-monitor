import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.layers.live_t import LiveTEngine, LiveTConfig


def mp(t, price, avg=10.0, vol=1000.0):
    return MinutePoint(t, price, avg, vol)


class TestLiveT(unittest.TestCase):
    def setUp(self):
        self.eng = LiveTEngine()

    def test_stream_updates_indicators(self):
        self.eng.set_base("X", existing_base=10000, t_tradable_shares=5000)
        for i in range(40):
            self.eng.on_minute("X", mp(f"{9+i//60:02d}:{i%60:02d}", 10.0 + 0.001 * i))
        st = self.eng.status("X")["X"]
        self.assertEqual(st["bars"], 40)
        self.assertFalse(st["stale"])

    def test_stale_degrades(self):
        self.eng.set_base("X", 10000, 5000)
        h = self.eng.on_minute("X", mp("09:31", 10.0),
                               latency_ms=200000)  # 200秒 > 180秒阈值
        self.assertFalse(h.enabled)
        self.assertIn("断流", h.reason)

    def test_t1_no_sell_today_bought(self):
        self.eng.set_base("X", existing_base=10000, t_tradable_shares=5000)
        self.eng.record_buy("X", 10000)  # 当天买入全部
        h = self.eng.on_minute("X", mp("09:31", 10.0))
        self.assertFalse(h.enabled)
        self.assertIn("当天买入不可卖", h.reason)

    def test_no_base_no_hint(self):
        h = self.eng.on_minute("X", mp("09:31", 10.0))
        self.assertFalse(h.enabled)
        self.assertIn("额度用尽", h.reason)

    def test_daily_limit(self):
        self.eng.set_base("X", 10000, 100000)
        for i in range(3):
            self.eng.confirm("X", "positive_t")
        h = self.eng.on_minute("X", mp("09:31", 10.0))
        self.assertFalse(h.enabled)
        self.assertIn("次数已用尽", h.reason)

    def test_hint_has_realtime_fields(self):
        self.eng.set_base("X", 10000, 5000)
        h = self.eng.on_minute("X", mp("09:31", 10.0), latency_ms=500)
        d = h.to_dict()
        for k in ("data_time", "latency_ms", "expired", "base_shares"):
            self.assertIn(k, d)

    def test_confirm_reduces_quota(self):
        self.eng.set_base("X", 10000, 5000)
        self.eng.on_minute("X", mp("09:31", 10.0))
        self.eng.confirm("X", "positive_t")
        st = self.eng.status("X")["X"]
        self.assertEqual(st["trades_today"], 1)
        self.assertLess(st["t_tradable_shares"], 5000)


if __name__ == "__main__":
    unittest.main()


class TestLiveTSnapshot(unittest.TestCase):
    def test_snapshot_no_data_insufficient(self):
        """快照模式用完整序列，不应因'分时数据不足'被挡（历史逐点的真实bug）。"""
        eng = LiveTEngine()
        pts = [mp(f"{9+i//60:02d}:{i%60:02d}", 10.0 + 0.01 * ((i % 7) - 3)) for i in range(180)]
        h = eng.on_snapshot("X", pts, base_shares=10000, t_tradable_shares=5000)
        self.assertNotIn("数据不足", h.reason)

    def test_snapshot_no_base(self):
        eng = LiveTEngine()
        pts = [mp(f"{9+i//60:02d}:{i%60:02d}", 10.0) for i in range(180)]
        h = eng.on_snapshot("X", pts, base_shares=0, t_tradable_shares=0)
        self.assertFalse(h.enabled)
        self.assertIn("底仓", h.reason)

    def test_snapshot_stale(self):
        eng = LiveTEngine()
        pts = [mp(f"{9+i//60:02d}:{i%60:02d}", 10.0) for i in range(180)]
        h = eng.on_snapshot("X", pts, latency_ms=200000, base_shares=10000,
                            t_tradable_shares=5000)
        self.assertFalse(h.enabled)
        self.assertIn("断流", h.reason)

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.layers.cost import check_net_margin, estimate_cost
from app.layers.intraday import IntradayTEngine, TEligibility


def dip_points(n=240, with_time=True):
    pts = []
    for i in range(n):
        if i < n - 4:
            price, vol = 10.0 - 0.002 * i, 1000.0
        elif i < n - 1:
            price, vol = 9.55 - 0.01 * (i - (n - 4)), 100.0
        else:
            price, vol = 9.57, 100.0
        # 时间从 09:30 起（最后一根约 13:29）
        t = (9 * 60 + 30 + i) // 60, (9 * 60 + 30 + i) % 60
        pts.append(MinutePoint(f"{t[0]:02d}:{t[1]:02d}", price, 10.0, vol))
    return pts


def elig(**kw):
    base = dict(base_position=1.0, amount_wan=5000, turnover_pct=2.0,
                base_shares=10000, t_tradable_shares=5000)
    base.update(kw)
    return TEligibility(**base)


class TestCostModel(unittest.TestCase):
    def test_stock_cost(self):
        bd = estimate_cost("stock")
        self.assertAlmostEqual(bd.total_bps, 20.0, places=1)  # 5+10+5
        self.assertGreater(bd.stamp_bps, 0)

    def test_etf_cost(self):
        bd = estimate_cost("etf")
        self.assertAlmostEqual(bd.total_bps, 10.0, places=1)  # 5+0+5
        self.assertEqual(bd.stamp_bps, 0)

    def test_net_margin_pass(self):
        r = check_net_margin(0.5, "stock", min_net_margin_pct=0.05)
        self.assertTrue(r.passed)
        self.assertGreater(r.net_margin_pct, 0)
        self.assertIn("佣金", r.detail)

    def test_net_margin_fail(self):
        r = check_net_margin(0.1, "stock", min_net_margin_pct=0.05)
        self.assertFalse(r.passed)  # 0.1% - 0.2% < 0.05%

    def test_etf_lower_cost(self):
        s = check_net_margin(0.25, "stock")
        e = check_net_margin(0.25, "etf")
        self.assertGreater(e.net_margin_pct, s.net_margin_pct)


class TestRealtimeHint(unittest.TestCase):
    def setUp(self):
        self.eng = IntradayTEngine()

    def test_no_tradable_shares(self):
        h = self.eng.assist("X", dip_points(), 0.5, elig=elig(base_shares=0, t_tradable_shares=0))
        self.assertFalse(h.enabled)
        self.assertIn("底仓股数", h.reason)

    def test_realtime_fields_present(self):
        h = self.eng.assist("X", dip_points(), 0.5,
                            elig=elig(data_time="13:29", latency_ms=850))
        d = h.to_dict()
        for k in ("data_time", "latency_ms", "base_shares", "kind_label",
                  "expected_space_pct", "cost_bps", "net_margin_pct", "stop_price"):
            self.assertIn(k, d)
        self.assertEqual(d["latency_ms"], 850.0)
        self.assertEqual(d["kind_label"] in ("正T", "反T", "无"), True)

    def test_expired_invalid(self):
        # data_time 09:35，as_of 10:00（25分钟前）→ 过期
        now = time.mktime(time.strptime("2026-12-20 10:00:00", "%Y-%m-%d %H:%M:%S"))
        h = self.eng.assist("X", dip_points(), 0.5,
                            elig=elig(data_time="09:35", as_of_ts=now))
        self.assertTrue(h.expired)
        self.assertFalse(h.to_dict()["enabled"])

    def test_fresh_not_expired(self):
        now = time.mktime(time.strptime("2026-12-20 10:00:00", "%Y-%m-%d %H:%M:%S"))
        h = self.eng.assist("X", dip_points(), 0.5,
                            elig=elig(data_time="09:59", as_of_ts=now))
        self.assertFalse(h.expired)

    def test_kind_label_mapping(self):
        from app.layers.intraday import THint
        h = THint("X", "positive_t", True, 10.0, "r", "risk", "cost", "range")
        self.assertEqual(h.to_dict()["kind_label"], "正T")


if __name__ == "__main__":
    unittest.main()

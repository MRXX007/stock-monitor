import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.layers.intraday import IntradayTEngine, TEligibility, TConfig


def flat_points(n=240, price=10.0, avg=10.0):
    return [MinutePoint(f"{9 + i // 60:02d}:{i % 60:02d}", price, avg, 1000.0)
            for i in range(n)]


def dip_points(n=240):
    """持续下跌 + 缩量 + 末根回升：可触发正T的形态。"""
    pts = []
    for i in range(n):
        if i < n - 4:
            price, vol = 10.0 - 0.002 * i, 1000.0
        elif i < n - 1:
            price, vol = 9.55 - 0.01 * (i - (n - 4)), 100.0
        else:
            price, vol = 9.57, 100.0
        pts.append(MinutePoint(f"{9 + i // 60:02d}:{i % 60:02d}", price, 10.0, vol))
    return pts


def eligible(**kw):
    base = dict(base_position=1.0, amount_wan=5000.0, turnover_pct=2.0)
    base.update(kw)
    return TEligibility(**base)


class TestAssistGate(unittest.TestCase):
    def setUp(self):
        self.eng = IntradayTEngine()
        self.pts = dip_points()

    def test_no_base_position(self):
        h = self.eng.assist("X", self.pts, 0.5, elig=eligible(base_position=0))
        self.assertFalse(h.enabled)
        self.assertIn("底仓", h.reason)

    def test_st_blocked(self):
        h = self.eng.assist("X", self.pts, 0.5, elig=eligible(is_st=True))
        self.assertIn("ST", h.reason)

    def test_suspended_blocked(self):
        h = self.eng.assist("X", self.pts, 0.5, elig=eligible(is_suspended=True))
        self.assertIn("停牌", h.reason)

    def test_liquidity_blocked(self):
        h = self.eng.assist("X", self.pts, 0.5, elig=eligible(amount_wan=500, turnover_pct=0.1))
        self.assertIn("流动性", h.reason)

    def test_limit_up_down_blocked(self):
        for pct in (9.6, -9.6):
            h = self.eng.assist("X", self.pts, pct, elig=eligible())
            self.assertFalse(h.enabled)
            self.assertIn("不做T", h.reason)

    def test_opening_turbulence_blocked(self):
        # 前30根振幅>2%
        pts = []
        for i in range(240):
            price = 10.0 * (1 + 0.005 * (i % 5 - 2)) if i < 30 else 10.0
            pts.append(MinutePoint(f"{9 + i // 60:02d}:{i % 60:02d}", price, 10.0, 1000.0))
        h = self.eng.assist("X", pts, 0.5, elig=eligible())
        self.assertFalse(h.enabled)
        self.assertIn("开盘", h.reason)

    def test_event_risk_blocked(self):
        h = self.eng.assist("X", self.pts, 0.5, elig=eligible(event_risk=True))
        self.assertIn("事件风险", h.reason)

    def test_index_one_way_blocks_positive(self):
        h = self.eng.assist("X", self.pts, 0.5, elig=eligible(index_change_pct=-3.0))
        if h.kind == "positive_t":
            self.assertFalse(h.enabled)
            self.assertIn("单边下跌", h.reason)

    def test_cost_disclosure(self):
        h = self.eng.assist("X", self.pts, 0.5, elig=eligible())
        d = h.to_dict()
        # 无买卖禁词
        for word in ("买入", "卖出", "买点", "卖点", "必涨", "下单"):
            self.assertNotIn(word, str(d))
        if h.enabled:
            self.assertIn("成本", h.cost_check)
            self.assertIn("佣金", h.cost_check)

    def test_no_auto_trade_disclaimer(self):
        h = self.eng.assist("X", self.pts, 0.5, elig=eligible())
        self.assertIn("不构成投资建议", h.to_dict()["disclaimer"])


if __name__ == "__main__":
    unittest.main()

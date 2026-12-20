import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.quant.discipline import DisciplineEngine, RiskProfile


class TestDiscipline(unittest.TestCase):
    def setUp(self):
        self.engine = DisciplineEngine()

    def test_default_profile_conservative(self):
        p = RiskProfile()
        self.assertLessEqual(p.max_position_pct, 25)
        self.assertLessEqual(p.max_total_pct, 80)
        self.assertLessEqual(p.risk_per_trade_pct, 2)

    def test_profile_from_config(self):
        p = RiskProfile.from_config({"max_position_pct": 15, "bad": 999})
        self.assertEqual(p.max_position_pct, 15)
        self.assertFalse(hasattr(p, "bad"))

    def test_block_chase_high(self):
        # 价格接近日内高点 → 追高拦截
        d = self.engine.check_buy("600519.SH", 10.0, 600,
                                  day_high=10.0, day_low=9.5)
        self.assertEqual(d.action, "warn")
        self.assertIn("追高", d.reason)

    def test_block_cooldown(self):
        self.engine.record_sell("600519.SH", 1.0, 600)
        d = self.engine.check_buy("600519.SH", 9.6, 620,
                                  day_high=9.7, day_low=9.5)
        self.assertEqual(d.action, "block")
        self.assertIn("冷静期", d.reason)

    def test_block_consecutive_losses(self):
        for i in range(3):
            self.engine.record_sell(f"code{i}", -1.0, 600 + i)
        d = self.engine.check_buy("NEW", 10.0, 700, day_high=10.5, day_low=9.5)
        self.assertEqual(d.action, "block")
        self.assertIn("连续亏损", d.reason)

    def test_block_daily_limit(self):
        self.engine.new_day("2026-12-20")
        for i in range(3):
            self.engine.record_buy(f"c{i}", 5.0, 600 + i)
        d = self.engine.check_buy("NEW", 10.0, 700, day_high=10.5, day_low=9.5)
        self.assertEqual(d.action, "block")
        self.assertIn("上限", d.reason)

    def test_position_sizing(self):
        d = self.engine.check_buy("600519.SH", 10.0, 600,
                                  day_high=10.5, day_low=9.5)
        self.assertEqual(d.action, "allow")
        self.assertGreater(d.suggested_pct, 0)
        self.assertLessEqual(d.suggested_pct, 20)
        self.assertLess(d.stop_price, 10.0)
        self.assertGreater(d.target_price, 10.0)

    def test_block_total_position(self):
        d = self.engine.check_buy("X", 10.0, 600, 10.5, 9.5, total_pct=75)
        self.assertEqual(d.action, "block")
        self.assertIn("总仓位", d.reason)

    def test_hard_stop_loss(self):
        d = self.engine.check_exit("X", entry=10.0, price=9.4,
                                   peak=10.2, holding_min=30)
        self.assertEqual(d.action, "block")
        self.assertIn("止损", d.reason)

    def test_trailing_stop(self):
        d = self.engine.check_exit("X", entry=10.0, price=10.3,
                                   peak=10.8, holding_min=30)
        self.assertEqual(d.action, "warn")
        self.assertIn("回撤", d.reason)

    def test_take_profit(self):
        d = self.engine.check_exit("X", entry=10.0, price=11.2,
                                   peak=11.2, holding_min=30)
        self.assertEqual(d.action, "allow")
        self.assertIn("止盈", d.reason)

    def test_time_stop(self):
        d = self.engine.check_exit("X", entry=10.0, price=10.05,
                                   peak=10.2, holding_min=300)
        self.assertEqual(d.action, "warn")
        self.assertIn("时间", d.reason)

    def test_status(self):
        self.engine.record_buy("X", 10.0, 600)
        s = self.engine.status()
        self.assertEqual(s["trades_today"], 1)
        self.assertEqual(s["total_pct"], 10.0)


if __name__ == "__main__":
    unittest.main()

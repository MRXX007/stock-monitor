import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import KLinePoint
from app.quant.reduced import (ReducedConfig, ReducedBar, HysteresisGuard,
                               run_reduced, summarize_reduced)


def make_klines(n=300, trend=0.0, seed=17):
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


class TestHysteresisGuard(unittest.TestCase):
    def test_trigger_and_release_separated(self):
        c = ReducedConfig()
        g = HysteresisGuard(c)
        g.evaluate(equity=100, breadth=0.6, vol_pct=0.5, bar_index=0)  # 建立高点
        # 回撤 8% 触发
        state, reason, flat = g.evaluate(equity=92, breadth=0.6, vol_pct=0.5, bar_index=1)
        self.assertEqual(state, "triggered")
        self.assertTrue(flat)
        # 冷静期内即使回撤解除也不立即恢复（cooldown_left 从5递减到1）
        for i in range(2, c.guard_cooldown_bars + 1):
            state, _, flat = g.evaluate(equity=100, breadth=0.6, vol_pct=0.5, bar_index=i)
            self.assertEqual(state, "triggered")
        # 冷静期耗尽后满足解除条件
        state, _, flat = g.evaluate(equity=100, breadth=0.6, vol_pct=0.5,
                                    bar_index=c.guard_cooldown_bars + 2)
        self.assertEqual(state, "normal")
        self.assertFalse(flat)

    def test_no_repeated_trigger_same_line(self):
        c = ReducedConfig()
        g = HysteresisGuard(c)
        g.evaluate(equity=100, breadth=0.6, vol_pct=0.5, bar_index=0)
        g.evaluate(equity=92, breadth=0.6, vol_pct=0.5, bar_index=1)
        count_before = g.trigger_count
        g.evaluate(equity=91, breadth=0.6, vol_pct=0.5, bar_index=2)
        self.assertEqual(g.trigger_count, count_before)  # 冷静期内不重复计数


class TestReducedFramework(unittest.TestCase):
    def test_scenario_switch(self):
        records = run_reduced("TEST", make_klines(300, trend=6.0))
        self.assertGreater(len(records), 100)
        # 非主动场景不得有 actual target 仓位
        non_active = [r for r in records if not r.active]
        self.assertTrue(all(r.raw_target == 0 for r in non_active))
        self.assertTrue(all(r.signal_dir == 0 for r in non_active))

    def test_min_holding_and_hysteresis(self):
        cfg = ReducedConfig(min_holding_bars=5, score_hysteresis=10)
        records = run_reduced("TEST", make_klines(300, trend=8.0), cfg=cfg)
        changes = [i for i, r in enumerate(records)
                   if i > 0 and abs(r.final_pct - records[i-1].final_pct) > 1
                   and records[i].guard_state != "triggered"]  # 风控强制不受持有期约束
        for a, b in zip(changes, changes[1:]):
            self.assertGreaterEqual(b - a, cfg.min_holding_bars - 1)

    def test_turnover_lower_than_baseline(self):
        """减法版换手必须显著低于原框架（结构性验证，非结果美化）。

        成本不在此断言：单次调仓金额更大时，低换手也可能因最低佣金而成本更高，
        这是成本模型的正常行为，需如实报告而非断言。
        """
        from app.quant.attribution import run_attribution, summarize
        kl = make_klines(350, trend=5.0, seed=23)
        base = summarize(run_attribution("BASE", kl))
        red = summarize_reduced(run_reduced("RED", kl))
        self.assertLess(red["total_turnover"], base["total_turnover"])

    def test_summary_fields(self):
        records = run_reduced("TEST", make_klines(300, trend=5.0))
        s = summarize_reduced(records)
        for key in ("bars", "total_trades", "total_turnover", "total_cost",
                    "cost_pct_of_capital", "win_rate", "profit_factor",
                    "guard_force_flat", "guard_avoided", "guard_killed",
                    "by_scenario"):
            self.assertIn(key, s)
        self.assertIn("uptrend", s["by_scenario"])

    def test_short_data(self):
        self.assertEqual(run_reduced("T", make_klines(50)), [])


if __name__ == "__main__":
    unittest.main()


class TestGuardIsolation(unittest.TestCase):
    def test_per_stock_isolation(self):
        from app.quant.reduced import GuardFactory
        cfg = ReducedConfig()
        factory = GuardFactory(cfg)
        g_a = factory.for_stock("600519.SH")
        g_b = factory.for_stock("000858.SZ")
        self.assertIsNot(g_a, g_b)
        # A 股触发熔断
        g_a.evaluate(100, 0.6, 0.5, 0)
        g_a.evaluate(90, 0.6, 0.5, 1)
        self.assertEqual(g_a.state, "triggered")
        self.assertEqual(g_a.trigger_count, 1)
        # B 股必须完全不受影响
        self.assertEqual(g_b.state, "normal")
        self.assertEqual(g_b.trigger_count, 0)
        self.assertEqual(g_b.peak, 0.0)

    def test_factory_reuses_same_instance(self):
        from app.quant.reduced import GuardFactory
        factory = GuardFactory(ReducedConfig())
        g1 = factory.for_stock("X")
        g2 = factory.for_stock("X")
        self.assertIs(g1, g2)  # 同一股票复用同一状态
        self.assertEqual(len(factory.snapshot()), 1)

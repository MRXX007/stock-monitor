import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import KLinePoint
from app.quant.factors import FactorCalculator, FactorScore, zscore, percentile_score
from app.quant.risk_guard import GuardConfig, GuardDecision, RiskGuard
from app.quant.scoring import DynamicScorer, band_for, detect_scenario


def make_klines(n=200, trend=0.0, seed=3):
    import math, random
    rnd = random.Random(seed)
    out = []
    price = 10.0
    for i in range(n):
        price *= (1 + trend / 100.0 / 250.0 + 0.01 * math.sin(i / 9) + rnd.uniform(-0.008, 0.008))
        out.append(KLinePoint(
            date=f"2025-{1+i//30:02d}-{1+i%30:02d}", open=price, close=price,
            high=price * 1.01, low=price * 0.99, volume=1e6 + rnd.uniform(-2e5, 2e5),
        ))
    return out


class TestFactors(unittest.TestCase):
    def test_zscore_and_percentile(self):
        # 样本标准差约 1.58，15 相对均值 12 的 z 约 1.897
        self.assertAlmostEqual(zscore(15, [10, 11, 12, 13, 14]), 1.897, places=2)
        self.assertEqual(zscore(12, [12, 12, 12]), 0.0)
        self.assertGreater(percentile_score(20, list(range(10))), 0)

    def test_four_categories(self):
        kl = make_klines(200)
        fc = FactorCalculator(window=20)
        scores = fc.compute(kl, index=150)
        self.assertEqual(set(scores.keys()), {"trend", "flow", "value", "sentiment"})
        self.assertTrue(scores["flow"]["volume_proxy"].degraded)  # 无资金流时降级
        self.assertTrue(all(-3 <= fs.z <= 3 for cat in scores.values() for fs in cat.values()))

    def test_with_money_flow(self):
        kl = make_klines(200)
        flow = [float((-1) ** i * 1e7) for i in range(200)]
        scores = FactorCalculator().compute(kl, money_flow=flow, index=150)
        self.assertIn("big_order", scores["flow"])
        self.assertFalse(scores["flow"]["big_order"].degraded)


class TestScoring(unittest.TestCase):
    def test_scenario_detection(self):
        up = [10 * (1 + 0.01 * i) for i in range(100)]
        down = [10 * (1 - 0.01 * i) for i in range(100)]
        flat = [10 + 0.01 * (i % 5) for i in range(100)]
        self.assertEqual(detect_scenario(up), "uptrend")
        self.assertEqual(detect_scenario(down), "downtrend")
        self.assertEqual(detect_scenario(flat), "range")

    def test_bands(self):
        self.assertEqual(band_for(-90)[0], "空仓")
        self.assertEqual(band_for(0)[0], "标配")
        self.assertEqual(band_for(80)[0], "满仓")

    def test_scenario_specific_weights(self):
        """上升趋势只用趋势/资金因子，下降趋势只用情绪/估值因子。"""
        scorer = DynamicScorer()
        fs = {
            "trend": {"momentum": FactorScore(z=2.0, raw=0.1)},
            "flow": {"big_order": FactorScore(z=1.0, raw=1e7)},
            "value": {"price_percentile": FactorScore(z=-2.0, raw=0.3)},
            "sentiment": {"volatility": FactorScore(z=1.5, raw=0.2)},
        }
        up = scorer.score(fs, "uptrend")
        down = scorer.score(fs, "downtrend")
        self.assertIn("trend.momentum", up.contributions)
        self.assertNotIn("value.price_percentile", up.contributions)
        self.assertIn("value.price_percentile", down.contributions)
        self.assertNotIn("trend.momentum", down.contributions)
        self.assertTrue(up.band in ("标配", "重仓", "满仓"))
        self.assertIn("综合得分", up.explanation)


class TestRiskGuard(unittest.TestCase):
    def test_breadth_force_flat(self):
        g = RiskGuard()
        d = g.evaluate(breadth=0.2, breadth_history=[0.8, 0.7, 0.6, 0.5, 0.4],
                       vol_percentile=0.5, equity=100, bar_index=10)
        self.assertEqual(d.action, "force_flat")
        self.assertEqual(d.target_pct_cap, 0.0)

    def test_breadth_drop(self):
        g = RiskGuard()
        d = g.evaluate(breadth=0.45, breadth_history=[0.8, 0.75, 0.7, 0.65, 0.6],
                       vol_percentile=0.5, equity=100, bar_index=10)
        self.assertEqual(d.action, "force_flat")

    def test_volatility_reduce(self):
        g = RiskGuard()
        d = g.evaluate(breadth=0.6, breadth_history=[0.6] * 10,
                       vol_percentile=0.95, equity=100, bar_index=10)
        self.assertEqual(d.action, "reduce")
        self.assertLessEqual(d.target_pct_cap, 10.0)

    def test_drawdown_circuit_breaker(self):
        g = RiskGuard()
        g.evaluate(breadth=0.6, breadth_history=[0.6] * 10,
                   vol_percentile=0.5, equity=100, bar_index=1)
        d = g.evaluate(breadth=0.6, breadth_history=[0.6] * 10,
                       vol_percentile=0.5, equity=90, bar_index=2)  # -10%
        self.assertEqual(d.action, "force_flat")

    def test_guard_overrides_score(self):
        g = RiskGuard()
        d = g.evaluate(breadth=0.15, breadth_history=[0.5] * 10,
                       vol_percentile=0.5, equity=100, bar_index=1)
        # 打分给 80% 满仓，风控必须压到 0
        self.assertEqual(g.apply(80.0, d), 0.0)

    def test_normal_allows(self):
        g = RiskGuard()
        d = g.evaluate(breadth=0.6, breadth_history=[0.6] * 10,
                       vol_percentile=0.4, equity=100, bar_index=1)
        self.assertEqual(d.action, "allow")
        self.assertEqual(g.apply(50.0, d), 50.0)


if __name__ == "__main__":
    unittest.main()

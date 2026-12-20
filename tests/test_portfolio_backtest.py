import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import KLinePoint
from app.quant.portfolio_backtest import BacktestConfig, CostModel, run_backtest


def make_klines(n=400, trend=0.0, seed=5):
    import math, random
    rnd = random.Random(seed)
    out = []
    price = 10.0
    for i in range(n):
        price *= (1 + trend / 100.0 / 250.0 + 0.012 * math.sin(i / 11) + rnd.uniform(-0.01, 0.01))
        out.append(KLinePoint(
            date=f"2025-{1+i//30:02d}-{1+i%30:02d}", open=price, close=price,
            high=price * (1 + abs(rnd.uniform(0, 0.01))),
            low=price * (1 - abs(rnd.uniform(0, 0.01))),
            volume=1e6 + rnd.uniform(-2e5, 2e5),
        ))
    return out


class TestCostModel(unittest.TestCase):
    def test_cost(self):
        c = CostModel()
        self.assertEqual(c.cost(0, 100000), 0.0)
        cost = c.cost(10, 100000)  # 1万成交额
        self.assertGreater(cost, 0)
        # 佣金 2.5 元低于最低 5 元，故取 5 + 滑点 5 = 10
        self.assertAlmostEqual(cost, 5 + 10000 * 0.0005, places=2)

    def test_min_fee(self):
        c = CostModel(min_fee=5)
        self.assertEqual(c.cost(0.1, 100000), 5 + 100 * 0.0005)


class TestPortfolioBacktest(unittest.TestCase):
    def test_short_data(self):
        r = run_backtest(make_klines(50))
        self.assertIn("样本不足", "".join(r.notes))
        self.assertEqual(r.bars, 50)

    def test_full_report(self):
        r = run_backtest(make_klines(400, trend=8.0))
        d = r.to_dict()
        for key in ("annual_return", "sharpe", "calmar", "max_drawdown",
                    "turnover", "total_cost", "final_equity", "by_scenario"):
            self.assertIn(key, d)
        self.assertGreater(r.total_cost, 0)  # 成本必须计入
        self.assertLessEqual(r.max_drawdown, 0)
        self.assertGreaterEqual(r.max_drawdown, -1.0)  # 回撤为小数，下限 -100%
        self.assertIn("uptrend", r.by_scenario)

    def test_cost_reduces_equity(self):
        kl = make_klines(400, trend=8.0)
        cfg_free = BacktestConfig(cost=CostModel(commission=0, slippage=0, min_fee=0))
        cfg_cost = BacktestConfig(cost=CostModel(commission=0.01, slippage=0.01, min_fee=0))
        free = run_backtest(kl, cfg_free)
        cost = run_backtest(kl, cfg_cost)
        self.assertGreater(free.final_equity, cost.final_equity)


if __name__ == "__main__":
    unittest.main()

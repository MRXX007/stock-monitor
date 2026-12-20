import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import KLinePoint, MinutePoint
from app.quant.backtest import backtest_klines, klines_to_points
from app.quant.diagnose import diagnose, score_series
from app.quant.signals import QuantParams


def make_klines(n=400, trend=0.0, seed=1):
    import math
    import random
    rnd = random.Random(seed)
    out = []
    price = 10.0
    for i in range(n):
        ret = trend / 100.0 / 250.0 + 0.015 * math.sin(i / 7.0) + rnd.uniform(-0.01, 0.01)
        price *= (1 + ret)
        high = price * (1 + abs(rnd.uniform(0, 0.008)))
        low = price * (1 - abs(rnd.uniform(0, 0.008)))
        out.append(KLinePoint(
            date=f"2025-{1 + i // 30:02d}-{1 + i % 30:02d}",
            open=price, close=price, high=high, low=low,
            volume=1000000.0 + rnd.uniform(-200000, 200000),
        ))
    return out


class TestDiagnose(unittest.TestCase):
    def test_score_series_shape(self):
        pts = klines_to_points(make_klines(300))
        series = score_series(pts, QuantParams(), horizon=5)
        self.assertGreater(len(series), 100)
        self.assertTrue(all(s.score >= 0 for s in series))
        self.assertTrue(all(s.kind in ("buy", "sell") for s in series))

    def test_diagnose_random_data(self):
        """随机数据上 IC 应接近 0，不应出现强预测力误判。"""
        r = diagnose(klines_to_points(make_klines(300, seed=9)), horizon=5)
        self.assertIn("ic", r)
        self.assertLess(abs(r["ic"]), 0.35)  # 随机数据不应给出强 IC
        self.assertIn("note", r)

    def test_diagnose_insufficient(self):
        pts = klines_to_points(make_klines(30))
        r = diagnose(pts, horizon=5)
        self.assertEqual(r["samples"], 0)
        self.assertIn("note", r)

    def test_backtest_trade_accounting(self):
        kl = make_klines(300, trend=12.0)
        r = backtest_klines("TEST", kl, holding=5,
                            params=QuantParams(buy_threshold=45, sell_threshold=45,
                                               min_gap_minutes=3, confirm_bars=1))
        self.assertEqual(r.bars, 300)
        self.assertGreaterEqual(r.trades, 0)
        self.assertIn("expectancy", r.to_dict())
        self.assertGreater(r.benchmark_return, 0)


if __name__ == "__main__":
    unittest.main()

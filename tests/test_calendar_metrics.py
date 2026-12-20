import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.trading_calendar import (add_session_minutes, is_trading_day,
                                       parse_holidays, session_minutes_between,
                                       session_slice)
from app.quant.calibration import Calibration, fit_platt
from app.quant.metrics import (information_ratio, quantile_returns, rank_ic,
                               spearman, validation_improves, walk_forward_split)


class TestTradingCalendar(unittest.TestCase):
    def test_lunch_break_not_counted(self):
        a = datetime(2026, 12, 18, 11, 20).timestamp()
        b = datetime(2026, 12, 18, 13, 10).timestamp()
        self.assertAlmostEqual(session_minutes_between(a, b), 20.0, places=5)

    def test_lunch_only_zero(self):
        a = datetime(2026, 12, 18, 11, 30).timestamp()
        b = datetime(2026, 12, 18, 13, 0).timestamp()
        self.assertEqual(session_minutes_between(a, b), 0.0)

    def test_weekend_skipped(self):
        a = datetime(2026, 12, 19, 10, 0).timestamp()  # 周六
        b = datetime(2026, 12, 19, 11, 0).timestamp()
        self.assertEqual(session_minutes_between(a, b), 0.0)

    def test_holiday_config_respected(self):
        hol = parse_holidays(["2026-12-18", "bad-date"])
        a = datetime(2026, 12, 18, 10, 0).timestamp()
        b = datetime(2026, 12, 18, 11, 0).timestamp()
        self.assertEqual(session_minutes_between(a, b, hol), 0.0)
        self.assertFalse(is_trading_day(datetime(2026, 12, 18).date(), hol))

    def test_cross_day_add(self):
        fri = datetime(2026, 12, 18, 14, 50)
        nxt = add_session_minutes(fri, 20)
        self.assertEqual(nxt.date(), datetime(2026, 12, 21).date())
        self.assertEqual(nxt.hour, 9)
        # 周五 14:50→15:00 用掉 10 分钟，余下 10 分钟从周一 09:30 起算 → 09:40
        self.assertEqual(nxt.minute, 40)

    def test_session_slice(self):
        times = ["09:30", "09:31", "10:00", "11:30", "13:00", "14:55"]
        lo, hi = session_slice(times, "10:00", "13:00")
        self.assertEqual([times[i] for i in range(lo, hi)], ["10:00", "11:30", "13:00"])


class TestMetrics(unittest.TestCase):
    def test_spearman_perfect(self):
        self.assertAlmostEqual(spearman([1, 2, 3, 4], [10, 20, 30, 40]), 1.0, places=6)
        self.assertAlmostEqual(spearman([1, 2, 3, 4], [40, 30, 20, 10]), -1.0, places=6)

    def test_constant_returns_zero(self):
        self.assertEqual(spearman([1, 1, 1, 1], [1, 2, 3, 4]), 0.0)
        self.assertEqual(rank_ic([(1, 2), (2, 3)]), 0.0)

    def test_rank_ic_ties(self):
        # 并列秩会轻微降低相关系数，这是 Spearman 的正确行为
        self.assertAlmostEqual(rank_ic([(1, 5), (2, 6), (2, 7), (3, 8)]), 0.9487, places=3)

    def test_ir(self):
        # 0.1/0.2/0.3 的均值 0.2、样本标准差 0.1 → IR = 2
        self.assertAlmostEqual(information_ratio([("a", 0.1), ("b", 0.2), ("c", 0.3)]),
                               2.0, places=6)
        self.assertEqual(information_ratio([("a", 0.1)]), 0.0)

    def test_quantile_monotonic(self):
        class R:
            def __init__(self, s, r):
                self.score, self.status, self.excess_pct, self.outcome_pct = s, "win" if r > 0 else "loss", r, r
                self.time = "2026-12-19 10:00:00"
        rows = [R(30 + i, -2 + i * 0.12) for i in range(24)]
        res = quantile_returns(rows)
        self.assertTrue(res["monotonic"])
        self.assertGreater(res["spread"], 0)

    def test_walk_forward(self):
        class R:
            def __init__(self, t, r):
                self.time = t
                self.status = "win" if r > 0 else "loss"
                self.excess_pct = self.outcome_pct = r
        rows = [R(f"2026-12-{19 + i:02d} 10:00:00", 1.0 if i % 2 else -1.0) for i in range(10)]
        train, valid = walk_forward_split(rows, 0.7)
        self.assertEqual(len(train), 7)
        self.assertEqual(len(valid), 3)
        self.assertFalse(validation_improves(train, valid))


class TestCalibration(unittest.TestCase):
    def test_cold_start_conservative(self):
        c = Calibration()
        self.assertFalse(c.fitted)
        self.assertLessEqual(c.probability(95), 0.70)
        self.assertLess(c.probability(40), c.probability(90))

    def test_platt_monotonic(self):
        pairs = [(s, 1 if s >= 60 else 0) for s in range(20, 100)]
        c = fit_platt(pairs)
        self.assertTrue(c.fitted)
        self.assertLess(c.probability(30), c.probability(85))

    def test_small_sample_not_fitted(self):
        c = fit_platt([(50, 1), (60, 0), (70, 1)])
        self.assertFalse(c.fitted)


if __name__ == "__main__":
    unittest.main()

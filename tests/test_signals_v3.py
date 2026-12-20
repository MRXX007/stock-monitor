import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.quant.signals import (FACTOR_FAMILIES, FACTOR_FAMILY, FACTOR_LABELS,
                               QuantParams, Vote, _aggregate, clean_weights,
                               detect_signals)


def make_points(n=180, trend=0.0, seed=7, reverse=False):
    rnd = random.Random(seed)
    pts = []
    price = 10.0
    for i in range(n):
        k = n - 1 - i if reverse else i
        price *= (1.0 + trend / 100.0 / 60.0
                  + 0.0012 * math.sin(k / 6.0)
                  + rnd.uniform(-0.0006, 0.0006))
        avg = price * (1.0 + 0.0006 * math.sin(k / 11.0))
        hh = 9 + (i // 60)
        mm = i % 60
        pts.append(MinutePoint(time=f"{hh:02d}:{mm:02d}",
                               price=round(price, 3), avg=round(avg, 3),
                               volume=1000.0 + 300.0 * math.sin(i / 8.0)))
    return pts


class TestSignalsV3(unittest.TestCase):
    def test_factor_partition_complete(self):
        keys = set(FACTOR_LABELS)
        assigned = [k for keys_in_fam in FACTOR_FAMILIES.values() for k in keys_in_fam]
        self.assertEqual(set(assigned), keys)
        self.assertEqual(len(assigned), len(set(assigned)))
        for fam, members in FACTOR_FAMILIES.items():
            self.assertGreaterEqual(len(members), 2, fam)

    def test_clean_weights_compat(self):
        w = clean_weights({"dev": 99.0, "unknown": 5.0})
        self.assertLessEqual(w["dev"], 2.0)
        self.assertIn("trend", w)
        self.assertNotIn("unknown", w)

    def test_short_series_returns_empty(self):
        self.assertEqual(detect_signals([]), [])
        self.assertEqual(detect_signals(make_points(20)), [])

    def test_family_dedup(self):
        votes = [
            Vote("dev", "低于均价", 0.7),
            Vote("breakout", "突破均价", 0.9, True),
            Vote("trend", "上升趋势", 0.8, True),
        ]
        p = QuantParams()
        score, best, contribs = _aggregate(votes, "buy", p, "up", "mid")
        self.assertIn("location", best)
        self.assertEqual(best["location"].key, "breakout")
        self.assertNotIn("dev", contribs)
        self.assertIn("trend", contribs)
        self.assertLessEqual(score, 100.0)

    def test_two_families_about_half_scale(self):
        votes = [Vote("dev", "低于均价", 0.7), Vote("trend", "上升趋势", 0.8, True)]
        p = QuantParams()
        score, _, _ = _aggregate(votes, "buy", p, "up", "mid")
        self.assertGreater(score, 35.0)
        self.assertLess(score, 60.0)

    def test_market_bias_reduces_buy_score(self):
        votes = [Vote("dev", "低于均价", 0.8), Vote("trend", "上升趋势", 0.8, True)]
        strong = QuantParams(market_bias=1.0)
        weak = QuantParams(market_bias=0.6)
        a, _, _ = _aggregate(votes, "buy", strong, "up", "mid")
        b, _, _ = _aggregate(votes, "buy", weak, "up", "mid")
        self.assertAlmostEqual(b, a * 0.6, places=2)
        # 卖出不折减
        sv = [Vote("dev", "高于均价", 0.8)]
        sa, _, _ = _aggregate(sv, "sell", strong, "down", "mid")
        sb, _, _ = _aggregate(sv, "sell", weak, "down", "mid")
        self.assertAlmostEqual(sa, sb, places=2)

    def test_signal_has_explanation_fields(self):
        # 测试样本只有 2 个因子族共振，故临时下调阈值以覆盖解释字段；
        # 默认阈值 50 对应约 3 个独立族，生产行为保持严格。
        params = QuantParams(buy_threshold=35, sell_threshold=35, min_gap_minutes=2)
        sigs = detect_signals(make_points(200, trend=0.8, seed=11), params)
        self.assertTrue(sigs, "构造样本应至少产生一条信号")
        for s in sigs:
            self.assertTrue(s.families)
            self.assertEqual(len(s.families), len(set(s.families)))
            self.assertLessEqual(s.confidence, 0.95)
            self.assertLessEqual(s.confidence, 0.70)  # 未校准冷启动保守先验
            self.assertIn("reasons", s.explain)
            self.assertIn("counter", s.explain)
            self.assertIn("risk", s.explain)
            self.assertIn("condition", s.explain)
            self.assertIn("主因", s.reason)
            if s.kind == "buy":
                self.assertGreater(s.target_price, s.price)
            else:
                self.assertLess(s.target_price, s.price)

    def test_ema_smoothing_changes_signals(self):
        pts = make_points(200, trend=0.5, seed=3)
        base = {"buy_threshold": 35, "sell_threshold": 35, "min_gap_minutes": 2}
        raw = detect_signals(pts, QuantParams(score_ema_alpha=1.0, **base))
        smooth = detect_signals(pts, QuantParams(score_ema_alpha=0.2, **base))
        self.assertNotEqual(
            [(s.time, s.kind) for s in raw], [(s.time, s.kind) for s in smooth]
        )

    def test_bad_data_no_exception(self):
        pts = [MinutePoint("09:30", 0.0, 0.0, 0.0)] * 5
        self.assertEqual(detect_signals(pts), [])
        bad = [MinutePoint("09:30", float("nan"), 0.0, 0.0)] * 90
        self.assertEqual(detect_signals(bad), [])


if __name__ == "__main__":
    unittest.main()

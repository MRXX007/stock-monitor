import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.quant.leading import (detect_leading, extract_features, _series,
                               build_training_samples, train_leading_model)
from app.quant.online_model import OnlineLogistic, auc, walk_forward


def make_top_pattern(n=140, peak=80):
    pts = []
    price = 10.0
    for i in range(n):
        if i < 60:
            price *= 1.0008
        elif i < peak:
            price *= 1 + 0.0018 - 0.00006 * (i - 60)
        else:
            price *= 0.9988
        distrib = 60 <= i < peak
        hh, mm = 9 + (i // 60), i % 60
        pts.append(MinutePoint(
            time=f"{hh:02d}:{mm:02d}", price=round(price, 4),
            avg=round(price * (1 - 0.0007), 4), volume=2600 if distrib else 1000,
            open=round(price * (1 - 0.0002), 4),
            high=round(price * (1 + (0.003 if distrib else 0.0004)), 4),
            low=round(price * (1 - 0.0004), 4),
        ))
    return pts, peak


def no_ohlc_points(n=80):
    return [MinutePoint(f"{9 + i // 60:02d}:{i % 60:02d}", 10.0 + i * 0.001,
                        10.0 + i * 0.0009, 1000.0) for i in range(n)]


class TestLeadingSignals(unittest.TestCase):
    def test_lead_time_before_peak(self):
        pts, peak = make_top_pattern()
        sigs = detect_leading(pts, "TEST")
        ups = [s for s in sigs if s.direction == "up_risk"]
        self.assertTrue(ups, "派发形态应产生顶部风险预警")
        peak_time = pts[peak].time
        earliest = min(s.time for s in ups)
        self.assertLess(earliest, peak_time, "预警必须早于价格峰值")
        self.assertGreaterEqual(peak - pts.index(next(p for p in pts if p.time == earliest)), 10)

    def test_no_after_the_fact_alert(self):
        pts, peak = make_top_pattern()
        peak_time = pts[peak].time
        cropped = pts[:peak + 8]  # 价格已经从峰值回落
        sigs = [s for s in detect_leading(cropped, "TEST") if s.direction == "up_risk"]
        # 峰值之前的早期预警应保留；峰值之后不得再新增顶部风险信号
        self.assertTrue(any(s.time < peak_time for s in sigs))
        self.assertEqual([s.time for s in sigs if s.time >= peak_time], [],
                         "价格已跌下来后不应再补报顶部风险")

    def test_no_future_leak_in_features(self):
        pts, _ = make_top_pattern()
        i = 70
        full = extract_features(pts, i)
        truncated = extract_features(pts[:i + 1], i)
        self.assertEqual(full, truncated)

    def test_no_ohlc_degrades_neutral(self):
        pts = no_ohlc_points()
        f = extract_features(pts, 30)
        self.assertEqual(f["bar_pos"], 0.5)
        self.assertEqual(f["upper_wick"], 0.0)

    def test_feature_names_complete(self):
        pts, _ = make_top_pattern()
        f = extract_features(pts, 50)
        self.assertIn("accel", f)
        self.assertIn("vol_price_div", f)
        self.assertIn("flow", f)


class TestModelGuard(unittest.TestCase):
    def test_auc(self):
        self.assertEqual(auc([0, 1], [0.1, 0.9]), 1.0)
        self.assertEqual(auc([0, 1], [0.9, 0.1]), 0.0)

    def test_invalid_model_disabled(self):
        # 构造标签与特征几乎无关的数据，验证样本外 AUC 不会通过守卫
        pts = no_ohlc_points(120)
        samples = build_training_samples([pts], direction="up_risk")
        if len(samples) < 60:
            self.skipTest("样本不足")
        res = train_leading_model([pts], direction="up_risk")
        if res.get("valid_auc", 0.5) < 0.52:
            self.assertFalse(res["fitted"])
            self.assertFalse(res["model"].fitted)
            self.assertIn("禁用", res["note"])

    def test_walk_forward_no_future_training(self):
        samples = [([float(i), float(i % 3)], i % 2) for i in range(120)]
        res = walk_forward(samples, 0.7)
        self.assertEqual(res["train_size"], 84)
        self.assertEqual(res["valid_size"], 36)
        self.assertIn("valid_auc", res)

    def test_model_persistence(self):
        m = OnlineLogistic()
        samples = [([float(i % 7), float(i % 3)], i % 2) for i in range(120)]
        self.assertTrue(m.fit(samples))
        restored = OnlineLogistic.from_dict(m.to_dict())
        self.assertAlmostEqual(restored.predict([2.0, 1.0]), m.predict([2.0, 1.0]), places=6)


if __name__ == "__main__":
    unittest.main()

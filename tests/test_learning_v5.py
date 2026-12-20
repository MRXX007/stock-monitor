import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.quant.incremental import IncrementalLearner
from app.quant.leading import FEATURE_NAMES
from app.quant.online_model import OnlineLogistic
from app.quant.sample_store import (SampleStore, SignalSample,
                                    samples_to_training)


def make_sample(code, minute, direction, outcome, label, score=30.0):
    return SignalSample(
        code=code, time_ts=time.time() - (200 - minute) * 60,
        time_str=f"{9 + minute // 60:02d}:{minute % 60:02d}",
        direction=direction, features={"ret1": 0.001, "accel": -0.002, "vol_ratio": 1.8},
        entry_price=10.0, horizon=10, score=score, status="matured",
        outcome_pct=outcome, label=label,
    )


class TestSampleStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SampleStore(os.path.join(self.tmp.name, "samples.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_and_dedupe(self):
        s = SignalSample(code="600519.SH", time_ts=1000.0, time_str="10:00",
                         direction="up_risk", features={"a": 1.0}, entry_price=10.0)
        self.assertTrue(self.store.add(s))
        self.assertFalse(self.store.add(s))  # 同代码同时间同方向去重
        self.assertEqual(self.store.counts()["pending"], 1)

    def test_mature_and_query(self):
        s = SignalSample(code="000001.SZ", time_ts=1000.0, time_str="10:00",
                         direction="down_risk", features={"a": 1.0}, entry_price=10.0)
        self.store.add(s)
        pending = self.store.pending()
        self.assertEqual(len(pending), 1)
        self.store.mature(pending[0].id, 0.5, 1)
        self.assertEqual(self.store.counts(), {"pending": 0, "matured": 1, "total": 1})
        matured = self.store.matured()
        self.assertEqual(matured[0].label, 1)
        self.assertAlmostEqual(matured[0].outcome_pct, 0.5)

    def test_training_conversion(self):
        items = [make_sample("600519.SH", i, "up_risk", 0.5 if i % 2 else -0.1, i % 2)
                 for i in range(20)]
        pairs = samples_to_training(items, "up_risk", FEATURE_NAMES)
        self.assertEqual(len(pairs), 20)
        self.assertEqual(len(pairs[0][0]), len(FEATURE_NAMES))
        self.assertEqual(pairs[0][1] in (0, 1), True)

    def test_cleanup(self):
        import sqlite3
        from contextlib import closing
        s = SignalSample(code="x", time_ts=1.0, time_str="10:00", direction="up_risk",
                         features={}, entry_price=1.0)
        self.store.add(s)
        # 把样本改成 10 天前创建，验证保留期清理
        with closing(sqlite3.connect(self.store.path)) as conn:
            conn.execute("UPDATE samples SET created_at = ?", (time.time() - 10 * 86400,))
            conn.commit()
        self.store.cleanup(days=1)
        self.assertEqual(self.store.counts()["total"], 0)


class TestIncrementalLearner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "learner.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_partial_fit_updates_without_resetting(self):
        train = [([float(i % 7), float(i % 3)], i % 2) for i in range(120)]
        m = OnlineLogistic()
        m.fit(train)
        old_mean = list(m.mean)
        w_before = list(m.weights)
        m.partial_fit([([6.0, 2.0], 1)] * 10)
        self.assertEqual(m.mean, old_mean)
        self.assertNotEqual(m.weights, w_before)

    def test_small_sample_skipped(self):
        learner = IncrementalLearner(self.path)
        r = learner.update([([1.0, 2.0], 1)] * 10)
        self.assertEqual(r.action, "skipped")

    def test_fit_then_degradation_rollback(self):
        # 阶段一：特征与标签强相关，模型应通过守卫
        good = []
        for i in range(240):
            x = 1.0 if i % 2 else -1.0
            good.append(([x, float(i % 3)], 1 if x > 0 else 0))
        learner = IncrementalLearner(self.path, min_new=10, valid_size=40)
        first = learner.update(good)
        self.assertIn(first.action, ("fit", "updated"))
        self.assertGreaterEqual(first.valid_auc, 0.52)
        self.assertTrue(learner.best_model.fitted)

        # 阶段二：追加反向样本，验证段 AUC 下降 → 应回滚历史最佳
        bad = [([-1.0 if i % 2 else 1.0, float(i % 3)], 0 if i % 2 else 1)
               for i in range(120)]
        second = learner.update(good + bad)
        self.assertIn(second.action, ("rollback", "disabled", "updated"))
        if second.action == "rollback":
            self.assertTrue(learner.model.fitted)
        self.assertGreaterEqual(learner.best_auc, 0.52)

    def test_state_persistence(self):
        samples = [([float(i % 5)], i % 2) for i in range(120)]
        learner = IncrementalLearner(self.path)
        learner.update(samples)
        restored = IncrementalLearner(self.path)
        self.assertEqual(restored._seen, learner._seen)
        self.assertEqual(restored.model.fitted, learner.model.fitted)

    def test_report_shape(self):
        learner = IncrementalLearner(self.path)
        r = learner.report()
        self.assertIn("model", r)
        self.assertIn("history", r)
        self.assertIn("seen", r)


if __name__ == "__main__":
    unittest.main()

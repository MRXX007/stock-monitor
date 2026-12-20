import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import Config
from app.core.strategy_profile import load_profile, quant_with_profile
from app.quant.feedback import (DecisionRecord, FeedbackStore, auto_optimize,
                                evaluate_record, fmt_time)


def make_rec(kind="buy", price=10.0, ts=None, horizon=30):
    ts = ts or datetime(2026, 12, 18, 10, 0).timestamp()
    target = price * (1.008 if kind == "buy" else 0.992)
    stop = price * (0.994 if kind == "buy" else 1.006)
    return DecisionRecord(
        id="t1", code="000001.SZ", name="测试", kind=kind, time=fmt_time(ts),
        created_ts=ts, price=price, score=60, reason="", factors=["volume", "trend"],
        params={"take_profit_pct": 0.8, "stop_loss_pct": 0.6,
                "target_price": round(target, 4), "stop_price": round(stop, 4)},
        status="open", deadline_ts=ts + horizon * 60, horizon_sessions=horizon,
        benchmark_code="sh.000300", benchmark_price=100.0,
    )


def make_records(n=40):
    base = datetime(2026, 12, 18, 9, 30)
    out = []
    for i in range(n):
        ts = (base + timedelta(minutes=i * 5)).timestamp()
        # 分数随时间单调上升，使验证窗（时间靠后的 30%）收益为正，模拟策略真实改善
        score = 40 + int(i * 29 / max(1, n - 1))
        ret = round(-2.0 + (score - 40) * 0.15, 3)
        r = make_rec(ts=ts)
        r.id = f"r{i}"
        r.score = score
        r.status = "win" if ret > 0 else "loss"
        r.outcome_pct = ret
        r.excess_pct = ret
        r.outcome_time = fmt_time(ts + 600)
        out.append(r)
    return out


class TestEvaluationV3(unittest.TestCase):
    def test_path_take_profit_without_price_move(self):
        rec = make_rec()
        now = rec.created_ts + 60
        ok = evaluate_record(rec, 10.0, now, {}, path_high=10.10, path_low=9.99,
                             benchmark_pct=0.0)
        self.assertTrue(ok)
        self.assertEqual(rec.status, "win")
        self.assertEqual(rec.path_quality, "intraday")

    def test_path_stop_loss(self):
        rec = make_rec()
        now = rec.created_ts + 60
        ok = evaluate_record(rec, 10.0, now, {}, path_high=10.01, path_low=9.90,
                             benchmark_pct=0.0)
        self.assertTrue(ok)
        self.assertEqual(rec.status, "loss")

    def test_both_hit_conservative(self):
        rec = make_rec()
        ok = evaluate_record(rec, 10.0, rec.created_ts + 60, {},
                             path_high=10.10, path_low=9.90, benchmark_pct=0.0)
        self.assertTrue(ok)
        self.assertEqual(rec.status, "loss")

    def test_relative_return_changes_verdict(self):
        rec = make_rec()
        # 买入 +0.2%，但基准 +0.3% → 超额 -0.1%，到期应判失败
        now = rec.created_ts + 40 * 60
        ok = evaluate_record(rec, 10.02, now, {}, benchmark_pct=0.3)
        self.assertTrue(ok)
        self.assertEqual(rec.status, "loss")
        self.assertAlmostEqual(rec.excess_pct, -0.1, places=2)

    def test_lunch_break_not_expire(self):
        created = datetime(2026, 12, 18, 11, 25).timestamp()
        rec = make_rec(ts=created, horizon=30)
        now = datetime(2026, 12, 18, 13, 5).timestamp()  # 挂钟 100 分钟，交易分钟仅 10
        ok = evaluate_record(rec, 10.0, now, {}, benchmark_pct=0.0)
        self.assertFalse(ok)
        self.assertEqual(rec.status, "open")

    def test_snapshot_fallback_compat(self):
        rec = make_rec()
        ok = evaluate_record(rec, 10.10, rec.created_ts + 60, {}, benchmark_pct=0.0)
        self.assertTrue(ok)
        self.assertEqual(rec.status, "win")
        self.assertEqual(rec.path_quality, "snapshot")


class TestFeedbackStoreCompat(unittest.TestCase):
    def test_legacy_json_loads_with_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "feedback.json")
            legacy = {"records": [{
                "id": "old", "code": "600519.SH", "name": "旧记录", "kind": "buy",
                "time": "2025-01-01 10:00:00", "created_ts": 1735689600,
                "price": 100.0, "score": 55.0, "reason": "旧算法", "status": "win",
                "outcome_pct": 1.2, "params": {},
            }], "optimizations": [], "suppressed": 0}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(legacy, f)
            store = FeedbackStore(path)
            self.assertEqual(len(store.records), 1)
            r = store.records[0]
            self.assertEqual(r.horizon_sessions, 30)
            self.assertEqual(r.path_quality, "snapshot")
            self.assertEqual(r.excess_pct, 0.0)


class TestOptimizerGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_path = os.path.join(self.tmp.name, "config.json")
        self.profile_path = os.path.join(self.tmp.name, "strategy_profile.json")
        self.cfg = Config(self.cfg_path)

    def tearDown(self):
        self.tmp.cleanup()

    def _store(self, records):
        store = FeedbackStore(os.path.join(self.tmp.name, "feedback.json"))
        store.records = list(records)
        return store

    def test_small_sample_blocked(self):
        store = self._store(make_records(10))
        with patch("app.core.strategy_profile.profile_path", return_value=self.profile_path):
            self.assertIsNone(auto_optimize(self.cfg, store))

    def test_candidate_shadow_and_config_untouched(self):
        records = make_records(40)
        store = self._store(records)
        old_weights = dict(self.cfg.data["quant"]["weights"])
        with patch("app.core.strategy_profile.profile_path", return_value=self.profile_path):
            opt = auto_optimize(self.cfg, store)
            self.assertIsNotNone(opt)
            prof = load_profile(self.profile_path)
            self.assertEqual(prof["version"], 1)
            self.assertEqual(prof["status"], "shadow")
            self.assertTrue(prof["changes"])
            # 优化不得改写用户配置里的策略参数
            self.assertEqual(self.cfg.data["quant"]["weights"], old_weights)
            self.assertEqual(self.cfg.data["quant"]["buy_threshold"], 50.0)
            # shadow 版本不参与运行参数
            merged = quant_with_profile(self.cfg.data["quant"], prof)
            self.assertEqual(merged["weights"], old_weights)
            # 启用后才覆盖
            prof["status"] = "active"
            merged2 = quant_with_profile(self.cfg.data["quant"], prof)
            self.assertNotEqual(merged2["weights"], old_weights)
            # 第二次调用被冷却拦截
            self.assertIsNone(auto_optimize(self.cfg, store))

    def test_weight_change_capped(self):
        store = self._store(make_records(60))
        with patch("app.core.strategy_profile.profile_path", return_value=self.profile_path):
            opt = auto_optimize(self.cfg, store)
        self.assertIsNotNone(opt)
        prof = load_profile(self.profile_path)
        for key, value in prof["weights"].items():
            self.assertGreaterEqual(value, 0.7)
            self.assertLessEqual(value, 1.3)
            self.assertLessEqual(abs(value - 1.0), 0.31)

    def test_config_opt_in_still_works(self):
        self.cfg.data["quant"]["apply_optimization_to_config"] = True
        store = self._store(make_records(40))
        with patch("app.core.strategy_profile.profile_path", return_value=self.profile_path):
            opt = auto_optimize(self.cfg, store)
        self.assertIsNotNone(opt)
        self.assertNotEqual(self.cfg.data["quant"]["weights"]["volume"], 1.0)


if __name__ == "__main__":
    unittest.main()

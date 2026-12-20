import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import Config
from tools.intraday_collect import build_scope, in_trading_session, run_once


class TestTradingSession(unittest.TestCase):
    def test_weekend(self):
        self.assertFalse(in_trading_session(dt.datetime(2026, 12, 20, 10, 0)))  # 周日

    def test_morning(self):
        self.assertTrue(in_trading_session(dt.datetime(2026, 12, 21, 10, 0)))

    def test_lunch_break(self):
        self.assertFalse(in_trading_session(dt.datetime(2026, 12, 21, 12, 0)))

    def test_afternoon(self):
        self.assertTrue(in_trading_session(dt.datetime(2026, 12, 21, 14, 0)))

    def test_after_close(self):
        self.assertFalse(in_trading_session(dt.datetime(2026, 12, 21, 15, 30)))


class TestBuildScope(unittest.TestCase):
    def test_scope_from_config(self):
        cfg = Config()
        cfg.data["collection"] = {
            "candidates": ["300750.SZ"], "sectors": ["BK0477"],
            "use_watchlist": True, "use_holdings": True,
        }
        scope = build_scope(cfg)
        codes = scope.allowed_codes()
        self.assertIn("600519.SH", codes)  # watchlist
        self.assertIn("300750.SZ", codes)  # candidates
        self.assertIn("BK0477", codes)     # sectors


class TestRunOnce(unittest.TestCase):
    def test_non_trading_skips(self):
        cfg = Config()
        with tempfile.TemporaryDirectory() as d:
            r = run_once(cfg, os.path.join(d, "m.db"))  # 当前周末，应跳过
            # 不依赖当前日期：只要非交易时段就跳过
            if not in_trading_session():
                self.assertTrue(r["skipped"])
                self.assertIn("非交易时段", r["reason"])

    def test_force_runs_and_no_base_no_paper(self):
        cfg = Config()
        cfg.data["collection"] = {"max_symbols": 5}
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "m.db")
            r = run_once(cfg, db, force=True)
            self.assertFalse(r["skipped"])
            # 无底仓配置 → 不产生纸面记录
            paper = os.path.join(d, "paper.jsonl")
            self.assertFalse(os.path.exists(paper) or
                             (os.path.exists(paper) and os.path.getsize(paper) == 0))


if __name__ == "__main__":
    unittest.main()


class TestLoopMode(unittest.TestCase):
    def test_loop_exits_outside_session(self):
        """非交易时段 --loop 立即优雅退出并写 loop_exit 日志。"""
        from tools.intraday_collect import run_loop
        with tempfile.TemporaryDirectory() as d:
            cfg = Config()
            db = os.path.join(d, "m.db")
            rc = run_loop(cfg, db, interval_min=5)
            self.assertEqual(rc, 0)
            log = os.path.join(d, "intraday_collect.log")
            content = open(log, encoding="utf-8").read()
            self.assertIn("loop_exit", content)


if __name__ == "__main__":
    unittest.main()


class TestNoHintDiagnostics(unittest.TestCase):
    def test_classify_categories(self):
        from tools.intraday_collect import classify_no_hint
        self.assertEqual(classify_no_hint("净边际不足，不触发"), "净边际不足")
        self.assertEqual(classify_no_hint("指数单边下跌，禁止正T"), "单边行情")
        self.assertEqual(classify_no_hint("无可用底仓股数"), "无底仓")
        self.assertEqual(classify_no_hint("单日做T次数已用尽"), "次数上限")
        self.assertEqual(classify_no_hint("数据断流降级"), "断流延迟")
        self.assertEqual(classify_no_hint("未触发做T条件"), "信号未触发")

    def test_diag_written_even_without_base(self):
        from tools.intraday_collect import run_once
        with tempfile.TemporaryDirectory() as d:
            cfg = Config()
            cfg.data["collection"] = {"max_symbols": 3}
            run_once(cfg, os.path.join(d, "m.db"), force=True)
            diag = os.path.join(d, "hint_diagnostics.jsonl")
            self.assertTrue(os.path.exists(diag))
            with open(diag, encoding="utf-8") as f:
                rows = [json.loads(x) for x in f if x.strip()]
            self.assertTrue(any(r["category"] == "无底仓" for r in rows), rows[:3])


if __name__ == "__main__":
    unittest.main()

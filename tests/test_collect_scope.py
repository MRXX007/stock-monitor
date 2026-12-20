import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.data.collector import CollectionScope, DataCollector


def pts(n=240):
    return [MinutePoint(f"{9+i//60:02d}:{i%60:02d}", 10.0, 10.0, 1000.0)
            for i in range(n)]


class TestScope(unittest.TestCase):
    def test_allowed_codes(self):
        s = CollectionScope(watchlist=["600519.SH"], holdings=["000858.SZ"],
                            candidates=["300750.SZ", "601318.SH"], sectors=["BK0477"])
        codes = s.allowed_codes()
        self.assertIn("600519.SH", codes)
        self.assertIn("000858.SZ", codes)
        self.assertIn("000001.SH", codes)  # 核心指数默认
        self.assertIn("BK0477", codes)

    def test_candidate_cap(self):
        s = CollectionScope(candidates=[f"s{i}" for i in range(150)], max_candidates=100)
        self.assertEqual(len([c for c in s.allowed_codes() if c.startswith("s")]), 100)

    def test_guard_out_of_scope(self):
        s = CollectionScope(watchlist=["X"])
        ok, _ = s.guard(["X"])
        self.assertTrue(ok)
        bad, why = s.guard(["X", "STOCK_NOT_IN_POOL"])
        self.assertFalse(bad)
        self.assertIn("超出采集范围", why)

    def test_guard_rate_limit(self):
        s = CollectionScope()
        bad, why = s.guard(["000001.SH"], requests=9999)
        self.assertFalse(bad)
        self.assertIn("每分钟请求", why)

    def test_guard_symbol_cap(self):
        s = CollectionScope(watchlist=[f"s{i}" for i in range(200)], max_symbols=120,
                            max_candidates=200)
        bad, why = s.guard(s.allowed_codes()[:130])
        self.assertFalse(bad)
        self.assertIn("标的数", why)


class TestBackfill(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataCollector(os.path.join(self.tmp.name, "m.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_columns(self):
        self.store.ingest_minutes("X", pts(), trade_date="2026-12-18",
                                  adjust_flag="qfq", suspended=False,
                                  limit_status="none", latency_ms=320, mode="normal")
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            row = conn.execute(
                "SELECT adjust_flag,suspended,limit_status,latency_ms FROM minutes LIMIT 1"
            ).fetchone()
        self.assertEqual(row[0], "qfq")
        self.assertEqual(row[2], "none")
        self.assertEqual(row[3], 320)

    def test_backfill_updates_timestamp(self):
        self.store.ingest_minutes("X", pts(240), trade_date="2026-12-18", mode="normal")
        r = self.store.ingest_minutes("X", pts(240), trade_date="2026-12-18",
                                      mode="backfill", latency_ms=500)
        self.assertEqual(r.inserted, 0)
        self.assertEqual(r.duplicate, 240)
        self.assertGreater(len(self.store.collect_latency()), 0)

    def test_latency_recorded(self):
        self.store.ingest_minutes("X", pts(240), trade_date="2026-12-18", latency_ms=777)
        lat = self.store.collect_latency(1)[0]
        self.assertEqual(lat["latency_ms"], 777)

    def test_gaps_to_backfill(self):
        self.store.ingest_minutes("X", pts(100), trade_date="2026-12-18")
        gaps = self.store.gaps_to_backfill()
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["code"], "X")


if __name__ == "__main__":
    unittest.main()

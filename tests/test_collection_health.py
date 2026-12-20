import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.data.collector import DataCollector
from tools.collection_report import report


def pts(n=240):
    return [MinutePoint(f"{9+i//60:02d}:{i%60:02d}", 10.0, 10.0, 1000.0)
            for i in range(n)]


class TestCollectionHealth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataCollector(os.path.join(self.tmp.name, "m.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_db_not_healthy(self):
        r = report(self.store, days=21)
        self.assertFalse(r["healthy"])
        self.assertTrue(any("数据不足" in a for a in r["alerts"]))
        self.assertEqual(r["minute_rows"], 0)

    def test_symbols_count(self):
        self.store.ingest_minutes("600519.SH", pts(240), trade_date="2026-12-18")
        self.store.ingest_minutes("000858.SZ", pts(240), trade_date="2026-12-18")
        r = report(self.store, days=21)
        self.assertEqual(r["symbols"], 2)

    def test_gap_rate_alert(self):
        # 断流：100根 < 240*0.8
        for d in range(10):
            self.store.ingest_minutes("X", pts(100), trade_date=f"2026-12-{d+1:02d}")
        r = report(self.store, days=21, gap_rate_warn=0.5)
        self.assertTrue(any("断流率" in a for a in r["alerts"]))

    def test_latency_alert(self):
        self.store.ingest_minutes("X", pts(240), trade_date="2026-12-18", latency_ms=5000)
        r = report(self.store, days=21, latency_warn_ms=3000)
        self.assertTrue(any("延迟" in a for a in r["alerts"]))

    def test_no_auto_fix(self):
        r = report(self.store, days=21)
        self.assertIn("不自动修", r["note"])
        for a in r["alerts"]:
            self.assertIn("只提示", a)

    def test_new_observation_fields(self):
        self.store.ingest_minutes("X", pts(240), trade_date="2026-12-18",
                                  latency_ms=100, source="tencent")
        r = report(self.store, days=21)
        for key in ("p50_latency_ms", "p95_latency_ms", "source_switches", "success_rate"):
            self.assertIn(key, r)
        self.assertEqual(r["success_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()

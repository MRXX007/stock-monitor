import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.data.collector import DataCollector, _iso_bar, _news_id, _vol_ratios


def make_points(n=240, date="2026-12-18", vol=1000.0):
    return [MinutePoint(f"{9 + i // 60:02d}:{i % 60:02d}", 10.0 + i * 0.001,
                        10.0, vol) for i in range(n)]


class TestCollector(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataCollector(os.path.join(self.tmp.name, "m.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_time_alignment(self):
        self.assertEqual(_iso_bar("2026-12-18", "09:30"), "2026-12-18 09:30")
        self.assertEqual(_iso_bar("2026-12-18T09:31:00", "09:31:05"), "2026-12-18 09:31")
        self.assertEqual(_iso_bar("", "09:30"), "")

    def test_vol_ratio(self):
        self.assertEqual(_vol_ratios([100, 100, 100])[0], 1.0)
        self.assertEqual(_vol_ratios([100, 100, 200])[-1], 2.0)

    def test_news_id_dedup(self):
        self.assertEqual(_news_id(100.0, "标题"), _news_id(100.0, "标题"))
        self.assertNotEqual(_news_id(100.0, "标题"), _news_id(100.0, "另一标题"))

    def test_minutes_dedup(self):
        pts = make_points(240)
        r1 = self.store.ingest_minutes("600519.SH", pts, trade_date="2026-12-18")
        r2 = self.store.ingest_minutes("600519.SH", pts, trade_date="2026-12-18")
        self.assertEqual(r1.inserted, 240)
        self.assertEqual(r2.inserted, 0)
        self.assertEqual(r2.duplicate, 240)

    def test_gap_marked(self):
        pts = make_points(100)  # < 240*0.8
        r = self.store.ingest_minutes("000858.SZ", pts, trade_date="2026-12-18")
        self.assertEqual(r.gaps, 1)
        self.assertEqual(len(self.store.stream_status("000858.SZ")), 1)

    def test_no_gap_when_full(self):
        r = self.store.ingest_minutes("600519.SH", make_points(240), trade_date="2026-12-18")
        self.assertEqual(r.gaps, 0)

    def test_sufficiency_insufficient(self):
        self.store.ingest_minutes("600519.SH", make_points(240), trade_date="2026-12-18")
        s = self.store.sufficiency("600519.SH")
        self.assertFalse(s.sufficient)
        self.assertIn("仅实时辅助", s.note)
        self.assertIn("无跨日统计验证", s.note)

    def test_sufficiency_sufficient(self):
        import datetime as dt
        base = dt.date(2026, 1, 5)
        for day in range(60):
            d = (base + dt.timedelta(days=day)).isoformat()
            self.store.ingest_minutes("600519.SH", make_points(240, date=d), trade_date=d)
        s = self.store.sufficiency("600519.SH", min_days=60)
        self.assertTrue(s.sufficient)
        self.assertEqual(s.days, 60)

    def test_news_ingest_and_query(self):
        items = [
            {"publish_ts": 100.0, "title": "证监会立案", "source": "证监会"},
            {"publish_ts": 100.0, "title": "证监会立案", "source": "证监会"},  # 重复
            {"publish_ts": 200.0, "title": "央行降准", "source": "新华社", "related": ["600519.SH"]},
        ]
        r = self.store.ingest_news(items)
        self.assertEqual(r.inserted, 2)
        self.assertEqual(r.duplicate, 1)
        self.assertEqual(len(self.store.news_since(0)), 2)
        self.assertEqual(len(self.store.news_since(150)), 1)

    def test_index_and_stock_isolated(self):
        self.store.ingest_minutes("600519.SH", make_points(240), trade_date="2026-12-18",
                                  kind="stock")
        self.store.ingest_minutes("000001.SH", make_points(240), trade_date="2026-12-18",
                                  kind="index")
        self.assertGreaterEqual(self.store.sufficiency("600519.SH").bars, 240)
        self.assertGreaterEqual(self.store.sufficiency("000001.SH", kind="index").bars, 240)

    def test_status(self):
        self.store.ingest_minutes("X", make_points(240), trade_date="2026-12-18")
        s = self.store.status()
        self.assertEqual(s["minute_rows"], 240)
        self.assertEqual(s["trading_days"], 1)


if __name__ == "__main__":
    unittest.main()

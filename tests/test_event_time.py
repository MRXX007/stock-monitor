import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.layers.event import EventEngine, MarketEvent, detect_version, PENDING


class TestEventTime(unittest.TestCase):
    def test_detect_version(self):
        self.assertEqual(detect_version("证监会立案调查"), "original")
        self.assertEqual(detect_version("证监会立案调查（已辟谣）"), "refute")
        self.assertEqual(detect_version("中标公告正式确认"), "upgrade")
        self.assertEqual(detect_version("合同已落地"), "landed")

    def test_effective_ts_publish_priority(self):
        e = MarketEvent("e", publish_ts=100.0, title="x", source="s", collected_ts=999.0)
        self.assertEqual(e.effective_ts(), 100.0)
        e2 = MarketEvent("e2", publish_ts=0, title="x", source="s", collected_ts=888.0)
        self.assertEqual(e2.effective_ts(), 888.0)  # 采集时间兜底

    def test_delay_buffer_future_guard(self):
        ee = EventEngine(delay_buffer_sec=60)
        ee.ingest(MarketEvent("e", publish_ts=100.0, title="证监会立案", source="证监会"))
        self.assertEqual(ee.evaluate("e", 120.0), [])  # 缓冲内不参与
        self.assertTrue(ee.evaluate("e", 170.0))       # 缓冲后参与

    def test_dedup_keeps_versions(self):
        ee = EventEngine()
        ee.ingest_dedup(MarketEvent("e1", 100.0, "某公司中标", "公司公告"))
        _, n2 = ee.ingest_dedup(MarketEvent("e2", 120.0, "某公司中标", "公司公告"))
        self.assertFalse(n2)  # 同版本重复
        _, n3 = ee.ingest_dedup(MarketEvent("e3", 130.0, "某公司中标（已辟谣）", "公司公告"))
        self.assertTrue(n3)   # 辟谣版本保留
        self.assertEqual(ee.status()["events"], 2)
        versions = {e.version_kind for e in ee._events.values()}
        self.assertIn("original", versions)
        self.assertIn("refute", versions)

    def test_action_carries_version_ts(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e", 100.0, "证监会立案", "证监会", collected_ts=50.0))
        a = ee.evaluate("e", 200.0)[0]
        d = a.to_dict()
        self.assertEqual(d["version_kind"], "original")
        self.assertEqual(d["effective_ts"], 100.0)

    def test_collected_fallback_in_evaluate(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e", 0, "证监会立案", "证监会", collected_ts=100.0))
        self.assertEqual(ee.evaluate("e", 50.0), [])
        self.assertTrue(ee.evaluate("e", 150.0))


if __name__ == "__main__":
    unittest.main()

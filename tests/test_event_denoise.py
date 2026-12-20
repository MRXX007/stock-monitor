import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.layers.event import (EventEngine, MarketEvent, RISK, POLICY, RUMOR,
                              NEUTRAL, classify_event)


class TestEventDenoise(unittest.TestCase):
    def test_dedup_same_source_title(self):
        ee = EventEngine()
        e1 = MarketEvent("e1", 100.0, "证监会立案调查", "证监会", related=["X"])
        e2 = MarketEvent("e2", 120.0, "证监会立案调查", "证监会", related=["X"])
        _, n1 = ee.ingest_dedup(e1)
        _, n2 = ee.ingest_dedup(e2)  # 20秒内同源同标题
        self.assertTrue(n1)
        self.assertFalse(n2)
        self.assertEqual(ee.status()["events"], 1)

    def test_dedup_window_exceeded(self):
        ee = EventEngine()
        ee.ingest_dedup(MarketEvent("e1", 100.0, "降准", "新华社"))
        _, n2 = ee.ingest_dedup(MarketEvent("e2", 1000.0, "降准", "新华社"))
        self.assertTrue(n2)  # 超过窗口，作为新事件

    def test_rumor_credibility_capped(self):
        ee = EventEngine()
        ev, _ = ee.ingest_dedup(MarketEvent("e", 1.0, "网传降准", "新华社"))
        self.assertEqual(ev.category, RUMOR)
        self.assertLessEqual(ev.credibility, 2)

    def test_rumor_not_actionable(self):
        ee = EventEngine(min_credibility=1)
        ev, _ = ee.ingest_dedup(MarketEvent("e", 1.0, "网传重组", "自媒体"))
        acts = ee.evaluate("e", 100.0)
        for a in acts:
            self.assertEqual(a.action, "watch")
            self.assertIn("观察", a.message)

    def test_action_table(self):
        table = EventEngine.action_table()
        self.assertEqual(len(table), 4)
        risk = [t for t in table if t["category"] == RISK][0]
        self.assertEqual(risk["priority"], 1)
        self.assertIn("禁止加仓", risk["allow"])
        self.assertIn("抄底", risk["deny"])
        policy = [t for t in table if t["category"] == POLICY][0]
        self.assertTrue(any("追高" in x for x in policy["deny"]))
        self.assertTrue(any("观察池" in x for x in policy["allow"]))

    def test_no_buy_message_risk(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e", 1.0, "证监会立案", "证监会", related=["X"]))
        acts = ee.evaluate("e", 100.0)
        for a in acts:
            self.assertTrue(ee.ensure_no_buy(a.message))
            self.assertNotIn("买点", a.message)
            self.assertNotIn("必涨", a.message)

    def test_policy_not_direct_opportunity(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e", 1.0, "央行降准", "新华社", related=["X"]))
        acts = ee.evaluate("e", 100.0)
        # 未定价：只观察，不生成可操作提示
        self.assertTrue(all(a.action == "watch" for a in acts))
        for a in acts:
            self.assertIn("观察", a.message)

    def test_bulk_deduplicate(self):
        ee = EventEngine()
        for i in range(5):
            ee.ingest(MarketEvent(f"e{i}", 100.0 + i, "降准", "新华社"))
        removed = ee.deduplicate()
        self.assertEqual(removed, 4)
        self.assertEqual(ee.status()["events"], 1)

    def test_dedup_batch(self):
        ee = EventEngine()
        ee.ingest_dedup(MarketEvent("e1", 100.0, "降准", "新华社"))
        ee.ingest_dedup(MarketEvent("e2", 100.0, "证监会立案", "证监会"))
        self.assertEqual(ee.status()["events"], 2)


if __name__ == "__main__":
    unittest.main()

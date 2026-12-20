import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.layers.event import (EventEngine, MarketEvent, classify_announcement,
                              PRICED, UNPRICED, PENDING)


class TestAnnouncement(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify_announcement("某公司业绩预增公告"), "业绩")
        self.assertEqual(classify_announcement("股东减持计划"), "减持")
        self.assertEqual(classify_announcement("公司被立案调查"), "立案")
        self.assertEqual(classify_announcement("中标重大项目"), "中标")
        self.assertEqual(classify_announcement("签署框架合同"), "合同")
        self.assertEqual(classify_announcement("日常经营公告"), "")

    def test_ingest_auto_type(self):
        ee = EventEngine()
        ev = ee.ingest(MarketEvent("e", 1.0, "业绩预增公告", "公司公告", related=["X"]))
        self.assertEqual(ev.announcement_type, "业绩")


class TestOperationalHints(unittest.TestCase):
    def test_policy_operational_words(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e", 1.0, "行业政策利好", "新华社", related=["X"]))
        acts = ee.evaluate("e", 100.0)
        msg = " ".join(a.message for a in acts)
        for w in ("竞价量", "一字板", "回踩", "候选池", "不追高"):
            self.assertIn(w, msg)

    def test_priced_state_transition(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e", 1.0, "降准", "新华社", related=["X"]))
        self.assertEqual(ee._events["e"].priced_state, PENDING)
        ee.mark_priced_in("e", high_open_pct=0.5)
        self.assertEqual(ee._events["e"].priced_state, UNPRICED)
        ee.mark_priced_in("e", high_open_pct=5.0)
        self.assertEqual(ee._events["e"].priced_state, PRICED)

    def test_no_forbidden_words(self):
        ee = EventEngine()
        for title in ("证监会立案", "降准", "网传重组", "业绩预增"):
            eid = title
            ee.ingest(MarketEvent(eid, 1.0, title, "证监会", related=["X"]))
            for a in ee.evaluate(eid, 100.0):
                d = str(a.to_dict())
                for w in ("买入", "卖出", "买点", "卖点", "必涨"):
                    self.assertNotIn(w, d)

    def test_risk_actions(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e", 1.0, "股东减持", "公司公告", related=["X"]))
        acts = ee.evaluate("e", 100.0)
        self.assertTrue(any(a.action == "block_add" for a in acts))
        msg = " ".join(a.message for a in acts)
        self.assertIn("暂停做T", msg)
        self.assertIn("不抄底", msg)

    def test_action_carries_fields(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e", 1.0, "中标合同公告", "公司公告", related=["X"]))
        a = ee.evaluate("e", 100.0)[0]
        self.assertEqual(a.announcement_type, "中标")
        self.assertIn("priced_state", a.to_dict())


if __name__ == "__main__":
    unittest.main()

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.layers.sections import build_sections
from app.layers.core_position import CorePositionLayer
from app.layers.event import EventEngine, MarketEvent
from app.layers.intraday import IntradayTEngine, TEligibility, TConfig
from app.service.product_contract import check_product_view, FORBIDDEN_TOKENS


def dip_points(n=240):
    pts = []
    for i in range(n):
        if i < n - 4:
            price, vol = 10.0 - 0.002 * i, 1000.0
        elif i < n - 1:
            price, vol = 9.55 - 0.01 * (i - (n - 4)), 100.0
        else:
            price, vol = 9.57, 100.0
        pts.append(type("P", (), {"time": f"{9+i//60:02d}:{i%60:02d}", "price": price,
                                  "avg": 10.0, "volume": vol, "open": price,
                                  "high": price, "low": price, "amount": 0.0})())
    return pts


class TestSections(unittest.TestCase):
    def test_five_sections(self):
        view = build_sections(core=CorePositionLayer())
        names = [s["name"] for s in view["sections"]]
        self.assertIn("底仓纪律", names)
        self.assertIn("波段参考", names)
        self.assertIn("分时T辅助", names)
        self.assertIn("事件风险雷达", names)
        self.assertNotIn("研究回测", names)  # 默认隐藏

    def test_research_hidden_by_default(self):
        view = build_sections(research_enabled=False, research_payload={"x": 1})
        self.assertFalse(view["research_mode"])
        self.assertNotIn("research", view)

    def test_research_visible_when_enabled(self):
        view = build_sections(research_enabled=True, research_payload={"ic": 0.02})
        self.assertTrue(view["research_mode"])
        self.assertIn("research", view)
        self.assertTrue(any(s["name"] == "研究回测" for s in view["sections"]))

    def test_data_gap_empty_state(self):
        view = build_sections(core=CorePositionLayer(), data_fresh=False,
                              data_note="数据断流：分时接口超时")
        self.assertFalse(view["data_status"]["fresh"])
        for s in view["sections"]:
            self.assertTrue(s["empty"])
            self.assertIn("断流", s["reason"])

    def test_contract_clean(self):
        ev = EventEngine()
        ev.ingest(MarketEvent("e", 1.0, "证监会立案", "证监会", related=["X"]))
        events = ev.evaluate("e", 100.0)
        view = build_sections(core=CorePositionLayer(), event_actions=events)
        self.assertEqual(check_product_view(view), [])
        text = str(view).lower()
        for token in FORBIDDEN_TOKENS:
            self.assertNotIn(token.lower(), text)

    def test_disclaimer_everywhere(self):
        view = build_sections(core=CorePositionLayer())
        for s in view["sections"]:
            self.assertIn("免责" if False else "不构成投资建议", s["disclaimer"])

    def test_event_radar_risk(self):
        ev = EventEngine()
        ev.ingest(MarketEvent("e", 1.0, "证监会立案调查", "证监会", related=["X"]))
        view = build_sections(event_actions=ev.evaluate("e", 100.0))
        radar = [s for s in view["sections"] if s["name"] == "事件风险雷达"][0]
        self.assertGreater(len(radar["items"]), 0)


class TestServiceCoreSections(unittest.TestCase):
    def setUp(self):
        import tempfile
        from app.core.config import Config
        from app.quant.feedback import FeedbackStore
        from app.service.core import ServiceCore
        self.tmp = tempfile.TemporaryDirectory()
        class P:
            def fetch_quotes(self, codes):
                return {}
        self.core = ServiceCore(Config(os.path.join(self.tmp.name, "c.json")),
                                P(), FeedbackStore(os.path.join(self.tmp.name, "f.json")))

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_layers_empty_state(self):
        v = self.core.sections_view(as_of_ts=100.0)
        self.assertFalse(v["data_status"]["fresh"])
        self.assertTrue(all(s["empty"] for s in v["sections"]))

    def test_attach_layers(self):
        from app.layers.arbiter import LayerArbiter
        from app.layers.core_position import CorePositionLayer
        self.core.attach_layers(arbiter=LayerArbiter(), core_layer=CorePositionLayer(),
                                data_fresh=True, data_note="正常")
        v = self.core.sections_view(as_of_ts=100.0)
        self.assertTrue(v["data_status"]["fresh"])
        names = [s["name"] for s in v["sections"]]
        self.assertIn("底仓纪律", names)
        self.assertNotIn("研究回测", names)

    def test_research_off_by_default(self):
        from app.layers.arbiter import LayerArbiter
        self.core.attach_layers(arbiter=LayerArbiter(), data_fresh=True)
        v = self.core.sections_view(as_of_ts=100.0, research_enabled=False)
        self.assertFalse(v["research_mode"])
        self.assertNotIn("research", v)

    def test_contract_clean(self):
        from app.layers.arbiter import LayerArbiter
        self.core.attach_layers(arbiter=LayerArbiter(), data_fresh=True)
        v = self.core.sections_view(as_of_ts=100.0)
        self.assertEqual(check_product_view(v), [])


if __name__ == "__main__":
    unittest.main()

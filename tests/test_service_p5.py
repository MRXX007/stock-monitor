import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import Config
from app.core.models import Quote
from app.quant.feedback import DecisionRecord, FeedbackStore
from app.service.contract import (API_VERSION, failure, require_fields,
                                  serialize_quote, serialize_recommendation,
                                  success, validate_codes)
from app.service.core import ServiceCore
from app.service.http_server import ServiceConfig, start_server


@dataclass
class DummyProvider:
    def fetch_quotes(self, codes):
        return {c: Quote(code=c, name="测试", price=10.0, status="ok") for c in codes}


def make_core(tmp):
    cfg = Config(os.path.join(tmp, "config.json"))
    store = FeedbackStore(os.path.join(tmp, "feedback.json"))
    store.records = [DecisionRecord(
        id="r1", code="600519.SH", name="测试", kind="buy",
        time="2026-12-20 10:00:00", created_ts=time.time(), price=10.0,
        score=60, reason="测试", status="win", outcome_pct=1.2, excess_pct=0.8,
    )]
    core = ServiceCore(cfg, DummyProvider(), store)
    core.push_quotes({"600519.SH": Quote(code="600519.SH", name="测试",
                                         price=1500.0, change_pct=1.2, status="ok")})
    core.push_recommendations([{"code": "600519.SH", "kind": "buy", "score": 62,
                                "confidence": 0.48, "price": 1500.0,
                                "target_price": 1520.0, "stop_price": 1490.0,
                                "reasons": ["指标背离"], "explain": {"summary": "x"},
                                "secret": "不应出现"}])
    core.push_leading([{"code": "000858.SZ", "direction": "up_risk",
                        "level": "watch", "score": 38}])
    return core


class TestContract(unittest.TestCase):
    def test_response_shape(self):
        d = success({"a": 1}).to_dict()
        self.assertTrue(d["ok"])
        self.assertEqual(d["version"], API_VERSION)
        self.assertIn("ts", d)
        f = failure("bad", 400).to_dict()
        self.assertFalse(f["ok"])
        self.assertEqual(f["code"], 400)

    def test_validation(self):
        self.assertIsNone(validate_codes(["600519.SH"]))
        self.assertIsNotNone(validate_codes([]))
        self.assertIsNotNone(validate_codes([123]))
        self.assertIsNotNone(require_fields({"a": 1}, ["a", "b"]))

    def test_serialize_whitelist(self):
        item = serialize_recommendation({"code": "x", "score": 1, "secret": "y"})
        self.assertIn("code", item)
        self.assertNotIn("secret", item)


class TestServiceCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.core = make_core(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_quotes_cache_and_live(self):
        data = self.core.quotes(["600519.SH"])
        self.assertEqual(data["source"], "cache")
        self.assertEqual(data["quotes"]["600519.SH"]["price"], 1500.0)
        live = self.core.quotes(["000858.SZ"], live=True)
        self.assertEqual(live["source"], "live")
        self.assertIn("000858.SZ", live["quotes"])

    def test_quotes_validation(self):
        self.assertIn("error", self.core.quotes([]))

    def test_recommendations_and_leading(self):
        recos = self.core.recommendations(limit=5)
        self.assertEqual(recos["count"], 1)
        self.assertNotIn("secret", recos["items"][0])
        leads = self.core.leading(direction="up_risk")
        self.assertEqual(leads["count"], 1)
        self.assertEqual(self.core.leading(direction="down_risk")["count"], 0)

    def test_feedback_and_state(self):
        fb = self.core.feedback()
        self.assertEqual(fb["stats"]["wins"], 1)
        self.assertEqual(len(fb["records"]), 1)
        state = self.core.state()
        self.assertEqual(state["recommendation_count"], 1)
        self.assertIn("market", state)

    def test_profile(self):
        prof = self.core.profile()
        self.assertIn("weights", prof)
        self.assertIn("version", prof)

    def test_silent_notifications(self):
        self.core.push_notification("algo", "标题", "内容", silent=True)
        data = self.core.notifications(since=0)
        self.assertEqual(data["count"], 1)
        self.assertTrue(data["items"][0]["silent"])
        self.assertEqual(self.core.notifications(since=9999999999)["count"], 0)


class TestHttpIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.core = make_core(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _request(self, port, path, token=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
        if token:
            req.add_header("X-Auth-Token", token)
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    def test_http_endpoints(self):
        cfg = ServiceConfig(port=0, token="", rate_per_min=100)
        srv = start_server(self.core, cfg)
        port = srv.server_address[1]
        try:
            health = self._request(port, "/health")
            self.assertTrue(health["ok"])
            state = self._request(port, "/v1/state")
            self.assertTrue(state["ok"])
            self.assertEqual(state["data"]["recommendation_count"], 1)
            recos = self._request(port, "/v1/recommendations?limit=5")
            self.assertEqual(recos["data"]["count"], 1)
            quotes = self._request(port, "/v1/quotes?codes=600519.SH")
            self.assertIn("600519.SH", quotes["data"]["quotes"])
            notes = self._request(port, "/v1/notifications?since=0")
            self.assertTrue(notes["ok"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_auth_required(self):
        cfg = ServiceConfig(port=0, token="secret123", rate_per_min=100)
        srv = start_server(self.core, cfg)
        port = srv.server_address[1]
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._request(port, "/v1/state")
            self.assertEqual(ctx.exception.code, 401)
            ok = self._request(port, "/v1/state", token="secret123")
            self.assertTrue(ok["ok"])
            health = self._request(port, "/health")  # 健康检查免鉴权
            self.assertTrue(health["ok"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_404(self):
        cfg = ServiceConfig(port=0, token="", rate_per_min=100)
        srv = start_server(self.core, cfg)
        port = srv.server_address[1]
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._request(port, "/v9/state")
            self.assertEqual(ctx.exception.code, 404)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()


class TestResearchModeGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.core = make_core(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_research_off_by_default(self):
        self.assertFalse(self.core.research_enabled())
        view = self.core.product_view()
        self.assertIn("discipline", view)
        self.assertNotIn("research", view)
        self.assertNotIn("recommendations", view)
        self.assertIn("不构成投资建议", view["disclaimer"])

    def test_research_on_exposes_data(self):
        self.core.config.data["research_mode_enabled"] = True
        view = self.core.product_view()
        self.assertTrue(view["research_mode"])
        self.assertIn("research", view)
        self.assertIn("非交易信号", view["research"]["note"])

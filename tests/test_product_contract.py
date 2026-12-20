import json
import os
import sys
import tempfile
import unittest
import urllib.request
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import Config
from app.core.models import Quote
from app.quant.feedback import FeedbackStore
from app.service.core import ServiceCore
from app.service.http_server import ServiceConfig, start_server
from app.service.product_client import ProductClient
from app.service.product_contract import (FORBIDDEN_TOKENS, ProductContractViolation,
                                          check_product_view, sanitize_product_view)


@dataclass
class DummyProvider:
    def fetch_quotes(self, codes):
        return {c: Quote(code=c, price=10.0, status="ok") for c in codes}


def make_core(tmp):
    cfg = Config(os.path.join(tmp, "config.json"))
    return ServiceCore(cfg, DummyProvider(), FeedbackStore(os.path.join(tmp, "f.json")))


class TestContractPurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.core = make_core(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_forbidden_fields(self):
        view = self.core.product_view()
        self.assertEqual(check_product_view(view), [])
        text = json.dumps(view, ensure_ascii=False).lower()
        for token in ("buy", "sell", "signal", "recommend", "leading", "threshold",
                      "买点", "卖点", "买入", "卖出", "信号", "推荐", "阈值"):
            self.assertNotIn(token, text, f"产品视图含禁词 {token}")

    def test_sanitize_removes_legacy_fields(self):
        dirty = {
            "position": "x", "buy_threshold": 50, "sell_threshold": 50,
            "signal": {"kind": "buy"}, "recommendations": [{"kind": "sell"}],
            "notifications": [
                {"kind": "algo", "title": "算法买入参考", "body": "x"},
                {"kind": "discipline", "title": "追高提示", "body": "价格偏高"},
            ],
        }
        clean = sanitize_product_view(dirty)
        self.assertNotIn("buy_threshold", clean)
        self.assertNotIn("signal", clean)
        self.assertNotIn("recommendations", clean)
        # 含买卖字样的通知被剔除，纪律提示保留
        self.assertEqual(len(clean["notifications"]), 1)
        self.assertIn("追高", clean["notifications"][0]["title"])
        self.assertEqual(check_product_view(clean), [])

    def test_risk_display_primary_secondary(self):
        view = self.core.product_view()
        rd = view["risk_display"]
        self.assertEqual(rd["trigger_count"], 115)
        self.assertEqual(rd["cooldown_bar_count"], 665)
        self.assertIn("触发次数 115", rd["primary"])
        self.assertIn("冷静期覆盖 bar 数 665", rd["secondary"])

    def test_disclaimer_everywhere(self):
        view = self.core.product_view()
        self.assertIn("不构成投资建议", view["disclaimer"])
        for n in view["notifications"]:
            self.assertIn("不构成投资建议", n.get("disclaimer", ""))


class TestAllConsumers(unittest.TestCase):
    """覆盖手机/桌面/悬浮窗/任务栏四个消费方。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.core = make_core(self.tmp.name)
        self.core.push_notification("discipline", "连亏熔断", "连续亏损3次")
        self.client = ProductClient(core=self.core)

    def tearDown(self):
        self.tmp.cleanup()

    def test_desktop_client(self):
        view = self.client.product_view()
        self.assertEqual(check_product_view(view), [])

    def test_mobile_http_client(self):
        cfg = ServiceConfig(port=0, token="", rate_per_min=100)
        srv = start_server(self.core, cfg)
        port = srv.server_address[1]
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/product")
            with urllib.request.urlopen(req, timeout=5) as r:
                payload = json.loads(r.read().decode("utf-8"))
            view = payload["data"]
            self.assertTrue(payload["ok"])
            self.assertEqual(check_product_view(view), [])
            text = json.dumps(view, ensure_ascii=False).lower()
            self.assertNotIn("buy", text)
            self.assertNotIn("recommend", text)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_float_panel_client(self):
        """悬浮窗：只取纪律提示，展示口径带免责。"""
        self.client.refresh()
        advs = self.client.advisories()
        for a in advs:
            self.assertIn("不构成投资建议", a["disclaimer"])
        self.assertTrue(all("买入" not in a["body"] and "卖出" not in a["body"]
                            for a in advs))

    def test_taskbar_client(self):
        """任务栏：风控展示口径正确。"""
        self.client.refresh()
        rd = self.client.risk_display()
        self.assertIn("触发次数 115", rd["primary"])
        self.assertIn("冷静期覆盖 bar 数 665", rd["secondary"])

    def test_factor_display_no_direction(self):
        self.client.refresh()
        view = self.core.product_view()
        view["notifications"] = [{
            "kind": "discipline", "title": "因子解释", "body": "参考",
            "data": {"items": [{"factor": "trend.momentum", "score": 2.1,
                                 "explain": "趋势状态参考"}]},
        }]
        self.client._last = sanitize_product_view(view)
        items = self.client.factor_display()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["label"], "参考/解释")
        for word in ("买入", "卖出", "偏多", "偏空", "建议"):
            self.assertNotIn(word, json.dumps(items, ensure_ascii=False))

    def test_old_endpoints_deprecated(self):
        import warnings
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            self.core.recommendations()
            self.assertTrue(any(issubclass(x.category, DeprecationWarning) for x in w))


if __name__ == "__main__":
    unittest.main()

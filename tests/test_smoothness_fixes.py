"""流畅度与排序滚动回归：后台图表取数、样式表守卫、排序原地重排。"""
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.qt_compat import QApplication, QLabel  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv)

from app.core.config import Config  # noqa: E402
from app.core.models import ChartData, Quote  # noqa: E402
from app.ui.components import PriceDisplay  # noqa: E402
from app.ui.main_window import _ChartBridge  # noqa: E402
from app.ui.quote_widget import QuoteList, _set_color_css  # noqa: E402


class _SlowProvider:
    """模拟慢速网络源，用于验证不在 UI 线程同步等待。"""

    def __init__(self, delay=0.25):
        self.delay = delay
        self.thread_ids = []

    def fetch_minutes(self, code):
        import threading
        self.thread_ids.append(threading.get_ident())
        time.sleep(self.delay)
        return ChartData(code=code, status="ok", points=[])


class SmoothnessFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = Config(tempfile.mktemp(suffix=".json"))

    def test_price_display_stylesheet_guard(self):
        d = PriceDisplay("10.00")
        calls = []
        orig = d.setStyleSheet
        d.setStyleSheet = lambda ss: (calls.append(ss), orig(ss))[1]
        for _ in range(5):
            d.set_value("10.01", "#ff0000")
        self.assertEqual(len(calls), 1)
        d.set_value("10.02", "#00ff00")
        self.assertEqual(len(calls), 2)

    def test_color_css_guard(self):
        lbl = QLabel()
        calls = []
        orig = lbl.setStyleSheet
        lbl.setStyleSheet = lambda ss: (calls.append(ss), orig(ss))[1]
        for _ in range(4):
            _set_color_css(lbl, "#abc123")
        self.assertEqual(len(calls), 1)

    def test_chart_bridge_runs_off_caller_thread(self):
        import threading
        provider = _SlowProvider(0.25)
        bridge = _ChartBridge(provider)
        try:
            main_tid = threading.get_ident()
            t0 = time.perf_counter()
            bridge.request("600519.SH", "minute", 0, {})
            cost = (time.perf_counter() - t0) * 1000
            self.assertLess(cost, 30, "图表取数请求阻塞了调用线程")
            for _ in range(100):
                _app.processEvents()
                if not bridge.busy:
                    break
                time.sleep(0.02)
            self.assertFalse(bridge.busy)
            self.assertEqual(len(provider.thread_ids), 1)
            self.assertNotEqual(provider.thread_ids[0], main_tid)
        finally:
            bridge.shutdown()

    def test_quote_ticks_never_reorder_or_reset_scroll(self):
        ql = QuoteList(self.cfg)
        ql.resize(460, 300)
        ql.rebuild()
        ql.show()
        codes = self.cfg.watchlist()
        ql.cycle_sort("pct")
        qs = {c: Quote(code=c, name="股票" + c[:6], price=10.0 + i,
                       change_pct=float(i), status="ok")
              for i, c in enumerate(codes)}
        ql.update_quotes(qs)
        bar = ql.verticalScrollBar()
        bar.setValue(bar.maximum())
        before = bar.value()
        order = ql._current_order()
        widget_ids = {id(ql.itemWidget(ql.item(i))) for i in range(ql.count())}
        for k in range(30):
            qs2 = {c: Quote(code=c, name="股票" + c[:6], price=10.0 + i,
                            change_pct=(k % 2 * 2 - 1) * float(i), status="ok")
                   for i, c in enumerate(codes)}
            ql.update_quotes(qs2)
            _app.processEvents()
        self.assertEqual(ql.count(), len(codes))
        self.assertEqual(ql._current_order(), order, "行情 tick 不应重排行顺序")
        self.assertEqual({id(ql.itemWidget(ql.item(i))) for i in range(ql.count())}, widget_ids)
        self.assertEqual(bar.value(), before, "行情 tick 不应重置滚动位置")
        # 用户点击排序仍按当前行情重排，且保留滚动位置
        ql.cycle_sort("pct")
        _app.processEvents()
        self.assertEqual(ql.count(), len(codes))
        self.assertGreaterEqual(bar.value(), before * 0.8)
        ql.close()


if __name__ == "__main__":
    unittest.main()

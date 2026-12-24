"""分时图后台刷新不闪烁回归：已有走势时不弹加载/错误遮罩，数据未变不重绘。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.qt_compat import QApplication  # noqa: E402

_app = QApplication.instance() or QApplication([])

from app.core.models import ChartData, MinutePoint, Quote  # noqa: E402
from app.ui.chart_view import MinuteChart  # noqa: E402


def _pts(extra=False):
    pts = [MinutePoint(time="09:30", price=10.0, avg=10.0, volume=100.0, amount=1000.0),
           MinutePoint(time="09:31", price=10.1, avg=10.05, volume=100.0, amount=1010.0)]
    if extra:
        pts.append(MinutePoint(time="09:32", price=10.2, avg=10.1, volume=100.0, amount=1020.0))
    return pts


def _clone(pts):
    return [MinutePoint(time=p.time, price=p.price, avg=p.avg, volume=p.volume,
                        amount=p.amount, open=p.open, high=p.high, low=p.low)
            for p in pts]


class ChartNoFlickerTest(unittest.TestCase):
    def test_unchanged_data_no_repaint_and_no_overlay(self):
        c = MinuteChart()
        c.resize(600, 300)
        c.show()
        c.set_data(ChartData(code="600519.SH", points=_pts(), prev_close=10.0, status="ok"),
                   [], "分时")
        self.assertFalse(c._empty.isVisible())
        updates = [0]
        orig = c.update
        c.update = lambda *a: (updates.__setitem__(0, updates[0] + 1), orig(*a))[1]
        for _ in range(5):
            c.set_data(ChartData(code="600519.SH", points=_clone(_pts()),
                                 prev_close=10.0, status="ok"), [], "分时")
        self.assertEqual(updates[0], 0)
        self.assertFalse(c._empty.isVisible())
        c.set_data(ChartData(code="600519.SH", points=_clone(_pts(True)),
                             prev_close=10.0, status="ok"), [], "分时")
        self.assertEqual(updates[0], 1)
        c.start_loading("正在获取分时数据…")
        self.assertTrue(c._empty.isVisible())
        c.close()

    def test_quote_guard_and_data_signature(self):
        c = MinuteChart()
        c.set_prev_close("600519.SH", 1530.0)
        self.assertEqual(c.prev_close_map.get("600519.SH"), 1530.0)
        c.set_prev_close("600519.SH", 0.0)
        self.assertEqual(c.prev_close_map.get("600519.SH"), 1530.0)
        d1 = ChartData(code="600519.SH", points=_pts(), prev_close=10.0, status="ok")
        d2 = ChartData(code="600519.SH", points=_clone(_pts()), prev_close=10.0, status="ok")
        self.assertEqual(c._data_sig(d1, [], "分时"), c._data_sig(d2, [], "分时"))
        d3 = ChartData(code="600519.SH", points=_clone(_pts(True)), prev_close=10.0, status="ok")
        self.assertNotEqual(c._data_sig(d1, [], "分时"), c._data_sig(d3, [], "分时"))


if __name__ == "__main__":
    unittest.main()

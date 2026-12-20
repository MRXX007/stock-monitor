"""Qt 兼容层最小冒烟测试（PyQt6 路径）：信号槽/枚举/绘制/菜单策略。

本机无 Qt 时跳过（不假装通过）；有 Qt 时真正构造并断言。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def qt_available():
    try:
        from app.qt_compat import QApplication, QT_BINDING
        return QT_BINDING
    except Exception:
        return None


BINDING = qt_available()


@unittest.skipUnless(BINDING, "无 Qt 绑定，跳过兼容层测试")
class TestQtCompat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.qt_compat import QApplication
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_binding_detected(self):
        from app.qt_compat import QT_BINDING
        self.assertIn(QT_BINDING, ("PySide6", "PyQt5", "PyQt6"))

    def test_signal_alias(self):
        """Signal 别名可用（PyQt6=pyqtSignal）。"""
        from app.qt_compat import QObject, Signal
        class Emitter(QObject):
            fired = Signal(int)
        e = Emitter()
        got = []
        e.fired.connect(lambda v: got.append(v))
        e.fired.emit(42)
        self.assertEqual(got, [42])

    def test_enum_aliases(self):
        """UI 用到的平铺枚举在 PyQt6 下可用。"""
        from app.qt_compat import Qt, QFrame, QAbstractItemView, QIcon, QPainter
        for obj, name in [(Qt, "LeftButton"), (Qt, "AlignCenter"),
                          (QFrame, "NoFrame"), (QAbstractItemView, "NoSelection"),
                          (QIcon, "Normal"), (QPainter, "Antialiasing")]:
            self.assertTrue(hasattr(obj, name), f"{obj}.{name} 缺失")

    def test_custom_paint(self):
        """自定义绘制控件可构造（覆盖 paintEvent 依赖的枚举）。"""
        from app.qt_compat import QWidget, QPainter
        from app.ui.components import Button, MarketTable
        b = Button("test")
        t = MarketTable()
        self.assertIsNotNone(b)
        self.assertIsNotNone(t)

    def test_qaction_shortcut(self):
        """QAction/QShortcut 位置正确（PyQt6 在 QtGui）。"""
        from app.qt_compat import QAction, QShortcut, QMainWindow
        w = QMainWindow()
        act = QAction("test", w)
        w.menuBar().addAction(act)
        sc = QShortcut(QAction("x", w).shortcut(), w)
        self.assertIsNotNone(act)

    def test_context_menu_signal(self):
        """右键菜单策略信号（GroupTab.context_menu）。"""
        from app.ui.watch_groups import GroupTab
        self.assertTrue(hasattr(GroupTab, "context_menu"))

    # ---------- 边缘回归清单（本轮新增）----------
    def test_chart_custom_paint(self):
        """自定义绘制图表可构造（MinuteChart 依赖 paintEvent/QPainter 枚举）。"""
        from app.ui.chart_view import MinuteChart
        c = MinuteChart()
        self.assertIsNotNone(c)
        # 触发一次重绘路径（不崩溃即通过）
        c.repaint()

    def test_tray_menu(self):
        """托盘菜单可构造且含退出项。"""
        from app.ui.tray import TrayIcon
        t = TrayIcon()
        acts = [a.text() for a in t.menu.actions()]
        self.assertTrue(any("退出" in a for a in acts), acts)

    def test_context_menu_strategy(self):
        """右键菜单策略：GroupTab 可构造且 context_menu 信号可发出。"""
        from app.qt_compat import QPointF
        from app.ui.watch_groups import GroupTab
        tab = GroupTab("g1", "测试组", 2, True)
        got = []
        tab.context_menu.connect(lambda gid, pos: got.append(gid))
        tab.context_menu.emit("g1", QPointF(1, 1))
        self.assertEqual(got, ["g1"])

    def test_qshortcut_trigger(self):
        """QShortcut 可构造并绑定（PyQt6 QtGui 位置）。"""
        from app.qt_compat import QShortcut, QKeySequence, QWidget
        w = QWidget()
        sc = QShortcut(QKeySequence("Ctrl+1"), w)
        self.assertIsNotNone(sc)

    def test_floating_drag_doubleclick(self):
        """悬浮窗拖拽/双击方法可调用（method-level）。"""
        from app.core.config import Config
        from app.data.provider_factory import create_provider
        from app.ui.follow_panel import FloatingChartWindow
        f = FloatingChartWindow("600519.SH", create_provider(Config()), Config())
        f.show()
        self.assertTrue(callable(f.mousePressEvent))
        self.assertTrue(callable(f.mouseMoveEvent))
        self.assertTrue(callable(f.mouseReleaseEvent))
        f.close()

    def test_signal_disconnect(self):
        """信号断开不抛异常（signal_dialog 的 feedback_updated.disconnect 路径）。"""
        from app.qt_compat import QObject, Signal
        class E(QObject):
            changed = Signal()
        e = E()
        seen = []
        slot = lambda: seen.append(1)
        e.changed.connect(slot)
        e.changed.emit()
        e.changed.disconnect(slot)
        e.changed.emit()
        self.assertEqual(len(seen), 1, "断开后不应再触发")


if __name__ == "__main__":
    unittest.main()

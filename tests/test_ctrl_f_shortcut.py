"""Ctrl+F 打开添加股票面板回归。"""
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.qt_compat import QApplication, QEvent, QKeyEvent, QLineEdit, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent as _QtKeyEvent  # noqa: E402

_app = QApplication.instance() or QApplication([])

from app.core.config import Config  # noqa: E402
from app.data.provider_factory import create_provider  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402


class CtrlFShortcutTest(unittest.TestCase):
    def test_ctrl_f_opens_add_stock(self):
        cfg = Config(tempfile.mktemp(suffix=".json"))
        w = MainWindow(cfg, create_provider(cfg))
        w.show()
        calls = [0]
        w.open_add_stock = lambda: calls.__setitem__(0, calls[0] + 1)
        ev = _QtKeyEvent(QEvent.KeyPress, Qt.Key_F, Qt.ControlModifier)
        _app.sendEvent(w, ev)
        self.assertEqual(calls[0], 1)
        # 输入框内不拦截 Ctrl+F
        le = QLineEdit()
        _app.sendEvent(le, _QtKeyEvent(QEvent.KeyPress, Qt.Key_F, Qt.ControlModifier))
        self.assertEqual(calls[0], 1)
        # 无修饰键不触发
        _app.sendEvent(w, _QtKeyEvent(QEvent.KeyPress, Qt.Key_F, Qt.NoModifier))
        self.assertEqual(calls[0], 1)
        w.close()


if __name__ == "__main__":
    unittest.main()

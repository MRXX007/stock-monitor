"""快捷关闭手势：右键单击 / 鼠标中键 / 下滑（左键按住向下拖动≥阈值）/ Esc。

用于分时图详情、板块涨幅榜等面板的快速关闭，不依赖额外按钮。
"""
from __future__ import annotations

from app.qt_compat import QObject, Signal, Qt, QEvent


class CloseGestureFilter(QObject):
    """给任意控件安装的关闭手势过滤器，触发 triggered 信号。"""

    triggered = Signal()

    def __init__(self, parent=None, swipe_px: int = 36):
        super().__init__(parent)
        self.swipe_px = int(swipe_px)
        self._start = None
        self._press_obj = None

    def attach(self, *widgets) -> "CloseGestureFilter":
        for w in widgets:
            if w is not None:
                try:
                    w.installEventFilter(self)
                except Exception:
                    pass
        return self

    @staticmethod
    def _gp(event):
        try:
            if hasattr(event, "globalPosition"):
                return event.globalPosition().toPoint()
            return event.globalPos()
        except Exception:
            return None

    def eventFilter(self, obj, event) -> bool:
        try:
            et = event.type()
        except Exception:
            return False
        if et == QEvent.MouseButtonPress:
            try:
                btn = event.button()
            except Exception:
                btn = None
            if btn in (Qt.RightButton, Qt.MiddleButton):
                self._start = None
                self._press_obj = None
                self.triggered.emit()
                return True
            if btn == Qt.LeftButton:
                self._start = self._gp(event)
                self._press_obj = obj
            return False
        if et == QEvent.MouseButtonRelease:
            try:
                btn = event.button()
            except Exception:
                btn = None
            start, obj0 = self._start, self._press_obj
            self._start = None
            self._press_obj = None
            if btn == Qt.LeftButton and start is not None and obj is obj0:
                gp = self._gp(event)
                if gp is not None:
                    dx, dy = gp.x() - start.x(), gp.y() - start.y()
                    # 下滑手势：向下位移超过阈值且垂直分量占主导
                    if dy >= self.swipe_px and abs(dy) > abs(dx) * 1.2:
                        self.triggered.emit()
                        return True
            return False
        if et == QEvent.KeyPress:
            try:
                if event.key() == Qt.Key_Escape:
                    self.triggered.emit()
                    return True
            except Exception:
                pass
        return False

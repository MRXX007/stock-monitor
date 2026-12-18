"""滚动行情条：跑马灯展示自选股（指数已在顶栏展示，不重复入条），等宽数字，点击展开走势图。"""
from __future__ import annotations

from typing import Dict, List

from app.core.bus import bus
from app.core.config import Config
from app.core.indices import index_name
from app.core.models import Quote
from app.core.theme import quote_color, tokens
from app.qt_compat import QWidget, QPainter, QColor, QTimer, Qt, QToolTip
from app.ui.theme import mono_font, ui_font

GAP = 26          # 条目间距
SPEED = 1         # 每帧滚动像素
HEIGHT = 24


class TickerBar(QWidget):
    """横向滚动行情条。data 中每项 {code, name, price, pct, is_index}。"""

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config
        self.setObjectName("tickerBar")
        self._items: List[dict] = []
        self._quotes: Dict[str, Quote] = {}
        self._offset = 0.0
        self._paused = False
        self._hover_item = -1
        self._item_x: List[tuple[int, int, str]] = []
        self._layouts: List[tuple[dict, List[tuple[str, str, bool, int]]]] = []
        self._total_w = 0
        self._ui_f = ui_font(9)
        self._mono_f = mono_font(9)
        self.setFixedHeight(HEIGHT)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(40)   # ~25fps
        self._timer.start()
        bus().quotes_updated.connect(self._on_quotes)
        bus().indices_updated.connect(self._on_quotes)

    def rebuild_items(self) -> None:
        # 顶栏已完整展示指数，滚动条只保留自选股，避免与指数栏重复
        items = []
        for code in self.config.group_codes(self.config.GROUP_ALL):
            items.append({"code": code, "name": code, "is_index": False})
        self._items = items
        self._offset = 0.0
        self._rebuild_layout()
        self.update()

    def _on_quotes(self, quotes: Dict[str, Quote]) -> None:
        self._quotes.update(quotes)
        for item in self._items:
            q = quotes.get(item["code"])
            if q and q.name and not item["is_index"]:
                item["name"] = q.name
        self._rebuild_layout()
        self.update()

    def _rebuild_layout(self) -> None:
        t = tokens()
        # 固定 9px 字体下按字符估算宽度，避免首次 QFontMetrics 触发字体库初始化（数百 ms）
        def text_width(text: str, mono: bool) -> int:
            if mono:
                return len(text) * 7
            return sum(12 if ord(ch) > 127 else 7 for ch in text)
        layouts = []
        total = 0
        for item in self._items:
            q = self._quotes.get(item["code"])
            segs: List[tuple[str, str, bool]] = []
            if q and q.status == "ok":
                c = quote_color(q.change_pct)
                segs.append((item["name"] + " ", t["text_dim"], False))
                segs.append((q.price_text + " ", c, True))
                segs.append((q.pct_text, c, True))
            else:
                segs.append((item["name"] + " ", t["text_dim"], False))
                segs.append(("--", t["muted"], True))
            measured = []
            w_sum = 0
            for text, color, is_num in segs:
                w = text_width(text, is_num)
                measured.append((text, color, is_num, w))
                w_sum += w
            layouts.append((item, measured))
            total += w_sum + GAP
        self._layouts = layouts
        self._total_w = max(1, total)

    def _tick(self) -> None:
        if not self._paused and self._layouts:
            self._offset = (self._offset + SPEED) % self._total_w
            self.update()
        elif self._hover_item >= 0:
            self.update()

    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(t["panel"]))
        p.setPen(QColor(t["border"]))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        if not self._layouts:
            p.setFont(self._ui_f)
            p.setPen(QColor(t["muted"]))
            p.drawText(self.rect(), Qt.AlignCenter, "暂无自选股")
            p.end()
            return

        h = self.height()
        self._item_x = []
        x = -self._offset
        # 两遍绘制实现无缝循环
        for _repeat in range(2):
            for item, measured in self._layouts:
                x0 = x
                for text, color, is_num, w in measured:
                    p.setFont(self._mono_f if is_num else self._ui_f)
                    p.setPen(QColor(color))
                    p.drawText(int(x), int(h * 0.5 + 4), text)
                    x += w
                self._item_x.append((int(x0), int(x), item["code"]))
                p.setFont(self._ui_f)
                p.setPen(QColor(t["border_strong"]))
                p.drawText(int(x + GAP / 2 - 2), int(h * 0.5 + 4), "·")
                x += GAP
            if x > self.width() + self._total_w:
                break
        p.end()

    def mouseMoveEvent(self, event):
        pos = event.position() if hasattr(event, "position") else event.pos()
        self._paused = True
        self._hover_item = -1
        for i, (x0, x1, code) in enumerate(self._item_x):
            if x0 <= pos.x() <= x1:
                self._hover_item = i
                q = self._quotes.get(code)
                if q:
                    QToolTip.showText(
                        event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos(),
                        f"{q.name or code}（{code}）\n现价 {q.price_text}  涨跌幅 {q.pct_text}", self)
                break
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._paused = False
        self._hover_item = -1
        QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        pos = event.position() if hasattr(event, "position") else event.pos()
        for x0, x1, code in self._item_x:
            if x0 <= pos.x() <= x1:
                bus().request_open_chart.emit(code)
                return
        super().mousePressEvent(event)

    def stop(self) -> None:
        self._timer.stop()

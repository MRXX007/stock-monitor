"""窗口底部要闻滚动条：跑马灯播放市场「重磅 / 重要」消息，悬停暂停，点击打开原文。

- 高度固定 24px；标签色走令牌：重磅 = --warn，重要 = --primary。
- 每条消息自首次加入起重复展示 5 分钟，到期自动舍弃；新消息按抓取顺序追加，
  同一消息重复出现沿用首次时间。
- 数据抓取在后台线程完成（NewsFetcher），通过 Qt 信号回主线程刷新。
"""
from __future__ import annotations

import threading
import time
import webbrowser
from typing import Dict, List, Optional, Tuple

from app.core.theme import RADIUS, SPACE, tokens
from app.data.news import NewsItem, fetch_news
from app.qt_compat import (
    QWidget, QPainter, QColor, QFontMetrics, QTimer, QObject, Signal, Qt, QToolTip,
    QLinearGradient, QBrush, QPen, QRectF,
)
from app.ui.theme import ui_font

GAP = SPACE["8"]
SPEED = 1
HEIGHT = 24
FADE_W = SPACE["8"]     # 左右渐隐宽度
ITEM_TTL_SEC = 5 * 60   # 单条重要信息重复展示 5 分钟后自动舍弃


class NewsFetcher(QObject):
    """后台抓取要闻，完成后在所属线程（主线程）投递 done 信号。"""

    done = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False

    def refresh(self, limit: int = 24) -> None:
        if self._busy:
            return
        self._busy = True
        th = threading.Thread(target=self._run, args=(limit,), daemon=True)
        th.start()

    def _run(self, limit: int) -> None:
        try:
            items = fetch_news(limit=limit)
        except Exception:
            items = []
        self._busy = False
        try:
            self.done.emit(items)
        except RuntimeError:
            pass


class NewsTicker(QWidget):
    """底部横向滚动要闻条。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("newsTicker")
        self.setFixedHeight(HEIGHT)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self._items: List[NewsItem] = []
        self._layouts: List[Tuple[NewsItem, list]] = []
        self._total_w = 1
        self._offset = 0.0
        self._paused = False
        self._ui_f = ui_font(9)
        self._item_x: List[Tuple[int, int, str]] = []
        self._rounds = 0          # 已完整播放的轮数（仅统计用，不再限制展示）
        self._added: Dict[tuple, float] = {}   # 消息 key -> 首次加入时间（monotonic）
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(40)
        self._timer.start()

    @staticmethod
    def _key(it: NewsItem):
        return (it.title, it.url, it.level)

    def set_items(self, items: List[NewsItem]) -> None:
        """合并抓取结果：新消息登记首次时间；已在展示的消息沿用首次时间；过期消息剔除。"""
        now = time.monotonic()
        feed = list(items or [])
        for it in feed:
            self._added.setdefault(self._key(it), now)
        self._prune_expired(now)

        active, seen = [], set()
        for it in feed:
            key = self._key(it)
            if key not in seen and key in self._added:
                active.append(it)
                seen.add(key)
        # 抓取结果中暂时消失但尚未到 5 分钟的旧消息继续展示
        for it in self._items:
            key = self._key(it)
            if key not in seen and key in self._added:
                active.append(it)
                seen.add(key)
        self._items = active
        for key in list(self._added):
            if key not in seen:
                self._added.pop(key, None)
        self._rebuild_layout()
        if self._items:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _prune_expired(self, now: Optional[float] = None) -> bool:
        now = time.monotonic() if now is None else float(now)
        expired = [k for k, added in self._added.items() if now - added >= ITEM_TTL_SEC]
        if not expired:
            return False
        for k in expired:
            self._added.pop(k, None)
        self._items = [it for it in self._items if self._key(it) not in set(expired)]
        self._offset = 0.0
        self._rebuild_layout()
        if not self._items:
            self._timer.stop()
        self.update()
        return True

    def items(self) -> List[NewsItem]:
        return list(self._items)

    def rounds(self) -> int:
        return self._rounds

    def is_exhausted(self) -> bool:
        """兼容旧接口：无可展示消息时视为耗尽。"""
        return not bool(self._items)

    def _rebuild_layout(self) -> None:
        t = tokens()
        fm = QFontMetrics(self._ui_f)
        layouts = []
        total = 0
        for it in self._items:
            heavy = it.level == "heavy"
            tag = "重磅" if heavy else "重要"
            # 【重要】改中性徽标（--card-raised + --border + --muted-foreground），不再单独用蓝
            tag_color = t["warn"] if heavy else t["muted_foreground"]
            title_color = t["foreground"] if heavy else t["muted_foreground"]
            badge_w = fm.horizontalAdvance(tag) + SPACE["2"] + SPACE["1"]   # 内边距 + 与标题间隔
            title = it.title + "  "
            title_w = fm.horizontalAdvance(title)
            segs = [
                (tag, tag_color, badge_w, "badge"),
                (title, title_color, title_w, "text"),
            ]
            layouts.append((it, segs))
            total += badge_w + title_w + GAP
        self._layouts = layouts
        self._total_w = max(1, total)

    def _tick(self) -> None:
        # 每帧检查单条消息 5 分钟有效期，到期自动舍弃
        self._prune_expired()
        if not self._paused and self._layouts:
            nxt = self._offset + SPEED
            if nxt >= self._total_w:
                nxt -= self._total_w
                self._rounds += 1
            self._offset = nxt
            self.update()
        elif self._hover_idx() >= 0:
            self.update()

    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(t["card"]))
        p.setPen(QColor(t["border"]))
        p.drawLine(0, 0, self.width(), 0)
        if not self._layouts:
            p.setPen(QColor(t["muted"]))
            p.setFont(self._ui_f)
            p.drawText(self.rect(), int(Qt.AlignCenter), "暂无要闻")
            p.end()
            return
        h = self.height()
        self._item_x = []
        x = -self._offset
        p.setFont(self._ui_f)
        pfm = p.fontMetrics()
        for _repeat in range(2):
            for it, segs in self._layouts:
                x0 = x
                for text, color, w, kind in segs:
                    if x + w >= -10 and x <= self.width() + 10:
                        if kind == "badge":
                            bw = max(1, w - SPACE["1"])
                            bh = SPACE["4"]
                            rect = QRectF(x, (h - bh) / 2.0, bw, bh)
                            p.setPen(QPen(QColor(t["border"]), 1))
                            p.setBrush(QBrush(QColor(t["card_raised"])))
                            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5),
                                              RADIUS["sm"], RADIUS["sm"])
                            p.setBrush(Qt.NoBrush)
                            p.setPen(QColor(color))
                            p.drawText(rect, int(Qt.AlignCenter), text)
                        else:
                            p.setPen(QColor(color))
                            p.drawText(int(x), int(h * 0.5 + pfm.ascent() / 2 - 1), text)
                    x += w
                self._item_x.append((int(x0), int(x), it.url))
                p.setPen(QColor(t["border_strong"]))
                p.drawText(int(x + GAP / 2 - 2), int(h * 0.5 + 4), "·")
                x += GAP
            if x > self.width() + self._total_w:
                break
        # 左右渐隐：边缘文字平滑淡出，避免硬裁切半字
        base = QColor(t["card"])
        for left in (True, False):
            grad = QLinearGradient(0, 0, FADE_W, 0)
            a = QColor(base); a.setAlpha(255)
            b = QColor(base); b.setAlpha(0)
            if left:
                grad.setColorAt(0.0, a); grad.setColorAt(1.0, b)
                p.fillRect(0, 0, FADE_W, h, QBrush(grad))
            else:
                grad.setColorAt(0.0, b); grad.setColorAt(1.0, a)
                p.fillRect(self.width() - FADE_W, 0, FADE_W, h, QBrush(grad))
        p.end()

    def _hover_idx(self) -> int:
        return getattr(self, "_hover_i", -1)

    def mouseMoveEvent(self, event):
        pos = event.position() if hasattr(event, "position") else event.pos()
        self._paused = True
        self._hover_i = -1
        gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        for i, (x0, x1, url) in enumerate(self._item_x):
            if x0 <= pos.x() <= x1:
                self._hover_i = i
                break
        if self._hover_i >= 0 and self._items:
            idx = self._hover_i % max(1, len(self._items))
            it = self._items[idx]
            if 0 <= idx < len(self._items):
                QToolTip.showText(gp, f"{'【重磅】' if it.level == 'heavy' else '【重要】'}{it.title}", self)
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._paused = False
        self._hover_i = -1
        QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        btn = event.button() if hasattr(event, "button") else Qt.LeftButton
        if btn == Qt.LeftButton:
            pos = event.position() if hasattr(event, "position") else event.pos()
            for x0, x1, url in self._item_x:
                if x0 <= pos.x() <= x1 and url:
                    try:
                        webbrowser.open(url)
                    except Exception:
                        pass
                    return
        super().mousePressEvent(event)

    def stop(self) -> None:
        self._timer.stop()

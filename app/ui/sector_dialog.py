"""行业 / 概念板块热力图：停靠主窗口右缘，可手动缩放（边缘/角落 handle）。

布局规格：
- 网格 tiles：按容器宽度动态计算列数（tile 最小 96×64），不够宽自动减列；
  高度不足时纵向滚动（不压扁）；最后一行左对齐网格列。
- tile 名称最多两行，放不下才在第二行省略；百分比完整显示、不截断；
  hover 高亮并弹出完整信息（名称/涨跌幅/领涨/主力净流入）。
- 面板手动 resize：四边/四角 handle，最小 240×200；光标
  ew-resize / ns-resize / nwse-resize / nesw-resize；hover 高亮 handle。
- 红涨绿跌（--up / --down），黑白模式自动灰阶；每 20 秒后台刷新。
"""
from __future__ import annotations

import math
import threading
import time
from typing import Callable, List, Optional, Tuple

from app.core.theme import (
    HEAT_DEFAULT_W, HEAT_MAX_W, HEAT_MIN_H, HEAT_MIN_W, RADIUS, SPACE,
    TILE_MAX_H, TILE_MIN_H, TILE_MIN_W, TILE_RATIO, mix_hex, quote_color, tokens,
)
from app.data.sector import SectorItem, fetch_sector_snapshot as fetch_sectors
from app.qt_compat import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QTimer, QObject, Signal,
    Qt, QPainter, QColor, QPen, QBrush, QRectF, QScrollArea, QEvent,
    QFontMetrics, QSize, QPoint, QApplication, QGraphicsDropShadowEffect, QCursor,
    QPropertyAnimation,
)
from app.ui.components import Button, RadioGroup
from app.ui.icons import make_icon
from app.ui.theme import mono_font, ui_font, window_opacity

REFRESH_MS = 20000
PANEL_W = HEAT_DEFAULT_W
HEAT_LIMIT = 40               # 热力图最多展示板块数（涨幅前列 + 跌幅前列）
TILE_GAP = SPACE["2"]         # 8px 网格间距
ROW_H_MAX = TILE_MAX_H


def _wrap_lines(fm: QFontMetrics, text: str, max_w: float, max_lines: int = 2) -> List[str]:
    """按字符换行（中文无空格），最多 max_lines 行；放不下时仅在最后一行省略。"""
    text = str(text or "")
    if max_w <= 0 or not text:
        return []
    lines: List[str] = []
    i = 0
    n = len(text)
    while i < n and len(lines) < max_lines:
        # 尽可能多放字符
        j = i
        while j < n and fm.horizontalAdvance(text[i:j + 1]) <= max_w:
            j += 1
        if j >= n:
            lines.append(text[i:])
            return lines
        if len(lines) == max_lines - 1:
            rest = text[i:]
            lines.append(fm.elidedText(rest, Qt.ElideRight, int(max_w)))
            return lines
        if j == i:            # 单字都放不下，避免死循环
            j = i + 1
        lines.append(text[i:j])
        i = j
    return lines


class SectorTooltip(QFrame):
    """热力图独立浮层（不透明 popover，全局坐标定位 / Portal+fixed 等价）。

    - 数据在每次 hover 时由当前命中的 SectorItem 直接构建（tile.data），不复用全局/上次项；
    - 顶层 Qt.ToolTip 窗口 + 全局坐标定位并按屏幕边界翻转/夹紧，不受容器裁剪；
    - 鼠标穿透、不抢焦点；mouseleave / 滚动 / 刷新 / 面板隐藏时立即收起。
    """

    CARD_W = 216

    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint)
        self.setObjectName("sectorTip")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        # 去掉 TranslucentBackground，改由 paintEvent 绘制不透明磨砂底板，避免文字直接压在热力图上
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._item = None
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(SPACE["3"], SPACE["3"], SPACE["3"], SPACE["3"])
        self._lay.setSpacing(SPACE["1"])
        self._labels: List[QLabel] = []
        self._sig = None
        try:
            eff = QGraphicsDropShadowEffect(self)
            eff.setBlurRadius(24)
            eff.setOffset(0, 8)
            sc = QColor(tokens()["background"])
            sc.setAlpha(150)
            eff.setColor(sc)
            self.setGraphicsEffect(eff)
        except Exception:
            pass
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(130)
        self._anim.finished.connect(self._on_anim_finished)
        self._fade_token = 0
        self._fading_out = False

    def _on_anim_finished(self) -> None:
        self._fading_out = False
        if self.windowOpacity() <= 0.01:
            self.hide()

    def fade_in(self) -> None:
        target = window_opacity()
        running_in = (self._anim.state() == QPropertyAnimation.Running
                      and abs(float(self._anim.endValue() or 0) - target) < 0.01)
        if self.isVisible() and (running_in or self.windowOpacity() >= target - 0.01):
            return
        self._fade_token += 1
        self._fading_out = False
        self._anim.stop()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(window_opacity())
        self._anim.start()

    def fade_out(self) -> None:
        if not self.isVisible() or getattr(self, "_fading_out", False):
            return
        self._fading_out = True
        self._fade_token += 1
        token = self._fade_token
        self._anim.stop()
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        self._anim.start()
        QTimer.singleShot(self._anim.duration() + 60,
                          lambda t=token: (setattr(self, "_fading_out", False), self.hide())
                          if self._fade_token == t else None)

    def hide_tip(self) -> None:
        """面板真正调用的接口（旧版缺失导致 tooltip 残留/反复重建闪烁）。"""
        self.fade_out()

    def item(self):
        return self._item

    def _build(self, it: SectorItem) -> None:
        t = tokens()
        pct = float(it.pct or 0.0)
        color = t["up_light"] if pct > 0 else (t["down_light"] if pct < 0 else t["flat"])
        rows = [(str(it.name or ""), "title"), (f"{pct:+.2f}%", color)]
        if it.leader:
            rows.append((f"领涨：{it.leader}  {float(it.leader_pct or 0.0):+.2f}%", "muted"))
        inflow = float(it.main_inflow or 0.0)
        if inflow:
            rows.append((f"主力净流入：{inflow / 100000000:.2f} 亿", "muted"))
        sig = tuple(rows)
        if sig == self._sig:
            return
        self._sig = sig
        for lbl in self._labels:
            lbl.deleteLater()
        self._labels = []
        for text, kind in rows:
            lbl = QLabel(text)
            lbl.setTextFormat(Qt.PlainText)
            lbl.setWordWrap(kind == "muted" and len(text) > 20)
            if kind == "title":
                lbl.setFont(ui_font(10, bold=True))
                lbl.setStyleSheet(f"color:{t['foreground']};")
            elif kind == "muted":
                lbl.setFont(ui_font(9))
                lbl.setStyleSheet(f"color:{t['muted_foreground']};")
            else:
                lbl.setFont(mono_font(11, bold=True))
                lbl.setStyleSheet(f"color:{kind};")
            self._lay.addWidget(lbl)
            self._labels.append(lbl)
        self.setFixedWidth(self.CARD_W)
        self.adjustSize()

    def apply_global_opacity(self, value: float) -> None:
        if self.isVisible() and not getattr(self, "_fading_out", False):
            if self._anim.state() != QPropertyAnimation.Running:
                self.setWindowOpacity(value)

    def paintEvent(self, event) -> None:
        """不透明磨砂底板 + 弱描边（不依赖 QSS，避免顶层 ToolTip 被系统透明化）。"""
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(1, 1, -1, -1)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(t["surface_2"])))
        p.drawRoundedRect(rect, RADIUS["md"], RADIUS["md"])
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(t["border_rgba_strong"]), 1))
        p.drawRoundedRect(rect, RADIUS["md"], RADIUS["md"])
        p.end()

    def show_for(self, it: SectorItem, gp: QPoint) -> None:
        self._item = it
        self._build(it)
        self._place(gp)
        self.fade_in()

    def _place(self, gp: QPoint) -> None:
        w, h = self.width(), self.height()
        scr = None
        try:
            scr = QApplication.screenAt(gp)
        except Exception:
            scr = None
        try:
            if scr is None:
                scr = QApplication.primaryScreen()
            rect = scr.availableGeometry() if scr is not None else None
        except Exception:
            rect = None
        x = int(gp.x()) + 16
        y = int(gp.y()) + 18
        if rect is not None:
            if x + w > rect.right() - 8:
                x = int(gp.x()) - w - 16
            if y + h > rect.bottom() - 8:
                y = int(gp.y()) - h - 14
            x = max(rect.left() + 8, min(x, rect.right() - w - 8))
            y = max(rect.top() + 8, min(y, rect.bottom() - h - 8))
        self.move(x, y)

class SectorHeatmap(QWidget):
    """板块网格热力图绘制区（宽度跟随滚动区，高度由行数决定）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: List[SectorItem] = []
        self._tiles: List[Tuple[QRectF, SectorItem]] = []
        self._hover = -1
        self._view_h = HEAT_MIN_H
        self._cols = 1
        self._row_h = TILE_MIN_H
        self._content_h = 0
        self._loading = False
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self._tip = SectorTooltip()
        # 与自选一致的轮询状态机：光标静止 500ms 且命中格子才展示
        self._tip_last_gp = None
        self._tip_last_hit = -1
        self._tip_still_since = time.monotonic()
        self._tip_poll = QTimer(self)
        self._tip_poll.setInterval(40)
        self._tip_poll.timeout.connect(self._poll_tip)
        self._tip_poll.start()

    # ---------- 数据 / 布局 ----------
    def set_items(self, items: List[SectorItem]) -> None:
        self.items = sorted(list(items or []), key=lambda s: float(s.pct), reverse=True)
        self._hide_tip()
        self._layout_tiles()
        self.update()

    def set_viewport_height(self, h: int) -> None:
        self._view_h = max(1, int(h or 1))
        self._layout_tiles()

    def set_loading(self, on: bool) -> None:
        self._loading = bool(on)
        if on:
            self._hide_tip()
        self.update()

    def relayout(self) -> None:
        self._hide_tip()
        self._layout_tiles()
        self.update()

    def cols(self) -> int:
        return self._cols

    def row_height(self) -> int:
        return self._row_h

    def content_height(self) -> int:
        return self._content_h

    def tile_rects(self) -> List[QRectF]:
        return [r for r, _ in self._tiles]

    def _layout_tiles(self) -> None:
        n = len(self.items)
        pad = SPACE["2"]                 # 上下/左右内边距，避免顶部/底部露出半截卡片
        w = max(1, self.width())
        gap = TILE_GAP
        usable_w = max(TILE_MIN_W, w - pad * 2)
        cols = max(1, int((usable_w + gap) // (TILE_MIN_W + gap)))
        self._cols = cols
        if n <= 0:
            self._tiles = []
            self._row_h = TILE_MIN_H
            self._content_h = 0
            self.setFixedHeight(HEAT_MIN_H)
            return
        rows = int(math.ceil(n / cols))
        tile_w = (usable_w - gap * (cols - 1)) / cols
        # 格子保持近 4:3 / 3:2 比例：宽高比约 1.39；最小 90×64，不随视口高度拉高
        row_h = int(max(TILE_MIN_H, min(ROW_H_MAX, round(tile_w * TILE_RATIO))))
        self._row_h = row_h
        content_h = pad * 2 + rows * row_h + gap * (rows - 1)
        self._content_h = content_h
        tiles: List[Tuple[QRectF, SectorItem]] = []
        for i, it in enumerate(self.items):
            r, c = divmod(i, cols)
            x = pad + c * (tile_w + gap)
            y = pad + r * (row_h + gap)
            tiles.append((QRectF(x, y, tile_w, row_h), it))
        self._tiles = tiles
        if self.height() != content_h:
            self.setFixedHeight(content_h)
        if self._hover >= n:
            self._hover = -1

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_tiles()

    # ---------- 绘制 ----------
    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor(t["surface_1"]))
        if not self.items or not self._tiles:
            p.setPen(QColor(t["muted_foreground"]))
            p.setFont(ui_font(9))
            p.drawText(self.rect(), int(Qt.AlignCenter), "加载中…" if self._loading else "暂无板块数据")
            p.end()
            return
        radius = float(RADIUS["md"])
        for idx, (r, it) in enumerate(self._tiles):
            if not r.intersects(QRectF(event.rect())):
                continue
            pct = float(it.pct)
            base = quote_color(pct)
            intensity = min(1.0, abs(pct) / 3.5)
            # 降饱和：以 surface-2 为底，仅混入 18%~46% 涨跌色
            fill = mix_hex(t["surface_2"], base, 0.18 + 0.28 * intensity)
            hovered = idx == self._hover
            if hovered:
                fill = mix_hex(fill, t["foreground"], 0.10)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(QColor(fill)))
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
            if hovered:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(t["primary"]), 1.5))
                p.drawRoundedRect(r.adjusted(1.0, 1.0, -1.0, -1.0), radius, radius)
            self._paint_tile_text(p, r, it, pct, t)
        p.end()

    def _paint_tile_text(self, p: QPainter, r: QRectF, it: SectorItem, pct: float, t: dict) -> None:
        """紧凑上下排：名称（≤2 行）在上，涨幅紧随其后；空间不足时涨幅贴底但绝不截断。"""
        pad = 8.0
        inner = r.adjusted(pad, pad, -pad, -pad)
        if inner.width() < 12 or inner.height() < 14:
            return
        pct_txt = f"{pct:+.2f}%"
        p.setFont(mono_font(9, bold=True))
        pfm = p.fontMetrics()
        pct_h = pfm.height()

        p.setFont(ui_font(9, bold=abs(pct) >= 2.0))
        nfm = p.fontMetrics()
        line_h = nfm.height()
        name_avail = inner.height() - pct_h - 2
        max_lines = 2 if name_avail >= line_h * 2 else 1
        lines = _wrap_lines(nfm, it.name, inner.width(), max_lines=max_lines)

        # 名称：自顶向下紧凑绘制
        p.setPen(QColor(t["foreground"]))
        y = inner.top()
        drawn = 0
        for line in lines:
            if drawn >= max_lines:
                break
            p.drawText(QRectF(inner.left(), y, inner.width(), line_h),
                       int(Qt.AlignLeft | Qt.AlignVCenter), line)
            y += line_h
            drawn += 1

        # 涨幅：紧跟名称下方；若空间不足则固定底部，始终完整绘制
        pct_y = y + 1
        if pct_y + pct_h > inner.bottom() + 0.5:
            pct_y = inner.bottom() - pct_h
        pct_y = max(inner.top(), pct_y)
        pct_color = t["up_light"] if pct > 0 else (t["down_light"] if pct < 0 else t["flat"])
        p.setPen(QColor(pct_color))
        p.setFont(mono_font(9, bold=True))
        p.drawText(QRectF(inner.left(), pct_y, inner.width(), pct_h),
                   int(Qt.AlignLeft | Qt.AlignVCenter), pct_txt)

    # ---------- 交互 ----------
    def _tile_at(self, pos) -> int:
        for i, (r, _it) in enumerate(self._tiles):
            if r.contains(pos):
                return i
        return -1

    def _hide_tip(self) -> None:
        self._tip_last_gp = None
        self._tip_last_hit = -1
        self._tip_still_since = time.monotonic()
        try:
            if getattr(self, "_tip", None) is not None:
                self._tip.hide_tip()
        except Exception:
            pass

    def _poll_tip(self) -> None:
        """光标静止 500ms 且命中格子才展示，彻底不依赖合成 hover 事件。"""
        if not self.isVisible():
            self._hide_tip()
            return
        # 所在窗口被其他软件覆盖/失活时绝不弹悬浮文字：
        # 顶层 ToolTip 没有父窗层级约束，会在别的软件窗口上方穿透显示。
        win = self.window()
        try:
            if not win.isActiveWindow():
                if self._tip.isVisible():
                    self._hide_tip()
                return
        except Exception:
            pass
        gp = QCursor.pos()
        local = self.mapFromGlobal(gp)
        hit = self._tile_at(local)
        if gp != self._tip_last_gp:
            self._tip_last_gp = gp
            self._tip_still_since = time.monotonic()
        # 切换到另一个板块文字区域时也重新计算静止时间
        if hit != self._tip_last_hit:
            # 切换目标板块：先收起旧 tooltip，再重新等待 500ms
            if self._tip.isVisible():
                self._tip.hide_tip()
            self._tip_last_hit = hit
            self._tip_still_since = time.monotonic()
        if hit < 0:
            if self._tip.isVisible():
                self._hide_tip()
            return
        if self._tip.isVisible():
            return
        if (time.monotonic() - self._tip_still_since) * 1000.0 >= 500:
            self._tip.show_for(self._tiles[hit][1], gp)

    def mouseMoveEvent(self, event):
        pos = event.position() if hasattr(event, "position") else event.pos()
        hit = self._tile_at(pos)
        if hit != self._hover:
            self._hover = hit
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        self._hide_tip()
        super().mousePressEvent(event)

    def leaveEvent(self, event):
        # 同步按真实光标位置复核：确实离开热力图才隐藏 tooltip（避免合成 Leave 误隐藏）
        try:
            inside = self.rect().contains(self.mapFromGlobal(QCursor.pos()))
        except Exception:
            inside = False
        if not inside:
            self._hover = -1
            self._hide_tip()
            self.update()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._hide_tip()
        super().hideEvent(event)

    def wheelEvent(self, event):
        self._hide_tip()
        super().wheelEvent(event)


class _ResizeHandle(QWidget):
    """热力图边缘/角落缩放 handle：透明命中区，hover 高亮并显示对应方向光标。"""

    SIZE = 8
    CORNER = 12

    def __init__(self, edge: str, panel: "SectorHeatmapPanel"):
        super().__init__(panel)
        self.edge = edge
        self.panel = panel
        self._hover = False
        self._drag = False
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setCursor({
            "left": Qt.SizeHorCursor, "right": Qt.SizeHorCursor,      # ew-resize
            "top": Qt.SizeVerCursor, "bottom": Qt.SizeVerCursor,      # ns-resize
            "tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor,       # nwse-resize
            "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor,       # nesw-resize
        }.get(edge, Qt.ArrowCursor))

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        if not (self._hover or self._drag):
            return
        t = tokens()
        p = QPainter(self)
        c = QColor(t["primary"])
        c.setAlpha(150)
        p.fillRect(self.rect(), c)
        p.end()

    @staticmethod
    def _gp(event) -> QPoint:
        return event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag = True
            self.update()
            self.panel._handle_press(self.edge, self._gp(event))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag and (event.buttons() & Qt.LeftButton):
            self.panel._handle_drag(self.edge, self._gp(event))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag and event.button() == Qt.LeftButton:
            self._drag = False
            self.update()
            self.panel._handle_release(self.edge)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _Bridge(QObject):
    done = Signal(int, str, list)


class SectorHeatmapPanel(QFrame):
    """停靠主窗口右缘的板块热力图面板（可手动缩放、可收起）。"""

    closed = Signal()
    resized = Signal(int, int)

    def __init__(self, parent=None, fetch_fn: Optional[Callable] = None):
        super().__init__(parent)
        self.setObjectName("sidePanel")
        self.setMouseTracking(True)
        self.setMinimumSize(HEAT_MIN_W, HEAT_MIN_H)
        self.resize(HEAT_DEFAULT_W, 360)
        self._fetch_fn = fetch_fn
        self._seq = 0
        self._busy = False
        self._kind = "industry"
        self.items: List[SectorItem] = []
        self._drag_edge: Optional[str] = None
        self._drag_gp: Optional[QPoint] = None
        self._drag_size = (HEAT_DEFAULT_W, 360)
        self._in_sync = False
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._on_loaded)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE["3"], SPACE["3"], SPACE["3"], SPACE["3"])
        lay.setSpacing(SPACE["2"])

        bar = QFrame()
        bar.setObjectName("heatHeader")
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(SPACE["1"], 0, 0, 0)
        hl.setSpacing(SPACE["2"])
        title = QLabel("板块热力图")
        title.setObjectName("secTitle")
        title.setFont(ui_font(9, bold=True))
        self._title_lbl = title
        hl.addWidget(title)
        hl.addStretch(1)
        self.kind_group = RadioGroup(
            options=[("industry", "行业"), ("concept", "概念"), ("us", "美股")],
            value="industry", on_changed=self._on_kind_changed,
            variant="heatTab", spacing=SPACE["1"], height=26,
        )
        for _v, btn in self.kind_group._buttons.items():
            btn.setFixedHeight(26)
            btn.setMinimumWidth(38)
        hl.addWidget(self.kind_group)
        self.btn_close = Button("", variant="icon", parent=bar)
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setIcon(make_icon("close", size=16))
        self.btn_close.setIconSize(QSize(16, 16))
        self.btn_close.setToolTip("收起板块热力图")
        self.btn_close.clicked.connect(self.hide_panel)
        hl.addWidget(self.btn_close)
        lay.addWidget(bar)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("heatScroll")
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.viewport().installEventFilter(self)
        self.heatmap = SectorHeatmap(self.scroll)
        self.scroll.setWidget(self.heatmap)
        lay.addWidget(self.scroll, 1)

        # 8 个缩放 handle（边缘 + 角落）
        self._handles = {e: _ResizeHandle(e, self) for e in
                         ("left", "right", "top", "bottom", "tl", "tr", "bl", "br")}

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.setInterval(REFRESH_MS)
        self._sync_layout()

    # ---------- 缩放 handle 布局 ----------
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_handles()
        self._sync_layout()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._sync_layout)

    def _place_handles(self):
        w, h = self.width(), self.height()
        s, c = _ResizeHandle.SIZE, _ResizeHandle.CORNER
        geo = {
            "left": (0, c, s, max(0, h - c * 2)),
            "right": (w - s, c, s, max(0, h - c * 2)),
            "top": (c, 0, max(0, w - c * 2), s),
            "bottom": (c, h - s, max(0, w - c * 2), s),
            "tl": (0, 0, c, c),
            "tr": (w - c, 0, c, c),
            "bl": (0, h - c, c, c),
            "br": (w - c, h - c, c, c),
        }
        for edge, hw in self._handles.items():
            x, y, ww, hh = geo[edge]
            hw.setGeometry(int(x), int(y), int(max(0, ww)), int(max(0, hh)))
            hw.show()
            hw.raise_()

    # ---------- 手动缩放 ----------
    def _handle_press(self, edge: str, gp: QPoint) -> None:
        self._drag_edge = edge
        self._drag_gp = gp
        self._drag_size = (self.width(), self.height())

    def _handle_drag(self, edge: str, gp: QPoint) -> None:
        if self._drag_edge is None or self._drag_gp is None:
            return
        dx = gp.x() - self._drag_gp.x()
        dy = gp.y() - self._drag_gp.y()
        w0, h0 = self._drag_size
        w, h = w0, h0
        if edge in ("left", "tl", "bl"):
            w = w0 - dx
        if edge in ("right", "tr", "br"):
            w = w0 + dx
        if edge in ("top", "tl", "tr"):
            h = h0 - dy
        if edge in ("bottom", "bl", "br"):
            h = h0 + dy
        parent = self.parentWidget()
        max_h = parent.height() if parent is not None and parent.height() > 0 else 10000
        max_h = max(HEAT_MIN_H, max_h)
        w = max(HEAT_MIN_W, min(HEAT_MAX_W, int(w)))
        h = max(HEAT_MIN_H, min(max_h, int(h)))
        if (w, h) != (self.width(), self.height()):
            self.resize(w, h)
            self.resized.emit(w, h)

    def _handle_release(self, edge: str) -> None:
        self._drag_edge = None
        self._drag_gp = None
        self.resized.emit(self.width(), self.height())

    # ---------- 内容布局 ----------
    def _sync_layout(self) -> None:
        if self._in_sync:
            return
        self._in_sync = True
        try:
            vp = self.scroll.viewport()
            vw = max(1, vp.width())
            vh = max(1, vp.height())
            self.heatmap.setFixedWidth(vw)
            self.heatmap.set_viewport_height(vh)
            self.heatmap.relayout()
        except Exception:
            pass
        finally:
            self._in_sync = False

    def eventFilter(self, obj, event):
        try:
            if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
                self._sync_layout()
        except Exception:
            pass
        return super().eventFilter(obj, event)

    # ---------- 数据 ----------
    def kind(self) -> str:
        try:
            return str(self.kind_group.value() or "industry")
        except Exception:
            return "industry"

    def _on_kind_changed(self, value) -> None:
        self._kind = str(value or "industry")
        try:
            self._title_lbl.setText("美股概念板块热力图" if self._kind == "us" else "板块热力图")
        except Exception:
            pass
        self.refresh()

    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._seq += 1
        seq = self._seq
        kind = self.kind()
        if not self.items:
            self.heatmap.set_loading(True)
        fn = self._fetch_fn or fetch_sectors

        def run():
            try:
                items = fn(kind, HEAT_LIMIT)
            except Exception:
                items = []
            self._busy = False
            try:
                self._bridge.done.emit(seq, kind, list(items or []))
            except RuntimeError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _on_loaded(self, seq: int, kind: str, items) -> None:
        if seq != self._seq or kind != self.kind():
            return
        self.set_items(items)

    def set_items(self, items) -> None:
        self.items = sorted(list(items or []), key=lambda s: float(s.pct), reverse=True)
        self.heatmap.set_loading(False)
        self.heatmap.set_items(self.items)
        self._sync_layout()

    # ---------- 展示 / 收起 ----------
    def show_panel(self, refresh: bool = True) -> None:
        self.show()
        if refresh:
            self.refresh()
        if not self._timer.isActive():
            self._timer.start()
        QTimer.singleShot(0, self._sync_layout)

    def hide_panel(self) -> None:
        self._timer.stop()
        try:
            self.heatmap._hide_tip()
        except Exception:
            pass
        self.hide()
        self.closed.emit()

    def closeEvent(self, event):
        self._timer.stop()
        self._busy = False
        self.closed.emit()
        super().closeEvent(event)

"""自选股列表（Libra 组件风格）：名称在上、代码在下、左侧板块缩略图（参考同花顺）。

列规格（固定列模板，禁止 space-between / 列间被摊大）：
  minmax(140px, 200px) | 现价 76px | 涨跌幅 76px | 预警 30px，列间距固定 8px，整行左对齐靠拢
- 容器变宽：名称列最多吸收到 200px 后留白 / 收缩窗口，多余宽度绝不摊到列间距。
- 容器变窄（视口 < 366px）：进入紧凑模板（隐藏预警列，名称 140~200 / 价格 72 / 涨跌 72，边距 8，间距 8）。
- 数值列右对齐 + 等宽字体（tabular-nums），涨跌只改颜色不改宽高。
- 选中行：--card 背景 + 左侧 2px primary 强调条（不使用整行蓝底）。
- 行业板块标签：中性灰底/描边（不使用蓝底）。
- hover：浮层数据始终取当前 hover 行（与 selected 行完全分离），离开行立即隐藏；独立于热力图 tooltip。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple
import math
import time

from app.core.bus import bus
from app.core.config import Config
from app.core.models import Quote
from app.core.sector_map import sector_of
from app.core.theme import RADIUS, SPACE, tokens
from app.qt_compat import (
    QWidget, QListWidget, QListWidgetItem, QHBoxLayout, QVBoxLayout, QLabel, QFrame,
    QMenu, QSize, QSizePolicy, Qt, QPainter, QColor, QTimer, QObject, Signal,
    QPen, QBrush, QRectF, QRect, QApplication, QCursor, QPoint, QGraphicsDropShadowEffect, QEvent,
    QPropertyAnimation, QPixmap, QPointF, QGraphicsOpacityEffect,
)
from app.ui.components import PriceDisplay
from app.ui.watch_groups import AppMenu
from app.ui.theme import mono_font, ui_font, window_opacity

ROW_H = 48


def _set_color_css(widget, color: str) -> None:
    """仅当颜色变化时才 setStyleSheet，避免行情刷新反复触发样式 polish。"""
    if getattr(widget, "_css_color", None) == color:
        return
    widget._css_color = color
    widget.setStyleSheet(f"color:{color};")


PRICE_W = 76
PCT_W = 76
ALERT_W = 30
# 近 5/10/20 日涨幅列（宽布局显示；紧凑布局隐藏）
P5_W, P10_W, P20_W = 48, 48, 48
NAME_MIN = 140
NAME_MAX = 200
MARGIN_L, MARGIN_R = 12, 8
COL_GAP = 8
# “预警”与“涨幅”之间额外 1 个中文字符宽（9px 字体约 12px），行与表头同时生效
PCT_ALERT_GAP = SPACE["3"]
# 紧凑列规格（视口 < 366px）：隐藏预警列，名称 140~200、数值列 72，固定 8px 间距
C_PRICE_W = 72
C_PCT_W = 72
C_NAME_MIN = 140
C_MARGIN_L, C_MARGIN_R = 8, 8
C_GAP = 8
# 中等宽度紧凑模板（368~533px）：仍显示 5/10/20 日列，但压缩列宽/间距保证不横向滚动
M_PRICE_W, M_PCT_W, M_ALERT_W = 46, 46, 28
M_P5_W, M_P10_W, M_P20_W = 32, 34, 34
M_NAME_MIN, M_NAME_MAX = 106, 160
M_MARGIN_L, M_MARGIN_R, M_GAP, M_PCT_ALERT_GAP = 6, 2, 3, 4
MID_MIN = 368
WIDE_MIN = 534                # 宽布局最小可用宽度 = NAME_MIN 140 + 固定 394（含 5/10/20 日列与中文字符宽间距）
SCROLLBAR_W = 8               # 纵向滚动条常驻宽度（表头右侧预留，保证对齐）
THUMB = 24                    # 行业小徽章，不占独立宽列

COL_KEYS = ("price", "pct", "alert")
COL_WIDTHS = {"price": PRICE_W, "pct": PCT_W, "alert": ALERT_W}
COL_DEFAULTS = dict(COL_WIDTHS)
COL_LABELS = {"name": "名称 / 代码", "price": "现价", "pct": "涨幅", "alert": "预警",
              "p5": "5日", "p10": "10日", "p20": "20日"}


class WatchSpec:
    """一次自选列表布局的列规格（宽布局 / 紧凑布局）。"""

    __slots__ = ("margin_l", "margin_r", "gap", "name_w", "price_w", "pct_w",
                 "alert_w", "alert_gap", "p5_w", "p10_w", "p20_w", "total", "compact")

    def __init__(self, margin_l, margin_r, gap, name_w, price_w, pct_w, alert_w,
                 alert_gap, p5_w, p10_w, p20_w, total, compact):
        self.margin_l = int(margin_l)
        self.margin_r = int(margin_r)
        self.gap = int(gap)
        self.name_w = int(name_w)
        self.price_w = int(price_w)
        self.pct_w = int(pct_w)
        self.alert_w = int(alert_w)
        self.alert_gap = int(alert_gap)
        self.p5_w, self.p10_w, self.p20_w = int(p5_w), int(p10_w), int(p20_w)
        self.total = int(total)
        self.compact = bool(compact)


def _fixed_part() -> int:
    """宽布局下除名称列之外的固定占用：边距 + 6 个数值列 + 7 个 gap + 中文字符宽间距。"""
    return (MARGIN_L + MARGIN_R + PRICE_W + PCT_W + ALERT_W + P5_W + P10_W + P20_W
            + COL_GAP * 7 + PCT_ALERT_GAP)


def _compact_part() -> int:
    """紧凑布局下除名称列之外的占用（无预警列）。"""
    return C_MARGIN_L + C_MARGIN_R + C_PRICE_W + C_PCT_W + C_GAP * 2


def _mid_part() -> int:
    """中等宽度下除名称列之外的占用：保留全部列但压缩列宽与间距。"""
    return (M_MARGIN_L + M_MARGIN_R + M_PRICE_W + M_PCT_W + M_ALERT_W
            + M_P5_W + M_P10_W + M_P20_W + M_GAP * 7 + M_PCT_ALERT_GAP)


def watch_spec(avail: int) -> WatchSpec:
    """核心四列始终完整；次要三列仅在 >=500px 显示（不压缩、不裁切）。

    规格：名称 150~190、现价/涨幅 64~72、预警 36~40 固定槽、
    5/10/20日各 38~44，列距固定 6px；右侧预留 10px 滚动条 gutter。
    """
    try:
        avail = max(1, int(avail))
    except (TypeError, ValueError):
        avail = 500

    ml, mr, gap, extra = 8, 10, 6, 6
    price, pct, alert = 64, 64, 36
    show_extra = avail >= 500
    p5, p10, p20 = (38, 38, 38) if show_extra else (0, 0, 0)
    gap_count = 7 if show_extra else 4
    fixed = ml + mr + price + pct + alert + p5 + p10 + p20 + gap * gap_count + extra
    name_w = max(150, min(190, avail - fixed))
    return WatchSpec(ml, mr, gap, name_w, price, pct, alert,
                     extra, p5, p10, p20, name_w + fixed, not show_extra)


def name_width_for(avail: int) -> int:
    """名称列可用宽度：宽/紧凑布局均夹在 [140, 200]，超出省略。"""
    return watch_spec(avail).name_w


def content_width_for(avail: int) -> int:
    """行内容宽度（至少铺满视口宽度）。"""
    spec = watch_spec(avail)
    try:
        return max(int(avail or 0), spec.total)
    except (TypeError, ValueError):
        return spec.total


def min_content_width() -> int:
    """不触发横向滚动的最小内容宽度（紧凑布局）。"""
    return C_NAME_MIN + _compact_part()


def max_content_width() -> int:
    return NAME_MAX + _fixed_part()


def column_rects(avail: int, scroll: int = 0) -> Tuple[int, Dict[str, Tuple[int, int]]]:
    """计算表头/行各列 [x0, x1]（左对齐固定 gap；scroll 为横向滚动偏移）。
    紧凑布局不返回 alert 列（该列隐藏）。"""
    spec = watch_spec(avail)
    x = spec.margin_l - int(scroll or 0)
    rects: Dict[str, Tuple[int, int]] = {"name": (x, x + spec.name_w)}
    x += spec.name_w + spec.gap
    rects["price"] = (x, x + spec.price_w)
    x += spec.price_w + spec.gap
    rects["pct"] = (x, x + spec.pct_w)
    if spec.alert_w > 0:
        # 行布局在 spacer 两侧各有 1 个固定 gap，表头采用相同几何
        x += spec.pct_w + spec.gap + spec.alert_gap + spec.gap
        rects["alert"] = (x, x + spec.alert_w)
        x = rects["alert"][1]
        for key, width in (("p5", spec.p5_w), ("p10", spec.p10_w), ("p20", spec.p20_w)):
            if width > 0:
                x += spec.gap
                rects[key] = (x, x + width)
                x += width
    return spec.name_w, rects


class WatchColumns(QObject):
    """自选列宽状态（固定规格，保留接口供旧代码调用）。"""

    changed = Signal()

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config

    def get(self, key: str) -> int:
        return COL_WIDTHS.get(key, 0)

    def widths(self) -> Dict[str, int]:
        return dict(COL_WIDTHS)

    def set(self, key: str, value, save: bool = True) -> int:
        return self.get(key)

    def reset(self) -> None:
        self.changed.emit()

    def save(self) -> None:
        pass


class ElidedLabel(QLabel):
    """单行省略标签：列宽固定，文字过长以 … 截断，绝不换行撑破行高。"""

    def __init__(self, text: str = "", color: str = "", parent=None):
        super().__init__(parent)
        self._full = text or ""
        self._color = color or tokens()["foreground"]
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setTextFormat(Qt.PlainText)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def setText(self, text: str) -> None:
        self._full = text or ""
        self.update()

    def text(self) -> str:
        return self._full

    def fullText(self) -> str:
        return self._full

    def setColor(self, color: str) -> None:
        self._color = color
        self.update()

    def color(self) -> str:
        return self._color

    def paintEvent(self, event):
        p = QPainter(self)
        p.setPen(QColor(self._color))
        p.setFont(self.font())
        fm = p.fontMetrics()
        txt = fm.elidedText(self._full, Qt.ElideRight, max(0, self.width() - 1))
        p.drawText(self.rect(), int(Qt.AlignLeft | Qt.AlignVCenter), txt)
        p.end()


class SectorThumb(QWidget):
    """板块缩略图：32×32 中性灰底标签（--card-raised + --border），不使用蓝底。"""

    def __init__(self, code: str = "", name: str = "", parent=None):
        super().__init__(parent)
        self._short, self._full = sector_of(code, name)
        self.setFixedSize(THUMB, THUMB)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_sector(self, code: str, name: str = "") -> None:
        short, full = sector_of(code, name)
        if short != self._short or full != self._full:
            self._short, self._full = short, full
            self.update()

    def sector(self) -> Tuple[str, str]:
        return self._short, self._full

    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0, 0, self.width(), self.height())
        # 中性标签：只由 card / foreground 混合，禁止行业蓝底
        p.setPen(QPen(QColor(t["border"]), 1))
        p.setBrush(QBrush(QColor(t["card_raised"])))
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS["sm"], RADIUS["sm"])
        p.setPen(QColor(t["muted_foreground"]))
        p.setFont(ui_font(8, bold=True))
        p.drawText(self.rect(), int(Qt.AlignCenter), self._short[:2])
        p.end()


class StockRow(QWidget):
    """单行自选股：固定高度；更新时仅改文字与颜色，不重排。"""

    def __init__(self, code: str, cols: Optional[WatchColumns] = None,
                 favorite: str = "", pinned: bool = False, parent=None):
        super().__init__(parent)
        self.code = code
        self.quote: Optional[Quote] = None
        self._t = tokens()
        self._fav = favorite or ""
        self._pinned = bool(pinned)
        self._selected = False
        self._tip = ""
        self.setFixedHeight(ROW_H)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self._spec = watch_spec(NAME_MIN + _fixed_part())
        lay = QHBoxLayout(self)
        lay.setContentsMargins(self._spec.margin_l, 0, self._spec.margin_r, 0)
        lay.setSpacing(self._spec.gap)
        self._lay = lay

        # 名称区：板块缩略图 + 名称（上）/ 代码（下）
        self._name_cell = QWidget(self)
        self._name_cell.setFixedWidth(self._spec.name_w)
        nl = QHBoxLayout(self._name_cell)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(SPACE["2"])
        self.thumb = SectorThumb(code, code, self._name_cell)
        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(0)
        self.lbl_name = ElidedLabel(code, self._t["foreground"], self._name_cell)
        self.lbl_name.setFont(ui_font(10, bold=False))
        self.lbl_name.setFixedHeight(20)
        self.lbl_code = QLabel(code)
        self.lbl_code.setFont(mono_font(8))
        self.lbl_code.setFixedHeight(16)
        self.lbl_code.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_code.setStyleSheet(f"color:{self._t['muted_foreground']};")
        text_box.addStretch(1)
        text_box.addWidget(self.lbl_name)
        text_box.addWidget(self.lbl_code)
        text_box.addStretch(1)
        nl.addWidget(self.thumb, 0)
        nl.addLayout(text_box, 1)

        self.lbl_price = PriceDisplay("--", size=11, bold=True, width=self._spec.price_w, parent=self)
        self.lbl_pct = PriceDisplay("--", size=10, bold=False, width=self._spec.pct_w, parent=self)
        self.lbl_alert = QLabel("")
        self.lbl_alert.setFont(mono_font(8))
        self.lbl_alert.setFixedWidth(self._spec.alert_w)
        self.lbl_alert.setAlignment(Qt.AlignCenter)
        self.lbl_alert.setStyleSheet(f"color:{self._t['muted_foreground']};")
        # “涨幅”与“预警”之间额外中文字符宽（表头列距同步）
        self._alert_gap = QWidget(self)
        self._alert_gap.setFixedWidth(self._spec.alert_gap)
        self._alert_gap.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        # 多日涨幅字号比现价/涨幅小一号，颜色用弱化色
        self.lbl_p5 = PriceDisplay("--", size=8, bold=False, width=self._spec.p5_w, parent=self)
        self.lbl_p10 = PriceDisplay("--", size=8, bold=False, width=self._spec.p10_w, parent=self)
        self.lbl_p20 = PriceDisplay("--", size=8, bold=False, width=self._spec.p20_w, parent=self)
        self._period = (None, None, None)
        for lbl in (self.lbl_p5, self.lbl_p10, self.lbl_p20):
            lbl.set_token_color(self._t["flat"])

        lay.addWidget(self._name_cell, 0)
        lay.addWidget(self.lbl_price, 0)
        lay.addWidget(self.lbl_pct, 0)
        lay.addWidget(self._alert_gap, 0)
        lay.addWidget(self.lbl_alert, 0)
        lay.addWidget(self.lbl_p5, 0)
        lay.addWidget(self.lbl_p10, 0)
        lay.addWidget(self.lbl_p20, 0)
        lay.addStretch(1)
        self.lbl_price.set_token_color(self._t["flat"])
        self.lbl_pct.set_token_color(self._t["flat"])
        for w in (self.lbl_name, self.lbl_code, self.lbl_price, self.lbl_pct, self.lbl_alert):
            try:
                w.setMouseTracking(True)
            except Exception:
                pass
        if cols is not None:
            self.set_widths(cols)
        # 所有子控件开启鼠标跟踪：hover 浮层依赖应用级 MouseMove/Enter 事件切换行
        self.setMouseTracking(True)
        for _w in self.findChildren(QWidget):
            try:
                _w.setMouseTracking(True)
            except Exception:
                pass

    # ---- 列宽（由 QuoteList 按视口宽度下发 WatchSpec） ----
    def apply_spec(self, spec: "WatchSpec") -> None:
        self._spec = spec
        if self._lay.contentsMargins().left() != spec.margin_l or \
                self._lay.contentsMargins().right() != spec.margin_r:
            self._lay.setContentsMargins(spec.margin_l, 0, spec.margin_r, 0)
        if self._lay.spacing() != spec.gap:
            self._lay.setSpacing(spec.gap)
        if self._name_cell.width() != spec.name_w or self._name_cell.maximumWidth() != spec.name_w:
            self._name_cell.setFixedWidth(spec.name_w)
        for lbl, w in ((self.lbl_price, spec.price_w), (self.lbl_pct, spec.pct_w)):
            if lbl.width() != w or lbl.maximumWidth() != w:
                lbl.setFixedWidth(w)
        if self._alert_gap.width() != spec.alert_gap:
            self._alert_gap.setFixedWidth(spec.alert_gap)
        if spec.alert_w > 0:
            if self.lbl_alert.width() != spec.alert_w or self.lbl_alert.maximumWidth() != spec.alert_w:
                self.lbl_alert.setFixedWidth(spec.alert_w)
            if self.lbl_alert.isHidden():
                self.lbl_alert.show()
        else:
            if not self.lbl_alert.isHidden():
                self.lbl_alert.hide()
            if self.lbl_alert.maximumWidth() != 0:
                self.lbl_alert.setFixedWidth(0)
        for lbl, w in ((self.lbl_p5, spec.p5_w), (self.lbl_p10, spec.p10_w),
                       (self.lbl_p20, spec.p20_w)):
            if lbl.maximumWidth() != w:
                lbl.setFixedWidth(w)
            lbl.setVisible(w > 0)

    def set_period(self, values) -> None:
        """更新 5/10/20 日涨幅显示（None / 数据不足显示 --）。"""
        vals = tuple(values) if values else (None, None, None)
        vals = tuple((float(v) if v is not None else None) for v in vals[:3])
        vals += (None,) * (3 - len(vals))
        self._period = vals
        # 次要列只在 >=500px 显示（38~44px），固定 2 位小数，不降级成整数
        for lbl, v in zip((self.lbl_p5, self.lbl_p10, self.lbl_p20), vals):
            if v is None:
                lbl.setText("--")
                lbl.set_token_color(self._t["flat"])
            else:
                lbl.setText(f"{'+' if v > 0 else ''}{v:.2f}")
                lbl.set_token_color(self._t["up"] if v > 0 else
                                    (self._t["down"] if v < 0 else self._t["flat"]))

    def set_widths(self, cols: WatchColumns) -> None:
        """兼容旧接口：列宽由当前 WatchSpec 决定。"""
        self.apply_spec(getattr(self, "_spec", None) or watch_spec(NAME_MIN + _fixed_part()))

    def set_name_width(self, width: int) -> None:
        w = max(C_NAME_MIN, min(NAME_MAX, int(width)))
        if self._name_cell.width() != w or self._name_cell.maximumWidth() != w:
            self._name_cell.setFixedWidth(w)

    def name_width(self) -> int:
        return self._name_cell.width()

    # ---- 选中 / hover ----
    def set_selected(self, on: bool) -> None:
        on = bool(on)
        if on != self._selected:
            self._selected = on
            self.update()

    def is_selected(self) -> bool:
        return self._selected

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        t = self._t
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self._selected:
            p.fillRect(self.rect(), QColor(t["selected"]))
            # 左侧 2px 强调条（低饱和 accent，非整行蓝底）
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(QColor(t["primary"])))
            p.drawRoundedRect(QRectF(0, 10, 2, max(8, self.height() - 20)), 1, 1)
        elif self.underMouse():
            p.fillRect(self.rect(), QColor(t["hover"] if "hover" in t else t["card_hover"]))
        # 仅弱横线，无竖线
        dv = QColor(t["foreground"])
        dv.setAlpha(14)
        p.setPen(QPen(dv, 1))
        ml = getattr(getattr(self, "_spec", None), "margin_l", MARGIN_L)
        p.drawLine(ml, self.height() - 1, self.width(), self.height() - 1)
        p.end()

    def set_favorite(self, color: str) -> None:
        self._fav = color or ""
        self._style_texts()

    def set_pinned_flag(self, pinned: bool) -> None:
        self._pinned = bool(pinned)
        self._refresh_name()

    def _display_name(self) -> str:
        q = self.quote
        base = (q.name if (q is not None and q.status == "ok" and q.name) else self.code)
        return ("★ " + base) if self._pinned else base

    def _refresh_name(self) -> None:
        self.lbl_name.setText(self._display_name())
        self.lbl_name.setToolTip(self.lbl_name.fullText() or self.code)

    def detail_lines(self) -> List[Tuple[str, str]]:
        """hover 浮层内容：[(文本, 语义)]；语义: title / muted / up / down / flat。"""
        t = self._t
        q = self.quote
        name = self.lbl_name.fullText() or self.code
        short, full = self.thumb.sector()
        rows: List[Tuple[str, str]] = [(name, "title"), (f"{self.code} · {full}", "muted")]
        if q is not None and q.status == "ok":
            color = "up" if q.change_pct > 0 else ("down" if q.change_pct < 0 else "flat")
            rows.append((f"现价 {q.price_text}   涨幅 {q.pct_text}", color))
        elif q is not None and q.message:
            rows.append((q.message, "muted"))
        else:
            rows.append(("等待行情…", "muted"))
        if any(v is not None for v in self._period):
            def fmt(v):
                return "--" if v is None else f"{v:+.2f}"
            rows.append((f"5/10/20日 {fmt(self._period[0])} / {fmt(self._period[1])} / {fmt(self._period[2])}", "muted"))
        extra = []
        if short:
            extra.append(f"板块 {short}")
        if self._pinned:
            extra.append("已置顶")
        if self._fav:
            extra.append("已收藏")
        if extra:
            rows.append((" · ".join(extra), "muted"))
        return rows

    def update_quote(self, q: Quote) -> None:
        self.quote = q
        self._refresh_name()
        self.lbl_code.setText(q.code or self.code)
        self.thumb.set_sector(q.code or self.code, q.name or "")
        if q.status == "ok":
            self.lbl_price.setText(q.price_text)
            self.lbl_pct.setText(q.pct_text)
        else:
            self.lbl_price.setText("--")
            self.lbl_pct.setText("--")
        self._style_texts()
        short, full = self.thumb.sector()
        tip = f"{self.lbl_name.fullText()}  {self.code}\n板块：{full}"
        if q.status == "ok":
            tip += f"\n现价 {q.price_text}   涨跌幅 {q.pct_text}"
        elif q.message:
            tip += f"\n{q.message}"
        if self._pinned:
            tip += "\n已置顶"
        if self._fav:
            tip += "\n已收藏（行颜色）"
        self._tip = tip

    def _style_texts(self) -> None:
        t = self._t
        q = self.quote
        ok = q is not None and q.status == "ok"
        # 收藏只给名称/代码/预警着色；现价与涨幅必须始终红涨绿跌
        if self._fav:
            self.lbl_name.setColor(self._fav)
            _set_color_css(self.lbl_code, self._fav)
            _set_color_css(self.lbl_alert, self._fav)
        else:
            self.lbl_name.setColor(t["foreground"] if ok else t["muted_foreground"])
            _set_color_css(self.lbl_code, t["muted_foreground"])
            _set_color_css(self.lbl_alert, t["muted_foreground"])
        if ok:
            color = t["up"] if q.change_pct > 0 else (t["down"] if q.change_pct < 0 else t["flat"])
            self.lbl_price.set_token_color(color)
            self.lbl_pct.set_token_color(color)
        else:
            self.lbl_price.set_token_color(t["flat"])
            self.lbl_pct.set_token_color(t["flat"])


class StockHoverCard(QFrame):
    """自选股 hover 浮层（--popover / --border / --radius-md）：自动左右翻转，
    纵向不低于第一行底部，避免盖住表头与第一行。"""

    CARD_W = 248

    def __init__(self, parent=None):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint)
        self.setObjectName("popoverCard")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        # 浮层必须有不透明底板：去掉 TranslucentBackground，改由 paintEvent 实底绘制
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self._t = tokens()
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(SPACE["3"], SPACE["3"], SPACE["3"], SPACE["3"])
        self._lay.setSpacing(SPACE["1"])
        self._labels: List[QLabel] = []
        self._rows_sig = None
        self._flipped = False
        try:
            eff = QGraphicsDropShadowEffect(self)
            eff.setBlurRadius(24)
            eff.setOffset(0, 8)
            sc = QColor(tokens()["background"])
            sc.setAlpha(140)
            eff.setColor(sc)
            self.setGraphicsEffect(eff)
        except Exception:
            pass
        # 淡入淡出（窗口透明度动画，不改变不透明底板本身）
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
        # 悬停期间每 80ms / 每次行情刷新都会调用 show_for；已显示时不得重启动画，否则会闪烁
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
        # 兜底强制隐藏：某些 Windows ToolTip 窗口在动画末帧不触发 finished
        QTimer.singleShot(self._anim.duration() + 60,
                          lambda t=token: (setattr(self, "_fading_out", False), self.hide())
                          if self._fade_token == t else None)

    def apply_global_opacity(self, value: float) -> None:
        """全局透明度变化时同步已显示浮层；淡出中/动画中不打断。"""
        if self.isVisible() and not getattr(self, "_fading_out", False):
            if self._anim.state() != QPropertyAnimation.Running:
                self.setWindowOpacity(value)

    def paintEvent(self, event) -> None:
        """不透明磨砂底板 + 弱描边（不依赖 QSS 背景，避免 ToolTip 窗口被系统透明化）。"""
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(1, 1, -1, -1)
        radius = RADIUS["md"]
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(t["surface_2"])))
        p.drawRoundedRect(rect, radius, radius)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(t["border_rgba_strong"]), 1))
        p.drawRoundedRect(rect, radius, radius)
        p.end()

    def _bind(self, row: StockRow, gp: Optional[QPoint] = None) -> None:
        t = tokens()
        self._t = t
        lines = row.detail_lines()
        sig = tuple(lines)
        if sig != self._rows_sig:
            self._rows_sig = sig
            for lbl in self._labels:
                lbl.deleteLater()
            self._labels = []
            for text, kind in lines:
                lbl = QLabel(text)
                lbl.setTextFormat(Qt.PlainText)
                lbl.setWordWrap(kind != "title" and len(text) > 26)
                if kind == "title":
                    lbl.setFont(ui_font(10, bold=True))
                    lbl.setStyleSheet(f"color:{t['foreground']};")
                elif kind == "muted":
                    lbl.setFont(ui_font(9))
                    lbl.setStyleSheet(f"color:{t['muted_foreground']};")
                elif kind == "up":
                    lbl.setFont(mono_font(10, bold=True))
                    lbl.setStyleSheet(f"color:{t['up']};")
                elif kind == "down":
                    lbl.setFont(mono_font(10, bold=True))
                    lbl.setStyleSheet(f"color:{t['down']};")
                else:
                    lbl.setFont(mono_font(10, bold=True))
                    lbl.setStyleSheet(f"color:{t['flat']};")
                self._lay.addWidget(lbl)
                self._labels.append(lbl)
            self.setFixedWidth(self.CARD_W)
            self.adjustSize()
        self._place(gp if gp is not None else QCursor.pos())

    def show_for(self, row: StockRow, gp: Optional[QPoint] = None) -> None:
        self._bind(row, gp)
        self.fade_in()

    def rebind(self, row: StockRow, gp: Optional[QPoint] = None) -> None:
        """行间移动时立即换内容，不重启动画（避免闪一下）。"""
        self._bind(row, gp)
        if not self.isVisible():
            self.fade_in()

    def place_at(self, gp: QPoint) -> None:
        """鼠标在行内移动时实时跟随（不重建内容、不重置显隐）。"""
        self._place(gp)

    def _place(self, gp: QPoint) -> None:
        """浮层跟随鼠标停留位置：默认右下偏移 14px，贴边时左右/上下翻转。"""
        card_w, card_h = self.width(), self.height()
        off = 14
        edge = 8
        try:
            screen = QApplication.screenAt(gp) or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
        except Exception:
            avail = None
        if avail is None:
            # 兜底：不超出窗口所在屏幕的可用区域
            win = self.window()
            avail = win.screen().availableGeometry() if win is not None and win.screen() is not None else None
        if avail is None:
            x, y = gp.x() + off, gp.y() + off
            self.move(int(x), int(y))
            return
        x, y = gp.x() + off, gp.y() + off
        if x + card_w > avail.right() - edge:
            x = gp.x() - card_w - off
            self._flipped = True
        else:
            self._flipped = False
        if y + card_h > avail.bottom() - edge:
            y = gp.y() - card_h - off
        x = max(avail.left() + edge, min(x, avail.right() - card_w - edge))
        y = max(avail.top() + edge, min(y, avail.bottom() - card_h - edge))
        self.move(int(x), int(y))

    def flipped(self) -> bool:
        return self._flipped


class _WatchHover(QObject):
    """基于光标轮询的悬浮卡状态机：光标静止满 500ms 且命中自选行才显示。

    不再依赖各控件的 Enter/MouseMove 合成事件——那些事件在行情刷新、浮层显隐、
    子控件重建时会重复触发，导致计时不断重置或提前显示。
    """

    DELAY_MS = 500
    POLL_MS = 40

    def __init__(self, qlist: "QuoteList"):
        super().__init__(qlist)
        self.qlist = qlist
        self.card = StockHoverCard(qlist)
        self._row: Optional[StockRow] = None
        self._cursor_gp: Optional[QPoint] = None
        self._last_gp: Optional[QPoint] = None
        self._still_since = time.monotonic()
        self._menu_suppressed = False
        # 统一轮询：只看真实光标位置，不受合成 hover 事件影响
        self._poll = QTimer(self)
        self._poll.setInterval(self.POLL_MS)
        self._poll.timeout.connect(self._poll_tick)
        self._poll.start()
        # 事件过滤器只处理“右键菜单冻结 / 点击滚动立即收起”
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._installed_app = app

    def _row_at(self, gp) -> Optional[StockRow]:
        """按列表视口的 indexAt 命中当前光标所在行。"""
        try:
            vp = self.qlist.viewport()
            p = vp.mapFromGlobal(gp)
            if vp.rect().contains(p):
                idx = self.qlist.indexAt(p)
                if idx.isValid():
                    item = self.qlist.item(idx.row())
                    w = self.qlist.itemWidget(item) if item is not None else None
                    if isinstance(w, StockRow) and w.window() is self.qlist.window():
                        return w
                    return None
        except Exception:
            pass
        return None

    def _row_from_obj(self, obj) -> Optional[StockRow]:
        w = obj if isinstance(obj, QWidget) else None
        while w is not None:
            if isinstance(w, StockRow) and w.window() is self.qlist.window():
                return w
            w = w.parentWidget()
        return None

    @staticmethod
    def _gp(event):
        try:
            return event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        except Exception:
            return QCursor.pos()

    def _arm_timer(self, gp: Optional[QPoint] = None) -> None:
        """兼容旧调用：把“静止起点”重置为现在。"""
        if gp is not None:
            self._cursor_gp = gp
            self._last_gp = gp
        else:
            self._last_gp = QCursor.pos()
        self._still_since = time.monotonic()

    def _set_row(self, row: Optional[StockRow]) -> None:
        if row is self._row:
            return
        self._row = row
        self._still_since = time.monotonic()
        if row is None:
            self.hide_card()
            return
        if self.card.isVisible():
            self.card.rebind(row, self._cursor_gp or QCursor.pos())

    def _poll_tick(self) -> None:
        if self._menu_suppressed or not self.qlist.isVisible():
            return
        # 主窗被其他软件/二级弹窗覆盖或失活时，绝不再显示一级悬浮文字
        win = self.qlist.window()
        try:
            if not win.isVisible() or not win.isActiveWindow():
                if self.card.isVisible():
                    self.hide_card()
                return
        except Exception:
            pass
        gp = QCursor.pos()
        row = self._row_at(gp)
        # 光标位置变化即重置静止计时；已显示时只跟随，不重启
        if gp != self._last_gp:
            self._last_gp = gp
            self._still_since = time.monotonic()
            if self.card.isVisible():
                self.card.place_at(gp)
        self._cursor_gp = gp
        if row is not self._row:
            # 切换目标股票：立即收起并重新计算 500ms 静止时间
            self.hide_card()
            self._row = row
            self._cursor_gp = gp
            self._still_since = time.monotonic()
        if row is None:
            if self.card.isVisible():
                self.hide_card()
            return
        if self.card.isVisible():
            return
        if (time.monotonic() - self._still_since) * 1000.0 >= self.DELAY_MS:
            self._show()

    def eventFilter(self, obj, event):
        try:
            if not isinstance(obj, QWidget):
                return False
            et = event.type()
            if obj.window() is not self.qlist.window():
                return False
        except Exception:
            return False
        if et in (QEvent.MouseButtonPress, QEvent.Wheel):
            self.hide_card()
        elif et == QEvent.WindowDeactivate:
            self.hide_card()
        return False

    def suppress_for_menu(self) -> None:
        self._menu_suppressed = True
        self.hide_card()

    def resume_after_menu(self) -> None:
        self._menu_suppressed = False
        self._still_since = time.monotonic()

    def _show(self) -> None:
        if self._menu_suppressed:
            return
        gp = QCursor.pos()
        actual = self._row_at(gp) if self.qlist.isVisible() else None
        if actual is None:
            self.hide_card()
            return
        if actual is not self._row:
            self._set_row(actual)
            return
        try:
            if not actual.isVisible():
                return
            self._cursor_gp = gp
            self.card.show_for(actual, gp)
        except Exception:
            pass

    def hovered_code(self) -> Optional[str]:
        return self._row.code if self._row is not None else None

    def show_for_current(self) -> None:
        row = self._row
        if row is None:
            return
        try:
            if self.card.isVisible():
                gp = self._cursor_gp if self._cursor_gp is not None else QCursor.pos()
                self.card.show_for(row, gp)
        except Exception:
            pass

    def hide_card(self) -> None:
        self._row = None
        self._cursor_gp = None
        self._last_gp = None
        self._still_since = time.monotonic()
        self.card.fade_out()


class WatchHeader(QFrame):
    """自选表头（固定列宽）：点击「涨幅」切换排序；随列表横向滚动同步偏移。"""

    sort_requested = Signal(str)
    SORT_KEYS = ("pct", "p5", "p10", "p20")

    def __init__(self, cols: WatchColumns, parent=None):
        super().__init__(parent)
        self.cols = cols
        self.sort_key = "pct"
        self.sort_mode = ""
        self._scroll = 0
        self._view_w = 0            # 列表视口实际宽度（由 QuoteList 同步，含真实滚动条宽度）
        self._t = tokens()
        self.setObjectName("panelHeader")
        self.setFixedHeight(28)
        self.setToolTip("点击涨幅 / 5日 / 10日 / 20日列标题排序；5/10/20日涨幅基于日K收盘价")
        self.setMouseTracking(True)
        self.setCursor(Qt.ArrowCursor)
        self.cols.changed.connect(self.update)

    # ---- 布局计算 ----
    def _avail(self) -> int:
        if self._view_w > 0:
            return max(0, int(self._view_w))
        return max(0, self.width() - SCROLLBAR_W)

    def set_view_width(self, w: int) -> None:
        w = int(w or 0)
        if w != self._view_w:
            self._view_w = w
            self.update()

    def _cols_layout(self) -> Tuple[int, Dict[str, Tuple[int, int]]]:
        return column_rects(self._avail(), self._scroll)

    def _hit(self, x: int) -> Optional[str]:
        _name_w, rects = self._cols_layout()
        for key, (x0, x1) in rects.items():
            if x0 <= x <= x1:
                return key
        return None

    def set_scroll_offset(self, x: int) -> None:
        x = int(x or 0)
        if x != self._scroll:
            self._scroll = x
            self.update()

    def set_sort_mode(self, key: str, mode: Optional[str] = None) -> None:
        """兼容旧接口 set_sort_mode('desc')：未传 key 时沿用当前排序列。"""
        if mode is None:
            mode, key = key, getattr(self, "sort_key", "pct")
        self.sort_key = str(key or "pct")
        self.sort_mode = str(mode or "")
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update()

    # ---- 绘制 ----
    def paintEvent(self, event):
        super().paintEvent(event)
        t = tokens()
        self._t = t
        p = QPainter(self)
        p.setClipRect(self.rect())
        _name_w, rects = self._cols_layout()
        for key, (x0, x1) in rects.items():
            if key == "name":
                text = COL_LABELS["name"]
                align = int(Qt.AlignLeft | Qt.AlignVCenter)
                font = ui_font(9)
            elif key in self.SORT_KEYS:
                active = key == self.sort_key and bool(self.sort_mode)
                arrow = ("▼" if self.sort_mode == "desc" else "▲") if active else ""
                text = COL_LABELS.get(key, key) + arrow
                align = int(Qt.AlignRight | Qt.AlignVCenter)
                font = ui_font(9, bold=active)
            elif key == "alert":
                text = COL_LABELS["alert"]
                align = int(Qt.AlignCenter | Qt.AlignVCenter)
                font = ui_font(9)
            else:
                text = COL_LABELS.get(key, key)
                align = int(Qt.AlignRight | Qt.AlignVCenter)
                font = ui_font(9)
            p.setFont(font)
            p.setPen(QColor(t["primary"] if (key == self.sort_key and self.sort_mode) else t["muted_foreground"]))
            rect = self.rect()
            rect.setLeft(max(0, int(x0)))
            rect.setWidth(max(1, int(x1 - x0)))
            p.drawText(rect, align, text)
        p.end()

    # ---- 交互：仅点击涨跌幅排序，不再拖拽改列宽 ----
    def _pos(self, event):
        return event.position().toPoint() if hasattr(event, "position") else event.pos()

    def mouseMoveEvent(self, event):
        pos = self._pos(event)
        self.setCursor(Qt.PointingHandCursor if self._hit(pos.x()) in self.SORT_KEYS else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = self._pos(event)
            key = self._hit(pos.x())
            if key in self.SORT_KEYS:
                self.sort_requested.emit(key)
                return
        super().mouseReleaseEvent(event)


def watch_header(cols: WatchColumns | None = None, config: Config | None = None) -> WatchHeader:
    """兼容旧接口：返回固定列宽、可点击排序的自选表头。"""
    if cols is None:
        if config is None:
            raise ValueError("watch_header 需要 cols 或 config")
        cols = WatchColumns(config)
    return WatchHeader(cols)


class QuoteList(QListWidget):
    sort_changed = Signal(str, str)
    groups_changed = Signal()

    def __init__(self, config: Config, cols: Optional[WatchColumns] = None, parent=None):
        super().__init__(parent)
        self.config = config
        self.cols = cols or WatchColumns(config)
        self.cols.changed.connect(self._apply_cols)
        self._last_quotes: Dict[str, Quote] = {}
        self._active_group = str(self.config.watch_groups().get("active") or Config.GROUP_ALL)
        self._header: Optional[WatchHeader] = None
        self.sort_key: str = "pct"
        self.sort_mode: str = ""
        self._period_changes: Dict[str, tuple] = {}
        self._in_layout = False
        self._last_name_w = -1
        self.setObjectName("quoteList")
        self.setSelectionMode(QListWidget.ExtendedSelection)  # 支持 Ctrl/Shift 多选批量删除
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setFrameShape(QFrame.NoFrame)
        self.setMouseTracking(True)
        self.itemClicked.connect(self._on_click)
        self.currentRowChanged.connect(self._on_current_changed)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_menu)
        self._hover = _WatchHover(self)
        self.verticalScrollBar().valueChanged.connect(lambda _v: self._hover.hide_card())
        # 长按 260ms 拖动排序（应用级过滤，避免子控件吞掉事件）
        self._drag_code: Optional[str] = None
        self._drag_press_gp: Optional[QPoint] = None
        self._dragging = False
        self._drag_target = -1
        self._drag_just_ended = False
        self._drag_timer = QTimer(self)
        self._drag_timer.setSingleShot(True)
        self._drag_timer.setInterval(260)
        self._drag_timer.timeout.connect(self._begin_drag)
        # 拖动动画：行浮起放大 + 实时落点
        self._drag_pixmap: Optional[QPixmap] = None
        self._drag_row_widget = None
        self._drag_press_offset = QPointF()
        self._drag_cursor_local = QPointF()
        self._drag_ghost_local = QPointF()
        self._drag_scale = 1.0
        self._drag_line_y = -1.0
        self._drag_widgets: dict = {}
        self._drag_offsets: dict = {}
        self._drag_src_index = -1
        self._drag_alpha = 0.0
        self._drag_last_tick = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.PreciseTimer)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick_drag_anim)
        self.verticalScrollBar().valueChanged.connect(self._on_drag_scroll)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    # ---- 表头同步 / 布局 ----
    def attach_header(self, header: WatchHeader) -> None:
        self._header = header
        self.horizontalScrollBar().valueChanged.connect(header.set_scroll_offset)
        self._apply_layout()

    def _apply_layout(self) -> None:
        if self._in_layout:
            return
        self._in_layout = True
        try:
            avail = max(1, self.viewport().width())
            spec = watch_spec(avail)
            content_w = max(avail, spec.total)
            for i in range(self.count()):
                it = self.item(i)
                hint = it.sizeHint()
                if hint.width() != content_w:
                    it.setSizeHint(QSize(content_w, ROW_H))
                w = self.itemWidget(it)
                if isinstance(w, StockRow):
                    w.apply_spec(spec)
            self._last_name_w = spec.name_w
            if self._header is not None:
                self._header.set_view_width(avail)
                self._header.set_scroll_offset(self.horizontalScrollBar().value())
                self._header.update()
        finally:
            self._in_layout = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_layout()

    def horizontal_scroll_needed(self) -> bool:
        return self.horizontalScrollBar().maximum() > 0

    def _on_current_changed(self, row: int) -> None:
        for i in range(self.count()):
            it = self.item(i)
            w = self.itemWidget(it)
            if isinstance(w, StockRow):
                w.set_selected(i == row)

    def _sync_selection(self) -> None:
        self._on_current_changed(self.currentRow())

    # ---- 展示顺序：置顶优先 + 可按涨幅/近5/10/20日排序 ----
    def _sort_value(self, code: str):
        if self.sort_key == "pct":
            qt = self._last_quotes.get(code)
            if qt is not None and qt.status == "ok":
                try:
                    return float(qt.change_pct)
                except (TypeError, ValueError):
                    return None
            return None
        idx = {"p5": 0, "p10": 1, "p20": 2}.get(self.sort_key)
        if idx is None:
            return None
        vals = self._period_changes.get(code) or ()
        if idx < len(vals) and vals[idx] is not None:
            try:
                return float(vals[idx])
            except (TypeError, ValueError):
                return None
        return None

    def _ordered_codes(self) -> List[str]:
        wl = self.config.watchlist()
        # 按当前分组过滤（所有分组统一用成员表，互不影响）
        allowed = set(self.config.group_codes(self._active_group))
        wl = [c for c in wl if c in allowed]
        pins = self.config.pinned()
        pinned = [c for c in pins if c in wl]
        rest = [c for c in wl if c not in set(pinned)]
        if not self.sort_mode:
            return pinned + rest
        desc = self.sort_mode == "desc"

        def sort_group(items: List[str]) -> List[str]:
            valid = [c for c in items if self._sort_value(c) is not None]
            missing = [c for c in items if self._sort_value(c) is None]
            valid.sort(key=self._sort_value, reverse=desc)
            return valid + missing

        return sort_group(pinned) + sort_group(rest)

    def cycle_sort(self, key: str = "pct") -> None:
        key = str(key or "pct")
        if key not in WatchHeader.SORT_KEYS:
            key = "pct"
        if key != self.sort_key:
            self.sort_key = key
            self.sort_mode = "desc"
        else:
            self.sort_mode = {"": "desc", "desc": "asc", "asc": ""}[self.sort_mode]
        self.sort_changed.emit(self.sort_key, self.sort_mode)
        self.rebuild()

    def set_sort_mode(self, key: str, mode: Optional[str] = None) -> None:
        """兼容旧接口 set_sort_mode('desc')。"""
        if mode is None:
            mode, key = key, self.sort_key
        key = str(key or "pct")
        mode = str(mode or "")
        if mode not in ("", "desc", "asc"):
            mode = ""
        if key != self.sort_key or mode != self.sort_mode:
            self.sort_key, self.sort_mode = key, mode
            self.sort_changed.emit(self.sort_key, self.sort_mode)
            self.rebuild()

    def set_period_changes(self, data: dict) -> None:
        """后台日K计算出的 5/10/20 日涨幅，更新显示并按当前排序列重排。"""
        self._period_changes.update(dict(data or {}))
        for i in range(self.count()):
            it = self.item(i)
            code = it.data(Qt.UserRole)
            w = self.itemWidget(it)
            if isinstance(w, StockRow):
                w.set_period(self._period_changes.get(code))
        # 排序顺序仅在用户点击表头/切分组时刷新；行情 tick 不做行控件重排，
        # 避免高频 takeItem/insertItem 造成 Qt 视图对象生命周期竞态与滚动跳动。

    def set_active_group(self, gid: str) -> None:
        """切换当前展示分组（只重建列表，不改行情/列宽/排序）。"""
        gid = str(gid or self.config.GROUP_ALL)
        if gid not in self.config.group_ids():
            gid = self.config.GROUP_ALL
        if gid == self._active_group:
            return
        self._active_group = gid
        self.rebuild()

    def active_group(self) -> str:
        return self._active_group

    def _apply_cols(self) -> None:
        self._apply_layout()

    def _refresh_visible_card(self) -> None:
        try:
            if self._hover is not None:
                self._hover.show_for_current()
        except Exception:
            pass

    def hideEvent(self, event):
        try:
            self._hover.hide_card()
        except Exception:
            pass
        super().hideEvent(event)

    def rebuild(self) -> None:
        try:
            self._hover.hide_card()
        except Exception:
            pass
        try:
            self._abort_drag()
        except Exception:
            pass
        t = tokens()
        cur_code = self.current_code()
        bar = self.verticalScrollBar()
        scroll = bar.value()
        self.clear()
        self.blockSignals(True)
        try:
            init_w = max(self.viewport().width(), min_content_width())
            for code in self._ordered_codes():
                item = QListWidgetItem()
                item.setSizeHint(QSize(init_w, ROW_H))
                item.setData(Qt.UserRole, code)
                self.addItem(item)
                fav_tok = self._fav_color_for(code)
                w = StockRow(code, self.cols, fav_tok, code in set(self.config.pinned()), self)
                w._t = t
                self.setItemWidget(item, w)
                w.set_period(self._period_changes.get(code))
                q = self._last_quotes.get(code)
                if q is not None:
                    w.update_quote(q)
                    self._mark_alert(code, w, q)
        finally:
            self.blockSignals(False)
        self._apply_layout()
        if cur_code:
            for i in range(self.count()):
                it = self.item(i)
                if it.data(Qt.UserRole) == cur_code:
                    self.setCurrentItem(it)   # 仅恢复选中，不 scrollToItem 跳回顶部
                    break
        self._sync_selection()
        bar.setValue(min(scroll, bar.maximum()))

    def select_code(self, code: str) -> None:
        for i in range(self.count()):
            it = self.item(i)
            if it.data(Qt.UserRole) == code:
                self.setCurrentItem(it)
                self.scrollToItem(it)
                self._sync_selection()
                return

    def current_code(self) -> Optional[str]:
        """当前选中股票（selectedStock），与 hover 行状态完全分离。"""
        it = self.currentItem()
        return it.data(Qt.UserRole) if it else None

    def selected_code(self) -> Optional[str]:
        return self.current_code()

    def hovered_code(self) -> Optional[str]:
        """当前鼠标 hover 行（hoveredStock），浮层只读该值。"""
        try:
            return self._hover.hovered_code()
        except Exception:
            return None

    def _current_order(self) -> List[str]:
        return [self.item(i).data(Qt.UserRole) for i in range(self.count())]

    def update_quotes(self, quotes: Dict[str, Quote]) -> None:
        # 行情 tick 只更新单元格文本/颜色，不做任何行控件增删重排：
        # 排序在点击表头/切换分组时生成快照，避免滚动跳回顶部与 Qt 视图对象竞态。
        self._last_quotes.update(quotes)
        for i in range(self.count()):
            it = self.item(i)
            code = it.data(Qt.UserRole)
            q = quotes.get(code)
            if q is None:
                continue
            w = self.itemWidget(it)
            if isinstance(w, StockRow):
                w.update_quote(q)
                self._mark_alert(code, w, q)
        self._refresh_visible_card()

    def _mark_alert(self, code: str, w: StockRow, q: Quote) -> None:
        t = w._t
        raw = self.config.get("alerts", {}) or {}
        cfg = raw.get(code) if isinstance(raw, dict) else None
        color = w._fav or t["muted_foreground"]
        if not isinstance(cfg, dict) or not cfg.get("enabled", True):
            w.lbl_alert.setText(cfg.get("disabled_mark", "") if isinstance(cfg, dict) else "")
            w.lbl_alert.setToolTip("")
            _set_color_css(w.lbl_alert, color)
            return
        tags = []
        tip_parts = []
        up, down = cfg.get("up"), cfg.get("down")
        if up is not None:
            tags.append("▲")
            tip_parts.append(f"上涨 {float(up):+g}%")
        if down is not None:
            tags.append("▼")
            tip_parts.append(f"下跌 {float(down):+g}%")
        if cfg.get("algo_alert", True):
            tags.append("A")
            tip_parts.append("算法买卖点提醒")
        w.lbl_alert.setText("".join(tags))
        _set_color_css(w.lbl_alert, color)
        w.lbl_alert.setToolTip(("预警：" + " · ".join(tip_parts)) if tip_parts else "")

    def _repaint_alerts(self) -> None:
        for i in range(self.count()):
            it = self.item(i)
            w = self.itemWidget(it)
            if isinstance(w, StockRow) and w.quote is not None:
                self._mark_alert(it.data(Qt.UserRole), w, w.quote)

    def _fav_color_for(self, code: str) -> str:
        """收藏颜色只在普通/自定义分组显示，持仓分组保持默认文字色。"""
        if self._active_group == Config.GROUP_HOLDING:
            return ""
        t = tokens()
        fav_name = self.config.favorite(code)
        return t.get(f"fav_{fav_name}", "") if fav_name else ""

    def _apply_favorite_to_rows(self, code: str) -> None:
        t = tokens()
        fav_tok = self._fav_color_for(code)
        for i in range(self.count()):
            it = self.item(i)
            if it.data(Qt.UserRole) != code:
                continue
            w = self.itemWidget(it)
            if isinstance(w, StockRow):
                w.set_favorite(fav_tok)
                if w.quote is not None:
                    self._mark_alert(code, w, w.quote)
                else:
                    _set_color_css(w.lbl_alert, fav_tok or t["muted_foreground"])

    # ---------- 长按拖动排序 ----------
    @staticmethod
    def _ev_gp(event):
        try:
            return event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        except Exception:
            return QCursor.pos()

    def _code_at_gp(self, gp) -> Optional[str]:
        try:
            vp = self.viewport()
            if not vp.isVisible():
                return None
            p = vp.mapFromGlobal(gp)
            if not vp.rect().contains(p):
                return None
            idx = self.indexAt(p)
            if idx.isValid():
                it = self.item(idx.row())
                return it.data(Qt.UserRole) if it is not None else None
        except Exception:
            pass
        return None

    def _clear_drag_state(self) -> None:
        self._drag_press_gp = None
        self._drag_code = None
        if not self._dragging:
            self._drag_target = -1

    def _abort_drag(self) -> None:
        """外部重建列表时中止拖动，避免引用已销毁的行控件。"""
        if not getattr(self, "_dragging", False):
            return
        self._dragging = False
        self._drag_target = -1
        self._drag_src_index = -1
        self._drag_widgets = {}
        self._drag_offsets = {}
        self._drag_row_widget = None
        self._drag_pixmap = None
        self._drag_line_y = -1.0
        self._drag_alpha = 0.0
        try:
            self._anim_timer.stop()
            self._hover.hide_card()
            self.viewport().unsetCursor()
        except Exception:
            pass
        self._clear_drag_state()

    def eventFilter(self, obj, event):
        try:
            if isinstance(obj, QWidget) and obj.window() is self.window():
                et = event.type()
                if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                    gp = self._ev_gp(event)
                    if self._code_at_gp(gp) and not self.sort_mode:
                        self._drag_press_gp = gp
                        self._drag_code = self._code_at_gp(gp)
                        self._drag_timer.start()
                    else:
                        self._clear_drag_state()
                elif et == QEvent.MouseMove:
                    if self._dragging:
                        self._drag_to(self._ev_gp(event))
                        return True
                    if self._drag_press_gp is not None and self._drag_timer.isActive():
                        gp = self._ev_gp(event)
                        if (gp - self._drag_press_gp).manhattanLength() > 10:
                            self._drag_timer.stop()
                            self._clear_drag_state()
                elif et == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                    if self._dragging:
                        self._drag_timer.stop()
                        self._end_drag()
                        return True
                    self._drag_timer.stop()
                    self._clear_drag_state()
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def _begin_drag(self) -> None:
        if not self._drag_code or not (QApplication.mouseButtons() & Qt.LeftButton):
            self._clear_drag_state()
            return
        order = self._current_order()
        if self._drag_code not in order:
            self._clear_drag_state()
            return
        self._dragging = True
        src_i = order.index(self._drag_code)
        self._drag_src_index = src_i
        self._drag_target = src_i
        self._drag_widgets = {}
        self._drag_offsets = {}
        self._drag_row_widget = None
        self._drag_pixmap = None
        self._drag_line_y = -1.0
        self._drag_alpha = 0.0
        self._drag_scale = 0.95
        self._drag_last_tick = time.monotonic()
        self.viewport().setCursor(Qt.ClosedHandCursor)
        try:
            self._hover.hide_card()
        except Exception:
            pass
        try:
            vp = self.viewport()
            press_local = QPointF(vp.mapFromGlobal(self._drag_press_gp or QCursor.pos()))
            self._drag_cursor_local = press_local
            for i in range(self.count()):
                it = self.item(i)
                code = it.data(Qt.UserRole)
                w = self.itemWidget(it)
                if isinstance(w, StockRow):
                    self._drag_widgets[code] = (i, w)
                    self._drag_offsets[code] = 0.0
            entry = self._drag_widgets.get(self._drag_code)
            if entry is not None:
                _, row_w = entry
                self._drag_row_widget = row_w
                self._drag_pixmap = row_w.grab()
                # 原行压暗作为占位：不再挂 QGraphicsOpacityEffect（每帧离屏合成会明显卡顿），
                # 改由 paintEvent 画半透明遮罩，成本极低。
                r = self.visualItemRect(self.item(entry[0]))
                self._drag_press_offset = press_local - QPointF(r.topLeft())
                self._drag_ghost_local = QPointF(r.topLeft())
                self._drag_line_y = float(r.top())
        except Exception:
            self._drag_pixmap = None
        self._anim_timer.start()
        self.viewport().update()

    def _ghost_rect(self) -> QRectF:
        pm = self._drag_pixmap
        if pm is None or pm.isNull():
            return QRectF()
        w = float(pm.width())
        h = float(pm.height())
        sc = float(self._drag_scale)
        dw, dh = w * sc, h * sc
        cx = self._drag_ghost_local.x() + w / 2.0
        cy = self._drag_ghost_local.y() + h / 2.0
        return QRectF(cx - dw / 2.0, cy - dh / 2.0, dw, dh)

    def _drag_desired_offsets(self) -> dict:
        """让位目标偏移：拖动行越过哪些行，那些行就平滑让出 ROW_H 的空间。"""
        out = {code: 0.0 for code in self._drag_offsets}
        src_i = int(getattr(self, "_drag_src_index", -1))
        t = int(self._drag_target)
        if src_i < 0 or t == src_i:
            return out
        ordered = self._current_order()
        if t > src_i:
            for i in range(src_i + 1, min(t + 1, len(ordered))):
                if ordered[i] in out:
                    out[ordered[i]] = float(-ROW_H)
        elif t < src_i:
            for i in range(max(0, t), src_i):
                if ordered[i] in out:
                    out[ordered[i]] = float(ROW_H)
        return out

    def _apply_drag_positions(self, dt: float) -> bool:
        """按目标偏移平滑移动其它行（让位动画），返回是否发生了位移/数值变化。"""
        moved_any = False
        desired = self._drag_desired_offsets()
        k = 1.0 - math.exp(-max(0.001, dt) * 24.0)
        for code, pair in list(self._drag_widgets.items()):
            try:
                i, w = pair
            except Exception:
                continue
            if i < 0 or i >= self.count():
                continue
            cur = float(self._drag_offsets.get(code, 0.0))
            tgt = float(desired.get(code, 0.0))
            if abs(cur - tgt) > 0.25:
                cur += (tgt - cur) * k
                moved_any = True
            elif cur != tgt:
                cur = tgt
                moved_any = True
            self._drag_offsets[code] = cur
            try:
                r = self.visualItemRect(self.item(i))
                if r.isNull():
                    continue
                nx = int(r.left())
                ny = int(round(r.top() + cur))
                if w.x() != nx or w.y() != ny:
                    w.move(nx, ny)
                    moved_any = True
            except Exception:
                pass
        return moved_any

    def _on_drag_scroll(self, _value=None) -> None:
        # 滚动会让列表重新布局行控件：立刻按新基准位置重贴让位偏移，避免动画跳回
        if not getattr(self, "_dragging", False):
            return
        try:
            self._apply_drag_positions(0.0001)
            self.viewport().update()
        except Exception:
            pass

    def _tick_drag_anim(self) -> None:
        if not self._dragging:
            self._anim_timer.stop()
            return
        try:
            # 鼠标在窗口外松开时也要可靠结束拖动
            if not (QApplication.mouseButtons() & Qt.LeftButton):
                self._end_drag()
                return
            now = time.monotonic()
            dt = now - float(self._drag_last_tick or now)
            self._drag_last_tick = now
            dt = max(0.004, min(0.05, dt))
            # 以真实光标位置驱动跟随与落点，避免鼠标事件稀疏导致掉帧
            gp_now = QCursor.pos()
            self._drag_cursor_local = QPointF(self.viewport().mapFromGlobal(gp_now))
            self._drag_to(gp_now)
            old_rect = self._ghost_rect()
            target = self._drag_cursor_local - self._drag_press_offset
            k1 = 1.0 - math.exp(-dt * 30.0)
            self._drag_ghost_local += (target - self._drag_ghost_local) * k1
            k2 = 1.0 - math.exp(-dt * 15.0)
            self._drag_scale += (1.05 - self._drag_scale) * k2
            self._drag_alpha = min(1.0, float(self._drag_alpha) + dt * 9.0)
            rows_moved = self._apply_drag_positions(dt)
            # 插入指示线跟随让位后的真实行位置
            if 0 <= self._drag_target < self.count():
                t = self._drag_target
                src_i = self._drag_src_index
                r = self.visualItemRect(self.item(t))
                if not r.isNull():
                    off = float(self._drag_offsets.get(self.item(t).data(Qt.UserRole), 0.0))
                    if t > src_i:
                        ly = float(r.bottom() + 1) + off
                    elif t < src_i:
                        ly = float(r.top()) + off
                    else:
                        ly = float(r.top())
                    if self._drag_line_y < 0:
                        self._drag_line_y = ly
                    else:
                        self._drag_line_y += (ly - self._drag_line_y) * (1.0 - math.exp(-dt * 26.0))
            new_rect = self._ghost_rect()
            dirty = old_rect.united(new_rect).toAlignedRect()
            if self._drag_line_y >= 0:
                vr = self.viewport().rect()
                dirty = dirty.united(QRect(vr.left(), int(self._drag_line_y) - 4, vr.width(), 8))
            # 局部重绘：只刷新浮起行/指示线周边，避免 60fps 整表重绘造成卡顿
            if not dirty.isEmpty():
                self.viewport().update(dirty.adjusted(-14, -14, 14, 14))
            elif not rows_moved:
                pass
        except Exception:
            pass

    def _drag_to(self, gp) -> None:
        if not self._dragging:
            return
        vp = self.viewport()
        p = vp.mapFromGlobal(gp)
        self._drag_cursor_local = QPointF(p)
        idx = self.indexAt(p)
        if idx.isValid():
            target = idx.row()
        elif p.y() < 0:
            target = 0
        elif p.y() > vp.height():
            target = max(0, self.count() - 1)
        else:
            target = self._drag_target
        # 靠近上下边缘时自动滚动
        bar = self.verticalScrollBar()
        edge = 34
        if p.y() < edge and bar.value() > 0:
            bar.setValue(max(0, bar.value() - max(6, ROW_H // 3)))
        elif p.y() > vp.height() - edge and bar.value() < bar.maximum():
            bar.setValue(min(bar.maximum(), bar.value() + max(6, ROW_H // 3)))
        if target != self._drag_target:
            self._drag_target = target
            self.viewport().update()

    def _end_drag(self) -> None:
        src = self._drag_code
        target = int(self._drag_target)
        order = self._current_order()
        self._dragging = False
        self._drag_target = -1
        self._anim_timer.stop()
        # 还原被让位移动的行到列表布局基准位置
        try:
            for code, pair in list(getattr(self, "_drag_widgets", {}).items()):
                i, w = pair
                if 0 <= i < self.count():
                    r = self.visualItemRect(self.item(i))
                    if not r.isNull():
                        w.move(r.left(), r.top())
        except Exception:
            pass
        self._drag_widgets = {}
        self._drag_offsets = {}
        self._drag_row_widget = None
        self._drag_pixmap = None
        self._drag_line_y = -1.0
        self._drag_src_index = -1
        self._drag_alpha = 0.0
        self._clear_drag_state()
        self.viewport().unsetCursor()
        self.viewport().update()
        if not src or src not in order or target < 0 or target >= len(order):
            return
        src_i = order.index(src)
        target_code = order[target]
        if target == src_i or target_code == src:
            return
        # 先在可见顺序内移动，再映射回全局 watchlist 的对应槽位
        rest = [c for c in order if c != src]
        if target_code in rest:
            ti = rest.index(target_code)
            rest.insert(ti + 1 if target > src_i else ti, src)
        else:
            rest.insert(min(target, len(rest)), src)
        wl = list(self.config.data.get("watchlist", []))
        slots = [i for i, c in enumerate(wl) if c in set(order)]
        for pos, code in zip(slots, rest):
            wl[pos] = code
        self.config.data["watchlist"] = wl
        self.config.save()
        self._drag_just_ended = True
        self.rebuild()
        self.select_code(src)
        QTimer.singleShot(220, lambda: setattr(self, "_drag_just_ended", False))
        bus().config_changed.emit()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not getattr(self, "_dragging", False):
            return
        try:
            p = QPainter(self.viewport())
            p.setRenderHint(QPainter.Antialiasing, True)
            t = tokens()
            # 原行压暗占位（轻量绘制，替代 QGraphicsOpacityEffect）
            if 0 <= self._drag_src_index < self.count():
                r0 = self.visualItemRect(self.item(self._drag_src_index))
                if not r0.isNull():
                    dim = QColor(t["surface_1"])
                    dim.setAlpha(150)
                    p.setPen(Qt.NoPen)
                    p.setBrush(dim)
                    p.drawRoundedRect(QRectF(r0), 6, 6)
            # 插入位置指示线（随让位平滑移动）
            if 0 <= self._drag_target < self.count():
                y = int(round(self._drag_line_y if self._drag_line_y >= 0 else 0))
                p.setPen(QPen(QColor(t["primary"]), 2))
                p.drawLine(10, y, self.viewport().width() - 10, y)
            # 浮起行：略微放大 + 柔和阴影 + 实时跟随光标
            pm = self._drag_pixmap
            if pm is not None and not pm.isNull():
                rect = self._ghost_rect()
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 72))
                p.drawRoundedRect(rect.translated(0, 4).adjusted(2, 0, -2, 0), 9, 9)
                p.setOpacity(0.76 + 0.22 * float(self._drag_alpha))
                p.drawPixmap(rect, pm, QRectF(pm.rect()))
                p.setOpacity(1.0)
            p.end()
        except Exception:
            pass

    def _on_click(self, item: QListWidgetItem) -> None:
        if getattr(self, "_drag_just_ended", False):
            self._drag_just_ended = False
            return
        code = item.data(Qt.UserRole)
        if code:
            bus().request_open_chart.emit(code)

    def _build_menu(self, item):
        """构建右键菜单，返回 (menu, info)。info 记录各类动作便于分发/测试。"""
        menu = AppMenu(self)
        info = {"code": "", "add": menu.addAction("＋ 添加股票…")}
        if item is not None:
            code = item.data(Qt.UserRole)
            info["code"] = code
            menu.addSeparator()
            info["alert"] = menu.addAction(f"设置预警 / 算法提醒（{code}）")
            info["clear"] = menu.addAction("清除该股预警")
            pinned = code in set(self.config.pinned())
            info["pin"] = menu.addAction("取消置顶" if pinned else "置顶该股")
            in_tb = code in set(self.config.taskbar_stocks() if hasattr(self.config, "taskbar_stocks")
                                else (self.config.get("taskbar_stocks", []) or []))
            info["taskbar"] = menu.addAction("－ 移出任务栏滚动" if in_tb else "＋ 加入任务栏滚动")
            grp_menu = menu.addMenu("分组")
            info["groups"] = {}
            for gid in self.config.group_ids():   # 含“自选/持仓/自定义”，各分组独立切换
                title = self.config.group_title(gid)
                on = code in self.config.group_codes(gid)
                act = grp_menu.addAction(("✓ " if on else "○ ") + title)
                act.setCheckable(True)
                act.setChecked(on)
                info["groups"][act] = gid
            fav_menu = menu.addMenu("★ 收藏（行文字着色）")
            cur_fav = self.config.favorite(code)
            info["fav"] = {}
            for key, label in (("orange", "橙色"), ("blue", "蓝色"), ("red", "红色")):
                act = fav_menu.addAction(("● " if cur_fav == key else "○ ") + label)
                info["fav"][act] = key
            fav_menu.addSeparator()
            info["fav_clear"] = fav_menu.addAction("取消收藏")
            menu.addSeparator()
            info["del"] = menu.addAction("－ 从当前分组移除")
        # 批量删除：多选（Ctrl/Shift）超过 1 只时显示
        selected = [it.data(Qt.UserRole) for it in self.selectedItems()]
        selected = [c for c in selected if c]
        if len(selected) > 1:
            menu.addSeparator()
            info["batch_del"] = menu.addAction(f"－ 批量删除选中的 {len(selected)} 只（当前分组）")
        return menu, info

    def _apply_menu_action(self, act, info: dict) -> None:
        if act is None:
            return
        code = info.get("code", "")
        if act == info.get("add"):
            self._add_stock()
        elif info.get("alert") is not None and act == info.get("alert"):
            self._set_alert(code)
        elif info.get("clear") is not None and act == info.get("clear"):
            self.config.set_alert(code, None, None, False, False)
            self._repaint_alerts()
        elif info.get("pin") is not None and act == info.get("pin"):
            self.config.set_pinned(code, code not in set(self.config.pinned()))
            self.rebuild()
            self.select_code(code)
        elif info.get("taskbar") is not None and act == info.get("taskbar"):
            in_tb = code in set(self.config.taskbar_stocks() if hasattr(self.config, "taskbar_stocks")
                                else (self.config.get("taskbar_stocks", []) or []))
            ok, msg = self.config.toggle_taskbar_stock(code, on=not in_tb)
            if ok:
                bus().config_changed.emit()
            else:
                try:
                    from app.ui.dialog_util import message_box
                    message_box(self.window(), "任务栏滚动", str(msg), "warn")
                except Exception:
                    pass
        elif info.get("fav_clear") is not None and act == info.get("fav_clear"):
            self.config.set_favorite(code, "")
            self._apply_favorite_to_rows(code)
        elif act in (info.get("fav") or {}):
            self.config.set_favorite(code, info["fav"][act])
            self._apply_favorite_to_rows(code)
        elif act in (info.get("groups") or {}):
            gid = info["groups"][act]
            self.config.toggle_group_stock(gid, code)
            bus().config_changed.emit()
        elif info.get("del") is not None and act == info.get("del"):
            gid = str(self.config.watch_groups().get("active", self.config.GROUP_ALL))
            self.config.remove_from_group(gid, code)
            bus().config_changed.emit()
        elif info.get("batch_del") is not None and act == info.get("batch_del"):
            codes = [it.data(Qt.UserRole) for it in self.selectedItems()]
            codes = [c for c in codes if c]
            if not codes:
                return
            # 确认对话框（Yes/No）
            try:
                from app.qt_compat import QMessageBox
                box = QMessageBox(self.window())
                box.setWindowTitle("批量删除")
                box.setText(f"确定从当前分组移除选中的 {len(codes)} 只股票？\n"
                            + "、".join(codes[:8]) + ("…" if len(codes) > 8 else ""))
                box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                box.setDefaultButton(QMessageBox.No)
                if box.exec() != QMessageBox.Yes:
                    return
            except Exception:
                pass
            gid = str(self.config.watch_groups().get("active", self.config.GROUP_ALL))
            removed = 0
            for c in codes:
                if self.config.remove_from_group(gid, c):
                    removed += 1
            bus().config_changed.emit()

    def _on_menu(self, pos) -> None:
        item = self.itemAt(pos)
        menu, info = self._build_menu(item)
        # 右键菜单打开前冻结 hover 浮层，避免浮层悬在菜单上方遮挡选项
        self._hover.suppress_for_menu()
        try:
            menu.aboutToHide.connect(self._hover.resume_after_menu)
            act = menu.exec(self.mapToGlobal(pos) if hasattr(self, "mapToGlobal") else pos)
        finally:
            self._hover.resume_after_menu()
        self._apply_menu_action(act, info)

    def _add_stock(self) -> None:
        from app.ui.add_symbol_dialog import AddSymbolDialog
        gid = self._active_group or Config.GROUP_ALL
        dlg = AddSymbolDialog("stock", self.config, parent=self.window(), group_gid=gid)
        if dlg.exec() and dlg.added_code:
            code = dlg.added_code
            # 当前在某个分组内添加：只加入该分组自身，不默认加入“自选”
            if gid != Config.GROUP_ALL and code not in self.config.group_codes(gid):
                self.config.toggle_group_stock(gid, code)
            bus().config_changed.emit()
            QTimer.singleShot(0, lambda: self.select_code(code))

    def _set_alert(self, code: str) -> None:
        from app.ui.alert_dialog import AlertDialog
        cur = self.config.alert(code)
        dlg = AlertDialog(code, cur.get("up"), cur.get("down"),
                          cur.get("enabled", True), cur.get("algo_alert", True),
                          self.window())
        if dlg.exec():
            up, down, enabled, algo_alert = dlg.values()
            self.config.set_alert(code, up, down, enabled, algo_alert)
            self._repaint_alerts()

"""走势图组件：分时 / 日K 双模式，QPainter 自绘，均线、量能、买卖点、悬浮原因。

分时图：
  - 展示连续竞价交易时段（09:30–11:30 / 13:00–15:00），午休折叠并标注分隔；
  - 不展示集合竞价（09:15–09:25）数据；
  - 买卖点标记、均价线、量能柱、悬浮提示（时间/价格/均价/信号依据）。

配色与字体全部取自主题令牌（app.core.theme），黑白模式自动切灰阶。
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from app.core.models import ChartData, MinutePoint, TradeSignal
from app.core.theme import tokens
from app.qt_compat import (
    QWidget, QLabel, QPainter, QPen, QBrush, QColor, QPointF, QRectF,
    Qt, QMouseEvent, QWheelEvent, QApplication,
)
from app.ui.components import EmptyState
from app.ui.theme import MONO_STACK, mono_font, window_opacity

OPEN_TIME = "09:30"
NOON = "13:00"
CLOSE_TIME = "15:00"
LEFT_PAD = 12                 # 绘图区左侧留白
RIGHT_AXIS_W = 64             # 右侧价格/百分比轴宽（≥56px，避免贴边叠字）
RIGHT_PAD = 10                # 轴到窗口右缘的额外内边距
TOP_PAD = 32
BOTTOM_PAD = 24
K_MODES = ("day", "month", "quarter", "year")


def _to_minutes(t: str) -> int:
    s = str(t or "").strip()
    if len(s) >= 5 and s[-5] == ":":
        s = s[-5:]
    try:
        hh, mm = s.split(":", 1)
        return int(hh) * 60 + int(mm)
    except Exception:
        return -1


def _fmt_hm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def session_slots() -> List[str]:
    """分时槽位：09:30–11:30、13:00–15:00（午休合并，不包含集合竞价）。"""
    start = 9 * 60 + 30
    morning_end = 11 * 60 + 30
    afternoon_start = 13 * 60
    afternoon_end = 15 * 60
    out = [_fmt_hm(m) for m in range(start, morning_end + 1)]
    out += [_fmt_hm(m) for m in range(afternoon_start, afternoon_end + 1)]
    return out


def _ma(values: List[float], period: int) -> List[float]:
    out: List[float] = []
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= period:
            s -= values[i - period]
        out.append(s / min(i + 1, period))
    return out


class ChartTooltip(QLabel):
    """图表悬浮提示：应用内绘制，随全局透明度变化（系统 QToolTip 不跟随）。"""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(False)
        t = tokens()
        self.setWordWrap(True)
        self.setMaximumWidth(360)
        # 字高由 18px 减小约 20% 至 14px，自动换行；多行时 Qt 按内容撑高
        self.setStyleSheet(
            f"QLabel {{ background: {t['surface_1']}; color: {t['foreground']}; "
            f"border: 1px solid {t['border']}; border-radius: 6px; "
            f"padding: 10px 14px; font-family: {MONO_STACK}; font-size: 14px; }}"
        )
        self.setWindowOpacity(window_opacity())
        self.hide()

    def apply_global_opacity(self, value: float) -> None:
        # 隐藏时也要更新：tooltip 常在启动时/拖动滑块时尚未显示，
        # 若只在 isVisible() 时设置，会停留在旧的不透明度，show_for 之前看起来像"锁定"。
        self.setWindowOpacity(value)

    def show_for(self, text: str, gp) -> None:
        self.setText(str(text))
        self.adjustSize()
        x, y = gp.x() + 14, gp.y() + 14
        inst = QApplication.instance()
        if inst is not None:
            scr = inst.primaryScreen()
            if scr is not None:
                r = scr.availableGeometry()
                if x + self.width() > r.right() - 4:
                    x = gp.x() - self.width() - 14
                if y + self.height() > r.bottom() - 4:
                    y = gp.y() - self.height() - 14
                x = max(r.left() + 4, min(x, r.right() - self.width() - 4))
                y = max(r.top() + 4, min(y, r.bottom() - self.height() - 4))
        self.move(int(x), int(y))
        self.setWindowOpacity(window_opacity())
        self.show()
        self.raise_()

    def hide_tip(self) -> None:
        self.hide()


class MinuteChart(QWidget):
    """分时/日K 走势图。日K模式下绘制蜡烛图 + MA5/10/20，量能区占比缩小。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data: ChartData | None = None
        self.signals: List[TradeSignal] = []
        self.mode = "minute"           # "minute" / day / month / quarter / year
        self.prev_close_map: dict[str, float] = {}
        self._hover_idx = -1
        self._hover_vis: int = -1
        self._title = ""
        self._slots: List[str] = session_slots()
        self._slot_pos: Dict[str, int] = {t: i for i, t in enumerate(self._slots)}
        self._plot_vis: List[Tuple[int, MinutePoint, float]] = []
        self._plot_xy: List[Tuple[float, float]] = []
        # K 线视窗：_k_count=0 表示全部；_k_offset 为首根可见 K 线绝对下标
        self._k_count = 0
        self._k_offset = 0
        self._k_start = 0
        self._k_drag = None
        self._data_code = ""
        self.setMouseTracking(True)
        self.setMinimumHeight(180)
        self._loading = False
        self._loading_text = "正在获取走势数据…"
        self._error = ""
        # 统一空态 / loading 覆盖层：空数据、渲染失败时显示，禁止纯黑屏
        self._empty = EmptyState("chart", "暂无分时数据", "", self, bare=True)
        self._empty.hide()
        self._tip = ChartTooltip()

    # ---------- 外部接口 ----------
    def set_prev_close(self, code: str, value: float) -> None:
        """登记快照昨收，分时接口缺 prev_close 时用它算涨跌幅，避免图示基准错位。"""
        try:
            v = float(value)
            if code and v > 0:
                self.prev_close_map[str(code)] = v
        except (TypeError, ValueError):
            pass

    def has_plot_data(self) -> bool:
        """是否已有可展示走势数据（用于后台刷新时避免闪出加载遮罩）。"""
        return self._has_plot_data()

    def start_loading(self, text: str = "正在获取走势数据…") -> None:
        """切换股票/模式时清空数据标识并显示加载遮罩。"""
        self._data_code = ""
        self._last_sig = None
        self.set_loading(True, text)

    @staticmethod
    def _data_sig(data: ChartData, signals: List[TradeSignal], title: str) -> tuple:
        if data is None:
            return ("none",)
        if getattr(data, "klines", None):
            ks = data.klines
            return ("k", len(ks), ks[-1].date, ks[-1].close, title)
        pts = list(getattr(data, "points", None) or [])
        last = pts[-1] if pts else None
        return ("minute", len(pts),
                (last.time, last.price, last.avg, last.volume, last.amount) if last else (),
                float(getattr(data, "prev_close", 0.0) or 0.0),
                len(signals or []), title)

    def set_data(self, data: ChartData, signals: List[TradeSignal], title: str = "") -> None:
        sig = self._data_sig(data, signals, title)
        if (sig == getattr(self, "_last_sig", None) and not self._loading
                and not self._error and self._has_plot_data()):
            return   # 数据未变：不整图重绘，避免定时刷新闪烁
        self._last_sig = sig
        code = str(getattr(data, "code", "") or "")
        if code != self._data_code:
            self._k_count = 0
            self._k_offset = 0
            self._data_code = code
        try:
            if data is not None and float(getattr(data, "prev_close", 0.0) or 0.0) <= 0:
                data.prev_close = self.prev_close_map.get(code, 0.0)
        except (TypeError, ValueError):
            pass
        # 最后防线：均价数量级异常、或"均价被现价填充"时用真实成交额重建 VWAP。
        # 科创板等个股接口有时把 f58 直接填成现价，导致均价线与价格线完全重合；
        # 这类错误数量级正常，只有靠"均价≈现价 且 真实VWAP明显不同"来识别。
        if self.mode == "minute" and data is not None:
            pts = list(getattr(data, "points", None) or [])
            cum_pv = cum_vol = cum_amt = 0.0
            vwaps: List[float] = []
            for pt in pts:
                try:
                    price = float(pt.price)
                    vol = max(0.0, float(pt.volume or 0.0))
                    amt = max(0.0, float(getattr(pt, "amount", 0.0) or 0.0))
                    cum_vol += vol
                    cum_amt += amt
                    hi = float(getattr(pt, "high", 0.0) or 0.0) or price
                    lo = float(getattr(pt, "low", 0.0) or 0.0) or price
                    cum_pv += ((hi + lo + price) / 3.0) * vol
                    if cum_vol > 0 and cum_amt > 0:
                        vwap = cum_amt / (cum_vol * 100.0)
                    elif cum_vol > 0:
                        vwap = cum_pv / cum_vol
                    else:
                        vwap = price
                    vwaps.append(vwap)
                except (TypeError, ValueError):
                    vwaps.append(float(pt.price) if pt else 0.0)
            # 判定整体"均价被现价填充"：多数点 avg≈price 且真实VWAP 与价格有明显差异
            same_count = 0
            valid = 0
            for pt, vwap in zip(pts, vwaps):
                try:
                    price = float(pt.price)
                    if price <= 0:
                        continue
                    valid += 1
                    if abs(float(pt.avg) - price) < 0.01:
                        same_count += 1
                except (TypeError, ValueError):
                    continue
            filled = (valid >= 10 and same_count / valid >= 0.8
                      and any(v > 0 and abs(v - float(p.price)) / max(p.price, 0.01) > 0.002
                              for p, v in zip(pts, vwaps)))
            for pt, vwap in zip(pts, vwaps):
                try:
                    price = float(pt.price)
                    avg = float(pt.avg)
                    bad_scale = avg <= 0 or not (price * 0.5 <= avg <= price * 2.0)
                    if bad_scale or filled:
                        pt.avg = vwap if (vwap > 0 and price * 0.5 <= vwap <= price * 2.0) else avg
                except (TypeError, ValueError):
                    pt.avg = float(pt.price)
        self.data = data
        self.signals = list(signals or []) if self.mode == "minute" else []
        self._title = title
        self._hover_idx = -1
        self._hover_vis = -1
        self._loading = False
        self._error = ""
        self._sync_empty()
        self.update()

    def set_loading(self, on: bool = True, text: str = "正在获取走势数据…") -> None:
        on = bool(on)
        text = str(text or "正在获取走势数据…")
        if on == self._loading and (not on or self._loading_text == text):
            return
        self._loading = on
        self._loading_text = text
        self._error = ""
        self._sync_empty()
        self.update()

    def set_error(self, message: str = "") -> None:
        self._loading = False
        self._error = str(message or "请检查网络后重试")
        self._sync_empty()
        self.update()

    def set_mode(self, mode: str) -> None:
        if mode not in ("minute",) + K_MODES or mode == self.mode:
            return
        self.mode = mode
        self._k_count = 0
        self._k_offset = 0
        self._k_drag = None
        self._hover_idx = -1
        self._hover_vis = -1
        self._sync_empty()
        self.update()

    def _k_window(self) -> Tuple[int, int]:
        """返回 (首根可见下标, 可见根数)，供绘制/交互共用。"""
        n = len(self.data.klines) if self.data else 0
        if n <= 0:
            return (0, 0)
        count = max(1, min(n, int(self._k_count or n)))
        offset = max(0, min(n - count, int(self._k_offset)))
        self._k_offset = offset
        return (offset, count)

    @staticmethod
    def _k_date_label(date: str, mode: str) -> str:
        s = str(date or "")
        if mode == "year":
            return s[:4]
        if mode == "quarter":
            try:
                return f"{s[:4]}Q{(int(s[5:7]) - 1) // 3 + 1}"
            except (ValueError, IndexError):
                return s[:4]
        if mode == "month":
            return s[:7]
        return s[5:] if len(s) >= 10 else s

    def _has_plot_data(self) -> bool:
        if self.mode in K_MODES:
            return bool(self.data and self.data.klines)
        return bool(self.data and self._visible_minute_points())

    def _sync_empty(self) -> None:
        try:
            if self._loading:
                self._empty.set_content("加载中…", self._loading_text, "chart")
                show = True
            elif self._error:
                self._empty.set_content("走势图加载失败", self._error, "alert")
                show = True
            elif not self._has_plot_data():
                if self.mode in K_MODES:
                    label = {"day": "日K", "month": "月K", "quarter": "季K", "year": "年K"}[self.mode]
                    msg = (self.data.message if self.data and getattr(self.data, "message", "") else "")
                    self._empty.set_content(f"暂无{label}数据",
                                            msg or f"当前股票暂无{label}数据，请稍后重试或切换其他周期", "chart")
                else:
                    self._empty.set_content("暂无分时数据",
                                            "当前可能为非交易时段，或数据源暂不可达；可切换日K查看历史走势", "chart")
                show = True
            else:
                show = False
            self._empty.setVisible(show)
            if show:
                self._place_empty()
                self._empty.raise_()
        except Exception:
            pass

    def _place_empty(self) -> None:
        try:
            price_rect, vol_rect, _axis = self._plot_rect()
            top = max(4, int(price_rect.top()) - 6)
            bottom = int(vol_rect.bottom())
            self._empty.setGeometry(int(price_rect.left()), top,
                                    max(40, int(price_rect.width())), max(40, bottom - top))
        except Exception:
            pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_empty()

    # ---------- 时间轴 ----------
    def slots(self) -> List[str]:
        return self._slots

    def _slot_index(self, time_str: str) -> int:
        mins = _to_minutes(time_str)
        if mins < 0:
            return 0
        if mins < 9 * 60 + 30:
            mins = 9 * 60 + 30
        if 11 * 60 + 30 < mins < 13 * 60:
            mins = 13 * 60
        if mins > 15 * 60:
            mins = 15 * 60
        slot = self._slot_pos.get(_fmt_hm(mins))
        if slot is not None:
            return slot
        # 回落：找最近的已有槽位
        best_i, best_d = 0, 10 ** 9
        for i, s in enumerate(self._slots):
            d = abs(_to_minutes(s) - mins)
            if d < best_d:
                best_i, best_d = i, d
        return best_i

    def _visible_minute_points(self) -> List[Tuple[int, MinutePoint]]:
        if not self.data:
            return []
        out = []
        for i, pt in enumerate(self.data.points):
            # 无集合竞价：09:30 之前的数据点不展示
            if _to_minutes(pt.time) < 9 * 60 + 30:
                continue
            out.append((i, pt))
        return out

    # ---------- 布局 ----------
    def _plot_rect(self) -> tuple[QRectF, QRectF, QRectF]:
        w, h = self.width(), self.height()
        left, top = LEFT_PAD, TOP_PAD
        plot_w = max(40.0, w - left - RIGHT_AXIS_W - RIGHT_PAD)
        avail = max(60, h - top - BOTTOM_PAD)
        vol_h = max(16, int(avail * 0.16))
        price_h = max(40, avail - vol_h - 8)
        vol_top = top + price_h + 8
        axis = QRectF(w - RIGHT_AXIS_W - RIGHT_PAD + 4, top, RIGHT_AXIS_W - 4, price_h)
        return (QRectF(left, top, plot_w, price_h),
                QRectF(left, vol_top, plot_w, vol_h), axis)

    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor(t["chart_bg"]))
        price_rect, vol_rect, axis_rect = self._plot_rect()

        # 无数据 / 加载中 / 渲染失败：只保留背景与空态覆盖层，不画图例与半成品
        if self._loading or self._error or not self._has_plot_data():
            self._sync_empty()
            p.end()
            return

        # 顶部图例：模式 + 指标说明
        p.setFont(mono_font(8))
        mode_tag = {"minute": "INTRADAY", "day": "DAY", "month": "MONTH",
                    "quarter": "QUARTER", "year": "YEAR"}[self.mode]
        default_legend = ("分时 · 均价线 / 买卖点" if self.mode == "minute"
                          else f"{ {'day': '日K', 'month': '月K', 'quarter': '季K', 'year': '年K'}[self.mode] } · MA5/10/20")
        legend = self._title or default_legend
        p.setPen(QColor(t["primary"]))
        p.drawText(LEFT_PAD, 20, mode_tag)
        p.setPen(QColor(t["muted_foreground"]))
        lx = LEFT_PAD + p.fontMetrics().horizontalAdvance(mode_tag) + 10
        p.drawText(lx, 20, legend)

        if self.mode in K_MODES:
            self._k_start, count = self._k_window()
            self._paint_day_k(p, self.data.klines[self._k_start:self._k_start + count],
                              price_rect, vol_rect, axis_rect, t)
        else:
            self._paint_minute(p, self.data.points, price_rect, vol_rect, axis_rect, t)
        self._sync_empty()
        p.end()

    # ---------- 分时（09:30–15:00 连续竞价） ----------
    def _paint_minute(self, p, all_pts, price_rect, vol_rect, axis_rect, t):
        slots = self._slots
        total = len(slots)
        slot_step = price_rect.width() / max(1, total - 1)

        def px_slot(si: int) -> float:
            return price_rect.left() + slot_step * si

        vis = self._visible_minute_points()
        self._plot_vis = []
        if not vis:
            return
        vis_pts: List[Tuple[int, MinutePoint, float]] = []
        for orig_i, pt in vis:
            si = self._slot_index(pt.time)
            x = px_slot(si)
            vis_pts.append((orig_i, pt, x))
            self._plot_vis.append((orig_i, pt, x))
        prices = [pt.price for _, pt, _ in vis_pts]
        base = self.data.prev_close or prices[0]
        if base <= 0:
            base = prices[0]
        max_dev = max([abs(v - base) for v in prices] + [0.01]) * 1.15
        hi, lo = base + max_dev, base - max_dev
        span = hi - lo or 1

        def py_of(v):
            return price_rect.top() + price_rect.height() * (hi - v) / span

        self._draw_grid_axis(p, price_rect, axis_rect, hi, lo, span, base, t)

        # 午休分隔
        if NOON in self._slot_pos:
            x_noon = px_slot(self._slot_pos[NOON])
            p.setPen(QPen(QColor(t["border_strong"]), 1, Qt.DotLine))
            p.drawLine(QPointF(x_noon, price_rect.top()), QPointF(x_noon, vol_rect.bottom()))

        # 时间轴标注（全天）：按字宽居中，避免贴边/叠字
        p.setFont(mono_font(8))
        p.setPen(QColor(t["muted_foreground"]))
        tfm = p.fontMetrics()
        y_label = int(self.height() - 7)
        p.drawText(int(price_rect.left()), y_label, OPEN_TIME)
        mid_label = "11:30 / 13:00"
        mw = tfm.horizontalAdvance(mid_label)
        p.drawText(int(price_rect.center().x() - mw / 2), y_label, mid_label)
        cw = tfm.horizontalAdvance(CLOSE_TIME)
        p.drawText(int(price_rect.right() - cw), y_label, CLOSE_TIME)

        # 价格线（逐段按相对昨收着色）
        for k in range(1, len(vis_pts)):
            x0, y0 = vis_pts[k - 1][2], py_of(vis_pts[k - 1][1].price)
            x1, y1 = vis_pts[k][2], py_of(vis_pts[k][1].price)
            c = t["up"] if prices[k] >= base else t["down"]
            p.setPen(QPen(QColor(c), 1.4))
            p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
        # 均价线
        p.setPen(QPen(QColor(t["avg"]), 1.0))
        for k in range(1, len(vis_pts)):
            p.drawLine(QPointF(vis_pts[k - 1][2], py_of(vis_pts[k - 1][1].avg)),
                       QPointF(vis_pts[k][2], py_of(vis_pts[k][1].avg)))

        self._draw_volume_xy(p, vis_pts, vol_rect, base, t, slot_step)

        # 买卖点标记（信号 index 为 data.points 原索引）
        x_by_orig = {orig_i: x for orig_i, _pt, x in vis_pts}
        for sig in self.signals:
            x = x_by_orig.get(sig.index)
            if x is None:
                continue
            y = py_of(sig.price)
            color = t["mark_buy"] if sig.kind == "buy" else t["mark_sell"]
            p.setBrush(QBrush(QColor(color)))
            p.setPen(QPen(QColor(t["chart_bg"]), 1))
            r = 4.0
            if sig.kind == "buy":
                tri = [QPointF(x, y + 9), QPointF(x - r, y + 2), QPointF(x + r, y + 2)]
            else:
                tri = [QPointF(x, y - 9), QPointF(x - r, y - 2), QPointF(x + r, y - 2)]
            p.drawPolygon(tri)

        # 十字线
        if 0 <= self._hover_vis < len(vis_pts):
            hx = vis_pts[self._hover_vis][2]
            p.setPen(QPen(QColor(t["muted"]), 1, Qt.DashLine))
            p.drawLine(QPointF(hx, price_rect.top()), QPointF(hx, vol_rect.bottom()))
        self._plot_xy = [(x, py_of(pt.price)) for _i, pt, x in vis_pts]

    # ---------- 日 K ----------
    def _paint_day_k(self, p, klines, price_rect, vol_rect, axis_rect, t):
        n = len(klines)
        closes = [k.close for k in klines if k.close > 0]
        valid = closes or [1.0]
        hi = max([k.high for k in klines if k.high > 0] + valid)
        lo = min([k.low for k in klines if k.low > 0] + valid)
        if hi <= lo:
            hi = lo + 1.0
        span = (hi - lo) or 1
        pad = span * 0.05
        hi += pad
        lo -= pad
        span = hi - lo

        def px_of(i):
            return price_rect.left() + price_rect.width() * (i + 0.5) / max(1, n)

        def py_of(v):
            return price_rect.top() + price_rect.height() * (hi - v) / span

        bar_w = max(1.5, min(9.0, price_rect.width() / max(1, n) * 0.58))

        base = float(getattr(self.data, "prev_close", 0.0) or 0.0)
        if base <= 0:
            base = float(closes[0]) if closes else 1.0
        self._draw_axis_levels(p, price_rect, axis_rect, hi, lo, span, base, t, draw_vertical=False)

        for i, k in enumerate(klines):
            color = t["up"] if k.close >= k.open else t["down"]
            x = px_of(i)
            p.setPen(QPen(QColor(color), 1))
            p.drawLine(QPointF(x, py_of(k.high)), QPointF(x, py_of(k.low)))
            top, bottom = py_of(max(k.open, k.close)), py_of(min(k.open, k.close))
            hgt = max(1.5, bottom - top)
            p.fillRect(QRectF(x - bar_w / 2, top, bar_w, hgt), QBrush(QColor(color)))

        ma_colors = [t["avg"], t["accent"], t["text_dim"]]
        for period, color in zip((5, 10, 20), ma_colors):
            if n >= period:
                mas = _ma(closes, period)
                p.setPen(QPen(QColor(color), 1.0))
                for i in range(period, n):
                    p.drawLine(QPointF(px_of(i - 1), py_of(mas[i - 1])),
                               QPointF(px_of(i), py_of(mas[i])))

        max_vol = max([k.volume for k in klines] + [1])
        for i, k in enumerate(klines):
            h = vol_rect.height() * k.volume / max_vol
            color = t["up"] if k.close >= k.open else t["down"]
            p.fillRect(QRectF(px_of(i) - bar_w / 2, vol_rect.bottom() - h, bar_w, h),
                       QBrush(QColor(color)))
        p.setPen(QColor(t["chart_grid"]))
        p.drawLine(QPointF(vol_rect.left(), vol_rect.top()), QPointF(vol_rect.right(), vol_rect.top()))

        p.setFont(mono_font(8))
        lx = price_rect.left() + 4
        for period, color in zip((5, 10, 20), ma_colors):
            p.setPen(QColor(color))
            p.drawText(int(lx), int(price_rect.top() + 11), f"MA{period}")
            lx += 40

        # 横轴：年K显示年份，月/季K显示年+月/季，日K显示 MM-DD；最多 5 个标签防重叠
        p.setFont(mono_font(8))
        p.setPen(QColor(t["muted_foreground"]))
        fm = p.fontMetrics()
        label_n = min(5, n)
        y_label = int(self.height() - 7)
        for j in range(label_n):
            idx = int(round((n - 1) * j / max(1, label_n - 1)))
            text = self._k_date_label(klines[idx].date, self.mode)
            x = px_of(idx) - fm.horizontalAdvance(text) / 2.0
            x = max(price_rect.left(), min(x, price_rect.right() - fm.horizontalAdvance(text)))
            p.drawText(int(x), y_label, text)

        # 十字线
        self._plot_xy = [(px_of(i), py_of(k.close)) for i, k in enumerate(klines)]
        if 0 <= self._hover_idx < n:
            hx = px_of(self._hover_idx)
            p.setPen(QPen(QColor(t["muted"]), 1, Qt.DashLine))
            p.drawLine(QPointF(hx, price_rect.top()), QPointF(hx, vol_rect.bottom()))

    # ---------- 公共绘制 ----------
    def _draw_axis_levels(self, p, price_rect, axis_rect, hi, lo, span, base, t,
                          draw_vertical: bool = True) -> None:
        """右侧价格 + 百分比双行轴：右侧预留 ≥56px、块状防重叠、绝不超出绘图区/窗口边缘。"""
        levels = 5 if price_rect.height() >= 190 else 3
        p.setFont(mono_font(8))
        fm = p.fontMetrics()
        lh = fm.height()
        block_h = lh * 2 + 1
        last_h = levels - 1
        for k in range(levels):
            y = price_rect.top() + price_rect.height() * k / last_h
            p.setPen(QColor(t["chart_grid"]))
            p.drawLine(QPointF(price_rect.left(), y), QPointF(price_rect.right(), y))
            v = hi - span * k / last_h
            pct = ((v - base) / base * 100.0) if base else 0.0
            top = y - block_h / 2.0
            top = max(price_rect.top() - 2.0, min(price_rect.bottom() - block_h + 2.0, top))
            x = axis_rect.left()
            w = axis_rect.width()
            p.setPen(QColor(t["muted_foreground"]))
            p.drawText(QRectF(x, top, w, lh), int(Qt.AlignLeft | Qt.AlignVCenter), f"{v:.2f}")
            pc = t["up_light"] if pct > 0.001 else (t["down_light"] if pct < -0.001 else t["flat"])
            p.setPen(QColor(pc))
            p.drawText(QRectF(x, top + lh + 1, w, lh),
                       int(Qt.AlignLeft | Qt.AlignVCenter), f"{pct:+.2f}%")
        if draw_vertical:
            p.setPen(QPen(QColor(t["chart_grid"]), 1, Qt.DotLine))
            for k in range(1, 4):
                x = price_rect.left() + price_rect.width() * k / 4
                p.drawLine(QPointF(x, price_rect.top()), QPointF(x, price_rect.bottom()))

    def _draw_grid_axis(self, p, price_rect, axis_rect, hi, lo, span, base, t):
        self._draw_axis_levels(p, price_rect, axis_rect, hi, lo, span, base, t, draw_vertical=True)
        p.setPen(QPen(QColor(t["border_strong"]), 1, Qt.DashLine))
        y0 = price_rect.top() + price_rect.height() * (hi - base) / span
        p.drawLine(QPointF(price_rect.left(), y0), QPointF(price_rect.right(), y0))

    def _draw_volume_xy(self, p, vis_pts, vol_rect, base, t, slot_step):
        if not vis_pts:
            return
        max_vol = max([pt.volume for _, pt, _ in vis_pts] + [1])
        bw = max(1.0, slot_step * 0.62)
        for _i, pt, x in vis_pts:
            h = vol_rect.height() * pt.volume / max_vol
            color = t["up"] if pt.price >= base else t["down"]
            p.fillRect(QRectF(x - bw / 2, vol_rect.bottom() - h, bw, max(0.5, h)),
                       QBrush(QColor(color)))
        p.setPen(QColor(t["chart_grid"]))
        p.drawLine(QPointF(vol_rect.left(), vol_rect.top()), QPointF(vol_rect.right(), vol_rect.top()))

    # ---------- 交互 ----------
    def _index_at_xy(self, pos) -> Tuple[str, int]:
        """返回 (mode, index)：分时返回可见点序号，日K返回K线序号。"""
        if not self.data:
            return (self.mode, -1)
        price_rect, vol_rect, _ = self._plot_rect()
        if pos.y() > vol_rect.bottom() + 2:
            return (self.mode, -1)
        if self.mode == "minute":
            if not self._plot_xy:
                return ("minute", -1)
            if not (price_rect.left() - 6 <= pos.x() <= price_rect.right() + 6):
                return ("minute", -1)
            best = min(range(len(self._plot_xy)),
                       key=lambda i: abs(self._plot_xy[i][0] - pos.x()))
            return ("minute", best)
        n = len(self.data.klines)
        if n <= 0:
            return (self.mode, -1)
        start, count = self._k_window()
        rel = (pos.x() - price_rect.left()) / max(1, price_rect.width())
        rel_i = max(0, min(count - 1, int(rel * count)))
        return (self.mode, start + rel_i)

    def mouseMoveEvent(self, event: QMouseEvent):
        pos = event.position() if hasattr(event, "position") else event.pos()
        # 长按左键横向拖动 K 线历史
        if self._k_drag is not None and self.mode in K_MODES and self.data:
            start_x, start_offset = self._k_drag
            price_rect, _vol_rect, _axis = self._plot_rect()
            _start, count = self._k_window()
            step = max(1.0, price_rect.width() / max(1, count))
            bars = int(round((start_x - pos.x()) / step))
            max_offset = max(0, len(self.data.klines) - count)
            self._k_offset = max(0, min(max_offset, start_offset + bars))
            self._tip.hide_tip()
            self.update()
            return
        kind, idx = self._index_at_xy(pos)
        if kind == "minute":
            self._hover_vis = idx
            self._hover_idx = -1
        else:
            self._hover_idx = idx
            self._hover_vis = -1
        self.update()
        if idx >= 0 and self.data:
            tip = ""
            if self.mode in K_MODES and idx < len(self.data.klines):
                k = self.data.klines[idx]
                start, _count = self._k_window()
                prev = (self.data.klines[idx - 1].close if idx > start else k.open)
                pct = ((k.close / prev - 1.0) * 100.0) if prev else 0.0
                # 量能（手）与成交额（元/万元/亿元自适应），随 K 线悬浮展示
                vol = float(getattr(k, "volume", 0.0) or 0.0)
                amt = float(getattr(k, "amount", 0.0) or 0.0)
                if amt >= 1e8:
                    amt_txt = f"{amt / 1e8:.2f}亿"
                elif amt >= 1e4:
                    amt_txt = f"{amt / 1e4:.2f}万"
                else:
                    amt_txt = f"{amt:.0f}"
                vol_txt = f"{vol / 1e4:.2f}万手" if vol >= 1e4 else f"{vol:.0f}手"
                tip = (f"{k.date}\n"
                       f"收盘 {k.close:.2f}   涨跌幅 {pct:+.2f}%\n"
                       f"开盘 {k.open:.2f}   最高 {k.high:.2f}   最低 {k.low:.2f}\n"
                       f"量能 {vol_txt}   成交额 {amt_txt}元")
            elif self.mode == "minute" and 0 <= idx < len(self._plot_vis):
                orig_i, pt, _x = self._plot_vis[idx]
                base = float(getattr(self.data, "prev_close", 0.0) or 0.0)
                if base <= 0 and self.data.points:
                    base = float(self.data.points[0].price or 0.0)
                pct = ((pt.price / base - 1.0) * 100.0) if base else 0.0
                # 每个字段单独一行，避免大字号自动换行时标签与数值错位
                tip = (f"{pt.time}\n"
                       f"价格 {pt.price:.2f}\n"
                       f"均价 {pt.avg:.2f}\n"
                       f"涨跌幅 {pct:+.2f}%")
                for sig in self.signals:
                    if abs(sig.index - orig_i) <= 1:
                        tip += "\n" + sig.reason
                        break
            if tip:
                gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                self._tip.show_for(tip, gp)
        else:
            self._tip.hide_tip()
        super().mouseMoveEvent(event)

    def wheelEvent(self, event: QWheelEvent):
        """滚轮缩放 K 线：向上缩小可见根数，向下放大可见根数，并以光标处 K 线为锚点。"""
        if self.mode not in K_MODES or not self.data or not self.data.klines:
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        pos = event.position() if hasattr(event, "position") else event.pos()
        price_rect, _vol_rect, _axis = self._plot_rect()
        start, count = self._k_window()
        rel = max(0.0, min(1.0, (pos.x() - price_rect.left()) / max(1.0, price_rect.width())))
        anchor = start + int(rel * count)
        factor = 0.82 if delta > 0 else 1.22
        new_count = max(10, min(len(self.data.klines), int(round(count * factor))))
        new_offset = anchor - int(rel * new_count)
        max_offset = max(0, len(self.data.klines) - new_count)
        self._k_count = new_count
        self._k_offset = max(0, min(max_offset, new_offset))
        self._hover_idx = -1
        self._tip.hide_tip()
        self.update()
        event.accept()

    def mousePressEvent(self, event: QMouseEvent):
        if self.mode in K_MODES and self.data and event.button() == Qt.LeftButton:
            pos = event.position() if hasattr(event, "position") else event.pos()
            price_rect, vol_rect, _axis = self._plot_rect()
            if pos.y() <= vol_rect.bottom():
                self._k_drag = (float(pos.x()), int(self._k_offset))
                self.setCursor(Qt.ClosedHandCursor)
                self._tip.hide_tip()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._k_drag is not None:
            self._k_drag = None
            self.unsetCursor()
            self.update()
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        self._hover_idx = -1
        self._hover_vis = -1
        self.update()
        super().leaveEvent(event)

"""悬浮模式面板：只展示股票，支持拖动/缩放/折叠/置顶/常显/独立透明度与分组切换。

交互约定：
- 鼠标进入面板范围、面板操作期间保持可读；移出范围立即降为全透明（不隐藏）；
- 常显按钮开启后长期显示，不随鼠标移开变透明；
- 失焦不影响；只有点击关闭按钮才真正隐藏，并打印隐藏原因。
"""
from __future__ import annotations

import time

from app.core.bus import bus
from app.core.config import Config
from app.core.theme import RADIUS, SPACE, quote_color, tokens
from app.qt_compat import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, Qt, QTimer, QApplication,
    QMouseEvent, Signal, QPushButton, QScrollArea, QCursor, QSizeGrip, QEvent,
    QPainter, QColor, QPen, QBrush, QRectF, QSize, QPainterPath, QRegion,
)
from app.ui.chart_view import MinuteChart
from app.ui.components import Slider
from app.ui.icons import make_icon
from app.ui.watch_groups import AppMenu


class FloatingChartWindow(QFrame):
    """悬浮面板点击股票后弹出的独立走势窗口：默认分时，可点击切换日K，移出后自动消失。"""

    OUTSIDE_GRACE = 0.15

    def __init__(self, code: str, provider, config: Config, parent=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.code = code
        self.provider = provider
        self.config = config
        self._mode = "minute"
        self._drag_gp = None
        self._entered = False
        self._outside_since = 0.0
        self.setObjectName("floatingChartWindow")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(500, 340)
        self.setWindowOpacity(float(config.get("float_opacity", 0.86)))
        self._apply_style()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 10)
        outer.setSpacing(4)

        self.header = QFrame()
        self.header.setObjectName("fcHeader")
        head = QHBoxLayout(self.header)
        head.setContentsMargins(2, 0, 0, 0)
        head.setSpacing(4)
        self.title = QLabel(f"{code} · 分时")
        self.title.setObjectName("fpTitle")
        head.addWidget(self.title, 1)
        self.btn_mode = QPushButton("日K")
        self.btn_mode.setObjectName("fcBtn")
        self.btn_mode.setFixedHeight(22)
        self.btn_mode.setMinimumWidth(42)
        self.btn_mode.setToolTip("切换 分时 / 日K")
        self.btn_mode.setFocusPolicy(Qt.NoFocus)
        self.btn_mode.clicked.connect(self._toggle_mode)
        head.addWidget(self.btn_mode)
        close = QPushButton("✕")
        close.setObjectName("fcBtn")
        close.setFixedSize(24, 22)
        close.setToolTip("关闭")
        close.setFocusPolicy(Qt.NoFocus)
        close.clicked.connect(self.close)
        head.addWidget(close)
        outer.addWidget(self.header)
        self.header.installEventFilter(self)
        self.title.installEventFilter(self)

        self.chart = MinuteChart(self)
        outer.addWidget(self.chart, 1)
        self._chart_press_gp = None
        self.chart.installEventFilter(self)

        self._load_minute()

        self._hover_timer = QTimer(self)
        self._hover_timer.setInterval(60)
        self._hover_timer.timeout.connect(self._tick_visibility)
        self._hover_timer.start()

    def _apply_style(self) -> None:
        t = tokens()
        self.setStyleSheet(f"""
            QFrame#floatingChartWindow {{ background: transparent; border: none; }}
            QFrame#fcHeader {{ background: transparent; border: none; }}
            QLabel {{ color: {t['muted_foreground']}; font-size: 10px; background: transparent; }}
            QLabel#fpTitle {{ color: {t['foreground']}; font-size: 12px; font-weight: 700; }}
            QPushButton#fcBtn {{ background: {t['surface_3']}; color: {t['muted_foreground']};
                border: none; border-radius: 4px; font-size: 10px; padding: 0px 6px; }}
            QPushButton#fcBtn:hover {{ color: {t['foreground']}; }}
        """)

    # ---------- 绘制 / 圆角 ----------
    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(QBrush(QColor(t["surface_1"])))
        p.setPen(QPen(QColor(t["border"]), 1))
        p.drawRoundedRect(r, float(RADIUS["lg"]), float(RADIUS["lg"]))
        p.end()

    def _apply_round_mask(self) -> None:
        try:
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, self.width(), self.height()),
                                float(RADIUS["lg"]), float(RADIUS["lg"]))
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        except Exception:
            pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_round_mask()

    # ---------- 数据 / 模式切换 ----------
    def _load_minute(self) -> None:
        self._mode = "minute"
        try:
            self.chart.set_mode("minute")
        except Exception:
            pass
        try:
            data = self.provider.fetch_minutes(self.code)
            self.chart.set_data(data, [], f"{self.code} · 分时")
        except Exception as e:
            self.chart.set_error(str(e)[:60])
        self.title.setText(f"{self.code} · 分时")
        self.btn_mode.setText("日K")

    def _load_kline(self) -> None:
        self._mode = "day"
        try:
            self.chart.set_mode("day")
        except Exception:
            pass
        try:
            self.chart.set_loading(True, "正在获取日K数据…")
            data = self.provider.fetch_daily_kline(self.code, limit=120)
            self.chart.set_data(data, [], "日K · MA5/10/20")
        except Exception as e:
            self.chart.set_error(str(e)[:60])
        self.title.setText(f"{self.code} · 日K")
        self.btn_mode.setText("分时")

    def _toggle_mode(self) -> None:
        if self._mode == "minute":
            self._load_kline()
        else:
            self._load_minute()

    # ---------- 拖动 ----------
    def eventFilter(self, obj, event):
        try:
            if obj is self.chart:
                et = event.type()
                if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                    gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                    self._chart_press_gp = gp
                    return False
                if et == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                    if self._chart_press_gp is not None:
                        gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                        moved = (gp - self._chart_press_gp).manhattanLength()
                        self._chart_press_gp = None
                        # 分时图单击（非拖动）→ 点击展示日K
                        if self._mode == "minute" and moved <= 6:
                            self._toggle_mode()
                    return False
            if obj in (self.header, self.title):
                et = event.type()
                if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                    gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                    self._drag_gp = gp - self.frameGeometry().topLeft()
                    return True
                if et == QEvent.MouseMove and self._drag_gp is not None and (event.buttons() & Qt.LeftButton):
                    gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                    self.move(gp - self._drag_gp)
                    return True
                if et == QEvent.MouseButtonRelease and self._drag_gp is not None:
                    self._drag_gp = None
                    return True
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            self._drag_gp = gp - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_gp is not None and (event.buttons() & Qt.LeftButton):
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            self.move(gp - self._drag_gp)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_gp = None
        super().mouseReleaseEvent(event)

    # ---------- 移出自动消失 ----------
    def _tick_visibility(self) -> None:
        if not self.isVisible():
            return
        now = time.monotonic()
        inside = self.frameGeometry().contains(QCursor.pos())
        if inside or self._drag_gp is not None:
            self._entered = True
            self._outside_since = 0.0
            return
        if QApplication.mouseButtons() & Qt.LeftButton:
            self._outside_since = 0.0
            return
        if self._outside_since <= 0.0:
            self._outside_since = now
            return
        # 光标进入过时间窗后移出立即消失；刚弹出尚未进入时留 0.9s 移入缓冲
        grace = self.OUTSIDE_GRACE if self._entered else 0.9
        if now - self._outside_since >= grace:
            self._hover_timer.stop()
            self.close()

    def closeEvent(self, event):
        try:
            self._hover_timer.stop()
        except Exception:
            pass
        super().closeEvent(event)

    def show_near(self, anchor) -> None:
        gp = anchor.mapToGlobal(anchor.rect().topRight())
        scr = QApplication.primaryScreen().availableGeometry()
        x = min(gp.x() + 8, scr.right() - self.width() - 8)
        y = max(scr.top() + 8, min(gp.y(), scr.bottom() - self.height() - 8))
        self.move(max(scr.left() + 8, x), int(y))
        self._apply_round_mask()
        self.show()
        self.raise_()


class _FollowRow(QFrame):
    """悬浮面板单只股票行：名称 + 现价 + 涨跌幅（红涨绿跌）。"""

    clicked = Signal(str)

    def __init__(self, code: str, parent=None):
        super().__init__(parent)
        self.code = code
        self.setObjectName("fpRow")
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(5, 3, 5, 3)
        lay.setSpacing(4)
        self.lbl_name = QLabel(code)
        self.lbl_name.setObjectName("fpStockName")
        self.lbl_price = QLabel("--")
        self.lbl_price.setObjectName("fpStockPrice")
        self.lbl_price.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_price.setFixedWidth(58)
        self.lbl_pct = QLabel("--")
        self.lbl_pct.setObjectName("fpStockPct")
        self.lbl_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_pct.setFixedWidth(56)
        for w in (self.lbl_name, self.lbl_price, self.lbl_pct):
            w.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay.addWidget(self.lbl_name, 1)
        lay.addWidget(self.lbl_price, 0)
        lay.addWidget(self.lbl_pct, 0)

    def update_quote(self, q, t: dict) -> None:
        name = (getattr(q, "name", "") or self.code) if q is not None else self.code
        self.lbl_name.setText(name)
        self.lbl_name.setToolTip(name)
        if q is None:
            self.lbl_price.setText("--")
            self.lbl_pct.setText("--")
            self.lbl_name.setStyleSheet(f"color:{t['foreground']};")
            self.lbl_price.setStyleSheet(f"color:{t['muted_foreground']};")
            self.lbl_pct.setStyleSheet(f"color:{t['muted_foreground']};")
            return
        pct = float(getattr(q, "change_pct", 0.0) or 0.0)
        color = quote_color(pct)
        try:
            self.lbl_price.setText(f"{float(q.price):.2f}")
        except Exception:
            self.lbl_price.setText("--")
        self.lbl_pct.setText(getattr(q, "pct_text", "") or f"{pct:+.2f}%")
        self.lbl_name.setStyleSheet(f"color:{t['foreground']};")
        self.lbl_price.setStyleSheet(f"color:{color};")
        self.lbl_pct.setStyleSheet(f"color:{color};")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.code)
            event.accept()
            return
        super().mousePressEvent(event)


class FollowPanel(QFrame):
    """悬浮自选面板：进入显示、移出立即全透明、可拖动/缩放/分组切换/常显。"""

    stock_clicked = Signal(str)

    MIN_W, MIN_H = 250, 140
    HEADER_H = 26
    REVEAL_HOLD = 1.2

    def __init__(self, config: Config, provider=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.provider = provider
        self.setObjectName("followPanel")
        flags = Qt.FramelessWindowHint | Qt.Tool
        if bool(config.get("float_pinned", True)):
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumSize(self.MIN_W, self.MIN_H)
        self._quotes = {}
        self._rows = {}
        self._charts = []
        self._drag_pos = None
        self._hdr_drag_gp = None
        self._interacting = False
        self._faded_logged = False
        self._expanded_h = 380
        self._reveal_hold_until = 0.0

        size = config.get("float_size", [270, 380]) or [270, 380]
        try:
            w = max(self.MIN_W, min(520, int(size[0])))
            h = max(self.MIN_H, min(900, int(size[1])))
        except Exception:
            w, h = 270, 380
        self._expanded_h = h
        self.resize(w, h)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACE["3"], SPACE["3"], SPACE["3"], SPACE["3"])
        outer.setSpacing(SPACE["2"])

        # 顶栏：无标题文字，仅保留拖动空白区 + 功能按钮（置顶图标与窗口模式一致）
        self.header = QFrame()
        self.header.setObjectName("fpHeader")
        self.header.setFixedHeight(self.HEADER_H)
        self.header.setCursor(Qt.ArrowCursor)
        self.header.setToolTip("按住拖动悬浮面板")
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(2, 2, 2, 2)
        hl.setSpacing(4)
        hl.addStretch(1)
        pinned = bool(config.get("float_pinned", True))
        self.btn_always = QPushButton("常显")
        self.btn_always.setObjectName("fpTool")
        self.btn_always.setCheckable(True)
        self.btn_always.setChecked(bool(config.get("float_always_show", False)))
        self.btn_always.setFixedHeight(22)
        self.btn_always.setMinimumWidth(40)
        self.btn_always.setToolTip("常显：面板长期显示，不随鼠标移开变透明")
        self.btn_always.setFocusPolicy(Qt.NoFocus)
        self.btn_always.clicked.connect(self._toggle_always_show)
        hl.addWidget(self.btn_always)
        self.btn_pin = QPushButton("")
        self.btn_pin.setObjectName("fpTool")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setChecked(pinned)
        self.btn_pin.setFixedSize(26, 22)
        self.btn_pin.setIcon(make_icon("pin", size=14))
        self.btn_pin.setIconSize(QSize(14, 14))
        self.btn_pin.setToolTip("置顶（与窗口模式一致）")
        self.btn_pin.setFocusPolicy(Qt.NoFocus)
        self.btn_pin.clicked.connect(self._toggle_pin)
        hl.addWidget(self.btn_pin)
        self.btn_fold = QPushButton("▴" if not config.get("float_collapsed", False) else "▾")
        self.btn_fold.setObjectName("fpTool")
        self.btn_fold.setFixedSize(24, 22)
        self.btn_fold.setToolTip("折叠/展开")
        self.btn_fold.setFocusPolicy(Qt.NoFocus)
        self.btn_fold.clicked.connect(self._toggle_fold)
        hl.addWidget(self.btn_fold)
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("fpTool")
        self.btn_close.setFixedSize(24, 22)
        self.btn_close.setToolTip("关闭悬浮面板")
        self.btn_close.setFocusPolicy(Qt.NoFocus)
        self.btn_close.clicked.connect(self._close_explicit)
        hl.addWidget(self.btn_close)
        outer.addWidget(self.header)

        self.group_row = QFrame()
        self.group_row.setObjectName("fpGroupRow")
        gl = QHBoxLayout(self.group_row)
        gl.setContentsMargins(2, 0, 2, 0)
        gl.setSpacing(4)
        self.btn_group = QPushButton("自选 ▾")
        self.btn_group.setObjectName("fpGroup")
        self.btn_group.setCursor(Qt.PointingHandCursor)
        self.btn_group.setFixedHeight(24)
        self.btn_group.setToolTip("切换分组")
        self.btn_group.setFocusPolicy(Qt.NoFocus)
        self.btn_group.clicked.connect(self._show_group_menu)
        gl.addWidget(self.btn_group, 1)
        outer.addWidget(self.group_row)

        self.body = QScrollArea()
        self.body.setObjectName("fpBody")
        self.body.setWidgetResizable(True)
        self.body.setFrameShape(QFrame.NoFrame)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        inner = QFrame()
        inner.setObjectName("fpBodyInner")
        self.bl = QVBoxLayout(inner)
        self.bl.setContentsMargins(0, 2, 0, 2)
        self.bl.setSpacing(1)
        self.body.setWidget(inner)
        outer.addWidget(self.body, 1)

        self.op_row = QFrame()
        self.op_row.setObjectName("fpOpacityRow")
        op_row = QHBoxLayout(self.op_row)
        op_row.setContentsMargins(2, 0, 18, 0)
        op_row.setSpacing(4)
        op_lbl = QLabel("透明")
        op_lbl.setObjectName("fpMeta")
        op_row.addWidget(op_lbl)
        self.slider = Slider(int(float(config.get("float_opacity", 0.86)) * 100), 10, 100)
        self.slider.setFixedHeight(14)
        self.slider.valueChanged.connect(self._on_opacity)
        op_row.addWidget(self.slider, 1)
        outer.addWidget(self.op_row)

        self.grip = QSizeGrip(self)
        self.grip.setFixedSize(16, 16)
        self.grip.setToolTip("拖动调整大小")
        self.grip.raise_()

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(320)
        self._save_timer.timeout.connect(self._save_size)

        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(80)
        self._watch_timer.timeout.connect(self._tick_visibility)

        self.header.installEventFilter(self)

        bus().quotes_updated.connect(self._on_quotes)
        bus().config_changed.connect(self._on_config_changed)
        self.apply_theme()
        self._sync_group_button()
        self._rebuild_rows()
        self._apply_collapsed()
        self.setWindowOpacity(self._target_opacity())

    # ---------- 绘制 / 外观 ----------
    def paintEvent(self, event):
        """自绘圆角底板，避免顶层透明窗口不渲染 QSS 背景导致文字浮空。"""
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(QBrush(QColor(t["surface_1"])))
        p.setPen(QPen(QColor(t["border"]), 1))
        p.drawRoundedRect(r, float(RADIUS["lg"]), float(RADIUS["lg"]))
        p.end()

    def apply_global_opacity(self, value: float) -> None:
        """悬浮面板使用独立透明度，不跟随主窗全局透明度。"""

    def _target_opacity(self) -> float:
        return float(self.config.get("float_opacity", 0.86))

    def _always_show(self) -> bool:
        return bool(self.config.get("float_always_show", False))

    def _log(self, reason: str) -> None:
        try:
            print(f"[FollowPanel] hide reason={reason}", flush=True)
        except Exception:
            pass

    def _close_explicit(self) -> None:
        self._watch_timer.stop()
        self._save_timer.stop()
        self._save_size()
        self.hide()
        self._log("close_button")

    def apply_theme(self, *args) -> None:
        t = tokens()
        self.setStyleSheet(f"""
            QFrame#followPanel {{ background: transparent; border: none; }}
            QFrame#fpHeader, QFrame#fpGroupRow, QFrame#fpOpacityRow {{ background: transparent; border: none; }}
            QFrame#fpBody {{ background: transparent; border: none; }}
            QLabel {{ color: {t['muted_foreground']}; font-size: 10px; background: transparent; }}
            QLabel#fpTitle {{ color: {t['foreground']}; font-size: 12px; font-weight: 700; }}
            QLabel#fpMeta {{ font-size: 9px; }}
            QFrame#fpRow {{ background: transparent; border: none; border-radius: 5px; }}
            QFrame#fpRow:hover {{ background: {t['surface_3']}; }}
            QLabel#fpStockName {{ color: {t['foreground']}; font-size: 11px; }}
            QLabel#fpStockPrice {{ color: {t['foreground']}; font-size: 10px; }}
            QLabel#fpStockPct {{ color: {t['muted_foreground']}; font-size: 10px; }}
            QPushButton#fpTool {{ background: {t['surface_3']}; color: {t['muted_foreground']};
                border: none; border-radius: 4px; font-size: 9px; padding: 0px 4px; }}
            QPushButton#fpTool:hover {{ color: {t['foreground']}; }}
            QPushButton#fpTool:checked {{ color: {t['primary']}; background: {t['selected']}; }}
            QPushButton#fpGroup {{ background: {t['surface_2']}; color: {t['foreground']};
                border: 1px solid {t['border']}; border-radius: 5px; font-size: 10px;
                padding: 0px 8px; text-align: left; }}
            QPushButton#fpGroup:hover {{ background: {t['surface_3']}; }}
            QSizeGrip {{ background: transparent; width: 14px; height: 14px; }}
        """)
        for row in self._rows.values():
            if isinstance(row, _FollowRow):
                row.update_quote(self._quotes.get(row.code), t)

    # ---------- 分组与股票行 ----------
    def _active_group(self) -> str:
        try:
            return str(self.config.watch_groups().get("active", Config.GROUP_ALL))
        except Exception:
            return Config.GROUP_ALL

    def _sync_group_button(self) -> None:
        gid = self._active_group()
        try:
            title = self.config.group_title(gid)
        except Exception:
            title = "自选"
        self.btn_group.setText(f"{title}  ▾")
        self.btn_group.setToolTip(f"当前分组：{title}（点击切换）")

    def _show_group_menu(self) -> None:
        # 菜单不跟随主窗全局透明度，而是跟随当前悬浮面板自身透明度；
        # 菜单打开期间冻结面板透明度判定，避免光标移到菜单上导致面板瞬间变全透明。
        menu = AppMenu(self, opacity=self._target_opacity())
        active = self._active_group()
        actions = {}
        for gid in self.config.group_ids():
            title = self.config.group_title(gid)
            act = menu.addAction(("✓ " if gid == active else "○ ") + title)
            actions[act] = gid
        gp = self.btn_group.mapToGlobal(self.btn_group.rect().bottomLeft())
        self._interacting = True
        self.setWindowOpacity(self._target_opacity())
        chosen = None
        try:
            chosen = menu.exec(gp)
        finally:
            self._interacting = False
            # 菜单关闭后给一个短暂保持，避免光标还停在菜单原位置时面板瞬间全透明
            self._reveal_hold_until = time.monotonic() + 0.45
            self.setWindowOpacity(self._target_opacity())
            self._tick_visibility()
        if chosen is None:
            return
        gid = actions.get(chosen)
        if gid and gid != active:
            self._switch_group(gid)

    def _switch_group(self, gid: str) -> None:
        self.config.set_active_group(gid)
        self._sync_group_button()
        self._rebuild_rows()
        bus().config_changed.emit()

    def _group_codes(self) -> list[str]:
        gid = self._active_group()
        try:
            allowed = set(self.config.group_codes(gid))
        except Exception:
            allowed = set()
        return [c for c in self.config.watchlist() if c in allowed]

    def _clear_rows(self) -> None:
        while self.bl.count():
            item = self.bl.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._rows.clear()

    def _rebuild_rows(self) -> None:
        self._clear_rows()
        t = tokens()
        codes = self._group_codes()
        if not codes:
            hint = QLabel("当前分组暂无股票")
            hint.setObjectName("fpMeta")
            hint.setAlignment(Qt.AlignCenter)
            self.bl.addWidget(hint)
            self.bl.addStretch(1)
            return
        for code in codes:
            row = _FollowRow(code, self)
            row.clicked.connect(self._open_stock)
            row.update_quote(self._quotes.get(code), t)
            self.bl.addWidget(row)
            self._rows[code] = row
        self.bl.addStretch(1)

    def _on_config_changed(self) -> None:
        self.apply_theme()
        self._sync_group_button()
        try:
            self.btn_always.setChecked(self._always_show())
        except Exception:
            pass
        cur = list(self._rows.keys())
        want = self._group_codes()
        if cur != want:
            self._rebuild_rows()
        else:
            t = tokens()
            for code, row in self._rows.items():
                if isinstance(row, _FollowRow):
                    row.update_quote(self._quotes.get(code), t)
        if self._always_show() or self._cursor_inside():
            self.setWindowOpacity(self._target_opacity())

    def _on_quotes(self, quotes: dict) -> None:
        self._quotes.update(quotes or {})
        t = tokens()
        for code, row in list(self._rows.items()):
            if isinstance(row, _FollowRow):
                row.update_quote(self._quotes.get(code), t)

    def _open_stock(self, code: str) -> None:
        # 点击股票后面板必须保持可见（光标仍在面板内），同时弹出独立走势窗
        self._interacting = False
        self._faded_logged = False
        self._reveal_hold_until = 0.0
        self.setWindowOpacity(self._target_opacity())
        self.stock_clicked.emit(code)
        if self.provider is None:
            return
        win = FloatingChartWindow(code, self.provider, self.config, self)
        self._charts.append(win)
        win.show_near(self)

    # ---------- 折叠 / 置顶 / 常显 / 透明度 ----------
    def _apply_collapsed(self) -> None:
        collapsed = bool(self.config.get("float_collapsed", False))
        self.body.setVisible(not collapsed)
        self.op_row.setVisible(not collapsed)
        self.slider.setVisible(not collapsed)
        self.group_row.setVisible(not collapsed)
        self.btn_fold.setText("▾" if collapsed else "▴")
        self.grip.setVisible(not collapsed)
        if collapsed:
            if self.height() >= self.MIN_H:
                self._expanded_h = self.height()
            m = self.layout().contentsMargins()
            h = self.HEADER_H + m.top() + m.bottom()
            self.setMinimumHeight(h)
            self.setMaximumHeight(h)
            self.resize(self.width(), h)
        else:
            self.setMinimumHeight(self.MIN_H)
            self.setMaximumHeight(16777215)
            self.resize(self.width(), max(self.MIN_H, self._expanded_h))

    def _toggle_fold(self) -> None:
        collapsed = not bool(self.config.get("float_collapsed", False))
        self.config.set("float_collapsed", collapsed)
        self._apply_collapsed()
        if not collapsed:
            self.grip.move(self.width() - self.grip.width() - 2,
                           self.height() - self.grip.height() - 2)
            self.grip.raise_()

    def _apply_pin(self) -> None:
        pinned = bool(self.config.get("float_pinned", True))
        flags = Qt.FramelessWindowHint | Qt.Tool
        if pinned:
            flags |= Qt.WindowStaysOnTopHint
        was_visible = self.isVisible()
        self.setWindowFlags(flags)
        self.btn_pin.setChecked(pinned)
        self.btn_pin.setToolTip("取消置顶" if pinned else "置顶")
        if was_visible:
            self.show()
            self.raise_()
            self.setWindowOpacity(self._target_opacity())

    def _toggle_pin(self) -> None:
        pinned = bool(self.btn_pin.isChecked())
        self.config.set("float_pinned", pinned)
        self._interacting = False
        self._apply_pin()

    def _toggle_always_show(self) -> None:
        on = bool(self.btn_always.isChecked())
        self.config.set("float_always_show", on)
        self._interacting = False
        self._faded_logged = False
        if on:
            self.setWindowOpacity(self._target_opacity())
        else:
            self._tick_visibility()

    def _on_opacity(self, v: int) -> None:
        val = round(int(v) / 100.0, 2)
        self.config.set("float_opacity", val)
        self._faded_logged = False
        self.setWindowOpacity(val)
        # 已弹出的悬浮走势窗同步跟随面板透明度
        for win in list(self._charts):
            try:
                if win is not None and win.isVisible():
                    win.setWindowOpacity(val)
            except Exception:
                pass

    # ---------- 显隐：移出立即全透明；常显时保持 ----------
    def _cursor_inside(self) -> bool:
        try:
            return self.frameGeometry().contains(QCursor.pos())
        except Exception:
            return False

    def _fade_now(self, reason: str) -> None:
        if self._always_show():
            return
        if self.windowOpacity() <= 0.001:
            return
        self.setWindowOpacity(0.0)
        if not self._faded_logged:
            self._faded_logged = True
            try:
                print(f"[FollowPanel] fade reason={reason}", flush=True)
            except Exception:
                pass

    def _tick_visibility(self) -> None:
        if not self.isVisible():
            return
        if self._charts:
            self._charts = [w for w in self._charts if w is not None and w.isVisible()]
        target = self._target_opacity()
        if self._always_show():
            if self.windowOpacity() < target - 0.01:
                self.setWindowOpacity(target)
            self._faded_logged = False
            return
        inside = self._cursor_inside() or self._interacting or time.monotonic() < self._reveal_hold_until
        if inside:
            self._faded_logged = False
            if self.windowOpacity() < target - 0.01:
                self.setWindowOpacity(target)
            return
        self._fade_now("cursor_left_immediate")

    def enterEvent(self, event):
        self._reveal_hold_until = 0.0
        self._faded_logged = False
        self.setWindowOpacity(self._target_opacity())
        super().enterEvent(event)

    def leaveEvent(self, event):
        # 移出面板范围立即全透明（不隐藏）；常显或操作中除外
        if not self._always_show() and not self._interacting and not self._cursor_inside():
            self._fade_now("leave_event_immediate")
        super().leaveEvent(event)

    def eventFilter(self, obj, event):
        """顶栏空白区域拖动悬浮面板。"""
        try:
            if obj is self.header:
                et = event.type()
                if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                    gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                    self._hdr_drag_gp = gp - self.frameGeometry().topLeft()
                    self._interacting = True
                    self.setWindowOpacity(self._target_opacity())
                    return True
                if et == QEvent.MouseMove and self._hdr_drag_gp is not None and (event.buttons() & Qt.LeftButton):
                    gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                    self.move(gp - self._hdr_drag_gp)
                    return True
                if et == QEvent.MouseButtonRelease:
                    if self._hdr_drag_gp is not None:
                        self._hdr_drag_gp = None
                        self._interacting = False
                        self._save_pos()
                        self._tick_visibility()
                        return True
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        self._interacting = True
        self.setWindowOpacity(self._target_opacity())
        if event.button() == Qt.LeftButton:
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            self._drag_pos = gp - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and (event.buttons() & Qt.LeftButton):
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            self.move(gp - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        self._interacting = False
        self._save_pos()
        self._tick_visibility()
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        try:
            self.grip.move(self.width() - self.grip.width() - 2,
                           self.height() - self.grip.height() - 2)
            self.grip.raise_()
        except Exception:
            pass
        if self.isVisible() and not bool(self.config.get("float_collapsed", False)):
            st = getattr(self, "_save_timer", None)
            if st is not None:
                st.start()

    def _save_size(self) -> None:
        try:
            if bool(self.config.get("float_collapsed", False)):
                return
            self._expanded_h = self.height()
            self.config.set("float_size", [int(self.width()), int(self.height())])
        except Exception:
            pass

    def _save_pos(self) -> None:
        try:
            self.config.set("float_pos", [int(self.x()), int(self.y())])
        except Exception:
            pass

    def show_panel(self) -> None:
        self._faded_logged = False
        if not self.isVisible():
            scr = QApplication.primaryScreen().availableGeometry()
            pos = self.config.get("float_pos", None)
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                x = max(scr.left(), min(scr.right() - self.width(), int(pos[0])))
                y = max(scr.top(), min(scr.bottom() - self.height(), int(pos[1])))
            else:
                x = scr.right() - self.width() - 10
                y = max(scr.top() + 20, (scr.height() - self.height()) // 2)
            self.move(x, y)
            self.show()
        self.raise_()
        self.setWindowOpacity(self._target_opacity())
        # 从托盘召唤时鼠标不一定在面板内：短暂保持可见，避免刚打开就透明
        self._reveal_hold_until = time.monotonic() + self.REVEAL_HOLD
        if not self._watch_timer.isActive():
            self._watch_timer.start()

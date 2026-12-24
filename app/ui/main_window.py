"""主窗口 · 学习小助手：Libra Design 深色行情终端。

布局（自上而下）：
  标题栏（品牌 + 顶部透明度滑轨 + 分时图/板块热力图/统计/设置/置顶/最大化/关闭）
  指数栏（随窗口宽度自适应 1~2 行、两行数量均衡、行内等宽铺满）
  主体：左自选 | 分时详情（可整窗隐藏/显示，与热力图同样开关模式） | 热力图
  滚动行情条（可选）
  主体：左自选面板（右侧分隔手柄可向右拉伸） | 右详情面板（可整体收拢） | 右缘板块热力图（可选）
  底部要闻滚动条 + 状态栏

交互：四边/四角拉伸（显式 resize 光标，hover 可见且不被覆盖）、标题栏拖动、全局快捷键、托盘。
"""
from __future__ import annotations

import sys
import time

from app.core.bus import bus
from app.core.config import Config, feedback_path
from app.core.hotkey import HotkeyManager, hotkey_id_from_message
from app.core.indices import index_name
from app.core.models import ChartData, KLinePoint, Quote, TradeSignal
from app.core.theme import (
    DETAIL_MAX_W, DETAIL_MIN_W, HEAT_DEFAULT_W, HEAT_MAX_W,
    HEAT_MIN_H, HEAT_MIN_W, RADIUS, SPACE, SPLIT_HIT, TITLE_H, WATCH_DEFAULT_W,
    WATCH_MAX_W, WATCH_MIN_W, apply_scheme_from_config, quote_color, tokens,
)
from app.data.provider_base import DataProvider
from app.data.provider_factory import create_provider
from app.data.refresh_manager import RefreshManager
from app.quant.engine import SignalAlertEngine
from app.quant.feedback import FeedbackStore
from app.quant.signals import QuantParams, detect_signals
from app.service.product_client import ProductClient
from app.qt_compat import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QStackedWidget, QPushButton,
    QFrame, Qt, QPoint, QTimer, QApplication, QCursor, QEvent, QSlider, QComboBox, QLineEdit,
    Signal, QSize, QPainter, QColor, QPen, QPainterPath, QRegion, QDialog,
    QObject, QThread,
)
from app.ui.about_dialog import AboutDialog
from app.ui.chart_view import K_MODES, MinuteChart
from app.ui.components import Button, EmptyState, PriceDisplay, Slider
from app.ui.follow_panel import FollowPanel
from app.ui.gestures import CloseGestureFilter
from app.ui.icons import make_icon
from app.ui.index_bar import IndexBar
from app.ui.news_ticker import NewsFetcher, NewsTicker
from app.ui.quote_widget import QuoteList, ElidedLabel, WatchColumns, WatchHeader
from app.ui.sector_dialog import SectorHeatmapPanel
from app.ui.settings_dialog import SettingsDialog
from app.ui.signal_dialog import SignalStatsDialog
from app.ui.recommend_dialog import RecommendDialog
from app.ui.theme import apply_global_opacity, apply_theme, mono_font, ui_font
from app.ui.ticker_bar import TickerBar
from app.ui.taskbar_ticker import TaskbarTicker
from app.ui.tray import TrayIcon, make_icon as make_tray_icon
from app.ui.watch_groups import WatchGroupBar

APP_NAME = "学习小助手"
EDGE = 8                     # 边缘拉伸感应区(px)
# 最小窗口宽按当前可见面板动态计算（见 _min_window_width）；这里只保留绝对下限（仅自选）
MIN_W = WATCH_MIN_W + SPACE["1"] * 2 + SPACE["2"] * 2    # 332 + 24 = 356
MIN_H = 480
DEFAULT_W, DEFAULT_H = 980, 600
DETAIL_DEFAULT_W = 560       # 分时面板首次展开的目标宽度（clamp 420~680）
DETAIL_HEADER_MIN_W = 480    # 低于该宽度时详情头部压缩间距/数值列宽
AUTO_DETAIL_W = 900          # 首次启动（尚未保存分时图开关时）自动显示分时面板的参考窗口宽度
# 用户手动拉宽/收窄窗口时自动收放面板（带滞回，避免在阈值附近反复开关）
AUTO_DETAIL_OPEN_W = 1040
AUTO_DETAIL_CLOSE_W = 980
AUTO_HEAT_OPEN_W = 1460
AUTO_HEAT_CLOSE_W = 1400
AUTO_CHART_CODE = "sh.000001"   # 自动展开分时时默认展示上证指数
SPLIT_GAP = 8
HEAT_WRAP_PAD = SPACE["2"]     # 热力图卡片与中栏/空态之间的间距

# 标题栏小宽度降级阶梯（从完整到最简；用确定性的字宽/固定尺寸公式试算，选第一档放得下的）：
# 副标题 / 透明度组显隐 / 滑轨宽 / 百分比宽 / 图标按钮尺寸 / 项间距 / 左右内边距
TITLE_TIERS = (
    {"sub": True,  "op": True,  "op_label": False,  "slider": 88, "val": 32, "btn": 32,
     "gap": SPACE["1"], "lm": SPACE["3"], "rm": SPACE["2"]},
    {"sub": False, "op": True,  "op_label": False,  "slider": 88, "val": 32, "btn": 32,
     "gap": SPACE["1"], "lm": SPACE["3"], "rm": SPACE["2"]},
    {"sub": False, "op": True,  "op_label": False, "slider": 64, "val": 32, "btn": 32,
     "gap": SPACE["1"], "lm": SPACE["2"], "rm": SPACE["2"]},
    {"sub": False, "op": False, "op_label": False, "slider": 48, "val": 28, "btn": 28,
     "gap": SPACE["1"], "lm": SPACE["2"], "rm": SPACE["1"]},
    {"sub": False, "op": False, "op_label": False, "slider": 44, "val": 28, "btn": 28,
     "gap": 2, "lm": SPACE["2"], "rm": SPACE["1"]},
    {"sub": False, "op": False, "op_label": False, "slider": 44, "val": 26, "btn": 26,
     "gap": 0, "lm": SPACE["1"], "rm": SPACE["1"]},
)

# 快捷键被占用时的备用组合（按顺序回退）
HOTKEY_FALLBACKS = {
    "toggle_mode": ["Ctrl+Alt+S", "Ctrl+Alt+Shift+S", "Ctrl+Alt+F9", "Ctrl+Shift+F9"],
}


class _ChartWorker(QObject):
    """后台执行分时/日K取数与信号计算；UI 线程只负责渲染。"""

    done = Signal(object)

    def __init__(self, provider, parent=None):
        super().__init__(parent)
        self.provider = provider
        self._daily_cache: dict[tuple, ChartData] = {}

    def run(self, req: dict) -> None:
        res = {
            "seq": req.get("seq", 0),
            "code": req.get("code", ""),
            "mode": req.get("mode", "minute"),
            "ok": False,
            "err": "数据源暂时不可达，请稍后重试或切换其他股票",
        }
        try:
            code = res["code"]
            mode = res["mode"]
            if mode in K_MODES:
                limit = int(req.get("limit", 120))
                key = (code, limit)
                data = self._daily_cache.get(key)
                if not data:
                    data = self.provider.fetch_daily_kline(code, limit=limit)
                    if data.status == "ok" and data.klines:
                        self._daily_cache[key] = data
                    else:
                        self.done.emit(res)
                        return
                res["data"] = data
            else:
                data = self.provider.fetch_minutes(code)
                sigs: list[TradeSignal] = []
                if data.points:
                    sigs = detect_signals(
                        data.points, QuantParams.from_config(req.get("quant") or {}))
                res["data"] = data
                res["sigs"] = sigs
            if getattr(res["data"], "points", None) or getattr(res["data"], "klines", None):
                res["ok"] = True
                res.pop("err", None)
        except Exception:
            pass
        self.done.emit(res)


class _ChartBridge(QObject):
    """常驻后台线程桥接：避免每次 5s 刷新在 UI 线程同步等待网络。"""

    requested = Signal(object)
    done = Signal(object)

    def __init__(self, provider, parent=None):
        super().__init__(parent)
        self._thread = QThread(self)
        self._worker = _ChartWorker(provider)
        self._worker.moveToThread(self._thread)
        self.requested.connect(self._worker.run, Qt.QueuedConnection)
        self._worker.done.connect(self._on_worker_done, Qt.QueuedConnection)
        self._thread.start()
        self._busy = False
        self._seq = 0

    @property
    def busy(self) -> bool:
        return self._busy

    def request(self, code: str, mode: str, limit: int,
                quant: dict) -> int:
        self._seq += 1
        self._busy = True
        self.requested.emit({
            "seq": self._seq, "code": code, "mode": mode,
            "limit": limit, "quant": quant,
        })
        return self._seq

    def _on_worker_done(self, res: dict) -> None:
        self._busy = False
        self.done.emit(res)

    def shutdown(self) -> None:
        try:
            self.requested.disconnect(self._worker.run)
        except Exception:
            pass
        try:
            self._thread.quit()
            if not self._thread.wait(3000):
                # 后台仍在等网络：进程即将退出，不跨线程析构运行中的 QObject
                self._thread.setParent(None)
                self._worker.setParent(None)
        except Exception:
            pass


class VGrip(QWidget):
    """自选面板右侧的竖直分隔手柄：6px 透明命中区，hover/拖动显示强调线 + ew-resize。"""

    moved = Signal(int)
    released = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("splitHandle")
        self.setFixedWidth(SPLIT_HIT)
        self.setCursor(Qt.SplitHCursor)
        self.setMouseTracking(True)
        self._x0 = None
        self._hover = False
        self._dragging = False

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        if not (self._hover or self._dragging):
            return
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(t["primary"]), 2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        x = self.width() / 2.0
        p.drawLine(int(x), SPACE["2"], int(x), self.height() - SPACE["2"])
        p.end()

    @staticmethod
    def _gx(event) -> int:
        try:
            return int(event.globalPosition().x()) if hasattr(event, "globalPosition") else int(event.globalPos().x())
        except Exception:
            return int(QCursor.pos().x())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._x0 = self._gx(event)
            self._dragging = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._x0 is not None and (event.buttons() & Qt.LeftButton):
            x = self._gx(event)
            dx = x - self._x0
            if dx:
                self._x0 = x
                self.moved.emit(dx)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._x0 is not None and event.button() == Qt.LeftButton:
            self._x0 = None
            self._dragging = False
            self.update()
            self.released.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class GhostOpacitySlider(QFrame):
    """主窗 0% 透明时，在鼠标进入窗口范围处显示的 30% 透明度滑块浮窗。"""

    def __init__(self, parent=None):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setObjectName("ghostOpacity")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(118, 28)
        self.setWindowOpacity(0.30)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 8, 0)
        lay.setSpacing(0)
        self.slider = Slider(0, 0, 100, self)
        self.slider.setObjectName("ghostOpacitySlider")
        self.slider.setFixedWidth(96)
        self.slider.setFixedHeight(16)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.setToolTip("窗口透明度（0%–100%）")
        lay.addWidget(self.slider)


class MainWindow(QMainWindow):
    def __init__(self, config: Config, provider: DataProvider):
        super().__init__()
        self.config = config
        self.provider = provider
        self._drag_pos: QPoint | None = None
        self._resize_edge: str | None = None
        self._resize_start_geom = None
        self._resize_start_pos: QPoint | None = None
        self._chart_code: str | None = None
        self._chart_name: str = ""
        self._detail_visible = True     # 分时面板显隐（与标题栏分时图按钮 / 配置 chart_panel 同步）
        self._quitting = False
        self._quotes_cache: dict[str, Quote] = {}
        self._reco_cache: list[dict] = []
        self._leading_cache: list[dict] = []
        self._recommend_dialog = None
        self._cursor_widget = None
        self._cursor_restore = None
        self._status_level = "ok"
        self._status_text = "连接中…"
        self._win_flags_key = None
        self._win_mode_key = None
        self._win_top_key = None
        self._hotkey_notified = False
        self._hotkey_note = ""
        self._shown_once = False
        self._watch_width = self._clamp_watch_width(config.get("watch_width", WATCH_DEFAULT_W))
        self._detail_width = int(DETAIL_DEFAULT_W)
        self._heat_width = int(config.get("heat_width", HEAT_DEFAULT_W) or HEAT_DEFAULT_W)
        self._heat_height = int(config.get("heat_height", 0) or 0)
        self._heat_open = False
        self._heat_closed_w = None        # 兼容字段（旧版分时关闭后的热力图宽度）
        self._in_layout = False
        self._auto_sizing = False
        self._panel_auto_busy = False
        self._manual_heat_lock = False
        self._panels_ready = False
        self._defer_visibility = True   # 构造期间跳过子树 show，首帧后统一应用
        self._width_save_timer = QTimer(self)
        self._width_save_timer.setSingleShot(True)
        self._width_save_timer.setInterval(300)
        self._width_save_timer.timeout.connect(self._save_watch_width)
        self._opacity_save_timer = QTimer(self)
        self._opacity_save_timer.setSingleShot(True)
        self._opacity_save_timer.setInterval(450)
        self._opacity_save_timer.timeout.connect(self._save_opacity)
        # 0% 透明度下的救援滑块：鼠标进入窗口即显示（浮窗自身 30% 透明）
        self._ghost_slider = GhostOpacitySlider(self)
        self._ghost_slider.slider.valueChanged.connect(self._on_ghost_opacity)
        self._ghost_check = QTimer(self)
        self._ghost_check.setInterval(120)
        self._ghost_check.timeout.connect(self._sync_ghost_slider)
        self._ghost_check.start()
        self._chart_timer = QTimer(self)
        self._chart_timer.timeout.connect(self._refresh_chart)
        self._chart_timer.setInterval(max(5, int(config.get("refresh_interval", 5))) * 1000)
        # 图表后台线程使用独立数据源实例，避免与行情刷新线程共享可变状态
        self._chart_bridge = _ChartBridge(create_provider(config), self)
        self._chart_bridge.done.connect(self._on_chart_loaded)
        self._chart_fail_until = 0.0      # 失败后 30s 冷却，避免每 5s 反复撞失败接口
        self._chart_seq = 0               # 手动切换时递增，丢弃过期响应

        apply_scheme_from_config(config)
        self._build_ui()
        # 任务栏按钮/窗口图标与托盘图标保持一致
        self.setWindowIcon(make_tray_icon())
        self._apply_window_flags()
        self.setMinimumSize(MIN_W, MIN_H)
        self._restore_geometry()
        self._init_chart_panel()
        self._panels_ready = True
        self._apply_min_width()
        self._apply_layout_widths()
        # 启动时按当前窗口宽度决定面板，不再反向改写用户保存的窗口宽度
        self._auto_adjust_panels()
        self._adapt_title_bar()
        self._wire_signals()

        # 应用级事件过滤器：任意子控件 hover 到窗口边缘时都显示正确拉伸光标
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._enable_mouse_tracking()

        self.feedback = FeedbackStore(feedback_path())
        self.service_core = None       # P5：可选本地服务，默认不启动
        self.service_server = None
        # 产品统一入口：桌面端所有展示只走 ProductClient。
        # 无论是否开启 HTTP 服务，都先建一个本地 ServiceCore 作为数据门面，
        # 否则 core=None 时推荐/领先/五分区全部走空态，推荐看板看起来"无法使用"。
        try:
            from app.service.core import ServiceCore
            from app.layers.core_position import CorePositionLayer
            self.service_core = ServiceCore(config, provider, self.feedback)
            # 注入底仓纪律层：技术看板"仓位纪律与风控"分区据此显示规则，
            # 未注入时 core_layer=None 导致整个分区空态（看起来像"无数据"）。
            self.service_core.attach_layers(core_layer=CorePositionLayer(),
                                            data_fresh=True,
                                            data_note="底仓规则为默认风险偏好，非实时统计")
        except Exception:
            self.service_core = None
        self.product_client = ProductClient(core=self.service_core)
        if config.get("service_enabled", False):
            try:
                from app.service.http_server import ServiceConfig, start_server
                srv_cfg = ServiceConfig(
                    port=int(config.get("service_port", 8765) or 8765),
                    token=str(config.get("service_token", "") or ""),
                )
                self.service_server = start_server(self.service_core, srv_cfg)
            except Exception:
                self.service_server = None
        self.signal_engine = SignalAlertEngine(provider, config, self.feedback)
        self.refresh = RefreshManager(provider, config, self.signal_engine)
        self.tray = TrayIcon(self)
        self._wire_tray()
        self.tray.show()
        try:
            self.tray.set_scheme(config.get("color_scheme", "classic"))
        except Exception:
            pass

        self.hotkeys = HotkeyManager()
        self._register_hotkeys()

        # 悬浮面板/任务栏滚动条含较多子控件，延迟到首帧后创建，避免占用启动时间
        self.follow_panel = None
        self.taskbar_ticker = None
        self._deferred_panels_done = False


    # ---------- 尺寸工具 ----------
    @staticmethod
    def _clamp_watch_width(value) -> int:
        try:
            v = int(round(float(value)))
        except (TypeError, ValueError):
            v = WATCH_DEFAULT_W
        return max(WATCH_MIN_W, min(WATCH_MAX_W, v))

    # ---------- UI 构建 ----------
    def _build_ui(self) -> None:
        t = tokens()
        central = QWidget()
        central.setObjectName("central")
        central.setMouseTracking(True)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(SPACE["1"], SPACE["1"], SPACE["1"], SPACE["1"])  # 外围留出拉伸感应带
        root.setSpacing(0)
        self._root_lay = root

        shell = QFrame()
        shell.setObjectName("shell")
        shell.setMouseTracking(True)
        shell_lay = QVBoxLayout(shell)
        shell_lay.setContentsMargins(0, 0, 0, 0)
        shell_lay.setSpacing(0)
        root.addWidget(shell)

        # ---- 标题栏（44px，可拖动；小宽度逐级收起次要控件，防止内容重叠） ----
        title = QFrame()
        title.setObjectName("titleBar")
        title.setFixedHeight(TITLE_H)
        title.setMouseTracking(True)
        self._title_bar = title
        tl = QHBoxLayout(title)
        self._tb_lay = tl
        tl.setContentsMargins(SPACE["3"], 0, SPACE["2"], 0)
        tl.setSpacing(SPACE["1"])
        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(0)
        self.lbl_title = QLabel(APP_NAME)
        self.lbl_title.setObjectName("title")
        self.lbl_title.setFont(ui_font(11, bold=True))
        self.lbl_title.setFixedHeight(20)
        self.lbl_subtitle = QLabel("行情终端 · 实时盯盘")
        self.lbl_subtitle.setObjectName("brandTag")
        self.lbl_subtitle.setFont(ui_font(8))
        self.lbl_subtitle.setFixedHeight(14)
        title_box.addStretch(1)
        title_box.addWidget(self.lbl_title)
        title_box.addWidget(self.lbl_subtitle)
        title_box.addStretch(1)
        tl.addLayout(title_box)
        tl.addSpacing(SPACE["2"])   # 标题与透明度组之间保留固定间距，窄窗不贴在一起
        tl.addStretch(1)

        # 透明度控件组（小宽度下先隐文字、再缩滑轨、最后整体隐藏，见 _adapt_title_bar）
        op_box = QWidget(title)
        op_box.setObjectName("titleOpacity")
        op_box.setMouseTracking(True)
        op_lay = QHBoxLayout(op_box)
        op_lay.setContentsMargins(0, 0, 0, 0)
        op_lay.setSpacing(SPACE["1"])
        # 不再显示“透明”文字：滑轨 + 右侧百分比 + tooltip 已足够表达
        self.slider_opacity = Slider(94, 0, 100, title)
        self.slider_opacity.setObjectName("opacitySlider")
        self.slider_opacity.setFixedWidth(88)
        self.slider_opacity.setFixedHeight(16)
        self.slider_opacity.setFocusPolicy(Qt.NoFocus)
        self.slider_opacity.setToolTip("窗口透明度（0%–100%）")
        op_val = int(round(float(self.config.get("opacity", 0.94)) * 100))
        self.slider_opacity.setValue(max(0, min(100, op_val)))
        self.slider_opacity.valueChanged.connect(self._on_opacity_changed)
        self.slider_opacity.sliderReleased.connect(self._save_opacity)
        self.lbl_opacity = QLabel(f"{self.slider_opacity.value()}%", op_box)
        self.lbl_opacity.setObjectName("titleMeta")
        self.lbl_opacity.setFixedWidth(32)
        self.lbl_opacity.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        op_lay.addWidget(self.slider_opacity)
        op_lay.addWidget(self.lbl_opacity)
        self._op_box = op_box
        tl.addWidget(op_box)

        # 右侧图标按钮统一：32×32、图标 16px、ghost 变体、hover --card
        def _tb(icon_name: str, tip: str, checkable: bool = False, danger: bool = False):
            b = Button("", variant="icon", parent=self)
            b.setFixedSize(32, 32)
            b.setIcon(make_icon(icon_name, size=16))
            b.setIconSize(QSize(16, 16))
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setCheckable(bool(checkable))
            b.setFocusPolicy(Qt.NoFocus)      # 标题栏图标按钮不抢焦点（避免启动时出现蓝色焦点环）
            if danger:
                b.setProperty("danger", "true")
            return b

        self.btn_chart = _tb("chart", "分时图（隐藏 / 显示整个分时窗口）", checkable=True)
        self.btn_chart.clicked.connect(self.toggle_chart_panel)
        self.btn_sector = _tb("heatmap", "板块热力图（停靠右侧，可收起）", checkable=True)
        self.btn_sector.clicked.connect(self.toggle_sector)
        self.btn_stats = _tb("stats", "研究面板（默认关闭，需显式开启研究模式）")
        self.btn_stats.clicked.connect(self.open_signal_stats)
        self.btn_recommend = _tb("alert", "推荐与领先预警看板")
        self.btn_recommend.clicked.connect(self.open_recommend_panel)
        self.btn_settings = _tb("settings", "设置")
        self.btn_settings.clicked.connect(self.open_settings)
        self.btn_top = _tb("pin", "窗口置顶", checkable=True)
        self.btn_top.setChecked(bool(self.config.get("always_on_top", True)))
        self.btn_top.toggled.connect(self._on_top_btn)
        self.btn_max = _tb("maximize", "最大化窗口")
        self.btn_max.clicked.connect(self._toggle_maximize)
        self.btn_close = _tb("close", "关闭到托盘", danger=True)
        self.btn_close.clicked.connect(self.hide)
        self._tb_buttons = [self.btn_chart, self.btn_sector, self.btn_stats, self.btn_recommend,
                            self.btn_settings, self.btn_top, self.btn_max, self.btn_close]
        for b in self._tb_buttons:
            tl.addWidget(b)
        shell_lay.addWidget(title)

        # ---- 指数网格（动态均衡列数） ----
        self.index_bar = IndexBar(self.config)
        shell_lay.addWidget(self.index_bar)

        # ---- 滚动行情条（可选） ----
        self.ticker = TickerBar(self.config)
        self.ticker.rebuild_items()
        self.ticker.setVisible(bool(self.config.get("ticker_enabled", True)))
        shell_lay.addWidget(self.ticker)

        # ---- 主体：左自选 | 分隔手柄 | 右详情 | 右缘板块热力图 ----
        split = QWidget()
        split.setMouseTracking(True)
        sl = QHBoxLayout(split)
        sl.setContentsMargins(SPACE["2"], SPACE["2"], SPACE["2"], SPACE["2"])
        sl.setSpacing(0)
        self._split = split

        # 左侧自选面板（宽度可由分隔手柄向右拉伸）
        self.watch_panel = QFrame()
        self.watch_panel.setObjectName("watchPanel")
        self.watch_panel.setFixedWidth(self._watch_width)
        wl = QVBoxLayout(self.watch_panel)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(0)
        self.watch_cols = WatchColumns(self.config)
        self.quote_list = QuoteList(self.config, cols=self.watch_cols)
        self.watch_header = WatchHeader(self.watch_cols)
        self.watch_groups = WatchGroupBar(self.config)
        self.watch_groups.setFixedWidth(self._watch_width)
        self.watch_groups.group_changed.connect(self.quote_list.set_active_group)
        self.watch_groups.groups_changed.connect(self.quote_list.rebuild)
        self.watch_header.sort_requested.connect(self.quote_list.cycle_sort)
        self.quote_list.sort_changed.connect(self.watch_header.set_sort_mode)
        self.quote_list.attach_header(self.watch_header)
        wl.addWidget(self.watch_groups)
        wl.addWidget(self.watch_header)
        wl.addWidget(self.quote_list, 1)
        footer = QFrame()
        footer.setObjectName("watchFooter")
        footer.setFixedHeight(36)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(SPACE["3"], SPACE["1"], SPACE["2"], SPACE["1"])
        fl.setSpacing(SPACE["2"])
        fl.addStretch(1)
        btn_add = Button("＋ 添加股票", variant="ghost")
        btn_add.setFixedHeight(24)
        btn_add.clicked.connect(lambda: self.quote_list._add_stock())
        fl.addWidget(btn_add)
        wl.addWidget(footer)
        sl.addWidget(self.watch_panel, 0)

        self.split_grip = VGrip(self)
        self.split_grip.moved.connect(self._on_watch_resize)
        self.split_grip.released.connect(self._save_watch_width)
        sl.addWidget(self.split_grip, 0)

        # 右侧详情面板（可整体收拢）
        self.detail_panel = QFrame()
        self.detail_panel.setObjectName("detailPanel")
        dl = QVBoxLayout(self.detail_panel)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(0)

        header = QFrame()
        header.setObjectName("detailHeader")
        header.setFixedHeight(54)
        header.setMouseTracking(True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(SPACE["3"], 0, SPACE["2"], 0)
        hl.setSpacing(SPACE["2"])
        self._detail_header_lay = hl

        # 名称 / 代码层级：名称大而亮，代码小而灰
        self.lbl_symbol = ElidedLabel("暂无选中股票", t["muted_foreground"], self)
        self.lbl_symbol.setFont(ui_font(12, bold=True))
        self.lbl_symbol_code = QLabel("")
        self.lbl_symbol_code.setFont(mono_font(8))
        self.lbl_symbol_code.setStyleSheet(f"color:{t['muted_foreground']};")
        self.lbl_symbol_code.setFixedHeight(16)
        left_box = QWidget()
        ll = QVBoxLayout(left_box)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(1)
        self.lbl_symbol.setFixedHeight(22)
        ll.addStretch(1)
        ll.addWidget(self.lbl_symbol)
        ll.addWidget(self.lbl_symbol_code)
        ll.addStretch(1)
        hl.addWidget(left_box, 1)

        # 现价（大号等宽粗体） + 涨幅胶囊（弱底、语义色）
        self.lbl_detail_price = PriceDisplay("--", size=15, bold=True, width=92, parent=self)
        self.lbl_detail_price.set_token_color(t["flat"])
        hl.addWidget(self.lbl_detail_price, 0)

        self.pct_chip = QFrame(self)
        self.pct_chip.setObjectName("pctChip")
        self.pct_chip.setFixedHeight(26)
        pcl = QHBoxLayout(self.pct_chip)
        pcl.setContentsMargins(SPACE["2"], 0, SPACE["2"], 0)
        pcl.setSpacing(0)
        self._pct_chip_lay = pcl
        self.lbl_detail_pct = PriceDisplay("--", size=10, bold=True, width=56, parent=self.pct_chip)
        self.lbl_detail_pct.set_token_color(t["flat"])
        pcl.addWidget(self.lbl_detail_pct)
        self._style_pct_chip(None)
        hl.addWidget(self.pct_chip, 0)

        # 周期按钮：分段胶囊（分时 / 日K / 月K / 季K / 年K）
        seg = QFrame(self)
        seg.setObjectName("segCapsule")
        seg.setFixedHeight(32)
        sgl = QHBoxLayout(seg)
        sgl.setContentsMargins(2, 2, 2, 2)
        sgl.setSpacing(2)
        self._seg_lay = sgl
        self._mode_buttons = {}
        for mode, label in (("minute", "分时"), ("day", "日K"), ("month", "月K"),
                            ("quarter", "季K"), ("year", "年K")):
            b = Button(label, variant="mode", parent=seg)
            b.setCheckable(True)
            b.setFixedHeight(28)
            b.clicked.connect(lambda _checked=False, m=mode: self._switch_mode(m))
            self._mode_buttons[mode] = b
            sgl.addWidget(b)
        self.btn_minute = self._mode_buttons["minute"]
        self.btn_day = self._mode_buttons["day"]
        # 10px 粗体下按字符估算，避免首次字体测宽阻塞启动
        text_w = max(sum(13 if ord(ch) > 127 else 8 for ch in t)
                     for t in ("分时", "日K", "月K", "季K", "年K"))
        self._mode_w_wide = max(42, text_w + 18)
        self._mode_w_narrow = max(36, text_w + 10)
        for b in self._mode_buttons.values():
            b.setFixedWidth(self._mode_w_wide)
        self.btn_minute.setChecked(True)
        hl.addWidget(seg, 0)

        self.btn_chart_close = Button("", variant="icon", parent=self)
        self.btn_chart_close.setFixedSize(28, 28)
        self.btn_chart_close.setIcon(make_icon("close", size=16))
        self.btn_chart_close.setIconSize(QSize(16, 16))
        self.btn_chart_close.setToolTip("收起走势面板（右键 / 下滑 / Esc）")
        self.btn_chart_close.clicked.connect(self.close_chart)
        hl.addWidget(self.btn_chart_close, 0)
        self.detail_header = header
        dl.addWidget(header)

        self.detail_stack = QStackedWidget()
        placeholder = EmptyState(
            "chart", "选择左侧自选股",
            "点击自选股或指数，查看分时与日K走势；滚轮可切换列表",
            self, bare=False,
        )
        self.chart = MinuteChart()
        self._chart_gesture = CloseGestureFilter(self)
        self._chart_gesture.attach(self.chart, header)
        self._chart_gesture.triggered.connect(self.close_chart)
        # 加入 QStackedWidget 会一次性触发该子树的样式/字体初始化（~0.2s/个），
        # 延迟到首帧之后完成，避免占用启动时间；窗口显示后用户点击前已完成。
        self._detail_placeholder = placeholder
        self._detail_stack_ready = False
        QTimer.singleShot(0, self._finish_detail_stack)
        dl.addWidget(self.detail_stack, 1)
        sl.addWidget(self.detail_panel, 0)

        # 右缘：板块网格热力图（停靠右侧列，可手动缩放、可收起）
        self.heat_wrap = QWidget(split)
        self.heat_wrap.setObjectName("heatWrap")
        self.heat_wrap.setMouseTracking(True)
        self.sector_panel = SectorHeatmapPanel(self.heat_wrap)
        self.sector_panel.closed.connect(self._on_heatmap_closed)
        self.sector_panel.resized.connect(self._on_heat_resized)
        show_heat = bool(self.config.get("sector_heatmap", False))
        self._heat_open = show_heat
        self.heat_wrap.setVisible(show_heat)
        self.heat_wrap.installEventFilter(self)
        self.sector_panel.setVisible(show_heat)
        self.btn_sector.setChecked(show_heat)
        sl.addWidget(self.heat_wrap, 0)
        shell_lay.addWidget(split, 1)

        # ---- 底部要闻滚动条（重磅 / 重要消息） ----
        self.news_ticker = NewsTicker()
        shell_lay.addWidget(self.news_ticker)
        self._news_fetcher = NewsFetcher(self)
        self._news_fetcher.done.connect(self._on_news_loaded)
        self._news_timer = QTimer(self)
        self._news_timer.setInterval(60000)
        self._news_timer.timeout.connect(self._refresh_news)
        self._news_timer.start()
        QTimer.singleShot(1200, self._refresh_news)

        # ---- 底部状态栏 ----
        bar = QFrame()
        bar.setObjectName("statusBar")
        bar.setFixedHeight(24)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(SPACE["3"], 0, SPACE["3"], 0)
        bl.setSpacing(SPACE["2"])
        self.lbl_status = QLabel("连接中…")
        self.lbl_status.setObjectName("status")
        self.lbl_status.setFont(ui_font(9))
        self.lbl_status.setStyleSheet(f"color:{t['muted']};")
        self.lbl_status.setMinimumWidth(1)
        bl.addWidget(self.lbl_status, 1)
        shell_lay.addWidget(bar)

        # 股票行控件（每行 ~12 个子控件）加入列表会触发一次性样式/字体初始化，
        # 延迟到首帧之后填充，窗口先出来；用户点击前已填充完成。
        QTimer.singleShot(0, self.quote_list.rebuild)
        if show_heat:
            QTimer.singleShot(1500, self._start_heatmap)
        self._apply_layout_widths()

    def _finish_detail_stack(self) -> None:
        if getattr(self, "_detail_stack_ready", False):
            return
        self._detail_stack_ready = True
        self.detail_stack.addWidget(self._detail_placeholder)   # 0
        self.detail_stack.addWidget(self.chart)                 # 1
        self.detail_stack.setCurrentIndex(0 if not self._chart_code else 1)

    def _finish_deferred_panels(self) -> None:
        if getattr(self, "_deferred_panels_done", False):
            return
        self._deferred_panels_done = True
        self.follow_panel = FollowPanel(self.config, self.provider, None)
        self.taskbar_ticker = TaskbarTicker(self.config)
        self.taskbar_ticker.stocks_changed.connect(self._on_taskbar_stocks_changed)
        self.apply_display_mode()

    def _start_heatmap(self) -> None:
        try:
            if self.sector_panel.isVisible():
                self.sector_panel.show_panel()
        except Exception:
            pass

    def _apply_style(self) -> None:
        apply_scheme_from_config(self.config)
        apply_theme()

    # ---------- 最大化 / 还原 ----------
    def _toggle_maximize(self) -> None:
        try:
            if self.isMaximized():
                self.showNormal()
            else:
                self.showMaximized()
        except Exception:
            pass
        self._sync_max_state()

    def _sync_max_state(self) -> None:
        """最大化时去掉外围拉伸留白（避免 4px 桌面缝隙），并同步按钮图标/提示。"""
        try:
            maxed = bool(self.isMaximized())
            lay = getattr(self, "_root_lay", None)
            if lay is not None:
                m = 0 if maxed else SPACE["1"]
                lay.setContentsMargins(m, m, m, m)
            btn = getattr(self, "btn_max", None)
            if btn is not None:
                tip = "还原窗口" if maxed else "最大化窗口"
                btn.setIcon(make_icon("restore" if maxed else "maximize", size=16))
                btn.setIconSize(QSize(16, 16))
                btn.setToolTip(tip)
                btn.setAccessibleName(tip)
            if maxed:
                self._resize_edge = None
                self._drag_pos = None
                self._restore_hover_cursor()
            self._apply_layout_widths()
        except Exception:
            pass

    def changeEvent(self, event) -> None:
        try:
            if event.type() == QEvent.WindowStateChange:
                self._sync_max_state()
                # 主窗最小化时二级面板（设置/统计/技术看板）一起隐藏，
                # 恢复时再显示回来，避免主窗没了但弹窗还飘在桌面上。
                if self.isMinimized():
                    self._hide_dialogs_for_minimize()
                elif getattr(self, "_dialogs_hidden_by_minimize", None):
                    self._restore_dialogs_after_minimize()
        except Exception:
            pass
        super().changeEvent(event)

    def _dialogs_for_minimize(self) -> list:
        return [getattr(self, attr, None) for attr in
                ("_settings_dialog", "_signal_dialog", "_recommend_dialog")]

    def _hide_dialogs_for_minimize(self) -> None:
        hidden = []
        for dlg in self._dialogs_for_minimize():
            if dlg is not None and dlg.isVisible():
                hidden.append(dlg)
                dlg.hide()
        self._dialogs_hidden_by_minimize = hidden

    def _restore_dialogs_after_minimize(self) -> None:
        for dlg in getattr(self, "_dialogs_hidden_by_minimize", []) or []:
            try:
                if dlg is not None:
                    dlg.show()
                    dlg.raise_()
            except Exception:
                pass
        self._dialogs_hidden_by_minimize = []

    # ---------- 窗口行为 ----------
    def _native_set_topmost(self, top: bool) -> bool:
        """Windows 原生置顶切换：不动 Qt 窗口标志，避免 setWindowFlags 重建窗口导致闪烁。"""
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            hwnd = ctypes.c_void_p(int(self.winId()))
            user32 = ctypes.windll.user32
            # 必须声明 64 位句柄签名，否则 ctypes 默认按 32 位 int 截断导致调用失败
            user32.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ]
            user32.SetWindowPos.restype = ctypes.c_bool
            hwnd_topmost, hwnd_notopmost = -1, -2
            swp_nomove, swp_nosize, swp_noactivate = 0x0002, 0x0001, 0x0010
            return bool(user32.SetWindowPos(
                hwnd, ctypes.c_void_p(hwnd_topmost if top else hwnd_notopmost),
                0, 0, 0, 0, swp_nomove | swp_nosize | swp_noactivate,
            ))
        except Exception:
            return False

    def _apply_window_flags(self) -> None:
        mode = self.config.display_mode() if hasattr(self.config, "display_mode") else "window"
        top = bool(self.config.get("always_on_top", True))
        opacity = float(self.config.get("opacity", 0.94))
        # 无条件同步全局透明度：旧逻辑用 self.windowOpacity() 与配置比较，
        # 但主窗自身可能在 ghost/构造阶段被单独设过值，导致条件不满足，
        # 全局 _GLOBAL_OPACITY 停留在模块默认 0.94，tooltip 等顶层浮层跟着锁定旧值。
        apply_global_opacity(opacity)

        # 仅显示模式（托盘窗 / 悬浮窗）变化才重建窗口；置顶状态走原生 API，不再闪烁
        if mode == getattr(self, "_win_mode_key", None):
            if top != getattr(self, "_win_top_key", None):
                if not self._native_set_topmost(top):
                    flags = Qt.FramelessWindowHint | (Qt.Tool if mode == "float" else 0)
                    if top:
                        flags |= Qt.WindowStaysOnTopHint
                    was_visible = self.isVisible()
                    self.setWindowFlags(flags)
                    if was_visible:
                        self.show()
                self._win_top_key = top
            return

        was_visible = self.isVisible()
        was_max = self.isMaximized()
        self._win_mode_key = mode
        self._win_top_key = top
        flags = Qt.FramelessWindowHint
        if top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self._apply_rounded_mask()
        if was_max:
            self.showMaximized()
        elif was_visible:
            self.show()
        # 重建后补一次原生置顶，确保 Qt 标志与系统状态一致
        QTimer.singleShot(0, lambda: self._native_set_topmost(top))

    def _restore_geometry(self) -> None:
        g = self.config.get("window", {}) or {}
        w = max(MIN_W, int(g.get("width", DEFAULT_W)))
        h = max(MIN_H, int(g.get("height", DEFAULT_H)))
        x = int(g.get("x", 80))
        y = int(g.get("y", 70))
        self.setGeometry(x, y, w, h)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_rounded_mask()
        if not self._shown_once:
            self._shown_once = True
            QTimer.singleShot(0, self._register_hotkeys)
            # 首次显示时字体/布局度量才最终确定，延迟重算标题栏档位，
            # 避免默认宽度下仍按初始化时的旧度量显示透明度滑轨而与标题重叠。
            QTimer.singleShot(0, self._adapt_title_bar)
            QTimer.singleShot(120, self._adapt_title_bar)
            # 行情线程延后到首帧之后启动：首次网络探测不占用启动时间
            QTimer.singleShot(60, self.refresh.start)
            QTimer.singleShot(0, lambda: apply_theme(full=True))
            def _finish_visibility():
                self._defer_visibility = False
                self._apply_layout_widths()
            QTimer.singleShot(0, _finish_visibility)
            QTimer.singleShot(0, self._finish_deferred_panels)

    def hideEvent(self, event):
        self._restore_hover_cursor()
        try:
            self.quote_list._hover.hide_card()
        except Exception:
            pass
        try:
            self.sector_panel.heatmap._hide_tip()
        except Exception:
            pass
        super().hideEvent(event)

    def closeEvent(self, event):
        if self._quitting:
            event.accept()
            return
        event.ignore()
        self.hide()
        self.tray.notify(APP_NAME, "已最小化到托盘，单击图标可恢复。")

    # ---------- 鼠标跟踪（拉伸光标：显式声明且不被覆盖） ----------
    def _enable_mouse_tracking(self, root=None) -> None:
        root = root or self
        try:
            root.setMouseTracking(True)
            for w in root.findChildren(QWidget):
                try:
                    w.setMouseTracking(True)
                except Exception:
                    pass
        except Exception:
            pass

    @staticmethod
    def _ev_gp(event) -> QPoint:
        try:
            if hasattr(event, "globalPosition"):
                return event.globalPosition().toPoint()
            return event.globalPos()
        except Exception:
            return QCursor.pos()

    def _apply_hover_cursor(self, edge: str | None, gp: QPoint) -> None:
        """只在鼠标下的控件上设置边缘光标；恢复时按其原始显式光标/未设置还原。

        修复：旧实现会把主窗口自身 cursor 设为拉伸光标后，再保存子控件“继承来的
        光标形状”，导致子控件被永久污染成上下箭头（整页 ns-resize）。
        """
        cur = self._cursor_for_edge(edge)
        if cur is None:
            self._restore_hover_cursor()
            return
        local = self.mapFromGlobal(gp)
        w = self.childAt(local) if self.rect().contains(local) else None
        if w is None:
            w = QApplication.widgetAt(gp)
        if w is None or w.window() is not self:
            self._restore_hover_cursor()
            return
        if w is not self._cursor_widget:
            self._restore_hover_cursor()
            had = bool(w.testAttribute(Qt.WA_SetCursor))
            old = w.cursor().shape() if had else None
            self._cursor_widget = w
            self._cursor_restore = (had, old)
            w.setCursor(cur)
        elif w.cursor().shape() != cur:
            w.setCursor(cur)

    def _restore_hover_cursor(self) -> None:
        w = self._cursor_widget
        info = self._cursor_restore
        self._cursor_widget = None
        self._cursor_restore = None
        if w is None:
            return
        try:
            if info and info[0] and info[1] is not None:
                w.setCursor(info[1])
            else:
                w.unsetCursor()
        except Exception:
            try:
                w.unsetCursor()
            except Exception:
                pass

    # 兼容旧调用
    def _clear_hover_cursor(self) -> None:
        self._restore_hover_cursor()

    def _handle_escape(self, obj) -> bool:
        """ESC 层级退出：最上层弹窗 → 最大化还原 → 热力图 → 分时 → 隐藏到托盘。"""
        try:
            app = QApplication.instance()
            if app is None:
                return False
            popup = app.activePopupWidget()
            if popup is not None and popup is not self:
                return False          # 菜单/下拉弹层自行处理 ESC
            skip_names = ("followPanel", "taskbarTicker", "ghostOpacity")
            # 1) 当前最上层弹窗（模态优先，其次活动窗口/事件所属窗口）
            target = app.activeModalWidget()
            if target is None:
                active = app.activeWindow()
                if active is not None and active is not self and active.window() is not self:
                    target = active
            if target is None and isinstance(obj, QWidget):
                w = obj.window()
                if w is not None and w is not self:
                    target = w
            # 活动窗口是主窗时，仍优先关闭可见的应用弹窗（最上层）
            if target is None or target is self:
                cands = []
                for w in app.topLevelWidgets():
                    try:
                        if w is self or not w.isVisible():
                            continue
                        if getattr(w, "objectName", lambda: "")() in skip_names:
                            continue
                        if isinstance(w, QDialog) or w.__class__.__name__ == "FloatingChartWindow":
                            cands.append(w)
                    except Exception:
                        pass
                if cands:
                    act = next((w for w in cands if w.isActiveWindow()), None)
                    target = act if act is not None else cands[-1]
            if target is not None and target is not self:
                name = getattr(target, "objectName", lambda: "")()
                if name not in skip_names:
                    if hasattr(target, "reject"):
                        target.reject()
                    else:
                        target.close()
                    return True
            # 2) 最大化窗口还原为小窗口
            if self.isMaximized():
                self.showNormal()
                return True
            # 3) 热力图面板
            if self._heat_visible():
                self._set_heat_auto(False)
                return True
            # 4) 分时面板
            if getattr(self, "_detail_visible", False):
                self.close_chart()
                return True
            # 5) 小窗口最后隐藏到托盘
            if self.isVisible():
                self.hide()
                return True
        except Exception:
            pass
        return False

    def eventFilter(self, obj, event):
        """应用级过滤器：标题栏拖动 + 四边/四角拉伸 + hover resize 光标 + 全局 ESC 层级退出。"""
        et = event.type()
        if et == QEvent.KeyPress:
            key = getattr(event, "key", lambda: None)()
            mods = getattr(event, "modifiers", lambda: Qt.NoModifier)()
            if key == Qt.Key_Escape:
                if self._handle_escape(obj):
                    return True
                return super().eventFilter(obj, event)
            # Ctrl+F：进入添加股票面板（输入框内不拦截，避免影响文本查找）
            if key == Qt.Key_F and (mods & Qt.ControlModifier) and not isinstance(obj, QLineEdit):
                from app.ui.add_symbol_dialog import AddSymbolDialog
                if any(isinstance(w, AddSymbolDialog) and w.isVisible()
                       for w in QApplication.topLevelWidgets()):
                    return True
                self.open_add_stock()
                return True
        try:
            if isinstance(obj, QWidget) and obj.window() is not self:
                return super().eventFilter(obj, event)
        except Exception:
            pass
        if obj is getattr(self, "detail_panel", None) and et == QEvent.Resize:
            self._adapt_detail_header()
        if obj is getattr(self, "heat_wrap", None) and et == QEvent.Resize:
            self._sync_heat_geometry()
        if et == QEvent.MouseButtonPress and getattr(event, "button", lambda: None)() == Qt.LeftButton:
            gp = self._ev_gp(event)
            local = self.mapFromGlobal(gp)
            if not self.rect().contains(local):
                return False
            edge = self._edge_at(local)
            if edge:
                self._resize_edge = edge
                self._resize_start_geom = self.geometry()
                self._resize_start_pos = gp
                self._apply_hover_cursor(edge, gp)
                return True
            title_bar = self.findChild(QFrame, "titleBar")
            if title_bar is not None and isinstance(obj, QWidget):
                interactive = isinstance(obj, (QPushButton, QSlider, QComboBox, QLineEdit))
                if not interactive and not self.isMaximized() and (obj is title_bar or title_bar.isAncestorOf(obj)):
                    self._drag_pos = gp - self.frameGeometry().topLeft()
                    return True
        elif et == QEvent.MouseMove:
            if self._resize_edge and (event.buttons() & Qt.LeftButton):
                self._do_resize(self._ev_gp(event))
                return True
            if self._drag_pos is not None and (event.buttons() & Qt.LeftButton):
                self.move(self._ev_gp(event) - self._drag_pos)
                return True
            if self.isVisible():
                gp = QCursor.pos()
                local = self.mapFromGlobal(gp)
                if self.rect().contains(local):
                    self._apply_hover_cursor(self._edge_at(local), gp)
                else:
                    self._restore_hover_cursor()
        elif et == QEvent.Enter:
            if self.isVisible():
                gp = QCursor.pos()
                local = self.mapFromGlobal(gp)
                if self.rect().contains(local):
                    self._apply_hover_cursor(self._edge_at(local), gp)
        elif et == QEvent.MouseButtonRelease:
            if self._resize_edge or self._drag_pos is not None:
                self._resize_edge = None
                self._resize_start_geom = None
                self._resize_start_pos = None
                self._drag_pos = None
                self._save_geometry()
                gp = self._ev_gp(event)
                local = self.mapFromGlobal(gp)
                if self.isVisible() and self.rect().contains(local):
                    self._apply_hover_cursor(self._edge_at(local), gp)
                else:
                    self._restore_hover_cursor()
                return True
        elif et == QEvent.Leave and self.isVisible():
            try:
                if not self.rect().contains(self.mapFromGlobal(QCursor.pos())):
                    self._restore_hover_cursor()
            except Exception:
                pass
        return super().eventFilter(obj, event)

    # ---------- 拖拽移动 + 边缘拉伸 ----------
    def _edge_at(self, pos) -> str | None:
        if self.isMaximized():
            return None
        w, h = self.width(), self.height()
        x, y = pos.x(), pos.y()
        left, right = x <= EDGE, x >= w - EDGE
        top, bottom = y <= EDGE, y >= h - EDGE
        if top and left:
            return "tl"
        if top and right:
            return "tr"
        if bottom and left:
            return "bl"
        if bottom and right:
            return "br"
        if left:
            return "left"
        if right:
            return "right"
        if top:
            return "top"
        if bottom:
            return "bottom"
        return None

    def _cursor_for_edge(self, edge: str | None):
        return {
            "left": Qt.SizeHorCursor, "right": Qt.SizeHorCursor,      # ew-resize
            "top": Qt.SizeVerCursor, "bottom": Qt.SizeVerCursor,      # ns-resize
            "tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor,       # nwse-resize
            "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor,       # nesw-resize
        }.get(edge)

    def _do_resize(self, global_pos: QPoint) -> None:
        g = self._resize_start_geom
        if g is None or self._resize_start_pos is None:
            return
        dx = global_pos.x() - self._resize_start_pos.x()
        dy = global_pos.y() - self._resize_start_pos.y()
        dirs = {
            "left": {"l"}, "right": {"r"}, "top": {"t"}, "bottom": {"b"},
            "tl": {"t", "l"}, "tr": {"t", "r"},
            "bl": {"b", "l"}, "br": {"b", "r"},
        }.get(self._resize_edge or "", set())
        x, y, w, h = g.x(), g.y(), g.width(), g.height()
        min_w = max(MIN_W, int(self.minimumWidth()))
        if "r" in dirs:
            w = max(min_w, g.width() + dx)
        if "l" in dirs:
            new_w = max(min_w, g.width() - dx)
            x = g.x() + (g.width() - new_w)
            w = new_w
        if "b" in dirs:
            h = max(MIN_H, g.height() + dy)
        if "t" in dirs:
            new_h = max(MIN_H, g.height() - dy)
            y = g.y() + (g.height() - new_h)
            h = new_h
        self.setGeometry(x, y, w, h)
        self._apply_hover_cursor(self._resize_edge, global_pos)
        # 手动拉伸窗口后记录分时当前宽度（供后续关闭热力/重新打开分时时保持）
        try:
            QTimer.singleShot(0, self._capture_detail_width)
        except Exception:
            pass

    def _save_geometry(self) -> None:
        # 最大化时保存还原后的常规几何，避免下次启动以整屏尺寸作为普通窗口
        g = self.normalGeometry() if self.isMaximized() else self.geometry()
        if g.width() <= 0 or g.height() <= 0:
            g = self.geometry()
        self.config.set("window", {"x": g.x(), "y": g.y(), "width": g.width(), "height": g.height()})

    # ---------- 三栏布局宽度（左自选 / 中分时 / 右热力图） ----------
    def _heat_visible(self) -> bool:
        try:
            return bool(getattr(self, "_heat_open", False)) and self.heat_wrap is not None
        except Exception:
            return False

    def _avail_width(self) -> int:
        # root 边距（常规 4*2，最大化时 0）+ split 边距 8*2（shell 无硬边框）
        outer = 0 if self.isMaximized() else SPACE["1"] * 2
        return max(200, int(self.width()) - (outer + SPACE["2"] * 2))

    def _sync_heat_geometry(self) -> None:
        try:
            w = max(0, int(self.heat_wrap.width()))
            h = max(0, int(self.heat_wrap.height()))
            if w <= 0 or h <= 0:
                return
            pad = int(HEAT_WRAP_PAD)
            pw = max(HEAT_MIN_W, w - pad) if w > pad else max(1, w)
            target_h = h if int(self._heat_height or 0) <= 0 else max(HEAT_MIN_H, min(h, int(self._heat_height)))
            self.sector_panel.setGeometry(pad if w > pad else 0, 0, pw, target_h)
            self.sector_panel.raise_()
        except Exception:
            pass

    def _min_window_width(self) -> int:
        """当前可见面板所需的最小窗口宽度（隐藏的面板不占 min-width）。"""
        outer = 0 if self.isMaximized() else SPACE["1"] * 2
        inner = int(WATCH_MIN_W)
        if self._detail_visible:
            inner += SPLIT_HIT + int(DETAIL_MIN_W)
        if self._heat_visible():
            inner += int(HEAT_WRAP_PAD) + int(HEAT_MIN_W)
        return int(outer + SPACE["2"] * 2 + inner)

    def _desired_window_width(self) -> int:
        """当前可见面板组合在各自目标宽度下所需的窗口宽度。"""
        outer = 0 if self.isMaximized() else SPACE["1"] * 2
        inner = self._clamp_watch_width(self._watch_width)
        if self._detail_visible:
            dw = max(DETAIL_MIN_W, min(DETAIL_MAX_W, int(self._detail_width or DETAIL_DEFAULT_W)))
            inner += SPLIT_HIT + int(dw)
        if self._heat_visible():
            hw = max(HEAT_MIN_W, min(HEAT_MAX_W, int(self._heat_width or HEAT_DEFAULT_W)))
            inner += int(HEAT_WRAP_PAD) + int(hw)
        return int(outer + SPACE["2"] * 2 + inner)

    def _screen_rect(self):
        try:
            scr = self.screen()
            if scr is None:
                scr = QApplication.primaryScreen()
            return scr.availableGeometry() if scr is not None else None
        except Exception:
            return None

    def _index_relayout(self) -> None:
        try:
            self.index_bar._relayout()
        except Exception:
            pass

    def _fit_window_to_panels(self, shrink: bool = True, expand: bool = True, save: bool = True) -> None:
        """按当前可见面板重算窗口宽度：
        - 打开分时/热力图：expand 横向扩展到合适宽度（自选 + 分时 420~680 + 可见热力图 + 边距）；
        - 关闭分时/热力图：shrink 收缩到剩余可见面板所需宽度；
        - 最大化时不改窗口几何；屏幕可用宽度不足时按屏幕宽度封顶。
        """
        if self._auto_sizing or self.isMaximized():
            self._index_relayout()
            return
        cur = self.geometry()
        want = max(self.minimumWidth(), int(self._desired_window_width()))
        scr = self._screen_rect()
        # 主动打开分时图时至少扩到自动收拢阈值以上，避免刚打开就被宽度规则关掉
        if expand and self._detail_visible:
            want = max(want, AUTO_DETAIL_CLOSE_W + 20)
        if scr is not None:
            want = min(want, max(self.minimumWidth(), int(scr.width())))
        w = int(cur.width())
        if shrink and w > want:
            w = want
        if expand and w < want:
            w = want
        if w == cur.width():
            self._index_relayout()
            return
        x = int(cur.x())
        if scr is not None:
            if x + w > scr.right() + 1:
                x = int(scr.right()) + 1 - w
            if x < scr.left():
                x = int(scr.left())
        self._auto_sizing = True
        try:
            self.setGeometry(x, int(cur.y()), int(w), int(cur.height()))
        finally:
            self._auto_sizing = False
        if save:
            self._save_geometry()
        self._index_relayout()

    def _apply_layout_widths(self) -> None:
        """固定列模板宽度分配（左自选 332~460 / 中分时 420~680 / 右热力图 240~420）：
        - 隐藏的面板整体收起，绝不保留占位卡片或旧宽度；
        - 宽度不足：依次压热力图 → 中栏 → 左栏到各自下限；
        - 宽度富余（手动拉宽）：自选保持用户设定宽度（名称列最多 200px、列间距固定 8px），
          余量先扩热力图到 420、再扩中栏到 680，其余留白；
        - 面板开关由 _set_chart_open / toggle_sector / _on_heatmap_closed 调用
          _fit_window_to_panels 自动收缩/扩展窗口，关闭后不会把自选栏拉到旧窗口宽度。
        """
        if getattr(self, "_in_layout", False):
            return
        self._in_layout = True
        try:
            avail = self._avail_width()
            ww = self._clamp_watch_width(self._watch_width)
            heat_vis = self._heat_visible()
            detail_vis = bool(self._detail_visible)
            dw = max(DETAIL_MIN_W, min(DETAIL_MAX_W, int(self._detail_width or DETAIL_DEFAULT_W))) if detail_vis else 0
            hw = max(HEAT_MIN_W, min(HEAT_MAX_W, int(self._heat_width or HEAT_DEFAULT_W))) if heat_vis else 0
            maxed = self.isMaximized()
            if maxed and detail_vis and heat_vis:
                # 最大化：三栏按比例铺满整个软件区域，不再受普通态 460/680/420 上限约束
                overhead = SPLIT_HIT + HEAT_WRAP_PAD
                inner = max(avail - overhead,
                            WATCH_MIN_W + DETAIL_MIN_W + HEAT_MIN_W)
                # 自选面板上限 520px（建议 420~520），富余宽度给分时/热力图
                ww = max(WATCH_MIN_W, min(WATCH_MAX_W, int(inner * 0.38)))
                dw = max(DETAIL_MIN_W, int(inner * 0.40))
                hw = max(HEAT_MIN_W, inner - ww - dw)
                if ww + dw + hw < inner:
                    ww += inner - (ww + dw + hw)
            used = (ww
                    + (SPLIT_HIT + dw if detail_vis else 0)
                    + (HEAT_WRAP_PAD + hw if heat_vis else 0))
            if used > avail:
                cut = used - avail
                if heat_vis and hw > HEAT_MIN_W:
                    take = min(cut, hw - HEAT_MIN_W)
                    hw -= take
                    cut -= take
                if detail_vis and cut > 0 and dw > DETAIL_MIN_W:
                    take = min(cut, dw - DETAIL_MIN_W)
                    dw -= take
                    cut -= take
                if cut > 0 and ww > WATCH_MIN_W:
                    ww = max(WATCH_MIN_W, ww - cut)
            elif used < avail:
                extra = avail - used
                # 手动拉宽：自选栏保持用户设定宽度（可拖手柄在 332~460 调），
                # 余量先扩热力图到 420、再扩分时到 680，其余留白；列间距固定 8px 永不摊开
                if heat_vis and extra > 0 and hw < HEAT_MAX_W:
                    add = min(extra, HEAT_MAX_W - hw)
                    hw += add
                    extra -= add
                if detail_vis and extra > 0 and dw < DETAIL_MAX_W:
                    add = min(extra, DETAIL_MAX_W - dw)
                    dw += add
                    extra -= add
            if detail_vis:
                self.detail_panel.setFixedWidth(int(dw))
            self.watch_panel.setFixedWidth(int(ww))
            self.watch_groups.setFixedWidth(int(ww))
            if heat_vis:
                self.heat_wrap.setFixedWidth(int(max(HEAT_MIN_W, hw) + HEAT_WRAP_PAD))
                self._sync_heat_geometry()
            if not getattr(self, "_defer_visibility", False):
                if detail_vis:
                    self.detail_panel.setVisible(True)
                    self.split_grip.setVisible(True)
                else:
                    self.detail_panel.setVisible(False)
                    self.split_grip.setVisible(False)
                self.watch_groups.show()
                self.watch_groups.raise_()
                if heat_vis:
                    self.heat_wrap.setVisible(True)
                    self.sector_panel.setVisible(True)
                else:
                    self.heat_wrap.setVisible(False)
            self._adapt_detail_header()
            self._index_relayout()
        except Exception:
            pass
        finally:
            self._in_layout = False

    def _apply_min_width(self) -> None:
        """主窗口 min-width 只按当前可见面板计算，禁止写死三栏总宽。"""
        try:
            self.setMinimumWidth(self._min_window_width())
        except Exception:
            pass

    def _adapt_detail_header(self) -> None:
        """详情头部变窄时压缩间距与数值列宽，保证名称/价格/周期胶囊/关闭按钮完整可见。"""
        try:
            # 以设定宽度为准（布局尚未落地时 width() 可能是旧值）
            fixed_w = int(self.detail_panel.minimumWidth())
            if fixed_w > 0 and self.detail_panel.maximumWidth() == fixed_w:
                panel_w = fixed_w
            else:
                panel_w = int(self.detail_panel.width())
            narrow = panel_w < 500
            self._detail_header_lay.setContentsMargins(
                SPACE["2"] if narrow else SPACE["3"], 0, SPACE["2"], 0)
            self._detail_header_lay.setSpacing(SPACE["1"] if narrow else SPACE["2"])
            self.lbl_detail_price.setFixedWidth(80 if narrow else 92)
            self.lbl_detail_pct.setFixedWidth(46 if narrow else 56)
            self._pct_chip_lay.setContentsMargins(
                SPACE["1"] if narrow else SPACE["2"], 0,
                SPACE["1"] if narrow else SPACE["2"], 0)
            bw = self._mode_w_narrow if narrow else self._mode_w_wide
            for b in self._mode_buttons.values():
                b.setFixedWidth(bw)
            self.btn_chart_close.setFixedSize(26 if narrow else 28, 26 if narrow else 28)
            self.btn_chart_close.setIconSize(QSize(14 if narrow else 16, 14 if narrow else 16))
            # 名称区可被压缩，绝不把右侧价格/周期胶囊/关闭挤出面板
            box = self.lbl_symbol.parentWidget()
            if box is not None:
                box.setMinimumWidth(0)
        except Exception:
            pass

    def _apply_title_tier(self, cfg: dict) -> None:
        """应用一档标题栏布局规格（不涉及业务状态）。"""
        sub = bool(cfg["sub"])
        if self.lbl_subtitle.isHidden() == sub:
            self.lbl_subtitle.setVisible(sub)
        op = bool(cfg["op"])
        if self._op_box.isHidden() == op:
            self._op_box.setVisible(op)
        sw, vw = int(cfg["slider"]), int(cfg["val"])
        if self.slider_opacity.width() != sw or self.slider_opacity.maximumWidth() != sw:
            self.slider_opacity.setFixedWidth(sw)
        if self.lbl_opacity.width() != vw or self.lbl_opacity.maximumWidth() != vw:
            self.lbl_opacity.setFixedWidth(vw)
        size = int(cfg["btn"])
        icon = 16 if size >= 28 else 14
        for b in self._tb_buttons:
            if b.width() != size or b.height() != size:
                b.setFixedSize(size, size)
            if b.iconSize().width() != icon:
                b.setIconSize(QSize(icon, icon))
        if self._tb_lay.spacing() != int(cfg["gap"]):
            self._tb_lay.setSpacing(int(cfg["gap"]))
        m = self._tb_lay.contentsMargins()
        if (m.left(), m.right()) != (int(cfg["lm"]), int(cfg["rm"])):
            self._tb_lay.setContentsMargins(int(cfg["lm"]), 0, int(cfg["rm"]), 0)

    def _title_tier_width(self, cfg: dict) -> int:
        """确定性试算一档标题栏配置所需宽度（字宽 + 控件固定宽 + 间距 + 内边距）。
        不依赖 QLayout.minimumSize 的缓存，避免窗口连续缩放时性能档位抖动。"""
        gap = int(cfg["gap"])
        lm, rm = int(cfg["lm"]), int(cfg["rm"])
        # 不用 QLabel.sizeHint()：首次会触发字体库初始化（每次 ~40ms，启动共 16 次）
        title_w = getattr(self, "_title_w_approx", 0)
        if not title_w:
            title_w = sum(13 if ord(ch) > 127 else 8 for ch in self.lbl_title.text())
            self._title_w_approx = title_w
        if cfg["sub"]:
            sub_w = getattr(self, "_sub_w_approx", 0)
            if not sub_w:
                sub_w = sum(10 if ord(ch) > 127 else 6 for ch in self.lbl_subtitle.text())
                self._sub_w_approx = sub_w
            title_w = max(title_w, sub_w)
        btn = int(cfg["btn"])
        n_btn = len(self._tb_buttons)
        items = 2 + n_btn + (1 if cfg["op"] else 0)   # 品牌区 + stretch + 透明度组 + 图标按钮
        total = lm + rm + title_w + btn * n_btn + gap * max(0, items - 1) + SPACE["2"]
        if cfg["op"]:
            val = max(int(cfg["val"]),
                      int(self.lbl_opacity.fontMetrics().horizontalAdvance("100%")) + 2)
            op_w = int(cfg["slider"]) + gap + val
            total += op_w
        return int(total)

    def _adapt_title_bar(self) -> None:
        """标题栏按实际可用宽度逐档降级：宽窗全量；窄窗依次隐藏副标题 → 透明度文字 →
        缩滑轨 → 缩小图标按钮 → 隐藏透明度控件，保证品牌名与全部图标永不错位重叠。"""
        if getattr(self, "_title_adapting", False):
            return
        bar = getattr(self, "_title_bar", None)
        if bar is None or not hasattr(self, "_op_box"):
            return
        w = int(bar.width())
        if w <= 1:
            w = int(self.width())
        if w <= 1:
            return
        self._title_adapting = True
        try:
            chosen = TITLE_TIERS[-1]
            chosen_idx = len(TITLE_TIERS) - 1
            for idx, cfg in enumerate(TITLE_TIERS):
                if self._title_tier_width(cfg) <= w:
                    chosen = cfg
                    chosen_idx = idx
                    break
            self._apply_title_tier(chosen)
            self._title_tier = chosen_idx
            self._title_tier_need = self._title_tier_width(chosen)
            self._title_adapt_w = w
        except Exception:
            pass
        finally:
            self._title_adapting = False

    # ---------- 按窗口宽度自动收放分时 / 热力图 ----------
    def _set_heat_auto(self, open_: bool) -> None:
        """自动模式下的热力图开关：只改内存状态与布局，不再反向改变用户正在拖动的窗口宽度。"""
        open_ = bool(open_)
        if open_ == self._heat_visible():
            return
        self._heat_open = open_
        self.config.data["sector_heatmap"] = open_
        if open_:
            self._heat_closed_w = None
            self._capture_detail_width()
        try:
            self.btn_sector.blockSignals(True)
            self.btn_sector.setChecked(open_)
            self.btn_sector.blockSignals(False)
        except Exception:
            pass
        try:
            self.heat_wrap.setVisible(open_)
            self.sector_panel.setVisible(open_)
            if open_:
                self._sync_heat_geometry()
                self.sector_panel.show_panel()
            else:
                self.sector_panel._timer.stop()
                self.sector_panel._hide_tip()
        except Exception:
            pass
        self._apply_min_width()
        self._apply_layout_widths()

    def _auto_open_detail(self) -> None:
        """自动展开分时：默认上证指数，不写配置文件、不扩窗（用户正在拖动窗口）。"""
        self._chart_code = AUTO_CHART_CODE
        self._chart_name = ""
        self.detail_stack.setCurrentIndex(1)
        self._set_chart_open(True, persist=False, refresh=False, fit=False)
        self.config.data["chart_panel"] = True
        self._update_detail_header(AUTO_CHART_CODE)
        self._refresh_chart()
        if self.config.get("poll_minute_chart", True):
            self._chart_timer.start()

    def _auto_adjust_panels(self) -> None:
        """窗口拉宽依次展开分时→热力图；收窄反向收拢，带滞回避免抖动。"""
        if (getattr(self, "_panel_auto_busy", False) or getattr(self, "_auto_sizing", False)
                or getattr(self, "_manual_chart_lock", False)
                or getattr(self, "_manual_heat_lock", False)
                or not getattr(self, "_panels_ready", False)):
            return
        w = int(self.width())
        detail = bool(self._detail_visible)
        heat = self._heat_visible()
        if self.isMaximized():
            # 最大化：三栏同时展开，由 _apply_layout_widths 按比例铺满
            detail, heat = True, True
        else:
            if not detail and w >= AUTO_DETAIL_OPEN_W:
                detail = True
            elif detail and w < AUTO_DETAIL_CLOSE_W:
                detail = False
            if not heat and w >= AUTO_HEAT_OPEN_W:
                heat = True
            elif heat and (w < AUTO_HEAT_CLOSE_W or not detail):
                heat = False
        if detail == bool(self._detail_visible) and heat == self._heat_visible():
            return
        self._panel_auto_busy = True
        try:
            # 收窄先收热力图，再收分时；拉宽先开分时，再开热力图
            if not heat:
                self._set_heat_auto(False)
            if detail != bool(self._detail_visible):
                if detail:
                    self._auto_open_detail()
                else:
                    self._set_chart_open(False, persist=False, fit=False)
                    self.config.data["chart_panel"] = False
            if heat:
                self._set_heat_auto(True)
            self._apply_layout_widths()
            self._index_relayout()
        finally:
            self._panel_auto_busy = False

    def _apply_rounded_mask(self) -> None:
        """无边框主窗四角圆角：最大化时取消裁剪，正常/悬浮态用圆角区域遮罩。"""
        try:
            if self.isMaximized() or self.width() < 40 or self.height() < 40:
                self.clearMask()
                return
            path = QPainterPath()
            path.addRoundedRect(0, 0, self.width(), self.height(),
                                float(RADIUS["lg"]), float(RADIUS["lg"]))
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        except Exception:
            pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._auto_adjust_panels()
        self._apply_layout_widths()
        self._adapt_detail_header()
        self._adapt_title_bar()
        self._apply_rounded_mask()

    def _capture_detail_width(self) -> None:
        """记录当前已渲染的分时宽度，供关闭其它面板后收缩窗口时保持分时不被动拉伸/压缩。"""
        try:
            if self._detail_visible:
                dw = int(self.detail_panel.width())
                if DETAIL_MIN_W <= dw <= DETAIL_MAX_W:
                    self._detail_width = dw
        except Exception:
            pass

    def _on_watch_resize(self, dx: int) -> None:
        if not dx:
            return
        w = self._clamp_watch_width(self._watch_width + dx)
        if w == self._watch_width:
            return
        self._watch_width = int(w)
        self._apply_layout_widths()
        self._width_save_timer.start()

    def _save_watch_width(self) -> None:
        try:
            self._width_save_timer.stop()
            changed = False
            if int(self.config.get("watch_width", 0) or 0) != int(self._watch_width):
                self.config.data["watch_width"] = int(self._watch_width)
                changed = True
            if int(self.config.get("heat_width", 0) or 0) != int(self._heat_width):
                self.config.data["heat_width"] = int(self._heat_width)
                changed = True
            if int(self.config.get("heat_height", 0) or 0) != int(self._heat_height or 0):
                self.config.data["heat_height"] = int(self._heat_height or 0)
                changed = True
            if changed:
                self.config.save()
        except Exception:
            pass

    # ---------- 板块热力图（停靠右缘，可选展示；手动宽高 + 自动收缩窗口） ----------
    def _on_heat_resized(self, w: int, h: int) -> None:
        self._capture_detail_width()
        self._heat_width = max(HEAT_MIN_W, min(HEAT_MAX_W, int(w)))
        self._heat_height = max(HEAT_MIN_H, int(h))
        self._apply_min_width()
        self._fit_window_to_panels(shrink=True, expand=True)
        self._apply_layout_widths()
        self._width_save_timer.start()

    def _on_heatmap_closed(self) -> None:
        was_open = bool(getattr(self, "_heat_open", False))
        self._heat_open = False
        if bool(self.config.get("sector_heatmap", False)):
            self.config.set("sector_heatmap", False)
        try:
            self.sector_panel._timer.stop()
        except Exception:
            pass
        try:
            self.heat_wrap.setVisible(False)
        except Exception:
            pass
        try:
            self.btn_sector.blockSignals(True)
            self.btn_sector.setChecked(False)
            self.btn_sector.blockSignals(False)
        except Exception:
            pass
        if was_open:
            # 关闭热力图：回收右侧宽度并收缩窗口；自选/分时保持原宽度不被拉伸
            self._capture_detail_width()
            self._apply_min_width()
            self._fit_window_to_panels(shrink=True, expand=False)
            self._apply_layout_widths()

    def toggle_sector(self) -> None:
        if self._heat_open:
            self.sector_panel.hide_panel()
        else:
            # 用户主动打开展开热力图：短时间内屏蔽自动收拢，窄窗点击也能展开
            self._manual_heat_lock = True
            QTimer.singleShot(1200, lambda: setattr(self, "_manual_heat_lock", False))
            self._heat_open = True
            self._heat_closed_w = None
            self.config.set("sector_heatmap", True)
            try:
                self.btn_sector.blockSignals(True)
                self.btn_sector.setChecked(True)
                self.btn_sector.blockSignals(False)
            except Exception:
                pass
            self._capture_detail_width()
            self._apply_min_width()
            # 打开热力图：窗口横向扩展到能容纳自选 + 当前分时 + 热力图
            self._fit_window_to_panels(shrink=False, expand=True)
            self._apply_layout_widths()
            self.sector_panel.show_panel()

    # ---------- 信号连接 ----------
    def _wire_signals(self) -> None:
        bus().quotes_updated.connect(self._on_quotes)
        bus().indices_updated.connect(self._on_indices)
        bus().period_changes_updated.connect(self.quote_list.set_period_changes)
        bus().status_changed.connect(self._on_status)
        bus().alert_triggered.connect(self._on_alert_dialog)
        bus().signal_alert_triggered.connect(self._on_signal_alert)
        bus().recommendations_updated.connect(self._on_recommendations)
        bus().leading_signal_detected.connect(self._on_leading_signal)
        bus().rapid_alert_triggered.connect(self._on_rapid_alert)
        bus().request_open_chart.connect(self.open_chart)
        bus().config_changed.connect(self._on_config_changed)

    def _wire_tray(self) -> None:
        # 托盘仅保留单击：显隐当前所选模式的面板，不影响任务栏模式
        self.tray.activate_requested.connect(self.toggle_from_tray)
        # 托盘右键菜单会激活任务栏导致滚动条被压到任务栏下方，菜单关闭后立即恢复置顶
        try:
            self.tray.menu.aboutToHide.connect(self._restore_ticker_topmost)
            self.tray.menu.aboutToShow.connect(self._restore_ticker_topmost)
        except Exception:
            pass
        self.tray.act_window.triggered.connect(
            lambda: self.set_window_mode(bool(self.tray.act_window.isChecked())))
        self.tray.act_float.triggered.connect(
            lambda: self.set_float_mode(bool(self.tray.act_float.isChecked())))
        self.tray.act_taskbar.triggered.connect(
            lambda: self.set_taskbar_mode(bool(self.tray.act_taskbar.isChecked())))
        self.tray.act_settings.triggered.connect(self.open_settings)
        self.tray.act_quit.triggered.connect(self.safe_quit)
        self.tray.sync_modes(self.config)

    def toggle_from_tray(self) -> None:
        """托盘单击：仅显隐一个面板，不改勾选状态，也不影响任务栏模式。

        - 仅勾选窗口模式 → 主窗口面板；仅勾选悬浮模式 → 悬浮面板；
        - 两者都勾选 → 只切换主窗口面板，悬浮面板不受影响（窗口优先）。
        """
        fp = getattr(self, "follow_panel", None)
        if self.config.window_mode():
            if self.isVisible():
                self.hide()
            else:
                self.show()
                self.raise_()
                self.activateWindow()
            return
        if self.config.float_mode() and fp is not None:
            if fp.isVisible():
                fp._close_explicit()
            else:
                fp.show_panel()

    def _sync_legacy_display_mode(self) -> None:
        """兼容旧入口：display_mode 只表达优先级 window > float。"""
        try:
            self.config.set("display_mode",
                            "window" if self.config.window_mode() else "float")
        except Exception:
            pass

    def set_window_mode(self, on: bool) -> None:
        """窗口模式勾选：只改窗口模式，不影响悬浮与任务栏勾选。"""
        on = bool(on)
        if self.config.window_mode() != on:
            self.config.set("window_mode", on)
            self._sync_legacy_display_mode()
        self._apply_window_flags()
        self.apply_display_mode()
        self.tray.sync_modes(self.config)

    def set_float_mode(self, on: bool) -> None:
        """悬浮模式勾选：只改悬浮模式，不影响窗口与任务栏勾选。"""
        on = bool(on)
        if self.config.float_mode() != on:
            self.config.set("float_mode", on)
            self._sync_legacy_display_mode()
        self._apply_window_flags()
        self.apply_display_mode()
        self.tray.sync_modes(self.config)

    def set_taskbar_mode(self, on: bool) -> None:
        """任务栏模式勾选：只切换任务栏滚动条本身。"""
        on = bool(on)
        if self.config.taskbar_mode() == on:
            self.tray.sync_modes(self.config)
            return
        self.config.set("taskbar_mode", on)
        ticker = getattr(self, "taskbar_ticker", None)
        if ticker is not None:
            if on:
                ticker.show_bar()
            else:
                ticker.hide()
        self.tray.sync_modes(self.config)

    def _on_quotes(self, quotes) -> None:
        self._quotes_cache.update(quotes)
        self.quote_list.update_quotes(quotes)
        if self._chart_code in quotes:
            self._update_detail_header(self._chart_code)
        if self.service_core is not None:
            try:
                self.service_core.push_quotes(quotes)
            except Exception:
                pass

    def _on_indices(self, quotes) -> None:
        self._quotes_cache.update(quotes)
        self.index_bar.update_quotes(quotes)
        if self._chart_code in quotes:
            self._update_detail_header(self._chart_code)

    def _on_status(self, level: str, msg: str) -> None:
        self._status_level = level
        self._status_text = msg
        t = tokens()
        color = {"ok": t["muted"], "warn": t["warn"], "error": t["error"]}.get(level, t["muted"])
        self.lbl_status.setText(msg)
        self.lbl_status.setFont(ui_font(9))
        self.lbl_status.setStyleSheet(f"color:{color};")

    def _on_alert_dialog(self, event) -> None:
        arrow = "▲ 上涨" if event.kind == "up" else "▼ 下跌"
        self.tray.notify(
            f"预警 · {event.name or event.code}",
            f"{arrow} 现价 {event.price:.2f}（{event.change_pct:+.2f}%）已触发阈值 {event.threshold:+.2f}%",
        )

    def _on_signal_alert(self, rec) -> None:
        """算法买卖点提醒：托盘气泡展示时间/股票/类型/强度/依据。"""
        label = "买入参考" if rec.kind == "buy" else "卖出参考"
        level = "▲" if rec.kind == "buy" else "▼"
        self.tray.notify(
            f"算法{label} · {rec.name or rec.code}",
            f"{level} 现价 {rec.price:.2f} · 强度 {rec.score:.0f} · {rec.time}\n{rec.reason}",
        )
        if self.service_core is not None:
            try:
                self.service_core.push_notification(
                    "algo", f"算法{label} · {rec.name or rec.code}",
                    f"{rec.reason}（{rec.time}）", silent=True,
                )
            except Exception:
                pass

    def _on_recommendations(self, items) -> None:
        """研究模式信号：产品路径不再消费，仅记录 deprecated warning。"""
        from app.service.product_contract import deprecated
        deprecated("MainWindow._on_recommendations")
        if isinstance(items, list):
            self._reco_cache = list(items)[-20:]
            if self.service_core is not None:
                try:
                    self.service_core.push_recommendations(items)
                except Exception:
                    pass
            dlg = getattr(self, "_recommend_dialog", None)
            if dlg is not None:
                dlg.on_recommendations(items)

    def _on_leading_signal(self, items) -> None:
        """研究模式信号：产品路径不再消费，仅记录 deprecated warning。"""
        from app.service.product_contract import deprecated
        deprecated("MainWindow._on_leading_signal")
        if isinstance(items, list):
            self._leading_cache = list(items)[-20:]
            if self.service_core is not None:
                try:
                    self.service_core.push_leading(items)
                except Exception:
                    pass
            dlg = getattr(self, "_recommend_dialog", None)
            if dlg is not None:
                dlg.on_leading(items)

    def _on_rapid_alert(self, alert) -> None:
        """自选股 5 分钟异动提醒（默认 5 分钟涨跌 ≥3%）。"""
        label = "5分钟急涨" if getattr(alert, "kind", "up") == "up" else "5分钟急跌"
        name = getattr(alert, "name", "") or getattr(alert, "code", "")
        self.tray.notify(
            f"{label} · {name}",
            f"现价 {alert.price:.2f} · {alert.window_minutes}分钟 {alert.pct:+.2f}%",
        )

    # ---------- 顶部透明度 / 要闻 ----------
    def _on_opacity_changed(self, value: int) -> None:
        v = max(0, min(100, int(value)))
        self.config.data["opacity"] = round(v / 100.0, 2)
        apply_global_opacity(v / 100.0)
        if hasattr(self, "lbl_opacity"):
            self.lbl_opacity.setText(f"{v}%")
        try:
            self._opacity_save_timer.start()
        except Exception:
            pass
        self._sync_ghost_slider()

    def _save_opacity(self) -> None:
        self.config.set("opacity", round(self.slider_opacity.value() / 100.0, 2))
        self._sync_ghost_slider()

    def _on_ghost_opacity(self, value: int) -> None:
        v = max(0, min(100, int(value)))
        if self.slider_opacity.value() != v:
            self.slider_opacity.blockSignals(True)
            self.slider_opacity.setValue(v)
            self.slider_opacity.blockSignals(False)
        self._on_opacity_changed(v)

    def _sync_ghost_slider(self) -> None:
        """仅在窗口完全透明且鼠标位于窗口范围内时显示 30% 滑块。"""
        try:
            opacity = float(self.config.get("opacity", 0.94))
        except (TypeError, ValueError):
            opacity = 0.94
        ghost = self._ghost_slider
        if opacity > 0.001 or not self.isVisible() or not self.rect().contains(
                self.mapFromGlobal(QCursor.pos())):
            if ghost.isVisible():
                ghost.hide()
            return
        # 对齐到标题栏透明度滑轨附近，略微上移避免压住原滑轨
        gp = self.slider_opacity.mapToGlobal(QPoint(-10, -6))
        ghost.move(gp)
        if ghost.slider.value() != 0:
            ghost.slider.blockSignals(True)
            ghost.slider.setValue(0)
            ghost.slider.blockSignals(False)
        if not ghost.isVisible():
            ghost.show()
        ghost.raise_()

    def _refresh_news(self) -> None:
        try:
            self._news_fetcher.refresh()
        except Exception:
            pass

    def _on_news_loaded(self, items) -> None:
        try:
            self.news_ticker.set_items(list(items or []))
        except Exception:
            pass

    def _on_top_btn(self, checked: bool) -> None:
        self._set_top(bool(checked))

    def _set_top(self, on: bool) -> None:
        on = bool(on)
        self.config.set("always_on_top", on)
        try:
            if self.btn_top.isChecked() != on:
                self.btn_top.blockSignals(True)
                self.btn_top.setChecked(on)
                self.btn_top.blockSignals(False)
            if self.tray.act_top.isChecked() != on:
                self.tray.act_top.blockSignals(True)
                self.tray.act_top.setChecked(on)
                self.tray.act_top.blockSignals(False)
        except Exception:
            pass
        # 置顶仅切系统 Z 序，不再 setWindowFlags / show，避免窗口重绘闪烁
        self._apply_window_flags()
        self._register_hotkeys()

    def apply_display_mode(self) -> None:
        """按三种展示模式的勾选状态分别显隐；三者互不排斥。"""
        window_on = self.config.window_mode()
        float_on = self.config.float_mode()
        taskbar_on = self.config.taskbar_mode()
        if window_on:
            if not self.isVisible():
                self.show()
            self.raise_()
        else:
            self.hide()
        fp = getattr(self, "follow_panel", None)
        if fp is not None:
            if float_on:
                fp.show_panel()
            else:
                fp.hide()
        ticker = getattr(self, "taskbar_ticker", None)
        if ticker is not None:
            if taskbar_on:
                ticker.show_bar()
            else:
                ticker.hide()

    def open_float_mode(self) -> None:
        self.set_float_mode(True)

    def open_window_mode(self) -> None:
        self.set_window_mode(True)

    def toggle_window_mode(self) -> None:
        """窗口模式显隐（兼容旧入口）。"""
        if self.config.window_mode() and self.isVisible():
            self.set_window_mode(False)
            return
        self.set_window_mode(True)
        self.raise_()
        self.activateWindow()

    def toggle_visible(self) -> None:
        """兼容旧入口：统一走学习模式一键显隐。"""
        self.toggle_learning_mode()

    def toggle_learning_mode(self) -> None:
        """学习模式快捷键：所有已勾选模式统一显隐，不改变任何勾选状态。

        任意已勾选面板可见 → 全部隐藏；全部已勾选面板不可见 → 全部显示。
        """
        fp = getattr(self, "follow_panel", None)
        ticker = getattr(self, "taskbar_ticker", None)
        win_on = self.config.window_mode()
        float_on = self.config.float_mode() and fp is not None
        taskbar_on = self.config.taskbar_mode()
        any_visible = ((win_on and self.isVisible())
                       or (float_on and fp.isVisible())
                       or (taskbar_on and ticker is not None and ticker.isVisible()))
        if any_visible:
            if win_on:
                self.hide()
            if float_on:
                fp._close_explicit()
            if taskbar_on and ticker is not None:
                ticker.hide()
            return
        if win_on:
            self.show()
            self.raise_()
            self.activateWindow()
        if float_on:
            fp.show_panel()
        if taskbar_on and ticker is not None:
            ticker.show_bar()

    def _present_modeless_dialog(self, attr: str, factory):
        """非模态弹窗：存在时仍可操作主窗/悬浮/任务栏等其它界面，重复打开只前置。"""
        dlg = getattr(self, attr, None)
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.raise_()
                    dlg.activateWindow()
                    return dlg
            except RuntimeError:
                dlg = None
            setattr(self, attr, None)
            if dlg is not None:
                try:
                    dlg.deleteLater()
                except Exception:
                    pass
        # 主窗隐藏（悬浮模式等）时不挂到隐藏父窗上，避免被系统连带隐藏
        parent = self if self.isVisible() else None
        dlg = factory(parent)
        setattr(self, attr, dlg)

        def _cleanup(*_args, _dlg=dlg, _attr=attr):
            if getattr(self, _attr, None) is _dlg:
                setattr(self, _attr, None)
            try:
                _dlg.deleteLater()
            except Exception:
                pass

        try:
            dlg.finished.connect(_cleanup)
        except Exception:
            pass
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return dlg

    def open_settings(self) -> None:
        self._present_modeless_dialog(
            "_settings_dialog", lambda parent: SettingsDialog(self.config, parent))

    def open_recommend_panel(self) -> None:
        """非模态推荐看板：复用现有 Modal 体系，不触碰三栏布局与三模式。"""
        try:
            if self._recommend_dialog is None:
                name_map = {code: getattr(q, "name", "") for code, q in
                            (getattr(self, "_quotes_cache", {}) or {}).items()
                            if getattr(q, "name", "")}
                self._recommend_dialog = RecommendDialog(self, product_client=self.product_client,
                                                          config=self.config, name_map=name_map)
            dlg = self._recommend_dialog
            # 每次打开都刷新名称映射（行情缓存可能后到）
            dlg.name_map = {code: getattr(q, "name", "") for code, q in
                            (getattr(self, "_quotes_cache", {}) or {}).items()
                            if getattr(q, "name", "")}
            dlg.on_recommendations(self._reco_cache)
            dlg.on_leading(self._leading_cache)
            try:
                stats = self.feedback.stats()
            except Exception:
                stats = {}
            learners = {}
            engine = getattr(self, "signal_engine", None)
            if engine is not None:
                for direction, learner in (getattr(engine, "_learners", {}) or {}).items():
                    try:
                        learners[direction] = learner.report()
                    except Exception:
                        continue
            dlg.set_state(stats, learners)
            dlg.show()
            dlg.raise_()
        except Exception:
            pass

    def open_signal_stats(self) -> None:
        """研究面板：默认关闭，需显式开启研究模式才显示旧统计字段。"""
        if not self.config.get("research_mode_enabled", False):
            self.tray.notify(
                "研究模式未开启",
                "研究面板默认关闭；产品定位为仓位纪律与风控助手。如需查看历史研究统计，请在配置文件中显式开启 research_mode_enabled。",
            )
            return
        self._present_modeless_dialog(
            "_signal_dialog", lambda parent: SignalStatsDialog(self.feedback, self.config, parent))

    def open_about(self) -> None:
        AboutDialog(self).exec()

    def _on_taskbar_stocks_changed(self) -> None:
        """滚动名单变化只同步托盘勾选，不重套窗口/悬浮模式。"""
        self.tray.sync_modes(self.config)

    def _restore_ticker_topmost(self) -> None:
        ticker = getattr(self, "taskbar_ticker", None)
        if ticker is not None:
            QTimer.singleShot(30, ticker.force_topmost)

    # ---------- 全局快捷键（绑定 HWND + 冲突检测 + 备用回退） ----------
    def _register_hotkeys(self) -> None:
        try:
            self.hotkeys.set_hwnd(int(self.winId()))
        except Exception:
            return
        self.hotkeys.unregister_all()
        hk = self.config.get("hotkeys", {}) or {}
        if not self.hotkeys.available or not hk.get("enabled", True):
            return
        resolved: dict[str, str] = {}
        notes: list[str] = []
        specs = ((1, "toggle_mode", "Ctrl+Alt+S"),)
        for hid, name, default in specs:
            want = str(hk.get(name) or hk.get("toggle_window") or default).strip()
            cands = [want] + [k for k in HOTKEY_FALLBACKS[name] if k.lower() != want.lower()]
            ok_key = ""
            last_reason = ""
            for cand in cands:
                ok, reason = self.hotkeys.register(hid, cand)
                if ok:
                    ok_key = cand
                    if cand.lower() != want.lower():
                        notes.append(f"{want} 冲突，已改用 {cand}")
                    break
                last_reason = reason
            resolved[name] = ok_key
            if not ok_key:
                notes.append(f"{want} 未生效：{last_reason or '注册失败'}")
        note = "；".join(notes)
        self._hotkey_note = note
        if hk.get("resolved") != resolved or hk.get("note") != note:
            hk2 = dict(hk)
            hk2["resolved"] = resolved
            hk2["note"] = note
            self.config.data["hotkeys"] = hk2
            self.config.save()
        if note and not self._hotkey_notified:
            self._hotkey_notified = True
            try:
                self.tray.notify("全局快捷键", note)
            except Exception:
                pass

    def nativeEvent(self, eventType, message):
        try:
            hid = hotkey_id_from_message(message)
            if hid is not None:
                if hid == 1:
                    self.toggle_learning_mode()
                return True, 0
        except Exception:
            pass
        try:
            return super().nativeEvent(eventType, message)
        except TypeError:
            return False, 0

    def _toggle_tray_icon(self) -> None:
        try:
            if self.tray.isVisible():
                self.tray.hide()
            else:
                self.tray.show()
        except Exception:
            pass

    # ---------- 分时 / 日K / 月K / 季K / 年K 切换 ----------
    def _switch_mode(self, mode: str) -> None:
        if mode not in self._mode_buttons:
            return
        for key, button in self._mode_buttons.items():
            button.setChecked(key == mode)
        self.chart.set_mode(mode)
        if self._chart_code:
            self._chart_fail_until = 0.0
            self._chart_seq += 1
            self._refresh_chart()

    def _on_config_changed(self) -> None:
        apply_scheme_from_config(self.config)
        apply_theme()
        # 分组可能在悬浮面板/其它入口切换：同步列表当前分组
        try:
            self.quote_list.set_active_group(
                str(self.config.watch_groups().get("active", Config.GROUP_ALL)))
        except Exception:
            pass
        self.quote_list.rebuild()
        self.watch_groups.refresh()
        self.index_bar.rebuild()
        self.ticker.rebuild_items()
        self.ticker.setVisible(bool(self.config.get("ticker_enabled", True)))
        self._apply_window_flags()
        self.apply_display_mode()
        self.tray.sync_modes(self.config)
        try:
            op = int(round(float(self.config.get("opacity", 0.94)) * 100))
            if self.slider_opacity.value() != op:
                self.slider_opacity.blockSignals(True)
                self.slider_opacity.setValue(max(0, min(100, op)))
                self.slider_opacity.blockSignals(False)
            self.lbl_opacity.setText(f"{max(0, min(100, op))}%")
            # 置顶状态（顶部按钮 / 托盘菜单 / 配置三处同步）
            top = bool(self.config.get("always_on_top", True))
            if self.btn_top.isChecked() != top:
                self.btn_top.blockSignals(True)
                self.btn_top.setChecked(top)
                self.btn_top.blockSignals(False)
            self.watch_header.update()
            # 自选面板宽度
            w = self._clamp_watch_width(self.config.get("watch_width", self._watch_width))
            if w != self._watch_width:
                self._watch_width = w
            # 热力图尺寸
            hw = self.config.get("heat_width", None)
            if hw is not None:
                try:
                    self._heat_width = max(HEAT_MIN_W, min(HEAT_MAX_W, int(hw)))
                except (TypeError, ValueError):
                    pass
            hh = self.config.get("heat_height", None)
            if hh is not None:
                try:
                    self._heat_height = max(0, int(hh))
                except (TypeError, ValueError):
                    pass
            # 面板显隐变更检测（用于自动扩展/收缩窗口）
            old_detail_vis = bool(self._detail_visible)
            old_heat_vis = self._heat_visible()
            # 板块热力图显隐
            heat = bool(self.config.get("sector_heatmap", False))
            changed_heat = heat != bool(self._heat_open)
            self._heat_open = heat
            self.btn_sector.blockSignals(True)
            self.btn_sector.setChecked(heat)
            self.btn_sector.blockSignals(False)
            if heat:
                self.heat_wrap.setVisible(True)
                self.sector_panel.setVisible(True)
                if changed_heat:
                    self.sector_panel.show_panel()
            else:
                try:
                    self.sector_panel._timer.stop()
                except Exception:
                    pass
                self.heat_wrap.setVisible(False)
                self.sector_panel.setVisible(False)
            # 分时图显隐（标题栏按钮 / 窗口宽度自动控制）
            chart_val = self.config.get("chart_panel", None)
            if chart_val is not None and bool(chart_val) != bool(self._detail_visible):
                self._set_chart_open(bool(chart_val), persist=False, fit=False)
            self._apply_min_width()
            vis_changed = (self._heat_visible() != old_heat_vis) or (bool(self._detail_visible) != old_detail_vis)
            if vis_changed:
                self._capture_detail_width()
                self._fit_window_to_panels(shrink=True, expand=True)
            self._apply_layout_widths()
        except Exception:
            pass
        self._chart_timer.setInterval(max(5, int(self.config.get("refresh_interval", 5))) * 1000)
        if self._chart_code:
            self.quote_list.select_code(self._chart_code)
            self._update_detail_header(self._chart_code)
        self._on_status(self._status_level, self._status_text)
        t = tokens()
        try:
            self.lbl_symbol.setColor(t["foreground"])
            self.lbl_symbol_code.setStyleSheet(f"color:{t['muted']};")
            self.lbl_status.setFont(ui_font(9))
            self.tray.set_scheme(self.config.get("color_scheme", "classic"))
            self.setWindowIcon(make_tray_icon())
            # 设置页与托盘的模式选择保持一致（最后修改的一方生效）
            self.tray.sync_modes(self.config)
        except Exception:
            pass
        self.chart.update()
        self._enable_mouse_tracking()
        try:
            self._register_hotkeys()
        except Exception:
            pass

    # ---------- 安全退出 ----------
    def safe_quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        try:
            self._restore_hover_cursor()
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
        except Exception:
            pass
        try:
            self._chart_timer.stop()
            self._chart_bridge.shutdown()
            self.ticker.stop()
            self.news_ticker.stop()
            self._news_timer.stop()
            self._width_save_timer.stop()
        except Exception:
            pass
        try:
            if self.sector_panel is not None:
                self.sector_panel.hide_panel()
                self.sector_panel._timer.stop()
        except Exception:
            pass
        try:
            self._save_watch_width()
        except Exception:
            pass
        try:
            if self.service_server is not None:
                self.service_server.shutdown()
        except Exception:
            pass
        try:
            self.hotkeys.unregister_all()
        except Exception:
            pass
        try:
            self.refresh.stop()
        except Exception:
            pass
        try:
            self._opacity_save_timer.stop()
            self.config.save()
        except Exception:
            pass
        try:
            self.feedback.save()
        except Exception:
            pass
        try:
            self.tray.hide()
            self.follow_panel.hide()
        except Exception:
            pass
        for attr in ("_settings_dialog", "_signal_dialog"):
            dlg = getattr(self, attr, None)
            if dlg is not None:
                try:
                    dlg.close()
                except Exception:
                    pass
        QApplication.instance().quit()

    # ---------- 详情区 ----------
    def _style_pct_chip(self, color: str | None, pct: float = 0.0) -> None:
        """涨跌幅胶囊：弱语义底（红/绿弱底，平盘中性与未加载中性）。"""
        t = tokens()
        if color:
            if pct > 0:
                bg = t["up_soft"]
            elif pct < 0:
                bg = t["down_soft"]
            else:
                bg = t["neutral_soft"]
        else:
            bg = t["neutral_soft"]
        try:
            self.pct_chip.setStyleSheet(
                f"QFrame#pctChip {{ background: {bg}; border: none; border-radius: 12px; }}")
        except Exception:
            pass

    def _reset_detail_header(self) -> None:
        t = tokens()
        try:
            self.lbl_symbol.setColor(t["muted"])
            self.lbl_symbol.setText("暂无选中股票")
            self.lbl_symbol_code.setText("")
            self.lbl_detail_price.setText("--")
            self.lbl_detail_pct.setText("--")
            self.lbl_detail_price.set_token_color(t["flat"])
            self.lbl_detail_pct.set_token_color(t["flat"])
            self._style_pct_chip(None)
        except Exception:
            pass

    def _update_detail_header(self, code: str | None) -> None:
        if not code:
            return
        t = tokens()
        q = self._quotes_cache.get(code)
        name = ""
        if q and q.name:
            name = q.name
        elif self._chart_name:
            name = self._chart_name
        else:
            name = index_name(code) or code
        self.lbl_symbol.setColor(t["foreground"])
        self.lbl_symbol.setText(name or code)
        self.lbl_symbol_code.setText(code)
        if q and q.status == "ok":
            color = quote_color(q.change_pct)
            self.lbl_detail_price.set_value(q.price_text, color)
            self.lbl_detail_pct.set_value(q.pct_text, color)
            self._style_pct_chip(color, float(q.change_pct or 0.0))
        else:
            self.lbl_detail_price.set_value("--", t["flat"])
            self.lbl_detail_pct.set_value("--", t["flat"])
            self._style_pct_chip(None)

    # ---------- 分时面板：与热力图一致的整窗显隐开关（标题栏按钮 / 设置 / 配置持久化） ----------
    def _init_chart_panel(self) -> None:
        """启动时决定分时面板初始显隐：用户保存过则沿用；否则宽窗（>=AUTO_DETAIL_W）显示、窄窗隐藏。"""
        try:
            val = self.config.get("chart_panel", None)
            if val is None:
                self._detail_visible = bool(self.isMaximized() or int(self.width()) >= int(AUTO_DETAIL_W))
            else:
                self._detail_visible = bool(val)
            # 把生效状态回写内存配置，保证设置页开关与界面一致（用户操作后才落盘）
            self.config.data["chart_panel"] = bool(self._detail_visible)
        except Exception:
            self._detail_visible = True
        self._sync_chart_btn()

    def _sync_chart_btn(self) -> None:
        btn = getattr(self, "btn_chart", None)
        if btn is None:
            return
        try:
            btn.blockSignals(True)
            btn.setChecked(bool(self._detail_visible))
            btn.blockSignals(False)
        except Exception:
            pass

    def _set_chart_open(self, open_: bool, persist: bool = True, refresh: bool = True,
                        fit: bool = True) -> None:
        """整体隐藏 / 显示分时面板（中栏 + 分隔手柄）：
        - 打开：窗口横向扩展到 自选 + 分时(clamp 420~680) + 可见热力图 + 边距；
        - 关闭：释放的分时宽度优先给热力图到 420 上限，然后窗口收缩到剩余面板所需宽度，
          自选栏保持自身紧凑宽度，不拉宽填满旧窗口。
        保留当前选中股票以便恢复。
        """
        open_ = bool(open_)
        was = bool(self._detail_visible)
        heat_vis = self._heat_visible()
        old_dw = int(self._detail_width or DETAIL_DEFAULT_W)
        old_hw = int(self.sector_panel.width() or self._heat_width or HEAT_DEFAULT_W) if heat_vis else 0
        self._detail_visible = open_
        if persist:
            try:
                self.config.set("chart_panel", open_)
            except Exception:
                pass
        self._sync_chart_btn()
        if open_:
            try:
                self.detail_panel.setVisible(True)
                self.split_grip.setVisible(True)
            except Exception:
                pass
            if self._chart_code:
                self.detail_stack.setCurrentIndex(1)
                self._update_detail_header(self._chart_code)
                if not was and refresh:
                    self._refresh_chart()
                if self.config.get("poll_minute_chart", True):
                    self._chart_timer.start()
                else:
                    self._chart_timer.stop()
            else:
                self.detail_stack.setCurrentIndex(0)
                self._reset_detail_header()
                self._chart_timer.stop()
        else:
            self._chart_timer.stop()
            self._heat_closed_w = None
            try:
                self.detail_panel.setVisible(False)
                self.split_grip.setVisible(False)
            except Exception:
                pass
            self._reset_detail_header()
            if was and heat_vis:
                # 释放的分时宽度优先给热力图（直到 420 上限），之后剩余由窗口收缩收回
                freed = max(0, old_dw) + SPLIT_HIT
                expanded = min(HEAT_MAX_W, max(int(self._heat_width or HEAT_DEFAULT_W), old_hw + freed))
                if expanded != int(self._heat_width):
                    self._heat_width = int(expanded)
                    self.config.data["heat_width"] = int(expanded)
                    self._width_save_timer.start()
        self._apply_min_width()
        if fit:
            if open_:
                self._fit_window_to_panels(shrink=False, expand=True)
            else:
                self._fit_window_to_panels(shrink=True, expand=False)
        self._apply_layout_widths()
        self._index_relayout()

    def toggle_chart_panel(self) -> None:
        """标题栏分时图按钮：整体隐藏 / 显示分时窗口（与热力图按钮一致的开关模式）。"""
        if self._detail_visible:
            self.close_chart()
            return
        code = self._chart_code or self.quote_list.current_code()
        if code:
            self.open_chart(code)
        else:
            self._set_chart_open(True)

    def open_add_stock(self) -> None:
        """Ctrl+F：打开添加股票面板（沿用当前自选分组逻辑）。"""
        from app.ui.add_symbol_dialog import AddSymbolDialog
        gid = self.quote_list._active_group or self.config.GROUP_ALL
        dlg = AddSymbolDialog("stock", self.config,
                              parent=self if self.isVisible() else None,
                              group_gid=gid)
        if dlg.exec() and dlg.added_code:
            code = dlg.added_code
            if gid != self.config.GROUP_ALL and code not in self.config.group_codes(gid):
                self.config.toggle_group_stock(gid, code)
            bus().config_changed.emit()
            QTimer.singleShot(0, lambda: self.quote_list.select_code(code))

    def open_chart(self, code: str) -> None:
        # 用户主动点击股票：短时间内屏蔽自动收拢，确保分时图一定展开
        self._manual_chart_lock = True
        QTimer.singleShot(1000, lambda: setattr(self, "_manual_chart_lock", False))
        self._chart_code = code
        self._chart_name = ""
        self._chart_fail_until = 0.0
        self._chart_seq += 1
        self.quote_list.select_code(code)
        self.detail_stack.setCurrentIndex(1)
        self._set_chart_open(True, refresh=False)
        self._update_detail_header(code)
        self._refresh_chart()
        if self.config.get("poll_minute_chart", True):
            self._chart_timer.start()

    def close_chart(self) -> None:
        """隐藏整个分时窗口（✕ / 手势 / Esc / 标题栏按钮 / 宽度自动收拢共用）。"""
        self._manual_chart_lock = False
        self._set_chart_open(False)

    def show_list(self) -> None:
        self.close_chart()

    @staticmethod
    def _period_key(date: str, mode: str) -> str:
        s = str(date or "")
        if mode == "month":
            return s[:7]
        if mode == "quarter":
            year = s[:4] or "0000"
            try:
                month = int(s[5:7] or "1")
            except ValueError:
                month = 1
            return f"{year}Q{(month - 1) // 3 + 1}"
        if mode == "year":
            return s[:4] or "0000"
        return s

    @classmethod
    def _aggregate_klines(cls, data: ChartData, mode: str) -> ChartData:
        """日K按自然月/季/年聚合为周期间K线：开=首日开，高/低/量取极值/合计，收=末日收。"""
        if mode == "day" or not getattr(data, "klines", None):
            return data
        groups: dict[str, KLinePoint] = {}
        for k in data.klines:
            key = cls._period_key(k.date, mode)
            cur = groups.get(key)
            if cur is None:
                groups[key] = KLinePoint(
                    date=key, open=float(k.open), close=float(k.close),
                    high=float(k.high), low=float(k.low),
                    volume=float(k.volume or 0.0), amount=float(k.amount or 0.0),
                    change_pct=float(k.change_pct or 0.0),
                )
                continue
            cur.close = float(k.close)
            cur.high = max(cur.high, float(k.high))
            cur.low = min(cur.low, float(k.low))
            cur.volume += float(k.volume or 0.0)
            cur.amount += float(k.amount or 0.0)
        return ChartData(code=data.code, name=data.name, status=data.status,
                         message=data.message, points=[], prev_close=data.prev_close,
                         klines=list(groups.values()))

    def _refresh_chart(self) -> None:
        """仅发起后台取数请求，不在 UI 线程做网络/计算。"""
        code = self._chart_code
        if not code or self._chart_bridge.busy:
            return
        if time.monotonic() < self._chart_fail_until:
            return
        mode = self.chart.mode
        if mode in K_MODES:
            label = {"day": "日K", "month": "月K", "quarter": "季K", "year": "年K"}[mode]
            limit = 120 if mode == "day" else 800
        else:
            label = "分时"
            limit = 0
        # 后台定时刷新保留当前走势，仅在首次/切换股票或模式时显示加载遮罩，
        # 避免每 5 秒"加载中…"覆盖图表造成闪烁。
        if not self.chart.has_plot_data() or getattr(self.chart, "_data_code", "") != code:
            self.chart.start_loading(f"正在获取{label}数据…")
        q = self._quotes_cache.get(code)
        if q is not None and mode not in K_MODES:
            self.chart.set_prev_close(code, getattr(q, "prev_close", 0.0))
        self._chart_seq = self._chart_bridge.request(
            code, mode, limit, self.config.get("quant", {}))

    def _on_chart_loaded(self, res: dict) -> None:
        """后台结果回到 UI 线程：只做渲染。"""
        code = res.get("code") or ""
        mode = res.get("mode") or "minute"
        cur_mode = self.chart.mode
        if (res.get("seq") != self._chart_seq or code != self._chart_code
                or mode != (cur_mode if cur_mode in K_MODES else "minute")):
            return
        if not res.get("ok"):
            self._chart_fail_until = time.monotonic() + 30.0
            if self.chart.has_plot_data():
                # 已有走势时保留旧图，不切成错误遮罩
                self._on_status("warn", "分时数据源暂时不可达，已保留上次走势")
            else:
                self.chart.set_error(res.get("err") or "数据源暂时不可达，请稍后重试或切换其他股票")
            self._update_detail_header(code)
            return
        self._chart_fail_until = 0.0
        data: ChartData = res["data"]
        if data.name:
            self._chart_name = data.name
        try:
            if mode in K_MODES:
                label = {"day": "日K", "month": "月K", "quarter": "季K", "year": "年K"}[mode]
                shown = self._aggregate_klines(data, mode)
                self.chart.set_data(shown, [], f"{label} · MA5/10/20")
            else:
                q = self._quotes_cache.get(code)
                if q is not None:
                    self.chart.set_prev_close(code, getattr(q, "prev_close", 0.0))
                self.chart.set_data(data, res.get("sigs") or [], "分时 · 均价线 / 买卖点")
        except Exception:
            if self.chart.has_plot_data():
                self._on_status("warn", "分时数据源暂时不可达，已保留上次走势")
            else:
                self.chart.set_error("数据源暂时不可达，请稍后重试或切换其他股票")
        self._update_detail_header(code)

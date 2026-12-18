"""系统托盘图标：驻留、右键菜单、气泡提醒、稳定显隐。"""
from __future__ import annotations

import time

from app.core.bus import bus
from app.core.theme import tokens
from app.qt_compat import (
    QSystemTrayIcon, QMenu, QAction, QIcon, QPixmap, QPainter, QPen, QBrush, QColor,
    QTimer, Signal, Qt, QRectF, QPointF, QPolygonF,
)


def _with_alpha(color, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(alpha)
    return c


def _render_icon(t: dict, side: int, small: bool) -> QPixmap:
    """在 side×side 画布上绘制小牛读书图标；small 时简化细节、加粗轮廓。"""
    pm = QPixmap(side, side)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(side / 64.0, side / 64.0)
    p.setPen(Qt.NoPen)

    bg = QColor(t["panel_alt"])
    body = _with_alpha(t["foreground"], 255 if small else 238)
    body_soft = _with_alpha(t["foreground"], 210 if small else 170)
    dark = QColor(t["background"])
    muzzle = QColor(t["panel_alt"])
    primary = QColor(t["primary"])
    rise = QColor(t["up"])

    # 背板圆角
    p.setBrush(bg)
    p.drawRoundedRect(QRectF(1.5, 1.5, 61, 61), 14, 14)

    # 小角
    p.setBrush(body_soft)
    if small:
        p.drawPolygon(QPolygonF([QPointF(18, 11), QPointF(13, 2), QPointF(27, 7)]))
        p.drawPolygon(QPolygonF([QPointF(46, 11), QPointF(51, 2), QPointF(37, 7)]))
    else:
        p.drawPolygon(QPolygonF([QPointF(21, 10), QPointF(18, 3), QPointF(27, 7)]))
        p.drawPolygon(QPolygonF([QPointF(43, 10), QPointF(46, 3), QPointF(37, 7)]))

    # 耳朵
    if small:
        p.drawEllipse(QRectF(6, 12, 15, 10))
        p.drawEllipse(QRectF(43, 12, 15, 10))
    else:
        p.drawEllipse(QRectF(9, 13, 13, 9))
        p.drawEllipse(QRectF(42, 13, 13, 9))
        p.setBrush(_with_alpha(t["up"], 90))
        p.drawEllipse(QRectF(12, 15, 7, 5))
        p.drawEllipse(QRectF(45, 15, 7, 5))

    # 头 + 口鼻
    p.setBrush(body)
    head = QRectF(13, 5, 38, 29) if small else QRectF(17, 7, 30, 26)
    p.drawEllipse(head)
    p.setBrush(muzzle)
    snout = QRectF(22, 21, 20, 12) if small else QRectF(24.5, 22, 15, 10.5)
    p.drawEllipse(snout)

    # 眼睛
    p.setBrush(dark)
    if small:
        p.drawEllipse(QRectF(21.5, 15.5, 5.5, 6.5))
        p.drawEllipse(QRectF(37, 15.5, 5.5, 6.5))
    else:
        p.drawEllipse(QRectF(24.5, 16.5, 3.6, 4.6))
        p.drawEllipse(QRectF(35.9, 16.5, 3.6, 4.6))
        p.setBrush(body)
        p.drawEllipse(QRectF(25.6, 17.4, 1.1, 1.4))
        p.drawEllipse(QRectF(37.0, 17.4, 1.1, 1.4))
        p.setBrush(body_soft)
        p.drawEllipse(QRectF(28.3, 25.4, 1.5, 1.2))
        p.drawEllipse(QRectF(34.2, 25.4, 1.5, 1.2))
        pen = QPen(body_soft, 1.1)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(QRectF(28.5, 26.2, 7, 4.2), 20 * 16, 140 * 16)
        p.setPen(Qt.NoPen)

    # 抱住书本的两只蹄子；大图标另画身体
    if not small:
        p.setBrush(body_soft)
        p.drawRoundedRect(QRectF(23, 32, 18, 12), 5, 5)
    arm = QPen(body, 6 if small else 4.2)
    arm.setCapStyle(Qt.RoundCap)
    p.setPen(arm)
    p.drawLine(QPointF(23, 38), QPointF(15, 43))
    p.drawLine(QPointF(41, 38), QPointF(49, 43))
    p.setPen(Qt.NoPen)

    # 摊开的书：两页 + 书脊
    page = _with_alpha(t["foreground"], 255 if small else 246)
    p.setBrush(page)
    p.setPen(QPen(primary, 2.2 if small else 1.1))
    if small:
        left = [QPointF(7, 38), QPointF(32, 33), QPointF(32, 56), QPointF(7, 59)]
        right = [QPointF(32, 33), QPointF(57, 38), QPointF(57, 59), QPointF(32, 56)]
    else:
        left = [QPointF(10, 40), QPointF(31, 36), QPointF(31, 54), QPointF(10, 57)]
        right = [QPointF(31, 36), QPointF(52, 40), QPointF(52, 57), QPointF(31, 54)]
    p.drawPolygon(QPolygonF(left))
    p.drawPolygon(QPolygonF(right))
    p.drawLine(left[1], left[2])
    p.setPen(Qt.NoPen)

    # 大图标左页画几行文字
    if not small:
        text_pen = QPen(_with_alpha(t["muted_foreground"], 180), 1.0)
        text_pen.setCapStyle(Qt.RoundCap)
        p.setPen(text_pen)
        for y, x2 in ((42, 25), (46, 27), (50, 24)):
            p.drawLine(QPointF(14, y), QPointF(x2, y - 0.6))
        p.setPen(Qt.NoPen)

    # 右页：连续上涨的 K 线
    wick = QPen(rise, 2.2 if small else 1.1)
    wick.setCapStyle(Qt.RoundCap)
    p.setPen(wick)
    candles = (((38, 45, 53), (45, 40, 52), (52, 35, 51)) if small
               else ((35, 48, 53), (40, 45, 52), (45, 42, 51), (50, 38, 50)))
    for x, hi, lo in candles:
        p.drawLine(QPointF(x, hi - 2), QPointF(x, lo + 1))
    p.setPen(Qt.NoPen)
    p.setBrush(rise)
    bw = 4.2 if small else 2.5
    for x, hi, lo in candles:
        p.drawRect(QRectF(x - bw / 2.0, hi, bw, max(2.0, lo - hi)))
    p.end()
    return pm


def make_icon(t: dict | None = None) -> QIcon:
    """托盘图标：可爱小牛犊抱着书本学习，书页上是连续上涨的 K 线。

    全部用 QPainter 矢量自绘、无外部资源；配色取自当前主题令牌，
    黑白学习模式下自动变灰阶，红涨绿跌模式下 K 线为上涨色。
    16/20/32px 使用简化加粗版，保证系统托盘小尺寸下仍能辨认。
    """
    t = t or tokens()
    icon = QIcon()
    for size, small in ((128, False), (64, False), (32, True), (20, True), (16, True)):
        pm = _render_icon(t, size, small)
        icon.addPixmap(pm, QIcon.Normal, QIcon.Off)
        icon.addPixmap(pm, QIcon.Active, QIcon.Off)
        icon.addPixmap(pm, QIcon.Selected, QIcon.Off)
    return icon


class TrayIcon(QSystemTrayIcon):
    """托盘图标。

    交互语义（仅保留单击）：
      - 单击：立即显示/隐藏当前所选模式的窗口或悬浮面板，绝不影响任务栏模式。
      - 双击：不再绑定任何功能；Windows 双击序列里的首个 Trigger 已按单击处理，
        后续 DoubleClick 及可能补发的 Trigger 被忽略，等效于只单击一次。
      - 任务栏模式仅由托盘右键菜单或设置页显式开关。
    """
    def __init__(self, parent=None):
        super().__init__(make_icon(), parent)
        self.setToolTip("学习小助手 · 单击显示/隐藏面板")
        self.menu = QMenu()
        # 右键菜单：三种展示模式放最外层（均可同时勾选），再放设置 / 退出
        self.act_taskbar = self.menu.addAction("任务栏模式")
        self.act_float = self.menu.addAction("悬浮模式")
        self.act_window = self.menu.addAction("窗口模式")
        self.act_show = self.act_window          # 兼容旧引用
        for act in (self.act_taskbar, self.act_float, self.act_window):
            act.setCheckable(True)
        self.mode_menu = self.menu                # 兼容旧引用：模式项已提升到最外层
        self.menu.addSeparator()
        self.act_settings = self.menu.addAction("设置")
        self.menu.addSeparator()
        self.act_quit = self.menu.addAction("退出")
        # “关于”已移入设置页，托盘不再提供入口
        self.act_about = None
        try:
            from app.ui.icons import make_icon as _mk
            self.act_window.setIcon(_mk("chart", size=16))
            self.act_float.setIcon(_mk("pin", size=16))
            self.act_taskbar.setIcon(_mk("tray", size=16))
            self.act_settings.setIcon(_mk("settings", size=16))
            self.act_quit.setIcon(_mk("close", size=16))
        except Exception:
            pass
        self.setContextMenu(self.menu)

        # 双击序列后短暂忽略可能补发的 Trigger（Windows 双击 = Trigger → DoubleClick）
        self._suppress_until = 0.0

        self.activated.connect(self._on_activated)
        bus().alert_triggered.connect(self.on_alert)

    # PySide6/PyQt5 通用信号
    activate_requested = Signal()       # 单击：显隐面板（立即执行）
    float_requested = Signal()
    window_requested = Signal()

    def sync_modes(self, config) -> None:
        """按当前配置同步“展示模式”子菜单勾选（三种模式可同时勾选）。"""
        try:
            if hasattr(config, "window_mode"):
                window = bool(config.window_mode())
                floating = bool(config.float_mode())
            else:
                legacy = config.display_mode() if hasattr(config, "display_mode") else "window"
                window = legacy == "window"
                floating = legacy == "float"
            taskbar = bool(config.taskbar_mode()) if hasattr(config, "taskbar_mode") else bool(
                config.get("taskbar_mode", False))
            for action, on, name in (
                (self.act_taskbar, taskbar, "任务栏模式"),
                (self.act_float, floating, "悬浮模式"),
                (self.act_window, window, "窗口模式"),
            ):
                action.blockSignals(True)
                action.setChecked(on)
                action.blockSignals(False)
                action.setText(f"✓ {name}" if on else name)
        except Exception:
            pass

    def set_scheme(self, scheme: str | None = None) -> None:
        """配色切换时同步托盘图标（黑白模式下也保持灰阶）。"""
        try:
            self.setIcon(make_icon(tokens(scheme) if scheme else None))
        except Exception:
            pass

    def _on_activated(self, reason) -> None:
        now = time.monotonic()
        if reason == QSystemTrayIcon.DoubleClick:
            # 双击功能已取消：忽略 DoubleClick，并屏蔽同一双击序列可能补发的 Trigger
            self._suppress_until = now + 0.20
            return
        if reason == QSystemTrayIcon.Trigger:
            # 双击尾部可能补发的 Trigger 不重复触发面板显隐
            if now < self._suppress_until:
                return
            # 单击：立即显隐当前面板（不影响任务栏模式）
            self.activate_requested.emit()

    def notify(self, title: str, msg: str) -> None:
        try:
            if self.supportsMessages():
                self.showMessage(title, msg, QSystemTrayIcon.Information, 6000)
        except Exception:
            # 托盘消息失败不应影响主程序运行
            pass

    def on_alert(self, event) -> None:
        arrow = "▲上涨" if event.kind == "up" else "▼下跌"
        title = f"预警：{event.name or event.code} {arrow}"
        msg = (f"现价 {event.price:.2f}，涨跌幅 {event.change_pct:+.2f}%，"
               f"阈值 {event.threshold:+.2f}%\n时间 {event.time}")
        self.notify(title, msg)

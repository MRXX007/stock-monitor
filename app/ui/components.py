"""Libra Design System · Qt 组件契约封装。

组件规范：
  Modal（仅 sm/md/lg，玻璃浮层）/ Button（primary / ghost 两档 + 兼容变体）/
  Input / Select / Checkbox（16px 圆角方框）/ Switch（36×20 胶囊）/
  RadioGroup（分段胶囊）/ NumberInput / DecimalInput / Slider /
  MarketTable（去竖线、弱横线、空态居中）/ PriceDisplay（等宽右对齐）/
  EmptyState（统一空态 / loading）。

所有样式走全局 QSS（app.ui.theme）与令牌（app.core.theme），
组件内部不出现任何一次性颜色、圆角、间距魔法值。
"""
from __future__ import annotations

from app.core.theme import RADIUS, SPACE, tokens
from app.qt_compat import (
    QDialog, QApplication, QFrame, QPushButton, QLineEdit, QComboBox, QCheckBox, QSpinBox,
    QDoubleSpinBox, QSlider, QLabel, QWidget, QSize, Qt, QPainter, QColor,
    QPen, QBrush, QRectF, QTableWidget, QAbstractItemView, QGraphicsDropShadowEffect,
    QVBoxLayout, QHBoxLayout, QSizePolicy, QFontMetrics, QLinearGradient,
    QHeaderView, QEvent, QPointF,
)
from app.ui.theme import mono_font, ui_font, window_opacity

# 弹窗尺寸令牌：只允许 sm / md / lg（固定宽度，禁止自定义 width）
MODAL_SIZES = {
    "sm": (380, 0),
    "md": (580, 0),
    "lg": (900, 640),
}

# 按钮变体 → QSS objectName
_BUTTON_VARIANTS = {
    "primary": "primaryBtn",
    "secondary": "",
    "ghost": "ghostBtn",
    "icon": "iconBtn",
    "mode": "modeBtn",
    "danger": "dangerBtn",
    "heatTab": "heatTabBtn",
}


class Modal(QDialog):
    """统一玻璃弹窗：居中父窗 + Esc 关闭 + 仅 sm/md/lg 三档尺寸。

    玻璃质感：半透明深色渐变底 + 1px 半透明白边 + 顶部内高光 + 柔和阴影 + 大圆角。
    """

    RADIUS_PX = 18

    def __init__(self, parent=None, title: str = "", size: str = "md", resizable: bool = False,
                 modeless: bool = False):
        super().__init__(parent)
        self._resizable = bool(resizable)
        self._modeless = bool(modeless)
        self._resize_gp = None
        self._resize_start_size = None
        if size not in MODAL_SIZES:
            size = "md"
        self.modal_size = size
        width, min_h = MODAL_SIZES[size]
        if title:
            self.setWindowTitle(title)
        self.setObjectName("libraModal")
        # 不强制全局置顶：弹窗作为主窗的附属窗口自然浮在主窗之上，
        # 解决主窗关闭置顶后设置/算法统计弹窗仍压在所有软件最上层的问题。
        flags = Qt.Dialog | Qt.FramelessWindowHint
        self.setWindowFlags(flags)
        # 默认模态；设置/算法统计等改为非模态（modeless=True），存在时可操作其它界面
        self.setModal(not self._modeless)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        if self._resizable:
            self.setMinimumWidth(width)
            self.resize(width, max(360, int(min_h or 0)))
        else:
            self.setFixedWidth(width)
        if min_h:
            self.setMinimumHeight(min_h)
        self._centered_once = False
        # 柔和阴影：颜色固定为黑（不属于主题色），模糊半径按 --shadow-modal 量级
        try:
            eff = QGraphicsDropShadowEffect(self)
            eff.setBlurRadius(48)
            eff.setOffset(0, 16)
            sc = QColor(tokens()["background"])
            sc.setAlpha(190)
            eff.setColor(sc)
            self.setGraphicsEffect(eff)
        except Exception:
            pass
        # 右上角传统关闭按钮（×）：所有 Modal 子类统一拥有，置于内容之上
        try:
            self._close_btn = QPushButton("×", self)
            self._close_btn.setObjectName("modalClose")
            self._close_btn.setCursor(Qt.PointingHandCursor)
            self._close_btn.setToolTip("关闭")
            self._close_btn.setFixedSize(30, 30)
            self._close_btn.clicked.connect(self.reject)
            self._close_btn.raise_()
        except Exception:
            self._close_btn = None

    def resizeEvent(self, event):
        # X 按钮始终贴在右上角（圆角内缩）
        try:
            btn = getattr(self, "_close_btn", None)
            if btn is not None:
                btn.move(self.width() - 42, 10)
        except Exception:
            pass
        super().resizeEvent(event)

    def paintEvent(self, event):
        """磨砂玻璃外壳：Qt 无跨平台 backdrop blur，使用半透明渐变 + 白边 + 顶部内高光模拟。"""
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        radius = float(self.RADIUS_PX)
        grad = QLinearGradient(0.0, 0.0, 0.0, float(self.height()))
        c_top = QColor(t["surface_3"])
        c_top.setAlpha(236)
        c_bot = QColor(t["surface_1"])
        c_bot.setAlpha(244)
        grad.setColorAt(0.0, c_top)
        grad.setColorAt(1.0, c_bot)
        p.setBrush(QBrush(grad))
        bc = QColor(t["foreground"]); bc.setAlpha(30)
        p.setPen(QPen(bc, 1))
        p.drawRoundedRect(r, radius, radius)
        # 顶部内高光
        hc = QColor(t["foreground"]); hc.setAlpha(38)
        p.setPen(QPen(hc, 1))
        p.drawLine(int(r.left() + radius + 8), 2, int(r.right() - radius - 8), 2)
        if getattr(self, "_resizable", False):
            gc = QColor(t["muted_foreground"])
            for i in range(3):
                off = 6 + i * 4
                p.drawLine(int(r.right() - off - 2), int(r.bottom() - 4),
                           int(r.right() - 4), int(r.bottom() - off - 2))
        p.end()

    def _in_resize_grip(self, pos) -> bool:
        return (self._resizable and pos.x() >= self.width() - 18
                and pos.y() >= self.height() - 18)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position() if hasattr(event, "position") else event.pos()
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            if self._in_resize_grip(pos):
                self._resize_gp = gp
                self._resize_start_size = self.size()
            else:
                self._drag_gp = gp
                self._drag_wp = self.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position() if hasattr(event, "position") else event.pos()
        if self._resize_gp is not None and (event.buttons() & Qt.LeftButton):
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            d = gp - self._resize_gp
            self.resize(max(self.minimumWidth(), self._resize_start_size.width() + d.x()),
                        max(self.minimumHeight(), self._resize_start_size.height() + d.y()))
            return
        if self._resizable:
            self.setCursor(Qt.SizeFDiagCursor if self._in_resize_grip(pos) else Qt.ArrowCursor)
        if getattr(self, "_drag_gp", None) is not None and (event.buttons() & Qt.LeftButton):
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            self.move(self._drag_wp + (gp - self._drag_gp))
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_gp = None
        self._resize_gp = None
        self._resize_start_size = None
        super().mouseReleaseEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        btn = getattr(self, "_close_btn", None)
        if btn is not None:
            btn.move(self.width() - 42, 10)
            btn.raise_()
        self.setWindowOpacity(window_opacity())
        self.raise_()
        self.activateWindow()
        if not self._centered_once:
            self._center_on_parent()
            self._centered_once = True

    def _center_on_parent(self) -> None:
        try:
            p = self.parentWidget()
            fg = self.frameGeometry()
            if p is None:
                # 无父窗（如悬浮模式下打开）：居中到主屏幕可用区域
                scr = QApplication.primaryScreen()
                if scr is None:
                    return
                ag = scr.availableGeometry()
                self.move(ag.x() + (ag.width() - fg.width()) // 2,
                          ag.y() + (ag.height() - fg.height()) // 2)
                return
            pg = p.window().frameGeometry()
            self.move(pg.x() + (pg.width() - fg.width()) // 2,
                      pg.y() + (pg.height() - fg.height()) // 2)
        except Exception:
            pass

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)


class Button(QPushButton):
    """统一按钮：主用 primary / ghost 两档；兼容 secondary / icon / mode / danger / heatTab。"""

    def __init__(self, text: str = "", variant: str = "secondary", parent=None):
        super().__init__(text, parent)
        self.variant = variant if variant in _BUTTON_VARIANTS else "secondary"
        obj = _BUTTON_VARIANTS[self.variant]
        if obj:
            self.setObjectName(obj)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        if self.variant in ("primary", "ghost", "secondary", "danger"):
            self.setMinimumHeight(32)


class Input(QLineEdit):
    """统一文本输入（高 36、圆角 8）。"""

    def __init__(self, text: str = "", parent=None, placeholder: str = ""):
        super().__init__(text, parent)
        if placeholder:
            self.setPlaceholderText(placeholder)
        self.setMinimumHeight(36)


class Select(QComboBox):
    """统一下拉选择（自绘 chevron，避免原生箭头与高饱和蓝）。"""

    def __init__(self, items=None, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(36)
        for it in items or []:
            self.addItem(str(it))

    def paintEvent(self, event):
        super().paintEvent(event)
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(t["muted_foreground"]), 1.5)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        cx = self.width() - 17.0
        cy = self.height() / 2.0
        p.drawPolyline([QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2.5), QPointF(cx + 4, cy - 2)])
        p.end()


class Checkbox(QCheckBox):
    """统一复选：16px 圆角方框 + 自绘勾选，选中用低饱和 accent（非系统蓝）。"""

    BOX = 16

    def __init__(self, text: str = "", checked: bool = False, parent=None):
        super().__init__(str(text), parent)
        self.setChecked(bool(checked))
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(24)

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        return QSize(self.BOX + SPACE["2"] + fm.horizontalAdvance(self.text()) + 2,
                     max(24, fm.height() + 6))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        enabled = self.isEnabled()
        checked = self.isChecked()
        x, y = 0.0, (self.height() - self.BOX) / 2.0
        box = QRectF(x + 0.5, y + 0.5, self.BOX - 1.0, self.BOX - 1.0)
        if checked:
            bg = QColor(t["primary"])
            border = QColor(t["primary"])
        else:
            bg = QColor(t["input"])
            border = QColor(t["foreground"])
            border.setAlpha(46)
        if not enabled:
            bg.setAlpha(120)
            border.setAlpha(50)
        p.setBrush(QBrush(bg))
        p.setPen(QPen(border, 1))
        p.drawRoundedRect(box, RADIUS["sm"], RADIUS["sm"])
        if checked:
            pen = QPen(QColor(t["on_primary"]), 1.9)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPolyline([QPointF(x + 3.8, y + 8.3), QPointF(x + 6.8, y + 11.2), QPointF(x + 12.3, y + 5.0)])
        # 文本
        color = QColor(t["foreground"] if enabled else t["muted"])
        p.setPen(color)
        p.setFont(self.font())
        tr = self.rect().adjusted(self.BOX + SPACE["2"], 0, 0, 0)
        p.drawText(tr, int(Qt.AlignLeft | Qt.AlignVCenter), self.text())
        if self.hasFocus():
            fr = self.rect().adjusted(0, 1, -1, -1)
            fc = QColor(t["primary"])
            fc.setAlpha(90)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(fc, 1))
            p.drawRoundedRect(QRectF(fr), RADIUS["sm"], RADIUS["sm"])
        p.end()


class Switch(QCheckBox):
    """统一开关：36×20 胶囊轨道 + 圆形滑块，选中用低饱和 accent。"""

    W, H = 36, 20

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setChecked(bool(checked))
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def sizeHint(self):
        return QSize(self.W, self.H)

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        radius = r.height() / 2.0
        on = self.isChecked()
        if on:
            track = QColor(t["primary"])
        else:
            track = QColor(t["surface_3"])
        if not self.isEnabled():
            track.setAlpha(110)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(track))
        p.drawRoundedRect(r, radius, radius)
        # 滑块 14px
        d = 14.0
        x = (w - d - 3.0) if on else 3.0
        y = (h - d) / 2.0
        knob = QColor(t["knob"]) if on else QColor(t["muted_foreground"])
        if not self.isEnabled():
            knob.setAlpha(150)
        p.setBrush(QBrush(knob))
        p.drawEllipse(QRectF(x, y, d, d))
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            fc = QColor(t["primary"])
            fc.setAlpha(100)
            p.setPen(QPen(fc, 1))
            p.drawRoundedRect(r.adjusted(-1.5, -1.5, 1.5, 1.5), radius + 1.5, radius + 1.5)
        p.end()


class RadioGroup(QWidget):
    """统一单选组（分段胶囊 / tab / 周期切换），值变化发出 on_changed 回调。"""

    def __init__(self, options=None, value=None, on_changed=None, parent=None,
                 variant: str = "mode", spacing: int = SPACE["1"], height: int = 24):
        super().__init__(parent)
        self._options = list(options or [])
        self._buttons = {}
        self._value = value if value is not None else (self._options[0][0] if self._options else None)
        self._on_changed = on_changed
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(int(spacing))
        for val, label in self._options:
            btn = Button(str(label), variant=variant, parent=self)
            btn.setCheckable(True)
            btn.setFixedHeight(int(height))
            btn.setChecked(val == self._value)
            btn.clicked.connect(lambda _c=False, v=val: self.set_value(v))
            lay.addWidget(btn)
            self._buttons[val] = btn
        lay.addStretch(1)

    def value(self):
        return self._value

    def set_value(self, value, emit: bool = True) -> None:
        if value not in self._buttons:
            return
        if value == self._value:
            self._buttons[value].setChecked(True)
            return
        self._value = value
        for val, btn in self._buttons.items():
            btn.setChecked(val == value)
        if emit and callable(self._on_changed):
            self._on_changed(value)


class _SpinArrows:
    """QSpinBox / QDoubleSpinBox 自绘上下箭头（QSS 隐藏原生箭头）。"""

    @staticmethod
    def paint(widget) -> None:
        if not widget.isEnabled():
            return
        t = tokens()
        p = QPainter(widget)
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(t["muted_foreground"]), 1.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        cx = widget.width() - 13.0
        cy = widget.height() / 2.0
        p.drawPolyline([QPointF(cx - 3.5, cy - 4.0), QPointF(cx, cy - 7.5), QPointF(cx + 3.5, cy - 4.0)])
        p.drawPolyline([QPointF(cx - 3.5, cy + 4.0), QPointF(cx, cy + 7.5), QPointF(cx + 3.5, cy + 4.0)])
        p.end()


class NumberInput(QSpinBox):
    """整数输入（统一令牌样式：高 36、圆角 8）。"""

    def __init__(self, value: int = 0, lo: int = 0, hi: int = 100, suffix: str = "",
                 step: int = 1, parent=None):
        super().__init__(parent)
        self.setRange(int(lo), int(hi))
        self.setSingleStep(int(step))
        if suffix:
            self.setSuffix(suffix)
        self.setValue(int(value))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(36)

    def paintEvent(self, event):
        super().paintEvent(event)
        _SpinArrows.paint(self)


class DecimalInput(QDoubleSpinBox):
    """小数输入（统一令牌样式：高 36、圆角 8）。"""

    def __init__(self, value: float = 0.0, lo: float = -100.0, hi: float = 100.0,
                 suffix: str = "", decimals: int = 2, step: float = 0.1, parent=None):
        super().__init__(parent)
        self.setDecimals(int(decimals))
        self.setRange(float(lo), float(hi))
        self.setSingleStep(float(step))
        if suffix:
            self.setSuffix(suffix)
        self.setValue(float(value))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(36)

    def paintEvent(self, event):
        super().paintEvent(event)
        _SpinArrows.paint(self)


class Slider(QSlider):
    """统一滑轨。"""

    def __init__(self, value: int = 50, lo: int = 0, hi: int = 100, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setRange(int(lo), int(hi))
        self.setValue(int(value))
        self.setFocusPolicy(Qt.StrongFocus)


class PriceDisplay(QLabel):
    """数值显示：等宽字体 + 固定宽度右对齐 + 涨跌令牌着色（不换行、不抖动）。"""

    def __init__(self, text: str = "--", size: int = 10, bold: bool = False,
                 width: int = 0, align_right: bool = True, parent=None):
        super().__init__(str(text), parent)
        self.setFont(mono_font(size, bold))
        self.setAlignment((Qt.AlignRight if align_right else Qt.AlignLeft) | Qt.AlignVCenter)
        if width:
            self.setFixedWidth(int(width))
        self.setProperty("libraNumeric", True)
        self._token_color = tokens()["flat"]
        self._applied_ss = ""

    def _apply_color(self, color: str) -> None:
        """颜色未变不重设样式表，避免每 tick 触发 Qt polish。"""
        ss = f"color:{color};"
        if ss != self._applied_ss:
            self._applied_ss = ss
            self.setStyleSheet(ss)

    def set_value(self, text: str, color: str = "") -> None:
        """color 必须为令牌颜色（quote_color / tokens() 返回）。"""
        s = str(text)
        if self.text() != s:
            self.setText(s)
        if color:
            self._token_color = color
        self._apply_color(self._token_color)

    def set_token_color(self, color: str) -> None:
        self._token_color = color
        self._apply_color(color)


class EmptyState(QFrame):
    """统一空态 / loading 占位：图标 + 标题 + 提示。

    bare=True 时透明（用于图表内覆盖），默认使用 --surface-1 卡片底。
    """

    def __init__(self, icon_name: str = "chart", title: str = "", hint: str = "",
                 parent=None, bare: bool = False):
        super().__init__(parent)
        self._bare = bool(bare)
        self._icon_name = icon_name
        self.setObjectName("chartEmpty" if bare else "emptyPanel")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE["6"], SPACE["6"], SPACE["6"], SPACE["6"])
        lay.setSpacing(SPACE["2"])
        lay.addStretch(1)
        self.icon_label = QLabel(self)
        self.icon_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.icon_label, 0, Qt.AlignHCenter)
        self.lbl_title = QLabel(self)
        self.lbl_title.setAlignment(Qt.AlignCenter)
        self.lbl_title.setFont(ui_font(11, bold=True))
        lay.addWidget(self.lbl_title)
        self.lbl_hint = QLabel(self)
        self.lbl_hint.setAlignment(Qt.AlignCenter)
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setFont(ui_font(9))
        self.lbl_hint.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay.addWidget(self.lbl_hint)
        lay.addStretch(1)
        self.set_content(title, hint, icon_name)

    def set_content(self, title: str, hint: str = "", icon_name: str | None = None) -> None:
        t = tokens()
        if icon_name is not None and icon_name != self._icon_name:
            self._icon_name = icon_name
        try:
            from app.ui.icons import make_icon
            icon = make_icon(self._icon_name, color=t["muted_foreground"], size=34)
            pm = icon.pixmap(34, 34)
            self.icon_label.setPixmap(pm)
            self.icon_label.setVisible(not pm.isNull() and bool(self._icon_name))
        except Exception:
            self.icon_label.setVisible(False)
        self.lbl_title.setText(str(title or ""))
        self.lbl_title.setStyleSheet(f"color:{t['foreground']};")
        self.lbl_hint.setText(str(hint or ""))
        self.lbl_hint.setStyleSheet(f"color:{t['muted_foreground']};")
        self.lbl_hint.setVisible(bool(hint))
        self.icon_label.setVisible(self.lbl_title.text() != "" or self.lbl_hint.isVisible())


class MarketTable(QTableWidget):
    """统一行情/记录表格：去竖线、弱横线、整行选择、只读、固定行高、空态居中。"""

    def __init__(self, headers=None, widths=None, row_h: int = 36, parent=None):
        headers = list(headers or [])
        super().__init__(0, len(headers), parent)
        self.setHorizontalHeaderLabels([str(h) for h in headers])
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(int(row_h))
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWordWrap(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        hh = self.horizontalHeader()
        hh.setFixedHeight(34)
        hh.setHighlightSections(False)
        hh.setSectionsClickable(False)
        try:
            hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        except Exception:
            pass
        if widths:
            for i, w in enumerate(widths):
                if w:
                    self.setColumnWidth(i, int(w))
        self._empty_text = ""
        self._empty = QLabel("", self.viewport())
        self._empty.setObjectName("tableEmpty")
        self._empty.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self._empty.setWordWrap(True)
        self._empty.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._empty.hide()
        self.viewport().installEventFilter(self)

    def set_empty_text(self, text: str) -> None:
        self._empty_text = str(text or "")
        self._empty.setText(self._empty_text)
        self.refresh_empty()

    def refresh_empty(self) -> None:
        show = self.rowCount() == 0 and bool(self._empty_text)
        self._empty.setVisible(show)
        if show:
            self._place_empty()

    def _place_empty(self) -> None:
        try:
            vr = self.viewport().rect()
            h = min(72, max(32, vr.height() - SPACE["4"]))
            self._empty.setGeometry(vr.left() + SPACE["4"], vr.top() + SPACE["6"],
                                    max(40, vr.width() - SPACE["4"] * 2), h)
            self._empty.raise_()
        except Exception:
            pass

    def setRowCount(self, rows: int) -> None:
        super().setRowCount(int(rows))
        self.refresh_empty()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_empty()

    def eventFilter(self, obj, event):
        try:
            if obj is self.viewport() and event.type() == QEvent.Resize:
                self._place_empty()
        except Exception:
            pass
        return super().eventFilter(obj, event)

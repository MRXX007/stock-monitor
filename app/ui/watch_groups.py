"""自选股分组切换栏（Segmented Control）。

- 系统分组：自选分组（all）、持仓（holding）；自定义分组可新增/重命名/删除/上下移动。
- 仅负责分组切换与元数据管理；行情、列宽、排序逻辑仍由 QuoteList / WatchHeader 处理。
- 分组过多时横向滚动（隐藏滚动条、左右渐隐），激活项自动滚动到可见区域。
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from app.core.config import Config
from app.core.theme import SPACE, tokens
from app.qt_compat import (
    QFrame, QWidget, QHBoxLayout, QVBoxLayout, QLabel, QPushButton, QLineEdit,
    QScrollArea, Qt, QMenu, QDialog, Signal, QPainter, QColor, QBrush,
    QLinearGradient, QPoint, QCursor, QTimer,
)
from app.ui.components import Button, Modal
from app.ui.theme import ui_font, window_opacity

BAR_H = 32
TAB_H = 24
TAB_GAP = 6
FADE_W = 16


class AppMenu(QMenu):
    """应用内菜单：置顶 + 主题 QSS，避免主窗 always-on-top 时菜单落到后面无法点选。"""

    def __init__(self, parent=None, opacity=None):
        super().__init__(parent)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._fixed_opacity = opacity

    def set_opacity(self, value) -> None:
        self._fixed_opacity = value

    def addMenu(self, *args, **kwargs):
        """重写：子菜单也用 AppMenu，保证二级菜单同样跟随全局透明度。

        Qt 默认的 QMenu.addMenu("标题") 返回普通 QMenu，不继承 AppMenu 的
        showEvent 透明度逻辑，导致股票右键的"加入分组/收藏颜色"等二级菜单不透明。
        """
        # addMenu(QMenu)：直接透传，调用方已自行构造
        if len(args) == 1 and isinstance(args[0], QMenu):
            return super().addMenu(*args, **kwargs)
        # addMenu("标题") / addMenu(QIcon, "标题")：改为先建 AppMenu 再加入
        sub = AppMenu(self)
        if len(args) == 2:  # (QIcon, str)
            sub.setIcon(args[0])
            sub.setTitle(str(args[1]))
        elif len(args) == 1:  # (str,)
            sub.setTitle(str(args[0]))
        else:  # 关键字 title=
            sub.setTitle(str(kwargs.get("title", "")))
        self.addAction(sub.menuAction())
        return sub

    def _apply_opacity(self) -> None:
        try:
            op = self._fixed_opacity if self._fixed_opacity is not None else window_opacity()
            self.setWindowOpacity(max(0.0, min(1.0, float(op))))
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_opacity()
        # QMenu.exec() 内部在 showEvent 之后仍会多次重置窗口不透明度，
        # 用短周期定时器在菜单显示期间持续同步，直到菜单关闭。
        # 用 weakref 避免菜单关闭后被定时器访问到已销毁对象。
        try:
            import weakref
            ref = weakref.ref(self)
            self._opacity_timer = QTimer(self)
            self._opacity_timer.setInterval(50)
            def _sync():
                obj = ref()
                if obj is None or not obj.isVisible():
                    t = getattr(obj, "_opacity_timer", None)
                    if t is not None:
                        t.stop()
                    return
                obj._apply_opacity()
            self._opacity_timer.timeout.connect(_sync)
            self._opacity_timer.start()
        except Exception:
            pass


class GroupInputDialog(Modal):
    """分组名称输入弹窗（复用统一玻璃 Modal，始终置顶）。"""

    def __init__(self, parent, title: str, label: str, text: str = ""):
        super().__init__(parent, title, "sm")
        self.setFixedWidth(360)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(SPACE["3"])
        tip = QLabel(label)
        tip.setObjectName("subInfo")
        root.addWidget(tip)
        self.edit = QLineEdit(str(text or ""), self)
        self.edit.setObjectName("input")
        self.edit.setPlaceholderText("请输入分组名称")
        self.edit.returnPressed.connect(self.accept)
        root.addWidget(self.edit)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        cancel = Button("取消", variant="ghost")
        ok = Button("确定", variant="primary")
        for b in (cancel, ok):
            b.setFixedHeight(34)
            b.setFixedWidth(84)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        root.addLayout(row)
        self.edit.setFocus()

    @classmethod
    def ask(cls, parent, title: str, label: str, text: str = ""):
        dlg = cls(parent, title, label, text)
        if dlg.exec() == QDialog.Accepted:
            return str(dlg.edit.text() or "").strip(), True
        return "", False


class GroupConfirmDialog(Modal):
    """分组删除确认弹窗（复用统一 Modal，避免系统对话框落到主窗后面）。"""

    def __init__(self, parent, title: str, message: str, confirm_label: str = "删除"):
        super().__init__(parent, title, "sm")
        self.setFixedWidth(360)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(SPACE["3"])
        label = QLabel(str(message or ""))
        label.setWordWrap(True)
        label.setObjectName("subInfo")
        root.addWidget(label)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        cancel = Button("取消", variant="ghost")
        ok = Button(confirm_label, variant="danger" if confirm_label == "删除" else "primary")
        for b in (cancel, ok):
            b.setFixedHeight(34)
            b.setFixedWidth(84)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        root.addLayout(row)

    @classmethod
    def ask(cls, parent, title: str, message: str, confirm_label: str = "删除") -> bool:
        dlg = cls(parent, title, message, confirm_label)
        return dlg.exec() == QDialog.Accepted


class GroupTab(QFrame):
    """单个分组胶囊：名称 + 数量徽标。"""

    clicked = Signal(str)
    context_menu = Signal(str, object)

    def __init__(self, gid: str, title: str, count: int, active: bool, parent=None):
        super().__init__(parent)
        self.gid = str(gid)
        self.setObjectName("watchGroupTab")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(TAB_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setProperty("active", "true" if active else "false")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SPACE["2"], 0, SPACE["2"], 0)
        lay.setSpacing(4)
        self.lbl_name = QLabel(title)
        self.lbl_name.setObjectName("watchGroupName")
        self.lbl_name.setFont(ui_font(9))
        self.lbl_name.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.lbl_badge = QLabel(str(count))
        self.lbl_badge.setObjectName("watchGroupBadge")
        self.lbl_badge.setFont(ui_font(8))
        self.lbl_badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay.addWidget(self.lbl_name, 0)
        lay.addWidget(self.lbl_badge, 0)
        self.update_info(title, count, active)

    def update_info(self, title: str, count: int, active: bool) -> None:
        self.lbl_name.setText(str(title))
        self.lbl_badge.setText(str(int(count)))
        flag = "true" if active else "false"
        if self.property("active") != flag:
            self.setProperty("active", flag)
            self.style().polish(self)
            self.lbl_name.style().polish(self.lbl_name)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.gid)
            return
        super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        self.context_menu.emit(self.gid, event.globalPos())


class _GroupFade(QWidget):
    """左右渐隐提示层（鼠标穿透）。"""

    def __init__(self, parent, left: bool = True):
        super().__init__(parent)
        self._left = bool(left)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.hide()

    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        base = QColor(t["surface_1"])
        a = QColor(base); a.setAlpha(255)
        b = QColor(base); b.setAlpha(0)
        if self._left:
            grad = QLinearGradient(0, 0, self.width(), 0)
            grad.setColorAt(0.0, a); grad.setColorAt(1.0, b)
        else:
            grad = QLinearGradient(self.width(), 0, 0, 0)
            grad.setColorAt(0.0, a); grad.setColorAt(1.0, b)
        p.fillRect(self.rect(), QBrush(grad))
        p.end()


class WatchGroupBar(QFrame):
    """自选分组栏：宽度跟随自选面板，不影响列宽；紧凑 32px，不换行。"""

    group_changed = Signal(str)   # 当前激活分组切换
    groups_changed = Signal()     # 分组增删/成员/顺序变化

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config
        self.setObjectName("watchGroupBar")
        self.setFixedHeight(BAR_H)
        self.setMouseTracking(True)
        self._tabs: Dict[str, GroupTab] = {}

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("watchGroupScroll")
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.viewport().setAutoFillBackground(False)
        lay.addWidget(self.scroll, 1)

        self.strip = QWidget()
        self.strip.setObjectName("watchGroupStrip")
        self.strip_lay = QHBoxLayout(self.strip)
        self.strip_lay.setContentsMargins(SPACE["2"], SPACE["1"], SPACE["2"], SPACE["1"])
        self.strip_lay.setSpacing(TAB_GAP)
        # QScrollArea(!widgetResizable) 对纯 QFrame 的 sizeHint 高度只算到布局边距，
        # 不固定高度会把 24px Tab 裁成 8px（只露出一条弧线）。
        self.strip.setFixedHeight(BAR_H)
        self.scroll.setWidget(self.strip)

        self.btn_groups = QPushButton("▾", self)
        self.btn_groups.setObjectName("groupAddBtn")
        self.btn_groups.setFixedSize(22, 24)
        self.btn_groups.setToolTip("切换分组")
        self.btn_groups.setFocusPolicy(Qt.NoFocus)
        self.btn_groups.clicked.connect(self._show_group_picker)
        lay.addWidget(self.btn_groups, 0)

        self.btn_add = QPushButton("＋", self)
        self.btn_add.setObjectName("groupAddBtn")
        self.btn_add.setFixedSize(26, 24)
        self.btn_add.setToolTip("新增自选分组")
        self.btn_add.setFocusPolicy(Qt.NoFocus)
        self.btn_add.clicked.connect(self._add_group)
        lay.addWidget(self.btn_add, 0)

        self.fade_l = _GroupFade(self, left=True)
        self.fade_r = _GroupFade(self, left=False)
        self.scroll.horizontalScrollBar().valueChanged.connect(self._update_fades)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda pos: self._show_menu("", self.mapToGlobal(pos)))
        self.rebuild()

    # ---------- 构建 / 显隐 ----------
    def _tab_specs(self) -> List[Tuple[str, str, int, bool]]:
        groups = self.config.watch_groups()
        active = groups.get("active", Config.GROUP_ALL)
        out = []
        for gid in self.config.group_ids():
            out.append((str(gid), self.config.group_title(str(gid)),
                        len(self.config.group_codes(str(gid))), str(gid) == active))
        return out

    def rebuild(self) -> None:
        for tab in self._tabs.values():
            try:
                self.strip_lay.removeWidget(tab)
                tab.setParent(None)
                tab.deleteLater()
            except Exception:
                pass
        self._tabs.clear()
        while self.strip_lay.count():
            item = self.strip_lay.takeAt(0)
            if item.layout():
                item.layout().deleteLater()
        for gid, title, count, active in self._tab_specs():
            tab = GroupTab(gid, title, count, active, self.strip)
            tab.clicked.connect(self._activate)
            tab.context_menu.connect(self._show_menu)
            self.strip_lay.addWidget(tab, 0)
            self._tabs[gid] = tab
        self.strip_lay.addStretch(1)
        self._sync_strip_width()
        self._update_fades()
        QTimer.singleShot(0, self.ensure_active_visible)

    def refresh(self) -> None:
        specs = self._tab_specs()
        if set(g for g, _, _, _ in specs) != set(self._tabs):
            self.rebuild()
            return
        for gid, title, count, active in specs:
            tab = self._tabs.get(gid)
            if tab is not None:
                tab.update_info(title, count, active)
        self._sync_strip_width()
        self._update_fades()
        self.ensure_active_visible()

    def _sync_strip_width(self) -> None:
        vp = max(1, self.scroll.viewport().width())
        # 不用 QBoxLayout.sizeHint()：首次会触发字体库初始化（数百 ms）。
        # 分组标签字号固定，按字符数估算即可，略留余量避免截断。
        approx = 0
        for tab in self._tabs.values():
            try:
                name = tab.lbl_name.text()
                badge = tab.lbl_badge.text()
            except Exception:
                continue
            approx += (SPACE["2"] * 2 + 4
                       + sum(12 if ord(ch) > 127 else 7 for ch in name)
                       + len(badge) * 7 + 8)
        hint = max(vp, approx)
        if self.strip.width() != hint:
            self.strip.setFixedWidth(hint)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_strip_width()
        self._update_fades()
        self.ensure_active_visible()

    def wheelEvent(self, event):
        bar = self.scroll.horizontalScrollBar()
        if bar.maximum() > 0:
            delta = event.angleDelta().y() or event.angleDelta().x()
            if delta:
                bar.setValue(bar.value() - int(delta / 120 * 48))
                return
        super().wheelEvent(event)

    def _update_fades(self) -> None:
        bar = self.scroll.horizontalScrollBar()
        h = self.height()
        self.fade_l.setGeometry(0, 0, FADE_W, h)
        self.fade_r.setGeometry(max(0, self.width() - FADE_W), 0, FADE_W, h)
        if bar.maximum() > 0 and bar.value() > 0:
            self.fade_l.show(); self.fade_l.raise_()
        else:
            self.fade_l.hide()
        if bar.maximum() > 0 and bar.value() < bar.maximum():
            self.fade_r.show(); self.fade_r.raise_()
        else:
            self.fade_r.hide()

    def ensure_active_visible(self) -> None:
        active = self.config.watch_groups().get("active", Config.GROUP_ALL)
        tab = self._tabs.get(str(active))
        if tab is None:
            return
        bar = self.scroll.horizontalScrollBar()
        vp = self.scroll.viewport().width()
        x, w = tab.x(), tab.width()
        if x < bar.value():
            bar.setValue(x)
        elif x + w > bar.value() + vp:
            bar.setValue(max(0, x + w - vp))

    # ---------- 操作 ----------
    def _activate(self, gid: str) -> None:
        if self.config.watch_groups().get("active") == gid:
            return
        self.config.set_active_group(gid)
        self.rebuild()
        self.group_changed.emit(str(gid))

    def _add_group(self) -> None:
        name, ok = GroupInputDialog.ask(self, "新增分组", "分组名称：")
        if not ok or not name:
            return
        success, gid = self.config.add_watch_group(name)
        if not success:
            GroupConfirmDialog.ask(self, "新增分组", str(gid), "确定")
            return
        self.config.set_active_group(gid)
        self.rebuild()
        self.group_changed.emit(gid)
        self.groups_changed.emit()

    def _rename_group(self, gid: str) -> None:
        old = self.config.group_title(gid)
        name, ok = GroupInputDialog.ask(self, "重命名分组", "分组名称：", old)
        if not ok or not name:
            return
        if not self.config.rename_watch_group(gid, name):
            GroupConfirmDialog.ask(self, "重命名分组", "分组名不能为空或重复", "确定")
            return
        self.rebuild()
        self.groups_changed.emit()

    def _delete_group(self, gid: str) -> None:
        if gid in (Config.GROUP_ALL, Config.GROUP_HOLDING):
            return
        title = self.config.group_title(gid)
        if not GroupConfirmDialog.ask(self, "删除分组", f"确定删除分组「{title}」？"):
            return
        was_active = self.config.watch_groups().get("active") == gid
        if not self.config.remove_watch_group(gid):
            return
        self.rebuild()
        if was_active:
            self.group_changed.emit(Config.GROUP_ALL)
        self.groups_changed.emit()

    def _move_group(self, gid: str, delta: int) -> None:
        if self.config.move_watch_group(gid, delta):
            self.rebuild()
            self.groups_changed.emit()

    def _show_group_picker(self) -> None:
        """下拉式分组切换弹窗：与界面同风格、置顶，不会落到主窗后面。"""
        menu = AppMenu(self)
        active = self.config.watch_groups().get("active", Config.GROUP_ALL)
        for gid in self.config.group_ids():
            title = self.config.group_title(gid)
            act = menu.addAction(("✓ " if gid == active else "○ ") + title)
            act.setData(gid)
        menu.addSeparator()
        act_add = menu.addAction("＋ 新增分组…")
        pos = self.btn_groups.mapToGlobal(QPoint(0, self.btn_groups.height()))
        chosen = menu.exec(pos)
        if chosen is None:
            return
        if chosen == act_add:
            self._add_group()
            return
        gid = str(chosen.data() or "")
        if gid:
            self._activate(gid)

    def _show_menu(self, gid: str, global_pos) -> None:
        menu = AppMenu(self)
        actions = {}
        gid = str(gid or "")
        if gid:
            title = self.config.group_title(gid)
            head = menu.addAction(title)
            head.setEnabled(False)
            menu.addSeparator()
            is_custom = gid not in (Config.GROUP_ALL, Config.GROUP_HOLDING)
            if is_custom:
                actions["rename"] = menu.addAction("重命名分组…")
                actions["up"] = menu.addAction("上移")
                actions["down"] = menu.addAction("下移")
                actions["delete"] = menu.addAction("删除分组…")
            else:
                note = menu.addAction("系统分组不可删除")
                note.setEnabled(False)
            menu.addSeparator()
        actions["add"] = menu.addAction("＋ 新增分组…")
        pos = global_pos if isinstance(global_pos, QPoint) else QCursor.pos()
        act = menu.exec(pos)
        if act is None:
            return
        if act == actions.get("add"):
            self._add_group()
        elif act == actions.get("rename"):
            self._rename_group(gid)
        elif act == actions.get("delete"):
            self._delete_group(gid)
        elif act == actions.get("up"):
            self._move_group(gid, -1)
        elif act == actions.get("down"):
            self._move_group(gid, 1)

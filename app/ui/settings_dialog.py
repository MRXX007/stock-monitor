"""设置对话框（玻璃 Modal · md ≤ 600px）：分组卡片 + 标准控件 + 底部固定操作栏。

分组：行情显示 / 刷新与数据 / 窗口快捷键 / 数据源
控件高 36、圆角 8；底部固定操作栏，取消 ghost、保存 primary。
"""
from __future__ import annotations

from app.core.config import Config
from app.core.hotkey import parse_hotkey
from app.core.theme import SCHEME_LABELS, SPACE, normalize_scheme
from app.qt_compat import (
    QApplication, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QScrollArea, Qt,
)
from app.ui.components import (
    Button, Checkbox, Input, Modal, NumberInput, Select, Switch,
)


class SettingsDialog(Modal):
    def __init__(self, config: Config, parent=None):
        super().__init__(parent, title="设置", size="md", modeless=True)
        self.config = config
        self.setObjectName("libraModal")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACE["6"], SPACE["4"] + SPACE["1"], SPACE["6"], SPACE["4"])
        outer.setSpacing(SPACE["3"])

        # ---- 头部（仅标题，无说明小字） ----
        head = QLabel("设置")
        head.setObjectName("dlgTitle")
        outer.addWidget(head)

        # ---- 控件 ----
        self.cmb_scheme = Select([label for _, label in SCHEME_LABELS])
        cur_scheme = normalize_scheme(config.get("color_scheme", "classic"))
        self.cmb_scheme.setCurrentIndex(0 if cur_scheme == SCHEME_LABELS[0][0] else 1)

        # 展示模式：三种可同时勾选（与托盘右键“展示模式”子菜单共享配置）
        self.chk_window = Switch(bool(config.window_mode()) if hasattr(config, "window_mode")
                                 else config.display_mode() == "window")
        self.chk_float = Switch(bool(config.float_mode()) if hasattr(config, "float_mode")
                                else config.display_mode() == "float")
        self.chk_taskbar = Switch(bool(config.taskbar_mode()) if hasattr(config, "taskbar_mode")
                                  else config.get("taskbar_mode", False))

        self.spin_interval = NumberInput(int(config.get("refresh_interval", 5)), 2, 60, suffix=" 秒")

        self._source_values = [
            ("自动切换(推荐·多源热备)", "auto"),
            ("东方财富", "eastmoney"),
            ("腾讯财经", "tencent"),
            ("同花顺", "tonghuashun"),
            ("新浪财经", "sina"),
            ("小果知识库(需自建服务)", "xgquant"),
        ]
        self.cmb_source = Select([t for t, _ in self._source_values])
        cur = str(config.get("data_source", "auto"))
        idx = next((i for i, (_, v) in enumerate(self._source_values) if v == cur), 0)
        self.cmb_source.setCurrentIndex(idx)

        self.chk_speed = Switch(bool(config.get("speed_first", True)))
        self.chk_ticker = Switch(bool(config.get("ticker_enabled", True)))
        # 分时/热力图改由标题栏按钮与窗口宽度自动控制，设置页不再提供开关
        rapid = config.get("rapid_alert", {}) or {}
        self.chk_rapid = Switch(bool(rapid.get("enabled", True)))
        quant = config.get("quant", {}) or {}
        self.spin_min_factors = NumberInput(int(quant.get("min_factors", 2) or 2), 1, 4)
        self.chk_regime = Switch(bool(quant.get("regime_filter", True)))
        self.chk_leading = Switch(bool(quant.get("leading_enabled", True)))
        self.chk_learn = Switch(bool(quant.get("learn_enabled", True)))
        # 研究模式：开启后展示推荐/信号/回测等研究数据；默认关闭，与产品视图隔离
        self.chk_research = Switch(bool(config.get("research_mode_enabled", False)))
        self.chk_research_fixed = Switch(bool(config.get("research_fixed_params", True)))
        # 仓位纪律参数（默认风险偏好，非统计优化参数）
        risk = config.get("risk", {}) or {}
        self.spin_cooldown = NumberInput(int(risk.get("cooldown_minutes", 30) or 30), 0, 240)
        self.spin_min_hold = NumberInput(int(risk.get("min_holding_bars", 5) or 5), 1, 60)
        self.spin_max_pos = NumberInput(int(risk.get("max_position_pct", 20) or 20), 1, 100)
        self.spin_chase = NumberInput(float(risk.get("avoid_chase_pct", 3.0) or 3.0), 0.5, 20.0)
        self.spin_trade_freq = NumberInput(int(risk.get("max_trades_per_day", 3) or 3), 1, 20)
        self.spin_max_idx = NumberInput(
            config.max_indices() if hasattr(config, "max_indices") else 6, 1, 20)

        hk = config.get("hotkeys", {}) or {}
        self.chk_hotkey = Checkbox("启用全局快捷键（保存后立即生效）", bool(hk.get("enabled", True)))
        default_hk = str(hk.get("toggle_mode") or hk.get("toggle_window") or "Ctrl+Alt+S")
        self.edit_hk_mode = Input(default_hk, placeholder="如 Ctrl+Alt+S / Alt+S")

        # ---- 滚动内容区 ----
        scroll = QScrollArea(self)
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        content = QFrame()
        content.setObjectName("settingsContent")
        col = QVBoxLayout(content)
        col.setContentsMargins(0, 0, SPACE["2"], 0)
        col.setSpacing(SPACE["3"])

        # 分组 1：行情显示
        g1, l1 = self._group("行情显示")
        l1.addWidget(self._row("配色方案", self.cmb_scheme, 240))
        l1.addWidget(self._row_switch("窗口模式", self.chk_window))
        l1.addWidget(self._row_switch("悬浮模式", self.chk_float))
        l1.addWidget(self._row_switch("任务栏模式", self.chk_taskbar))
        self.spin_tb_font = NumberInput(
            int(config.get("taskbar_font_size", 13) or 13), 8, 24, suffix=" px")
        l1.addWidget(self._row("任务栏字体高度", self.spin_tb_font, 120))
        l1.addWidget(self._row_switch("滚动行情条", self.chk_ticker))
        l1.addWidget(self._row_switch("5 分钟异动提醒", self.chk_rapid))
        l1.addWidget(self._row("指数显示个数", self.spin_max_idx, 120))
        col.addWidget(g1)

        # 分组 2：刷新与数据
        g2, l2 = self._group("刷新与数据")
        l2.addWidget(self._row("刷新间隔", self.spin_interval, 120))
        l2.addWidget(self._row_switch("速度优先", self.chk_speed))
        l2.addWidget(self._row("行情数据源", self.cmb_source, 280))
        l2.addWidget(self._row("算法最小确认因子", self.spin_min_factors, 120))
        l2.addWidget(self._row_switch("趋势过滤（逆势信号降权）", self.chk_regime))
        l2.addWidget(self._row_switch("领先预警（贴近高低点提示）", self.chk_leading))
        l2.addWidget(self._row_switch("在线学习（本地样本积累）", self.chk_learn))
        l2.addWidget(self._row_switch("研究模式（显示推荐/信号/回测）", self.chk_research))
        l2.addWidget(self._row_switch("研究固定参数（禁止按结果调阈值）", self.chk_research_fixed))
        col.addWidget(g2)

        # 分组：仓位纪律（默认风险偏好，非统计优化参数）
        g_disc, l_disc = self._group("仓位纪律（默认风险偏好，非统计优化参数）")
        note = QLabel("以下为个人风险偏好设置，不是统计优化参数；不保证改善结果。")
        note.setObjectName("subInfo")
        l_disc.addWidget(note)
        l_disc.addWidget(self._row("冷静期（分钟）", self.spin_cooldown, 120))
        l_disc.addWidget(self._row("最小持有（bar）", self.spin_min_hold, 120))
        l_disc.addWidget(self._row("单票仓位上限（%）", self.spin_max_pos, 120))
        l_disc.addWidget(self._row("追高拦截阈值（%）", self.spin_chase, 120))
        l_disc.addWidget(self._row("每日调仓上限（次）", self.spin_trade_freq, 120))
        col.addWidget(g_disc)

        # 分组 3：窗口快捷键（仅保留一个全局快捷键，对三种模式均生效）
        g3, l3 = self._group("全局快捷键")
        row_hk = QHBoxLayout()
        row_hk.setContentsMargins(0, 0, 0, 0)
        row_hk.setSpacing(SPACE["2"])
        row_hk.addWidget(self.chk_hotkey, 1)
        l3.addLayout(row_hk)
        l3.addWidget(self._row("学习模式显示/隐藏", self.edit_hk_mode, 220))
        hk_tip = QLabel("支持任意 2~3 键组合（如 Alt+S、Ctrl+Shift+K、Ctrl+Alt+S），对所有已勾选模式统一显隐，不改变勾选状态。")
        hk_tip.setObjectName("subInfo")
        hk_tip.setWordWrap(True)
        l3.addWidget(hk_tip)
        self.lbl_hk_status = QLabel("")
        self.lbl_hk_status.setObjectName("subInfo")
        self.lbl_hk_status.setWordWrap(True)
        self._update_hk_status(hk)
        l3.addWidget(self.lbl_hk_status)
        col.addWidget(g3)

        # 分组 4：数据源
        g4, l4 = self._group("数据源")
        lbl_idx = QLabel("指数数据源（最多 5 家，按需启用）")
        lbl_idx.setObjectName("rowLabel")
        l4.addWidget(lbl_idx)
        idx_row = QHBoxLayout()
        idx_row.setContentsMargins(0, 0, 0, 0)
        idx_row.setSpacing(SPACE["3"])
        enabled = set(config.index_sources()) if hasattr(config, "index_sources") else set()
        names = [
            ("eastmoney", "东方财富"), ("tencent", "腾讯财经"),
            ("tonghuashun", "同花顺"), ("sina", "新浪财经"),
            ("xgquant", "知识库"),
        ]
        self._index_checks: list[tuple[str, Checkbox]] = []
        for key, label in names:
            cb = Checkbox(label, key in enabled)
            idx_row.addWidget(cb)
            self._index_checks.append((key, cb))
        idx_row.addStretch(1)
        l4.addLayout(idx_row)
        col.addWidget(g4)
        col.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        # ---- 底部固定操作栏：取消 ghost / 保存 primary ----
        footer = QFrame()
        footer.setObjectName("settingsFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(0, SPACE["3"], 0, 0)
        fl.setSpacing(SPACE["2"])
        about = Button("关于", variant="ghost")
        about.setFixedHeight(36)
        about.setFixedWidth(84)
        about.setToolTip("版本与免责声明")
        about.clicked.connect(self._open_about)
        fl.addWidget(about)
        fl.addStretch(1)
        cancel = Button("取消", variant="ghost")
        cancel.setFixedHeight(36)
        cancel.setFixedWidth(84)
        ok = Button("保存", variant="primary")
        ok.setFixedHeight(36)
        ok.setFixedWidth(96)
        ok.setDefault(True)
        ok.clicked.connect(self._apply)
        cancel.clicked.connect(self.reject)
        fl.addWidget(cancel)
        fl.addWidget(ok)
        outer.addWidget(footer)

        # 固定高度：内容超长时内部滚动，底部操作栏始终可见
        try:
            avail_h = QApplication.primaryScreen().availableGeometry().height()
            self.setFixedHeight(max(560, min(740, int(avail_h * 0.86))))
        except Exception:
            self.setFixedHeight(680)

    # ---------- 布局小工具 ----------
    def _group(self, title: str):
        box = QFrame()
        box.setObjectName("settingsGroup")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(SPACE["4"], SPACE["3"] + 2, SPACE["4"], SPACE["3"] + 2)
        lay.setSpacing(SPACE["2"] + 2)
        lbl = QLabel(title)
        lbl.setObjectName("groupTitle")
        lay.addWidget(lbl)
        return box, lay

    def _row(self, label: str, control, control_w: int | None = None):
        row = QFrame()
        row.setObjectName("settingsRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(SPACE["3"])
        lbl = QLabel(label)
        lbl.setObjectName("rowLabel")
        lbl.setFixedWidth(118)
        h.addWidget(lbl, 0, Qt.AlignVCenter)
        if control_w:
            control.setFixedWidth(int(control_w))
        if control is getattr(self, "chk_hotkey", None):
            h.addWidget(control, 1)
        else:
            h.addWidget(control, 0, Qt.AlignVCenter)
        h.addStretch(1)
        return row

    def _row_switch(self, label: str, switch: Switch):
        row = QFrame()
        row.setObjectName("settingsRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(SPACE["2"])
        lbl = QLabel(label)
        lbl.setObjectName("rowLabel")
        h.addWidget(lbl, 0, Qt.AlignVCenter)
        h.addStretch(1)
        h.addWidget(switch, 0, Qt.AlignVCenter)
        return row

    def _update_hk_status(self, hk: dict) -> None:
        resolved = hk.get("resolved", {}) or {}
        if not hk.get("enabled", True) or not resolved:
            self.lbl_hk_status.setText("")
            self.lbl_hk_status.setVisible(False)
            return
        mode = resolved.get("toggle_mode") or resolved.get("toggle_window") or "未生效"
        note = hk.get("note") or ""
        text = f"当前生效：{mode}"
        if note:
            text += f"（{note}）"
        self.lbl_hk_status.setStyleSheet("")
        self.lbl_hk_status.setText(text)
        self.lbl_hk_status.setVisible(True)

    def keyPressEvent(self, event):
        # ESC 只关闭当前设置弹窗，不触发保存，也不让主窗的全局过滤器抢走
        if event.key() == Qt.Key_Escape:
            self.reject()
            event.accept()
            return
        super().keyPressEvent(event)

    def _open_about(self) -> None:
        from app.ui.about_dialog import AboutDialog
        AboutDialog(self).exec()

    def _apply(self) -> None:
        hk_text = self.edit_hk_mode.text().strip() or "Ctrl+Alt+S"
        mods, vk, disp = parse_hotkey(hk_text)
        if mods is None or vk is None:
            self.lbl_hk_status.setStyleSheet("color:#e57373;")
            self.lbl_hk_status.setText("快捷键格式无效：请输入 2~3 键组合，如 Alt+S、Ctrl+Shift+K、Ctrl+Alt+S")
            self.lbl_hk_status.setVisible(True)
            return
        self.config.set("color_scheme", SCHEME_LABELS[self.cmb_scheme.currentIndex()][0])
        if hasattr(self.config, "set_display_modes"):
            self.config.set_display_modes(
                self.chk_window.isChecked(), self.chk_float.isChecked(), self.chk_taskbar.isChecked())
        else:
            self.config.set("window_mode", bool(self.chk_window.isChecked()))
            self.config.set("float_mode", bool(self.chk_float.isChecked()))
            self.config.set("taskbar_mode", bool(self.chk_taskbar.isChecked()))
            self.config.set("display_mode", "window" if self.chk_window.isChecked() else "float")
        self.config.set("taskbar_font_size", int(self.spin_tb_font.value()))
        self.config.set("refresh_interval", self.spin_interval.value())
        self.config.set("data_source", self._source_values[self.cmb_source.currentIndex()][1])
        self.config.set("speed_first", self.chk_speed.isChecked())
        self.config.set("ticker_enabled", self.chk_ticker.isChecked())
        # sector_heatmap / chart_panel 不再由设置页写入，保留标题栏与宽度自动逻辑的持久化语义
        rapid = dict(self.config.get("rapid_alert", {}) or {})
        rapid.setdefault("enabled", True)
        rapid["enabled"] = self.chk_rapid.isChecked()
        self.config.set("rapid_alert", rapid)
        quant = dict(self.config.get("quant", {}) or {})
        quant["min_factors"] = int(self.spin_min_factors.value())
        quant["regime_filter"] = bool(self.chk_regime.isChecked())
        quant["leading_enabled"] = bool(self.chk_leading.isChecked())
        quant["learn_enabled"] = bool(self.chk_learn.isChecked())
        self.config.set("quant", quant)
        # 研究模式开关（顶层配置，非 quant 子段）
        self.config.set("research_mode_enabled", bool(self.chk_research.isChecked()))
        self.config.set("research_fixed_params", bool(self.chk_research_fixed.isChecked()))
        # 仓位纪律参数（风险偏好，非统计优化）
        risk = dict(self.config.get("risk", {}) or {})
        risk["cooldown_minutes"] = int(self.spin_cooldown.value())
        risk["min_holding_bars"] = int(self.spin_min_hold.value())
        risk["max_position_pct"] = float(self.spin_max_pos.value())
        risk["avoid_chase_pct"] = float(self.spin_chase.value())
        risk["max_trades_per_day"] = int(self.spin_trade_freq.value())
        self.config.set("risk", risk)
        self.config.set("max_indices", self.spin_max_idx.value())
        self.config.set("hotkeys", {
            "enabled": self.chk_hotkey.isChecked(),
            "toggle_mode": disp,
        })
        chosen = [key for key, cb in self._index_checks if cb.isChecked()]
        if chosen:
            self.config.set_index_sources(chosen)
        from app.core.bus import bus
        bus().config_changed.emit()
        self.accept()

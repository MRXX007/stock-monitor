"""算法提醒记录与自动优化统计对话框（玻璃 Modal · lg，限宽 900）。

结构：
  标题 → 自动滚动内容（8 个紧凑统计卡 → 折叠参数/权重 chips → 提醒记录表 → 自动优化表）
  → 底部固定操作栏。
表格去竖线、弱横线、固定表头、行高 36、空态居中；不用小字墙。
"""
from __future__ import annotations

from app.core.bus import bus
from app.core.config import Config
from app.core.theme import SPACE, tokens
from app.qt_compat import (
    QApplication, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QFrame,
    QTableWidgetItem, Qt, QColor, QBrush, QScrollArea,
)
from app.core.strategy_profile import load_profile
from app.quant.feedback import STATUS_LABELS, FeedbackStore
from app.quant.signals import FACTOR_LABELS, clean_weights
from app.ui.components import Button, MarketTable, Modal
from app.ui.theme import mono_font


def _pct(v) -> str:
    return "--" if v is None else f"{v * 100:.1f}%"


def _repolish(w) -> None:
    try:
        w.style().unpolish(w)
        w.style().polish(w)
        w.update()
    except Exception:
        pass


class SignalStatsDialog(Modal):
    """展示算法提醒成功率、逐条决策与结果分析、自动优化历史。"""

    REC_HEADERS = ["时间", "股票", "类型", "价格", "强度", "状态", "结果%", "触发依据", "决策内容", "原因分析"]
    REC_WIDTHS = [110, 96, 60, 56, 40, 52, 56, 132, 128, 100]
    OPT_HEADERS = ["时间", "样本数", "成功率", "调整内容", "说明 / 预期效果"]
    OPT_WIDTHS = [112, 54, 58, 240, 286]

    def __init__(self, store: FeedbackStore, config: Config, parent=None):
        super().__init__(parent, title="算法提醒与优化统计", size="lg", resizable=True, modeless=True)
        self.store = store
        self.config = config
        self._build()
        self._reload()
        try:
            bus().feedback_updated.connect(self._reload)
        except Exception:
            pass

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACE["6"], SPACE["4"] + SPACE["1"], SPACE["6"], SPACE["4"])
        outer.setSpacing(SPACE["3"])

        # ---- 头部 ----
        head_box = QVBoxLayout()
        head_box.setContentsMargins(0, 0, 0, 0)
        head_box.setSpacing(2)
        title = QLabel("算法提醒 · 效果统计")
        title.setObjectName("dlgTitle")
        sub = QLabel("以下是对历史提醒的事后复盘：每条提醒发出后按预设的观察时长与目标幅度判定成功/失败。")
        sub.setObjectName("dlgSub")
        sub.setWordWrap(True)
        head_box.addWidget(title)
        head_box.addWidget(sub)
        guide = QLabel(
            "怎么读：　【成功率】在已到期的提醒中达到目标幅度的比例，样本少时波动很大；　"
            "【待跟踪】刚发出、还没到判定时机的提醒，不计入成功率；　"
            "【重复抑制】同一信号短时间内被合并的次数，用于避免刷屏；　"
            "下方各折叠区可查看研究指标、策略参数与因子权重。仅为技术评估，不构成投资建议。"
        )
        guide.setObjectName("subInfo")
        guide.setWordWrap(True)
        head_box.addWidget(guide)
        outer.addLayout(head_box)

        # ---- 可滚动内容 ----
        scroll = QScrollArea(self)
        scroll.setObjectName("glassScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        content = QFrame()
        content.setObjectName("glassContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, SPACE["2"], SPACE["1"])
        lay.setSpacing(SPACE["3"])

        # 8 个紧凑统计卡：标签小灰、数字大、状态红绿弱底
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE["2"])
        grid.setVerticalSpacing(SPACE["2"])
        self._cards: dict[str, QLabel] = {}
        self._card_frames: dict[str, QFrame] = {}
        specs = [
            ("total", "提醒总数"), ("rate", "整体成功率"), ("buy_rate", "买入成功率"), ("sell_rate", "卖出成功率"),
            ("wins", "成功"), ("losses", "失败"), ("open_neutral", "待跟踪 / 中性"), ("suppressed", "重复抑制次数"),
        ]
        for idx, (key, caption) in enumerate(specs):
            card = QFrame()
            card.setObjectName("statCard")
            card.setMinimumHeight(62)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(SPACE["3"], SPACE["2"], SPACE["3"], SPACE["2"])
            cl.setSpacing(1)
            cap = QLabel(caption)
            cap.setObjectName("statCap")
            val = QLabel("--")
            val.setObjectName("statVal")
            val.setFont(mono_font(14, bold=True))
            cl.addWidget(cap)
            cl.addWidget(val)
            grid.addWidget(card, idx // 4, idx % 4)
            grid.setColumnStretch(idx % 4, 1)
            self._cards[key] = val
            self._card_frames[key] = card
        lay.addLayout(grid)

        # v3/v5 研究指标：真实 IC/IR、分位单调性、在线学习状态
        self.btn_research = Button("▸  研究指标与学习状态", variant="ghost")
        self.btn_research.setObjectName("foldBtn")
        self.btn_research.setCheckable(True)
        self.btn_research.setChecked(False)
        self.btn_research.clicked.connect(lambda: self._toggle_fold("research"))
        lay.addWidget(self.btn_research)
        self.research_panel = QFrame()
        rl = QVBoxLayout(self.research_panel)
        rl.setContentsMargins(SPACE["1"], 0, 0, SPACE["2"])
        rl.setSpacing(SPACE["2"])
        self.lbl_research = QLabel("暂无足够样本")
        self.lbl_research.setObjectName("subInfo")
        self.lbl_research.setWordWrap(True)
        rl.addWidget(self.lbl_research)
        self.lbl_learning = QLabel("在线学习：样本积累中，模型未启用")
        self.lbl_learning.setObjectName("subInfo")
        self.lbl_learning.setWordWrap(True)
        rl.addWidget(self.lbl_learning)
        self.research_panel.setVisible(False)
        lay.addWidget(self.research_panel)

        # 折叠分组：策略参数 / 因子权重（chips 呈现，不铺小字墙）
        self.btn_params = Button("▸  策略参数", variant="ghost")
        self.btn_params.setObjectName("foldBtn")
        self.btn_params.setCheckable(True)
        self.btn_params.setChecked(False)
        self.btn_params.clicked.connect(lambda: self._toggle_fold("params"))
        lay.addWidget(self.btn_params)
        self.params_panel = QFrame()
        pl = QGridLayout(self.params_panel)
        pl.setContentsMargins(SPACE["1"], 0, 0, SPACE["2"])
        pl.setHorizontalSpacing(SPACE["2"])
        pl.setVerticalSpacing(SPACE["2"])
        self._params_grid = pl
        self.params_panel.setVisible(False)
        lay.addWidget(self.params_panel)

        self.btn_weights = Button("▸  因子权重与历史胜率", variant="ghost")
        self.btn_weights.setObjectName("foldBtn")
        self.btn_weights.setCheckable(True)
        self.btn_weights.setChecked(False)
        self.btn_weights.clicked.connect(lambda: self._toggle_fold("weights"))
        lay.addWidget(self.btn_weights)
        self.weights_panel = QFrame()
        wl = QGridLayout(self.weights_panel)
        wl.setContentsMargins(SPACE["1"], 0, 0, SPACE["2"])
        wl.setHorizontalSpacing(SPACE["2"])
        wl.setVerticalSpacing(SPACE["2"])
        self._weights_grid = wl
        self.weights_panel.setVisible(False)
        lay.addWidget(self.weights_panel)

        # 兼容旧属性（隐藏，保留文本供外部读取/测试）
        self.lbl_params = QLabel("")
        self.lbl_params.setObjectName("subInfo")
        self.lbl_params.hide()
        self.lbl_weights = QLabel("")
        self.lbl_weights.setObjectName("subInfo")
        self.lbl_weights.hide()

        # 提醒记录
        self.lbl_rec_title = QLabel("提醒记录")
        self.lbl_rec_title.setObjectName("secTitle")
        lay.addWidget(self.lbl_rec_title)
        self.tbl_rec = self._make_table(self.REC_HEADERS, self.REC_WIDTHS, row_h=36)
        # 长文本列（触发依据/决策/原因分析）自动换行并按内容撑高，避免默认显示不全
        self.tbl_rec.setWordWrap(True)
        self.tbl_rec.set_empty_text("暂无提醒记录 · 算法识别到买卖点后会在此记录并跟踪结果")
        self.tbl_rec.setMinimumHeight(252)
        lay.addWidget(self.tbl_rec)

        # 自动优化记录
        self.lbl_opt_title = QLabel("自动优化记录")
        self.lbl_opt_title.setObjectName("secTitle")
        lay.addWidget(self.lbl_opt_title)
        self.tbl_opt = self._make_table(self.OPT_HEADERS, self.OPT_WIDTHS, row_h=36)
        self.tbl_opt.set_empty_text("暂无自动优化记录 · 样本累积后会自动调整阈值与权重")
        self.tbl_opt.setMinimumHeight(176)
        lay.addWidget(self.tbl_opt)
        lay.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        # ---- 底部固定操作栏 ----
        btns = QHBoxLayout()
        btns.setContentsMargins(0, SPACE["1"], 0, 0)
        btns.setSpacing(SPACE["2"])
        self.lbl_tip = QLabel("结果为基于历史价格的技术评估，不构成投资建议。")
        self.lbl_tip.setObjectName("subInfo")
        btn_close = Button("关闭", variant="ghost")
        btn_close.setFixedHeight(36)
        btn_close.setFixedWidth(88)
        btn_close.clicked.connect(self.accept)
        btns.addWidget(self.lbl_tip, 1)
        outer.addLayout(btns)

        # 可拉伸弹窗：给出合理初始高度与下限，内容超出时内部滚动
        try:
            avail_h = int(QApplication.primaryScreen().availableGeometry().height())
            h = max(600, min(720, avail_h - 80))
        except Exception:
            h = 680
        self.setMinimumHeight(560)
        self.resize(self.width(), h)

    def _make_table(self, headers, widths, row_h: int = 36) -> MarketTable:
        tbl = MarketTable(headers, widths, row_h=row_h)
        try:
            tbl.horizontalHeader().setStretchLastSection(True)
        except Exception:
            pass
        return tbl

    def _toggle_fold(self, which: str) -> None:
        if which == "research":
            show = self.btn_research.isChecked()
            self.research_panel.setVisible(show)
            self.btn_research.setText(("▾" if show else "▸") + "  研究指标与学习状态")
            return
        if which == "params":
            show = self.btn_params.isChecked()
            self.params_panel.setVisible(show)
            self.btn_params.setText(("▾" if show else "▸") + "  策略参数")
        else:
            show = self.btn_weights.isChecked()
            self.weights_panel.setVisible(show)
            self.btn_weights.setText(("▾" if show else "▸") + "  因子权重与历史胜率")

    @staticmethod
    def _clear_grid(grid) -> None:
        while grid.count():
            it = grid.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    @staticmethod
    def _chip(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("chipLabel")
        return lbl

    def _set_stat(self, key: str, text: str, tone: str = "") -> None:
        val = self._cards[key]
        val.setText(text)
        frame = self._card_frames[key]
        for w in (frame, val):
            try:
                w.setProperty("tone", tone)
            except Exception:
                pass
            _repolish(w)

    def _reload(self, *args) -> None:
        try:
            st = self.store.stats()
            q = self.config.get("quant", {}) or {}
            by_kind = st.get("by_kind") or {}
            buy_rate = (by_kind.get("buy") or {}).get("success_rate")
            sell_rate = (by_kind.get("sell") or {}).get("success_rate")
            rate = st.get("success_rate")

            def tone(v):
                if v is None:
                    return ""
                return "up" if float(v) >= 0.5 else "down"

            self._set_stat("total", str(st["total"]), "")
            self._set_stat("rate", _pct(rate), tone(rate))
            self._set_stat("buy_rate", _pct(buy_rate), tone(buy_rate))
            self._set_stat("sell_rate", _pct(sell_rate), tone(sell_rate))
            self._set_stat("wins", str(st["wins"]), "up")
            self._set_stat("losses", str(st["losses"]), "down")
            self._set_stat("open_neutral", f"{st['open']} / {st['neutral']}", "")
            self._set_stat("suppressed", str(st.get("suppressed", 0)), "")

            # 兼容文本（隐藏）
            params_text = (
                f"当前参数：买入阈值 {float(q.get('buy_threshold', 50)):g} · 卖出阈值 {float(q.get('sell_threshold', 50)):g}"
                f" · 跟踪 {int(q.get('eval_horizon_minutes', 30))} 分钟 · 止盈 +{float(q.get('take_profit_pct', 0.8)):g}%"
                f" / 止损 -{float(q.get('stop_loss_pct', 0.6)):g}% · 同向冷却 {int(q.get('alert_cooldown_minutes', 30))} 分钟"
                f" · 自动优化：{'开启' if q.get('auto_optimize', True) else '关闭'}"
            )
            self.lbl_params.setText(params_text)
            weights = clean_weights(q.get("weights"))
            fstats = st.get("factors") or {}
            parts = []
            for k, label in FACTOR_LABELS.items():
                fs = fstats.get(k) or {}
                extra = f"(成功率{fs['rate']*100:.0f}%,n={fs['samples']})" if fs.get("samples") else ""
                parts.append(f"{label} {weights.get(k, 1.0):.2f}{extra}")
            self.lbl_weights.setText("因子权重：" + " · ".join(parts))

            # v3/v5 研究指标（真实 Rank IC / IR / 分位单调性 / 学习状态）
            metrics = st.get("metrics") or {}
            quant = metrics.get("quantiles") or {}
            self.lbl_research.setText(
                f"真实 IC {metrics.get('ic', 0):+.3f} · IR {metrics.get('ir', 0):+.3f} · "
                f"分位单调性 {'通过' if quant.get('monotonic') else '未通过/样本不足'} · "
                f"分位价差 {quant.get('spread', 0):+.3f} · "
                f"平均超额 {st.get('avg_excess', 0):+.3f}%\n"
                "IC 为信号强度与未来收益的秩相关，非胜率；样本外不达标时模型自动禁用。"
            )
            rollback = ("可用 `python tools/profile_cli.py rollback` 回到基线；"
                        if (load_profile().get("version") or 0) else "尚无策略版本；")
            self.lbl_learning.setText(
                f"在线学习：样本库保留最近 90 天，样本外 AUC 低于 0.52 自动禁用模型；{rollback}"
                "结果可能失效，不构成收益承诺。"
            )

            # 参数 chips（两列紧凑排布）
            self._clear_grid(self._params_grid)
            param_items = [
                ("买入阈值", f"{float(q.get('buy_threshold', 50)):g}"),
                ("卖出阈值", f"{float(q.get('sell_threshold', 50)):g}"),
                ("跟踪时长", f"{int(q.get('eval_horizon_minutes', 30))} 分钟"),
                ("止盈", f"+{float(q.get('take_profit_pct', 0.8)):g}%"),
                ("止损", f"-{float(q.get('stop_loss_pct', 0.6)):g}%"),
                ("同向冷却", f"{int(q.get('alert_cooldown_minutes', 30))} 分钟"),
                ("自动优化", "开启" if q.get("auto_optimize", True) else "关闭"),
            ]
            for i, (k, v) in enumerate(param_items):
                self._params_grid.addWidget(self._chip(f"{k}  {v}"), i // 3, i % 3)
                self._params_grid.setColumnStretch(i % 3, 1)

            # 因子权重 chips（两列；名称 + 权重 + 历史胜率）
            self._clear_grid(self._weights_grid)
            for i, (k, label) in enumerate(FACTOR_LABELS.items()):
                fs = fstats.get(k) or {}
                if fs.get("samples"):
                    txt = f"{label}  {weights.get(k, 1.0):.2f}   胜率 {fs['rate'] * 100:.0f}% · n={fs['samples']}"
                else:
                    txt = f"{label}  {weights.get(k, 1.0):.2f}   暂无样本"
                self._weights_grid.addWidget(self._chip(txt), i // 2, i % 2)
                self._weights_grid.setColumnStretch(i % 2, 1)

            self._fill_records()
            self._fill_optimizations()
        except Exception:
            pass

    def _fill_records(self) -> None:
        recs = list(reversed(self.store.records))[:200]
        tbl = self.tbl_rec
        tbl.setRowCount(len(recs))
        self.lbl_rec_title.setText(f"提醒记录  ·  {len(recs)} 条")
        t = tokens()
        for row, r in enumerate(recs):
            kind_txt = "买入参考" if r.kind == "buy" else "卖出参考"
            res_txt = f"{r.outcome_pct:+.2f}%" if r.outcome_time else "--"
            status_txt = STATUS_LABELS.get(r.status, r.status)
            values = [
                r.time, (f"{r.name} {r.code}" if r.name else r.code), kind_txt,
                f"{r.price:.2f}", f"{r.score:.0f}", status_txt, res_txt,
                r.reason, r.decision, r.analysis or "跟踪中…",
            ]
            for col, text in enumerate(values):
                item = QTableWidgetItem(str(text))
                if col in (2, 5):
                    item.setTextAlignment(int(Qt.AlignCenter))
                if col in (7, 8, 9):
                    item.setToolTip(str(text))
                if col in (3, 4, 6):
                    item.setFont(mono_font(9))
                    item.setTextAlignment(int(Qt.AlignRight | Qt.AlignVCenter))
                if col == 5:
                    color = {"win": t["win"], "loss": t["loss"], "neutral": t["neutral"]}.get(r.status, t["primary"])
                    item.setForeground(_color(color))
                if col == 6:
                    if r.outcome_pct > 0:
                        item.setForeground(_color(t["up_light"]))
                    elif r.outcome_pct < 0:
                        item.setForeground(_color(t["down_light"]))
                tbl.setItem(row, col, item)
            tbl.setRowHeight(row, 36)
        # 按内容撑高（长文本换行后才显示全），但限制上限避免占满屏幕
        try:
            tbl.resizeRowsToContents()
            for row in range(tbl.rowCount()):
                tbl.setRowHeight(row, min(120, max(36, tbl.rowHeight(row))))
        except Exception:
            pass
        tbl.refresh_empty()

    def _fill_optimizations(self) -> None:
        opts = list(reversed(self.store.optimizations))[:80]
        tbl = self.tbl_opt
        tbl.setRowCount(len(opts))
        self.lbl_opt_title.setText(f"自动优化记录  ·  {len(opts)} 条")
        for row, o in enumerate(opts):
            changes = "；".join(o.changes or [])
            desc = (o.reason or "") + (f" · {o.effect}" if o.effect else "")
            values = [o.time, str(o.samples), _pct(o.success_rate), changes, desc]
            for col, text in enumerate(values):
                item = QTableWidgetItem(str(text))
                if col in (1, 2):
                    item.setFont(mono_font(9))
                    item.setTextAlignment(int(Qt.AlignRight | Qt.AlignVCenter))
                if col in (3, 4):
                    item.setToolTip(str(text))
                tbl.setItem(row, col, item)
            tbl.setRowHeight(row, 36)
        tbl.refresh_empty()

    def done(self, result: int) -> None:
        try:
            bus().feedback_updated.disconnect(self._reload)
        except Exception:
            pass
        super().done(result)


def _color(token_color: str):
    """token_color 必须来自 tokens() / quote_color()。"""
    return QBrush(QColor(token_color))

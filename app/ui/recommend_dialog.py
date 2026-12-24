"""推荐与领先预警看板（非模态，可拉伸；完全独立于主窗三栏布局）。

数据来源：总线事件缓存 + 统计/学习状态。只展示技术面参考，不产生交易指令。
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.core.bus import bus
from app.core.theme import SPACE, tokens
from app.qt_compat import (
    QApplication, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, Qt,
    QPainterPath, QRegion,
)
from app.quant.viewmodel import (DisplayRow, LearningView, build_leading_rows,
                                 build_learning_view, build_recommend_rows)
from app.service.product_client import ProductClient
from app.ui.components import Button, Modal
from app.ui.theme import mono_font, ui_font


class RecommendDialog(Modal):
    @staticmethod
    def _wrap_label(text: str, object_name: str = "") -> QLabel:
        """创建自动换行且高度足够的标签，避免多行文字被布局压叠。"""
        lab = QLabel(text)
        if object_name:
            lab.setObjectName(object_name)
        lab.setWordWrap(True)
        lab.setMinimumHeight(lab.sizeHint().height())
        return lab

    def __init__(self, parent=None, product_client: ProductClient | None = None,
                 config=None, name_map=None):
        super().__init__(parent, title="仓位纪律与风控提示", size="lg",
                         resizable=True, modeless=True)
        self.product_client = product_client
        self.config = config
        self.name_map = dict(name_map or {})   # code -> 股票名称，供领先预警补充名称
        self._recos: List[Dict[str, Any]] = []
        self._leading: List[Dict[str, Any]] = []
        self._stats: Dict[str, Any] = {}
        self._learners: Dict[str, Dict[str, Any]] = {}
        self._build()
        self._reload()
        # 圆角遮罩：确保四角真正裁成圆角（仅画圆角背景不够，子控件会盖住四角）
        self._apply_round_mask()

    def _apply_round_mask(self) -> None:
        try:
            r = 18
            path = QPainterPath()
            path.addRoundedRect(0, 0, self.width(), self.height(), r, r)
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        except Exception:
            pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_round_mask()
        try:
            bus().recommendations_updated.connect(self.on_recommendations)
            bus().leading_signal_detected.connect(self.on_leading)
            bus().feedback_updated.connect(self._reload)
        except Exception:
            pass

    # ---------- 数据入口 ----------
    def on_recommendations(self, items) -> None:
        """研究模式信号：产品路径不消费，仅记录 deprecated warning。"""
        from app.service.product_contract import deprecated
        deprecated("RecommendDialog.on_recommendations")
        if isinstance(items, list):
            merged = {str(x.get("code", "")): x for x in self._recos if isinstance(x, dict)}
            for x in items:
                if isinstance(x, dict):
                    merged[str(x.get("code", ""))] = x
            self._recos = list(merged.values())[-20:]
            self._reload()

    def on_leading(self, items) -> None:
        """研究模式信号：产品路径不消费，仅记录 deprecated warning。"""
        from app.service.product_contract import deprecated
        deprecated("RecommendDialog.on_leading")
        if isinstance(items, list):
            merged = {str(x.get("code", "")) + str(x.get("direction", "")): x
                      for x in self._leading if isinstance(x, dict)}
            for x in items:
                if isinstance(x, dict):
                    merged[str(x.get("code", "")) + str(x.get("direction", ""))] = x
            self._leading = list(merged.values())[-20:]
            self._reload()

    def set_state(self, stats: Dict[str, Any], learners: Dict[str, Dict[str, Any]]) -> None:
        self._stats = stats or {}
        self._learners = learners or {}
        self._reload()

    # ---------- UI ----------
    def _build(self) -> None:
        t = tokens()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACE["6"], SPACE["4"], SPACE["6"], SPACE["4"])
        outer.setSpacing(SPACE["3"])

        head = QVBoxLayout()
        head.setSpacing(3)
        title = QLabel("技术面参考看板")
        title.setObjectName("dlgTitle")
        sub = self._wrap_label("把算法结果翻译成人话：有信号就列出来并说明依据，没信号就说明原因。仅技术面参考，不构成投资建议。", "dlgSub")
        head.addWidget(title)
        head.addWidget(sub)
        # 图例：解释四个核心术语，降低理解门槛
        legend = self._wrap_label(
            "怎么读：　"
            "【强度】0~100 分，越高代表触发的技术条件越多；　"
            "【置信度】历史类似情形的可靠程度（不等于胜率）；　"
            "【目标/失效价】本次判断的观察上沿与下沿，跌破失效价即视为本次判断不成立；　"
            "【watch/ trigger】领先预警两级：watch=提前观察，trigger=较强领先。",
            "subInfo")
        head.addWidget(legend)
        outer.addLayout(head)

        scroll = QScrollArea(self)
        scroll.setObjectName("glassScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QFrame()
        content.setObjectName("glassContent")
        self._content_lay = QVBoxLayout(content)
        self._content_lay.setContentsMargins(0, 0, 0, 0)
        self._content_lay.setSpacing(SPACE["3"])
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

    def _section(self, name: str, desc: str = "") -> QVBoxLayout:
        # 标题与说明直接加入主内容布局（而非嵌套 layout）：
        # 嵌套 layout 在构造时宽度未定，wordWrap 的 QLabel 会按初始窄宽度算行数，
        # 加入主布局后宽度变宽但高度已按旧值分配，导致多行文字被压成一行互相重叠。
        lbl = QLabel(name)
        lbl.setObjectName("dlgSub")
        lbl.setFont(ui_font(10, bold=True))
        self._content_lay.addWidget(lbl)
        if desc:
            hint = self._wrap_label(desc, "subInfo")
            self._content_lay.addWidget(hint)
        sect = QVBoxLayout()
        sect.setSpacing(4)
        self._content_lay.addLayout(sect)
        return sect

    def _row(self, parent: QVBoxLayout, row: DisplayRow) -> None:
        t = tokens()
        frame = QFrame()
        frame.setObjectName("glassContent")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(SPACE["3"], SPACE["2"], SPACE["3"], SPACE["2"])
        lay.setSpacing(2)
        # 股票名称 + 代码（领先预警只有 code，用行情缓存补名称）
        # viewmodel 里领先预警的 name 会被填成 code，需识别这种情况并查映射
        name = row.name if row.name and row.name != row.code else self.name_map.get(row.code, "")
        if name:
            title_text = f"{name}（{row.code}）"
        else:
            title_text = f"{row.code}"
        title = QLabel(title_text)
        title.setFont(ui_font(10, bold=True))
        title.setStyleSheet(f"color:{t['text']};")
        lay.addWidget(title)

        # 结论（红色）= 算法给出的方向/级别判断；强度、置信度一并归入结论行
        conclusion = f"结论：{row.tag} · {row.level} · 强度 {row.score:.0f} · 置信度 {row.confidence:.0%}"
        concl = self._wrap_label(conclusion)
        concl.setFont(ui_font(9, bold=True))
        concl.setStyleSheet(f"color:{t['up']};")  # 红涨语境：结论用红色
        lay.addWidget(concl)

        # 原因（蓝色）= 触发该技术判断的依据
        if row.reason:
            why = self._wrap_label(f"原因：{row.reason}")
            why.setFont(ui_font(9))
            why.setStyleSheet(f"color:{t['accent']};")  # 蓝色：原因/依据
            lay.addWidget(why)

        if row.price > 0:
            px = self._wrap_label(f"参考价 {row.price:.2f} · 观察上沿 {row.target:.2f} · 失效下沿 {row.stop:.2f}"
                                  f"（跌破失效下沿，本次判断视为不成立）")
            px.setFont(mono_font(9))
            px.setStyleSheet(f"color:{t['muted']};")
            lay.addWidget(px)
        if row.note:
            note = self._wrap_label(row.note)
            note.setFont(ui_font(9))
            note.setStyleSheet(f"color:{t['muted']};")
            lay.addWidget(note)
        parent.addWidget(frame)

    @staticmethod
    def _clear_layout(layout) -> None:
        """递归清空布局：先移除再同步隐藏，避免 deleteLater 异步期间新旧控件重叠。"""
        while layout.count():
            item = layout.takeAt(0)
            if item is None:
                continue
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
                continue
            sub = item.layout()
            if sub is not None:
                RecommendDialog._clear_layout(sub)
            spacer = item.spacerItem()
            if spacer is not None:
                # 由 takeAt 已移除引用，无需额外处理
                pass

    def _reload(self) -> None:
        self._clear_layout(self._content_lay)

        # 研究模式：推荐/领先预警/在线学习（始终展示，这是本看板的核心内容）
        recos = build_recommend_rows(self._recos)
        sec1 = self._section(
            f"① 横截面推荐（{len(recos)}）",
            "按信号强度给自选股排序，列出当前满足条件的目标。强度越高代表同时触发的技术条件越多；无信号说明当前不满足多因子共振条件，属正常。")
        if recos:
            for row in recos[:8]:
                self._row(sec1, row)
        else:
            empty = self._wrap_label("当前无推荐信号：算法要求多个独立技术条件同时成立，平稳行情下没有信号是正常的，不代表遗漏。信号出现时会自动列出并给出依据。")
            empty.setStyleSheet(f"color:{tokens()['muted']};")
            sec1.addWidget(empty)

        leads = build_leading_rows(self._leading)
        sec2 = self._section(
            f"② 领先预警（{len(leads)}）",
            "在价格正式转向前给出的提前观察：watch=刚出现苗头先观察，trigger=信号较强。高位风险/低位机会是方向标签，不是买卖指令。")
        if leads:
            for row in leads[:8]:
                self._row(sec2, row)
        else:
            empty = self._wrap_label("当前无领先预警：需要放量滞涨、价格加速、分钟上影线等领先特征出现；无提示即暂无此类形态。")
            empty.setStyleSheet(f"color:{tokens()['muted']};")
            sec2.addWidget(empty)

        view = build_learning_view(self._stats, self._learners)
        sec3 = self._section(
            "③ 在线学习状态",
            "说明算法是否在随运行自我修正：样本=已积累的观察数；AUC=区分涨跌的能力（0.5 约等于随机，低于阈值会自动停用模型退回规则分）。")
        info = self._wrap_label(
            f"状态：{view.state} · 样本 {view.samples} · 历史最佳 AUC {view.auc:.2f}\n"
            f"最近动作：{view.last_action or '无'} · {view.note}"
        )
        info.setFont(ui_font(9))
        info.setStyleSheet(f"color:{tokens()['muted']};")
        sec3.addWidget(info)

        # 产品五分区（底仓纪律/波段参考/分时T辅助/事件雷达，研究回测按需）——
        # 作为附加参考区，不再覆盖上面的推荐/预警数据。
        if self.product_client is not None:
            try:
                research_on = bool(self.config.get("research_mode_enabled", False)) \
                    if self.config is not None else False
                view = self.product_client.sections_view(research_enabled=research_on)
                prod = self._section("仓位纪律与风控（产品视图）")
                for sec in view.get("sections") or []:
                    name = sec.get("name", "")
                    item_lbl = QLabel(f"〔{name}〕")
                    item_lbl.setFont(ui_font(9, bold=True))
                    item_lbl.setStyleSheet(f"color:{tokens()['text']};")
                    prod.addWidget(item_lbl)
                    if sec.get("empty"):
                        empty = self._wrap_label(f"  空态：{sec.get('reason', '暂无数据')}")
                        empty.setFont(ui_font(8))
                        empty.setStyleSheet(f"color:{tokens()['muted']};")
                        prod.addWidget(empty)
                    else:
                        for it in sec.get("items") or []:
                            text = f"  · {it.get('title', '')}：{it.get('body', '')}"
                            lbl = self._wrap_label(text)
                            lbl.setFont(ui_font(9))
                            prod.addWidget(lbl)
                ds = view.get("data_status") or {}
                foot = self._wrap_label(f"数据状态：{'正常' if ds.get('fresh') else '断流/延迟'} · "
                                        f"{ds.get('note', '')}\n规则提醒，不构成投资建议；不自动下单")
                foot.setFont(ui_font(8))
                foot.setStyleSheet(f"color:{tokens()['muted']};")
                self._content_lay.addWidget(foot)
            except Exception:
                pass
        self._content_lay.addStretch(1)

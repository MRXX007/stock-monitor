"""推荐与领先预警看板（非模态，可拉伸；完全独立于主窗三栏布局）。

数据来源：总线事件缓存 + 统计/学习状态。只展示技术面参考，不产生交易指令。
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.core.bus import bus
from app.core.theme import SPACE, tokens
from app.qt_compat import (
    QApplication, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, Qt,
)
from app.quant.viewmodel import (DisplayRow, LearningView, build_leading_rows,
                                 build_learning_view, build_recommend_rows)
from app.service.product_client import ProductClient
from app.ui.components import Button, Modal
from app.ui.theme import mono_font, ui_font


class RecommendDialog(Modal):
    def __init__(self, parent=None, product_client: ProductClient | None = None):
        super().__init__(parent, title="仓位纪律与风控提示", size="lg",
                         resizable=True, modeless=True)
        self.product_client = product_client
        self._recos: List[Dict[str, Any]] = []
        self._leading: List[Dict[str, Any]] = []
        self._stats: Dict[str, Any] = {}
        self._learners: Dict[str, Dict[str, Any]] = {}
        self._build()
        self._reload()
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
        head.setSpacing(2)
        title = QLabel("技术面参考 · 非投资建议")
        title.setObjectName("dlgTitle")
        sub = QLabel("横截面推荐 / 领先预警 / 在线学习状态（历史技术评估，不承诺收益）")
        sub.setObjectName("dlgSub")
        head.addWidget(title)
        head.addWidget(sub)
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

        bar = QHBoxLayout()
        bar.addStretch(1)
        close = Button("关闭")
        close.clicked.connect(self.hide)
        bar.addWidget(close)
        outer.addLayout(bar)

    def _section(self, name: str) -> QVBoxLayout:
        sect = QVBoxLayout()
        sect.setSpacing(4)
        lbl = QLabel(name)
        lbl.setObjectName("dlgSub")
        lbl.setFont(ui_font(9, bold=True))
        sect.addWidget(lbl)
        self._content_lay.addLayout(sect)
        return sect

    def _row(self, parent: QVBoxLayout, row: DisplayRow) -> None:
        t = tokens()
        frame = QFrame()
        frame.setObjectName("glassContent")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(SPACE["3"], SPACE["2"], SPACE["3"], SPACE["2"])
        lay.setSpacing(2)
        line = QLabel(f"{row.name}（{row.code}） · {row.tag} · {row.level} · "
                      f"强度 {row.score:.0f} · 置信度 {row.confidence:.0%}")
        line.setFont(ui_font(10))
        line.setStyleSheet(f"color:{t['text']};")
        lay.addWidget(line)
        if row.price > 0:
            px = QLabel(f"参考价 {row.price:.2f} · 目标 {row.target:.2f} · 失效 {row.stop:.2f}")
            px.setFont(mono_font(9))
            px.setStyleSheet(f"color:{t['muted']};")
            lay.addWidget(px)
        if row.reason:
            why = QLabel(f"依据：{row.reason}")
            why.setFont(ui_font(9))
            why.setStyleSheet(f"color:{t['muted']};")
            why.setWordWrap(True)
            lay.addWidget(why)
        if row.note:
            note = QLabel(row.note)
            note.setFont(ui_font(9))
            note.setStyleSheet(f"color:{t['muted']};")
            note.setWordWrap(True)
            lay.addWidget(note)
        parent.addWidget(frame)

    def _reload(self) -> None:
        while self._content_lay.count():
            item = self._content_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                while item.layout().count():
                    child = item.layout().takeAt(0)
                    if child.widget():
                        child.widget().deleteLater()

        # 产品模式：五分区展示（底仓纪律/波段参考/分时T辅助/事件雷达/研究回测默认隐藏）
        if self.product_client is not None:
            try:
                view = self.product_client.sections_view()
                for sec in view.get("sections") or []:
                    name = sec.get("name", "")
                    lay = self._section(name)
                    if sec.get("empty"):
                        empty = QLabel(f"空态：{sec.get('reason', '暂无数据')}")
                        empty.setFont(ui_font(9))
                        empty.setStyleSheet(f"color:{tokens()['muted']};")
                        empty.setWordWrap(True)
                        lay.addWidget(empty)
                    else:
                        for it in sec.get("items") or []:
                            text = f"· {it.get('title', '')}：{it.get('body', '')}"
                            lbl = QLabel(text)
                            lbl.setFont(ui_font(9))
                            lbl.setWordWrap(True)
                            lay.addWidget(lbl)
                    if sec.get("note"):
                        note = QLabel(sec["note"])
                        note.setFont(ui_font(8))
                        note.setStyleSheet(f"color:{tokens()['muted']};")
                        note.setWordWrap(True)
                        lay.addWidget(note)
                ds = view.get("data_status") or {}
                foot = QLabel(f"数据状态：{'正常' if ds.get('fresh') else '断流/延迟'} · "
                              f"{ds.get('note', '')}\n规则提醒，不构成投资建议；不自动下单")
                foot.setFont(ui_font(8))
                foot.setStyleSheet(f"color:{tokens()['muted']};")
                foot.setWordWrap(True)
                self._content_lay.addWidget(foot)
                self._content_lay.addStretch(1)
                return
            except Exception:
                pass

        recos = build_recommend_rows(self._recos)
        sec1 = self._section(f"横截面推荐（{len(recos)}）")
        if recos:
            for row in recos[:8]:
                self._row(sec1, row)
        else:
            empty = QLabel("暂无推荐信号")
            empty.setStyleSheet(f"color:{tokens()['muted']};")
            sec1.addWidget(empty)

        leads = build_leading_rows(self._leading)
        sec2 = self._section(f"领先预警（{len(leads)}）")
        if leads:
            for row in leads[:8]:
                self._row(sec2, row)
        else:
            empty = QLabel("暂无领先预警")
            empty.setStyleSheet(f"color:{tokens()['muted']};")
            sec2.addWidget(empty)

        view = build_learning_view(self._stats, self._learners)
        sec3 = self._section("在线学习状态")
        info = QLabel(
            f"状态：{view.state} · 样本 {view.samples} · 历史最佳 AUC {view.auc:.2f}\n"
            f"最近动作：{view.last_action or '无'} · {view.note}"
        )
        info.setFont(ui_font(9))
        info.setWordWrap(True)
        info.setStyleSheet(f"color:{tokens()['muted']};")
        sec3.addWidget(info)
        self._content_lay.addStretch(1)

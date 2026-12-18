"""中文关键词检索对话框（Libra Modal · md）：按名称/简称/代码检索，区分股票/指数/ETF类型。"""
from __future__ import annotations

from app.core.search import SearchResult, search_all
from app.core.bus import bus
from app.core.theme import SPACE
from app.qt_compat import (
    QVBoxLayout, QLabel, QListWidget, QListWidgetItem, Qt, QTimer,
)
from app.ui.components import Input, Modal


class SearchDialog(Modal):
    def __init__(self, parent=None):
        super().__init__(parent, title="检索 · 学习小助手", size="md")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE["4"], SPACE["4"], SPACE["4"], SPACE["4"])
        lay.setSpacing(SPACE["3"])

        self.edit = Input(placeholder="输入名称 / 简称 / 代码，如 茅台、沪深300、科创50")
        self.edit.textChanged.connect(self._on_text)
        lay.addWidget(self.edit)

        self.list = QListWidget()
        self.list.setObjectName("resultList")
        self.list.itemDoubleClicked.connect(self._on_pick)
        lay.addWidget(self.list, 1)

        hint = QLabel("双击结果可直接展开对应走势图 · 类型已标注")
        hint.setObjectName("subInfo")
        lay.addWidget(hint)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self._do_search)
        self._results: list[SearchResult] = []

    def _on_text(self, text):
        self._debounce.start()

    def _do_search(self):
        kw = self.edit.text().strip()
        self.list.clear()
        self._results = []
        if not kw:
            return
        try:
            self._results = search_all(kw, limit=20)
        except Exception:
            pass
        for r in self._results:
            tag = {"指数": "[指数]", "ETF": "[ETF]", "股票": "[股票]"}.get(r.type, "[" + r.type + "]")
            item = QListWidgetItem(f"{tag}  {r.name}  {r.code}")
            item.setData(Qt.UserRole, r)
            self.list.addItem(item)

    def _on_pick(self, item):
        r = item.data(Qt.UserRole)
        if r:
            bus().request_open_chart.emit(r.code)
            self.accept()

    def showEvent(self, event):
        super().showEvent(event)
        self.edit.setFocus()

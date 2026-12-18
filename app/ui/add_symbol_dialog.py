"""添加自选股 / 添加指数对话框（Libra Modal · md）：Input + 结果列表 + 统一按钮。"""
from __future__ import annotations

import threading
from typing import List, Optional

from app.core.config import Config, normalize_code, normalize_index
from app.core.indices import index_name
from app.core.search import SearchResult, search_all
from app.core.theme import SPACE, tokens
from app.qt_compat import (
    QListWidget, QListWidgetItem, QLabel,
    QVBoxLayout, QHBoxLayout, QObject, Signal, Qt, QTimer,
)
from app.ui.components import Button, Input, Modal

TYPE_TAG = {"股票": "[股票]", "ETF": "[ETF]", "指数": "[指数]"}


class _SearchBridge(QObject):
    done = Signal(int, object)


def _run_search(bridge: _SearchBridge, seq: int, kw: str, mode: str) -> None:
    try:
        results = search_all(kw, limit=30)
    except Exception:
        results = []
    if mode == "index":
        results = [r for r in results if r.type == "指数"]
    else:
        results = [r for r in results if r.type in ("股票", "ETF")]
    try:
        bridge.done.emit(seq, results)
    except RuntimeError:
        pass


class AddSymbolDialog(Modal):
    """mode: 'stock' 添加自选股 / 'index' 添加指数。"""

    def __init__(self, mode: str, config: Config, provider=None, parent=None,
                 group_gid: str = ""):
        self.mode = "index" if mode == "index" else "stock"
        title = "添加指数" if self.mode == "index" else "添加股票"
        super().__init__(parent, title=title, size="md")
        self.config = config
        self.group_gid = str(group_gid or "")
        self.added_code: str = ""
        self._results: List[SearchResult] = []
        self._seq = 0
        self._pending = False
        self._bridge = _SearchBridge(self)
        self._bridge.done.connect(self._on_results)
        self._build()
        self._apply_style()

    def _build(self) -> None:
        self._tokens = tokens()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE["4"], SPACE["4"], SPACE["4"], SPACE["4"])
        lay.setSpacing(SPACE["3"])

        title = QLabel("添加指数" if self.mode == "index" else "添加股票")
        title.setObjectName("dlgTitle")
        lay.addWidget(title)

        if self.mode == "index":
            ph = "输入指数名称 / 简称 / 代码，如 沪深300、科创50、000905"
        else:
            ph = "输入股票名称 / 简称 / 代码，如 贵州茅台、600519、宁德时代"
        self.edit = Input(placeholder=ph)
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self._on_text)
        self.edit.returnPressed.connect(self._on_enter)
        lay.addWidget(self.edit)

        self.lbl_status = QLabel("支持中文名称、简称与代码；输入后自动检索。")
        self.lbl_status.setObjectName("subInfo")
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        self.list = QListWidget()
        self.list.setObjectName("resultList")
        self.list.itemDoubleClicked.connect(self._on_dclick)
        self.list.currentRowChanged.connect(self._on_row_changed)
        lay.addWidget(self.list, 1)

        btns = QHBoxLayout()
        btns.setSpacing(SPACE["2"])
        btns.addStretch(1)
        self.btn_cancel = Button("取消", variant="ghost")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_add = Button("添加", variant="primary")
        self.btn_add.setDefault(True)
        self.btn_add.clicked.connect(self._confirm)
        self.btn_add.setEnabled(False)
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_add)
        lay.addLayout(btns)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(220)
        self._debounce.timeout.connect(self._do_search)

    def _apply_style(self) -> None:
        if hasattr(self, "edit"):
            self.edit.setMinimumHeight(SPACE["8"])

    def showEvent(self, event):
        super().showEvent(event)
        self.edit.setFocus()

    # ---------- 搜索 ----------
    def _direct_candidate(self, kw: str) -> Optional[SearchResult]:
        if self.mode == "index":
            code = normalize_index(kw)
            if code:
                return SearchResult(code, index_name(code) or code, "指数")
        else:
            code = normalize_code(kw)
            if code:
                return SearchResult(code, code, "股票")
        return None

    def _on_text(self, _text: str) -> None:
        kw = self.edit.text().strip()
        self._debounce.start()
        if not kw:
            self._seq += 1
            self._pending = False
            self._results = []
            self.list.clear()
            self.btn_add.setEnabled(False)
            self._set_status("支持中文名称、简称与代码；输入后自动检索。")

    def _on_enter(self) -> None:
        if self._debounce.isActive():
            self._debounce.stop()
            self._do_search()
        elif self.list.currentItem() is not None:
            self._confirm()
        elif self._results:
            self._choose(self._results[0])
        else:
            self._do_search()

    def _do_search(self) -> None:
        kw = self.edit.text().strip()
        if not kw:
            return
        self._seq += 1
        seq = self._seq
        self._pending = True
        direct = self._direct_candidate(kw)
        self._results = [direct] if direct else []
        self._render(self._results, searching=True)
        th = threading.Thread(target=_run_search, args=(self._bridge, seq, kw, self.mode),
                              daemon=True)
        th.start()

    def _on_results(self, seq: int, results) -> None:
        if seq != self._seq:
            return
        self._pending = False
        merged: List[SearchResult] = []
        seen = set()
        direct = self._direct_candidate(self.edit.text().strip())
        for r in list(results or []):
            if r.code in seen:
                continue
            seen.add(r.code)
            merged.append(r)
        if direct and direct.code not in seen:
            merged.append(direct)
        self._results = merged
        self._render(merged, searching=False)

    def _render(self, results: List[SearchResult], searching: bool) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for r in results:
            tag = TYPE_TAG.get(r.type, "[" + r.type + "]")
            item = QListWidgetItem(f"{tag}  {r.name}    {r.code}")
            item.setData(Qt.UserRole, r)
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.btn_add.setEnabled(bool(results))
        if results:
            self.list.setCurrentRow(0)
            self._set_status(("搜索中…  " if searching else "") +
                             f"共 {len(results)} 条结果 · 双击或回车添加")
        elif searching:
            self._set_status("搜索中…")
        else:
            self._set_status("未找到匹配结果：可换关键词（名称/简称/代码），或检查网络后重试。")

    def _on_row_changed(self, row: int) -> None:
        self.btn_add.setEnabled(row >= 0)

    def _set_status(self, text: str, error: bool = False) -> None:
        t = self._tokens
        color = t["error"] if error else t["muted"]
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet(f"color:{color};")

    # ---------- 选择与添加 ----------
    def _on_dclick(self, item: QListWidgetItem) -> None:
        r = item.data(Qt.UserRole)
        if r:
            self._choose(r)

    def _confirm(self) -> None:
        item = self.list.currentItem()
        if item is not None:
            r = item.data(Qt.UserRole)
            if r:
                self._choose(r)
                return
        if self._results:
            self._choose(self._results[0])

    def _choose(self, r: SearchResult) -> None:
        if self.mode == "index":
            ok, msg = self.config.add_index(r.code)
            if ok:
                self.added_code = r.code
                self.accept()
            else:
                self._set_status(msg, error=True)
            return
        # 股票：按当前分组决定归属；在非“自选”分组内添加时只进该分组，不默认进自选
        gid = self.group_gid or Config.GROUP_ALL
        code = r.code
        if gid != Config.GROUP_ALL:
            if code in self.config.group_codes(gid):
                self._set_status("该股票已在当前分组中", error=True)
                return
            if code not in self.config.watchlist():
                ok, msg = self.config.add_stock(code, to_all=False)
                if not ok:
                    self._set_status(msg, error=True)
                    return
            self.added_code = code
            self.accept()
            return
        if code in self.config.group_codes(Config.GROUP_ALL):
            self._set_status("该股票已在自选列表中", error=True)
            return
        ok, msg = self.config.add_stock(code, to_all=True)
        if ok:
            self.added_code = code
            self.accept()
        else:
            self._set_status(msg, error=True)

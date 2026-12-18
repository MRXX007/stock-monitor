"""大盘指数栏（Libra 组件风格）：随窗口宽度自适应 1~2 行，行内均衡分配。

规则：
- 指数项模板「名称 + 数值 + 涨跌幅」，等宽数字、不省略名称、不丢项；
- 按「舒适 → 紧凑 → 最紧」三档压缩单元格内边距、项间距与数值列宽：
  * 某一档下单行可容纳全部指数 → 单行显示（优先舒适档）；
  * 三档压缩后单行仍放不下 → 自动分配至第二行，上下两行数量尽量一致
    （上行 = ceil(n/2)，下行 = floor(n/2)，如 6→3+3、7→4+3、10→5+5）；
  * 两行时每行数量减少，自动把单元格宽度恢复到该行均分窗口宽度（等宽列、
    名称左对齐 / 数值右对齐），以适配窗口宽度；
  * 极端窄窗两行最紧档仍放不下时，退回隐藏滚动条横向滚动兜底（左右渐隐、滚轮横滚）。
- 容器尺寸变化（等价 ResizeObserver）时重新计算行数、每行数量与列宽。
- 右键：添加指数（支持名称检索）/ 移除指数；点击单元格展开走势图。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from app.core.bus import bus
from app.core.config import Config
from app.core.indices import index_name
from app.core.models import Quote
from app.core.theme import SPACE, tokens
from app.qt_compat import (
    QFrame, QWidget, QHBoxLayout, QVBoxLayout, QLabel, QMenu, Qt, QPainter, QColor,
    QBrush, QScrollArea, QFontMetrics, QLinearGradient, QEvent,
)
from app.ui.components import PriceDisplay
from app.ui.theme import ui_font
from app.ui.watch_groups import AppMenu

INDEX_NAME: Dict[str, str] = {}   # 兼容旧引用；统一名称走 index_name()
CELL_H = 32
ROW_GAP = SPACE["1"]              # 两行之间的间距 4px
VAL_W = 64
PCT_W = 60
GAP = SPACE["4"]                  # 舒适档项间距 16px
MARGIN_X = SPACE["3"]             # 舒适档条带左右内边距 12px
FADE_W = SPACE["8"]               # 左右渐隐宽度
CELL_PAD = SPACE["2"]             # 舒适档单元格左右内边距 8px

# 三档行宽压缩规格（边距 / 项间距 / 单元格内边距 / 单元格内间距 / 数值列宽）
LEVELS = (
    {"key": "comfortable", "mx": 12, "gap": 16, "pad": 8, "sp": 8, "val": 64, "pct": 60},
    {"key": "compact", "mx": 8, "gap": 8, "pad": 6, "sp": 6, "val": 58, "pct": 56},
    {"key": "tight", "mx": 6, "gap": 4, "pad": 4, "sp": 4, "val": 54, "pct": 52},
)


def balanced_counts(n: int) -> List[int]:
    """两行均衡分配：上行 ceil(n/2)，下行 floor(n/2)，数量差 ≤ 1；n<=1 时仅一行。"""
    n = int(n or 0)
    if n <= 1:
        return [n] if n > 0 else []
    up = (n + 1) // 2
    down = n - up
    return [up, down] if down > 0 else [up]


class IndexCell(QFrame):
    """指数项：名称（完整不压缩，左对齐）+ 数值 + 涨跌幅（右对齐），宽度由 IndexBar 下发。"""

    def __init__(self, code: str, parent=None):
        super().__init__(parent)
        self.code = code
        self._t = tokens()
        self._name = index_name(code)
        self._lvl = LEVELS[0]
        self._name_w = 0
        self.setObjectName("indexCell")
        self.setFixedHeight(CELL_H)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        lvl = self._lvl
        lay = QHBoxLayout(self)
        lay.setContentsMargins(lvl["pad"], 0, lvl["pad"], 0)
        lay.setSpacing(0)
        self._lay = lay

        self.lbl_name = QLabel(self._name)
        self.lbl_name.setFont(ui_font(9))
        self.lbl_name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_name.setStyleSheet(f"color:{self._t['muted_foreground']};")
        self.lbl_val = PriceDisplay("--", size=10, bold=True, width=lvl["val"], parent=self)
        self.lbl_pct = PriceDisplay("--", size=9, bold=False, width=lvl["pct"], parent=self)
        self.lbl_val.set_token_color(self._t["flat"])
        self.lbl_pct.set_token_color(self._t["flat"])
        self.setCursor(Qt.PointingHandCursor)

        self._right = QHBoxLayout()
        self._right.setContentsMargins(0, 0, 0, 0)
        self._right.setSpacing(lvl["sp"])
        self._right.addWidget(self.lbl_val, 0)
        self._right.addWidget(self.lbl_pct, 0)
        lay.addWidget(self.lbl_name, 0)
        lay.addStretch(1)
        lay.addLayout(self._right)
        self._fit_name()
        self.setToolTip(f"{self._name}（{code}）")

    def _fit_name(self) -> int:
        # 不用 QFontMetrics：首次字体测宽会触发 Qt 字体库初始化（数百 ms），
        # 指数名称固定且字号固定，按中文/ASCII 字符宽度估算即可，启动后零阻塞。
        w = sum(12 if ord(ch) > 127 else 7 for ch in self._name)
        self._name_w = max(36, w + 4)
        if self.lbl_name.width() != self._name_w or self.lbl_name.maximumWidth() != self._name_w:
            self.lbl_name.setFixedWidth(self._name_w)
        return self._name_w

    def natural_width(self, lvl: Optional[dict] = None) -> int:
        """该单元格在指定档位下的自然宽度（名称完整 + 数值 + 涨跌幅 + 内边距/内间距）。"""
        lvl = lvl or self._lvl
        return lvl["pad"] * 2 + self._name_w + lvl["sp"] + lvl["val"] + lvl["pct"]

    def apply_metrics(self, lvl: dict, width: int) -> None:
        """应用档位规格与下发宽度（两行时宽度为整行均分值，>= natural_width）。"""
        self._lvl = lvl
        self._lay.setContentsMargins(lvl["pad"], 0, lvl["pad"], 0)
        self._right.setSpacing(lvl["sp"])
        for lbl, w in ((self.lbl_val, lvl["val"]), (self.lbl_pct, lvl["pct"])):
            if lbl.width() != w or lbl.maximumWidth() != w:
                lbl.setFixedWidth(w)
        w = max(int(width), self.natural_width(lvl))
        if self.width() != w or self.maximumWidth() != w:
            self.setFixedWidth(w)

    def set_title(self, name: str) -> None:
        if name and name != self._name:
            self._name = name
            self.lbl_name.setText(name)
            self._fit_name()
        self.setToolTip(f"{self._name}（{self.code}）")

    def update_quote(self, q: Quote) -> None:
        t = self._t
        if q.status == "ok":
            if q.name:
                self.set_title(q.name)
            self.lbl_val.setText(f"{q.price:.2f}")
            self.lbl_pct.setText(q.pct_text)
            color = t["up"] if q.change_pct > 0 else (t["down"] if q.change_pct < 0 else t["flat"])
            self.lbl_val.set_token_color(color)
            self.lbl_pct.set_token_color(color)
        else:
            self.lbl_val.setText("--")
            self.lbl_pct.setText("--")
            self.lbl_val.set_token_color(t["flat"])
            self.lbl_pct.set_token_color(t["flat"])

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            bus().request_open_chart.emit(self.code)
            return
        super().mousePressEvent(event)


class _FadeOverlay(QWidget):
    """左右渐隐层（仅横向滚动兜底时显示）：只读 --card 令牌，鼠标穿透。"""

    def __init__(self, parent, left: bool = True):
        super().__init__(parent)
        self._left = bool(left)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.hide()

    def paintEvent(self, event):
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        base = QColor(t["card"])
        x0, x1 = (0.0, float(self.width())) if self._left else (float(self.width()), 0.0)
        grad = QLinearGradient(x0, 0.0, x1, 0.0)
        a = QColor(base); a.setAlpha(255)
        b = QColor(base); b.setAlpha(0)
        grad.setColorAt(0.0, a)
        grad.setColorAt(1.0, b)
        p.fillRect(self.rect(), QBrush(grad))
        p.end()


class IndexBar(QFrame):
    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config
        self.setObjectName("indexStrip")
        self.setFixedHeight(CELL_H)
        self._cells: Dict[str, IndexCell] = {}
        self._last_quotes: Dict[str, Quote] = {}
        self._required_w = 0
        self._overflow = False
        self._rows: List[QHBoxLayout] = []
        self._row_codes: List[List[str]] = []
        self._row_widths: List[List[int]] = []
        self._rows_count = 1
        self._level_key = "comfortable"
        self._plan_sig = None
        self._relayouting = False
        self._empty_lbl: Optional[QLabel] = None

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("indexScroll")
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.viewport().installEventFilter(self)
        self.scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(self.scroll)

        self.strip = QWidget()
        self.strip.setObjectName("indexStripInner")
        self.strip.setFixedHeight(CELL_H)
        self.col = QVBoxLayout(self.strip)
        self.col.setContentsMargins(0, 0, 0, 0)
        self.col.setSpacing(ROW_GAP)
        self.scroll.setWidget(self.strip)

        self.fade_l = _FadeOverlay(self, left=True)
        self.fade_r = _FadeOverlay(self, left=False)
        self.scroll.horizontalScrollBar().valueChanged.connect(self._update_fades)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self._on_menu(pos, ""))
        self.rebuild()

    # ---------- 构建 / 布局 ----------
    def _clear_rows(self) -> None:
        for lyt in self._rows:
            while lyt.count():
                lyt.takeAt(0)
            try:
                self.col.removeItem(lyt)
                lyt.deleteLater()
            except Exception:
                pass
        self._rows = []
        self._row_codes = []
        self._row_widths = []

    def rebuild(self) -> None:
        self._clear_rows()
        for cell in self._cells.values():
            try:
                cell.setParent(None)
                cell.deleteLater()
            except Exception:
                pass
        self._cells.clear()
        if self._empty_lbl is not None:
            try:
                self._empty_lbl.setParent(None)
                self._empty_lbl.deleteLater()
            except Exception:
                pass
            self._empty_lbl = None
        self._plan_sig = None
        codes = self.config.indices()
        if not codes:
            self._empty_lbl = QLabel("暂无指数", self.strip)
            self._empty_lbl.setFont(ui_font(9))
            self._empty_lbl.setStyleSheet(f"color:{tokens()['muted_foreground']};")
            self._empty_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self._empty_lbl.setGeometry(MARGIN_X, 0, 200, CELL_H)
            self._empty_lbl.show()
            self._required_w = 0
            self._overflow = False
            self._rows_count = 1
            self.setFixedHeight(CELL_H)
            self.strip.setFixedSize(max(1, self._viewport_w()), CELL_H)
            self._update_fades()
            return
        for code in codes:
            cell = IndexCell(code, self.strip)
            cell.customContextMenuRequested.connect(
                lambda pos, cell=cell: self._on_menu(cell.mapTo(self, pos), cell.code))
            self._cells[code] = cell
            q = self._last_quotes.get(code)
            if q is not None:
                cell.update_quote(q)
            cell.hide()
        self._relayout()

    def _viewport_w(self) -> int:
        w = self.scroll.viewport().width() if hasattr(self, "scroll") else 0
        if w <= 1:
            w = max(1, self.width())
        return w

    @staticmethod
    def _split_row_width(avail: int, cnt: int, lvl: dict) -> List[int]:
        """把一行均分为 cnt 个等宽单元格（铺满窗口宽度），余数给最后一格。"""
        cnt = max(1, int(cnt))
        inner = max(1, int(avail) - lvl["mx"] * 2 - lvl["gap"] * max(0, cnt - 1))
        base = max(1, inner // cnt)
        rem = max(0, inner - base * cnt)
        widths = [base] * cnt
        widths[-1] += rem
        return widths

    def _plan(self, avail: int, cells: List[IndexCell]) -> dict:
        """根据可用宽度规划行数 / 每行数量 / 每行各格宽度 / 档位。"""
        n = len(cells)
        if n == 0:
            return {"rows": 1, "counts": [], "widths": [], "level": LEVELS[0],
                    "required": 0, "overflow": False}
        # 1) 单行：舒适 → 紧凑 → 最紧
        for lvl in LEVELS:
            nat = [c.natural_width(lvl) for c in cells]
            req = lvl["mx"] * 2 + sum(nat) + lvl["gap"] * max(0, n - 1)
            if req <= avail:
                widths = nat
                required = req
                if n >= 2:
                    # 单行有余量时同样均分铺满窗口（等宽列，名称左/数值右）
                    slot = self._split_row_width(avail, n, lvl)
                    if min(slot) >= max(nat):
                        widths = slot
                        required = avail
                return {"rows": 1, "counts": [n], "widths": [widths], "level": lvl,
                        "required": required, "overflow": False}
        # 2) 两行均衡（数量差 ≤ 1），每行减少项数后恢复等宽列铺满窗口
        counts = balanced_counts(n)
        if len(counts) == 2:
            for lvl in LEVELS:
                max_nat = max(c.natural_width(lvl) for c in cells)
                fits = all(lvl["mx"] * 2 + max_nat * cnt + lvl["gap"] * max(0, cnt - 1) <= avail
                           for cnt in counts)
                if fits:
                    widths = [self._split_row_width(avail, cnt, lvl) for cnt in counts]
                    req = max(lvl["mx"] * 2 + sum(w) + lvl["gap"] * max(0, len(w) - 1)
                              for w in widths)
                    return {"rows": 2, "counts": counts, "widths": widths, "level": lvl,
                            "required": req, "overflow": False}
            # 3) 极端窄窗：两行最紧档仍放不下 → 固定自然宽 + 横向滚动兜底
            lvl = LEVELS[-1]
            widths = [[c.natural_width(lvl) for c in cells[:counts[0]]],
                      [c.natural_width(lvl) for c in cells[counts[0]:]]]
            req = max(lvl["mx"] * 2 + sum(w) + lvl["gap"] * max(0, len(w) - 1) for w in widths)
            return {"rows": 2, "counts": counts, "widths": widths, "level": lvl,
                    "required": req, "overflow": True}
        # 单指数：按最紧档自然宽单行（极端窄时滚动兜底）
        lvl = LEVELS[-1]
        nat = [c.natural_width(lvl) for c in cells]
        req = lvl["mx"] * 2 + sum(nat)
        return {"rows": 1, "counts": [n], "widths": [nat], "level": lvl,
                "required": req, "overflow": req > avail}

    def _apply_plan(self, plan: dict, cells: List[IndexCell]) -> None:
        self._clear_rows()
        lvl = plan["level"]
        idx = 0
        for widths in plan["widths"]:
            row_lyt = QHBoxLayout()
            row_lyt.setContentsMargins(lvl["mx"], 0, lvl["mx"], 0)
            row_lyt.setSpacing(lvl["gap"])
            codes: List[str] = []
            for w in widths:
                cell = cells[idx]
                idx += 1
                cell.apply_metrics(lvl, w)
                # 构造阶段父窗尚未显示，Qt 会在首次显示时自动展示子控件；
                # 此处显式 show() 会触发字体库初始化，占用数百 ms 启动时间。
                if self.window().isVisible():
                    cell.show()
                row_lyt.addWidget(cell, 0, Qt.AlignVCenter)
                codes.append(cell.code)
            row_lyt.addStretch(1)
            self.col.addLayout(row_lyt)
            self._rows.append(row_lyt)
            self._row_widths.append(list(widths))
            self._row_codes.append(codes)
        self._rows_count = int(plan["rows"])
        self._level_key = str(lvl["key"])
        if self._empty_lbl is not None:
            self._empty_lbl.hide()

    def _relayout(self) -> None:
        if self._relayouting:
            return
        self._relayouting = True
        try:
            avail = max(1, self._viewport_w())
            codes = self.config.indices()
            cells = [self._cells[c] for c in codes if c in self._cells]
            if not cells:
                self._required_w = 0
                self._overflow = False
                self._update_fades()
                return
            plan = self._plan(avail, cells)
            sig = (tuple(plan["counts"]), plan["level"]["key"],
                   tuple(tuple(w) for w in plan["widths"]), avail)
            if sig != self._plan_sig:
                self._apply_plan(plan, cells)
                self._plan_sig = sig
            self._required_w = int(plan["required"])
            self._overflow = bool(plan["overflow"])
            target_h = int(plan["rows"]) * CELL_H + (int(plan["rows"]) - 1) * ROW_GAP
            if self.height() != target_h:
                self.setFixedHeight(target_h)
            strip_w = max(avail, self._required_w, 1) if self._overflow else max(avail, 1)
            if self.strip.width() != strip_w or self.strip.height() != target_h:
                self.strip.setFixedSize(strip_w, target_h)
            if self.scroll.widget() is None:
                self.scroll.setWidget(self.strip)
            self._update_fades()
            self.strip.updateGeometry()
            self.strip.update()
        finally:
            self._relayouting = False

    def _update_fades(self) -> None:
        try:
            vw = self._viewport_w()
            bar = self.scroll.horizontalScrollBar()
            overflow = bool(self._overflow) and self._required_w > vw
            h = self.height()
            if overflow and bar.value() > 0:
                self.fade_l.setGeometry(0, 0, FADE_W, h)
                self.fade_l.show()
                self.fade_l.raise_()
            else:
                self.fade_l.hide()
            if overflow and bar.value() < bar.maximum():
                self.fade_r.setGeometry(max(0, self.width() - FADE_W), 0, FADE_W, h)
                self.fade_r.show()
                self.fade_r.raise_()
            else:
                self.fade_r.hide()
        except Exception:
            pass

    # ---------- ResizeObserver 等价：容器 / 视口尺寸变化即重算 ----------
    def eventFilter(self, obj, event):
        if obj is getattr(self, "scroll", None) or (hasattr(self, "scroll") and obj is self.scroll.viewport()):
            if event.type() == QEvent.Resize:
                self._relayout()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def showEvent(self, event):
        super().showEvent(event)
        self._relayout()

    # ---------- 查询（测试/布局用） ----------
    def needed_width(self) -> int:
        return self._required_w

    def is_overflow(self) -> bool:
        return bool(self._overflow) and self._required_w > self._viewport_w()

    def scroll_offset(self) -> int:
        return self.scroll.horizontalScrollBar().value()

    def scroll_max(self) -> int:
        return self.scroll.horizontalScrollBar().maximum()

    def row_count(self) -> int:
        return int(self._rows_count)

    def row_codes(self) -> List[List[str]]:
        return [list(r) for r in self._row_codes]

    def row_widths(self) -> List[List[int]]:
        return [list(r) for r in self._row_widths]

    def level_key(self) -> str:
        return self._level_key

    # ---------- 滚轮横向滚动（仅兜底溢出时生效） ----------
    def wheelEvent(self, event):
        try:
            vw = self._viewport_w()
            if self._overflow and self._required_w > vw:
                bar = self.scroll.horizontalScrollBar()
                delta = event.angleDelta().y() or event.angleDelta().x()
                step = -int(delta / 120 * 72) if delta else 0
                if step:
                    bar.setValue(bar.value() + step)
                event.accept()
                return
        except Exception:
            pass
        super().wheelEvent(event)

    def update_quotes(self, quotes: Dict[str, Quote]) -> None:
        self._last_quotes.update(quotes)
        for code, cell in self._cells.items():
            q = quotes.get(code)
            if q is not None:
                cell.update_quote(q)
        self._relayout()

    def _on_menu(self, pos, code: str = "") -> None:
        menu = AppMenu(self)
        add = menu.addAction("＋ 添加指数…")
        rem = None
        if code:
            rem = menu.addAction(f"－ 移除 {index_name(code)}")
        act = menu.exec(self.mapToGlobal(pos) if hasattr(self, "mapToGlobal") else pos)
        if act == add:
            self._add_index()
        elif rem is not None and act == rem and code:
            self.config.remove_index(code)
            bus().config_changed.emit()

    def _add_index(self) -> None:
        from app.ui.add_symbol_dialog import AddSymbolDialog
        dlg = AddSymbolDialog("index", self.config, parent=self.window())
        if dlg.exec() and dlg.added_code:
            bus().config_changed.emit()

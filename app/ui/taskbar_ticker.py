"""任务栏模式：嵌入 Windows 任务栏内部，逐只上下滚动显示股票信息。

特性：
- 无底色透明绘制，只显示文字；
- 面板宽度按最长一条信息自适应；位置固定在任务栏内，禁止拖动；
- 默认每 2s 向上滚动切换下一只，鼠标悬停暂停；
- 双击折叠为任务栏内细条 / 再次双击展开（失焦不隐藏）；
- 右键面板任意位置可录入/删除滚动股票名单（最多 10 只）；
- 设置内可调字体高度（px）。
"""
from __future__ import annotations

import time

from app.core.bus import bus
from app.core.config import Config, normalize_code
from app.core.theme import quote_color, tokens
from app.qt_compat import (
    QWidget, QPainter, QColor, QFont, QFontMetricsF, QTimer, Qt, QApplication,
    QMouseEvent, QCursor, QRect, Signal,
)
from app.ui.theme import mono_font, window_opacity


def _win_taskbar_rects():
    """返回 (任务栏矩形, 托盘区矩形)；非 Windows 或失败返回 (None, None)。"""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        hwnd = u.FindWindowW("Shell_TrayWnd", None)
        if not hwnd:
            return None, None
        r = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        task = QRect(r.left, r.top, r.right - r.left, r.bottom - r.top)
        tray = None
        h = u.FindWindowExW(hwnd, None, "TrayNotifyWnd", None)
        if h:
            tr = wintypes.RECT()
            u.GetWindowRect(h, ctypes.byref(tr))
            tray = QRect(tr.left, tr.top, tr.right - tr.left, tr.bottom - tr.top)
        return task, tray
    except Exception:
        return None, None


class TaskbarTicker(QWidget):
    """任务栏内嵌滚动条：透明底色、宽度自适应、单只股票向上滚动切换。"""

    stocks_changed = Signal()   # 仅通知同步托盘勾选，不触发主窗显隐

    HOLD_TICKS = 60          # 60 × 33ms ≈ 2.0s
    TICK_MS = 33
    SLIDE_TICKS = 8          # 约 0.26s 完成一次上滚动画
    MINI_H = 4
    PAD_X = 9

    def __init__(self, config: Config, parent=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.config = config
        self.setObjectName("taskbarTicker")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.ArrowCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.setWindowOpacity(window_opacity())
        self._items = []
        self._current = 0
        self._slide = 0          # 当前滚动偏移（像素）：0 → 高度，逐帧向上滚动
        self._slide_step = 1.0
        self._sliding = False    # 是否正在向上滚动动画中
        self._tick = 0
        self._quotes = {}
        self._hover = False
        self._collapsed = False
        self._last_toggle = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._scroll)
        self._timer.start()

        # 置顶看门狗：右键托盘/任务栏后系统任务栏会抬升并把滚动条压到下面，
        # 定时检测可见性并在被遮挡时重新压回任务栏之上（不抢焦点）。
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(250)
        self._top_timer.timeout.connect(self._watch_topmost)
        self._top_timer.start()

        bus().quotes_updated.connect(self._on_quotes)
        bus().config_changed.connect(self._on_config)
        self.rebuild_items()

    def _log(self, reason: str) -> None:
        try:
            print(f"[TaskbarTicker] {reason}", flush=True)
        except Exception:
            pass

    # ---------- 配置 / 字体 ----------
    def _font_px(self) -> int:
        try:
            v = int(self.config.get("taskbar_font_size", 13) or 13)
        except (TypeError, ValueError):
            v = 13
        return max(8, min(24, v))

    def _font(self) -> QFont:
        f = QFont()
        try:
            f.setFamilies(["Cascadia Mono", "Consolas", "Microsoft YaHei UI", "DejaVu Sans Mono"])
        except Exception:
            f.setFamily("Consolas")
        f.setStyleHint(QFont.Monospace)
        f.setFixedPitch(True)
        f.setPixelSize(self._font_px())
        f.setBold(True)
        return f

    def _on_config(self) -> None:
        self.setWindowOpacity(window_opacity())
        self.rebuild_items()
        if self.config.get("taskbar_mode", False):
            self.show_bar()
        else:
            self.hide()
            self._log("config_disabled")

    def _on_quotes(self, quotes: dict) -> None:
        self._quotes.update(quotes or {})
        self.rebuild_items()

    def _selected_codes(self) -> list[str]:
        if hasattr(self.config, "taskbar_stocks"):
            return list(self.config.taskbar_stocks())
        configured = self.config.get("taskbar_stocks", None)
        if isinstance(configured, list):
            return [c for c in configured if c in set(self.config.watchlist())][:10]
        return self.config.watchlist()[:10]

    def rebuild_items(self) -> None:
        items = []
        for code in self._selected_codes():
            q = self._quotes.get(code)
            name = getattr(q, "name", "") or code
            pct = getattr(q, "pct_text", "")
            color = quote_color(getattr(q, "change_pct", 0.0)) if q else tokens()["foreground"]
            items.append((f"{name}  {pct}".strip(), color))
        self._items = items or [("右键添加滚动股票", tokens()["muted_foreground"])]
        self._current = self._current % len(self._items)
        if self.isVisible() and not self._collapsed:
            self._place_in_taskbar()
        self.update()

    # ---------- 尺寸：宽度刚好满足信息 ----------
    def _content_width(self) -> int:
        try:
            fm = QFontMetricsF(self._font())
            widest = max((fm.horizontalAdvance(txt) for txt, _ in self._items), default=60.0)
        except Exception:
            widest = 120.0
        return int(max(64, min(360, round(widest) + self.PAD_X * 2)))

    def _bar_height(self, task_h: int) -> int:
        px = self._font_px()
        want = max(22, px + 10)
        if task_h > 0:
            want = min(want, task_h)
        return int(want)

    # ---------- 滚动 ----------
    def _scroll(self) -> None:
        # 悬停暂停、折叠暂停、单只无需滚动
        if not self.isVisible() or self._collapsed or self._hover:
            return
        if len(self._items) <= 1:
            if self._sliding or self._slide:
                self._sliding = False
                self._slide = 0
                self.update()
            return
        h = max(1, self.height())
        if self._sliding:
            # 当前行向上移出、下一行从下方进入，动画结束后切换当前行
            self._slide = min(float(h), self._slide + self._slide_step)
            if self._slide >= h:
                self._slide = 0.0
                self._sliding = False
                self._tick = 0
                self._current = (self._current + 1) % len(self._items)
            self.update()
        else:
            self._tick += 1
            if self._tick >= self.HOLD_TICKS:
                self._tick = 0
                self._sliding = True
                self._slide = 0.0
                self._slide_step = max(1.0, float(h) / float(self.SLIDE_TICKS))
                self.update()

    def paintEvent(self, event):
        if self._collapsed:
            return
        t = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        # 无色透明：不绘制底板/描边，只画文字
        p.setClipRect(self.rect().adjusted(2, 0, -2, 0))
        p.setFont(self._font())
        fm = p.fontMetrics()
        base = int((self.height() - fm.height()) / 2 + fm.ascent())
        cur = self._items[self._current]
        nxt = self._items[(self._current + 1) % len(self._items)]
        if self._sliding or self._slide:
            # 向上滚动：cur 从中间移出顶部，nxt 从底部进入中间
            p.setPen(QColor(cur[1]))
            p.drawText(self.PAD_X, int(round(base - self._slide)), cur[0])
            p.setPen(QColor(nxt[1]))
            p.drawText(self.PAD_X, int(round(base + self.height() - self._slide)), nxt[0])
        else:
            p.setPen(QColor(cur[1]))
            p.drawText(self.PAD_X, base, cur[0])
        p.end()

    # ---------- 悬停暂停 ----------
    def enterEvent(self, event):
        self._hover = True
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        super().leaveEvent(event)

    # ---------- 右键：录入 / 删除滚动股票 ----------
    @staticmethod
    def _label_for(code: str, quotes: dict) -> str:
        q = quotes.get(code)
        name = getattr(q, "name", "") if q is not None else ""
        return f"{name}  {code}".strip()

    def _show_context_menu(self, pos) -> None:
        from app.ui.watch_groups import AppMenu, GroupInputDialog
        menu = AppMenu(self, opacity=window_opacity())
        actions = {}
        current = list(self._selected_codes())
        wl = list(self.config.watchlist())
        addable = [c for c in wl if c not in current]

        add_sub = menu.addMenu("＋ 添加滚动股票")
        empty = True
        if len(current) < 10:
            for code in addable:
                act = add_sub.addAction(self._label_for(code, self._quotes))
                actions[act] = ("add", code)
                empty = False
            act_in = add_sub.addAction("手动输入股票代码…")
            actions[act_in] = ("input", "")
            empty = False
        if empty:
            act = add_sub.addAction("已达 10 只上限" if len(current) >= 10 else "股票池已全部加入")
            act.setEnabled(False)

        rem_sub = menu.addMenu("－ 移除滚动股票")
        if current:
            for code in current:
                act = rem_sub.addAction(self._label_for(code, self._quotes))
                actions[act] = ("remove", code)
        else:
            act = rem_sub.addAction("（暂无滚动股票）")
            act.setEnabled(False)

        menu.addSeparator()
        act_clear = menu.addAction("清空滚动名单")
        act_clear.setEnabled(bool(current))
        actions[act_clear] = ("clear", "")
        act_manage = menu.addAction("打开主窗口管理股票…")
        actions[act_manage] = ("window", "")

        chosen = menu.exec(self.mapToGlobal(pos))
        self.force_topmost()
        if chosen is None:
            return
        kind, code = actions.get(chosen, ("", ""))
        if kind == "add":
            ok, msg = self.config.toggle_taskbar_stock(code, True)
            if not ok:
                self._log(f"add_failed:{msg}")
                return
            self._after_stock_change()
        elif kind == "input":
            text, accepted = GroupInputDialog.ask(self, "添加滚动股票", "输入股票代码（如 600519 / sh600519）")
            if not accepted:
                return
            code = normalize_code(text)
            if not code:
                self._log("invalid_code")
                return
            if code not in set(self.config.watchlist()):
                ok, msg = self.config.add_stock(code, to_all=False)
                if not ok and code not in set(self.config.watchlist()):
                    self._log(f"add_stock_failed:{msg}")
                    return
            ok, msg = self.config.toggle_taskbar_stock(code, True)
            if not ok:
                self._log(f"add_failed:{msg}")
                return
            self._after_stock_change()
        elif kind == "remove":
            self.config.toggle_taskbar_stock(code, False)
            self._after_stock_change()
        elif kind == "clear":
            self.config.data["taskbar_stocks"] = []
            self.config.save()
            self._after_stock_change()
        elif kind == "window":
            for w in QApplication.topLevelWidgets():
                if hasattr(w, "open_window_mode"):
                    w.open_window_mode()
                    break

    def _after_stock_change(self) -> None:
        """滚动名单变化后只刷新自身与托盘勾选，绝不影响窗口/悬浮模式。"""
        self.rebuild_items()
        if self.config.taskbar_mode():
            self.show_bar()
        self.force_topmost()
        self.stocks_changed.emit()

    # ---------- 双击折叠 / 展开（禁用拖动） ----------
    def mouseDoubleClickEvent(self, event: QMouseEvent):
        now = time.monotonic()
        if now - self._last_toggle < 0.32:
            return
        self._last_toggle = now
        if self._collapsed:
            self._collapsed = False
            self._log("expand")
        else:
            self._collapsed = True
            self._slide = 0
            self._sliding = False
            self._tick = 0
            self._log("collapse_to_background")
        self._place_in_taskbar()
        self.update()

    def _place_in_taskbar(self) -> None:
        """把滚动条放进 Windows 任务栏矩形内（托盘区左侧），宽度贴合文字内容。"""
        task, tray = _win_taskbar_rects()
        scr = QApplication.primaryScreen().geometry()
        if task is None or task.width() <= 0 or task.height() <= 0:
            th = max(40, self._font_px() + 24)
            task = QRect(scr.left(), scr.bottom() - th + 1, scr.width(), th)
            tray = None
        if task.width() >= task.height():
            # 横向任务栏
            w = self._content_width()
            if tray is not None and tray.width() > 0:
                right_limit = tray.left() - 4
            else:
                right_limit = task.right() - 8
            x = max(task.left() + 2, min(int(right_limit - w), task.right() - w - 2))
            if self._collapsed:
                h = self.MINI_H
                y = task.bottom() - h + 1
            else:
                h = self._bar_height(task.height())
                y = task.top() + max(0, (task.height() - h) // 2)
            self.setFixedSize(int(w), int(h))
            self.setGeometry(int(x), int(y), int(w), int(h))
        else:
            # 竖向任务栏
            w = min(int(task.width()), self._content_width())
            if self._collapsed:
                h = self.MINI_H
            else:
                h = self._bar_height(min(int(task.height()), 220))
            x = task.right() - w + 1
            y = task.bottom() - h - 8
            self.setFixedSize(int(w), int(h))
            self.setGeometry(int(x), int(y), int(w), int(h))

    def force_topmost(self) -> None:
        """重新压到任务栏之上（不激活、不改变位置尺寸）。"""
        if not self.isVisible():
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            # HWND_TOPMOST + NOSIZE|NOMOVE|NOACTIVATE|SHOWWINDOW，确保压在任务栏之上
            ctypes.windll.user32.SetWindowPos(
                hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
        except Exception:
            pass

    def _is_covered(self) -> bool:
        """窗口中心点当前是否被其它窗口（通常是系统任务栏）盖住。"""
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            hwnd = int(self.winId())
            r = wintypes.RECT()
            if not u.GetWindowRect(hwnd, ctypes.byref(r)):
                return False
            pt = wintypes.POINT((r.left + r.right) // 2, (r.top + r.bottom) // 2)
            top = u.WindowFromPoint(pt)
            return bool(top) and int(top) != hwnd
        except Exception:
            return False

    def _watch_topmost(self) -> None:
        if not self.isVisible():
            return
        try:
            popup = QApplication.activePopupWidget()
            if popup is not None and popup.geometry().intersects(self.geometry()):
                return  # 弹层确实盖住滚动条时不抢层级
            if QApplication.activeModalWidget() is not None:
                return  # 模态对话框打开期间不抢层级
        except Exception:
            pass
        if self._is_covered():
            self.force_topmost()

    def show_bar(self) -> None:
        self._place_in_taskbar()
        self.show()
        self.raise_()
        self.force_topmost()

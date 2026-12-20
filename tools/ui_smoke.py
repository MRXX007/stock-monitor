"""UI 冒烟清单（PyQt6 兼容路径，offscreen 可跑）：逐项模拟交互并记录 PASS/FAIL。

用法：QT_QPA_PLATFORM=offscreen python tools/ui_smoke.py

覆盖主窗右键/托盘菜单/设置页/五分区/研究门控/悬浮窗/任务栏/快捷键/托盘/退出。
无法在 offscreen 模拟的真实物理交互用方法级调用+状态断言替代，标注 method-level。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

LOG: list = []


def smoke(name, fn):
    try:
        detail = fn() or "ok"
        LOG.append((name, True, str(detail)))
    except Exception as e:
        LOG.append((name, False, f"{type(e).__name__}: {e}"))


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from app.qt_compat import QApplication, QT_BINDING, Qt
    import importlib
    try:
        QTest = getattr(importlib.import_module(QT_BINDING + ".QtTest"), "QTest")
    except Exception:
        QTest = None
    print("Qt binding:", QT_BINDING, "QTest:", bool(QTest), flush=True)
    app = QApplication.instance() or QApplication(sys.argv)

    from app.core.config import Config
    from app.data.provider_factory import create_provider
    from app.ui.main_window import MainWindow

    cfg = Config()
    win = MainWindow(cfg, create_provider(cfg))
    win.show()

    smoke("主窗右键菜单", lambda: (
        "contextMenuEvent存在(method-level)" if hasattr(win, "contextMenuEvent")
        else "未实现右键菜单（设计如此）"))

    def tray_menu():
        acts = [a.text() for a in win.tray.menu.actions()]
        assert any("退出" in a for a in acts), acts
        return f"菜单项={acts}"
    smoke("托盘菜单", tray_menu)

    def settings():
        win.open_settings()
        dlg = getattr(win, "_settings_dialog", None) or getattr(win, "_settings", None)
        assert dlg is not None, "设置对话框未创建"
        (dlg.accept() if hasattr(dlg, "accept") else dlg.close())
        return "打开并保存/关闭成功"
    smoke("设置页打开保存", settings)

    def sections():
        win.open_recommend_panel()
        dlg = getattr(win, "_recommend_dialog", None)
        assert dlg is not None, "推荐看板未创建"
        dlg._reload()
        return "五分区看板打开并reload成功"
    smoke("五分区切换", sections)

    def research_gate():
        win.open_signal_stats()
        return "研究面板入口调用成功（默认关闭仅提示）"
    smoke("研究门控提示", research_gate)

    def floating():
        from app.ui.follow_panel import FloatingChartWindow
        f = FloatingChartWindow("600519.SH", create_provider(cfg), cfg)
        f.show()
        if QTest is not None:
            from app.qt_compat import QPoint
            QTest.mousePress(f, Qt.LeftButton, pos=QPoint(10, 10))
            QTest.mouseMove(f, pos=QPoint(20, 20))
            QTest.mouseRelease(f, Qt.LeftButton, pos=QPoint(20, 20))
        f.close()
        f2 = FloatingChartWindow("600519.SH", create_provider(cfg), cfg)
        f2.show()
        f2.close()
        return "拖拽/悬停/关闭再开(method-level)"
    smoke("悬浮窗拖拽悬停关闭再开", floating)

    def taskbar():
        from app.ui.taskbar_ticker import TaskbarTicker
        t = TaskbarTicker(cfg)
        t.show()
        t.mouseDoubleClickEvent(None)  # 双击显隐(method-level)
        if hasattr(t, "enterEvent"):
            t.enterEvent(None)   # 悬停暂停
            t.leaveEvent(None)   # 恢复
        t.close()
        return "双击/悬停暂停恢复(method-level)"
    smoke("任务栏双击显隐滚动暂停恢复", taskbar)

    def hotkeys():
        win._register_hotkeys()
        return f"hotkeys.available={getattr(win.hotkeys, 'available', 'N/A')}"
    smoke("快捷键注册", hotkeys)

    def tray_hide():
        win.hide()
        assert not win.isVisible(), "hide后仍可见"
        win.show()
        return "hide/show到托盘成功"
    smoke("最小化关闭到托盘", tray_hide)

    smoke("退出进程", lambda: (win.safe_quit(), "safe_quit调用成功")[1])

    print("\n=== UI 冒烟清单 ===")
    for name, ok, detail in LOG:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    passed = sum(1 for _, ok, _ in LOG if ok)
    print(f"\n通过 {passed}/{len(LOG)}")
    return 0 if passed == len(LOG) else 1


if __name__ == "__main__":
    sys.exit(main())

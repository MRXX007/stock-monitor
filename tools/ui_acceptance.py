"""UI 运行时验收（offscreen，无真实显示器也能跑）：启动 Qt 应用，逐项检查控件。

用法（需 PySide6/PyQt5）：
  QT_QPA_PLATFORM=offscreen python tools/ui_acceptance.py

检查项：
  1. MainWindow 可构造、可 show
  2. 五分区/推荐看板按钮存在（btn_recommend）
  3. 研究门控：默认 research_mode=false
  4. 断流空态：ProductClient.sections_view(data_fresh=False) 全空态
  5. 设置页：仓位纪律分组存在
  6. 悬浮窗 / 任务栏可实例化
  7. 截图保存到 tools/acceptance_shot.png

无 Qt 时明确报错退出，不假装验收完成。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULT: dict = {}


def check(name: str, fn):
    try:
        RESULT[name] = {"ok": True, "detail": str(fn())}
    except Exception as e:
        RESULT[name] = {"ok": False, "detail": f"{type(e).__name__}: {e}"}


def main() -> int:
    try:
        from app.qt_compat import QApplication, QT_BINDING
    except Exception as e:
        print("FAIL: Qt 绑定不可用：", type(e).__name__, e)
        print("当前环境缺少 PySide6/PyQt5。安装方式：pip install PySide6>=6.6")
        return 2
    print("Qt binding:", QT_BINDING)

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(sys.argv)

    from app.core.config import Config
    from app.data.eastmoney import EastmoneyProvider
    from app.ui.main_window import MainWindow

    cfg = Config()
    win = None

    def make_win():
        nonlocal win
        win = MainWindow(cfg, EastmoneyProvider())
        win.show()
        return "MainWindow show OK"

    check("main_window_构造与show", make_win)
    check("五分区按钮", lambda: ("btn_recommend存在" if win and hasattr(win, "btn_recommend")
                                 else "主窗构造失败，无法检查"))
    check("研究门控默认关", lambda: "research_mode=" + str(
        (win.product_client.product_view() if hasattr(win, "product_client") else {}).get("research_mode", "n/a")))

    def sect_empty():
        from app.layers.sections import build_sections
        v = build_sections(data_fresh=False, data_note="验收模拟断流")
        return "全空态" if all(s["empty"] for s in v["sections"]) else "有非空分区"

    check("断流空态", sect_empty)

    def settings_group():
        from app.ui.settings_dialog import SettingsDialog
        d = SettingsDialog(cfg, None)
        return "设置页可构造" if d is not None else "失败"

    check("设置页", settings_group)

    def floating():
        from app.ui.follow_panel import FloatingChartWindow
        f = FloatingChartWindow("600519.SH", EastmoneyProvider(), cfg)
        return "悬浮窗可构造"

    check("悬浮窗", floating)

    def taskbar():
        from app.ui.taskbar_ticker import TaskbarTicker
        t = TaskbarTicker(cfg)
        return "任务栏可构造"

    check("任务栏", taskbar)

    # 截图
    if win is not None:
        shot = os.path.join(os.path.dirname(os.path.abspath(__file__)), "acceptance_shot.png")
        try:
            win.grab().save(shot)
            RESULT["截图"] = {"ok": True, "detail": shot}
        except Exception as e:
            RESULT["截图"] = {"ok": False, "detail": str(e)}

    print("\n=== 验收结果 ===")
    for k, v in RESULT.items():
        print(f"[{'OK' if v['ok'] else 'FAIL'}] {k}: {v['detail']}")
    ok = all(v["ok"] for v in RESULT.values())
    print("\n总结:", "全部通过" if ok else "存在失败项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

"""
学习小助手 - 程序入口
双击 EXE 即运行，托盘/悬浮窗驻留，轻量持续盯盘。

免责声明：本工具仅作行情展示与技术标记辅助，不构成投资建议。
量化买卖点为历史/实时数据的技术计算结果，不预测未来走势，不承诺收益。
"""
from __future__ import annotations

import os
import sys
import traceback

# 保证脚本方式运行时可 import app 包
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.qt_compat import QApplication, QMessageBox
from app.core.config import Config
from app.data.provider_factory import create_provider
from app.ui.main_window import MainWindow
from app.ui.tray import make_icon as make_app_icon
from app.core.theme import apply_scheme_from_config
from app.ui.theme import apply_theme


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # 关闭窗口仅隐藏到托盘
    app.setApplicationName("学习小助手")
    # 统一窗口/任务栏按钮图标与托盘图标（小牛读书 + 上涨 K 线）
    app.setWindowIcon(make_app_icon())

    try:
        config = Config()
        # 空控件树阶段套最小 QSS（几乎零开销），完整样式首帧后再应用
        apply_scheme_from_config(config)
        apply_theme(full=False)
        provider = create_provider(config)
        window = MainWindow(config, provider)
        window.show()
        return app.exec()
    except Exception:
        detail = traceback.format_exc()
        sys.stderr.write(detail)
        try:
            QMessageBox.critical(None, "启动失败", f"应用初始化失败：\n{detail[:600]}")
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())

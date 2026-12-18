"""对话框工具：Modal 基类（Libra 组件契约）与统一消息框。

背景：主窗口为无边框 + 始终置顶（WindowStaysOnTopHint），
普通 QDialog 会被主窗口盖住。所有弹窗统一继承 components.Modal：
  - 仅 sm / md / lg 三档尺寸（禁止自定义 width）；
  - 置顶 + 居中父窗 + Esc 关闭；
  - 表面令牌与主面板一致（全局 QSS）。
"""
from __future__ import annotations

from app.qt_compat import QMessageBox, Qt
from app.ui.components import MODAL_SIZES, Modal

# 兼容旧名称：一律使用 Modal（sm / md / lg）
TopMostDialog = Modal


def message_box(parent, title: str, text: str, level: str = "info") -> None:
    """置顶消息框，避免被主窗口覆盖。level: info / warn / error。"""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon({
        "warn": QMessageBox.Warning,
        "error": QMessageBox.Critical,
    }.get(level, QMessageBox.Information))
    box.setStandardButtons(QMessageBox.Ok)
    try:
        box.setWindowFlags(Qt.Dialog)
    except Exception:
        pass
    box.exec()

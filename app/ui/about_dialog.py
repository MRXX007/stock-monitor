"""关于页（Libra Modal · sm）：版本与免责声明。"""
from __future__ import annotations

from app.core.theme import SPACE
from app.qt_compat import QVBoxLayout, QLabel, QHBoxLayout
from app.ui.components import Button, Modal

APP_NAME = "学习小助手"
APP_VERSION = "2.2"


class AboutDialog(Modal):
    def __init__(self, parent=None):
        super().__init__(parent, title=f"关于 {APP_NAME}", size="sm")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE["6"], SPACE["6"], SPACE["6"], SPACE["6"])
        lay.setSpacing(SPACE["2"])

        title = QLabel(APP_NAME)
        title.setObjectName("dlgTitle")
        lay.addWidget(title)
        ver = QLabel(f"版本 {APP_VERSION} · 深色终端风格股票盯盘面板")
        ver.setObjectName("subInfo")
        lay.addWidget(ver)

        body = QLabel(
            "功能：自选股/指数盯盘（支持按名称检索添加）、分时与日K走势、量化买卖点标注、"
            "涨跌预警、算法提醒与反馈优化、滚动行情条、多源热备与速度优先。\n\n"
            "数据源：东方财富 / 腾讯 / 同花顺 / 新浪 / 可选知识库。\n\n"
            "配色：设置中可在「经典红涨绿跌」与「黑白学习模式」间切换，"
            "黑白模式下涨跌与图表均为灰阶显示。\n\n"
            "免责声明：本工具仅作行情展示与技术标记辅助，不构成投资建议；"
            "量化买卖点为技术指标的机械计算结果，不预测走势、不承诺收益。"
        )
        body.setObjectName("txtBody")
        body.setWordWrap(True)
        lay.addWidget(body)

        row = QHBoxLayout()
        row.setSpacing(SPACE["2"])
        row.addStretch(1)
        btn = Button("确定", variant="primary")
        btn.setFixedHeight(36)
        btn.setFixedWidth(96)
        btn.clicked.connect(self.accept)
        row.addWidget(btn)
        lay.addLayout(row)

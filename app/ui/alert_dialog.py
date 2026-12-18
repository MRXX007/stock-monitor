"""预警阈值设置对话框（Libra Modal · sm）：复选 + 数值输入 + 统一按钮。"""
from __future__ import annotations

from app.core.theme import SPACE
from app.qt_compat import (
    QFormLayout, QLabel, QVBoxLayout, QHBoxLayout,
)
from app.ui.components import Button, Checkbox, DecimalInput, Modal


class AlertDialog(Modal):
    def __init__(self, code: str, up=None, down=None, enabled=True, algo_alert=True, parent=None):
        super().__init__(parent, title=f"预警设置 · {code}", size="sm")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE["4"], SPACE["4"], SPACE["4"], SPACE["4"])
        lay.setSpacing(SPACE["3"])

        head = QLabel(f"预警设置  ·  {code}")
        head.setObjectName("dlgTitle")
        lay.addWidget(head)

        form = QFormLayout()
        form.setSpacing(SPACE["2"])
        self.chk_enabled = Checkbox("启用该股预警", bool(enabled))
        self.spin_up = DecimalInput(float(up) if up is not None else 3.0, -20, 20, suffix=" %")
        self.spin_down = DecimalInput(float(down) if down is not None else -3.0, -20, 20, suffix=" %")
        self.chk_up = Checkbox("上涨达阈值提醒", up is not None)
        self.chk_down = Checkbox("下跌达阈值提醒", down is not None)
        self.chk_algo = Checkbox("算法识别到买卖点时自动提醒（记录并跟踪结果）", bool(algo_alert))

        form.addRow(self.chk_enabled)
        form.addRow("上涨阈值", self.spin_up)
        form.addRow(self.chk_up)
        form.addRow("下跌阈值", self.spin_down)
        form.addRow(self.chk_down)
        form.addRow(self.chk_algo)
        lay.addLayout(form)

        tip = QLabel("涨跌幅达阈值时托盘气泡提醒；开启算法提醒后，出现买卖点会推送提醒并记录决策，"
                     "自动跟踪结果优化参数。")
        tip.setObjectName("subInfo")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        btns = QHBoxLayout()
        btns.setSpacing(SPACE["2"])
        btns.addStretch(1)
        cancel = Button("取消", variant="ghost")
        ok = Button("保存", variant="primary")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)

    def values(self):
        up = self.spin_up.value() if self.chk_up.isChecked() else None
        down = self.spin_down.value() if self.chk_down.isChecked() else None
        return up, down, self.chk_enabled.isChecked(), self.chk_algo.isChecked()

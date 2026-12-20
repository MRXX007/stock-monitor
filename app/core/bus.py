"""全局信号总线：跨模块解耦通信（Qt 单例 QObject）。"""
from __future__ import annotations

from app.qt_compat import QObject, Signal


class SignalBus(QObject):
    quotes_updated = Signal(dict)        # {code: Quote}
    indices_updated = Signal(dict)
    period_changes_updated = Signal(dict)  # {code: (p5, p10, p20)}，None 表示数据不足
    status_changed = Signal(str, str)    # level, message  (ok/warn/error)
    alert_triggered = Signal(object)     # AlertEvent（涨跌阈值预警）
    signal_alert_triggered = Signal(object)  # DecisionRecord（算法买卖点提醒）
    recommendations_updated = Signal(list)    # v3：横截面推荐 Top-N（dict 列表）
    leading_signal_detected = Signal(list)    # v4：领先预警 watch/trigger（dict 列表）
    rapid_alert_triggered = Signal(object)   # RapidAlert（自选股 5 分钟异动提醒）
    feedback_updated = Signal()          # 决策结果/优化记录更新
    request_open_chart = Signal(str)     # code
    config_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)


_bus: SignalBus | None = None


def bus() -> SignalBus:
    global _bus
    if _bus is None:
        _bus = SignalBus()
    return _bus

"""轻量数据模型（dataclass，无第三方依赖）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class KLinePoint:
    """日K线数据点：真实开高低收 + 成交量 + 日期。"""
    date: str
    open: float
    close: float
    high: float
    low: float
    volume: float = 0.0
    amount: float = 0.0
    change_pct: float = 0.0


@dataclass
class Quote:
    code: str
    name: str = ""
    price: float = 0.0
    prev_close: float = 0.0
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    change: float = 0.0
    change_pct: float = 0.0
    volume: float = 0.0          # 手
    amount: float = 0.0          # 元
    turnover: float = 0.0        # 换手率 %
    decimals: int = 2
    time: str = ""
    status: str = "ok"           # ok / error / stale
    message: str = ""

    @property
    def color(self) -> str:
        from app.core.theme import quote_color
        return quote_color(self.change_pct)

    @property
    def price_text(self) -> str:
        return f"{self.price:.{self.decimals}f}"

    @property
    def pct_text(self) -> str:
        sign = "+" if self.change_pct > 0 else ""
        return f"{sign}{self.change_pct:.2f}%"


@dataclass
class MinutePoint:
    time: str            # "09:30"
    price: float
    avg: float           # 均价线
    volume: float        # 成交量(增量)
    volume_type: str = "incremental"  # incremental / cumulative（provider 声明）
    quality: str = "ok"               # ok / degraded（均价或量口径异常）
    # v4：分钟 OHLC / 成交额（东财 trends2 已返回，旧 provider 未保留；缺省 0 时兼容）
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    amount: float = 0.0


@dataclass
class TradeSignal:
    index: int
    time: str
    kind: str            # "buy" / "sell"
    price: float
    score: float         # 0~100 信号强度
    reason: str          # 悬浮显示的判断原因
    factors: List[str] = field(default_factory=list)   # 触发因子 key 列表（供反馈优化归因）
    # v2：交易计划字段（缺省保持旧调用兼容）
    regime: str = ""              # up / down / range
    location: str = ""            # low / mid / high
    atr: float = 0.0
    atr_pct: float = 0.0
    stop_price: float = 0.0
    target_price: float = 0.0
    confidence: float = 0.0
    # v3：可解释推荐字段（旧记录读取时自动取默认值）
    contributions: dict = field(default_factory=dict)  # 主因及贡献占比
    explain: dict = field(default_factory=dict)        # 结构化解释
    families: List[str] = field(default_factory=list)  # 共振的独立因子族


@dataclass
class ChartData:
    code: str
    name: str = ""
    prev_close: float = 0.0
    points: List[MinutePoint] = field(default_factory=list)
    klines: List["KLinePoint"] = field(default_factory=list)   # 日K模式使用
    signals: List[TradeSignal] = field(default_factory=list)
    status: str = "ok"
    message: str = ""


@dataclass
class AlertEvent:
    code: str
    name: str
    kind: str            # "up" / "down"
    threshold: float
    price: float
    change_pct: float
    time: str

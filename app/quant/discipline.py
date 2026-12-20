"""交易纪律引擎（纯计算，无 GUI / 无 I/O）。

设计哲学：
  散户亏钱的主因不是预测不准，而是——追高、满仓、不止损、频繁交易、情绪化。
  本模块不预测涨跌，只做一件事：把明显的纪律错误挡在门外。

它回答三个问题：
  1. 该不该买？（趋势过滤 + 追高拦截 + 冷静期）
  2. 买多少？（固定风险预算法仓位，而不是凭感觉）
  3. 该不该走？（止损 / 止盈 / 时间止损 / 移动止损）

所有输出都是"参考",不构成投资建议，不自动下单。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


@dataclass
class RiskProfile:
    """个人风险参数（全部保守默认值，用户可调）。"""
    max_position_pct: float = 20.0      # 单票最大仓位占比
    max_total_pct: float = 70.0         # 总仓位上限（留 30% 现金）
    risk_per_trade_pct: float = 1.0     # 单笔最大风险占总资金比例
    stop_loss_pct: float = 5.0          # 默认止损幅度
    take_profit_pct: float = 10.0       # 默认止盈幅度
    cooldown_minutes: int = 30          # 卖出后同股再买的冷静期
    max_trades_per_day: int = 3         # 每日最多交易次数
    max_consecutive_losses: int = 3     # 连亏几次强制停手
    avoid_chase_pct: float = 3.0        # 距日内低点涨幅超过该值视为追高
    min_trend_score: float = 0.0        # 趋势最低要求

    @classmethod
    def from_config(cls, raw: Optional[Dict[str, Any]]) -> "RiskProfile":
        if not isinstance(raw, dict):
            return cls()
        p = cls()
        for k, v in raw.items():
            if not hasattr(p, k):
                continue
            try:
                cur = getattr(p, k)
                setattr(p, k, type(cur)(v))
            except (TypeError, ValueError):
                continue
        return p


@dataclass
class Decision:
    action: str              # allow / warn / block
    reason: str
    suggested_pct: float = 0.0   # 建议仓位占比
    stop_price: float = 0.0
    target_price: float = 0.0


@dataclass
class TradeLog:
    code: str
    time: str
    kind: str                # buy / sell
    price: float
    pnl_pct: float = 0.0


class DisciplineEngine:
    """纪律检查器：无状态判断 + 有状态风控（按日/按股）。"""

    def __init__(self, profile: Optional[RiskProfile] = None):
        self.profile = profile or RiskProfile()
        self._last_sell_ts: Dict[str, float] = {}
        self._day = ""
        self._trades_today = 0
        self._consecutive_losses = 0
        self._positions: Dict[str, float] = {}   # code -> 仓位占比

    def new_day(self, day: str) -> None:
        if day != self._day:
            self._day = day
            self._trades_today = 0

    # ---------- 买入纪律 ----------
    def check_buy(self, code: str, price: float, now_min: float,
                  day_high: float, day_low: float, trend_score: float = 0.5,
                  total_pct: float = 0.0) -> Decision:
        p = self.profile
        # 1. 连续亏损熔断
        if self._consecutive_losses >= p.max_consecutive_losses:
            return Decision("block", f"已连续亏损 {self._consecutive_losses} 次，强制停手")
        # 2. 每日交易次数
        if self._trades_today >= p.max_trades_per_day:
            return Decision("block", f"今日交易已达 {p.max_trades_per_day} 次上限")
        # 3. 冷静期
        last = self._last_sell_ts.get(code)
        if last is not None and now_min - last < p.cooldown_minutes:
            return Decision("block", f"卖出后冷静期未过（{p.cooldown_minutes} 分钟）")
        # 4. 追高拦截
        span = max(day_high - day_low, price * 0.001)
        pos = (price - day_low) / span
        if pos * 100 >= (100.0 - p.avoid_chase_pct) and day_high > day_low:
            return Decision("warn", "价格处于日内高位，追高风险大，建议等待回踩",
                            suggested_pct=p.max_position_pct / 2.0)
        # 5. 趋势过滤
        if trend_score < p.min_trend_score:
            return Decision("warn", "趋势评分低于要求， Reduce 仓位",
                            suggested_pct=p.max_position_pct / 2.0)
        # 6. 总仓位
        if total_pct >= p.max_total_pct:
            return Decision("block", f"总仓位已达 {p.max_total_pct:.0f}% 上限，保留现金")
        # 7. 固定风险预算法仓位
        suggested = min(
            p.max_position_pct,
            p.risk_per_trade_pct / max(p.stop_loss_pct, 0.5) * 100.0,
            p.max_total_pct - total_pct,
        )
        stop = price * (1 - p.stop_loss_pct / 100.0)
        target = price * (1 + p.take_profit_pct / 100.0)
        return Decision("allow", "纪律检查通过，可小仓试错",
                        suggested_pct=round(suggested, 2),
                        stop_price=round(stop, 3), target_price=round(target, 3))

    # ---------- 卖出纪律 ----------
    def check_exit(self, code: str, entry: float, price: float,
                   peak: float, holding_min: int,
                   max_holding_min: int = 240) -> Decision:
        p = self.profile
        ret = (price / entry - 1.0) * 100.0 if entry > 0 else 0.0
        # 1. 止损（硬）
        if ret <= -p.stop_loss_pct:
            return Decision("block", f"触发硬止损 {ret:+.2f}%，必须离场")
        # 2. 移动止损：从最高点回撤超过止损幅度一半
        if peak > entry:
            drawdown = (peak - price) / peak * 100.0
            if drawdown >= p.stop_loss_pct / 2.0 and ret > 0:
                return Decision("warn", f"从高点回撤 {drawdown:.2f}%，建议保住利润")
        # 3. 止盈
        if ret >= p.take_profit_pct:
            return Decision("allow", f"达到止盈 {ret:+.2f}%，可分批了结")
        # 4. 时间止损：持有过久且无利润
        if holding_min >= max_holding_min and abs(ret) < 1.0:
            return Decision("warn", "持有时间过长且无进展，考虑释放资金")
        return Decision("allow", "继续持有，严格执行既定止损")

    # ---------- 记录 ----------
    def record_buy(self, code: str, pct: float, ts_min: float) -> None:
        self._trades_today += 1
        self._positions[code] = self._positions.get(code, 0.0) + pct

    def record_sell(self, code: str, pnl_pct: float, ts_min: float) -> None:
        self._trades_today += 1
        self._last_sell_ts[code] = ts_min
        self._positions.pop(code, None)
        if pnl_pct < 0:
            self._consecutive_losses += 1
        else:
            self._consecutive_losses = 0

    def status(self) -> Dict[str, Any]:
        return {
            "trades_today": self._trades_today,
            "consecutive_losses": self._consecutive_losses,
            "positions": dict(self._positions),
            "total_pct": round(sum(self._positions.values()), 2),
        }

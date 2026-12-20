"""独立风控护栏（纯计算，无 I/O / 无 Qt）：优先级高于打分信号。

三条硬规则，任一触发即强制降仓/空仓，打分信号不可覆盖：
  1. 市场宽度骤降：上涨家数占比低于阈值 → 强制空仓
  2. 个股极端波动率飙升：波动率分位 > 阈值 → 强制轻仓
  3. 模型滚动回撤超阈值：净值回撤 > 阈值 → 强制空仓并冷静

这是"独立风控"的核心：它不是打分的一部分，而是一票否决。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence


@dataclass
class GuardConfig:
    breadth_floor: float = 0.30        # 上涨家数占比低于此值 → 空仓
    breadth_lookback: int = 5          # 宽度骤降比较窗口
    breadth_drop: float = 0.20         # 宽度短期降幅超过此值 → 空仓
    vol_percentile_ceiling: float = 0.90  # 波动率分位超过此值 → 轻仓
    drawdown_ceiling: float = 8.0      # 滚动回撤(%)超过此值 → 空仓
    cooldown_bars: int = 5             # 回撤熔断后冷静根数


@dataclass
class GuardDecision:
    action: str          # allow / reduce / force_flat
    target_pct_cap: float   # 仓位上限（打分不得突破）
    reason: str
    triggered: List[str]


class RiskGuard:
    def __init__(self, config: Optional[GuardConfig] = None):
        self.config = config or GuardConfig()
        self._cooldown_left = 0
        self._equity_peak = 0.0
        self._history: List[Dict[str, Any]] = []

    def evaluate(self, breadth: float, breadth_history: Sequence[float],
                 vol_percentile: float, equity: float,
                 bar_index: int) -> GuardDecision:
        c = self.config
        triggers: List[str] = []
        cap = 100.0
        action = "allow"

        # 1. 市场宽度骤降
        if breadth < c.breadth_floor:
            triggers.append(f"市场宽度 {breadth:.0%} 低于 {c.breadth_floor:.0%}")
        if len(breadth_history) >= c.breadth_lookback:
            old = breadth_history[-c.breadth_lookback]
            if old - breadth >= c.breadth_drop:
                triggers.append(f"宽度骤降 {old - breadth:.0%}")
        if any("宽度" in t for t in triggers):
            return GuardDecision("force_flat", 0.0, "；".join(triggers), triggers)

        # 2. 个股极端波动率
        if vol_percentile > c.vol_percentile_ceiling:
            triggers.append(f"波动率分位 {vol_percentile:.0%} 过高")
            cap = min(cap, 10.0)
            action = "reduce"

        # 3. 滚动回撤熔断
        self._equity_peak = max(self._equity_peak, equity)
        if self._equity_peak > 0:
            dd = (self._equity_peak - equity) / self._equity_peak * 100.0
            if dd >= c.drawdown_ceiling:
                self._cooldown_left = c.cooldown_bars
                triggers.append(f"滚动回撤 {dd:.1f}% 超阈值")
        if self._cooldown_left > 0:
            self._cooldown_left -= 1
            triggers.append("回撤冷静期")
            return GuardDecision("force_flat", 0.0, "；".join(triggers), triggers)

        reason = "；".join(triggers) if triggers else "风控正常"
        return GuardDecision(action, cap, reason, triggers)

    def apply(self, target_pct: float, decision: GuardDecision) -> float:
        """把风控上限应用到打分仓位：打分永远不能越过护栏。"""
        return max(0.0, min(target_pct, decision.target_pct_cap))

    def status(self) -> Dict[str, Any]:
        return {"cooldown_left": self._cooldown_left,
                "equity_peak": round(self._equity_peak, 4)}

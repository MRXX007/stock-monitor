"""中长期底仓层（纯计算，无 I/O / 无 Qt / 无买卖指令）。

职责：低频调仓，决定底仓规模与候选池，为分时做T提供底仓。
标的：宽基/行业 ETF、高股息、景气与估值/盈利趋势、波动率预算。
输出：底仓比例建议 + 候选池状态 + 理由，仅为参考，不构成投资建议。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


@dataclass
class CoreConfig:
    max_core_pct: float = 60.0        # 底仓总上限
    volatility_budget: float = 0.20   # 年化波动率预算
    min_dividend_yield: float = 2.0   # 高股息筛选（%）
    max_rebalance_per_month: int = 2  # 低频调仓
    rebalance_band_pct: float = 5.0   # 偏离阈值滞回
    max_single_pct: float = 20.0      # 单票上限
    max_sector_pct: float = 30.0      # 单行业上限
    rebalance_cycle: str = "monthly"  # 调仓周期：monthly / quarterly
    min_holding_months: int = 3       # 最短持有期（低频）
    core_floor_pct: float = 15.0      # 底仓保留下限（不可侵蚀）


# 底仓池定义：仅宽基/行业ETF、高股息、景气龙头可入池；做T只能在池内底仓上进行。
CORE_UNIVERSE: Dict[str, Tuple[str, ...]] = {
    "broad_etf": ("沪深300ETF", "中证500ETF", "上证50ETF", "创业板ETF"),
    "sector_etf": ("医药ETF", "科技ETF", "消费ETF", "军工ETF"),
    "dividend": ("高股息组合", "银行龙头", "煤炭龙头", "电力龙头"),
    "trend": ("景气龙头组合",),
}


@dataclass
class CoreView:
    asset: str
    category: str                 # broad_etf / sector_etf / dividend / trend
    suggested_pct: float
    reason: str
    risk: str
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "asset": self.asset, "category": self.category,
            "suggested_pct": round(self.suggested_pct, 2),
            "reason": self.reason, "risk": self.risk, "data": self.data,
            "disclaimer": "参考信息，不构成投资建议",
        }


class CorePositionLayer:
    def __init__(self, cfg: Optional[CoreConfig] = None):
        self.cfg = cfg or CoreConfig()
        self._rebalances = 0
        self._month = ""

    def new_month(self, month: str) -> None:
        if month != self._month:
            self._month = month
            self._rebalances = 0

    def evaluate(self, asset: str, category: str, dividend_yield: float,
                 valuation_percentile: float, earnings_trend: float,
                 volatility: float, current_pct: float) -> CoreView:
        """valuation_percentile 0~1（低=低估），earnings_trend 为盈利趋势方向(-1~1)。"""
        c = self.cfg
        reasons = []
        risk = "估值/盈利/波动率数据为参考，可能滞后或失真"
        # 波动率预算：超出则降权
        vol_factor = max(0.2, min(1.0, c.volatility_budget / max(volatility, 0.01)))
        base = c.max_core_pct / 3.0 * vol_factor
        if category == "dividend" and dividend_yield >= c.min_dividend_yield:
            base += 5.0
            reasons.append(f"股息率 {dividend_yield:.1f}% 达筛选线")
        if category in ("broad_etf", "sector_etf") and valuation_percentile <= 0.4:
            base += 5.0
            reasons.append(f"估值分位 {valuation_percentile:.0%} 偏低")
        if earnings_trend > 0:
            base += 3.0
            reasons.append("盈利趋势向上")
        if volatility > c.volatility_budget * 1.5:
            base *= 0.6
            reasons.append("波动率超预算，降低权重")
        suggested = max(0.0, min(c.max_core_pct, round(base, 2)))
        # 单票上限裁剪
        if suggested > c.max_single_pct:
            suggested = c.max_single_pct
            reasons.append(f"触及单票上限 {c.max_single_pct}%")
        # 滞回：偏离不足不调
        if abs(suggested - current_pct) < c.rebalance_band_pct:
            suggested = current_pct
            reasons.append("偏离不足阈值，维持现状（滞回）")
        if self._rebalances >= c.max_rebalance_per_month:
            suggested = current_pct
            reasons.append("本月调仓次数已用尽")
        return CoreView(
            asset=asset, category=category, suggested_pct=suggested,
            reason="；".join(reasons) or "按波动率预算与基础权重配置",
            risk=risk,
            data={"volatility": volatility, "valuation_percentile": valuation_percentile,
                  "earnings_trend": earnings_trend, "dividend_yield": dividend_yield},
        )

    def record_rebalance(self) -> None:
        self._rebalances += 1

    @staticmethod
    def in_universe(asset: str, category: str = "") -> bool:
        """标的是否在底仓池内（宽基/行业ETF、高股息、景气龙头）。"""
        if category and category in CORE_UNIVERSE:
            return asset in CORE_UNIVERSE[category]
        return any(asset in members for members in CORE_UNIVERSE.values())

    def can_support_t(self, asset: str, held_pct: float, *, category: str = "") -> Tuple[bool, str]:
        """做T前置：仅在底仓池内且持有底仓的标的上允许做T。"""
        if not self.in_universe(asset, category):
            return False, "非底仓池标的，不做T"
        if held_pct <= 0:
            return False, "无底仓，不做T"
        if self.cfg.rebalance_cycle == "quarterly" and self._rebalances >= self.cfg.max_rebalance_per_month:
            # 季度调仓未到但已有仓位：不影响做T，仅提示
            return True, "底仓已建立，可做T（调仓额度已用尽不影响既有底仓）"
        return True, "底仓池内且持有底仓，可做T"

    def universe(self) -> Dict[str, Any]:
        return {k: list(v) for k, v in CORE_UNIVERSE.items()}

    def t_budget(self, held_pct: float, *, held_shares: float = 0.0) -> Dict[str, Any]:
        """做T额度分层：底仓保留下限 / 可做T额度 / 单票行业上限。

        硬约束：做T可用额度 = 当前持仓 - 底仓保留下限；做T失败只在可用额度内承担，
        不得侵蚀 core_floor（核心底仓）。
        """
        c = self.cfg
        floor = min(c.core_floor_pct, held_pct)  # 实际保留下限不超过当前持仓
        tradable_pct = max(0.0, held_pct - floor)
        tradable_pct = min(tradable_pct, c.max_single_pct)
        if held_shares > 0:
            tradable_shares = held_shares * (tradable_pct / held_pct) if held_pct > 0 else 0.0
        else:
            tradable_shares = -1.0  # 未提供股数
        return {
            "held_pct": round(held_pct, 2),
            "core_floor_pct": round(floor, 2),
            "t_tradable_pct": round(tradable_pct, 2),
            "t_tradable_shares": round(tradable_shares, 0),
            "max_single_pct": c.max_single_pct,
            "max_sector_pct": c.max_sector_pct,
            "anti_erosion": "做T失败只在可用额度内承担，不侵蚀核心底仓保留下限",
        }

    def rules(self) -> Dict[str, Any]:
        c = self.cfg
        return {
            "universe": self.universe(),
            "max_core_pct": c.max_core_pct,
            "max_single_pct": c.max_single_pct,
            "max_sector_pct": c.max_sector_pct,
            "core_floor_pct": c.core_floor_pct,
            "rebalance_cycle": c.rebalance_cycle,
            "min_holding_months": c.min_holding_months,
            "max_rebalance_per_month": c.max_rebalance_per_month,
            "rebalance_band_pct": c.rebalance_band_pct,
            "note": "底仓低频调仓，为做T提供底仓；无底仓不提示做T",
        }

    def status(self) -> Dict[str, Any]:
        return {"month": self._month, "rebalances": self._rebalances,
                "max_per_month": self.cfg.max_rebalance_per_month,
                "cycle": self.cfg.rebalance_cycle}

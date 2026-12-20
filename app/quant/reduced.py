"""减法版框架：场景开关 + 降换手 + 风控滞回（纯计算，无 I/O / 无 Qt）。

相对原框架只做三件事，不新增因子、不调参求正收益：
  1. 场景开关：仅 uptrend 允许主动信号（趋势+资金）；range/downtrend 强制空仓，
     只输出仓位纪律提示，不产生交易。
  2. 降换手：最小持有期、连续 N 根同向确认、得分滞回（档位变化不足不调仓）。
  3. 风控滞回：触发/解除阈值分离 + 最小冷静期 + 状态机，避免同一回撤线反复触发。

口径与 app/quant/attribution.py 完全一致（同样数据、成本、预热、统计口径），
便于逐项对比。本模块不修改原框架，也不修改任何测试。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.models import KLinePoint
from app.quant.factors import FactorCalculator
from app.quant.risk_guard import RiskGuard
from app.quant.scoring import DynamicScorer, detect_scenario

SCENARIOS = ("uptrend", "downtrend", "range")
ACTIVE_SCENARIOS = ("uptrend",)   # 唯一允许主动信号的场景


@dataclass
class ReducedConfig:
    # 场景开关
    active_scenarios: Tuple[str, ...] = ACTIVE_SCENARIOS
    # 降换手
    min_holding_bars: int = 5          # 最小持有期
    confirm_bars: int = 3              # 连续同向确认根数
    score_hysteresis: float = 10.0     # 档位变化滞回（百分点），不足不调仓
    # 风控滞回（状态机）
    guard_trigger_dd: float = 0.08     # 回撤触发阈值 8%
    guard_release_dd: float = 0.04     # 回撤解除阈值 4%
    guard_cooldown_bars: int = 5       # 触发后最小冷静期
    guard_vol_trigger: float = 0.90    # 波动率分位触发
    guard_vol_release: float = 0.80    # 波动率分位解除
    guard_breadth_trigger: float = 0.30
    guard_breadth_release: float = 0.45
    # 成本（与归因报告一致）
    commission: float = 0.00025
    slippage: float = 0.0005
    min_fee: float = 5.0
    initial_capital: float = 100000.0


@dataclass
class ReducedBar:
    code: str
    index: int
    date: str
    scenario: str
    active: bool                 # 该场景是否允许主动信号
    actual_next: float
    score: float
    signal_dir: int
    raw_target: float            # 打分原始目标仓位
    final_pct: float             # 风控+滞回后实际仓位
    cost: float
    guard_state: str
    guard_reason: str
    held_bars: int
    contribution: float


class HysteresisGuard:
    """带状态机的风控：触发/解除阈值分离，冷静期内不重复触发。"""

    NORMAL, TRIGGERED, COOLDOWN = "normal", "triggered", "cooldown"

    def __init__(self, cfg: ReducedConfig):
        self.cfg = cfg
        self.state = self.NORMAL
        self.cooldown_left = 0
        self.peak = 0.0
        self._initialized = False
        self.trigger_count = 0
        self.last_trigger = ""

    def evaluate(self, equity: float, breadth: float, vol_pct: float,
                 bar_index: int) -> Tuple[str, str, bool]:
        """返回 (状态, 原因, 是否强制空仓)。"""
        c = self.cfg
        if not self._initialized:
            self.peak = equity
            self._initialized = True
        self.peak = max(self.peak, equity)
        dd = (self.peak - equity) / self.peak if self.peak > 0 else 0.0

        if self.state == self.TRIGGERED:
            self.cooldown_left -= 1
            if self.cooldown_left <= 0 and dd <= c.guard_release_dd \
                    and vol_pct <= c.guard_vol_release and breadth >= c.guard_breadth_release:
                self.state = self.NORMAL
                return self.state, "回撤/波动/宽度均回落至解除线，恢复", False
            return self.state, "冷静期或未满足解除条件", True

        if self.state == self.COOLDOWN:
            self.cooldown_left -= 1
            if self.cooldown_left <= 0:
                self.state = self.NORMAL
                return self.state, "冷静期结束", False
            return self.state, "冷静期", True

        # NORMAL：只有明确越过触发线才进入 TRIGGERED（一次性，不重复计数）
        reasons = []
        if breadth < c.guard_breadth_trigger:
            reasons.append(f"宽度 {breadth:.0%} 低于触发线")
        if vol_pct > c.guard_vol_trigger:
            reasons.append(f"波动分位 {vol_pct:.0%} 高于触发线")
        if dd >= c.guard_trigger_dd:
            reasons.append(f"回撤 {dd:.1%} 超触发线")
        if reasons:
            self.state = self.TRIGGERED
            self.cooldown_left = c.guard_cooldown_bars
            self.trigger_count += 1
            self.last_trigger = "；".join(reasons)
            return self.state, self.last_trigger, True
        return self.state, "风控正常", False


class GuardFactory:
    """风控状态工厂：保证 per-stock 独立，禁止跨股票共享冷静期/回撤峰值。

    每只股票有独立的 HysteresisGuard 实例；A 股的熔断不会影响 B 股。
    """
    def __init__(self, cfg: ReducedConfig):
        self.cfg = cfg
        self._guards: Dict[str, HysteresisGuard] = {}

    def for_stock(self, code: str) -> HysteresisGuard:
        if code not in self._guards:
            self._guards[code] = HysteresisGuard(self.cfg)
        return self._guards[code]

    def snapshot(self) -> Dict[str, Dict[str, Any]]:
        return {
            code: {"state": g.state, "peak": round(g.peak, 4),
                   "cooldown_left": g.cooldown_left, "triggers": g.trigger_count}
            for code, g in self._guards.items()
        }


def run_reduced(code: str, klines: Sequence[KLinePoint], *,
                cfg: Optional[ReducedConfig] = None,
                money_flow: Optional[Sequence[float]] = None,
                breadth: Optional[Sequence[float]] = None,
                guard_factory: Optional[GuardFactory] = None) -> List[ReducedBar]:
    """逐根运行减法版框架，统计口径与 attribution.run_attribution 一致。"""
    c = cfg or ReducedConfig()
    n = len(klines)
    if n < 120:
        return []
    closes = [float(k.close) for k in klines]
    highs = [float(k.high) for k in klines]
    lows = [float(k.low) for k in klines]
    dates = [str(k.date) for k in klines]

    fc = FactorCalculator(window=20)
    scorer = DynamicScorer()
    # 风控状态 per-stock：优先用外部工厂（引擎统一持有），否则本股票独占一个实例
    guard = (guard_factory.for_stock(code) if guard_factory is not None
             else HysteresisGuard(c))
    equity = c.initial_capital
    current_target = 0.0
    last_rebalance = -999
    dir_history: List[int] = []
    records: List[ReducedBar] = []

    for i in range(80, n - 1):
        scenario = detect_scenario(closes[:i + 1])
        active = scenario in c.active_scenarios
        scores = fc.compute(klines[:i + 1], money_flow=money_flow, index=i)
        result = scorer.score(scores, scenario)
        signal_dir = 1 if result.score > 20 else (-1 if result.score < -20 else 0)
        if not active:
            signal_dir = 0  # 非主动场景不产生方向信号

        # 连续 N 根同向确认
        dir_history.append(signal_dir)
        dir_history = dir_history[-c.confirm_bars:]
        confirmed = (len(dir_history) >= c.confirm_bars
                     and len(set(dir_history)) == 1 and dir_history[0] != 0)

        # 风控状态（带滞回）
        b = breadth[i] if breadth and i < len(breadth) else 0.55
        b_hist = breadth[max(0, i - 10):i] if breadth else [0.55] * 10
        vol_seq = [highs[j] - lows[j] for j in range(max(0, i - 120), i + 1)]
        cur_vol = highs[i] - lows[i]
        vol_pct = sum(1 for v in vol_seq if v <= cur_vol) / len(vol_seq) if vol_seq else 0.5
        gstate, greason, force_flat = guard.evaluate(equity, b, vol_pct, i)

        # 原始目标：非主动场景 / 未确认 / 风控强制 → 0
        raw_target = result.target_pct if (active and confirmed) else 0.0
        if force_flat:
            raw_target = 0.0

        # 降换手：最小持有期 + 滞回
        new_target = current_target
        can_rebalance = (i - last_rebalance >= c.min_holding_bars)
        if force_flat:
            new_target = 0.0
            last_rebalance = i
        elif can_rebalance and abs(raw_target - current_target) >= c.score_hysteresis:
            new_target = raw_target
            last_rebalance = i

        turnover_pct = abs(new_target - current_target)
        amount = equity * turnover_pct / 100.0
        fee = max(c.min_fee, amount * c.commission) + amount * c.slippage if turnover_pct > 0 else 0.0
        ret = (closes[i + 1] / closes[i] - 1.0) * 100.0 if closes[i] > 0 else 0.0
        # ret 为百分比(如1.5=1.5%)，new_target 为百分点(如30=30%)
        # 策略贡献 = 涨跌幅% × 仓位比例 - 成本%
        contribution = ret * (new_target / 100.0) - (fee / equity * 100.0)
        equity = equity - fee
        # ret 转小数(ret/100) × 仓位比例(new_target/100)
        equity *= (1.0 + (ret / 100.0) * (new_target / 100.0))

        records.append(ReducedBar(
            code=code, index=i, date=dates[i], scenario=scenario, active=active,
            actual_next=round(ret, 4), score=round(result.score, 2),
            signal_dir=signal_dir, raw_target=round(raw_target, 2),
            final_pct=round(new_target, 2), cost=round(fee, 2),
            guard_state=gstate, guard_reason=greason,
            held_bars=i - last_rebalance, contribution=round(contribution, 4),
        ))
        current_target = new_target
    return records


def summarize_reduced(records: Sequence[ReducedBar],
                      cfg: Optional[ReducedConfig] = None) -> Dict[str, Any]:
    """与 attribution.summarize 同口径的汇总，便于直接对比。"""
    if not records:
        return {"error": "无记录"}
    c = cfg or ReducedConfig()
    n = len(records)
    total_cost = sum(r.cost for r in records)
    invested = [r for r in records if r.final_pct > 0.5]
    directional = [r for r in invested if r.signal_dir != 0]
    right = sum(1 for r in directional
                if (r.signal_dir > 0 and r.actual_next > 0)
                or (r.signal_dir < 0 and r.actual_next < 0))
    wrong = len(directional) - right

    by_scenario: Dict[str, Any] = {}
    for sc in SCENARIOS:
        rows = [r for r in records if r.scenario == sc]
        if not rows:
            continue
        rets = [r.contribution for r in rows if r.final_pct > 0.5]
        wins = [x for x in rets if x > 0]
        losses = [x for x in rets if x <= 0]
        by_scenario[sc] = {
            "bars": len(rows),
            "invested_bars": len(rets),
            "win_rate": round(len(wins) / len(rets), 4) if rets else 0.0,
            "profit_factor": (round(sum(wins) / abs(sum(losses)), 4)
                              if losses and sum(losses) != 0 else 0.0),
            "contribution": round(sum(r.contribution for r in rows), 4),
        }

    forced = [r for r in records if r.guard_state == "triggered"]
    wins = [r.contribution for r in invested if r.contribution > 0]
    losses = [r.contribution for r in invested if r.contribution <= 0]
    pf = (round(sum(wins) / abs(sum(losses)), 4)
          if losses and sum(losses) != 0 else 0.0)
    return {
        "bars": n,
        "total_trades": len(invested),
        "position_change_count": sum(
            1 for i, r in enumerate(records)
            if abs(r.final_pct - (records[i - 1].final_pct if i > 0 else 0)) > 1.0
        ),
        "total_turnover": round(sum(abs(r.final_pct - (records[i - 1].final_pct if i > 0 else 0))
                                    for i, r in enumerate(records)) / 100.0, 2),
        "total_cost": round(total_cost, 2),
        "cost_pct_of_capital": round(total_cost / c.initial_capital * 100.0, 4),
        "total_contribution_pct": round(sum(r.contribution for r in records), 4),
        "win_rate": round(sum(1 for r in invested if r.contribution > 0) / len(invested), 4)
                    if invested else 0.0,
        "avg_win": round(sum(r.contribution for r in invested if r.contribution > 0) /
                         max(1, sum(1 for r in invested if r.contribution > 0)), 4),
        "avg_loss": round(sum(r.contribution for r in invested if r.contribution <= 0) /
                          max(1, sum(1 for r in invested if r.contribution <= 0)), 4),
        "directional_bars": len(directional),
        "direction_wrong_pct": round(wrong / max(1, right + wrong), 4),
        "avg_position_pct": round(sum(r.final_pct for r in records) / n, 2),
        "flat_pct": round(sum(1 for r in records if r.final_pct <= 0.5) / n, 4),
        "guard_force_flat": len(forced),
        "guard_trigger_count": sum(1 for r in records if "触发" in r.guard_reason
                                   and r.guard_state == "triggered"),
        "guard_avoided": sum(1 for r in forced if r.actual_next < 0),
        "guard_killed": sum(1 for r in forced if r.actual_next > 0),
        "by_scenario": by_scenario,
        "profit_factor": pf,
    }

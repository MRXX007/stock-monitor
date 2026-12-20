"""归因诊断（纯计算，无 I/O / 无 Qt）。

复用与 portfolio_backtest 完全相同的计算逻辑与参数，逐根记录明细，
回答"负期望到底来自哪里"。本模块**不修改任何参数、不改样本、不挑数据**。

分解维度：
  - 信号方向：打分方向与下一根实际收益是否一致
  - 场景误判：场景判定后，下一根实际走势是否与之匹配
  - 交易成本：累计佣金滑点占初始资金比例
  - 估值代理因子：下降场景下 value.price_percentile 的单独贡献
  - 风控熔断：触发次数、触发后市场实际走向（错杀 vs 避险）
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from app.core.models import KLinePoint
from app.quant.factors import FactorCalculator
from app.quant.risk_guard import RiskGuard
from app.quant.scoring import DynamicScorer, detect_scenario

SCENARIOS = ("uptrend", "downtrend", "range")


@dataclass
class BarRecord:
    code: str
    index: int
    date: str
    scenario: str
    actual_next: float          # 下一根实际涨跌（%）
    score: float
    band: str
    signal_dir: int             # 1 看多 / -1 看空 / 0 中性
    target_pct: float           # 打分目标仓位（%）
    final_pct: float            # 风控后仓位（%）
    cost: float
    guard_action: str
    guard_triggers: List[str]
    value_z: float              # 估值代理因子 z
    contribution: float         # 该根策略收益（%）
    contributions: Dict[str, float] = field(default_factory=dict)


def _is_misjudged(scenario: str, actual_next: float) -> bool:
    """场景误判：判定上升但下跌，或判定下降但上涨（幅度 > 0.2%）。"""
    if scenario == "uptrend" and actual_next < -0.2:
        return True
    if scenario == "downtrend" and actual_next > 0.2:
        return True
    return False


def run_attribution(code: str, klines: Sequence[KLinePoint], *,
                    money_flow: Optional[Sequence[float]] = None,
                    breadth: Optional[Sequence[float]] = None,
                    initial_capital: float = 100000.0,
                    commission: float = 0.00025, slippage: float = 0.0005,
                    min_fee: float = 5.0) -> List[BarRecord]:
    """逐根记录明细，计算逻辑与 portfolio_backtest 一致。"""
    n = len(klines)
    if n < 120:
        return []
    closes = [float(k.close) for k in klines]
    highs = [float(k.high) for k in klines]
    lows = [float(k.low) for k in klines]
    dates = [str(k.date) for k in klines]

    fc = FactorCalculator(window=20)
    scorer = DynamicScorer()
    guard = RiskGuard()
    equity = initial_capital
    prev_position = 0.0
    records: List[BarRecord] = []

    for i in range(80, n - 1):
        scenario = detect_scenario(closes[:i + 1])
        scores = fc.compute(klines[:i + 1], money_flow=money_flow, index=i)
        result = scorer.score(scores, scenario)
        b = breadth[i] if breadth and i < len(breadth) else 0.55
        b_hist = breadth[max(0, i - 10):i] if breadth else [0.55] * 10
        vol_seq = [highs[j] - lows[j] for j in range(max(0, i - 120), i + 1)]
        cur_vol = highs[i] - lows[i]
        vol_pct = sum(1 for v in vol_seq if v <= cur_vol) / len(vol_seq) if vol_seq else 0.5
        gd = guard.evaluate(b, b_hist, vol_pct, equity, i)
        raw_target = result.target_pct
        target = guard.apply(raw_target, gd) / 100.0
        target = max(0.0, min(1.0, prev_position + max(-0.2, min(0.2, target - prev_position))))
        turnover_pct = abs(target - prev_position) * 100.0
        amount = equity * turnover_pct / 100.0
        fee = max(min_fee, amount * commission) + amount * slippage if turnover_pct > 0 else 0.0
        ret = (closes[i + 1] / closes[i] - 1.0) * 100.0 if closes[i] > 0 else 0.0
        contrib = ret * target - (fee / equity * 100.0)
        equity = equity - fee
        equity *= (1.0 + ret * target / 100.0)

        value_z = 0.0
        for cat, items in scores.items():
            if cat == "value":
                for fs in items.values():
                    value_z += fs.z
        signal_dir = 1 if result.score > 20 else (-1 if result.score < -20 else 0)
        records.append(BarRecord(
            code=code, index=i, date=dates[i], scenario=scenario,
            actual_next=round(ret, 4), score=round(result.score, 2),
            band=result.band, signal_dir=signal_dir,
            target_pct=round(raw_target, 2), final_pct=round(target * 100, 2),
            cost=round(fee, 2), guard_action=gd.action,
            guard_triggers=list(gd.triggered), value_z=round(value_z, 3),
            contribution=round(contrib, 4), contributions=dict(result.contributions),
        ))
        prev_position = target
    return records


def summarize(records: Sequence[BarRecord], initial_capital: float = 100000.0) -> Dict[str, Any]:
    """汇总归因统计，全部基于原始记录，不做任何筛选。"""
    if not records:
        return {"error": "无记录"}
    n = len(records)
    total_cost = sum(r.cost for r in records)
    total_contrib = sum(r.contribution for r in records)
    invested = [r for r in records if r.final_pct > 0.5]
    flat = [r for r in records if r.final_pct <= 0.5]
    avg_position = sum(r.final_pct for r in records) / n

    # 方向对错：只统计"有明确信号"的 bar（signal_dir != 0），中性不带方向
    right = wrong = 0
    directional = [r for r in invested if r.signal_dir != 0]
    for r in directional:
        if (r.signal_dir > 0 and r.actual_next > 0) or (r.signal_dir < 0 and r.actual_next < 0):
            right += 1
        else:
            wrong += 1
    misjudged = sum(1 for r in records if _is_misjudged(r.scenario, r.actual_next))

    # 场景统计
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
            "profit_factor": round(sum(wins) / abs(sum(losses)), 4) if losses and sum(losses) != 0 else 0.0,
            "contribution": round(sum(r.contribution for r in rows), 4),
            "avg_value_z": round(sum(r.value_z for r in rows) / len(rows), 4),
        }

    # 风控熔断
    forced = [r for r in records if r.guard_action == "force_flat"]
    reduced = [r for r in records if r.guard_action == "reduce"]
    # 错杀：熔断后市场实际上涨；避险：熔断后市场下跌
    avoided = sum(1 for r in forced if r.actual_next < 0)
    killed = sum(1 for r in forced if r.actual_next > 0)
    trigger_counter = defaultdict(int)
    for r in records:
        for t in r.guard_triggers:
            trigger_counter[t] += 1

    # 下降场景估值代理贡献
    down_rows = [r for r in records if r.scenario == "downtrend"]
    down_value_contrib = 0.0
    for r in down_rows:
        if r.final_pct > 0.5:
            down_value_contrib += r.contribution * (r.value_z / 3.0 if abs(r.value_z) > 0 else 0.0)

    result = {
        "bars": n,
        "total_trades": len(invested),
        # 仓位变动次数（换手事件）：相邻 bar 仓位差 > 1%
        "position_change_count": sum(
            1 for i, r in enumerate(records)
            if abs(r.final_pct - (records[i - 1].final_pct if i > 0 else 0)) > 1.0
        ),
        "total_turnover": round(sum(abs(r.final_pct - (records[i-1].final_pct if i > 0 else 0))
                                    for i, r in enumerate(records)) / 100.0, 2),
        "total_cost": round(total_cost, 2),
        "cost_pct_of_capital": round(total_cost / initial_capital * 100.0, 4),
        "total_contribution_pct": round(total_contrib, 4),
        "win_rate": round(sum(1 for r in invested if r.contribution > 0) / len(invested), 4) if invested else 0.0,
        "avg_win": round(sum(r.contribution for r in invested if r.contribution > 0) /
                         max(1, sum(1 for r in invested if r.contribution > 0)), 4),
        "avg_loss": round(sum(r.contribution for r in invested if r.contribution <= 0) /
                          max(1, sum(1 for r in invested if r.contribution <= 0)), 4),
        "direction_right": right, "direction_wrong": wrong,
        "directional_bars": len(directional),
        "direction_wrong_pct": round(wrong / max(1, right + wrong), 4),
        "scenario_misjudged": misjudged,
        "scenario_misjudged_pct": round(misjudged / n, 4),
        "avg_position_pct": round(avg_position, 2),
        "flat_bars": len(flat),
        "flat_pct": round(len(flat) / n, 4),
        "guard_force_flat": len(forced),
        "guard_reduce": len(reduced),
        "guard_avoided": avoided,
        "guard_killed": killed,
        "guard_triggers": dict(trigger_counter),
        "down_value_contribution": round(down_value_contrib, 4),
        "by_scenario": by_scenario,
    }
    wins = [r.contribution for r in invested if r.contribution > 0]
    losses = [r.contribution for r in invested if r.contribution <= 0]
    result["profit_factor"] = (round(sum(wins) / abs(sum(losses)), 4)
                               if losses and sum(losses) != 0 else 0.0)
    return result

"""含交易成本的多因子组合回测（纯计算，无 I/O / 无 Qt）。

与旧 backtest.py 的区别：
  - 计入佣金 + 滑点（可配置）
  - 输出风险调整后指标：年化收益、夏普、卡玛、最大回撤、换手率
  - 按市场状态（牛/熊/震荡）分段统计
  - 仓位来自"动态打分 + 分档"，且被独立风控护栏覆盖

口径：日频波段，每个 bar 调仓一次；信号仅供参考，回测不代表未来收益。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.models import KLinePoint
from app.quant.factors import FactorCalculator
from app.quant.risk_guard import RiskGuard
from app.quant.scoring import DynamicScorer, detect_scenario


@dataclass
class CostModel:
    commission: float = 0.00025   # 佣金 万2.5
    slippage: float = 0.0005      # 滑点 万5
    min_fee: float = 5.0          # 单笔最低佣金

    def cost(self, turnover_pct: float, capital: float) -> float:
        if turnover_pct <= 0:
            return 0.0
        amount = capital * turnover_pct / 100.0
        return max(self.min_fee, amount * self.commission) + amount * self.slippage


@dataclass
class BacktestConfig:
    initial_capital: float = 100000.0
    holding_bars: int = 5
    cost: CostModel = field(default_factory=CostModel)
    risk_free: float = 0.02


@dataclass
class BacktestReport:
    annual_return: float = 0.0
    sharpe: float = 0.0
    calmar: float = 0.0
    max_drawdown: float = 0.0
    turnover: float = 0.0
    total_cost: float = 0.0
    final_equity: float = 0.0
    bars: int = 0
    by_scenario: Dict[str, Dict[str, float]] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "annual_return": round(self.annual_return, 4),
            "sharpe": round(self.sharpe, 4),
            "calmar": round(self.calmar, 4),
            "max_drawdown": round(self.max_drawdown, 4),  # 小数：-0.08 表示回撤 8%
            "turnover": round(self.turnover, 4),
            "total_cost": round(self.total_cost, 2),
            "final_equity": round(self.final_equity, 2),
            "bars": self.bars,
            "by_scenario": self.by_scenario,
            "notes": list(self.notes),
        }


def run_backtest(klines: Sequence[KLinePoint],
                 config: Optional[BacktestConfig] = None,
                 money_flow: Optional[Sequence[float]] = None,
                 breadth: Optional[Sequence[float]] = None) -> BacktestReport:
    cfg = config or BacktestConfig()
    n = len(klines)
    report = BacktestReport(bars=n)
    if n < 120:
        report.notes.append("样本不足 120 根，无法回测")
        return report
    closes = [float(k.close) for k in klines]
    highs = [float(k.high) for k in klines]
    lows = [float(k.low) for k in klines]

    fc = FactorCalculator(window=20)
    scorer = DynamicScorer()
    guard = RiskGuard()
    equity = cfg.initial_capital
    peak = equity
    position = 0.0
    prev_position = 0.0
    total_cost = 0.0
    total_turnover = 0.0
    eq_curve: List[float] = []
    scenario_rets: Dict[str, List[float]] = {"uptrend": [], "downtrend": [], "range": []}

    for i in range(80, n - 1):
        scenario = detect_scenario(closes[:i + 1])
        scores = fc.compute(klines[:i + 1], money_flow=money_flow, index=i)
        result = scorer.score(scores, scenario)
        # 独立风控：打分仓位被护栏覆盖
        b = breadth[i] if breadth and i < len(breadth) else 0.55
        b_hist = breadth[max(0, i - 10):i] if breadth else [0.55] * 10
        vol_seq = [highs[j] - lows[j] for j in range(max(0, i - 120), i + 1)]
        cur_vol = highs[i] - lows[i]
        vol_pct = sum(1 for v in vol_seq if v <= cur_vol) / len(vol_seq) if vol_seq else 0.5
        gd = guard.evaluate(b, b_hist, vol_pct, equity, i)
        target = guard.apply(result.target_pct, gd) / 100.0
        # 分档仓位平滑：单根最多调整 20%
        target = max(0.0, min(1.0, prev_position + max(-0.2, min(0.2, target - prev_position))))
        turnover_pct = abs(target - prev_position) * 100.0
        fee = cfg.cost.cost(turnover_pct, equity)
        total_cost += fee
        total_turnover += turnover_pct
        equity -= fee
        # 持有到下一根
        ret = (closes[i + 1] / closes[i] - 1.0) if closes[i] > 0 else 0.0
        equity *= (1.0 + ret * target)
        scenario_rets[scenario].append(ret * target)
        eq_curve.append(equity)
        peak = max(peak, equity)
        prev_position = target
        position = target

    report.final_equity = equity
    report.total_cost = total_cost
    years = max(1, len(eq_curve)) / 250.0
    report.annual_return = (equity / cfg.initial_capital) ** (1 / years) - 1.0 if years > 0 else 0.0
    rets = []
    for j in range(1, len(eq_curve)):
        rets.append(eq_curve[j] / eq_curve[j - 1] - 1.0 if eq_curve[j - 1] > 0 else 0.0)
    if rets:
        mu = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / max(1, len(rets) - 1))
        report.sharpe = (mu * 250 - cfg.risk_free) / (sd * math.sqrt(250)) if sd > 1e-9 else 0.0
    # 最大回撤
    pk = cfg.initial_capital
    for eq in eq_curve:
        pk = max(pk, eq)
        if pk > 0:
            report.max_drawdown = min(report.max_drawdown, (eq - pk) / pk)  # 小数形式
    dd = abs(report.max_drawdown)
    report.calmar = report.annual_return / dd if dd > 0.0001 else 0.0
    report.turnover = total_turnover / 100.0
    for sc, rs in scenario_rets.items():
        if rs:
            report.by_scenario[sc] = {
                "bars": len(rs),
                "avg_bar_return": round(sum(rs) / len(rs), 6),
                "cum_return": round(sum(rs), 4),
            }
    report.notes.append("含佣金万2.5+滑点万5；仓位受独立风控覆盖；结果为历史模拟，不构成收益承诺")
    return report

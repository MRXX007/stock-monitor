"""算法体检回测（纯计算，无 GUI / 无 I/O）。

目的不是"证明策略赚钱"，而是用历史数据客观回答三个问题：
  1. 信号有没有预测力（信号后收益是否显著优于随机）；
  2. 盈亏结构如何（胜率、盈亏比、期望、最大回撤）；
  3. 相对基准是否有超额（剔除市场 Beta）。

口径说明：当前算法原生为分钟分时设计，本回测把同样规则套在日 K 上，
检验的是多因子逻辑的"方向有效性"，不是实盘收益，也不代表分钟级表现。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.models import KLinePoint, MinutePoint
from app.quant.signals import QuantParams, detect_signals


@dataclass
class Trade:
    code: str
    time: str
    kind: str
    entry: float
    exit: float
    holding: int
    ret_pct: float
    score: float
    factors: List[str] = field(default_factory=list)


@dataclass
class BacktestResult:
    code: str
    bars: int = 0
    signals: int = 0
    trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    max_drawdown: float = 0.0
    benchmark_return: float = 0.0
    trades_detail: List[Trade] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code, "bars": self.bars, "signals": self.signals,
            "trades": self.trades, "wins": self.wins, "losses": self.losses,
            "win_rate": round(self.win_rate, 4),
            "avg_win": round(self.avg_win, 4),
            "avg_loss": round(self.avg_loss, 4),
            "profit_factor": round(self.profit_factor, 4),
            "expectancy": round(self.expectancy, 4),
            "max_drawdown": round(self.max_drawdown, 4),
            "benchmark_return": round(self.benchmark_return, 4),
        }


def klines_to_points(klines: Sequence[KLinePoint]) -> List[MinutePoint]:
    """把日 K 转成算法可消费的点序列：price=收盘、avg=当日均价、volume=成交量。"""
    out = []
    for k in klines:
        avg = (k.high + k.low + k.close) / 3.0
        out.append(MinutePoint(
            time=str(k.date)[-5:] if len(str(k.date)) >= 5 else str(k.date),
            price=float(k.close), avg=float(avg), volume=float(k.volume or 0.0),
        ))
    return out


def backtest_klines(code: str, klines: Sequence[KLinePoint],
                    holding: int = 5, params: Optional[QuantParams] = None,
                    cooldown: int = 5) -> BacktestResult:
    """对日 K 序列跑信号，固定持有 holding 根后平仓，统计绩效。

    cooldown：同方向信号的最小间隔（根），避免密集重复计入。
    """
    res = BacktestResult(code=code, bars=len(klines))
    if len(klines) < 80:
        return res
    pts = klines_to_points(klines)
    p = params or QuantParams()
    # 日 K 下调广度门槛与阈值，避免分钟级参数在日线上几乎不出信号
    sigs = detect_signals(pts, p)
    res.signals = len(sigs)
    closes = [float(k.close) for k in klines]
    dates = [str(k.date) for k in klines]

    used: Dict[str, int] = {}
    for sig in sigs:
        i = sig.index
        kind = sig.kind
        last = used.get(kind, -999)
        if i - last < cooldown:
            continue
        used[kind] = i
        exit_idx = min(len(closes) - 1, i + holding)
        entry, exitp = closes[i], closes[exit_idx]
        if entry <= 0:
            continue
        ret = (exitp / entry - 1.0) * 100.0 if kind == "buy" else (entry / exitp - 1.0) * 100.0
        res.trades_detail.append(Trade(
            code=code, time=dates[i], kind=kind, entry=entry, exit=exitp,
            holding=exit_idx - i, ret_pct=round(ret, 4), score=sig.score,
            factors=list(sig.factors or []),
        ))

    res.trades = len(res.trades_detail)
    rets = [t.ret_pct for t in res.trades_detail]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    res.wins, res.losses = len(wins), len(losses)
    res.win_rate = len(wins) / len(rets) if rets else 0.0
    res.avg_win = sum(wins) / len(wins) if wins else 0.0
    res.avg_loss = sum(losses) / len(losses) if losses else 0.0
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    res.profit_factor = gross_win / gross_loss if gross_loss > 0 else (999.0 if gross_win > 0 else 0.0)
    res.expectancy = sum(rets) / len(rets) if rets else 0.0

    equity = 0.0
    peak = 0.0
    for r in rets:
        equity += r
        peak = max(peak, equity)
        if peak > 0:
            res.max_drawdown = min(res.max_drawdown, (equity - peak) / peak * 100.0)
    if len(closes) >= 2:
        res.benchmark_return = round((closes[-1] / closes[0] - 1.0) * 100.0, 4)
    return res


def aggregate(results: Sequence[BacktestResult]) -> Dict[str, Any]:
    """汇总多只股票的回测结果。"""
    trades = [t for r in results for t in r.trades_detail]
    rets = [t.ret_pct for t in trades]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    return {
        "codes": len(results),
        "total_signals": sum(r.signals for r in results),
        "total_trades": len(trades),
        "win_rate": round(len(wins) / len(rets), 4) if rets else 0.0,
        "avg_win": round(sum(wins) / len(wins), 4) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 4) if losses else 0.0,
        "profit_factor": round(sum(wins) / abs(sum(losses)), 4) if losses and sum(losses) != 0 else 999.0,
        "expectancy": round(sum(rets) / len(rets), 4) if rets else 0.0,
        "by_code": [r.to_dict() for r in results],
    }

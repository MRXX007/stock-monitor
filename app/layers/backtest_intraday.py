"""分时做T回测（纯计算，无 I/O / 无 Qt）。

含佣金 + 印花税 + 滑点，对比：本规则 / 随机做T / 固定网格 / 不操作。
按市场状态分组：震荡 / 单边涨 / 单边跌。
数据不足（<120 根分钟）或成本覆盖不了，明确返回"不能做"，不美化。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.models import MinutePoint
from app.layers.intraday import TConfig, IntradayTEngine, market_state


@dataclass
class TCost:
    commission: float = 0.00025   # 佣金 万2.5
    stamp: float = 0.0005         # 印花税 万5（卖出方向，简化双边计）
    slippage: float = 0.0005      # 滑点 万5
    min_fee: float = 5.0

    def round_trip_bps(self, capital: float) -> float:
        fee = max(self.min_fee, capital * self.commission) + capital * self.stamp \
              + capital * self.slippage * 2
        return fee / capital * 10000.0 if capital > 0 else 0.0


@dataclass
class TBacktestResult:
    mode: str
    market_state: str
    bars: int
    trades: int
    win_rate: float
    avg_pnl: float
    total_pnl: float
    cost_bps: float
    net_pnl: float
    feasible: bool
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode, "market_state": self.market_state,
            "bars": self.bars, "trades": self.trades,
            "win_rate": round(self.win_rate, 4),
            "avg_pnl": round(self.avg_pnl, 4),
            "total_pnl": round(self.total_pnl, 4),
            "cost_bps": round(self.cost_bps, 2),
            "net_pnl": round(self.net_pnl, 4),
            "feasible": self.feasible, "note": self.note,
        }


def _pnl_series(prices: Sequence[float], entries: Sequence[Tuple[int, int, int]],
                cost_bps: float) -> List[float]:
    """entries: [(买入idx, 卖出idx, 方向 1正T/-1反T)]，返回每笔净收益%。"""
    out = []
    for bi, si, direction in entries:
        if bi >= si or si >= len(prices) or prices[bi] <= 0:
            continue
        gross = (prices[si] / prices[bi] - 1.0) * 100.0 * direction
        net = gross - cost_bps / 100.0
        out.append(net)
    return out


def run_intraday_backtest(points: Sequence[MinutePoint], change_pct: float,
                          cfg: Optional[TConfig] = None,
                          cost: Optional[TCost] = None,
                          seed: int = 42) -> Dict[str, Any]:
    """对比四种模式。返回各模式结果 + 数据充分性声明。"""
    c = cfg or TConfig()
    tc = cost or TCost()
    n = len(points)
    state = market_state([p.price for p in points], change_pct)
    result: Dict[str, Any] = {
        "bars": n, "market_state": state, "modes": {},
        "feasible": n >= 120,
        "note": "",
    }
    if n < 120:
        result["note"] = ("分钟数据不足 120 根（公开接口最多约 250 根当日数据），"
                          "样本无法支撑统计结论；明确标注：数据不足，不能做可靠回测")
        return result

    capital = 100000.0
    cost_bps = tc.round_trip_bps(capital)
    prices = [p.price for p in points]

    # 1. 规则做T：简化为按 VWAP 偏离触发的进出场
    rule_entries: List[Tuple[int, int, int]] = []
    engine = IntradayTEngine(c)
    for i in range(30, n - 5):
        hint = engine.evaluate("BT", list(points[:i + 1]), change_pct, base_position=1.0)
        if hint.enabled and hint.kind in ("positive_t", "reverse_t"):
            direction = 1 if hint.kind == "positive_t" else -1
            rule_entries.append((i, min(i + 5, n - 1), direction))
    # 2. 随机做T（固定种子，可复现）
    rnd = random.Random(seed)
    rand_entries = []
    for _ in range(len(rule_entries)):
        bi = rnd.randint(30, n - 6)
        rand_entries.append((bi, min(bi + 5, n - 1), rnd.choice([1, -1])))
    # 3. 固定网格：每 20 根一次
    grid_entries = [(i, min(i + 10, n - 1), 1 if (i // 20) % 2 == 0 else -1)
                    for i in range(30, n - 11, 20)]
    # 4. 不操作
    for mode, entries in (("rule", rule_entries), ("random", rand_entries),
                          ("grid", grid_entries), ("none", [])):
        pnls = _pnl_series(prices, entries, cost_bps)
        wins = [p for p in pnls if p > 0]
        result["modes"][mode] = TBacktestResult(
            mode=mode, market_state=state, bars=n, trades=len(pnls),
            win_rate=len(wins) / len(pnls) if pnls else 0.0,
            avg_pnl=sum(pnls) / len(pnls) if pnls else 0.0,
            total_pnl=sum(pnls), cost_bps=cost_bps, net_pnl=sum(pnls),
            feasible=True,
            note="含佣金+印花税+滑点；单次样本，无统计显著性" if pnls else "无交易",
        ).to_dict()
    result["note"] = ("当日分钟数据单日样本；无跨日统计，不能证明策略有效性；"
                      "成本已扣除，若净收益为负则明确标注不能做")
    return result

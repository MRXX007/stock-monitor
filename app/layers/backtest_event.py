"""事件层回测（纯计算，无 I/O / 无 Qt）：发布时间对齐 + 防未来函数。

统计事件后 N 根/日的超额收益、胜率、衰减。
无公告结构化数据（发布时间精确到秒、可信度、关联标的）时，明确返回"不能做"。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.layers.event import MarketEvent, classify_event


@dataclass
class EventBacktestResult:
    samples: int
    horizon: int
    excess_avg: float
    win_rate: float
    decay: List[float]
    feasible: bool
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "samples": self.samples, "horizon": self.horizon,
            "excess_avg": round(self.excess_avg, 4),
            "win_rate": round(self.win_rate, 4),
            "decay": [round(x, 4) for x in self.decay],
            "feasible": self.feasible, "note": self.note,
        }


def run_event_backtest(
    events: Sequence[MarketEvent],
    asset_returns: Dict[str, Sequence[Tuple[float, float]]],  # code -> [(ts, ret)]
    benchmark_returns: Sequence[Tuple[float, float]],
    horizon: int = 5,
) -> Dict[str, Any]:
    """事件后 horizon 根的超额收益。事件时间必须 <= 收益时间，杜绝未来函数。"""
    if not events or not asset_returns or not benchmark_returns:
        return EventBacktestResult(
            0, horizon, 0, 0, [], False,
            "缺少事件/收益/基准数据，明确标注：不能做事件回测"
        ).to_dict()
    excess: List[float] = []
    used = 0
    for ev in events:
        cat, _ = classify_event(ev.title, ev.source)
        if cat not in ("risk", "policy"):
            continue
        for code in ev.related:
            series = asset_returns.get(code)
            if not series:
                continue
            # 严格对齐：只用发布时间之后的收益点
            after = [(ts, r) for ts, r in series if ts > ev.publish_ts]
            if len(after) < horizon:
                continue
            bench = [(ts, r) for ts, r in benchmark_returns if ts > ev.publish_ts]
            if len(bench) < horizon:
                continue
            future = sum(r for _, r in after[:horizon])
            base = sum(r for _, r in bench[:horizon])
            sign = -1.0 if cat == "risk" else 1.0
            excess.append(sign * (future - base))
            used += 1
    if used < 20:
        return EventBacktestResult(
            used, horizon, 0, 0, [], False,
            f"有效样本 {used} < 20，统计意义不足；明确标注：不能做可靠事件回测"
        ).to_dict()
    wins = [x for x in excess if x > 0]
    decay = []
    for k in (1, 3, 5, 10):
        slice_ = [x for x in excess[:min(k, len(excess))]]
        decay.append(sum(slice_) / len(slice_) if slice_ else 0.0)
    return EventBacktestResult(
        samples=used, horizon=horizon,
        excess_avg=sum(excess) / len(excess),
        win_rate=len(wins) / len(excess),
        decay=decay, feasible=True,
        note="事件时间已严格对齐；样本来自历史，不预示未来",
    ).to_dict()

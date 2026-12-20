"""算法诊断：信号质量检验（纯计算）。

核心问题：分数对未来收益有没有预测力？
方法：计算 IC（分数与未来 N 根收益的秩相关）与分位收益单调性。
这比"胜率"更本质——胜率高不代表有预测力（可能只是盈亏比差）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence, Tuple

from app.core.models import MinutePoint
from app.quant.backtest import klines_to_points
from app.quant.metrics import information_ratio, rank_ic
from app.quant.signals import QuantParams, _aggregate, _build_context, _votes_at


@dataclass
class ScorePoint:
    index: int
    score: float
    kind: str
    future_ret: float


def score_series(points: Sequence[MinutePoint], params: QuantParams,
                 horizon: int = 5) -> List[ScorePoint]:
    """对每根 K 线算买卖分数，并配对未来 horizon 根的方向收益。"""
    prices = [p.price for p in points]
    ctx = _build_context(prices, [p.avg for p in points], [p.volume for p in points], params)
    warm = max(params.ema_long, params.atr_period)
    out: List[ScorePoint] = []
    for i in range(warm, len(prices) - horizon):
        bv, sv, regime, location, atr, atrp = _votes_at(i, ctx, params)
        sb, _, _ = _aggregate(bv, "buy", params, regime, location)
        ss, _, _ = _aggregate(sv, "sell", params, regime, location)
        if sb >= ss:
            score, kind = sb, "buy"
            future = (prices[i + horizon] / prices[i] - 1.0) * 100.0
        else:
            score, kind = ss, "sell"
            future = (prices[i] / prices[i + horizon] - 1.0) * 100.0
        out.append(ScorePoint(index=i, score=score, kind=kind,
                              future_ret=round(future, 4)))
    return out


def diagnose(points: Sequence[MinutePoint], horizon: int = 5,
             params: QuantParams | None = None) -> Dict[str, Any]:
    p = params or QuantParams()
    series = score_series(points, p, horizon)
    result: Dict[str, Any] = {
        "samples": len(series), "ic": 0.0, "ir": 0.0,
        "quantiles": [], "monotonic": False, "note": "",
    }
    if len(series) < 20:
        result["note"] = "样本不足 20，无法判断"
        return result
    pairs = [(s.score, s.future_ret) for s in series]
    result["ic"] = round(rank_ic(pairs), 4)
    # 按分数分 5 档，看未来收益是否单调
    ordered = sorted(series, key=lambda s: s.score)
    size = len(ordered) // 5
    bins = []
    for k in range(5):
        chunk = ordered[k * size:(k + 1) * size] if k < 4 else ordered[k * size:]
        if not chunk:
            continue
        avg = sum(s.future_ret for s in chunk) / len(chunk)
        bins.append({"bin": k + 1, "score_min": round(chunk[0].score, 1),
                     "score_max": round(chunk[-1].score, 1),
                     "avg_future_ret": round(avg, 4), "n": len(chunk)})
    result["quantiles"] = bins
    rets = [b["avg_future_ret"] for b in bins]
    result["monotonic"] = len(rets) >= 2 and rets[-1] > rets[0]
    if abs(result["ic"]) < 0.03:
        result["note"] = "IC 接近 0，分数对未来收益几乎没有预测力"
    elif result["ic"] > 0:
        result["note"] = "IC 为正，分数方向与未来收益同向，具备弱预测力"
    else:
        result["note"] = "IC 为负，分数方向与未来收益反向，逻辑可能失效"
    return result

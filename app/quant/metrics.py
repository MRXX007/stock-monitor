"""统计度量（纯计算）：真实 Rank IC、按日 IR、分位单调性与时间切分。

设计要点：
  - IC = Spearman(预测分, 未来方向收益)，取代旧版用胜负 ±1 均值冒充 IC；
  - IR = 按交易日聚合的 IC 均值 / 标准差，样本不足强制为 0；
  - 单调性 = 按预测分分位组合的平均方向收益是否随分位递增，作为调权前置条件；
  - 所有函数对脏数据（None / NaN / 常量序列）返回确定性的退化值，不抛异常。
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


def _finite(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def rankdata(values: Sequence[float]) -> List[float]:
    """平均秩（并列取相同秩），1-based。"""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and values[order[j]] == values[order[i]]:
            j += 1
        avg = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[order[k]] = avg
        i = j
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Spearman 秩相关；样本 < 3 或常量序列返回 0。"""
    if len(xs) != len(ys) or len(xs) < 3:
        return 0.0
    rx, ry = rankdata(list(xs)), rankdata(list(ys))
    mx = sum(rx) / len(rx)
    my = sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if vx <= 0 or vy <= 0:
        return 0.0
    return cov / math.sqrt(vx * vy)


def rank_ic(pairs: Iterable[Tuple[Any, Any]]) -> float:
    """pairs = [(预测分, 未来方向收益), ...]。"""
    clean: List[Tuple[float, float]] = []
    for pred, ret in pairs:
        p, r = _finite(pred), _finite(ret)
        if p is not None and r is not None:
            clean.append((p, r))
    if len(clean) < 3:
        return 0.0
    return spearman([p for p, _ in clean], [r for _, r in clean])


def daily_ic(records: Sequence[Any], min_samples: int = 3) -> List[Tuple[str, float]]:
    """按交易日聚合 IC，返回 [(日期, IC), ...]。"""
    buckets: Dict[str, List[Tuple[float, float]]] = {}
    for rec in records:
        status = getattr(rec, "status", "")
        if status not in ("win", "loss"):
            continue
        day = str(getattr(rec, "time", ""))[:10]
        if not day:
            continue
        score = getattr(rec, "score", None)
        ret = getattr(rec, "excess_pct", None)
        if ret in (None, 0.0):
            ret = getattr(rec, "outcome_pct", None)
        buckets.setdefault(day, []).append((score, ret))
    out: List[Tuple[str, float]] = []
    for day in sorted(buckets):
        pairs = buckets[day]
        if len(pairs) >= min_samples:
            out.append((day, round(rank_ic(pairs), 4)))
    return out


def information_ratio(ics: Sequence[Tuple[str, float]] | Sequence[float]) -> float:
    """IC 序列的均值 / 标准差；样本 < 3 返回 0。"""
    vals = [v for _, v in ics] if ics and isinstance(ics[0], tuple) else list(ics)
    nums = [_finite(v) for v in vals]
    nums = [v for v in nums if v is not None]
    if len(nums) < 3:
        return 0.0
    mean = sum(nums) / len(nums)
    var = sum((v - mean) ** 2 for v in nums) / (len(nums) - 1)
    sd = math.sqrt(var)
    return round(mean / sd, 4) if sd > 1e-9 else 0.0


def quantile_returns(records: Sequence[Any], q: int = 4,
                     min_per_bin: int = 2) -> Dict[str, Any]:
    """按信号强度分位统计平均方向收益，输出单调性判断。

    单调性通过要求：最高分位收益 > 最低分位收益，且中间不存在明显倒挂
    （相邻分位下降幅度不超过最高与最低差距的 50%）。
    """
    items: List[Tuple[float, float]] = []
    for rec in records:
        if getattr(rec, "status", "") not in ("win", "loss"):
            continue
        s = _finite(getattr(rec, "score", None))
        ret = _finite(getattr(rec, "excess_pct", None))
        if ret is None:
            ret = _finite(getattr(rec, "outcome_pct", None))
        if s is not None and ret is not None:
            items.append((s, ret))
    result: Dict[str, Any] = {
        "samples": len(items), "bins": [], "monotonic": False, "spread": 0.0,
    }
    if len(items) < q * min_per_bin:
        return result
    items.sort(key=lambda x: x[0])
    size = len(items) // q
    bins = []
    for k in range(q):
        chunk = items[k * size:(k + 1) * size] if k < q - 1 else items[k * size:]
        if not chunk:
            continue
        rets = [r for _, r in chunk]
        bins.append({
            "q": k + 1,
            "score_min": round(chunk[0][0], 1),
            "score_max": round(chunk[-1][0], 1),
            "avg_return": round(sum(rets) / len(rets), 4),
            "n": len(chunk),
        })
    result["bins"] = bins
    if len(bins) < 2:
        return result
    vals = [b["avg_return"] for b in bins]
    spread = vals[-1] - vals[0]
    result["spread"] = round(spread, 4)
    if spread <= 0:
        return result
    drops = [max(0.0, vals[i] - vals[i + 1]) for i in range(len(vals) - 1)]
    result["monotonic"] = max(drops) <= spread * 0.5 if drops else True
    return result


def walk_forward_split(records: Sequence[Any], train_ratio: float = 0.7
                       ) -> Tuple[List[Any], List[Any]]:
    """按时间切分训练 / 验证集，禁止用同一段数据既调参又验收。"""
    ordered = sorted(records, key=lambda r: str(getattr(r, "time", "")))
    cut = max(1, int(len(ordered) * min(0.9, max(0.5, train_ratio))))
    return ordered[:cut], ordered[cut:]


def validation_improves(train: Sequence[Any], valid: Sequence[Any]) -> bool:
    """验证集期望收益 > 0 且胜率不低于 40% 才允许参数生效。"""
    vals = []
    for rec in valid:
        if getattr(rec, "status", "") not in ("win", "loss"):
            continue
        ret = _finite(getattr(rec, "excess_pct", None))
        if ret is None:
            ret = _finite(getattr(rec, "outcome_pct", None))
        if ret is not None:
            vals.append(ret)
    if len(vals) < 4:
        return False
    wins = sum(1 for v in vals if v > 0)
    return (sum(vals) / len(vals) > 0) and (wins / len(vals) >= 0.4)

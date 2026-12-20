"""横截面推荐排序（纯计算）：把单股信号变成可比较的 Top-N 候选。

过滤项：行情状态、涨跌停、成交额过低、数据质量；
排序分：信号强度 × 置信度权重，弱市中买入自动降权（由 signals.market_bias 完成）。
不产生任何交易指令，仅用于展示与提醒排序。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from app.core.models import Quote, TradeSignal


@dataclass
class Recommendation:
    code: str
    name: str
    kind: str
    time: str
    price: float
    score: float
    confidence: float
    rank_score: float
    target_price: float
    stop_price: float
    reasons: List[str] = field(default_factory=list)
    families: List[str] = field(default_factory=list)
    explain: Dict[str, Any] = field(default_factory=dict)
    filters: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _suitable(q: Optional[Quote], min_amount: float, limit_pct: float) -> Tuple[bool, List[str]]:
    filters: List[str] = []
    if q is None:
        return False, ["无行情快照"]
    if getattr(q, "status", "") != "ok" or not q or q.price <= 0:
        return False, ["行情无效"]
    try:
        pct = abs(float(getattr(q, "change_pct", 0.0) or 0.0))
    except (TypeError, ValueError):
        pct = 0.0
    if pct >= limit_pct:
        filters.append("涨跌停附近")
    try:
        amount = float(getattr(q, "amount", 0.0) or 0.0)
    except (TypeError, ValueError):
        amount = 0.0
    if min_amount > 0 and 0 < amount < min_amount:
        filters.append("成交额不足")
    return True, filters


def rank_recommendations(
    candidates: Mapping[str, TradeSignal],
    quotes: Mapping[str, Quote],
    min_amount: float = 0.0,
    limit_pct: float = 9.8,
    top_n: int = 5,
    allow_filtered: bool = False,
) -> List[Recommendation]:
    """candidates: {code: TradeSignal}；返回按 rank_score 降序的推荐列表。"""
    out: List[Recommendation] = []
    for code, sig in (candidates or {}).items():
        q = quotes.get(code)
        ok, filters = _suitable(q, min_amount, limit_pct)
        if not ok:
            continue
        if filters and not allow_filtered:
            continue
        reason_texts = [f"{r.get('label', '')} {r.get('contribution_pct', 0):.0f}%"
                        for r in (sig.explain or {}).get("reasons", [])[:3]]
        rank_score = round(float(sig.score) * (0.75 + 0.25 * float(sig.confidence)), 2)
        out.append(Recommendation(
            code=code, name=(q.name or code) if q else code,
            kind=sig.kind, time=sig.time, price=float(q.price),
            score=float(sig.score), confidence=float(sig.confidence),
            rank_score=rank_score, target_price=sig.target_price,
            stop_price=sig.stop_price, reasons=reason_texts,
            families=list(sig.families or []), explain=dict(sig.explain or {}),
            filters=filters,
        ))
    out.sort(key=lambda r: (-r.rank_score, r.code))
    return out[:max(1, int(top_n))]


def market_bias(change_pct: Optional[float]) -> float:
    """用基准指数涨跌幅给出粗略市场偏向；仅用于买入降权，不预测方向。"""
    try:
        pct = float(change_pct)
    except (TypeError, ValueError):
        return 0.85
    if pct <= -1.0:
        return 0.6
    if pct <= -0.3:
        return 0.75
    if pct >= 0.5:
        return 1.0
    return 0.85

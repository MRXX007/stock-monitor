"""推荐解释渲染（纯计算）：把 TradeSignal 的结构化解释转成通知 / UI 文案。"""
from __future__ import annotations

from typing import Any, Dict

from app.core.models import TradeSignal


def brief(sig: TradeSignal) -> str:
    """单行通知文案：结论 + 主因 + 失效价。"""
    ex = sig.explain or {}
    reasons = ex.get("reasons") or []
    main = "、".join(f"{r.get('label', '')}({r.get('contribution_pct', 0):.0f}%)"
                    for r in reasons[:2]) or "多因子共振"
    return (f"{'买入' if sig.kind == 'buy' else '卖出'}参考 {sig.price:.2f} · "
            f"强度 {sig.score:.0f} · 置信度 {sig.confidence:.0%} · "
            f"主因 {main} · 失效价 {sig.stop_price:.2f}")


def detailed(sig: TradeSignal) -> str:
    """多行说明：用于统计面板 / 推送详情页。"""
    ex: Dict[str, Any] = sig.explain or {}
    lines = [str(ex.get("summary") or brief(sig))]
    reasons = ex.get("reasons") or []
    if reasons:
        lines.append("主要依据：")
        for r in reasons[:3]:
            lines.append(f"  · {r.get('label', '')}：{r.get('text', '')} "
                         f"（贡献 {r.get('contribution_pct', 0):.0f}%）")
    if ex.get("counter"):
        lines.append(str(ex["counter"]))
    if ex.get("risk"):
        lines.append(f"风险：{ex['risk']}")
    if ex.get("condition"):
        lines.append(f"条件：{ex['condition']}")
    if ex.get("confidence_note"):
        lines.append(f"说明：{ex['confidence_note']}")
    return "\n".join(lines)


def as_dict(sig: TradeSignal) -> Dict[str, Any]:
    """服务层 / 移动端契约序列化。"""
    return {
        "code": "", "kind": sig.kind, "time": sig.time, "price": sig.price,
        "score": sig.score, "confidence": sig.confidence,
        "families": list(sig.families or []),
        "contributions": dict(sig.contributions or {}),
        "target_price": sig.target_price, "stop_price": sig.stop_price,
        "explain": dict(sig.explain or {}),
    }

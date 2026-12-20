"""推荐面板展示数据适配层（纯计算，无 Qt，便于单测）。

把三条总线数据（v3 横截面推荐、v4 领先预警、v5 学习状态）整理成可直接渲染的
行数据，UI 层只负责画，不做业务判断。所有文案明确标注“参考/辅助”，不构成投资建议。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

LEVEL_LABEL = {"watch": "提前观察", "trigger": "较强领先"}
DIR_LABEL = {"up_risk": "高位风险", "down_risk": "低位机会"}
KIND_LABEL = {"buy": "买入参考", "sell": "卖出参考"}


@dataclass
class DisplayRow:
    code: str
    name: str
    tag: str
    level: str
    score: float
    confidence: float
    price: float
    target: float
    stop: float
    reason: str
    note: str = ""


@dataclass
class LearningView:
    state: str = "未启用"
    samples: int = 0
    auc: float = 0.5
    accuracy: float = 0.5
    last_action: str = ""
    note: str = ""
    metrics: Dict[str, Any] = field(default_factory=dict)


def _f(value, default: float = 0.0) -> float:
    try:
        v = float(value)
        return v if v == v else default
    except (TypeError, ValueError):
        return default


def build_recommend_rows(items: Optional[Sequence[Dict[str, Any]]]) -> List[DisplayRow]:
    out: List[DisplayRow] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        reasons = item.get("reasons") or []
        explain = item.get("explain") or {}
        main = "、".join(str(x) for x in reasons[:2]) or str(explain.get("summary") or "多因子共振")
        note = ""
        if explain.get("counter"):
            note = str(explain["counter"])
        out.append(DisplayRow(
            code=str(item.get("code") or ""), name=str(item.get("name") or item.get("code") or ""),
            tag=KIND_LABEL.get(str(item.get("kind")), str(item.get("kind") or "")),
            level="横截面排序", score=_f(item.get("score")),
            confidence=_f(item.get("confidence")), price=_f(item.get("price")),
            target=_f(item.get("target_price")), stop=_f(item.get("stop_price")),
            reason=main, note=note,
        ))
    out.sort(key=lambda r: -r.score)
    return out


def build_leading_rows(items: Optional[Sequence[Dict[str, Any]]]) -> List[DisplayRow]:
    out: List[DisplayRow] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        direction = str(item.get("direction") or "")
        level = str(item.get("level") or "watch")
        reasons = item.get("reasons") or []
        out.append(DisplayRow(
            code=str(item.get("code") or ""), name=str(item.get("code") or ""),
            tag=DIR_LABEL.get(direction, direction),
            level=LEVEL_LABEL.get(level, level),
            score=_f(item.get("score")), confidence=_f(item.get("confidence")),
            price=0.0, target=0.0, stop=0.0,
            reason="、".join(str(x) for x in reasons[:2]) or "领先特征触发",
            note=f"距近期极值 {int(_f(item.get('since_extreme_minutes')))} 分钟"
                 + ("；模型参与" if item.get("model_used") else "；规则分"),
        ))
    out.sort(key=lambda r: -r.score)
    return out


def build_learning_view(stats: Optional[Dict[str, Any]],
                        learner_reports: Optional[Dict[str, Dict[str, Any]]]) -> LearningView:
    metrics = (stats or {}).get("metrics") or {}
    reports = learner_reports or {}
    up = reports.get("up_risk") or {}
    down = reports.get("down_risk") or {}
    model = up.get("model") or down.get("model") or {}
    samples = int(up.get("seen") or 0) + int(down.get("seen") or 0)
    auc = _f(up.get("best_auc"), 0.5)
    hist = up.get("history") or []
    last = hist[-1] if hist else {}
    fitted = bool(model.get("fitted"))
    if fitted:
        state = "模型参与（样本外达标）"
    elif samples > 0:
        state = "规则分运行（模型未达标已禁用）"
    else:
        state = "样本积累中（规则分运行）"
    note = str(last.get("note") or "")
    if not note:
        note = ("样本外 AUC 低于 0.52 时模型自动禁用，信号退回规则分；"
                "学习结果可能失效，不构成收益承诺")
    return LearningView(
        state=state, samples=samples, auc=auc,
        accuracy=_f(last.get("accuracy"), 0.5),
        last_action=str(last.get("action") or ""),
        note=note, metrics=dict(metrics),
    )

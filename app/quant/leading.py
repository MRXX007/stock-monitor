"""v4 领先信号引擎（纯计算，无 GUI / 无 I/O）。

要解决的核心问题：旧算法在价格已经转向后才确认（RSI 回落 / 跌破均价 / 顶背离），
属于右侧信号，用户看到时高点已过。本引擎改用先于价格转向的特征：

  1. 价格加速度（一阶/二阶差分）——上涨速度放缓先于价格下跌；
  2. 分钟 K 线位置与上影线——东财 trends2 已提供 OHLC，旧版丢弃了；
  3. 量价背离——放量但涨幅收窄，是派发的领先迹象；
  4. 均价偏离变化率——偏离加速后往往回归。

两条硬规则直接回应用户痛点：
  - 顶部风险只在价格仍接近近期高点时发布；已跌破一定幅度则不再报（不做事后马后炮）；
  - 底部风险只在价格仍接近近期低点时发布。

分级：watch（提前观察，不等确认）/ trigger（领先分更高且 1 根内验证）。
模型分来自 app.quant.online_model 的逻辑回归，严格 walk-forward，未训练时只用规则分。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.models import MinutePoint
from app.quant.online_model import OnlineLogistic, walk_forward

FEATURE_NAMES: Tuple[str, ...] = (
    "ret1", "ret3", "ret10", "accel", "accel3", "vol_ratio",
    "bar_pos", "upper_wick", "lower_wick", "range_pct",
    "dev", "dev_change", "avg_slope", "vol_price_div",
)

WARM = 20


@dataclass
class LeadingSignal:
    code: str
    time: str
    direction: str          # up_risk（可能见顶）/ down_risk（可能见底）
    level: str              # watch / trigger
    score: float
    confidence: float
    since_extreme_minutes: int  # 信号时刻距近期极值已过多久（0=正在极值处，非未来提前量）
    reasons: List[str] = field(default_factory=list)
    features: Dict[str, float] = field(default_factory=dict)
    model_used: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code, "time": self.time, "direction": self.direction,
            "level": self.level, "score": self.score, "confidence": self.confidence,
            "since_extreme_minutes": self.since_extreme_minutes,
            "reasons": list(self.reasons),
            "features": dict(self.features), "model_used": self.model_used,
        }


def _series(points: Sequence[MinutePoint]) -> Dict[str, List[float]]:
    prices = [float(p.price) for p in points]
    return {
        "prices": prices,
        "highs": [float(p.high) if p.high and p.high > 0 else prices[i] for i, p in enumerate(points)],
        "lows": [float(p.low) if p.low and p.low > 0 else prices[i] for i, p in enumerate(points)],
        "opens": [float(p.open) if p.open and p.open > 0 else prices[i] for i, p in enumerate(points)],
        "avgs": [float(p.avg) if p.avg and p.avg > 0 else prices[i] for i, p in enumerate(points)],
        "vols": [max(0.0, float(p.volume)) for p in points],
    }


def extract_features(points: Sequence[MinutePoint], i: int,
                     s: Optional[dict] = None) -> Optional[Dict[str, float]]:
    """第 i 根的特征，只使用 i 及之前的数据，不含任何未来信息。"""
    ctx = s or _series(points)
    p, h, l, o, a, v = (ctx[k] for k in ("prices", "highs", "lows", "opens", "avgs", "vols"))
    if i < WARM or i >= len(p):
        return None
    if not all(p[j] > 0 for j in (i, i - 1, i - 3, i - 10)):
        return None

    def ret(k: int) -> float:
        return p[i] / p[i - k] - 1.0

    r1, r3, r10 = ret(1), ret(3), ret(10)
    r1_prev = p[i - 1] / p[i - 2] - 1.0 if i >= 2 else 0.0
    r3_prev = p[i - 3] / p[i - 6] - 1.0 if i >= 6 else 0.0
    recent_vols = v[i - 10:i]
    vol_ma = sum(recent_vols) / len(recent_vols) if recent_vols else 0.0
    span = max(h[i] - l[i], p[i] * 0.0005)
    dev = (p[i] - a[i]) / a[i] if a[i] > 0 else 0.0
    dev_prev = (p[i - 1] - a[i - 1]) / a[i - 1] if a[i - 1] > 0 else 0.0
    avg_slope = (a[i] - a[i - 3]) / a[i - 3] if a[i - 3] > 0 else 0.0
    signed = sum((1 if p[j] > p[j - 1] else -1) * v[j] for j in range(i - 2, i + 1))
    total_v = sum(v[j] for j in range(i - 2, i + 1))
    flow = signed / total_v if total_v > 0 else 0.0
    return {
        "ret1": r1, "ret3": r3, "ret10": r10,
        "accel": r1 - r1_prev, "accel3": r3 - r3_prev,
        "vol_ratio": v[i] / vol_ma if vol_ma > 0 else 1.0,
        # 无 OHLC 的源（如腾讯分时）high==low 时取中性 0.5，避免恒为 0 造成假信号
        "bar_pos": (p[i] - l[i]) / span if h[i] > l[i] else 0.5,
        "upper_wick": (h[i] - max(o[i], p[i])) / p[i],
        "lower_wick": (min(o[i], p[i]) - l[i]) / p[i],
        "range_pct": span / p[i],
        "dev": dev, "dev_change": dev - dev_prev,
        "avg_slope": avg_slope,
        "vol_price_div": (v[i] / vol_ma if vol_ma > 0 else 1.0) * (1.0 - r1 / max(abs(r3), 0.0005)),
        "flow": flow,
    }


def feature_vector(f: Dict[str, float]) -> List[float]:
    return [float(f.get(name, 0.0)) for name in FEATURE_NAMES]


def build_training_samples(points_list: Sequence[Sequence[MinutePoint]],
                           horizon: int = 10, target_pct: float = 0.25,
                           direction: str = "up_risk") -> List[Tuple[List[float], int]]:
    """用历史数据构造监督样本：标签只看特征之后的 horizon 根，不泄漏。"""
    out: List[Tuple[List[float], int]] = []
    # up_risk 的标签是「未来是否出现足够下跌」，down_risk 则是「未来是否出现足够上涨」。
    # 早期版本误用未来最高价作为顶部风险标签，学到的是动量延续，与衰竭特征方向相反。
    for points in points_list:
        ctx = _series(points)
        p = ctx["prices"]
        n = len(p)
        for i in range(WARM, n - horizon):
            f = extract_features(points, i, ctx)
            if f is None:
                continue
            future = p[i + 1:i + 1 + horizon]
            if direction == "up_risk":
                move = (p[i] / min(future) - 1.0) * 100.0
            else:
                move = (max(future) / p[i] - 1.0) * 100.0
            out.append((feature_vector(f), 1 if move >= target_pct else 0))
    return out


def train_leading_model(points_list: Sequence[Sequence[MinutePoint]],
                        horizon: int = 10, target_pct: float = 0.25,
                        direction: str = "up_risk") -> Dict[str, Any]:
    samples = build_training_samples(points_list, horizon, target_pct, direction)
    if len(samples) < 60:
        return {"fitted": False, "samples": len(samples), "model": OnlineLogistic(),
                "train_auc": 0.5, "valid_auc": 0.5, "valid_accuracy": 0.5,
                "note": "样本不足，未训练；领先信号退回规则分"}
    res = walk_forward(samples, train_ratio=0.7)
    res["samples"] = len(samples)
    # 样本外失效守卫：验证 AUC 低于 0.52 视为无预测能力，直接禁用模型。
    # 宁可退回规则分，也不把过拟合模型包装成有效信号。
    if res.get("valid_auc", 0.5) < 0.52:
        res["model"] = OnlineLogistic()
        res["fitted"] = False
        res["note"] = (f"样本外 AUC {res.get('valid_auc')} 低于 0.52，模型已禁用；"
                       "领先信号退回规则分（AUC 不构成收益承诺）")
    else:
        res["note"] = "样本外 AUC 通过守卫，仅作信号加权参考，不构成收益承诺"
    return res


def _rule_score(f: Dict[str, float], direction: str) -> Tuple[float, List[str]]:
    """先于价格转向的规则分（0~100）。"""
    score = 0.0
    reasons: List[str] = []
    if direction == "up_risk":
        # 上涨中加速度转负：速度先于价格见顶
        if f["ret3"] > 0.002 and f["accel"] < -0.0008:
            score += 28
            reasons.append("上涨动能衰减（价格加速度转负）")
        if f["accel3"] < -0.003:
            score += 18
            reasons.append("3分钟动量明显放缓")
        # 放量滞涨：量增但涨幅收窄
        if f["vol_ratio"] > 1.5 and f["ret1"] < f["ret3"] * 0.35:
            score += 22
            reasons.append(f"放量滞涨（量比 {f['vol_ratio']:.1f}）")
        # 分钟上影线：盘中抛压已出现但收盘仍高
        if f["upper_wick"] > 0.0012 and f["bar_pos"] < 0.75:
            score += 18
            reasons.append("分钟上影线显示抛压")
        if f["dev"] > 0.003 and f["dev_change"] > 0.0006:
            score += 14
            reasons.append("偏离均价加速上行")
        if f["flow"] < -0.2 and f["ret3"] > 0:
            score += 12
            reasons.append("价格上行但成交流向转负")
    else:
        if f["ret3"] < -0.002 and f["accel"] > 0.0008:
            score += 28
            reasons.append("下跌动能衰减（价格加速度转正）")
        if f["accel3"] > 0.003:
            score += 18
            reasons.append("3分钟跌势明显放缓")
        if f["vol_ratio"] > 1.5 and f["ret1"] > f["ret3"] * 0.35:
            score += 22
            reasons.append(f"放量止跌（量比 {f['vol_ratio']:.1f}）")
        if f["lower_wick"] > 0.0012 and f["bar_pos"] > 0.25:
            score += 18
            reasons.append("分钟下影线显示承接")
        if f["dev"] < -0.003 and f["dev_change"] < -0.0006:
            score += 14
            reasons.append("偏离均价加速下行")
        if f["flow"] > 0.2 and f["ret3"] < 0:
            score += 12
            reasons.append("价格下行但成交流向转正")
    return min(100.0, float(score)), reasons


def _still_near_extreme(ctx: dict, i: int, direction: str,
                        tolerance: float, lookback: int) -> Tuple[bool, int]:
    """硬约束：只在价格仍接近近期极值时发布，避免事后报高点/低点。"""
    p = ctx["prices"]
    window = p[max(0, i - lookback): i + 1]
    if not window:
        return False, 0
    extreme = max(window) if direction == "up_risk" else min(window)
    idx = max(0, i - lookback) + (window.index(extreme))
    drawdown = (p[i] / extreme - 1.0) if direction == "up_risk" else (1.0 - p[i] / extreme)
    return drawdown >= -tolerance, max(0, i - idx)


def detect_leading(points: Sequence[MinutePoint], code: str = "",
                   models: Optional[Dict[str, OnlineLogistic]] = None,
                   *,                    watch_threshold: float = 28.0,   # v5：由 35 下调，贴近高点即提示，不追求提前十几分钟
                   trigger_threshold: float = 45.0,
                   model_weight: float = 0.35,
                   already_moved_tolerance: float = 0.004,
                   lookback: int = 8) -> List[LeadingSignal]:
    """输出领先预警列表。watch 不等确认；trigger 为更高分版本。"""
    ctx = _series(points)
    p = ctx["prices"]
    out: List[LeadingSignal] = []
    latest_by_dir: Dict[str, LeadingSignal] = {}
    for i in range(WARM, len(p)):
        f = extract_features(points, i, ctx)
        if f is None:
            continue
        for direction in ("up_risk", "down_risk"):
            rule, reasons = _rule_score(f, direction)
            if rule <= 0:
                continue
            mdl = (models or {}).get(direction)
            prob = mdl.predict(feature_vector(f)) if mdl is not None and mdl.fitted else None
            score = rule if prob is None else rule * (1 - model_weight) + prob * 100.0 * model_weight
            if score < watch_threshold:
                continue
            near, lead = _still_near_extreme(ctx, i, direction,
                                             already_moved_tolerance, lookback)
            if not near:
                continue  # 已经跌下来 / 涨上去了，不再做事后提示
            level = "trigger" if score >= trigger_threshold else "watch"
            sig = LeadingSignal(
                code=code, time=str(points[i].time)[-5:], direction=direction,
                level=level, score=round(score, 1),
                confidence=(round(prob, 3) if prob is not None
                            else round(min(0.65, 0.3 + rule / 250.0), 3)),
                since_extreme_minutes=lead, reasons=reasons,
                features={k: round(v, 5) for k, v in f.items()},
                model_used=prob is not None,
            )
            prev = latest_by_dir.get(direction)
            if prev is None or sig.score > prev.score:
                latest_by_dir[direction] = sig
    # 每个方向只保留最强的一条（当前最新的领先预警）
    for sig in sorted(latest_by_dir.values(), key=lambda s: s.score, reverse=True):
        out.append(sig)
    return out

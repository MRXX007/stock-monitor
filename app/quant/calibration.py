"""置信度校准（纯计算）：用历史样本做 Platt 缩放，冷启动使用保守先验。

旧版置信度是经验公式 0.4 + 0.07×因子数 + 0.2×强度，不是概率，容易被误读。
本模块把信号强度映射到经验胜率；样本不足时明确标记未校准并给出保守区间。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


def sigmoid(z: float) -> float:
    z = max(-30.0, min(30.0, float(z)))
    return 1.0 / (1.0 + math.exp(-z))


@dataclass
class Calibration:
    a: float = 0.0
    b: float = 0.0
    samples: int = 0
    fitted: bool = False

    def probability(self, score: float) -> float:
        try:
            s = float(score)
        except (TypeError, ValueError):
            s = 0.0
        if not self.fitted:
            # 冷启动：50 分 → 约 47.5%，最高不超过 70%，不夸大确定性
            return round(min(0.70, max(0.20, 0.25 + 0.0045 * s)), 3)
        p = sigmoid(self.a * (s / 100.0) + self.b)
        return round(min(0.95, max(0.05, p)), 3)

    def to_dict(self) -> Dict[str, Any]:
        return {"a": round(self.a, 5), "b": round(self.b, 5),
                "samples": self.samples, "fitted": self.fitted}


def fit_platt(pairs: Iterable[Tuple[float, int]], min_samples: int = 30,
              l2: float = 0.01, epochs: int = 250, lr: float = 0.08) -> Calibration:
    """最小化带 L2 的 logloss；样本不足返回未校准对象。"""
    data: List[Tuple[float, float]] = []
    for score, label in pairs:
        try:
            s, y = float(score), float(label)
        except (TypeError, ValueError):
            continue
        if math.isfinite(s) and y in (0.0, 1.0):
            data.append((s, y))
    if len(data) < max(10, min_samples):
        return Calibration(samples=len(data), fitted=False)
    wins = sum(y for _, y in data)
    if wins < 3 or wins > len(data) - 3:
        return Calibration(samples=len(data), fitted=False)
    a, b = 0.0, math.log((wins + 1.0) / (len(data) - wins + 1.0))
    n = float(len(data))
    for _ in range(epochs):
        ga = gb = 0.0
        for s, y in data:
            p = sigmoid(a * (s / 100.0) + b)
            err = p - y
            ga += err * (s / 100.0)
            gb += err
        a -= lr * (ga / n + l2 * a)
        b -= lr * (gb / n + l2 * b)
    return Calibration(a=round(a, 5), b=round(b, 5), samples=len(data), fitted=True)


def calibration_from_records(records: Sequence[Any], min_samples: int = 30) -> Calibration:
    pairs = []
    for rec in records:
        if getattr(rec, "status", "") not in ("win", "loss"):
            continue
        pairs.append((getattr(rec, "score", 0.0),
                      1 if getattr(rec, "status") == "win" else 0))
    return fit_platt(pairs, min_samples=min_samples)


def from_config(raw: Optional[Dict[str, Any]]) -> Calibration:
    if not isinstance(raw, dict):
        return Calibration()
    try:
        return Calibration(
            a=float(raw.get("a", 0.0)), b=float(raw.get("b", 0.0)),
            samples=int(raw.get("samples", 0) or 0),
            fitted=bool(raw.get("fitted", False)) and int(raw.get("samples", 0) or 0) >= 10,
        )
    except (TypeError, ValueError):
        return Calibration()

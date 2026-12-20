"""轻量在线预测模型（纯 Python，无第三方依赖）。

为什么不用深度学习 / GBDT：
  1. 项目只有分钟级公开快照，没有逐笔 / 盘口 / 历史标注库，不足以支撑高容量模型；
  2. 本环境无任何 ML 依赖，引入重型库会破坏“单 EXE 即运行”的部署方式；
  3. 逻辑回归系数可直接检视，符合“可解释”要求，且能用 walk-forward 严格验证。

本模块实现带 L2 的逻辑回归、特征标准化与 AUC 评估，所有样本都只来自历史。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


def sigmoid(z: float) -> float:
    z = max(-30.0, min(30.0, float(z)))
    return 1.0 / (1.0 + math.exp(-z))


def auc(labels: Sequence[int], scores: Sequence[float]) -> float:
    """Mann-Whitney AUC；样本不足或单类返回 0.5。"""
    pairs = [(int(y), float(s)) for y, s in zip(labels, scores)]
    pos = [s for y, s in pairs if y == 1]
    neg = [s for y, s in pairs if y == 0]
    if not pos or not neg:
        return 0.5
    # 并列秩平均
    ordered = sorted(s for _, s in pairs)
    rank = {}
    i = 0
    while i < len(ordered):
        j = i + 1
        while j < len(ordered) and ordered[j] == ordered[i]:
            j += 1
        rank[ordered[i]] = (i + 1 + j) / 2.0
        i = j
    sum_pos = sum(rank[s] for s in pos)
    n1, n0 = len(pos), len(neg)
    return round((sum_pos - n1 * (n1 + 1) / 2.0) / (n1 * n0), 4)


@dataclass
class OnlineLogistic:
    weights: List[float] = field(default_factory=list)
    bias: float = 0.0
    mean: List[float] = field(default_factory=list)
    std: List[float] = field(default_factory=list)
    samples: int = 0
    fitted: bool = False

    def predict(self, features: Sequence[float]) -> float:
        if not self.fitted or not self.weights:
            return 0.5
        x = []
        for i in range(len(self.weights)):
            v = float(features[i]) if i < len(features) else 0.0
            if not math.isfinite(v):
                v = 0.0
            sd = self.std[i] if i < len(self.std) else 1.0
            x.append((v - self.mean[i]) / sd if sd > 1e-9 else 0.0)
        z = self.bias + sum(w * v for w, v in zip(self.weights, x))
        return sigmoid(z)

    def fit(self, samples: Sequence[Tuple[Sequence[float], int]],
            lr: float = 0.05, epochs: int = 250, l2: float = 0.02) -> bool:
        """samples = [(特征向量, 0/1 标签), ...]。"""
        clean: List[Tuple[List[float], int]] = []
        for feats, label in samples:
            xs = [float(v) if math.isfinite(float(v)) else 0.0 for v in feats]
            if xs and int(label) in (0, 1) and len(set(xs)) > 1:
                clean.append((xs, int(label)))
        if len(clean) < 40:
            return False
        dim = len(clean[0][0])
        if any(len(x) != dim for x, _ in clean):
            return False
        means = [sum(x[j] for x, _ in clean) / len(clean) for j in range(dim)]
        stds = []
        for j in range(dim):
            var = sum((x[j] - means[j]) ** 2 for x, _ in clean) / max(1, len(clean) - 1)
            stds.append(math.sqrt(var))
        w = [0.0] * dim
        b = 0.0
        n = float(len(clean))
        for _ in range(epochs):
            gw = [0.0] * dim
            gb = 0.0
            for xs, y in clean:
                z = b
                for j in range(dim):
                    sd = stds[j] if stds[j] > 1e-9 else 1.0
                    z += w[j] * (xs[j] - means[j]) / sd
                err = sigmoid(z) - y
                gb += err
                for j in range(dim):
                    sd = stds[j] if stds[j] > 1e-9 else 1.0
                    gw[j] += err * (xs[j] - means[j]) / sd
            b -= lr * (gb / n)
            for j in range(dim):
                w[j] -= lr * (gw[j] / n + l2 * w[j])
        self.weights = [round(v, 6) for v in w]
        self.bias = round(b, 6)
        self.mean = [round(v, 6) for v in means]
        self.std = [round(v, 6) for v in stds]
        self.samples = len(clean)
        self.fitted = True
        return True

    def partial_fit(self, samples: Sequence[Tuple[Sequence[float], int]],
                    lr: float = 0.01, l2: float = 0.01) -> bool:
        """在线增量更新：沿用已学好的标准化参数与权重，只喂新样本。

        与 fit() 的区别：不重置 mean/std，不重新扫全量历史，适合运行中持续积累。
        """
        if not self.fitted or not self.weights:
            return self.fit(samples)
        n = 0
        for xs, y in samples:
            if int(y) not in (0, 1):
                continue
            x = []
            for j in range(len(self.weights)):
                v = float(xs[j]) if j < len(xs) else 0.0
                if not math.isfinite(v):
                    v = 0.0
                sd = self.std[j] if j < len(self.std) else 1.0
                x.append((v - self.mean[j]) / sd if sd > 1e-9 else 0.0)
            z = self.bias + sum(w * v for w, v in zip(self.weights, x))
            err = sigmoid(z) - y
            self.bias -= lr * err
            for j in range(len(self.weights)):
                self.weights[j] -= lr * (err * x[j] + l2 * self.weights[j])
            n += 1
        if n:
            self.samples += n
        return n > 0

    def to_dict(self) -> Dict[str, Any]:
        return {"weights": list(self.weights), "bias": self.bias,
                "mean": list(self.mean), "std": list(self.std),
                "samples": self.samples, "fitted": self.fitted}

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "OnlineLogistic":
        if not isinstance(raw, dict) or not raw.get("fitted"):
            return cls()
        try:
            return cls(
                weights=[float(v) for v in raw.get("weights", [])],
                bias=float(raw.get("bias", 0.0)),
                mean=[float(v) for v in raw.get("mean", [])],
                std=[float(v) for v in raw.get("std", [])],
                samples=int(raw.get("samples", 0)), fitted=True,
            )
        except (TypeError, ValueError):
            return cls()


def walk_forward(samples: Sequence[Tuple[Sequence[float], int]],
                 train_ratio: float = 0.7) -> Dict[str, Any]:
    """严格时间切分：前段训练、后段验证，禁止用未来数据调参。"""
    ordered = list(samples)
    cut = max(1, int(len(ordered) * train_ratio))
    train, valid = ordered[:cut], ordered[cut:]
    model = OnlineLogistic()
    fitted = model.fit(train)
    result: Dict[str, Any] = {
        "fitted": fitted, "train_size": len(train), "valid_size": len(valid),
        "train_auc": 0.5, "valid_auc": 0.5, "valid_accuracy": 0.5,
    }
    if not fitted or not valid:
        return result
    tr_scores = [model.predict(x) for x, _ in train]
    va_scores = [model.predict(x) for x, _ in valid]
    result["train_auc"] = auc([y for _, y in train], tr_scores)
    result["valid_auc"] = auc([y for _, y in valid], va_scores)
    hits = sum(1 for (_, y), s in zip(valid, va_scores) if (s >= 0.5) == (y == 1))
    result["valid_accuracy"] = round(hits / len(valid), 4)
    result["model"] = model
    return result

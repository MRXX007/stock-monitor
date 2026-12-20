"""分场景动态打分器（纯计算，无 I/O / 无 Qt）。

核心思想（"路径优选"）：
  - 趋势向上时，主要相信趋势/动量/资金流因子（追高、趋势延续）；
  - 趋势向下或低位时，主要相信反转/波动率/估值分位因子（抄底、拐点）；
  - 禁止所有因子不分场景等权合成。

权重来自各因子在历史滚动窗口的"场景夏普"：某因子在当前场景下
历史表现越好（夏普越高），权重越大。权重做 EMA 平滑，防止剧烈跳变。
输出 -100~+100 连续得分，映射为分档仓位建议，并给出可复核的解释。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.quant.factors import CATEGORY_NAMES, FactorScore, flatten_scores


@dataclass
class PositionBand:
    min_score: float
    label: str
    target_pct: float


DEFAULT_BANDS = [
    PositionBand(-101, "空仓", 0.0),
    PositionBand(-60, "轻仓", 10.0),
    PositionBand(-20, "标配", 30.0),
    PositionBand(20, "重仓", 60.0),
    PositionBand(60, "满仓", 80.0),
]


@dataclass
class ScoreResult:
    score: float                      # -100 ~ +100
    band: str
    target_pct: float
    scenario: str                     # uptrend / downtrend / range
    weights: Dict[str, float] = field(default_factory=dict)
    explanation: str = ""
    contributions: Dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "score": round(self.score, 2), "band": self.band,
            "target_pct": self.target_pct, "scenario": self.scenario,
            "weights": {k: round(v, 3) for k, v in self.weights.items()},
            "explanation": self.explanation,
            "contributions": {k: round(v, 2) for k, v in self.contributions.items()},
        }


def detect_scenario(closes: Sequence[float], window: int = 60) -> str:
    """用价格相对长期均线与动量判断场景（纯规则，透明可解释）。"""
    if len(closes) < window + 1:
        return "range"
    ma = sum(closes[-window:]) / window
    mom = closes[-1] / closes[-window: -1][0] - 1.0 if len(closes) > window + 1 else 0.0
    if closes[-1] > ma * 1.02 and mom > 0.03:
        return "uptrend"
    if closes[-1] < ma * 0.97 and mom < -0.03:
        return "downtrend"
    return "range"


def band_for(score: float, bands: Sequence[PositionBand] = DEFAULT_BANDS) -> Tuple[str, float]:
    label, pct = "空仓", 0.0
    for band in bands:
        if score >= band.min_score:
            label, pct = band.label, band.target_pct
    return label, pct


class DynamicScorer:
    """按场景动态权重的打分器。

    scenario_factor_map：每个场景启用哪些因子族（路径优选的核心）。
    """
    SCENARIO_FACTORS = {
        "uptrend": ("trend", "flow"),           # 追高：相信趋势与资金
        "downtrend": ("sentiment", "value"),    # 抄底：相信波动率与低估值
        "range": ("sentiment", "value", "flow"),
    }

    def __init__(self, lookback: int = 60, smooth: float = 0.3):
        self.lookback = max(20, int(lookback))
        self.smooth = min(0.9, max(0.0, float(smooth)))
        self._weight_state: Dict[str, float] = {}

    def _scenario_sharpe(self, factor_series: Sequence[float],
                         forward_returns: Sequence[float]) -> float:
        """因子的历史场景夏普：因子分档的多空收益差 / 波动。"""
        pairs = [(f, r) for f, r in zip(factor_series, forward_returns)
                 if math.isfinite(f) and math.isfinite(r)]
        if len(pairs) < 12:
            return 0.0
        pairs.sort(key=lambda x: x[0])
        k = max(3, len(pairs) // 3)
        low = [r for _, r in pairs[:k]]
        high = [r for _, r in pairs[-k:]]
        spread = (sum(high) / len(high)) - (sum(low) / len(low))
        all_r = [r for _, r in pairs]
        m = sum(all_r) / len(all_r)
        sd = math.sqrt(sum((r - m) ** 2 for r in all_r) / max(1, len(all_r) - 1))
        return spread / sd if sd > 1e-9 else 0.0

    def score(self, factor_scores: Dict[str, Dict[str, FactorScore]],
              scenario: str,
              history: Optional[Sequence[Tuple[Dict[str, Dict[str, FactorScore]], float]]] = None
              ) -> ScoreResult:
        """history: [(当期因子分数, 未来收益), ...] 用于计算场景夏普。"""
        flat = flatten_scores(factor_scores)
        families = self.SCENARIO_FACTORS.get(scenario, self.SCENARIO_FACTORS["range"])
        # 1. 计算各因子场景夏普 → 动态权重
        sharpes: Dict[str, float] = {}
        for key, z in flat.items():
            fam = key.split(".")[0]
            if fam not in families:
                continue
            if history:
                series = [flatten_scores(h)[key] for h, _ in history if key in flatten_scores(h)]
                rets = [r for _, r in history]
                sh = self._scenario_sharpe(series, rets)
            else:
                sh = 0.0  # 无历史时退化为等权
            sharpes[key] = sh
        # 2. 权重 = 正的夏普占比；无历史时等权
        raw_weights: Dict[str, float] = {}
        if history and any(abs(s) > 1e-9 for s in sharpes.values()):
            positive = {k: max(0.0, v) for k, v in sharpes.items()}
            total = sum(positive.values())
            for k in positive:
                raw_weights[k] = positive[k] / total if total > 0 else 0.0
        else:
            for k in sharpes:
                raw_weights[k] = 1.0 / len(sharpes) if sharpes else 0.0
        # 3. EMA 平滑
        weights: Dict[str, float] = {}
        for k, target in raw_weights.items():
            prev = self._weight_state.get(k, target)
            weights[k] = self.smooth * target + (1 - self.smooth) * prev
        # 4. 连续得分：加权 z 求和 → -100~+100
        contributions = {
            k: round(weights.get(k, 0.0) * z, 3)
            for k, z in flat.items() if k.split(".")[0] in families and k in weights
        }
        raw = sum(contributions.values())
        score = max(-100.0, min(100.0, raw / 3.0 * 100.0))
        label, pct = band_for(score)
        # 5. 解释字段
        parts = [f"{k.split('.')[1]}{z:+.1f}" for k, z in flat.items()
                 if k.split(".")[0] in families]
        top = sorted(contributions.items(), key=lambda kv: -abs(kv[1]))[:3]
        detail = "、".join(f"{k.split('.')[1]}{v:+.1f}" for k, v in top)
        explanation = (f"场景 {scenario}：{CATEGORY_NAMES.get(families[0], families[0])}主导；"
                       f"因子 {'、'.join(parts)}；综合得分 {score:+.1f}（主因 {detail}）")
        self._weight_state = weights
        return ScoreResult(
            score=round(score, 2), band=label, target_pct=pct, scenario=scenario,
            weights=weights, explanation=explanation, contributions=contributions,
        )

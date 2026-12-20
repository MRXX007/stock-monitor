"""多因子底座（纯计算，无 I/O / 无 Qt）：四大类因子 + 标准化。

四大类：
  1. trend  趋势/动量：均线排列、动量、突破（用于"趋势延续/追高"场景）
  2. flow   资金流：大单净额占比（用于确认趋势或背离）
  3. value  估值分位：实盘应为 PE/PB 历史分位；公开接口不稳定时
            降级为"价格分位 + 波动率分位"代理，并明确标注 degraded
  4. sentiment 情绪/波动率：ATR 波动、振幅、量比（用于"反转/抄底"场景）

每个因子输出 FactorScore(z, raw, note)，标准化用滚动分位数（0~1 转 z）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.models import KLinePoint


@dataclass
class FactorScore:
    z: float            # 标准化分数（约 -3~+3）
    raw: float          # 原始值
    note: str = ""      # 解释
    degraded: bool = False  # 是否用了代理指标


CATEGORY_NAMES = {
    "trend": "趋势动量", "flow": "资金流",
    "value": "估值分位", "sentiment": "情绪波动",
}


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _std(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def zscore(value: float, history: Sequence[float]) -> float:
    """用历史窗口做 Z-score；常数序列返回 0。"""
    if not history:
        return 0.0
    sd = _std(history)
    if sd <= 1e-12:
        return 0.0
    return max(-3.0, min(3.0, (value - _mean(history)) / sd))


def percentile_score(value: float, history: Sequence[float]) -> float:
    """分位数转 [-3,3]：0.5 为 0，极端为 ±3。"""
    if not history:
        return 0.0
    n = sum(1 for x in history if x <= value)
    p = n / len(history)
    return max(-3.0, min(3.0, (p - 0.5) * 6.0))


class FactorCalculator:
    """从日 K + 可选资金流序列计算四大类因子。"""

    def __init__(self, window: int = 20):
        self.window = max(10, int(window))

    def compute(self, klines: Sequence[KLinePoint],
                money_flow: Optional[Sequence[float]] = None,
                index: Optional[int] = None) -> Dict[str, Dict[str, FactorScore]]:
        i = index if index is not None else len(klines) - 1
        if i < self.window or i >= len(klines):
            return {}
        closes = [float(k.close) for k in klines[:i + 1]]
        highs = [float(k.high) for k in klines[:i + 1]]
        lows = [float(k.low) for k in klines[:i + 1]]
        vols = [float(k.volume or 0) for k in klines[:i + 1]]
        w = self.window
        out: Dict[str, Dict[str, FactorScore]] = {k: {} for k in CATEGORY_NAMES}

        # ---- 1. 趋势/动量 ----
        ma5, ma20 = _mean(closes[-5:]), _mean(closes[-w:])
        mom = closes[-1] / closes[-w] - 1.0 if closes[-w] > 0 else 0.0
        trend_align = 1.0 if ma5 > ma20 else -1.0
        hist_mom = [closes[j] / closes[j - w] - 1.0
                    for j in range(len(closes) - 60, len(closes)) if j - w >= 0]
        out["trend"]["momentum"] = FactorScore(
            z=zscore(mom, hist_mom), raw=round(mom, 4), note=f"{w}日动量 {mom:+.2%}")
        out["trend"]["ma_align"] = FactorScore(
            z=trend_align, raw=trend_align, note="均线多头" if trend_align > 0 else "均线空头")

        # ---- 2. 资金流 ----
        if money_flow and len(money_flow) > i:
            flow = float(money_flow[i])
            hist_flow = list(money_flow[max(0, i - 60):i])
            out["flow"]["big_order"] = FactorScore(
                z=zscore(flow, hist_flow), raw=round(flow, 2),
                note=f"大单净额 {flow / 1e8:+.2f}亿")
        else:
            # 降级代理：量价配合（成交量方向 × 涨跌）
            vp = (1 if closes[-1] >= closes[-2] else -1) * vols[-1]
            hist_vp = [(1 if closes[j] >= closes[j - 1] else -1) * vols[j]
                       for j in range(len(closes) - 60, len(closes))]
            out["flow"]["volume_proxy"] = FactorScore(
                z=zscore(vp, hist_vp) * 0.5, raw=float(vp),
                note="资金流数据缺失，用量价配合代理", degraded=True)

        # ---- 3. 估值分位（代理） ----
        price_pct = percentile_score(closes[-1], closes[-120:])
        out["value"]["price_percentile"] = FactorScore(
            z=-price_pct, raw=round(price_pct, 3),
            note="价格分位代理（低分位=潜在低估）", degraded=True)

        # ---- 4. 情绪/波动率 ----
        trs = [highs[j] - lows[j] for j in range(len(closes) - w, len(closes))]
        atr = _mean(trs)
        vol_ratio = vols[-1] / _mean(vols[-w:]) if _mean(vols[-w:]) > 0 else 1.0
        out["sentiment"]["volatility"] = FactorScore(
            z=-percentile_score(atr, [highs[j] - lows[j] for j in range(len(closes) - 120, len(closes))]),
            raw=round(atr, 3), note="低波动优先（高波动降分）")
        out["sentiment"]["volume_ratio"] = FactorScore(
            z=min(2.0, max(-2.0, (vol_ratio - 1.0) * 2.0)), raw=round(vol_ratio, 2),
            note=f"量比 {vol_ratio:.2f}")
        return out


def flatten_scores(scores: Dict[str, Dict[str, FactorScore]]) -> Dict[str, float]:
    """把因子分数摊平成 {因子名: z}，供打分器使用。"""
    return {f"{cat}.{name}": fs.z
            for cat, items in scores.items() for name, fs in items.items()}

"""中短期波段层（纯计算，无 I/O / 无 Qt / 无买卖指令）。

职责：包装现有 v5 纪律体系（场景门控、最小持有、滞回风控、仓位分档），
      只输出参考/纪律提示，保留历史口径标注。
不复刻预测算法、不输出确定买卖、不承诺收益。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from app.quant.discipline_advisor import (AdvisorConfig, Advisory,
                                          DisciplineAdvisor)


class SwingLayer:
    def __init__(self, cfg: Optional[AdvisorConfig] = None):
        self.advisor = DisciplineAdvisor(cfg)
        self._mode = "参考/纪律"

    def evaluate(self, code: str, bar: int, day: str, price: float,
                 day_high: float, day_low: float, scenario: str,
                 current_pct: float, total_pct: float,
                 held_bars: int, recent_changes: int,
                 factor_scores: Optional[Dict[str, float]] = None,
                 factor_explain: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
        """输出纪律提示（已移除非产品字段）。"""
        advs = self.advisor.advise(
            code, bar, day, price, day_high, day_low, scenario,
            current_pct, total_pct, held_bars, recent_changes,
            factor_scores, factor_explain,
        )
        out = []
        for a in advs:
            d = a.to_dict()
            d["layer"] = "swing"
            d["mode"] = self._mode
            d["historical_note"] = (
                "历史口径：640根日K/7只非随机票/OOS 192根/11笔交易；"
                "统计意义极弱，不构成有效性结论"
            )
            out.append(d)
        return out

    def status(self) -> Dict[str, Any]:
        return {"mode": self._mode, "states": self.advisor.snapshot()}

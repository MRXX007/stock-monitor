"""纸面跟踪（纯记录，无下单 / 无真实交易）：做T提示只做纸面记录，积累样本后再评估。

硬约束：
  - 只记录 THint（辅助提示）和模拟结果，不产生任何下单指令；
  - 明确标注"纸面/模拟，非真实持仓"；
  - 数据不足时不得外推为策略有效。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from app.layers.intraday import THint


@dataclass
class PaperRecord:
    ts: float
    code: str
    kind: str
    enabled: bool
    price: float
    data_time: str
    latency_ms: float
    expected_space_pct: float
    cost_bps: float
    net_margin_pct: float
    reason: str
    expired: bool = False           # 提示时是否已过期（THint.expired）
    simulated: bool = True          # 恒为 True：纸面模拟
    note: str = "纸面记录，非真实交易，不自动下单"


class PaperTradeLog:
    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        parent = os.path.dirname(self.path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        self._records: List[PaperRecord] = []
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    d = json.loads(line)
                    self._records.append(PaperRecord(**d))
        except Exception:
            pass

    def record(self, hint: THint, *, ts: Optional[float] = None) -> PaperRecord:
        """记录一条做T提示（仅纸面）。"""
        d = hint.to_dict()
        rec = PaperRecord(
            ts=ts or time.time(), code=hint.code, kind=hint.kind,
            enabled=bool(d.get("enabled")), price=hint.price,
            data_time=hint.data_time, latency_ms=hint.latency_ms,
            expected_space_pct=hint.expected_space_pct,
            cost_bps=hint.cost_bps, net_margin_pct=hint.net_margin_pct,
            reason=hint.reason, expired=bool(d.get("expired", False)),
        )
        self._records.append(rec)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
        return rec

    def summary(self) -> Dict[str, Any]:
        enabled = [r for r in self._records if r.enabled]
        return {
            "total": len(self._records),
            "enabled_hints": len(enabled),
            "by_kind": {k: sum(1 for r in enabled if r.kind == k)
                        for k in ("positive_t", "reverse_t")},
            "avg_net_margin_pct": round(
                sum(r.net_margin_pct for r in enabled) / len(enabled), 3) if enabled else 0.0,
            "note": "纸面模拟记录，非真实交易；样本不足时不得外推为策略有效",
        }

"""分层仲裁器（纯计算，无 I/O / 无 Qt）：四层统一出口。

优先级（从高到低）：
  1. 事件引擎（风险事件 → 禁止加仓/暂停做T；利好 → 不追高/观察）
  2. 风控护栏（连亏熔断、仓位上限、冷静期）
  3. 分时做T层（震荡市 + 成本覆盖 + 单日1-2次）
  4. 波段纪律层（参考/纪律）
  5. 中长期底仓层（低频，提供底仓）

硬约束：
  - 事件风险警报覆盖所有层的"可操作"提示；
  - 任何层都不产生买卖指令，只输出提示 + 理由 + 风险；
  - 不自动下单。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from app.layers.core_position import CoreView
from app.layers.event import EventAction, EventEngine
from app.layers.intraday import THint
from app.layers.swing import SwingLayer
from app.service.product_contract import sanitize_product_view


class LayerArbiter:
    def __init__(self, event_engine: Optional[EventEngine] = None,
                 swing: Optional[SwingLayer] = None):
        self.events = event_engine or EventEngine()
        self.swing = swing or SwingLayer()

    def arbitrate(self, as_of_ts: float, t_hint: Optional[THint] = None,
                  core_views: Optional[Sequence[CoreView]] = None) -> List[Dict[str, Any]]:
        """按优先级返回提示；事件风险会拦截做T提示。"""
        out: List[Dict[str, Any]] = []
        event_actions = self.events.evaluate_all(as_of_ts)
        has_risk = any(a.action in ("block_add", "pause_t", "reduce") for a in event_actions)
        for a in event_actions:
            out.append({"priority": a.priority, "layer": "event", "kind": a.action,
                        "title": a.title, "message": a.message, "reason": a.reason,
                        "disclaimer": "事件提示，不构成投资建议"})

        if t_hint is not None:
            t = t_hint.to_dict()
            t["layer"] = "intraday_t"
            if has_risk and t.get("enabled"):
                t["enabled"] = False
                t["reason"] = "事件风险警报覆盖：暂停做T"
            t["priority"] = 3
            out.append(t)

        for v in (core_views or []):
            out.append({"priority": 5, "layer": "core", **v.to_dict()})

        out.sort(key=lambda x: x.get("priority", 99))
        return out

    def product_view(self, as_of_ts: float, t_hint: Optional[THint] = None,
                     core_views: Optional[Sequence[CoreView]] = None) -> Dict[str, Any]:
        """统一产品出口：经过契约白名单过滤。"""
        items = self.arbitrate(as_of_ts, t_hint, core_views)
        view = {
            "position": "仓位纪律与风控助手",
            "research_mode": False,
            "discipline": {"trades_today": 0, "consecutive_losses": 0,
                           "positions": {}, "total_pct": 0},
            "notifications": [
                {"kind": x.get("kind", "notice"), "title": x.get("title", ""),
                 "body": x.get("message", ""), "silent": True,
                 "disclaimer": "规则提醒，不构成投资建议"}
                for x in items
            ],
            "disclaimer": "规则提醒，不构成投资建议",
        }
        return sanitize_product_view(view)

    def sections_view(self, as_of_ts: float, *, t_hint: Optional[THint] = None,
                      core: Optional[Any] = None,
                      swing_items: Optional[Sequence[Dict[str, Any]]] = None,
                      data_fresh: bool = True, data_note: str = "",
                      research_enabled: bool = False,
                      research_payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """五分区产品出口（底仓纪律/波段参考/分时T辅助/事件雷达/研究回测）。

        as_of_ts 必须传入当前时刻：事件引擎按发布时间自过滤，杜绝未来函数。
        """
        from app.layers.sections import build_sections
        events = self.events.evaluate_all(as_of_ts=as_of_ts)
        return build_sections(
            core=core, t_hint=t_hint, event_actions=events,
            swing_items=swing_items, research_enabled=research_enabled,
            research_payload=research_payload, data_fresh=data_fresh, data_note=data_note,
        )

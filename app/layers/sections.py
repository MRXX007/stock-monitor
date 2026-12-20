"""UI 分区视图生成器（纯计算，无 Qt / 无 I/O / 无下单）。

五个分区：
  1. core_discipline   底仓纪律（底仓池/单票上限/调仓周期/再平衡）
  2. swing_reference   波段参考（纪律提示，历史口径标注）
  3. intraday_assist   分时T辅助（准入过滤提示 + 成本说明，仅辅助）
  4. event_radar       事件风险雷达（分级动作，事件优先级最高）
  5. research_backtest 研究回测（默认隐藏，显式开启才出现）

硬约束：
  - 全部经产品契约白名单过滤，无买卖/信号禁词；
  - 数据断流/延迟显示空态，不把旧数据当实时；
  - 每段保留免责声明与样本局限。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from app.layers.core_position import CorePositionLayer
from app.layers.event import EventAction
from app.layers.intraday import THint
from app.service.product_contract import sanitize_product_view

DISCLAIMER = "规则提醒，不构成投资建议；不自动下单"
RESEARCH_NOTE = ("研究回测：640根日K/7只非随机票/OOS 192根/11笔交易；"
                 "统计意义极弱，不能做有效性结论")


def _empty_section(name: str, reason: str) -> Dict[str, Any]:
    return {"name": name, "empty": True, "reason": reason,
            "items": [], "disclaimer": DISCLAIMER}


def build_sections(
    *,
    core: Optional[CorePositionLayer] = None,
    t_hint: Optional[THint] = None,
    event_actions: Optional[Sequence[EventAction]] = None,
    swing_items: Optional[Sequence[Dict[str, Any]]] = None,
    research_enabled: bool = False,
    research_payload: Optional[Dict[str, Any]] = None,
    data_fresh: bool = True,
    data_note: str = "",
) -> Dict[str, Any]:
    """生成五分区视图；返回结构可直接交给 UI 渲染。"""
    sections: List[Dict[str, Any]] = []

    # 数据新鲜度：断流/延迟时全部显示空态，不把旧数据当实时
    if not data_fresh:
        why = data_note or "数据断流或延迟，暂不展示实时提示"
        for name in ("底仓纪律", "波段参考", "分时T辅助", "事件风险雷达"):
            sections.append(_empty_section(name, why))
        return sanitize_product_view({
            "position": "仓位纪律与风控助手",
            "research_mode": False,
            "discipline": {},
            "notifications": [],
            "disclaimer": DISCLAIMER,
            "sections": sections,
            "data_status": {"fresh": False, "note": why},
        })

    # 1. 底仓纪律
    core_items: List[Dict[str, Any]] = []
    if core is not None:
        rules = core.rules()
        core_items = [
            {"title": "底仓池", "body": "、".join(rules["universe"].get("broad_etf", []))},
            {"title": "仓位上限", "body": f"底仓总上限 {rules['max_core_pct']}%，"
                                   f"单票 {rules['max_single_pct']}%，行业 {rules['max_sector_pct']}%"},
            {"title": "调仓", "body": f"周期 {rules['rebalance_cycle']}，"
                                  f"最短持有 {rules['min_holding_months']} 个月，"
                                  f"偏离阈值 {rules['rebalance_band_pct']}% 才再平衡"},
        ]
    sections.append({"name": "底仓纪律", "items": core_items,
                     "empty": not core_items, "disclaimer": DISCLAIMER})

    # 2. 波段参考
    sw_items = [{"title": x.get("title", ""), "body": x.get("body", "")}
                for x in (swing_items or [])]
    sections.append({"name": "波段参考", "items": sw_items,
                     "empty": not sw_items,
                     "note": RESEARCH_NOTE, "disclaimer": DISCLAIMER})

    # 3. 分时T辅助
    t_items: List[Dict[str, Any]] = []
    if t_hint is not None:
        d = t_hint.to_dict()
        t_items = [{
            "title": "辅助提示" if d.get("enabled") else "暂不提示",
            "body": f"{d.get('reason', '')}；{d.get('cost_check', '')}；{d.get('risk', '')}",
        }]
    sections.append({"name": "分时T辅助", "items": t_items,
                     "empty": not t_items or not (t_hint and t_hint.enabled),
                     "note": "仅实时辅助，无跨日统计验证；不自动下单",
                     "disclaimer": DISCLAIMER})

    # 4. 事件风险雷达
    ev_items = []
    for a in (event_actions or []):
        ev_items.append({"title": a.title, "body": a.message})
    sections.append({"name": "事件风险雷达", "items": ev_items,
                     "empty": not ev_items,
                     "note": "风险事件最高优先级；消息出现不等于可操作机会",
                     "disclaimer": DISCLAIMER})

    # 5. 研究回测（默认隐藏）
    if research_enabled:
        sections.append({"name": "研究回测", "items": [], "empty": True,
                         "reason": "需显式开启研究模式；" + RESEARCH_NOTE,
                         "disclaimer": DISCLAIMER})

    view = {
        "position": "仓位纪律与风控助手",
        "research_mode": bool(research_enabled),
        "discipline": {},
        "notifications": [],
        "disclaimer": DISCLAIMER,
        "sections": sections,
        "data_status": {"fresh": True, "note": data_note or "数据正常"},
    }
    if research_enabled and research_payload is not None:
        view["research"] = research_payload
    return sanitize_product_view(view)

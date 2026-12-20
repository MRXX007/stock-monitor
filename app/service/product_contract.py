"""产品契约（纯计算，无 Qt / 无 I/O）：严格白名单 + 禁词校验。

产品定位：仓位纪律与风控助手。任何产品视图都不得出现买卖/信号/阈值字段。
本模块是唯一出口过滤器：product_view() 的返回值必须经过 sanitize_product_view()。
"""
from __future__ import annotations

import re
import warnings
from typing import Any, Dict, List, Optional, Sequence, Tuple

# 禁用字段/文案（大小写不敏感，子串匹配）
FORBIDDEN_TOKENS = (
    "buy", "sell", "signal", "recommend", "leading", "threshold",
    "买点", "卖点", "买入", "卖出", "信号", "推荐", "阈值", "偏多", "偏空",
)

# product_view 允许的一级字段（白名单）
ALLOWED_TOP_KEYS = ("position", "research_mode", "discipline", "notifications",
                    "disclaimer", "risk_display", "research", "sections", "data_status")

# 分区允许字段（UI 五分区）
ALLOWED_SECTION_KEYS = ("name", "items", "empty", "reason", "note", "disclaimer")
ALLOWED_SECTION_ITEM_KEYS = ("title", "body")

# discipline 允许字段
ALLOWED_DISCIPLINE_KEYS = ("trades_today", "consecutive_losses", "positions", "total_pct")

# 通知允许字段
ALLOWED_NOTIFICATION_KEYS = ("kind", "title", "body", "ts", "silent", "disclaimer", "data")

# 风控展示：产品口径只显示触发事件数，冷静期 bar 数为次要说明
ALLOWED_RISK_DISPLAY_KEYS = ("trigger_count", "cooldown_bar_count", "primary", "secondary", "note")


class ProductContractViolation(ValueError):
    pass


def _contains_forbidden(text: str) -> Optional[str]:
    low = str(text).lower()
    for token in FORBIDDEN_TOKENS:
        if token.lower() in low:
            return token
    return None


def check_product_view(view: Dict[str, Any]) -> List[str]:
    """返回违规项列表；空列表表示合规。"""
    problems: List[str] = []
    for key in view:
        if key not in ALLOWED_TOP_KEYS:
            problems.append(f"未知一级字段: {key}")
        bad = _contains_forbidden(key)
        if bad:
            problems.append(f"一级字段含禁词 {bad}: {key}")
    return problems


def sanitize_product_view(view: Dict[str, Any]) -> Dict[str, Any]:
    """白名单过滤 + 禁词剔除，返回可安全交付给前端的产品视图。"""
    src = view or {}
    out: Dict[str, Any] = {
        "position": "仓位纪律与风控助手",
        "research_mode": False,
        "discipline": {},
        "notifications": [],
        "disclaimer": "规则提醒，不构成投资建议",
    }
    # discipline：只保留白名单字段，且键名不得含禁词
    d = src.get("discipline") or {}
    if isinstance(d, dict):
        out["discipline"] = {k: v for k, v in d.items()
                             if k in ALLOWED_DISCIPLINE_KEYS and not _contains_forbidden(k)}
    # notifications：白名单 + 正文禁词检查
    for item in (src.get("notifications") or []):
        if not isinstance(item, dict):
            continue
        clean = {k: v for k, v in item.items() if k in ALLOWED_NOTIFICATION_KEYS}
        text = " ".join(str(clean.get(k, "")) for k in ("title", "body", "kind"))
        clean["disclaimer"] = "规则提醒，不构成投资建议"
        if _contains_forbidden(text):
            continue  # 含买卖/信号字样的通知不进入产品视图
        # data 内只保留因子解释白名单；explain 含禁词则剔除该条
        raw_data = clean.get("data")
        if isinstance(raw_data, dict):
            items = []
            for f in (raw_data.get("items") or []):
                if not isinstance(f, dict):
                    continue
                ftext = " ".join(str(f.get(k, "")) for k in ("factor", "explain", "label"))
                if _contains_forbidden(ftext):
                    continue
                items.append({k: f[k] for k in ("factor", "score", "explain", "label")
                              if k in f})
            clean["data"] = {"items": items, "label": "参考/解释"}
        out["notifications"].append(clean)
    # 风控展示：触发次数为主，冷静期 bar 数为次要说明
    rd = src.get("risk_display") or {}
    if isinstance(rd, dict):
        out["risk_display"] = {
            "trigger_count": int(rd.get("trigger_count", 0) or 0),
            "cooldown_bar_count": int(rd.get("cooldown_bar_count", 0) or 0),
            "primary": f"触发次数 {int(rd.get('trigger_count', 0) or 0)}",
            "secondary": f"冷静期覆盖 bar 数 {int(rd.get('cooldown_bar_count', 0) or 0)}",
            "note": "触发次数为状态机去重后的真实事件数；冷静期覆盖 bar 数为次要说明",
        }
    # UI 五分区：白名单 + 每项禁词过滤（含标题/正文）
    sections = []
    for sec in (src.get("sections") or []):
        if not isinstance(sec, dict):
            continue
        clean_sec = {k: v for k, v in sec.items() if k in ALLOWED_SECTION_KEYS}
        sec_text = " ".join(str(clean_sec.get(k, "")) for k in ("name", "reason", "note"))
        items = []
        for it in (clean_sec.get("items") or []):
            if not isinstance(it, dict):
                continue
            item = {k: v for k, v in it.items() if k in ALLOWED_SECTION_ITEM_KEYS}
            if _contains_forbidden(" ".join(str(item.get(k, "")) for k in ("title", "body"))):
                continue  # 含买卖/信号字样的分区项不进入产品视图
            items.append(item)
        clean_sec["items"] = items
        if _contains_forbidden(sec_text):
            continue  # 分区名/说明含禁词则整段剔除
        clean_sec["disclaimer"] = "规则提醒，不构成投资建议；不自动下单"
        sections.append(clean_sec)
    if sections:
        out["sections"] = sections
    ds = src.get("data_status")
    if isinstance(ds, dict):
        out["data_status"] = {"fresh": bool(ds.get("fresh", False)),
                              "note": str(ds.get("note", ""))}
    out["research_mode"] = bool(src.get("research_mode", False))
    if out["research_mode"] and isinstance(src.get("research"), dict):
        # 研究数据仅显式开启时出现，且原样隔离（产品路径不消费）
        out["research"] = src["research"]
    return out


def deprecated(name: str) -> None:
    """产品路径误调用旧接口时记录 warning（不抛异常，避免中断）。"""
    warnings.warn(
        f"[deprecated] {name} 属于研究模式接口，产品层应只调用 product_view()",
        DeprecationWarning, stacklevel=2,
    )

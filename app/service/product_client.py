"""统一产品客户端（纯 Python，无 Qt / 无网络依赖）。

桌面端 / 悬浮窗 / 任务栏 / 手机端共用的唯一数据入口：
  - 本地模式：直接持有 ServiceCore，调用 product_view()
  - 远程模式：从 HTTP /v1/product 拉取（手机端）
所有消费方只能通过本客户端取数，禁止直连旧信号接口。
"""
from __future__ import annotations

import json
import urllib.request
from typing import Any, Callable, Dict, Optional

from app.service.product_contract import (ProductContractViolation,
                                          check_product_view,
                                          sanitize_product_view)


class ProductClient:
    def __init__(self, core=None, *, url: str = "", token: str = ""):
        self.core = core
        self.url = url.rstrip("/")
        self.token = token
        self._last: Dict[str, Any] = {}
        self._on_update: Optional[Callable[[Dict[str, Any]], None]] = None

    def set_on_update(self, fn: Callable[[Dict[str, Any]], None]) -> None:
        self._on_update = fn

    # ---------- 唯一取数入口 ----------
    def product_view(self) -> Dict[str, Any]:
        if self.core is not None:
            view = self.core.product_view()
        elif self.url:
            req = urllib.request.Request(f"{self.url}/v1/product")
            if self.token:
                req.add_header("X-Auth-Token", self.token)
            with urllib.request.urlopen(req, timeout=5) as r:
                payload = json.loads(r.read().decode("utf-8"))
            view = payload.get("data") or {}
        else:
            view = {}
        # 双重保险：无论来源，都再过一次契约
        view = sanitize_product_view(view)
        problems = check_product_view(view)
        if problems:
            raise ProductContractViolation("；".join(problems))
        self._last = view
        return view

    def refresh(self) -> Dict[str, Any]:
        view = self.product_view()
        if self._on_update is not None:
            try:
                self._on_update(view)
            except Exception:
                pass
        return view

    def sections_view(self, *, data_fresh: bool = True, data_note: str = "",
                      research_enabled: bool = False) -> Dict[str, Any]:
        """五分区产品视图（底仓纪律/波段参考/分时T辅助/事件雷达/研究回测）。

        本地模式优先调用 core.sections_view()；远程/旧 core 降级为从
        product_view() 构造基本分区，保证任何消费方都只走产品入口。
        """
        import time as _time
        if self.core is not None and hasattr(self.core, "sections_view") and hasattr(self.core, "events"):
            view = self.core.sections_view(
                as_of_ts=_time.time(), core=getattr(self.core, "core_layer", None),
                data_fresh=data_fresh, data_note=data_note,
                research_enabled=research_enabled,
            )
        else:
            from app.layers.sections import build_sections
            view = build_sections(data_fresh=data_fresh, data_note=data_note,
                                  research_enabled=research_enabled)
        return sanitize_product_view(view)

    # ---------- 前端展示口径 ----------
    def risk_display(self) -> Dict[str, str]:
        """产品口径：触发次数为主，冷静期 bar 数为次要说明。"""
        rd = self._last.get("risk_display") or {}
        return {
            "primary": rd.get("primary", "触发次数 0"),
            "secondary": rd.get("secondary", "冷静期覆盖 bar 数 0"),
            "note": rd.get("note", ""),
        }

    def advisories(self) -> list:
        """纪律提示列表（来自 notifications + discipline，无买卖字段）。"""
        out = []
        for item in self._last.get("notifications") or []:
            out.append({
                "title": item.get("title", ""),
                "body": item.get("body", ""),
                "disclaimer": "规则提醒，不构成投资建议",
            })
        return out

    def factor_display(self) -> list:
        """因子解释只写状态描述，不写方向/建议。"""
        out = []
        for item in self._last.get("notifications") or []:
            data = item.get("data") or {}
            for f in data.get("items") or []:
                out.append({
                    "factor": f.get("factor", ""),
                    "state": str(f.get("score", 0)),
                    "label": "参考/解释",
                    "explain": f.get("explain", "技术面参考"),
                })
        return out

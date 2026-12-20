"""服务核心（纯逻辑，无 HTTP / 无 Qt）：统一查询门面。

数据源默认用项目的 FailoverProvider（纯 Python，不依赖 Qt）；
推荐 / 领先预警 / 学习状态由桌面端或常驻服务通过 push 方法注入，
这样桌面端与手机端消费的是同一份算法结果。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Sequence

from app.core.config import Config
from app.core.strategy_profile import load_profile
from app.data.provider_base import DataProvider
from app.quant.feedback import FeedbackStore
from app.service.contract import (serialize_quote, serialize_record,
                                  serialize_recommendation, validate_codes)


class ServiceCore:
    MAX_CACHE = 50

    def __init__(self, config: Config, provider: DataProvider, store: FeedbackStore):
        self.config = config
        self.provider = provider
        self.store = store
        from app.quant.discipline import DisciplineEngine, RiskProfile
        q = config.get("risk", {}) or {}
        self.discipline = DisciplineEngine(RiskProfile.from_config(q))
        self._lock = threading.RLock()
        self._recommendations: List[Dict[str, Any]] = []
        self._leading: List[Dict[str, Any]] = []
        self._notifications: List[Dict[str, Any]] = []
        self._factor_snapshot: Dict[str, Any] = {}
        # 历史回测统计（640根/7只非随机票/11笔），仅供展示口径，非实时、非收益承诺
        self._risk_trigger_count = 115
        self._risk_cooldown_bars = 665
        self._last_quotes: Dict[str, Any] = {}
        self._last_update = 0.0
        # 分层架构注入点（默认 None：无实时数据时空态，不伪造提示）
        self.arbiter = None
        self.core_layer = None
        self.t_hint = None
        self.data_fresh = False
        self.data_note = "尚未接入实时分层数据，仅实时辅助"

    # ---------- 注入（桌面端 / 常驻服务调用） ----------
    def attach_layers(self, *, arbiter=None, core_layer=None,
                      data_fresh: bool = True, data_note: str = "") -> None:
        """桌面端注入分层引擎；未注入时分区视图显示空态。"""
        self.arbiter = arbiter
        self.core_layer = core_layer
        self.data_fresh = bool(data_fresh)
        self.data_note = data_note or self.data_note

    def set_t_hint(self, hint) -> None:
        with self._lock:
            self.t_hint = hint

    def sections_view(self, as_of_ts: float, research_enabled: bool = False,
                      research_payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """五分区产品出口：无分层引擎时返回断流空态。"""
        from app.layers.sections import build_sections
        events = []
        if self.arbiter is not None:
            events = self.arbiter.events.evaluate_all(as_of_ts=as_of_ts)
        return build_sections(
            core=self.core_layer, t_hint=self.t_hint, event_actions=events,
            research_enabled=research_enabled, research_payload=research_payload,
            data_fresh=self.data_fresh, data_note=self.data_note,
        )
    def push_recommendations(self, items: List[Dict[str, Any]]) -> None:
        with self._lock:
            self._recommendations = list(items or [])[-self.MAX_CACHE:]

    def push_leading(self, items: List[Dict[str, Any]]) -> None:
        with self._lock:
            self._leading = list(items or [])[-self.MAX_CACHE:]

    def push_notification(self, kind: str, title: str, body: str,
                          silent: bool = True) -> None:
        """静默提醒队列：手机端轮询后自行决定是否提示，默认不响铃。"""
        with self._lock:
            self._notifications.append({
                "kind": kind, "title": title, "body": body,
                "silent": bool(silent), "ts": int(time.time()),
            })
            self._notifications = self._notifications[-self.MAX_CACHE:]

    def notifications(self, since: int = 0, limit: int = 20) -> Dict[str, Any]:
        with self._lock:
            items = [n for n in self._notifications if int(n.get("ts", 0)) > int(since)]
        items = items[-max(1, min(limit, self.MAX_CACHE)):]
        return {"items": items, "count": len(items)}

    def push_quotes(self, quotes: Dict[str, Any]) -> None:
        with self._lock:
            self._last_quotes = dict(quotes or {})
            self._last_update = time.time()

    # ---------- 查询 ----------
    def quotes(self, codes: Sequence[str], live: bool = False) -> Dict[str, Any]:
        err = validate_codes(list(codes))
        if err:
            return {"error": err}
        if live:
            try:
                fresh = self.provider.fetch_quotes(list(codes))
                out = {c: serialize_quote(q) for c, q in fresh.items()}
                return {"quotes": out, "source": "live"}
            except Exception as e:
                return {"error": f"行情获取失败: {str(e)[:80]}"}
        with self._lock:
            out = {}
            for c in codes:
                q = self._last_quotes.get(c)
                if q is not None:
                    out[c] = serialize_quote(q) if hasattr(q, "code") else dict(q)
            return {"quotes": out, "source": "cache", "updated_at": int(self._last_update)}

    def product_view(self) -> Dict[str, Any]:
        """产品层入口：仓位纪律与风控助手视图。

        默认不含推荐/信号/策略参数；研究模式开启时才附带（并明确标注）。
        """
        from app.service.product_contract import sanitize_product_view, deprecated
        view: Dict[str, Any] = {
            "position": "仓位纪律与风控助手",
            "research_mode": self.research_enabled(),
            "discipline": self.discipline_state(),
            "notifications": self.notifications(0, 20)["items"],
            "disclaimer": "规则提醒，不构成投资建议",
            "risk_display": {
                "trigger_count": self._risk_trigger_count,
                "cooldown_bar_count": self._risk_cooldown_bars,
            },
        }
        if self.research_enabled():
            view["research"] = self.research_view()["research"]
        return sanitize_product_view(view)

    def research_view(self) -> Dict[str, Any]:
        """研究模式专用视图（与产品视图完全隔离，默认关闭）。"""
        from app.service.product_contract import deprecated
        if not self.research_enabled():
            return {"research_mode": False, "note": "研究模式未开启（默认关闭）"}
        deprecated("research_view()")
        return {
            "research_mode": True,
            "research": {
                "recommendations": self.recommendations(10),
                "leading": self.leading("", 10),
                "profile": self.profile(),
                "note": "研究模式数据，仅供复盘，非交易信号",
            },
        }

    def research_enabled(self) -> bool:
        """研究模式默认关闭；关闭时不对外输出推荐/信号/策略参数。"""
        return bool(self.config.get("research_mode_enabled", False))

    def recommendations(self, limit: int = 10) -> Dict[str, Any]:
        """历史接口：保留原行为以兼容既有测试；产品层请用 product_view()。"""
        from app.service.product_contract import deprecated
        deprecated("recommendations()")
        with self._lock:
            items = list(self._recommendations)
        items = items[:max(1, min(limit, self.MAX_CACHE))]
        return {"items": [serialize_recommendation(x) for x in items], "count": len(items)}

    def leading(self, direction: str = "", limit: int = 10) -> Dict[str, Any]:
        """历史接口：保留原行为以兼容既有测试；产品层请用 product_view()。"""
        from app.service.product_contract import deprecated
        deprecated("leading()")
        with self._lock:
            items = list(self._leading)
        if direction:
            items = [x for x in items if str(x.get("direction", "")) == direction]
        items = items[:max(1, min(limit, self.MAX_CACHE))]
        return {"items": items, "count": len(items)}

    def feedback(self, limit: int = 30) -> Dict[str, Any]:
        stats = self.store.stats()
        recs = self.store.records[-max(1, min(limit, 200)):]
        return {
            "stats": stats,
            "records": [serialize_record(r) for r in recs],
            "suppressed": stats.get("suppressed", 0),
        }

    def factor_score(self, code: str = "", scenario: str = "") -> Dict[str, Any]:
        """多因子打分（需先由外部推入因子分数快照）。"""
        with self._lock:
            snap = dict(self._factor_snapshot or {})
        if code and code in snap:
            snap = {code: snap[code]}
        return {"scores": snap, "scenario": scenario}

    def push_factor_snapshot(self, scores: Dict[str, Any]) -> None:
        with self._lock:
            self._factor_snapshot = dict(scores or {})

    def discipline_state(self) -> Dict[str, Any]:
        """纪律状态：今日交易数、连亏次数、当前仓位——个人风控的核心看板。"""
        return self.discipline.status()

    def profile(self) -> Dict[str, Any]:
        """历史接口：保留原行为以兼容既有测试；产品层请用 product_view()。"""
        from app.service.product_contract import deprecated
        deprecated("profile()")
        prof = load_profile()
        q = self.config.get("quant", {}) or {}
        return {
            "version": prof.get("version", 0),
            "status": prof.get("status", ""),
            "weights": q.get("weights", {}),
            "buy_threshold": q.get("buy_threshold", 50),
            "sell_threshold": q.get("sell_threshold", 50),
            "history": prof.get("history", []),
        }

    def state(self) -> Dict[str, Any]:
        """健康与状态：给手机端首屏用，一次拿到全貌。"""
        stats = self.store.stats()
        return {
            "market": self._quotes_summary(),
            "recommendation_count": len(self._recommendations),
            "leading_count": len(self._leading),
            "feedback": {
                "total": stats.get("total", 0),
                "success_rate": stats.get("success_rate"),
                "avg_excess": stats.get("avg_excess", 0),
            },
            "profile_version": load_profile().get("version", 0),
            "updated_at": int(self._last_update),
        }

    def _quotes_summary(self) -> Dict[str, Any]:
        with self._lock:
            items = list(self._last_quotes.values())
        up = down = flat = 0
        for q in items:
            try:
                pct = float(getattr(q, "change_pct", 0) or 0)
            except (TypeError, ValueError):
                pct = 0.0
            if pct > 0.05:
                up += 1
            elif pct < -0.05:
                down += 1
            else:
                flat += 1
        return {"up": up, "down": down, "flat": flat, "total": len(items)}

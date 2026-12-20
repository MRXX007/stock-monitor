"""服务契约（纯计算，无 HTTP / 无 Qt）：版本化响应结构与请求校验。

所有接口统一返回 {"ok": bool, "version": "v1", "data": ..., "error": ...}，
桌面端与手机端消费同一份结构，避免双端逻辑漂移。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

API_VERSION = "v1"


@dataclass
class ApiResponse:
    ok: bool
    data: Any = None
    error: str = ""
    code: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok, "version": API_VERSION,
            "data": self.data, "error": self.error, "code": self.code,
            "ts": int(time.time()),
        }


def success(data: Any = None) -> ApiResponse:
    return ApiResponse(ok=True, data=data)


def failure(message: str, code: int = 400) -> ApiResponse:
    return ApiResponse(ok=False, error=message, code=code)


def require_fields(params: Dict[str, Any], fields: Sequence[str]) -> Optional[str]:
    for key in fields:
        if key not in params or params[key] in (None, ""):
            return f"缺少必填参数: {key}"
    return None


def validate_codes(codes: Any, max_count: int = 20) -> Optional[str]:
    if not isinstance(codes, list) or not codes:
        return "codes 必须是非空数组"
    if len(codes) > max_count:
        return f"codes 最多 {max_count} 个"
    for c in codes:
        if not isinstance(c, str) or len(c) > 20 or not c.strip():
            return "codes 含非法代码"
    return None


def serialize_quote(q) -> Dict[str, Any]:
    return {
        "code": q.code, "name": q.name, "price": q.price,
        "change_pct": q.change_pct, "volume": q.volume, "amount": q.amount,
        "turnover": q.turnover, "high": q.high, "low": q.low,
        "time": q.time, "status": q.status, "message": q.message,
    }


def serialize_signal(sig) -> Dict[str, Any]:
    return {
        "time": sig.time, "kind": sig.kind, "price": sig.price,
        "score": sig.score, "confidence": sig.confidence,
        "reason": sig.reason, "factors": list(sig.factors or []),
        "families": list(getattr(sig, "families", []) or []),
        "target_price": sig.target_price, "stop_price": sig.stop_price,
        "explain": dict(getattr(sig, "explain", {}) or {}),
    }


def serialize_record(rec) -> Dict[str, Any]:
    return {
        "id": rec.id, "code": rec.code, "name": rec.name, "kind": rec.kind,
        "time": rec.time, "price": rec.price, "score": rec.score,
        "status": rec.status, "outcome_pct": rec.outcome_pct,
        "excess_pct": rec.excess_pct, "path_quality": rec.path_quality,
        "reason": rec.reason, "analysis": rec.analysis,
    }


def serialize_recommendation(item: Dict[str, Any]) -> Dict[str, Any]:
    """推荐项已经是 dict（来自 bus 事件），只做字段白名单过滤。"""
    keys = ("code", "name", "kind", "time", "price", "score", "confidence",
            "rank_score", "target_price", "stop_price", "reasons", "families",
            "explain", "filters")
    return {k: item.get(k) for k in keys if k in item}

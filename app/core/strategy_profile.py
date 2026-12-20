"""策略版本管理（纯 I/O 封装，无 GUI）。

优化器不再直接改写用户的 config.json，而是产出带版本号的候选策略：
  - status = shadow：仅记录与对照，不参与信号计算；
  - status = active：由用户显式启用后，才覆盖权重 / 阈值 / 校准参数；
  - 旧版本保留，支持一键回滚。
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.core.config import app_dir
from app.quant.calibration import Calibration


def profile_path() -> str:
    return os.path.join(app_dir(), "strategy_profile.json")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def empty_profile() -> Dict[str, Any]:
    return {
        "version": 0, "status": "inactive", "created_at": "", "parent_version": 0,
        "weights": {}, "buy_threshold": None, "sell_threshold": None,
        "calibration": {}, "metrics": {}, "changes": [], "history": [],
    }


def load_profile(path: Optional[str] = None) -> Dict[str, Any]:
    p = path or profile_path()
    if not os.path.exists(p):
        return empty_profile()
    try:
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f) or {}
        if not isinstance(raw, dict):
            return empty_profile()
        base = empty_profile()
        base.update({k: v for k, v in raw.items() if k in base})
        return base
    except Exception:
        return empty_profile()


def save_profile(data: Dict[str, Any], path: Optional[str] = None) -> bool:
    p = path or profile_path()
    try:
        d = os.path.dirname(p)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def create_candidate(quant_cfg: Dict[str, Any], weights: Dict[str, float],
                     buy_threshold: float, sell_threshold: float,
                     calibration: Calibration, metrics: Dict[str, Any],
                     changes: List[str], path: Optional[str] = None) -> Dict[str, Any]:
    """基于当前 profile 生成下一版影子候选，保留历史用于回滚。"""
    prev = load_profile(path)
    base_w = dict(quant_cfg.get("weights") or {})
    base_w.update(prev.get("weights") or {})
    history = list(prev.get("history") or [])
    if prev.get("version", 0) > 0:
        history.append({
            "version": prev["version"], "status": prev.get("status", ""),
            "created_at": prev.get("created_at", ""),
            "changes": list(prev.get("changes") or []),
        })
    candidate = {
        "version": int(prev.get("version", 0) or 0) + 1,
        "status": "shadow",
        "created_at": _now(),
        "parent_version": int(prev.get("version", 0) or 0),
        "weights": deepcopy(weights or base_w),
        "buy_threshold": round(float(buy_threshold), 1),
        "sell_threshold": round(float(sell_threshold), 1),
        "calibration": calibration.to_dict(),
        "metrics": deepcopy(metrics or {}),
        "changes": list(changes),
        "history": history[-20:],
    }
    save_profile(candidate, path)
    return candidate


def set_status(version: int, status: str, path: Optional[str] = None) -> bool:
    """启用 / 停用某个版本；启用时其它版本自动失效。"""
    prof = load_profile(path)
    if int(prof.get("version", 0) or 0) != int(version):
        return False
    prof["status"] = "active" if status == "active" else "inactive"
    return save_profile(prof, path)


def quant_with_profile(quant_cfg: Dict[str, Any],
                       profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """仅 active 版本覆盖运行参数；shadow 版本不参与实盘信号。"""
    out = deepcopy(quant_cfg or {})
    prof = profile if isinstance(profile, dict) else load_profile()
    if str(prof.get("status", "")) != "active":
        return out
    w = dict(out.get("weights") or {})
    w.update(prof.get("weights") or {})
    out["weights"] = w
    for key in ("buy_threshold", "sell_threshold"):
        if prof.get(key) is not None:
            out[key] = prof[key]
    if prof.get("calibration"):
        out["calibration"] = prof["calibration"]
    out["profile_version"] = prof.get("version", 0)
    return out

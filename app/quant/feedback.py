"""算法提醒反馈闭环 v3：决策记录 / 路径评估 / 真实统计 / 版本化优化（纯逻辑，无 GUI）。

闭环流程：
  1. 信号 → DecisionRecord（含参考价、止盈止损、因子、权重快照、策略版本）；
  2. 每次刷新用「跟踪期内的路径高低价 + 基准指数」评估结果，交易分钟计时；
  3. 统计真实 Rank IC / IR / 分位单调性，取代旧版 ±1 均值冒充 IC；
  4. auto_optimize 只在样本充足、单调性通过、验证窗期望收益为正时产出
     带版本号的影子策略，不直接改写用户 config.json；可一键启用 / 回滚。
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from app.core.strategy_profile import create_candidate
from app.core.trading_calendar import parse_holidays, session_minutes_between
from app.quant.calibration import calibration_from_records
from app.quant.metrics import (daily_ic, information_ratio, quantile_returns,
                               rank_ic, validation_improves, walk_forward_split)
from app.quant.signals import DEFAULT_WEIGHTS, FACTOR_LABELS, clean_weights

MAX_RECORDS = 400
STATUS_LABELS = {"open": "待跟踪", "win": "成功", "loss": "失败", "neutral": "中性"}


def fmt_time(ts: Optional[float] = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time()).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class DecisionRecord:
    """一次算法提醒决策及其实际结果。新增字段均带默认值，兼容旧 feedback.json。"""
    id: str
    code: str
    name: str
    kind: str                      # buy / sell
    time: str                      # "YYYY-MM-DD HH:MM:SS"
    created_ts: float
    price: float
    score: float
    reason: str
    factors: List[str] = field(default_factory=list)
    decision: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    status: str = "open"
    outcome_time: str = ""
    outcome_price: float = 0.0
    outcome_pct: float = 0.0
    analysis: str = ""
    deadline_ts: float = 0.0
    # v3
    horizon_sessions: int = 30
    benchmark_code: str = ""
    benchmark_price: float = 0.0
    benchmark_outcome: float = 0.0
    excess_pct: float = 0.0
    path_high: float = 0.0
    path_low: float = 0.0
    path_quality: str = "snapshot"
    profile_version: int = 0


@dataclass
class OptimizationRecord:
    time: str
    samples: int
    success_rate: float
    changes: List[str] = field(default_factory=list)
    reason: str = ""
    effect: str = ""


def _from_dict(cls, data: dict):
    if not isinstance(data, dict):
        return None
    valid = {f.name for f in fields(cls)}
    try:
        return cls(**{k: v for k, v in data.items() if k in valid})
    except Exception:
        return None


class FeedbackStore:
    """提醒记录与优化记录的线程安全持久化存储（JSON）。"""
    MAX_RECORDS = MAX_RECORDS

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        self.records: List[DecisionRecord] = []
        self.optimizations: List[OptimizationRecord] = []
        self.suppressed = 0
        self._dirty = False
        self._last_save = 0.0
        self.load()

    def load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            recs = [_from_dict(DecisionRecord, d) for d in raw.get("records", [])]
            opts = [_from_dict(OptimizationRecord, d) for d in raw.get("optimizations", [])]
            with self._lock:
                self.records = [r for r in recs if r is not None][-MAX_RECORDS:]
                self.optimizations = [o for o in opts if o is not None][-200:]
                self.suppressed = int(raw.get("suppressed", 0) or 0)
        except Exception:
            self.records, self.optimizations, self.suppressed = [], [], 0

    def save(self) -> None:
        try:
            with self._lock:
                payload = {
                    "records": [asdict(r) for r in self.records],
                    "optimizations": [asdict(o) for o in self.optimizations],
                    "suppressed": self.suppressed,
                    "saved_at": fmt_time(),
                }
            d = os.path.dirname(self.path)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
            self._dirty = False
            self._last_save = time.time()
        except Exception:
            pass

    def flush(self) -> None:
        if self._dirty or self.records:
            self.save()

    def _save_throttled(self) -> None:
        if self._dirty and time.time() - self._last_save >= 2.0:
            self.save()

    def add_record(self, rec: DecisionRecord) -> None:
        with self._lock:
            self.records.append(rec)
            if len(self.records) > MAX_RECORDS:
                opens = [r for r in self.records if r.status == "open"]
                closed = [r for r in self.records if r.status != "open"]
                keep_closed = closed[-(MAX_RECORDS - len(opens)):] if len(opens) < MAX_RECORDS else []
                self.records = keep_closed + opens
            self._dirty = True
        self.save()

    def add_optimization(self, opt: OptimizationRecord) -> None:
        with self._lock:
            self.optimizations.append(opt)
            self.optimizations = self.optimizations[-200:]
            self._dirty = True
        self.save()

    def note_suppressed(self) -> None:
        with self._lock:
            self.suppressed += 1
            self._dirty = True
        self._save_throttled()

    def open_records(self) -> List[DecisionRecord]:
        with self._lock:
            return [r for r in self.records if r.status == "open"]

    @staticmethod
    def _factor_stats(recs: List[DecisionRecord]) -> Dict[str, dict]:
        """因子有效性：样本数、平滑胜率、真实 Rank IC / IR、近期胜率、平均超额收益。

        IC = Spearman(信号强度, 未来方向收益)；IR = 按交易日聚合 IC 的均值/标准差。
        样本不足时 IC / IR 强制为 0，防止自动优化过拟合。
        """
        out: Dict[str, dict] = {}
        for r in recs:
            if r.status not in ("win", "loss"):
                continue
            ret = r.excess_pct if r.excess_pct else r.outcome_pct
            for k in (r.factors or []):
                st = out.setdefault(k, {"samples": 0, "wins": 0, "losses": 0,
                                        "_pairs": [], "_recs": []})
                st["samples"] += 1
                st["_pairs"].append((r.score, ret))
                st["_recs"].append(r)
                if r.status == "win":
                    st["wins"] += 1
                else:
                    st["losses"] += 1
        for st in out.values():
            n = int(st["samples"])
            wins = int(st["wins"])
            st["rate"] = wins / n if n else 0.0
            st["rate_adj"] = round((wins + 1.0) / (n + 2.0), 3)
            pairs = st.pop("_pairs")
            subrecs = st.pop("_recs")
            st["ic"] = round(rank_ic(pairs), 3)
            st["ir"] = information_ratio(daily_ic(subrecs)) if n >= 10 else 0.0
            recent = [r for r in subrecs[-10:]]
            st["recent_rate"] = round((sum(1 for r in recent if r.status == "win") + 1.0) /
                                      (len(recent) + 2.0), 3)
            rets = [(r.excess_pct if r.excess_pct else r.outcome_pct) for r in subrecs]
            st["avg_excess"] = round(sum(rets) / len(rets), 4) if rets else 0.0
        return out

    def factor_stats(self) -> Dict[str, dict]:
        with self._lock:
            recs = list(self.records)
        return self._factor_stats(recs)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            recs = list(self.records)
            opts = list(self.optimizations)
            suppressed = self.suppressed

        def _calc(items: List[DecisionRecord]) -> dict:
            w = sum(1 for r in items if r.status == "win")
            l = sum(1 for r in items if r.status == "loss")
            n = sum(1 for r in items if r.status == "neutral")
            o = sum(1 for r in items if r.status == "open")
            decided = w + l
            rets = [r.outcome_pct for r in items if r.status in ("win", "loss")]
            exc = [r.excess_pct for r in items if r.status in ("win", "loss")]
            return {
                "total": len(items), "wins": w, "losses": l, "neutral": n, "open": o,
                "decided": decided, "success_rate": (w / decided) if decided else None,
                "avg_return": round(sum(rets) / len(rets), 3) if rets else 0.0,
                "avg_excess": round(sum(exc) / len(exc), 3) if exc else 0.0,
            }

        overall = _calc(recs)
        overall["by_kind"] = {
            "buy": _calc([r for r in recs if r.kind == "buy"]),
            "sell": _calc([r for r in recs if r.kind == "sell"]),
        }
        overall["factors"] = self._factor_stats(recs)
        overall["suppressed"] = suppressed
        overall["optimizations"] = len(opts)
        closed = [r for r in recs if r.status in ("win", "loss")]
        ics = daily_ic(closed)
        q = quantile_returns(closed)
        overall["metrics"] = {
            "daily_ic": ics, "ic": round(sum(v for _, v in ics) / len(ics), 4) if ics else 0.0,
            "ir": information_ratio(ics), "quantiles": q,
            "calibration": calibration_from_records(closed).to_dict(),
        }
        return overall


# ---------- 结果评估 ----------
def favorable_pct(kind: str, entry: float, price: float) -> float:
    if entry <= 0 or price <= 0:
        return 0.0
    return (price - entry) / entry * 100.0 if kind == "buy" else (entry - price) / entry * 100.0


def _number(value, default: float) -> float:
    try:
        v = float(value)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def evaluate_record(rec: DecisionRecord, price: float, now_ts: float,
                    quant_cfg: dict, factor_stats: Optional[Dict[str, dict]] = None,
                    *, path_high: Optional[float] = None,
                    path_low: Optional[float] = None,
                    benchmark_pct: Optional[float] = None) -> bool:
    """用最新价与跟踪期路径评估一条未结记录；判定成立时写入结果并返回 True。

    v3 口径：
      - 交易分钟计时（午休 / 隔夜 / 周末不推进）；
      - 有路径数据时按盘中最高/最低判定止盈止损，避免只看离散快照；
      - 胜负以相对基准的超额收益为主，基准缺失时退回绝对收益。
    """
    if rec.status != "open" or price <= 0 or rec.price <= 0:
        return False
    qcfg = quant_cfg or {}
    rp = rec.params if isinstance(rec.params, dict) else {}
    tp = _number(rp.get("take_profit_pct", qcfg.get("take_profit_pct", 0.8)), 0.8)
    sl = _number(rp.get("stop_loss_pct", qcfg.get("stop_loss_pct", 0.6)), 0.6)
    horizon = max(1, int(_number(qcfg.get("eval_horizon_minutes", 30), 30)))
    target = _number(rp.get("target_price", 0.0), 0.0)
    stop = _number(rp.get("stop_price", 0.0), 0.0)
    if target <= 0:
        target = rec.price * (1 + tp / 100.0) if rec.kind == "buy" else rec.price * (1 - tp / 100.0)
    if stop <= 0:
        stop = rec.price * (1 - sl / 100.0) if rec.kind == "buy" else rec.price * (1 + sl / 100.0)

    fav = favorable_pct(rec.kind, rec.price, price)
    bench_dir = 0.0
    if benchmark_pct is not None:
        b = _number(benchmark_pct, 0.0)
        bench_dir = b if rec.kind == "buy" else -b
    rec.excess_pct = round(fav - bench_dir, 3)
    decision_ret = rec.excess_pct if benchmark_pct is not None else fav

    # 路径高低：引擎按分钟序列提供；两者都提供时标记 intraday
    if path_high is not None:
        rec.path_high = round(max(float(path_high), rec.price, price), 4)
    if path_low is not None:
        rec.path_low = round(min(float(path_low), rec.price, price), 4)
    if path_high is not None and path_low is not None:
        rec.path_quality = "intraday"
    rec.benchmark_outcome = round(_number(benchmark_pct, 0.0), 4) if benchmark_pct is not None else 0.0

    hit_tp = hit_sl = False
    if rec.path_quality == "intraday":
        if rec.kind == "buy":
            hit_tp = rec.path_high >= target
            hit_sl = rec.path_low <= stop
        else:
            hit_tp = rec.path_low <= target
            hit_sl = rec.path_high >= stop
    else:
        hit_tp = decision_ret >= tp
        hit_sl = decision_ret <= -sl

    holidays = parse_holidays(qcfg.get("holidays"))
    elapsed = session_minutes_between(rec.created_ts, now_ts, holidays)
    status = None
    reason = ""
    # 路径同时触及两端时按不利方向判定（保守），避免把噪声算成成功
    if hit_sl:
        status = "loss"
        reason = f"走势反向波动触及失效价 {stop:.2f}（方向收益 {fav:+.2f}%，超额 {rec.excess_pct:+.2f}%）"
    elif hit_tp:
        status = "win"
        reason = f"达到目标价 {target:.2f}（方向收益 {fav:+.2f}%，超额 {rec.excess_pct:+.2f}%）"
    elif elapsed >= horizon:
        if decision_ret > 0.05:
            status = "win"
        elif decision_ret < -0.05:
            status = "loss"
        else:
            status = "neutral"
        reason = (f"跟踪期满（{elapsed:.0f}/{horizon} 交易分钟），方向收益 {fav:+.2f}%，"
                  f"超额 {rec.excess_pct:+.2f}%")
    if not status:
        return False

    fs = factor_stats or {}
    high, low = [], []
    for k in (rec.factors or []):
        st = fs.get(k) or {}
        if int(st.get("samples", 0)) >= 5:
            rate = float(st.get("rate_adj", 0.5))
            if rate >= 0.55:
                high.append(FACTOR_LABELS.get(k, k))
            elif rate <= 0.42:
                low.append(FACTOR_LABELS.get(k, k))
    names = [FACTOR_LABELS.get(k, k) for k in (rec.factors or [])] or ["综合评分"]
    if status == "win":
        extra = f"；稳定贡献因子：{'、'.join(high)}" if high else f"；贡献因子：{'、'.join(names)}"
    elif status == "loss":
        extra = (f"；主要拖累因子：{'、'.join(low)}（平滑胜率偏低，后续将降权）" if low
                 else "；信号后动能未能延续，判定为短线噪声波动")
    else:
        extra = "；多空力量均衡，未形成有效方向"
    rec.status = status
    rec.outcome_time = fmt_time(now_ts)
    rec.outcome_price = round(float(price), 4)
    rec.outcome_pct = round(fav, 3)
    rec.analysis = reason + extra + "。"
    return True


# ---------- 自动优化 ----------
def auto_optimize(config, store: FeedbackStore) -> Optional[OptimizationRecord]:
    """样本充足 + 单调性通过 + 验证窗为正时，产出影子策略版本。

    不直接改写 config.json 的 quant 权重 / 阈值；仅当
    quant.apply_optimization_to_config = true 时才兼容旧行为写回。
    """
    q = config.data.setdefault("quant", {})
    if not isinstance(q, dict):
        q = {}
        config.data["quant"] = q
    if not q.get("auto_optimize", True):
        return None
    st = store.stats()
    decided = int(st["wins"]) + int(st["losses"])
    min_samples = max(30, int(_number(q.get("min_samples", 30), 30)))
    if decided < min_samples:
        return None
    if decided <= int(_number(q.get("last_optimized_samples", 0), 0)):
        return None
    if store.optimizations:
        try:
            last = datetime.strptime(store.optimizations[-1].time, "%Y-%m-%d %H:%M:%S")
            if (datetime.now() - last).total_seconds() < 86400:
                return None
        except (ValueError, TypeError):
            pass

    closed = [r for r in store.records if r.status in ("win", "loss")]
    mono = quantile_returns(closed)
    if not mono.get("monotonic") or float(mono.get("spread", 0)) <= 0:
        return None
    train, valid = walk_forward_split(closed)
    if not validation_improves(train, valid):
        return None

    old_w = clean_weights(q.get("weights"))
    new_w = dict(old_w)
    changes: List[str] = []
    for fkey, fst in (st.get("factors") or {}).items():
        if fkey not in DEFAULT_WEIGHTS:
            continue
        n = int(fst.get("samples", 0))
        if n < 20:
            continue
        adj = _number(fst.get("rate_adj", 0.5), 0.5)
        ic = max(-0.5, min(0.5, _number(fst.get("ic", 0.0), 0.0)))
        ir = max(-0.5, min(0.5, _number(fst.get("ir", 0.0), 0.0)))
        recent = _number(fst.get("recent_rate", adj), adj)
        target = 1.0 + (adj - 0.5) * 1.2 + ic * 0.2 + ir * 0.1 + (recent - 0.5) * 0.3
        target = max(0.7, min(1.3, target))
        old = old_w.get(fkey, 1.0)
        alpha = min(0.25, 0.08 + n * 0.005)
        val = old * (1 - alpha) + target * alpha
        val = max(old * 0.90, min(old * 1.10, val))   # 单次 ≤10%
        val = max(0.7, min(1.3, val))                  # 累计 ≤30%
        val = round(val, 3)
        if abs(val - old) >= 0.02:
            new_w[fkey] = val
            changes.append(f"因子权重·{FACTOR_LABELS.get(fkey, fkey)} {old:.2f} → {val:.2f}"
                           f"(IC {ic:+.2f}/IR {ir:+.2f})")

    bt_old = _number(q.get("buy_threshold", 50), 50)
    st_old = _number(q.get("sell_threshold", 50), 50)
    bt_new = st_new = None
    for kind, key, label, cur in (("buy", "buy_threshold", "买入", bt_old),
                                  ("sell", "sell_threshold", "卖出", st_old)):
        subset = [r for r in closed[-20:] if r.kind == kind]
        if len(subset) < 8:
            continue
        rate = sum(1 for r in subset if r.status == "win") / len(subset)
        if rate < 0.45:
            new = min(72.0, cur + 2.0)
        elif rate > 0.62:
            new = max(35.0, cur - 2.0)
        else:
            new = cur
        if abs(new - cur) >= 0.01:
            changes.append(f"{label}阈值 {cur:g} → {new:g}（近{len(subset)}条胜率{rate:.0%}）")
            if kind == "buy":
                bt_new = new
            else:
                st_new = new
    if not changes:
        return None

    calib = calibration_from_records(closed)
    metrics = {
        "samples": decided, "success_rate": round(st["success_rate"] or 0, 4),
        "ic": round(st["metrics"]["ic"], 4), "ir": st["metrics"]["ir"],
        "quantiles": mono,
    }
    candidate = create_candidate(
        q, new_w,
        bt_new if bt_new is not None else bt_old,
        st_new if st_new is not None else st_old,
        calib, metrics, changes,
    )
    if q.get("apply_optimization_to_config", False):
        q["weights"] = new_w
        if bt_new is not None:
            q["buy_threshold"] = bt_new
        if st_new is not None:
            q["sell_threshold"] = st_new
        config.save()
    q["last_optimized_samples"] = decided
    config.save()

    opt = OptimizationRecord(
        time=fmt_time(), samples=decided, success_rate=round(st["success_rate"] or 0, 4),
        changes=changes,
        reason=(f"累计 {decided} 条已判定样本；分位单调性通过（价差 {mono['spread']:+.3f}），"
                f"验证窗期望收益为正；IC {metrics['ic']:+.3f} / IR {metrics['ir']:+.3f}。"),
        effect=(f"已生成影子策略 v{candidate['version']}，不自动生效；"
                f"可在统计面板启用或回滚。后续再有 {max(10, int(q.get('min_new_samples', 10)))} 条新结果将重新评估。"),
    )
    store.add_optimization(opt)
    return opt

"""
算法提醒反馈闭环：决策记录 / 结果跟踪 / 成败归因 / 参数自动优化（纯逻辑，无 GUI）。

闭环流程：
  1. 预警股票出现买卖信号 → 生成 DecisionRecord（提醒时间、股票、信号类型、
     触发依据、决策内容、当时阈值与权重快照），持久化到 feedback.json。
  2. 每次行情刷新用最新价检查未结记录：达到止盈/止损立即判定，或跟踪期满
     按方向收益判定 win / loss / neutral。
  3. 自动分析成败原因：结合触发因子与历史因子成功率，找出拖累因子 /
     贡献因子，写入 analysis。
  4. auto_optimize：样本足够后根据各因子历史成功率平滑调整 quant.weights，
     并按买入/卖出成功率调整 buy_threshold / sell_threshold，写入配置并
     追加优化记录，实现持续提升提醒成功率。
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.quant.signals import DEFAULT_WEIGHTS, FACTOR_LABELS, clean_weights

MAX_RECORDS = 400          # 记录上限，超出时丢弃最旧的已评估记录
STATUS_LABELS = {"open": "待跟踪", "win": "成功", "loss": "失败", "neutral": "中性"}


def fmt_time(ts: Optional[float] = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time()).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class DecisionRecord:
    """一次算法提醒决策及其实际结果。"""
    id: str
    code: str
    name: str
    kind: str                      # buy / sell
    time: str                      # 提醒时间 "YYYY-MM-DD HH:MM:SS"
    created_ts: float
    price: float                   # 提醒时价格
    score: float                   # 信号强度
    reason: str                    # 触发依据（算法给出的中文原因）
    factors: List[str] = field(default_factory=list)   # 触发因子 key
    decision: str = ""             # 决策内容（参考价/止盈止损/跟踪时长）
    params: Dict[str, Any] = field(default_factory=dict)  # 当时阈值/权重快照
    status: str = "open"           # open / win / loss / neutral
    outcome_time: str = ""
    outcome_price: float = 0.0
    outcome_pct: float = 0.0       # 方向收益(%)：买入涨为正，卖出跌为正
    analysis: str = ""             # 自动成败原因分析
    deadline_ts: float = 0.0       # 跟踪截止时间戳


@dataclass
class OptimizationRecord:
    """一次自动优化操作记录。"""
    time: str
    samples: int                   # 累计已判定样本数
    success_rate: float            # 优化前成功率 0~1
    changes: List[str] = field(default_factory=list)   # 具体调整项
    reason: str = ""               # 触发本次优化的原因
    effect: str = ""               # 预期效果 / 后续观察说明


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

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        self.records: List[DecisionRecord] = []
        self.optimizations: List[OptimizationRecord] = []
        self.suppressed = 0
        self._dirty = False
        self._last_save = 0.0
        self.load()

    # ---------- 持久化 ----------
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
            # 文件损坏时从空记录开始，不阻断启动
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
        """有改动时立即落盘（用于评估结果更新）。"""
        if self._dirty or self.records:
            self.save()

    def _save_throttled(self) -> None:
        if self._dirty and time.time() - self._last_save >= 2.0:
            self.save()

    # ---------- 写入 ----------
    def add_record(self, rec: DecisionRecord) -> None:
        with self._lock:
            self.records.append(rec)
            if len(self.records) > MAX_RECORDS:
                # 保留全部未结记录 + 最新的已结记录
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
        """记录一次因冷却期被抑制的重复提醒。"""
        with self._lock:
            self.suppressed += 1
            self._dirty = True
        self._save_throttled()

    # ---------- 查询 ----------
    def open_records(self) -> List[DecisionRecord]:
        with self._lock:
            return [r for r in self.records if r.status == "open"]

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
            rate = (w / decided) if decided else None
            rets = [r.outcome_pct for r in items if r.status in ("win", "loss")]
            avg = (sum(rets) / len(rets)) if rets else 0.0
            return {
                "total": len(items), "wins": w, "losses": l, "neutral": n, "open": o,
                "decided": decided, "success_rate": rate, "avg_return": round(avg, 3),
            }

        overall = _calc(recs)
        by_kind = {
            "buy": _calc([r for r in recs if r.kind == "buy"]),
            "sell": _calc([r for r in recs if r.kind == "sell"]),
        }
        overall["by_kind"] = by_kind
        overall["factors"] = self._factor_stats(recs)
        overall["suppressed"] = suppressed
        overall["optimizations"] = len(opts)
        return overall

    @staticmethod
    def _factor_stats(recs: List[DecisionRecord]) -> Dict[str, dict]:
        """因子有效性：样本数、原始胜率、拉普拉斯平滑胜率、IC/IR 与近期胜率。

        IC 用因子出现后的方向收益序列与理想方向的相关代理（win=+1 / loss=-1），
        IR = 均值 / 标准差，样本不足时强制收敛到 0，防止自动优化过拟合。
        """
        out: Dict[str, dict] = {}
        for r in recs:
            if r.status not in ("win", "loss"):
                continue
            for k in (r.factors or []):
                st = out.setdefault(k, {"samples": 0, "wins": 0, "losses": 0, "outcomes": []})
                st["samples"] += 1
                st["outcomes"].append(1.0 if r.status == "win" else -1.0)
                if r.status == "win":
                    st["wins"] += 1
                else:
                    st["losses"] += 1
        for st in out.values():
            n = int(st["samples"])
            wins = int(st["wins"])
            st["rate"] = wins / n if n else 0.0
            st["rate_adj"] = (wins + 1.0) / (n + 2.0)   # 贝叶斯平滑（先验 0.5）
            seq = st.pop("outcomes", [])
            if len(seq) >= 3:
                mean = sum(seq) / len(seq)
                var = sum((x - mean) ** 2 for x in seq) / (len(seq) - 1)
                sd = math.sqrt(var)
                st["ir"] = round(mean / sd, 3) if sd > 1e-9 else 0.0
                st["ic"] = round(mean, 3)
            else:
                st["ir"] = 0.0
                st["ic"] = 0.0
            recent = seq[-10:]
            st["recent_rate"] = round((sum(1 for x in recent if x > 0) + 1.0) /
                                      (len(recent) + 2.0), 3) if recent else st["rate_adj"]
            st["rate_adj"] = round(st["rate_adj"], 3)
        return out

    def factor_stats(self) -> Dict[str, dict]:
        with self._lock:
            recs = list(self.records)
        return self._factor_stats(recs)


# ---------- 结果评估 ----------
def favorable_pct(kind: str, entry: float, price: float) -> float:
    """方向收益(%)：买入看涨为正，卖出看跌为正。"""
    if entry <= 0 or price <= 0:
        return 0.0
    if kind == "buy":
        return (price - entry) / entry * 100.0
    return (entry - price) / entry * 100.0


def evaluate_record(rec: DecisionRecord, price: float, now_ts: float,
                    quant_cfg: dict, factor_stats: Optional[Dict[str, dict]] = None) -> bool:
    """用最新价评估一条未结记录；判定成立时写入结果与分析并返回 True。"""
    if rec.status != "open" or price <= 0 or rec.price <= 0:
        return False
    qcfg = quant_cfg or {}
    # 优先使用信号生成时的 ATR 动态止盈止损；旧记录退回全局配置
    rp = rec.params if isinstance(rec.params, dict) else {}
    try:
        tp = float(rp.get("take_profit_pct", qcfg.get("take_profit_pct", 0.8)))
    except (TypeError, ValueError):
        tp = float(qcfg.get("take_profit_pct", 0.8))
    try:
        sl = float(rp.get("stop_loss_pct", qcfg.get("stop_loss_pct", 0.6)))
    except (TypeError, ValueError):
        sl = float(qcfg.get("stop_loss_pct", 0.6))
    horizon = int(qcfg.get("eval_horizon_minutes", 30))
    fav = favorable_pct(rec.kind, rec.price, price)

    status = None
    reason = ""
    if fav >= tp:
        status = "win"
        reason = f"{rec.kind == 'buy' and '买入' or '卖出'}后 {horizon} 分钟跟踪期内有利波动 {fav:+.2f}%，达到止盈目标 +{tp:g}%"
    elif fav <= -sl:
        status = "loss"
        reason = f"走势反向波动 {fav:+.2f}%，触发止损线 -{sl:g}%"
    elif now_ts >= rec.deadline_ts:
        if fav > 0.05:
            status = "win"
            reason = f"跟踪期结束，方向收益 {fav:+.2f}% 小幅占优"
        elif fav < -0.05:
            status = "loss"
            reason = f"跟踪期结束，方向收益 {fav:+.2f}% 未能延续"
        else:
            status = "neutral"
            reason = f"跟踪期结束，价格基本持平（{fav:+.2f}%），中性结果"
    if not status:
        return False

    # 自动归因分析：结合触发因子与历史因子成功率
    fs = factor_stats or {}
    high, low = [], []
    for k in (rec.factors or []):
        st = fs.get(k) or {}
        if st.get("samples", 0) >= 2:
            rate = st.get("wins", 0) / max(1, st["samples"])
            if rate >= 0.6:
                high.append(FACTOR_LABELS.get(k, k))
            elif rate <= 0.45:
                low.append(FACTOR_LABELS.get(k, k))
    names = [FACTOR_LABELS.get(k, k) for k in (rec.factors or [])] or ["综合评分"]
    threshold = float(rec.params.get("buy_threshold" if rec.kind == "buy" else "sell_threshold", 50.0)) \
        if isinstance(rec.params, dict) else 50.0

    if status == "win":
        extra = f"；稳定贡献因子：{'、'.join(high)}" if high else f"；贡献因子：{'、'.join(names)}"
        analysis = f"{reason}{extra}。"
    elif status == "loss":
        if low:
            extra = f"；主要拖累因子：{'、'.join(low)}（历史成功率偏低，后续将下调权重）"
        elif rec.score <= threshold + 8:
            extra = "；信号强度接近阈值，属于弱信号，后续将收紧阈值过滤"
        else:
            extra = "；信号后动能未能延续，判定为短线噪声波动"
        analysis = f"{reason}{extra}。"
    else:
        analysis = f"{reason}；多空力量均衡，未形成有效方向。"

    rec.status = status
    rec.outcome_time = fmt_time(now_ts)
    rec.outcome_price = round(float(price), 4)
    rec.outcome_pct = round(fav, 3)
    rec.analysis = analysis
    return True


# ---------- 自动优化 ----------
def auto_optimize(config, store: FeedbackStore) -> Optional[OptimizationRecord]:
    """根据已评估结果自动调整因子权重与买卖阈值；有改动时返回优化记录。"""
    q = config.data.setdefault("quant", {})
    if not isinstance(q, dict):
        q = {}
        config.data["quant"] = q
    st = store.stats()
    decided = int(st["wins"]) + int(st["losses"])
    min_samples = max(4, int(q.get("min_samples", 8)))
    if decided < min_samples:
        return None
    # 没有新增评估样本时不重复调整（避免参数在相同数据上空转）
    if decided <= int(q.get("last_optimized_samples", 0) or 0):
        return None
    rate = st["success_rate"] if st["success_rate"] is not None else 0.0
    target = float(q.get("target_success_rate", 0.55))
    changes: List[str] = []
    # 近期样本优先：避免全历史成功率把已失效的旧模式一直保留
    recent = [r for r in store.records if r.status in ("win", "loss")][-20:]
    recent_rate = (sum(1 for r in recent if r.status == "win") / len(recent)) if recent else rate

    # 1) 买卖阈值：近 20 条成功率偏低收紧（少而精），偏高适度放宽；幅度按样本量收敛
    for kind, key, label in (("buy", "buy_threshold", "买入"), ("sell", "sell_threshold", "卖出")):
        subset = [r for r in recent if r.kind == kind]
        n = len(subset)
        cur = float(q.get(key, 50.0))
        new = cur
        if n >= 4:
            r = sum(1 for x in subset if x.status == "win") / n
            step = 3.0 if n >= 8 else 1.5
            if r < target - 0.05:
                new = min(72.0, cur + step)
            elif r > target + 0.13:
                new = max(35.0, cur - step)
        if abs(new - cur) >= 0.01:
            q[key] = round(new, 1)
            changes.append(f"{label}阈值 {cur:g} → {new:g}（近{n}条胜率{r if n >= 4 else 0:.0%}）")

    # 2) 因子权重：平滑胜率 + IR + 近期胜率共同决定，样本少则不动（防过拟合）
    old_w = clean_weights(q.get("weights"))
    new_w = dict(old_w)
    for fkey, fst in (st.get("factors") or {}).items():
        if fkey not in DEFAULT_WEIGHTS:
            continue
        n = int(fst.get("samples", 0))
        if n < 5:
            continue
        adj = float(fst.get("rate_adj", fst.get("rate", 0.5)))
        ir = max(-0.6, min(0.6, float(fst.get("ir", 0.0))))
        recent_r = float(fst.get("recent_rate", adj))
        tgt = 1.0 + (adj - 0.5) * 1.6 + ir * 0.3 + (recent_r - 0.5) * 0.4
        tgt = max(0.5, min(1.8, tgt))
        old = old_w.get(fkey, 1.0)
        # 样本量越大，目标权重话语权越高
        alpha = min(0.45, 0.15 + n * 0.02)
        val = round(max(0.5, min(1.8, old * (1 - alpha) + tgt * alpha)), 2)
        if abs(val - old) >= 0.03:
            new_w[fkey] = val
            changes.append(f"因子权重·{FACTOR_LABELS.get(fkey, fkey)} {old:.2f} → {val:.2f}"
                           f"(IC {float(fst.get('ic', 0)):+.2f}/IR {ir:+.2f})")

    if not changes:
        return None

    q["weights"] = new_w
    q["last_optimized_samples"] = decided
    config.save()
    reason = (
        f"累计评估 {decided} 条，整体成功率 {rate:.0%}，近 {len(recent)} 条 {recent_rate:.0%}"
        f"（目标 {target:.0%}；买入 {(st['by_kind']['buy'].get('success_rate') or 0):.0%} / "
        f"卖出 {(st['by_kind']['sell'].get('success_rate') or 0):.0%}）。"
        "近 20 条优先 + 因子 IC/IR 与样本量平滑，收紧低质量信号并强化稳定因子。"
    )
    opt = OptimizationRecord(
        time=fmt_time(), samples=decided, success_rate=round(rate, 4),
        changes=changes, reason=reason,
        effect=f"预期提升提醒成功率；后续再有 {max(3, int(q.get('min_new_samples', 6)))} 条新结果将重新评估。",
    )
    store.add_optimization(opt)
    return opt

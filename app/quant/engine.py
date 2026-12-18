"""
算法提醒引擎：实时积累预警股票的分时序列，识别买卖点并提醒，同时跟踪结果、
驱动参数自动优化。运行在刷新线程中，只通过总线信号通知 UI（无 Qt 控件依赖）。

流程（每次行情刷新调用 on_quotes）：
  1. 对未结的决策记录用最新价评估结果（止盈/止损/到期），写入成败分析。
  2. 对已设置预警且开启"算法买卖点提醒"的股票：
     - 首次用分时接口补齐当日历史，此后每次刷新追加/更新一个行情点（增量成交量）。
     - 运行多因子算法，出现"最新一根"的新信号时触发提醒；
       同一股票同方向在冷却期内重复出现则抑制并计数。
     - 生成决策记录（时间/股票/类型/依据/决策内容/阈值权重快照）并持久化、发信号。
  3. 低频检查：新评估样本足够时调用 auto_optimize 自动调整因子权重与阈值。
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from app.core.bus import bus
from app.core.config import Config
from app.core.models import MinutePoint, Quote
from app.data.provider_base import DataProvider
from app.quant.feedback import (
    DecisionRecord, FeedbackStore, auto_optimize, evaluate_record, fmt_time,
)
from app.quant.signals import QuantParams, clean_weights, detect_signals


class SignalAlertEngine:
    MAX_SERIES = 320            # 每只股票保留的最大分时点数
    OPT_CHECK_INTERVAL = 20     # 秒，自动优化检查最小间隔

    def __init__(self, provider: DataProvider, config: Config, store: FeedbackStore):
        self.provider = provider
        self.config = config
        self.store = store
        self._series: Dict[str, List[MinutePoint]] = {}
        self._seeded_day: Dict[str, str] = {}
        self._last_cum_vol: Dict[str, float] = {}
        self._seen_signals: set = set()          # (code, day, time, kind)
        self._last_alert_ts: Dict[Tuple[str, str], float] = {}
        self._day = self._today()
        self._last_opt_check = 0.0
        st = self.store.stats()
        self._last_evaluated = int(st.get("wins", 0)) + int(st.get("losses", 0))

    # ---------- 配置读取 ----------
    def _quant_cfg(self) -> dict:
        q = self.config.get("quant", {})
        return q if isinstance(q, dict) else {}

    @staticmethod
    def _today(ts: Optional[float] = None) -> str:
        return datetime.fromtimestamp(ts if ts is not None else time.time()).strftime("%Y-%m-%d")

    # ---------- 主入口（刷新线程调用） ----------
    def on_quotes(self, quotes: Dict[str, Quote]) -> None:
        now = time.time()
        day = self._today(now)
        if day != self._day:           # 跨交易日：清空当日分时与去重状态
            self._day = day
            self._series.clear()
            self._seeded_day.clear()
            self._seen_signals.clear()
            self._last_cum_vol.clear()

        ok_quotes = {
            c: q for c, q in (quotes or {}).items()
            if q is not None and q.status == "ok" and q.price > 0
        }
        if not ok_quotes:
            return

        # 1) 结果跟踪（覆盖所有未结记录）
        self._track_outcomes(ok_quotes, now)

        # 2) 预警股票的实时信号检测与提醒
        alerts = self.config.get("alerts", {}) or {}
        for code, cfg in alerts.items():
            if not isinstance(cfg, dict) or not cfg.get("enabled", True):
                continue
            if not cfg.get("algo_alert", True):
                continue
            q = ok_quotes.get(code)
            if q is None:
                continue
            try:
                self._process_code(code, q, now)
            except Exception:
                continue

        # 3) 自动优化（低频）
        self._maybe_optimize(now)

    # ---------- 分时序列积累 ----------
    def _feed_point(self, code: str, q: Quote, now: float) -> List[MinutePoint]:
        if self._seeded_day.get(code) != self._day:
            self._seed_series(code)
            self._last_cum_vol[code] = float(q.volume or 0.0)
        pts = self._series.setdefault(code, [])

        price0 = float(q.price or 0.0)
        calc_avg = 0.0
        if q.volume and q.volume > 0 and q.amount and q.amount > 0:
            calc_avg = float(q.amount) / (float(q.volume) * 100.0)   # 成交量单位：手
        last_avg = float(pts[-1].avg) if pts and pts[-1].avg else 0.0
        # 快照额/量算出的均价若数量级异常（部分数据源成交量单位不是手），
        # 优先沿用已种子化的分时均价，再退回现价，避免偏离百分比出现几十/几百%。
        if calc_avg > 0 and price0 > 0 and (price0 * 0.5 <= calc_avg <= price0 * 2.0):
            avg = calc_avg
        elif last_avg > 0 and price0 > 0 and (price0 * 0.5 <= last_avg <= price0 * 2.0):
            avg = last_avg
        else:
            avg = price0 or last_avg or 0.0
        t = datetime.fromtimestamp(now).strftime("%H:%M")
        last_cum = self._last_cum_vol.get(code)
        cum = float(q.volume or 0.0)
        delta = max(0.0, cum - last_cum) if (last_cum is not None and cum >= last_cum) else 0.0
        self._last_cum_vol[code] = cum

        price = round(float(q.price), 3)
        avg = round(avg if avg > 0 else q.price, 3)
        if pts and pts[-1].time == t:
            prev = pts[-1]
            pts[-1] = MinutePoint(time=t, price=price, avg=avg, volume=prev.volume + delta)
        else:
            pts.append(MinutePoint(time=t, price=price, avg=avg, volume=delta))
        if len(pts) > self.MAX_SERIES:
            del pts[: len(pts) - self.MAX_SERIES]
        return pts

    def _seed_series(self, code: str) -> None:
        """首次检测前用分时接口补齐当日历史，避免冷启动无法计算均线/RSI。"""
        pts: List[MinutePoint] = []
        try:
            data = self.provider.fetch_minutes(code)
            if getattr(data, "status", "") == "ok" and getattr(data, "points", None):
                for p in data.points[-self.MAX_SERIES:]:
                    if p.price and p.price > 0:
                        pts.append(MinutePoint(
                            time=str(p.time)[-5:], price=float(p.price),
                            avg=float(p.avg) if p.avg and p.avg > 0 else float(p.price),
                            volume=max(0.0, float(p.volume or 0.0)),
                        ))
        except Exception:
            pts = []
        self._series[code] = pts
        self._seeded_day[code] = self._day

    # ---------- 信号检测与提醒 ----------
    def _process_code(self, code: str, q: Quote, now: float) -> None:
        pts = self._feed_point(code, q, now)
        n = len(pts)
        if n < 12:
            return
        params = QuantParams.from_config(self._quant_cfg())
        sigs = detect_signals(pts, params)
        if not sigs:
            return

        fresh = []
        for sig in sigs:
            key = (code, self._day, sig.time, sig.kind)
            if key in self._seen_signals:
                continue
            self._seen_signals.add(key)
            # 只对最新位置（最多倒数第 2 根）确认的新信号提醒
            if sig.index >= n - 2:
                fresh.append(sig)
        if not fresh:
            return

        qcfg = self._quant_cfg()
        cooldown_sec = max(0.0, float(qcfg.get("alert_cooldown_minutes", 30))) * 60.0
        for sig in fresh:
            k = (code, sig.kind)
            last = self._last_alert_ts.get(k, 0.0)
            if cooldown_sec > 0 and now - last < cooldown_sec:
                self.store.note_suppressed()      # 重复提醒抑制
                continue
            self._fire_alert(code, q, sig, params, now, qcfg)
            self._last_alert_ts[k] = now

    def _fire_alert(self, code: str, q: Quote, sig, params: QuantParams,
                    now: float, qcfg: dict) -> None:
        horizon = max(1, int(qcfg.get("eval_horizon_minutes", 30)))
        name = q.name or code
        price = float(q.price)
        # v2：止盈止损按 ATR 动态生成，无 ATR 时退回配置固定值
        tp = float(qcfg.get("take_profit_pct", 0.8))
        sl = float(qcfg.get("stop_loss_pct", 0.6))
        target = float(getattr(sig, "target_price", 0.0) or 0.0)
        stop = float(getattr(sig, "stop_price", 0.0) or 0.0)
        if target > 0 and price > 0:
            tp = round(abs(target / price - 1.0) * 100.0, 2)
        if stop > 0 and price > 0:
            sl = round(abs(stop / price - 1.0) * 100.0, 2)
        regime = getattr(sig, "regime", "") or "震荡"
        location = getattr(sig, "location", "") or "中位"
        reg_cn = {"up": "上升趋势", "down": "下降趋势", "range": "震荡", "": "震荡"}.get(regime, regime)
        loc_cn = {"low": "低位区", "mid": "中位区", "high": "高位区", "": "中位区"}.get(location, location)
        conf = float(getattr(sig, "confidence", 0.0) or 0.0)
        if sig.kind == "buy":
            decision = (
                f"算法识别到买入参考点（强度 {sig.score:.0f}，置信度 {conf:.0%}，"
                f"{reg_cn}·{loc_cn}，ATR {getattr(sig, 'atr_pct', 0):.2f}%），参考价 {price:.2f}；"
                f"目标价 {target:.2f}（+{tp:g}%）/ 失效价 {stop:.2f}（-{sl:g}%），"
                f"跟踪 {horizon} 分钟；首次信号仅作试错参考，需量价二次确认后再考虑加仓。"
            )
        else:
            decision = (
                f"算法识别到卖出参考点（强度 {sig.score:.0f}，置信度 {conf:.0%}，"
                f"{reg_cn}·{loc_cn}，ATR {getattr(sig, 'atr_pct', 0):.2f}%），参考价 {price:.2f}；"
                f"目标价 {target:.2f}（-{tp:g}%）/ 失效价 {stop:.2f}（+{sl:g}%），"
                f"跟踪 {horizon} 分钟；若量能未持续配合，视为普通回撤而非趋势反转。"
            )
        rec = DecisionRecord(
            id=f"{code}-{int(now * 1000)}-{sig.kind}",
            code=code, name=name, kind=sig.kind, time=fmt_time(now),
            created_ts=now, price=round(price, 4), score=round(float(sig.score), 1),
            reason=sig.reason, factors=list(sig.factors or []), decision=decision,
            params={
                "buy_threshold": params.buy_threshold,
                "sell_threshold": params.sell_threshold,
                "take_profit_pct": tp,
                "stop_loss_pct": sl,
                "target_price": target,
                "stop_price": stop,
                "regime": getattr(sig, "regime", ""),
                "location": getattr(sig, "location", ""),
                "atr": getattr(sig, "atr", 0.0),
                "atr_pct": getattr(sig, "atr_pct", 0.0),
                "confidence": getattr(sig, "confidence", 0.0),
                "weights": clean_weights(params.weights),
            },
            status="open", deadline_ts=now + horizon * 60.0,
        )
        self.store.add_record(rec)
        bus().signal_alert_triggered.emit(rec)

    # ---------- 结果跟踪 ----------
    def _track_outcomes(self, quotes: Dict[str, Quote], now: float) -> None:
        opens = self.store.open_records()
        if not opens:
            return
        fstats = self.store.factor_stats()
        qcfg = self._quant_cfg()
        changed = False
        for rec in opens:
            q = quotes.get(rec.code)
            if q is None:
                continue
            if evaluate_record(rec, float(q.price), now, qcfg, fstats):
                changed = True
        if changed:
            self.store.flush()
            bus().feedback_updated.emit()

    # ---------- 自动优化 ----------
    def _maybe_optimize(self, now: float) -> None:
        qcfg = self._quant_cfg()
        if not qcfg.get("auto_optimize", True):
            return
        if now - self._last_opt_check < self.OPT_CHECK_INTERVAL:
            return
        self._last_opt_check = now
        st = self.store.stats()
        decided = int(st.get("wins", 0)) + int(st.get("losses", 0))
        min_samples = max(4, int(qcfg.get("min_samples", 8)))
        min_new = max(1, int(qcfg.get("min_new_samples", 6)))
        if decided < min_samples or decided - self._last_evaluated < min_new:
            return
        self._last_evaluated = decided
        rec = auto_optimize(self.config, self.store)
        if rec is not None:
            bus().feedback_updated.emit()

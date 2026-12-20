"""算法提醒引擎 v3：实时积累分时序列、检测信号、生成推荐、评估结果并驱动参数优化。

运行在刷新线程中，只通过总线信号通知 UI（无 Qt 控件依赖）。
相对 v2 的改造：
  - 使用 active 策略版本覆盖权重/阈值（shadow 版本不生效）；
  - 注入基准指数状态：弱市买入降权，结果评估使用相对收益；
  - 评估传入跟踪期路径高低价，避免只用离散快照判定止盈止损；
  - 横截面排序后发出推荐 Top-N 事件，供桌面面板与后续移动端共用。
"""
from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from app.core.bus import bus
from app.core.config import Config, app_dir
from app.core.models import MinutePoint, Quote
from app.core.strategy_profile import empty_profile, load_profile, profile_path, quant_with_profile
from app.core.trading_calendar import parse_holidays, session_minutes_between, session_slice
from app.data.provider_base import DataProvider
from app.quant.explain import brief
from app.quant.feedback import (DecisionRecord, FeedbackStore, auto_optimize,
                                evaluate_record, fmt_time)
from app.quant.incremental import IncrementalLearner
from app.quant.leading import (FEATURE_NAMES, WARM as LEADING_WARM,
                               _rule_score, detect_leading, extract_features, _series)
from app.quant.online_model import OnlineLogistic
from app.quant.sample_store import (SignalSample, SampleStore, sample_db_path,
                                    samples_to_training)
from app.quant.recommend import market_bias, rank_recommendations
from app.quant.signals import QuantParams, clean_weights, detect_signals


class SignalAlertEngine:
    MAX_SERIES = 320
    OPT_CHECK_INTERVAL = 20

    def __init__(self, provider: DataProvider, config: Config, store: FeedbackStore):
        self.provider = provider
        self.config = config
        self.store = store
        self._series: Dict[str, List[MinutePoint]] = {}
        self._seeded_day: Dict[str, str] = {}
        self._last_cum_vol: Dict[str, float] = {}
        self._seen_signals: set = set()
        self._last_alert_ts: Dict[Tuple[str, str], float] = {}
        self._day = self._today()
        self._last_opt_check = 0.0
        st = self.store.stats()
        self._last_evaluated = int(st.get("wins", 0)) + int(st.get("losses", 0))
        self._benchmark_code = ""
        self._benchmark_price = 0.0
        self._benchmark_change = 0.0
        self._profile_cache = None
        self._profile_mtime = -1.0
        # v4 领先预警
        self._leading_models: Dict[str, OnlineLogistic] = {
            "up_risk": OnlineLogistic(), "down_risk": OnlineLogistic(),
        }
        self._last_leading_train = 0.0
        self._seen_leading: set = set()
        # v5 样本库与增量学习
        self.samples = SampleStore()
        self._learners = {
            d: IncrementalLearner(path=os.path.join(app_dir(), f"learner_{d}.json"))
            for d in ("up_risk", "down_risk")
        }
        self._last_learn_ts = 0.0
        self._last_cleanup_ts = 0.0
        self._sample_seen: set = set()

    # ---------- 配置 / 策略版本 ----------
    def _profile(self) -> dict:
        """按文件修改时间缓存 profile，避免每个刷新周期重复读磁盘。"""
        p = profile_path()
        try:
            mt = os.path.getmtime(p)
        except OSError:
            mt = 0.0
        if mt != self._profile_mtime or self._profile_cache is None:
            self._profile_cache = load_profile(p) if mt else empty_profile()
            self._profile_mtime = mt
        return self._profile_cache

    def _quant_cfg(self) -> dict:
        q = self.config.get("quant", {})
        if not isinstance(q, dict):
            q = {}
        return quant_with_profile(q, self._profile())

    @staticmethod
    def _today(ts: Optional[float] = None) -> str:
        return datetime.fromtimestamp(ts if ts is not None else time.time()).strftime("%Y-%m-%d")

    # ---------- 基准指数 ----------
    def on_indices(self, indices: Dict[str, Quote]) -> None:
        """指数快照由刷新线程转发；用于市场门控与相对收益评估。"""
        if not indices:
            return
        cfg = self._quant_cfg()
        preferred = str(cfg.get("benchmark", "sh.000300") or "sh.000300")
        q = indices.get(preferred)
        if q is None or getattr(q, "status", "") != "ok" or not q.price:
            for code, cand in indices.items():
                if cand is not None and getattr(cand, "status", "") == "ok" and cand.price > 0:
                    preferred, q = code, cand
                    break
        if q is not None and getattr(q, "status", "") == "ok" and q.price > 0:
            self._benchmark_code = preferred
            self._benchmark_price = float(q.price)
            self._benchmark_change = float(getattr(q, "change_pct", 0.0) or 0.0)

    # ---------- 主入口 ----------
    def on_quotes(self, quotes: Dict[str, Quote]) -> None:
        now = time.time()
        day = self._today(now)
        if day != self._day:
            self._day = day
            self._series.clear()
            self._seeded_day.clear()
            self._seen_signals.clear()
            self._last_cum_vol.clear()
            self._seen_leading.clear()
            self._sample_seen.clear()
            self._last_leading_train = 0.0

        ok_quotes = {
            c: q for c, q in (quotes or {}).items()
            if q is not None and q.status == "ok" and q.price > 0
        }
        if not ok_quotes:
            return
        self._track_outcomes(ok_quotes, now)
        # v4：先给全部自选股喂分时点并检测领先预警，不依赖是否开启算法提醒
        # v5：全标的采样 → 成熟评估 → 低频增量学习（取代旧的每日批量训练）
        self._sample_and_warn(ok_quotes, now)
        self._mature_samples(now)
        self._maybe_learn(now)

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
        self._maybe_optimize(now)

    # ---------- 分时序列 ----------
    def _feed_point(self, code: str, q: Quote, now: float) -> List[MinutePoint]:
        if self._seeded_day.get(code) != self._day:
            self._seed_series(code)
            self._last_cum_vol[code] = float(q.volume or 0.0)
        pts = self._series.setdefault(code, [])
        price0 = float(q.price or 0.0)
        calc_avg = 0.0
        if q.volume and q.volume > 0 and q.amount and q.amount > 0:
            calc_avg = float(q.amount) / (float(q.volume) * 100.0)
        last_avg = float(pts[-1].avg) if pts and pts[-1].avg else 0.0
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
        quality = "ok" if avg > 0 and price0 > 0 and price0 * 0.5 <= avg <= price0 * 2.0 else "degraded"
        if pts and pts[-1].time == t:
            prev = pts[-1]
            pts[-1] = MinutePoint(time=t, price=price, avg=avg, volume=prev.volume + delta,
                                  quality=quality)
        else:
            pts.append(MinutePoint(time=t, price=price, avg=avg, volume=delta, quality=quality))
        if len(pts) > self.MAX_SERIES:
            del pts[: len(pts) - self.MAX_SERIES]
        return pts

    def _seed_series(self, code: str) -> None:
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
                            volume_type=getattr(p, "volume_type", "incremental"),
                            quality=getattr(p, "quality", "ok"),
                        ))
        except Exception:
            pts = []
        self._series[code] = pts
        self._seeded_day[code] = self._day

    # ---------- v5 样本采集 / 成熟评估 / 增量学习 ----------
    def _sample_and_warn(self, quotes: Dict[str, Quote], now: float) -> None:
        """对全部自选股采样领先特征并发布 watch/trigger 预警。

        采样不依赖是否开启算法提醒——这是修复旧闭环选择偏差的关键。
        """
        qcfg = self._quant_cfg()
        if not qcfg.get("leading_enabled", True):
            return
        sample_on = bool(qcfg.get("sample_enabled", True))
        threshold = float(qcfg.get("sample_threshold", 15))
        interval = max(1, int(qcfg.get("sample_interval_minutes", 2)))
        horizon = max(3, int(qcfg.get("outcome_horizon_minutes", 10)))
        fresh = []
        for code, q in quotes.items():
            try:
                pts = self._feed_point(code, q, now)
                if len(pts) < LEADING_WARM + 5:
                    continue
                ctx = _series(pts)
                # 全标的采样：按间隔抽样，避免每分钟每方向都写库
                if sample_on:
                    for i in range(LEADING_WARM, len(pts), interval):
                        f = extract_features(pts, i, ctx)
                        if f is None:
                            continue
                        for direction in ("up_risk", "down_risk"):
                            rule, _ = _rule_score(f, direction)
                            if rule < threshold:
                                continue
                            key = (code, self._day, pts[i].time, direction)
                            if key in self._sample_seen:
                                continue
                            self._sample_seen.add(key)
                            self.samples.add(SignalSample(
                                code=code, time_ts=now - (len(pts) - 1 - i) * 60.0,
                                time_str=str(pts[i].time)[-5:], direction=direction,
                                features={k: round(float(v), 6) for k, v in f.items()},
                                entry_price=float(pts[i].price), horizon=horizon,
                                score=round(rule, 1),
                            ))
                for sig in detect_leading(pts, code, self._leading_models):
                    key = (code, self._day, sig.time, sig.direction, sig.level)
                    if key in self._seen_leading:
                        continue
                    self._seen_leading.add(key)
                    fresh.append(sig)
            except Exception:
                continue
        if fresh:
            bus().leading_signal_detected.emit([s.to_dict() for s in fresh[:20]])

    def _mature_samples(self, now: float) -> None:
        """跟踪期结束后，用真实后续价格给样本打标签。"""
        qcfg = self._quant_cfg()
        target = float(qcfg.get("outcome_target_pct", 0.25))
        holidays = parse_holidays(qcfg.get("holidays"))
        for sample in self.samples.pending(300):
            pts = self._series.get(sample.code) or []
            idx = next((i for i, p in enumerate(pts)
                        if str(p.time)[-5:] == sample.time_str[-5:]), None)
            if idx is None:
                continue
            try:
                elapsed = session_minutes_between(sample.time_ts, now, holidays)
            except Exception:
                continue
            if elapsed < sample.horizon:
                continue
            window = [p.price for p in pts[idx + 1: idx + 1 + sample.horizon] if p.price > 0]
            if not window:
                continue
            if sample.direction == "up_risk":
                outcome = (sample.entry_price / min(window) - 1.0) * 100.0
            else:
                outcome = (max(window) / sample.entry_price - 1.0) * 100.0
            self.samples.mature(sample.id, round(outcome, 4),
                                1 if outcome >= target else 0)

    def _maybe_learn(self, now: float) -> None:
        """低频增量学习；退化时自动回滚 / 禁用模型。"""
        if now - self._last_learn_ts < 300:
            return
        self._last_learn_ts = now
        if not self._quant_cfg().get("learn_enabled", True):
            return
        matured = self.samples.matured(limit=3000)
        for direction in ("up_risk", "down_risk"):
            try:
                pairs = samples_to_training(matured, direction, FEATURE_NAMES)
                report = self._learners[direction].update(pairs)
                model = self._learners[direction].model
                self._leading_models[direction] = model if model.fitted else OnlineLogistic()
                if report.action in ("fit", "updated", "rollback", "disabled"):
                    bus().feedback_updated.emit()
            except Exception:
                continue
        if now - self._last_cleanup_ts > 86400:
            self._last_cleanup_ts = now
            self.samples.cleanup()

    # ---------- 信号检测与推荐 ----------
    def _process_code(self, code: str, q: Quote, now: float) -> None:
        pts = self._feed_point(code, q, now)
        n = len(pts)
        if n < 12:
            return
        qcfg = self._quant_cfg()
        params = QuantParams.from_config(qcfg)
        params.market_bias = (market_bias(self._benchmark_change)
                              if qcfg.get("market_gate", True) else 1.0)
        params.profile_version = int(qcfg.get("profile_version", 0) or 0)
        sigs = detect_signals(pts, params)
        if not sigs:
            return

        fresh = []
        for sig in sigs:
            key = (code, self._day, sig.time, sig.kind)
            if key in self._seen_signals:
                continue
            self._seen_signals.add(key)
            if sig.index >= n - 2:
                fresh.append(sig)
        if not fresh:
            return

        # 横截面排序（当前批次候选），结果走总线供 UI / 后续移动端消费
        try:
            recs = rank_recommendations(
                {code: s for s in fresh}, {code: q},
                min_amount=float(qcfg.get("min_amount", 0) or 0),
                limit_pct=float(qcfg.get("limit_pct", 9.8) or 9.8),
                top_n=int(qcfg.get("max_recommendations", 5) or 5),
            )
            if recs:
                bus().recommendations_updated.emit([r.to_dict() for r in recs])
        except Exception:
            pass

        cooldown_sec = max(0.0, float(qcfg.get("alert_cooldown_minutes", 30))) * 60.0
        for sig in fresh:
            k = (code, sig.kind)
            last = self._last_alert_ts.get(k, 0.0)
            if cooldown_sec > 0 and now - last < cooldown_sec:
                self.store.note_suppressed()
                continue
            self._fire_alert(code, q, sig, params, now, qcfg)
            self._last_alert_ts[k] = now

    def _fire_alert(self, code: str, q: Quote, sig, params: QuantParams,
                    now: float, qcfg: dict) -> None:
        horizon = max(1, int(qcfg.get("eval_horizon_minutes", 30)))
        name = q.name or code
        price = float(q.price)
        tp = float(qcfg.get("take_profit_pct", 0.8))
        sl = float(qcfg.get("stop_loss_pct", 0.6))
        target = float(getattr(sig, "target_price", 0.0) or 0.0)
        stop = float(getattr(sig, "stop_price", 0.0) or 0.0)
        if target > 0 and price > 0:
            tp = round(abs(target / price - 1.0) * 100.0, 2)
        if stop > 0 and price > 0:
            sl = round(abs(stop / price - 1.0) * 100.0, 2)
        conf = float(getattr(sig, "confidence", 0.0) or 0.0)
        decision = (
            f"{brief(sig)}；参考价 {price:.2f}，目标价 {target:.2f}（+{tp:g}%）/ "
            f"失效价 {stop:.2f}（-{sl:g}%），按 {horizon} 个交易分钟评估。"
            f"相对基准 {self._benchmark_code or '未配置'}；首次信号仅作试错参考，"
            f"需量价二次确认后再考虑加仓。"
        )
        rec = DecisionRecord(
            id=f"{code}-{int(now * 1000)}-{sig.kind}",
            code=code, name=name, kind=sig.kind, time=fmt_time(now),
            created_ts=now, price=round(price, 4), score=round(float(sig.score), 1),
            reason=sig.reason, factors=list(sig.factors or []), decision=decision,
            params={
                "buy_threshold": params.buy_threshold,
                "sell_threshold": params.sell_threshold,
                "take_profit_pct": tp, "stop_loss_pct": sl,
                "target_price": target, "stop_price": stop,
                "regime": getattr(sig, "regime", ""),
                "location": getattr(sig, "location", ""),
                "atr": getattr(sig, "atr", 0.0),
                "atr_pct": getattr(sig, "atr_pct", 0.0),
                "confidence": conf,
                "weights": clean_weights(params.weights),
                "families": list(getattr(sig, "families", []) or []),
            },
            status="open", deadline_ts=now + horizon * 60.0,
            horizon_sessions=horizon,
            benchmark_code=self._benchmark_code,
            benchmark_price=round(self._benchmark_price, 4),
            profile_version=int(params.profile_version),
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
        end_hm = datetime.fromtimestamp(now).strftime("%H:%M")
        for rec in opens:
            q = quotes.get(rec.code)
            if q is None:
                continue
            path_high = path_low = None
            pts = self._series.get(rec.code) or []
            if pts:
                start_hm = str(rec.time)[11:16] if len(str(rec.time)) >= 16 else ""
                lo, hi = session_slice([p.time for p in pts], start_hm, end_hm)
                window = pts[lo:hi]
                if window:
                    path_high = max(p.price for p in window)
                    path_low = min(p.price for p in window)
            bench = None
            if (rec.benchmark_code and rec.benchmark_code == self._benchmark_code
                    and rec.benchmark_price > 0 and self._benchmark_price > 0):
                bench = (self._benchmark_price / rec.benchmark_price - 1.0) * 100.0
            if evaluate_record(rec, float(q.price), now, qcfg, fstats,
                               path_high=path_high, path_low=path_low,
                               benchmark_pct=bench):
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
        min_new = max(1, int(qcfg.get("min_new_samples", 6)))
        if decided - self._last_evaluated < min_new:
            return
        self._last_evaluated = decided
        rec = auto_optimize(self.config, self.store)
        if rec is not None:
            bus().feedback_updated.emit()

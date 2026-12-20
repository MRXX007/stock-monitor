"""定时刷新管理器：QThread 后台拉取行情，主线程安全更新 UI。"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime
from typing import Dict, List, Optional

from app.core.bus import bus
from app.core.config import Config
from app.core.models import AlertEvent, Quote
from app.data.provider_base import DataProvider
from app.quant.rapid import RapidMoveMonitor
from app.qt_compat import QObject, QThread, Signal, Slot

# 涨跌阈值提醒：仅交易时段内触发；同一股重复到达阈值时按冷却时间/百分比变化去重
ALERT_WINDOWS = ((9 * 60 + 25, 11 * 60 + 30), (13 * 60, 15 * 60))
ALERT_REPEAT_COOLDOWN_MIN = 10
ALERT_REPEAT_PCT_DELTA = 2.0
# 自选近 5/10/20 日涨幅：后台日K缓存，5 分钟刷新一次
PERIOD_DAYS = (5, 10, 20)
PERIOD_REFRESH_SEC = 300


def _alert_minute_of(q: Quote) -> Optional[float]:
    """从快照时间中提取 HH:MM(:SS) 并换算为当天的分钟数；无法解析返回 None。"""
    m = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", q.time or "")
    if not m:
        return None
    try:
        h, minute, second = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    except (TypeError, ValueError):
        return None
    if not (0 <= h <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    return h * 60 + minute + second / 60.0


def in_alert_window(q: Quote, now: Optional[datetime] = None) -> bool:
    """提醒时段：09:25–11:30、13:00–15:00（含边界）。"""
    minute = _alert_minute_of(q)
    if minute is None:
        now = now or datetime.now()
        minute = now.hour * 60 + now.minute + now.second / 60.0
    return any(start <= minute <= end for start, end in ALERT_WINDOWS)


def _safe_number(value) -> Optional[float]:
    """脏配置/缺失行情返回 None，避免单只股票预警异常中断整轮刷新。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


class RefreshWorker(QObject):
    """运行在 QThread 中，定时拉取快照并检测预警。"""
    finished = Signal()
    error = Signal(str)
    _start = Signal()

    def __init__(self, provider: DataProvider, config: Config, engine=None):
        super().__init__()
        self.provider = provider
        self.config = config
        self.engine = engine          # SignalAlertEngine（可选）
        self.rapid = RapidMoveMonitor(config)   # 自选股 5 分钟异动提醒（默认开启）
        self._running = True
        self._last_quotes: Dict[str, Quote] = {}
        self._alert_fired: Dict[str, str] = {}   # code -> 'up'/'down'，用于边沿触发去抖
        # code -> {'day','edge','ts','pct','price'}：记录上次实际提醒，用于 10 分钟 / 2% 去重
        self._alert_state: Dict[str, dict] = {}
        self._period_cache: Dict[str, tuple] = {}
        self._period_sig: tuple = ()
        self._last_period_ts = 0.0
        self._start.connect(self.run_loop)

    def stop(self) -> None:
        self._running = False

    def kickoff(self) -> None:
        self._start.emit()

    @Slot()
    def run_loop(self) -> None:
        while self._running:
            try:
                self._tick()
            except Exception as e:
                bus().status_changed.emit("error", f"刷新异常：{str(e)[:60]}")
            # 分段 sleep 以便快速响应停止
            interval = max(2, int(self.config.get("refresh_interval", 5)))
            for _ in range(interval * 4):
                if not self._running:
                    break
                time.sleep(0.25)

        self.finished.emit()

    def _tick(self) -> None:
        codes = self.config.watchlist()
        idxs = self.config.indices()
        ok_count = 0
        err_count = 0

        if codes:
            quotes = self.provider.fetch_quotes(codes)
            for code, q in quotes.items():
                if q.status == "ok":
                    ok_count += 1
                else:
                    err_count += 1
            bus().quotes_updated.emit(quotes)
            self._check_alerts(quotes)
            try:
                self.rapid.on_quotes(quotes)
            except Exception:
                pass
            self._last_quotes.update(quotes)
            # 算法买卖点提醒 + 决策结果跟踪 + 自动优化（内部异常不影响行情刷新）
            if self.engine is not None:
                try:
                    self.engine.on_quotes(quotes)
                except Exception:
                    pass
            try:
                self._update_period_changes(codes)
            except Exception:
                pass

        if idxs:
            idx_quotes = self.provider.fetch_indices(idxs)
            for q in idx_quotes.values():
                if q.status == "ok":
                    ok_count += 1
                else:
                    err_count += 1
            bus().indices_updated.emit(idx_quotes)
            # v3：把指数快照转发给算法引擎，用于弱市买入门控与相对收益评估
            if self.engine is not None:
                try:
                    self.engine.on_indices(idx_quotes)
                except Exception:
                    pass

        # 状态栏统一格式：更新时间 | 数据源 | 延迟（去重，不重复拼接“腾讯”）
        source = ""
        if hasattr(self.provider, "last_used"):
            try:
                source = self.provider.last_used.get("quotes", "") or ""
            except Exception:
                source = ""
        latency = ""
        if hasattr(self.provider, "latency_report"):
            try:
                _name, ms = self.provider.latency_report()
                if ms > 0:
                    latency = f"{int(ms)}ms"
            except Exception:
                latency = ""
        elif hasattr(self.provider, "speed_report"):
            try:
                report = self.provider.speed_report() or ""
                # 旧接口：'最快:腾讯 120ms' → 取延迟部分
                tail = report.rsplit(" ", 1)[-1] if report else ""
                if tail.endswith("ms"):
                    latency = tail
            except Exception:
                latency = ""
        src_text = source or "默认源"
        lat_text = latency or "--"
        stamp = datetime_now()

        if err_count and not ok_count:
            bus().status_changed.emit("error", f"{stamp} | {src_text} | {lat_text} · 数据获取失败，请检查网络或数据源配置")
        elif err_count:
            bus().status_changed.emit("warn", f"{stamp} | {src_text} | {lat_text} · {err_count} 只暂无数据")
        else:
            bus().status_changed.emit("ok", f"{stamp} | {src_text} | {lat_text}")

    def _update_period_changes(self, codes: list[str]) -> None:
        """拉取日K并计算 5/10/20 日涨幅；结果走总线发往自选表，不阻塞 UI。"""
        if not codes:
            return
        sig = tuple(codes)
        now = time.time()
        if sig == self._period_sig and now - self._last_period_ts < PERIOD_REFRESH_SEC:
            return
        out: Dict[str, tuple] = {}
        for code in codes:
            vals: tuple = (None, None, None)
            try:
                data = self.provider.fetch_daily_kline(code, limit=max(PERIOD_DAYS) + 5)
                klines = getattr(data, "klines", None) or getattr(data, "points", None) or []
                klines = sorted(klines, key=lambda k: str(getattr(k, "date", "")))
                closes = [float(k.close) for k in klines if getattr(k, "close", 0) and float(k.close) > 0]

                def change(days: int):
                    if len(closes) < days + 1:
                        return None
                    base = closes[-days - 1]
                    if base <= 0:
                        return None
                    return round((closes[-1] / base - 1.0) * 100.0, 2)

                vals = tuple(change(d) for d in PERIOD_DAYS)
            except Exception:
                vals = (None, None, None)
            out[code] = vals
        # 全部失败时不要缓存空结果，下一轮行情刷新立即重试（避免启动瞬间接口抖动后 5 分钟都是 --）
        if not any(any(v is not None for v in vals) for vals in out.values()):
            self._period_sig = ()
            self._last_period_ts = 0.0
            return
        self._period_cache = out
        self._period_sig = sig
        self._last_period_ts = now
        bus().period_changes_updated.emit(dict(out))

    def _check_alerts(self, quotes: Dict[str, Quote], now: Optional[datetime] = None) -> None:
        """涨跌阈值提醒：仅交易时段生效；重复到达目标按「10 分钟内或涨跌幅变化 ≤2%」去重。"""
        alerts = self.config.get("alerts", {}) or {}
        now_dt = now if isinstance(now, datetime) else datetime.now()
        day = now_dt.strftime("%Y-%m-%d")
        now_ts = now_dt.timestamp()
        for code, q in quotes.items():
            cfg = alerts.get(code)
            if not cfg or not cfg.get("enabled", True) or q is None or q.status != "ok":
                continue
            try:
                self._check_alert_one(code, q, cfg, now_dt, day, now_ts)
            except Exception:
                # 单只股票阈值脏数据/行情缺失不能中断整轮预警
                continue

    def _check_alert_one(self, code, q, cfg, now_dt, day, now_ts) -> None:
        if not in_alert_window(q, now_dt):
            return
        st = self._alert_state.get(code)
        if st is None or st.get("day") != day:
            st = {"day": day, "edge": None, "ts": 0.0, "pct": None, "price": None}
            self._alert_state[code] = st

        pct = _safe_number(q.change_pct)
        price = _safe_number(q.price)
        if pct is None or price is None:
            return
        up, down = _safe_number(cfg.get("up")), _safe_number(cfg.get("down"))
        kind, threshold = "", None
        if up is not None and pct >= up:
            kind, threshold = "up", up
        elif down is not None and pct <= down:
            kind, threshold = "down", down

        if not kind:
            # 回到区间内：解除边沿闩锁，但保留上次提醒记录用于去重
            st["edge"] = None
            self._alert_fired.pop(code, None)
            return
        if st.get("edge") == kind:
            return

        # 新一次到达目标：10 分钟内 或 相对上次提醒涨跌幅变化 ≤2% 均不重复提醒
        repeat = False
        last_ts = float(st.get("ts") or 0.0)
        last_pct = _safe_number(st.get("pct"))
        if last_ts > 0:
            elapsed = now_ts - last_ts
            delta = abs(pct - last_pct) if last_pct is not None else float("inf")
            repeat = (elapsed <= ALERT_REPEAT_COOLDOWN_MIN * 60.0
                      or delta <= ALERT_REPEAT_PCT_DELTA)
        st["edge"] = kind
        self._alert_fired[code] = kind
        if repeat:
            return

        bus().alert_triggered.emit(AlertEvent(
            code, q.name or code, kind, threshold, price, pct, q.time
        ))
        st.update(ts=now_ts, pct=pct, price=price)


def datetime_now() -> str:
    from datetime import datetime
    return datetime.now().strftime("%H:%M:%S")


class RefreshManager:
    """管理 QThread + Worker 生命周期。"""

    def __init__(self, provider: DataProvider, config: Config, engine=None):
        self.thread = QThread()
        self.worker = RefreshWorker(provider, config, engine)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.kickoff)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.worker.stop()
        if self.thread.isRunning():
            self.thread.quit()
            self.thread.wait(2000)

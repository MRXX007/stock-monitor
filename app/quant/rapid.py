"""自选股 5 分钟异动提醒（默认开启：5 分钟涨跌 ≥ 3% 托盘消息）。

纯逻辑模块（不依赖 Qt 控件），运行在刷新线程中：每个刷新周期把自选股快照价格
写入滚动时间窗口（默认 5 分钟），与窗口内最早价格比较；涨跌幅越过阈值即通过
总线信号 rapid_alert_triggered 发出提醒，同股同方向冷却期内去重。
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Deque, Dict, List, Optional, Tuple

from app.core.bus import bus
from app.core.models import Quote


@dataclass
class RapidAlert:
    code: str
    name: str
    kind: str            # "up" / "down"
    pct: float           # 窗口内涨跌幅 %
    price: float
    window_minutes: int
    time: str


class RapidMoveMonitor:
    def __init__(self, config):
        self.config = config
        self._hist: Dict[str, Deque[Tuple[float, float]]] = {}
        self._last_alert: Dict[Tuple[str, str], float] = {}
        self._last_day = datetime.now().strftime("%Y-%m-%d")

    def cfg(self) -> dict:
        raw = self.config.get("rapid_alert", {}) if self.config is not None else {}
        base = {"enabled": True, "window_minutes": 5, "threshold_pct": 3.0,
                "cooldown_minutes": 10}
        if isinstance(raw, dict):
            base.update(raw)
        return base

    def reset(self) -> None:
        self._hist.clear()
        self._last_alert.clear()

    def on_quotes(self, quotes: Dict[str, Quote], now: Optional[float] = None) -> List[RapidAlert]:
        cfg = self.cfg()
        if not cfg.get("enabled", True):
            return []
        now = time.time() if now is None else float(now)
        try:
            win_min = max(1, int(cfg.get("window_minutes", 5)))
        except (TypeError, ValueError):
            win_min = 5
        try:
            th = abs(float(cfg.get("threshold_pct", 3.0))) or 3.0
        except (TypeError, ValueError):
            th = 3.0
        try:
            cooldown = max(0.0, float(cfg.get("cooldown_minutes", 10))) * 60.0
        except (TypeError, ValueError):
            cooldown = 600.0
        win_sec = win_min * 60.0

        # 跨交易日自动清空
        day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        if day != self._last_day:
            self._last_day = day
            self.reset()

        out: List[RapidAlert] = []
        for code, q in (quotes or {}).items():
            if q is None:
                continue
            try:
                q_day = (q.time or "")[:10] if len(q.time or "") >= 10 else ""
            except Exception:
                q_day = ""
            if q.status != "ok" or not q.price or q.price <= 0:
                continue
            if q_day and q_day != day and q_day.count("-") == 2:
                # 快照明确属于旧交易日，跳过（避免非交易日/节假日误报）
                continue
            price = float(q.price)
            dq = self._hist.setdefault(code, deque())
            if not dq or now > dq[-1][0]:
                dq.append((now, price))
            else:
                # 同一时间戳重复刷新时更新最后价格
                dq[-1] = (dq[-1][0], price)
            cutoff = now - win_sec
            while dq and dq[0][0] < cutoff:
                dq.popleft()
            if not dq:
                continue
            span = now - dq[0][0]
            if span < win_sec * 0.9:      # 窗口历史不足（约 90%）不判定
                continue
            ref = dq[0][1]
            if ref <= 0:
                continue
            pct = (price / ref - 1.0) * 100.0
            kind = "up" if pct >= th else ("down" if pct <= -th else "")
            if not kind:
                continue
            key = (code, kind)
            last = self._last_alert.get(key, 0.0)
            if cooldown > 0 and now - last < cooldown:
                continue
            self._last_alert[key] = now
            alert = RapidAlert(
                code=code, name=q.name or code, kind=kind, pct=round(pct, 2),
                price=round(price, 3), window_minutes=win_min,
                time=datetime.fromtimestamp(now).strftime("%H:%M:%S"),
            )
            out.append(alert)
            try:
                bus().rapid_alert_triggered.emit(alert)
            except Exception:
                pass
        return out

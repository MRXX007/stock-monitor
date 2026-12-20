"""做T实时链路（纯计算，无 Qt / 无下单）：盘中准实时分钟流更新 + T+1 约束 + 断流降级。

职责：
  - 每来一根分钟点：更新序列并重算 VWAP / 量比 / ATR（复用 IntradayTEngine）。
  - T+1 硬约束：卖出的是"已有底仓"，当天买入的股份不可卖；只输出提示不下单。
  - 单日次数用尽 / 底仓额度用尽 → 停止提示。
  - 断流（数据时间滞后超阈值）→ 降级为空态，不拿旧数据当实时。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from app.core.models import MinutePoint
from app.layers.intraday import (IntradayTEngine, TEligibility, THint, TSession,
                                 TConfig, _atr)


@dataclass
class LiveTConfig:
    stale_sec: float = 180.0          # 数据滞后超过此秒数视为断流
    max_age_minutes: float = 3.0      # 提示过期阈值
    min_net_margin_pct: float = 0.05  # 最小净边际


@dataclass
class LiveTState:
    code: str
    points: List[MinutePoint] = field(default_factory=list)
    last_data_time: str = ""
    last_update_ts: float = 0.0
    stale: bool = False
    today_bought: float = 0.0         # 当天买入股数（T+1 不可卖）
    existing_base: float = 0.0        # 昨日已有底仓（可卖）
    trades_today: int = 0
    t_tradable_shares: float = 0.0    # 做T可用额度（剩余）
    max_trades: int = 2


class LiveTEngine:
    def __init__(self, cfg: Optional[TConfig] = None, live: Optional[LiveTConfig] = None):
        self.cfg = cfg or TConfig()
        self.live = live or LiveTConfig()
        self.inner = IntradayTEngine(self.cfg)
        self._states: Dict[str, LiveTState] = {}

    def state(self, code: str) -> LiveTState:
        return self._states.setdefault(code, LiveTState(code=code))

    def set_base(self, code: str, existing_base: float, t_tradable_shares: float) -> None:
        """设置底仓：existing_base 为昨日已有（可卖），t_tradable 为做T额度。"""
        s = self.state(code)
        s.existing_base = float(existing_base)
        s.t_tradable_shares = float(t_tradable_shares)

    def record_buy(self, code: str, shares: float) -> None:
        """记录当天买入（T+1：这部分当天不可卖）。"""
        self.state(code).today_bought += float(shares)

    def on_minute(self, code: str, point: MinutePoint, *, now_ts: Optional[float] = None,
                  asset_type: str = "stock", latency_ms: float = 0.0,
                  event_risk: bool = False, index_change_pct: float = 0.0) -> THint:
        """实时喂点：更新序列→重算指标→评估提示。返回 THint（可空态）。"""
        now = now_ts or time.time()
        s = self.state(code)
        s.points.append(point)
        if len(s.points) > 500:  # 控制内存，保留最近500根
            s.points = s.points[-500:]
        s.last_data_time = point.time
        s.last_update_ts = now
        # 断流判定：数据时间滞后（用采集延迟近似）
        s.stale = latency_ms / 1000.0 > self.live.stale_sec
        if s.stale:
            return self._empty(code, point, "数据断流/延迟，降级为空态，不拿旧数据当实时")

        # T+1：可卖底仓 = 昨日已有底仓（当天买入不可卖）
        sellable = max(0.0, s.existing_base - s.today_bought)
        remaining = min(s.t_tradable_shares, sellable)
        if remaining <= 0:
            return self._empty(code, point, "底仓额度用尽或当天买入不可卖，停止提示")
        if s.trades_today >= self.cfg.max_trades_per_day:
            return self._empty(code, point, "单日做T次数已用尽，停止提示")

        elig = TEligibility(
            base_position=1.0, base_shares=sellable, t_tradable_shares=remaining,
            asset_type=asset_type, data_time=point.time, latency_ms=latency_ms,
            as_of_ts=now, index_change_pct=index_change_pct, event_risk=event_risk,
            amount_wan=1e9, turnover_pct=5.0,  # 实时链路假设流动性已由 provider 校验
        )
        # 当日涨跌幅：用当日首价估算（实时序列缺失昨收时的近似）
        first = s.points[0].price if s.points else 0.0
        change_pct = (point.price / first - 1.0) * 100.0 if first > 0 else 0.0
        hint = self.inner.assist(code, s.points, change_pct, elig=elig,
                                 max_age_minutes=self.live.max_age_minutes,
                                 min_net_margin_pct=self.live.min_net_margin_pct)
        return hint

    def on_snapshot(self, code: str, points: Sequence[MinutePoint], *,
                    now_ts: Optional[float] = None, asset_type: str = "stock",
                    latency_ms: float = 0.0, event_risk: bool = False,
                    index_change_pct: float = 0.0,
                    base_shares: float = 0.0, t_tradable_shares: float = 0.0,
                    change_pct: Optional[float] = None) -> THint:
        """盘中快照评估：用 provider 返回的**完整当日序列**评估最后一根。

        与 on_minute（逐点累积）不同：快照模式每次替换序列，避免重复喂点导致
        assist 因序列不足/重复而失效。适用于定时采集（每次拿全天已有点）。
        """
        now = now_ts or time.time()
        s = self.state(code)
        s.points = list(points)
        if not s.points:
            return self._empty(code, MinutePoint("", 0, 0, 0), "空快照，无法评估")
        point = s.points[-1]
        s.last_data_time = point.time
        s.last_update_ts = now
        s.stale = latency_ms / 1000.0 > self.live.stale_sec
        if s.stale:
            return self._empty(code, point, "数据断流/延迟，降级为空态")
        if t_tradable_shares <= 0 or base_shares <= 0:
            return self._empty(code, point, "无可用底仓股数，不做T")
        if s.trades_today >= self.cfg.max_trades_per_day:
            return self._empty(code, point, "单日做T次数已用尽，停止提示")

        e = TEligibility(
            base_position=1.0, base_shares=base_shares,
            t_tradable_shares=t_tradable_shares, asset_type=asset_type,
            data_time=point.time, latency_ms=latency_ms, as_of_ts=now,
            index_change_pct=index_change_pct, event_risk=event_risk,
            amount_wan=1e9, turnover_pct=5.0,
        )
        e.base_shares = base_shares
        first = s.points[0].price if s.points else 0.0
        # 涨跌幅优先用 provider 真实值；未提供时用首末价估算（近似，仅供无实时快照源时）
        if change_pct is None:
            change_pct = (point.price / first - 1.0) * 100.0 if first > 0 else 0.0
        hint = self.inner.assist(code, s.points, change_pct, elig=e,
                                 max_age_minutes=self.live.max_age_minutes,
                                 min_net_margin_pct=self.live.min_net_margin_pct)
        return hint

    def _empty(self, code: str, point: MinutePoint, reason: str) -> THint:
        return THint(code, "none", False, point.price, reason,
                     "实时辅助空态", "不适用", "unknown",
                     data_time=point.time, expired=False)

    def confirm(self, code: str, kind: str) -> None:
        """用户确认一次做T（不自动交易）：扣减额度与次数。"""
        s = self.state(code)
        s.trades_today += 1
        s.t_tradable_shares = max(0.0, s.t_tradable_shares - s.existing_base * 0.1)
        self.inner.record(code, kind, len(s.points), s.points[-1].price if s.points else 0.0)

    def status(self, code: str = "") -> Dict[str, Any]:
        states = {c: s for c, s in self._states.items() if not code or c == code}
        return {c: {
            "bars": len(s.points), "last_data_time": s.last_data_time,
            "stale": s.stale, "today_bought": round(s.today_bought, 0),
            "existing_base": round(s.existing_base, 0),
            "trades_today": s.trades_today,
            "t_tradable_shares": round(s.t_tradable_shares, 0),
        } for c, s in states.items()}

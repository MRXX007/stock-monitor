"""分时做T层（纯计算，无 I/O / 无 Qt / 无自动下单）。

适用：A股 T+1 底仓上的日内做T（正T：低吸后高抛底仓；反T：高抛后接回）。
信号：VWAP 偏离 + 分时 ATR/波动 + 量价背离/放量滞涨/急跌缩量企稳 + 大盘/板块过滤。
禁用：单边下跌 / 主升 / 涨停封死 / 非震荡市。
频率：单日 1-2 次；成本必须被覆盖；失败需止损/回补。
输出：操作提示 + 理由 + 风险，不构成投资建议，不自动交易。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.models import MinutePoint


@dataclass
class TConfig:
    vwap_dev_atr: float = 1.0       # VWAP 偏离阈值（×ATR）
    vol_ratio_surge: float = 1.5    # 放量滞涨量比阈值
    vol_ratio_dry: float = 0.6      # 缩量企稳量比阈值
    max_trades_per_day: int = 2     # 单日最多做T次数
    min_edge_pct: float = 0.15      # 最小预期价差（%），需覆盖成本
    cost_bps: float = 10.0          # 双边成本（万分之），佣金+印花税+滑点
    stop_pct: float = 0.3           # 失败止损/回补幅度
    cooldown_bars: int = 15         # 同向信号冷却 bar 数


@dataclass
class TEligibility:
    """做T准入条件（上线前过滤，与信号参数分离；非统计优化参数）。

    说明：这些是"默认风险偏好"的硬过滤，不通过任何回测调参得出，
    目的是把不适用的标的/时段/行情挡在做T提示之外。
    """
    is_st: bool = False               # 是否 ST
    is_suspended: bool = False        # 是否停牌
    amount_wan: float = 0.0           # 当日成交额（万元）
    turnover_pct: float = 0.0         # 换手率（%）
    min_amount_wan: float = 2000.0    # 流动性门槛：日成交额（万元）
    min_turnover_pct: float = 0.5     # 流动性门槛：换手率（%）
    index_change_pct: float = 0.0     # 对应指数/大盘涨跌幅（%）
    event_risk: bool = False          # 事件风险覆盖（由事件引擎注入）
    base_position: float = 0.0        # 底仓比例（无底仓禁止做T）
    # 实时可用性字段
    asset_type: str = "stock"         # 品种：stock / etf（成本按品种区分）
    base_shares: float = -1.0         # 可用底仓股数（-1=未提供，兼容旧调用；0=明确无底仓）
    core_floor_pct: float = 0.0       # 核心底仓保留下限（不可侵蚀）
    t_tradable_shares: float = -1.0   # 做T可用额度（股数，-1=未提供）
    data_time: str = ""               # 数据时间（如 10:23）
    latency_ms: float = 0.0           # 采集延迟（毫秒）
    as_of_ts: float = 0.0             # 评估时刻（Unix），用于过期失效


@dataclass
class TSession:
    """当日做T状态（per-stock）。"""
    code: str
    trades_today: int = 0
    last_bar: int = -999
    base_position: float = 0.0     # 底仓（股数或比例，仅提示用）
    in_t: bool = False             # 是否处于一次做T过程中
    direction: str = ""            # positive / reverse
    entry_price: float = 0.0
    pnl_pct: float = 0.0


@dataclass
class THint:
    code: str
    kind: str                      # positive_t / reverse_t / close_t / none
    enabled: bool
    price: float
    reason: str
    risk: str
    cost_check: str
    market_state: str
    data: Dict[str, Any] = field(default_factory=dict)
    # 实时可用性字段（默认兼容旧调用）
    data_time: str = ""                # 数据时间
    latency_ms: float = 0.0            # 采集延迟（毫秒）
    expired: bool = False              # 是否已过期（超N分钟自动失效）
    base_shares: float = 0.0           # 可用底仓股数
    expected_space_pct: float = 0.0    # 预计空间（%）
    cost_bps: float = 0.0              # 双边成本（bp）
    net_margin_pct: float = 0.0        # 净安全边际（%）
    stop_price: float = 0.0            # 止损/回补位

    def to_dict(self) -> Dict[str, Any]:
        kind_label = {"positive_t": "正T", "reverse_t": "反T", "none": "无"}.get(
            self.kind, self.kind)
        return {
            "code": self.code, "kind": self.kind, "kind_label": kind_label,
            "enabled": self.enabled and not self.expired,
            "price": round(self.price, 3), "reason": self.reason,
            "risk": self.risk, "cost_check": self.cost_check,
            "market_state": self.market_state, "data": self.data,
            "data_time": self.data_time, "latency_ms": round(self.latency_ms, 1),
            "expired": self.expired,
            "base_shares": round(self.base_shares, 0),
            "expected_space_pct": round(self.expected_space_pct, 3),
            "cost_bps": round(self.cost_bps, 2),
            "net_margin_pct": round(self.net_margin_pct, 3),
            "stop_price": round(self.stop_price, 3),
            "disclaimer": "规则提醒，不构成投资建议；不自动交易",
        }


def _atr(prices: Sequence[float], period: int = 14) -> float:
    if len(prices) < 2:
        return 0.0
    diffs = [abs(prices[i] - prices[i - 1]) for i in range(1, len(prices))]
    return sum(diffs[-period:]) / len(diffs[-period:]) if diffs else 0.0


def market_state(prices: Sequence[float], change_pct: float) -> str:
    """判断当日市场状态：震荡 / 单边下跌 / 主升 / 涨停封死。"""
    if len(prices) < 20:
        return "unknown"
    if change_pct >= 9.5:
        return "limit_up_locked"
    if change_pct <= -3.0:
        return "one_way_down"
    if change_pct >= 3.0:
        return "main_rally"
    recent = prices[-20:]
    hi, lo = max(recent), min(recent)
    if lo <= 0 or hi <= lo:  # 价格恒定 / 全零：无振幅，避免除零
        return "range"
    position = (prices[-1] - lo) / (hi - lo)
    return "range" if 0.2 <= position <= 0.8 else "biased"


class IntradayTEngine:
    def __init__(self, cfg: Optional[TConfig] = None):
        self.cfg = cfg or TConfig()
        self._sessions: Dict[str, TSession] = {}

    def session(self, code: str) -> TSession:
        return self._sessions.setdefault(code, TSession(code=code))

    @staticmethod
    def _minutes_of_day(time_str: str) -> int:
        """把 '09:30' / '10:23' 解析为自 00:00 起的分钟数；解析失败返回 -1。"""
        try:
            parts = str(time_str).strip()[:5].split(":")
            return int(parts[0]) * 60 + int(parts[1])
        except Exception:
            return -1

    @staticmethod
    def _opening_turbulence(points: Sequence[MinutePoint], as_of_time: str = "") -> bool:
        """固定时间窗口：开盘前 30 分钟（09:30~10:00）振幅 > 2% 视为过滤。

        改为按时间而非"前30根"，因为 1/5 分钟 bar 的根数不同口径会漂移。
        as_of_time 为空时取最后一根的时间。
        """
        if not points:
            return False
        open_m, close_m = 9 * 60 + 30, 10 * 60  # 09:30 ~ 10:00
        if not as_of_time:
            # 未提供数据时间（旧调用兼容）：按前 30 根判断开盘波动
            seg = [p.price for p in points[:30]]
        else:
            cur = IntradayTEngine._minutes_of_day(as_of_time)
            if cur < open_m or cur > close_m:
                return False
            seg = [p.price for p in points
                   if open_m <= IntradayTEngine._minutes_of_day(p.time) <= close_m]
            if len(seg) < 2:
                return False
        if len(seg) < 2:
            return False
        hi, lo = max(seg), min(seg)
        return lo > 0 and (hi - lo) / lo * 100.0 > 2.0

    def eligibility_gate(self, code: str, points: Sequence[MinutePoint],
                         change_pct: float, elig: TEligibility) -> Optional[str]:
        """准入过滤：返回 None 表示通过，否则返回禁用原因（纯规则，不下单）。"""
        # 1. 必须有底仓（做T仅在底仓上进行）
        if elig.base_position <= 0:
            return "无底仓，不做T"
        # 2. ST / 停牌
        if elig.is_st:
            return "ST 标的，波动与退市风险高，不做T"
        if elig.is_suspended:
            return "停牌，不做T"
        # 3. 流动性达标
        if elig.amount_wan < elig.min_amount_wan:
            return f"成交额 {elig.amount_wan:.0f}万 < {elig.min_amount_wan:.0f}万，流动性不足"
        if elig.turnover_pct < elig.min_turnover_pct:
            return f"换手率 {elig.turnover_pct:.2f}% < {elig.min_turnover_pct:.2f}%，流动性不足"
        # 4. 涨停封死 / 跌停
        if change_pct >= 9.5:
            return "涨停封死，不做T"
        if change_pct <= -9.5:
            return "跌停，不做T"
        # 5. 固定开盘前 30 分钟（09:30~10:00）剧烈波动
        if self._opening_turbulence(points, elig.data_time):
            return "开盘前30分钟振幅过大，过滤"
        # 6. 事件风险覆盖（事件引擎注入）
        if elig.event_risk:
            return "事件风险警报覆盖，暂停做T"
        return None

    def assist(self, code: str, points: Sequence[MinutePoint], change_pct: float,
               *, sector_change_pct: float = 0.0, elig: Optional[TEligibility] = None,
               max_age_minutes: float = 3.0,
               min_net_margin_pct: float = 0.05) -> THint:
        """实时辅助入口：准入 → 原信号 → 方向过滤 → 净边际 → 实时字段/过期。

        - 不改 TConfig 任何信号参数；成本按品种分开；不自动下单。
        - 过期（as_of_ts - data_time > max_age_minutes）自动失效，不把旧数据当实时。
        """
        from app.layers.cost import check_net_margin

        e = elig or TEligibility(base_position=1.0)
        last_price = points[-1].price if points else 0.0
        data_time = e.data_time or (points[-1].time if points else "")

        def base_hint(reason: str, cost: str = "不适用") -> THint:
            return THint(code, "none", False, last_price, reason,
                         "准入过滤未通过，仅作实时辅助", cost,
                         market_state([p.price for p in points], change_pct),
                         data_time=data_time, latency_ms=e.latency_ms,
                         base_shares=max(0.0, e.base_shares))

        blocked = self.eligibility_gate(code, points, change_pct, e)
        if blocked:
            return base_hint(blocked)
        # 无可用底仓股数（显式提供 0 时拦截；-1 表示未提供，走 base_position 兼容）
        tradable = e.t_tradable_shares if e.t_tradable_shares >= 0 else e.base_shares
        if tradable == 0:
            return base_hint("无可用底仓股数，不做T")
        # 过期失效：数据时间早于评估时刻 N 分钟以上（Unix 时间戳转本地 HH:MM 比较）
        if e.as_of_ts > 0 and e.data_time:
            import datetime as _dt
            dt_min = IntradayTEngine._minutes_of_day(e.data_time)
            asof_dt = _dt.datetime.fromtimestamp(e.as_of_ts)
            asof_min = asof_dt.hour * 60 + asof_dt.minute
            if dt_min >= 0 and (asof_min - dt_min) > max_age_minutes:
                h = base_hint("数据已过期，自动失效")
                h.expired = True
                return h

        hint = self.evaluate(code, points, change_pct, sector_change_pct,
                             base_position=e.base_position)
        # 单边指数方向过滤
        if hint.enabled and hint.kind == "positive_t" and e.index_change_pct <= -2.0:
            hint.enabled = False
            hint.reason = "指数单边下跌，禁止正T；" + hint.reason
        if hint.enabled and hint.kind == "reverse_t" and e.index_change_pct >= 2.0:
            hint.enabled = False
            hint.reason = "指数单边主升，禁止反T；" + hint.reason

        # 预计空间：用 VWAP 偏离绝对幅度（%）
        avgs = [p.avg if p.avg > 0 else p.price for p in points]
        avg = avgs[-1] if avgs else last_price
        expected_space = abs(last_price - avg) / avg * 100.0 if avg > 0 else 0.0
        # 本次做T金额 = 可用底仓股数 × 现价（未提供股数时 amount=0 走旧口径兼容）
        tradable_shares = (e.t_tradable_shares if e.t_tradable_shares >= 0 else e.base_shares)
        amount = tradable_shares * last_price if (tradable_shares > 0 and last_price > 0) else 0.0
        cc = check_net_margin(expected_space, e.asset_type,
                              min_net_margin_pct=min_net_margin_pct, amount=amount)
        # 净边际不满足 → 不触发提示
        if hint.enabled and not cc.passed:
            hint.enabled = False
            hint.reason = cc.detail + "；不触发提示"
        # 实时字段填充
        hint.data_time = data_time
        hint.latency_ms = e.latency_ms
        hint.base_shares = (e.t_tradable_shares if e.t_tradable_shares >= 0 else
                            (e.base_shares if e.base_shares >= 0 else 0.0))
        hint.expected_space_pct = expected_space
        hint.cost_bps = cc.cost_bps
        hint.net_margin_pct = cc.net_margin_pct
        hint.stop_price = round(last_price * (1 - self.cfg.stop_pct / 100.0)
                                if hint.kind == "positive_t" else
                                last_price * (1 + self.cfg.stop_pct / 100.0), 3)
        hint.cost_check = cc.detail
        return hint

    def evaluate(self, code: str, points: Sequence[MinutePoint],
                 change_pct: float, sector_change_pct: float = 0.0,
                 base_position: float = 0.0) -> THint:
        """对当前分钟序列给出做T提示。只提示，不执行。"""
        c = self.cfg
        s = self.session(code)
        s.base_position = base_position
        if len(points) < 30:
            return THint(code, "none", False, 0.0, "分时数据不足", "样本不足", "无法计算", "unknown")
        prices = [p.price for p in points]
        avgs = [p.avg if p.avg > 0 else p.price for p in points]
        vols = [p.volume for p in points]
        price, avg = prices[-1], avgs[-1]
        atr = _atr(prices)
        if atr <= 0:
            return THint(code, "none", False, price, "ATR 无效", "数据异常", "无法计算", "unknown")

        state = market_state(prices, change_pct)
        # 禁用条件
        if state in ("one_way_down", "main_rally", "limit_up_locked"):
            return THint(code, "none", False, price,
                         f"市场状态={state}，做T禁用",
                         "单边行情/涨停封死时做T风险高", "不适用", state)
        # 大盘/板块过滤（极端同向时禁用）
        if abs(change_pct) >= 4.0 or abs(sector_change_pct) >= 4.0:
            return THint(code, "none", False, price,
                         "大盘或板块极端波动，过滤",
                         "系统性波动下个股做T易失效", "不适用", state)

        vol_ma = sum(vols[-20:]) / 20 if len(vols) >= 20 else (sum(vols) / len(vols) if vols else 1.0)
        vol_ratio = vols[-1] / vol_ma if vol_ma > 0 else 1.0
        dev = (price - avg) / atr
        ret1 = prices[-1] / prices[-2] - 1.0 if len(prices) > 1 else 0.0
        ret3 = prices[-1] / prices[-4] - 1.0 if len(prices) > 4 else 0.0

        # 成本覆盖：预期价差必须 > 双边成本
        edge = abs(dev) * atr / price * 100.0
        cost_pct = c.cost_bps / 100.0
        cost_ok = edge >= max(c.min_edge_pct, cost_pct)

        # 正T：价格低于 VWAP 且急跌缩量企稳（缩量 + 跌幅收窄）
        positive = (dev <= -c.vwap_dev_atr and vol_ratio <= c.vol_ratio_dry
                    and ret1 > ret3 and base_position > 0)
        # 反T：价格高于 VWAP 且放量滞涨（量比高但涨幅收窄）
        reverse_t = (dev >= c.vwap_dev_atr and vol_ratio >= c.vol_ratio_surge
                     and ret1 < ret3 and base_position > 0)

        kind = "positive_t" if positive else ("reverse_t" if reverse_t else "none")
        if kind == "none":
            return THint(code, "none", False, price, "未触发做T条件", "无", "不适用", state)
        if s.trades_today >= c.max_trades_per_day:
            return THint(code, kind, False, price, "已达单日次数上限", "单日最多2次", "不适用", state)
        if len(points) - 1 - s.last_bar < c.cooldown_bars:
            return THint(code, kind, False, price, "冷却期内", "同向信号冷却", "不适用", state)
        if not cost_ok:
            return THint(code, kind, False, price,
                         f"预期价差 {edge:.2f}% 未覆盖成本 {cost_pct:.2f}%",
                         "成本过高，做T无意义", "未覆盖", state)

        reason = (f"价格{'低于' if positive else '高于'}均价 {abs(dev):.1f}×ATR，"
                  f"量比 {vol_ratio:.2f}，{'缩量企稳' if positive else '放量滞涨'}")
        risk = (f"若反向波动超过 {c.stop_pct}%，按纪律止损/回补；"
                "做T失败不得加仓摊平；仅为规则提示，不自动交易")
        return THint(code, kind, True, price, reason, risk,
                     f"预期价差 {edge:.2f}% ≥ 成本 {cost_pct:.2f}%", state,
                     {"dev_atr": round(dev, 3), "vol_ratio": round(vol_ratio, 2),
                      "atr": round(atr, 4)})

    def record(self, code: str, kind: str, bar: int, price: float) -> None:
        """确认一次做T（由调用方在用户确认后调用）。"""
        s = self.session(code)
        s.trades_today += 1
        s.last_bar = bar
        s.in_t = True
        s.direction = kind
        s.entry_price = price

    def close(self, code: str, exit_price: float) -> float:
        """结束一次做T，返回盈亏百分比。"""
        s = self.session(code)
        if s.entry_price > 0:
            sign = 1 if s.direction == "positive_t" else -1
            s.pnl_pct = sign * (exit_price / s.entry_price - 1.0) * 100.0
        s.in_t = False
        s.entry_price = 0.0
        return s.pnl_pct

    def status(self) -> Dict[str, Any]:
        return {code: {"trades_today": s.trades_today, "in_t": s.in_t,
                       "pnl_pct": round(s.pnl_pct, 3)}
                for code, s in self._sessions.items()}

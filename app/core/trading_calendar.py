"""A 股交易会话时钟（纯计算，无 GUI / 无 I/O）。

用途：
  1. 把「跟踪 30 分钟」从挂钟时间改为「30 根交易分钟」，午休与隔夜不计时；
  2. 为结果评估提供交易分钟数，避免跨午休 / 周末产生错误标签。

节假日通过配置注入（quant.holidays，格式 "YYYY-MM-DD"）；未配置时仅排除周末，
并在文档中明确该降级口径。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Iterable, Optional, Sequence, Set, Tuple, Union

# A 股连续竞价时段（分钟数自 00:00 起）
SESSIONS: Tuple[Tuple[int, int], ...] = (
    (9 * 60 + 30, 11 * 60 + 30),
    (13 * 60, 15 * 60),
)

TimeLike = Union[float, int, datetime]


def _as_datetime(value: TimeLike) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromtimestamp(float(value))


def minute_of_day(value: TimeLike) -> int:
    """返回 HH*60+MM，用于比较分时字符串与快照时间。"""
    dt = _as_datetime(value)
    return dt.hour * 60 + dt.minute


def parse_holidays(raw: Optional[Iterable[str]]) -> Set[date]:
    """把配置中的节假日字符串解析为 date 集合，脏数据静默忽略。"""
    out: Set[date] = set()
    for item in (raw or []):
        try:
            out.add(date.fromisoformat(str(item)[:10]))
        except (TypeError, ValueError):
            continue
    return out


def is_trading_day(day: date, holidays: Optional[Set[date]] = None) -> bool:
    if day.weekday() >= 5:
        return False
    return day not in (holidays or set())


def in_session(value: TimeLike, holidays: Optional[Set[date]] = None) -> bool:
    dt = _as_datetime(value)
    if not is_trading_day(dt.date(), holidays):
        return False
    m = dt.hour * 60 + dt.minute
    return any(start <= m <= end for start, end in SESSIONS)


def session_minute_index(value: TimeLike,
                         holidays: Optional[Set[date]] = None) -> Optional[int]:
    """当日已完成的交易分钟数；非交易日或非交易时段返回 None。"""
    dt = _as_datetime(value)
    if not is_trading_day(dt.date(), holidays):
        return None
    minute = dt.hour * 60 + dt.minute + dt.second / 60.0
    total = 0
    for start, end in SESSIONS:
        if minute <= start:
            break
        total += min(minute, end) - start
    return int(total) if total > 0 else None


def session_minutes_between(start: TimeLike, end: TimeLike,
                            holidays: Optional[Set[date]] = None) -> float:
    """两个时间点之间的有效交易分钟数（含 fractional 分钟，向上不取整）。

    只统计连续竞价时段；午休、收盘后、周末与配置节假日均不计时。
    """
    t0, t1 = _as_datetime(start), _as_datetime(end)
    if t1 <= t0:
        return 0.0
    s, e = t0.timestamp(), t1.timestamp()
    hol = holidays or set()
    total = 0.0
    day = t0.date()
    last = t1.date()
    while day <= last:
        if is_trading_day(day, hol):
            for begin, finish in SESSIONS:
                ds = datetime.combine(day, time(begin // 60, begin % 60)).timestamp()
                de = datetime.combine(day, time(finish // 60, finish % 60)).timestamp()
                lo, hi = max(s, ds), min(e, de)
                if hi > lo:
                    total += (hi - lo) / 60.0
        day += timedelta(days=1)
    return total


def add_session_minutes(value: TimeLike, minutes: float,
                        holidays: Optional[Set[date]] = None) -> datetime:
    """从给定时刻起顺延 N 个交易分钟，跳过午休 / 收盘 / 非交易日。"""
    dt = _as_datetime(value)
    hol = holidays or set()
    remaining = float(minutes)
    day = dt.date()
    while remaining > 0:
        if is_trading_day(day, hol):
            for begin, finish in SESSIONS:
                start_dt = datetime.combine(day, time(begin // 60, begin % 60))
                if dt >= start_dt:
                    avail = float(finish) - (dt.hour * 60 + dt.minute + dt.second / 60.0)
                else:
                    avail = float(finish - begin)
                    dt = start_dt
                if avail <= 0:
                    continue
                if remaining <= avail:
                    return dt + timedelta(minutes=remaining)
                dt = datetime.combine(day, time(finish // 60, finish % 60))
                remaining -= avail
        day += timedelta(days=1)
        dt = datetime.combine(day, time(SESSIONS[0][0] // 60, SESSIONS[0][0] % 60))
    return dt


def session_slice(times: Sequence[str], start_hm: str, end_hm: str) -> Tuple[int, int]:
    """在已排序的 'HH:MM' 分时时间列表中定位 [start, end] 的索引区间。"""
    def to_min(text: str) -> int:
        try:
            hh, mm = str(text)[-5:].split(":")[:2]
            return int(hh) * 60 + int(mm)
        except (ValueError, TypeError):
            return 0
    a, b = to_min(start_hm), to_min(end_hm)
    lo, hi = len(times), len(times)
    for i, t in enumerate(times):
        m = to_min(t)
        if lo == len(times) and m >= a:
            lo = i
        if m > b:
            hi = i
            break
    return min(lo, len(times)), max(lo, hi)

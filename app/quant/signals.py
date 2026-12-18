"""
分时图量化买卖点标注算法 v2（纯计算，无 GUI / 无 I/O，便于单测）。

设计原则（多维交叉验证，非投资建议，仅作盯盘辅助标记）：
  1. 趋势优先：EMA12/26/60 + ADX 代理划分 up / down / range，逆势信号降权，
     高位加速与低位杀跌不再被误判为普通买卖点。
  2. 位置感知：价格在当前交易日高低区间的位置（low / mid / high）决定入场质量，
     高位买入、低位卖出必须有突破/破位与量能确认，否则降权。
  3. 波动率适配：用 ATR(14) 把均价偏离、止盈止损与目标价归一化，
     不再用固定 0.3% 偏离和固定 0.8%/0.6% 止盈止损套所有股票。
  4. 因子广度门槛：信号需至少 min_factors 个独立因子共振，避免单因子噪声触发。
  5. 信号质量：每个信号带 regime / location / ATR / 动态止盈止损 / 置信度，
     供提醒文案、反馈归因和后续参数优化使用。

因子 key（weights 可配置，反馈优化器按 IC/IR 与样本量自适应调整）：
  dev / ma_cross / ma_trend / rsi / breakout / momentum / volume / extreme /
  trend / divergence / pattern / volatility
接口与前版保持兼容：detect_signals(points, params) -> List[TradeSignal]。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Sequence

from app.core.models import MinutePoint, TradeSignal

# 因子 key -> 中文名（reason 展示与提示记录归因共用）
FACTOR_LABELS: Dict[str, str] = {
    "dev": "均价线偏离",
    "ma_cross": "均线金叉/死叉",
    "ma_trend": "均线趋势",
    "rsi": "RSI 超买超卖",
    "breakout": "均价线突破",
    "momentum": "短线动能",
    "volume": "量能确认",
    "extreme": "阶段高低点",
    "trend": "趋势结构",
    "divergence": "指标背离",
    "pattern": "K线结构",
    "volatility": "波动率位置",
}
DEFAULT_WEIGHTS: Dict[str, float] = {k: 1.0 for k in FACTOR_LABELS}


def clean_weights(raw) -> Dict[str, float]:
    """清洗配置权重：缺省 1.0，范围 0.4~2.0，兼容旧配置缺失的新因子。"""
    out = dict(DEFAULT_WEIGHTS)
    if isinstance(raw, dict):
        for k, v in raw.items():
            if k in out:
                try:
                    out[k] = max(0.4, min(2.0, float(v)))
                except (TypeError, ValueError):
                    pass
    return out


@dataclass
class QuantParams:
    ma_short: int = 5
    ma_long: int = 20
    rsi_period: int = 14
    rsi_overbought: float = 70.0
    rsi_oversold: float = 30.0
    min_gap_minutes: int = 6
    buy_threshold: float = 50.0
    sell_threshold: float = 50.0
    confirm_bars: int = 2
    max_price_jump_pct: float = 9.5
    # v2 新增
    ema_fast: int = 12
    ema_slow: int = 26
    ema_long: int = 60
    atr_period: int = 14
    adx_period: int = 14
    min_factors: int = 2
    regime_filter: bool = True
    atr_tp_mult: float = 1.5
    atr_sl_mult: float = 1.0
    max_atr_pct: float = 3.0
    take_profit_pct: float = 0.8
    stop_loss_pct: float = 0.6
    weights: Dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))

    @classmethod
    def from_config(cls, cfg: dict) -> "QuantParams":
        cfg = cfg or {}
        try:
            return cls(
                ma_short=max(2, int(cfg.get("ma_short", 5))),
                ma_long=max(3, int(cfg.get("ma_long", 20))),
                rsi_period=max(2, int(cfg.get("rsi_period", 14))),
                rsi_overbought=float(cfg.get("rsi_overbought", 70)),
                rsi_oversold=float(cfg.get("rsi_oversold", 30)),
                min_gap_minutes=max(0, int(cfg.get("min_gap_minutes", 6))),
                buy_threshold=float(cfg.get("buy_threshold", 50)),
                sell_threshold=float(cfg.get("sell_threshold", 50)),
                confirm_bars=max(1, int(cfg.get("confirm_bars", 2))),
                ema_fast=max(2, int(cfg.get("ema_fast", 12))),
                ema_slow=max(3, int(cfg.get("ema_slow", 26))),
                ema_long=max(5, int(cfg.get("ema_long", 60))),
                atr_period=max(2, int(cfg.get("atr_period", 14))),
                adx_period=max(2, int(cfg.get("adx_period", 14))),
                min_factors=max(1, int(cfg.get("min_factors", 2))),
                regime_filter=bool(cfg.get("regime_filter", True)),
                atr_tp_mult=max(0.5, float(cfg.get("atr_tp_mult", 1.5))),
                atr_sl_mult=max(0.3, float(cfg.get("atr_sl_mult", 1.0))),
                max_atr_pct=max(0.5, float(cfg.get("max_atr_pct", 3.0))),
                take_profit_pct=max(0.1, float(cfg.get("take_profit_pct", 0.8))),
                stop_loss_pct=max(0.1, float(cfg.get("stop_loss_pct", 0.6))),
                weights=clean_weights(cfg.get("weights")),
            )
        except (ValueError, TypeError):
            return cls()


# ---------- 基础指标 ----------
def _ma(values: Sequence[float], period: int) -> List[float]:
    out: List[float] = []
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= period:
            s -= values[i - period]
        out.append(s / min(i + 1, period) if period > 0 else v)
    return out


def _ema(values: Sequence[float], period: int) -> List[float]:
    if not values:
        return []
    k = 2.0 / (max(2, int(period)) + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(out[-1] + k * (float(v) - out[-1]))
    return out


def _rsi(values: Sequence[float], period: int) -> List[float]:
    out = [50.0] * len(values)
    if len(values) <= period or period <= 0:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = values[i] - values[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    if abs(gains) > 1e12 or abs(losses) > 1e12:
        return out
    avg_g, avg_l = gains / period, losses / period
    out[period] = _rsi_value(avg_g, avg_l)
    for i in range(period + 1, len(values)):
        d = values[i] - values[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0.0)) / period
        out[i] = _rsi_value(avg_g, avg_l)
    return out


def _rsi_value(avg_g: float, avg_l: float) -> float:
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_g / avg_l)


def _atr(prices: Sequence[float], period: int) -> List[float]:
    """分钟级 ATR 代理：相邻价格绝对变化的 Wilder 平滑。"""
    n = len(prices)
    out = [0.0] * n
    if n < 2:
        return out
    diffs = [abs(prices[i] - prices[i - 1]) for i in range(1, n)]
    prev = sum(diffs[:period]) / min(period, len(diffs))
    out[min(period, n - 1)] = prev
    for i in range(period + 1, n):
        prev = (prev * (period - 1) + diffs[i - 1]) / period
        out[i] = prev
    for i in range(1, n):
        if out[i] == 0 and out[i - 1]:
            out[i] = out[i - 1]
    return out


def _adx_like(prices: Sequence[float], period: int) -> List[float]:
    """ADX 代理（0~100）：上涨/下跌动量的相对强度，衡量趋势强度。"""
    n = len(prices)
    out = [0.0] * n
    if n <= period + 1:
        return out
    plus = minus = tr = 0.0
    for i in range(1, period + 1):
        d = prices[i] - prices[i - 1]
        plus += max(d, 0.0)
        minus += max(-d, 0.0)
        tr += abs(d)
    for i in range(period, n):
        if i > period:
            d = prices[i] - prices[i - 1]
            plus = plus * (period - 1) / period + max(d, 0.0)
            minus = minus * (period - 1) / period + max(-d, 0.0)
            tr = tr * (period - 1) / period + abs(d)
        out[i] = 100.0 * abs(plus - minus) / max(tr, 1e-9)
    return out


def _obv(prices: Sequence[float], vols: Sequence[float]) -> List[float]:
    out: List[float] = []
    cur = 0.0
    for i, p in enumerate(prices):
        if i:
            if p > prices[i - 1]:
                cur += vols[i]
            elif p < prices[i - 1]:
                cur -= vols[i]
        out.append(cur)
    return out


def _to_minutes(t: str) -> int:
    try:
        hh, mm = t.strip()[-5:].split(":")[:2]
        return int(hh) * 60 + int(mm)
    except Exception:
        return 0


def _sanitize(points: List[MinutePoint], max_jump: float) -> List[MinutePoint]:
    clean: List[MinutePoint] = []
    last_valid = 0.0
    for pt in points:
        price = float(pt.price) if pt.price else 0.0
        avg = float(pt.avg) if pt.avg else price
        vol = max(0.0, float(pt.volume)) if pt.volume else 0.0
        if price <= 0:
            price = last_valid or avg
        if last_valid and abs(price - last_valid) / last_valid * 100 > max_jump:
            price = last_valid
        if price <= 0:
            continue
        if avg <= 0 or not (price * 0.5 <= avg <= price * 2.0):
            avg = price
        clean.append(MinutePoint(time=pt.time, price=price, avg=avg, volume=vol))
        last_valid = price
    # 防御：若上游误传“累计成交量”，差分还原为每分钟增量，
    # 否则量比/OBV/成交量柱会被累计口径污染（计算正确但源头错误）。
    vols = [p.volume for p in clean]
    if len(vols) >= 20 and max(vols) > 0:
        nondec = sum(1 for i in range(1, len(vols)) if vols[i] >= vols[i - 1])
        if nondec >= int((len(vols) - 1) * 0.95) and vols[-1] > vols[0] * 3:
            deltas = [max(0.0, vols[0])]
            for i in range(1, len(vols)):
                deltas.append(max(0.0, vols[i] - vols[i - 1]))
            clean = [MinutePoint(time=p.time, price=p.price, avg=p.avg, volume=d)
                     for p, d in zip(clean, deltas)]
    return clean


def _finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


# ---------- v2 评分 ----------
def _score_at(i, ctx: dict, p: QuantParams):
    """返回 (sb, ss, reasons_buy, reasons_sell, factors_buy, factors_sell,
    regime, location, atr, atr_pct)。

    每个因子：基础分 × 配置权重 × 趋势方向系数 × 位置系数；
    只有贡献 >= 4 分且数据有效的因子才计入因子集合（广度门槛）。
    """
    prices, avgs, vols = ctx["prices"], ctx["avgs"], ctx["vols"]
    ema_f, ema_s, ema_l = ctx["ema_f"], ctx["ema_s"], ctx["ema_l"]
    adx, atr, rsi = ctx["adx"], ctx["atr"], ctx["rsi"]
    vol_ma, obv, obv_ma = ctx["vol_ma"], ctx["obv"], ctx["obv_ma"]
    hi, lo = ctx["hi"], ctx["lo"]
    price, avg = prices[i], avgs[i]

    needed = (price, avg, ema_f[i], ema_s[i], ema_l[i], adx[i], atr[i],
              rsi[i], rsi[i - 1], vol_ma[i], obv_ma[i])
    if not all(_finite(x) for x in needed):
        return 0.0, 0.0, [], [], [], [], "range", "mid", 0.0, 0.0

    # 趋势结构：长周期均线排列 + ADX 强度
    if ema_f[i] > ema_s[i] > ema_l[i] and adx[i] >= 18:
        regime = "up"
    elif ema_f[i] < ema_s[i] < ema_l[i] and adx[i] >= 18:
        regime = "down"
    else:
        regime = "range"
    span = max(hi[i] - lo[i], price * 0.002)
    pos = (price - lo[i]) / span
    location = "low" if pos < 0.3 else ("high" if pos > 0.7 else "mid")
    atr_v = max(atr[i], price * 0.0008)
    atr_pct = atr_v / price * 100.0
    z = (price - avg) / atr_v

    w = p.weights or DEFAULT_WEIGHTS

    def wt(key: str) -> float:
        try:
            return float(w.get(key, 1.0))
        except (TypeError, ValueError):
            return 1.0

    def dir_mult(kind: str) -> float:
        if not p.regime_filter or regime == "range":
            return 0.9
        if regime == "up":
            return 1.25 if kind == "buy" else 0.5
        return 1.25 if kind == "sell" else 0.5

    def loc_mult(kind: str, strong: bool) -> float:
        if strong:
            return 1.0
        if kind == "buy" and location == "high":
            return 0.55
        if kind == "sell" and location == "low":
            return 0.55
        return 1.0

    sb = ss = 0.0
    rb: List[str] = []
    rs: List[str] = []
    fb: List[str] = []
    fs: List[str] = []

    def add(kind: str, key: str, points: float, text: str, strong: bool = False) -> None:
        nonlocal sb, ss
        val = points * wt(key) * dir_mult(kind) * loc_mult(kind, strong)
        if val < 4.0:
            return
        if kind == "buy":
            sb += val
            rb.append(text)
            fb.append(key)
        else:
            ss += val
            rs.append(text)
            fs.append(key)

    # 均价偏离（ATR 归一化）
    if z <= -0.5:
        add("buy", "dev", min(16.0, 7 + abs(z) * 4), f"价格低于均价 {abs(z):.1f}×ATR")
    if z >= 0.5:
        add("sell", "dev", min(16.0, 7 + z * 4), f"价格高于均价 {z:.1f}×ATR")

    # 均线交叉与趋势排列
    golden = ema_f[i - 1] <= ema_s[i - 1] and ema_f[i] > ema_s[i]
    dead = ema_f[i - 1] >= ema_s[i - 1] and ema_f[i] < ema_s[i]
    if golden:
        add("buy", "ma_cross", 20, "短均线上穿长均线(金叉)", strong=True)
    if dead:
        add("sell", "ma_cross", 20, "短均线下穿长均线(死叉)", strong=True)
    if ema_f[i] > ema_s[i]:
        add("buy", "ma_trend", 8, "均线多头排列")
    else:
        add("sell", "ma_trend", 8, "均线空头排列")

    # 趋势结构（顺趋势加分，逆趋势不加分）
    if regime == "up":
        add("buy", "trend", 10, f"上升趋势确认(ADX {adx[i]:.0f})", strong=True)
    elif regime == "down":
        add("sell", "trend", 10, f"下降趋势确认(ADX {adx[i]:.0f})", strong=True)

    # RSI 超买超卖拐点 + 背离
    if rsi[i] < p.rsi_oversold and rsi[i] > rsi[i - 1]:
        add("buy", "rsi", 15, f"RSI 超卖({rsi[i]:.0f})后回升")
    if rsi[i] > p.rsi_overbought and rsi[i] < rsi[i - 1]:
        add("sell", "rsi", 15, f"RSI 超买({rsi[i]:.0f})后回落")
    look = 8
    if i > look:
        php = max(prices[i - look:i])
        plp = min(prices[i - look:i])
        rhp = max(rsi[i - look:i])
        rlp = min(rsi[i - look:i])
        if price >= php * 0.998 and rsi[i] < rhp - 4:
            add("sell", "divergence", 16, "价格新高但 RSI 未创新高(顶背离)", strong=True)
        if price <= plp * 1.002 and rsi[i] > rlp + 4:
            add("buy", "divergence", 16, "价格新低但 RSI 未创新低(底背离)", strong=True)

    # 均价突破 / 跌破（带量能才算强信号）
    vol_ratio = vols[i] / vol_ma[i] if vol_ma[i] > 0 else 1.0
    if i >= 2 and prices[i - 2] < avgs[i - 2] and price > avg:
        add("buy", "breakout", 18, "价格回升突破均价线", strong=vol_ratio > 1.2)
    if i >= 2 and prices[i - 2] > avgs[i - 2] and price < avg:
        add("sell", "breakout", 18, "价格回落跌破均价线", strong=vol_ratio > 1.2)

    # 短线动能反转
    if i > 3:
        falling = all(prices[k] < prices[k - 1] for k in range(i - 3, i))
        rising = all(prices[k] > prices[k - 1] for k in range(i - 3, i))
        if falling and price > prices[i - 1]:
            add("buy", "momentum", 14, "连续3分钟下跌后转涨")
        if rising and price < prices[i - 1]:
            add("sell", "momentum", 14, "连续3分钟上涨后转跌")

    # K线结构：阳线/阴线吞没（用相邻分钟收盘价近似 OHLC）
    if i >= 3:
        body = price - prices[i - 1]
        prev = prices[i - 1] - prices[i - 2]
        if body > 0 and prev < 0 and abs(body) > abs(prev) * 1.2 and price > avg:
            add("buy", "pattern", 13, "阳线吞没前一根阴线", strong=True)
        if body < 0 and prev > 0 and abs(body) > abs(prev) * 1.2 and price < avg:
            add("sell", "pattern", 13, "阴线吞没前一根阳线", strong=True)

    # 量能确认：放量 + OBV 方向一致
    obv_slope = obv[i] - obv_ma[i]
    if vol_ratio > 1.3:
        if obv_slope > 0:
            add("buy", "volume", 12, f"放量({vol_ratio:.1f}倍)且OBV上行", strong=True)
        elif obv_slope < 0:
            add("sell", "volume", 12, f"放量({vol_ratio:.1f}倍)且OBV下行", strong=True)

    # 波动率位置：远离 EMA 的高位加速 / 低位杀跌
    dist = (price - ema_f[i]) / atr_v
    if dist > 2.0:
        add("sell", "volatility", 12, f"高于短均线 {dist:.1f}×ATR（高位加速）", strong=True)
    elif dist < -2.0:
        add("buy", "volatility", 12, f"低于短均线 {abs(dist):.1f}×ATR（超跌）", strong=True)

    # 阶段高低点（弱确认）
    win = prices[max(0, i - 10): i + 1]
    if price >= max(win) and sb > 0:
        add("buy", "extreme", 6, "创近10分钟新高")
    if price <= min(win) and ss > 0:
        add("sell", "extreme", 6, "创近10分钟新低")

    return min(sb, 100.0), min(ss, 100.0), rb, rs, fb, fs, regime, location, atr_v, atr_pct


def _build_context(prices, avgs, vols, p: QuantParams) -> dict:
    n = len(prices)
    obv = _obv(prices, vols)
    return {
        "prices": prices, "avgs": avgs, "vols": vols,
        "ema_f": _ema(prices, p.ema_fast),
        "ema_s": _ema(prices, p.ema_slow),
        "ema_l": _ema(prices, p.ema_long),
        "adx": _adx_like(prices, p.adx_period),
        "atr": _atr(prices, p.atr_period),
        "rsi": _rsi(prices, p.rsi_period),
        "vol_ma": _ma(vols, 10),
        "obv": obv,
        "obv_ma": _ma(obv, 10),
        "hi": [max(prices[max(0, i - 59): i + 1]) for i in range(n)],
        "lo": [min(prices[max(0, i - 59): i + 1]) for i in range(n)],
    }


def detect_signals(points: List[MinutePoint], params: QuantParams | None = None) -> List[TradeSignal]:
    """对分时序列计算买卖点，返回按时间升序排列的信号列表（接口兼容旧版）。"""
    p = params or QuantParams()
    try:
        clean = _sanitize(points or [], p.max_price_jump_pct)
    except Exception:
        return []
    n = len(clean)
    min_needed = max(p.ema_long, p.rsi_period, p.atr_period) + p.confirm_bars + 2
    if n < min_needed:
        return []
    try:
        prices = [pt.price for pt in clean]
        avgs = [pt.avg if pt.avg > 0 else pt.price for pt in clean]
        vols = [pt.volume for pt in clean]
        ctx = _build_context(prices, avgs, vols, p)
        scores = []
        warm = max(p.ema_long, p.atr_period)
        for i in range(n):
            if i < warm:
                scores.append((0.0, 0.0, [], [], [], [], "range", "mid", 0.0, 0.0))
            else:
                scores.append(_score_at(i, ctx, p))

        raw: List[TradeSignal] = []
        last_kind: str | None = None
        last_idx = -10 ** 9
        for i in range(warm, n - p.confirm_bars + 1):
            sb, ss, rb, rs, fb, fs, regime, location, atr_v, atr_pct = scores[i]
            kind = None
            if sb >= p.buy_threshold and sb >= ss:
                kind = "buy"
            elif ss >= p.sell_threshold and ss > sb:
                kind = "sell"
            if not kind:
                continue
            factors = fb if kind == "buy" else fs
            if len(set(factors)) < p.min_factors:
                continue
            base = sb if kind == "buy" else ss
            confirmed = True
            for k in range(1, p.confirm_bars):
                b2, s2 = scores[i + k][0], scores[i + k][1]
                if kind == "buy" and not (b2 >= s2 and b2 >= base * 0.4):
                    confirmed = False
                    break
                if kind == "sell" and not (s2 > b2 and s2 >= base * 0.4):
                    confirmed = False
                    break
            if not confirmed:
                continue
            if kind == last_kind and (i - last_idx) < p.min_gap_minutes:
                continue
            if i - last_idx < max(1, p.min_gap_minutes // 2):
                continue

            tp = min(p.max_atr_pct, max(p.take_profit_pct, atr_pct * p.atr_tp_mult))
            sl = min(p.max_atr_pct * 0.8, max(p.stop_loss_pct, atr_pct * p.atr_sl_mult))
            price = prices[i]
            if regime == "range" or not p.regime_filter:
                reg_label = "震荡"
            elif (kind == "buy" and regime == "up") or (kind == "sell" and regime == "down"):
                reg_label = "顺势"
            else:
                reg_label = "逆势"
            raw.append(TradeSignal(
                index=i, time=clean[i].time, kind=kind, price=price, score=round(base, 1),
                reason=(f"{'买入参考' if kind == 'buy' else '卖出参考'} · "
                        + "；".join((rb if kind == "buy" else rs)[:3])
                        + f"（强度{int(base)}，{reg_label}）"),
                factors=list(dict.fromkeys(factors)),
                regime=regime, location=location,
                atr=round(atr_v, 4), atr_pct=round(atr_pct, 3),
                stop_price=round(price * (1 - sl / 100.0) if kind == "buy"
                                 else price * (1 + sl / 100.0), 3),
                target_price=round(price * (1 + tp / 100.0) if kind == "buy"
                                   else price * (1 - tp / 100.0), 3),
                confidence=round(min(0.95, 0.4 + 0.07 * len(set(factors)) + 0.2 * base / 100.0), 3),
            ))
            last_kind, last_idx = kind, i

        # 同类过近保留最强（用分钟间隔，避免跨午休按索引误判）
        result: List[TradeSignal] = []
        last_by_kind: dict[str, TradeSignal] = {}
        for sig in raw:
            prev = last_by_kind.get(sig.kind)
            if prev and abs(_to_minutes(sig.time) - _to_minutes(prev.time)) < p.min_gap_minutes:
                if sig.score > prev.score:
                    result[result.index(prev)] = sig
                    last_by_kind[sig.kind] = sig
                continue
            result.append(sig)
            last_by_kind[sig.kind] = sig
        result.sort(key=lambda s: s.index)
        return result
    except Exception:
        return []

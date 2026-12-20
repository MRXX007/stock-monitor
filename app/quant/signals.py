"""分时图量化买卖点标注算法 v3（纯计算，无 GUI / 无 I/O，便于单测）。

v3 相对 v2 的实质性改造：
  1. 因子分族去共线：12 因子归入 4 个独立族，族内只保留贡献最高的因子，
     「≥2 因子共振」改为「≥2 个不同族共振」，避免同源因子重复计数。
  2. 贡献归一化：每个因子输出 0~1 的强度，按族权重汇总到 0~100 分；
     分母固定为 4 族的理论最大贡献 × 顺势系数，因此阈值 50 的含义稳定为
     「约一半的理论最大强度」，不再随配置权重漂移。
  3. 市场状态门控：弱市中买入分数按 market_bias 折减，由引擎注入指数状态。
  4. 分数平滑：对买卖分数做 EMA，减少单根噪声导致的信号翻转。
  5. 置信度校准：Platt 缩放后的经验胜率；冷启动使用保守先验并明确未校准。
  6. 可解释输出：每条信号带 contributions / families / explain（主因 + 反证 + 风险 + 条件）。

接口兼容：detect_signals(points, params) -> List[TradeSignal] 保持不变；
QuantParams.from_config 兼容旧配置缺失的新字段；旧版字段全部保留。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Tuple

from app.core.models import MinutePoint, TradeSignal
from app.quant.calibration import Calibration, from_config as _calib_from_config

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

# 4 个独立因子族：族内高度相关，只取贡献最高者
FACTOR_FAMILIES: Dict[str, Tuple[str, ...]] = {
    "trend": ("ma_cross", "ma_trend", "trend"),
    "location": ("dev", "breakout", "volatility"),
    "momentum": ("rsi", "momentum", "divergence"),
    "structure": ("volume", "pattern", "extreme"),
}
FAMILY_LABELS: Dict[str, str] = {
    "trend": "趋势结构", "location": "价格位置",
    "momentum": "动量背离", "structure": "量价结构",
}
FACTOR_FAMILY: Dict[str, str] = {
    key: fam for fam, keys in FACTOR_FAMILIES.items() for key in keys
}

# 因子基础强度（0~1）：事件型因子高，持续状态型因子低
FACTOR_STRENGTH: Dict[str, float] = {
    "dev": 0.70, "ma_cross": 1.00, "ma_trend": 0.50, "rsi": 0.80,
    "breakout": 0.90, "momentum": 0.70, "volume": 0.85, "extreme": 0.40,
    "trend": 0.80, "divergence": 0.90, "pattern": 0.75, "volatility": 0.70,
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
    min_gap_minutes: int = 4      # v4：由 6 下调，减少同向信号间隔滞后
    buy_threshold: float = 50.0
    sell_threshold: float = 50.0
    confirm_bars: int = 1         # v4：由 2 下调；领先预警负责更早提示，确认信号不再多等一根
    max_price_jump_pct: float = 9.5
    # v2
    ema_fast: int = 12
    ema_slow: int = 26
    ema_long: int = 60
    atr_period: int = 14
    adx_period: int = 14
    min_factors: int = 2          # v3 语义：最少独立因子族数
    regime_filter: bool = True
    atr_tp_mult: float = 1.5
    atr_sl_mult: float = 1.0
    max_atr_pct: float = 3.0
    take_profit_pct: float = 0.8
    stop_loss_pct: float = 0.6
    weights: Dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    # v3
    market_bias: float = 1.0      # 弱市买入折减（0.6~1.0），由引擎注入
    score_ema_alpha: float = 0.75  # v4：由 0.5 上调，降低平滑带来的滞后；1.0 关闭
    calibration: Dict[str, float] = field(default_factory=dict)
    profile_version: int = 0

    @classmethod
    def from_config(cls, cfg: dict) -> "QuantParams":
        cfg = cfg or {}
        try:
            def number(key, default, cast=float, low=None, high=None):
                v = cast(cfg.get(key, default))
                if low is not None:
                    v = max(low, v)
                if high is not None:
                    v = min(high, v)
                return v
            return cls(
                ma_short=number("ma_short", 5, int, 2),
                ma_long=number("ma_long", 20, int, 3),
                rsi_period=number("rsi_period", 14, int, 2),
                rsi_overbought=number("rsi_overbought", 70.0),
                rsi_oversold=number("rsi_oversold", 30.0),
                min_gap_minutes=number("min_gap_minutes", 6, int, 0),
                buy_threshold=number("buy_threshold", 50.0),
                sell_threshold=number("sell_threshold", 50.0),
                confirm_bars=number("confirm_bars", 2, int, 1),
                ema_fast=number("ema_fast", 12, int, 2),
                ema_slow=number("ema_slow", 26, int, 3),
                ema_long=number("ema_long", 60, int, 5),
                atr_period=number("atr_period", 14, int, 2),
                adx_period=number("adx_period", 14, int, 2),
                min_factors=number("min_factors", 2, int, 1, 4),
                regime_filter=bool(cfg.get("regime_filter", True)),
                atr_tp_mult=number("atr_tp_mult", 1.5, float, 0.5),
                atr_sl_mult=number("atr_sl_mult", 1.0, float, 0.3),
                max_atr_pct=number("max_atr_pct", 3.0, float, 0.5),
                take_profit_pct=number("take_profit_pct", 0.8, float, 0.1),
                stop_loss_pct=number("stop_loss_pct", 0.6, float, 0.1),
                weights=clean_weights(cfg.get("weights")),
                market_bias=number("market_bias", 1.0, float, 0.5, 1.0),
                score_ema_alpha=number("score_ema_alpha", 0.5, float, 0.1, 1.0),
                calibration=cfg.get("calibration") if isinstance(cfg.get("calibration"), dict) else {},
                profile_version=number("profile_version", 0, int, 0),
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


def _rsi_value(avg_g: float, avg_l: float) -> float:
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_g / avg_l)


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
        hh, mm = str(t).strip()[-5:].split(":")[:2]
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
        clean.append(MinutePoint(time=pt.time, price=price, avg=avg, volume=vol,
                                 volume_type=getattr(pt, "volume_type", "incremental"),
                                 quality=getattr(pt, "quality", "ok")))
        last_valid = price
    # 上游误传累计成交量时差分还原；该点标记为 degraded 供推荐层降权
    vols = [p.volume for p in clean]
    if len(vols) >= 20 and max(vols) > 0:
        nondec = sum(1 for i in range(1, len(vols)) if vols[i] >= vols[i - 1])
        if nondec >= int((len(vols) - 1) * 0.95) and vols[-1] > vols[0] * 3:
            deltas = [max(0.0, vols[0])]
            for i in range(1, len(vols)):
                deltas.append(max(0.0, vols[i] - vols[i - 1]))
            clean = [MinutePoint(time=p.time, price=p.price, avg=p.avg, volume=d,
                                 volume_type="incremental",
                                 quality="degraded" if p.quality == "ok" else p.quality)
                     for p, d in zip(clean, deltas)]
    return clean


def _finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


# ---------- v3 因子投票 ----------
@dataclass
class Vote:
    key: str
    text: str
    strength: float
    strong: bool = False


def _votes_at(i, ctx: dict, p: QuantParams) -> Tuple[List[Vote], List[Vote], str, str, float, float]:
    prices, avgs, vols = ctx["prices"], ctx["avgs"], ctx["vols"]
    ema_f, ema_s, ema_l = ctx["ema_f"], ctx["ema_s"], ctx["ema_l"]
    adx, atr, rsi = ctx["adx"], ctx["atr"], ctx["rsi"]
    vol_ma, obv, obv_ma = ctx["vol_ma"], ctx["obv"], ctx["obv_ma"]
    hi, lo = ctx["hi"], ctx["lo"]
    price, avg = prices[i], avgs[i]

    needed = (price, avg, ema_f[i], ema_s[i], ema_l[i], adx[i], atr[i],
              rsi[i], rsi[i - 1], vol_ma[i], obv_ma[i])
    if not all(_finite(x) for x in needed):
        return [], [], "range", "mid", 0.0, 0.0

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

    buy: List[Vote] = []
    sell: List[Vote] = []
    S = FACTOR_STRENGTH

    def add(kind: str, key: str, text: str, mult: float = 1.0, strong: bool = False) -> None:
        strength = min(1.0, S.get(key, 0.6) * max(0.2, mult))
        (buy if kind == "buy" else sell).append(Vote(key, text, strength, strong))

    # 位置族
    if z <= -0.5:
        add("buy", "dev", f"价格低于均价 {abs(z):.1f}×ATR", min(1.6, abs(z) / 1.2))
    if z >= 0.5:
        add("sell", "dev", f"价格高于均价 {z:.1f}×ATR", min(1.6, z / 1.2))
    vol_ratio = vols[i] / vol_ma[i] if vol_ma[i] > 0 else 1.0
    if i >= 2 and prices[i - 2] < avgs[i - 2] and price > avg:
        add("buy", "breakout", "价格回升突破均价线", 1.1 if vol_ratio > 1.2 else 0.9,
            vol_ratio > 1.2)
    if i >= 2 and prices[i - 2] > avgs[i - 2] and price < avg:
        add("sell", "breakout", "价格回落跌破均价线", 1.1 if vol_ratio > 1.2 else 0.9,
            vol_ratio > 1.2)
    dist = (price - ema_f[i]) / atr_v
    if dist > 2.0:
        add("sell", "volatility", f"高于短均线 {dist:.1f}×ATR（高位加速）", 1.0, True)
    elif dist < -2.0:
        add("buy", "volatility", f"低于短均线 {abs(dist):.1f}×ATR（超跌）", 1.0, True)

    # 趋势族
    golden = ema_f[i - 1] <= ema_s[i - 1] and ema_f[i] > ema_s[i]
    dead = ema_f[i - 1] >= ema_s[i - 1] and ema_f[i] < ema_s[i]
    if golden:
        add("buy", "ma_cross", "短均线上穿长均线(金叉)", 1.0, True)
    if dead:
        add("sell", "ma_cross", "短均线下穿长均线(死叉)", 1.0, True)
    if ema_f[i] > ema_s[i]:
        add("buy", "ma_trend", "均线多头排列")
    else:
        add("sell", "ma_trend", "均线空头排列")
    if regime == "up":
        add("buy", "trend", f"上升趋势确认(ADX {adx[i]:.0f})", 1.0, True)
    elif regime == "down":
        add("sell", "trend", f"下降趋势确认(ADX {adx[i]:.0f})", 1.0, True)

    # 动量族
    if rsi[i] < p.rsi_oversold and rsi[i] > rsi[i - 1]:
        add("buy", "rsi", f"RSI 超卖({rsi[i]:.0f})后回升")
    if rsi[i] > p.rsi_overbought and rsi[i] < rsi[i - 1]:
        add("sell", "rsi", f"RSI 超买({rsi[i]:.0f})后回落")
    look = 8
    if i > look:
        php, plp = max(prices[i - look:i]), min(prices[i - look:i])
        rhp, rlp = max(rsi[i - look:i]), min(rsi[i - look:i])
        if price >= php * 0.998 and rsi[i] < rhp - 4:
            add("sell", "divergence", "价格新高但 RSI 未创新高(顶背离)", 1.0, True)
        if price <= plp * 1.002 and rsi[i] > rlp + 4:
            add("buy", "divergence", "价格新低但 RSI 未创新低(底背离)", 1.0, True)
    if i > 3:
        falling = all(prices[k] < prices[k - 1] for k in range(i - 3, i))
        rising = all(prices[k] > prices[k - 1] for k in range(i - 3, i))
        if falling and price > prices[i - 1]:
            add("buy", "momentum", "连续3分钟下跌后转涨")
        if rising and price < prices[i - 1]:
            add("sell", "momentum", "连续3分钟上涨后转跌")

    # 量价结构族
    obv_slope = obv[i] - obv_ma[i]
    if vol_ratio > 1.3:
        if obv_slope > 0:
            add("buy", "volume", f"放量({vol_ratio:.1f}倍)且OBV上行", 1.0, True)
        elif obv_slope < 0:
            add("sell", "volume", f"放量({vol_ratio:.1f}倍)且OBV下行", 1.0, True)
    if i >= 3:
        body = price - prices[i - 1]
        prev = prices[i - 1] - prices[i - 2]
        if body > 0 and prev < 0 and abs(body) > abs(prev) * 1.2 and price > avg:
            add("buy", "pattern", "阳线吞没前一根阴线", 1.0, True)
        if body < 0 and prev > 0 and abs(body) > abs(prev) * 1.2 and price < avg:
            add("sell", "pattern", "阴线吞没前一根阳线", 1.0, True)
    win = prices[max(0, i - 10): i + 1]
    if price >= max(win) and buy:
        add("buy", "extreme", "创近10分钟新高", 0.8)
    if price <= min(win) and sell:
        add("sell", "extreme", "创近10分钟新低", 0.8)

    return buy, sell, regime, location, atr_v, atr_pct


def _dir_mult(kind: str, regime: str, p: QuantParams) -> float:
    if not p.regime_filter or regime == "range":
        return 0.9
    if regime == "up":
        return 1.25 if kind == "buy" else 0.5
    return 1.25 if kind == "sell" else 0.5


def _loc_mult(kind: str, location: str, strong: bool) -> float:
    if strong:
        return 1.0
    if kind == "buy" and location == "high":
        return 0.55
    if kind == "sell" and location == "low":
        return 0.55
    return 1.0


def _aggregate(votes: List[Vote], kind: str, p: QuantParams,
               regime: str, location: str) -> Tuple[float, Dict[str, Vote], Dict[str, float]]:
    """族内取最强因子，返回 (0~100 分, 族->Vote, 因子->贡献分)。"""
    w = p.weights or DEFAULT_WEIGHTS

    def wt(key: str) -> float:
        try:
            return max(0.4, min(2.0, float(w.get(key, 1.0))))
        except (TypeError, ValueError):
            return 1.0

    best: Dict[str, Vote] = {}
    for v in votes:
        fam = FACTOR_FAMILY.get(v.key)
        if not fam:
            continue
        if fam not in best or v.strength > best[fam].strength:
            best[fam] = v
    denom = sum(max(wt(k) for k in keys) * 1.25 for keys in FACTOR_FAMILIES.values())
    weighted = 0.0
    contribs: Dict[str, float] = {}
    factor_dir = _dir_mult(kind, regime, p)
    for fam, v in best.items():
        val = (v.strength * wt(v.key) * factor_dir *
               _loc_mult(kind, location, v.strong))
        contribs[v.key] = round(val, 4)
        weighted += val
    if kind == "buy":
        weighted *= p.market_bias   # 弱市买入折减；卖出不折减
    score = min(100.0, 100.0 * weighted / denom) if denom > 0 else 0.0
    return round(score, 2), best, contribs


def _build_explain(kind: str, best: Dict[str, Vote], contribs: Dict[str, float],
                   opposite: Dict[str, Vote], score: float, regime: str,
                   location: str, atr_pct: float, tp: float, sl: float,
                   confidence: float, calibrated: bool) -> Tuple[List[dict], dict]:
    total = sum(contribs.values()) or 1.0
    reasons = []
    for fam, v in sorted(best.items(), key=lambda kv: contribs.get(kv[1].key, 0.0), reverse=True):
        reasons.append({
            "factor": v.key, "label": FACTOR_LABELS.get(v.key, v.key),
            "family": FAMILY_LABELS.get(fam, fam), "text": v.text,
            "contribution_pct": round(100.0 * contribs.get(v.key, 0.0) / total, 1),
        })
    counter = "未发现明显反向因子"
    if opposite:
        ov = max(opposite.values(), key=lambda x: x.strength)
        counter = f"反向因素：{FACTOR_LABELS.get(ov.key, ov.key)}（{ov.text}）"
    reg_cn = {"up": "上升趋势", "down": "下降趋势", "range": "震荡"}.get(regime, "震荡")
    loc_cn = {"low": "低位区", "mid": "中位区", "high": "高位区"}.get(location, "中位区")
    rr = round(tp / max(sl, 0.01), 2)
    explain = {
        "summary": f"{'买入' if kind == 'buy' else '卖出'}参考 · 强度 {score:.0f} · "
                   f"{reg_cn}·{loc_cn} · ATR {atr_pct:.2f}%",
        "reasons": reasons,
        "counter": counter,
        "risk": f"目标 {tp:g}% / 失效 {sl:g}%，盈亏比 {rr:g}；"
                f"波动率 {atr_pct:.2f}%，超过 {sl:g}% 反向波动即失效",
        "condition": (f"若后续 2 根分时维持同向且量能不萎缩，则参考有效；"
                      f"否则价格触及失效价或反向因子转强，应放弃本次参考。"
                      if kind == "buy" else
                      f"若后续 2 根分时维持弱势且无明显放量回升，则参考有效；"
                      f"否则收复失效价视为普通回撤。"),
        "confidence_note": "已按历史样本校准" if calibrated else "样本不足，置信度为保守估计",
    }
    return reasons, explain


def _build_context(prices, avgs, vols, p: QuantParams) -> dict:
    n = len(prices)
    return {
        "prices": prices, "avgs": avgs, "vols": vols,
        "ema_f": _ema(prices, p.ema_fast),
        "ema_s": _ema(prices, p.ema_slow),
        "ema_l": _ema(prices, p.ema_long),
        "adx": _adx_like(prices, p.adx_period),
        "atr": _atr(prices, p.atr_period),
        "rsi": _rsi(prices, p.rsi_period),
        "vol_ma": _ma(vols, 10),
        "obv": _obv(prices, vols),
        "obv_ma": _ma(_obv(prices, vols), 10),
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
        calib = _calib_from_config(p.calibration)
        warm = max(p.ema_long, p.atr_period)

        scores: List[Tuple[float, float, dict, dict, dict, str, str, float, float, dict, dict]] = []
        for i in range(n):
            if i < warm:
                scores.append((0.0, 0.0, {}, {}, {}, "range", "mid", 0.0, 0.0, {}, {}))
                continue
            bv, sv, regime, location, atr_v, atr_pct = _votes_at(i, ctx, p)
            sb, bb, cb = _aggregate(bv, "buy", p, regime, location)
            ss, bs, cs = _aggregate(sv, "sell", p, regime, location)
            scores.append((sb, ss, bb, bs, cb, regime, location, atr_v, atr_pct, cs, sv))

        # EMA 平滑：抑制单根噪声造成的分数跳变
        alpha = min(1.0, max(0.1, p.score_ema_alpha))
        smooth_b = smooth_s = 0.0
        for idx, item in enumerate(scores):
            sb, ss = item[0], item[1]
            if idx == 0 or alpha >= 1.0:
                smooth_b, smooth_s = sb, ss
            else:
                smooth_b = alpha * sb + (1.0 - alpha) * smooth_b
                smooth_s = alpha * ss + (1.0 - alpha) * smooth_s
            scores[idx] = (round(smooth_b, 2), round(smooth_s, 2), *item[2:])

        raw: List[TradeSignal] = []
        last_kind = None
        last_idx = -10 ** 9
        for i in range(warm, n - p.confirm_bars + 1):
            sb, ss, bb, bs, cb, regime, location, atr_v, atr_pct, cs, sv_list = scores[i]
            kind = None
            if sb >= p.buy_threshold and sb >= ss:
                kind = "buy"
            elif ss >= p.sell_threshold and ss > sb:
                kind = "sell"
            if not kind:
                continue
            best = bb if kind == "buy" else bs
            contribs = cb if kind == "buy" else cs
            families = list(best.keys())
            # 广度门槛：至少 min_factors 个不同因子族（而非同源因子重复计数）
            if len(families) < p.min_factors:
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
            opposite = bs if kind == "buy" else bb
            confidence = calib.probability(base)
            reasons, explain = _build_explain(
                kind, best, contribs, opposite, base, regime, location,
                atr_pct, tp, sl, confidence, calib.fitted,
            )
            main = "、".join(f"{r['label']}({r['contribution_pct']:.0f}%)" for r in reasons[:2])
            raw.append(TradeSignal(
                index=i, time=clean[i].time, kind=kind, price=price, score=round(base, 1),
                reason=(f"{'买入参考' if kind == 'buy' else '卖出参考'} · 主因：{main}"
                        f"（强度{int(base)}，{reg_label}，{len(families)}族共振）"),
                factors=list(dict.fromkeys(v.key for v in best.values())),
                regime=regime, location=location,
                atr=round(atr_v, 4), atr_pct=round(atr_pct, 3),
                stop_price=round(price * (1 - sl / 100.0) if kind == "buy"
                                 else price * (1 + sl / 100.0), 3),
                target_price=round(price * (1 + tp / 100.0) if kind == "buy"
                                   else price * (1 - tp / 100.0), 3),
                confidence=confidence,
                contributions={r["factor"]: r["contribution_pct"] for r in reasons},
                explain=explain, families=families,
            ))
            last_kind, last_idx = kind, i

        result: List[TradeSignal] = []
        last_by_kind: dict = {}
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

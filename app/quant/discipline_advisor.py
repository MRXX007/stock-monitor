"""仓位纪律与风控助手（纯计算，无 I/O / 无 Qt / 无买卖信号）。

产品定位：只输出纪律提示，不预测涨跌、不产生买卖指令。
所有因子分数明确标注"参考/解释"，绝不显示"买入/卖出"字样。

七类提示：
  1. chase_high      追高拦截
  2. loss_streak     连亏熔断
  3. min_holding     最小持有提醒
  4. trade_frequency 调仓频率提醒
  5. scenario_reduce 场景降频/降仓提示
  6. position_cap    仓位上限分档
  7. factor_explain  因子解释面板（参考/解释）

每条提示含：触发条件、优先级、去抖/滞回、可配置项。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

PRIORITY = {"loss_streak": 1, "chase_high": 2, "scenario_reduce": 3,
            "trade_frequency": 4, "min_holding": 5, "position_cap": 6,
            "factor_explain": 7}


@dataclass
class AdvisorConfig:
    """全部可配置项（固定默认值，不根据回测结果调）。"""
    chase_high_pct: float = 3.0          # 距日内高点小于该值视为追高
    chase_debounce_bars: int = 3         # 追高提示去抖
    loss_streak_limit: int = 3           # 连亏几次熔断
    loss_streak_cooldown: int = 5        # 熔断后冷静 bar 数
    min_holding_bars: int = 5            # 最小持有 bar 数
    max_trades_per_day: int = 3          # 每日调仓上限
    trade_freq_warn: int = 2             # 达到上限前几次开始提醒
    scenario_reduce_scenarios: Tuple[str, ...] = ("range", "downtrend")
    scenario_cap_pct: float = 10.0       # 降频场景仓位上限
    position_cap_single: float = 20.0    # 单票上限
    position_cap_total: float = 70.0     # 总仓位上限
    hysteresis_pct: float = 10.0         # 档位变化滞回
    factor_label: str = "参考/解释"       # 因子分数标签（固定）


@dataclass
class Advisory:
    kind: str
    level: str              # info / warn / block
    title: str
    detail: str
    priority: int
    condition: str          # 触发条件（透明）
    debounce: str           # 去抖/滞回说明
    config_key: str         # 可配置项
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind, "level": self.level, "title": self.title,
            "detail": self.detail, "priority": self.priority,
            "condition": self.condition, "debounce": self.debounce,
            "config_key": self.config_key, "data": self.data,
            "disclaimer": "技术面参考，不构成投资建议",
        }


class DisciplineAdvisor:
    """纪律提示引擎：有状态（连亏/持有/调仓/去抖），per-stock 独立。"""

    def __init__(self, cfg: Optional[AdvisorConfig] = None):
        self.cfg = cfg or AdvisorConfig()
        self._states: Dict[str, Dict[str, Any]] = {}

    def _state(self, code: str) -> Dict[str, Any]:
        return self._states.setdefault(code, {
            "loss_streak": 0, "cooldown_left": 0,
            "last_change_bar": -999, "trades_today": 0, "day": "",
            "last_chase_bar": -999, "peak": 0.0,
        })

    def snapshot(self) -> Dict[str, Dict[str, Any]]:
        return {code: dict(s) for code, s in self._states.items()}

    def advise(self, code: str, bar: int, day: str, price: float,
               day_high: float, day_low: float, scenario: str,
               current_pct: float, total_pct: float,
               held_bars: int, recent_changes: int,
               factor_scores: Optional[Dict[str, float]] = None,
               factor_explain: Optional[Dict[str, str]] = None) -> List[Advisory]:
        """输入当前状态，输出按优先级排序的纪律提示（无买卖指令）。"""
        c = self.cfg
        s = self._state(code)
        if s["day"] != day:
            s["day"] = day
            s["trades_today"] = 0
        out: List[Advisory] = []

        # 1. 连亏熔断（最高优先级）
        if s["cooldown_left"] > 0:
            s["cooldown_left"] -= 1
            out.append(Advisory(
                "loss_streak", "block", "连亏熔断中",
                f"已连续亏损 {s['loss_streak']} 次，冷静期剩余 {s['cooldown_left']} bar",
                1, f"连续亏损 ≥ {c.loss_streak_limit} 次", f"冷静 {c.loss_streak_cooldown} bar",
                "loss_streak_limit / loss_streak_cooldown",
            ))
        elif s["loss_streak"] >= c.loss_streak_limit:
            s["cooldown_left"] = c.loss_streak_cooldown
            out.append(Advisory(
                "loss_streak", "block", "触发连亏熔断",
                f"连续亏损达到 {s['loss_streak']} 次，暂停新调仓",
                1, f"连续亏损 ≥ {c.loss_streak_limit} 次", f"冷静 {c.loss_streak_cooldown} bar",
                "loss_streak_limit / loss_streak_cooldown",
            ))

        # 2. 追高拦截（带去抖）
        span = max(day_high - day_low, price * 0.001)
        pos = (price - day_low) / span
        if pos >= 1 - c.chase_high_pct / 100.0 and bar - s["last_chase_bar"] >= c.chase_debounce_bars:
            s["last_chase_bar"] = bar
            out.append(Advisory(
                "chase_high", "warn", "追高提示",
                f"现价处于日内区间 {pos:.0%} 位置，接近高点",
                2, f"价格位置 ≥ {100 - c.chase_high_pct:.0f}%",
                f"同股 {c.chase_debounce_bars} bar 内不重复", "chase_high_pct / chase_debounce_bars",
            ))

        # 3. 场景降频/降仓
        if scenario in c.scenario_reduce_scenarios:
            out.append(Advisory(
                "scenario_reduce", "warn", "场景降频提示",
                f"当前为{scenario}场景，建议降低调仓频率并控制仓位 ≤ {c.scenario_cap_pct:.0f}%",
                3, f"场景 ∈ {list(c.scenario_reduce_scenarios)}",
                "场景切换时立即生效", "scenario_reduce_scenarios / scenario_cap_pct",
                {"scenario": scenario, "cap_pct": c.scenario_cap_pct},
            ))

        # 4. 调仓频率提醒
        if s["trades_today"] >= c.trade_freq_warn:
            out.append(Advisory(
                "trade_frequency", "warn", "调仓频率提醒",
                f"今日已调仓 {s['trades_today']} 次，上限 {c.max_trades_per_day} 次",
                4, f"当日调仓 ≥ {c.trade_freq_warn} 次", "按日重置",
                "max_trades_per_day / trade_freq_warn",
            ))

        # 5. 最小持有提醒
        if 0 < current_pct and held_bars < c.min_holding_bars:
            out.append(Advisory(
                "min_holding", "info", "最小持有提醒",
                f"当前持有 {held_bars} bar，低于建议的 {c.min_holding_bars} bar",
                5, f"有仓且持有 < {c.min_holding_bars} bar", "按 bar 计",
                "min_holding_bars",
            ))

        # 6. 仓位上限分档
        if total_pct > c.position_cap_total or current_pct > c.position_cap_single:
            out.append(Advisory(
                "position_cap", "block", "仓位上限提示",
                f"单票 {current_pct:.0f}%（上限 {c.position_cap_single:.0f}%），"
                f"总仓 {total_pct:.0f}%（上限 {c.position_cap_total:.0f}%）",
                6, f"单票 > {c.position_cap_single}% 或总仓 > {c.position_cap_total}%",
                f"档位变化 < {c.hysteresis_pct}% 不提示",
                "position_cap_single / position_cap_total / hysteresis_pct",
            ))

        # 7. 因子解释面板（参考/解释，无买卖字样）
        if factor_scores:
            items = []
            for key, value in sorted(factor_scores.items(), key=lambda kv: -abs(kv[1])):
                items.append({
                    "factor": key, "score": round(float(value), 3),
                    "label": c.factor_label,
                    "explain": (factor_explain or {}).get(key, "技术面参考值"),
                })
            out.append(Advisory(
                "factor_explain", "info", "因子解释面板",
                "以下数值仅为技术面参考/解释，不代表买卖方向",
                7, "因子得分存在时展示", "每 bar 刷新",
                "factor_label",
                {"items": items, "label": c.factor_label},
            ))

        out.sort(key=lambda a: (a.priority, a.kind))
        return out

    # ---------- 状态更新（由调用方在确认事件后触发） ----------
    def record_loss(self, code: str) -> None:
        s = self._state(code)
        s["loss_streak"] += 1

    def record_win(self, code: str) -> None:
        s = self._state(code)
        s["loss_streak"] = 0

    def record_rebalance(self, code: str, bar: int) -> None:
        s = self._state(code)
        s["last_change_bar"] = bar
        s["trades_today"] += 1

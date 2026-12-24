"""配置管理：JSON 持久化，默认配置 + 运行时读写。"""
from __future__ import annotations

import json
import os
import uuid
from copy import deepcopy
from typing import Any, Dict

from app.core.global_symbols import (
    global_code_by_name, is_global_code, is_sector_code, normalize_global_code,
)
from app.core.indices import INDEX_BY_CODE

APP_NAME = "StockMonitor"
MAX_WATCHLIST = 30            # 自选股上限


def app_dir() -> str:
    """配置文件所在目录：EXE 同级目录（可写），开发时为项目根目录。"""
    import sys
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def config_path() -> str:
    return os.path.join(app_dir(), "config.json")


def feedback_path() -> str:
    """算法提醒决策记录与优化记录的持久化路径（与配置同目录）。"""
    return os.path.join(app_dir(), "feedback.json")


DEFAULT_CONFIG: Dict[str, Any] = {
    # 展示模式（三者可同时勾选）：窗口模式 / 悬浮模式 / 任务栏模式
    # display_mode 仅保留为旧字段（优先级：window > float），供旧入口读取
    "window_mode": True,
    "float_mode": False,
    "taskbar_mode": False,
    "display_mode": "window",
    # 悬浮面板独立配置
    "float_opacity": 0.86,
    "float_collapsed": False,
    "float_pinned": True,
    "float_always_show": False,
    "float_size": [270, 380],
    "always_on_top": True,
    "color_scheme": "classic",    # classic 经典红涨绿跌 / mono 黑白学习模式
    "opacity": 1.0,               # 0.0 ~ 1.0（首次打开默认 100% 不透明，避免背景文字透出）
    "refresh_interval": 5,        # 秒
    "poll_minute_chart": True,    # 展开分时图时是否轮询刷新
    # 自选股（最多 30 只），代码格式 600519.SH / 000001.SZ
    "watchlist": ["600519.SH", "000858.SZ", "300750.SZ", "601318.SH"],
    # “自选”分组成员（与全局股票池 watchlist 解耦：加入其它分组不会自动进入自选）
    "watch_all_codes": ["600519.SH", "000858.SZ", "300750.SZ", "601318.SH"],
    # 大盘指数（默认展示 6 个，最多 10 个），宽基+行业指数均支持
    "indices": ["sh.000001", "sz.399001", "sz.399006", "sh.000688", "sh.000300", "sh.000905"],
    "max_indices": 10,                 # 指数展示个数上限（可调 1~10）
    # 数据源: "auto" 多源热备(推荐) / 单源 eastmoney|tencent|tonghuashun|sina|xgquant
    # 也可填列表自定义优先级，如 ["tencent","eastmoney","sina"]
    "data_source": "auto",
    # 速度优先：启动时并发探测各源响应延迟，按最快优先排序（默认开启）
    "speed_first": True,
    "speed_probe_interval": 300,   # 秒，定期重新探测以适配网络变化
    # 指数数据源：最多 5 家，按需启用。可选 eastmoney/tencent/tonghuashun/sina/xgquant
    "index_sources": ["eastmoney", "tencent", "tonghuashun", "sina"],
    "xgquant": {
        "url": "127.0.0.1",
        "port": 8888,
        "user": "",
        "password": "",
        "auth_code": "",
    },
    # 每只股票的预警阈值: {code: {"up": 5.0, "down": -5.0, "enabled": true, "algo_alert": true}}
    # algo_alert 为 true 时，算法识别到该股买卖点会自动提醒并记录决策
    "alerts": {},
    # 量化买卖点参数（buy/sell_threshold、weights 可由反馈优化器自动调整）
    "quant": {
        "ma_short": 5,
        "ma_long": 20,
        "rsi_period": 14,
        "rsi_overbought": 70,
        "rsi_oversold": 30,
        "min_gap_minutes": 4,     # v4：由 6 下调，减少同向信号间隔滞后
        "buy_threshold": 50.0,    # 买入信号强度阈值（自动优化可调 35~72）
        "sell_threshold": 50.0,   # 卖出信号强度阈值
        "confirm_bars": 1,        # v4：由 2 下调；更早提示交给领先预警层
        # v2：趋势/位置/波动率过滤
        "ema_fast": 12, "ema_slow": 26, "ema_long": 60,
        "atr_period": 14, "adx_period": 14,
        "min_factors": 2,          # 至少 2 个独立因子共振才出信号
        "regime_filter": True,     # 逆势信号降权（趋势优先）
        "atr_tp_mult": 1.5, "atr_sl_mult": 1.0, "max_atr_pct": 3.0,
        # 因子权重（自动优化按 IC/IR 与样本量平滑调整，范围 0.5~1.8）
        "weights": {
            "dev": 1.0, "ma_cross": 1.0, "ma_trend": 1.0, "rsi": 1.0,
            "breakout": 1.0, "momentum": 1.0, "volume": 1.0, "extreme": 1.0,
            "trend": 1.0, "divergence": 1.0, "pattern": 1.0, "volatility": 1.0,
        },
        "auto_optimize": True,          # 是否启用算法参数自动优化
        "alert_cooldown_minutes": 30,   # 同股票同方向重复提醒抑制冷却期
        "eval_horizon_minutes": 30,     # 决策结果跟踪时长
        "take_profit_pct": 0.8,         # 有利方向波动达到该百分比判定成功
        "stop_loss_pct": 0.6,           # 反向波动达到该百分比判定失败
        "min_samples": 30,              # v3 优化护栏下限（旧配置低于 30 时自动按 30 处理）
        "min_new_samples": 10,          # 距上次优化至少新增的评估样本
        "target_success_rate": 0.55,    # 兼容旧字段；v3 改用期望收益/盈亏比目标
        # v3 新增
        "benchmark": "sh.000300",       # 相对收益基准（沪深300）
        "market_gate": True,            # 弱市买入降权
        "score_ema_alpha": 0.75,        # v4：由 0.5 上调，降低平滑滞后，1.0 关闭
        "min_amount": 0.0,              # 推荐过滤：最小成交额（0=不过滤）
        "limit_pct": 9.8,               # 推荐过滤：涨跌停附近阈值
        "max_recommendations": 5,       # 横截面推荐 Top-N
        "holidays": [],                 # 交易日历节假日 "YYYY-MM-DD"
        "apply_optimization_to_config": False,  # 优化是否写回用户配置（默认否，仅产出影子策略）
        "leading_enabled": True,        # v4：领先预警（watch/trigger）总开关
        # v5：全标的样本库与在线学习
        "sample_enabled": True,         # 对全部自选股采集样本（不依赖提醒开关）
        "sample_threshold": 15.0,       # 采样最低规则分，过滤无意义样本
        "sample_interval_minutes": 2,   # 采样间隔（分钟），控制样本规模
        "outcome_horizon_minutes": 10,  # 样本结果跟踪时长（交易分钟）
        "outcome_target_pct": 0.25,     # 样本正类阈值（%）
        "learn_enabled": True,          # 在线增量学习总开关
        # 产品定位：仓位纪律与风控助手。研究回测/信号默认关闭，与实盘提示隔离。
        "research_mode_enabled": False, # 研究模式（推荐/信号/回测）默认关闭
        "research_fixed_params": True,  # 研究模式固定参数，禁止按结果调阈值
        # P5 服务层（默认关闭；手机端需要时开启）
        "service_enabled": False,       # 是否随桌面端启动本地 API 服务
        "service_port": 8765,           # 本地服务端口
        "service_token": "",            # 访问 token（留空则不鉴权，仅限可信网络）
        # 个人风控参数（纪律引擎）
        "risk": {
            "max_position_pct": 20.0, "max_total_pct": 70.0,
            "risk_per_trade_pct": 1.0, "stop_loss_pct": 5.0,
            "take_profit_pct": 10.0, "cooldown_minutes": 30,
            "max_trades_per_day": 3, "max_consecutive_losses": 3,
            "avoid_chase_pct": 3.0,
        },
    },
    # 全局快捷键：仅保留一个“学习模式一键显示/隐藏”，对悬浮/窗口/任务栏三种模式均生效
    "hotkeys": {
        "toggle_mode": "Ctrl+Alt+S",
        "enabled": True,
        "resolved": {},               # 实际生效的快捷键（冲突时自动回退）
        "note": "",                   # 冲突 / 回退说明
    },
    "ticker_enabled": True,           # 任务栏滚动行情条
    "taskbar_mode": False,            # 任务栏模式（独立于悬浮/窗口，可共存）
    # 任务栏轮播股票：默认加入默认自选池前 10 只（最多 10 只）
    "taskbar_stocks": ["600519.SH", "000858.SZ", "300750.SZ", "601318.SH"],
    "taskbar_font_size": 13,          # 任务栏滚动条字体高度（px，8~24）
    # 采集配置（盘中自动任务用；范围固化，不依赖临时 --codes）
    "collection": {
        "candidates": [],             # 候选池（可手动填，最多100）
        "sectors": [],                # 行业板块代码（如 BK0477）
        "use_watchlist": True,        # 采集范围含自选
        "use_holdings": True,         # 采集范围含持仓
        "interval_minutes": 5,        # 盘中采集间隔（1或5分钟）
        "max_symbols": 120,           # 标的硬上限
        "source": "auto",             # auto/eastmoney/tencent
        "note": "交易日持久化到 market_data.db，不覆盖历史",
    },
    # 自选股列宽（可在列表表头拖动分隔线调整，持久化）
    "watch_cols": {"price": 88, "pct": 88, "alert": 32},
    # 自选分组：系统分组 all（自选分组）/ holding（持仓）固定存在；custom 为用户自定义
    "holdings": [],
    "watch_groups": {"active": "all", "custom": []},
    "pinned": [],                     # 置顶股票（按列表顺序优先展示）
    "favorites": {},                  # 收藏行颜色 {code: "orange"|"blue"|"red"}
    "watch_width": 460,               # 左侧自选面板宽度（380~520，拖动分隔手柄可调；≥500 显示 5/10/20 日涨幅列）
    "sector_heatmap": False,          # 是否在窗口右缘展示板块矩形热力图
    # 分时窗口显隐（与热力图同样的开关模式）：None=首次启动按窗口宽度自动（宽窗显示/窄窗隐藏），
    # True=显示，False=隐藏；用户切换后记住状态
    "chart_panel": None,
    "heat_width": 300,               # 热力图面板宽度（240-420）
    "heat_height": 0,                 # 热力图面板高度（0=铺满，最小 200）
    # 自选股 5 分钟异动提醒（默认开启：5 分钟内涨跌超过 3% 托盘提醒）
    "rapid_alert": {
        "enabled": True, "window_minutes": 5, "threshold_pct": 3.0,
        "cooldown_minutes": 10,
    },
    "window": {"x": 80, "y": 70, "width": 980, "height": 600},
}


class Config:
    # 这些键在新版曾被误放进 quant 子段，但所有消费方都用顶层 config.get 读取。
    # 构造时提升到顶层，保证默认值与用户覆盖都能被正确读到（兼容旧配置）。
    _PROMOTE_FROM_QUANT = (
        "research_mode_enabled", "research_fixed_params",
        "service_enabled", "service_port", "service_token",
    )

    def __init__(self, path: str | None = None):
        self.path = path or config_path()
        self.data = deepcopy(DEFAULT_CONFIG)
        self.load()
        self._promote_quant_keys()

    def _promote_quant_keys(self) -> None:
        quant = self.data.get("quant")
        if not isinstance(quant, dict):
            return
        for key in self._PROMOTE_FROM_QUANT:
            # 顶层缺失时才从 quant 提升；顶层已有值（用户配置/设置页写入）优先
            if key not in self.data and key in quant:
                self.data[key] = quant[key]

    def load(self) -> None:
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    user = json.load(f)
                has_all = isinstance(user, dict) and "watch_all_codes" in user
                # 旧配置迁移：只有 display_mode 时映射为三个独立展示模式勾选
                legacy_mode = user.get("display_mode") if isinstance(user, dict) else None
                legacy_modes = (isinstance(user, dict) and legacy_mode is not None
                                and "window_mode" not in user and "float_mode" not in user)
                self._deep_merge(self.data, user)
                if legacy_modes:
                    self.data["window_mode"] = str(legacy_mode) != "float"
                    self.data["float_mode"] = str(legacy_mode) == "float"
                # 旧配置接近不透明的透明度统一提升到 100%，避免首次打开时背后文字透出；
                # 用户刻意设置的低透明度（<0.8）保持不变。
                try:
                    old_op = float(self.data.get("opacity", 1.0))
                    if 0.8 <= old_op < 1.0 and not user.get("opacity_v50", False):
                        self.data["opacity"] = 1.0
                        self.data["opacity_v50"] = True
                except (TypeError, ValueError):
                    pass
                if not has_all:
                    # 旧配置迁移：原 watchlist 即“自选”分组成员
                    self.data["watch_all_codes"] = list(self.data.get("watchlist", []))[:MAX_WATCHLIST]
            except Exception:
                # 配置损坏时用默认值，不阻断启动
                pass
        else:
            self.data["watch_all_codes"] = list(self.data.get("watchlist", []))[:MAX_WATCHLIST]

    @staticmethod
    def _deep_merge(base: dict, override: dict) -> None:
        for k, v in override.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                Config._deep_merge(base[k], v)
            else:
                base[k] = v

    def save(self) -> None:
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any, save: bool = True) -> None:
        self.data[key] = value
        if save:
            self.save()

    # ---- 展示模式（窗口 / 悬浮 / 任务栏可同时勾选） ----
    def window_mode(self) -> bool:
        """窗口模式是否已勾选；旧配置按 display_mode 迁移。"""
        if "window_mode" in self.data:
            return bool(self.data.get("window_mode", False))
        return str(self.data.get("display_mode", "window")) != "float"

    def float_mode(self) -> bool:
        """悬浮模式是否已勾选；旧配置按 display_mode 迁移。"""
        if "float_mode" in self.data:
            return bool(self.data.get("float_mode", False))
        return str(self.data.get("display_mode", "window")) == "float"

    def taskbar_mode(self) -> bool:
        return bool(self.data.get("taskbar_mode", False))

    def set_display_modes(self, window: bool, float_: bool, taskbar: bool) -> None:
        """一次性写入三种展示模式的勾选状态。"""
        self.data["window_mode"] = bool(window)
        self.data["float_mode"] = bool(float_)
        self.data["taskbar_mode"] = bool(taskbar)
        self.data["display_mode"] = "window" if window else ("float" if float_ else "window")
        self.save()

    def display_mode(self) -> str:
        """旧入口兼容：返回优先级模式（窗口模式优先），新逻辑请用三个独立 flag。"""
        if self.window_mode():
            return "window"
        if self.float_mode():
            return "float"
        return "window"

    # ---- 自选股 ----
    def watchlist(self) -> list[str]:
        return list(self.data.get("watchlist", []))[:MAX_WATCHLIST]

    def add_stock(self, code: str, to_all: bool = True) -> tuple[bool, str]:
        """加入全局股票池；to_all=True 时同时加入“自选”分组成员。"""
        code = normalize_code(code)
        if not code:
            return False, "代码格式无效，示例：600519 / sh.000001 / bk.1036 / int_hangseng / gb_aapl"
        wl = self.data.setdefault("watchlist", [])
        all_codes = self.data.setdefault("watch_all_codes", [])
        if code in wl:
            if to_all and code not in all_codes:
                all_codes.append(code)
                self.save()
                return True, code
            return False, "该股票已在自选列表中"
        if len(wl) >= MAX_WATCHLIST:
            return False, f"自选股最多管理 {MAX_WATCHLIST} 只"
        wl.append(code)
        if to_all and code not in all_codes:
            all_codes.append(code)
        self.save()
        return True, code

    def remove_stock(self, code: str) -> None:
        wl = self.data.setdefault("watchlist", [])
        if code in wl:
            wl.remove(code)
        all_codes = self.data.setdefault("watch_all_codes", [])
        if code in all_codes:
            all_codes.remove(code)
        self.data.get("alerts", {}).pop(code, None)
        if code in (self.data.get("pinned", []) or []):
            self.data["pinned"].remove(code)
        if isinstance(self.data.get("favorites"), dict):
            self.data["favorites"].pop(code, None)
        # 分组成员同步清理
        holdings = [c for c in (self.data.get("holdings", []) or []) if c != code]
        self.data["holdings"] = holdings
        groups = self.watch_groups()
        for g in groups["custom"]:
            if isinstance(g, dict):
                g["codes"] = [c for c in (g.get("codes", []) or []) if c != code]
        self.set_watch_groups(groups)
        self.save()

    # ---- 自选分组 ----
    GROUP_ALL = "all"
    GROUP_HOLDING = "holding"

    def watch_groups(self) -> dict:
        raw = self.data.get("watch_groups")
        if not isinstance(raw, dict):
            raw = {}
        active = str(raw.get("active") or self.GROUP_ALL)
        custom = raw.get("custom")
        if not isinstance(custom, list):
            custom = []
        cleaned = []
        for g in custom:
            if not isinstance(g, dict) or not g.get("id"):
                continue
            item = dict(g)
            item["id"] = str(item["id"])
            item["name"] = str(item.get("name") or "未命名分组")
            item["codes"] = [c for c in (item.get("codes") or []) if isinstance(c, str)]
            cleaned.append(item)
        valid = {self.GROUP_ALL, self.GROUP_HOLDING} | {str(x["id"]) for x in cleaned}
        if active not in valid:
            active = self.GROUP_ALL
        return {"active": active, "custom": cleaned}

    def set_watch_groups(self, groups: dict) -> None:
        self.data["watch_groups"] = groups
        self.save()

    def group_ids(self) -> list[str]:
        g = self.watch_groups()
        return [self.GROUP_ALL, self.GROUP_HOLDING] + [str(x["id"]) for x in g["custom"]]

    def group_title(self, gid: str) -> str:
        if gid == self.GROUP_ALL:
            return "自选"
        if gid == self.GROUP_HOLDING:
            return "持仓"
        for g in self.watch_groups()["custom"]:
            if str(g["id"]) == gid:
                return str(g["name"])
        return "未知分组"

    def group_codes(self, gid: str) -> list[str]:
        wl = self.watchlist()
        wl_set = set(wl)
        if gid == self.GROUP_ALL:
            members = set(self.data.get("watch_all_codes", []) or [])
            return [c for c in wl if c in members]
        if gid == self.GROUP_HOLDING:
            return [c for c in (self.data.get("holdings", []) or []) if c in wl_set]
        for g in self.watch_groups()["custom"]:
            if str(g["id"]) == gid:
                return [c for c in (g.get("codes") or []) if c in wl_set]
        return []

    def _in_any_group(self, code: str) -> bool:
        for gid in self.group_ids():
            if code in self.group_codes(gid):
                return True
        return False

    def set_active_group(self, gid: str) -> None:
        g = self.watch_groups()
        if gid not in self.group_ids():
            gid = self.GROUP_ALL
        g["active"] = gid
        self.set_watch_groups(g)

    def add_watch_group(self, name: str) -> tuple[bool, str]:
        name = str(name or "").strip()
        if not name:
            return False, "分组名不能为空"
        g = self.watch_groups()
        if any(str(x.get("name")) == name for x in g["custom"]):
            return False, "分组名已存在"
        gid = "g" + uuid.uuid4().hex[:8]
        g["custom"].append({"id": gid, "name": name, "codes": []})
        self.set_watch_groups(g)
        return True, gid

    def rename_watch_group(self, gid: str, name: str) -> bool:
        name = str(name or "").strip()
        if not name:
            return False
        g = self.watch_groups()
        for item in g["custom"]:
            if str(item["id"]) == gid:
                item["name"] = name
                self.set_watch_groups(g)
                return True
        return False

    def remove_watch_group(self, gid: str) -> bool:
        if gid in (self.GROUP_ALL, self.GROUP_HOLDING):
            return False
        g = self.watch_groups()
        before = len(g["custom"])
        g["custom"] = [x for x in g["custom"] if str(x.get("id")) != gid]
        if len(g["custom"]) == before:
            return False
        if g.get("active") == gid:
            g["active"] = self.GROUP_ALL
        self.set_watch_groups(g)
        return True

    def move_watch_group(self, gid: str, delta: int) -> bool:
        g = self.watch_groups()
        items = g["custom"]
        idx = next((i for i, x in enumerate(items) if str(x.get("id")) == gid), -1)
        target = idx + int(delta or 0)
        if idx < 0 or target < 0 or target >= len(items):
            return False
        items[idx], items[target] = items[target], items[idx]
        self.set_watch_groups(g)
        return True

    def toggle_group_stock(self, gid: str, code: str) -> bool:
        """切换股票在分组中的成员状态（不影响其它分组成员关系）。

        返回切换后是否属于该分组；股票不在全局池时自动纳入池，但不会因此进入“自选”组。
        """
        if not code or gid not in self.group_ids():
            return False
        if code not in self.watchlist():
            ok, _ = self.add_stock(code, to_all=False)
            if not ok:
                return False
        if gid == self.GROUP_ALL:
            all_codes = list(self.data.get("watch_all_codes", []) or [])
            on = code not in all_codes
            self.data["watch_all_codes"] = all_codes + [code] if on else [c for c in all_codes if c != code]
            self.save()
            return on
        if gid == self.GROUP_HOLDING:
            current = list(self.data.get("holdings", []) or [])
            on = code not in current                 # 先判断成员状态，再增删
            self.data["holdings"] = current + [code] if on else [c for c in current if c != code]
            self.save()
            return on
        g = self.watch_groups()
        for item in g["custom"]:
            if str(item.get("id")) == gid:
                codes = list(item.get("codes") or [])
                on = code not in codes
                item["codes"] = codes + [code] if on else [c for c in codes if c != code]
                self.set_watch_groups(g)
                return on
        return False

    def remove_from_group(self, gid: str, code: str) -> bool:
        """仅从当前分组移除股票，不影响其它分组成员关系。

        仅当股票不再属于任何分组（含“自选”/持仓/自定义）时，才从全局股票池移除。
        """
        if not code or gid not in self.group_ids():
            return False
        if gid == self.GROUP_ALL:
            all_codes = [c for c in (self.data.get("watch_all_codes", []) or []) if c != code]
            self.data["watch_all_codes"] = all_codes
            self.save()
        elif gid == self.GROUP_HOLDING:
            self.data["holdings"] = [c for c in (self.data.get("holdings", []) or []) if c != code]
            self.save()
        else:
            g = self.watch_groups()
            for item in g["custom"]:
                if str(item.get("id")) == gid:
                    item["codes"] = [c for c in (item.get("codes") or []) if c != code]
                    break
            self.set_watch_groups(g)
        if not self._in_any_group(code):
            self.remove_stock(code)
        return True

    # 任务栏轮播股票
    # ---- 任务栏滚动股票（最多 10 只，可从窗口模式股票面板右键加入/移除） ----
    def taskbar_stocks(self) -> list[str]:
        raw = self.data.get("taskbar_stocks", []) or []
        wl = set(self.watchlist())
        out = []
        for c in raw:
            if c in wl and c not in out:
                out.append(c)
        return out[:10]

    def toggle_taskbar_stock(self, code: str, on: bool | None = None) -> tuple[bool, str]:
        """加入/移出任务栏滚动股票；加入时自动开启任务栏模式（最多 10 只）。"""
        if not code:
            return False, "股票代码为空"
        codes = list(self.data.get("taskbar_stocks", []) or [])
        if on is None:
            on = code not in codes
        if on:
            if code not in self.watchlist():
                return False, "该股票不在自选股票池中"
            if code in codes:
                return True, code
            if len(codes) >= 10:
                return False, "任务栏最多滚动显示 10 只股票"
            codes.append(code)
            self.data["taskbar_mode"] = True
        else:
            codes = [c for c in codes if c != code]
        self.data["taskbar_stocks"] = codes
        self.save()
        return True, code

    # ---- 置顶 / 收藏 / 列宽 ----
    def pinned(self) -> list[str]:
        raw = self.data.get("pinned", []) or []
        wl = set(self.watchlist())
        return [c for c in raw if c in wl]

    def set_pinned(self, code: str, on: bool) -> None:
        pins = [c for c in (self.data.get("pinned", []) or []) if c in self.watchlist()]
        if on and code not in pins:
            pins.append(code)
        elif not on and code in pins:
            pins.remove(code)
        self.data["pinned"] = pins
        self.save()

    FAVORITE_COLORS = {"orange": "橙色", "blue": "蓝色", "red": "红色"}

    def favorite(self, code: str) -> str:
        fav = self.data.get("favorites", {}) or {}
        color = fav.get(code) if isinstance(fav, dict) else None
        return color if color in self.FAVORITE_COLORS else ""

    def set_favorite(self, code: str, color: str = "") -> None:
        fav = self.data.get("favorites", {})
        if not isinstance(fav, dict):
            fav = {}
        if color in self.FAVORITE_COLORS:
            fav[code] = color
        else:
            fav.pop(code, None)
        self.data["favorites"] = fav
        self.save()

    # ---- 指数 ----
    def max_indices(self) -> int:
        try:
            return max(1, min(20, int(self.data.get("max_indices", 10))))
        except (TypeError, ValueError):
            return 10

    def indices(self) -> list[str]:
        return list(self.data.get("indices", []))[:self.max_indices()]

    def add_index(self, code: str) -> tuple[bool, str]:
        code = normalize_index(code)
        if not code:
            return False, "指数代码格式无效，示例：sh.000688 / 000300 / int_hangseng / hf_GC"
        idxs = self.data.setdefault("indices", [])
        if code in idxs:
            return False, "该指数已存在"
        if len(idxs) >= self.max_indices():
            return False, f"指数最多展示 {self.max_indices()} 个（可在设置中调整）"
        idxs.append(code)
        self.save()
        return True, code

    def remove_index(self, code: str) -> None:
        idxs = self.data.setdefault("indices", [])
        if code in idxs:
            idxs.remove(code)
        self.save()

    # ---- 指数数据源（最多 5 家，按需配置）----
    INDEX_SOURCE_NAMES = {
        "eastmoney": "东方财富", "tencent": "腾讯财经", "tonghuashun": "同花顺",
        "sina": "新浪财经", "xgquant": "小果知识库",
    }

    def index_sources(self) -> list[str]:
        """返回启用且合法的指数数据源（最多 5 家）。"""
        valid = [s for s in self.data.get("index_sources", []) if s in self.INDEX_SOURCE_NAMES]
        return valid[:5]

    def set_index_sources(self, sources: list[str]) -> tuple[bool, str]:
        sources = [s for s in dict.fromkeys(sources) if s in self.INDEX_SOURCE_NAMES]
        if not sources:
            return False, "至少保留 1 个指数数据源"
        if len(sources) > 5:
            return False, "指数数据源最多 5 家"
        self.data["index_sources"] = sources
        self.save()
        return True, ""

    # ---- 预警 ----
    def alert(self, code: str) -> dict:
        cur = self.data.setdefault("alerts", {}).get(code)
        if not isinstance(cur, dict):
            return {"up": None, "down": None, "enabled": True, "algo_alert": True}
        base = {"up": None, "down": None, "enabled": True, "algo_alert": True}
        base.update(cur)
        return base

    def set_alert(self, code: str, up, down, enabled: bool, algo_alert: bool = True) -> None:
        self.data.setdefault("alerts", {})[code] = {
            "up": up, "down": down, "enabled": bool(enabled),
            "algo_alert": bool(algo_alert),
        }
        self.save()


def _index_code_by_name(raw: str) -> str:
    """按中文名称/简称精确匹配 A 股大盘指数（上证指数 / 沪深300 …）。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    for info in INDEX_BY_CODE.values():
        if s == info.name or s == info.short:
            return info.code
    return ""


def normalize_code(raw: str) -> str:
    """把用户输入归一化为自选代码：A股 600519.SH / 大盘 sh.000001 /
    板块 bk.1036 / 全球 int_* / 美股 gb_* / 期货 hf_*。"""
    s = (raw or "").strip().lower().replace(" ", "")
    if not s:
        return ""
    if is_global_code(s) or is_sector_code(s):
        return normalize_global_code(s)
    if "." in s:
        m, c = s.split(".", 1)
        if m in ("sh", "sz") and c.isdigit():
            return m + "." + c
        if c.isdigit() and m in ("sh", "sz"):
            return c + "." + m.upper()
    if s.startswith("sh") and "." not in s and s[2:].isdigit():
        return s[2:] + ".SH"
    if s.startswith("sz") and "." not in s and s[2:].isdigit():
        return s[2:] + ".SZ"
    if s.isdigit() and len(s) == 6:
        if s.startswith(("5", "6", "9")):
            return s + ".SH"
        return s + ".SZ"
    # 纯字母裸代码按美股处理（AAPL -> gb_aapl）；与数字 A 股代码无歧义
    if s.isalpha() and s.isascii():
        return "gb_" + s
    # 中文名称精确匹配：全球/板块 -> A 股大盘指数
    return global_code_by_name(raw) or _index_code_by_name(raw)


def normalize_index(raw: str) -> str:
    """归一化为 sh.000001 形式；板块 bk.1036 / 全球指数 int_* / 期货 hf_* 直接通过。"""
    s = (raw or "").strip().lower().replace(" ", "")
    if not s:
        return ""
    if is_global_code(s) or is_sector_code(s):
        return normalize_global_code(s)
    if "." in s:
        m, c = s.split(".", 1)
        if m in ("sh", "sz") and c.isdigit():
            return m + "." + c
    if s.isdigit() and len(s) == 6:
        return "sh." + s if s.startswith(("000", "5")) else "sz." + s
    # 中文名称精确匹配全球指数 / 板块 / 大盘指数
    return global_code_by_name(raw) or _index_code_by_name(raw)

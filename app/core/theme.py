"""界面主题令牌（纯数据，无 Qt 依赖）：经典红涨绿跌 / 黑白学习模式。

Libra Design 令牌的 Qt 镜像，规范版见 design/tokens.css。
  - 颜色只来自令牌；组件不得出现一次性色值。
  - 间距只用 4px 基数档位：4 / 8 / 12 / 16 / 24 / 32。
  - 圆角只用 RADIUS 令牌；面板无阴影、无渐变。
  - 数字使用等宽字体 + 固定列宽，涨跌只改变颜色，不改变布局。
  - A 股惯例：红涨绿跌（--up #ef5350 / --down #26a69a / --flat #9e9e9e）；
    可切换黑白模式（mono：涨跌同色，避免学习时被颜色暴露）。
"""
from __future__ import annotations

from typing import Dict

THEME_CLASSIC = "classic"
THEME_MONO = "mono"
SCHEME_LABELS = [(THEME_CLASSIC, "经典 · 红涨绿跌"), (THEME_MONO, "黑白 · 学习模式")]

# ---- 间距 / 圆角 / 字号令牌（与 design/tokens.css 对齐） ----
SPACE = {"1": 4, "2": 8, "3": 12, "4": 16, "6": 24, "8": 32}
RADIUS = {"sm": 4, "md": 8, "lg": 12, "xl": 16, "2xl": 20}
FONT_SANS = '"MS Shell Dlg", "Microsoft YaHei UI", "Segoe UI", sans-serif'
FONT_MONO = '"Consolas", "Courier New", monospace'
# 字号令牌（pt）：xs / sm / base / md / lg / xl
FONT_SIZE = {"xs": 9, "sm": 10, "base": 11, "md": 12, "lg": 14, "xl": 18}

# ---- 尺寸令牌（与 design/tokens.css 对齐，集中管理避免魔法值） ----
WATCH_MIN_W = 380
WATCH_MAX_W = 520
WATCH_DEFAULT_W = 460
DETAIL_MIN_W = 420
DETAIL_MAX_W = 680
DETAIL_RATIO = 0.45
HEAT_MIN_W = 240
HEAT_MAX_W = 420
HEAT_DEFAULT_W = 300
HEAT_MIN_H = 200
TILE_MIN_W = 90
TILE_MIN_H = 64
TILE_RATIO = 0.72          # 格子宽高比约 1.39:1（近 4:3 / 3:2），禁止瘦高巨块
TILE_MAX_H = 96
TITLE_H = 44
SPLIT_HIT = 6
CONTROL_H = 36
MODAL_RADIUS = 18

# ---- 基础令牌（Libra 变量） ----
_BASE: Dict[str, Dict[str, str]] = {
    "classic": {
        # ---- 表面层级：背景 → 三级表面 ----
        "background": "#0a0e14",
        "surface_1": "#101620",
        "surface_2": "#151d2a",
        "surface_3": "#1b2535",
        # 兼容别名（组件只读这些令牌，不直接写色值）
        "card": "#101620",
        "popover": "#151d2a",
        "border": "#202836",
        "input": "#0c121b",
        "foreground": "#e8eef6",
        "muted_foreground": "#8b98aa",
        "primary": "#6ea8d8",          # 低饱和强调色（替代高饱和系统蓝）
        "ring": "#6ea8d8",
        "on_primary": "#08111b",       # 强调色/选中胶囊上的深色文字与勾选
        "knob": "#ffffff",             # 开关打开态滑块
        "up": "#ef5350",
        "down": "#26a69a",
        "flat": "#9e9e9e",
        "up_light": "#ff9e96",
        "down_light": "#5fc9bd",
        "down_bg": "rgba(38,166,154,0.10)",
        "up_bg": "rgba(239,83,80,0.10)",
        "warn": "#d6a244",
        "chart_bg": "#0e141d",
        "chart_grid": "#1a2331",
        "avg": "#b99b52",
        "favorite_orange": "#e69a3c",
        "favorite_blue": "#6ea8d8",
        "favorite_red": "#ef6b6b",
        # ---- 边框 / 磨砂玻璃（QSS 专用 rgba 字符串） ----
        "border_rgba": "rgba(255,255,255,0.08)",
        "border_rgba_strong": "rgba(255,255,255,0.14)",
        "divider": "rgba(255,255,255,0.06)",
        "glass": "rgba(21,29,42,0.88)",
        "glass_strong": "rgba(16,22,32,0.92)",
        "glass_border": "rgba(255,255,255,0.10)",
        "glass_highlight": "rgba(255,255,255,0.08)",
        "glass_shadow": "rgba(0,0,0,0.45)",
    },
    "mono": {
        "background": "#0a0b0d",
        "surface_1": "#101114",
        "surface_2": "#15161a",
        "surface_3": "#1b1d22",
        "card": "#101114",
        "popover": "#15161a",
        "border": "#22242a",
        "input": "#0c0d10",
        "foreground": "#dfe2e8",
        "muted_foreground": "#969aa2",
        "primary": "#cfd3da",
        "ring": "#cfd3da",
        "on_primary": "#101114",
        "knob": "#ffffff",
        "up": "#cdd0d6",
        "down": "#cdd0d6",
        "flat": "#8b8f97",
        "up_light": "#e2e5eb",
        "down_light": "#e2e5eb",
        "down_bg": "rgba(205,208,214,0.10)",
        "up_bg": "rgba(205,208,214,0.10)",
        "warn": "#b9bcc2",
        "chart_bg": "#0e0f12",
        "chart_grid": "#1c1e23",
        "avg": "#8c9098",
        "favorite_orange": "#d4d7dc",
        "favorite_blue": "#d4d7dc",
        "favorite_red": "#d4d7dc",
        "border_rgba": "rgba(255,255,255,0.08)",
        "border_rgba_strong": "rgba(255,255,255,0.14)",
        "divider": "rgba(255,255,255,0.06)",
        "glass": "rgba(21,22,26,0.90)",
        "glass_strong": "rgba(16,17,20,0.93)",
        "glass_border": "rgba(255,255,255,0.10)",
        "glass_highlight": "rgba(255,255,255,0.08)",
        "glass_shadow": "rgba(0,0,0,0.45)",
    },
}

def _rgb(hex_color: str):
    s = str(hex_color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return (0, 0, 0)
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return (0, 0, 0)


def mix_hex(color_a: str, color_b: str, ratio: float) -> str:
    """按比例混合两个令牌色：ratio=0 取 a，ratio=1 取 b。派生色仍源自令牌。"""
    ra, ga, ba = _rgb(color_a)
    rb, gb, bb = _rgb(color_b)
    r = max(0.0, min(1.0, float(ratio)))
    return "#%02x%02x%02x" % (
        int(round(ra + (rb - ra) * r)),
        int(round(ga + (gb - ga) * r)),
        int(round(ba + (bb - ba) * r)),
    )


def _derive(base: Dict[str, str]) -> Dict[str, str]:
    """由基础令牌派生语义色，保证全套界面只有一套令牌来源。"""
    t = dict(base)
    bg, s1, s2, s3 = base["background"], base["surface_1"], base["surface_2"], base["surface_3"]
    fg, primary = base["foreground"], base["primary"]
    border, muted_fg = base["border"], base["muted_foreground"]
    t.update({
        "bg": bg,
        "panel": s1,
        "panel_alt": s2,
        "header": bg,
        "title_bg": bg,
        "raised": s2,
        "hover": s2,
        "card_raised": s2,
        "card_hover": mix_hex(s1, fg, 0.05),
        # 选中态：中性表面色差 + 左侧 2px accent 条（禁止整行蓝底）
        "selected": mix_hex(s2, fg, 0.04),
        "row_alt": mix_hex(s1, fg, 0.018),
        "input_bg": base["input"],
        "border_strong": mix_hex(border, fg, 0.14),
        "text": fg,
        "text_dim": muted_fg,
        "muted": mix_hex(muted_fg, bg, 0.30),
        "accent": primary,
        "accent_hover": mix_hex(primary, fg, 0.18),
        "accent_soft": mix_hex(s2, primary, 0.20),
        "up_soft": mix_hex(s2, base["up"], 0.20),
        "down_soft": mix_hex(s2, base["down"], 0.20),
        "neutral_soft": mix_hex(s1, fg, 0.05),
        "danger_hover": mix_hex(s2, base["up"], 0.24),
        "scroll_thumb": mix_hex(border, fg, 0.15),
        "popover_card": base["popover"],
        "error": base["up"],
        "mark_buy": base["up"],
        "mark_sell": base["down"],
        "win": base["up_light"],
        "loss": base["down_light"],
        "neutral": muted_fg,
    })
    for k in ("favorite_orange", "favorite_blue", "favorite_red"):
        t["fav_" + k.split("_", 1)[1]] = base[k]
    return t

_CACHE: Dict[str, Dict[str, str]] = {}
_active_scheme = THEME_CLASSIC


def normalize_scheme(name) -> str:
    return THEME_MONO if str(name).strip().lower() in ("mono", "bw", "blackwhite", "black_white") else THEME_CLASSIC


def set_scheme(name) -> str:
    global _active_scheme
    _active_scheme = normalize_scheme(name)
    return _active_scheme


def get_scheme() -> str:
    return _active_scheme


def tokens(scheme: str | None = None) -> Dict[str, str]:
    """返回当前（或指定）配色令牌字典。"""
    key = normalize_scheme(scheme) if scheme else _active_scheme
    if key not in _CACHE:
        _CACHE[key] = _derive(_BASE[key])
    return _CACHE[key]


def quote_color(change_pct: float, scheme: str | None = None) -> str:
    """按涨跌返回令牌颜色：涨 --up / 跌 --down / 平 --flat；黑白模式涨跌同色。"""
    t = tokens(scheme)
    try:
        v = float(change_pct or 0.0)
    except (TypeError, ValueError):
        v = 0.0
    if v > 0:
        return t["up"]
    if v < 0:
        return t["down"]
    return t["flat"]


def apply_scheme_from_config(config) -> str:
    """从 Config 读取 color_scheme 并激活，返回实际生效方案名。"""
    return set_scheme(config.get("color_scheme", THEME_CLASSIC) if config else THEME_CLASSIC)

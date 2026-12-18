"""代码格式转换工具：统一内部格式与各数据源格式。

内部格式：个股 600519.SH / 000858.SZ；指数 sh.000001 / sz.399001
各源格式：
  腾讯: sh600519 / sz000858 / sh000001
  新浪: sh600519 / sz000858 / sh000001
  同花顺: hs_600519
"""
from __future__ import annotations


def market_of(code: str) -> tuple[str, str]:
    """返回 (纯数字代码, 市场 sh/sz)。"""
    c = (code or "").strip().upper()
    if "." in c:
        left, right = c.split(".", 1)
        # 指数格式 sh.000001（市场在前）
        if left in ("SH", "SS"):
            return right, "sh"
        if left == "SZ":
            return right, "sz"
        # 个股格式 600519.SH（市场在后）
        return left, ("sh" if right in ("SH", "SS") else "sz")
    if c.startswith("SH"):
        return c[2:], "sh"
    if c.startswith("SZ"):
        return c[2:], "sz"
    # 纯数字：6/5/9 开头为沪市
    return c, ("sh" if c[:1] in "569" else "sz")


def to_tx(code: str) -> str:
    """腾讯/新浪格式：sh600519。"""
    num, mkt = market_of(code)
    return mkt + num


def to_ths(code: str) -> str:
    """同花顺格式：hs_600519。"""
    num, _ = market_of(code)
    return "hs_" + num


def guess_decimals(price: float) -> int:
    """根据价格量级推断小数位（指数2位，个股2位）。"""
    return 2

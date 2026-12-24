"""全球标的（美股 / 全球指数 / 期货）端到端验证。

覆盖：
  1. 代码归一化（裸代码 / 中文名 / 带前缀 / hf_ 大写后缀）
  2. 实时行情解析字段正确性（涨跌幅/涨跌额/昨收自洽）
  3. failover 混合路由（A股走原链路、全球走新浪）
  4. 面板 AddSymbolDialog 的 search_all 可检索全球标的
  5. 配置持久化（add_stock / add_index 接受全球代码）

运行：python tools/verify_global_symbols.py
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import Config, normalize_code, normalize_index  # noqa: E402
from app.core.global_symbols import is_global_code  # noqa: E402
from app.core.indices import index_name  # noqa: E402
from app.core.search import search_all  # noqa: E402
from app.data.failover import FailoverProvider  # noqa: E402
from app.data.global_quote import fetch_global_quotes  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, label: str) -> None:
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        FAILS.append(label)


def main() -> int:
    print("== 1. 归一化 ==")
    check(normalize_code("aapl") == "gb_aapl", "裸代码 aapl -> gb_aapl")
    check(normalize_code("AAPL") == "gb_aapl", "大写 AAPL -> gb_aapl")
    check(normalize_code("苹果") == "gb_aapl", "中文名 苹果 -> gb_aapl")
    check(normalize_index("恒生指数") == "int_hangseng", "中文名 恒生指数 -> int_hangseng")
    check(normalize_index("纽约黄金") == "hf_GC", "中文名 纽约黄金 -> hf_GC（后缀大写）")
    check(normalize_index("hf_gc") == "hf_GC", "hf_gc -> hf_GC（新浪大小写敏感）")
    check(normalize_code("600519") == "600519.SH", "A股代码不受影响")
    check(is_global_code("gb_aapl") and not is_global_code("600519.SH"), "前缀识别")
    check(index_name("int_hangseng") == "恒生指数", "指数栏显示全球名称")

    print("== 2. 实时行情解析 ==")
    quotes = fetch_global_quotes(["gb_aapl", "gb_nvda", "int_hangseng", "hf_GC", "hf_CL"])
    for code in ("gb_aapl", "gb_nvda", "int_hangseng", "hf_GC", "hf_CL"):
        q = quotes.get(code)
        check(q is not None and q.status == "ok" and q.price > 0,
              f"{code} 行情 ok（{q.name if q else '-'} {q.price if q else '-'} {q.change_pct if q else '-'}%）")
    aapl = quotes.get("gb_aapl")
    if aapl and aapl.status == "ok":
        calc = round((aapl.price / aapl.prev_close - 1) * 100, 1) if aapl.prev_close else -999
        check(abs(calc - round(aapl.change_pct, 1)) <= 0.15,
              f"gb_aapl 涨跌幅自洽（源 {aapl.change_pct}% vs 反推 {calc}%）")
        check(abs((aapl.price - aapl.prev_close) - aapl.change) < 0.05,
              "gb_aapl 涨跌额与昨收自洽")

    print("== 3. failover 混合路由 ==")
    cfg = Config()
    provider = FailoverProvider(cfg)
    qs = provider.fetch_quotes(["600519.SH", "gb_aapl"])
    check(qs.get("600519.SH", None) is not None and qs["600519.SH"].status == "ok",
          "A股自选经原链路返回")
    check(qs.get("gb_aapl", None) is not None and qs["gb_aapl"].status == "ok",
          "美股经新浪通道返回")
    iq = provider.fetch_indices(["sh.000001", "int_hangseng", "hf_GC", "gb_$sox"])
    for code in ("sh.000001", "int_hangseng", "hf_GC", "gb_$sox"):
        check(iq.get(code) is not None and iq[code].status == "ok",
              f"指数栏 {code}（{iq[code].name if iq.get(code) else '-'}）返回 ok")

    print("== 4. 检索 ==")
    for kw, want in (("苹果", "gb_aapl"), ("恒生", "int_hangseng"),
                     ("黄金", "hf_GC"), ("AAPL", "gb_aapl"), ("$ndx", "gb_$ndx")):
        codes = [r.code for r in search_all(kw, limit=12)]
        check(want in codes, f"检索 {kw} 命中 {want}")

    print("== 5. 配置持久化 ==")
    tmp = tempfile.mktemp(suffix=".json")
    try:
        c = Config(tmp)
        ok1, _ = c.add_stock("gb_aapl")
        ok2, _ = c.add_index("int_hangseng")
        ok3, _ = c.add_index("hf_GC")
        check(ok1 and ok2 and ok3, "add_stock/add_index 接受全球代码")
        c2 = Config(tmp)
        check("gb_aapl" in c2.watchlist() and "int_hangseng" in c2.indices()
              and "hf_GC" in c2.indices(), "重启后配置仍在")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

    print()
    if FAILS:
        print(f"FAILED {len(FAILS)} 项：")
        for f in FAILS:
            print("  -", f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

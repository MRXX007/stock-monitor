"""中文关键词检索：按股票/指数名称、简称或代码检索，结果区分类型。

策略：
  1. 本地指数目录优先（离线可用，覆盖常见宽基/行业指数）。
  2. 在线东方财富搜索兜底（覆盖全部 A 股 / ETF / 更多指数）。
  3. 结果去重，标注类型：指数 / 股票 / ETF。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.core.global_symbols import GLOBAL_SYMBOL_CATALOG
from app.core.indices import search_indices
from app.data.eastmoney import EastmoneyProvider


@dataclass
class SearchResult:
    code: str
    name: str
    type: str          # 指数 / 股票 / ETF


def search_all(keyword: str, limit: int = 12) -> list[SearchResult]:
    kw = (keyword or "").strip()
    if not kw:
        return []
    results: list[SearchResult] = []
    seen_code: set[str] = set()
    seen_name_type: set[tuple[str, str]] = set()

    # 1) 本地指数目录
    for info in search_indices(kw)[:limit]:
        if info.code not in seen_code:
            results.append(SearchResult(info.code, info.name, "指数"))
            seen_code.add(info.code)
            seen_name_type.add((info.name, "指数"))

    # 2) 本地全球标的目录（美股 / 全球指数 / 期货）：美股个股归股票，其余归指数
    kwl = kw.lower()
    for sym in GLOBAL_SYMBOL_CATALOG:
        skw = sym.code.lower()
        if (kwl in sym.name.lower() or kwl in skw
                or kwl in skw.split("_", 1)[-1] or sym.name.lower() in kwl):
            typ = "股票" if sym.market == "美股" else "指数"
            if sym.code in seen_code or (sym.name, typ) in seen_name_type:
                continue
            results.append(SearchResult(sym.code, sym.name, typ))
            seen_code.add(sym.code)
            seen_name_type.add((sym.name, typ))

    # 3) 在线搜索
    try:
        for item in EastmoneyProvider().search(kw, limit=limit):
            code, name, typ = item["code"], item["name"], item["type"]
            if typ == "板块":
                typ = "指数"
            # 名称含明确指数关键词的，强制归类为指数（修正在线类型误判）
            if any(k in name for k in ("指数", "沪深300", "中证500", "中证1000", "上证50", "科创50", "创业板指")) \
                    and typ == "股票":
                typ = "指数"
            # 按代码或（名称+类型）去重
            if code in seen_code or (name, typ) in seen_name_type:
                continue
            results.append(SearchResult(code, name, typ))
            seen_code.add(code)
            seen_name_type.add((name, typ))
    except Exception:
        pass

    # 类型优先级：指数 > 股票 > ETF；同类按名称长度短者优先
    order = {"指数": 0, "股票": 1, "ETF": 2}
    results.sort(key=lambda r: (order.get(r.type, 9), len(r.name)))
    return results[:limit]

"""指数目录：宽基指数 + 主要行业/主题指数（代码 + 名称 + 简称）。

代码采用内部统一格式 sh.xxxxxx / sz.xxxxxx，各数据源在 provider 层自行转换。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.core.global_symbols import global_name as _global_name


@dataclass(frozen=True)
class IndexInfo:
    code: str
    name: str
    short: str
    category: str = "宽基"


# 常见指数目录（覆盖宽基 + 主要行业/主题）
INDEX_CATALOG: list[IndexInfo] = [
    # ---- 宽基指数 ----
    IndexInfo("sh.000001", "上证指数", "上证", "宽基"),
    IndexInfo("sz.399001", "深证成指", "深成指", "宽基"),
    IndexInfo("sz.399006", "创业板指", "创业板", "宽基"),
    IndexInfo("sh.000688", "科创50", "科创50", "宽基"),
    IndexInfo("sh.000300", "沪深300", "沪深300", "宽基"),
    IndexInfo("sh.000905", "中证500", "中证500", "宽基"),
    IndexInfo("sh.000016", "上证50", "上证50", "宽基"),
    IndexInfo("sh.000852", "中证1000", "中证1000", "宽基"),
    IndexInfo("sz.399005", "中小100", "中小100", "宽基"),
    IndexInfo("sh.000010", "上证180", "上证180", "宽基"),
    IndexInfo("sh.000009", "上证380", "上证380", "宽基"),
    IndexInfo("sh.000906", "中证800", "中证800", "宽基"),
    # ---- 行业 / 主题指数 ----
    IndexInfo("sz.399975", "证券公司", "券商", "行业"),
    IndexInfo("sz.399986", "中证银行", "银行", "行业"),
    IndexInfo("sz.399989", "中证医疗", "医疗", "行业"),
    IndexInfo("sz.399997", "中证白酒", "白酒", "行业"),
    IndexInfo("sz.399998", "中证煤炭", "煤炭", "行业"),
    IndexInfo("sz.399808", "中证新能", "新能源", "行业"),
    IndexInfo("sz.399811", "中证军工", "军工", "行业"),
    IndexInfo("sh.000827", "中证环保", "环保", "行业"),
    IndexInfo("sh.000819", "有色金属", "有色", "行业"),
    IndexInfo("sh.000928", "中证能源", "能源", "行业"),
    IndexInfo("sh.000932", "中证消费", "消费", "行业"),
    IndexInfo("sh.000933", "中证医药", "医药", "行业"),
    IndexInfo("sh.000934", "中证金融", "金融", "行业"),
    IndexInfo("sh.000935", "中证信息", "信息", "行业"),
    IndexInfo("sz.399441", "生物医药", "生物医药", "行业"),
    IndexInfo("sz.399417", "国证新能源车", "新能源车", "行业"),
]

INDEX_BY_CODE: dict[str, IndexInfo] = {i.code: i for i in INDEX_CATALOG}


def index_name(code: str) -> str:
    """取指数显示名称：A股指数目录 -> 全球标的目录 -> 代码本身。"""
    info = INDEX_BY_CODE.get(code)
    if info:
        return info.name
    gname = _global_name(code)
    return gname if gname else code


def search_indices(keyword: str) -> list[IndexInfo]:
    """按名称/简称/代码检索指数。"""
    kw = (keyword or "").strip().lower()
    if not kw:
        return []
    out = []
    for info in INDEX_CATALOG:
        if (kw in info.name.lower() or kw in info.short.lower()
                or kw in info.code.lower() or kw in info.code.split(".")[-1]):
            out.append(info)
    return out

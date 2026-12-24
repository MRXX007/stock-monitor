"""全球标的与板块指数统一目录（美股个股 / 环球指数 / 期货 / 板块指数）。

代码格式沿用新浪行情口径：
  gb_美股代码（小写，如 gb_aapl；指数例外 gb_$sox / gb_$ndx）
  int_全球指数（小写，如 int_hangseng；新浪不可用时回退东财 100.<CODE>）
  hf_期货（后缀必须大写，如 hf_GC —— 新浪对 hf_gc 返回空串）
  bk.XXXX 东财板块指数（如 bk.1036 半导体；走东财板块列表接口）
  pt.XXXX 腾讯板块指数（如 pt.01801080 电子；东财限流时的行业板块兜底）
  zs.XXXX 中证/国证指数（如 zs.H30184 半导体；东财 secid=2.XXXX）

本模块只依赖标准库，供 config / search / 面板 / 对话框共用，避免重复目录与循环导入。
"""
from __future__ import annotations

from dataclasses import dataclass

GLOBAL_PREFIXES = ("gb_", "int_", "hf_")
SECTOR_PREFIX = "bk."
CS_INDEX_PREFIX = "zs."       # 中证/国证指数（东财 secid=2.XXXX）
TX_SECTOR_PREFIX = "pt."      # 腾讯行业/概念板块指数

# 环球指数 -> 东方财富 100.<CODE> 映射（新浪仅覆盖部分指数，其余由东财补齐）
INT_TO_EM = {
    "int_dji": "100.DJIA",
    "int_nasdaq": "100.NDX",
    "int_sp500": "100.SPX",
    "int_ftse": "100.FTSE",
    "int_dax": "100.GDAXI",
    "int_fchi": "100.FCHI",
    "int_nikkei": "100.N225",
    "int_hangseng": "100.HSI",
    "int_hscei": "100.HSCEI",
    "int_kospi": "100.KS11",
    "int_as51": "100.AS51",
    "int_sensex": "100.SENSEX",
    "int_bvsp": "100.BVSP",
    "int_rts": "100.RTS",
    "int_sti": "100.STI",
    "int_twii": "100.TWII",
    "int_ibex": "100.IBEX",
    "int_aex": "100.AEX",
    "int_set": "100.SET",
    "int_vnindex": "100.VNINDEX",
}
EM_TO_INT = {v.split(".", 1)[1].upper(): k for k, v in INT_TO_EM.items()}

# 环球指数 -> 腾讯 qt.gtimg.cn 代码（东财不可达时的兜底，覆盖主要指数）
INT_TO_TX = {
    "int_dji": "usDJI",
    "int_nasdaq": "usIXIC",
    "int_sp500": "usINX",
    "int_hangseng": "hkHSI",
    "int_hscei": "hkHSCEI",
    "gb_$ndx": "usNDX",
}
TX_TO_INT = {v: k for k, v in INT_TO_TX.items()}


@dataclass(frozen=True)
class GlobalSymbol:
    code: str
    name: str
    market: str          # 美股 / 指数 / 期货 / 板块


# 全局标的目录：美股个股 + 环球指数 + 期货 + 常用板块指数
GLOBAL_SYMBOL_CATALOG: tuple[GlobalSymbol, ...] = (
    # ---- 美股个股 ----
    GlobalSymbol("gb_aapl", "苹果", "美股"),
    GlobalSymbol("gb_nvda", "英伟达", "美股"),
    GlobalSymbol("gb_msft", "微软", "美股"),
    GlobalSymbol("gb_tsla", "特斯拉", "美股"),
    GlobalSymbol("gb_amzn", "亚马逊", "美股"),
    GlobalSymbol("gb_goog", "谷歌", "美股"),
    GlobalSymbol("gb_meta", "Meta", "美股"),
    GlobalSymbol("gb_amd", "AMD", "美股"),
    GlobalSymbol("gb_tsm", "台积电", "美股"),
    GlobalSymbol("gb_avgo", "博通", "美股"),
    # ---- 环球各国指数（新浪 + 东财 100.* 双源）----
    GlobalSymbol("int_dji", "道琼斯", "指数"),
    GlobalSymbol("int_nasdaq", "纳斯达克", "指数"),
    GlobalSymbol("int_sp500", "标普500", "指数"),
    GlobalSymbol("int_ftse", "英国富时100", "指数"),
    GlobalSymbol("int_dax", "德国DAX30", "指数"),
    GlobalSymbol("int_fchi", "法国CAC40", "指数"),
    GlobalSymbol("int_nikkei", "日经225", "指数"),
    GlobalSymbol("int_hangseng", "恒生指数", "指数"),
    GlobalSymbol("int_hscei", "国企指数", "指数"),
    GlobalSymbol("int_kospi", "韩国KOSPI", "指数"),
    GlobalSymbol("int_as51", "澳大利亚标普200", "指数"),
    GlobalSymbol("int_sensex", "印度孟买SENSEX", "指数"),
    GlobalSymbol("int_bvsp", "巴西BOVESPA", "指数"),
    GlobalSymbol("int_rts", "俄罗斯RTS", "指数"),
    GlobalSymbol("int_sti", "新加坡海峡时报", "指数"),
    GlobalSymbol("int_twii", "中国台湾加权", "指数"),
    GlobalSymbol("int_ibex", "西班牙IBEX35", "指数"),
    GlobalSymbol("int_aex", "荷兰AEX", "指数"),
    GlobalSymbol("int_set", "泰国SET", "指数"),
    GlobalSymbol("int_vnindex", "越南胡志明", "指数"),
    GlobalSymbol("gb_$sox", "费城半导体", "指数"),
    GlobalSymbol("gb_$ndx", "纳斯达克100", "指数"),
    # ---- 期货 ----
    GlobalSymbol("hf_CL", "纽约原油", "期货"),
    GlobalSymbol("hf_GC", "纽约黄金", "期货"),
    GlobalSymbol("hf_SI", "纽约白银", "期货"),
    GlobalSymbol("hf_NG", "天然气", "期货"),
    GlobalSymbol("hf_ES", "标普500期货", "期货"),
    GlobalSymbol("hf_NQ", "纳指期货", "期货"),
    GlobalSymbol("hf_YM", "道指期货", "期货"),
    GlobalSymbol("hf_HG", "铜期货", "期货"),
    # ---- 常用板块指数（东财 BK 代码，输入全量板块由在线检索覆盖）----
    GlobalSymbol("bk.1036", "半导体", "板块"),
    GlobalSymbol("bk.0447", "互联网服务", "板块"),
    GlobalSymbol("bk.1127", "AI芯片", "板块"),
    GlobalSymbol("bk.0877", "PCB", "板块"),
    GlobalSymbol("bk.0977", "碳化硅", "板块"),
    GlobalSymbol("bk.0706", "脑机接口", "板块"),
    GlobalSymbol("bk.1326", "半导体设备", "板块"),
    GlobalSymbol("bk.0732", "贵金属", "板块"),
    GlobalSymbol("bk.1305", "燃料电池", "板块"),
    GlobalSymbol("bk.1262", "乘用车", "板块"),
    GlobalSymbol("bk.1042", "医药商业", "板块"),
    GlobalSymbol("bk.1164", "AIPC", "板块"),
    GlobalSymbol("bk.1023", "培育钻石", "板块"),
    GlobalSymbol("bk.0883", "数字货币", "板块"),
    GlobalSymbol("bk.0969", "汽车芯片", "板块"),
    # ---- 腾讯申万一级行业板块（东财限流时可用）----
    GlobalSymbol("pt.01801120", "食品饮料", "板块"),
    GlobalSymbol("pt.01801110", "家用电器", "板块"),
    GlobalSymbol("pt.01801150", "医药生物", "板块"),
    GlobalSymbol("pt.01801730", "电力设备", "板块"),
    GlobalSymbol("pt.01801080", "电子", "板块"),
    GlobalSymbol("pt.01801050", "有色金属", "板块"),
    GlobalSymbol("pt.01801880", "汽车", "板块"),
    GlobalSymbol("pt.01801780", "银行", "板块"),
    GlobalSymbol("pt.01801770", "通信", "板块"),
    GlobalSymbol("pt.01801750", "计算机", "板块"),
    GlobalSymbol("pt.01801740", "国防军工", "板块"),
    GlobalSymbol("pt.01801760", "传媒", "板块"),
    GlobalSymbol("pt.01801950", "煤炭", "板块"),
    GlobalSymbol("pt.01801180", "房地产", "板块"),
    GlobalSymbol("pt.01801790", "非银金融", "板块"),
)

# 兼容旧结构：[(code, name, market), ...]
GLOBAL_SYMBOL_TUPLES = [(s.code, s.name, s.market) for s in GLOBAL_SYMBOL_CATALOG]
GLOBAL_SYMBOL_BY_CODE = {s.code: (s.name, s.market) for s in GLOBAL_SYMBOL_CATALOG}

# 按市场分组的快捷选择列表（对话框用）
GLOBAL_STOCKS = tuple(s for s in GLOBAL_SYMBOL_CATALOG if s.market == "美股")
GLOBAL_INDICES = tuple(s for s in GLOBAL_SYMBOL_CATALOG if s.market == "指数")
GLOBAL_FUTURES = tuple(s for s in GLOBAL_SYMBOL_CATALOG if s.market == "期货")
GLOBAL_SECTOR_INDICES = tuple(s for s in GLOBAL_SYMBOL_CATALOG if s.market == "板块")


def is_global_code(code: str) -> bool:
    """是否为新浪全球标的代码（gb_ / int_ / hf_ 前缀）。"""
    return str(code or "").strip().lower().startswith(GLOBAL_PREFIXES)


def is_sector_code(code: str) -> bool:
    """是否为板块指数代码（东财 bk.XXXX / 中证 zs.XXXX）。"""
    s = str(code or "").strip().lower()
    if s.startswith((SECTOR_PREFIX, CS_INDEX_PREFIX, TX_SECTOR_PREFIX)):
        return s[3:].isalnum()
    return (s.startswith("bk") or s.startswith("pt")) and s[2:].isalnum()


def is_index_like_code(code: str) -> bool:
    """是否为指数类代码（板块 / 大盘 / 环球指数），用于跳过个股日K计算等。"""
    s = str(code or "").strip().lower()
    if is_sector_code(s) or is_global_code(s):
        return True
    return ("." in s and s.split(".", 1)[0] in ("sh", "sz")
            and s.split(".", 1)[1].isdigit())


def global_name(code: str) -> str:
    """取全球标的/板块显示名称；未收录返回空串。"""
    return GLOBAL_SYMBOL_BY_CODE.get(str(code or "").strip(), ("", ""))[0]


def global_code_by_name(name: str) -> str:
    """按中文名称（含“纽约”简称）精确匹配代码；未命中返回空串。"""
    s = str(name or "").strip()
    if not s:
        return ""
    for sym in GLOBAL_SYMBOL_CATALOG:
        if s == sym.name or s == sym.name.replace("纽约", ""):
            return sym.code
    return ""


def normalize_global_code(raw: str) -> str:
    """把用户输入归一化为新浪全球代码；非全球代码返回空串。

    规则：
      - 已带前缀：gb_/int_ 后缀转小写，hf_ 后缀必须大写（新浪大小写敏感）。
      - 裸代码：aapl/AAPL -> gb_aapl；$sox -> gb_$sox；GC -> hf_GC；
        hangseng / gdaxi / fchi -> int_*；BK1036 / bk.1036 -> bk.1036。
      - 中文名称：按目录精确匹配（苹果 / 恒生指数 / 半导体 …）。
    """
    s = str(raw or "").strip().lower().replace(" ", "")
    if not s:
        return ""
    for sym in GLOBAL_SYMBOL_CATALOG:
        if s == sym.name.lower() or s == sym.name.replace("纽约", "").lower():
            return sym.code
    if s.startswith("gb_"):
        return "gb_" + s[3:]
    if s.startswith("int_"):
        return "int_" + s[4:]
    if s.startswith("hf_"):
        return "hf_" + s[3:].upper()
    if s.startswith("pt."):
        return TX_SECTOR_PREFIX + s[3:]
    if s.startswith("pt") and s[2:].isalnum():
        return TX_SECTOR_PREFIX + s[2:]
    if s.startswith("zs."):
        return CS_INDEX_PREFIX + s[3:]
    if s.startswith("bk."):
        return SECTOR_PREFIX + s[3:]
    if s.startswith("bk") and s[2:].isalnum():
        return SECTOR_PREFIX + s[2:]
    if s.startswith("$"):
        return "gb_" + s
    if s in ("cl", "gc", "si", "ng", "es", "nq", "ym", "hg"):
        return "hf_" + s.upper()
    int_aliases = {
        "dji", "nasdaq", "sp500", "ftse", "dax", "gdaxi", "fchi", "nikkei",
        "hangseng", "hscei", "kospi", "as51", "sensex", "bvsp", "rts",
        "sti", "twii", "ibex", "aex", "set", "vnindex",
    }
    if s in int_aliases:
        return "int_" + s
    if s.replace(".", "").replace("-", "").isalnum():
        return "gb_" + s
    return ""


def search_global(keyword: str, market: str = "", limit: int = 30) -> list[GlobalSymbol]:
    """按名称 / 代码检索全球标的与板块指数。market 为空表示不限。"""
    kw = str(keyword or "").strip().lower()
    if not kw:
        return []
    out: list[GlobalSymbol] = []
    for sym in GLOBAL_SYMBOL_CATALOG:
        if market and sym.market != market:
            continue
        name = sym.name.lower()
        code = sym.code.lower()
        plain = code.split("_", 1)[-1].split(".", 1)[-1]
        if (kw in name or kw in code or kw in plain
                or name.replace("纽约", "") in kw or (len(plain) >= 3 and plain in kw)):
            out.append(sym)
    return out[:max(1, int(limit))]

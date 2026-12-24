"""市场板块行情抓取（东方财富行业/概念板块涨幅榜，按涨跌幅降序）。

接口：https://push2.eastmoney.com/api/qt/clist/get
  fs=m:90 t:2 f:!50（行业板块） / m:90 t:3 f:!50（概念板块）
  fields: f12代码 f14名称 f3涨跌幅 f62主力净流入 f128领涨股 f136领涨股涨跌幅
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import List

from app.core.global_symbols import GLOBAL_SYMBOL_BY_CODE

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TIMEOUT = 6


@dataclass
class SectorItem:
    code: str
    name: str
    pct: float
    leader: str = ""
    leader_pct: float = 0.0
    main_inflow: float = 0.0


# ---- A股概念板块过滤：仅保留「行业细分领域」，剔除地域/事件/风格/持仓/个股概念 ----
# 判定顺序：先黑名单（明确非行业概念），再白名单（命中行业细分关键词才保留）。
# 说明：概念板块目录里混入大量「昨日涨停/社保重仓/海南自贸区/特斯拉概念」等非行业项，
# 热力图的「概念」档只应展示可在行业内横向比较的细分领域（半导体/光伏/减速器等）。
_CONCEPT_EXCLUDE = (
    # 市场行为 / 涨跌停
    "昨日", "涨停", "跌停", "连板", "炸板", "强势股", "超跌", "反弹",
    # 股东 / 持仓 / 资金
    "持股", "重仓", "持仓", "机构", "基金", "社保", "证金", "汇金", "QFII",
    "陆股通", "沪股通", "深股通", "北向", "融资融券", "转融", "龙虎榜",
    # 指数成分 / 市场板块 / 交易制度
    "富时", "罗素", "MSCI", "标普", "道琼斯", "纳斯达克", "上证", "深证", "中证",
    "科创板", "创业板", "北交所", "新股", "次新股", "破净", "破发", "注册制",
    "做市", "同股不同权", "GDR", "CDR", "可转债", "含可转债", "BDI",
    # 风格 / 因子
    "周期股", "高股息", "低估值", "市盈率", "白马", "蓝筹", "绩优", "成长股",
    "价值股", "ST股", "微盘", "大盘股", "小盘股", "出海", "中概股",
    # 政策 / 事件 / 资本运作
    "国企改革", "央企改革", "混改", "举牌", "重组", "并购", "借壳", "股权转让",
    "回购", "增持", "减持", "送转", "高送转", "除权", "除息", "分红", "同股",
    # 地域 / 自贸
    "自贸", "雄安", "京津冀", "长三角", "粤港澳", "一带一路", "东北振兴",
    "西部大开发", "中部崛起", "海南", "新疆", "西藏", "上海本地", "深圳本地",
    # 个股 / 公司概念（非行业细分）
    "特斯拉", "苹果概念", "华为", "小米", "比亚迪", "宁德时代", "小鹏", "蔚来",
    "京东", "阿里", "腾讯", "字节", "英伟达", "谷歌", "微软", "博通", "智元",
    "中船系", "中字头", "篮球", "足球", "园林",
)

# 行业细分领域关键词（命中任一即视为行业概念，须先通过黑名单）
_CONCEPT_INDUSTRY = (
    # 半导体 / 电子元件
    "半导体", "芯片", "集成电路", "光刻", "晶圆", "封测", "存储", "硅片", "碳化硅",
    "氮化镓", "第三代半导体", "PCB", "覆铜板", "MLCC", "被动元件", "电子元件",
    "消费电子", "折叠屏", "柔性屏", "OLED", "MiniLED", "LED", "面板", "光学",
    "光电子", "摄像头", "传感器", "元器件", "超硬材料", "金刚石", "大硅片",
    # 新能源 / 电力设备
    "光伏", "太阳能", "硅料", "电池片", "组件", "逆变器", "风电", "风能", "储能",
    "锂电池", "固态电池", "钠离子", "磷酸铁锂", "刀片电池", "麒麟电池", "盐湖提锂",
    "锂矿", "锂价", "钴", "镍", "稀土永磁", "燃料电池", "氢能", "充电桩", "特高压",
    "智能电网", "电力", "核电", "核能", "水电", "火电", "绿色电力", "绿电",
    "POE胶膜", "碳纳米", "石墨", "负极", "正极", "电解液", "隔膜", "锂电",
    # 汽车
    "汽车", "整车", "新能源车", "智能汽车", "无人驾驶", "自动驾驶", "车联网",
    "轮毂电机", "轮边电机", "减速器", "线控底盘", "热管理", "一体化压铸", "轮胎",
    "重卡", "两轮车", "汽车检测", "汽车压铸", "空心杯电机", "汽车零部件",
    # 医药生物
    "创新药", "仿制药", "生物制品", "疫苗", "医疗器械", "医疗", "CRO", "CXO",
    "CDMO", "中药", "原料药", "化学制药", "医药商业", "减肥药", "单抗", "肝素",
    "青蒿素", "基因测序", "细胞治疗", "干细胞", "肿瘤治疗", "体外诊断", "呼吸机",
    "制药", "药店", "医美", "眼科", "牙科", "芬太尼", "千金藤素", "熊去氧胆酸",
    "生物医药", "生命科学", "医疗耗材", "口腔", "辅助生殖",
    # 军工 / 航天
    "军工", "国防", "航天", "航空", "卫星", "北斗", "无人机", "大飞机", "船舶",
    "海工装备", "军民融合", "航空发动机", "雷达", "导弹", "枪械",
    # 计算机 / 通信 / TMT
    "人工智能", "算力", "数据中心", "云计算", "边缘计算", "大数据", "区块链",
    "网络安全", "信创", "国产软件", "操作系统", "数据库", "5G", "6G", "光通信",
    "光纤", "通信设备", "游戏", "影视", "传媒", "在线教育", "数字经济", "数字孪生",
    "元宇宙", "机器人", "人形机器人", "智能制造", "工业软件", "东数西算",
    "可控核聚变", "量子",
    # 高端制造
    "工业母机", "数控机床", "伺服", "PLC", "工业自动化", "工业4.0", "3D打印",
    "激光", "工程机械", "挖掘机", "农机", "电梯", "钢结构", "盾构机", "电机",
    "仪器仪表", "智能装备", "新型工业化", "工业4", "减速机", "工控",
    # 化工 / 材料 / 资源
    "化工", "化纤", "塑料", "橡胶", "磷化工", "氟化工", "聚氨酯", "PTA", "醋酸",
    "钛白粉", "碳纤维", "气凝胶", "液态金属", "PEEK", "稀土", "小金属", "有色",
    "铝", "铜", "钨", "锡", "锌", "黄金", "白银", "钢铁", "特钢", "煤炭",
    "石油", "天然气", "油气", "页岩气", "可燃冰", "铀", "同位素", "磷", "钾肥",
    "钛", "钼", "锑", "锗", "镓", "铅", "镁", "有色（镁）", "有色(镁)",
    # 消费 / 农业
    "白酒", "啤酒", "乳业", "食品", "饮料", "调味", "休闲食品", "预制菜", "肉",
    "农业", "种业", "养殖", "猪肉", "鸡肉", "饲料", "化肥", "农药", "糖", "茶",
    "咖啡", "家电", "白电", "小家电", "纺织", "服装", "家居", "造纸", "包装",
    "玩具", "珠宝", "零售", "商业百货", "免税", "旅游", "酒店", "餐饮", "跨境电商",
    "电子烟", "口含烟", "人造肉", "宠物", "母婴", "化妆品", "护肤",
    # 金融地产 / 建筑建材
    "银行", "券商", "保险", "多元金融", "房地产", "建筑", "建材", "水泥", "玻璃",
    "装修装饰", "房屋", "物业",
    # 物流交通
    "物流", "快递", "航运", "港口", "机场", "航空运输", "铁路", "公路", "高速",
    "智慧交通", "航空机场", "仓储",
    # 环保 / 公用
    "环保", "污水处理", "固废", "大气治理", "节能环保", "垃圾分类", "水务",
    "固废处理", "碳中和", "碳交易", "碳捕集",
)


def is_industry_concept(name: str) -> bool:
    """概念板块名称是否为「行业细分领域」（供热力图概念档过滤）。"""
    n = str(name or "").strip()
    if not n:
        return False
    if any(bad in n for bad in _CONCEPT_EXCLUDE):
        return False
    return any(good in n for good in _CONCEPT_INDUSTRY)


def filter_industry_concepts(items: List[SectorItem]) -> List[SectorItem]:
    """仅保留行业细分领域概念板块。"""
    return [it for it in items if is_industry_concept(it.name)]


def parse_sectors(payload: dict, limit: int = 20) -> List[SectorItem]:
    diff = ((payload or {}).get("data") or {}).get("diff") or []
    if isinstance(diff, dict):          # 部分接口返回 {"0": {...}, ...}
        diff = list(diff.values())
    out: List[SectorItem] = []
    for d in diff:
        if not isinstance(d, dict):
            continue
        name = str(d.get("f14") or "").strip()
        if not name:
            continue
        try:
            pct = float(d.get("f3"))
        except (TypeError, ValueError):
            continue

        def fnum(key, default=0.0):
            try:
                v = d.get(key)
                return default if v in (None, "", "-") else float(v)
            except (TypeError, ValueError):
                return default

        out.append(SectorItem(
            code=str(d.get("f12") or ""), name=name, pct=pct,
            leader=str(d.get("f128") or ""), leader_pct=fnum("f136"),
            main_inflow=fnum("f62"),
        ))
    out.sort(key=lambda s: s.pct, reverse=True)
    return out[:limit]


def _fetch_eastmoney(kind: str, limit: int, timeout: int = TIMEOUT,
                     ascending: bool = False) -> List[SectorItem]:
    t = "3" if kind == "concept" else "2"
    url = (
        "https://push2.eastmoney.com/api/qt/clist/get?"
        + urllib.parse.urlencode({
            "pn": "1", "pz": str(max(limit, 20)), "po": "0" if ascending else "1",
            "np": "1", "fltt": "2", "invt": "2", "fid": "f3",
            "fs": f"m:90 t:{t} f:!50",
            "fields": "f12,f14,f3,f62,f128,f136",
        })
    )
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Referer": "https://quote.eastmoney.com/"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "ignore"))
        return parse_sectors(payload, limit=limit)
    except Exception:
        return []


def parse_tencent_sectors(payload: dict, limit: int = 20) -> List[SectorItem]:
    """腾讯板块榜单 -> SectorItem。zljlr 单位为万元，统一换算为元。"""
    rows = ((payload or {}).get("data") or {}).get("rank_list") or []
    out: List[SectorItem] = []
    for d in rows:
        if not isinstance(d, dict):
            continue
        name = str(d.get("name") or "").strip()
        if not name:
            continue
        try:
            pct = float(d.get("zdf"))
        except (TypeError, ValueError):
            continue

        def fnum(v):
            try:
                return 0.0 if v in (None, "", "-") else float(v)
            except (TypeError, ValueError):
                return 0.0

        lzg = d.get("lzg") if isinstance(d.get("lzg"), dict) else {}
        out.append(SectorItem(
            code=str(d.get("code") or ""), name=name, pct=pct,
            leader=str(lzg.get("name") or ""), leader_pct=fnum(lzg.get("zdf")),
            main_inflow=fnum(d.get("zljlr")) * 10000.0,
        ))
    out.sort(key=lambda s: s.pct, reverse=True)
    return out[:limit]


def _fetch_tencent_page(kind: str, offset: int, count: int, timeout: int) -> dict:
    bt = "gn" if kind == "concept" else "hy"
    url = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/pt/getRank?" + urllib.parse.urlencode({
        "board_type": bt, "sort_type": "price", "direct": "down",
        "offset": str(offset), "count": str(count),
    })
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def _fetch_tencent(kind: str, limit: int = 20, timeout: int = TIMEOUT,
                   fetch_all: bool = False) -> List[SectorItem]:
    """腾讯板块接口（东财不可用时的回退）：fetch_all=True 时翻页取全量。"""
    try:
        pages = 1 if not fetch_all else 6
        page_size = 200 if fetch_all else max(limit, 20)
        seen = {}
        offset = 0
        total = None
        for _ in range(pages):
            payload = _fetch_tencent_page(kind, offset, page_size, timeout)
            data = payload.get("data") or {}
            if total is None:
                try:
                    total = int(data.get("total") or 0)
                except (TypeError, ValueError):
                    total = 0
            items = parse_tencent_sectors({"data": data}, limit=1000)
            for it in items:
                seen.setdefault(it.code or it.name, it)
            rows = data.get("rank_list") or []
            offset += len(rows)
            if not fetch_all or not rows or (total and offset >= total):
                break
        out = list(seen.values())
        out.sort(key=lambda s: s.pct, reverse=True)
        if fetch_all:
            return out
        # 非全量模式：按涨幅降序取前 limit 个
        return out[:limit]
    except Exception:
        return []


# 美股概念/主题板块：主题指数 + 主题 ETF（费城半导体、机器人、AI、新能源等）。
# 均为新浪 gb_ 代码；2026-12-22 实测逐项核对有真实行情返回。
US_THEME_SECTORS = [
    # 半导体 / 芯片
    ("$sox", "费城半导体"), ("smh", "半导体ETF"), ("soxx", "半导体板块"),
    # AI / 机器人 / 自动化
    ("aiq", "人工智能"), ("botz", "机器人与AI"), ("robt", "AI与机器人"),
    ("ibot", "机器人ETF"), ("arkq", "工业创新"), ("arkk", "ARK创新"),
    # 互联网 / 云计算 / 网络安全 / 5G
    ("arkw", "互联网新一代"), ("skyy", "云计算"), ("hack", "网络安全"),
    ("fivg", "5G通信"), ("wgmi", "比特币矿业"),
    # 金融科技 / 支付 / 中国科技
    ("arkf", "金融科技"), ("finx", "FinTech"), ("ipay", "移动支付"),
    ("cqqq", "中国科技"), ("kweb", "中概互联网"),
    # 生物科技 / 基因 / 医疗
    ("ibb", "生物科技"), ("xbi", "生物科技股"), ("arkg", "基因科技"),
    ("gnom", "基因组学"), ("pjp", "制药"), ("medx", "医疗科技"),
    # 清洁能源 / 光伏 / 风电 / 锂电 / 储能
    ("icln", "清洁能源"), ("qcln", "清洁能源指数"), ("pbw", "新能源"),
    ("tan", "太阳能"), ("fan", "风能"), ("lit", "锂电新能源"),
    ("batt", "电池技术"), ("ura", "铀业"), ("urnm", "铀矿"),
    # 航天国防 / 太空探索
    ("ita", "航天国防"), ("arkx", "太空探索"), ("shld", "防御科技"),
    # 稀土 / 金属 / 材料
    ("remx", "稀土永磁"), ("copx", "铜矿"), ("slvp", "白银矿业"),
    ("gdx", "黄金矿业"), ("gdxj", "小型金矿"), ("prnt", "3D打印"),
    # 游戏电竞 / 量子 / 碳中和 / 大麻
    ("espo", "游戏电竞"), ("qtum", "量子计算"), ("grn", "碳中和"),
    ("mj", "工业大麻"), ("ufo", "太空ETF"),
]


def _fetch_us_sectors(limit: int = 20, timeout: int = TIMEOUT) -> List[SectorItem]:
    """美股概念板块热力图：新浪主题指数/主题 ETF 实时行情 -> SectorItem。"""
    codes = ",".join(f"gb_{sym}" for sym, _ in US_THEME_SECTORS)
    url = f"https://hq.sinajs.cn/list={codes}"
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Referer": "https://finance.sina.com.cn"})
        raw = urllib.request.urlopen(req, timeout=timeout).read().decode("gbk", "ignore")
    except Exception:
        return []
    name_map = dict(US_THEME_SECTORS)
    out: List[SectorItem] = []
    for line in raw.splitlines():
        if "hq_str_gb_" not in line:
            continue
        try:
            left, right = line.split('="', 1)
            sym = left.split("gb_")[-1].strip().lower()
            fields = right.rstrip('";\n').split(",")
            if len(fields) < 4:
                continue
            sina_name = fields[0].strip()
            price = float(fields[1])
            pct = float(fields[2])
            if price <= 0:
                continue
            label = name_map.get(sym, sina_name)
            out.append(SectorItem(
                code=sym.upper(), name=label, pct=pct,
                leader="", leader_pct=0.0, main_inflow=0.0,
            ))
        except (ValueError, IndexError, TypeError):
            continue
    out.sort(key=lambda s: s.pct, reverse=True)
    return out[:max(1, int(limit))] if limit else out


def _parse_sina_line(line: str) -> SectorItem | None:
    """解析新浪行情行（gb_ / int_ / hf_），返回 SectorItem。"""
    if '="' not in line:
        return None
    try:
        left, right = line.split('="', 1)
        code = left.strip()
        if "hq_str_" in code:
            code = code.split("hq_str_", 1)[1]
        else:
            code = code.replace("var ", "").strip()
        code = code.strip()
        f = right.rstrip('";\n').split(",")
        if code.startswith("gb_"):
            # 名称,现价,涨跌幅%,时间,涨跌额,昨收,...
            name, price, pct = f[0].strip(), float(f[1]), float(f[2])
        elif code.startswith("int_"):
            # 名称,现价,涨跌额,涨跌幅%
            name, price, pct = f[0].strip(), float(f[1]), float(f[3])
        elif code.startswith("hf_"):
            # 现价,,买价,卖价,最高,最低,时间,昨收,...；涨跌幅需算
            price = float(f[0])
            prev = float(f[7]) if len(f) > 7 and f[7] else 0.0
            pct = ((price / prev - 1.0) * 100.0) if prev else 0.0
            name = GLOBAL_SYMBOL_BY_CODE.get(code, (code, ""))[0]
        else:
            return None
        if price <= 0:
            return None
        return SectorItem(code=code, name=name, pct=pct)
    except (ValueError, IndexError, TypeError):
        return None


def fetch_global_quotes(codes: List[str], timeout: int = TIMEOUT) -> List[SectorItem]:
    """按新浪代码列表取全球标的行情（美股/指数/期货），返回带涨跌幅的 SectorItem。"""
    codes = [c for c in codes if str(c).startswith(("gb_", "int_", "hf_"))]
    if not codes:
        return []
    url = "https://hq.sinajs.cn/list=" + ",".join(codes)
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Referer": "https://finance.sina.com.cn"})
        raw = urllib.request.urlopen(req, timeout=timeout).read().decode("gbk", "ignore")
    except Exception:
        return []
    out = []
    for line in raw.splitlines():
        it = _parse_sina_line(line)
        if it is None:
            continue
        preset = GLOBAL_SYMBOL_BY_CODE.get(it.code)
        if preset and not it.name:
            it.name = preset[0]
        out.append(it)
    return out


def fetch_sectors(kind: str = "industry", limit: int = 20, timeout: int = TIMEOUT) -> List[SectorItem]:
    """kind: industry 行业板块 / concept 概念板块 / us 美股板块，按涨跌幅降序。

    A股优先东方财富、失败回退腾讯；concept 仅保留行业细分；us 用新浪概念主题行情。失败返回空列表。
    """
    if kind == "us":
        return _fetch_us_sectors(limit, timeout)
    items = _fetch_eastmoney(kind, limit, timeout)
    if not items:
        items = _fetch_tencent(kind, limit=limit, timeout=timeout)
    if kind == "concept":
        items = filter_industry_concepts(items)
    return items


def fetch_sector_snapshot(kind: str = "industry", limit: int = 40,
                          timeout: int = TIMEOUT) -> List[SectorItem]:
    """热力图用快照：覆盖全市场板块，均衡保留涨幅前列与跌幅前列（红绿对照）。

    行业档优先东方财富（涨/跌各取一页合并），失败回退腾讯全量翻页；
    概念档取腾讯全量后仅保留行业细分；us 档用新浪美股概念/主题指数与 ETF 行情。
    """
    if kind == "us":
        return _fetch_us_sectors(limit, timeout)
    # 概念板块：需先取全量再过滤行业细分，否则涨幅榜前列被非行业概念占满。
    if kind == "concept":
        items = _fetch_tencent(kind, limit=limit, timeout=timeout, fetch_all=True)
        if not items:
            items = _fetch_eastmoney(kind, max(limit, 100), timeout)
        items = filter_industry_concepts(items)
        items.sort(key=lambda s: s.pct, reverse=True)
        return _pick_balanced(items, limit)

    items: List[SectorItem] = []
    want = max(limit, 100)
    merged = {}
    head = _fetch_eastmoney(kind, want, timeout, ascending=False)
    for it in head:
        merged.setdefault(it.code or it.name, it)
    # 一页就取全（<=100 个）时无需再取跌幅榜；概念板块通常超过一页
    if len(head) >= want:
        tail = _fetch_eastmoney(kind, want, timeout, ascending=True)
        for it in tail:
            merged.setdefault(it.code or it.name, it)
    items = list(merged.values())
    if not items:
        items = _fetch_tencent(kind, limit=limit, timeout=timeout, fetch_all=True)
    if not items:
        return []
    items.sort(key=lambda s: s.pct, reverse=True)
    return _pick_balanced(items, limit)


def _pick_balanced(items: List[SectorItem], limit: int) -> List[SectorItem]:
    """均衡保留涨幅前列与跌幅前列（红绿对照），按涨跌幅降序返回。"""
    n = max(1, int(limit))
    if len(items) <= n:
        return items
    half = max(1, n // 2)
    picked = items[:half] + items[-(n - half):]
    seen = set()
    out = []
    for it in sorted(picked, key=lambda s: s.pct, reverse=True):
        key = it.code or it.name
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out

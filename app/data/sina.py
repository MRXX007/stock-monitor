"""
新浪财经行情数据源（备用入口，提供快照 + 指数）。

接口：https://hq.sinajs.cn/list=sh600519,sz000858,sh000001  (GBK，需 Referer)
字段(个股)：0名称 1今开 2昨收 3现价 4最高 5最低 ... 8成交量(股) 9成交额(元) 30日期 31时间
字段(指数)：0名称 1当前点数 2涨跌额 3涨跌幅 4成交量(手) 5成交额(元)
"""
from __future__ import annotations

import urllib.request
from datetime import datetime
from typing import Dict, List

from app.core.models import ChartData, Quote
from app.data.codeutil import to_tx
from app.data.provider_base import DataProvider

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TIMEOUT = 6
URL = "https://hq.sinajs.cn/list="


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://finance.sina.com.cn"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("gbk", "ignore")


class SinaProvider(DataProvider):
    name = "sina"

    def fetch_quotes(self, codes: List[str]) -> Dict[str, Quote]:
        if not codes:
            return {}
        result: Dict[str, Quote] = {}
        try:
            raw = _get(URL + ",".join(to_tx(c) for c in codes))
            parsed = {}
            for line in raw.strip().split("\n"):
                if '="' not in line:
                    continue
                key = line.split("=", 1)[0].strip().replace("var hq_str_", "").replace("hq_str_", "")  # sh600519
                body = line[line.index('="') + 2:line.rindex('"')]
                parsed[key] = body.split(",") if body else []
            for code in codes:
                f = parsed.get(to_tx(code))
                if not f or len(f) < 6:
                    result[code] = Quote(code=code, status="error", message="新浪无数据")
                    continue
                # 新浪指数与个股共用标准字段布局：0名称 1今开 2昨收 3现价 4高 5低
                result[code] = self._to_quote(code, f)
        except Exception as e:
            for code in codes:
                result[code] = Quote(code=code, status="error", message=str(e)[:60])
        return result

    def fetch_indices(self, codes: List[str]) -> Dict[str, Quote]:
        return self.fetch_quotes(codes)

    def fetch_minutes(self, code: str) -> ChartData:
        return ChartData(code=code, status="error", message="新浪源不提供分时明细")

    @staticmethod
    def _is_index(code: str) -> bool:
        c = code.strip().upper()
        if "." in c and c.split(".", 1)[0] in ("SH", "SZ"):
            return True
        return c[:2].upper() in ("SH", "SZ") and c[2:].startswith(("000", "399"))

    @staticmethod
    def _to_quote(code: str, f: list) -> Quote:
        def g(i):
            try:
                return float(f[i])
            except (IndexError, ValueError, TypeError):
                return 0.0
        price = g(3)
        prev = g(2)
        # 盘前/停牌时新浪会返回 现价=0 且昨收>0，直接相减会算出 -100% 假跌幅；
        # 判为无效快照，让聚合层回退到有效的最近收盘价。
        if price <= 0 or prev <= 0:
            return Quote(code=code, name=str(f[0]) if f else "", status="error",
                         message="盘前/停牌无有效现价")
        change = price - prev
        pct = (change / prev * 100) if prev else 0.0
        t = (f[31] if len(f) > 31 else "") or datetime.now().strftime("%H:%M:%S")
        return Quote(code=code, name=str(f[0]), price=price, prev_close=prev,
                     open=g(1), high=g(4), low=g(5), change=round(change, 2),
                     change_pct=round(pct, 2), volume=g(8), amount=g(9),
                     decimals=2, time=str(t)[:8], status="ok")

    @staticmethod
    def _to_index_quote(code: str, f: list) -> Quote:
        def g(i):
            try:
                return float(f[i])
            except (IndexError, ValueError, TypeError):
                return 0.0
        price = g(1)     # 当前点数
        change = g(2)    # 涨跌额
        pct = g(3)       # 涨跌幅
        if price <= 0:
            return Quote(code=code, name=str(f[0]) if f else "", status="error",
                         message="盘前/停牌无有效点位")
        prev = round(price - change, 2)
        return Quote(code=code, name=str(f[0]), price=price, prev_close=prev,
                     change=change, change_pct=pct, volume=g(4), amount=g(5),
                     decimals=2, time=datetime.now().strftime("%H:%M:%S"), status="ok")

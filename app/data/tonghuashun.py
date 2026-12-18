"""
同花顺行情数据源（备用入口，提供当日快照 + 指数）。

接口：https://d.10jqka.com.cn/v6/realhead/hs_600519/defer/last.js
返回：quotebridge_v6_realhead_hs_600519_defer_last({"items":{...},"name":...})
items 字段：6昨收 7今开 8最高 9最低 10现价 13成交量(手) 19成交额(元)

注意：同花顺该系列端点仅提供当日汇总快照，无分钟分时明细；
      fetch_minutes 返回不可用，由聚合层跨源兜底到腾讯/东财。
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime
from typing import Dict, List

from app.core.models import ChartData, Quote
from app.data.codeutil import to_ths
from app.data.provider_base import DataProvider

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TIMEOUT = 6
BASE = "https://d.10jqka.com.cn/v6/realhead/{hs}/defer/last.js"


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://stockpage.10jqka.com.cn/"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("gbk", "ignore")


class TonghuashunProvider(DataProvider):
    name = "tonghuashun"

    def fetch_quotes(self, codes: List[str]) -> Dict[str, Quote]:
        result: Dict[str, Quote] = {}
        for code in codes:
            try:
                raw = _get(BASE.format(hs=to_ths(code)))
                obj = self._parse(raw)
                items = obj.get("items") or {}
                price = self._f(items.get("10"))
                prev = self._f(items.get("6"))
                high = self._f(items.get("8"))
                low = self._f(items.get("9"))
                change = price - prev
                pct = (change / prev * 100) if prev else 0.0
                name = str(obj.get("name") or obj.get("Name") or "")
                result[code] = Quote(
                    code=code, name=name, price=price, prev_close=prev,
                    open=self._f(items.get("7")), high=high, low=low,
                    change=round(change, 2), change_pct=round(pct, 2),
                    volume=self._f(items.get("13")), amount=self._f(items.get("19")),
                    decimals=2, time=datetime.now().strftime("%H:%M:%S"), status="ok",
                )
            except Exception as e:
                result[code] = Quote(code=code, status="error", message=str(e)[:60])
        return result

    def fetch_indices(self, codes: List[str]) -> Dict[str, Quote]:
        """同花顺指数：sh.000001 -> zs_1A0001；sz.399001 -> zs_399001；sz.399006 -> zs_399006。"""
        result: Dict[str, Quote] = {}
        for code in codes:
            try:
                zs = self._to_zs(code)
                raw = _get(f"https://d.10jqka.com.cn/v6/realhead/{zs}/defer/last.js")
                obj = self._parse(raw)
                items = obj.get("items") or {}
                price = self._f(items.get("10"))
                prev = self._f(items.get("6"))
                change = price - prev
                pct = (change / prev * 100) if prev else 0.0
                result[code] = Quote(
                    code=code, name=str(obj.get("name") or ""), price=price, prev_close=prev,
                    open=self._f(items.get("7")), high=self._f(items.get("8")), low=self._f(items.get("9")),
                    change=round(change, 2), change_pct=round(pct, 2),
                    volume=self._f(items.get("13")), amount=self._f(items.get("19")),
                    decimals=2, time=datetime.now().strftime("%H:%M:%S"), status="ok",
                )
            except Exception as e:
                result[code] = Quote(code=code, status="error", message=str(e)[:60])
        return result

    @staticmethod
    def _to_zs(code: str) -> str:
        """内部指数代码 -> 同花顺 zs_ 代码。"""
        c = (code or "").strip().upper()
        num, mkt = "", "sh"
        if "." in c:
            left, right = c.split(".", 1)
            if left in ("SH", "SZ"):
                mkt, num = left.lower(), right
            else:
                mkt, num = ("sh" if right in ("SH", "SS") else "sz"), left
        elif c[:2].upper() in ("SH", "SZ"):
            mkt, num = c[:2].lower(), c[2:]
        else:
            num = c
            mkt = "sh" if num.startswith("000") else "sz"
        # 沪市指数：上证 000001 -> 1A0001；其余沪市指数 -> 1A + 后5位
        if mkt == "sh" and num.startswith("000"):
            num = "1A" + num[2:]
        elif mkt == "sh" and num.startswith("5"):
            num = "1A" + num
        return "zs_" + num

    def fetch_minutes(self, code: str) -> ChartData:
        # 同花顺该端点无分时明细，交由聚合层跨源兜底
        return ChartData(code=code, status="error", message="同花顺不提供分时明细")

    @staticmethod
    def _parse(raw: str) -> dict:
        start = raw.index("(")
        end = raw.rindex(")")
        data = json.loads(raw[start + 1:end])
        return data

    @staticmethod
    def _f(v) -> float:
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

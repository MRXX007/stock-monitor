"""
东方财富公开行情数据源（无需账户，开箱即用，适合持续盯盘）。

接口：
  快照：https://push2.eastmoney.com/api/qt/stock/get
  批量：https://push2.eastmoney.com/api/qt/ulist.np/get
  分时：https://push2his.eastmoney.com/api/qt/stock/trends2/get

secid 规则：沪市 1.代码，深市/创业板 0.代码。
字段：f43现价 f44高 f45低 f46开 f47量(手) f48额 f57代码 f58名称
      f60昨收 f169涨跌额 f170涨跌幅 f168换手率 f59小数位 f86时间戳
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Dict, List

from app.core.models import ChartData, KLinePoint, MinutePoint, Quote
from app.data.provider_base import DataProvider

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TIMEOUT = 6


def _tx_symbol(code: str) -> str:
    """600519.SH -> sh600519；000858.SZ -> sz000858；sh.000001 -> sh000001。"""
    c = str(code or "").strip().upper()
    if "." in c:
        left, right = c.split(".", 1)
        if left in ("SH", "SS"):
            return "sh" + right
        if left == "SZ":
            return "sz" + right
        return ("sh" if right in ("SH", "SS") else "sz") + left
    if c.startswith(("SH", "SZ")):
        return c.lower()
    return ("sh" if c[:1] in "569" else "sz") + c


def _is_index_code(code: str) -> bool:
    """sh.000001 / sz.399001 等指数成交量单位与个股不同，不用额/量校验均价。"""
    c = str(code or "").strip().lower()
    return c.startswith(("sh.", "sz.", "bj."))


def _secid(code: str) -> str:
    """600519.SH -> 1.600519 ; 000858.SZ -> 0.000858 ; sh.000001 -> 1.000001"""
    c = code.strip().upper()
    if "." in c:
        left, right = c.split(".", 1)
        # 指数格式 sh.000001（市场在前）
        if left in ("SH", "SS"):
            return "1." + right
        if left == "SZ":
            return "0." + right
        # 个股格式 600519.SH（市场在后）
        return f"1.{left}" if right in ("SH", "SS") else f"0.{left}"
    if c.startswith("SH"):
        return "1." + c[2:]
    if c.startswith("SZ"):
        return "0." + c[2:]
    return ("1." if c[:1] in "569" else "0.") + c


def _http_get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    return json.loads(raw)


class EastmoneyProvider(DataProvider):
    name = "eastmoney"

    def __init__(self, timeout: int = TIMEOUT):
        global TIMEOUT
        TIMEOUT = timeout

    # ---------- 快照 ----------
    def fetch_quotes(self, codes: List[str]) -> Dict[str, Quote]:
        result: Dict[str, Quote] = {}
        for code in codes:
            url = (
                "https://push2.eastmoney.com/api/qt/stock/get?"
                + urllib.parse.urlencode({
                    "secid": _secid(code),
                    "fields": "f43,f44,f45,f46,f47,f48,f57,f58,f60,f168,f169,f170,f59,f86",
                })
            )
            try:
                data = _http_get(url).get("data") or {}
                if not data:
                    raise ValueError("空数据")
                q = self._parse_quote(code, data)
                result[code] = q
            except Exception as e:
                result[code] = Quote(code=code, status="error", message=str(e)[:60])
        return result

    def fetch_indices(self, codes: List[str]) -> Dict[str, Quote]:
        if not codes:
            return {}
        url = (
            "https://push2.eastmoney.com/api/qt/ulist.np/get?"
            + urllib.parse.urlencode({
                "secids": ",".join(_secid(c) for c in codes),
                "fields": "f1,f2,f3,f4,f12,f13,f14",
            })
        )
        result: Dict[str, Quote] = {}
        try:
            diffs = (_http_get(url).get("data") or {}).get("diff") or []
            by_secid = {f"{d.get('f13')}.{d.get('f12')}": d for d in diffs}
            for code in codes:
                d = by_secid.get(_secid(code))
                if not d:
                    result[code] = Quote(code=code, status="error", message="指数无数据")
                    continue
                dec = int(d.get("f1") or 2)
                price = self._div(d.get("f2"), dec)
                pct = self._div(d.get("f3"), 2)
                chg = self._div(d.get("f4"), dec)
                result[code] = Quote(
                    code=code, name=str(d.get("f14") or ""), price=price,
                    prev_close=round(price - chg, dec), change=chg, change_pct=pct,
                    decimals=dec, time=datetime.now().strftime("%H:%M:%S"), status="ok",
                )
        except Exception as e:
            for code in codes:
                result[code] = Quote(code=code, status="error", message=str(e)[:60])
        return result

    # ---------- 分时 ----------
    def fetch_minutes(self, code: str) -> ChartData:
        url = (
            "https://push2his.eastmoney.com/api/qt/stock/trends2/get?"
            + urllib.parse.urlencode({
                "secid": _secid(code),
                "fields1": "f1,f2,f3,f4,f5,f6,f7,f8",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                "ndays": "1", "iscr": "0", "iscca": "1",
            })
        )
        try:
            payload = None
            last_err = None
            for _ in range(2):  # 简单重试，应对偶发连接关闭
                try:
                    payload = _http_get(url)
                    break
                except Exception as e:
                    last_err = e
            if payload is None:
                raise last_err or ValueError("分时接口无响应")
            data = payload.get("data") or {}
            lines = data.get("trends") or []
            if not lines:
                raise ValueError("无分时数据（可能非交易时段）")
            name = str(data.get("name") or "")
            # preClose 已是实际价格（如 1525.0），无需按小数位缩放
            try:
                preclose = float(data.get("preClose") or 0.0)
            except (TypeError, ValueError):
                preclose = 0.0
            points: List[MinutePoint] = []
            cum_vol = cum_pv = 0.0
            for line in lines:
                parts = line.split(",")
                # 2024-01-01 09:30,开,收,高,低,成交量,成交额,均价
                t = parts[0][-5:] if len(parts[0]) >= 5 else parts[0]
                price = float(parts[2]) if len(parts) > 2 else 0.0
                vol = float(parts[5]) if len(parts) > 5 else 0.0
                high = float(parts[3]) if len(parts) > 3 and parts[3] not in ("", "-") else price
                low = float(parts[4]) if len(parts) > 4 and parts[4] not in ("", "-") else price
                cum_vol += vol
                # 与成交量单位无关的 VWAP 近似（典型价×量），只用于官方均价缺失/异常时兜底
                cum_pv += ((high + low + price) / 3.0) * vol
                try:
                    avg = float(parts[7]) if len(parts) > 7 and parts[7] not in ("", "-") else 0.0
                except (TypeError, ValueError):
                    avg = 0.0
                # 东财 f58 是官方累计均价（由未取整成交量计算），永远优先使用；
                # 仅在字段缺失/非法时用累计成交额/成交量还原 VWAP。
                # 不再用取整后的成交量交叉校验覆盖官方值，否则低成交个股均价会算错。
                calc_avg = (cum_pv / cum_vol) if cum_vol > 0 else price
                # 官方均价优先但需数量级合理；异常时用与成交量单位无关的 VWAP 近似，
                # 绝不退化成 price，否则均价线会与价格线完全重合。
                if avg <= 0 or (price > 0 and not (price * 0.5 <= avg <= price * 2.0)):
                    avg = calc_avg or (preclose or price)
                points.append(MinutePoint(
                    time=t, price=price, avg=round(avg, 3), volume=vol,
                    open=float(parts[1]) if len(parts) > 1 and parts[1] not in ("", "-") else price,
                    high=high, low=low,
                    amount=float(parts[6]) if len(parts) > 6 and parts[6] not in ("", "-") else 0.0,
                ))
            return ChartData(code=code, name=name, prev_close=preclose, points=points, status="ok")
        except Exception as e:
            # 主接口限流/失败时，尝试 1 分钟 K 线备用接口
            try:
                return self._fetch_minutes_kline(code)
            except Exception:
                return ChartData(code=code, status="error", message=str(e)[:80])

    def _fetch_minutes_kline(self, code: str) -> ChartData:
        """备用：当日 1 分钟 K 线（与 trends2 不同端点），组装为分时点。"""
        url = (
            "https://push2his.eastmoney.com/api/qt/stock/kline/get?"
            + urllib.parse.urlencode({
                "secid": _secid(code),
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57",
                "klt": "1", "fqt": "0", "lmt": "250", "end": "20500101",
            })
        )
        data = (_http_get(url).get("data") or {})
        lines = data.get("klines") or []
        if not lines:
            raise ValueError("备用接口无数据")
        points: List[MinutePoint] = []
        cum_vol = cum_pv = 0.0
        for line in lines:
            # 时间,开,收,高,低,成交量,成交额
            parts = line.split(",")
            t = parts[0][-5:]
            price = float(parts[2])
            high = float(parts[3]) if len(parts) > 3 else price
            low = float(parts[4]) if len(parts) > 4 else price
            vol = float(parts[5])
            cum_vol += vol
            cum_pv += ((high + low + price) / 3.0) * vol
            avg = (cum_pv / cum_vol) if cum_vol > 0 else price
            points.append(MinutePoint(
                time=t, price=price, avg=round(avg, 3), volume=vol,
                open=float(parts[1]) if len(parts) > 1 else price,
                high=high, low=low,
                amount=float(parts[6]) if len(parts) > 6 else 0.0,
            ))
        preclose = float(data.get("preKPrice") or 0) or (points[0].price if points else 0)
        return ChartData(code=code, name=str(data.get("name") or ""),
                         prev_close=preclose, points=points, status="ok")

    # ---------- 日 K 线 ----------
    def _fetch_daily_kline_tx(self, code: str, limit: int) -> ChartData:
        """备用日K：腾讯财经历史接口（东财 push2his 不可达时保证 5/10/20 日涨幅可用）。"""
        sym = _tx_symbol(code)
        url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="
               + urllib.parse.quote(f"{sym},day,,,{int(limit)},qfq"))
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            payload = json.loads(resp.read().decode("utf-8", "ignore"))
        node = (payload.get("data") or {}).get(sym) or {}
        rows = node.get("qfqday") or node.get("day") or []
        if not rows:
            raise ValueError("备用日K无数据")
        klines: List[KLinePoint] = []
        prev_close = 0.0
        for row in rows:
            if len(row) < 5:
                continue
            date = str(row[0])
            o, c, h, l = float(row[1]), float(row[2]), float(row[3]), float(row[4])
            vol = float(row[5]) if len(row) > 5 else 0.0
            pct = ((c / prev_close - 1.0) * 100.0) if prev_close > 0 else 0.0
            klines.append(KLinePoint(date=date, open=o, close=c, high=h, low=l,
                                     volume=vol, amount=0.0, change_pct=pct))
            prev_close = c
        if not klines:
            raise ValueError("备用日K解析为空")
        return ChartData(code=code, name="", prev_close=0.0, klines=klines, status="ok")

    def fetch_daily_kline(self, code: str, limit: int = 120) -> ChartData:
        """拉取日 K 线（开高低收 + 量），用于日K视图与均线计算。"""
        url = (
            "https://push2his.eastmoney.com/api/qt/stock/kline/get?"
            + urllib.parse.urlencode({
                "secid": _secid(code),
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                "klt": "101", "fqt": "1", "lmt": str(limit), "end": "20500101",
            })
        )
        try:
            payload = None
            last_err = None
            for _ in range(2):
                try:
                    payload = _http_get(url)
                    break
                except Exception as e:
                    last_err = e
            if payload is None:
                raise last_err or ValueError("日K接口无响应")
            data = payload.get("data") or {}
            lines = data.get("klines") or []
            if not lines:
                raise ValueError("无日K数据")
            klines: List[KLinePoint] = []
            for line in lines:
                # 日期,开,收,高,低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率
                parts = line.split(",")
                klines.append(KLinePoint(
                    date=parts[0], open=float(parts[1]), close=float(parts[2]),
                    high=float(parts[3]), low=float(parts[4]), volume=float(parts[5]),
                    amount=float(parts[6]) if len(parts) > 6 else 0.0,
                    change_pct=float(parts[8]) if len(parts) > 8 else 0.0,
                ))
            return ChartData(code=code, name=str(data.get("name") or ""),
                             prev_close=0.0, klines=klines, status="ok")
        except Exception as e:
            try:
                return self._fetch_daily_kline_tx(code, limit)
            except Exception:
                return ChartData(code=code, status="error", message=str(e)[:80])

    # ---------- 中文搜索 ----------
    def search(self, keyword: str, limit: int = 12) -> list[dict]:
        """东方财富搜索建议接口，返回 [{code, name, type}]。"""
        url = (
            "https://searchapi.eastmoney.com/api/suggest/get?"
            + urllib.parse.urlencode({
                # 东方财富网页端公开搜索 token；可用环境变量覆盖，避免硬编码被误认为密钥
                "input": keyword, "type": "14",
                "token": os.environ.get("EASTMONEY_SEARCH_TOKEN", "D43BF722C8E33BDC906FB84D85E326E8"),
                "count": str(limit),
            })
        )
        out: list[dict] = []
        try:
            payload = _http_get(url)
            items = ((payload.get("QuotationCodeTable") or {}).get("Data")) or []
            for it in items:
                code = str(it.get("Code") or "")
                mkt = int(it.get("MktNum") or -1)
                name = str(it.get("Name") or "")
                utype = str(it.get("SecurityTypeName") or "")
                # MktNum: 1沪 0深 ; 判断指数：type含"指数"或代码为6位指数段
                is_index = "指数" in utype or (len(code) == 6 and code[:3] in ("000", "399") and "指数" in name)
                if len(code) != 6:
                    continue
                full = f"{code}.SH" if mkt == 1 else f"{code}.SZ"
                if is_index:
                    full = ("sh." if mkt == 1 else "sz.") + code
                out.append({"code": full, "name": name,
                            "type": "指数" if is_index else ("ETF" if "ETF" in name.upper() else "股票")})
        except Exception:
            pass
        return out

    # ---------- 工具 ----------
    @staticmethod
    def _div(value, scale) -> float:
        try:
            v = float(value)
            return 0.0 if v in (-1, 0) and scale == 1 else v / (10 ** int(scale))
        except Exception:
            return 0.0

    def _parse_quote(self, code: str, d: dict) -> Quote:
        dec = int(d.get("f59") or 2)
        price = self._div(d.get("f43"), dec)
        prev = self._div(d.get("f60"), dec)
        chg = self._div(d.get("f169"), dec)
        pct = self._div(d.get("f170"), 2)
        # 部分字段缺失时用现价/昨收兜底
        if prev == 0 and price:
            prev = round(price - chg, dec)
        if pct == 0 and prev:
            pct = round(chg / prev * 100, 2)
        ts = d.get("f86")
        t = datetime.fromtimestamp(ts).strftime("%H:%M:%S") if isinstance(ts, (int, float)) and ts > 0 else datetime.now().strftime("%H:%M:%S")
        return Quote(
            code=code, name=str(d.get("f58") or ""), price=price, prev_close=prev,
            open=self._div(d.get("f46"), dec), high=self._div(d.get("f44"), dec),
            low=self._div(d.get("f45"), dec), change=chg, change_pct=pct,
            volume=self._div(d.get("f47"), 0), amount=self._div(d.get("f48"), 0),
            turnover=self._div(d.get("f168"), 2), decimals=dec, time=t, status="ok",
        )

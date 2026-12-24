"""
腾讯财经行情数据源（备用入口，快照/指数/分时全支持，稳定性好）。

接口：
  快照/指数：https://qt.gtimg.cn/q=sh600519,sz000858,sh000001
  分时：https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=sh600519
编码：GBK
"""
from __future__ import annotations

import urllib.parse
import urllib.request
from datetime import datetime
from typing import Dict, List

from app.core.models import ChartData, MinutePoint, Quote
from app.data.codeutil import to_tx
from app.data.provider_base import DataProvider

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TIMEOUT = 6


def _get(url: str, enc: str = "gbk") -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://gu.qq.com/"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode(enc, "ignore")


class TencentProvider(DataProvider):
    name = "tencent"

    def fetch_quotes(self, codes: List[str]) -> Dict[str, Quote]:
        if not codes:
            return {}
        url = "https://qt.gtimg.cn/q=" + ",".join(to_tx(c) for c in codes)
        result: Dict[str, Quote] = {}
        try:
            raw = _get(url, "gbk")
            parsed = self._parse_lines(raw)
            for code in codes:
                f = parsed.get(to_tx(code))
                if not f:
                    result[code] = Quote(code=code, status="error", message="腾讯无数据")
                    continue
                result[code] = self._to_quote(code, f)
        except Exception as e:
            for code in codes:
                result[code] = Quote(code=code, status="error", message=str(e)[:60])
        return result

    def fetch_indices(self, codes: List[str]) -> Dict[str, Quote]:
        # 指数与个股同一接口
        return self.fetch_quotes(codes)

    def fetch_minutes(self, code: str) -> ChartData:
        url = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?" + urllib.parse.urlencode(
            {"code": to_tx(code)}
        )
        try:
            payload = None
            last_err = None
            for _ in range(2):
                try:
                    import json
                    payload = json.loads(_get(url, "utf-8"))
                    break
                except Exception as e:
                    last_err = e
            if payload is None:
                raise last_err or ValueError("腾讯分时无响应")
            node = ((payload.get("data") or {}).get(to_tx(code)) or {}).get("data") or {}
            lines = node.get("data") or []
            if not lines:
                raise ValueError("无分时数据")
            points: List[MinutePoint] = []
            # 腾讯分时第 3/4 列是“当日累计成交量(手)/累计成交额(元)”，不是每分钟增量。
            # 必须做差分后再作为 MinutePoint.volume，否则量比/OBV/成交量柱全部被累计口径污染。
            prev_vol = prev_amt = 0.0
            for line in lines:
                # '0930 1521.11 131 19926541.00' = 时间 价格 累计量(手) 累计额(元)
                parts = line.split()
                if len(parts) < 3:
                    continue
                t = parts[0]
                t = f"{t[:2]}:{t[2:]}" if ":" not in t else t
                price = float(parts[1])
                cum_vol = float(parts[2])
                cum_amt = float(parts[3]) if len(parts) > 3 else 0.0
                # 均价必须用最新累计额/累计量，不能把累计值逐行相加（二次计数）
                avg = (cum_amt / (cum_vol * 100.0)) if cum_vol > 0 else price
                if avg <= 0 or not (price * 0.5 <= avg <= price * 2.0):
                    avg = price
                vol = max(0.0, cum_vol - prev_vol)   # 每分钟增量（手）
                prev_vol, prev_amt = cum_vol, cum_amt
                points.append(MinutePoint(time=t, price=price, avg=round(avg, 3), volume=vol))
            if not points:
                raise ValueError("分时数据为空")
            return ChartData(code=code, points=points, status="ok")
        except Exception as e:
            return ChartData(code=code, status="error", message=str(e)[:80])

    # ---------- 工具 ----------
    @staticmethod
    def _parse_lines(raw: str) -> dict:
        parsed: dict = {}
        for line in raw.strip().split("\n"):
            if '="' not in line:
                continue
            key = line.split("=", 1)[0].strip()  # v_sh600519
            body = line[line.index('="') + 2:line.rindex('"')]
            parsed[key[2:]] = body.split("~")  # sh600519
        return parsed

    @staticmethod
    def _to_quote(code: str, f: list) -> Quote:
        def g(i: int, default=0.0):
            try:
                return float(f[i])
            except (IndexError, ValueError, TypeError):
                return default

        price = g(3)
        prev = g(4)
        change = g(31)
        pct = g(32)
        if price <= 0:
            return Quote(code=code, name=str(f[1]) if len(f) > 1 else "",
                         status="error", message="盘前/停牌无有效现价")
        if prev == 0 and price:
            prev = round(price - change, 2)
        if pct == 0 and prev:
            pct = round(change / prev * 100, 2)
        ts = f[30] if len(f) > 30 else ""
        t = ""
        if len(ts) >= 14:
            t = f"{ts[8:10]}:{ts[10:12]}:{ts[12:14]}"
        else:
            t = datetime.now().strftime("%H:%M:%S")
        return Quote(
            code=code, name=str(f[1]) if len(f) > 1 else "", price=price, prev_close=prev,
            open=g(5), high=g(33), low=g(34), change=change, change_pct=pct,
            volume=g(36), amount=g(37) * 10000, turnover=g(38), decimals=2,
            time=t, status="ok",
        )

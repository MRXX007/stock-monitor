"""
小果知识库数据源（可选高级数据源）。

对接 xg_quant_backtrader_data 客户端：
  - 行情快照：用日线 query_history_k_data_plus_d / 分钟 get_mini_data_5 的最新一根近似
  - 分时数据：get_mini_data_5 当日 5 分钟 K 线展开为分时点

注意：这需要用户自建/自有的数据服务（地址/端口/账户/密钥在 config.json 配置）。
若未安装该客户端或服务不可达，工厂会自动回退到东方财富数据源。
"""
from __future__ import annotations

import importlib
from datetime import datetime, timedelta
from typing import Dict, List

from app.core.models import ChartData, MinutePoint, Quote
from app.data.provider_base import DataProvider


def _xd(code: str) -> str:
    """600519.SH -> sh.600519"""
    c = code.strip().upper()
    if "." in c:
        num, mkt = c.split(".", 1)
        return ("sh." if mkt in ("SH", "SS") else "sz.") + num
    if c.startswith("SH"):
        return "sh." + c[2:]
    if c.startswith("SZ"):
        return "sz." + c[2:]
    return ("sh." if c[:1] in "569" else "sz.") + c


class XgQuantProvider(DataProvider):
    name = "xgquant"

    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self.client = None
        self._init_client()

    def _init_client(self) -> None:
        try:
            mod = importlib.import_module("xg_quant_backtrader_data.xg_quant_backtrader_data")
            cls = getattr(mod, "xg_quant_backtrader_data")
            self.client = cls(
                url=self.cfg.get("url", "127.0.0.1"),
                port=int(self.cfg.get("port", 8888)),
                user=self.cfg.get("user", ""),
                password=self.cfg.get("password", ""),
                auth_code=self.cfg.get("auth_code", ""),
            )
        except Exception:
            self.client = None

    @property
    def available(self) -> bool:
        return self.client is not None

    def _df(self, result):
        return self.client._to_dataframe(result)

    def fetch_quotes(self, codes: List[str]) -> Dict[str, Quote]:
        out: Dict[str, Quote] = {}
        for code in codes:
            try:
                df = self._df(self.client.get_mini_data_5(
                    stock=_xd(code),
                    start_date=(datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d"),
                    end_date=(datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"),
                    frequency="5", adjustflag="2",
                ))
                if df is None or df.empty:
                    raise ValueError("无数据")
                last = df.iloc[-1]
                price = float(last.get("close", 0) or 0)
                out[code] = Quote(code=code, price=price, change_pct=float(last.get("zdf", 0) or 0),
                                  time=str(last.get("date", ""))[-8:], status="ok")
            except Exception as e:
                out[code] = Quote(code=code, status="error", message=str(e)[:60])
        return out

    def fetch_indices(self, codes: List[str]) -> Dict[str, Quote]:
        out: Dict[str, Quote] = {}
        for code in codes:
            try:
                df = self._df(self.client.query_history_k_data_plus_index_d(
                    stock=_xd(code),
                    start_date=(datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d"),
                    end_date=(datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"),
                    frequency="d",
                ))
                if df is None or df.empty:
                    raise ValueError("无数据")
                last = df.iloc[-1]
                price = float(last.get("close", 0) or 0)
                prev = float(df.iloc[-2].get("close", price)) if len(df) > 1 else price
                chg = price - prev
                out[code] = Quote(code=code, name=code, price=price, prev_close=prev,
                                  change=chg, change_pct=(chg / prev * 100 if prev else 0),
                                  status="ok", time=datetime.now().strftime("%H:%M:%S"))
            except Exception as e:
                out[code] = Quote(code=code, status="error", message=str(e)[:60])
        return out

    def fetch_minutes(self, code: str) -> ChartData:
        try:
            df = self._df(self.client.get_mini_data_5(
                stock=_xd(code),
                start_date=datetime.now().strftime("%Y-%m-%d"),
                end_date=(datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"),
                frequency="5", adjustflag="2",
            ))
            if df is None or df.empty:
                raise ValueError("无分时数据")
            pts: List[MinutePoint] = []
            cum_vol = cum_amt = 0.0
            for _, row in df.iterrows():
                price = float(row.get("close", 0) or 0)
                vol = float(row.get("volume", 0) or 0)
                amt = float(row.get("amount", 0) or 0)
                cum_vol += vol
                cum_amt += amt
                avg = round((cum_amt / (cum_vol * 100)) if cum_vol > 0 else price, 3)
                t = str(row.get("date", ""))[-5:]
                pts.append(MinutePoint(time=t, price=price, avg=avg if avg > 0 else price, volume=vol))
            return ChartData(code=code, points=pts, status="ok")
        except Exception as e:
            return ChartData(code=code, status="error", message=str(e)[:80])

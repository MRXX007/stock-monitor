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


def fetch_sectors(kind: str = "industry", limit: int = 20, timeout: int = TIMEOUT) -> List[SectorItem]:
    """kind: industry 行业板块 / concept 概念板块，按涨跌幅降序。失败返回空列表，不抛异常。

    优先东方财富，失败自动回退腾讯板块榜单。
    """
    items = _fetch_eastmoney(kind, limit, timeout)
    if items:
        return items
    return _fetch_tencent(kind, limit=limit, timeout=timeout)


def fetch_sector_snapshot(kind: str = "industry", limit: int = 40,
                          timeout: int = TIMEOUT) -> List[SectorItem]:
    """热力图用快照：覆盖全市场板块，均衡保留涨幅前列与跌幅前列（红绿对照）。

    优先东方财富（涨/跌各取一页合并），失败回退腾讯全量翻页；按涨跌幅降序返回。
    """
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

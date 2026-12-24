"""全球标的实时行情：新浪 gb_ 美股 / int_ 全球指数 / hf_ 期货 -> Quote。

字段布局依据真实返回逐项核对（2026-12-22 实测）：
  gb_  名称,现价,涨跌幅%,时间,涨跌额,昨收?,...  —— 涨跌幅取字段2（权威）、
       涨跌额取字段4；昨收用 现价-涨跌额 反推（字段5并非昨收，直接用会算错）。
  int_ 名称,现价,涨跌额,涨跌幅%  —— 涨跌幅取字段3。
  hf_  现价,,买价,卖价,最高,最低,时间,昨收,开盘,...；昨收取字段7，
       涨跌幅 = (现价/昨收-1)*100。后缀必须大写（hf_gc 返回空）。

只依赖标准库 + core.models，供 failover 聚合层按代码前缀路由调用。
"""
from __future__ import annotations

import urllib.request
from typing import Dict, List

from app.core.models import Quote
from app.core.global_symbols import (
    INT_TO_TX, global_name, is_global_code,
)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TIMEOUT = 6
URL = "https://hq.sinajs.cn/list="


def _get(url: str, timeout: int) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Referer": "https://finance.sina.com.cn"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("gbk", "ignore")


def _num(fields: list, idx: int) -> float:
    try:
        return float(fields[idx])
    except (IndexError, ValueError, TypeError):
        return 0.0


def parse_line(line: str) -> Quote | None:
    """解析单行新浪行情为 Quote；无法解析返回 None。"""
    if '="' not in line:
        return None
    left, right = line.split('="', 1)
    code = left.strip()
    if "hq_str_" in code:
        code = code.split("hq_str_", 1)[1]
    body = right.rstrip('";\n')
    f = body.split(",")
    if not f or not any(x.strip() for x in f):
        return None

    if code.startswith("gb_"):
        price = _num(f, 1)
        if price <= 0:
            return None
        pct = _num(f, 2)
        change = _num(f, 4)
        prev = round(price - change, 4) if change else 0.0
        name = f[0].strip() if f else ""
        t = (f[3] if len(f) > 3 else "")[-8:]
        high, low = _num(f, 6), _num(f, 7)
        volume = _num(f, 10)          # 股（美股口径）
        amount = _num(f, 11)
    elif code.startswith("int_"):
        price = _num(f, 1)
        if price <= 0:
            return None
        change = _num(f, 2)
        pct = _num(f, 3)
        prev = round(price - change, 4) if change else 0.0
        name = f[0].strip() if f else ""
        t = ""
        high = low = 0.0
        volume = amount = 0.0
    elif code.startswith("hf_"):
        price = _num(f, 0)
        if price <= 0:
            return None
        prev = _num(f, 7)
        pct = ((price / prev - 1.0) * 100.0) if prev > 0 else 0.0
        change = price - prev if prev > 0 else 0.0
        name = (f[13].strip() if len(f) > 13 and f[13].strip() else "")
        t = f[6] if len(f) > 6 else ""
        high, low = _num(f, 4), _num(f, 5)
        volume = amount = 0.0
    else:
        return None

    # 环球指数统一用中文目录名（新浪返回英文名称，不利于盯盘）
    if code.startswith("int_") and global_name(code):
        name = global_name(code)
    elif not name:
        name = global_name(code) or code
    return Quote(
        code=code, name=name, price=price, prev_close=prev,
        high=high, low=low, change=round(change, 4),
        change_pct=round(pct, 2), volume=volume, amount=amount,
        decimals=2, time=str(t)[:8], status="ok",
    )


def fetch_global_quotes(codes: List[str], timeout: int = TIMEOUT) -> Dict[str, Quote]:
    """批量取全球标的行情。返回 {code: Quote}，失败代码带 status='error'。"""
    codes = [str(c).strip() for c in codes if is_global_code(c)]
    if not codes:
        return {}
    out: Dict[str, Quote] = {}
    try:
        raw = _get(URL + ",".join(codes), timeout)
    except Exception as e:
        for code in codes:
            out[code] = Quote(code=code, status="error", message=str(e)[:60])
        return out
    for line in raw.splitlines():
        q = parse_line(line)
        if q is not None:
            out[q.code] = q
    # 新浪仅覆盖部分环球指数，其余由东财 100.<CODE> / 腾讯补齐
    missing_int = [c for c in codes if c.startswith("int_")
                   and (c not in out or getattr(out[c], "status", "") != "ok")]
    if missing_int:
        try:
            from app.data.eastmoney import EastmoneyProvider
            em = EastmoneyProvider().fetch_indices(missing_int)
            for code in missing_int:
                q = em.get(code)
                if q is not None and q.status == "ok" and q.price > 0:
                    if global_name(code):
                        q.name = global_name(code)
                    out[code] = q
        except Exception:
            pass
    missing_int = [c for c in missing_int
                   if c not in out or getattr(out[c], "status", "") != "ok"]
    if missing_int:
        _fill_from_tencent(missing_int, out)
    for code in codes:
        if code not in out:
            out[code] = Quote(code=code, name=global_name(code), status="error",
                              message="暂无该标的行情")
        elif getattr(out[code], "status", "") == "ok" and global_name(code) and not code.startswith("int_"):
            out[code].name = global_name(code)
    return out


def _fill_from_tencent(codes: List[str], out: Dict[str, Quote]) -> None:
    """腾讯全球指数兜底（东财突发限流时保证主要指数可用）。"""
    tx_codes = [INT_TO_TX[c] for c in codes if c in INT_TO_TX]
    if not tx_codes:
        return
    try:
        import urllib.parse
        url = "https://qt.gtimg.cn/q=" + ",".join(tx_codes)
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Referer": "https://gu.qq.com/"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("gbk", "ignore")
        by_tx = {}
        for line in raw.splitlines():
            if '="' not in line:
                continue
            key = line.split("=")[0].replace("v_", "").strip()
            f = line.split('="', 1)[1].rstrip('";\n').split("~")
            if len(f) > 32 and f[3]:
                by_tx[key] = f
        for code in codes:
            sym = INT_TO_TX.get(code)
            f = by_tx.get(sym)
            if not f:
                continue
            price = _num(f, 3)
            prev = _num(f, 4)
            if price <= 0:
                continue
            change = _num(f, 31)
            pct = _num(f, 32)
            out[code] = Quote(
                code=code, name=global_name(code) or f[1].strip() or code,
                price=price, prev_close=prev, high=_num(f, 33), low=_num(f, 34),
                change=change, change_pct=pct, decimals=2, status="ok",
            )
    except Exception:
        pass


def _fetch_tx_sector_quotes(wanted: List[str], timeout: int) -> Dict[str, Quote]:
    """腾讯板块指数（pt.XXXX）批量行情：行业 hy + 概念 gn 排行榜。"""
    out: Dict[str, Quote] = {}
    try:
        import json
        import urllib.parse
        for bt in ("hy", "gn"):
            for offset in (0, 200, 400, 600, 800):
                url = ("https://proxy.finance.qq.com/cgi/cgi-bin/rank/pt/getRank?"
                       + urllib.parse.urlencode({
                           "board_type": bt, "sort_type": "price", "direct": "down",
                           "offset": str(offset), "count": "200",
                       }))
                req = urllib.request.Request(url, headers={
                    "User-Agent": UA, "Referer": "https://gu.qq.com/"})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    rows = ((json.loads(resp.read().decode("utf-8", "ignore"))
                             .get("data") or {}).get("rank_list") or [])
                for d in rows:
                    raw = str(d.get("code") or "").lower()
                    code = "pt." + (raw[2:] if raw.startswith("pt") else raw)
                    if code not in wanted or code in out:
                        continue
                    try:
                        price = float(d.get("zxj") or 0)
                        chg = float(d.get("zd") or 0)
                        pct = float(d.get("zdf") or 0)
                    except (TypeError, ValueError):
                        continue
                    if price <= 0:
                        continue
                    out[code] = Quote(
                        code=code, name=global_name(code) or str(d.get("name") or ""),
                        price=price, prev_close=round(price - chg, 2),
                        change=chg, change_pct=pct, decimals=2, status="ok",
                    )
                if len(rows) < 200 or all(c in out for c in wanted):
                    break
            if all(c in out for c in wanted):
                break
    except Exception:
        pass
    return out


def fetch_sector_index_quotes(codes: List[str], timeout: int = TIMEOUT) -> Dict[str, Quote]:
    """板块指数批量行情：东财 bk.XXXX + 腾讯 pt.XXXX。"""
    wanted_bk = [c for c in codes if c.startswith("bk.")]
    wanted_pt = [c for c in codes if c.startswith("pt.")]
    out: Dict[str, Quote] = {}
    if wanted_pt:
        out.update(_fetch_tx_sector_quotes(wanted_pt, timeout))
        for code in wanted_pt:
            if code not in out:
                out[code] = Quote(code=code, name=global_name(code), status="error",
                                  message="板块行情暂不可用")
    wanted = wanted_bk
    if not wanted:
        return out
    try:
        from app.data.eastmoney import EastmoneyProvider
        em = EastmoneyProvider(timeout=timeout)
        part = em.fetch_indices(wanted)
        for code, q in part.items():
            if q.status == "ok" and q.price > 0:
                if global_name(code):
                    q.name = global_name(code)
                out[code] = q
    except Exception:
        pass
    # ulist 偶发限流时，回退 clist 分页拉取全量板块列表
    missing = [c for c in wanted if c not in out]
    if missing:
        try:
            import urllib.parse
            from app.data.eastmoney import _http_get
            for fs, pages in (("m:90 t:2 f:!50", 5), ("m:90 t:3 f:!50", 6)):
                for pn in range(1, pages + 1):
                    url = ("https://push2.eastmoney.com/api/qt/clist/get?"
                           + urllib.parse.urlencode({
                               "pn": str(pn), "pz": "100", "po": "1", "np": "1",
                               "fltt": "2", "invt": "2", "fid": "f3", "fs": fs,
                               "fields": "f12,f14,f2,f3,f4,f18",
                           }))
                    diffs = (_http_get(url).get("data") or {}).get("diff") or []
                    for d in diffs:
                        raw_code = str(d.get("f12") or "").lower()
                        code = "bk." + (raw_code[2:] if raw_code.startswith("bk") else raw_code)
                        if code not in missing:
                            continue
                        try:
                            price = float(d.get("f2") or 0)
                            pct = float(d.get("f3") or 0)
                            chg = float(d.get("f4") or 0)
                            prev = float(d.get("f18") or 0)
                        except (TypeError, ValueError):
                            continue
                        if price <= 0:
                            continue
                        out[code] = Quote(
                            code=code, name=global_name(code) or str(d.get("f14") or ""),
                            price=price, prev_close=prev or round(price - chg, 2),
                            change=chg, change_pct=pct, decimals=2, status="ok",
                        )
                    if all(c in out for c in wanted):
                        break
                if all(c in out for c in wanted):
                    break
        except Exception:
            pass
    for code in wanted:
        if code not in out:
            out[code] = Quote(code=code, name=global_name(code), status="error",
                              message="板块行情暂不可用")
    return out

"""市场要闻抓取：东方财富 7×24 快讯 + 要闻列表，新浪滚动新闻兜底。

输出统一为 NewsItem(title, time, url, level, source)：
  level = "heavy"（重磅）/ "important"（重要）
按关键词与来源标签自动分级，供窗口底部滚动条播放。
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import List

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TIMEOUT = 6

HEAVY_KEYWORDS = (
    "重磅", "突发", "紧急", "国务院", "央行", "证监会", "金融监管", "财政部",
    "发改委", "中央", "降准", "降息", "加息", "关税", "制裁", "美联储",
    "特朗普", "战争", "停火", "暴涨", "暴跌", "熔断", "救市", "政策",
    "A股", "证监会", "IPO", "印花税", "两会", "政治局",
)


@dataclass
class NewsItem:
    title: str
    time: str = ""
    url: str = ""
    level: str = "important"       # heavy / important
    source: str = ""


def classify_news(title: str, title_color=0) -> str:
    """重磅/重要分级：titleColor 非 0 或命中重磅关键词 → heavy。"""
    title = str(title or "")
    try:
        if int(title_color or 0) != 0:
            return "heavy"
    except (TypeError, ValueError):
        pass
    if any(k in title for k in HEAVY_KEYWORDS):
        return "heavy"
    return "important"


def parse_eastmoney_fast(payload: dict, limit: int = 20) -> List[NewsItem]:
    out: List[NewsItem] = []
    items = ((payload or {}).get("data") or {}).get("fastNewsList") or []
    for it in items:
        title = str(it.get("title") or "").strip()
        if not title:
            summary = str(it.get("summary") or "").strip()
            if summary.startswith("【") and "】" in summary:
                title = summary[1:summary.index("】")]
        if not title:
            continue
        code = str(it.get("code") or "")
        url = f"https://finance.eastmoney.com/a/{code}.html" if code.isdigit() and len(code) >= 10 else ""
        out.append(NewsItem(
            title=title, time=str(it.get("showTime") or "")[11:16] or str(it.get("showTime") or ""),
            url=url, level=classify_news(title, it.get("titleColor", 0)), source="7x24快讯",
        ))
        if len(out) >= limit:
            break
    return out


def parse_eastmoney_list(payload: dict, limit: int = 12) -> List[NewsItem]:
    out: List[NewsItem] = []
    items = ((payload or {}).get("data") or {}).get("list") or []
    for it in items:
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        out.append(NewsItem(
            title=title,
            time=str(it.get("showTime") or "")[11:16] or str(it.get("showTime") or ""),
            url=str(it.get("uniqueUrl") or it.get("url") or ""),
            level=classify_news(title), source=str(it.get("mediaName") or "要闻"),
        ))
        if len(out) >= limit:
            break
    return out


def parse_sina(payload: dict, limit: int = 15) -> List[NewsItem]:
    out: List[NewsItem] = []
    items = ((payload or {}).get("result") or {}).get("data") or []
    for it in items:
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        ts = it.get("ctime")
        try:
            import datetime as _dt
            t = _dt.datetime.fromtimestamp(int(ts)).strftime("%H:%M")
        except Exception:
            t = ""
        out.append(NewsItem(title=title, time=t, url=str(it.get("url") or ""),
                            level=classify_news(title), source="新浪财经"))
        if len(out) >= limit:
            break
    return out


def _get_json(url: str, referer: str = "https://finance.eastmoney.com/", timeout: int = TIMEOUT) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": referer})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    return json.loads(raw)


def fetch_news(limit: int = 24, timeout: int = TIMEOUT) -> List[NewsItem]:
    """依次尝试东财快讯、东财要闻、新浪滚动；任意可用即合并返回。"""
    out: List[NewsItem] = []
    seen = set()

    def extend(items: List[NewsItem]) -> None:
        for it in items:
            if it.title in seen:
                continue
            seen.add(it.title)
            out.append(it)

    # 1) 7x24 快讯（时效最强）
    try:
        url = ("https://np-weblist.eastmoney.com/comm/web/getFastNewsList?"
               + urllib.parse.urlencode({
                   "client": "web", "biz": "web_724", "fastColumn": "102",
                   "sortEnd": "", "pageSize": str(min(30, max(limit, 10))),
                   "req_trace": "stockmonitor",
               }))
        extend(parse_eastmoney_fast(_get_json(url), limit=limit))
    except Exception:
        pass

    # 2) 要闻列表（补充深度/重磅）
    if len(out) < limit:
        try:
            url = ("https://np-listapi.eastmoney.com/comm/web/getNewsByColumns?"
                   + urllib.parse.urlencode({
                       "client": "web", "biz": "web_news_col", "column": "350",
                       "order": "1", "needInteractData": "0", "page_index": "1",
                       "page_size": "12", "req_trace": "stockmonitor",
                   }))
            extend(parse_eastmoney_list(_get_json(url), limit=max(4, limit // 2)))
        except Exception:
            pass

    # 3) 新浪滚动兜底
    if not out:
        try:
            url = ("https://feed.mix.sina.com.cn/api/roll/get?"
                   + urllib.parse.urlencode({
                       "pageid": "153", "lid": "2516", "num": str(min(20, limit)), "page": "1",
                   }))
            extend(parse_sina(_get_json(url, referer="https://finance.sina.com.cn/"), limit=limit))
        except Exception:
            pass
    return out[:limit]

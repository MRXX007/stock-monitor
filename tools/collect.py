"""每日数据采集脚本（无自动下单）：把行情/快讯落盘到 collector，供后续回测积累样本。

用法：
  python tools/collect.py --codes 600519.SH,000858.SZ --date 2026-12-18
  python tools/collect.py --source tencent --codes 600519.SH --date 2026-12-18

数据源（--source）：
  auto（默认）→ FailoverProvider 多源热备（东财限流时自动切腾讯）
  eastmoney / tencent → 指定单源
失败原因分类：限流/接口/字段/路径/异常，逐条记录，不静默。

数据不足时脚本会打印"仅实时辅助，无跨日统计验证"，不伪造统计结论。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import Config, app_dir
from app.data.collector import DataCollector, CollectionScope
from app.data.eastmoney import EastmoneyProvider
from app.data.news import fetch_news
from app.data.provider_factory import create_provider
from app.data.tencent import TencentProvider


def make_provider(source: str, config=None):
    if source == "auto":
        return create_provider(config or Config())
    if source == "tencent":
        return TencentProvider()
    if source == "eastmoney":
        return EastmoneyProvider()
    raise ValueError(f"未知数据源：{source}")


def classify_failure(chart, exc=None) -> str:
    """失败原因分类（限流/接口/字段/路径/异常），便于降级决策。"""
    if exc is not None:
        name = type(exc).__name__
        if "Timeout" in name or "Connection" in name:
            return "接口/连接"
        return f"异常/{name}"
    msg = str(getattr(chart, "message", "") or "")
    code = str(getattr(chart, "status", "") or "")
    if not getattr(chart, "points", None):
        if any(k in msg for k in ("限流", "频繁", "429", "Remote end closed", "连接")):
            return "限流"
        if "字段" in msg or "field" in msg.lower():
            return "字段"
        if not code or code == "error":
            return "接口/空数据"
        return "接口"
    return "ok"


def collect_day(codes, trade_date, with_news=True, index_codes=(), db_path=None,
                source="auto", scope: CollectionScope | None = None):
    store = DataCollector(db_path or os.path.join(app_dir(), "market_data.db"))
    config = Config()
    provider = make_provider(source, config)
    scope = scope or CollectionScope()
    # CLI 显式 --codes/--index 视为用户指定的自选+持仓+候选池，纳入允许范围；
    # 守卫的目的是防止"全市场无限制抓取"，不是拒绝显式标的。
    scope.candidates = list(dict.fromkeys(list(scope.candidates) + list(codes) + list(index_codes)))
    allowed, why = scope.guard(list(codes) + list(index_codes))
    if not allowed:
        print(f"[范围守卫告警] {why}；仅采允许范围内的标的")
        codes = [c for c in codes if c in scope.allowed_codes()]
        index_codes = [c for c in index_codes if c in scope.allowed_codes()]

    summary = []
    for code in codes:
        reason = "ok"
        try:
            t0 = time.time()
            chart = provider.fetch_minutes(code)
            latency_ms = (time.time() - t0) * 1000.0  # 真实采集延迟
            pts = chart.points or []
            reason = classify_failure(chart)
            r = store.ingest_minutes(
                code, pts, trade_date=trade_date, kind="stock",
                source=getattr(provider, "name", source), mark_gap=bool(pts),
                latency_ms=latency_ms,
            )
            if not pts:
                store.mark_gap(code, trade_date, kind="stock", expected=240, actual=0,
                               note=f"分时抓取失败：{reason} {chart.message or ''}"[:200])
            summary.append({"code": code, "points": len(pts), "reason": reason,
                            "latency_ms": round(latency_ms, 1), **r.to_dict()})
        except Exception as exc:
            reason = classify_failure(None, exc)
            store.mark_gap(code, trade_date, kind="stock", expected=240, actual=0,
                           note=f"采集异常：{reason}")
            summary.append({"code": code, "points": 0, "reason": reason, "error": True})

    for idx in index_codes:
        try:
            chart = provider.fetch_minutes(idx)
            pts = chart.points or []
            store.ingest_minutes(idx, pts, trade_date=trade_date, kind="index",
                                 source=getattr(provider, "name", source), mark_gap=bool(pts))
            if not pts:
                store.mark_gap(idx, trade_date, kind="index", expected=240, actual=0,
                               note=f"指数分时失败：{classify_failure(chart)}")
        except Exception as exc:
            store.mark_gap(idx, trade_date, kind="index", expected=240, actual=0,
                           note=f"指数采集异常：{classify_failure(None, exc)}")

    if with_news:
        try:
            items = []
            for n in fetch_news(limit=30):
                items.append({
                    "publish_ts": time.time(), "publish_time": n.time,
                    "title": n.title, "source": n.source, "url": n.url,
                    "level": n.level, "related": [],
                })
            store.ingest_news(items)
        except Exception:
            pass
    return store, summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="600519.SH,000858.SZ,300750.SZ")
    ap.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    ap.add_argument("--index", default="000001.SH")
    ap.add_argument("--source", default="auto", choices=("auto", "eastmoney", "tencent"))
    ap.add_argument("--no-news", action="store_true")
    ap.add_argument("--db", default="")
    args = ap.parse_args()
    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    idxs = [c.strip() for c in args.index.split(",") if c.strip()]
    store, summary = collect_day(
        codes, args.date, with_news=not args.no_news,
        index_codes=idxs, db_path=args.db or None, source=args.source,
    )
    ok = sum(1 for x in summary if x.get("points", 0) > 0)
    fail = len(summary) - ok
    print("=== 采集结果 ===")
    for x in summary:
        print(f"{x['code']}: points={x['points']} reason={x['reason']} inserted={x.get('inserted',0)}")
    print(f"成功 {ok} / 失败 {fail}（标的）")
    if fail:
        from collections import Counter
        print("失败原因分布:", dict(Counter(x["reason"] for x in summary if x.get("points", 0) == 0)))
        print("降级建议: 用 --source tencent 换源；或降频、只采自选+持仓+候选池")
    print("=== 数据充分性 ===")
    for code in codes:
        s = store.sufficiency(code)
        print(code, s.note)
    print("=== 存储状态 ===")
    print(store.status())
    print("提示：以上为技术面数据采集，仅实时辅助，无跨日统计验证；不构成投资建议。")


if __name__ == "__main__":
    main()

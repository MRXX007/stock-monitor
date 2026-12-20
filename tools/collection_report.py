"""采集健康检查：断流率 / 延迟 / 覆盖率 / 标的数 + 阈值告警（只提示，不自动修）。

用法：python tools/collection_report.py --db market_data.db [--days 30]

告警阈值（可通过参数覆盖）：
  - 断流率 > 10% → 告警
  - 平均延迟 > 3000ms → 告警
  - 覆盖交易日不足 → 提示"数据不足，仅实时辅助"

告警只输出文字，不修改数据、不自动补采（遵守"只提示不自动修"）。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.data.collector import DataCollector


def report(store: DataCollector, days: int = 30,
           gap_rate_warn: float = 0.10, latency_warn_ms: float = 3000.0) -> dict:
    st = store.status()
    gaps = store.stream_status()
    lat = store.collect_latency(limit=200)
    latencies = sorted(x["latency_ms"] for x in lat if x.get("latency_ms"))
    coverage = store.sufficiency(min_days=days)
    total_days = max(1, coverage.days)
    gap_rate = round(len(gaps) / total_days, 3)
    avg_lat = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
    max_lat = max(latencies) if latencies else 0.0

    # 标的数：从分钟库 DISTINCT code
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(store.db_path)) as conn:
        try:
            symbols = conn.execute("SELECT COUNT(DISTINCT code) FROM minutes").fetchone()[0]
        except Exception:
            symbols = 0

    # 源切换次数与成功率：从 collect_log 读（按 ingested_at 排序，source 变化计数）
    source_switches = 0
    success_rate = 0.0
    with closing(sqlite3.connect(store.db_path)) as conn:
        try:
            logs = conn.execute(
                "SELECT source,bars,ingested_at FROM collect_log ORDER BY ingested_at"
            ).fetchall()
            prev = None
            for src, bars, _ in logs:
                if prev is not None and src and src != prev:
                    source_switches += 1
                if src:
                    prev = src
            if logs:
                success_rate = round(sum(1 for _, b, _ in logs if (b or 0) > 0) / len(logs), 4)
        except Exception:
            pass
    p50 = latencies[int(len(latencies) * 0.5)] if latencies else 0.0
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else 0.0

    alerts = []
    if gap_rate > gap_rate_warn:
        alerts.append(f"⚠ 断流率 {gap_rate:.1%} 超阈值 {gap_rate_warn:.1%}（只提示，不自动修）")
    if avg_lat > latency_warn_ms:
        alerts.append(f"⚠ 平均延迟 {avg_lat:.0f}ms 超阈值 {latency_warn_ms:.0f}ms（只提示，不自动修）")
    if not coverage.sufficient:
        alerts.append("⚠ 数据不足，仅实时辅助，无跨日统计验证（只提示，不自动修）")

    return {
        "minute_rows": st["minute_rows"],
        "news_rows": st["news_rows"],
        "trading_days": st["trading_days"],
        "symbols": symbols,
        "coverage_days": coverage.days,
        "coverage_sufficient": coverage.sufficient,
        "stream_gap_events": len(gaps),
        "stream_gap_rate": gap_rate,
        "avg_latency_ms": avg_lat,
        "p50_latency_ms": round(p50, 1),
        "p95_latency_ms": round(p95, 1),
        "max_latency_ms": max_lat,
        "source_switches": source_switches,
        "success_rate": success_rate,
        "alerts": alerts,
        "healthy": not alerts,
        "note": "采集健康检查，只提示不自动修；不构成投资建议",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--gap-rate-warn", type=float, default=0.10)
    ap.add_argument("--latency-warn-ms", type=float, default=3000.0)
    args = ap.parse_args()
    import json
    r = report(DataCollector(args.db), args.days, args.gap_rate_warn, args.latency_warn_ms)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    if r["alerts"]:
        for a in r["alerts"]:
            print(a)
    print("提示：采集健康检查，不构成投资建议。")


if __name__ == "__main__":
    main()

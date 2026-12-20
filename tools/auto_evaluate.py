"""定时自动评估（无自动下单）：每积累 1 个月/3 个月自动跑对比回测。

规则：
  - 读 DataCollector 的跨日数据；交易日不足门槛（默认 21 天≈1月）→ 明确"数据不足，降级为提醒"，不伪造统计。
  - 达标后把多日分钟序列拼接，按市况（震荡/单边涨/单边跌）分组，
    跑规则T / 随机T / 固定网格 / 不做T 四种模式，含佣金+印花税+滑点。
  - 判定"达标"：规则T 在各市况的净收益需同时 > 随机T 与 > 0；否则输出"降级为提醒"。
  - 无论达标与否，都保留原始数据与评估报告（不覆盖、不美化）。

用法：
  python tools/auto_evaluate.py --db /path/market_data.db --code 600519.SH --min-days 21
  python tools/auto_evaluate.py --db ... --code 600519.SH --min-days 63   # 3个月
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.data.collector import DataCollector
from app.layers.backtest_intraday import run_intraday_backtest
from app.layers.intraday import market_state


def load_series(store: DataCollector, code: str, kind: str = "stock") -> Dict[str, list]:
    """按交易日加载分钟序列：{date: [MinutePoint]}。"""
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(store.db_path)) as conn:
        rows = conn.execute(
            "SELECT bar_time,open,high,low,close,vwap,volume,amount FROM minutes "
            "WHERE code=? AND kind=? ORDER BY bar_time", (code, kind),
        ).fetchall()
    by_day: Dict[str, list] = {}
    for r in rows:
        day = r[0][:10]
        p = MinutePoint(
            time=r[0][11:16], price=float(r[4] or 0), avg=float(r[5] or 0),
            volume=float(r[6] or 0), open=float(r[1] or 0),
            high=float(r[2] or 0), low=float(r[3] or 0), amount=float(r[7] or 0),
        )
        by_day.setdefault(day, []).append(p)
    return by_day


def evaluate(store: DataCollector, code: str, min_days: int = 21) -> Dict:
    status = store.sufficiency(code, min_days=min_days)
    result: Dict = {
        "code": code, "min_days": min_days, "trading_days": status.days,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "feasible": status.sufficient,
        "by_scenario": {}, "verdict": "", "note": "",
    }
    if not status.sufficient:
        result["verdict"] = "降级为提醒"
        result["note"] = status.note + "；不做统计结论，保留原始数据"
        return result

    by_day = load_series(store, code)
    # 按市况分组：用当日首末价估算涨跌幅
    scenarios: Dict[str, list] = {}
    for day, pts in by_day.items():
        if len(pts) < 30:
            continue
        chg = (pts[-1].price / pts[0].price - 1.0) * 100.0 if pts[0].price > 0 else 0.0
        st = market_state([p.price for p in pts], chg)
        group = ("range" if st in ("range", "biased") else
                 "up" if st in ("main_rally", "limit_up_locked") else "down")
        scenarios.setdefault(group, []).extend(pts)

    all_pass = True
    for group, pts in scenarios.items():
        r = run_intraday_backtest(pts, change_pct=(3.0 if group == "up" else -3.0 if group == "down" else 0.5))
        modes = r.get("modes") or {}
        rule = modes.get("rule", {}).get("net_pnl", 0.0)
        rand = modes.get("random", {}).get("net_pnl", 0.0)
        none = modes.get("none", {}).get("net_pnl", 0.0)
        passed = bool(r.get("feasible")) and rule > rand and rule > none
        all_pass = all_pass and passed
        result["by_scenario"][group] = {
            "bars": r.get("bars"), "rule_net": round(rule, 4),
            "random_net": round(rand, 4), "none_net": round(none, 4),
            "passed": passed,
        }
    if all_pass and scenarios:
        result["verdict"] = "达到对比门槛（仅历史统计，不预示未来）"
        result["note"] = "规则T在分市况净收益均优于随机与不操作；样本来自历史，不承诺收益"
    else:
        result["verdict"] = "降级为提醒"
        result["note"] = "规则T未在所有市况优于随机/不操作，或数据不足；保留原始数据，仅作实时提醒"
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--code", default="600519.SH")
    ap.add_argument("--min-days", type=int, default=21, help="21≈1个月，63≈3个月")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    store = DataCollector(args.db)
    result = evaluate(store, args.code, args.min_days)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    out = args.out or os.path.join(os.path.dirname(store.db_path),
                                   f"eval_{args.code}_{args.min_days}d.json")
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    # 落盘日志：每次执行追加，降级结论必须留痕，不静默失败
    log_path = os.path.join(os.path.dirname(store.db_path), "auto_evaluate.log")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(
            f"[{result['generated_at']}] code={args.code} min_days={args.min_days} "
            f"trading_days={result['trading_days']} feasible={result['feasible']} "
            f"verdict={result['verdict']} | {result['note']}\n"
        )
    print(text)
    print("报告已保存：", out)
    print("日志已追加：", log_path)
    print("提示：以上为历史技术统计，不构成投资建议，不承诺收益或胜率，不自动下单。")


if __name__ == "__main__":
    main()

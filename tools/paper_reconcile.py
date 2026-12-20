"""纸面对账：按事后行情回填模拟盈亏（纯计算，无下单 / 不改原始 paper.jsonl）。

用法：
  python tools/paper_reconcile.py --paper paper.jsonl --db market_data.db --horizon 5 --out reconcile.jsonl

逻辑：
  - 读纸面记录（每条含 data_time / 方向 / 参考价 / 成本 / 过期状态）。
  - 从 collector 分钟库取该 code 在 data_time 之后 horizon 根的价格。
  - 正T：低吸后高抛，模拟盈亏 = (事后价-参考价)/参考价 - 成本；
    反T：高抛后接回，模拟盈亏 = (参考价-事后价)/参考价 - 成本。
  - 判断止损/回补：若期间最大反向波动超过 stop_pct 则标记"触发止损/回补"。
  - 结果写单独文件，原始 paper.jsonl 不修改（审计原则）。
  - 明确 simulated=True，不自动下单；样本不足不外推为有效。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

STOP_PCT = 0.3  # 与 TConfig.stop_pct 一致（失败止损/回补阈值）


def load_paper(path: str) -> list:
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    return out


def future_prices(db_path: str, code: str, data_time: str, horizon: int,
                  direction: str) -> dict:
    """从分钟库取 data_time 之后 horizon 根价格与极值。"""
    if not os.path.exists(db_path):
        return {}
    with closing(sqlite3.connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT bar_time,close,high,low FROM minutes "
            "WHERE code=? AND bar_time>? ORDER BY bar_time LIMIT ?",
            (code, data_time, horizon),
        ).fetchall()
    if not rows:
        return {}
    prices = [r[1] for r in rows]
    highs = [r[2] or r[1] for r in rows]
    lows = [r[3] or r[1] for r in rows]
    return {"prices": prices, "high": max(highs), "low": min(lows),
            "last": prices[-1], "bars": len(prices)}


def reconcile(records: list, db_path: str, horizon: int) -> list:
    out = []
    for rec in records:
        if not rec.get("enabled"):
            continue
        fp = future_prices(db_path, rec.get("code", ""), rec.get("data_time", ""),
                           horizon, rec.get("kind", ""))
        entry = float(rec.get("price") or 0)
        if not fp or entry <= 0:
            out.append({**rec, "backfilled": False,
                        "note": "事后行情不足，无法对账（不伪造）"})
            continue
        direction = rec.get("kind", "")
        cost_pct = float(rec.get("cost_bps") or 0) / 100.0
        if direction == "positive_t":
            gross = (fp["last"] / entry - 1.0) * 100.0
            worst = (fp["low"] / entry - 1.0) * 100.0  # 最大反向：向下
        else:  # reverse_t
            gross = (1.0 - fp["last"] / entry) * 100.0
            worst = (1.0 - fp["high"] / entry) * 100.0  # 最大反向：向上
        net = gross - cost_pct
        stopped = worst <= -STOP_PCT
        result = "stopped" if stopped else ("win" if net > 0 else "loss")
        out.append({
            **rec, "backfilled": True, "horizon_bars": fp["bars"],
            "future_last": round(fp["last"], 4),
            "gross_pct": round(gross, 3), "net_pct": round(net, 3),
            "worst_adverse_pct": round(worst, 3),
            "stopped": stopped, "result": result,
            "simulated": True,
            "note": "事后对账，纸面模拟，非真实交易，不自动下单",
        })
    return out


MIN_SAMPLES = 30  # 样本<30笔不做胜率结论，只记录


def summary(results: list) -> dict:
    done = [r for r in results if r.get("backfilled")]
    wins = [r for r in done if r.get("result") == "win"]
    losses = [r for r in done if r.get("result") == "loss"]
    stopped = [r for r in done if r.get("stopped")]
    gross_win = sum(r["gross_pct"] for r in wins)
    gross_loss = abs(sum(r["gross_pct"] for r in losses))
    cost_sum = sum(float(r.get("cost_bps") or 0) / 100.0 for r in done)
    enough = len(done) >= MIN_SAMPLES
    # 样本不足时仍输出原始计数，但明确标注"不作结论"，防止误读为有效胜率
    return {
        "records": len(results), "backfilled": len(done),
        "sample_enough": enough,
        "min_samples": MIN_SAMPLES,
        "win_rate": round(len(wins) / len(done), 4) if done else 0.0,
        "win_rate_conclusion": (f"胜率={len(wins)}/{len(done)}"
                                if enough else "样本不足30笔，不做胜率结论，仅记录"),
        "profit_factor": round(gross_win / gross_loss, 4) if gross_loss else 0.0,
        "avg_net_pct": round(sum(r["net_pct"] for r in done) / len(done), 3) if done else 0.0,
        "cost_pct_total": round(cost_sum, 3),
        "stopped_count": len(stopped),
        "stopped_rate": round(len(stopped) / len(done), 4) if done else 0.0,
        "note": ("纸面模拟统计；" +
                 ("样本达到30笔，统计仅供研究不构成投资建议" if enough
                  else "样本不足30笔，只记录不外推为有效；不构成投资建议")),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", default="paper.jsonl")
    ap.add_argument("--db", default="market_data.db")
    ap.add_argument("--horizon", type=int, default=5)
    ap.add_argument("--out", default="reconcile.jsonl")
    args = ap.parse_args()
    recs = load_paper(args.paper)
    res = reconcile(recs, args.db, args.horizon)
    with open(args.out, "w", encoding="utf-8") as f:
        for r in res:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(summary(res), ensure_ascii=False, indent=2))
    print("对账结果已保存：", args.out, "（原始 paper.jsonl 未修改）")
    print("提示：纸面模拟，不构成投资建议，不承诺收益或胜率，不自动下单。")


if __name__ == "__main__":
    main()

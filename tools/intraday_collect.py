"""盘中实时采集 + 纸面记录（无自动下单）：交易时段内按配置范围采集分钟bar，
同步调用做T辅助，把有效提示写入 paper.jsonl。

用法（由定时任务每5分钟触发，或手动运行）：
  python tools/intraday_collect.py [--config config.json] [--db market_data.db] [--force]

设计：
  - 交易时段：09:30-11:30、13:00-15:00（非交易时段直接退出，不做无效采集）。
  - 范围：从 config.collection 读（自选/持仓/候选池/指数/板块），不依赖临时 --codes。
  - 持久化：按交易日写入 market_data.db（INSERT OR IGNORE，不覆盖历史）。
  - 做T辅助：调用 live_t；**只有配置了底仓股数的持仓才会产生有效提示**
    （无底仓不提示，符合 T+1 与风控约束）。
  - 断流/限流：FailoverProvider 自动切源并记录；失败只记 gap，不伪造。
  - 纸面记录：有效提示写 paper.jsonl，simulated=True，无下单指令。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import Config, app_dir
from app.data.collector import DataCollector, CollectionScope
from app.data.provider_factory import create_provider
from app.layers.live_t import LiveTEngine
from app.layers.paper_trade import PaperTradeLog

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MORNING = (9 * 60 + 30, 11 * 60 + 30)
AFTERNOON = (13 * 60, 15 * 60)

# 未触发原因分类（纯文本映射，仅用于可观测统计，不参与任何准入判断）
NO_HINT_CATEGORIES = {
    "净边际不足": ("净边际", "未覆盖成本", "成本", "不触发提示"),
    "单边行情": ("单边", "主升", "涨停", "跌停"),
    "无底仓": ("底仓", "停牌", "ST"),
    "次数上限": ("次数", "上限"),
    "断流延迟": ("断流", "延迟", "过期"),
    "信号未触发": ("未触发", "未确认", "冷却", "震荡"),
}


def classify_no_hint(reason: str) -> str:
    """把做T提示的 reason 映射为未触发原因分类；空/none 归一为"信号未触发"。"""
    text = str(reason or "")
    for cat, kws in NO_HINT_CATEGORIES.items():
        if any(k in text for k in kws):
            return cat
    return "信号未触发"


def in_trading_session(now: dt.datetime | None = None) -> bool:
    """是否处于交易时段（09:30-11:30 / 13:00-15:00，周一至周五）。"""
    now = now or dt.datetime.now()
    if now.weekday() >= 5:
        return False
    m = now.hour * 60 + now.minute
    return MORNING[0] <= m <= MORNING[1] or AFTERNOON[0] <= m <= AFTERNOON[1]


def build_scope(config: Config) -> CollectionScope:
    c = config.get("collection", {}) or {}
    return CollectionScope(
        watchlist=list(config.watchlist()) if c.get("use_watchlist", True) else [],
        holdings=list(config.get("holdings", []) or []) if c.get("use_holdings", True) else [],
        candidates=list(c.get("candidates", []) or []),
        core_indices=[],  # 指数在 config.indices 中，单独处理（格式 sh.000001 需转换）
        sectors=list(c.get("sectors", []) or []),
        max_candidates=100,
        max_symbols=int(c.get("max_symbols", 120)),
    )


def run_once(config: Config, db_path: str, *, force: bool = False) -> dict:
    now = dt.datetime.now()
    if not force and not in_trading_session(now):
        return {"ok": False, "skipped": True,
                "reason": f"非交易时段 {now:%H:%M}（交易时段 09:30-11:30/13:00-15:00）"}
    trade_date = now.strftime("%Y-%m-%d")
    store = DataCollector(db_path)
    scope = build_scope(config)
    codes = scope.allowed_codes()
    provider = create_provider(config)
    paper = PaperTradeLog(os.path.join(os.path.dirname(db_path), "paper.jsonl"))
    diag_path = os.path.join(os.path.dirname(db_path), "hint_diagnostics.jsonl")
    live = LiveTEngine()
    # 真实涨跌幅：从 provider 实时快照取（用于市场状态判定，避免首末价估算失真）
    try:
        quotes = provider.fetch_quotes(codes) or {}
    except Exception:
        quotes = {}

    # 底仓股数：仅对明确配置了股数的持仓才允许做T提示（无底仓不提示）
    base_cfg = (config.get("collection", {}) or {}).get("base_shares", {}) or {}
    results = []
    for code in codes:
        try:
            t0 = time.time()
            chart = provider.fetch_minutes(code)
            latency_ms = (time.time() - t0) * 1000.0
            pts = chart.points or []
            if not pts:
                store.mark_gap(code, trade_date, expected=240, actual=0,
                               note=f"盘中采集失败：{getattr(chart, 'message', '') or '空数据'}"[:200])
                results.append({"code": code, "points": 0, "status": "failed"})
                continue
            store.ingest_minutes(code, pts, trade_date=trade_date, kind="stock",
                                 source=getattr(provider, "name", "auto"),
                                 mark_gap=True, latency_ms=latency_ms)
            # 做T辅助：逐点喂入最新序列（用最后一根评估，避免重复累积）
            held = float(base_cfg.get(code, 0) or 0)
            if held > 0:
                # 用完整当日序列做快照评估（每次替换，避免重复喂点）
                q = quotes.get(code)
                real_pct = float(getattr(q, "change_pct", 0) or 0) if q else None
                hint = live.on_snapshot(code, pts, now_ts=time.time(),
                                        latency_ms=latency_ms, base_shares=held,
                                        t_tradable_shares=held, change_pct=real_pct)
                if hint.enabled and not hint.expired:
                    paper.record(hint)  # 仅纸面，simulated=True
                # 诊断记录：每次评估都记（含未触发），仅可观测，不写 paper.jsonl
                with open(diag_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({
                        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "code": code, "enabled": bool(hint.enabled and not hint.expired),
                        "category": ("触发" if hint.enabled and not hint.expired
                                     else classify_no_hint(hint.reason)),
                        "reason": hint.reason[:120],
                        "data_time": hint.data_time,
                    }, ensure_ascii=False) + "\n")
            else:
                # 无底仓：也记录诊断（否则无法统计"无底仓"类未触发）
                with open(diag_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({
                        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "code": code, "enabled": False, "category": "无底仓",
                        "reason": "未配置测试底仓股数，不做T", "data_time": "",
                    }, ensure_ascii=False) + "\n")
            results.append({"code": code, "points": len(pts), "status": "ok",
                            "latency_ms": round(latency_ms, 1),
                            "base": held})
        except Exception as exc:
            store.mark_gap(code, trade_date, expected=240, actual=0,
                           note=f"盘中采集异常：{type(exc).__name__}")
            results.append({"code": code, "points": 0, "status": f"error/{type(exc).__name__}"})

    ok = sum(1 for r in results if r["status"] == "ok")
    return {
        "ok": True, "skipped": False, "trade_date": trade_date,
        "time": now.strftime("%H:%M"), "symbols": len(results),
        "success": ok, "failed": len(results) - ok,
        "base_configured_codes": sorted(base_cfg.keys()),
        "results": results,
        "note": "纸面记录 simulated=True，无自动下单；数据不足不外推",
    }


def run_loop(config: Config, db_path: str, interval_min: int = 5) -> int:
    """交易时段内自循环：每 interval_min 分钟采集一次，非交易时段退出。

    带心跳日志（每次循环写 intraday_collect.log）与优雅退出（Ctrl+C / SIGTERM）。
    落地方案：脚本自循环（自动化工具最小粒度小时级，无法原生5分钟）。
    """
    import signal
    stop = {"flag": False}

    def on_stop(signum, frame):
        stop["flag"] = True

    try:
        signal.signal(signal.SIGINT, on_stop)
        signal.signal(signal.SIGTERM, on_stop)
    except Exception:
        pass
    log_path = os.path.join(os.path.dirname(os.path.abspath(db_path)), "intraday_collect.log")
    cycles = 0
    print(f"[loop] 启动，间隔 {interval_min} 分钟，交易时段内采集；非交易时段自动退出", flush=True)
    while not stop["flag"]:
        if not in_trading_session():
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                    "event": "loop_exit", "reason": "非交易时段",
                                    "cycles": cycles}, ensure_ascii=False) + "\n")
            print("[loop] 非交易时段，优雅退出", flush=True)
            return 0
        r = run_once(config, db_path)  # 不用 force，交易时段内正常采集
        cycles += 1
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                "event": "loop_cycle", "cycle": cycles,
                                "success": r.get("success", 0), "failed": r.get("failed", 0)},
                               ensure_ascii=False) + "\n")
        print(f"[loop] 第 {cycles} 轮：成功 {r.get('success',0)} 失败 {r.get('failed',0)}", flush=True)
        # 分段 sleep 以便响应优雅退出
        for _ in range(interval_min * 6):
            if stop["flag"]:
                break
            time.sleep(10)
    print("[loop] 收到退出信号，优雅停止", flush=True)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="")
    ap.add_argument("--db", default="")
    ap.add_argument("--force", action="store_true", help="忽略交易时段（用于测试链路）")
    ap.add_argument("--loop", action="store_true", help="自循环模式：交易时段内每5分钟采集")
    args = ap.parse_args()
    cfg = Config(args.config or None)
    db = args.db or os.path.join(app_dir(), "market_data.db")
    if args.loop:
        interval = int((cfg.get("collection", {}) or {}).get("interval_minutes", 5))
        sys.exit(run_loop(cfg, db, max(1, interval)))
    result = run_once(cfg, db, force=args.force)
    # 落盘日志：每次执行追加，跳过/失败/成功都留痕（不静默）
    log_path = os.path.join(os.path.dirname(db), "intraday_collect.log")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "skipped": result.get("skipped", False),
            "reason": result.get("reason", ""),
            "trade_date": result.get("trade_date", ""),
            "symbols": result.get("symbols", 0),
            "success": result.get("success", 0),
            "failed": result.get("failed", 0),
        }, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("日志已追加：", log_path)
    print("提示：盘中采集与纸面记录，不构成投资建议，不承诺收益或胜率，不自动下单。")


if __name__ == "__main__":
    main()

"""数据采集器（纯存储 + 时间对齐 + 断流标记，无自动下单 / 无 Qt）。

目标：为"三层+事件引擎"积累 3~6 个月可回测数据。每日自动落盘：
  - 1/5 分钟 OHLCV + VWAP + 分时量比（个股）
  - 个股 / 板块 / 指数分时
  - 原始快讯 / 公告的时间戳与来源

设计原则：
  - 零新增依赖：仅用标准库 sqlite3 / json / hashlib。
  - 存储去重：主键唯一，重复抓取不产生重复行（INSERT OR IGNORE）。
  - 时间对齐：把 "HH:MM" 归一到交易日 ISO 时间；同一交易日同标的同周期唯一。
  - 断流标记：当日 bar 数低于阈值即写入 stream_gaps，不静默丢弃缺口。
  - 数据不足不美化：sufficiency() 明确返回"仅实时辅助，无跨日统计验证"。

采集动作（从哪里拉数据）由调用方注入 provider，本模块只负责落盘与治理，
便于单元测试与离线运行。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.core.models import MinutePoint

# A股一个交易日的分钟 bar 数（含集合竞价近似）
EXPECTED_BARS = {"1": 240, "5": 48}


@dataclass
class CollectionScope:
    """采集范围守卫：默认只采自选+持仓+候选池+核心指数+行业板块，禁止全市场无限制抓取。

    - 候选池上限 50~100 只，总标的数硬上限 max_symbols。
    - 每分钟抓取次数硬上限 max_requests_per_minute，防止高频刷接口。
    """
    watchlist: List[str] = field(default_factory=list)
    holdings: List[str] = field(default_factory=list)
    candidates: List[str] = field(default_factory=list)
    core_indices: List[str] = field(default_factory=lambda: ["000001.SH", "399001.SZ", "399006.SZ"])
    sectors: List[str] = field(default_factory=list)
    max_candidates: int = 100
    max_symbols: int = 120
    max_requests_per_minute: int = 200

    def allowed_codes(self) -> List[str]:
        """去重后的允许采集标的（股票池 + 指数）。"""
        seen, out = set(), []
        cand = self.candidates[:self.max_candidates]
        for code in (self.watchlist + self.holdings + cand + self.core_indices + self.sectors):
            if code and code not in seen:
                seen.add(code)
                out.append(code)
        return out

    def guard(self, codes: Sequence[str], *, requests: int = 0) -> Tuple[bool, str]:
        """范围检查：是否允许采集这些标的。返回 (允许, 原因)。"""
        if requests > self.max_requests_per_minute:
            return False, f"每分钟请求 {requests} 超过上限 {self.max_requests_per_minute}"
        allowed = set(self.allowed_codes())
        extra = [c for c in codes if c not in allowed]
        if extra:
            return False, f"标的超出采集范围：{extra[:5]}；请加入自选/持仓/候选池"
        if len(set(codes)) > self.max_symbols:
            return False, f"标的数 {len(set(codes))} 超过上限 {self.max_symbols}"
        return True, "允许"


@dataclass
class CollectResult:
    inserted: int = 0
    duplicate: int = 0
    rejected: int = 0
    gaps: int = 0
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"inserted": self.inserted, "duplicate": self.duplicate,
                "rejected": self.rejected, "gaps": self.gaps, "note": self.note}


@dataclass
class DataStatus:
    code: str
    kind: str
    timeframe: str
    days: int
    bars: int
    first_date: str
    last_date: str
    sufficient: bool
    note: str
    gap_days: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code, "kind": self.kind, "timeframe": self.timeframe,
            "days": self.days, "bars": self.bars,
            "first_date": self.first_date, "last_date": self.last_date,
            "sufficient": self.sufficient, "gap_days": self.gap_days,
            "note": self.note,
        }


def _iso_bar(trade_date: str, time_str: str) -> str:
    """时间对齐：'2026-12-20' + '09:30' -> '2026-12-20 09:30'。"""
    d = str(trade_date or "").strip()
    t = str(time_str or "").strip()
    if not d or not t:
        return ""
    # 兼容 "2026-12-20 09:30:00" / "2026-12-20T09:30:00"
    d = d[:10].replace("T", " ")
    if " " in d:
        d = d.split(" ")[0]
    t = t[:5]
    if len(t) != 5 or ":" not in t:
        return ""
    return f"{d} {t}"


def _news_id(publish_ts: float, title: str) -> str:
    """快讯去重：按发布日 + 标题哈希，同标题同日只留一条。"""
    day = int(float(publish_ts or 0) // 86400)
    raw = f"{day}|{str(title or '').strip()}"
    return hashlib.md5(raw.encode("utf-8", "ignore")).hexdigest()[:16]


def _vol_ratios(vols: Sequence[float], window: int = 20) -> List[float]:
    """分时量比：当前量 / 前 window 根均量（不含当前）。"""
    out: List[float] = []
    for i, v in enumerate(vols):
        if i == 0:
            out.append(1.0)
            continue
        prev = vols[max(0, i - window):i]
        ma = sum(prev) / len(prev) if prev else 0.0
        out.append(round(v / ma, 4) if ma > 0 else 1.0)
    return out


class DataCollector:
    """每日落盘 + 去重 + 时间对齐 + 断流标记。所有方法线程安全（内部加锁语义由连接保证）。"""

    def __init__(self, db_path: str):
        self.db_path = os.path.abspath(db_path)
        parent = os.path.dirname(self.db_path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        # Windows 下必须显式关闭连接，否则文件锁导致后续操作失败
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS minutes (
                    code TEXT NOT NULL,
                    bar_time TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'stock',
                    open REAL, high REAL, low REAL, close REAL,
                    vwap REAL, volume REAL, amount REAL, vol_ratio REAL,
                    source TEXT, ingested_at TEXT,
                    PRIMARY KEY (code, bar_time, timeframe, kind)
                );
                CREATE INDEX IF NOT EXISTS idx_minutes_date ON minutes(bar_time);

                CREATE TABLE IF NOT EXISTS news (
                    event_id TEXT PRIMARY KEY,
                    publish_ts REAL NOT NULL,
                    publish_time TEXT,
                    title TEXT NOT NULL,
                    source TEXT,
                    url TEXT,
                    level TEXT,
                    related TEXT,
                    ingested_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_news_ts ON news(publish_ts);

                CREATE TABLE IF NOT EXISTS stream_gaps (
                    code TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    expected INTEGER, actual INTEGER,
                    note TEXT,
                    PRIMARY KEY (code, trade_date, timeframe, kind)
                );

                CREATE TABLE IF NOT EXISTS collect_log (
                    trade_date TEXT, code TEXT, kind TEXT,
                    bars INTEGER, duplicates INTEGER, gaps INTEGER,
                    ingested_at TEXT, latency_ms REAL, mode TEXT
                );
                """
            )
            # 迁移：为旧库补充新列（复权/停牌/涨跌停/延迟/续采时间）
            cols = {r[1] for r in conn.execute("PRAGMA table_info(minutes)").fetchall()}
            for col, ddl in (("adjust_flag", "TEXT DEFAULT ''"),
                             ("suspended", "INTEGER DEFAULT 0"),
                             ("limit_status", "TEXT DEFAULT ''"),
                             ("latency_ms", "REAL DEFAULT 0"),
                             ("updated_at", "TEXT DEFAULT ''")):
                if col not in cols:
                    conn.execute(f"ALTER TABLE minutes ADD COLUMN {col} {ddl}")
            logcols = {r[1] for r in conn.execute("PRAGMA table_info(collect_log)").fetchall()}
            for col, ddl in (("latency_ms", "REAL DEFAULT 0"), ("mode", "TEXT DEFAULT ''"),
                             ("source", "TEXT DEFAULT ''")):
                if col not in logcols:
                    conn.execute(f"ALTER TABLE collect_log ADD COLUMN {col} {ddl}")
            conn.commit()

    # ---------- 落盘 ----------
    def ingest_minutes(self, code: str, points: Sequence[MinutePoint], *,
                       timeframe: int = 1, kind: str = "stock",
                       trade_date: str = "", source: str = "",
                       mark_gap: bool = True, adjust_flag: str = "none",
                       suspended: bool = False, limit_status: str = "",
                       latency_ms: float = 0.0, mode: str = "normal") -> CollectResult:
        """落盘分钟数据并自动计算量比；重复抓取不产生重复行。

        mode: normal / backfill（补采）/ resume（续采）；补采/续采会更新 updated_at。
        新列：adjust_flag（复权）、suspended（停牌）、limit_status（涨跌停）、latency_ms（采集延迟）。
        """
        res = CollectResult()
        tf = str(int(timeframe))
        now = self._now_iso()
        rows: List[Tuple[Any, ...]] = []
        for p in points:
            bar_time = _iso_bar(trade_date, p.time)
            if not bar_time:
                res.rejected += 1
                continue
            rows.append((
                code, bar_time, tf, kind,
                float(getattr(p, "open", 0) or p.price),
                float(getattr(p, "high", 0) or p.price),
                float(getattr(p, "low", 0) or p.price),
                float(p.price), float(p.avg or p.price),
                float(p.volume), float(getattr(p, "amount", 0) or 0),
                0.0, source, now,  # vol_ratio 稍后按整段回填
            ))
        if not rows:
            res.note = "无有效分钟数据"
            return res
        # 时间对齐后按 bar_time 排序，计算量比
        rows.sort(key=lambda r: r[1])
        ratios = _vol_ratios([r[9] for r in rows])
        rows = [r[:11] + (ratios[i],) + r[12:] for i, r in enumerate(rows)]
        with closing(self._connect()) as conn:
            cur = conn.cursor()
            for r in rows:
                cur.execute(
                    "INSERT OR IGNORE INTO minutes "
                    "(code,bar_time,timeframe,kind,open,high,low,close,vwap,volume,amount,vol_ratio,source,ingested_at,"
                    "adjust_flag,suspended,limit_status,latency_ms,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    r + (adjust_flag, int(suspended), limit_status, latency_ms, now),
                )
                if cur.rowcount == 1:
                    res.inserted += 1
                else:
                    res.duplicate += 1
                    # 续采/补采：已存在行更新 updated_at 与状态字段
                    if mode in ("backfill", "resume"):
                        cur.execute(
                            "UPDATE minutes SET updated_at=?, adjust_flag=?, suspended=?, "
                            "limit_status=?, latency_ms=? WHERE code=? AND bar_time=? "
                            "AND timeframe=? AND kind=?",
                            (now, adjust_flag, int(suspended), limit_status, latency_ms,
                             r[0], r[1], r[2], r[3]),
                        )
            # 断流标记
            if mark_gap:
                expected = EXPECTED_BARS.get(tf, 0)
                actual = len({r[1] for r in rows})
                if expected and actual < expected * 0.8:
                    cur.execute(
                        "INSERT OR REPLACE INTO stream_gaps "
                        "(code,trade_date,timeframe,kind,expected,actual,note) VALUES (?,?,?,?,?,?,?)",
                        (code, str(trade_date)[:10], tf, kind, expected, actual,
                         "当日分钟 bar 不足 80%，疑似断流或停牌"),
                    )
                    res.gaps = 1
            cur.execute(
                "INSERT INTO collect_log "
                "(trade_date,code,kind,bars,duplicates,gaps,ingested_at,latency_ms,mode,source) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (str(trade_date)[:10], code, kind, len(rows), res.duplicate,
                 res.gaps, now, latency_ms, mode, source),
            )
            conn.commit()
        return res

    def ingest_news(self, items: Iterable[Dict[str, Any]]) -> CollectResult:
        """落盘原始快讯/公告：保留时间戳与来源，按 event_id 去重。"""
        res = CollectResult()
        now = self._now_iso()
        rows: List[Tuple[Any, ...]] = []
        for it in items:
            if not isinstance(it, dict):
                res.rejected += 1
                continue
            title = str(it.get("title") or "").strip()
            if not title:
                res.rejected += 1
                continue
            ts = float(it.get("publish_ts") or 0)
            if ts <= 0:
                res.rejected += 1
                continue
            rows.append((
                _news_id(ts, title), ts,
                it.get("publish_time") or it.get("time") or "",
                title, str(it.get("source") or "未知"),
                str(it.get("url") or ""), str(it.get("level") or ""),
                json.dumps(it.get("related") or [], ensure_ascii=False), now,
            ))
        if not rows:
            res.note = "无有效快讯"
            return res
        with closing(self._connect()) as conn:
            cur = conn.cursor()
            for r in rows:
                cur.execute(
                    "INSERT OR IGNORE INTO news "
                    "(event_id,publish_ts,publish_time,title,source,url,level,related,ingested_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)", r,
                )
                if cur.rowcount == 1:
                    res.inserted += 1
                else:
                    res.duplicate += 1
            conn.commit()
        return res

    def mark_gap(self, code: str, trade_date: str, *, timeframe: int = 1,
                 kind: str = "stock", expected: int = 0, actual: int = 0,
                 note: str = "") -> None:
        """外部显式登记断流（如 provider 返回 status=degraded/error）。"""
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO stream_gaps "
                "(code,trade_date,timeframe,kind,expected,actual,note) VALUES (?,?,?,?,?,?,?)",
                (code, str(trade_date)[:10], str(int(timeframe)), kind, expected, actual, note),
            )
            conn.commit()

    # ---------- 查询 / 数据充分性 ----------
    def sufficiency(self, code: str = "", *, kind: str = "stock", timeframe: int = 1,
                    min_days: int = 60) -> DataStatus:
        """判断是否够跨日统计验证。默认 60 个交易日（约 3 个月）。"""
        tf = str(int(timeframe))
        where = ["kind=?", "timeframe=?"]
        args: List[Any] = [kind, tf]
        if code:
            where.append("code=?")
            args.append(code)
        sql = ("SELECT COUNT(DISTINCT substr(bar_time,1,10)) AS days, COUNT(*) AS bars, "
               "MIN(substr(bar_time,1,10)) AS first_date, MAX(substr(bar_time,1,10)) AS last_date "
               "FROM minutes WHERE " + " AND ".join(where))
        with closing(self._connect()) as conn:
            row = conn.execute(sql, args).fetchone()
            gaps = conn.execute(
                "SELECT COUNT(*) FROM stream_gaps WHERE kind=? AND timeframe=?"
                + (" AND code=?" if code else ""),
                args if code else [kind, tf],
            ).fetchone()[0]
        days = int(row[0] or 0)
        bars = int(row[1] or 0)
        sufficient = days >= min_days
        note = (
            f"已覆盖 {days} 个交易日（约 {days / 21:.1f} 个月），满足跨日统计最低要求"
            if sufficient else
            f"仅覆盖 {days} 个交易日，目标 {min_days} 个（约 3 个月）；"
            "当前仅实时辅助，无跨日统计验证；不据此外推胜率或收益"
        )
        return DataStatus(
            code=code or "(all)", kind=kind, timeframe=tf, days=days, bars=bars,
            first_date=row[2] or "", last_date=row[3] or "",
            sufficient=sufficient, gap_days=int(gaps or 0), note=note,
        )

    def stream_status(self, code: str = "", *, trade_date: str = "") -> List[Dict[str, Any]]:
        """返回断流标记，供 UI 显示空态/延迟，不把旧数据当实时。"""
        where, args = [], []
        if code:
            where.append("code=?")
            args.append(code)
        if trade_date:
            where.append("trade_date=?")
            args.append(str(trade_date)[:10])
        sql = "SELECT code,trade_date,timeframe,kind,expected,actual,note FROM stream_gaps"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY trade_date DESC"
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, args).fetchall()
        return [{"code": r[0], "trade_date": r[1], "timeframe": r[2], "kind": r[3],
                 "expected": r[4], "actual": r[5], "note": r[6]} for r in rows]

    def news_since(self, ts: float, limit: int = 100) -> List[Dict[str, Any]]:
        """读取指定时间之后的原始快讯（供事件引擎对齐发布时间，防未来函数）。"""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT event_id,publish_ts,title,source,url,level,related FROM news "
                "WHERE publish_ts>=? ORDER BY publish_ts ASC LIMIT ?", (ts, limit),
            ).fetchall()
        return [{"event_id": r[0], "publish_ts": r[1], "title": r[2], "source": r[3],
                 "url": r[4], "level": r[5], "related": json.loads(r[6] or "[]")}
                for r in rows]

    def collect_latency(self, limit: int = 20) -> List[Dict[str, Any]]:
        """最近采集延迟（ms），用于 UI 显示数据新鲜度。"""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT trade_date,code,latency_ms,mode,ingested_at FROM collect_log "
                "ORDER BY ingested_at DESC LIMIT ?", (limit,),
            ).fetchall()
        return [{"trade_date": r[0], "code": r[1], "latency_ms": r[2],
                 "mode": r[3], "ingested_at": r[4]} for r in rows]

    def gaps_to_backfill(self, limit: int = 50) -> List[Dict[str, Any]]:
        """待补采/续采的断流清单，供定时脚本逐条补采。"""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT code,trade_date,timeframe,kind,expected,actual,note FROM stream_gaps "
                "ORDER BY trade_date DESC LIMIT ?", (limit,),
            ).fetchall()
        return [{"code": r[0], "trade_date": r[1], "timeframe": r[2], "kind": r[3],
                 "expected": r[4], "actual": r[5], "note": r[6]} for r in rows]

    def status(self) -> Dict[str, Any]:
        with closing(self._connect()) as conn:
            mins = conn.execute("SELECT COUNT(*) FROM minutes").fetchone()[0]
            news = conn.execute("SELECT COUNT(*) FROM news").fetchone()[0]
            gaps = conn.execute("SELECT COUNT(*) FROM stream_gaps").fetchone()[0]
            days = conn.execute(
                "SELECT COUNT(DISTINCT substr(bar_time,1,10)) FROM minutes").fetchone()[0]
        return {"db_path": self.db_path, "minute_rows": mins, "news_rows": news,
                "gap_rows": gaps, "trading_days": days}

    @staticmethod
    def _now_iso() -> str:
        import datetime as _dt
        return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

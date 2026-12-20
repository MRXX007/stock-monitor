"""领先信号样本库（sqlite3，标准库，无第三方依赖）。

为什么需要它：
  - 旧 feedback.json 只记录「开启了算法提醒的股票」，存在选择偏差；
  - 400 条滚动上限会把学过的样本丢掉；
  - 学习需要跨股票、跨天、可追溯的样本集。

本模块对**全部自选股**的领先信号采样，记录信号时刻的特征与未来 N 分钟的结果，
持久化到 samples.db，保留最近 90 天。样本结果只用于统计与模型训练，不产生交易指令。
"""
from __future__ import annotations

import json
import os
from contextlib import closing
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.core.config import app_dir


def sample_db_path() -> str:
    return os.path.join(app_dir(), "samples.db")


@dataclass
class SignalSample:
    code: str
    time_ts: float
    time_str: str
    direction: str              # up_risk / down_risk
    features: Dict[str, float] = field(default_factory=dict)
    entry_price: float = 0.0
    horizon: int = 10
    score: float = 0.0
    status: str = "pending"     # pending / matured
    outcome_pct: float = 0.0
    label: int = -1             # -1 未判定 / 0 / 1
    id: Optional[int] = None

    def to_row(self) -> tuple:
        return (self.code, self.time_ts, self.time_str, self.direction,
                json.dumps(self.features, ensure_ascii=False), self.entry_price,
                self.horizon, self.score, self.status, self.outcome_pct,
                self.label, time.time())


class SampleStore:
    KEEP_DAYS = 90

    def __init__(self, path: Optional[str] = None):
        self.path = path or sample_db_path()
        self._lock = threading.RLock()
        self._init_db()

    def _init_db(self) -> None:
        d = os.path.dirname(self.path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with self._lock, closing(sqlite3.connect(self.path)) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL,
                    time_ts REAL NOT NULL,
                    time_str TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    features TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    horizon INTEGER NOT NULL,
                    score REAL NOT NULL,
                    status TEXT NOT NULL,
                    outcome_pct REAL NOT NULL,
                    label INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    UNIQUE(code, time_ts, direction)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_status_time ON samples(status, time_ts)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_code_time ON samples(code, time_ts)")
            conn.commit()

    def add(self, sample: SignalSample) -> bool:
        """去重写入：同一股票同一分钟同一方向只保留一条。"""
        try:
            with self._lock, closing(sqlite3.connect(self.path)) as conn:
                conn.execute("""
                    INSERT OR IGNORE INTO samples
                    (code, time_ts, time_str, direction, features, entry_price,
                     horizon, score, status, outcome_pct, label, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """, sample.to_row())
                conn.commit()
                return conn.total_changes > 0
        except Exception:
            return False

    def pending(self, limit: int = 500) -> List[SignalSample]:
        with self._lock, closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute(
                "SELECT id,code,time_ts,time_str,direction,features,entry_price,horizon,"
                "score,status,outcome_pct,label FROM samples WHERE status='pending' "
                "ORDER BY time_ts LIMIT ?", (limit,)
            ).fetchall()
        return [self._row(r) for r in rows]

    def matured(self, limit: int = 5000, since_ts: float = 0.0) -> List[SignalSample]:
        with self._lock, closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute(
                "SELECT id,code,time_ts,time_str,direction,features,entry_price,horizon,"
                "score,status,outcome_pct,label FROM samples "
                "WHERE status='matured' AND time_ts >= ? ORDER BY time_ts DESC LIMIT ?",
                (since_ts, limit)
            ).fetchall()
        return [self._row(r) for r in reversed(rows)]

    def mature(self, sample_id: int, outcome_pct: float, label: int) -> bool:
        try:
            with self._lock, closing(sqlite3.connect(self.path)) as conn:
                conn.execute(
                    "UPDATE samples SET status='matured', outcome_pct=?, label=? WHERE id=?",
                    (float(outcome_pct), int(label), int(sample_id))
                )
                conn.commit()
                return True
        except Exception:
            return False

    def counts(self) -> Dict[str, int]:
        with self._lock, closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute("SELECT status, COUNT(*) FROM samples GROUP BY status").fetchall()
        out = {"pending": 0, "matured": 0}
        for status, n in rows:
            out[str(status)] = int(n)
        out["total"] = out["pending"] + out["matured"]
        return out

    def cleanup(self, days: Optional[int] = None) -> int:
        cutoff = time.time() - (days or self.KEEP_DAYS) * 86400
        with self._lock, closing(sqlite3.connect(self.path)) as conn:
            cur = conn.execute("DELETE FROM samples WHERE created_at < ?", (cutoff,))
            conn.commit()
            return max(0, cur.rowcount)

    @staticmethod
    def _row(r) -> SignalSample:
        try:
            feats = json.loads(r[5]) or {}
        except (TypeError, ValueError):
            feats = {}
        return SignalSample(
            id=r[0], code=r[1], time_ts=r[2], time_str=r[3], direction=r[4],
            features={str(k): float(v) for k, v in feats.items()},
            entry_price=r[6], horizon=r[7], score=r[8], status=r[9],
            outcome_pct=r[10], label=r[11],
        )


def samples_to_training(items: Sequence[SignalSample], direction: str,
                        feature_names: Sequence[str]) -> List[Tuple[List[float], int]]:
    """把成熟样本转成 (特征向量, 标签) 训练对。"""
    out = []
    for s in items:
        if s.direction != direction or s.status != "matured" or s.label not in (0, 1):
            continue
        vec = [float(s.features.get(name, 0.0)) for name in feature_names]
        if any(not (-1e6 < v < 1e6) for v in vec):
            continue
        out.append((vec, int(s.label)))
    return out

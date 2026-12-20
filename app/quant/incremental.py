"""在线增量学习与退化回滚（纯计算 + JSON 状态，无 Qt）。

设计原则：
  - 首次用足够样本 fit，之后每来一批新样本用 partial_fit 增量更新；
  - 每次更新都留一段样本外数据做验证，不拿训练数据自评；
  - 样本外 AUC 低于下限或模型准确率退化时，自动回滚到历史最佳模型；
  - 若历史最佳也不可靠，直接禁用模型，退回规则分。

这里的“学习”只能适应近期市场风格，不保证胜率单调上升；退化检测是必要止损。
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.config import app_dir
from app.quant.online_model import OnlineLogistic, auc


def learner_state_path() -> str:
    return os.path.join(app_dir(), "learner_state.json")


@dataclass
class LearningReport:
    action: str = "skipped"      # skipped / fit / updated / rollback / disabled
    samples: int = 0
    train_auc: float = 0.5
    valid_auc: float = 0.5
    valid_accuracy: float = 0.5
    note: str = ""


class IncrementalLearner:
    def __init__(self, path: Optional[str] = None, *, min_samples: int = 80,
                 min_new: int = 20, valid_size: int = 200,
                 auc_floor: float = 0.52, accuracy_floor: float = 0.45):
        self.path = path or learner_state_path()
        self.min_samples = max(60, int(min_samples))
        self.min_new = max(5, int(min_new))
        self.valid_size = max(30, int(valid_size))
        self.auc_floor = float(auc_floor)
        self.accuracy_floor = float(accuracy_floor)
        self.model = OnlineLogistic()
        self.best_model = OnlineLogistic()
        self.best_auc = 0.5
        self._seen = 0
        self._history: List[Dict[str, Any]] = []
        self._load()

    # ---------- 状态持久化 ----------
    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            self.model = OnlineLogistic.from_dict(raw.get("model"))
            self.best_model = OnlineLogistic.from_dict(raw.get("best_model"))
            self.best_auc = float(raw.get("best_auc", 0.5) or 0.5)
            self._seen = int(raw.get("seen", 0) or 0)
            self._history = list(raw.get("history") or [])[-30:]
        except Exception:
            self.model = OnlineLogistic()
            self.best_model = OnlineLogistic()

    def save(self) -> None:
        try:
            d = os.path.dirname(self.path)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({
                    "model": self.model.to_dict(),
                    "best_model": self.best_model.to_dict(),
                    "best_auc": round(self.best_auc, 4),
                    "seen": self._seen,
                    "history": self._history,
                }, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception:
            pass

    # ---------- 更新 ----------
    def update(self, samples: Sequence[Tuple[List[float], int]]) -> LearningReport:
        """samples 必须按时间升序；最后一段留作样本外验证。"""
        n = len(samples)
        if n < self.min_samples:
            return LearningReport(note=f"样本 {n} < {self.min_samples}，暂不训练")
        if self.model.fitted and n - self._seen < self.min_new:
            return LearningReport(samples=n, note=f"新增样本不足 {self.min_new}，暂不更新")

        valid_n = min(self.valid_size, max(self.min_new, n // 5))
        train, valid = samples[:n - valid_n], samples[n - valid_n:]
        if len(train) < self.min_samples // 2:
            return LearningReport(samples=n, note="训练段样本不足")

        action = "fit"
        if not self.model.fitted:
            if not self.model.fit(train):
                return LearningReport(samples=n, note="首次训练失败")
        else:
            fresh = train[max(0, min(self._seen, len(train) - 1)):]
            if fresh:
                self.model.partial_fit(fresh)
            action = "updated"

        va_scores = [self.model.predict(x) for x, _ in valid]
        va_labels = [y for _, y in valid]
        va_auc = auc(va_labels, va_scores)
        hits = sum(1 for (_, y), s in zip(valid, va_scores) if (s >= 0.5) == (y == 1))
        acc = round(hits / len(valid), 4)
        tr_scores = [self.model.predict(x) for x, _ in train[-200:]]
        tr_auc = auc([y for _, y in train[-200:]], tr_scores)

        if va_auc < self.auc_floor or acc < self.accuracy_floor:
            if self.best_model.fitted and self.best_auc >= self.auc_floor:
                self.model = deepcopy(self.best_model)
                action = "rollback"
                note = (f"样本外 AUC {va_auc} / 准确率 {acc} 退化，"
                        f"已回滚到历史最佳（AUC {self.best_auc}）")
            else:
                self.model = OnlineLogistic()
                action = "disabled"
                note = (f"样本外 AUC {va_auc} / 准确率 {acc} 未达标，"
                        "模型已禁用，退回规则分")
        else:
            note = f"样本外 AUC {va_auc}，准确率 {acc}；模型已更新"
            if va_auc > self.best_auc:
                self.best_auc = va_auc
                self.best_model = deepcopy(self.model)

        self._seen = n
        self._history.append({
            "action": action, "samples": n, "valid_auc": va_auc,
            "accuracy": acc, "note": note,
        })
        self._history = self._history[-30:]
        self.save()
        return LearningReport(action=action, samples=n, train_auc=tr_auc,
                              valid_auc=va_auc, valid_accuracy=acc, note=note)

    def report(self) -> Dict[str, Any]:
        return {
            "model": self.model.to_dict(),
            "best_auc": self.best_auc,
            "seen": self._seen,
            "history": list(self._history),
        }

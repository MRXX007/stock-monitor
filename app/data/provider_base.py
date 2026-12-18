"""数据源抽象基类：统一行情与分时数据接口，便于切换实现。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List

from app.core.models import ChartData, Quote


class DataProvider(ABC):
    name = "base"

    @abstractmethod
    def fetch_quotes(self, codes: List[str]) -> Dict[str, Quote]:
        """批量拉取个股实时快照。返回 {code: Quote}。"""

    @abstractmethod
    def fetch_indices(self, codes: List[str]) -> Dict[str, Quote]:
        """批量拉取指数快照。返回 {code: Quote}。"""

    @abstractmethod
    def fetch_minutes(self, code: str) -> ChartData:
        """拉取当日分时数据（价格/均价/成交量）。"""

    def fetch_daily_kline(self, code: str, limit: int = 120) -> ChartData:
        """拉取日 K 线（可选能力，默认不支持）。"""
        return ChartData(code=code, status="error", message="该数据源不支持日K")

    def resolve_name(self, code: str) -> str:
        """解析股票名称为可选能力。"""
        return ""

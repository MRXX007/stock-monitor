"""数据源工厂：按配置创建数据源。默认使用故障转移聚合源。"""
from __future__ import annotations

from app.data.failover import FailoverProvider
from app.data.provider_base import DataProvider
from app.data.xgquant import XgQuantProvider


def create_provider(config) -> DataProvider:
    source = config.get("data_source", "auto")

    # 指定知识库为单源时，验证客户端可用性
    if source == "xgquant":
        provider = XgQuantProvider(config.get("xgquant", {}))
        if provider.available:
            return provider
        # 知识库不可用 -> 回退自动链，保证盯盘不中断
        return FailoverProvider(config)

    # auto / 其他单源 / 自定义列表，统一交给聚合源处理故障转移
    return FailoverProvider(config)

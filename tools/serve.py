"""启动本地 API 服务（标准库，无 Web 框架依赖）。

用法：
  python tools/serve.py --port 8765 --token mysecret
  python tools/serve.py --port 8765 --rate 60

移动端同一局域网访问 http://<电脑IP>:8765/v1/state，请求头 X-Auth-Token。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import Config
from app.data.provider_factory import create_provider
from app.quant.feedback import FeedbackStore
from app.core.config import feedback_path
from app.service.core import ServiceCore
from app.service.http_server import ServiceConfig, start_server


def main() -> int:
    ap = argparse.ArgumentParser(description="stock-monitor 本地 API 服务")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token", default="")
    ap.add_argument("--rate", type=int, default=120, help="每分钟每 IP 请求上限")
    args = ap.parse_args()

    cfg = Config()
    provider = create_provider(cfg)
    store = FeedbackStore(feedback_path())
    core = ServiceCore(cfg, provider, store)
    srv_cfg = ServiceConfig(port=args.port, token=args.token, rate_per_min=args.rate)
    server = start_server(core, srv_cfg)
    print(f"服务已启动: http://{srv_cfg.host}:{srv_cfg.port}/v1/state")
    if srv_cfg.token:
        print("鉴权已开启，请求需带 X-Auth-Token 头")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.shutdown()
        print("服务已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())

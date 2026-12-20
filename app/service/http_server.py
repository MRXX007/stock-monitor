"""标准库 HTTP 适配层：把 ServiceCore 暴露为版本化 REST 接口。

仅绑定 127.0.0.1；token 鉴权 + 最小限流。无需安装任何 Web 框架。
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

from app.service.contract import (API_VERSION, failure, require_fields,
                                  success, validate_codes)
from app.service.core import ServiceCore


class ServiceConfig:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765,
                 token: Optional[str] = None, rate_per_min: int = 120):
        self.host = host
        self.port = int(port)
        self.token = token or os.environ.get("STOCK_MONITOR_TOKEN", "")
        self.rate_per_min = max(1, int(rate_per_min))


class ServiceState:
    """进程内共享状态：core + 配置 + 限流计数。"""
    def __init__(self, core: ServiceCore, cfg: ServiceConfig):
        self.core = core
        self.cfg = cfg
        self._hits: Dict[str, list] = {}
        self._lock = threading.RLock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            bucket = self._hits.setdefault(key, [])
            bucket[:] = [t for t in bucket if now - t < 60]
            if len(bucket) >= self.cfg.rate_per_min:
                return False
            bucket.append(now)
            return True


class Handler(BaseHTTPRequestHandler):
    server_version = "StockMonitorService/1.0"
    state: ServiceState

    def log_message(self, fmt, *args):
        return  # 静默，避免刷屏

    # ---------- 通用 ----------
    def _send(self, payload: Dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authorized(self) -> bool:
        token = self.state.cfg.token
        if not token:
            return True
        return self.headers.get("X-Auth-Token") == token

    def _params(self) -> Dict[str, Any]:
        parsed = urlparse(self.path)
        out = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        if self.command == "POST":
            try:
                length = int(self.headers.get("Content-Length", 0))
                if length > 0:
                    raw = json.loads(self.rfile.read(length).decode("utf-8"))
                    if isinstance(raw, dict):
                        out.update(raw)
            except Exception:
                pass
        return out

    def _route(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        # health 免鉴权，便于监控与移动端探测服务是否存活
        if path == "/health":
            self._send(success({"status": "ok", "version": API_VERSION}).to_dict())
            return
        if not self._authorized():
            self._send(failure("未授权：缺少或错误的 token", 401).to_dict(), 401)
            return
        if not self.state.allow(self.client_address[0]):
            self._send(failure("请求过于频繁", 429).to_dict(), 429)
            return
        prefix = f"/{API_VERSION}"
        if not path.startswith(prefix):
            self._send(failure("接口不存在", 404).to_dict(), 404)
            return
        endpoint = path[len(prefix):] or "/"
        params = self._params()
        core = self.state.core

        handlers = {
            "/quotes": self._quotes,
            "/recommendations": self._recommendations,
            "/leading": self._leading,
            "/feedback": self._feedback,
            "/profile": self._profile,
            "/state": self._state,
            "/product": self._product,
            "/notifications": self._notifications,
            "/discipline": self._discipline,
            "/factor-score": self._factor_score,
        }
        fn = handlers.get(endpoint)
        if fn is None:
            self._send(failure("接口不存在", 404).to_dict(), 404)
            return
        try:
            self._send(fn(core, params).to_dict())
        except Exception as e:
            self._send(failure(f"服务内部错误: {str(e)[:80]}", 500).to_dict(), 500)

    # ---------- 端点 ----------
    def _quotes(self, core, p):
        err = validate_codes(p.get("codes") if isinstance(p.get("codes"), list)
                             else str(p.get("codes", "")).split(","))
        if err:
            return failure(err, 400)
        live = str(p.get("live", "false")).lower() in ("1", "true", "yes")
        data = core.quotes(p["codes"] if isinstance(p.get("codes"), list)
                           else str(p.get("codes", "")).split(","), live=live)
        return failure(data["error"], 502) if "error" in data else success(data)

    def _recommendations(self, core, p):
        try:
            limit = int(p.get("limit", 10))
        except (TypeError, ValueError):
            limit = 10
        return success(core.recommendations(limit))

    def _leading(self, core, p):
        try:
            limit = int(p.get("limit", 10))
        except (TypeError, ValueError):
            limit = 10
        return success(core.leading(str(p.get("direction", "")), limit))

    def _feedback(self, core, p):
        try:
            limit = int(p.get("limit", 30))
        except (TypeError, ValueError):
            limit = 30
        return success(core.feedback(limit))

    def _profile(self, core, p):
        return success(core.profile())

    def _state(self, core, p):
        return success(core.state())

    def _product(self, core, p):
        """产品唯一入口：手机端只调用此接口。sections=1 时返回五分区视图。"""
        if str(p.get("sections", "0")) == "1":
            research = bool(core.config.get("research_mode_enabled", False))
            return success(core.sections_view(as_of_ts=time.time(), research_enabled=research))
        return success(core.product_view())

    def _discipline(self, core, p):
        return success(core.discipline_state())

    def _factor_score(self, core, p):
        return success(core.factor_score(str(p.get("code", "")), str(p.get("scenario", ""))))

    def _notifications(self, core, p):
        try:
            since = int(p.get("since", 0))
            limit = int(p.get("limit", 20))
        except (TypeError, ValueError):
            since, limit = 0, 20
        return success(core.notifications(since, limit))

    do_GET = _route
    do_POST = _route


def start_server(core: ServiceCore, cfg: ServiceConfig) -> ThreadingHTTPServer:
    state = ServiceState(core, cfg)
    Handler.state = state
    server = ThreadingHTTPServer((cfg.host, cfg.port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True,
                              name="stock-monitor-service")
    thread.start()
    return server

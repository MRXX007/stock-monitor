"""
聚合数据源：多源热备 + 自动故障转移 + 速度优先竞速。

核心能力：
  1. 速度优先：启动时并发探测各源响应延迟，按最快优先排序；定期重探适配网络变化。
     每次请求成功后用指数移动平均(EMA)更新该源延迟，动态保持"最快源优先"。
  2. 故障转移：逐源尝试，某标的失败由后续源补齐；凑齐即停。
  3. 分时跨源兜底：同花顺/新浪不提供分时，自动跳过到东财/腾讯；知识库分时亦可参与。
  4. 指数独立配置：指数使用 index_sources（最多 5 家），与个股源链解耦，按需启用。

配置 data_source：
  "auto" / 单源 eastmoney|tencent|tonghuashun|sina|xgquant / 自定义优先级列表
配置 index_sources：指数源列表（最多 5 家）
配置 speed_first / speed_probe_interval：速度优先开关与重探间隔（秒）
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List

from app.core.global_symbols import is_global_code, is_index_like_code
from app.core.models import ChartData, Quote
from app.data.eastmoney import EastmoneyProvider
from app.data.global_quote import fetch_global_quotes, fetch_sector_index_quotes
from app.data.provider_base import DataProvider
from app.data.sina import SinaProvider
from app.data.tencent import TencentProvider
from app.data.tonghuashun import TonghuashunProvider
from app.data.xgquant import XgQuantProvider

PROVIDERS = {
    "eastmoney": EastmoneyProvider,
    "tencent": TencentProvider,
    "tonghuashun": TonghuashunProvider,
    "sina": SinaProvider,
    "xgquant": XgQuantProvider,
}
SOURCE_LABEL = {
    "eastmoney": "东方财富", "tencent": "腾讯", "tonghuashun": "同花顺",
    "sina": "新浪", "xgquant": "知识库",
}
DEFAULT_CHAIN = ["eastmoney", "tencent", "tonghuashun", "sina"]


class FailoverProvider(DataProvider):
    name = "failover"

    def __init__(self, config):
        self.config = config
        self._lock = threading.RLock()
        self.speed_first = bool(config.get("speed_first", True))
        self.probe_interval = int(config.get("speed_probe_interval", 300))
        self._latency: Dict[str, float] = {}          # 源 -> EMA 延迟(ms)
        self._last_probe = 0.0
        self.last_used: Dict[str, str] = {}           # 数据类别 -> 命中源

        # 个股源链
        raw = config.get("data_source", "auto")
        if isinstance(raw, list) and raw:
            self.chain_names = [str(n) for n in raw if str(n) in PROVIDERS]
        elif raw in ("auto", "", None):
            self.chain_names = list(DEFAULT_CHAIN)
        else:
            self.chain_names = [str(raw)] if str(raw) in PROVIDERS else list(DEFAULT_CHAIN)
        if not self.chain_names:
            self.chain_names = list(DEFAULT_CHAIN)

        # 指数源链（独立，最多 5 家）
        idx_names = config.index_sources() if hasattr(config, "index_sources") else []
        self.index_chain_names: List[str] = [n for n in idx_names if n in PROVIDERS][:5]
        if not self.index_chain_names:
            self.index_chain_names = list(DEFAULT_CHAIN)

        # 实例化实际用到的 provider（知识库需验证客户端可用）
        self._providers: Dict[str, DataProvider] = {}
        for n in set(self.chain_names + self.index_chain_names):
            if n == "xgquant":
                inst = XgQuantProvider(config.get("xgquant", {}))
                if not getattr(inst, "available", False):
                    continue  # 知识库不可用则不纳入
            else:
                inst = PROVIDERS[n]()
            self._providers[n] = inst

    # ---------- 速度探测与排序 ----------
    def _ordered(self, names: List[str]) -> List[str]:
        """按延迟从快到慢排序；未测速的源排在已测速源之后并保持原顺序。"""
        if not self.speed_first:
            return names
        with self._lock:
            known = [n for n in names if n in self._latency]
            unknown = [n for n in names if n not in self._latency]
            known.sort(key=lambda n: self._latency[n])
        return known + unknown

    def probe_speeds(self, sample_code: str | None = None) -> Dict[str, float]:
        """并发探测各源快照响应延迟，返回 {源: 毫秒}。"""
        code = sample_code or (self.config.watchlist() or ["600519.SH"])[0]
        names = [n for n in self.chain_names if n in self._providers]
        results: Dict[str, float] = {}

        def ping(name: str):
            p = self._providers[name]
            t0 = time.perf_counter()
            try:
                data = p.fetch_quotes([code])
                q = data.get(code)
                if q and getattr(q, "status", "") == "ok":
                    return name, (time.perf_counter() - t0) * 1000
            except Exception:
                pass
            return name, None

        with ThreadPoolExecutor(max_workers=max(2, len(names))) as ex:
            futures = [ex.submit(ping, n) for n in names]
            for fut in as_completed(futures):
                name, ms = fut.result()
                if ms is not None:
                    results[name] = ms
        with self._lock:
            for name, ms in results.items():
                prev = self._latency.get(name)
                self._latency[name] = ms if prev is None else prev * 0.6 + ms * 0.4
            self._last_probe = time.time()
        return results

    def maybe_probe(self) -> None:
        """按间隔触发重新测速；首次必测。"""
        if not self.speed_first:
            return
        with self._lock:
            if self._last_probe and time.time() - self._last_probe < self.probe_interval:
                return
        self.probe_speeds()

    def _update_latency(self, name: str, start: float, ok: bool) -> None:
        if not ok or not self.speed_first:
            return
        ms = (time.perf_counter() - start) * 1000
        with self._lock:
            prev = self._latency.get(name)
            self._latency[name] = ms if prev is None else prev * 0.7 + ms * 0.3

    def speed_report(self) -> str:
        """供状态栏展示的测速摘要，如 '最快:腾讯 120ms'。"""
        with self._lock:
            if not self._latency:
                return ""
            fastest = min(self._latency.items(), key=lambda kv: kv[1])
        return f"最快:{SOURCE_LABEL.get(fastest[0], fastest[0])} {int(fastest[1])}ms"

    def latency_report(self) -> tuple[str, int]:
        """返回 (最快数据源名称, 延迟毫秒)，无数据时返回 ("", 0)。"""
        with self._lock:
            if not self._latency:
                return "", 0
            fastest = min(self._latency.items(), key=lambda kv: kv[1])
        return SOURCE_LABEL.get(fastest[0], fastest[0]), int(fastest[1])

    @staticmethod
    def _fresher(old: Quote | None, new: Quote | None) -> Quote | None:
        """多源合并时优先新鲜快照，避免计算正确但用了过期源导致结论错误。"""
        if new is None:
            return old
        if old is None or getattr(old, "status", "") != "ok":
            return new
        if getattr(new, "status", "") != "ok":
            return old
        # 盘前零现价快照（常伴随 -100%）绝不能覆盖有效的最近收盘价
        try:
            if float(getattr(new, "price", 0) or 0) <= 0:
                return old
            if float(getattr(old, "price", 0) or 0) <= 0:
                return new
        except (TypeError, ValueError):
            pass
        try:
            ot = str(getattr(old, "time", "") or "")[-8:]
            nt = str(getattr(new, "time", "") or "")[-8:]
            if nt and nt > ot:
                return new
        except Exception:
            pass
        return old

    # ---------- 全球标的（新浪 gb_/int_/hf_，与各源链解耦）----------
    @staticmethod
    def _split_global(codes: List[str]) -> tuple[List[str], List[str]]:
        """拆分为 (全球代码, 本地代码)；全球代码单独走新浪接口。"""
        glob = [c for c in codes if is_global_code(c)]
        local = [c for c in codes if not is_global_code(c)]
        return glob, local

    def _merge_chain(self, codes: List[str], names: List[str],
                     merged: Dict[str, Quote], used: List[str],
                     method: str = "fetch_quotes") -> None:
        if not codes:
            return
        order = [n for n in self._ordered(names) if n in self._providers]
        for name in order:
            # 同花顺对 sh./sz. 指数返回无关标的（如 12.08），指数类必须排除该源
            if name == "tonghuashun" and any(is_index_like_code(c) for c in codes):
                continue
            provider = self._providers[name]
            t0 = time.perf_counter()
            try:
                part = getattr(provider, method)(codes)
            except Exception:
                continue
            ok_any = any(getattr(q, "status", "") == "ok" for q in part.values())
            self._update_latency(name, t0, ok_any)
            if ok_any:
                used.append(name)
            for code, q in part.items():
                merged[code] = self._fresher(merged.get(code), q)
            if all(getattr(merged.get(c), "status", "") == "ok" for c in codes):
                break

    # ---------- 快照 ----------
    def fetch_quotes(self, codes: List[str]) -> Dict[str, Quote]:
        if not codes:
            return {}
        glob, local = self._split_global(codes)
        bk_codes = [c for c in local if c.startswith(("bk.", "pt."))]
        rest = [c for c in local if not c.startswith("bk.")]
        idx = [c for c in rest if is_index_like_code(c)]
        stk = [c for c in rest if not is_index_like_code(c)]
        merged: Dict[str, Quote] = {}
        used: List[str] = []
        if glob:
            merged.update(fetch_global_quotes(glob))
            used.append("sina")
        if bk_codes:
            merged.update(fetch_sector_index_quotes(bk_codes))
            used.append("eastmoney")
        if rest:
            self.maybe_probe()
            self._merge_chain(idx, self.chain_names, merged, used)
            self._merge_chain(stk, self.chain_names, merged, used)
        for code in codes:
            if code not in merged:
                merged[code] = Quote(code=code, status="error", message="所有行情源均不可用")
        self.last_used["quotes"] = "+".join(SOURCE_LABEL.get(u, u) for u in dict.fromkeys(used))
        return merged

    # ---------- 指数（独立源链，最多 5 家；全球指数/期货走新浪）----------
    def fetch_indices(self, codes: List[str]) -> Dict[str, Quote]:
        if not codes:
            return {}
        glob, local = self._split_global(codes)
        bk_codes = [c for c in local if c.startswith(("bk.", "pt."))]
        rest = [c for c in local if not c.startswith("bk.")]
        merged: Dict[str, Quote] = {}
        used: List[str] = []
        if glob:
            merged.update(fetch_global_quotes(glob))
            used.append("sina")
        if bk_codes:
            merged.update(fetch_sector_index_quotes(bk_codes))
            used.append("eastmoney")
        if rest:
            self.maybe_probe()
            self._merge_chain(rest, self.index_chain_names, merged, used, "fetch_indices")
        for code in codes:
            if code not in merged:
                merged[code] = Quote(code=code, status="error", message="所有指数源均不可用")
        self.last_used["indices"] = "+".join(SOURCE_LABEL.get(u, u) for u in dict.fromkeys(used))
        return merged

    # ---------- 分时 ----------
    def fetch_minutes(self, code: str) -> ChartData:
        if is_global_code(code):
            return ChartData(code=code, status="error",
                             message="全球标的（美股/指数/期货）暂仅提供实时行情，不支持分时明细")
        self.maybe_probe()
        order = [n for n in self._ordered(self.chain_names) if n in self._providers]
        tried: List[str] = []
        for name in order:
            provider = self._providers[name]
            t0 = time.perf_counter()
            try:
                data = provider.fetch_minutes(code)
            except Exception:
                continue
            tried.append(name)
            if data.status == "ok" and data.points:
                self._update_latency(name, t0, True)
                self.last_used["minutes"] = SOURCE_LABEL.get(name, name)
                return data
        self.last_used["minutes"] = "+".join(SOURCE_LABEL.get(t, t) for t in tried) or "无可用源"
        return ChartData(code=code, status="error", message="所有数据源均无分时数据（可能非交易时段）")

    # ---------- 日 K 线（东财专用，失败时尝试聚合链）----------
    def fetch_daily_kline(self, code: str, limit: int = 120) -> ChartData:
        if is_global_code(code):
            return ChartData(code=code, status="error",
                             message="全球标的（美股/指数/期货）暂仅提供实时行情，不支持日K线")
        em = self._providers.get("eastmoney")
        if em:
            try:
                data = em.fetch_daily_kline(code, limit)
                if data.status == "ok" and (getattr(data, "klines", None) or getattr(data, "points", None)):
                    return data
            except Exception:
                pass
        # 兜底：逐个源尝试（多数源不支持日K）
        for n in self._ordered(self.chain_names):
            p = self._providers.get(n)
            if not p or n == "eastmoney":
                continue
            try:
                data = p.fetch_daily_kline(code, limit)
                if data.status == "ok" and (getattr(data, "klines", None) or getattr(data, "points", None)):
                    return data
            except Exception:
                continue
        return ChartData(code=code, status="error", message="无可用日K数据源")

    def status_text(self) -> str:
        q = self.last_used.get("quotes", "-")
        return f"行情通道：{q}"

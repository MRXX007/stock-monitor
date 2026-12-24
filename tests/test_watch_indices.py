"""自选支持板块指数 / 大盘指数 / 环球各国指数回归。"""
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core.config import Config, normalize_code, normalize_index  # noqa: E402
from app.core.global_symbols import GLOBAL_INDICES, GLOBAL_SECTOR_INDICES  # noqa: E402
from app.core.sector_map import sector_of  # noqa: E402
from app.core.search import search_all  # noqa: E402
from app.data.eastmoney import _secid  # noqa: E402
from app.data.global_quote import fetch_sector_index_quotes  # noqa: E402


class WatchIndicesTest(unittest.TestCase):
    def test_normalize_code_and_index(self):
        cases = {
            "600519": "600519.SH",
            "BK1036": "bk.1036",
            "bk.0447": "bk.0447",
            "zs.H30184": "zs.h30184",
            "sh.000001": "sh.000001",
            "上证指数": "sh.000001",
            "沪深300": "sh.000300",
            "int_fchi": "int_fchi",
            "法国CAC40": "int_fchi",
            "int_hangseng": "int_hangseng",
            "恒生指数": "int_hangseng",
            "gb_aapl": "gb_aapl",
            "AAPL": "gb_aapl",
            "hf_GC": "hf_GC",
        }
        for raw, want in cases.items():
            self.assertEqual(normalize_code(raw), want, raw)
        # 指数模式对纯 6 位数字按指数规则归一化
        index_cases = {
            "sh.000001": "sh.000001", "上证指数": "sh.000001",
            "沪深300": "sh.000300", "bk.1036": "bk.1036",
            "BK1036": "bk.1036", "int_fchi": "int_fchi",
            "法国CAC40": "int_fchi", "恒生指数": "int_hangseng",
        }
        for raw, want in index_cases.items():
            self.assertEqual(normalize_index(raw), want, raw)

    def test_secid_mapping(self):
        self.assertEqual(_secid("bk.1036"), "90.BK1036")
        self.assertEqual(_secid("zs.H30184"), "2.H30184")
        self.assertEqual(_secid("sh.000001"), "1.000001")
        self.assertEqual(_secid("int_gdaxi"), "100.GDAXI")
        self.assertEqual(_secid("int_dji"), "100.DJIA")

    def test_search_catalog(self):
        for kw, code in (("半导体", "bk.1036"), ("上证指数", "sh.000001"),
                         ("德国DAX30", "int_dax"), ("法国CAC40", "int_fchi")):
            codes = [r.code for r in search_all(kw, limit=20)]
            self.assertIn(code, codes, kw)

    def test_config_add_stock(self):
        path = tempfile.mktemp(suffix=".json")
        try:
            cfg = Config(path)
            for raw, want in (("bk.1036", "bk.1036"), ("sh.000001", "sh.000001"),
                              ("int_fchi", "int_fchi"), ("int_gdaxi", "int_gdaxi")):
                ok, code = cfg.add_stock(raw)
                self.assertTrue(ok, raw)
                self.assertEqual(code, want)
            # 中文名称映射到已加入代码时按重复拒绝
            ok, msg = cfg.add_stock("上证指数")
            self.assertFalse(ok)
            self.assertIn("已在自选", msg)
            self.assertIn("bk.1036", cfg.watchlist())
            self.assertIn("sh.000001", cfg.watchlist())
            self.assertIn("int_fchi", cfg.watchlist())
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_sector_thumbnail(self):
        self.assertEqual(sector_of("bk.1036"), ("板块", "板块指数"))
        self.assertEqual(sector_of("zs.H30184"), ("板块", "板块指数"))
        self.assertEqual(sector_of("sh.000001"), ("大盘", "大盘指数"))
        self.assertEqual(sector_of("int_fchi"), ("指数", "全球市场·指数"))

    def test_catalog_sizes(self):
        self.assertGreaterEqual(len(GLOBAL_INDICES), 20)
        self.assertGreaterEqual(len(GLOBAL_SECTOR_INDICES), 10)

    def test_sector_quote_fallback_clist(self):
        """ulist 失败时 clist 分页兜底可解析板块行情（离线 mock）。"""
        import app.data.eastmoney as em
        import app.data.global_quote as gq
        orig = em._http_get
        calls = {"n": 0}

        def fake_get(url):
            calls["n"] += 1
            import urllib.parse as _up
            plain = _up.unquote(url)
            if "ulist.np/get" in plain:
                raise RuntimeError("限流")
            if "clist/get" in plain and "t:2" in plain:
                return {"data": {"diff": [
                    {"f12": "BK1036", "f14": "半导体", "f2": 2035.42,
                     "f3": 0.20, "f4": 4.06, "f18": 2031.36},
                ]}}
            return {"data": {"diff": []}}

        em._http_get = fake_get
        try:
            out = fetch_sector_index_quotes(["bk.1036", "bk.0447"])
            self.assertEqual(out["bk.1036"].status, "ok")
            self.assertEqual(out["bk.1036"].name, "半导体")
            self.assertAlmostEqual(out["bk.1036"].price, 2035.42)
            self.assertAlmostEqual(out["bk.1036"].change_pct, 0.20)
            self.assertEqual(out["bk.0447"].status, "error")
        finally:
            em._http_get = orig


if __name__ == "__main__":
    unittest.main()

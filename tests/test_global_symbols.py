"""全球标的：归一化 / 名称 / 字段解析 / 混合路由 / 检索（离线，不依赖网络）。"""
from __future__ import annotations

import os
import tempfile
import unittest

from app.core.config import Config, normalize_code, normalize_index
from app.core.global_symbols import (
    GLOBAL_SYMBOL_CATALOG, global_code_by_name, global_name,
    is_global_code, is_sector_code, normalize_global_code, search_global,
)
from app.core.indices import index_name
from app.core.search import search_all
from app.data.global_quote import parse_line


class TestNormalize(unittest.TestCase):
    def test_bare_ticker(self):
        self.assertEqual(normalize_code("aapl"), "gb_aapl")
        self.assertEqual(normalize_code("AAPL"), "gb_aapl")
        self.assertEqual(normalize_code("NVDA"), "gb_nvda")

    def test_prefixed_codes(self):
        self.assertEqual(normalize_index("int_hangseng"), "int_hangseng")
        self.assertEqual(normalize_index("hf_gc"), "hf_GC")  # 新浪对 hf_ 大小写敏感
        self.assertEqual(normalize_index("gb_$sox"), "gb_$sox")

    def test_chinese_names(self):
        self.assertEqual(normalize_code("苹果"), "gb_aapl")
        self.assertEqual(normalize_index("恒生指数"), "int_hangseng")
        self.assertEqual(normalize_index("纽约黄金"), "hf_GC")
        self.assertEqual(global_code_by_name("费城半导体"), "gb_$sox")

    def test_a_share_unchanged(self):
        self.assertEqual(normalize_code("600519"), "600519.SH")
        self.assertEqual(normalize_index("000300"), "sh.000300")
        self.assertFalse(is_global_code("600519.SH"))
        self.assertTrue(is_global_code("gb_aapl"))

    def test_normalize_global_code(self):
        self.assertEqual(normalize_global_code("$sox"), "gb_$sox")
        self.assertEqual(normalize_global_code("GC"), "hf_GC")
        self.assertEqual(normalize_global_code("hangseng"), "int_hangseng")
        self.assertEqual(normalize_global_code(""), "")

    def test_catalog_integrity(self):
        codes = [s.code for s in GLOBAL_SYMBOL_CATALOG]
        self.assertEqual(len(codes), len(set(codes)))
        for s in GLOBAL_SYMBOL_CATALOG:
            self.assertTrue(is_global_code(s.code) or is_sector_code(s.code))
            self.assertEqual(global_name(s.code), s.name)
            self.assertEqual(index_name(s.code), s.name)

    def test_search_global(self):
        self.assertIn("gb_aapl", [s.code for s in search_global("苹果")])
        self.assertIn("hf_GC", [s.code for s in search_global("GC", market="期货")])
        self.assertNotIn("gb_aapl", [s.code for s in search_global("苹果", market="指数")])


class TestParseLine(unittest.TestCase):
    def test_gb_fields(self):
        # 名称,现价,涨跌幅,时间,涨跌额,字段5(非昨收),...,字段26昨收
        line = 'var hq_str_gb_aapl="苹果,342.0100,1.26,2026-12-22 09:14:33,4.2500,336.1950";'
        q = parse_line(line)
        self.assertIsNotNone(q)
        self.assertEqual(q.code, "gb_aapl")
        self.assertEqual(q.name, "苹果")
        self.assertEqual(q.price, 342.01)
        self.assertEqual(q.change_pct, 1.26)
        # 昨收用 现价-涨跌额 反推，不能取字段5
        self.assertAlmostEqual(q.prev_close, 337.76, places=2)
        self.assertNotAlmostEqual(q.prev_close, 336.195, places=2)

    def test_int_fields(self):
        line = 'var hq_str_int_hangseng="恒生指数,22247.770,32.970,0.150";'
        q = parse_line(line)
        self.assertIsNotNone(q)
        self.assertEqual(q.price, 22247.77)
        self.assertEqual(q.change_pct, 0.15)
        self.assertAlmostEqual(q.prev_close, 22214.8, places=2)

    def test_hf_fields(self):
        line = ('var hq_str_hf_GC="3630.583,,3631.600,3632.000,3646.400,3620.300,'
                '09:38:33,3635.900,3635.600,0,1,4,2026-12-22,纽约黄金,0";')
        q = parse_line(line)
        self.assertIsNotNone(q)
        self.assertEqual(q.name, "纽约黄金")
        self.assertEqual(q.price, 3630.583)
        self.assertEqual(q.prev_close, 3635.9)
        self.assertAlmostEqual(q.change_pct, (3630.583 / 3635.9 - 1) * 100, places=2)

    def test_empty_line(self):
        self.assertIsNone(parse_line('var hq_str_hf_gc="";'))


class TestSearch(unittest.TestCase):
    def test_global_in_search_all(self):
        aapl = [r for r in search_all("苹果", limit=12) if r.code == "gb_aapl"]
        self.assertTrue(aapl)
        self.assertEqual(aapl[0].type, "股票")
        hsi = [r for r in search_all("恒生", limit=12) if r.code == "int_hangseng"]
        self.assertTrue(hsi)
        self.assertEqual(hsi[0].type, "指数")


class TestConfigPersistence(unittest.TestCase):
    def test_add_global_codes(self):
        tmp = tempfile.mktemp(suffix=".json")
        try:
            c = Config(tmp)
            self.assertTrue(c.add_stock("gb_aapl")[0])
            self.assertTrue(c.add_index("int_hangseng")[0])
            self.assertTrue(c.add_index("hf_GC")[0])
            c2 = Config(tmp)
            self.assertIn("gb_aapl", c2.watchlist())
            self.assertIn("int_hangseng", c2.indices())
            self.assertIn("hf_GC", c2.indices())
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


class TestConceptHeatmap(unittest.TestCase):
    def test_us_concept_count(self):
        from app.data.sector import US_THEME_SECTORS
        self.assertGreaterEqual(len(US_THEME_SECTORS), 40)
        codes = [c for c, _ in US_THEME_SECTORS]
        self.assertEqual(len(codes), len(set(codes)))
        names = [n for _, n in US_THEME_SECTORS]
        for kw in ("半导体", "机器人", "人工智能", "太阳能", "生物科技", "稀土"):
            self.assertTrue(any(kw in n for n in names), f"缺少概念 {kw}")

    def test_industry_concept_filter(self):
        from app.data.sector import filter_industry_concepts
        from app.data.sector import SectorItem
        items = [SectorItem(code=str(i), name=n, pct=0.0) for i, n in enumerate([
            "减速器", "固态电池", "稀土永磁", "CRO", "工业母机",  # 行业细分
            "昨日涨停", "社保重仓", "海南自贸区", "特斯拉概念", "科创板做市股",
            "中概股回归", "周期股", "高股息100", "含可转债",  # 非行业
        ])]
        kept = [it.name for it in filter_industry_concepts(items)]
        for n in ("减速器", "固态电池", "稀土永磁", "CRO", "工业母机"):
            self.assertIn(n, kept)
        for n in ("昨日涨停", "社保重仓", "海南自贸区", "特斯拉概念",
                  "科创板做市股", "中概股回归", "周期股", "高股息100", "含可转债"):
            self.assertNotIn(n, kept)


if __name__ == "__main__":
    unittest.main()

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.layers.core_position import CoreConfig, CorePositionLayer, CORE_UNIVERSE


class TestCoreRules(unittest.TestCase):
    def test_universe_defined(self):
        for cat in ("broad_etf", "sector_etf", "dividend", "trend"):
            self.assertTrue(CORE_UNIVERSE[cat])

    def test_in_universe(self):
        layer = CorePositionLayer()
        self.assertTrue(layer.in_universe("沪深300ETF", "broad_etf"))
        self.assertFalse(layer.in_universe("某题材小盘股", "broad_etf"))

    def test_can_support_t(self):
        layer = CorePositionLayer()
        ok, _ = layer.can_support_t("沪深300ETF", 20.0, category="broad_etf")
        self.assertTrue(ok)
        no, why = layer.can_support_t("沪深300ETF", 0.0, category="broad_etf")
        self.assertFalse(no)
        self.assertIn("无底仓", why)
        no2, why2 = layer.can_support_t("题材股", 10.0)
        self.assertFalse(no2)
        self.assertIn("非底仓池", why2)

    def test_single_pct_cap(self):
        cfg = CoreConfig(max_single_pct=15.0)
        layer = CorePositionLayer(cfg)
        v = layer.evaluate("沪深300ETF", "broad_etf", 0, 0.1, 1.0, 0.05, 0)
        self.assertLessEqual(v.suggested_pct, 15.0)
        self.assertIn("单票上限", v.reason)

    def test_rules_output(self):
        layer = CorePositionLayer()
        r = layer.rules()
        self.assertEqual(r["max_single_pct"], 20.0)
        self.assertEqual(r["max_sector_pct"], 30.0)
        self.assertEqual(r["rebalance_cycle"], "monthly")
        self.assertIn("universe", r)

    def test_no_buy_words_in_view(self):
        layer = CorePositionLayer()
        v = layer.evaluate("高股息组合", "dividend", 5.0, 0.1, 1.0, 0.1, 10)
        text = str(v.to_dict())
        for w in ("买入", "卖出", "买点", "卖点", "必涨"):
            self.assertNotIn(w, text)


if __name__ == "__main__":
    unittest.main()


class TestTBudget(unittest.TestCase):
    def test_t_budget_layers(self):
        layer = CorePositionLayer()
        b = layer.t_budget(20.0, held_shares=10000)
        self.assertEqual(b["core_floor_pct"], 15.0)
        self.assertEqual(b["t_tradable_pct"], 5.0)  # 20-15
        self.assertGreater(b["t_tradable_shares"], 0)
        self.assertIn("不侵蚀", b["anti_erosion"])

    def test_no_erosion_when_low(self):
        layer = CorePositionLayer()
        b = layer.t_budget(12.0, held_shares=10000)  # 持仓<下限
        self.assertEqual(b["core_floor_pct"], 12.0)  # 保留下限不超过持仓
        self.assertEqual(b["t_tradable_pct"], 0.0)   # 无可用额度

    def test_single_cap(self):
        layer = CorePositionLayer()
        b = layer.t_budget(40.0, held_shares=10000)
        self.assertLessEqual(b["t_tradable_pct"], 20.0)  # 单票上限

    def test_rules_has_floor(self):
        layer = CorePositionLayer()
        self.assertEqual(layer.rules()["core_floor_pct"], 15.0)

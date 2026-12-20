import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.quant.discipline_advisor import (AdvisorConfig, Advisory,
                                          DisciplineAdvisor)

BANNED = ("买入", "卖出", "买点", "卖点", "buy", "sell")


class TestAdvisor(unittest.TestCase):
    def setUp(self):
        self.advisor = DisciplineAdvisor()

    def _base(self, **kw):
        args = dict(code="600519.SH", bar=10, day="2026-12-20", price=10.0,
                    day_high=10.5, day_low=9.5, scenario="range",
                    current_pct=0, total_pct=0, held_bars=0, recent_changes=0)
        args.update(kw)
        return self.advisor.advise(**args)

    def test_no_buy_sell_words(self):
        """所有输出不得含买卖字样。"""
        for recs in [
            self._base(),
            self._base(price=10.49, day_high=10.5),  # 追高
            self._base(current_pct=25, total_pct=80),  # 仓位超限
            self._base(factor_scores={"trend.momentum": 2.1, "flow.big_order": -0.8}),
            self._base(scenario="uptrend"),
        ]:
            for a in recs:
                text = a.title + a.detail + a.condition + str(a.data)
                for word in BANNED:
                    self.assertNotIn(word, text, f"{a.kind} 含禁止词 {word}")

    def test_factor_label_is_reference(self):
        recs = self._base(factor_scores={"trend.momentum": 2.1,
                                         "flow.big_order": -0.8},
                          factor_explain={"trend.momentum": "趋势参考"})
        panel = [a for a in recs if a.kind == "factor_explain"]
        self.assertEqual(len(panel), 1)
        self.assertEqual(panel[0].data["label"], "参考/解释")
        scores = {i["factor"]: i["score"] for i in panel[0].data["items"]}
        self.assertEqual(scores["trend.momentum"], 2.1)
        self.assertEqual(scores["flow.big_order"], -0.8)

    def test_chase_high_debounce(self):
        a1 = self._base(price=10.49, day_high=10.5, bar=10)
        self.assertTrue(any(x.kind == "chase_high" for x in a1))
        a2 = self._base(price=10.49, day_high=10.5, bar=11)  # 去抖期内
        self.assertFalse(any(x.kind == "chase_high" for x in a2))
        a3 = self._base(price=10.49, day_high=10.5, bar=14)  # 3 bar 后
        self.assertTrue(any(x.kind == "chase_high" for x in a3))

    def test_loss_streak_circuit(self):
        for _ in range(3):
            self.advisor.record_loss("600519.SH")
        recs = self._base()
        circuit = [a for a in recs if a.kind == "loss_streak"]
        self.assertTrue(circuit)
        self.assertEqual(circuit[0].level, "block")

    def test_per_stock_isolation(self):
        for _ in range(3):
            self.advisor.record_loss("600519.SH")
        a = self.advisor.advise("600519.SH", 10, "2026-12-20", 10, 10.5, 9.5,
                                "range", 0, 0, 0, 0)
        b = self.advisor.advise("000858.SZ", 10, "2026-12-20", 10, 10.5, 9.5,
                                "range", 0, 0, 0, 0)
        self.assertTrue(any(x.kind == "loss_streak" for x in a))
        self.assertFalse(any(x.kind == "loss_streak" for x in b))

    def test_scenario_and_position(self):
        recs = self._base(scenario="downtrend", current_pct=25, total_pct=80)
        kinds = {a.kind for a in recs}
        self.assertIn("scenario_reduce", kinds)
        self.assertIn("position_cap", kinds)
        # 优先级排序
        priorities = [a.priority for a in recs]
        self.assertEqual(priorities, sorted(priorities))

    def test_min_holding(self):
        recs = self._base(current_pct=20, held_bars=2, scenario="uptrend")
        self.assertTrue(any(a.kind == "min_holding" for a in recs))

    def test_configurable(self):
        cfg = AdvisorConfig(chase_high_pct=1.0, min_holding_bars=10)
        adv = DisciplineAdvisor(cfg)
        recs = adv.advise("X", 10, "d", 10.0, 10.5, 9.5, "uptrend",
                          20, 20, 3, 0)
        # 价格位置 50%，未达 99% 阈值，无追高
        self.assertFalse(any(x.kind == "chase_high" for x in recs))
        self.assertTrue(any(x.kind == "min_holding" for x in recs))

    def test_to_dict_has_disclaimer(self):
        recs = self._base()
        d = recs[0].to_dict()
        self.assertIn("disclaimer", d)
        self.assertIn("condition", d)
        self.assertIn("debounce", d)
        self.assertIn("config_key", d)


if __name__ == "__main__":
    unittest.main()

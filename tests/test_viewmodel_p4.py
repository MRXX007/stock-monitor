import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.quant.viewmodel import (build_leading_rows, build_learning_view,
                                 build_recommend_rows)


class TestRecommendViewModel(unittest.TestCase):
    def test_recommend_rows(self):
        rows = build_recommend_rows([
            {"code": "600519.SH", "kind": "buy", "score": 62, "confidence": 0.48,
             "price": 1500.0, "target_price": 1520.0, "stop_price": 1490.0,
             "reasons": ["指标背离 35%", "均价线偏离 30%"],
             "explain": {"counter": "反向因素：量能"}},
            {"code": "000858.SZ", "kind": "sell", "score": 71, "confidence": 0.51},
        ])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].code, "000858.SZ")  # 按分数降序
        self.assertEqual(rows[1].tag, "买入参考")
        self.assertIn("指标背离", rows[1].reason)
        self.assertIn("反向因素", rows[1].note)

    def test_leading_rows(self):
        rows = build_leading_rows([
            {"code": "000858.SZ", "direction": "up_risk", "level": "watch",
             "score": 38, "confidence": 0.46, "reasons": ["放量滞涨"],
             "since_extreme_minutes": 0, "model_used": False},
        ])
        self.assertEqual(rows[0].tag, "高位风险")
        self.assertEqual(rows[0].level, "提前观察")
        self.assertIn("规则分", rows[0].note)

    def test_learning_view(self):
        view = build_learning_view(
            {"metrics": {"ic": 0.1, "ir": 0.2}},
            {"up_risk": {"seen": 120, "best_auc": 0.61,
                         "history": [{"action": "updated", "accuracy": 0.55, "note": "ok"}],
                         "model": {"fitted": True}}},
        )
        self.assertIn("模型参与", view.state)
        self.assertEqual(view.samples, 120)
        self.assertAlmostEqual(view.auc, 0.61)

    def test_learning_view_disabled(self):
        view = build_learning_view({}, {})
        self.assertIn("样本积累中", view.state)
        self.assertEqual(view.samples, 0)

    def test_bad_data_no_exception(self):
        self.assertEqual(build_recommend_rows(None), [])
        self.assertEqual(build_leading_rows([None, "bad"]), [])
        self.assertEqual(build_recommend_rows([{"score": "NaN"}])[0].score, 0.0)


if __name__ == "__main__":
    unittest.main()

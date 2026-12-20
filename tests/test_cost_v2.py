import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.layers.cost import (calc_round_trip_cost, check_net_margin,
                             COMMISSION_RATE, MIN_COMMISSION, STAMP_RATE,
                             TAX_BASIS_DATE)


class TestCostV2(unittest.TestCase):
    def test_commission_min_five(self):
        # 小额：佣金按最低5元，双边10元
        r = calc_round_trip_cost(10000, "stock")
        self.assertEqual(r.commission_yuan, 10.0)  # 5元×2

    def test_commission_rate(self):
        # 大额：佣金按万2.5×金额，100万→250元×2=500
        r = calc_round_trip_cost(1_000_000, "stock")
        self.assertEqual(r.commission_yuan, 500.0)

    def test_stamp_sell_5bp(self):
        r = calc_round_trip_cost(1_000_000, "stock")
        self.assertEqual(r.stamp_yuan, 500.0)  # 0.05%×100万=500

    def test_etf_no_stamp(self):
        s = calc_round_trip_cost(1_000_000, "stock")
        e = calc_round_trip_cost(1_000_000, "etf")
        self.assertGreater(s.total_yuan, e.total_yuan)
        self.assertEqual(e.stamp_yuan, 0.0)

    def test_tax_basis_date(self):
        r = calc_round_trip_cost(10000, "stock")
        self.assertEqual(r.to_dict()["tax_basis_date"], TAX_BASIS_DATE)

    def test_net_margin_with_amount(self):
        # 大额股票：成本约 500(佣金)+500(印花)+500(滑点)=1500元/100万=15bp=0.15%
        c = check_net_margin(0.5, "stock", amount=1_000_000, min_net_margin_pct=0.05)
        self.assertTrue(c.passed)
        self.assertAlmostEqual(c.cost_pct, 0.15, places=2)
        self.assertIn("最低5元", c.detail)
        self.assertIn(TAX_BASIS_DATE, c.detail)

    def test_net_margin_etf_lower(self):
        s = check_net_margin(0.2, "stock", amount=1_000_000)
        e = check_net_margin(0.2, "etf", amount=1_000_000)
        self.assertGreater(e.net_margin_pct, s.net_margin_pct)

    def test_small_amount_higher_bps(self):
        # 小额因最低佣金，bp 更高
        small = calc_round_trip_cost(10000, "stock")
        big = calc_round_trip_cost(1_000_000, "stock")
        self.assertGreater(small.total_bps, big.total_bps)


if __name__ == "__main__":
    unittest.main()

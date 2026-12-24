"""盘前零现价快照回归：不得算出 -100% 跌幅，也不得覆盖有效收盘价。"""
import unittest

from app.core.models import Quote
from app.data.eastmoney import EastmoneyProvider
from app.data.failover import FailoverProvider
from app.data.sina import SinaProvider
from app.data.tencent import TencentProvider


class PreMarketQuoteTest(unittest.TestCase):
    def test_sina_zero_price_rejected(self):
        # 盘前新浪原始行：现价 0.000、昨收 1530.000
        f = ["贵州茅台", "0.000", "1530.000", "0.000", "0.000", "0.000",
             "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0",
             "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "09:18:00"]
        q = SinaProvider._to_quote("600519.SH", f)
        self.assertEqual(q.status, "error")
        self.assertEqual(q.price, 0.0)
        self.assertEqual(q.change_pct, 0.0)

    def test_sina_zero_index_rejected(self):
        f = ["上证指数", "0.00", "0.00", "0.00", "0", "0"]
        q = SinaProvider._to_index_quote("sh.000001", f)
        self.assertEqual(q.status, "error")

    def test_eastmoney_zero_price_rejected(self):
        q = EastmoneyProvider()._parse_quote("600519.SH", {
            "f43": "-", "f60": 153000, "f169": "-", "f170": "-", "f58": "贵州茅台", "f59": 2})
        self.assertEqual(q.status, "error")
        self.assertEqual(q.change_pct, 0.0)

    def test_tencent_zero_price_rejected(self):
        f = ["v_sh600519", "贵州茅台", "600519", "0.00", "1530.00", "0", "0", "0",
             "0"] * 5
        q = TencentProvider._to_quote("600519.SH", f)
        self.assertEqual(q.status, "error")

    def test_fresher_never_accepts_zero_price(self):
        valid = Quote(code="600519.SH", name="贵州茅台", price=1530.0,
                      change_pct=1.94, time="16:14:48", status="ok")
        premarket = Quote(code="600519.SH", name="贵州茅台", price=0.0,
                          change_pct=-100.0, time="09:18:00", status="ok")
        merged = FailoverProvider._fresher(valid, premarket)
        self.assertIs(merged, valid)
        self.assertEqual(merged.change_pct, 1.94)


if __name__ == "__main__":
    unittest.main()

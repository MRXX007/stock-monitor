import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.models import MinutePoint
from app.layers.arbiter import LayerArbiter
from app.layers.backtest_event import run_event_backtest
from app.layers.backtest_intraday import TCost, run_intraday_backtest
from app.layers.core_position import CoreConfig, CorePositionLayer
from app.layers.event import (EventEngine, MarketEvent, RISK, POLICY, RUMOR,
                              classify_event)
from app.layers.intraday import IntradayTEngine, TConfig, market_state


def make_minutes(n=180, mode="range"):
    pts = []
    price = 10.0
    for i in range(n):
        if mode == "up":
            price *= 1.0008
        elif mode == "down":
            price *= 0.9992
        else:
            price *= 1 + 0.004 * ((i % 20) - 10) / 10.0
        avg = 10.0 + 0.002 * ((i % 20) - 10)
        pts.append(MinutePoint(f"{9+i//60:02d}:{i%60:02d}", round(price, 4),
                               round(avg, 4), 1000.0 + (i % 5) * 100))
    return pts


class TestIntradayT(unittest.TestCase):
    def test_market_states(self):
        up = [10 * (1 + 0.001 * i) for i in range(30)]
        down = [10 * (1 - 0.001 * i) for i in range(30)]
        flat = [10 + 0.01 * (i % 5) for i in range(30)]
        self.assertEqual(market_state(up, 3.5), "main_rally")
        self.assertEqual(market_state(down, -3.5), "one_way_down")
        self.assertEqual(market_state([10] * 30, 9.9), "limit_up_locked")

    def test_disable_in_one_way(self):
        eng = IntradayTEngine()
        for mode, pct in (("up", 4.0), ("down", -4.0)):
            h = eng.evaluate("X", make_minutes(180, mode), pct, base_position=1.0)
            self.assertFalse(h.enabled)
            self.assertIn("禁用", h.reason)

    def test_daily_limit(self):
        eng = IntradayTEngine()
        for i in range(2):
            eng.record("X", "positive_t", i * 20, 10.0)
        # 构造触发条件：持续下跌 + 缩量 + 最后一根明显回升（企稳）
        pts = []
        for i in range(180):
            if i < 176:
                price, vol = 10.0 - 0.002 * i, 1000.0
            elif i < 179:
                price, vol = 9.65 - 0.01 * (i - 176), 100.0
            else:
                price, vol = 9.67, 100.0
            pts.append(MinutePoint(f"{9+i//60:02d}:{i%60:02d}", price, 10.0, vol))
        h = eng.evaluate("X", pts, 0.5, base_position=1.0)
        self.assertFalse(h.enabled)
        self.assertIn("上限", h.reason)

    def test_no_auto_trade_in_output(self):
        h = eng = IntradayTEngine().evaluate("X", make_minutes(), 0.5, base_position=1.0)
        d = h.to_dict()
        self.assertIn("不自动交易", d["disclaimer"])
        for word in ("买入", "卖出", "下单"):
            self.assertNotIn(word, str(d))

    def test_cost_model(self):
        tc = TCost()
        self.assertGreater(tc.round_trip_bps(100000), 0)


class TestEventEngine(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify_event("某公司被证监会立案调查", "证券时报")[0], "risk")
        self.assertEqual(classify_event("央行宣布降准", "新华社")[0], "policy")
        self.assertEqual(classify_event("网传某股将重组", "自媒体")[0], "rumor")

    def test_future_function_guard(self):
        ee = EventEngine()
        ev = MarketEvent("e1", publish_ts=200.0, title="证监会立案", source="证监会",
                         related=["600519.SH"])
        ee.ingest(ev)
        # as_of 早于发布 → 不参与
        self.assertEqual(ee.evaluate("e1", 100.0), [])
        # 发布后 → 风险动作
        acts = ee.evaluate("e1", 300.0)
        self.assertTrue(acts)
        self.assertEqual(acts[0].action, "block_add")

    def test_low_credibility_ignored(self):
        ee = EventEngine(min_credibility=3)
        ev = MarketEvent("e2", publish_ts=1.0, title="证监会立案", source="自媒体",
                         related=["X"])
        ee.ingest(ev)
        self.assertEqual(ee.evaluate("e2", 100.0), [])

    def test_priced_in_no_chase(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e3", publish_ts=1.0, title="央行降准", source="新华社",
                              related=["X"]))
        ee.mark_priced_in("e3", high_open_pct=5.0)
        acts = ee.evaluate("e3", 100.0)
        self.assertTrue(any(a.action == "no_chase" for a in acts))

    def test_no_buy_signal(self):
        ee = EventEngine()
        ee.ingest(MarketEvent("e4", publish_ts=1.0, title="降准", source="新华社",
                              related=["X"]))
        acts = ee.evaluate("e4", 100.0)
        for a in acts:
            self.assertNotIn("买入", a.message)
            self.assertNotIn("买点", a.message)


class TestPriority(unittest.TestCase):
    def test_event_overrides_intraday(self):
        arb = LayerArbiter()
        arb.events.ingest(MarketEvent("e5", publish_ts=1.0, title="立案调查",
                                      source="证监会", related=["X"]))
        hint = IntradayTEngine().evaluate("X", make_minutes(), 0.5, base_position=1.0)
        hint.enabled = True
        items = arb.arbitrate(as_of_ts=100.0, t_hint=hint)
        t = [x for x in items if x.get("layer") == "intraday_t"][0]
        self.assertFalse(t["enabled"])
        self.assertIn("事件风险", t["reason"])

    def test_product_view_contract(self):
        arb = LayerArbiter()
        view = arb.product_view(as_of_ts=100.0)
        from app.service.product_contract import check_product_view
        self.assertEqual(check_product_view(view), [])


class TestBacktest(unittest.TestCase):
    def test_intraday_insufficient(self):
        r = run_intraday_backtest(make_minutes(50), 0.5)
        self.assertFalse(r["feasible"])
        self.assertIn("数据不足", r["note"])

    def test_intraday_cost_and_modes(self):
        r = run_intraday_backtest(make_minutes(180, "range"), 0.5)
        self.assertTrue(r["feasible"])
        for mode in ("rule", "random", "grid", "none"):
            self.assertIn(mode, r["modes"])
            self.assertGreater(r["modes"][mode]["cost_bps"], 0)

    def test_event_insufficient(self):
        r = run_event_backtest([], {}, [])
        self.assertFalse(r["feasible"])
        self.assertIn("不能做", r["note"])

    def test_event_future_guard(self):
        ev = MarketEvent("e6", publish_ts=200.0, title="降准", source="新华社",
                         related=["X"])
        r = run_event_backtest([ev], {"X": [(100.0, 1.0), (150.0, 2.0)]},
                               [(100.0, 0.1), (150.0, 0.2)])
        self.assertFalse(r["feasible"])  # 事件后无足够数据


class TestCorePosition(unittest.TestCase):
    def test_volatility_budget(self):
        layer = CorePositionLayer()
        low = layer.evaluate("ETF_A", "broad_etf", 0, 0.2, 0.5, 0.10, 0)
        high = layer.evaluate("ETF_B", "broad_etf", 0, 0.2, 0.5, 0.50, 0)
        self.assertGreater(low.suggested_pct, high.suggested_pct)

    def test_rebalance_limit(self):
        cfg = CoreConfig(max_rebalance_per_month=1)
        layer = CorePositionLayer(cfg)
        layer.new_month("2026-12")
        layer.record_rebalance()
        v = layer.evaluate("X", "dividend", 5.0, 0.1, 1.0, 0.1, 10)
        self.assertIn("用尽", v.reason)


if __name__ == "__main__":
    unittest.main()

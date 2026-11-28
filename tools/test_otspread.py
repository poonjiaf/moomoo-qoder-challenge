#!/usr/bin/env python3
"""Offline tests for otspread.py and option_book.py. No broker calls.

    python3 tools/test_otspread.py
"""

import json
import sys
import tempfile
import unittest
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import option_book  # noqa: E402
import otspread  # noqa: E402

ET = ZoneInfo("America/New_York")
TODAY = "2026-11-19"
CLOCK = datetime(2026, 11, 19, 14, 0, tzinfo=ET)
UPDATED = int(CLOCK.timestamp() * 1000)


def q(bid, ask):
    return {"bid_price": f"{bid:.2f}", "ask_price": f"{ask:.2f}",
            "data_date": TODAY, "update_time": UPDATED}


class SignalTests(unittest.TestCase):
    def test_bear_fires_below_open_and_below_high(self):
        book = otspread.PLAYBOOKS[0]
        sig = otspread.signal_for(book, {"open": 738.49, "ref_high": 734.51, "ref_low": 732.0}, 731.88)
        self.assertTrue(sig["ok"])
        self.assertEqual(sig["side"], "call")
        self.assertAlmostEqual(sig["reference"], 734.51)

    def test_bear_refuses_when_break_is_too_small(self):
        book = otspread.PLAYBOOKS[0]
        sig = otspread.signal_for(book, {"open": 735.0, "ref_high": 736.0, "ref_low": 733.0}, 734.0)
        self.assertFalse(sig["ok"])
        self.assertIn("below the open", sig["why"])

    def test_bear_refuses_above_rejected_high(self):
        book = otspread.PLAYBOOKS[0]
        sig = otspread.signal_for(book, {"open": 740.0, "ref_high": 730.0, "ref_low": 728.0}, 731.0)
        self.assertFalse(sig["ok"])
        self.assertIn("above the rejected high", sig["why"])

    def test_bull_mirror(self):
        book = otspread.PLAYBOOKS[3]  # OTBullQQQ
        sig = otspread.signal_for(book, {"open": 660.0, "ref_high": 664.0, "ref_low": 657.4}, 663.0)
        self.assertTrue(sig["ok"])
        self.assertEqual(sig["side"], "put")
        self.assertAlmostEqual(sig["reference"], 657.4)

    def test_bear_and_bull_cannot_both_fire(self):
        refs = {"open": 735.0, "ref_high": 734.0, "ref_low": 731.0}
        for spot_px in (720.0, 730.0, 740.0, 750.0):
            bear = otspread.signal_for(otspread.PLAYBOOKS[0], refs, spot_px)["ok"]
            bull = otspread.signal_for(otspread.PLAYBOOKS[1], refs, spot_px)["ok"]
            self.assertFalse(bear and bull, spot_px)


class StrikeTests(unittest.TestCase):
    def setUp(self):
        self.chain = {733.0: {"CALL": "C733", "PUT": "P733"},
                      735.0: {"CALL": "C735", "PUT": "P735"},
                      736.0: {"CALL": "C736", "PUT": "P736"},
                      737.0: {"CALL": "C737"},
                      744.0: {"CALL": "C744"}}

    def test_rounds_to_the_named_strike(self):
        self.assertEqual(otspread.nearest_strike(self.chain, 735.0, "CALL", up=True), 735.0)

    def test_missing_strike_moves_to_the_safe_side(self):
        self.assertEqual(otspread.nearest_strike(self.chain, 734.4, "CALL", up=True), 735.0)
        self.assertEqual(otspread.nearest_strike(self.chain, 734.6, "PUT", up=False), 733.0)

    def test_far_strike_is_refused(self):
        self.assertIsNone(otspread.nearest_strike(self.chain, 760.0, "CALL", up=True))


class SelectSpreadTests(unittest.TestCase):
    def setUp(self):
        self.saved = (otspread.quote_map, otspread.equity)
        self.chain = {
            735.0: {"CALL": "US.SPY261119C735000"},
            737.0: {"CALL": "US.SPY261119C737000"},
            742.0: {"CALL": "US.SPY261119C742000"},
            744.0: {"CALL": "US.SPY261119C744000"},
            746.0: {"CALL": "US.SPY261119C746000"},
        }
        self.quotes = {
            "US.SPY261119C735000": q(0.66, 0.68),
            "US.SPY261119C737000": q(0.32, 0.34),
            "US.SPY261119C742000": q(0.07, 0.09),
            "US.SPY261119C744000": q(0.02, 0.04),
            "US.SPY261119C746000": q(0.01, 0.03),
        }
        otspread.quote_map = lambda codes: {c: self.quotes[c] for c in codes if c in self.quotes}
        self.sig = {"side": "call", "reference": 734.6, "spot": 731.88}

    def tearDown(self):
        otspread.quote_map, otspread.equity = self.saved

    def test_picks_the_widest_spread_under_the_cap(self):
        book = otspread.PLAYBOOKS[0]
        picked = otspread.select_spread(book, self.sig, self.chain, TODAY, CLOCK, cap=4000)
        best = picked["best"]
        self.assertEqual(best["short_strike"], 735.0)
        self.assertEqual(best["width"], 7)          # 9-wide risks 4180, over the cap
        self.assertAlmostEqual(best["credit_mid"], 0.59)
        self.assertAlmostEqual(best["risk"], 3205.0)

    def test_respects_a_tighter_cap(self):
        book = otspread.PLAYBOOKS[0]
        picked = otspread.select_spread(book, self.sig, self.chain, TODAY, CLOCK, cap=1000)
        self.assertNotIn("best", picked)

    def test_rejects_a_thin_credit(self):
        for code, row in self.quotes.items():
            self.quotes[code] = dict(row, bid_price="0.01", ask_price="0.02")
        book = otspread.PLAYBOOKS[0]
        picked = otspread.select_spread(book, self.sig, self.chain, TODAY, CLOCK, cap=4000)
        self.assertIn("credit >= 0.50", picked["error"])


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.saved = otspread.bars_today
        otspread.bars_today = lambda underlying, today: [
            {"time": dtime(9, 30), "open": 738.49, "high": 739.0, "low": 738.0, "close": 738.2},
            {"time": dtime(12, 0), "open": 736.0, "high": 736.4, "low": 735.6, "close": 736.0},
            *[{"time": dtime(12, m), "open": 735.8, "high": 735.9, "low": 735.4, "close": 735.5} for m in range(1, 60)],
            *[{"time": dtime(13, m), "open": 735.0, "high": 735.2, "low": 734.4, "close": 734.6} for m in range(0, 30)],
        ]

    def tearDown(self):
        otspread.bars_today = self.saved

    def test_open_and_reference_window(self):
        refs = otspread.references("US.SPY", TODAY, CLOCK)
        self.assertAlmostEqual(refs["open"], 738.49)
        self.assertAlmostEqual(refs["ref_high"], 736.4)
        self.assertAlmostEqual(refs["ref_low"], 734.4)
        self.assertEqual(refs["ref_bars"], 90)

    def test_missing_open_bar_is_refused(self):
        otspread.bars_today = lambda underlying, today: [
            {"time": dtime(9, 51), "open": 729.74, "high": 730.0, "low": 729.5, "close": 729.9}
        ]
        self.assertIn("open bar missing", otspread.references("US.SPY", TODAY, CLOCK)["error"])


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.saved = (option_book.option_positions, option_book.working_option_orders,
                      option_book.short_contracts_held)
        option_book.option_positions = lambda: []
        option_book.working_option_orders = lambda: []
        option_book.short_contracts_held = lambda: 0.0

    def tearDown(self):
        (option_book.option_positions, option_book.working_option_orders,
         option_book.short_contracts_held) = self.saved

    def test_clean_book_allows_entry(self):
        ok, why = option_book.entry_guards("otbearspy", 5, 0, 24)
        self.assertTrue(ok, why)

    def test_full_pool_refuses(self):
        option_book.short_contracts_held = lambda: 5.0
        ok, why = option_book.entry_guards("dairy", 1, 0, 40)
        self.assertFalse(ok)
        self.assertIn("short contract pool", why)

    def test_orphan_leg_blocks_everyone(self):
        option_book.option_positions = lambda: [{"symbol": "SPY261119C745000", "qty": 5.0, "cost": 0, "last": 0}]
        ok, why = option_book.entry_guards("dropdrop", 5, 0, 40)
        self.assertFalse(ok)
        self.assertIn("no agent claims", why)

    def test_claimed_leg_is_not_foreign(self):
        option_book.option_positions = lambda: [{"symbol": "SPY261119C736000", "qty": 5.0, "cost": 0, "last": 0},
                                                {"symbol": "SPY261119C738000", "qty": -5.0, "cost": 0, "last": 0}]
        option_book.short_contracts_held = lambda: 5.0
        saved = option_book.owners
        option_book.owners = lambda today=None: {"SPY261119C736000": "otbearspy", "SPY261119C738000": "otbearspy"}
        try:
            ok, why = option_book.entry_guards("dairy", 1, 0, 40)
        finally:
            option_book.owners = saved
        self.assertFalse(ok)                    # refused for the pool, not for attribution
        self.assertIn("short contract pool", why)

    def test_unknown_order_tag_blocks(self):
        option_book.working_option_orders = lambda: [{"symbol": "SPY261119C736000", "text": "MANUAL", "order_id": "1"}]
        ok, why = option_book.entry_guards("otbearspy", 5, 0, 24)
        self.assertFalse(ok)
        self.assertIn("unknown owner", why)


class ClockTests(unittest.TestCase):
    def test_premarket_start_waits_for_the_bell(self):
        early = datetime(2026, 11, 19, 3, 58, tzinfo=ET)
        target = otspread.premarket_target(early)
        self.assertIsNotNone(target)
        self.assertEqual(target.time(), dtime(9, 30))

    def test_deep_overnight_start_exits(self):
        self.assertIsNone(otspread.premarket_target(datetime(2026, 11, 19, 1, 0, tzinfo=ET)))

    def test_weekend_start_exits(self):
        self.assertIsNone(otspread.premarket_target(datetime(2026, 11, 21, 4, 0, tzinfo=ET)))


class EntryTests(unittest.TestCase):
    def test_dry_run_records_credit_without_orders(self):
        book = otspread.PLAYBOOKS[0]
        state = otspread.fresh_state(TODAY, book)
        decision = {"short_code": "US.SPY261119C735000", "long_code": "US.SPY261119C742000",
                    "short_strike": 735.0, "long_strike": 742.0, "width": 7,
                    "credit_mid": 0.59, "risk": 3205.0, "short_bid": 0.66, "short_ask": 0.68,
                    "long_mid": 0.08, "long_ask": 0.09, "long_bid": 0.07, "short_mid": 0.67}
        out = otspread.enter(book, state, decision, TODAY, CLOCK, execute=False)
        self.assertEqual(out["status"], "simulated")
        self.assertAlmostEqual(out["credit"], 0.57)   # 0.66 sell against a 0.09 buy
        self.assertIsNone(out["short_order"])

    def test_reselect_after_dry_run(self):
        book = otspread.PLAYBOOKS[0]
        saved = otspread.day_dir
        with tempfile.TemporaryDirectory() as tmp:
            otspread.day_dir = lambda today: Path(tmp) / today
            try:
                state = otspread.fresh_state(TODAY, book)
                state.update(status="simulated", mode="dry_run")
                otspread.save_state(state, "dry_run")
                again = otspread.load_state(TODAY, book, "execute")
                self.assertEqual(again["status"], "none")
            finally:
                otspread.day_dir = saved


class CloseTests(unittest.TestCase):
    def setUp(self):
        self.legs = {"SHORT": -5.0, "LONG": 5.0}
        self.calls = []
        self.busy = {"SHORT": 0.0, "LONG": 0.0}
        self.saved = (otspread.buy_crossing, otspread.sell_crossing, otspread.broker_leg_qty,
                      otspread.working_qty, otspread.set_lock, otspread.save_state,
                      otspread.time.sleep)
        otspread.set_lock = lambda active: self.calls.append(("lock", active))
        otspread.save_state = lambda state, mode: None
        otspread.time.sleep = lambda seconds: None

        def broker(code):
            return self.legs["SHORT"] if code.endswith("S") else self.legs["LONG"]
        otspread.broker_leg_qty = broker

        def busy(code):
            return self.busy["SHORT"] if code.endswith("S") else self.busy["LONG"]
        otspread.working_qty = busy

        def buy(code, qty, text):
            self.calls.append(("buy", code, qty))
            self.legs["SHORT"] = 0.0
            return True

        def sell(code, qty, text):
            self.calls.append(("sell", code, qty))
            self.legs["LONG"] = 0.0
            return True
        otspread.buy_crossing, otspread.sell_crossing = buy, sell

    def tearDown(self):
        (otspread.buy_crossing, otspread.sell_crossing, otspread.broker_leg_qty,
         otspread.working_qty, otspread.set_lock, otspread.save_state,
         otspread.time.sleep) = self.saved

    def state(self):
        book = otspread.PLAYBOOKS[0]
        state = otspread.fresh_state(TODAY, book)
        state.update(status="open", short_code="US.SPYS", long_code="US.SPYL", contracts=5)
        return book, state

    def test_short_is_bought_back_before_the_long_is_sold(self):
        book, state = self.state()
        out = otspread.close_position(book, state, "HARD EXIT", execute=True)
        self.assertEqual(out["status"], "closed")
        trades = [c for c in self.calls if c[0] in ("buy", "sell")]
        self.assertEqual([c[0] for c in trades], ["buy", "sell"])
        self.assertEqual(self.calls[0], ("lock", True))
        self.assertEqual(self.calls[-1], ("lock", False))

    def test_a_leg_the_guard_already_holds_is_left_to_it(self):
        # 2026-11-24: the guard had a working sell on the long, a second order was
        # refused as an oversell and the refusal killed the agent
        book, state = self.state()
        self.busy["LONG"] = 5.0

        def guard_finishes(*_args, **_kw):
            self.legs["LONG"] = 0.0
            self.busy["LONG"] = 0.0
        otspread.time.sleep = guard_finishes
        out = otspread.close_position(book, state, "HARD EXIT", execute=True)
        self.assertEqual(out["status"], "closed")
        # the free short leg is still ours to close; the committed long leg is not
        self.assertEqual([c for c in self.calls if c[0] in ("buy", "sell")],
                         [("buy", "US.SPYS", 5)])

    def test_a_rejected_leg_leaves_the_agent_alive_and_not_flat(self):
        book, state = self.state()
        otspread.sell_crossing = lambda code, qty, text: False
        out = otspread.close_position(book, state, "HARD EXIT", execute=True)
        self.assertEqual(out["status"], "not_flat")
        self.assertEqual(self.calls[-1], ("lock", False))


class OrderTests(unittest.TestCase):
    """A refused order must come back as None; a market order is never sent."""

    def setUp(self):
        self.saved = (otspread.cli_json, otspread.log, otspread.wait_fill, otspread.quote_map)
        self.events = []
        otspread.log = lambda event, payload: self.events.append((event, payload))

    def tearDown(self):
        otspread.cli_json, otspread.log, otspread.wait_fill, otspread.quote_map = self.saved

    def test_a_rejected_order_returns_none_and_logs(self):
        def rejected(args, timeout=60):
            raise RuntimeError("sim_trade.input_order: [SERVER_ERROR] backend business error")
        otspread.cli_json = rejected
        self.assertIsNone(otspread.place("SELL", 5, "US.QQQP", 0.01, "TEST EXIT LONG"))
        self.assertEqual(self.events[-1][0], "order_rejected")

    def test_every_order_is_a_limit_with_a_price(self):
        seen = []

        def capture(args, timeout=60):
            seen.append(args)
            return {"order_id": "1"}
        otspread.cli_json = capture
        otspread.quote_map = lambda codes: {codes[0]: {"bid_price": "0.40", "ask_price": "0.50"}}
        otspread.wait_fill = lambda order_id, timeout_s: {"status": 4, "qty": 5, "cum": 5, "avg": 0.4}
        self.assertTrue(otspread.sell_crossing("US.QQQP", 5, "TEST EXIT LONG"))
        self.assertIn("--type", seen[0])
        self.assertEqual(seen[0][seen[0].index("--type") + 1], "limit")
        self.assertIn("--price", seen[0])
        self.assertNotIn("market", seen[0])


class RetryTests(unittest.TestCase):
    """A quiet book and a full pool must leave the playbook alive for a later pass."""

    def setUp(self):
        self.saved = (otspread.evaluate, otspread.entry_guards, otspread.chain_map,
                      otspread.save_state, otspread.log, otspread.equity)
        otspread.save_state = lambda state, mode: None
        otspread.log = lambda event, payload=None: None
        otspread.equity = lambda: 100_000.0
        self.book = otspread.PLAYBOOKS[0]
        self.calls = []

    def tearDown(self):
        (otspread.evaluate, otspread.entry_guards, otspread.chain_map,
         otspread.save_state, otspread.log, otspread.equity) = self.saved

    def _miss(self, *a, **k):
        self.calls.append("evaluate")
        return {"open": 738.0, "ref_high": 734.0, "ref_low": 732.0, "spot": 737.5,
                "signal": {"ok": False, "why": "spot is not below the open by $1.00", "side": "call"}}

    def test_signal_miss_keeps_the_playbook_available(self):
        otspread.evaluate = self._miss
        state = otspread.fresh_state(TODAY, self.book)
        out = otspread.try_entry(self.book, state, TODAY, CLOCK, execute=False)
        self.assertEqual(out["status"], "none")
        self.assertIn("below the open", out["detail"])
        self.assertEqual(self.calls, ["evaluate"])
        self.assertGreater(out["retry_after"], 0)

    def test_guard_refusal_keeps_status_and_backs_off(self):
        otspread.evaluate = lambda *a, **k: {
            "open": 738.0, "ref_high": 734.0, "ref_low": 732.0, "spot": 731.5,
            "signal": {"ok": True, "side": "call", "reference": 734.0, "why": ""}}
        otspread.entry_guards = lambda book: (False, "short contract pool 5+5 > 5")
        otspread.chain_map = lambda *a, **k: self.fail("chain must not be read when refused")
        state = otspread.fresh_state(TODAY, self.book)
        out = otspread.try_entry(self.book, state, TODAY, CLOCK, execute=False)
        self.assertEqual(out["status"], "none")
        self.assertIn("short contract pool", out["detail"])
        self.assertGreater(out["retry_after"], 0)

    def test_retry_window_suppresses_the_next_pass(self):
        otspread.evaluate = lambda *a, **k: self.fail("a backed-off playbook must not evaluate")
        otspread.entry_guards = lambda book: self.fail("nor touch the broker")
        state = otspread.fresh_state(TODAY, self.book)
        state["retry_after"] = 9_999_999_999
        out = otspread.try_entry(self.book, state, TODAY, CLOCK, execute=False)
        self.assertEqual(out["status"], "none")

    def test_failed_quote_backs_off_without_closing_the_window(self):
        otspread.evaluate = lambda *a, **k: {"error": "no 1-minute bars for today"}
        state = otspread.fresh_state(TODAY, self.book)
        out = otspread.try_entry(self.book, state, TODAY, CLOCK, execute=False)
        self.assertEqual(out["status"], "none")
        self.assertIn("no 1-minute bars", out["detail"])


class ReferenceCacheTests(unittest.TestCase):
    def setUp(self):
        self.saved = otspread.build_references
        otspread._REF_CACHE.clear()
        self.calls = []

    def tearDown(self):
        otspread.build_references = self.saved
        otspread._REF_CACHE.clear()

    def _refs(self, *a, **k):
        self.calls.append(1)
        return {"open": 735.0, "ref_high": 734.0, "ref_low": 731.0, "ref_bars": 90, "last_bar": "13:30"}

    def test_references_are_read_once_per_session(self):
        otspread.build_references = self._refs
        first = otspread.references("US.SPY", TODAY, CLOCK)
        second = otspread.references("US.SPY", TODAY, CLOCK)
        self.assertEqual(len(self.calls), 1)
        self.assertIs(first, second)

    def test_before_the_window_they_are_rebuilt(self):
        otspread.build_references = self._refs
        otspread.references("US.SPY", TODAY, datetime(2026, 11, 19, 12, 40, tzinfo=ET))
        otspread.references("US.SPY", TODAY, datetime(2026, 11, 19, 12, 41, tzinfo=ET))
        self.assertEqual(len(self.calls), 2)

    def test_a_failed_read_is_not_cached(self):
        otspread.build_references = lambda *a, **k: {"error": "reference window incomplete (10 bars)"}
        otspread.references("US.SPY", TODAY, CLOCK)
        self.assertEqual(otspread._REF_CACHE, {})


class BookFilterTests(unittest.TestCase):
    """`--market US_OPTION` is not trustworthy; the code shape has to be.

    On 2026-11-20 the endpoint returned the SQQQ equity position and a working
    SQQQ sell order, which made every option agent refuse entry.
    """

    def setUp(self):
        self.saved_cli = option_book.cli_json
        self.saved_ff = option_book.FLIPFLOP_STATE

    def tearDown(self):
        option_book.cli_json = self.saved_cli
        option_book.FLIPFLOP_STATE = self.saved_ff

    def test_a_stock_position_is_not_an_option_leg(self):
        option_book.cli_json = lambda args, timeout=60: {"positions": [
            {"symbol": "SQQQ", "qty": "50", "cost_price": "48.448", "cur_price": "50.8"},
            {"symbol": "SPY261120C730000", "qty": "1", "cost_price": "0.31", "cur_price": "0.31"}]}
        rows = option_book.option_positions()
        self.assertEqual([r["symbol"] for r in rows], ["SPY261120C730000"])

    def test_a_stock_order_is_not_a_stray_option_order(self):
        option_book.cli_json = lambda args, timeout=60: {"orders": [
            {"symbol": "SQQQ", "status": 2, "qty": "50", "cum_qty": "0", "text": "BEARISH EXIT"},
            {"symbol": "SPY261120C730000", "status": 2, "qty": "1", "cum_qty": "0",
             "text": "FLIPFLOP test-entry call"}]}
        live = option_book.working_option_orders()
        self.assertEqual([bare(o["symbol"]) for o in live], ["SPY261120C730000"])

    def test_flipflop_legs_are_claimed_so_they_cannot_orphan_the_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flipflop_state.json"
            path.write_text(json.dumps({"date_et": TODAY, "trade": {
                "status": "open", "put": "US.SPY261120P695000", "call": "US.SPY261120C730000"}}))
            option_book.FLIPFLOP_STATE = path
            claims = option_book.owners(today=TODAY)
        self.assertEqual(claims.get("SPY261120P695000"), "flipflop")
        self.assertEqual(claims.get("SPY261120C730000"), "flipflop")

    def test_a_closed_flipflop_trade_claims_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flipflop_state.json"
            path.write_text(json.dumps({"date_et": TODAY, "trade": {
                "status": "closed", "put": "US.SPY261120P695000", "call": "US.SPY261120C730000"}}))
            option_book.FLIPFLOP_STATE = path
            claims = option_book.owners(today=TODAY)
        self.assertNotIn("SPY261120C730000", claims)


bare = option_book.bare

if __name__ == "__main__":
    unittest.main(verbosity=2)

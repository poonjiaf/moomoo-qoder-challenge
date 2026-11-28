#!/usr/bin/env python3
"""Offline tests for DropDrop on SPXW (PM-settled 0DTE), no broker calls.

Covers the instrument filter (SPXW only, never the AM-settled SPX monthly), the
$0.05 tick rounding in each direction the rules name, the deceleration trigger,
the ATM pick by |call mid - put mid| including a broken print, the walk to the
money from a far anchor, the dry-run-does-not-count-as-traded rule, FOMC day
detection, the shared option book's attribution of SPXW legs, and the flatten
guard leaving cash-settled legs alone.

    python3 tools/test_dropdrop_spx.py
"""

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import dropdrop  # noqa: E402
import flatten_options  # noqa: E402
import option_book  # noqa: E402

DAY = "2026-11-23"          # a weekday whose SPXW 0DTE series exists
STAMP = "261123"


def spxw(kind, strike, day=STAMP):
    return f"SPXW{day}{kind}{int(round(strike * 1000))}"


def spx_monthly(kind, strike, day=STAMP):
    return f"SPX{day}{kind}{int(round(strike * 1000))}"


class TickTests(unittest.TestCase):
    def test_nearest_tick(self):
        self.assertEqual(dropdrop.round_tick(0.124), 0.10)
        self.assertEqual(dropdrop.round_tick(0.126), 0.15)
        self.assertEqual(dropdrop.round_tick(4.225), 4.25)
        self.assertEqual(dropdrop.round_tick(4.24), 4.25)

    def test_up_and_down(self):
        self.assertEqual(dropdrop.round_tick(6.001, "up"), 6.05)
        self.assertEqual(dropdrop.round_tick(6.00, "up"), 6.00)
        self.assertEqual(dropdrop.round_tick(6.009, "down"), 6.00)
        self.assertEqual(dropdrop.round_tick(4.20 + dropdrop.STOP_ADD, "up"), 10.20)


class TriggerTests(unittest.TestCase):
    def test_decelerating_decline_after_the_largest_drop(self):
        verdict = dropdrop.evaluate([10.0, 9.0, 7.0, 6.5, 6.3])
        self.assertTrue(verdict["ok"])
        self.assertEqual(verdict["peak_drop"], 2.0)
        self.assertEqual(verdict["after"], [0.5, 0.2])

    def test_two_drops_are_not_enough(self):
        self.assertFalse(dropdrop.evaluate([10.0, 8.0, 7.5])["ok"])

    def test_peak_at_the_tail_has_nothing_after_it(self):
        verdict = dropdrop.evaluate([10.5, 9.9, 9.0, 6.0])
        self.assertFalse(verdict["ok"])
        self.assertIn("two drops after", verdict["reason"])

    def test_a_repeat_of_the_largest_drop_is_not_smaller(self):
        verdict = dropdrop.evaluate([10.0, 8.0, 7.0, 5.0, 4.5, 4.2])
        self.assertEqual(verdict["drops"], [2.0, 1.0, 2.0, 0.5, 0.3])
        self.assertFalse(verdict["ok"])
        self.assertIn("not smaller", verdict["reason"])

    def test_a_rise_breaks_the_run(self):
        self.assertFalse(dropdrop.evaluate([10.0, 9.0, 10.0])["ok"])

    def test_a_missing_sample_breaks_the_run(self):
        self.assertFalse(dropdrop.evaluate([10.0, 9.2, None, 8.0, 7.8])["ok"])


class ChainFilterTests(unittest.TestCase):
    def setUp(self):
        self.saved_cli = dropdrop.cli_json
        self.saved_cache = dict(dropdrop.CHAIN_CACHE)
        rows = []
        for strike in (7190.0, 7195.0):
            for kind in ("CALL", "PUT"):
                rows.append({"code": f"US.{spxw(kind[0], strike)}", "strike_price": strike,
                             "option_type": kind, "lot_size": 100})
        # the AM-settled monthly beside it, and a SPXW week that is not today
        rows.append({"code": f"US.{spx_monthly('C', 7190.0)}", "strike_price": 7190.0,
                     "option_type": "CALL", "lot_size": 100})
        rows.append({"code": f"US.{spx_monthly('P', 7190.0)}", "strike_price": 7190.0,
                     "option_type": "PUT", "lot_size": 100})
        rows.append({"code": f"US.{spxw('C', 7190.0, day='261127')}", "strike_price": 7190.0,
                     "option_type": "CALL", "lot_size": 100})
        self.payload = {"data": {"option_chain": rows}}
        dropdrop.CHAIN_CACHE.update(date=None, rows=[], index={})
        dropdrop.cli_json = lambda args, timeout=60: self.payload

    def tearDown(self):
        dropdrop.cli_json = self.saved_cli
        dropdrop.CHAIN_CACHE.update(self.saved_cache)

    def test_only_spxw_expiring_today(self):
        index = dropdrop.chain_index(DAY)
        self.assertEqual(sorted(index), [7190.0, 7195.0])
        for legs in index.values():
            self.assertTrue(legs["CALL"].startswith("US.SPXW" + STAMP))
            self.assertTrue(legs["PUT"].startswith("US.SPXW" + STAMP))
        self.assertEqual(len(dropdrop.CHAIN_CACHE["rows"]), 4)

    def test_the_am_settled_monthly_is_never_in_the_index(self):
        index = dropdrop.chain_index(DAY)
        codes = [c for legs in index.values() for c in legs.values()]
        self.assertFalse([c for c in codes if c.startswith("US.SPX" + STAMP)])


class AtmPickTests(unittest.TestCase):
    """Quotes are built so that call mid - put mid = forward - strike (parity)."""

    FORWARD = 7190.02

    def setUp(self):
        self.saved = (dropdrop.quote_map, dropdrop.CHAIN_CACHE.copy(), dropdrop.log)
        self.now = datetime.now(dropdrop.ET)
        self.date_et = self.now.strftime("%Y-%m-%d")
        self.events = []
        dropdrop.log = lambda event, payload, sink=self.events: sink.append((event, payload))

    def tearDown(self):
        dropdrop.quote_map, cache, dropdrop.log = self.saved
        dropdrop.CHAIN_CACHE.update(cache)

    def quotes(self, strikes, forward=None, broken=None):
        """strike -> legs plus a quote row per leg; `broken` overrides one put mid."""
        forward = self.FORWARD if forward is None else forward
        ms = int(self.now.timestamp() * 1000)
        index, rows = {}, {}
        for strike in strikes:
            legs = {"CALL": spxw("C", strike), "PUT": spxw("P", strike)}
            index[strike] = legs
            call_mid = 35.0
            put_mid = call_mid - (forward - strike)
            if broken and broken[0] == strike:
                put_mid = broken[1]
            for kind, mid in (("CALL", call_mid), ("PUT", put_mid)):
                rows[f"US.{legs[kind]}"] = {
                    "code": f"US.{legs[kind]}", "bid_price": round(mid - 0.05, 2),
                    "ask_price": round(mid + 0.05, 2), "update_time": ms,
                    "data_date": self.date_et, "option_type": kind,
                }
        dropdrop.CHAIN_CACHE.update(date=self.date_et, rows=[], index=index)
        dropdrop.quote_map = lambda codes: {c: rows[c] for c in codes if c in rows}
        return index

    def test_the_atm_is_where_call_and_put_mids_are_closest(self):
        pairs = self.quotes([7185.0, 7190.0, 7195.0])
        pick = dropdrop.atm_by_parity(pairs, self.date_et, self.now)
        self.assertNotIn("error", pick)
        self.assertEqual(pick["strike"], 7190.0)
        self.assertAlmostEqual(pick["parity_gap"], 0.02, places=2)
        self.assertAlmostEqual(pick["forward"], self.FORWARD, places=2)
        self.assertAlmostEqual(pick["straddle_mid"], 69.98, places=2)
        self.assertEqual(pick["call_code"], spxw("C", 7190.0))

    def test_a_broken_print_cannot_drag_the_pick(self):
        pairs = self.quotes([7185.0, 7190.0, 7195.0], broken=(7190.0, 0.05))
        pick = dropdrop.atm_by_parity(pairs, self.date_et, self.now)
        self.assertNotIn("error", pick)
        self.assertNotEqual(pick["strike"], 7190.0)
        self.assertTrue(any(s.get("strike") == 7190.0 for s in pick["skipped"]))

    def test_stale_or_onesided_quotes_are_an_error(self):
        pairs = self.quotes([7190.0])
        dropdrop.quote_map = lambda codes: {}
        self.assertIn("error", dropdrop.atm_by_parity(pairs, self.date_et, self.now))

    def test_the_search_walks_from_a_far_anchor_to_the_money(self):
        pairs = self.quotes([7180.0, 7185.0, 7190.0, 7195.0, 7200.0])
        sample = dropdrop.atm_sample(self.date_et, self.now, anchor=7300.0)
        self.assertNotIn("error", sample)
        self.assertEqual(sample["strike"], 7190.0)
        self.assertLessEqual(len(sample["search"]), 6)
        self.assertTrue(set(sample["candidates"]) <= {7185.0, 7190.0, 7195.0})

    def test_no_chain_is_an_error(self):
        dropdrop.CHAIN_CACHE.update(date=self.date_et, rows=[], index={})
        self.assertIn("error", dropdrop.atm_sample(self.date_et, self.now))


class OneTradePerDayTests(unittest.TestCase):
    def test_a_dry_run_record_never_blocks_a_live_run(self):
        state = {"triggered": True, "trigger": {"mode": "dry_run"}}
        self.assertFalse(dropdrop.block_on_recorded_trigger(state, execute=True))
        self.assertTrue(dropdrop.block_on_recorded_trigger(state, execute=False))

    def test_a_live_record_blocks_the_rest_of_the_day(self):
        state = {"triggered": True, "trigger": {"mode": "execute"}}
        self.assertTrue(dropdrop.block_on_recorded_trigger(state, execute=True))
        self.assertTrue(dropdrop.block_on_recorded_trigger(state, execute=False))

    def test_nothing_recorded_blocks_nothing(self):
        self.assertFalse(dropdrop.block_on_recorded_trigger({"triggered": False}, execute=True))


class FomcTests(unittest.TestCase):
    def test_the_december_decision_day_is_listed(self):
        self.assertTrue(dropdrop.is_fomc_day("2026-12-09"))

    def test_ordinary_days_are_not(self):
        self.assertFalse(dropdrop.is_fomc_day("2026-11-23"))


class BookAttributionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = option_book.DROPDROP_STATE
        option_book.DROPDROP_STATE = Path(self.tmp.name) / "dropdrop_state.json"

    def tearDown(self):
        option_book.DROPDROP_STATE = self.saved
        self.tmp.cleanup()

    def write(self, trade):
        option_book.DROPDROP_STATE.write_text(json.dumps(
            {"date_et": "2026-12-09", "triggered": True, "trade": trade}))

    def test_an_open_spxw_vertical_is_claimed(self):
        self.write({"status": "open", "short": f"US.{spxw('C', 7190.0)}",
                    "long": f"US.{spxw('C', 7205.0)}", "contracts": 1, "credit": 4.2})
        claims = option_book.owners("2026-12-09")
        self.assertEqual(claims[spxw("C", 7190.0)], "dropdrop")
        self.assertEqual(claims[spxw("C", 7205.0)], "dropdrop")

    def test_a_settled_trade_claims_nothing(self):
        self.write({"status": "settled", "short": f"US.{spxw('C', 7190.0)}",
                    "long": f"US.{spxw('C', 7205.0)}", "contracts": 1})
        self.assertNotIn(spxw("C", 7190.0), option_book.owners("2026-12-09"))

    def test_a_dry_run_trade_claims_nothing(self):
        self.write({"status": "simulated_open", "short": f"US.{spxw('C', 7190.0)}",
                    "long": f"US.{spxw('C', 7205.0)}", "contracts": 1})
        self.assertNotIn(spxw("C", 7190.0), option_book.owners("2026-12-09"))


class FlattenScopeTests(unittest.TestCase):
    def test_spxw_legs_are_left_to_cash_settlement(self):
        self.assertTrue(flatten_options.cash_settled("US.SPXW261123C7190000"))
        self.assertTrue(flatten_options.cash_settled("SPXW261123P7150000"))

    def test_etf_options_are_still_flattened(self):
        self.assertFalse(flatten_options.cash_settled("US.SPY261123C730000"))
        self.assertFalse(flatten_options.cash_settled("US.QQQ261123P600000"))


class ShortRefusalTests(unittest.TestCase):
    """A refused short SELL must never leave the protective long naked."""

    def setUp(self):
        self.events = []
        self.saved = {
            "log": dropdrop.log,
            "place": dropdrop.place,
            "wait": dropdrop.wait_fill,
            "sleep": dropdrop.time.sleep,
            "monotonic": dropdrop.time.monotonic,
            "orders": dropdrop.ORDERS_TODAY,
            "unwind": dropdrop.unwind_long,
            "quote_map": dropdrop.quote_map,
            "cache": dict(dropdrop.CHAIN_CACHE),
        }
        self.clock = [0.0]
        dropdrop.log = lambda event, payload: self.events.append((event, payload))
        dropdrop.time.sleep = lambda s: self.clock.__setitem__(0, self.clock[0] + s)
        dropdrop.time.monotonic = lambda: self.clock[0]
        dropdrop.ORDERS_TODAY = 0

    def tearDown(self):
        dropdrop.log = self.saved["log"]
        dropdrop.place = self.saved["place"]
        dropdrop.wait_fill = self.saved["wait"]
        dropdrop.time.sleep = self.saved["sleep"]
        dropdrop.time.monotonic = self.saved["monotonic"]
        dropdrop.ORDERS_TODAY = self.saved["orders"]
        dropdrop.unwind_long = self.saved["unwind"]
        dropdrop.quote_map = self.saved["quote_map"]
        dropdrop.CHAIN_CACHE.update(self.saved["cache"])

    def test_a_refused_short_is_retried_six_times_over_one_minute(self):
        calls = []
        dropdrop.place = lambda side, qty, code, price, text: calls.append(
            (side, code, price)) or None
        self.assertIsNone(dropdrop.sell_short_with_retry(spxw("C", 7190.0), 1, 5.10, "T"))
        self.assertEqual(len(calls), 6)
        self.assertTrue(all(side == "SELL" and price == 5.10 for side, _, price in calls))
        self.assertAlmostEqual(self.clock[0], 50.0)
        self.assertEqual([e for e, _ in self.events].count("short_retry"), 6)
        self.assertEqual(self.events[-1][0], "short_refused")
        self.assertEqual(self.events[-1][1]["window_s"], dropdrop.SHORT_RETRY_WINDOW_S)

    def test_an_accepted_short_returns_immediately_and_keeps_the_strategy_rest(self):
        answers = [None, None, "3233999"]
        dropdrop.place = lambda *a, **k: answers.pop(0)
        self.assertEqual(dropdrop.sell_short_with_retry(spxw("C", 7190.0), 1, 5.10, "T"),
                         "3233999")
        self.assertAlmostEqual(self.clock[0], 20.0)
        self.assertEqual(self.events[-1][0], "short_accepted")
        self.assertEqual(self.events[-1][1]["attempt"], 3)

    def test_the_order_budget_stops_the_retries(self):
        dropdrop.ORDERS_TODAY = dropdrop.MAX_ORDERS_DAY
        dropdrop.place = lambda *a, **k: self.fail("must not place past the day budget")
        self.assertIsNone(dropdrop.sell_short_with_retry(spxw("C", 7190.0), 1, 5.10, "T"))
        self.assertEqual(self.events[-1][0], "short_retry_budget")

    def test_place_turns_a_broker_refusal_into_none(self):
        def refuse(args, timeout=60):
            raise RuntimeError("[SERVER_ERROR] backend business error")

        saved_cli = dropdrop.cli_json
        dropdrop.cli_json = refuse
        try:
            self.assertIsNone(dropdrop.place("SELL", 1, spxw("C", 7190.0), 5.10, "T"))
        finally:
            dropdrop.cli_json = saved_cli
        self.assertEqual(dropdrop.ORDERS_TODAY, 0)  # a refused order is not an order
        self.assertEqual(self.events[-1][0], "order_rejected")
        self.assertIn("SERVER_ERROR", self.events[-1][1]["error"])

    def test_a_refused_short_sells_the_long_back_instead_of_holding_it(self):
        now = datetime(2026, 11, 23, 15, 1, tzinfo=dropdrop.ET)
        short_code, long_code = spxw("C", 7190.0), spxw("C", 7205.0)
        dropdrop.CHAIN_CACHE.update(
            date=DAY, rows=[],
            index={7190.0: {"CALL": short_code}, 7205.0: {"CALL": long_code}})
        stamp = int(now.timestamp() * 1000)
        rows = {
            f"US.{short_code}": {"code": f"US.{short_code}", "bid_price": 5.00,
                                  "ask_price": 5.20, "data_date": DAY, "update_time": stamp},
            f"US.{long_code}": {"code": f"US.{long_code}", "bid_price": 1.00,
                                 "ask_price": 1.20, "data_date": DAY, "update_time": stamp},
        }
        dropdrop.quote_map = lambda codes: {c: rows[c] for c in codes if c in rows}
        placed = []

        def fake_place(side, qty, code, price, text):
            placed.append((side, code, price))
            return "L1" if side == "BUY" else None

        dropdrop.place = fake_place
        dropdrop.wait_fill = lambda oid, timeout: {"status": 4, "qty": 1.0, "cum": 1.0,
                                                   "avg": 1.20}
        unwound = []
        dropdrop.unwind_long = lambda code, qty, today, reason: unwound.append(
            (code, qty, today, reason)) or True

        state = {"halted": None}
        atm = {"strike": 7190.0, "call_code": short_code}
        out = dropdrop.open_credit_vertical(state, atm, 1, DAY, now, execute=True)

        self.assertEqual(out["status"], "aborted")
        self.assertIn("long unwound", out["reason"])
        self.assertEqual(unwound, [(long_code, 1, DAY, "SHORT REFUSED")])
        self.assertEqual([s for s, _, _ in placed], ["BUY"] + ["SELL"] * 6)
        self.assertIsNone(state["halted"])
        self.assertAlmostEqual(self.clock[0], 50.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

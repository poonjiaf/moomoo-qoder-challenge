#!/usr/bin/env python3
"""Regression tests for Dairy's ATM parity pick.

`atm_by_parity` returns the parity residual on success. It used to be stored
under the key "error", which the caller reads as the failure sentinel, so a
successful pick was rejected and no 09:31 forward was ever recorded.
(DropDrop no longer uses this function: it moved to SPXW and picks the ATM by
the smallest |call mid - put mid| with no SPY price at all — see
tools/test_dropdrop_spx.py.)

    python3 tools/test_parity.py
"""

import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dairy  # noqa: E402

STAMP = "261119"


def fresh_quotes(now, date_et, spot=731.0):
    ms = int(now.timestamp() * 1000)
    pairs = {
        spot - 1: {"CALL": f"SPY{STAMP}C{int(spot - 1)}", "PUT": f"SPY{STAMP}P{int(spot - 1)}"},
        spot: {"CALL": f"SPY{STAMP}C{int(spot)}", "PUT": f"SPY{STAMP}P{int(spot)}"},
        spot + 1: {"CALL": f"SPY{STAMP}C{int(spot + 1)}", "PUT": f"SPY{STAMP}P{int(spot + 1)}"},
    }
    rows = {}
    for strike in pairs:
        call = pairs[strike]["CALL"]
        put = pairs[strike]["PUT"]
        # parity holds exactly at the ATM strike, off by 2 cents at its neighbours
        off = 0.0 if strike == spot else 0.02
        put_mid = 8.1 - (spot - strike) - off
        rows[f"US.{call}"] = {"code": f"US.{call}", "bid_price": 8.0, "ask_price": 8.2,
                              "update_time": ms, "data_date": date_et}
        rows[f"US.{put}"] = {"code": f"US.{put}", "bid_price": put_mid - 0.1, "ask_price": put_mid + 0.1,
                             "update_time": ms, "data_date": date_et}
    return pairs, rows


class ParityPickTests(unittest.TestCase):
    def setUp(self):
        self.saved = (dairy.quote_map, dairy.paired_strikes, dairy.same_day_chain, dairy.spot, dairy.log)
        self.now = datetime.now(dairy.ET)
        self.date_et = self.now.strftime("%Y-%m-%d")
        self.pairs, self.rows = fresh_quotes(self.now, self.date_et)
        self.events = []
        dairy.quote_map = lambda codes, rows=self.rows: dict(rows)
        dairy.paired_strikes = lambda chain, pairs=self.pairs: pairs
        dairy.same_day_chain = lambda today: []
        dairy.spot = lambda: 731.0
        dairy.log = lambda event, payload, sink=self.events: sink.append((event, payload))

    def tearDown(self):
        dairy.quote_map, dairy.paired_strikes, dairy.same_day_chain, dairy.spot, dairy.log = self.saved

    def test_a_successful_pick_carries_no_error_key(self):
        pick = dairy.atm_by_parity(self.pairs, 731.0, self.date_et, self.now)
        self.assertNotIn("error", pick)
        self.assertIn("parity_error", pick)
        self.assertEqual(pick["strike"], 731.0)
        self.assertAlmostEqual(pick["parity_error"], 0.0)

    def test_dairy_reads_the_forward_from_a_successful_pick(self):
        fwd = dairy.forward_now(self.date_et, self.now)
        self.assertNotIn("error", fwd)
        self.assertAlmostEqual(fwd["forward"], 731.0)
        self.assertEqual(fwd["atm_strike"], 731.0)

    def test_a_real_failure_still_carries_the_error_key(self):
        dairy.quote_map = lambda codes: {}
        pick = dairy.atm_by_parity(self.pairs, 731.0, self.date_et, self.now)
        self.assertIn("error", pick)
        self.assertIn("two-sided", pick["error"])

    def test_no_paired_strikes_near_spot_is_an_error(self):
        pick = dairy.atm_by_parity(self.pairs, 760.0, self.date_et, self.now)
        self.assertEqual(pick["error"], "no paired strikes near spot")


if __name__ == "__main__":
    unittest.main(verbosity=2)

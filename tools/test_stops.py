#!/usr/bin/env python3
"""Offline tests for the owner's 2026-11-20 risk change: 3% trail, -15% daily stop.

    python3 tools/test_stops.py
"""

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import option_book  # noqa: E402
import bearish  # noqa: E402
import bearishsoxs  # noqa: E402
import bullish  # noqa: E402
import bullishsoxl  # noqa: E402
import monitor  # noqa: E402
import risk_guard  # noqa: E402

ET = ZoneInfo("America/New_York")
RUNNERS = (bullish, bearish, bullishsoxl, bearishsoxs)


class TrailTests(unittest.TestCase):
    def test_every_runner_carries_a_three_percent_trail(self):
        for mod in RUNNERS:
            self.assertAlmostEqual(mod.STOP_LOSS_PCT, 0.03, msg=mod.__name__)

    def test_the_trail_sits_three_percent_under_the_high(self):
        for mod in RUNNERS:
            state = {"avg_cost": 51.00}
            mod.trail_stop(state, 52.40)                    # new high
            self.assertAlmostEqual(state["trail_high"], 52.40)
            self.assertAlmostEqual(mod.trail_stop(state, 50.83), 50.828)    # survivor
            self.assertAlmostEqual(state["trail_high"], 52.40)
            # a pullback to 50.828 is exactly 52.40 x 0.97 = 50.8280, the line
            self.assertAlmostEqual(mod.trail_stop(state, 50.828), 50.828)
            # the function returns the line; the caller fires when price <= line
            self.assertGreater(mod.trail_stop(state, 50.82), 50.82)

    def test_the_old_five_percent_level_now_fires(self):
        for mod in RUNNERS:
            state = {"avg_cost": 51.00}
            mod.trail_stop(state, 52.40)
            # 49.78 was exactly the 5% line; the 3% trail sits above it
            self.assertGreater(mod.trail_stop(state, 49.78), 49.78)

    def test_the_high_ratchets_up_only(self):
        for mod in RUNNERS:
            state = {"avg_cost": 51.00}
            mod.trail_stop(state, 51.60)
            mod.trail_stop(state, 52.40)
            mod.trail_stop(state, 52.00)
            self.assertAlmostEqual(state["trail_high"], 52.40)

    def test_a_group_never_above_entry_keeps_the_entry_floor(self):
        for mod in RUNNERS:
            state = {"avg_cost": 51.00}
            self.assertAlmostEqual(mod.trail_stop(state, 50.00), round(51.00 * 0.97, 4))

    def test_a_missing_quote_cannot_fire_the_stop(self):
        for mod in RUNNERS:
            self.assertEqual(mod.trail_stop({}, 0.0), 0.0)


class DailyStopTests(unittest.TestCase):
    def test_every_runner_stops_the_day_at_fifteen_percent(self):
        for mod in RUNNERS:
            self.assertAlmostEqual(mod.DAILY_LOSS_PCT, 0.15, msg=mod.__name__)

    def test_the_monitor_reads_the_same_limit(self):
        self.assertAlmostEqual(monitor.DAILY_LOSS_LIMIT_PCT, 0.15)

    def test_the_latches_are_unchanged(self):
        self.assertAlmostEqual(risk_guard.PAUSE_DD, 0.20)
        self.assertAlmostEqual(risk_guard.LIQUIDATE_DD, 0.40)
        self.assertAlmostEqual(monitor.PAUSE_DD, 0.20)
        self.assertAlmostEqual(monitor.LIQUIDATE_DD, 0.40)

    def test_the_daily_stop_sits_inside_the_pause_latch(self):
        # drawdown is peak-to-trough and always >= the day's loss, so a daily
        # stop at or above the pause latch could never fire
        for limit in (risk_guard.PAUSE_DD, monitor.PAUSE_DD):
            self.assertLess(option_book.DAILY_LOSS_PCT, limit)
            for mod in RUNNERS:
                self.assertLess(mod.DAILY_LOSS_PCT, limit)


class OptionDayLossTests(unittest.TestCase):
    def setUp(self):
        self.saved_equity = option_book.equity
        self.saved_path = option_book.DAY_START_PATH
        self.tmp = tempfile.TemporaryDirectory()
        option_book.DAY_START_PATH = Path(self.tmp.name) / "option_day_start.json"

    def tearDown(self):
        option_book.equity = self.saved_equity
        option_book.DAY_START_PATH = self.saved_path
        self.tmp.cleanup()

    def test_the_first_read_seeds_the_day_and_allows_entries(self):
        option_book.equity = lambda: 100_000.0
        blocked, why = option_book.day_loss_blocked()
        self.assertFalse(blocked, why)
        self.assertTrue(option_book.DAY_START_PATH.exists())

    def test_a_fifteen_percent_day_blocks_new_spreads(self):
        values = [100_000.0, 85_000.0]
        option_book.equity = lambda: values.pop(0)
        self.assertFalse(option_book.day_loss_blocked()[0])      # seeds
        blocked, why = option_book.day_loss_blocked()
        self.assertTrue(blocked)
        self.assertIn("-15%", why)

    def test_just_above_the_line_still_trades(self):
        values = [100_000.0, 85_000.01]
        option_book.equity = lambda: values.pop(0)
        option_book.day_loss_blocked()
        self.assertFalse(option_book.day_loss_blocked()[0])

    def test_a_failed_funds_read_neither_blocks_nor_seeds(self):
        option_book.equity = lambda: 0.0
        blocked, why = option_book.day_loss_blocked()
        self.assertFalse(blocked)
        self.assertEqual(why, "")
        self.assertFalse(option_book.DAY_START_PATH.exists())

    def test_a_new_day_reseeds(self):
        option_book.equity = lambda: 100_000.0
        option_book.day_loss_blocked(clock=datetime(2026, 11, 19, 10, 0, tzinfo=ET))
        option_book.equity = lambda: 80_000.0
        blocked, _ = option_book.day_loss_blocked(clock=datetime(2026, 11, 20, 10, 0, tzinfo=ET))
        self.assertFalse(blocked)                                 # reseeded, not blocked


class MiddayFlushTests(unittest.TestCase):
    def test_the_two_zero_points_and_the_entry_pause(self):
        for mod in RUNNERS:
            self.assertEqual(mod.MIDDAY_PAUSE_HHMM, (15, 45), mod.__name__)
            self.assertEqual(mod.MIDDAY_FLATTEN_HHMM, (15, 55), mod.__name__)
            self.assertEqual(mod.MIDDAY_RESUME_HHMM, (16, 0), mod.__name__)
            self.assertEqual(mod.FLATTEN_HHMM, (19, 50), mod.__name__)
            self.assertEqual(mod.LAST_ENTRY_HHMM, (19, 40), mod.__name__)
            self.assertLess(mod.MIDDAY_PAUSE_HHMM, mod.MIDDAY_FLATTEN_HHMM)
            self.assertLess(mod.MIDDAY_FLATTEN_HHMM, mod.MIDDAY_RESUME_HHMM)
            self.assertLess(mod.MIDDAY_RESUME_HHMM, mod.LAST_ENTRY_HHMM)
            self.assertLess(mod.LAST_ENTRY_HHMM, mod.FLATTEN_HHMM)

    def test_entries_pause_from_15_45_to_16_00(self):
        cases = [((15, 44), False), ((15, 45), True), ((15, 54), True),
                 ((15, 55), True), ((15, 59), True), ((16, 0), False),
                 ((13, 0), False), ((19, 39), False)]
        for mod in RUNNERS:
            for (hh, mm), paused in cases:
                now = datetime(2026, 11, 23, hh, mm, tzinfo=ET)
                self.assertEqual(mod.entries_paused(now), paused, (mod.__name__, hh, mm))

    def test_the_1555_flush_window_closes_at_1600(self):
        for mod in RUNNERS:
            at_1554 = datetime(2026, 11, 23, 15, 54, tzinfo=ET)
            at_1555 = datetime(2026, 11, 23, 15, 55, tzinfo=ET)
            at_1559 = datetime(2026, 11, 23, 15, 59, tzinfo=ET)
            at_1600 = datetime(2026, 11, 23, 16, 0, tzinfo=ET)
            window = lambda now: (mod.past(now, mod.MIDDAY_FLATTEN_HHMM)
                                  and not mod.past(now, mod.MIDDAY_RESUME_HHMM))
            self.assertFalse(window(at_1554))   # a postmarket group is never liquidated by it
            self.assertTrue(window(at_1555))
            self.assertTrue(window(at_1559))
            self.assertFalse(window(at_1600))


    def test_the_flush_fires_once_on_a_live_position(self):
        holding = {"qty": 40, "exit_requested": False}
        at = lambda hh, mm: datetime(2026, 11, 23, hh, mm, tzinfo=ET)
        for mod in RUNNERS:
            self.assertFalse(mod.midday_flush_due(at(15, 54), holding), mod.__name__)
            self.assertTrue(mod.midday_flush_due(at(15, 55), holding), mod.__name__)
            self.assertTrue(mod.midday_flush_due(at(15, 59), holding), mod.__name__)
            self.assertFalse(mod.midday_flush_due(at(16, 0), holding), mod.__name__)
            self.assertFalse(mod.midday_flush_due(at(10, 0), holding), mod.__name__)

    def test_the_flush_leaves_flat_books_and_pending_exits_alone(self):
        at = datetime(2026, 11, 23, 15, 57, tzinfo=ET)
        for mod in RUNNERS:
            self.assertFalse(mod.midday_flush_due(at, {"qty": 0}))
            self.assertFalse(mod.midday_flush_due(at, {}))
            self.assertFalse(mod.midday_flush_due(at, {"qty": 40, "exit_requested": True}))


class HalfDayTests(unittest.TestCase):
    """2026-11-27 closes at 13:00 ET: flat before the bell, never postmarket."""

    def test_the_half_day_is_listed_with_its_three_times(self):
        for mod in RUNNERS:
            self.assertIn("2026-11-27", mod.HALF_DAYS, mod.__name__)
            self.assertEqual(mod.HALF_DAY_ENTRY_STOP_HHMM, (12, 30), mod.__name__)
            self.assertEqual(mod.HALF_DAY_FLATTEN_HHMM, (12, 55), mod.__name__)
            self.assertEqual(mod.HALF_DAY_CLOSE_HHMM, (13, 0), mod.__name__)
            self.assertLess(mod.HALF_DAY_ENTRY_STOP_HHMM, mod.HALF_DAY_FLATTEN_HHMM)
            self.assertLess(mod.HALF_DAY_FLATTEN_HHMM, mod.HALF_DAY_CLOSE_HHMM)

    def test_entries_close_at_12_30_and_stay_closed_all_day(self):
        cases = [((9, 30), False), ((12, 29), False), ((12, 30), True),
                 ((12, 55), True), ((13, 30), True), ((16, 5), True),
                 ((19, 30), True)]
        for mod in RUNNERS:
            for (hh, mm), paused in cases:
                now = datetime(2026, 11, 27, hh, mm, tzinfo=ET)
                self.assertEqual(mod.entries_paused(now), paused, (mod.__name__, hh, mm))

    def test_the_flush_fires_at_12_55_and_not_earlier(self):
        holding = {"qty": 10, "exit_requested": False}
        at = lambda hh, mm: datetime(2026, 11, 27, hh, mm, tzinfo=ET)
        for mod in RUNNERS:
            self.assertFalse(mod.midday_flush_due(at(12, 54), holding), mod.__name__)
            self.assertTrue(mod.midday_flush_due(at(12, 55), holding), mod.__name__)
            self.assertTrue(mod.midday_flush_due(at(12, 59), holding), mod.__name__)
            self.assertFalse(mod.midday_flush_due(at(12, 59), {"qty": 0}), mod.__name__)
            self.assertFalse(mod.midday_flush_due(at(12, 59), {"qty": 10, "exit_requested": True}))

    def test_orders_leave_the_rth_session_at_the_early_close(self):
        for mod in RUNNERS:
            self.assertEqual(mod.session_flag(datetime(2026, 11, 27, 12, 59, tzinfo=ET)), "RTH")
            self.assertEqual(mod.session_flag(datetime(2026, 11, 27, 13, 0, tzinfo=ET)), "EXTENDED")
            self.assertEqual(mod.session_flag(datetime(2026, 11, 23, 15, 0, tzinfo=ET)), "RTH")

    def test_a_normal_day_is_untouched_by_the_half_day_gate(self):
        for mod in RUNNERS:
            self.assertTrue(mod.is_half_day(datetime(2026, 11, 27, 12, 0, tzinfo=ET)), mod.__name__)
            self.assertFalse(mod.is_half_day(datetime(2026, 11, 25, 12, 45, tzinfo=ET)), mod.__name__)


if __name__ == "__main__":
    unittest.main(verbosity=2)

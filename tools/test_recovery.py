#!/usr/bin/env python3
"""Offline tests for the three defects that were still open on 2026-11-28.

    1. a trigger that never became a position left a phantom group in the
       four trend runners (in_group true, qty 0, groups_used spent)
    2. flatten_options.wait_for_closers() could die on a failed broker read
    3. the launch path had one 16:40 SGT fire and no retry if it was missed

    python3 tools/test_recovery.py
"""

import importlib.util
import json
import sys
import unittest
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bearish  # noqa: E402
import bearishsoxs  # noqa: E402
import bullish  # noqa: E402
import bullishsoxl  # noqa: E402
import flatten_options  # noqa: E402

ET = ZoneInfo("America/New_York")
RUNNERS = (bullish, bearish, bullishsoxl, bearishsoxs)


def load_launch_module():
    spec = importlib.util.spec_from_file_location("agents_launch", ROOT / "qca" / "agents_launch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


launch = load_launch_module()


def silence(mod):
    """Point the event log and the state file away from the live ones."""
    mod.log_event = lambda *a, **k: None
    mod.save_state = lambda state: None


def phantom():
    return {"in_group": True, "lots": 0, "qty": 0, "groups_used": 1,
            "sells_in_group": 0, "exit_requested": False, "avg_cost": 0, "trail_high": 0}


class GroupRollbackTests(unittest.TestCase):
    def test_a_phantom_group_is_cleared_and_its_slot_returned(self):
        for mod in RUNNERS:
            silence(mod)
            state = phantom()
            mod.abandon_group(state, "test", 1234)
            self.assertFalse(state["in_group"], mod.__name__)
            self.assertEqual(state["groups_used"], 0, mod.__name__)
            self.assertEqual(state["last_buy_bucket"], 1234, mod.__name__)

    def test_an_open_group_is_never_cleared(self):
        for mod in RUNNERS:
            silence(mod)
            state = {"in_group": True, "lots": 5, "qty": 50, "groups_used": 2, "avg_cost": 51.0}
            mod.abandon_group(state, "test", 1234)
            self.assertTrue(state["in_group"], mod.__name__)
            self.assertEqual(state["lots"], 5, mod.__name__)
            self.assertEqual(state["groups_used"], 2, mod.__name__)

    def test_an_add_that_did_not_fill_keeps_its_group(self):
        # v1.53 cleared in_group even when an *add* failed, forgetting a real
        # position the broker still held; the guard makes that impossible
        for mod in RUNNERS:
            silence(mod)
            state = {"in_group": True, "lots": 3, "qty": 30, "groups_used": 1}
            mod.abandon_group(state, "entry unfilled", 1234)
            self.assertTrue(state["in_group"], mod.__name__)
            self.assertEqual(state["qty"], 30, mod.__name__)

    def test_every_refusal_path_now_calls_the_rollback(self):
        source = (ROOT / "bullish.py").read_text()
        self.assertIn('abandon_group(state, "daily buy cap", ts)', source)
        self.assertIn('abandon_group(state, "entries closed", ts)', source)
        self.assertIn('abandon_group(state, "0.5% cap below 1 share", ts)', source)
        self.assertIn("abandon_group(state, why_block, ts)", source)
        self.assertIn('abandon_group(state, "notional cap", ts)', source)
        self.assertIn("settle_failed_entry(state, ts)", source)


class FailedEntryTests(unittest.TestCase):
    def test_a_broker_that_stayed_flat_clears_the_group(self):
        for mod in RUNNERS:
            silence(mod)
            mod.position_info = lambda: (0.0, 0.0)
            mod.working_orders = lambda: []
            state = phantom()
            mod.settle_failed_entry(state, 99)
            self.assertFalse(state["in_group"], mod.__name__)
            self.assertEqual(state["groups_used"], 0, mod.__name__)

    def test_a_fill_the_error_hid_is_adopted(self):
        for mod in RUNNERS:
            silence(mod)
            mod.position_info = lambda: (float(mod.LOT), 50.0)
            mod.working_orders = lambda: []
            state = phantom()
            mod.settle_failed_entry(state, 99)
            self.assertTrue(state["in_group"], mod.__name__)
            self.assertEqual(state["qty"], float(mod.LOT), mod.__name__)
            self.assertEqual(state["lots"], 1, mod.__name__)
            self.assertEqual(state["buys_today"], 1, mod.__name__)

    def test_an_unreadable_broker_keeps_the_group(self):
        for mod in RUNNERS:
            silence(mod)

            def boom():
                raise RuntimeError("dns")

            mod.position_info = boom
            state = phantom()
            mod.settle_failed_entry(state, 99)
            self.assertTrue(state["in_group"], mod.__name__)


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 27, 15, 50, tzinfo=ET).astimezone(tz) if tz else cls(2026, 11, 27, 15, 50)


class FlattenGuardTests(unittest.TestCase):
    def setUp(self):
        self.saved = (flatten_options.log, flatten_options.option_positions,
                      flatten_options.datetime, flatten_options.time.sleep,
                      flatten_options.closer_active, flatten_options.LOCK_WAIT_S)
        self.lines = []
        flatten_options.log = lambda event, payload: self.lines.append((event, payload))
        flatten_options.datetime = FixedDatetime
        flatten_options.time.sleep = lambda s: None

    def tearDown(self):
        (flatten_options.log, flatten_options.option_positions, flatten_options.datetime,
         flatten_options.time.sleep, flatten_options.closer_active,
         flatten_options.LOCK_WAIT_S) = self.saved

    def test_a_failed_read_in_the_wait_does_not_kill_the_guard(self):
        def boom():
            raise RuntimeError("dial tcp: no such host")

        flatten_options.option_positions = boom
        locks = iter([["option_close_dairy.lock"], ["option_close_dairy.lock"], []])
        flatten_options.closer_active = lambda: next(locks, [])
        flatten_options.LOCK_WAIT_S = 0.05
        flatten_options.wait_for_closers()          # must not raise
        released = [p for e, p in self.lines if e == "closer_lock_released"]
        self.assertEqual(len(released), 1)
        self.assertIsNone(released[0]["positions"])
        self.assertTrue(any(e == "position_read_failed" for e, _ in self.lines))

    def test_a_failed_read_in_a_pass_is_retried(self):
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("timeout")
            return []

        flatten_options.option_positions = flaky
        self.assertEqual(flatten_options.flatten(execute=True), 0)
        self.assertTrue(any(e == "pass_read_failed" for e, _ in self.lines))
        self.assertTrue(any(e == "flat" for e, _ in self.lines))

    def test_a_failed_final_read_reports_not_flat(self):
        def boom():
            raise RuntimeError("timeout")

        flatten_options.option_positions = boom
        flatten_options.PASSES = 1
        try:
            self.assertEqual(flatten_options.flatten(execute=True), 1)
        finally:
            flatten_options.PASSES = 12
        self.assertTrue(any(e == "final_read_failed" for e, _ in self.lines))


class LaunchGateTests(unittest.TestCase):
    def weekday(self, hour, minute=0):
        return datetime(2026, 11, 25, hour, minute, tzinfo=ET)   # a Wednesday

    def test_the_job_is_a_five_minute_watchdog(self):
        plist = (ROOT / "qca" / "launchagent_agents.plist").read_text()
        self.assertIn("<key>StartInterval</key>", plist)
        self.assertIn("<integer>300</integer>", plist)
        self.assertNotIn("StartCalendarInterval", plist)

    def test_an_early_tick_does_nothing(self):
        self.assertEqual(launch.gate(self.weekday(3, 30), 0), "before_start")

    def test_every_tick_retries_a_partial_stack_until_0430(self):
        self.assertEqual(launch.gate(self.weekday(3, 50), 0), "")
        self.assertEqual(launch.gate(self.weekday(4, 10), 3), "")
        self.assertEqual(launch.gate(self.weekday(4, 30), 9), "")

    def test_a_partial_stack_mid_session_is_left_to_the_audit(self):
        self.assertEqual(launch.gate(self.weekday(6, 0), 3), "outside_window")

    def test_a_wholly_dead_stack_is_still_caught_up(self):
        self.assertEqual(launch.gate(self.weekday(6, 0), 0), "")
        self.assertEqual(launch.gate(self.weekday(9, 20), 0), "")
        self.assertEqual(launch.gate(self.weekday(9, 30), 0), "outside_window")

    def test_a_complete_stack_is_never_restarted(self):
        self.assertEqual(launch.gate(self.weekday(4, 0), len(launch.AGENTS)), "already_running")

    def test_the_calendar_gates_still_hold(self):
        self.assertEqual(launch.gate(datetime(2026, 11, 28, 4, 0, tzinfo=ET), 0), "weekend")
        self.assertEqual(launch.gate(datetime(2026, 11, 26, 4, 0, tzinfo=ET), 0), "holiday")
        self.assertEqual(launch.gate(datetime(2026, 12, 1, 4, 0, tzinfo=ET), 0), "window_closed")

    def test_force_now_skips_only_the_clock(self):
        self.assertEqual(launch.gate(self.weekday(9, 47), 0, force_now=True), "")
        self.assertEqual(launch.gate(datetime(2026, 11, 28, 9, 47, tzinfo=ET), 0, force_now=True), "weekend")


if __name__ == "__main__":
    unittest.main(verbosity=2)
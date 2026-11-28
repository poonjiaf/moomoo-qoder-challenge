"""Offline tests for the 1-minute bucket feed used by the four trend runners.

The 2026-11-23 defect: recent_buckets() read `moomoo ticker -n 750`, but at ~62
SPY prints/s the newest 750 prints covered 12 s, so no closed 60 s bucket ever
entered the window and every runner sat idle. It now reads `moomoo kline --ktype 1`
(cumulative 1-minute bars) and uses each bar's own close.

Run: python3 tools/test_buckets.py
"""

import datetime
import importlib.util
import pathlib
import sys
import unittest
import zoneinfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
ET = zoneinfo.ZoneInfo("America/New_York")
MODULES = ("bullish", "bearish", "bullishsoxl", "bearishsoxs")


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bar(ts_ms, close):
    return {"time_key": ts_ms, "close_price": close, "open_price": close,
            "high_price": close, "low_price": close, "date": 20261123}


class BucketSourceTests(unittest.TestCase):
    def setUp(self):
        self.modules = {name: load(name) for name in MODULES}
        # 10:00, 10:01 closed; 10:02 still forming
        self.base = int(datetime.datetime(2026, 11, 23, 10, 0, tzinfo=ET).timestamp() * 1000)
        self.payload = {"kline_list": [bar(self.base, 721.10),
                                       bar(self.base + 60_000, 721.55),
                                       bar(self.base + 120_000, 721.40)]}

    def test_maps_bar_close_to_bucket_start(self):
        for name, module in self.modules.items():
            with self.subTest(module=name):
                module.cli_json = lambda args, p=self.payload: p
                got = module.recent_buckets(datetime.datetime(2026, 11, 23, 10, 2, 20, tzinfo=ET))
                self.assertEqual(got, [(self.base, 721.10), (self.base + 60_000, 721.55),
                                       (self.base + 120_000, 721.40)])

    def test_in_progress_bar_is_returned_and_the_loop_filter_skips_it(self):
        # The loop's guard is `now_ms < ts + BUCKET_MS`; the forming bar must fail it.
        module = self.modules["bullish"]
        module.cli_json = lambda args: self.payload
        now = datetime.datetime(2026, 11, 23, 10, 2, 20, tzinfo=ET)
        now_ms = now.timestamp() * 1000
        closed = [ts for ts, _ in module.recent_buckets(now)
                  if not now_ms < ts + module.BUCKET_MS]
        self.assertEqual(closed, [self.base, self.base + 60_000])

    def test_data_wrapper_and_key_aliases(self):
        module = self.modules["bearish"]
        wrapped = {"data": {"kline_list": [
            {"time_key": self.base, "close_price": 700.0},
            {"time_key": None, "close_price": 1.0},           # no timestamp -> dropped
            {"time_key": self.base + 60_000, "close_price": None},  # no close -> dropped
        ]}}
        module.cli_json = lambda args: wrapped
        got = module.recent_buckets(datetime.datetime(2026, 11, 23, 10, 5, tzinfo=ET))
        self.assertEqual(got, [(self.base, 700.0)])

    def test_extended_time_flag_follows_the_session(self):
        for name, module in self.modules.items():
            with self.subTest(module=name):
                seen = {}

                def fake(args, seen=seen):
                    seen["args"] = args
                    return self.payload

                module.cli_json = fake
                module.recent_buckets(datetime.datetime(2026, 11, 23, 10, 5, tzinfo=ET))
                self.assertIn("0", seen["args"][seen["args"].index("--extended-time") + 1])
                module.recent_buckets(datetime.datetime(2026, 11, 23, 8, 5, tzinfo=ET))
                self.assertEqual(seen["args"][seen["args"].index("--extended-time") + 1], "1")

    def test_empty_feed_is_not_an_error(self):
        module = self.modules["bullishsoxl"]
        module.cli_json = lambda args: {"kline_list": []}
        self.assertEqual(module.recent_buckets(datetime.datetime(2026, 11, 23, 10, 5, tzinfo=ET)), [])


if __name__ == "__main__":
    unittest.main()

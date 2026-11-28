#!/usr/bin/env python3
"""Replay the v1.20 trend rules on cached 1-minute bars.

Mirrors bullish.py / bearish.py / bullishsoxl.py / bearishsoxs.py:

  60-second buckets on SPY (TQQQ, SQQQ) or SOXX (SOXL, SOXS), deadband 0.10,
  Rule A = 5 consecutive directional buckets, Rule B = 10+ opposite buckets
  immediately followed by 3 directional, adds on directional streaks 6/9/12/15,
  5 lots x 3 groups x 15 buys per day, 3% trailing stop under the group's high
  (the only exit), entries stop 15:45 ET, the whole group is sold 15:55 ET, entries
  re-arm 16:00 ET, no entries after 19:40 ET, hard flatten 19:50 ET.

Fill model (documented, not a tick-level simulation):
  * the bucket close at minute T is acted on at the open of minute T+1
  * a stop that is touched inside a minute fills at the stop, or at the open
    when the minute gaps through it
  * the 15:55 and 19:50 zero points fill at their minute's close

Usage:
    python3 backtest.py                 # default 0.0 cents slippage
    python3 backtest.py --slip 0.01     # 1 cent per side
    python3 backtest.py --json          # machine-readable result
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
CACHE = BASE / "state" / "bars_1m"
ET = ZoneInfo("America/New_York")

EQUITY0 = 100_000.0
MIN_MOVE = 0.10
UP_TRIGGER = 5
B_TRIGGER = 3
DOWN_PRECURSOR = 10
ADD_EVERY = 3
MAX_LOTS = 5
MAX_GROUPS = 3
MAX_BUYS_DAY = MAX_LOTS * MAX_GROUPS
STOP_LOSS_PCT = 0.03  # 3% trail, mirrors the live runners
MAX_BUY_PCT = 0.005
MAX_POSITION_PCT = 0.05
MAX_CONCURRENT = 10
MAX_GROSS_PCT = 0.38
GAP_RESET_MS = 90_000
SESSION_START = 4 * 60
SESSION_END = 20 * 60
LAST_ENTRY = 19 * 60 + 40
FLATTEN = 19 * 60 + 50
MIDDAY_PAUSE = 15 * 60 + 45
MIDDAY_FLATTEN = 15 * 60 + 55
MIDDAY_RESUME = 16 * 60


def entry_open(m: int) -> bool:
    return m <= LAST_ENTRY and not (MIDDAY_PAUSE <= m < MIDDAY_RESUME)

RUNNERS = [
    {"key": "bullish", "name": "Bullish", "trade": "TQQQ", "signal": "SPY", "dir": "up", "lot": 10},
    {"key": "bearish", "name": "Bearish", "trade": "SQQQ", "signal": "SPY", "dir": "down", "lot": 11},
    {"key": "bullishsoxl", "name": "BullishSOXL", "trade": "SOXL", "signal": "SOXX", "dir": "up", "lot": 10},
    {"key": "bearishsoxs", "name": "BearishSOXS", "trade": "SOXS", "signal": "SOXX", "dir": "down", "lot": 8},
]


def load(symbol: str) -> list[dict]:
    return json.loads((CACHE / f"{symbol}.json").read_text())


def et(ts: int) -> datetime:
    return datetime.fromtimestamp(ts / 1000, tz=ET)


def minute(ts: int) -> int:
    d = et(ts)
    return d.hour * 60 + d.minute


def day(ts: int) -> str:
    return et(ts).strftime("%Y-%m-%d")


class Runner:
    def __init__(self, spec: dict, slip: float, stop_pct: float = STOP_LOSS_PCT, trend_exit: bool = False):
        self.spec = spec
        self.slip = slip
        self.stop_pct = stop_pct
        self.trend_exit = trend_exit
        self.trades: list[dict] = []
        self.groups_total = 0
        self.blocked = 0
        self.reset_day(None)

    def reset_day(self, date: str | None) -> None:
        self.date = date
        self.groups_used = 0
        self.buys_today = 0
        self.in_group = False
        self.lots = 0
        self.qty = 0
        self.avg = 0.0
        self.high = 0.0
        self.entry_ts = None
        self.setup = ""
        self.stop = 0.0
        self.up = 0
        self.down = 0
        self.nonup = 0
        self.last_down_run = 0
        self.last_up_run = 0
        self.last_price = None
        self.last_ts = 0
        self.pending_buy = None  # (setup, lots_before)

    @property
    def up_dir(self) -> bool:
        return self.spec["dir"] == "up"

    def classify(self, price: float, ts: int) -> str | None:
        if self.last_price is None or ts - self.last_ts > GAP_RESET_MS:
            self.up = self.down = self.nonup = 0
            self.last_down_run = self.last_up_run = 0
            self.last_price, self.last_ts = price, ts
            return None
        delta = round(price - self.last_price, 2)
        self.last_price, self.last_ts = price, ts
        if delta >= MIN_MOVE:
            moved = "up"
        elif delta <= -MIN_MOVE:
            moved = "down"
        else:
            moved = "flat"
        if moved == "up":
            if self.down > 0:
                self.last_down_run = self.down
            self.up += 1
            self.down = 0
            self.nonup = 0
        elif moved == "down":
            if self.up > 0:
                self.last_up_run = self.up
            self.down += 1
            self.up = 0
            self.nonup += 1
            self.last_down_run = 0
        else:
            self.up = 0
            self.down = 0
            self.nonup += 1
            self.last_down_run = 0
            self.last_up_run = 0
        return moved

    def entry_signal(self) -> bool:
        streak = self.up if self.up_dir else self.down
        opposite_run = self.last_down_run if self.up_dir else self.last_up_run
        if streak >= UP_TRIGGER:
            return True
        return streak >= B_TRIGGER and opposite_run >= DOWN_PRECURSOR

    def setup_label(self) -> str:
        opposite_run = self.last_down_run if self.up_dir else self.last_up_run
        return "B" if opposite_run >= DOWN_PRECURSOR else "A"

    def open_group(self, ts: int) -> None:
        self.in_group = True
        self.lots = 0
        self.groups_used += 1
        self.groups_total += 1
        self.entry_ts = ts

    def add_fill(self, qty: int, price: float) -> None:
        spent = self.avg * self.qty + price * qty
        self.qty += qty
        self.avg = round(spent / self.qty, 6) if self.qty else 0.0
        self.high = max(self.high, price)
        self.stop = round(max(self.high, self.avg) * (1 - self.stop_pct), 4)
        self.lots += 1
        self.buys_today += 1

    def close_group(self, ts: int, price: float, reason: str, fill_price: float | None = None) -> None:
        if self.qty <= 0:
            return
        px = fill_price if fill_price is not None else price
        proceeds = (px - self.slip) * self.qty
        cost = self.avg * self.qty
        self.trades.append(
            {
                "runner": self.spec["name"],
                "trade": self.spec["trade"],
                "setup": self.setup,
                "entry_ts": self.entry_ts,
                "exit_ts": ts,
                "qty": self.qty,
                "avg": round(self.avg, 4),
                "exit": round(px, 4),
                "pnl": round(proceeds - cost, 2),
                "pct": round((px - self.avg) / self.avg * 100, 3) if self.avg else 0.0,
                "reason": reason,
                "lots": self.lots,
            }
        )
        self.qty = 0
        self.avg = 0.0
        self.high = 0.0
        self.stop = 0.0
        self.in_group = False
        self.lots = 0
        self.entry_ts = None


def run(
    bars: dict[str, list[dict]],
    slip: float,
    only: set[str] | None = None,
    stop_pct: float = STOP_LOSS_PCT,
    trend_exit: bool = False,
) -> dict:
    grid = sorted({b["ts"] for b in bars["SPY"]})
    index = {sym: {b["ts"]: b for b in rows} for sym, rows in bars.items()}
    runners = [Runner(s, slip, stop_pct, trend_exit) for s in RUNNERS if not only or s["key"] in only]
    cur_day = None
    equity = EQUITY0

    for ts in grid:
        d = day(ts)
        if d != cur_day:
            cur_day = d
            for r in runners:
                r.reset_day(d)
        m = minute(ts)
        if m < SESSION_START or m > SESSION_END:
            continue

        # 1. entries signalled at the previous minute fill at this minute's open
        for r in runners:
            if r.pending_buy is None:
                continue
            bar = index[r.spec["trade"]].get(ts)
            setup, lots_before = r.pending_buy
            r.pending_buy = None
            if bar is None or bar["o"] <= 0 or not entry_open(m):
                continue
            price = bar["o"] + slip
            qty = min(r.spec["lot"], int(equity * MAX_BUY_PCT // price)) if price > 0 else 0
            if qty < 1:
                r.blocked += 1
                if lots_before == 0:
                    r.in_group = False
                    r.groups_used = max(0, r.groups_used - 1)
                    r.groups_total = max(0, r.groups_total - 1)
                continue
            if (r.qty + qty) * price > equity * MAX_POSITION_PCT:
                r.blocked += 1
                continue
            held = sum(1 for o in runners if o.qty > 0 and o is not r)
            gross = sum(
                o.qty * (index[o.spec["trade"]].get(ts, {}).get("c") or o.avg)
                for o in runners
                if o.qty > 0
            )
            if lots_before == 0 and held >= MAX_CONCURRENT - 1:
                r.blocked += 1
                r.in_group = False
                r.groups_used = max(0, r.groups_used - 1)
                r.groups_total = max(0, r.groups_total - 1)
                continue
            if lots_before == 0 and equity > 0 and gross + qty * price > equity * MAX_GROSS_PCT:
                r.blocked += 1
                r.in_group = False
                r.groups_used = max(0, r.groups_used - 1)
                r.groups_total = max(0, r.groups_total - 1)
                continue
            if lots_before == 0:
                r.setup = setup
            r.add_fill(qty, price)

        # 2. the 3% trailing stop, checked inside the minute
        for r in runners:
            if r.qty <= 0:
                continue
            bar = index[r.spec["trade"]].get(ts)
            if bar is None:
                continue
            r.high = max(r.high or r.avg, bar["h"] or 0.0)
            r.stop = round(max(r.high, r.avg) * (1 - r.stop_pct), 4)
            if bar["l"] > r.stop:
                continue
            fill = bar["o"] if bar["o"] <= r.stop else r.stop
            r.close_group(ts, fill, f"trail {r.stop_pct:.0%} ({fill:.2f} vs high {r.high:.2f})")

        # 3. the two zero points: the whole group at 15:55, the hard flatten at 19:50
        midday = MIDDAY_FLATTEN <= m < MIDDAY_RESUME
        if midday or m >= FLATTEN:
            for r in runners:
                if r.qty > 0:
                    bar = index[r.spec["trade"]].get(ts)
                    px = bar["c"] if bar and bar["c"] > 0 else r.avg
                    r.close_group(ts, px, "flatten 15:55" if midday else "flatten 19:50")
            if m >= FLATTEN:
                continue

        # 4. bucket close -> state machine
        for r in runners:
            sig = index[r.spec["signal"]].get(ts)
            if sig is None or sig["c"] <= 0:
                continue
            moved = r.classify(sig["c"], ts)
            if moved is None:
                continue
            if r.in_group:
                if r.qty <= 0:
                    r.in_group = False
                    r.lots = 0
                    continue
                streak = r.up if r.up_dir else r.down
                if r.trend_exit:
                    opposite = "down" if r.up_dir else "up"
                    tbar = index[r.spec["trade"]].get(ts)
                    px = tbar["c"] if tbar and tbar["c"] > 0 else r.avg
                    if moved == opposite:
                        r.close_group(ts, px, f"trend break (1 {opposite})")
                        continue
                    if r.nonup >= 3:
                        r.close_group(ts, px, "trend break (3 quiet)")
                        continue
                if moved == r.spec["dir"] and streak % ADD_EVERY == 0 and r.lots < MAX_LOTS:
                    if r.buys_today < MAX_BUYS_DAY and entry_open(m):
                        r.pending_buy = (r.setup_label(), r.lots)
            elif r.groups_used < MAX_GROUPS and entry_open(m) and r.entry_signal():
                r.open_group(ts)
                if r.buys_today < MAX_BUYS_DAY:
                    r.pending_buy = (r.setup_label(), 0)

        # realized equity feeds the per-buy cap
        equity = EQUITY0 + sum(t["pnl"] for r in runners for t in r.trades)

    # anything still open at the end of the data is marked at its last close
    for r in runners:
        if r.qty > 0:
            last = bars[r.spec["trade"]][-1]
            r.close_group(last["ts"], last["c"], "end of data")

    return summarise(runners, equity)


def summarise(runners: list[Runner], equity: float) -> dict:
    rows = []
    trades = [t for r in runners for t in r.trades]
    for r in runners:
        tr = r.trades
        wins = [t for t in tr if t["pnl"] > 0]
        losses = [t for t in tr if t["pnl"] <= 0]
        hold = [(t["exit_ts"] - t["entry_ts"]) / 60000 for t in tr if t["entry_ts"]]
        rows.append(
            {
                "key": r.spec["key"],
                "name": r.spec["name"],
                "trade": r.spec["trade"],
                "groups": r.groups_total,
                "round_trips": len(tr),
                "buys": sum(t["lots"] for t in tr),
                "wins": len(wins),
                "losses": len(losses),
                "win_rate": round(len(wins) / len(tr) * 100, 1) if tr else 0.0,
                "pnl": round(sum(t["pnl"] for t in tr), 2),
                "avg_win": round(sum(t["pnl"] for t in wins) / len(wins), 2) if wins else 0.0,
                "avg_loss": round(sum(t["pnl"] for t in losses) / len(losses), 2) if losses else 0.0,
                "worst": round(min((t["pnl"] for t in tr), default=0.0), 2),
                "best": round(max((t["pnl"] for t in tr), default=0.0), 2),
                "avg_hold_min": round(sum(hold) / len(hold), 1) if hold else 0.0,
                "stops": sum(1 for t in tr if t["reason"].startswith("stop")),
                "flattens": sum(1 for t in tr if t["reason"].startswith("flatten")),
                "max_lots": max((t["lots"] for t in tr), default=0),
            }
        )
    return {
        "runners": rows,
        "trades": sorted(trades, key=lambda t: t["exit_ts"]),
        "equity": round(equity, 2),
        "net": round(equity - EQUITY0, 2),
    }


def fmt_ts(ts: int | None) -> str:
    return et(ts).strftime("%m-%d %H:%M") if ts else "—"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slip", type=float, default=0.0, help="dollars per side")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--trades", action="store_true")
    ap.add_argument("--only", default="", help="comma-separated runner keys")
    ap.add_argument("--stop", type=float, default=STOP_LOSS_PCT, help="stop distance (0.03 = 3%)")
    ap.add_argument("--trend-exit", action="store_true", help="v1.19 exits: 1 opposite or 3 quiet buckets")
    args = ap.parse_args()

    bars = {sym: load(sym) for sym in ("SPY", "SOXX", "TQQQ", "SQQQ", "SOXL", "SOXS")}
    only = {k for k in args.only.split(",") if k} or None
    res = run(bars, args.slip, only, args.stop, args.trend_exit)
    if args.json:
        print(json.dumps(res, indent=1))
        return 0

    print(
        f"stop {args.stop:.0%}  trend-exit {'on' if args.trend_exit else 'off'}  "
        f"slippage {args.slip:.2f}/side  bars {fmt_ts(bars['SPY'][0]['ts'])} -> {fmt_ts(bars['SPY'][-1]['ts'])}"
    )
    print()
    head = f"{'runner':12}{'trips':>6}{'buys':>6}{'W/L':>8}{'win%':>7}{'net $':>10}{'avg win':>9}{'avg loss':>9}{'worst':>9}{'hold m':>8}{'stops':>7}{'flat':>6}"
    print(head)
    print("-" * len(head))
    for r in res["runners"]:
        print(
            f"{r['name']:12}{r['round_trips']:>6}{r['buys']:>6}{r['wins']:>4}/{r['losses']:<3}"
            f"{r['win_rate']:>7.1f}{r['pnl']:>10.2f}{r['avg_win']:>9.2f}{r['avg_loss']:>9.2f}"
            f"{r['worst']:>9.2f}{r['avg_hold_min']:>8.1f}{r['stops']:>7}{r['flattens']:>6}"
        )
    print("-" * len(head))
    print(f"{'TOTAL':12}{'':>6}{'':>6}{'':>8}{'':>7}{res['net']:>10.2f}")
    print()
    if args.trades:
        print(f"{'exit (ET)':14}{'runner':12}{'qty':>5}{'avg':>9}{'exit':>9}{'%':>8}{'pnl $':>9}  reason")
        for t in res["trades"]:
            print(
                f"{fmt_ts(t['exit_ts']):14}{t['runner']:12}{t['qty']:>5}{t['avg']:>9.2f}{t['exit']:>9.2f}"
                f"{t['pct']:>8.2f}{t['pnl']:>9.2f}  {t['reason']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

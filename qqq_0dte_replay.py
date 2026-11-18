#!/usr/bin/env python3
"""Replay the QQQ 0DTE credit spreads on cached 1-minute bars (read-only).

Reads state/bars_1m, computes the OTBearQQQ / OTBullQQQ signal at each candidate
entry minute, then marks the spread to the 15:50 ET flatten.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
CACHE = BASE / "state" / "bars_1m"
ET = ZoneInfo("America/New_York")
DAY = "2026-11-17"
OPEN_BREAK = 1.00
WING = 8
LOTS = 5
ENTRY_FROM = "13:30"
ENTRY_TO = "14:30"
FLATTEN = "15:50"
ROUND_TRIP = 0.04  # 1 cent adverse per leg on entry and again on exit


def load(symbol: str) -> dict[str, dict]:
    path = CACHE / f"{symbol}.json"
    raw = json.loads(path.read_text())
    bars = raw["bars"] if isinstance(raw, dict) else raw
    out = {}
    for b in bars:
        stamp = datetime.fromtimestamp(b["ts"] / 1000, ET)
        if stamp.strftime("%Y-%m-%d") != DAY:
            continue
        out[stamp.strftime("%H:%M")] = b
    return out


def minutes(start: str, end: str) -> list[str]:
    out = []
    t = datetime.strptime(f"{DAY} {start}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
    stop = datetime.strptime(f"{DAY} {end}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
    while t <= stop:
        out.append(t.strftime("%H:%M"))
        t = datetime.fromtimestamp(t.timestamp() + 60, ET)
    return out


def close_at(series: dict[str, dict], minute: str, floor: str = "09:31") -> float | None:
    """Close of the given minute, forward-filled from the last print."""
    for m in reversed(minutes(floor, minute)):
        bar = series.get(m)
        if bar and bar["c"] > 0:
            return bar["c"]
    return None


def main() -> int:
    qqq = load("QQQ")
    open_ref = close_at(qqq, "09:29", floor="04:00")
    window = minutes("12:00", "13:30")
    high_ref = max(qqq[m]["h"] for m in window if m in qqq)
    low_ref = min(qqq[m]["l"] for m in window if m in qqq)
    print(f"QQQ {DAY}: open {open_ref:.2f} | 12:00-13:30 high {high_ref:.2f} low {low_ref:.2f}")

    call_short = round(high_ref)
    call_long = call_short + WING
    put_short = round(low_ref)
    put_long = put_short - WING
    print(f"OTBearQQQ strikes: {call_short}C / {call_long}C   OTBullQQQ strikes: {put_short}P / {put_long}P")

    legs = {
        "call_short": load(f"QQQ261117C{call_short}000"),
        "call_long": load(f"QQQ261117C{call_long}000"),
        "put_short": load(f"QQQ261117P{put_short}000"),
        "put_long": load(f"QQQ261117P{put_long}000"),
        "mirror_short": load(f"QQQ261117P{call_short}000"),
        "mirror_long": load(f"QQQ261117P{call_short - WING}000"),
    }

    def mark(kind: str, minute: str) -> float | None:
        """Mid spread (short leg − long leg) at the close of the given minute."""
        short = close_at(legs[f"{kind}_short"], minute)
        long_ = close_at(legs[f"{kind}_long"], minute)
        if short is None or long_ is None:
            return None
        return short - long_

    rows = []
    for minute in minutes(ENTRY_FROM, ENTRY_TO):
        spot = close_at(qqq, minute)
        if spot is None:
            continue
        bear = spot < open_ref - OPEN_BREAK and spot < high_ref
        bull = spot > open_ref + OPEN_BREAK and spot > low_ref
        rows.append((minute, spot, bear, bull))

    first_bear = next((r for r in rows if r[2]), None)
    print(f"first bear-signal minute: {first_bear[0]} spot {first_bear[1]:.2f}" if first_bear else "no bear signal")

    labels = {
        "call": f"OTBearQQQ {call_short}C/{call_long}C",
        "put": f"OTBullQQQ {put_short}P/{put_long}P (rule strikes)",
        "mirror": f"put {call_short}P/{call_short - WING}P (put mirror of the call strikes)",
    }

    def replay(kind: str, entries: list[tuple[str, float]]) -> None:
        exit_mid = mark(kind, FLATTEN)
        print(f"\n=== {labels[kind]}, flatten {FLATTEN} ===")
        print(f"  exit mid at {FLATTEN}: {'n/a' if exit_mid is None else f'{exit_mid:.2f}'}")
        for minute, _ in entries:
            entry = mark(kind, minute)
            if entry is None or exit_mid is None:
                continue
            pnl = (entry - exit_mid - ROUND_TRIP) * 100 * LOTS
            path = [p for p in (mark(kind, m) for m in minutes(minute, FLATTEN)) if p is not None]
            worst = max(path) if path else entry
            best = min(path) if path else entry
            mae = (entry - worst) * 100 * LOTS
            mfe = (entry - best) * 100 * LOTS
            print(
                f"  entry {minute}: credit {entry:.2f} -> exit {exit_mid:.2f}  "
                f"P&L {pnl:+8.2f}  (MAE {mae:+8.2f}  MFE {mfe:+8.2f}, worst mid {worst:.2f})"
            )

    checkpoints = [(m, s) for m, s, b, _ in rows if b and m in ("13:30", "13:45", "14:00", "14:15", "14:30", "15:00")]
    replay("call", checkpoints)
    replay("mirror", [(m, s) for m, s, _, _ in rows if m in ("13:30", "14:00", "15:00")])
    replay("put", [(m, s) for m, s, _, _ in rows if m in ("13:30", "14:00", "15:00")])

    def spread_pnl(kind: str, minute: str) -> float | None:
        entry, exit_ = mark(kind, minute), mark(kind, FLATTEN)
        return None if entry is None or exit_ is None else (entry - exit_ - ROUND_TRIP) * 100 * LOTS

    print(f"\n=== P&L distribution over every eligible entry minute ({ENTRY_FROM}-{ENTRY_TO}) ===")
    for kind in ("call", "put", "mirror"):
        pnls = sorted(p for m, _, bear, bull in rows
                      if (bear if kind == "call" else bull)
                      for p in [spread_pnl(kind, m)] if p is not None)
        if not pnls:
            print(f"  {labels[kind]}: no eligible minute")
            continue
        wins = sum(1 for p in pnls if p > 0)
        mid = pnls[len(pnls) // 2]
        print(f"  {labels[kind]}: n={len(pnls)} wins={wins} median {mid:+.0f} "
              f"best {max(pnls):+.0f} worst {min(pnls):+.0f}")

    spot_close = close_at(qqq, "15:59")
    print(f"\nQQQ at 15:59 {spot_close:.2f}")
    bull_minutes = [m for m, _, _, b in rows if b]
    print(f"bull-signal minutes in {ENTRY_FROM}-{ENTRY_TO}: {len(bull_minutes)}"
          + (f" (first {bull_minutes[0]})" if bull_minutes else " — the put replays above are counterfactual"))
    print("  post-15:50 option prints are excluded: the extended-session tape is thin and "
          "diverges from the ETF by >1 pt, so it cannot price an expiry hold.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

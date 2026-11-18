#!/usr/bin/env python3
"""Read-only preview: how many Rule A entries a 60s trend gate would block.

Replays the bucket events each runner already logged (state/<runner>_events.jsonl)
through the same deadband classifier, finds every Rule A completion, and scores
it against the signal instrument's change over the last N seconds of bucket
closes. No orders, no state writes, no network.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STATE = BASE / "state"

RUNNERS = {
    # runner: (signal symbol, min move, direction that fires A)
    "bullish": ("SPY", 0.02, "up"),
    "bearish": ("SPY", 0.02, "down"),
    "bullishsoxl": ("SOXX", 0.03, "up"),
    "bearishsoxs": ("SOXX", 0.03, "down"),
}
RULE_A = 5
DOWN_PRECURSOR = 10
B_TRIGGER = 3
GAP_RESET_MS = 20_000


def buckets(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("event") == "bucket" and row.get("price") is not None:
            rows.append(row)
    dedup = {int(r["ts"]): r for r in rows}  # restarts can log the same bucket twice
    return [dedup[k] for k in sorted(dedup)]


def change_over(history: list[tuple[int, float]], ts: int, window_ms: int) -> float | None:
    """Close closest to (ts - window) among the buckets already seen, within 15s."""
    target = ts - window_ms
    best = None
    for h_ts, price in reversed(history):
        if h_ts <= target:
            best = (h_ts, price)
            break
    if best is None or target - best[0] > 15_000:
        return None
    return round(history[-1][1] - best[1], 4)


def replay(rows: list[dict], min_move: float, direction: str, window_ms: int) -> dict:
    up = down = last_down_run = last_up_run = 0
    prev_ts = prev_price = None
    history: list[tuple[int, float]] = []
    a_runs: list[dict] = []
    b_signals = 0
    directional = counter_trend = 0
    for row in rows:
        ts, price = int(row["ts"]), float(row["price"])
        if prev_price is None or ts - int(prev_ts) > GAP_RESET_MS:
            up = down = last_down_run = last_up_run = 0
            prev_ts, prev_price = ts, price
            history.append((ts, price))
            continue
        history.append((ts, price))
        delta = round(price - prev_price, 2)
        moved = "up" if delta >= min_move else "down" if delta <= -min_move else "flat"
        if moved == "up":
            if down:
                last_down_run = down
            up, down, last_up_run = up + 1, 0, 0
        elif moved == "down":
            if up:
                last_up_run = up
            down, up, last_down_run = down + 1, 0, 0
        else:
            up = down = last_down_run = last_up_run = 0

        streak = up if direction == "up" else down
        if moved == direction:
            chg_now = change_over(history, ts, window_ms)
            directional += 1
            if chg_now is not None and gate_pass(chg_now, direction, 0.0) is False:
                counter_trend += 1
        if streak == RULE_A:
            chg = change_over(history, ts, window_ms)
            a_runs.append({"ts": ts, "close": price, "change": chg,
                           "class": row["class"], "ts_sgt": row["ts_sgt"]})
        if direction == "up" and streak == B_TRIGGER and last_down_run >= DOWN_PRECURSOR:
            b_signals += 1
        if direction == "down" and streak == B_TRIGGER and last_up_run >= DOWN_PRECURSOR:
            b_signals += 1
        prev_ts, prev_price = ts, price
    return {"a_runs": a_runs, "b_signals": b_signals,
            "directional": directional, "counter_trend": counter_trend}


def gate_pass(change: float | None, direction: str, threshold: float) -> bool | None:
    """Bull family: A needs a non-negative window change. Bear family mirrors it."""
    if change is None:
        return None
    return change >= threshold if direction == "up" else change <= -threshold


def summarise(name: str, rows: list[dict], window_ms: int) -> dict:
    symbol, min_move, direction = RUNNERS[name]
    out = replay(rows, min_move, direction, window_ms)
    runs = out["a_runs"]
    blocked = [r for r in runs if gate_pass(r["change"], direction, 0.0) is False]
    allowed = [r for r in runs if gate_pass(r["change"], direction, 0.0) is True]
    unknown = [r for r in runs if r["change"] is None]
    return {
        "runner": name, "symbol": symbol, "direction": direction,
        "buckets": len(rows), "a_runs": runs, "b_signals": out["b_signals"],
        "blocked": len(blocked), "allowed": len(allowed), "unknown": len(unknown),
        "directional": out["directional"], "counter_trend": out["counter_trend"],
        "flat_runs": len([r for r in runs if gate_pass(r["change"], direction, 0.10) is False]),
        "wide_runs": len([r for r in runs if gate_pass(r["change"], direction, 0.20) is False]),
        "span": (rows[0]["ts_sgt"], rows[-1]["ts_sgt"]) if rows else ("", ""),
        "by_hour": Counter(r["ts_sgt"][11:13] for r in runs),
        "blocked_by_hour": Counter(r["ts_sgt"][11:13] for r in blocked),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runner", choices=sorted(RUNNERS), help="one runner (default: all)")
    ap.add_argument("--window", type=int, default=60, help="trend window in seconds")
    ap.add_argument("--examples", type=int, default=6, help="recent A runs to print per runner")
    ap.add_argument("--json", action="store_true", help="emit raw summary as JSON")
    args = ap.parse_args()

    window_ms = args.window * 1000
    names = [args.runner] if args.runner else list(RUNNERS)
    report = {}
    for name in names:
        path = STATE / f"{name}_events.jsonl"
        if not path.exists():
            print(f"{name}: no events file", flush=True)
            continue
        report[name] = summarise(name, buckets(path), window_ms)

    if args.json:
        print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "a_runs"} for k, v in report.items()},
                         indent=2, default=str))
        return 0

    print(f"Rule A trend gate preview — window {args.window}s on the signal instrument (read-only)\n")
    print(f"{'runner':13s} {'sig':5s} {'dir':5s} {'A runs':>6s} {'blk@0':>6s} {'blk@.10':>7s} "
          f"{'blk@.20':>7s} {'unk':>4s} {'B':>4s}  session (SGT)")
    for v in report.values():
        print(f"{v['runner']:13s} {v['symbol']:5s} {v['direction']:5s} {len(v['a_runs']):6d} "
              f"{v['blocked']:6d} {v['flat_runs']:7d} {v['wide_runs']:7d} {v['unknown']:4d} "
              f"{v['b_signals']:4d}  {v['span'][0][11:19]}-{v['span'][1][11:19]}")
    print()
    print("Counter-trend buckets (display noise the gate would suppress):")
    print(f"{'runner':13s} {'directional':>11s} {'vs 60s trend':>12s} {'share':>6s}")
    for v in report.values():
        share = 100.0 * v["counter_trend"] / v["directional"] if v["directional"] else 0.0
        print(f"{v['runner']:13s} {v['directional']:11d} {v['counter_trend']:12d} {share:5.1f}%")
    print()
    for v in report.values():
        runs = v["a_runs"][-args.examples:]
        if not runs:
            continue
        print(f"{v['runner']} — last {len(runs)} Rule A triggers "
              f"(change measured on {v['symbol']} over {args.window}s):")
        for r in runs:
            chg = "n/a" if r["change"] is None else f"{r['change']:+.2f}"
            verdict = "would block" if gate_pass(r["change"], v["direction"], 0.0) is False else "would pass"
            print(f"  {r['ts_sgt'][11:19]}  close {r['close']:.2f}  {args.window}s {chg:>6s}  -> {verdict}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

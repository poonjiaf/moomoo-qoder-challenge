#!/usr/bin/env python3
"""Read-only session audit: proves the QCA worker never replays and the runners keep trading.

Every cycle it (a) tails logs/worker.log from a saved offset and flags any tool_use id
executed more than once, (b) checks the stack's processes and the four runner state files,
and (c) counts today's paper orders by runner. It never places, modifies or cancels an order.

    python3 qca/audit.py --once
    python3 qca/audit.py --loop 180 --until 20:00
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
WORKER_LOG = ROOT / "logs" / "worker.log"
CURSOR = ROOT / "state" / "audit_cursor.json"
PREV = ROOT / "state" / "audit_prev.json"
RECORDS = ROOT / "state" / "session_audit.jsonl"

ET = ZoneInfo("America/New_York")
RUNNERS = ["bullish", "bearish", "bullishsoxl", "bearishsoxs"]
# The option agents are regular-session-only and exit at 16:00 ET, so their
# absence is only a fault inside that window.
OPTION_PROCESSES = {
    "dropdrop": "dropdrop.py --execute",
    "dairy": "dairy.py --execute",
    "otspread": "otspread.py --execute",
}
PROCESSES = {
    "monitor": "market_monitor.py --interval",
    "bullish": "bullish.py --execute",
    "bearish": "bearish.py --execute",
    "bullishsoxl": "bullishsoxl.py --execute",
    "bearishsoxs": "bearishsoxs.py --execute",
    **OPTION_PROCESSES,
    "flatten_options": "flatten_options.py --execute",
    "worker": "qca/worker.py",
    "supervisor": "qca/supervise.py",
    # No self-check: macOS pgrep never reports its own ancestors, so the audit
    # would always conclude it is down. Its own record is the liveness evidence.
}
ORDER_TAG = re.compile(r"^(BULLISH|BEARISH|BULLISH\s*SOXL|BEARISH\s*SOXS)")


def now_et():
    return datetime.now(ET)


def option_window(clock=None):
    et = clock or now_et()
    return et.weekday() < 5 and (9, 30) <= (et.hour, et.minute) < (16, 0)


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj))


def tail_worker_log(state):
    """Consume new worker.log lines; count executions per tool_use id."""
    offset = state.get("offset", 0)
    size = WORKER_LOG.stat().st_size if WORKER_LOG.exists() else 0
    if size < offset:
        offset = 0
    counts = state.get("ran", {})
    stale = state.get("stale", 0)
    suppressed = state.get("suppressed", 0)
    blocked = state.get("blocked", 0)
    if size > offset:
        with WORKER_LOG.open("r", encoding="utf-8", errors="replace") as fh:
            fh.seek(offset)
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                event = rec.get("event")
                if event == "tool_ran":
                    key = rec.get("tool_use_id") or f"no-id:{rec.get('command', '')[:60]}"
                    counts[key] = counts.get(key, 0) + 1
                elif event == "tool_result_stale":
                    stale += 1
                elif event == "tool_use_suppressed":
                    suppressed += 1
                elif event == "tool_blocked":
                    blocked += 1
            offset = fh.tell()
    state.update({"offset": offset, "ran": counts, "stale": stale,
                  "suppressed": suppressed, "blocked": blocked})
    return state


def alive(pattern):
    """pgrep twice, so a transient miss cannot raise a false alert."""
    for attempt in range(2):
        if subprocess.run(["pgrep", "-f", pattern], capture_output=True).returncode == 0:
            return True
        if attempt == 0:
            time.sleep(2)
    return False


def worker_polling():
    """Authoritative liveness: does the queue see a worker polling?"""
    try:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "qca" / "worker.py"), "--stats"],
            capture_output=True, text=True, timeout=40,
        )
        if proc.returncode != 0:
            return None
        return int(json.loads(proc.stdout).get("workers_polling", 0))
    except (subprocess.SubprocessError, ValueError):
        return None


def moomoo(args, timeout=45):
    try:
        proc = subprocess.run(
            ["moomoo"] + args + ["--format", "json", "--source", "skill"],
            capture_output=True, text=True, timeout=timeout,
        )
        if proc.returncode != 0:
            return None
        return json.loads(proc.stdout)
    except (subprocess.SubprocessError, ValueError):
        return None


def runner_activity(prev):
    now = time.time()
    out = {}
    for name in RUNNERS:
        path = ROOT / "state" / f"{name}_state.json"
        try:
            data = json.loads(path.read_text())
            age = now - path.stat().st_mtime
        except (OSError, ValueError):
            out[name] = {"fresh": False, "age": None, "bucket": None}
            continue
        moved = data.get("last_bucket_ts") != (prev.get(name) or {}).get("bucket")
        out[name] = {"fresh": age < 900, "age": round(age), "bucket": data.get("last_bucket_ts"),
                     "moved": moved, "in_group": data.get("in_group"),
                     "lots": data.get("lots"), "halted": data.get("halted"),
                     "groups_used": data.get("groups_used"), "buys_today": data.get("buys_today"),
                     "last_price": data.get("last_price")}
    return out


def today_orders():
    payload = moomoo(["sim", "order", "list", "-a", "5829806", "-m", "US"])
    if not payload:
        return None
    today = now_et().date()
    counts = {}
    for order in payload.get("orders", []):
        try:
            created = datetime.fromtimestamp(int(order["create_time"]) / 1e6, ET).date()
        except (KeyError, ValueError, TypeError):
            continue
        if created != today:
            continue
        text = (order.get("text") or "").strip()
        match = ORDER_TAG.match(text)
        key = (match.group(1) if match else text) or "untagged"
        bucket = counts.setdefault(key, {"orders": 0, "filled": 0, "qty": 0})
        bucket["orders"] += 1
        if str(order.get("status")) == "4":
            bucket["filled"] += 1
            bucket["qty"] += int(float(order.get("cum_qty") or 0))
    return counts


def stock_positions():
    payload = moomoo(["sim", "position", "-a", "5829806", "-m", "US"])
    if not payload:
        return None
    return {p.get("symbol"): p.get("qty") for p in payload.get("positions", [])}


def cycle(clock=None):
    state = tail_worker_log(load_json(CURSOR, {}))
    prev = load_json(PREV, {})
    replays = {k: v for k, v in state["ran"].items() if v > 1}
    processes = {name: alive(pattern) for name, pattern in PROCESSES.items()}
    polling = worker_polling()
    runners = runner_activity(prev)
    orders = today_orders()
    positions = stock_positions()
    clock_et = clock or now_et()
    in_option_window = option_window(clock_et)

    alerts = []
    if replays:
        alerts.append(f"replay: {replays}")
    if state["stale"]:
        alerts.append(f"{state['stale']} stale tool results")
    if state["blocked"]:
        alerts.append(f"{state['blocked']} blocked tool calls")
    for name, up in processes.items():
        if up:
            continue
        if name in OPTION_PROCESSES and not in_option_window:
            continue
        alerts.append(f"{name} not running")
    if polling is None:
        alerts.append("worker queue stats unavailable")
    elif polling < 1 and not processes.get("worker"):
        # A worker serving a leased session stops polling until the lease ends,
        # so workers_polling 0 is only a fault when the process is gone too.
        alerts.append("worker not polling the queue")
    for name, info in runners.items():
        if info.get("halted"):
            alerts.append(f"{name} halted: {info['halted']}")
        if info.get("age") is not None and not info.get("fresh"):
            alerts.append(f"{name} state stale {info['age']}s")
    if positions:
        shorts = {s: q for s, q in positions.items() if q and float(q) < 0}
        if shorts:
            alerts.append(f"short position {shorts}")
    if orders is None:
        alerts.append("order list unavailable")

    et = clock_et.strftime("%Y-%m-%dT%H:%M:%S")
    record = {
        "ts_et": et,
        "audit_pid": os.getpid(),
        "executed_tool_uses": sum(state["ran"].values()),
        "distinct_tool_uses": len(state["ran"]),
        "replays": replays,
        "stale": state["stale"],
        "suppressed": state["suppressed"],
        "blocked": state["blocked"],
        "processes": processes,
        "workers_polling": polling,
        "runners": runners,
        "orders_today": orders,
        "positions": positions,
        "alerts": alerts,
    }
    RECORDS.parent.mkdir(parents=True, exist_ok=True)
    with RECORDS.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    save_json(CURSOR, state)
    save_json(PREV, {k: {"bucket": v["bucket"]} for k, v in runners.items()})

    down = [k for k, v in processes.items() if not v]
    print(f"{et} ET | tool_uses={len(state['ran'])} runs={sum(state['ran'].values())} "
          f"replays={len(replays)} stale={state['stale']} down={down or 'none'} "
          f"orders={orders} pos={positions}", flush=True)
    for alert in alerts:
        print(f"ALERT {alert}", flush=True)
    return 0 if not alerts else 2


def summary():
    records = []
    try:
        with RECORDS.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    records.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        print("no audit records yet")
        return 0
    if not records:
        print("no audit records yet")
        return 0
    first, last = records[0], records[-1]
    alerts = [a for r in records for a in r.get("alerts", [])]
    print(f"cycles           {len(records)}  {first['ts_et']} ET -> {last['ts_et']} ET")
    print(f"tool uses run    {last.get('executed_tool_uses')} (distinct {last.get('distinct_tool_uses')})")
    print(f"replays          {last.get('replays')}")
    print(f"stale results    {last.get('stale')}")
    print(f"suppressed       {last.get('suppressed')}")
    print(f"blocked calls    {last.get('blocked')}")
    print(f"worker polling   {last.get('workers_polling')}")
    print(f"processes        {last.get('processes')}")
    print(f"orders today     {last.get('orders_today')}")
    print(f"positions        {last.get('positions')}")
    print(f"alerts           {len(alerts)}")
    for alert in alerts[-10:]:
        print(f"  - {alert}")
    return 0 if not alerts else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--summary", action="store_true", help="print the session summary and exit")
    parser.add_argument("--reset", action="store_true",
                        help="start a fresh audit window at the current end of worker.log")
    parser.add_argument("--loop", type=int, default=0, metavar="SEC")
    parser.add_argument("--until", default="20:00", help="ET wall clock to stop the loop")
    args = parser.parse_args()

    if args.summary:
        return summary()

    if args.reset:
        save_json(CURSOR, {"offset": WORKER_LOG.stat().st_size if WORKER_LOG.exists() else 0,
                           "ran": {}, "stale": 0, "suppressed": 0, "blocked": 0})
        print(f"audit window reset at offset {load_json(CURSOR, {}).get('offset')}", flush=True)

    if args.once or not args.loop:
        return cycle()

    hour, minute = (int(x) for x in args.until.split(":"))
    while True:
        current = now_et()
        cycle(current)
        if (current.hour, current.minute) >= (hour, minute):
            break
        time.sleep(max(30, args.loop))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

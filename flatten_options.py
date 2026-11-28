#!/usr/bin/env python3
"""Guardrail 12: no option position may be carried into its expiry-day close.

Closes every option position on account 5829806 at 15:50 ET, ten minutes before
the 16:00 ET close, and keeps retrying with progressively more aggressive limit
prices until the account is flat or the stop clock runs out.

SPXW legs are the one exception: the root is cash-settled, so it cannot be
assigned as shares, and DropDrop holds its SPXW 0DTE vertical to the settlement
by rule. Those legs and their working orders are left alone and logged.

    python3 flatten_options.py --status      # read-only: what is open, when it fires
    python3 flatten_options.py               # dry-run: wait for 15:50 ET, then report only
    python3 flatten_options.py --execute     # wait for 15:50 ET, then flatten
    python3 flatten_options.py --execute --now   # flatten immediately

Every order is a limit order in the RTH session on account 5829806.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ACCOUNT = "5829806"
MARKET = "US_OPTION"
FLATTEN = dtime(15, 50)
STOP = dtime(16, 5)
POLL_S = 10
PASSES = 12
LIVE_STATUS = (1, 2, 3)  # submitted / partially filled / waiting to submit

ET = ZoneInfo("America/New_York")
SGT = ZoneInfo("Asia/Singapore")

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
EVENTS_PATH = BASE_DIR / "state" / "option_flatten_events.jsonl"
LOCK_GLOB = "option_close_*.lock"
LOCK_WAIT_S = 120    # yield to an option agent's own 15:50 close; then flatten what is left
LOCK_STALE_S = 180

OPTION_RE = re.compile(r"^[A-Z][A-Z.]*\d{6}[CP]\d+$")


def moomoo_bin() -> str:
    found = shutil.which("moomoo")
    if found:
        return found
    fallback = Path.home() / ".moomoo" / "bin" / "moomoo"
    if fallback.exists():
        return str(fallback)
    raise FileNotFoundError("moomoo CLI not found in PATH or ~/.moomoo/bin")


def cli_json(args: list[str], timeout: int = 45) -> dict:
    cmd = [moomoo_bin(), *args, "--format", "json", "--source", "skill"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        detail = (proc.stderr.strip() or proc.stdout.strip()).splitlines()
        first = detail[0] if detail else f"exit {proc.returncode}"
        raise RuntimeError(f"{' '.join(cmd[:4])} failed: {first}")
    return json.loads(proc.stdout or "{}")


def num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def bare(symbol) -> str:
    return str(symbol or "").split(".")[-1].upper()


def full(symbol) -> str:
    """The position endpoint returns bare codes; quotes and orders need MARKET.CODE."""
    code = str(symbol or "").upper()
    return code if "." in code else f"US.{code}"


def is_option(symbol) -> bool:
    return bool(OPTION_RE.match(bare(symbol)))


def cash_settled(symbol) -> bool:
    """SPXW is cash-settled at 16:00 ET, so it is never assigned as shares.

    DropDrop holds its SPXW 0DTE vertical to the settlement by rule, so this
    guard leaves those legs (and their working orders) alone; closing them at
    15:50 would break that rule for no assignment benefit.
    """
    return bare(symbol).startswith("SPXW")


def log(event: str, payload: dict) -> None:
    row = {"ts": datetime.now(ET).isoformat(timespec="seconds"), "event": event, **payload}
    print(json.dumps(row, ensure_ascii=False), flush=True)
    try:
        EVENTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with EVENTS_PATH.open("a") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- account reads


def option_positions() -> list[dict]:
    payload = cli_json(["sim", "position", "--account", ACCOUNT, "--market", MARKET])
    rows = payload.get("positions") if isinstance(payload, dict) else None
    out = []
    for p in rows or []:
        if not is_option(p.get("symbol")):
            continue
        qty = num(p.get("qty"))
        if abs(qty) < 1e-9:
            continue
        out.append(
            {
                "symbol": str(p.get("symbol")),
                "qty": qty,
                "cost": num(p.get("cost_price")),
                "last": num(p.get("cur_price")),
                "name": p.get("stock_name") or "",
            }
        )
    return out


def working_option_orders() -> list[dict]:
    payload = cli_json(["sim", "order", "list", "--account", ACCOUNT, "--market", MARKET])
    rows = payload.get("orders") if isinstance(payload, dict) else None
    out = []
    for o in rows or []:
        if not is_option(o.get("symbol")):
            continue
        if int(num(o.get("status"), -1)) not in LIVE_STATUS:
            continue
        out.append(o)
    return out


def quote(code: str) -> dict:
    payload = cli_json(["snapshot", full(code)])
    rows = payload.get("snapshot_list") or payload.get("snapshot") or []
    return rows[0] if rows else {}


# ---------------------------------------------------------------- order actions


def cancel_working() -> int:
    canceled = 0
    try:
        orders = working_option_orders()
    except Exception as exc:  # noqa: BLE001
        # the order list itself can fail; closing orders still go out
        log("working_read_failed", {"error": str(exc)})
        return 0
    for o in orders:
        if cash_settled(o.get("symbol")):
            continue
        order_id = o.get("order_id")
        try:
            cli_json(["sim", "order", "cancel", str(order_id), "--account", ACCOUNT, "--market", MARKET])
            canceled += 1
            log("cancel", {"order": order_id, "symbol": o.get("symbol")})
        except Exception as exc:  # noqa: BLE001
            log("cancel_failed", {"order": order_id, "error": str(exc)})
    return canceled


def close_price(position: dict, attempt: int) -> float:
    """Marketable limit: cross the bid/ask, widening with each retry."""
    q = quote(position["symbol"])
    bid = num(q.get("bid_price"))
    ask = num(q.get("ask_price"))
    last = num(q.get("last_price")) or position["last"]
    step = 0.01 * max(0, attempt)
    if position["qty"] > 0:  # long: sell into the bid
        base = bid if bid > 0 else (last * 0.85 if last > 0 else 0.01)
        price = max(0.01, round(base - step, 2))
    else:  # short: buy at the ask
        base = ask if ask > 0 else (last * 1.15 if last > 0 else 0.01)
        price = round(base + step, 2)
    return price


def close_position(position: dict, attempt: int, text: str) -> str | None:
    qty = int(abs(position["qty"]))
    if qty <= 0:
        return None
    price = close_price(position, attempt)
    side = "SELL" if position["qty"] > 0 else "BUY"
    payload = cli_json(
        [
            "sim", "order", "place", str(qty),
            "--symbol", full(position["symbol"]),
            "--side", side,
            "--market", MARKET,
            "--account", ACCOUNT,
            "--type", "limit",
            "--price", f"{price:.2f}",
            "--session", "RTH",
            "--text", text,
        ]
    )
    data = payload.get("data") if isinstance(payload, dict) else None
    order_id = None
    for source in (data, payload):
        if isinstance(source, dict):
            order_id = source.get("order_id") or source.get("orderId") or order_id
    log(
        "close_order",
        {"symbol": position["symbol"], "side": side, "qty": qty, "price": price, "order": order_id, "attempt": attempt},
    )
    return str(order_id) if order_id else None


def summarise(positions: list[dict]) -> str:
    if not positions:
        return "flat"
    return ", ".join(f"{p['symbol']} {p['qty']:+.0f}" for p in positions)


# ---------------------------------------------------------------- main loop


def wait_until(target: dtime) -> None:
    while True:
        now = datetime.now(ET)
        if now.time() >= target:
            return
        if now.weekday() >= 5:
            return
        remaining = (datetime.combine(now.date(), target, ET) - now).total_seconds()
        time.sleep(max(1.0, min(30.0, remaining)))


def closer_active() -> list[str]:
    """Lock files held by an option agent that is closing its own legs right now."""
    now = time.time()
    fresh = []
    for path in sorted((BASE_DIR / "state").glob(LOCK_GLOB)):
        try:
            if now - path.stat().st_mtime <= LOCK_STALE_S:
                fresh.append(path.name)
        except OSError:
            continue
    return fresh


def safe_summary() -> dict | None:
    """A log line must never be the thing that kills the 15:50 backstop."""
    try:
        return summarise(option_positions())
    except Exception as exc:  # noqa: BLE001
        log("position_read_failed", {"error": str(exc)})
        return None


def wait_for_closers() -> None:
    """Two processes flattening the same legs would oversell them; let the agent go first."""
    active = closer_active()
    if not active:
        return
    log("closer_lock_seen", {"locks": active, "wait_s": LOCK_WAIT_S})
    deadline = time.time() + LOCK_WAIT_S
    while time.time() < deadline:
        active = closer_active()
        if not active:
            log("closer_lock_released", {"positions": safe_summary()})
            return
        time.sleep(min(1.0, max(0.1, deadline - time.time())))
    log("closer_lock_timeout", {"locks": closer_active(), "positions": safe_summary()})


def split_settling(positions: list[dict]) -> tuple[list[dict], list[dict]]:
    closing = [p for p in positions if not cash_settled(p["symbol"])]
    settling = [p for p in positions if cash_settled(p["symbol"])]
    return closing, settling


def flatten(execute: bool) -> int:
    if not execute:
        closing, settling = split_settling(option_positions())
        log("dry_run", {"open": summarise(closing), "detail": closing,
                        "cash_settled": summarise(settling)})
        if working_option_orders():
            log("dry_run_working_orders", {"count": len(working_option_orders())})
        return 0

    for attempt in range(PASSES):
        now = datetime.now(ET)
        if now.time() >= STOP:
            log("stop_clock", {"time": now.isoformat(timespec="seconds")})
            break
        try:
            closing, settling = split_settling(option_positions())
        except Exception as exc:  # noqa: BLE001
            # a broker read can fail mid-outage; the next pass retries it
            log("pass_read_failed", {"attempt": attempt, "error": str(exc)})
            time.sleep(POLL_S)
            continue
        if settling:
            log("cash_settled_left_alone", {"legs": summarise(settling),
                                            "detail": "SPXW settles at 16:00 ET; no assignment risk"})
        positions = closing
        if not positions:
            log("flat", {"attempt": attempt})
            return 0
        cancel_working()
        for position in positions:
            try:
                close_position(position, attempt, "GUARD12 FLATTEN")
            except Exception as exc:  # noqa: BLE001
                log("close_failed", {"symbol": position["symbol"], "error": str(exc)})
        time.sleep(POLL_S)

    try:
        closing, settling = split_settling(option_positions())
    except Exception as exc:  # noqa: BLE001
        log("final_read_failed", {"error": str(exc)})
        return 1
    if closing:
        log("NOT_FLAT", {"open": summarise(closing), "detail": closing})
        return 1
    if settling:
        log("flat_settling", {"cash_settled": summarise(settling),
                              "detail": "left for the 16:00 ET cash settlement"})
        return 0
    log("flat", {"attempt": PASSES})
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Guardrail 12 option flatten (account 5829806)")
    parser.add_argument("--execute", action="store_true", help="actually place closing orders")
    parser.add_argument("--now", action="store_true", help="flatten immediately instead of waiting for 15:50 ET")
    parser.add_argument("--status", action="store_true", help="print open option positions and exit")
    parser.add_argument("--at", default="", help="override flatten time HH:MM ET")
    parser.add_argument("--wait", action="store_true", help="wait for the flatten time first (default with --execute)")
    args = parser.parse_args()

    global FLATTEN
    if args.at:
        hour, minute = args.at.split(":")
        FLATTEN = dtime(int(hour), int(minute))

    now_et = datetime.now(ET)
    now_sgt = datetime.now(SGT)

    if args.status:
        positions = option_positions()
        print(f"now          {now_et:%Y-%m-%d %H:%M:%S} ET / {now_sgt:%H:%M:%S} SGT")
        print(f"flatten at   {FLATTEN:%H:%M} ET")
        print(f"option pos   {summarise(positions)}")
        for p in positions:
            note = "  cash-settled 16:00 ET — not flattened" if cash_settled(p["symbol"]) else ""
            print(f"  {p['symbol']:<24} qty {p['qty']:+.0f}  cost {p['cost']:.2f}  last {p['last']:.2f}{note}")
        try:
            working = working_option_orders()
        except Exception as exc:  # noqa: BLE001
            print(f"working      unavailable ({exc})")
            return 0
        for o in working:
            print(f"  working order {o.get('order_id')} {o.get('symbol')} {o.get('side')} {o.get('qty')}")
        return 0

    if args.execute and not args.now:
        log("armed", {"flatten_at": FLATTEN.isoformat(), "now": now_et.isoformat(timespec="seconds")})
        wait_until(FLATTEN)
        if datetime.now(ET).weekday() >= 5:
            log("weekend", {})
            return 0
        log("firing", {"time": datetime.now(ET).isoformat(timespec="seconds")})
        try:
            wait_for_closers()
        except Exception as exc:  # noqa: BLE001
            # waiting is an optimisation, flattening is the guardrail
            log("wait_error", {"error": str(exc)})

    return flatten(args.execute)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)

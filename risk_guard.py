#!/usr/bin/env python3
"""Portfolio drawdown guardrail for paper account 5829806.

Peak-to-trough drawdown is measured on total equity (including unrealized P&L)
against a persisted high-water mark seeded at the US$100,000 starting equity.

  drawdown >= 20%  -> PAUSE: no new entries, cancel working buy orders (latched)
  drawdown >= 40%  -> LIQUIDATE: cancel all working orders, sell every long
                      position, stop trading (latched)

Usage:
    python3 risk_guard.py                  # check only, never writes to the account
    python3 risk_guard.py --enforce        # apply pause/liquidation actions
    python3 risk_guard.py --json           # machine-readable
    python3 risk_guard.py --reset --reason "reviewed after recovery"

Exit codes: 0 = normal, 1 = data error, 3 = pause active, 4 = liquidation active
or required. `--check` reads and prints; only `--enforce` cancels or sells.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ACCOUNT_ID = "5829806"
MARKET = "US"
INITIAL_EQUITY = 100_000.0
PAUSE_DD = 0.20
LIQUIDATE_DD = 0.40

SGT = ZoneInfo("Asia/Singapore")
ET = ZoneInfo("America/New_York")

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"
STATE_PATH = STATE_DIR / "risk_state.json"
EVENTS_PATH = STATE_DIR / "risk_events.jsonl"

ACTIVE_STATUS = {1, 2, 3, 4}


def moomoo_bin() -> str:
    found = shutil.which("moomoo")
    if found:
        return found
    fallback = Path.home() / ".moomoo" / "bin" / "moomoo"
    if fallback.exists():
        return str(fallback)
    raise FileNotFoundError("moomoo CLI not found in PATH or ~/.moomoo/bin")


def cli_json(args: list[str]) -> dict:
    cmd = [moomoo_bin(), *args, "--format", "json", "--source", "skill"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return json.loads(proc.stdout or "{}")


def num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def pick(obj: dict, *names, default=None):
    for name in names:
        if isinstance(obj, dict) and name in obj:
            return obj[name]
    return default


def find_list(payload, *names) -> list:
    if isinstance(payload, list):
        return payload
    for name in names:
        value = pick(payload, name)
        if isinstance(value, list):
            return value
    return []


def default_state() -> dict:
    return {
        "account": ACCOUNT_ID,
        "peak_equity": INITIAL_EQUITY,
        "last_equity": INITIAL_EQUITY,
        "last_drawdown_pct": 0.0,
        "paused": False,
        "liquidated": False,
        "pause_reason": None,
        "liquidate_reason": None,
        "pause_at_sgt": None,
        "liquidate_at_sgt": None,
        "updated_at_sgt": None,
    }


def load_state() -> dict:
    state = default_state()
    try:
        raw = json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return state
    if isinstance(raw, dict):
        state.update({k: raw[k] for k in state if k in raw})
    return state


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_PATH)


def log_event(event: str, payload: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    record = {"ts_sgt": datetime.now(SGT).isoformat(timespec="seconds"), "event": event, **payload}
    with EVENTS_PATH.open("a") as handle:
        handle.write(json.dumps(record, default=str) + "\n")


def decide_level(peak: float, equity: float, state: dict) -> tuple[str, float]:
    dd = (peak - equity) / peak if peak > 0 else 0.0
    if state.get("liquidated") or dd >= LIQUIDATE_DD:
        return "LIQUIDATE", dd
    if state.get("paused") or dd >= PAUSE_DD:
        return "PAUSE", dd
    return "NORMAL", dd


def order_is_active(order: dict) -> bool:
    try:
        return int(pick(order, "status")) in ACTIVE_STATUS
    except (TypeError, ValueError):
        return False


def order_side(order: dict) -> str:
    side = pick(order, "side")
    if isinstance(side, str):
        return side.upper()
    return {1: "BUY", 2: "SELL"}.get(side, "UNKNOWN")


def order_qty(order: dict) -> float:
    return num(pick(order, "qty"))


def order_filled(order: dict) -> float:
    return num(pick(order, "cum_qty", "cumQty"))


def order_id(order: dict) -> str:
    return str(pick(order, "order_id", "orderId", default=""))


def trading_session(now_et: datetime) -> tuple[str, bool]:
    """Return (session label, whether sim orders can be placed now)."""
    if now_et.weekday() >= 5:
        return "closed (weekend)", False
    minutes = now_et.hour * 60 + now_et.minute
    if minutes < 4 * 60:
        return "overnight (no sim session)", False
    if minutes < 9 * 60 + 30:
        return "pre-market", True
    if minutes < 16 * 60:
        return "regular", True
    if minutes < 20 * 60:
        return "after-hours", True
    return "overnight (no sim session)", False


def load_positions() -> list[dict]:
    raw = find_list(cli_json(["sim", "position", "--account", ACCOUNT_ID, "--market", MARKET]), "positions")
    out = []
    for p in raw:
        qty = num(pick(p, "qty", "quantity"))
        if qty == 0:
            continue
        out.append({"symbol": pick(p, "symbol", "code", default="?"), "qty": qty})
    return out


def load_orders() -> list[dict]:
    return find_list(cli_json(["sim", "order", "list", "--account", ACCOUNT_ID, "--market", MARKET]), "orders")


def cancel_order(order: dict) -> dict:
    oid = order_id(order)
    if not oid:
        return {"order_id": None, "ok": False, "error": "missing order id"}
    try:
        cli_json(["sim", "order", "cancel", oid, "--account", ACCOUNT_ID, "--market", MARKET])
        return {"order_id": oid, "symbol": pick(order, "symbol"), "ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"order_id": oid, "symbol": pick(order, "symbol"), "ok": False, "error": str(exc)}


def snapshot_prices(symbols: list[str]) -> dict:
    if not symbols:
        return {}
    rows = find_list(cli_json(["snapshot", *symbols]), "snapshot", "snapshot_list")
    out = {}
    for row in rows:
        code = pick(row, "code")
        if code:
            out[code] = row
    return out


def sell_price(row: dict) -> float:
    bid = num(pick(row, "bid_price"))
    last = num(pick(row, "last_price"))
    if bid > 0:
        return round(bid, 2)
    if last > 0:
        return round(last * 0.995, 2)
    return 0.0


def liquidate(now_et: datetime, dry_run: bool) -> tuple[list[dict], list[dict], str]:
    """Cancel working orders and sell positions not already covered by working sells."""
    actions: list[dict] = []
    pending: list[dict] = []
    canceled_ids: set[str] = set()

    for order in load_orders():
        if order_is_active(order):
            if dry_run:
                actions.append({"action": "would_cancel", "order_id": order_id(order), "symbol": pick(order, "symbol")})
            else:
                result = cancel_order(order)
                if result.get("ok") and result.get("order_id"):
                    canceled_ids.add(str(result["order_id"]))
                actions.append({"action": "cancel", **result})

    positions = load_positions()
    if not positions:
        return actions, pending, "flat"

    if dry_run:
        for p in positions:
            actions.append({"action": "would_sell", "symbol": p["symbol"], "qty": p["qty"]})
        return actions, pending, "dry-run"

    session, can_trade = trading_session(now_et)
    if not can_trade:
        for p in positions:
            pending.append({"symbol": p["symbol"], "qty": p["qty"], "waiting_for": "04:00-20:00 ET window"})
        return actions, pending, f"market {session}"

    coverage: dict[str, float] = {}
    for order in load_orders():
        if order_is_active(order) and order_side(order) == "SELL" and order_id(order) not in canceled_ids:
            remaining = max(order_qty(order) - order_filled(order), 0.0)
            symbol = str(pick(order, "symbol", default=""))
            coverage[symbol] = coverage.get(symbol, 0.0) + remaining

    prices = snapshot_prices([p["symbol"] for p in positions])
    session_flag = "RTH" if session == "regular" else "EXTENDED"

    for p in positions:
        symbol = p["symbol"]
        qty = p["qty"]
        if qty < 0:
            pending.append({"symbol": symbol, "qty": qty, "reason": "short position; not covered by long-only liquidation"})
            continue
        open_sell = coverage.get(symbol, 0.0)
        remaining = int(math.floor(qty - open_sell))
        if remaining <= 0:
            continue
        price = sell_price(prices.get(symbol, {}))
        if price <= 0:
            pending.append({"symbol": symbol, "qty": remaining, "reason": "no bid or last price"})
            continue
        try:
            result = cli_json(
                [
                    "sim", "order", "sell", symbol, str(remaining),
                    "--account", ACCOUNT_ID, "--market", MARKET,
                    "--type", "limit", "--price", f"{price:.2f}",
                    "--session", session_flag,
                    "--text", "DRAWDOWN LIQUIDATION",
                ]
            )
            actions.append(
                {
                    "action": "sell",
                    "symbol": symbol,
                    "qty": remaining,
                    "limit": price,
                    "session": session_flag,
                    "order_id": pick(result, "order_id", "orderId"),
                }
            )
        except Exception as exc:  # noqa: BLE001
            pending.append({"symbol": symbol, "qty": remaining, "reason": str(exc)})

    return actions, pending, "submitted"


def main() -> int:
    parser = argparse.ArgumentParser(description="Drawdown guardrail for account 5829806")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="read-only evaluation (default)")
    mode.add_argument("--enforce", action="store_true", help="apply pause or liquidation actions")
    mode.add_argument("--reset", action="store_true", help="clear pause/liquidation latches after review")
    parser.add_argument("--reason", help="required with --reset")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.reset and not args.reason:
        print("reset refused: --reason is required", file=sys.stderr)
        return 1

    now_sgt = datetime.now(SGT)
    now_et = now_sgt.astimezone(ET)
    session, can_trade = trading_session(now_et)

    try:
        funds = cli_json(["sim", "account", "funds", "--account", ACCOUNT_ID])
    except Exception as exc:  # noqa: BLE001
        print(f"risk_guard error: {exc}", file=sys.stderr)
        return 1

    equity = num(pick(funds, "total_asset", "totalAsset"))
    if equity <= 0:
        print("risk_guard error: equity unavailable or zero; refusing to act", file=sys.stderr)
        return 1
    state = load_state()

    if args.reset:
        prior = {k: state.get(k) for k in ("paused", "liquidated", "last_drawdown_pct")}
        state.update(
            {
                "paused": False,
                "liquidated": False,
                "pause_reason": None,
                "liquidate_reason": None,
                "updated_at_sgt": now_sgt.isoformat(timespec="seconds"),
            }
        )
        save_state(state)
        log_event("reset", {"reason": args.reason, "prior": prior, "equity": equity})
        print(f"latches cleared: paused=False liquidated=False (equity {equity:,.2f}, reason: {args.reason})")
        return 0

    peak = max(num(state.get("peak_equity"), INITIAL_EQUITY), INITIAL_EQUITY, equity)
    level, dd = decide_level(peak, equity, state)
    actions: list[dict] = []
    pending: list[dict] = []
    positions = []
    orders = []

    if args.enforce:
        state["peak_equity"] = peak
        state["last_equity"] = equity
        state["last_drawdown_pct"] = round(dd, 6)
        state["updated_at_sgt"] = now_sgt.isoformat(timespec="seconds")

        if level == "LIQUIDATE":
            if not state.get("liquidated"):
                state["liquidated"] = True
                state["paused"] = True
                state["liquidate_reason"] = f"drawdown {dd:.2%} >= 40% (peak {peak:,.2f}, equity {equity:,.2f})"
                state["pause_reason"] = state["liquidate_reason"]
                state["liquidate_at_sgt"] = now_sgt.isoformat(timespec="seconds")
                log_event("liquidate_trigger", {"equity": equity, "peak": peak, "drawdown": dd, "reason": state["liquidate_reason"]})
            save_state(state)
            actions, pending, outcome = liquidate(now_et, dry_run=False)
            log_event("liquidate_actions", {"outcome": outcome, "actions": actions, "pending": pending})

        elif level == "PAUSE":
            if not state.get("paused"):
                state["paused"] = True
                state["pause_reason"] = f"drawdown {dd:.2%} >= 20% (peak {peak:,.2f}, equity {equity:,.2f})"
                state["pause_at_sgt"] = now_sgt.isoformat(timespec="seconds")
                log_event("pause_trigger", {"equity": equity, "peak": peak, "drawdown": dd, "reason": state["pause_reason"]})
            save_state(state)
            if not can_trade:
                pending.append({"action": "cancel_buys", "waiting_for": "04:00-20:00 ET window"})
            else:
                for order in load_orders():
                    if order_is_active(order) and order_side(order) == "BUY":
                        actions.append({"action": "cancel_buy", **cancel_order(order)})
                log_event("pause_actions", {"actions": actions})
        else:
            save_state(state)

        positions = load_positions()
        orders = load_orders()
    else:
        positions = load_positions()

    report = {
        "account": ACCOUNT_ID,
        "checked_at_sgt": now_sgt.isoformat(timespec="seconds"),
        "et_time": now_et.isoformat(timespec="seconds"),
        "session": session,
        "can_place_orders_now": can_trade,
        "mode": "enforce" if args.enforce else "check",
        "equity": equity,
        "peak_equity": peak,
        "drawdown_pct": round(dd, 6),
        "level": level,
        "thresholds": {"pause": PAUSE_DD, "liquidate": LIQUIDATE_DD},
        "state": {k: state.get(k) for k in ("paused", "liquidated", "pause_reason", "liquidate_reason", "updated_at_sgt")},
        "positions": positions,
        "active_orders": [o for o in orders if order_is_active(o)],
        "actions": actions,
        "pending": pending,
    }

    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(f"RISK GUARD {report['checked_at_sgt']} SGT / {now_et.strftime('%H:%M')} ET — {session}")
        print(f"Equity {equity:,.2f} | peak {peak:,.2f} | drawdown {dd:.2%}")
        print(f"Level: {level} (pause {PAUSE_DD:.0%} / liquidate {LIQUIDATE_DD:.0%})")
        print(f"Latches: paused={state.get('paused')} liquidated={state.get('liquidated')}")
        if state.get("pause_reason"):
            print(f"  pause: {state['pause_reason']}")
        if state.get("liquidate_reason"):
            print(f"  liquidation: {state['liquidate_reason']}")
        for a in actions:
            print(f"  action: {a}")
        for p in pending:
            print(f"  pending: {p}")
        if args.enforce:
            print("ENFORCED")

    return {"NORMAL": 0, "PAUSE": 3, "LIQUIDATE": 4}[level]


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Shared view of the option book on 5829806: which leg belongs to which agent.

Four agents now trade SPY/QQQ 0DTE strategies on the same account, so the
old rule "enter only if the whole option book is mine" would make them block each
other forever. This module replaces it with attribution: a leg is tradeable
alongside if some live state file claims it, and the short pool stays a single
account-wide number.

    from option_book import entry_guards, owners, option_positions
    ok, why = entry_guards("dairy", contracts=1)

    python3 option_book.py      # read-only: legs, owners, pool, unclaimed
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ACCOUNT = "5829806"
MARKET = "US_OPTION"
MAX_SHORT_CONTRACTS = 5         # platform cap on short option contracts, account-wide

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"
DROPDROP_STATE = STATE_DIR / "dropdrop_state.json"
DAIRY_ROOT = STATE_DIR / "dairy"
OTSPREAD_ROOT = STATE_DIR / "otspread"
FLIPFLOP_STATE = STATE_DIR / "flipflop_state.json"   # SPX-signal / SPY-strangle playbook

ET = ZoneInfo("America/New_York")

# Order text prefixes, so a working option order can be attributed even before it fills.
OWNER_TAGS = {
    "DROPDROP": "dropdrop",
    "DAIRY": "dairy",
    "OTBEARSPY": "otbearspy",
    "OTBULLSPY": "otbullspy",
    "OTBEARQQQ": "otbearqqq",
    "OTBULLQQQ": "otbullqqq",
    "FLIPFLOP": "flipflop",
}
LIVE_STATUSES = ("open", "long_only", "simulated_open")


def today_et(clock: datetime | None = None) -> str:
    return (clock or datetime.now(ET)).strftime("%Y-%m-%d")


def moomoo_bin() -> str:
    found = shutil.which("moomoo")
    if found:
        return found
    fallback = Path.home() / ".moomoo" / "bin" / "moomoo"
    if fallback.exists():
        return str(fallback)
    raise FileNotFoundError("moomoo CLI not found in PATH or ~/.moomoo/bin")


def cli_json(args: list[str], timeout: int = 60) -> dict:
    cmd = [moomoo_bin(), *args, "--format", "json", "--source", "skill"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return json.loads(proc.stdout or "{}")


def find_list(payload, *names) -> list:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for name in names:
        value = payload.get(name)
        if isinstance(value, list):
            return value
    return []


def bare(symbol) -> str:
    return str(symbol or "").split(".")[-1].upper()


def full(symbol) -> str:
    code = str(symbol or "").upper()
    return code if "." in code else f"US.{code}"


def num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ account


OPTION_CODE = re.compile(r"^[A-Z]{1,6}\d{6}[CP]\d{6,8}$")


def option_positions() -> list[dict]:
    """Open option legs only.

    `sim position --market US_OPTION` is not reliable: on 2026-11-20 it returned
    the SQQQ equity position, which would make every option agent refuse entry
    with "option legs no agent claims". The code shape is the filter that holds
    (SPY261120C720000, SPXW261120C7145000).
    """
    rows = find_list(cli_json(["sim", "position", "--account", ACCOUNT, "--market", MARKET]), "positions")
    out = []
    for p in rows or []:
        qty = num(p.get("qty"))
        if abs(qty) < 1e-9:
            continue
        code = bare(p.get("symbol"))
        if not OPTION_CODE.match(code):
            continue
        out.append({"symbol": code, "qty": qty,
                    "cost": num(p.get("cost_price")), "last": num(p.get("cur_price"))})
    return out


def short_contracts_held() -> float:
    return sum(-p["qty"] for p in option_positions() if p["qty"] < 0)


DAILY_LOSS_PCT = 0.15           # guardrail 4, owner 2026-11-20: was 5%
DAY_START_PATH = STATE_DIR / "option_day_start.json"


def equity() -> float:
    payload = cli_json(["sim", "account", "funds", "--account", ACCOUNT])
    for key in ("total_asset", "total_assets", "net_assets", "balance"):
        value = num(payload.get(key) if isinstance(payload, dict) else None)
        if value > 0:
            return value
    for key in ("total_asset", "total_assets", "net_assets", "balance"):
        rows = find_list(payload, "funds", "account_funds", "data")
        for row in rows or []:
            value = num(row.get(key)) if isinstance(row, dict) else 0.0
            if value > 0:
                return value
    return 0.0


def day_loss_blocked(clock: datetime | None = None) -> tuple[bool, str]:
    """Guardrail 4 for the option agents: no new spread once the day is 15% down.

    The day's starting equity is the first reading this module stores for the ET
    date. Three processes may race to seed it; the values are seconds apart, and
    the stock runners seed from their own first poll in the same way. A failed
    funds read never blocks an entry and never seeds a bogus start.
    """
    eq = equity()
    if eq <= 0:
        return False, ""
    day = today_et(clock)
    rec = read_json(DAY_START_PATH)
    start = num(rec.get("equity"))
    if rec.get("date") != day or start <= 0:
        rec = {"date": day, "equity": eq,
               "seeded_at": (clock or datetime.now(ET)).isoformat(timespec="seconds")}
        try:
            DAY_START_PATH.parent.mkdir(parents=True, exist_ok=True)
            DAY_START_PATH.write_text(json.dumps(rec, indent=1))
        except OSError:
            return False, ""
        return False, ""
    if eq <= start * (1 - DAILY_LOSS_PCT):
        return True, (f"daily loss stop: equity {eq:,.2f} vs day start {start:,.2f} "
                      f"(at or below -{DAILY_LOSS_PCT:.0%})")
    return False, ""


def working_option_orders() -> list[dict]:
    """Live option orders only — the same `--market` filter problem as positions.

    On 2026-11-20 a working SQQQ equity order ("BEARISH EXIT") was reported here
    and refused every option entry as an order with an unknown owner.
    """
    rows = find_list(cli_json(["sim", "order", "list", "--account", ACCOUNT, "--market", MARKET]), "orders")
    live = []
    for o in rows or []:
        status = int(num(o.get("status"), -1))
        cum, qty = num(o.get("cum_qty")), num(o.get("qty"))
        if qty > 0 and cum >= qty:
            continue
        if status in (1, 2, 3) and OPTION_CODE.match(bare(o.get("symbol"))):
            live.append(o)
    return live


# ------------------------------------------------------------------ attribution


def _claim(claims: dict, owner: str, codes) -> None:
    for code in codes:
        if code:
            claims[bare(code)] = owner


def owners(today: str | None = None) -> dict[str, str]:
    """Map option code -> owning agent, from state that says the leg is live today."""
    day = today or today_et()
    claims: dict[str, str] = {}

    # DropDrop trades SPXW (cash-settled), still on this account and still inside
    # the 5-short pool: its credit vertical's short counts like any other.
    state = read_json(DROPDROP_STATE)
    trade = state.get("trade") or {}
    if state.get("date_et") == day and str(trade.get("status", "")).startswith("open"):
        _claim(claims, "dropdrop", (trade.get("short"), trade.get("long")))

    for path in sorted(DAIRY_ROOT.glob(f"{day}/v*.json")):
        v = read_json(path)
        if v.get("date_et") == day and v.get("status") in LIVE_STATUSES:
            _claim(claims, "dairy", (v.get("short_code"), v.get("long_code")))

    for path in sorted(OTSPREAD_ROOT.glob(f"{day}/*.json")):
        v = read_json(path)
        if v.get("date_et") == day and v.get("status") in LIVE_STATUSES:
            _claim(claims, str(v.get("playbook") or path.stem), (v.get("short_code"), v.get("long_code")))

    # Flipflop holds a SPY strangle (two longs, no short), so it never touches the
    # short pool; it only needs its legs claimed so they cannot orphan the book.
    ff = read_json(FLIPFLOP_STATE)
    ff_trade = ff.get("trade") or {}
    if ff.get("date_et") == day and ff_trade.get("status") in LIVE_STATUSES:
        _claim(claims, "flipflop", (ff_trade.get("put"), ff_trade.get("call")))

    return claims


def order_owner(order: dict) -> str | None:
    text = str(order.get("text") or "").strip().upper()
    for tag, owner in OWNER_TAGS.items():
        if text.startswith(tag):
            return owner
    return None


def unclaimed_legs(today: str | None = None) -> list[str]:
    claimed = owners(today)
    return [p["symbol"] for p in option_positions() if p["symbol"] not in claimed]


def stray_orders(today: str | None = None) -> list[dict]:
    out = []
    for o in working_option_orders():
        if order_owner(o) is None:
            out.append({"symbol": bare(o.get("symbol")), "text": o.get("text"), "order": o.get("order_id")})
    return out


def entry_guards(owner: str, contracts: int, orders_today: int = 0, max_orders_day: int | None = None,
                 orders_needed: int = 3, today: str | None = None) -> tuple[bool, str]:
    """May <owner> add a <contracts>-contract short vertical right now?

    Refuses when the pool is short, when any leg is claimed by nobody (an orphan
    is a bug, not a co-tenant), or when an option order is working with a text
    tag that belongs to no known agent.
    """
    if contracts <= 0:
        return False, "contracts must be positive"
    if max_orders_day is not None and orders_today + orders_needed > max_orders_day:
        return False, f"daily order budget {max_orders_day} would be exceeded"
    held = short_contracts_held()
    if held + contracts > MAX_SHORT_CONTRACTS:
        return False, f"short contract pool {held:.0f}+{contracts} > {MAX_SHORT_CONTRACTS}"
    orphans = unclaimed_legs(today)
    if orphans:
        return False, f"option legs no agent claims: {orphans}"
    strays = stray_orders(today)
    if strays:
        return False, f"option orders with an unknown owner: {strays}"
    return True, ""


def describe(today: str | None = None) -> dict:
    day = today or today_et()
    claimed = owners(day)
    positions = option_positions()
    return {
        "date_et": day,
        "positions": positions,
        "shorts": short_contracts_held(),
        "pool": MAX_SHORT_CONTRACTS,
        "owners": claimed,
        "unclaimed": [p["symbol"] for p in positions if p["symbol"] not in claimed],
        "working_orders": [{"symbol": bare(o.get("symbol")), "text": o.get("text"),
                            "owner": order_owner(o)} for o in working_option_orders()],
    }


def main() -> int:
    print(json.dumps(describe(), indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

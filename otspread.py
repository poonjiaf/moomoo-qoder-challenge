#!/usr/bin/env python3
"""otspread: the four 0DTE open-rejection credit spreads on account 5829806.

One process owns four playbooks that were previously manual checklists:

    otbearspy  SPY  13:30-14:30 ET  short call at the rejected 12:00-13:30 high
    otbullspy  SPY  13:30-14:30 ET  short put  at the rejected 12:00-13:30 low
    otbearqqq  QQQ  13:30-14:30 ET  same call spread on QQQ's $1 grid
    otbullqqq  QQQ  13:30-14:30 ET  same put spread on QQQ's $1 grid

Bear and bull on the same underlying are mutually exclusive by construction: a
session cannot sit more than 10 SPX points ($1.00 on QQQ) below the open and
more than 10 points above it at the same time. SPY and QQQ can both fire, and
either can fire beside DropDrop and Dairy, but every spread draws on the same
five-short-contract pool, so whoever asks when the pool is full is refused.

    python3 otspread.py --check     # read-only: bars, signal, the spread it would sell
    python3 otspread.py             # dry-run: log every decision, place nothing
    python3 otspread.py --execute   # paper orders on 5829806

Each playbook keeps its own state under state/otspread/<date>/, so a restart
cannot enter the same playbook twice and a dry-run never counts as traded.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import option_book  # noqa: E402  (shared option book: legs, owners, short pool)

ACCOUNT = "5829806"
MARKET = "US_OPTION"

CONTRACTS = 5                   # the owner's full size for every playbook
MIN_CREDIT = 0.50               # strategy rule: at least 0.50 per spread
RISK_TARGET = 4000.0            # widest wing that stays at or under this
RISK_CEILING_PCT = 0.05         # guardrail 2: 5% of equity per position
MAX_ORDERS_DAY = 24             # 4 playbooks x 6 orders; keeps the account under 200
BAR_COUNT = 370                 # 1-minute bars, enough to reach 09:30 from 14:30
REF_START = dtime(12, 0)
REF_END = dtime(13, 30)
ENTRY_START = dtime(13, 30)
ENTRY_END = dtime(14, 30)
RTH_OPEN = dtime(9, 30)
RTH_CLOSE = dtime(16, 0)
PREMARKET_WAIT_FROM = dtime(3, 0)   # a 03:58 launch waits for the bell instead of exiting
HARD_EXIT = dtime(15, 50)
HARD_EXIT_BUDGET_S = 40
LOCK_ARM_AT = dtime(15, 49, 40)  # take the close lock before the guard checks for one
CLOSE_WAIT_S = 3               # pause between close passes while a leg is not free
SHORT_FILL_S = 60
LONG_FILL_S = 20
RETRY_SIGNAL_S = 30            # re-read the signal this often while it is not firing
RETRY_GUARD_S = 60             # a full pool or an unowned leg is re-tested this often
RETRY_QUOTE_S = 30             # a failed bar or spot read backs off this long
TICK_S = 15
ABORT_AT = dtime(16, 0)
CLOSE_PASSES = 8

PLAYBOOKS = [
    {
        "id": "otbearspy", "label": "OTBearSPY", "underlying": "US.SPY", "side": "call",
        "break": 1.00,                       # 10 SPX points = $1.00 of SPY
        "widths": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
    },
    {
        "id": "otbullspy", "label": "OTBullSPY", "underlying": "US.SPY", "side": "put",
        "break": 1.00,
        "widths": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
    },
    {
        "id": "otbearqqq", "label": "OTBearQQQ", "underlying": "US.QQQ", "side": "call",
        "break": 1.00,                       # $1.00 on QQQ's $1 strike grid
        "widths": [4, 5, 6, 7, 8, 9, 10, 11, 12],
    },
    {
        "id": "otbullqqq", "label": "OTBullQQQ", "underlying": "US.QQQ", "side": "put",
        "break": 1.00,
        "widths": [4, 5, 6, 7, 8, 9, 10, 11, 12],
    },
]

ET = ZoneInfo("America/New_York")
SGT = ZoneInfo("Asia/Singapore")

BASE_DIR = Path(__file__).resolve().parent
EVENTS_PATH = BASE_DIR / "state" / "otspread_events.jsonl"
STATE_ROOT = BASE_DIR / "state" / "otspread"
LOCK_PATH = BASE_DIR / "state" / "option_close_otspread.lock"
RISK_STATE_PATH = BASE_DIR / "state" / "risk_guard_state.json"

ORDERS_TODAY = 0


# ------------------------------------------------------------------ plumbing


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


def num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def pick(obj: dict, *names, default=None):
    for name in names:
        if isinstance(obj, dict) and obj.get(name) not in (None, ""):
            return obj.get(name)
    return default


def find_list(payload, *names) -> list:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for name in names:
        value = payload.get(name)
        if isinstance(value, list):
            return value
    for value in payload.values():
        if isinstance(value, dict):
            found = find_list(value, *names)
            if found:
                return found
    return []


def bare(symbol) -> str:
    return str(symbol or "").split(".")[-1].upper()


def full(symbol) -> str:
    code = str(symbol or "").upper()
    return code if "." in code else f"US.{code}"


def ceil_cent(value: float) -> float:
    return math.ceil(round(value, 6) * 100) / 100


def in_rth(now_et: datetime | None = None) -> bool:
    now = now_et or datetime.now(ET)
    return now.weekday() < 5 and RTH_OPEN <= now.time() < RTH_CLOSE


def premarket_target(now_et: datetime) -> datetime | None:
    """A 03:00–09:30 weekday start waits for the bell; any other start outside RTH exits."""
    if now_et.weekday() < 5 and PREMARKET_WAIT_FROM <= now_et.time() < RTH_OPEN:
        return datetime.combine(now_et.date(), RTH_OPEN, ET)
    return None


def log(event: str, payload: dict) -> None:
    row = {
        "ts_et": datetime.now(ET).isoformat(timespec="seconds"),
        "ts_sgt": datetime.now(SGT).isoformat(timespec="seconds"),
        "event": event,
        **payload,
    }
    print(json.dumps(row, ensure_ascii=False, default=str), flush=True)
    try:
        EVENTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with EVENTS_PATH.open("a") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


def write_json(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=1, default=str))
        tmp.replace(path)
    except OSError as exc:
        log("state_write_failed", {"path": str(path), "error": str(exc)})


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def set_lock(active: bool) -> None:
    """Tell flatten_options.py this process is closing its own legs at 15:50."""
    try:
        if active:
            LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
            LOCK_PATH.write_text(json.dumps({"owner": "otspread", "ts": time.time()}))
        elif LOCK_PATH.exists():
            LOCK_PATH.unlink()
    except OSError as exc:
        log("lock_write_failed", {"error": str(exc)})


# ------------------------------------------------------------------ state


def day_dir(today: str) -> Path:
    return STATE_ROOT / today


def fresh_state(today: str, book: dict) -> dict:
    return {
        "date_et": today,
        "playbook": book["id"],
        "label": book["label"],
        "underlying": book["underlying"],
        "side": book["side"],
        "mode": None,
        "status": "none",
        "retry_after": 0,
        "signal": None,
        "decision": None,
        "short_code": None,
        "long_code": None,
        "short_strike": None,
        "long_strike": None,
        "width": None,
        "contracts": CONTRACTS,
        "short_order": None,
        "long_order": None,
        "short_fill": None,
        "long_fill": None,
        "credit": None,
        "entered_at": None,
        "closed_at": None,
        "exit_reason": None,
        "detail": None,
    }


def load_state(today: str, book: dict, mode: str) -> dict:
    state = read_json(day_dir(today) / f"{book['id']}.json")
    if state.get("date_et") != today:
        return fresh_state(today, book)
    if state.get("mode") == "dry_run" and mode == "execute" and state.get("status") not in ("open", "long_only"):
        log("state_reset_dry_run", {"playbook": book["id"], "was": state.get("status")})
        return fresh_state(today, book)
    base = fresh_state(today, book)
    base.update(state)
    return base


def save_state(state: dict, mode: str) -> None:
    state["mode"] = mode
    state["orders_today"] = ORDERS_TODAY
    write_json(day_dir(state["date_et"]) / f"{state['playbook']}.json", state)


# ------------------------------------------------------------------ market data


def bars_today(underlying: str, today: str) -> list[dict]:
    """1-minute bars for the current session, oldest first."""
    rows = find_list(cli_json(["kline", underlying, "--ktype", "1", "-n", str(BAR_COUNT)]), "kline_list")
    out = []
    for row in rows:
        ts = num(pick(row, "time_key"))
        if ts <= 0:
            continue
        when = datetime.fromtimestamp(ts / 1000, ET)
        if when.strftime("%Y-%m-%d") != today:
            continue
        out.append({
            "time": when.time(),
            "open": num(pick(row, "open_price")),
            "high": num(pick(row, "high_price")),
            "low": num(pick(row, "low_price")),
            "close": num(pick(row, "close_price")),
        })
    out.sort(key=lambda b: b["time"])
    return out


_REF_CACHE: dict[tuple[str, str], dict] = {}
_SPOT_CACHE: dict[str, tuple[float, float]] = {}
SPOT_TTL_S = 5


def references(underlying: str, today: str, now_et: datetime) -> dict:
    """References are fixed once the window closes, so they are read once per session."""
    key = (underlying, today)
    cached = _REF_CACHE.get(key)
    if cached is not None and now_et.time() >= ENTRY_START:
        return cached
    refs = build_references(underlying, today, now_et)
    if "error" not in refs:
        _REF_CACHE[key] = refs
    return refs


def build_references(underlying: str, today: str, now_et: datetime) -> dict:
    """09:30 open plus the high and low of the 12:00-13:30 reference window."""
    bars = bars_today(underlying, today)
    if not bars:
        return {"error": "no 1-minute bars for today"}
    first = bars[0]
    if not (dtime(9, 30) <= first["time"] <= dtime(9, 35)):
        return {"error": f"session open bar missing (first bar {first['time']:%H:%M})"}
    window = [b for b in bars if REF_START <= b["time"] < REF_END]
    if now_et.time() < REF_END and len(window) < 80:
        return {"error": f"reference window incomplete ({len(window)} bars)"}
    if len(window) < 60:
        return {"error": f"reference window too thin ({len(window)} bars)"}
    return {
        "open": round(first["open"], 4),
        "ref_high": round(max(b["high"] for b in window), 4),
        "ref_low": round(min(b["low"] for b in window), 4),
        "ref_bars": len(window),
        "last_bar": f"{bars[-1]['time']:%H:%M}",
    }


def spot(underlying: str) -> float:
    now = time.time()
    hit = _SPOT_CACHE.get(underlying)
    if hit and now - hit[0] <= SPOT_TTL_S:
        return hit[1]
    rows = find_list(cli_json(["snapshot", underlying]), "snapshot_list", "snapshot")
    if not rows:
        return 0.0
    row = rows[0]
    last = num(pick(row, "last_price"))
    if last > 0:
        price = last
    else:
        bid, ask = num(pick(row, "bid_price")), num(pick(row, "ask_price"))
        price = (bid + ask) / 2 if bid > 0 and ask > 0 else 0.0
    if price > 0:
        _SPOT_CACHE[underlying] = (now, price)
    return price


def chain_map(underlying: str, today: str) -> dict[float, dict]:
    payload = cli_json(["option", "chain", underlying, "--start", today, "--end", today])
    out: dict[float, dict] = {}
    for row in find_list(payload, "option_chain", "option_chain_list"):
        strike = num(pick(row, "strike_price"))
        kind = str(pick(row, "option_type", default="")).upper()
        code = str(pick(row, "code") or "")
        if strike > 0 and kind in {"CALL", "PUT"} and code:
            out.setdefault(strike, {})[kind] = code
    return out


def quote_map(codes: list[str]) -> dict[str, dict]:
    if not codes:
        return {}
    rows = find_list(cli_json(["snapshot", *[full(c) for c in codes]]), "snapshot_list", "snapshot")
    return {str(pick(r, "code")): r for r in rows if pick(r, "code")}


def two_sided(row: dict) -> bool:
    return num(pick(row, "bid_price")) > 0 and num(pick(row, "ask_price")) > 0


def mid_of(row: dict) -> float:
    bid, ask = num(pick(row, "bid_price")), num(pick(row, "ask_price"))
    if bid > 0 and ask > 0:
        return (bid + ask) / 2
    return num(pick(row, "last_price"))


def fresh(row: dict, today: str, now_et: datetime, max_age_s: int = 180) -> bool:
    if str(pick(row, "data_date")) != today:
        return False
    update = num(pick(row, "update_time"))
    if update <= 0:
        return False
    return (now_et.timestamp() * 1000 - update) / 1000 <= max_age_s


def equity() -> float:
    try:
        payload = cli_json(["sim", "account", "funds", "--account", ACCOUNT])
    except Exception:  # noqa: BLE001
        return 0.0
    for key in ("total_asset", "total_assets", "net_assets", "balance"):
        value = num(pick(payload, key))
        if value > 0:
            return value
    return 0.0


# ------------------------------------------------------------------ signal


def signal_for(book: dict, refs: dict, spot_px: float) -> dict:
    """Bear: spot below the open and below the rejected high. Bull: the mirror."""
    open_px, high, low = refs["open"], refs["ref_high"], refs["ref_low"]
    if book["side"] == "call":
        below = round(open_px - spot_px, 4)
        ok = spot_px < open_px - book["break"] and spot_px < high
        return {
            "side": "call", "ok": ok, "spot": spot_px, "open": open_px,
            "reference": high, "below_open": below, "vs_reference": round(high - spot_px, 4),
            "why": "" if ok else (
                f"spot is only {below:.2f} below the open (needs > {book['break']:.2f})"
                if spot_px >= open_px - book["break"]
                else f"spot {spot_px:.2f} is above the rejected high {high:.2f}"
            ),
        }
    above = round(spot_px - open_px, 4)
    ok = spot_px > open_px + book["break"] and spot_px > low
    return {
        "side": "put", "ok": ok, "spot": spot_px, "open": open_px,
        "reference": low, "above_open": above, "vs_reference": round(spot_px - low, 4),
        "why": "" if ok else (
            f"spot is only {above:.2f} above the open (needs > {book['break']:.2f})"
            if spot_px <= open_px + book["break"]
            else f"spot {spot_px:.2f} is below the rejected low {low:.2f}"
        ),
    }


def nearest_strike(chain: dict[float, dict], target: float, kind: str, up: bool) -> float | None:
    """The strike the rule names, or the nearest listed one on the safe side."""
    if target in chain and kind in chain[target]:
        return target
    ranked = sorted(s for s, legs in chain.items() if kind in legs)
    if not ranked:
        return None
    if up:
        candidates = [s for s in ranked if s >= target - 1e-9] or ranked[-1:]
        best = candidates[0]
    else:
        candidates = [s for s in ranked if s <= target + 1e-9] or ranked[:1]
        best = candidates[-1]
    return best if abs(best - target) <= 5.0 else None


def select_spread(book: dict, sig: dict, chain: dict[float, dict], today: str,
                  now_et: datetime, cap: float) -> dict:
    """Widest vertical at or under the risk target whose credit is at least 0.50."""
    kind = "CALL" if book["side"] == "call" else "PUT"
    short_strike = nearest_strike(chain, round(sig["reference"]), kind, up=book["side"] == "call")
    if short_strike is None:
        return {"error": f"no listed strike near the reference {sig['reference']:.2f}"}
    short_code = chain[short_strike][kind]

    legs: list[tuple[float, str, float, str]] = []
    for width in book["widths"]:
        long_strike = short_strike + width if book["side"] == "call" else short_strike - width
        if long_strike in chain and kind in chain[long_strike]:
            legs.append((width, short_code, long_strike, chain[long_strike][kind]))
    if not legs:
        return {"error": "no wing listed for this strike"}

    quotes = quote_map([short_code, *[l[3] for l in legs]])
    considered, skipped = [], 0
    best = None
    for width, s_code, l_strike, l_code in legs:
        sq, lq = quotes.get(full(s_code)), quotes.get(full(l_code))
        if not sq or not lq or not (two_sided(sq) and two_sided(lq)):
            skipped += 1
            continue
        if not (fresh(sq, today, now_et) and fresh(lq, today, now_et)):
            skipped += 1
            continue
        credit = round(mid_of(sq) - mid_of(lq), 4)
        risk = round((width - credit) * 100 * CONTRACTS, 2)
        considered.append({"width": width, "long_strike": l_strike, "credit": credit, "risk": risk})
        if credit < MIN_CREDIT - 1e-9 or risk <= 0 or risk > cap:
            continue
        if best is None or risk > best["risk"] + 1e-9:
            best = {
                "width": width,
                "risk": risk,
                "short_code": full(s_code),
                "long_code": full(l_code),
                "short_strike": short_strike,
                "long_strike": l_strike,
                "short_mid": round(mid_of(sq), 4),
                "short_bid": num(pick(sq, "bid_price")),
                "short_ask": num(pick(sq, "ask_price")),
                "long_mid": round(mid_of(lq), 4),
                "long_ask": num(pick(lq, "ask_price")),
                "long_bid": num(pick(lq, "bid_price")),
                "credit_mid": credit,
            }
    if best is None:
        return {"error": f"no wing at or under ${cap:,.0f} with credit >= {MIN_CREDIT:.2f}",
                "considered": considered, "skipped": skipped}
    return {"best": best, "considered": considered, "skipped": skipped}


# ------------------------------------------------------------------ orders


def order_status(order_id) -> dict:
    for args in (
        ["sim", "order", "list", "--account", ACCOUNT, "--market", MARKET],
        ["sim", "order", "history", "--account", ACCOUNT, "--market", MARKET, "--page-size", "20"],
    ):
        try:
            rows = find_list(cli_json(args), "orders")
        except Exception:  # noqa: BLE001
            continue
        for o in rows:
            if str(pick(o, "order_id")) == str(order_id):
                return {
                    "status": int(num(pick(o, "status"), -1)),
                    "qty": num(pick(o, "qty")),
                    "cum": num(pick(o, "cum_qty")),
                    "avg": num(pick(o, "avg_fill_price")),
                }
    return {"status": -1, "qty": 0.0, "cum": 0.0, "avg": 0.0}


def is_filled(st: dict) -> bool:
    return st["qty"] > 0 and st["cum"] >= st["qty"]


def wait_fill(order_id, timeout_s: int) -> dict:
    deadline = time.time() + timeout_s
    st = order_status(order_id)
    while time.time() < deadline and not is_filled(st) and st["status"] != 5:
        time.sleep(2.0)
        st = order_status(order_id)
    return st


def place(side: str, qty: int, code: str, price: float, text: str) -> str | None:
    """Limit order only: the sim rejects market orders on options.

    A refusal is returned as None, never raised. On 2026-11-24 a sell refused
    because the 15:50 guard already had a working order on the same contracts
    raised out of the exit loop and killed the agent mid-close.
    """
    args = ["sim", "order", "place", str(qty), "--symbol", full(code), "--side", side,
            "--market", MARKET, "--account", ACCOUNT,
            "--type", "limit", "--price", f"{price:.2f}",
            "--session", "RTH", "--text", text]
    global ORDERS_TODAY
    ORDERS_TODAY += 1
    try:
        payload = cli_json(args)
    except Exception as exc:  # noqa: BLE001
        log("order_rejected", {"symbol": full(code), "side": side, "qty": qty,
                               "price": round(price, 2), "text": text,
                               "error": str(exc)[:300]})
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    order_id = None
    for source in (data, payload):
        if isinstance(source, dict):
            order_id = source.get("order_id") or source.get("orderId") or order_id
    log("order_placed", {"symbol": full(code), "side": side, "qty": qty,
                         "price": round(price, 2), "type": "limit", "order": order_id, "text": text})
    return str(order_id) if order_id else None


def cancel(order_id) -> bool:
    try:
        cli_json(["sim", "order", "cancel", str(order_id), "--account", ACCOUNT, "--market", MARKET])
        log("order_canceled", {"order": order_id})
        return True
    except Exception as exc:  # noqa: BLE001
        log("cancel_failed", {"order": order_id, "error": str(exc)})
        return False


def working_qty(code: str) -> float:
    """Contracts of a held leg already committed to a working order, any owner."""
    total = 0.0
    for o in option_book.working_option_orders() or []:
        if bare(pick(o, "symbol", default="")) == bare(code):
            total += max(0.0, num(pick(o, "qty")) - num(pick(o, "cum_qty")))
    return total


def sell_crossing(code: str, qty: int, text: str) -> bool:
    """Sell a held long at a limit that crosses the bid, widening on each pass."""
    quotes = quote_map([full(code)]).get(full(code), {})
    bid = num(pick(quotes, "bid_price")) or num(pick(quotes, "last_price"))
    for attempt in range(4):
        price = max(0.01, round(bid - 0.05 * (attempt + 1), 2))
        order_id = place("SELL", qty, code, price, text)
        if not order_id:
            return False
        if is_filled(wait_fill(order_id, 15)):
            return True
        cancel(order_id)
    return False


def buy_crossing(code: str, qty: int, text: str) -> bool:
    """Buy back a short at a limit that crosses the ask, widening on each pass."""
    quotes = quote_map([full(code)]).get(full(code), {})
    ask = num(pick(quotes, "ask_price")) or num(pick(quotes, "last_price"))
    for attempt in range(4):
        price = round(max(0.01, ask + 0.05 * (attempt + 1)), 2)
        order_id = place("BUY", qty, code, price, text)
        if not order_id:
            return False
        if is_filled(wait_fill(order_id, 15)):
            return True
        cancel(order_id)
    return False


# ------------------------------------------------------------------ guards


def risk_blocked() -> tuple[bool, str]:
    state = read_json(RISK_STATE_PATH)
    if state.get("liquidated"):
        return True, "risk_guard liquidation latch"
    if state.get("paused"):
        return True, "risk_guard pause latch"
    return False, ""


def entry_guards(book: dict) -> tuple[bool, str]:
    blocked, why = risk_blocked()
    if blocked:
        return False, why
    blocked, why = option_book.day_loss_blocked()
    if blocked:
        log("daily_loss_stop", {"playbook": book["id"], "reason": why})
        return False, why
    return option_book.entry_guards(book["id"], CONTRACTS, ORDERS_TODAY, MAX_ORDERS_DAY, orders_needed=6)


# ------------------------------------------------------------------ entry


def enter(book: dict, state: dict, decision: dict, today: str, now_et: datetime, execute: bool) -> dict:
    tag = book["label"].upper()
    state["decision"] = decision
    state["short_code"] = decision["short_code"]
    state["long_code"] = decision["long_code"]
    state["short_strike"] = decision["short_strike"]
    state["long_strike"] = decision["long_strike"]
    state["width"] = decision["width"]
    state["entered_at"] = now_et.isoformat(timespec="seconds")

    floor_limit = ceil_cent(decision["long_mid"] + MIN_CREDIT)
    plan = {
        "short": decision["short_code"], "long": decision["long_code"],
        "short_strike": decision["short_strike"], "long_strike": decision["long_strike"],
        "width": decision["width"], "contracts": CONTRACTS,
        "credit_mid": decision["credit_mid"], "risk": decision["risk"],
        "buy_long_limit": round(decision["long_ask"], 2),
        "sell_short_floor": floor_limit,
    }
    log("entry_plan", plan)

    if not execute:
        long_fill = round(decision["long_ask"], 2)
        short_limit = max(round(decision["short_bid"], 2), ceil_cent(long_fill + MIN_CREDIT))
        state.update(status="simulated", long_fill=long_fill, short_fill=short_limit,
                     credit=round(short_limit - long_fill, 4))
        log("sim_entry", {**plan, "long_fill": long_fill, "short_limit": short_limit,
                          "credit": state["credit"]})
        return state

    long_id, long_fill = None, 0.0
    for attempt in range(3):
        price = round(max(0.01, decision["long_ask"] + 0.02 * attempt), 2)
        oid = place("BUY", CONTRACTS, decision["long_code"], price, f"{tag} LONG")
        if not oid:
            continue
        st = wait_fill(oid, LONG_FILL_S)
        if is_filled(st):
            long_id, long_fill = oid, (st["avg"] or price)
            break
        cancel(oid)
        st = order_status(oid)
        if st["cum"] > 0:
            sell_crossing(decision["long_code"], int(st["cum"]), f"{tag} UNWIND LONG")
            state.update(status="aborted", detail="long partially filled; unwound")
            log("entry_aborted", {"playbook": book["id"], "reason": state["detail"]})
            return state
    if not long_id:
        state.update(status="aborted", detail="long wing did not fill")
        log("entry_aborted", {"playbook": book["id"], "reason": state["detail"]})
        return state

    state.update(long_order=long_id, long_fill=round(long_fill, 4), status="long_only")
    save_state(state, "execute")

    # The spread's credit is what is left after paying for the wing, so the short
    # limit has to clear the long fill by at least MIN_CREDIT.
    short_limit = max(round(decision["short_bid"], 2), ceil_cent(long_fill + MIN_CREDIT))
    short_id = None
    for attempt in range(2):
        short_id = place("SELL", CONTRACTS, decision["short_code"], short_limit, f"{tag} SHORT")
        if short_id and is_filled(wait_fill(short_id, SHORT_FILL_S)):
            break
        if short_id:
            cancel(short_id)
            st = order_status(short_id)
            if st["cum"] > 0:
                short_id = "partial"
                break
        if attempt == 0:
            short_limit = max(short_limit, ceil_cent(long_fill + MIN_CREDIT))
    st = order_status(short_id) if short_id and short_id != "partial" else {"avg": short_limit, "cum": CONTRACTS}
    if not short_id or not is_filled(st):
        log("short_unfilled", {"playbook": book["id"], "limit": short_limit, "long_fill": long_fill})
        sell_crossing(decision["long_code"], CONTRACTS, f"{tag} UNWIND LONG")
        state.update(status="unwound", detail="short leg did not fill; long wing sold back",
                     short_order=None, exit_reason="short unfilled")
        save_state(state, "execute")
        return state

    short_fill = st["avg"] or short_limit
    state.update(status="open", short_order=short_id, short_fill=round(short_fill, 4),
                 credit=round(short_fill - long_fill, 4))
    log("entered", {"playbook": book["id"], "short": decision["short_code"], "long": decision["long_code"],
                    "contracts": CONTRACTS, "short_fill": round(short_fill, 4),
                    "long_fill": round(long_fill, 4), "credit": state["credit"]})
    save_state(state, "execute")
    return state


# ------------------------------------------------------------------ close


def broker_leg_qty(code: str) -> float:
    for p in option_book.option_positions():
        if p["symbol"] == bare(code):
            return p["qty"]
    return 0.0


def close_position(book: dict, state: dict, reason: str, execute: bool,
                   deadline: float | None = None) -> dict:
    tag = book["label"].upper()
    short_code, long_code = state.get("short_code"), state.get("long_code")
    if not execute:
        log("sim_exit", {"playbook": book["id"], "reason": reason})
        state.update(status="closed", closed_at=datetime.now(ET).isoformat(timespec="seconds"),
                     exit_reason=reason)
        return state

    set_lock(True)
    waiting_logged = False
    try:
        for attempt in range(CLOSE_PASSES):
            if deadline and time.time() > deadline:
                log("close_budget_exhausted", {"playbook": book["id"], "attempt": attempt})
                break
            short_left = int(abs(min(broker_leg_qty(short_code), 0)))
            long_left = int(max(broker_leg_qty(long_code), 0))
            if short_left <= 0 and long_left <= 0:
                set_lock(False)
                state.update(status="closed", closed_at=datetime.now(ET).isoformat(timespec="seconds"),
                             exit_reason=reason)
                log("closed", {"playbook": book["id"], "reason": reason, "attempt": attempt})
                save_state(state, "execute")
                return state
            # the 15:50 guard may already have a working order on a leg; a second
            # order would be refused as an oversell, so let that writer finish
            if ((short_left > 0 and short_left <= working_qty(short_code))
                    or (long_left > 0 and long_left <= working_qty(long_code))):
                if not waiting_logged:
                    log("close_waiting_on_other_writer",
                        {"playbook": book["id"], "short_left": short_left, "long_left": long_left})
                    waiting_logged = True
                time.sleep(CLOSE_WAIT_S)
                continue
            if short_left > 0 and not buy_crossing(short_code, short_left, f"{tag} EXIT SHORT"):
                time.sleep(CLOSE_WAIT_S)
                continue
            if long_left > 0 and not sell_crossing(long_code, long_left, f"{tag} EXIT LONG"):
                time.sleep(CLOSE_WAIT_S)
                continue
            if broker_leg_qty(short_code) == 0 and broker_leg_qty(long_code) == 0:
                set_lock(False)
                state.update(status="closed", closed_at=datetime.now(ET).isoformat(timespec="seconds"),
                             exit_reason=reason)
                log("closed", {"playbook": book["id"], "reason": reason, "attempt": attempt})
                save_state(state, "execute")
                return state
        log("close_incomplete", {"playbook": book["id"], "reason": reason,
                                 "short_left": broker_leg_qty(short_code),
                                 "long_left": broker_leg_qty(long_code)})
        state.update(status="not_flat", exit_reason=reason)
        save_state(state, "execute")
        return state
    finally:
        set_lock(False)


# ------------------------------------------------------------------ loops


def evaluate(book: dict, today: str, now_et: datetime) -> dict:
    refs = references(book["underlying"], today, now_et)
    if "error" in refs:
        return refs
    spot_px = spot(book["underlying"])
    if spot_px <= 0:
        return {**refs, "error": "no spot quote"}
    sig = signal_for(book, refs, spot_px)
    return {**refs, "signal": sig, "spot": spot_px}


def try_entry(book: dict, state: dict, today: str, now_et: datetime, execute: bool) -> dict:
    """One evaluation pass. The signal is read every pass; the broker-side gates are
    only called once the signal fires, so a quiet book costs two quotes a tick."""
    now = time.time()
    if now < (state.get("retry_after") or 0):
        return state

    ev = evaluate(book, today, now_et)
    if "error" in ev:
        log("evaluate_failed", {"playbook": book["id"], "error": ev["error"]})
        state.update(detail=ev["error"], retry_after=now + RETRY_QUOTE_S)
        save_state(state, "execute" if execute else "dry_run")
        return state

    sig = ev["signal"]
    state["signal"] = {k: v for k, v in ev.items() if k != "signal"} | sig
    if not sig["ok"]:
        log("signal_miss", {"playbook": book["id"], **sig})
        state.update(status="none", detail=sig["why"], retry_after=now + RETRY_SIGNAL_S)
        save_state(state, "execute" if execute else "dry_run")
        return state

    allowed, why = entry_guards(book)
    if not allowed:
        log("entry_refused", {"playbook": book["id"], "reason": why})
        state.update(status="none", detail=why, retry_after=now + RETRY_GUARD_S)
        save_state(state, "execute" if execute else "dry_run")
        return state

    chain = chain_map(book["underlying"], today)
    if not chain:
        state.update(status="refused", detail="no 0DTE chain today")
        log("no_expiry", {"playbook": book["id"], "underlying": book["underlying"]})
        save_state(state, "execute" if execute else "dry_run")
        return state

    cap = min(RISK_TARGET, RISK_CEILING_PCT * equity())
    pickl = select_spread(book, sig, chain, today, now_et, cap)
    log("spread_pick", {"playbook": book["id"], "cap": round(cap, 2),
                        "best": pickl.get("best"), "error": pickl.get("error"),
                        "considered": pickl.get("considered"), "skipped": pickl.get("skipped")})
    if "best" not in pickl:
        state.update(status="refused", detail=pickl["error"])
        save_state(state, "execute" if execute else "dry_run")
        return state
    return enter(book, state, pickl["best"], today, now_et, execute)


def run_day(execute: bool) -> int:
    global ORDERS_TODAY
    ORDERS_TODAY = 0
    now_et = datetime.now(ET)
    today = now_et.strftime("%Y-%m-%d")
    mode = "execute" if execute else "dry_run"
    log("start", {"mode": mode, "contracts": CONTRACTS, "account": ACCOUNT,
                  "playbooks": [b["id"] for b in PLAYBOOKS]})

    if now_et.weekday() >= 5:
        log("outside_rth", {"time": now_et.isoformat(timespec="seconds"), "detail": "weekend"})
        return 0

    if now_et.time() < RTH_OPEN:
        if now_et.time() < PREMARKET_WAIT_FROM:
            log("outside_rth", {"time": now_et.isoformat(timespec="seconds"), "rth": "09:30-16:00 ET",
                                "detail": "started before the premarket wait window; exiting"})
            return 0
        target = datetime.combine(now_et.date(), RTH_OPEN, ET)
        log("waiting_for_rth", {"until": target.isoformat(timespec="seconds"),
                                "seconds": round((target - now_et).total_seconds())})
        while datetime.now(ET) < target:
            time.sleep(min(60, max(1, (target - datetime.now(ET)).total_seconds())))

    states = {b["id"]: load_state(today, b, mode) for b in PLAYBOOKS}

    # Restart safety: anything already open is managed, nothing is re-entered.
    open_books = [b for b in PLAYBOOKS if states[b["id"]].get("status") in ("open", "long_only")]
    for book in open_books:
        log("resume_position", {"playbook": book["id"], "state": states[book["id"]]})

    if not in_rth():
        log("outside_rth", {"time": datetime.now(ET).isoformat(timespec="seconds"),
                            "rth": "09:30-16:00 ET", "detail": "otspread trades the regular session only"})
        return 0

    while True:
        now_et = datetime.now(ET)
        if now_et.time() >= ABORT_AT:
            break
        live = any(states[b["id"]].get("status") in ("open", "long_only", "not_flat") for b in PLAYBOOKS)
        if live and execute and LOCK_ARM_AT <= now_et.time() < HARD_EXIT:
            # written before the guard's 15:50 lock check so it yields to us
            set_lock(True)
        if now_et.time() >= HARD_EXIT:
            deadline = time.time() + HARD_EXIT_BUDGET_S
            for book in PLAYBOOKS:
                st = states[book["id"]]
                if st.get("status") in ("open", "long_only", "not_flat"):
                    try:
                        close_position(book, st, "HARD EXIT", execute, deadline)
                    except Exception as exc:  # noqa: BLE001
                        log("close_error", {"playbook": book["id"], "error": str(exc)[:300]})
                    save_state(st, mode)
            if not any(states[b["id"]].get("status") in ("open", "long_only", "not_flat") for b in PLAYBOOKS):
                break
            time.sleep(5)
            continue

        if ENTRY_START <= now_et.time() < ENTRY_END:
            for book in PLAYBOOKS:
                st = states[book["id"]]
                if st.get("status") != "none":
                    continue
                try:
                    try_entry(book, st, today, now_et, execute)
                except Exception as exc:  # noqa: BLE001
                    log("entry_error", {"playbook": book["id"], "error": str(exc)})
                    st.update(status="refused", detail=f"exception: {exc}")
                save_state(st, mode)
        elif now_et.time() >= ENTRY_END:
            for book in PLAYBOOKS:
                st = states[book["id"]]
                if st.get("status") == "none":
                    st.update(status="refused", detail="no entry inside the 13:30-14:30 ET window")
                    log("window_closed", {"playbook": book["id"], "at": now_et.isoformat(timespec="seconds")})
                    save_state(st, mode)

        time.sleep(TICK_S)

    log("day_done", {"orders": ORDERS_TODAY,
                     "status": {b["id"]: states[b["id"]].get("status") for b in PLAYBOOKS}})
    return 0


def check() -> int:
    now_et = datetime.now(ET)
    today = now_et.strftime("%Y-%m-%d")
    print(f"now        {now_et.isoformat(timespec='seconds')}")
    print(f"rth        {'yes' if in_rth(now_et) else 'no'}   window "
          f"{ENTRY_START:%H:%M}-{ENTRY_END:%H:%M} ET   flatten {HARD_EXIT:%H:%M}")
    print(f"pool       {option_book.short_contracts_held():.0f}/{option_book.MAX_SHORT_CONTRACTS}"
          f"   legs {[p['symbol'] for p in option_book.option_positions()]}")
    cap = min(RISK_TARGET, RISK_CEILING_PCT * equity())
    print(f"risk cap   ${cap:,.0f} (target ${RISK_TARGET:,.0f}, 5% of equity)")
    for book in PLAYBOOKS:
        ev = evaluate(book, today, now_et)
        if "error" in ev:
            print(f"{book['label']:<10} {ev['error']}")
            continue
        sig = ev["signal"]
        arrow = "SELL" if sig["ok"] else "wait"
        print(f"{book['label']:<10} open {ev['open']:.2f}  high {ev['ref_high']:.2f}  "
              f"low {ev['ref_low']:.2f}  spot {sig['spot']:.2f}  {arrow}"
              + (f"  ({sig['why']})" if sig["why"] else ""))
        if sig["ok"]:
            chain = chain_map(book["underlying"], today)
            picked = select_spread(book, sig, chain, today, now_et, cap)
            print(f"{'':<10} -> {picked.get('best') or picked.get('error')}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="place paper orders on 5829806")
    parser.add_argument("--check", action="store_true", help="read-only: signal and spread preview")
    parser.add_argument("--only", help="run a single playbook id")
    args = parser.parse_args()

    if args.only:
        keep = [b for b in PLAYBOOKS if b["id"] == args.only]
        if not keep:
            print(f"unknown playbook {args.only}; choose from {[b['id'] for b in PLAYBOOKS]}")
            return 2
        PLAYBOOKS[:] = keep

    if args.check:
        return check()
    return run_day(args.execute)


if __name__ == "__main__":
    raise SystemExit(main())

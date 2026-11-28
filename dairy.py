#!/usr/bin/env python3
"""Dairy: EOD directional-fade SPY 0DTE credit verticals on account 5829806.

Three independent variants share one rule set and differ only in entry time and
price cap:

    v1  14:59 ET  cap 0.20
    v2  15:14 ET  cap 0.33
    v3  15:29 ET  cap 0.46

At 09:31 ET the ATM call and put are sampled and the forward is recorded
(strike + call mid - put mid). At each variant's entry time the forward is
computed again: a move up sells a call credit spread, a move down sells a put
credit spread, and the spread chosen is the richest one-wide vertical at or
beyond the money whose mid still fits the variant's cap. One contract, once per
variant per day, no stop and no target: bought back at 15:50 ET.

    python3 dairy.py --check      # read-only: reference, current forward, what each variant sees
    python3 dairy.py              # dry-run: record and log the decisions, no orders
    python3 dairy.py --execute    # paper orders on 5829806

Every sample, forward, candidate, order and fill goes to state/dairy_events.jsonl.
State lives in state/dairy/<date>/: reference.json plus one file per variant, so a
restart cannot enter the same variant twice (and a dry-run never counts as traded).
"""

from __future__ import annotations

import argparse
import json
import math
import re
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
UNDERLYING = "US.SPY"

VARIANTS = [
    {"id": "v1", "label": "14:59", "time": dtime(14, 59), "cap": 0.20},
    {"id": "v2", "label": "15:14", "time": dtime(15, 14), "cap": 0.33},
    {"id": "v3", "label": "15:29", "time": dtime(15, 29), "cap": 0.46},
]

REFERENCE_AT = dtime(9, 31)
REFERENCE_WINDOW_S = 240        # the 09:31 forward is only valid if sampled in this window
MIN_MOVE = 1.00                 # below this the day is sideways
WING = 1.0                      # $1-wide vertical
CONTRACTS = 1
SHORT_CANCEL_MIN = 14           # rule 6c: pull the short this long after the variant fired
LONG_FILL_S = 20                # per attempt, 3 attempts
TICK_S = 5
VARIANT_LATE_S = 60             # a variant started this late is skipped, not back-filled
MAX_SHORT_CONTRACTS = 5         # platform cap on short option contracts, account-wide
MAX_ORDERS_DAY = 40
PARITY_WINDOW = 8.0
RTH_OPEN = dtime(9, 30)
RTH_CLOSE = dtime(16, 0)
PREMARKET_WAIT_FROM = dtime(3, 0)   # a 03:58 launch waits for the bell instead of exiting
HARD_EXIT = dtime(15, 50)
HARD_EXIT_BUDGET_S = 30         # per variant; the guard takes over after the lock is released
ABORT_AT = dtime(16, 0)
CLOSE_PASSES = 8

ET = ZoneInfo("America/New_York")
SGT = ZoneInfo("Asia/Singapore")

BASE_DIR = Path(__file__).resolve().parent
EVENTS_PATH = BASE_DIR / "state" / "dairy_events.jsonl"
STATE_ROOT = BASE_DIR / "state" / "dairy"
LOCK_PATH = BASE_DIR / "state" / "option_close_dairy.lock"
RISK_STATE_PATH = BASE_DIR / "state" / "risk_guard_state.json"

OPTION_RE = re.compile(r"^[A-Z][A-Z.]*\d{6}[CP]\d+$")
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


def is_option(symbol) -> bool:
    return bool(OPTION_RE.match(bare(symbol)))


def in_rth(now_et: datetime | None = None) -> bool:
    """SPY options trade in the regular session only: 09:30–16:00 ET, weekdays."""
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
    """Tell flatten_options.py that this process is closing its own legs at 15:50.

    One lock file per owner: the guard waits while any *fresh* option_close_*.lock
    exists, so two closers never sell the same long leg twice.
    """
    try:
        if active:
            LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
            LOCK_PATH.write_text(json.dumps({"owner": "dairy", "ts": time.time()}))
        elif LOCK_PATH.exists():
            LOCK_PATH.unlink()
    except OSError as exc:
        log("lock_write_failed", {"error": str(exc)})


# ------------------------------------------------------------------ state


def day_dir(today: str) -> Path:
    return STATE_ROOT / today


def fresh_variant_state(today: str, variant: dict) -> dict:
    return {
        "date_et": today,
        "variant": variant["id"],
        "entry_time": variant["label"],
        "cap": variant["cap"],
        "mode": None,
        "status": "none",
        "fired_at": None,
        "decision": None,
        "long_code": None,
        "short_code": None,
        "long_order": None,
        "short_order": None,
        "long_fill": None,
        "short_fill": None,
        "credit": None,
        "target": None,
        "short_limit": None,
        "cancel_at": None,
        "closed_at": None,
        "exit_reason": None,
        "detail": None,
    }


def load_variant(today: str, variant: dict, mode: str) -> dict:
    state = read_json(day_dir(today) / f"{variant['id']}.json")
    if state.get("date_et") != today:
        return fresh_variant_state(today, variant)
    if state.get("mode") == "dry_run" and mode == "execute" and state.get("status") not in ("long_only", "open"):
        # Rule 9: a dry-run record never counts as "already traded".
        log("state_reset_dry_run", {"variant": variant["id"], "was": state.get("status")})
        return fresh_variant_state(today, variant)
    base = fresh_variant_state(today, variant)
    base.update(state)
    return base


def save_variant(today: str, state: dict, mode: str) -> None:
    state["mode"] = mode
    state["orders_today"] = ORDERS_TODAY
    write_json(day_dir(today) / f"{state['variant']}.json", state)


def load_reference(today: str) -> dict:
    ref = read_json(day_dir(today) / "reference.json")
    return ref if ref.get("date_et") == today else {}


def save_reference(today: str, ref: dict) -> None:
    write_json(day_dir(today) / "reference.json", ref)


# ------------------------------------------------------------------ market data


def same_day_chain(today: str) -> list[dict]:
    payload = cli_json(["option", "chain", UNDERLYING, "--start", today, "--end", today])
    return find_list(payload, "option_chain")


def paired_strikes(contracts: list[dict]) -> dict[float, dict]:
    pairs: dict[float, dict] = {}
    for row in contracts:
        strike = num(pick(row, "strike_price"))
        kind = str(pick(row, "option_type", default="")).upper()
        if strike > 0 and kind in {"CALL", "PUT"}:
            pairs.setdefault(strike, {})[kind] = str(pick(row, "code"))
    return {s: v for s, v in pairs.items() if "CALL" in v and "PUT" in v}


def spot() -> float:
    rows = find_list(cli_json(["snapshot", UNDERLYING]), "snapshot_list", "snapshot")
    if not rows:
        return 0.0
    last = num(pick(rows[0], "last_price"))
    if last > 0:
        return last
    bid, ask = num(pick(rows[0], "bid_price")), num(pick(rows[0], "ask_price"))
    return (bid + ask) / 2 if bid > 0 and ask > 0 else 0.0


def quote_map(codes: list[str]) -> dict[str, dict]:
    rows = find_list(cli_json(["snapshot", *codes]), "snapshot_list", "snapshot")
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


def atm_by_parity(pairs: dict[float, dict], spot_px: float, today: str, now_et: datetime) -> dict:
    """Pick the strike where call mid - put mid best matches spot - strike."""
    candidates = [s for s in pairs if abs(s - spot_px) <= PARITY_WINDOW]
    if not candidates:
        return {"error": "no paired strikes near spot"}
    codes = [pairs[s][k] for s in candidates for k in ("CALL", "PUT")]
    quotes = quote_map(codes)

    best = None
    skipped = 0
    for strike in sorted(candidates):
        call, put = quotes.get(full(pairs[strike]["CALL"]), {}), quotes.get(full(pairs[strike]["PUT"]), {})
        if not call or not put or not (two_sided(call) and two_sided(put)):
            skipped += 1
            continue
        call_mid, put_mid = mid_of(call), mid_of(put)
        if call_mid < max(0.0, spot_px - strike) - 0.05 or put_mid < max(0.0, strike - spot_px) - 0.05:
            skipped += 1  # below intrinsic: a stale or broken print, not a tradeable quote
            continue
        residual = abs((call_mid - put_mid) - (spot_px - strike))
        if best is None or residual < best["parity_error"]:
            best = {
                "strike": strike,
                "parity_error": round(residual, 4),
                "call_code": pairs[strike]["CALL"],
                "put_code": pairs[strike]["PUT"],
                "call_mid": round(call_mid, 4),
                "put_mid": round(put_mid, 4),
                "call_quote": call,
                "put_quote": put,
            }
    if best is None:
        return {"error": "no two-sided quotes near spot", "skipped": skipped}
    best["skipped"] = skipped
    if not (fresh(best["call_quote"], today, now_et) and fresh(best["put_quote"], today, now_et)):
        return {"error": "stale option quotes", "strike": best["strike"]}
    return best


def forward_now(today: str, now_et: datetime, pairs: dict | None = None) -> dict:
    """Forward = ATM strike + ATM call mid - ATM put mid (put-call parity)."""
    try:
        pairs = pairs if pairs is not None else paired_strikes(same_day_chain(today))
        spot_px = spot()
        if spot_px <= 0:
            return {"error": "spot unavailable"}
        atm = atm_by_parity(pairs, spot_px, today, now_et)
        if "error" in atm:
            return {"error": atm["error"], "strike": atm.get("strike")}
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
    forward = atm["strike"] + atm["call_mid"] - atm["put_mid"]
    return {
        "forward": round(forward, 4),
        "atm_strike": atm["strike"],
        "call_mid": atm["call_mid"],
        "put_mid": atm["put_mid"],
        "spot": round(spot_px, 2),
        "parity_error": atm["parity_error"],
        "strikes_paired": len(pairs),
    }


def ceil_cent(value: float) -> float:
    return math.ceil(round(value * 100, 4)) / 100


def choose_spread(pairs: dict[float, dict], atm_strike: float, side: str, cap: float,
                  today: str, now_et: datetime) -> dict:
    """Richest one-wide credit vertical at or beyond ATM whose mid fits the cap.

    CALL (market up): short K, long K+1, for K >= ATM.
    PUT  (market down): short K, long K-1, for K <= ATM.
    """
    legs: list[tuple[float, str, str]] = []
    if side == "CALL":
        for k in sorted(pairs):
            if k < atm_strike - 1e-9 or (k + WING) not in pairs:
                continue
            if "CALL" in pairs[k] and "CALL" in pairs[k + WING]:
                legs.append((k, pairs[k]["CALL"], pairs[k + WING]["CALL"]))
    else:
        for k in sorted(pairs, reverse=True):
            if k > atm_strike + 1e-9 or (k - WING) not in pairs:
                continue
            if "PUT" in pairs[k] and "PUT" in pairs[k - WING]:
                legs.append((k, pairs[k]["PUT"], pairs[k - WING]["PUT"]))
    if not legs:
        return {"error": "no strikes with a neighbouring contract", "considered": [], "skipped": 0}

    quotes = quote_map(sorted({full(c) for _, s, l in legs for c in (s, l)}))
    considered, skipped = [], 0
    best = None
    for strike, short_code, long_code in legs:
        sq, lq = quotes.get(full(short_code)), quotes.get(full(long_code))
        if not sq or not lq or not (two_sided(sq) and two_sided(lq)):
            skipped += 1
            continue
        if not (fresh(sq, today, now_et) and fresh(lq, today, now_et)):
            skipped += 1
            continue
        mid = round(mid_of(sq) - mid_of(lq), 4)
        considered.append({"strike": strike, "mid": mid})
        if mid <= 0 or mid > cap + 1e-9:
            continue
        key = (mid, -abs(strike - atm_strike))
        if best is None or key > best["key"]:
            best = {
                "key": key,
                "strike": strike,
                "short_code": full(short_code),
                "long_code": full(long_code),
                "short_mid": round(mid_of(sq), 4),
                "long_mid": round(mid_of(lq), 4),
                "vertical_mid": mid,
                "short_ask": num(pick(sq, "ask_price")),
                "long_ask": num(pick(lq, "ask_price")),
                "long_bid": num(pick(lq, "bid_price")),
                "short_bid": num(pick(sq, "bid_price")),
            }
    if best is None:
        return {"error": f"no candidate at or under the {cap:.2f} cap",
                "considered": considered, "skipped": skipped}
    best.pop("key", None)
    best["target"] = ceil_cent(best["vertical_mid"])
    return {"best": best, "considered": considered, "skipped": skipped}


# ------------------------------------------------------------------ account reads


def option_positions() -> list[dict]:
    rows = find_list(cli_json(["sim", "position", "--account", ACCOUNT, "--market", MARKET]), "positions")
    out = []
    for p in rows or []:
        if not is_option(p.get("symbol")):
            continue
        qty = num(pick(p, "qty"))
        if abs(qty) < 1e-9:
            continue
        out.append({"symbol": bare(pick(p, "symbol")), "qty": qty,
                    "cost": num(pick(p, "cost_price")), "last": num(pick(p, "cur_price"))})
    return out


def short_contracts_held() -> float:
    return sum(-p["qty"] for p in option_positions() if p["qty"] < 0)


def working_option_orders() -> list[dict]:
    rows = find_list(cli_json(["sim", "order", "list", "--account", ACCOUNT, "--market", MARKET]), "orders")
    live = []
    for o in rows or []:
        if not is_option(o.get("symbol")):
            continue
        status = int(num(pick(o, "status"), -1))
        cum, qty = num(pick(o, "cum_qty")), num(pick(o, "qty"))
        if qty > 0 and cum >= qty:
            continue
        if status in (1, 2, 3):
            live.append(o)
    return live


def risk_blocked() -> tuple[bool, str]:
    state = read_json(RISK_STATE_PATH)
    if state.get("liquidated"):
        return True, "risk_guard liquidation latch"
    if state.get("paused"):
        return True, "risk_guard pause latch"
    return False, ""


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


def place(side: str, qty: int, code: str, price: float | None, text: str, market: bool = False) -> str | None:
    args = ["sim", "order", "place", str(qty), "--symbol", full(code), "--side", side,
            "--market", MARKET, "--account", ACCOUNT]
    if market:
        args += ["--type", "market"]
    else:
        args += ["--type", "limit", "--price", f"{price:.2f}"]
    args += ["--session", "RTH", "--text", text]
    global ORDERS_TODAY
    ORDERS_TODAY += 1
    payload = cli_json(args)
    data = payload.get("data") if isinstance(payload, dict) else None
    order_id = None
    for source in (data, payload):
        if isinstance(source, dict):
            order_id = source.get("order_id") or source.get("orderId") or order_id
    log("order_placed", {"symbol": full(code), "side": side, "qty": qty,
                         "price": None if market else round(price, 2),
                         "type": "market" if market else "limit", "order": order_id, "text": text})
    return str(order_id) if order_id else None


def cancel(order_id) -> bool:
    try:
        cli_json(["sim", "order", "cancel", str(order_id), "--account", ACCOUNT, "--market", MARKET])
        log("order_canceled", {"order": order_id})
        return True
    except Exception as exc:  # noqa: BLE001
        log("cancel_failed", {"order": order_id, "error": str(exc)})
        return False


def sell_at_market(code: str, qty: int, text: str) -> bool:
    """Market sell first, then a widening limit ladder if the market order is refused."""
    order_id = None
    try:
        order_id = place("SELL", qty, code, None, text, market=True)
    except Exception as exc:  # noqa: BLE001
        log("market_sell_failed", {"symbol": code, "error": str(exc)})
    if order_id and is_filled(wait_fill(order_id, 20)):
        return True
    if order_id:
        cancel(order_id)
    quotes = quote_map([full(code)]).get(full(code), {})
    bid = num(pick(quotes, "bid_price"))
    for attempt in range(4):
        price = max(0.01, bid - 0.05 * (attempt + 1))
        order_id = place("SELL", qty, code, price, text)
        if order_id and is_filled(wait_fill(order_id, 15)):
            return True
        if order_id:
            cancel(order_id)
    return False


# ------------------------------------------------------------------ entry


def entry_guards(states: dict) -> tuple[bool, str]:
    blocked, why = risk_blocked()
    if blocked:
        return False, why
    blocked, why = option_book.day_loss_blocked()
    if blocked:
        log("daily_loss_stop", {"reason": why})
        return False, why
    # DropDrop and otspread may hold their own legs beside this one; the shared
    # guard refuses only orphaned legs, unattributable orders and a full pool.
    return option_book.entry_guards("dairy", CONTRACTS, ORDERS_TODAY, MAX_ORDERS_DAY, orders_needed=3)


def enter_variant(variant: dict, state: dict, decision: dict, today: str, now_et: datetime,
                  execute: bool) -> dict:
    state["decision"] = decision
    state["long_code"] = decision["long_code"]
    state["short_code"] = decision["short_code"]
    state["target"] = decision["target"]
    state["fired_at"] = now_et.isoformat(timespec="seconds")
    state["cancel_at"] = (now_et + timedelta(minutes=SHORT_CANCEL_MIN)).isoformat(timespec="seconds")
    if not execute:
        long_fill = decision["long_ask"]
        short_limit = ceil_cent(long_fill + decision["target"])
        state["status"] = "simulated"
        state["long_fill"] = long_fill
        state["short_fill"] = short_limit
        state["short_limit"] = short_limit
        state["credit"] = round(short_limit - long_fill, 4)
        log("sim_entry", {"variant": variant["id"], "short": decision["short_code"],
                          "long": decision["long_code"], "credit_target": decision["target"],
                          "long_ask": long_fill, "short_limit": short_limit, "credit": state["credit"]})
        return state

    long_code, short_code = decision["long_code"], decision["short_code"]
    tag = f"DAIRY {variant['id'].upper()}"
    long_id, long_fill = None, 0.0
    for attempt in range(3):
        price = round(max(0.01, decision["long_ask"] + 0.02 * attempt), 2)
        oid = place("BUY", CONTRACTS, long_code, price, f"{tag} LONG")
        if not oid:
            continue
        st = wait_fill(oid, LONG_FILL_S)
        if is_filled(st):
            long_id, long_fill = oid, (st["avg"] or price)
            break
        cancel(oid)
        st = order_status(oid)
        if st["cum"] > 0:
            sell_at_market(long_code, int(st["cum"]), f"{tag} UNWIND LONG")
            state.update(status="aborted", detail="long partially filled; unwound")
            return state
    if not long_id:
        state.update(status="aborted", detail="long leg did not fill")
        log("entry_aborted", {"variant": variant["id"], "reason": state["detail"]})
        return state

    state["long_order"] = long_id
    state["long_fill"] = round(long_fill, 4)
    # The spread credit is what is left after paying for the long, so the short limit is
    # the long fill plus the credit target (the vertical mid rounded up), not the bare mid.
    short_limit = ceil_cent(long_fill + decision["target"])
    state["short_limit"] = short_limit
    short_id = place("SELL", CONTRACTS, short_code, short_limit, f"{tag} SHORT")
    state["short_order"] = short_id
    state["status"] = "long_only"
    log("entry_half", {"variant": variant["id"], "long": long_code, "long_fill": round(long_fill, 4),
                       "short": short_code, "credit_target": decision["target"],
                       "short_limit": short_limit, "order": short_id})
    return state


# ------------------------------------------------------------------ exits


def close_variant(variant: dict, state: dict, reason: str, execute: bool) -> bool:
    """Buy back the short first, then sell the long; never exceed the broker position."""
    if not execute:
        log("sim_exit", {"variant": variant["id"], "reason": reason})
        state.update(status="closed", exit_reason=reason, closed_at=datetime.now(ET).isoformat(timespec="seconds"))
        return True

    tag = f"DAIRY {variant['id'].upper()} {reason}"
    long_code, short_code = state.get("long_code"), state.get("short_code")
    short_left = CONTRACTS if state.get("status") == "open" else 0
    long_left = CONTRACTS
    deadline = datetime.now(ET) + timedelta(seconds=HARD_EXIT_BUDGET_S)

    def wait_s() -> int:
        return int(max(4, min(15, (deadline - datetime.now(ET)).total_seconds())))

    for attempt in range(CLOSE_PASSES):
        if datetime.now(ET) >= deadline:
            break
        held = {p["symbol"]: int(p["qty"]) for p in option_positions()}
        short_left = min(short_left, max(0, -held.get(bare(short_code), 0)))
        long_left = min(long_left, max(0, held.get(bare(long_code), 0)))
        if short_left > 0:
            q = quote_map([full(short_code)]).get(full(short_code), {})
            ask = num(pick(q, "ask_price"))
            price = round(ask + 0.02 * (attempt + 1), 2) if ask > 0 else None
            oid = place("BUY", short_left, short_code, price, f"{tag} BUYBACK", market=price is None)
            if not oid:
                continue
            st = wait_fill(oid, wait_s())
            if st["cum"] > 0:
                short_left = max(0, short_left - int(st["cum"]))
            if not is_filled(st):
                cancel(oid)
            continue
        if long_left > 0:
            q = quote_map([full(long_code)]).get(full(long_code), {})
            bid = num(pick(q, "bid_price"))
            price = round(bid - 0.02 * (attempt + 1), 2) if bid > 0 else None
            price = max(0.01, price) if price is not None else None
            oid = place("SELL", long_left, long_code, price, f"{tag} SELL LONG", market=price is None)
            if not oid:
                continue
            st = wait_fill(oid, wait_s())
            if st["cum"] > 0:
                long_left = max(0, long_left - int(st["cum"]))
            if not is_filled(st):
                cancel(oid)
            continue
        flat = not option_positions()
        log("closed" if flat else "broker_still_shows_position",
            {"variant": variant["id"], "reason": reason, "attempt": attempt})
        if flat:
            state.update(status="closed", exit_reason=reason,
                         closed_at=datetime.now(ET).isoformat(timespec="seconds"))
            return True

    remaining = option_positions()
    flat = not remaining
    state.update(status="closed" if flat else "not_flat", exit_reason=reason,
                 closed_at=datetime.now(ET).isoformat(timespec="seconds"), detail={"open": remaining})
    log("closed" if flat else "NOT_FLAT", {"variant": variant["id"], "reason": reason, "open": remaining})
    return flat


def manage_tick(states: dict, now: datetime, execute: bool) -> None:
    for variant in VARIANTS:
        state = states[variant["id"]]
        status = state.get("status")
        if status == "simulated":
            if now.time() >= HARD_EXIT:
                close_variant(variant, state, "HARD EXIT", False)
            continue
        if status not in ("long_only", "open"):
            continue

        if now.time() >= HARD_EXIT:
            if status == "long_only" and state.get("short_order"):
                cancel(state["short_order"])
                st = order_status(state["short_order"])
                if st["cum"] > 0:
                    state["short_fill"] = round(st["avg"] or state.get("target") or 0.0, 4)
                    state["status"] = "open"
            close_variant(variant, state, "HARD EXIT", execute)
            continue

        if status == "long_only":
            st = order_status(state["short_order"]) if state.get("short_order") else {"status": -1, "cum": 0.0, "avg": 0.0}
            if st["cum"] > 0:
                state["short_fill"] = round(st["avg"] or state.get("target") or 0.0, 4)
                state["credit"] = round(state["short_fill"] - num(state.get("long_fill")), 4)
                state["status"] = "open"
                log("short_filled", {"variant": variant["id"], "short_fill": state["short_fill"],
                                     "credit": state["credit"]})
                continue
            cancel_at = state.get("cancel_at")
            if cancel_at and now >= datetime.fromisoformat(cancel_at):
                log("short_timeout", {"variant": variant["id"], "cancel_at": cancel_at})
                if state.get("short_order"):
                    cancel(state["short_order"])
                    st = order_status(state["short_order"])
                if st["cum"] > 0:
                    state["short_fill"] = round(st["avg"] or state.get("target") or 0.0, 4)
                    state["credit"] = round(state["short_fill"] - num(state.get("long_fill")), 4)
                    state["status"] = "open"
                    log("short_filled", {"variant": variant["id"], "short_fill": state["short_fill"],
                                         "credit": state["credit"], "note": "filled as the cancel landed"})
                    continue
                ok = sell_at_market(state["long_code"], CONTRACTS, f"DAIRY {variant['id'].upper()} UNWIND LONG")
                state.update(status="unwound", exit_reason="short_unfilled",
                             closed_at=now.isoformat(timespec="seconds"),
                             detail="short not filled in 14 min; long sold back at market" if ok
                             else "short not filled and the long unwind failed")
                if not ok:
                    state["status"] = "not_flat"
                log("variant_unwound", {"variant": variant["id"], "ok": ok})
        # status "open": rule 7 — no stop, no target; hold until 15:50.


# ------------------------------------------------------------------ day loop


def record_reference(today: str, now: datetime) -> dict | None:
    ref = load_reference(today)
    if ref:
        return ref
    target = datetime.combine(now.date(), REFERENCE_AT, ET)
    if now < target:
        return None
    if (now - target).total_seconds() > REFERENCE_WINDOW_S:
        if not read_json(day_dir(today) / "reference_missed.json"):
            write_json(day_dir(today) / "reference_missed.json",
                       {"date_et": today, "first_seen": now.isoformat(timespec="seconds"),
                        "detail": f"process first reached the reference after {REFERENCE_WINDOW_S}s"})
            log("reference_missed", {"time": now.isoformat(timespec="seconds"),
                                     "window_s": REFERENCE_WINDOW_S,
                                     "detail": "the 09:31 forward was not sampled; variants stand down today"})
        return None
    sample = forward_now(today, now)
    if "error" in sample:
        log("reference_error", {"time": now.isoformat(timespec="seconds"), **sample})
        return None
    ref = {"date_et": today, "sampled_at": now.isoformat(timespec="seconds"), **sample}
    save_reference(today, ref)
    log("reference_recorded", ref)
    return ref


def fire_variant(variant: dict, states: dict, reference: dict, today: str, now: datetime,
                 execute: bool) -> None:
    state = states[variant["id"]]
    if state.get("fired_at") or state.get("status") != "none":
        return
    if now.time() < variant["time"]:
        return
    scheduled = datetime.combine(now.date(), variant["time"], ET)
    if (now - scheduled).total_seconds() > VARIANT_LATE_S:
        state.update(status="refused", fired_at=None, detail=f"started after the {variant['label']} entry window")
        save_variant(today, state, "execute" if execute else "dry_run")
        log("variant_missed", {"variant": variant["id"], "entry": variant["label"],
                               "seen": now.isoformat(timespec="seconds")})
        return

    pairs = paired_strikes(same_day_chain(today))
    if not pairs:
        state.update(status="refused", detail="no 0DTE contract today")
        save_variant(today, state, "execute" if execute else "dry_run")
        log("variant_refused", {"variant": variant["id"], "reason": state["detail"]})
        return
    sample = forward_now(today, now, pairs)
    if "error" in sample:
        state.update(status="refused", detail=f"forward unavailable: {sample['error']}")
        save_variant(today, state, "execute" if execute else "dry_run")
        log("variant_refused", {"variant": variant["id"], "reason": state["detail"]})
        return
    move = round(sample["forward"] - reference["forward"], 4)
    log("variant_sample", {"variant": variant["id"], "cap": variant["cap"], "forward": sample["forward"],
                           "reference": reference["forward"], "move": move, "atm": sample["atm_strike"],
                           "spot": sample["spot"]})
    if abs(move) < MIN_MOVE:
        state.update(status="refused", fired_at=now.isoformat(timespec="seconds"), decision={"move": move},
                     detail=f"sideways: |{move:.2f}| < {MIN_MOVE:.2f}")
        save_variant(today, state, "execute" if execute else "dry_run")
        log("variant_refused", {"variant": variant["id"], "reason": state["detail"], "move": move})
        return

    side = "CALL" if move > 0 else "PUT"
    choice = choose_spread(pairs, sample["atm_strike"], side, variant["cap"], today, now)
    log("candidate_choice", {"variant": variant["id"], "side": side, "cap": variant["cap"],
                             "considered": choice.get("considered", []),
                             "skipped": choice.get("skipped", 0),
                             "error": choice.get("error"),
                             "chosen": choice.get("best")})
    if "best" not in choice:
        state.update(status="refused", fired_at=now.isoformat(timespec="seconds"),
                     decision={"move": move, "side": side, **{k: v for k, v in choice.items() if k != "best"}},
                     detail=choice["error"])
        save_variant(today, state, "execute" if execute else "dry_run")
        log("variant_refused", {"variant": variant["id"], "reason": choice["error"]})
        return

    allowed, why = entry_guards(states)
    if not allowed:
        state.update(status="refused", fired_at=now.isoformat(timespec="seconds"),
                     decision={"move": move, "side": side, **choice["best"]}, detail=why)
        save_variant(today, state, "execute" if execute else "dry_run")
        log("entry_refused", {"variant": variant["id"], "reason": why})
        return

    decision = {"move": move, "side": side, "contracts": CONTRACTS, **choice["best"]}
    log("entry_start", {"variant": variant["id"], **decision})
    state.update(status="none")
    try:
        enter_variant(variant, state, decision, today, now, execute)
    except Exception as exc:  # noqa: BLE001
        state.update(status="aborted", detail=f"entry raised: {exc}")
        log("entry_error", {"variant": variant["id"], "error": str(exc), "positions": option_positions()})
    save_variant(today, state, "execute" if execute else "dry_run")


def run_day(execute: bool) -> int:
    now_et = datetime.now(ET)
    today = now_et.strftime("%Y-%m-%d")
    mode = "execute" if execute else "dry_run"

    if now_et.weekday() >= 5:
        log("weekend", {"date": today})
        return 0
    if not in_rth(now_et):
        target = premarket_target(now_et)
        if target is None:
            log("outside_rth", {"time": now_et.isoformat(timespec="seconds"), "rth": "09:30-16:00 ET",
                                "detail": "Dairy runs and trades in the regular session only; exiting"})
            return 0
        # The 03:58 ET launch lands here: sleep until the bell instead of dying early.
        log("waiting_for_rth", {"until": target.isoformat(timespec="seconds"),
                                "seconds": round((target - now_et).total_seconds())})
        while datetime.now(ET) < target:
            time.sleep(min(60, max(1, (target - datetime.now(ET)).total_seconds())))
        now_et, today = datetime.now(ET), datetime.now(ET).strftime("%Y-%m-%d")

    states = {v["id"]: load_variant(today, v, mode) for v in VARIANTS}
    for v in VARIANTS:
        state = states[v["id"]]
        if state.get("status") in ("long_only", "open"):
            log("resume_position", {"variant": v["id"], "status": state["status"],
                                    "long": state.get("long_code"), "short": state.get("short_code"),
                                    "cancel_at": state.get("cancel_at")})

    log("start", {"mode": mode, "account": ACCOUNT, "underlying": UNDERLYING,
                  "variants": [{"id": v["id"], "entry": v["label"], "cap": v["cap"]} for v in VARIANTS]})
    waited_logged = False
    try:
        while True:
            now = datetime.now(ET)

            if not in_rth(now):
                open_now = [s["variant"] for s in states.values() if s.get("status") in ("long_only", "open")]
                if open_now:
                    log("OUTSIDE_RTH_STOP", {"time": now.isoformat(timespec="seconds"), "open": open_now,
                                             "detail": "no orders are placed outside the regular session; flatten_options.py is the backstop"})
                    for state in states.values():
                        if state.get("status") in ("long_only", "open"):
                            state["detail"] = "left RTH with a position open; flatten_options.py is the backstop"
                            save_variant(today, state, mode)
                    return 1
                break

            reference = record_reference(today, now)
            if reference:
                for variant in VARIANTS:
                    state = states[variant["id"]]
                    if state.get("status") == "none" and not state.get("fired_at"):
                        try:
                            fire_variant(variant, states, reference, today, now, execute)
                        except Exception as exc:  # noqa: BLE001
                            state.update(status="refused", fired_at=now.isoformat(timespec="seconds"),
                                         detail=f"evaluation raised: {exc}")
                            log("variant_error", {"variant": variant["id"], "error": str(exc)})
                        save_variant(today, state, mode)
            elif not waited_logged:
                waited_logged = True
                log("waiting_for_reference", {"now": now.isoformat(timespec="seconds"),
                                              "reference_at": REFERENCE_AT.isoformat(),
                                              "window_s": REFERENCE_WINDOW_S})

            manage_tick(states, now, execute)
            for state in states.values():
                save_variant(today, state, mode)

            if execute:
                holding = any(s.get("status") in ("long_only", "open") for s in states.values())
                set_lock(holding)

            if now.time() >= ABORT_AT:
                break
            time.sleep(TICK_S)
    finally:
        if execute:
            set_lock(False)
    log("day_done", {"variants": {k: v.get("status") for k, v in states.items()}})
    return 0


def check() -> int:
    now_et = datetime.now(ET)
    today = now_et.strftime("%Y-%m-%d")
    ref = load_reference(today)
    print(f"now        {now_et:%Y-%m-%d %H:%M:%S} ET")
    print(f"reference  {ref.get('forward', 'not recorded')}  (sampled {ref.get('sampled_at', '-')})")
    sample = forward_now(today, now_et)
    print(f"forward    {sample}")
    if ref and "forward" in sample:
        move = round(sample["forward"] - ref["forward"], 4)
        side = "CALL" if move > 0 else ("PUT" if move < 0 else "-")
        print(f"move       {move:+.2f} -> {'sideways' if abs(move) < MIN_MOVE else side}")
        if abs(move) >= MIN_MOVE:
            pairs = paired_strikes(same_day_chain(today))
            for variant in VARIANTS:
                choice = choose_spread(pairs, sample["atm_strike"], side, variant["cap"], today, now_et)
                print(f"  {variant['id']} {variant['label']} cap {variant['cap']:.2f}: "
                      f"{choice.get('best') or choice.get('error')}")
    print(f"positions  {option_positions()}")
    print(f"short pool {short_contracts_held():.0f}/{MAX_SHORT_CONTRACTS}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Dairy EOD directional-fade SPY 0DTE verticals (5829806)")
    parser.add_argument("--execute", action="store_true", help="place paper orders; default is dry-run")
    parser.add_argument("--check", action="store_true", help="read-only: reference, forward, candidate per variant")
    args = parser.parse_args()

    if args.check:
        return check()
    return run_day(args.execute)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)

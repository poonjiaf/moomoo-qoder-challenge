#!/usr/bin/env python3
"""DropDrop: SPXW 0DTE bear-call credit vertical on a straddle-deceleration trigger.

Samples the SPXW 0DTE ATM straddle mid every 5 minutes from 15:01 to 15:41 ET,
takes the ATM strike and the forward from the chain itself (put-call parity, no
SPY, ETF or index-ticker price anywhere), and enters at most one trade per day
when the mid has fallen over consecutive samples and the two drops after the
largest one so far are both smaller than it.

    python3 dropdrop.py --check             # read-only: one sample now, no orders
    python3 dropdrop.py                     # dry-run: log the day, simulate the trade
    python3 dropdrop.py --execute           # live paper orders on 5829806

Trade (default day): sell the ATM call, buy the call 15 points above it (3 grid
steps), 1 contract, long leg first because the account refuses an uncovered
short. The short rests at (vertical mid - 0.10) until 15:50 ET; a short SELL the
broker refuses is retried every 10 s for 1 minute, and if it is still refused at
the end of that window the long is sold back instead of being held naked. An
accepted short that never fills is also sold back at 15:50. A filled spread is stopped when its mid is at or
above fill credit + 6.00 and otherwise held to cash settlement at 16:00 ET:
SPXW is cash-settled, so there is no assignment risk and no 15:50 flatten.

Trade (FOMC decision day): buy the ATM call, sell the call 40 points above it,
limit at the vertical mid + 0.10, no stop, held to cash settlement.

Every sample, decision, order and fill is appended to state/dropdrop_events.jsonl.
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
CHAIN_UNDERLYING = "US..SPX"   # the chain command names the index; only SPXW rows are used
ROOT = "SPXW"                  # PM-settled weekly/daily SPX; never AM-settled SPX or SPXO

GRID = 5.0                     # SPXW strikes are on a $5 grid
TICK = 0.05                    # SPXW prices tick in $0.05
WING = 15.0                    # credit vertical: long call 15 points (3 steps) above the short
FOMC_WING = 40.0               # FOMC day: short call 40 points above the long
CREDIT_OFFSET = 0.10           # credit target = vertical mid - 0.10
DEBIT_OFFSET = 0.10            # FOMC limit = vertical mid + 0.10 (as a net debit)
STOP_ADD = 6.00                # stop when the vertical mid reaches fill credit + 6.00 (points)
FOMC_DAYS = {"2026-12-09"}     # FOMC rate-decision days: buy the vertical instead of selling
MAX_SHORT_CONTRACTS = 5        # platform cap on short option contracts, account-wide
STOP_POLL_S = 5                # stop check cadence
STEP_S = 2.0                   # reprice step for an unfilled closing leg
SAMPLE_SPACING_S = 300         # five minutes
SAMPLE_CLOCK = ["15:01", "15:06", "15:11", "15:16", "15:21", "15:26", "15:31", "15:36", "15:41"]
RTH_OPEN = dtime(9, 30)        # options trade in the regular session only
RTH_CLOSE = dtime(16, 0)
PREMARKET_WAIT_FROM = dtime(3, 0)   # a 03:58 launch waits for the bell instead of exiting
CANCEL_AT = dtime(15, 50)      # an entry leg still unfilled is cancelled here
SHORT_RETRY_S = 10             # a refused short SELL is retried on this spacing
SHORT_RETRY_WINDOW_S = 60      # ... for this long, then the long is sold back
SETTLE_POLL_S = 20
SETTLE_WINDOW_S = 600         # keep watching for the cash settlement for 10 minutes
CLOSE_PASSES = 30             # stepping close attempts per leg
MAX_ORDERS_DAY = 8
CONTRACTS_DEFAULT = 1

ET = ZoneInfo("America/New_York")
SGT = ZoneInfo("Asia/Singapore")

BASE_DIR = Path(__file__).resolve().parent
EVENTS_PATH = BASE_DIR / "state" / "dropdrop_events.jsonl"
STATE_PATH = BASE_DIR / "state" / "dropdrop_state.json"
RISK_STATE_PATH = BASE_DIR / "state" / "risk_state.json"

OPTION_RE = re.compile(r"^[A-Z][A-Z.]*\d{6}[CP]\d+$")
ORDERS_TODAY = 0
CHAIN_CACHE: dict = {"date": None, "rows": [], "index": {}}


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


def is_option(symbol) -> bool:
    return bool(OPTION_RE.match(bare(symbol)))


def full(symbol) -> str:
    code = str(symbol or "").upper()
    return code if "." in code else f"US.{code}"


def round_tick(value: float, mode: str = "nearest") -> float:
    """Round an SPXW price to the $0.05 grid."""
    steps = value / TICK
    if mode == "up":
        rounded = math.ceil(round(steps, 6))
    elif mode == "down":
        rounded = math.floor(round(steps, 6))
    else:
        rounded = math.floor(steps + 0.5 + 1e-9)
    return round(rounded * TICK, 2)


def in_rth(now_et: datetime | None = None) -> bool:
    """SPXW 0DTE is traded in the regular session only: 09:30–16:00 ET, weekdays."""
    now = now_et or datetime.now(ET)
    return now.weekday() < 5 and RTH_OPEN <= now.time() < RTH_CLOSE


def premarket_target(now_et: datetime) -> datetime | None:
    """A 03:00–09:30 weekday start waits for the bell; any other start outside RTH exits."""
    if now_et.weekday() < 5 and PREMARKET_WAIT_FROM <= now_et.time() < RTH_OPEN:
        return datetime.combine(now_et.date(), RTH_OPEN, ET)
    return None


def is_fomc_day(today: str) -> bool:
    return today in FOMC_DAYS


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


def default_state(today: str) -> dict:
    return {
        "date_et": today,
        "instrument": f"{ROOT} 0DTE",
        "samples": [],
        "triggered": False,
        "trigger": None,
        "trade": None,
        "orders_today": 0,
        "halted": None,
    }


def block_on_recorded_trigger(state: dict, execute: bool) -> bool:
    """One trade a day — except that a dry-run record is not a trade."""
    if not state.get("triggered"):
        return False
    mode = (state.get("trigger") or {}).get("mode")
    return not (mode == "dry_run" and execute)


def load_state(today: str) -> dict:
    try:
        state = json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return default_state(today)
    if state.get("date_et") != today:
        return default_state(today)
    base = default_state(today)
    base.update(state)
    return base


def save_state(state: dict) -> None:
    try:
        state["orders_today"] = ORDERS_TODAY
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, indent=1, default=str))
    except OSError as exc:
        log("state_write_failed", {"error": str(exc)})


# ------------------------------------------------------------------ market data


def same_day_chain(today: str) -> list[dict]:
    """Every SPXW contract expiring today, and nothing else.

    The chain command returns the AM-settled SPX monthly beside the PM-settled
    SPXW weekly on a third Friday; the code prefix is the only safe filter
    (guardrail 10).
    """
    payload = cli_json(["option", "chain", CHAIN_UNDERLYING, "--start", today, "--end", today])
    stamp = today.replace("-", "")[2:]
    out = []
    for row in find_list(payload, "option_chain"):
        code = bare(pick(row, "code"))
        if not code.startswith(ROOT) or len(code) < 10 or code[4:10] != stamp:
            continue
        out.append(row)
    return out


def chain_index(today: str) -> dict[float, dict]:
    """strike -> {"CALL": code, "PUT": code} for today's SPXW chain (cached per day)."""
    if CHAIN_CACHE["date"] != today:
        rows = same_day_chain(today)
        index: dict[float, dict] = {}
        for row in rows:
            strike = num(pick(row, "strike_price"))
            kind = str(pick(row, "option_type", default="")).upper()
            code = pick(row, "code")
            if strike > 0 and kind in {"CALL", "PUT"} and code:
                index.setdefault(strike, {})[kind] = code
        CHAIN_CACHE.update(date=today, rows=rows, index=index)
    return CHAIN_CACHE["index"]


def chain_strikes(today: str) -> list[float]:
    return sorted(s for s, legs in chain_index(today).items()
                  if "CALL" in legs and "PUT" in legs)


def nearest_strike(strikes: list[float], target: float) -> float:
    return min(strikes, key=lambda s: (abs(s - target), s))


def quote_map(codes: list[str]) -> dict[str, dict]:
    rows = find_list(cli_json(["snapshot", *codes]), "snapshot_list", "snapshot")
    return {str(pick(r, "code")): r for r in rows if pick(r, "code")}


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


def leg_quote(code: str, today: str, now_et: datetime, quotes: dict | None = None) -> dict:
    quotes = quotes if quotes is not None else quote_map([full(code)])
    row = quotes.get(full(code)) or {}
    if not row:
        return {"error": "missing leg quote"}
    bid, ask = num(pick(row, "bid_price")), num(pick(row, "ask_price"))
    if min(bid, ask) <= 0:
        return {"error": "one-sided leg quote"}
    if not fresh(row, today, now_et):
        return {"error": "stale leg quote"}
    return {"bid": bid, "ask": ask, "mid": round((bid + ask) / 2, 4), "quote": row}


def atm_by_parity(pairs: dict[float, dict], today: str, now_et: datetime,
                  tolerance: float = 1.0) -> dict:
    """The ATM strike among `pairs`: where the call and put mids are closest.

    At the money parity makes call mid - put mid ~ 0 and it grows with the
    distance from the strike, so the smallest |call mid - put mid| is the ATM.
    (Ranking on the parity residual instead is useless: parity holds at every
    strike, and on 2026-11-20 that let DropDrop's pick hop 700 -> 701 -> 685
    while spot moved less than 4 points.)

    Every strike also implies a forward (strike + call mid - put mid). Their
    median is the chain's own forward, and a strike whose implied forward sits
    more than `tolerance` away from it is a broken print and is dropped before
    the pick, so one bad put cannot drag the ATM to the edge of the window.
    """
    if not pairs:
        return {"error": "no paired strikes near the forward"}
    quotes = quote_map([full(pairs[s][k]) for s in pairs for k in ("CALL", "PUT")])
    priced, skipped = {}, []
    for strike in sorted(pairs):
        call = leg_quote(pairs[strike]["CALL"], today, now_et, quotes)
        put = leg_quote(pairs[strike]["PUT"], today, now_et, quotes)
        if "error" in call or "error" in put:
            skipped.append({"strike": strike, "error": call.get("error") or put.get("error")})
            continue
        priced[strike] = {"call": call, "put": put,
                          "forward": strike + call["mid"] - put["mid"]}
    if not priced:
        return {"error": "no two-sided quotes near the forward", "skipped": skipped}

    ordered = sorted(v["forward"] for v in priced.values())
    median = ordered[len(ordered) // 2] if len(ordered) % 2 else (
        ordered[len(ordered) // 2 - 1] + ordered[len(ordered) // 2]) / 2
    clean = {}
    for strike, v in priced.items():
        if abs(v["forward"] - median) <= tolerance:
            clean[strike] = v
        else:
            skipped.append({"strike": strike, "error": "implied forward off the median",
                            "forward": round(v["forward"], 4), "median": round(median, 4)})
    if not clean:
        return {"error": "no consistent quotes near the forward", "skipped": skipped}

    strike = min(clean, key=lambda s: (abs(clean[s]["call"]["mid"] - clean[s]["put"]["mid"]), s))
    call, put = clean[strike]["call"], clean[strike]["put"]
    return {
        "strike": strike,
        "parity_gap": round(abs(call["mid"] - put["mid"]), 4),
        "forward": round(strike + call["mid"] - put["mid"], 4),
        "median_forward": round(median, 4),
        "parity_error": round(abs(strike + call["mid"] - put["mid"] - median), 4),
        "call_code": pairs[strike]["CALL"],
        "put_code": pairs[strike]["PUT"],
        "call_mid": round(call["mid"], 4),
        "put_mid": round(put["mid"], 4),
        "straddle_mid": round(call["mid"] + put["mid"], 4),
        "call_bid": call["bid"],
        "call_ask": call["ask"],
        "put_bid": put["bid"],
        "put_ask": put["ask"],
        "call_quote": call["quote"],
        "put_quote": put["quote"],
        "skipped": skipped,
    }


def atm_sample(today: str, now_et: datetime, anchor: float | None = None) -> dict:
    """Locate the ATM strike and read the straddle at it, using only chain quotes.

    The chain has no index price in it, so the search walks to the money on the
    front month's own quotes: quote a strike, take the forward from parity
    (strike + call mid - put mid), jump to the strike nearest that forward, and
    stop when it no longer moves. The final pick is taken among that strike and
    its two grid neighbours so a bad print cannot jump the series by 15 points.
    """
    strikes = chain_strikes(today)
    if not strikes:
        return {"error": "no SPXW 0DTE strikes for today"}
    k = nearest_strike(strikes, anchor if anchor else strikes[len(strikes) // 2])
    probed = []
    for _ in range(6):
        legs = chain_index(today)[k]
        quotes = quote_map([full(legs["CALL"]), full(legs["PUT"])])
        call = leg_quote(legs["CALL"], today, now_et, quotes)
        put = leg_quote(legs["PUT"], today, now_et, quotes)
        if "error" in call or "error" in put:
            return {"error": call.get("error") or put.get("error"), "strike": k}
        forward = k + call["mid"] - put["mid"]
        probed.append({"strike": k, "forward": round(forward, 4)})
        target = nearest_strike(strikes, forward)
        if target == k:
            break
        k = target
    window = [s for s in strikes if abs(s - k) <= GRID + 1e-9]
    pairs = {s: chain_index(today)[s] for s in window}
    pick = atm_by_parity(pairs, today, now_et)
    if "error" in pick:
        return pick
    pick["search"] = probed
    pick["candidates"] = window
    return pick


def vertical_mid(short_code: str, long_code: str, today: str, now_et: datetime) -> dict:
    short_code, long_code = full(short_code), full(long_code)
    quotes = quote_map([short_code, long_code])
    short, long_ = quotes.get(short_code), quotes.get(long_code)
    if not short or not long_:
        return {"error": "missing leg quote"}
    sm, lm = mid_of(short), mid_of(long_)
    if sm <= 0 or lm <= 0:
        return {"error": "one-sided leg quote"}
    if not (fresh(short, today, now_et) and fresh(long_, today, now_et)):
        return {"error": "stale leg quotes"}
    return {
        "short_mid": round(sm, 4),
        "long_mid": round(lm, 4),
        "mid": round(sm - lm, 4),
        "short_ask": num(pick(short, "ask_price")),
        "short_bid": num(pick(short, "bid_price")),
        "long_bid": num(pick(long_, "bid_price")),
        "long_ask": num(pick(long_, "ask_price")),
    }


# ------------------------------------------------------------------ trigger


def evaluate(mids: list[float | None]) -> dict:
    """Rule 2 on the sample series, evaluated as of the newest sample.

    Consecutive drops are the positive 5-minute changes at the tail of the series.
    The newest sample triggers when the largest drop in that run has two more drops
    after it and both are smaller than it.
    """
    drops: list[float] = []
    idx = len(mids) - 1
    while idx >= 1 and mids[idx] is not None and mids[idx - 1] is not None:
        delta = round(mids[idx - 1] - mids[idx], 4)
        if delta <= 0:
            break
        drops.insert(0, delta)
        idx -= 1
    detail = {"drops": drops, "sample_count": len(mids)}
    if len(drops) < 3:
        detail.update(ok=False, reason="fewer than three consecutive drops")
        return detail
    # The largest drop *so far*: its first occurrence, so a repeat of the same
    # size later in the run counts as "not smaller" and blocks the trigger.
    peak = max(drops)
    peak_at = drops.index(peak)
    after = drops[peak_at + 1:]
    detail.update(peak_drop=peak, peak_index=peak_at, after=after)
    if len(after) < 2:
        detail.update(ok=False, reason="fewer than two drops after the largest")
        return detail
    if not (after[0] < peak and after[1] < peak):
        detail.update(ok=False, reason="a drop after the largest is not smaller than it")
        return detail
    detail.update(ok=True, reason="decelerating decline after the largest drop")
    return detail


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
        out.append(
            {
                "symbol": bare(pick(p, "symbol")),
                "qty": qty,
                "cost": num(pick(p, "cost_price")),
                "last": num(pick(p, "cur_price")),
            }
        )
    return out


def short_contracts_held() -> float:
    return sum(-p["qty"] for p in option_positions() if p["qty"] < 0)


def risk_blocked() -> tuple[bool, str]:
    try:
        state = json.loads(RISK_STATE_PATH.read_text())
    except (OSError, ValueError):
        state = {}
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


def wait_fill(order_id, timeout_s: float) -> dict:
    deadline = time.time() + timeout_s
    st = order_status(order_id)
    while time.time() < deadline and not is_filled(st) and st["status"] != 5:
        time.sleep(1.0)
        st = order_status(order_id)
    return st


def place(side: str, qty: int, code: str, price: float | None, text: str) -> str | None:
    args = ["sim", "order", "place", str(qty), "--symbol", full(code), "--side", side,
            "--market", MARKET, "--account", ACCOUNT]
    if price is None:
        args += ["--type", "market"]
    else:
        args += ["--type", "limit", "--price", f"{round_tick(price):.2f}"]
    args += ["--session", "RTH", "--text", text]
    global ORDERS_TODAY
    try:
        payload = cli_json(args)
    except Exception as exc:  # noqa: BLE001  a refused order must not end the runner
        log("order_rejected", {"symbol": full(code), "side": side, "qty": qty,
                               "price": None if price is None else round_tick(price),
                               "text": text, "error": str(exc)})
        return None
    ORDERS_TODAY += 1
    data = payload.get("data") if isinstance(payload, dict) else None
    order_id = None
    for source in (data, payload):
        if isinstance(source, dict):
            order_id = source.get("order_id") or source.get("orderId") or order_id
    log("order_placed", {"symbol": full(code), "side": side, "qty": qty,
                         "price": None if price is None else round_tick(price),
                         "type": "market" if price is None else "limit",
                         "order": order_id, "text": text})
    return str(order_id) if order_id else None


def cancel(order_id) -> bool:
    try:
        cli_json(["sim", "order", "cancel", str(order_id), "--account", ACCOUNT, "--market", MARKET])
        log("order_canceled", {"order": order_id})
        return True
    except Exception as exc:  # noqa: BLE001
        log("cancel_failed", {"order": order_id, "error": str(exc)})
        return False


def sell_short_with_retry(code: str, contracts: int, limit: float,
                          text: str) -> str | None:
    """Place the short leg, retrying a broker refusal every 10 s for 1 minute.

    A refused SELL leaves the protective long naked, so a refusal is retried
    rather than accepted; an order the broker takes is returned at once and rests
    on the caller's own schedule. None means the window ended with no order.
    """
    started = time.monotonic()
    attempts = 0
    while True:
        if ORDERS_TODAY >= MAX_ORDERS_DAY:
            log("short_retry_budget", {"orders_today": ORDERS_TODAY, "limit": MAX_ORDERS_DAY})
            return None
        attempts += 1
        oid = place("SELL", contracts, code, limit, text)
        elapsed = time.monotonic() - started
        if oid:
            log("short_accepted", {"order": oid, "attempt": attempts, "limit": limit,
                                   "elapsed_s": round(elapsed, 1)})
            return oid
        log("short_retry", {"attempt": attempts, "limit": limit,
                            "elapsed_s": round(elapsed, 1),
                            "remaining_s": round(max(0.0, SHORT_RETRY_WINDOW_S - elapsed), 1)})
        if elapsed + SHORT_RETRY_S >= SHORT_RETRY_WINDOW_S:
            break
        time.sleep(SHORT_RETRY_S)
    log("short_refused", {"attempts": attempts, "limit": limit,
                          "window_s": SHORT_RETRY_WINDOW_S})
    return None


def broker_qty(positions: list[dict], code: str) -> float:
    """Signed broker quantity for one leg; the position endpoint lags a fill."""
    for p in positions:
        if p["symbol"] == bare(code):
            return p["qty"]
    return 0.0


def unwind_long(code: str, qty: int, today: str, reason: str) -> bool:
    """Sell back a protective long whose short leg never filled."""
    left = qty
    for attempt in range(CLOSE_PASSES):
        q = leg_quote(code, today, datetime.now(ET))
        if "error" in q:
            time.sleep(STEP_S)
            continue
        price = round_tick(q["bid"] - TICK * attempt)
        if price <= 0:
            break
        oid = place("SELL", left, code, price, f"DROPDROP {reason} SELL LONG")
        if not oid:
            continue
        st = wait_fill(oid, STEP_S)
        if st["cum"] > 0:
            left -= int(st["cum"])
        if is_filled(st) or left <= 0:
            log("long_unwound", {"symbol": full(code), "qty": qty, "fill": st["avg"]})
            return True
        cancel(oid)
    log("unwind_failed", {"symbol": full(code), "qty": qty})
    return False


# ------------------------------------------------------------------ trade


def entry_guards(state: dict, contracts: int) -> tuple[bool, str]:
    if state.get("halted"):
        return False, f"halted: {state['halted']}"
    blocked, why = risk_blocked()
    if blocked:
        return False, why
    blocked, why = option_book.day_loss_blocked()
    if blocked:
        log("daily_loss_stop", {"reason": why})
        return False, why
    # Other agents may hold their own legs beside this one; the shared guard
    # refuses only orphaned legs, unattributable orders and a full pool.
    return option_book.entry_guards("dropdrop", contracts, int(state.get("orders_today") or 0),
                                    MAX_ORDERS_DAY, orders_needed=6)


def open_credit_vertical(state: dict, atm: dict, contracts: int, today: str,
                         now_et: datetime, execute: bool) -> dict:
    """Sell the ATM call, long the call 15 points above it (long leg first)."""
    short_code = atm["call_code"]
    long_strike = atm["strike"] + WING
    index = chain_index(today)
    legs = index.get(long_strike)
    if not legs or "CALL" not in legs:
        return {"status": "aborted", "reason": f"no call at {long_strike:.0f}"}
    long_code = legs["CALL"]

    quotes = quote_map([full(short_code), full(long_code)])
    short = leg_quote(short_code, today, now_et, quotes)
    long_ = leg_quote(long_code, today, now_et, quotes)
    if "error" in short or "error" in long_:
        return {"status": "aborted", "reason": short.get("error") or long_.get("error")}
    vertical_mid = round(short["mid"] - long_["mid"], 4)
    if vertical_mid <= 0:
        return {"status": "aborted", "reason": f"vertical mid {vertical_mid} is not a credit"}
    credit_target = round_tick(vertical_mid - CREDIT_OFFSET)
    if credit_target <= 0:
        return {"status": "aborted", "reason": "credit target rounds to zero"}

    log("entry_plan", {
        "kind": "credit_vertical", "short": full(short_code), "long": full(long_code),
        "short_strike": atm["strike"], "long_strike": long_strike, "wing": WING,
        "short_mid": short["mid"], "long_mid": long_["mid"], "vertical_mid": vertical_mid,
        "credit_target": credit_target, "contracts": contracts,
        "long_ask": long_["ask"], "short_bid": short["bid"],
    })
    if not execute:
        return {
            "status": "simulated_open", "mode": "dry_run", "kind": "credit_vertical",
            "short": full(short_code), "long": full(long_code), "short_strike": atm["strike"],
            "long_strike": long_strike, "contracts": contracts, "credit_target": credit_target,
            "credit": credit_target, "long_fill": long_["ask"], "short_fill": credit_target + long_["ask"],
            "opened_at": now_et.isoformat(timespec="seconds"),
        }

    long_id, long_fill = None, 0.0
    for attempt in range(3):
        price = round_tick(long_["ask"] + TICK * attempt, "up")
        oid = place("BUY", contracts, long_code, price, "DROPDROP LONG LEG")
        if not oid:
            continue
        st = wait_fill(oid, 20)
        if is_filled(st):
            long_id, long_fill = oid, (st["avg"] or price)
            break
        cancel(oid)
        st = order_status(oid)
        if st["cum"] > 0:
            unwind_long(long_code, int(st["cum"]), today, "PARTIAL LONG")
            return {"status": "aborted", "reason": "long leg partially filled; unwound"}
    if not long_id:
        return {"status": "aborted", "reason": "long leg did not fill"}
    log("leg_filled", {"role": "long", "symbol": full(long_code), "fill": long_fill, "order": long_id})

    # Credit target is a property of the spread, so anchor the short limit on the
    # long fill that actually happened: net credit = short fill - long fill.
    short_limit = round_tick(long_fill + credit_target)
    short_id = sell_short_with_retry(short_code, contracts, short_limit, "DROPDROP SHORT LEG")
    if not short_id:
        sold = unwind_long(long_code, contracts, today, "SHORT REFUSED")
        if not sold:
            state["halted"] = "short refused for 60 s and the long unwind failed"
            save_state(state)
            log("HALT", {"reason": state["halted"], "long": full(long_code)})
        return {"status": "aborted",
                "reason": "short refused for 60 s; long unwound" if sold
                else "short refused for 60 s and the long unwind failed"}

    deadline = datetime.combine(now_et.date(), CANCEL_AT, ET)
    st = order_status(short_id)
    last_log = 0.0
    while datetime.now(ET) < deadline and not is_filled(st) and st["status"] != 5:
        time.sleep(STEP_S)
        st = order_status(short_id)
        if time.time() - last_log >= 60:
            vm = vertical_mid(short_code, long_code, today, datetime.now(ET))
            log("short_resting", {"order": short_id, "limit": short_limit,
                                  "vertical_mid": vm.get("mid"), "error": vm.get("error"),
                                  "cancel_at": f"{CANCEL_AT:%H:%M} ET"})
            last_log = time.time()
    if not is_filled(st):
        cancel(short_id)
        st = order_status(short_id)
        if st["cum"] > 0:
            short_fill = st["avg"] or short_limit
            return {
                "status": "open", "mode": "execute", "kind": "credit_vertical",
                "short": full(short_code), "long": full(long_code),
                "short_strike": atm["strike"], "long_strike": long_strike,
                "contracts": int(st["cum"]), "credit": round(short_fill - long_fill, 4),
                "credit_target": credit_target, "short_fill": short_fill, "long_fill": long_fill,
                "short_order": short_id, "long_order": long_id,
                "opened_at": now_et.isoformat(timespec="seconds"),
                "note": "short partially filled before 15:50",
            }
        sold = unwind_long(long_code, contracts, today, "UNFILLED")
        if not sold:
            state["halted"] = "short unfilled at 15:50 and the long unwind failed"
            save_state(state)
            log("HALT", {"reason": state["halted"], "long": full(long_code)})
        return {"status": "aborted", "reason": "short unfilled at 15:50; long unwound" if sold
                else "short unfilled at 15:50 and the long unwind failed"}

    short_fill = st["avg"] or short_limit
    log("leg_filled", {"role": "short", "symbol": full(short_code), "fill": short_fill, "order": short_id})
    return {
        "status": "open", "mode": "execute", "kind": "credit_vertical",
        "short": full(short_code), "long": full(long_code),
        "short_strike": atm["strike"], "long_strike": long_strike,
        "contracts": contracts, "credit": round(short_fill - long_fill, 4),
        "credit_target": credit_target, "short_fill": short_fill, "long_fill": long_fill,
        "short_order": short_id, "long_order": long_id,
        "opened_at": now_et.isoformat(timespec="seconds"),
    }


def open_debit_vertical(state: dict, atm: dict, contracts: int, today: str,
                        now_et: datetime, execute: bool) -> dict:
    """FOMC day: buy the ATM call, sell the call 40 points above it."""
    long_code = atm["call_code"]
    short_strike = atm["strike"] + FOMC_WING
    index = chain_index(today)
    legs = index.get(short_strike)
    if not legs or "CALL" not in legs:
        return {"status": "aborted", "reason": f"no call at {short_strike:.0f}"}
    short_code = legs["CALL"]

    quotes = quote_map([full(short_code), full(long_code)])
    short = leg_quote(short_code, today, now_et, quotes)
    long_ = leg_quote(long_code, today, now_et, quotes)
    if "error" in short or "error" in long_:
        return {"status": "aborted", "reason": short.get("error") or long_.get("error")}
    vertical_mid = round(long_["mid"] - short["mid"], 4)
    if vertical_mid <= 0:
        return {"status": "aborted", "reason": f"vertical mid {vertical_mid} is not a debit"}
    debit_limit = round_tick(vertical_mid + DEBIT_OFFSET)

    log("entry_plan", {
        "kind": "debit_vertical", "fomc": True, "long": full(long_code), "short": full(short_code),
        "long_strike": atm["strike"], "short_strike": short_strike, "wing": FOMC_WING,
        "long_mid": long_["mid"], "short_mid": short["mid"], "vertical_mid": vertical_mid,
        "debit_limit": debit_limit, "contracts": contracts,
    })
    if not execute:
        return {
            "status": "simulated_open", "mode": "dry_run", "kind": "debit_vertical",
            "short": full(short_code), "long": full(long_code), "short_strike": short_strike,
            "long_strike": atm["strike"], "contracts": contracts, "debit": debit_limit,
            "opened_at": now_et.isoformat(timespec="seconds"),
        }

    long_id, long_fill = None, 0.0
    for attempt in range(3):
        price = round_tick(long_["ask"] + TICK * attempt, "up")
        oid = place("BUY", contracts, long_code, price, "DROPDROP FOMC LONG LEG")
        if not oid:
            continue
        st = wait_fill(oid, 20)
        if is_filled(st):
            long_id, long_fill = oid, (st["avg"] or price)
            break
        cancel(oid)
    if not long_id:
        return {"status": "aborted", "reason": "long leg did not fill"}
    log("leg_filled", {"role": "long", "symbol": full(long_code), "fill": long_fill, "order": long_id})

    # No combo orders exist, so the net-debit limit lives on the short leg:
    # selling it at (long fill - (vertical mid + 0.10)) makes the net debit the
    # target and refuses to chase a worse one.
    short_limit = round_tick(long_fill - debit_limit)
    if short_limit <= 0:
        unwind_long(long_code, contracts, today, "FOMC NO LIMIT")
        return {"status": "aborted", "reason": f"short limit {short_limit} is not a price"}
    short_id = sell_short_with_retry(short_code, contracts, short_limit, "DROPDROP FOMC SHORT LEG")
    if not short_id:
        sold = unwind_long(long_code, contracts, today, "FOMC SHORT REFUSED")
        if not sold:
            state["halted"] = "FOMC short refused for 60 s and the long unwind failed"
            save_state(state)
            log("HALT", {"reason": state["halted"], "long": full(long_code)})
        return {"status": "aborted",
                "reason": "FOMC short refused for 60 s; long unwound" if sold
                else "FOMC short refused for 60 s and the long unwind failed"}
    deadline = datetime.combine(now_et.date(), CANCEL_AT, ET)
    st = order_status(short_id)
    while short_id and datetime.now(ET) < deadline and not is_filled(st) and st["status"] != 5:
        time.sleep(STEP_S)
        st = order_status(short_id)
    if not short_id or (not is_filled(st) and st["cum"] <= 0):
        if short_id:
            cancel(short_id)
        sold = unwind_long(long_code, contracts, today, "FOMC UNFILLED")
        return {"status": "aborted", "reason": "short unfilled at 15:50; long unwound" if sold
                else "short unfilled at 15:50 and the long unwind failed"}

    short_fill = st["avg"] or short_limit
    return {
        "status": "open", "mode": "execute", "kind": "debit_vertical", "fomc": True,
        "short": full(short_code), "long": full(long_code),
        "short_strike": short_strike, "long_strike": atm["strike"],
        "contracts": contracts, "debit": round(long_fill - short_fill, 4),
        "debit_limit": debit_limit, "short_fill": short_fill, "long_fill": long_fill,
        "short_order": short_id, "long_order": long_id,
        "opened_at": now_et.isoformat(timespec="seconds"),
    }


def close_spread(trade: dict, reason: str, today: str, execute: bool) -> bool:
    """Buy back the short first, then sell the long, stepping the limit $0.05 every 2 s.

    Fills are accounted from confirmed order fills, never from the position
    endpoint, which lags a fill. Never sell more than the broker still shows.
    """
    short_code, long_code = trade["short"], trade["long"]
    contracts = int(trade["contracts"])
    if not execute:
        vm = vertical_mid(short_code, long_code, today, datetime.now(ET))
        log("sim_exit", {"reason": reason, "vertical_mid": vm.get("mid"), "error": vm.get("error")})
        return True

    held = option_positions()
    short_left = int(min(contracts, max(0.0, -broker_qty(held, short_code))))
    if short_left > 0:
        q = leg_quote(short_code, today, datetime.now(ET))
        if "error" in q:
            log("close_quote_error", {"leg": "short", **q})
            return False
        price = round_tick(q["ask"], "up")
        ok = False
        for attempt in range(CLOSE_PASSES):
            oid = place("BUY", short_left, short_code, price, f"DROPDROP {reason} BUYBACK")
            if oid:
                st = wait_fill(oid, STEP_S)
                if st["cum"] > 0:
                    short_left = max(0, short_left - int(st["cum"]))
                if is_filled(st) or short_left <= 0:
                    ok = True
                    log("leg_closed", {"role": "short", "fill": st["avg"],
                                       "price": price, "attempt": attempt})
                    break
                cancel(oid)
            price = round_tick(price + TICK, "up")
        if not ok:
            log("short_close_failed", {"left": short_left, "last_limit": price})
            return False

    long_left = int(min(contracts, max(0.0, broker_qty(held, long_code))))
    if long_left > 0:
        q = leg_quote(long_code, today, datetime.now(ET))
        if "error" in q:
            log("close_quote_error", {"leg": "long", **q})
            return False
        price = round_tick(q["bid"], "down")
        for attempt in range(CLOSE_PASSES):
            if price <= 0:
                break
            oid = place("SELL", long_left, long_code, price, f"DROPDROP {reason} SELL LONG")
            if oid:
                st = wait_fill(oid, STEP_S)
                if st["cum"] > 0:
                    long_left = max(0, long_left - int(st["cum"]))
                if is_filled(st) or long_left <= 0:
                    log("leg_closed", {"role": "long", "fill": st["avg"],
                                       "price": price, "attempt": attempt})
                    break
                cancel(oid)
            price = round_tick(price - TICK, "down")
        if long_left > 0:
            log("long_close_failed", {"left": long_left, "last_limit": price})
            return False

    flat = not option_positions()
    log("spread_closed" if flat else "broker_still_shows_position", {"reason": reason})
    return flat


# ------------------------------------------------------------------ manage


def manage(state: dict, today: str, execute: bool) -> None:
    """Hold the stop (credit vertical only) until cash settlement at 16:00 ET."""
    trade = state.get("trade") or {}
    fomc = bool(trade.get("fomc"))
    credit = num(trade.get("credit"))
    stop_level = round_tick(credit + STOP_ADD, "up") if not fomc else None
    log("manage_start", {"credit": credit, "stop_level": stop_level,
                         "settles_at": "16:00 ET", "stop": not fomc})

    last_log = 0.0
    while True:
        now = datetime.now(ET)
        if not in_rth(now):
            break
        if not fomc:
            vm = vertical_mid(trade["short"], trade["long"], today, now)
            if "error" in vm:
                log("manage_quote_error", vm)
                time.sleep(STOP_POLL_S * 2)
                continue
            if time.time() - last_log >= 60:
                log("manage_tick", {"vertical_mid": vm["mid"], "stop_level": stop_level,
                                    "pnl": round((credit - vm["mid"]) * 100 * int(trade["contracts"]), 2)})
                last_log = time.time()
            if vm["mid"] >= stop_level:
                log("stop_triggered", {"vertical_mid": vm["mid"], "stop_level": stop_level})
                flat = close_spread(trade, "STOP", today, execute)
                trade.update(status="closed" if flat else "not_flat", exit_reason="stop",
                             closed_at=now.isoformat(timespec="seconds"))
                state["trade"] = trade
                save_state(state)
                return
        time.sleep(STOP_POLL_S)

    # RTH is over: SPXW cash-settles, so there is nothing to close. Watch for it.
    if not execute:
        return
    log("settlement_window", {"trade": {"short": trade.get("short"), "long": trade.get("long"),
                                         "contracts": trade.get("contracts")}})
    deadline = time.time() + SETTLE_WINDOW_S
    while time.time() < deadline:
        left = option_positions()
        if not left:
            trade.update(status="settled", settled_at=datetime.now(ET).isoformat(timespec="seconds"),
                         exit_reason=trade.get("exit_reason") or "cash_settlement")
            state["trade"] = trade
            save_state(state)
            log("settled", {"short": trade.get("short"), "long": trade.get("long")})
            return
        time.sleep(SETTLE_POLL_S)
    log("settlement_pending", {"positions": option_positions(),
                               "detail": "legs still shown after the close; state kept open so the book stays attributed"})
    save_state(state)


# ------------------------------------------------------------------ day loop


def sample_now(today: str, label: str, anchor: float | None) -> dict | None:
    now = datetime.now(ET)
    try:
        atm = atm_sample(today, now, anchor)
        if "error" in atm:
            log("sample_error", {"label": label, "reason": atm["error"],
                                 **{k: atm[k] for k in ("strike",) if k in atm}})
            return None
    except Exception as exc:  # noqa: BLE001
        log("sample_error", {"label": label, "reason": str(exc)[:300]})
        return None

    log("sample", {
        "label": label,
        "strike": atm["strike"],
        "call_mid": atm["call_mid"],
        "put_mid": atm["put_mid"],
        "straddle_mid": atm["straddle_mid"],
        "forward": atm["forward"],
        "parity_gap": atm["parity_gap"],
        "call": full(atm["call_code"]),
        "put": full(atm["put_code"]),
        "candidates": atm.get("candidates"),
        "search": atm.get("search"),
    })
    return atm


def wait_for(target: dtime) -> None:
    while True:
        now = datetime.now(ET)
        if now.time() >= target or now.weekday() >= 5:
            return
        remaining = (datetime.combine(now.date(), target, ET) - now).total_seconds()
        time.sleep(max(0.5, min(20.0, remaining)))


def run_day(args) -> int:
    now_et = datetime.now(ET)
    today = now_et.strftime("%Y-%m-%d")
    state = load_state(today)
    global ORDERS_TODAY
    ORDERS_TODAY = int(state.get("orders_today") or 0)

    if now_et.weekday() >= 5:
        log("weekend", {"date": today})
        return 0

    trade = state.get("trade") or {}
    if str(trade.get("status", "")).startswith("open"):
        log("resume_open_trade", {"trade": trade})
        if not in_rth(now_et):
            log("OUTSIDE_RTH_POSITION_OPEN", {"time": now_et.isoformat(timespec="seconds"),
                                              "trade": trade, "rth": "09:30-16:00 ET"})
            state["halted"] = "open DropDrop position outside RTH; cash settlement still applies"
            save_state(state)
            return 1
        manage(state, today, args.execute)
        return 0
    if state.get("triggered") and not trade:
        if block_on_recorded_trigger(state, args.execute):
            log("already_triggered_no_trade", {"trigger": state.get("trigger")})
            return 0
        # A dry-run record must never stop a live run from entering.
        log("dry_run_trigger_cleared", {"trigger": state.get("trigger")})
        state["triggered"] = False
        state["trigger"] = None
        save_state(state)

    if not in_rth(now_et):
        target = premarket_target(now_et)
        if target is None:
            log("outside_rth", {"time": now_et.isoformat(timespec="seconds"), "rth": "09:30-16:00 ET",
                                "detail": "DropDrop runs and trades in the regular session only; exiting"})
            return 0
        # The 03:58 ET launch lands here: sleep until the bell instead of dying early.
        log("waiting_for_rth", {"until": target.isoformat(timespec="seconds"),
                                "seconds": round((target - now_et).total_seconds())})
        while datetime.now(ET) < target:
            time.sleep(min(60, max(1, (target - datetime.now(ET)).total_seconds())))
        now_et, today = datetime.now(ET), datetime.now(ET).strftime("%Y-%m-%d")

    # A quote outage at the bell must not end the day (2026-11-19 DNS failure).
    first_h, first_m = (int(x) for x in SAMPLE_CLOCK[0].split(":"))
    while True:
        try:
            strikes = chain_strikes(today)
            break
        except Exception as exc:
            now = datetime.now(ET)
            if now.weekday() >= 5 or now.time() >= dtime(first_h, first_m):
                log("chain_failed", {"date": today, "error": str(exc)[:400],
                                     "detail": "no chain before the first sample; standing the day down"})
                return 1
            log("chain_retry", {"date": today, "error": str(exc)[:200], "retry_in": 60})
            time.sleep(60)
            today = datetime.now(ET).strftime("%Y-%m-%d")
    if not strikes:
        log("no_expiry", {"date": today, "detail": f"no {ROOT} 0DTE contract today"})
        return 0

    log("session_ready", {"date": today, "root": ROOT, "strikes": len(strikes),
                          "fomc": is_fomc_day(today), "sample_clock": SAMPLE_CLOCK})

    anchor = None
    for label in SAMPLE_CLOCK:
        hour, minute = (int(x) for x in label.split(":"))
        target = dtime(hour, minute)
        if any(sample["label"] == label for sample in state["samples"]):
            continue
        now = datetime.now(ET)
        if now.time() > target and (now - datetime.combine(now.date(), target, ET)).total_seconds() > 90:
            log("sample_missed", {"label": label, "time": now.isoformat(timespec="seconds")})
            continue
        wait_for(target)
        if datetime.now(ET).weekday() >= 5:
            log("weekend", {"date": today})
            return 0
        atm = sample_now(today, label, anchor)
        if atm:
            anchor = atm["strike"]
        state["samples"].append({"label": label,
                                 "mid": atm["straddle_mid"] if atm else None,
                                 "strike": atm["strike"] if atm else None,
                                 "forward": atm["forward"] if atm else None})
        save_state(state)
        verdict = evaluate([s["mid"] for s in state["samples"]])
        log("trigger_eval", {"label": label, **verdict})
        if not verdict["ok"]:
            continue

        state["triggered"] = True
        state["trigger"] = {"label": label, "mode": "execute" if args.execute else "dry_run",
                            **{k: v for k, v in verdict.items() if k != "ok"}}
        save_state(state)
        allowed, why = entry_guards(state, args.contracts)
        if not allowed:
            log("entry_refused", {"reason": why})
            save_state(state)
            return 0

        fomc = is_fomc_day(today)
        log("entry_start", {"contracts": args.contracts, "strike": atm["strike"],
                            "kind": "debit_vertical" if fomc else "credit_vertical",
                            "wing": FOMC_WING if fomc else WING})
        opener = open_debit_vertical if fomc else open_credit_vertical
        try:
            trade = opener(state, atm, args.contracts, today, datetime.now(ET), args.execute)
        except Exception as exc:  # noqa: BLE001
            log("entry_error", {"error": str(exc), "positions": option_positions()})
            state["trade"] = {"status": "aborted", "reason": f"exception: {exc}"}
            state["halted"] = "entry raised an exception; review before the next session"
            save_state(state)
            return 1
        log("entry_result", trade)
        state["trade"] = trade
        save_state(state)
        if not str(trade.get("status", "")).startswith(("open", "simulated_open")):
            return 0
        try:
            manage(state, today, args.execute)
        except Exception as exc:  # noqa: BLE001
            log("manage_error", {"error": str(exc), "trade": trade, "positions": option_positions()})
            state["halted"] = "manage loop raised; the legs are cash-settled at the close"
            save_state(state)
            return 1
        return 0

    log("no_trigger", {"samples": [s["mid"] for s in state["samples"]]})
    save_state(state)
    return 0


def check() -> int:
    now_et = datetime.now(ET)
    today = now_et.strftime("%Y-%m-%d")
    strikes = chain_strikes(today)
    print(f"now        {now_et:%Y-%m-%d %H:%M:%S} ET")
    print(f"root       {ROOT} 0DTE only (PM-settled); strikes {len(strikes)}"
          + (f", {strikes[0]:.0f}-{strikes[-1]:.0f}" if strikes else ""))
    atm = atm_sample(today, now_et)
    print(f"atm        {atm}")
    print(f"fomc day   {is_fomc_day(today)}")
    print(f"short pool {short_contracts_held():.0f}/{MAX_SHORT_CONTRACTS}")
    print(f"positions  {option_positions()}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="DropDrop SPXW 0DTE credit vertical (account 5829806)")
    parser.add_argument("--execute", action="store_true", help="place paper orders; default is dry-run")
    parser.add_argument("--check", action="store_true", help="one read-only sample and exit")
    parser.add_argument("--contracts", type=int, default=CONTRACTS_DEFAULT,
                        help="spread contracts (default 1, capped by the 5-short pool)")
    args = parser.parse_args()
    args.contracts = max(1, min(args.contracts, MAX_SHORT_CONTRACTS))

    if args.check:
        return check()
    log("start", {"mode": "execute" if args.execute else "dry_run", "contracts": args.contracts,
                  "account": ACCOUNT, "instrument": f"{ROOT} 0DTE", "chain": CHAIN_UNDERLYING,
                  "samples": SAMPLE_CLOCK, "fomc": is_fomc_day(datetime.now(ET).strftime("%Y-%m-%d"))})
    return run_day(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)

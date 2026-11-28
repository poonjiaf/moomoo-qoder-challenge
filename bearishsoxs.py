#!/usr/bin/env python3
"""BearishSOXS — SOXS long scalper driven by SOXX 10-second buckets (account 5829806).

Signal (10-second SOXX buckets): same rules as Bearish, different index proxy.
  A: 5 consecutive bucket decreases.
  B: >=10 consecutive increases, then 3 consecutive decreases.

Each group: up to 5 buys x 8 SOXS shares (40 max): entry on the A or B trigger,
then adds on falling buckets 6, 9, 12, and 15. 3 groups per ET day (15 buys max).
Exit on 1 increase or 2 consecutive non-down buckets. No entries after 19:40 ET,
flat by 19:50 ET.

Default is dry-run; paper orders require --execute. Never trades outside
04:00-20:00 ET on weekdays, never while risk_guard is paused/liquidated, never
overnight, never over 5% of equity.

Usage:
    python3 bearishsoxs.py --once                 # one evaluation, dry-run
    python3 bearishsoxs.py --execute              # live paper loop until 20:00 ET
    python3 bearishsoxs.py --execute --until 16:00
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ACCOUNT = "5829806"
SIGNAL = "US.SOXX"
TRADE = "US.SOXS"
LOT = 8
MAX_LOTS = 5
MAX_GROUPS = 3
MAX_BUYS_DAY = MAX_LOTS * MAX_GROUPS
TRIGGER_STREAK = 5
B_TRIGGER = 3
ADD_EVERY = 3
PRECURSOR_RUN = 10
ORDER_CONFIRM_S = 15
MAX_ORDERS_MIN = 4
MAX_ORDERS_RUNNER_DAY = 40
MISMATCH_HALT_S = 20
MIN_MOVE = 0.10  # 10 cents of SOXX: smaller 1-minute changes count as flat
FLATTEN_HHMM = (19, 50)
LAST_ENTRY_HHMM = (19, 40)
MIDDAY_FLATTEN_HHMM = (15, 55)  # first zero of the day: the whole group is sold
MIDDAY_PAUSE_HHMM = (15, 45)  # no new entries from here until RTH closes
MIDDAY_RESUME_HHMM = (16, 0)  # entries re-arm with the postmarket session
HALF_DAYS = {"2026-11-27"}  # early close 13:00 ET: flat before the bell, never postmarket
HALF_DAY_ENTRY_STOP_HHMM = (12, 30)  # last entry on a half day
HALF_DAY_FLATTEN_HHMM = (12, 55)     # whole group sold 5 minutes before the early close
HALF_DAY_CLOSE_HHMM = (13, 0)
SESSION_START = (4, 0)
SESSION_END = (20, 0)
MAX_POSITION_PCT = 0.05
MAX_BUY_PCT = 0.005  # per-buy notional cap: 0.5% of equity (5 buys = 2.5%)
MAX_CONCURRENT = 10
MAX_GROSS_PCT = 0.38  # webinar ceiling: 35-38% target under the 40% limit; current lots keep deployment near 25%
STOP_LOSS_PCT = 0.03  # the only exit: 3% trail under the group high (owner, 2026-11-20)
QUOTE_KEYS = ("last_price", "bid_price", "pre_price", "after_price",
              "overnight_price", "prev_close_price")
DAILY_LOSS_PCT = 0.15  # -15% of equity stops the day (owner, 2026-11-20; was 5%)
BUCKET_MS = 60_000  # 1-minute buckets: Rule A spans 5 minutes, Rule B 10 minutes + 3
GAP_RESET_SECONDS = 90  # a single missed 1-minute bucket must not erase a trend
MAX_BUCKET_AGE_MS = 180_000  # drop prints older than 3 min so a stale bucket is never replayed
TICK_COUNT = 750  # SOXX prints are thinner than SPY; 750 covers the recent window

ET = ZoneInfo("America/New_York")
SGT = ZoneInfo("Asia/Singapore")

BASE_DIR = Path(__file__).resolve().parent
STATE_PATH = BASE_DIR / "state" / "bearishsoxs_state.json"
EVENTS_PATH = BASE_DIR / "state" / "bearishsoxs_events.jsonl"
RISK_STATE_PATH = BASE_DIR / "state" / "risk_state.json"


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


def minutes_now(now_et: datetime) -> int:
    return now_et.hour * 60 + now_et.minute


def in_session(now_et: datetime) -> bool:
    if now_et.weekday() >= 5:
        return False
    return SESSION_START[0] * 60 + SESSION_START[1] <= minutes_now(now_et) < SESSION_END[0] * 60 + SESSION_END[1]


def past(now_et: datetime, hhmm: tuple[int, int]) -> bool:
    return minutes_now(now_et) >= hhmm[0] * 60 + hhmm[1]


def is_half_day(now_et: datetime) -> bool:
    return now_et.strftime("%Y-%m-%d") in HALF_DAYS


def entries_paused(now_et: datetime) -> bool:
    if is_half_day(now_et):
        return past(now_et, HALF_DAY_ENTRY_STOP_HHMM)
    minutes = minutes_now(now_et)
    return (MIDDAY_PAUSE_HHMM[0] * 60 + MIDDAY_PAUSE_HHMM[1]
            <= minutes < MIDDAY_RESUME_HHMM[0] * 60 + MIDDAY_RESUME_HHMM[1])


def midday_flush_due(now_et: datetime, state: dict) -> bool:
    if is_half_day(now_et):
        return (past(now_et, HALF_DAY_FLATTEN_HHMM)
                and (state.get("qty") or 0) > 0 and not state.get("exit_requested"))
    return (past(now_et, MIDDAY_FLATTEN_HHMM) and not past(now_et, MIDDAY_RESUME_HHMM)
            and (state.get("qty") or 0) > 0 and not state.get("exit_requested"))


def session_flag(now_et: datetime) -> str:
    if is_half_day(now_et):
        return "RTH" if (9, 30) <= (now_et.hour, now_et.minute) < HALF_DAY_CLOSE_HHMM else "EXTENDED"
    return "RTH" if (9, 30) <= (now_et.hour, now_et.minute) < (16, 0) else "EXTENDED"


def tick_period(now_et: datetime) -> str:
    minutes = minutes_now(now_et)
    if minutes < 9 * 60 + 30:
        return "BEFORE"
    if minutes < 16 * 60:
        return "NORMAL"
    return "AFTER"


def default_state() -> dict:
    return {
        "date_et": None,
        "groups_used": 0,
        "buys_today": 0,
        "in_group": False,
        "lots": 0,
        "qty": 0,
        "avg_cost": 0.0,
        "trail_high": 0.0,
        "up_streak": 0,
        "down_streak": 0,
        "non_down_streak": 0,
        "last_up_run": 0,
        "last_price": None,
        "last_bucket_ts": 0,
        "exit_requested": False,
        "last_exit_reason": None,
        "halted": None,
        "day_start_equity": None,
        "order_times": [],
        "orders_today": 0,
        "sells_in_group": 0,
        "last_buy_bucket": 0,
        "last_fill_ms": 0,
        "mismatch_since": None,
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
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_PATH)


def log_event(event: str, payload: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {"ts_sgt": datetime.now(SGT).isoformat(timespec="seconds"), "event": event, **payload}
    with EVENTS_PATH.open("a") as handle:
        handle.write(json.dumps(record, default=str) + "\n")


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


def account_health() -> tuple[float, float]:
    funds = cli_json(["sim", "account", "funds", "--account", ACCOUNT])
    equity = num(pick(funds, "total_asset", "totalAsset"))
    pnl = num(pick(funds, "unrealized_profit", "unrealizedProfit")) + num(
        pick(funds, "realized_profit", "realizedProfit")
    )
    return equity, pnl


def order_report(order_id) -> tuple[str, float]:
    """Fill status of a tracked order; a missing or unreadable order counts as working."""
    try:
        rows = find_list(cli_json(["sim", "order", "list", "--account", ACCOUNT, "--market", "US"]), "orders")
    except Exception:  # noqa: BLE001
        return "unknown", 0.0
    for o in rows:
        if str(pick(o, "order_id", "orderId")) == str(order_id):
            qty = num(pick(o, "qty"))
            cum = num(pick(o, "cum_qty", "cumQty"))
            if qty > 0 and cum >= qty:
                return "filled", cum
            try:
                status = int(pick(o, "status"))
            except (TypeError, ValueError):
                return "unknown", cum
            if status == 5:
                return "canceled", cum
            return "working", cum
    return "gone", 0.0


def working_orders() -> list[dict]:
    """Live orders for the traded symbol; an unreadable list counts as one blocking order."""
    try:
        rows = find_list(cli_json(["sim", "order", "list", "--account", ACCOUNT, "--market", "US"]), "orders")
    except Exception:  # noqa: BLE001
        return [{"side": "unknown", "qty": 0.0, "cum": 0.0}]
    live = []
    for o in rows:
        if not same_symbol(pick(o, "symbol", "code")):
            continue
        qty = num(pick(o, "qty"))
        cum = num(pick(o, "cum_qty", "cumQty"))
        if qty > 0 and cum >= qty:
            continue
        try:
            status = int(pick(o, "status"))
        except (TypeError, ValueError):
            status = None
        if status is not None and status not in (1, 2, 3):
            continue
        live.append({"side": "sell" if str(pick(o, "side")) == "2" else "buy", "qty": qty, "cum": cum})
    return live


def confirm_order(order_id: str, timeout: int = ORDER_CONFIRM_S) -> tuple[str, float]:
    """Poll a just-placed order to a terminal state; returns (status, cum_qty)."""
    deadline = time.time() + timeout
    status, filled = "unknown", 0.0
    while time.time() < deadline:
        status, filled = order_report(order_id)
        if status in ("filled", "canceled", "gone"):
            return status, filled
        time.sleep(2)
    return status, filled


def order_allowed(state: dict, now_et: datetime) -> tuple[bool, str | None]:
    """Circuit breakers: daily cap and burst rate."""
    if int(state.get("orders_today") or 0) >= MAX_ORDERS_RUNNER_DAY:
        return False, f"daily order cap {MAX_ORDERS_RUNNER_DAY} reached"
    now_ms = int(now_et.timestamp() * 1000)
    times = [int(t) for t in (state.get("order_times") or []) if now_ms - int(t) < 60_000]
    state["order_times"] = times
    if len(times) >= MAX_ORDERS_MIN:
        return False, f"order rate {len(times)} in 60s"
    return True, None


def note_order(state: dict, now_et: datetime) -> None:
    state["orders_today"] = int(state.get("orders_today") or 0) + 1
    times = [int(t) for t in (state.get("order_times") or [])]
    times.append(int(now_et.timestamp() * 1000))
    state["order_times"] = times[-20:]


def same_symbol(value, target: str = TRADE) -> bool:
    """Compare broker symbols (bare or MARKET.CODE) with the traded symbol."""
    return str(value or "").split(".")[-1] == target.split(".")[-1]


def position_qty() -> float:
    rows = find_list(cli_json(["sim", "position", "--account", ACCOUNT, "--market", "US"]), "positions")
    for p in rows:
        if same_symbol(pick(p, "symbol", "code")):
            return num(pick(p, "qty", "quantity"))
    return 0.0


def position_info() -> tuple[float, float]:
    """Qty and average cost of the traded symbol, from the account position."""
    rows = find_list(cli_json(["sim", "position", "--account", ACCOUNT, "--market", "US"]), "positions")
    for p in rows:
        if same_symbol(pick(p, "symbol", "code")):
            return num(pick(p, "qty", "quantity")), num(pick(p, "cost_price", "costPrice"))
    return 0.0, 0.0


def buy_qty(price: float, equity: float) -> int:
    """Shares for one buy: the standard lot, capped at 0.5% of equity."""
    if price <= 0 or equity <= 0:
        return 0
    return min(LOT, int(equity * MAX_BUY_PCT // price))


def account_positions() -> tuple[int, float] | None:
    """Count and gross market value of non-zero positions across the whole account."""
    try:
        rows = find_list(cli_json(["sim", "position", "--account", ACCOUNT, "--market", "US"]), "positions")
    except Exception as exc:  # noqa: BLE001
        log_event("position_check_error", {"error": str(exc)})
        return None
    live = [p for p in rows if abs(num(pick(p, "qty", "quantity"))) > 0]
    gross = sum(
        abs(num(pick(p, "market_val", "marketVal")))
        or abs(num(pick(p, "qty", "quantity"))) * num(pick(p, "cost_price", "costPrice"))
        for p in live
    )
    return len(live), gross


def can_open_new_position(state: dict, equity: float, notional: float) -> tuple[bool, str]:
    if int(state.get("qty") or 0) > 0:
        return True, ""
    snap = account_positions()
    if snap is None:
        return False, "position count unavailable"
    count, gross = snap
    if count >= MAX_CONCURRENT:
        return False, f"{count} concurrent positions already open"
    if equity > 0 and gross + notional > equity * MAX_GROSS_PCT:
        return False, f"gross exposure {gross + notional:,.0f} would breach the {MAX_GROSS_PCT:.0%} cap"
    return True, ""


def quote(symbol: str) -> dict:
    rows = find_list(cli_json(["snapshot", symbol]), "snapshot", "snapshot_list")
    return rows[0] if rows else {}


def recent_buckets(now_et: datetime) -> list[tuple[int, float]]:
    # 1-minute bars, not prints: at ~62 SPY prints/s the newest 750 prints covered 12 s,
    # so no closed bucket ever entered the window and the runner saw no signal.
    period = tick_period(now_et)
    ext = "0" if period == "NORMAL" else "1"
    payload = cli_json(["kline", SIGNAL, "--ktype", "1", "--num", str(min(370, TICK_COUNT)),
                        "--extended-time", ext])
    body = payload.get("data", payload) if isinstance(payload, dict) else payload
    buckets: dict[int, float] = {}
    for bar in find_list(body, "kline_list"):
        ts = num(pick(bar, "time_key", "time"))
        price = num(pick(bar, "close_price", "close"))
        if ts <= 0 or price <= 0:
            continue
        buckets[int(ts // BUCKET_MS * BUCKET_MS)] = price
    return sorted(buckets.items())


def place(side: str, qty: int, price: float, now_et: datetime, text: str) -> dict:
    return cli_json(
        [
            "sim", "order", side, TRADE, str(qty),
            "--account", ACCOUNT, "--market", "US",
            "--type", "limit", "--price", f"{price:.2f}",
            "--session", session_flag(now_et),
            "--text", text,
        ]
    )


def buy_price() -> float:
    q = quote(TRADE)
    ask = num(pick(q, "ask_price"))
    last = num(pick(q, "last_price"))
    if ask > 0:
        return round(ask, 2)
    return round(last * 1.001, 2) if last > 0 else 0.0


def sell_price() -> float:
    q = quote(TRADE)
    bid = num(pick(q, "bid_price"))
    last = num(pick(q, "last_price"))
    if bid > 0:
        return round(bid, 2)
    return round(last * 0.999, 2) if last > 0 else 0.0


def trail_stop(state: dict, price: float) -> float:
    """Trailing stop: STOP_LOSS_PCT under the highest price since the group opened.

    `trail_high` ratchets up with the live price and is seeded from the group's
    average entry (the broker's cost after a restart), so a group that never
    trades above its entry still carries a STOP_LOSS_PCT-below-entry floor.
    Returns 0.0 when the quote is missing, so an outage cannot fire the stop.
    """
    if price <= 0:
        return 0.0
    high = num(state.get("trail_high")) or num(state.get("avg_cost"))
    if high <= 0:
        return 0.0
    if price > high:
        high = price
    state["trail_high"] = high
    return round(high * (1 - STOP_LOSS_PCT), 4)


def trade_last(now_et=None, detail=None) -> float:
    """Price the stop compares against, read from the session that is trading.

    The bucket price is the signal symbol (SPY/SOXX), never comparable to the
    traded symbol's cost basis, so the stop must read its own quote. Outside
    RTH the snapshot's last_price stays on the previous RTH close until the
    next regular print (2026-11-18 premarket: last 51.81 vs pre 53.23), so read
    the session's own print there. In RTH the bid is read first: it is the
    price the exit actually sells at, and it is live from the opening bell.
    """
    try:
        q = quote(TRADE)
    except Exception:  # noqa: BLE001
        return 0.0
    if detail is not None:
        for key in QUOTE_KEYS:
            detail[key] = q.get(key)
    minutes = minutes_now(now_et or datetime.now(ET))
    if minutes < 4 * 60:
        keys = ("overnight_price", "after_price", "bid_price", "last_price")
    elif minutes < 9 * 60 + 30:
        keys = ("pre_price", "overnight_price", "bid_price", "last_price")
    elif minutes < 16 * 60:
        keys = ("bid_price", "last_price")
    else:
        keys = ("after_price", "overnight_price", "bid_price", "last_price")
    for key in keys:
        value = num(pick(q, key))
        if value > 0:
            return value
    return 0.0


def reset_daily(state: dict, now_et: datetime) -> None:
    today = now_et.strftime("%Y-%m-%d")
    if state.get("date_et") != today:
        state.update(default_state())
        state["date_et"] = today


def step_bucket(state: dict, price: float, ts: int, allow_entries: bool, trade_price: float = 0.0, trade_detail=None) -> list[dict]:
    """Advance the 10s state machine by one closed bucket. Mutates state."""
    prev = state.get("last_price")
    last_ts = int(state.get("last_bucket_ts") or 0)

    if prev is None or (ts - last_ts) > GAP_RESET_SECONDS * 1000:
        state.update(
            up_streak=0,
            down_streak=0,
            non_down_streak=0,
            last_up_run=0,
            last_price=price,
            last_bucket_ts=ts,
        )
        log_event("bucket", {"ts": ts, "price": price, "delta": None, "class": "reset"})
        return []

    state["last_price"] = price
    state["last_bucket_ts"] = ts
    delta = round(price - prev, 2)  # prices are quoted in cents; kill float dust before the deadband test
    moved = "down" if delta <= -MIN_MOVE else "up" if delta >= MIN_MOVE else "flat"
    log_event("bucket", {"ts": ts, "price": price, "delta": round(delta, 4), "class": moved})
    intents: list[dict] = []

    if moved == "down":
        if int(state.get("up_streak") or 0) > 0:
            state["last_up_run"] = int(state.get("up_streak") or 0)
        state["down_streak"] = int(state.get("down_streak") or 0) + 1
        state["up_streak"] = 0
        state["non_down_streak"] = 0
    elif moved == "up":
        state["up_streak"] = int(state.get("up_streak") or 0) + 1
        state["down_streak"] = 0
        state["non_down_streak"] = int(state.get("non_down_streak") or 0) + 1
        state["last_up_run"] = 0  # Rule B needs the 10-rise run directly before the 3 falls
    else:
        state["up_streak"] = 0
        state["down_streak"] = 0
        state["non_down_streak"] = int(state.get("non_down_streak") or 0) + 1
        state["last_up_run"] = 0

    down = int(state.get("down_streak") or 0)

    if state.get("in_group"):
        if state.get("exit_requested"):
            return intents
        stop_px = trail_stop(state, trade_price)
        if stop_px > 0 and trade_price <= stop_px:
            state["exit_requested"] = True
            high = num(state.get("trail_high"))
            state["last_exit_reason"] = f"trail {STOP_LOSS_PCT:.0%} ({trade_price:.2f} vs high {high:.2f})"
            log_event("stop_loss", {"price": trade_price, "trail_high": high, "stop": stop_px,
                                    "avg_cost": num(state.get("avg_cost")), "quote": trade_detail or {}})
            intents.append({"action": "sell", "reason": state["last_exit_reason"]})
            return intents
        if moved == "down" and down % ADD_EVERY == 0 and int(state.get("lots") or 0) < MAX_LOTS:
            intents.append({"action": "buy", "setup": setup_label(state)})
    elif allow_entries and int(state.get("groups_used") or 0) < MAX_GROUPS and entry_signal(state):
        state["in_group"] = True
        state["lots"] = 0
        state["sells_in_group"] = 0
        state["groups_used"] = int(state.get("groups_used") or 0) + 1
        intents.append({"action": "buy", "setup": setup_label(state)})

    return intents


def entry_signal(state: dict) -> bool:
    down = int(state.get("down_streak") or 0)
    if down >= TRIGGER_STREAK:
        return True
    return down >= B_TRIGGER and int(state.get("last_up_run") or 0) >= PRECURSOR_RUN


def setup_label(state: dict) -> str:
    return "B" if int(state.get("last_up_run") or 0) >= PRECURSOR_RUN else "A"


def main() -> int:
    parser = argparse.ArgumentParser(description="BearishSOXS SOXS scalper (paper 5829806)")
    parser.add_argument("--execute", action="store_true", help="place paper orders (default dry-run)")
    parser.add_argument("--once", action="store_true", help="one evaluation then exit")
    parser.add_argument("--poll", type=int, default=15, help="seconds between tick polls (min 5)")
    parser.add_argument("--until", default="20:00", help="stop time ET, HH:MM")
    args = parser.parse_args()

    execute = args.execute
    poll = max(5, args.poll)
    try:
        hh, mm = [int(x) for x in args.until.split(":")]
        stop_at = (hh, mm)
    except ValueError:
        print("bad --until, expected HH:MM", file=sys.stderr)
        return 1

    state = load_state()
    processed = int(state.get("last_bucket_ts") or 0)
    equity, pnl, last_health = 0.0, 0.0, None
    last_sync = None
    mode = "EXECUTE" if execute else "DRY-RUN"

    reset_daily(state, datetime.now(ET))
    if execute and execute_mode_adopt(state):
        save_state(state)

    print(f"BEARISHSOXS {mode} — {datetime.now(SGT).strftime('%Y-%m-%d %H:%M')} SGT / {datetime.now(ET).strftime('%H:%M')} ET")
    log_event("start", {"mode": mode, "until": args.until, "state": state})

    def sell_out(now_et: datetime) -> bool:
        qty = int(state.get("qty") or 0)
        if qty <= 0:
            return True
        tracked = state.get("sell_order_id")
        if tracked:
            status, filled = order_report(tracked)
            if status in ("working", "unknown"):
                return False  # never stack a second sell behind a live one
            state["sell_order_id"] = None
            qty = max(0, qty - int(filled))
            state["qty"] = qty
            if qty <= 0:
                state.update(in_group=False, lots=0, exit_requested=False, last_exit_reason=None,
                             avg_cost=0, trail_high=0, down_streak=0, sell_order_id=None, sells_in_group=0)
                save_state(state)
                return True
        price = sell_price()
        if price <= 0:
            return False
        if execute:
            if any(o["side"] == "sell" for o in working_orders()):
                return False  # a sell is already live; never stack
            allowed, why_order = order_allowed(state, now_et)
            if not allowed:
                state["halted"] = why_order
                log_event("halted", {"reason": why_order})
                cancel_working()
                save_state(state)
                return False
            if int(state.get("sells_in_group") or 0) >= 1:
                state["halted"] = "second exit sell in one group"
                log_event("halted", {"reason": state["halted"]})
                save_state(state)
                return False
            try:
                res = place("sell", qty, price, now_et, "BEARISHSOXS EXIT")
                note_order(state, now_et)
                state["sells_in_group"] = int(state.get("sells_in_group") or 0) + 1
                state["sell_order_id"] = str(pick(res, "order_id", "orderId") or "") or None
                log_event("sell", {"qty": qty, "price": price, "order": res, "reason": state.get("last_exit_reason")})
                if state["sell_order_id"]:
                    status, filled = confirm_order(state["sell_order_id"])
                    if filled > 0:
                        state["qty"] = max(0, qty - int(filled))
                        state["last_fill_ms"] = int(now_et.timestamp() * 1000)
                    if status == "filled":
                        held = position_qty()
                        if held < 0:
                            state["halted"] = "unexpected short position"
                            log_event("short_position", {"qty": held})
                            cancel_working()
                            save_state(state)
                            return True
            except Exception as exc:  # noqa: BLE001
                log_event("sell_error", {"error": str(exc), "qty": qty})
        else:
            log_event("sell_dry", {"qty": qty, "price": price, "reason": state.get("last_exit_reason")})
            state["qty"] = 0
        if (state.get("qty") or 0) <= 0:
            state.update(in_group=False, lots=0, exit_requested=False, last_exit_reason=None, avg_cost=0, trail_high=0, down_streak=0, sell_order_id=None, sells_in_group=0)
            save_state(state)
            return True
        return False

    while True:
        now_et = datetime.now(ET)
        reset_daily(state, now_et)
        if execute and (last_sync is None or (now_et - last_sync).total_seconds() >= 10):
            reconcile_position(state, now_et)
            last_sync = now_et

        if now_et.weekday() >= 5 or past(now_et, SESSION_END):
            if args.once:
                print(f"market closed ({now_et.strftime('%a %H:%M')} ET) — no entries")
                break
            break
        if not in_session(now_et):
            if args.once:
                print(f"market closed ({now_et.strftime('%a %H:%M')} ET) — no entries")
                break
            time.sleep(20)
            continue
        if past(now_et, stop_at):
            break

        if last_health is None or (now_et - last_health).total_seconds() >= 60:
            try:
                equity, pnl = account_health()
                last_health = now_et
            except Exception as exc:  # noqa: BLE001
                log_event("health_error", {"error": str(exc)})

        blocked, why = risk_blocked()
        if equity > 0 and not state.get("day_start_equity"):
            state["day_start_equity"] = equity
        day_start = num(state.get("day_start_equity"))
        daily_stop = (day_start > 0 and equity <= day_start * (1 - DAILY_LOSS_PCT)) or (
            pnl < 0 and equity > 0 and pnl <= -DAILY_LOSS_PCT * equity
        )
        if (blocked or daily_stop) and not state.get("halted"):
            state["halted"] = why or "daily loss stop"
            log_event("halted", {"reason": state["halted"]})
            if (state.get("qty") or 0) > 0:
                state["exit_requested"] = True
                state["last_exit_reason"] = state["halted"]
                if execute:
                    cancel_working()
            save_state(state)
        allow_entries = (equity > 0 and not state.get("halted")
                         and not past(now_et, LAST_ENTRY_HHMM) and not entries_paused(now_et))

        if midday_flush_due(now_et, state):
            state["exit_requested"] = True
            stop_at = HALF_DAY_FLATTEN_HHMM if is_half_day(now_et) else MIDDAY_FLATTEN_HHMM
            state["last_exit_reason"] = f"flatten {stop_at[0]:02d}:{stop_at[1]:02d}"
            if execute:
                cancel_working()
            log_event("forced_exit", {"reason": state["last_exit_reason"]})
            save_state(state)

        if past(now_et, FLATTEN_HHMM) and (state.get("qty") or 0) > 0 and not state.get("exit_requested"):
            state["exit_requested"] = True
            state["last_exit_reason"] = "flatten 19:50"
            if execute:
                cancel_working()
            log_event("forced_exit", {"reason": state["last_exit_reason"]})
            save_state(state)

        if state.get("exit_requested") and (state.get("qty") or 0) > 0:
            sell_out(now_et)
            if args.once:
                break
            time.sleep(poll)
            continue

        if state.get("halted"):
            if args.once:
                print(json.dumps(state, indent=2))
                break
            time.sleep(20)
            continue

        try:
            buckets = recent_buckets(now_et)
        except Exception as exc:  # noqa: BLE001
            log_event("ticker_error", {"error": str(exc)})
            if args.once:
                print(f"ticker error: {exc}")
                break
            time.sleep(poll)
            continue

        tq: dict = {}
        tp = trade_last(now_et, tq) if (state.get("in_group") and (state.get("qty") or 0) > 0) else 0.0
        stop_px = trail_stop(state, tp)
        if tp > 0 and stop_px > 0 and not state.get("exit_requested") and tp <= stop_px:
            state["exit_requested"] = True
            high = num(state.get("trail_high"))
            state["last_exit_reason"] = f"trail {STOP_LOSS_PCT:.0%} ({tp:.2f} vs high {high:.2f})"
            log_event("stop_loss", {"price": tp, "trail_high": high, "stop": stop_px, "quote": tq})
            save_state(state)
            if execute:
                sell_out(now_et)
            if args.once:
                break
            time.sleep(poll)
            continue

        now_ms = now_et.timestamp() * 1000
        for ts, price in buckets:
            if ts <= processed or now_ms < ts + BUCKET_MS:
                continue
            if now_ms - ts > MAX_BUCKET_AGE_MS:
                processed = ts
                continue
            processed = ts
            intents = step_bucket(state, price, ts, allow_entries, tp, tq)
            for intent in intents:
                if intent["action"] == "sell":
                    sell_out(now_et)
                    continue
                if state.get("last_buy_bucket") == ts:
                    continue
                lots = int(state.get("lots") or 0)
                if lots >= MAX_LOTS or int(state.get("buys_today") or 0) >= MAX_BUYS_DAY:
                    abandon_group(state, "daily buy cap", ts)
                    continue
                if past(now_et, LAST_ENTRY_HHMM) or entries_paused(now_et):
                    abandon_group(state, "entries closed", ts)
                    continue
                price_buy = buy_price()
                if price_buy <= 0:
                    abandon_group(state, "no quote", ts)
                    continue
                qty_buy = buy_qty(price_buy, equity)
                if qty_buy < 1:
                    log_event("buy_blocked", {"reason": "0.5% cap below 1 share", "price": price_buy, "equity": equity})
                    abandon_group(state, "0.5% cap below 1 share", ts)
                    continue
                ok, why_block = can_open_new_position(state, equity, qty_buy * price_buy)
                if not ok:
                    log_event("buy_blocked", {"reason": why_block})
                    abandon_group(state, why_block, ts)
                    continue
                if (int(state.get("qty") or 0) + qty_buy) * price_buy > equity * MAX_POSITION_PCT:
                    log_event("buy_blocked", {"reason": "notional cap", "price": price_buy})
                    abandon_group(state, "notional cap", ts)
                    continue
                if execute and any(o["side"] == "buy" for o in working_orders()):
                    log_event("buy_blocked", {"reason": "buy already working"})
                    continue
                allowed, why_order = order_allowed(state, now_et) if execute else (True, None)
                if not allowed:
                    state["halted"] = why_order
                    log_event("halted", {"reason": why_order})
                    if execute:
                        cancel_working()
                    abandon_group(state, "halted", ts)
                    save_state(state)
                    continue
                if execute:
                    try:
                        res = place("buy", qty_buy, price_buy, now_et, f"BEARISHSOXS {intent['setup']}")
                        log_event("buy", {"qty": qty_buy, "price": price_buy, "setup": intent["setup"], "order": res})
                        note_order(state, now_et)
                        order_id = str(pick(res, "order_id", "orderId") or "")
                        status, filled = confirm_order(order_id) if order_id else ("unknown", 0.0)
                        if filled > 0:
                            prev = num(state.get("qty"))
                            spent = num(state.get("avg_cost")) * prev + price_buy * filled
                            state["qty"] = prev + filled
                            state["avg_cost"] = round(spent / state["qty"], 4)
                            state["last_fill_ms"] = int(now_et.timestamp() * 1000)
                        if status != "filled":
                            log_event("buy_partial", {"status": status, "filled": filled, "qty": qty_buy})
                        if filled <= 0:
                            # Nothing rests unfilled: cancel the entry, then book a late fill if the race filled it.
                            cancel_working()
                            status, filled = order_report(order_id) if order_id else (status, 0.0)
                            if filled <= 0:
                                log_event("entry_unfilled", {"status": status, "order": order_id})
                                abandon_group(state, "entry unfilled", ts)
                                continue
                            prev = num(state.get("qty"))
                            spent = num(state.get("avg_cost")) * prev + price_buy * filled
                            state["qty"] = prev + filled
                            state["avg_cost"] = round(spent / state["qty"], 4)
                            state["last_fill_ms"] = int(now_et.timestamp() * 1000)
                            log_event("buy_late_fill", {"status": status, "filled": filled, "order": order_id})
                    except Exception as exc:  # noqa: BLE001
                        log_event("buy_error", {"error": str(exc)})
                        settle_failed_entry(state, ts)
                        continue
                else:
                    log_event("buy_dry", {"qty": qty_buy, "price": price_buy, "setup": intent["setup"]})
                    prev_qty = int(state.get("qty") or 0)
                    new_qty = prev_qty + qty_buy
                    state["avg_cost"] = round(
                        (num(state.get("avg_cost")) * prev_qty + price_buy * qty_buy) / new_qty, 4
                    )
                    state["qty"] = new_qty
                state["last_buy_bucket"] = ts
                state["lots"] = lots + 1
                state["buys_today"] = int(state.get("buys_today") or 0) + 1
            save_state(state)

        if args.once:
            print(json.dumps(state, indent=2))
            break
        time.sleep(poll)

    # shutdown flatten
    now_et = datetime.now(ET)
    if execute:
        cancel_working()
    if (state.get("qty") or 0) > 0 and in_session(now_et):
        state["last_exit_reason"] = "shutdown flatten"
        sell_out(now_et)
    if (state.get("qty") or 0) > 0:
        log_event("carried_position", {"qty": state["qty"], "reason": "market closed or sell unfilled — human must flatten"})

    save_state(state)
    log_event("stop", {"state": state})
    return 0


def cancel_working() -> int:
    """Cancel every non-terminal SOXS order. BearishSOXS is the only SOXS actor."""
    canceled = 0
    try:
        rows = find_list(cli_json(["sim", "order", "list", "--account", ACCOUNT, "--market", "US"]), "orders")
    except Exception as exc:  # noqa: BLE001
        log_event("cancel_list_error", {"error": str(exc)})
        return 0
    for o in rows:
        if not same_symbol(pick(o, "symbol", "code")):
            continue
        try:
            status = int(pick(o, "status"))
        except (TypeError, ValueError):
            status = None
        if status == 5:
            continue
        if status is not None and status not in {1, 2, 3, 4}:
            continue
        order_id = pick(o, "order_id", "orderId")
        if not order_id:
            continue
        try:
            cli_json(["sim", "order", "cancel", str(order_id), "--account", ACCOUNT, "--market", "US"])
            canceled += 1
            log_event("cancel", {"order_id": str(order_id), "status": status})
        except Exception as exc:  # noqa: BLE001
            log_event("cancel_error", {"order_id": str(order_id), "error": str(exc)})
    return canceled


def reconcile_position(state: dict, now_et: datetime) -> None:
    """Compare the order ledger with the broker; halt on a persistent divergence."""
    try:
        qty, _ = position_info()
    except Exception:  # noqa: BLE001
        return
    if qty < 0:
        state["halted"] = state.get("halted") or "unexpected short position"
        log_event("short_position", {"qty": qty})
        cancel_working()
        save_state(state)
        return
    held = num(state.get("qty"))
    if qty == held:
        state["mismatch_since"] = None
        return
    now_ms = int(now_et.timestamp() * 1000)
    recent_fill = int(state.get("last_fill_ms") or 0) > now_ms - 60_000
    if recent_fill or working_orders():
        return  # fills still settling; do not judge
    since = state.get("mismatch_since")
    if not since:
        state["mismatch_since"] = now_et.isoformat(timespec="seconds")
        save_state(state)
        return
    try:
        age = (now_et - datetime.fromisoformat(since)).total_seconds()
    except ValueError:
        age = 0
    if age >= MISMATCH_HALT_S:
        state["halted"] = f"position mismatch: state {held:g} vs broker {qty:g}"
        log_event("halted", {"reason": state["halted"]})
        cancel_working()
        save_state(state)


def execute_mode_adopt(state: dict) -> bool:
    """Adopt an existing SOXS position after a restart so it is managed, not ignored."""
    try:
        qty, cost = position_info()
    except Exception:  # noqa: BLE001
        return False
    if qty <= 0:
        return False
    state["qty"] = qty
    state["avg_cost"] = cost
    state["in_group"] = True
    state["lots"] = min(MAX_LOTS, -(-int(qty) // LOT))
    state["groups_used"] = max(1, int(state.get("groups_used") or 0))
    state["sells_in_group"] = 0
    state["mismatch_since"] = None
    state["sell_order_id"] = None
    log_event("adopted_position", {"qty": qty, "lots": state["lots"]})
    return True


def abandon_group(state: dict, reason: str, ts: int | None = None) -> None:
    """A trigger that never became a position must not keep the day's group slot.

    step_bucket opens the group before the buy is attempted, so every refusal
    between the trigger and a fill has to close it again. Without that the
    runner sits in a phantom group (in_group true, qty 0): the exit branch has
    nothing to sell and no new trigger can fire, so the group is lost for the
    day.
    """
    if int(state.get("qty") or 0) > 0 or int(state.get("lots") or 0) > 0:
        return
    state.update(in_group=False, lots=0, exit_requested=False, last_exit_reason=None,
                 avg_cost=0, trail_high=0, sell_order_id=None, sells_in_group=0)
    state["groups_used"] = max(0, int(state.get("groups_used") or 0) - 1)
    if ts is not None:
        state["last_buy_bucket"] = ts
    log_event("group_abandoned", {"reason": reason})
    save_state(state)


def settle_failed_entry(state: dict, ts: int) -> None:
    """After a buy error, believe the broker: adopt a fill, or clear the group."""
    try:
        qty, cost = position_info()
        working = any(o["side"] == "buy" for o in working_orders())
    except Exception as exc:  # noqa: BLE001
        # an order may have been accepted; keep the group so a real fill is
        # still managed and let reconcile_position judge the ledger
        log_event("entry_uncertain", {"error": str(exc)})
        save_state(state)
        return
    if qty > 0:
        state["qty"] = qty
        state["avg_cost"] = cost
        state["lots"] = max(1, min(MAX_LOTS, -(-int(qty) // LOT)))
        state["buys_today"] = int(state.get("buys_today") or 0) + 1
        state["last_fill_ms"] = int(time.time() * 1000)
        log_event("entry_adopted", {"qty": qty, "cost": cost})
        save_state(state)
        return
    if working:
        log_event("entry_pending", {"detail": "buy still working after the error"})
        return
    abandon_group(state, "buy error, broker flat", ts)


if __name__ == "__main__":
    raise SystemExit(main())

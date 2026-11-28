#!/usr/bin/env python3
"""Read-only dashboard server for account 5829806.

Serves dashboard.html on / and a JSON snapshot on /api/snapshot. The snapshot is
assembled from monitor.py --json (the read-only account view) plus each trend
runner's persisted state, its last logged event, and process liveness from
logs/pids_*.txt. Nothing here places, amends, or cancels orders.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

from monitor import FINALS_DAY, SUBMIT_DEADLINE, TRADE_END, TRADE_START, session_clock

BASE = Path(__file__).resolve().parent
STATE = BASE / "state"
LOGS = BASE / "logs"
PORT = int(os.environ.get("DASHBOARD_PORT", "8777"))

SGT = ZoneInfo("Asia/Singapore")
ET = ZoneInfo("America/New_York")

SNAPSHOT_TTL = 180.0    # account part: one monitor.py run every three minutes
RETRY_DELAY = 1.2
FAIL_BACKOFF = 180.0    # first retry after a failed account read
FAIL_BACKOFF_MAX = 600.0  # double each consecutive failure, cap at ten minutes
LAST_GOOD = STATE / "dashboard_snapshot.json"

_cache: dict = {"at": 0.0, "data": None}
_fail: dict = {"at": 0.0, "streak": 0}

AGENTS = [
    ("bullish", "Bullish", "TQQQ", "SPY", 0.10),
    ("bearish", "Bearish", "SQQQ", "SPY", 0.10),
    ("bullishsoxl", "BullishSOXL", "SOXL", "SOXX", 0.10),
    ("bearishsoxs", "BearishSOXS", "SOXS", "SOXX", 0.10),
]

OPTION_MARKET = "US_OPTION"
OPTION_RE = re.compile(r"^([A-Z]+)(\d{6})([CP])(\d{5,})$")
OPTION_TTL = 180.0
_opt_cache: dict = {"at": 0.0, "legs": [], "error": None}


def _num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def moomoo_bin() -> str:
    found = shutil.which("moomoo")
    if found:
        return found
    return str(Path.home() / ".moomoo" / "bin" / "moomoo")


def option_legs() -> tuple[list[dict], str | None]:
    """Read-only option legs on 5829806, cached with the account refresh cadence."""
    now = time.time()
    if now - _opt_cache["at"] <= OPTION_TTL:
        return _opt_cache["legs"], _opt_cache["error"]
    legs: list[dict] = []
    error = None
    try:
        proc = subprocess.run(
            [moomoo_bin(), "sim", "position", "--account", "5829806", "--market", OPTION_MARKET,
             "--format", "json", "--source", "skill"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            error = (proc.stderr or proc.stdout or "").strip().splitlines()[:1]
            error = error[0][:120] if error else "option position read failed"
        payload = json.loads(proc.stdout or "{}") if proc.returncode == 0 else {}
        for p in payload.get("positions") or []:
            symbol = str(p.get("symbol") or "").upper()
            qty = _num(p.get("qty"))
            if not OPTION_RE.match(symbol.split(".")[-1]) or abs(qty) < 1e-9:
                continue
            legs.append(
                {
                    "symbol": symbol,
                    "qty": qty,
                    "cost": _num(p.get("cost_price")),
                    "last": _num(p.get("cur_price")),
                }
            )
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        error = str(exc)[:120]
    _opt_cache.update({"at": now, "legs": legs, "error": error})
    return legs, error


def parse_option(symbol: str) -> dict:
    match = OPTION_RE.match(str(symbol or "").split(".")[-1].upper())
    if not match:
        return {}
    root, ymd, kind, strike = match.groups()
    return {
        "root": root,
        "expiry": f"20{ymd[:2]}-{ymd[2:4]}-{ymd[4:6]}",
        "kind": kind,
        "strike": int(strike) / 1000.0,
    }


def guard_pid(pids: dict[str, int]) -> int | None:
    """The 15:50 ET flatten guard is the only automated process for 0DTE spreads."""
    pid = pids.get("flatten_options")
    if pid and alive(pid):
        return pid
    try:
        out = subprocess.run(
            ["pgrep", "-f", "flatten_options.py"], capture_output=True, text=True, timeout=10
        ).stdout.split()
        return int(out[0]) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


OPT_VIEWS = [
    {
        "root": "SPXW",
        "key": "spxw0dte_dropdrop",
        "owner": "dropdrop",
        "name": "SPXW 0DTE — DropDrop",
        "trade": "SPXW 0DTE call vertical, 15 points wide",
        "signal": "SPXW ATM straddle deceleration 15:01–15:41 ET",
        "hold": "stop at credit + 6.00 points, otherwise cash settlement at 16:00 ET",
        "flatten": "none — SPXW cash-settles at 16:00 ET",
    },
    {
        "root": "SPY",
        "key": "spy0dte_dairy",
        "owner": "dairy",
        "name": "SPY 0DTE — Dairy",
        "trade": "SPY 0DTE options",
        "signal": "fade vs the 09:31 forward at 14:59 / 15:14 / 15:29 ET",
        "hold": "held to the 15:50 ET exit; no stop and no target",
    },
    {
        "root": "SPXW",
        "key": "spxw0dte_flipflop",
        "owner": "flipflop",
        "manual": True,
        "runner": "no runner — both samples taken by hand at 09:01/09:31",
        "events": "flipflop_events.jsonl",
        "lock": "flipflop",
        "name": "SPXW 0DTE — Flipflop",
        "trade": "SPXW 0DTE strangle, 1 contract per leg",
        "signal": "SPXW ATM straddle change 09:31 vs 09:01 ET (Flippy mirror)",
        "hold": "held to the stop at fill − 0.35, otherwise the 15:50 ET exit",
    },
    {
        "root": "SPY",
        "key": "spy0dte_otbearspy",
        "owner": "otbearspy",
        "process": "otspread",
        "runner": "otspread.py --execute",
        "events": "otspread_events.jsonl",
        "lock": "otspread",
        "name": "SPY 0DTE — OTBearSPY",
        "trade": "SPY 0DTE call credit spread",
        "signal": "spot >$1.00 under the open and under the 12:00–13:30 high",
        "hold": "held to the 15:50 ET exit; no stop and no target",
    },
    {
        "root": "SPY",
        "key": "spy0dte_otbullspy",
        "owner": "otbullspy",
        "process": "otspread",
        "runner": "otspread.py --execute",
        "events": "otspread_events.jsonl",
        "lock": "otspread",
        "name": "SPY 0DTE — OTBullSPY",
        "trade": "SPY 0DTE put credit spread",
        "signal": "spot >$1.00 over the open and over the 12:00–13:30 low",
        "hold": "held to the 15:50 ET exit; no stop and no target",
    },
    {
        "root": "QQQ",
        "key": "qqq0dte_otbearqqq",
        "owner": "otbearqqq",
        "process": "otspread",
        "runner": "otspread.py --execute",
        "events": "otspread_events.jsonl",
        "lock": "otspread",
        "name": "QQQ 0DTE — OTBearQQQ",
        "trade": "QQQ 0DTE call credit spread",
        "signal": "spot >$1.00 under the open and under the 12:00–13:30 high",
        "hold": "held to the 15:50 ET exit; no stop and no target",
    },
    {
        "root": "QQQ",
        "key": "qqq0dte_otbullqqq",
        "owner": "otbullqqq",
        "process": "otspread",
        "runner": "otspread.py --execute",
        "events": "otspread_events.jsonl",
        "lock": "otspread",
        "name": "QQQ 0DTE — OTBullQQQ",
        "trade": "QQQ 0DTE put credit spread",
        "signal": "spot >$1.00 over the open and over the 12:00–13:30 low",
        "hold": "held to the 15:50 ET exit; no stop and no target",
    },
]

OTSPREAD_BOOKS = (("otbearspy", "OTBearSPY"), ("otbullspy", "OTBullSPY"),
                  ("otbearqqq", "OTBearQQQ"), ("otbullqqq", "OTBullQQQ"))

DAIRY_VARIANTS = (("v1", "14:59"), ("v2", "15:14"), ("v3", "15:29"))


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def day_stop_state(equity: float, et_date: str) -> dict:
    """Distance to the -15% daily stop, measured from the anchor the agents gate on."""
    rec = read_json(STATE / "option_day_start.json")
    anchor = _num(rec.get("equity")) if rec.get("date") == et_date else 0.0
    if anchor <= 0:
        # the option gate only seeds on a first entry attempt; the runners seed at their first tick
        for key, *_rest in AGENTS:
            st = read_json(STATE / f"{key}_state.json")
            if st.get("date_et") == et_date:
                anchor = _num(st.get("day_start_equity"))
                if anchor > 0:
                    break
    out = {"pct": round(DAILY_LOSS_PCT * 100, 1), "anchor": None, "used_pct": None, "buffer": None}
    if anchor <= 0 or equity <= 0:
        return out
    out["anchor"] = round(anchor, 2)
    out["used_pct"] = round((1 - equity / anchor) * 100, 2)
    out["buffer"] = round(equity - anchor * (1 - DAILY_LOSS_PCT), 2)
    return out


def bare_symbol(symbol) -> str:
    return str(symbol or "").upper().split(".")[-1]


def option_owners() -> dict[str, dict]:
    """Attribute SPY 0DTE legs to the agent whose own state file claims them."""
    owners = {
        "dropdrop": {"codes": set(), "status": "flat", "detail": "no trade today", "lock": "dropdrop"},
        "dairy": {"codes": set(), "status": "flat", "detail": "", "lock": "dairy"},
    }
    dropdrop = read_json(STATE / "dropdrop_state.json")
    trade = dropdrop.get("trade") or {}
    if str(trade.get("status", "")).startswith(("open", "simulated_open")):
        kind = "debit" if trade.get("fomc") else "credit"
        owners["dropdrop"].update(
            codes={bare_symbol(trade.get("short")), bare_symbol(trade.get("long"))} - {""},
            status="in position",
            detail=(f"SPXW {trade.get('short_strike', '?')}/{trade.get('long_strike', '?')} call vertical"
                    f" · {kind} {trade.get('credit', trade.get('debit', '—'))}"
                    + (" · FOMC" if trade.get("fomc") else "")),
        )
    elif dropdrop.get("halted"):
        owners["dropdrop"].update(status="halted", detail=str(dropdrop["halted"]))
    elif trade:
        owners["dropdrop"].update(
            status=str(trade.get("status") or "done"),
            detail=f"last trade {trade.get('status')} · {trade.get('reason') or ''}".rstrip(" ·"),
        )

    today = datetime.now(ET).strftime("%Y-%m-%d")
    parts = []
    open_variant = False
    for key, label in DAIRY_VARIANTS:
        variant = read_json(STATE / "dairy" / today / f"{key}.json")
        status = str(variant.get("status") or "none")
        if status in ("long_only", "open"):
            open_variant = True
            owners["dairy"]["codes"] |= {
                bare_symbol(variant.get("short_code")),
                bare_symbol(variant.get("long_code")),
            } - {""}
        if status == "not_flat":
            owners["dairy"]["status"] = "halted"
        parts.append(f"{key} {label} {status}")
    owners["dairy"]["detail"] = " · ".join(parts)
    if open_variant:
        owners["dairy"]["status"] = "in position"

    # Flipflop buys a long strangle, so it never touches the short pool.
    ff_state = read_json(STATE / "flipflop_state.json")
    ff_trade = ff_state.get("trade") or {}
    ff_entry = {"codes": set(), "status": "flat", "detail": "no trade today", "lock": "flipflop"}
    if ff_state.get("date_et") == today and ff_trade:
        ff_status = str(ff_trade.get("status") or "")
        put = parse_option(ff_trade.get("put")) or {}
        call = parse_option(ff_trade.get("call")) or {}
        legs_text = f"{put.get('strike', '?'):g}P / {call.get('strike', '?'):g}C" \
            if put and call else "?"
        test_tag = "test " if ff_trade.get("test") else ""
        if ff_status in ("open", "long_only", "simulated_open"):
            contracts = _num(ff_trade.get("contracts"), 1) or 1
            premium = _num((ff_trade.get("result") or {}).get("premium_in"))
            ff_entry.update(
                codes={bare_symbol(ff_trade.get("put")), bare_symbol(ff_trade.get("call"))} - {""},
                status="in position",
                detail=f"{legs_text} · {contracts:g} lot · debit {premium / 100.0 / contracts:.2f}",
            )
        elif ff_status:
            result = ff_trade.get("result") or {}
            ff_entry.update(
                status=ff_status,
                detail=f"{test_tag}trade {ff_status}"
                       + (f" · P&L {_num(result.get('pnl')):+.2f}" if result.get("pnl") is not None else "")
                       + (f" · flat {result['flat_at']}" if result.get("flat_at") else ""),
            )
    owners["flipflop"] = ff_entry

    # The four open-rejection spreads share one runner but keep separate state.
    for playbook, label in OTSPREAD_BOOKS:
        state = read_json(STATE / "otspread" / today / f"{playbook}.json")
        entry = {"codes": set(), "status": "flat", "detail": "no state today", "lock": "otspread"}
        status = str(state.get("status") or "none")
        if status in ("open", "long_only"):
            entry.update(
                codes={bare_symbol(state.get("short_code")), bare_symbol(state.get("long_code"))} - {""},
                status="in position",
                detail=f"{state.get('short_strike', '?')}/{state.get('long_strike', '?')}"
                       f" · credit {state.get('credit', '—')} · {state.get('contracts', '?')} lots",
            )
        elif status == "not_flat":
            entry.update(status="halted", detail="close incomplete — the guard is the backstop")
        elif state:
            entry.update(status=status,
                         detail=f"{label} {status}"
                                + (f" · {state['detail']}" if state.get("detail") else ""))
        owners[playbook] = entry
    return owners


def event_stamp(event: dict) -> tuple[str | None, str | None]:
    for key, zone in (("ts_sgt", "SGT"), ("ts_et", "ET"), ("ts", None)):
        value = event.get(key)
        if value:
            text = str(value)
            return text, text[11:19] + (f" {zone}" if zone else "")
    return None, None


def option_row(pids: dict[str, int], view: dict, legs: list[dict], error: str | None,
               owners: dict[str, dict], codes: set[str] | None = None) -> dict:
    """One Agent-monitor row for an option position, attributed to its owning agent."""
    root = view["root"]
    owner_key = view.get("owner")
    owner = owners.get(owner_key) if owner_key else None
    mine = codes if codes is not None else (owner["codes"] if owner else None)
    parsed = []
    for leg in legs:
        info = parse_option(leg["symbol"])
        if not info or info["root"] != root:
            continue
        if mine is not None and bare_symbol(leg["symbol"]) not in mine:
            continue
        parsed.append({**info, **leg})
    guard = guard_pid(pids)
    process = view.get("process") or owner_key
    runner = alive(pids.get(process)) if process else False
    lock_owner = view.get("lock") or owner_key
    lock_held = bool(lock_owner) and (STATE / f"option_close_{lock_owner}.lock").exists()
    events_file = view.get("events") or (f"{owner_key}_events.jsonl" if owner_key else "option_flatten_events.jsonl")
    event = last_event(STATE / events_file)
    stamp, stamp_text = event_stamp(event)
    running = runner if owner_key else (guard is not None)
    row = {
        "key": view["key"],
        "kind": "options",
        "name": view["name"],
        "owner": owner_key,
        "owner_detail": owner["detail"] if owner else None,
        "runner": view.get("runner") or (f"{owner_key}.py --execute" if owner_key else None),
        "trade": view["trade"],
        "signal": view["signal"],
        "status": "offline",
        "running": running,
        "runner_running": runner,
        "guard_running": guard is not None,
        "halted": owner.get("status") == "halted" if owner else None,
        "in_group": bool(parsed),
        "last_event": event.get("event"),
        "last_event_ts": stamp,
        "last_event_time": stamp_text,
        "flatten": view.get("flatten") or (
            "15:50 ET"
            + ("" if guard else " — guard not running")
            + (" · own close running" if lock_held else "")
        ),
        "tracking": None,
        "payload": error,
    }

    if parsed:
        expiries = list(dict.fromkeys(p["expiry"] for p in parsed))
        structure = "  ||  ".join(
            " · ".join(
                f"{p['strike']:g}{p['kind']} {p['qty']:+g}"
                for p in sorted((p for p in parsed if p["expiry"] == exp), key=lambda p: p["strike"])
            )
            for exp in expiries
        )
        net_credit = -sum(p["cost"] * p["qty"] for p in parsed) * 100.0
        pnl = None if any(p["last"] <= 0 for p in parsed) else sum(
            (p["last"] - p["cost"]) * p["qty"] for p in parsed
        ) * 100.0
        max_loss = None
        for exp in expiries:
            group = [p for p in parsed if p["expiry"] == exp]
            shorts = [p for p in group if p["qty"] < 0]
            longs = [p for p in group if p["qty"] > 0]
            if len(shorts) == 1 and len(longs) == 1 and shorts[0]["kind"] == longs[0]["kind"]:
                width = abs(longs[0]["strike"] - shorts[0]["strike"])
                contracts = min(abs(shorts[0]["qty"]), abs(longs[0]["qty"]))
                group_credit = -sum(p["cost"] * p["qty"] for p in group)
                per_contract = group_credit / contracts if contracts else 0.0
                # A debit vertical's whole risk is its debit; only a credit
                # vertical risks the width less the credit.
                leg_loss = ((width - per_contract) if per_contract > 0 else -per_contract) * 100.0 * contracts
                max_loss = leg_loss if max_loss is None else max_loss + leg_loss
        row.update(
            {
                "status": "in position",
                "structure": structure,
                "expiry": " · ".join(expiries),
                "contracts": int(max(abs(p["qty"]) for p in parsed)),
                "net_credit": round(net_credit, 2),
                "max_loss": round(max_loss, 2) if max_loss is not None else None,
                "pnl": round(pnl, 2) if pnl is not None else None,
                "tracking": view.get("hold", "held to the expiry-day flatten; no stop, no roll"),
            }
        )
    elif owner and owner["status"] == "halted":
        row["status"] = "halted"
        row["tracking"] = owner["detail"]
    elif view.get("manual"):
        # no process by design; "offline" would imply a dead runner, so report its own state
        row["status"] = owner["status"] if owner else "manual"
        row["tracking"] = owner["detail"] if owner else None
    elif running:
        row["status"] = "watching"
        row["tracking"] = "flat — " + (owner["detail"] if owner else "guard armed, watching for an expiry-day position")
    else:
        row["tracking"] = owner["detail"] if owner else (
            row["payload"] or f"no {root} legs and no flatten guard running"
        )
    return row


def monitor_snapshot() -> dict:
    last_exc: Exception | None = None
    for attempt in range(2):
        proc = subprocess.run(
            [sys.executable, str(BASE / "monitor.py"), "--json", "--history"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(RETRY_DELAY)
    detail = (proc.stderr or proc.stdout or "").strip().splitlines()
    raise RuntimeError(detail[0][:180] if detail else "monitor.py returned no JSON") from last_exc


def pid_map() -> dict[str, int]:
    pids: dict[str, int] = {}
    for file in sorted(LOGS.glob("pids_*.txt")):
        for line in file.read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                pids[parts[0]] = int(parts[1])
    return pids


def alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def last_event(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - 4096))
        chunk = handle.read().decode("utf-8", "replace")
    lines = [ln for ln in chunk.splitlines() if ln.strip()]
    for line in reversed(lines):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return {}


TRACK = {
    "bullish": ("rise", "fall"),
    "bearish": ("fall", "rise"),
    "bullishsoxl": ("rise", "fall"),
    "bearishsoxs": ("fall", "rise"),
}
RULE_A = 5
RULE_B_PRECURSOR = 10
RULE_B_TRIGGER = 3
STOP_LOSS_PCT = 0.03  # mirrors the runners; shown in the Agent monitor
DAILY_LOSS_PCT = 0.15  # mirrors the runners; shown in the guardrail card


def tracking_text(key: str, state: dict) -> str:
    """Live progress toward the A/B entries, or the stop price when holding."""
    direction, opposite = TRACK.get(key, ("move", "move"))
    if state.get("halted"):
        return f"halted — {state['halted']}"
    qty = int(state.get("qty") or 0)
    if qty:
        avg = _num(state.get("avg_cost"))
        high = _num(state.get("trail_high")) or avg
        stop = f"{high * (1 - STOP_LOSS_PCT):.2f}" if high > 0 else "—"
        return (f"holding {qty} @ {avg:.2f} — trail {int(STOP_LOSS_PCT * 100)}% "
                f"at {stop} (high {high:.2f})")
    streak_key = "up_streak" if direction == "rise" else "down_streak"
    run_key = "last_down_run" if direction == "rise" else "last_up_run"
    current = int(state.get(streak_key) or 0)
    precursor = int(state.get(run_key) or 0)
    parts = [f"A {current}/{RULE_A} {direction}s"]
    if precursor >= RULE_B_PRECURSOR:
        parts.append(f"B {precursor} {opposite}s done, then {current}/{RULE_B_TRIGGER} {direction}s")
    return " · ".join(parts)


def agent_rows(pids: dict[str, int], broker_qty: dict[str, float] | None = None) -> list[dict]:
    broker_qty = broker_qty or {}
    rows = []
    for key, label, trade, signal, min_move in AGENTS:
        state_path = STATE / f"{key}_state.json"
        try:
            state = json.loads(state_path.read_text())
        except (OSError, json.JSONDecodeError):
            state = {}
        event = last_event(STATE / f"{key}_events.jsonl")
        running = alive(pids.get(key))
        halted = state.get("halted")
        if halted:
            status = "halted"
        elif state.get("in_group"):
            status = "in position"
        elif running:
            status = "watching"
        else:
            status = "offline"
        rows.append(
            {
                "key": key,
                "name": label,
                "trade": trade,
                "signal": signal,
                "min_move": min_move,
                "status": status,
                "running": running,
                "halted": halted,
                "in_group": bool(state.get("in_group")),
                "qty": state.get("qty") or 0,
                "lots": state.get("lots") or 0,
                "groups_used": state.get("groups_used") or 0,
                "buys_today": state.get("buys_today") or 0,
                "exit_reason": state.get("last_exit_reason"),
                "tracking": tracking_text(key, state),
                "divergence": running and abs(float(state.get("qty") or 0) - float(broker_qty.get(trade, 0.0))) >= 1,
                "last_event": event.get("event"),
                "last_event_ts": event.get("ts_sgt"),
                "last_event_time": (str(event["ts_sgt"])[11:19] + " SGT") if event.get("ts_sgt") else None,
            }
        )
    legs, opt_error = option_legs()
    owners = option_owners()
    for view in OPT_VIEWS:
        rows.append(option_row(pids, view, legs, opt_error, owners))
    claimed = set().union(*(owner["codes"] for owner in owners.values()))
    for root in ("SPY", "QQQ", "SPXW"):
        stray = {
            bare_symbol(leg["symbol"])
            for leg in legs
            if (parse_option(leg["symbol"]) or {}).get("root") == root
            and bare_symbol(leg["symbol"]) not in claimed
        }
        if stray:
            rows.append(
                option_row(
                    pids,
                    {
                        "root": root,
                        "key": f"{root.lower()}0dte_unattributed",
                        "owner": None,
                        "name": f"{root} 0DTE — unattributed",
                        "trade": f"{root} 0DTE options",
                        "signal": "no agent state claims these legs",
                    },
                    legs,
                    opt_error,
                    owners,
                    codes=stray,
                )
            )
    return rows


def append_history(equity: float, et_date: str) -> list[dict]:
    path = STATE / "equity_history.jsonl"
    now = datetime.now(SGT).isoformat(timespec="seconds")
    try:
        tail = []
        if path.exists():
            tail = [ln for ln in path.read_text().splitlines() if ln.strip()][-1499:]
        if not tail:
            tail = [json.dumps({"t": now, "et_date": et_date, "equity": equity})]
            path.write_text("\n".join(tail) + "\n")
        else:
            last = json.loads(tail[-1])
            if abs(float(last.get("equity", 0)) - equity) >= 0.01 or _stale(last.get("t"), 60):
                tail.append(json.dumps({"t": now, "et_date": et_date, "equity": equity}))
                path.write_text("\n".join(tail) + "\n")
        rows = [json.loads(ln) for ln in tail[-300:]]
    except (OSError, json.JSONDecodeError):
        rows = [{"t": now, "et_date": et_date, "equity": equity}]
    return [{"t": r["t"], "equity": float(r["equity"])} for r in rows if "t" in r and "equity" in r]


def _stale(ts: str | None, seconds: int) -> bool:
    if not ts:
        return True
    try:
        return (datetime.now(SGT) - datetime.fromisoformat(ts)).total_seconds() >= seconds
    except ValueError:
        return True


def local_window(now: datetime | None = None) -> dict:
    now = now or datetime.now(SGT)
    return {
        "trading_open": TRADE_START.isoformat(timespec="seconds"),
        "trading_close": TRADE_END.isoformat(timespec="seconds"),
        "submission_deadline": SUBMIT_DEADLINE.isoformat(timespec="seconds"),
        "finals": FINALS_DAY.date().isoformat(),
        "in_window": TRADE_START <= now <= TRADE_END,
    }


def local_session(et_time: datetime) -> dict:
    state, nxt = session_clock(et_time)
    return {"et_state": state, "next": nxt}


def transactions(mon: dict) -> list[dict]:
    """Merge today's live orders with the broker's order history, newest first."""
    merged: dict[str, dict] = {}
    for row in (mon.get("orders") or []) + (mon.get("history") or []):
        oid = str(row.get("order_id") or "?")
        key = (row.get("update_sgt") or "", float(row.get("cum_qty") or 0))
        prev = merged.get(oid)
        if prev is None or key >= (prev.get("update_sgt") or "", float(prev.get("cum_qty") or 0)):
            merged[oid] = row
    rows = sorted(
        merged.values(),
        key=lambda r: (r.get("create_sgt") or "", r.get("order_id") or ""),
        reverse=True,
    )
    return rows[:50]


def assemble(mon: dict) -> dict:
    checked = mon.get("checked_at_sgt") or datetime.now(SGT).isoformat(timespec="seconds")
    try:
        checked_dt = datetime.fromisoformat(checked)
    except ValueError:
        checked_dt = datetime.now(SGT)
    et_time = checked_dt.astimezone(ET)
    et_date = et_time.strftime("%Y-%m-%d")

    funds = mon.get("funds") or {}
    equity = float(funds.get("total_asset") or 0.0)
    positions = mon.get("positions") or []
    history = append_history(equity, et_date) if equity > 0 else []

    today = [h["equity"] for h in history if h["t"][:10] == checked_dt.strftime("%Y-%m-%d")]
    day_pnl = round(equity - today[0], 2) if today else 0.0

    return {
        "stale": False,
        "stale_reason": None,
        "account": mon.get("account", "5829806"),
        "checked_at_sgt": checked,
        "et_time": et_time.strftime("%Y-%m-%d %H:%M:%S ET"),
        "funds": {
            "equity": equity,
            "cash": float(funds.get("cash") or 0.0),
            "hold": float(funds.get("hold") or 0.0),
            "exposure": float(funds.get("exposure") or 0.0),
            "exposure_pct": float(funds.get("exposure_pct") or 0.0),
        },
        "day_pnl": day_pnl,
        "total_pnl": round(equity - 100_000.0, 2),
        "positions": positions,
        "orders": (mon.get("orders") or [])[:8],
        "transactions": transactions(mon),
        "active_orders": mon.get("active_orders", 0),
        "risk": mon.get("risk") or {},
        "guardrails": mon.get("guardrails") or {"pass": False, "breaches": ["no data"]},
        "history": history,
        "session": mon.get("session") or local_session(et_time),
        "window": mon.get("window") or local_window(),
        "limits": {"slots": 10, "gross_pct": 38, "per_position_pct": 5, "per_buy_pct": 0.5,
                   "stop_loss_pct": round(STOP_LOSS_PCT * 100, 1),
                   "daily_loss_pct": round(DAILY_LOSS_PCT * 100, 1)},
        "day_stop": day_stop_state(equity, et_date),
    }


def load_last_good(reason: str) -> dict:
    try:
        snap = json.loads(LAST_GOOD.read_text())
    except (OSError, json.JSONDecodeError):
        snap = {
            "stale": True,
            "account": "5829806",
            "checked_at_sgt": datetime.now(SGT).isoformat(timespec="seconds"),
            "et_time": datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S ET"),
            "funds": {"equity": 0.0, "cash": 0.0, "hold": 0.0, "exposure": 0.0, "exposure_pct": 0.0},
            "day_pnl": 0.0,
            "total_pnl": 0.0,
            "positions": [],
            "orders": [],
            "transactions": [],
            "active_orders": 0,
            "risk": {},
            "guardrails": {"pass": None, "breaches": []},
            "session": local_session(datetime.now(ET)),
            "window": local_window(),
            "limits": {"slots": 10, "gross_pct": 38, "per_position_pct": 5, "per_buy_pct": 0.5,
                   "stop_loss_pct": round(STOP_LOSS_PCT * 100, 1),
                   "daily_loss_pct": round(DAILY_LOSS_PCT * 100, 1)},
            "day_stop": {"pct": round(DAILY_LOSS_PCT * 100, 1), "anchor": None,
                         "used_pct": None, "buffer": None},
            "history": [],
        }
    snap["stale"] = True
    snap["stale_reason"] = reason
    snap["session"] = snap.get("session") or local_session(datetime.now(ET))
    snap["window"] = snap.get("window") or local_window()
    snap["transactions"] = snap.get("transactions") or []
    return snap


def build_snapshot() -> dict:
    now = time.time()
    backoff = min(FAIL_BACKOFF * (2 ** max(0, _fail["streak"] - 1)), FAIL_BACKOFF_MAX)
    if now - _cache["at"] <= SNAPSHOT_TTL and _cache["data"]:
        snap = dict(_cache["data"])
    elif _fail["streak"] and now - _fail["at"] < backoff and _cache["data"]:
        snap = dict(_cache["data"])
        snap["stale"] = True
        snap["stale_reason"] = "account refresh backing off after a failed read"
    else:
        try:
            snap = assemble(monitor_snapshot())
            _cache["data"] = snap
            _cache["at"] = now
            _fail["streak"] = 0
            try:
                LAST_GOOD.write_text(json.dumps(snap))
            except OSError:
                pass
            snap = dict(snap)
        except Exception as exc:  # noqa: BLE001
            _fail["at"] = now
            _fail["streak"] += 1
            snap = load_last_good(str(exc))
    snap["agents"] = agent_rows(pid_map(), {str(p.get("symbol")): float(p.get("qty") or 0) for p in snap.get("positions") or []})
    snap["generated_at"] = datetime.now(SGT).isoformat(timespec="seconds")
    snap["next_retry_s"] = int(backoff) if _fail["streak"] else 0
    return snap


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE), **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path.startswith("/api/snapshot"):
            try:
                now = time.time()
                if now - _cache["at"] > SNAPSHOT_TTL or not _cache["data"]:
                    _cache["data"] = build_snapshot()
                    _cache["at"] = now
                body = json.dumps(_cache["data"]).encode()
                self.send_response(200)
            except Exception as exc:  # noqa: BLE001
                body = json.dumps({"error": str(exc)}).encode()
                self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path in ("/", "/index.html", "/dashboard.html"):
            self.path = "/dashboard.html"
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        super().do_GET()


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Dashboard: http://127.0.0.1:{PORT}/  (account 5829806, read-only)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

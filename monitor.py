#!/usr/bin/env python3
"""Read-only compliance dashboard for the Moomoo x Qoder paper-trading challenge.

Reads account 5829806 through the local moomoo CLI and checks the team guardrails.
It never places, modifies, or cancels orders.

Usage:
    python3 monitor.py            # text dashboard
    python3 monitor.py --json     # machine-readable snapshot
    python3 monitor.py --history  # include the last 20 historical orders

Exit codes: 0 = all guardrails pass, 1 = data error, 2 = guardrail breach.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ACCOUNT_ID = "5829806"
MAX_POSITION_PCT = 0.05
MAX_CONCURRENT = 10
MAX_GROSS_PCT = 0.38  # webinar ceiling: 35-38% target under the 40% limit
DAILY_LOSS_LIMIT_PCT = 0.15  # -15% of equity, aligned with the runners (owner, 2026-11-20)

RISK_STATE_PATH = Path(__file__).resolve().parent / "state" / "risk_state.json"
INITIAL_EQUITY = 100_000.0
PAUSE_DD = 0.20
LIQUIDATE_DD = 0.40

SGT = ZoneInfo("Asia/Singapore")
ET = ZoneInfo("America/New_York")

TRADE_START = datetime(2026, 11, 17, 0, 0, 0, tzinfo=SGT)
TRADE_END = datetime(2026, 11, 28, 23, 59, 59, tzinfo=SGT)
SUBMIT_DEADLINE = datetime(2026, 11, 30, 23, 59, 59, tzinfo=SGT)
FINALS_DAY = datetime(2026, 12, 8, 0, 0, 0, tzinfo=SGT)

STATUS_LABEL = {1: "waiting/submitting", 2: "submitted/working", 3: "partial?", 4: "filled", 5: "canceled"}


def moomoo_bin() -> str:
    found = shutil.which("moomoo")
    if found:
        return found
    fallback = Path.home() / ".moomoo" / "bin" / "moomoo"
    if fallback.exists():
        return str(fallback)
    raise FileNotFoundError("moomoo CLI not found in PATH or ~/.moomoo/bin")


def run_json(args: list[str]) -> dict:
    cmd = [moomoo_bin(), *args, "--format", "json", "--source", "skill"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return json.loads(proc.stdout or "{}")


def pick(obj: dict, *names, default=None):
    for name in names:
        if isinstance(obj, dict) and name in obj:
            return obj[name]
    return default


def to_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def list_field(payload, *names) -> list:
    if isinstance(payload, list):
        return payload
    for source in (payload, pick(payload, "data")):  # order history nests lists under "data"
        for name in names:
            value = pick(source, name)
            if isinstance(value, list):
                return value
    return []


def session_clock(now_et: datetime) -> tuple[str, str]:
    """Return (state, human description of the next boundary)."""
    if now_et.weekday() >= 5:
        return "closed (weekend)", "reopens Monday 04:00 ET (pre-market)"
    t = now_et.time()
    hh, mm = t.hour, t.minute
    minutes = hh * 60 + mm
    if minutes < 4 * 60:
        return "overnight", "pre-market 04:00 ET"
    if minutes < 9 * 60 + 30:
        return "pre-market", "regular open 09:30 ET"
    if minutes < 16 * 60:
        return "regular", "regular close 16:00 ET"
    if minutes < 20 * 60:
        return "after-hours", "after-hours end 20:00 ET"
    return "overnight", "pre-market 04:00 ET (next business day)"


def load_snapshot(include_history: bool) -> dict:
    funds = run_json(["sim", "account", "funds", "--account", ACCOUNT_ID])
    positions = run_json(["sim", "position", "--account", ACCOUNT_ID, "--market", "US"])
    orders = run_json(["sim", "order", "list", "--account", ACCOUNT_ID, "--market", "US"])
    history = {"orders": []}
    if include_history:
        history = run_json(
            ["sim", "order", "history", "--account", ACCOUNT_ID, "--market", "US", "--page-size", "100"]
        )
    return {
        "funds": funds,
        "positions": list_field(positions, "positions"),
        "orders": list_field(orders, "orders"),
        "history": list_field(history, "orders"),
    }


def normalise_positions(raw: list) -> list[dict]:
    out = []
    for p in raw:
        qty = to_float(pick(p, "qty", "quantity"))
        if qty == 0:
            continue  # broker keeps flat symbols as zero-qty rows
        price = to_float(pick(p, "cost_price", "costPrice"))
        market_val = to_float(pick(p, "market_val", "marketVal"))
        out.append(
            {
                "symbol": pick(p, "symbol", "code", default="?"),
                "name": pick(p, "stock_name", "stockName", default=""),
                "qty": qty,
                "cost_price": price,
                "market_val": market_val or abs(qty) * price,
                "pl_val": to_float(pick(p, "pl_val", "plVal")),
                "pl_ratio": to_float(pick(p, "pl_ratio", "plRatio")),
            }
        )
    return out


def order_time(value) -> tuple[str, str]:
    """moomoo order times are epoch microseconds; return (SGT ISO, ET ISO)."""
    try:
        moment = datetime.fromtimestamp(float(value) / 1_000_000, SGT)
    except (TypeError, ValueError, OSError):
        return "", ""
    return moment.isoformat(timespec="seconds"), moment.astimezone(ET).isoformat(timespec="seconds")


def fill_state(qty: float, cum: float, status: int | None) -> str:
    if qty > 0 and cum >= qty:
        return "filled"
    if cum > 0:
        return "partial"
    if status == 5:
        return "canceled"
    if status in (1, 2, 3):
        return "working"
    return f"status {status}"


def normalise_orders(raw: list) -> list[dict]:
    out = []
    for o in raw:
        status = pick(o, "status")
        try:
            status_int = int(status)
        except (TypeError, ValueError):
            status_int = None
        qty = to_float(pick(o, "qty"))
        cum = to_float(pick(o, "cum_qty", "cumQty"))
        avg = to_float(pick(o, "avg_fill_price", "avgFillPrice"))
        created_sgt, created_et = order_time(pick(o, "create_time", "createTime"))
        updated_sgt, updated_et = order_time(pick(o, "update_time", "updateTime"))
        state = fill_state(qty, cum, status_int)
        out.append(
            {
                "order_id": str(pick(o, "order_id", "orderId", default="?")),
                "symbol": pick(o, "symbol", "code", default="?"),
                "name": pick(o, "stock_name", "stockName", default=""),
                "side": pick(o, "side"),
                "side_label": "sell" if str(pick(o, "side")) == "2" else "buy",
                "qty": qty,
                "price": to_float(pick(o, "price")),
                "cum_qty": cum,
                "avg_fill_price": avg,
                "notional": round(cum * avg, 2) if cum and avg else 0.0,
                "status": status_int if status_int is not None else status,
                "status_label": STATUS_LABEL.get(status_int, "unknown"),
                "fill_state": state,
                "active": state in ("working", "partial"),
                "create_sgt": created_sgt,
                "create_et": created_et,
                "update_sgt": updated_sgt,
                "update_et": updated_et,
                "text": pick(o, "text", default=""),
            }
        )
    return out


def risk_eval(total_asset: float) -> dict:
    """Drawdown from the persisted high-water mark. Monitor never writes state."""
    state = {}
    try:
        state = json.loads(RISK_STATE_PATH.read_text())
    except (OSError, ValueError):
        pass
    peak = max(to_float(state.get("peak_equity")), INITIAL_EQUITY, total_asset)
    dd = (peak - total_asset) / peak if peak > 0 else 0.0
    paused = bool(state.get("paused"))
    liquidated = bool(state.get("liquidated"))
    if liquidated or dd >= LIQUIDATE_DD:
        level = "LIQUIDATE"
    elif paused or dd >= PAUSE_DD:
        level = "PAUSE"
    else:
        level = "NORMAL"
    return {
        "peak_equity": peak,
        "drawdown_pct": dd,
        "level": level,
        "paused": paused,
        "liquidated": liquidated,
        "pause_reason": state.get("pause_reason"),
        "liquidate_reason": state.get("liquidate_reason"),
        "state_file": str(RISK_STATE_PATH) if RISK_STATE_PATH.exists() else None,
    }


def evaluate(snapshot: dict, now_sgt: datetime) -> dict:
    funds = snapshot["funds"]
    total_asset = to_float(pick(funds, "total_asset", "totalAsset"))
    cash = to_float(pick(funds, "balance", "cash"))
    hold = to_float(pick(funds, "hold"))
    unrealized = pick(funds, "unrealized_profit", "unrealizedProfit")
    realized = pick(funds, "realized_profit", "realizedProfit")
    positions = normalise_positions(snapshot["positions"])
    orders = normalise_orders(snapshot["orders"])

    exposure = sum(abs(p["market_val"]) for p in positions)
    active_orders = [o for o in orders if o["active"]]
    breaches = []
    risk = risk_eval(total_asset)

    if risk["level"] == "LIQUIDATE":
        breaches.append(
            f"drawdown liquidation active ({risk['drawdown_pct']:.1%} from peak) — trading stopped, positions must be flat"
        )
    elif risk["level"] == "PAUSE":
        breaches.append(
            f"drawdown pause active ({risk['drawdown_pct']:.1%} from peak) — new entries blocked"
        )

    if now_sgt < TRADE_START:
        breaches.append("outside trading window (before 2026-11-17)")
    elif now_sgt > TRADE_END:
        breaches.append("outside trading window (after 2026-11-28)")
    if len(positions) > MAX_CONCURRENT:
        breaches.append(f"{len(positions)} concurrent positions > {MAX_CONCURRENT}")
    if total_asset > 0 and exposure / total_asset > MAX_GROSS_PCT:
        breaches.append(f"gross exposure {exposure / total_asset:.1%} above the {MAX_GROSS_PCT:.0%} cap")

    for p in positions:
        if p["qty"] < 0:
            breaches.append(f"{p['symbol']} is short {p['qty']:g} shares — long-only mandate")
        if total_asset > 0 and abs(p["market_val"]) / total_asset > MAX_POSITION_PCT:
            breaches.append(f"{p['symbol']} is {abs(p['market_val']) / total_asset:.1%} of equity > 5%")

    day_pnl = None
    if unrealized is not None or realized is not None:
        day_pnl = to_float(unrealized) + to_float(realized)
        if total_asset > 0 and day_pnl <= -DAILY_LOSS_LIMIT_PCT * total_asset:
            breaches.append(f"daily P&L {day_pnl:.2f} breached "
                            f"-{DAILY_LOSS_LIMIT_PCT:.0%} stop")

    return {
        "account": ACCOUNT_ID,
        "checked_at_sgt": now_sgt.isoformat(timespec="seconds"),
        "window": {
            "trading_open": TRADE_START.isoformat(timespec="seconds"),
            "trading_close": TRADE_END.isoformat(timespec="seconds"),
            "submission_deadline": SUBMIT_DEADLINE.isoformat(timespec="seconds"),
            "finals": FINALS_DAY.date().isoformat(),
            "in_window": TRADE_START <= now_sgt <= TRADE_END,
        },
        "funds": {
            "total_asset": total_asset,
            "cash": cash,
            "hold": hold,
            "exposure": exposure,
            "exposure_pct": (exposure / total_asset) if total_asset else 0.0,
            "day_pnl": day_pnl,
        },
        "positions": positions,
        "orders": orders,
        "active_orders": len(active_orders),
        "risk": risk,
        "guardrails": {"pass": not breaches, "breaches": breaches},
    }


def render(report: dict, now_et: datetime, history: list[dict]) -> str:
    state, nxt = session_clock(now_et)
    f = report["funds"]
    w = report["window"]
    lines = [
        f"ACCOUNT {report['account']} — Moomoo x Qoder challenge",
        f"Clock: {report['checked_at_sgt']} SGT / {now_et.strftime('%Y-%m-%d %H:%M')} ET — session: {state}; next: {nxt}",
        f"Window: {'IN' if w['in_window'] else 'OUT'} ({w['trading_open'][:10]} → {w['trading_close'][:10]})"
        f" | submit by {w['submission_deadline'][:10]} | finals {w['finals']}",
        f"Equity: {f['total_asset']:,.2f} | cash: {f['cash']:,.2f} | hold: {f['hold']:,.2f}"
        f" | exposure: {f['exposure']:,.2f} ({f['exposure_pct']:.2%})",
        f"Positions: {len(report['positions'])}/{MAX_CONCURRENT} | active orders: {report['active_orders']}",
    ]
    r = report["risk"]
    lines.append(
        f"Drawdown: {r['drawdown_pct']:.2%} from peak {r['peak_equity']:,.2f}"
        f" — {r['level']} (pause 20% / liquidate 40%)"
    )
    if f["day_pnl"] is None:
        lines.append(f"Day P&L: n/a from funds payload (stop at -{DAILY_LOSS_LIMIT_PCT:.0%} of equity)")
    else:
        lines.append(f"Day P&L: {f['day_pnl']:,.2f} (stop at -{DAILY_LOSS_LIMIT_PCT:.0%} of equity)")

    if report["positions"]:
        lines.append("")
        lines.append("POSITIONS")
        for p in report["positions"]:
            lines.append(
                f"  {p['symbol']:<10} qty {p['qty']:>8g}  cost {p['cost_price']:>10.2f}"
                f"  mv {p['market_val']:>12,.2f}  P&L {p['pl_val']:>10,.2f} ({p['pl_ratio']:.2%})"
            )

    if report["orders"]:
        lines.append("")
        lines.append("ORDERS (today)")
        for o in report["orders"]:
            lines.append(
                f"  {o['order_id']:<10} {o['symbol']:<10} qty {o['qty']:>6g} @ {o['price']:>9.2f}"
                f"  status {o['status']} ({o['status_label']})  filled {o['cum_qty']:g}  {o['text']}"
            )

    if history:
        lines.append("")
        lines.append("HISTORY (last 20)")
        for o in history:
            lines.append(
                f"  {o.get('create_sgt', '')[:16]:<16} {o['order_id']:<10} {o['symbol']:<10} {o['side_label']:<4}"
                f" qty {o['qty']:>6g} @ {o['price']:>9.2f}  {o['fill_state']:<9} filled {o['cum_qty']:g}"
            )

    lines.append("")
    g = report["guardrails"]
    if g["pass"]:
        lines.append("GUARDRAILS: PASS")
    else:
        lines.append("GUARDRAILS: BREACH")
        for b in g["breaches"]:
            lines.append(f"  - {b}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only challenge dashboard")
    parser.add_argument("--json", action="store_true", help="print the full snapshot as JSON")
    parser.add_argument("--history", action="store_true", help="include last 20 historical orders")
    args = parser.parse_args()

    now_sgt = datetime.now(SGT)
    now_et = now_sgt.astimezone(ET)
    try:
        snapshot = load_snapshot(args.history)
    except Exception as exc:  # noqa: BLE001 - surface CLI/network failures verbatim
        print(f"monitor error: {exc}", file=sys.stderr)
        return 1

    report = evaluate(snapshot, now_sgt)
    if args.json:
        report["session"] = {"et_state": session_clock(now_et)[0], "next": session_clock(now_et)[1]}
        if args.history:
            report["history"] = normalise_orders(snapshot["history"])
        print(json.dumps(report, indent=2, default=str))
    else:
        history = normalise_orders(snapshot["history"]) if args.history else []
        print(render(report, now_et, history))

    return 0 if report["guardrails"]["pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

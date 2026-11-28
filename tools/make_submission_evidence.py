#!/usr/bin/env python3
"""Build the competition evidence set from broker fills and agent event logs.

Read-only against the broker: this script never places, modifies or cancels an
order. It reads submission/evidence/raw_orders.json (captured by
tools/fetch_orders.py) plus the local state/*_events.jsonl decision logs and
writes:

  submission/evidence/orders.csv            every order, ET timestamped
  submission/evidence/fills.csv             filled orders with their cash flow
  submission/evidence/decisions.jsonl       curated agent decisions
  submission/evidence/agent_attribution.csv per-strategy realised cash flow
  submission/evidence/daily_results.csv     per-ET-day activity + equity close
  submission/evidence/metrics.md            the numbers used in the report
"""
from __future__ import annotations

import collections
import csv
import json
import pathlib
import re
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
EV = ROOT / "submission" / "evidence"
STATE = ROOT / "state"
ET = ZoneInfo("America/New_York")
SGT = ZoneInfo("Asia/Singapore")

OPTION_RE = re.compile(r"^[A-Z]{1,6}\d{6}[CP]\d{5,8}$")
WINDOW_START = "2026-11-17"
WINDOW_END = "2026-11-28"
START_EQUITY = 100_000.00

STOCK_OWNER = {
    "TQQQ": "Bullish",
    "SQQQ": "Bearish",
    "SOXL": "BullishSOXL",
    "SOXS": "BearishSOXS",
}
OPTION_OWNER = {
    "DAIRY": "Dairy",
    "DROPDROP": "DropDrop",
    "FLIPFLOP": "Flipflop (manual tests)",
    "OTBEARSPY": "OTSpread",
    "OTBULLSPY": "OTSpread",
    "OTBEARQQQ": "OTSpread",
    "OTBULLQQQ": "OTSpread",
    "SPREAD": "Execution trader (0DTE SPY)",
    "WING1": "Execution trader (0DTE SPY)",
    "GUARD12": "Flatten guard",
}
STATUS_LABEL = {"4": "filled", "5": "cancelled", "None": "rejected"}

DECISION_EVENTS = {
    "bullish": {"start", "buy", "buy_partial", "sell", "stop", "stop_loss",
                "entry_unfilled", "cancel", "adopted_position", "halt", "HALT"},
    "bearish": {"start", "buy", "buy_partial", "sell", "stop", "stop_loss",
                "entry_unfilled", "cancel", "adopted_position", "halt", "HALT"},
    "bullishsoxl": {"start", "buy", "buy_partial", "sell", "stop", "stop_loss",
                    "entry_unfilled", "cancel", "adopted_position", "halt", "HALT"},
    "bearishsoxs": {"start", "buy", "buy_partial", "sell", "stop", "stop_loss",
                    "entry_unfilled", "cancel", "adopted_position", "halt", "HALT"},
    "dropdrop": {"sample", "trigger_eval", "entry_plan", "entry_start", "order_placed",
                 "leg_filled", "short_accepted", "short_retry", "short_refused",
                 "order_rejected", "entry_refused", "entry_error", "no_trigger",
                 "closed", "sim_exit", "session_ready", "no_expiry", "flatten_lock",
                 "waiting_for_rth", "outside_rth", "weekend", "HALT", "halted"},
    "dairy": {"reference_recorded", "reference_missed", "variant_sample",
              "candidate_choice", "entry_start", "order_placed", "short_filled",
              "order_canceled", "short_timeout", "entry_refused", "entry_error",
              "day_done", "NOT_FLAT", "broker_still_shows_position",
              "waiting_for_reference", "entry_half", "outside_rth", "HALT"},
    "otspread": {"spread_pick", "entry_plan", "order_placed", "entered",
                 "entry_refused", "entry_error", "closed", "close_incomplete",
                 "close_waiting_on_other_writer", "market_sell_failed", "day_done",
                 "window_closed", "outside_rth", "short_timeout", "HALT"},
    "option_flatten": {"armed", "firing", "close_order", "cancel", "flat", "NOT_FLAT",
                       "closer_lock_seen", "cash_settled_left_alone", "dry_run"},
}
AGENT_LABEL = {
    "bullish": "Bullish", "bearish": "Bearish",
    "bullishsoxl": "BullishSOXL", "bearishsoxs": "BearishSOXS",
    "dropdrop": "DropDrop", "dairy": "Dairy", "otspread": "OTSpread",
    "option_flatten": "FlattenGuard",
}


def et_time(order: dict) -> datetime:
    return datetime.fromtimestamp(int(order["create_time"]) / 1e6, ET)


def owner_of(order: dict) -> str:
    symbol = order["symbol"]
    text = (order.get("text") or "").strip()
    word = text.split()[0] if text else ""
    if OPTION_RE.match(symbol):
        return OPTION_OWNER.get(word, f"option {word or 'unclaimed'}")
    if symbol == "AAPL":
        return "Pre-challenge test"
    return STOCK_OWNER.get(symbol, symbol)


def load_orders() -> list[dict]:
    return json.loads((EV / "raw_orders.json").read_text())


def write_orders(orders: list[dict]) -> None:
    fields = ["et_time", "et_date", "order_id", "owner", "symbol", "instrument",
              "side", "qty", "limit_price", "filled_qty", "avg_fill_price",
              "status_raw", "status", "text", "pre_challenge"]
    with (EV / "orders.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for o in orders:
            t = et_time(o)
            status = STATUS_LABEL.get(str(o.get("status")), str(o.get("status")))
            w.writerow({
                "et_time": t.strftime("%Y-%m-%d %H:%M:%S"),
                "et_date": t.strftime("%Y-%m-%d"),
                "order_id": o.get("order_id"),
                "owner": owner_of(o),
                "symbol": o.get("symbol"),
                "instrument": "option" if OPTION_RE.match(o["symbol"]) else "share",
                "side": "BUY" if o.get("side") == 1 else "SELL",
                "qty": o.get("qty"),
                "limit_price": o.get("price"),
                "filled_qty": o.get("cum_qty"),
                "avg_fill_price": o.get("avg_fill_price"),
                "status_raw": o.get("status"),
                "status": status,
                "text": o.get("text") or "",
                "pre_challenge": "yes" if t.strftime("%Y-%m-%d") < WINDOW_START else "",
            })


def cash_flow(order: dict) -> float:
    mult = 100 if OPTION_RE.match(order["symbol"]) else 1
    value = float(order["cum_qty"]) * float(order["avg_fill_price"]) * mult
    return value if order.get("side") == 2 else -value


def write_fills(orders: list[dict]) -> list[dict]:
    fills = [o for o in orders if str(o.get("status")) == "4"]
    fields = ["et_time", "et_date", "order_id", "owner", "symbol", "side",
              "filled_qty", "avg_fill_price", "cash_flow", "text"]
    with (EV / "fills.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for o in fills:
            t = et_time(o)
            w.writerow({
                "et_time": t.strftime("%Y-%m-%d %H:%M:%S"),
                "et_date": t.strftime("%Y-%m-%d"),
                "order_id": o.get("order_id"),
                "owner": owner_of(o),
                "symbol": o.get("symbol"),
                "side": "BUY" if o.get("side") == 1 else "SELL",
                "filled_qty": o.get("cum_qty"),
                "avg_fill_price": o.get("avg_fill_price"),
                "cash_flow": round(cash_flow(o), 2),
                "text": o.get("text") or "",
            })
    return fills


def attribute(fills: list[dict]) -> tuple[list[dict], dict]:
    """Group fills into unit-days and attribute each to one strategy.

    A unit is (ET date, symbol). Stock units belong to the runner that owns the
    symbol; option units belong to the strategy named by the first non-guard
    order text on that contract, so guard flattens are credited to the agent
    that opened the leg instead of to the guard.
    """
    units: dict[tuple, dict] = {}
    for o in fills:
        t = et_time(o)
        key = (t.strftime("%Y-%m-%d"), o["symbol"])
        unit = units.setdefault(key, {"quote": 0.0, "bought": 0.0, "sold": 0.0,
                                      "texts": [], "first": t, "last": t})
        qty = float(o["cum_qty"])
        unit["quote"] += cash_flow(o)
        if o.get("side") == 1:
            unit["bought"] += qty
        else:
            unit["sold"] += qty
        unit["texts"].append((o.get("text") or "").strip())
        unit["first"] = min(unit["first"], t)
        unit["last"] = max(unit["last"], t)

    symbol_net: dict[str, float] = collections.defaultdict(float)
    for (_date, symbol), unit in units.items():
        symbol_net[symbol] += unit["bought"] - unit["sold"]

    rows = []
    totals: dict[str, dict] = collections.defaultdict(
        lambda: {"units": 0, "orders": 0, "cash_flow": 0.0, "open_units": 0})
    for (date, symbol), unit in sorted(units.items()):
        order_like = {"symbol": symbol}
        option = bool(OPTION_RE.match(symbol))
        if option:
            owner = None
            for text in unit["texts"]:
                word = text.split()[0] if text else ""
                if word and word not in ("GUARD12",):
                    owner = OPTION_OWNER.get(word, f"option {word}")
                    break
            owner = owner or "Flatten guard"
        else:
            owner = STOCK_OWNER.get(symbol, symbol)
        open_qty = unit["bought"] - unit["sold"]
        rows.append({
            "et_date": date,
            "agent": owner,
            "symbol": symbol,
            "instrument": "option" if option else "share",
            "bought_qty": unit["bought"],
            "sold_qty": unit["sold"],
            "cash_flow": round(unit["quote"], 2),
            "left_open_at_settlement": symbol_net[symbol] if abs(symbol_net[symbol]) > 1e-9 else "",
            "carried_overnight": "yes" if abs(open_qty) > 1e-9 and abs(symbol_net[symbol]) < 1e-9 else "",
            "first_fill_et": unit["first"].strftime("%H:%M:%S"),
            "last_fill_et": unit["last"].strftime("%H:%M:%S"),
            "first_order_text": unit["texts"][0] if unit["texts"] else "",
            "order_like": order_like,
        })
        agg = totals[owner]
        agg["units"] += 1
        agg["orders"] += 1
        agg["cash_flow"] += unit["quote"]
        if abs(symbol_net[symbol]) > 1e-9:
            agg["open_units"] += 1

    with (EV / "agent_attribution.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=[k for k in rows[0] if k != "order_like"])
        w.writeheader()
        for r in rows:
            w.writerow({k: v for k, v in r.items() if k != "order_like"})
    return rows, totals


def read_equity() -> list[dict]:
    out = []
    for line in (STATE / "equity_history.jsonl").read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "equity" in e:
            out.append(e)
    return out


def write_daily(orders: list[dict], units: list[dict], equity: list[dict]) -> list[dict]:
    days: dict[str, dict] = collections.defaultdict(
        lambda: {"orders": 0, "filled": 0, "cancelled": 0, "rejected": 0,
                 "cash_flow": 0.0, "agents": set()})
    for o in orders:
        d = et_time(o).strftime("%Y-%m-%d")
        row = days[d]
        row["orders"] += 1
        status = STATUS_LABEL.get(str(o.get("status")), "?")
        row["filled" if status == "filled" else "cancelled" if status == "cancelled" else "rejected"] += 1
        if status == "filled":
            row["agents"].add(owner_of(o))
            row["cash_flow"] += cash_flow(o)
    closes: dict[str, float] = {}
    for e in equity:
        closes[e["et_date"]] = float(e["equity"])

    rows, prev = [], None
    for date in sorted(days):
        close = closes.get(date)
        row = {
            "et_date": date,
            "orders": days[date]["orders"],
            "filled": days[date]["filled"],
            "cancelled": days[date]["cancelled"],
            "rejected": days[date]["rejected"],
            "realized_from_fills": round(days[date]["cash_flow"], 2),
            "equity_close": "" if close is None else round(close, 3),
            "day_pnl_equity": "" if close is None or prev is None else round(close - prev, 3),
            "agents": "; ".join(sorted(days[date]["agents"])),
        }
        rows.append(row)
        if close is not None:
            prev = close
    with (EV / "daily_results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return rows


def clip(value):
    if isinstance(value, str) and len(value) > 280:
        return value[:277] + "..."
    if isinstance(value, (dict, list)):
        text = json.dumps(value, default=str)
        if len(text) > 700:
            return text[:697] + "..."
    return value


def write_decisions() -> int:
    count = 0
    with (EV / "decisions.jsonl").open("w") as out:
        for stem, keep in DECISION_EVENTS.items():
            path = STATE / f"{stem}_events.jsonl"
            if not path.exists():
                continue
            for line in path.read_text(errors="replace").splitlines():
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("event") not in keep:
                    continue
                ts_et = e.get("ts_et") or e.get("ts")
                if not ts_et and e.get("ts_sgt"):
                    ts_et = datetime.fromisoformat(e["ts_sgt"]).astimezone(ET).isoformat()
                if not ts_et:
                    continue
                if not (WINDOW_START <= ts_et[:10] <= WINDOW_END):
                    continue
                rec = {"ts_et": ts_et, "agent": AGENT_LABEL[stem], "event": e["event"]}
                for k, v in e.items():
                    if k in ("ts_et", "ts", "ts_sgt", "event"):
                        continue
                    rec[k] = clip(v)
                out.write(json.dumps(rec, default=str) + "\n")
                count += 1
    return count


def equity_stats(equity: list[dict]) -> dict:
    series = [float(e["equity"]) for e in equity]
    peak_i = max(range(len(series)), key=lambda i: series[i])
    peak = series[peak_i]
    trough_i = min(range(peak_i, len(series)), key=lambda i: series[i])
    return {
        "first": series[0], "last": series[-1],
        "peak": peak, "peak_at": equity[peak_i]["t"],
        "trough": series[trough_i], "trough_at": equity[trough_i]["t"],
        "max_dd_pct": (series[trough_i] - peak) / peak * 100,
        "min": min(series), "min_at": equity[series.index(min(series))]["t"],
    }


def write_metrics(orders, fills, units, totals, daily, equity) -> None:
    stats = equity_stats(equity)
    first_day = min(r["et_date"] for r in daily)
    last_day = max(r["et_date"] for r in daily)
    filled_cf = sum(r["cash_flow"] for r in units)
    lines = [
        "# Evidence summary (generated)",
        "",
        f"Window: {WINDOW_START} to {WINDOW_END} (ET). Account 5829806, US paper, funded at "
        f"US${START_EQUITY:,.2f}.",
        f"Order record: {len(orders)} orders from {first_day} to {last_day}; "
        f"{len(fills)} filled, "
        f"{sum(1 for o in orders if str(o.get('status')) == '5')} cancelled, "
        f"{sum(1 for o in orders if o.get('status') is None)} rejected by the broker.",
        "",
        "## Account result (broker balance)",
        f"- Start: US${START_EQUITY:,.2f}",
        f"- End: US${stats['last']:,.2f} ({(stats['last'] - START_EQUITY) / START_EQUITY * 100:+.2f}%)",
        f"- Peak equity in the recorded series: US${stats['peak']:,.2f} at {stats['peak_at']} "
        f"({(stats['peak'] - START_EQUITY) / START_EQUITY * 100:+.2f}% versus start)",
        f"- Maximum drawdown: {stats['max_dd_pct']:.2f}% (peak US${stats['peak']:,.2f} to "
        f"US${stats['trough']:,.2f} at {stats['trough_at']})",
        f"- Lowest equity: US${stats['min']:,.2f} at {stats['min_at']}",
        "- Equity samples exist from 2026-11-23 11:53 ET only; the earlier sessions have "
        "order-level fills but no persisted equity series.",
        "",
        "Note on the two P&L measures: the sum of realised cash flow from fills is "
        f"US${filled_cf:,.2f}, while the balance moved {(stats['last'] - START_EQUITY):+,.2f}. "
        "The difference is not attributable from the endpoints available: option premium "
        "left without an offsetting sell (two long legs on 2026-11-25) is carried at cost in "
        "the fill sum, and the simulator exposes no fee endpoint. The balance is treated as "
        "authoritative throughout this submission.",
        "",
        "## Per strategy (realised cash flow from fills)",
        "",
        "| Strategy | Unit-days | Cash flow (US$) | Units left open at settlement |",
        "| --- | --- | --- | --- |",
    ]
    for agent in sorted(totals, key=lambda a: totals[a]["cash_flow"]):
        t = totals[agent]
        lines.append(f"| {agent} | {t['units']} | {t['cash_flow']:+.2f} | {t['open_units']} |")
    lines += ["", "## Per ET day", "",
              "| Date | Orders | Filled | Cancelled | Rejected | Realised from fills | Equity close | Day P&L |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in daily:
        eq = f"{r['equity_close']:,.2f}" if r["equity_close"] != "" else "n/a"
        pnl = f"{r['day_pnl_equity']:+,.2f}" if r["day_pnl_equity"] != "" else "n/a"
        lines.append(f"| {r['et_date']} | {r['orders']} | {r['filled']} | {r['cancelled']} | "
                     f"{r['rejected']} | {r['realized_from_fills']:+,.2f} | {eq} | {pnl} |")
    (EV / "metrics.md").write_text("\n".join(lines) + "\n")


def main() -> int:
    orders = load_orders()
    write_orders(orders)
    fills = write_fills(orders)
    units, totals = attribute(fills)
    equity = read_equity()
    daily = write_daily(orders, units, equity)
    decisions = write_decisions()
    write_metrics(orders, fills, units, totals, daily, equity)
    print(f"orders {len(orders)} fills {len(fills)} units {len(units)} decisions {decisions}")
    for agent in sorted(totals):
        print(f"  {agent:<28} {totals[agent]['cash_flow']:+10.2f} units={totals[agent]['units']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
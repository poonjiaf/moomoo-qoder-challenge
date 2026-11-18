#!/usr/bin/env python3
"""Premarket gap scanner and candidate cards (read-only) for account 5829806.

Fetches premarket snapshots and daily bars, applies hard data-quality gates, and
emits candidate cards for the execution step. It never places, modifies, or
cancels orders.

Usage:
    python3 premarket.py                 # scan and print status
    python3 premarket.py --require-open  # exit non-zero unless US premarket is open
    python3 premarket.py --json          # machine-readable output
    python3 premarket.py --write         # also write review/premarket_<date>.md

Exit codes: 0 = scan ok, 1 = data error, 3 = premarket closed (with --require-open).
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
UNIVERSE = ["US.SPY", "US.QQQ", "US.TQQQ", "US.SQQQ", "US.SOXL", "US.SOXS", "US.SOXX"]

ET = ZoneInfo("America/New_York")
SGT = ZoneInfo("Asia/Singapore")

RISK_STATE_PATH = Path(__file__).resolve().parent / "state" / "risk_state.json"
INITIAL_EQUITY = 100_000.0
PAUSE_DD = 0.20
LIQUIDATE_DD = 0.40

RISK_PCT = 0.0025          # half size in premarket (0.25% of equity)
MAX_NOTIONAL_PCT = 0.025   # half of the 5% position cap
MAX_CARDS = 2
MAX_ORDERS = 1

MAX_STALE_SECONDS = 300
MAX_SPREAD_PCT = 0.0030
MIN_PRE_VOLUME = 10_000
MAX_ABS_GAP = 0.04
MIN_PRE_BARS = 2
MAX_BAR_AGE_SECONDS = 180


def moomoo_bin() -> str:
    found = shutil.which("moomoo")
    if found:
        return found
    fallback = Path.home() / ".moomoo" / "bin" / "moomoo"
    if fallback.exists():
        return str(fallback)
    raise FileNotFoundError("moomoo CLI not found in PATH or ~/.moomoo/bin")


def cli_json(args: list[str]):
    cmd = [moomoo_bin(), *args, "--format", "json", "--source", "skill"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return json.loads(proc.stdout or "{}")


def find_list(payload, *names):
    if isinstance(payload, list):
        return payload
    for name in names:
        value = payload.get(name) if isinstance(payload, dict) else None
        if isinstance(value, list):
            return value
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, list):
                return value
    return []


def num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def ema(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    k = 2 / (period + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def atr(rows: list[dict], period: int = 14) -> float:
    if len(rows) < 2:
        return 0.0
    trs = []
    for prev, cur in zip(rows, rows[1:]):
        high = num(cur.get("high_price"))
        low = num(cur.get("low_price"))
        prev_close = num(prev.get("close_price"))
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    window = trs[-period:]
    return sum(window) / len(window) if window else 0.0


def session_state(now_et: datetime) -> tuple[str, bool]:
    if now_et.weekday() >= 5:
        return "closed (weekend)", False
    minutes = now_et.hour * 60 + now_et.minute
    if minutes < 4 * 60:
        return "overnight", False
    if minutes < 9 * 60 + 30:
        return "pre-market", True
    if minutes < 16 * 60:
        return "regular", False
    if minutes < 20 * 60:
        return "after-hours", False
    return "overnight", False


def risk_status(equity: float) -> dict:
    """Drawdown state from the persisted high-water mark. Read-only."""
    state = {}
    try:
        state = json.loads(RISK_STATE_PATH.read_text())
    except (OSError, ValueError):
        pass
    peak = max(num(state.get("peak_equity"), INITIAL_EQUITY), INITIAL_EQUITY, equity)
    dd = (peak - equity) / peak if peak > 0 else 0.0
    paused = bool(state.get("paused"))
    liquidated = bool(state.get("liquidated"))
    if liquidated or dd >= LIQUIDATE_DD:
        level = "LIQUIDATE"
    elif paused or dd >= PAUSE_DD:
        level = "PAUSE"
    else:
        level = "NORMAL"
    if level == "LIQUIDATE":
        reason = state.get("liquidate_reason") or f"drawdown {dd:.2%} >= 40%"
    elif level == "PAUSE":
        reason = state.get("pause_reason") or f"drawdown {dd:.2%} >= 20%"
    else:
        reason = None
    return {
        "peak_equity": peak,
        "equity": equity,
        "drawdown_pct": round(dd, 6),
        "level": level,
        "blocked": level != "NORMAL",
        "reason": reason,
    }


def today_premarket_bars(symbol: str, now_et: datetime) -> list[dict]:
    """1-minute bars from today's 04:00-09:30 ET premarket, oldest first.

    Anchored to the ET calendar date because snapshot pre_* fields keep the
    previous session's premarket values until the new session starts printing.
    """
    payload = cli_json(["kline", symbol, "-n", "350", "--ktype", "1", "--extended-time", "1"])
    bars = []
    for row in find_list(payload, "kline_list"):
        ts = num(row.get("time_key")) / 1000
        if ts <= 0:
            continue
        when = datetime.fromtimestamp(ts, ET)
        minutes = when.hour * 60 + when.minute
        if when.date() == now_et.date() and 4 * 60 <= minutes <= 9 * 60 + 30:
            bars.append({**row, "_et": when})
    bars.sort(key=lambda r: num(r.get("time_key")))
    return bars


def prev_session_close(daily: list[dict], today_et: datetime) -> tuple[float, list[dict]]:
    """Last completed daily close and completed daily rows (today's partial excluded)."""
    completed = [r for r in daily if str(r.get("date")) != today_et.strftime("%Y%m%d")]
    close = num(completed[-1].get("close_price")) if completed else 0.0
    return close, completed


def scan(now_et: datetime, equity: float) -> dict:
    snaps = find_list(cli_json(["snapshot", *UNIVERSE]), "snapshot", "snapshot_list")
    by_code = {s.get("code"): s for s in snaps}
    now_ms = now_et.timestamp() * 1000

    rows = []
    for symbol in UNIVERSE:
        snap = by_code.get(symbol, {})
        daily = find_list(cli_json(["kline", symbol, "-n", "80", "--ktype", "2"]), "kline_list")
        prev_close, completed = prev_session_close(daily, now_et)
        closes = [num(r.get("close_price")) for r in completed if num(r.get("close_price")) > 0]
        e20 = ema(closes[-60:], 20)
        e50 = ema(closes[-60:], 50)
        day_atr = atr(completed[-30:], 14)

        bars = today_premarket_bars(symbol, now_et)
        bar_volume = sum(num(b.get("volume")) for b in bars)
        bar_turnover = sum(num(b.get("turnover")) for b in bars)
        pre_vwap = (bar_turnover / bar_volume) if bar_volume > 0 else 0.0
        pre_price = num(bars[-1].get("close_price")) if bars else 0.0
        bar_age = (now_et - bars[-1]["_et"]).total_seconds() if bars else 1e9

        bid = num(snap.get("bid_price"))
        ask = num(snap.get("ask_price"))
        update_ms = num(snap.get("update_time"))
        stale = (now_ms - update_ms) / 1000 if update_ms > 0 else 1e9
        gap = (pre_price - prev_close) / prev_close if prev_close > 0 and pre_price > 0 else 0.0
        mid = (bid + ask) / 2 if bid > 0 and ask > 0 else pre_price
        spread = (ask - bid) / mid if mid > 0 and ask > 0 and bid > 0 else 1.0
        tradable = str(snap.get("sec_status", "NORMAL")).upper() == "NORMAL" and not snap.get("suspension")
        trend_up = bool(closes) and closes[-1] > e20 > e50

        gates = {
            "live_feed": tradable and stale <= MAX_STALE_SECONDS,
            "premarket_bars": len(bars) >= MIN_PRE_BARS and bar_age <= MAX_BAR_AGE_SECONDS,
            "spread_ok": spread <= MAX_SPREAD_PCT,
            "pre_volume_ok": bar_volume >= MIN_PRE_VOLUME,
            "gap_within_band": 0 < abs(gap) <= MAX_ABS_GAP,
            "above_premarket_vwap": pre_price > pre_vwap > 0,
            "daily_trend_up": trend_up,
        }
        passed = all(gates.values())

        card = None
        if passed:
            entry = ask if ask > 0 else pre_price * 1.001
            stop = entry - 1.5 * day_atr
            risk_per_share = entry - stop
            risk_budget = equity * RISK_PCT
            notional_cap = equity * MAX_NOTIONAL_PCT
            qty = 0
            if risk_per_share > 0 and entry > 0:
                qty = min(math.floor(risk_budget / risk_per_share), math.floor(notional_cap / entry))
            if qty >= 1:
                target = entry + 2 * risk_per_share
                score = (
                    ((e20 / e50 - 1) * 100 if e50 else 0)
                    + (gap * 100) * 0.5
                    + math.log10(max(bar_volume, 1)) * 0.1
                )
                card = {
                    "symbol": symbol,
                    "name": snap.get("name", ""),
                    "entry_limit": round(entry, 2),
                    "stop": round(stop, 2),
                    "target": round(target, 2),
                    "qty": qty,
                    "notional": round(qty * entry, 2),
                    "risk_usd": round(qty * risk_per_share, 2),
                    "score": round(score, 3),
                    "invalidation": "premarket VWAP loss with volume, or no fill by 09:25 ET",
                }

        rows.append(
            {
                "symbol": symbol,
                "gates": gates,
                "passed": passed,
                "metrics": {
                    "pre_price": pre_price,
                    "prev_close": prev_close,
                    "gap_pct": round(gap * 100, 3),
                    "pre_volume": int(bar_volume),
                    "pre_vwap": round(pre_vwap, 3),
                    "pre_bars": len(bars),
                    "bar_age_sec": int(bar_age) if bar_age < 1e8 else None,
                    "spread_pct": round(spread * 100, 3),
                    "quote_age_sec": int(stale) if stale < 1e8 else None,
                    "ema20": round(e20, 3),
                    "ema50": round(e50, 3),
                    "atr14": round(day_atr, 3),
                },
                "card": card,
            }
        )

    cards = sorted([r["card"] for r in rows if r["card"]], key=lambda c: c["score"], reverse=True)[:MAX_CARDS]
    decision = "EXECUTE" if cards else "NO_TRADE"
    return {
        "account": ACCOUNT_ID,
        "equity": equity,
        "rows": rows,
        "cards": cards,
        "decision": decision,
        "max_orders": MAX_ORDERS,
        "policy": {
            "risk_pct": RISK_PCT,
            "max_notional_pct": MAX_NOTIONAL_PCT,
            "session": "EXTENDED",
            "order_type": "limit",
        },
    }


def render_markdown(report: dict, now_sgt: datetime, now_et: datetime) -> str:
    risk = report.get("risk", {})
    lines = [
        f"# Premarket Scan — {now_sgt.strftime('%Y-%m-%d %H:%M')} SGT / {now_et.strftime('%H:%M')} ET",
        "",
        f"- Session: {report['session']} (premarket open: {report['premarket_open']})",
        f"- Equity: {report['equity']:,.2f} | Decision: **{report['decision']}** | Max orders: {report['max_orders']}",
        f"- Risk guard: {risk.get('level', 'n/a')} — drawdown {risk.get('drawdown_pct', 0):.2%} from peak "
        f"{risk.get('peak_equity', 0):,.2f} (pause 20% / liquidate 40%)",
    ]
    if risk.get("blocked"):
        lines.append(f"- BLOCKED by risk guard: {risk.get('reason')}")
    lines += [
        "",
        "## Gate results",
        "",
        "| Symbol | Gap % | Pre vol | Bars | Spread % | VWAP | Trend | Pass |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in report["rows"]:
        m = r["metrics"]
        lines.append(
            f"| {r['symbol']} | {m['gap_pct']:+.2f} | {m['pre_volume']:,} | {m['pre_bars']} | {m['spread_pct']:.3f} | "
            f"{'above' if r['gates']['above_premarket_vwap'] else 'below'} | "
            f"{'up' if r['gates']['daily_trend_up'] else 'no'} | "
            f"{'PASS' if r['passed'] else 'FAIL'} |"
        )

    if report["cards"]:
        lines += ["", "## Candidate cards", ""]
        for c in report["cards"]:
            lines += [
                f"### {c['symbol']} — {c['name']}",
                f"- Entry limit: {c['entry_limit']:.2f}",
                f"- Stop: {c['stop']:.2f} | Target: {c['target']:.2f}",
                f"- Qty: {c['qty']} | Notional: {c['notional']:,.2f} | Risk: {c['risk_usd']:,.2f}",
                f"- Invalidation: {c['invalidation']}",
                f"- Score: {c['score']}",
                "",
            ]
    else:
        if risk.get("blocked"):
            lines += ["", f"Scan skipped: risk guard is {risk['level']}. No order may be placed.", ""]
        else:
            lines += ["", "No card passed every gate. No order should be placed.", ""]

    lines += [
        "## Execution rules",
        "",
        "- Limit orders only, `--session EXTENDED`, at most 1 order today in the premarket window.",
        "- Size must come from the card; never increase price or quantity.",
        "- Cancel if unfilled by 09:25 ET; no new premarket entries after 09:00 ET.",
        "- Flat by 15:55 ET; stop is hard.",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only premarket scanner")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--require-open", action="store_true")
    args = parser.parse_args()

    now_sgt = datetime.now(SGT)
    now_et = now_sgt.astimezone(ET)
    state, is_open = session_state(now_et)

    if args.require_open and not is_open:
        print(f"premarket closed: session={state} ({now_et.strftime('%H:%M')} ET); no scan")
        return 3

    try:
        funds = cli_json(["sim", "account", "funds", "--account", ACCOUNT_ID])
    except Exception as exc:  # noqa: BLE001
        print(f"premarket error: {exc}", file=sys.stderr)
        return 1

    equity = num(funds.get("total_asset") or funds.get("totalAsset"), 100_000.0)
    risk = risk_status(equity)
    if risk["blocked"]:
        report = {
            "account": ACCOUNT_ID,
            "equity": equity,
            "rows": [],
            "cards": [],
            "decision": "NO_TRADE",
            "max_orders": MAX_ORDERS,
            "policy": {
                "risk_pct": RISK_PCT,
                "max_notional_pct": MAX_NOTIONAL_PCT,
                "session": "EXTENDED",
                "order_type": "limit",
            },
            "risk": risk,
        }
    else:
        try:
            report = scan(now_et, equity)
        except Exception as exc:  # noqa: BLE001
            print(f"premarket error: {exc}", file=sys.stderr)
            return 1
        report["risk"] = risk

    report = {
        "generated_at_sgt": now_sgt.isoformat(timespec="seconds"),
        "et_time": now_et.isoformat(timespec="seconds"),
        "session": state,
        "premarket_open": is_open,
        **report,
    }
    if not is_open:
        report["decision"] = "NO_TRADE"
        report["cards"] = []
        report["reason"] = f"premarket not open ({state})"
    elif risk["blocked"]:
        report["reason"] = f"risk guard: {risk['level']} — {risk['reason']}"

    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(render_markdown(report, now_sgt, now_et))

    if args.write:
        out_dir = Path(__file__).parent / "review"
        out_dir.mkdir(exist_ok=True)
        path = out_dir / f"premarket_{now_sgt.strftime('%Y%m%d_%H%M')}.md"
        path.write_text(render_markdown(report, now_sgt, now_et))
        print(f"\nwritten: {path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""1-minute market monitor for the challenge universe (read-only).

Covers SPY, QQQ, TQQQ, SQQQ, SOXL, SOXS, SOXX, and the SPX index, plus the
at-the-money 0DTE straddle wherever a same-day expiry actually exists.

Usage:
    python3 market_monitor.py                     # one snapshot, text
    python3 market_monitor.py --json              # one snapshot, JSON
    python3 market_monitor.py --no-straddle       # skip option-chain work
    python3 market_monitor.py --interval 60 --ticks 30   # watch for 30 minutes

Writes state/monitor_latest.json on every successful tick. Never trades.
Exit codes: 0 = collected, 1 = data error.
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

SGT = ZoneInfo("Asia/Singapore")
ET = ZoneInfo("America/New_York")

UNIVERSE = ["US.SPY", "US.QQQ", "US.TQQQ", "US.SQQQ", "US.SOXL", "US.SOXS", "US.SOXX", "US..SPX"]

MOVE_5M_PCT = 0.008
VOLUME_RATIO_ALERT = 3.0
MAX_SPREAD_PCT = 0.0030
STALE_SECONDS = 180
STRADDLE_SPREAD_PCT = 0.08
RICH_PREMIUM_PCT = 0.02
OPTION_STALE_SECONDS = 300

BASE_DIR = Path(__file__).resolve().parent
STATE_PATH = BASE_DIR / "state" / "monitor_latest.json"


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
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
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


def market_open(now_et: datetime) -> bool:
    if now_et.weekday() >= 5:
        return False
    minutes = now_et.hour * 60 + now_et.minute
    return 4 * 60 <= minutes < 20 * 60


def session_name(now_et: datetime) -> str:
    if now_et.weekday() >= 5:
        return "closed (weekend)"
    minutes = now_et.hour * 60 + now_et.minute
    if minutes < 4 * 60:
        return "overnight"
    if minutes < 9 * 60 + 30:
        return "pre-market"
    if minutes < 16 * 60:
        return "regular"
    if minutes < 20 * 60:
        return "after-hours"
    return "overnight"


def minute_bars(symbol: str, now_et: datetime) -> list[dict]:
    payload = cli_json(["kline", symbol, "-n", "350", "--ktype", "1", "--extended-time", "1"])
    rows = []
    for row in find_list(payload, "kline_list"):
        ts = num(row.get("time_key")) / 1000
        if ts <= 0:
            continue
        rows.append({**row, "_et": datetime.fromtimestamp(ts, ET)})
    rows.sort(key=lambda r: num(r.get("time_key")))
    return rows


def bar_metrics(bars: list[dict], now_et: datetime, market_is_open: bool) -> dict:
    if not bars:
        return {"bar_time_et": None, "bar_age_sec": None}
    today = [b for b in bars if b["_et"].date() == now_et.date()]
    last = bars[-1]
    close = num(last.get("close_price"))
    prev = num(bars[-2].get("close_price")) if len(bars) > 1 else close
    five = num(bars[-6].get("close_price")) if len(bars) > 5 else prev
    volumes = [num(b.get("volume")) for b in bars]
    prior = volumes[-21:-1]
    avg_vol = sum(prior) / len(prior) if prior else 0.0
    first_today = num(today[0].get("close_price")) if today else close
    turnover_today = sum(num(b.get("turnover")) for b in today)
    volume_today = sum(num(b.get("volume")) for b in today)
    return {
        "bar_time_et": last["_et"].isoformat(timespec="seconds"),
        "bar_age_sec": int((now_et - last["_et"]).total_seconds()),
        "last": close,
        "change_1m_pct": (close - prev) / prev * 100 if prev else 0.0,
        "change_5m_pct": (close - five) / five * 100 if five else 0.0,
        "session_change_pct": (close - first_today) / first_today * 100 if first_today else 0.0,
        "volume": int(num(last.get("volume"))),
        "volume_ratio": (num(last.get("volume")) / avg_vol) if avg_vol > 0 else 0.0,
        "session_vwap": (turnover_today / volume_today) if volume_today > 0 else 0.0,
        "session_volume": int(volume_today),
        "bars_today": len(today),
        "stale": market_is_open and (now_et - last["_et"]).total_seconds() > STALE_SECONDS,
    }


def options_session_open(now_et: datetime) -> bool:
    if now_et.weekday() >= 5:
        return False
    minutes = now_et.hour * 60 + now_et.minute
    return 9 * 60 + 30 <= minutes < 16 * 60


def underlying_alerts(m: dict, spread_pct: float | None) -> list[str]:
    alerts = []
    if m.get("stale"):
        alerts.append(f"STALE bar {m.get('bar_age_sec')}s")
    if abs(m.get("change_5m_pct", 0.0)) >= MOVE_5M_PCT * 100:
        alerts.append(f"MOVE 5m {m['change_5m_pct']:+.2f}%")
    if m.get("volume_ratio", 0.0) >= VOLUME_RATIO_ALERT:
        alerts.append(f"VOLUME {m['volume_ratio']:.1f}x")
    if spread_pct is not None and spread_pct > MAX_SPREAD_PCT:
        alerts.append(f"SPREAD {spread_pct:.2%}")
    return alerts


def quote_mid(q: dict) -> float:
    bid = num(pick(q, "bid_price"))
    ask = num(pick(q, "ask_price"))
    last = num(pick(q, "last_price"))
    if bid > 0 and ask > 0:
        return (bid + ask) / 2
    return last


def leg(q: dict) -> dict:
    bid = num(pick(q, "bid_price"))
    ask = num(pick(q, "ask_price"))
    mid = quote_mid(q)
    return {
        "code": pick(q, "code"),
        "bid": bid,
        "ask": ask,
        "last": num(pick(q, "last_price")),
        "mid": round(mid, 4),
        "volume": int(num(pick(q, "volume"))),
        "open_interest": int(num(pick(q, "option_open_interest"))),
        "iv": round(num(pick(q, "option_implied_volatility")), 2),
        "delta": round(num(pick(q, "delta")), 4),
        "spread_pct": round(((ask - bid) / mid) if mid > 0 and ask > 0 and bid > 0 else 1.0, 6),
        "data_date": pick(q, "data_date"),
    }


def same_day_chain(symbol: str, today: str) -> list[dict]:
    payload = cli_json(["option", "chain", symbol, "--start", today, "--end", today])
    return find_list(payload, "option_chain")


def straddle_for(symbol: str, spot: float, now_et: datetime) -> dict:
    today = now_et.strftime("%Y-%m-%d")
    try:
        contracts = same_day_chain(symbol, today)
    except Exception as exc:  # noqa: BLE001
        return {"symbol": symbol, "applicable": None, "error": str(exc)}
    if not contracts:
        return {"symbol": symbol, "applicable": False, "reason": "no same-day expiry"}

    strikes: dict[float, dict] = {}
    for c in contracts:
        strike = num(pick(c, "strike_price"))
        kind = str(pick(c, "option_type", default="")).upper()
        if strike > 0 and kind in {"CALL", "PUT"}:
            strikes.setdefault(strike, {})[kind] = pick(c, "code")
    pairs = {s: v for s, v in strikes.items() if "CALL" in v and "PUT" in v}
    if not pairs:
        return {"symbol": symbol, "applicable": False, "reason": "no paired call/put strikes"}
    strike = min(pairs, key=lambda s: abs(s - spot)) if spot > 0 else min(pairs)
    codes = [pairs[strike]["CALL"], pairs[strike]["PUT"]]

    quotes = {row.get("code"): row for row in find_list(cli_json(["snapshot", *codes]), "snapshot", "snapshot_list")}
    call = leg(quotes.get(codes[0], {}))
    put = leg(quotes.get(codes[1], {}))
    mid = call["mid"] + put["mid"]
    multiplier = num(pick(quotes.get(codes[0], {}), "option_contract_multiplier"), 100.0) or 100.0

    def is_live(q: dict) -> bool:
        if str(pick(q, "data_date")) != today:
            return False
        update = num(pick(q, "update_time"))
        if update <= 0:
            return False
        return (now_et.timestamp() * 1000 - update) / 1000 <= OPTION_STALE_SECONDS

    quotes_live = options_session_open(now_et) and is_live(quotes.get(codes[0], {})) and is_live(quotes.get(codes[1], {}))
    alerts = []
    if options_session_open(now_et) and not quotes_live:
        alerts.append("OPTIONS_STALE")
    if max(call["spread_pct"], put["spread_pct"]) > STRADDLE_SPREAD_PCT:
        alerts.append("WIDE_STRADDLE")
    breakeven = (mid / spot) if spot > 0 else 0.0
    if breakeven >= RICH_PREMIUM_PCT:
        alerts.append("RICH_PREMIUM")

    return {
        "symbol": symbol,
        "applicable": True,
        "expiry": today,
        "strike": strike,
        "spot": round(spot, 2),
        "call": call,
        "put": put,
        "straddle_mid": round(mid, 4),
        "straddle_cost_usd": round(mid * multiplier, 2),
        "breakeven_move_pct": round(breakeven, 6),
        "options_session_open": options_session_open(now_et),
        "quotes_live": quotes_live,
        "alerts": alerts,
    }


def collect(fetch_straddles: bool, now_et: datetime) -> dict:
    open_now = market_open(now_et)
    snaps = {
        pick(row, "code"): row
        for row in find_list(cli_json(["snapshot", *UNIVERSE]), "snapshot", "snapshot_list")
    }

    tickers = []
    spots: dict[str, float] = {}
    for symbol in UNIVERSE:
        snap = snaps.get(symbol, {})
        bars = minute_bars(symbol, now_et)
        m = bar_metrics(bars, now_et, open_now)
        bid = num(pick(snap, "bid_price"))
        ask = num(pick(snap, "ask_price"))
        spot = m.get("last") or num(pick(snap, "last_price"))
        spots[symbol] = spot
        tradable = symbol != "US..SPX"
        spread = ((ask - bid) / ((ask + bid) / 2)) if tradable and bid > 0 and ask > 0 else None
        tickers.append(
            {
                "symbol": symbol,
                "name": pick(snap, "name", default=""),
                **m,
                "spread_pct": round(spread, 6) if spread is not None else None,
                "alerts": underlying_alerts(m, spread),
            }
        )

    straddles = []
    if fetch_straddles:
        for symbol in UNIVERSE:
            straddles.append(straddle_for(symbol, spots.get(symbol, 0.0), now_et))

    return {
        "generated_at_sgt": datetime.now(SGT).isoformat(timespec="seconds"),
        "et_time": now_et.isoformat(timespec="seconds"),
        "session": session_name(now_et),
        "market_open": open_now,
        "thresholds": {
            "move_5m_pct": MOVE_5M_PCT * 100,
            "volume_ratio": VOLUME_RATIO_ALERT,
            "max_spread_pct": MAX_SPREAD_PCT * 100,
            "stale_seconds": STALE_SECONDS,
        },
        "tickers": tickers,
        "straddles": straddles,
    }


def render(report: dict) -> str:
    lines = [
        f"MARKET MONITOR {report['generated_at_sgt']} SGT / {report['et_time'][11:16]} ET — {report['session']}"
        f"{' (open)' if report['market_open'] else ' (closed)'}",
        "",
        f"{'Symbol':<9} {'Last':>10} {'Bar':>5} {'1m%':>7} {'5m%':>7} {'Sess%':>7} {'Vol x':>6} {'VWAP':>10} {'Spread':>7}",
    ]
    for t in report["tickers"]:
        last = t.get("last")
        last_s = f"{last:,.2f}" if last else "n/a"
        bar = (t.get("bar_time_et") or "")[11:16] or "n/a"
        vwap = t.get("session_vwap") or 0
        vwap_s = f"{vwap:,.2f}" if vwap else "n/a"
        spread = t.get("spread_pct")
        spread_s = f"{spread * 100:.3f}%" if spread is not None else "n/a"
        lines.append(
            f"{t['symbol']:<9} {last_s:>10} {bar:>5} {t.get('change_1m_pct', 0):>+7.2f} {t.get('change_5m_pct', 0):>+7.2f}"
            f" {t.get('session_change_pct', 0):>+7.2f} {t.get('volume_ratio', 0):>6.1f} {vwap_s:>10}"
            f" {spread_s:>7}"
        )
        for alert in t.get("alerts", []):
            lines.append(f"    ! {alert}")

    if report["straddles"]:
        lines += ["", f"{'0DTE':<9} {'Strike':>9} {'Straddle':>9} {'BE move':>8} {'Call mid':>9} {'Put mid':>8} {'Live':>5}"]
        for s in report["straddles"]:
            if s.get("applicable") is not True:
                reason = s.get("reason") or s.get("error") or "unavailable"
                lines.append(f"{s['symbol']:<9} {'-':>9} {'-':>9} {'-':>8} {'-':>9} {'-':>8} {'no':>5}  {reason}")
                continue
            lines.append(
                f"{s['symbol']:<9} {s['strike']:>9,.2f} {s['straddle_mid']:>9.2f}"
                f" {s['breakeven_move_pct'] * 100:>7.2f}% {s['call']['mid']:>9.2f} {s['put']['mid']:>8.2f}"
                f" {'yes' if s['quotes_live'] else 'no':>5}"
            )
            for alert in s.get("alerts", []):
                lines.append(f"    ! {alert}")
        if any(s.get("applicable") is True for s in report["straddles"]):
            lines.append("  (0DTE quotes are live only 09:30-16:00 ET; outside that window they are last-session marks)")

    alerts = [f"{t['symbol']}: {a}" for t in report["tickers"] for a in t.get("alerts", [])]
    alerts += [f"{s['symbol']}: {a}" for s in report["straddles"] for a in (s.get("alerts") or [])]
    lines += ["", f"ALERTS: {len(alerts)}" if alerts else "ALERTS: none"]
    lines += [f"  - {a}" for a in alerts]
    return "\n".join(lines)


def write_latest(report: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, indent=2, default=str))
    tmp.replace(STATE_PATH)


def main() -> int:
    parser = argparse.ArgumentParser(description="1-minute market monitor (read-only)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--no-straddle", action="store_true", help="skip 0DTE straddle collection")
    parser.add_argument("--interval", type=int, default=60, help="seconds between loop ticks (min 15)")
    parser.add_argument("--ticks", type=int, default=1, help="number of ticks (1 = one-shot)")
    parser.add_argument("--straddle-every", type=int, default=5, help="refresh straddles every N ticks in a loop")
    parser.add_argument("--until", default="23:59", help="stop the loop at this ET time, HH:MM")
    args = parser.parse_args()

    try:
        hh, mm = [int(x) for x in args.until.split(":")]
    except ValueError:
        print("bad --until, expected HH:MM", file=sys.stderr)
        return 1
    until_minutes = hh * 60 + mm

    interval = max(15, args.interval)
    ticks = max(1, args.ticks)
    last_straddles = None
    failures = 0
    max_failures = 10

    for tick in range(ticks):
        now_et = datetime.now(ET)
        if now_et.hour * 60 + now_et.minute >= until_minutes:
            break
        fetch = not args.no_straddle and (last_straddles is None or tick % max(1, args.straddle_every) == 0)
        try:
            report = collect(fetch, now_et)
            failures = 0
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"market_monitor error ({failures}/{max_failures}): {exc}", file=sys.stderr)
            if failures >= max_failures:
                return 1
            time.sleep(interval)
            continue
        if not fetch and last_straddles is not None:
            report["straddles"] = last_straddles
        else:
            last_straddles = report["straddles"]
        write_latest(report)

        if args.json and ticks == 1:
            print(json.dumps(report, indent=2, default=str))
        else:
            print(render(report))
        if tick < ticks - 1:
            print("\n" + "-" * 80 + "\n", flush=True)
            time.sleep(interval)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

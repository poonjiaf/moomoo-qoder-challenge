#!/usr/bin/env python3
"""Fetch every paper order on 5829806 for the challenge window and cache it.

Read-only: `moomoo sim order history` only. Writes
submission/evidence/raw_orders.json and prints a status/qty census so the
status labels used in the report can be derived from the payload, not guessed.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "submission" / "evidence" / "raw_orders.json"
ET = ZoneInfo("America/New_York")


def us(d: dt.datetime) -> int:
    return int(d.timestamp() * 1_000_000)


def page(market: str, start: int, end: int, key: str | None) -> dict:
    args = [
        "moomoo", "sim", "order", "history",
        "--account", "5829806", "--market", market,
        "--start", str(start), "--end", str(end),
        "--page-size", "100", "--format", "json", "--source", "skill",
    ]
    if key:
        args += ["--next-key", key]
    p = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise SystemExit(f"history failed: {p.stderr.strip()[:300]}")
    return json.loads(p.stdout)


def fetch(market: str, start: int, end: int) -> list[dict]:
    rows: list[dict] = []
    key = None
    for _ in range(50):
        payload = page(market, start, end, key)
        batch = payload.get("data") or []
        if isinstance(batch, dict):
            batch = batch.get("orders") or batch.get("list") or []
        rows.extend(batch)
        pag = payload.get("pagination") or {}
        if not pag.get("has_more"):
            return rows
        key = pag.get("next_key")
        if not key:
            return rows
    raise SystemExit("pagination did not terminate")


def main() -> int:
    start = us(dt.datetime(2026, 11, 16, 0, 0, tzinfo=ET))
    end = us(dt.datetime(2026, 11, 29, 0, 0, tzinfo=ET))
    orders: dict[str, dict] = {}
    for market in ("US", "US_OPTION"):
        got = fetch(market, start, end)
        print(f"{market}: {len(got)} rows")
        for row in got:
            row["_market_query"] = market
            orders[str(row.get("order_id"))] = row
    merged = sorted(orders.values(), key=lambda r: int(r.get("create_time") or 0))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(merged, indent=1))

    census: dict[tuple, int] = {}
    for r in merged:
        key = (r.get("status"), r.get("cum_qty"), r.get("qty"))
        census[key] = census.get(key, 0) + 1
    print(f"unique orders: {len(merged)}")
    for (status, cum, qty), n in sorted(census.items(), key=lambda kv: -kv[1]):
        print(f"  status={status} cum={cum} qty={qty}: {n}")
    first = merged[0] if merged else {}
    last = merged[-1] if merged else {}
    for label, r in (("first", first), ("last", last)):
        t = dt.datetime.fromtimestamp(int(r["create_time"]) / 1e6, ET)
        print(f"{label}: {t:%Y-%m-%d %H:%M:%S} ET {r.get('symbol')} {r.get('text')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
#!/usr/bin/env python3
"""Fetch and cache 1-minute bars for the backtest (read-only, account 5829806 untouched)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
CACHE = BASE / "state" / "bars_1m"
ET = ZoneInfo("America/New_York")

PAGES = int(os.environ.get("PAGES", "4"))
PER_PAGE = 370


def cli() -> str:
    found = shutil.which("moomoo")
    return found or str(Path.home() / ".moomoo" / "bin" / "moomoo")


def run(args: list[str], attempts: int = 6) -> dict:
    for i in range(attempts):
        proc = subprocess.run(
            [cli(), *args, "--format", "json", "--source", "skill"],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if proc.returncode == 0:
            try:
                return json.loads(proc.stdout or "{}")
            except json.JSONDecodeError:
                pass
        wait = 9 if "RATE_LIMIT" in (proc.stderr or "") else 2 * (i + 1)
        time.sleep(wait)
    raise RuntimeError(f"{' '.join(args)} failed: {proc.stderr.strip()[:200]}")


def fetch(symbol: str) -> list[dict]:
    bars: dict[int, dict] = {}
    cursor = None
    for _ in range(PAGES):
        args = ["history-kline", symbol, "--ktype", "1", "--extended-time", "1", "-n", str(PER_PAGE)]
        if cursor:
            args += ["--next-time", str(cursor)]
        payload = run(args)
        data = payload.get("data") or {}
        page = data.get("kline_list") or []
        if not page:
            break
        for b in page:
            bars[int(b["time_key"])] = b
        cursor = data.get("next_time")
        if not cursor or not payload.get("pagination", {}).get("has_more"):
            break
        time.sleep(2.2)
    return [bars[k] for k in sorted(bars)]


def normalise(bars: list[dict]) -> list[dict]:
    out = []
    for b in bars:
        out.append(
            {
                "ts": int(b["time_key"]),
                "o": float(b.get("open") or b.get("open_price") or 0.0),
                "h": float(b.get("high") or b.get("high_price") or 0.0),
                "l": float(b.get("low") or b.get("low_price") or 0.0),
                "c": float(b.get("close") or b.get("close_price") or 0.0),
                "v": float(b.get("volume") or 0.0),
            }
        )
    return out


def main() -> int:
    symbols = sys.argv[1:] or ["US.SPY", "US.SOXX", "US.TQQQ", "US.SQQQ", "US.SOXL", "US.SOXS"]
    CACHE.mkdir(parents=True, exist_ok=True)
    for sym in symbols:
        bars = normalise(fetch(sym))
        path = CACHE / f"{sym.split('.')[-1]}.json"
        path.write_text(json.dumps(bars))
        first = datetime.fromtimestamp(bars[0]["ts"] / 1000, tz=ET) if bars else None
        last = datetime.fromtimestamp(bars[-1]["ts"] / 1000, tz=ET) if bars else None
        print(f"{sym:9} {len(bars):5} bars  {first} -> {last}")
        time.sleep(2.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

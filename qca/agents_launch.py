#!/usr/bin/env python3
"""Local launch of the challenge stack, independent of QCA and its DNS.

launchd (com.davidpoon.moomoo-agents-launch) fires this at 16:40 SGT on
weekdays; the script waits for 03:45 ET itself, because launchd schedules in
local time and a US DST change would otherwise move the start. If the fire
lands after 03:45 ET the stack starts at once, up to the 09:25 ET bound. The
QCA 03:58 ET automation stays as the redundant second path:
start_agents.sh skips whatever is already running, so whichever fires first
wins and the other is a no-op.

Why this exists: on 2026-11-25 a DNS outage ran 19:00 ET to 08:32 ET, so
`qca/launch.py` could not create a session at 03:58 ET and the whole stack sat
idle until a human started it at 09:31 ET. Nothing about starting ten local
processes needs the Qoder API.

Exit codes are 0 for every deliberate no-launch (weekend, holiday, outside the
window, already running) so launchd does not treat a correct decision as a
failure; start_agents.sh's own exit code is passed through when it runs.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
MARKER = ROOT / "state" / "launch_agents.json"
ET = ZoneInfo("America/New_York")

WINDOW_END = "2026-11-28"      # the challenge window closes 2026-11-28 23:59 SGT
WAIT_UNTIL = dtime(3, 45)      # 03:45 ET: ten minutes of slack before the bell
EARLIEST = dtime(3, 20)        # do not hold a launchd fire older than this
LATEST = dtime(9, 25)          # a late catch-up is allowed, a mid-session start is not
HOLIDAYS = {"2026-11-26"}      # Thanksgiving, US market closed

AGENTS = [
    "market_monitor.py", "bullish.py", "bearish.py", "bullishsoxl.py",
    "bearishsoxs.py", "dropdrop.py", "dairy.py", "otspread.py",
    "flatten_options.py", "audit.py",
]


def running_count() -> int:
    n = 0
    for pattern in AGENTS:
        if subprocess.run(["pgrep", "-f", pattern], capture_output=True).returncode == 0:
            n += 1
    return n


def gate(now_et: datetime, force_now: bool = False) -> str:
    """Return the no-launch reason, or "" to proceed.

    --now skips only the 03:20-09:25 time window; the date, weekday and holiday
    gates hold for a manual run too.
    """
    date_et = now_et.strftime("%Y-%m-%d")
    if date_et > WINDOW_END:
        return "window_closed"
    if now_et.weekday() >= 5:
        return "weekend"
    if date_et in HOLIDAYS:
        return "holiday"
    if not force_now and not (EARLIEST <= now_et.time() < LATEST):
        return "outside_window"
    return ""


def main() -> int:
    force_now = "--now" in sys.argv[1:]
    now = datetime.now(ET)
    date_et = now.strftime("%Y-%m-%d")

    LOGS.mkdir(exist_ok=True)
    log_path = LOGS / f"launch_agents_{datetime.now():%Y%m%d_%H%M%S}.log"

    def log(message: str) -> None:
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        line = f"{stamp} {message}"
        with open(log_path, "a") as fh:
            fh.write(line + "\n")
        print(line, flush=True)

    def marker(outcome: str, detail: str) -> None:
        MARKER.parent.mkdir(exist_ok=True)
        MARKER.write_text(json.dumps({
            "date_et": date_et,
            "outcome": outcome,
            "detail": detail,
            "at_sgt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "log": str(log_path.relative_to(ROOT)),
        }, indent=2) + "\n")

    log(f"start date_et={date_et} {now:%H:%M:%S} ET force_now={force_now}")

    reason = gate(now, force_now)
    if reason:
        log(f"{reason} — no launch")
        marker(reason, now.strftime("%Y-%m-%d %H:%M"))
        return 0

    if not force_now:
        while datetime.now(ET).time() < WAIT_UNTIL:
            log(f"waiting_for_0345 now={datetime.now(ET):%H:%M:%S} ET")
            time.sleep(30)

    have = running_count()
    log(f"pgrep matched {have}/{len(AGENTS)} agents")
    if have >= len(AGENTS):
        log("already_running — nothing to start")
        marker("already_running", f"{have}/{len(AGENTS)}")
        return 0

    try:
        socket.setdefaulttimeout(3)
        socket.getaddrinfo("openapi.moomoo.com", 443)
        log("dns openapi.moomoo.com ok")
    except OSError as exc:  # noqa: BLE001
        # the runners log ticker_error and retry, so a dead resolver delays
        # trading instead of losing the session
        log(f"dns openapi.moomoo.com FAILED {exc} — starting anyway")

    log("running start_agents.sh")
    with open(log_path, "a") as fh:
        rc = subprocess.run(["bash", "start_agents.sh"], cwd=ROOT,
                            stdout=fh, stderr=subprocess.STDOUT).returncode
    log(f"start_agents.sh exit {rc}")

    after = running_count()
    log(f"verify {after}/{len(AGENTS)} agents running")
    marker("launched" if after >= len(AGENTS) else "partial", f"{after}/{len(AGENTS)} rc={rc}")
    return rc


if __name__ == "__main__":
    sys.exit(main())

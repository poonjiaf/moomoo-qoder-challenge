#!/usr/bin/env python3
"""Local launch of the challenge stack, independent of QCA and its DNS.

launchd (com.davidpoon.moomoo-agents-launch) fires this every five minutes
(StartInterval 300) and the script decides for itself whether to act, in ET:
between 03:45 and 04:30 ET on a weekday it starts whatever is missing, so a
missed, reboot-lost or partially failed start is retried on the next tick
until it is complete. After 04:30 ET it only catches up a wholly dead stack
and never restarts one agent mid-session; nothing after 09:25 ET. The QCA
03:58 ET automation stays as the redundant second path: start_agents.sh skips
whatever is already running, so whichever fires first wins.

Why the watchdog: v1.52 shipped a single 16:40 SGT fire, so a Mac asleep at
that minute, a reboot, or an unloaded job lost the whole session with nothing
to retry it. A five-minute tick that gates on the ET clock has no single
moment to miss, and it also removes the old wait-for-03:45 loop, because a
tick that lands early simply does nothing and the next one runs.

Why this exists: on 2026-11-25 a DNS outage ran 19:00 ET to 08:32 ET, so
`qca/launch.py` could not create a session at 03:58 ET and the whole stack sat
idle until a human started it at 09:31 ET. Nothing about starting ten local
processes needs the Qoder API.

Exit codes are 0 for every deliberate no-launch (weekend, holiday, outside the
window, already running) so launchd does not treat a correct decision as a
failure; start_agents.sh's own exit code is passed through when it runs.
Idle ticks write no log file — the marker is only rewritten when the outcome
changes — so a five-minute cadence cannot flood logs/.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
MARKER = ROOT / "state" / "launch_agents.json"
ET = ZoneInfo("America/New_York")

WINDOW_END = "2026-11-28"      # the challenge window closes 2026-11-28 23:59 SGT
START_AT = dtime(3, 45)        # 03:45 ET: ten minutes of slack before premarket
RETRY_UNTIL = dtime(4, 30)     # every tick in this window retries anything still missing
LATEST = dtime(9, 25)          # after that, only a wholly dead stack is caught up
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


def gate(now_et: datetime, have: int, force_now: bool = False) -> str:
    """Return the no-launch reason, or "" to proceed.

    --now skips only the time window; the date, weekday and holiday gates hold
    for a manual run too.
    """
    date_et = now_et.strftime("%Y-%m-%d")
    if date_et > WINDOW_END:
        return "window_closed"
    if now_et.weekday() >= 5:
        return "weekend"
    if date_et in HOLIDAYS:
        return "holiday"
    if force_now:
        return ""
    if have >= len(AGENTS):
        return "already_running"
    now_t = now_et.time()
    if now_t < START_AT:
        return "before_start"          # an early tick does nothing; a later one will start
    if now_t <= RETRY_UNTIL:
        return ""                      # retry anything still missing, every tick
    if now_t < LATEST and have == 0:
        return ""                      # late catch-up, but only for a wholly dead stack
    return "outside_window"            # a partial stack mid-session is left to the audit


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
        try:
            current = json.loads(MARKER.read_text())
        except (OSError, ValueError):
            current = {}
        if current.get("date_et") == date_et and current.get("outcome") == outcome:
            return
        MARKER.parent.mkdir(exist_ok=True)
        MARKER.write_text(json.dumps({
            "date_et": date_et,
            "outcome": outcome,
            "detail": detail,
            "at_sgt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "log": str(log_path.relative_to(ROOT)) if log_path.exists() else None,
        }, indent=2) + "\n")

    have = running_count()
    reason = gate(now, have, force_now)
    if reason:
        marker(reason, f"{have}/{len(AGENTS)} at {now:%H:%M:%S} ET")
        print(f"{now:%Y-%m-%d %H:%M:%S} ET {reason} "
              f"({have}/{len(AGENTS)} agents) — no launch", flush=True)
        return 0

    log(f"start date_et={date_et} {now:%H:%M:%S} ET force_now={force_now} "
        f"agents={have}/{len(AGENTS)}")
    if have:
        log(f"partial stack — starting what is missing ({len(AGENTS) - have} of {len(AGENTS)})")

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
    outcome = "launched" if after >= len(AGENTS) else "partial"
    marker(outcome, f"{after}/{len(AGENTS)} rc={rc}")
    if outcome == "partial":
        log("partial — the next five-minute tick retries the missing agents")
        return 0
    return rc


if __name__ == "__main__":
    sys.exit(main())

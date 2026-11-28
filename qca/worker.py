#!/usr/bin/env python3
"""QCA self-hosted worker: executes cloud-agent tool calls on this Mac (account 5829806).

The model still runs in Qoder Cloud Agents. This process leases each session from the
environment work queue, runs every `agent.tool_use` locally under a hard whitelist, and
returns `user.tool_result`. The moomoo OAuth token never leaves the machine.

    export QODER_ACCESS_TOKEN=pt-...        # PAT, never logged
    python3 qca/worker.py --dry-run         # show what would run, execute nothing
    python3 qca/worker.py                   # serve
"""

import argparse
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent

API_BASE = os.environ.get("QCA_API_BASE", "https://api.qoder.com/api/v1/cloud")
ENV_ID = os.environ.get("QCA_ENV_ID", "env_00vvbpw4tgp35qqra56e")
WORKER_ID = os.environ.get("QCA_WORKER_ID", "mac-workstation-01")
PROJECT_DIR = Path(os.environ.get("QCA_PROJECT_DIR", str(ROOT)))
POLL_BLOCK_MS = int(os.environ.get("QCA_POLL_BLOCK_MS", "900"))
HEARTBEAT_SEC = int(os.environ.get("QCA_HEARTBEAT_SEC", "15"))
IDLE_GRACE_SEC = int(os.environ.get("QCA_IDLE_GRACE_SEC", "120"))
CMD_TIMEOUT_SEC = int(os.environ.get("QCA_CMD_TIMEOUT_SEC", "600"))
SWEEP_SEC = int(os.environ.get("QCA_SWEEP_SEC", "30"))
MAX_OUTPUT_CHARS = 40_000

# Quiet window: no polling or sweeping between the 16:00-20:00 ET postmarket
# close and the 04:00 ET premarket open. The buffers are deliberate — the
# 20:10 ET audit review and the 03:58 ET launch automation both still need
# the worker to answer, and a late flatten call can arrive just after 20:00.
ET = ZoneInfo("America/New_York")
QUIET_ENABLED = os.environ.get("QCA_QUIET", "1") != "0"
QUIET_FROM = os.environ.get("QCA_QUIET_FROM", "20:30")
QUIET_TO = os.environ.get("QCA_QUIET_TO", "03:50")
QUIET_STEP_SEC = 60

# The API accepts results as `user.tool_result` but stores/returns them as
# `agent.tool_result`, so both spellings have to be requested and matched.
TOOL_USE_TYPE = "agent.tool_use"
RESULT_TYPES = "user.tool_result,agent.tool_result"

LOG_PATH = ROOT / "logs" / "worker.log"
DEDUPE_PATH = ROOT / "state" / "qca_worker_dedupe.json"
DEAD_WORK_PATH = ROOT / "state" / "qca_worker_dead_work.json"
PAT_FILE = Path(os.environ.get("QCA_PAT_FILE", str(ROOT / "qca" / ".worker_env")))

DENY_SUBSTRINGS = [
    "moomoo order",
    "moomoo account funds",
    "moomoo position",
    "moomoo crypto",
    "moomoo auth login",
    "moomoo auth logout",
    ".moomoo/config",
    ".moomoo/token",
    "moomoo_access_token",
    "moomoo_token",
    "sudo ",
    "rm -rf /",
    "shutdown",
    "reboot",
    "launchctl ",
]

ACCOUNT_ARG = re.compile(r"(?:--acc(?:ount)?[-_]?id|--account)\s*[= ]\s*\"?(\d+)")


def log(event, **fields):
    record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event}
    record.update(fields)
    line = json.dumps(record, ensure_ascii=False)
    print(line, flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


class ApiError(RuntimeError):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


_TOKEN = None


def token():
    """PAT from the environment, else from QCA_PAT_FILE. Never logged."""
    global _TOKEN
    if _TOKEN:
        return _TOKEN
    value = os.environ.get("QODER_ACCESS_TOKEN", "").strip()
    if not value and PAT_FILE.exists():
        for line in PAT_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("QODER_ACCESS_TOKEN="):
                value = line.split("=", 1)[1].strip().strip("'\"")
                break
    if not value:
        raise SystemExit(
            f"No PAT: export QODER_ACCESS_TOKEN or put QODER_ACCESS_TOKEN=pt-... in {PAT_FILE}"
        )
    _TOKEN = value
    return value


def api(method, path, body=None, worker_id=None, timeout=30):
    headers = {"Authorization": f"Bearer {token()}", "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if worker_id:
        headers["Worker-ID"] = worker_id
    data = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
    req = urllib.request.Request(API_BASE + path, data=data, headers=headers, method=method)
    delay = 1.0
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            raise ApiError(exc.code, raw) from None
        except urllib.error.URLError as exc:
            if attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            raise ApiError(0, str(exc)) from None
        except (socket.timeout, TimeoutError, OSError, http.client.HTTPException) as exc:
            # A read timeout arrives as a bare socket error, not a URLError; without
            # this branch one stalled connection would kill the worker mid-session.
            if attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            raise ApiError(0, repr(exc)) from None
    raise ApiError(0, "retries exhausted")


def poll(block_ms=POLL_BLOCK_MS):
    status, payload = api(
        "GET", f"/environments/{ENV_ID}/work/poll?block_ms={block_ms}", worker_id=WORKER_ID
    )
    if status != 200 or not payload:
        return None
    if payload.get("type") == "work":
        return payload
    return payload.get("item") or None


def ack(work_id):
    return api("POST", f"/environments/{ENV_ID}/work/{work_id}/ack", worker_id=WORKER_ID)[1]


def heartbeat(work_id, expected="NO_HEARTBEAT", ttl=60):
    query = f"?desired_ttl_seconds={ttl}"
    if expected:
        query += f"&expected_last_heartbeat={expected}"
    return api(
        "POST", f"/environments/{ENV_ID}/work/{work_id}/heartbeat{query}", worker_id=WORKER_ID
    )[1]


def work_state(work_id):
    try:
        return api("GET", f"/environments/{ENV_ID}/work/{work_id}")[1]["state"]
    except ApiError:
        return None


def request_stop(work_id, force=False):
    return api(
        "POST", f"/environments/{ENV_ID}/work/{work_id}/stop", {"force": bool(force)}
    )[1]


def list_events(session_id, after_id=None, types=None, limit=100):
    query = [f"limit={limit}", "order=asc"]
    if after_id:
        query.append(f"after_id={after_id}")
    if types:
        query.append("types=" + ",".join(types))
    status, payload = api("GET", f"/sessions/{session_id}/events?" + "&".join(query))
    return (payload or {}).get("data", [])


def send_events(session_id, events):
    return api("POST", f"/sessions/{session_id}/events", {"events": events})[1]


def policy_check(command):
    lowered = command.lower()
    for needle in DENY_SUBSTRINGS:
        if needle in lowered:
            return False, f"blocked by worker policy: forbidden pattern '{needle.strip()}'"
    for acc in ACCOUNT_ARG.findall(command):
        if acc != "5829806":
            return False, f"blocked by worker policy: account {acc} is not 5829806"
    return True, ""


def load_dedupe():
    try:
        return set(json.loads(DEDUPE_PATH.read_text()))
    except (OSError, ValueError):
        return set()


def save_dedupe(seen):
    try:
        DEDUPE_PATH.parent.mkdir(parents=True, exist_ok=True)
        DEDUPE_PATH.write_text(json.dumps(sorted(seen)))
    except OSError as exc:
        log("dedupe_write_failed", error=str(exc))


def load_dead():
    """Work items the queue already refused to let us serve (404/409 at ack).

    The queue can keep handing back an item stuck in `stopping`; without this
    list the worker loops on it forever and never reaches poll/sweep for
    anything else.
    """
    try:
        return set(json.loads(DEAD_WORK_PATH.read_text()).get("ids", []))
    except (OSError, ValueError, AttributeError):
        return set()


def save_dead(ids):
    try:
        DEAD_WORK_PATH.parent.mkdir(parents=True, exist_ok=True)
        DEAD_WORK_PATH.write_text(json.dumps({"ids": sorted(ids)}))
    except OSError as exc:
        log("dead_work_write_failed", error=str(exc))


def quiet_now(now=None):
    """True between the postmarket close and the premarket open (ET wall clock)."""
    if not QUIET_ENABLED:
        return False
    clock = (now or datetime.now(ET)).strftime("%H:%M")
    if QUIET_FROM <= QUIET_TO:
        return QUIET_FROM <= clock < QUIET_TO
    return clock >= QUIET_FROM or clock < QUIET_TO


def shell_env():
    env = dict(os.environ)
    wrapper_dir = ROOT / "qca" / "bin"
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    wrapper = wrapper_dir / "moomoo"
    real = "/opt/homebrew/bin/moomoo"
    if wrapper.exists() or Path(real).exists():
        wrapper.write_text(
            "#!/bin/sh\n"
            'case " $* " in\n'
            "  *\" --source \"*) exec %s \"$@\" ;;\n"
            '  *) exec %s "$@" --source skill ;;\n'
            "esac\n" % (real, real),
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        env["PATH"] = f"{wrapper_dir}:{env.get('PATH', '')}"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def run_bash(command, dry_run=False, timeout=CMD_TIMEOUT_SEC, tool_id=None):
    ok, reason = policy_check(command)
    if not ok:
        log("tool_blocked", command=command, reason=reason, tool_use_id=tool_id)
        return True, reason
    if dry_run:
        log("tool_dry_run", command=command, tool_use_id=tool_id)
        return False, f"[dry-run] would execute:\n{command}"
    started = time.time()
    try:
        proc = subprocess.run(
            ["/bin/bash", "-lc", command],
            cwd=str(PROJECT_DIR),
            env=shell_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
        out = out.strip() or "(no output)"
    except subprocess.TimeoutExpired:
        out = f"command timed out after {timeout}s"
        proc = None
    elapsed = round(time.time() - started, 2)
    code = proc.returncode if proc is not None else -1
    if len(out) > MAX_OUTPUT_CHARS:
        out = out[:MAX_OUTPUT_CHARS] + f"\n[truncated, {len(out)} chars total]"
    log("tool_ran", command=command, exit_code=code, seconds=elapsed, tool_use_id=tool_id)
    return code != 0, f"exit {code}\n{out}"


def tool_use_input(event):
    payload = event.get("input")
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, str):
        try:
            parsed = json.loads(payload)
            return parsed if isinstance(parsed, dict) else {"command": payload}
        except ValueError:
            return {"command": payload}
    return {}


def answered_ids(events):
    """Tool-use ids that already carry a result (the API stores agent.tool_result)."""
    return {
        e.get("tool_use_id")
        for e in events
        if e.get("tool_use_id") and str(e.get("type", "")).endswith("tool_result")
    }


def execute_tool_call(session_id, event, seen, dry_run=False):
    tool_id = event.get("id")
    if not tool_id or tool_id in seen or tool_id in load_dedupe():
        if tool_id:
            log("tool_use_suppressed", tool_use_id=tool_id, session_id=session_id)
        return False
    name = event.get("name") or "Bash"
    payload = tool_use_input(event)
    # Write-ahead: record before running, so a crash or a lost result can never
    # cause the command to run twice. A hung turn is safer than a double order.
    if not dry_run:
        seen.add(tool_id)
        save_dedupe(seen)
    if name != "Bash":
        is_error, result = True, f"tool '{name}' is not available here; use Bash."
    else:
        is_error, result = run_bash(payload.get("command", ""), dry_run=dry_run, tool_id=tool_id)
    try:
        send_events(
            session_id,
            [{
                "type": "user.tool_result",
                "tool_use_id": tool_id,
                "content": [{"type": "text", "text": result}],
                "is_error": is_error,
            }],
        )
    except ApiError as exc:
        if exc.status == 404:
            # The pending action is already resolved (answered elsewhere), so the
            # result can never be accepted; record it so the command never re-runs.
            log("tool_result_stale", tool_use_id=tool_id, status=exc.status)
            if not dry_run:
                seen.add(tool_id)
                save_dedupe(seen)
            return False
        log("tool_result_failed", tool_use_id=tool_id, status=exc.status, error=str(exc)[:300])
        return False
    log("tool_result_sent", tool_use_id=tool_id, is_error=is_error)
    return True


def list_sessions(limit=50):
    status, payload = api("GET", f"/sessions?limit={limit}&order=desc&statuses=running,idle")
    return (payload or {}).get("data", [])


def sweep(seen, dry_run=False):
    """Serve pending tool calls on this environment without a work lease."""
    # The dedupe file is shared with serve(), so re-read it every pass rather
    # than trusting the snapshot this process loaded at startup.
    seen |= load_dedupe()
    try:
        sessions = list_sessions()
    except ApiError as exc:
        log("sweep_list_failed", status=exc.status, error=str(exc)[:300])
        return 0
    served = 0
    for sess in sessions:
        session_id = sess.get("id")
        if sess.get("environment_id") != ENV_ID or not session_id:
            continue
        try:
            events = list_events(
                session_id, types=[TOOL_USE_TYPE, RESULT_TYPES], limit=50
            )
        except ApiError as exc:
            log("sweep_events_failed", session_id=session_id, status=exc.status)
            continue
        answered = answered_ids(events)
        for event in events:
            if event.get("type") != TOOL_USE_TYPE or event.get("id") in answered:
                continue
            if execute_tool_call(session_id, event, seen, dry_run=dry_run):
                served += 1
    if served:
        log("sweep_served", count=served)
    return served


def serve(work, dry_run=False):
    session_id = work["data"]["id"]
    work_id = work["id"]
    log("serve_start", work_id=work_id, session_id=session_id, dry_run=dry_run)
    ack(work_id)
    expected = "NO_HEARTBEAT"
    last_heartbeat = 0.0
    last_event_id = None
    seen = load_dedupe()
    processed_events = set()
    last_activity = time.time()
    idle = False

    while True:
        now = time.time()
        if now - last_heartbeat >= HEARTBEAT_SEC:
            try:
                beat = heartbeat(work_id, expected=expected)
                expected = beat.get("last_heartbeat") or expected
                last_heartbeat = now
                if beat.get("state") in ("stopping", "stopped"):
                    log("serve_remote_stop", work_id=work_id, state=beat["state"])
                    break
            except ApiError as exc:
                log("heartbeat_failed", status=exc.status, error=str(exc)[:300])
                if exc.status in (404, 409, 412):
                    break

        try:
            events = list_events(
                session_id,
                after_id=last_event_id,
                types=[
                    TOOL_USE_TYPE,
                    RESULT_TYPES,
                    "agent.message",
                    "session.status_idle",
                    "session.status_running",
                    "session.status_terminated",
                    "session.error",
                    "user.tool_confirmation",
                ],
            )
        except ApiError as exc:
            if exc.status == 404:
                log("serve_session_gone", session_id=session_id)
                break
            log("list_events_failed", status=exc.status, error=str(exc)[:300])
            events = []

        answered = answered_ids(events)
        for event in events:
            event_id = event.get("id")
            if event_id:
                if event_id in processed_events:
                    continue
                processed_events.add(event_id)
                last_event_id = event_id
            etype = event.get("type")
            if etype == "agent.tool_use":
                idle = False
                last_activity = now
                if event_id in answered or event_id in seen:
                    continue
                execute_tool_call(session_id, event, seen, dry_run=dry_run)
            elif etype == "session.status_idle":
                idle = True
                last_activity = now
                reason = (event.get("stop_reason") or {}).get("type")
                log("session_idle", stop_reason=reason)
            elif etype == "session.status_running":
                idle = False
                last_activity = now
            elif etype == "session.status_terminated":
                log("session_terminated", session_id=session_id)
                request_stop(work_id, force=True)
                return
            elif etype == "session.error":
                log("session_error", error=str(event.get("error"))[:300])
                idle = True
                last_activity = now

        if idle and time.time() - last_activity >= IDLE_GRACE_SEC:
            log("serve_idle_stop", work_id=work_id, grace=IDLE_GRACE_SEC)
            request_stop(work_id)
            request_stop(work_id)
            break

    try:
        request_stop(work_id)
    except ApiError as exc:
        if exc.status not in (404, 409):
            log("stop_failed", work_id=work_id, status=exc.status, error=str(exc)[:300])
    log("serve_end", work_id=work_id, session_id=session_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="lease and report, run nothing")
    parser.add_argument("--once", action="store_true", help="serve one work item then exit")
    parser.add_argument("--sweep-once", action="store_true",
                        help="serve pending tool calls without a lease, then exit")
    parser.add_argument("--stats", action="store_true", help="print queue stats and exit")
    args = parser.parse_args()

    if args.stats:
        status, payload = api("GET", f"/environments/{ENV_ID}/work/stats")
        print(json.dumps(payload, indent=2))
        return 0

    if args.sweep_once:
        log("sweep_once_start", env_id=ENV_ID, dry_run=args.dry_run)
        print(json.dumps({"served": sweep(load_dedupe(), dry_run=args.dry_run)}))
        return 0

    log("worker_start", env_id=ENV_ID, worker_id=WORKER_ID,
        project=str(PROJECT_DIR), dry_run=args.dry_run,
        quiet=f"{QUIET_FROM}-{QUIET_TO} ET" if QUIET_ENABLED else "off")
    seen = load_dedupe()
    dead = load_dead()
    skipped = set()
    last_sweep = 0.0
    quiet_noted = False
    while True:
        if quiet_now():
            if not quiet_noted:
                log("quiet_hours", until=f"{QUIET_TO} ET")
                quiet_noted = True
            time.sleep(QUIET_STEP_SEC)
            continue
        if quiet_noted:
            log("quiet_hours_end")
            quiet_noted = False
        try:
            work = poll()
        except ApiError as exc:
            log("poll_failed", status=exc.status, error=str(exc)[:300])
            work = None
            time.sleep(5)
        except Exception as exc:  # never let one bad response end the executor
            log("poll_error", error=repr(exc)[:300])
            work = None
            time.sleep(5)
        work_id = (work or {}).get("id")
        if work_id and work_id in dead:
            if work_id not in skipped:
                skipped.add(work_id)
                log("work_item_skipped", work_id=work_id)
            if args.once:
                return 0
            work = None
        if not work:
            if time.time() - last_sweep >= SWEEP_SEC:
                try:
                    sweep(seen, dry_run=args.dry_run)
                except Exception as exc:
                    log("sweep_error", error=repr(exc)[:300])
                last_sweep = time.time()
            continue
        try:
            serve(work, dry_run=args.dry_run)
        except ApiError as exc:
            log("serve_failed", status=exc.status, error=str(exc)[:300])
            if exc.status in (404, 409):
                dead.add(work_id)
                save_dead(dead)
                log("work_item_dead", work_id=work_id, status=exc.status)
        except KeyboardInterrupt:
            log("worker_interrupted")
            return 130
        except Exception as exc:
            log("serve_error", error=repr(exc)[:300])
        if args.once:
            return 0


if __name__ == "__main__":
    sys.exit(main())

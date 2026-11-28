#!/usr/bin/env python3
"""Start (or check) the challenge runners from a Qoder Cloud Agents session.

The model runs in QCA; every Bash call it makes is executed on this Mac by
qca/worker.py. This script only creates the session and prints the transcript.

    python3 qca/launch.py                 # ask the agent to run start_agents.sh
    python3 qca/launch.py --timeout 420
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import worker

AGENT = "agent_00vvbvp30oikg933dssx"
DEFAULT_PROMPT = (
    "Run exactly this single command with Bash, then report its full output verbatim: "
    "bash start_agents.sh"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--timeout", type=int, default=420)
    args = parser.parse_args()

    status, payload = worker.api(
        "POST", "/sessions", {"agent": AGENT, "environment_id": worker.ENV_ID}
    )
    if status not in (200, 201) or not payload:
        print(f"session create failed: HTTP {status} {payload}", file=sys.stderr)
        return 1
    session_id = payload["id"]
    print(f"session {session_id}")

    worker.api(
        "POST",
        f"/sessions/{session_id}/events",
        {"events": [{"type": "user.message",
                     "content": [{"type": "text", "text": args.prompt}]}]},
    )

    seen = set()
    replied = False
    deadline = time.time() + args.timeout
    while time.time() < deadline and not replied:
        time.sleep(6)
        try:
            events = worker.list_events(session_id, limit=100)
        except worker.ApiError as exc:
            print(f"event read failed: HTTP {exc.status}", file=sys.stderr)
            continue
        for event in events:
            event_id = event.get("id")
            if event_id in seen:
                continue
            seen.add(event_id)
            etype = event.get("type")
            if etype == "agent.tool_use":
                command = (event.get("input") or {}).get("command", "")
                print(f"tool_use  {event_id}  {command}")
            elif etype == "user.tool_result":
                text = " ".join(c.get("text", "") for c in event.get("content") or [])
                flag = "ERROR" if event.get("is_error") else "ok"
                print(f"tool_res  {flag}  {text[:800]}")
            elif etype == "agent.message":
                text = " ".join(c.get("text", "") for c in event.get("content") or [])
                print(f"agent     {text[:2000]}")
                replied = True
            elif etype == "session.error":
                print(f"session_error {event.get('error')}", file=sys.stderr)

    print(f"session {session_id} replied={replied}")
    return 0 if replied else 1


if __name__ == "__main__":
    sys.exit(main())

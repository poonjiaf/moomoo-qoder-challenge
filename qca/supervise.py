#!/usr/bin/env python3
"""Keep qca/worker.py alive. A network stall must not end the session's executor.

Restart is safe: state/qca_worker_dedupe.json is written before any command runs,
so a new worker never repeats work an earlier one already did.
"""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / "qca" / "worker.py"

while True:
    started = time.time()
    code = subprocess.call([sys.executable, str(WORKER)])
    uptime = int(time.time() - started)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    print(f"worker exited rc={code} after {uptime}s at {stamp}", flush=True)
    time.sleep(30 if uptime < 60 else 10)

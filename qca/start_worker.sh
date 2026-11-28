#!/bin/sh
# Start the QCA self-hosted worker detached (account 5829806, paper only).
# Credentials come from QODER_ACCESS_TOKEN or qca/.worker_env; neither is printed.
set -eu
cd "$(dirname "$0")/.."

if pgrep -f "qca/worker.py" >/dev/null 2>&1 || pgrep -f "qca/supervise.py" >/dev/null 2>&1; then
  echo "worker already running: $(pgrep -f 'qca/worker.py' | tr '\n' ' ')"
  exit 0
fi

if [ -z "${QODER_ACCESS_TOKEN:-}" ]; then
  if grep -q '^QODER_ACCESS_TOKEN=' qca/.worker_env 2>/dev/null; then
    set -a
    . qca/.worker_env
    set +a
  else
    echo "No PAT. Set QODER_ACCESS_TOKEN or create qca/.worker_env (chmod 600) with:"
    echo "  QODER_ACCESS_TOKEN=pt-..."
    exit 1
  fi
fi

mkdir -p logs state
# qca/supervise.py restarts the worker if it dies; idempotency lives in
# state/qca_worker_dedupe.json (written before a command runs), so this is safe.
nohup python3 qca/supervise.py >>logs/worker.out 2>&1 &
echo "worker supervisor started pid $!"

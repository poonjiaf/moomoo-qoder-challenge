#!/bin/sh
# Foreground entrypoint for the launchd job (com.davidpoon.moomoo-qca-worker).
# The supervisor stays in the foreground so launchd can keep it alive, and
# caffeinate holds the Mac awake so the worker survives an idle stretch.
set -eu
cd "$(dirname "$0")/.."

if [ -z "${QODER_ACCESS_TOKEN:-}" ]; then
  if [ ! -f qca/.worker_env ]; then
    echo "No PAT: expected qca/.worker_env (mode 600) with QODER_ACCESS_TOKEN=pt-..." >&2
    exit 1
  fi
  set -a
  . qca/.worker_env
  set +a
fi

exec caffeinate -is python3 qca/supervise.py

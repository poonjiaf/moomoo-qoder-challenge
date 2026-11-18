#!/usr/bin/env bash
# Qoder Cloud Agents session entrypoint. Paper account 5829806 only.
# Leaves the five agents running detached; the sandbox keeps them alive after
# the turn ends (verified 2026-11-18), so do not expect this script to block.
set -euo pipefail
cd "$(dirname "$0")/.."

CLI=${MOOMOO_CLI:-$HOME/.moomoo/bin/moomoo}
if [ ! -x "$CLI" ]; then
  curl -fsSL https://raw.githubusercontent.com/MoomooOpen/moomoo-cli/main/scripts/install.sh | sh
  CLI=$HOME/.moomoo/bin/moomoo
fi

STATUS=$("$CLI" auth status --source skill 2>&1 || true)
# Sim orders run on quote scope; Trade Access is only for live trading and stays off.
if ! grep -Eq 'Status +logged in' <<<"$STATUS" || ! grep -Eq 'Quote Access +yes' <<<"$STATUS"; then
  echo "moomoo CLI is not authorized in this sandbox." >&2
  echo "Run: $CLI auth login --no-browser --client-name qca-challenge" >&2
  echo "Approve the printed URL for account 5829806, then re-run this script." >&2
  exit 2
fi
grep -E 'Expires|Quote Access' <<<"$STATUS" || true

python3 risk_guard.py --enforce
bash start_agents.sh

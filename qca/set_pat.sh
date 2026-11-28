#!/usr/bin/env bash
# Store the Qoder Personal Access Token for the self-hosted worker.
# Input is hidden and never echoed; the token goes only to qca/.worker_env (mode 600).
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

printf 'Paste the Qoder PAT (input hidden), then press Enter: '
IFS= read -rs token
echo

token="$(printf '%s' "$token" | tr -d '[:space:]')"
if [ -z "$token" ]; then
  echo "nothing entered; qca/.worker_env not written" >&2
  exit 1
fi
case "$token" in
  pt-*) ;;
  *) echo "warning: value does not start with 'pt-' (Cloud Agents PATs do)" >&2 ;;
esac

printf 'QODER_ACCESS_TOKEN=%s\n' "$token" > qca/.worker_env
chmod 600 qca/.worker_env
unset token
echo "saved to qca/.worker_env ($(wc -c < qca/.worker_env | tr -d ' ') bytes, mode 600)"

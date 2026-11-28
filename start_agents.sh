#!/usr/bin/env bash
# Start the challenge agents as detached local processes (account 5829806).
# Monitor is data-only; Bullish/Bearish/SOXL/SOXS place paper orders and flatten at 19:50 ET.
# DropDrop trades SPXW 0DTE (RTH only, held to the 16:00 ET cash settlement);
# Dairy and OTSpread trade SPY/QQQ 0DTE in RTH only and are flat by 15:50 ET.
set -u
cd "$(dirname "$0")"
mkdir -p logs state
STAMP=$(date +%Y%m%d_%H%M%S)
PIDS="logs/pids_${STAMP}.txt"

start() {
  name="$1"
  pattern="$2"
  shift 2
  if pgrep -f "$pattern" >/dev/null 2>&1; then
    echo "$name already running"
    return 0
  fi
  nohup "$@" >> "logs/${name}_${STAMP}.log" 2>&1 </dev/null &
  pid=$!
  disown "$pid" 2>/dev/null || true
  echo "$name started pid $pid log logs/${name}_${STAMP}.log"
  echo "$name $pid" >> "$PIDS"
}

start monitor "market_monitor.py --interval 60" python3 -u market_monitor.py --interval 60 --ticks 1300 --until 20:00
start bullish "bullish.py --execute" python3 -u bullish.py --execute --until 20:00
start bearish "bearish.py --execute" python3 -u bearish.py --execute --until 20:00
start bullishsoxl "bullishsoxl.py --execute" python3 -u bullishsoxl.py --execute --until 20:00
start bearishsoxs "bearishsoxs.py --execute" python3 -u bearishsoxs.py --execute --until 20:00
# 0DTE option agents: each owns its own legs and holds its own 15:50 close lock.
# They start in premarket and sleep to the bell rather than exiting.
start dropdrop "dropdrop.py --execute" python3 -u dropdrop.py --execute
start dairy "dairy.py --execute" python3 -u dairy.py --execute
start otspread "otspread.py --execute" python3 -u otspread.py --execute
# Guardrail 12: no option position may survive its expiry-day close.
start flatten_options "flatten_options.py --execute" python3 -u flatten_options.py --execute
# Read-only proof that the worker never replays and the runners keep trading.
start audit "qca/audit.py --loop" python3 -u qca/audit.py --loop 180 --until 20:00

# Keep the Mac awake while the session runs (lid open, on power).
# -is blocks idle and system sleep; it exits when the monitor process does.
# A closed lid still sleeps — use clamshell mode or pmset disablesleep for that.
if command -v caffeinate >/dev/null 2>&1; then
  mon_pid=$(pgrep -f "market_monitor.py --interval" | head -1)
  if [ -n "$mon_pid" ] && ! pgrep -f "caffeinate -is -w $mon_pid" >/dev/null 2>&1; then
    nohup caffeinate -is -w "$mon_pid" >/dev/null 2>&1 </dev/null &
    disown $! 2>/dev/null || true
    echo "caffeinate: keeping the Mac awake while monitor pid $mon_pid runs"
  fi
fi

echo "---"
[ -s "$PIDS" ] || rm -f "$PIDS"  # rerun with everything already up leaves an empty list
sleep 2
for spec in "monitor:market_monitor.py --interval" "bullish:bullish.py --execute" "bearish:bearish.py --execute" "bullishsoxl:bullishsoxl.py --execute" "bearishsoxs:bearishsoxs.py --execute" "dropdrop:dropdrop.py --execute" "dairy:dairy.py --execute" "otspread:otspread.py --execute" "flatten_options:flatten_options.py --execute" "audit:qca/audit.py --loop"; do
  name="${spec%%:*}"
  pattern="${spec#*:}"
  if pgrep -f "$pattern" >/dev/null 2>&1; then
    echo "$name: running"
  else
    echo "$name: NOT running"
  fi
done

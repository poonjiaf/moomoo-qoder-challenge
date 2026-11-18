# Moomoo x Qoder AI Paper Trading Challenge — Workspace

Paper-trading agent workspace for account **5829806**, covering the 17–28 Nov 2026 trading window.

## Files

| Path | Purpose |
|---|---|
| [AGENTS.md](AGENTS.md) | Team roster (7 agents), hard scope, guardrails, connector status |
| [agents/01_research-analyst.md](agents/01_research-analyst.md) | Read-only research agent and candidate-card format |
| [agents/02_execution-trader.md](agents/02_execution-trader.md) | Order execution agent, pre-trade checklist, escalation |
| [agents/03_monitor.md](agents/03_monitor.md) | Monitor: read-only 1-minute surveillance + 0DTE ATM straddle |
| [agents/04_bullish.md](agents/04_bullish.md) | Bullish: TQQQ long scalper driven by SPY 60-second buckets |
| [agents/05_bearish.md](agents/05_bearish.md) | Bearish: SQQQ long scalper driven by SPY 60-second buckets |
| [agents/06_bullishsoxl.md](agents/06_bullishsoxl.md) | BullishSOXL: SOXL long scalper driven by SOXX 60-second buckets |
| [agents/07_bearishsoxs.md](agents/07_bearishsoxs.md) | BearishSOXS: SOXS long scalper driven by SOXX 60-second buckets |
| [strategy/STRATEGY_v1.0.md](strategy/STRATEGY_v1.0.md) | Baseline strategy: entry, exit, sizing, expected trades |
| [strategy/STRATEGY_v1.1.md](strategy/STRATEGY_v1.1.md) | Premarket Gap Playbook: gates, half size, 04:00–09:00 ET window |
| [strategy/BULLISH_v1.6.md](strategy/BULLISH_v1.6.md) | Bullish rules: A/B triggers, 0.5% per-buy cap, 5 buys × 3 groups, 19:50 ET flatten (supersedes v1.2) |
| [strategy/BEARISH_v1.6.md](strategy/BEARISH_v1.6.md) | Bearish rules: A/B triggers, 0.5% per-buy cap, 5 buys × 3 groups, 19:50 ET flatten (supersedes v1.2) |
| [strategy/BULLISH_SOXL_v1.4.md](strategy/BULLISH_SOXL_v1.4.md) | BullishSOXL rules: SOXX-signalled A/B triggers, 0.5% per-buy cap, 19:50 ET flatten (supersedes v1.0) |
| [strategy/BEARISH_SOXS_v1.4.md](strategy/BEARISH_SOXS_v1.4.md) | BearishSOXS rules: SOXX-signalled A/B triggers, 0.5% per-buy cap, 19:50 ET flatten (supersedes v1.0) |
| [strategy/CHANGELOG.md](strategy/CHANGELOG.md) | Version history for continuous optimization |
| [COMPLIANCE.md](COMPLIANCE.md) | Audit of the final checklist, with pass/partial/blocked status |
| [monitor.py](monitor.py) | Read-only dashboard + guardrail checker |
| [premarket.py](premarket.py) | Read-only premarket scanner: data gates + candidate cards |
| [risk_guard.py](risk_guard.py) | Drawdown guard: pause at -20%, liquidate at -40% |
| [market_monitor.py](market_monitor.py) | 1-minute bars + 0DTE ATM straddle, read-only |
| [bullish.py](bullish.py) | Bullish runner: SPY 60s signal → TQQQ lots (dry-run default) |
| [bearish.py](bearish.py) | Bearish runner: SPY 60s signal → SQQQ lots (dry-run default) |
| [bullishsoxl.py](bullishsoxl.py) | BullishSOXL runner: SOXX 60s signal → SOXL lots (dry-run default) |
| [bearishsoxs.py](bearishsoxs.py) | BearishSOXS runner: SOXX 60s signal → SOXS lots (dry-run default) |
| [review/2026-11-17_portfolio_review.md](review/2026-11-17_portfolio_review.md) | Day-0 portfolio review |
| [review/2026-11-17_premarket_run.md](review/2026-11-17_premarket_run.md) | Premarket gate results and order log |

## Quickstart

```bash
cd /Users/davidpoon/Documents/Qoder/2026-11-16/8e3d97b7

python3 monitor.py            # dashboard + guardrail status
python3 monitor.py --json     # machine-readable snapshot
python3 monitor.py --history  # include last 20 historical orders
python3 premarket.py          # premarket data gates + candidate cards
python3 premarket.py --json   # machine-readable scan, for the execution step
python3 risk_guard.py         # check drawdown vs persisted peak (read-only)
python3 risk_guard.py --enforce  # pause new entries at -20%, liquidate at -40%
python3 market_monitor.py     # 1-minute bars + 0DTE ATM straddle snapshot
python3 market_monitor.py --interval 60 --ticks 30   # 30-minute watch, read-only
python3 bullish.py            # Bullish dry-run loop (SPY 60s buckets → TQQQ plan)
python3 bullish.py --execute  # Bullish live paper orders on 5829806, flat 19:50 ET
python3 bearish.py            # Bearish dry-run loop (SPY 60s buckets → SQQQ plan)
python3 bearish.py --execute  # Bearish live paper orders on 5829806, flat 19:50 ET
python3 bullishsoxl.py            # BullishSOXL dry-run loop (SOXX 60s buckets → SOXL plan)
python3 bullishsoxl.py --execute  # BullishSOXL live paper orders on 5829806, flat 19:50 ET
python3 bearishsoxs.py            # BearishSOXS dry-run loop (SOXX 60s buckets → SOXS plan)
python3 bearishsoxs.py --execute  # BearishSOXS live paper orders on 5829806, flat 19:50 ET
bash start_agents.sh          # start all five detached (monitor, bullish, bearish, bullishsoxl, bearishsoxs) to 20:00 ET
```

The monitor calls the local `moomoo` CLI (`--source skill`) and never mutates the account. Exit code 0 = guardrails pass, 2 = breach, 1 = data error. The scanner exits 3 if `--require-open` is set and the premarket is closed. The drawdown guard exits 3 when paused, 4 when liquidation is active or required; only `--enforce` cancels or sells.

## Operating rules

- Transactions only in 5829806, paper only, 2026-11-17 → 2026-11-28.
- Max 5% notional per position and 0.5% per buy (5 buys ≤ 2.5%), 10 concurrent positions, 38% gross exposure, 1% stop per group (the only exit), 3 entries/session for the execution agent, -2% daily stop.
- Exception: Bullish, Bearish, BullishSOXL, and BearishSOXS may place up to 15 buys/day each (TQQQ / SQQQ / SOXL / SOXS only, 3 groups × 5 buys, each ≤ 0.5% of equity) and hold into the postmarket, flat by 19:50 ET.
- Peak-to-trough drawdown: -20% pauses all new entries; -40% liquidates all positions. Both latch until a human reset.
- Extended-hours orders: limit only; flat by 15:55 ET.
- Strategy changes require a new `STRATEGY_vX.Y.md` plus a CHANGELOG entry.

## Architecture

```
research agent (read-only) --candidate card--> execution agent (5829806 only)
                                                    |
                                            moomoo MCP / CLI
                                                    |
                                              monitor.py (read-only)
```

Preferred access is the Moomoo MCP connector (re-authorized, ready); the CLI is the verified path for scripts. Qoder Cloud Agents is the intended runtime for scheduled Forward sessions once an Identity exists.

## Current status (2026-11-17)

- Equity US$100,000, flat, no working orders; guardrails PASS.
- **Live since 2026-11-17:** Monitor (data collection only, no order authority), Bullish, Bearish, BullishSOXL, and BearishSOXS (`--execute`) run as detached processes on 5829806, all exiting at 20:00 ET with the TQQQ/SQQQ/SOXL/SOXS flatten at 19:50 ET. Started by `start_agents.sh`; logs in `logs/`, pids in `logs/pids_*.txt`.
- Launch automation "Start challenge agents 04:00 ET (5829806)" runs weekdays 16:58 SGT (= 03:58 ET, before the 04:00 premarket) until the window closes; it skips processes already running.
- All four trend runners refuse new positions once 10 are open account-wide (`MAX_CONCURRENT`) or gross exposure would exceed 38% (`MAX_GROSS_PCT`), so they share both caps.
- Bullish (v1.5) and Bearish (v1.5): A/B triggers on SPY; BullishSOXL (v1.3) and BearishSOXS (v1.3): same rules on SOXX. Buckets use a 2-tick SPY / 3-tick SOXX deadband, and every bucket is logged with its delta and class for tuning. Every buy is capped at 0.5% of total equity, so a 5-buy group is ≤ 2.5%. No trend-agent orders have filled yet.
- moomoo MCP: re-authorized and **ready** (2026-11-17); tools load in a fresh chat, CLI remains the script fallback. Qoder Cloud Agents: ready.
- Forward Mode: API reachable but no environments/templates/sessions; session creation blocked on Identity.
- See [COMPLIANCE.md](COMPLIANCE.md) for the full audit and next actions.

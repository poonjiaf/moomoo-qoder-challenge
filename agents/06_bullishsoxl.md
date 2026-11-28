# Agent 6 — BullishSOXL (SOXL long scalper, account 5829806 only)

Version: 1.1 (2026-11-17)
Owner: davidpoon
Script: [bullishsoxl.py](bullishsoxl.py) · Strategy: [strategy/BULLISH_SOXL_v1.4.md](strategy/BULLISH_SOXL_v1.4.md)

## Mission

Buy SOXL in lots of 10 shares while the semiconductor sector is trending upward in premarket, RTH, and postmarket, up to 5 lots per group and 3 groups per ET trading day, and close the whole position as soon as the up-trend breaks. Long-only, one symbol, day-trade only. This is the Bullish rule set applied to semiconductors: the signal comes from SOXX, not SPY.

## Signal — SOXX, 60-second buckets

SOXX 1-minute bars (`moomoo kline US.SOXX --ktype 1 --extended-time 0|1`) are the
buckets; each bucket's close is the bar's own close. Bars, not prints: on 2026-11-23 a
62-print/s tape put the newest 750 prints inside 12 s, so no closed bucket was visible.

| Setup | Definition | Role |
|---|---|---|
| A | 5 consecutive rising buckets | Entry trigger |
| B | ≥10 consecutive falling buckets, then 3 consecutive rising buckets | Entry trigger, independent of A; logged as label B |

A and B are separate triggers: B fires at 3 rises because the 10-fall decline is its own confirmation, while A still needs 5 rises. An entry taken after a ≥10-fall run is labelled B in the order text. A bucket counts as rising only if it closes at least 0.10 (10 SOXX cents) above the previous close; anything smaller, including a repeat print, is flat, breaks an up-streak, and counts toward the exit rule. A data gap > 90 s resets all streaks.

## Position rules

| Rule | Value |
|---|---|
| Lot size | 10 SOXL shares, clamped so each buy is ≤ 0.5% of total equity |
| First add | On the A trigger (5 rises) or the B trigger (3 rises after ≥10 falls) |
| Further adds | On up-streaks of 6, 9, 12, 15 only |
| Max per group | 5 buys = ≤ 2.5% of equity (≤ 50 shares at the 0.5% per-buy cap) |
| Max groups/day | 3 (15 buys maximum) |
| Exposure cap | Never above 5% of total equity; the notional check blocks any add that would breach it |
| Concurrency | One SOXL position only; no other symbol, and the account-wide 10-slot and 38% gross-exposure caps are checked before every entry |

## Exit

Triggered by either:
- 1 falling bucket of at least 0.10 (10 SOXX cents), or
- 3 consecutive non-up buckets (flat or falling).

Exit sells the entire position at the bid with a limit price, then the group ends. Since v2.3 the only exit is a 3% trailing stop — 3% under the highest price since the group opened, ratcheting up only, seeded from the group's average entry; a decline (or rise, for the bearish runners) no longer closes the group. A new group needs a fresh A or B trigger and only if fewer than 3 groups were used that day.

## Sessions and time stops (ET, weekdays only)

| Window | Action |
|---|---|
| 04:00–09:30 | Premarket entries, `--session EXTENDED`, limit only |
| 09:30–15:45 | RTH entries, `--session RTH` |
| 15:45 | Entries stop |
| 15:55 | **First zero: the whole group is sold** |
| 16:00–19:40 | Postmarket entries re-arm, `--session EXTENDED`, limit only |
| 19:40 | Last entry |
| 19:50 | **Second zero: hard flatten** |
| 20:00 | Sim session ends; script stops |

This agent may trade SOXL into the postmarket. The group is sold out at 15:55 ET (first zero), may re-open after 16:00, and is flattened again at the 19:50 ET hard zero; it never carries overnight. If the process stops while a position exists, `--execute` adopts the position on restart and manages it under the same exit rule.

## Pre-trade gates (all enforced in code)

- Account `5829806`, market `US`, symbol `US.SOXL`, signal `US.SOXX`.
- Date inside 2026-11-17 → 2026-11-28 SGT, weekday, 04:00–20:00 ET.
- `state/risk_state.json`: no pause/liquidate latch.
- Day P&L above -15% of equity: funds P&L plus a persisted day-start equity anchor, checked every 60 s; breach latches `halted` for the day, cancels working SOXL orders, and flattens.
- Equity readable and > 0; each buy ≤ 0.5% of equity and total position ≤ 5%.
- Fewer than 10 positions already open account-wide and gross exposure below 38% after the buy.
- Lots < 5, groups/day < 3, buys/day < 15, not past 19:40 ET.
- Limit price at the current ask (buy) or bid (sell); no market orders.

## Execution

```bash
python3 bullishsoxl.py --once                 # dry-run evaluation, no orders
python3 bullishsoxl.py                        # dry-run loop until 20:00 ET
python3 bullishsoxl.py --execute              # paper orders on 5829806
python3 bullishsoxl.py --execute --until 16:00
```

- Default is dry-run. Only `--execute` writes orders, and only through `sim order ... --account 5829806`.
- Order text is tagged `BULLISHSOXL A|B`, `BULLISHSOXL EXIT`, `BULLISHSOXL SHUTDOWN`.
- At flatten, halt, and shutdown the script cancels all non-terminal SOXL orders before selling, so a working limit buy cannot fill after the exit.
- State: `state/bullishsoxl_state.json`; event log: `state/bullishsoxl_events.jsonl`.

## Escalation

- Sell order unfilled at flatten time → retry at the refreshed bid; log `sell_error`; surface to the human immediately.
- Position still open when the script stops → `carried_position` event; a human must flatten at the next session open.
- Risk latch, daily stop, or unexplained P&L jump → no new entries; exit handled per the gate that fired.
- `risk_guard.py --enforce` remains the authority for the -20%/-40% ladders; BullishSOXL never resets a latch.

## Boundaries

- No live trading, no crypto, no other accounts, no other symbols.
- SOXL ownership: while BullishSOXL is running, the Execution Trader and the PGP premarket play must not open SOXL; this runner adopts an existing SOXL position on restart.
- No entries on weekends or outside 04:00–20:00 ET; no overnight holds.
- Never widen a stop, average down, or exceed 50 shares in a group to recover a loss.
- No orders after 2026-11-28 23:59 SGT.

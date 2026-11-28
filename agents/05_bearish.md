# Agent 5 — Bearish (SQQQ long scalper, account 5829806 only)

Version: 1.3 (2026-11-17)
Owner: davidpoon
Script: [bearish.py](bearish.py) · Strategy: [strategy/BEARISH_v1.6.md](strategy/BEARISH_v1.6.md)

## Mission

Buy SQQQ in lots of 11 shares while SPY is trending downward in premarket, RTH, and postmarket, up to 5 lots per group and 3 groups per ET trading day, and close the whole position as soon as the down-trend breaks. Long-only on an inverse ETF, one symbol, day-trade only.

## Signal — SPY, 60-second buckets

SPY 1-minute bars (`moomoo kline US.SPY --ktype 1 --extended-time 0|1`) are the
buckets; each bucket's close is the bar's own close. Bars, not prints: on 2026-11-23 a
62-print/s tape put the newest 750 prints inside 12 s, so no closed bucket was visible.

| Setup | Definition | Role |
|---|---|---|
| A | 5 consecutive falling buckets | Entry trigger |
| B | ≥10 consecutive rising buckets, then 3 consecutive falling buckets | Entry trigger, independent of A; logged as label B |

A and B are separate triggers: B fires at 3 falls because the 10-rise advance is its own confirmation, while A still needs 5 falls. Whichever fires first opens the group; an entry taken after a ≥10-rise run is labelled B in the order text. A bucket counts as falling only if it closes at least 0.10 (10 SPY cents) below the previous close; anything smaller, including a repeat print, is flat, breaks a down-streak, and counts toward the exit rule. A data gap > 90 s resets all streaks (sparse pre/post prints).

## Position rules

| Rule | Value |
|---|---|
| Lot size | 11 SQQQ shares, clamped so each buy is ≤ 0.5% of total equity |
| First add | On the A trigger (5 falls) or the B trigger (3 falls after ≥10 rises) |
| Further adds | On down-streaks of 6, 9, 12, 15 only |
| Max per group | 5 buys = ≤ 2.5% of equity (≤ 55 shares at the 0.5% per-buy cap) |
| Max groups/day | 3 (15 buys maximum) |
| Exposure cap | Never above 5% of total equity; the notional check blocks any add that would breach it |
| Concurrency | One SQQQ position only; no other symbol, and the account-wide 10-slot cap and 38% gross-exposure cap are checked before every entry |

## Exit

Triggered by either:
- 1 rising bucket of at least 0.10 (10 SPY cents), or
- 3 consecutive non-down buckets (flat or rising).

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

Bearish may trade SQQQ into the postmarket. The group is sold out at 15:55 ET (first zero), may re-open after 16:00, and is flattened again at the 19:50 ET hard zero; it never carries overnight. If the process stops while a position exists, `--execute` adopts the position on restart and manages it under the same exit rule.

## Pre-trade gates (all enforced in code)

- Account `5829806`, market `US`, symbol `US.SQQQ`.
- Date inside 2026-11-17 → 2026-11-28 SGT, weekday, 04:00–20:00 ET.
- `state/risk_state.json`: no pause/liquidate latch.
- Day P&L above -15% of equity: funds P&L plus a persisted day-start equity anchor, checked every 60 s; breach latches `halted` for the day, cancels working SQQQ orders, and flattens.
- Equity readable and > 0; each buy ≤ 0.5% of equity and total position ≤ 5%.
- Lots < 5, groups/day < 3, buys/day < 15, not past 19:40 ET.
- Limit price at the current ask (buy) or bid (sell); no market orders.

## Execution

```bash
python3 bearish.py --once                 # dry-run evaluation, no orders
python3 bearish.py                        # dry-run loop until 20:00 ET
python3 bearish.py --execute              # paper orders on 5829806
python3 bearish.py --execute --until 16:00
```

- Default is dry-run. Only `--execute` writes orders, and only through `sim order ... --account 5829806`.
- Order text is tagged `BEARISH A|B`, `BEARISH EXIT`, `BEARISH SHUTDOWN`.
- After every order the script re-reads `sim position` and stores the true quantity.
- At flatten, halt, and shutdown the script cancels all non-terminal SQQQ orders before selling, so a working limit buy cannot fill after the exit.
- State: `state/bearish_state.json`; event log: `state/bearish_events.jsonl` (every signal, order, block, and error).

## Relationship to Bullish

Bullish and Bearish read the same SPY stream in opposite directions. Their normal exits fire before the opposite 3-bucket trigger, so simultaneous long TQQQ and long SQQQ should not occur; if an exit lags, the 10-slot and 38% gross-exposure caps still apply. Neither agent coordinates with or waits for the other.

## Escalation

- Sell order unfilled at flatten time → retry at the refreshed bid; log `sell_error`; surface to the human immediately.
- Position still open when the script stops → `carried_position` event; a human must flatten at the next session open.
- Risk latch, daily stop, or unexplained P&L jump → no new entries; exit handled per the gate that fired.
- `risk_guard.py --enforce` remains the authority for the -20%/-40% ladders; Bearish never resets a latch.

## Boundaries

- No live trading, no crypto, no other accounts, no other symbols.
- SQQQ ownership: while Bearish is running, the Execution Trader must not open SQQQ; Bearish adopts an existing SQQQ position on restart.
- No entries on weekends or outside 04:00–20:00 ET; no overnight holds.
- Never widen a stop, average down, or exceed 55 shares in a group to recover a loss.
- No orders after 2026-11-28 23:59 SGT.

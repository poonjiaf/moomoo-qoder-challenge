# Runner wedge incident — TQQQ / SQQQ, 2026-11-17

Account 5829806. Paper only. Read-only diagnosis plus corrective orders.

## Symptom

- Broker held TQQQ 9 @ 52.52 and SQQQ 10 @ 46.35.
- `state/bullish_state.json` and `state/bearish_state.json` both showed
  `qty 0, avg_cost 0, in_group true, exit_requested true` (reasons
  "1 decline (-0.13)" / "1 increase (+0.09)").
- No sell orders existed, `monitor.py` showed `active_orders 0`, and both
  runners sat idle because the exit branch requires `qty > 0`.

## Root causes

1. **Symbol mismatch.** The sim position API returns bare symbols (`SQQQ`),
   while the runners compared against `TRADE = "US.SQQQ"`. Every
   `position_info()` / `position_qty()` call returned `(0, 0)`, so the
   post-fill read recorded qty 0, startup adoption never adopted, and
   `cancel_working()` never matched a working order.
2. **Single-shot post-fill read.** After a buy the runner waited 2 s and read
   the position once. A lagging read left `qty 0` even if the order filled.
3. **Duplicate sells (found after fix 1).** With `qty` finally non-zero,
   `sell_out()` re-placed a sell every loop while the previous sell still
   rested. Two sells per symbol filled, flipping the account short
   (TQQQ −9, SQQQ −10).

## Corrective orders (2026-11-17, premarket, limit only)

| id | symbol | side | qty | limit | fill | note |
|----|--------|------|-----|-------|------|------|
| 3223444 | SQQQ | buy | 10 | 46.36 | 46.35 | BEARISH A (18:05:37) |
| 3223455 | TQQQ | buy | 9 | 52.53 | 52.52 | BULLISH A (18:05:37) |
| 3223465 | TQQQ | sell | 9 | 52.51 | 52.51 | BULLISH EXIT |
| 3223466 | SQQQ | sell | 10 | 46.32 | 46.34 | BEARISH EXIT |
| 3223467 | TQQQ | sell | 9 | 52.52 | 52.52 | BULLISH EXIT (duplicate) |
| 3223468 | SQQQ | sell | 10 | 46.33 | 46.35 | BEARISH EXIT (duplicate) |
| 3223469 | TQQQ | buy | 9 | 53.56 | 52.54 | QODER COVER |
| 3223470 | SQQQ | buy | 10 | 46.36 | 46.31 | QODER COVER |

Net realized on the episode: TQQQ −US$0.27, SQQQ +US$0.30, total ≈ +US$0.03.
Account is flat as of 18:39 SGT / 05:39 ET.

## Fixes (all four runners)

- `same_symbol()` normalises bare and `MARKET.CODE` symbols; used by
  `position_qty()`, `position_info()` and `cancel_working()`.
- Post-buy position read retries 6 × 2 s instead of a single 2 s read.
- `sync_position()` reconciles the broker position every 15 s in `--execute`
  mode; a negative (short) position latches `halted` for human review.
- `sell_out()` stores `sell_order_id`, refuses to place a second sell while
  that order is live, and clears the group only after the broker reports
  qty 0.
- `monitor.py` order label for status 4 changed from "active?" to "filled"
  (observed: status 4 always carried cum_qty == qty).

## State

- Bullish/Bearish/BullishSOXL/BearishSOXS restarted 18:38 SGT on the patched
  code, flat, `groups_used`/`buys_today` kept for the day.
- Daily guardrails intact: 8 orders today, exposure 0%, no drawdown latch.

# Episode 2 — duplicate exits in RTH (all four runners)

The 18:38 fix still read the position after a sell. The sim position endpoint
lags a fill by a few seconds, so `sell_out()` saw the shares still held, placed
a second sell on the next loop, and both filled. All four runners ended short:

- SOXL: 2 buys × 9, 3 sells × 9 → short 9 (21:28–21:30 SGT)
- TQQQ: 1 buy 9, 2 sells × 9 → short 9 (21:43–21:44 SGT)
- SQQQ: 1 buy 10, 2 sells × 10 → short 10 (22:40 SGT)
- SOXS: 1 buy 8, 2 sells × 8 → short 8 (22:50 SGT)

`sync_position()` caught the negative qty and latched all four runners
`halted — unexpected short position`, which stopped further trading.
All shorts were covered at 23:44 SGT (orders 3224323–3224326, "QODER COVER 2").
Account flat; episode net realized +US$11.93.

## Fix (replaces the position-based check)

- `order_report()` returns `(status, cum_qty)` for the tracked sell, treating
  unreadable orders as working.
- `sell_out()` no longer consults the position after placing a sell. It waits
  while the tracked order is live, subtracts the order's filled quantity when
  it finishes, and only sells the remainder. A filled sell can never be
  re-placed because of a lagging position read.

## Status

- All four runners stopped at 23:52 SGT; state latched `halted`, flat.
- Market monitor restarted 23:53 SGT (it had died on a CLI argument error) and
  caffeinate reattached.
- Per guardrail 8, trading resumes only on human approval.

## Prevention (implemented 2026-11-17, 23:58 SGT)

- Fills are the ledger: buys and sells poll their own order (`confirm_order`,
  15 s) and move state by `cum_qty`; the position endpoint is no longer used
  for post-trade math.
- Triple check: ledger vs broker every 10 s; a divergence that survives
  20 s with no live order and no fill in the last 60 s latches `halted`.
  In-loop adoption was removed so a lagging read can never resurrect a
  closed position.
- No stacking: every order is refused while a same-side order is live at the
  broker, and a second exit sell in one group is refused outright.
- Immediate sign check: after a filled sell, a negative broker quantity halts
  and cancels at once.
- Circuit breakers: 4 orders in 60 s, or 40 orders per runner per day, halt.
- `monitor.py` flags any short quantity as a guardrail breach; the dashboard
  flags state/broker disagreements.

Still open: shared executor module and a lagging-broker test harness (items
6–7) before trading resumes.

## Resume

- Human-approved resume 2026-11-17 23:51 SGT (10:51 ET) via `start_agents.sh`.
  Halt cleared; operational state flat; daily counters preserved
  (Bullish 2 buys/2 groups, Bearish 2/2, BullishSOXL 2 buys/1 group,
  BearishSOXS 1/1) so the 3-groups/day and 15-buys/day caps remain honest.
- All four runners watching, no working orders, reconciliation every 10 s.

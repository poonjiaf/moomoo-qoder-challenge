# Agent 8 — DropDrop (SPXW 0DTE call vertical, account 5829806 only)

Version: 2.1 (2026-11-27)
Owner: davidpoon
Script: [dropdrop.py](../dropdrop.py) · Strategy: [strategy/DROPDROP_v2.0.md](../strategy/DROPDROP_v2.0.md)

## Mission

Sell one SPXW same-day call credit vertical a day when the afternoon ATM straddle stops
falling in an accelerating way. It samples the SPXW 0DTE ATM straddle mid every five
minutes between 15:01 and 15:41 ET, and enters only after a decrease that decelerates:
the largest five-minute drop so far, followed by two more drops that are each smaller than
it. One trade per day, held to the 16:00 ET cash settlement unless the stop fires.

SPXW, not SPY: the reference bot reads the SPX index chain, and SPY quotes are a different
price series. This agent reads **no** SPY, ETF or index-ticker price — every number comes
from the SPXW 0DTE chain.

## Instrument

| Item | Rule |
|---|---|
| Root | `SPXW` only — PM-settled, cash-settled, 16:00 ET |
| Never | `SPX` monthly (AM-settled on the opening print — guardrail 10), `SPXO`, SPY |
| Expiry | today, 0DTE; chain command names the index (`US..SPX`), rows filtered on the `SPXW` code prefix |
| Grid / tick | $5 strikes / $0.05 prices; every limit is rounded on the tick in the direction the rule states |

## Signal — SPXW 0DTE ATM straddle, 5-minute samples

| Step | Definition |
|---|---|
| Sample times | 15:01, 15:06, 15:11, 15:16, 15:21, 15:26, 15:31, 15:36, 15:41 ET |
| ATM strike | The paired strike where the call and put mids are closest by put-call parity (`abs(call mid − put mid)`), searched among the chain-implied forward strike and its two grid neighbours |
| Forward | `ATM strike + call mid − put mid` |
| Straddle mid | ATM call mid + ATM put mid, both legs two-sided and fresh (data date today, update ≤ 180 s) |
| Drop | A positive change between consecutive samples |
| Trigger | At the newest sample: at least three consecutive drops, the largest of them (first occurrence) followed by two more drops, each smaller than that largest |

A flat or rising sample, a failed sample, or a repeat of the largest drop resets the test.
A strike whose implied forward is more than 1.00 point off the window median is a broken
print and is dropped, so a stale leg cannot set the straddle.

## Trade construction

| Leg | Order |
|---|---|
| Long | BUY the call at ATM + 15 points, limit at the ask (+0.05 per retry, 3 attempts, 20 s each) — placed first because the account requires the long leg first |
| Short | SELL the ATM call at `round0.05(long fill + credit target)`, credit target = `round0.05(vertical mid − 0.10)`, vertical mid = ATM call mid − ATM+15 call mid |
| Refused short | SELL refused by the broker → retried every 10 s for 1 minute; if still refused, the long is sold back at the bid and the entry aborts |
| Timeout | Short accepted but unfilled at 15:50 ET → cancel it, then sell the long back at the bid |
| Partial | Partial long → unwind and abort; partial short → cancel and run the filled quantity as the position |

The long goes first because the account refuses an uncovered short, so a refused short would
leave the long naked: that is why a refusal is retried six times over a minute and then
unwound. A broker refusal is logged `order_rejected` and never ends the runner.

Size: **1 contract**. Max loss at expiry is (15.00 − credit) × 100 ≈ US$1,080–1,500
(1.1–1.5 % of equity); the stop caps the usual loss at 6.00 × 100 = US$600 (0.6 %).

FOMC decision days (2026-12-09) buy the vertical instead: BUY the ATM call, SELL the call
40 points above it, limit `long fill − (vertical mid + 0.10)`, no stop, held to settlement.

## Exit

| Rule | Action |
|---|---|
| Stop (credit vertical only) | Every 5 s: vertical mid ≥ fill credit + 6.00 (rounded **up** to $0.05) → buy back the short, then sell the long |
| Stop fill | First limit at the touch, then stepped $0.05 every 2 s, cancel-and-replace each time, until filled |
| Take profit | none |
| Settlement | No 15:50 flatten and no assignment risk — SPXW is cash-settled. At 16:00 the runner stops trading and records `settled` (or `settlement_pending` if the legs are still shown after 10 minutes) |
| Backstop | [flatten_options.py](../flatten_options.py) deliberately **leaves SPXW legs and orders alone** (guardrail 12 SPXW exception) |

Close legs are accounted from confirmed order fills, never from the position endpoint,
which lags a fill and caused duplicate exits in the stock runners on 2026-11-17. Each
closing order is also clamped to what the broker still shows, so DropDrop cannot buy back
or sell a leg twice.

## Pre-trade gates (all enforced in code)

- Account `5829806`, market `US_OPTION`, `SPXW` 0DTE only.
- **Regular trading hours only (09:30–16:00 ET, weekdays).** A 03:00–09:30 weekday start
  waits for the bell (`waiting_for_rth`); any other start outside RTH logs `outside_rth` and
  exits. A restart outside RTH with a trade open logs `OUTSIDE_RTH_POSITION_OPEN` and
  latches `halted` without touching the broker.
- Weekday, 15:01–15:41 ET sample window; nothing is sampled or entered after 15:41.
- No pause/liquidate latch in `state/risk_state.json`.
- Day loss stop: entry refused once account equity is **15 % under the day's starting
  equity** — `option_book.day_loss_blocked()` seeds `state/option_day_start.json` on the
  first read of the ET day and logs `daily_loss_stop`.
- Shared option book (guardrail, `option_book.entry_guards`): no leg unclaimed by a live
  state file, no unattributable working order, and short contracts held + 1 ≤ 5. A
  co-tenant's claimed SPY/QQQ spread does not block DropDrop; its shorts count.
- At most one trade a day (a dry-run record does not count); at most 8 orders a day. An
  order the broker refuses is not an order and does not count.
- Nothing is placed outside RTH; every order is tagged `DROPDROP …`.

## Execution

```bash
python3 dropdrop.py --check                   # read-only: SPXW 0DTE strikes, ATM sample, short pool
python3 dropdrop.py                           # dry-run: sample, log the decision, simulate the trade
python3 dropdrop.py --execute                 # paper orders on 5829806
python3 dropdrop.py --execute --contracts 2   # larger size, still capped by the 5-short pool
```

- Default is dry-run. Only `--execute` writes orders, through `sim order … --account 5829806` on `US_OPTION`.
- Armed: [start_agents.sh](../start_agents.sh) starts `dropdrop.py --execute` with the rest of
  the stack, so the 03:58 ET launch brings DropDrop up each weekday.
- State: `state/dropdrop_state.json` (samples, trigger, trade, order count). Event log:
  `state/dropdrop_events.jsonl` — every sample, trigger evaluation, order, fill and exit,
  line-comparable with the reference bot's log.
- A restart the same day resumes the sample series and manages an open trade; it never
  re-triggers. State `simulated_open` (dry-run) never blocks a later live run.
- No `option_close_dropdrop.lock`: nothing is closed at 15:50 by design.

## Escalation

- Short leg refused for 60 s and the long unwind fails → `HALT` in the log and `halted` in state; a human must flatten.
- Short leg refused for 60 s and the long is sold back → no halt; the entry aborts with `short refused for 60 s; long unwound`.
- Entry or manage loop raises → `entry_error`/`manage_error` with the current option positions; the legs still cash-settle at 16:00.
- Legs still shown after 16:10 ET → `settlement_pending`; surface to the human.
- `risk_guard.py --enforce` remains the authority for the −20 %/−40 % ladders; DropDrop never resets a latch.

## Boundaries

- SPXW 0DTE options only. No SPX monthly, no SPY, no stock, no other expiry, no crypto, no other account.
- Regular session only: no sampling, entries or exits outside 09:30–16:00 ET on a weekday.
- One trade a day; no entries after the 15:41 sample, no averaging, no widening of the stop, no second attempt.
- No orders after 2026-11-28 23:59 SGT.

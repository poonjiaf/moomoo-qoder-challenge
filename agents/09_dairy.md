# Agent 9 — Dairy (SPY 0DTE end-of-day directional fade, account 5829806 only)

Version: 1.0 (2026-11-19)
Owner: davidpoon
Script: [dairy.py](dairy.py) · Strategy: [strategy/DAIRY_v1.0.md](strategy/DAIRY_v1.0.md)

## Mission

Fade the day's completed move in the last hour, on SPY same-day options. Dairy records the
SPY **forward** at 09:31 ET by put-call parity, and at three entry times it compares the
forward with that reference. If the day has moved at least $1.00, it sells a **$1-wide
credit vertical against that move**: a call credit spread when the market is up, a put
credit spread when it is down. One contract per variant, never a stop, never a target —
the spread is bought back at 15:50 ET.

Three variants share every rule and differ only in entry time and the most it will pay for
the spread:

| Variant | Entry (ET) | Cap on the vertical mid |
|---|---|---|
| v1 | 14:59 | $0.20 |
| v2 | 15:14 | $0.33 |
| v3 | 15:29 | $0.46 |

Each variant is independent: each can enter once, and one variant refusing has no effect on
the others. Up to three spreads a day, all closed by 15:50 ET.

## Signal

| Step | Definition |
|---|---|
| Reference | At 09:31 ET: ATM strike + ATM call mid − ATM put mid, saved to `state/dairy/<date>/reference.json` |
| ATM strike | The paired strike minimising `abs((call mid − put mid) − (spot − strike))` within $8 of spot |
| Current forward | The same formula at the variant's entry time |
| Move | current forward − 09:31 forward |
| Sideways | `abs(move) < 1.00` → no trade |
| Side | `move > 0` → CALL credit spread; `move < 0` → PUT credit spread |

The reference must be sampled within **240 s of 09:31 ET**. If the process first reaches
the window later (a late start), it writes `reference_missed.json` and all three variants
stand down for the day rather than compare against a forward recorded mid-session.

A strike whose call mid or put mid trades below intrinsic value is treated as a broken
print and skipped, so a stale leg cannot win the parity test.

## Candidate selection

| Side | Candidates |
|---|---|
| CALL | SELL call K, BUY call K+1, for every K at or above the ATM strike |
| PUT | SELL put K, BUY put K−1, for every K at or below the ATM strike |

Both legs must be two-sided and fresh (today's data, updated within 180 s). Vertical mid =
short mid − long mid. Dairy keeps the candidates with `0 < mid <= cap` and takes the
**highest** mid; ties go to the strike nearest the ATM. Nothing qualifying → the variant
does nothing and records the reason. Requiring both legs to be fresh at the same strike is
what stops a $5-region strike (where SPY has no $1 neighbour) from being selected.

## Trade construction

| Step | Rule |
|---|---|
| Size | 1 contract |
| 1 | BUY the long leg at the ask, 3 attempts of 20 s each (widening $0.02 per attempt) |
| 2 | Only after the long fills: SELL the short at `ceil_cent(long fill + credit target)`, where credit target = the vertical mid rounded up to $0.01 |
| 3 | Short unfilled 14 minutes after the variant fired → cancel it, then sell the long back at market |
| Partial | Partial long → cancel and unwind; a partial short is adopted as the position |

The long leg goes first because the account rejects a short call that is not covered.

**Why the short limit adds the long fill.** The spread's credit is what is left after
paying for the long leg, so the short must recover both the long's cost and the credit
target: `short limit = long fill + vertical mid (rounded up)`. Placing the short at the
bare vertical mid would sell a $1.00 long and a $1.16 short for a net **debit** of $0.84 —
a different trade from the one specified ("so the combined credit is at least that"). Both
numbers are logged at `entry_half` (`credit_target`, `short_limit`) so the day's review can
confirm the arithmetic.

Fill credit = short average fill − long average fill, read back from the order history, not
inferred from the limit price.

## Exits

| Exit | Rule |
|---|---|
| Hold | After the short fills there is no stop-loss and no take-profit — rule 7 |
| Short timeout | 14 min after the variant fired: cancel the short; if it never filled, sell the long at market (`unwound`) |
| Hard exit | 15:50 ET: buy back the SHORT first, then sell the LONG; 30 s budget per variant, 8 passes |
| Backstop | `flatten_options.py` flattens any remaining option leg at 15:50 ET, waiting up to 120 s for a fresh `state/option_close_*.lock` |

Leg order on every exit is short first, then long: buying back the short removes the
assignment risk, and only then is the protective long sold. A short ITM call must never be
assigned as shares.

Closing legs are accounted from confirmed order fills, never from the position endpoint,
which lags a fill (2026-11-17 incident). Every closing order is clamped to the broker's
remaining position, so a leg the guard already closed is never sold twice and Dairy cannot
end up short a call.

## Pre-trade gates (all enforced in code)

- Account `5829806`, market `US_OPTION`, underlying `US.SPY`, same-day expiry only.
- **Regular trading hours only (09:30–16:00 ET, weekdays).** A start outside that window
  logs `outside_rth` and exits without touching the broker; a loop that reaches 16:00 with
  a position open logs `OUTSIDE_RTH_STOP` and leaves the legs to the flatten guard.
- No pause/liquidate latch in `state/risk_guard_state.json`.
- Day loss stop: entry refused once account equity is **15% under the day's starting equity** (`option_book.day_loss_blocked()`, anchor in `state/option_day_start.json`, logged `daily_loss_stop`), sized to stay inside the -20% pause latch.
- Option book flat apart from Dairy's own `long_only` / `open` legs, and no working option
  orders that are not Dairy's — Dairy never adds to another agent's position and DropDrop
  never adds to Dairy's.
- Short option contracts held + 1 ≤ the platform's 5-contract pool (shared with DropDrop).
- 40 orders/day for this runner as its own circuit breaker, inside the 200/day account budget.
- At most one entry per variant per day; a start more than 60 s after a variant's entry time
  refuses that variant rather than back-filling it.
- Nothing is placed outside RTH; every order is tagged `DAIRY V1/V2/V3 …`.

## Execution

```bash
python3 dairy.py --check      # read-only: reference, current forward, side, what each variant would pick
python3 dairy.py              # dry-run: record and log the decisions, no orders
python3 dairy.py --execute    # paper orders on 5829806, RTH only
```

- Default is dry-run. Only `--execute` writes orders, and only through `sim order … --account 5829806` on `US_OPTION`, always `--session RTH`.
- Armed since 2026-11-19: [start_agents.sh](start_agents.sh) starts `dairy.py --execute` with the rest
  of the stack (through `qca/launch.py`), so the 03:58 ET launch brings Dairy up each weekday.
  Outside 09:30–16:00 ET it logs `outside_rth` and exits without touching the broker.
- State: `state/dairy/<YYYY-MM-DD>/` — `reference.json`, `reference_missed.json` if the
  09:31 window was missed, and `v1.json` / `v2.json` / `v3.json` with the decision, both
  codes, `long_fill`, `short_limit`, fills, credit and status. A restart the same day
  resumes the variant and manages an open spread; it never re-enters.
- A dry-run record never counts as traded: `--execute` resets a `simulated` record and
  enters for real (a dry-run `long_only` / `open` is managed as-is, never entered twice).
- Event log: `state/dairy_events.jsonl` — reference, every sample, move, candidate list,
  order, fill, timeout, exit.
- `--execute` holds `state/option_close_dairy.lock` while any spread is open, released when
  all variants are flat, so the 15:50 guard can tell who is closing.

## Escalation

- Short never filled and the long unwind fails → `not_flat` in state and `variant_unwound {ok: false}` in the log; a human must flatten.
- Close cannot reach flat → `NOT_FLAT` with the open legs; the guard still runs.
- Entry or manage loop raises → `entry_error` / `variant_error` with the option positions.
- Position still open at 16:00 ET → surface to the human immediately.
- `risk_guard.py --enforce` remains the authority for the −20%/−40% ladders; Dairy never resets a latch.

## Boundaries

- SPY 0DTE options only. No stock, no other underlying, no other expiry, no crypto, no other account.
- Regular session only: no sampling, entries or exits outside 09:30–16:00 ET on a weekday.
- 1 contract per variant, at most 3 spreads a day, always flat by 15:50 ET.
- No stop, no target, no averaging, no second attempt for a variant, no chasing an unfilled short.
- No orders after 2026-11-28 23:59 SGT.

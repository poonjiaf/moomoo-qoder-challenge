# Dairy v1.0 — SPY 0DTE end-of-day directional fade

Version: 1.0 (2026-11-19)
Account: 5829806 (US paper) · Market: `US_OPTION` · Underlying: `US.SPY` · Expiry: same day
Runner: [dairy.py](dairy.py) · Agent: [agents/09_dairy.md](../agents/09_dairy.md)

## Idea

The last hour of a 0DTE session is where the day's move has already been made but the
options premium has not fully given it back. Dairy measures the day with put-call parity —
the forward implied by the ATM call and put — and sells a one-wide credit vertical **against
that move**: a call spread after an up day, a put spread after a down day. It is a fade of
the continuation, not a bet on the close: the position is held unchanged (no stop, no
target) and bought back ten minutes before the bell.

Three variants enter later and later, each allowed to pay more for the spread. The earlier
variant takes whatever premium is available early; the later ones can only trade when the
spread has widened enough to clear their cap, which is precisely when the fade has more
room left.

## Variants

| Variant | Entry (ET) | Cap on the vertical mid | Purpose |
|---|---|---|---|
| v1 | 14:59 | 0.20 | first opportunity, cheapest premium |
| v2 | 15:14 | 0.33 | mid window |
| v3 | 15:29 | 0.46 | last window, richest premium |

Each variant is independent, trades 1 contract, and can enter once per day.

## Inputs

| Input | Source | Rule |
|---|---|---|
| Chain | `moomoo option chain US.SPY --start today --end today` | Same-day expiry, paired call/put strikes |
| Spot | `moomoo snapshot US.SPY` | `last_price`, else bid/ask mid |
| Leg quotes | `moomoo snapshot <codes> --format json` | Two-sided, `data_date` = today, update ≤ 180 s |

## Forward and the 09:31 reference

For every paired strike within $8 of spot, with both legs two-sided and neither leg below
intrinsic value:

```
error(K)  = | (call_mid − put_mid) − (spot − K) |
ATM       = argmin error(K)
forward   = K_atm + call_mid_atm − put_mid_atm
```

At 09:31 ET the forward is sampled once and written to `state/dairy/<date>/reference.json`,
so a restart resumes with the same reference. The sample is only accepted within **240 s of
09:31 ET**; a process that first reaches the window later writes `reference_missed.json` and
stands all three variants down for the day.

A leg priced below intrinsic (`call_mid < spot − K − 0.05`, `put_mid < K − spot − 0.05`) is
a stale or broken print — the 2026-11-18 afternoon produced exactly one — and the strike is
skipped rather than allowed to win the parity test.

## Signal

At each variant's entry time the forward is computed again and:

```
move = forward_now − forward_0931
abs(move) < 1.00        -> sideways, no trade
move > 0                -> CALL credit spread (sell the day's rally)
move < 0                -> PUT credit spread (sell the day's selloff)
```

## Candidate selection

| Side | Candidates | Vertical mid |
|---|---|---|
| CALL | SELL call K, BUY call K+1, for every K ≥ ATM | short mid − long mid |
| PUT | SELL put K, BUY put K−1, for every K ≤ ATM | short mid − long mid |

Both legs must be two-sided and fresh. Candidates with a non-positive mid are dropped. Of
those with `mid <= cap`, take the **highest** mid; ties go to the strike nearest the ATM.
If none qualifies, the variant does nothing that day and records why (`no candidate at or
under the X cap`).

## Trade construction

| Step | Rule |
|---|---|
| Size | 1 contract |
| 1 | BUY the long leg, limit at the ask; 3 attempts of 20 s, widening $0.02 per attempt |
| 2 | After the long fills: SELL the short, limit `ceil_cent(long_fill + credit_target)`, where `credit_target = ceil_cent(vertical mid)` |
| 3 | Short not filled 14 min after the variant fired → cancel it, then sell the long back at market |
| Partial | Partial long → cancel and unwind; partial short → cancel, adopt the filled quantity |

The long leg goes first because the account rejects an uncovered short call.

### The short limit

The vertical mid is the **net credit of the spread**, so it cannot also be the short leg's
price: selling the short at the vertical mid after paying for the long settles at a debit
(`short 0.19 − long 0.99 = −0.80`). The rule's own statement of intent — "so the combined
credit is at least that" — fixes the arithmetic: the short must recover the long's cost plus
the credit target.

```
credit_target = ceil_cent(vertical mid)               # e.g. 0.19
short_limit   = ceil_cent(long_fill + credit_target)  # e.g. 0.97 + 0.19 -> 1.16
net credit    = short_fill − long_fill                # >= credit_target when filled at the limit
```

Both numbers are logged at `entry_half`, and the realised credit at `short_filled`, so the
review can verify that the limit did what it was meant to.

## Hold and exit

| Exit | Rule |
|---|---|
| Hold | No stop-loss and no take-profit after the short fills |
| Short timeout | 14 min after the variant fired: cancel the short; if unfilled, sell the long at market |
| Hard exit | 15:50 ET: buy back the SHORT first, then sell the LONG |
| Backstop | `flatten_options.py` flattens anything left at 15:50 ET, after yielding to a fresh `option_close_*.lock` |

The hard exit gets 30 s per variant and 8 passes with limits that widen by $0.02 per attempt.
If it cannot reach flat it logs `NOT_FLAT` and leaves the legs to the guard.

Leg order is always short first: buying back the short removes assignment risk, and only
then is the protective long sold. Dairy is flat before the close — a short ITM call is never
carried into assignment.

## Sessions

SPY options are an RTH instrument. Dairy runs and trades only 09:30–16:00 ET on weekdays;
a start outside logs `outside_rth` and exits without sampling the chain. A loop that reaches
16:00 with a spread open logs `OUTSIDE_RTH_STOP` and hands the legs to the guard rather than
placing an order outside the session. Every order is submitted with `--session RTH`.

## Risk

| Item | Value |
|---|---|
| Size | 1 contract per variant, at most 3 spreads a day |
| Max loss at expiry | `(1.00 − credit) × 100` ≈ US$85 per spread at a 0.15 credit, ≈ US$250 for all three |
| Stop | None by design; the loss is bounded by the $1 wing |
| Exposure | 3 × $1.00 × 100 = US$300 of wing risk, well under 1% of equity |
| Short-contract pool | 3 contracts against the platform's 5, shared with DropDrop |
| Orders/day | ≤ 40 for this runner (entry 2–4, unwind 1, exit up to 8 per spread) inside the 200/day account budget |
| Carried risk | None: flat by 15:50 ET, no expiry-day assignment |

## Logging

`state/dairy_events.jsonl`, one JSON object per line with ET and SGT timestamps:

- `start`, `day_done`, `waiting_for_reference`, `reference_recorded`, `reference_error`, `reference_missed`
- `variant_sample` (forward, reference, move, ATM, spot), `candidate_choice` (every strike considered, the skipped count, the chosen spread)
- `variant_refused` / `variant_missed` / `entry_refused` (sideways, no candidate, late start, pool, latches)
- `entry_start`, `entry_half` (long fill, credit target, short limit), `entry_aborted`, `entry_error`
- `order_placed`, `order_canceled`, `cancel_failed`, `market_sell_failed`
- `short_filled` (fill and realised credit), `short_timeout`, `variant_unwound`
- `sim_entry` / `sim_exit` (dry-run), `state_reset_dry_run`
- `closed` / `NOT_FLAT`, `OUTSIDE_RTH_STOP`, `outside_rth`, `weekend`
- `resume_position`, `state_write_failed`, `lock_write_failed`

State lives in `state/dairy/<date>/`: `reference.json`, an optional `reference_missed.json`,
and one file per variant (`v1.json`, `v2.json`, `v3.json`) holding the status (`none |
simulated | aborted | long_only | open | unwound | closed | not_flat | refused`), the
decision, both codes, the fills and the credit. A dry-run record never blocks an `--execute`
run: the variant is reset and entered.

## Changelog

- v1.0 (2026-11-19): initial strategy. Three independent variants (14:59 / 0.20, 15:14 / 0.33,
  15:29 / 0.46 ET), 09:31 forward by put-call parity with a 240 s sampling window and an
  intrinsic-value gate, $1.00 sideways threshold, $1-wide credit vertical against the day's
  move at the highest mid within the cap, long leg first and the short limit set to the long
  fill plus the credit target, 14-minute short timeout with a market unwind, no stop and no
  target, 15:50 ET exit short-then-long, one contract per variant, per-variant state files,
  RTH only.

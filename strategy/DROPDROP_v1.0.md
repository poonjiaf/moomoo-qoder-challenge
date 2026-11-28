# DropDrop v1.0 — SPY 0DTE straddle-deceleration credit vertical

Version: 1.0 (2026-11-19)
Account: 5829806 (US paper) · Market: `US_OPTION` · Underlying: `US.SPY` · Expiry: same day
Runner: [dropdrop.py](dropdrop.py) · Agent: [agents/08_dropdrop.md](../agents/08_dropdrop.md)

## Idea

The ATM straddle mid is the market's price for the rest of the session's move. In the
last hour of a 0DTE session it decays as gamma burns off. When that decay *decelerates* —
a large five-minute drop followed by two visibly smaller ones — the market has stopped
repricing the tail downward as aggressively. DropDrop sells the call side of that
stabilisation: a $2-wide call credit vertical, sized small, held for at most nine minutes.

The position is short the ATM call and long the call $2 above it. Maximum loss is capped
by the wing; assignment risk is removed by being flat before the bell.

## Inputs

| Input | Source | Rule |
|---|---|---|
| Chain | `moomoo option chain US.SPY --start today --end today` | Same-day expiry, paired call/put strikes |
| Spot | `moomoo snapshot US.SPY` | `last_price`, else bid/ask mid |
| Leg quotes | `moomoo snapshot <codes> --format json` | Two-sided, `data_date` = today, update ≤ 180 s |

## ATM strike by put-call parity

For every paired strike within $8 of spot, with both legs two-sided and neither leg below
intrinsic value:

```
error(K) = | (call_mid − put_mid) − (spot − K) |
ATM      = argmin error(K)
```

`(call_mid − put_mid) = (spot − K)` is put-call parity at the money; the strike that
satisfies it most closely is the ATM strike. Straddle mid = `call_mid + put_mid` there.

A leg priced below intrinsic (`call_mid < spot − K − 0.05`, or `put_mid < K − spot − 0.05`)
is a stale or broken print — the afternoon of 2026-11-18 produced exactly such a print —
and the strike is skipped rather than allowed to win the parity test.

## Trigger (once per day)

Samples at 15:01, 15:06, …, 15:41 ET (nine samples, five minutes apart). Drops are the
positive changes between consecutive samples. At the newest sample:

1. take the run of consecutive drops ending at that sample (a flat, rising or failed
   sample ends the run);
2. find the largest drop in the run and its last occurrence;
3. trigger only if at least two drops follow it and **both are smaller than it**.

The rule is deliberately evaluated only on drops that are still consecutive: a flat
print in the middle of a decline breaks the sequence rather than being ignored.

One trigger per day. If no trigger fires by the 15:41 sample, the day is skipped.

Worked example — mids 10.00, 9.00, 7.00, 5.50, 4.50 give drops 1.00, 2.00, 1.50, 1.00:
the largest is 2.00 and the two drops after it (1.50, 1.00) are both smaller → trigger.

Counter-example — mids 10.00, 9.00, 7.00, 6.00 give drops 1.00, 2.00, 1.00: only one drop
follows the largest → no trigger.

## Trade construction

| Step | Rule |
|---|---|
| Size | 5 contracts (default), clamped to the platform's 5-short-contract pool |
| 1 | BUY `K+2` call, limit at the ask; 3 attempts of 20 s each |
| 2 | SELL ATM call (`K`), limit `round(vertical mid − 0.01, 2)`, where vertical mid = `ATM call mid − (K+2) call mid` |
| 3 | Short unfilled after 60 s → cancel the short, then sell the long back at market |
| Partial | Partial long → cancel and unwind; partial short → cancel and run the recorded fill as the position |

The long leg goes first because the account rejects a short call that is not covered.
The short limit sits one cent inside the vertical mid so the spread is offered to the
market rather than resting at the mid.

Fill credit = short average fill − long average fill. Both are read back from the order
history, not inferred from the limit price.

## Sessions

SPY options are an RTH instrument, so DropDrop runs in the regular session only:
09:30–16:00 ET, weekdays. A start outside that window logs `outside_rth` and exits without
sampling the chain; a manage loop that reaches 16:00 with a position open logs
`OUTSIDE_RTH_STOP`, latches `halted`, and leaves the legs to the flatten guard. Every order
is submitted with `--session RTH`; nothing is placed in premarket, after hours or overnight.

## Exits

| Exit | Rule |
|---|---|
| Stop | Checked every 5 s: vertical mid (`short mid − long mid`) ≥ fill credit + 0.60 → buy back the short, then sell the long; retried with widening limits until flat, never past 16:00 ET |
| Hard exit | 15:50 ET: same sequence with a 40 s budget; if it cannot finish it logs `handoff_to_guard` and releases the lock |
| Backstop | `flatten_options.py` flattens all option legs at 15:50 ET, waiting up to 120 s while any option agent holds a fresh `state/option_close_*.lock` and then closing whatever is left |

Leg order on every exit is short first, then long: buying back the short removes the
assignment risk, and only then is the protective long sold.

Legs are tracked from confirmed order fills. The position endpoint lags fills and caused
duplicate exits when the stock runners trusted it (2026-11-17 incident). Closing orders are additionally clamped to the broker's remaining position, so a leg
already closed elsewhere is never sold twice.

## Risk

| Item | Value |
|---|---|
| Max loss at expiry | (2.00 − credit) × 100 × 5 ≈ US$500 at a 1.00 credit, < 0.5% of equity |
| Stop loss | 0.60 × 100 × 5 = US$300 plus fees |
| Exposure | 5 contracts × $2.00 wing = US$1,000 notional, about 1% of equity |
| Daily trades | 1 |
| Orders/day | ≤ 8 for this runner (entry 2–4, exit 2–4) under the 200/day account budget |
| Carried risk | None: flat by 15:50 ET, no expiry-day assignment |

## Logging

`state/dropdrop_events.jsonl`, one JSON object per line with ET and SGT timestamps:

- `start`, `sample` (spot, strike, parity error, call/put mids, straddle mid)
- `sample_error` / `sample_missed` (why a sample could not be used)
- `trigger_eval` (drops, peak, peak index, drops after the peak, verdict)
- `entry_guard_refusal`, `entry_plan`, `order_placed`, `entry_result`, `order_canceled`
- `manage_tick` (vertical mid, stop level, open P&L), `stop_triggered`, `hard_exit`
- `closed` / `NOT_FLAT`, `HALT`, `handoff_to_guard`, `flatten_lock` (held/released)
- `outside_rth`, `OUTSIDE_RTH_STOP`, `OUTSIDE_RTH_POSITION_OPEN` (the RTH gate)

`state/dropdrop_state.json` holds the day's sample series, trigger, open trade and order
count so a restart resumes rather than re-triggers.

## Changelog

- v1.0 (2026-11-19): initial strategy. Nine five-minute samples 15:01–15:41 ET, ATM by
  put-call parity with an intrinsic-value gate, deceleration trigger (largest drop plus
  two smaller drops), long-leg-first $2 call credit vertical, 60-second short-leg
  timeout with market unwind, 5-second stop at credit + 0.60, 15:50 ET hard exit, one
  trade per day. Regular session only (09:30–16:00 ET) with the `option_close_dropdrop.lock`
  handshake against the 15:50 flatten guard.

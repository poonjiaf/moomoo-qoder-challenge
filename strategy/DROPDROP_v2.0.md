# DropDrop v2.1 — SPXW 0DTE straddle-deceleration call vertical

Version: 2.1 (2026-11-27)
Account: 5829806 (US paper) · Market: `US_OPTION` · Underlying: SPX index · Root: **SPXW only**
Runner: [dropdrop.py](../dropdrop.py) · Agent: [agents/08_dropdrop.md](../agents/08_dropdrop.md)

Supersedes [DROPDROP_v1.0.md](DROPDROP_v1.0.md) (SPY 0DTE, 5 contracts, 15:50 flatten), which
is kept for history only. Nothing in v1.0 is live any more.

## Idea

The SPXW ATM straddle mid is the market's price for the rest of the session's move. In the
last hour of a 0DTE session it decays as gamma burns off. When that decay *decelerates* — a
large five-minute drop followed by two visibly smaller ones — the market has stopped
repricing the tail downward as aggressively. DropDrop sells the call side of that
stabilisation: a 15-point-wide call credit vertical, one contract, held to the cash
settlement unless the stop fires.

The reason for the move off SPY: SPY is an ETF whose quote is a different price series from
the SPX index, so the same rules fed by SPY quotes do not reproduce the reference bot's
samples. **Every number this version uses comes from the SPXW chain.** No SPY, ETF or index
ticker price is read anywhere in the decision path.

## Instrument

| Item | Rule |
|---|---|
| Root | `SPXW` (weekly/daily, **PM-settled at 16:00 ET**, cash-settled) |
| Expiry | today, 0DTE |
| Never | `SPX` monthly (AM-settled on the opening print — guardrail 10), `SPXO`, SPY, SPY options |
| Grid | $5 strikes |
| Tick | $0.05; every limit is rounded on the grid in the direction the rule names |
| Multiplier | 100 (1 point = US$100 per contract) |

The chain command names the index (`moomoo option chain US..SPX --start today --end today`)
and returns the AM-settled monthly **beside** the PM-settled weekly on the same date. The
filter is the code prefix: a row is usable only when its code starts with `SPXW` and its
six-digit expiry is today. On 2026-11-20 that date carried 1,110 such AM contracts next to
1,014 tradable SPXW ones.

## Inputs

| Input | Source | Rule |
|---|---|---|
| Chain | `moomoo option chain US..SPX --start today --end today` | `SPXW` rows only, paired call/put strikes |
| Leg quotes | `moomoo snapshot <codes> --format json` | Two-sided, `data_date` = today, update ≤ 180 s |
| Forward | derived from the chain | `strike + call mid − put mid` at the ATM strike |
| Underlying price | **not read** | decisions never touch a SPY/ETF/index price |

## ATM strike and forward

Only strikes whose call and put are both quoted two-sided and fresh are considered. Every
such strike implies a forward by parity:

```
F(K) = K + call_mid(K) − put_mid(K)
```

The window is three strikes — the strike nearest the chain-implied forward and its two grid
neighbours — so a bad print cannot drag the pick 15 points away. Inside the window:

```
ATM = argmin | call_mid(K) − put_mid(K) |        ← "closest by put-call parity"
forward  = ATM + call_mid(ATM) − put_mid(ATM)
straddle mid = call_mid(ATM) + put_mid(ATM)
```

Why not rank on the residual `|(call−put) − (forward−K)|`: parity holds at *every* strike,
so that residual is ~0 everywhere and does not identify the money. On 2026-11-20 it let the
v1 pick hop 700 → 701 → 685 while spot moved 3.6 points. The |call mid − put mid| gap grows
by ~$1 per strike away from the money, which is exactly the discriminator.

A print whose implied forward sits more than 1.00 point from the window median is treated
as broken and dropped (`skipped` in the log), so a stale leg cannot set the straddle.

To find the window without an index price, the sampler walks the chain: quote a strike, take
its own parity forward, jump to the strike nearest that forward, and stop when it no longer
moves (≤ 6 probes).

## Signal (once per day)

Samples at 15:01, 15:06, 15:11, 15:16, 15:21, 15:26, 15:31, 15:36, 15:41 ET (nine samples,
five minutes apart). Each sample logs the ATM strike, the call and put mids, the straddle
mid and the forward.

Drops are the positive changes between consecutive samples. At the newest sample:

1. take the run of consecutive drops ending at that sample (a flat, rising or missing
   sample ends the run);
2. find the largest drop in the run — its **first** occurrence;
3. trigger only if at least two drops follow it and **both are smaller than it**.

A repeat of the same size after the largest is *not* smaller, so it blocks the trigger.
One trigger per day; if none fires by 15:41 the day is skipped.

Worked example — mids 10.00, 9.00, 7.00, 6.50, 6.30 give drops 1.00, 2.00, 0.50, 0.20: the
largest is 2.00 and the two after it are both smaller → trigger.
Counter-example — mids 10.00, 8.00, 7.00, 5.00, 4.50, 4.20 give drops 2.00, 1.00, 2.00, 0.50,
0.30: the second 2.00 is not smaller than the first → no trigger.

## Trade — default day (non-FOMC): sell the call vertical

| Step | Rule |
|---|---|
| Size | **1 contract** |
| 1 | BUY the call 15 points above the ATM strike (3 grid steps), limit at the ask, +0.05 per retry, 20 s each |
| 2 | SELL the ATM call, limit `round_to_0.05(long fill + credit target)` |
| Credit target | `round_to_0.05(vertical mid − 0.10)`, where vertical mid = `ATM call mid − (ATM+15) call mid` |
| 3 | Short SELL **refused by the broker** (no order exists) → retry it every **10 s for 1 minute**; if it is still refused, sell the long back at the bid and abort |
| 4 | Short **accepted but unfilled at 15:50 ET** → cancel it, then sell the long back at the bid |
| Partial | Partial long → unwind and abort; partial short → cancel, keep the filled quantity as the position |

The long leg goes first because the account refuses an uncovered short, so a refused short
would leave the long naked — that is why a refusal is retried and, failing that, unwound:
the long is never held without a short for more than a minute. The short limit is
anchored on the long fill that actually happened, so the **net credit** equals the target:
`short fill − long fill = vertical mid − 0.10`. Once the broker **accepts** the order there
is no chase — the short rests at that limit until 15:50 ET or a fill.

Fill credit = short average fill − long average fill, both read back from the order history,
never inferred from the limit price.

## Exit — default day

| Exit | Rule |
|---|---|
| Stop | Every **5 s**: vertical mid (`short mid − long mid`) ≥ fill credit + **6.00**, rounded **up** to $0.05 → buy back the **short** first, then sell the **long** |
| Stop fill | Each leg's first limit is the touch (ask to buy, bid to sell); if it does not fill at once, the limit steps **$0.05 every 2 s** until filled, cancel-and-replace each time (a resting reprice never fills in this sim) |
| Take profit | none |
| Otherwise | hold to the **cash settlement at 16:00 ET** |
| Assignment | none — SPXW is cash-settled, so there is no share delivery and **no 15:50 flatten** for these legs |

The stop is live from the moment the short fills until the close. At 16:00 the runner stops
trading, watches the legs disappear for up to 10 minutes and records `settled`. If the
legs are still shown it records `settlement_pending` and keeps the state open, so the book
stays attributed.

## Trade — FOMC decision day (2026: 9 December)

| Step | Rule |
|---|---|
| Size | 1 contract |
| 1 | BUY the ATM call, limit at the ask, +0.05 per retry, 20 s each |
| 2 | SELL the call **40 points** above it, limit `long fill − (vertical mid + 0.10)` |
| Net debit limit | `round_to_0.05(long mid − short mid + 0.10)` — no chase |
| 3 | Short refused by the broker → same retry: every 10 s for 1 minute, then sell the long back and abort |
| 4 | Short accepted but unfilled at 15:50 ET → cancel it, sell the long back |
| Exit | **no stop, no take-profit**; hold to the cash settlement |

The 40-point short funds most of the ATM call, so the structure is long the move at a
fraction of the outright premium, with the debit as the whole risk.

## Sizing and risk

| Item | Value |
|---|---|
| Contracts | 1 (runner default; `--contracts` is clamped to the 5-short pool) |
| Long leg premium | ~US$200–3,500 depending on the strike (inside the 0.5 %-per-buy cap when the wing is 15 points) |
| Max loss, credit vertical | (15.00 − credit) × 100 ≈ **US$1,080–1,500** = 1.1–1.5 % of equity at a 4.00–0.00 credit |
| Stop loss, credit vertical | 6.00 × 100 = **US$600** = 0.6 % of equity |
| Max loss, FOMC vertical | the debit, ≤ 40.00 × 100 = **US$4,000** = 4 % of equity |
| Daily trades | 1 |
| Orders/day | ≤ 8 for this runner (entry 2, resting-short rechecks, stop 2–4) under the 200/day budget |
| Carried risk | none: cash-settled at 16:00 ET, nothing survives the close |

5 contracts would put the same structure at 5.5–7.5 % of equity — that needs the
instrument-specific SPX ceiling (US$8,000 per buy / 8 % per position) and was not chosen;
the rule says 1.

## Sessions and the shared book

RTH only: 09:30–16:00 ET, weekdays. A 03:00–09:30 weekday start waits for the bell
(`waiting_for_rth`) instead of exiting, so the 03:58 ET launch arms the agent. Every order
carries `--session RTH`.

Before entry: the shared 5-short-contract pool must have room (`option_book.entry_guards`),
no option leg may be unclaimed by a live state file, no working option order may be
unattributable, the risk-guard latches must be clear and the day must not be 15 % down
(`option_book.day_loss_blocked`). A co-tenant's claimed SPY/QQQ spread does not block this
one; its short contracts count against the pool.

SPXW legs are cash-settled, so `flatten_options.py` leaves them alone (guardrail 12 has an
SPXW exception) and no `option_close_dropdrop.lock` handshake is needed. Ownership:
`state/dropdrop_state.json` claims the two SPXW legs while the trade is open, and
`option_book.owners()` reads it exactly like the SPY tenants.

## Logging

`state/dropdrop_events.jsonl`, one JSON object per line, ET and SGT timestamps:

- `start`, `session_ready` (root, strike count, FOMC flag, sample clock)
- `sample` (label, ATM strike, call/put mids, straddle mid, forward, parity gap, candidates,
  search probes) — the line to compare against the reference bot
- `sample_error`, `sample_missed`, `chain_retry`, `chain_failed`, `no_expiry`
- `trigger_eval` (drops, peak, peak index, drops after the peak, verdict)
- `entry_refused`, `entry_plan` (both codes, both mids, vertical mid, target, limit),
  `order_placed`, `leg_filled`, `short_resting`, `entry_result`, `order_canceled`
- `order_rejected` (the broker refused an order; the runner continues), `short_retry`
  (one refused attempt with its elapsed/remaining seconds), `short_accepted`, `short_refused`
  (the 1-minute window closed), `short_retry_budget`, `long_unwound`
- `manage_start`, `manage_tick` (every 60 s: vertical mid, stop level, open P&L),
  `stop_triggered`, `leg_closed`, `spread_closed`
- `settlement_window`, `settled`, `settlement_pending`
- `outside_rth`, `waiting_for_rth`, `OUTSIDE_RTH_POSITION_OPEN`, `HALT`

`state/dropdrop_state.json` holds the day's sample series, the trigger (with its mode),
the open trade, the order count and any halt — so a restart resumes instead of
re-triggering, and **a dry-run record never counts as traded** (`block_on_recorded_trigger`).

## Changelog

- v2.1 (2026-11-27): **a refused short SELL is retried instead of ending the entry.** On
  2026-11-25 the ATM call long filled at 5.05 and the broker refused the short leg, so the
  runner (whose `place()` raised on the refusal) was halted holding the long alone to the
  cash settlement, −US$505.00. `place()` now catches a broker refusal, logs `order_rejected`
  and returns nothing, and `sell_short_with_retry()` retries the short every **10 s for
  1 minute** (6 attempts). An order the broker accepts is returned at once and still rests
  to 15:50 ET as before; if the window closes with no order, the long is sold back at the
  bid and the entry aborts (`HALT` only when that unwind itself fails). The FOMC debit
  vertical uses the same path. Orders the broker refuses no longer count against the
  8-orders-a-day budget, because no order exists. No trigger, strike, wing, credit target,
  stop or settlement rule changed. Tests: [tools/test_dropdrop_spx.py](../tools/test_dropdrop_spx.py)
  25 → **30**.

- v2.0 (2026-11-21): instrument moved from SPY 0DTE to **SPXW 0DTE** so the data matches the
  reference bot: SPXW-only chain filter (AM-settled monthly banned), ATM and forward from the
  chain's own put-call parity with no index price, ATM picked by the smallest
  |call mid − put mid| with a broken-print filter, $0.05 tick rounding, 1 contract, 15-point
  wing, credit target mid − 0.10, stop at fill credit + 6.00 checked every 5 s and stepped
  $0.05 every 2 s, short cancelled at 15:50 ET, no take-profit and no 15:50 flatten — the
  position is held to the 16:00 ET cash settlement. FOMC decision days (2026-12-09) buy the
  vertical instead (40-point short, limit mid + 0.10, no stop). The flatten guard now leaves
  SPXW legs alone.

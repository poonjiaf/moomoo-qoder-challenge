# Strategy v1.5 — Bearish SQQQ Momentum Scalp

Version: 1.5 (2026-11-17) — supersedes [BEARISH_v1.4.md](BEARISH_v1.4.md)
Owner: davidpoon · Account: 5829806 · Script: [bearish.py](../bearish.py) · Agent: [agents/05_bearish.md](../agents/05_bearish.md)

## Intent

Capture short, repeatable down-moves in SPY through SQQQ while SPY is falling,
using 10-second SPY trend confirmation instead of SQQQ's own noisy ticks. Long
SQQQ, one symbol, flat by 19:50 ET.

## Signal

SPY trades are bucketed into 10-second windows.

- **Rule A**: 5 consecutive falling bucket closes.
- **Rule B**: 10+ consecutive rising bucket closes, then 3 consecutive falling
  bucket closes. B does not require 5 falls: the long advance is the
  confirmation, so the turn is entered one to two buckets earlier than A.
- **Setup label**: an entry is labelled `B` when the 10-rise precursor is
  present, `A` otherwise. The label is written into the order text.
- **Deadband**: a bucket only counts when its close moves at least 0.02
  (2 SPY ticks) from the previous close. Smaller changes and repeat prints
  are **flat**; flat ends both streaks and feeds the exit counter.
- **Data gap**: a gap above 20 s resets all streaks so thin pre/post prints
  cannot manufacture a trend.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.SQQQ`, long only (inverse ETF) |
| Lot | 11 shares |
| First add | Rule A at 5 falls, or Rule B at 3 falls after 10 rises (lot 1) |
| Further adds | On down-streaks of 6, 9, 12, 15 only (lots 2–5) |
| Max per group | 55 shares |
| Max per day | 3 groups, 15 buys |
| Per-buy cap | ≤ 0.5% of total account equity at the execution price (10 shares at ~$45.90); 5 buys ≈ 2.3% |
| Lot semantics | 11 shares is the upper bound; the actual qty is `min(11, 0.5% × equity / price)` |
| Entry order | Limit at ask, `RTH` 09:30–16:00, `EXTENDED` otherwise |
| Exit | All shares on 1 rise of ≥ 0.02, or 3 consecutive non-down (flat or rising) buckets |
| Exit order | Limit at bid, same session mapping |
| Time stop | Last entry 19:40 ET; flat 19:50 ET; no overnight holds |

## Daily lifecycle

1. Before 04:00 ET: idle. At 04:00 the premarket period begins and 10-second
   bucketing starts.
2. Group 1, 2, 3: each starts on a fresh A or B trigger. Adds happen only on
   down-streaks of 6, 9, 12, and 15. Any rise of ≥ 0.02, or three non-down buckets, closes the
   whole group.
3. After a group closes, the next trigger can open the next group, up to 3 per
   day.
4. 19:40 ET: entries stop. 19:50 ET: flatten. 20:00 ET: script stops.

## Risk envelope

- 5% max notional per position (55 shares is the hard group cap).
- Max 10 concurrent positions account-wide; the four trend runners share
  the cap. Each position can reach 2.5% of equity (a full 5-buy group),
  and account-wide gross exposure is capped at 25% and checked before
  every buy.
- -2% daily equity loss: flatten and halt for the day.
- Drawdown ladders: -20% pause, -40% liquidate (`risk_guard.py`); Bearish reads
  the latch and never resets it.
- Limit orders only outside RTH; no overnight exposure.

## Known limitations

- Tick sampling polls every 5 s with the last 750 SPY prints; in the busiest
  RTH minutes 750 prints can cover only a few seconds, which is still enough
  for the newest 1–2 buckets but can miss earlier bucket closes.
- Bucket closes come from trade prints, not quotes; thin pre/post periods can
  produce gaps and skipped buckets.
- A B entry at 3 falls can be a false turn: a 10-rise advance often continues.
  The 1-rise exit caps the damage at roughly one bucket of adverse move.
- A limit at the ask/bid can miss a fast move; missed buys simply do not add,
  and the group still exits on the signal.
- SQQQ is an inverse ETF: it decays in choppy markets and is not a hedge for
  overnight exposure, which is why the position is flattened daily.

## Change log

- v1.5 (2026-11-17): 10-second buckets are classified with a 0.02 deadband (2 SPY ticks) instead of the sign of the change, so 1-cent print noise is flat. Non-down exit widened from 2 to 3 buckets to match. Runners log every bucket (`ts`, `price`, `delta`, `class`) for tuning. `MIN_MOVE=0.02`, `NONDIR_EXIT=3`.
- v1.4 (2026-11-17): concurrency raised from 2 to 10 positions, each up to
  2.5% of equity; account-wide gross exposure capped at 25%. Runner
  `MAX_CONCURRENT=10`, `MAX_GROSS_PCT=0.25`.
- v1.3 (2026-11-17): per-buy notional capped at 0.5% of total equity; the 11-share lot
  is now an upper bound, so five buys stay ≤ 2.5% of equity. Runner `MAX_BUY_PCT=0.005`.

- v1.2 (2026-11-17): Rule B restored with its own 3-fall trigger after a 10-rise
  run; Rule A stays at 5 falls. Adds unchanged at 6/9/12/15.
- v1.1 (2026-11-17): Rule A raised from 3 to 5 consecutive falls; B's final leg
  followed to 5. Entry stays lot 1 at the trigger, adds at 6/9/12/15.
- v1.0 (2026-11-17): initial rules — 10 s SPY buckets, 3-fall trigger, 5 lots x
  3 groups, 1-rise / 2-non-down exit, 19:50 ET flatten.

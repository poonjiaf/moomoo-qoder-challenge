# Strategy v2.2 — Bearish SQQQ Momentum Scalp

Version: 2.5 (2026-11-23) — 3% trailing stop under the group's high is the only exit; -15% daily stop — supersedes [BEARISH_v1.5.md](BEARISH_v1.5.md)
Owner: davidpoon · Account: 5829806 · Script: [bearish.py](../bearish.py) · Agent: [agents/05_bearish.md](../agents/05_bearish.md)

## Intent

Capture short, repeatable down-moves in SPY through SQQQ while SPY is falling,
using 60-second SPY trend confirmation instead of SQQQ's own noisy ticks. Long
SQQQ, one symbol, flat twice: the whole group is sold at 15:55 ET and again at
the 19:50 ET hard flatten.

## Signal

SPY trades are bucketed into 60-second windows.

- **Rule A**: 5 consecutive falling bucket closes — any flat or rising bucket
  restarts the count.
- **Rule B**: 10+ consecutive rising bucket closes **immediately followed by**
  3 consecutive falling bucket closes — nothing in between (no flat, no fall).
  Any other bucket resets the 10-rise run to zero. B does not require 5 falls:
  the long advance is the confirmation, so the turn is entered one to two
  buckets earlier than A.
- **Setup label**: an entry is labelled `B` when the 10-rise precursor is
  present, `A` otherwise. The label is written into the order text.
- **Deadband**: a bucket only counts when its close moves at least 0.10
  (10 SPY cents) from the previous close. Smaller changes and repeat prints
  are **flat**; flat ends both streaks and feeds the exit counter.
- **Data gap**: a gap above 90 s resets all streaks so thin pre/post prints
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
| Exit | All shares when price is 3% under the highest price since the group opened — a 3% trailing stop that ratchets up with each new high and never down, seeded from the group's average entry. No trend-break exit: a rising bucket no longer closes the group. The stop reads the traded symbol's own live quote — the pre/after/overnight print, then the bid — never `last_price` outside RTH, which stays on the previous close until the next regular print. |
| Exit order | Limit at bid, same session mapping |
| Time stop | Two zero points: entries stop 15:45 ET, the whole group is sold at 15:55 ET, entries re-arm 16:00 ET; then last entry 19:40 ET and the hard flatten 19:50 ET. No overnight holds |
| Half day | On a date in `HALF_DAYS` (early close 13:00 ET) the two zero points collapse to one: **entries stop 12:30 ET, the whole group is sold at 12:55 ET, and nothing trades in the postmarket** — the 16:00 ET re-arm does not happen |

## Daily lifecycle

1. Before 04:00 ET: idle. At 04:00 the premarket period begins and 60-second
   bucketing starts.
2. Group 1, 2, 3: each starts on a fresh A or B trigger. Adds happen only on
   down-streaks of 6, 9, 12, and 15. A rise does not close the group; it stays
   open until price is 3% under the group's high since entry, or until one of the
   two daily zero points.
3. After a group closes, the next trigger can open the next group, up to 3 per
   day.
4. 15:45 ET: entries stop. 15:55 ET: the whole group is sold (first zero).
   16:00 ET: entries re-arm with the postmarket session. 19:40 ET: entries stop.
   19:50 ET: hard flatten. 20:00 ET: script stops.

## Risk envelope

- 5% max notional per position (55 shares is the hard group cap).
- Max 10 concurrent positions account-wide; the four trend runners share
  the cap. Each position can reach 2.5% of equity (a full 5-buy group),
  and account-wide gross exposure is capped at 38% (webinar target band 35–38% under the 40% ceiling; current lots deploy ≤ 25%) and checked before
  every buy.
- -15% daily equity loss: flatten and halt for the day, checked every 60 s and kept inside the -20% pause latch so it still binds.
- Drawdown ladders: -20% pause, -40% liquidate (`risk_guard.py`); Bearish reads
  the latch and never resets it.
- Limit orders only outside RTH; no overnight exposure.

## Known limitations

- The stop is a limit sell at the bid: in a fast move it can fill below the trail level.
- There is no reversal exit, so a group that turns against the position bleeds
  to −5% before it closes. With five lots on, that is the whole group's loss.
- Buckets are 1-minute bars (`moomoo kline --ktype 1`), not trade prints: on
  2026-11-23 a 62-print/s tape put the newest 750 ticks inside 12 s, so no
  closed bucket ever entered the window and every runner sat idle.
- Thin pre/post periods can still produce a >90 s gap, which resets the streaks.
- A B entry at 3 falls can be a false turn: a 10-rise advance often continues.
  Nothing exits that early any more; the 3% stop is the only backstop.
- A limit at the ask/bid can miss a fast move; missed buys simply do not add.
- SQQQ is an inverse ETF: it decays in choppy markets and is not a hedge for
  overnight exposure, which is why the position is flattened daily.

## Change log

- v2.3 (2026-11-20): at the owner's request the trail tightens from 5% back to **3%** (`STOP_LOSS_PCT=0.03`) on all four runners. The rule is otherwise unchanged — still measured under the highest price reached since the group opened, still ratcheting up only, still seeded from the average entry, still the only exit short of the 19:50 ET flatten. A group now gives back 3% from its high before it exits, so the intended exit is closer to the peak and a group that never trades above entry keeps a 3%-below-entry floor. The daily stop stays at -15% and the account latches at -20% / -40%.
- v2.2 (2026-11-20): at the owner's request the trail widens from 3% to **5%** (`STOP_LOSS_PCT=0.05`) and the daily loss stop from −5% to **−15%** (`DAILY_LOSS_PCT=0.15`); the account drawdown latches stay at −20% / −40%. The daily stop is deliberately kept inside the −20% pause latch: drawdown is peak-to-trough and therefore always at least the day's loss, so a stop at 20% could never fire — the latch would trip first. At 15% it still binds, stops new entries and flattens, and leaves the latch as the backstop. A group now rides a 5% pullback before it exits, which is wider than most intraday swings at these prices, so the 19:50 ET flatten will close most groups.
- v2.1 (2026-11-19): at the owner's request the trail widens from 1% to **3%** (`STOP_LOSS_PCT=0.03`) and the daily loss stop from −2% to **−5%** (`DAILY_LOSS_PCT=0.05`); the account drawdown latches stay at −20% / −40%. A group now rides a normal pullback instead of exiting on a 1% dip, and the day can run twice as deep before the stop flattens it.
- v2.0 (2026-11-19): the stop is now a **1% trailing stop** — 1% under the highest price reached since the group opened, ratcheting up with every new high and never down, seeded from the group's average entry so a group that never trades above entry keeps the 1%-below-entry floor. Replaces the 1%-below-average-entry stop at the owner's request; a normal pullback after a run-up now exits the whole group sooner. Price source unchanged (the session's own quote, then the bid).
- v1.9 (2026-11-18): the stop is now the only exit — 1% below average entry (`STOP_LOSS_PCT=0.01`), replacing the 3% hard stop, and both trend-break exits (1 opposite bucket, 3 non-directional buckets) are removed. Adds are unchanged at 6/9/12/15.
- v1.8 (2026-11-18): 60-second buckets — `BUCKET_MS=60000`, deadband 0.10 (10 SPY cents), gap reset 90 s, poll 15 s. Rule counts unchanged: A spans 5 minutes, B 10 minutes plus 3.
- v1.7 (2026-11-18): Rule A and Rule B require strict adjacency — any flat or intervening bucket restarts the count.
- v1.6 (2026-11-17): added a position-level hard stop at −3% vs average entry, checked on every bucket before the signal exits, and raised the gross-exposure ceiling to 38% (target band 35–38% under the webinar's 40% limit). Lots unchanged, so deployment stays ≤ 25%. Runner `STOP_LOSS_PCT=0.03`, `MAX_GROSS_PCT=0.38`.
- v1.5 (2026-11-17): 10-second buckets are classified with a 0.02 deadband (2 SPY ticks) instead of the sign of the change, so 1-cent print noise is flat. Non-down exit widened from 2 to 3 buckets to match. Runners log every bucket (`ts`, `price`, `delta`, `class`) for tuning. `MIN_MOVE=0.02`, `NONDIR_EXIT=3`.
- v1.4 (2026-11-17): concurrency raised from 2 to 10 positions, each up to
  2.5% of equity; account-wide gross exposure capped at 38% (webinar target band 35–38% under the 40% ceiling; current lots deploy ≤ 25%). Runner
  `MAX_CONCURRENT=10`, `MAX_GROSS_PCT=0.25`.
- v1.3 (2026-11-17): per-buy notional capped at 0.5% of total equity; the 11-share lot
  is now an upper bound, so five buys stay ≤ 2.5% of equity. Runner `MAX_BUY_PCT=0.005`.

- v1.2 (2026-11-17): Rule B restored with its own 3-fall trigger after a 10-rise
  run; Rule A stays at 5 falls. Adds unchanged at 6/9/12/15.
- v1.1 (2026-11-17): Rule A raised from 3 to 5 consecutive falls; B's final leg
  followed to 5. Entry stays lot 1 at the trigger, adds at 6/9/12/15.
- v1.0 (2026-11-17): initial rules — 10 s SPY buckets, 3-fall trigger, 5 lots x
  3 groups, 1-rise / 2-non-down exit, 19:50 ET flatten.

- v2.5 (2026-11-23): at the owner's request the day now has **two zero points**.
  Entries stop at **15:45 ET**, the whole group is sold at **15:55 ET** (reason
  `flatten 15:55`, same forced-exit path as the old flatten), entries re-arm at
  **16:00 ET** with the postmarket session, and the existing 19:40 ET entry stop /
  **19:50 ET hard flatten** still closes the day. The 15:55 flush only fires inside
  the 15:55-16:00 window, so a postmarket group opened after 16:00 is never
  liquidated by it; the 3% trail, the -15% daily stop and the group/buy caps are
  unchanged — a group closed at 15:55 still consumes one of the 3 groups.
  `MIDDAY_PAUSE_HHMM` / `MIDDAY_FLATTEN_HHMM` / `MIDDAY_RESUME_HHMM` and
  `entries_paused()`; `tools/test_stops.py` grows to 20 cases.
- v2.4 (2026-11-23): bucket feed changed from the last 750 trade prints to
  1-minute kline bars (`moomoo kline --ktype 1`, extended-time 1 before 09:30 and
  after 16:00 ET). No rule changed — still 60 s buckets, same deadband, same
  trigger — but a closed bucket is now always inside the window; at 62 prints/s
  the print window covered 12 s and the runners saw no closed bucket at all.

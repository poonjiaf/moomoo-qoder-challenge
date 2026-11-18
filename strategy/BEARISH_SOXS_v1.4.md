# Strategy v1.7 — BearishSOXS Momentum Scalp

Version: 1.7 (2026-11-18) — 1% stop is the only exit; the trend-break exits are removed — supersedes [BEARISH_SOXS_v1.3.md](BEARISH_SOXS_v1.3.md)
Owner: davidpoon · Account: 5829806 · Script: [bearishsoxs.py](../bearishsoxs.py) · Agent: [agents/07_bearishsoxs.md](../agents/07_bearishsoxs.md)

## Intent

Capture short down-moves in the semiconductor sector through SOXS (3x
semiconductor bear) while SOXX is falling, using SOXX 60-second trend
confirmation instead of SOXS's own noisy ticks. Same rule set as
[Bearish](BEARISH_v1.2.md), different signal instrument. Long SOXS, one symbol,
flat by 19:50 ET.

## Signal

SOXX trades are bucketed into 60-second windows.

- **Rule A**: 5 consecutive falling bucket closes — any flat or rising bucket
  restarts the count.
- **Rule B**: 10+ consecutive rising bucket closes **immediately followed by**
  3 consecutive falling bucket closes — nothing in between (no flat, no fall).
  Any other bucket resets the 10-rise run to zero.
- **Setup label**: an entry is labelled `B` when the 10-rise precursor is
  present, `A` otherwise. The label is written into the order text.
- **Deadband**: a bucket only counts when its close moves at least 0.10
  (10 SOXX cents) from the previous close. Smaller changes and repeat prints
  are **flat**; flat ends both streaks and feeds the exit counter.
- **Data gap**: a gap above 90 s resets all streaks so thin pre/post prints
  cannot manufacture a trend.

SOXX is the unlevered sector ETF, a cleaner trend gauge than SOXS itself, whose
3x daily reset amplifies noise. SOXS tracks the ICE Semiconductor index while
SOXX tracks a similar but not identical basket, so a small basis mismatch is
expected and accepted.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.SOXS`, long only (inverse ETF) |
| Lot | 8 shares |
| First add | Rule A at 5 falls, or Rule B at 3 falls after 10 rises (lot 1) |
| Further adds | On down-streaks of 6, 9, 12, 15 only (lots 2–5) |
| Max per group | 40 shares |
| Max per day | 3 groups, 15 buys |
| Per-buy cap | ≤ 0.5% of total account equity at the execution price (8 shares at ~$59.18); 5 buys ≈ 2.37% |
| Lot semantics | 8 shares is the upper bound; the actual qty is `min(8, 0.5% × equity / price)` |
| Entry order | Limit at ask, `RTH` 09:30–16:00, `EXTENDED` otherwise |
| Exit | All shares when price is 1% below the group's average entry. No trend-break exit: an opposite bucket no longer closes the group |
| Exit order | Limit at bid, same session mapping |
| Time stop | Last entry 19:40 ET; flat 19:50 ET; no overnight holds |

## Daily lifecycle

1. Before 04:00 ET: idle. At 04:00 the premarket period begins and 60-second
   bucketing starts.
2. Group 1, 2, 3: each starts on a fresh A or B trigger. Adds happen only on
   down-streaks of 6, 9, 12, and 15. A rise does not close the group; it stays
   open until price is 1% below the group's average entry, or until the 19:50 ET
   flatten.
3. After a group closes, the next trigger can open the next group, up to 3 per
   day.
4. 19:40 ET: entries stop. 19:50 ET: flatten. 20:00 ET: script stops.

## Risk envelope

- 5% max notional per position (40 shares is the hard group cap).
- Max 10 concurrent positions account-wide, shared with the other trend
  runners. Each position can reach 2.5% of equity (a full 5-buy group),
  and account-wide gross exposure is capped at 38% (webinar target band 35–38% under the 40% ceiling; current lots deploy ≤ 25%), checked before every buy.
- -2% daily equity loss: flatten and halt for the day.
- Drawdown ladders: -20% pause, -40% liquidate (`risk_guard.py`); BearishSOXS
  reads the latch and never resets it.
- Limit orders only outside RTH; no overnight exposure.

## Known limitations

- The stop is a limit sell at the bid: in a fast move it can fill below −1%.
- There is no reversal exit, so a group that turns against the position bleeds
  to −1% before it closes. With five lots on, that is the whole group's loss.
- SOXX prints are thinner than SPY prints; quiet stretches can widen buckets or
  create a >90 s gap, which resets the streaks rather than inventing a trend.
- SOXS is 3x levered with a daily reset: it decays in choppy markets and is not
  a hedge for overnight exposure, which is why the position is flattened daily.
- The entry is signalled on SOXX but executed on SOXS; a fast SOXX move can
  leave the SOXS limit unfilled, in which case the group simply has fewer lots.
- No short side beyond the inverse ETF and no hedge.

## Change log

- v1.7 (2026-11-18): the stop is now the only exit — 1% below average entry (`STOP_LOSS_PCT=0.01`), replacing the 3% hard stop, and both trend-break exits (1 opposite bucket, 3 non-directional buckets) are removed. Adds are unchanged at 6/9/12/15.
- v1.6 (2026-11-18): 60-second buckets — `BUCKET_MS=60000`, deadband 0.10 (10 SOXX cents), gap reset 90 s, poll 15 s. Rule counts unchanged: A spans 5 minutes, B 10 minutes plus 3.
- v1.5 (2026-11-18): Rule A and Rule B require strict adjacency — any flat or intervening bucket restarts the count.
- v1.4 (2026-11-17): added a position-level hard stop at −3% vs average entry, checked on every bucket before the signal exits, and raised the gross-exposure ceiling to 38% (target band 35–38% under the webinar's 40% limit). Lots unchanged, so deployment stays ≤ 25%. Runner `STOP_LOSS_PCT=0.03`, `MAX_GROSS_PCT=0.38`.
- v1.3 (2026-11-17): 10-second buckets are classified with a 0.03 deadband (3 SOXX ticks) instead of the sign of the change, so 1–2-cent print noise is flat. Non-down exit widened from 2 to 3 buckets to match. Runners log every bucket (`ts`, `price`, `delta`, `class`) for tuning. `MIN_MOVE=0.03`, `NONDIR_EXIT=3`.
- v1.2 (2026-11-17): concurrency raised from 2 to 10 positions, each up to
  2.5% of equity; account-wide gross exposure capped at 38% (webinar target band 35–38% under the 40% ceiling; current lots deploy ≤ 25%). Runner
  `MAX_CONCURRENT=10`, `MAX_GROSS_PCT=0.25`.
- v1.1 (2026-11-17): per-buy notional capped at 0.5% of total equity; the 8-share lot
  is now an upper bound, so five buys stay ≤ 2.5% of equity. Runner `MAX_BUY_PCT=0.005`.

- v1.0 (2026-11-17): initial rules — SOXX 10 s buckets, Rule A 5 falls and Rule B
  10 rises then 3 falls, 8-share SOXS lots, 5 lots x 3 groups, 1-rise /
  2-non-down exit, 19:50 ET flatten.

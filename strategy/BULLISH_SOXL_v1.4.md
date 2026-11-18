# Strategy v1.7 — BullishSOXL Momentum Scalp

Version: 1.7 (2026-11-18) — 1% stop is the only exit; the trend-break exits are removed — supersedes [BULLISH_SOXL_v1.3.md](BULLISH_SOXL_v1.3.md)
Owner: davidpoon · Account: 5829806 · Script: [bullishsoxl.py](../bullishsoxl.py) · Agent: [agents/06_bullishsoxl.md](../agents/06_bullishsoxl.md)

## Intent

Capture short up-moves in SOXL (3x semiconductor bull) while the semiconductor
sector is rising, using SOXX 60-second trend confirmation instead of SOXL's own
noisy ticks. Same rule set as [Bullish](BULLISH_v1.2.md), different signal
instrument. Long-only, one symbol, flat by 19:50 ET.

## Signal

SOXX trades are bucketed into 60-second windows.

- **Rule A**: 5 consecutive rising bucket closes — any flat or falling bucket
  restarts the count.
- **Rule B**: 10+ consecutive falling bucket closes **immediately followed by**
  3 consecutive rising bucket closes — nothing in between (no flat, no rise).
  Any other bucket resets the 10-fall run to zero.
- **Setup label**: an entry is labelled `B` when the 10-fall precursor is
  present, `A` otherwise. The label is written into the order text.
- **Deadband**: a bucket only counts when its close moves at least 0.10
  (10 SOXX cents) from the previous close. Smaller changes and repeat
  prints are **flat**; flat ends both streaks and feeds the exit counter.
- **Data gap**: a gap above 90 s resets all streaks so thin pre/post prints
  cannot manufacture a trend.

SOXX is the unlevered sector ETF, so it is a cleaner trend gauge than SOXL
itself, whose 3x daily reset amplifies noise. SOXL tracks the ICE Semiconductor
index while SOXX tracks a similar but not identical basket, so a small basis
mismatch is expected and accepted.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.SOXL`, long only |
| Lot | 10 shares |
| First add | Rule A at 5 rises, or Rule B at 3 rises after 10 falls (lot 1) |
| Further adds | On up-streaks of 6, 9, 12, 15 only (lots 2–5) |
| Max per group | 50 shares |
| Max per day | 3 groups, 15 buys |
| Per-buy cap | ≤ 0.5% of total account equity at the execution price (10 shares at ~$48.76); 5 buys ≈ 2.44% |
| Lot semantics | 10 shares is the upper bound; the actual qty is `min(10, 0.5% × equity / price)` |
| Entry order | Limit at ask, `RTH` 09:30–16:00, `EXTENDED` otherwise |
| Exit | All shares when price is 1% below the group's average entry. No trend-break exit: an opposite bucket no longer closes the group |
| Exit order | Limit at bid, same session mapping |
| Time stop | Last entry 19:40 ET; flat 19:50 ET; no overnight holds |

## Daily lifecycle

1. Before 04:00 ET: idle. At 04:00 the premarket period begins and 60-second
   bucketing starts.
2. Group 1, 2, 3: each starts on a fresh A or B trigger. Adds happen only on
   up-streaks of 6, 9, 12, and 15. A decline does not close the group; it stays
   open until price is 1% below the group's average entry, or until the 19:50 ET
   flatten.
3. After a group closes, the next trigger can open the next group, up to 3 per
   day.
4. 19:40 ET: entries stop. 19:50 ET: flatten. 20:00 ET: script stops.

## Risk envelope

- 5% max notional per position (50 shares is the hard group cap).
- Max 10 concurrent positions account-wide, shared with the other trend
  runners. Each position can reach 2.5% of equity (a full 5-buy group),
  and account-wide gross exposure is capped at 38% (webinar target band 35–38% under the 40% ceiling; current lots deploy ≤ 25%), checked before every buy.
- -2% daily equity loss: flatten and halt for the day.
- Drawdown ladders: -20% pause, -40% liquidate (`risk_guard.py`); BullishSOXL
  reads the latch and never resets it.
- Limit orders only outside RTH; no overnight exposure.

## Known limitations

- The stop is a limit sell at the bid: in a fast move it can fill below −1%.
- There is no reversal exit, so a group that turns against the position bleeds
  to −1% before it closes. With five lots on, that is the whole group's loss.
- SOXX prints are thinner than SPY prints; quiet stretches can widen buckets or
  create a >90 s gap, which resets the streaks rather than inventing a trend.
- SOXL is 3x levered with a daily reset: intraday decay and gap risk both exceed
  the underlying, which is why the position is always flattened by 19:50 ET.
- The entry is signalled on SOXX but executed on SOXL; a fast SOXX move can
  leave the SOXL limit unfilled, in which case the group simply has fewer lots.
- No short side and no hedge.

## Change log

- v1.7 (2026-11-18): the stop is now the only exit — 1% below average entry (`STOP_LOSS_PCT=0.01`), replacing the 3% hard stop, and both trend-break exits (1 opposite bucket, 3 non-directional buckets) are removed. Adds are unchanged at 6/9/12/15.
- v1.6 (2026-11-18): 60-second buckets — `BUCKET_MS=60000`, deadband 0.10 (10 SOXX cents), gap reset 90 s, poll 15 s. Rule counts unchanged: A spans 5 minutes, B 10 minutes plus 3.
- v1.5 (2026-11-18): Rule A and Rule B require strict adjacency — any flat or intervening bucket restarts the count.
- v1.4 (2026-11-17): added a position-level hard stop at −3% vs average entry, checked on every bucket before the signal exits, and raised the gross-exposure ceiling to 38% (target band 35–38% under the webinar's 40% limit). Lots unchanged, so deployment stays ≤ 25%. Runner `STOP_LOSS_PCT=0.03`, `MAX_GROSS_PCT=0.38`.
- v1.3 (2026-11-17): 10-second buckets are classified with a 0.03 deadband (3 SOXX ticks) instead of the sign of the change, so 1–2-cent print noise is flat. Non-up exit widened from 2 to 3 buckets to match. Runners log every bucket (`ts`, `price`, `delta`, `class`) for tuning. `MIN_MOVE=0.03`, `NONUP_EXIT=3`.
- v1.2 (2026-11-17): concurrency raised from 2 to 10 positions, each up to
  2.5% of equity; account-wide gross exposure capped at 38% (webinar target band 35–38% under the 40% ceiling; current lots deploy ≤ 25%). Runner
  `MAX_CONCURRENT=10`, `MAX_GROSS_PCT=0.25`.
- v1.1 (2026-11-17): per-buy notional capped at 0.5% of total equity; the 10-share lot
  is now an upper bound, so five buys stay ≤ 2.5% of equity. Runner `MAX_BUY_PCT=0.005`.

- v1.0 (2026-11-17): initial rules — SOXX 10 s buckets, Rule A 5 rises and Rule B
  10 falls then 3 rises, 10-share SOXL lots, 5 lots x 3 groups, 1-decline /
  2-non-up exit, 19:50 ET flatten.

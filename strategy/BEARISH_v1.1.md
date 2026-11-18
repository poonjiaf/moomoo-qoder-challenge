# Strategy v1.1 — Bearish SQQQ Momentum Scalp

Version: 1.1 (2026-11-17) — supersedes [BEARISH_v1.0.md](BEARISH_v1.0.md)
Owner: davidpoon · Account: 5829806 · Script: [bearish.py](../bearish.py) · Agent: [agents/05_bearish.md](../agents/05_bearish.md)

## Intent

Capture short, repeatable down-moves in SPY through SQQQ while SPY is falling,
using 10-second SPY trend confirmation instead of SQQQ's own noisy ticks. Long
SQQQ, one symbol, flat by 19:50 ET.

## Signal

SPY trades are bucketed into 10-second windows.

- **Entry trigger**: 5 consecutive falling bucket closes (raised from 3 in v1.0).
- **Setup label B**: 10+ rising buckets before those falls. This is recorded
  context; every B already satisfies the trigger.
- **Streak break**: a flat bucket ends the down-streak.
- **Data gap**: a gap above 20 s resets all streaks so thin pre/post prints
  cannot manufacture a trend.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.SQQQ`, long only (inverse ETF) |
| Lot | 11 shares |
| First add | On the 5-fall trigger (lot 1) |
| Further adds | On down-streaks of 6, 9, 12, 15 only (lots 2–5) |
| Max per group | 55 shares |
| Max per day | 3 groups, 15 buys |
| Sizing | ~0.50% per lot; 55 shares ≈ 2.52% at $45.90; hard 5% equity cap |
| Entry order | Limit at ask, `RTH` 09:30–16:00, `EXTENDED` otherwise |
| Exit | All shares on 1 rise or 2 consecutive non-down buckets |
| Exit order | Limit at bid, same session mapping |
| Time stop | Last entry 19:40 ET; flat 19:50 ET; no overnight holds |

## Daily lifecycle

1. Before 04:00 ET: idle. At 04:00 the premarket period begins and 10-second
   bucketing starts.
2. Group 1, 2, 3: each starts on a fresh 5-fall sequence. Adds happen only on
   down-streaks of 6, 9, 12, and 15. Any rise or two non-down buckets closes the
   whole group.
3. After a group closes, the next 5-fall sequence can open the next group,
   up to 3 per day.
4. 19:40 ET: entries stop. 19:50 ET: flatten. 20:00 ET: script stops.

## Risk envelope

- 5% max notional per position (55 shares is the hard group cap).
- Max 2 concurrent positions; Bullish and Bearish use one each and normally
  cannot both be long at once.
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
- A limit at the ask/bid can miss a fast move; missed buys simply do not add,
  and the group still exits on the signal.
- SQQQ is an inverse ETF: it decays in choppy markets and is not a hedge for
  overnight exposure, which is why the position is flattened daily.
- A 5-bucket trigger enters later than v1.0's 3-bucket trigger; fewer signals,
  but each is better confirmed.

## Change log

- v1.1 (2026-11-17): Rule A raised from 3 to 5 consecutive falls; B's final leg
  follows to 5. Entry stays lot 1 at the trigger, adds at 6/9/12/15.
- v1.0 (2026-11-17): initial rules — 10 s SPY buckets, 3-fall trigger, 5 lots x
  3 groups, 1-rise / 2-non-down exit, 19:50 ET flatten.

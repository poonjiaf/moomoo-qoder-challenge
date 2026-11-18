# Strategy v1.0 — Bullish TQQQ Momentum Scalp

Version: 1.0 (2026-11-17)
Owner: davidpoon · Account: 5829806 · Script: [bullish.py](../bullish.py) · Agent: [agents/04_bullish.md](../agents/04_bullish.md)

## Intent

Capture short, repeatable up-moves in TQQQ while SPY is rising, using 10-second
SPY trend confirmation instead of TQQQ's own noisy ticks. The strategy is
long-only, one symbol, and flat by 19:50 ET.

## Signal

SPY trades are bucketed into 10-second windows.

- **Entry trigger**: 3 consecutive rising bucket closes.
- **Setup label B**: 10+ falling buckets before those rises. This is recorded
  context; every B already satisfies the trigger.
- **Streak break**: a flat bucket ends the up-streak.
- **Data gap**: a gap above 20 s resets all streaks so thin pre/post prints
  cannot manufacture a trend.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.TQQQ`, long only |
| Lot | 10 shares |
| First add | On the 3-rise trigger |
| Further adds | On up-streaks of 6, 9, 12, 15 only |
| Max per group | 50 shares |
| Max per day | 3 groups, 15 buys |
| Sizing | ~0.53% per lot; 50 shares ≈ 2.66% at $53.16; hard 5% equity cap |
| Entry order | Limit at ask, `RTH` 09:30–16:00, `EXTENDED` otherwise |
| Exit | All shares on 1 decline or 2 consecutive non-up buckets |
| Exit order | Limit at bid, same session mapping |
| Time stop | Last entry 19:40 ET; flat 19:50 ET; no overnight holds |

## Daily lifecycle

1. Before 04:00 ET: idle. At 04:00 the premarket period begins and 10-second
   bucketing starts.
2. Group 1, 2, 3: each starts on a fresh 3-rise sequence. Adds happen only on
   every third rising bucket. Any decline or two non-up buckets closes the
   whole group.
3. After a group closes, the next 3-rise sequence can open the next group,
   up to 3 per day.
4. 19:40 ET: entries stop. 19:50 ET: flatten. 20:00 ET: script stops.

## Risk envelope

- 5% max notional per position (50 shares is the hard group cap).
- Max 2 concurrent positions (Bullish uses one).
- -2% daily equity loss: flatten and halt for the day.
- Drawdown ladders: -20% pause, -40% liquidate (`risk_guard.py`); Bullish reads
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
- No short side and no hedge: the strategy is exposed to a gap-down while long.

## Change log

- v1.0 (2026-11-17): initial rules — 10 s SPY buckets, 3-rise trigger, 5 lots x
  3 groups, 1-decline / 2-non-up exit, 19:50 ET flatten.

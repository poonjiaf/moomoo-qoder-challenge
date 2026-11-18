# Backtest — trend runners under v1.20 (1% stop is the only exit)

Date: 2026-11-18 · Account: 5829806 (read-only; no orders placed) · Data: 1-minute bars, 2026-11-10 13:41 → 2026-11-17 20:00 ET (5.4 sessions, extended hours)
Code: [backtest.py](../backtest.py), data cache in `state/bars_1m/`

## What was replayed

The exact v1.20 runner rules, per symbol pair:

| Runner | Signal | Trade | Lot | Direction |
|---|---|---|---|---|
| Bullish | SPY | TQQQ | 10 | up |
| Bearish | SPY | SQQQ | 11 | down |
| BullishSOXL | SOXX | SOXL | 10 | up |
| BearishSOXS | SOXX | SOXS | 8 | down |

60-second buckets with a 0.10 deadband; Rule A = 5 consecutive directional
buckets; Rule B = 10+ opposite buckets immediately followed by 3 directional;
adds on directional streaks 6/9/12/15; 5 lots, 3 groups and 15 buys per ET day;
0.5% per-buy cap, 5% per-position cap, 10 slots, 38% gross; **1% stop below the
group's average entry as the only exit**; no entries after 19:40 ET; flatten
19:50 ET.

Fills: the bucket close at minute T is acted on at the open of T+1; a stop
touched inside a minute fills at the stop (at the open when the minute gaps
through it); the 19:50 flatten fills at the 19:50:00 price. No partial fills and
no missed limits are modelled, so entries are mildly optimistic.

## Result

Equity starts at $100,000. No slippage, no commission (paper account).

| Runner | Groups | Buys | W/L | Win % | Net $ | Avg win | Avg loss | Worst | Avg hold |
|---|---|---|---|---|---|---|---|---|---|
| Bullish | 9 | 19 | 1/8 | 11.1 | −53.30 | 17.68 | −8.87 | −24.19 | 87 min |
| Bearish | 7 | 19 | 2/5 | 28.6 | **+124.87** | 81.14 | −7.48 | −17.97 | 272 min |
| BullishSOXL | 8 | 18 | 0/8 | 0.0 | −84.55 | — | −10.57 | −23.70 | 92 min |
| BearishSOXS | 6 | 9 | 0/6 | 0.0 | −39.09 | — | −6.52 | −18.62 | 8 min |
| **Total** | **30** | **65** | **3/27** | **10.0** | **−52.07** | | | | |

−0.05% of equity. Max realised drawdown −$108.48 (all of it on 11-17).
Mean −$1.74 per group, sd $23.95, t = −0.40 — not distinguishable from zero.
At 1 cent per side: −$59.60.

## Where the money came from

| Exit | Count | Total $ | Average |
|---|---|---|---|
| 1% stop | 26 | −231.37 | −8.90 |
| 19:50 flatten | 4 | +179.30 | +44.83 |

26 of 30 groups (87%) ended at the stop, each at exactly −1.00% of its average
entry. The four groups that survived to the close carried the entire result,
and two of them (−$0.66, +$17.68) were flat trades; the two that mattered were
Bearish SQQQ holds of +$75.01 (11-13) and +$87.27 (11-16). The stop bill was
$231 and the surviving tail repaid 78% of it.

Per day: 11-10 +$8.03 · 11-11 −$27.48 · 11-12 −$36.74 · 11-13 +$49.13 ·
11-16 +$63.47 · 11-17 −$108.48.

## Sensitivity (same signals, different exits)

| Variant | Groups | W/L | Net $ |
|---|---|---|---|
| v1.20 — 1% stop only | 30 | 3/27 | −52.07 |
| 2% stop only | 26 | 5/21 | −56.17 |
| 3% stop only | 23 | 7/16 | +60.25 |
| 5% stop only | 22 | 7/15 | −217.68 |
| no stop (hold to 19:50) | 16 | 7/9 | +252.12 |
| v1.19 — 3% stop + trend exits | 32 | 12/20 | +8.95 |
| 1% stop + trend exits | 32 | 12/20 | +5.76 |

The sweep is non-monotonic (0.5% −98, 1% −52, 1.5% −145, 2% −56, 3% +60,
5% −218), which is what noise looks like at 20–30 trades per cell. What is
structural, not noise:

- A 1% stop on a 3x ETF is inside the normal minute-to-minute excursion, so the
  group almost always dies before the trend pays. Win rate falls to 10%.
- With the stop-only rule there is no profit-taking path at all, so the whole
  distribution is "−$9 repeated" plus a rare all-day winner.
- Restoring the v1.19 trend-break exits takes the same signals to roughly
  break-even with 1–4 minute holds: those exits, not the stop, were producing
  the previous result.

## Caveats

- 1-minute closes stand in for the runners' 60-second trade-print buckets. They
  agree on this tape: the bar stream fires an A-up at 15:34 ET on 11-17, and the
  live Bullish runner entered at 15:37.
- 30 groups over 5.4 sessions is a small sample; the challenge window itself
  holds only two sessions (11-16 partial, 11-17).
- Bearish produced no trigger at all on 11-17: at 60-second granularity SPY
  never ran five consecutive down minutes of 10 cents or more (longest down run
  that day was four). That is the v1.18 bucket change working as specified.
- No guardrail bound in the replay: at most 4 concurrent positions (≤ 4.4%
  gross) against the 10-slot / 38% ceiling, and the 3-groups-per-runner-per-day
  cap was reached on 11-17 only.

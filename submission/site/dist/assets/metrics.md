# Evidence summary (generated)

Window: 2026-11-17 to 2026-11-28 (ET). Account 5829806, US paper, funded at US$100,000.00.
Order record: 219 orders from 2026-11-16 to 2026-11-27; 170 filled, 47 cancelled, 2 rejected by the broker.

## Account result (broker balance)
- Start: US$100,000.00
- End: US$100,671.61 (+0.67%)
- Peak equity in the recorded series: US$101,347.32 at 2026-11-26T04:56:55+08:00 (+1.35% versus start)
- Maximum drawdown: -0.68% (peak US$101,347.32 to US$100,656.16 at 2026-11-28T01:06:25+08:00)
- Lowest equity: US$100,281.99 at 2026-11-24T02:32:18+08:00
- Equity samples exist from 2026-11-23 11:53 ET only; the earlier sessions have order-level fills but no persisted equity series.

Note on the two P&L measures: the sum of realised cash flow from fills is US$919.47, while the balance moved +671.61. The difference is not attributable from the endpoints available: option premium left without an offsetting sell (two long legs on 2026-11-25) is carried at cost in the fill sum, and the simulator exposes no fee endpoint. The balance is treated as authoritative throughout this submission.

## Per strategy (realised cash flow from fills)

| Strategy | Unit-days | Cash flow (US$) | Units left open at settlement |
| --- | --- | --- | --- |
| DropDrop | 1 | -505.00 | 1 |
| Flipflop (manual tests) | 4 | -115.00 | 0 |
| Dairy | 4 | -90.00 | 1 |
| BearishSOXS | 3 | -58.38 | 0 |
| Bearish | 7 | +6.41 | 0 |
| BullishSOXL | 5 | +15.91 | 0 |
| Bullish | 8 | +105.53 | 0 |
| Execution trader (0DTE SPY) | 3 | +200.00 | 0 |
| OTSpread | 6 | +1360.00 | 0 |

## Per ET day

| Date | Orders | Filled | Cancelled | Rejected | Realised from fills | Equity close | Day P&L |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-11-16 | 1 | 0 | 1 | 0 | +0.00 | n/a | n/a |
| 2026-11-17 | 53 | 46 | 7 | 0 | +211.27 | n/a | n/a |
| 2026-11-18 | 11 | 10 | 1 | 0 | +2.28 | n/a | n/a |
| 2026-11-19 | 11 | 10 | 1 | 0 | -3,796.21 | n/a | n/a |
| 2026-11-20 | 31 | 16 | 15 | 0 | +4,111.60 | n/a | n/a |
| 2026-11-23 | 33 | 29 | 4 | 0 | +359.66 | 100,721.46 | n/a |
| 2026-11-24 | 30 | 19 | 11 | 0 | +472.77 | 101,163.78 | +442.31 |
| 2026-11-25 | 34 | 25 | 7 | 2 | -465.07 | 100,663.32 | -500.46 |
| 2026-11-27 | 15 | 15 | 0 | 0 | +23.17 | 100,671.61 | +8.29 |

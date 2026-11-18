# Baseline Strategy — Session Trend Pullback (STP) v1.0

Status: active baseline
Version: 1.0
Effective: 2026-11-17
Account: 5829806 (US paper, US$100,000)
Universe: SPY, QQQ, TQQQ, SQQQ, SOXL, SOXS, SOXX (shares; SPX is index-only and excluded)

Rationale: the challenge starts with no positions and daily-expiry options are unavailable on the leveraged/semis ETFs (Friday-only chains), so the baseline trades liquid ETF shares intraday with a small, repeatable edge and tight risk.

## Setup

- Timeframe: 15-minute bars, daily context.
- Long-only. Inverse ETFs (SQQQ, SOXS) are bought when the underlying trend is down; no short selling in v1.
- Session: RTH preferred. Pre-market/after-hours allowed only with `--session EXTENDED` and limit orders, and only for exits or gap entries with a defined stop.

## Entry (long)

All of the following at bar close:

1. Daily trend: close > EMA50 and EMA20 > EMA50.
2. Intraday: close > session VWAP.
3. Pullback reset: RSI(14) crossed up through 40 from below within the last 2 bars.
4. Volume: current bar volume >= 1.0× 20-bar average.

Enter at the next bar with a limit at or better than the signal bar close. If not filled within 3 bars, cancel.

## Exit

- Stop: entry - 1.5 × ATR(14) (hard, no widening).
- Target: entry + 2R (R = entry - stop).
- Time stop: flat by 15:55 ET; never hold leveraged ETFs overnight in v1.
- Thesis invalidation: close back below VWAP for 2 consecutive bars → exit at market-eligible limit.

## Position sizing and risk

- Risk per trade: 0.5% of equity (~US$500).
- Notional cap: 5% of equity per position (~US$5,000).
- Max concurrent positions: 2.
- Max entries per session: 3; one per symbol.
- Daily loss stop: -2% of equity → flatten, stop for the day.
- Extended-hours orders: limit only.

## Expected activity

- 1–3 trades per session in normal conditions; zero-trade days are acceptable.
- Turnover target is deliberately low to keep the risk-adjusted return component strong.

## Metrics to review daily

Return, max drawdown, win rate, average R, exposure, slippage vs limit, guardrail breaches, trades per session.

## Sample trade test

| Date | Action | Result |
|---|---|---|
| 2026-11-16 | `US.AAPL` buy 1 @ limit 354.00, RTH (order 3223197, "qoder test order") | Submitted immediately; funds hold US$354.99 confirmed |
| 2026-11-16 | Cancel order 3223197 | Status 5 (canceled); hold released to 0; no position |

Entry path verified end-to-end. Exit path (fill then sell) is not yet tested because the account is flat and the current US window is overnight, which the sim API cannot target. Next test: during the first RTH session, buy 1 share of a low-priced ETF and sell it back, then log fill/slippage here.

## Known constraints

- Sim orders support `RTH` and `EXTENDED` only; no overnight flag.
- SPX/SPXW options are index-only and have their own sessions; not part of v1.
- Daily-expiry options exist only on SPY/QQQ (and SPX); TQQQ/SQQQ/SOXL/SOXS/SOXX are Friday-only.

## Change control

Rule changes require a version bump (`STRATEGY_v1.x.md`), an entry in [CHANGELOG.md](CHANGELOG.md), and a re-run of the sample trade test.

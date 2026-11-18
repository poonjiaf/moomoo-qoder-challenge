# Premarket run — 2026-11-17

Account: **5829806** (US paper). Strategy: PGP v1.1 (premarket variant, half size).
Scanner: `premarket.py`. Gates: live feed, today's premarket bars, spread ≤ 0.30%,
premarket volume ≥ 10k, |gap| ≤ 4%, price > premarket VWAP, daily EMA20 > EMA50.

## Schedule

| Time (SGT) | Time (ET) | Automation | Job |
|---|---|---|---|
| 17:06 | 04:06 | `f955747a-33bd-4775-b335-82a7e94e0024` | Scan gates, place at most one EXTENDED limit buy |
| 22:25 | 09:25 | `d2550d55-b25c-4175-b74e-18343ca6323e` | Cancel any unfilled remainder, record position |

Both are one-shot local automations with Auto Approval; they delete after running.

## Pre-run baseline (01:50 ET)

- Equity 100,000.00, flat, no working orders, guardrails PASS.
- All seven ETFs had 0 premarket bars for 2026-11-17 and no qualifying card.
- Prior daily closes (used for gaps): SPY 739.95, QQQ 661.75, TQQQ 53.03,
  SQQQ 45.90, SOXL 48.76, SOXS 59.18, SOXX 141.22.
- Snapshot `prev_close_price` still showed Friday's values (e.g. SPY 754.37),
  which would have faked a −1.9% gap. The scanner ignores it and uses the last
  completed daily bar.

## Drawdown guardrail (active from 2026-11-17)

- Peak-to-trough on total equity, high-water mark seeded at US$100,000 and persisted in `state/risk_state.json`.
- **-20% → PAUSE**: blocks all new entries, cancels working buy orders, latches until human reset.
- **-40% → LIQUIDATE**: cancels all working orders, sells every long position at the bid, stops trading.
- Enforcement: `python3 risk_guard.py --enforce`. `monitor.py` exits 2 and `premarket.py` returns `NO_TRADE` while latched.
- Boundary tests passed at exactly 20%/40% and just inside; latch and duplicate-sell reconciliation tested with synthetic data only.
- Note: with 5% max notional and no leverage, trading losses cannot reach 20% quickly; this is a blowup/config-drift backstop, not an expected event.

## Run log

Appended by the 17:06 and 22:25 runs.

### 22:26 SGT / 09:26 ET — pre-open risk check

Read-only window: no orders placed. `risk_guard.py --enforce --json` exit 0, `monitor.py --json` exit 0.

**Risk guard (enforce)** — level `NORMAL`, equity 99,981.77, peak 100,000.00,
drawdown **0.0182%** (pause 20%, liquidate 40%), `paused=false`, `liquidated=false`,
`actions=[]`, `pending=[]`. No cancels or liquidations issued.

**Guardrails** — `pass: true`, no breaches. Cash 99,417.04 (99.4%), gross exposure
939.08 (0.94%), day P&L −18.23.

**Order states** — 17 orders on the account, all terminal: 16 filled (status 4),
1 canceled (status 5, AAPL test order 3223197). **Zero working orders**, so no
PGP remainder existed and **no PGP cancels were made**; no PGP-tagged order appears
in today's book at all.

**Trend-agent orders observed (left untouched, all filled)** —
TQQQ: `3223455` BULLISH A, `3223465`/`3223467`/`3223671`/`3223673` BULLISH EXIT,
`3223469` QODER COVER.
SOXL: `3223654`/`3223656` BULLISHSOXL A, `3223657`/`3223658`/`3223659` BULLISHSOXL EXIT.
SQQQ: `3223444` BEARISH A, `3223466`/`3223468` BEARISH EXIT, `3223470` QODER COVER.
No BEARISHSOXS orders today. None were canceled or modified.

**Positions (broker, `sim position`)** — both are **short**, flagged for human review:

| Symbol | Qty | Cost | Last | P&L |
|---|---|---|---|---|
| TQQQ | −9 | 53.322 | 53.48 | −1.42 (−0.30%) |
| SOXL | −9 | 51.02 | 51.01 | +0.09 (+0.02%) |
| SQQQ | 0 | — | 45.51 | flat row |

Cause is duplicated exit sells in the premarket session: TQQQ bought 9 but sold 18
(`3223467`, `3223671` after `3223455`); SOXL bought 18 but sold 27 (`3223657`–`3223659`
after `3223654`/`3223656`). Same failure shape as
[2026-11-17_runner_wedge_incident.md](2026-11-17_runner_wedge_incident.md), so the v1.14
`sell_order_id` guard did not cover this path.

**Runner state** — `bullish_state.json` and `bullishsoxl_state.json` are latched
`halted: "unexpected short position"` (they reconcile at 15 s in execute mode), so the
two long runners cannot enter today. `bearish_state.json` (1 group / 1 buy used) and
`bearishsoxs_state.json` (0 used) are alive.

**Remaining plan** — PGP holds no position and no order, so no stop or 2R is live;
if a card qualifies, stop = entry − 1.5 × ATR14(daily), target = entry + 2R, half size,
flatten by 15:55 ET. Trend runners stay on their own loops and flatten TQQQ/SQQQ/SOXL/SOXS
by 19:50 ET; that flatten does **not** cover the open shorts. Liquidation authority stays
with `risk_guard.py`, which is NORMAL, so the shorts are reported, not traded.

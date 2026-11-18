# Strategy Changelog

All rule changes to the baseline are versioned files in this directory.

## v1.0 — 2026-11-17

- Initial baseline: Session Trend Pullback (STP), long-only ETF shares.
- Universe: SPY, QQQ, TQQQ, SQQQ, SOXL, SOXS, SOXX.
- Entry: daily trend + VWAP + RSI(14) 40-cross + volume confirmation.
- Risk: 0.5% per trade, 5% notional cap, 2 concurrent, 3 entries/session, -2% daily stop.
- Exit: 1.5×ATR stop, 2R target, 15:55 ET time stop.
- Sample entry tested (order 3223197); exit test pending first RTH session.

## v1.1 — 2026-11-17

- Added Premarket Gap Playbook (PGP) variant: [STRATEGY_v1.1.md](STRATEGY_v1.1.md), gated by `premarket.py`.
- Premarket gates: live feed, today-dated 1-min bars, spread ≤ 0.30%, volume ≥ 10k, |gap| ≤ 4%, above premarket VWAP, daily EMA20 > EMA50.
- Sizing halved vs v1.0: 0.25% risk (~$250), 2.5% notional (~$2,500).
- Execution: one limit order, `EXTENDED` session, 04:00–09:00 ET window, cancel remainder at 09:25 ET.
- Reason: v1.0's VWAP/RSI/volume stack cannot be evaluated at 04:00 ET; snapshot `pre_*` fields are stale until the new session prints, so gates are anchored to bars.

## Guardrails v1.13 — 2026-11-17 (webinar: "preserve capital first")

- Adopted the technical & risk guardrails slide across all four trend strategies.
- Gross ceiling: 25% → 38% (target band 35–38% under the 40% limit). Lots unchanged, so deployment still peaks near 25%; `MAX_GROSS_PCT=0.38` in all four runners and `monitor.py`.
- Position-level hard stop: −3% from average entry, checked every bucket before the signal exit; `STOP_LOSS_PCT=0.03`. Average entry comes from the account position's `cost_price`, captured after each fill and on restart adoption.
- Pre-trade filters: no security below $1.00 or below $500M market cap (card-stage rejection).
- Order discipline: ≤200 orders/day account-wide (worst case ≈126); limit only in pre/post; published windows premarket 17:00–22:30 SGT, after-hours 05:00–09:00 SGT.
- Expiration automation: no option carried into expiry-day close; v1 holds none.
- No Reset Card; drawdown latches clear only through a reviewed `risk_guard.py --reset`.
- Liquidity buffer: cash ≥ 60% of equity.
- Strategy files: BULLISH v1.6, BEARISH v1.6, BULLISH_SOXL v1.4, BEARISH_SOXS v1.4.

## Bullish v1.0 — 2026-11-17 (separate strategy family)

- Added Bullish TQQQ scalper: [BULLISH_v1.0.md](BULLISH_v1.0.md), runner `bullish.py`, agent `agents/04_bullish.md`.
- Signal: SPY 10-second bucket closes; 3 consecutive rises trigger an entry. The "10 declines then 3 rises" variant is a labelled subset, not a separate trigger.
- Sizing: 10-share lots, adds only on 3/6/9/12/15-rise streaks, max 50 shares per group, 3 groups/day (15 buys).
- Exit: 1 decline or 2 consecutive non-up buckets, whole position.
- Sessions: premarket, RTH, postmarket (limit only outside RTH); last entry 19:40 ET, hard flatten 19:50 ET, no overnight.
- Guardrails amended: daily buy cap exception (15 TQQQ only) and postmarket hold exception with the 19:50 flatten.

## Bearish v1.0 — 2026-11-17 (separate strategy family)

- Added Bearish SQQQ scalper: [BEARISH_v1.0.md](BEARISH_v1.0.md), runner `bearish.py`, agent `agents/05_bearish.md`.
- Signal: SPY 10-second bucket closes; 3 consecutive falls trigger an entry. The "10 rises then 3 falls" variant is a labelled subset, not a separate trigger.
- Sizing: 11-share lots, adds only on 3/6/9/12/15-fall streaks, max 55 shares per group, 3 groups/day (15 buys).
- Exit: 1 rise or 2 consecutive non-down buckets, whole position.
- Sessions mirror Bullish: premarket, RTH, postmarket (limit only outside RTH); last entry 19:40 ET, hard flatten 19:50 ET, no overnight.
- Guardrails amended: daily buy cap exception (15 SQQQ only) and the shared postmarket flat-by-19:50 rule.

## Bullish v1.1 — 2026-11-17

- Rule A raised from 3 to 5 consecutive SPY 10-second rises; Rule B's final leg follows to 5 rises.
- Entry: 1 lot at the 5-rise trigger; adds at rising streaks of 6, 9, 12, 15 (same 5-lot cap).
- Runner: `bullish.py` (`UP_TRIGGER=5`, `ADD_EVERY=3`); strategy file [BULLISH_v1.1.md](BULLISH_v1.1.md).
- Reason: fewer, better-confirmed entries; the exit rule is unchanged.

## Bearish v1.1 — 2026-11-17

- Rule A raised from 3 to 5 consecutive SPY 10-second falls; Rule B's final leg follows to 5 falls.
- Entry: 1 lot at the 5-fall trigger; adds at falling streaks of 6, 9, 12, 15 (same 5-lot cap).
- Runner: `bearish.py` (`TRIGGER_STREAK=5`, `ADD_EVERY=3`); strategy file [BEARISH_v1.1.md](BEARISH_v1.1.md).
- Reason: mirror of the Bullish change; the exit rule is unchanged.

## Bullish v1.2 — 2026-11-17

- Rule B is now its own entry: 10+ consecutive SPY 10-second falls followed by 3 consecutive rises, independent of Rule A's 5-rise trigger.
- Rule A unchanged at 5 rises. Adds unchanged at up-streaks of 6, 9, 12, 15 (5-lot cap).
- Runner: `bullish.py` (`UP_TRIGGER=5`, `B_TRIGGER=3`, `DOWN_PRECURSOR=10`); strategy file [BULLISH_v1.2.md](BULLISH_v1.2.md).
- Reason: a long decline carries its own confirmation, so the turn is entered at 3 rises instead of waiting for 5 and giving up part of the bounce.

## Bearish v1.2 — 2026-11-17

- Rule B is now its own entry: 10+ consecutive SPY 10-second rises followed by 3 consecutive falls, independent of Rule A's 5-fall trigger.
- Rule A unchanged at 5 falls. Adds unchanged at down-streaks of 6, 9, 12, 15 (5-lot cap).
- Runner: `bearish.py` (`TRIGGER_STREAK=5`, `B_TRIGGER=3`, `PRECURSOR_RUN=10`); strategy file [BEARISH_v1.2.md](BEARISH_v1.2.md).
- Reason: mirror of the Bullish change; the exit rule is unchanged.

## BullishSOXL v1.0 — 2026-11-17 (separate strategy family)

- Added BullishSOXL: SOXL 3x semiconductor scalper, runner `bullishsoxl.py`, agent `agents/06_bullishsoxl.md`, rules [BULLISH_SOXL_v1.0.md](BULLISH_SOXL_v1.0.md).
- Signal: SOXX 10-second buckets instead of SPY; Rule A 5 rises, Rule B 10 falls then 3 rises.
- Sizing: 10-share SOXL lots, adds at 6/9/12/15-rise streaks, max 50 shares per group, 3 groups/day (15 buys).
- Exit identical to Bullish: 1 decline or 2 consecutive non-up buckets, whole position.
- Guardrails amended: 15 SOXL buys/day exception and inclusion in the postmarket-hold / 19:50 ET flatten exception; SOXL added to the symbol-ownership list.

## BearishSOXS v1.0 — 2026-11-17 (separate strategy family)

- Added BearishSOXS: SOXS 3x semiconductor bear scalper, runner `bearishsoxs.py`, agent `agents/07_bearishsoxs.md`, rules [BEARISH_SOXS_v1.0.md](BEARISH_SOXS_v1.0.md).
- Signal: SOXX 10-second buckets instead of SPY; Rule A 5 falls, Rule B 10 rises then 3 falls.
- Sizing: 8-share SOXS lots, adds at 6/9/12/15-fall streaks, max 40 shares per group, 3 groups/day (15 buys).
- Exit identical to Bearish: 1 rise or 2 consecutive non-down buckets, whole position.
- Guardrails amended: 15 SOXS buys/day exception and inclusion in the postmarket-hold / 19:50 ET flatten exception; SOXS added to the symbol-ownership list.

## Sizing v1.0 — 2026-11-17 (account-wide, applies to all four trend agents)

- Per-buy notional is capped at **0.5% of total account equity**; a 5-buy group is therefore ≤ 2.5%.
- Share lots became upper bounds: qty = `min(lot, 0.5% × equity / price)`. At US$100k: Bullish 9 sh @ $53.16 (0.478%), Bearish 10 sh @ $45.90 (0.459%), BullishSOXL 10 sh @ $48.76 (0.488%), BearishSOXS 8 sh @ $59.18 (0.473%).
- Implementation: `MAX_BUY_PCT = 0.005` and `buy_qty()` in `bullish.py`, `bearish.py`, `bullishsoxl.py`, `bearishsoxs.py`; the 5% position cap remains as a backstop. Adopted positions count lots with a ceiling division so a 9-share lot cannot buy a sixth time.
- Versions: BULLISH_v1.3, BEARISH_v1.3, BULLISH_SOXL_v1.1, BEARISH_SOXS_v1.1. Reason: the fixed lots sat just above 0.5% at current prices (TQQQ 0.53%, SQQQ 0.50%), so the cap is now enforced from live equity instead of being assumed.

## Concurrency v1.0 — 2026-11-17 (account-wide, applies to all four trend agents)

- Concurrent-position cap raised from 2 to **10**, each allowed up to **2.5% of equity** (a full 5-buy group).
- New account-wide **gross-exposure cap of 25% of equity**, checked before every buy alongside the slot count: `MAX_CONCURRENT = 10`, `MAX_GROSS_PCT = 0.25` in `bullish.py`, `bearish.py`, `bullishsoxl.py`, `bearishsoxs.py`; `monitor.py` reports exposure against the same 25% line.
- Unchanged: 5% per-position notional cap, 0.5% per-buy cap, -2% daily stop, 19:50 ET flatten, drawdown ladders.
- Versions: BULLISH_v1.4, BEARISH_v1.4, BULLISH_SOXL_v1.2, BEARISH_SOXS_v1.2. Reason: four autonomous runners were contending for two slots, so opposite-side and cross-sector signals were being refused arbitrarily; with per-buy at 0.5% the exposure from all four at full size is 10% of equity.

## Deadband v1.0 — 2026-11-17 (account-wide, applies to all four trend agents)

- A 10-second bucket is now classified by move size, not sign: **higher** if the close is ≥ `MIN_MOVE` above the previous close, **lower** if ≥ `MIN_MOVE` below, otherwise **flat**. `MIN_MOVE = 0.02` (2 ticks) for the SPY-signalled runners, `0.03` (3 ticks) for the SOXX-signalled runners.
- Deltas are quantized to cents before the test (`round(price - prev, 2)`) so float dust cannot flip a 2-cent move to flat.
- Exit widened to match: **3** consecutive non-directional buckets (was 2) — `NONUP_EXIT = 3` / `NONDIR_EXIT = 3` — because flat buckets are now more common; a single real reversal (≥ `MIN_MOVE` against the position) still exits immediately.
- Every processed bucket is appended to `state/<runner>_events.jsonl` as `{"event": "bucket", "ts", "price", "delta", "class"}` for post-session tuning; gap resets are logged with `class: "reset"`.
- Replay of 40–48 minutes of Nov 16 postmarket prints: SPY produced one clean group either way (deadband added one legitimate add-lot); SOXX at 3 ticks produced no qualifying streak, confirming the deadband filters chop — to be re-checked against RTH data.
- Versions: BULLISH_v1.5, BEARISH_v1.5, BULLISH_SOXL_v1.3, BEARISH_SOXS_v1.3.

## v1.2 — pending

- To be written after the first full trading day, with observed slippage and fill data.

## Stop v1.20 — 2026-11-18 (owner rule: the 1% stop is the only exit)

- All four trend runners (Bullish, Bearish, BullishSOXL, BearishSOXS) now exit only on a **1% stop below the group's average entry**: `STOP_LOSS_PCT` 0.03 → 0.01. A TQQQ group entered at 51.51 closes at 50.99.
- The trend-break exits are removed: one opposite bucket of ≥ 0.10 no longer closes a group, and neither do three consecutive non-directional buckets. `NONUP_EXIT` and `NONDIR_EXIT` are deleted from the runners.
- Unchanged: Rule A/B entries, adds at up/down streaks of 6/9/12/15, 5-lot group cap, 3 groups/day, last entry 19:40 ET, flatten 19:50 ET, −2% daily loss stop, −20%/−40% drawdown latches.
- Consequence accepted: a group that reverses immediately now runs to −1% instead of closing on the first opposite bar. Per-group loss is bounded by the stop, not by the signal.
- Strategies bump to BULLISH/BEARISH v1.9 and BULLISH_SOXL/BEARISH_SOXS v1.7.

## 0DTE v1.1 — 2026-11-18 (explicit entry window)

- All four 0DTE specs bump to v1.1: [OTBEARSPY_v1.1.md](OTBEARSPY_v1.1.md), [OTBULLSPY_v1.1.md](OTBULLSPY_v1.1.md), [OTBEARQQQ_v1.1.md](OTBEARQQQ_v1.1.md), [OTBULLQQQ_v1.1.md](OTBULLQQQ_v1.1.md).
- Entry window: **13:30–14:30 ET** (02:30–03:30 SGT). Earliest entry 13:30 ET — structural, because the 12:00–13:30 reference high/low must be complete before the strike can be chosen.
- New ceiling: **no entries after 14:30 ET**, leaving at least 80 minutes before the 15:50 ET flatten. A signal that first appears later is skipped for the session; the window does not reopen.
- No change to strike selection, wing width, credit target, contract count, or the 15:50 flatten.

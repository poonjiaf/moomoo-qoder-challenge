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

## DropDrop v1.0 — 2026-11-19 (new agent)

- New spec: [DROPDROP_v1.0.md](DROPDROP_v1.0.md), runner [dropdrop.py](../dropdrop.py), agent [agents/08_dropdrop.md](../agents/08_dropdrop.md).
- Signal: SPY 0DTE ATM straddle mid sampled at 15:01, 15:06, …, 15:41 ET; ATM by put-call parity; trigger once a day when the mid has fallen over consecutive samples and the two drops after the largest one so far are each smaller than it.
- Trade: sell the ATM call and buy the call $2 higher, long leg first, short limit at `vertical mid − 0.01`, 60-second short-leg timeout with a market unwind of the long.
- Exit: stop at `fill credit + 0.60` checked every 5 s, hard flatten 15:50 ET, short leg bought back before the long is sold.
- Risk: 5 contracts (5-short pool cap), max loss ≈ US$500 at expiry, one trade per day, ≤ 8 orders/day.
- Data integrity: strikes whose legs trade below intrinsic value are skipped as broken prints; closes are accounted from confirmed order fills, not the position endpoint.
- Sessions: regular trading hours only (09:30–16:00 ET, weekdays). An outside-RTH start exits without sampling; a loop that reaches 16:00 with a position open latches `halted` and leaves the legs to the 15:50 guard.
- 15:50 handshake: `--execute` holds `state/option_close_dropdrop.lock`; `flatten_options.py` yields up to 120 s to any fresh `option_close_*.lock` (one per option agent, so Dairy can close at the same time), and DropDrop's own hard exit has a 40 s budget before it hands off.

## Dairy v1.0 — 2026-11-19 (new agent)

- New spec: [DAIRY_v1.0.md](DAIRY_v1.0.md), runner [dairy.py](../dairy.py), agent [agents/09_dairy.md](../agents/09_dairy.md).
- Reference: the SPY 0DTE forward at 09:31 ET by put-call parity (`ATM strike + call mid − put mid`), saved to `state/dairy/<date>/reference.json`; only accepted within 240 s of 09:31, otherwise the day stands down.
- Signal: at 14:59 / 15:14 / 15:29 ET (caps 0.20 / 0.33 / 0.46) compare the current forward with the reference. `|move| < 1.00` is sideways and does nothing; `move > 0` sells a call credit spread, `move < 0` sells a put credit spread, one strike wide, from the ATM outward.
- Selection: both legs two-sided and fresh, non-positive mids dropped, the highest vertical mid at or under the variant's cap wins (ties toward the ATM).
- Trade: 1 contract; BUY the long leg first, then SELL the short at `ceil_cent(long fill + credit target)`. The vertical mid is the net credit of the spread, so the short limit must recover the long's cost plus the target — selling the short at the bare mid would settle at a debit.
- Exit: no stop and no target. The short is canceled 14 minutes after the variant fired and the long sold back at market if it never filled; every spread is bought back at 15:50 ET, short leg first.
- Risk: at most 3 spreads and 3 short contracts a day from the shared 5-contract pool, ≈ US$250 of wing risk, ≤ 40 orders/day for the runner.
- State: one file per variant per day; a dry-run record never counts as traded.
- Sessions: regular trading hours only; an outside-RTH start exits without sampling, a loop that reaches 16:00 with a spread open hands the legs to the 15:50 guard.
- 15:50 handshake: `--execute` holds `state/option_close_dairy.lock` while a spread is open, so DropDrop and Dairy can close their own legs in parallel and the guard flattens only what is left.
- Armed 2026-11-19: `start_agents.sh` starts `dairy.py --execute` alongside DropDrop, so the 03:58 ET QCA launch brings both option agents up; the dashboard now shows a separate `SPY 0DTE — Dairy` row attributed from the variant state files.

## 0DTE v1.2 — 2026-11-19 (the four open-rejection spreads run concurrently)

- All four specs bump to v1.2: [OTBEARSPY_v1.2.md](OTBEARSPY_v1.2.md), [OTBULLSPY_v1.2.md](OTBULLSPY_v1.2.md), [OTBEARQQQ_v1.2.md](OTBEARQQQ_v1.2.md), [OTBULLQQQ_v1.2.md](OTBULLQQQ_v1.2.md).
- **The one-spread-per-session rule is replaced by a live pool test.** The four playbooks, DropDrop and Dairy now run concurrently; the account-wide 5-short-contract pool is read at each entry through `option_book.entry_guards()`, and a spread that does not fit is refused outright — never shrunk, never queued. Whatever fires first takes the pool.
- **Attribution replaces exclusivity.** An unclaimed option leg or an order with an unknown tag blocks every agent; a co-tenant's claimed spread does not. Each agent closes its own legs at 15:50 ET under its own `state/option_close_<owner>.lock`.
- Implementation: one runner, [otspread.py](../otspread.py), agent card [agents/10_otspread.md](../agents/10_otspread.md). Per-playbook state under `state/otspread/<date>/`, 24 orders/day, `--check` read-only, `--only <playbook>` single-playbook.
- A pass that does not enter is no longer terminal: a signal miss, a full pool or a failed quote leaves the playbook at `none` with a retry clock (30 s / 60 s / 30 s), so a spread can be taken later in the 13:30–14:30 ET window.
- The 03:58 ET launch now actually arms the option agents: a start between 03:00 and 09:30 ET waits for the bell (`waiting_for_rth`) in otspread, DropDrop and Dairy instead of exiting `outside_rth`.
- Unchanged: strike selection, wing widening to the $4,000 / 5% cap, the 0.50 credit target, 5 contracts per spread, long leg first, no stop and no target, the 13:30–14:30 ET window and the 15:50 ET flatten.

## Stop v2.1 — 2026-11-19 (3% trail, -5% daily stop)

- [BULLISH_v1.6.md](BULLISH_v1.6.md), [BEARISH_v1.6.md](BEARISH_v1.6.md), [BULLISH_SOXL_v1.4.md](BULLISH_SOXL_v1.4.md) and [BEARISH_SOXS_v1.4.md](BEARISH_SOXS_v1.4.md) bump to **v2.1**.
- Group stop: `STOP_LOSS_PCT` 0.01 → **0.03** — a group exits when price is 3% under the highest price since it opened, still ratcheting up only and still seeded from the group's average entry, so a group that never trades above entry keeps a 3%-below-entry floor. Still the only exit short of the 19:50 ET flatten.
- Daily stop: `DAILY_LOSS_PCT` 0.02 → **0.05** in the four runners and `DAILY_LOSS_LIMIT_PCT` 0.05 in `monitor.py`.
- Account drawdown latches unchanged at **-20% pause / -40% liquidate** (`risk_guard.py`).
- The option agents (DropDrop, Dairy, OTSpread) now honour the daily stop too: `option_book.day_loss_blocked()` seeds `state/option_day_start.json` from account equity on the first read of the ET day and refuses any entry once equity is 5% under that anchor, logging `daily_loss_stop`.
- Arithmetic worth noting: one max-size OTSpread position is ~US$4,180 of max loss (4.2% of equity), which the old -2% day stop could never have contained and the option agents never checked; at -5% the day stop now covers a single full-size spread before another is opened.

## Stop v2.3 — 2026-11-20 (3% trail, -15% daily stop)

- [BULLISH_v1.6.md](BULLISH_v1.6.md), [BEARISH_v1.6.md](BEARISH_v1.6.md), [BULLISH_SOXL_v1.4.md](BULLISH_SOXL_v1.4.md) and [BEARISH_SOXS_v1.4.md](BEARISH_SOXS_v1.4.md) bump to **v2.3**.
- Group stop: `STOP_LOSS_PCT` 0.05 → **0.03** — a group exits when price is 3% under the highest price since it opened, still ratcheting up only and still seeded from the group's average entry. Still the only exit short of the 19:50 ET flatten.
- Daily stop and account latches unchanged: `DAILY_LOSS_PCT` stays **0.15**, the -20% pause and -40% liquidate latches stay as they are.
- Money terms: a group is capped at 2.5% of equity, so a 3% trail risks about 0.075% of equity per stopped group — 0.3% if all four runners open and stop a group on the same day.
- `tools/test_stops.py` updated: the 3% line at 52.40 x 0.97 = 50.828, the old 5% level 49.78 now firing, entry seeding at 51.00 x 0.97 = 49.47.

## Stop v2.2 — 2026-11-20 (5% trail, -15% daily stop)

- [BULLISH_v1.6.md](BULLISH_v1.6.md), [BEARISH_v1.6.md](BEARISH_v1.6.md), [BULLISH_SOXL_v1.4.md](BULLISH_SOXL_v1.4.md) and [BEARISH_SOXS_v1.4.md](BEARISH_SOXS_v1.4.md) bump to **v2.2**.
- Group stop: `STOP_LOSS_PCT` 0.03 → **0.05** — a group exits when price is 5% under the highest price since it opened, still ratcheting up only and still seeded from the group's average entry. Still the only exit short of the 19:50 ET flatten.
- Daily stop: `DAILY_LOSS_PCT` 0.05 → **0.15** in the four runners, `monitor.py` (`DAILY_LOSS_LIMIT_PCT`) and `option_book.py` (the entry gate for DropDrop, Dairy and OTSpread).
- Account drawdown latches unchanged at **-20% pause / -40% liquidate**.
- **Why 15% and not the 20% that was asked for:** the -20% pause latch is evaluated peak-to-trough, and drawdown is always at least the day's loss, so a 20% daily stop could never be the rule that fires — the latch would trip at the same moment or earlier and hold until a human reset. With the 38% gross-exposure ceiling, a 20% equity loss in a single day would need the whole book to fall about 53%. At 15% the daily stop binds first and leaves the latch as the backstop. `tools/test_stops.py` asserts `DAILY_LOSS_PCT < PAUSE_DD` for both copies of the latch.
- Money terms: a group is capped at 2.5% of equity, so a 5% trail risks about 0.125% of equity per stopped group — 0.5% if all four runners open and stop a group on the same day.
- Arithmetic worth noting: one max-size OTSpread position is ~US$4,180 of max loss (4.2% of equity) and the three option agents together can hold at most 5 short contracts, so a full option book can still lose under a third of the daily stop; the 15% line is a regime brake, not a per-trade limit.

## DropDrop v2.0 — 2026-11-21 (SPXW index options replace SPY)

- New spec: [DROPDROP_v2.0.md](DROPDROP_v2.0.md); [DROPDROP_v1.0.md](DROPDROP_v1.0.md) is superseded and kept for history. Runner [dropdrop.py](../dropdrop.py) and agent [agents/08_dropdrop.md](../agents/08_dropdrop.md) rewritten to match.
- Instrument: **SPXW only** — PM-settled, cash-settled, 16:00 ET, today's expiry. Never `SPX` monthly (AM-settled on the opening print, guardrail 10), never `SPXO`, never SPY. Every SPY reference is gone: market data, signal, strikes and orders all come from the SPXW 0DTE chain, because SPY quotes are a different price series from the index the reference bot trades.
- Prices: $5 strike grid, $0.05 price tick. Every limit is rounded on the tick in the direction its rule states (`round_tick(nearest|up|down)`); no SPY or index-ticker price is read for any decision, including ATM selection and the stop.
- ATM and forward: the chain-implied forward is walked from a seed strike (`forward = K + call mid − put mid`, jump to the nearest strike, repeat to a fixed point), and ATM is the strike in the forward window whose paired call and put mids are closest by put-call parity. A strike whose implied forward is more than 1.00 point off the window median is a broken print and is dropped.
- Signal (rule unchanged): nine five-minute samples 15:01–15:41 ET; trigger once a day after a decline that **decelerates** — the largest drop in the consecutive run, followed by two more drops each smaller than it. A repeat of the largest drop does not qualify (`drops.index(peak)` is the first occurrence, not the last).
- Trade (non-FOMC): **SELL the ATM call, BUY the call 15 points above it, 1 contract**, long leg first because the account refuses an uncovered short. Credit target = vertical mid − 0.10, rounded nearest $0.05; short limit = `round0.05(long fill + credit target)`. No chase. Short still resting at 15:50 ET → cancel it and sell the long back at the bid. The wing widened from $2 to 15 points because SPXW's $5 grid and the reference bot's 15-point spread cannot be built at $2.
- Exit: stop checked every 5 s — when vertical mid ≥ fill credit + 6.00 (rounded **up** to $0.05), buy back the short first and then sell the long, stepping the limit $0.05 every 2 s with cancel-and-replace until filled. No take-profit. **No 15:50 hard flatten**: SPXW is cash-settled, so the position is held to the 16:00 ET settlement, and the runner records `settled` (or `settlement_pending` after 10 minutes).
- FOMC decision days (2026-12-09): buy the vertical instead — BUY the ATM call, SELL the call 40 points above, ATM leg first, limit = vertical mid + 0.10 rounded nearest $0.05, no chase, cancel at 15:50 ET if unfilled, no stop, held to settlement. Risk at most 40.00 points (US$4,000, 4% of equity) — inside the SPX 8% position ceiling.
- Risk: 1 contract, max loss (15.00 − credit) × 100 ≈ US$1,080–1,500 (1.1–1.5% of equity); the 6.00-point stop caps the usual loss at US$600 (0.6%). One trade per day, ≤ 8 orders/day. The short still draws on the shared 5-short pool through `option_book.entry_guards()`.
- Guardrail 12: new **SPXW exception** — `flatten_options.py` skips SPXW legs and orders because cash settlement makes assignment impossible, so the 15:50 flatten no longer conflicts with holding to settlement. SPY/QQQ agents are unaffected.
- State and logging: `state/dropdrop_state.json` (samples, trigger, trade, order count) and `state/dropdrop_events.jsonl`, one JSON object per line with ET and SGT timestamps — every sample (ATM strike, straddle mid, forward), every `trigger_eval`, and every order and fill — so a run is line-comparable with the reference bot's log. A dry-run record never counts as "already traded" (`block_on_recorded_trigger` releases a `mode: dry_run` record when `--execute` runs); a live record can never re-trigger the same day.
- Tests: new [tools/test_dropdrop_spx.py](../tools/test_dropdrop_spx.py) (25 cases) — tick rounding directions, the deceleration trigger and its repeat/None cases, AM-settled monthly contracts filtered out of a mixed chain payload, the parity ATS pick and broken-print rejection, the forward walk, one-trade-per-day including the dry-run release, FOMC detection, SPXW attribution in `option_book.owners()` with a settled trade claiming nothing, and the flatten guard leaving SPXW alone. [tools/test_parity.py](../tools/test_parity.py) narrows to Dairy.
- Not yet exercised live: no SPXW sample or order path could be run on 2026-11-21 (Saturday; after-hours snapshots carry no two-sided quotes and a stale `data_date`). The first real sample is Monday 2026-11-23 at 15:01 ET; nothing has been ordered.

## Feed v1.0 — 2026-11-23 (1-minute bars replace the 750-print window)

- All four trend runners (`bullish.py`, `bearish.py`, `bullishsoxl.py`,
  `bearishsoxs.py`) now build their 60-second buckets from 1-minute kline bars —
  `moomoo kline <SIGNAL> --ktype 1 --num 370 --extended-time 0|1` — using each
  bar's `close_price`. No rule changed: still 60 s buckets, deadband 0.10 on SPY
  and SOXX, Rule A 5 buckets, Rule B 10 + 3, gaps > 90 s reset the streaks.
- Reason: `recent_buckets()` used to read `moomoo ticker -n 750` and keep prints
  older than 60 s. Measured live on 2026-11-23 the SPY tape printed ~62 times a
  second, so 750 prints covered **12.195 s** and a closed bucket never entered
  the window — all four runners sat at `last_published 0` from the launch, with
  one gap-reset bucket each. The busy-tape assumption in the old spec
  ("750 prints can cover only a few seconds, which is still enough for the
  newest 1–2 buckets") was wrong by an order of magnitude.
- `--extended-time 1` before 09:30 and after 16:00 ET so pre/postmarket buckets
  come from extended bars; the feed returns at most 370 RTH bars, which covers
  the ~6 hours the 60-bucket window needs inside RTH.
- New `tools/test_buckets.py` (5 tests, green) pins the mapping: bar close →
  bucket start, the in-progress bar skipped by the loop guard, the
  `{"data": {"kline_list": …}}` wrapper handled, rows without a timestamp or a
  positive close dropped, `--extended-time 0` in RTH vs `1` premarket, and an
  empty feed returning `[]`.
- Four specs bump to v2.4 (BULLISH, BEARISH, BULLISH_SOXL, BEARISH_SOXS) and
  agents 04–07 describe the bar source.

## Stop v2.4 — 2026-11-23 (two zero points a day)

- At the owner's request all four trend runners (`bullish.py`, `bearish.py`,
  `bullishsoxl.py`, `bearishsoxs.py`) now zero their position twice:
  entries stop **15:45 ET**, the whole group is sold **15:55 ET**
  (`flatten 15:55`), entries re-arm **16:00 ET** with the postmarket session,
  then the existing 19:40 ET entry stop and **19:50 ET** hard flatten close the day.
- The 15:55 flush fires only inside its 15:55–16:00 window, so a group opened
  in the postmarket after 16:00 is never liquidated by it.
- Unchanged: the 3% trail under the group high, the -15% daily stop, 3 groups /
  15 buys per runner per day, the 10-slot cap and the 38% gross gate. A group
  closed at 15:55 still consumes one of its three groups.
- `MIDDAY_PAUSE_HHMM` / `MIDDAY_FLATTEN_HHMM` / `MIDDAY_RESUME_HHMM` and
  `entries_paused()`; [backtest.py](../backtest.py) mirrors the rule.
- `tools/test_stops.py` 20 tests (constant ordering, eight boundary minutes,
  the window closing at 16:00).
- Specs bump to v2.5; agents 04–07 updated.

## OTSpread exit path — 2026-11-24 (crossing limits, never a market order)

- On 2026-11-24 OTSpread could not close its own spread. Its exit ladder used
  `sim order place … --type market`, which the simulator rejects on options
  (`[SERVER_ERROR] backend business error`), and the fallback limit it posted
  next raised out of the exit loop — the agent died at 15:50:07 ET mid-close and
  the guard had to finish the position.
- [otspread.py](../otspread.py) now exits with **limit orders only**: the short
  is bought back at the ask, the long sold at the bid, each widened $0.05 per
  attempt over 4 attempts with a cancel-and-replace between them (this sim never
  fills a resting reprice). `sell_at_market` / `buy_at_market` are gone.
- `place()` returns `None` and logs `order_rejected` on a refusal instead of
  raising, and `close_position` catches its own errors, so a refused order can no
  longer kill the runner mid-close; a leg that will not fill ends `not_flat`.
- Before posting on a leg, the runner checks for a working order on those
  contracts from any writer and waits for it (`close_waiting_on_other_writer`),
  so it cannot collide with the 15:50 guard as an oversell.
- The close lock is armed at **15:49:40 ET**, ten seconds before the guard's
  check, so the guard yields to the runner rather than the reverse.
- No rule changed: sizing, strikes, the 13:30–14:30 ET window, the credit
  target, no stop, the 15:50 flatten and the pool gate are as before. Specs
  OTBEARSPY / OTBULLSPY / OTBEARQQQ / OTBULLQQQ keep their v1.2 version with a
  corrected Exit row.
- `tools/test_otspread.py` 35 → **39** (a leg the guard already holds is left to
  it, a refused leg leaves the agent alive and `not_flat`, a rejected order
  returns `None`, every order carries `--type limit` and a price).

## DropDrop v2.1 — 2026-11-27 (a refused short is retried, then the long is sold)

- On 2026-11-25 the ATM call long filled at 5.05 and the broker refused the short
  SELL (`[SERVER_ERROR] backend business error`). `place()` raised on the refusal,
  so the entry path never reached its unwind: the runner halted holding the long
  alone to the cash settlement, −US$505.00.
- `place()` now catches a broker refusal, logs `order_rejected` and returns
  nothing; a refused order is not an order, so it no longer counts against the
  8-orders-a-day budget either.
- New `sell_short_with_retry()` retries a **refused** short every **10 s for
  1 minute** (6 attempts). An order the broker accepts is returned at once and
  still rests to 15:50 ET as before; if the window closes with no order the long
  is sold back at the bid and the entry aborts. `halted` is written only when
  that unwind itself fails.
- The FOMC debit vertical uses the same retry.
- No trigger, strike, wing, credit target, stop, cancel time or settlement rule
  changed; still one trade a day. [DROPDROP_v2.0.md](DROPDROP_v2.0.md) bumps to
  v2.1 and [agents/08_dropdrop.md](../agents/08_dropdrop.md) to v2.1.
- `tools/test_dropdrop_spx.py` 25 → **30**.

## Half day — 2026-11-27 (flat before a 13:00 ET close, no postmarket)

- The owner's rule for the Friday after Thanksgiving: all positions zero before the
  early close, and no postmarket order of any kind, because the account has to be
  flat for result submission.
- The four trend runners carry `HALF_DAYS = {"2026-11-27"}` with
  `HALF_DAY_ENTRY_STOP_HHMM = (12, 30)` and `HALF_DAY_FLATTEN_HHMM = (12, 55)`:
  `entries_paused()` is true from 12:30 for the rest of the date — so the 16:00 ET
  postmarket re-arm never happens on a half day — `midday_flush_due()` sells the
  whole group at 12:55, and `session_flag()` switches to EXTENDED at 13:00.
- The three SPY/QQQ 0DTE agents (Dairy, OTSpread, DropDrop) and the option flatten
  guard stand down for the day: every one of their windows starts after the early
  close. SPXW/SPY/QQQ legs were none, so nothing needed closing.
- Tests: `tools/test_stops.py` 20 → 25.

## Defect closures — 2026-11-28 (the three open items, closed in code)

The submission deck listed three defects as open. They are fixed rather than carried, and the
deck and report now say closed. No entry, exit, sizing, strike or window rule changed.

- **Phantom group (all four trend runners).** A trigger opens the day's group before an order
  exists, so an entry that was refused or never filled left `in_group: true` and the group slot
  spent, and no new trigger could fire for the rest of the day. New `abandon_group()` returns at
  once if the group holds any quantity or lots (a partially filled group keeps its trail), and
  otherwise clears the group state and returns the slot. Every refusal path in the buy loop
  calls it — `daily buy cap`, `entries closed`, `no quote`, the 0.5% cap, the notional cap,
  `halted`, `entry unfilled`. A buy that errors mid-flight goes through `settle_failed_entry()`,
  which re-reads the broker: a landed fill is adopted, a still-working buy keeps the group, and
  only a flat broker abandons it.
- **Guardrail-12 backstop.** `flatten_options.wait_for_closers()` raised out of `main()` on a
  failed position read (a rate limit on 2026-11-25 at 15:50), killing the process whose job is to
  close every option leg. The read is now insulated: `safe_summary()` returns `None` and logs
  `position_read_failed`; a failed pass read is retried (`pass_read_failed`); a failed final read
  returns 1 (`final_read_failed`); `cancel_working()` and `--status` tolerate a failed order list
  (`working_read_failed`), which is live — `sim order list --market US_OPTION` returns
  `[SERVER_ERROR] backend business error`; `main()` wraps `wait_for_closers()` (`wait_error`).
- **Launch retry.** [qca/agents_launch.py](../qca/agents_launch.py) is a five-minute launchd
  watchdog (`StartInterval 300`) that starts missing agents on any tick between 03:45 and 04:30 ET,
  catches up a wholly dead stack until 09:25 ET, and is idempotent through `start_agents.sh`.
  Idle ticks write no log.
- Tests: new [tools/test_recovery.py](../tools/test_recovery.py) — **18**, total **121** across six
  suites. Not proven live: the launchd job was not loaded (trading window closed) and a 15:50
  flatten cannot run outside a session.

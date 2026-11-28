# Strategy v1.2 — OTBearQQQ

Version: 1.2 (2026-11-19) — runs concurrently with the two SPY spreads and OTBullQQQ from one runner, QQQ clone of [OTBEARSPY_v1.2.md](OTBEARSPY_v1.2.md); the 5-contract pool is checked at each entry; supersedes [OTBEARQQQ_v1.1.md](OTBEARQQQ_v1.1.md)
Owner: davidpoon · Account: 5829806 · Runner: [otspread.py](../otspread.py) · Guard: [flatten_options.py](../flatten_options.py)

## Intent

Same trade as OTBearSPY, carried on QQQ instead of SPY: express a bearish
intraday view through a 0DTE call credit spread, entered only when price has
already broken below the session open and below a measured intraday high, and
always closed before the expiry-day close. The short leg sits at a level the
market has already rejected; the long wing is sized to hold total defined risk
at a fixed dollar amount.

Nothing about the mechanics changes. What changes is the underlying: QQQ is more
concentrated (mega-cap tech) and carries a higher beta than SPY, so the same
dollar move is a smaller percentage move and the sizing table is rebuilt in QQQ
dollars against QQQ's own strike grid.

## Signal

Read at entry time, **all levels in QQQ dollars** — never SPX or NDX points
(NDX ≈ 41 × QQQ; mixing the two is the fastest way to pick the wrong strike).

- **Open reference**: the 09:30 ET open. Bearish bias requires spot **more than
  $1.00 below it**.
- **High reference**: the high of the **12:00–13:30 ET** window (01:00–02:30
  SGT). Bearish confirmation requires spot **below that high**.
- **Short strike**: the high reference rounded to the nearest whole dollar,
  which is QQQ's 0DTE strike grid, so the short leg sits at or just above the
  level the market already failed to hold.
- Both conditions must hold. If spot is above the high reference, there is no
  trade.
- **Entry window: 13:30–14:30 ET (02:30–03:30 SGT).** The 13:30 floor is
  structural: the reference window has to be complete before a strike can be
  chosen, so nothing is tradeable earlier. The 14:30 ceiling is a rule — an
  entry after it leaves less than 80 minutes before the 15:50 flatten, which is
  gamma exposure rather than premium decay. A signal that first appears after
  14:30 ET is not taken, and the window does not reopen.

The $1.00 break is the SPY rule's 10 SPX points (≈0.136% of spot) restated for
QQQ: $1.00 on a $666 underlying is 0.15%. Slightly looser in percentage terms,
and it lands exactly on one strike step.

Worked reference, 2026-11-17 (not an executed trade — the SPY spread was the
position that day): QQQ open 663.42, 12:00–13:30 high 657.43, spot at 14:00
654.07. That is $9.35 below the open and below the high, so the signal fires and
the short leg goes to **657**. At 14:00 the 657C traded 1.08 and the 665C 0.09,
a 0.99 spread; the position would have been flattened at 15:50 with QQQ at
654.27 and the spread at 0.79. QQQ closed the session at 655.67, below the short
strike.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.QQQ` 0DTE options, same-day expiry only |
| Structure | Vertical call credit spread: sell the rounded high, buy a further-OTM wing |
| Contract count | **5 per spread** — the platform's hard cap on short option contracts (`max_sell_short_qty`), account-wide; the runner refuses the entry when the shared pool has no room (see Concurrency) |
| Wing selection | 8 points by default; widened or narrowed so 5 × (width − credit) ≈ the risk target; see Sizing |
| Credit target | ≥ 0.50 per spread |
| Entry order | **Buy the long wing first, then sell the short leg.** The short is never naked, not even for one order |
| Order type | Limit, `RTH` session, account 5829806, `--market US_OPTION` |
| Entry window | **13:30–14:30 ET** (02:30–03:30 SGT); no entries after 14:30 ET |
| Exit | Closed by [otspread.py](../otspread.py) at **15:50 ET** under its own `state/option_close_otspread.lock` (armed 15:49:40 ET so the guard yields to the runner), with [flatten_options.py](../flatten_options.py) as the backstop. Every closing leg is a **crossing limit** — the sim rejects market orders on options — and a leg that already carries a working order is left to that writer |
| Carry | None. No option position survives its expiry-day close (guardrail 12) |

QQQ lists a same-day expiry every trading day, Monday to Friday. On a day with
no same-day expiry there is no trade — this strategy is 0DTE only.

## Sizing

Risk per spread = (width × 100) − (credit × 100). Total = 5 × that. Only the
8-wide row is quote-backed: it is the 657C 1.08 / 665C 0.09 pair from the worked
reference, priced at 14:00. The narrower and wider rows are estimates scaled
from the same chain — reprice the wing on the live credit at entry.

| Structure | Width | Indicative credit | Max risk × 5 | % of equity |
|---|---|---|---|---|
| 657C / 661C | 4 | ~0.83 est. | ~$1,585 | 1.6% |
| **657C / 665C** | **8** | **0.99** | **$3,505** | **3.5%** |
| 657C / 667C | 10 | ~1.04 est. | ~$4,480 | 4.5% |
| 657C / 669C | 12 | ~1.06 est. | ~$5,470 | 5.5% — breaches the cap |

The binding ceiling is **5% of equity per position**. With five short contracts
the widest spread that fits is about 11 points; an 8-point wing at roughly 1.00
of credit leaves ~$3,500 at risk, a little less than the SPY spread's $4,180.
Credit decays through the session — the same 657/665 spread marked 0.79 at
15:50 — so a late entry carries more dollar risk for the same width.

## Entry checklist

Run by `python3 otspread.py --execute`; these are the steps it performs, and what to
check by hand if a spread is ever worked manually. Every step is also a refusal point.

1. `python3 flatten_options.py --status` — confirm the 15:50 ET guard is armed
   and no stale option legs are open.
2. Confirm the expiry is today and QQQ has a $1 same-day chain.
3. Confirm both signal conditions from the Signal section with fresh QQQ bars,
   and confirm the clock is inside the 13:30–14:30 ET entry window.
4. Buy the long wing; confirm the fill.
5. Sell the short leg; confirm the fill.
6. Re-run `--status` — the position must show a matched pair (one long, one
   short, equal quantity).
7. If the short leg fails to fill, **sell the long wing back**; do not hold a
   long-only remainder.

## Concurrency with the other 0DTE agents

Since v1.2 the four open-rejection spreads run in one process,
[otspread.py](../otspread.py), beside DropDrop (the 15:01–15:41 ET straddle
decline) and Dairy (the 14:59 / 15:14 / 15:29 ET forwards fade). They no longer
exclude each other by rule:

- **The short pool is one number.** The platform caps short option contracts at
  `MAX_SHORT_CONTRACTS = 5` account-wide, over every strike, expiry and
  underlying. `option_book.entry_guards()` reads that allowance live at each
  entry, so a spread is refused outright — never partially filled — when the
  pool cannot take another 5 contracts. The first structure to fire gets the
  pool; a later one stands down for that session. Nothing is reserved in
  advance, and nothing is sized down to squeeze in.
- **Attribution, not exclusivity.** An entry is refused when the option book is
  not clean: a leg no live state file claims, or a working option order whose
  tag belongs to nobody. A co-tenant's *claimed* spread does not block — the
  guard attributes each leg to its owner — and the pool test is what decides
  whether there is room.
- **Each agent closes its own legs.** This spread is closed by `otspread.py` at
  15:50 ET while it holds `state/option_close_otspread.lock`, re-reading the
  broker position on every pass so a leg already closed elsewhere is never sold
  twice. [flatten_options.py](../flatten_options.py) waits up to 120 s for any
  fresh `option_close_*.lock`, then flattens whatever remains as the backstop.
- **Order budget.** 24 orders/day for the whole runner (three per entry plus the
  two-leg exit), inside guardrail 11's 200-order allowance.

The members are one of OTBearSPY, OTBullSPY, OTBearQQQ, OTBullQQQ, DropDrop and
Dairy — whichever signals inside their own windows and finds pool room. Within a
symbol pair the two conditions are mutually exclusive by construction, so only
one direction can fire per underlying. Across pairs the choice is SPY versus QQQ
exposure, which are roughly 0.9 correlated intraday: two spreads on the same day
is the same directional bet twice, not a diversified one, so the pool is the
only thing that should stop the second.

## Known limitations

- **Spec only.** No live entry. The credit target and wing width are unvalidated
  outside the 2026-11-17 reference above.
- **5-contract cap.** Platform-set and account-wide; `sim account funds` exposes
  no control and `sim order place` has no combo or covered flag, so the spread
  cannot be routed as one defined-risk order.
- **The wing is nearly decorative.** Near the money the spread behaves close to
  naked-short; the wing bounds the tail without cushioning drift.
- **`sim order modify` never re-triggers the fill engine.** Cancel and re-place
  instead of repricing.
- **`max_sell_qty_round_lot` reports 0 for held long options** even though
  selling them through `sim order place` works.
- **0DTE gamma.** QQQ's higher beta swings the spread's delta harder than SPY's
  in the last hour; the 15:50 flatten bounds it, not any intraday stop.
- **One entry per session.** A single conviction view, not a scalp.

## Change log

- v1.2 (2026-11-19): **concurrent with the other 0DTE agents.** The four
  open-rejection spreads now run together in [otspread.py](../otspread.py)
  beside DropDrop and Dairy. The old rule that a session is exactly one of
  the four is replaced: the 5-contract pool is read live at each entry and a
  spread is refused, not shrunk, when there is no room; co-tenant spreads
  are attributed rather than treated as a conflict; each agent closes its
  own legs at 15:50 ET under its own lock. Sizing, strikes, the 13:30–14:30
  ET window and the credit target are unchanged.
- v1.1 (2026-11-18): entry window made explicit — **13:30–14:30 ET**
  (02:30–03:30 SGT), no entries after 14:30 ET, matching the SPY pair. 13:30 is
  the structural floor; 14:30 is a new ceiling so an entry still has 80 minutes
  of decay before the 15:50 flatten. Later signals are skipped for the session.
  No other rule changed.
- v1.0 (2026-11-18): QQQ clone of OTBearSPY v1.0. Threshold restated from 10 SPX
  points to $1.00 of QQQ, strike rounding moved to QQQ's $1 grid, wing set to 8
  points, sizing table built from the 2026-11-17 14:00 quotes with the non-8-wide
  rows scaled as estimates. Spec only.

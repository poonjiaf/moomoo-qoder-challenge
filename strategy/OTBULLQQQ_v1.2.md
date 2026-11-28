# Strategy v1.2 — OTBullQQQ

Version: 1.2 (2026-11-19) — runs concurrently with the two SPY spreads and OTBearQQQ from one runner, mirror of [OTBEARQQQ_v1.2.md](OTBEARQQQ_v1.2.md); the 5-contract pool is checked at each entry; supersedes [OTBULLQQQ_v1.1.md](OTBULLQQQ_v1.1.md)
Owner: davidpoon · Account: 5829806 · Runner: [otspread.py](../otspread.py) · Guard: [flatten_options.py](../flatten_options.py)

## Intent

Mirror image of OTBearQQQ, and the QQQ clone of
[OTBULLSPY_v1.1.md](OTBULLSPY_v1.1.md). Where OTBearQQQ sells a call spread
against an intraday high the market has already rejected, OTBullQQQ sells a put
spread against an intraday **low** the market has already rejected. Same 0DTE
carry, same credit-spread mechanics, same 5-contract ceiling, same 15:50 ET
flatten — only the bias and the side of the rejected level invert.

The mirror is structural, not directional-only: it is a bullish credit spread,
not a long call debit spread. Selling premium at a level that has already held
keeps the risk/reward shape identical to OTBearQQQ.

## Signal

Read at entry time, **all levels in QQQ dollars** — never SPX or NDX points
(NDX ≈ 41 × QQQ).

- **Open reference**: the 09:30 ET open. Bullish bias requires spot **more than
  $1.00 above it**.
- **Low reference**: the low of the **12:00–13:30 ET** window. Bullish
  confirmation requires spot **above that low**.
- **Short strike**: the low reference rounded to the nearest whole dollar, so
  the short put sits at or just below the level the market already defended.
- Both conditions must hold. If spot is below the low reference, there is no
  trade — the level has not been defended.
- **Entry window: 13:30–14:30 ET (02:30–03:30 SGT).** The 13:30 floor is
  structural: the reference window has to be complete before a strike can be
  chosen, so nothing is tradeable earlier. The 14:30 ceiling is a rule — an
  entry after it leaves less than 80 minutes before the 15:50 flatten, which is
  gamma exposure rather than premium decay. A signal that first appears after
  14:30 ET is not taken, and the window does not reopen.

Everything else about the signal window is a deliberate copy of OTBearQQQ so the
two are comparable on the same tape. Changing one without the other breaks the
pairing.

No worked reference yet: on 2026-11-17 QQQ was $9 below its open by 14:00, so
the bull condition could not fire and no live example exists.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.QQQ` 0DTE options, same-day expiry only |
| Structure | Vertical put credit spread: sell the rounded low, buy a further-OTM wing (lower strike) |
| Contract count | **5 per spread** — the same platform cap on short option contracts, shared with every other 0DTE spread; the runner refuses the entry when the pool has no room (see Concurrency) |
| Wing selection | 8 points by default; widened or narrowed so 5 × (width − credit) ≈ the risk target |
| Credit target | ≥ 0.50 per spread |
| Entry order | **Buy the long wing first, then sell the short leg.** The short put is never naked |
| Order type | Limit, `RTH` session, account 5829806, `--market US_OPTION` |
| Entry window | **13:30–14:30 ET** (02:30–03:30 SGT); no entries after 14:30 ET |
| Exit | Closed by [otspread.py](../otspread.py) at **15:50 ET** under its own `state/option_close_otspread.lock` (armed 15:49:40 ET so the guard yields to the runner), with [flatten_options.py](../flatten_options.py) as the backstop. Every closing leg is a **crossing limit** — the sim rejects market orders on options — and a leg that already carries a working order is left to that writer |
| Carry | None. No option position survives its expiry-day close (guardrail 12) |

## Sizing

Risk per spread = (width × 100) − (credit × 100). Total = 5 × that. The ceiling
is **5% of equity per position**, unchanged from OTBearQQQ.

| Structure | Width | Expected max risk × 5 | % of equity |
|---|---|---|---|
| Low / low−6 | 6 | ~$2,500 | ~2.5% |
| **Low / low−8** | **8** | **~$3,500** | **~3.5%** |
| Low / low−10 | 10 | ~$4,400 | ~4.4% |
| Low / low−12 | 12 | ~$5,300 | ~5.3% — breaches the cap |

Size from the width, not from a headline quote. At the 2026-11-17 close on the
2026-11-18 contracts, spot 665.93, the 662P was bid 8.51 and the 658P offered
6.64 — a 4-point spread at 1.87 — but that is a 1DTE quote on near-the-money
puts, and the same strikes price far lower on the entry afternoon. Put skew
usually pays slightly more credit than the equivalent call spread, so the same
width carries slightly less risk on the put side.

## Entry checklist

Run by `python3 otspread.py --execute`; these are the steps it performs, and what to
check by hand if a spread is ever worked manually. Every step is also a refusal point.

1. `python3 flatten_options.py --status` — confirm the 15:50 ET guard is armed
   and no other option legs are open.
2. Confirm the expiry is today and QQQ has a $1 same-day chain.
3. Confirm both signal conditions above with fresh QQQ bars, and confirm the
   clock is inside the 13:30–14:30 ET entry window.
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

- **Not yet validated live.** Written spec; expect the credit target and window
  to move after the first real entry.
- **5-contract cap, shared with every other 0DTE spread.** Platform-set and
  account-wide. The cap is why the mirror is a credit spread: a debit spread
  would sidestep it but change the payoff shape and break comparability.
- **Same sim quirks apply.** `sim order modify` never re-triggers the fill
  engine — cancel and re-place. `max_sell_qty_round_lot` reports 0 for held long
  options even though selling them works.
- **0DTE gamma.** QQQ's higher beta swings the spread's delta hard in both
  directions in the last hour; the 15:50 flatten bounds this, not any intraday
  stop.
- **One entry per session.** A single directional view, not a scalp.
- **Put-side tail risk on a high-beta index.** QQQ drawdowns cascade faster than
  SPY's, so a defended low can break abruptly; treat the wing as tail insurance,
  not cushion.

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
  (02:30–03:30 SGT), no entries after 14:30 ET, mirroring OTBearQQQ v1.1. 13:30
  is the structural floor; 14:30 is a new ceiling so an entry still has 80
  minutes of decay before the 15:50 flatten. Later signals are skipped.
- v1.0 (2026-11-18): QQQ clone of OTBullSPY v1.0, mirroring OTBearQQQ v1.0 —
  $1.00 break from the 09:30 open, short put at the 12:00–13:30 low rounded to
  the nearest dollar, 8-point default wing. Spec only.

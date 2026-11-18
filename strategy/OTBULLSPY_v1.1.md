# Strategy v1.1 — OTBullSPY

Version: 1.1 (2026-11-18) — entry window made explicit: 13:30–14:30 ET, no entries after 14:30; mirror of [OTBEARSPY_v1.1.md](OTBEARSPY_v1.1.md); supersedes [OTBULLSPY_v1.0.md](OTBULLSPY_v1.0.md)
Owner: davidpoon · Account: 5829806 · Guard: [flatten_options.py](../flatten_options.py)

## Intent

Mirror image of OTBearSPY. Where OTBearSPY sells a call spread against an
intraday high the market has already rejected, OTBullSPY sells a put spread
against an intraday **low** the market has already rejected. Same 0DTE carry,
same credit-spread mechanics, same 5-contract ceiling, same 15:50 ET flatten —
only the bias and the side of the rejected level invert.

The mirror is structural, not directional-only: it is a bullish credit spread,
not a long call debit spread. Selling premium at a level that has already held
keeps the risk/reward shape identical to OTBearSPY, which is what makes the two
runnable side by side as a matched pair.

## Signal

Read at entry time, all levels in SPX points (SPY × 10):

- **Open reference**: the 09:30 ET open. Bullish bias requires spot **more than
  10 points above it**.
- **Low reference**: the low of the **12:00–13:30 ET** window (01:00–02:30
  SGT). Bullish confirmation requires spot **above that low**.
- **Short strike**: the low reference rounded to the nearest 10 SPX points
  (nearest whole SPY point), so the short put sits at or just below the level
  the market already defended.
- Both conditions must hold. If spot is below the low reference, there is no
  trade — the level has not been defended.
- **Entry window: 13:30–14:30 ET (02:30–03:30 SGT).** The 13:30 floor is
  structural: the reference window has to be complete before a strike can be
  chosen, so nothing is tradeable earlier. The 14:30 ceiling is a rule — an
  entry after it leaves less than 80 minutes before the 15:50 flatten, which is
  gamma exposure rather than premium decay. A signal that first appears after
  14:30 ET is not taken, and the window does not reopen.

Everything else about the signal window is a deliberate copy of OTBearSPY so the
two strategies are comparable on the same tape. Changing one without the other
breaks the pairing.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.SPY` 0DTE options, same-day expiry only |
| Structure | Vertical put credit spread: sell the rounded low, buy a further-OTM wing (lower strike) |
| Contract count | **5** — the same platform cap on short option contracts, shared with OTBearSPY |
| Wing selection | Chosen so 5 × (width − credit) ≈ the owner's dollar risk target; see Sizing |
| Credit target | ≥ 0.50 per spread |
| Entry order | **Buy the long wing first, then sell the short leg.** The short put is never naked |
| Order type | Limit, `RTH` session, account 5829806, `--market US_OPTION` |
| Entry window | **13:30–14:30 ET** (02:30–03:30 SGT); no entries after 14:30 ET |
| Exit | Flattened by [flatten_options.py](../flatten_options.py) at **15:50 ET** |
| Carry | None. No option position survives its expiry-day close (guardrail 12) |

## Sizing

Risk per spread = (width × 100) − (credit × 100). Total = 5 × that. The ceiling
is **5% of equity per position**, unchanged from OTBearSPY.

| Structure | Width | Expected max risk × 5 | % of equity |
|---|---|---|---|
| Low / low−2 | 2 pt | ~$750 | ~0.75% |
| Low / low−7 | 7 pt | ~$3,100 | ~3.1% |
| Low / low−9 | 9 pt | ~$4,050 | ~4.1% |
| Low / low−11 | 11 pt | ~$5,050 | ~5.05% — breaches the cap |

Fit the wing on the live credit at entry rather than these estimates. Put skew
usually pays slightly more credit than the equivalent call spread, so the same
width carries slightly less risk on the put side — roughly 3–5% of the dollar
figures above.

## Interaction with OTBearSPY

**The two cannot run together.** The 5-contract ceiling is a single
account-wide pool covering calls and puts alike, so whichever strategy is open
consumes the entire allowance. A session is either OTBearSPY or OTBullSPY,
never both, and not both directions split across the same expiry.

Choose by the signal, not by preference: the two conditions are mutually
exclusive by construction, because spot cannot sit more than 10 points above the
open and more than 10 points below it at the same time.

## Entry checklist

1. `python3 flatten_options.py --status` — confirm the 15:50 ET guard is armed
   and no OTBearSPY legs are still open.
2. Confirm both signal conditions above with fresh SPY bars, and confirm the
   clock is inside the 13:30–14:30 ET entry window.
3. Buy the long wing; confirm the fill.
4. Sell the short leg; confirm the fill.
5. Re-run `--status` — the position must show a matched pair (one long, one
   short, equal quantity).
6. If the short leg fails to fill, **sell the long wing back**; do not hold a
   long-only remainder.

## Known limitations

- **Not yet validated live.** This is a written spec, unlike OTBearSPY which was
  transcribed from an executed session. Expect to adjust the credit target and
  window after the first real entry.
- **5-contract cap, shared.** Platform-set and account-wide. The cap is the
  reason the mirror is a credit spread: a debit call spread would sidestep the
  short cap but change the payoff shape and break comparability.
- **Same sim quirks apply.** `sim order modify` never re-triggers the fill
  engine — cancel and re-place. `max_sell_qty_round_lot` reports 0 for held long
  options even though selling them works.
- **0DTE gamma.** The last hour swings the spread's delta hard in both
  directions; the 15:50 flatten bounds this, not any intraday stop.
- **One entry per session.** A single directional view, not a scalp. Re-entering
  after a flatten is not part of the strategy.
- **Put-side tail risk is not symmetrical in practice.** A bullish rejection
  often fails faster than a bearish one — indices grind up and cascade down — so
  the short put can go in-the-money abruptly. Treat the wing as tail insurance,
  not cushion.

## Change log

- v1.1 (2026-11-18): entry window made explicit — **13:30–14:30 ET**
  (02:30–03:30 SGT), no entries after 14:30 ET, mirroring OTBearSPY v1.1. 13:30
  is the structural floor; 14:30 is a new ceiling so an entry still has 80
  minutes of decay before the 15:50 flatten. Later signals are skipped.
- v1.0 (2026-11-18): first written spec — mirror of OTBearSPY v1.0 with the
  bias inverted, built as a put credit spread at the rejected intraday low.
  Spec only; no live entry yet.

# Strategy v1.1 — OTBullQQQ

Version: 1.1 (2026-11-18) — entry window made explicit: 13:30–14:30 ET, no entries after 14:30; mirror of [OTBEARQQQ_v1.1.md](OTBEARQQQ_v1.1.md); supersedes [OTBULLQQQ_v1.0.md](OTBULLQQQ_v1.0.md)
Owner: davidpoon · Account: 5829806 · Guard: [flatten_options.py](../flatten_options.py)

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
| Contract count | **5** — the same platform cap on short option contracts, shared with every other 0DTE spread |
| Wing selection | 8 points by default; widened or narrowed so 5 × (width − credit) ≈ the risk target |
| Credit target | ≥ 0.50 per spread |
| Entry order | **Buy the long wing first, then sell the short leg.** The short put is never naked |
| Order type | Limit, `RTH` session, account 5829806, `--market US_OPTION` |
| Entry window | **13:30–14:30 ET** (02:30–03:30 SGT); no entries after 14:30 ET |
| Exit | Flattened by [flatten_options.py](../flatten_options.py) at **15:50 ET** |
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

## Interaction with the other spreads

**Only one 0DTE spread per session.** The 5-contract ceiling is a single
account-wide pool covering calls and puts, SPY and QQQ alike, so whichever
spread is open consumes the entire allowance. A session is one of OTBearQQQ,
OTBullQQQ, OTBearSPY or OTBullSPY.

Choose by the signal, not by preference: within a symbol pair the two conditions
are mutually exclusive by construction, because spot cannot sit more than $1.00
above the open and more than $1.00 below it at the same time. Across pairs the
choice is QQQ versus SPY exposure, and they are roughly 0.9 correlated, so the
second one is a duplicate bet rather than a hedge.

## Entry checklist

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

- v1.1 (2026-11-18): entry window made explicit — **13:30–14:30 ET**
  (02:30–03:30 SGT), no entries after 14:30 ET, mirroring OTBearQQQ v1.1. 13:30
  is the structural floor; 14:30 is a new ceiling so an entry still has 80
  minutes of decay before the 15:50 flatten. Later signals are skipped.
- v1.0 (2026-11-18): QQQ clone of OTBullSPY v1.0, mirroring OTBearQQQ v1.0 —
  $1.00 break from the 09:30 open, short put at the 12:00–13:30 low rounded to
  the nearest dollar, 8-point default wing. Spec only.

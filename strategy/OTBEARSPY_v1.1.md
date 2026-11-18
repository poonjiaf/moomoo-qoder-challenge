# Strategy v1.1 — OTBearSPY

Version: 1.1 (2026-11-18) — entry window made explicit: 13:30–14:30 ET, no entries after 14:30; supersedes [OTBEARSPY_v1.0.md](OTBEARSPY_v1.0.md)
Owner: davidpoon · Account: 5829806 · Guard: [flatten_options.py](../flatten_options.py)

## Intent

Express a bearish intraday view on the S&P through a 0DTE call credit spread on
SPY, entered only when price has already broken below the session open and below
a measured intraday high, and always closed before the expiry-day close. The
short leg is placed at a level the market has already rejected; the long wing is
sized to hold total defined risk at a fixed dollar amount rather than a fixed
width.

## Signal

Read at entry time, all levels in SPX points (SPY × 10):

- **Open reference**: the 09:30 ET open. Bearish bias requires spot **more than
  10 points below it**.
- **High reference**: the high of the **12:00–13:30 ET** window (01:00–02:30
  SGT). Bearish confirmation requires spot **below that high**.
- **Short strike**: the high reference rounded to the nearest 10 SPX points
  (nearest whole SPY point), so the short leg sits at or just above the level the
  market already failed to hold.
- Both conditions must hold. If spot is above the high reference, there is no
  trade — the level has not been rejected.
- **Entry window: 13:30–14:30 ET (02:30–03:30 SGT).** The 13:30 floor is
  structural: the reference window has to be complete before a strike can be
  chosen, so nothing is tradeable earlier. The 14:30 ceiling is a rule — an
  entry after it leaves less than 80 minutes before the 15:50 flatten, which is
  gamma exposure rather than premium decay. A signal that first appears after
  14:30 ET is not taken, and the window does not reopen.

Worked reference, 2026-11-17: open 738.49 (SPX ≈ 7385), 12:00–13:30 high 734.51
(SPX ≈ 7345), spot at entry 731.88 (SPX ≈ 7319). Below open by ~66 points and
below the high by ~26, so the trade fired with the short leg at **735** — not the
736 the owner initially quoted from memory.

## Trade construction

| Item | Rule |
|---|---|
| Instrument | `US.SPY` 0DTE options, same-day expiry only |
| Structure | Vertical call credit spread: sell the rounded high, buy a further-OTM wing |
| Contract count | **5** — the platform's hard cap on short option contracts (`max_sell_short_qty`), account-wide |
| Wing selection | Chosen so 5 × (width − credit) ≈ the owner's dollar risk target; see Sizing |
| Credit target | ≥ 0.50 per spread |
| Entry order | **Buy the long wing first, then sell the short leg.** The short is never naked, not even for one order |
| Order type | Limit, `RTH` session, account 5829806, `--market US_OPTION` |
| Entry window | **13:30–14:30 ET** (02:30–03:30 SGT); no entries after 14:30 ET |
| Exit | Flattened by [flatten_options.py](../flatten_options.py) at **15:50 ET**, 10 minutes before the expiry-day close |
| Carry | None. No option position survives its expiry-day close (guardrail 12) |

## Sizing

Risk per spread = (width × 100) − (credit × 100). Total = 5 × that.

| Structure | Width | Credit | Max risk × 5 | % of equity |
|---|---|---|---|---|
| 735C / 737C | 2 pt | 0.33 | $840 | 0.84% |
| 735C / 742C | 7 pt | 0.59 | $3,205 | 3.20% |
| **735C / 744C** (used) | **9 pt** | **0.64** | **$4,180** | **4.18%** |
| 735C / 746C | 11 pt | ~0.62 | ~$5,190 | 5.19% — breaches the cap |

The binding ceiling is **5% of equity per position**. With only 5 short
contracts available, the widest spread that stays inside that ceiling is roughly
9–10 points. The owner's stated 10% / $10,000 intent is not reachable on this
account.

## Entry checklist

1. `python3 flatten_options.py --status` — confirm the 15:50 ET guard is armed
   and no stale option legs are open.
2. Confirm both signal conditions from the Signal section with fresh SPY bars,
   and confirm the clock is inside the 13:30–14:30 ET entry window.
3. Buy the long wing; confirm the fill.
4. Sell the short leg; confirm the fill.
5. Re-run `--status` — the position must show a matched pair (one long, one
   short, equal quantity).
6. If the short leg fails to fill, **sell the long wing back**; do not hold a
   long-only remainder.

## Known limitations

- **5-contract cap.** Platform-set, account-wide, and not raisable through the
  API or CLI. `sim account funds` exposes no control, stock shorts on the same
  equity allow 24 shares, and `sim order place` has no combo or covered flag, so
  the spread cannot be routed as a single defined-risk order.
- **The wing is nearly decorative.** At 1.6 delta it caps the tail but barely
  cushions drift; between the short strike and the wing the payoff is close to
  naked-short. Widening buys dollar risk capacity, not protection.
- **`sim order modify` never re-triggers the fill engine.** Repricing a resting
  option order leaves it unfilled indefinitely; cancel and re-place instead. The
  flatten guard already works this way.
- **`max_sell_qty_round_lot` reports 0 for held long options** even though
  selling them through `sim order place` works. Do not treat that field as
  evidence a close will fail.
- **0DTE gamma.** With no volatility buffer the spread's delta swings hard in
  the last hour; the 15:50 flatten is what bounds this, not any intraday stop.
- **One entry per session.** This is a single-conviction directional view, not a
  repeatable scalp; re-entering after a stop is not part of the strategy.

## Change log

- v1.1 (2026-11-18): entry window made explicit — **13:30–14:30 ET**
  (02:30–03:30 SGT), no entries after 14:30 ET. 13:30 is the structural floor
  (the 12:00–13:30 reference must close); 14:30 is a new ceiling so an entry
  still has 80 minutes of decay before the 15:50 flatten. A signal appearing
  later is skipped for the session. No other rule changed.
- v1.0 (2026-11-18): first written spec. Transcribed from the 2026-11-17 live
  entry — sell 5 × SPY 735C at 0.67, buy 5 × SPY 744C at 0.03, $320 credit,
  $4,180 max risk. Records the 5-contract platform cap, the wing-widening
  sizing method that replaced the owner's 24-lot intent, and the two sim order
  quirks found during execution.

# Strategy v1.1 — Premarket Gap Playbook (PGP)

Status: active for 2026-11-17 only, as a gated variant of [STRATEGY_v1.0.md](STRATEGY_v1.0.md).
Account: **5829806** (US paper). Instrument: ETF shares only. Long only.

## Why a separate variant

v1.0 (Session Trend Pullback) depends on session VWAP, 15-minute bars, and volume
confirmation that only exist once the regular session is running. Running it at
04:00 ET means trading without its confirmation stack. v1.1 keeps the trend
filter and risk frame, replaces the intraday confirmations with premarket ones,
and halves the size to pay for thinner books.

## Data gates (all must pass; enforced by `premarket.py`)

| Gate | Rule | Why |
|---|---|---|
| Live feed | `sec_status = NORMAL`, not suspended, snapshot `update_time` ≤ 300 s old | No trading on a dead or halted feed |
| Premarket bars | ≥ 2 bars dated today (ET) in 04:00–09:30, latest ≤ 180 s old | Snapshot `pre_*` fields carry the **previous** session until the new one prints; bars prove today's session is live |
| Spread | (ask − bid) / mid ≤ 0.30% | Thin premarket books punish marketable orders |
| Volume | Today's premarket volume ≥ 10,000 shares | Below this, the print is noise |
| Gap band | 0 < |gap| ≤ 4.0% vs prior daily close | Beyond 4% is news-driven; v1.1 does not chase |
| VWAP | Last premarket price > today's premarket VWAP | Buy strength, not a fading gap |
| Trend | Prior daily close > EMA20 > EMA50 | Same regime filter as v1.0 |

`prev_close` is the last **completed** daily bar, never the snapshot field.

## Sizing

- Risk per trade: **0.25%** of equity (~US$250) = half of v1.0.
- Notional cap: **2.5%** of equity (~US$2,500) = half of the 5% guardrail.
- Quantity = min(floor(risk / (entry − stop)), floor(cap / entry)); must be ≥ 1.
- Stop = entry − 1.5 × ATR14(daily). Target = entry + 2R.
- One order per day in the premarket window; max 2 concurrent positions overall.

## Execution

1. Entry window: 04:00–09:00 ET (17:00–22:00 SGT). No new premarket entries after 09:00 ET.
2. Limit only, `--session EXTENDED`, price = current ask from the card.
3. Never raise the limit or the quantity after the card is issued.
4. Cancel any remainder unfilled at 09:25 ET.
5. Hard stop and 2R target stand all day; flatten by 15:55 ET.
6. Invalidate on a premarket VWAP loss with rising volume — exit, do not average down.

## Universe

SPY, QQQ, TQQQ, SQQQ, SOXL, SOXS, SOXX. SPX is a cash index: no shares, not tradable here.

## Kill conditions

- Account is not 5829806.
- Scanner decision is not `EXECUTE`.
- Any gate fails, any card is missing qty/stop, or equity is outside 95–105k.
- Daily loss reaches 2% or an unexplained P&L jump exceeds 2%.

## Known limitations

- The exit leg has not been exercised end-to-end (only a canceled entry test exists).
- Premarket fills are not guaranteed; an unfilled order is a valid outcome.
- Sim API has no overnight session; `EXTENDED` covers pre- and post-market only.
- This variant is documented, not backtested. It is a controlled live-paper probe.

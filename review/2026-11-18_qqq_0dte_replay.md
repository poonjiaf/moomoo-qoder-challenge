# QQQ 0DTE replay — 2026-11-17

Replay of [OTBEARQQQ](strategy/OTBEARQQQ_v1.1.md) / [OTBULLQQQ](strategy/OTBULLQQQ_v1.1.md)
on cached 1-minute bars (`state/bars_1m`, fetched read-only from the quote
endpoint). Runner: [qqq_0dte_replay.py](qqq_0dte_replay.py), evaluating the
13:30–14:30 ET entry window the specs carry from v1.1.

## Session facts

| Item | Value |
|---|---|
| QQQ 09:30 open | 663.42 |
| 12:00–13:30 high / low | 657.43 / 650.53 |
| First bear-signal minute | 13:30, spot 656.71 |
| Bull-signal minutes (13:30–14:30) | **0** — QQQ never traded above the open |
| QQQ at 15:50 / 15:59 | 654.27 / 655.67 |

Strikes: OTBearQQQ → short 657C, wing 665C. OTBullQQQ rule strikes → 651P / 643P
(low 650.53 rounded). The literal put mirror of the call spread is 657P / 649P.

## OTBearQQQ 657C / 665C (a legal signal all afternoon)

Mid marks from the 1-minute bars; realised P&L nets 1¢ adverse per leg on entry
and again on exit (4¢ per spread = $20 at 5 lots).

| Entry | Credit | Exit 15:50 | P&L | Max loss | RoR | Worst mid (MAE) | Best mid (MFE) |
|---|---|---|---|---|---|---|---|
| **13:30** | 2.13 | 0.79 | **+$650** | $2,935 | 22.1% | 2.13 ($0) | 0.40 (+$865) |
| 13:45 | 1.17 | 0.79 | +$170 | $3,415 | 5.0% | 1.64 (−$235) | 0.40 (+$385) |
| **14:00** (spec reference) | 0.99 | 0.79 | **+$80** | $3,505 | 2.3% | 1.64 (−$325) | 0.40 (+$295) |
| 14:15 | 1.64 | 0.79 | +$405 | $3,180 | 12.7% | 1.64 ($0) | 0.40 (+$620) |
| 14:30 (window ceiling) | 1.02 | 0.79 | +$95 | $3,490 | 2.7% | 1.13 (−$55) | 0.40 (+$310) |
| 15:00 — outside the window | 0.57 | 0.79 | −$130 | $3,715 | — | 1.13 (−$280) | 0.40 (+$85) |

Every eligible entry minute in the **13:30–14:30 window: n = 61, 61 winners**,
median +$130, best +$650, worst +$35. The ceiling is what removes the losses:
entries after 14:30 are the only ones that ended in the red on this tape.

Two things drive the spread of outcomes:

1. **Entry timing dominates.** At 13:30 the short call is still near the money
   (spot 656.71 vs strike 657), so the credit is 2.13 and max loss only $2,935.
   By 14:00 QQQ is 2.9 points lower, the same spread pays 0.99, and max loss
   rises to $3,505 for a smaller edge.
2. **The 14:15 bounce is real.** QQQ ran 654.07 → 655.96 between 14:00 and 14:15
   and the 657C went 1.08 → 1.80, so a late-after-bounce entry collected 1.64.
   It still finished green, but at a materially worse risk/reward than 13:30.

Exit credit 0.79 = 657C 0.83 − 665C 0.04, the 15:50 flatten mark. Holding to
expiry is not modelled: option prints after 15:50 are thin and diverge from the
ETF by more than a point, so they cannot be trusted to price an expiry hold.

## Put side (counterfactual — the bull signal never fired)

| Structure | Entry | Credit | Exit 15:50 | P&L | Worst mid |
|---|---|---|---|---|---|
| 651P / 643P (rule strikes) | 13:30 | 0.64 | 0.66 | −$30 | 1.86 (−$610) |
| 651P / 643P (rule strikes) | 14:00 | 1.01 | 0.66 | +$155 | 1.86 (−$425) |
| 651P / 643P (rule strikes) | 15:00 (outside window) | 1.53 | 0.66 | +$415 | 1.86 (−$165) |
| 657P / 649P (literal mirror) | 13:30 | 2.24 | 3.36 | −$580 | 4.88 (−$1,320) |
| 657P / 649P (literal mirror) | 14:00 | 3.34 | 3.36 | −$30 | 4.88 (−$770) |
| 657P / 649P (literal mirror) | 15:00 (outside window) | 4.36 | 3.36 | +$480 | 4.88 (−$260) |

The literal mirror is **not a valid trade**: a 657 put sold with QQQ at 654.07 is
2.93 in the money, which OTBullQQQ's construction never does — it sells puts
*below* spot, at the defended low. It is shown only because it was asked for. It
also shows the size of the mistake: the 13:30 version drew down $1,320 before
finishing −$580, because QQQ fell to 652.18 at 15:00 before bouncing.

The rule-consistent 651P/643P pair just decays with theta: it would have made
+$155 from 14:00 purely because QQQ closed 2.9 points above the short strike.

## Verdict

The QQQ clone behaves like the SPY original, on a friendlier tape:

- The bear spread was legal for the entire 13:30–14:30 window and profitable at
  all 61 entry minutes; the rule's own first eligible minute (13:30) was also
  the best (+$650, 22% of max risk).
- Same-day SPY 735C/744C, entered 13:49–14:02 and flattened 15:50, made about
  +$255 on $4,180 of risk; QQQ at the same clock time made +$80 on $3,505 —
  smaller in dollars, similar in shape. The difference is entry timing, not
  underlying: QQQ's best entry was 30 minutes earlier.
- The put side was never in play; nothing here validates OTBullQQQ.

## Caveats

- One session, one symbol, one direction. Not evidence of edge.
- Marks are 1-minute bar closes, not bid/ask. The 665C and 643P wings are cheap
  and wide (a few cents), so real fills could cost 3–5¢ more per spread — about
  $50–$100 on 5 lots.
- 5 lots throughout, no adds, no scaling; the strategy has one entry and one
  exit.
- Post-15:50 option prints excluded (see above).

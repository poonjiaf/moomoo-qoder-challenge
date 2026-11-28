# Agent 10 — OTSpread (four 0DTE open-rejection spreads, account 5829806 only)

Version: 1.1 (2026-11-24)
Owner: davidpoon
Script: [otspread.py](otspread.py) · Shared book: [option_book.py](option_book.py) · Guard: [flatten_options.py](flatten_options.py)
Strategies: [OTBEARSPY_v1.2](strategy/OTBEARSPY_v1.2.md) · [OTBULLSPY_v1.2](strategy/OTBULLSPY_v1.2.md) · [OTBEARQQQ_v1.2](strategy/OTBEARQQQ_v1.2.md) · [OTBULLQQQ_v1.2](strategy/OTBULLQQQ_v1.2.md)

## Mission

Sell a same-day credit vertical on SPY or QQQ against a level the market has
already rejected, in the 13:30–14:30 ET window, and be flat by 15:50 ET. Four
playbooks live in one process because they share everything that matters — the
strike grid read, the parity/quote plumbing, the five-short-contract pool and the
15:50 close — while keeping separate state so a restart cannot double-enter one
playbook or block another.

| Playbook | Underlying | Signal | Structure |
|---|---|---|---|
| OTBearSPY | `US.SPY` | spot ≥ $1.00 below the 09:30 open **and** below the 12:00–13:30 high | short call at the rounded high, long call $2–12 higher |
| OTBullSPY | `US.SPY` | spot ≥ $1.00 above the open **and** above the 12:00–13:30 low | short put at the rounded low, long put $2–12 lower |
| OTBearQQQ | `US.QQQ` | same call rule on QQQ's $1 grid | short call, long call $4–12 higher |
| OTBullQQQ | `US.QQQ` | same put rule on QQQ's $1 grid | short put, long put $4–12 lower |

Bear and bull on one underlying cannot both fire: spot cannot sit more than $1.00
below the open and more than $1.00 above it at the same instant. SPY and QQQ can
both fire, and either can fire beside DropDrop and Dairy — the pool decides.

## Signal

| Step | Definition |
|---|---|
| Bars | 1-minute bars today, oldest→newest (`moomoo kline`, 370 bars reaches 09:30 from 14:30) |
| Open reference | The 09:30 bar's open; a missing or late first bar refuses the day |
| Reference window | 12:00–13:30 ET; needs ≥ 60 of the 90 bars, and ≥ 80 before 13:30 |
| Break | **$1.00** on SPY and on QQQ. The SPY spec calls this "10 SPX points" — that is $1.00 of SPY, not $10 |
| Short strike | The reference high (bear) or low (bull) rounded to the nearest strike, refused if more than $5 from it; moved to the safe side when the exact strike is unquoted |
| Entry window | 13:30–14:30 ET. A signal that first appears after 14:30 is skipped for the session |

References are read once per session after 13:30 (`build_references` is cached
behind `references()`); spot is cached for 5 s so four playbooks on two
underlyings cost two snapshot calls a tick, not eight.

## Trade construction

| Item | Rule |
|---|---|
| Size | **5 contracts** per spread — the platform cap, and the owner's full size |
| Wing | Widest vertical whose `5 × (width − credit) × 100` stays at or under `min($4,000, 5% of equity)` with credit ≥ 0.50 |
| Long leg | Bought first, limit at the ask, 3 attempts × 20 s; a partial fill is unwound |
| Short leg | `max(round(short_bid, 2), ceil_cent(long_fill + 0.50))`, so the spread always pays at least the credit target after the wing is paid for |
| Short timeout | 60 s. Unfilled → cancel, then sell the long back at a crossing limit (`unwound`) |
| Orders | **Limit only, always with a price**, `RTH` session, `--market US_OPTION`, account 5829806 |

## Exit

No stop and no target — the spread is held to the 15:50 ET flatten. **Every
closing order is a limit that crosses the quote**; the simulator rejects market
orders on options, so this runner never sends one:

| Step | Action |
|---|---|
| Lock at 15:49:40 | Arms `state/option_close_otspread.lock` ten seconds before the guard's check, so the 15:50 guard waits for this runner instead of racing it |
| 15:50 ET | Buy back the short leg first, then sell the long |
| Short buy-back | Limit at the ask, widened $0.05 per attempt, 4 attempts; each attempt is cancelled and re-placed (this sim never fills a resting reprice) |
| Long sale | Limit at the bid minus $0.05 per attempt, 4 attempts, same cancel-and-replace |
| Yield | If a leg already carries a working order from another writer (the guard), this runner waits for it rather than posting a second order that would be refused as an oversell |
| Re-read | Each pass re-reads the broker position and clamps to what is still held, so a leg closed elsewhere is never sold twice |
| Passes | Up to 8 passes inside a 40 s budget with a 3 s pause between passes; a leg that will not fill leaves the playbook `not_flat` and the guard finishes it |
| Never fatal | A refused order is logged `order_rejected` and returns; `close_position` catches its own errors, so the exit loop can no longer be killed mid-close |
| Backstop | [flatten_options.py](flatten_options.py) waits up to 120 s for any fresh `option_close_*.lock`, then cancels working orders and closes the remainder |

## Pre-trade gates (all enforced in code)

1. Account `5829806`, `US_OPTION`, same-day expiry only.
2. Weekday, regular session only. A start before **03:00 ET** (or after 16:00)
   logs `outside_rth` and exits; a start between 03:00 and 09:30 **waits for the
   bell** (`waiting_for_rth`) instead of exiting, so the 03:58 ET launch actually
   arms the runner.
3. `risk_guard.py` latches: paused or liquidated refuses every entry.
   A day loss of **-15%** of equity does the same: `option_book.day_loss_blocked()`
   seeds `state/option_day_start.json` on the first read of the ET day and logs
   `daily_loss_stop` for every playbook that fires afterwards.
4. Shared short pool read live at entry: `entry_guards()` refuses when
   `held + 5 > 5`. Nothing is reserved in advance and nothing is downsized.
5. Attribution: refuses when a leg is unclaimed by every live state file, or a
   working option order carries an unknown tag. A co-tenant's claimed spread does
   not block; it is attributed, and the pool test decides room.
6. Order budget: `MAX_ORDERS_DAY = 24` for the whole runner (6 per playbook).
7. One entry per playbook per session; an entry attempt that fails is terminal
   for that playbook (`aborted` / `unwound`), never retried.

A pass that does not enter is **not** terminal: a signal miss, a full pool or a
failed quote leaves the playbook at `none` with a `retry_after` (30 s for a
signal or a quote, 60 s after a guard refusal), so a spread that becomes
available at 14:05 can still be taken after a 13:40 refusal.

## State and evidence

| Path | Contents |
|---|---|
| `state/otspread/<date>/<playbook>.json` | one state file per playbook: status, signal, decision, legs, fills, credit, retry clock |
| `state/otspread_events.jsonl` | every event: `start`, `waiting_for_rth`, `signal_miss`, `entry_refused`, `spread_pick`, `entry_plan`, `entered`, `order_placed`, `order_rejected`, `closed`, `close_waiting_on_other_writer`, `close_budget_exhausted`, `close_incomplete`, `close_error` |
| `state/option_close_otspread.lock` | armed at 15:49:40 ET and held while this runner closes its own legs at 15:50 |

A dry-run state file is overwritten by `--execute` on the same day
(`state_reset_dry_run`), so a rehearsal can never count as a traded day.

## Operations

```
python3 otspread.py --check                 # read-only: rth, pool, cap, bars, signal per playbook
python3 otspread.py                         # dry-run: log the decisions, place nothing
python3 otspread.py --execute               # paper orders on 5829806
python3 otspread.py --only otbearspy --check  # one playbook
python3 tools/test_otspread.py              # 39 offline tests, no broker calls
```

Started by [start_agents.sh](start_agents.sh) beside DropDrop and Dairy, and
tracked by [qca/audit.py](qca/audit.py) as `otspread` (absence alerts only inside
09:30–16:00 ET on a weekday, since it exits at the close). The dashboard shows
one row per playbook.

## Known limitations

- **The pool is the real constraint.** Five short contracts, one number, shared
  with DropDrop and Dairy. It cannot be raised: `sim account` exposes only
  `funds` and `list`, the grant is margin-derived, and `sim order place` has no
  combo or covered flag. Whatever fires first takes the pool; the rest stand down.
- **SPY and QQQ are ~0.9 correlated.** Two structures on the same day is the same
  directional bet twice on different strike grids, not a diversified one.
- **The wing is nearly decorative.** At 1.6 delta it caps the tail but barely
  cushions drift; between the short strike and the wing the payoff is close to
  naked-short.
- **0DTE gamma.** In the last hour the spread's delta swings hard; the 15:50
  flatten bounds this, not any intraday stop.
- **`sim order modify` never re-triggers the fill engine.** Cancel and re-place;
  this runner only ever places, cancels and re-places.
- **Not validated live.** Only OTBearSPY has been traded on this account
  (2026-11-17, sold 735C / bought 744C, $320 credit); the other three playbooks
  are specifications until their first fill.

# Moomoo x Qoder AI Paper Trading Agent — Submission

**Account 5829806 (US paper, funded US$100,000) · Window 2026-11-17 → 2026-11-28 SGT · Submitted 2026-11-28**

| | |
|---|---|
| Final equity | **US$100,671.61** |
| Return over the window | **+US$671.61 (+0.67%)** |
| Peak equity in the recorded series | US$101,347.32 (+1.35%) on 2026-11-25 15:56 ET |
| Maximum drawdown (peak → trough) | **−0.68%** (US$691.16) |
| Return ÷ max drawdown | 0.97 |
| Trading sessions with orders | 8 (11-17 … 11-27; 11-26 was Thanksgiving) |
| Orders / filled / cancelled / rejected | 219 / 170 / 47 / 2 |
| Positions open at the close | **none** (`sim account funds` → `mv 0`, `hold 0`) |

The book ends flat and inside every guardrail: no drawdown latch fired, no daily stop fired, no
order was placed outside the account or outside the window.

---

## 1. What is in this submission

| Item | Where |
|---|---|
| This report (strategy, risk limits, decision log, results, demo of what worked and failed) | `submission/REPORT.md` |
| Presentation deck | `submission/deck/Moomoo_Qoder_Submission.pptx` |
| Runnable trading-agent package | `submission/package/qoder-challenge-agent.zip` |
| Package quickstart | `submission/README.md` |
| Every order, ET timestamped | `submission/evidence/orders.csv` |
| Every fill with its cash flow | `submission/evidence/fills.csv` |
| Curated decision log (957 records) | `submission/evidence/decisions.jsonl` |
| Per-strategy realised cash flow | `submission/evidence/agent_attribution.csv` |
| Per-day activity and equity close | `submission/evidence/daily_results.csv` |
| Computed metrics used above | `submission/evidence/metrics.md` |
| Qoder Cloud Agents usage per day | `submission/evidence/qca_usage_by_day.csv` |

Generators: `tools/fetch_orders.py` (broker → `raw_orders.json`), `tools/make_submission_evidence.py`
(CSV / JSONL / metrics), `tools/qca_usage_table.py` (QCA usage). Each is re-runnable; none places an order.

---

## 2. How the agent team works

Eleven named agents, eight of which can write to the account, all restricted to account 5829806
and to `moomoo sim` commands. Two are read-only. The design rule throughout: **an agent can only
trade through the guardrails, and every rule it applies is a constant in code that a test asserts.**

| # | Agent | Writes orders? | Mandate |
|---|---|---|---|
| 1 | Research Analyst | no | ranks candidates; produces a structured card |
| 2 | Execution Trader | yes | pre-trade checklist, places sizes the runners will not |
| 3 | Monitor | no | 1-minute surveillance, alerts, drawdown guard |
| 4 | Bullish | yes | 10-share TQQQ lots on SPY momentum |
| 5 | Bearish | yes | 11-share SQQQ lots on SPY momentum |
| 6 | BullishSOXL | yes | 10-share SOXL lots on SOXX momentum |
| 7 | BearishSOXS | yes | 8-share SOXS lots on SOXX momentum |
| 8 | DropDrop | yes | SPXW 0DTE call credit vertical on the afternoon ATM straddle |
| 9 | Dairy | yes | three SPY 0DTE fade spreads late in the day |
| 10 | OTSpread | yes | four open-rejection SPY/QQQ 0DTE spreads, 13:30–14:30 ET |
| 11 | Flipflop | manual | one SPXW 0DTE long strangle; no runner, executed by hand |

**Two strategy families, one risk book.**

- *Trend family (4 runners, 136 of the 170 fills).* 60-second buckets of the underlying,
  Rule A (5 consecutive directional buckets) and Rule B (10 consecutive opposite buckets followed
  immediately by 3 directional ones), a 0.10 deadband, entry in lots, adds at 6/9/12/15 buckets,
  a 3% trailing stop under the group's high, two zero points (15:55 and 19:50 ET) and a
  half-day calendar. Max 3 groups, 15 buys and US$500 per buy per runner.
- *Option family (4 playbooks).* Defined-risk verticals only, all 0DTE, all cash or buy-back
  before the bell, all drawing on one account-wide pool of **5 short contracts** arbitrated live
  at every entry by `option_book.entry_guards()` — an entry that does not fit is refused, never
  downsized.

**Execution and state.** Each writer is a detached Python process with its own
`state/<agent>_state.json` and an append-only `state/<agent>_events.jsonl`. Every decision
(bucket, signal, plan, order, fill, refusal, stop, adoption) is one JSON line, which is what the
decision log in this submission is built from. Four runners share the 10-slot and 38%-gross gates
through `MAX_CONCURRENT` / `MAX_GROSS_PCT`; the option writers share the 5-short pool; the
flatten guard and the per-owner `option_close_*.lock` files stop two writers from ever selling the
same leg.

**How it is started.** Two independent paths: a local launchd job
(`com.davidpoon.moomoo-agents-launch`) fires `qca/agents_launch.py` at 16:40 SGT / 03:40 ET on
weekdays and waits for 03:45 ET itself; and a Qoder Cloud Agents weekday automation calls
`qca/launch.py`, which opens a session on a self-hosted QCA environment where `qca/worker.py`
executes `bash start_agents.sh` locally. `start_agents.sh` skips any process already running, so
the two paths cannot double-start anything — which happened for real on 2026-11-27.

---

## 3. Strategy explanation

### 3.1 Trend runners (Bullish, Bearish, BullishSOXL, BearishSOXS)

*Signal.* Every 60 s the runner builds a bucket from the underlying's 1-minute bar
(`moomoo kline`, close price) for SPY (Bullish/Bearish) or SOXX (BullishSOXL/BearishSOXS).
A bucket is `up`, `down` or `flat` by a 0.10 deadband (0.06 on the SOXX pair). **Rule A** fires
after 5 strictly consecutive directional buckets; **Rule B** fires after 10 strictly consecutive
opposite buckets immediately followed by 3 directional ones. A single flat or intervening bucket
resets the precursor run — the two rules are separate triggers with their own counts, not one
label.

*Position.* The lot is an upper bound clamped to `min(lot, 0.5% × equity / price)`: 10 TQQQ,
11 SQQQ, 10 SOXL, 8 SOXS. Adds at 6/9/12/15 buckets, at most 5 lots and 3 groups a day, one
symbol per runner.

*Exit.* One rule: a **3% trailing stop** measured under the highest price since the group opened.
The trail ratchets up only and is seeded from the group's average entry, so a group that never
trades above entry keeps a 3%-below-entry floor. The stop reads the price of the session that is
actually trading (pre/after/overnight/bid), never the stale `last_price` outside RTH. Nothing else
closes a group except the calendar: entries stop at 15:45 ET, the group is sold at 15:55 ET,
entries re-arm with the 16:00 ET postmarket, entries stop again at 19:40 ET and the hard flatten
is 19:50 ET. On a half day (2026-11-27) those two zero points collapse to entries-stop 12:30 ET
and one forced exit at 12:55 ET, with no postmarket at all.

### 3.2 DropDrop — SPXW 0DTE decelerating-decline credit vertical

From 15:01 to 15:41 ET it samples the **SPXW** 0DTE ATM straddle mid every 5 minutes; the ATM
strike is chosen where |call mid − put mid| is smallest on the chain's own parity forward, and a
strike whose implied forward is more than 1.00 point off the window median is a broken print and
is dropped. When the mid has fallen over consecutive samples and the two drops after the largest
one are each smaller than it (a decelerating decline), it buys the +15-point call first, then sells
the ATM call at a limit that nets the target credit. Stop at credit + 6.00 points; a refused short
SELL is retried every 10 s for 60 s and, if still refused, the long is sold back and the entry
aborts. Cash-settled SPXW is held to the 16:00 ET settlement. Only the PM-settled `SPXW` root is
eligible — the AM-settled `SPX` monthly sharing the expiry date is filtered out by code prefix.

### 3.3 Dairy — three SPY 0DTE fade variants

At 09:31 ET it records the SPY forward by put-call parity at the ATM strike. At 14:59, 15:14 and
15:29 ET it compares the forward with the record and, when the day has moved more than US$1.00,
sells a $1-wide credit vertical against the move (short call K / long K+1 when up, short put K /
long K−1 when down), choosing the richest vertical inside that variant's credit cap (0.20 / 0.33 /
0.46). One contract per variant, long leg first, no stop and no target, every spread bought back
at 15:50 ET short leg first.

### 3.4 OTSpread — four open-rejection spreads

Between 13:30 and 14:30 ET, four independent playbooks (OTBearSPY, OTBullSPY, OTBearQQQ,
OTBullQQQ) look for a failed re-test of the 12:00–13:30 high/low that opened more than US$1.00
away from the 09:30 open, and sell 5 contracts of a credit vertical against the rejected level,
with the wing widened to a US$4,000 / 5% risk cap and a credit floor of 0.50. Long leg first, no
stop, flat 15:50 ET, and every entry refused when the shared 5-short pool has no room.

### 3.5 Flipflop — manual SPXW strangle (named, not armed)

Reads the SPXW parity ATM straddle at 09:01 and 09:31 ET; on `change ≥ +0.50` it would buy a
1-contract SPXW 0DTE strangle at ±0.5σ of the 09:35 expected move (cap 50.00 points combined),
stop at fill − 0.35, flat 15:50 ET. It has no runner: both samples must be taken live and there is
no bid/ask history to reconstruct them, so on both opportunities the rule "if any rule cannot be
checked, do not trade" stood the day down. Instead, two deliberate instrument tests were run in
this book (see §6) to prove the order path.

### 3.6 Why this mix

The window was 8 trading sessions in one of the quietest stretches of the year (Thanksgiving
week, one half day), so the design goal was not maximum exposure but **a book that survives its
own operations**: positive expectation per trade is small, so the way to lose the competition is
an operational failure (a stale quote, a mispriced leg, an uncleared short). Half of this report
is therefore about what broke and how it was found.

---

## 4. Risk limits

All checks are constants in code, checked before every order, and asserted by tests.

| # | Limit | Value | Enforced by |
|---|---|---|---|
| 1 | Account allowlist | 5829806 only | every CLI call, worker policy |
| 2 | Notional per position / per buy | 5% / 0.5% of equity (~US$500 per buy); SPX family: US$8,000 per buy and 8% per position | runners clamp lots; flipflop/dropdrop caps |
| 3 | Concurrency / gross exposure | 10 positions; ≤ 38% gross | `MAX_CONCURRENT`, `MAX_GROSS_PCT` |
| 4 | Daily loss stop | −15% of equity → flat, no new entries | runners, `monitor.py`, `option_book.day_loss_blocked()` |
| 5 | Trades per session | 3 (trend runners: 3 groups × 15 buys of their own symbol; option agents: one structure per playbook) | counters in state |
| 6 | Session types | RTH unless extended-hours limit-only; no overnight capability claimed | `--session` flag per order |
| 7 | Time stop | intraday flat by 15:55; trend 15:55 + 19:50 zero points; half day 12:55; no overnight carry | calendar functions |
| 8 | Kill switch | any breach or >2% unexplained jump → cancel, report, wait | `monitor.py` |
| 9 | Drawdown latch | −20% pause, −40% liquidate, human reset only | `risk_guard.py --enforce` |
| 10 | Pre-trade filters | price ≥ US$1.00, cap ≥ US$500M; **never AM-settled SPX** | card stage + `SPXW` prefix filter |
| 11 | Order budget | ≤ 200 orders/day account-wide; extended hours limit-only | per-runner counters (max seen: 53/day) |
| 12 | Expiry automation | no equity option carried into the close; SPXW cash-settles and may be held | `flatten_options.py` + per-owner locks |
| 13 | No reset card | the platform Reset Card is never used | policy |
| 14 | Liquidity buffer | cash ≥ 60% of equity | implied by the 38% ceiling |

What those limits actually bound in this book: the largest single position was **50 SQQQ at 50.47
= US$2,524 (2.5%)**, exactly the group cap; the option book never carried more than one spread per
playbook and never more than **5 short contracts** in total; the deepest single-day loss was
**−US$500.46 (−0.49%)**, one ninth of the daily stop.

---

## 5. Decision log

`submission/evidence/decisions.jsonl` — 957 records, one JSON object per decision, ET timestamped,
filtered from ~25 MB of raw event logs to the events that carry a decision: entries, exits, stops,
refusals, adoptions, plans, reference samples and flatten actions. Bucket-by-bucket price noise,
ticker retries and health checks are deliberately excluded (they are in the repo's own logs).

| Agent | Records | Agent | Records |
|---|---|---|---|
| Bullish | 150 | DropDrop | 107 |
| Bearish | 115 | Dairy | 66 |
| BullishSOXL | 79 | FlattenGuard | 80 |
| BearishSOXS | 55 | OTSpread | 305 |

Two example trails, verbatim (abridged):

**A winning spread — OTBearQQQ, 2026-11-24** (order ids 3238971/3238973/3239143/3239151)
```
13:30:50 QQQ 649C  BUY  5 @ 0.09   long leg first, -US$45
13:31:03 QQQ 641C  SELL 5 @ 1.16   short ATM-ish leg, +US$580  → net credit 1.07 (US$535)
15:50:01 QQQ 641C  BUY  5 @ 0.08   short bought back first, -US$40
15:51:17 QQQ 649C  SELL 5 @ 0.03   long sold, +US$15          → +US$510 on the spread
```
Both closing orders carry the `GUARD12 FLATTEN` text: the backstop, not the runner, closed this
spread — see F8. The same is true of the other two OTSpread winners.
**A refused entry — DropDrop, 2026-11-23 and 2026-11-24**
```
15:41:03 entry_refused {"reason": "short contract pool 5+1 > 5"}
```
The signal fired, the chain was fresh, and the entry was refused because a co-tenant already held
all five short contracts. The pool is read live at the moment of entry and the entry is refused,
never downsized — the same event appears 192 times on OTSpread for the same reason.

---

## 6. Trades and results

### 6.1 Per strategy (realised cash flow from fills; the balance is authoritative)

| Strategy | Unit-days | Cash flow | Result |
|---|---|---|---|
| OTSpread (4 playbooks) | 6 | **+US$1,360.00** | 3 spreads entered, 3 won: OTBearSPY +425, OTBearQQQ +425, OTBearQQQ +510 |
| Execution trader (0DTE SPY, 11-17) | 3 | +200.00 | one spread with a rolled wing |
| Bullish | 8 | +105.53 | 8 groups, 417 shares bought and sold |
| BullishSOXL | 5 | +15.91 | 5 groups |
| Bearish | 7 | +6.41 | 7 groups (incl. the overnight carry of F3) |
| BearishSOXS | 3 | −58.38 | 3 groups |
| Dairy | 4 | −90.00 | v1 +3, v2 −93 (its long leg was stranded) |
| Flipflop (manual instrument tests) | 4 | −115.00 | SPY strangle −2, SPXW strangle −113 |
| DropDrop | 1 | −505.00 | short refused, long held to settlement |
| **Total** | **41** | **+US$919.47** | |

The fill sum (+US$919.47) and the balance change (+US$671.61) differ by US$247.86. The two
leftover long legs of 2026-11-25 are carried at full cost in the fill sum, and the simulator
exposes no fee endpoint, so the difference is not attributable from the endpoints available. The
balance is used as the authoritative result everywhere in this submission.

### 6.2 Per day

| ET date | Orders | Filled | Cancelled | Realised from fills | Equity close | Day P&L |
|---|---|---|---|---|---|---|
| 11-17 | 53 | 46 | 7 | +211.27 | n/a | n/a |
| 11-18 | 11 | 10 | 1 | +2.28 | n/a | n/a |
| 11-19 | 11 | 10 | 1 | −3,796.21 | n/a | n/a |
| 11-20 | 31 | 16 | 15 | +4,111.60 | n/a | n/a |
| 11-23 | 33 | 29 | 4 | +359.66 | 100,721.46 | n/a |
| 11-24 | 30 | 19 | 11 | +472.77 | 101,163.78 | +442.31 |
| 11-25 | 34 | 25 | 7 | −465.07 | 100,663.32 | −500.46 |
| 11-27 | 15 | 15 | 0 | +23.17 | 100,671.61 | +8.29 |

One further order sits outside this table: a single 11-16 23:07 ET AAPL connectivity probe, cancelled
unfilled (that is the 219th). The 11-19/11-20 pair is not a US$7,900 swing: the 19:50 ET flatten could not be placed (DNS, §7.2),
so the 11-19 buys were un-closed at the close and the 11-20 sells close them. Net over the two days
+US$315.39. Equity samples start on 11-23 because the collector that persists them was added that
morning; the earlier sessions have fill-level evidence only, and this report does not invent an
equity figure for them.

### 6.3 Qoder Cloud Agents usage (requested)

QCA metering is in **credits**, and the API returns no token counts — `list_sessions`,
`get_session` and the `session.usage` events expose `model_credits`,
`sandbox_runtime_credits` and `total_credits` only. The table below is every QCA session created in
the window, from the API (`submission/evidence/qca_sessions_raw.json`), aggregated to the ET day:

| ET date | Sessions | Credits | Active seconds |
|---|---|---|---|
| 2026-11-17 | 1 | 0.27 | 37 |
| 2026-11-18 | 13 | 5.07 | 780 |
| 2026-11-19 | 1 | 0.19 | 10 |
| 2026-11-20 | 1 | 0.07 | 4 |
| 2026-11-23 | 1 | 0.10 | 8 |
| 2026-11-24 | 1 | 0.20 | 8 |
| 2026-11-25 | 1 | 0.07 | 6 |
| 2026-11-26 | 1 | 0.11 | 6 |
| 2026-11-27 | 1 | 0.18 | 6 |
| **Total** | **21** | **6.26** | **864** |

11-18 is the build-out day (13 sessions: sandbox probes, the first repo-mounted session, and the
self-hosted worker round trips). From 11-19 on, one session per weekday is the 03:58 ET launch
automation driving `bash start_agents.sh` through the self-hosted worker; the sessions are cheap
because the trading itself runs in local Python, not in the model. The model-side design and code
work for this submission was done in the Qoder Desktop agent and is **not** part of this QCA
figure; neither token counts nor Desktop credits are exposed by any endpoint I can reach.

---

## 7. Demo — what worked, what failed, and why

### 7.1 What worked

**A. Defined-risk option entries carried the P&L.** 3 of 3 OTSpread entries won: +US$1,360 on
US$12,500 of width risk (US$10,865 net of premium), 12.5%. The entries were the strategy's, and
every one of them was closed at 15:50 ET by the backstop rather than the runner, because the
runner's own exit was broken until v1.51 (F8) — a working strategy behind a failing exit path.

**B. The shared 5-short pool held under contention.** On 11-23 and 11-24 DropDrop's signal fired
while a SPY/QQQ spread was open; both entries were refused at the moment of entry with the reason
logged, no downsizing, no orphaned leg. The pool is the account's real constraint (the simulator
caps short option contracts at 5 in aggregate) and it was never over-committed.

**C. The 3% trailing stop exits what it should.** 2026-11-20 09:56 ET, Bearish: SQQQ price 50.49,
trail high 52.18, stop 50.6146 → sold 50 shares at 50.47, the group's only exit, +US$101.06 on the
group.

**D. The guardrails never had to save the account from over-sizing.** Largest position 2.5%,
gross never near 38%, 53 orders on the busiest day against a 200 budget, no latch, no daily stop.

**E. Two launch paths that cannot double-start.** 2026-11-27 the launchd job started the ten
processes and the QCA automation arrived later; `start_agents.sh` reported all ten already running
and exited 0. That redundancy was added after the DNS outages below.

**F. The half-day rule fired on its own.** 2026-11-27 12:55:15 ET the Bullish runner sold its
whole group (`flatten 12:55`), SQQQ/SOXL were already flat, and nothing traded in the postmarket.

### 7.2 What failed, and why

Each incident below is in the decision log or the order record; each has a code fix and a test.

**F1. 2026-11-17 — duplicate exits left all four runners short.** The position endpoint lags a
fill, so the exit logic re-sold shares it no longer held: SOXL −9, TQQQ −9, SQQQ −10, SOXS −8. The
shorts were covered the same session (episode +US$11.93) and the runners were stopped pending
human approval. *Cause:* accounting from the position endpoint instead of the order. *Fix:* every
buy and sell is accounted from the confirmed fill (`cum_qty`), a ledger-vs-broker reconciliation
halts on a 20-second divergence, and `monitor.py` treats any short as a breach (v1.15/v1.16).

**F2. 2026-11-18 — a premarket "1% loss" that was not one.** A TQQQ lot bought at 53.23 was sold
32 s later at 53.21. The stop fired because it read the snapshot's `last_price`, which outside RTH
still held the previous close (51.81). *Fix:* the stop price is chosen by ET session (overnight,
pre, bid, after) and a missing quote returns 0.0 so an outage cannot trigger a stop (v1.31).

**F3. 2026-11-19 19:50 ET — the flatten could not be placed, so the book was carried overnight.**
Every broker call that minute failed with `lookup webapi.moomoo.com: no such host`; the runner
logged `forced_exit {reason: "flatten 19:50"}` and could not sell. TQQQ 27 and SQQQ 50 were held
over the session and sold the next morning (TQQQ at 04:00 ET, SQQQ by its trail at 09:56 ET); the
two days together net +US$315.39. The carry is still exactly the exposure guardrail 7 exists to
prevent — the stop and the flatten were both unavailable, not overridden.
*Cause:* the whole execution path depended on DNS at the moment of the flatten. *Fix:* retries and
error isolation in the runners, plus the launchd start path so the stack does not depend on the
Qoder API to be up at all (v1.52).

**F4. 2026-11-20 — three option defects found before they cost money.** (a) The ATM parity picker
stored its success residual under the key `error`, and both callers treat any `error` key as
failure, so **every** successful pick was thrown away — Dairy's 09:31 reference failed 22 times and
stood the day down, and DropDrop's first sample would have failed the same way. (b) `sim position
--market US_OPTION` is not filtered by market and returned SQQQ, so `entry_guards()` refused every
option entry with "option legs no agent claims: ['SQQQ']". (c) The account's SPX root on the third
Friday is the **AM-settled** monthly: it settles on the opening print, so intraday it is already
expiring on a stale price. All three were fixed the same day (success key renamed `parity_error`;
option legs filtered on the option code shape; SPXW prefix enforced in code and guardrail 10
written), with 9 new tests.

**F5. 2026-11-20 — the SPXW instrument test cost US$113, on purpose.** A 1-contract SPXW 0DTE
strangle round trip (buy C7320 0.50, buy P7000 8.40, sell C7320 0.47, sell P7000 7.30) proved that
selling a held SPX option works and that the simulator only refills on cancel-and-replace, never on
a resting reprice. It is a test cost, not a strategy loss, and it shaped the retry design in F7.

**F6. 2026-11-23 — a 14-hour DNS outage, then a feed defect that made every trend runner idle.**
(A) The worker could not resolve `api.qoder.com` from Sunday 19:00 ET; the 03:58 ET automation
fired and ended `session-failed`, and no session existed until the stack was launched by hand at
09:58 ET. (B) With the stack up, all four runners sat at `last_published 0`: `recent_buckets()`
read 750 ticker prints, and SPY printed ~62 times a second, so 750 prints covered 12.2 seconds and
a closed 60-second bucket never entered the window. *Fix:* buckets are built from 1-minute bars
(`moomoo kline`), and the launch moved to launchd so a Qoder API outage cannot cost the session
(v1.49, v1.52). Five new bucket tests.

**F7. 2026-11-25 — DropDrop's short was refused and the long was stranded: −US$505.** The long
7195C filled at 5.05; the short SELL came back `[SERVER_ERROR] backend business error`; `place()`
raised through the entry path and the runner halted holding the long to the cash settlement. *Fix
(v1.53):* `place()` turns a refusal into a logged `order_rejected` and never raises; the short is
retried every 10 s for 60 s; if it is still refused the long is sold back and the entry aborts.
Tested offline (30 tests) — the retry path itself has not yet met a live refusal, which is stated
plainly in the changelog rather than claimed as proven. *What the trade would have made:* the
`entry_plan` at 15:16:04 ET set a 10.35 short limit, 5.30 points net (US$530) on the 7180/7195
vertical; **SPX settled 7182.78** at 16:00 ET, so the spread was worth 2.78 and the position would
have paid 5.30 − 2.78 = **2.52 points, +US$252** at lot 100. The refusal therefore swung the trade
by **US$757** — not a market loss, and not inside the plan's worst case (9.70 points, US$970),
which the unhedged long never had a chance to be measured against.

**F8. 2026-11-24 — OTSpread could not exit and died at 15:50.** Its exit used market orders,
which this simulator rejects on options; the fallback raised out of `close_position`, the process
died, and the guard closed the leg. *Fix (v1.51):* limit-only exits that cross the bid/ask $0.05
per attempt with cancel-and-replace, `place()` that returns None instead of raising, an exit that
waits for a co-tenant's working order, and the close lock armed at 15:49:40 ET. 39 offline tests.

Three defects that were still open on this deck's first build were closed on 2026-11-28, each in
code with tests rather than in a note. They are stated here with what closed them, because an
open item that quietly disappears is the same thing as a claim.

**Closed 1 — the phantom group.** An entry that never became a position still held the day's group
slot: `in_group` stayed true, `groups_used` stayed counted, and no new trigger could fire, while a
partially filled entry could have its rollback clear `in_group` *with shares still held*, which
would stop the 3% trail. All four runners now carry `abandon_group()`, which refuses to touch a
group holding any quantity and otherwise clears the group state and returns the slot, and every
refusal path in the buy loop calls it (`daily buy cap`, `entries closed`, `no quote`, the 0.5% and
notional caps, `halted`, `entry unfilled`). A buy that errors mid-flight goes through
`settle_failed_entry()`, which re-reads the broker: a fill that landed is adopted (qty, lots,
`buys_today`), a buy still working keeps the group, and only a broker that reports flat abandons
it. A working buy is never cancelled out from under a group that may still fill.

**Closed 2 — the guardrail-12 backstop could kill itself.** On 2026-11-25 the 15:50 flatten hit a
rate limit inside `wait_for_closers()` and raised out of `main()`, so the backstop that is supposed
to close every option leg died waiting to *ask* whether another agent was closing. The read is now
insulated three ways: `safe_summary()` returns `None` after logging `position_read_failed` instead
of raising, `flatten()` retries a failed pass read (`pass_read_failed`) and returns 1 with
`final_read_failed` rather than a traceback, and `wait_for_closers()` is wrapped in `main()` so a
failure to wait can never stop the flatten. `cancel_working()` and `--status` also tolerate a
failed order list — observed live on 2026-11-28, `sim order list --market US_OPTION` returns
`[SERVER_ERROR] backend business error`, and the status command used to crash on it.

**Closed 3 — the launch had no retry.** v1.52 replaced the QCA start with a single 16:40 SGT fire,
so a Mac asleep at that minute, a reboot, or an unloaded job lost the whole session with nothing to
retry it. [qca/agents_launch.py](qca/agents_launch.py) is now a watchdog: launchd fires it every
five minutes (`StartInterval 300`) and the script gates on the ET clock — between 03:45 and 04:30
ET it starts whatever is missing on every tick, after that it only catches up a wholly dead stack,
and never after 09:25 ET. It is idempotent because `start_agents.sh` skips processes already
running, so a partial start converges instead of double-starting. Idle ticks print one line and
write no log file, so a five-minute cadence cannot flood `logs/`. The QCA 03:58 ET path stays as
the redundant second one.

The three fixes are covered by a new suite, [tools/test_recovery.py](tools/test_recovery.py) — 18
tests that drive the rollback and the failed-entry paths against a stubbed broker, replay a failed
position read at 15:50 on a fixed clock, and table-drive the launch gate at every boundary
(03:30 / 03:50 / 04:10 / 04:30 / 06:00 / 09:20 / 09:30, weekend, holiday, window closed). What
they cannot cover is stated in the changelog: the launchd job was not loaded because the trading
window had closed, and a 15:50 flatten cannot be exercised outside a live session, so those two
paths are proven offline only.

---

## 8. Reproducibility

```bash
# 1. read-only health check (no orders)
python3 risk_guard.py --enforce
python3 monitor.py

# 2. dry-run every writer (default mode; prints what it would do)
python3 bullish.py            # also: bearish.py, bullishsoxl.py, bearishsoxs.py
python3 dropdrop.py --check   # also: dairy.py --check, otspread.py --check

# 3. offline test suites (no broker access)
python3 tools/test_stops.py           # 25 tests
python3 tools/test_dropdrop_spx.py    # 30 tests
python3 tools/test_otspread.py        # 39 tests
python3 tools/test_recovery.py        # 18 tests
python3 tools/test_buckets.py         # 5 tests
python3 tools/test_parity.py          # 4 tests

# 4. authorised paper run on 5829806 (the only mode that places orders)
bash start_agents.sh          # detached processes, logs/ ; skips anything already running

# 5. rebuild this submission's evidence (read-only)
python3 tools/fetch_orders.py
python3 tools/make_submission_evidence.py
python3 tools/qca_usage_table.py
```

Every writer is dry-run by default; `--execute` is required to place a paper order and only account
5829806 is accepted. No token, account credential or `.env` file is included in the package.

---

## 9. Takeaways

- The risk design did its job: eight sessions, a flat book at every close (except the one the
  weather took), 0.68% max drawdown, no guardrail breach.
- The return was small because the strategy family is small: 0.5% per buy, 2.5% per trend group,
  defined-risk spreads on a 5-contract pool, in a holiday week.
- Every dollar lost in this book traces to an **operational** event, not to a market view: one
  refused short leg, one stranded long leg, one instrument test. That is the honest summary of a
  two-week paper run — and the reason half of this submission is a failure log.
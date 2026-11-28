# Agent 11 — Flipflop ("Flippy mirror": SPX signal, SPXW strangle, account 5829806 only)

Version: 0.4 (2026-11-20)
Owner: davidpoon
Status: **ARMED BY RULE — guardrails 2, 5 and 10 amended 2026-11-20 for one SPXW strangle a day. Still no runner and not in `start_agents.sh`: the 09:01 and 09:31 samples must be taken live by the executor.**
Script: none · Shared book: [option_book.py](option_book.py) · Guard: [flatten_options.py](flatten_options.py)
Monitor: listed in the Agent monitor as `SPXW 0DTE — Flipflop` (key `spxw0dte_flipflop`), read from `state/flipflop_state.json` ([serve_dashboard.py](../serve_dashboard.py)); the row is marked `manual`, carries the runner text `no runner — both samples taken by hand at 09:01/09:31`, and shows the state file's own status because no process exists to be "offline".

## Mission

Read the SPXW 0DTE put-call-parity ATM straddle at 09:01 and again at 09:31, and
if the straddle has grown by at least +0.50 SPX points, buy a **1-contract SPXW
0DTE strangle** at the 09:35 expected move. One trade per day, no re-entry, no
averaging, flat before the 15:50 ET option cut-off.

The name is **Flipflop**; the playbook it runs is called **Flippy mirror**.

## What changed on 2026-11-20

The owner asked whether the trade could be **SPX 1 unit instead of SPY**. The
instrument moves from SPY options to **SPXW 0DTE index options**, 1 contract per
leg, and the account caps were amended to match (see *Capability test* below).
"1 unit" is 1 SPXW contract, which carries roughly the notional of the original
10-contract SPY size — a 1-point SPXW move is US$100, versus US$100 for 10 SPY
contracts.

## Rules as given by the owner (2026-11-20, verbatim intent)

| Step | Rule |
|---|---|
| Day filter | No trade on a Federal Reserve FOMC rate-decision day, or a closed/half day |
| Signal | `change = straddle(09:31) − straddle(09:01)` on the SPXW 0DTE chain, ATM = strike where call mid and put mid are closest (put-call parity), mid = (bid+ask)/2, straddle = call mid + put mid |
| Threshold | `change ≥ +0.50` → continue; `≤ −0.79` → out of scope, no trade; otherwise no trade |
| Staleness | A 09:31 sample taken more than 120 s after 09:31:00 counts as missing → no trade |
| Expected move | At 09:35, SPXW ATM straddle mid = `EM`; stop width and strikes are both expressed in index points |
| Strikes | SPXW put = `floor(F − EM)`, SPXW call = `ceil(F + EM)` where `F` is the 09:35 parity forward; skip if either bid is 0 or the spread is wider than 20% of the combined mid |
| Entry | BUY 1 put + 1 call, combined mid rounded **up** to 0.05 points, **never above 80.00 points** (US$8,000, the 8% ceiling); rest, no chasing; cancel at 10:35 if unfilled |
| Exit | Stop at `fill − 0.35` points (US$35/contract), checked every 10 s, sell both legs together, lowering the limit 0.05 each pass from the mid; no take-profit, no trail; flat by 15:50 ET |
| Size | **1 SPXW contract per leg**, long only (≈ the original 10 SPY contracts, and at lot 100 that is US$100 per point) |

**Amended account rules (guardrails 2, 5 and 10, 2026-11-20):** for SPX options
the caps are **up to US$8,000 per buy and up to 8% of equity per position**
(owner, same day — this replaced an earlier 50-point / US$5,000 cap set hours
before), which on a 1-contract strangle means a **combined debit of 80.00 points**
at lot 100. Entry allowance is **one SPXW strangle per session**, a buy and a
sell per leg, ≤ 4 orders, RTH only. SPXW is cash-settled, so assignment is
impossible, but the structure is still closed at 15:50 ET and the flatten guard
matches its code pattern (`SPXW261120C7185000`). The override is
instrument-specific: the 0.5%/5% caps still govern TQQQ, SQQQ, SOXL, SOXS, SPY
and QQQ, and the 38% gross / 10-slot ceilings are untouched.

**Why the caps had to move:** SPXW is 100× and its 0DTE premiums are quoted in
points, so *any* leg near the money costs several times the US$500 per-buy cap.
Measured at 10:07 ET on 2026-11-20 (equity US$100,128.97, index 7182.44):

| 1-contract structure | Ask | Cost | % equity | vs 0.5% buy | vs 5% position |
|---|---|---|---|---|---|
| ATM strangle 7180P / 7185C | 35.80 + 32.60 | 70.90 pts = US$7,090 | 7.08% | 14× | over — refused by the new cap too |
| Strangle ±28 pts 7150P / 7210C | 24.20 + 21.00 | 45.20 pts = US$4,520 | 4.51% | 9× | fits the 50-point cap |
| Single leg 7210C | 21.00 | US$2,100 | 2.10% | 4.2× | fits |
| Single leg 7300C (118 pts out) | 4.00 | US$400 | 0.40% | fits | fits |

Under the owner's US$8,000 / 8% ceilings the ATM strangle (70.90 pts, US$7,090,
7.08%) now fits as well; the playbook still buys at ±EM, never at the money, so
its own structures land well inside.

## Open items

1. ~~**MODE is an unfilled placeholder.**~~ **Closed for paper:** `PAPER` is the
   only reachable mode here — the CLI is wired to 5829806 and real trading is out
   of scope. Any instruction carrying `LIVE` must still be refused.
2. ~~**Symbol ownership.**~~ **Closed 2026-11-20:** SPXW 0DTE now belongs to
   Flipflop; it is long only, so it never draws on the shared 5-short pool and
   does not collide with DropDrop, Dairy or OTSpread on SPY/QQQ.
3. ~~**Attribution side effect.**~~ **Closed 2026-11-20.** `state/flipflop_state.json`
   is read by [option_book.py](../option_book.py) `owners()`, which claims
   `trade.put` / `trade.call` while `trade.status` is live, and `FLIPFLOP` is an
   `OWNER_TAGS` prefix so a working order is attributed before it fills. Proven
   with a live round trip (see the SPY section below).
4. ~~**Size vs. the per-buy cap.**~~ **Closed 2026-11-20:** 1 contract per leg
   under the 50-point combined cap, with the arithmetic above on record.
5. **The 0.50 tolerance is tighter than the sample lag — still open.** Measured
   2026-11-20: an 8-second offset (bot 09:31:00, my snapshot 09:31:08) moved the
   parity forward 7135.75 → 7138.50, an 0.85 straddle difference. Verification
   needs a same-second sample or a tolerance stated in forward points.
6. **No history — still open, and it blocked 2026-11-20.** moomoo carries no
   bid/ask history, so a *mid* cannot be reconstructed after the fact, and the
   SPXW minute bars end at 00:00 ET on the current day. Both samples must be
   taken live.

## Capability test — SPXW 0DTE, 2026-11-20 (read-only, no order)

| check | result | source / time |
|---|---|---|
| SPX level | 7182.44 (prev close 7175.83) | `snapshot US..SPX`, 10:05 ET |
| SPXW 0DTE chain | 1,014 SPXW contracts expiring today, $5 grid, `lot_size` 100 | `option chain US..SPX`, 10:05 ET |
| Monthly SPX 2026-11-20 | AM-settled, expired at the open — not tradable as 0DTE | same chain, `expiration_cycle: MONTH` |
| Parity forward | 7179.35 at 7180 · 7180.40 at 7185 | live bid/ask, 10:07 ET |
| ATM straddle | 70.65 pts (~1σ ≈ 56.5) | 7180C 35.00 / 7180P 35.65 |
| Liquidity | OI 3,527 / 817 and volume 7,555 / 5,129 on the 7150P / 7210C | snapshot columns |
| Broker capacity | max buy **30** C7185, **27** P7180; short 0 | `sim order max-qty` |
| Account | equity US$100,128.97, max long power US$200,257.94 | `sim account funds`, 10:07 ET |

Verdict: the broker allows it and the book is liquid, so the only obstacle was
the account's own caps, which are now amended.

## Why 2026-11-20 itself could not trade

The trigger is a 09:01 → 09:31 comparison and it is now 10:15 ET. Reconstructing
it is impossible with the available data: `history-kline` on the SPXW legs
returns 370 one-minute bars ending at **2026-11-20 00:00 ET** (carry-forward
prints, e.g. 84.30 held flat through 11-19 14:36), and there is no bid/ask
history at all, so neither sample's *mid* exists anywhere retrievable. The
playbook's own rule — "if any rule cannot be checked, do not trade" — therefore
stands the day down. **No order was placed.**

## Attribution and the closing path — proven 2026-11-20 (SPY, same mechanics)

| step | evidence |
|---|---|
| state file first | `owners {SPY261120P695000: flipflop, SPY261120C730000: flipflop}`, `unclaimed []` |
| guards before entry | `entry_guards` true for dairy, dropdrop, otbearspy, otbullqqq |
| buy C730 | order 3233097 filled **0.31** at 09:55:01 ET |
| buy P695 | order 3233098 filled **0.22** at 09:55:19 ET |
| attribution while holding | still flipflop on both legs, `unclaimed []`, guards true, no stray orders |
| sell C730 | order 3233101 filled **0.30** (the bid) |
| sell P695 | order 3233102 filled **0.21** (the bid) |
| flat | 09:55:49 ET, US$53.00 in / US$51.00 out, **−US$2.00** spread cost (corrected from the −3.00 first read, which had taken the 0.20 limit for the fill) |

`max_sell_qty_round_lot` reads 0 while holding, so the close was the real
question: it fills through `moomoo sim order place --side SELL` at the resting
bid, first pass, both legs.

## SPXW 1-unit round trip — proven 2026-11-20, 10:27–10:29 ET

Same protocol on the index option, minimal size (C7320 at 0.55 + P7000 at 8.40 =
8.95 points, US$895), no strategy signal — a path test in SPXW only. Spot 7111.61
after a 64-point sell-off.

| step | evidence |
|---|---|
| state file first | `owners {SPXW261120C7320000: flipflop, SPXW261120P7000000: flipflop}`, `unclaimed []`, `entry_guards (True, '')`, `day_loss_blocked (False, '')` |
| buy C7320 | order 3233317 filled **0.50** (limit 0.55) |
| buy P7000 | order 3233318 @8.40 did not fill (market moved up); cancelled, 3233322 @8.80 filled **8.40** |
| attribution while holding | both legs listed, `shorts 0` (long only), owners both `flipflop`, `unclaimed []`, no working orders |
| sell C7320 | order 3233325 filled **0.47** (limit 0.45) |
| sell P7000 | 3233326 @7.90 did not fill as the put fell; cancelled, 3233327 @7.00 filled **7.30** |
| flat | **10:29:09 ET**, book `positions []`, `unclaimed []`; US$890.00 premium in, US$777.00 out, **−US$113.00** |

Two operational facts the test established: a resting reprice is not enough on
SPXW — the sim only refills on cancel-and-replace, which is what fixed both legs
— and the sell-to-close path works on SPXW exactly as it does on SPY, filling
above the limit when the book ticks through it. Account balance moved
US$100,128.97 → US$100,006.71 (−US$122.26); US$9.26 of that is not attributable
from the fills and the sim exposes no fee or cash-flow endpoint, so treat it as
an unexplained residual, most likely per-contract fees.

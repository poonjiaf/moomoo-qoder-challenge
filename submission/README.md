# Moomoo × Qoder AI Paper Trading Agent — submission package

Account **5829806**, US paper, funded at US$100,000.00 on 2026-11-16.
Window traded: 2026-11-17 → 2026-11-28 (ET). Final balance **US$100,671.61 (+0.67%)**, book flat.

This package is the runnable half of the submission. The written half is
[REPORT.md](REPORT.md) and the deck is [deck/Moomoo_Qoder_Submission.pptx](deck/Moomoo_Qoder_Submission.pptx).

---

## 1. What is in here

| Path | What it is |
| --- | --- |
| `bullish.py`, `bearish.py`, `bullishsoxl.py`, `bearishsoxs.py` | The four trend runners. 60-second buckets on SPY / SOXX, Rule A and Rule B, 10/11/10/8-share lots, a 3% trailing stop per group, two forced zero points a day. |
| `dropdrop.py` | SPXW 0DTE call credit vertical, sampled 15:01–15:41 ET, held to the 16:00 cash settlement unless stopped or bought back. |
| `dairy.py` | Three SPY 0DTE credit verticals against the day's move (14:59 / 15:14 / 15:29 ET), 1 contract each, flat 15:50 ET. |
| `otspread.py` | Four open-rejection spreads in one process (OTBearSPY, OTBullSPY, OTBearQQQ, OTBullQQQ), 13:30–14:30 ET, 5 contracts each. |
| `option_book.py` | The shared option arbiter: per-owner attribution and the account-wide 5-short-contract pool, read live at every entry. |
| `flatten_options.py` | Guardrail 12 backstop: closes every equity option leg at 15:50 ET, yielding to whichever agent holds a fresh close lock. |
| `risk_guard.py`, `monitor.py`, `market_monitor.py`, `premarket.py` | Drawdown latches, the session clock and guardrail status, 1-minute surveillance, the premarket scanner. |
| `start_agents.sh` | Starts the whole stack detached; skips any process already running, so it is safe to run twice. |
| `qca/` | The Qoder Cloud Agents side: self-hosted worker (`worker.py`), the launchd job that starts the stack locally (`agents_launch.py`), the session entrypoint (`launch.py`, `bootstrap.sh`), the read-only session audit (`audit.py`). |
| `agents/`, `strategy/` | The eleven agent cards and the strategy specs the code quotes, with a changelog for every rule change. |
| `tools/` | The five offline test suites and the evidence generators. |
| `submission/evidence/` | The log of trading decisions (`decisions.jsonl`), orders and fills (`orders.csv`, `fills.csv`), per-day and per-agent results, the metrics summary and the raw QCA session JSON. |

`backtest/`, `state/` and `logs/` from the live run are **not** in the package: the first is
32 MB of fetched bars, the other two are runtime state and per-process logs from this account.

## 2. Requirements

- Python 3.10+ (standard library only — there is nothing to `pip install`).
- The `moomoo` CLI v0.5.0 ([MoomooOpen/moomoo-cli](https://github.com/MoomooOpen/moomoo-cli)),
  logged in to the account that owns paper **5829806**. The runners shell out to
  `moomoo sim … --source skill`; they never read a token file themselves.
- Nothing else. No API keys, no database, no service.

Every agent is **dry-run by default**. A flag has to be typed for any order to leave the process,
and the account allowlist (`5829806`) is checked again inside each runner before it places one.

## 3. Quickstart (read-only first)

```bash
# 1. The rules that can be tested without a broker — 103 tests, no keys, no orders.
python3 tools/test_stops.py
python3 tools/test_dropdrop_spx.py
python3 tools/test_otspread.py
python3 tools/test_buckets.py
python3 tools/test_parity.py

# 2. Session clock, guardrail status, drawdown latches (read-only).
python3 risk_guard.py --enforce
python3 monitor.py

# 3. What an option agent sees right now: pool, risk cap, reference bars, signal.
python3 otspread.py --check
python3 dairy.py --check
python3 dropdrop.py --check
```

`--check` never places an order and never writes state. Outside 09:30–16:00 ET the option agents
will report `outside_rth` or refuse a stale chain — that is the freshness gate working, not a bug.

## 4. Running the agents

```bash
# Dry-run: the loop is real, the orders are logged and not sent.
python3 bullish.py
python3 otspread.py

# Paper only. --execute is the only way an order is placed, and it is refused for any
# account id other than 5829806.
python3 bullish.py --execute
python3 otspread.py --execute
python3 dairy.py --execute
python3 dropdrop.py --execute

# The whole stack, detached, logs under logs/ — skips whatever is already running.
bash start_agents.sh
```

`start_agents.sh` starts the market monitor, the four trend runners (`--execute`), the option
flatten guard and the three option agents (`--execute`). It is the same entrypoint the launchd
job and the QCA worker call, which is why two launch paths cannot double-start anything.

## 5. Where each rule lives

| Rule | Code | Spec |
| --- | --- | --- |
| Rule A (5 buckets) / Rule B (10 + 3) / 0.10 deadband | `bullish.py`, `bearish.py`, `bullishsoxl.py`, `bearishsoxs.py` | `strategy/BULLISH_v1.6.md`, `BEARISH_v1.6.md`, `BULLISH_SOXL_v1.4.md`, `BEARISH_SOXS_v1.4.md` |
| 3% trailing stop, group seeded from average entry | same four files (`trail_stop`) | same four specs |
| Two zero points, half day, no overnight | same four files (`entries_paused`, `midday_flush_due`) | same four specs |
| 5% / 0.5% size caps, 10 slots, 38% gross, −15% daily stop, −20%/−40% latches | `risk_guard.py`, `option_book.day_loss_blocked()` | `AGENTS.md` guardrails 2, 3, 4, 9 |
| 5-short-contract pool, per-owner attribution | `option_book.py` (`entry_guards`) | `AGENTS.md` symbol ownership |
| SPXW only, never the AM-settled monthly | `dropdrop.py` (`same_day_chain`) | `strategy/DROPDROP_v2.0.md`, guardrail 10 |
| 15:50 expiry flatten | `flatten_options.py`, `option_book` close locks | guardrail 12 |

## 6. What the evidence shows

- 219 orders across 8 sessions: 170 filled, 47 cancelled, 2 refused by the broker.
- Peak equity US$101,347.32; maximum drawdown −0.68% (US$691.16), never near the −20% latch.
- 136 of the 170 fills came from the four trend runners; the option playbooks made the P&L
  (+US$1,360 of realised cash flow from three defined-risk spreads).
- Every loss in the window is operational, not directional: a refused short leg (−US$505), an
  exit path the simulator would not take, and a test round trip that cost US$113 on purpose.
  Section 7 of [REPORT.md](REPORT.md) lists all eight incidents with cause and fix.

## 7. Scope and safety

Paper only. Every runner calls `moomoo sim …` and nothing else; the QCA worker that can execute
commands on this machine additionally refuses the real-trading commands (`moomoo order`,
`moomoo account funds`, `moomoo position`, `moomoo crypto`), any account id other than 5829806 and
any token file before it runs anything. No order has been placed after 2026-11-27 12:55:15 ET, the
last one of the window, which left the book flat.
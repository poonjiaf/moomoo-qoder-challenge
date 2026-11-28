# Final Checklist — Compliance Audit

Audited: 2026-11-17 14:40 SGT (01:40 ET, overnight session)
Account: 5829806 (US$100,000 paper)
Rule set: Moomoo SG x Qoder AI Agent Paper Trading Challenge

Status legend: **PASS** = done and verified; **PARTIAL** = done but one dependency remains; **BLOCKED** = needs a user action or unavailable API.

| # | Requirement (slide) | Status | Evidence | Remaining action |
|---|---|---|---|---|
| 1 | Qoder Cloud + Moomoo MCP connected (Extension > Installed > Connectors) | **PASS** | `qoder-cloud-agents / qca` = `ready`. `moomoo` connector (serverId `8ca77313-28f2-4d86-b0dc-b7ceb7bd85e7`) re-authorized on 2026-11-17 and now `status: ready`, `authorizationPhase: null`. | None. MCP tools appear in a fresh chat; the CLI stays as fallback for scripts. |
| 2 | Learn Qoder Cloud Forward Mode + add timeline guardrails | **BLOCKED** | Forward API reachable (`list_forward_environments/templates/sessions` return empty lists, HTTP 200). The slide URL `kqcedzh3.qwenwork.page` returns 404 (dead). Session creation requires `identity_id`, and this MCP exposes no Forward Identity create/list tool. | Guardrails are enforced locally in `AGENTS.md` + `monitor.py`. To run a real Forward session, create an Identity via Forward REST (`POST /api/v1/forward/identities`) with a Service Account Token or the Forward UI, then create environment → template → session. |
| 3 | Agent Teams .MD with skills, tools, connectors; first 2 agents | **PASS** | `AGENTS.md` (roster, scope, tooling, guardrails); `agents/01_research-analyst.md`; `agents/02_execution-trader.md`; `agents/03_monitor.md` (read-only Monitor); `agents/04_bullish.md` (Bullish, TQQQ-only writer); `agents/05_bearish.md` (Bearish, SQQQ-only writer); `agents/06_bullishsoxl.md` (BullishSOXL, SOXL-only writer); `agents/07_bearishsoxs.md` (BearishSOXS, SOXS-only writer). | None. Writes to 5829806 are limited to Execution Trader, Bullish (≤15 TQQQ buys/day), Bearish (≤15 SQQQ buys/day), BullishSOXL (≤15 SOXL buys/day), and BearishSOXS (≤15 SOXS buys/day); all flat by 19:50 ET. |
| 4 | Strategy baseline .MD with entry/exit rules, trades/session, sample trade test | **PARTIAL** | `strategy/STRATEGY_v1.0.md` defines entry, exit, sizing, 1–3 trades/session. Sample entry tested: order `3223197` (AAPL buy 1 @ 354.00 limit, RTH) submitted, hold US$354.99 confirmed, then canceled (status 5, hold released). | Exit leg (fill → sell) untested: account is flat and current window is overnight (sim has no overnight flag). Test at the next RTH session. |
| 5 | Trade & Portfolio Review | **PASS** | `review/2026-11-17_portfolio_review.md`: equity 100,000.00, cash 100,000.00, hold 0, 0 positions, 0 active orders, exposure 0.00%. | Review daily after each session. |
| 6 | Use Qoder API docs; build dashboard/monitor for trades | **PASS** | `monitor.py` (read-only): funds, positions, orders, session clock, guardrail checks; verified in text and `--json` modes. API conventions referenced from `docs.qoder.com/cloud-agents/api/conventions/overview`. | Optional: push snapshots to a Forward session event stream once Forward identities exist. |
| 7 | Read Paper Trading Rules / T&C | **PARTIAL** | Slide URL `https://moomoo-qoder-challenge-rgkelyuzbm.qoder.website/` returns 404 on `/`, `/index.html`, `/rules`. Official rules and judging weights captured from Moomoo SG's post (17–28 Nov trading, submit 30 Nov, finals 8 Dec; 25/30/30/15). | Check the registration email for the full T&C; ask organizers for the correct rules URL at the next session. Do not assume terms beyond the published post. |
| 8 | Continuous optimization with .MD version updates | **PASS** | `strategy/CHANGELOG.md` + versioned file names (`STRATEGY_v1.0.md`); bump procedure documented. | Bump to v1.1 after the first full trading day with fill/slippage data. |

| 9 | Technical & risk guardrails: pre-trade filters ($1.00 / $500M) | **PASS** | All traded symbols (TQQQ, SQQQ, SOXL, SOXS) are far above $1.00 and $500M market cap; rule recorded as AGENTS.md guardrail 10. | Reject any new candidate outside the filter at the card stage. |
| 10 | Order discipline: ≤200 orders/day; limit-only in pre/post; sessions as published | **PASS** | Worst case ≈126 orders/day (4 runners × 3 groups × 10 + execution agent). Runners place `--type limit` only. Windows match the slide: premarket 17:00–22:30 SGT, after-hours 05:00–09:00 SGT. | Watch the daily count as groups are added. |
| 11 | Expiration automation: no option carried into expiry-day close | **PASS (n/a)** | Account holds no options; the Monitor watches the 0DTE ATM straddle read-only. | Automate an expiry-day flatten before any option strategy is enabled. |
| 12 | No reset card | **PASS** | No Reset Card has been used. Drawdown latches clear only via a reviewed `risk_guard.py --reset --reason`. | None. |

## Always-on guardrails (enforced every run)

- Account allowlist: 5829806 only; no live, no other paper accounts, no crypto.
- Trading window: 2026-11-17 → 2026-11-28 23:59 SGT; no new orders after the close.
- Position cap 5% of equity; per-buy cap 0.5% of equity (5 buys ≤ 2.5%); max 10 concurrent; 38% gross exposure cap; 3% trailing stop per group (the only exit); max 3 entries/session for the execution agent; -15% daily loss stop (also enforced on the option agents by `option_book.day_loss_blocked()`), kept inside the -20% pause latch because drawdown ≥ the day's loss. Enforced in code as `MAX_BUY_PCT` with qty = min(lot, 0.5% × equity / price).
- Four autonomous trend runners (Bullish TQQQ, Bearish SQQQ, BullishSOXL SOXL, BearishSOXS SOXS) share the 10-slot cap and the 38% gross-exposure gate; a position beyond either limit is refused.
- The 10-slot cap (`MAX_CONCURRENT`) and the 38% gross-exposure gate (`MAX_GROSS_PCT`) are checked account-wide before every buy in all four runners, so the live agents cannot exceed either between them; a failed position read blocks the entry rather than guessing.
- Bullish exception: up to 15 TQQQ buys/day (3 groups × 5 buys, 10 shares max each), entries stop 19:40 ET, flat 19:50 ET, still no overnight and still under the 5% cap (5 buys ≈ 2.4%).
- Bearish exception: up to 15 SQQQ buys/day (3 groups × 5 buys, 11 shares max each), entries stop 19:40 ET, flat 19:50 ET, still no overnight and still under the 5% cap (5 buys ≈ 2.3%).
- BullishSOXL exception: up to 15 SOXL buys/day (3 groups × 5 buys, 10 shares max each), entries stop 19:40 ET, flat 19:50 ET, still no overnight and still under the 5% cap (5 buys ≈ 2.44%).
- BearishSOXS exception: up to 15 SOXS buys/day (3 groups × 5 buys, 8 shares max each), entries stop 19:40 ET, flat 19:50 ET, still no overnight and still under the 5% cap (5 buys ≈ 2.37%).
- PGP cron jobs are scoped: the 09:25 ET check cancels only orders whose text contains "PGP", and the 04:06 ET entry run refuses TQQQ/SQQQ/SOXL/SOXS, which belong to the trend agents.
- Drawdown guard (`risk_guard.py`): peak-to-trough -20% pauses all new entries and cancels working buys; -40% cancels everything and liquidates all positions. State is latched in `state/risk_state.json`; `monitor.py` and `premarket.py` both refuse entries while paused or liquidated.
- Extended-hours orders must be limit orders; intraday positions flat by 15:55 ET.
- Option agents: Dairy and OTSpread buy every spread back at 15:50 ET; DropDrop's SPXW 0DTE vertical is **cash-settled**, so it is held to the 16:00 ET settlement with no assignment risk and `flatten_options.py` skips SPXW legs and orders by design (guardrail 12 SPXW exception).
- DropDrop sizes at 1 contract: max loss 15.00 points (US$1,500, 1.5% of equity), stop 6.00 points (US$600); the FOMC debit variant risks at most 40.00 points (US$4,000, 4%) — all inside the SPX 8% position ceiling.
- Stop: each trend group exits 3% below the highest price reached since the group opened (a 3% trailing stop seeded from the average entry). Since v1.20 this is the only exit — the trend-break exits are removed; v1.40 widened 1% to 3%, v1.41 widened 3% to 5%, and v1.43 brought it back to 3%.
- Order budget: ≤200 orders/day account-wide; extended-hours sessions follow the published premarket (17:00–22:30 SGT) and after-hours (05:00–09:00 SGT) windows.
- Liquidity buffer: cash stays at or above 60% of equity; no Reset Card, ever.
- `monitor.py` exits non-zero on any guardrail breach and never writes to the account.

## Known platform limits

- Sim order sessions: `RTH`, `EXTENDED` only (no overnight).
- SPX is an index: no shares; SPX/SPXW options only, with their own session schedule. Only **PM-settled SPXW** is eligible 0DTE — the SPX monthly is AM-settled on the opening print (guardrail 10).
- Daily-expiry options: SPY, QQQ, SPX/SPXW only. TQQQ/SQQQ/SOXL/SOXS/SOXX are Friday-only.
- Forward sessions cannot be created until an Identity exists (API not exposed in this MCP).
- Qoder Cloud Agents can run the moomoo CLI: tested 2026-11-17 in env `env_00vr8p6kysverboxlbwf` — the Linux installer fetched `moomoo` v0.5.0 (linux/amd64) into `~/.moomoo/bin`, `moomoo check` reached `https://webapi.moomoo.com` in 98 ms, and `auth login --no-browser` printed an authorize URL with a `127.0.0.1:18888/callback` redirect and accepts the callback URL pasted back. Headless authorization is therefore possible, but the OAuth token would live in the cloud sandbox and the account has `trade:write` scope — a deliberate risk decision.

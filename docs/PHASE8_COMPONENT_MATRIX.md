# Component matrix — what the wallet-first product uses

Specification sections 2 (deprecation matrix) and 3 (legacy AI).

**This is an ADDITIVE RESET.** Nothing here is deleted because the new
product overlaps it. A component is only ever marked retireable when it has
no caller, no history worth keeping, and a named replacement — and even then
the recommendation is to move it out of primary navigation first and delete
it in a later release, once production has run without it.

The objective it is judged against: `RAYTRACK_OBJECTIVE.md`.

---

## 1. Legacy AI (section 3) — already isolated

The audit result is better than the specification assumes. **`ai/` has two
runtime touchpoints in the entire codebase, and both are already optional:**

| Call site | Import | Guarded? | Fallback |
|---|---|---|---|
| `data/record.py:147` `ai_inputs()` | `from ai.enrich import buy_inputs` | `try/except` | reads the hit directly; every field is reproduced |
| `app.py` `_claude_health()` | `from ai import claude` | `try/except` | `{"configured": False}` |

Neither is module-scope. `grep` finds **three** references to `ai` in all
`.py` files, and one of them is a test asserting other modules *do not*
import it (`tests.py:16029`, over `intel/signal.py` and
`intel/significance.py`).

So the new product's dependency on the legacy AI package is **already
nil** — `ai/` is never load-bearing, exactly as `CLAUDE.md` claims.

**Recommendation:** move `ai/` to `legacy/ai/` and update the two guarded
imports. This is a rename, not a removal, and the existing fallbacks mean a
failed import degrades to the behaviour that is already tested. Do it when
the wallet-first engine lands, not before — it touches `data/record.py`,
which is on the alert path, and there is no reason to take that risk while
production cannot write.

**Do not** delete `ai/claude.py` yet: `_claude_health()` reports it on
`/health`, and "configured: false" is a different statement from "the module
is gone".

---

## 2. Component matrix (section 2)

`USED` = the wallet-first loop depends on it. `OVERLAPS` = the new product
has or will have something in the same space. `REDIRECT` = the new product
should call it rather than reimplement. `RETIRE` = safe to remove from the
product, eventually, after parity.

| Component | Purpose | Used by new product | Overlaps | Redirect | Retire | Reason |
|---|---|---|---|---|---|---|
| `audit/watch.py` | watches, the judges, Base poller | **YES — core** | Token Watch | yes | **no** | The judges (dormant/fresh/whale) are the §11 context layer. Token Watch wraps it, never replaces it. |
| `audit/render.py` | every card, all user wording | **YES — core** | new alert cards | yes | **no** | §75 alert content must be rendered here. One place for wording stays one place. |
| `audit/worth.py` | what a wallet is worth | **YES — core** | wallet metrics | yes | **no** | §4's `total tracked capital` must read this, not recompute it. |
| `audit/market.py` | market data chain | **YES — core** | MC/liquidity/holders | yes | **no** | §18 daily evaluation reads through `market_for`. |
| `flows.py` | webhook tx → trades/transfers/funding | **YES — core** | wallet activity stream | yes | **no** | §6 says prefer canonical trade data. This produces it. |
| `services/wallet_ledger.py` | the ONE place trades become money | **YES — core** | wallet PnL | yes | **no** | §4 realized/observed PnL comes from here or not at all. |
| `services/wallet_terminal.py` | wallet investigation document | **YES** | wallet detail page | yes | **no** | §36 wallet detail composes this. |
| `data/` (store, repo, engine) | the durable store | **YES — core** | new tables | yes | **no** | New tables are additive to the same schema. |
| `intel/` | trades → positions → features → scores | **YES** | wallet evaluation | yes | **no** | §19 daily evaluation should read these, not invent parallel maths. |
| `providers/` | Zerion/Alchemy/CoinGecko/Etherscan/Solscan | **YES** | enrichment | yes | **no** | §73 cost order depends on them. |
| `db.py` (legacy store) | events, alerts, seen, first_seen, followups | **YES — indirectly** | new event tables | **no** | **candidate** | A second SQLite file, and the reason a volume is still required. Porting it into `data/` is what unlocks a stateless deploy. Not now. |
| `autonomous/` | investigation queue + checkpoints | **PARTIAL** | Token Watch, radar | yes | **no** | The engine is reusable as the Radar/evaluation worker. `autonomous_checkpoints` needs the retention now shipped. |
| `learning/` | PIT examples, outcomes, shadow models | **YES** | §70 | yes | **no** | §70: feed the EXISTING system. Do not build a second pipeline. 39 endpoints, 21 uncalled — move out of primary nav, keep the backend. |
| `nansen/` | optional paid enrichment | **OPTIONAL** | wallet labels | yes | **no** | §72: must remain optional and off by default. |
| `agent/` | bounded investigations | — | — | — | **DELETED 2026-09-30** | Switched off and removed on request: SHADOW was the only mode it ever ran in, nothing could read its verdicts, and the DEX radar replaced what it was for. Its 4 tables are dropped by `schema.DROPPED_TABLES`. |
| `ops/` | routing, supervision, self-repair, QA | **YES — core** | §58, §68, §69 | yes | **no** | The new workers register here. Do not build a second supervisor. |
| `ai/` | legacy model layer | **NO** | — | — | **yes, later** | See section 1 above. Already optional. Move to `legacy/`. |
| `dashboard/web` (Vite SPA) | current admin dashboard | **transitional** | `web-next` | — | **after parity** | §43: keep as the rollback path until the Next dashboard reaches parity. |
| `broadcast.py` | the approval gate | **YES — core** | — | yes | **no** | Anything the bot says unasked goes through it. Unchanged. |
| `access.py`, `alertprefs.py` | JSON runtime state on the volume | **YES** | — | — | **candidate** | File-based state is the other half of why a volume is required. Move into the store when `db.py` moves. |

### Nothing in this table is scheduled for deletion in this phase.

Two are *candidates* (`db.py`, the JSON state files) and both for the same
reason: they are file-based, so they force a mounted volume, which forces a
single instance, which forces downtime on every deploy. That is an
architecture change worth doing deliberately and separately — not a
deprecation.

---

## 3. What the API matrix says (section 65)

Full detail: `API_USAGE_MATRIX.md`. The headline:

**218 endpoints. 73 have no caller anywhere.**

| Router | Endpoints | Uncalled |
|---|---|---|
| `dashboard/api.py` | 119 | 32 |
| `dashboard/learning_api.py` | **39** | **21** |
| `dashboard/autonomous_api.py` | 14 | 5 |
| `dashboard/ops_api.py` | 18 | 6 |
| `dashboard/patterns_api.py` | 16 | 4 |
| `dashboard/nansen_api.py` | 6 | 4 |

This is precisely the §65 complaint — "200 APIs where the product uses a tiny
fraction of them without knowing why" — now measured instead of suspected.
`learning_api.py` is the clearest case: 39 endpoints, more than half with no
caller at all.

**The audit found its own bugs twice**, which is why the numbers can be
trusted:

1. `/admin/api` is a prefix of `/admin/api/ops`, so matching in declaration
   order mis-keyed every ops, learning, nansen, patterns and
   autonomous route. Longest prefix now wins.
2. Matching whole files counted `nav.ts` — which lists *page* paths like
   `"ops/incidents"` — as an API caller. Call sites are now extracted from
   the actual strings passed to `api.get` / `api.post` / `useLive` / `fetch`.
3. 38 call sites build their path from a base variable
   (`` `${BASE}/notifications/deliveries` ``) and matched no route literally.
   Suffix matching fixed it. **Without this, ~40 live endpoints would have
   been reported as having no caller.**

A self-check prints every frontend call matching no route; four remain and
all four are degenerate captures. That number is the audit's own error bar.

**No endpoint is deleted on the strength of this file.** The next step is
§44's consolidation — a small product-facing read layer, so one card needs
one request — after which the uncalled endpoints can be re-measured against
a frontend that no longer exists in its current form.

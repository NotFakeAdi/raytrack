# RayTrack 2.0 — what is done, what is queued, how to resume

The Phase 8 specification, tracked against reality. Update this file as
sections land; it is the resume point for any session that picks this up.

**Objective:** `RAYTRACK_OBJECTIVE.md`.
**Alert ownership:** `ALERT_OWNERSHIP.md`.
**API matrix:** `API_USAGE_MATRIX.md`.
**Component matrix:** `PHASE8_COMPONENT_MATRIX.md`.

---

## THE BLOCKER — CLEARED 2026-09-29

The volume was grown and the store came back. Recorded because the shape
of the failure is worth keeping:

```
before   4,468 MB volume, 0 MB free, schema 39, DROP and DELETE both refused
after  224,413 MB volume, 219,929 MB free (2%), schema 40, writes working
```

Freeing space in SQLite is a transaction and a transaction needs journal
room; at 0 bytes there was none, so nothing in this repository could dig
the store out. It had to come from outside. **The lesson is in
`data-store.md`: a store at 0 bytes cannot free itself.**

What the restart then did, verified on `/health`:

- `migrate()` created the ten wallet-first tables and stamped **schema 40**
- `usage.prune()` ran for the first time ever (`api_usage` 642k → 523k)
- the WAL checkpointed and the disk report went green
- `wallet_alpha_worker` registered and reports **RUNNING / HEALTHY**

---

## DONE

| § | What | Where | State |
|---|---|---|---|
| 1 | Product objective, one canonical home, `objective_version` on /health | `docs/RAYTRACK_OBJECTIVE.md` | **LIVE** |
| 2 | Component matrix; nothing scheduled for deletion | `docs/PHASE8_COMPONENT_MATRIX.md` | done |
| 3 | Legacy AI audit — two guarded touchpoints, dependency already nil | same | done |
| 4 | Wallet universe: 6 states, provenance, lifecycle events | `data/universe.py` | VERIFIED |
| 5 | Import with per-line refusal reasons | `services/wallet_import.py` | VERIFIED |
| 6 | Wallet activity via `repo.on_trade` hook | `services/wallet_alpha.py` | VERIFIED |
| 7 | Auto token watch from a tracked buy | same | VERIFIED |
| 8 | Watch reasons (4 sources) | `data/universe.py` | VERIFIED |
| 9 | Watch lifecycle: extend / milestone / archive, capped | `services/watch_evaluator.py` | VERIFIED |
| 10 | Multi-wallet aggregation — one card, not five | `data/universe.py` | VERIFIED |
| 11 | Judge context stored on participation | `services/wallet_alpha.py` | VERIFIED |
| 18 | Bounded daily evaluation, quiet watches cost no read | `services/watch_evaluator.py` | VERIFIED |
| 19 | Wallet measurement with coverage and honest refusals | `services/wallet_evaluator.py` | VERIFIED |
| 20 | 7-day probation that refuses coin flips | `services/watch_evaluator.py` | VERIFIED |
| 21 | Winner archaeology from stored trades, states completeness | `services/wallet_import.py` | VERIFIED |
| 22 | Candidates need ≥2 independent winner appearances | same | VERIFIED |
| 23 | Promotion records why, on what evidence, into PROBATION | same | VERIFIED |
| 24 | Retirement (via probation; rows kept and restorable) | same | VERIFIED |
| 25 | Trader type from observed behaviour, UNKNOWN below sample | `services/wallet_evaluator.py` | VERIFIED |
| 29 | 10 wallet-first categories | `ops/contract.py` | done |
| 30 | Destinations unchanged, existing authorization reused | — | done |
| 31 | **Ownership table; all new categories DECLARED, nothing dispatches** | `docs/ALERT_OWNERSHIP.md` | done |
| 32 | `/walletalpha` — compact card, reads only, no provider calls | `services/wallet_alpha_card.py` | VERIFIED |
| 53–58 | Storage audit, retention, disk health, ops-safe cleanup | `data/retention.py`, `data/engine.py` | **LIVE** |
| 65 | API usage matrix — 218 endpoints, 73 uncalled | `docs/API_USAGE_MATRIX.md` | done |
| — | Intelligence export as markdown, read-only | `services/intel_export.py` | **LIVE** |

---

## LANDED AFTER THE UNBLOCK (2026-09-29)

| § | What | State |
|---|---|---|
| 12 | `/watch` goes through the Token Watch system, via `watch_service.start` so both front ends get it | VERIFIED |
| 16, 17 | DEX Radar: free universe from `deployments`, cheap filter, escalation on evidence | VERIFIED |
| 29, 31 | Producers for the seven categories with NO legacy equivalent | VERIFIED |
| 44 | Product read layer, `/admin/api/product/*`, one request per screen | **LIVE** (401 without a token) |
| 69 | Worker registered with the ops supervisor | **LIVE** (RUNNING / HEALTHY) |
| 53–58 | Retention reports itself on `/health` | **LIVE** |

`TRACKED_WALLET_BUY` remains DECLARED and silent, deliberately — see
`ALERT_OWNERSHIP.md`. It is the one category that could duplicate a
legacy card, and that is settled by a parity test on real traffic.

## THE AI IS RUNNING — 2026-09-30, awaiting a decision

Asked: "is this being ran? As long as I can remember, we turned off the ai
system". It was never turned off. Every one of these switches DEFAULTS TO
ON and none of them is set on Railway, so a deploy that never mentioned
them runs the lot. From `/health`:

| Worker | Switch (default) | State | Passes |
|---|---|---|---|
| `autonomous_worker` | `AUTONOMOUS_ENGINE` (**on**) | HEALTHY | 1,579 |
| `patterns_worker` | `AUTONOMOUS_PATTERNS` (**on**) | HEALTHY | 16 |
| `learning_worker` | `LEARNING` (**on**) | HEALTHY | 278 |
| `agent_worker` | `AGENT_ENABLED` (off) | ~~HEALTHY~~ | **DELETED** |

`AGENT_ENABLED` was the one that defaults OFF, and it reported enabled —
so it had been switched on deliberately at some point. **It was deleted
entire on 2026-09-30**: the package, its dashboard API, its two pages, its
two alert categories and its four tables. Remove `AGENT_ENABLED` from
Railway; nothing reads it now.

**What is off is the OUTPUT, not the work.** `autonomous.alerts_open` is
False (`AUTONOMOUS_ALERTS` unset), 0 of 70
patterns are ACTIVE, and no alert reads a learning model. So the system
looks off from Telegram and from every card, which is exactly why it was
remembered as off. It is reading, investigating and writing all day.

**What that costs.** Of the fourteen largest tables, the AI's six hold
6,157,133 of 8,437,263 rows — about 73%:

```
learning_outcomes        2,834,104     deployments      829,697  <- the radar's fuel
autonomous_checkpoints   2,051,835     api_usage        525,911
learning_features          796,879     transactions     359,019
autonomous_events          262,672     token_transfers  196,876
learning_examples          117,237     trades           136,559
autonomous_investigations   94,406     funding_edges    127,907
```

`autonomous_checkpoints` is the table `data/retention.py` was written to
prune, and the volume it filled is the volume that broke tracking.

**Turning it off would not touch the radar.** Verified, not assumed:
`services/radar.py`, `data/universe.py` and `services/wallet_alpha.py`
import nothing from `autonomous/`, `learning/` or `patterns/`;
the `deployments` feed the radar reads is written by `deploy_worker`
through `data/deploy_store.py`, which has no AI switch in it. The one
real coupling is the other way: `learning`'s `build:event` job reads
autonomous events, so stopping the engine starves part of learning —
which matters only if learning is meant to stay on.

**Not changed without a decision.** These are Railway environment
variables and the choice of how much of it to keep is the owner's.

## QUEUED — in the order I would do them

### 1. Live proof (§82, §83, §86, §87) — needs wallets imported
The engine cannot demonstrate anything without a universe, and §4 forbids
inheriting the old 89. Import a few hundred wallets
(`wallet_import.import_wallets`, or the dashboard once it exists) and let
the loop run. Then §82's 23 points become answerable one by one.

### 2. Resolve the TRACKED_WALLET_BUY overlap (§31)
The last alert category. `ALERT_OWNERSHIP.md` gives three routes; option 1
(one card, better) needs a parity test on real traffic before the legacy
path is suppressed. Everything else already dispatches.

### 3. `/watchlist` and `/scan` presentation (§13, §14, §15)
`/watch` is wired. `wallet_alpha.describe` composes the detail and
`/admin/api/product/tokens/{chain}/{token}` serves it — what remains is
the Telegram rendering for `/watchlist` and the `/scan` double-check
section.

### 4. A universe that carries holders (§16)
Radar's presets support a holder floor and `run_once` names any preset
that cannot fire for want of one. The `deployments` feed has no holder
count, so those presets are honest but barren until a source is added.

### 5. Remaining typing and signals (§26, §27, §28)
Token type, wallet specialisation, mid/long-term signal states. Nothing
computes a mid-term state yet, and `NOT_WIRED` says so.

### 6. Ops registration (§69)
Register `wallet_alpha_worker` with the existing supervisor so a dead
worker is restarted and a stalled queue recovered. Do not build a second
supervisor.

### 7. Product read layer (§44)
`/admin/api/product/*` endpoints composing existing services, so one card
needs one request. The matrix in `API_USAGE_MATRIX.md` is the input: 73
endpoints have no caller, and consolidation is what makes it safe to
retire any of them.

### 8. The Next.js dashboard (§34–52) — the largest single item
**Not started.** Seven workspaces, a cache layer, navigation, performance
measured before AND after (§45 — "do not claim faster without
measurements"), responsive at 375/768/1280/1536, and browser QA (§68).
Build at `dashboard/web-next/`; keep the Vite dashboard as the rollback
path and retire it only after parity (§43, §61).

### 9. Cleanup and acceptance (§59–64, §66, §67, §88)
Deployment topology, old-space cleanup, the final §88 report with real
numbers.

---

## Rules learned the hard way in this phase

- **`config` must be reloaded before `data/engine`** in any test sandbox.
  `SQLITE_PATH` is computed at import from `config.DATA_DIR`, which itself
  reads the environment at import — reloading the engine alone silently
  reopens the PREVIOUS test's database.
- **`window` and `rank` are reserved in Postgres.** They are `span` and
  `buy_rank` here.
- **Counts default to 0; rates stay NULL.** "Unknown is not zero" applied
  correctly rather than uniformly — a win rate of 0.0 over no sample claims
  the wallet never wins.
- **`audit.render.fit` takes LINES, not a joined string.** Handing it a
  string makes it iterate characters.
- **`audit.market.market_for` is `async (client, mint)`** — no chain
  argument. Getting this wrong fails only on the path that runs.
- **The engine returns decisions and sends nothing.** Delivery belongs to
  whoever owns the category.

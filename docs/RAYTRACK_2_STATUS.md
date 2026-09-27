# RayTrack 2.0 — what is done, what is queued, how to resume

The Phase 8 specification, tracked against reality. Update this file as
sections land; it is the resume point for any session that picks this up.

**Objective:** `RAYTRACK_OBJECTIVE.md`.
**Alert ownership:** `ALERT_OWNERSHIP.md`.
**API matrix:** `API_USAGE_MATRIX.md`.
**Component matrix:** `PHASE8_COMPONENT_MATRIX.md`.

---

## THE BLOCKER — read this first

Production's volume is **full at 0 bytes**, and it is not a capacity
problem any more, it is a deadlock:

```
schema_version  39   (the code expects 40)
tables         104   (the 10 wallet-first tables are ABSENT)
disk           0.0 MB free | FULL
rescue         drop:OperationalError, truncate:OperationalError
```

Freeing space in SQLite is a transaction, and a transaction needs journal
room. There is none. **Both `DROP TABLE` and `DELETE` were refused on
production** — so nothing in this repository can dig the store out. It has
to come from outside: grow the volume, or remove a file.

**Everything below marked VERIFIED is proven against temporary stores
only.** Section 82 explicitly refuses that as evidence of the product
working, and section 83 says not to manufacture a production result. So
nothing here claims to be live except what `/health` actually reports.

### When the volume is fixed, in order

1. Boot. Retention drains ~1.9M `autonomous_checkpoints` on the first
   worker pass (21 days, newest 3 per investigation kept).
2. `migrate()` creates the 10 tables and stamps schema 40. Confirm on
   `/health`: `store.schema_version == 40`.
3. Optional: a `VACUUM` to return the freed pages to the filesystem. Not
   automatic — it locks the database for minutes on a 4.3GB file.
4. Import wallets (`wallet_import.import_wallets`) — the loop does nothing
   without a universe, and section 4 forbids inheriting the old 89.
5. Then, and only then, section 83's live proof becomes answerable.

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

## QUEUED — in the order I would do them

### 1. Unblock and prove (§82, §83, §86, §87) — needs the volume
The 23-point success test and the live-data acceptance list. Nothing else
in this queue is worth doing before the engine has run once on real data.
Report before/after disk figures from `/health`, which already has them.

### 2. Wire `/watch`, `/watchlist`, `/scan` (§12, §13, §14, §15)
`wallet_alpha.watch_manually` and `wallet_alpha.describe` exist and are
tested; `commands.py` still uses the old path. `/watchlist` must keep
meaning TOKENS. The §12 double-check list should call existing services,
not query providers separately.

### 3. DEX Radar (§16, §17)
Tables exist (`radar_presets`, `radar_candidates`) with no engine. The
funnel is the design: cheap filter → candidate → light observation, and
escalation only on evidence. **It must never provider-spray** — that is
the failure the whole funnel exists to prevent.

### 4. Alert producers (§29, §31, §75–80)
The categories are DECLARED and compute correctly. Before wiring any
producer, resolve the one real overlap in `ALERT_OWNERSHIP.md`:
`TRACKED_WALLET_BUY` vs `WHALE_BUY` on the same trade. Option 3 (disjoint
by construction) is safest; option 1 (one card, better) needs a parity test
on real traffic first. **Two cards per buy trains the operator to mute the
channel.**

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

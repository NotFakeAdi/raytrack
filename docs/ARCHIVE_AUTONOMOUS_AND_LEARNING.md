# ARCHIVE — Autonomous engine, pattern layer, learning layer

**Status: RETIRED. Nothing described here runs.** No worker starts these
subsystems, no route serves them, no page shows them, no table stores them.
This file is the only thing left, and it exists so the work can be rebuilt
rather than re-derived. Read it before proposing to bring any of it back --
most of what follows is not code but the measurements and the bugs that
decided each rule, which are the expensive part.

Retired together in one release, the same way the DEX Radar and deployment
tracking were (`docs/ARCHIVE_RADAR_AND_DEPLOYMENT_TRACKING.md`).

---

## Why they were retired

`docs/RAYTRACK_OBJECTIVE.md` names "a second AI brain" as a thing this
product is NOT. RayTrack is wallet-first: track useful wallets, auto-watch
what they buy, measure outcomes, excavate winners' early buyers, promote the
wallets that repeat. These three subsystems sat beside that loop, could not
reach an alert by design, and cost the volume:

- Between two production `/health` reads hours apart, with the product
  ingesting normally: `learning_outcomes` 2,834,104 -> 3,101,336
  (+267,232), `autonomous_checkpoints` 2,051,835 -> 2,253,240 (+201,405),
  `learning_features` +76,874. Into a volume that had already hit 100%.
- On 2026-09-27 Railway's 4.4GB volume filled and EVERY write failed; the
  owner saw "Tracking could not be saved." The two tables that filled it
  were `autonomous_checkpoints` (1.95M rows of JSON snapshots) and
  `learning_outcomes` (2.69M) -- neither had any bound.
- All three defaulted ON until 2026-09-30, then OFF. Off, they were ~19,400
  lines of Python (autonomous ~5,100, patterns ~3,700, learning ~10,700),
  three routers, 28 dashboard pages and 24 tables that only had to be kept
  passing tests.
- No engine finding ever reached a person (`AUTONOMOUS_ALERTS` stayed off),
  no pattern was ever promoted to ACTIVE in production, and no model could
  reach anything above ACTIVE_SHADOW.

---

## What was deliberately kept

- **`data/cursors.py`** (was `autonomous/patterns/ledger.py :: cursor/advance`)
  and the **`pattern_cursors` table, name unchanged**. It holds the live
  `relations:funding` and `funding:flags` cursors that
  `services/wallet_intel.py` resumes from, and the `nansen:*` cadence stamps.
  Dropping or renaming it would reset both cursors: a full rebuild of the
  relationship graph and a re-read of every funding edge.
- **The Data Foundation page** (`/admin/foundation`, was `patterns/foundation`)
  and its reads: `wallet_intel.graph_health / timing_health / outcome_health
  / foundation`, served at `GET /admin/api/intel/foundation`; the forced
  repairs `POST /admin/api/intel/repair/funding-flags` and
  `/intel/repair/relationships` (were `/admin/api/patterns/repair/*`). The
  universe and investigation-queue panels went with the engine.
- **The data foundation itself** -- `repo.service_flags`,
  `repo.reconcile_funding_flags`, `wallet_intel.reconcile_funding_pass`,
  `derive_funding_relationships`, the observation-time columns. Their
  lessons moved to `.claude/rules/intel.md`.
- **Nansen** (paid, OFF by default) minus the learning-only parts:
  `nansen/caselab.py`, `nansen/evidence.py`, `pit.usable_for_training`,
  `enrich.BY_LEARNING` / `BY_CASE`, and `POST /admin/api/nansen/caselab/*`.
  `pit.as_of_for`, `pit.stamp` and the day-before anchoring stay.
- **`"autonomous"` in `query_service.NON_WALLET_ALERT_TYPES`.** Historical
  `alerts` rows with that type still exist; dropping the name would fold
  them into the wallet count.
- **`ops/`**, minus the AUTONOMOUS and LEARNING families, the categories only
  these subsystems could emit (CLUSTER_FORMING, STRONG_COORDINATION,
  UNUSUAL_FUNDING, LIQUIDITY_ANOMALY, BEHAVIOUR_CHANGE, HIGH_INTEREST_SIGNAL,
  OUTCOME_UPDATE, FAVORABLE_EVIDENCE, MODEL_READY, MODEL_SHADOW, DRIFT,
  DATASET_READY), the autonomous and scan-assessment producers, the
  `expire_engine_leases` playbook and the three workers' registry entries.
  `contract.DEFAULT_OFF_FAMILIES` is now empty; the mechanism stays.

The 24 tables are in `schema.DROPPED_TABLES`; `retention.drop_retired_tables`
runs FIRST in `retention.run_all` and drops them from the live volume (a DROP
unlinks a page tree, which a full store can do and a batched DELETE cannot).
`retention.emergency_drop_checkpoints`, `prune_checkpoints`,
`prune_learning_outcomes` and `retire_shadow_data` went with them.

### Environment variables that are now dead

Remove from Railway; nothing reads them:
`AUTONOMOUS_ENGINE`, `AUTONOMOUS_ALERTS`, `AUTONOMOUS_PATTERNS`,
`AUTONOMOUS_POLL_S`, `AUTONOMOUS_PASS_BUDGET_S`, `AUTONOMOUS_SWEEP_ROWS`,
`AUTONOMOUS_MIN_LIQ_USD`, `AUTONOMOUS_BUYERS_PER_LOOK`,
`AUTONOMOUS_WATCHERS_PER_PASS`, `AUTONOMOUS_TRIAGE_PER_PASS`,
`AUTONOMOUS_TRIAGE_MAX_AGE_S`, `AUTONOMOUS_PROMOTIONS_PER_PASS`,
`AUTONOMOUS_INVESTIGATIONS_PER_PASS`, `AUTONOMOUS_EXPIRE_PER_PASS`,
`AUTONOMOUS_QUEUE_CEILING`, `AUTONOMOUS_RESERVED_URGENT`,
`AUTONOMOUS_URGENT_PRIORITY`, `AUTONOMOUS_INV_BUDGET`,
`AUTONOMOUS_INV_DUE_LIMIT`, `AUTONOMOUS_INV_LEASE_S`,
`AUTONOMOUS_INV_MAX_ATTEMPTS`, `AUTONOMOUS_INV_MIN_REVISIT_S`,
`AUTONOMOUS_INV_MAX_REVISIT_S`, `AUTONOMOUS_INV_STALE_S`,
`PATTERNS_POLL_S`, `PATTERNS_PASS_BUDGET_S`, `PATTERNS_MINE_S`,
`PATTERNS_MINE_WINDOW_S`, `PATTERNS_VALIDATE_S`, `PATTERNS_OUTCOMES_S`,
`PATTERNS_ARCHETYPES_S`, `PATTERNS_ANOMALIES_S`, `PATTERNS_DECAY_S`,
`LEARNING`, `LEARNING_AUTOTRAIN`, `MODEL_PROMOTION`, `ACTIVE_PRODUCTION`.

---

## PART 1 — THE AUTONOMOUS ENGINE (`autonomous/`)

    stored facts -> WATCHERS -> canonical EVENTS -> TRIAGE -> INVESTIGATIONS
                 -> DECISION (five axes) -> ALERT_SINK (app.py) -> owner DM

| Module | Owned |
|---|---|
| `contract.py` | The vocabulary: watcher kinds/states, event types, reasons, investigation states, data states |
| `watchers.py` | `autonomous_watchers`: what the machine looks at and when (`sys:wallets`, `sys:funding`, `sys:behaviour`, ...) |
| `runners.py` | One runner per watcher KIND, signature `(watcher_row, page_size)`: stored facts in, events out |
| `events.py` | `autonomous_events`: one row per FACT, keyed by a deterministic `event_key` |
| `facts.py` | One coalescing cache of store reads per pass (cap 4,000) |
| `investigations.py` | `autonomous_investigations` + `autonomous_checkpoints`: the queue, leases, snapshots, expiry |
| `decisions.py` | Evidence to a verdict on five axes (interest, risk, evidence, confidence, coverage) -- never one score |
| `engine.py` | The pass: watchers, triage, promotion, investigation; `ALERT_SINK`; `SELF_BOOKING` |
| `dashboard/autonomous_api.py`, 8 `Autonomous*.tsx` pages | Control room, watchers, events, investigations, signals, health |

**It read only tables the pipeline already fills** (`trades`,
`funding_edges`, `token_performance_snapshots`, `wallet_relationships`,
`wallet_clusters`, `alert_performance`) and imported no HTTP client or
provider -- a test asserted it -- so it never competed with the backfill for
a rate limit. Measured on a seeded store: ~11 ms and 372 queries per pass
with every watcher due under a burst of 40 deployments and 400 trades; ~1 ms
when nothing was due.

### Lessons that cost a pass each

- **One row, one runner, one cursor.** The ENGINE books the watcher row via
  `watchers.touch`; a runner writing its own cursor is a second writer of one
  fact. The one exception (the pool watcher, self-booking its sweep) had to
  be listed explicitly in `SELF_BOOKING`.
- **The priority directions were OPPOSITE.** `events.pending` and
  `investigations.due` order DESC (higher = urgent); `watchers.due` orders
  ASC (1 = urgent, following `wallet_backfills`). Written with the watcher's
  direction, every runner sorted its most interesting event to the BACK of
  triage -- invisible in a small store, total in a busy one.
- **A cursor may only move when the write landed.** `events.record_many` is
  `@safe`, so a refused write returns zeros -- identical to "every event was
  already known". `runners._write` checked `new + repeat + rejected ==
  batch size` and gated every cursor move on it.
- **A truthy dict is not a fact.** A `wallets` row full of NULLs is truthy;
  `if not wfacts` counted a wallet merely recorded as one looked at and
  dismissed. `_says_anything` asked whether the row established worth,
  first-seen or last-seen; `unknown` and `skipped` were counted apart.
- **Exchanges.** An edge flagged `is_exchange=1` only because its RECIPIENT
  was an exchange is still a real funding edge; a NAMED exchange source is
  not; a funder of hundreds of wallets is infrastructure by behaviour
  (`SERVICE_FAN_OUT`). Three gates because they catch different things.
- **Behaviour is a departure from the entity's OWN baseline.** $40k is
  routine for one wallet and the event of a lifetime for another; below
  `MIN_HISTORY_SAMPLE` there is no baseline, reported as unknown, not normal.
- **The sink.** Recording went through `repo.record_alert` with the trigger
  figures under the payload's OWN names (`trigger_price`, not `price_usd`) --
  read under the wrong names they stored NULL and every horizon would have
  "matured" measuring nothing. Only the owner was messaged (no room
  subscribed), one card per subject per six hours, and `AUTONOMOUS_ALERTS`
  stayed separate from `AUTONOMOUS_ENGINE`: the engine earning an alert and
  the bot sending an unasked message are different decisions.
- **Checkpoints need the newest TWO per investigation.** `changed_since`
  compares the latest two snapshots and calls one INSUFFICIENT_DATA, so a
  plain age cutoff deletes exactly the set the next check needs.
- **Expiry has to look at the looked-at rows.** `claim()` stamps
  `started_at` permanently, so `started_at IS NULL` could never expire an
  investigation the engine had opened -- which is the backlog that grew.
- **A pass with no new events reports `busy=False`.** Counting steady-state
  "looks" as busy produced a hot loop.

---

## PART 2 — THE PATTERN LAYER (`autonomous/patterns/`)

Research only: read canonical facts, find combinations that recur, measure
what happened after them against a baseline, publish with the sample
attached. It alerted nobody and changed no threshold.

| Module | Owned |
|---|---|
| `features.py` | Moments from `alert_intel` (the one table frozen at alert time), outcomes joined from `alert_performance` |
| `mining.py` | Combinations that recur, measured against other ALERTS |
| `validation.py` | Re-measure on the HOLDOUT half; promote/retire (operator only) |
| `ledger.py` | `patterns` (versioned) + `pattern_observations` + the cursor now in `data/cursors.py` |
| `archetypes.py`, `anomalies.py`, `similarity.py` | Population traits, departures from an entity's own history, nearest cases |
| `universe.py` | Labels for what the bot already recorded (ALERTED, FILTERED_*, WATCHING, ...) -- derived, never a second table |
| `dashboard/patterns_api.py`, 7 `Pattern*.tsx` pages | Overview, list, detail, candidates, archetypes, anomalies, foundation |

Lifecycle: DISCOVERED -> CANDIDATE -> VALIDATING -> VALIDATED -> ACTIVE, no
skipping (`TRANSITIONS` refused and named the move). A material change
(lift moving >= 25%, or crossing ACTIVE) closed the row and opened a new
version, so "what did we believe in September" stayed answerable.

### Lessons

- **No lookahead, and the sources are chosen for it.** NEVER read as a
  historical feature: `wallets.worth_usd`, `wallet_profiles`, `positions`
  (upserted in place = today's answer); `alerts.ath_price` /
  `peak_roi_pct` / `max_drawdown_pct` (outcomes stored ON the alert row --
  never `SELECT a.*`); `wallet_relationships.evidence` (spans the whole
  window); `wallets.discovery_value` and `intel/trust.py` (computed FROM
  outcomes). `intel/profile.py` has no `ts` bound at all.
- **Split the holdout by ENTITY, never by observation.** Hashing the
  observation scatters one prolific wallet across both halves and the
  "independent" number restates it. `split_for(chain, entity_id)`.
- **The alert ledger fans out.** One buy sent to five rooms is five `alerts`
  rows with one outcome; de-duplicate on `COALESCE(watch_event_id, -id)` or
  a popular token is weighted by its popularity.
- **The baseline is other ALERTS, not the market**, and every figure said so.
- **Deduplicate on MOMENTS** `(chain, entity_id, as_of)`, not observation
  keys: two patterns over identical moments overlapped at zero and one
  finding became 377 rows on the fixture.
- **A decile needs a tail.** When most entities share a value the 90th
  percentile equals the median and a "trait" goes to everybody.
- **A chain-agnostic pattern (`chain IS NULL`) applies to every chain** --
  one `_chain_sql` for `live`, `page` and `count`, or the list a person
  reviews disagrees with the list the engine acts on.
- **A pager over several statuses must put the set in the WHERE** -- merging
  per-status top-N in Python left every page past the third empty.
- **An immature horizon is not a bad result:** MATURE / NOT_MATURE /
  PARTIAL / UNAVAILABLE / NOT_COMPUTED.

---

## PART 3 — THE LEARNING LAYER (`learning/`)

    OBSERVATION -> FEATURES KNOWN AT T0 -> DECISION -> wait -> OUTCOME
                -> MATURITY -> TRAINING EXAMPLE -> DATASET -> MODEL
                -> EVALUATION -> (operator) PROMOTION, highest = ACTIVE_SHADOW

Each stage wrote its own table and never rewrote an earlier one.

| Module | Owned |
|---|---|
| `contract.py` | Vocabulary, switches, `no_alert_path()` (highest reachable stage ACTIVE_SHADOW) |
| `cutoff.py` | THE point-in-time gate: `SOURCES` registry; refused tables named with reasons |
| `dataset.py`, `features.py`, `sources.py` | Examples (alert, event and scan populations) and six feature families at an explicit cutoff |
| `outcomes.py` | The only module allowed past T0 |
| `splits.py` | TIME / ENTITY / COMBINED; COMBINED is a purge |
| `models.py`, `training.py`, `evaluation.py` | Baselines, shadow predictions, metrics with denominators |
| `scan.py`, `validate.py`, `cases.py` | Nine-axis shadow reading of a scan; outcome distributions; the Case Lab |
| `datasets.py`, `candidates.py`, `replay.py`, `drift.py`, `promotion.py`, `lifecycle.py` | Phase 7: frozen dataset versions, candidates on three holdouts, replay, drift, the operator gate |
| `dashboard/learning_api.py`, 13 pages (Learning, Model Lab, Case Lab, Scan Intelligence, ...) | The UI |

### Lessons

- **The cutoff is a query builder, not a convention.** A feature builder
  never wrote its own time clause; adding a table to `SOURCES` was the only
  way to make it readable as-of. `cluster_members` had no timestamp at all
  (hence `observed_at`, which survives).
- **Two worlds.** MARKET bounds on chain time; KNOWLEDGE bounds on when THIS
  bot stored the row -- a backfilled trade has the two months apart. A trade
  with no `observed_ts` is EXCLUDED from KNOWLEDGE, never dated from `ts`,
  and the excluded count travels with the answer.
- **Outcomes: strictly after T0, within a quarter-window tolerance.** "The
  newest price at or before T0+h" returns the T0 reading when nothing was
  recorded in between and computes a confident 0.0% meaning "we never looked
  again". UNAVAILABLE stays in the dataset (dropping unquotable tokens
  conditions every rate on still being quotable). A mature outcome is never
  recomputed. Read the forward window ONCE (the per-horizon version cost
  100 ms an example re-reading the same rows 24 times). Outcome writes are
  batched and change-only.
- **The split is a PURGE.** Taking the stricter of entity and time labels
  gives healthy counts and a contaminated holdout; COMBINED keeps only rows
  where both agree (about half) and reports `entities_on_both_sides`.
- **Refusing to fit is the usual result, and it is a row.** A one-class
  target fitted F1 1.00 on all three splits. A refused model has no
  parameters and must not predict.
- **Build-time verdicts still need their stamps** (`matured_ts`), or the
  pass re-reads the same rows forever. `engine.execute` returns True for an
  `ON CONFLICT DO NOTHING` that wrote nothing -- count what is there.
- **Fixtures must set `observed_ts` unconditionally**, or every fixture
  trade looks learned today and the KNOWLEDGE world has no history.
- **A scan's T0 is `finished_at`; an unfinished scan has NO T0** (the
  writer refuses it rather than storing a zero). The scan is about the
  TOKEN, so the holdout entity is the contract.
- **Nine axes, never one score; an UNKNOWN axis lowers coverage, it is not
  evidence against.** Three axes read UNKNOWN on every scan for a release
  without erroring: EARLY_ENTRY read a wallet-level score instead of the
  scan's own per-holder entry, and FUNDING/COORDINATION were computed for
  the DEPLOYER while describing the holders.
- **An assessment is written once per version** and evaluations are separate
  rows; versions are never pooled; groups under 20 are reported, never
  compared; no report may say "accuracy", "causes" or "predicts".
- **A case label is a CLAIM, never a feature**: TRAINABLE only when a real
  observation PREDATES the label. Validate a chain against the LIST, not
  `chains.get` (which falls back to Solana); base58 excludes 0, O, I, l.
- **Phase 7.** A dataset version is a TABLE keyed on a hash of its
  definition; all three splits frozen together; `learning_evaluations`
  UNIQUE on (model, split, horizon) needed `HOLDOUT:TIME/ENTITY/COMBINED`
  or three holdouts overwrote each other. `set_status`'s third argument
  landed in `refused_why`, which disabled the model it was annotating. A
  model's `training_cutoff` is the last moment it SAW. Every `@safe` default
  in the gate said `ok: False`. `operator_review` can never PASS from data.
  A shadow figure must be able to say it was not fitted on the row (read the
  FROZEN split, never `learning_examples.split`, which is rewritten).

---

## What it would take to rebuild

1. **A bound per table, written the same day the table is.** Both tables
   that filled the volume had none. Write the cap in `data/retention.py`
   first, and put any snapshot table under the newest-N-per-parent rule.
2. **Default OFF, and a separate switch for anything that speaks.** Engine
   on and alerts on were two different decisions and stayed so.
3. **Read only what the pipeline already stores, call no provider**, and
   assert both in a test before the first runner exists.
4. **Keep `pattern_cursors` (via `data/cursors.py`) as the cursor store.**
   It is live; reuse it rather than adding a second one.
5. **The point-in-time rules above are not re-derivable from documentation.**
   Every one came from a number that looked good and was wrong.
6. **Ask what alert it would change before building it.** None of these
   three could reach an alert, by design; that made them safe, and it also
   made them storage with tests.

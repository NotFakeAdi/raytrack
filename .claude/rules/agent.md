---
paths:
  - "agent/**/*.py"
  - "dashboard/agent_api.py"
---

# The investigation agent (phase 6)

`agent/` is a THIN ORCHESTRATOR over things this repo already computes. It
owns no intelligence: the weighing is `autonomous.decisions.assess`, the
same assessor the engine has used since Phase 3. A second implementation of
"is this wallet any good" would disagree with the first within a month, and
the one nobody was watching would be the one in production.

**Two switches.** `AGENT_ENABLED=1` turns it on; `AGENT_MODE` says what it
does. Default DISABLED, and a mode set without the switch does nothing —
somebody setting `AGENT_MODE=CONTROLLED` to read the code must not thereby
start it.

| Mode | What it may do |
|---|---|
| DISABLED | nothing. The pass returns immediately |
| SHADOW | investigate and store. No alert, no suppression |
| MANUAL | only what an operator asks for |
| CONTROLLED | may additionally write an ALERT_CANDIDATE row, which waits for the existing gate |

## The shape

```
event/scan → context → cheap triage → WHICH GAPS MATTER → targeted tools
           → cross-check → assess (the engine's) → self-check → stop
```

Step 3 is the one that keeps it cheap. A gap is only a gap if filling it
could move the reading; "everything not yet fetched" makes the targeted step
a second round of fetching everything.

## The rules

- **`budget.Run.call` is the ONLY place a tool is called.** It is also the
  authorisation check (§31 — the registry is the boundary) and the
  deduplicator. Budgets enforced in three places are obeyed in two.
- **Provider and Nansen ceilings default to ZERO.** A default investigation
  reads stored rows and spends nothing; a test asserts it with the socket
  constructor removed.
- **A tool returns FACTS.** Subject, value, source, record, two clocks, a
  data state, a sample. Prose cannot be checked: a sentence saying the
  deployer shipped four tokens is indistinguishable from an invented one.
- **UNKNOWN is its own column.** It never reaches `adverse`, and the
  self-check fails fatally if it does.
- **A tool that cannot honour a reference time says so** (`point_in_time:
  False`) and marks its facts `current_only`. The self-check then refuses
  them for a historical investigation — `wallets` and the market block are
  mutated in place and describe today however they are asked for.
- **A fatal self-check DEGRADES the decision** to BLOCKED or
  INSUFFICIENT_EVIDENCE. A checklist whose failures are logged and ignored
  is worse than none: twelve green ticks read as assurance.
- **A shadow model output is never a chance of anything.** `get_model_
  predictions` says so on every fact, and a summary that states one as a
  probability fails a fatal check.
- **Conflicts are carried.** No winner column. `NOT_COMPARABLE` when the
  two sources answer different questions, `UNRESOLVED` when they do not.
- **One funding hop.** Two hops through a service reaches most of a chain.
  A source with fan-out ≥ 500 is dropped before any relationship is read
  from it, and the drop is counted on the fact.
- **The tool reads only rows where the subject was the DESTINATION**, so a
  wallet cashing OUT to an exchange can never appear as one funded BY it —
  the bug `repo.service_flags` was fixed for, held at this layer too.

## Traps

- **`_doc(note, /, **fields)` — the slash is load-bearing.** `worker.health()`
  carries a `note` of its own; without positional-only, Python binds it
  twice and the route 500s during argument binding, before any body could
  pop it. Neither the typecheck nor the build sees it. The Nansen router
  needed the same fix.
- **Column names are checked against the table, not guessed from the
  neighbours.** `token_performance_snapshots` uses `ts`, not `observed_at`;
  `learning_cases` uses `annotation`, not `note`; there is no `wallets.label`
  (that is `wallet_classifications`, with a SOURCE on it). `@safe` turns each
  of these into an UNKNOWN fact rather than a crash, which is correct and
  also means a wrong name is invisible unless something looks.
- **`learning_predictions` needs `model_id`, `feature_version` and
  `dataset_version`.** A fixture missing them fails NOT NULL.
- **Every `engine.query` here has a LIMIT or a GROUP BY.** A test scans for
  it; an unbounded read is one a later change makes enormous silently.
- **The agent reads `learning_predictions`** — deliberately, and the Phase-4
  isolation test was widened to allow exactly `agent/tools.py`. What it may
  not do is WRITE one or act on one, and that is what the test now asserts.

## Phase 6.1: what "historical" actually required

**`_assess` used to read the database.** It called
`autonomous.engine._evidence`, which has no reference time at all — so an
investigation could gather point-in-time facts for T0 with great care and
then weigh them against today's market, today's deployer count and today's
buyers. The evidence page was historical; the decision was current, and
nothing in the output showed it.

`plan._evidence_from_facts` now builds the assessor's input from the facts
on the record, so `decisions.assess` reads nothing and the decision is a
**pure function of the evidence**: the same facts always give the same
verdict, and a reader can reconstruct it. Two exclusions:

- `outcome_only` facts are dropped in every investigation. They are
  measured after the moment and are future information by construction.
- `current_only` facts are dropped from a **historical** one. They describe
  now. They stay on the record, marked, so the gap is visible.

`now` passed to `assess` is the REFERENCE time, not the wall clock —
`_state_of` marks a reading STALE at 15 minutes, and the question worth
asking of a historical run is whether its readings were fresh *then*.

**The knowledge bound per surface:**

| Surface | Bound | Note |
|---|---|---|
| deployments | `detected_at` | NOT NULL, so every row can be placed. Chain time (`deployed_at`) is the wrong bound: a token shipped before T0 but detected after was not known |
| learning_cases | `annotated_at` | an operator who labelled in June knew things in June |
| tokens | `first_seen` | written once. `symbol`/`supply` are upserted and are `current_only` |
| discovery_wallets | `observed_at` | written while the scan ran; this is the only genuinely PIT buyers source |

**`get_token_buyers` exists because the engine's buyer block reads current
state.** `discovery_wallets` rows carry their own stamp, so they can answer
about a past moment. The rows ride on the fact rather than being counted
here — `decisions._buyers` counts DISTINCT wallets by category, and a count
computed in the tool would be a second implementation of it. The scan
writes `classification`; the assessor reads `category`; one rename, in the
tool.

## The outcome loop

`agent/outcomes.py` turns an investigation into the example-shaped dict
`learning.outcomes.evaluate` already takes — eight horizons, five families,
nothing reimplemented. A second outcome engine would disagree with the
first about what a 24h return is.

- **The decision is immutable.** `_set_status` writes exactly two columns,
  `outcome_status` and `outcome`, and a test asserts it never touches
  `decision`.
- **A MATURE evaluation is immutable**, guarded in the SQL as well as the
  caller — a check that lives only in the caller is one a caller can skip.
- **There is no RIGHT or WRONG.** That needs a decision rule nobody has
  stated: what return vindicates a WATCH, over what horizon, against what
  baseline? `report()` gives distributions with samples and denominators,
  and NOT_MATURE / UNAVAILABLE stay in the denominator — dropping them
  would condition every figure on the token still being quotable.
- `NOT_EVALUABLE` is its own state, distinct from a failure.

**Trap: `PK_` plus a composite `PRIMARY KEY` is two primary keys** and
SQLite refuses the table outright. `agent_evaluations` has no surrogate id;
the composite key IS the identity. `migrate.setup()` reported it in its
errors list — check that list when a new table does not appear.

## What an independent audit found that I did not

A six-reader fan-out over the Phase 6 surfaces, each finding then given to
a verifier told to refute it. 33 survived. The ones worth remembering:

- **Three tools had never returned a value.** `engine._market_block`
  returns `mcap_usd`; the tool read `mcap`. `_deployer_block` returns
  `address`; the tool read `deployer`. Nothing raised — `dict.get` for a
  missing key is a None, not an error — so `@safe` had nothing to catch and
  every market and deployer fact was UNKNOWN from the day it shipped. The
  symptom is a page of dashes on a full store, which is exactly what an
  empty store looks like. **When a whole column is UNKNOWN, diff the
  producer's return against the consumer's `.get`.**
- **`funding_edges` was bounded on `ts`** (chain time) while SELECTing
  `first_observed` and never using it, so a backfill walked into every
  historical reading — and neither fatal check could see it, because the
  tool set neither `knowledge_ts` nor `current_only`.
- **The fan-out cut used TODAY's fan-out.** Over-excluding is not
  conservative: `infrastructure_as_coordination` is FATAL, so dropping a
  genuine funder withdraws the whole reading. It is bounded now — and it is
  the ONE place an unstamped row is *included*, because this count decides
  whether to DISCARD a funder, so over-counting declines a relationship
  while under-counting invents one.
- **`deployer_prior_launches` was bounded and its STATE was not.** The
  state read `AVAILABLE if total else UNKNOWN` where `total` is today's
  count, so six new deployments next month flipped a past fact from UNKNOWN
  to AVAILABLE and moved a historical investigation's coverage. **Bounding
  the number is half the job; the state around it is the other half.**
- **`predicted_at`, not `reference_ts`.** A prediction is ABOUT one moment
  and MADE at another; bounding only on the first let a model that had
  already seen the outcome into a past reading.
- **Two self-checks could never fail.** One read a key nothing has ever
  written; the other fired on the PRESENCE of a current reading rather than
  its use. A check that cannot fail is worse than none: it reads as
  assurance and somebody stops looking. Construct the failing input for
  every check you write.

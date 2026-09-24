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

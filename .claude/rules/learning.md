---
paths:
  - learning/**
  - dashboard/learning_api.py
  - dashboard/web/src/pages/Learning*.tsx
  - tests_learning_fixtures.py
---

# The learning layer (`learning/`)

Point-in-time training examples, outcomes, and shadow baselines. Additive
and isolated: `audit/` imports none of it, no alert path reads it, and
**there is no ACTIVE model state** -- deleting the package would change
nothing the bot says. `LEARNING=0` stops the worker without stopping
anything else.

The pipeline is: OBSERVATION -> FEATURES KNOWN AT T0 -> DECISION -> wait ->
OUTCOME -> MATURITY -> TRAINING EXAMPLE. Each stage writes its own table and
never rewrites an earlier one.

## The cutoff is a query builder, not a convention

A feature builder never writes its own time clause. `learning/cutoff.py`
owns the bound, and `SOURCES` is the registry of what may be read as-of --
adding a table there is the ONLY way to make it readable.

**Refused by name, with the reason.** `wallets`, `wallet_profiles` and
`positions` are upserted in place, so they hold today's answer under a
historical-sounding name and no WHERE clause makes them historical.
`cluster_members` has no timestamp at all. `alert_performance`,
`token_performance` and `wallet_scores` ARE outcomes -- a feature that reads
one is reading the answer. Replay trades through `intel/positions.py`
instead; that is point-in-time by construction.

## The two worlds are not interchangeable

`MARKET` bounds on chain time; `KNOWLEDGE` bounds on when this bot STORED
the row. A backfilled trade has the two months apart, and bounding it on
chain time hands the model a history the bot did not have. KNOWLEDGE is the
default and the only one a live model could be trained on. **A trade with no
`observed_ts` is excluded from KNOWLEDGE, never dated from `ts`** -- and the
count of excluded rows travels with every answer.

## Outcomes look forward; that is why they live apart

`learning/outcomes.py` is the only module allowed past the cutoff. What
keeps it from being a leak is that outcomes are written to their own table
and joined to an example only after its features are frozen.

- **Strictly after T0.** "The newest price at or before T0+h" returns the T0
  reading when nothing was recorded in between, and the return computes as
  exactly 0.0% -- a confident zero meaning "we never looked again".
- **Within a tolerance** (a quarter of the window). A reading four hours
  early cannot answer for 24h; that is PARTIAL.
- **UNAVAILABLE stays in the dataset.** Dropping unquotable tokens
  conditions every rate on the token still being quotable.
- **A mature outcome is never recomputed.** A dataset that drifts under a
  model trained on it cannot be reproduced.
- **`Series` reads the forward window ONCE** -- readings, trades, buyers and
  the position replay. The per-horizon version cost 100ms an example and it
  was the same rows twenty-four times.

## The split is a PURGE, and the obvious version is wrong

Taking the stricter of the entity and time labels produces healthy counts
and a contaminated holdout: an entity assigned TRAIN by hash still has its
LATE observations pushed into the holdout by the date rule. COMBINED keeps
an example only where both rules AGREE and drops the rest, which costs
roughly half the population and is the price of a holdout that is evidence.
`entities_on_both_sides` is the number that proves it; `purged` is reported
because a silent cap reads as full coverage.

## Refusing to fit is the usual result, and it is a row

`enough_to_train` requires the minimums AND both classes. A target where
every example was positive fitted happily and scored F1 1.00 on all three
splits; ROC-AUC was correctly None and nothing else gave it away. A refusal
registers a model row with its counts and `refused_why` -- **a refused model
has no parameters and must not predict** (it raised a KeyError from inside
the arithmetic before `shadow_predict` learned to check).

## Small traps that cost a pass

- **A build-time verdict still needs its stamps.** `_settle` returned early
  for INSUFFICIENT_HISTORY without writing `matured_ts`, so those rows
  matched the outcome pass's filter for ever: every pass re-read the same
  four hundred and the rest of the dataset was never measured.
- **`engine.execute` returns True for a statement that RAN.** An
  `ON CONFLICT DO NOTHING` runs perfectly while writing nothing, so counting
  successful statements reported a second prediction pass as having written
  five hundred rows it did not. Read what is already there and count what is
  left.
- **Fixtures must set `observed_ts` unconditionally.** `record_trade` stamps
  it with the CURRENT clock, so `WHERE observed_ts IS NULL` matches nothing
  and every fixture trade looks like something the bot learned today -- in
  the KNOWLEDGE world no example then has any wallet history at all.
- **Outcome writes are batched and change-only.** Forty-four rows per
  example re-upserted every pass until the 7d horizon closes is the same row
  written a hundred times.
- **`learning/` imports `autonomous.patterns` at CALL time only.** The
  shared `pattern_cursors` table is reached through a function-level import;
  a module-level one makes this package load-bearing for that one, and the
  isolation tests forbid it. The maturity words are declared twice on
  purpose and `test_the_two_maturity_vocabularies_have_not_drifted` is the
  one place that checks they agree.

## Scans as a population, and the case lab (phase 4.5)

**`discovery_runs` IS the scan ledger and there is no second one.** Telegram
reaches it through the `audit.command.record_scan` hook, the dashboard calls
`start_run` directly, and `.165` exists because that history had split in two
once already. The learning layer reads those rows on its own cursor --
**there is no hook on the scan path** -- so a scan is never slowed by the
fact that something might learn from it later, and `wallet_discovery.py`
imports nothing from `learning/`. A test asserts both.

**T0 for a scan is `finished_at`.** Everything the scan learned, it had
learned by then; bounding on `started_at` would exclude the scan's own
findings from its own assessment. A run still in flight has no finish stamp
and is excluded rather than dated from its start.

**The scan is about the TOKEN.** The wallets are what was found, not what was
asked about, so the entity for the holdout wall is the contract. Splitting on
the wallet would scatter one holder's scan appearances across a wall built
for tokens.

**Nine axes, never one score.** `learning/scan.py` reads what the scan
already froze (`token_context`, and `discovery_wallets` with its own
`observed_at`) plus the point-in-time families. It recomputes no business
logic -- a second implementation of "is this wallet any good" would disagree
with the first within a month. An UNKNOWN axis is not evidence against the
token; it lowers coverage, which is printed. A reading is capped at CAUTION
or INSUFFICIENT below `MIN_COVERAGE_FOR_A_VERDICT` or
`MIN_WALLETS_FOR_A_VERDICT`, so a scan that saw almost nothing cannot come
back confident either way.

**An assessment is written once per version and never rewritten.** One that
moved after the outcome arrived could not be evidence about what was said
beforehand. A changed rule gets a new `ASSESSMENT_VERSION` and both remain.

**A case label is a CLAIM and never a feature.** `learning_cases` and
`learning_case_links` are absent from the cutoff registry, so a feature
builder cannot read them at all, and a case is TRAINABLE only when a real
observation PREDATES the operator's label -- otherwise the label is
downstream of the record and an example built from it describes the answer.
The other two states are EVALUATION_ONLY and NOT_RECONSTRUCTABLE, and both
stay visible.

**Validate a chain against the LIST, not `chains.get`**, which falls back to
Solana for anything it does not know: `bitcoin,<a Solana address>` imported
cleanly as a Solana case. And base58 excludes `0`, `O`, `I` and `l` -- four
rounds of test fixtures were refused for containing them, correctly, before
anybody suspected the fixtures.

**`ScanDetail.tsx` was already taken** by the room's scan-diff page; the
learning one is `LearningScanDetail.tsx`. Writing over it cost a restore
from git.

---
paths:
  - "autonomous/**/*.py"
  - "dashboard/autonomous_api.py"
---

# The autonomous subsystem

`autonomous/` is beside the bot, not under it. Nothing that existed imports it
at module level, `app.py` reaches it only inside the worker it wraps, and
`AUTONOMOUS_ENGINE=0` makes a pass read nothing and write nothing. A test
asserts all three, because the day one of them stops being true is the day the
newest component in the repo becomes load-bearing for the part that works.

## One row, one runner, one cursor

`engine.RUNNERS` maps a watcher KIND to a runner, every runner has the
signature `(watcher_row, page_size)` and returns the same dict, and the ENGINE
books the row through `watchers.touch`. A runner that wrote its own cursor
would be the second writer of one fact.

`pool_watcher` is the exception and is listed in `engine.SELF_BOOKING`: it
owns `pool/all` and advances that cursor row by row as it sweeps. Touching it
from the engine as well would be exactly the drift the rule prevents.

Phase 1 seeded five per-chain `sys:pool:<chain>` rows that nothing ran. They
were honest about it (`no_runner` counted them) and still wrong: they sat
permanently due with an empty cursor and took a slot each in every due page.
They are retired with a stated reason rather than deleted.

## THE PRIORITY DIRECTIONS ARE OPPOSITE

    events.pending          ORDER BY priority DESC     higher is more urgent
    investigations.due      ORDER BY priority DESC     higher is more urgent
    watchers.due            ORDER BY priority ASC      1 is most urgent

The watcher table follows `wallet_backfills`, where 1 is urgent, so the two
queues sitting next to each other read opposite ways. Written with the
watcher's direction, every runner sorted its most interesting event to the
BACK of the triage queue, and the more interesting the event the further back
it went — invisible in a small store and total in a busy one. Event priority
is `pool_watcher`'s scale: 0 is the floor, about 4 is as urgent as it gets.

## A cursor may only move when the write landed

`events.record_many` is wrapped in `@safe`, so a store that refused the write
returns zeros — identical, to a caller reading `new`, to a page where every
event was already known. Advancing on that loses the rows silently: nothing
re-reads them and no counter goes up. `runners._write` therefore checks that
`new + repeat + rejected` equals the batch size and returns False otherwise,
and every cursor assignment is gated on it. Re-reading a page is free, because
the event key is deterministic; losing one is not.

## Unknown is not ordinary, and a truthy dict is not a fact

A `wallets` row full of NULLs is a truthy dict. Testing `if not wfacts` counted
a wallet the bot had merely recorded the existence of as one it had looked at
and dismissed. `runners._says_anything` asks whether the row establishes any of
worth, first-seen or last-seen; the watcher counts `unknown` and `skipped`
separately so a reader can tell "finding nothing" from "knowing nothing".

Dormancy and freshness follow `wallet_intel.categorise` exactly: no stored
last-activity means no dormancy claim at all, and a history that was not read
to the end is never called fresh. The bands themselves belong to
`services/wallet_discovery` and are never restated here.

## What the watchers read, and what they cost

Every runner reads a table the pipeline already fills — `deployments`,
`trades`, `funding_edges`, `token_performance_snapshots`,
`wallet_relationships`, `wallet_clusters`, `alert_performance`. **The package
imports no HTTP client and no provider**, which is what stops autonomous work
competing with the wallet backfill for a rate limit, and a test asserts it.

`facts` is one coalescing cache per pass, cleared by `engine.pass_once` before
any watcher runs and capped at 4000 entries.

Measured on a seeded store: a pass with every watcher due costs about 11 ms
and 372 queries under a burst of 40 deployments and 400 trades, and about 1 ms
when nothing is due. A pass with no new events and no promotions reports
`busy=False`, so the worker waits the full poll — the phase-1 hot loop came
from counting steady-state `looks` as busy.

## Alerts

The engine decides; it never delivers. `ALERT_SINK` is installed by `app.py`
and is the only door. `AUTONOMOUS_ALERTS` is off by default and separate from
`AUTONOMOUS_ENGINE`, because the engine earning its first alert and the bot
sending its first unasked message are two different decisions.

The sink records through `repo.record_alert` — the same ledger and the same
horizons as every other alert — and the trigger figures must be passed under
the payload's OWN names (`trigger_price`, not `price_usd`). They were read
under the wrong names and stored NULL, which would have made every horizon
mature and measure nothing while looking perfectly healthy.

Only the owner is messaged. No room subscribed to the autonomous engine, so
nothing is sent to one. One card per subject per six hours, on top of the
per-investigation guard, because a re-opened investigation is a second chance
to say the same thing.

The card (`render.autonomous`) is EVENT FIRST: who, the token, what they did,
how much, at what cap, why — then the reasoning. Five axes, never one score.

## The pattern layer (`autonomous/patterns/`)

Research, and nothing more. It reads canonical facts, looks for combinations
that recur, measures what happened after them against a baseline, and
publishes the result with its sample attached. It alerts nobody, changes no
threshold, and owns no fact another module owns.

**No lookahead, and the sources are chosen for it.** `alert_intel` is the
primary universe because it is the one table built to hold what was known AT a
moment -- its schema forbids a column that could name a future fact, and a
test fails if one appears. The outcome is joined from `alert_performance`.
NEVER read as a historical feature: `wallets.worth_usd`, `wallet_profiles`,
`positions` (all upserted in place, so they are today's answer);
`alerts.ath_price`/`peak_roi_pct`/`max_drawdown_pct` (outcomes stored ON the
alert row, which is why `features._ALERT_COLS` names columns and nothing ever
does `SELECT a.*`); `wallet_relationships.evidence` (its token list spans the
whole mining window); `wallets.discovery_value` and `intel/trust.py` (computed
FROM alert outcomes). `intel/profile.py` has no `ts` bound at all.

**The holdout is split by ENTITY, never by observation.** Hashing the
observation scatters one prolific wallet's appearances across both halves, so
a pattern driven by that wallet is "validated" on more of the same wallet and
the independent number is a restatement. `ledger.split_for(chain, entity_id)`.

**A cursor of a rate: the alert ledger fans out.** One buy sent to five rooms
is five `alerts` rows with one outcome. `features.alert_moments` de-duplicates
on `COALESCE(watch_event_id, -id)`, and `features.fan_out` publishes how many
were removed. Without it a popular token's result is weighted by its
popularity, in the pattern rate AND the baseline, by different factors.

**The baseline is other ALERTS, not the market.** `alerts` holds only buys the
judge already passed, and there is no stored universe of the ones it turned
down. Every figure says so; calling it a market baseline would be the most
flattering available lie.

**Deduplicate on MOMENTS, not on observation keys.** `observation_key` hashes
the pattern in, so two patterns over identical moments overlapped at zero and
both survived -- one finding became 377 rows on the fixture. `_moment_id` is
`(chain, entity_id, as_of)`.

**A decile needs a tail.** When most entities share a value the 90th
percentile equals the median, `value >= cut` is true of everybody, and a trait
goes to the whole population while looking like a finding. `archetypes.cutoffs`
emits no cut for a degenerate measure.

**Lifecycle is enforced, not documented.** DISCOVERED -> CANDIDATE ->
VALIDATING -> VALIDATED -> ACTIVE, no skipping; `ledger.TRANSITIONS` refuses
and names the move. Mining stops at CANDIDATE, validation stops at VALIDATED,
and only an admin POST can reach ACTIVE. `ledger.live()` is the single place
that filters to ACTIVE, so nothing that decides can read a candidate.

`AUTONOMOUS_PATTERNS=0` stops the worker without stopping the engine.

## The data foundation (phase 3.5)

**`is_exchange` answers about the SOURCE and only the source.** One flag was
being set when EITHER end was a known service, so an ordinary wallet's
deposit to Binance looked like an exchange-funded wallet, and every reader
that excludes exchange funding threw the row away. `repo.service_flags`
returns the two answers separately: `is_exchange` (src) and
`dst_is_service`. `flags_at` says when they were computed -- a row with NULL
there was written under the old meaning and has not been re-asked yet.

**The repair has to RUN.** `repo.reconcile_funding_flags` is pure (it replays
the allowlist over the two addresses already on the row, inventing nothing),
and `wallet_intel.reconcile_funding_pass` does a bounded slice per worker
pass behind a cursor. It parks at `MAX(id)` when it catches up, because a
repair that cycles re-reads fifty thousand rows every few minutes forever.
The admin route exists for a forced re-run, not as the only way in.

**`wallet_relationships` had no live writer and read zero.** `derive_cotrading`
needs a 4-way conjunction it rarely satisfies, `relations.shared_funder` and
`same_deployer` are reachable only through `relations.between` whose callers
are all in dead `ai/` code, and `derive_clusters` builds clusters straight
from funding without touching the table. `wallet_intel.derive_funding_relationships`
is the writer; `relations.funder_strength` is the ONE curve both it and
`shared_funder` read, so the two cannot drift.

**A funder of a crowd relates nobody.** Above `relations.FUNDER_FAN_OUT_MAX`
the shared source says only that both wallets used the same faucet.

**Observation time is not chain time.** `trades.observed_ts` is stamped when
the row was written; `ts` is when it happened. Backfilled history has the two
far apart, and measuring a feature "as of" `ts` on a backfilled row is
lookahead wearing a timestamp. A row written before `.208` keeps NULL rather
than being defaulted -- unknown is not zero here either.

**The observation universe is DERIVED, never a second table.**
`patterns/universe.py` labels what the bot already recorded: ALERTED,
CONFIRMED_NOT_SENT, WATCHING, INSUFFICIENT_EVIDENCE, the FILTERED_* reasons,
OBSERVED, EXPIRED, IGNORED. Nothing in the vocabulary is called NEGATIVE:
a token filtered for thin liquidity is a decision the bot made, not a bad
outcome it observed, and every row carries `label_is_a_decision` to stop the
next reader treating the two as one. A sent card outranks any earlier refusal.

**An immature horizon is not a bad result.** `contract.maturity` returns
MATURE / NOT_MATURE / PARTIAL / UNAVAILABLE / NOT_COMPUTED. A 24h number for
an alert sent an hour ago is NOT_MATURE, which is not the same as zero.

**Expiry has to look at the looked-at rows.** `claim()` stamps `started_at`
permanently, so the old `started_at IS NULL` filter could never reach an
investigation the engine had once opened -- which is exactly the backlog that
grew. `investigations.expire` has a second pass for them, bounded per call,
and `RESERVED_FOR_URGENT` keeps room at the front of a full queue.

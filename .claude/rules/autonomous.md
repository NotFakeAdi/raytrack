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

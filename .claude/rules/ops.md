---
paths:
  - "ops/**/*.py"
  - "dashboard/ops_api.py"
  - "dashboard/web/src/pages/Ops*.tsx"
  - "dashboard/web/src/pages/Notifications.tsx"
  - "dashboard/web/src/pages/Settings.tsx"
  - "dashboard/web/src/pages/Providers.tsx"
---

# Operations: routing, supervision, self-repair and dashboard QA

`ops/` is additive like every package beside it. `audit/` imports none of it,
no alert reads it, and with `OPS_ENABLED` unset every loop returns
immediately without touching the store. Delete the directory and the bot
works exactly as it did.

## Two boundaries that run through everything

**DECISION is not DELIVERY.** "This is interesting" is produced by the layers
that always produced it (`audit/watch.py`,
`services/wallet_alpha_alerts.py`). "Who hears about it" is produced
here. Merging them is how a threshold change became a routing change: the
deployment layer had `will_send` deciding delivery inside the scorer, so the
only way to quieten a noisy room was to blind the scorer.

**A repair is not a retry.** A retry is what `providers/core.py` already does.
A repair changes state, and it is not `VERIFIED` until a separate check reads
the new state back. `REPAIRED` and `VERIFIED` are different columns in
`ops_repairs` for that reason, and a playbook that cannot verify is
`OBSERVE_ONLY` and may never claim a fix.

## What runs itself, and what never will

`contract.AUTOMATIC` is the left column and `contract.NEEDS_HUMAN` the right.
`needs_human()` **defaults to True**, so a playbook added without being
classified refuses rather than running — an omission must not become an
approval.
`contract.FORBIDDEN` is the third list: generated-code execution, arbitrary
shell, source mutation, dependency install, git, secret mutation, model
promotion and trade execution, none of which happen at any switch setting.
`test_the_operations_layer_cannot_run_code_write_source_or_reach_git` **parses**
every file rather than grepping it — these modules discuss what they may not
do, so a substring search found the rule and called it the violation.

## Traps this phase paid for

- **NULLs are DISTINCT in a unique index, on both backends.**
  `notification_routes.category` was nullable with `ON CONFLICT
  (destination_id, family, category)`; the upsert never fired for a
  family-level rule, so changing a room from IMMEDIATE to OFF **inserted a
  second row** and switching a family off appeared to do nothing. Both that
  column and `ops_deliveries.destination_id` are `NOT NULL` now, the family
  rule storing `''`. Any unique key here that can hold a NULL is a dedup that
  is quietly off.
- **A health function that reads the worker registry cannot be registered
  with it.** `ops.worker.health()` includes `registry.snapshot()`, the
  registry asks each worker for its health, and registering the deep block
  made the snapshot call itself until the stack ran out — swallowed by
  `@safe`, so every health block came back empty while the process ran.
  `own_health()` is the shallow one; `app._ops_own_health` registers it.
- **`needs_human` must lower BOTH sides.** It lowered only its argument, so
  `"browser QA rerun"` — the one entry with a capital in it — never matched
  and `requeue_abandoned_qa` was QUARANTINED on every call.
- **`providers.registry.status()["providers"]` is a LIST of rows**, not a
  mapping. Read as a dict it raised inside `@safe`, so provider cooldowns
  were invisible while the supervisor looked healthy.
- **Ceilings are read at CALL time** (`c.repair_max_attempts()`, not a module
  constant). `dashboard/api.py` learned this about the admin token: an
  import-time copy needs a restart, which is a state where the value is right
  and the behaviour is not.
- **`config` is reloaded by `_ops_store` in tests.** `@_restores_ops_env`
  reloads it back. Without that, `config.CHAT_IDS` kept a test's chat ids and
  nine unrelated tests failed several names away.

- **`commands.tg` takes the client FIRST** (`tg(client, method, **kw)`).
  `app._ops_send` called `tg("sendMessage", ...)`, so every routed alert
  raised TypeError before Telegram was asked -- 110 of 110 home-room sends
  FAILED on `.392` while /health said "the path is open". Every delivery
  test stubbed `SENDER`; `test_a_routed_alert_reaches_telegram_through_the_real_sender`
  runs the real one. `/testalert` dispatches through `delivery.dispatch`,
  so it proves delivery rather than the card.

## Producers: what can actually fire

`ops/producers.py` is the ONE carrier between the intelligence that already
exists and the notification layer. Before it, `contract.CATEGORY_PRODUCER`
was a hand-written table asserting nineteen LIVE categories and **nothing
outside `ops/` called `delivery.dispatch`** -- every wallet, deployment and
autonomous category was routeable and silent. LIVE/DECLARED is derived from
`producers.WIRED` now, and a test compares the two in both directions.

Hooks sit at the ONE place their subsystem records the thing that already
happened, installed by `app._install_producers`. Retired subsystems took
their hooks AND their categories with them rather than leaving them
routeable and unproducible: the investigation agent (INVESTIGATION_RESULT,
ALERT_CANDIDATE), the deployment pipeline, and the autonomous engine and
learning layer (CLUSTER_FORMING, STRONG_COORDINATION, UNUSUAL_FUNDING,
LIQUIDITY_ANOMALY, BEHAVIOUR_CHANGE, HIGH_INTEREST_SIGNAL, OUTCOME_UPDATE,
FAVORABLE_EVIDENCE, the AUTONOMOUS and LEARNING families).

| Hook | Where | Categories |
|---|---|---|
| `data.record.ON_ALERT` | after `watch_alert` writes the row | WHALE_BUY, FRESHIE_BUY, DORMANT_REENTRY, LARGE_SELL, CONVICTION |

Rules that hold for all of them:

- **A hook, never an import.** `data/` and `services/` must
  not depend on `ops/`, which already depends on two of them. A test
  asserts none of the three imports it.
- **At the WRITER, not the caller.** `watch_alert` has three call sites in
  `app.py`; a caller-side hook would be missing from one within a month.
- **After delivery, never before.** A hook fires past the point where the
  subsystem decided to send, so something a gate blocked cannot be routed --
  wiring it earlier would change what the product alerts on.
- **The producer translates, it does not decide.** No threshold, no score
  and no numeric comparison is defined in `producers.py`; a test parses the
  module and fails on any numeric assignment or comparison.
- **It re-decides nothing either.** The wallet producer calls
  `data.record.alert_type` rather than restating the label precedence --
  that function knows the dormant labels are `dormant_7d`/`dormant_10d` and
  that dormant-and-whale is its own kind.
- **One fact, one dedup key.** A signal's `event` is the fact's own
  identity (the tx signature for a buy), so a redelivery folds into one
  message. (The retired autonomous engine raised the same whale buy a
  second time after investigating; this is what folded the pair.)

`producers.NOT_WIRED` is the other half and is the more important one: the
categories with the reason each has no producer. `VERIFIED_BUNDLE` is
DECLARED because `audit/coordination.py` **deliberately** sets `verified=0`
with a `verified_why`; `ALPHA_CANDIDATE` because `wallet_intel.alpha` is a
filtered READ of events other producers already emit. Do not raise the LIVE
count by inventing one.

## Notification routing

Destinations are **discovered, never typed**: `TELEGRAM_CHAT_IDS`,
`TELEGRAM_ADMIN_IDS` and rooms that redeemed an access code (`access.chats()`).
There is no field anywhere that accepts a chat id, and a row inserted by any
other route is de-authorised on the next `destinations.sync()`. That is a
whitelist rather than a validation because the failure it prevents is not a
typo.

**One typed id exists**: `destinations.FALLBACK_HOME_CHAT`, the owner's
testing group, used ONLY when `TELEGRAM_CHAT_IDS` is empty. It does not
weaken the whitelist -- the rule is that no user-facing FIELD accepts a
chat id, and a constant in source is the same kind of thing as the env
var it stands in for. It exists because a producer firing into an empty
destination list is indistinguishable from one that never fired, and that
ambiguity hid 33 live producers emitting zero for the life of the feature.

Resolution is exactly three steps: an exact CATEGORY rule, else the FAMILY
rule, else nothing — `NOT_CONFIGURED`, which is neither on nor off. `decide()`
is pure and returns a sentence, which is what makes "why did that not arrive"
answerable and what lets the dashboard show what WOULD happen without sending.

`OPS_ROUTING_ENABLED=0` is observe mode: everything routes and lands in
`ops_deliveries`, nothing leaves the process. The digest does **not** flush
observe-mode rows — only ones a room actually asked to have as a digest —
because flushing them would turn the safety switch into a delivery route.

`db.notifications` is untouched and remains the wallet-alert recipient ledger.
`ops_deliveries` is the routed-signal ledger; they are different questions.

## Dashboard QA

The route list is `ops/routes.py`, which **parses `nav.ts` and `main.tsx`**
rather than restating them (§20). Do not add a second list. The API list per
page is parsed out of that page's source the same way, by finding the call and
then its first argument — a fixed lookahead read past the end of the call and
picked up the next `to="/admin/..."` it found.

**Unavailable is never PASS.** With no browser, the browser half is
`BROWSER_QA_UNAVAILABLE` and the semantic half stands on its own. The local
runner is `python -m ops.qa_agent`, outbound only, and it sends findings as
text — the server evaluates nothing it receives and stores no image bytes.

## The Command Centre shows none of this

The consolidation put four operations blocks on the home page -- NEEDS YOU,
coverage, delivery, self-heal -- and they were removed on request, along
with the one-line strip that replaced them and the `ops` section that
`/command` carried for them. `/admin/ops` owns all of it and is where it
lives. Do not put it back on the home page.

## Sidebar budget

Four groups since the radar's went (Home, Monitor, Intelligence, System), at
most FIVE primary entries each (the budget `ops/qa.py` defines and `tests.py`
reads -- one number, not two), no two pages sharing a title.
`test_the_sidebar_is_small_and_nothing_became_unreachable` measures it. Every
non-primary page belongs to a `WORKSPACES` entry and is rendered as a tab by
`App.tsx`, so **no page component knows it is in a workspace** and joining one
means editing `nav.ts` and nothing else.

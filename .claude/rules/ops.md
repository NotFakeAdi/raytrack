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
that always produced it (`audit/watch.py`, `services/deploy_intel.py`,
`autonomous/decisions.py`, `agent/plan.py`). "Who hears about it" is produced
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
approval, the same rule `@safe` defaults enforce in `learning/promotion.py`.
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

## Notification routing

Destinations are **discovered, never typed**: `TELEGRAM_CHAT_IDS`,
`TELEGRAM_ADMIN_IDS` and rooms that redeemed an access code (`access.chats()`).
There is no field anywhere that accepts a chat id, and a row inserted by any
other route is de-authorised on the next `destinations.sync()`. That is a
whitelist rather than a validation because the failure it prevents is not a
typo.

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

## Sidebar budget

Five groups, at most four primary entries each, no two pages sharing a title.
`test_the_sidebar_is_small_and_nothing_became_unreachable` measures it. Every
non-primary page belongs to a `WORKSPACES` entry and is rendered as a tab by
`App.tsx`, so **no page component knows it is in a workspace** and joining one
means editing `nav.ts` and nothing else.

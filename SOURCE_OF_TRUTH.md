# Where each fact actually lives

Mapped from the code on 2026-09-08, not from memory. The question this answers
is the one that matters after a Railway restart: **which of these numbers is
still true, and which one just reset?**

There are two databases and that is deliberate — `db.py` (legacy SQLite) and
`data/` (Postgres when `DATABASE_URL` is set, SQLite otherwise). They are not
merged because the legacy `alerts` table and the durable `alerts` table mean
different things, and one schema over both would collide on first boot.
See CLAUDE.md, "The durable store".

## The map

| Domain | Source of truth | Storage | Survives restart | Notes |
|---|---|---|---|---|
| **Follow-up delivery** | `db.followups` | legacy SQLite | ✅ | Lifecycle added this pass. Was losing updates — see below |
| **Alert dedup / cooldown** | `db.alerts` | legacy SQLite | ✅ | `last_alert` drives cluster escalation only |
| **Signature dedup** | `db.seen` | legacy SQLite | ✅ | Pruned after 7 days |
| **Raw buy/sell events** | `db.events` | legacy SQLite | ✅ | Pruned after 7 days — see the position warning |
| **Alert record (gradeable)** | `data.alerts` | durable | ✅ | Never pruned. What performance joins against |
| **Alert-time intelligence** | `data.alert_intel` | durable | ✅ | **Immutable.** Written once, `ON CONFLICT DO NOTHING` |
| **Alert outcomes** | `data.alert_performance` | durable | ✅ | Market side |
| **Wallet-behaviour outcomes** | `data.alert_followups` | durable | ✅ | Wallet side, kept separate from market |
| **Trades** | `data.trades` | durable | ✅ | A floor, not a total — only what the bot recorded |
| **Positions (derived)** | `data.positions` | durable | ✅ | Rebuilt from trades |
| **Wallet profiles / scores** | `data.wallet_profiles` | durable | ✅ | Current score; may change over time |
| **Relationships / funding** | `data.wallet_relationships`, `funding_edges` | durable | ✅ | |
| **Scan snapshots** | `data.scan_snapshots` | durable | ✅ | Per (chat, chain, token), capped at 20 |
| **Watch registry** | `watches.json` via `audit/watch.py` | Railway volume | ✅ | Written through `_save()`; `watch_targets` mirrors it durably |
| **Watch history** | `data.watch_targets` | durable | ✅ | |
| **Wallet/market caches** | `data.cache_entries` + in-process | durable + hot | ✅ | TTL by data kind |
| **Explorer health counters** | `audit/evm.py::_SEEN` | **memory** | ❌ | Safe ephemeral: a diagnostic counter, not a fact |
| **Scan in-flight registry** | `audit/command.py::_scans` | **memory** | ❌ | Safe ephemeral: a scan cannot outlive its process anyway |
| **Seen Telegram updates** | `app.py::_seen_updates` | **memory** | ❌ | Safe ephemeral: Telegram stops redelivering within minutes |
| **Worker heartbeat** | `app.py::_worker_beat` | **memory** | ❌ | Safe ephemeral: it means "since this process started", which is the question |

## Positions: three implementations, one canonical reader

`services/position_service.py` exists because three modules answer "what does
this wallet hold" and they cannot agree, since they read different things:

| Implementation | Reads | Quality |
|---|---|---|
| `db.position()` | `events` — **trades seen since the process started** | `SESSION` |
| `watch.token_position()` | the token account's own signature history | `EXACT` / `PARTIAL` |
| `intel/positions.py` | the durable `trades` table | `RECORDED` |

None is wrong; they answer different questions. The bug is a caller picking one
without knowing which. **`db.position` resets on every restart** and its own
docstring says so — a card built from it after a redeploy says "6 buys" meaning
"6 buys since I woke up", and nothing on the card said so.

`position_service.best()` picks the best available source and returns the
quality alongside the numbers, so a caller cannot be misled even if it does not
check.

## What was actually broken, and is now fixed

**Follow-ups were being lost silently.** The worker closed every follow-up in a
`finally` block, so a Telegram timeout marked it complete and it was never
retried. Worse, `commands.tg` *returns* `{"ok": false}` on a refusal rather than
raising — so the `except` never fired, and the update vanished with no log line
at all. Reproduced 2026-09-08 by running the worker's own pattern against a
failing send: one scheduled, zero pending, zero due, no retry.

Now: `pending → sending → sent`, or `retrying` with bounded exponential backoff
(5 attempts, 1m → 30m), or terminal `failed` / `permanent`. Claims are atomic so
two workers cannot send the same update. `recover_followups()` returns anything
a killed process left claimed. `/health` counts failures, so a lost update is
visible instead of indistinguishable from a delivered one.

## Still open

- **`db.events` is pruned after 7 days**, so `db.position` degrades further with
  age. It is only used by the legacy tracked-wallet path.
- **EVM has no position walk.** `watch.token_position` is Solana-only, so a Base
  or Ethereum DCA card gets `UNKNOWN` and says so rather than guessing.
- **Nothing writes `data.transactions`**, so `bot`/`arbitrage` scores return
  `None` in production. The engine is correct; the feed does not exist.
- **Two `alerts` tables** remain, deliberately. The legacy one is a dedup
  ledger; the durable one is the gradeable record. They are not the same fact.

- **`render.outcome_card` is written, tested, and not wired.** It renders the
  closing summary for an alert — the six horizons, peak and drawdown, and
  separately what the *wallet* did — and the data behind it is already served
  to the dashboard at `/admin/api/alerts/{id}/outcome`. Only the Telegram
  send is missing, which is one line in the follow-up worker at the 24h
  checkpoint. Left unwired on purpose: it would add one message per alert,
  which is a product decision rather than a correctness one. Open item.

- **Top-ups are now recorded as alerts**, so `alerts` and `alert_performance`
  measure a different population than they did before 2026-09-08: first buys
  *and* adds, rather than first buys alone. Anything comparing signal
  performance across that date is comparing two different populations. The
  alert row's `payload.kind` distinguishes them (`major` vs `dca`).

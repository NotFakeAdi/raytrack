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
| **Tracking subscriptions** | `data.tracking` | durable | ✅ | One row per (chat, chain, token) by constraint. The ONLY thing that authorises recurring work |
| **Tracking cost ledger** | `data.tracking_checks` | durable | ✅ | Every check and what it spent. Never user-facing |
| **Follow-up delivery** | `db.followups` | legacy SQLite | ✅ | Rows written only for tracked tokens now. Lifecycle hardened 2026-09-08 |
| **Alert dedup / cooldown** | `db.alerts` | legacy SQLite | ✅ | `last_alert` drives cluster escalation only |
| **Signature dedup** | `db.seen` | legacy SQLite | ✅ | Pruned after 7 days |
| **Raw buy/sell events** | `db.events` | legacy SQLite | ✅ | Pruned after 7 days — see the position warning |
| **Alert record (gradeable)** | `data.alerts` | durable | ✅ | Never pruned. What performance joins against |
| **Alert-time intelligence** | `data.alert_intel` | durable | ✅ | **Immutable.** Written once, `ON CONFLICT DO NOTHING` |
| **Alert outcomes** | `data.alert_performance` | durable | ✅ | Market side. Two passive horizons (`repo.perf_horizons()`); tracking buys the rest per token |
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

## The render.py loss: resolved, not permanent

An earlier note in this repository said the accidental `git checkout
audit/render.py` had caused loss that "cannot be proven identical" and was
permanent. That was wrong, and the mistake is worth recording: **the evidence
had not been exhausted.** Git could not help — the work was never staged,
stashed or committed, and `git fsck` found no dangling blob — but Git was not
the only witness.

The session transcript records every tool call verbatim, including the writes
that created the lost code. Recovered from it:

| Time (UTC) | Edit | Fate |
|---|---|---|
| 10:46:34 | the four card blocks | recovered and diffed |
| 10:46:43 | `min_graded` carried in the payload | folded into the rebuild |
| 10:46:56 | headline / banner wiring | rebuilt word-for-word |
| 10:47:00 | the three blocks inserted | rebuilt word-for-word |

Diffing the original against the rebuild showed only cosmetic reflow plus two
places where **the rebuild is better than what was lost**:

- The original had `tail = "" if buy.get("parts", {}).get("wallet", 0) < 70.1
  else ""` — both branches empty, so the *(worth is a floor)* label could never
  print. The rebuild reads `worth_exact` and prints it.
- The original referenced `_signal.MIN_GRADED`, which would have required
  `audit/render.py` to import `intel/signal.py` — breaking the rule that
  `audit/` imports none of the newer packages, which is what makes them
  deletable. The rebuild carries the threshold in the payload instead.

Seven phrases from the pre-loss text are present verbatim in the current file.
Nothing was lost.

**The lesson for next time**: when uncommitted work is destroyed, Git is the
first place to look and the least likely to have it. The transcript, the
editor's local history, and OneDrive's file versions all hold what Git does
not.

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


## Who is allowed to cause recurring work (added 2026-09-09)

One answer, and it is a row in `data.tracking`.

Before this, an alert authorised its own follow-up: `repo.record_alert` wrote
six `alert_performance` horizons and the worker replied up to six times per
alert per room, whether anybody wanted it or not. Nothing anywhere recorded
that a human had asked for it, because nothing had.

Now:

| Question | Where the answer lives |
|---|---|
| May this room be sent an unsolicited follow-up? | `tracking_service.wants()`, the `JOIN tracking` inside `followup.due()`, and the same gate in the legacy claim loop — creation-time alone let queued rows outlive the decision |
| Is this subscription due a check? | `tracking.next_check_ts`, indexed with `status` |
| May this check read a market? | `tracking_service.wants_token_data()` — configuration AND `MARKET_MIN_INTERVAL_SEC` |
| What did it cost? | `tracking_checks.provider_calls`, summed by `tracking.health()` |
| What does "15m" mean? | `tracking_service.INTERVALS`, and nowhere else |

**Passive measurement is deliberately NOT gated.** `followup.observe()` records
a checkpoint for every alert regardless of subscription, and
`repo.perf_horizons()` still schedules two market reads per alert. That is the
line SS7 asks for: historical performance stays gradeable, and only the
*interruption* and the *fine-grained ladder* need somebody to ask.

**Three ceilings bound what one room can spend**, and the third was added after
measuring rather than in advance:

- `MIN_INTERVAL_SEC` = 300 — nothing is checked faster than every 5 minutes.
- `MAX_ACTIVE_PER_CHAT` = 25 — a room cannot hold more subscriptions than that.
- `MARKET_MIN_INTERVAL_SEC` = 1800 — the *paid* half of a check is throttled
  independently of the cadence. Without it a 5m subscription with a price
  threshold would take 288 market reads over 24h, which is more than the whole
  bot spent per day on automatic follow-ups before any of this.

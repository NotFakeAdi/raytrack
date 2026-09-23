# Where each fact actually lives

Mapped from the code on 2026-09-08, not from memory. The question this answers
is the one that matters after a Railway restart: **which of these numbers is
still true, and which one just reset?**

> **Checked 2026-09-11 (RC audit):** production runs the `data/` store on
> SQLite (`/health` reports `store.backend: sqlite`, schema 20); Postgres is
> not exercised in production. The rest of this map was not re-audited line
> by line in that audit.
>
> **2026-09-11, `.124`:** `transactions` is now written by the Helius
> webhook (`app._record_tx`), one row per delivered transaction signed by
> the fee payer. Before that no code path wrote the table.
>
> **Re-checked 2026-09-17, `.147`:** production `/health` reports
> `store.backend: sqlite`, **schema 22, 53 tables** [LIVE]. Postgres is still
> not exercised anywhere, and is **not live verified** [LIMITATION] -- see
> "Postgres, statically" below. Claims added in this pass carry a tag:
> [CODE] read in source, [TEST] asserted offline, [LIVE] read from
> production, [LIMITATION] known and not fixed.
>
> **2026-09-18, `.150`:** `token_transfers` and `funding_edges` have a
> writer at last -- the Helius webhook, for TRACKED wallets (`flows.py` ->
> `repo.record_flow` / `repo.record_funding`). Three numbers that were wrong
> are fixed: a tracked buy paid in a stablecoin or in held wSOL was sized at
> the transaction FEE, an unpriced sell left its cost in the bag, and five
> readers filtered `alert_performance.status='done'` -- a value nothing has
> ever written -- so every outcome in the dashboard read as ungraded. See
> "The wallet ledger" below.
>
> **2026-09-17, `.149`:** Postgres was run for the first time -- a local
> Postgres 16.15 (UTF-8), not production [LOCAL]. It failed exactly where
> the static read below predicted, and in three places it did not predict.
> All four are fixed; see "Postgres, measured". Production still runs
> SQLite, now at **schema 23** (one new index, `ix_alerts_ts`).

There are two databases and that is deliberate — `db.py` (legacy SQLite) and
`data/` (Postgres when `DATABASE_URL` is set, SQLite otherwise). They are not
merged because the legacy `alerts` table and the durable `alerts` table mean
different things, and one schema over both would collide on first boot.
See `.claude/rules/data-store.md` ("The durable store"), moved out of CLAUDE.md.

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
| **System registry of records** | `store.py` → `wallets.json` | Railway volume | ✅ | 84 rows, seeded by `config.py`. /list, /top and the /health counts read it. NOT the webhook set: `personal.py` is, since `.154` [CODE] |
| **Wallet lifecycle status** | `data.wallet_status` + `wallet_status_events` | durable | ✅ | OBSERVED is the absence of a row. REVIEWED is shown as "approved" on the dashboard and in /walletcheck [CODE] |
| **Watchers** | `data.wallet_watchers` | durable | ✅ | Approved for recurring checks; separate from tracked [CODE] |
| **Deployments (every detection)** | `data.deployments` | durable | ✅ | Never deleted -- the record is the product. Stale rows are FILTERED with `excluded='STALE'`, not removed [CODE] |
| **Deployment alerts** | `data.deployment_alerts` | durable | ✅ | One row per delivery; the export reads these joined to their deployment [CODE] |
| **Deploy intel settings** | `data.deployintel_settings` | durable | ✅ | Per chat. Dashboard and Telegram read the same vocabulary [CODE] |
| **Provider usage** | `data.api_usage` (+ `api_usage_daily`) | durable | ✅ | Buffered writes. Since `.147` also the GeckoTerminal new-pools poll, and Telegram failures by kind [TEST] |
| **Deploy pass counters** | `services/deploy_worker.py::STATE` | **memory** | ❌ | Last pass only. Public `/health` shows rooms as "room N", never chat ids [TEST] |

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

## Unwatch does not delete intelligence (added 2026-09-09)

The product rule, and the one most likely to be broken by accident later:

> **Token watching is temporary. Wallet intelligence is permanent.**

Four separate concepts, and conflating any two of them is the bug this section
exists to prevent:

| | What it is | Lives in |
|---|---|---|
| **Watchlist** | tokens a room is watching | `watch_targets`, `watches.json` |
| **Tracking** | recurring monitoring somebody configured for a token | `tracking` |
| **Observed wallets** | every wallet the bot has meaningfully seen | `wallet_observations` + `wallets` |
| **Watchers** | wallets explicitly promoted for ongoing monitoring | `wallet_watchers` |

`/unwatch` ends the first. It must not touch the other three.

Nothing in the permanent record is keyed on a watch, joined to one, or deleted
with one. `watch_targets` can be emptied entirely and every observation,
discovery trail, status, watcher row and export still answers — which is what
`test_unwatching_a_token_does_not_forget_its_wallets` asserts, including after
a hard `DELETE FROM watch_targets`, because that is what a cascade would break.

### Where the permanent record lives

| Domain | Source of truth | Notes |
|---|---|---|
| **Wallet registry** | `wallets` | One row per (chain, address). The rollup columns (`discovery_count`, `unique_tokens`, `discovery_value`, …) are a CACHE of a GROUP BY over the observations, maintained on write and rebuildable by `registry.rebuild_rollups` |
| **Wallet observations** | `wallet_observations` | **Immutable.** One row per sighting. Never edited by a later one |
| **Wallet status** | `wallet_status` | Current state. Absence means `OBSERVED` — the default is not written |
| **Status history** | `wallet_status_events` | Every move, with who and why. The feedback a future ranking trains against |
| **Watchers** | `wallet_watchers` | Removal sets a status, never DELETEs |
| **Human verdicts** | `observation_labels` | VALID / FALSE_POSITIVE / UNKNOWN. Stored, not acted on |

### Two things that are deliberately NOT what they look like

**`wallet_observations` does not replace `alert_wallets`.** That table answers
"who was in alert 91" and goes when an alert is pruned. This one answers "why
does RayTrack know this wallet at all", including the times it was not an alert
— a scan that found a notable holder is a real observation with no alert row to
hang off.

**The rollups are not a second source of truth.** Every column is derivable
from the observations. They exist so a leaderboard over ten thousand wallets is
one indexed scan rather than ten thousand subqueries, and a cache that cannot
be rebuilt from the thing it caches is a second answer wearing a performance
argument.

### Where capture happens

| Source | Called from | What is captured |
|---|---|---|
| Every alert | `repo.record_alert` | Every wallet in it, automatically |
| Scans | `record.scan` | Only holders the scanner FLAGGED, capped at 25 |

Capture lives in `record_alert` rather than in the alert path so no caller can
forget: a new alert kind gets its wallets recorded because it recorded an alert
at all. It is wrapped, so a store that is down costs an observation rather than
a card.

A scan deliberately does not record all fifty holders — that would make the
registry a log of everyone who has ever held anything. The line is the label:
a holder the scanner flagged is one it had something to say about.

### Discovery Value is not Wallet Quality

`intel/discovery.py`. Quality asks how good a trader this looks like; discovery
value asks how much it has been worth to **us**. A superb trader seen once has
high quality and no discovery value, because one sighting says nothing about
whether following it would have paid.

The weights encode the brief's rule rather than a hit rate: measured
2026-09-09, a wallet with one perfect outcome on one token scores **49.6** and
is refused, while thirty consistent signals across twelve tokens score **87.2**
and are recommended. A hit-rate-led formula reverses that, because 1-for-1 is
100%.

Machinery is a **multiplier**, not a deduction — a solver with a perfect record
is not a discovery, and a deduction can be outvoted by the record itself.

Nothing promotes automatically. The system recommends; a person approves.


## Three numbers about a wallet, and none of them is the other two (added 2026-09-09)

The single most confusable thing in the codebase, and the reason it is written
down here rather than only in three module docstrings:

| | Question it answers | Lives in |
|---|---|---|
| **Wallet Quality** | how good a trader does this appear to be | `intel/scores.py` |
| **Discovery Value** | how much has this wallet been worth to **us** | `intel/discovery.py` |
| **Trust** | how much should either of the above be believed | `intel/trust.py` |

They disagree by design, and the dashboard shows all three together for that
reason. A superb trader we have seen twice has high quality, no discovery value
and low trust — and none of those three readings is wrong.

**Trust is a statement about the evidence, not about the wallet.** It does not
say "there is a 91% chance this wallet is good". It says "of the things that
would let us judge this wallet, we hold 91% of them", which is checkable. A low
trust score is never a criticism of the wallet; it is a criticism of our file
on it.

All three follow the same two rules, and breaking either is the failure mode
they exist to prevent:

* **A missing input is never a passing check.** It goes in `missing`, the score
  is taken over the weight that could actually be measured, and the gap travels
  with the number to the screen. Scoring an unread field as zero rates the
  wallets we know least about as the ones to trust least — accidentally right,
  in a way that hides the actual reason.
* **None is not zero.** Below the floor there is no answer, and a wallet nobody
  can rate must not sort beneath one we examined and distrusted. Those are
  different answers and a leaderboard that collapses them is ranking on how
  much data we happen to hold.

## Windows measure when the signal happened (added 2026-09-09)

`services/wallet_perf.py`. Every window — 30d, 90d, 6m, 1y, all — filters
`alerts.triggered_at` and `positions.closed_ts`. **Nothing filters on
`measured_at`**, and that is not an oversight to be tidied up later.

Filtering on the measurement date would drop the signals whose outcome arrived
late and keep the ones that resolved fast: a survivorship filter with a date on
it, which flatters every wallet in the same direction and cannot be spotted
from the output. `test_a_window_filters_when_the_signal_happened_not_when_it_
was_measured` puts two alerts in — one recent, one old, **both measured today**
— and asserts the 30-day window sees one.

The second half of the same rule: **an ungraded signal is not a loss.** Rates
are computed over outcomes that were actually measured and the ungraded count
is reported beside them. Counting a pending 24h horizon as 0% is how every
recent wallet acquires a bad record for the crime of being recent.

Unrealised PnL is `None` with a reason attached, never 0. There is no live
price in the durable store, so an unrealised figure would be a guess wearing a
currency symbol.

## The export IS the filter (added 2026-09-09)

§25 of the brief, and the bug it names had already shipped: `gather_wallets`
fetched one page of the leaderboard and then filtered it in Python, so "5000
wallets match" and "here are the 3 that survived" were both true and the file
was wrong.

The rule is now structural rather than a convention two functions agree to
follow:

```
/admin/api/intel/wallets  ─┐
                           ├─→ wallet_intel.leaderboard(**filters) → _filters()
/admin/api/intel/export   ─┘
```

Both routes take the identical parameter set and both end in one
`leaderboard` call, so the count on screen and the rows in the file cannot
disagree. `FILTER_KEYS` names every filter once; adding one there reaches both.
`test_the_export_contains_exactly_what_the_screen_counted` asserts the outcome
over eight filter combinations rather than the arrangement.

The other half of §25 is batching. Everything attached to an exported row —
discovery trail, position totals, stored scores, all four performance windows —
is fetched in grouped queries over the whole page. The trail was previously an
N+1 hiding inside a loop: one innocent line, five thousand queries.

## Tracking a wallet (added 2026-09-09)

`services/wallet_tracking.py`. §22 asked for manual wallet tracking on the
**same canonical tracking service** as token tracking, and the important half of
that is the second: a subscription that lives in the browser and is checked by
nothing is a button that lies.

So the vocabulary is **imported, never restated** — `INTERVALS`, `DURATIONS`,
`MIN_INTERVAL_SEC` and `next_due` are the same objects `tracking_service`
exposes, asserted by identity in the tests because two dicts that agree today
are still two dicts. `15m` means the same 900 seconds on both sides, and a
worker that ran late shifts neither schedule.

What is **not** shared is the storage. `tracking` is keyed
`UNIQUE (chat_id, chain, token)` with `token NOT NULL`; putting a wallet
address in the token column would make every token query silently include
wallets — a corruption that surfaces as a wrong count on an unrelated page
weeks later. `wallet_watchers` already exists for this and already has
`config`, `chat_id`, `last_checked_ts` and `next_check_ts`, which is exactly
§23's field list.

`start()` writes through `registry.add_watcher`, so **a tracked wallet is a
WATCHER by construction** — there is no path to a subscription the watcher list
does not show, which is the specific failure §22 names.

### What it can see, and why the panel says so

Every event reads a row the bot already wrote, so a wallet subscription costs
**zero provider calls** for its whole life. It is bounded by the same fact: it
sees the wallet on tokens RayTrack is watching or has alerted on, and nowhere
else. A buy on a token nobody is watching is invisible to it.

`COVERAGE_NOTE` travels with `describe()` and is printed on the panel and on the
Telegram card. A tracker that let somebody believe it had full chain coverage
would make the bot look broken at exactly the moment it was working as built —
the same rule as never offering a checkbox for an event that can never fire.

## What the store actually holds (audited 2026-09-09)

The most important thing written down here, because everything downstream of it
reads as a bug when it is not one.

**Most of the activity schema has no writer.** Traced by grepping for callers of
every INSERT, then confirmed against a live store's row counts:

| Table | Written by | Populated |
|---|---|---|
| `wallet_observations` | `repo.record_alert` → `registry.observe_alert` | yes, every alert |
| `alerts`, `alert_intel`, `alert_wallets` | `data.record.watch_alert` | yes |
| `alert_performance` | the follow-up worker | yes |
| `wallets`, `tokens` | upserted from alerts | yes |
| `trades` | `repo.ingest_trade` | alerted buys; **and since 2026-09-15 (`.138`) every buy and sell a tracked wallet makes**, from the Helius webhook leg (`app._record_leg`), valued at a SOL price under 30 minutes old or left unpriced |
| `positions` | folded from those trades | **closes for tracked wallets**; an untracked wallet still only ever has alerted buys |
| `transactions` | `repo.record_transaction` | tracked wallets' signed transactions, from the webhook (`app._record_tx`) |
| `transaction_events` | — | **no writer exists** |
| `token_transfers` | `repo.record_flow`, from the Helius webhook | **tracked wallets, since `.150`** — transfers, airdrops, claims and mints that were not trades, each with the classification and the evidence for it |
| `swaps` | `repo.record_swap` | **no caller** |
| `funding_edges` | `repo.record_funding`, from the Helius webhook | **tracked wallets, since `.150`** — SOL and stablecoin movement that was not a trade |
| `wallet_clusters` | `intel.relations.save_cluster` | **no caller** |
| `wallet_relationships` | the co-trading pass (added this pass) | yes, sparsely |

### What that costs

* **Bot and machine scores are always `None`.** They need 30 transactions and
  `transactions` is empty. Bot exclusion across the dashboard is therefore
  *inert*: it hides nothing, and nothing is being wrongly hidden either.
* **Win rate, realised PnL, hold time and profit capture are structurally
  unavailable for untracked wallets**, not merely sparse. They all need a CLOSED
  position and a position closes on a sell. Tracked wallets' sells are ingested
  from the webhook since `.138`, so for those wallets the figures fill in as
  they trade; for every other wallet no sell is ever seen.
* **Trading style mostly refuses**, because most of its rules read positions.
* **First-ever claims are PARTIAL at best** — the earliest thing held is the
  first *alerted* buy, not the wallet's first trade.
* **The Connections panel** had nothing to show at all until the co-trading
  pass.
* **Transfers and funding are now answerable for TRACKED wallets and for
  nobody else.** The webhook streams those wallets, so "where did its money
  come from" and "what arrived for free" have real answers there; for every
  other wallet the tables are empty and the page says so rather than showing
  a wallet with no funders.

None of that is a fault in the scorers. They correctly return "not enough
evidence" and would be wrong to return anything else. What was missing was any
way to tell that apart from "we looked and this wallet is unremarkable" — which
is what `services/coverage.py` and the Coverage page now exist to say.

`test_the_system_coverage_report_names_the_tables_nothing_writes` pins this. If
somebody wires up a writer, that test tells them to update the report rather
than leaving the dashboard claiming the table is still empty.


## One wallet truth layer (added 2026-09-18, `.152`)

The disconnect reported: `/walletcheck` said a Solana wallet held about
$148K across 31 priced positions; the wallet page said 0 trades, 0
positions and a cost basis of $0.

**Root cause:** two correct answers to two different questions, never
joined.
- The card read the wallet's BALANCES (Helius DAS) and cached them in the
  durable wallet profile.
- Every money figure on the page was built only from the TRADES ledger,
  which for a wallet RayTrack never followed was empty.
- On top of that:
  - the cached read kept 12 positions with no quantities;
  - "$0" was printed for an unknown cost basis;
  - EVM `/walletcheck` never attached the stored record;
  - EVM cache keys differed in letter case between writer and reader.

**The flow now:** provider balance read → `enrich/wallet_profile` (complete
list with qty and price) → `/walletcheck` runs a bounded inline backfill →
trades, transfers and funding in the same tables → one ledger →
`canonical_holdings` (balances costed from the ledger) → `reconcile()` →
the page and the card, from the same functions.

| Figure | Source | Stated with |
|---|---|---|
| Portfolio value | the newest COMPLETE balance read (the Helius wallet read or the backfill's Alchemy/Helius read) | source, age, complete or top-only |
| Holdings | balances, costed from recorded buys | `cost_state` per row, `discrepancy` when quantities differ |
| Trades, realised | RayTrack ledger | coverage mode, priced share, graded sells |
| Unrealised | ledger, over the priced share of each bag | none when nothing priced |
| GMGN 30D | provider-reported, labelled | never merged into the ledger |

## Arbitrary-wallet history backfill (added 2026-09-18, `.151`)

Before `.151`, `trades`, `token_transfers` and `funding_edges` knew an
UNTRACKED wallet only through the buys it alerted on. Now a wallet somebody
explicitly investigates (the dashboard's "Backfill history" button, or
`/walletcheck`) gets a BOUNDED read of its past, written into the same three
tables. The ledger then does the arithmetic it does for tracked wallets.

| Chain | History from | Valued by | Holdings from |
|---|---|---|---|
| Solana | Helius signatures, the enhanced parser, then `flows.read` | `flows.value_leg` at that hour's SOL price (Alchemy, else CoinGecko) | Helius DAS (priced) |
| Ethereum, Robinhood | Etherscan V2 transfers, paired per tx by `providers/evm_pairing.py` | the same rule, at that hour's ETH price | Alchemy Portfolio API |
| Base, BNB | Zerion classified transactions (the free Etherscan plan refuses these chains) | Zerion's USD value at the time | Alchemy Portfolio API |

The rules behind the table:

- `source` on every row says which door it came in by (`helius_backfill`,
  `zerion_backfill`, `etherscan_backfill`).
- `usd_basis` says how it was valued.
- A leg with no native price within two hours of it is UNPRICED, never zero.

What it changes on the wallet page:

- **`coverage_mode` becomes `backfilled`**, and a period is judged ONLY
  over the window the backfill read (`wallet_backfills.oldest_ts`).
  - A wallet read back 20 days has no 60D figure, however long ago
    RayTrack first saw it, because before the window it saw buys and never
    sells.
  - A wallet read to its first transaction has every period complete.
  - A wallet read to the age bound (`BACKFILL_MAX_DAYS`) is covered back
    to the bound.
- **Open positions are reconciled against a COMPLETE holdings snapshot**
  (`held_state`: held / partly_held / not_held). A bag the wallet no longer
  holds is not marked to market as unrealised profit.
- **Dormancy can be rebuilt from the recorded timeline** by
  `intel.dormancy.assess`, behind the judge's own 7-day floor, and says it
  was rebuilt.

Limits, stated:

- The Zerion demo key is 300 calls a day.
- Solscan's key is refused by every Pro v2 endpoint (plan).
- Alchemy RPC is enabled on eth-mainnet only.
- CoinGecko does not answer for anything older than 365 days.
- Zerion `execute` operations (bots, custom routers) are never counted as
  trades.

Measured provider behaviour is in `.claude/rules/providers.md`.

## The wallet ledger (added 2026-09-18, `.150`)

`services/wallet_ledger.py` is the one place that turns stored trades into
money: open positions, cost basis, realised and unrealised P&L, per-token
outcomes, the horizon table and the trade-by-trade replay.
`services/wallet_terminal.py` assembles the sections around it and does no
arithmetic on money of its own, so the figure on a card and the figure in a
table cannot drift apart.

### The accounting, stated

| Question | Answer |
|---|---|
| Method | Weighted average cost (`intel/positions.py`), not FIFO |
| A sale realises against | the average cost of the bag **at that moment**, over the share of it that carried a known cost |
| An unpriced buy | adds quantity and **no** cost, and lowers `cost_coverage` |
| An unpriced sell | removes quantity **and its share of the cost** |
| A sale from a bag whose cost was never known | proceeds, in `unbacked_proceeds_usd` — **never** a realised profit, and never a zero |
| Unrealised | quantity x the newest STORED price, only while that reading is under 24h old |
| A period | filters on when the TRADE happened; nothing filters on when a price was read |
| A period longer than we have watched the wallet | refused, with the days it actually covers |

**One writer, one reader.** `data/repo.py :: apply_trade_to_position` rebuilds
the position row through `intel.positions.build` rather than adjusting it in
place. Before this there were THREE implementations of average cost (repo,
`intel/positions.py`, `intel/incremental.py`) and they disagreed about exactly
the two cases above.

### Three bugs this pass found, and where each was

**A tracked buy paid in USDC was recorded at the fee.** `app.parse` sized a leg
from the wallet's native balance change, so a purchase paid in a stablecoin or
in wrapped SOL it already held arrived as ~$0.01. `audit/watch.py :: buys` had
been fixed for exactly this in `.131`/`.133`; the tracked-wallet parser had
not, and that one feeds the COST BASIS. `flows.py` now reads the payment from
where the wallet ENDED UP (`accountData[].tokenBalanceChanges`), net, with a
third-token payment stored UNPRICED rather than at zero.

**An unpriced sell left its cost behind.** Quantity left the bag and the cost
did not, so the average entry rose on every exit nobody could price -- the
wallet then showed a higher entry than it paid, and a smaller profit than it
made, for the rest of that position's life.

**`alert_performance.status='done'` is a value nothing writes.** The worker
stores `'ok'` (or `'unreadable'`), and five readers across `services/` filtered
for `'done'`: `wallet_perf.graded_alerts`, `_FINAL_OUTCOME`, the `consistent`
ranking, `wallet_intel.discovery_stats`. Every win rate, median ROI and outcome
therefore read as ungraded in production. It survived because the TESTS
inserted `'done'` by hand, so each reader was asserted against a spelling the
writer does not produce -- the "assert the call, not the helper" rule, wearing
a different hat. `repo.measured_sql()` is now the one place that decides, and
it accepts both.

### What a market cap on a trade means

Three states, never collapsed:

* **recorded** — a reading taken at the time, with its basis
  (`read_at_detection` is the snapshot the judge took seconds after the fill;
  `cached_reading` is the last reading the bot held)
* **derived** — that trade's own execution price x the supply the latest
  reading implies. Arithmetic, not a measurement, and labelled on the row
* **unknown** — nothing to say

A detection cap is never presented as an execution cap.

### What a wallet page can and cannot say

| | tracked wallet | every other wallet |
|---|---|---|
| Buys | every swap | only the ones that alerted |
| Sells | every swap | **never seen** |
| Holdings | what the ledger has seen it keep | what it BOUGHT — not proof it still holds |
| Realised PnL | real | usually unknown |
| Transfers / funding / airdrops | recorded | empty |

`coverage_mode` is `tracked` or `alerted_buys_only` on every response, and the
page prints which one it is rather than letting the reader assume.

## Dormant on the web is not /dormantlist

Two answers to one question, and they are allowed to differ:

| | `/dormantlist` (Telegram) | `/admin/dormant` (web) |
|---|---|---|
| Source | `audit/watch.py` in-memory watch state | `alert_intel`, durable |
| Scope | one room, one live watch | everything ever judged |
| Lifetime | gone when the watch ends | permanent |
| Recomputes? | reads the chain on open | never — the verdict is frozen |

The web one is what §31 requires an export to be built from: the database, not
a chat's current state. It keeps answering after the token is unwatched, which
is usually exactly when somebody wants the file.

`services/dormant.py` owns it. One `_where()` feeds the list, its count and the
export, so a screen that says 24 produces a file of 24.

### An old timestamp is still not dormancy

The page cannot be filtered on age alone into looking like a finding.
`verified_only` filters on the CONFIDENCE the scorer produced — a comparison
against the wallet's own history — never on the gap length. A 90-day pause by a
wallet that always pauses 80 days is listed, sorted top by "longest gap", and
is *not* verified; a 17-day pause by a wallet that usually pauses two days is.
`test_an_old_timestamp_alone_is_never_dormancy` asserts exactly that ordering.

A wallet that traded through its supposed quiet period is shown with the
contradiction on the row rather than filtered out. "We checked and it was not
dormant" is a finding; an absent row is not.

## Co-trading is the only relationship we can derive

`funding_edges` and `token_transfers` have no writer, so funding-based
inference cannot run at all. Co-occurrence can, and is dangerous precisely
because it always produces something — "both bought TOAD" is true of four
hundred wallets.

So `wallet_intel.derive_cotrading` has three guards, and all three are tested:

| Guard | Value | Stops |
|---|---|---|
| `TOGETHER_ON_TOKENS` | 3 | one shared contract being a relationship |
| `CROWD_MAX` | 40 | a busy launch relating everybody on it |
| `TOGETHER_WITHIN` | 6h | two wallets months apart being "together" |

Even then the score is capped at 0.75 and the confidence at `likely`. Common
ownership is not claimed, and `confirmed` does not exist in this vocabulary.

## `pytest` costs nothing, by construction

It used to collect `test_e2e.py`, `test_parse.py` and `test_policy.py` — manual
scripts that read `../.helius_key` **at import** and make live calls. A bare
`pytest` therefore either crashed on collection or spent credits, depending on
whether the key file happened to exist.

Three things now prevent that:

* `conftest.collect_ignore` names the ten script-shaped files, so they stay
  runnable by hand and a genuinely new `test_*.py` is still collected.
* The three scripts read the key inside `_helius_key()`, called at run time.
* **A session-wide socket guard** fails any outbound connection to a
  non-loopback address with `NetworkBlocked` and the address it wanted.
  Loopback stays open so `TestClient` and SQLite still work.

A test that genuinely needs a provider marks itself `@pytest.mark.live` and is
skipped unless `--live` is passed. The guard is patched on `socket.socket`
rather than on httpx, because the point is to catch the call nobody remembered
to mock — including one made by a library this repo has never heard of.

Two suites, deliberately:

    python tests.py      3,399 checks — one per bug that actually shipped
    pytest               13 golden tests — conclusions that must not drift

## A new pool is not a deployment (added 2026-09-10)

The distinction the whole deployment feature rests on, and the one it was
originally built without.

`services/deploy_feed.py` watches GeckoTerminal for new POOLS. That is a real
signal and it is not deployment detection: a token can exist with no pool, or
get one hours later, and in both cases the pool feed either misses it or dates
it wrong. `services/deploy_mints.py` is the other half -- an address-less
`eth_getLogs` for `Transfer` from the zero address, which is the log a token
emits when it first mints, whether or not a pool ever follows.

### What each chain can actually do, measured 2026-09-10

| chain | creation detection | how |
|---|---|---|
| ethereum | **yes** | address-less `eth_getLogs` via `eth.drpc.org` -- 79 tokens / 30 blocks, 342ms |
| base | **yes** | same, `mainnet.base.org` -- 83 tokens / 200 blocks, 504ms |
| robinhood | **yes** | same, its own RPC -- 12 tokens / 200 blocks, 650ms |
| bnb | **no** | four public RPCs tried, all refuse an address-less log query |
| solana | **no** | the SPL token program emits >100 signatures per SECOND; paging it is not viable on any budget |

Ethereum needs a NAMED endpoint: `publicnode`, which the rest of the bot uses,
refuses address-less queries outright. `deploy_mints.LOG_RPC` overrides that
one call rather than moving the shared endpoint, which would change every
other call the bot makes.

Those two `no` rows are not bugs to work around. They are in
`deploy_mints.COVERAGE`, read by `/health` and the tests, so "no deployments on
BNB" reads as an absent capability rather than a quiet chain.

## Collection is not alerting (added 2026-09-10)

The single worst defect found in the deployment pass, and it was in two places:

```python
chats = deploy_settings.enabled_chats()
if chats:                      # app.py, and again inside pass_once
    ...
```

With `/deployintel` off in every room, **nothing was collected at all** -- and
the permanent deployment record is what every later first-ever and dormancy
verdict is built from. It cannot be reconstructed afterwards. §41 Case H asks
for the raw event either way, and it could not pass by construction.

Now `deploy_worker.collect` runs on its own `COLLECT_CHAINS` list on every
pass, regardless of who is listening, and only the SEND is gated per chat.
Measured after the change: 217 deployments across five chains in 13 provider
calls with zero chats enabled, 122 of them with no pool at all.

## The three merge rules

Two feeds see one launch, and `record_deployment` upserts on (chain, token).
Each rule below was a bug before it was a rule:

* **`deployed_at` takes the EARLIEST.** COALESCE keeps whichever feed wrote a
  value first. The creation scan stores no timestamp until it enriches; the
  pool feed then arrives with the POOL's creation time, and COALESCE stamped
  that on the row as the deployment time. §41 Case B is exactly this.
* **`stage` and `status` only move forward.** `stage` is never NULL, so a
  later stage-1 sighting of an already-enriched token reset it to 1 -- paying
  to enrich it twice and making it eligible to alert again.
* **`source` accumulates.** `first_source` records which feed saw it first
  (the interesting fact: "we knew before it had a pool"); `sources` holds
  every feed that has seen it.

## Priority is not liquidity

The worker sorted candidates by `-(liq_usd or 0)`. On a measured pass -- 111
detections, budget 12 -- the deepest pools bought the entire budget, so a
dormant whale's $1.1k launch was never examined. §22 forbids this by name.

`intel/deploy_priority.py` scores from what is already local: known wealth,
dormancy against our own deployment history, prior launch outcomes, funding
that landed shortly before, and liquidity **capped at 15 of 100**. Measured:
a rich dormant deployer on a $1.1k pool scores 100; an unknown wallet on a $2M
pool scores 25.

**`.147`: what kind of launch, as well as who.** A pool on a supported
launchpad's venue and a mint the scan proved was a creation each add 8 -- less
than any WHO signal, enough to rank a real launch above an unattributed pool
or an unproven mint [TEST]. The reason is measured, not assumed: on
2026-09-16 only **33.6%** of launchpad launches were assessed before going
stale, and 97.5% of the queue's work sat in the LOW band [LIVE]. Whether the
weights move that number has to be read from production after a day
(`outcomes_24h.value_coverage.launchpad`) [LIMITATION]. Venue is the weakest
launchpad evidence: it buys a triage slot, never a label.

An absent input scores zero rather than an average, because a priority score
is a spending decision and a generous prior would spread the budget uniformly
again. What protects the unknown wallet is not a prior -- it is
`claim_for_enrichment` coming back for it next pass, because nothing is
discarded any more.

## The deployment queue

`RAW -> QUEUED -> ENRICHED | FILTERED | FAILED -> ALERTED`, forward only. A
candidate that misses the budget stays QUEUED and is re-ranked next pass; a
provider failure marks FAILED with the error and retries with backoff, bounded
by `max_attempts`. Before this the budget did not defer work, it discarded it.

## The deployer is four roles, not one

On a factory chain the EOA that sent the transaction and the address the
explorer calls the creator are **different addresses**, and both are correct to
different questions. The disagreement used to be flattened into a `reason`
string with the explorer's answer discarded -- so the one case where the roles
genuinely differ was also the case where one was thrown away.

Stored separately now: `initiator` (the EOA, and what the card names),
`creator` (the explorer's answer) with `creator_source`, `factory` (the
contract the EOA called), and `deployer_role`. Live on Base, three tokens:
all three `factory_user`, one with `initiator != creator` and quality
correctly `partial`.

On Solana the fee payer of the creation transaction IS the human, because the
user signs the create instruction even for launchpad tokens -- which is why the
EVM factory problem has no Solana equivalent. The mint authority is a real and
different role and is deliberately NOT read: it costs a `getAccountInfo` per
deployment, so it stays UNKNOWN rather than being assumed equal to the payer.

## The export is still the filter: deployments (added 2026-09-17, `.147`)

The rule above was structural for wallets and had quietly lapsed for
deployments. `/deployments/export` took the window and trigger, while the page
beside its buttons had grown chain, launchpad, tradeability, risk,
actionability and signal filters -- a Solana-only, ACTIONABLE-only view
downloaded every chain's alerts. `deploy_store.recent_alerts(**filters)` now
applies the list's own `_recent_where` as a subquery on the deployment, so
the page and the file share one builder again [TEST].

## Postgres, statically (added 2026-09-17)

The static read [CODE] was: `BOOL_` becomes `BOOLEAN` on Postgres while the
schema writes `DEFAULT 0/1`, writers insert `1`/`0` and queries compare
`ok=0` and `SUM(cache_hit)`, so the first boot against `DATABASE_URL` should
fail at schema creation. It did -- see below.

## Postgres and the autonomous subsystem (added 2026-09-23, phase 2)

**BLOCKED, and said as BLOCKED.** The brief for this phase asked for the
autonomous subsystem to be verified on PostgreSQL. It was not, and it could
not be from the machine it was written on: there is no PostgreSQL server, no
Docker, no conda and no installable Windows build of either (`initdb`, `psql`
and `docker` are all absent; `pip` has no Windows wheel for an embedded
server). Railway has no `DATABASE_URL`, so there is no production Postgres to
point at either. Nothing below should be read as "it ran".

What WAS done, and what each thing is worth:

| Check | Result | What it cannot catch |
|---|---|---|
| Every statement the subsystem ISSUES, captured at execution and read with a PostgreSQL grammar (sqlglot 30.19, `postgres` dialect) after `engine.to_pyformat` | **141 distinct statements, 141 parse** | a type mismatch, a missing index, a locking or transaction problem, anything about performance |
| All 58 table DDLs and 82 indexes through `engine.ddl(..., for_backend="postgres")`, read with the same grammar | **58/58 and 82/82 parse** | that the server accepts them |
| All 14 `/admin/api/autonomous` routes driven against a live store while recording their SQL | **14/14, no 5xx** | the same |
| The SQLite-only spellings this repo has actually paid for | none present | a spelling nobody has been bitten by yet |

The four phase-2 tables (`autonomous_*`) are additive, were created in phase 1
under schema 27, and use only the `PK_`/`TEXT_`/`INT_`/`REAL_`/`BOOL_`/`JSON_`
macros that `engine.ddl` already translates. Phase 2 added **no new table, no
new index and no new column** -- only queries.

`test_the_autonomous_sql_is_spelled_for_both_backends` pins the mechanical
half of this so it cannot regress without a server.

## Postgres, measured (added 2026-09-17, `.149`)

Run against a throwaway Postgres 16.15 cluster (UTF-8) on the development
machine [LOCAL]. **Not production:** Railway has no `DATABASE_URL` set and
`/health` still reports `store.backend: sqlite` [LIVE].

| Found | Where | Effect before the fix | Fix |
|---|---|---|---|
| `BOOL_ ... DEFAULT 1` on BOOLEAN | 8 tables | `chains`, `watch_targets`, `alert_followups`, `discovery_wallets`, `api_usage`, `funding_edges`, `wallet_watchers`, `deployintel_settings` never created; their 9 indexes failed | `BOOL_` is `SMALLINT` on Postgres, matching SQLite's integers and the ~30 queries written that way; Python bools bind as 0/1 (`engine._bools_as_ints`) |
| Literal `'?'` in SQL | `deploy_store.resolution_breakdown` (`COALESCE(source,'?')`) | "2 placeholders but 1 parameter" -- Health and the queue view lost the resolution split | `engine.to_pyformat` is quote-aware |
| Literal `%` in SQL | `wallet_perf` Fresh ranking (`LIKE '%fresh%'`) | psycopg read it as a placeholder | every literal `%` is doubled |
| Two-argument `MAX`/`MIN` | `registry._touch_registry`, `deploy_store.release` | every wallet sighting's registry upsert failed; a parked candidate could not be released | `GREATEST`/`LEAST`, registered on SQLite with Postgres's NULL-ignoring meaning |

Verified after the fixes, on Postgres and again on SQLite [LOCAL]:

- `store.setup()`: 53 tables, 65 indexes, no errors.
- The QA seed through the real write paths (`record.watch_alert`,
  `deploy_store.record_*`, `repo.*`, scans, tracking, watchers).
- All **101** admin GET routes, plus filter variants: no error (the only
  non-200s are the 422s for routes that require a query parameter).
- **45** write paths through the admin API and the worker-side store
  functions (status moves, watcher add/pause, token and wallet tracking,
  deploy settings, bulk status, usage record/flush, followups, daily-report
  claim/send, deployment claim/retire/release/sweep, queue health and
  outcomes, surveillance, funnel): 45/45 clean on both backends.
- Durable cache put/get/sweep, mint-scan cursors, scan diffs,
  `tracking_service.enable`.
- `migrate.import_legacy()` from a populated legacy file: 20 trades, 3 tokens,
  3 alerts; idempotent on the second run.

**Postgres is LOCALLY VERIFIED, not LIVE VERIFIED.** Nothing here measured
Postgres latency at production volume, connection loss mid-pass, or the
single-connection lock under Railway load [LIMITATION].

## Still open

- **`db.events` is pruned after 7 days**, so `db.position` degrades further with
  age. It is only used by the legacy tracked-wallet path.
- **EVM has no position walk.** `watch.token_position` is Solana-only, so a Base
  or Ethereum DCA card gets `UNKNOWN` and says so rather than guessing.

  **That was only true of the DCA card.** Corrected 2026-09-11, `.126`: the
  DORMANT card reached the same Solana-only walk through
  `watch.backfill_positions`, which had no chain guard at all, and then recorded
  each failed walk in `posAt` — the field whose meaning is "this position HAS
  been read". `value_positions` valued the row on the strength of it, found
  `heldTokens` defaulted to 0, and printed **"sold out · P&L +$0"** about a
  wallet nobody had read. Reported on a 58-row $ASTEROID list where every row
  said it. A failure is recorded under `posFailedAt` now, `positions_readable()`
  owns the chain question for both the backfill and the card's staleness check,
  and the card states the limitation once instead of leaving an empty line on
  every row. The lesson is the one `backfill_gaps` already carries twenty lines
  up: **a fix applied to one of two sibling backfills is half a fix**, and the
  half that was missed is the one nobody re-read.
- ~~**Nothing writes `data.transactions`**~~ -- resolved in `.124`: the Helius
  webhook writes it (see the note at the top). `bot`/`arbitrage` scores can
  only be as complete as the tracked wallets' delivered transactions.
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

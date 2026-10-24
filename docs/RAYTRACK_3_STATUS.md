# RayTrack 3 — the master brief, tracked against reality

The 12-phase product brief, with what is built, what is verified, what is
not, and what needs a person. Written to be the resume point: a later
session should read this before starting anything in it.

**Read first:** `RAYTRACK_OBJECTIVE.md` (what the product is for),
**RETIRED IN `.383`: the DEX Radar and the deployment ("deploy intel")
pipeline are both gone.** Every radar and deployment row below is HISTORY,
kept because it records what was built and why; none of it is running.
`docs/ARCHIVE_RADAR_AND_DEPLOYMENT_TRACKING.md` is the one live document
about either.

---

## CURRENT STATE — 2026-10-24 (releases `.496`–`.503`)

**Everything below this section is HISTORY** (the 2026-09/10 brief as it
was tracked then). Read this section for what is true now; do not re-open
an old row as a task without checking it against the source.

**Live and verified on production** (`/health` `state.build` says
`compatibility: verified` -- the served dashboard was built from exactly
the deployed source -- with the commit Railway deployed):
- **Deploy truth** (`.501`): Health page Build card + /health
  `state.build` (`dashboard/build_info.py`); a stale `dashboard/web/dist`
  fails the gate. "Is it live?" is answered there, never from release notes.
- **Telegram cards**: size-tiered tracked buy cards (`.496`) and watch cards
  (`.497`: $1k+ Wallet box + potential verdict, $5k+ Signals box, dormant
  first buy at least detailed, buyer address tap-to-copy). `/scan`'s
  default card is unchanged.
- **Providers**: key pools for every provider (`NAME_API_KEYS`) and Helius
  (`HELIUS_API_KEYS`); GeckoTerminal 429s fall back to CoinGecko onchain
  keys (`.498`); one spent Helius key never blocks a read the pool can
  serve -- checkup, backfill, winner excavation (`.502`).
- **Dashboard**: Signal Scoreboard (Intelligence), smart-money map (token
  page), trade replay + follow simulator (wallet page) (`.499`); the top
  bar is health, Live and one Status menu, trails on detail pages only
  (`.503`). Light and dark themes share one token set (`dashboard.md`).
- **Wallet intelligence**: one wallet store, Discovery (notable holders /
  top traders / both; top 30, 100 above a VERIFIED $50M cap), the
  good-wallet roster with PERMANENT membership (only the owner removes,
  re-add is explicit), 30D/60D/90D win rates from the ledger's records,
  Recent checkup (incremental, never moves membership), dormant wallets
  kept and read deepest. Rules: `services.md`, `wallet-ledger.md`.

**Known limitations (current, honest):**
- The trade replay's drawdown is measured at trades only.
- A CoinGecko key pool only helps with keys from separate accounts.
- `token_performance_snapshots` is unbounded (`wallet-ledger.md`).
- BNB and Robinhood are watch-and-price only (no holder list or history).
- The good roster is small because the measured population is small
  (`state.roster_funnel`), not because a rule is broken.

**Not done / needs a person:** regenerate the Helius keys pasted in chat
(2026-10-21) and replace them in Railway; reference screenshots for any
further visual redesign must be supplied in the session (the 2026-10-15
set is not on disk).

---

## The three findings that reordered the work

**1. Alpha had never delivered anything, and two gates were shut.**
Production reported 33 producers LIVE and `emitted: 0` — which reads as a
contradiction and is not. LIVE means "a function exists that could emit
this". `OPS_ENABLED` stopped every producer before it dispatched, and past
that no room had a routing rule, so `decide()` returned `NOT_CONFIGURED`.
Switching ops on alone would still have delivered nothing.

**2. No alert has fired at all.** Two `/health` reads hours apart:

```
trades           141,015 -> 157,007   +15,992     ingest is healthy
alert_intel        1,383 ->   1,383        +0     nothing alerted
wallet_profiles    1,015 ->   1,015        +0
```

This is **upstream of everything above** and is still open — see BLOCKED.

**3. The shadow engines were eating the disk.** In the same window:

```
learning_outcomes        2,834,104 -> 3,101,336   +267,232
autonomous_checkpoints   2,051,835 -> 2,253,240   +201,405
learning_features          796,879 ->   873,753    +76,874
```

~550,000 rows in one afternoon, into the volume that hit 100% last week
and took every write down with it. All three defaulted to ON and nobody
had ever set them.

---

## DONE (HISTORY — the 2026-09 brief)

| Phase | What | Evidence |
|---|---|---|
| 1 | **Home room routed by default.** Wallet, cluster, deployment, funding, market, intelligence → IMMEDIATE. Operational families → admin DM. Seeded ONCE by marker, so switching a family off is not undone by the next deploy. | `test_the_home_room_is_routed_by_default_and_no_other_room_is` |
| 1 | **Alpha pipeline diagnostics** on `/health`: detected / persisted / dispatched / delivered, each with a timestamp and a 24h count, plus a sentence naming the first stage that explains a gap. | same test; verified against a live-shaped store |
| 2 | **All three shadow engines retired whole** (autonomous engine, pattern layer, learning layer): code, routes, pages, workers and 24 tables, dropped on the reclaim pass. The live wallet cursors (`pattern_cursors`) kept. See `docs/ARCHIVE_AUTONOMOUS_AND_LEARNING.md`. | `test_the_retired_engines_tables_go_and_the_wallet_cursors_stay`, `test_no_live_module_imports_the_retired_engines` |
| 4 | **Radar escalation.** The funnel had no middle — `escalate()` existed and nothing called it, so every candidate aged out. Now promotes on a tracked-wallet buy, several buys, liquidity growth, or a deliberate choice, recording which. | `test_a_candidate_is_escalated_only_on_evidence_and_the_reason_is_kept` |
| 6 | **`/dexradar`**, home rooms only, in `/help`. Card is pure — `audit/` still imports nothing from `services/`. | `test_dexradar_answers_in_the_home_room_and_nowhere_else` |
| 3 | **Watch stores joined, both directions.** `watch_service.start` already synced Telegram → `token_watches`; `/watchlist` now shows what the radar found, in its own section. | rendered both states; see LIMITATION |

Earlier in the same programme (shipped `.251`–`.252`): radar controls
(chains, presets, manual CAs, watchlist linking), nine presets, ranges,
`dev_sold` and holder bounds.

---

## LIMITATION — read before trusting the above

- **`/watchlist` shows a radar SECTION, it is not one merged list.** A
  token this room chose and a token the radar promoted are different
  claims, and the buttons under the list only act on the first. A single
  merged list would offer an Unwatch that does nothing to half of it. The
  underlying stores are still `watch_targets` and `token_watches`; what is
  unified is the *view* and the write path, not the tables.
- **Holders and `dev_sold` answer for a subset.** Both read this bot's own
  records, so a preset using them matches less than it looks like it
  should, and refuses the rest rather than guessing.
- **`retire_shadow_data` does not shrink the file.** SQLite frees pages for
  reuse; the volume figure will not drop until a VACUUM, which needs free
  space equal to the database size. Growth stops immediately; the number
  on `/health` will not.

---

## THE ALPHA ANSWER — measured 2026-09-30

The diagnostic answered its own question on the first deploy that carried
it, and corrected me in the process:

```
detected_24h      0     watch_events is empty
persisted_24h     0     no alert has fired
dispatched_24h   19     nineteen signals DID reach the routing layer
delivered_24h     0     none of them was sent
```

**Two separate faults, not one.**

1. **Delivery.** 19 signals routed, 0 sent. `OPS_ROUTING_ENABLED` is
   **False** — observe mode, where everything routes into `ops_deliveries`
   and nothing leaves the process. Combined with no routes existing, that
   is why nothing has ever arrived. `.253` seeds the routes; the variable
   is still needed.
2. **Detection.** `watch_events` has had no row in 24 hours, so the wallet
   alert path is producing nothing at all. That is upstream of everything
   else and is still open.

The first version of this diagnostic reported `IDLE — the watcher has
recorded nothing`, which was true and useless: it assumed the four stages
were a chain, so an empty first stage masked nineteen things stuck at the
fourth. The deployment worker and the engine sink dispatch WITHOUT passing
through `watch_events`. It names the most actionable gap now.

## BLOCKED — needs a person

1. **`OPS_ENABLED=1`** — set by the owner 2026-09-30. ✅
2. **`OPS_ROUTING_ENABLED=1`** — NOT set. Without it everything routes and
   nothing sends, which is exactly what production shows. This is the one
   variable between here and the first alert arriving.
3. ~~**Why `watch_events` is empty.**~~ **ANSWERED 2026-10-01, and it was
   not a fault.** `watch_events` is `audit/watch.py`'s table: a room
   watching a token, a buy judged worth an alert. The WALLET-FIRST engine
   — which is what this bot now is — never writes it;
   `wallet_alpha.observe_trade` opens a token watch and appends to
   `token_watch_events`. Empty meant "the old watcher saw nothing", which
   says nothing about the engine. `pipeline_health` counted only the first
   and therefore reported DETECTED 0 about the working half. Both are
   counted now and shown apart, and `/ops/overview` serves the four stages
   to the Operations page — they had been computed correctly for several
   releases and served to no route at all.
4. **Railway disk** cannot be measured from here beyond `/health`'s own
   report, and the file will not shrink without a VACUUM. Growth stops
   immediately; the number does not move.

---

## RECONCILED 2026-09-30 — what is genuinely done (HISTORY; the Frontend row is superseded: every page was redesigned 2026-10-14/15 and since)

Audited against the master brief rather than against what was written.
Statuses here mean the BEHAVIOUR works, not that code exists.

| Requirement | Status | Evidence |
|---|---|---|
| Radar is a scanner | **PASS** | chain + conditions -> universe judged, per-token verdict, one bound named per rejection |
| Radar filter groups | **PARTIAL** | Market (now with volume and 24h price change), Activity, Holders, Dev, Source. Missing: curve/migration, social, sniper/bundle/insider/top-10 % — these genuinely need a call per token |
| Token universe visible | **PASS** | `evaluate_universe`, computed not stored |
| `/watchlist` -> radar | **PASS** | `watch_service.start` -> `wallet_alpha.watch_manually` |
| radar -> `/watchlist` | **PARTIAL** | shown as its own section; no write-back |
| Removal syncs | **PASS** | `/unwatch` archives the MANUAL watch; a wallet-triggered one is left alone |
| `/dexradar` | **PARTIAL** | routed, home-gated, renders; never executed in a real group |
| `/help` | **PASS** | listed |
| Home-group default | **PARTIAL** | seeded once + fallback chat; not yet observed on a production pass |
| Alpha reaches Telegram | **FAIL** | `delivered_24h: 0`. One variable left: `OPS_ROUTING_ENABLED=1`. The empty `watch_events` is EXPLAINED — see below — and was never the blocker |
| Alpha diagnostics | **PASS** | four stages live; corrected its own false IDLE |
| Track button works | **PASS** | was a loop; now starts a live subscription |
| Wallet XLSX | **PARTIAL** | 6 of 8: Overview, Dormant, Rankings, Top Wallets, Candidates, Watchers. See below for the two that are not row datasets |
| Discovery 20/page | **PASS** | one constant, three uses |
| Frontend redesign | **PARTIAL** | Radar pages only. Wallets/Discovery/Alpha/Watchlist/Settings untouched |
| API utilization audit | **PASS** | two findings, both fixed; see the section below |
| Provenance | **FAIL** | not started |
| Engines retired | **PASS** | production `enabled=False, passes=0, last_pass_ts=None` |
| Retention safety | **PASS** | derived emptied, intelligence untouched, Postgres-portable |
| Disk before/after | **BLOCKED** | `/health` table counts are cached; unmeasurable from outside |

### The two tabs with no export, and why

`Compare` and `Behaviour` are the remaining two, and neither is a
filtered row dataset:

- **Compare** POSTs a handful of wallets somebody picked and returns a
  side-by-side. There is no filter to honour and no "what matched" — the
  wallets in it are already exportable from Overview, filtered.
- **Behaviour** reads `/intelligence?limit=15` (50 max): a SUMMARY
  object, not a list of rows.

Adding an "Export" to either would hand back whatever was on screen,
which is the substitution §18 names explicitly. If a dataset export is
wanted there, the reader has to return rows first.

### The two corrections this audit produced

1. **Activity filters were never provider-bound.** Transactions, buys,
   sells, buy/sell ratio, unique buyers, tracked buyers and dev-holding %
   all come from `trades` and `positions`, which are ours. Calling them
   impossible was wrong and cost a round.
2. **Watch sync was called done when only ADD worked.** Removal was never
   wired, and an asymmetric sync is worse than none — it looks correct
   until somebody unwatches.

## SHIPPED SINCE THIS TABLE WAS WRITTEN

| Phase | What | State |
|---|---|---|
| 5 | Radar as a scanner: grouped filter sections, token-universe table, qualification/rejection per token | **PASS**. `FILTER_GROUPS` is one list read by the API and the page; `evaluate_universe` returns every launch judged, with the reason each failed |
| 7 | Wallet XLSX exports across every tab | **PASS**. `openpyxl==3.1.5` is pinned; Top, Candidates and Watchers each export. The import stays lazy — pinned is not installed |
| 8 | Discovery redesign, ~20 rows a page | **PASS**. `HISTORY_PAGE = 20` |

**And the default was wrong until `.259`.** The scanner shipped correct and
the PANEL asked it the wrong question: no preset picked meant no bounds,
`passes({})` is vacuously true, so every launch of the last 48 hours came
back “qualifying” while nine presets sat switched on and unasked.
Empty conditions now mean every enabled preset, ANY of which qualifies a
token, and the row names the one that took it. Filed under the rule it
belongs to: **a screen that cannot fail is not a filter.**

## §13 — THE API-UTILIZATION AUDIT, DONE 2026-10-01

Ran mechanically (every dict key a `providers/` module produces, against
every read anywhere else) and then by hand over `audit/market.py` and the
deployment feed. Two findings, both now fixed, and one retraction.

**1. The deployment feed was throwing away volume and price change.**
GeckoTerminal's `new_pools` row carries `volume_usd.h24` and
`price_change_percentage.h24` beside the `fdv_usd` and `reserve_in_usd`
the table already stores. `deploy_feed._event` kept two and dropped two.
Consequence: `passes` has had a `min_volume` bound the whole time that
could only ever answer *"quiet (no volume_24h in the listing)"*, and this
document had price change filed under **needs a provider call per token**.
It needs no call at all. Both are columns on `deployments` now, both are
bounds, and two default presets use them.

**2. A saved preset was scanning with most of its conditions missing.**
Not a utilization finding — found on the way. `/radar/scan?preset_id=`
extracted the preset's bounds through a hand-written tuple of eleven
column names; the radar had grown to twenty-five. **Fourteen were
silently dropped**, including every activity bound, so the preset
"Wallets we track bought it" scanned with no bound at all and qualified
the entire feed. It reads as a radar that is working. `FILTER_GROUPS` is
the one list both sides read now.

**Retraction.** The mechanical pass flagged `alchemy.price_history` and
`coingecko.price_history` as having no caller. They are reached through
`providers/prices.py`, which `wallet_backfill.run` uses. Not dead.

**Genuinely unused capability, and why each stays that way:**

| Capability | State |
|---|---|
| GoPlus (honeypot, taxes, owner flags) | Listed, no key, not integrated. It is the cheapest route to §3C's missing *security* filters |
| SolanaFM | Listed, no key. Would be a third Solana history index |
| Solscan account endpoints | Key's plan refuses them (401). Paid for, unusable |
| Nansen | Paid, OFF by default (`NANSEN_ENABLED=1`) — the owner's choice, not a gap |
| DexScreener `volume1h/6h`, `change5m/1h/6h`, `buys/sells 1h` | Parsed by `market_for` and shown on cards. NOT stored on `deployments`, so not radar bounds — they would need a call per token, which the 24h pair does not |

---

## NOT STARTED (HISTORY — both rows were done after this was written: the UX pass and redesign 2026-10-14/15; provenance via `market_state.describe`, coverage and the build record)

| Phase | What | Size | Note |
|---|---|---|---|
| 9 | Dashboard UX pass on Wallets / Discovery / Alpha / Settings | L | Last: it renders whatever the phases above produce |
| 14/17 | Provenance: every printed number able to say where it came from | L | Partly present (`market_state.describe`); not uniform |

**The shape §3C's filters must take.** Volume, buy/sell ratio, fresh-wallet
buys, sniper/bundle % and top-10 holder % each need a provider call per
token. The universe is a day of launches, so they cannot be bounds in the
cheap filter — they belong in a second stage that enriches the survivors:

    universe (free) -> cheap filter -> survivors -> [enrich] -> escalate

Putting them in the first stage turns opening the radar into a bill, which
is the one thing this funnel is built to prevent.

---

## Rules this phase paid for

- **A test that clears an env var is asserting a DEFAULT.** 17 tests popped
  `AUTONOMOUS_ENGINE` to prove the engine ran with nothing set. Flipping
  the default failed all of them correctly. A test about behaviour must ask
  for the behaviour; the default belongs in one test of its own.
- **Reloading a contract module does not reach its importers.**
  `autonomous/engine.py` does `from . import contract as c` and keeps the
  old object. The gates read `os.environ` at call time, so setting the
  variable is the whole fix and the reload was noise.
- **Do not edit source while the suite is running.** Tests that parse files
  read them live; four failures appeared that were artefacts of a mid-run
  edit, not of the code.
- **Heredocs eat backslashes** (twice this session). `ast.parse` before
  writing caught both; `chr(10)` is the way through.

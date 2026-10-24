# RayTrack project map

Where each concern lives, so a task starts with a Grep in the right file
instead of a tour of the tree. Each line names the canonical owner; if two
files seem to own one fact, the one named here wins.
`test_the_claude_project_map_names_real_files` checks that every path in
backticks exists.

## Backend runtime

| File | Owns |
|---|---|
| `app.py` | FastAPI app, the Helius webhook (`parse`, `_record_leg`, `_record_flows`), the follow-up worker, the Base sweep, boot tasks, `/health` |
| `config.py` | Environment and thresholds. Never hardcode secrets |
| `flows.py` | One webhook transaction becomes trades, transfers and funding. Pure: no clock, no price, no DB |
| `store.py` | The system registry of records (`wallets.json`, 84 rows): /list, /top and the /health counts. NOT the webhook set — `personal.py` is (`.154`) |
| `db.py` | Legacy SQLite: dedup, cooldowns, follow-ups, events (pruned after 7 days, a rowid step per hold of its lock) |
| `offloop.py`, `loop_watch.py` | A worker's store pass in a thread (`offloop.run`: one copy per pass, a bounded pool); the event-loop stall watchdog (/health `state.loop`) |
| `repairs.py` | Failed reads remembered and retried |
| `usage.py`, `quota.py` | Helius spend, daily ceilings on paid commands |

## Providers (all free; no paid provider may be added)

| File | Provider |
|---|---|
| `audit/helius.py` | Helius client: throttling, retries, call accounting |
| `audit/solana.py` | Solana chain reads |
| `audit/answers.py` | `MalformedResponse`: a provider answered in a shape we cannot read (Discovery files it MALFORMED_RESPONSE, never our bug) |
| `audit/evm.py`, `audit/evm_record.py` | Base and Ethereum: RPC, Blockscout, swap logs, EVM trading record |
| `audit/chains.py` | Chain registry and per-chain capabilities (`EVM_CHAINS` vs `EVM_WATCHABLE`) |
| `audit/market.py` | Market data: `market_for` = DexScreener, then Jupiter, then GeckoTerminal. Use it, not `get_market` |
| `audit/gecko.py` | Every GeckoTerminal GET: the public host, then CoinGecko onchain with `COINGECKO_API_KEY(S)` on its 429 |
| `audit/gmgn.py` | GMGN trading records (Solana) |
| `audit/store.py`, `data/cache.py` | In-process caches, and the durable TTL cache that survives redeploys |
| `enrich.py`, `holders.py` | Token metadata via Helius, holder counts |
| `validate_chains.py` | Probe what each chain can actually do today |
| `providers/core.py` | v35: every optional provider's pacing, coalescing, backoff, cooldown, budget, cache and usage rows |
| `providers/registry.py` | PRIMARY/SECONDARY/FALLBACK per chain and data kind; `status()` (env names only) |
| `providers/zerion.py`, `providers/alchemy.py`, `providers/coingecko.py`, `providers/etherscan.py`, `providers/solscan.py` | One module per provider; measured limits in `.claude/rules/providers.md` |
| `providers/solana_history.py`, `providers/evm_pairing.py`, `providers/prices.py` | Helius history pages, EVM transfer pairing, native price at an hour |

## Alerts and the watcher

| File | Owns |
|---|---|
| `audit/watch.py` | Watches, the judges (`judge`, `judge_base`), buy detection, position backfills |
| `audit/worth.py` | The one decision on what a wallet is worth |
| `intel/dormancy.py`, `intel/significance.py`, `intel/signal.py` | Dormancy verdict, buy significance, the SIGNAL SCORE |
| `data/record.py` | Alert → durable rows (`watch_alert`, buy evidence) |
| `data/followup.py`, `services/tracking_service.py` | What the wallet did after the alert, and who asked to hear it |
| `services/tracked_wallets.py` | THE Track: `/add`, the dashboard Track modal and Candidates all call `track()`; rooms are Home + Godfather only (`personal.tracking_rooms`); `performance()` feeds Tracked Wallet Performance |
| `services/confluence.py` | Tracked-wallet confluence (2+ independent wallets buying one token in a window) and distribution (3+ selling): one detector over live `trades`, one card per tier |
| `services/alert_brief.py` | The stored reads behind a size-tiered tracked BUY card: `plan(tier)` names them (none below detailed; entries/trades/facts, +intel for a dormant wallet, +funder at full; <= `MAX_READS` 5), `gather` runs them in `app.evaluate`'s ONE `asyncio.to_thread` hop a leg, `derive`/`brief_from` are pure (the fixtures call them). A failed read is named in `failed` and leaves nothing |
| `services/wallet_potential.py` | THE potential verdict on an alert's wallet (`potential(verdict_row, calls, signals)` -> (word, reason)): pure, no store read; Good wallet / under the rule now / Poor record / Not a trader / Worth watching / Too early to judge / the record's word. `calls_line` is the card's Calls row over `tracked_performance.calls_summary` |
| `services/wallet_roster.py` | THE definition of a good wallet (`is_good`, stored verdict columns), the `wallet_roster` category, its change log, the silent baseline, and the Home-group "Good wallets update" (`digest_pass`): promoted / demoted / went quiet (`went_quiet`) / newly judged from scans and plays (`discovered`, `first_assessed_at`) on ONE card |
| `services/roster_funnel.py` | WHY the roster is the size it is: every stored verdict at EARLY_EVIDENCE+ replayed (`iter_wallets`) and judged condition by condition by `wallet_quality`'s own `_check` / gate tables -- funnel, per-condition and first fails, vetoes, history, dormancy, counterfactuals on gate COPIES. Daily daemon thread (`kick`); /health `state.roster_funnel` + GET `/wallets/roster/funnel`, counts only |
| `services/wallet_check.py` | Run check now (POST `/wallets/check`: never-read observed Solana wallets into the scan line's free room + one verdict sweep, 10-min cooldown) and the "how wallets get checked" status (GET, also on `/wallets/roster`) |
| `services/wallet_checkup.py` | The wallet page's Run recent checkup (POST / GET `/wallets/{chain}/{address}/checkup`): the backfill's newest-pages pass since the last checkup (`run(refresh=True)`, <= `CHECKUP_PAGES`), the ledger diff against the stored snapshot, the verdict re-judged with `refresh_verdicts(defer_roster=True)` -- never a roster change. One row per wallet in `wallet_checkups` (`repo.checkup_*`); the checkpoint moves on COMPLETE, a first checkup's baseline, or past an unread gap (`wallet_backfills.detail.unread_gaps`). One at a time, `CHECKUP_PAGES_PER_HOUR` Helius pages an hour. Panel: `dashboard/web/src/components/RecentCheckup.tsx` |

## Telegram, Discord and other output

| File | Owns |
|---|---|
| `commands.py` | Telegram routing, every command, every callback prefix |
| `audit/render.py` | Every card and all user-facing wording. Always end a card with `render.fit()` |
| `audit/cardkit.py` | CARD SYSTEM v3: the one skeleton, vocabulary, number words, budgets and keyboards every card is built from (`cardkit.card`); `size_tier` (compact / standard / detailed / full, the ONE size decider) and the TRADE_DETAIL / DETAIL budgets of the size-tiered cards; spec `docs/CARD_SYSTEM_V3.md` |
| `tools/card_fixtures.py`, `tools/card_gallery.py` | Every card from fixture payloads + the S1-S10 skeleton checker; the offline HTML gallery that draws them as Telegram does |
| `audit/sample_alert.py` | The /testalert payload in `watch.judge`'s key set; read by the command and the gallery |
| `audit/command.py`, `audit/scan.py`, `audit/scan_evm.py`, `audit/quote.py` | `/scan` bridge, scan orchestration (Solana, EVM), quick quote |
| `audit/wallet.py` | `/walletcheck` |
| `broadcast.py` | Approval gate for anything sent unasked |
| `alerts.py`, `notify.py`, `announce.py` | Delivery, home-group notices, release note |
| `helpmenu.py`, `intro.py`, `tracked.py`, `flaglist.py` | `/help`, onboarding, `/trackedwallets`, flags |
| `access.py`, `chatlist.py`, `dmusers.py`, `alertprefs.py`, `trackprefs.py` | Who may use the bot, per-chat preferences |
| `personal.py` | Manual wallet tracking per (chat, user): the webhook set and the alert audience (`.154`) |
| `transfer_feed.py` | Is the tracked wallets' own webhook (every type, `TYPES`) live (SYNCED / UNSUPPORTED / OFF / ERROR), and which webhook carries them? `commands.sync_transfers_webhook` writes it; the Track vocabulary, `app` and /health read it |
| `alerts.deliver`, `db.notifications`, `data/tracked_alerts.py` | The gate every wallet alert goes through, the ledger of what was sent or suppressed and why, and the per-room record (message id, the thread a follow-up replies to) |
| `audit/coordination.py`, `audit/known_services.py` | Bundle-like groups and funding clusters on /scan, /bundle, /cluster; the one known-service list (and `KNOWN_PROGRAMS`) |
| `changelog.py` | Release entries (newest first); `VERSION` is the release string |
| `dcord/`, `discord_app.py` | Discord mirror (Telegram HTML → embeds) |

## Wallet intelligence

| File | Owns |
|---|---|
| `services/wallet_ledger.py` | THE place trades become money: positions, realised/unrealised, horizons, outcomes, replay |
| `services/wallet_backfill.py` | Bounded, idempotent history backfill of any investigated wallet; the priority queue and its worker. Dormant reads: no age bound, `dormant_ceiling()`, `dormant_sweep` / `reopen_dormant`; `full_history` (the one whole-history predicate) and `history_coverage` |
| `services/dormant.py` | Dormant wallets from the durable record: sightings, re-entry cohorts, and the Good / Proven vs Bad / Unproven split over the whole dormant population, each row with its history coverage. Never deletes |
| `services/wallet_terminal.py` | The wallet investigation document, every section built from one ledger read |
| `intel/positions.py` | Weighted-average-cost replay (`build`, `replay`) |
| `services/wallet_intel.py` | Leaderboard, dossier, candidate queue, alpha feed |
| `services/wallet_perf.py` | Windows, profit capture, rankings, comparison, timeline |
| `services/wallet_tracking.py`, `services/wallet_discovery.py`, `services/wallet_export.py` | Wallet tracking, contract → wallets, TXT/CSV/JSON |
| `services/watch_passes.py` | The periodic passes over WATCHED tokens: market snapshots (batched), volume regime, live coordination, and the forward-return pass |
| `services/wallet_quality.py` | THE wallet quality engine. `assess()` is pure: evidence state, trader quality, concerns, characteristics, behaviour, signal quality, data confidence, why_notable / why_not. Separate fields, no single score |
| `services/tracked_outcomes.py` | What became of every tracked buy: entry rows (`data/entry_outcomes.py`) from trades via the ledger, sampled multiples, and the 2x/3x/5x... REPLY under the buy card in each room that got it; on the follow-up worker |
| `services/token_map.py` | The token page's smart-money map: good / tracked / dormant wallets in a token, each book from the ONE ledger on that token, and the shared funders a STORED wallet kind links. Built in a thread, cached per token; route in `dashboard/routes_map.py`, drawn by `dashboard/web/src/components/SmartMoneyMap.tsx` |
| `services/token_candles.py` | Stored GeckoTerminal candles for wallets' positions (`data/candles.py` writes `token_candles`): the wallet page queues a window (a measured cell appears only in the token's hover on Wins & losses; an unfilled one is left out, never "fetching"), the `candle_worker` fetches a few calls a pass, and `cells()` fills Peak MC / MFE 24h / Capture / Entry timing where snapshots left gaps |
| `services/forward_returns.py` | What happened AFTER each tracked-wallet buy (+5m..+24h, MFE/MAE, time to peak, peak capture, followability), from stored snapshots only; `buy_forward_returns`, `wallet_forward_stats` |
| `data/wallet_verdicts.py` | Each wallet's stored quality verdict, refreshed by the evaluator; the ONE read the alert path makes for it |
| `services/top_traders.py` | `/toptraders <CA>`: the best historical traders of one token from a bounded mint-history walk; the pool is 30, or 100 above a VERIFIED current $50M cap (`pool_for`, `read_pool`, `walk_budget`; reuse by pool, `begin` the one background starter); the candidates enter the discovery pipeline as `TOP_TRADERS`, with entry/exit quality, consistency and a STRONG flag; `promote_pass` (wallet-alpha loop) turns strong, measured, not-poor ones into Candidates |
| `services/top_traders_queue.py` | Every /scan and Discovery run's top-traders walk (`wallet_discovery.request_top_traders`): `top_traders_requests` is the durable queue AND the link run <-> walk, with the asked `pool`; riders walk at the widest pool asked; one walk at a time, drained when a walk ends and from the wallet-alpha loop; `/health` `top_traders_queue` |
| `data/plays.py`, `services/plays.py` | Top Traders from Plays: `wallet_plays` (one row per wallet x token x source; the ONE writer is `record` in `data/plays.py`), the per-play page, repeat traders across plays, the export, the one-time backfill |
| `services/wallet_overview.py` | Server-side counts (evidence states, characteristics) and `members(label)`: the Freshies/Whales/Dormant lists; `GOOD`, the good-wallet roster and nothing else (Good wallets; `good_label`, `tracked="no"` = the not-tracked-yet shortlist); `WATCH` (worth watching, `wallet_roster.watch_sql`, its own research page), each row with `tier`/`tier_why` and `tiers` counts. `horizon` (30d, 60d or 90d) attaches the page's `window_records`: the ledger's position win rate per window, one batched read per chain, cached `RECORD_TTL` |
| `services/query_service.py` | Read-only questions both front ends ask |
| `services/top_wallets.py` | Top Wallets: ledger P&L per period, sorted server-side over the whole set; one row per operator group |
| `services/operators.py` | Wallets that are probably one operator (shared private funder, recurring funding, relationships, repeated coordinated buys): POSSIBLE / LIKELY, `wallet_operators` |
| `intel/funder_kind.py`, `services/funder_rebuild.py` | What a shared funder IS (WALLET / DISTRIBUTOR / EXCHANGE / PROGRAM / CROWD / UNREAD, from stored edges, labels and `/flag`); only a WALLET links. Passes store kinds in `funder_kinds`, which the alert path READS. The resumable once-per-rule-version rebuild of stored links and `links_pass` (the worker's link derivations, in a thread); counts on /health `linked_funders` |
| `services/wallet_cleanup.py` | The population classification (preview; `scheduled_preview` daily from the wallet-alpha loop, never over a person's pending preview) and the ACTIVE/EXCLUDED ranking flag (apply). Never deletes; never changes a dormant wallet |
| `services/discovery_effectiveness.py` | Per discovery source (incl. PLAYS) and period, how many wallets later proved out, from the stored classification; first-sighting and any-sighting views |
| `services/wallet_dna.py` | Wallet DNA and behaviour change vs its own baseline (descriptive, no score) |
| `services/token_intel.py` | Token consensus and early-buyer cohorts, from recorded trades |
| `services/signal_review.py` | Alert postmortems (evidence only) and leader/follower patterns |
| `services/coverage.py` | What the store can and cannot answer, per component; `chain_features` is THE per-chain, per-feature capability map (OK / UNAVAILABLE / UNSUPPORTED / UNKNOWN, from the operations' own predicates and keys) served on `/chains` |
| `data/registry.py` | Permanent wallet record (sightings, why we know it). THE dormant definition: `_dormant_evidence` behind `known_dormant`, `dormant_among` (None on a failed read) and `dormant_population` |
| `data/nicknames.py` | THE wallet nickname store (`wallet_nicknames`), held in process; `render.NICKNAME` and `dashboard/web/src/lib/nicknames.ts` read it |
| `services/metric_methods.py` | One sentence per metric on how it is computed (provenance hovers, column hints) |
| `intel/trust.py` | How much to believe our own conclusions about a wallet |
| `intel/style.py` | What kind of trader a wallet behaves like, when there is enough to say |
| `intel/discovery.py` | How much a wallet has been worth to US |
| `intel/` | Trades, features, scores, style, trust, discovery, funding, relations, connections, alpha, conviction |

## Operations (routing, supervision, self-repair, dashboard QA)

| File | Owns |
|---|---|
| `ops/contract.py` | The vocabulary and the ceilings: categories, families, priorities, modes, what may be repaired automatically (`AUTOMATIC`), what needs a person (`NEEDS_HUMAN`), what never happens (`FORBIDDEN`) |
| `ops/destinations.py` | Where messages may go. DISCOVERED from env chat ids, admin ids and `access.chats()`; never typed |
| `ops/routing.py` | The policy: category → family → destination → mode. `decide()` is pure and returns a sentence |
| `ops/delivery.py` | Dedup, coalescing, cooldown, the ledger, and the ONE function that sends (`SENDER`, installed by app.py) |
| `ops/cards.py` | The operations card format (§13). Ends with `render.fit()` |
| `ops/registry.py` | What is supposed to be running. `running` and `enabled` are separate columns |
| `ops/supervisor.py` | OBSERVE → CLASSIFY → REPAIR → VERIFY → RECORD → NOTIFY. Reads counters; calls no provider |
| `ops/playbooks.py` | The bounded repairs and the check that proves each one. `OBSERVE_ONLY` never claims a fix |
| `ops/incidents.py` | The incident and repair ledger, and the §17 repair packet (evidence, never a patch) |
| `ops/coverage.py` | Is the bot watching what it should? ACTIVE means recent activity, never that a table has rows |
| `ops/routes.py` | The canonical route list, PARSED from `nav.ts` and `main.tsx`. Never a second list |
| `ops/qa.py` | The semantic audit, the page contracts, the findings ledger |
| `ops/browserqa.py` | The browser-QA job queue and what a runner may report |
| `ops/qa_agent.py` | The local runner: `python -m ops.qa_agent`. Outbound only |
| `ops/worker.py` | The loop: supervise, audit, digest. `own_health()` is the shallow block the registry gets |
| `ops/digest.py` | The periodic ops digest, and the delivery of what was held for it |
| `ops/telegram.py` | `/notifications`, `/ops`, `/qa` |
| `dashboard/ops_api.py` | `/admin/api/ops/*`. No shell, no code execution, no promotion |

## Database

| File | Owns |
|---|---|
| `data/store.py` | The one door into the data layer (`from data import store`) |
| `data/schema.py` | Every table and index; `SCHEMA_VERSION` |
| `data/migrate.py` | Boot migrations (`COLUMN_MIGRATIONS`), legacy import (read-only) |
| `data/engine.py` | Postgres/SQLite over one SQL spelling (`to_pyformat`, `BOOL_`, `GREATEST`) |
| `data/repo.py` | The only writer (`ingest_trade`, `record_flow`, `record_funding`, `measured_sql`) |
| `data/models.py` | One shape per fact; `norm_address` (EVM lower-cased, Solana never) |
| `data/cursors.py` | Named job cursors (`pattern_cursors` table, name kept on purpose): `relations:funding`, `funding:flags`, `nansen:*` |
| `data/retention.py` | Every bound, the retired-table DROP (`schema.DROPPED_TABLES`), the incremental reclaim. No pass deletes a dormant wallet's rows |
| `data/usage.py`, `data/tracking.py`, `data/performance.py`, `data/daily_report.py` | Provider cost, subscriptions, outcomes, 24h report state |

## Admin dashboard

| Path | Owns |
|---|---|
| `dashboard/api.py` | Admin API under `/admin/api`; fails closed without `ADMIN_API_TOKEN`. `/intel/foundation` and `/intel/repair/*` are the Data Foundation reads and forced repairs |
| `dashboard/build_info.py` | What is SERVED: the bundle's build record (build.json, written into dist by `vite.config.ts`) against a content hash of the deployed `dashboard/web` source -> verified / mismatch / unknown, plus the host's commit and the process start. On /health `state.build` and the Health page's Build card |
| `dashboard/web/src/lib/api.ts`, `dashboard/web/src/lib/refresh.tsx` | The only data access; the one live-data store (`useLive`) |
| `dashboard/web/src/lib/nav.ts`, `dashboard/web/src/lib/urlstate.ts` | Page registry; URL state (`useUrlState`) |
| `dashboard/web/src/pages/` | One file per page (`WalletDetail.tsx`, `Overview.tsx`, `Tokens.tsx`, ...). Wallets workspace: `Wallets.tsx` (All wallets, via `DiscoveredWallets.tsx`), `GoodWallets.tsx` (roster only, 30/60/90D win rate, `WalletSetTable.tsx` `layout="good"`), `TrackedWallets.tsx`; More holds the research views (`Dormant.tsx`, `Freshies.tsx`, `Whales.tsx`, `WorthWatching.tsx`), the P&L leaderboard and Candidates; the rest are `hidden` in `nav.ts` |
| `dashboard/web/src/components/` | Shared components (`WalletIntel.tsx`, `QuickView.tsx`, `DataTable.tsx`, ...) |
| `dashboard/web/src/styles.css` | All styles. Put an override after the rule it overrides |
| `dashboard/web/dist/` | Committed build output. Rebuild with `npm run build`; never read or grep it |

## Testing

| File | Owns |
|---|---|
| `tests.py` | Main suite: one test per shipped bug (27k lines, so grep it, never read it whole) |
| `conftest.py` | pytest guards: ignored script files, the outbound-socket guard, `--live` |
| `test_commands.py`, `test_cards.py`, `test_discord.py` | Script suites; exit non-zero on failure |
| `test_intelligence.py` | pytest golden tests: conclusions that must not drift |
| `test_parse.py`, `test_policy.py`, `test_e2e.py` | LEGACY tier-era live scripts: they need a provider key and test the pre-`.150` policy. pytest ignores them, `run_tests.py` no longer runs them, and `test_e2e.py` refuses to run without `RAYTRACK_RUN_LIVE_SCRIPTS=1` |
| `selftest.py` | Which parts are working, in one command |

## Big documents: grep them, never read them whole

| File | Size | Read it for |
|---|---|---|
| `PRODUCTION_REPORT.md` | ~2,100 lines | Per-release status sections (`grep -n '^## ' PRODUCTION_REPORT.md`) |
| `SOURCE_OF_TRUTH.md` | ~800 lines | Where every metric comes from; "The wallet ledger"; "Postgres, measured" |
| `IMPLEMENTATION_PLAN.md` | ~700 lines | Historical plan. Rarely needed |
| `changelog.py` | ~4,300 lines | Top entry only (`sed -n 1,80p`), plus `card()` near the end |
| `tests.py` | ~27,000 lines | `grep -n "def test_.*keyword" tests.py` |

## Search recipes

- **Find a symbol:** `Grep "def name|name =" --type py`, then Read that window
  with offset/limit.
- **Find a route:** `Grep '"/wallets/' dashboard/api.py`.
- **Find a card's wording:** `Grep` the literal text in `audit/render.py`.
- **Find which test pins a bug:** grep a word from the report in `tests.py`.
- **Find a page component:** check `dashboard/web/src/lib/nav.ts` (the
  `PAGES` registry), then open the named file.

## Retired, with an archive rather than code

`docs/ARCHIVE_RADAR_AND_DEPLOYMENT_TRACKING.md` is all that is left of the
**DEX Radar** and the **deployment-tracking pipeline**, both removed in
`.383`. It holds the architecture, the measured numbers behind every
threshold, and the corrections that came from production counts rather than
from reading the code. Read it before proposing to rebuild either.

`docs/ARCHIVE_AUTONOMOUS_AND_LEARNING.md` is the same for the **autonomous
engine**, the **pattern layer** and the **learning layer** (with the Model
Lab and the Case Lab), whose packages are deleted rather than named here. No
worker, route, page or table of theirs remains; `data/cursors.py` and the
Data Foundation page (`/admin/foundation`) are what was moved out first.

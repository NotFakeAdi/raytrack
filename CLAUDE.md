# RayTrack / Phooka — working notes

A Telegram bot (@phookabot) that watches tokens on Solana, Ethereum, Base, BNB
Chain and Robinhood Chain -- those five and no others -- alerts on three kinds
of buyer (dormant, fresh, whale), audits tokens and wallets on demand, watches
new deployments chain-wide, and tracks a set of known wallets continuously.
Python + FastAPI, deployed on Railway from `main`, admin dashboard under
`/admin`. Most of what follows is here because getting it wrong cost a release.

## Working in this repo (the permanent default; prompts need not repeat it)

Context is the scarce resource. For every task, however it is phrased:

- **Navigate, don't scan.** Start from `docs/CLAUDE_PROJECT_MAP.md`, Grep for
  the symbol, then Read only that window with offset/limit. Don't list or
  read the tree to get oriented, and don't re-read a file you just edited.
- **Never read these whole:** `tests.py` (28k lines), `changelog.py`,
  `PRODUCTION_REPORT.md`, `SOURCE_OF_TRUTH.md`, `IMPLEMENTATION_PLAN.md`,
  `audit/render.py`, `dashboard/api.py`, `app.py`, `commands.py`. Grep for
  symbols instead; `.claude/hooks/read_guard.py` refuses an unbounded Read.
- **Never open** `dashboard/web/node_modules/`, `dashboard/web/dist/` (build
  output: rebuild it, never read it), `__pycache__/`, `*.db`, `.env*`, or the
  local runtime JSON (`access.json`, `watches.json`, `wallets.json` are stale
  copies; the truth is on Railway's volume). `.claude/settings.json` denies
  reading them (git still works on `dist/`); `.rgignore` keeps them out of search.
- **No subagents** unless the user asks for one. Search inline with
  Grep/Glob; a cold agent re-derives context you already have.
- **Match effort to the task.** A small fix means: grep, read the window,
  edit, run the one relevant test. Batch calls; don't survey unused options.
- **Iterate on one test**
  (`python -c "import tests,sys; tests.test_NAME(); sys.exit(bool(tests.FAILED))"`),
  then run the full suite once before committing.
- **Details load on demand.** `.claude/rules/*.md` load automatically when you
  touch matching files: cards, evm-chains, solana-buys, market-data, data-store,
  wallet-ledger, intel, services, deploy-intel, dashboard, tests, providers,
  autonomous, learning, nansen, agent, ops. Skills: `ship-release`,
  `verify-dashboard`, `postgres-check`. "CLAUDE.md records…" in a comment
  means this file plus the rules.
- **Keep this file at 200 lines or fewer** (a test enforces it). A new trap
  goes in its rule file, with one line here only if it applies everywhere.

## The loop

```bash
python tests.py          # must be ALL PASS before committing. No exceptions.
git push origin main     # Railway deploys from main automatically
curl -s https://web-production-ce923.up.railway.app/health
```

`/health` is the only window into the running bot: the release string, whether
the market indexes answer, and what has failed to read. **Bump `changelog.py`'s
top `version` on every user-visible change.** That string is how you confirm a
deploy landed, and the entry is posted to the home group. Only the keys `card()`
names are rendered: nine releases wrote a `notes` list nobody saw, and a test
now asserts every key is known. Confirm a deploy by polling `/health` until the
release matches. Do not assume. Full procedure: the `ship-release` skill.

## Standing constraints

- Free tiers only except Nansen (paid, OFF by default, `NANSEN_ENABLED=1`); no
  Anthropic/LLM key; `ai/` is never load-bearing; prod runs SQLite. Provider
  keys: env vars only, never in code, git, logs, docs or /health.
- Never ask for, paste or echo `ADMIN_API_TOKEN`. It is weak and unrotated.
- Report honestly with IMPLEMENTED / VERIFIED (tests, local) / LIVE VERIFIED
  (seen on production) / LIMITATION / BLOCKED. Seeded data is not production.
- If another session left uncommitted work, inspect `git diff` first; never reset it.

## Where things live

Full map: `docs/CLAUDE_PROJECT_MAP.md`. The files everything touches:

| File | What it owns |
|---|---|
| `app.py` | FastAPI, the Helius webhook, the follow-up worker, the Base sweep |
| `commands.py` | Telegram routing, every command, every callback prefix |
| `audit/watch.py` | Watches, the judges (who is worth alerting on), the Base poller |
| `audit/render.py` | Every card. All user-facing wording lives here |
| `audit/worth.py` | One place that decides what a wallet is worth |
| `audit/market.py` | Market data: DexScreener → Jupiter (Solana) → GeckoTerminal |
| `flows.py` | One webhook transaction → trades, transfers, funding. Pure |
| `services/wallet_ledger.py` | The ONE place trades become money |
| `services/wallet_terminal.py` | The wallet investigation document; no arithmetic of its own |
| `providers/`, `services/wallet_backfill.py` | Optional Zerion/Alchemy/CoinGecko/Etherscan/Solscan; bounded history backfill |
| `data/` | The durable store. `data/repo.py` is the only writer |
| `dashboard/web` | The admin SPA. **`dist/` is committed**: rebuild it or it is not deployed |
| `learning/` | Point-in-time examples, outcomes, shadow models, and the promotion lifecycle. ACTIVE means ACTIVE_SHADOW; no alert reads one |
| `nansen/` | Optional paid enrichment. OFF unless `NANSEN_ENABLED=1`; never the source of truth |
| `agent/` | Bounded point-in-time investigations + outcomes. OFF unless `AGENT_ENABLED=1` |
| `ops/` | Notification routing, worker supervision, bounded self-repair, dashboard QA. OFF unless `OPS_ENABLED=1`. `docs/OPERATOR_GUIDE.md` |
| `tests.py` / `changelog.py` | One test per shipped bug / release notes and the version string |

## Architecture guarantees

`data/` (durable store), `intel/` (trades → positions → features → scores),
`services/` (ONE implementation per operation, shared by Telegram and web),
`ai/`, `dashboard/` (fails closed without `ADMIN_API_TOKEN`), `autonomous/`,
`learning/`, `nansen/` and `agent/` are additive. **`audit/` imports none of them**, so
the watcher runs with any deleted, reaching services through a hook. Nothing in `data/` is
awaited by anything deciding an alert, and every writer is wrapped. `/watch
CA` and a dashboard button both end in `watch_service.start`;
`audit/render.py` imports nothing from `intel/`, `ai/` or `data/`.

## Conventions that matter

**Comments say why, not what**, usually naming the bug the block prevents. A
comment that restates the code is noise; one naming what broke stops a revert.

**Tests are a list of things that were wrong once**, not coverage. A fix ships
with a test named after the report. Assert the *call*, not just the helper: a
guard nothing invoked passed its own test for four releases. When a test seeds
a value, check the writer produces it.

**Never print a claim the data does not support.** This is the most repeated
lesson here:
- A failed lookup is not a finding: "no trading record found" and "could not
  read its record" are different sentences. A floor is not a total: "at least $X".
- Unknown is not zero. Unknown history is not zero history, so do not announce
  a first buy you cannot verify. Missing history is not negative performance.
- If a badge claims money, the card must be able to show the money.
- Never "fix" a blank column by defaulting it. Check `/admin/coverage` first.

**Anything the bot says unasked goes through the approval gate**
(`broadcast.py`): the owner sees the exact text and recipients before it
sends. **Destructive buttons ask first** and name what will go.

## Traps that have cost releases (detail in the named rule file)

- **Two places deciding one fact will drift.** Prefer one function both
  callers read (`audit/worth.py`). When fixing a bug, grep for the sibling that
  does the same thing to the same data: half a fix is the dangerous kind.
- **`git checkout <file>` during mutation testing destroys uncommitted work**,
  and silently does nothing to an untracked file. Commit first, or copy the
  file aside. See `tests.md`.
- **Bash heredocs eat backslashes here.** Use Write/Edit for anything with
  escapes, or `chr(92)`, and run `ast.parse` before trusting Python written
  that way.
- **Cards** (`cards.md`): never slice a card to fit. `[:CAP]` can cut inside an
  HTML tag, and then Telegram drops the WHOLE message. End cards with
  `render.fit()`.
- **Sizing** (`solana-buys.md`): size a payment from where the wallet ENDED UP
  (net `tokenBalanceChanges`), never from its native balance change or gross
  transfers. Counting wSOL beside lamports charged 2.00x. Store an unpriceable
  payment as UNPRICED, never 0. Token payment counts only for the fee payer,
  and a failed read gets its own key (`posFailedAt`), never the success field.
- **Market** (`market-data.md`): anything user-visible uses `market_for` (the
  full chain), never `get_market`. DexScreener's multi-address call is NOT a
  batch: it returns 30 pairs in total. GeckoTerminal `tokens/multi` is a batch.
- **EVM** (`evm-chains.md`): Base's Blockscout refuses at random and sometimes
  goes down entirely. Never print a refusal as a verdict. Ethereum's RPC serves
  about 96 blocks of logs. BNB and Robinhood are watch-and-price only. The
  machinery gate is EVM-only.
- **Store** (`data-store.md`): chain is part of identity. EVM addresses are
  lower-cased; Solana's NEVER are. `BOOL_` is an integer on both backends: write
  `ok=0` and `GREATEST`/`LEAST`. `COALESCE(excluded.x, table.x)` on upserts. A
  NULLABLE column in a unique key turns a dedup off: two NULLs are distinct, so
  `ON CONFLICT` never fires and every write inserts (`ops.md`).
- **Wallet money** (`wallet-ledger.md`):
  - Measured means `repo.measured_sql()` (`'ok'`), never `status='done'`.
  - An unpriced sell still removes its cost from the bag.
  - A bag with unknown cost realises UNKNOWN, not 0.
  - 60D is never answered with 30D.
  - Untracked wallets are buys-only.
- **Intel** (`intel.md`):
  - A token transfer is not a trade.
  - A single axis is not a score.
  - A low score never suppresses an alert.
  - The alert path reads and never builds; a test counts its queries.
  - Dormancy compares a wallet with its own rhythm.
  - An exchange is not a relationship.
- **Services** (`services.md`):
  - An alert is a signal, not a subscription. Nothing is sent to a room that
    did not ask.
  - A checkbox that cannot fire must not exist.
  - `unknown` is not `holding`.
  - Compare the scan snapshot, THEN capture it.
- **Dashboard** (`dashboard.md`):
  - Two same-tick URL writes both start from the stale URL. Use the keys
    `useUrlState` already clears (`offset`, `page`).
  - A new `useLive` is a new clock.
  - Debounce text filters before they reach the URL.
- **Providers** (`providers.md`): no key is UNAVAILABLE naming the env var, never
  empty; a plan refusal is UNSUPPORTED; a 429 cools down. Zerion is 300 calls/day.
- **Tests** (`tests.md`): `tests.py` is a script, not pytest. Set
  `os.environ["ADMIN_API_TOKEN"]` (read per request; no module copy) and restore it.
  `pytest` is safe: `conftest.py` ignores the live scripts and blocks sockets.

## Environment

`.env` is gitignored; never read it. The bot needs `TELEGRAM_BOT_TOKEN`,
`HELIUS_API_KEY`, `GMGN_API_KEY` and `TELEGRAM_ADMIN_ID`. Base needs nothing.

`HELIUS_DEPLOYER_CALLS_PER_HOUR` (default 300) caps what Solana deployer
resolution spends on the Helius key; past it, lookups use the public RPC, and
`0` turns Helius off for that path. The same key carries the wallet webhooks,
so check Helius's 429 count on `/health` before raising it. **A test that
touches Solana resolution must set or clear `HELIUS_API_KEY` itself.**

Runtime state (`access.json`, watches, wallets) lives on Railway's volume, not
in git. Run anything locally with `PYTHONPATH=.` and `PYTHONIOENCODING=utf-8`
(the Windows console cannot print the cards' em-dashes).

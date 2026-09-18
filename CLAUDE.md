# RayTrack / Phooka — working notes

A Telegram bot (@phookabot) that watches tokens on Solana, Ethereum, Base,
BNB Chain and Robinhood Chain -- those five and no others -- alerts on three
kinds of buyer, audits tokens and wallets on demand, watches new deployments
chain-wide, and tracks a set of known wallets continuously. Python + FastAPI,
deployed on Railway from `main`, with an admin dashboard under `/admin`.

Read this before changing anything. Most of it is here because getting it wrong
once cost a release.

## The loop

```bash
python tests.py          # must be ALL PASS before committing. No exceptions.
git push origin main     # Railway deploys from main automatically
curl -s https://web-production-ce923.up.railway.app/health
```

`/health` is the only window into the running bot. It reports the release
string, whether the market indexes are answering, and what has failed to read.
**Bump `changelog.py`'s top `version` on every user-visible change** — that
string is how you confirm your deploy actually landed, and the entry is posted
to the home group on release. Only the keys `card()` names are rendered: nine
releases wrote a `notes` list nobody ever saw, which is the second time a
section has been dropped that way, so a test now asserts every key any entry
uses is one the renderer knows.

Confirm a deploy by polling `/health` until the release matches. Do not assume.

## Layout

| File | What it owns |
|---|---|
| `app.py` | FastAPI, the Helius webhook, the once-a-minute follow-up worker, the Base sweep |
| `commands.py` | Telegram routing, every command, every callback prefix |
| `audit/watch.py` | Watches, the judge (who is worth alerting on), the Base poller |
| `audit/render.py` | Every card. All user-facing wording lives here |
| `audit/worth.py` | One place that decides what a wallet is worth |
| `audit/evm.py` | Base: chain detection, RPC, Blockscout, swap-log parsing |
| `audit/solana.py`, `audit/helius.py` | Solana equivalents |
| `audit/market.py` | Market data: DexScreener → Jupiter (Solana) → GeckoTerminal |
| `audit/store.py` | In-process wallet/record caches |
| `intel/trust.py` | How much to believe our own conclusions about a wallet |
| `intel/style.py` | What kind of trader a wallet behaves like, when there is enough to say |
| `intel/discovery.py` | How much a wallet has been worth to US |
| `services/wallet_intel.py` | The permanent record: leaderboard, filters, dossier, alpha feed |
| `services/wallet_perf.py` | The measurement: windows, profit capture, rankings, comparison, timeline |
| `services/wallet_tracking.py` | Manual wallet tracking, on the token tracker's vocabulary |
| `services/wallet_ledger.py` | The ONE place trades become money: positions, realised/unrealised, horizons, outcomes, the replay |
| `services/wallet_terminal.py` | The wallet investigation document: every section, one ledger read, no arithmetic of its own |
| `flows.py` | One webhook transaction -> trades, transfers, funding. Pure; no clock, no price, no database |
| `services/wallet_export.py` | TXT/CSV/JSON, from durable rows only |
| `dashboard/web` | The admin SPA. **`dist/` is committed** — rebuild or it is not deployed |
| `tests.py` | One test per bug that actually shipped |
| `changelog.py` | Per-release notes, newest first. Also the version string |
| `helpmenu.py` | `/help` pages |

## Conventions that matter

**Comments say why, not what.** Nearly every non-obvious block carries the
reason it exists, usually the bug it prevents. Match that. A comment that
restates the code is noise; one that says "this was `who or title` and listed
people where room names should have been" stops the next person reverting it.

**Tests are a list of things that were wrong once.** `tests.py` is not
coverage. When something breaks, the fix ships with a test named after the
report, and the docstring says what was seen. Assert the *call*, not just the
helper — a guard that nothing invokes has passed its own test for four
releases before.

**Never print a claim the data does not support.** This is the single most
repeated lesson in this codebase:
- A failed lookup is not a finding. "No trading record found" and "could not
  read its record" are different sentences.
- A floor is not a total. Say "at least $X".
- Unknown history is not zero history — do not announce a first buy you
  cannot verify.
- If a badge claims money, the card must be able to show the money.

**Anything the bot says unasked goes through the approval gate** (`broadcast.py`).
It DMs the owner with the exact text and the exact recipient list; nothing
sends until the button is pressed.

**Destructive buttons ask first** and name what will go — unwatch-all, revoke,
terminate. One tap on a phone should not be able to do something unrecoverable.

## Traps that have bitten more than once

**Never slice a card to fit.** `"\n".join(L)[:CAP]` looks like a safety net and
is a live bug. Telegram parses the HTML, so a cut landing inside a tag makes it
reject the **whole message** — the card does not arrive short, it does not
arrive at all, and from the outside that is a dead button. Reported as "$ZCAT
dormant list won't open" and "showed 12, didn't go forward after 7". Measured
2026-09-07: twelve dormant rows come to **4096 characters exactly**, leaving 74
opening tags against 73 closing ones; nine rows came to 3166 and were fine. So
it breaks at a row count nobody would think to test, and only for the busiest
tokens — the ones most worth opening. `render.fit()` is the only way a card may
end now, and it drops whole lines and says how many.

**Base's Blockscout refuses at random; Ethereum's does not.** Six identical
calls per endpoint, 2026-09-07:

| Endpoint | base.blockscout.com | eth.blockscout.com |
|---|---|---|
| `/addresses/W` | 200×5, 500×1 | 200×6 |
| `/addresses/W/token-balances` | 200×5, 500×1 | 200×6 |
| `/addresses/W/transactions` | 200×3, **500×3** | 200×6 |

It is not load — the same test at concurrency 8 refused *fewer* than at
concurrency 1 — and it is not the address. It is a bad backend having bad
minutes. One retry left one history read in four unanswered, which is a dormant
wallet buying in silence. Four attempts fixes it and costs almost nothing,
because the refusals return in about a second.

**Base's Blockscout also goes down as a whole host, and that is not the same
as its random 500s.** 2026-09-08: `base.blockscout.com` returned **503 to every
call**, `/stats` included, for at least forty minutes. It was not the address
and not rate limiting — `eth.blockscout.com` answered 200 throughout, and both
DexScreener and GeckoTerminal described the token in question (CUBES OS, $569k
FDV) in full. The paid API is no escape: `api.blockscout.com/v2/api` with
`chain_id=8453` proxies the same upstream and returned
`{"error":"Service unavailable","source":"upstream"}`. There is no alternate
host — `base-mainnet.`, `blockscout-base-mainnet.` and `base.blockscout.io` are
all 404 or dead.

So on Base, plan for zero, not for flaky. `get_token` used to report this as
"That contract does not answer on Base", which reads as a verdict on the token;
`_refusal()` and `ExplorerDown` exist so a 5xx/429/timeout cannot be printed as
a 404. The same mistake ran the other way through the contract flags: `verified`
and `proxy` come from `/addresses`, and a failed read arriving as `False` printed
"Source not published" over published source. They are `None` when unread, and
`_authorities` distinguishes all three states. `/health` now carries
`state.explorers`, counted from calls already made — check it first when Base
"keeps failing".

**But a timeout is not a 500, and must not be retried as often.** Making the
refusals better made the slow calls four times worse: `SCAN_TRIES = 4` turned a
25s timeout into a 101s one. `TIMEOUT_TRIES = 2` is separate for that reason.

**`token_entry` is the most expensive call in an EVM scan.** Filtering one
holder's transfers down to one token is cheap on a small token and brutal on a
large one. Measured on DEGEN (1.2M holders): 18, 19, 20, 22, 57, 58, **101**
seconds per holder — a Base scan read twelve wallets in four minutes and timed
out, where the same scan on Ethereum finished in 105s. It is bounded by
`ENTRY_DEADLINE` now and returns `None`, which is a state the labels already
handle because a full first page produces the same `None`.

**`portfolio_priced` is not slow — one kind of wallet is.** CLAUDE.md said it
was unusable in the alert path, on one timing taken against vitalik.eth. Re-timed
against ordinary buyers: **0.8s** on Ethereum, **1.4s** on Base, against 27.4s
for vitalik and 125s for WETH's own contract. So the rule is a clock
(`EvmChain.worth`), not a ban, and reading the floor unconditionally was
printing "at least $1.0k — ETH alone" about a wallet holding $9,275.

**`git checkout <file>` during mutation testing destroys uncommitted work.**
Reverting a deliberate mutation with `git checkout audit/render.py` reverted
the file to HEAD, which threw away an hour of uncommitted card work in it — and
the same command on a NEW file fails silently, because an untracked path
matches no pathspec, so that mutation stayed in place and the "restored" run
was still testing broken code. Commit before mutating, or copy the file aside
and copy it back.

**Bash heredocs eat backslashes here.** Writing Python via `<<'PY'` turns `\\n`
into a real newline and produces unterminated string literals. Use the Write or
Edit tool for anything containing escapes, or build them with `chr(92)`.
Always `ast.parse` before writing a file this way.

**Two places deciding one fact will drift.** The badge and the worth line
disagreed for releases. `audit/worth.py` exists so that is not expressible.
Prefer one function both callers read over two guards that "should" match.

**A "has been read" timestamp must not be stamped by a failed read, and sibling
backfills must both get the chain fix.** `backfill_gaps` and
`backfill_positions` sit twenty lines apart and both asked Solana about whatever
token they were given. The first was fixed — it reads the token's chain, and the
comment there explains why. The second was missed, kept calling a Solana-only
walk for `0x` wallets, and then recorded each failure in `posAt`, the field whose
whole meaning is "this position HAS been read". The card valued the row on the
strength of that, found the defaulted zeros, and told 58 dormant $ASTEROID
buyers they had each **sold out at exactly breakeven**. Two rules fell out of it:
a failure gets its own key (`posFailedAt`), never the success field; and when a
chain bug is fixed, grep for the sibling that does the same thing to the same
data. Half a fix is the dangerous kind, because the fixed half is what gets
re-read.

**A buy does not have to move SOL, and a fill does not have to cross a pool.**
Both halves of one report, 2026-09-12, and each would have killed the alert on
its own. `buys()` sized a purchase from the buyer's **native balance change**,
so a $14,000 buy routed through Jupiter and paid for with another token arrived
at the size floor as **$0.66** — the fee. USDC, USDT and wrapped SOL a wallet
already holds are the same hole: all token transfers, no lamports. A token
quoted against something other than SOL (the one in the report trades against
DKNG) had *every* buy on it sized at nothing. Payment is now read net rather
than gross — a route borrowed 13,513 USDC and handed the same 13,513 back — and
valued from the token side when the payment itself cannot be priced.

Two guards make that safe, and both are measured rather than assumed. Token
payment counts **only for the fee payer**: 36 of 37 real buyers on the live pool
list are the fee payer, and lifting the restriction turns 24 routers and pool
authorities into whales, because a pool receiving the token and paying out a
token has exactly the shape of a buyer. And the buyer's **net** holding of the
watched token must be positive: a route that passes *through* it ends holding
none, which native-only sizing rejected by accident and nothing rejects by
accident once USDC counts.

The second half is worse, because no sizing fix reaches it. That buy was filled
straight from a **market maker's own wallet** — System-owned, 1,274 SOL, no
program data — so it touched none of the token's eleven pools and the webhook
never delivered it. A pool list is a guess about where a token will trade and is
wrong three ways: pools made after the watch, pools the index did not return,
and fills that cross no pool at all. **The mint is registered alongside the
pools now.** SPL's checked transfer names it, measured 56/56 on real swaps and
always in the static keys rather than behind a lookup table, so it is a superset
of the pools at one slot per token instead of one per pool.

**And the fix for it double-counted a wrap, which is the trap inside the
trap.** Counting wSOL as payment is right; counting it *alongside* the native
balance change is not. Wrapping inside the swap moves lamports from the wallet
into a wSOL account it owns, so the chain reports the same payment twice and
the buyer was charged exactly **2.00x** — measured live, 4.100013 SOL read as
8.200013 and 4.95 as 9.956. The rule that survives it: **size a payment from
where the wallet ENDED UP, not from what moved past it.**
`accountData[].tokenBalanceChanges` carries the owner and the net delta, a
wrap-and-spend nets to zero there, and wSOL held beforehand nets to what left.
Transfers still answer everything else, because only wSOL has an internal move
that looks like a second payment.

Also worth knowing when a report says the size is wrong: **a routed order fills
on several pools, and a token's trade table usually shows one of them.** A
reported "wrong alert" was a $9,000 USDC order that filled 36,922 tokens on one
pool and 22,548 on another; GMGN showed only the second leg, so the card's
59,470 tokens looked like nearly three times the truth and was exactly right.
Add the legs before believing the screenshot.

**"Looked at once, judged unremarkable" must not be permanent when nothing was
established.** A wallet earning no labels is memoised and every later buy from
it on that token returns None for free. But if its portfolio would not price,
"not a whale" was never established — a rate limit was. And worth is a statement
about a moment: the wallet holding $80k this morning is the one adding $50k
tonight. `_relook` re-opens a verdict reached without a priced portfolio at
once, and a stale one only for a buy over `BIG_BUY_USD`, so the re-asking is
rationed rather than free.


**A tracked wallet's buy does not have to move SOL either, and that one sets
the COST BASIS.** `audit/watch.py :: buys` was fixed for this in `.131`/`.133`;
`app.parse` -- the tracked-wallet parser twelve hundred lines away -- was not,
and it is the one whose number is stored. A purchase paid in USDC, or in
wrapped SOL the wallet already held, moves no lamports, so it arrived as the
transaction FEE: a $14,000 position recorded at about a cent, and every later
sell of it reading as a twenty-thousand-fold return with nothing anywhere
saying so. `flows.py` owns the reading now and both paths use the same rule --
**size from where the wallet ENDED UP, net, and store an unpriceable payment as
UNPRICED rather than as zero.** The lesson is the one `backfill_positions`
already carries: when a sizing bug is fixed, grep for the sibling that does the
same thing to the same data.

**`alert_performance.status='done'` is a status nothing writes.**
`repo.record_performance` stores `'ok'`, or `'unreadable'` when nothing would
quote the token. Five readers filtered `status='done'`, so every win rate,
median ROI, consistency ranking and outcome column read as ungraded in
production -- while the bot was measuring the horizons and storing them
perfectly. It survived because the TESTS inserted `'done'` by hand: each reader
was asserted against a spelling the writer does not produce, which is "assert
the call, not the helper" arriving through the fixtures. `repo.measured_sql()`
is the one place that decides now. **When a test seeds a value, check that the
writer produces that value.**

**An unpriced sell must still take its cost out of the bag.** Quantity leaving
while the cost stays raises the average entry on every exit nobody could price,
so the wallet shows a higher entry than it paid -- and a smaller profit than it
made -- for the rest of that position's life. The matching rule: realised P&L
is taken over the PRICED share of the bag only, and proceeds from the rest are
`unbacked_proceeds_usd`, which is not profit. Selling a bag whose cost was
never known realises an UNKNOWN, never a zero.

**Reading only the first index.** `market_for` is the full chain
(DexScreener → Jupiter → GeckoTerminal). `get_market` is DexScreener alone.
DexScreener rate-limits by IP and this bot is one IP — measured at 48 refusals
in 49 calls. Anything user-visible must use `market_for`.

**Cache aliasing.** `store.get_wallet` returns a copy and `put_wallet` refuses
to overwrite a good price with a failed one. Both exist because concurrent
tasks blanked each other's readings.

**DexScreener's multi-address endpoint is not a batch read.** It accepts
comma-separated addresses and looks like the obvious fix for the rate limit.
It is not: the response is capped at **30 pairs total across all addresses**,
so each token comes back with an arbitrary subset of its pools. Measured
2026-09-07:

| Query | BONK pairs | BONK deepest pool |
|---|---|---|
| BONK alone | 30 | **$330,173** |
| BONK + SOL | 19 | $154,553 |
| BONK + SOL + USDC | 19 | $154,553, and USDC came back with *nothing* |

`_fetch_market` picks the deepest pool, so batching silently halves the market
cap, picks the wrong `pairAddress`, and returns a `pools` list that a watch
would then register with Helius — the "bought on a pool the bot wasn't
watching" bug, reintroduced from the data source rather than the code. It also
drops whole tokens once the pair budget is spent. Do not use it. This was
written, tested green against a stub, and only caught by comparing a batch read
against a single read on live data.

GeckoTerminal's `/networks/{net}/tokens/multi/{addrs}` **is** a real batch —
one entry per token, up to 30, no pair budget, and it agreed with DexScreener
on BONK to within 0.05%. That is the one to reach for, bearing in mind it is a
different index from the one the cards read first.

## Chain support, honestly

**Solana** is complete: watch, scan, price, holders, walletcheck, tracking,
positions, charts, GMGN trading records.

**BNB and Robinhood run at the watch-and-price tier** (buys, prices,
metadata, deployments) and cannot offer dormant, fresh or a priced whale
check -- `chains.py` says so per capability and the cards print the gap.
The paragraph below is the 2026-09-07 record of why a FULL BNB tier is not a
config away. Blockscout runs no BNB
instance — `bsc.`, `bnb.` and `binance.blockscout.com` all answered 404 on
2026-09-07 — and BscScan needs an API key, which is the thing the Base work
exists to avoid. A BNB row would be a chain whose wallets cannot be read: no
dormancy, no age, no worth, so two of the three signals an alert reports would
be permanently absent. It was evaluated and deliberately left out.

**Base and Ethereum** have watch, scan, price, holders and walletcheck. The
alert card carries a real net worth, the buyer categories (dormant / fresh /
whale, and combinations of them) and a 30-day track record rebuilt from token
transfers. Both run on free sources with no API key: Blockscout
(`base.blockscout.com/api/v2`, `eth.blockscout.com/api/v2`) for wallet history
and balances, the public RPC for `eth_getLogs` and `eth_call`, GeckoTerminal
for pools. Buys are polled once a minute, all pools in one `eth_getLogs` (it
takes an address array).

The two are not equally reliable and the difference is the explorer, not the
code — see the refusal table above. Anything that reads slowly or fails
intermittently on Base and never on Ethereum is that, and the fix is a budget
or a retry rather than a rewrite.

Known gaps on Base, all real work rather than config:
- `position` is hardcoded `None` — no avg entry / bag / P&L on Base cards.
- ~~Explorer links hardcoded to Solscan~~ — fixed in `2026.09.07.48`. The note
  was close but wrong in a way worth keeping: the problem was not three Solscan
  links spread over `render.py`, it was **one** link row in `watch_alert` whose
  three links were *all* Solana (Solscan, DexScreener `/solana/`, GMGN `/sol/`).
  The other two Solscan links live in `wallet` and `_check_main`, which only
  Solana paths reach, and are correct. `_EXPLORERS` / `_link` is now the one
  place a chain becomes a URL — add a row there, don't branch at a call site.
- ~~Worth is a native-balance floor in the alert path~~ — fixed in
  `2026.09.07.59`, and the note it replaces is worth keeping because it was
  *wrong in a specific way*. It said the priced read cost 34.3s and so could
  never run inside the judge's 30s budget. That was one timing, taken against
  vitalik.eth. Re-measured against the wallets this actually reads — addresses
  that just bought off a pool — it is **0.8s on Ethereum and 1.4s on Base**.
  So the answer was a clock rather than a ban: `EvmChain.worth` tries the
  priced read inside `WORTH_BUDGET` and falls back to the floor past it. One
  measurement of a worst case is not a measurement of the common case.
  Unpriced holdings are still counted and never valued — one real wallet came
  back 44 priced against **2,127 unpriced**. A wallet whose holdings are *all*
  unpriced now reads as "unknown, holds N tokens" rather than "empty"; it was
  saying empty about a wallet holding six.
- ~~`/scan`, `/price`, `/holders`, `/walletcheck` refuse EVM addresses~~ — all
  answer on Ethereum and Base now. The last one left was the **paste handler**,
  which is not a command and so was missed: `_offer_watch` matched every word
  against `B58`, so a pasted `0x…` matched nothing and got silence. Reported as
  "it is not taking the ca pasted to scan on base", which reads like a Base
  fault and was one line in `commands.py`. It uses `CA` now, and
  `evm.identify()` is the EVM counterpart of `watch.identify`.

For adding **ETH**, the data all exists free on the same Blockscout pattern —
holder lists (`/tokens/{ca}/holders`), holder counts (`holders_count`), priced
portfolios, and topic-filtered `eth_getLogs` for tracking many wallets in one
call. The honest cost is rate limits, not money. Hyperliquid is the exception:
HyperEVM has thin tooling and HyperCore is an orderbook, so it needs its own
adapter against Hyperliquid's API and will not be feature-identical.

Before going wider, the right move is a chain adapter interface rather than a
third copy of the Solana path. `judge_base` is deliberately a separate function
from `judge` so a second chain could not break the first — that was correct for
one chain and does not scale to four.

## The durable store (`data/`)

Added in Phase 2 and **additive by construction**: delete the directory and the
bot works exactly as it did. Nothing in `data/` is awaited by anything that
decides an alert, no function in it raises into a card, and every writer is
wrapped. Persistence is a side effect of alerting, never a precondition — the
alternative is an exception inside `judge()` and a card that never arrives.

`from data import store` is the only import anything outside the package needs.

**It is a SEPARATE DATABASE from `db.py`.** The legacy store owns `events`,
`alerts`, `seen`, `first_seen` and `followups`, and the new schema needs an
`alerts` table meaning something else. Sharing one SQLite file would have the
new DDL collide with live data on first boot. `migrate.import_legacy()` opens
the old file **read-only** (`mode=ro`) and copies out of it.

Postgres when `DATABASE_URL` is set, SQLite otherwise — so a deploy with no
Postgres provisioned keeps running on a file. SQL is written once in SQLite's
spelling and translated in `engine.py`; the type tokens (`PK_`, `JSON_`,
`INT_`, `REAL_`, `BOOL_`, `TEXT_`) are uppercase and distinctive so a
substitution cannot hit a column name.

**`BOOL_` is an integer on BOTH backends** -- `SMALLINT` on Postgres,
`INTEGER` on SQLite -- since `.149`. It was `BOOLEAN` on Postgres, and the
first real Postgres run (2026-09-17, local Postgres 16) showed what that
cost: `DEFAULT 1` on a boolean is a type error, so eight tables were never
created, and the ~30 queries written `ok=0`, `SUM(cache_hit)`, `active=1`
all raised. Write boolean columns the integer way: `ok=0`, `rate_limited=1`,
`SUM(cache_hit)`. `NOT ok` is now the WRONG spelling (a Postgres error on a
smallint). Python `True`/`False` bind as 1/0 on Postgres
(`engine._bools_as_ints`).

**Three more things only a real Postgres showed.** `engine.to_pyformat` turns
`?` into `%s` quote-aware and doubles every literal `%` -- a bare regex had
made `COALESCE(source,'?')` a second placeholder and `LIKE '%fresh%'` a
malformed one. And SQLite's two-argument `MAX(a, b)` does not exist on
Postgres: write `GREATEST`/`LEAST`, which `engine` registers on SQLite with
Postgres's NULL-ignoring meaning. To re-check Postgres, install one into a
scratch conda env (`conda create -p <dir> -c conda-forge postgresql=16`),
`initdb -E UTF8` (the default can be SQL_ASCII, which makes psycopg return
bytes), and point `DATABASE_URL` at it; SOURCE_OF_TRUTH.md "Postgres,
measured" lists what was run.

Three rules the schema enforces, each of which was a bug once:

- **Chain is part of identity.** Every unique constraint naming an address
  names a chain first. EVM addresses are lower-cased on the way in and Solana's
  are not — base58 is case-sensitive, and folding it corrupts every mint.
- **Unknown is not zero.** Nullable columns stay NULL. A missing market cap is
  not a market cap of nothing, and `COALESCE(excluded.x, table.x)` on every
  upsert means a failed read cannot blank a good one.
- **Nothing is pruned but raw `api_usage`.** `db.py :: prune` deletes alerts
  after seven days, which is exactly why "what happened after our dormant
  alerts last month" could not be answered.

`data/cache.py` is the durable cache, and it is the largest API saving in the
codebase: the wallet and GMGN caches were six-hour in-process dicts on a bot
that redeploys on every push. TTL is a property of the DATA (`stable` 30d /
`semi` 6h / `volatile` 60s / `realtime` 10s), not of the caller.

**Chains are capability sets, not booleans.** `audit/chains.py` carries
`capabilities` per chain and `EVM_CHAINS` is derived from `WALLET_HISTORY`
rather than from `is_evm` — every consumer of that tuple asks a chain something
only an explorer can answer, so BNB and Robinhood must not appear in it. They
are in `EVM_WATCHABLE`. `chain.missing_signals()` is what a card must print
rather than silently omitting a signal nobody looked for.

## Phases 2-5: what was added, and the one rule they all follow

Four packages, each additive, each importable-from but never importing `audit/`:

    data/       durable store (Postgres or SQLite), cache, API usage
    intel/      deterministic trades, positions, features, scores, funding
    services/   ONE implementation per operation, shared by Telegram and web
    ai/         optional Claude tools, context, tiers -- never load-bearing
    dashboard/  admin API + React app; fails closed with no ADMIN_API_TOKEN

**The direction of imports is the guarantee.** `audit/` imports none of them,
so "the bot still works without all of this" is structural rather than a
promise. Delete any of the four and the watcher is unchanged.

`services/` exists because two front ends is two chances to drift. `/watch CA`
and a dashboard button both end in `watch_service.start`, and the service is a
wrapper -- it calls `audit.watch.add` and holds no thresholds of its own.

**Ethereum's RPC serves ~96 blocks of logs.** Measured 2026-09-08 against
publicnode: 96 back answers, 100 refuses as an archive request. The sweep asked
for up to `MAX_BLOCK_SPAN` (2000) and advanced its cursor only on success, so
about thirteen minutes after any stall it asked for a range the node would
never serve and then asked for the identical range every minute until a
restart -- Ethereum silently stopped watching. `Chain.max_log_lookback` (64 on
Ethereum) plus chunked catch-up with a per-chunk cursor advance is the fix. If
you add a chain, probe this before trusting the default.

**`validate_chains.py` is the antidote to a capability table drifting from
reality.** Run it before a release. It flags a chain that CLAIMS a capability
its provider will not serve, which is the failure that ends with a card
claiming something nobody checked.

## The intelligence engine (`intel/`)

Phase 3, and additive like `data/`: nothing in `audit/` imports it, nothing in
the alert path calls it, and deleting the directory leaves the bot working.
**No model computes a blockchain fact here** — trades come from pool events,
positions from trades, features from positions, scores from features, each step
readable and testable.

**A token transfer is not a trade.** One routed purchase produces five
transfers, two of them the same token in the same direction; counted as trades
that is five trades, three imaginary, and the wallet appears to have bought
twice what it did. `decoders.py` reads the pool's own Swap event and attributes
the wallet from the transaction. An aggregator splitting one order across three
pools is merged back into one Trade — otherwise "three buys in one block" feeds
straight into the bot score, and a parsing error becomes a claim about a wallet.

Uniswap V3 and V4 report both legs on one axis and use the **sign** to say
which way each went. Read unsigned, a -1000 output becomes 1.15e77 — a number
nobody notices being wrong, which makes every position meaningless. `_signed()`
exists for that, V4's convention is the opposite of V3's, and both are tested
by mutation.

Every Trade carries a **confidence**, and `MIN_CONFIDENCE = "medium"` means a
swap that cannot be attributed produces no Trade at all. A wrong trade poisons
a position, then an average entry, then a win rate, then a smart-money score,
and by then it looks like an opinion rather than a bug.

**Scores are independent axes, and two collapses are forbidden**: high activity
is not a bot (rhythm, repetition and hours are — a busy trader and a bot both
make 400 transactions a week), and a large balance is not a verdict on
behaviour. `MIN_SAMPLES` is checked *before* any arithmetic, so a thin wallet
gets `None` — "we cannot say" — never a low score, which reads as a finding.

**Relationships never claim common ownership.** The levels are possible /
likely / strong; `confirmed` does not exist. A shared *exchange* funder is
refused outright rather than scored low, because Binance funds millions of
wallets and a low score reads as a little evidence rather than none. A funder's
fan-out travels with every relationship built from it.

Known gap, stated rather than hidden: nothing yet writes `transactions` rows,
so the automation features have no samples in production and `bot`/`arbitrage`
will return `None` there. The engine is correct; the feed is Phase 4.

## Three scores on the card, and why they are three

`intel/significance.py` scores the BUY (against market cap, liquidity, volume,
wallet worth, position, entry timing). `intel/signal.py` holds wallet quality
and combines the two into the SIGNAL SCORE the card leads with. They are kept
apart because a 60 meaning "good wallet, small buy" and a 60 meaning "unknown
wallet, big buy" are different events, and one number cannot say which.

**A single axis is not a score.** Both modules refuse rather than renormalise
down to one dimension. Measured 2026-09-08: a buy with no market cap, no
liquidity, no volume and no wallet worth scored **75 — "strong"** off the
first-entry dimension alone, and an unpriced buy scored **90 — "exceptional"**
off the signal type alone, which is just the badge at the top of the card with
a number painted on it. `significance.score` needs two dimensions and at least
one that compares the buy to the market or the wallet; `signal_score` returns
None when only `type` survives. Both say which inputs were missing.

**The alert path reads, never builds.** `signal.wallet_quality` calls
`profile.load` and never `profile.build`. `ai/enrich.for_alert` builds the
Claude context **only when a model is actually going to read it** — measured
2026-09-08, `context.build` falls through to `profile.build`, which walks every
trade and position the wallet has: **47 database queries per alert**, on a path
that had already produced its whole card from three. Two now. That is a third
of a millisecond on SQLite and 47 round trips against Postgres, so the test
counts queries rather than reading the source — a source check passes the
moment somebody restores the call.

**A low score never suppresses an alert.** Dormant, Freshie and Whale are
decided before any of this runs and are untouched. A weak buy prints LOW SIGNAL
beside an alert that still went out, because a score that deletes its own
evidence can never be evaluated. `alert_intel` stores what the scorer knew at
alert time and **holds no column that could name a future fact** — outcomes
stay in `alert_performance`, joined on `alert_id`. There is a test that fails
if a column here starts naming one.

`audit/render.py` still imports nothing from `intel/`, `ai/` or `data/`. The
payload carries everything the card needs, `MIN_GRADED` included — that is why
the threshold travels in `quality["trading"]["min_graded"]` rather than being
imported for one integer.

## Dormancy is a comparison, not a threshold

`intel/dormancy.py`. The bug it exists for: a wallet that trades every nine
days, quiet for eleven, was announced as **DORMANT**. Eleven days is its
Tuesday. A fixed threshold cannot tell a wallet that STOPPED from one that is
SLOW, because the same gap means opposite things depending on whose gap it is.

So the current silence is compared against the wallet's **own** history —
episodes (a burst of nine transactions is one waking, not nine), median gap,
longest gap, active days. It costs no API call: `recentTs` is already in the
hit, because it is what the judge's gap walk read.

Three things that were wrong on the way and must not come back:

- **The maximum test cannot override the ratio.** A rigid rhythm has
  `max == median`, so any longer gap "breaks its record" — that scored 70 and
  printed DORMANT over a wallet keeping perfect time. Clearing the maximum
  nudges *within* the band the ratio chose.
- **Thin history is low confidence, not high.** Fewer than `MIN_GAPS` past
  gaps means there is nothing for the current one to be unusual against.
- **Unknown history is not an empty history.** An unreadable wallet is
  `unknown` with a reason, never "no activity".

Trading during the gap **disqualifies** dormancy outright (not a score
adjustment); transfers alone do not, because moving SOL is not trading. The
alert always still fires — detection is untouched, and only the headline and
the score change. `audit/render.py` reclassifies to RE-ENTRY / INFREQUENT
TRADER / ACTIVE ROTATOR from the assessment's own `headline`, so the
vocabulary lives in one module.

**`_span_short` already existed in render.py.** A second definition of that
name silently won at import and printed "25920m 0s" where the card wanted
"18d" — no error, no clue. The new one is `_gap_words`.

## Connections: an exchange is not a relationship

`intel/connections.py`, built on `relations.py` and `funding.py` rather than
beside them. `A → Binance → B` is sharing a bank; a graph that counts it
connects the whole chain to itself.

Two guards, catching different things: `funding.is_exchange` catches the hot
wallets somebody has identified, and `MAX_FANOUT` catches the ones nobody has —
an unlisted address that funded four thousand wallets is an exchange whether or
not it is on a list. The fan-out check is a DB query, so it runs on the ranked
few rather than every candidate; per-candidate it turned a 2-read alert path
into 12.

**"Strong" requires two independent KINDS of evidence.** Five wallets sniping
the same five launches co-enter constantly without being related — that is a
pattern in the tokens, not the wallets — so one kind, however often it repeats,
is capped below the strong floor. The levels stop at `strong`; nothing claims a
shared owner.

**Relationship analysis is Stage 4** and is gated on the tier the bot already
computes. Measured: an ordinary alert costs **3** database reads, an escalated
one **12**. The test asserts both, because a single budget cannot express a
staged path.

## Scan diffs and follow-ups: the two "what changed" engines

`services/scan_diff.py` stores a snapshot per **(chat_id, chain, token)** and
the next `/scan` reports what moved. Scoped by chat because two rooms have
looked at the same contract at different times, and "changed since the last
scan" means nothing if the last scan was somebody else's.

**A difference is not a change.** A position move needs BOTH 25% and $25.
Either test alone is wrong on real tokens: percentage alone reports a $12 dust
position tripling, dollars alone reports a whale trimming 2% of a large bag.
Two scans under `min_seconds` apart are treated as one — everything that moved
is the market moving. The token's own move leads the section, because a
position that grew 30% while the token grew 30% is a wallet that did nothing.

**Compare, THEN capture.** `for_scan` reads the previous snapshot before
writing the new one. The other order diffs a scan against itself and reports
nothing every time, which renders as "no changes" and is wrong rather than
absent.

`data/followup.py` answers what the WALLET did, which is the half a chart
cannot show. It reads rows the bot already wrote and **never fetches** — a
follow-up engine that read a chain would multiply the API cost by six per
alert.

**`unknown` is not `holding`.** On EVM the sweep sees buys crossing watched
pools and nothing else, so silence is silence; on Solana the token account's
own history is read, so silence is evidence. `basis` says which, on every row.
Getting this backwards would have the card claim it watched something it did
not.

**Only meaningful changes are SENT; every checkpoint is RECORDED.** A channel
that pings six times per alert to say "still holding" is a channel people mute,
and a muted channel loses the follow-ups that mattered.

The share sold is a **quantity** ratio. Proceeds over cost produced "sold 240%
of what it put in" about a wallet that sold most of a position after the token
tripled — that figure is a return, not a share. `tracking_service` computes it
the same way for the same reason.

**And nothing is sent to a room that did not ask.** `due()` joins `tracking`;
`observe()` does not. That split is the whole of the change made on
2026-09-09: every checkpoint is still recorded for every alert, so the history
and the dashboard timelines are complete, and only the *interruption* needs a
subscription behind it. The gate is a JOIN rather than a check in the worker
because two things call `due()` and a filter the caller has to remember is a
filter that is missing from one of them within a month.

## Tracking: an alert is a signal, not a subscription

`services/tracking_service.py`, and it exists because those two were the same
thing here and should never have been. Every alert used to schedule **six**
market reads and up to six Telegram replies whether anybody wanted them or
not — which is both the noise people mute and a provider bill nobody chose.

Work is in three tiers and only the third costs money:

| Tier | What | When |
|---|---|---|
| Free | Rows the bot already wrote — wallet events, position events, every follow-up checkpoint | always |
| Cheap | One passive market read per alert per horizon, batched per token | `repo.perf_horizons()`, **two** horizons now, not six |
| Paid | A tracking check that selected a TOKEN event | only for a token somebody asked about |

Measured 2026-09-09: 6 → 2 passive reads per alert, and 6 → 0 automatic
replies. The default subscription selects only wallet events, so it costs
**zero** provider calls for its whole life.

**The vocabulary lives in one module.** Which intervals exist, which events
exist, what a threshold defaults to, when the next check falls due — all in
`tracking_service`, because tracking is reachable from an inline keyboard, a
dashboard form and a scheduler, and three copies of "what does 15m mean" is
three chances for a subscription to be checked on a cadence nobody chose. The
dashboard fetches it from `/tracking/vocabulary` rather than keeping a list;
`audit/render.py` gets each event's display name **on the event**, the same
way `MIN_GRADED` rides in the alert payload.

**A checkbox that cannot fire must not exist.** The brief asked for a
`transfer` event. It is deliberately absent: until `.150` nothing fed
`token_transfers`, so the box would have been a control that never does
anything — the "never print a claim the data does not support" rule wearing a
different hat. Since `.150` the webhook writes it for TRACKED wallets only, so
a transfer event would still fire for a token only when a tracked wallet moved
it; wiring one back in needs that limit printed on the form, not just a
checkbox.

**Two ceilings, and the second was not obvious.** `MIN_INTERVAL_SEC` (5m) and
`MAX_ACTIVE_PER_CHAT` (25) were not enough on their own: measured after the
first cut, a 5m subscription with a price threshold would take **288** market
reads over 24h — more than the entire bot spent per day before any of this.
So `MARKET_MIN_INTERVAL_SEC` (30m) throttles the paid half while the cadence
still governs the free half at full speed, and the panel **says so** rather
than quietly doing less than the form implied.

**Idempotency is the constraint's job, not the verb's.** `UNIQUE (chat_id,
chain, token)` means POST and PATCH both land on `enable()` and both upsert.
Pressing Save twice, or from two dashboard tabs, updates one subscription
rather than creating a second that double-sends every check — and it is the
constraint that guarantees it, because there are two front ends and only one of
them can be checked by reading a file.

**Watching ≠ tracking.** Watching is "tell me when a wallet trips a signal
here"; tracking is "keep checking and tell me what happens after". A token can
be watched with tracking off, and that is the default. Neither implies the
other, and the watchlist prints both.

The Telegram form's draft lives in memory keyed by the MESSAGE, not in the
database. A form somebody abandoned must not become a subscription, and one
that survived a redeploy would be a subscription nobody pressed Save on.
Losing a draft to a restart costs one re-open; the other failure costs
provider calls forever.


## Machinery is not a buyer — on EVM only

A card once announced a bridge solver as a whale. It was a plain wallet, held
real money, and traded constantly, so every test passed. The tell was that it
had sent 16.8 million transactions. `WATCH_MACHINE_TXS` (default 50,000) is the
line. If a wallet you know is a person gets no alert, check that first.

**That gate lives in `judge_base` and nowhere else.** This section used to read
as a rule of the whole bot and it never was one — measured 2026-09-08, and it
is not a one-line fix, which is why the honest version is here rather than a
TODO. The gate needs an EXACT transaction count, and Solana's enrichment stops
at `MAX_SIG_PAGES * SIG_PAGE` = 3,000 signatures, setting `txCountExact: False`
past that. So a Solana wallet can never present both an exact count and one
over fifty thousand, and copying the branch across unchanged would add a
condition that can never be true.

On Solana the only thing standing between a bridge solver and a WHALE badge is
`flags.is_quiet` — a person having flagged it — plus the `bot` and `arb` labels
off the GMGN record, which need a record to have been read. Pinned by
`test_both_judges_apply_the_same_three_label_rules`, which asserts the gap
rather than a parity that does not exist. Fixing it properly means a cheap
machinery signal that does not depend on an exact count.


## The dashboard (`dashboard/web`)

React + TypeScript + react-router, built with Vite. **The `dist/` build is
committed** — `app.py` serves it from disk and there is no build step on
Railway, so a source change nobody rebuilt is a source change nobody deployed.

```bash
cd dashboard/web && npm run build   # tsc -b && vite build
```

| File | What it owns |
|---|---|
| `src/lib/api.ts` | The only way the app reaches data. Bearer token in sessionStorage; `download()` for authenticated file downloads |
| `src/lib/refresh.tsx` | The ONE live-data store. `useLive(path)` readers of the same path share one request and one clock (fastest reader wins); failures back off; hidden tabs slow down; a failed refresh goes STALE, never to zeros. `liveStats`/`liveResources` feed Health's "This dashboard" panel |
| `src/lib/nav.ts` | The page registry. Sidebar, breadcrumbs, Back and the command palette all read `PAGES`; a page missing here is missing everywhere |
| `src/lib/urlstate.ts` | Tabs, filters, sort and page in the query string (`useUrlState`, `useUrlNumber`, `useUrlFilters`, `useActiveFilters`) |
| `src/components/Breadcrumbs.tsx` | The global Back: the previous in-app place, else the parent list with its remembered filters |
| `src/components/CommandPalette.tsx` | Ctrl/Cmd+K. Pages locally, entities from `/search`; routes hits with `hitHref` from `SearchBox.tsx` |
| `src/components/ErrorBoundary.tsx` | Route-level boundaries: one failed page shows "what failed / retry", the shell survives |
| `src/components/EventCentre.tsx` | The bell. Derived from `/health` (already polled by the status bar), read/clear kept in localStorage |
| `src/lib/launchpads.ts` | LIVE / PARTIAL / NOT DETECTED / UNVERIFIED / ERROR, shared by the Launchpads tab and the Command Centre |
| `src/lib/ui.tsx` | Shared pieces. `num`/`usd`/`pct` return a dash for null, and only for null |
| `src/lib/intel.ts` | Wallet-intelligence shapes, the status/window vocabulary, and the export helpers |
| `src/components/DataTable.tsx` | Sortable/paginated table + `ScoreChip` (a number with its reasoning on hover) |
| `src/components/WalletIntel.tsx` | Every section of the wallet terminal. Evidence first; a missing number renders as its REASON |
| `src/lib/walletintel.ts` | The wallet document's shapes, the horizons, and `from=` — the investigation context that travels in the URL |
| `src/components/WalletActions.tsx` | Every per-wallet control. §29: no decorative buttons |
| `src/components/WalletTrackPanel.tsx` | The wallet tracking form, built from `/intel/tracking/vocabulary` |
| `src/components/TokenWallets.tsx` | A token's observed wallets, twelve views over one batched fetch |
| `src/components/QuickView.tsx` | Slide-over quick views for token, wallet, alert, deployment and launchpad. Mounted ONCE in `App.tsx`; any page opens one with `usePeek()` → `?peek=kind:chain:id`. Stored reads only |
| `src/components/ChainTabs.tsx` | ALL · SOLANA · ETHEREUM · BASE · BNB · ROBINHOOD, from the backend's registry, bound to `chain` in the URL (or controlled) |
| `src/components/ClearFilters.tsx` | Active filters as removable chips plus Clear all; each removal also drops `offset`/`page` |
| `src/components/Pager.tsx` | "1–100 of 3,654" with first/previous/next/last, for endpoints that return `total` |
| `src/pages/DeploymentDetail.tsx` | `/admin/deployments/:chain/:token`: evidence, the pipeline trail with the FIRST stopping reason, per-chat verdicts, cards (`/deployments/detail`) |
| `src/pages/LaunchpadDetail.tsx` | `/admin/deployments/launchpads/:key`: state at 24h and 7d, how it is identified, recent launches |
| `src/lib/icons.tsx` | The stroke icon set and the RayTrack mark. Nav icons are named here, not typed as glyphs |
| `src/lib/verdicts.tsx` | `Tradeable` / `RiskCell` / `Actionable` and their tone tables. Every page showing a verdict imports these |
| `src/components/Kpi.tsx` | The Command Centre instrument: value, `TrendChip` against the previous window, `Spark`, age, link |
| `src/components/Segmented.tsx` | A labelled segmented filter; `UrlSegmented` binds one to a URL key. Options can be disabled with a reason |
| `src/components/WatchButton.tsx` | Start a watch from a token page, in a room from `/rooms` (never a typed chat id) |

The shell (`App.tsx`, 2026-09-17 redesign): the RayTrack mark is a router
`Link` home with `aria-label="RayTrack Command Centre"`; the sidebar is six
groups (Home, Deployments, Market, Wallets, Analytics, System) and collapses
to an icon rail; `PageNav` (in `Breadcrumbs.tsx`) renders the Home-first
trail and, on a detail page, a real **Back** button. A registry entry with
`tabOf` (Launchpads) is a tab of another page: its route redirects, and
`isActive` lights it instead of the owning page. A detail page names itself
in the trail with `useCrumbName`.

### Verifying it

A typecheck and a build are not verification. Seed a store, run the real app
against it and drive the browser — every UI bug in this pass was found that
way and none of them would have failed `tsc`:

```bash
python <scratch>/seed.py            # a store with wallets, alerts, positions
DATA_DB_PATH=... ADMIN_API_TOKEN=... uvicorn app:app --port 8099
```

On macOS, a server started by the desktop app's preview runner from a repo
under `~/Desktop` can hang forever in `os.listdir` -- a folder-privacy prompt
nobody sees. Serve an rsynced copy from the scratchpad instead, and stub the
provider-touching workers (`followup_worker`, `deployintel_worker` and the
boot tasks) so local QA makes no provider call. Under viewport emulation the
screenshot tool mis-captures scrolled pages and coordinate clicks land on the
wrong element: use a tall viewport for screenshots and DOM `.click()` for
interaction checks. A `javascript_tool` script that times out keeps running
in the page -- a navigation loop left behind will keep changing the page
under the next check.

## Frontend traps

**Two same-tick URL updates both start from the stale URL.** A page calling
`setOffset(0)` then `setFilters(...)` loses the offset reset, because each
`setSearchParams` computes from the params of the last render. `useUrlFilters`
clears `offset`/`page` itself for exactly this reason — do not "tidy" that out.

**Two same-tick URL updates, again: use the key `useUrlState` already
clears.** The wallet page's trade filter wrote `side` and then reset its own
`toff` offset in the same tick, and the offset write -- computed from the
params of the last render -- put the stale URL back, so the filter never
appeared. There is no second write to add: `useUrlState` drops `offset` and
`page` for every key not in `KEEPS_PAGE`, so a pager that uses those key NAMES
gets the reset for free.

**A new poll on a page is a new clock.** The Command Centre is pinned by
`test_the_command_centre_is_one_request` to `/command` plus one list. A widget
that needs data gets a section on `/command`, not its own `useLive`. Two
readers of the SAME path cost one request, so a component and its page should
agree on the path and interval (see `Activity.tsx`).

**A component that polls is a poll on the page that mounts it.**
`ActivityFeed`, `TokenWallets` and `TrackingPanel` fetch for themselves, so
mounting one on the Command Centre added a clock the `useLive` regex in
`test_the_command_centre_is_one_request` could not see. The test now names
them; home-page data goes on `/command`.

**`isEmpty` on a live read replaces the page's own empty state.** `Body`
renders its generic "Nothing recorded yet." for `state === "empty"` before the
children run, so a page that explains its emptiness (Watchers: why 0, what to
do, three buttons) must not pass `isEmpty`.

**A text filter written to the URL per keystroke is a request per keystroke.**
Keep the typed value local and write it after a pause (`Tokens.tsx`).

**A descendant selector will reach inside a component you did not mean.**
`.cand-scores span { display: flex }` also matched the hover card's own spans —
whose `display: none` it outranked — so every hover card rendered permanently,
floating over the layout with nobody hovering. Use `>` for layout rules that
target a container's own children. The symptom is visual and silent: nothing
errors, nothing logs, and it only shows up in a screenshot.

**A width rule on `input` hits checkboxes too.** `.track-col input { width:
100% }` made every checkbox fill its column and pushed the labels to the far
edge, so the tracking form read as two unrelated lists side by side. Use
`input:not([type="checkbox"])`.

**A field-name mismatch renders as missing data.** The token wallet panel read
`first_observed`/`last_observed`; the registry returns `first_seen`/`last_seen`.
Every row said "— ago", which is precisely what the dash convention means when
it is telling the truth — so the bug is invisible unless you know the data is
there. When a whole column is dashes, check the key before believing it.

**Two sources for one number will disagree.** The dossier read behaviour scores
from the profile document while the leaderboard read `wallet_scores`, so a
wallet showed 77 in the list and "not judged" on its own page. A detail page
that contradicts the list it was opened from is worse than one that omits the
number.

**A media-query override loses to a later base rule of equal specificity.**
The phone rules for `.hero` and `.quick` sat in the big `@media` block near
the top of `styles.css`, and the base `.hero` rule further down won, so the
phone layout silently kept one card per row. Put an override after the rule
it overrides.

**Size the Command Centre by the content, not the viewport.** `main` is a
container (`container: page / inline-size`) because the sidebar collapses; a
viewport query cannot know how much room it left. Containment makes `main` a
containing block for `position: fixed` children -- the column-chooser scrim
covers `main`, not the top bar, which is fine; a new full-screen overlay must
be mounted outside `main` (as QuickView and the palette are).

**A query-string change is not a Back step.** The in-app stack compares
PATHS (`advance` in `Breadcrumbs.tsx`): a tab, a filter or a quick view
replaces the top entry. Comparing full URLs made Back on a token page whose
tabs had been clicked walk through the same token five times.

**Only filters reset the page.** `useUrlState` drops `offset` and `page` for
every key except `KEEPS_PAGE` (peek, view, horizon). It used to drop only
`page`, so changing chain on row 101 asked the new chain for row 101; and a
quick view must not throw the list back to row 1.

**A plain `<a href>` cannot download from an authenticated route.** The admin
token lives in sessionStorage and is sent as a bearer header — there is no
cookie — so a link opens the URL with no credential and the server correctly
returns 401. `download()` in `lib/api.ts` fetches with the header and hands the
browser a blob, taking the filename from `Content-Disposition` so the name in
the downloads folder is the one the server chose.

## Test traps

**`api.ADMIN_TOKEN` outlives the test that sets it.** `_auth` prefers the
module attribute over the environment, so assigning it in a test authenticates
every later route test against that token. Set `os.environ["ADMIN_API_TOKEN"]`
only. This cost a debugging round when the failure landed three test names away
from the cause — tests run in sorted order, so the blast radius is "everything
alphabetically after you".

**A test that sets `ADMIN_API_TOKEN` must put it back.** `_admin_client`
(tests.py, `.149`) sets it; `@_restores_admin_env` restores it. Left set, it
broke `test_the_admin_api_fails_closed` several names later. The dashboard's
`_RESPONSE_CACHE` also outlives a store: clear it when a test swaps
databases, or `/command` answers from the previous test's rows.

**Every script-style suite exits non-zero on failure.** `test_commands.py`
and `test_cards.py` printed FAILURES and exited 0 until `.145`, so a runner
reading exit codes counted them green. Keep the `raise SystemExit(...)` at the
bottom of each.

**`audit/` reaches services through a hook, never an import.**
`/walletcheck` shows the stored RayTrack record via
`audit.command.stored_record`, which `commands.py` sets to
`services.wallet_intel.stored_record`. Unset (tests, a store that will not
open) the card has no RayTrack section -- never "not in RayTrack", which
would be a claim made from our own failure.

**"Tracked" is `store.py`, not the registry.** The webhook list lives in
`wallets.json`; `wallet_status` has no TRACKED status. Candidates' Tracked
tab and its count both come from `_tracked_rows`.

**An export takes the page's whole filter set.** `/deployments/export` passes
every list filter to `deploy_store.recent_alerts(**filters)`, which reuses
`_recent_where`. A new filter on Deployment Intel goes to the export too.

**Inserting a function above a decorated one moves the decorator.** Anchoring
a new helper on `def target(` leaves `@safe(...)` above the NEW code; the file
then fails to import and every dashboard route test fails at once. Anchor on
the decorator line.

## Two test suites, and why `pytest` is safe now

    python tests.py      the main suite: one test per bug that actually shipped
    pytest               golden tests: conclusions that must not drift

`tests.py` is a SCRIPT with its own `check()` and its own runner. It is not a
pytest module and pytest does not collect it.

`pytest` used to be dangerous. Ten files here are named `test_*.py` (or close)
and are manual scripts that do their work at IMPORT time; three of them read
`../.helius_key` and make live calls. A bare `pytest` either crashed during
collection or spent credits, depending on whether the key file existed.

Three defences, in `conftest.py`:

* `collect_ignore` names the script-shaped files. A genuinely new `test_*.py`
  is still collected automatically -- the exclusion is a fact about those
  files, not a rule about the directory.
* The three scripts read the key inside `_helius_key()`, at run time.
* **A socket guard** fails any outbound connection to a non-loopback address.
  Patched on `socket.socket`, not on httpx, so it catches the call nobody
  remembered to mock -- including from a library this repo has never heard of.

A test that genuinely needs a provider: `@pytest.mark.live`, skipped unless
`--live`. Never on by default.

## What the store actually holds

Read `SOURCE_OF_TRUTH.md` before trusting any wallet metric. The short version:
`transaction_events`, `swaps` and `wallet_clusters` **have no writer**.
`trades` gets alerted buys plus, since `.138`, every buy and sell a TRACKED
wallet makes (from the webhook), and `transactions` gets tracked wallets'
signed transactions -- so positions close for tracked wallets only. Since
`.150`, `token_transfers` and `funding_edges` are written from the same
webhook (`flows.py`), again for tracked wallets only: every other wallet's
transfers, airdrops and funding are simply not recorded, and the wallet page
says `alerted_buys_only` rather than showing an empty table as a finding.

So bot scores are always `None`, and win rate / realised PnL / hold time /
profit capture are structurally unavailable rather than merely sparse. The
scorers are right to say "not enough evidence"; what was missing was any way to
tell that apart from "we looked and found nothing", which is what
`services/coverage.py` and `/admin/coverage` now say out loud.

Do not "fix" a blank column by defaulting it. Check the Coverage page first.

## Environment

`.env` is gitignored. Needed: `TELEGRAM_BOT_TOKEN`, `HELIUS_API_KEY`,
`GMGN_API_KEY`, `TELEGRAM_ADMIN_ID`. Base needs nothing.

`HELIUS_DEPLOYER_CALLS_PER_HOUR` (default 300) caps what Solana deployer
resolution may spend on the Helius key per hour; past it, lookups use the
public RPC as before. `0` turns Helius off for that path. The same key carries
the wallet webhooks, so do not raise it without looking at Helius's 429 count
on `/health` first. **A test that touches Solana resolution must set or clear
`HELIUS_API_KEY` itself** — a key in your shell changes how many hosts exist. Runtime state
(`access.json`, watches, wallets) lives on Railway's volume, not in git — the
local copies are stale and must not be treated as truth.

Run anything locally with `PYTHONPATH=.` and `PYTHONIOENCODING=utf-8` (the
Windows console cannot print the em-dashes the cards use).

---
paths:
  - "audit/evm.py"
  - "audit/evm_record.py"
  - "audit/scan_evm.py"
  - "audit/chains.py"
  - "audit/worth.py"
  - "audit/watch.py"
  - "validate_chains.py"
---

# EVM chains: Base, Ethereum, BNB, Robinhood

Explorers, RPC limits, capability tables and the EVM judge.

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

### Chain support, honestly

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
That is the KEYLESS alert path. A wallet's HISTORY on BNB and Robinhood is
read through keyed providers (`registry.PLAN`: Zerion for BNB, Etherscan
then Zerion for Robinhood), so history and quality verdicts exist there
when a key is set, while discovery, top traders and the alert signals do
not. `services/coverage.chain_features` is the per-feature map that says
which (`/chains`); never read one view as the other.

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

**Chains are capability sets, not booleans.** `audit/chains.py` carries
`capabilities` per chain and `EVM_CHAINS` is derived from `WALLET_HISTORY`
rather than from `is_evm` — every consumer of that tuple asks a chain something
only an explorer can answer, so BNB and Robinhood must not appear in it. They
are in `EVM_WATCHABLE`. `chain.missing_signals()` is what a card must print
rather than silently omitting a signal nobody looked for.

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

### Machinery is not a buyer — on EVM only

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

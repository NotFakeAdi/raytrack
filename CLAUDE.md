# RayTrack / Phooka — working notes

A Telegram bot (@phookabot) that watches Solana and Base tokens and alerts on
three kinds of buyer, audits tokens and wallets on demand, and tracks a set of
known wallets continuously. Python + FastAPI, deployed on Railway from `main`.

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
to the home group on release.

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

**Bash heredocs eat backslashes here.** Writing Python via `<<'PY'` turns `\\n`
into a real newline and produces unterminated string literals. Use the Write or
Edit tool for anything containing escapes, or build them with `chr(92)`.
Always `ast.parse` before writing a file this way.

**Two places deciding one fact will drift.** The badge and the worth line
disagreed for releases. `audit/worth.py` exists so that is not expressible.
Prefer one function both callers read over two guards that "should" match.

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

**BNB is not supported and is not a config away.** Blockscout runs no BNB
instance — `bsc.`, `bnb.` and `binance.blockscout.com` all answered 404 on
2026-09-07 — and BscScan needs an API key, which is the thing the Base work
exists to avoid. A BNB row would be a chain whose wallets cannot be read: no
dormancy, no age, no worth, so two of the three signals an alert reports would
be permanently absent. It was evaluated and deliberately left out.

**Base** has watch only — the three signals and the alert card. It runs on free
sources with no API key: Blockscout (`base.blockscout.com/api/v2`) for wallet
history and balances, the public RPC (`mainnet.base.org`) for `eth_getLogs` and
`eth_call`, GeckoTerminal for pools. Buys are polled once a minute, all pools
in one `eth_getLogs` (it takes an address array).

Known gaps on Base, all real work rather than config:
- `position` is hardcoded `None` — no avg entry / bag / P&L on Base cards.
- ~~Explorer links hardcoded to Solscan~~ — fixed in `2026.09.07.48`. The note
  was close but wrong in a way worth keeping: the problem was not three Solscan
  links spread over `render.py`, it was **one** link row in `watch_alert` whose
  three links were *all* Solana (Solscan, DexScreener `/solana/`, GMGN `/sol/`).
  The other two Solscan links live in `wallet` and `_check_main`, which only
  Solana paths reach, and are correct. `_EXPLORERS` / `_link` is now the one
  place a chain becomes a URL — add a row there, don't branch at a call site.
- Worth is reported as a native-balance floor in the **alert path**, and that
  is now deliberate rather than a gap. `/addresses/{w}/token-balances` does
  return priced positions — "verified working" was true and left out the cost.
  Measured 2026-09-07: vitalik.eth is **7,990 rows / 3.2MB / 34.3s** on
  Ethereum and 3,496 rows / 30.1s on Base, because every airdrop of dust comes
  back too. `PRICE_BUDGET` for the whole judge is 30s, so one call would spend
  it and stall the sweep. `EvmChain.portfolio_priced` exists for on-demand
  commands where somebody is waiting; `portfolio` stays the alert path's read.
  Unpriced holdings are counted and never valued — one real wallet came back
  44 priced against **2,127 unpriced**, and calling those zero would have
  reported a confident total that was mostly guesswork.
- `/scan`, `/price`, `/holders`, `/walletcheck` refuse EVM addresses at the
  door (`commands.B58` vs `commands.CA`).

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

## Machinery is not a buyer

A card once announced a bridge solver as a whale. It was a plain wallet, held
real money, and traded constantly, so every test passed. The tell was that it
had sent 16.8 million transactions. `WATCH_MACHINE_TXS` (default 50,000) is the
line. If a wallet you know is a person gets no alert, check that first.

## Environment

`.env` is gitignored. Needed: `TELEGRAM_BOT_TOKEN`, `HELIUS_API_KEY`,
`GMGN_API_KEY`, `TELEGRAM_ADMIN_ID`. Base needs nothing. Runtime state
(`access.json`, watches, wallets) lives on Railway's volume, not in git — the
local copies are stale and must not be treated as truth.

Run anything locally with `PYTHONPATH=.` and `PYTHONIOENCODING=utf-8` (the
Windows console cannot print the em-dashes the cards use).

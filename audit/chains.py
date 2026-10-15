"""Every chain this bot reads, and the handful of strings that differ.

One row per chain rather than one module per chain. Base arrived as its own
constants, its own poller and its own judge, which was right while there was one
EVM chain and stops being right at the second -- CLAUDE.md has said so since
Base landed: "the right move is a chain adapter interface rather than a third
copy of the Solana path".

What actually differs between Ethereum and Base is small: an RPC, an explorer
API, what the gas token is called, what each price index calls the network, how
long a block takes, and which tokens pools quote in. Swap topics, log parsing,
dormancy and worth are identical on every EVM chain, so they stay in audit/evm.py
and read their differences from here.

Solana has a row too, because two things are per-chain whatever the family: the
explorer a card links to, and what the indexes call it. It shares no client with
the EVM chains and never will.

Adding a chain should be a row and a test, not a subclass. If you find yourself
wanting `if chain == ...` outside this file, the thing you are branching on
probably wants to be a field here instead.

BNB is deliberately absent, and it is not an oversight to correct. The note that
used to be in CLAUDE.md said ETH and BNB both come free on the Blockscout
pattern. Half of that is true: eth.blockscout.com answers, and BNB has no
Blockscout instance at all -- bsc., bnb. and binance.blockscout.com all returned
404 on 2026-09-07. Its free alternative, BscScan, needs an API key, which is the
one thing the Base work was built to avoid. Adding a row for it would mean a
chain whose wallets cannot be read: no dormancy, no age, no worth, which is two
of the three signals an alert exists to report. If a keyless BNB index ever
appears, it is a row here and a set of tests -- not a URL bolted onto this
comment.
"""
import os
import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# What a chain can actually answer.
#
# A chain is not supported or unsupported. It is a SET of things that can be
# read about it for free, and the set differs per chain in ways that decide
# which cards are honest to print. Phase 1 measured this rather than assuming
# it, and the measurements are in IMPLEMENTATION_PLAN.md.
#
# The reason this is a capability set and not a boolean: a card that omits
# "dormant" because nobody could look is indistinguishable, to a reader, from a
# card that looked and found the wallet busy. That is the single most repeated
# rule in CLAUDE.md, and a per-chain feature flag is how it gets broken at
# scale. Anything that reports a signal must ask whether the chain can answer
# it, and say so when it cannot.
PRICES = "prices"                 # market cap, price, pools, liquidity
BUYS = "buys"                     # detect a purchase as it happens
TOKEN_META = "token_meta"         # name, symbol, decimals, supply
NATIVE_BALANCE = "native_balance"  # the gas token, from the chain itself
WALLET_HISTORY = "wallet_history"  # timestamps of past activity -> DORMANT
WALLET_AGE = "wallet_age"         # when the wallet was created  -> FRESH
PORTFOLIO = "portfolio"           # priced holdings              -> WHALE
HOLDERS = "holders"               # the holder list              -> /scan
RECORDS = "records"               # a cross-token trading record

# Everything a fully readable chain can do. Solana, Ethereum and Base have all
# of it today.
FULL = frozenset({PRICES, BUYS, TOKEN_META, NATIVE_BALANCE, WALLET_HISTORY,
                  WALLET_AGE, PORTFOLIO, HOLDERS, RECORDS})

# What a chain with a working RPC and a price index can do, and no more. No
# explorer means no wallet history, so no dormancy, no age, no holder list and
# no priced portfolio -- two of the three signals an alert exists to report.
#
# DEPLOY_FEED and DEPLOYER used to sit in this tier -- the one place it was
# richer than it looks, because both reached BNB and Robinhood without an
# explorer. Both went with the deployment pipeline in `.383`; the chains
# they described are unchanged.
RPC_ONLY = frozenset({PRICES, BUYS, TOKEN_META, NATIVE_BALANCE})

# Which capability each user-visible signal needs. Read by anything deciding
# whether it may look, so the mapping lives in one place instead of being
# re-derived at each call site.
SIGNAL_NEEDS = {
    "dormant": WALLET_HISTORY,
    "fresh": WALLET_AGE,
    "whale": PORTFOLIO,
}



@dataclass(frozen=True)
class Chain:
    key: str                      # what the rest of the code stores and compares
    name: str                     # what a card calls it
    family: str                   # "evm" or "solana"
    native: str                   # gas token symbol: ETH, BNB, SOL
    gecko: str                    # GeckoTerminal's name for the network
    dexscreener: str              # DexScreener's chainId for the network
    tx_url: str                   # explorer link for a transaction
    address_url: str              # explorer link for a wallet
    chart_url: str                # chart link for a token
    rpc: str | None = None        # JSON-RPC, EVM only
    scan: str | None = None       # Blockscout-shaped explorer API, EVM only
    chain_id: int | None = None   # EIP-155 id, EVM only
    block_seconds: float = 2      # how long one block takes, for block<->time
    max_block_span: int = 2000    # how wide one eth_getLogs may reach
    # How far BACK this chain's RPC will serve logs at all, which is a
    # different limit from how wide one call may be.
    #
    # Measured 2026-09-08 against ethereum-rpc.publicnode.com: 96 blocks back
    # answers, 100 does not -- "Archive requests require a personal token". A
    # sweep more than that far behind therefore asks for a range the node
    # refuses, and because the cursor only advances on success it then asks for
    # the same refused range forever. Ethereum watching stalls permanently
    # until a restart, roughly thirteen minutes after any hiccup.
    #
    # Base served 120 blocks without complaint on the same day and has run in
    # production for weeks at the 2000 default, so it keeps it.
    max_log_lookback: int = 2000
    # How far back a query for ONE token's mints -- `address` plus
    # Transfer-from-zero -- is served, where that is wider than the plain log
    # lookback. A token mints once or twice, so the answer stays tiny however
    # wide the range, and the first mint found is the creation transaction the
    # deployer resolver needs. None where it was not measured to work.
    mint_search_blocks: int | None = None
    # What pools quote in, and to how many places. Not cosmetic, and per chain
    # rather than per symbol: USDC has six decimals against WETH's eighteen, and
    # defaulting to eighteen prices every USDC-quoted buy at a trillionth of its
    # size -- which reads as no buys at all rather than as an error. The same
    # symbol is not the same number of places on every chain either, so this
    # table is keyed by address and cannot be shared between rows. It is the
    # CUBE "0 tokens" alert one level up.
    quotes: dict = field(default_factory=dict)

    # What this chain can be asked, measured rather than assumed. See the
    # constants at the top of this file.
    capabilities: frozenset = FULL

    @property
    def is_evm(self) -> bool:
        return self.family == "evm"

    def can(self, capability: str) -> bool:
        """May this chain be asked that question?

        The one call every feature makes before reading. Written as a method on
        the row so a new chain cannot be added without the answer existing --
        which is what a scattered `if chain.key == "bnb"` would allow.
        """
        return capability in self.capabilities

    def missing_signals(self) -> list[str]:
        """Which of dormant / fresh / whale this chain cannot look for.

        Returned so a card can SAY so. An alert on a chain with no wallet
        history has not found a wallet to be active -- it has not looked, and
        those are different sentences.
        """
        return sorted(name for name, need in SIGNAL_NEEDS.items()
                      if need not in self.capabilities)

    # There is deliberately no `indexed` flag. Every chain here can have its
    # wallets read -- Solana through Helius, the EVM chains through Blockscout
    # -- so a flag would be True everywhere and would only ever be a place for
    # false confidence to hide. The chain that could not be read was BNB, and
    # the answer to that was to leave it out rather than to carry a boolean.


def _env(key: str, suffix: str, fallback: str | None) -> str | None:
    """BASE_RPC_URL, ETHEREUM_SCAN_URL, and so on.

    Named off the chain key so the two that already exist keep their names --
    the running deploy sets BASE_RPC_URL and BASE_SCAN_URL, and renaming them
    in a refactor would take the Base watches down at the moment nobody was
    looking for that.
    """
    return os.getenv(f"{key.upper()}_{suffix}", fallback) or None


SOLANA = Chain(
    key="solana", name="Solana", family="solana", native="SOL",
    gecko="solana", dexscreener="solana",
    tx_url="https://solscan.io/tx/{}",
    # GMGN rather than an explorer, because on Solana it is the wallet page
    # that carries the trading record the cards quote.
    address_url="https://gmgn.ai/sol/address/{}",
    chart_url="https://dexscreener.com/solana/{}",
)

ETHEREUM = Chain(
    key="ethereum", name="Ethereum", family="evm", native="ETH", chain_id=1,
    gecko="eth", dexscreener="ethereum",
    rpc=_env("ethereum", "RPC_URL", "https://ethereum-rpc.publicnode.com"),
    scan=_env("ethereum", "SCAN_URL", "https://eth.blockscout.com/api/v2"),
    # THE API IS NOT THE LINK. `scan` above is Blockscout because it is
    # keyless and Etherscan's API is not; these two are what a PERSON taps
    # in a card, and there Blockscout is wrong twice over -- it is not
    # where anybody looks, and this file already records that it refuses
    # at random and sometimes goes down entirely. Tolerable in a fallback
    # reader, not in a link somebody is handed.
    tx_url="https://etherscan.io/tx/{}",
    address_url="https://etherscan.io/address/{}",
    chart_url="https://dexscreener.com/ethereum/{}",
    # Twelve seconds a block, so the same wall-clock sweep covers a sixth of
    # the blocks Base does. The span cap is about what one eth_getLogs will
    # answer for, not about time, so it does not scale with this.
    block_seconds=12,
    # Sixty-four, not the ninety-six that was measured to work. The boundary
    # tracks finality rather than a fixed count, so it moves; sitting well
    # inside it costs one extra call on a long catch-up and avoids rediscovering
    # this the next time an epoch runs long.
    max_log_lookback=64,
    quotes={
        "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2": ("WETH", 18),
        "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": ("USDC", 6),
        "0xdac17f958d2ee523a2206206994597c13d831ec7": ("USDT", 6),
        "0x6b175474e89094c44da98b954eedeac495271d0f": ("DAI", 18),
        "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599": ("WBTC", 8),
    },
)

BASE = Chain(
    key="base", name="Base", family="evm", native="ETH", chain_id=8453,
    gecko="base", dexscreener="base",
    rpc=_env("base", "RPC_URL", "https://mainnet.base.org"),
    scan=_env("base", "SCAN_URL", "https://base.blockscout.com/api/v2"),
    tx_url="https://basescan.org/tx/{}",
    address_url="https://basescan.org/address/{}",
    chart_url="https://dexscreener.com/base/{}",
    block_seconds=2,
    quotes={
        "0x4200000000000000000000000000000000000006": ("WETH", 18),
        "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913": ("USDC", 6),
        "0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca": ("USDbC", 6),
        "0x50c5725949a6f0c72e6c4a641f24049a917db0cb": ("DAI", 18),
        "0xc1cba3fcea344f92d9239c08c0568f6f2f0ee452": ("wstETH", 18),
    },
)

# BNB Chain. Buys and prices only, and the gap is the explorer.
#
# Measured 2026-09-08, and the earlier note in this file was right for a reason
# it did not state. No keyless Blockscout exists -- bsc., bnb., binance. and
# opbnb.blockscout.com all 404. Routescan's Etherscan-shaped API answers on its
# own host and then returns {"status":"0","message":"chain not supported"} for
# chain 56 on every module: txlist, tokentx, balance, addresstokenbalance,
# tokeninfo, tokenholderlist. BscScan needs a key, which is the thing the Base
# work exists to avoid.
#
# The near-miss worth recording, so nobody re-derives it: dormancy and age can
# in principle be read without an explorer by binary-searching
# eth_getTransactionCount over block height, because a nonce only rises when a
# wallet sends. It needs ARCHIVE access. bsc-rpc.publicnode.com answers
# "Archive requests require a personal token"; bsc-dataseed* return "missing
# trie node"; bsc.drpc.org served one archive nonce read and then refused
# eth_getBlockByNumber at the same height. One lucky call is not an endpoint.
#
# So BNB ships as RPC_ONLY: the sweep can see a buy, the indexes can price it,
# and dormant/fresh/whale are NOT offered rather than guessed at.
BNB = Chain(
    key="bnb", name="BNB Chain", family="evm", native="BNB", chain_id=56,
    gecko="bsc", dexscreener="bsc",
    rpc=_env("bnb", "RPC_URL", "https://bsc-rpc.publicnode.com"),
    scan=_env("bnb", "SCAN_URL", None),      # no keyless explorer exists
    tx_url="https://bscscan.com/tx/{}",
    address_url="https://bscscan.com/address/{}",
    chart_url="https://dexscreener.com/bsc/{}",
    # 0.45, not 3. Measured 2026-09-15 on bsc-rpc.publicnode.com: 10,000
    # blocks spanned 4,500 seconds. BSC shortened its blocks twice in 2025, and
    # the 3 written here made every BNB deadline read 6.7 times longer than the
    # chain actually serves -- so the queue believed a candidate had well over
    # an hour when it had minutes.
    block_seconds=0.45,
    # The same node served a mint-filtered query 8,000 blocks back and refused
    # 10,000 with 403, paged or not: a recency limit, about an hour. 7,000
    # keeps inside it.
    mint_search_blocks=7_000,
    capabilities=RPC_ONLY,
    quotes={
        "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c": ("WBNB", 18),
        "0x55d398326f99059ff775485246999027b3197955": ("USDT", 18),
        "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d": ("USDC", 18),
        "0xe9e7cea3dedca5984780bafc599bd69add087d56": ("BUSD", 18),
    },
)

# Robinhood Chain. Live, indexed, and one Cloudflare rule away from full
# support.
#
# Measured 2026-09-08: chain id 4663 (0x1237), head around block 57.4M, and
# rpc.mainnet.chain.robinhood.com serves eth_getLogs for Uniswap swap topics.
# Both price indexes carry it -- DexScreener as chainId "robinhood",
# GeckoTerminal as network "robinhood" -- with real Uniswap v4 liquidity.
#
# There IS a Blockscout instance at robinhoodchain.blockscout.com, and its
# /api/v2/tokens/{ca} returns exactly the shape audit/evm.py already parses:
# holders_count, decimals, symbol. It is behind Cloudflare bot management, and
# the block is on the CLIENT rather than a header -- curl with a browser
# User-Agent gets 200, while httpx gets 403 with its default UA and with an
# explicit one. That is TLS fingerprinting, and working around it would be
# detection evasion, so this ships without the explorer.
#
# The upgrade path is one line: if that host ever answers httpx, change
# capabilities to FULL and set `scan`. Everything else -- holders, dormancy,
# portfolios -- is the Base code path unchanged, because it is the same
# Blockscout API. Worth re-probing each phase; it costs one call.
#
# Note also that robinhood-rpc.publicnode.com refuses eth_getLogs on any
# historic range, so the primary RPC is the one that can sweep.
ROBINHOOD = Chain(
    key="robinhood", name="Robinhood Chain", family="evm", native="ETH",
    chain_id=4663, gecko="robinhood", dexscreener="robinhood",
    rpc=_env("robinhood", "RPC_URL", "https://rpc.mainnet.chain.robinhood.com"),
    scan=_env("robinhood", "SCAN_URL", None),   # Cloudflare; see above
    tx_url="https://robinscan.io/tx/{}",
    address_url="https://robinscan.io/address/{}",
    chart_url="https://dexscreener.com/robinhood/{}",
    # 0.1, not 2. Measured 2026-09-15 on rpc.mainnet.chain.robinhood.com:
    # 36,000 blocks spanned one hour. At the 2 written here, the 2,000-block
    # log walk looked like 67 minutes of history and was really three -- which
    # is most of why 782 Robinhood launches a day ended HISTORY_TOO_DEEP.
    block_seconds=0.1,
    # The same node answered a mint-filtered query over 2,000,000 blocks
    # (~56 hours) in about a second, for every token sampled.
    mint_search_blocks=2_000_000,
    capabilities=RPC_ONLY,
    # Read off the chain, not from memory. The addresses came from the pairs
    # DexScreener lists for this network and every one was then confirmed with
    # eth_call to symbol() and decimals() against Robinhood's own RPC on
    # 2026-09-08.
    #
    # That check is not ceremony. USDG is a SIX decimal stablecoin, and the
    # obvious assumption for a dollar token is eighteen -- which is the exact
    # shape of the bug CLAUDE.md records as "a real $680 buy printed as 0 CUBE",
    # a factor of a billion, silently, and reading as no buys rather than as an
    # error.
    quotes={
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73": ("WETH", 18),
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168": ("USDG", 6),
    },
)

ALL = (SOLANA, ETHEREUM, BASE, BNB, ROBINHOOD)
BY_KEY = {c.key: c for c in ALL}

# The EVM chains a bare 0x address could be on, in the order worth asking. An
# address is valid on every one of them at once, so this is a list of
# candidates and never an answer -- see `candidates()`.
#
# Derived from a CAPABILITY, not from is_evm, and that is deliberate. Every
# consumer of this tuple -- resolve_chain, identify, the market lookups, the
# quote pricing, the explorer links -- asks a chain something only an explorer
# can answer. Adding BNB and Robinhood to it would have those loops probe two
# chains that cannot reply: four calls where two used to do, on every miss,
# for two answers that are always "no".
#
# So this stays exactly what it was -- Ethereum and Base -- and stays that way
# by describing WHY rather than by listing them. The day Robinhood's explorer
# answers, its capabilities change and it appears here, in market.py, in
# render.py and in the chain probe at once, with no other edit.
EVM_CHAINS = tuple(c for c in ALL if c.is_evm and c.can(WALLET_HISTORY))

# Every EVM chain the sweep could watch, explorer or not. A buy can be seen
# with eth_getLogs alone, so this is the wider set -- and the one a future
# poller iterates. Nothing reads it yet; it is here so the distinction above is
# a stated design rather than an omission.
EVM_WATCHABLE = tuple(c for c in ALL if c.is_evm and c.can(BUYS))

# Chains that can be fully read. What "supported" means without an asterisk.
FULLY_SUPPORTED = tuple(c for c in ALL if c.capabilities == FULL)

# Two different defaults, because "no chain given" means two different things
# and collapsing them would be wrong in one of the two places every time.
#
#   DEFAULT      What a STORED record with no chain on it is. Everything that
#                predates this registry is Solana -- the Base path has set the
#                field since the day it shipped -- so a missing key reads as
#                Solana and old alert cards keep their Solscan links.
#   DEFAULT_EVM  Which EVM chain a bare 0x address is assumed to be on when
#                nobody can afford to look it up. A guess, and labelled as one
#                wherever it is used.
DEFAULT = SOLANA
DEFAULT_EVM = BASE


def get(key: str | None) -> Chain:
    """A chain by key. An absent or unrecognised key resolves to Solana.

    Resolves rather than raises: an alert card is not the place to discover a
    KeyError over a record written eight releases ago.
    """
    return BY_KEY.get((key or "").lower()) or DEFAULT


def from_index(chain_id: str | None) -> Chain | None:
    """Whatever a price index called the network, as a chain of ours.

    This is the only way to learn which chain a TOKEN is on, and it works
    because the indexes are asked about the token anyway -- the answer is
    already in the market row a watch just fetched, so it costs no extra call.

    Both vocabularies are matched because the indexes disagree with each other:
    DexScreener says "ethereum" where GeckoTerminal says "eth", and a market
    row can arrive from either one depending on which answered first. Matching
    only DexScreener's would have quietly resolved every Gecko-sourced
    Ethereum token to nothing, and nothing falls back to Base.

    None when the row carries no chain or names one this bot does not read --
    the caller decides what to do about that, because "no answer" and "a chain
    we do not support" want different sentences.
    """
    want = (chain_id or "").strip().lower()
    if not want:
        return None
    return next((c for c in ALL if want in (c.dexscreener, c.gecko)), None)


# ---------------------------------------------------------------------------
# Which chain an address is FILED under. One function, every writer.
#
# The owner, 2026-10-15, with a Tokens-page screenshot: CUBE (CUBES OS, a Base
# token) listed twice -- once as Solana with 12 alerts, once as Base with 8 --
# and "a lot of other plays with duplicates on sol and eth, in reality they
# are on eth, base. it happened with asteroid on eth as well". Chain is part
# of identity, so every reader grouping by (chain, token) split one token in
# two. The cause was a dozen writers each deciding the chain for themselves:
# `hit.get("chain") or "solana"` in the alert recorder, `entry.get("chain")
# or "solana"` in the top-up note (every Base top-up filed under Solana until
# .417, and still any top-up whose watch entry carries no chain), and
# `evm.chain_of(mint)` -- Base for ANY 0x address, "a fallback, not a
# reading" -- in the scan ledger, so an Ethereum scan was filed as Base.
#
# Every writer that files a token, a wallet or a contract under a chain now
# asks THIS, handing over whatever it actually read, most trusted first.
# `test_no_writer_keeps_its_own_solana_default` fails on a writer that goes
# back to deciding for itself.

_EVM_SHAPE = re.compile(r"^0[xX][0-9a-fA-F]{40}$")
_B58_SHAPE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")

# Every EVM chain key, explorer or not: "is this a reading of an EVM chain"
# is a question about the family, not about what the chain can answer.
EVM_KEYS = tuple(c.key for c in ALL if c.is_evm)


def family(address: str | None) -> str | None:
    """"evm", "solana", or None when the string is neither shape.

    An address says which FAMILY it belongs to and nothing more: the same
    forty hex digits are valid on Ethereum and on Base at once.
    """
    a = (address or "").strip()
    if _EVM_SHAPE.match(a):
        return "evm"
    if _B58_SHAPE.match(a):
        return "solana"
    return None


def _reading(r) -> Chain | None:
    """A reading as a chain of ours: a key ("base") or an index's name for
    one ("eth"). None for anything else -- including top_traders' "evm"
    placeholder, which names a family and not a chain."""
    want = (str(r) if r is not None else "").strip().lower()
    if not want:
        return None
    return BY_KEY.get(want) or from_index(want)


def chain_for(address: str | None, *readings, guess: bool = True) -> str | None:
    """THE chain key to file `address` under, from what was READ about it.

    `readings` are chain names in order of trust -- the market index's
    chainId, the watch entry's chain, the scanner's own chain, the hit's
    chain -- any of which may be None. The first reading of the address's
    own FAMILY wins:

      - a base58 address is Solana whatever a reading says: an EVM chain on
        a Solana mint is a mis-file, not a reading;
      - an 0x address takes the first EVM reading. A "solana" reading is
        skipped -- no 0x address is ever on Solana. With no EVM reading at
        all it is DEFAULT_EVM (Base), a guess labelled as one; `guess=False`
        returns None instead, for a writer that would rather count than
        guess (the boot repair, the legacy import);
      - anything else (a fixture, a malformed paste) takes the first
        reading given, as written (lower-cased), else DEFAULT: exactly what
        each `(x or "solana").lower()` this replaced did.
    """
    fam = family(address)
    if fam == "solana":
        return SOLANA.key
    if fam == "evm":
        for r in readings:
            c = _reading(r)
            if c is not None and c.is_evm:
                return c.key
        return DEFAULT_EVM.key if guess else None
    for r in readings:
        want = (str(r) if r is not None else "").strip().lower()
        if want:
            return want
    return DEFAULT.key

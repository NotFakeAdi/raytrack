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
from dataclasses import dataclass, field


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
    block_seconds: int = 2        # how long one block takes, for block<->time
    max_block_span: int = 2000    # how wide one eth_getLogs may reach
    # What pools quote in, and to how many places. Not cosmetic, and per chain
    # rather than per symbol: USDC has six decimals against WETH's eighteen, and
    # defaulting to eighteen prices every USDC-quoted buy at a trillionth of its
    # size -- which reads as no buys at all rather than as an error. The same
    # symbol is not the same number of places on every chain either, so this
    # table is keyed by address and cannot be shared between rows. It is the
    # CUBE "0 tokens" alert one level up.
    quotes: dict = field(default_factory=dict)

    @property
    def is_evm(self) -> bool:
        return self.family == "evm"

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
    tx_url="https://eth.blockscout.com/tx/{}",
    address_url="https://eth.blockscout.com/address/{}",
    chart_url="https://dexscreener.com/ethereum/{}",
    # Twelve seconds a block, so the same wall-clock sweep covers a sixth of
    # the blocks Base does. The span cap is about what one eth_getLogs will
    # answer for, not about time, so it does not scale with this.
    block_seconds=12,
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
    tx_url="https://base.blockscout.com/tx/{}",
    address_url="https://base.blockscout.com/address/{}",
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

ALL = (SOLANA, ETHEREUM, BASE)
BY_KEY = {c.key: c for c in ALL}

# The EVM chains a bare 0x address could be on, in the order worth asking. An
# address is valid on every one of them at once, so this is a list of
# candidates and never an answer -- see `candidates()`.
EVM_CHAINS = tuple(c for c in ALL if c.is_evm)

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

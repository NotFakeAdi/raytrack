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
    # What pools quote in, and to how many places. Not cosmetic: BNB's USDT has
    # EIGHTEEN decimals where Ethereum's has six, and defaulting to eighteen
    # would price every USDC-quoted buy at a trillionth of its size -- which
    # reads as no buys at all rather than as an error. This is the same lesson
    # the CUBE "0 tokens" alert taught, one level up.
    quotes: dict = field(default_factory=dict)

    @property
    def is_evm(self) -> bool:
        return self.family == "evm"

    @property
    def indexed(self) -> bool:
        """Whether a wallet's history can be read at all on this chain.

        Without an explorer API there is no transaction list, and without that
        there is no dormancy, no wallet age and no holder list -- two of the
        three signals an alert exists to report. A chain that is not indexed
        can still be watched for buys over RPC, but a card about one must not
        imply it looked at history and found none.

        Only ever an open question for EVM chains: Solana's history comes from
        Helius rather than from a Blockscout-shaped API, so keying this off
        `scan` alone would have called the best-covered chain unreadable.
        """
        return bool(self.scan) if self.is_evm else True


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

# BNB has no `scan`, and that is a measured fact rather than a gap waiting for
# a URL. Blockscout runs no BNB instance: bsc.blockscout.com, bnb.blockscout.com
# and binance.blockscout.com all answer 404 (checked 2026-09-07), so the pattern
# Ethereum and Base share does not reach it. The free alternative is BscScan,
# which needs an API key -- the one thing Base support was built to avoid.
#
# The row is here so the links and the price lookups are right, and so that
# `indexed` is False rather than the code assuming an explorer that is not
# there. Until a key or an index exists, BNB can be watched over RPC but its
# wallets cannot be read, and a card must say so rather than report an empty
# history as a quiet wallet.
BNB = Chain(
    key="bnb", name="BNB Chain", family="evm", native="BNB", chain_id=56,
    gecko="bsc", dexscreener="bsc",
    rpc=_env("bnb", "RPC_URL", "https://bsc-rpc.publicnode.com"),
    scan=_env("bnb", "SCAN_URL", None),
    tx_url="https://bscscan.com/tx/{}",
    address_url="https://bscscan.com/address/{}",
    chart_url="https://dexscreener.com/bsc/{}",
    block_seconds=3,
    quotes={
        "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c": ("WBNB", 18),
        # Eighteen, not six. BNB's stablecoins are the reason `quotes` carries
        # decimals per chain instead of per symbol.
        "0x55d398326f99059ff775485246999027b3197955": ("USDT", 18),
        "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d": ("USDC", 18),
        "0xe9e7cea3dedca5984780bafc599bd69add087d56": ("BUSD", 18),
    },
)

ALL = (SOLANA, ETHEREUM, BASE, BNB)
BY_KEY = {c.key: c for c in ALL}

# The EVM chains a bare 0x address could be on, in the order worth asking. An
# address is valid on every one of them at once, so this is a list of
# candidates and never an answer -- see `candidates()`.
EVM_CHAINS = tuple(c for c in ALL if c.is_evm)

DEFAULT = BASE


def get(key: str | None) -> Chain:
    """A chain by key, defaulting to Base.

    Records written before chains existed carry no key at all, and every one of
    them is Solana or Base -- so an unknown key resolves rather than raises. An
    alert card is not the place to discover a KeyError.
    """
    return BY_KEY.get((key or "").lower()) or DEFAULT


def for_dexscreener(chain_id: str | None) -> Chain | None:
    """Whatever a price index called the network, as a chain of ours."""
    want = (chain_id or "").lower()
    return next((c for c in ALL if c.dexscreener == want), None)

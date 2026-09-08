"""One shape per fact, whoever it came from.

The point of this module is a negative: nothing downstream of here should be
able to tell whether a Transfer arrived from Helius, from Blockscout, from an
RPC log or from GMGN. Today that knowledge is spread across the readers -- a
Solana leg carries `sol` and a Base leg carries `usd`, one has a `sig` and the
other a `tx_hash` -- and every consumer re-learns the difference. That is
affordable for two chains and stops being affordable at five.

Two rules the dataclasses enforce by construction:

**Chain is part of identity.** Every model that names an address names a chain,
and `key()` puts the chain first. There is no constructor that takes an address
without one.

**Unknown is None, and None is not zero.** `usd=None` means nothing would price
it; `usd=0.0` means it was priced at nothing. A dataclass with `usd: float = 0`
would have quietly converted the first into the second at every boundary, which
is the bug audit/worth.py exists to prevent, one layer lower.

`source` is carried on every model. Not for the consumer -- which must not
branch on it -- but so a row in the database can be traced back to what said
it, which is what makes a disagreement between two providers investigable
rather than mysterious.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict


def _now() -> int:
    return int(time.time())


def norm_address(chain: str, address: str) -> str:
    """One spelling per address, per chain.

    EVM addresses are case-insensitive and arrive in three different casings
    from three different providers -- Blockscout checksums them, the RPC
    lower-cases them, DexScreener does its own thing. Stored as they arrive,
    the same wallet becomes three wallets and its history splits across them.

    Solana is base58 and case-SENSITIVE, so it must not be touched. Getting
    this backwards corrupts every Solana address in the store, which is why the
    family test is on the chain rather than on the shape of the string.
    """
    a = (address or "").strip()
    if not a:
        return a
    # The PREFIX is matched case-insensitively, the address folded only if it
    # is. `0XABC…` is a valid spelling of an EVM address and arrives from a
    # URL bar and from anyone who upper-cased a paste; matching only "0x" let
    # it through unfolded, which is a second wallet with half the history.
    # Safe for Solana: base58 has no "0" in its alphabet at all, so no mint or
    # Solana wallet can begin with one.
    return a.lower() if a[:2].lower() == "0x" and len(a) == 42 else a


def key(chain: str, address: str) -> str:
    """The cache/identity key for one address on one chain.

    Deliberately the same shape as audit/store.py's `_key`, including its one
    concession: Solana keeps the bare address so entries written before chains
    existed still resolve. Two key functions that "should" match is the drift
    this codebase has been bitten by twice, so this one defers to that one.
    """
    a = norm_address(chain, address)
    return a if chain in (None, "", "solana") else f"{chain}:{a}"


@dataclass(slots=True)
class Wallet:
    chain: str
    address: str
    first_tx_ts: int | None = None
    last_tx_ts: int | None = None
    tx_count: int | None = None
    tx_count_exact: bool | None = None
    worth_usd: float | None = None
    worth_kind: str | None = None        # exact | floor | empty | unpriced | unknown
    position_count: int | None = None
    funder: str | None = None
    labels: list = field(default_factory=list)
    source: str = ""

    def __post_init__(self):
        self.address = norm_address(self.chain, self.address)

    @property
    def key(self) -> str:
        return key(self.chain, self.address)


@dataclass(slots=True)
class Token:
    chain: str
    address: str
    symbol: str | None = None
    name: str | None = None
    decimals: int | None = None
    supply: str | None = None            # text: a uint256 does not fit an int64
    holder_count: int | None = None
    source: str = ""

    def __post_init__(self):
        self.address = norm_address(self.chain, self.address)

    @property
    def key(self) -> str:
        return key(self.chain, self.address)


@dataclass(slots=True)
class Contract:
    chain: str
    address: str
    is_token: bool | None = None
    verified: bool | None = None         # None = nobody looked. See render.
    proxy: bool | None = None
    deployer: str | None = None
    creation_tx: str | None = None
    creation_ts: int | None = None
    source: str = ""

    def __post_init__(self):
        self.address = norm_address(self.chain, self.address)


@dataclass(slots=True)
class Transaction:
    chain: str
    tx_hash: str                          # a signature on Solana; both are ids
    block_number: int | None = None
    ts: int | None = None
    signer: str | None = None
    success: bool | None = None
    fee: float | None = None
    source: str = ""


@dataclass(slots=True)
class Transfer:
    """One token moving between two addresses. The atom every chain agrees on."""
    chain: str
    tx_hash: str
    token: str
    from_address: str | None = None
    to_address: str | None = None
    amount: str | None = None             # raw, as text
    amount_ui: float | None = None        # decimal-adjusted, when decimals known
    log_index: int = -1                   # -1 where the chain has no such thing
    ts: int | None = None
    source: str = ""

    def __post_init__(self):
        self.token = norm_address(self.chain, self.token)
        self.from_address = norm_address(self.chain, self.from_address or "") or None
        self.to_address = norm_address(self.chain, self.to_address or "") or None


@dataclass(slots=True)
class Swap:
    """Two legs in one transaction: what went in, what came out."""
    chain: str
    tx_hash: str
    wallet: str | None = None
    pool: str | None = None
    token_in: str | None = None
    token_out: str | None = None
    amount_in: float | None = None
    amount_out: float | None = None
    usd: float | None = None
    log_index: int = -1
    ts: int | None = None
    venue: str | None = None
    source: str = ""

    def __post_init__(self):
        self.wallet = norm_address(self.chain, self.wallet or "") or None
        self.token_in = norm_address(self.chain, self.token_in or "") or None
        self.token_out = norm_address(self.chain, self.token_out or "") or None


@dataclass(slots=True)
class Trade:
    """A swap read from one wallet's point of view, in one token.

    This is what the position engine consumes and what a card means by "bought".
    `usd` is None when the quote side could not be priced -- poll_evm already
    drops such legs rather than valuing them at zero, and this keeps that
    distinction instead of flattening it on the way into storage.
    """
    chain: str
    tx_hash: str
    wallet: str
    token: str
    side: str                             # "buy" | "sell"
    qty: float | None = None
    usd: float | None = None
    price_usd: float | None = None
    quote_symbol: str | None = None
    ts: int = 0
    venue: str | None = None
    source: str = ""

    def __post_init__(self):
        self.wallet = norm_address(self.chain, self.wallet)
        self.token = norm_address(self.chain, self.token)
        if self.side not in ("buy", "sell"):
            raise ValueError(f"side must be buy or sell, not {self.side!r}")


@dataclass(slots=True)
class FundingEvent:
    """Who paid for this wallet's first transaction.

    Its own model because "funded from an exchange 20 minutes before buying" is
    a signal in its own right, and on Solana it is already read (solana.py ::
    funder_from) and then thrown away into a string field.
    """
    chain: str
    wallet: str
    funder: str | None = None
    tx_hash: str | None = None
    amount_ui: float | None = None
    ts: int | None = None
    source: str = ""

    def __post_init__(self):
        self.wallet = norm_address(self.chain, self.wallet)
        self.funder = norm_address(self.chain, self.funder or "") or None


@dataclass(slots=True)
class ContractInteraction:
    """A wallet touching a contract that is not a plain transfer or swap."""
    chain: str
    tx_hash: str
    wallet: str | None = None
    contract: str | None = None
    method: str | None = None
    log_index: int = -1
    ts: int | None = None
    payload: dict = field(default_factory=dict)
    source: str = ""


def to_row(model) -> dict:
    """A dataclass as a plain dict, for the repositories."""
    return asdict(model)

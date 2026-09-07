"""Caches for enriched wallets and GMGN trader records.

This is the part worth keeping. After a few hundred scans it is how you
recognise a serial bundler the moment they appear in a new launch: their wallet
is already enriched and labelled from the last token they wrecked.

In-process dicts, so they die with the process. That is fine here and would not
be on serverless — RayTrack is a long-lived container, which is most of the
reason a three-minute scan is possible at all. Swap the six functions for
Postgres when they outgrow memory and nothing else changes.
"""
import time

WALLET_TTL = 6 * 3600
# A wallet's thirty-day record barely moves in an hour, and GMGN's free tier
# bans an IP for asking too often, so this cache is what makes the feature
# usable across repeated scans rather than a nice-to-have.
GMGN_TTL = 6 * 3600
MAX_ENTRIES = 50_000

_wallets: dict[str, dict] = {}
_gmgn: dict[str, dict] = {}


def _evict(store: dict) -> None:
    """Cheap eviction: drop the oldest insertions once over the cap."""
    if len(store) < MAX_ENTRIES:
        return
    for key in list(store)[: max(1, MAX_ENTRIES // 10)]:
        store.pop(key, None)


def _key(address: str, chain: str | None) -> str:
    """The cache key for one wallet on one chain.

    Solana keeps the bare address, so every entry written before chains existed
    still resolves and nothing warm is thrown away by this change.

    Every other chain is namespaced, because an address is NOT a wallet: the
    same forty hex digits exist on Ethereum and on Base with different
    histories, different balances and different dormancy. Keyed by address
    alone, the first chain to enrich one poisoned the other -- a wallet quiet
    on Base and busy on Ethereum would be alerted on as dormant, from the
    wrong chain's history, and the card would have no way to show that.
    """
    return address if chain in (None, "solana") else f"{chain}:{address}"


def get_wallet(address: str, chain: str | None = None) -> dict | None:
    w = _wallets.get(_key(address, chain))
    if not w:
        return None
    if time.time() - (w.get("enrichedAt") or 0) > WALLET_TTL:
        return None
    # A copy, not the stored object.
    #
    # Callers enrich what they are given -- w.update(await portfolio(...)) --
    # and several of them run at once: a scan and two token watches can all hold
    # the same wallet. Handing out the shared dict meant one task's failed
    # lookup could blank a field another task had already read and drawn a
    # conclusion from, which is how a card came to say WHALE above "could not be
    # priced". Nothing here is large enough for the copy to matter.
    return dict(w)


def put_wallet(wallet: dict) -> None:
    if not wallet or not wallet.get("address"):
        return
    wallet = dict(wallet)   # store a copy too, so the caller can keep mutating

    # A failure never overwrites a success.
    #
    # Several things write here -- a scan, a watch, the repair sweep -- and one
    # of them arriving with a rate-limited lookup used to erase a good reading
    # the others had already paid for. The next card then read the failure out
    # of the cache and printed "could not be priced" about a wallet that had
    # been priced correctly a minute earlier. Prices go stale, not wrong; the
    # older good number is kept and the reader is told when it was taken.
    # Keyed by chain as well as address -- see _key. A half-applied version of
    # this, where reads were namespaced and writes were not, would be worse
    # than neither: every lookup would miss, every wallet would be re-read on
    # every alert, and the cache would silently stop being a cache.
    key = _key(wallet["address"], wallet.get("chain"))
    old = _wallets.get(key)
    if old and old.get("usdKnown") and not wallet.get("usdKnown"):
        for k in ("usdKnown", "usdTotal", "positionCount", "positions",
                  "stableUsd", "pricedAt"):
            if k in old:
                wallet[k] = old[k]
        wallet.pop("priceError", None)
    elif wallet.get("usdKnown"):
        wallet["pricedAt"] = int(time.time())

    _evict(_wallets)
    _wallets[key] = wallet


def get_gmgn(address: str, chain: str | None = None) -> dict | None:
    # Namespaced by chain for the same reason the wallet cache is, and using
    # the same key function so the two cannot drift apart: a record rebuilt
    # from Ethereum transfers is not this address's record on Base, and stored
    # under the bare address the first chain to look would answer for both.
    r = _gmgn.get(_key(address, chain))
    if not r:
        return None
    if time.time() - (r.get("fetchedAt") or 0) > GMGN_TTL:
        return None
    return r


def put_gmgn(address: str, record: dict, chain: str | None = None) -> None:
    if not address or not record:
        return
    _evict(_gmgn)
    _gmgn[_key(address, chain)] = {**record, "fetchedAt": int(time.time())}


def cache_size() -> int:
    return len(_wallets)

"""Caches for enriched wallets and GMGN trader records.

This is the part worth keeping. After a few hundred scans it is how you
recognise a serial bundler the moment they appear in a new launch: their wallet
is already enriched and labelled from the last token they wrecked.

In-process dicts BACKED BY the durable store, since Phase 2. The dicts are
still the fast path and still answer almost everything; what changed is that a
miss now asks the database before it asks an API, and a write goes to both.

That sentence used to read "so they die with the process", and dying with the
process turned out to be the most expensive thing about them. Railway redeploys
on every push, so the first alert after a deploy re-paid a full wallet
enrichment, a priced portfolio and a GMGN record for wallets the bot had known
about an hour earlier -- and a redeploy happens far more often than the
six-hour TTL these entries were written for.

The TTLs are unchanged and the semantics are unchanged: same keys, same
copy-on-read, same refusal to overwrite a good price with a failed one. If the
durable store is absent or down, every function here behaves exactly as it did
before -- which is why the fallbacks below are unconditional rather than
guarded by a flag somebody has to set.
"""
import time

# Imported defensively. audit/ must not gain a hard dependency on data/: this
# package predates it, the tests exercise it on its own, and a broken import
# here would take the scanner down with it.
try:
    from data import cache as _durable
except Exception:                                   # pragma: no cover
    _durable = None

try:
    from data import usage as _usage
except Exception:                                   # pragma: no cover
    _usage = None


def _note_cached(source: str, category: str) -> None:
    """One provider call this cache made unnecessary.

    Without it the usage table could only ever report `cache_hits: 0`, which
    on a page headed "what is costing me requests" reads as "the cache never
    helps" -- a claim about the cache that the data did not support. It is a
    buffered append, not a write, so it stays off the cost of the alert path.
    """
    if _usage is None:
        return
    try:
        _usage.record(source, category, cache_hit=True, ok=True)
    except Exception:
        pass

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
    # EVM addresses lower-cased (v36): the wallet page looks entries up through
    # `data.models.key`, which lower-cases them, so a checksummed write here was
    # a portfolio the page could never find. Solana is never folded -- base58
    # is case-sensitive.
    return address if chain in (None, "solana") else f"{chain}:{address.lower()}"


def get_wallet(address: str, chain: str | None = None) -> dict | None:
    w = _wallets.get(_key(address, chain))
    if w is None:
        # Not in memory. Before paying for an enrichment, ask the store -- this
        # is the whole point of the durable layer, and the case it exists for
        # is the first minutes after a redeploy, when memory is empty and every
        # wallet in flight is one the bot already knew.
        w = _from_durable(address, chain)
        if w is None:
            return None
        _wallets[_key(address, chain)] = w
    if time.time() - (w.get("enrichedAt") or 0) > WALLET_TTL:
        return None
    # A wallet answered from here is a Helius enrichment that did not happen.
    _note_cached("helius", "wallet_cached")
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
                  "stableUsd", "pricedAt", "holdings", "holdingsComplete"):
            if k in old:
                wallet[k] = old[k]
        wallet.pop("priceError", None)
    elif wallet.get("usdKnown"):
        wallet["pricedAt"] = int(time.time())

    _evict(_wallets)
    _wallets[key] = wallet
    _to_durable(wallet, key)


def _from_durable(address: str, chain: str | None) -> dict | None:
    """The stored copy, if the store has a fresh one.

    Returns None on any failure at all, which lands the caller exactly where it
    was before this existed: a miss, and an API call. A cache that can fail a
    lookup loudly is worse than no cache.
    """
    if _durable is None:
        return None
    try:
        got = _durable.get(chain or "solana", "enrich", "wallet_profile",
                           _key(address, chain))
        return dict(got) if isinstance(got, dict) else None
    except Exception:
        return None


def _to_durable(wallet: dict, key: str) -> None:
    if _durable is None:
        return
    try:
        chain = wallet.get("chain") or "solana"
        # TTL taken from this module, not from the cache policy table, so the
        # two layers expire together. Two different lifetimes for one fact is
        # how a stale answer outlives the fresh one that replaced it.
        _durable.put(chain, "enrich", "wallet_profile", key, wallet,
                     ttl=WALLET_TTL)
    except Exception:
        pass


def get_gmgn(address: str, chain: str | None = None) -> dict | None:
    # Namespaced by chain for the same reason the wallet cache is, and using
    # the same key function so the two cannot drift apart: a record rebuilt
    # from Ethereum transfers is not this address's record on Base, and stored
    # under the bare address the first chain to look would answer for both.
    r = _gmgn.get(_key(address, chain))
    if r is None and _durable is not None:
        try:
            got = _durable.get(chain or "solana", "gmgn", "wallet_record",
                               _key(address, chain))
            if isinstance(got, dict):
                r = got
                _gmgn[_key(address, chain)] = r
        except Exception:
            r = None
    if not r:
        return None
    # The TTL is still checked here, against the record's own stamp, so a row
    # the store considered fresh cannot outlive this module's rule. GMGN bans
    # an IP for asking too often, which makes this cache the difference between
    # the feature working and the feature being unusable across repeated scans.
    if time.time() - (r.get("fetchedAt") or 0) > GMGN_TTL:
        return None
    # GMGN bans an IP for asking too often, so this is the cache whose hit
    # rate matters most -- and it was the one reporting zero.
    _note_cached("gmgn", "record_cached")
    return r


def put_gmgn(address: str, record: dict, chain: str | None = None) -> None:
    if not address or not record:
        return
    _evict(_gmgn)
    row = {**record, "fetchedAt": int(time.time())}
    _gmgn[_key(address, chain)] = row
    if _durable is not None:
        try:
            _durable.put(chain or "solana", "gmgn", "wallet_record",
                         _key(address, chain), row, ttl=GMGN_TTL)
        except Exception:
            pass


def cache_size() -> int:
    return len(_wallets)

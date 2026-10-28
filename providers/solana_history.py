"""A Solana wallet's past, from Helius -- the same parsed shape the webhook gets.

Two calls per page: `getSignaturesForAddress` (up to 1,000 signatures, one
credit) and the enhanced parser for the ones that did not fail (100 per
call). Failed signatures are dropped BEFORE parsing, so no credit is spent
parsing a transaction that moved nothing.

The parsed transactions are exactly what the Helius webhook delivers, so the
backfill reads them with `flows.read` -- the parser tracked wallets have run
on since `.150`. A trade reconstructed from history and a trade streamed live
are the same arithmetic, which is the only way "tracked" and "backfilled" can
share a ledger.
"""
from __future__ import annotations

import os

from .core import FAILED, OK, RATE_LIMITED, UNAVAILABLE, Result

MAX_SIGNATURES = 1000


#: History reads' own Helius key. Optional.
#:
#: WHY A SECOND KEY. Every history page is two Helius calls, and on one key
#: they spent the budget the wallet WEBHOOKS run on -- so background reads were
#: held to 40 pages an hour while that key was already answering about a third
#: of its calls with a 429, and reading every known wallet's history would have
#: taken weeks. On a key of its own, a backfill that runs out of rate or credit
#: pauses the backfill and nothing else: no alert waits behind it.
#:
#: NOT A REPLACEMENT for HELIUS_API_KEY. The webhook is registered on that
#: key's Helius account; swapping it would point webhook management at a
#: different account. Unset, history reads use HELIUS_API_KEY as before.
BACKFILL_KEY_ENV = "HELIUS_BACKFILL_API_KEY"


def dedicated() -> bool:
    """True when history reads have a key of their own."""
    return bool((os.environ.get(BACKFILL_KEY_ENV) or "").strip())


def _key() -> str:
    # The first key of the POOL when neither named key is set: the client
    # fails over through the rest (`helius_quota.ring`).
    from audit import helius_quota as HQ
    return ((os.environ.get(BACKFILL_KEY_ENV) or "").strip()
            or (os.environ.get("HELIUS_API_KEY") or "").strip()
            or next(iter(HQ.pool_values()), ""))


def _meter() -> str:
    """The usage book these calls belong to (see audit/helius.Helius)."""
    return "helius_backfill" if dedicated() else "helius"


_NO_KEY = f"neither {BACKFILL_KEY_ENV} nor HELIUS_API_KEY is set"


def _fail(e: Exception) -> Result:
    msg = str(e)
    # BOTH keys, not just the one in use: an error string can quote a URL
    # built from either, and a key in a log line is a key leaked.
    from audit import helius_quota as _hq
    for k in {(os.environ.get(BACKFILL_KEY_ENV) or "").strip(),
              (os.environ.get("HELIUS_API_KEY") or "").strip(),
              *_hq.pool_values()}:
        if k:
            msg = msg.replace(k, "***")
    from audit import helius_quota as HQ
    if isinstance(e, HQ.QuotaExhausted):
        # The account's allowance, not this wallet: RATE_LIMITED with the
        # reason, never FAILED as a finding and never "no trades". `meta`
        # tells the backfill when the key is next asked, so the row waits
        # for that rather than its own backoff.
        return Result(RATE_LIMITED, provider="helius", why=msg[:200],
                      meta={"quota": True, "key": e.key,
                            "retry_at": HQ.next_probe_at(e.key)})
    state = RATE_LIMITED if "429" in msg else FAILED
    return Result(state, provider="helius", why=msg[:200])


# One `getSignaturesForAddress` call serves up to MAX_SIGNATURES; the
# enhanced parser takes 100 at a time. Asking for 100 signatures per page
# therefore paid a full RPC call for every 100 transactions, when the same
# call could have covered five pages. This is the block size the history
# reader asks for, and it is what makes the second call the only per-page
# cost. Not MAX_SIGNATURES: a block is held in memory and a resume point
# inside it has to be exact, and 500 is already a 40% cut in calls.
SIGNATURE_BLOCK = 500

#: Transactions parsed per page. The enhanced endpoint's own chunk, so a
#: page is exactly one parse call -- and every page budget in
#: `wallet_backfill` keeps the meaning it was measured with.
PARSE_CHUNK = 100


async def signature_block(wallet: str, *, before: str | None = None,
                          limit: int = SIGNATURE_BLOCK) -> Result:
    """ONE signatures call: {"sigs": [{signature, err}], "more": bool}.

    Split out of `history_page` so a reader can pay for signatures once and
    then parse them a page at a time. `more` is "the block came back full",
    which is the only thing the RPC tells us.
    """
    if not _key():
        return Result(UNAVAILABLE, provider="helius",
                      why=_NO_KEY)
    from audit.helius import Helius
    want = max(1, min(limit, MAX_SIGNATURES))
    try:
        async with Helius(_key(), rps=4, meter=_meter()) as h:
            sigs = await h.get_signatures(wallet, limit=want, before=before)
    except Exception as e:                                   # noqa: BLE001
        return _fail(e)
    sigs = [s for s in (sigs or []) if s.get("signature")]
    return Result(OK, {"sigs": sigs, "more": len(sigs) >= want},
                  provider="helius")


#: What the enhanced parse was ASKED for and what it RETURNED, process-wide
#: (/health providers.backfill.parse). A wallet's own trades were missing
#: while other wallets' dust to it was read (owner, 2026-10-28); its own
#: were version-1 transactions. A parse that returns fewer than it was
#: asked for is what that looks like from here.
PARSE_STATS = {"asked": 0, "returned": 0, "calls": 0}


async def parse_page(signatures: list) -> Result:
    """The enhanced parse of up to PARSE_CHUNK signatures: {"txs": [...]}.

    The client chunks at 100 internally, so handing it more than that is
    more than one call -- the caller decides, rather than discovering it.
    """
    if not _key():
        return Result(UNAVAILABLE, provider="helius",
                      why=_NO_KEY)
    live = [s for s in (signatures or []) if s]
    if not live:
        return Result(OK, {"txs": []}, provider="helius")
    from audit.helius import Helius
    try:
        async with Helius(_key(), rps=4, meter=_meter()) as h:
            txs = await h.parse_transactions(live)
    except Exception as e:                                   # noqa: BLE001
        return _fail(e)
    PARSE_STATS["calls"] += 1
    PARSE_STATS["asked"] += len(live)
    PARSE_STATS["returned"] += len(txs or [])
    return Result(OK, {"txs": txs}, provider="helius")


async def history_page(wallet: str, *, before: str | None = None,
                       limit: int = 100) -> Result:
    """{"txs": parsed, newest first, "next": cursor for the next older page}."""
    if not _key():
        return Result(UNAVAILABLE, provider="helius",
                      why=_NO_KEY)
    from audit.helius import Helius
    try:
        async with Helius(_key(), rps=4, meter=_meter()) as h:
            sigs = await h.get_signatures(
                wallet, limit=max(1, min(limit, MAX_SIGNATURES)), before=before)
            if not sigs:
                return Result(OK, {"txs": [], "next": None, "seen": 0,
                                   "failed": 0}, provider="helius")
            live = [s["signature"] for s in sigs
                    if s.get("signature") and not s.get("err")]
            txs = await h.parse_transactions(live) if live else []
    except Exception as e:                                   # noqa: BLE001
        return _fail(e)
    return Result(OK, {"txs": txs, "next": sigs[-1].get("signature")
                       if len(sigs) >= limit else None,
                       "seen": len(sigs), "failed": len(sigs) - len(live)},
                  provider="helius")


async def symbols(mints: list) -> Result:
    """{mint: symbol}. A thin view of `assets`, which reads more from the same
    call."""
    r = await assets(mints)
    if not r.ok:
        return r
    return Result(OK, {m: a["symbol"] for m, a in (r.data or {}).items()
                       if a.get("symbol")}, provider="helius")


async def assets(mints: list) -> Result:
    """{mint: {symbol, supply, decimals}} for up to 200 mints, in ONE DAS call
    (`getAssetBatch`). `supply` is in whole tokens (decimals applied).

    The supply rides in the same response as the symbol, and it is what puts
    a trade's price on a market-cap scale: without it a backfilled wallet's
    wins table showed Entry MC and Exit MC as dashes on every row.

    A backfilled wallet's trades name mints the bot has never described, and
    a wins table of bare addresses is a table nobody reads. One batched call
    per run, only for mints the store has no symbol or supply for.
    """
    ids = [m for m in dict.fromkeys(mints or []) if m][:200]
    if not ids:
        return Result(OK, {}, provider="helius")
    if not _key():
        return Result(UNAVAILABLE, provider="helius",
                      why=_NO_KEY)
    from audit.helius import Helius
    try:
        async with Helius(_key(), rps=4, meter=_meter()) as h:
            res = await h.rpc("getAssetBatch", {"ids": ids}) or []
    except Exception as e:                                   # noqa: BLE001
        return _fail(e)
    out = {}
    for a in res if isinstance(res, list) else []:
        if not isinstance(a, dict) or not a.get("id"):
            continue
        ti = a.get("token_info") or {}
        sym = (ti.get("symbol")
               or ((a.get("content") or {}).get("metadata") or {}).get("symbol"))
        supply = None
        try:
            if ti.get("supply") is not None and ti.get("decimals") is not None:
                supply = float(ti["supply"]) / (10 ** int(ti["decimals"]))
        except (TypeError, ValueError):
            supply = None
        out[a["id"]] = {"symbol": str(sym)[:32] if sym else None,
                        "supply": supply if supply and supply > 0 else None,
                        "decimals": ti.get("decimals")}
    return Result(OK, out, provider="helius")


async def holdings(wallet: str) -> Result:
    """Every fungible position plus SOL, priced by Helius DAS. One call."""
    if not _key():
        return Result(UNAVAILABLE, provider="helius",
                      why=_NO_KEY)
    from audit.helius import Helius
    try:
        async with Helius(_key(), rps=4, meter=_meter()) as h:
            res = await h.search_fungible(wallet) or {}
    except Exception as e:                                   # noqa: BLE001
        return _fail(e)
    rows = []
    nb = res.get("nativeBalance") or {}
    if nb.get("lamports"):
        qty = int(nb["lamports"]) / 1e9
        px = nb.get("price_per_sol")
        rows.append({"token": None, "native": True, "symbol": "SOL",
                     "qty": qty, "price_usd": px,
                     "usd": nb.get("total_price") if px else None})
    for a in res.get("items") or []:
        ti = a.get("token_info") or {}
        try:
            qty = int(ti.get("balance") or 0) / 10 ** int(ti.get("decimals") or 0)
        except (TypeError, ValueError):
            continue
        if qty <= 0:
            continue
        pi = ti.get("price_info") or {}
        rows.append({"token": a.get("id"), "native": False,
                     "symbol": ti.get("symbol") or ((a.get("content") or {})
                                                    .get("metadata") or {})
                     .get("symbol"),
                     "qty": qty, "price_usd": pi.get("price_per_token"),
                     "usd": pi.get("total_price")})
    return Result(OK, {"rows": rows, "more": False}, provider="helius")

"""Starting, stopping and listing watches -- once, for every surface.

Every function here delegates to `audit.watch`, which stays the authority on
what a watch IS. What this adds is a single shape of answer and the durable
record, so a watch started from a dashboard button is indistinguishable, in
every table and every file, from one started with `/watch`.

Nothing here changes watch semantics. The judge, the thresholds, the dedup and
the cards are untouched -- Phase 4's rule is that Dormant, Freshie and Whale
keep working exactly as they did, and the way to keep that true is to not touch
the code that does it.
"""
from __future__ import annotations

import time

from audit import chains, watch

try:
    from data import record as datarecord
    from data import store as datastore
except Exception:                                   # pragma: no cover
    datarecord = datastore = None


def _ok(**kw):
    return {"ok": True, **kw}


def _no(reason: str, **kw):
    return {"ok": False, "reason": reason, **kw}


async def start(client, mint: str, chat_id, user_id=None,
                seconds: int | None = None) -> dict:
    """Begin (or extend) a watch. The single implementation of `/watch`.

    Returns the same dict whoever asked, including for the two outcomes that
    are not failures: `extended` when the room was already watching, and a
    refusal that names its reason.
    """
    seconds = int(seconds or watch.DEFAULT_SECONDS)
    seconds = max(60, min(seconds, watch.MAX_SECONDS))
    try:
        added, why, token = await watch.add(client, mint, chat_id, user_id,
                                            seconds)
    except Exception as e:
        return _no(f"{type(e).__name__}: {str(e)[:160]}")

    if not added and why not in ("extended",):
        return _no(why, mint=mint)

    entry = watch.entry(mint) or {}
    chain = entry.get("chain") or (token or {}).get("chain") or "solana"
    if datarecord and added:
        datarecord.watch_opened(
            mint, chat_id, chain=chain, user_id=user_id,
            symbol=(token or {}).get("symbol") or entry.get("symbol"),
            pool=entry.get("pool"), ends_ts=int(time.time()) + seconds)
    return _ok(mint=mint, extended=(why == "extended"), chain=chain,
               symbol=(token or {}).get("symbol") or entry.get("symbol"),
               until=int(time.time()) + seconds,
               # What the chain can and cannot look for, carried with the
               # answer so a caller can say so rather than leaving a reader to
               # read silence as a finding.
               missing_signals=chains.get(chain).missing_signals())


async def stop(mint: str, chat_id) -> dict:
    try:
        gone = await watch.remove(mint, chat_id)
    except Exception as e:
        return _no(f"{type(e).__name__}: {str(e)[:160]}")
    if not gone:
        return _no("that chat was not watching it", mint=mint)
    entry = watch.entry(mint) or {}
    if datarecord:
        datarecord.watch_closed(mint, chat_id,
                                chain=entry.get("chain") or "solana")
    return _ok(mint=mint)


async def stop_all(chat_id) -> dict:
    try:
        stopped = await watch.remove_all(chat_id)
    except Exception as e:
        return _no(f"{type(e).__name__}: {str(e)[:160]}")
    return _ok(stopped=stopped, count=len(stopped))


def listing(chat_id=None) -> dict:
    """Live watches -- for one chat, or every chat when chat_id is None.

    The dashboard asks without a chat and gets the whole registry; Telegram
    asks with one and gets that room's. Same function, so a watch cannot be
    visible in one surface and absent from the other.
    """
    if chat_id is not None:
        rows = watch.watching(chat_id)
        return _ok(watches=[_shape(r) for r in rows], scope=str(chat_id))

    now = time.time()
    out = []
    for mint in list(watch.mints()):
        entry = watch.entry(mint) or {}
        seats = entry.get("chats") or {}
        live = {c: s for c, s in seats.items() if (s.get("until") or 0) > now}
        if not live:
            continue
        out.append(_shape({**entry, "mint": mint,
                           "until": max(s.get("until") or 0 for s in live.values()),
                           "alerts": sum(1 for v in (entry.get("alerted") or {}).values()
                                         if isinstance(v, dict) and v.get("labels"))},
                          rooms=len(live)))
    return _ok(watches=sorted(out, key=lambda w: w["until"]), scope="all")


def _shape(row: dict, rooms: int | None = None) -> dict:
    chain = row.get("chain") or "solana"
    return {
        "mint": row.get("mint"),
        "symbol": row.get("symbol"),
        "chain": chain,
        "pool": row.get("pool"),
        "until": row.get("until"),
        "seconds_left": max(0, int((row.get("until") or 0) - time.time())),
        "alerts": row.get("alerts", 0),
        "mcap_at_watch": row.get("mcapAtWatch"),
        "rooms": rooms,
        "missing_signals": chains.get(chain).missing_signals(),
    }


def counts() -> dict:
    live = listing()["watches"]
    by_chain: dict[str, int] = {}
    for w in live:
        by_chain[w["chain"]] = by_chain.get(w["chain"], 0) + 1
    return {"active": len(live), "by_chain": by_chain}


def history(limit: int = 100, chain: str | None = None) -> dict:
    """Watches that have ended as well as those running.

    Reads the durable table rather than the live registry: `watches.json` only
    knows about what is running now, and "what have we ever watched" is a
    question about the past.
    """
    if not datastore or not datastore.ready():
        return _ok(watches=[], note="no durable store")
    sql = ("SELECT chain, token, symbol, chat_id, started_ts, ends_ts, "
           "ended_ts, active FROM watch_targets")
    args: tuple = ()
    if chain:
        sql += " WHERE chain=?"
        args = (chain,)
    sql += " ORDER BY started_ts DESC LIMIT ?"
    args += (limit,)
    return _ok(watches=datastore.engine.query(sql, args))

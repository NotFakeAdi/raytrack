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
from audit.redact import redact

import asyncio
import os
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


#: How a change to the watch registry reaches Helius: `app` registers ONE
#: coroutine function (its `commands.sync_webhook` on the bot's client) at
#: import. Unset -- a test, a script, no bot client yet -- nothing is synced
#: and the answer says nothing about the webhook rather than claiming it.
_webhook_sync = None


def set_webhook_sync(fn) -> None:
    """Register the webhook sync every start / stop here runs after a
    change. A hook, not an import: the bot's HTTP client lives in `app`,
    and a service importing the Telegram router or the app would tie this
    module to a running bot."""
    global _webhook_sync
    _webhook_sync = fn


async def _sync_webhook(chain: str | None) -> str | None:
    """Push the watched set to Helius after a change, and say how it went.

    The dashboard's Start / Stop never synced (the 2026-10-21 watchlist
    audit): only Telegram's /watch did, so a watch started from a button
    could stay off Helius for hours and its buys were never delivered --
    the owner's "watchlist is rigged". Every caller of start / stop gets it
    here, once. An EVM watch is polled, never on Helius: nothing to push.
    A sync that changes nothing costs no edit (`commands._main_fp`).
    Never raises: the watch itself already changed."""
    if chain and chain != "solana":
        return None
    hook = _webhook_sync
    if hook is None:
        return None
    # Bounded (the 2026-10-21 review): a sync is a list GET, the tracked
    # feed's sync and a PUT with a 40s timeout, nothing bounding the lot,
    # and the dashboard's request waited for all of it -- past its own
    # timeout, the operator saw a failure for a watch that WAS changed and
    # pressed again. Past the wait the sync goes on in the background
    # (shielded, so the answer's timeout does not cancel it) and the answer
    # says so; /health's main_webhook and the drift retry carry the outcome.
    try:
        task = asyncio.ensure_future(hook())
        _SYNCS.add(task)
        task.add_done_callback(_sync_done)
        return await asyncio.wait_for(asyncio.shield(task),
                                      timeout=SYNC_WAIT_S)
    except asyncio.TimeoutError:
        return ("webhook sync still running -- /health main_webhook says "
                "when it lands")
    except Exception as e:                                   # noqa: BLE001
        return f"webhook not synced: {type(e).__name__}"


#: How long a start / stop waits for its webhook sync before answering.
SYNC_WAIT_S = float(os.getenv("WATCH_SYNC_WAIT_S", "15"))
#: Syncs still running after their answer went: held so the loop does not
#: drop them, and so a failure is logged rather than "never retrieved".
_SYNCS: set = set()


def _sync_done(task) -> None:
    _SYNCS.discard(task)
    if task.cancelled():
        return
    e = task.exception()
    if e is not None:
        print("[watch sync]", type(e).__name__)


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
        return _no(f"{type(e).__name__}: {redact(e)[:160]}")

    if not added and why not in ("extended",):
        return _no(why, mint=mint)

    entry = watch.entry(mint) or {}
    # `chains.chain_for`: the entry's chain (the index's reading at
    # registration), then the token block's; an 0x mint is never Solana.
    chain = chains.chain_for(mint, entry.get("chain"), (token or {}).get("chain"))

    # A WATCH NOTHING SWEEPS IS NOT A WATCH. `poll_evm_all` iterates
    # `chains.EVM_CHAINS`, which is the EVM chains carrying
    # WALLET_HISTORY -- ethereum and base. BNB and Robinhood are
    # RPC_ONLY, so a watch placed on one of them is stored, counted,
    # listed, expires on schedule, and can never produce a single
    # alert. Nothing checked, because the chain is taken from whichever
    # index happened to price the token.
    #
    # It is still PLACED, because watching also means price history and
    # the watchlist, and the owner asked for those chains deliberately.
    # What changes is that the card says what it cannot do, rather than
    # letting silence read as "nothing happened".
    sweepable = (chain == "solana"
                 or any(c.key == chain for c in chains.EVM_CHAINS))
    no_buys = None if sweepable else (
        f"{chain} has no wallet history, so nothing sweeps it for buys: "
        "this watch tracks price and stays on the watchlist, but it "
        "cannot alert on a wallet.")

    if datarecord and added:
        datarecord.watch_opened(
            mint, chat_id, chain=chain, user_id=user_id,
            symbol=(token or {}).get("symbol") or entry.get("symbol"),
            pool=entry.get("pool"), ends_ts=int(time.time()) + seconds)
    # Section 12: /watch now means WATCH THIS TOKEN THROUGH THE SAME TOKEN
    # WATCH SYSTEM the wallet-first engine uses. Hooked here rather than in
    # `commands.py` because this function is the single implementation --
    # `/watch CA` and the dashboard button both end here, so both get it and
    # neither grows a second path.
    #
    # Additive and wrapped: a token watch that cannot be opened must not
    # cost the operator the watch they actually asked for. And `open_watch`
    # keeps the FIRST reason, so a token already watched because a tracked
    # wallet bought it stays TRACKED_WALLET_BUY with its original baseline
    # rather than being relabelled as manual.
    try:
        from services import wallet_alpha
        wallet_alpha.watch_manually(
            chain, mint, chat_id=chat_id, seconds=seconds,
            market={"symbol": (token or {}).get("symbol")
                    or entry.get("symbol"),
                    "mcap": (token or {}).get("mcap"),
                    "liquidity": (token or {}).get("liquidity"),
                    "pool": entry.get("pool")})
    except Exception as e:                                   # noqa: BLE001
        print("[watch_service] token watch not opened",
              type(e).__name__, str(e)[:120])

    # A NEW seat can change what Helius must carry; an extension cannot.
    webhook = await _sync_webhook(chain) if added else None
    # The seat's own end: an extension never shortens a watch any more
    # (`watch.add`), so `now + seconds` is not always the answer.
    seat = ((entry.get("chats") or {}).get(str(chat_id)) or {})
    return _ok(mint=mint, extended=(why == "extended"), chain=chain,
               symbol=(token or {}).get("symbol") or entry.get("symbol"),
               until=int(seat.get("until") or (time.time() + seconds)),
               webhook=webhook,
               # What the chain can and cannot look for, carried with the
               # answer so a caller can say so rather than leaving a reader to
               # read silence as a finding.
               missing_signals=chains.get(chain).missing_signals(),
               # And the stronger version of the same point: on a chain
               # no poller reads, "no alerts" is not a quiet market.
               sweepable=sweepable, no_buys=no_buys)


async def stop(mint: str, chat_id) -> dict:
    # The chain BEFORE the removal. Read after it, the last room's /unwatch
    # found no entry (the registry drops a token nobody watches), fell to
    # "solana", and closed a Solana watch_target and token watch that never
    # existed -- leaving an 0x token's real ones open for ever.
    chain = watch.entry_chain(mint)
    try:
        gone = await watch.remove(mint, chat_id)
    except Exception as e:
        return _no(f"{type(e).__name__}: {redact(e)[:160]}")
    if not gone:
        return _no("that chat was not watching it", mint=mint)
    if datarecord:
        datarecord.watch_closed(mint, chat_id, chain=chain)
    # AND CLOSE THE ENGINE'S WATCH, or the sync is one-way. `start` has
    # opened a `token_watches` row since section 12; stopping never closed
    # one, so /unwatch left the token on the engine's watchlist for ever and
    # the two interfaces disagreed about what is being watched. An
    # asymmetric sync is worse than none: it looks correct until somebody
    # unwatches something.
    #
    # ONLY A WATCH THIS ROOM'S REQUEST OPENED. A token being watched
    # because a tracked wallet bought it is the ENGINE's, and a person
    # unwatching their own copy must not switch off the wallet-first
    # engine's reason for looking.
    try:
        from data import universe as _U
        w = _U.get_watch(chain, mint)
        if w and w.get("reason") == _U.MANUAL_WATCH and w.get("id"):
            _U.archive_watch(int(w["id"]), "STOPPED", "unwatched in Telegram")
    except Exception as e:                                   # noqa: BLE001
        print("[watch_service] token watch not closed",
              type(e).__name__, str(e)[:120])
    return _ok(mint=mint, webhook=await _sync_webhook(chain))


async def stop_everywhere(mint: str) -> dict:
    """Stop one watch in every room that holds it. The admin-level stop.

    This exists because the dashboard has no chat to speak for. It lists the
    whole registry, so every row it shows may be held by several rooms and by
    none that the operator is in -- and `stop(mint, chat_id)` with no chat_id
    was the bug: the UI sent null, the API refused it as a missing field, and
    the button did nothing while looking like it had worked.

    It is still not a second implementation. `watch.chats_for` names the rooms
    and `watch.remove` does the removing, once per room, exactly as /unwatch
    does -- so a watch stopped here leaves the registry, the webhook and the
    durable table in the same state as one stopped from Telegram.
    """
    rooms = watch.chats_for(mint)
    if not rooms:
        return _no("nothing is watching that", mint=mint)
    chain = watch.entry_chain(mint)
    stopped, failed = [], []
    for chat_id in rooms:
        try:
            if await watch.remove(mint, chat_id):
                stopped.append(chat_id)
                if datarecord:
                    datarecord.watch_closed(mint, chat_id, chain=chain)
            else:
                failed.append(chat_id)
        except Exception as e:
            failed.append(chat_id)
            print("[watch_service.stop_everywhere]", type(e).__name__, redact(e)[:90])
    if not stopped:
        return _no("could not stop it in any room", mint=mint, failed=failed)
    # `failed` travels even on success. "Stopped in 3 of 4 rooms" is a
    # different sentence from "stopped", and a caller that cannot tell them
    # apart will print the second one.
    return _ok(mint=mint, chain=chain, rooms_stopped=len(stopped),
               chats=stopped, failed=failed,
               webhook=await _sync_webhook(chain))


async def stop_all(chat_id) -> dict:
    try:
        stopped = await watch.remove_all(chat_id)
    except Exception as e:
        return _no(f"{type(e).__name__}: {redact(e)[:160]}")
    return _ok(stopped=stopped, count=len(stopped),
               webhook=(await _sync_webhook(None) if stopped else None))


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
                          rooms=len(live), chats=[int(c) for c in live]))
    return _ok(watches=sorted(out, key=lambda w: w["until"]), scope="all")


def one(mint: str) -> dict:
    """One live watch, or a refusal that says it is not running.

    Separate from `listing()` so a detail page does not walk the whole registry
    to find a row it already has the key for.
    """
    entry = watch.entry(mint)
    if not entry:
        return _no("not being watched", mint=mint)
    now = time.time()
    live = {c: s for c, s in (entry.get("chats") or {}).items()
            if (s.get("until") or 0) > now}
    if not live:
        return _no("the watch has expired", mint=mint)
    row = _shape({**entry, "mint": mint,
                  "until": max(s.get("until") or 0 for s in live.values()),
                  "alerts": sum(1 for v in (entry.get("alerted") or {}).values()
                                if isinstance(v, dict) and v.get("labels"))},
                 rooms=len(live), chats=[int(c) for c in live])
    # Per-room detail, which the whole-registry listing deliberately omits:
    # one page about one token can afford it, a table of forty cannot.
    row["seats"] = [{"chat_id": int(c),
                     "started": s.get("at"),
                     "until": s.get("until"),
                     "mcap_at_watch": s.get("mcapAt")}
                    for c, s in sorted(live.items())]
    return _ok(watch=row)


def everything(chain: str | None = None, limit: int = 500) -> dict:
    """Every token being watched, from BOTH records, deduped. THE one.

    "Why is this watching 0" was reported about a page showing nothing
    while three watches were open, and the cause is that this product
    has two watch records -- a fact about its history, not a design:

    * `audit/watch.py`'s registry (`watches.json` on the volume) is what
      `/watch`, the webhook and the status bar use.
    * `token_watches` is the wallet-first engine's, written by
      `universe.open_watch` when a tracked wallet buys.

    `/watch` has opened a row in both since section 12, but a watch
    started before that, or by the ENGINE alone, lives in exactly one.
    So the Watches page (registry only) could not see a watch the engine
    opened, and the engine could not see a manual watch -- each
    counting a different half and both calling it "watching".

    This lives in `watch_service`, and nowhere else, because every
    surface needs the same answer: CLAUDE.md's first trap is two places
    deciding one fact, and the fix it names is one function both callers
    read. Rows come back in the same shape `listing()` produces, so a
    caller can swap one for the other, plus `source` ("registry",
    "engine" or "both") and `reason` -- a reader who sees 7 here and 5
    in the status bar has to be able to find the two that differ.
    """
    rows: dict = {}
    base = listing() or {}
    for w in base.get("watches") or []:
        ch = chains.chain_for(w.get("mint"), w.get("chain"))
        if chain and ch != chain:
            continue
        rows[(ch, w.get("mint"))] = {**w, "source": "registry",
                                     "reason": w.get("reason") or "watchlist"}
    try:
        from data import universe as _uni
        for w in _uni.watches(status="open", limit=limit) or []:
            raw = (w.get("chain") or "").lower()
            # Keyed by the chain the row is SHOWN under, like the registry
            # half: an engine watch of an 0x token the repair left under
            # Solana was keyed "solana", missed its EVM twin and was listed
            # twice, both shown as Base (the review). A stray joins the one
            # EVM row already listed for its address, else the EVM default.
            tok = w.get("token")
            evm = chains.family(tok) == "evm"
            same = [k for k in rows if (str(k[1] or "").lower()
                                        == str(tok or "").lower()
                                        if evm else k[1] == tok)]
            ch = chains.chain_for(tok, raw)
            if ch != raw:
                twins = [k for k in same if k[0] in chains.EVM_KEYS]
                if len(twins) == 1:
                    ch = twins[0][0]
            if chain and ch != chain:
                continue
            # The registry's spelling of the address when it has the row
            # (an EVM mint typed checksummed is still one token).
            key = next((k for k in same if k[0] == ch), (ch, tok))
            prior = rows.get(key)
            if prior:
                # BOTH, and the registry's clock wins: `until` is what
                # the sweep actually honours, and the engine row's
                # `expires_at` is the engine's own bookkeeping.
                # (A stray engine copy joining its EVM engine twin is
                # still one engine watch, not "both".)
                if prior.get("source") in ("registry", "both"):
                    prior["source"] = "both"
                prior["symbol"] = prior.get("symbol") or w.get("symbol")
                prior["reason"] = w.get("reason") or prior.get("reason")
                continue
            until = w.get("expires_at")
            rows[key] = _shape({
                "mint": w.get("token"), "symbol": w.get("symbol"),
                "chain": ch, "pool": w.get("pool"), "until": until,
                "added": w.get("started_at"),
                "mcapAtWatch": w.get("first_mc"),
            }, rooms=1 if w.get("chat_id") else None,
                chats=[int(w["chat_id"])] if w.get("chat_id") else None)
            rows[key]["source"] = "engine"
            rows[key]["reason"] = w.get("reason")
            # Engine-only extras the registry has no column for. They are
            # the reason the row exists, so dropping them to fit one
            # shape would make the merged list poorer than either half.
            rows[key]["state"] = w.get("status")
            rows[key]["holders"] = w.get("holders")
            rows[key]["peak_mc"] = w.get("peak_mc")
            rows[key]["latest_mc"] = w.get("latest_mc")
            # EVERY FIGURE THE WATCH ALREADY HOLDS. These were on the
            # row all along and were not carried, so a watched token
            # outside the scanner's window rendered as a line of
            # dashes -- market cap, liquidity, age and holders all
            # blank for a token the bot has been measuring for days.
            # Reported as "empty spaces. I told you to fix it if you
            # see". Nothing here is a read; it is what the sweep wrote.
            rows[key]["liquidity"] = w.get("current_liquidity")
            rows[key]["first_mc"] = w.get("first_mc")
            rows[key]["token_age_sec"] = w.get("token_age_sec")
    except Exception as e:                                   # noqa: BLE001
        print("[watch_service] engine watches unavailable",
              type(e).__name__, str(e)[:90])

    # AND FOR THE REGISTRY-ONLY ONES, the newest reading the bot has
    # already stored. A watch opened by `/watch` has no engine row, so
    # every figure above is absent for it -- which rendered as a line
    # of dashes for a token somebody is actively watching. Read from
    # `token_performance_snapshots` and `tokens`, both of which this
    # bot writes: no provider call, the rule every dashboard path here
    # follows.
    need = [r for r in rows.values()
            if r.get("latest_mc") is None or r.get("liquidity") is None
            or r.get("holders") is None]
    if need:
        try:
            from data import engine as _e
            marks = ",".join("(?,?)" for _ in need)
            flat: list = []
            for r in need:
                flat += [r.get("chain"), r.get("mint")]
            snap: dict = {}
            for m in (_e.query(
                    f"SELECT chain, token, mcap_usd, liquidity_usd, ts "
                    f"FROM token_performance_snapshots "
                    f"WHERE (chain, token) IN ({marks}) ORDER BY ts ASC",
                    tuple(flat)) or []):
                snap[(m["chain"], m["token"])] = m
            held: dict = {}
            for t in (_e.query(
                    f"SELECT chain, address, holder_count FROM tokens "
                    f"WHERE (chain, address) IN ({marks})",
                    tuple(flat)) or []):
                held[(t["chain"], t["address"])] = t.get("holder_count")
            for r in need:
                key = (r.get("chain"), r.get("mint"))
                m = snap.get(key) or {}
                if r.get("latest_mc") is None:
                    r["latest_mc"] = m.get("mcap_usd")
                if r.get("liquidity") is None:
                    r["liquidity"] = m.get("liquidity_usd")
                if r.get("holders") is None:
                    r["holders"] = held.get(key)
        except Exception as e:                               # noqa: BLE001
            # A reading that cannot be fetched leaves the figure absent,
            # which is what it was. Never a zero.
            print("[watch_service] stored readings unavailable",
                  type(e).__name__, str(e)[:90])

    out = sorted(rows.values(), key=lambda r: -(r.get("started") or 0))
    return {
        "ok": True, "watches": out[:limit], "total": len(rows),
        "registry": sum(1 for r in rows.values()
                        if r["source"] in ("registry", "both")),
        "engine": sum(1 for r in rows.values()
                      if r["source"] in ("engine", "both")),
        "scope": "all",
    }


def _shape(row: dict, rooms: int | None = None,
           chats: list | None = None) -> dict:
    chain = chains.chain_for(row.get("mint"), row.get("chain"))
    return {
        "mint": row.get("mint"),
        "symbol": row.get("symbol"),
        "name": row.get("name") or None,
        "chain": chain,
        "pool": row.get("pool"),
        "pools": row.get("pools") or None,
        "until": row.get("until"),
        "seconds_left": max(0, int((row.get("until") or 0) - time.time())),
        "started": row.get("added"),
        "alerts": row.get("alerts", 0),
        "mcap_at_watch": row.get("mcapAtWatch"),
        "rooms": rooms,
        # The rooms themselves, so a dashboard can stop one seat rather than
        # all of them. Admin-only data on an admin-only route.
        "chats": chats,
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

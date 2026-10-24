"""Periodic checks over the WATCHED tokens.

Two of them read only. The third, `snapshot_pass`, is the one that spends:
it samples every open watch's market into `token_performance_snapshots`,
because nothing else did for a token a tracked wallet bought -- see its
docstring for the bound and the batch it uses. It then measures matured
wallet buys forward from those samples (`services/forward_returns.py`),
which reads only the store.

These two passes lived in `services/radar.py` for three releases, and only
because that is where they happened to be written. Neither has ever read a
radar candidate: both walk `token_watches` -- the wallet-first watchlist,
which is the product -- and both alert through
`services/wallet_alpha_alerts.py`. When the radar was retired they moved
here intact rather than going with it.

WHY THEY ARE IN ONE MODULE. They are the same shape: take the open watches,
ask one indexed question per token about rows the bot already wrote, and
hand anything worth saying to the alert layer. Neither spends a provider
call, which is the only reason either can run on a clock rather than on
request.

A DETECTOR NOTHING CALLS IS THE FAILURE THIS REPO KEEPS HAVING. `usage.prune`
existed, was tested and was never called; the alert pipeline dispatched and
never delivered. So each detector ships with the pass that runs it, and the
pass is wired into the clock that already turns (`app.py`'s alpha worker).
"""
from __future__ import annotations

from audit.chains import chain_for
from data import engine, universe as U
from data.repo import _now

#: How many readings back the volume check looks, per token.
#:
#: Twelve: `volume_regime` needs four and compares the newest three
#: against the rest, so twelve gives a baseline of nine -- enough that one
#: unusual hour cannot move it much, and small enough that a token's
#: volume from last week is not being called its normal.
VOLUME_HISTORY = 12

#: Tokens examined per pass. A ceiling, not a target: this is one indexed
#: read per token and the pass already has work to do.
VOLUME_PER_PASS = 40

#: How far back a coordination check looks, per watched token.
#:
#: Six hours: a group that bought together this morning is still the
#: thing worth saying, and a window much wider starts finding "groups"
#: that are just a busy day.
COORD_LOOKBACK = 6 * 3600

#: Watched tokens examined per pass. One indexed read each.
COORD_PER_PASS = 40

#: A token with any snapshot this recent is skipped -- from this pass or
#: any other writer (the watch sweep, a token read, the alert horizons).
#: Thirty minutes: fine enough for time-to-peak on a token that runs over
#: hours, and coarse enough that the pass stays a handful of calls.
SNAPSHOT_EVERY = 30 * 60

#: Tokens sampled per pass, at most. GeckoTerminal's batch takes 30 per
#: call per network, so 90 is at most three calls for one chain. The alpha
#: worker turns every ten minutes, so this covers ~540 open watches inside
#: one SNAPSHOT_EVERY -- more than the universe holds today.
SNAPSHOT_PER_PASS = 90

#: What the rows say about themselves (`token_performance_snapshots.source`).
SNAPSHOT_SOURCE = "geckoterminal"


async def coordination_pass(limit: int = COORD_PER_PASS) -> dict:
    """§16C. Wallets that bought a watched token together.

    THE DETECTION EXISTED AND COULD ONLY BE REACHED ONE WAY.
    `audit/coordination.py` finds exactly this and reads scan HOLDERS,
    so it runs only inside a `/scan` somebody asked for -- a watched
    token was never examined for it unless a person typed the contract
    in. `intel/coordination_live` answers the same question from
    `trades`, which the webhook already writes, so this costs one
    indexed read per watched token and no provider call.

    Weaker evidence, and it says so: tracked wallets only, bucketed by
    timestamp rather than slot. The verdict carries that basis rather
    than letting a card imply the stronger reading -- and the read makes
    the basis TRUE: only the tracked-wallet webhook's rows
    (`confluence.LIVE_SOURCE`). `trades` also holds watch-alert buyers of
    any wallet (source 'watch') and the history backfill of any wallet
    somebody investigated, so an unfiltered read assembled groups of
    untracked wallets under "tracked wallets only", and backfilled history
    could fabricate a group -- the rule `services/confluence` keeps.
    """
    out = {"looked": 0, "groups": 0, "sent": 0}
    try:
        from intel import coordination_live as CO
        from services import wallet_alpha_alerts as A
        from services.confluence import LIVE_SOURCE
        from audit.known_services import is_service as _svc
    except Exception as e:                                   # noqa: BLE001
        print("[watch] coordination unavailable", type(e).__name__, str(e)[:90])
        return out
    since = int(_now()) - COORD_LOOKBACK
    for w in (U.watches(status="open", limit=int(limit)) or []):
        chain, token = w.get("chain"), w.get("token")
        if not chain or not token:
            continue
        out["looked"] += 1
        trades = engine.query(
            "SELECT wallet, ts, usd FROM trades "
            "WHERE chain=? AND token=? AND side='buy' AND ts >= ? "
            "AND source=? ORDER BY ts",
            (chain, token, since, LIVE_SOURCE)) or []
        if len(trades) < CO.MIN_GROUP:
            continue
        # Who funded each of them, in ONE read rather than one per
        # wallet -- the N+1 this file keeps being warned about.
        wallets = sorted({r["wallet"] for r in trades})
        funders = {}
        if wallets:
            marks = ",".join("?" for _ in wallets)
            for f in engine.query(
                    f"SELECT dst, src FROM funding_edges "
                    f"WHERE chain=? AND dst IN ({marks}) "
                    f"AND is_exchange=0", (chain, *wallets)) or []:
                funders.setdefault(f["dst"], f["src"])
        found = CO.groups(trades, funders=funders,
                          is_service=lambda a: _svc(chain, a))
        if not found:
            continue
        out["groups"] += len(found)
        try:
            got = await A.coordinated_buy(w, found[0])
            if (got or {}).get("sent"):
                out["sent"] += int(got["sent"])
        except Exception as e:                               # noqa: BLE001
            print("[watch] coordination alert failed", str(token)[:12],
                  type(e).__name__, str(e)[:90])
    return out


async def volume_pass(limit: int = VOLUME_PER_PASS) -> dict:
    """§16E. Check watched tokens for volume that is genuinely holding.

    Reads only. `token_performance_snapshots` is written by the pricing
    passes this bot already runs, so the whole check costs one indexed
    query per watched token and no provider call at all.
    """
    out = {"looked": 0, "surging": 0, "sent": 0, "unknown": 0}
    try:
        from intel import volume_regime as VR
        from services import wallet_alpha_alerts as A
    except Exception as e:                                   # noqa: BLE001
        print("[watch] volume pass unavailable", type(e).__name__, str(e)[:90])
        return out
    # "open", not a single status: `_watch_filter` expands it to
    # `OPEN_WATCH_STATES`, so this follows whatever the store currently
    # calls a live watch instead of pinning one spelling here. Naming
    # DISCOVERED or WATCHING would quietly skip the other.
    rows = U.watches(status="open", limit=int(limit))
    for w in (rows or [])[:int(limit)]:
        chain, token = w.get("chain"), w.get("token")
        if not chain or not token:
            continue
        out["looked"] += 1
        hist = engine.query(
            "SELECT volume24h, ts FROM token_performance_snapshots "
            "WHERE chain=? AND token=? AND volume24h IS NOT NULL "
            "ORDER BY ts DESC LIMIT ?",
            (chain, token, VOLUME_HISTORY)) or []
        # OLDEST FIRST, because `assess` compares the END of the list
        # against the start and a reversed series would read a collapse
        # as a surge. The query is newest-first because that is what the
        # index serves.
        verdict = VR.assess(list(reversed(hist)))
        if verdict.get("state") == VR.UNKNOWN:
            out["unknown"] += 1
            continue
        if verdict.get("state") != VR.SURGING:
            continue
        out["surging"] += 1
        try:
            got = await A.volume_surge(w, verdict)
            if (got or {}).get("sent"):
                out["sent"] += int(got["sent"])
        except Exception as e:                               # noqa: BLE001
            print("[watch] volume alert failed", str(token)[:12],
                  type(e).__name__, str(e)[:90])
    return out


def snapshot_due(limit: int = SNAPSHOT_PER_PASS, now: int | None = None,
                 every: int = SNAPSHOT_EVERY) -> list[dict]:
    """Open watches with no market snapshot in the last `every` seconds.

    Wallet-bought watches first (they are what forward returns are FOR),
    then the stalest. One query: the newest snapshot per watch is a
    correlated MAX over the (chain, token, ts) index, and open watches
    number in the hundreds, not the thousands.
    """
    t = int(now or _now())
    marks = ",".join("?" for _ in U.OPEN_WATCH_STATES)
    rows = engine.query(
        f"SELECT w.chain AS chain, w.token AS token, w.reason AS reason, "
        f"(SELECT MAX(s.ts) FROM token_performance_snapshots s "
        f" WHERE s.chain=w.chain AND s.token=w.token) AS last_ts "
        f"FROM token_watches w WHERE w.status IN ({marks})",
        tuple(U.OPEN_WATCH_STATES)) or []
    due = [r for r in rows if r.get("chain") and r.get("token")
           and t - int(r.get("last_ts") or 0) >= int(every)]
    due.sort(key=lambda r: (0 if r.get("reason") == U.TRACKED_WALLET_BUY
                            else 1, int(r.get("last_ts") or 0)))
    return due[:max(0, int(limit))]


async def snapshot_pass(limit: int = SNAPSHOT_PER_PASS, *, client=None,
                        batch=None, now: int | None = None,
                        measure: bool = True) -> dict:
    """Sample open watches, THEN measure matured buys from the samples.

    The measuring half (`services/forward_returns.forward_pass`) reads only
    what this pass and the other snapshot writers stored, so it spends no
    provider call and belongs on this clock -- right after the sampling it
    depends on. It runs even when nothing was due to sample: a buy matures
    on the calendar, not on whether this pass found work. Its result rides
    in `forward`; a failure there is reported, never raised into the worker.
    """
    out = await _sample(limit, client=client, batch=batch, now=now)
    if measure:
        try:
            import offloop
            from services import forward_returns
            # IN A THREAD (`offloop`): the loop watchdog caught it holding
            # the event loop 3.9 s (2026-10-21). A cursor pass, so one at a
            # time -- a second copy beside it would measure the same buys.
            out["forward"] = await offloop.run(
                "forward_pass", forward_returns.forward_pass, now=now,
                busy={"busy": True, "why": "the last pass is still running"})
        except Exception as e:                               # noqa: BLE001
            out["forward"] = {"error": type(e).__name__}
    return out


async def _sample(limit: int = SNAPSHOT_PER_PASS, *, client=None,
                  batch=None, now: int | None = None) -> dict:
    """Sample open watches' market cap, liquidity and volume over time.

    THE GAP. A token auto-watched because a tracked wallet bought it
    (`TRACKED_WALLET_BUY`) got one market reading -- at the buy -- and
    then only what a passing trade or the expiry check happened to read,
    neither of which is stored as a series. So forward returns, MFE/MAE
    and time-to-peak for a wallet's buys could never be computed: there
    was no "after" to measure. The chat watch sweep in `app.py` samples
    `/watch`ed tokens; nothing sampled the universe's.

    BOUNDED AND BATCHED. GeckoTerminal's `tokens/multi` (`audit.market.
    gecko_batch`) is a real batch -- one entry per token, 30 per call --
    unlike DexScreener's multi-address call, which caps the WHOLE response
    at 30 pairs and drops tokens (`market-data.md`). At most `limit`
    tokens a pass, never one sampled in the last SNAPSHOT_EVERY.

    A token the batch did not answer gets NO row: a failed read is not a
    reading, and a row of NULLs would read as "measured, nothing there".
    Every row goes through `repo.snapshot_token` with `repo.cap_of`, so it
    says whether its cap is a market cap or an FDV.

    `batch` and `client` are injectable so this runs without a socket.
    """
    out = {"due": 0, "asked": 0, "stored": 0, "unanswered": 0, "error": None}
    due = snapshot_due(limit, now=now)
    out["due"] = len(due)
    if not due:
        return out
    await _fetch_store(due, out, client=client, batch=batch)
    return out


async def _fetch_store(due: list, out: dict, *, client=None,
                       batch=None) -> None:
    """Ask GeckoTerminal's batch for `due` ([{chain, token}]) and store one
    snapshot per token that answered. Shared by the watch sampler and the
    entry sampler, so both store exactly one shape (`repo.cap_of`) and a
    failed read is never a row. `out` counts asked / stored / unanswered /
    calls / error."""
    from data import repo
    if batch is None:
        from audit.market import gecko_batch as batch
    if batch is None:
        from audit.market import gecko_batch as batch
    own = None
    if client is None:
        import httpx
        own = client = httpx.AsyncClient()
    for k in ("asked", "stored", "unanswered", "calls"):
        out.setdefault(k, 0)
    # One batch per CHAIN: chain is part of identity, and one EVM address
    # can be two tokens on two chains -- keyed by address alone, the second
    # would be stored with the first one's market.
    by_chain: dict = {}
    for r in due:
        by_chain.setdefault(r["chain"], []).append(r["token"])
    got: dict = {}
    try:
        for ch, toks in by_chain.items():
            out["asked"] += len(toks)
            out["calls"] += -(-len(toks) // GECKO_BATCH)
            try:
                rows = await batch(client, toks, {t: ch for t in toks}) or {}
            except Exception as e:                           # noqa: BLE001
                out["error"] = type(e).__name__
                continue
            for t, m in rows.items():
                got[(ch, t)] = m
    finally:
        if own is not None:
            await own.aclose()
    for r in due:
        m = got.get((r["chain"], r["token"]))
        if not m:
            out["unanswered"] += 1
            continue
        cap, measure = repo.cap_of(m)
        if cap is None and m.get("priceUsd") is None \
                and m.get("liquidityUsd") is None:
            out["unanswered"] += 1
            continue
        repo.snapshot_token(r["chain"], r["token"],
                            price_usd=m.get("priceUsd"), mcap_usd=cap,
                            measure=measure,
                            liquidity_usd=m.get("liquidityUsd"),
                            volume24h=m.get("volume24h"),
                            source=m.get("source") or SNAPSHOT_SOURCE)
        out["stored"] += 1


# ---------------------------------------------------- tracked-entry sampling --
#
# THE GAP THIS CLOSES. Snapshots were taken only for open `token_watches`,
# and a watch opens only for a `wallet_universe` wallet -- so a wallet on a
# group's personal list (`/add`, the dashboard Track modal: the HeeHaw
# buyer) had its tokens NEVER sampled, and its 12x could not be seen, let
# alone announced. Every open tracked entry (`data.entry_outcomes`) is
# sampled here instead, whatever list the wallet came from.
#
# PROVIDER BUDGET (also on /health, `state.tracked_outcomes.budget`):
# GeckoTerminal `tokens/multi` only -- a real batch of 30 per call, never a
# per-token DexScreener call (DexScreener's multi-address call caps the
# whole response at 30 pairs, `market-data.md`). At most
# ENTRY_SAMPLE_PER_PASS tokens a pass = 2 calls; the follow-up worker turns
# about once a minute, so the hard ceiling is ~2 calls/min (~2,900/day),
# well inside GeckoTerminal's free ~30/min. Typical spend is far lower: a
# token is asked once per cadence (5 min while any entry in it is under
# 72h old, 30 min after) and NOT AT ALL when any writer stored a snapshot
# inside that cadence -- the watch sampler, a token read, an alert horizon.

#: GeckoTerminal's `tokens/multi` batch size (`audit.market.GECKO_MULTI_MAX`).
GECKO_BATCH = 30

#: How often a token with a young entry is sampled, and how young is young.
#: Five minutes: a memecoin can 3x inside an hour, and a rung only counts
#: when a sample SAW it -- at 30 minutes a spike that came and went between
#: samples was simply never reached.
ENTRY_YOUNG_EVERY = 5 * 60
ENTRY_YOUNG_FOR = 72 * 3600

#: The cadence after that: the run is either over or slow enough for this.
ENTRY_OLD_EVERY = 30 * 60

#: Tokens sampled per pass, at most: two GeckoTerminal calls.
ENTRY_SAMPLE_PER_PASS = 60

#: When each token was last ASKED, answered or not. A token the batch does
#: not answer (rugged, delisted) writes no row, so without this it would be
#: due again on every pass and spend a slot a minute for ever.
_entry_asked: dict = {}


def entry_snapshot_due(rows: list, *, now: int | None = None,
                       limit: int = ENTRY_SAMPLE_PER_PASS) -> list[dict]:
    """The tokens of followed entries (`data.entry_outcomes.followed`) that
    are due a market sample: young-entry tokens every ENTRY_YOUNG_EVERY,
    the rest every ENTRY_OLD_EVERY, measured from the newest stored
    snapshot by ANY writer or from when this pass last asked, whichever is
    later. Young first, then the stalest. One batched read
    (`repo.latest_snapshots`)."""
    from data import repo
    t = int(now or _now())
    toks: dict = {}
    for r in rows or []:
        key = (chain_for(r.get("token"), r.get("chain")), r.get("token"))
        if not key[1]:
            continue
        young = int(r.get("entry_ts") or 0) >= t - ENTRY_YOUNG_FOR
        toks[key] = toks.get(key, False) or young
    if not toks:
        return []
    last = repo.latest_snapshots(list(toks)) or {}
    due = []
    for (ch, tok), young in toks.items():
        seen = max(int((last.get((ch, tok)) or {}).get("ts") or 0),
                   int(_entry_asked.get((ch, tok)) or 0))
        every = ENTRY_YOUNG_EVERY if young else ENTRY_OLD_EVERY
        if t - seen >= every:
            due.append({"chain": ch, "token": tok, "young": young,
                        "last_ts": seen})
    due.sort(key=lambda r: (0 if r["young"] else 1, r["last_ts"]))
    return due[:max(0, int(limit))]


async def entry_snapshot_pass(rows: list, *, client=None, batch=None,
                              now: int | None = None,
                              limit: int = ENTRY_SAMPLE_PER_PASS) -> dict:
    """Sample the tokens of followed tracked entries (see the block above
    for the gap and the budget). Stores snapshots only; what they mean for
    each entry is `services/tracked_outcomes.sample_pass`'s job."""
    out = {"due": 0, "asked": 0, "stored": 0, "unanswered": 0, "calls": 0,
           "error": None}
    t = int(now or _now())
    due = entry_snapshot_due(rows, now=t, limit=limit)
    out["due"] = len(due)
    if not due:
        return out
    for r in due:
        _entry_asked[(r["chain"], r["token"])] = t
    if len(_entry_asked) > 5000:
        # Bounded: drop what is no longer due-able anyway.
        for k, v in list(_entry_asked.items()):
            if t - int(v) > ENTRY_OLD_EVERY:
                _entry_asked.pop(k, None)
    await _fetch_store(due, out, client=client, batch=batch)
    return out

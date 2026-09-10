"""The loop: poll the chains, judge what is new, send what qualifies.

Runs once a minute, and does nothing at all unless some chat has turned
deployment intelligence on -- §21 ships it OFF, and a feed that polls five
chains for nobody is five wasted calls a minute forever.

The two halves stay separate for the reason §2 gives. Detection is wide and
cheap and runs once per chain regardless of how many chats are listening;
enrichment is narrow and expensive and is capped per pass. One assessment is
then measured against each interested chat's own floors, so ten chats do not
cost ten enrichments of the same deployment.

WHAT THIS COSTS, per pass, measured 2026-09-10:
    detection   7 calls (3 pages for Solana, 1 for each other chain)
    enrichment  2-5 calls per candidate, capped at MAX_ENRICH_PER_POLL
So a quiet minute is 7 calls and a busy one is about 60, against
GeckoTerminal's ~30/min ceiling for the detection half only -- which the
7 fits inside with room for the market reads the rest of the bot makes.
"""
from __future__ import annotations

import asyncio
import time

from audit import chains
from data import deploy_store
from intel import deploy_priority
from services import deploy_feed, deploy_mints, deploy_intel, deploy_settings

POLL_SECONDS = 60

# What the worker did last pass, for /health. A feed nobody can see the state
# of is a feed that fails silently -- which is exactly how the enrichment
# budget hid 508 skipped buyers until it was instrumented.
STATE: dict = {"last_pass_ts": None, "detected": 0, "stored": 0,
               "enriched": 0, "alerted": 0, "excluded": {}, "errors": {},
               "calls": 0, "chats": 0}


# Which chains the COLLECTOR watches, independent of anyone's settings.
#
# §7 and §8: collection is always-on and cheap; alerting is user-controlled.
# Before this, `pass_once` returned immediately when no chat had /deployintel
# enabled, and only polled chains an enabled chat had asked for -- so the
# permanent deployment record had a hole for every hour nobody was listening,
# and §41 Case H ("deployment occurs while /deployintel is OFF -- raw
# deployment may still be collected") could not pass by construction.
#
# The record is what every later first-ever and dormancy verdict is built
# from, and it cannot be assembled retroactively. So the collector runs on its
# own list and the chats decide only who hears about it.
COLLECT_CHAINS = ("solana", "ethereum", "base", "bnb", "robinhood")


# What the collector will still enrich when NOBODY is listening. Small,
# because nothing will be sent -- but not zero, because a deployer resolved
# today is what makes tomorrow's first-ever verdict true rather than
# merely observed.
IDLE_ENRICH_PER_POLL = 3

# How long a queued candidate stays worth enriching. Longer than the
# feed's own FRESH_SECONDS because a row that waited three passes for the
# budget has not become uninteresting -- it has become slower to reach,
# which is what the queue exists to make survivable.
STALE_AFTER = 2 * 3600


async def collect(client, *, now=None) -> dict:
    """Stage A: what was deployed. Runs whether or not anybody is listening.

    Two feeds, merged onto one row per (chain, token) by
    `deploy_store.record_deployment`:

        rpc_first_mint   chain-wide token creation, needs no pool (§1)
        gt_new_pools     new pools, which catch what the mint scan cannot

    Each row is scored for priority from local data only, so the enrichment
    budget can buy the best candidates rather than the first to arrive.
    """
    now = int(now or time.time())
    out = {"detected": 0, "stored": 0, "calls": 0, "errors": {},
           "by_source": {}, "chains": 0}

    events: list[dict] = []
    for key in COLLECT_CHAINS:
        ch = chains.get(key)
        if not ch:
            continue
        out["chains"] += 1

        # The creation scan first: it sees a launch before a pool exists, so
        # when both feeds have the token this is the one that set its time.
        if deploy_mints.supported(ch):
            res = await deploy_mints.poll(client, ch)
            out["calls"] += res.get("calls") or 0
            if res.get("error"):
                out["errors"][f"{key}:mints"] = res["error"]
            got = res.get("events") or []
            events.extend(got)
            for e in got:
                src = e.get("source") or "unknown"
                out["by_source"][src] = out["by_source"].get(src, 0) + 1

        if ch.can(chains.DEPLOY_FEED):
            await asyncio.sleep(deploy_feed.PAGE_PAUSE)
            res = await deploy_feed.poll(client, ch)
            out["calls"] += res.get("calls") or 0
            if res.get("error"):
                out["errors"][f"{key}:pools"] = res["error"]
            got = res.get("events") or []
            events.extend(got)
            for e in got:
                src = e.get("source") or "unknown"
                out["by_source"][src] = out["by_source"].get(src, 0) + 1

    out["detected"] = len(events)

    for ev in events:
        # The mint feed knows the transaction that created the supply, so the
        # sender is one call away rather than three -- but even that is not
        # spent here. Priority is scored from what is already local, and the
        # deployer it looks up is whichever earlier pass resolved.
        known = deploy_store.deployer_of(ev["chain"], ev["token"])
        stats = deploy_intel.priority_stats(ev, known)
        pri = deploy_priority.score(stats)
        if deploy_store.record_deployment(
                ev, None, stage=1, priority=pri.score,
                priority_why=pri.as_dict()):
            out["stored"] += 1
    return out


async def pass_once(client, *, send=None, now: int | None = None,
                    helius=None) -> dict:
    """One full cycle: collect, then enrich the best of what is waiting.

    The two halves are deliberately independent. Collection runs on every
    pass; enrichment spends a bounded budget on the highest-priority rows in
    the queue, whether they arrived this minute or three passes ago (§23).
    """
    now = int(now or time.time())
    out = {"detected": 0, "stored": 0, "enriched": 0, "alerted": 0,
           "excluded": {}, "errors": {}, "calls": 0, "chats": 0,
           "queued": 0, "failed": 0, "by_source": {}}

    # --- Stage A: always-on -------------------------------------------
    got = await collect(client, now=now)
    for k in ("detected", "stored", "calls"):
        out[k] += got.get(k) or 0
    out["errors"].update(got.get("errors") or {})
    out["by_source"] = got.get("by_source") or {}

    chats = deploy_settings.enabled_chats()
    out["chats"] = len(chats)

    # --- Stage B: bounded, prioritised, resumable ----------------------
    # The widest settings any listening chat has, used for the ONE assessment
    # per deployment. Filters are unioned permissively -- a filter is applied
    # per chat afterwards, and excluding here on the strictest chat's behalf
    # would hide a deployment from a chat that wanted it.
    #
    # With nobody listening it is still worth enriching a little: the record
    # is the product, and a deployer resolved today is what makes tomorrow's
    # first-ever verdict true. Bounded far lower, because nothing will be sent.
    widest = _widest(chats) if chats else deploy_settings.defaults()
    budget = (deploy_intel.MAX_ENRICH_PER_POLL if chats
              else IDLE_ENRICH_PER_POLL)

    claimed = deploy_store.claim_for_enrichment(limit=budget)
    out["queued"] = len(claimed)

    for row in claimed:
        # `tradeable` and `fresh` are DERIVED, not stored -- the feed computed
        # them at poll time from fields that never reach the table. Rebuilding
        # the event from the row without them made every claimed candidate
        # look untradeable, so a $3.1M pool was dismissed as having no
        # liquidity. Recomputed here from the same thresholds the feed uses,
        # rather than adding two columns that would then have to be kept true.
        ts = row.get("deployed_at") or row.get("detected_at")
        age = (now - int(ts)) if ts else None
        ev = {"chain": row["chain"], "token": row["token"],
              "pool": row.get("pool"), "symbol": row.get("symbol"),
              "name": row.get("name"), "source": row.get("source"),
              "kind": row.get("kind"), "liq_usd": row.get("liq_usd"),
              "fdv_usd": row.get("fdv_usd"),
              "deploy_tx": row.get("deploy_tx"),
              "deployed_at": row.get("deployed_at"),
              "detected_at": row.get("detected_at"),
              "age_seconds": age,
              "tradeable": (row.get("liq_usd") or 0) >= deploy_feed.MIN_LIQ_USD,
              # A queued row is by definition not brand new -- it waited for
              # the budget. Freshness is judged against the ALERT window in
              # `deploy_intel`, so what matters here is only that a row which
              # waited is not thrown away for having waited.
              "fresh": age is None or age <= STALE_AFTER}
        try:
            a = await deploy_intel.assess(client, ev, widest, now=now,
                                          helius=helius)
        except Exception as e:                       # noqa: BLE001
            # §36: a provider failing is not "no deployment". The row keeps
            # its raw facts and its attempt count, and comes back later.
            deploy_store.mark(row["id"], deploy_store.FAILED,
                              error=f"{type(e).__name__}: {str(e)[:120]}")
            out["failed"] += 1
            continue

        out["calls"] += a.get("calls") or 0
        if a.get("stage", 1) >= 3:
            out["enriched"] += 1
        code = (a.get("excluded") or (None,))[0]
        if code:
            out["excluded"][code] = out["excluded"].get(code, 0) + 1

        dep_id = deploy_store.record_deployment(
            ev, a.get("resolution"), excluded=a.get("excluded"),
            stage=a.get("stage", 1)) or row["id"]
        if a.get("excluded"):
            deploy_store.mark(dep_id, deploy_store.FILTERED, error=code)
            continue
        deploy_store.mark(dep_id, deploy_store.ENRICHED)

        sent_any = False
        for c in chats:
            ok, _why = deploy_intel.qualifies(a, c["settings"])
            if not ok:
                continue
            if ev["chain"] not in c["settings"]["chains"]:
                continue
            trigger = a["trigger"]
            # §34: the same finding arriving twice is not two findings.
            if deploy_store.already_alerted(dep_id, c["chat_id"], trigger):
                continue
            if send:
                await _send_one(send, c["chat_id"], a, dep_id, trigger)
            out["alerted"] += 1
            sent_any = True
        if sent_any:
            deploy_store.mark(dep_id, deploy_store.ALERTED)

    STATE.update(out)
    STATE["last_pass_ts"] = now
    return out


def _widest(chats: list[dict]) -> dict:
    """One settings dict permissive enough to assess for every listening chat.

    Thresholds take the LOWEST any chat set, so a deployment is never
    discarded before the chat with the lowest floor gets to see it. Filters
    take the loosest for the same reason -- the per-chat check afterwards is
    what actually enforces each room's choices.
    """
    base = deploy_settings.defaults()
    base["triggers"] = {k: any(c["settings"]["triggers"].get(k)
                               for c in chats) for k in deploy_settings.TRIGGERS}
    base["filters"] = {k: all(c["settings"]["filters"].get(k)
                              for c in chats) for k in deploy_settings.FILTERS}
    th = {}
    for k in deploy_settings.THRESHOLDS:
        vals = [float(c["settings"]["thresholds"].get(k) or 0) for c in chats]
        th[k] = min(vals) if vals else base["thresholds"][k]
    base["thresholds"] = th
    return base


async def _send_one(send, chat_id, a: dict, dep_id: int, trigger: str) -> None:
    """Render, send, and freeze what the scorer knew (§33)."""
    from audit import render
    ev, res = a.get("event") or {}, a.get("resolution") or {}
    fund, sc = a.get("funding") or {}, a.get("score") or {}
    hist = a.get("history") or {}
    text = render.deploy_alert(a)
    kb = render.deploy_keyboard(a)
    mid = None
    try:
        mid = await send(chat_id, text, kb)
    except Exception as e:                                   # noqa: BLE001
        # A send that fails must not lose the record of what we concluded.
        print("[deployintel send]", type(e).__name__, str(e)[:100])
    deploy_store.record_alert(
        dep_id, chain=ev.get("chain"), token=ev.get("token"), chat_id=chat_id,
        trigger=trigger, score=sc.get("value"), band=sc.get("band"),
        deployer=res.get("deployer"), deployer_worth=a.get("worth"),
        funder=fund.get("funder"), funder_worth=fund.get("funder_worth"),
        funding_usd=fund.get("usd"), funding_gap_s=fund.get("gap_seconds"),
        dormancy_days=hist.get("gap_days"),
        dormancy_conf=hist.get("confidence"),
        prior_deploys=hist.get("prior_deploys"),
        evidence={"why": sc.get("why"), "axes": sc.get("axes"),
                  "missing": sc.get("missing"),
                  "classification": hist.get("classification"),
                  "deployer_quality": res.get("quality"),
                  "deployer_via": res.get("via"),
                  "source": ev.get("source")},
        quality=res.get("quality"), message_id=mid)


async def worker(client_factory, send) -> None:
    """The once-a-minute loop. Never dies on one bad pass."""
    await asyncio.sleep(20)              # let the store migrate first
    while True:
        try:
            if deploy_settings.enabled_chats():
                async with client_factory() as client:
                    await pass_once(client, send=send)
        except Exception as e:                               # noqa: BLE001
            print("[deployintel worker]", type(e).__name__, str(e)[:120])
        await asyncio.sleep(POLL_SECONDS)


def health() -> dict:
    """What the last pass did, for /health."""
    return dict(STATE)

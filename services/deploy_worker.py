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
from services import deploy_feed, deploy_intel, deploy_settings

POLL_SECONDS = 60

# What the worker did last pass, for /health. A feed nobody can see the state
# of is a feed that fails silently -- which is exactly how the enrichment
# budget hid 508 skipped buyers until it was instrumented.
STATE: dict = {"last_pass_ts": None, "detected": 0, "stored": 0,
               "enriched": 0, "alerted": 0, "excluded": {}, "errors": {},
               "calls": 0, "chats": 0}


async def pass_once(client, *, send=None, now: int | None = None,
                    helius=None) -> dict:
    """One poll of every chain any chat is watching.

    `send` is an async callable (chat_id, text, keyboard) so the loop can be
    driven by a test without a Telegram token. Returns what it did.
    """
    now = int(now or time.time())
    out = {"detected": 0, "stored": 0, "enriched": 0, "alerted": 0,
           "excluded": {}, "errors": {}, "calls": 0, "chats": 0}

    chats = deploy_settings.enabled_chats()
    out["chats"] = len(chats)
    if not chats:
        return out                       # nobody is listening; spend nothing

    # The union of what anyone wants, so a chain is polled once however many
    # chats asked for it.
    wanted: set[str] = set()
    for c in chats:
        wanted.update(c["settings"]["chains"])

    events: list[dict] = []
    for key in sorted(wanted):
        ch = chains.get(key)
        if not ch or not ch.can(chains.DEPLOY_FEED):
            continue
        if events:
            await asyncio.sleep(deploy_feed.PAGE_PAUSE)
        res = await deploy_feed.poll(client, ch)
        out["calls"] += res.get("calls") or 0
        if res.get("error"):
            out["errors"][key] = res["error"]
        events.extend(res.get("events") or [])
    out["detected"] = len(events)

    # Drop what is already on record, per chain, in one query each.
    fresh: list[dict] = []
    by_chain: dict[str, list[dict]] = {}
    for e in events:
        by_chain.setdefault(e["chain"], []).append(e)
    for rows in by_chain.values():
        fresh.extend(deploy_feed.unseen(rows))

    # The widest settings any listening chat has, used for the ONE assessment
    # per deployment. Filters are unioned permissively -- a filter is applied
    # per chat afterwards, and excluding here on the strictest chat's behalf
    # would hide a deployment from a chat that wanted it.
    widest = _widest(chats)

    # The budget buys the BEST candidates, not the first ones to arrive.
    #
    # Measured on a live pass: 111 deployments detected, 12 enrichable. In
    # feed order that is an arbitrary 11% sample, and the arbitrariness is the
    # problem -- a $200k launch and a $1.1k one are equally likely to get the
    # call. Deepest pool first is the cheapest available proxy for "worth
    # looking at", and it costs nothing because liquidity is already on the
    # row from the detection call.
    fresh.sort(key=lambda e: -(e.get("liq_usd") or 0.0))

    enriched = 0
    for ev in fresh:
        if enriched >= deploy_intel.MAX_ENRICH_PER_POLL:
            # Stored, not judged. §6 wants the record even when the budget
            # for judging it is gone -- a deployment we never enriched is
            # still "this wallet deployed on this date", which is what every
            # later first-ever and dormancy verdict is built from.
            deploy_store.record_deployment(ev, None, stage=1)
            out["stored"] += 1
            continue

        a = await deploy_intel.assess(client, ev, widest, now=now,
                                      helius=helius)
        out["calls"] += a.get("calls") or 0
        if a.get("stage", 1) >= 3:
            enriched += 1
        code = (a.get("excluded") or (None,))[0]
        if code:
            out["excluded"][code] = out["excluded"].get(code, 0) + 1

        dep_id = deploy_store.record_deployment(
            ev, a.get("resolution"), excluded=a.get("excluded"),
            stage=a.get("stage", 1))
        out["stored"] += 1
        if not dep_id or a.get("excluded"):
            continue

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

    out["enriched"] = enriched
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

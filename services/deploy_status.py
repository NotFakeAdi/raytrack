"""Is RayTrack actually catching launches right now? (§10-§14)

The question `/deployerstatus` exists for is not "did anything alert" -- it is
"is the surveillance feed alive". Those come apart constantly and the existing
`/health` conflates them: a collector catching four hundred launches an hour
and alerting on none looks identical to a collector that has stopped, because
the number an operator reaches for is the alert count.

So §12 is the shape of this whole module. Four numbers, never one:

    DETECTED    a feed saw it
    STORED      it reached the table
    ENRICHED    the expensive half ran on it
    ALERTED     somebody was told

and §13's two lags, which separate the two failure modes:

    detection lag    how old the newest thing we SAW is.
                     Large means the FEED is broken.
    enrichment lag   how long the oldest thing waiting has waited.
                     Large means the feed is fine and the budget is behind.

An operator reading "detection lag 8s, enrichment lag 4m" knows immediately
that nothing is wrong with collection. Reading "no alerts" tells them nothing
at all, which is what they had before.

Nothing here calls a provider. Every number is a read of something already
recorded -- a status command that probes its own dependencies is its own
outage, which is the reason `/health`'s provider section is counted from calls
already made rather than by testing them.
"""
from __future__ import annotations

import time

from audit import chains
from data import deploy_store
from data.repo import safe
from intel import launchpads

# How far back the counts look. An hour is short enough that a feed which
# stopped twenty minutes ago shows it, and long enough that a quiet minute
# does not read as a failure.
WINDOW = 3600

# Feed state, in words a phone can show. `LIVE` is deliberately not the
# default: a chain nothing has been recorded for is UNKNOWN, not healthy.
LIVE = "LIVE"
SLOW = "SLOW"
STALLED = "STALLED"
UNSUPPORTED = "UNSUPPORTED"
UNKNOWN = "UNKNOWN"

# When a feed stops looking live. Solana produces a pool every few seconds, an
# EVM creation feed far fewer, so this is generous -- it is answering "has
# collection stopped", not "is it fast".
SLOW_AFTER = 300
STALLED_AFTER = 1800


def _feed_state(lag: int | None, supported: bool) -> str:
    if not supported:
        return UNSUPPORTED
    if lag is None:
        return UNKNOWN
    if lag <= SLOW_AFTER:
        return LIVE
    return SLOW if lag <= STALLED_AFTER else STALLED


def _dot(state: str) -> str:
    return {LIVE: "🟢", SLOW: "🟡", STALLED: "🔴",
            UNSUPPORTED: "⚪", UNKNOWN: "⚪"}.get(state, "⚪")


def _protocols(surv: dict) -> dict:
    """Per launchpad, what the detector recorded.

    `snapshot`'s section, shared with the dashboard's Launchpads tab so
    the two can never describe the same platform differently.
    """
    out = {"protocols": [], "unmatched_labels": {}, "labels_read": 0}
    seen_p = surv.get("protocols") or {}
    labels = surv.get("label_counts") or {}
    labels_read = sum(labels.values())
    out["labels_read"] = labels_read
    out["unmatched_labels"] = {k: v for k, v in labels.items()
                               if not launchpads.recognises(k)}
    # Is the feed that would have seen these platforms answering at all? A
    # Solana pool feed that recorded nothing for half an hour is an outage,
    # and every launchpad on it reading NOT_DETECTED would present that
    # outage as a quiet market -- the thing Part 28 says must never happen.
    feed_lag: dict = {}
    for ch, row in (surv.get("chains") or {}).items():
        feed_lag[ch] = row.get("detection_lag")
    for p in launchpads.ALL:
        got = seen_p.get(p["key"]) or {}
        n = got.get("detected") or 0
        chain_key = p.get("chain") or "solana"
        lag = feed_lag.get(chain_key)
        # Stale feed: down for every platform on it. No detection at all in
        # the window: down for a platform we would otherwise call a checked
        # silence (NOT_DETECTED) -- a platform named only by a provider label
        # already reads UNVERIFIED there, which says the same thing.
        feed_down = (not n and p["protocol_type"] != launchpads.AGGREGATOR
                     and ((lag is not None and lag > STALLED_AFTER)
                          or (lag is None and bool(p["programs"]))))
        # §4. The distinction that matters, and the one this got wrong: a
        # protocol whose program we KNOW, checked, and saw nothing from is
        # NOT_DETECTED -- a fact about the platform. A protocol whose program
        # was never confirmed is UNVERIFIED -- a fact about US. Reporting
        # both as "not detected" told an operator that a gap in our coverage
        # was a quiet hour on the launchpad.
        if p["protocol_type"] == launchpads.AGGREGATOR:
            state = launchpads.UNSUPPORTED
            why = "routes rather than creates; never an origin"
        elif feed_down:
            state = launchpads.ERROR
            why = (("the %s feed recorded nothing in this window" % chain_key)
                   if lag is None else
                   ("the %s feed's newest detection is %d minutes old"
                    % (chain_key, lag // 60)))
            why += " — silence here proves nothing about the platform"
        elif n:
            best = max((got.get("by_confidence") or {}),
                       key=lambda k: launchpads.CONFIDENCE_RANK.get(k, 0),
                       default=None)
            state = (launchpads.VERIFIED if best == launchpads.CONF_VERIFIED
                     else launchpads.PROVIDER_CONFIRMED
                     if best == launchpads.CONF_PROVIDER
                     else launchpads.PARTIAL)
            why = f"attributed by {best}" if best else "attributed"
        elif p["programs"]:
            state = launchpads.NOT_DETECTED
            why = (f"program known and checked ({p['samples']} launches "
                   f"confirmed it); nothing launched in this window")
        elif (p["attribution_capability"] == launchpads.PROVIDER
              and p["aliases"] and labels_read):
            # §A2's distinction, for a platform identified by a provider label
            # rather than a program. The label IS read -- for every claimed
            # Solana candidate -- so a quiet window here is a fact about the
            # platform, not a gap in what we can see.
            state = launchpads.NOT_DETECTED
            why = ("identified by a provider label, which is read for every "
                   "claimed Solana launch; none carried it this window")
        else:
            # §A2: UNVERIFIED is a fact about US. For a platform named only by
            # a provider label, that means no label was read this window --
            # the reader ran on nothing, so silence proves nothing.
            state = launchpads.UNVERIFIED
            why = (("identified only by a provider label, and no label was "
                    "read in this window — a gap in what we can prove, not a "
                    "statement about the platform")
                   if p["attribution_capability"] == launchpads.PROVIDER else
                   "no creation program confirmed here — a gap in what we "
                   "can prove, not a statement about the platform")
        out["protocols"].append({
            "key": p["key"], "name": p["display_name"],
            "type": p["protocol_type"], "state": state,
            "dot": {launchpads.VERIFIED: "🟢",
                    launchpads.PROVIDER_CONFIRMED: "🟢",
                    launchpads.PARTIAL: "🟡",
                    launchpads.NOT_DETECTED: "🟡",
                    launchpads.UNVERIFIED: "⚪",
                    launchpads.ERROR: "🔴",
                    launchpads.UNSUPPORTED: "⚪"}.get(state, "⚪"),
            "detected": n, "alerts": got.get("alerted") or 0,
            # §B: how sure, per platform -- the best tier seen this window.
            "confidence": (max((got.get("by_confidence") or {}),
                               key=lambda k: launchpads.CONFIDENCE_RANK.get(k, 0),
                               default=None) if n else None),
            "issues_through": p.get("issues_through"),
            # Per-tier counts, so a view can say how many launches are
            # PROVEN to be this platform (program or provider label) against
            # how many only traded on its venue. The best tier alone hid that
            # 105 "Pump.fun" launches could all be venue-only.
            "by_confidence": dict(got.get("by_confidence") or {}),
            "last_seen_age": got.get("last_seen_age"),
            "attribution": p["attribution_capability"],
            "samples": p.get("samples") or 0, "why": why,
        })
    return out


@safe({})
def launchpads_view(window: int = WINDOW, now: int | None = None) -> dict:
    """The Launchpads tab: the per-platform half of `snapshot` and no more.

    The full snapshot also reads the queue and the provider usage, which
    the tab does not show and should not pay for on every open. Stored
    rows only, like everything here: no provider is called.
    """
    now = int(now or time.time())
    surv = deploy_store.surveillance(since=now - int(window), now=now) or {}
    return {"now": now, "window": int(window), **_protocols(surv)}


@safe({})
def snapshot(window: int = WINDOW, now: int | None = None) -> dict:
    """Everything `/deployerstatus` shows, from stored rows only."""
    now = int(now or time.time())
    since = now - int(window)
    surv = deploy_store.surveillance(since=since, now=now) or {}
    out = {"now": now, "window": window,
           "chains": [], "protocols": [], "providers": {}, "queue": {},
           "totals": surv.get("totals") or {}, "sources": surv.get("sources") or {},
           # Labels a provider gave that no registry entry recognised --
           # filled in below from `launchpads.recognises`, never from the
           # table's protocol column.
           "unmatched_labels": {}, "labels_read": 0}

    # The newest detection, named: "detection lag 4s" says the feed is alive;
    # "$SYM on Solana" says what it saw.
    newest = deploy_store.latest_detected() or {}
    if newest.get("detected_at"):
        ch_ = chains.get(newest.get("chain"))
        out["newest"] = {"symbol": newest.get("symbol"),
                         "token": newest.get("token"),
                         "chain": getattr(ch_, "name", newest.get("chain")),
                         "age": max(0, now - int(newest["detected_at"]))}

    # --- per chain ------------------------------------------------------
    from services import deploy_mints
    per_chain = surv.get("chains") or {}
    waiting_by_chain = deploy_store.queue_by_chain(now=now) or {}
    for c in chains.ALL:
        seen = per_chain.get(c.key) or {}
        cov = (deploy_mints.COVERAGE or {}).get(c.key) or {}
        pools = c.can(chains.DEPLOY_FEED)
        creations = cov.get("creation") == "full"
        lag = seen.get("detection_lag")
        state = _feed_state(lag, pools or creations)
        out["chains"].append({
            "key": c.key, "name": c.name, "state": state, "dot": _dot(state),
            "pool_feed": pools, "creation_feed": creations,
            "creation_note": cov.get("note"),
            # §12: four numbers, never one.
            "detected": seen.get("detected") or 0,
            "resolved": seen.get("resolved") or 0,
            "enriched": seen.get("enriched") or 0,
            "alerted": seen.get("alerted") or 0,
            "attributed": seen.get("attributed") or 0,
            "detection_lag": lag,
            "per_min": round((seen.get("detected") or 0) / max(1, window / 60), 1),
            # Part 27: enrichment per chain, and the queue it leaves behind.
            "enriched_per_min": round((seen.get("enriched") or 0)
                                      / max(1, window / 60), 1),
            "waiting": (waiting_by_chain.get(c.key) or {}).get("waiting", 0),
            "enrichment_lag": (waiting_by_chain.get(c.key) or {}).get("oldest_age"),
        })

    # --- per protocol ---------------------------------------------------
    #
    # §14: the state comes from what the DETECTOR recorded, not from the
    # registry. A protocol in the registry that nothing has attributed reports
    # NOT DETECTED, however green its checkbox looks.
    out.update(_protocols(surv))

    # --- the queue, and the two lags ------------------------------------
    from services import deploy_worker
    st = deploy_worker.health() or {}
    # Right after a restart the worker has not run a pass, so its in-process
    # queue view is empty and the card read "— waiting · enrichment lag
    # never" while 2,491 rows waited (seen on production after the .124
    # deploy). The store knows; ask it, as /health already does.
    q = st.get("queue") or deploy_store.queue_health() or {}
    out["queue"] = {
        "waiting": q.get("waiting"),
        "oldest_wait": q.get("oldest_waiting_age"),
        "arrivals_per_min": st.get("arrivals_per_pass"),
        "enriched_per_min": st.get("throughput_per_pass"),
        "last_pass_age": ((now - int(st["last_pass_ts"]))
                          if st.get("last_pass_ts") else None),
    }
    a, e = out["queue"]["arrivals_per_min"], out["queue"]["enriched_per_min"]
    out["queue"]["net_per_min"] = (round(e - a, 1)
                                   if a is not None and e is not None else None)
    # §13. The two numbers that separate "the feed is broken" from "the feed
    # is fine and the expensive half is behind".
    out["detection_lag"] = (out["totals"] or {}).get("detection_lag")
    out["enrichment_lag"] = q.get("oldest_waiting_age")

    # --- providers, counted from calls already made ---------------------
    try:
        from audit import market
        from data import usage
        srcs = (usage.summary(hours=1) or {}).get("sources") or {}
        for name in ("geckoterminal", "jupiter", "rpc", "helius", "blockscout",
                     "dexscreener"):
            u = srcs.get(name)
            if not u:
                out["providers"][name] = {"state": UNKNOWN, "dot": "⚪",
                                          "why": "no call in the last hour"}
                continue
            calls, fails = u.get("calls") or 0, u.get("failures") or 0
            limited = u.get("rate_limited") or 0
            bad = fails / calls if calls else 0
            state = (STALLED if bad > 0.5 else SLOW if limited or bad > 0.1
                     else LIVE)
            out["providers"][name] = {
                "state": state, "dot": _dot(state), "calls": calls,
                "failures": fails, "rate_limited": limited,
                "why": (f"{limited} rate limited" if limited else
                        f"{fails} failed" if fails else "answering")}
        out["providers"]["dexscreener_cooldown"] = market.dex_health()
    except Exception as e:                                   # noqa: BLE001
        out["providers"] = {"error": f"{type(e).__name__}"}

    # Is ALERTING working, as distinct from "did anything alert": a card
    # Telegram refused is a delivery failure, and a quiet hour is not.
    out["send_failures"] = deploy_store.send_failures(since)

    # --- the last thing that actually alerted ---------------------------
    try:
        rows = deploy_store.recent_alerts(limit=1) or []
        if rows:
            r = rows[0]
            out["last_alert"] = {
                "symbol": r.get("symbol"), "token": r.get("token"),
                "chain": r.get("chain"), "trigger": r.get("trigger"),
                "age": now - int(r.get("sent_at") or now),
                "protocol": launchpads.display(r.get("protocol")),
            }
        else:
            out["last_alert"] = None
    except Exception:                                        # noqa: BLE001
        out["last_alert"] = None

    # One word for the top of the card, from the feeds rather than the alerts.
    states = [c["state"] for c in out["chains"]
              if c["state"] not in (UNSUPPORTED,)]
    out["overall"] = (STALLED if STALLED in states else
                      SLOW if SLOW in states else
                      LIVE if LIVE in states else UNKNOWN)
    out["overall_dot"] = _dot(out["overall"])
    return out

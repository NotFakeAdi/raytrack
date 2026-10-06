"""Where a notification category's signal actually comes from.

The consolidation phase built the routing layer and then claimed, in
`contract.CATEGORY_PRODUCER`, that nineteen categories were LIVE. They
were not. Nothing outside `ops/` called `delivery.dispatch`, so every
wallet, deployment and autonomous category was routeable and silent --
the intelligence existed, and nothing carried it to the notification
layer. This module is that carrier, and `contract.CATEGORY_PRODUCER` is
now derived from what is wired here rather than asserted by hand.

**Producers do not choose a destination.** §13. Each function below turns
something that already happened into one normalised signal and hands it
to `delivery.dispatch`. Where it goes, in what mode, with what cooldown
and whether it is folded into an existing card are all decided by
`ops/routing.py` afterwards. A producer that called Telegram would be a
second delivery path, which is the thing this whole layer replaced.

**Producers do not decide anything either.** Every function here is a
TRANSLATION of a decision another layer already made and already
recorded: a card the alert gate sent, a finding the autonomous engine
handed to its sink, a deployment the deployment worker delivered, a
verdict the scan assessor stored.
None of them re-weighs evidence, and none of them fires on anything the
existing system decided not to act on -- §17, and the reason
DEPLOYMENT_RISK stays DECLARED below.

**One fact, one dedup key, whichever producer saw it.** A whale buy can
reach this module twice: once from the alert gate, immediately, and again
from the autonomous engine after it investigates. Both pass the
transaction signature as the signal's `event`, and `delivery.dedup_key`
is built from that and not from the producer's name -- so the routing
layer collapses them into one message rather than two.

**Nothing here is a new engine.** No score, no threshold and no gate is
defined in this file. Where a category has no existing producer it stays
DECLARED and says why, and `NOT_WIRED` at the foot is that list.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe

from . import contract as c
from . import delivery as DEL


def _now() -> int:
    return int(time.time())


# --------------------------------------------------------- the signal ----

def _trim(v, n: int = 200):
    if v is None:
        return None
    s = str(v).strip()
    return s[:n] or None


def signal(category: str, *, subject=None, chain=None, event=None,
           source: str, reference_ts: int | None = None,
           token=None, wallet=None, deployer=None, cluster=None,
           metrics: dict | None = None, assessment=None,
           why=None, counter=None, unknown=None, context=None,
           coverage=None, sample=None, priority=None) -> dict:
    """§12's normalised event. Small on purpose.

    The whole internal object never crosses this line. A payload from the
    autonomous engine carries its entire evidence dict, a deployment alert
    carries every stage's verdict, and putting either into the
    notification layer would make the ledger a copy of the store and the
    card a dump of a provider response.
    """
    return {
        "category": category,
        "priority": priority,
        "subject": _trim(subject, 120),
        "chain": (chain or "").lower() or None,
        "event": _trim(event, 120),
        "source": source,
        "reference_ts": int(reference_ts or _now()),
        "token": _trim(token, 120),
        "wallet": _trim(wallet, 120),
        "deployer": _trim(deployer, 120),
        "cluster": _trim(cluster, 120),
        "metrics": {k: v for k, v in (metrics or {}).items()
                    if v is not None and str(v) != ""},
        "assessment": _trim(assessment, 160),
        "why": [w for w in (why or []) if str(w or "").strip()][:4],
        "counter": [w for w in (counter or []) if str(w or "").strip()][:3],
        "unknown": [w for w in (unknown or []) if str(w or "").strip()][:3],
        "context": {k: _trim(v, 120) for k, v in (context or {}).items()
                    if v is not None and str(v) != ""},
        "coverage": _trim(coverage, 160),
        "sample": sample,
    }


async def emit(sig: dict) -> dict:
    """Route one signal. Never raises into the thing that produced it.

    A producer runs inside the alert path, the deployment worker or the
    agent's pass. None of them may be taken down by the notification
    layer, which is the same rule `data/` follows for the store: an
    exception in here would cost the card that caused it.
    """
    from . import cards
    try:
        text = cards.card(
            sig["category"], subject=sig.get("subject"),
            address=sig.get("token") or sig.get("wallet"),
            chain=sig.get("chain"), at=sig.get("reference_ts"),
            metrics=sig.get("metrics"), assessment=sig.get("assessment"),
            why=sig.get("why"), counter=sig.get("counter"),
            unknown=sig.get("unknown"), context=sig.get("context"),
            coverage=sig.get("coverage"))
        return await DEL.dispatch(
            sig["category"], chain=sig.get("chain"),
            subject=sig.get("subject"), event=sig.get("event"),
            text=text, priority=sig.get("priority"),
            meta={"source": sig.get("source"),
                  "reference_ts": sig.get("reference_ts"),
                  "sample": sig.get("sample")})
    except Exception as e:                                   # noqa: BLE001
        _STATE["errors"] += 1
        _STATE["last_error"] = f"{sig.get('category')}: {type(e).__name__}"
        return {"state": "FAILED", "why": _STATE["last_error"]}


_STATE = {"emitted": 0, "errors": 0, "last_error": None, "by_category": {}}


async def _fire(sig: dict | None) -> dict | None:
    if not sig:
        return None
    _STATE["emitted"] += 1
    cat = sig["category"]
    _STATE["by_category"][cat] = _STATE["by_category"].get(cat, 0) + 1
    return await emit(sig)


# ------------------------------------------------------- wallet alerts ----

# What `data.record.alert_type` already decided this alert IS, mapped to
# the category a room configures.
#
# The precedence is NOT repeated here. `alert_type` owns it -- it is the
# function that named the row the dashboard groups by, it knows that the
# dormant labels are spelled `dormant_7d` and `dormant_10d`, and it knows
# that dormant-and-whale is its own kind rather than either one. A second
# precedence in this file would disagree with the card the room already
# has within a month, which is the drift `audit/worth.py` exists to stop.
_TYPE_CATEGORY = {
    "dormant_whale": c.DORMANT_REENTRY,
    "dormant_fresh": c.DORMANT_REENTRY,
    "dormant": c.DORMANT_REENTRY,
    "fresh": c.FRESHIE_BUY,
    "whale": c.WHALE_BUY,
}


def wallet_alert(hit: dict, alert_id: int | None = None) -> dict | None:
    """One judged buy that earned a card. PURE: builds, never sends.

    Called from the ONE place every wallet alert is recorded,
    `data.record.watch_alert`, so it cannot miss one of the three call
    sites in `app.py` the way a caller-side hook would.
    """
    from data.record import alert_type

    labels = [str(x) for x in (hit.get("labels") or [])]
    kind = (hit.get("kind") or "").lower()
    token = hit.get("mint") or ""
    wallet = hit.get("owner") or ""
    if not token:
        return None

    # The event's own kind wins over its labels. A top-up by a whale is
    # conviction, not another whale buy, and the card the room got said so.
    if kind == "sell":
        category = c.LARGE_SELL
    elif kind == "dca":
        category = c.CONVICTION
    else:
        category = _TYPE_CATEGORY.get(alert_type(labels))
    # `other` -- a kol, bot, arb or mm label with none of the three the bot
    # alerts on. Real, stored, and not one of the categories a room
    # configures, so nothing is routed rather than something being
    # invented to carry it.
    if category is None:
        return None

    snap = hit.get("token") or {}
    usd = hit.get("buyUsd")
    known = bool(hit.get("usdKnown"))
    return signal(
        category,
        subject=hit.get("symbol") or token,
        chain=hit.get("chain") or "solana",
        # The signature, so the same buy seen again by the autonomous
        # engine an hour later is the SAME fact and reaches a room once.
        event=hit.get("sig") or f"alert:{alert_id}",
        source="audit/watch.py via data.record.watch_alert",
        reference_ts=hit.get("ts"),
        token=token, wallet=wallet,
        metrics={"size": (f"${usd:,.0f}" if isinstance(usd, (int, float))
                          else None),
                 "MC": (f"${snap['mcap']:,.0f}"
                        if isinstance(snap.get("mcap"), (int, float))
                        else None),
                 "liquidity": (f"${snap['liquidity']:,.0f}"
                               if isinstance(snap.get("liquidity"),
                                             (int, float)) else None)},
        assessment=", ".join(labels) or None,
        # `alert_type`'s own word for this alert, so the notification and
        # the row the dashboard groups by cannot disagree.
        priority=None,
        why=list(hit.get("reasons") or [])[:4],
        # `usdKnown` false means the wallet would not price. A floor is
        # not a total, and the card must not imply one.
        unknown=([] if known else
                 ["the wallet's holdings would not price, so its worth "
                  "here is a floor rather than a total"]),
        context={"wallet": wallet},
        coverage=("priced" if known else "partially priced"),
    )


# --------------------------------------------------- autonomous engine ----

# The engine's own reason vocabulary, mapped to categories. Every entry
# is a reason `autonomous/engine.py :: PROMOTES` can actually produce
# from an event type a runner actually emits -- checked, not assumed:
# SMART_MONEY_LIKE_ACTIVITY is in PROMOTES and no runner emits it, so it
# is absent here and its category stays DECLARED.
_REASON_CATEGORY = {
    "KNOWN_WHALE": c.WHALE_BUY,
    "KNOWN_FRESHIE": c.FRESHIE_BUY,
    "DORMANT_REENTRY": c.DORMANT_REENTRY,
    "NEW_DEPLOYMENT": c.NEW_DEPLOYMENT,
    "UNUSUAL_FUNDING": c.UNUSUAL_FUNDING,
    "LIQUIDITY_ANOMALY": c.LIQUIDITY_ANOMALY,
    "BEHAVIOR_CHANGE": c.BEHAVIOUR_CHANGE,
    "OUTCOME_CHANGE": c.OUTCOME_UPDATE,
    # Both cluster reasons arrive as CLUSTER_FORMATION. The strength is
    # in the EVENT, not the reason: `runners.cluster` emits
    # COORDINATED_ACTIVITY at level "strong" and CLUSTER_ACTIVITY
    # otherwise, and that distinction is the whole difference between
    # these two categories.
    "CLUSTER_FORMATION": c.CLUSTER_FORMING,
}

# A reason with no category of its own still reaches a room, as the
# general high-interest signal. NEW_POOL is the common one: a pool
# opening is a real finding and is not a deployment, a buy or a cluster.
_DEFAULT_REASON_CATEGORY = c.HIGH_INTEREST_SIGNAL


def autonomous(payload: dict) -> dict | None:
    """A finding the engine handed to its alert gate.

    Everything here was already decided and already recorded: the engine
    reached ALERT, `_autonomous_alert_sink` checked its own cooldown and
    wrote the row. This translates that one payload; it does not re-read
    the evidence and cannot promote something the engine did not.
    """
    reason = (payload.get("reason") or "").upper()
    ev = payload.get("evidence") or {}
    etype = (ev.get("event_type") or "").upper()

    category = _REASON_CATEGORY.get(reason)
    if category == c.CLUSTER_FORMING and etype == "COORDINATED_ACTIVITY":
        category = c.STRONG_COORDINATION
    if category is None:
        category = _DEFAULT_REASON_CATEGORY

    head = payload.get("headline") or {}
    subject = payload.get("token") or payload.get("wallet")
    missing = list(payload.get("missing") or [])
    not_proof = payload.get("not_proof")
    return signal(
        category,
        subject=head.get("symbol") or subject,
        chain=payload.get("chain"),
        # The investigation key is the engine's own identity for this
        # reading, so a redelivery cannot become a second message.
        event=(ev.get("tx_hash") or payload.get("investigation_key")
               or f"inv:{payload.get('investigation_id')}"),
        source="autonomous/engine.py via the alert gate",
        reference_ts=ev.get("ts"),
        token=payload.get("token"), wallet=payload.get("wallet"),
        metrics={"MC": (f"${payload['trigger_mcap']:,.0f}"
                        if isinstance(payload.get("trigger_mcap"),
                                      (int, float)) else None),
                 "liquidity": (f"${payload['trigger_liquidity']:,.0f}"
                               if isinstance(payload.get("trigger_liquidity"),
                                             (int, float)) else None),
                 "market": payload.get("market_state")},
        assessment=payload.get("why"),
        why=[f"{k}: {v}" for k, v in (payload.get("axes") or {}).items()
             if v is not None][:4],
        # The engine's own "this is not proof of" line, carried through
        # rather than dropped. It is the sentence that stops a
        # coordination finding being read as an accusation.
        counter=([not_proof] if not_proof else []),
        unknown=missing[:3],
        context={"investigation": payload.get("investigation_id"),
                 "reason": reason or None},
        coverage=payload.get("data_state"),
    )


# ---------------------------------------------------------- deployments ----

# The deployment layer's OWN trigger vocabulary
# (`services/deploy_intel.py :: _trigger`), mapped to categories. No new
# score and no new threshold: `rich_deploy` already means the deployer
# cleared the chat's `min_wealth`, and `dormant_deploy` already means
# `intel/deploy_history.py` classified it as a dormant repeat deployer.
_TRIGGER_CATEGORY = {
    "rich_deploy": c.HIGH_VALUE_DEPLOYER,
    "dormant_deploy": c.DEPLOYER_REPETITION,
    "first_deploy": c.NEW_DEPLOYMENT,
    "funded_deploy": c.NEW_DEPLOYMENT,
}


def deployment(alert: dict, trigger: str | None,
               deployment_id: int | None = None) -> dict | None:
    """A deployment card the deployment worker actually delivered.

    Fired after `funnel.SENT`, so it cannot report a launch the risk gate
    blocked or the actionability gate held back. §17: this changes where
    an existing alert can ALSO be routed, never what is alerted on.
    """
    token = alert.get("token") or alert.get("mint")
    if not token:
        return None
    category = _TRIGGER_CATEGORY.get((trigger or "").lower(),
                                     c.NEW_DEPLOYMENT)
    worth = alert.get("deployer_worth")
    return signal(
        category,
        subject=alert.get("symbol") or token,
        chain=alert.get("chain"),
        event=f"deployment:{deployment_id or token}",
        source="services/deploy_worker.py after delivery",
        reference_ts=alert.get("detected_at") or alert.get("sent_at"),
        token=token, deployer=alert.get("deployer"),
        metrics={"deployer worth": (f"${worth:,.0f}"
                                    if isinstance(worth, (int, float))
                                    else None),
                 "score": alert.get("score"),
                 "launchpad": alert.get("launchpad")},
        assessment=alert.get("actionability", {}).get("label")
        if isinstance(alert.get("actionability"), dict) else None,
        why=[w for w in (
            f"trigger: {trigger}" if trigger else None,
            (f"tradeability: {alert.get('tradeability_state')}"
             if alert.get("tradeability_state") else None),
            (f"risk: {alert.get('risk_level')}"
             if alert.get("risk_level") else None),
        ) if w],
        unknown=([] if alert.get("deployer") else
                 ["the deployer could not be resolved, so nothing is "
                  "claimed about who launched this"]),
        context={"deployer": alert.get("deployer")},
        coverage=alert.get("resolution") or None,
    )


# --------------------------------------------------- scan assessments ----

def radar_promotion(cand: dict, *, watch_id=None,
                    chats: list | None = None) -> dict | None:
    """The launch funnel promoted a candidate to a live watch.

    THE FUNNEL HAD NO EXIT. `services/radar.py` found tokens, held them
    as candidates and escalated the ones the evidence justified -- and
    then stopped, because nothing in this package had a producer for it.
    A promotion wrote a row and reached nobody, which is the same shape
    as the watcher that judged alerts nothing dispatched.

    It carries WHY, because a promotion without its cause is the
    provider-spray the funnel exists to prevent arriving one step later:
    `escalate_why` is written by `evaluate_candidates` and is one of a
    tracked wallet buying, several of them, or the market moving.
    """
    token = cand.get("token")
    if not token:
        return None
    mc = cand.get("mc")
    return signal(
        c.RADAR_PROMOTION,
        subject=cand.get("symbol") or token,
        chain=cand.get("chain"),
        event=f"radar:{cand.get('chain')}:{token}",
        source="services/radar.py :: escalate",
        reference_ts=cand.get("escalated_at") or cand.get("seen_at"),
        token=token,
        metrics={"market cap": (f"${mc:,.0f}"
                               if isinstance(mc, (int, float)) and mc else None),
                 "liquidity": (f"${cand['liquidity']:,.0f}"
                               if isinstance(cand.get("liquidity"), (int, float))
                               and cand.get("liquidity") else None),
                 "venue": cand.get("dex"),
                 "watch": watch_id,
                 "rooms": len(chats or []) or None},
        why=[w for w in (cand.get("escalate_why"),) if w],
        # UNKNOWN IS SAID, NOT GUESSED. A candidate the launch feed never
        # priced reaches here with no market cap, and a card that printed
        # one anyway would be inventing the number the filter ran on.
        unknown=([] if mc else
                 ["no market cap is on record for this token, so nothing "
                  "is claimed about what it is worth"]),
        context={"source": cand.get("source")},
    )


def assessment(run: dict, got: dict) -> dict | None:
    """A stored scan assessment that reached FAVORABLE_EVIDENCE.

    §4. This is the existing evidence gate, not a new one:
    `learning/scan.py` requires `MIN_COVERAGE_FOR_A_VERDICT` and
    `MIN_WALLETS_FOR_A_VERDICT` before it will say anything at all, and
    the word it uses is FAVORABLE_EVIDENCE -- the same string this
    category is named after. Nothing here re-weighs an axis.

    Only the favorable verdict is routed. CAUTION, AVOID_EVIDENCE and
    INSUFFICIENT_EVIDENCE are real and are on the dashboard; a room that
    asked to hear about promising tokens did not ask to be told about
    every scan that finished.
    """
    from learning import scan as ls

    verdict = (got or {}).get("assessment")
    if verdict != ls.FAVOURABLE:
        return None
    axes = (got or {}).get("axes") or {}
    cov = (got or {}).get("coverage")
    return signal(
        c.FAVORABLE_EVIDENCE,
        subject=run.get("symbol") or run.get("token"),
        chain=run.get("chain"),
        event=f"assessment:{run.get('id') or run.get('run_id')}",
        source="learning/scan.py :: assess",
        reference_ts=(got or {}).get("reference_ts"),
        token=run.get("token"),
        metrics={"coverage": (f"{cov:.0%}" if isinstance(cov, float)
                              else None),
                 "wallets": (got or {}).get("wallets")},
        assessment="Favorable evidence, on the sample this scan could read",
        why=[f"{k}: {(v or {}).get('verdict') or (v or {}).get('value')}"
             for k, v in list(axes.items())[:4]
             if isinstance(v, dict)],
        counter=[str(x) for x in ((got or {}).get("adverse") or [])][:3],
        unknown=[str(x) for x in ((got or {}).get("unknown") or [])][:3],
        coverage=(got or {}).get("why"),
        sample=(got or {}).get("wallets"),
    )


# ------------------------------------------------------- the entry points --
#
# Each is the ASYNC half a hook calls. They exist separately from the
# pure builders above so that every builder can be tested without an
# event loop, a store or a sender -- which is what makes "does this
# category have a producer" a question a test can answer.

@safe(None)
def _guard() -> bool:
    return c.enabled()


async def on_wallet_alert(hit: dict, alert_id: int | None = None):
    return await _fire(wallet_alert(hit, alert_id)) if _guard() else None


async def on_autonomous(payload: dict):
    return await _fire(autonomous(payload)) if _guard() else None


async def on_deployment(alert: dict, trigger: str | None,
                        deployment_id: int | None = None):
    return await _fire(deployment(alert, trigger, deployment_id)) \
        if _guard() else None


async def on_assessment(run: dict, got: dict):
    return await _fire(assessment(run, got)) if _guard() else None


# ------------------------------------------------------- the truth table --
#
# What is actually wired, and for everything else, WHY NOT. This is the
# source `contract.CATEGORY_PRODUCER` is derived from, so the dashboard
# cannot show a category as LIVE unless a function above can emit it.
#
# The reasons are the audit's findings, written down. Several of these
# categories have machinery behind them that is nearly enough -- and
# "nearly" is exactly what this table exists to record rather than round
# up.

WIRED: dict = {
    # RayTrack 2.0. Wired to `services/wallet_alpha_alerts.py`.
    #
    # These six and no more. `TRACKED_WALLET_BUY` stays DECLARED because it
    # can describe the same trade as WHALE_BUY, and section 31 forbids two
    # routes delivering one alert -- that question is settled by a parity
    # test on real traffic, not by adding a producer here. The six below
    # have NO legacy equivalent, so they are disjoint by construction and
    # cannot duplicate anything.
    c.MULTIPLE_WALLET_BUY: (
        "wallet_alpha_alerts.multiple_wallets",
        "one card for a token several tracked wallets are in, with the "
        "total capital -- never one card per wallet"),
    c.TOKEN_MILESTONE: (
        "wallet_alpha_alerts.milestone",
        "2x/5x, announced once per milestone; the watch row is the memory"),
    c.WINNER_DISCOVERED: (
        "wallet_alpha_alerts.milestone",
        "10x/20x, the same producer at a higher threshold"),
    c.EARLY_BUYER_DISCOVERED: (
        "wallet_alpha_alerts.early_buyers",
        "archaeology result, carrying whether it was a full read"),
    c.NEW_WALLET_CANDIDATE: (
        "wallet_alpha_alerts.candidate",
        "a proposed wallet with the evidence that proposed it"),
    c.BUNDLE_LIKE: (
        "wallet_alpha_alerts.coordinated_buy",
        "wallets that bought a watched token together, with the window, "
        "the shared funder where there is one, and the basis -- tracked "
        "wallets bucketed by timestamp, which is weaker than a holder "
        "scan's slots and says so"),
    c.VOLUME_SURGE: (
        "wallet_alpha_alerts.volume_surge",
        "volume that HELD across consecutive readings, with the baseline "
        "it rose from and whether the buyer count broadened -- never a "
        "single spike, which is what `intel/volume_regime` refuses"),
    c.WALLET_PROMOTED: (
        "wallet_alpha_alerts.lifecycle",
        "promotion, with the sample and winners behind it"),
    c.WALLET_RETIRED: (
        "wallet_alpha_alerts.lifecycle", "as WALLET_PROMOTED"),
    c.RADAR_PROMOTION: (
        "radar.open_escalated_watches",
        "the launch funnel promoted a candidate and opened a live watch "
        "for it, carrying the evidence that justified the promotion"),
    c.WHALE_BUY: ("wallet_alert + autonomous",
                  "audit/watch.py judges it, data.record.watch_alert "
                  "records it, and the engine's wallet runner raises it "
                  "again after investigating"),
    c.FRESHIE_BUY: ("wallet_alert + autonomous", "as WHALE_BUY"),
    c.DORMANT_REENTRY: ("wallet_alert + autonomous", "as WHALE_BUY"),
    c.LARGE_SELL: ("wallet_alert",
                   "a judged sell that earned a card (hit kind 'sell')"),
    c.CONVICTION: ("wallet_alert",
                   "a top-up on a position already held (hit kind 'dca')"),
    c.CLUSTER_FORMING: ("autonomous",
                        "runners.cluster emits CLUSTER_ACTIVITY from a "
                        "stored relationship row"),
    c.STRONG_COORDINATION: ("autonomous",
                            "runners.cluster emits COORDINATED_ACTIVITY "
                            "at its 'strong' level"),
    c.NEW_DEPLOYMENT: ("deployment + autonomous",
                       "deploy_worker after funnel.SENT, and the engine's "
                       "deployment runner"),
    c.HIGH_VALUE_DEPLOYER: ("deployment",
                            "the existing rich_deploy trigger: the "
                            "deployer cleared the chat's min_wealth"),
    c.DEPLOYER_REPETITION: ("deployment",
                            "the existing dormant_deploy trigger, from "
                            "intel/deploy_history.py's classification"),
    c.UNUSUAL_FUNDING: ("autonomous",
                        "runners.funding emits FUNDING and the engine "
                        "promotes it as R_UNUSUAL_FUNDING"),
    c.LIQUIDITY_ANOMALY: ("autonomous",
                          "runners.token emits LIQUIDITY_REMOVED"),
    c.BEHAVIOUR_CHANGE: ("autonomous",
                         "runners.behaviour compares a trade with the "
                         "wallet's own baseline and emits BEHAVIOR_CHANGE"),
    c.FAVORABLE_EVIDENCE: ("assessment",
                           "learning/scan.py's stored verdict, behind its "
                           "own coverage and wallet-count gate"),
    c.HIGH_INTEREST_SIGNAL: ("autonomous",
                             "any engine finding whose reason has no "
                             "category of its own, NEW_POOL chiefly"),
    c.OUTCOME_UPDATE: ("autonomous",
                       "runners.performance emits OUTCOME_CHANGE when a "
                       "measured outcome moves"),
    # The supervisor's own, unchanged by this pass.
    c.INCIDENT: ("supervisor", "ops/supervisor.py escalation"),
    c.PROVIDER_FAILURE: ("supervisor", "a provider cooldown observation"),
    c.DATABASE_DEGRADED: ("supervisor", "the store did not answer"),
    c.QUEUE_BACKLOG: ("supervisor", "a worker's queue past its ceiling"),
    c.WATCHER_STALLED: ("supervisor", "a worker running without advancing"),
    c.DELIVERY_FAILURE: ("supervisor",
                         "a destination refusing repeatedly"),
    c.REPAIRED: ("playbooks", "a verified repair"),
    c.REPAIR_FAILED: ("playbooks", "a repair whose action raised"),
    c.REPAIR_DEGRADED: ("playbooks",
                        "an action that ran without its check confirming"),
    c.QA_FAILED: ("qa", "a semantic or browser audit with failures"),
}

NOT_WIRED: dict = {
    # RayTrack 2.0. The engine computes all of these -- `wallet_alpha`
    # returns the decision, `watch_evaluator` raises the milestone,
    # `wallet_import` makes the candidate -- and NOTHING DISPATCHES THEM
    # YET. Marked DECLARED rather than LIVE precisely because of what
    # happened last time: nineteen categories were asserted LIVE because
    # the intelligence existed while nothing called `delivery.dispatch`,
    # so every one was routeable and silent.
    #
    # Wiring a producer is the remaining step, and section 31 makes it a
    # careful one: the legacy wallet-alert path already delivers
    # WHALE_BUY, FRESHIE_BUY and DORMANT_REENTRY for the same trades, so
    # a producer here must send what those do NOT -- the tracked-wallet
    # view -- and the parity test comes before the switch, never after.
    c.TRACKED_WALLET_BUY:
        "services/wallet_alpha.observe_trade returns the decision "
        "(tracked, watch, wallets on token, capital) but sends nothing; "
        "no producer dispatches it yet",
    c.MID_TERM_SIGNAL:
        "section 28 defines it; nothing computes a mid-term state yet",
    c.LONG_TERM_SIGNAL:
        "as MID_TERM_SIGNAL",
    c.VERIFIED_BUNDLE:
        "deliberate. audit/coordination.py sets verified to 0 on every "
        "group and records `verified_why`, because no bundle-proof source "
        "is read. A producer here would be the claim the code refuses",
    c.DEPLOYMENT_RISK:
        "the risk verdict exists (intel/deploy_risk.py, surfaced as "
        "actionability BLOCKED), and the deployment layer deliberately "
        "does NOT send those -- they are intelligence, not an alert. "
        "Wiring it would change what the product alerts on, which this "
        "pass may not do",
    c.FUNDING_LINEAGE:
        "intel/funding.py is a query layer -- funders_of, chain_to_root, "
        "siblings. It has no threshold and emits no event, so there is no "
        "moment at which a lineage becomes news",
    c.TRADEABILITY_CHANGE:
        "tradeability is computed per read and no previous verdict is "
        "stored to compare against, so a CHANGE cannot be detected",
    c.RISK_CHANGE:
        "as TRADEABILITY_CHANGE: a risk level is derived on each read, "
        "with nothing kept to say it moved",
    c.ALPHA_CANDIDATE:
        "services/wallet_intel.py :: alpha is a filtered READ of events "
        "other producers already emit, not a producer of its own. Wiring "
        "it would send the same whale buys and promotions a second time "
        "under another name",
    c.SMART_MONEY_LIKE:
        "no producer at all. The event type is in the engine's PROMOTES "
        "table and no runner emits it, and Nansen is off "
        "(NANSEN_ENABLED unset). A label is not a verdict and this layer "
        "will not turn one into one",
    c.MODEL_READY:
        "learning/promotion.py :: request_review is operator-driven, so "
        "the only thing that could fire it is a person who already knows",
    c.MODEL_SHADOW:
        "a model entering shadow is a lifecycle step an operator "
        "advances, not an event the system reaches on its own",
    c.DRIFT:
        "learning/drift.py :: observe writes a recommendation and nothing "
        "schedules it against a promoted model, because no model has been "
        "promoted",
    c.DATASET_READY:
        "learning/datasets.py :: build is idempotent and operator-driven; "
        "a frozen dataset is not news to anybody who did not ask for it",
}


def registry() -> dict:
    """Every category with its producer or the reason it has none."""
    out = {}
    for cat in c.CATEGORIES:
        if cat in WIRED:
            producer, why = WIRED[cat]
            out[cat] = {"state": c.LIVE, "producer": producer, "why": why}
        else:
            out[cat] = {"state": c.DECLARED, "producer": None,
                        "why": NOT_WIRED.get(
                            cat, "no producer has been identified")}
    return out


@safe({})
def health() -> dict:
    """§20. Counts, not a scan."""
    reg = registry()
    return {
        "live": sum(1 for v in reg.values() if v["state"] == c.LIVE),
        "declared": sum(1 for v in reg.values()
                        if v["state"] == c.DECLARED),
        "total": len(reg),
        "emitted": _STATE["emitted"],
        "by_category": dict(_STATE["by_category"]),
        "errors": _STATE["errors"],
        "last_error": _STATE["last_error"],
        "enabled": c.enabled(),
    }


def reset_for_tests() -> None:
    _STATE.update({"emitted": 0, "errors": 0, "last_error": None,
                   "by_category": {}})


# ------------------------------------------------------ the alpha pipeline --
#
# §9 of the product brief, and it exists because of what answering §8 was
# like: "are alpha events reaching Telegram" could not be answered from
# inside the running system at all. `producers.health()` said 33 categories
# were LIVE and `emitted: 0`, which is two facts that look like a
# contradiction and are not -- LIVE means "a function exists that could
# emit this", and nothing had ever called it because the gate was shut.
#
# So this reports the four stages SEPARATELY. A pipeline with one green
# light tells you nothing about where it stopped; four timestamps tell you
# immediately, and a stage that has never run says never rather than 0.


def _last(sql: str, args: tuple = ()) -> int | None:
    try:
        v = engine.scalar(sql, args, default=None)
        return int(v) if v else None
    except Exception:                                        # noqa: BLE001
        return None


def pipeline_health() -> dict:
    """Where alpha stops, in four timestamps and the reason for the fourth.

    DETECTED   the watcher saw something worth a row
    PERSISTED  it became an alert
    DISPATCHED the routing layer was asked about it
    DELIVERED  a room actually received it

    Each is the LAST one, so a gap between two of them is the stage that is
    broken and no reading of the others is needed to find it.
    """
    # DETECTED READS BOTH EVENT TABLES, and reading only the first was a
    # false negative for the whole product. `watch_events` is
    # `audit/watch.py`'s: a room watching a token, a buy judged worth an
    # alert. The WALLET-FIRST engine -- the thing this bot now is -- never
    # touches it; `wallet_alpha.observe_trade` opens a token watch and
    # appends to `token_watch_events` instead. So a day in which the
    # engine detected everything it was supposed to and the old watcher
    # detected nothing reported DETECTED 0, which reads as "the watcher
    # is dead" about the half of the product that was working.
    out = {
        "detected_at":   _last(
            "SELECT MAX(ts) AS n FROM (SELECT MAX(ts) AS ts FROM "
            "watch_events UNION ALL SELECT MAX(ts) AS ts FROM "
            "token_watch_events) x"),
        "persisted_at":  _last("SELECT MAX(triggered_at) AS n FROM alerts"),
        "dispatched_at": _last("SELECT MAX(created_at) AS n FROM "
                               "ops_deliveries"),
        "delivered_at":  _last("SELECT MAX(sent_at) AS n FROM ops_deliveries "
                               "WHERE sent_at IS NOT NULL"),
    }
    # Counts over a day, so "nothing lately" and "nothing ever" are
    # different answers rather than the same silence.
    day = int(_now()) - 86400
    for key, sql in (
            ("detected_24h", "SELECT COUNT(*) AS n FROM watch_events "
                             "WHERE ts>?"),
            ("engine_detected_24h",
             "SELECT COUNT(*) AS n FROM token_watch_events WHERE ts>?"),
            ("persisted_24h", "SELECT COUNT(*) AS n FROM alerts "
                              "WHERE triggered_at>?"),
            ("dispatched_24h", "SELECT COUNT(*) AS n FROM ops_deliveries "
                               "WHERE created_at>?"),
            ("delivered_24h", "SELECT COUNT(*) AS n FROM ops_deliveries "
                              "WHERE sent_at>?")):
        try:
            out[key] = int(engine.scalar(sql, (day,), default=0) or 0)
        except Exception:                                    # noqa: BLE001
            out[key] = None

    # WHY IT STOPPED, as a sentence.
    #
    # NOT A STRICT CHAIN, and the first version of this assumed it was.
    # Production answered `IDLE -- the watcher has recorded nothing` while
    # 19 signals had reached the routing layer in the same 24 hours: the
    # deployment worker and the engine sink dispatch WITHOUT going through
    # `watch_events`, so an empty first stage says nothing about the rest.
    # Reading them in order hid the actionable failure behind a true but
    # irrelevant one.
    #
    # So the most ACTIONABLE gap wins, not the earliest. Something routed
    # and not delivered is a fixable configuration; nothing detected may
    # just be a quiet day.
    # EITHER watcher counts as having seen something; see the note on
    # `detected_at`. `or 0` because a failed count is None, and None in a
    # boolean is the same as zero here but not the same claim -- the
    # counts themselves keep the distinction for whoever reads them.
    seen_24h = (out.get("detected_24h") or 0) +                (out.get("engine_detected_24h") or 0)
    if not c.enabled():
        out["state"] = "BLOCKED"
        out["why"] = ("OPS_ENABLED is not 1, so every producer returns "
                      "before dispatching. Nothing can be delivered.")
    elif out["dispatched_24h"] and not out["delivered_24h"]:
        # NAME THE GATE THAT IS ACTUALLY SHUT, rather than listing the
        # two it could be. Both were shut here in turn -- observe mode,
        # then an empty routing table -- and while this said "usually
        # one of these" it was impossible to tell which, or that the
        # first had been fixed and the second had not. It also keeps
        # saying it after a gate is OPENED, because the dispatches it
        # counts are the ones from BEFORE.
        out["state"] = "DEGRADED"
        # THE FACT ONLY, never the cause. Which gate is shut is a
        # question about rooms and routes, and a producer may read
        # neither -- the boundary is enforced by a test, which caught
        # this exact overreach and then caught the word again sitting in
        # this comment. `ops/worker.py` refines the sentence, where the
        # routing state is already in hand.
        out["why"] = (f"{out['dispatched_24h']} signal(s) were routed and "
                      f"none was sent")
    elif out["persisted_24h"] and not out["dispatched_24h"]:
        out["state"] = "DEGRADED"
        out["why"] = ("alerts are firing but nothing reached the routing "
                      "layer -- the producer hooks are not installed")
    elif seen_24h and not out["persisted_24h"]:
        out["state"] = "DEGRADED"
        out["why"] = ("events are being seen but none became an alert: the "
                      "judge is refusing everything, or no watched wallet "
                      "is trading")
    elif not (seen_24h or out["dispatched_24h"]):
        out["state"] = "IDLE"
        out["why"] = ("nothing has been seen and nothing routed in 24h -- "
                      "this is upstream of alerting entirely")
    else:
        out["state"] = "LIVE"
        out["why"] = ""
    return out

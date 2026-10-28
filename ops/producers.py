"""Where a notification category's signal actually comes from.

The consolidation phase built the routing layer and then claimed, in
`contract.CATEGORY_PRODUCER`, that nineteen categories were LIVE. They
were not. Nothing outside `ops/` called `delivery.dispatch`, so every
wallet category was routeable and silent -- the
intelligence existed, and nothing carried it to the notification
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
recorded: a card the alert gate sent, a milestone or a promotion the
wallet-first engine recorded. None of them re-weighs evidence, and none of them fires on anything the
existing system decided not to act on -- §17, and the reason
VERIFIED_BUNDLE stays DECLARED below.

**One fact, one dedup key, whichever producer saw it.** A signal's
`event` is the fact's own identity -- the transaction signature for a
buy -- and `delivery.dedup_key` is built from that and not from the
producer's name, so a redelivery collapses into one message rather than
two. (The retired autonomous engine used to raise the same whale buy a
second time after investigating; this is what folded the pair.)

**Nothing here is a new engine.** No score, no threshold and no gate is
defined in this file. Where a category has no existing producer it stays
DECLARED and says why, and `NOT_WIRED` at the foot is that list.
"""
from __future__ import annotations

import html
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
           coverage=None, sample=None, priority=None, text=None,
           reply_markup=None, thread=None, actor=None,
           carded_rooms=None) -> dict:
    """§12's normalised event. Small on purpose.

    The whole internal object never crosses this line. Putting a
    producer's entire evidence dict into the notification layer would make
    the ledger a copy of the store and the card a dump of a provider
    response.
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
        # A card the producer already drew (the home copy of a wallet
        # alert is the watching room's own card), its buttons, and the
        # conversation it belongs to. Absent -> the generic card, unthreaded.
        "text": text or None,
        "reply_markup": reply_markup or None,
        "thread": _trim(thread, 200),
        "actor": _trim(actor, 120),
        "carded_rooms": [str(r) for r in (carded_rooms or []) if r],
    }


async def emit(sig: dict) -> dict:
    """Route one signal. Never raises into the thing that produced it.

    A producer runs inside the alert path or the agent's pass. Neither
    of them may be taken down by the notification
    layer, which is the same rule `data/` follows for the store: an
    exception in here would cost the card that caused it.
    """
    try:
        text = sig.get("text") or generic_text(sig)
        meta = {"source": sig.get("source"),
                "reference_ts": sig.get("reference_ts"),
                "sample": sig.get("sample"),
                "thread": sig.get("thread"), "actor": sig.get("actor"),
                "carded_rooms": sig.get("carded_rooms")}
        if sig.get("reply_markup"):
            meta["reply_markup"] = sig["reply_markup"]
        return await DEL.dispatch(
            sig["category"], chain=sig.get("chain"),
            subject=sig.get("subject"), event=sig.get("event"),
            text=text, priority=sig.get("priority"), meta=meta)
    except Exception as e:                                   # noqa: BLE001
        _STATE["errors"] += 1
        _STATE["last_error"] = f"{sig.get('category')}: {type(e).__name__}"
        return {"state": "FAILED", "why": _STATE["last_error"]}


def generic_text(sig: dict) -> str:
    """The generic card for a signal that carries no card of its own --
    for a wallet alert, the card that goes out when `cards.wallet_alert`
    could not draw one. Factored out of `emit` so the gallery draws exactly
    this, from a real signal, instead of a hand-written payload."""
    from . import cards
    return cards.card(
        sig["category"], subject=sig.get("subject"),
        address=sig.get("token") or sig.get("wallet"),
        address_label=("CA" if sig.get("token") else
                       "Wallet" if sig.get("wallet") else None),
        chain=sig.get("chain"), at=sig.get("reference_ts"),
        metrics=sig.get("metrics"), assessment=sig.get("assessment"),
        why=sig.get("why"), counter=sig.get("counter"),
        unknown=sig.get("unknown"), context=sig.get("context"),
        coverage=sig.get("coverage"))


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
    # The alert's own chain, decided where `data.record` files it
    # (`audit.chains.chain_for`): an 0x token is never a Solana signal.
    from audit.chains import chain_for
    chain = chain_for(hit.get("mint") or token, hit.get("chain"))
    from audit import cardkit as kit
    from audit import render
    from audit import worth as _worth
    from . import cards
    # THE WORTH, beside the claim. The generic card (what goes out when the
    # wallet card cannot be drawn) was headed WHALE BUY with size, MC and
    # liquidity and no worth -- and said "its worth here is a floor rather
    # than a total" about a worth it never showed. `audit/worth.reading`
    # decides the figure (the same call the wallet card makes); this only
    # writes it down.
    read = _worth.reading(hit, hit.get("position"), hit.get("symbol"))
    kind_w = read.get("kind")

    def dollars(v):
        # The cards' own number words ("$612k"), as plain text: the card
        # escapes metrics itself, and `money` returns escaped HTML.
        return (html.unescape(kit.money(v)) if isinstance(v, (int, float))
                else None)
    worth = (dollars(read.get("usd")) if kind_w == "exact" else
             f"at least {dollars(read.get('usd'))}" if kind_w == "floor"
             else None)
    if kind_w == "floor":
        # A floor is not a total; said only beside the floor it explains.
        unknown = ["the price index would not value all of its holdings, "
                   "so its worth is a floor rather than a total"]
    elif kind_w in ("unknown", "unpriced"):
        # A failed read is not a finding, and unknown is not zero.
        unknown = ["the wallet's worth could not be read"]
    else:
        unknown = []
    return signal(
        category,
        subject=hit.get("symbol") or token,
        chain=chain,
        # The signature, so the same buy seen again later is the SAME fact
        # and reaches a room once.
        event=hit.get("sig") or f"alert:{alert_id}",
        source="audit/watch.py via data.record.watch_alert",
        reference_ts=hit.get("ts"),
        token=token, wallet=wallet,
        metrics={"worth": worth, "size": dollars(usd),
                 "MC": dollars(snap.get("mcap")),
                 "liquidity": dollars(snap.get("liquidity"))},
        # The wallet in the cards' own words ("Dormant whale"), never the
        # raw label slugs ("dormant_41d, whale"); "whale" only while the
        # worth above is shown.
        assessment=(kit.subject(badges=labels, money_shown=bool(worth))
                    if labels else None),
        # `alert_type`'s own word for this alert, so the notification and
        # the row the dashboard groups by cannot disagree.
        priority=None,
        why=list(hit.get("reasons") or [])[:4],
        unknown=unknown,
        context={"wallet": wallet},
        coverage=("priced" if known else "partially priced"),
        # The watching room's own card and the copy buttons beside it
        # (`cards.wallet_alert`, `render.alert_keyboard`); the fields above
        # stay, for the ledger and for the generic card when this one
        # cannot be drawn.
        text=cards.wallet_alert(hit),
        reply_markup=render.alert_keyboard(chain, token, wallet,
                                           venues=render.watch_venues(hit)),
        # One coin, one conversation: the next card about it replies here,
        # and this wallet's next card replies to this one first.
        thread=f"{chain}:{token}", actor=wallet or None,
        # The rooms watching this token already got this card from their
        # own watch, so the routed copy skips them (handed in by app.py's
        # hook, which knows the watches; the producer reads none).
        carded_rooms=hit.get("carded_rooms"),
    )


# ----------------------------------------------- the Helius allowance ----

#: A key's label as the card says it.
_KEY_WORD = {"alert": "alert", "backfill": "history"}


def helius_quota(flip: dict) -> dict | None:
    """One flip of a Helius key's allowance (`audit/helius_quota`): used up,
    or serving again. PURE: builds, never sends.

    PRODUCTION, 2026-10-14: the account answered "max usage reached" to
    2,748 calls in forty minutes and nothing told anybody why wallets had
    stopped being judged. The flip is the fact `helius_quota` already
    decided -- once from OK to EXHAUSTED, once back -- and `event` is that
    flip's own identity, so a redelivery folds into the card already sent
    and nothing is ever repeated per call. The card names the env var the
    owner sets a new key in (HELIUS_API_KEY, HELIUS_BACKFILL_API_KEY), never
    a value.
    """
    from audit import cardkit as kit
    from audit import helius_quota as HQ
    key = (flip or {}).get("key") or ""
    pool_n = key[len(HQ.POOL_PREFIX):] if key.startswith(HQ.POOL_PREFIX) else ""
    # EVERY KEY SAYS ITSELF (owner, 2026-10-26: "if helius key is unusable,
    # it should return a telegram message as alert that key needs to be
    # refilled in the desired place"). A HELIUS_API_KEYS pool key used to
    # fail silently: only the two named keys had a card.
    if not flip or not (key in HQ.ENV or pool_n.isdigit()):
        return None
    env = HQ.ENV.get(key) or HQ.POOL_ENV
    # "Helius history key", "Helius pool key 2".
    word = _KEY_WORD.get(key) or "pool"
    name = f"Helius {word} key" + (f" {pool_n}" if pool_n else "")
    # Where the new key goes, exactly: a pool key is ONE value in a list.
    place = (f"{env} in Railway" if key in HQ.ENV else
             f"key {pool_n} of {HQ.POOL_ENV} in Railway (value {pool_n} "
             f"of the comma-separated list)")
    used_up = flip.get("state") == HQ.EXHAUSTED
    refused = str(flip.get("why") or "").startswith(HQ.REFUSED)
    since, at = flip.get("since"), flip.get("at")

    def clock(ts):
        return kit.clock(int(ts)) if ts else None

    if used_up:
        if pool_n:
            paused = "Paused: nothing yet -- reads moved to the next key"
            also = (f"alerts run on {HQ.ENV[HQ.ALERT]}, history on "
                    f"{HQ.ENV[HQ.BACKFILL]} and the other pool keys")
        elif key == HQ.BACKFILL:
            paused = "Paused: history reads and top-trader walks"
            also = f"alerts and the webhook run on {HQ.ENV[HQ.ALERT]}"
        elif flip.get("dedicated"):
            paused = "Paused: webhook sync, scans, balance reads"
            also = f"history reads run on {HQ.ENV[HQ.BACKFILL]}"
        else:
            paused = "Paused: history reads, walks, webhook sync"
            also = (f"history reads can move to {HQ.ENV[HQ.BACKFILL]}, "
                    f"a key of their own")
        # THE POOL (HELIUS_API_KEYS) takes the reads over: say so, rather
        # than "paused" over a bot still reading on another key.
        pool_ok = [k for k in HQ.configured()
                   if k.startswith(HQ.POOL_PREFIX) and not HQ.blocked(k)]
        if pool_ok:
            paused = (f"Reads moved to the {HQ.POOL_ENV} keys "
                      f"({len(pool_ok)} still reading)")
            also = (f"only the webhook stays on {HQ.ENV[HQ.ALERT]}"
                    if key == HQ.ALERT else also)
        # EVERY HISTORY KEY DOWN: wallet checks have STOPPED, said first.
        try:
            from providers import solana_history as _sh
            history_down = HQ.all_blocked(_sh._key())
        except Exception:                                    # noqa: BLE001
            history_down = False
        if history_down:
            paused = ("STOPPED: every history key is used up -- no wallet "
                      "is being checked until one is refilled")
        return signal(
            c.PROVIDER_QUOTA,
            subject=f"{name} {'refused' if refused else 'used up'}",
            event=flip.get("event"), source="audit/helius_quota.py flip",
            reference_ts=at,
            assessment=(f"Helius said: {flip['why']}" if flip.get("why")
                        else "its credit allowance is used up"),
            metrics={"since": clock(since),
                     "next check": clock(flip.get("next_probe_at"))},
            why=[paused, f"Fix: put a new key in {place}"],
            context={"also": also,
                     "until then": "each call is skipped, not retried; one "
                                   "cheap probe call per cooldown"})
    skipped = flip.get("calls_skipped")
    return signal(
        c.PROVIDER_QUOTA, subject=f"{name} serving again",
        event=flip.get("event"), source="audit/helius_quota.py flip",
        reference_ts=at, assessment="a probe call answered",
        metrics={"used up for": (kit.dur(int(at) - int(since))
                                 if at and since else None),
                 "calls skipped": (f"{int(skipped):,}"
                                   if skipped is not None else None)},
        why=["Resumed: reads and syncs on this key"],
        context={"key": env if key in HQ.ENV else f"{HQ.POOL_ENV} (key {pool_n})"})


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


async def on_helius_quota(flip: dict):
    return await _fire(helius_quota(flip)) if _guard() else None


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
    # These and no more. `TRACKED_WALLET_BUY` stays DECLARED because it
    # can describe the same trade as WHALE_BUY, and section 31 forbids two
    # routes delivering one alert -- that question is settled by a parity
    # test on real traffic, not by adding a producer here. The ones below
    # have NO legacy equivalent, so they are disjoint by construction and
    # cannot duplicate anything.
    c.MULTIPLE_WALLET_BUY: (
        "wallet_alpha_alerts.multiple_wallets",
        "one card when several INDEPENDENT tracked wallets buy a token "
        "inside the confluence window (services/confluence), with each "
        "wallet's USD and the combined size -- never one card per wallet, "
        "and a member's top-up sends nothing new"),
    c.TRACKED_DISTRIBUTION: (
        "wallet_alpha_alerts.distribution",
        "the sell twin: several independent tracked wallets cutting one "
        "token inside the window, as one warning card"),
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
    c.WALLET_ROSTER_UPDATE: (
        "wallet_alpha_alerts.roster_update",
        "the wallets that entered and left the good category since the "
        "last update (services/wallet_roster, decided from stored "
        "verdicts) -- promoted, demoted, and gone QUIET (kept, never "
        "worded as a removal) -- plus a COUNT of wallets newly judged "
        "from scans and plays naming the best worth watching, as ONE "
        "periodic card; a wallet that came and went inside the window is "
        "netted out, and a re-assessment wave after a rules change is "
        "recorded silently, never announced. WALLET_PROMOTED / "
        "WALLET_RETIRED / NEW_WALLET_CANDIDATE stay unwired: those "
        "sections ride this one card"),
    c.WHALE_BUY: ("wallet_alert",
                  "audit/watch.py judges it and data.record.watch_alert "
                  "records it"),
    c.FRESHIE_BUY: ("wallet_alert", "as WHALE_BUY"),
    c.DORMANT_REENTRY: ("wallet_alert", "as WHALE_BUY"),
    # LARGE_SELL was listed here ("a judged sell that earned a card") while
    # no judge produces a 'sell' hit -- a false LIVE. It is in NOT_WIRED.
    c.CONVICTION: ("wallet_alert",
                   "a top-up on a position already held (hit kind 'dca')"),
    # The supervisor's own, unchanged by this pass.
    c.INCIDENT: ("supervisor", "ops/supervisor.py escalation"),
    c.PROVIDER_FAILURE: ("supervisor", "a provider cooldown observation"),
    c.PROVIDER_QUOTA: (
        "helius_quota",
        "a Helius key's allowance flipping to used up (\"max usage "
        "reached\") and back, decided once per flip by audit/helius_quota "
        "and handed over by its ON_FLIP hook -- one card each way, naming "
        "the env var to set, never once per call"),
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
    c.FUNDING_LINEAGE:
        "intel/funding.py is a query layer -- funders_of, chain_to_root, "
        "siblings. It has no threshold and emits no event, so there is no "
        "moment at which a lineage becomes news",
    c.ALPHA_CANDIDATE:
        "services/wallet_intel.py :: alpha is a filtered READ of events "
        "other producers already emit, not a producer of its own. Wiring "
        "it would send the same whale buys and promotions a second time "
        "under another name",
    c.SMART_MONEY_LIKE:
        "no producer at all, and Nansen is off (NANSEN_ENABLED unset). A "
        "label is not a verdict and this layer will not turn one into one",
    # Listed WIRED to `wallet_alpha_alerts.milestone` for releases while
    # nothing in production called it -- a false LIVE claim, found when a
    # tracked buy went ~12x unremarked. The rung reaches the rooms that got
    # the buy card instead, as a reply under it, per room and per entry
    # (`services/tracked_outcomes.multiples_pass`), which this per-TOKEN
    # home-room category cannot express. `milestone` itself was deleted on
    # the 2026-10-09 brief, so nothing can send this category any more.
    c.TOKEN_MILESTONE:
        "no producer: wallet_alpha_alerts.milestone, its only sender, never "
        "had a production caller and was deleted (2026-10-09). A tracked "
        "entry's 2x/3x/5x... goes to the rooms that got its buy card as a "
        "reply (services/tracked_outcomes.multiples_pass), not through this "
        "category",
    c.WINNER_DISCOVERED:
        "as TOKEN_MILESTONE: the 10x/20x rungs reach the rooms that got the "
        "buy card as replies (services/tracked_outcomes.multiples_pass); "
        "nothing dispatches this category",
    # The same false LIVE, found by the 2026-10-09 dead-code pass: these
    # three were WIRED to `wallet_alpha_alerts.early_buyers` / `lifecycle`,
    # which nothing in production ever called, and both were deleted.
    c.EARLY_BUYER_DISCOVERED:
        "no producer: wallet_alpha_alerts.early_buyers, its only sender, "
        "never had a production caller and was deleted (2026-10-09). A "
        "winner's early buyers are recorded by wallet_import.excavation_pass "
        "and the repeat ones are triaged on the Candidates page, never sent",
    c.WALLET_PROMOTED:
        "no producer: wallet_alpha_alerts.lifecycle, its only sender, never "
        "had a production caller and was deleted (2026-10-09). "
        "watch_evaluator.evaluate_probation writes each decision, with its "
        "why, to the wallet's lifecycle in the store; nothing announces it",
    c.WALLET_RETIRED:
        "as WALLET_PROMOTED: the retirement is written to the wallet's "
        "lifecycle, with its why, and nothing announces it",
    # Listed WIRED to `wallet_alert` ("a judged sell that earned a card")
    # while nothing could reach it: `wallet_alert` maps a hit of kind
    # 'sell' here, and no judge makes one.
    c.LARGE_SELL:
        "no producer: wallet_alert maps a hit of kind 'sell' here, but no "
        "judge produces one -- audit/watch.py emits only 'major' and 'dca' "
        "hits to data.record.watch_alert. A tracked wallet's sell reaches "
        "its owner as the tracked sell card (alerts.sell_card), not through "
        "this category",
    c.NEW_WALLET_CANDIDATE:
        "deliberate (.396). Candidates are reviewed on the dashboard's "
        "Candidates page -- Track or Reject -- and never sent to Telegram: "
        "the end-of-pass announcer posted a card for every pending "
        "candidate, and the home group read it as spam",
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
    # 19 signals had reached the routing layer in the same 24 hours: some
    # producers dispatch WITHOUT going through `watch_events` (then the
    # engine sink and the scan assessor, both since retired), so an empty
    # first stage says nothing about the rest.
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

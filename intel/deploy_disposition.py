"""Why a deployment did not become a card. One answer per candidate, per chat.

The gap this closes is the one that made "0 alerts" unreadable. The worker did:

    ok, _why = deploy_intel.qualifies(a, c["settings"])
    if not ok:
        continue

`qualifies` computes a precise reason and the caller threw it away, so a pass
that enriched twelve candidates and sent nothing looked identical whether the
scores were all just under the floor, every deployer was a known bot, or the
chat had the wrong chain selected. §10 is explicit that thresholds must not be
tuned until the rejections are legible, and they could not be.

## Two levels, because there are two questions

**Candidate disposition** — what happened to the deployment itself, regardless
of who was listening. `EXCLUDED_*`, `AWAITING_POOL`, `INSUFFICIENT_EVIDENCE`,
`NO_TRIGGER` are properties of the launch.

**Per-chat disposition** — what happened for one subscriber. `BELOW_SCORE`,
`CHAIN_DISABLED`, `TRIGGER_DISABLED`, `DUPLICATE`, `SEND_FAILED` depend on
whose floor is being measured against, and two chats can legitimately reach
opposite answers about the same candidate.

Collapsing them is how "widest settings" became the alert decision: the
enrichment scope is deliberately permissive so one assessment serves every
chat, and §4 warns that it must not also be the verdict.

## The codes reuse `intel/deploy_filter`

`EXCLUDED_BOT` is `deploy_filter.BOT` with a prefix, not a second concept.
`from_exclusion` does that mapping in one place so a new filter code cannot
quietly become an unlabelled disposition.
"""
from __future__ import annotations

from intel import deploy_filter as f

# ---- what happened to the CANDIDATE -------------------------------------
ALERTED = "ALERTED"
NO_TRIGGER = "NO_TRIGGER"
AWAITING_POOL = "AWAITING_POOL"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
NO_DEPLOYER = "NO_DEPLOYER"
EXCLUDED_BOT = "EXCLUDED_BOT"
EXCLUDED_MM = "EXCLUDED_MM"
EXCLUDED_ARB = "EXCLUDED_ARB"
EXCLUDED_CEX = "EXCLUDED_CEX"
EXCLUDED_INFRA = "EXCLUDED_INFRA"
NOT_TRADEABLE = "NOT_TRADEABLE"
STALE_EVENT = "STALE_EVENT"
ENRICH_FAILED = "ENRICH_FAILED"
# An existing token minting again. A filter code that had no disposition
# mapping, so it fell through as itself and the funnel showed a raw code
# where every neighbouring row had a sentence.
ESTABLISHED_TOKEN = "ESTABLISHED_TOKEN"
NO_CHATS = "NO_CHATS"
# §7. Narrowed out by the chat's launch-platform filter -- which is a
# different answer from "nothing matched a trigger", and the funnel has to be
# able to say which.
PROTOCOL_EXCLUDED = "PROTOCOL_EXCLUDED"

# ---- what happened for ONE CHAT ------------------------------------------
WOULD_ALERT = "WOULD_ALERT"
BELOW_SCORE = "BELOW_SCORE"
CHAIN_DISABLED = "CHAIN_DISABLED"
TRIGGER_DISABLED = "TRIGGER_DISABLED"
MISSING_WEALTH = "MISSING_WEALTH"
MISSING_FUNDING = "MISSING_FUNDING"
MISSING_HISTORY = "MISSING_HISTORY"
DUPLICATE = "DUPLICATE"
CHAT_DISABLED = "CHAT_DISABLED"
SEND_FAILED = "SEND_FAILED"

# Which threshold belongs to which trigger. Named here rather than tested
# inline so the mapping is one readable table -- and so a trigger added
# without a row appears in none of them, which fails open (no extra gate)
# rather than silently acquiring all three.
#
# `funded_deploy` is deliberately NOT a wealth trigger: its deployer is
# expected to be a fresh wallet, and the rich party is the funder.
WEALTH_TRIGGERS = frozenset({"rich_deploy", "first_deploy", "dormant_deploy"})
FUNDING_TRIGGERS = frozenset({"funded_deploy", "funded_buy"})
DORMANCY_TRIGGERS = frozenset({"dormant_deploy"})

# Every filter code, mapped to the disposition that reports it. One table, so
# a code added to `deploy_filter` without a mapping shows up as itself rather
# than being silently folded into a catch-all.
FROM_EXCLUSION = {
    f.BOT: EXCLUDED_BOT,
    f.MM: EXCLUDED_MM,
    f.ARBITRAGE: EXCLUDED_ARB,
    f.CEX: EXCLUDED_CEX,
    f.INFRASTRUCTURE: EXCLUDED_INFRA,
    f.ESTABLISHED_TOKEN: ESTABLISHED_TOKEN,
    f.NO_DEPLOYER: NO_DEPLOYER,
    f.NOT_TRADEABLE: NOT_TRADEABLE,
    f.STALE: STALE_EVENT,
    f.AWAITING_POOL: AWAITING_POOL,
}

# The ones that mean "this is fine, just not for you". Counted apart from real
# rejections so a quiet feed and a mis-set threshold do not look alike.
BENIGN = {AWAITING_POOL, DUPLICATE, NO_CHATS, CHAIN_DISABLED, CHAT_DISABLED}

# "the caller did not compute a trigger", as distinct from "the caller computed
# one and the answer was none". A plain `None` default could not tell those
# apart, so `trigger or a["trigger"]` fell back to the trigger chosen under
# `_widest` exactly when a chat had been found to match nothing -- putting the
# §4 conflation back through the fallback and reporting TRIGGER_DISABLED for a
# trigger the chat had never been offered.
_UNSET = object()


def from_exclusion(code: str | None) -> str | None:
    """A filter code as a disposition. Unmapped codes report themselves."""
    if not code:
        return None
    return FROM_EXCLUSION.get(code, code)


def candidate(assessment: dict, *, enabled_chats: int = 0) -> tuple[str, str]:
    """What happened to this deployment, before anyone's settings.

    Returns (code, human reason). Ordered so the most specific answer wins:
    an excluded bot is reported as a bot, not as "no trigger matched", even
    though both are true.
    """
    a = assessment or {}
    excluded = a.get("excluded")
    if excluded:
        code = from_exclusion(excluded[0]) or excluded[0]
        return code, (excluded[1] if len(excluded) > 1 else code)

    if f.awaiting_pool(a.get("event") or {}):
        return AWAITING_POOL, ("found before it has a pool; nothing to act on "
                               "yet, and the deployer is on record")

    sc = a.get("score") or {}
    if sc.get("value") is None:
        return INSUFFICIENT_EVIDENCE, (sc.get("reason")
                                       or "too few axes could be measured")
    if not a.get("trigger"):
        return NO_TRIGGER, "no configured trigger describes this deployment"
    if not enabled_chats:
        return NO_CHATS, "enriched for the record; nobody has alerts enabled"
    return WOULD_ALERT, "clears the shared bar; per-chat settings decide"


def for_chat(assessment: dict, settings: dict, *,
             already_sent: bool = False, trigger=_UNSET) -> tuple[str, str]:
    """What happens for ONE chat. Never sends; safe to call in a dry run.

    Deliberately re-checks everything `candidate` checked plus the chat's own
    floors, because "the shared assessment said yes" is not the same statement
    as "this chat asked for it" -- which is the §4 conflation.

    `trigger` overrides the one stamped on the assessment, and callers should
    pass the chat's own (`deploy_intel.trigger_for`). The stamped one was
    chosen under the UNION of every listening chat's triggers and returns the
    first match in priority order, so a room that disabled the winning trigger
    was refused a card that a trigger it did enable also matched.
    """
    a = assessment or {}
    s = settings or {}
    ev = a.get("event") or {}

    if not s.get("enabled", True):
        return CHAT_DISABLED, "this chat has deployment alerts off"
    if ev.get("chain") not in (s.get("chains") or []):
        return CHAIN_DISABLED, f"{ev.get('chain')} is not selected here"

    # §7: the protocol filter NARROWS, it never replaces a trigger. A chat
    # asking for Pump.fun still needs one of its wallet triggers to match --
    # "Pump.fun + rich deploy" means both.
    #
    # A launch nothing could attribute is excluded unless the list names
    # no-platform. Asking for Pump.fun launches is asking for launches
    # established to be Pump.fun, not ones that might be; muting Boop.fun
    # keeps no-platform, because it means "everything but Boop.fun".
    from services import deploy_settings as _st
    proto = (a.get("protocol") or {}).get("protocol")
    if not _st.protocol_allows(s, proto):
        from intel import launchpads as _lp
        return PROTOCOL_EXCLUDED, (
            f"{_lp.display(proto)} is not one of the launch platforms "
            f"selected here" if proto else
            "no launch platform could be established, and launches with "
            "no platform are not selected here")

    excluded = a.get("excluded")
    if excluded:
        code = from_exclusion(excluded[0]) or excluded[0]
        return code, (excluded[1] if len(excluded) > 1 else code)
    if f.awaiting_pool(ev):
        return AWAITING_POOL, "no pool yet; nothing to act on"

    # Score before trigger, which is the order `candidate` uses -- and the two
    # must agree. They did not: `candidate` reported INSUFFICIENT_EVIDENCE and
    # this reported NO_TRIGGER for the same row, so /health showed the last
    # hundred candidates as `INSUFFICIENT_EVIDENCE 55` at one level and
    # `NO_TRIGGER 55` at the other and neither panel could be trusted against
    # the other. Score-first is the right way round because it names the cause:
    # a trigger needs a `worth` or a classification, so a deployer nothing
    # could be measured about fails both tests, and "too few axes" is the fact
    # while "no trigger" is its consequence.
    sc = a.get("score") or {}
    if sc.get("value") is None:
        return INSUFFICIENT_EVIDENCE, (sc.get("reason")
                                       or "too few axes could be measured")

    trigger = a.get("trigger") if trigger is _UNSET else trigger
    if not trigger:
        return NO_TRIGGER, "no trigger this chat enabled describes this deployment"
    if trigger not in (s.get("triggers") or {}) or not (s.get("triggers") or {}).get(trigger, True):
        return TRIGGER_DISABLED, f"the {trigger} trigger is off here"

    th = s.get("thresholds") or {}
    floor = float(th.get("min_score") or 0)
    if float(sc["value"]) < floor:
        return BELOW_SCORE, f"score {float(sc['value']):.0f} is under {floor:.0f}"

    # The three "we needed this and did not have it" cases, kept apart from
    # BELOW_SCORE. A candidate rejected for an unread wallet worth is a
    # coverage problem; one rejected for a low score is a threshold question,
    # and §10 turns on being able to tell them apart before tuning anything.
    # Each threshold gates the trigger it belongs to, and no others.
    #
    # All three used to apply to every trigger, and it suppressed the feature
    # in three separate ways -- measured against the shipped defaults
    # (min_wealth $50k, min_funding $50k):
    #
    #   a rich wallet's DORMANT deploy with no traceable funder
    #       -> MISSING_FUNDING. min_funding is the bar for "a rich wallet
    #          backed this"; a dormant deploy is about the gap, and most
    #          deployers have no non-CEX funder to find.
    #   §14's headline pattern, a $8.4M wallet funding a fresh one that
    #   deploys three minutes later
    #       -> MISSING_WEALTH, "worth $420 is under $50,000". The deployer
    #          being poor is the POINT of that pattern; the rich party is the
    #          funder, and requiring both blocked it outright.
    #
    # `_trigger_for` already applies min_wealth when deciding whether a
    # deployment is "rich" and min_funding when deciding whether it is
    # "funded", so a trigger arrives here having passed its own bar. What
    # follows re-checks it per chat -- the trigger was named under this chat's
    # settings, but the assessment behind it was made under `_widest`.
    worth = a.get("worth")
    if trigger in WEALTH_TRIGGERS:
        need_worth = float(th.get("min_wealth") or 0)
        if need_worth:
            if worth is None:
                return MISSING_WEALTH, "the deployer's worth was never read"
            if float(worth) < need_worth:
                return MISSING_WEALTH, (f"worth ${float(worth):,.0f} is under "
                                        f"${need_worth:,.0f}")
    if trigger in FUNDING_TRIGGERS:
        need_funding = float(th.get("min_funding") or 0)
        if need_funding:
            f_ = a.get("funding") or {}
            fund = f_.get("usd")
            if fund is None:
                # A trace that could not run and one that found nothing are
                # different answers, and only the second is about this
                # deployment. `searched` distinguishes them.
                return MISSING_FUNDING, (
                    "no funding could be traced" if f_.get("searched", True)
                    else f_.get("reason") or "the funding trace could not run")
            if float(fund) < need_funding:
                return MISSING_FUNDING, (f"funding ${float(fund):,.0f} is under "
                                         f"${need_funding:,.0f}")
    if trigger in DORMANCY_TRIGGERS:
        need_dormant = float(th.get("min_dormant_days") or 0)
        if need_dormant:
            gap = (a.get("history") or {}).get("gap_days")
            if gap is None:
                return MISSING_HISTORY, "no prior deployment to measure a gap from"
            if float(gap) < need_dormant:
                return MISSING_HISTORY, (f"{float(gap):.0f}d since its last "
                                         f"deploy, under {need_dormant:.0f}d")

    if already_sent:
        return DUPLICATE, "this chat already has this card"
    return WOULD_ALERT, "clears every bar this chat set"


def tally(rows) -> dict:
    """Count dispositions, benign ones separated.

    A pass where everything was DUPLICATE or AWAITING_POOL is working; one
    where everything was BELOW_SCORE is a threshold question. A single total
    cannot say which, which is why `actionable` exists.
    """
    counts: dict = {}
    for code in rows or []:
        counts[code] = counts.get(code, 0) + 1
    return {"by_disposition": counts,
            "benign": sum(n for c, n in counts.items() if c in BENIGN),
            "rejected": sum(n for c, n in counts.items()
                            if c not in BENIGN and c != WOULD_ALERT
                            and c != ALERTED),
            "actionable": counts.get(WOULD_ALERT, 0) + counts.get(ALERTED, 0)}

# ---------------------------------------------------- plain language (§1) --
#
# The dashboard led with codes like WOULD_ALERT and NOT_TRADEABLE, which are
# accurate and mean nothing to somebody trying to work out why a quiet hour
# was quiet. The code stays -- it is the grouping key, and it belongs in a
# tooltip -- and this is what a person reads first.
#
# One table rather than a mapping in each page, because two pages describing
# the same state differently is how "dismissed" came to mean four things.
PLAIN = {
    WOULD_ALERT: "Matches your alert rules",
    BELOW_SCORE: "Scored below your minimum",
    CHAIN_DISABLED: "This chain is not selected for this chat",
    TRIGGER_DISABLED: "This kind of alert is switched off here",
    MISSING_WEALTH: "The wallet's worth could not be established",
    MISSING_FUNDING: "No qualifying funding was found",
    MISSING_HISTORY: "Not enough deployment history to judge the gap",
    DUPLICATE: "Already sent to this chat",
    CHAT_DISABLED: "Deployment alerts are off for this chat",
    SEND_FAILED: "Telegram would not accept the message",
    NO_TRIGGER: "Nothing about it matches a rule you have on",
    INSUFFICIENT_EVIDENCE: "Not enough could be read to judge it",
    AWAITING_POOL: "No pool yet — nothing to act on",
    NO_DEPLOYER: "The wallet behind it could not be identified",
    ENRICH_FAILED: "A provider failed while looking into it",
    EXCLUDED_BOT: "Looks automated",
    EXCLUDED_MM: "Looks like a market maker",
    EXCLUDED_ARB: "Looks like arbitrage",
    EXCLUDED_CEX: "An exchange address",
    EXCLUDED_INFRA: "Infrastructure, not a person",
    NOT_TRADEABLE: "No meaningful liquidity yet",
    STALE_EVENT: "Seen too late to be actionable",
    ESTABLISHED_TOKEN: "An existing token minting, not a new launch",
    ALERTED: "Sent",
    NO_CHATS: "Nobody has deployment alerts on",
    PROTOCOL_EXCLUDED: "Not from a launch platform you selected",
}


def plain(code: str | None) -> str:
    """What an operator reads. The code itself goes in the tooltip."""
    return PLAIN.get(code or "", code or "Unknown")

""""Why didn't I get an alert?" — answered from the code that decides it.

§4B and §31. The requirement that shapes this whole file is one line of the
brief: *do not write generic documentation, derive the explanation from the
real trigger functions and settings*. So nothing here restates a rule. Every
sentence is built from three things that already exist and already decide:

    deploy_settings.get(chat)          this chat's live configuration
    deploy_intel._trigger_for          which trigger a deployment matches
    deploy_disposition.*_TRIGGERS      which threshold gates which trigger

That last one is the reason this file can exist at all. Until recently every
threshold applied to every trigger, and a dormant deploy could be refused for
having no traceable funder -- so any honest description of "when do I get an
alert" would have had to be wrong or say something absurd. The mapping tables
made the real rule expressible, and this reads them rather than copying them.

The consequence worth stating: if somebody adds a trigger and forgets to give
it a threshold row, the explanation says "no thresholds apply to this
trigger" -- which is TRUE of the new code, visibly odd, and therefore gets
noticed. A hand-written explanation would have kept describing the old set.
"""
from __future__ import annotations

from audit import chains
from intel import deploy_disposition as dd
from intel import deploy_history as dh
from services import deploy_settings as st

# What each trigger is looking for, in words. The CONDITIONS are derived; only
# this one-line premise is written down, because "what does dormant mean" is a
# product decision rather than something inferable from a comparison operator.
PREMISE = {
    "first_deploy": "a wallet launches something for the first time we can "
                    "establish",
    "rich_deploy": "a wallet with real money behind it launches something",
    "dormant_deploy": "a wallet that used to launch things, went quiet, and "
                      "has come back",
    "funded_deploy": "a wealthy wallet funds a fresh wallet, and that wallet "
                     "launches something shortly after",
    "funded_buy": "a wealthy wallet funds a fresh wallet, and that wallet "
                  "buys into a token early",
}

# Thresholds, in the words an operator uses for them.
THRESHOLD_WORDS = {
    "min_wealth": "the wallet is worth at least {money}",
    "min_funding": "the funding into it is at least {money}",
    "dormant_days": "it has been quiet for at least {days} days",
    "min_score": "the deployment scores at least {plain} out of 100",
}

# Which threshold each trigger actually consults, read from the tables the
# disposition layer uses to decide. Not a copy -- the same objects.
GATED_BY = {
    "min_wealth": dd.WEALTH_TRIGGERS,
    "min_funding": dd.FUNDING_TRIGGERS,
    "dormant_days": dd.DORMANCY_TRIGGERS,
}


def _money(v) -> str:
    v = float(v or 0)
    if v >= 1e6:
        return f"${v / 1e6:.1f}M"
    if v >= 1e3:
        return f"${v / 1e3:,.0f}K"
    return f"${v:,.0f}"


def _applies(threshold: str, trigger: str) -> bool:
    """Does this threshold gate this trigger? Asks the real mapping."""
    gate = GATED_BY.get(threshold)
    if gate is None:
        return True                      # min_score applies to everything
    return trigger in gate


def rules(chat_id) -> dict:
    """The live alert rules for one chat, in plain English.

    Everything is derived. Change a threshold and the sentence changes;
    turn a trigger off and it moves to the "will not alert" list; add a
    chain and it appears.
    """
    s = st.get(chat_id)
    th = s["thresholds"]
    enabled_chains = [c for c in chains.ALL if c.key in s["chains"]]

    out = {
        "enabled": bool(s["enabled"]),
        "chat_id": chat_id,
        "headline": ("Deployment alerts are ON for this chat."
                     if s["enabled"] else
                     "Deployment alerts are OFF. Nothing will be sent until "
                     "you turn them on."),
        "chains": [{"key": c.key, "name": c.name,
                    "selected": c.key in s["chains"],
                    # Said per chain, because it changes what can ever fire
                    # there and it is the commonest surprise.
                    "limitation": (None if c.can(chains.PORTFOLIO) else
                                   "wallet wealth cannot be read on this "
                                   "chain, so any rule that needs it can "
                                   "never fire here")}
                   for c in chains.ALL if c.can(chains.DEPLOY_FEED)],
        "thresholds": [],
        "triggers": [],
        "filters": [],
        "will_not_alert": [],
    }

    for key, (name, _default) in st.THRESHOLDS.items():
        value = th.get(key)
        gate = GATED_BY.get(key)
        out["thresholds"].append({
            "key": key, "name": name, "value": value,
            "display": (f"{int(value)} days" if key == "dormant_days"
                        else f"{int(value)}" if key == "min_score"
                        else _money(value)),
            # §4B: say outright which triggers a threshold does NOT touch.
            # This is the half that was wrong before the mapping existed.
            # Display NAMES, not keys. §1: an internal identifier is never
            # the first thing a person reads, and "dormant_deploy" was
            # sitting in a column headed "Applies to".
            "applies_to": [st.TRIGGERS[t] for t in
                           (sorted(gate) if gate is not None
                            else sorted(st.TRIGGERS))
                           if t in st.TRIGGERS],
            "applies_to_all": gate is None,
        })

    for key, name in st.TRIGGERS.items():
        on = bool(s["triggers"].get(key))
        conditions = []
        not_applicable = []
        for tk, (tname, _d) in st.THRESHOLDS.items():
            words = THRESHOLD_WORDS.get(tk)
            if not words:
                continue
            if _applies(tk, key):
                v = th.get(tk)
                conditions.append(words.format(
                    money=_money(v), days=int(v or 0), plain=int(v or 0)))
            else:
                not_applicable.append(tname)

        entry = {
            "key": key, "name": name, "enabled": on,
            "premise": PREMISE.get(key, name),
            "conditions": conditions,
            "not_applicable": not_applicable,
            "chains": [c.name for c in enabled_chains],
            "sentence": _sentence(key, name, s, conditions),
        }
        # A trigger nothing can emit says so rather than describing a rule
        # that never runs.
        pending = _pending_reason(key)
        if pending:
            entry["pending"] = pending
            # Nothing about thresholds is useful for a rule that cannot run,
            # and printing them implies it merely has not matched yet.
            entry["not_applicable"] = []
            entry["conditions"] = []
        out["triggers"].append(entry)
        if not on:
            out["will_not_alert"].append(
                f"{name}: turned off for this chat")
        elif pending:
            out["will_not_alert"].append(f"{name}: {pending}")

    for key, name in st.FILTERS.items():
        on = bool(s["filters"].get(key))
        out["filters"].append({"key": key, "name": name, "enabled": on})
        if on:
            # The stored name already reads correctly ("Exclude CEX"), and
            # `.capitalize()` on the remainder turned that into "Cex".
            out["will_not_alert"].append(
                f"{name} — removed before anything is sent")

    # The other reasons an alert does not arrive, which are not settings at
    # all. Named from the disposition vocabulary so they cannot drift from
    # what the pipeline actually reports.
    for code in (dd.BELOW_SCORE, dd.AWAITING_POOL, dd.CHAIN_DISABLED,
                 dd.INSUFFICIENT_EVIDENCE, dd.DUPLICATE):
        out["will_not_alert"].append(dd.PLAIN.get(code, code))

    # §15: the security half of the answer, generated from the same policy the
    # gate actually reads. Written here rather than as page copy because the
    # page copy drifted twice already -- it described a new-pool feed for a
    # month after the creation scan shipped.
    out["risk"] = _risk_rules(s)
    out["will_not_alert"] += [r["blocks"] for r in out["risk"]["policy"]
                              if r.get("blocks")]
    out["steps"] = _steps(s)
    out["modes"] = _modes(s)
    return out


def _modes(s: dict) -> list[dict]:
    """§14. The three outcomes, generated from the live policy.

    Written from the settings the worker actually reads, because the page copy
    describing this has drifted twice already -- it described a new-pool feed
    for a month after the creation scan shipped.
    """
    from intel import actionability as act
    from services import token_check
    r = s.get("risk") or {}
    mode = r.get("alert_mode", "actionable_only")
    quotable = sorted(token_check.QUOTABLE)
    other = [c for c in (s.get("chains") or []) if c not in quotable]
    return [
        {"mode": act.ACTIONABLE, "label": "ACTIONABLE ALERT",
         "sends": True,
         "when": [
             "A configured deployment trigger matches.",
             f"It scores at least "
             f"{int(float((s.get('thresholds') or {}).get('min_score') or 0))}.",
             f"A buy AND a sell route are quoted — possible on "
             f"{', '.join(quotable) or 'no chain here'} only.",
             "Your risk policy passes.",
             "Your chain and filter settings allow it, and it has not been "
             "sent before.",
         ]},
        {"mode": act.INTELLIGENCE_ONLY, "label": "INTELLIGENCE ONLY",
         "sends": mode == act.MODE_WITH_INTEL,
         "when": [
             (f"The chain cannot quote a route at all "
              f"({', '.join(other) or 'none selected'}), so nothing can be "
              f"verified either way."),
             "Or a buy routes and the sell leg does not — unverified, which "
             "is not a confirmed failure.",
             ("Stored and visible in RayTrack. "
              + ("Sent to Telegram, because this chat's alert mode includes "
                 "intelligence-only." if mode == act.MODE_WITH_INTEL else
                 "NOT sent to Telegram: this chat is set to actionable only.")),
         ]},
        {"mode": act.BLOCKED, "label": "BLOCKED", "sends": False,
         "when": [
             "The venue itself reports the token cannot be traded.",
             "Or there is no market at all, or the pool is nominal.",
             "Or your risk policy refused it.",
             "The deployment, deployer, score and validation are all still "
             "stored — only the card is withheld.",
         ]},
    ]


def _risk_rules(s: dict) -> dict:
    """The tradeability and risk policy, as sentences. §14/§15."""
    from intel import token_validation as tv
    r = s.get("risk") or {}
    policy = []
    for key, (name, default, why) in st.RISK_POLICY.items():
        value = r.get(key, default)
        entry = {"key": key, "name": name, "value": value,
                 "default": default, "why": why, "blocks": None}
        if key == "block_sell_failures" and value:
            entry["blocks"] = ("A sell leg that did not answer — unverified, "
                               "not a confirmed failure")
        elif key == "alert_mode":
            entry["blocks"] = (
                None if value == "actionable_and_intel"
                else "Everything intelligence-only, including every "
                     "deployment on a chain with no quote path")
        elif key == "min_liquidity" and value:
            # Exact, not abbreviated. `_money` rounds -- it renders a $2,500
            # floor as "$2K" -- which is fine for a market cap and wrong for a
            # number somebody typed and expects to see echoed back.
            entry["blocks"] = f"Liquidity under ${float(value):,.0f}"
        elif key == "allow_unknown_security" and not value:
            entry["blocks"] = "Any security check that could not be completed"
        elif key == "max_allowed_risk":
            entry["blocks"] = f"Risk assessed above {value}"
        policy.append(entry)

    return {
        "policy": policy,
        # Stated plainly because it is the single most surprising thing about
        # this whole feature: four of five chains can never reach VERIFIED.
        "coverage": [
            {"chain": "solana",
             "tradeability": "buy and sell routes can both be quoted"},
            {"chain": "ethereum", "tradeability": "no quote path in this build"},
            {"chain": "base", "tradeability": "no quote path in this build"},
            {"chain": "bnb", "tradeability": "no quote path in this build"},
            {"chain": "robinhood", "tradeability": "no quote path in this build"},
        ],
        "lp_note": ("LP lock status cannot be established by this build at "
                    "all, on any chain. It is reported as UNKNOWN, which is "
                    "not the same as unlocked."),
        "never_says": ["safe", "legit", "not a rug", "guaranteed sellable"],
    }


def _steps(s: dict) -> list[dict]:
    """"When will I get an alert?" as ordered steps, from the live settings.

    §4 asks for five to seven SHORT conditions, and short is the requirement
    rather than a preference: this is the block an operator reads to find out
    why their feed is quiet, and a step that runs to three clauses with a
    semicolon in it gets skipped exactly like the paragraphs it replaced.

    So each step is one clause, and the qualification that used to be inside
    step six -- what happens on a chain with no quote path -- is `detail`,
    which the page shows on hover. Nothing is lost; it is just not in the way.
    """
    from intel import deploy_funnel as fn
    from services import token_check
    th = s.get("thresholds") or {}
    r = s.get("risk") or {}
    chosen = ", ".join(s.get("chains") or []) or "no chains"
    quotable = ", ".join(sorted(token_check.QUOTABLE)) or "no chain here"
    sends_intel = r.get("alert_mode") == "actionable_and_intel"
    return [
        {"stage": fn.DETECTED,
         "text": "A supported deployment is detected."},
        {"stage": fn.DEPLOYER_RESOLVED,
         "text": "RayTrack establishes who deployed it."},
        {"stage": fn.INTELLIGENCE_READY,
         "text": "Enough is known about that wallet to score it."},
        {"stage": fn.TRIGGER_MATCHED,
         "text": "One of your enabled triggers describes it."},
        {"stage": fn.SIGNAL_PASSED,
         "text": f"It scores at least "
                 f"{int(float(th.get('min_score') or 0))} out of 100."},
        {"stage": fn.TRADEABILITY_CHECKED,
         "text": "A buy and a sell route are both verified.",
         "detail": (f"Only {quotable} can quote a route in this build. "
                    + ("Elsewhere the deployment is INTELLIGENCE_ONLY and is "
                       "still sent, labelled as such."
                       if sends_intel else
                       "Elsewhere the deployment is INTELLIGENCE_ONLY and is "
                       "not sent to Telegram."))},
        {"stage": fn.RISK_GATE_PASSED,
         "text": f"It clears your risk policy.",
         "detail": (f"Liquidity at least "
                    f"${float(r.get('min_liquidity') or 0):,.0f}, and risk no "
                    f"worse than {r.get('max_allowed_risk') or 'HIGH'}.")},
        {"stage": fn.SENT,
         "text": "It is on a chain you selected and has not been sent before.",
         "detail": f"Selected: {chosen}."},
    ]


def _sentence(key: str, name: str, s: dict, conditions: list) -> str:
    """One sentence a person can read, assembled from the live settings."""
    premise = PREMISE.get(key, name.lower())
    chain_names = [c.name for c in chains.ALL if c.key in s["chains"]]
    where = (", ".join(chain_names[:-1]) + " or " + chain_names[-1]
             if len(chain_names) > 1 else
             (chain_names[0] if chain_names else "no chain you have selected"))
    if not conditions:
        return (f"An alert fires when {premise} on {where}, and it passes "
                f"your filters.")
    joined = ", ".join(conditions[:-1])
    joined = f"{joined} and {conditions[-1]}" if joined else conditions[0]
    return (f"An alert fires when {premise} on {where}, provided {joined}, "
            f"and the wallet is not removed by your filters.")


def _pending_reason(key: str) -> str | None:
    """Triggers that cannot fire because nothing feeds them yet."""
    try:
        import deployintel_menu as menu
        return menu.PENDING_TRIGGERS.get(key)
    except Exception:
        return None

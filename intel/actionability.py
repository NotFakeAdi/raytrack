"""Is this something to act on, something to keep, or something to refuse?

§5. A third question, and it is not any of the three that came before it.

    DEPLOYMENT SIGNAL   how interesting the deployer is
    TRADEABILITY        whether a route was established
    RISK                what is wrong with the token
    ACTIONABILITY       what RayTrack is telling you to DO about it   <- here

The gap this closes is the one that produced `SIGNAL 98 · TRADEABLE: not
checked · RISK: not_checked` as a normal Telegram card. Every one of those
fields was accurate. Together they told an operator nothing about whether to
act, and the card's shape -- identical to a fully verified one -- implied they
should.

## Capability-aware, because four of five chains cannot answer

Only Solana has a quote path in this build. A policy of "require verified
tradeability" applied uniformly would silence Ethereum, Base, BNB and
Robinhood completely and look like a broken feed; a policy of "warn and send
anyway" is what produced the card above. So the rule is neither:

    chain CAN verify   -> verification is REQUIRED for an actionable alert
    chain CANNOT       -> the deployment is INTELLIGENCE_ONLY, and says so

An unsupported chain is never called tradeable and never called untradeable.
It is called unverifiable, which is the true thing.

## INTELLIGENCE_ONLY is a delivery decision, never a storage one

§6. A blocked or intelligence-only verdict changes what is SENT. It never
changes what is kept: the deployment, the deployer, the score, the history,
the funding, the validation and the risk are all written before this function
is ever called, and nothing here deletes any of it. A $10M deployer whose
token cannot be quoted is a valuable record and a bad trade recommendation,
and those two facts do not conflict.
"""
from __future__ import annotations

from intel import token_validation as tv

ACTIONABLE = "ACTIONABLE"
INTELLIGENCE_ONLY = "INTELLIGENCE_ONLY"
BLOCKED = "BLOCKED"

MEANING = {
    ACTIONABLE: "a route was verified and the risk policy passed",
    INTELLIGENCE_ONLY: "worth recording, not something to act on",
    BLOCKED: "a confirmed condition or your policy refused it",
}

# What the card leads with. Deliberately not a tick for INTELLIGENCE_ONLY:
# §9 forbids green success styling for anything unverified.
BADGE = {
    ACTIONABLE: "✅ ACTIONABLE",
    INTELLIGENCE_ONLY: "\U0001f4d3 INTELLIGENCE ONLY",
    BLOCKED: "⛔ BLOCKED",
}

# Which chains can establish a route at all. Read from the checker rather than
# restated, so a chain that gains a quote path gains actionability without an
# edit here -- and cannot be claimed to have one it does not.
def can_verify(chain: str | None) -> bool:
    from services import token_check
    return token_check.can_quote(chain)


# §13. Two modes, and the default is the conservative one.
MODE_ACTIONABLE_ONLY = "actionable_only"
MODE_WITH_INTEL = "actionable_and_intel"
MODES = {
    MODE_ACTIONABLE_ONLY: "Actionable only",
    MODE_WITH_INTEL: "Actionable + intelligence-only",
}


def decide(validation: dict | None, risk: dict | None, settings: dict,
           *, chain: str | None = None, gate_ok: bool = True,
           gate_code: str = "", gate_why: str = "") -> tuple[str, str, str]:
    """(mode, code, why) for one candidate against one chat's policy.

    `gate_ok` is `deploy_risk.gate`'s verdict, passed in rather than recomputed
    so there is exactly one place that decides risk and exactly one that
    decides delivery.
    """
    v = validation or tv.empty(chain)
    s = settings or {}
    state = (v.get("tradeability") or {}).get("state")
    chain = chain or v.get("chain")

    # The chat's OWN policy refusing is a refusal, on any chain and in any
    # mode -- and it is checked before the capability question, because it is
    # the more specific answer. A chat that set a $1M liquidity floor and got
    # a $25k token should be told THAT, not "this chain cannot quote routes";
    # both are true and only one of them is why the card was withheld.
    if not gate_ok:
        return BLOCKED, gate_code or "BLOCKED_RISK", gate_why

    if not can_verify(chain):
        # §4: no quote path exists here, so nothing may be presented as a
        # trade. Not blocked -- the deployment is real and the deployer may be
        # extraordinary -- but not actionable either.
        return (INTELLIGENCE_ONLY, "INTEL_CHAIN_CANNOT_VERIFY",
                f"{chain} has no quote path in this build, so a route cannot "
                f"be established either way")

    # From here the chain CAN answer, so an unverified result is a real gap
    # rather than a missing capability, and §2 says require it.
    if state in tv.FULLY_VERIFIED:
        return ACTIONABLE, "ACTIONABLE", "a route was verified both ways"

    if state == tv.BUYABLE_ONLY:
        # §3: not normally actionable. And §3 is equally clear that this is
        # not a confirmed honeypot -- the wording stays UNVERIFIED.
        return (INTELLIGENCE_ONLY, "INTEL_SELLABILITY_UNVERIFIED",
                "a buy routes but the sell leg did not; sellability is "
                "unverified, which is not the same as a confirmed failure")

    if state in tv.CONFIRMED_UNTRADEABLE:
        return (BLOCKED, "BLOCKED_NO_ACTIONABLE_ROUTE",
                "the venue reports this token cannot be traded")

    if state in (tv.NO_POOL, tv.TOO_ILLIQUID):
        return (BLOCKED, f"BLOCKED_{state}",
                tv.TRADEABILITY_MEANING.get(state, state))

    return (INTELLIGENCE_ONLY, "INTEL_TRADEABILITY_UNVERIFIED",
            f"tradeability is {tv.TRADEABILITY_MEANING.get(state, state)}")


def will_send(mode: str, settings: dict) -> bool:
    """Does this chat want a Telegram card for this mode?

    BLOCKED never sends. ACTIONABLE always does. INTELLIGENCE_ONLY sends only
    where the chat asked for it -- and the default is that it does not, which
    is §13's "Actionable only".
    """
    if mode == BLOCKED:
        return False
    if mode == ACTIONABLE:
        return True
    return (settings or {}).get("alert_mode") == MODE_WITH_INTEL


def summary(mode: str) -> dict:
    return {"mode": mode, "label": BADGE.get(mode, mode),
            "meaning": MEANING.get(mode, "")}

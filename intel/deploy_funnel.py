"""How far one deployment got, and what stopped it. §13.

The dispositions already say WHY a candidate did not alert. What they do not
say is HOW FAR it got, and those are different questions to an operator: a
candidate refused at the trigger and one refused at the risk gate both read as
"no alert", but the first means the settings did not want it and the second
means the token did not survive inspection.

Ordered, so "stopped at" is comparable and a dashboard can render the drop-off
between any two adjacent stages without knowing what they mean.

Three outcome shapes, and they are deliberately not the same word:

    stopped     a stage decided against it. A decision was reached.
    blocked     the risk gate refused an otherwise-qualifying alert.
    not evaluated   a stage could not run. NO decision was reached, and this
                is the one that must never be read as a rejection -- a rate
                limited provider is a coverage gap, not a verdict.
"""
from __future__ import annotations

DETECTED = "DETECTED"
DEPLOYER_RESOLVED = "DEPLOYER_RESOLVED"
INTELLIGENCE_READY = "INTELLIGENCE_READY"
TRADEABILITY_CHECKED = "TRADEABILITY_CHECKED"
SECURITY_CHECKED = "SECURITY_CHECKED"
TRIGGER_MATCHED = "TRIGGER_MATCHED"
SIGNAL_PASSED = "SIGNAL_PASSED"
RISK_GATE_PASSED = "RISK_GATE_PASSED"
ACTIONABILITY_PASSED = "ACTIONABILITY_PASSED"
SENT = "SENT"

ORDER = [DETECTED, DEPLOYER_RESOLVED, INTELLIGENCE_READY, TRADEABILITY_CHECKED,
         SECURITY_CHECKED, TRIGGER_MATCHED, SIGNAL_PASSED, RISK_GATE_PASSED,
         ACTIONABILITY_PASSED, SENT]

MEANING = {
    DETECTED: "a feed saw this token",
    DEPLOYER_RESOLVED: "we established who deployed it",
    INTELLIGENCE_READY: "the deployer could be scored",
    TRADEABILITY_CHECKED: "a route was looked for",
    SECURITY_CHECKED: "token authorities and contract state were read",
    TRIGGER_MATCHED: "one of this chat's triggers describes it",
    SIGNAL_PASSED: "it clears this chat's minimum signal",
    RISK_GATE_PASSED: "it clears this chat's risk policy",
    ACTIONABILITY_PASSED: "it is something to act on, not only to record",
    SENT: "a card was delivered",
}

STOPPED = "STOPPED"
BLOCKED = "BLOCKED"
NOT_EVALUATED = "NOT_EVALUATED"
PASSED = "PASSED"


def rank(stage: str | None) -> int:
    """How far along the funnel a stage is. -1 for an unknown stage."""
    try:
        return ORDER.index(stage)
    except (ValueError, TypeError):
        return -1


def describe(stage: str | None, outcome: str, detail: str = "") -> str:
    """One line an operator can read without a legend.

    `NOT_EVALUATED` reads differently from the other two on purpose: §19 is
    explicit that a provider failure must never be presented as a dismissal,
    and the wording is where that promise is actually kept.
    """
    name = MEANING.get(stage, stage or "unknown")
    if outcome == NOT_EVALUATED:
        return f"NOT EVALUATED — {detail or 'a required check could not run'}"
    if outcome == BLOCKED:
        return f"BLOCKED — {detail or 'the risk policy refused it'}"
    if outcome == STOPPED:
        return f"STOPPED at {stage} — {detail or name}"
    return f"{stage}"


def furthest(stage: str | None, candidate: str | None) -> str | None:
    """The later of two stages. Used so a per-chat pass cannot rewind the row.

    Two chats evaluate the same deployment and one may get further than the
    other. The row records the best any chat achieved, because the question it
    answers is "how far can this deployment get", not "how far did the last
    chat looked at get".
    """
    return candidate if rank(candidate) > rank(stage) else stage

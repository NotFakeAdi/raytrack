"""What RayTrack observed, what it did with each one, and why.

The observation universe, and it is deliberately NOT a new table. The brief
asks for a defensible record of what was seen, filtered, investigated and
alerted; that record already exists, spread across three tables that each own
their own part of it:

    autonomous_events          what was seen, and what triage decided
    autonomous_investigations  what was looked at, and what was concluded
    alerts                     what was actually sent

So the label is DERIVED from those, at read time, rather than stored in a
fourth place. A stored label is a fourth opinion that goes stale the moment an
investigation moves on -- and the whole point of this layer is that the record
can be trusted later.

**FILTERED IS NOT NEGATIVE.** This is the rule the whole module exists for. A
token filtered because its liquidity read $120 may be worth ten times more
tomorrow; what happened is that a rule declined to look, which is a fact about
RayTrack and not about the token. The vocabulary below keeps "we decided no",
"we could not tell", "we ran out of time" and "we said yes" apart, and refuses
to collapse any of them into a market outcome. A later training run may define
whatever labels it needs, from the outcome -- but it must start from an honest
record of what was DONE, and that is what this returns.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import measured_sql, safe

from . import contract as c

# ------------------------------------------------------- what happened to it --
#
# Grouped by what the label actually says, because the grouping is the
# argument: only the first group is a decision about the subject at all.
ALERTED = "ALERTED"                     # a card was sent
CONFIRMED_NOT_SENT = "CONFIRMED_NOT_SENT"   # decided worth it; gate did not send
WATCHING = "WATCHING"                   # still open, no verdict yet
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"  # looked, could not conclude
# Rules that declined to look. Each names WHICH rule, because "filtered" on
# its own is not a reason anybody can act on or tune.
FILTERED_LIQUIDITY = "FILTERED_LIQUIDITY"
FILTERED_AGE = "FILTERED_AGE"
FILTERED_CHAIN = "FILTERED_CHAIN"
FILTERED_NO_RULE = "FILTERED_NO_RULE"
FILTERED_NO_SUBJECT = "FILTERED_NO_SUBJECT"
FILTERED_OTHER = "FILTERED_OTHER"
# Neither a decision nor a refusal.
OBSERVED = "OBSERVED"                   # seen, not yet triaged
EXPIRED = "EXPIRED"                     # nobody got to it in time
IGNORED = "IGNORED"                     # looked, and settled as not worth it

LABELS = (ALERTED, CONFIRMED_NOT_SENT, WATCHING, INSUFFICIENT,
          FILTERED_LIQUIDITY, FILTERED_AGE, FILTERED_CHAIN, FILTERED_NO_RULE,
          FILTERED_NO_SUBJECT, FILTERED_OTHER, OBSERVED, EXPIRED, IGNORED)

# The ONLY label that means a card went out. Everything else is a different
# kind of not-sent, and a training run that treats them alike is training on
# RayTrack's plumbing rather than on the market.
POSITIVE_LABELS = (ALERTED,)
# Rules declined to look. NOT outcomes.
FILTERED_LABELS = (FILTERED_LIQUIDITY, FILTERED_AGE, FILTERED_CHAIN,
                   FILTERED_NO_RULE, FILTERED_NO_SUBJECT, FILTERED_OTHER)
# We looked and could not tell, or never got to it.
UNRESOLVED_LABELS = (WATCHING, INSUFFICIENT, OBSERVED, EXPIRED)

# What each label MEANS, in one sentence, carried on every response so a
# reader cannot mistake a refusal for a result.
MEANING = {
    ALERTED: "a card was sent about this",
    CONFIRMED_NOT_SENT: "judged worth sending; the alert gate did not send it",
    WATCHING: "still open; no verdict has been reached",
    INSUFFICIENT: "looked at, and the evidence did not settle it",
    FILTERED_LIQUIDITY: "a rule declined to look because the liquidity "
                        "reading was under the floor",
    FILTERED_AGE: "a rule declined to look because it was already too old",
    FILTERED_CHAIN: "not one of the five chains this bot watches",
    FILTERED_NO_RULE: "no rule promotes this kind of event on its own",
    FILTERED_NO_SUBJECT: "the event named nothing that could be investigated",
    FILTERED_OTHER: "a rule declined to look, for a reason not in this list",
    OBSERVED: "seen and recorded; triage has not read it yet",
    EXPIRED: "nobody got to it inside the window that made it interesting",
    IGNORED: "looked at, and settled as not worth pursuing",
}

# `filtered_why` is free text written by triage. These are the stable
# fragments of it, matched in order. A reason that matches none of them is
# FILTERED_OTHER rather than being forced into the nearest bucket -- and the
# raw sentence travels with the row either way, so nothing is lost.
_WHY_MAP = (
    ("liquidity", FILTERED_LIQUIDITY),
    ("triage window", FILTERED_AGE),
    ("old, past", FILTERED_AGE),
    ("not one of the five chains", FILTERED_CHAIN),
    ("no rule promotes", FILTERED_NO_RULE),
    ("names no subject", FILTERED_NO_SUBJECT),
    ("would not take this subject", FILTERED_NO_SUBJECT),
)


def label_of(row: dict) -> str:
    """What happened to one observation. Derived, never stored.

    The order is the argument: what was SENT beats what was decided, what was
    decided beats what was refused, and a refusal is only read when nothing
    downstream ever looked. Reversed, an event that triage filtered and a
    later delivery promoted would read as filtered for ever.
    """
    if row.get("alert_id"):
        return ALERTED
    status = (row.get("inv_status") or "").upper()
    decision = (row.get("decision") or "").upper()
    if status == "ALERTED":
        return ALERTED
    if status == "CONFIRMED":
        return CONFIRMED_NOT_SENT
    if status in ("OBSERVED", "QUEUED", "INVESTIGATING", "EVIDENCE_FOUND",
                  "WATCHING", "OUTCOME_TRACKING"):
        return WATCHING
    if status == "INSUFFICIENT_EVIDENCE":
        return INSUFFICIENT
    if status in ("COMPLETED", "FAILED"):
        why = (row.get("decision_why") or "").lower()
        if "window that made it" in why or "nobody looked" in why:
            return EXPIRED
        return IGNORED if decision == "IGNORE" else INSUFFICIENT

    state = (row.get("state") or "").upper()
    if state == "FILTERED":
        why = (row.get("filtered_why") or "").lower()
        for needle, label in _WHY_MAP:
            if needle in why:
                return label
        return FILTERED_OTHER
    return OBSERVED


# The join that IS the universe. One row per observation, carrying what
# triage said, what the investigation concluded, and whether a card went out.
# Explicit columns: `SELECT e.*` would pick up `seen_count` and `last_seen_at`,
# which move after the decision was taken.
_SQL = (
    "SELECT e.id AS event_id, e.chain, e.event_type, e.ts, e.observed_at, "
    "e.state, e.filtered_why, e.wallet, e.token, e.pool, e.deployer, "
    "e.usd_value, e.liquidity_usd, e.priority, e.source, e.data_state, "
    "i.id AS investigation_id, i.status AS inv_status, i.reason, "
    "i.decision, i.decision_why, i.alert_id, i.created_at AS inv_at "
    "FROM autonomous_events e "
    "LEFT JOIN autonomous_investigations i ON i.trigger_event_id = e.id "
)


def _now() -> int:
    return int(time.time())


@safe([])
def observations(*, since: int = 0, until: int | None = None,
                 chain: str | None = None, label: str | None = None,
                 limit: int = 500, offset: int = 0) -> list:
    """The universe, labelled. Every event, whatever became of it.

    Filtering by `label` is done in Python rather than in SQL because the
    label is derived from four columns across two tables: pushing it into a
    WHERE would mean a second implementation of `label_of` written in SQL,
    and the two would disagree the first time either changed.
    """
    where, args = ["e.observed_at >= ?"], [int(since)]
    if until:
        where.append("e.observed_at <= ?")
        args.append(int(until))
    if chain:
        where.append("e.chain = ?")
        args.append(chain)
    # Over-read when a label filter is on, because the filter happens after.
    take = max(1, min(int(limit), 2000)) * (6 if label else 1)
    rows = engine.query(
        _SQL + " WHERE " + " AND ".join(where) +
        " ORDER BY e.observed_at DESC, e.id DESC LIMIT ? OFFSET ?",
        (*args, min(take, 12000), max(0, int(offset)))) or []
    out = []
    for r in rows:
        got = dict(r)
        got["label"] = label_of(got)
        got["label_means"] = MEANING.get(got["label"])
        got["is_filtered"] = got["label"] in FILTERED_LABELS
        # NONE of these labels is an outcome, including ALERTED. They say what
        # RayTrack DID; what happened afterwards lives in `alert_performance`
        # and exists only for the ones that became alerts. A first draft of
        # this flagged some labels as "not an outcome" and left the others
        # unflagged, which implied the rest were -- so it is stated flatly
        # instead, on every row, in the one place a reader cannot miss.
        got["label_is_a_decision"] = True
        got["outcome_available"] = bool(got.get("alert_id"))
        if label and got["label"] != label:
            continue
        out.append(got)
        if len(out) >= max(1, min(int(limit), 2000)):
            break
    return out


@safe({})
def counts(since: int = 0, chain: str | None = None) -> dict:
    """How many of each label, with the zeros.

    Built by labelling rows rather than by a GROUP BY, for the same reason the
    filter is: there is one definition of a label and it is `label_of`.
    Bounded, so on a large store this is a sample rather than a census -- and
    it says which it is instead of letting a reader assume.
    """
    cap = 20000
    where, args = ["e.observed_at >= ?"], [int(since)]
    if chain:
        where.append("e.chain = ?")
        args.append(chain)
    total = int(engine.scalar(
        "SELECT COUNT(*) AS n FROM autonomous_events e WHERE " +
        " AND ".join(where), tuple(args), default=0) or 0)
    rows = engine.query(
        _SQL + " WHERE " + " AND ".join(where) +
        " ORDER BY e.observed_at DESC LIMIT ?", (*args, cap)) or []
    got = {k: 0 for k in LABELS}
    for r in rows:
        got[label_of(dict(r))] = got.get(label_of(dict(r)), 0) + 1
    sent = sum(got.get(k, 0) for k in POSITIVE_LABELS)
    filtered = sum(got.get(k, 0) for k in FILTERED_LABELS)
    return {
        "labels": got,
        "total": total,
        "counted": len(rows),
        "complete": len(rows) >= total,
        "alerted": sent,
        "filtered": filtered,
        "unresolved": sum(got.get(k, 0) for k in UNRESOLVED_LABELS),
        "meaning": MEANING,
        "why": ("a filtered observation is a rule declining to look, not a "
                "market outcome; nothing here may be read as a negative "
                "result without an outcome to go with it"),
        "state": c.COMPUTED if total else c.INSUFFICIENT_DATA,
    }


@safe({})
def coverage(since: int = 0) -> dict:
    """How much of the universe can be joined to an outcome at all.

    The number that decides whether the broader universe is usable for
    anything yet: an observation with no alert has no `alert_performance` row,
    so it has no graded outcome -- which is exactly why a pattern layer built
    on it would have almost nothing to measure, and why the alert-only
    universe is still the one with results attached.
    """
    seen = counts(since)
    labels = seen.get("labels") or {}
    alerted = seen.get("alerted") or 0
    # TWO POPULATIONS, named apart. `alerts` holds every alert the bot has
    # ever sent, most of them from the watcher pipeline that predates the
    # autonomous engine; `observations` is what the engine itself saw. A
    # single "graded" figure next to a single "alerted" figure invited the
    # reading that the first grades the second, and it does not.
    graded = int(engine.scalar(
        "SELECT COUNT(DISTINCT p.alert_id) AS n FROM alert_performance p "
        "JOIN alerts a ON a.id=p.alert_id WHERE a.triggered_at>=? "
        f"AND {measured_sql('p')} AND p.pct_change IS NOT NULL",
        (int(since),), default=0) or 0)
    return {
        "observations": seen.get("total"),
        "observations_alerted": alerted,
        "alert_ledger_graded": graded,
        "ungradeable_observations": max(0, (seen.get("total") or 0) - alerted),
        "filtered": seen.get("filtered"),
        "labels": labels,
        "populations": ("`observations` is what the autonomous engine saw; "
                        "`alert_ledger_graded` counts the whole alert ledger "
                        "in the same window, most of which the engine never "
                        "produced. Neither number grades the other."),
        "why": ("only an observation that became an alert has a graded "
                "outcome today, because outcomes are measured on the alert "
                "ledger; the rest are a record of what was seen and decided, "
                "not a set of results"),
        "state": seen.get("state"),
    }

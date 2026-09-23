"""Train, validation and holdout -- by TIME, by ENTITY, or by both.

Getting this wrong does not produce an error. It produces a model that looks
excellent, and the number that was supposed to be independent evidence is a
restatement of the training set. Three ways that happens here, all of them
silent:

**Shuffling.** A random split puts a wallet's Tuesday alert in train and its
Wednesday alert in test. The model has seen the wallet, and "generalises to
new wallets" is measured on wallets it already knows.

**Splitting by observation instead of by entity.** One prolific wallet
appears forty times; hashing the observation scatters those forty across both
halves. The holdout then agrees with the training half because it is the same
wallet.

**Splitting by entity but not by time.** The model trains on March and is
tested on February. Nothing leaks about any particular wallet and the whole
market regime leaks, which is worse -- it is the one thing that will
definitely have changed by the time a model runs live.

So the default is COMBINED, and it is a PURGE rather than a merge: an entity
is assigned by a hash fixed before any outcome is known, the last fifth of
the timeline is held out, and an example is kept only where the two rules
AGREE about where it belongs. Anything straddling the wall is dropped and
counted. Both rules are deterministic, so two runs on two machines produce
the same split and a result can be reproduced rather than re-rolled.
"""
from __future__ import annotations

import hashlib

from . import contract as c


def entity_bucket(chain: str, entity_id: str) -> int:
    """0-99, fixed forever for one entity. Never random, never seeded by time.

    sha1 of "chain:entity" and nothing else. A bucket that depended on the
    run, the row order or the clock would let an entity drift into whichever
    half flatters the model, and nobody would ever see it move.
    """
    seed = f"{chain or ''}:{entity_id or ''}"
    try:
        return int(hashlib.sha1(seed.encode("utf-8")).hexdigest()[-8:], 16) % 100
    except (TypeError, ValueError, AttributeError):
        return 0


def by_entity(chain: str, entity_id: str) -> str:
    """Which half of the wall this entity lives on. Every observation of it
    follows, which is the entire point."""
    b = entity_bucket(chain, entity_id)
    if b < c.ENTITY_HOLDOUT_PCT:
        return c.HOLDOUT
    if b < c.ENTITY_HOLDOUT_PCT + c.ENTITY_VALIDATION_PCT:
        return c.VALIDATION
    return c.TRAIN


def time_edges(stamps: list) -> tuple[int, int]:
    """(validation starts here, holdout starts here) from the timeline itself.

    Quantiles of the observed timestamps rather than fixed dates: a dataset
    that grows should keep the same SHAPE of split, and a hard-coded cutoff
    silently turns into "everything is training" as the store fills up.
    """
    ordered = sorted(int(s) for s in stamps if s)
    if len(ordered) < 3:
        # Too few to cut. Say so by returning edges nothing can fall past,
        # rather than by inventing a boundary in the middle of three rows.
        return (ordered[-1] + 1 if ordered else 0,
                ordered[-1] + 1 if ordered else 0)
    n = len(ordered)
    hold_at = ordered[int(n * (1.0 - c.TIME_HOLDOUT_FRACTION))]
    val_at = ordered[int(n * (1.0 - c.TIME_HOLDOUT_FRACTION
                              - c.TIME_VALIDATION_FRACTION))]
    return int(val_at), int(hold_at)


def by_time(reference_ts: int, val_at: int, hold_at: int) -> str:
    ts = int(reference_ts or 0)
    if hold_at and ts >= hold_at:
        return c.HOLDOUT
    if val_at and ts >= val_at:
        return c.VALIDATION
    return c.TRAIN


# COMBINED is a PURGE, not a merge, and the first version of this file got
# that wrong in a way that looked right.
#
# The obvious implementation takes the stricter of the two labels: an example
# held out by either rule is held out. It produces healthy-looking counts and
# a contaminated holdout -- an entity assigned to TRAIN by hash still has its
# LATE observations pushed into the holdout by the date rule, so the model is
# tested on wallets it trained on. The smoke test caught exactly one entity
# doing this, which is one more than the number that makes the holdout
# meaningless.
#
# So an example only lands in a bucket when BOTH rules agree it belongs
# there, and everything else is PURGED. That costs roughly half the rows,
# which is the honest price of a holdout that is evidence: unseen entities,
# in an unseen period, and no example straddling the wall.
PURGED = "PURGED"


def combined(chain: str, entity_id: str, reference_ts: int, val_at: int,
             hold_at: int) -> str:
    e = by_entity(chain, entity_id)
    ts = int(reference_ts or 0)
    if e == c.HOLDOUT:
        return c.HOLDOUT if (hold_at and ts >= hold_at) else PURGED
    if e == c.VALIDATION:
        return c.VALIDATION if not (hold_at and ts >= hold_at) else PURGED
    return c.TRAIN if not (val_at and ts >= val_at) else PURGED


def assign(rows: list, method: str = c.SPLIT_COMBINED) -> dict:
    """Label every row, and report exactly what was held out and why.

    `rows` need `chain`, `entity_id` and `reference_ts`. Returns the mapping
    plus a description a report can print without re-deriving it -- because a
    split described by whoever writes the report is a split described twice.
    """
    if method not in c.SPLIT_METHODS:
        raise ValueError(f"{method!r} is not one of {c.SPLIT_METHODS}")
    val_at, hold_at = time_edges([r.get("reference_ts") for r in rows])
    out = {}
    counts = {c.TRAIN: 0, c.VALIDATION: 0, c.HOLDOUT: 0, PURGED: 0}
    entities = {}
    for r in rows:
        chain = r.get("chain") or ""
        ent = r.get("entity_id") or ""
        ts = int(r.get("reference_ts") or 0)
        if method == c.SPLIT_ENTITY:
            where = by_entity(chain, ent)
        elif method == c.SPLIT_TIME:
            where = by_time(ts, val_at, hold_at)
        else:
            where = combined(chain, ent, ts, val_at, hold_at)
        out[r.get("id") or r.get("example_key")] = where
        counts[where] = counts.get(where, 0) + 1
        entities.setdefault(where, set()).add(f"{chain}:{ent}")

    # The number that proves the wall is real. An entity appearing on both
    # sides means the split did not do its job, whatever the counts say.
    train_e = entities.get(c.TRAIN, set()) | entities.get(c.VALIDATION, set())
    hold_e = entities.get(c.HOLDOUT, set())
    bleed = train_e & hold_e

    return {
        "assignment": out,
        "method": method,
        "counts": counts,
        "entities": {k: len(v) for k, v in entities.items()},
        "validation_from_ts": val_at,
        "holdout_from_ts": hold_at,
        "entities_on_both_sides": len(bleed),
        "entity_isolated": (method != c.SPLIT_TIME) and not bleed,
        # Never silent. A split that quietly dropped half the population
        # while reporting three healthy bucket counts is a split whose cost
        # nobody can see.
        "purged": counts.get(PURGED, 0),
        "purged_why": (
            "an example whose entity and whose date disagreed about where it "
            "belongs. Keeping it would put a training entity in the holdout "
            "or a holdout entity in training" if method == c.SPLIT_COMBINED
            else "nothing is purged under this method"),
        "describes": _describes(method, val_at, hold_at),
    }


def _describes(method: str, val_at: int, hold_at: int) -> str:
    if method == c.SPLIT_ENTITY:
        return (f"{c.ENTITY_HOLDOUT_PCT}% of entities held out and "
                f"{c.ENTITY_VALIDATION_PCT}% kept for validation, by a hash "
                f"of chain and identity. Every observation of an entity is "
                f"on one side. No time boundary: a model measured this way "
                f"has been tested on unfamiliar wallets in a familiar market")
    if method == c.SPLIT_TIME:
        return (f"everything from {hold_at} onward is holdout and "
                f"{val_at}-{hold_at} is validation. No entity boundary: a "
                f"wallet in training can reappear in the holdout, so a model "
                f"measured this way may be recognising wallets rather than "
                f"behaviour")
    return (f"both walls, as a PURGE. An example is kept only where its "
            f"entity bucket and its date agree: training is a training "
            f"entity before {val_at}, holdout is a holdout entity from "
            f"{hold_at} onward, and anything straddling the wall is dropped "
            f"rather than assigned. It is the only one of the three whose "
            f"holdout number is evidence about unseen wallets in an unseen "
            f"period, and it costs roughly half the rows to be so")

"""Durable, immutable dataset versions. The DATA half of the lifecycle.

A dataset here is not a query. That is the whole point of the file.

`training.assemble` -- which still exists and is still correct for what it
does -- runs a SELECT every time it is called, so the "dataset" a model was
fitted from is whatever the store held that morning. Two runs a week apart
over "the same dataset" fit different populations, and nothing anywhere
records that they differed. You cannot reproduce a result whose input is a
query, and you cannot compare two models whose inputs both moved.

So a dataset version is built ONCE and frozen: a definition, a key that is a
hash of that definition, and a table of the exact example ids it contains.
Asking for the same definition twice returns the same row. Changing any part
of it -- the feature schema version, the outcome contract, the population,
the cutoff -- produces a different key and therefore a different dataset,
which is how "never reinterpret an old dataset in place" becomes something
the code cannot do rather than something a comment asks for.

Three things follow from freezing the ids that do not follow from freezing
the filters:

- **Reproducibility is checkable.** `verify()` recomputes the row hash. A
  member table that gained a row fails its own gate rather than quietly
  changing what a model was trained on.
- **All three splits can coexist.** `learning_examples.split` holds ONE
  assignment from one method. A candidate has to pass TIME, ENTITY and
  COMBINED, and deriving the other two later -- from a population that has
  grown since -- would be measuring a different dataset each time.
- **The exclusions are countable.** `eligible_n` on its own is a survivor
  count. Every row that was looked at and not kept is counted here with the
  reason, so "we have 240 examples" can be read against "out of how many".
"""
from __future__ import annotations

import hashlib
import json
import time

from data import engine
from data.repo import safe
from . import contract as c
from . import models as M
from . import splits


def _now() -> int:
    return int(time.time())


# The version of THIS builder. A dataset built by a different builder is a
# different dataset even where the definition reads the same, because the
# rule that chose the rows is part of the definition.
BUILDER_VERSION = 1

# Bounded. A dataset is built from a single pass rather than a cursor: a
# half-built frozen dataset is worse than none, because its hash would be
# honest about rows that are not the population it claims.
MAX_MEMBERS = 20000


# --------------------------------------------------------- the definition --

def definition(target: str, population: str, *, split_method: str,
               world: str, training_cutoff: int) -> dict:
    """Everything that decides which rows a dataset contains.

    Sorted, JSON-serialisable, and containing no clock reading. The last
    part matters: if `created_at` were in here every build would produce a
    new dataset, and "the same definition returns the same dataset" would be
    false in the one case it is supposed to cover.
    """
    spec = M.TARGETS.get(target) or {}
    return {
        "builder_version": BUILDER_VERSION,
        "target": target,
        "metric": spec.get("metric"),
        "horizon": spec.get("horizon"),
        "entity_type": spec.get("entity"),
        "target_kind": spec.get("kind"),
        "population": population,
        "feature_schema_version": c.FEATURE_SCHEMA_VERSION,
        "dataset_version": c.DATASET_VERSION,
        "outcome_contract_version": c.OUTCOME_CONTRACT_VERSION,
        "split_method": split_method,
        "world": world,
        "training_cutoff": int(training_cutoff),
        "maturity_required": c.MATURE,
        "eligibility_required": c.ELIGIBLE,
    }


def _hash(obj) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def dataset_key(defn: dict) -> str:
    """The identity of a dataset version: a hash of what selects its rows."""
    return _hash(defn)[:32]


def rows_hash(members: list) -> str:
    """The identity of a dataset's CONTENTS.

    Ids and reference times, sorted. Not the feature values: those live in
    `learning_features` keyed by example and feature version, so a payload
    that changed under a fixed feature version is a different bug with a
    different name, and folding it in here would report it as membership
    drift.
    """
    return _hash([[int(m["example_id"]), int(m["reference_ts"])]
                  for m in sorted(members,
                                  key=lambda r: int(r["example_id"]))])


# ----------------------------------------------------------- the candidates --

def _population_clause(population: str) -> tuple[str, tuple]:
    """The WHERE fragment that selects one population, never two.

    CASE is the odd one and gets a subquery rather than an origin: a case is
    an annotation ABOUT an example, not a way one came to exist. It is also
    the population most likely to be tiny, which is why it is kept separate
    rather than folded into whichever origin its examples happen to have.
    """
    origin = c.POPULATION_ORIGIN.get(population)
    if origin:
        return "e.origin = ?", (origin,)
    if population == c.P_CASE:
        return ("e.id IN (SELECT ref_id FROM learning_case_links "
                "WHERE kind = 'example')", ())
    return "1 = 0", ()


@safe({"rows": []})
def candidates(target: str, population: str, *, world: str,
               training_cutoff: int, limit: int = MAX_MEMBERS) -> dict:
    """Every example the definition looks at, kept or not.

    A LEFT JOIN rather than an inner one, deliberately. Joining on a matured
    outcome would return only the survivors and make the exclusion counts
    unknowable, and "how many did we look at" is half of every figure this
    layer prints.
    """
    spec = M.TARGETS.get(target) or {}
    if not spec:
        return {"rows": [], "why": f"{target!r} is not a target this layer "
                                   f"defines"}
    where, args = _population_clause(population)
    rows = engine.query(
        "SELECT e.id, e.chain, e.entity_id, e.entity_type, e.origin, "
        "e.reference_ts, e.eligibility, e.feature_version, e.as_of_world, "
        "o.value AS outcome, o.maturity AS maturity "
        "FROM learning_examples e "
        "LEFT JOIN learning_outcomes o ON o.example_id = e.id "
        "AND o.metric = ? AND o.horizon = ? "
        "WHERE e.dataset_version = ? AND e.entity_type = ? "
        "AND e.as_of_world = ? AND e.reference_ts <= ? AND " + where + " "
        "ORDER BY e.reference_ts ASC, e.id ASC LIMIT ?",
        (spec["metric"], spec["horizon"], c.DATASET_VERSION,
         spec["entity"], world, int(training_cutoff)) + args + (int(limit),)
    ) or []
    return {"rows": rows, "spec": spec}


def _sort(rows: list) -> tuple[list, dict]:
    """Split the candidates into members and a counted pile of exclusions.

    Every reason is named. A row that fell out because its feature schema
    moved is a different fact from one whose horizon has not closed, and a
    single `excluded_n` would let the first hide inside the second.
    """
    members, why = [], {}

    def drop(reason: str) -> None:
        why[reason] = why.get(reason, 0) + 1

    for r in rows:
        fv = r.get("feature_version")
        if fv is not None and int(fv) != c.FEATURE_SCHEMA_VERSION:
            drop(f"FEATURE_SCHEMA_v{fv}")
            continue
        if r.get("eligibility") != c.ELIGIBLE:
            drop(str(r.get("eligibility") or c.UNKNOWN))
            continue
        maturity = r.get("maturity")
        if maturity is None:
            drop(c.NOT_COMPUTED)
            continue
        if maturity != c.MATURE:
            drop(str(maturity))
            continue
        if r.get("outcome") is None:
            # MATURE with no value should not happen and has, so it is
            # counted rather than crashed on.
            drop("MATURE_WITHOUT_VALUE")
            continue
        members.append(r)
    return members, why


# ------------------------------------------------------------ the build ----

@safe({})
def build(target: str, population: str, *, split_method: str = c.SPLIT_COMBINED,
          world: str = c.DEFAULT_WORLD, training_cutoff: int | None = None,
          now: int | None = None, limit: int = MAX_MEMBERS) -> dict:
    """Freeze one dataset version, or return the one that already exists.

    Idempotent by key. Calling this twice with the same definition does NOT
    rebuild: it returns the existing row, because a dataset that could be
    rebuilt under its own name is a dataset whose contents nobody can cite.
    A definition that differs in any part -- including a different cutoff --
    is a different dataset with its own key, and both are kept.
    """
    now = int(now or _now())
    if population not in c.POPULATIONS:
        return {"state": c.NOT_READY,
                "why": f"{population!r} is not one of {c.POPULATIONS}"}
    if split_method not in c.SPLIT_METHODS:
        return {"state": c.NOT_READY,
                "why": f"{split_method!r} is not one of {c.SPLIT_METHODS}"}
    cutoff = int(training_cutoff if training_cutoff is not None else now)
    defn = definition(target, population, split_method=split_method,
                      world=world, training_cutoff=cutoff)
    if not defn.get("metric"):
        return {"state": c.NOT_READY,
                "why": f"{target!r} is not a target this layer defines"}
    key = dataset_key(defn)

    existing = by_key(key)
    if existing:
        return {"state": existing["readiness"], "dataset": existing,
                "existing": True,
                "why": "a dataset with this exact definition already exists; "
                       "its rows are frozen and are not rebuilt"}

    got = candidates(target, population, world=world, training_cutoff=cutoff,
                     limit=limit)
    spec = got.get("spec") or {}
    rows = got.get("rows") or []
    members, exclusions = _sort(rows)
    # ELIGIBLE is about T0 -- whether the moment could be described at all --
    # and maturity is about afterwards. Counting them as one number would
    # make "we only have 40 rows" unanswerable: a dataset short of eligible
    # examples has a coverage problem, and one short of matured outcomes
    # just has to wait.
    eligible_n = sum(1 for r in rows if r.get("eligibility") == c.ELIGIBLE)

    # Imported at CALL time. `training` imports `dataset`, which is a
    # heavier module than this one needs at import, and the label rule is
    # the only thing wanted from it -- but it is wanted from THERE rather
    # than reimplemented here, because two places deciding what counts as a
    # positive is two places that will disagree about a model's base rate.
    from .training import label_of

    is_class = spec.get("kind") == c.EVAL_CLASSIFICATION
    prepared = []
    for r in members:
        value = float(r["outcome"])
        prepared.append({
            "example_id": int(r["id"]), "chain": r.get("chain") or "",
            "entity_type": r.get("entity_type"),
            "entity_id": r.get("entity_id") or "",
            "origin": r.get("origin"),
            "reference_ts": int(r.get("reference_ts") or 0),
            "outcome_value": value,
            "label": label_of(spec, value) if is_class else value,
        })

    # All three splits, frozen together. `splits.assign` takes rows with
    # `id`, `chain`, `entity_id` and `reference_ts`, so it is handed the
    # member list under those names rather than a second shape.
    for m in prepared:
        m["id"] = m["example_id"]
    assigned = {method: splits.assign(prepared, method=method)
                for method in c.SPLIT_METHODS}
    for m in prepared:
        m["split_time"] = assigned[c.SPLIT_TIME]["assignment"].get(m["id"])
        m["split_entity"] = assigned[c.SPLIT_ENTITY]["assignment"].get(m["id"])
        m["split_combined"] = assigned[c.SPLIT_COMBINED]["assignment"].get(
            m["id"])

    positives = sum(1 for m in prepared
                    if is_class and float(m["label"]) >= 0.5)
    negatives = (len(prepared) - positives) if is_class else None
    comb = assigned[c.SPLIT_COMBINED]
    tim = assigned[c.SPLIT_TIME]
    ent = assigned[c.SPLIT_ENTITY]
    chosen = assigned[split_method]

    row_h = rows_hash(prepared)
    train_col = SPLIT_COLUMN[split_method]
    train_positives = sum(1 for m in prepared
                          if is_class and m[train_col] == c.TRAIN
                          and float(m["label"]) >= 0.5)
    ready = readiness_of(prepared, chosen, positives, train_positives,
                         is_class)

    engine.execute(
        "INSERT INTO learning_datasets(dataset_key,target,horizon,population,"
        "feature_schema_version,dataset_version,outcome_contract_version,"
        "split_method,world,training_cutoff,maturity_required,candidate_n,"
        "eligible_n,excluded_n,member_n,positives_n,negatives_n,entities_n,"
        "train_n,validation_n,holdout_n,purged_n,time_train_n,"
        "time_validation_n,time_holdout_n,entity_train_n,"
        "entity_validation_n,entity_holdout_n,entities_both_sides,"
        "exclusions,coverage,source_versions,definition,definition_hash,"
        "rows_hash,feature_hash,nansen_state,readiness,not_ready_why,"
        "leakage_findings,created_at,frozen_at) VALUES("
        + ",".join(["?"] * 42) + ")",
        (key, target, spec.get("horizon"), population,
         c.FEATURE_SCHEMA_VERSION, c.DATASET_VERSION,
         c.OUTCOME_CONTRACT_VERSION, split_method, world, cutoff, c.MATURE,
         len(rows), eligible_n, len(rows) - len(prepared), len(prepared),
         positives if is_class else None, negatives,
         len({(m["chain"], m["entity_id"]) for m in prepared}),
         chosen["counts"].get(c.TRAIN, 0),
         chosen["counts"].get(c.VALIDATION, 0),
         chosen["counts"].get(c.HOLDOUT, 0),
         chosen["counts"].get(splits.PURGED, 0),
         tim["counts"].get(c.TRAIN, 0), tim["counts"].get(c.VALIDATION, 0),
         tim["counts"].get(c.HOLDOUT, 0),
         ent["counts"].get(c.TRAIN, 0), ent["counts"].get(c.VALIDATION, 0),
         ent["counts"].get(c.HOLDOUT, 0),
         comb["entities_on_both_sides"],
         engine.encode(exclusions), engine.encode({}),
         engine.encode(_source_versions()), engine.encode(defn), _hash(defn),
         row_h, _hash(M.feature_names()), None,
         ready["state"], engine.encode(ready["why"]), engine.encode([]),
         now, now),
        write=True)
    row = by_key(key)
    if not row:
        return {"state": c.UNAVAILABLE,
                "why": "the dataset row would not write"}

    _freeze_members(int(row["id"]), prepared)
    coverage, nansen = _coverage(int(row["id"]))
    findings = leakage(int(row["id"]))
    if findings:
        # A leak is not a NOT_READY reason among others. It means the rows
        # are not what they claim to be, so the dataset is marked and the
        # gate that reads it refuses regardless of how healthy the counts
        # look.
        ready = {"state": c.NOT_READY,
                 "why": ready["why"] + [f["why"] for f in findings]}
    engine.execute(
        "UPDATE learning_datasets SET coverage=?, nansen_state=?, "
        "leakage_findings=?, readiness=?, not_ready_why=? WHERE id=?",
        (engine.encode(coverage), nansen, engine.encode(findings),
         ready["state"], engine.encode(ready["why"]), int(row["id"])),
        write=True)

    return {"state": ready["state"], "dataset": get(int(row["id"])),
            "existing": False, "splits": {
                m: {k: v for k, v in assigned[m].items()
                    if k != "assignment"} for m in assigned},
            "exclusions": exclusions, "why": ready["why"]}


def _source_versions() -> dict:
    """What built the rows, so a dataset can be read two releases later."""
    out = {"builder_version": BUILDER_VERSION,
           "feature_schema_version": c.FEATURE_SCHEMA_VERSION,
           "dataset_version": c.DATASET_VERSION,
           "outcome_contract_version": c.OUTCOME_CONTRACT_VERSION,
           "horizons": [h for h, _ in c.HORIZONS]}
    try:
        from changelog import RELEASES
        out["release"] = (RELEASES[0] or {}).get("version")
    except Exception:                                        # noqa: BLE001
        out["release"] = None
    return out


@safe(0)
def _freeze_members(dataset_id: int, members: list) -> int:
    """One statement, not one per row. A dataset can be twenty thousand rows.

    DO NOTHING rather than an upsert: a member row is frozen, so the second
    write of one is a bug and overwriting it would be the bug succeeding.
    """
    if not members:
        return 0
    engine.executemany(
        "INSERT INTO learning_dataset_members(dataset_id,example_id,"
        "chain,entity_type,entity_id,origin,reference_ts,outcome_value,"
        "label,split_time,split_entity,split_combined) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (dataset_id, example_id) DO NOTHING",
        [(int(dataset_id), int(m["example_id"]), m["chain"],
          m["entity_type"], m["entity_id"], m["origin"],
          int(m["reference_ts"]), m["outcome_value"], m["label"],
          m["split_time"], m["split_entity"], m["split_combined"])
         for m in members])
    return len(members)


@safe(({}, c.NANSEN_NOT_AVAILABLE))
def _coverage(dataset_id: int) -> tuple[dict, str]:
    """Per-family data states over the frozen members, and the Nansen state.

    Aggregated in SQL. Reading every payload to count them would be a
    dataset-sized read on a page somebody refreshes.
    """
    rows = engine.query(
        "SELECT f.family, f.data_state, COUNT(*) AS n, "
        "SUM(f.dropped) AS dropped FROM learning_features f "
        "JOIN learning_dataset_members m ON m.example_id = f.example_id "
        "WHERE m.dataset_id = ? AND f.feature_version = ? "
        "GROUP BY f.family, f.data_state",
        (int(dataset_id), c.FEATURE_SCHEMA_VERSION)) or []
    out: dict = {}
    dropped = 0
    for r in rows:
        fam = out.setdefault(r["family"], {"total": 0, "by_state": {}})
        fam["by_state"][r["data_state"]] = int(r["n"] or 0)
        fam["total"] += int(r["n"] or 0)
        if r["family"] == c.F_NANSEN:
            dropped += int(r["dropped"] or 0)
    for fam in out.values():
        avail = fam["by_state"].get(c.AVAILABLE, 0)
        fam["available_pct"] = (round(100.0 * avail / fam["total"], 1)
                                if fam["total"] else None)
    # Families that produced no row at all are the interesting absence, and
    # a dict keyed by what WAS found cannot show them.
    for fam in c.FEATURE_FAMILIES:
        out.setdefault(fam, {"total": 0, "by_state": {},
                             "available_pct": None})

    nansen = out.get(c.F_NANSEN) or {}
    if (nansen.get("by_state") or {}).get(c.AVAILABLE):
        state = c.NANSEN_USED
    elif dropped:
        # Facts existed and the point-in-time rules kept every one of them
        # out. That is CURRENT_ONLY, not "nothing there", and the
        # difference decides whether two datasets may be compared.
        state = c.NANSEN_CURRENT_ONLY
    else:
        state = c.NANSEN_NOT_AVAILABLE
    return out, state


# ---------------------------------------------------------- the checks -----

@safe([])
def leakage(dataset_id: int) -> list:
    """Point-in-time findings against the frozen rows. Each one can fail.

    Three questions, and all three have a constructible failing input:

    - a feature computed AFTER the moment it describes
    - an outcome whose window closed BEFORE the moment it is measured from
    - a member whose reference time is past the training cutoff

    The last is the one that would be easiest to get wrong and hardest to
    see: a cutoff applied in the SELECT and not re-checked after the freeze
    means a later edit to the query silently widens the dataset.
    """
    ds = get(int(dataset_id))
    if not ds:
        return []
    out = []
    ahead = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_features f "
        "JOIN learning_dataset_members m ON m.example_id = f.example_id "
        "WHERE m.dataset_id = ? AND f.as_of > m.reference_ts",
        (int(dataset_id),), default=0) or 0
    if ahead:
        out.append({"finding": "FEATURE_AFTER_T0", "count": int(ahead),
                    "why": f"{ahead} feature families were computed after "
                           f"the moment they describe"})
    early = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_outcomes o "
        "JOIN learning_dataset_members m ON m.example_id = o.example_id "
        "WHERE m.dataset_id = ? AND o.metric = ? AND o.horizon = ? "
        "AND o.due_ts <= m.reference_ts",
        (int(dataset_id), ds.get("definition", {}).get("metric"),
         ds.get("horizon")), default=0) or 0
    if early:
        out.append({"finding": "OUTCOME_BEFORE_T0", "count": int(early),
                    "why": f"{early} outcomes closed at or before the moment "
                           f"they are measured from"})
    past = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_dataset_members "
        "WHERE dataset_id = ? AND reference_ts > ?",
        (int(dataset_id), int(ds.get("training_cutoff") or 0)),
        default=0) or 0
    if past:
        out.append({"finding": "MEMBER_PAST_CUTOFF", "count": int(past),
                    "why": f"{past} members sit after the training cutoff "
                           f"the dataset declares"})
    return out


def readiness_of(members: list, assigned: dict, positives: int,
                 train_positives: int, is_class: bool) -> dict:
    """READY, or NOT_READY with every reason. Never one reason.

    Reporting the first failure would make an operator fix one thing,
    rebuild, and find the next -- and a dataset build is not cheap enough
    for that to be a reasonable loop.

    TWO positive counts, and conflating them produced a refusal reading
    "-167 negative examples". `enough_to_train` derives negatives as
    `train - positives`, so it needs the positives IN THE TRAINING SPLIT;
    `positives` is the dataset's own count and belongs to the second check.
    Passing the dataset figure into the first made the guard report a
    negative number of rows, which is at least a loud way to be wrong.
    """
    why = []
    counts = assigned.get("counts") or {}
    train = counts.get(c.TRAIN, 0)
    val = counts.get(c.VALIDATION, 0)
    hold = counts.get(c.HOLDOUT, 0)
    ok, reason = c.enough_to_train(
        train, val, hold,
        train_positives if is_class else c.MINIMUM_POSITIVE)
    if not ok:
        why.append(reason)
    if is_class and (len(members) - positives) < c.MINIMUM_POSITIVE:
        why.append(f"{len(members) - positives} negatives in the dataset, "
                   f"under {c.MINIMUM_POSITIVE}. A one-class target is not "
                   f"a target")
    if assigned.get("entities_on_both_sides"):
        why.append(f"{assigned['entities_on_both_sides']} entities appear on "
                   f"both sides of the holdout wall")
    if not members:
        why.append("no example survived the definition's filters")
    return {"state": c.NOT_READY if why else c.READY, "why": why}


@safe({})
def verify(dataset_id: int) -> dict:
    """Do the frozen rows still hash to what the dataset says they do?

    The one check that makes "reproducible" a property. It compares the
    stored hash against a hash recomputed from the member table, so a row
    added, removed or re-stamped since the freeze is a FAIL rather than a
    silently different training population.
    """
    # NOT CACHED, and that is deliberate. This reads every member row and
    # hashes them, which is the expensive part of the promotion gate -- and
    # a TTL on it was tried and reverted: `verify` exists to notice the
    # member table changing under a frozen dataset, so half a minute of
    # cache is half a minute of not noticing, and the suite caught it in
    # one run. The repeated work is real and it is repeated WITHIN one
    # request, so `promotion.eligible` removes it there instead.
    ds = get(int(dataset_id))
    if not ds:
        return {"state": c.UNAVAILABLE, "why": "no such dataset"}
    rows = engine.query(
        "SELECT example_id, reference_ts FROM learning_dataset_members "
        "WHERE dataset_id = ?", (int(dataset_id),)) or []
    got = rows_hash([{"example_id": r["example_id"],
                      "reference_ts": r["reference_ts"]} for r in rows])
    defn_now = _hash(ds.get("definition") or {})
    out = {
        "state": c.AVAILABLE,
        "rows_match": got == ds.get("rows_hash"),
        "definition_match": defn_now == ds.get("definition_hash"),
        "members_now": len(rows), "members_frozen": ds.get("member_n"),
        "rows_hash_now": got, "rows_hash_frozen": ds.get("rows_hash"),
        "reproducible": (got == ds.get("rows_hash")
                         and defn_now == ds.get("definition_hash")
                         and len(rows) == int(ds.get("member_n") or 0)),
        "why": ("the frozen members still hash to what the dataset claims"
                if got == ds.get("rows_hash")
                else "the member rows have changed since the freeze; nothing "
                     "fitted from this dataset can be reproduced"),
    }
    return out


# ---------------------------------------------------------- reading them ---

def _decode(row) -> dict:
    out = dict(row)
    for k in ("exclusions", "coverage", "source_versions", "definition",
              "not_ready_why", "leakage_findings"):
        out[k] = engine.decode(out.get(k))
    return out


@safe(None)
def get(dataset_id: int) -> dict | None:
    row = engine.one("SELECT * FROM learning_datasets WHERE id = ?",
                     (int(dataset_id),))
    return _decode(row) if row else None


@safe(None)
def by_key(key: str) -> dict | None:
    row = engine.one("SELECT * FROM learning_datasets WHERE dataset_key = ?",
                     (str(key),))
    return _decode(row) if row else None


@safe([])
def listing(limit: int = 50, target: str | None = None,
            population: str | None = None) -> list:
    where, args = ["1 = 1"], []
    if target:
        where.append("target = ?")
        args.append(target)
    if population:
        where.append("population = ?")
        args.append(population)
    rows = engine.query(
        "SELECT * FROM learning_datasets WHERE " + " AND ".join(where)
        + " ORDER BY created_at DESC LIMIT ?",
        tuple(args) + (int(limit),)) or []
    return [_decode(r) for r in rows]


# Which frozen column each split method reads. A dict rather than an f-string
# into the SQL: the method name reaches this from a route, and a column name
# built out of a request parameter is the shape of a table nobody meant to
# read.
SPLIT_COLUMN = {
    c.SPLIT_TIME: "split_time",
    c.SPLIT_ENTITY: "split_entity",
    c.SPLIT_COMBINED: "split_combined",
}


@safe([])
def members(dataset_id: int, *, method: str = c.SPLIT_COMBINED,
            split: str | None = None, limit: int = MAX_MEMBERS) -> list:
    col = SPLIT_COLUMN.get(method)
    if not col:
        return []
    where, args = ["dataset_id = ?"], [int(dataset_id)]
    if split:
        where.append(f"{col} = ?")
        args.append(split)
    return engine.query(
        f"SELECT *, {col} AS split FROM learning_dataset_members "
        "WHERE " + " AND ".join(where)
        + " ORDER BY reference_ts ASC, example_id ASC LIMIT ?",
        tuple(args) + (int(limit),)) or []


@safe({})
def health() -> dict:
    """Cheap and bounded: five counts, each one index-served."""
    return {
        "datasets": engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_datasets", default=0) or 0,
        "ready": engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_datasets WHERE readiness = ?",
            (c.READY,), default=0) or 0,
        "not_ready": engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_datasets WHERE readiness = ?",
            (c.NOT_READY,), default=0) or 0,
        "newest_at": engine.scalar(
            "SELECT MAX(created_at) AS n FROM learning_datasets",
            default=None),
        "note": ("a dataset version is frozen: its rows are a table, not a "
                 "query, and the same definition returns the same dataset "
                 "rather than building a second one"),
    }

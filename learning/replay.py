"""Walk history in order, ask the model what it would have said, compare.

A holdout score and a replay score answer different questions, and the easy
one is the one a reader quotes. A holdout is a SAMPLE of the dataset chosen
by a hash and a date; a replay is the dataset in the order it happened,
restricted to moments the model could not have seen when it was fitted.

Three rules, each with a column behind it:

- **The features come from the frozen snapshot, never from today.**
  `learning_features` rows are stamped `as_of` and were written when the
  example was built. Nothing here re-derives a feature, re-reads a market
  or opens a socket -- and `datasets.leakage` has already asserted that no
  frozen feature was computed after the moment it describes.
- **Anything at or before the training cutoff is SKIPPED, and counted.**
  Replaying a model over rows it was fitted on is a memory test with a
  performance metric's name on it. `skipped_trained` is on the row so the
  restriction is visible rather than assumed.
- **Concentration is reported.** Apparent performance carried by six
  wallets seen forty times each is not performance, and a replay that
  reports only an aggregate hides exactly that. §13.
"""
from __future__ import annotations

import hashlib
import time

from data import engine
from data.repo import safe
from . import candidates as CA
from . import contract as c
from . import datasets as D
from . import evaluation as ev
from . import models as M
from . import training

# Bounded, and the bound is reported. A replay that silently stopped at five
# thousand rows would read as "we replayed the whole window".
MAX_REPLAY = 5000

# Windows the by-period breakdown is cut into. Fixed rather than derived so
# two replays of the same model are comparable.
BUCKETS = 6

# What a replay may be grouped by. §13.
G_WALLET = "wallet"
G_TOKEN = "token"
G_DEPLOYER = "deployer"
G_CLUSTER = "cluster"
GROUPS = (G_WALLET, G_TOKEN, G_DEPLOYER, G_CLUSTER)

# The `learning_examples` column each group reads. A dict rather than an
# f-string: `grouped_by` arrives from a route.
GROUP_COLUMN = {G_WALLET: "wallet", G_TOKEN: "token",
                G_DEPLOYER: "deployer", G_CLUSTER: "cluster_id"}


def _now() -> int:
    return int(time.time())


def _key(model_key: str, dataset_id, frm: int, to: int, grouped) -> str:
    seed = f"{model_key}:{dataset_id}:{frm}:{to}:{grouped or ''}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


@safe({"state": "UNAVAILABLE", "why": "the replay raised"})
def replay(model_key: str, *, dataset_id: int | None = None,
           window_from: int | None = None, window_to: int | None = None,
           grouped_by: str | None = None, limit: int = MAX_REPLAY,
           now: int | None = None) -> dict:
    """Replay one model over one window of one frozen dataset.

    Defaults to the model's own dataset and everything after its training
    cutoff, which is the only window whose numbers are evidence about
    anything the model had not already seen.
    """
    now = int(now or _now())
    model = M.load(str(model_key))
    if not model:
        return {"state": c.UNAVAILABLE, "why": f"no model {model_key!r}"}
    if grouped_by and grouped_by not in GROUPS:
        return {"state": c.UNAVAILABLE,
                "why": f"{grouped_by!r} is not one of {GROUPS}"}
    ds_id = int(dataset_id or model.get("dataset_id") or 0)
    ds = D.get(ds_id) if ds_id else None
    if not ds:
        return {"state": c.UNAVAILABLE,
                "why": "this model has no frozen dataset to replay over. It "
                       "was fitted before there were dataset versions"}
    spec = M.TARGETS.get(model["target"]) or {}
    if not spec:
        return {"state": c.UNAVAILABLE, "why": "unknown target"}
    if not (model.get("params") or {}).get("w") and model["kind"] != "base_rate":
        return {"state": c.INSUFFICIENT_DATA,
                "why": "a refused model has no weights and nothing to replay"}

    cutoff = int(model.get("training_cutoff") or 0)
    frm = int(window_from if window_from is not None else cutoff)
    to = int(window_to if window_to is not None else now)
    if to <= frm:
        return {"state": c.UNAVAILABLE,
                "why": f"the window ends at or before it starts ({frm}-{to})"}

    picked = post_cutoff_rows(ds_id, cutoff, frm, to, limit=limit)
    if picked.get("state") == c.INSUFFICIENT_DATA:
        return {"state": c.INSUFFICIENT_DATA, "why": picked.get("why")}
    chosen = picked["rows"]
    skipped_trained = picked["skipped_trained"]
    outside = picked["outside_window"]
    truncated = picked["truncated"]

    if not chosen:
        return _store(model, ds, frm, to, grouped_by, {
            "state": c.INSUFFICIENT_DATA, "sample": 0,
            "why": (f"nothing in the window is after the training cutoff. "
                    f"{skipped_trained} members were at or before it and "
                    f"{outside} fell outside the window"),
            "skipped_trained": skipped_trained, "outside_window": outside,
        }, now)

    is_class = spec["kind"] == c.EVAL_CLASSIFICATION
    preds = training._predict_all(model, spec, chosen)
    usable = [(r, p) for r, p in zip(chosen, preds) if p is not None]
    unpriceable = len(chosen) - len(usable)

    if is_class:
        metrics = ev.classification([r["label"] for r, _p in usable],
                                    [p for _r, p in usable],
                                    excluded=unpriceable)
    else:
        metrics = ev.regression([r["outcome"] for r, _p in usable],
                                [p for _r, p in usable],
                                excluded=unpriceable)
    metrics["context"] = ev.context(
        horizon=spec["horizon"],
        population=f"{ds['population']} examples replayed in chain order, "
                   f"restricted to moments after the training cutoff",
        split_method=ds["split_method"], entity_isolated=False,
        maturity=c.MATURE,
        coverage={"entities": len({(r["chain"], r["entity_id"])
                                   for r, _p in usable})})

    return _store(model, ds, frm, to, grouped_by, {
        "state": c.AVAILABLE if usable else c.INSUFFICIENT_DATA,
        "sample": len(usable), "matured": len(usable),
        "unpriceable": unpriceable, "skipped_trained": skipped_trained,
        "outside_window": outside, "truncated": truncated,
        "metrics": metrics,
        "entities": concentration(usable),
        "by_window": _by_window(usable, is_class, frm, to),
        "grouped": _grouped(usable, grouped_by, ds_id) if grouped_by else None,
        "why": ("replayed in reference order over moments after the model's "
                "training cutoff. The features are the ones frozen at each "
                "T0; nothing was re-read"),
    }, now)


@safe({"rows": [], "state": "INSUFFICIENT_DATA",
       "why": "the row selection raised"})
def post_cutoff_rows(dataset_id: int, cutoff: int, frm: int, to: int, *,
                     limit: int = MAX_REPLAY) -> dict:
    """The frozen members a model did NOT see, in order, with their vectors.

    Extracted from `replay` rather than copied, because Phase 7.1 needs the
    same selection to write out-of-sample shadow predictions and two places
    deciding "which rows was this model not fitted on" would drift into
    disagreeing about what a shadow figure means.

    `CA.rows_of` reads `learning_dataset_members` joined to the feature rows
    stamped at each example's own T0, so nothing here re-derives a feature
    from today's store.
    """
    got = CA.rows_of(int(dataset_id))
    rows = got.get("rows") or []
    if not rows:
        return {"rows": [], "state": c.INSUFFICIENT_DATA,
                "why": "no frozen members", "skipped_trained": 0,
                "outside_window": 0, "truncated": 0}
    chosen, skipped_trained, outside = [], 0, 0
    for r in sorted(rows, key=lambda x: x["reference_ts"]):
        ts = int(r["reference_ts"])
        if ts <= int(cutoff or 0):
            # Fitted on, or contemporaneous with the fit. Not evidence.
            skipped_trained += 1
            continue
        if ts < int(frm) or ts > int(to):
            outside += 1
            continue
        chosen.append(r)
    truncated = max(0, len(chosen) - int(limit))
    return {"rows": chosen[:int(limit)], "state": c.AVAILABLE,
            "skipped_trained": skipped_trained, "outside_window": outside,
            "truncated": truncated, "considered": len(rows)}


# ------------------------------------------- out-of-sample shadow (7.1) ----

@safe({"written": 0, "state": "UNAVAILABLE", "why": "the OOS pass raised"})
def shadow_pass(model_key: str, *, limit: int = 500,
                now: int | None = None) -> dict:
    """Write predictions on rows this model was NOT fitted on. THE OOS source.

    §8: the replay pipeline already selects exactly these rows and already
    rebuilds each vector from the features frozen at that observation's T0,
    so this reuses it rather than growing a second definition of
    "post-training". What it adds is that the prediction is WRITTEN, before
    the outcome is joined to it -- `training.settle` stamps that later, in
    its own pass, which is the property that makes a shadow figure different
    from a holdout figure measured over the same rows.

    Idempotent by the table's own UNIQUE (model_id, example_id): a second
    run over the same window writes nothing rather than inflating the log.
    """
    now = int(now or _now())
    model = M.load(str(model_key))
    if not model:
        return {"written": 0, "state": c.UNAVAILABLE,
                "why": f"no model {model_key!r}"}
    if not model.get("dataset_id"):
        return {"written": 0, "state": c.UNAVAILABLE,
                "why": "this model has no frozen dataset, so no prediction "
                       "about it can be shown to be out of sample"}
    if model.get("status") not in (c.SHADOW, c.VALIDATED, c.PROMOTION_PENDING,
                                   c.ACTIVE):
        return {"written": 0, "state": c.INSUFFICIENT_DATA,
                "why": f"a {model.get('status')} model does not predict"}
    if model.get("refused_why") or not (model.get("params") or {}):
        return {"written": 0, "state": c.INSUFFICIENT_DATA,
                "why": model.get("refused_why")
                or "this model has no fitted parameters"}
    spec = M.TARGETS.get(model["target"]) or {}
    if not spec:
        return {"written": 0, "state": c.UNAVAILABLE,
                "why": "the model names an unknown target"}

    ds = D.get(int(model["dataset_id"])) or {}
    method = ds.get("split_method") or c.SPLIT_COMBINED
    cutoff = int(model.get("training_cutoff") or 0)
    picked = post_cutoff_rows(int(model["dataset_id"]), cutoff, cutoff + 1,
                              now, limit=MAX_REPLAY)
    rows = picked.get("rows") or []
    if not rows:
        return {"written": 0, "state": c.INSUFFICIENT_DATA,
                "considered": picked.get("considered", 0),
                "skipped_trained": picked.get("skipped_trained", 0),
                "why": c.NO_OOS}

    # Already written, read ONCE. `engine.execute` returns True for a
    # statement that RAN, and an ON CONFLICT DO NOTHING runs perfectly while
    # writing nothing -- counting successful statements reported five
    # hundred rows that were never inserted, in this exact table, in phase 4.
    done = {r["example_id"] for r in (engine.query(
        "SELECT example_id FROM learning_predictions WHERE model_id=?",
        (int(model["id"]),)) or [])}
    members = {int(m["example_id"]): dict(m) for m in D.members(
        int(model["dataset_id"]), method=method)}

    subset, states = [], []
    for r in rows:
        if r["id"] in done:
            continue
        state = CA.classify_one(members.get(int(r["id"])),
                                int(r["reference_ts"]), cutoff, method)
        # Only the rows that ARE evidence are written by this pass. A
        # TRAINING or VALIDATION row after the cutoff cannot exist by
        # construction for TRAIN, and for VALIDATION it can -- writing it
        # here and labelling it VALIDATION would be honest and useless, so
        # it is left to `shadow_predict` to write if it wants to.
        if state != c.OOS:
            continue
        subset.append(r)
        states.append(state)
        if len(subset) >= int(limit):
            break
    if not subset:
        return {"written": 0, "state": c.INSUFFICIENT_DATA,
                "already": len(done), "why": c.NO_OOS}

    before = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_predictions WHERE model_id=? "
        "AND oos_state=?", (int(model["id"]), c.OOS), default=0) or 0
    preds = training._predict_all(model, spec, subset)
    is_class = spec["kind"] == c.EVAL_CLASSIFICATION
    for r, p, state in zip(subset, preds, states):
        if p is None:
            continue
        prob = p if is_class else None
        engine.execute(
            "INSERT INTO learning_predictions(model_id,example_id,model_key,"
            "target,horizon,reference_ts,prediction,probability,band,"
            "feature_version,dataset_version,split,predicted_at,evaluation,"
            "oos_state,dataset_id,training_cutoff) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (model_id, example_id) DO NOTHING",
            (int(model["id"]), int(r["id"]), model["model_key"],
             model["target"], spec["horizon"], int(r["reference_ts"]), p,
             prob, training._band(prob), model["feature_version"],
             model["dataset_version"],
             (members.get(int(r["id"])) or {}).get(
                 D.SPLIT_COLUMN.get(method) or "split_combined"),
             now, "PENDING", state, int(model["dataset_id"]), cutoff),
            write=True)
    # Counted by reading the table, not by counting statements that ran.
    # `ON CONFLICT DO NOTHING` runs perfectly while writing nothing, and a
    # pass that reported five hundred rows it had not inserted is a bug this
    # exact table has already produced once.
    after = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_predictions WHERE model_id=? "
        "AND oos_state=?", (int(model["id"]), c.OOS), default=0) or 0
    return {
        "written": max(0, int(after) - int(before)),
        "oos_rows": int(after), "state": c.AVAILABLE,
        "considered": picked.get("considered", 0),
        "skipped_trained": picked.get("skipped_trained", 0),
        "model_key": str(model_key), "training_cutoff": cutoff,
        "why": ("predictions on rows strictly after the moment this model "
                "last saw, from the features frozen at each of those "
                "moments. The outcome is joined later, by `settle`"),
    }


# --------------------------------------------------------- concentration ---

def concentration(pairs: list, top: int = 5) -> dict:
    """Unique entities, repeated observations, and the share the top few carry.

    §13 exists because a model can look good by being right about six
    wallets it saw forty times each. An aggregate cannot show that and a
    count of rows actively hides it.
    """
    seen: dict = {}
    for r, _p in pairs:
        seen[(r["chain"], r["entity_id"])] = seen.get(
            (r["chain"], r["entity_id"]), 0) + 1
    n = len(pairs)
    counts = sorted(seen.values(), reverse=True)
    top_n = sum(counts[:top])
    return {
        "observations": n,
        "unique_entities": len(seen),
        "repeated_entities": sum(1 for v in counts if v > 1),
        "max_observations_for_one_entity": counts[0] if counts else 0,
        "observations_per_entity": (round(n / len(seen), 2) if seen else None),
        "top_entities": top,
        "top_share_pct": (round(100.0 * top_n / n, 1) if n else None),
        "why": ("a replay whose observations concentrate on a handful of "
                "entities is measuring those entities. The share is "
                "reported rather than corrected for, because correcting it "
                "would be inventing a population"),
    }


def _by_window(pairs: list, is_class: bool, frm: int, to: int) -> list:
    """Performance cut into equal periods, each with its own sample.

    Equal periods rather than equal counts: the question is whether the
    model held up over TIME, and buckets sized by row count would hide a
    quiet month inside a busy one.
    """
    span = max(1, to - frm)
    width = max(1, span // BUCKETS)
    out = []
    for b in range(BUCKETS):
        lo = frm + b * width
        hi = (frm + (b + 1) * width) if b < BUCKETS - 1 else to
        inside = [(r, p) for r, p in pairs if lo <= r["reference_ts"] <= hi]
        if not inside:
            out.append({"from": lo, "to": hi, "sample": 0, "metric": None,
                        "why": "nothing happened in this period"})
            continue
        if is_class:
            got = ev.classification([r["label"] for r, _p in inside],
                                    [p for _r, p in inside])
            value, name = got.get("roc_auc"), "roc_auc"
        else:
            got = ev.regression([r["outcome"] for r, _p in inside],
                                [p for _r, p in inside])
            value, name = got.get("mae"), "mae"
        out.append({"from": lo, "to": hi, "sample": len(inside),
                    "metric_name": name, "metric": value,
                    "base_rate": got.get("base_rate"),
                    "entities": len({(r["chain"], r["entity_id"])
                                     for r, _p in inside})})
    return out


@safe([])
def _grouped(pairs: list, grouped_by: str, dataset_id: int) -> list:
    """The same replay, grouped by wallet, token, deployer or cluster.

    The grouping key comes off `learning_examples`, which is the row the
    example was built from -- the member table carries the ENTITY, which
    for a token target is the token, so grouping by deployer needs the
    example. Bounded to the members of this dataset.
    """
    col = GROUP_COLUMN[grouped_by]
    ids = [int(r["id"]) for r, _p in pairs]
    keys: dict = {}
    for i in range(0, len(ids), CA.FEATURE_CHUNK):
        chunk = ids[i:i + CA.FEATURE_CHUNK]
        marks = ",".join(["?"] * len(chunk))
        for row in engine.query(
                f"SELECT id, {col} AS k FROM learning_examples "
                f"WHERE id IN ({marks})", tuple(chunk)) or []:
            keys[int(row["id"])] = row["k"]

    buckets: dict = {}
    for r, p in pairs:
        k = keys.get(int(r["id"]))
        if k is None:
            # An example with no deployer recorded is UNKNOWN, not a group
            # of its own called "None" -- a bucket named after a missing
            # value reads as an entity.
            k = c.UNKNOWN
        buckets.setdefault(str(k), []).append((r, p))
    out = []
    for k, rows in sorted(buckets.items(), key=lambda kv: -len(kv[1]))[:25]:
        labels = [r["label"] for r, _p in rows]
        out.append({
            "group": k, "observations": len(rows),
            "positives": sum(1 for y in labels if y >= 0.5),
            "mean_prediction": round(sum(p for _r, p in rows) / len(rows), 4),
            "mean_outcome": round(
                sum(r["outcome"] for r, _p in rows) / len(rows), 4),
        })
    return out


# ------------------------------------------------------------- the record --

def _store(model: dict, ds: dict, frm: int, to: int, grouped, body: dict,
           now: int) -> dict:
    key = _key(model["model_key"], ds["id"], frm, to, grouped)
    engine.execute(
        "INSERT INTO learning_replays(replay_key,model_id,model_key,"
        "dataset_id,target,horizon,grouped_by,window_from,window_to,sample,"
        "matured,not_mature,unavailable,skipped_trained,outside_window,"
        "metrics,entities,"
        "by_window,concentration,bounded,state,why,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (replay_key) DO UPDATE SET sample=excluded.sample, "
        "matured=excluded.matured, metrics=excluded.metrics, "
        "entities=excluded.entities, by_window=excluded.by_window, "
        "concentration=excluded.concentration, state=excluded.state, "
        "why=excluded.why, created_at=excluded.created_at",
        (key, int(model["id"]), model["model_key"], int(ds["id"]),
         model["target"], model.get("horizon"), grouped, frm, to,
         int(body.get("sample") or 0), int(body.get("matured") or 0), 0,
         int(body.get("unpriceable") or 0),
         int(body.get("skipped_trained") or 0),
         int(body.get("outside_window") or 0),
         engine.encode(body.get("metrics") or {}),
         engine.encode(body.get("entities") or {}),
         engine.encode(body.get("by_window") or []),
         engine.encode(body.get("grouped") or []),
         1, body.get("state"), (body.get("why") or "")[:400], now),
        write=True)
    return {**body, "replay_key": key, "model_key": model["model_key"],
            "dataset_id": int(ds["id"]), "window_from": frm, "window_to": to,
            "grouped_by": grouped, "bounded": True, "max_rows": MAX_REPLAY}


@safe([])
def listing(model_key: str | None = None, limit: int = 50) -> list:
    if model_key:
        rows = engine.query(
            "SELECT * FROM learning_replays WHERE model_key = ? "
            "ORDER BY created_at DESC LIMIT ?",
            (str(model_key), int(limit))) or []
    else:
        rows = engine.query(
            "SELECT * FROM learning_replays ORDER BY created_at DESC "
            "LIMIT ?", (int(limit),)) or []
    out = []
    for r in rows:
        row = dict(r)
        for k in ("metrics", "entities", "by_window", "concentration"):
            row[k] = engine.decode(row.get(k))
        out.append(row)
    return out


@safe({})
def health() -> dict:
    return {
        "replays": engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_replays", default=0) or 0,
        "newest_at": engine.scalar(
            "SELECT MAX(created_at) AS n FROM learning_replays",
            default=None),
        "bounded_to": MAX_REPLAY,
        "why": ("a replay reads only features that were frozen at each T0 "
                "and never opens a socket"),
    }

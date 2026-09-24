"""Baselines, and a registry that records what each one was fitted on.

Deliberately small arithmetic: logistic regression, linear regression and a
base-rate predictor, all in plain Python. Not because a library would be
wrong, but because a model nobody can read is a model nobody can audit, and
the question this phase has to answer is "is the DATA any good?" -- which a
simple model answers more honestly than a complicated one. A gradient-boosted
tree that scores well on a leaky dataset scores well; a logistic regression
that beats the base rate by two points on a clean one is information.

**The base rate is not a formality.** It predicts the training frequency for
every row, ignoring the features entirely. Any model that cannot beat it has
learned nothing, and reporting one that does not beat it as "78% accurate"
-- which it will be, on an imbalanced target -- is the most common way this
kind of work misleads.

**Missing is not zero, here either.** Every feature enters the vector twice:
the value, and a flag saying whether it was known. A missing value is filled
with the TRAINING median so the arithmetic has a number, and the flag lets
the model learn that the absence itself is informative -- which, in a store
whose coverage is uneven, it very often is. Filling with 0 and saying nothing
would teach the model that unknown wallets are worthless wallets.

**No model becomes ACTIVE.** There is no such status. Nothing reads a
prediction.
"""
from __future__ import annotations

import json
import math
import time

from data import engine
from data.repo import safe
from . import contract as c

# ----------------------------------------------------------- the targets --
#
# Five, one per question worth asking, and never one combined score. A model
# that predicts "is this good" has been asked a question with no denominator.
TARGETS = {
    "token_up_24h": {
        "metric": "forward_return_pct", "horizon": "24h",
        "kind": c.EVAL_CLASSIFICATION, "positive_when": "> 0",
        "entity": c.E_TOKEN,
        "asks": "did the token's price end the 24 hours above where it "
                "started, measured against the reading frozen at T0",
    },
    "token_return_24h": {
        "metric": "forward_return_pct", "horizon": "24h",
        "kind": c.EVAL_REGRESSION, "entity": c.E_TOKEN,
        "asks": "how far the price moved over 24 hours, as a percentage of "
                "the reading frozen at T0",
    },
    "liquidity_survives_24h": {
        "metric": "liquidity_survived", "horizon": "24h",
        "kind": c.EVAL_CLASSIFICATION, "positive_when": "== 1",
        "entity": c.E_TOKEN,
        "asks": "was at least half the liquidity still there a day later",
    },
    "signal_corroborated_6h": {
        "metric": "signal_corroborated", "horizon": "6h",
        "kind": c.EVAL_CLASSIFICATION, "positive_when": "== 1",
        "entity": c.E_TOKEN,
        "asks": "did any OTHER wallet this bot watches buy the same token "
                "within six hours. Corroboration, never correctness",
    },
    "wallet_holds_24h": {
        "metric": "position_exited", "horizon": "24h",
        "kind": c.EVAL_CLASSIFICATION, "positive_when": "== 0",
        "entity": c.E_WALLET,
        "asks": "did the wallet avoid selling within a day. On EVM an absent "
                "sell is weak evidence, and the example's data state says so",
    },
}

# The features a model may read, named one by one.
#
# A list rather than "every numeric field" on purpose: a wildcard would have
# swept up whatever a feature builder added next, including something that
# turned out to carry the future. Every name here has been looked at.
FEATURE_SPEC = {
    c.F_WALLET: ("trade_count", "buys", "sells", "unique_tokens",
                 "unique_venues", "wallet_age_s", "dormant_s", "active_days",
                 "tx_7d", "tx_30d", "tx_90d", "median_gap_s",
                 "realised_usd", "volume_usd", "median_trade_usd",
                 "positions_open", "positions_closed", "graded", "win_rate",
                 "avg_return_pct", "avg_loss_pct", "median_hold_s",
                 "this_token_position_usd", "this_token_buys"),
    c.F_TOKEN: ("price_usd", "mcap_usd", "liquidity_usd", "volume24h_usd",
                "age_s", "observed_wallets", "observed_buys",
                "observed_buy_usd", "liquidity_to_mcap"),
    c.F_DEPLOYER: ("prior_deployments", "days_since_last",
                   "median_launch_liquidity_usd", "liquidity_sample"),
    c.F_FUNDING: ("edges", "from_named_service", "from_a_wallet",
                  "seconds_since_funding", "seconds_since_wallet_funding",
                  "median_funding_usd", "distinct_funders"),
    c.F_CLUSTER: ("relationships", "shared_funder_links", "cotrading_links",
                  "clusters_existing"),
    c.F_SIGNAL: ("priority", "seen_count", "intel_signal_score",
                 "intel_buy_significance", "intel_wallet_quality",
                 "intel_buy_usd", "intel_ratio_mcap", "intel_ratio_liquidity",
                 "intel_token_age_sec", "intel_graded_positions",
                 "intel_win_rate", "intel_gap_sec", "intel_conviction_score"),
}


def feature_names() -> list:
    """Every column, in a fixed order. The order is part of the model."""
    out = []
    for fam in sorted(FEATURE_SPEC):
        for name in FEATURE_SPEC[fam]:
            out.append(f"{fam}.{name}")
            out.append(f"{fam}.{name}__known")
    return out


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def vector(families: dict) -> tuple[list, list]:
    """(values with None for unknown, known-flags). Never a zero for missing."""
    vals, flags = [], []
    for fam in sorted(FEATURE_SPEC):
        payload = ((families.get(fam) or {}).get("payload") or {})
        for name in FEATURE_SPEC[fam]:
            v = _num(payload.get(name))
            vals.append(v)
            flags.append(1.0 if v is not None else 0.0)
    return vals, flags


def interleave(vals: list, flags: list, fills: list) -> list:
    """One row, with unknowns filled from the TRAINING median and flagged.

    From the training median and nowhere else. Filling from the median of the
    set being predicted would let the test set inform its own features, which
    is leakage of the quietest kind -- no future data crosses, only the
    distribution, and the model still scores better than it should.
    """
    row = []
    for v, k, fill in zip(vals, flags, fills):
        row.append(v if v is not None else fill)
        row.append(k)
    return row


def fills_from(rows: list) -> list:
    """The per-column median over the TRAINING rows. Zero only if nothing
    in the column was ever known -- and then the flag carries the meaning."""
    if not rows:
        return []
    width = len(rows[0][0])
    out = []
    for i in range(width):
        seen = sorted(r[0][i] for r in rows if r[0][i] is not None)
        out.append(seen[len(seen) // 2] if seen else 0.0)
    return out


# ------------------------------------------------------------ the fitters --

class Standardiser:
    """Mean and spread from the training rows only. Stored with the model.

    Without it a feature measured in dollars swamps one measured as a rate,
    and the fit reports that market cap is everything.
    """

    def __init__(self, rows: list):
        self.n = len(rows)
        width = len(rows[0]) if rows else 0
        self.mean, self.sd = [], []
        for i in range(width):
            col = [r[i] for r in rows]
            m = sum(col) / len(col) if col else 0.0
            var = sum((x - m) ** 2 for x in col) / len(col) if col else 0.0
            self.mean.append(m)
            # A column that never varies contributes nothing; a spread of
            # zero would divide by it.
            self.sd.append(math.sqrt(var) or 1.0)

    def apply(self, row: list) -> list:
        return [(x - m) / s for x, m, s in zip(row, self.mean, self.sd)]

    def as_dict(self) -> dict:
        return {"mean": self.mean, "sd": self.sd, "n": self.n}


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


def fit_logistic(rows: list, labels: list, *, epochs: int = 300,
                 lr: float = 0.1, l2: float = 1e-3) -> dict:
    """Plain gradient descent with L2. Deterministic: no shuffling, no seed.

    Deterministic because a model whose numbers move between two runs over
    the same data cannot be compared with anything, including itself.
    """
    if not rows:
        return {}
    width = len(rows[0])
    w = [0.0] * width
    b = 0.0
    n = float(len(rows))
    for _ in range(epochs):
        gw = [0.0] * width
        gb = 0.0
        for row, y in zip(rows, labels):
            p = _sigmoid(sum(wi * xi for wi, xi in zip(w, row)) + b)
            err = p - y
            for i, xi in enumerate(row):
                gw[i] += err * xi
            gb += err
        for i in range(width):
            w[i] -= lr * (gw[i] / n + l2 * w[i])
        b -= lr * (gb / n)
    return {"w": w, "b": b, "epochs": epochs, "lr": lr, "l2": l2}


def fit_linear(rows: list, values: list, *, epochs: int = 400,
               lr: float = 0.05, l2: float = 1e-3) -> dict:
    if not rows:
        return {}
    width = len(rows[0])
    w = [0.0] * width
    b = sum(values) / len(values)
    n = float(len(rows))
    for _ in range(epochs):
        gw = [0.0] * width
        gb = 0.0
        for row, y in zip(rows, values):
            pred = sum(wi * xi for wi, xi in zip(w, row)) + b
            err = pred - y
            for i, xi in enumerate(row):
                gw[i] += err * xi
            gb += err
        for i in range(width):
            w[i] -= lr * (gw[i] / n + l2 * w[i])
        b -= lr * (gb / n)
    return {"w": w, "b": b, "epochs": epochs, "lr": lr, "l2": l2}


def predict_logistic(params: dict, row: list):
    """None for a model with no weights, never a number.

    A refused model is a registry row with its counts and no parameters.
    Reaching into it for `w` raised a KeyError from inside the arithmetic --
    an exception shape that says "bug" about a state that is completely
    ordinary. Returning None says "this model has nothing to say", which is
    the truth and which a caller can render.
    """
    w = params.get("w")
    if not w:
        return None
    return _sigmoid(sum(wi * xi for wi, xi in zip(w, row))
                    + float(params.get("b") or 0.0))


def predict_linear(params: dict, row: list):
    w = params.get("w")
    if not w:
        return None
    return sum(wi * xi for wi, xi in zip(w, row)) + float(params.get("b") or 0.0)


def predict_rate(params: dict, row: list) -> float:
    """The training base rate, for everybody. The number to beat."""
    return float(params.get("rate") or 0.0)


KINDS = {
    "logistic": (fit_logistic, predict_logistic),
    "linear": (fit_linear, predict_linear),
    "base_rate": (None, predict_rate),
}


# ------------------------------------------------------------- the registry --

def _now() -> int:
    return int(time.time())


def model_key(name: str, target: str, version: int) -> str:
    return f"{name}:{target}:v{int(version)}"


@safe(None)
def register(*, name: str, kind: str, target: str, horizon: str | None,
             split_method: str, train_n: int, validation_n: int,
             holdout_n: int, positive_n: int, base_rate, features_used: list,
             params: dict, refused_why: str = "",
             status: str = c.CANDIDATE, training_cutoff: int | None = None,
             version: int = 1) -> dict:
    """Record a model, fitted or refused. A refusal is a row too.

    A refusal that leaves no trace looks exactly like a model nobody tried to
    fit, and "we did not have enough data" is the most useful thing this
    layer can say in its first months.
    """
    spec = TARGETS.get(target) or {}
    key = model_key(name, target, version)
    now = _now()
    if status not in c.MODEL_STATUSES:
        status = c.CANDIDATE
    engine.execute(
        "INSERT INTO learning_models(model_key,name,kind,target,target_kind,"
        "horizon,version,status,dataset_version,feature_version,split_method,"
        "training_cutoff,train_n,validation_n,holdout_n,positive_n,base_rate,"
        "features_used,params,metrics,calibration,refused_why,created_at,"
        "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (model_key) DO UPDATE SET "
        "status=excluded.status, train_n=excluded.train_n, "
        "validation_n=excluded.validation_n, holdout_n=excluded.holdout_n, "
        "positive_n=excluded.positive_n, base_rate=excluded.base_rate, "
        "params=excluded.params, refused_why=excluded.refused_why, "
        "training_cutoff=excluded.training_cutoff, updated_at=excluded.updated_at",
        (key, name, kind, target, spec.get("kind", c.EVAL_CLASSIFICATION),
         horizon, int(version), status, c.DATASET_VERSION,
         c.FEATURE_SCHEMA_VERSION, split_method, training_cutoff,
         int(train_n), int(validation_n), int(holdout_n), int(positive_n),
         base_rate, engine.encode(features_used), engine.encode(params),
         engine.encode({}), engine.encode({}), refused_why or None, now, now),
        write=True)
    return engine.one("SELECT * FROM learning_models WHERE model_key=?", (key,))


# The two statuses this function will not write, whatever it is asked.
#
# They are the lifecycle's operator gate, and this is the ONLY generic status
# setter in the repository -- so refusing them here is what makes "no worker
# may promote a model" a property of the code rather than a convention.
# `learning/promotion.py` writes them through its own path, which cannot be
# called without an operator's name.
#
# Before Phase 7 the same protection was spelled "ACTIVE is not in the
# vocabulary". That version could not survive the lifecycle needing the
# word; this one can, because it does not depend on a constant being absent.
OPERATOR_ONLY = frozenset({c.PROMOTION_PENDING, c.ACTIVE})


@safe(False)
def set_status(model_key_: str, status: str, why: str = "") -> bool:
    """Move a model between the states a machine is allowed to move it to.

    PROMOTION_PENDING and ACTIVE are refused outright: a caller asking for
    either gets False rather than a typo that promotes a model nothing is
    ready to trust. REJECTED and RETIRED are writable here because a machine
    may stop trusting a model on its own; nothing may start.

    **`why` lands in `refused_why`, and that column is load-bearing.**
    `shadow_predict` reads a non-empty `refused_why` as "this model was
    refused for want of data" and declines to predict -- so a progress note
    passed here does not annotate the move, it disables the model. Pass one
    only when the status really is a refusal.
    """
    if status not in c.MODEL_STATUSES or status in OPERATOR_ONLY:
        return False
    row = engine.one("SELECT status FROM learning_models WHERE model_key=?",
                     (str(model_key_),))
    if not row:
        return False
    was = row.get("status") or c.CANDIDATE
    if status == was:
        return True
    # A permissive setter beside a promotion gate is a door beside the gate.
    # REJECTED and RETIRED lead nowhere, so a model cannot be quietly
    # resurrected into SHADOW by a pass that found it convenient.
    if status not in c.MODEL_TRANSITIONS.get(was, ()):
        return False
    engine.execute(
        "UPDATE learning_models SET status=?, refused_why=COALESCE(?, "
        "refused_why), updated_at=? WHERE model_key=?",
        (status, why or None, _now(), str(model_key_)), write=True)
    # The statement RUNNING is not the row MOVING. `bool(engine.execute(...))`
    # was True for a model_key that does not exist, which a caller reads as
    # a confirmation.
    return (engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_models WHERE model_key=? "
        "AND status=?", (str(model_key_), status), default=0) or 0) > 0


@safe(1)
def next_version(name: str, target: str) -> int:
    """The next free version integer for this (name, target) lineage.

    `model_key` is `name:target:vN` and `register` upserts on it, so a
    lifecycle that always passed version=1 would OVERWRITE the model it was
    meant to succeed -- and "never delete historical model versions" would
    be false while looking true, because the row count never changed.
    """
    got = engine.scalar(
        "SELECT MAX(version) AS n FROM learning_models WHERE name=? "
        "AND target=?", (str(name), str(target)), default=0) or 0
    return int(got) + 1


# Only these. A lineage update built from arbitrary keyword names would be a
# column name coming in from a caller, and eventually from a route.
LINEAGE_COLUMNS = (
    "dataset_id", "stage", "seed", "algorithm", "hyperparams", "rows_hash",
    "definition_hash", "code_version", "baseline_key", "parent_model_key",
    "entity_holdout_n", "combined_holdout_n", "nansen_state", "metrics",
    "calibration", "drift_state",
)

JSON_LINEAGE = frozenset({"hyperparams", "metrics", "calibration"})


@safe(False)
def record_lineage(model_key_: str, **fields) -> bool:
    """Write the lineage columns Phase 7 hangs off the Phase 4 registry.

    Separate from `register` rather than folded into it. `register` is
    called by the Phase 4 trainer too, which has no dataset and no seed to
    give, and widening its signature would have meant inventing values for a
    model that genuinely has none. NULL here means "fitted before there was
    a lifecycle", which is the truth and reads as it.
    """
    sets, args = [], []
    for k in LINEAGE_COLUMNS:
        if k not in fields:
            continue
        v = fields[k]
        sets.append(f"{k}=?")
        args.append(engine.encode(v) if k in JSON_LINEAGE else v)
    if not sets:
        return False
    args.extend([_now(), str(model_key_)])
    return bool(engine.execute(
        "UPDATE learning_models SET " + ", ".join(sets)
        + ", updated_at=? WHERE model_key=?", tuple(args), write=True))


@safe([])
def at_stage(stage: str | None = None) -> list:
    """Every ACTIVE model, optionally at one stage.

    Used by the health block and by anything that wants to ask "is a model
    live". The answer in this phase is a list that is either empty or full of
    ACTIVE_SHADOW rows, and nothing on the alert path calls it.
    """
    if stage:
        rows = engine.query(
            "SELECT * FROM learning_models WHERE status=? AND stage=? "
            "ORDER BY promoted_at DESC LIMIT 50", (c.ACTIVE, stage)) or []
    else:
        rows = engine.query(
            "SELECT * FROM learning_models WHERE status=? "
            "ORDER BY promoted_at DESC LIMIT 50", (c.ACTIVE,)) or []
    return [dict(r) for r in rows]


@safe(None)
def by_id(model_id: int) -> dict | None:
    row = engine.one("SELECT * FROM learning_models WHERE id=?",
                     (int(model_id),))
    if not row:
        return None
    out = dict(row)
    out["params"] = engine.decode(out.get("params")) or {}
    return out


@safe([])
def registry(status: str | None = None, target: str | None = None) -> list:
    where, args = ["1=1"], []
    if status:
        where.append("status=?")
        args.append(status)
    if target:
        where.append("target=?")
        args.append(target)
    rows = engine.query(
        "SELECT * FROM learning_models WHERE " + " AND ".join(where)
        + " ORDER BY updated_at DESC LIMIT 200", tuple(args)) or []
    out = []
    for r in rows:
        row = dict(r)
        for k in ("features_used", "params", "metrics", "calibration"):
            row[k] = engine.decode(row.get(k))
        # The weights are not printed. They are a hundred numbers whose only
        # reader is the predictor, and a page that shows them is a page
        # nobody scrolls past.
        if isinstance(row.get("params"), dict):
            row["params"] = {k: v for k, v in row["params"].items()
                             if k not in ("w", "standardiser")}
        row["asks"] = (TARGETS.get(row.get("target")) or {}).get("asks")
        out.append(row)
    return out


@safe(None)
def load(model_key_: str) -> dict | None:
    row = engine.one("SELECT * FROM learning_models WHERE model_key=?",
                     (str(model_key_),))
    if not row:
        return None
    out = dict(row)
    out["params"] = engine.decode(out.get("params")) or {}
    out["features_used"] = engine.decode(out.get("features_used")) or []
    return out


def dump_params(params: dict, std: Standardiser | None, fills: list) -> str:
    """Everything needed to reproduce a prediction, in one JSON column."""
    return json.dumps({**params,
                       "standardiser": std.as_dict() if std else None,
                       "fills": fills})

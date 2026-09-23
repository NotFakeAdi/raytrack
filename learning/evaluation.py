"""Metrics, each arriving with the denominator that makes it a claim.

Every function here returns `sample` alongside its numbers, and the callers
store it in a NOT NULL column. That is the whole design intent: an F1 of 0.81
over nineteen rows and an F1 of 0.74 over nineteen thousand are not two
scores to be ranked, and a table that prints them in the same column invites
exactly that.

Two more things this module refuses to do:

**It does not name a best model.** Comparison is per target, per split, per
horizon, because a model that predicts liquidity survival and one that
predicts a forward return have not been asked the same question and there is
no number that ranks them.

**It does not report accuracy on its own.** On a target where 80% of rows are
positive, predicting "yes" for everything is 80% accurate. The base rate is
carried beside every classification metric so that number can be read for
what it is.
"""
from __future__ import annotations

import math

from . import contract as c


def _safe_div(a, b):
    return (float(a) / float(b)) if b else None


# ------------------------------------------------------- classification ----

def confusion(labels: list, probs: list, threshold: float = 0.5) -> dict:
    tp = fp = tn = fn = 0
    for y, p in zip(labels, probs):
        hit = p >= threshold
        if y >= 0.5 and hit:
            tp += 1
        elif y >= 0.5:
            fn += 1
        elif hit:
            fp += 1
        else:
            tn += 1
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn}


def roc_auc(labels: list, probs: list):
    """Rank-based AUC, ties handled by averaging. None when a class is absent.

    None rather than 0.5: a split with no positive example has not produced a
    coin-flip model, it has produced no measurement, and 0.5 is a number
    somebody will average into a summary.
    """
    pos = [p for y, p in zip(labels, probs) if y >= 0.5]
    neg = [p for y, p in zip(labels, probs) if y < 0.5]
    if not pos or not neg:
        return None
    order = sorted(range(len(probs)), key=lambda i: probs[i])
    ranks = [0.0] * len(probs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and probs[order[j + 1]] == probs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    rsum = sum(r for r, y in zip(ranks, labels) if y >= 0.5)
    n_pos, n_neg = len(pos), len(neg)
    return (rsum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def pr_auc(labels: list, probs: list):
    """Average precision. The one to read when positives are rare."""
    pairs = sorted(zip(probs, labels), key=lambda t: -t[0])
    total_pos = sum(1 for _p, y in pairs if y >= 0.5)
    if not total_pos:
        return None
    tp = seen = 0
    out = 0.0
    for _p, y in pairs:
        seen += 1
        if y >= 0.5:
            tp += 1
            out += tp / seen
    return out / total_pos


def calibration(labels: list, probs: list, bins: int = 5) -> dict:
    """Does a 0.7 mean seven times in ten? Reported per bin, with counts.

    A model can rank perfectly and be badly calibrated, which matters the
    moment anybody reads a probability as a probability. Bins with nothing in
    them are reported as empty rather than dropped, because a model that only
    ever predicts 0.4-0.5 has a shape worth seeing.
    """
    out = []
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        inside = [(y, p) for y, p in zip(labels, probs)
                  if (p >= lo and (p < hi or (b == bins - 1 and p <= hi)))]
        out.append({
            "from": round(lo, 2), "to": round(hi, 2), "n": len(inside),
            "predicted": (sum(p for _y, p in inside) / len(inside)
                          if inside else None),
            "actual": (sum(y for y, _p in inside) / len(inside)
                       if inside else None),
        })
    return {"bins": out,
            "why": "a probability that is not calibrated can still rank "
                   "correctly; the two are different claims and only one of "
                   "them survives being read as a percentage"}


def classification(labels: list, probs: list, *, threshold: float = 0.5,
                   excluded: int = 0) -> dict:
    n = len(labels)
    pos = sum(1 for y in labels if y >= 0.5)
    if not n:
        return {"sample": 0, "state": c.INSUFFICIENT_DATA,
                "why": "no example survived the split and the maturity filter"}
    cm = confusion(labels, probs, threshold)
    prec = _safe_div(cm["tp"], cm["tp"] + cm["fp"])
    rec = _safe_div(cm["tp"], cm["tp"] + cm["fn"])
    f1 = (2 * prec * rec / (prec + rec)) if (prec and rec) else None
    base = _safe_div(pos, n)
    return {
        "sample": n, "positives": pos, "excluded": int(excluded),
        "base_rate": base,
        "accuracy": _safe_div(cm["tp"] + cm["tn"], n),
        "precision": prec, "recall": rec, "f1": f1,
        "roc_auc": roc_auc(labels, probs),
        "pr_auc": pr_auc(labels, probs),
        "lift_over_base": (_safe_div(prec, base) if prec and base else None),
        "confusion": cm,
        "threshold": threshold,
        "calibration": calibration(labels, probs),
        "read_accuracy_against": (
            f"the base rate is {base:.3f}: predicting the majority class for "
            f"every row scores that, so accuracy alone says nothing here"
            if base is not None else "the base rate could not be computed"),
        "state": (c.AVAILABLE if n >= c.MINIMUM_HOLDOUT
                  else c.INSUFFICIENT),
    }


# ------------------------------------------------------------- regression --

def spearman(a: list, b: list):
    """Rank correlation. Robust to the fat tails every return series has."""
    n = len(a)
    if n < 3:
        return None

    def ranks(xs):
        order = sorted(range(len(xs)), key=lambda i: xs[i])
        out = [0.0] * len(xs)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                out[order[k]] = avg
            i = j + 1
        return out

    ra, rb = ranks(a), ranks(b)
    ma, mb = sum(ra) / n, sum(rb) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    da = math.sqrt(sum((x - ma) ** 2 for x in ra))
    db = math.sqrt(sum((y - mb) ** 2 for y in rb))
    return (num / (da * db)) if da and db else None


def regression(actual: list, predicted: list, *, excluded: int = 0) -> dict:
    n = len(actual)
    if not n:
        return {"sample": 0, "state": c.INSUFFICIENT_DATA,
                "why": "no example survived the split and the maturity filter"}
    errs = [p - a for a, p in zip(actual, predicted)]
    mean_a = sum(actual) / n
    # The comparator, same idea as the base rate: predicting the training
    # mean for everything. An R2 below zero means the model is worse than
    # that, which is worth printing rather than hiding behind an MAE.
    ss_res = sum(e * e for e in errs)
    ss_tot = sum((a - mean_a) ** 2 for a in actual)
    return {
        "sample": n, "excluded": int(excluded),
        "mae": sum(abs(e) for e in errs) / n,
        "rmse": math.sqrt(ss_res / n),
        "r2": (1.0 - ss_res / ss_tot) if ss_tot else None,
        "spearman": spearman(actual, predicted),
        "actual_mean": mean_a,
        "actual_median": sorted(actual)[n // 2],
        "predicted_mean": sum(predicted) / n,
        "read_r2_against": "zero, which is what predicting the mean of the "
                           "actual values would score. Below zero is worse "
                           "than that",
        "state": c.AVAILABLE if n >= c.MINIMUM_HOLDOUT else c.INSUFFICIENT,
    }


def context(*, horizon: str, population: str, split_method: str,
            entity_isolated: bool, maturity: str, coverage: dict) -> dict:
    """What every metric block has to be read alongside.

    Stored with the metrics rather than written into a report later, because
    a metric that travels without its context gets quoted without it.
    """
    return {
        "horizon": horizon, "population": population,
        "split_method": split_method, "entity_isolated": bool(entity_isolated),
        "maturity": maturity, "coverage": coverage,
        "caveat": (
            "measured on this bot's own records. The population is what it "
            "chose to observe, not the market, so every rate here is "
            "conditional on that choice"),
    }

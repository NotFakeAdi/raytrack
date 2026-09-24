"""Stored Nansen facts, read for the scan assessor and the learning layer.

Sync, read-only, and it opens no socket. That is the whole design: the
assessor runs inside a bounded pass and a scan writes its rows and returns,
so neither can afford to wait on an outside provider. The enrichment worker
buys facts on its own budget; this reads what it bought.

The consequence is the honest one -- a scan assessed before its enrichment
arrives simply has no Nansen evidence, which is UNKNOWN and reported as
such. It is not a gap worth fixing by making the scan path wait.

EVERYTHING HERE IS BOUNDED ON KNOWLEDGE TIME. A fact retrieved after the
moment being described is excluded rather than included because it happens
to be in the table now, which is the single way an enrichment layer breaks
a point-in-time dataset.
"""
from __future__ import annotations

from data.repo import safe

from . import contract as nc
from . import facts, pit

# §15: Nansen never overrides an axis. It can only ADD evidence to one, and
# the axes it is allowed to touch are named here rather than inferred, so
# "which axes can an outside provider move" has a one-line answer.
AXIS_EVIDENCE = {
    "WALLET_QUALITY": ("nansen_smart_money_holders",
                       "nansen_labeled_holder_share"),
    "COORDINATION": ("nansen_label_diversity",),
    "DATA_COVERAGE": (),
}

NEVER_OVERRIDES = (
    "Nansen evidence is added to an axis. It never sets an axis state on "
    "its own, never moves a verdict by itself, and an axis with only "
    "Nansen evidence stays UNKNOWN -- because a verdict resting on one "
    "outside provider is that provider's verdict, not this bot's"
)


@safe({})
def for_token(chain: str, token: str, *, before: int | None = None) -> dict:
    """What Nansen has said about a token, as of `before`.

    `before` is a knowledge bound, not a filter on the data: a fact
    retrieved after the scan finished was not available to the scan, and
    including it would make the assessment depend on when it happened to
    be re-read.
    """
    rows = facts.for_subject(chain, token, limit=40)
    usable = [r for r in rows
              if not before or int(r.get("knowledge_ts") or 0) <= int(before)]
    by_name: dict = {}
    for r in usable:
        key = (r["name"], r.get("timeframe") or "")
        prev = by_name.get(key)
        if prev is None or int(r["retrieved_at"]) > int(prev["retrieved_at"]):
            by_name[key] = r
    out = {
        "source": nc.SOURCE,
        "facts": {f"{n}@{tf}" if tf else n: {
            "value": r.get("value"), "state": r.get("data_state"),
            "sample": r.get("sample"), "endpoint": r.get("endpoint"),
            "timeframe": r.get("timeframe"),
            "retrieved_at": r.get("retrieved_at"),
            "knowledge_ts": r.get("knowledge_ts"),
            "point_in_time": bool(r.get("point_in_time")),
            "as_of_date": r.get("as_of_date"),
        } for (n, tf), r in by_name.items()},
        "excluded_after_bound": len(rows) - len(usable),
        "bound": before,
    }
    out["state"] = nc.AVAILABLE if out["facts"] else nc.UNKNOWN
    return out


@safe({})
def for_wallets(chain: str, addresses: list, *,
                before: int | None = None) -> dict:
    """Labels for a set of wallets, bounded on knowledge time.

    One query for the whole set. The count of addresses CHECKED is kept
    beside the count labelled, because a share without its denominator is
    the shape that turns "we asked about six" into "six per cent".
    """
    got = facts.labels_for(chain, addresses, before=before)
    checked = len([a for a in (addresses or []) if a])
    smart = [a for a, rows in got.items()
             if any(r.get("is_smart_money") for r in rows)]
    services = [a for a, rows in got.items()
                if any(r.get("is_service") for r in rows)]
    return {
        "source": nc.SOURCE,
        "checked": checked,
        "labelled": len(got),
        "smart_money": sorted(smart),
        "services": sorted(services),
        "labels": {a: sorted({r["label"] for r in rows})
                   for a, rows in got.items()},
        # UNKNOWN when nobody was labelled: Nansen not knowing a wallet is
        # not evidence that the wallet is ordinary.
        "state": nc.AVAILABLE if got else nc.UNKNOWN,
        "label_is_not_a_verdict": nc.LABEL_IS_NOT_A_VERDICT,
        "bound": before,
    }


@safe([])
def axis_evidence(axis: str, token_facts: dict, wallet_facts: dict) -> list:
    """Evidence lines for one axis, each attributed to its source.

    Strings, because that is what an axis already holds and a shape change
    would touch every card and every test. Every line names Nansen, so a
    reader of the assessment can tell which lines came from outside without
    consulting a separate field.
    """
    out: list[str] = []
    if axis == "WALLET_QUALITY":
        smart = (wallet_facts or {}).get("smart_money") or []
        checked = int((wallet_facts or {}).get("checked") or 0)
        if smart:
            out.append(f"Nansen: {len(smart)} of {checked} holders checked "
                       f"carry a Smart Money label")
        elif checked and (wallet_facts or {}).get("labelled"):
            out.append(f"Nansen: {(wallet_facts or {}).get('labelled')} of "
                       f"{checked} holders checked carry a label, none of "
                       f"them Smart Money")
    elif axis == "COORDINATION":
        div = ((token_facts or {}).get("facts") or {}).get(
            "nansen_label_diversity")
        if div and div.get("value") is not None:
            out.append(f"Nansen: {int(div['value'])} distinct holder label "
                       f"categories across {div.get('sample')} holders read")
    return out


@safe({})
def features(chain: str, subject: str, t0: int, world: str) -> dict:
    """Nansen features for ONE example, or the reason there are none.

    Every candidate goes through `pit.usable_for_training`, and a refusal
    keeps its reason. A feature that is absent because the provider was off
    and one that is absent because it would have been look-ahead are two
    different facts, and a column of nulls says neither.
    """
    rows = facts.for_subject(chain, subject, limit=40)
    kept: dict = {}
    refused: dict = {}
    for r in rows:
        name = r["name"]
        tf = r.get("timeframe")
        key = f"{name}@{tf}" if tf else name
        verdict = pit.usable_for_training(r, world, t0)
        if not verdict["usable"]:
            refused[key] = {"state": verdict["state"], "why": verdict["why"]}
            continue
        prev = kept.get(key)
        if prev is None or int(r["retrieved_at"]) > int(prev["retrieved_at"]):
            kept[key] = {
                "value": r.get("value"), "sample": r.get("sample"),
                "state": r.get("data_state"), "source": nc.SOURCE,
                "endpoint": r.get("endpoint"),
                "provider_reference_ts": r.get("provider_reference_ts"),
                "retrieved_at": r.get("retrieved_at"),
                "knowledge_ts": r.get("knowledge_ts"),
                "staleness_s": r.get("staleness_s"),
                "point_in_time": bool(r.get("point_in_time")),
                "schema_version": nc.ENRICHMENT_SCHEMA_VERSION,
            }
    return {
        "source": nc.SOURCE,
        "world": world,
        "reference_ts": int(t0 or 0),
        "features": kept,
        "refused": refused,
        "state": (nc.AVAILABLE if kept else
                  nc.UNKNOWN if refused else nc.UNAVAILABLE),
        "schema_version": nc.ENRICHMENT_SCHEMA_VERSION,
        "note": (
            "a Nansen fact is a feature of a historical example only where "
            "its point-in-time semantics are demonstrated. Everything else "
            "is refused with its reason rather than filled in"),
    }

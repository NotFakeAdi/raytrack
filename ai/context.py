"""The structured brief a model gets, and the cache key that decides when to
build a new one.

Two jobs, and they belong together because the second depends on the first
being deterministic.

**Structured, never raw.** A model is handed a compact document -- scores with
their evidence, a P&L summary, the funding root, the top positions -- and never
an API response or four thousand transfers. That is cheaper, and it is also
better: a summary the deterministic engine produced is the same answer every
time, while a model asked to compute a win rate from a ledger gets it right
most times, which is worse than a tool that gets it right always.

**`missing` and `stale` are sections, not omissions.** A context that simply
leaves out what it could not read invites the model to fill the gap, and a
fluent sentence about a wallet's trading history that was never read is the
worst possible failure here. So gaps are listed, explicitly, and the system
prompt tells the model to name them.

The cache key is `(wallet, chain, FEATURE_VERSION, input_hash)`. The hash is
taken over the facts that would change an ANSWER -- scores, trade count,
quality -- and never over timestamps, or every call would miss.
"""
from __future__ import annotations

import hashlib
import json
import time

from . import tools

# Bumped whenever the shape of the context or the meaning of a score changes.
# Part of the cache key, so a change invalidates every stored analysis rather
# than leaving old explanations attached to new numbers.
FEATURE_VERSION = 1


def build(chain: str, wallet: str, *, events: list | None = None) -> dict:
    """Everything a model needs about one wallet, and nothing it does not."""
    summary = tools.get_wallet_summary(chain, wallet)
    if not summary.get("available"):
        return {"available": False, "reason": summary.get("reason"),
                "chain": chain, "wallet": wallet}

    scores = tools.get_wallet_scores(chain, wallet).get("scores") or {}
    feats = tools.get_wallet_features(chain, wallet)
    fund = tools.get_funding_graph(chain, wallet)
    rels = tools.get_wallet_relationships(chain, wallet)
    pos = tools.get_positions(chain, wallet, limit=8)
    quality = summary.get("data_quality") or {}

    # Only the scores that HAVE a value. A model handed thirty nulls spends its
    # attention on them, and "we could not compute eight of these" is already
    # said once, in `missing`, where it belongs.
    scored = {k: v for k, v in scores.items() if v.get("score") is not None}
    unscored = sorted(k for k, v in scores.items() if v.get("score") is None)

    ctx = {
        "available": True,
        "wallet": wallet,
        "chain": chain,
        "identity": summary.get("identity"),
        "activity": summary.get("activity"),
        "balances": summary.get("balances"),
        "trading": summary.get("trading"),
        "pnl": summary.get("pnl"),
        "positions": (pos.get("positions") or [])[:8],
        "scores": scored,
        "entry": (feats or {}).get("entry"),
        "exit": (feats or {}).get("exit"),
        "funding": {"hops": (fund.get("hops") or [])[:4],
                    "reaches_exchange": any(h.get("is_exchange")
                                            for h in (fund.get("hops") or []))},
        "relationships": (rels.get("relationships") or [])[:5],
        "recent_events": (events or [])[:10],
        "data_coverage": quality,
        # The two sections that stop invention.
        "missing": _missing(quality, unscored, summary),
        "stale": _stale(summary),
    }
    return ctx


def _missing(quality: dict, unscored: list, summary: dict) -> list[str]:
    """What could not be computed, said plainly.

    Listed rather than omitted. A model that sees no trading section will
    reason about the wallet anyway; one that sees "no closed priced position,
    so performance is not graded" has been given the sentence to write instead.
    """
    out = list(quality.get("gaps") or [])
    if unscored:
        out.append("not enough evidence to score: " + ", ".join(unscored))
    if (summary.get("balances") or {}).get("worth_kind") in (None, "unknown"):
        out.append("wallet worth could not be priced")
    return out


def _stale(summary: dict) -> list[str]:
    out = []
    act = summary.get("activity") or {}
    last = act.get("last_seen")
    if last and time.time() - last > 30 * 86400:
        out.append(f"no activity recorded in {int((time.time() - last) / 86400)} days")
    if act.get("source") == "trades":
        out.append("activity is inferred from trades; no transaction history")
    return out


def fingerprint(ctx: dict) -> str:
    """The cache key's input hash.

    Taken over the facts that would change an ANSWER: the scores, the trade
    count, the quality level, the relationship kinds. Deliberately NOT over
    timestamps, current prices or `computed_at` -- those move constantly and
    hashing them would mean every call misses, which is a cache in name only.
    """
    material = {
        "scores": {k: v.get("score") for k, v in (ctx.get("scores") or {}).items()},
        "trades": (ctx.get("data_coverage") or {}).get("trades"),
        "graded": (ctx.get("data_coverage") or {}).get("graded_positions"),
        "quality": (ctx.get("data_coverage") or {}).get("level"),
        "relationships": sorted(r.get("kind") for r in
                                (ctx.get("relationships") or [])),
        "missing": sorted(ctx.get("missing") or []),
    }
    blob = json.dumps(material, sort_keys=True, separators=(",", ":"),
                      default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


def cache_key(chain: str, wallet: str, kind: str, ctx: dict) -> str:
    return f"{kind}:{chain}:{wallet}:v{FEATURE_VERSION}:{fingerprint(ctx)}"


def compact(ctx: dict, *, max_chars: int = 6000) -> str:
    """The context as JSON, trimmed to a budget.

    Trimmed by DROPPING WHOLE SECTIONS in a stated order, never by slicing the
    string. A truncated JSON document is not partial data, it is invalid data,
    and a model handed one will either fail or invent the rest -- the same
    lesson `render.fit()` learned about Telegram cards, one layer up.
    """
    doc = dict(ctx)
    order = ["recent_events", "positions", "relationships", "entry", "exit",
             "funding", "activity"]
    blob = json.dumps(doc, separators=(",", ":"), default=str)
    dropped = []
    while len(blob) > max_chars and order:
        key = order.pop(0)
        if key in doc:
            doc.pop(key)
            dropped.append(key)
        blob = json.dumps(doc, separators=(",", ":"), default=str)
    if dropped:
        # Said out loud, inside the document, so the model knows what it is not
        # looking at rather than assuming the wallet has none of it.
        doc["omitted_for_length"] = dropped
        blob = json.dumps(doc, separators=(",", ":"), default=str)
    return blob

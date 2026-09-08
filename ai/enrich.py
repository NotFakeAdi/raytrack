"""The optional layer that runs after an alert has already been decided.

Order matters and is fixed:

    event -> existing detection -> dedup -> ALERT DECIDED
                                              |
                                              v
                              intelligence -> tier -> Claude -> extra text

Everything above the line is Phase 0 code and is untouched. Everything below it
is optional, bounded, and can fail without consequence: `for_alert` returns an
empty dict on any problem, and the caller renders the card exactly as it did
before Phase 4.

That is the requirement in §17 and §1 of the brief, and it is also just the
right shape -- a watcher that needs a language model to report a dormant whale
is a watcher with a new way to be silent.
"""
from __future__ import annotations

from . import claude, context, tiers

try:
    from data import store as datastore
    from intel import profile
except Exception:                                   # pragma: no cover
    datastore = profile = None


def _ready() -> bool:
    return bool(datastore and datastore.ready() and profile)


def for_alert(hit: dict, *, allow_claude: bool = True) -> dict:
    """Enrichment for one judged alert. Always safe, often empty.

    `hit` is what watch.judge / judge_base returned. It is READ and never
    modified -- the caller still owns it, and a card built from a mutated hit
    would be Phase 4 changing what an alert says by accident.
    """
    out: dict = {}
    try:
        chain = hit.get("chain") or "solana"
        wallet = hit.get("owner") or ""
        labels = list(hit.get("labels") or [])
        if not wallet:
            return out

        # The tier is computed even with no store: it is pure arithmetic over
        # the labels and the buy size, and it is what decides whether anything
        # else below is worth doing at all.
        scores = {}
        if _ready():
            doc = profile.load(chain, wallet, max_age=6 * 3600)
            if doc:
                scores = doc.get("scores") or {}
        tier = tiers.classify(labels, buy_usd=hit.get("buyUsd"),
                              scores=scores, chain=chain)
        out["tier"] = tier

        if not tiers.should_enrich(tier) or not _ready():
            return out

        ctx = context.build(chain, wallet)
        if not ctx.get("available"):
            return out
        out["context"] = ctx
        # Deterministic first, and it stands alone. If Claude never runs -- no
        # key, no budget, an outage -- the card still gains real content.
        out["intelligence"] = _deterministic(ctx)

        if allow_claude and tiers.should_ask_claude(tier) and claude.configured():
            text = claude.explain_alert(ctx, labels, deep=tier.get("deep", False))
            if text:
                out["note"] = text
    except Exception as e:
        print("[enrich]", type(e).__name__, str(e)[:120])
        return out
    return out


def _deterministic(ctx: dict) -> dict:
    """The part of the enrichment that needs no model at all.

    Everything here was computed by intel/ and is simply selected. It is what
    an alert gains from Phase 3 regardless of whether Phase 4's model layer is
    switched on -- which is most of the value, and all of the reliability.
    """
    scores = ctx.get("scores") or {}
    pnl = ctx.get("pnl") or {}
    trading = ctx.get("trading") or {}
    quality = ctx.get("data_coverage") or {}

    picked = {}
    for name in ("smart_money", "bot", "trader", "whale", "kol_like"):
        s = scores.get(name)
        if s and s.get("score") is not None:
            picked[name] = {"score": s["score"], "confidence": s["confidence"]}

    return {
        "scores": picked or None,
        "win_rate": trading.get("win_rate"),
        "graded_positions": trading.get("graded_positions"),
        "realised_usd": pnl.get("realised_usd"),
        "trade_count": trading.get("trade_count"),
        "first_funder": (ctx.get("funding") or {}).get("hops", [{}])[0].get("from")
                        if (ctx.get("funding") or {}).get("hops") else None,
        # Carried onto the card so a reader can weigh the rest of it. A win
        # rate over four positions and one over four hundred look identical
        # without this.
        "quality": quality.get("level"),
        "missing": (ctx.get("missing") or [])[:2],
    }


def for_wallet(chain: str, wallet: str, *, deep: bool = False) -> dict:
    """A full explanation, for `/walletcheck` or a dashboard panel.

    On-demand rather than realtime, so it may spend more: this is somebody
    waiting for an answer, not a card racing a webhook.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    ctx = context.build(chain, wallet)
    if not ctx.get("available"):
        return {"ok": False, "reason": ctx.get("reason") or "no data"}
    out = {"ok": True, "context": ctx, "intelligence": _deterministic(ctx)}
    if claude.configured():
        out["explanation"] = claude.explain_scores(ctx)
    return out


def compare(chain: str, a: str, b: str) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from intel import relations
    ctx_a, ctx_b = context.build(chain, a), context.build(chain, b)
    links = relations.between(chain, a, b)
    strength = relations.strength(links)
    out = {"ok": True, "a": ctx_a, "b": ctx_b, "relationship": strength}
    if claude.configured():
        out["explanation"] = claude.compare(ctx_a, ctx_b, strength)
    return out

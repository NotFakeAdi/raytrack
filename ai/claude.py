"""The model layer. Optional, cached, cheap, and never load-bearing.

**Claude is enrichment. The bot must work identically without it.** No key, no
network, an API outage, a malformed response -- every one of those returns
`None` and the alert goes out exactly as it did before Phase 4. That is not a
nice-to-have: a watcher that stops watching because a language model is down
would be a worse bot than the one that existed before any of this.

What it is allowed to do: explain, summarise, compare, and say why a score came
out the way it did. What it is not allowed to do is compute anything. Every
number in its input was calculated by `intel/`, and the system prompt forbids
inventing more.

Cost control, in the order it saves the most:

  1. **Tier gating.** Most alerts never reach here at all -- see `tiers.py`.
     The cheapest call is the one not made.
  2. **Caching** on `(wallet, chain, feature_version, input_hash)`. A wallet
     whose scores have not moved gets the stored answer, however many alerts it
     produces.
  3. **Model routing.** A one-line alert note goes to Haiku; a full comparison
     goes to Opus. Sending everything to the strong model is the easiest way to
     spend a lot for no gain.
  4. **Compact structured context**, never raw dumps.
"""
from __future__ import annotations

import os
import time

from . import context

# Optional, and LAZY. The package is in requirements, but a deploy without
# the dependency, or without a key, has to keep working -- and importing it
# cost ~465 ms on the first /health of every process (the 2026-10-14 perf
# audit), for a model layer production runs without a key. Whether the SDK
# is installed is answered without importing it; the import happens on the
# first real client.
import importlib.util

try:
    _SDK = importlib.util.find_spec("anthropic") is not None
except Exception:                                   # pragma: no cover
    _SDK = False
anthropic = None


def _sdk():
    global anthropic
    if anthropic is None and _SDK:
        try:
            import anthropic as _anthropic
            anthropic = _anthropic
        except Exception:                           # pragma: no cover
            return None
    return anthropic

try:
    from data import cache as datacache
    from data import usage as datausage
except Exception:                                   # pragma: no cover
    datacache = datausage = None

API_KEY = (os.getenv("ANTHROPIC_API_KEY") or "").strip()

# Routed by how hard the question is, not by how important the alert feels.
# A note explaining one score is a summarisation job and Haiku does it well;
# comparing two wallets' behaviour is reasoning and is worth Opus.
MODEL_FAST = os.getenv("CLAUDE_FAST_MODEL", "claude-haiku-4-5-20251001")
MODEL_DEEP = os.getenv("CLAUDE_DEEP_MODEL", "claude-opus-5")

# Hard ceilings. A runaway loop against a paid API is the failure mode with an
# invoice attached, so the caps are here rather than in a config nobody reads.
MAX_TOKENS = 700
TIMEOUT = 25.0
CACHE_TTL = 12 * 3600

SYSTEM = """You explain wallet behaviour for a crypto watch bot.

Every number you are given was computed deterministically by the bot's own
engine from chain data. Your job is to explain what it means, not to compute
anything.

Rules, in order of importance:

1. Never state a number that is not in the context you were given. If you want
   to say something the data does not support, say you cannot tell instead.
2. The `missing` and `stale` lists are part of the answer. If performance was
   not graded, say it was not graded. A confident summary of data that was
   never read is the worst thing you can produce here.
3. A score of null means there was not enough evidence to judge, NOT that the
   answer is no. "Not enough history to say" is correct; "not a bot" is not.
4. Never say two wallets have the same owner. The data supports "these behave
   similarly" and "these share a funder", and nothing stronger.
5. Do not identify a person. A wallet that is early and right repeatedly is
   "behaving like an account others follow", never a named individual.
6. Be short. Two or three sentences unless asked for more. This goes under an
   alert card in a chat, not into a report."""


def configured() -> bool:
    return bool(API_KEY and _SDK)


def _client():
    if not configured():
        return None
    sdk = _sdk()
    return sdk.Anthropic(api_key=API_KEY, timeout=TIMEOUT) if sdk else None


def _meter(model: str, ok: bool, ms: int, usage_obj=None, cached=False,
           status=None) -> None:
    if datausage is None:
        return
    try:
        datausage.record("claude", model, cache_hit=cached, latency_ms=ms,
                         ok=ok, status=status)
        if usage_obj is not None:
            # Token counts where the SDK gives them, so cost is measurable
            # rather than estimated from call counts.
            datausage.record("claude", f"{model}:tokens", ok=ok,
                             latency_ms=int(getattr(usage_obj, "input_tokens", 0)
                                            + getattr(usage_obj, "output_tokens", 0)))
    except Exception:
        pass


def ask(prompt: str, ctx: dict, *, kind: str, deep: bool = False,
        force: bool = False) -> str | None:
    """One analysis, cached. None whenever it cannot or should not run.

    Returning None rather than raising is the whole contract: every caller
    treats None as "no enrichment this time" and carries on, so a model outage
    is invisible to a room reading alerts.
    """
    if not ctx or not ctx.get("available"):
        return None
    key = context.cache_key(ctx.get("chain") or "", ctx.get("wallet") or "",
                            kind, ctx)

    if datacache is not None and not force:
        hit = datacache.get("ai", "claude", "analysis", key)
        if hit:
            _meter("cache", True, 0, cached=True)
            return hit.get("text") if isinstance(hit, dict) else hit

    if not configured():
        return None

    model = MODEL_DEEP if deep else MODEL_FAST
    body = context.compact(ctx)
    t0 = time.time()
    try:
        client = _client()
        msg = client.messages.create(
            model=model, max_tokens=MAX_TOKENS, system=SYSTEM,
            messages=[{"role": "user",
                       "content": f"{prompt}\n\nDATA:\n{body}"}])
        text = "".join(getattr(b, "text", "") for b in (msg.content or [])).strip()
        _meter(model, True, int((time.time() - t0) * 1000),
               usage_obj=getattr(msg, "usage", None))
    except Exception as e:
        # Logged and swallowed. An enrichment layer that can break an alert is
        # not an enrichment layer.
        _meter(model, False, int((time.time() - t0) * 1000),
               status=type(e).__name__)
        print("[claude]", type(e).__name__, str(e)[:120])
        return None

    if text and datacache is not None:
        datacache.put("ai", "claude", "analysis", key, {"text": text},
                      ttl=CACHE_TTL)
    return text or None


# ------------------------------------------------------- the four asks ----

def explain_alert(ctx: dict, labels: list, *, deep: bool = False) -> str | None:
    """One or two sentences under an alert card."""
    what = ", ".join(labels or []) or "this buy"
    return ask(
        f"This wallet triggered a {what} alert. In at most two sentences, say "
        f"what is notable about it and what a reader should be careful of. "
        f"If the data is thin, lead with that.",
        ctx, kind="alert", deep=deep)


def explain_scores(ctx: dict) -> str | None:
    return ask(
        "Explain what these scores say about this wallet and why, citing the "
        "evidence behind them. Name any score that could not be computed and "
        "why.", ctx, kind="scores", deep=False)


def compare(ctx_a: dict, ctx_b: dict, relationship: dict) -> str | None:
    """Two wallets. Deep by definition -- this is reasoning, not summarising."""
    merged = {"available": True, "chain": ctx_a.get("chain"),
              "wallet": f"{ctx_a.get('wallet')}|{ctx_b.get('wallet')}",
              "a": ctx_a, "b": ctx_b, "relationship": relationship,
              "scores": {}, "data_coverage": ctx_a.get("data_coverage"),
              "missing": (ctx_a.get("missing") or []) + (ctx_b.get("missing") or [])}
    return ask(
        "Compare these two wallets: how they trade, how they differ, and what "
        "the relationship evidence does and does not support. Do not suggest "
        "common ownership.", merged, kind="compare", deep=True)


def explain_unusual(ctx: dict, note: str) -> str | None:
    return ask(f"Something unusual was flagged: {note}. Explain what it might "
               f"mean, and what would be needed to be sure.",
               ctx, kind="unusual", deep=True)


def health() -> dict:
    """What /health and the dashboard report about the model layer."""
    return {"configured": configured(),
            "sdk": _SDK,
            "key": bool(API_KEY),
            "fast_model": MODEL_FAST, "deep_model": MODEL_DEEP,
            "note": "enrichment only; alerts do not depend on it"}

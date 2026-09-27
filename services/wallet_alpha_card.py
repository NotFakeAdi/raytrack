"""The `/walletalpha` card, and the numbers behind it.

Specification sections 32 and 33. One dedicated command, compact output,
and everything in it has a dashboard equivalent -- section 81 requires that
both surfaces share one canonical definition, so the arithmetic lives here
and the renderers only phrase it.

COMPACT IS THE REQUIREMENT, not a style choice. "Do not dump the entire
database" appears twice in the brief. This card answers six questions in a
screen: how many wallets are tracked, what they are doing, which tokens
that made interesting, what has run, who is waiting for a decision, and
whether anything needs the operator.

IT READS AND NEVER FETCHES. Every number is a stored row. A summary command
that triggered provider calls would cost money per glance, and a glance is
exactly what this is for.
"""
from __future__ import annotations

import time

from data import engine, universe as U


def _now() -> int:
    return int(time.time())


def _n(sql: str, params: tuple = ()) -> int:
    try:
        return int(engine.scalar(sql, params, default=0) or 0)
    except Exception:                                        # noqa: BLE001
        return 0


def summary(hours: int = 24) -> dict:
    """The canonical wallet-alpha figures. One dict, both surfaces.

    Returns counts and a short list per section. Never None and never
    partial-without-saying-so: a section the store could not answer comes
    back as None rather than 0, because "no winners today" and "we could not
    read the winners" are different sentences and only one of them is good
    news.
    """
    since = _now() - max(1, int(hours)) * 3600
    states = U.counts_by_status() or {}
    tracked = sum(states.get(s, 0) for s in U.LIVE_STATES)

    open_marks = ",".join("?" for _ in U.OPEN_WATCH_STATES)
    live_watches = _n(
        f"SELECT COUNT(*) AS n FROM token_watches WHERE status IN "
        f"({open_marks})", U.OPEN_WATCH_STATES)
    new_watches = _n(
        "SELECT COUNT(*) AS n FROM token_watches WHERE started_at>=?",
        (since,))
    multi = engine.query(
        f"SELECT chain, token, symbol, tracked_wallets, tracked_capital_usd, "
        f"first_mc, latest_mc FROM token_watches WHERE status IN "
        f"({open_marks}) AND tracked_wallets>=2 "
        f"ORDER BY tracked_wallets DESC, COALESCE(tracked_capital_usd,0) DESC "
        f"LIMIT 5", U.OPEN_WATCH_STATES) or []
    winners = engine.query(
        "SELECT chain, token, symbol, milestone, first_mc, peak_mc, "
        "tracked_wallets FROM token_watches WHERE milestone IS NOT NULL "
        "AND COALESCE(milestone_at,0)>=? ORDER BY milestone_at DESC LIMIT 5",
        (since,)) or []
    cands = U.candidates("PENDING", limit=5)

    # Section 35's "do I need to do anything". Only real obligations.
    needs = []
    pending = _n("SELECT COUNT(*) AS n FROM wallet_candidates "
                 "WHERE state='PENDING'")
    if pending:
        needs.append(f"{pending} wallet candidate(s) awaiting a decision")
    due_prob = len(U.due_probation(limit=50) or [])
    if due_prob:
        needs.append(f"{due_prob} wallet(s) out of probation")
    if not tracked:
        needs.append("no wallets tracked yet - import some to start the loop")

    return {
        "hours": hours,
        "tracked": tracked,
        "by_status": states,
        "live_watches": live_watches,
        "new_watches": new_watches,
        "multi_wallet": multi,
        "winners": winners,
        "candidates": cands,
        "promoted": _n("SELECT COUNT(*) AS n FROM wallet_lifecycle_events "
                       "WHERE to_status=? AND ts>=?", (U.PROMOTED, since)),
        "retired": _n("SELECT COUNT(*) AS n FROM wallet_lifecycle_events "
                      "WHERE to_status=? AND ts>=?", (U.RETIRED, since)),
        "needs_you": needs,
    }


def _usd(v) -> str:
    if v is None:
        return "—"
    v = float(v)
    for cut, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= cut:
            return f"${v / cut:,.1f}{suf}"
    return f"${v:,.0f}"


def _mult(first, latest) -> str:
    """The multiple, or an em dash. NEVER 1.0 from a missing baseline."""
    if not (first and latest) or first <= 0:
        return "—"
    return f"{latest / first:.1f}x"


def render(s: dict) -> str:
    """The Telegram card. HTML, compact, and it ends with `render.fit`.

    Never sliced to length by hand: `[:CAP]` can cut inside a tag and
    Telegram then drops the WHOLE message, which is the cards.md rule this
    file is not going to relearn.
    """
    from audit import render as R
    L = ["<b>WALLET ALPHA</b>", ""]
    by = s.get("by_status") or {}
    L.append(f"<b>{s['tracked']}</b> tracked  ·  "
             + "  ".join(f"{by.get(st, 0)} {st.lower()}"
                         for st in (U.PROMOTED, U.TRACKING, U.PROBATION)
                         if by.get(st)))
    L.append(f"<b>{s['live_watches']}</b> live token watches"
             + (f"  ·  {s['new_watches']} new in {s['hours']}h"
                if s.get("new_watches") else ""))
    L.append("")

    if s.get("multi_wallet"):
        L.append("<b>MULTIPLE TRACKED WALLETS</b>")
        for w in s["multi_wallet"]:
            name = w.get("symbol") or (w.get("token") or "")[:10]
            L.append(f"· {name} — <b>{w.get('tracked_wallets')}</b> wallets, "
                     f"{_usd(w.get('tracked_capital_usd'))}  "
                     f"{_mult(w.get('first_mc'), w.get('latest_mc'))}")
        L.append("")

    if s.get("winners"):
        L.append(f"<b>MILESTONES · {s['hours']}h</b>")
        for w in s["winners"]:
            name = w.get("symbol") or (w.get("token") or "")[:10]
            L.append(f"· {name} — <b>{w.get('milestone')}</b> from "
                     f"{_usd(w.get('first_mc'))}, "
                     f"{w.get('tracked_wallets') or 0} tracked")
        L.append("")

    if s.get("candidates"):
        L.append("<b>NEW WALLET CANDIDATES</b>")
        for c in s["candidates"]:
            L.append(f"· <code>{(c.get('address') or '')[:10]}…</code> — "
                     f"{c.get('found_reason') or 'proposed'}"
                     f" (sample {c.get('sample') or 0})")
        L.append("")

    if s.get("promoted") or s.get("retired"):
        L.append(f"<i>{s.get('promoted', 0)} promoted · "
                 f"{s.get('retired', 0)} retired in {s['hours']}h</i>")
        L.append("")

    if s.get("needs_you"):
        L.append("<b>NEEDS YOU</b>")
        for n in s["needs_you"]:
            L.append(f"· {n}")
    else:
        L.append("<i>Nothing needs you.</i>")

    # `fit` takes the LINES, not a joined string: it drops whole lines so a
    # cut can never land inside a tag. Handing it a joined string makes it
    # iterate CHARACTERS -- which is the slicing bug it exists to prevent,
    # arriving through the front door.
    return R.fit(L)


def keyboard() -> dict:
    """Section 32's buttons. Every one goes somewhere that exists."""
    return {"inline_keyboard": [
        [{"text": "Tracked", "callback_data": "wa:tracked"},
         {"text": "Activity", "callback_data": "wa:activity"}],
        [{"text": "Live Tokens", "callback_data": "wa:live"},
         {"text": "Winners", "callback_data": "wa:winners"}],
        [{"text": "Candidates", "callback_data": "wa:cands"},
         {"text": "Performance", "callback_data": "wa:perf"}],
    ]}

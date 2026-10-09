"""The operations card: one shape for every routed message.

§13. Compact, maximum useful information, no giant paragraphs -- and the
same skeleton every time, because an operator reading forty of these a day
should be able to find the market cap without reading the sentence around
it. CARD STYLE v2 (the owner: "any card we get, I dont want too long info.
Be precise"): no blank lines between sections, at most CARD_BULLETS facts
a section with the rest counted, the title, chain and age on one line.

    TITLE · CHAIN · TIME
    SUBJECT
    CA
    KEY METRICS
    SIGNAL / ASSESSMENT
    WHY IT MATTERS      up to CARD_BULLETS concrete facts
    COUNTER-EVIDENCE    only when there is some
    UNKNOWN             what could not be read
    CONTEXT             wallet / deployer / cluster / funding
    DATA COVERAGE
    ACTIONS

Two rules carried over from `audit/render.py`, both of which cost a
release there:

  * **Never slice a card to fit.** `render.fit` drops whole lines. A cut
    landing inside an HTML tag makes Telegram reject the entire message,
    so a card does not come back short -- it does not come back at all.
  * **Never print a claim the data does not support.** A section with
    nothing in it is omitted, not filled with a dash and not defaulted.
    "No adverse evidence was found" and "adverse evidence was not looked
    for" are different sentences and this file will print whichever one is
    true, or neither.

This module renders. It decides nothing, reads no store and calls no
provider: everything it prints was handed to it by the layer that knew it.
"""
from __future__ import annotations

import time

from audit import render

from . import contract as c

# §10. The words this system is allowed to use about a token it likes.
# "GOOD COIN", "SAFE", "GUARANTEED" and "BUY" are not among them, and a
# test greps this package for each of those.
TITLES = {
    c.WHALE_BUY: "WHALE BUY",
    c.FRESHIE_BUY: "FRESH WALLET BUY",
    c.DORMANT_REENTRY: "DORMANT RE-ENTRY",
    c.LARGE_SELL: "LARGE SELL",
    c.CONVICTION: "REPEAT BUYING",
    c.BUNDLE_LIKE: "BUNDLE-LIKE GROUP",
    c.VERIFIED_BUNDLE: "VERIFIED BUNDLE",
    c.FUNDING_LINEAGE: "FUNDING LINEAGE",
    c.ALPHA_CANDIDATE: "ALPHA CANDIDATE",
    c.SMART_MONEY_LIKE: "SMART-MONEY-LIKE ACTIVITY",
    c.INCIDENT: "INCIDENT",
    c.PROVIDER_FAILURE: "PROVIDER DEGRADED",
    c.DATABASE_DEGRADED: "DATABASE DEGRADED",
    c.QUEUE_BACKLOG: "QUEUE BACKLOG",
    c.WATCHER_STALLED: "WATCHER STALLED",
    c.DELIVERY_FAILURE: "DELIVERY FAILURE",
    c.REPAIRED: "SELF-HEALED",
    c.REPAIR_FAILED: "REPAIR FAILED",
    c.REPAIR_DEGRADED: "REPAIR DEGRADED",
    c.QA_FAILED: "QA FAILED",
}

# The word this system never uses about a token, in any card. §10.
FORBIDDEN_WORDS = ("GOOD COIN", "SAFE", "GUARANTEED", "SURE THING",
                   "CANNOT LOSE", "APE", "BUY NOW")


#: Context keys whose value is an address, printed tap-to-copy.
_ADDRESS_KEYS = ("wallet", "deployer", "funder", "token")

#: Facts a section shows before "+N more" (CARD STYLE v2). The rest stays
#: in the signal the card was drawn from; a card is a glance.
CARD_BULLETS = 3


def _esc(s) -> str:
    return render.esc(s)


def _ago(ts) -> str:
    try:
        d = max(0, int(time.time()) - int(ts))
    except (TypeError, ValueError):
        return "unknown"
    if d < 90:
        return f"{d}s ago"
    if d < 5400:
        return f"{d // 60}m ago"
    if d < 172800:
        return f"{d // 3600}h ago"
    return f"{d // 86400}d ago"


def _bullets(head: str, rows) -> list[str]:
    """A section, or nothing at all. An empty section is not printed. At most
    CARD_BULLETS facts, whole, and how many more there were -- never a cut
    one."""
    got = [r for r in (rows or []) if str(r or "").strip()]
    if not got:
        return []
    out = [f"<b>{head}</b>"] + [f"• {_esc(r)}" for r in got[:CARD_BULLETS]]
    if len(got) > CARD_BULLETS:
        out.append(f"<i>+{len(got) - CARD_BULLETS} more</i>")
    return out


def card(category: str, *, subject: str | None = None,
         address: str | None = None, chain: str | None = None,
         at: int | None = None, metrics: dict | None = None,
         assessment: str | None = None, why: list | None = None,
         counter: list | None = None, unknown: list | None = None,
         context: dict | None = None, coverage: str | None = None,
         actions: list | None = None, count: int = 1,
         note: str | None = None) -> str:
    """One card. Every section optional, every omission meaningful."""
    title = TITLES.get(category, category.replace("_", " "))
    L: list[str] = []
    head = f"<b>[{_esc(title)}]</b>"
    if count > 1:
        # §12. The card says how many facts it carries, so the reader can
        # tell "one buy" from "one card covering four buys" -- and so the
        # number is checkable against the ledger afterwards.
        head += f" <i>×{count}</i>"
    if chain:
        head += f" · {_esc(str(chain).title())}"
    if at:
        head += f" · {_ago(at)}"
    L.append(head)

    if subject:
        L.append(f"<b>{_esc(subject)}</b>")
    if address:
        L.append(f"<code>{_esc(address)}</code>")

    if metrics:
        # Only what was actually measured. A metric whose value is None is
        # a metric nobody read, and printing it as 0 is the single most
        # repeated mistake this codebase guards against.
        got = [f"{_esc(k)} {_esc(v)}" for k, v in metrics.items()
               if v is not None and str(v) != ""]
        if got:
            L.append(" · ".join(got))

    if assessment:
        L.append(f"<b>{_esc(assessment)}</b>")

    for head_, rows in (("WHY", why), ("COUNTER-EVIDENCE", counter),
                        ("UNKNOWN", unknown)):
        L.extend(_bullets(head_, rows))

    if context:
        # An address in context is for copying, so it is `<code>` -- tap to
        # copy in Telegram. Reported on a wallet card: "if a wallet buys, at
        # least let me copy it", over a plain-text address. Each address on
        # its own line; the plain facts share one.
        given = [(k, v) for k, v in context.items()
                 if v is not None and str(v) != ""]
        L.extend(f"{_esc(k)}: <code>{_esc(v)}</code>" for k, v in given
                 if k in _ADDRESS_KEYS)
        plain = [f"{_esc(k)}: {_esc(v)}" for k, v in given
                 if k not in _ADDRESS_KEYS]
        if plain:
            L.append(" · ".join(plain))

    if coverage:
        L.append(f"<i>Coverage: {_esc(coverage)}</i>")

    if actions:
        got = [str(a) for a in actions if str(a or "").strip()]
        if got:
            L.append(" · ".join(got))

    return render.fit(L, note=note)


# ---------------------------------------------------------- wallet alerts --

def wallet_alert(hit: dict) -> str | None:
    """The home room's copy of a wallet alert: the card the watching room
    got, drawn by the same function (`render.alert_card`).

    Reported with a "[REPEAT BUYING]" card in the home group: "should be a
    reply message, better formatting, context isn't clear. if a wallet buys,
    at least let me copy it and overall formatting looks so bland". That
    card was this module's generic skeleton -- a title, "size $11,032", a
    bare "whale, arb", an UNKNOWN paragraph about pricing and the buyer as
    plain text -- while the watching room got the event line, the badges,
    the market and the wallet's worth and verdict at a glance. Now both
    rooms read the same card (CARD STYLE v2: a glance, the buyer and the CA
    whole in <code>); the copy buttons ride beside it
    (`render.alert_keyboard`) and the reply thread is the delivery layer's.

    `mcapAtWatch` is a fact about the watching ROOM ("since you watched"),
    so it never reaches a room that is not watching. A sell has
    no such card and gets None: the caller falls back to the generic card.
    Never raises -- a card that cannot be drawn is the generic one, not a
    lost alert.
    """
    if (hit.get("kind") or "").lower() == "sell":
        return None
    payload = {k: v for k, v in hit.items()
               if k not in ("mcapAtWatch", "carded_rooms")}
    payload["intel"] = hit.get("intel") or {}
    payload["dashboardUrl"] = dashboard_url(hit)
    try:
        return render.alert_card(payload)
    except Exception:                                        # noqa: BLE001
        return None


def dashboard_url(hit: dict) -> str | None:
    """The dashboard wallet page for an alert's buyer, for the card's links
    line -- where everything that left the short card lives (CARD STYLE v2).
    None when `PUBLIC_URL` is not set: a link to nowhere is worse than none.
    Read here because `audit/` does not import config."""
    try:
        import config
        base = config.PUBLIC_URL
    except Exception:                                        # noqa: BLE001
        return None
    return render.dashboard_wallet_url(base, hit.get("chain") or "solana",
                                       hit.get("owner"))


# ------------------------------------------------------------- self-heal --

def repaired(repair: dict) -> str:
    """§18. One compact message when an automatic repair succeeded.

    It names the VERIFICATION, not just the action. "Restarted the worker"
    is a thing that happened; "queue draining again, cursor advancing" is
    the thing that makes it a repair, and a card that printed only the
    first would be claiming a fix from an action.
    """
    verified = bool(repair.get("verified"))
    return card(
        c.REPAIRED if verified else c.REPAIR_DEGRADED,
        subject=repair.get("subsystem"),
        at=repair.get("created_at"),
        assessment=("Repaired and verified" if verified else
                    "Action ran; verification did not confirm it"),
        why=[f"Issue: {repair.get('issue')}",
             f"Action: {repair.get('action')}",
             f"Before: {repair.get('previous_state')}",
             f"After: {repair.get('new_state')}"],
        counter=([] if verified else
                 [repair.get("verification_result") or
                  "the check after the action did not pass"]),
        coverage=f"repair v{repair.get('repair_version')} · "
                 f"attempt {repair.get('attempts')}",
        actions=(["No further action required."] if verified else
                 ["This is reported as DEGRADED, not repaired."]),
    )


def repair_failed(repair: dict, incident: dict | None = None) -> str:
    """§18's other half. Never a stack trace: that goes to the packet."""
    return card(
        c.REPAIR_FAILED,
        subject=repair.get("subsystem"),
        at=repair.get("created_at"),
        assessment="Automatic repair did not work",
        why=[f"Problem: {repair.get('issue')}",
             f"Attempt {repair.get('attempts')} of "
             f"{c.repair_max_attempts()}: {repair.get('action')}",
             f"Current state: {repair.get('new_state') or 'unchanged'}"],
        unknown=[(incident or {}).get("title")] if incident else None,
        coverage=f"repair v{repair.get('repair_version')}",
        actions=["Needs a person." if (incident or {}).get("needs_human")
                 else "Will be retried after the cooldown."],
    )


def incident_card(inc: dict) -> str:
    """§17. What a person needs to start looking, and nothing they don't.

    The repair packet is attached as text rather than as a file because
    the destination is a chat: the next Claude Code session is meant to be
    able to read this message and start from it, which is the whole point
    of §17, and a link to a dashboard nobody can open from their phone is
    not that.
    """
    packet = inc.get("repair_packet") or {}
    return card(
        c.INCIDENT,
        subject=inc.get("subsystem"),
        at=inc.get("detected_at"),
        assessment=inc.get("title"),
        metrics={"severity": inc.get("severity"),
                 "seen": f"{inc.get('occurrences')}×"},
        why=[f"{k}: {v}" for k, v in (packet.get("facts") or {}).items()][:4],
        unknown=packet.get("unknown") or None,
        context={"likely module": packet.get("likely_module"),
                 "last healthy release": packet.get("last_healthy_release"),
                 "suggested test": packet.get("suggested_test")},
        coverage=(f"incident #{inc.get('id')} · "
                  f"{'needs a person' if inc.get('needs_human') else 'automatic repair was attempted'}"),
    )


def qa_card(run: dict, findings: list) -> str:
    """§45. The full-QA summary an operator can read in one glance."""
    unavailable = run.get("state") == c.QA_UNAVAILABLE
    return card(
        c.QA_FAILED if (run.get("failed") or 0) else c.INCIDENT,
        subject="Dashboard QA",
        at=run.get("finished_at") or run.get("created_at"),
        metrics={"release": run.get("release"),
                 "routes": run.get("routes_checked"),
                 "pass": run.get("passed"), "warn": run.get("warned"),
                 "fail": run.get("failed")},
        assessment=(c.QA_UNAVAILABLE if unavailable else
                    f"{run.get('kind')} audit: {run.get('state')}"),
        why=[f"{f.get('route')} @{f.get('viewport') or '-'}: "
             f"{f.get('problem')}" for f in (findings or [])[:4]],
        unknown=([run.get("why")] if unavailable else None),
        coverage=f"QA v{c.QA_VERSION} · {run.get('trigger')}",
    )


def setup_needed() -> str:
    """§55. Sent once to a safe admin DM when nothing is routed yet."""
    return render.fit([
        "<b>[SETUP NEEDED]</b> Alert destinations are not configured.",
        "Nothing is broadcast meanwhile: an unconfigured route is not a "
        "default route.",
        "Open <b>/notifications</b> here (or Settings → Notifications on the "
        "dashboard) and choose a destination and a preset.",
        "<i>Existing wallet alerts are unaffected.</i>",
    ])

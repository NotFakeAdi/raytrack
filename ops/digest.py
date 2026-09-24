"""The periodic ops digest, and the delivery of what was held for it.

§33. One low-noise message, on a schedule, carrying what did not deserve
an interruption: the counts, the repairs, what the autonomous layers did,
and what is still open. No data dump and no log tail -- a digest nobody
reads is the same as no digest, and a hundred lines of telemetry is how
that happens.

It does two jobs that are easy to confuse and must not be merged:

  SUMMARY    the numbers above, sent to whichever destinations take the
             SYSTEM family. Composed here.
  BACKLOG    the individual signals that were routed DIGEST rather than
             IMMEDIATE, per destination, delivered as one message and
             marked SENT in the ledger. Those are not this module's
             signals; it is carrying somebody else's.

The backlog goes to the destination that deferred it, and the summary
goes wherever SYSTEM is routed. A single message doing both would send a
trading room the incident counts it never asked for.
"""
from __future__ import annotations

import time

from audit import render
from data.repo import safe

from . import contract as c
from . import coverage as COV
from . import delivery as DEL
from . import destinations as D
from . import incidents as I
from . import qa as QA

# How many deferred items one digest message names before it says "and N
# more". `render.fit` drops whole lines rather than cutting one, so a long
# backlog loses its tail cleanly -- but a reader should be told the number
# rather than discovering it from a card that stops.
MAX_ROWS = 25


def _now() -> int:
    return int(time.time())


def _esc(s) -> str:
    return render.esc(s)


def summary(window_s: int = 86400, now: int | None = None) -> str:
    """The digest card. Every figure from a grouped count, none computed
    twice, and an UNKNOWN wherever a layer did not answer."""
    now = int(now or _now())
    dh = DEL.health(window_s, now)
    ih = I.health(window_s, now)
    cov = COV.report(now)
    qh = QA.health()

    L = ["<b>RAYTRACK OPS DIGEST</b>",
         f"<i>the last {window_s // 3600}h</i>", ""]

    L += ["<b>HEALTH</b>",
          f"• incidents: {ih['incidents']['open']} open, "
          f"{sum(ih['incidents']['by_state'].values())} seen",
          f"• repairs: {ih['repairs']['verified']} verified, "
          f"{ih['repairs']['degraded']} unverified, "
          f"{ih['repairs']['failed']} failed",
          f"• needs a person: {ih['needs_human']}"]

    L += ["", "<b>COVERAGE</b>",
          f"• {cov['active']} area(s) active, {cov['stale']} stale",
          f"• {cov['why']}"]

    L += ["", "<b>DELIVERY</b>",
          f"• routed {dh['routed']}, sent {dh['sent']}, "
          f"coalesced {dh['coalesced']}, held {dh['deferred']}",
          f"• suppressed {dh['suppressed']}, failed {dh['failed']}"]
    if dh.get("messages_per_fact") is not None:
        # §52's number. Fewer, higher-value messages is the goal, so the
        # ratio is reported rather than the raw count alone: 40 facts and
        # 6 messages is the system working, and a count of 6 on its own
        # cannot say that.
        L.append(f"• {dh['messages_per_fact']:.2f} message(s) per routed "
                 f"fact")
    if not dh.get("delivering"):
        L.append("• <i>observe mode: routed and recorded, not delivered</i>")

    L += ["", "<b>QA</b>"]
    last = qh.get("last_run") or {}
    if last:
        L.append(f"• last {last.get('kind')} audit: {last.get('state')} "
                 f"({last.get('failed') or 0} failing)")
    else:
        L.append("• no audit has run yet")
    L.append(f"• {qh.get('open_findings', 0)} open finding(s)")
    br = qh.get("browser") or {}
    if not br.get("available"):
        # §54, said out loud rather than omitted. A digest that simply
        # left the browser line out would read as a clean audit.
        L.append(f"• browser audit: {c.QA_UNAVAILABLE} — {br.get('why')}")

    L += ["", *_layer_lines()]

    open_inc = I.open_incidents(limit=5)
    if open_inc:
        L += ["", "<b>STILL OPEN</b>"]
        L += [f"• [{i['severity']}] {_esc(i['title'])[:90]}"
              for i in open_inc]
    return render.fit(L)


def _layer_lines() -> list:
    """The optional layers, each reported even when switched off.

    "Off" and "on and finding nothing" look identical from outside and
    are completely different problems -- the rule every health block in
    this repository follows, applied to the digest.
    """
    # Imported by name, one try each, rather than through `__import__`
    # over a list. The list was three literals and could never have been
    # data -- but a package that bans dynamic import in its own tests
    # should not have the one exception be its own convenience.
    def _agent():
        from agent import worker
        return worker.health()

    def _nansen():
        from nansen import worker
        return worker.health()

    def _learning():
        from learning import worker
        return worker.health()

    out = ["<b>AUTONOMOUS</b>"]
    for name, read in (("agent", _agent), ("nansen", _nansen),
                       ("learning", _learning)):
        try:
            h = read() or {}
        except Exception as e:                               # noqa: BLE001
            out.append(f"• {name}: unreadable ({type(e).__name__})")
            continue
        if h.get("enabled") is False:
            out.append(f"• {name}: off")
            continue
        out.append(f"• {name}: {h.get('passes', 0)} pass(es), "
                   f"{h.get('errors', 0)} error(s)")
    return out


# ---------------------------------------------------------- the backlog --

def backlog_card(dest: dict, rows: list) -> str:
    """Everything one destination had held, as one message."""
    by_cat: dict = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)
    L = [f"<b>[DIGEST]</b> <i>×{len(rows)}</i>",
         f"{_esc(dest.get('name') or dest.get('address'))}", ""]
    shown = 0
    for cat, items in sorted(by_cat.items(), key=lambda kv: -len(kv[1])):
        from . import cards
        L.append(f"<b>{_esc(cards.TITLES.get(cat, cat))}</b> · {len(items)}")
        for r in items[:6]:
            shown += 1
            if shown > MAX_ROWS:
                break
            subj = r.get("subject") or "—"
            L.append(f"• <code>{_esc(str(subj)[:44])}</code> "
                     f"<i>{_esc(r.get('chain') or '')}</i>")
        if len(items) > 6:
            L.append(f"  <i>and {len(items) - 6} more</i>")
    if len(rows) > shown:
        L.append("")
        L.append(f"<i>{len(rows) - shown} further item(s) not listed. The "
                 f"dashboard has all of them.</i>")
    return render.fit(L)


@safe({})
async def send(now: int | None = None, *, notify=None) -> dict:
    """Send the digest and flush each destination's held backlog."""
    now = int(now or _now())
    out = {"summary_sent": False, "destinations": 0, "items": 0,
           "state": "RAN"}
    if not c.enabled():
        return {"state": c.OFF, "why": "OPS_ENABLED is not 1"}
    if notify is None or DEL.SENDER is None:
        return {"state": c.NOT_CONFIGURED,
                "why": "no notifier is installed in this process, so the "
                       "digest was composed and not delivered"}

    # The backlog first. If the summary fails, the held items have still
    # gone out -- they are somebody's signals and this module is only
    # carrying them.
    for dest in D.all_rows(include_unauthorized=False):
        if dest.get("paused"):
            continue
        rows = DEL.deferred_for(int(dest["id"]), limit=500)
        # Observe mode defers everything, including things a room asked
        # to have immediately. Those are not digest items and flushing
        # them here would turn the safety switch into a delivery route.
        rows = [r for r in rows if r.get("mode") == c.DIGEST]
        if not rows:
            continue
        # Sent DIRECTLY to the room that deferred it, not routed again.
        # Re-routing a digest would run it through the policy a second
        # time -- and a room whose SYSTEM family is off would then never
        # receive the wallet signals it explicitly asked to have as a
        # digest, because the carrier's category is not theirs.
        try:
            mid = await DEL._send(dest["kind"], dest["address"],
                                  backlog_card(dest, rows),
                                  {"digest": True,
                                   "destination_id": int(dest["id"])})
        except Exception as e:                               # noqa: BLE001
            out.setdefault("errors", []).append(f"{type(e).__name__}")
            D.record_delivery(int(dest["id"]), False, type(e).__name__,
                              now=now)
            continue
        if mid is None:
            out.setdefault("errors", []).append("no message id")
            continue
        D.record_delivery(int(dest["id"]), True, now=now)
        DEL.mark_digested([int(r["id"]) for r in rows],
                          str(mid) if mid else None, now=now)
        out["destinations"] += 1
        out["items"] += len(rows)

    try:
        got = notify(c.INCIDENT, summary(now=now), {"digest": "summary"})
        if hasattr(got, "__await__"):
            await got
        out["summary_sent"] = True
    except Exception as e:                                   # noqa: BLE001
        out["summary_error"] = type(e).__name__
    return out

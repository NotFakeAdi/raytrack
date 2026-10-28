"""The periodic ops digest, and the delivery of what was held for it.

§33. One low-noise message, on a schedule, carrying what did not deserve
an interruption: the counts, the repairs, what the optional layers did,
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

import asyncio
import time

from audit import render
from data.repo import safe

from . import contract as c
from . import coverage as COV
from . import delivery as DEL
from . import destinations as D
from . import incidents as I
from . import qa as QA

# How many deferred items one digest names is the DIGEST budget's
# `cardkit.ENTRIES`; the rest are counted ("and N more"), never cut -- a
# reader is told the number rather than discovering it from a card that
# stops.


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
    def _nansen():
        from nansen import worker
        return worker.health()

    out = ["<b>OPTIONAL LAYERS</b>"]
    for name, read in (("nansen", _nansen),):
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

def _ca_of(row: dict) -> str | None:
    """The token a held row is about, from its thread -- `f"{chain}:{token}"`
    for a wallet alert (producers.wallet_alert). Only a thread that starts
    with the row's own chain is read as one; anything else is not a CA."""
    chain, thread = row.get("chain"), str(row.get("thread") or "")
    if chain and thread.startswith(f"{chain}:"):
        return thread[len(chain) + 1:] or None
    return None


def _entry(n: int, row: dict) -> list[str]:
    """One held item: `🟢 $SYMBOL · wallet · 14:02 UTC`, then its CA whole
    in <code>. A part nobody recorded is left out -- never "—"."""
    from audit import cardkit as kit
    from . import cards
    kind = cards.KIND.get(row.get("category"))
    marker = kind if kind in kit.MARKER else f"{n}."
    ca = _ca_of(row)
    code = ca
    subj = row.get("subject")
    s = str(subj or "").strip()
    if not s or (ca and s == ca):
        subj_html = None
    elif ca:
        subj_html = kit.tick(s)
    elif " " not in s and len(s) >= 32:
        # The token-level signals (volume, coordinated, multi-wallet) carry
        # the token ADDRESS as their subject and no thread: it is printed
        # whole to copy, as stored -- not clipped on the entry line.
        subj_html, code = None, s
    else:
        subj_html = kit.esc(kit.clip(s, 24))
    actor = row.get("actor")
    # A marker emoji already says buy / add / sell; a numbered entry says
    # what it is in words.
    lead = subj_html or (None if kind in kit.MARKER
                         else kit.esc(_noun(row.get("category"))))
    parts = [lead,
             kit.wallet_link(row.get("chain"), actor) if _given(actor) else None,
             kit.clock(row["created_at"]) if row.get("created_at") else None]
    parts = [p for p in parts if p]
    if not parts:
        parts = [kit.esc(_noun(row.get("category")))]
    # An entry stays inside LINE_MAX: the time goes first, then the wallet.
    while len(parts) > 1 and kit.width(
            f"{kit.MARKER.get(marker, marker)} " + " · ".join(parts)) > kit.LINE_MAX:
        parts.pop()
    return kit.entry(marker, " · ".join(parts), code)


def _given(v) -> bool:
    return v is not None and str(v).strip() != ""


# What a held item IS, in a noun that claims nothing about money: the
# category titles say "WHALE BUY", and a digest shows no worth to stand
# beside that word (CARD SYSTEM v3: "whale" only beside the money).
_NOUNS = {"buy": "buy", "add": "add", "sell": "sell",
          "coordinated": "coordinated buy", "volume": "volume surge",
          "confluence": "multi-wallet buy", "distribution": "distribution",
          "roster": "roster change"}


def _noun(category) -> str:
    from . import cards
    return _NOUNS.get(cards.KIND.get(category), "notice")


def backlog_card(dest: dict, rows: list) -> str:
    """Everything one destination had held, as one message (CARD SYSTEM v3,
    DIGEST budget): the count and the room on line 1, what kinds on the
    SUB, the newest three as entries -- symbol, the buying wallet linked,
    the time, then the CA whole to copy -- and the rest counted.

    The v2 card was a bracketed "[DIGEST]" title and a bullet per item
    printing the SYMBOL inside <code> (tap-to-copy copied a ticker, not an
    address) and "—" for a missing subject, while the row's thread (the
    CA), actor (the wallet) and time sat unread in the ledger."""
    from audit import cardkit as kit
    from . import cards
    rows = list(rows or [])
    room = str(dest.get("name") or dest.get("address") or "")
    figure = f"×{len(rows)}"
    head = kit.head("digest", figure, tag="DIGEST",
                    slot_html=kit.esc(room) if room else None)
    spill_room = None
    if kit.width(head) > kit.HEAD_MAX:
        head, spill_room = kit.head("digest", figure, tag="DIGEST"), room
    counts: dict = {}
    for r in rows:
        w = _noun(r.get("category"))
        counts[w] = counts.get(w, 0) + 1
    bits = [f"{n} {w if n == 1 else w + 's'}"
            for w, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    kinds = None
    while bits:
        line = kit.sub(*bits)
        if kit.width(line) <= kit.LINE_MAX:
            kinds = line
            break
        bits.pop()
    newest = sorted(rows, key=lambda r: -int(r.get("created_at") or 0))
    shown = newest[:kit.ENTRIES]
    entries = [_entry(i + 1, r) for i, r in enumerate(shown)]
    since = min((int(r["created_at"]) for r in rows if r.get("created_at")),
                default=None)
    return kit.card(
        head,
        top=[kit.esc(kit.clip(spill_room, kit.LINE_MAX)) if spill_room
             else None, kinds],
        panel_html=kit.panel(*entries,
                             kit.more(len(rows) - len(shown))),
        foot=[kit.meta(dashboard=cards._dashboard(),
                       bits=[f"held since {kit.clock(since)}" if since
                             else "held for this digest"])],
        budget=kit.DIGEST, name="ops.digest.backlog_card")


@safe({})
def _held() -> list:
    """[(destination, its digest rows)] for every unpaused room holding any.
    Read in a thread by `send`: these are store reads, and `send` runs on
    the event loop."""
    out = []
    for dest in D.all_rows(include_unauthorized=False):
        if dest.get("paused"):
            continue
        rows = DEL.deferred_for(int(dest["id"]), limit=500)
        # Observe mode defers everything, including things a room asked
        # to have immediately. Those are not digest items and flushing
        # them here would turn the safety switch into a delivery route.
        rows = [r for r in rows if r.get("mode") == c.DIGEST]
        if rows:
            out.append((dest, rows))
    return out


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
    for dest, rows in await asyncio.to_thread(_held):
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
            await asyncio.to_thread(D.record_delivery, int(dest["id"]), False,
                                    type(e).__name__, now=now)
            continue
        if mid is None:
            out.setdefault("errors", []).append("no message id")
            continue
        await asyncio.to_thread(D.record_delivery, int(dest["id"]), True, now=now)
        await asyncio.to_thread(DEL.mark_digested, [int(r["id"]) for r in rows],
                                str(mid) if mid else None, now=now)
        out["destinations"] += 1
        out["items"] += len(rows)

    try:
        # Composed IN A THREAD (.559): its grouped counts read for 108 s on a
        # cold store at boot -- the digest is due at every boot -- and on the
        # event loop that was the bot answering nothing for most of every
        # deploy (/health loop stalls, 2026-10-28, "loading is slow").
        text = await asyncio.to_thread(summary, now=now)
        got = notify(c.INCIDENT, text, {"digest": "summary"})
        if hasattr(got, "__await__"):
            await got
        out["summary_sent"] = True
    except Exception as e:                                   # noqa: BLE001
        out["summary_error"] = type(e).__name__
    return out

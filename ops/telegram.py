"""The admin-only Telegram surface: `/notifications` and `/qa`.

§35. Two commands, not ten. The operations layer has six dashboard pages
and an API; what it needs in Telegram is the two things an operator wants
when they are not at a desk -- *where are alerts going* and *is the
dashboard broken*.

`/alerts` is deliberately NOT one of them. It has been an alias for
`/trackedwallets` since `.176`, and a room that types it expects the
panel it has always got. §56: no behaviour regression, and a command
quietly meaning something new is the worst kind, because nothing fails.

Everything here READS, with one exception: `/notifications preset` writes
routing rules, and it names the operator in the ledger like every other
write in this package. There is no command that turns a switch on, sends
a test message to a room, or runs a repair -- the first would put a
production mode behind a chat message, and the other two are how a
"harmless" admin command becomes a way to make the bot message anybody.
"""
from __future__ import annotations

from audit import render

from . import contract as c
from . import coverage as COV
from . import delivery as DEL
from . import destinations as D
from . import incidents as I
from . import qa as QA
from . import registry as REG
from . import routing as R


def _esc(s) -> str:
    return render.esc(s)


def _state_word(s: str | None) -> str:
    return (s or c.UNKNOWN).replace("_", " ").lower()


# ------------------------------------------------------- /notifications --

def notifications_card() -> str:
    """Where every family goes, per room, in one screen.

    Says NOT CONFIGURED where nothing is routed, rather than leaving the
    line out. §55: an unconfigured category must be visibly unconfigured,
    because "no line" reads as "nothing to say".
    """
    conf = R.configured()
    dests = D.all_rows()
    h = DEL.health()

    L = ["<b>NOTIFICATIONS</b>", ""]
    if not conf["configured"]:
        L += ["<b>Alert destinations are not configured.</b>",
              "Nothing is being broadcast in the meantime — an "
              "unconfigured route is not a default route.", ""]
    if not h.get("delivering"):
        L += [f"<i>Observe mode: {_esc(h.get('why') or 'not delivering')}"
              f"</i>", ""]

    for d in dests:
        if not d.get("authorized"):
            continue
        rules = [r for r in R.routes_for(int(d["id"]))
                 if not r.get("category")]
        head = f"<b>{_esc(d.get('name') or d['address'])}</b>"
        head += f" · {_state_word(D.state_of(d))}"
        L.append(head)
        if not rules:
            L.append("  <i>nothing routed here</i>")
        for r in sorted(rules, key=lambda x: x["family"]):
            if r["mode"] == c.OFF:
                continue
            L.append(f"  • {c.FAMILY_LABEL.get(r['family'], r['family'])}"
                     f" — {_state_word(r['mode'])}")
        L.append("")

    if not dests:
        L += ["<i>The bot is not in any room it can send to. It learns "
              "destinations from the configured chat ids and from rooms "
              "that redeemed an access code.</i>", ""]

    L += [f"<i>Last 24h: {h.get('facts', 0)} fact(s) routed, "
          f"{h.get('sent', 0)} message(s) sent, "
          f"{h.get('coalesced', 0)} folded together, "
          f"{h.get('deferred', 0)} held for a digest.</i>", "",
          "<b>To change it</b>",
          "<code>/notifications preset &lt;room&gt; &lt;preset&gt;</code>",
          "Presets: " + ", ".join(sorted(c.PRESETS)),
          "",
          "<i>Per-category control, floors and cooldowns are on the "
          "dashboard: Settings → Notifications.</i>"]
    return render.fit(L)


def rooms_card() -> str:
    """What `<room>` may be. Numbers, because names are not unique."""
    L = ["<b>ROOMS</b>", "",
         "<i>Use the number in <code>/notifications preset</code>.</i>", ""]
    for d in D.all_rows():
        L.append(f"<code>{d['id']}</code> · "
                 f"{_esc(d.get('name') or d['address'])} · "
                 f"{_state_word(d['kind'])} · "
                 f"{_state_word(D.state_of(d))}")
    if len(L) == 4:
        L.append("<i>None known yet.</i>")
    return render.fit(L)


def apply_preset(args: list, operator: str) -> str:
    """`/notifications preset <room id> <preset>`."""
    if len(args) < 2:
        return render.fit([
            "<b>Usage</b>", "",
            "<code>/notifications preset &lt;room&gt; &lt;preset&gt;</code>",
            "",
            "Presets: " + ", ".join(f"<code>{k}</code>" for k in
                                    sorted(c.PRESETS)),
            "", "<code>/notifications rooms</code> lists the numbers."])
    try:
        dest_id = int(str(args[0]).strip())
    except ValueError:
        return "⚠️ The room is a number. <code>/notifications rooms</code>"
    got = R.apply_preset(dest_id, str(args[1]), operator)
    if not got.get("ok"):
        return f"⚠️ {_esc(got.get('why') or 'refused')}"
    d = D.by_id(dest_id) or {}
    return render.fit([
        "<b>ROUTING UPDATED</b>", "",
        f"<b>{_esc(d.get('name') or d.get('address'))}</b>",
        _esc(got["why"]), "",
        "<i>Nothing was sent. This changed where future signals go.</i>"])


def handle(args: list, operator: str) -> str:
    """The whole command. A read unless the first word is `preset`."""
    sub = (args[0].lower() if args else "")
    if sub in ("rooms", "room", "where"):
        return rooms_card()
    if sub == "preset":
        return apply_preset(args[1:], operator)
    return notifications_card()


# ------------------------------------------------------------------ /qa --

async def qa_card(operator: str) -> str:
    """§45. Run the semantic audit now and report it in one card."""
    if not c.qa_enabled():
        return render.fit([
            "<b>FULL QA</b>", "",
            "<code>OPS_QA_ENABLED</code> is not 1, so nothing is audited "
            "on a schedule and this command will not start one.", "",
            f"<i>Routes known: {len(QA.RT.pages())}. "
            f"Open findings: {len(QA.open_findings())}.</i>"])

    got = await QA.run_semantic(trigger=f"TELEGRAM:{operator}")
    br = QA.browser_state()
    findings = QA.open_findings(6)
    cons = got.get("consistency") or {}

    L = ["<b>FULL QA</b>", "",
         f"Routes checked: {got.get('routes', 0)}",
         f"Semantic: {_state_word(got.get('state'))} · "
         f"{got.get('failed', 0)} failing, {got.get('warned', 0)} warnings",
         f"Browser: {_state_word(br.get('state'))}"]
    if not br.get("available"):
        # §54, in the card rather than omitted. A QA report that left this
        # line out would read as a clean audit of something nothing looked
        # at.
        L.append(f"  <i>{_esc(br.get('why'))}</i>")
    L += [f"Navigation agrees with the router: "
          f"{'yes' if cons.get('ok') else 'NO'}",
          f"Open findings: {len(QA.open_findings())}",
          f"Resolved this run: {got.get('resolved', 0)}"]

    if findings:
        L += ["", "<b>OPEN</b>"]
        for f in findings:
            vp = f" @{f['viewport']}" if f.get("viewport") else ""
            L.append(f"• [{f['severity']}] <code>{_esc(f['route'])}</code>"
                     f"{vp} — {_esc(f['problem'])[:90]}")
    else:
        L += ["", "<i>Nothing is open.</i>"]
    return render.fit(L)


# ------------------------------------------------------------ /opsstatus --

def status_card() -> str:
    """One card: workers, incidents, coverage, delivery. A read."""
    snap = REG.snapshot()
    ih = I.health()
    cov = COV.report()
    L = ["<b>OPERATIONS</b>", "",
         f"Supervisor: {_state_word(snap.get('state'))} · "
         f"{snap.get('registered')} of {snap.get('declared')} worker(s) "
         f"registered", ""]
    bad = [w for w in snap.get("workers") or []
           if w["state"] in (c.BLOCKED, c.DEGRADED)]
    if bad:
        L.append("<b>NOT HEALTHY</b>")
        for w in bad[:8]:
            L.append(f"• {w['name']} — {_state_word(w['state'])}"
                     f"{': ' + _esc(w['why']) if w.get('why') else ''}")
    else:
        L.append("<i>Every registered worker is running.</i>")

    L += ["", "<b>INCIDENTS</b>",
          f"• open: {ih['incidents']['open']}",
          f"• needs a person: {ih['needs_human']}",
          f"• repairs verified: {ih['repairs'].get('verified', 0)}, "
          f"unverified: {ih['repairs'].get('degraded', 0)}, "
          f"failed: {ih['repairs'].get('failed', 0)}"]

    L += ["", "<b>COVERAGE</b>", f"• {_esc(cov.get('why'))}"]
    if not ih["needs_human"]:
        L += ["", "<i>Nothing requires you right now.</i>"]
    return render.fit(L)

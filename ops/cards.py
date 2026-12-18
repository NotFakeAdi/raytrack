"""The operations cards: incidents, repairs, QA and every routed signal.

CARD SYSTEM v3 (owner 2026-10-10, about every card the bot sends: "aren't
looking good, unorganised, poor texting and formatting ... design it like a
pro"). The v2 card here was a bracketed title, a bold subject, then WHY /
COUNTER-EVIDENCE / UNKNOWN / CONTEXT headings with a bullet per fact -- an
operator reading forty a day had to read every heading to find the one
number. Now every card here is `cardkit.card` on the OPS budget (10 lines,
1200 chars, one panel, one fold):

    🚨 <b>INCIDENT</b> · Base poller                 HEAD  the event, the subject
    Base poller stalled                              SUB   what is wrong
    High severity · seen 4 times · since 03:12 UTC   SUB   how bad, how long

    <blockquote>Last block <b>21,404,113</b>…</blockquote>   PANEL  up to 4 facts

    <blockquote expandable><b>Repair packet</b>…</blockquote>  FOLD  the rest

    <i>Dashboard · incident #182 · needs a person</i>        META

Two rules carried over from `audit/render.py`, both of which cost a
release there:

  * **Never slice a card to fit.** `cardkit.card` joins through `fit()`,
    which drops whole lines. A cut landing inside an HTML tag makes
    Telegram reject the entire message.
  * **Never print a claim the data does not support.** A fact nobody read
    is left out, not filled with a dash, "None" or 0 -- the v2 repair card
    printed "Issue: None" for a repair with no issue recorded. Counter-
    evidence and what could not be read are in the fold, said as such
    ("Against", "Not known"), never dropped and never mixed together.

This module renders. It decides nothing, reads no store and calls no
provider: everything it prints was handed to it by the layer that knew it.
"""
from __future__ import annotations

import re

from audit import cardkit as kit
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
    c.ALPHA_CANDIDATE: "ALPHA CANDIDATE",
    c.SMART_MONEY_LIKE: "SMART-MONEY-LIKE ACTIVITY",
    c.INCIDENT: "INCIDENT",
    c.PROVIDER_FAILURE: "PROVIDER DEGRADED",
    c.PROVIDER_QUOTA: "PROVIDER QUOTA",
    c.DATABASE_DEGRADED: "DATABASE DEGRADED",
    c.QUEUE_BACKLOG: "QUEUE BACKLOG",
    c.WATCHER_STALLED: "WATCHER STALLED",
    c.DELIVERY_FAILURE: "DELIVERY FAILURE",
    c.REPAIRED: "REPAIRED",
    c.REPAIR_FAILED: "REPAIR FAILED",
    c.REPAIR_DEGRADED: "REPAIR DEGRADED",
    c.QA_FAILED: "QA FAILED",
}

# The word this system never uses about a token, in any card. §10.
FORBIDDEN_WORDS = ("GOOD COIN", "SAFE", "GUARANTEED", "SURE THING",
                   "CANNOT LOSE", "APE", "BUY NOW")


#: The line-1 icon of each category: `cardkit.ICON` is the only source of
#: icons, so a category borrows the kind whose event it is. Anything not
#: named here is an operations signal (📡).
KIND = {
    c.INCIDENT: "incident", c.WATCHER_STALLED: "incident",
    c.DELIVERY_FAILURE: "incident",
    c.PROVIDER_FAILURE: "degraded", c.DATABASE_DEGRADED: "degraded",
    c.PROVIDER_QUOTA: "degraded",
    c.QUEUE_BACKLOG: "degraded", c.REPAIR_DEGRADED: "degraded",
    c.REPAIRED: "repaired", c.REPAIR_FAILED: "repair_failed",
    c.QA_FAILED: "qa",
    c.WHALE_BUY: "buy", c.FRESHIE_BUY: "buy", c.DORMANT_REENTRY: "buy",
    c.CONVICTION: "add", c.LARGE_SELL: "sell",
    c.BUNDLE_LIKE: "coordinated", c.VERIFIED_BUNDLE: "coordinated",
    c.VOLUME_SURGE: "volume",
    c.MULTIPLE_WALLET_BUY: "confluence",
    c.TRACKED_DISTRIBUTION: "distribution",
    c.WALLET_ROSTER_UPDATE: "roster",
}

#: Context keys whose value is an address, printed tap-to-copy. Reported on
#: a wallet card: "if a wallet buys, at least let me copy it".
_ADDRESS_KEYS = ("wallet", "deployer", "funder", "token")

#: Facts in the panel; the rest go to the fold, whole.
PANEL_FACTS = 4
#: Lines the fold may hold under its title (OPS: one fold of 8 lines).
FOLD_LINES = 7

_SEVERITY = {c.SEV_CRITICAL: "Critical", c.SEV_HIGH: "High",
             c.SEV_MEDIUM: "Medium", c.SEV_LOW: "Low"}

# "Issue: x" / "likely module: y" -- a fact that already has its label.
_LABELLED = re.compile(r"^([A-Za-z][\w .'/-]{0,23}):\s+(.+)$", re.S)
_GAP = re.compile(r"(?i)^(unknown|unpriced|unread|not |no |none|could not)")


def _given(v) -> bool:
    """A value somebody read. None and "" are nobody's reading."""
    return v is not None and str(v).strip() != ""


def _cap(s: str) -> str:
    s = str(s).strip()
    return s[:1].upper() + s[1:]


def _head(kind: str, tag: str, figure: str | None,
          subject) -> tuple[str, str | None]:
    """Line 1 with the subject in its slot when it fits whole in HEAD_MAX;
    otherwise line 1 alone and the subject as the first SUB line."""
    s = " ".join(str(subject or "").split())
    bare = kit.head(kind, figure, tag=tag)
    if not s:
        return bare, None
    slotted = kit.head(kind, figure, tag=tag, slot_html=kit.esc(s))
    if kit.width(slotted) <= kit.HEAD_MAX:
        return slotted, None
    return bare, s


def _sub(text, spill: list) -> str | None:
    """A plain SUB line inside LINE_MAX. A clipped sentence keeps its whole
    form in the fold (`spill`): the card is short, never lossy."""
    s = " ".join(str(text or "").split())
    if not s:
        return None
    cut = kit.clip(s, kit.LINE_MAX)
    if cut != s:
        spill.append(s)
    return kit.esc(cut)


def _fact(text) -> str | None:
    """One fact as a panel row: `Label <b>value</b>` when it carries its
    label ("Issue: stalled"), else the plain sentence."""
    s = " ".join(str(text or "").split())
    if not s:
        return None
    m = _LABELLED.match(s)
    if m:
        label, value = _cap(m.group(1)), m.group(2)
        # A value that is a gap ("unknown, the sale was not priced") is said
        # as one -- italic, never a bold figure.
        if _GAP.match(value):
            return kit.row(label, missing=value)
        return kit.row(label, kit.esc(value))
    return kit.esc(s)


def _fold(title: str, lines: list) -> str | None:
    """The one expandable quote: plain lines, whole, at most FOLD_LINES,
    the rest counted -- never cut."""
    got = [x for x in lines if x]
    if len(got) > FOLD_LINES:
        rest = len(got) - (FOLD_LINES - 1)
        got = got[:FOLD_LINES - 1] + [kit.more(rest, "not shown")]
    return kit.fold(title, *got)


def _dashboard(page: str = "ops") -> str | None:
    """The dashboard's ops page, or None without `PUBLIC_URL` (a link to
    nowhere is worse than none). Read here because `audit/` does not import
    config."""
    try:
        import config
        base = (config.PUBLIC_URL or "").rstrip("/")
    except Exception:                                        # noqa: BLE001
        return None
    return f"{base}/admin/{page}" if base else None


def _subsystem(s) -> str:
    """'notification_delivery' -> 'Notification delivery' for the head. The
    raw name is the ledger's; a person reads words."""
    return _cap(str(s or "").replace("_", " ")) if _given(s) else ""


def _long(label: str, value, rows: list, spill: list,
          missing: str | None = None) -> None:
    """A row whose value may be a sentence: in the panel while it fits
    LINE_MAX, otherwise WHOLE in the fold (`spill`) -- never a wrapped bold
    paragraph in the panel, never clipped."""
    if not _given(value):
        if missing:
            rows.append(kit.row(label, missing=missing))
        return
    s = " ".join(str(value).split())
    row = kit.row(label, kit.esc(s))
    if kit.width(row) <= kit.LINE_MAX:
        rows.append(row)
    else:
        spill.append(f"{label}: {s}")


def _when(ts) -> str | None:
    try:
        return kit.clock(int(ts)) if ts else None
    except (TypeError, ValueError):
        return None


def _foot_codes(address, label, context: dict, room: int) -> tuple[list, list]:
    """The addresses, whole in <code> to copy, one a line: as many as the
    OPS line budget leaves room for in the foot, the rest for the fold."""
    codes = []
    if _given(address):
        codes.append((f"{kit.esc(label)} " if label else "")
                     + f"<code>{kit.esc(address)}</code>")
    for k in _ADDRESS_KEYS:
        v = context.get(k)
        if _given(v) and str(v) != str(address or ""):
            codes.append(f"{_cap(k)} <code>{kit.esc(v)}</code>")
    room = max(1, room)
    return codes[:room], codes[room:]


def card(category: str, *, subject: str | None = None,
         address: str | None = None, chain: str | None = None,
         at: int | None = None, metrics: dict | None = None,
         assessment: str | None = None, why: list | None = None,
         counter: list | None = None, unknown: list | None = None,
         context: dict | None = None, coverage: str | None = None,
         actions: list | None = None, count: int = 1,
         address_label: str | None = None,
         dashboard: str | None = None) -> str:
    """One routed signal on the OPS budget. Every section optional, every
    omission meaningful: a metric nobody read is absent (never 0), an empty
    list is no line, and what could not be read is "Not known", apart from
    the evidence against ("Against")."""
    kind = KIND.get(category, "ops_signal")
    tag = TITLES.get(category, str(category or "signal").replace("_", " ")
                     .upper())
    # §12. The card says how many facts it carries, so the reader can tell
    # "one buy" from "one card covering four buys" -- and so the number is
    # checkable against the ledger afterwards.
    figure = f"×{int(count)}" if (count or 1) > 1 else None
    head, spill_subject = _head(kind, tag, figure, subject)
    spill: list[str] = []
    top = [_sub(spill_subject, spill), _sub(assessment, spill)]
    top = [t for t in top if t]

    rows = []
    for k, v in (metrics or {}).items():
        # Only what was actually measured. A metric whose value is None is
        # a metric nobody read, and printing it as 0 is the single most
        # repeated mistake this codebase guards against.
        if _given(v):
            rows.append(kit.row(_cap(k), kit.esc(v)))
    rows += [r for r in (_fact(w) for w in (why or [])) if r]
    panel_rows, extra = rows[:PANEL_FACTS], rows[PANEL_FACTS:]

    ctx = {k: v for k, v in (context or {}).items() if _given(v)}
    fold_lines = [kit.esc(s) for s in spill] + extra
    fold_lines += [f"Against: {kit.esc(x)}" for x in (counter or [])
                   if _given(x)]
    fold_lines += [f"Not known: {kit.esc(x)}" for x in (unknown or [])
                   if _given(x)]
    fold_lines += [f"{kit.esc(_cap(k))}: {kit.esc(v)}" for k, v in ctx.items()
                   if k not in _ADDRESS_KEYS]
    if _given(coverage):
        fold_lines.append(f"Coverage: {kit.esc(coverage)}")

    room = kit.OPS.lines - 1 - len(top) - len(panel_rows) - 1
    codes, more_codes = _foot_codes(address, address_label, ctx, room)
    fold_lines += more_codes
    bits = [_when(at)] + [str(a).strip().rstrip(".") for a in (actions or [])
                          if _given(a)]
    return kit.card(
        head, top=top, panel_html=kit.panel(*panel_rows),
        fold_html=_fold("Details", fold_lines),
        foot=[*codes, kit.meta(chain=chain, dashboard=dashboard, bits=bits)],
        budget=kit.OPS, name=f"ops.card {category}")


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
        if (hit.get("chain") == "solana"
                and ("priorTxs" in hit or "tradeTs" in hit)):
            from audit.watch import buy_context

            payload["buyContext"] = buy_context(hit, None)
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
    # `dashboard_wallet_url` files the chain through `chains.chain_for`.
    return render.dashboard_wallet_url(base, hit.get("chain"), hit.get("owner"))


# ------------------------------------------------------------- self-heal --

def repaired(repair: dict) -> str:
    """§18. One compact message when an automatic repair ran.

    It names the VERIFICATION, not just the action. "Restarted the worker"
    is a thing that happened; "queue draining again, cursor advancing" is
    the thing that makes it a repair, and a card that printed only the
    first would be claiming a fix from an action -- so an unverified one is
    🟡 REPAIR DEGRADED, never ✅.
    """
    verified = bool(repair.get("verified"))
    kind, tag = (("repaired", "REPAIRED") if verified
                 else ("degraded", "REPAIR DEGRADED"))
    head, spill_subject = _head(kind, tag, None,
                                _subsystem(repair.get("subsystem")))
    spill: list[str] = []
    top = [_sub(spill_subject, spill),
           kit.esc("Repaired and verified" if verified else
                   "Action ran; the check did not confirm it")]
    rows = [
        kit.row("Issue", kit.esc(repair.get("issue")))
        if _given(repair.get("issue")) else None,
        kit.row("Action", kit.esc(repair.get("action")))
        if _given(repair.get("action")) else None,
    ]
    # "Result", not "Check": the value is what the check FOUND ("nothing
    # changed: DEGRADED/RUNNING before and after"), printed under the SUB
    # that says the check did not confirm the repair. Labelled "Check" in
    # bold it read as the check passing. A sentence longer than a row goes
    # to the fold whole.
    _long("Result", repair.get("verification_result"), rows, spill,
          missing=None if verified else "the check did not pass")
    rows.append(_now_row(repair))
    bits = [f"repair v{repair['repair_version']}"
            if _given(repair.get("repair_version")) else None,
            f"attempt {repair['attempts']}"
            if _given(repair.get("attempts")) else None,
            _when(repair.get("created_at")),
            "no further action" if verified
            else "reported as degraded, not repaired"]
    return kit.card(
        head, top=[t for t in top if t], panel_html=kit.panel(*rows),
        fold_html=_fold("Details", [kit.esc(s) for s in spill]),
        foot=[kit.meta(dashboard=_dashboard(), bits=bits)],
        budget=kit.OPS, name="ops.repaired")


def _state_words(s) -> str | None:
    """A ledger state token as words: "stranded=0" -> "0 stranded rows",
    "store=sqlite/94" -> "sqlite, 94 tables". "UNMEASURED" is None -- the
    row then says "not measured", never a bold UNMEASURED."""
    if not _given(s):
        return None
    s = str(s).strip()
    if s == "UNMEASURED":
        return None
    m = re.fullmatch(r"(stranded|abandoned|stuck_scans)=(\d+)", s)
    if m:
        noun = {"stranded": "stranded rows", "abandoned": "abandoned QA jobs",
                "stuck_scans": "stuck scans"}[m.group(1)]
        return f"{m.group(2)} {noun}"
    m = re.fullmatch(r"store=([^/]+)/(\d+)", s)
    if m:
        return f"{m.group(1)}, {m.group(2)} tables"
    if s == "store=UNREADABLE":
        return "store unreadable"
    return s


def _now_row(repair: dict) -> str | None:
    """`Now <b>after</b> · was before`. An after the ledger does not hold
    is "not recorded", one that was read as UNMEASURED is "not measured"."""
    if not _given(repair.get("new_state")):
        return kit.row("Now", missing="not recorded")
    after = _state_words(repair.get("new_state"))
    before = _state_words(repair.get("previous_state"))
    if after is None:
        return kit.row("Now", missing="not measured")
    # "unchanged" only when BOTH states were read and match -- the v2 card
    # said it about a state nobody had read.
    tail = (None if not before else
            f"was {kit.esc(before)}" if before != after else "unchanged")
    return kit.row("Now", kit.esc(after), tail)


def repair_failed(repair: dict, incident: dict | None = None) -> str:
    """§18's other half. Never a stack trace: that goes to the packet. A
    state nobody recorded is "not recorded", never "unchanged" -- the v2
    card said unchanged about a state it had not read."""
    inc = incident or {}
    head, spill_subject = _head("repair_failed", "REPAIR FAILED", None,
                                _subsystem(repair.get("subsystem")))
    spill: list[str] = []
    try:
        attempts = int(repair.get("attempts") or 0)
    except (TypeError, ValueError):
        attempts = 0
    ceiling = c.repair_max_attempts()
    # The LAST automatic attempt: `playbooks.run` refuses the next one
    # (QUARANTINED, no ledger row, nothing sent), so this card is the last
    # word -- it needs a person. It said "retried after the cooldown" on
    # every failure, beside "attempt 3 of 3". The repair path raises its
    # incident with needs_human False, so the incident flag alone never
    # said so; it stays a second reason.
    final = bool(attempts) and attempts >= ceiling
    human = final or bool(inc.get("needs_human"))
    top = [_sub(spill_subject, spill),
           kit.esc("Automatic repair did not work"
                   + (" · needs a person" if human else ""))]
    issue, title = repair.get("issue"), inc.get("title")
    rows = [
        kit.row("Issue", kit.esc(issue)) if _given(issue) else None,
        kit.row("Action", kit.esc(repair.get("action")),
                f"attempt {attempts} of {ceiling}" if attempts else None)
        if _given(repair.get("action")) else None,
    ]
    # WHY it failed -- the ledger's verification_result (the exception, or
    # the check's own sentence) -- which this card never printed: the owner
    # learned that a repair failed and not why. The incident title moved to
    # the fold to keep the panel at four rows; on this path it restates
    # the issue in other words.
    _long("Result", repair.get("verification_result"), rows, spill)
    rows.append(_now_row(repair))
    if _given(title) and str(title) != str(issue or ""):
        spill.append(f"Incident: {title}")
    bits = [f"repair v{repair['repair_version']}"
            if _given(repair.get("repair_version")) else None,
            _when(repair.get("created_at")),
            "no further automatic attempt" if final
            else "tried again after the cooldown if still seen"]
    return kit.card(
        head, top=[t for t in top if t], panel_html=kit.panel(*rows),
        fold_html=_fold("Details", [kit.esc(s) for s in spill]),
        foot=[kit.meta(dashboard=_dashboard(), bits=bits)],
        budget=kit.OPS, name="ops.repair_failed")


def incident_card(inc: dict) -> str:
    """§17. What a person needs to start looking, and nothing they don't.

    The repair packet is in the card's fold rather than a file because the
    destination is a chat: the next Claude Code session is meant to be
    able to read this message and start from it, which is the whole point
    of §17, and a link to a dashboard nobody can open from their phone is
    not that. Its first facts are the panel; the rest, whole, the fold.
    """
    packet = inc.get("repair_packet") or {}
    head, spill_subject = _head("incident", "INCIDENT", None,
                                _subsystem(inc.get("subsystem")))
    spill: list[str] = []
    sev = inc.get("severity")
    seen = inc.get("occurrences")
    try:
        seen = int(seen) if _given(seen) else None
    except (TypeError, ValueError):
        seen = None
    since = _when(inc.get("detected_at"))
    how = kit.sub(
        f"{_SEVERITY.get(str(sev), _cap(sev))} severity" if _given(sev)
        else None,
        ("seen once" if seen == 1 else f"seen {seen} times")
        if seen else None,
        f"since {since}" if since else None)
    top = [_sub(spill_subject, spill), _sub(inc.get("title"), spill), how]
    # The facts arrive labelled, with units (`supervisor._facts`). A key
    # nobody labelled keeps its own name, spaced: "wal_mb" -> "Wal mb".
    facts = [kit.row(_cap(str(k).replace("_", " ")), kit.esc(v))
             for k, v in (packet.get("facts") or {}).items() if _given(v)]
    fold_lines = [kit.esc(s) for s in spill] + facts[PANEL_FACTS:]
    fold_lines += [f"Not known: {kit.esc(x)}"
                   for x in (packet.get("unknown") or []) if _given(x)]
    # The release RUNNING when it was detected. The packet used to store
    # that as `last_healthy_release` and this printed "Last healthy
    # release" beside the release with the problem. A packet written
    # before the rename has only the old key, holding the running
    # release: read it as what it was.
    release = packet.get("release_at_detection")
    healthy = packet.get("last_healthy_release")
    if "release_at_detection" not in packet:
        release, healthy = healthy, None
    for label, value in (("Likely module", packet.get("likely_module")),
                         ("Release when detected", release),
                         ("Last healthy release", healthy),
                         ("Suggested test", packet.get("suggested_test"))):
        if _given(value):
            fold_lines.append(f"{label}: <code>{kit.esc(value)}</code>")
    bits = [f"incident #{inc['id']}" if _given(inc.get("id")) else None,
            "needs a person" if inc.get("needs_human")
            else "automatic repair was attempted"]
    return kit.card(
        head, top=[t for t in top if t],
        panel_html=kit.panel(*facts[:PANEL_FACTS]),
        fold_html=_fold("Repair packet", fold_lines),
        foot=[kit.meta(dashboard=_dashboard(), bits=bits)],
        budget=kit.OPS, name="ops.incident_card")


def qa_card(run: dict, findings: list, *, extra_rows=(),
            extra_bits=()) -> str:
    """§45. The full-QA summary an operator can read in one glance: how many
    failed on line 1, what was checked, then the findings themselves, the
    route plain and the problem bold. An audit that could not run says
    UNAVAILABLE and why -- §54 forbids reading "nobody looked" as a pass.

    `findings` is the run's WHOLE list (the card shows three and counts
    the rest). `extra_rows` (ready `kit.row`s) and `extra_bits` are what
    /qa adds -- the browser half, the navigation check, what this run
    resolved -- so the reply and the routed card are one renderer."""
    unavailable = run.get("state") == c.QA_UNAVAILABLE
    failed, warned = run.get("failed") or 0, run.get("warned") or 0
    figure = (f"{failed} FAILED" if failed else
              "UNAVAILABLE" if unavailable else
              f"{warned} WARNINGS" if warned else "PASSED")
    head = kit.head("qa", figure, tag="QA", slot_html="Dashboard")
    kind_word = _cap(str(run.get("kind") or "full").lower())
    top = [kit.sub(f"{kind_word} audit",
                   f"release {run['release']}" if _given(run.get("release"))
                   else None)]
    routes = run.get("routes_checked")
    rows = [kit.row("Check", f"{int(routes)} routes" if _given(routes) else None,
                    f"{run['passed']} pass" if _given(run.get("passed"))
                    else None,
                    f"{warned} warn" if warned else None,
                    missing="routes not counted")]
    if unavailable:
        rows.append(kit.row("Not known", missing=run.get("why")
                            or "the browser audit could not run"))
    rows += [r for r in (extra_rows or ()) if r]
    got = [f for f in (findings or []) if f]
    shown = got[:3]
    for f in shown:
        problem = f.get("problem")
        vp = f"@{kit.esc(f['viewport'])}" if f.get("viewport") else None
        rows.append(kit.row(str(f.get("route") or "?"),
                            kit.esc(problem) if _given(problem) else None,
                            vp, missing="no problem recorded"))
    rows.append(kit.more(len(got) - len(shown)))
    bits = [f"QA v{c.QA_VERSION}",
            str(run["trigger"]).lower() if _given(run.get("trigger")) else None,
            _when(run.get("finished_at") or run.get("created_at")),
            *[b for b in (extra_bits or ()) if b]]
    return kit.card(
        head, top=[t for t in top if t], panel_html=kit.panel(*rows),
        foot=[kit.meta(dashboard=_dashboard(), bits=bits)],
        budget=kit.OPS, name="ops.qa_card")

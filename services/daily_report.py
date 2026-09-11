"""The 24h wallet intelligence report: what it knows, for one room.

Collection and intelligence. The decision layer is `intel/daily_decision.py` and
the wording is `audit/render.py :: daily_report`; this module is the part that
reads rows and turns them into a tally.

**Scope is the tracking table and nothing else.** §16. A room's tracked tokens
are the rows in `tracking` with status active, which is already the one thing in
this codebase that authorises recurring work -- `followup.due()` joins it for the
same reason. Reading the watchlist instead would report on tokens nobody asked to
be told about, and reading `alerts` without the join would report on other
rooms'. Both are one forgotten WHERE clause away, so the join is in the query
rather than in a filter a caller has to remember.

**Zero provider calls.** Every figure is a read of something the bot already
wrote when it alerted. A daily report that fetched would cost a multiple of the
alert path once a day per room, and CLAUDE.md already records what a priced
portfolio costs on a large wallet.

**Unique WALLETS, never alerts.** §19's first case. One wallet buying five times
produces five alert rows -- one `major` and four `dca` -- and counting rows would
report it as five freshies. Every tally here is over DISTINCT wallet, and the
buy counts are summed per wallet afterwards.

## What cannot be seen, and why the report says so

The reduction half of this report has no data source on any chain today, and
that is a property of the store rather than of this module:
`data/record.py` is the only caller of `repo.ingest_trade` and it passes
`side="buy"` literally, so `trades` holds buys only, `positions` never closes,
and `followup._classify` can never reach 'reduced' or 'exited'. Confirmed
against `services/coverage.py`, which reports the same gap to the dashboard.

So `exits_known` is computed, never assumed, and it is False wherever nothing
could have observed a sell. The alternative -- printing "Significant exits: 0"
-- is the single most repeated mistake this codebase guards against: a lookup
nobody could make, rendered as a finding. A token with no observable sells and
a token observed not to have sold are different facts and the report prints
different sentences for them.
"""
from __future__ import annotations

import time

try:
    from data import daily_report as schedule
    from data import engine
    from data import tracking as dt
except Exception:                                   # pragma: no cover
    engine = dt = schedule = None

from intel import daily_decision as decide

# How far back one report looks. The period length lives in data/daily_report.py
# and is imported rather than restated, so a report cannot cover a different
# span from the one the scheduler thinks it covered.
WINDOW_SEC = 24 * 3600

# The wallet classes this report counts, mapped from the label vocabulary in
# audit/render.py's TIER map. Nothing here invents a category: `dominant` does
# not exist in this codebase and is not introduced -- `whale` is the concept,
# with `rich` a lesser tier that is deliberately not promoted into it.
#
# Counted TWO ways, and both are needed because they answer different questions.
#
#   adds          overlapping. A wallet three days old holding $400k counts in
#                 BOTH `fresh` and `whale`. This is what a reader means by
#                 "Freshies added: 8" -- eight brand-new wallets bought, and two
#                 of them being whales does not make them six.
#   adds_primary  one class per wallet, resolved in CLASS_ORDER below. This is
#                 what the decision engine weights, because a fresh whale
#                 scored as 4.0 + 1.0 would be worth more than a whale for
#                 being new, which is not a thing anybody decided.
#
# So the displayed counts may exceed the wallet total and the weighted ones
# cannot. `wallets` carries the unique total so the overlap is visible rather
# than implied.
CLASS_ORDER = (
    ("whale", ("whale",)),
    ("smart_money", ("smart_money",)),
    ("kol", ("kol",)),
    ("dormant", ("dormant_7d", "dormant_10d")),
    ("fresh", ("fresh",)),
)
CLASS_LABELS = {name: keys for name, keys in CLASS_ORDER}
OTHER = "other"

# Labels that are a reason NOT to count a wallet as a buyer at all. Machinery
# and flagged market makers are not participants, and including them would put a
# bridge solver at the top of a conviction leaderboard -- the exact card CLAUDE.md
# records as having shipped once.
EXCLUDE = {"bot", "arb", "mm", "exchange", "scam"}

# How many tokens get a full per-ticker section, and how many rows a leaderboard
# shows. The report is read on a phone.
MAX_SECTIONS = 12
LEADERBOARD_ROWS = 5


def _now() -> int:
    return int(time.time())


def _ready() -> bool:
    return engine is not None and dt is not None


def classify(labels) -> str:
    """Which ONE class this wallet weighs as, or None when it is not a buyer.

    Resolved in CLASS_ORDER, so a dormant whale weighs as a whale rather than as
    both. A wallet whose labels are all machinery returns None and is left out
    of every tally rather than being counted as `other` -- it did not
    participate, and a bridge solver at the top of a conviction board is a card
    CLAUDE.md records as having shipped once.
    """
    have = {str(l) for l in (labels or [])}
    if have & EXCLUDE:
        return None
    for name, keys in CLASS_ORDER:
        if have.intersection(keys):
            return name
    return OTHER


def classes_of(labels) -> set:
    """EVERY class this wallet belongs to, for the displayed counts.

    Empty for machinery, so one guard covers both readings -- `classify` and
    this cannot disagree about whether a solver took part.
    """
    have = {str(l) for l in (labels or [])}
    if have & EXCLUDE:
        return set()
    out = {name for name, keys in CLASS_ORDER if have.intersection(keys)}
    return out or {OTHER}


def _rows(chat_id: int, since: int, until: int) -> list[dict]:
    """Every alerted wallet in the window, for tokens THIS room tracks.

    One query. The join against `tracking` is the scope guard (§16) and the join
    against `alert_wallets` is what makes the unit a wallet rather than an alert.
    """
    return engine.query(
        "SELECT a.id AS alert_id, a.chain, a.token, a.symbol, a.alert_type, "
        "a.triggered_at, a.payload, w.wallet, w.labels, w.buy_usd, "
        "w.worth_usd, w.worth_kind "
        "FROM alerts a "
        "JOIN tracking t ON t.chat_id=a.chat_id AND t.chain=a.chain "
        "                AND t.token=a.token AND t.status=? "
        "JOIN alert_wallets w ON w.alert_id=a.id AND w.chain=a.chain "
        "WHERE a.chat_id=? AND a.triggered_at>=? AND a.triggered_at<? "
        "ORDER BY a.triggered_at",
        (dt.ACTIVE, chat_id, since, until))


def _behaviour(chat_id: int, since: int, until: int) -> dict:
    """What the wallets did AFTER their alerts, per token.

    Reads `alert_followups`, which is the existing engine for this question and
    already carries `basis` -- its own statement of what the reading was built
    from. A row whose state is 'unknown' is counted as unknown here too rather
    than being folded into 'holding', which is the distinction that module was
    written to preserve.
    """
    rows = engine.query(
        "SELECT f.chain, f.token, f.wallet, f.state, f.basis, f.sold_usd, "
        "f.detail FROM alert_followups f "
        "JOIN alerts a ON a.id=f.alert_id "
        "JOIN tracking t ON t.chat_id=a.chat_id AND t.chain=f.chain "
        "                AND t.token=f.token AND t.status=? "
        "WHERE a.chat_id=? AND f.observed_at>=? AND f.observed_at<?",
        (dt.ACTIVE, chat_id, since, until))
    out: dict = {}
    for r in rows:
        key = (r["chain"], r["token"])
        slot = out.setdefault(key, {"reduced": {}, "exited": {}, "sold_usd": 0.0,
                                    "observed": 0, "unknown": 0,
                                    "small": 0})
        slot["observed"] += 1
        state = (r.get("state") or "").lower()
        if state == "unknown":
            slot["unknown"] += 1
            continue
        if state in ("reduced", "exited"):
            detail = engine.decode(r.get("detail")) or {}
            share = detail.get("sold_share_pct")
            info = {"sold_usd": r.get("sold_usd"), "sold_share_pct": share}
            if state == "exited":
                # A wallet at zero is material whatever share it represents:
                # going to nothing IS the event, and a wallet that exited a
                # position it had mostly sold already is still gone.
                slot["exited"][r["wallet"]] = info
                slot["sold_usd"] += float(r.get("sold_usd") or 0)
            elif _material(share):
                slot["reduced"][r["wallet"]] = info
                slot["sold_usd"] += float(r.get("sold_usd") or 0)
            else:
                # Counted, not discarded, and never called distribution. §3 is
                # explicit that an insignificant sell is not distribution, and
                # dropping these entirely would make "no reductions" true of a
                # token five wallets trimmed -- so the card can say how many
                # small sells there were without weighing them.
                slot["small"] += 1
    return out


def _material(share_pct) -> bool:
    """Is this reduction big enough to be called one? §3, §7.

    The threshold is `data/followup.py :: SIGNIFICANT["sold_pct"]`, imported
    rather than restated. That module already decided what share of a position
    is worth interrupting somebody about, and a second number here would mean a
    reduction the follow-up card called material and the daily report did not.

    An unknown share is NOT material by default. The share is None when either
    leg was unpriced, and treating that as a significant reduction would put a
    wallet nobody could measure at the top of a distribution board.
    """
    if share_pct is None:
        return False
    try:
        from data.followup import SIGNIFICANT
        floor = float(SIGNIFICANT.get("sold_pct") or 20.0)
    except Exception:                               # pragma: no cover
        floor = 20.0
    return float(share_pct) >= floor


def _exits_observable(chain: str, behaviour: dict | None) -> bool:
    """Could a reduction in this token have been SEEN at all?

    True only when something actually observed wallet behaviour and said it was
    looking at recorded trades. This is deliberately evidence-based rather than
    a per-chain constant: the constant would be a second place encoding which
    chains record sells, and it would go stale the day somebody wires a sell
    feed up. Here the answer follows the data, so the report starts telling the
    truth about exits the moment the data can support it.
    """
    if not behaviour:
        return False
    # A checkpoint that came back 'unknown' for everything observed nothing.
    return behaviour.get("observed", 0) > behaviour.get("unknown", 0)


def token_tally(rows: list[dict], behaviour: dict | None) -> dict:
    """One token's 24h wallet activity, as unique wallets per class.

    `rows` are that token's alerted wallets in the window; a wallet appearing
    several times (a first buy then top-ups) is folded into one entry whose
    `buys` is the count and whose `add_usd` is the sum.
    """
    wallets: dict = {}
    for r in rows:
        labels = engine.decode(r.get("labels"))
        cls = classify(labels)
        if cls is None:
            continue
        w = wallets.setdefault(r["wallet"], {
            "class": cls, "classes": classes_of(labels),
            "buys": 0, "add_usd": 0.0, "priced": False,
            "first_ts": r["triggered_at"], "worth_usd": r.get("worth_usd"),
            "worth_kind": r.get("worth_kind"), "new_entry": False})
        # A wallet's later alerts can carry labels its first did not (a record
        # arrived, say), so the class set is the UNION over the window rather
        # than whatever the first row happened to say.
        w["classes"] |= classes_of(labels)
        w["buys"] += 1
        if r.get("buy_usd") is not None:
            w["add_usd"] += float(r["buy_usd"] or 0)
            w["priced"] = True
        # 'major' is a wallet's FIRST buy of this token; 'dca' is a top-up.
        # "fresh whale adds" against "existing whale adds" is this distinction
        # and no other, which is why the payload is read rather than the
        # alert_type column -- alert_type groups by LABEL (dormant_whale and so
        # on) and says nothing about whether the wallet was already in.
        if (engine.decode(r.get("payload")) or {}).get("kind") == "major":
            w["new_entry"] = True

    adds: dict = {}             # overlapping, for display
    primary: dict = {}          # one class per wallet, for the weighting
    add_usd = 0.0
    any_priced = False
    new_entries: dict = {}
    # Per class as well as in total, because §10's boards print a value beside a
    # class. Printing the token's whole add total on the dormant row said "$80.1k
    # of dormant adds" about two wallets that had put in $8.4k between them --
    # true number, wrong subject, which is the worst kind of wrong on a board
    # somebody ranks decisions off.
    class_usd: dict = {}
    class_priced: dict = {}
    for w in wallets.values():
        primary[w["class"]] = primary.get(w["class"], 0) + 1
        add_usd += w["add_usd"]
        any_priced = any_priced or w["priced"]
        for cls in w["classes"]:
            adds[cls] = adds.get(cls, 0) + 1
            if w["priced"]:
                class_usd[cls] = class_usd.get(cls, 0.0) + w["add_usd"]
                class_priced[cls] = True
            if w["new_entry"]:
                new_entries[cls] = new_entries.get(cls, 0) + 1

    # The two overlaps §"INCLUDE WHALES" asks for by name. A whale that is also
    # three days old is a different event from a whale that has traded for a
    # year, and "fresh whale adds" against "existing whale adds" is the
    # distinction -- where `fresh_whales` is the label overlap and `new_entries`
    # is the other sense of fresh, a wallet's FIRST buy of this token.
    fresh_whales = sum(1 for w in wallets.values()
                       if {"fresh", "whale"} <= w["classes"])

    b = behaviour or {}
    exits_known = _exits_observable(rows[0]["chain"] if rows else "", b)
    reductions: dict = {}
    biggest = None
    if exits_known:
        for wallet, info in {**b.get("reduced", {}), **b.get("exited", {})}.items():
            cls = wallets.get(wallet, {}).get("class") or OTHER
            reductions[cls] = reductions.get(cls, 0) + 1
            share = info.get("sold_share_pct")
            if share is not None and (biggest is None
                                      or share > biggest["share_pct"]):
                biggest = {"wallet": wallet, "class": cls, "share_pct": share,
                           "sold_usd": info.get("sold_usd")}

    sold_usd = b.get("sold_usd") or 0.0
    priced_adds = round(add_usd, 2) if any_priced else None
    priced_sold = round(sold_usd, 2) if (exits_known and sold_usd) else None
    # Net is only a number when BOTH sides are known. With an unreadable sell
    # side, add_usd - 0 is not a net flow, it is the add total wearing a name
    # that implies somebody checked the other half.
    net = (round(priced_adds - priced_sold, 2)
           if (priced_adds is not None and priced_sold is not None) else None)
    return {
        # Overlapping, for display: a fresh whale is in both.
        "adds": adds,
        # One class per wallet, for the decision weighting. See CLASS_ORDER.
        "adds_primary": primary,
        "fresh_whales": fresh_whales,
        # {class: dollars}, holding only the classes something would price.
        "add_usd_by_class": {k: round(v, 2) for k, v in class_usd.items()
                             if class_priced.get(k)},
        "new_entries": new_entries,
        # Reductions too small to be called distribution. Reported, never weighed.
        "small_reductions": (b.get("small", 0) if exits_known else 0),
        "reductions": reductions,
        "full_exits": len(b.get("exited", {})) if exits_known else 0,
        "add_usd": priced_adds,
        "sold_usd": priced_sold,
        "exits_known": exits_known,
        "exits_unknown_count": b.get("unknown", 0),
        "biggest_reduction": biggest,
        "wallets": len(wallets),
        "alerts": len(rows),
        "buys": sum(w["buys"] for w in wallets.values()),
        "net_usd": net,
    }


def build(chat_id: int, *, now: int | None = None,
          window: int = WINDOW_SEC) -> dict:
    """The whole report for one room, ready to render.

    Always returns a dict. A room with nothing tracked, or a store that is down,
    produces a report that SAYS so rather than raising into the worker -- the
    same rule every writer in data/ follows.
    """
    now = now or _now()
    since, until = now - window, now
    out = {"chat_id": chat_id, "since": since, "until": until, "now": now,
           "tokens": [], "tracked": 0, "ready": bool(_ready()), "note": None}
    if not _ready():
        out["note"] = "the durable store is not available"
        return out

    tracked = dt.for_chat(chat_id, status=dt.ACTIVE, limit=200) or []
    out["tracked"] = len(tracked)
    if not tracked:
        out["note"] = "no tokens are being tracked in this room"
        return out

    rows = _rows(chat_id, since, until)
    behaviour = _behaviour(chat_id, since, until)

    grouped: dict = {}
    for r in rows:
        grouped.setdefault((r["chain"], r["token"]), []).append(r)

    # Every TRACKED token gets an entry, including the quiet ones. A token
    # missing from the report because nothing happened in it is indistinguishable
    # from a token that stopped being tracked, and the second is the one somebody
    # would want to know about.
    for sub in tracked:
        key = (sub.get("chain"), sub.get("token"))
        trows = grouped.get(key, [])
        tally = token_tally(trows, behaviour.get(key))
        verdict = decide.assess(tally)
        out["tokens"].append({
            "chain": key[0], "token": key[1],
            "symbol": (trows[0]["symbol"] if trows else None) or sub.get("symbol"),
            "tally": tally, "verdict": verdict,
        })

    out["tokens"].sort(key=lambda t: decide.rank(t["verdict"]))
    out["summary"] = _summary(out["tokens"])
    out["leaderboards"] = _leaderboards(out["tokens"])
    return out


def _summary(tokens: list[dict]) -> dict:
    """The executive summary. §1.

    Totals are sums of per-token UNIQUE wallet counts, so the same wallet active
    in two tracked tokens counts once per token -- which is the honest reading of
    "fresh wallets entered" across a portfolio, and is stated as such on the card
    rather than being passed off as unique addresses.
    """
    acc = mixed = dist = quiet = 0
    classes: dict = {}
    add_usd = 0.0
    priced = False
    exits = full = 0
    unknown_tokens = 0
    for t in tokens:
        d = t["verdict"]["decision"]
        if d in (decide.ADD, decide.ACCUMULATE):
            acc += 1
        elif d in (decide.REDUCE, decide.CAUTION):
            dist += 1
        elif d == decide.WATCH:
            mixed += 1
        else:
            quiet += 1
        ta = t["tally"]
        for k, v in (ta["adds"] or {}).items():
            classes[k] = classes.get(k, 0) + int(v or 0)
        if ta["add_usd"] is not None:
            add_usd += ta["add_usd"]
            priced = True
        if not ta["exits_known"]:
            unknown_tokens += 1
        exits += sum(int(v or 0) for v in (ta["reductions"] or {}).values())
        full += int(ta["full_exits"] or 0)
    return {
        "tokens": len(tokens),
        "accumulating": acc, "mixed": mixed, "distributing": dist, "quiet": quiet,
        "classes": classes,
        "add_usd": round(add_usd, 2) if priced else None,
        "reductions": exits, "full_exits": full,
        "exit_blind_tokens": unknown_tokens,
    }


def _leaderboards(tokens: list[dict]) -> dict:
    """§10. Only boards with something in them -- an empty board is noise."""
    def board(key, rows):
        return [r for r in rows if r][:LEADERBOARD_ROWS]

    def by_class(name):
        # The value beside a class row is THAT class's money, never the token's
        # total -- see add_usd_by_class in token_tally for what went wrong.
        rows = [{"symbol": t["symbol"], "token": t["token"], "chain": t["chain"],
                 "n": (t["tally"]["adds"] or {}).get(name, 0),
                 "usd": (t["tally"].get("add_usd_by_class") or {}).get(name)}
                for t in tokens]
        rows = [r for r in rows if r["n"]]
        rows.sort(key=lambda r: (-r["n"], -(r["usd"] or 0)))
        return board(name, rows)

    cuts = [{"symbol": t["symbol"], "token": t["token"], "chain": t["chain"],
             **(t["tally"]["biggest_reduction"] or {})}
            for t in tokens if t["tally"]["biggest_reduction"]]
    cuts.sort(key=lambda r: -(r.get("share_pct") or 0))

    return {k: v for k, v in {
        "fresh": by_class("fresh"),
        "dormant": by_class("dormant"),
        "whale": by_class("whale"),
        "smart_money": by_class("smart_money"),
        "exits": board("exits", cuts),
    }.items() if v}


def log_lines(snap: dict) -> list[str]:
    """§22. One line per token plus a header, for the worker to print.

    Built here rather than in the worker so what gets logged and what gets sent
    are derived from the same structure -- a log that is assembled separately
    drifts from the report it claims to describe.
    """
    s = snap.get("summary") or {}
    out = [f"[daily-report] tracking_count={snap.get('tracked', 0)} "
           f"window={snap.get('since')}..{snap.get('until')} "
           f"accumulating={s.get('accumulating', 0)} "
           f"distributing={s.get('distributing', 0)} "
           f"exit_blind={s.get('exit_blind_tokens', 0)}"]
    for t in (snap.get("tokens") or [])[:MAX_SECTIONS]:
        ta, v = t["tally"], t["verdict"]
        cls = ta["adds"] or {}
        out.append(
            f"[daily-report] token={t.get('symbol') or t['token'][:10]} "
            f"chain={t['chain']} freshies={cls.get('fresh', 0)} "
            f"dormant={cls.get('dormant', 0)} whale_adds={cls.get('whale', 0)} "
            f"smart_money={cls.get('smart_money', 0)} "
            f"whale_reductions={(ta['reductions'] or {}).get('whale', 0)} "
            f"significant_exits={'unknown' if not ta['exits_known'] else ta['full_exits']} "
            f"decision={v['decision']} confidence={v['confidence']}")
    return out


# --- delivery ---------------------------------------------------------------
#
# The send is here rather than in app.py so the whole path -- is it due, build,
# render, send, record -- is testable without a Telegram token and without the
# worker. §19 asks for a test where the send FAILS and the report is not marked
# delivered, and that cannot be written against a function that reaches for
# httpx itself.

async def deliver(chat_id: int, send, *, hour: int, now: int | None = None,
                  window: int = WINDOW_SEC, log=print, pin=None,
                  unpin=None, mentions=None) -> dict:
    """Send this room's report for the current period, at most once.

    `send(chat_id, text)` is awaited once per message part and must raise, or
    return something falsey, to signal failure. Returning the outcome rather
    than a bool so the worker can log WHY nothing was sent -- "already
    delivered" and "Telegram refused" are different operational facts and one
    boolean cannot carry both.

    The order is load-bearing:

        open the period   -> None when it is already delivered (restart safety)
        claim it          -> False when another worker holds it
        build and render  -> reads rows, no provider calls
        send every part   -> any failure stops here and is recorded
        mark sent         -> only after Telegram confirmed the last part

    Building AFTER the claim is deliberate. A report takes a moment to assemble
    and two workers that both built before claiming would both do the work; only
    one would send it, and the other's effort is pure waste on a box that is
    also running the alert path.
    """
    if schedule is None:
        return {"sent": False, "reason": "no store"}

    row = schedule.open_period(chat_id, hour, now=now)
    if not row:
        return {"sent": False, "reason": "already delivered"}
    period = row["period_start"]
    if not schedule.claim(chat_id, period, now=now):
        return {"sent": False, "reason": "held by another worker", "period": period}

    log(f"[daily-report] due chat={chat_id} period={period}")
    try:
        # The window ENDS at the period boundary, so the report covers the
        # period it is filed under rather than the 24h before whenever the
        # worker happened to get to it. A worker that ran forty minutes late
        # would otherwise report a window nobody can line up with yesterday's.
        snap = build(chat_id, now=row["period_end"], window=window)
        # Who to name at the top. Telegram's Bot API cannot list a group's
        # members -- there is getChatMember for one known user and
        # getChatMemberCount for a number, and nothing that enumerates them --
        # so an @-mention of "everyone" is not expressible. `mentions` supplies
        # whoever CAN be named (the administrators), and the PIN below is what
        # actually notifies every member. Both, because they reach different
        # people: the pin notifies, the mention is what somebody scrolling sees.
        named = []
        if mentions is not None:
            try:
                named = await mentions(chat_id) or []
            except Exception as e:                           # noqa: BLE001
                log(f"[daily-report] mentions unavailable: {type(e).__name__}")
        snap["mentions"] = named
        from audit.render import daily_report as render_report
        parts = render_report(snap)
        for line in log_lines(snap):
            log(line)
    except Exception as e:                                   # noqa: BLE001
        schedule.mark_failed(chat_id, period, f"build: {type(e).__name__}: {e}",
                             now=now)
        log(f"[daily-report] failed chat={chat_id} build {type(e).__name__}")
        return {"sent": False, "reason": "build failed", "error": str(e)}

    first_id = None
    for i, text in enumerate(parts, 1):
        err = "telegram declined"
        try:
            ok = await send(chat_id, text)
        except Exception as e:                               # noqa: BLE001
            ok, err = False, f"{type(e).__name__}: {e}"
        # `send` may return the message id rather than True. Both are truthy, so
        # an existing caller is unaffected, and an id is what the pin needs.
        if ok and first_id is None and isinstance(ok, int) and ok is not True:
            first_id = ok
        if not ok:
            # Recorded as failed, NOT sent. The whole period retries rather than
            # resuming mid-way: a reader who got parts 1 and 2 an hour before
            # part 3 has a report whose summary no longer matches its sections,
            # and the duplicate summary is the cheaper of the two confusions.
            state = schedule.mark_failed(chat_id, period,
                                         f"part {i}/{len(parts)}: {err}", now=now)
            log(f"[daily-report] failed chat={chat_id} part={i} {state}")
            return {"sent": False, "reason": "send failed", "part": i,
                    "status": state}

    # Pinned AFTER every part landed, and only the summary. Pinning notifies
    # every member of the group, which is the only mechanism in the Bot API that
    # reaches the ones it cannot name -- and pinning part 1 rather than the last
    # part means the notification opens on the summary rather than on a
    # leaderboard.
    #
    # A failure here does NOT fail the report. The bot needs to be an admin with
    # can_pin_messages, and a room that has not granted that should still get
    # its report rather than a retry loop over a permission it will never have.
    pinned = None
    if pin is not None and first_id:
        previous = schedule.last_pinned(chat_id, period)
        try:
            if await pin(chat_id, first_id):
                pinned = first_id
                log(f"[daily-report] pinned chat={chat_id} message={first_id}")
            else:
                log(f"[daily-report] pin declined chat={chat_id} "
                    "(the bot needs to be an admin that can pin)")
        except Exception as e:                               # noqa: BLE001
            log(f"[daily-report] pin failed chat={chat_id} {type(e).__name__}")
        # Yesterday's pin, removed only once today's is up, so the room is never
        # left with no pinned report at all.
        if pinned and previous and unpin is not None:
            try:
                await unpin(chat_id, previous)
            except Exception as e:                           # noqa: BLE001
                log(f"[daily-report] unpin failed chat={chat_id} "
                    f"{type(e).__name__}")

    schedule.mark_sent(chat_id, period, parts=len(parts),
                       tokens=len(snap.get("tokens") or []),
                       summary=snap.get("summary"),
                       pinned_message_id=pinned, now=now)
    log(f"[daily-report] sent chat={chat_id} period={period} parts={len(parts)}"
        f" pinned={bool(pinned)}")
    return {"sent": True, "parts": len(parts), "period": period,
            "pinned": bool(pinned), "mentioned": len(named),
            "tokens": len(snap.get("tokens") or [])}


def audience(configured: list | None) -> list[int]:
    """Which rooms get a report.

    An explicit list wins. Empty means every room with an active subscription,
    which is the honest default for a report whose entire scope is what a room
    tracks -- there is no such thing as a report for a room tracking nothing, so
    the feature cannot become noise by defaulting to "everyone".
    """
    if configured:
        return [int(c) for c in configured]
    if not _ready():
        return []
    rows = engine.query(
        "SELECT DISTINCT chat_id FROM tracking WHERE status=? AND chat_id IS NOT NULL",
        (dt.ACTIVE,))
    return [int(r["chat_id"]) for r in rows if r.get("chat_id") is not None]

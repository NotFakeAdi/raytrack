"""Telegram message formatting and delivery.

Formatting rules learned from live use:
  * Full addresses only. Telegram copies whatever is inside <code>, so a
    shortened address there copies the ellipsis, not the wallet.
  * Plain language over jargon -- "123 trades", not "123 closed".
  * Each address sits alone on its line so tapping it copies cleanly.
  * Say where a number comes from. Holdings are read from chain; cost basis
    is only what this bot has watched, and is labelled as such.
"""
import html, sys, time, httpx
import config as _config
from config import TELEGRAM_TOKEN, CHAT_IDS
from audit.render import (fit, money as _r_money, token_price as _r_price,
                          _ticker, verdict_name, verdict_glance, nickname,
                          who_tag, copy_row, fit_rows)
from audit import cardkit as kit
from audit import render as _render
import enrich, store
import db
import alertprefs
import trackprefs
import access

API = "https://api.telegram.org/bot{}/sendMessage"


def _safe_print(text: str) -> None:
    """Windows consoles are often cp1252; never let logging kill an alert."""
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    safe = text.encode(enc, "replace").decode(enc, "replace")
    sys.stdout.write(safe + chr(10))
    sys.stdout.flush()


def fmt_usd(v: float) -> str:
    """A dollar AMOUNT (a size, a market cap, a P&L), through the one helper
    every card uses (`render.money`). This file had its own formatter, so the
    same $61,710 cap read "$61.7K" on a wallet alert and "$61.7k" on a watch
    alert, and the two cards looked like they disagreed."""
    return _r_money(v)


def fmt_price(v: float) -> str:
    """A per-token PRICE. Memecoin prices run to 1e-9 and must never round
    to "$0" or "<$1", so they go through `render.token_price`, not money()."""
    return _r_price(v)


_fmt_usd = fmt_usd          # kept for existing callers


def fmt_qty(v: float) -> str:
    """Token amounts run from 0.0001 to billions."""
    if v >= 1_000_000_000:
        return f"{v / 1_000_000_000:.2f}B"
    if v >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if v >= 1_000:
        return f"{v / 1_000:.1f}K"
    if v >= 1:
        return f"{v:,.2f}"
    return f"{v:.4f}".rstrip("0").rstrip(".")


def _ago(ts: int) -> str:
    m = max(0, int((time.time() - ts) / 60))
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m}m ago"
    if m < 1440:
        return f"{m // 60}h{m % 60:02d}m ago"
    return f"{m // 1440}d ago"


def _span(secs: float) -> str:
    m = max(0, int(secs / 60))
    if m < 60:
        return f"{m}m"
    if m < 1440:
        return f"{m // 60}h{m % 60:02d}m"
    return f"{m // 1440}d"


def stats_line(w: dict) -> str:
    """Plain-language wallet summary. No unexplained shorthand."""
    bits = []
    pnl = w.get("realized_sol_pnl")
    if pnl is not None:
        bits.append(f"{pnl:+,.0f} SOL profit")
    wr = w.get("real_win_rate")
    if wr is not None:
        bits.append(f"{wr:.0f}% wins")
    cp = w.get("closed_positions")
    if cp is not None:
        bits.append(f"{cp} trades")
    return " · ".join(bits)


# Appended to every tracked-wallet alert.
#
# The tracked wallets are a list under evaluation, not a vetted one, and an
# alert that says only "this wallet just bought" invites the reading that the
# bot is recommending the buy, which it is not and cannot. On every card
# rather than in the help text, because the person acting on an alert at
# speed is exactly the person who has not gone looking for a caveat. ONE
# short line (CARD STYLE v2: "I won't read a one pager"): it was two.
TESTING_NOTICE = "⚠️ <i>What a wallet did — not advice. DYOR.</i>"


async def send(client: httpx.AsyncClient, text: str, mint: str,
               wallets: list[str] | None = None, leg: dict | None = None,
               cluster_n: int = 0,
               cluster_usd: float | None = None) -> list[tuple[int, int]]:
    """Broadcast to every configured chat.

    Returns [(chat_id, message_id)] for messages that landed, so follow-ups
    can reply to the original card.
    """
    left = store.muted()
    if left:
        print(f"[alert] muted {left}m, dropped")
        return []
    if not TELEGRAM_TOKEN or not CHAT_IDS:
        _safe_print("[alert] telegram not configured:" + chr(10) + text)
        return []
    text = text.rstrip() + '\n\n' + TESTING_NOTICE
    kb = {"inline_keyboard": enrich.links(mint)}
    landed = []
    # Chats that have paused the tracking half are skipped here rather than at
    # the source: a cluster still forms, follow-ups still fall due, and a chat
    # that resumes tomorrow rejoins a running system rather than a restarted one.
    # Who this particular alert is for. A chat hears about a wallet only if it
    # subscribes to that wallet and has alerts switched on, so a room that kept
    # a handful out of the eighty-four is not told about the other eighty.
    #
    # A cluster names several wallets and goes to any chat following one of
    # them: the finding is that these wallets converged, and a room following
    # two of the five still wants to know.
    # Every chat that could hear this: the rooms named in the environment, plus
    # any that unlocked themselves with a code. Iterating CHAT_IDS alone meant a
    # group could unlock, opt in, and still be told nothing -- the switch worked
    # and the message had nowhere to go.
    audience = list(CHAT_IDS) + [int(c["id"]) for c in access.chats()
                                 if str(c["id"]).lstrip("-").isdigit()]
    targets = alertprefs.awake(dict.fromkeys(audience))
    if wallets:
        targets = [c for c in targets
                   if any(trackprefs.follows(c, w) for w in wallets)]
    else:
        targets = [c for c in targets if trackprefs.wants_alerts(c)]
    # ...and each chat's own thresholds. One pipeline run, rooms that disagree
    # about what is worth an interruption.
    targets = [c for c in targets
               if trackprefs.passes(c, leg, cluster_n, cluster_usd)]
    for chat_id in targets:
        try:
            # The tracking row is built per chat, because tracking is a fact
            # about the ROOM. An offer, never a subscription: pressing it opens
            # a form, and nothing recurring exists until somebody saves one.
            r = await client.post(API.format(TELEGRAM_TOKEN), timeout=20, json={
                "chat_id": chat_id, "text": text, "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": {"inline_keyboard":
                                 kb["inline_keyboard"] + _track_row(chat_id, mint)}})
            if r.status_code == 200:
                mid = ((r.json().get("result") or {}).get("message_id"))
                landed.append((chat_id, mid))
            else:
                print(f"[alert] chat {chat_id} -> {r.status_code} {r.text[:160]}")
        except Exception as e:
            print(f"[alert] chat {chat_id} exception", type(e).__name__, e)
    return landed


# What a wallet card may spend, leaving room for what `deliver` adds to it:
# the per-recipient header (an escaped name of up to personal.NAME_MAX) and
# TESTING_NOTICE. A card fitted to the full 4096 and THEN given both would be
# over Telegram's limit, and an over-long message is refused whole.
ALERT_CAP = 3700


def with_header(card: str, head: str | None) -> str:
    """The card with the recipient's header as its SECOND line, and the
    notice at the foot.

    The header ("📌 UncleWhale · your tracked wallet") used to go ABOVE the
    card, so the first line of every tracked-wallet alert -- the one a phone
    shows in the notification and the one a reader scans -- said whose list
    it came from instead of what happened. The event line stays first; who
    tracks it follows directly under it. No header (nothing to say beyond
    "tracked") is no line: CARD STYLE v2 counts every one.
    """
    if not head:
        return card.rstrip() + "\n\n" + TESTING_NOTICE
    first, nl, rest = card.partition("\n")
    return (first + "\n" + head + (nl + rest if nl else "")
            + "\n\n" + TESTING_NOTICE)


# ------------------------------------------------- the tracked-alert record --
#
# Reported with a "🟢 BUY $HeeHaw ... tracked in this group" card: "I got this
# alert, now I want to see this tracking alert on the dashboard in the
# respective category and it didn't show, or if it did I couldn't navigate."
# `deliver` recorded a card only in `db.notifications` -- no token, no
# message id, no reader. Every room's fate is now ALSO a `tracked_alerts` row
# (`data/tracked_alerts.py`, the one writer): SENT with the Telegram message
# id, SUPPRESSED / FAILED with exactly the reason `db.notify_skip` gets. The
# legacy ledger stays: the dedup and the confluence read it.

#: Cards that continue a position a room was told about: they REPLY to that
#: room's card for the wallet and token (`tracked_alerts.anchor`).
REPLY_ALWAYS = ("sell", "trim", "take_profit", "exit", "transfer_out")
#: Buys that add to a position: a reply only when the room already has an
#: ENTRY card for it -- a first buy starts the thread.
REPLY_IF_ENTRY = ("add", "dca", "large_change")

def ck_kind_tracks(card_kind: str) -> bool:
    """Whether a tracked card of this kind carries the room's tracking
    button: a first card does, a reply continuing a position does not."""
    return str(card_kind) not in REPLY_ALWAYS


#: Why a defaulted follow-up did not reach a room (`deliver`).
NO_ENTRY_CARD = "no buy card in this room for this position"

#: Seconds an entry card may predate the chain timestamp of the buy that
#: opened its position and still count as that position's card: the card's
#: clock is the server's, the position's is the block's.
SINCE_SLACK_S = 60


def _ta():
    """`data.tracked_alerts`, or None: the store is additive, and a card
    must never fail because its record could not be written."""
    try:
        from data import tracked_alerts as T
        return T
    except Exception:                                        # noqa: BLE001
        return None


def track_row(chain: str, mint: str, wallet: str, kind: str, event_id: str,
              chat_id, state: str, **fields) -> None:
    """Write (upsert) one room's tracked_alerts row. Never raises."""
    T = _ta()
    if T is None or not wallet:
        return
    try:
        T.record(chain, mint, wallet, kind, event_id, chat_id, state, **fields)
    except Exception as e:                                   # noqa: BLE001
        print("[tracked alert record]", type(e).__name__)


def _row_ids(members: list[str], event_id: str) -> list[tuple[str, str]]:
    """(wallet, event id) per row. A crowd card is one row per member --
    the unique key is (chain, event_id, chat_id), so each member's row
    carries its own suffix -- and a single wallet's card is one row."""
    if len(members) == 1:
        return [(members[0], event_id)]
    return [(w, f"{event_id}:{w}") for w in members]


def suppress(recipients: list[dict], *, event_id: str, kind: str, why: str,
             mint: str, wallet: str | None = None, card_kind: str | None = None,
             members: list[str] | None = None, record: dict | None = None,
             chain: str = "solana") -> None:
    """Rooms a leg was dropped for BEFORE any card was built (the token
    cooldown, the alert floor, a confluence card that carries it): the
    reason in both ledgers, so "why didn't it alert?" has an answer. These
    returns were silent -- a take-profit inside the 45-minute cooldown after
    its own buy card left no trace anywhere."""
    for r in recipients:
        to = r["deliver_to"]
        db.notify_skip(to, event_id, kind, why, entity=wallet or mint,
                       user_id=r.get("user_id"))
        for w, eid in _row_ids(members or [wallet], event_id):
            track_row(chain, mint, w, card_kind or kind, eid, to, "SUPPRESSED",
                      why=why, user_id=r.get("user_id"), **(record or {}))


def dashboard_url(wallet: str | None = None, token: str | None = None,
                  chain: str = "solana") -> str | None:
    """The dashboard's tracked-alerts feed for this wallet (or token), when
    PUBLIC_URL is set -- the "couldn't navigate" half of the report. Read at
    call time: tests and a redeploy change it."""
    base = (getattr(_config, "PUBLIC_URL", "") or "").rstrip("/")
    if not base:
        return None
    q = f"chain={chain}"
    if wallet:
        q += f"&wallet={wallet}"
    elif token:
        q += f"&token={token}"
    return f"{base}/admin/tracked-alerts?{q}"


def alert_buttons(chat_id: int, mint: str, wallet: str | None = None, *,
                  track: bool = True) -> dict:
    """One room's keyboard for a tracked card (CARD SYSTEM v3): the copy row
    FIRST ("at least let me copy the buyer"), then the trade venues --
    Jupiter / Photon / BullX -- packed by `fit_rows` so no label truncates,
    then ONE button with this room's tracking state (`cardkit.track_button`).
    The chart and the dashboard are text links on the card (the ticker and
    the meta line), never buttons that repeat them. A reply (`track=False`:
    a sell, a take profit, an exit, a move) carries no tracking control --
    the first card of the position does. Every piece wrapped: a footer is
    never worth the card."""
    rows: list = []
    try:
        cp = copy_row(wallet, mint)
        if cp:
            rows.append(cp)
    except Exception:                                        # noqa: BLE001
        pass
    venues = [b for row in enrich.links(mint) for b in row
              if "Chart" not in str(b.get("text"))]
    try:
        rows += fit_rows(venues)
    except Exception:                                        # noqa: BLE001
        rows.append(venues)
    if track:
        rows += _track_row(chat_id, mint)
    return {"inline_keyboard": [r for r in rows if r]}


def room_bits(r: dict, wallet: str | None) -> list[str]:
    """This ROOM's context for a CARD SYSTEM v3 card's meta line: whose list
    ("your list" in a DM, "group list" in a group -- a group list alerts the
    group, .176) and, when the person's own name for the wallet differs from
    the name the card already shows, " as {name}". Replaces the v2 "📌"
    header line, which pushed the event off the notification."""
    room = "your list" if r.get("chat_id") == r.get("user_id") else "group list"
    name = " ".join(str(r.get("name") or "").split())
    shown = nickname(wallet) if wallet else None
    if name and name != shown:
        room += f" as {name}"
    return [room]


#: The tracked card kinds already on CARD SYSTEM v3: their room context goes
#: into the meta line (`cardkit.for_room`, "your list · DYOR"); the rest keep
#: the v2 header line and TESTING_NOTICE until they are ported (the porting
#: order in docs/CARD_SYSTEM_V3.md).
KIT_KINDS = ("buy",)


def _header(r: dict, kind: str, fired: list, signals: dict | None) -> str | None:
    """The recipient's line: whose list (by the name its person gave it),
    where it was tracked, and which ticked categories made it worth a
    message ("new position", "heavy DCA: 4th buy in 7d"). A group list
    alerts the group (.176), so "your" is wrong there: it says "tracked in
    this group". None when it would only say "tracked" -- and a crowd card
    names its members on its own rows, so it gets none."""
    if kind in CROWD_KINDS:
        return None
    name = html.escape(r.get("name") or "")
    notes = [str(signals[k].get("note")) for k in fired
             if signals and (signals.get(k) or {}).get("note")]
    if not name and not notes:
        return None
    what = ("your tracked wallet" if r["chat_id"] == r["user_id"]
            else "tracked in this group")
    head = (f"📌 <b>{name}</b> · {what}" if name
            else f"📌 <i>{what[0].upper() + what[1:]}</i>")
    if notes:
        head += " · " + html.escape(" · ".join(notes))
    return head


async def deliver(client: httpx.AsyncClient, text: str, mint: str,
                  recipients: list[dict], *, event_id: str, kind: str,
                  wallet: str | None = None, leg: dict | None = None,
                  cluster_n: int = 0, cluster_usd: float | None = None,
                  recheck=None, signals: dict | None = None,
                  card_kind=None, members: list[str] | None = None,
                  record: dict | None = None,
                  chain: str = "solana",
                  since: int | None = None,
                  until: int | None = None) -> list[tuple[int, int]]:
    """Send a tracked-wallet alert to exactly the people who asked for it.

    Every recipient goes through the same gate, in this order, and every
    decision lands in BOTH ledgers -- `db.notifications` (the dedup) and
    `tracked_alerts` (the record the dashboard lists and follow-ups thread
    under) -- so "why did this send?" and "why did that not?" both have an
    answer:

      muted / paused -> not a category this wallet alerts on / below this
      chat's threshold -> already sent (dedup on event_id) -> subscription
      changed while the card was being built (`recheck`) -> Telegram refused.

    `signals` is `trackprefs.signals(...)` for a single wallet's trade: the
    categories it belongs to with the dollars each is measured by. Each
    recipient's own ticked categories, what they were offered and their USD
    bars (riding on the recipient from `personal.recipients`) decide; a
    category nobody ticked never sends. Without `signals` (a cluster) the
    room's bars decide, as they always did.

    `card_kind` is the tracked_alerts kind -- a string, or `f(fired)` for a
    buy whose kind depends on what fired for THIS room (add / dca / ...).
    A sell, trim, take profit, exit or transfer REPLIES to the room's card
    for this wallet and token; an add / DCA / large-change buy replies when
    the room already has an entry card for it. `members` are the wallets a
    crowd card is about: one row each, the same message id, so each
    member's follow-ups can reply to it. `record` is the measured fields
    each row stores (symbol, tx_hash, usd -- None when unpriced, never 0 --
    qty, price_usd, mcap_usd, detail).

    `since` is when the wallet's CURRENT bag of this token opened (the
    ledger's, `app._ledger_bag`): an entry card older than that is about a
    position that closed, so it neither threads a follow-up nor counts as
    this room having been told. A POSITION UPDATE (`trackprefs.
    POSITION_KINDS`) goes wherever the wallet is tracked (owner,
    2026-10-10): a reply, unheld by any dollar bar, where the room got this
    position's entry card; standalone where it clears the exit bar by
    `trackprefs.position_size` otherwise. `until` bounds those cards from
    above for a position update caught up late (`services/tracked_outcomes
    .position_pass`): a card the room got AFTER the sell is about a later
    bag, never this one.

    `recipients` come from personal.recipients(), which has already dropped
    anybody whose alerts were switched on after the event happened.
    """
    body = text.rstrip()
    rec = dict(record or {})
    wallets = list(members or ([wallet] if wallet else []))

    def kind_for(fired) -> str:
        if callable(card_kind):
            return str(card_kind(fired))
        return str(card_kind or kind)

    def rows(to, user_id, state, fired, **extra) -> None:
        for w, eid in _row_ids(wallets, event_id):
            track_row(chain, mint, w, kind_for(fired), eid, to, state,
                      user_id=user_id, categories=list(fired) or None,
                      **{**rec, **extra})

    left = store.muted()
    if left or not TELEGRAM_TOKEN:
        if left:
            # Muted is a decision, and it used to be a silent one.
            for r in recipients:
                why = f"the bot is muted ({left} min left)"
                db.notify_skip(r["deliver_to"], event_id, kind, why,
                               entity=wallet or mint, user_id=r["user_id"])
                rows(r["deliver_to"], r["user_id"], "SUPPRESSED", [], why=why)
        return []
    T = _ta()
    entry_cards: dict | None = None

    def entries() -> dict:
        """{room: its newest entry card's message id} for THIS position:
        one indexed read per call of `deliver`, made only when needed. A
        store that will not answer is no entry card anywhere."""
        nonlocal entry_cards
        if entry_cards is None:
            entry_cards = {}
            if T is not None and wallet and not members:
                try:
                    cut = int(since) - SINCE_SLACK_S if since else None
                    entry_cards = {
                        int(x["chat_id"]): x["message_id"]
                        for x in T.rooms_for(chain, wallet, mint, since=cut,
                                             until=until)}
                except Exception:                            # noqa: BLE001
                    entry_cards = {}
        return entry_cards

    landed = []
    for r in recipients:
        to = r["deliver_to"]
        sub = f"{r['chat_id']}:{r['user_id']}"
        common = dict(entity=wallet or mint, user_id=r["user_id"],
                      subscription=sub, version=r.get("v"))
        if not alertprefs.awake({to: None}):
            db.notify_skip(to, event_id, kind, "paused", **common)
            rows(to, r["user_id"], "SUPPRESSED", [], why="paused")
            continue
        fired: list[str] = []
        if signals is not None:
            # A position update (take profit / trim / exit / moved out) is
            # judged knowing whether THIS room got this position's entry
            # card. Owner, 2026-10-10: "there was no alert sent about
            # position update when this wallet exited, or tp'd etc. only
            # was on dashboard, send the update where its being tracked as
            # well in form of reply cards". With the card it is a reply no
            # dollar bar holds back; without it, a standalone card that
            # clears the exit bar (`trackprefs.clears_position`).
            told = (int(to) in entries() if any(
                k in trackprefs.POSITION_KINDS for k in signals) else False)
            fired, why = trackprefs.significant(
                r["chat_id"], signals, r.get("alerts_on"),
                r.get("thresholds"), side=(leg or {}).get("side") or kind,
                offered=r.get("alerts_offered"), entry_card=told)
            # A follow-up nobody ticked that is NOT a position update (none
            # reaches `deliver` today; the rungs gate themselves) still
            # needs the entry card. A position update no longer does: that
            # gate is what kept the owner's exits off Telegram.
            unasked = [k for k in fired
                       if trackprefs.defaulted(k, r.get("alerts_on"))
                       and k not in trackprefs.POSITION_KINDS]
            if unasked and int(to) not in entries():
                # A follow-up nobody ticked continues a card this room has;
                # with no such card it is a subscription nobody asked for.
                fired = [k for k in fired if k not in unasked]
                if not fired:
                    why = NO_ENTRY_CARD
            if not fired:
                db.notify_skip(to, event_id, kind, why, **common)
                rows(to, r["user_id"], "SUPPRESSED", [], why=why)
                continue
        elif not trackprefs.passes(r["chat_id"], leg, cluster_n, cluster_usd):
            db.notify_skip(to, event_id, kind, "below this chat's threshold",
                           **common)
            rows(to, r["user_id"], "SUPPRESSED", [],
                 why="below this chat's threshold")
            continue
        nid = db.notify_claim(to, event_id, kind, **common)
        if not nid:
            continue                     # the same event already reached them
        ck = kind_for(fired)
        # The INSERT is the lock; None means this room already has a row for
        # this event (written by an earlier pass), which the upsert below
        # settles instead.
        claimed = []
        if T is not None:
            for w, eid in _row_ids(wallets, event_id):
                try:
                    claimed.append(T.claim(chain, mint, w, ck, eid, to,
                                           user_id=r["user_id"],
                                           categories=list(fired) or None,
                                           **rec))
                except Exception:                            # noqa: BLE001
                    claimed.append(None)

        def settle(state, **kw) -> None:
            for (w, eid), rid in zip(_row_ids(wallets, event_id),
                                     claimed or [None] * len(wallets)):
                if rid and T is not None:
                    T.settle(rid, state, **kw)
                else:
                    track_row(chain, mint, w, ck, eid, to, state,
                              user_id=r["user_id"],
                              categories=list(fired) or None, **{**rec, **kw})

        if recheck is not None and not recheck(r):
            db.notify_suppressed(nid, "tracking or alerts changed before send")
            settle("SUPPRESSED", why="tracking or alerts changed before send")
            continue
        # The thread: a follow-up replies to the card this room already has
        # for this wallet and token. Reported: a sell, a take profit, a
        # transfer arrived as a new card with nothing tying it to the buy.
        # One indexed read, wrapped: a store that will not answer sends the
        # card unthreaded rather than not at all.
        reply_to = None
        if wallet and not members and T is not None:
            try:
                if ck in REPLY_ALWAYS:
                    # THIS position's entry card, else any card this room
                    # got about it since the bag opened; else none -- a
                    # room that never heard of the position gets the update
                    # standalone, never threaded under the card of a bag
                    # closed months ago (owner, 2026-10-10).
                    reply_to = entries().get(int(to))
                    if reply_to is None:
                        reply_to = T.anchor(
                            chain, to, wallet, mint,
                            since=(int(since) - SINCE_SLACK_S
                                   if since else None), until=until)
                elif ck in REPLY_IF_ENTRY:
                    reply_to = entries().get(int(to))
            except Exception:                                # noqa: BLE001
                reply_to = None
        text = (kit.for_room(body, *room_bits(r, wallet), dyor=True)
                if kind in KIT_KINDS and not members
                else with_header(body, _header(r, kind, fired, signals)))
        payload = {"chat_id": to, "text": text,
                   "parse_mode": "HTML", "disable_web_page_preview": True,
                   "reply_markup": alert_buttons(
                       to, mint, None if members else wallet,
                       track=ck_kind_tracks(ck))}
        if reply_to:
            payload.update(reply_to_message_id=int(reply_to),
                           allow_sending_without_reply=True)
        try:
            resp = await client.post(API.format(TELEGRAM_TOKEN), timeout=20,
                                     json=payload)
            if resp.status_code == 200:
                db.notify_sent(nid)
                mid = (resp.json().get("result") or {}).get("message_id")
                landed.append((to, mid))
                settle("SENT", message_id=mid, reply_to=reply_to)
            else:
                why = f"telegram {resp.status_code}: {resp.text[:120]}"
                db.notify_suppressed(nid, why)
                settle("FAILED", why=why)
        except Exception as e:
            db.notify_suppressed(nid, f"{type(e).__name__}")
            settle("FAILED", why=type(e).__name__)
    return landed


def _mc_at(price: float, tok: dict) -> float | None:
    """The market cap at a trade's own price: price x supply. None when the
    supply is not known -- never the current MC passed off as the entry."""
    try:
        return float(price) * float(tok["supply"]) if price and tok.get("supply") else None
    except (TypeError, ValueError):
        return None


def _named(wallet: str) -> str:
    """'Name · ' before a wallet's address when it has the ONE nickname
    (section 38, `audit.render.nickname`: an in-process map, so the card
    adds no query), else nothing. The recipient's own /add name is the
    per-recipient header `deliver` adds; this is the name every room
    reads."""
    n = nickname(wallet)
    return f"<b>{html.escape(n)}</b> · " if n else ""


def _quoted(rows: list[str]) -> str:
    rows = [r for r in rows if r]
    return ("<blockquote>" + "\n".join(rows) + "</blockquote>") if rows else ""


def _paid(usd, sol) -> str:
    """A trade's size in USD, with the SOL it was paid in beside it.

    `usd` is None (or 0) when the SOL price could not be read -- and "$0"
    there is a claim about a real trade the data does not support. The SOL
    figure is the measured one; say it, and that the dollar value is what
    is missing.
    """
    if usd:
        return f"<b>{fmt_usd(usd)}</b>" + (f" ({sol:.3g} SOL)" if sol else "")
    if sol:
        return f"<b>{sol:.3g} SOL</b> <i>(USD price unavailable)</i>"
    return "<i>an unpriced amount</i>"


def ledger_record(wallet: str, chain: str = "solana") -> dict | None:
    """The wallet's record from the ledger, for the WHY line of its card.

    It read `store.get(wallet)` -- the legacy registry, which nothing outside
    tests writes -- so the stats line was either absent or a SOL figure from a
    file no live path updates. `services.wallet_ledger` is the one place
    trades become money, the same book /wallet, /walletcheck and the
    dashboard read. ONE replay per alert (not per recipient): `app` builds the
    card once and `deliver` fans it out.

    None when the ledger could not be read -- a failed read, said as one, and
    never rendered as an empty record.
    """
    try:
        from services import wallet_ledger as _wl
        book = _wl.ledger(chain, wallet)
        if not book or "totals" not in book:
            return None
        hz = (_wl.horizons(book, wanted=("all",)) or {}).get("all") or {}
    except Exception:                                        # noqa: BLE001
        return None
    t = book.get("totals") or {}
    return {"trades": t.get("trades") or 0, "tokens": t.get("tokens"),
            "realised_usd": hz.get("realised_usd"),
            "win_rate": hz.get("win_rate"),
            "graded_sells": hz.get("graded_sells") or 0}


def record_rows(rec: dict | None) -> list[str]:
    """The WHY line for a tracked wallet with no verdict to name: what
    RayTrack has recorded of it, in ONE line.

    Three different statements, never merged: the record could not be read;
    RayTrack has no trade on record (which is not "no history" -- nothing
    before tracking is read); or the measured record, with its denominators.
    """
    if rec is None:
        return ["📒 <i>Its record could not be read just now — not the same "
                "as having none.</i>"]
    if not rec.get("trades"):
        return ["📒 <i>No trade on record yet — its history before tracking "
                "is not read.</i>"]
    bits = [f"{rec['trades']} trade{'' if rec['trades'] == 1 else 's'}"]
    if rec.get("tokens"):
        bits.append(f"{rec['tokens']} token{'' if rec['tokens'] == 1 else 's'}")
    if rec.get("realised_usd") is not None:
        r = rec["realised_usd"]
        bits.append(f"realised <b>{'+' if r >= 0 else '−'}{fmt_usd(abs(r))}</b>")
    if rec.get("win_rate") is not None:
        bits.append(f"{rec['win_rate']:.0f}% wins of {rec['graded_sells']} "
                    "graded")
    return ["📒 " + " · ".join(bits)]


def stored_verdict(wallet: str, chain: str = "solana") -> dict | None:
    """The wallet's STORED quality verdict, for the event headline (§46).

    One primary-key read of `wallet_verdicts` (`data.wallet_verdicts
    .for_alert`), which the wallet-alpha clock wrote off this path. Never
    `wallet_quality.assess` and never a ledger replay here: building a
    verdict walks every trade the wallet has, and this runs before a send.
    None when there is no row or the store cannot be read -- and the card
    then reads exactly as it did before verdicts existed.
    """
    try:
        from data import store as _ds, wallet_verdicts as _wv
        if not _ds.ready():
            return None
        return (_wv.for_alert(chain, [wallet]) or {}).get(wallet) or None
    except Exception:                                        # noqa: BLE001
        return None


def _verdict_event(verdict: dict | None, event: str) -> str | None:
    """'GOOD DORMANT BUY' / 'PROVEN WALLET SELL' when the verdict earns a
    name, else None. A tracked wallet carries no dormancy badge, so DORMANT
    here is the stored characteristic: the wallet was quiet against its own
    rhythm when last assessed, and this trade is it waking."""
    dormant = "DORMANT" in ((verdict or {}).get("characteristics") or [])
    return verdict_name(verdict, dormant=dormant, event=event)


def _verdict_rows(verdict: dict | None, action: str,
                  dormant_action: str | None = None) -> list[str]:
    # Dormancy is said only of an entry (the caller passes `dormant_action`
    # for those alone), matching the headline verdict_name gives a sell.
    dormant = dormant_action is not None and "DORMANT" in (
        (verdict or {}).get("characteristics") or [])
    return verdict_glance(verdict, dormant=dormant,
                          action=dormant_action if dormant else action)


# ------------------------------------------------------- CARD STYLE v2 --
#
# Owner, about every alert card: "Everything has to be concise. Like if I
# have to look at an alert, I won't read a one pager info right? Make it
# precise, format it properly, at least let me copy the buyer" -- and "it's
# not about just dormant card, any card we get". A tracked card is now:
# the event (line 1), the market, the one position fact, the one WHY, the
# wallet's full address and the CA as <code> (tap-to-copy works in every
# client), and the links last. No section headings, no quotes stacked under
# each other: what left (the 30-day record, the position history) is on the
# dashboard's wallet page.

def _tick(tok: dict, mint: str | None = None) -> str:
    """`$TICKER` as its chart link."""
    m = mint or tok.get("mint") or ""
    sym = html.escape(_ticker(tok.get("symbol")))
    return f'<a href="https://dexscreener.com/solana/{html.escape(m)}">{sym}</a>'


def _link(url: str, label: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>'


def links_line(mint: str, *, sig: str | None = None,
               wallet: str | None = None, token_dash: bool = False) -> str:
    """The last line: Chart · Tx · Wallet (· Dashboard when PUBLIC_URL is
    set). The dashboard link opens the tracked-alerts feed for the wallet --
    for a crowd card, for the token."""
    bits = [_link(f"https://dexscreener.com/solana/{mint}", "Chart")]
    if sig:
        bits.append(_link(f"https://solscan.io/tx/{sig}", "Tx"))
    if wallet:
        bits.append(_link(f"https://gmgn.ai/sol/address/{wallet}", "Wallet"))
    dash = dashboard_url(wallet=None if token_dash else wallet,
                         token=mint if (token_dash or not wallet) else None)
    if dash:
        bits.append(_link(dash, "Dashboard"))
    return " · ".join(bits)


def _who(label: str, wallet: str, verdict: dict | None, *,
         entry: bool = True, named: bool = True) -> str:
    """`👤 Buyer  Name · <code>FULL ADDRESS</code> · quality` -- the full
    address always, its ONE nickname before it (unless the headline
    already names it: `named=False`), and its stored quality ("not
    assessed" when there is none, never "unproven": §47)."""
    return (f"👤 <b>{label}</b>  {_named(wallet) if named else ''}"
            f"<code>{wallet}</code> · {who_tag(None, verdict, entry=entry)}")


def _ca(mint: str) -> str:
    return f"🪙 <b>CA</b>  <code>{html.escape(mint or '')}</code>"


def _mult(m) -> str:
    """6.2x, 12x, 0.6x."""
    m = float(m)
    return f"{m:.0f}x" if m >= 10 else f"{m:.1f}x"


def _signed(v: float) -> str:
    return f"{'+' if v >= 0 else '−'}{fmt_usd(abs(v))}"


def _market_line(tok: dict, price, venue: str, *, entry: bool) -> str:
    """`MC $338k at entry · now $4.1M · PumpSwap`. The entry cap is the
    trade's own price times supply; none is printed when supply is unknown
    -- never the current cap passed off as the entry."""
    word = "entry" if entry else "exit"
    mc = _mc_at(price, tok) if price else None
    if mc:
        bits = [f"MC <b>{fmt_usd(mc)}</b> at {word}"]
    elif price:
        bits = [f"{word.capitalize()} {fmt_price(price)} <i>· MC unavailable</i>"]
    else:
        bits = [f"<i>{word} MC unavailable</i>"]
    now = tok.get("mcap")
    if now and (not mc or abs(float(now) / mc - 1) > 0.05):
        bits.append(f"now {fmt_usd(now)}")
    if venue:
        bits.append(html.escape(venue))
    return " · ".join(bits)


def _ledger_row(rec: dict | None) -> str:
    """The Record row for a tracked wallet: what RayTrack's ledger has of it.

    Three different statements, never merged: the record could not be read;
    RayTrack has no trade on record (which is not "no history" -- nothing
    before tracking is read); or the measured record, with its denominator
    ("9 of 55 sells won"). A realised of exactly 0 is not printed as +$0."""
    if rec is None:
        return kit.row("Record", missing="could not be read just now")
    trades = int(rec.get("trades") or 0)
    if not trades:
        return kit.row("Record",
                      missing="none yet, history before tracking not read")
    graded = int(rec.get("graded_sells") or 0)
    won = (f"{round(rec['win_rate'] * graded / 100)} of {graded} sells won"
           if rec.get("win_rate") is not None and graded else None)
    amt = kit.usd_signed(rec.get("realised_usd"))
    if amt is not None:
        return kit.row("Record", amt, won)
    tokens = rec.get("tokens")
    return kit.row("Record", f"{trades} trade{'' if trades == 1 else 's'}",
                  (f"{tokens} token{'' if tokens == 1 else 's'}"
                   if tokens else None), won)


def _quality(v: dict | None) -> str | None:
    """The WHO line's quality tail: the stored verdict word, lower-cased
    ("proven", "inconsistent"), "poor record" when the verdict carries the
    POOR concern; None -- shown as "not assessed" -- with no verdict."""
    v = v or {}
    q = v.get("trader_quality")
    if not q:
        return None
    if "POOR" in (v.get("concerns") or []) and not _render._verdict_good(v):
        return "poor record"
    return str(q).replace("_", " ").lower()


def _tracked_who(wallet: str, v: dict | None, *, entry: bool = True) -> str:
    """`{nickname | phrase} · {short link} · {quality}`. A tracked wallet
    carries no dormancy badge, so "dormant" here is the STORED
    characteristic -- said of an entry alone (a sell is never "dormant")."""
    dormant = entry and "DORMANT" in ((v or {}).get("characteristics") or [])
    phrase = kit.subject(badges=[], dormancy_word="dormant") if dormant else None
    return kit.who(chain="solana", wallet=wallet, name=nickname(wallet),
                  phrase=phrase, quality=_quality(v), assessed=True)


def trade_note(signals: dict | None) -> str | None:
    """The one category note worth a reason line ("heavy DCA: 4th buy in
    7d", "position +80%") from `trackprefs.signals`, as the card's 💡 line.
    A fact about the TRADE, so it goes in the body every room reads (CARD
    SYSTEM v3) -- not in a per-room header. "new position" is never one:
    BUY already says it."""
    for k, s in (signals or {}).items():
        note = (s or {}).get("note")
        if note and k != "new_position":
            text = str(note).replace(": ", " · ")
            return text[:1].upper() + text[1:]
    return None


def buy_card(wallet: str, tok: dict, sol: float, usd, qty: float,
             venue: str, pos: dict, held: float, seen_ts: int | None,
             sol_px: float, record: dict | None | bool = False,
             verdict: dict | None | bool = False, *,
             change: dict | None = None, sig: str | None = None,
             note: str | None = None) -> str:
    """A tracked wallet's buy, CARD SYSTEM v3 (owner 2026-10-10: "design it
    like a pro"): line 1 the event and its size, line 2 who (nickname or
    phrase, the short address linked to its wallet page, the stored quality
    word), the one reason when there is one, then ONE quote of numbers --
    the entry MC, what it holds now, its record from the ledger -- and the
    CA. `alerts.deliver` adds this ROOM's context to the italic last line
    ("your list · DYOR", `cardkit.for_room`); the body is the same for every
    room. The buyer's full address is the 📋 Copy wallet button.

    "ADD" only when RayTrack's own ledger held an open bag before this buy
    (`change`, from `trackprefs.position_change`) -- prior history it cannot
    verify is a BUY. `record` is `ledger_record(wallet)`; left out, it is read
    here. `verdict` is `stored_verdict(wallet)`, likewise: it is the quality
    word, and a DO NOT FOLLOW finding takes the reason line and drops the
    Record row. `note` is `trade_note(signals)`. `pos` (the legacy running
    view) and `venue` are no longer printed: the SOL-only cost misread every
    stablecoin buy, and the venue is on the dashboard. Unpriced is never
    "$0": line 1 loses its figure and the Got row says what was bought.
    """
    mint = tok.get("mint") or ""
    sym = tok.get("symbol")
    # The trade's OWN price; none when it was unpriced -- the current price
    # would print today's cap as the entry.
    price = (float(usd) / qty) if (usd and qty) else None
    kind = "add" if (change or {}).get("kind") == "add" else "buy"
    v = stored_verdict(wallet) if verdict is False else verdict
    dnf = _render._follow_finding(v)
    mc, now = (_mc_at(price, tok) if price else None), tok.get("mcap")
    liq = f"Liq {_r_money(tok['liquidity'])}" if tok.get("liquidity") else None
    if mc:
        moved = (f"now {_r_money(now)}"
                 if now and abs(float(now) / mc - 1) > 0.05 else None)
        mc_row = kit.row("MC", _r_money(mc), liq, moved, qualifier="at entry")
    elif now:
        mc_row = kit.row("MC", _r_money(now), "entry not priced",
                        qualifier="now")
    else:
        mc_row = kit.row("MC", missing="unavailable")
    got = None
    if not usd:
        got = kit.row("Got", kit.qty(qty, sym) if qty else None,
                     "<i>unpriced</i>",
                     f"paid {sol:.3g} SOL" if sol else None,
                     missing="unpriced")
    # Read from chain after the trade; 0.0 is an unread balance, never "holds
    # nothing" -- a wallet that just bought holds what it bought.
    share = (f"{100 * held / tok['supply']:.2f}% of supply"
             if held > 0 and tok.get("supply") else None)
    if held > 0 and tok.get("price_usd"):
        holds = kit.row("Holds", _r_money(held * tok["price_usd"]), share)
    elif held > 0:
        holds = kit.row("Holds", kit.qty(held, sym), share)
    else:
        holds = kit.row("Holds", missing="balance unread")
    rec = ledger_record(wallet) if record is False else record
    reason = (_render._do_not_follow_line(v) if dnf
              else kit.why("reason", html.escape(kit.clip(note, kit.LINE_MAX - 3)))
              if note else None)
    return kit.card(
        kit.head(kind, _r_money(usd) if usd else None, chain="solana",
                mint=mint, symbol=sym),
        top=[_tracked_who(wallet, v), reason],
        panel_html=kit.panel(mc_row, got, holds,
                            None if dnf else _ledger_row(rec)),
        foot=[kit.ca(mint),
              kit.meta(chain="solana", tx=sig,
                      dashboard=dashboard_url(wallet=wallet))],
        budget=kit.ALERT, cap=ALERT_CAP, name="buy_card")


def _span_words(secs) -> str | None:
    try:
        return _span(float(secs)) if secs is not None and secs >= 0 else None
    except (TypeError, ValueError):
        return None


def _money_line(ch: dict, usd, sol) -> str:
    """Line 2 of a position update: what it realised, on what cost, and the
    multiple on cost -- `realised +$100 on $64.90 · 2.5x on cost`. Never
    "$0": a realised figure the ledger could not take is "realised unknown"
    with which half is missing (the sale unpriced, no cost on record, or a
    sale the ledger itself stored unpriced)."""
    realised, mult, cost = ch.get("realised"), ch.get("multiple"), ch.get(
        "cost_out")
    if realised is not None:
        s = f"realised <b>{_signed(realised)}</b>"
        if cost:
            s += f" on {fmt_usd(cost)}"
        if mult:
            s += f" · <b>{_mult(mult)}</b> on cost"
        return s
    if not usd:
        why = "the sale could not be priced"
    elif ch.get("after_unread"):
        # Reported (review): a bag BEFORE with $168 of cost and no bag after
        # (the sell row not written, the read still worked) printed "no cost
        # on record" -- a failed read stated as a fact about the bag.
        why = "the ledger's bag after this sale could not be read"
    elif not cost:
        why = "no cost on record for this bag"
    else:
        why = "the ledger stored this sale unpriced"
    sold = f"sold for {_paid(usd, sol)} · " if usd else ""
    return f"{sold}realised unknown — <i>{why}</i>"


#: A position update this much older than its sale says how old it is, so
#: a caught-up card is never read as live.
LATE_AFTER_S = 10 * 60


def _late_words(at, verb: str) -> str | None:
    """"sold 2h ago" for a card built LATE_AFTER_S or more after the event
    (`at`, chain time); None for a live one."""
    if not at:
        return None
    age = time.time() - int(at)
    words = _span_words(age) if age >= LATE_AFTER_S else None
    return f"<i>{verb} {words} ago</i>" if words else None


def _story_line(ch: dict, tok: dict, price) -> str:
    """Line 3 of a position update: the bag after it (closed / the share
    still held), how long it was held (from when THIS bag opened, the
    ledger's `opened_ts`, TO THE SALE -- `ch["at"]`), and the average entry
    MC -> the MC at the sale (and now, when the card is late enough for it
    to differ). An MC is printed only from a price x supply -- never the
    current cap passed off as the entry.

    Reported (review of the position catch-up): "held" was measured to the
    moment the card was built, so a 3-minute flip caught up two hours later
    read "Bag closed · held 2h"; and a caught-up partial printed "Still
    holds 70%" while the ledger already had a LATER row of the pair (the
    wallet had sold the rest since). With `ch["traded_since"]` the share is
    history -- "kept 70% after this sale · traded again since" -- and a
    late card says how late it is."""
    kind, share = ch.get("kind"), ch.get("share")
    bits: list[str] = []
    if kind == "exit":
        bits.append("Bag closed")
    elif ch.get("ledger_flat") and ch.get("balance_unread"):
        # The bag RayTrack saw is gone, but the chain was not read: the
        # wallet may still hold tokens from before tracking. Never "Bag
        # closed" or "Still holds 0%" (release review: a failed read was a
        # FULL EXIT).
        bits.append("Sold all RayTrack saw it buy · <i>balance unread</i>")
    elif share is not None and ch.get("traded_since"):
        bits.append(f"kept <b>{100 * max(0.0, 1.0 - share):.0f}%</b> after "
                    "this sale · <i>traded again since</i>")
    elif share is not None:
        bits.append(f"Still holds <b>{100 * max(0.0, 1.0 - share):.0f}%</b>")
    if ch.get("opened_ts"):
        end = int(ch.get("at") or time.time())
        held_for = _span_words(end - int(ch["opened_ts"]))
        if held_for:
            bits.append(f"held {held_for}")
    late = _late_words(ch.get("at"), "sold")
    if late:
        bits.append(late)
    entry = _mc_at(ch["avg_entry_usd"], tok) if ch.get("avg_entry_usd") else None
    sale = _mc_at(price, tok) if price else None
    now = tok.get("mcap") or None
    if entry and sale:
        mc = f"MC {fmt_usd(entry)} avg entry → <b>{fmt_usd(sale)}</b> at sale"
    elif sale:
        mc = f"sold at <b>{fmt_usd(sale)}</b> MC"
    elif entry and now:
        mc = f"MC {fmt_usd(entry)} avg entry → <b>{fmt_usd(now)}</b> now"
    else:
        mc = None
    if mc:
        if sale and now and abs(float(now) / sale - 1) > 0.05:
            mc += f" · now {fmt_usd(now)}"
        bits.append(mc)
    return " · ".join(bits)


def sell_card(wallet: str, tok: dict, sol: float, usd, qty: float,
              venue: str, pos: dict, held: float, seen_ts: int | None,
              sol_px: float, record: dict | None | bool = False,
              verdict: dict | None | bool = False, *,
              change: dict | None = None, sig: str | None = None) -> str:
    """A tracked wallet's sell, read from RayTrack's own LEDGER of the
    position (`change` = `trackprefs.position_change`), CARD STYLE v2. The
    ONE renderer of a sell: the live webhook (`app.evaluate`) and the
    position catch-up (`services/tracked_outcomes.position_pass`) both
    build it here, so a late card can never drift from a live one.

    A POSITION UPDATE -- a sell out of a bag the ledger saw open -- is
    three lines and the copy lines (owner, 2026-10-10: "send the update
    where its being tracked as well in form of reply cards, well
    formatted"):

      🚪 FULL EXIT · Name · $TICK   /  💰 TOOK PROFIT · sold 35% · $TICK
      ✂️ TRIMMED at a loss · sold 20%  /  🔴 SOLD 40% (realised unknown)
      realised +$100 on $64.90 · 2.5x on cost   (or "realised unknown")
      Bag closed · held 1d · MC $40k avg entry → $100k at sale

    It read the legacy `db.position`, which forgets a buy after seven days
    and costs in SOL only (a USDC-paid buy read as profit at +0.0%). A sell
    with no ledger bag before it says it was opened before tracking and
    claims no P&L. `held` is the balance read after the sell, 0.0 when
    unread (`change["balance_unread"]` says which). The record (`record`,
    a ledger replay) is read only for that plain sell: a position update's
    WHY is the position."""
    sym = _ticker(tok.get("symbol"))
    esym = html.escape(sym)
    ch = change or {}
    kind = ch.get("kind") or "sell"
    share = ch.get("share")
    price = (float(usd) / qty) if (usd and qty) else None
    tick = _tick(tok)
    mint = tok.get("mint") or ""
    v = stored_verdict(wallet) if verdict is False else verdict
    if ch.get("held_before") and (kind in trackprefs.EXIT_CHANGES
                                  or share is not None):
        nick = nickname(wallet)
        who = f" · <b>{html.escape(nick)}</b>" if nick else ""
        pct = f" · sold <b>{100 * share:.0f}%</b>" if share is not None else ""
        if kind == "exit":
            head = f"🚪 <b>FULL EXIT</b>{who} · {tick}"
        elif kind == "take_profit":
            head = f"💰 <b>TOOK PROFIT</b>{pct}{who} · {tick}"
        elif kind == "trim":
            head = f"✂️ <b>TRIMMED</b> at a loss{pct}{who} · {tick}"
        else:
            head = f"🔴 <b>SOLD {100 * share:.0f}%</b>{who} · {tick}"
        out = [head, _money_line(ch, usd, sol), _story_line(ch, tok, price),
               _who("Seller", wallet, v, entry=False, named=not nick),
               _ca(mint), links_line(mint, sig=sig, wallet=wallet)]
        return fit([x for x in out if x], cap=ALERT_CAP)
    # A sell RayTrack never saw the bag of: no cost, no P&L claimed.
    if share is not None:
        head = (f"🔴 <b>SOLD {100 * share:.0f}%</b> {tick} · "
                "realised unknown")
        sized = False
    else:
        named = _verdict_event(v, "SELL")
        head = (f"🔴 <b>{html.escape(named or 'SELL')}</b> {_paid(usd, sol)}"
                f" · {tick}")
        sized = True
    action = (f"Sold <b>{fmt_qty(qty)}</b> {esym}"
              + ("" if sized else f" for {_paid(usd, sol)}")
              + (f" at <b>{fmt_usd(_mc_at(price, tok))}</b> MC"
                 if price and _mc_at(price, tok) else "")
              + (f" · {html.escape(venue)}" if venue else ""))
    if held > 0:
        bag = (f"Still holds {fmt_qty(held)} {esym} · "
               "<i>opened before tracking — no cost basis</i>")
    else:
        bag = "<i>Bag opened before tracking — no cost basis</i>"
    rec = ledger_record(wallet) if record is False else record
    # A sell is never "GOOD DORMANT": verdict_name keeps that for an entry.
    why = _verdict_rows(v, f"sold {sym}") or record_rows(rec)
    out = [head, action, bag, *why[:2],
           _who("Seller", wallet, v, entry=False),
           _ca(mint),
           links_line(mint, sig=sig, wallet=wallet)]
    return fit([x for x in out if x], cap=ALERT_CAP)


def transfer_card(wallet: str, tok: dict, qty: float, share: float,
                  counterparty: str | None, *, price: dict | None = None,
                  sig: str | None = None, opened_ts: int | None = None,
                  cost_out: float | None = None,
                  at: int | None = None) -> str:
    """📤 MOVED OUT: a tracked wallet sent a token it holds to another
    address -- a position update, as a reply to the room's entry card when
    it has one (`alerts.deliver`). The ONE renderer for the live transfer
    feed and the position catch-up.

    Reported: "...or transferred or anything like that". NOT a sale: no
    proceeds, nothing realised. `share` is the QUANTITY share of the bag it
    moved (the caller skips the card when that cannot be known). The
    destination is named only from evidence: a known exchange (likely a
    cash-out), its ONE nickname, else a short address linked to its page.
    `cost_out` is what the moved part COST in the ledger's bag; a dollar
    value only from a STORED price (`price` = the latest snapshot row),
    with its age, said to be not proceeds. `at` is when the transfer
    happened: "held" is measured to it (a caught-up card is built hours
    later), and a late card says how late."""
    mint = tok.get("mint") or ""
    esym = html.escape(_ticker(tok.get("symbol")))
    nick = nickname(wallet)
    who = f" · <b>{html.escape(nick)}</b>" if nick else ""
    head = (f"📤 <b>MOVED OUT</b> <b>{100 * share:.0f}%</b> of the bag{who}"
            f" · {_tick(tok)}")
    dest = None
    if counterparty:
        try:
            from audit import known_services as _ks
            service = _ks.is_service("solana", counterparty)
        except Exception:                                    # noqa: BLE001
            service = False
        cnick = nickname(counterparty)
        if service:
            dest = "→ a known exchange <i>(likely a cash-out)</i>"
        elif cnick:
            dest = f"→ <b>{html.escape(cnick)}</b>"
        else:
            dest = ("→ " + _link(f"https://gmgn.ai/sol/address/{counterparty}",
                                 f"{counterparty[:4]}…{counterparty[-4:]}"))
    what = f"<b>{fmt_qty(qty)}</b> {esym} " + (dest or "moved — <i>not a sale</i>")
    bits: list[str] = []
    if opened_ts:
        held_for = _span_words(int(at or time.time()) - int(opened_ts))
        if held_for:
            bits.append(f"held {held_for}")
    late = _late_words(at, "moved")
    if late:
        bits.append(late)
    if cost_out:
        bits.append(f"cost {fmt_usd(cost_out)}")
    p = (price or {}).get("price_usd")
    if p:
        age = _span_words(time.time() - int((price or {}).get("ts") or 0)) \
            if (price or {}).get("ts") else None
        bits.append(f"≈{fmt_usd(float(p) * qty)} at the last stored price"
                    + (f" ({age} old)" if age else "")
                    + " — <i>not proceeds</i>")
    out = [head, what, " · ".join(bits),
           f"👤 <b>Wallet</b>  <code>{wallet}</code>",
           _ca(mint),
           links_line(mint, sig=sig, wallet=wallet)]
    return fit([x for x in out if x], cap=ALERT_CAP)


def trade_record(tok: dict, sig: str | None, usd, qty, venue: str | None,
                 sol, held, change: dict | None, via: str | None = None) -> dict:
    """The measured fields a tracked trade card's `tracked_alerts` rows
    store -- ONE builder for the live webhook and the position catch-up.
    `usd` None is an unpriced leg, never $0. `via` says a card came from
    the catch-up rather than the live webhook."""
    ch = change or {}
    price = (usd / qty) if (usd and qty) else None
    detail = {"venue": venue, "sol": sol, "held": held or None,
              "change": ch.get("kind"), "share": ch.get("share"),
              "realised": ch.get("realised"),
              "multiple": ch.get("multiple"),
              "held_before": ch.get("held_before"),
              "cost_out": ch.get("cost_out")}
    if via:
        detail["via"] = via
    return {"symbol": tok.get("symbol"), "tx_hash": sig, "usd": usd,
            "qty": qty or None, "price_usd": price,
            "mcap_usd": _mc_at(price, tok) if price else None,
            "detail": detail}


def sell_cooldown(recips: list, wallet: str, mint: str, change: dict,
                  drop: dict) -> list:
    """The rooms still owed a sell card: those NOT sent one for this wallet
    and token in the last `trackprefs.SELL_COOLDOWN_MIN` minutes. The rest
    are recorded SUPPRESSED with why.

    Reported (release review): sells left the buy cooldown -- rightly, it
    dropped the take profit the owner asked about -- and nothing limited
    them after that, so a wallet unwinding in eight swaps sent eight
    "TOOK PROFIT · sold 12%" replies to every room inside ninety seconds.
    The caller lets a FULL EXIT through always; a sell never cools a buy.
    Moved here from `app` so the position catch-up obeys the same window.
    One indexed read (`tracked_alerts`, this wallet, since the window); a
    store that will not answer cools nobody."""
    mins = trackprefs.SELL_COOLDOWN_MIN
    if mins <= 0 or not recips:
        return recips
    # THIS event's own card never cools it. Reported (review): the
    # catch-up sent a take profit, the webhook then delivered the same sale
    # late, its own SENT card was "a card in the last 10 minutes", and the
    # suppress flipped that row to SUPPRESSED -- the dashboard said "not
    # sent" for a card in the chat. A room holding this event's row falls
    # through to `deliver`, whose claim finds it and sends nothing.
    own = str((drop or {}).get("event_id") or "")
    try:
        from data import tracked_alerts as _t
        recent = {int(r["chat_id"]) for r in _t.feed(
            chain="solana", wallet=wallet, token=mint,
            kinds=["sell", "trim", "take_profit", "exit"], states=["SENT"],
            since=int(time.time()) - mins * 60, limit=500)
            if str(r.get("event_id") or "") != own}
    except Exception:                                        # noqa: BLE001
        return recips
    cooled = [r for r in recips if int(r["deliver_to"]) in recent]
    if cooled:
        suppress(cooled, why=f"sell card cooldown ({mins} min): this "
                             "room just got one for this wallet and "
                             "token",
                 **{**drop, "card_kind": trackprefs.card_kind(
                     "sell", change, ())})
    return [r for r in recips if int(r["deliver_to"]) not in recent]


#: Why a MOVED OUT update was not built, in the record (`transfer_skip`).
TRANSFER_DUST = (f"moved under {trackprefs.TRANSFER_MIN_SHARE:.0%} of the "
                 "bag")
TRANSFER_UNKNOWN = ("the share of the bag it moved could not be known "
                    "(balance unread, and not the whole bag)")


async def deliver_transfer(client, *, wallet: str, mint: str, sig: str,
                           qty: float, share: float, before: dict | None,
                           after: dict | None, held, counterparty,
                           recips: list, recheck=None,
                           via: str | None = None,
                           until: int | None = None,
                           at: int | None = None) -> list:
    """ONE delivery of a MOVED OUT position update: the live transfer feed
    (`app._transfer_out`) and the position catch-up both end here, under
    one event id -- `transfer_out:{sig}:{wallet}:{mint}` -- so the two can
    never both send it.

    Sized for a room without this position's entry card by
    `trackprefs.position_size`: the larger of what the moved part COST in
    the ledger's bag and its value at the last STORED price (none read
    here). A room with the entry card gets it as a reply, unheld by a bar
    (owner, 2026-10-10)."""
    tok = await enrich.token(client, mint)
    price = None
    try:
        from data import repo as _repo
        price = (_repo.latest_snapshots([("solana", mint)]) or {}).get(
            ("solana", mint))
    except Exception:                                        # noqa: BLE001
        price = None
    b_cost = float((before or {}).get("cost_usd") or 0.0)
    a_cost = float((after or {}).get("cost_usd") or 0.0) if after else None
    cost_out = (round(b_cost - a_cost, 2)
                if a_cost is not None and b_cost - a_cost > 0 else None)
    p = (price or {}).get("price_usd")
    value = float(p) * float(qty) if p else None
    since = (before or {}).get("opened_ts")
    text = transfer_card(wallet, tok, qty, share, counterparty, price=price,
                         sig=sig, opened_ts=since, cost_out=cost_out, at=at)
    detail = {"share": round(share, 4), "counterparty": counterparty,
              "held_after": held, "cost_out": cost_out,
              "value_usd": round(value, 2) if value is not None else None}
    if via:
        detail["via"] = via
    return await deliver(
        client, text, mint, recips,
        event_id=f"transfer_out:{sig}:{wallet}:{mint}", kind="transfer_out",
        wallet=wallet, recheck=recheck,
        signals={"transfer_out": {"usd": trackprefs.position_size(
            value, cost_out), "sol": 0.0, "note": None, "share": share}},
        card_kind="transfer_out", since=since, until=until,
        record={"symbol": tok.get("symbol"), "tx_hash": sig, "qty": qty,
                "detail": detail})


#: The alert kinds that are about SEVERAL tracked wallets at once
#: (`services/confluence`). `deliver` gives them no per-recipient header.
CROWD_KINDS = ("confluence", "distribution")

#: Members a crowd card lists by name (each with its full address).
CROWD_ROWS = 5


def _window_words(span_s) -> str:
    """'8 minute window', '1h05m window' -- the time the counted trades
    actually span, never the configured window passed off as it."""
    m = max(1, -(-int(span_s or 0) // 60))
    return (f"{m} minute window" if m < 60
            else f"{_span(m * 60)} window")


def _crowd_name(a: str, names: dict | None) -> str:
    """The caller's names first (canonical plus the delivering room's own
    list names), then the ONE nickname store's in-process map, then a cut
    address -- never a query here."""
    return (names or {}).get(a) or nickname(a) or f"{a[:4]}…{a[-4:]}"


def confluence_card(conf: dict, tok: dict, names: dict | None = None,
                    verdicts: dict | None = None) -> str:
    """TRACKED CONFLUENCE (buys) or TRACKED DISTRIBUTION (sells): several
    tracked wallets moving one token inside a window, as ONE card (owner
    sections 44/45, `services/confluence`).

    WHAT HAPPENED first (the headline: which side, which token), then the
    count and the MC, then WHO -- one row per counted wallet (at most
    CROWD_ROWS, the rest counted): its name, the quality its stored verdict
    earns ("not assessed" when it has none, never "unproven"), its USD, its
    trade count and how long ago, a distribution row adding the share of its
    recorded bag sold (a QUANTITY ratio) -- with its FULL address under it as
    <code> (CARD STYLE v2: the folded list of addresses is gone), then SIZE
    (combined USD, trades, the window the trades actually span), the CA, the
    ONE WHY naming the independent count, and the links. Wallets linked by
    funding are marked 🔗 and counted once. An unpriced wallet is listed as
    unpriced, never as $0, and does not count.

    `names` {address: label} are the canonical nicknames plus the
    delivering room's own list names, chosen by the caller: a DM nickname
    must never print in a group. `verdicts` is ONE
    `data.wallet_verdicts.for_alert` read. Ends with `fit()`.
    """
    sell = conf.get("side") == "sell"
    sym = html.escape(_ticker(tok.get("symbol")))
    mint = tok.get("mint") or conf.get("token") or ""
    members = list(conf.get("wallets") or [])
    n, ind = len(members), int(conf.get("independent") or 0)
    tier = int(conf.get("tier") or ind)
    if sell:
        icon = "🔻🔻" if tier >= 4 else "🔻"
        head = f"{icon} <b>TRACKED DISTRIBUTION</b> · <b>{sym}</b>"
        doing, noun = "reducing", "sell"
    else:
        icon = "🔥🔥" if tier >= 4 else "🔥"
        head = f"{icon} <b>TRACKED CONFLUENCE</b> · <b>{sym}</b>"
        doing, noun = "accumulating", "buy"
    count = (f"<b>{n}</b> tracked wallets {doing}"
             + (f" (<b>{ind}</b> independent)" if ind < n else ""))
    if tok.get("mcap"):
        count += f" · MC <b>{fmt_usd(tok['mcap'])}</b>"
    rows = []
    for i, m in enumerate(members[:CROWD_ROWS], 1):
        a = m["wallet"]
        bits = [who_tag(_crowd_name(a, names), (verdicts or {}).get(a),
                        entry=not sell,
                        href=f"https://gmgn.ai/sol/address/{a}"),
                f"<b>{fmt_usd(m['usd'])}</b>"
                + (" <i>+ unpriced</i>" if m.get("unpriced") else ""),
                f"{m['n']} {noun}{'' if m['n'] == 1 else 's'}"]
        if sell:
            share = m.get("share")
            bits.append(f"{100 * share:.0f}% of its bag" if share is not None
                        else "<i>share of bag unknown</i>")
        bits.append(_ago(m["last_ts"]))
        rows.append(f"{i}. {'🔗 ' if m.get('linked') else ''}" + " · ".join(bits))
        rows.append(f"<code>{html.escape(a)}</code>")
    if n > CROWD_ROWS:
        rows.append(f"<i>…and {n - CROWD_ROWS} more</i>")
    for m in (conf.get("unpriced") or [])[:2]:
        a = m["wallet"]
        rows.append(f"• {who_tag(_crowd_name(a, names), (verdicts or {}).get(a), entry=not sell)}"
                    f" · <i>unpriced, not counted</i> · {_ago(m['last_ts'])}")
    size = (f"{'Sold' if sell else 'Combined'} <b>{fmt_usd(conf.get('combined_usd'))}</b>"
            + (" combined" if sell else "")
            + f" · <b>{conf.get('trades')}</b> {noun}s"
            + f" · <b>{_window_words(conf.get('span_s'))}</b>")
    floor = fmt_usd(conf.get("min_usd") or 0)
    if sell:
        why = (f"💡 <b>Why:</b> {ind} independently tracked wallets cut "
               f"their {sym} inside one window, each at least {floor} out.")
    else:
        why = (f"💡 <b>Why:</b> {ind} independently tracked wallets are "
               f"increasing exposure to {sym}, each at least {floor} in.")
    out = [head, count, _quoted(rows), size, _ca(mint), why]
    groups = conf.get("linked_groups") or []
    if groups:
        k = int(conf.get("linked_wallets") or 0)
        ev = (groups[0].get("evidence") if len(groups) == 1
              else f"are in {len(groups)} linked groups")
        # Evidence words only: "share a funder" is a stored fact, "one
        # person" would be an accusation the evidence cannot carry.
        out.append(f"🔗 <i>{k} of them {html.escape(ev or 'are linked')}, "
                   "so each linked group counts once."
                   + (f" {html.escape(conf['note'])}" if conf.get("note")
                      else "") + "</i>")
    out.append(links_line(mint, token_dash=True))
    return fit([x for x in out if x], cap=ALERT_CAP)


NL = chr(10)


def followup_card(f: dict, tok: dict, sol_px: float) -> str:
    """Posted as a reply to the original alert, one hour later. CARD STYLE
    v2: the move on line 1, the market on line 2, what following that buy
    made on line 3."""
    sym = html.escape(_ticker(tok.get("symbol") or f.get("symbol")))
    p0 = f.get("price0") or 0
    p1 = tok.get("price_usd") or 0
    mins = int((time.time() - f["created_ts"]) / 60)
    # Two different gaps, and only one of them means "no price". Reporting
    # both as "price unavailable" threw away a figure that was in hand: a
    # token can be priced now and simply have had no price recorded when it
    # was alerted on.
    head = f"⏱ <b>{_span(time.time() - f['created_ts'])} later</b> · <b>{sym}</b>"
    if p1 and not p0:
        line = [f"now {fmt_price(p1)}"]
        if tok.get('mcap'):
            line.append(f"MC {fmt_usd(tok['mcap'])}")
        return fit([head, " · ".join(line),
                    "<i>No price was recorded when this was alerted, so "
                    "there is nothing to compare it against.</i>"])
    if not p1:
        return fit([head, "<i>Could not get a price just now — both indexes "
                          "declined. The token is fine; the lookup was not.</i>"])
    pct = (p1 / p0 - 1) * 100
    icon = "🟩" if pct >= 0 else "🟥"
    verdict = ("mooned" if pct >= 100 else "up" if pct >= 5 else
               "flat" if pct > -5 else "down" if pct > -50 else "rugged")
    out = [f"⏱ <b>{mins}m later</b> · <b>{sym}</b> {icon} <b>{pct:+.1f}%</b>"
           f" · <i>{verdict}</i>"]
    mkt = [f"{fmt_price(p0)} → <b>{fmt_price(p1)}</b>"]
    if f.get("mcap0") and tok.get("mcap"):
        mkt.append(f"MC {fmt_usd(f['mcap0'])} → <b>{fmt_usd(tok['mcap'])}</b>")
    out.append(" · ".join(mkt))
    if f.get("sol_spent"):
        pnl = f["sol_spent"] * (pct / 100)
        # USD first, like every other card; without a SOL price the dollar
        # figure is unknown and says so, never "$0".
        out.append(f"Following that buy: <b>{'+' if pnl >= 0 else '−'}"
                   f"{fmt_usd(abs(pnl * sol_px))}</b> ({pnl:+.3g} SOL) on "
                   f"{f['sol_spent']:.3g} SOL" if sol_px else
                   f"Following that buy: <b>{pnl:+.3g} SOL</b> on "
                   f"{f['sol_spent']:.3g} SOL <i>· USD price unavailable</i>")
    return fit(out)


def _track_row(chat_id: int, mint: str) -> list:
    """ONE button under an alert, labelled with this room's tracking state
    for the token (`cardkit.track_button`: Track token / Tracking on /
    Resume tracking) -- never hidden (SS9), never a subscription by itself.

    Wrapped and swallowed. An unreadable store costs the card a button, never
    the card -- an alert that failed to send because a footer could not be
    built would be the worst possible trade.

    Solana in practice, because this is the legacy tracked-wallet path, but the
    chain is named rather than assumed so the callback stays correct if it ever
    reaches another one.
    """
    try:
        from services import tracking_service as _ts
        state = _ts.get(chat_id, "solana", mint)
        btn = kit.track_button("solana", mint, state or {})
        return [btn] if btn else []
    except Exception:
        return []

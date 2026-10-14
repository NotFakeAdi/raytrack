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
from audit.render import money as _r_money, token_price as _r_price, nickname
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


_fmt_usd = fmt_usd          # kept for existing callers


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


# What a wallet card may spend, leaving room for what `deliver` adds to its
# meta line (`cardkit.for_room`: whose list, the person's own escaped name
# for the wallet of up to personal.NAME_MAX, DYOR). A card fitted to the
# full 4096 and THEN given that would be over Telegram's limit, and an
# over-long message is refused whole.
ALERT_CAP = 3700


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
    """One room's keyboard for a tracked card (CARD SYSTEM v3), built the
    way `render.alert_keyboard` builds a watch alert's -- through
    `cardkit.keyboard`, so no label truncates and no card grows a fourth
    row: the copy row FIRST ("at least let me copy the buyer"; a crowd card
    has no one wallet, so the CA alone), then the trade venues -- Jupiter /
    Photon / BullX -- then ONE button with this room's tracking state
    (`cardkit.track_button`). The chart and the dashboard are text links on
    the card (the ticker and the meta line), never buttons that repeat them.
    A reply (`track=False`: a sell, a take profit, an exit, a move) carries
    no tracking control -- the first card of the position does. Wrapped: a
    keyboard is never worth the card, so a piece that fails leaves the copy
    row (a budget breach still raises under CARDKIT_STRICT, in the tests)."""
    copy = kit.copy_buttons(wallet, mint)
    try:
        venues = [b for row in enrich.links(mint) for b in row
                  if "Chart" not in str(b.get("text"))]
        # `_track_row` is a list of ROWS (one, or none on an unreadable
        # store), each row a list of buttons.
        return kit.keyboard(copy, venues,
                            *(_track_row(chat_id, mint) if track else []))
    except kit.CardBudgetError:
        raise
    except Exception:                                        # noqa: BLE001
        return {"inline_keyboard": [copy] if copy else []}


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
        # CARD SYSTEM v3, every tracked card: ONE body in every room, and
        # this ROOM's context -- whose list, as what name -- with DYOR in
        # the italic meta line (`cardkit.for_room`). The v2 "📌" header line
        # pushed the event off the notification, and TESTING_NOTICE was a
        # second footer. A crowd card names its members on its own rows, so
        # it gets DYOR alone -- and keeps its tracking button: it is a
        # first card, never a reply (a distribution's kind is "sell").
        text = (kit.for_room(body, dyor=True)
                if members or kind in CROWD_KINDS
                else kit.for_room(body, *room_bits(r, wallet), dyor=True))
        payload = {"chat_id": to, "text": text,
                   "parse_mode": "HTML", "disable_web_page_preview": True,
                   "reply_markup": alert_buttons(
                       to, mint, None if members else wallet,
                       track=bool(members) or ck_kind_tracks(ck))}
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
    """The market cap at a trade's own price: price x supply. None when no
    supply is known -- never the current MC passed off as the entry.

    The supply is the token's on record, else the one the SAME reading
    implies (its cap over its price -- the order wallet-ledger.md uses):
    getAsset can fail while the index still prices the token, and the
    buy card then printed "🟢 BUY $1.1k" above "entry not priced"."""
    try:
        if not price:
            return None
        supply = float(tok.get("supply") or 0.0)
        if not supply and tok.get("mcap") and tok.get("price_usd"):
            supply = float(tok["mcap"]) / float(tok["price_usd"])
        return float(price) * supply if supply > 0 else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def ledger_record(wallet: str, chain: str = "solana", *,
                  sig: str | None = None) -> dict | None:
    """The wallet's record from the ledger, for the WHY line of its card.

    `sig` is the transaction the card announces: the webhook ingests the
    leg (`app._record_leg`) BEFORE the card is built, so a first buy read
    "Record 1 trade · 1 token" -- the card's own event counted as its
    history. With `sig`, the trade and token counts are of every OTHER
    trade. `realised_state` and `sells` ride along: a record whose sells
    were not all graded is said to be over its graded sells only.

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
    trades, tokens = t.get("trades") or 0, t.get("tokens")
    graded = hz.get("graded_sells") or 0
    sells, state = hz.get("sells") or 0, hz.get("realised_state")
    if sig:
        rows = book.get("trades") or []
        others = [x for x in rows if x.get("tx_hash") != sig]
        trades, tokens = len(others), len({x.get("token") for x in others})
        # The card's own sell out of no open bag is ungraded: left in, it
        # read "Record 1 trade · 2 sells ungraded" beside its own event.
        own = sum(1 for x in rows
                  if x.get("tx_hash") == sig and x.get("side") == "sell")
        if own:
            sells = max(graded, sells - own)
            state = ("not_measured" if not sells else
                     "measured" if graded >= sells else "partial")
    return {"trades": trades, "tokens": tokens,
            "realised_usd": hz.get("realised_usd"),
            "realised_state": state,
            "win_rate": hz.get("win_rate"),
            "sells": sells, "graded_sells": graded}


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


# ------------------------------------------------------- CARD SYSTEM v3 --
#
# Owner, 2026-10-10, about every alert card: "all these alert cards aren't
# looking good, unorganised, poor texting and formatting ... design it like
# a pro". Every tracked card is `cardkit.card`: line 1 the event and its
# figure, the WHO line (the short address linked, the stored quality word),
# at most one reason, ONE quote of numbers, the CA, and the italic meta line
# `deliver` adds this room's context to. The grammar, the number words and
# the honest phrases are docs/CARD_SYSTEM_V3.md; what left a card (the
# 30-day record, venues, quantities) is on the dashboard's wallet page.


def _none_before(event: str, v: dict | None) -> str:
    """The Record row's words when the ledger holds no trade but the one
    the card announces: "none before this buy", and how much history that
    covers, from the STORED verdict's coverage -- the whole history read,
    a backfill read in part (nothing to add: what it read had none), or
    nothing before tracking read (no verdict says otherwise)."""
    v = v or {}
    head = f"none before this {event}"
    if v.get("history_complete"):
        return f"{head}, whole history read"
    if v.get("coverage_mode") == "backfilled":
        return head
    return f"{head}, older history unread"


def _ledger_row(rec: dict | None, v: dict | None = None,
                event: str = "buy") -> str:
    """The Record row for a tracked wallet: what RayTrack's ledger has of it.

    Three different statements, never merged: the record could not be read;
    RayTrack has no trade on record before this one (which is not "no
    history": `_none_before` says how much was read, from the stored
    verdict `v`); or the measured record, with its denominator ("9 of 55
    sells won") -- "graded sells" when some sells could not be graded
    (`realised_state` partial: unpriced, or out of a bag of unknown cost),
    so a partial figure is never the whole record. A realised of exactly 0
    is not printed as +$0. `event` is "buy" or "sell": the card's own."""
    if rec is None:
        return kit.row("Record", missing="could not be read just now")
    trades = int(rec.get("trades") or 0)
    if not trades:
        return kit.row("Record", missing=_none_before(event, v))
    graded = int(rec.get("graded_sells") or 0)
    partial = rec.get("realised_state") == "partial"
    won = (f"{round(rec['win_rate'] * graded / 100)} of {graded}"
           f"{' graded' if partial else ''} sells won"
           if rec.get("win_rate") is not None and graded else None)
    ungraded = int(rec.get("sells") or 0) - graded
    left = (f"{ungraded} sell{'' if ungraded == 1 else 's'} ungraded"
            if partial and ungraded > 0 else None)
    amt = kit.usd_signed(rec.get("realised_usd"))
    if amt is not None:
        out, tails = kit.row("Record", amt), (won, left)
    else:
        tokens = rec.get("tokens")
        out = kit.row("Record", f"{trades} trade{'' if trades == 1 else 's'}")
        tails = (f"{tokens} token{'' if tokens == 1 else 's'}"
                 if tokens else None, won, left)
    # In order, at most two, stopping at the first that would wrap: "N sells
    # ungraded" qualifies the win figure, so it never outlives it.
    n = 0
    for t in tails:
        if not t:
            continue
        if n == 2 or kit.width(f"{out} · {t}") > kit.LINE_MAX:
            break
        out, n = f"{out} · {t}", n + 1
    return out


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


def _added_to(change: dict | None, sym) -> str | None:
    """An ADD's Before row: the ledger's open bag this buy added to --
    `Before 30.3M $BOCCA · $3.3k cost · held 2d`. An ADD panel was a
    BUY's, so the gallery's "ADD $1.1k" sat beside "Holds $1.1k" -- the
    add alone, as if nothing was held. The cost is the ledger's cost of
    the bag's PRICED part (`fold_bag`), printed only when that is the
    whole bag and always as "cost", never a position value (the .415 trap:
    a stored cost beside an alert's one buy read as three numbers that
    cannot all be true). "held" runs to the add (`at`)."""
    ch = change or {}
    b_qty = ch.get("held_before")
    if not b_qty:
        return None
    ps = ch.get("priced_share_before")
    cost = (f"{_r_money(ch['cost_before'])} cost"
            if ch.get("cost_before") and ps is not None and ps >= 0.999
            else None)
    held_for = _held_words(ch.get("opened_ts"), ch.get("at"))
    return _render._with_tails(kit.row("Before", kit.qty(b_qty, sym)), cost,
                               f"held {held_for}" if held_for else None)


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
    verify is a BUY -- and an ADD says what it added to (`_added_to`, the
    first row to go when the panel is full). `record` is
    `ledger_record(wallet, sig=sig)`; left out, it is read here, without the
    buy this card announces. `verdict` is `stored_verdict(wallet)`,
    likewise: it is the quality word (and the Record row's coverage), and a
    DO NOT FOLLOW finding takes the reason line and drops the Record row.
    `note` is `trade_note(signals)`. `pos` (the legacy running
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
        # "entry not priced" only when it was not: a priced buy with no
        # supply to cap it at printed "BUY $1.1k" above "entry not priced"
        # (the rule `_sale_mc_row` already keeps).
        mc_row = kit.row("MC", _r_money(now),
                         None if price else "entry not priced",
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
    # nothing" -- a wallet that just bought holds what it bought. A share
    # under 0.005% is "&lt;0.01%", never "0.00%" beside a held bag.
    share = None
    if held > 0 and tok.get("supply"):
        pct = 100 * held / float(tok["supply"])
        share = ("&lt;0.01% of supply" if 0 < pct < 0.005
                 else f"{pct:.2f}% of supply")
    if held > 0 and tok.get("price_usd"):
        holds = kit.row("Holds", _r_money(held * tok["price_usd"]), share)
    elif held > 0:
        holds = kit.row("Holds", kit.qty(held, sym), share)
    else:
        holds = kit.row("Holds", missing="balance unread")
    rec = ledger_record(wallet, sig=sig) if record is False else record
    reason = (_render._do_not_follow_line(v) if dnf
              else kit.why("reason", html.escape(kit.clip(note, kit.LINE_MAX - 3)))
              if note else None)
    rows = _render._trim_rows(
        [("mc", mc_row), ("got", got),
         ("before", _added_to(change, sym) if kind == "add" else None),
         ("holds", holds),
         ("record", None if dnf else _ledger_row(rec, v))],
        ("before",))
    return kit.card(
        kit.head(kind, _r_money(usd) if usd else None, chain="solana",
                mint=mint, symbol=sym),
        top=[_tracked_who(wallet, v), reason],
        panel_html=kit.panel(*rows),
        foot=[kit.ca(mint),
              kit.meta(chain="solana", tx=sig,
                      dashboard=dashboard_url(wallet=wallet))],
        budget=kit.ALERT, cap=ALERT_CAP, name="buy_card")


def _held_words(opened_ts, at) -> str | None:
    """How long THIS bag was held: from when it opened (the ledger's
    `opened_ts`) TO THE EVENT (`at`, chain time). Reported (review of the
    position catch-up): "held" was measured to the moment the card was
    built, so a 3-minute flip caught up two hours later read "held 2h"."""
    if not opened_ts:
        return None
    try:
        return kit.dur(int(at or time.time()) - int(opened_ts))
    except (TypeError, ValueError):
        return None


#: A position update this much older than its event says how old it is in
#: its meta line, so a caught-up card is never read as live.
LATE_AFTER_S = 10 * 60


def _late_words(at, verb: str) -> str | None:
    """"sold 2h ago" for a card built LATE_AFTER_S or more after the event
    (`at`, chain time) -- a meta-line bit (CARD SYSTEM v3: lateness is
    context, never a row); None for a live card."""
    if not at:
        return None
    try:
        age = time.time() - int(at)
    except (TypeError, ValueError):
        return None
    return f"{verb} {kit.dur(age)} ago" if age >= LATE_AFTER_S else None


def _realised_missing(ch: dict, usd) -> str:
    """Why a sale's realised is UNKNOWN -- never "$0" -- naming the half
    that is missing: the sale was not priced; the ledger's bag after it
    could not be read (reported, review: a bag BEFORE with $168 of cost and
    no bag after printed "no cost on record" -- a failed read stated as a
    fact about the bag); no cost on record; or a sale the ledger itself
    stored unpriced (its SOL price was too old) that this card could price."""
    if not usd:
        return "unknown, the sale was not priced"
    if ch.get("after_unread"):
        return "unknown, the bag after it was not read"
    if not ch.get("cost_out"):
        return "unknown, no cost on record for this bag"
    return "unknown, the ledger stored it unpriced"


def _sale_mc_row(tok: dict, price, avg_entry=None) -> str | None:
    """`MC $231k at sale · $109k avg entry · now $4.1M`. A cap only from a
    price x supply -- the sale's own, the bag's average entry -- never
    today's passed off as either: today's is a tail when it has moved, or
    the value (with "sale not priced") when the sale had no price."""
    entry = _mc_at(avg_entry, tok) if avg_entry else None
    sale = _mc_at(price, tok) if price else None
    now = tok.get("mcap") or None
    was = f"{_r_money(entry)} avg entry" if entry else None
    if sale:
        moved = (f"now {_r_money(now)}"
                 if now and abs(float(now) / sale - 1) > 0.05 else None)
        return _render._with_tails(
            kit.row("MC", _r_money(sale), qualifier="at sale"), was, moved)
    if now:
        return _render._with_tails(
            kit.row("MC", _r_money(now), qualifier="now"), was,
            None if price else "sale not priced")
    return None


def _position_update(ch: dict, tok: dict, usd, qty, price) -> tuple:
    """(line-1 kind, line-1 figure, rows, meta bits) of a POSITION UPDATE --
    a sell out of a bag RayTrack's ledger saw open (owner, 2026-10-10: "send
    the update where its being tracked as well in form of reply cards, well
    formatted").

    Line 1 says what it realised: TAKE PROFIT +$420 / TRIM −$20 / FULL EXIT
    +$100. A sale whose realised is unknown carries no figure (FULL EXIT,
    or SELL with its share) and a Realised row says which half is missing
    -- never $0. Then what it sold (the share, for what, the multiple on
    cost), the MC story, and what it kept. FULL EXIT only when the balance
    was READ empty (`trackprefs.position_change`): a flat ledger bag with
    an unread balance is "Kept balance unread" -- the wallet may hold
    tokens from before tracking (release review: a failed read was a FULL
    EXIT). A caught-up sale whose ledger already holds a LATER row of the
    pair (`traded_since`) keeps its share as history -- "Kept 70% after
    this sale", "traded again since" in the meta -- never "still holds"."""
    kind, share = ch.get("kind"), ch.get("share")
    r = ch.get("realised")
    # A realised that rounds to the cent is still measured, not unknown.
    fig = kit.usd_signed(r) or ("+&lt;$1" if r is not None else None)
    priced_kind = kind in trackprefs.EXIT_CHANGES
    whole = kind == "exit"
    flat_unread = bool(ch.get("ledger_flat") and ch.get("balance_unread"))
    if priced_kind:
        head_kind, head_fig = kind, fig
    else:
        head_kind = "sell"
        head_fig = kit.share(100 * share) if share is not None else None
    if whole:
        what = "all"
    elif flat_unread:
        what = "all RayTrack saw"
    elif priced_kind and share is not None:
        what = kit.share(100 * share)
    else:
        what = kit.qty(qty, tok.get("symbol")) if qty else None
    sold = kit.row("Sold", what, missing="amount unknown",
                   qualifier=f"for {_r_money(usd)}" if usd else None)
    if not usd:
        sold = _render._with_tails(sold, "<i>unpriced</i>")
    elif ch.get("multiple"):
        # The multiple ON WHAT COST (the owner's screenshot: an exit at
        # 0.1x, -$146 on $168 -- the cost is what makes $22 of proceeds a
        # big event); the shorter form when the row would wrap. Part of the
        # sale out of tokens with no cost on record (`backed_share`): the
        # multiple and the realised are the PRICED part's, so no cost figure
        # sits beside the whole proceeds -- "Sold 35% for $805 · 1.0x on
        # $385 cost" was $805 over $385, 2.1x, in the same row.
        m = kit.mult(ch["multiple"])
        cost = ch.get("cost_out")
        backed = ch.get("backed_share")
        opts = ((f"{m} on priced part",)
                if backed is not None and backed < 0.999
                else (f"{m} on {_r_money(cost)} cost" if cost else None,
                      f"{m} on cost"))
        sold = next((f"{sold} · {t}" for t in opts
                     if t and kit.width(f"{sold} · {t}") <= kit.LINE_MAX),
                    sold)
    realised = (None if fig is not None
                else kit.row("Realised", missing=_realised_missing(ch, usd)))
    held_for = _held_words(ch.get("opened_ts"), ch.get("at"))
    held_tail = f"held {held_for}" if held_for else None
    bits: list = []
    if whole:
        kept = (kit.row("Held", held_for, "bag closed") if held_for
                else kit.row("Kept", "nothing", "bag closed"))
    elif flat_unread:
        kept = kit.row("Kept", None, held_tail, missing="balance unread")
    elif share is not None:
        later = bool(ch.get("traded_since"))
        kept = kit.row("Kept", kit.share(100 * max(0.0, 1.0 - share)),
                       held_tail,
                       qualifier="after this sale" if later else None)
        if later:
            bits.append("traded again since")
    else:
        kept = kit.row("Held", held_for) if held_for else None
    rows = [sold, realised,
            _sale_mc_row(tok, price, ch.get("avg_entry_usd")), kept]
    return head_kind, head_fig, rows, bits


def _plain_sell(ch: dict, tok: dict, usd, qty, held, price, rec,
                dnf: bool, v: dict | None = None) -> tuple:
    """(line-1 figure, rows) of a sell out of a bag RayTrack never saw
    open: no cost, so no P&L is claimed -- the Cost row says why, and only
    what is known: the ledger could not be read (`ledger_unread`: a store
    failure was printed as "opened before tracking", a fact about the bag),
    else no OPEN bag on record -- true of a bag from before tracking, of
    tokens that arrived by transfer or airdrop, and of a ledger whose
    earlier bag of the token CLOSED (so never "no buy on record"). Line 1
    carries the share of what the chain held (`position_change`, from the
    balance read after it) or, without one, the dollar size; unpriced
    carries neither and the Sold row says so. What it kept is the balance
    read after the sale: 0.0 is unread unless the ledger says the read
    worked (`balance_unread` False) -- unknown is never "kept nothing". The
    wallet's Record closes the panel unless a DO NOT FOLLOW finding took the
    reason line; at most four rows, what it kept going first."""
    share = ch.get("share")
    sym = tok.get("symbol")
    fig = (kit.share(100 * share) if share is not None
           else _r_money(usd) if usd else None)
    sold = kit.row("Sold", kit.qty(qty, sym) if qty else None,
                   None if usd else "<i>unpriced</i>",
                   qualifier=(f"for {_r_money(usd)}"
                              if usd and share is not None else None),
                   missing="amount unknown")
    if held and held > 0:
        kept = kit.row("Kept", kit.qty(held, sym))
    elif ch.get("balance_unread"):
        kept = kit.row("Kept", missing="balance unread")
    elif ch.get("balance_unread") is False:
        kept = kit.row("Kept", "nothing")
    else:
        kept = None
    cost = kit.row("Cost", missing=(
        "not known, the ledger could not be read" if ch.get("ledger_unread")
        else "not known, no open bag on record"))
    rows = _render._trim_rows(
        [("sold", sold), ("mc", _sale_mc_row(tok, price)), ("kept", kept),
         ("cost", cost),
         ("record", None if dnf else _ledger_row(rec, v, "sell"))],
        ("kept", "mc"))
    return fig, rows


def sell_card(wallet: str, tok: dict, sol: float, usd, qty: float,
              venue: str, pos: dict, held: float, seen_ts: int | None,
              sol_px: float, record: dict | None | bool = False,
              verdict: dict | None | bool = False, *,
              change: dict | None = None, sig: str | None = None,
              note: str | None = None) -> str:
    """A tracked wallet's sell, CARD SYSTEM v3 (owner 2026-10-10: "design it
    like a pro"), read from RayTrack's own LEDGER of the position (`change`
    = `trackprefs.position_change`). The ONE renderer of a sell: the live
    webhook (`app.evaluate`) and the position catch-up (`services/
    tracked_outcomes.position_pass`) both build it here, so a late card can
    never drift from a live one.

    Line 1 the event and its figure, line 2 who (`_tracked_who`; a sell is
    never "dormant"), at most one reason -- a DO NOT FOLLOW finding, else
    the trade's category note (`trade_note`: "Sold 100% of the position"
    when only the legacy view knew the share) -- ONE quote of numbers, the
    CA; `alerts.deliver` adds this room's context to the meta line. A
    POSITION UPDATE (a bag the ledger saw open) is `_position_update`; a
    sell with no ledger bag before it claims no P&L (`_plain_sell`) and
    carries the wallet's Record (`record`, a ledger replay read only for
    it). The legacy `db.position` forgot a buy after seven days and costed
    in SOL only (a USDC-paid buy read as profit at +0.0%): `pos`, `venue`,
    `sol`, `seen_ts` and `sol_px` are no longer printed. `held` is the
    balance read after the sell, 0.0 when unread (`change["balance_unread"]`
    says which)."""
    mint = tok.get("mint") or ""
    ch = change or {}
    kind = ch.get("kind") or "sell"
    share = ch.get("share")
    price = (float(usd) / qty) if (usd and qty) else None
    v = stored_verdict(wallet) if verdict is False else verdict
    dnf = _render._follow_finding(v)
    reason = _render._do_not_follow_line(v) if dnf else None
    if ch.get("held_before") and (kind in trackprefs.EXIT_CHANGES
                                  or share is not None):
        head_kind, fig, rows, bits = _position_update(ch, tok, usd, qty,
                                                      price)
    else:
        # Without the sell just recorded: the webhook ingests the leg
        # before the card, so it counted itself as the wallet's record.
        rec = ledger_record(wallet, sig=sig) if record is False else record
        head_kind, bits = "sell", []
        fig, rows = _plain_sell(ch, tok, usd, qty, held, price, rec, dnf, v)
        if not reason and note:
            reason = kit.why("reason", kit.esc(kit.clip(note,
                                                        kit.LINE_MAX - 3)))
    return kit.card(
        kit.head(head_kind, fig, chain="solana", mint=mint,
                 symbol=tok.get("symbol")),
        top=[_tracked_who(wallet, v, entry=False), reason],
        panel_html=kit.panel(*rows),
        foot=[kit.ca(mint),
              kit.meta(chain="solana", tx=sig,
                       dashboard=dashboard_url(wallet=wallet),
                       bits=[_late_words(ch.get("at"), "sold"), *bits])],
        budget=kit.ALERT, cap=ALERT_CAP, name="sell_card")


def _destination(counterparty) -> str:
    """The reason line of a MOVED OUT card: where it went, named only from
    evidence -- a known exchange (likely a cash-out), the address's ONE
    nickname, else its short form linked to its page -- and, unless it went
    to an exchange, that a transfer is not a sale (no proceeds, nothing
    realised). Reported: "...or transferred or anything like that"."""
    if not counterparty:
        return kit.why("reason", "A transfer, not a sale")
    try:
        from audit import known_services as _ks
        service = _ks.is_service("solana", counterparty)
    except Exception:                                        # noqa: BLE001
        service = False
    if service:
        return kit.why("reason", "To a known exchange · likely a cash-out")
    cnick = nickname(counterparty)
    to = (kit.esc(kit.clip(cnick, 18)) if cnick
          else kit.wallet_link("solana", counterparty))
    return kit.why("reason", f"To {to} · a transfer, not a sale")


def _value_words(price: dict | None, qty) -> list[str]:
    """What the moved tokens were worth at the last STORED price (none is
    read here), longest phrase first -- "≈$1.1k now, not proceeds" while
    the price is fresh, "≈$1.1k 2h ago, …" when it is not -- and never a
    value without "not proceeds": a transfer realises nothing."""
    p = (price or {}).get("price_usd")
    if not p:
        return []
    val = f"≈{_r_money(float(p) * float(qty or 0))}"
    ts = (price or {}).get("ts")
    if not ts:
        when = "at last price"
    else:
        age = max(0.0, time.time() - int(ts))
        when = ("now" if age < LATE_AFTER_S
                else f"{(kit.dur(age) or '').split(' ')[0]} ago")
    return [f"{val} {when}, not proceeds", f"{val}, not proceeds"]


def transfer_card(wallet: str, tok: dict, qty: float, share: float,
                  counterparty: str | None, *, price: dict | None = None,
                  sig: str | None = None, opened_ts: int | None = None,
                  cost_out: float | None = None, at: int | None = None,
                  verdict: dict | None | bool = False,
                  cost_unread: bool = False) -> str:
    """📤 MOVED OUT, CARD SYSTEM v3: a tracked wallet sent a token it holds
    to another address -- a position update, a reply to the room's entry
    card when it has one (`alerts.deliver`). The ONE renderer for the live
    transfer feed and the position catch-up.

    NOT a sale: no proceeds, nothing realised. `share` is the QUANTITY share
    of the bag it moved (the caller skips the card when that cannot be
    known) -- line 1, and what it kept on the Sent row. The destination is
    the reason line (`_destination`). `cost_out` is what the moved part
    COST in the ledger's bag; a dollar value only from a STORED price
    (`price` = the latest snapshot row), with its age, said to be not
    proceeds. `at` is when the transfer happened: "held" is measured to it
    (a caught-up card is built hours later), and a late card says how late
    in its meta. `verdict` is `stored_verdict(wallet)`, read here when left
    out: the WHO line's quality word. `cost_unread`: the bag before had a
    cost and the bag after could not be read, so the moved part's cost is
    "not read just now" -- never "not on record", a failed write stated as
    a fact about the bag (`_realised_missing`'s after_unread, for sells)."""
    mint = tok.get("mint") or ""
    sym = tok.get("symbol")
    v = stored_verdict(wallet) if verdict is False else verdict
    kept = (None if share >= 0.999
            else f"{kit.share(100 * max(0.0, 1.0 - share))} kept")
    cost = None
    phrases = _value_words(price, qty)
    if cost_out or phrases or cost_unread:
        cost = kit.row("Cost", _r_money(cost_out) if cost_out else None,
                       missing=("not read just now" if cost_unread
                                else "not on record"))
        cost = next((f"{cost} · {p}" for p in phrases
                     if kit.width(f"{cost} · {p}") <= kit.LINE_MAX), cost)
    held_for = _held_words(opened_ts, at)
    return kit.card(
        kit.head("transfer_out", kit.share(100 * share), chain="solana",
                 mint=mint, symbol=sym),
        top=[_tracked_who(wallet, v, entry=False),
             _destination(counterparty)],
        panel_html=kit.panel(kit.row("Sent", kit.qty(qty, sym), kept), cost,
                             kit.row("Held", held_for) if held_for else None),
        foot=[kit.ca(mint),
              kit.meta(chain="solana", tx=sig,
                       dashboard=dashboard_url(wallet=wallet),
                       bits=[_late_words(at, "moved")])],
        budget=kit.ALERT, cap=ALERT_CAP, name="transfer_card")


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
    # An unnamed token is "" from `enrich.token`: stored as unknown, NULL.
    return {"symbol": tok.get("symbol") or None, "tx_hash": sig, "usd": usd,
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
    # No bag after a bag WITH a cost: on the live path that is this
    # transfer's row missing from `token_transfers` (the wrapped write
    # failed) -- a failed read, never "Cost not on record".
    cost_unread = after is None and b_cost > 0
    p = (price or {}).get("price_usd")
    value = float(p) * float(qty) if p else None
    since = (before or {}).get("opened_ts")
    text = transfer_card(wallet, tok, qty, share, counterparty, price=price,
                         sig=sig, opened_ts=since, cost_out=cost_out, at=at,
                         cost_unread=cost_unread)
    detail = {"share": round(share, 4), "counterparty": counterparty,
              "held_after": held, "cost_out": cost_out,
              "value_usd": round(value, 2) if value is not None else None}
    if cost_unread:
        detail["cost_unread"] = True
    if via:
        detail["via"] = via
    return await deliver(
        client, text, mint, recips,
        event_id=f"transfer_out:{sig}:{wallet}:{mint}", kind="transfer_out",
        wallet=wallet, recheck=recheck,
        signals={"transfer_out": {"usd": trackprefs.position_size(
            value, cost_out), "sol": 0.0, "note": None, "share": share}},
        card_kind="transfer_out", since=since, until=until,
        record={"symbol": tok.get("symbol") or None, "tx_hash": sig,
                "qty": qty, "detail": detail})


# --------------------------------------------- a token ARRIVING (inbound) --
#
# The owner's Track list asks for "token mints ... airdrops" wherever the
# data exists, and the tracked wallets' own webhook (every transaction type)
# classifies both (`flows.read`). An inbound token has no trade behind it,
# so the only honest size is a value: the last STORED price, under 24h old,
# never a provider call -- a scam airdrop to every active wallet must cost
# nothing to ignore -- and always "not proceeds".

def inbound_price(mint: str) -> dict | None:
    """The newest STORED snapshot of `mint`, when it is no older than
    `wallet_ledger.PRICE_USABLE` (24h, the one rule for "usable"); else
    None -- unpriced, never $0. One indexed read; no provider is called."""
    try:
        from data import repo as _repo
        from services import wallet_ledger as _wl
        row = (_repo.latest_snapshots([("solana", mint)]) or {}).get(
            ("solana", mint))
    except Exception:                                        # noqa: BLE001
        return None
    if not row or not row.get("price_usd"):
        return None
    try:
        age = time.time() - int(row.get("ts") or 0)
    except (TypeError, ValueError):
        return None
    if not row.get("ts") or age > _wl.PRICE_USABLE:
        return None
    return row


def _inbound_why(kind: str, recipients) -> str:
    """The reason line of a received card. An airdrop is LIKELY (one
    transaction handing the token to several wallets is the only evidence
    the payload carries -- `flows.AIRDROP_RECIPIENTS`); a mint is what
    Helius typed the transaction as."""
    if kind == "mint":
        return kit.why("reason", "Minted to this wallet · not a trade")
    n = int(recipients or 0)
    return kit.why("reason", f"Likely an airdrop · {n} wallets in one tx"
                   if n > 1 else "Likely an airdrop · not a trade")


def received_card(wallet: str, tok: dict, qty: float, kind: str,
                  counterparty: str | None, *, price: dict | None,
                  recipients: int | None = None, sig: str | None = None,
                  at: int | None = None,
                  verdict: dict | None | bool = False) -> str:
    """🪂 AIRDROP / ✨ MINTED, CARD SYSTEM v3: a token arrived at a tracked
    wallet with no trade behind it. A standalone first card (it carries the
    room's Track button), never a reply.

    Line 1 is its value at `price` -- the stored snapshot `inbound_price`
    read -- "≈", and the Worth row says how old that price is and that it
    is not proceeds: nothing was sold, nothing realised. The sender is named
    only from evidence: its one nickname, else its short address linked.
    `at` is when it arrived (a late card says so in its meta). `verdict` is
    `stored_verdict(wallet)`, read here when left out."""
    mint = tok.get("mint") or ""
    sym = tok.get("symbol")
    v = stored_verdict(wallet) if verdict is False else verdict
    p = (price or {}).get("price_usd")
    value = float(p) * float(qty or 0) if p else None
    worth = None
    if value is not None:
        ts = (price or {}).get("ts")
        age = max(0.0, time.time() - int(ts)) if ts else None
        when = ("now" if age is not None and age < LATE_AFTER_S
                else f"on a {(kit.dur(age) or '').split(' ')[0]}-old price"
                if age is not None else "at the last stored price")
        worth = kit.row("Worth", f"≈{_r_money(value)}", "not proceeds",
                        qualifier=when)
    sender = None
    if counterparty:
        cnick = nickname(counterparty)
        sender = kit.row("From", kit.esc(kit.clip(cnick, 18)) if cnick
                         else kit.wallet_link("solana", counterparty))
    return kit.card(
        kit.head(kind, f"≈{_r_money(value)}" if value is not None else None,
                 chain="solana", mint=mint, symbol=sym),
        top=[_tracked_who(wallet, v, entry=False),
             _inbound_why(kind, recipients)],
        panel_html=kit.panel(kit.row("Got", kit.qty(qty, sym)), worth, sender),
        foot=[kit.ca(mint),
              kit.meta(chain="solana", tx=sig,
                       dashboard=dashboard_url(wallet=wallet),
                       bits=[_late_words(at, "received")])],
        budget=kit.ALERT, cap=ALERT_CAP, name="received_card")


async def deliver_received(client, *, kind: str, wallet: str, mint: str,
                           sig: str, qty: float, price: dict | None,
                           counterparty, recipients: int | None,
                           recips: list, recheck=None,
                           at: int | None = None) -> list:
    """ONE delivery of an airdrop / mint card (`app._received`), under
    `{kind}:{sig}:{wallet}:{mint}`. Sized by its stored-price value against
    each room's bar for the kind (`trackprefs.significant`): a room that
    did not tick it, or whose bar it misses, is SUPPRESSED with why. The
    caller has already established that some room fires, so `enrich.token`
    -- for the symbol only; the value is the stored price's -- is never
    called for an airdrop nobody will see.

    `usd` on the record stays None: a value is not a trade amount, and the
    Tracked Alerts page reads `detail.value_usd` for it ("≈$X value")."""
    tok = await enrich.token(client, mint)
    p = (price or {}).get("price_usd")
    value = float(p) * float(qty) if p else None
    text = received_card(wallet, {**(tok or {}), "mint": mint}, qty, kind,
                         counterparty, price=price, recipients=recipients,
                         sig=sig, at=at)
    detail = {"value_usd": round(value, 2) if value is not None else None,
              "price_ts": (price or {}).get("ts"),
              "basis": "stored price, not proceeds",
              "counterparty": counterparty, "recipients": recipients}
    return await deliver(
        client, text, mint, recips,
        event_id=f"{kind}:{sig}:{wallet}:{mint}", kind=kind, wallet=wallet,
        recheck=recheck,
        signals={kind: {"usd": value, "sol": 0.0, "note": None}},
        card_kind=kind,
        record={"symbol": (tok or {}).get("symbol") or None, "tx_hash": sig,
                "qty": qty, "usd": None, "detail": detail})


#: The alert kinds that are about SEVERAL tracked wallets at once
#: (`services/confluence`). `deliver` adds no room to their meta line: the
#: members are named on their own rows.
CROWD_KINDS = ("confluence", "distribution")

#: Members a crowd card lists, each with its full address in <code> (a
#: DIGEST holds `cardkit.ENTRIES`); the rest are counted.
CROWD_ROWS = kit.ENTRIES


def _crowd_who(a: str, names: dict | None) -> str:
    """A member's name linked to its wallet page: the caller's names first
    (canonical plus the delivering room's own list names -- a DM nickname
    must never print in a group), then the ONE nickname store's in-process
    map, else the short address -- never a query here."""
    name = (names or {}).get(a) or nickname(a)
    return kit.wallet_link("solana", a, kit.clip(name, 16) if name else None)


def _crowd_linked(conf: dict) -> str | None:
    """The 🔗 line when members are linked by funding: how many, in the
    stored evidence's words ("share a funder" is a stored fact, "one
    person" would be an accusation the evidence cannot carry), and that a
    linked group counts once. The evidence's limit rides in the meta line
    (`LINKED_LIMIT`)."""
    groups = conf.get("linked_groups") or []
    if not groups:
        return None
    k = int(conf.get("linked_wallets") or 0)
    ev = (groups[0].get("evidence") if len(groups) == 1
          else f"in {len(groups)} linked groups") or "are linked"
    text = kit.clip(f"{k} {ev}", kit.LINE_MAX - 6 - len("counted once"))
    return kit.why("linked", f"{kit.esc(text)} · counted once")


#: The limit of a funding link's evidence (`operators.NOTE`: "Probably one
#: operator ... Not proof of common ownership"), printed with the link every
#: time -- in the meta line, which may wrap, so the 🔗 line stays one line.
LINKED_LIMIT = "links are not proof of common ownership"


def _crowd_bag(m: dict) -> str | None:
    """A buyer's bag tail: "first buy on record" (every buy RayTrack has of
    the token is in this window -- never "new position", a bag opened before
    tracking has no recorded buy) or how much its RECORDED bag grew; None
    when neither is known."""
    if m.get("first_on_record"):
        return "first buy on record"
    g = m.get("growth")
    if g is None:
        return None
    return (f"bag +{kit.share(100 * g)}" if g < 10
            else f"bag {kit.mult(1 + g)}")


def _crowd_why(conf: dict, verdicts: dict | None) -> str | None:
    """The 💡 line: why this crowd matters, from facts the payload holds --
    how many members' STORED verdicts rate them consistent or better, and
    what their moves did to their recorded bags (buys: first buys on record
    and bags grown; sells: how many cut at least the follow-up engine's
    material share of a known bag). Each clause only when it is a positive
    count: an unassessed wallet is not a bad one and an unknown bag is not a
    small one, so "0 of 3" is never printed. None when nothing is known.

    Clauses go in in importance order and each only while the line still
    fits (a top line is one phone line): a clause that does not fit is left
    out whole, never cut -- the members' rows carry the same facts."""
    members = list(conf.get("wallets") or [])
    n = len(members)
    if not n:
        return None
    sell = conf.get("side") == "sell"
    good = sum(1 for m in members
               if _render._verdict_good((verdicts or {}).get(m["wallet"])))
    rated = f"{good} of {n} consistent or better" if good else None
    parts: list = []
    if sell:
        # Every counted seller with a KNOWN share cut at least the bar
        # (`confluence.light` left the others out), so this is a count of
        # facts, never of guesses; an unknown share is not counted here.
        known = sum(1 for m in members if m.get("share") is not None)
        bar = conf.get("sold_pct")
        if known and bar:
            parts.append(f"{known} of {n} sold {bar:g}%+ of their bag")
        parts.append(rated)
    else:
        parts.append(rated)
        first = sum(1 for m in members if m.get("first_on_record"))
        if first:
            parts.append(f"{first} first buy{'' if first == 1 else 's'} "
                         "on record")
        grew = [m["growth"] for m in members
                if m.get("growth") is not None and m["growth"] >= 0.1]
        if grew:
            parts.append(f"{len(grew)} bag{'' if len(grew) == 1 else 's'} "
                         f"up {kit.share(100 * min(grew))}+")
    text = ""
    for p in parts:
        if not p:
            continue
        nxt = f"{text} · {p}" if text else p
        if kit.width(kit.esc(nxt)) <= kit.LINE_MAX - 3:
            text = nxt
    if not text:
        return None
    return kit.why("reason", kit.esc(text))


def confluence_card(conf: dict, tok: dict, names: dict | None = None,
                    verdicts: dict | None = None) -> str:
    """🔥 CONFLUENCE (buys) or 🔻 DISTRIBUTION (sells), CARD SYSTEM v3 (a
    DIGEST): several tracked wallets moving one token inside a window, as
    ONE card (owner sections 44/45, `services/confluence`).

    Line 1 the side, the combined USD and the token; then how many tracked
    wallets inside the window the trades actually span (never the
    configured window passed off as it), how many are independent when
    funding links some, and the MC; the 🔗 line when they are linked (each
    linked group counts once). Then ONE quote listing the members --
    `cardkit.ENTRIES` of them, the rest counted -- each its name linked,
    its USD ("at least" when some of its trades were unpriced), a
    distribution member the share of its recorded bag sold (a QUANTITY
    ratio), "linked", the quality its stored verdict earns ("not assessed"
    with none, never "unproven"), its trade count when more than one, and
    its FULL address alone in <code> so it copies whole. An unpriced wallet
    is listed as "unpriced, not counted", never as $0 and never as
    evidence. DYOR rides in the meta line here, so the home group's copy
    (`services/wallet_alpha_alerts`) carries it too; `deliver` adds no room.

    `names` {address: label} are the canonical nicknames plus the
    delivering room's own list names, chosen by the caller: a DM nickname
    must never print in a group. `verdicts` is ONE
    `data.wallet_verdicts.for_alert` read.
    """
    sell = conf.get("side") == "sell"
    mint = tok.get("mint") or conf.get("token") or ""
    members = list(conf.get("wallets") or [])
    unpriced = list(conf.get("unpriced") or [])
    n, ind = len(members), int(conf.get("independent") or 0)
    noun = "sell" if sell else "buy"
    combined = conf.get("combined_usd")
    # A member with some trades unpriced makes the total a floor: said as
    # "AT LEAST", never passed off as the whole. Four independent wallets
    # and up is the STRONG headline (owner section 68; it was a doubled
    # icon, and line 1 carries one). Line 1 never wraps (a long ticker):
    # the strength goes first, then the figure moves to the summary line.
    floor = any(m.get("unpriced") for m in members)
    ck = "distribution" if sell else "confluence"
    total = (("at least " if floor else "") + _r_money(combined)
             if combined else None)
    big = (("AT LEAST " if floor else "") + _r_money(combined)
           if combined else None)
    strong = int(conf.get("tier") or ind) >= 4
    # `enrich.token` defaulted the symbol to the mint's first six characters
    # when nothing named the token (it writes "" now; a cached read can still
    # carry the old placeholder), and line 1 printed that as a ticker
    # ("$BoCCa7"). No symbol is the short CA linked to its chart (the ONE
    # `_token_slot`), never a made-up ticker and never "$?".
    sym = tok.get("symbol")
    sym = None if (not sym or sym == mint[:6]) else sym
    slot = {"mint": mint, "symbol": sym} if sym else {
        "slot_html": _render._token_slot("solana", mint, None)}
    for tag, fig in ((("STRONG " if strong else "") + kit.TAGS[ck], big),
                     (kit.TAGS[ck], big), (kit.TAGS[ck], None)):
        head = kit.head(ck, fig, tag=tag, chain="solana", **slot)
        if kit.width(head) <= kit.HEAD_MAX:
            break
    trades = int(conf.get("trades") or 0)
    span = max(60, -(-int(conf.get("span_s") or 0) // 60) * 60)
    sub = _render._with_tails(
        kit.esc(f"{n} tracked wallets {'sold' if sell else 'bought'} "
                f"in {kit.dur(span)}"),
        None if fig else total, f"{ind} independent" if ind < n else None,
        f"{trades} {noun}s" if trades > n else None,
        f"MC {_r_money(tok['mcap'])}" if tok.get("mcap") else None)
    entries: list = []
    for i, m in enumerate(members[:CROWD_ROWS], 1):
        a, usd = m["wallet"], m.get("usd")
        val = kit.usd(usd, floor=bool(m.get("unpriced") and usd))
        tails = []
        if sell:
            sh = m.get("share")
            tails.append(f"{kit.share(100 * sh)} of its bag" if sh is not None
                         else "<i>share of bag unknown</i>")
        # It reversed part of its move inside the window: the row is what it
        # bought (or sold), the combined size only what it kept -- said
        # first, so the two figures never look like they disagree.
        back = m.get("moved_back")
        if back:
            tails.append(f"{'bought' if sell else 'sold'} back "
                         f"{kit.share(100 * back)}")
        if m.get("linked"):
            tails.append("linked")
        q = _quality((verdicts or {}).get(a))
        tails.append(kit.esc(q) if q else "<i>not assessed</i>")
        # The trade count first (a DCA aggregated is the owner's ask), then
        # what the buy did to its recorded bag: a tail that does not fit is
        # dropped, never wrapped, and the 💡 line counts it for the crowd.
        if int(m.get("n") or 0) > 1:
            tails.append(f"{m['n']} {noun}s")
        if not sell:
            tails.append(_crowd_bag(m))
        entries += [_render._with_tails(
            f"{i}. {_crowd_who(a, names)} <b>{val}</b>", *tails),
            f"<code>{kit.esc(a)}</code>"]
    shown = min(n, CROWD_ROWS)
    # An unpriced wallet is listed while there is room: its size is
    # unknown, not small, so it is never $0 and never counted.
    listed = unpriced[:max(0, CROWD_ROWS - shown)]
    for j, m in enumerate(listed, shown + 1):
        a = m["wallet"]
        entries += [_render._with_tails(f"{j}. {_crowd_who(a, names)}",
                                        "<i>unpriced, not counted</i>"),
                    f"<code>{kit.esc(a)}</code>"]
    rest, rest_u = n - shown, len(unpriced) - len(listed)
    more = (kit.more(rest + rest_u) if rest
            else f"<i>and {rest_u} more unpriced, not counted</i>"
            if rest_u else None)
    # One WHY line at most: the link (it changes what the count means) wins;
    # without one, why the crowd matters, from the facts the payload holds.
    return kit.card(
        head, top=[sub, _crowd_linked(conf) or _crowd_why(conf, verdicts)],
        panel_html=kit.panel(*entries, more),
        foot=[kit.ca(mint),
              kit.meta(chain="solana", dashboard=dashboard_url(token=mint),
                       bits=[LINKED_LIMIT if conf.get("linked_groups")
                             else None], dyor=True)],
        budget=kit.DIGEST, cap=ALERT_CAP, name="confluence_card")


def followup_card(f: dict, tok: dict, sol_px: float,
                  verdict: dict | None | bool = False) -> str:
    """⏱ The tracked follow-up, CARD SYSTEM v3: posted as a reply to the
    original alert an hour later (`app.followup_worker`). Line 1 the
    horizon and the move since the alert ("1h · ▲ 23%", "RUGGED" from
    ▼ 50%); the WHO line when the alert was about one wallet; ONE quote --
    the MC then and now, what following that buy made on the SOL it spent
    -- and the CA; DYOR rides in the meta line (this card does not go
    through `deliver`), replacing the TESTING_NOTICE the worker appended.

    Two different gaps, and only one of them means "no price": a token can
    be priced now and simply have had no price recorded when it was
    alerted on ("Basis no price was recorded at the alert"), or the price
    could not be read now at all -- the lookup failed, not the token.
    Without a SOL price the dollar figure is unknown and says so, never
    "$0". `verdict` is `stored_verdict(wallet)`, read here when left out:
    the WHO line's quality word.

    "Followed" is sized from the buy's DOLLAR size (`usd_spent`, stored by
    `app._followup_sizes`), else from a purely SOL-paid leg's SOL; a buy
    nobody could size says "buy size unpriced" -- never the fee a USDC buy
    left on its native side. A confluence follow-up (no one wallet) says
    what it follows and has no Followed row: no single buy was followed."""
    import flows
    mint = tok.get("mint") or f.get("mint") or ""
    wallet = f.get("wallet")
    p0, p1 = f.get("price0") or 0, tok.get("price_usd") or 0
    try:
        age = max(0.0, time.time() - float(f.get("created_ts") or 0))
    except (TypeError, ValueError):
        age = 0.0
    # One unit on line 1 ("1h", not "1h 2m"): the worker runs on a clock,
    # and Telegram stamps the message with the exact time anyway.
    hz = (kit.dur(age) or "0s").split(" ")[0]
    pct = (p1 / p0 - 1) * 100 if (p0 and p1) else None
    if pct is None:
        tag = f"{hz} LATER"
    else:
        tag = f"{hz} · {'RUGGED ' if pct <= -50 else ''}{kit.move(pct)}"
    mcap, mcap0 = tok.get("mcap") or None, f.get("mcap0") or None
    # The cap NOW on the ALERT's supply (mcap0 x the price ratio), so the MC
    # pair agrees with line 1 by construction. The two readings can come
    # from different sources (Helius price x supply, Jupiter's mcap,
    # DexScreener's marketCap or FDV), and "MC $134k · was $109k" beside
    # "▲ 23%" was two supplies on one row. Derived, so it says ≈; the
    # "was" figure stays the parent card's. The fresh reading's own cap
    # stands alone ("now") only when the alert recorded no price or cap.
    if p0 and p1 and mcap0:
        mc = kit.row("MC", kit.usd(mcap0 * p1 / p0, approx=True),
                     f"was {_r_money(mcap0)} at the alert")
    elif mcap and not (p0 and mcap0):
        mc = kit.row("MC", _r_money(mcap), qualifier="now")
    else:
        mc = None
    if not p1:
        token = kit.row("Token", missing="price could not be read just now")
    elif not p0:
        token = kit.row("Basis", missing="no price was recorded at the alert")
    elif mc is None:
        token = kit.row("Token", kit.esc(_r_price(p1)),
                        f"was {kit.esc(_r_price(p0))}")
    else:
        token = None
    followed = None
    confluence = f.get("kind") == "confluence"
    try:
        usd_spent = float(f["usd_spent"]) if f.get("usd_spent") else None
    except (TypeError, ValueError):
        usd_spent = None
    spent = float(f.get("sol_spent") or 0)
    if spent < flows.MIN_TRADE_SOL:
        # A row from before `usd_spent` stored a USDC buy's native side --
        # the fee and ATA rent -- as its SOL. Under the trade floor it is
        # not a payment, and it is never the size of the buy.
        spent = 0.0
    if pct is not None and not confluence:
        if usd_spent:
            followed = kit.row("Followed",
                               kit.usd_signed(usd_spent * pct / 100) or "flat",
                               f"on {kit.usd(usd_spent)}")
        elif spent:
            pnl = spent * pct / 100
            on = f"on {spent:.3g} SOL"
            if sol_px:
                followed = kit.row("Followed",
                                   kit.usd_signed(pnl * sol_px) or "flat", on)
            else:
                followed = kit.row(
                    "Followed",
                    f"{'+' if pnl >= 0 else '−'}{abs(pnl):.3g} SOL",
                    on, "<i>USD unpriced</i>")
        elif wallet:
            followed = kit.row("Followed", missing="buy size unpriced")
    v = (stored_verdict(wallet) if verdict is False else verdict) \
        if wallet else None
    return kit.card(
        kit.head("followup_tracked", tag=tag, chain="solana", mint=mint,
                 symbol=tok.get("symbol") or f.get("symbol")),
        # A confluence follow-up replies to the confluence card: say so,
        # or the card is a head and a cap with nothing saying what it
        # follows.
        top=[_tracked_who(wallet, v, entry=False) if wallet
             else kit.sub("after the tracked confluence") if confluence
             else None],
        panel_html=kit.panel(mc, token, followed),
        foot=[kit.ca(mint),
              kit.meta(chain="solana", dyor=True,
                       dashboard=(dashboard_url(wallet=wallet) if wallet
                                  else dashboard_url(token=mint)))],
        budget=kit.ALERT, cap=ALERT_CAP, name="followup_card")


def followup_buttons(f: dict) -> dict:
    """A follow-up's keyboard (CARD SYSTEM v3, section 3.9): the copy row
    only -- the wallet when the alert was about one, and the CA. Never a
    tracking control: the follow-up exists because the room tracks it."""
    return kit.keyboard(kit.copy_buttons(f.get("wallet"), f.get("mint")))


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

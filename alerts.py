"""Telegram message formatting and delivery.

Formatting rules learned from live use:
  * Full addresses only. Telegram copies whatever is inside <code>, so a
    shortened address there copies the ellipsis, not the wallet.
  * Plain language over jargon -- "123 trades", not "123 closed".
  * Each address sits alone on its line so tapping it copies cleanly.
  * Say where a number comes from. Holdings are read from chain; cost basis
    is only what this bot has watched, and is labelled as such.
"""
import math, sys, time, httpx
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
    (`cardkit.track_button`). The chart is a text link on the card (the
    ticker; on a trade card the 💊 links line too), never a button that
    repeats it.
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


async def deliver(client: httpx.AsyncClient, text: str, mint: str,
                  recipients: list[dict], *, event_id: str, kind: str,
                  wallet: str | None = None, leg: dict | None = None,
                  cluster_n: int = 0, cluster_usd: float | None = None,
                  recheck=None, signals: dict | None = None,
                  card_kind=None, members: list[str] | None = None,
                  record: dict | None = None,
                  chain: str = "solana",
                  since: int | None = None,
                  until: int | None = None,
                  preview: str | None = None) -> list[tuple[int, int]]:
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
    landed_kind = None              # the card kind of the first room it reached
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
        # ONE body in every room. A crowd card (v3) gets DYOR in its meta
        # line (`cardkit.for_room`) -- and keeps its tracking button: it is
        # a first card, never a reply (a distribution's kind is "sell"). A
        # single wallet's trade card (`cardkit.trade_card`, owner
        # 2026-10-14) gets NOTHING added: "group list as … · DYOR" was the
        # clutter that buried "5h 53m late", the one meta fact it keeps.
        text = (kit.for_room(body, dyor=True)
                if members or kind in CROWD_KINDS else body)
        payload = {"chat_id": to, "text": text,
                   "parse_mode": "HTML", "disable_web_page_preview": True,
                   "reply_markup": alert_buttons(
                       to, mint, None if members else wallet,
                       track=bool(members) or ck_kind_tracks(ck))}
        if preview:
            # A $10k+ buy's chart as the message's LARGE preview, above the
            # card (`app._big_chart`; owner, 2026-10-28).
            payload.pop("disable_web_page_preview")
            payload["link_preview_options"] = {
                "url": preview, "prefer_large_media": True,
                "show_above_text": True}
        if reply_to:
            payload.update(reply_to_message_id=int(reply_to),
                           allow_sending_without_reply=True)
        try:
            resp = await client.post(API.format(TELEGRAM_TOKEN), timeout=20,
                                     json=payload)
            if resp.status_code != 200 and preview:
                # A refused picture must never cost the card: the same card
                # again, without it.
                payload.pop("link_preview_options", None)
                payload["disable_web_page_preview"] = True
                resp = await client.post(API.format(TELEGRAM_TOKEN),
                                         timeout=20, json=payload)
            if resp.status_code == 200:
                db.notify_sent(nid)
                mid = (resp.json().get("result") or {}).get("message_id")
                landed.append((to, mid))
                landed_kind = landed_kind or ck
                settle("SENT", message_id=mid, reply_to=reply_to)
            else:
                why = f"telegram {resp.status_code}: {resp.text[:120]}"
                db.notify_suppressed(nid, why)
                settle("FAILED", why=why)
        except Exception as e:
            db.notify_suppressed(nid, f"{type(e).__name__}")
            settle("FAILED", why=type(e).__name__)
    # The dashboard's live feed: ONE event for the card however many rooms
    # it reached, from what it already knew (`rec`) -- no read, no await. A
    # crowd card is published by `app._confluence`, which holds the token
    # and every member.
    if landed and wallet and not members:
        _pulse_card(chain, mint, wallet, landed_kind or kind, event_id, rec)
    return landed


def _pulse_card(chain: str, mint: str, wallet: str, card_kind: str,
                event_id: str, rec: dict) -> None:
    """`services.pulse.tracked_card`, wrapped: the Pulse is a window onto
    the bot and can never cost a card (an O(1) append; never raises)."""
    try:
        from services import pulse
        pulse.tracked_card(chain, mint, wallet, card_kind, event_id, rec)
    except Exception:                                        # noqa: BLE001
        pass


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


def _now_cap(tok: dict) -> float | None:
    """Today's cap on the SAME supply `_mc_at` puts a trade's cap on: the
    reading's price x the supply on record (else the one that reading
    implies, which is its own cap). Never the reading's `mcap` beside a
    fill's cap: `enrich.token` takes Helius' supply and an index's cap, and
    Jupiter / DexScreener count a CIRCULATING supply -- owner, 2026-10-20
    ("not accuracy in market cap bought, sold"): a token that had not moved
    read "📊 MC $1.8M · now $720k". The follow-up's MC row was fixed for
    the same two supplies (`followup_card`)."""
    return _mc_at(tok.get("price_usd"), tok) or tok.get("mcap") or None


def _fill_price(usd, qty) -> float | None:
    """A trade's OWN price per token, or None when it was unpriced -- the
    current price would print today's cap as the fill's."""
    try:
        return (float(usd) / float(qty)) if (usd and qty) else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def followup_basis(tok: dict, usd, qty, at=None) -> tuple:
    """(price0, mcap0, read0) a follow-up of a tracked BUY is stored with.

    ONE rule with the card it replies to first: on a LIVE card that refused
    the reading (`_reading_refused`, `at` the trade's chain time -- the
    `.479` rule) the card printed the FILL's cap alone, so the fill is the
    base and the reading only rides beside it as read0. Second review of
    the 2026-10-20 accuracy branch: a fill at a $10.0k cap under a reading
    at $25k printed "📊 MC $10.0k" while the follow-up counted from the
    reading and replied "was $25.0k at the alert" -- a figure on no card.
    A fill that is not a credible base then is no base: never the refused
    reading in its place. Everywhere else:

    price0 / mcap0: what the move counts from -- the buy card's own entry
    (the fill and its cap on the token's supply) by THE rule the "Nx since
    buy" replies use, `tracked_outcomes.credible_base` (a reading more than
    BASE_DISAGREE above the fill is counted from instead; a base whose cap
    is under MIN_CREDIBLE_CAP_USD or cannot hold its own buy,
    `cardkit.cap_fits`, is no base). With no credible fill -- a buy nobody
    priced, a confluence (no one fill), a fill that is fiction -- the
    reading alone, and only while ITS cap passes the same test
    (`tracked_outcomes.credible_cap`): a reading of "$3.5k MC" under a
    $5.0k buy is no base either ($Dacity, "▲ 3,919x"). Both on ONE supply
    (`_mc_at` / `_now_cap`), the one `confluence_card` and `buy_card`
    print.

    read0: the market READING at the alert, stored beside the base so the
    follow-up can tell whether the source it re-reads an hour later
    described this fill at all (`followup_card`). Reported (review of the
    2026-10-20 accuracy branch): on a `.479` buy (fill more than
    MARKET_DISAGREE x above the reading -- another pool or a stale read)
    the base was the fill while the worker re-read the price through the
    same `enrich.token` that read the other pool, so the follow-up compared
    a fill with that pool's reading: a token that had not moved read
    "RUGGED ▼ 63%"."""
    from services import tracked_outcomes as _to
    market = tok.get("price_usd") or None
    fill = _fill_price(usd, qty)
    if _reading_refused(tok, fill, at):
        cap = _mc_at(fill, tok)
        if _to.credible_cap(cap, usd):
            return fill, cap, market
        return None, None, market
    base, _off = _to.credible_base(fill, market, _mc_at(fill, tok), usd)
    if base:
        return base, _mc_at(base, tok), market
    if market and _to.credible_cap(_now_cap(tok), usd):
        return market, _now_cap(tok), market
    return None, None, market


def read_verdict(wallet: str, chain: str = "solana") -> tuple:
    """(the wallet's STORED verdict row or None, whether the store ANSWERED).

    One primary-key read of `wallet_verdicts` (`data.wallet_verdicts
    .for_alert`), which the wallet-alpha clock wrote off this path. Never
    `wallet_quality.assess` and never a ledger replay here: building a
    verdict walks every trade the wallet has, and this runs before a send.

    The second half is for the size-tiered card (owner, 2026-10-21): "No
    record in RayTrack yet" is a FINDING, and a store that did not answer
    is not one -- `for_alert` is `@safe({})`, so its failure looked exactly
    like no row. The undecorated read is asked here, inside this guard."""
    try:
        from data import store as _ds, wallet_verdicts as _wv
        if not _ds.ready():
            return None, False
        read = getattr(_wv.for_alert, "__wrapped__", _wv.for_alert)
        return (read(chain, [wallet]) or {}).get(wallet) or None, True
    except Exception:                                        # noqa: BLE001
        return None, False


def stored_verdict(wallet: str, chain: str = "solana") -> dict | None:
    """The wallet's STORED quality verdict, for the event headline (§46)
    (`read_verdict`'s row). None when there is no row or the store cannot
    be read -- and the card then reads exactly as it did before verdicts
    existed."""
    return read_verdict(wallet, chain)[0]


# ------------------------------------------------------- CARD SYSTEM v3 --
#
# Owner, 2026-10-10, about every alert card: "all these alert cards aren't
# looking good, unorganised, poor texting and formatting ... design it like
# a pro". The follow-up and the crowd cards are `cardkit.card` (the event,
# the WHO line, ONE quote of numbers, the CA, the italic meta line); the
# grammar is docs/CARD_SYSTEM_V3.md. A tracked wallet's OWN trade is the
# owner's later call (2026-10-14, below): `cardkit.trade_card`.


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


#: A card this much older than its event says how late it is (`_late_line`),
#: so a caught-up card is never read as live.
LATE_AFTER_S = 10 * 60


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


# ------------------------------------------------- TRACKED TRADE CARDS --
#
# Owner, 2026-10-14, a tracked SELL card beside another bot's BUY card:
# "this alerting is bad, and I cant' understand when I look at it. Fix it,
# take reference from second image". The v3 sell read
#
#     ✂️ TRIM −$21 · $Jandi             <- a $21 trade? it was a 99% sale
#     Wallet · HBLvNQ…rRJm · poor record
#     ⛔ Do not follow · poor            <- the verdict, said twice
#     ▌Sold 99% for $288 · 0.9x on $309 cost   <- ratios, no sentence
#     … · sold 5h 53m ago · group list as … · DYOR   <- the lateness, buried
#
# Every tracked single-wallet trade is now `cardkit.trade_card`: the event
# in words (BUY, BUY MORE, SELL 99%, SOLD ALL, MOVED OUT 40%), ONE quality
# word, a plain sentence of what happened ("… swapped 2.96 SOL ($318) for
# 23.3M $X @ $0.0000136"), the position / money / market in a line each,
# the links, the CA, and "⏱ 5h 53m late" only when it is. The honesty
# rules are the same ones the v3 card kept: unpriced is never $0, unknown
# realised is said as unknown and why, a failed balance read is never
# SOLD ALL, "held" runs to the event.


def _trade_quality(v: dict | None) -> str | None:
    """The ONE quality word on a trade card's 👤 line, the most decisive
    stored finding first: "poor record" (the POOR concern), "do not follow"
    (a DO NOT FOLLOW found on the record or the address -- once, as a word,
    never a second ⛔ line), else the stored rung ("inconsistent",
    "proven"). None with no verdict: nothing assessed is no word at all."""
    v = v or {}
    if "POOR" in (v.get("concerns") or []) and not _render._verdict_good(v):
        return "poor record"
    if _render._follow_finding(v):
        return "do not follow"
    q = v.get("trader_quality")
    return str(q).replace("_", " ").lower() if q else None


def _trade_who(wallet: str, v: dict | None) -> str | None:
    return kit.trade_who(chain="solana", wallet=wallet, name=nickname(wallet),
                         quality=_trade_quality(v))


def _trade_name(wallet: str) -> str:
    """The sentence's subject, PLAIN text: the wallet's one nickname
    (clipped), else its short address. The 👤 line links it."""
    name = nickname(wallet)
    return kit.esc(kit.clip(name, 18)) if name else kit.short(wallet)


def _money_words(sol, stable, stable_sym, usd, floor: bool = False) -> str:
    """What a trade paid or fetched, as the wallet ENDED UP (`flows`: net,
    fee in, a wrap never counted twice): "2.96 SOL ($318)", "1.4k USDC",
    "2.96 SOL + 1.4k USDC ($1.7k)", "$288" when only the dollars are known
    (a stored trade, the catch-up), "an unpriced amount" when nobody could
    price it -- never "$0". A SOL side under the trade floor is the fee,
    never the payment; a SOL side with no SOL price read is said in SOL.
    Beside stables the fee floor is `flows.FEE_CEILING_SOL` -- the rule
    `flows.value_leg` values the leg by, so a USDC buy's rent and priority
    fee are never "0.0032 SOL + 14k USDC" on a card that values it at its
    stables (the second review of the 2026-10-20 accuracy branch)."""
    import flows
    sol, stable = float(sol or 0.0), float(stable or 0.0)
    stable_paid = stable >= flows.MIN_TRADE_USD
    sol_paid = sol >= (flows.FEE_CEILING_SOL if stable_paid
                       else flows.MIN_TRADE_SOL)
    parts = []
    if sol_paid:
        parts.append(f"{kit.amount(sol)} SOL")
    if stable_paid:
        parts.append(f"{kit.amount(stable)} {kit.esc(stable_sym)}" if stable_sym
                     else f"{_r_money(stable)} in stables")
    if not parts:
        return _r_money(usd) if usd else "an unpriced amount"
    words = " + ".join(parts)
    # Stables alone ARE dollars: no bracket repeating them. A SOL side with
    # no SOL price read is the quantity alone, said to be unpriced -- and
    # beside stables that were priced, their dollars are a FLOOR
    # (`flows.usd_floor`): "at least $600", never "$600" as the buy. A SOL
    # side is a payment by the accuracy lane's pair (`sol_paid`).
    if sol_paid:
        words += (f" (at least {_r_money(usd)})" if usd and floor
                  else f" ({_r_money(usd)})" if usd else " (USD unpriced)")
    return words


def _price_words(price) -> str | None:
    """"@ $0.0000136": the trade's OWN price per token, or None -- today's
    price is never passed off as the fill."""
    try:
        p = float(price or 0.0)
    except (TypeError, ValueError):
        return None
    if p < 1e-12:
        return None
    if p >= 0.01:
        return f"@ {kit.esc(_r_price(p))}"
    # Three significant figures, never scientific: "$0.0000136", where the
    # price card's ten decimals printed "$0.000013642".
    places = -math.floor(math.log10(p)) + 2
    return "@ $" + f"{p:.{places}f}".rstrip("0").rstrip(".")


def _sentence(*words, optional: str | None = None) -> str:
    """One plain sentence from its parts; the `optional` last part (a buy's
    price) only while the line stays inside `cardkit.TRADE_LINE_MAX` --
    Telegram wraps a long sentence, but the price is the part to lose."""
    out = " ".join(w for w in words if w)
    if optional and kit.width(f"{out} {optional}") <= kit.TRADE_LINE_MAX:
        out = f"{out} {optional}"
    return out


def _supply_share(held: float, tok: dict) -> str | None:
    """"1.01% of supply"; under 0.005% "&lt;0.01% of supply", never "0.00%"
    beside a held bag."""
    try:
        supply = float(tok.get("supply") or 0.0)
    except (TypeError, ValueError):
        return None
    if not (held > 0 and supply > 0):
        return None
    pct = 100 * held / supply
    return ("&lt;0.01% of supply" if pct < 0.005 else f"{pct:.2f}% of supply")


def _held_before(held: float, qty: float, ch: dict) -> float | None:
    """What the wallet held just BEFORE this buy, or None for a new
    position. The chain balance read after it decides when it was read
    (before = after - this buy; under `NEW_POSITION_DUST` of the buy is
    none -- the rule `trackprefs.signals` names a new position by); with
    the balance unread, RayTrack's own ledger bag (an "add"). Unknown
    history is never announced as a held bag: no read and no open ledger
    bag is a BUY."""
    dust = float(qty or 0.0) * trackprefs.NEW_POSITION_DUST
    if held > 0 and qty:
        b = held - float(qty)
        if b > dust:
            return b
        if b >= -dust:
            return None                  # the chain read: none before it
        # A balance under the buy itself contradicts the read; the ledger
        # decides then, as it does when the balance was not read at all.
    if ch.get("kind") == "add" and ch.get("held_before"):
        return float(ch["held_before"])
    return None


def _upnl_words(ch: dict, tok: dict, held: float = 0.0) -> str | None:
    """"uPnL −$2" on the LEDGER's bag after the buy -- its quantity at
    today's price minus its cost -- only when that bag was priced whole
    (`priced_share_after`) and a price is known. A bag with an unpriced
    part has no cost for that part: value over a partial cost is not a
    profit, and no uPnL is said at all.

    `held` is the chain's balance after the buy (0.0 unread): the ✊ line
    it sits on says what the wallet HOLDS. A balance the ledger's bag does
    not account for (past `wallet_ledger.QTY_TOLERANCE`, the holdings
    page's rule) is a holding with a part of no cost on record -- tokens
    from before tracking, or a bag the ledger missed leaving -- and a uPnL
    of the ledger's part beside it reads as the whole's (review of the
    owner's 2026-10-20 report: "Holds 5.4M · was 5M before · uPnL +$375",
    the +$375 being 417k of it)."""
    a_qty, cost = ch.get("held_after"), ch.get("cost_after")
    ps, p = ch.get("priced_share_after"), tok.get("price_usd")
    try:
        if not (a_qty and cost and p) or ps is None or float(ps) < 0.999:
            return None
        if held and held > 0 and not _ledger_is_chain(held, a_qty):
            return None
        v = float(a_qty) * float(p) - float(cost)
    except (TypeError, ValueError):
        return None
    return "uPnL flat" if abs(v) < 0.5 else f"uPnL {kit.signed(v)}"


def _ledger_is_chain(chain_qty, ledger_qty) -> bool:
    """Does the ledger's bag account for what the chain holds -- within
    `wallet_ledger.QTY_TOLERANCE`, the holdings page's rule? Past it the
    holding has a part with no cost on record (tokens from before
    tracking, a bag the ledger missed leaving), and a cost or a uPnL from
    the ledger's bag is not the holding's. ONE rule for the buy card's uPnL
    and the transfer card's cost."""
    from services.wallet_ledger import QTY_TOLERANCE
    chain, led = float(chain_qty or 0.0), float(ledger_qty or 0.0)
    return abs(chain - led) <= QTY_TOLERANCE * max(chain, led)


def _holding_bigger(held_after, qty, ledger_before) -> bool:
    """Did the chain hold MORE just before a sale or a move than the
    ledger's bag (`_ledger_is_chain`)? `held_after` is the balance read
    AFTER the event (None unread): the live paths read it at the event's
    slot, and the catch-up only when no later row of the pair is on record
    (`bag_around(...)["last"]`) -- a recorded buy after the move leaves it
    unread, so it can never pass for tokens from before tracking. Then the
    part that left came out of a holding with a part of no cost on record,
    and the ledger's cost of its own bag is not that part's: ONE rule for
    the transfer card's cost and the sell card's realised (second review of
    the 2026-10-20 accuracy branch: the transfer said "Cost partly not on
    record" while a sale out of the same holding said "1.8x on $1.1k
    cost"). LIMITATION: a transfer IN or a buy the ledger never recorded,
    landing between the event and a catch-up's read, looks the same -- as
    it does to the share that read gives."""
    try:
        if held_after is None or not ledger_before:
            return False
        before = float(held_after) + float(qty or 0.0)
        return before > float(ledger_before) and not _ledger_is_chain(
            before, ledger_before)
    except (TypeError, ValueError):
        return False


def _late_words(at, verb: str) -> str | None:
    """"received 2h ago" for a v3 card built LATE_AFTER_S or more after the
    event (`at`, chain time) -- a meta-line bit; None for a live card. Kept
    for the airdrop / mint card (`received_card`, still v3) when the trade
    cards moved to `_late_line`: the merge dropped it and that card raised
    NameError, so no airdrop or mint card could be sent."""
    if not at:
        return None
    try:
        age = time.time() - int(at)
    except (TypeError, ValueError):
        return None
    return f"{verb} {kit.dur(age)} ago" if age >= LATE_AFTER_S else None


def _late_line(at) -> str | None:
    """`<i>⏱ 5h 53m late</i>` for a card built LATE_AFTER_S or more after
    its event (`at`, chain time); None for a live card."""
    if not at:
        return None
    try:
        age = time.time() - int(at)
    except (TypeError, ValueError):
        return None
    return kit.late_line(age) if age >= LATE_AFTER_S else None


MARKET_DISAGREE = 2.0


def _disagrees(fill, market) -> bool:
    """True when a market price is more than MARKET_DISAGREE x away from a
    fill made seconds ago, either way (`buy_card`)."""
    try:
        if not market or not fill:
            return False          # no reading is not a disagreement
        r = float(market) / float(fill)
    except (TypeError, ValueError, ZeroDivisionError):
        return False
    return r > MARKET_DISAGREE or r < 1 / MARKET_DISAGREE


def _reading_refused(tok: dict, price, at) -> bool:
    """Does a LIVE trade card refuse this reading beside its own fill?
    The predicate `_live_reading` applies and `followup_basis` reads, so a
    buy card and the follow-up replying to it count from one figure."""
    return bool(price) and not _late_line(at) \
        and _disagrees(price, tok.get("price_usd"))


def _live_reading(tok: dict, price, at) -> dict:
    """The market reading a LIVE trade card may print beside its own fill.

    A reading more than MARKET_DISAGREE x off a fill made seconds ago is
    another pool or a stale read, not the market moving in the seconds
    since (owner, 2026-10-16, $USC on Raydium Launchlab: "MC $26.2k · now
    $9.7k" and "uPnL −$157" on a $250 buy just made). Neither its "now" nor
    a uPnL is printed from it; the trade's cap is the fill's own, on the
    SUPPLY that reading implies (it does not depend on the pool). A late
    (catch-up) card may really have moved, so it keeps the reading. ONE
    rule for `buy_card` and `sell_card`: `.479` fixed the buy alone, and a
    live sale printed "MC $25.3k at the sale · now $9.7k" from the same
    pool (review of the owner's 2026-10-20 report)."""
    if not _reading_refused(tok, price, at):
        return tok
    try:
        sup = tok.get("supply") or (float(tok["mcap"]) / float(tok["price_usd"])
                                    if tok.get("mcap") and tok.get("price_usd")
                                    else None)
    except (TypeError, ValueError, ZeroDivisionError):
        sup = None
    out = {k: val for k, val in tok.items() if k not in ("price_usd", "mcap")}
    if sup:
        out["supply"] = sup
    return out


def _moved_cap(mc, now) -> str | None:
    """"now $19.6k" when today's cap has moved more than 5% from `mc`."""
    try:
        return (f"now {_r_money(now)}"
                if now and mc and abs(float(now) / float(mc) - 1) > 0.05
                else None)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _market_context(tok: dict, at) -> list[str]:
    """A full-tier buy's market context (owner, 2026-10-21: "5k+ ...
    detailed analysis"): how old the token's FIRST pool is and its 24h
    volume, each only from the cached reading `app.evaluate` already took
    (`app._leg_market`: `created_ts`, `volume24h`) -- never a fetch, never
    a default."""
    out = []
    try:
        made = int(tok.get("created_ts") or 0)
        when = int(at or time.time())
    except (TypeError, ValueError):
        made = 0
    if made and when > made:
        age = kit.dur(when - made)
        if age:
            out.append(f"token {age.split(' ')[0]} old")
    vol = tok.get("volume24h")
    try:
        if vol is not None and float(vol) > 0:
            out.append(f"24h vol {_r_money(float(vol))}")
    except (TypeError, ValueError):
        pass
    return out


def _buy_market(tok: dict, price, ch: dict, *, context=(),
                floor: bool = False) -> str | None:
    """`📊 MC $109k · Liq $38.0k · avg entry MC $95k`: the cap at the buy's
    OWN price (price x supply) -- today's, said as "now", only for a buy
    with no price; the pool's liquidity when a reading carried it, never a
    default; and for BUY MORE the bag's average entry cap over its PRICED
    part (`avg_entry_after`). Every cap here is on ONE supply (`_now_cap`).
    `context` (a full-tier card's token age and 24h volume,
    `_market_context`) rides last, each tail only while the line fits.

    `floor` (`flows.usd_floor`): no average entry. The ledger costs a floor
    leg at the stables alone, so the bag's cost -- and the entry cap made
    from it -- is understated (review, 2026-10-21: the uPnL was already
    left out for this reason, the avg entry beside it was not)."""
    mc = _mc_at(price, tok) if price else None
    now = _now_cap(tok)
    liq = f"Liq {_r_money(tok['liquidity'])}" if tok.get("liquidity") else None
    avg = (_mc_at(ch["avg_entry_after"], tok)
           if ch.get("kind") == "add" and ch.get("avg_entry_after")
           and not floor else None)
    entry = f"avg entry MC {_r_money(avg)}" if avg else None
    if mc:
        return kit.with_tails(f"📊 MC {_r_money(mc)}", liq, entry,
                              _moved_cap(mc, now), *context)
    if now:
        return kit.with_tails(f"📊 MC {_r_money(now)} now", liq, entry,
                              *context)
    return None


# ---------------------------------------------- SIZE-TIERED BUY CARDS --
#
# Owner, 2026-10-21: "the alerts which I get on telegram, the cards. They
# are so small. so meaning less. If a wallet aped 1k, it should pop a decent
# alert with decent history, if its 500, it should be okayish for now if its
# 1k-5k, a lot detailed, if its 5k+ ... detailed analysis of that alert and
# simultaneosly use the wallet intellligence to judge if that wallet is good
# potential wallet etc. even if it has less trading history. I want my
# dormant wallets to be handled with care."
#
#   compact   under $500, unpriced, or a floor: the trade card exactly
#   standard  $500-999: + "🧠 {the potential verdict}", the stored row only
#   detailed  $1k-4,999, or a DORMANT wallet at any size: + a "Wallet" box
#             (at most 5 rows, each only when KNOWN) and ONE 🧭 verdict line
#   full      $5k+: + the token's age and 24h volume on 📊 and a "Signals"
#             box (its first funder, early-buyer record, stored worth)
#
# `cardkit.size_tier` is the one decider (via `buy_tier`); the extra facts
# are `services/alert_brief`'s stored, indexed, LIMITed reads, taken ONCE a
# leg in one thread hop by `app.evaluate` before the per-room loop; the
# judgement is `services/wallet_potential.potential` -- the one verdict,
# honest on thin history. Only THIS path (the tracked buy) is tiered: the
# watch cards (`render.watch_alert`) do not grow yet. A read that failed
# leaves its row OUT: the card says less, never "none".


def verdict_dormant(v: dict | None) -> bool:
    """Dormancy evidence for THIS buy that costs no read: the stored verdict
    (read anyway for the 👤 word) last found the wallet DORMANT -- quiet
    against its OWN rhythm (`wallet_quality.activity_state`), the wallet
    this product exists to catch waking. It only lifts how much the card
    says (`cardkit.size_tier(dormant=)`); what the card CLAIMS about the
    silence comes from the wallet's recorded trades (`_activity_row`)."""
    return (v or {}).get("activity_state") == "DORMANT"


def buy_tier(usd, *, floor: bool = False, verdict: dict | None = None) -> str:
    """How much card a tracked buy earns -- `cardkit.size_tier`, the ONE
    decider: unpriced (None) or a FLOOR (`flows.usd_floor`) is compact
    whatever its figure, a dormant wallet at least detailed."""
    return kit.size_tier(usd, floor=floor, dormant=verdict_dormant(verdict))


def _ordinal(n: int) -> str:
    n = int(n)
    tail = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(
        n % 10, "th")
    return f"{n}{tail}"


def _drow(label: str, value_html: str | None, *tails,
          qualifier: str | None = None) -> str | None:
    """One row of a size-tiered box: `Label <b>value</b>[ qualifier]` with
    each tail added only while the row fits LINE_MAX (`render._with_tails`:
    a tail may be a tuple of alternatives). A lead that is itself too wide
    is no row at all -- dropped, never wrapped, never cut."""
    r = kit.row(label, value_html, qualifier=qualifier)
    if not r or kit.width(r) > kit.LINE_MAX:
        return None
    return _render._with_tails(r, *tails)


def _gap_words(seconds) -> str | None:
    """"41d", "5h": the leading unit of `cardkit.dur` -- a silence is said
    in its biggest unit."""
    words = kit.dur(seconds) if seconds else None
    return words.split(" ")[0] if words else None


def _win_tails(v: dict) -> list:
    """The stored win rates, each WITH its sample: lifetime ("61% of 44
    won", short "61% won") and the 90 days beside it when measured ("90d
    55% of 12 won"). A refused or too-thin rate is NULL in the store and
    is no tail -- never 0%."""
    out = []
    pct, n = v.get("win_rate_pct"), v.get("graded_positions")
    if isinstance(pct, (int, float)):
        out.append((f"{pct:.0f}% of {int(n)} won", f"{pct:.0f}% won")
                   if isinstance(n, (int, float)) and n else
                   (f"{pct:.0f}% won",))
    p90, n90 = v.get("win_rate_90d_pct"), v.get("graded_90d")
    if isinstance(p90, (int, float)):
        out.append((f"90d {p90:.0f}% of {int(n90)} won", f"90d {p90:.0f}% won")
                   if isinstance(n90, (int, float)) and n90 else
                   (f"90d {p90:.0f}% won",))
    return out


def _record_row(v: dict | None) -> str | None:
    """`Record +$42.6k realised · 61% of 44 won · 90d 55% of 12 won`: the
    STORED lifetime realised (a partly priced record says "priced sells
    only" -- it is not the wallet's P&L) and the win rates with their
    samples. Unknown realised is no figure, never $0; nothing measured is
    no row."""
    v = v or {}
    money = (kit.usd_signed(v.get("realised_usd"))
             if v.get("realised_usd") is not None else None)
    wins = _win_tails(v)
    partial = ("priced sells only" if money
               and v.get("realised_state") == "partial" else None)
    if money:
        return _drow("Record", money, partial, *wins, qualifier="realised")
    if wins:
        lead = wins[0][0] if isinstance(wins[0], tuple) else wins[0]
        return _drow("Record", kit.esc(lead), *wins[1:])
    return None


_FORM_WORDS = {"STRONG": "strong", "GOOD": "good", "FLAT": "flat",
               "WEAK": "weak", "QUIET": "quiet"}


def _form_row(v: dict | None) -> str | None:
    """`Form good over 90d · lifetime proven`: the 90-day word and the
    LIFETIME word apart (intel.md: lifetime is not recent form). An unread
    90 days says nothing, and "unproven" is not said -- it is "nothing to
    judge yet", which the 🧭 line already words as "too early"."""
    v = v or {}
    form = _FORM_WORDS.get(str(v.get("recent_form") or ""))
    life = v.get("lifetime_quality")
    # A DO NOT FOLLOW / poor record carries no good word (H13): "lifetime
    # proven" beside the veto reads as the endorsement the 👤 word refutes.
    vetoed = _trade_quality(v) in ("poor record", "do not follow")
    life = (f"lifetime {str(life).lower()}"
            if life and life != "UNPROVEN" and not vetoed else None)
    if form:
        return _drow("Form", f"{form} over 90d", life)
    if life:
        return _drow("Form", life)
    return None


def _roster_row(v: dict | None) -> str | None:
    """`Roster on Good wallets · proven dormant` (meeting the rule, its
    label), `on Good wallets · under the rule now` (a member kept with its
    warning: membership is permanent), `not on Good wallets` -- the last
    ONLY when the verdict read carried the roster join (`for_alert`): an
    unknown membership is said by nothing."""
    v = v or {}
    if v.get("roster_label"):
        return _drow("Roster", "on Good wallets",
                     kit.esc(str(v["roster_label"]).lower()))
    if v.get("roster_lapsed_at") is not None:
        return _drow("Roster", "on Good wallets", "under the rule now")
    if "roster_label" in v or "roster_lapsed_at" in v:
        return _drow("Roster", "not on Good wallets")
    return None


def _waking(v: dict | None, brief: dict | None) -> bool:
    """Is THIS buy a waking -- the box led by `Silent`, and `potential` told
    the wallet is dormant? Only when the STORED verdict says DORMANT, and
    the recorded trades do not show the wallet already awake.

    Never from the brief alone (review, 2026-10-21): its gap is measured
    over RayTrack's RECORDED trades (webhook legs, history reads), so a hole
    in our coverage -- the Helius quota stop of 2026-10-14, a stretch before
    tracking -- printed "Silent 3d · usually 6h · dormancy verified" on an
    ACTIVE wallet. Unknown history is not zero history.

    And never over a recorded trade that refutes it: a stored DORMANT
    outlives the waking until the verdict clock refreshes, and "Silent 12m
    · usually 3d" led the card of a wallet that traded 12 minutes earlier.
    A recorded trade is evidence where a missing one is not, so the waking
    needs the recorded silence to be one too: longer than
    `wallet_quality.ACTIVE_DAYS` (the stored state's own ACTIVE window --
    a wallet that traded inside it is ACTIVE whatever its label), and, on a
    rhythm long enough to judge, dormant against it. Thin history has no
    rhythm to refute anything: the stored word stands, "unverified"."""
    if not verdict_dormant(v):
        return False
    a = (brief or {}).get("activity") or {}
    gap = a.get("gap_sec")
    if gap is None:
        # Trades not read, or none stored before this buy: nothing recorded
        # refutes the stored verdict.
        return True
    from services import wallet_quality as WQ
    if gap < WQ.ACTIVE_DAYS * WQ.DAY:
        return False
    return bool(a.get("thin")) or a.get("classification") == "dormant"


def _activity_row(brief: dict | None, v: dict | None) -> str | None:
    """The wallet's silence before this buy against its OWN rhythm, from
    its RECORDED trades (`alert_brief.activity`; only what RayTrack stored,
    so "no trade during the gap" is never said from it).

    A waking (`_waking`: the STORED verdict says DORMANT and the recorded
    silence agrees -- dormant care, owner 2026-10-21): `Silent 41d · usually
    6d · dormancy verified` (`· verified · woke 2x` when it has woken
    before) -- `dormancy.verdict_for`'s word, the ONE vocabulary; on THIN
    history (fewer than MIN_GAPS prior gaps, or under a week visible)
    "dormancy unverified · thin history, N prior gaps" -- missing evidence
    is low confidence, never "not dormant for it". Prior wake-ups only when
    stored (watch EVENTS, never rooms), "at least" when the read of them
    hit its LIMIT. Any other wallet -- the brief's own gap is never a
    waking on its own: `Activity last recorded trade 5h before this buy`.
    Trades not read: no row."""
    b = brief or {}
    a = b.get("activity")
    if not a:
        return None
    gap = a.get("gap_sec")
    if gap is None:
        # `prior_trades` counts what the read returned: none stored before
        # this buy is a fact about RayTrack's record, said as one.
        return (_drow("Activity", "no earlier trade on record")
                if not a.get("prior_trades") else None)
    gap_w = _gap_words(gap)
    if not gap_w:
        return None
    if not _waking(v, b):
        # RECORDED trades only (a tracked wallet's webhook legs and any
        # history read): said as what RayTrack recorded, never "verified".
        return _drow("Activity",
                     f"last recorded trade {gap_w} before this buy")
    # A waking: the `Silent` row, every tail only while the row fits
    # (alternatives longest first) -- the confidence word before the
    # wake-ups, so a tight row keeps what qualifies the claim.
    wakes = int(b.get("wakeups") or 0)
    # The wake-ups come from the newest INTEL_LIMIT stored rows: a read
    # that hit the LIMIT counted a floor, said as one (review, 2026-10-21:
    # "woke 3x" printed over a capped read).
    woke = (None if wakes <= 0 else
            (f"woke at least {wakes}x before", f"woke {wakes}x+")
            if b.get("wakeups_capped") else
            (f"woke {wakes}x before", f"woke {wakes}x"))
    if a.get("thin"):
        n = int(a.get("gaps") or 0)
        gaps = f"{n} prior gap{'' if n == 1 else 's'}"
        return _drow("Silent", gap_w, "dormancy unverified",
                     (f"thin history, {gaps}", f"{gaps} only",
                      "thin history"), woke)
    usual = _gap_words(a.get("median_gap_sec"))
    word = a.get("verdict")
    says = ((f"dormancy {word}", word)
            if word in ("verified", "probable", "weak")
            else ("within its own rhythm", "usual for it")
            if word == "contradicted" else None)
    if woke and says:
        says = says[1:]               # the short word, so the wake-ups fit
    return _drow("Silent", gap_w, f"usually {usual}" if usual else None,
                 says, woke)


def _token_row(brief: dict | None) -> str | None:
    """`Token 3rd buy on record`: how many buys of THIS token the ledger's
    bag holds, this one included (`app.evaluate` hands the bag already
    read -- zero reads). "first buy" is never claimed: the ledger is what
    RayTrack recorded, so it is "1st buy on record"."""
    n = (brief or {}).get("token_buys")
    if not isinstance(n, int) or n < 1:
        return None
    return _drow("Token", f"{_ordinal(n)} buy on record")


def _age_row(brief: dict | None) -> str | None:
    """`Age 3d · 41 txs` from the stored `wallets` row: an exact count and
    its first transaction, or "at least" when the history was read only in
    part (a partial read's first transaction is not the wallet's first)."""
    b = brief or {}
    w = b.get("wallet_row") or {}
    first, at = w.get("first_tx_ts"), b.get("at")
    if not first or not at or at <= first:
        return None
    age = _gap_words(at - first)
    if not age:
        return None
    if w.get("tx_count_exact") and w.get("tx_count"):
        return _drow("Age", age, f"{int(w['tx_count']):,} txs")
    return _drow("Age", f"at least {age}")


def _calls_row(brief: dict | None) -> str | None:
    """`Calls 12 tracked buys · 5 reached 2x · median peak 1.8x`
    (`wallet_potential.calls_line` over `tracked_performance.calls_summary`,
    the count the Tracked performance page shares). Only with entries."""
    from services import wallet_potential as P
    line = P.calls_line((brief or {}).get("calls"))
    if not line:
        return None
    lead, *tails = line.split(" · ")
    return _drow("Calls", kit.esc(lead), *[kit.esc(t) for t in tails])


_FUNDER_WORDS = {"EXCHANGE": "an exchange", "PROGRAM": "a program",
                 "DISTRIBUTOR": "a distributor", "CROWD": "a mass funder",
                 "WALLET": "a wallet"}


def _signal_rows(brief: dict | None) -> list:
    """A full-tier card's Signals box, each row only when STORED:
    `Funded {first funder} · an exchange · 40d ago` (the first funding
    edge on record and its funder's STORED kind -- never classified here;
    no kind on record is no kind word), `Early buyer in 2 winners`
    (excavated `winner_buyers`), `Worth $84k · 3d ago` (the wallet's worth
    as its own watch alert stored it, "at least" when that was a floor)."""
    b = brief or {}
    rows = []
    f = b.get("funder")
    if f and f.get("address"):
        when = _gap_words(int(b["at"]) - int(f["ts"])) \
            if f.get("ts") and b.get("at") and b["at"] > f["ts"] else None
        rows.append(_drow("Funded",
                          kit.wallet_link("solana", f["address"]),
                          _FUNDER_WORDS.get(f.get("kind") or ""),
                          f"{when} ago" if when else None))
    n = int(b.get("early_winners") or 0)
    if n > 0:
        rows.append(_drow("Early", f"buyer in {n} winner{'' if n == 1 else 's'}"))
    w = b.get("worth")
    if w and w.get("usd"):
        when = _gap_words(int(b["at"]) - int(w["ts"])) \
            if w.get("ts") and b.get("at") and b["at"] > w["ts"] else None
        worth = _r_money(float(w["usd"]))
        rows.append(_drow("Worth",
                          f"at least {worth}" if w.get("floor") else worth,
                          f"read {when} ago" if when else None))
    return [r for r in rows if r]


def _potential(v: dict | None, read_ok: bool, brief: dict | None,
               dormant: bool, shown=()) -> tuple:
    """(word, reason): `wallet_potential.potential`, the ONE verdict, over
    the stored row, the wallet's tracked calls and its stored signals. A
    verdict read that FAILED is not "no record": the card says it was not
    read, and judges nothing. `shown` (`_box_facts`): what the card's boxes
    already print, left out of the reason."""
    from services import wallet_potential as P
    if v is None and not read_ok:
        return "Not judged", "its stored record could not be read"
    b = brief or {}
    return P.potential(v, b.get("calls"),
                       {"early_winners": b.get("early_winners"),
                        "dormant": dormant, "shown": frozenset(shown)})


def _box_facts(rows) -> frozenset:
    """Which of `wallet_potential.SHOWN` the boxes PRINT, read off the rows
    actually shown (after the SECTION_ROWS cut and each row's width): a
    Record row is the realised figure, and the win rate only when its
    "won" tail fitted; Form, Calls and Early by their label; Roster only
    with its label tail (`on Good wallets · proven`). The 🧭 reason then
    leaves those out (review, 2026-10-21: "Record +$42.6k realised · 61%
    of 44 won" sat directly above "🧭 Good wallet — proven · +$42.6k
    realised · 61% of 44 won") -- the 🧠 line was dropped from these tiers
    for exactly that repetition."""
    out = set()
    for r in rows:
        s = kit.visible(r) if r else ""
        label = s.split(" ", 1)[0].lower()
        if label == "record":
            out.add("record")
            if " won" in s:
                out.add("wins")
        elif label == "roster":
            if " · " in s:
                out.add("roster")
        elif label in ("form", "calls", "early"):
            out.add(label)
    return frozenset(out)


def cold_line(v: dict | None) -> str | None:
    """`⚠️ Cold 14d form · 1 of 7 won · −$1.2k realised` (owner,
    2026-10-25): the STORED 14-day form (`wallet_quality.cold_form`, written
    by the verdict sweep) when it is cold. Never read or computed here; a
    row without the column, or a form nobody measured, is no line -- an
    unknown form is not a cold one."""
    if not v or not v.get("cold_14d"):
        return None
    g, wr = v.get("form_14d_graded"), v.get("form_14d_win_pct")
    won = (f"{round(float(wr) * int(g) / 100)} of {int(g)} won"
           if g and wr is not None else None)
    r = kit.usd_signed(v.get("form_14d_realised_usd"))
    return kit.with_tails("⚠️ <b>Cold 14d form</b>", won,
                          f"{r} realised" if r else None)


def _brain_line(word: str, reason: str | None) -> str:
    """`🧠 Good wallet · proven dormant · +$42.6k realised`: a standard
    buy's one line of judgement, the reason's parts added in order only
    while the line fits."""
    return kit.with_tails(f"🧠 {kit.esc(word)}",
                          *[kit.esc(p) for p in str(reason or "").split(" · ")
                            if p.strip()])


def buy_card(wallet: str, tok: dict, sol: float, usd, qty: float,
             venue: str, pos: dict, held: float, seen_ts: int | None,
             sol_px: float, record: dict | None | bool = False,
             verdict: dict | None | bool = False, *,
             change: dict | None = None, sig: str | None = None,
             stable: float = 0.0, stable_sym: str | None = None,
             note: str | None = None, recipient: str | None = None,
             tier: str | None = None, usd_floor: bool = False,
             brief: dict | None = None, verdict_read: bool = True) -> str:
    """A tracked wallet's buy, as the owner's reference reads (2026-10-14):

        🟢 BUY $Tailing on PumpSwap          (BUY MORE onto a held bag)
        👤 mitchalt · inconsistent

        mitchalt swapped 2.98 SOL ($318) for 23.3M $Tailing @ $0.0000136
        ✊ Holds 23.3M $Tailing (2.39% of supply) · uPnL −$1
        📊 MC $13.3k · Liq $9.1k

        💊 $Tailing | DS | GMGN | PH | BE | Tx
        <code>{CA}</code>

    `sol` / `stable` / `stable_sym` are the leg's own payment (`flows`:
    where the wallet ENDED UP; `usd` None is unpriced, never $0). BUY MORE
    when the wallet held the token before (`_held_before`: the chain read,
    else the ledger's open bag); "was N before" says how much. The uPnL is
    the ledger's bag after the buy (`change`, `trackprefs.position_change`)
    -- only priced whole, only with a price. `venue` is the transaction's
    own (`enrich.venue`), never a guess. `held` is the chain balance read
    after the buy; 0.0 is UNREAD, never "holds nothing". `verdict` is
    `stored_verdict(wallet)`, read here when left out: the ONE quality word.
    `pos`, `seen_ts`, `sol_px` and `record` are no longer printed: the
    legacy SOL-only view misread every stablecoin buy, and the wallet's
    record is its quality word here and its page on the dashboard.

    SIZE TIERS (owner, 2026-10-21; the block above `verdict_dormant`):
    `tier` is `buy_tier`'s (decided here when left out), `usd_floor` says
    `usd` is "at least" (`flows.usd_floor`: compact, no figure), `brief` is
    `services/alert_brief.gather`'s stored facts for a detailed / full card
    (None: nothing read, and the box says only what the verdict row does),
    and `verdict_read` False says the verdict read FAILED -- not "no
    record". The foot carries the buyer's full address in `<code>`."""
    mint = tok.get("mint") or ""
    sym = tok.get("symbol")
    ch = change or {}
    held, qty = float(held or 0.0), float(qty or 0.0)
    # The trade's OWN price; none when it was unpriced -- the current price
    # would print today's cap as the entry. A FLOOR (the SOL side unpriced,
    # the stables alone) is no price either: it would understate the fill.
    price = None if usd_floor else _fill_price(usd, qty)
    # A LIVE card's reading more than MARKET_DISAGREE x off the fill prints
    # no "now" and no uPnL (`_live_reading`, the $USC report).
    tok = _live_reading(tok, price, ch.get("at"))
    if verdict is False:
        v, read_ok = read_verdict(wallet)
    else:
        v, read_ok = verdict, bool(verdict_read)
    # The ONE size decider when the caller did not decide (`app.evaluate`
    # always does, with the same function): a fixture or a test that leaves
    # it out gets the card production would send for this size.
    tier = buy_tier(usd, floor=usd_floor, verdict=v) if tier is None else tier
    big = kit.tier_at_least(tier, "detailed")
    # `recipient`: the wallet the tokens were DELIVERED to (`flows.
    # destination_buy`, the $FTR report). The buyer's own balance does not
    # include this buy, so "after minus this buy" would invent a bag -- and
    # nor is it a BUY MORE onto the ledger's bag (the release review): that
    # bag is the same before and after it, so a delivered buy is a BUY.
    before = None if recipient else _held_before(held, qty, ch)
    got = kit.qty(qty, sym) if qty else "an unknown amount"
    sentence = _sentence(_trade_name(wallet), "swapped",
                         _money_words(sol, stable, stable_sym, usd,
                                      floor=usd_floor),
                         f"for {got}", optional=_price_words(price))
    if recipient:
        holds = _render.sent_to_line(
            "solana", recipient, kit.qty(held, sym) if held > 0 else None)
    elif held > 0:
        share = _supply_share(held, tok)
        holds = f"✊ Holds {kit.qty(held, sym)}" + (f" ({share})" if share
                                                    else "")
    else:
        holds = "✊ Holds <i>balance unread</i>"
    if not recipient:
        # Not beside "Sent to": "was 30M before" there reads as the
        # RECIPIENT's earlier bag, and these are the buyer's ledger figures.
        # No uPnL over a FLOOR either: the ledger costs the leg at the
        # stables alone, so the bag's cost is understated and any profit on
        # it overstated.
        holds = kit.with_tails(
            holds, f"was {kit.amount(before)} before" if before else None,
            None if usd_floor else _upnl_words(ch, tok, held))
    context = (_market_context(tok, ch.get("at") or (brief or {}).get("at"))
               if kit.tier_at_least(tier, "full") else ())
    # No bag average entry beside "Sent to": it is the payer's own bag.
    body = [sentence, holds, _buy_market(tok, price, {} if recipient else ch,
                                         context=context, floor=usd_floor),
            # `note` (`trade_note`): why a BUY MORE fired -- "Heavy DCA ·
            # 3rd buy in 7d" is not something BUY MORE says on its own.
            f"💡 {kit.esc(note)}" if note else None,
            # Every tier: the warning is the one thing a compact card must
            # not drop (a copier deciding from the card alone).
            cold_line(v)]
    sections, verdict_html = [], None
    if tier != "compact":
        # A waking only when the STORED verdict says so and the recorded
        # silence agrees (`_waking`) -- never from RayTrack's own record of
        # trades alone, which has holes.
        waking = _waking(v, brief)
        if not big:
            # Standard: the judgement as ONE body line from the row already
            # read -- no box, no new read. A failed verdict read is no line:
            # "no record yet" would be a finding made from our own failure.
            word, reason = _potential(v, read_ok, brief, waking)
            if v is not None or read_ok:
                body.append(_brain_line(word, reason))
        else:
            # Detailed / full: the facts in a box, the judgement ONCE as the
            # 🧭 line (it IS standard's 🧠 line, with the calls and signals
            # this card read -- said twice it is noise). A waking wallet's
            # box LEADS with its silence (dormant care); otherwise the
            # record leads. At most SECTION_ROWS known rows, in this order.
            act = _activity_row(brief, v)
            rows = ([act] if waking else []) + [
                _record_row(v), _form_row(v), _roster_row(v),
                _calls_row(brief)] + ([] if waking else [act]) + [
                _token_row(brief), _age_row(brief)]
            shown = [r for r in rows if r][:kit.SECTION_ROWS]
            sections.append(kit.detail_section("Wallet", *shown))
            if kit.tier_at_least(tier, "full"):
                sig_rows = _signal_rows(brief)[:4][:kit.SECTION_ROWS]
                shown += sig_rows
                sections.append(kit.detail_section("Signals", *sig_rows))
            # The judgement says what the boxes do NOT (`_box_facts`).
            word, reason = _potential(v, read_ok, brief, waking,
                                      shown=_box_facts(shown))
            verdict_html = kit.verdict_line(word, reason)
    # Line 1 carries the buy's size once it earns a bigger card ("🟢 BUY
    # $1.1k · $BOCCA") -- a known total only: an unpriced buy or a floor is
    # never a figure there.
    fig = (kit.money(usd) if tier != "compact" and usd and not usd_floor
           else None)
    return kit.trade_card(
        # $10k+ says BIG BUY (owner, 2026-10-28: "above 10k even better");
        # its chart rides as the message's preview (`app._big_chart`).
        kit.trade_head("buy", "BUY MORE" if before
                       else kit.BIG_BUY if tier == "major" else "BUY", fig,
                       chain="solana", mint=mint, symbol=sym, venue=venue),
        _trade_who(wallet, v), body,
        sections=[s for s in sections if s], verdict_html=verdict_html,
        links_html=kit.trade_links("solana", mint, sym, sig,
                                   dashboard=dashboard_url(wallet=wallet)),
        # The buyer's full address, tap to copy (owner, 2026-10-21: "Cant
        # even copy buyers address but only meme ca").
        mint=mint, wallet=wallet,
        late_html=_late_line(ch.get("at")), cap=ALERT_CAP, name="buy_card",
        budget=kit.TRADE if tier == "compact" else kit.TRADE_DETAIL)


def trade_note(signals: dict | None) -> str | None:
    """The one category note worth a line on a BUY ("Heavy DCA · 3rd buy
    in 7d", "Position +80%") from `trackprefs.signals`. "new position" is
    never one: BUY already says it. Sells carry none: SELL n% / SOLD ALL
    say what "sold 100% of the position" used to."""
    for k, s in (signals or {}).items():
        note = (s or {}).get("note")
        if note and k != "new_position":
            text = str(note).replace(": ", " · ")
            return text[:1].upper() + text[1:]
    return None


def _sale_market(tok: dict, price, avg_entry=None) -> str | None:
    """`📊 MC $34.2k at the sale · avg entry $36.6k · now $19.6k`. A cap
    only from a price x supply -- the sale's own, the bag's average entry
    -- never today's passed off as either: today's is a tail when it has
    moved, or the lead (with "sale not priced") when the sale had none.
    Every cap here is on ONE supply (`_now_cap`)."""
    entry = _mc_at(avg_entry, tok) if avg_entry else None
    sale = _mc_at(price, tok) if price else None
    now = _now_cap(tok)
    was = f"avg entry {_r_money(entry)}" if entry else None
    if sale:
        return kit.with_tails(f"📊 MC {_r_money(sale)} at the sale", was,
                              _moved_cap(sale, now))
    if now:
        return kit.with_tails(f"📊 MC {_r_money(now)} now", was,
                              None if price else "sale not priced")
    if entry:
        return f"📊 Avg entry MC {_r_money(entry)}"
    return None


def _realised_line(ch: dict, usd, cost_partial: bool = False) -> str:
    """`💸 Realised −$21 · 0.9x on $309 cost · held 7m`: what THIS sale
    realised from the ledger's bag (`trackprefs.position_change`), its
    multiple ON WHAT COST (the owner's 0.1x exit of $168 is what makes $22
    of proceeds a big event), and how long the bag was held -- to the sale.
    Part of the sale out of tokens with no cost on record (`backed_share`):
    the multiple is the priced part's and no cost sits beside the whole
    proceeds ("1.0x on $385 cost" beside $805 was 2.1x). Unknown is said
    as unknown and why (`_realised_missing`), never $0. `cost_partial`
    (`_holding_bigger`): the chain held more than the ledger's bag, so the
    figure is the ledger's, over a cost that is partly not on record --
    said so, never "Nx on $Y cost" (the transfer card's rule)."""
    r = ch.get("realised")
    # A realised that rounds to the cent is still measured, not unknown.
    fig = kit.usd_signed(r) or ("+&lt;$1" if r is not None else None)
    held_for = _held_words(ch.get("opened_ts"), ch.get("at"))
    held_tail = f"held {held_for}" if held_for else None
    if fig is None:
        return kit.with_tails(
            f"💸 Realised <i>{kit.esc(_realised_missing(ch, usd))}</i>",
            held_tail)
    m = kit.mult(ch.get("multiple"))
    cost, backed = ch.get("cost_out"), ch.get("backed_share")
    if m and backed is not None and backed < 0.999:
        # A sale bigger than the ledger's bag already says whose cost.
        opts: tuple = (f"{m} on priced part",)
    elif cost_partial:
        opts = ("cost partly not on record",)
    elif not m:
        opts = ()
    else:
        opts = tuple(o for o in (f"{m} on {_r_money(cost)} cost" if cost
                                 else None, f"{m} on cost") if o)
    line = f"💸 Realised {fig}"
    line = next((f"{line} · {o}" for o in opts
                 if kit.width(f"{line} · {o}") <= kit.TRADE_LINE_MAX), line)
    return kit.with_tails(line, held_tail)


def _kept_pct(share) -> str | None:
    """The share LEFT after a sale or a move, rounded before it is worded:
    a 99% sale is qty / (held + qty) in floats, and 1 - 0.9900000000000001
    printed "Kept &lt;1%" under "SELL 99%"."""
    return kit.share(round(100 * max(0.0, 1.0 - float(share)), 6))


def _sale_cost_partial(ch: dict, held, qty) -> bool:
    """`_holding_bigger` for a sale (`position_change`'s `change`): only
    with the balance READ after it (`held` is 0.0 when unread) and no later
    row of the pair on record."""
    if ch.get("balance_unread") or ch.get("traded_since"):
        return False
    return _holding_bigger(held, qty, ch.get("held_before"))


def _sold_pct(share) -> str | None:
    """The headline share sold: "99%", "&lt;1%" -- and never "100%" for a
    sale that left anything (99.6% rounds up; SOLD ALL is the exit's)."""
    if share is None:
        return None
    pct = 100 * float(share)
    return "99%" if 99 <= pct < 100 else kit.share(pct)


def sell_card(wallet: str, tok: dict, sol: float, usd, qty: float,
              venue: str, pos: dict, held: float, seen_ts: int | None,
              sol_px: float, record: dict | None | bool = False,
              verdict: dict | None | bool = False, *,
              change: dict | None = None, sig: str | None = None,
              stable: float = 0.0, stable_sym: str | None = None) -> str:
    """A tracked wallet's sell, read from RayTrack's own LEDGER of the
    position (`change` = `trackprefs.position_change`). The ONE renderer of
    a sell: the live webhook (`app.evaluate`) and the position catch-up
    (`services/tracked_outcomes.position_pass`) both build it here, so a
    late card can never drift from a live one. As the owner's reference
    reads (2026-10-14):

        🔴 SELL 99% · $Jandi on Raydium      (SOLD ALL on a verified exit)
        👤 HBLvNQ…rRJm · poor record

        HBLvNQ…rRJm sold 8.4M $Jandi for 1.92 SOL ($288)
        💸 Realised −$21 · 0.9x on $309 cost · held 7m
        ✊ Kept 1%
        📊 MC $34.2k at the sale · avg entry $36.6k · now $19.6k

        💊 $Jandi | DS | GMGN | PH | BE | Tx
        <code>{CA}</code>
        <i>⏱ 5h 53m late</i>

    SOLD ALL only for the ledger's verified exit (open before, flat after,
    the chain READ holding no more). A flat ledger bag with the balance
    unread is a plain SELL with "Kept balance unread" -- never SOLD ALL:
    the wallet may hold tokens from before tracking. TAKE PROFIT and TRIM
    are no headline words: the Realised line says profit or loss. A sell
    out of no bag RayTrack saw open claims no P&L ("Realised unknown, no
    open bag on record" -- or "the ledger could not be read", a failed read
    said as one) and keeps what the chain read after it. A caught-up sale
    whose pair has a LATER ledger row keeps its share as history ("Kept 70%
    after this sale · traded again since"), never "still holds". `held` is
    the balance read after the sell, 0.0 when unread
    (`change["balance_unread"]` says which). `pos`, `seen_ts`, `sol_px`
    and `record` are no longer printed."""
    mint = tok.get("mint") or ""
    sym = tok.get("symbol")
    ch = change or {}
    kind = ch.get("kind") or "sell"
    share = ch.get("share")
    qty = float(qty or 0.0)
    price = _fill_price(usd, qty)
    # The same rule as the buy's: a LIVE sale's reading more than
    # MARKET_DISAGREE x off its own fill prints no "now".
    tok = _live_reading(tok, price, ch.get("at"))
    v = stored_verdict(wallet) if verdict is False else verdict
    flat_unread = bool(ch.get("ledger_flat") and ch.get("balance_unread"))
    opened = bool(ch.get("held_before")) and (
        kind in trackprefs.EXIT_CHANGES or share is not None)
    # The chain READ none after this sale while the ledger's bag is not flat
    # (`position_change`'s `chain_holds` False). The ledger's share ("SELL
    # 50%") then sat over "✊ Holds none now" -- two figures for one sale
    # (second review of the 2026-10-20 accuracy branch) -- and the chain's
    # 100% is no surer: its balance may be read after a later sale. No
    # figure on the headline; the ledger's share stays on the record
    # (`trade_record`) and in the large-change gate (`signals`).
    holds_none = (kind != "exit" and ch.get("chain_holds") is False
                  and not ch.get("traded_since"))
    if kind == "exit":
        event, fig = "SOLD ALL", None
    else:
        event, fig = "SELL", (None if flat_unread or holds_none
                              else _sold_pct(share))
    sold = kit.qty(qty, sym) if qty else "an unknown amount"
    if flat_unread:
        # The whole bag RayTrack saw -- the wallet may hold more from before
        # tracking, which is why this is not SOLD ALL.
        sold += " (all RayTrack saw)"
    sentence = _sentence(_trade_name(wallet), "sold", sold,
                         f"for {_money_words(sol, stable, stable_sym, usd)}")
    if opened:
        if kind == "exit":
            kept = None
        elif flat_unread:
            kept = "✊ Kept <i>balance unread</i>"
        elif holds_none:
            # The chain READ none after this sale: "Kept 50%" was the
            # ledger's leftover beside a wallet holding nothing (review of
            # the 2026-10-20 accuracy branch). The balance is read at or
            # after the sale's slot, so "now" is what it says.
            kept = "✊ Holds none now"
        elif share is not None:
            later = bool(ch.get("traded_since"))
            kept = (f"✊ Kept {_kept_pct(share)}"
                    + (" after this sale · traded again since" if later
                       else ""))
        else:
            kept = None
        body = [_realised_line(ch, usd, _sale_cost_partial(ch, held, qty)),
                kept, _sale_market(tok, price, ch.get("avg_entry_usd"))]
    else:
        held = float(held or 0.0)
        if held > 0:
            kept = f"✊ Kept {kit.qty(held, sym)}"
        elif ch.get("balance_unread"):
            kept = "✊ Kept <i>balance unread</i>"
        elif ch.get("balance_unread") is False:
            kept = "✊ Kept nothing"
        else:
            kept = None
        # A busy pair's bag is not read live (`ledger_busy`, the cap): a
        # read nobody tried is not one that failed.
        busy = ch.get("ledger_busy")
        why = (f"unknown, over {int(busy):,} trades in this token, not read "
               f"live" if busy
               else "unknown, the ledger could not be read"
               if ch.get("ledger_unread")
               else "unknown, no open bag on record")
        body = [f"💸 Realised <i>{why}</i>", kept, _sale_market(tok, price)]
    return kit.trade_card(
        kit.trade_head("sell", event, fig, chain="solana", mint=mint,
                       symbol=sym, venue=venue),
        _trade_who(wallet, v), [sentence, *body],
        links_html=kit.trade_links("solana", mint, sym, sig,
                                   dashboard=dashboard_url(wallet=wallet)),
        # The seller's full address, tap to copy (owner, 2026-10-21).
        mint=mint, wallet=wallet,
        late_html=_late_line(ch.get("at")), cap=ALERT_CAP, name="sell_card")


def _destination_words(counterparty) -> str | None:
    """Where the tokens went, as the sentence says it -- named only from
    evidence: a known exchange (likely a cash-out), the address's ONE
    nickname, else its short form linked to its page. None when the
    transfer named no counterparty. Reported: "...or transferred or
    anything like that"."""
    if not counterparty:
        return None
    try:
        from audit import known_services as _ks
        service = _ks.is_service("solana", counterparty)
    except Exception:                                        # noqa: BLE001
        service = False
    if service:
        return "a known exchange, likely a cash-out"
    cnick = nickname(counterparty)
    return (kit.esc(kit.clip(cnick, 18)) if cnick
            else kit.wallet_link("solana", counterparty))


def transfer_card(wallet: str, tok: dict, qty: float, share: float,
                  counterparty: str | None, *, price: dict | None = None,
                  sig: str | None = None, opened_ts: int | None = None,
                  cost_out: float | None = None, at: int | None = None,
                  verdict: dict | None | bool = False,
                  cost_unread: bool = False, cost_partial: bool = False) -> str:
    """📤 MOVED OUT: a tracked wallet sent a token it holds to another
    address -- a position update, a reply to the room's entry card when it
    has one (`alerts.deliver`). The ONE renderer for the live transfer
    feed and the position catch-up. As the owner's reference reads:

        📤 MOVED OUT 40% · $BOCCA
        👤 UncleWhale · inconsistent

        UncleWhale sent 4M $BOCCA to 9xQeWv…VFin
        ✊ Kept 60% · not a sale, no proceeds · held 6h
        📊 Cost $440 · ≈$1.1k now, not proceeds

    NOT a sale: no proceeds, nothing realised. `share` is the QUANTITY
    share of the bag it moved (the caller skips the card when that cannot
    be known); the whole bag is "Moved its whole bag" -- the ledger's, so
    never "kept nothing" on an unread balance. `cost_out` is what the
    moved part COST in the ledger's bag; a dollar value only from a STORED
    price (`price` = the latest snapshot row), with its age, said to be
    not proceeds. `cost_unread`: the bag before had a cost and the bag
    after could not be read -- "not read just now", never "not on record".
    `cost_partial`: the chain held more than the ledger's bag, so the
    moved part's cost is "partly not on record", never the ledger bag's.
    `at` is when the transfer happened: "held" runs to it, and a card 10+
    minutes late says so."""
    mint = tok.get("mint") or ""
    sym = tok.get("symbol")
    v = stored_verdict(wallet) if verdict is False else verdict
    dest = _destination_words(counterparty)
    sentence = (f"{_trade_name(wallet)} sent {kit.qty(qty, sym)} to {dest}"
                if dest else f"{_trade_name(wallet)} sent {kit.qty(qty, sym)} "
                             "out")
    held_for = _held_words(opened_ts, at)
    kept = ("✊ Moved its whole bag" if share >= 0.999
            else f"✊ Kept {_kept_pct(share)}")
    kept = kit.with_tails(kept, "not a sale, no proceeds",
                          f"held {held_for}" if held_for else None)
    cost = None
    phrases = _value_words(price, qty)
    if cost_out or phrases or cost_unread or cost_partial:
        cost = ("📊 Cost " + (_r_money(cost_out) if cost_out else
                             "<i>not read just now</i>" if cost_unread
                             else "<i>partly not on record</i>" if cost_partial
                             else "<i>not on record</i>"))
        cost = next((f"{cost} · {p}" for p in phrases
                     if kit.width(f"{cost} · {p}") <= kit.TRADE_LINE_MAX),
                    cost)
    return kit.trade_card(
        kit.trade_head("moved", "MOVED OUT", _sold_pct(share),
                       chain="solana", mint=mint, symbol=sym),
        _trade_who(wallet, v), [sentence, kept, cost],
        links_html=kit.trade_links("solana", mint, sym, sig,
                                   dashboard=dashboard_url(wallet=wallet)),
        # The mover's full address, tap to copy (owner, 2026-10-21).
        mint=mint, wallet=wallet,
        late_html=_late_line(at), cap=ALERT_CAP, name="transfer_card")


def trade_record(tok: dict, sig: str | None, usd, qty, venue: str | None,
                 sol, held, change: dict | None, via: str | None = None) -> dict:
    """The measured fields a tracked trade card's `tracked_alerts` rows
    store -- ONE builder for the live webhook and the position catch-up.
    `usd` None is an unpriced leg, never $0. `via` says a card came from
    the catch-up rather than the live webhook."""
    ch = change or {}
    price = _fill_price(usd, qty)
    detail = {"venue": venue, "sol": sol, "held": held or None,
              "change": ch.get("kind"), "share": ch.get("share"),
              "realised": ch.get("realised"),
              "multiple": ch.get("multiple"),
              "held_before": ch.get("held_before"),
              "cost_out": ch.get("cost_out")}
    if (ch.get("kind") in ("sell",) + trackprefs.EXIT_CHANGES
            and _sale_cost_partial(ch, held, qty)):
        detail["cost_partial"] = True      # the ledger's figures, kept apart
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
    # The chain held MORE before the move than the ledger's bag (tokens from
    # before tracking): the ledger's cost out is its own bag's, not the
    # moved part's -- "Kept 60% · Cost $440" was the WHOLE ledger bag's
    # cost beside a share of a bigger holding (review of the 2026-10-20
    # accuracy branch). Said as partly not on record; the bar still sizes
    # by the ledger's figure (`position_size`), which is what left its bag.
    cost_partial = bool(cost_out) and _holding_bigger(
        held, qty, (before or {}).get("qty"))
    p = (price or {}).get("price_usd")
    value = float(p) * float(qty) if p else None
    since = (before or {}).get("opened_ts")
    text = transfer_card(wallet, tok, qty, share, counterparty, price=price,
                         sig=sig, opened_ts=since,
                         cost_out=None if cost_partial else cost_out, at=at,
                         cost_unread=cost_unread, cost_partial=cost_partial)
    detail = {"share": round(share, 4), "counterparty": counterparty,
              "held_after": held,
              "cost_out": None if cost_partial else cost_out,
              "value_usd": round(value, 2) if value is not None else None}
    if cost_unread:
        detail["cost_unread"] = True
    if cost_partial:
        detail["cost_partial"] = True
        detail["ledger_cost_out"] = cost_out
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
        # The receiving wallet's full address, tap to copy, like every
        # tracked trade card's foot (owner, 2026-10-21: "Cant even copy
        # buyers address but only meme ca"; review: this card was missed).
        foot=[kit.ca(mint), kit.wallet_line(wallet),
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
    # The cap on the ONE supply every tracked card uses (`_now_cap`) -- the
    # members' buy cards and this card's follow-up (`followup_basis` stores
    # it as "was $X at the alert"). It printed `tok["mcap"]`, an index's
    # cap on a CIRCULATING supply, so the follow-up's "was" figure was not
    # the MC this card had said (review of the 2026-10-20 accuracy branch).
    now_cap = _now_cap(tok)
    sub = _render._with_tails(
        kit.esc(f"{n} tracked wallets {'sold' if sell else 'bought'} "
                f"in {kit.dur(span)}"),
        None if fig else total, f"{ind} independent" if ind < n else None,
        f"{trades} {noun}s" if trades > n else None,
        f"MC {_r_money(now_cap)}" if now_cap else None)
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
    what it follows and has no Followed row: no single buy was followed.

    ONE basis on both sides: a base that is the buy's fill is compared with
    a fresh reading only when some reading describes that fill -- the one
    at the alert (`read0`), or the one now: within MARKET_DISAGREE of the
    fill AND on the far side of it from `read0`, so both bases agree on
    the direction. Otherwise no move ("Basis no reading matches the buy's
    fill"), and no cap from the other market."""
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
    # The base is the buy's FILL, but the reading at the alert sat more
    # than MARKET_DISAGREE x off it (`.479`: another pool, or a stale
    # read), and so does the reading now: the source the worker re-reads
    # still does not describe this fill, and fill against it is two
    # markets, not a move (review of the 2026-10-20 accuracy branch: a
    # token that had not moved read "RUGGED ▼ 63%"). Not measured.
    #
    # Within MARKET_DISAGREE of the fill is not enough on its own (second
    # review): on $USC (fill $26.3k, the reading at the alert $9.7k) the
    # source rising +39% to $13.5k read "▼ 49%" from the fill -- the only
    # source the bot reads went UP. So with a reading at the alert that
    # disagreed, a move is measured from the fill only on the FAR side of
    # the fill from that reading: both bases then say the same direction,
    # and the fill's figure is the smaller of the two (the follower's own
    # move, never the gap between two markets). Between them -- or the
    # near side, where the fill's figure is the larger ("RUGGED" off a
    # reading that fell 1%; "+150%" off a thin fill under a flat market,
    # `.472`) -- no move.
    r0 = f.get("read0") or 0
    unmatched = bool(p0 and p1 and _disagrees(p0, r0) and (
        _disagrees(p0, p1) or (p1 < p0 if r0 < p0 else p1 > p0)))
    if unmatched:
        p0 = 0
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
    if unmatched:
        # Neither the move nor today's cap: that cap is the other market's.
        mc = None
    elif p0 and p1 and mcap0:
        mc = kit.row("MC", kit.usd(mcap0 * p1 / p0, approx=True),
                     f"was {_r_money(mcap0)} at the alert")
    elif mcap and not (p0 and mcap0):
        mc = kit.row("MC", _r_money(mcap), qualifier="now")
    else:
        mc = None
    if unmatched:
        # No move on line 1 ("1h LATER") and none here: say why.
        token = kit.row("Basis", missing="no reading matches the buy's fill")
    elif not p1:
        token = kit.row("Token", missing="price could not be read just now")
    elif not p0 and f.get("read0"):
        # A price WAS read at the alert; neither the fill nor that reading
        # was a credible base (`followup_basis`) -- not "none recorded".
        token = kit.row("Basis", missing="no credible price at the buy")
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

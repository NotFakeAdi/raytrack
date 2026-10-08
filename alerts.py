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
from config import TELEGRAM_TOKEN, CHAT_IDS
from audit.render import (fit, money as _r_money, token_price as _r_price,
                          _ticker, verdict_name, verdict_glance, nickname,
                          who_tag)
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


def _market(tok: dict, seen_ts: int | None) -> str:
    bits = []
    if tok.get("price_usd"):
        bits.append(f"now {fmt_price(tok['price_usd'])}")
    if tok.get("mcap"):
        bits.append(f"MC {fmt_usd(tok['mcap'])}")
    if seen_ts:
        bits.append(f"first seen {_span(time.time() - seen_ts)} ago")
    return "  ·  ".join(bits)


# Appended to every tracked-wallet alert.
#
# The 84 wallets are a list under evaluation, not a vetted one: they were picked
# by past performance, that performance is being measured as it happens, and
# some of them will turn out not to be worth following. An alert that says only
# "this wallet just bought" invites the reading that the bot is recommending the
# buy, which it is not and cannot -- it reports what happened, seconds after it
# happened, with no view on whether it was a good idea.
#
# On every card rather than in the help text, because the person acting on an
# alert at speed is exactly the person who has not gone looking for a caveat.
TESTING_NOTICE = (
    "⚠️ <i>This reports what a wallet did, not advice. Do your own research "
    "before buying.</i>"
)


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


def with_header(card: str, head: str) -> str:
    """The card with the recipient's header as its SECOND line, and the
    notice at the foot.

    The header ("👤 UncleWhale · your tracked wallet") used to go ABOVE the
    card, so the first line of every tracked-wallet alert -- the one a phone
    shows in the notification and the one a reader scans -- said whose list
    it came from instead of what happened. The event line stays first; who
    tracks it follows directly under it.
    """
    first, nl, rest = card.partition("\n")
    return (first + "\n" + head + (nl + rest if nl else "")
            + "\n\n" + TESTING_NOTICE)


async def deliver(client: httpx.AsyncClient, text: str, mint: str,
                  recipients: list[dict], *, event_id: str, kind: str,
                  wallet: str | None = None, leg: dict | None = None,
                  cluster_n: int = 0, cluster_usd: float | None = None,
                  recheck=None, signals: dict | None = None) -> list[tuple[int, int]]:
    """Send a tracked-wallet alert to exactly the people who asked for it.

    Every recipient goes through the same gate, in this order, and every
    decision lands in the notification ledger (db.notifications), so "why did
    this send?" and "why did that not?" both have an answer:

      paused -> not a category this wallet alerts on / below this chat's
      threshold -> already sent (dedup on event_id) -> subscription changed
      while the card was being built (`recheck`) -> Telegram refused.

    `signals` is `trackprefs.signals(...)` for a single wallet's trade: the
    categories it belongs to (buy, new position, heavy DCA, large change,
    sell) with the dollars each is measured by. Each recipient's own ticked
    categories and USD bars (`alerts_on`, `thresholds`, riding on the
    recipient from `personal.recipients`) decide; a category nobody ticked
    never sends. Without `signals` (a cluster) the room's bars decide, as
    they always did.

    `recipients` come from personal.recipients(), which has already dropped
    anybody whose alerts were switched on after the event happened.
    """
    left = store.muted()
    if left or not TELEGRAM_TOKEN:
        return []
    body = text.rstrip()
    landed = []
    for r in recipients:
        to = r["deliver_to"]
        sub = f"{r['chat_id']}:{r['user_id']}"
        common = dict(entity=wallet or mint, user_id=r["user_id"],
                      subscription=sub, version=r.get("v"))
        if not alertprefs.awake({to: None}):
            db.notify_skip(to, event_id, kind, "paused", **common)
            continue
        fired: list[str] = []
        if signals is not None:
            fired, why = trackprefs.significant(
                r["chat_id"], signals, r.get("alerts_on"),
                r.get("thresholds"), side=(leg or {}).get("side") or kind)
            if not fired:
                db.notify_skip(to, event_id, kind, why, **common)
                continue
        elif not trackprefs.passes(r["chat_id"], leg, cluster_n, cluster_usd):
            db.notify_skip(to, event_id, kind, "below this chat's threshold",
                           **common)
            continue
        nid = db.notify_claim(to, event_id, kind, **common)
        if not nid:
            continue                     # the same event already reached them
        if recheck is not None and not recheck(r):
            db.notify_suppressed(nid, "tracking or alerts changed before send")
            continue
        name = html.escape(r.get("name") or "")
        # A group list alerts the group now (.176), so "your" is wrong there:
        # the room reads it. Named for where it was tracked instead.
        what = ("your tracked wallet" if r["chat_id"] == r["user_id"]
                else "tracked in this group")
        if kind in CROWD_KINDS:
            # A confluence names every member on its own rows. The header
            # used to carry ONE member's nickname, which read as if the
            # whole card were about that wallet.
            name = ""
            what = ("your tracked wallets" if r["chat_id"] == r["user_id"]
                    else "tracked in this group")
        head = (f"👤 <b>{name}</b> · {what}"
                if name else f"👤 <i>{what[0].upper() + what[1:]}</i>")
        # Which of the categories THIS recipient ticked made it worth a
        # message, beyond the trade itself (the headline already says BUY or
        # SELL): "🆕 new position", "heavy DCA: 4th buy in 7d".
        notes = [str(signals[k].get("note")) for k in fired
                 if signals and (signals.get(k) or {}).get("note")]
        if notes:
            head += " · " + html.escape(" · ".join(notes))
        try:
            resp = await client.post(API.format(TELEGRAM_TOKEN), timeout=20, json={
                "chat_id": to, "text": with_header(body, head),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": {"inline_keyboard":
                                 enrich.links(mint) + _track_row(to, mint)}})
            if resp.status_code == 200:
                db.notify_sent(nid)
                landed.append((to, (resp.json().get("result") or {})
                               .get("message_id")))
            else:
                db.notify_suppressed(nid, f"telegram {resp.status_code}: "
                                          f"{resp.text[:120]}")
        except Exception as e:
            db.notify_suppressed(nid, f"{type(e).__name__}")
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

    `usd` is SOL times the SOL price, so when the SOL price could not be read
    it arrives as 0 -- and "$0" there is a claim about a real trade the data
    does not support. The SOL figure is the measured one; say it, and that
    the dollar value is what is missing.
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
    """WHY IT MATTERS for a tracked wallet: what RayTrack has recorded of it.

    Three different statements, never merged: the record could not be read;
    RayTrack has no trade on record (which is not "no history" -- nothing
    before tracking is read); or the measured record, with its denominators.
    """
    if rec is None:
        return ["📒 <i>Its RayTrack record could not be read just now — not "
                "the same as having none.</i>"]
    if not rec.get("trades"):
        return ["📒 <i>RayTrack has no trade on record for it yet — its "
                "history before tracking is not read.</i>"]
    bits = [f"{rec['trades']} trade{'' if rec['trades'] == 1 else 's'}"]
    if rec.get("tokens"):
        bits.append(f"{rec['tokens']} token{'' if rec['tokens'] == 1 else 's'}")
    if rec.get("realised_usd") is not None:
        r = rec["realised_usd"]
        bits.append(f"realised <b>{'+' if r >= 0 else '−'}{fmt_usd(abs(r))}</b>")
    if rec.get("win_rate") is not None:
        bits.append(f"{rec['win_rate']:.0f}% wins of {rec['graded_sells']} "
                    "graded sells")
    return ["📒 <b>RayTrack record</b> — " + " · ".join(bits)]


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


def _verdict_head(verdict: dict | None, event: str, esym: str) -> str | None:
    """`🟢 <b>PROVEN WALLET BUY</b> · <b>$SYM</b>` when the verdict earns a
    name, else None. A tracked wallet carries no dormancy badge, so DORMANT
    here is the stored characteristic: the wallet was quiet against its own
    rhythm when last assessed, and this trade is it waking."""
    dormant = "DORMANT" in ((verdict or {}).get("characteristics") or [])
    named = verdict_name(verdict, dormant=dormant, event=event)
    if not named:
        return None
    icon = "🟢" if event == "BUY" else "🔴"
    return f"{icon} <b>{html.escape(named)}</b> · <b>{esym}</b>"


def _verdict_rows(verdict: dict | None, action: str,
                  dormant_action: str | None = None) -> list[str]:
    # Dormancy is said only of an entry (the caller passes `dormant_action`
    # for those alone), matching the headline verdict_name gives a sell.
    dormant = dormant_action is not None and "DORMANT" in (
        (verdict or {}).get("characteristics") or [])
    return verdict_glance(verdict, dormant=dormant,
                          action=dormant_action if dormant else action)


def _quoted_titled(title: str, rows: list[str]) -> str:
    rows = [r for r in rows if r]
    return _quoted([title] + rows) if rows else ""


def buy_card(wallet: str, tok: dict, sol: float, usd: float, qty: float,
             venue: str, pos: dict, held: float, seen_ts: int | None,
             sol_px: float, record: dict | None | bool = False,
             verdict: dict | None | bool = False) -> str:
    """A tracked wallet's buy, in the order a reader needs it (§46):
    WHAT HAPPENED (one headline: bought, which token, how much), WHO, TOKEN,
    the ACTION and SIZE with its entry MC, the CONTEXT (market, what it holds
    now) and WHY IT MATTERS (its RayTrack record, from the ledger).

    `alerts.deliver` puts the recipient's header ("👤 Name · your tracked
    wallet") under the headline, never above it, so the event is the first
    thing on the screen. Ends with `fit()` at ALERT_CAP, leaving the header
    and the notice room. `record` is `ledger_record(wallet)`; left out, it is
    read here. `verdict` is `stored_verdict(wallet)`, likewise: a GOOD one
    names the headline and opens WHY IT MATTERS, anything else changes
    nothing.
    """
    sym = _ticker(tok.get("symbol"))
    esym = html.escape(sym)
    price = (usd / qty) if qty else tok.get("price_usd") or 0
    mc = _mc_at(price, tok)
    head = (f"🟢 <b>BUY {esym}</b> · {_paid(usd, sol)}"
            + (f" · {html.escape(venue)}" if venue else ""))
    action = (f"Bought <b>{fmt_qty(qty)}</b> {esym} for {_paid(usd, sol)}"
              + (f" at <b>{fmt_usd(mc)}</b> entry MC" if mc
                 else f" at {fmt_price(price)}" if price
                 else " <i>· entry MC unavailable</i>"))
    box = []
    mkt = _market(tok, seen_ts)
    if mkt:
        box.append(mkt[:1].upper() + mkt[1:])
    # Holdings come from chain; cost basis only from trades we have watched.
    if held > 0:
        line = f"Holds <b>{fmt_qty(held)}</b> {esym}"
        if tok.get("supply"):
            line += f" ({100 * held / tok['supply']:.2f}% of supply)"
        if tok.get("price_usd"):
            line += f" · worth {fmt_usd(held * tok['price_usd'])}"
        box.append(line)
        if pos.get("buys", 0) > 1 and pos.get("avg_cost_sol") and sol_px:
            avg_usd = pos["avg_cost_sol"] * sol_px
            delta = ((price / avg_usd - 1) * 100) if avg_usd else 0
            box.append(f"Avg {fmt_price(avg_usd)} over {pos['buys']} buys "
                       f"({delta:+.1f}%) <i>watched only</i>")
    rec = ledger_record(wallet) if record is False else record
    v = stored_verdict(wallet) if verdict is False else verdict
    if named := _verdict_head(v, "BUY", esym):
        head = (f"{named} · {_paid(usd, sol)}"
                + (f" · {html.escape(venue)}" if venue else ""))
    why = (_verdict_rows(v, f"bought {sym}", f"woke and bought {sym}")
           + record_rows(rec))
    # WHO with its quality on every card (§47): a wallet with no stored
    # verdict reads "not assessed" -- never "unproven", which is a verdict.
    out = [head,
           f"👤 <b>Buyer</b>  {_named(wallet)}<code>{wallet}</code> · "
           f"{who_tag(None, v)}",
           f"🪙 <b>CA</b>  <code>{tok['mint']}</code>",
           action,
           _quoted(box),
           _quoted_titled("💡 <b>WHY IT MATTERS</b>", why)]
    return fit([x for x in out if x], cap=ALERT_CAP)


def sell_card(wallet: str, tok: dict, sol: float, usd: float, qty: float,
              venue: str, pos: dict, held: float, seen_ts: int | None,
              sol_px: float, record: dict | None | bool = False,
              verdict: dict | None | bool = False) -> str:
    """A tracked wallet's sell, in the same order as the buy: WHAT HAPPENED,
    WHO, TOKEN, ACTION and SIZE at the exit MC, CONTEXT (its P&L on the
    position RayTrack watched it open, what it still holds, the market) and
    WHY IT MATTERS (its RayTrack record). USD first; a P&L whose dollar value
    cannot be read says so rather than printing $0."""
    sym = _ticker(tok.get("symbol"))
    esym = html.escape(sym)
    price = (usd / qty) if qty else tok.get("price_usd") or 0
    mc = _mc_at(price, tok)
    head = (f"🔴 <b>SELL {esym}</b> · {_paid(usd, sol)}"
            + (f" · {html.escape(venue)}" if venue else ""))
    action = (f"Sold <b>{fmt_qty(qty)}</b> {esym} for {_paid(usd, sol)}"
              + (f" at <b>{fmt_usd(mc)}</b> exit MC" if mc
                 else f" at {fmt_price(price)}" if price
                 else " <i>· exit MC unavailable</i>"))
    box = []
    # Only claim a P&L when we actually watched the buy that opened it.
    if pos.get("buy_qty", 0) > 0:
        sold_pct = min(100.0, pos.get("sold_pct", 0))
        realized = pos.get("realized_sol", 0)
        cost = pos["avg_cost_sol"] * min(pos["sell_qty"], pos["buy_qty"])
        pct = (realized / cost * 100) if cost else 0
        icon = "🟩" if realized >= 0 else "🟥"
        pnl = (f"<b>{'+' if realized >= 0 else '−'}"
               f"{fmt_usd(abs(realized * sol_px))}</b> "
               f"({realized:+.3g} SOL, {pct:+.1f}%)" if sol_px
               else f"<b>{realized:+.3g} SOL</b> ({pct:+.1f}%) "
                    "<i>· USD price unavailable</i>")
        box += [f"📉 Sold <b>{sold_pct:.0f}%</b> of the watched position",
                f"{icon} P&amp;L {pnl}"]
        if held > 0:
            box.append(f"Still holds {fmt_qty(held)} {esym}")
    elif held > 0:
        box += [f"Still holds {fmt_qty(held)} {esym}",
                "<i>bought before tracking — no cost basis</i>"]
    else:
        box.append("📉 Position closed <i>(opened before tracking)</i>")
    mkt = _market(tok, seen_ts)
    if mkt:
        box.append(mkt[:1].upper() + mkt[1:])
    rec = ledger_record(wallet) if record is False else record
    # A sell is never "GOOD DORMANT": verdict_name keeps that for an entry.
    v = stored_verdict(wallet) if verdict is False else verdict
    if named := _verdict_head(v, "SELL", esym):
        head = (f"{named} · {_paid(usd, sol)}"
                + (f" · {html.escape(venue)}" if venue else ""))
    why = _verdict_rows(v, f"sold {sym}") + record_rows(rec)
    out = [head,
           f"👤 <b>Seller</b>  {_named(wallet)}<code>{wallet}</code> · "
           f"{who_tag(None, v, entry=False)}",
           f"🪙 <b>CA</b>  <code>{tok['mint']}</code>",
           action,
           _quoted(box),
           _quoted_titled("💡 <b>WHY IT MATTERS</b>", why)]
    return fit([x for x in out if x], cap=ALERT_CAP)


#: The alert kinds that are about SEVERAL tracked wallets at once
#: (`services/confluence`). `deliver` gives them a plural header.
CROWD_KINDS = ("confluence", "distribution")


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
    count and the MC, then WHO -- one row per counted wallet: its name, the
    quality its stored verdict earns ("not assessed" when it has none, never
    "unproven"), its USD, its trade count, and how long ago; a distribution
    row adds the share of its recorded bag sold, a QUANTITY ratio -- then
    SIZE (combined USD, trades, the window the trades actually span), the
    CA, and WHY, naming the independent count. Wallets linked by funding
    are marked 🔗 and counted once. An unpriced wallet is listed as
    unpriced, never as $0, and does not count.

    `names` {address: label} are the canonical nicknames plus the
    delivering room's own list names, chosen by the caller: a DM nickname
    must never print in a group. `verdicts` is ONE
    `data.wallet_verdicts.for_alert` read. Ends with `fit()`.
    """
    sell = conf.get("side") == "sell"
    sym = html.escape(_ticker(tok.get("symbol")))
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
    for i, m in enumerate(members[:8], 1):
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
    if n > 8:
        rows.append(f"<i>…and {n - 8} more</i>")
    for m in (conf.get("unpriced") or [])[:3]:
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
               f"their {sym} inside one window, each at least {floor} out. "
               "A warning, not advice.")
    else:
        why = (f"💡 <b>Why:</b> {ind} independently tracked wallets are "
               f"increasing exposure to {sym}, each at least {floor} in.")
    out = [head, count, _quoted(rows), size,
           f"🪙 <b>CA</b>  <code>{html.escape(tok.get('mint') or conf.get('token') or '')}</code>",
           why]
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
    out.append(_quoted_fold(["📋 <b>Wallets</b> <i>· tap to copy</i>"]
                            + [f"<code>{m['wallet']}</code>"
                               for m in members[:12]]))
    return fit([x for x in out if x], cap=ALERT_CAP)


NL = chr(10)


def _quoted_fold(rows: list[str]) -> str:
    return "<blockquote expandable>" + NL.join(rows) + "</blockquote>"


def followup_card(f: dict, tok: dict, sol_px: float) -> str:
    """Posted as a reply to the original alert, one hour later."""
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
            line.append(f"{fmt_usd(tok['mcap'])} mc")
        return (head + '\n\n' + " · ".join(line) + '\n\n'
                + "<i>No price was recorded when this was alerted, so there is "
                  "nothing to compare it against.</i>")
    if not p1:
        return (head + '\n\n' + "<i>Could not get a price just now — both "
                "indexes declined. The token is fine; the lookup was not.</i>")
    pct = (p1 / p0 - 1) * 100
    icon = "🟩" if pct >= 0 else "🟥"
    verdict = ("mooned" if pct >= 100 else "up" if pct >= 5 else
               "flat" if pct > -5 else "down" if pct > -50 else "rugged")
    out = [f"⏱ <b>{mins}m later</b>  ·  <b>{sym}</b>  {icon} <b>{pct:+.1f}%</b>", "",
           f"then  {fmt_price(p0)}", f"now   {fmt_price(p1)}"]
    if f.get("mcap0") and tok.get("mcap"):
        out.append(f"MC    {fmt_usd(f['mcap0'])} → {fmt_usd(tok['mcap'])}")
    if f.get("sol_spent"):
        pnl = f["sol_spent"] * (pct / 100)
        # USD first, like every other card; without a SOL price the dollar
        # figure is unknown and says so, never "$0".
        out += ["", (f"following that buy: <b>{'+' if pnl >= 0 else '−'}"
                     f"{fmt_usd(abs(pnl * sol_px))}</b> ({pnl:+.3g} SOL) on "
                     f"{f['sol_spent']:.3g} SOL" if sol_px else
                     f"following that buy: <b>{pnl:+.3g} SOL</b> on "
                     f"{f['sol_spent']:.3g} SOL <i>· USD price unavailable</i>")]
    out += ["", f"<i>{verdict}</i>"]
    return fit(out)


def _track_row(chat_id: int, mint: str) -> list:
    """One button under an alert: set alerts for this token, in this room.

    Wrapped and swallowed. An unreadable store costs the card a button, never
    the card -- an alert that failed to send because a footer could not be
    built would be the worst possible trade.

    Solana in practice, because this is the legacy tracked-wallet path, but the
    chain is named rather than assumed so the callback stays correct if it ever
    reaches another one.
    """
    try:
        from audit import render as _render
        from services import tracking_service as _ts
        state = _ts.get(chat_id, "solana", mint)
        return _render.track_keyboard("solana", mint, state)["inline_keyboard"]
    except Exception:
        return []

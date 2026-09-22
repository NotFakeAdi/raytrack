"""Telegram message formatting and delivery.

Formatting rules learned from live use:
  * Full addresses only. Telegram copies whatever is inside <code>, so a
    shortened address there copies the ellipsis, not the wallet.
  * Plain language over jargon -- "123 trades", not "123 closed".
  * Each address sits alone on its line so tapping it copies cleanly.
  * Say where a number comes from. Holdings are read from chain; cost basis
    is only what this bot has watched, and is labelled as such.
"""
import html, math, sys, time, httpx
from config import TELEGRAM_TOKEN, CHAT_IDS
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
    """Memecoin prices run to 1e-9; never render them as '$0.'."""
    if not v:
        return "$0"
    neg = "-" if v < 0 else ""
    v = abs(v)
    if v >= 1_000_000:
        return f"{neg}${v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"{neg}${v / 1_000:.1f}K"
    if v >= 1:
        return f"{neg}${v:,.2f}".rstrip("0").rstrip(".")
    if v >= 0.01:
        return f"{neg}${v:.4f}".rstrip("0")
    dp = min(12, abs(int(math.floor(math.log10(v)))) + 3)
    return f"{neg}${v:.{dp}f}".rstrip("0")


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
        bits.append(f"now {fmt_usd(tok['price_usd'])}")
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
               cluster_n: int = 0, cluster_sol: float = 0.0) -> list[tuple[int, int]]:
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
               if trackprefs.passes(c, leg, cluster_n, cluster_sol)]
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


async def deliver(client: httpx.AsyncClient, text: str, mint: str,
                  recipients: list[dict], *, event_id: str, kind: str,
                  wallet: str | None = None, leg: dict | None = None,
                  cluster_n: int = 0, cluster_sol: float = 0.0,
                  recheck=None) -> list[tuple[int, int]]:
    """Send a tracked-wallet alert to exactly the people who asked for it.

    Every recipient goes through the same gate, in this order, and every
    decision lands in the notification ledger (db.notifications), so "why did
    this send?" and "why did that not?" both have an answer:

      paused -> below this chat's threshold -> already sent (dedup on
      event_id) -> subscription changed while the card was being built
      (`recheck`) -> Telegram refused.

    `recipients` come from personal.recipients(), which has already dropped
    anybody whose alerts were switched on after the event happened.
    """
    left = store.muted()
    if left or not TELEGRAM_TOKEN:
        return []
    body = text.rstrip() + "\n\n" + TESTING_NOTICE
    landed = []
    for r in recipients:
        to = r["deliver_to"]
        sub = f"{r['chat_id']}:{r['user_id']}"
        common = dict(entity=wallet or mint, user_id=r["user_id"],
                      subscription=sub, version=r.get("v"))
        if not alertprefs.awake({to: None}):
            db.notify_skip(to, event_id, kind, "paused", **common)
            continue
        if not trackprefs.passes(r["chat_id"], leg, cluster_n, cluster_sol):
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
        head = (f"👤 <b>{name}</b> · {what}\n"
                if name else f"👤 <i>{what[0].upper() + what[1:]}</i>\n")
        try:
            resp = await client.post(API.format(TELEGRAM_TOKEN), timeout=20, json={
                "chat_id": to, "text": head + body, "parse_mode": "HTML",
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


def _quoted(rows: list[str]) -> str:
    rows = [r for r in rows if r]
    return ("<blockquote>" + "\n".join(rows) + "</blockquote>") if rows else ""


def buy_card(wallet: str, tok: dict, sol: float, usd: float, qty: float,
             venue: str, pos: dict, held: float, seen_ts: int | None,
             sol_px: float) -> str:
    """A tracked wallet's buy, event first (.190, the hardening brief's rule:
    who, which token, what, how much, at what MC -- before anything else).
    The trade is one line with its ENTRY MC (the trade's own price times the
    supply); the position and what the wallet has done here sit in one quote
    under the addresses."""
    sym = html.escape(tok["symbol"])
    price = (usd / qty) if qty else tok.get("price_usd") or 0
    mc = _mc_at(price, tok)
    head = f"🟢 <b>BUY · ${sym}</b>" + (f" · {html.escape(venue)}" if venue else "")
    event = (f"<b>{sol:.3g} SOL</b> ({fmt_usd(usd)}) → <b>{fmt_qty(qty)}</b> {sym}"
             + (f" at <b>{fmt_usd(mc)}</b> entry MC" if mc else f" at {fmt_usd(price)}"))
    box = []
    mkt = _market(tok, seen_ts)
    if mkt:
        box.append(mkt[:1].upper() + mkt[1:])
    # Holdings come from chain; cost basis only from trades we have watched.
    if held > 0:
        line = f"Holds <b>{fmt_qty(held)}</b> {sym}"
        if tok.get("supply"):
            line += f" ({100 * held / tok['supply']:.2f}% of supply)"
        if tok.get("price_usd"):
            line += f" · worth {fmt_usd(held * tok['price_usd'])}"
        box.append(line)
        if pos.get("buys", 0) > 1 and pos.get("avg_cost_sol"):
            avg_usd = pos["avg_cost_sol"] * sol_px
            delta = ((price / avg_usd - 1) * 100) if avg_usd else 0
            box.append(f"Avg {fmt_usd(avg_usd)} over {pos['buys']} buys "
                       f"({delta:+.1f}%) <i>watched only</i>")
    stats = stats_line(store.get(wallet) or {})
    if stats:
        box.append(f"<i>{stats}</i>")
    out = [head, event, f"👤 <b>Buyer</b>  <code>{wallet}</code>",
           f"🪙 <b>CA</b>  <code>{tok['mint']}</code>", _quoted(box)]
    return "\n".join(x for x in out if x)


def sell_card(wallet: str, tok: dict, sol: float, usd: float, qty: float,
              venue: str, pos: dict, held: float, seen_ts: int | None,
              sol_px: float) -> str:
    """A tracked wallet's sell, event first: what it sold, for how much, at
    what MC, then its P&L on the position RayTrack watched it open."""
    sym = html.escape(tok["symbol"])
    price = (usd / qty) if qty else tok.get("price_usd") or 0
    mc = _mc_at(price, tok)
    head = f"🔴 <b>SELL · ${sym}</b>" + (f" · {html.escape(venue)}" if venue else "")
    event = (f"<b>{fmt_qty(qty)}</b> {sym} ({fmt_usd(usd)}) → <b>{sol:.3g} SOL</b>"
             + (f" at <b>{fmt_usd(mc)}</b> exit MC" if mc else f" at {fmt_usd(price)}"))
    box = []
    # Only claim a P&L when we actually watched the buy that opened it.
    if pos.get("buy_qty", 0) > 0:
        sold_pct = min(100.0, pos.get("sold_pct", 0))
        realized = pos.get("realized_sol", 0)
        cost = pos["avg_cost_sol"] * min(pos["sell_qty"], pos["buy_qty"])
        pct = (realized / cost * 100) if cost else 0
        icon = "🟩" if realized >= 0 else "🟥"
        box += [f"📉 Sold <b>{sold_pct:.0f}%</b> of watched position",
                f"{icon} P&amp;L <b>{realized:+.3g} SOL</b> "
                f"({fmt_usd(realized * sol_px)}, {pct:+.1f}%)"]
        if held > 0:
            box.append(f"Still holds {fmt_qty(held)} {sym}")
    elif held > 0:
        box += [f"Still holds {fmt_qty(held)} {sym}",
                "<i>bought before tracking — no cost basis</i>"]
    else:
        box.append("📉 Position closed <i>(opened before tracking)</i>")
    mkt = _market(tok, seen_ts)
    if mkt:
        box.append(mkt[:1].upper() + mkt[1:])
    out = [head, event, f"👤 <b>Seller</b>  <code>{wallet}</code>",
           f"🪙 <b>CA</b>  <code>{tok['mint']}</code>", _quoted(box)]
    return "\n".join(x for x in out if x)


def cluster(members: list[dict], tok: dict, sol_px: float,
            escalated: bool = False, seen_ts: int | None = None,
            intel: dict | None = None) -> str:
    """Several tracked wallets buying one token, event first (.190): how
    many, how much, over how long, at what MC; then each buyer as one row.
    No tier letters -- these are wallets somebody chose to hear about, and
    "ABB" beside them read as the bot's rating of that choice. Each buyer is
    a short link; the full addresses fold at the foot, tap to copy."""
    sym = html.escape(tok["symbol"])
    n = len(members)
    total = sum(m["sol"] for m in members)
    span = max(1, int((time.time() - min(m["ts"] for m in members)) / 60))
    head = "🔥🔥 <b>CONVICTION ESCALATED" if escalated else "🔥 <b>CONVICTION"
    out = [f"{head} · {n} wallets · ${sym}</b>",
           f"<b>{total:.3g} SOL</b> ({fmt_usd(total * sol_px)}) in <b>{span}m</b>"
           + (f" at <b>{fmt_usd(tok['mcap'])}</b> MC" if tok.get("mcap") else "")]
    rows = []
    for i, m in enumerate(members[:8], 1):
        a = m["wallet"]
        rows.append(f"{i}. <b>{m['sol']:.3g} SOL</b> ({fmt_usd(m['sol'] * sol_px)}) · "
                    f"{_ago(m['ts'])} · "
                    f'<a href="https://gmgn.ai/sol/address/{a}">{a[:6]}…{a[-4:]}</a>')
    if n > 8:
        rows.append(f"<i>…and {n - 8} more</i>")
    out.append(_quoted(["👥 <b>BUYERS</b>"] + rows))
    intel_rows = [x for x in _cluster_intel_block(intel) if x]
    if intel_rows:
        out.append(_quoted(intel_rows))
    mkt = _market(tok, seen_ts)
    out.append(f"🪙 <b>CA</b>  <code>{tok['mint']}</code>")
    if mkt:
        out.append(f"<i>{mkt[:1].upper() + mkt[1:]}</i>")
    out.append(_quoted_fold(["📋 <b>Wallets</b> <i>· tap to copy</i>"]
                            + [f"<code>{m['wallet']}</code>" for m in members[:12]]))
    return NL.join(x for x in out if x)


NL = chr(10)


def _quoted_fold(rows: list[str]) -> str:
    return "<blockquote expandable>" + NL.join(rows) + "</blockquote>"


def _cluster_intel_block(intel: dict | None) -> list[str]:
    """The aggregate score over the wallets, and how independent they are.

    Renders nothing at all without an `intel` payload, so a cluster card with
    no intelligence is byte-identical to the one this bot has always sent.

    Two numbers a reader cannot get from the wallet list underneath: how many
    of the wallets could actually be scored, and how many of them the store
    already links to each other. Six wallets that funded one another are not
    six opinions, and a card that presents them as consensus is the most
    misleading thing this alert could do.
    """
    if not intel:
        return []
    agg = intel.get("aggregate") or {}
    out = []
    if agg.get("score") is not None:
        out += ["", f"🧠  <b>EVENT {agg['score']:.0f}/100</b> "
                    f"· <i>{html.escape(agg.get('band') or '')}</i> "
                    f"· strongest wallet {agg.get('strongest'):.0f}"]
        # The denominator, always. Wallets that could not be scored contributed
        # to the alert and to nothing in that number.
        if agg.get("unscored"):
            out.append(f"<i>{agg.get('evidence')} — "
                       f"{agg['unscored']} had too little history to score</i>")
        if agg.get("wallet_quality_mean") is not None:
            out.append(f"<i>Wallet quality {agg['wallet_quality_mean']:.0f}/100 "
                       f"over {agg.get('wallet_quality_scored')} profiled</i>")
    elif agg.get("reason"):
        out += ["", f"<i>{html.escape(agg['reason'])}</i>"]

    rel = intel.get("related") or {}
    if rel.get("note"):
        # Never a claim of common ownership. It says these are fewer
        # independent opinions than wallets, which is what the evidence
        # supports and all it supports.
        out.append(f"⚠️ <i>{html.escape(rel['note'])}</i>")
    return out


def followup_card(f: dict, tok: dict, sol_px: float) -> str:
    """Posted as a reply to the original alert, one hour later."""
    sym = html.escape(tok.get("symbol") or f.get("symbol") or "?")
    p0 = f.get("price0") or 0
    p1 = tok.get("price_usd") or 0
    mins = int((time.time() - f["created_ts"]) / 60)
    # Two different gaps, and only one of them means "no price". Reporting
    # both as "price unavailable" threw away a figure that was in hand: a
    # token can be priced now and simply have had no price recorded when it
    # was alerted on.
    head = f"⏱ <b>{_span(time.time() - f['created_ts'])} later</b> · <b>${sym}</b>"
    if p1 and not p0:
        line = [f"now {fmt_usd(p1)}"]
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
    out = [f"⏱ <b>{mins}m later</b>  ·  <b>${sym}</b>  {icon} <b>{pct:+.1f}%</b>", "",
           f"then  {fmt_usd(p0)}", f"now   {fmt_usd(p1)}"]
    if f.get("mcap0") and tok.get("mcap"):
        out.append(f"MC    {fmt_usd(f['mcap0'])} → {fmt_usd(tok['mcap'])}")
    if f.get("sol_spent"):
        pnl = f["sol_spent"] * (pct / 100)
        out += ["", f"following that buy: <b>{pnl:+.3g} SOL</b> "
                    f"({fmt_usd(pnl * sol_px)}) on {f['sol_spent']:.3g} SOL"]
    out += ["", f"<i>{verdict}</i>"]
    return "\n".join(out)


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

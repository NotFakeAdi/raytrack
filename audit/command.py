"""The /scan command, bridged into RayTrack's existing command router.

Kept out of commands.py so the audit code stays in one directory: commands.py
owns tracking, this owns scanning, and the router just dispatches.

One scan at a time for the whole bot. Not a nicety — the GMGN throttle is per
process, so two concurrent scans double the request rate and earn an IP ban that
outlives the scan that caused it. Serialising is also honest to the user: a scan
takes minutes, and "you are second in line" is better information than a bar
that has silently stopped because something else is spending the credits.
"""
import asyncio
import json
import time
import re as _re

import httpx

import config

from .render import check_keyboard, full_list, progress, summary, wallet, wallet_check
from .render import esc, price_card, price_keyboard, watch_ask_custom, watch_started
from .render import _holder_row, holder_card, holder_keyboard
from .render import watch_already, watch_already_keyboard
from .render import watch_offer, watch_offer_keyboard
from .render import watch_started_keyboard
from .render import watch_list_confirm, watch_list_stopped
from .render import scan_busy, scan_busy_keyboard, scan_cancelled
from .render import dormant_picker, dormant_card
from .render import wallet_chain_ask, wallet_chain_keyboard
from . import chains
from . import evm as _evm
from . import chains as _chains
from .market import jupiter_holders, market_for
from .quote import quote
from . import chart
from .scan import run_scan
from .scan_evm import run_scan_evm
from . import watch
from .wallet import check_wallet, check_wallet_evm

_queue_lock = asyncio.Lock()
_waiting = 0
_running_for: int | None = None

# Chats with a scan in flight, and the task running it. Marked before the first
# await rather than inside the queue lock: a scan takes minutes, and two
# commands arriving in that window both got past a check that only set the flag
# once the lock was won.
#
# It holds the task, not just the chat id, because "one at a time" is only a
# fair rule if there is a way to end the one. Reported live: a scan stalled on
# a flaky explorer, and every retry for the next several minutes answered "You
# already have a scan running" with nothing the reader could do about it.
_active: dict[int, dict] = {}

# Scans currently running, so a shutdown can tell them what happened. A redeploy
# kills the process mid-scan and the progress message simply stops updating,
# which is indistinguishable from a hang — and the whole reason two scans looked
# "stuck" was a deploy landing a minute after each one started.
_inflight: dict[int, dict] = {}

# ...and mirrored to disk, because the graceful path is not the only one. A
# crash, an OOM kill or a hard redeploy takes the process without running any
# shutdown hook, and the frozen progress message outlives it. Persisting the
# record means the next boot can find those scans and say what happened, which
# an in-memory set can never do.
_INFLIGHT_FILE = config.DATA_DIR / "inflight-scans.json"


def _write_inflight() -> None:
    try:
        with open(_INFLIGHT_FILE, "w", encoding="utf-8") as f:
            json.dump({str(k): {"mid": v["mid"], "mint": v["mint"], "at": v["at"]}
                       for k, v in _inflight.items()}, f)
    except Exception:
        pass  # never fail a scan over bookkeeping

# Finished scans, held against a short id so a button can reach them. A Telegram
# callback carries 64 bytes and a Solana address alone is 44, so results cannot
# travel in the button — and rescanning per tap is unthinkable at minutes each.
_scans: dict[str, dict] = {}
SCAN_TTL = 3600

# A cold scan is two to three minutes. Past this the message says so out loud,
# because a progress bar that has not moved is indistinguishable from a bot that
# has died, and the honest answer is "still going, here is how long".
WARN_AFTER = 180
# And a ceiling, so a scan that has genuinely hung fails loudly instead of
# leaving a progress message on screen forever. Generous: the slowest real scan
# measured was a little over three minutes.
HARD_TIMEOUT = 600


def keep(result: dict) -> str:
    import secrets
    sid = secrets.token_hex(3)
    _scans[sid] = {"result": result, "at": time.time()}
    for k, v in list(_scans.items()):
        if time.time() - v["at"] > SCAN_TTL:
            _scans.pop(k, None)
    return sid


def get_scan(sid: str) -> dict | None:
    entry = _scans.get(sid)
    return entry["result"] if entry else None


def latest_scan(ca: str) -> tuple[str, dict] | None:
    """The newest kept scan of this contract, for /bundle and /cluster.

    Scans are kept for SCAN_TTL; past that the deep dive asks for a new scan
    rather than describing holders from an hour ago as if they were now.
    """
    key = (ca or "").lower()
    best = None
    for sid, v in _scans.items():
        mint = ((v.get("result") or {}).get("token") or {}).get("mint") or ""
        if mint.lower() == key and time.time() - v["at"] <= SCAN_TTL:
            if best is None or v["at"] > best[2]:
                best = (sid, v["result"], v["at"])
    return (best[0], best[1]) if best else None


def coordination_keyboard(sid: str, which: str, i: int, total: int,
                          copy: str | None = None) -> dict:
    """Pager, the other deep dive, back -- and on a cluster a Copy funder
    button (Telegram's `copy_text`, .184): the address is a short link on the
    card, and copying it should not need the folded list."""
    rows = []
    if total > 1:
        rows.append([
            {"text": "‹ Prev", "callback_data": f"a:{which}:{sid}:{(i - 1) % total}"},
            {"text": f"{i + 1}/{total}", "callback_data": "a:noop"},
            {"text": "Next ›", "callback_data": f"a:{which}:{sid}:{(i + 1) % total}"},
        ])
    other = "K" if which == "B" else "B"
    if copy:
        rows.append([{"text": "📋 Copy funder", "copy_text": {"text": copy}}])
    rows.append([{"text": "🔗 Clusters" if other == "K" else "⚡ Bundles",
                  "callback_data": f"a:{other}:{sid}:0"},
                 {"text": "↩ Summary", "callback_data": f"a:s:{sid}"}])
    return {"inline_keyboard": rows}


def coordination_view(sid: str, result: dict, which: str, i: int = 0
                      ) -> tuple[str, dict]:
    from audit import coordination as _coord
    from audit.render import _coord_chain, _scan_chain, coordination_card
    c = _coord.summarize(result.get("holders") or [], _coord_chain(result),
                         deployer=(result.get("token") or {}).get("deployer"))
    rows = c.get("groups" if which == "B" else "cluster_rows") or []
    funder = None
    if which == "K" and rows:
        funder = rows[max(0, min(int(i), len(rows) - 1))].get("funder")
    # The chain rides on the token here because an EVM scan keeps it at
    # `result["chain"]`, not on its token: handed the bare token, the card
    # defaulted to Solana and linked a Base token's chart and wallets to
    # Solana pages.
    token = {**(result.get("token") or {}), "chain": _scan_chain(result)}
    return (coordination_card(c, token, which, i),
            coordination_keyboard(sid, which, i, len(rows), copy=funder))


def notable(result: dict) -> list[dict]:
    return [h for h in result["holders"] if h["notable"]]


def holder_view(result: dict, row: dict) -> dict:
    """One holder row as the deep dive (`render.wallet`) draws it.

    A holder row carries none of these three -- they live on the scan, not
    on the row -- so the card read them as missing: headed "HOLDER #3" over
    "On this token" for a scan of $HIGGS, linked an EVM holder to Solana
    pages, and printed "No cross-token record for this wallet" where GMGN
    was never asked (no key, unreachable, or a chain it does not cover).
    Plumbed from the result the pager already holds; nothing is read."""
    from audit.render import _scan_chain
    return {**row,
            "symbol": (result.get("token") or {}).get("symbol"),
            "chain": row.get("chain") or _scan_chain(result),
            "gmgnStatus": result.get("gmgnStatus")}


# The five groups worth a counter. The classifier still produces every other
# label and the cards still show them — this is only which buttons exist, and a
# row of fourteen was most of the message.
GROUPS = [
    ("whale", "Whales", ["whale"]),
    ("rich", "Rich", ["rich"]),
    ("exchange", "Exchange", ["exchange"]),
    ("fresh", "Fresh", ["fresh"]),
    # One button, not two: the seven and ten day tiers are a distinction for
    # tuning, not for deciding what to look at.
    ("dormant", "Dormant", ["dormant_7d", "dormant_10d"]),
]


def group_labels(key: str) -> list[str]:
    return next((labels for k, _, labels in GROUPS if k == key), [])


def tier_keyboard(result: dict, sid: str) -> dict:
    shown = notable(result)
    counts: dict[str, int] = {}
    for h in shown:
        for l in h["labels"]:
            counts[l] = counts.get(l, 0) + 1

    rows, row = [], []
    for key, name, labels in GROUPS:
        n = sum(counts.get(l, 0) for l in labels)
        if not n:
            continue
        row.append({"text": f"{name} {n}", "callback_data": f"a:t:{sid}:{key}:0"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "⚡ Bundles", "callback_data": f"a:B:{sid}:0"},
                 {"text": "🔗 Clusters", "callback_data": f"a:K:{sid}:0"}])
    rows.append([{"text": f"Page through all {len(shown)}", "callback_data": f"a:t:{sid}:all:0"}])
    rows.append([{"text": "📋 List them all at once", "callback_data": f"a:L:{sid}"}])
    # Telegram's own buttons for the two things everybody does next (.184):
    # open the chart, copy the address. A URL button and `copy_text` cost no
    # callback and no round trip to the bot.
    mint = (result.get("token") or {}).get("mint")
    if mint:
        from . import chains as _chains
        ch = _chains.get(_chain_of(result))
        rows.append([{"text": "📈 Chart", "url": ch.chart_url.format(mint)},
                     {"text": "📋 Copy CA", "copy_text": {"text": mint}}])
    return {"inline_keyboard": rows}


def wallet_keyboard(sid: str, tier: str, i: int, total: int, *,
                    details: bool = False) -> dict:
    rows = []
    if total > 1:
        rows.append([
            {"text": "‹ Prev", "callback_data": f"a:t:{sid}:{tier}:{(i - 1) % total}"},
            {"text": f"{i + 1}/{total}", "callback_data": "a:noop"},
            {"text": "Next ›", "callback_data": f"a:t:{sid}:{tier}:{(i + 1) % total}"},
        ])
    rows.append([
        {"text": "Overview" if details else "Details",
         "callback_data": f"a:{'t' if details else 'td'}:{sid}:{tier}:{i}"},
        {"text": "Summary", "callback_data": f"a:s:{sid}"},
    ])
    return {"inline_keyboard": rows}


def _reply_via(tg):
    """A `reply` of the shape run() expects, built from the raw sender.

    Callbacks arrive here with tg and nothing else, and a scan started from a
    button needs to post the same way one started from a command does.
    """
    async def reply(client, chat_id, text, reply_to=None, markup=None):
        payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                   "link_preview_options": {"is_disabled": True}}
        if reply_to:
            payload["reply_to_message_id"] = reply_to
            payload["allow_sending_without_reply"] = True
        if markup:
            payload["reply_markup"] = markup
        return await tg(client, "sendMessage", **payload)
    return reply


CAPTION_LIMIT = 1024      # Telegram's, on a photo caption


async def _photo(client: httpx.AsyncClient, chat_id: int, png: bytes, caption: str,
                 markup=None, reply_to=None, edit_mid: int | None = None) -> bool:
    """Send or replace a photo with the card as its caption.

    Multipart rather than the JSON path everything else uses, because the image
    is bytes we just drew rather than a URL Telegram can fetch. Returns whether
    it worked, so the caller can fall back to text -- an image that will not
    upload must not cost anybody the card.
    """
    import config
    url = f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/"
    files = {"photo": ("chart.png", png, "image/png")}
    try:
        if edit_mid:
            media = {"type": "photo", "media": "attach://photo",
                     "caption": caption, "parse_mode": "HTML"}
            data = {"chat_id": str(chat_id), "message_id": str(edit_mid),
                    "media": json.dumps(media)}
            if markup:
                data["reply_markup"] = json.dumps(markup)
            r = await client.post(url + "editMessageMedia", data=data, files=files,
                                  timeout=45)
        else:
            data = {"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"}
            if reply_to:
                data["reply_to_message_id"] = str(reply_to)
                data["allow_sending_without_reply"] = "true"
            if markup:
                data["reply_markup"] = json.dumps(markup)
            r = await client.post(url + "sendPhoto", data=data, files=files, timeout=45)
        ok = bool((r.json() or {}).get("ok"))
        if not ok:
            print("[photo]", r.status_code, r.text[:200])
        return ok
    except Exception as e:
        print("[photo]", type(e).__name__, e)
        return False


# A quote is three network round trips and a drawn image, and the same token
# gets asked about repeatedly in a busy chat -- somebody pastes it, somebody
# else runs /price, a third taps Refresh. Held briefly so the second and third
# are instant, and briefly enough that the price on the card is still the price.
async def _none():
    return None


QUOTE_TTL = 45.0
_quotes: dict[str, tuple] = {}


async def _quote_and_chart(client: httpx.AsyncClient, mint: str, fresh: bool = False):
    """The card's data and its picture, fetched together.

    Together rather than one after the other: the chart comes from
    GeckoTerminal and the quote from DexScreener and Helius, so waiting for one
    before starting the other spent a second of nobody's time usefully. The
    chart still needs the quote's market cap to anchor its scale, which is
    passed in after the fact rather than awaited for.
    """
    now = time.time()
    if not fresh:
        hit = _quotes.get(mint)
        if hit and now - hit[0] < QUOTE_TTL:
            return hit[1], hit[2]

    # The pool address is the only thing the chart needs that the quote also
    # needs, and it costs one fast call -- so it is fetched first and both
    # halves then run at once. Awaiting the quote before starting the chart
    # added its whole draw time to every card.
    market = await market_for(client, mint)
    q, png = await asyncio.gather(
        quote(client, mint, market=market),
        chart.render_market(client, market) if market else _none(),
    )
    # A count learned here is a point on the series /holders reads, so a token
    # somebody has looked at before can be asked about over any window later.
    try:
        import holders as _h
        got = ((q.get("holders") or {}).get("owners")
               or (q.get("market") or {}).get("holderCount"))
        if got and not (q.get("holders") or {}).get("capped"):
            _h.record(mint, got)
    except Exception:
        pass
    _quotes[mint] = (now, q, png)
    if len(_quotes) > 64:
        for old in sorted(_quotes, key=lambda k: _quotes[k][0])[:32]:
            del _quotes[old]
    return q, png


async def _holders_evm(client: httpx.AsyncClient, ca: str) -> dict | None:
    """The holder count on an EVM chain, in jupiter_holders' shape.

    With no windows, and that is the honest part. Blockscout reports the count
    as it is now and keeps no history; Jupiter, which does keep windows, covers
    Solana alone. So the movement lines are absent here rather than invented,
    and the card is already built to show a count with nothing to compare it
    against -- it does that on Solana whenever Jupiter's windows are missing.

    The local series written on the way past is what makes an arbitrary window
    answerable next time. That is the same mechanism the Solana path leans on,
    so an EVM token asked about twice a day apart can answer for that day.

    The count itself is exact and free: it arrives with the token metadata,
    where Solana has to page for it and reports a floor.
    """
    # The index first, the explorers after. Asking the index ALONE is what made
    # this answer "I could not read a holder count" for a token with 28,465 of
    # them: DexScreener was refusing every call at the time, and a holder count
    # needs no price at all.
    m = await market_for(client, ca) or {}
    on = await _evm.resolve_chain(client, ca, m)
    if not on or not on.is_evm:
        return None
    # A holder count comes off the explorer's token metadata. On a chain with
    # no explorer there is nothing to count with, and trying costs a failed
    # call to build the answer "no".
    if not on.can(_chains.HOLDERS):
        return None
    try:
        tok = await _evm.EvmChain(client, on).get_token(ca)
    except Exception:
        return None
    if not tok.get("holderCount"):
        return None
    return {"now": tok["holderCount"],
            "symbol": tok.get("symbol") or m.get("symbol"),
            # The chain resolved above, so the card links THIS chain's chart
            # (it hard-coded Solana for every token).
            "chain": on.key,
            "windows": []}


async def holder_report(client: httpx.AsyncClient, chat_id: int, mint: str,
                        asked: float | None, span: str | None, reply, tg,
                        reply_to=None) -> None:
    """/holders -- how many hold it, and which way that has been going.

    One call. Jupiter's own windows come back with it, and the count is written
    into the local series on the way past, which is what makes an arbitrary
    window answerable the next time somebody asks for one.
    """
    import holders as store_h

    if _evm.family_of(mint) == "evm":
        data = await _holders_evm(client, mint)
        if not data:
            await reply(client, chat_id,
                        "I could not read a holder count for that contract.\n\n"
                        "<i>Either no index knows which chain it trades on, or "
                        "the explorer would not answer just now — neither of "
                        "which means the token has no holders.</i>", reply_to)
            return
    else:
        data = await jupiter_holders(client, mint)
        if not data:
            await reply(client, chat_id,
                        "I could not read a holder count for that address.\n\n"
                        "<i>Jupiter has no record of it — a token minutes old, or "
                        "not a token at all.</i>", reply_to)
            return

    now = data["now"]
    # What the series held BEFORE this ask, read before this count is
    # written. Read after, a token's first ask found the row it had just
    # written -- "the oldest I have is 0s ago" -- and the honest "I have no
    # earlier record of it" could never print; a repeat inside MIN_GAP did
    # the same, because `record` overwrites the newest row with now.
    first_seen = store_h.oldest(mint)
    measured = store_h.at(mint, asked) if asked else None
    store_h.record(mint, now)

    rows = [_holder_row(w["label"], now, w["then"]) for w in data["windows"]]
    await reply(client, chat_id,
                holder_card(mint, data.get("symbol"), now, rows,
                            asked=asked, measured=measured, span=span,
                            first_seen=first_seen,
                            chain=data.get("chain")
                            or (None if _evm.family_of(mint) == "evm"
                                else "solana")),
                reply_to, holder_keyboard(mint))


async def quote_card(client: httpx.AsyncClient, chat_id: int, mint: str, reply, tg,
                     reply_to=None, edit_mid: int | None = None,
                     had_photo: bool = False, fresh: bool = False) -> None:
    """Fetch a quote and put it on screen, either as a new message or over the
    old one when this is a refresh.

    The chart is drawn alongside the quote rather than after it, so a token
    GeckoTerminal has no candles for costs nothing -- and the card still goes
    out, as text, exactly as it did before there were charts.
    """
    q, png = await _quote_and_chart(client, mint, fresh)
    text = price_card(q)
    kb = price_keyboard(mint, q.get("market")) if q.get("found") else None
    if png and len(text) <= CAPTION_LIMIT:
        if await _photo(client, chat_id, png, text, kb, reply_to,
                        edit_mid if had_photo else None):
            # A refresh that started as text cannot become a photo in place --
            # Telegram will not turn a text message into a media one -- so the
            # old message is cleared to a pointer rather than left as a stale
            # duplicate above the new card.
            if edit_mid and not had_photo:
                await _safe_edit(client, tg, chat_id, edit_mid,
                                 "<i>Refreshed below.</i>",
                                 markup={"inline_keyboard": []})
            return

    if edit_mid and had_photo:
        # It was a photo and now there is no image: replace the caption rather
        # than the text, which is a different Telegram method entirely.
        try:
            payload = {"chat_id": chat_id, "message_id": edit_mid, "caption": text,
                       "parse_mode": "HTML"}
            if kb:
                payload["reply_markup"] = kb
            await tg(client, "editMessageCaption", **payload)
            return
        except Exception:
            pass
    if edit_mid:
        await _safe_edit(client, tg, chat_id, edit_mid, text, markup=kb)
        return
    await reply(client, chat_id, text, reply_to, kb)


async def _record(result, *, mint, chat_id, user_id, who, began, ok=True,
                  error=None, mode: str = "both") -> None:
    """Hand a finished or failed scan to the global discovery ledger.

    Through a hook (`record_scan`), because audit/ imports no service. Run in
    a thread after the card is sent: recording is local reads and writes
    only -- the holders are the ones this scan already read -- so it spends
    no credit and must never delay the card or break the scan.
    """
    if record_scan is None:
        return
    w = who or {}
    identity = {"telegram_id": user_id, "username": w.get("username"),
                "name": w.get("name"), "chat_id": chat_id,
                "chat_type": w.get("chat_type")}
    chain = None
    if result is None and str(mint).startswith("0x"):
        # A failed scan has no result to say which chain it read. Whatever
        # is already in hand does -- the watch registry's entry (placed from
        # the index's reading) or a market row this scan or anything else
        # fetched (`watch.entry_chain`, `market.known_chain`, no call). With
        # neither it stays None: the ledger asks the store next (a finished
        # scan, an alert, a watch of the token -- `record_scan`), and only
        # then the labelled Base default. `_evm.chain_of` WAS that default
        # for every 0x scan, readings or not; the market cache alone missed
        # every token DexScreener did not answer for (the review: a failed
        # ASTEROID scan filed as Base beside its Ethereum run).
        chain = watch.entry_chain(mint, guess=False)
    try:
        await asyncio.to_thread(
            record_scan, result, source="TELEGRAM", identity=identity,
            duration_ms=int((time.time() - began) * 1000), ok=ok, error=error,
            chain=chain, token=None if result else mint,
            diff=(result or {}).get("diff"), mode=mode)
    except Exception as e:                                   # noqa: BLE001
        print("[scan ledger]", type(e).__name__, str(e)[:100])


def busy(chat_id: int) -> dict | None:
    """The scan already running in this chat, or None.

    Exposed so a caller can ASK BEFORE IT PAYS. `run()` refuses a second
    scan, and the Telegram path spent a daily scan before calling it -- so
    typing /scan while one was running cost one of the day's twenty and
    returned a refusal. The allowance is for scans that happen.
    """
    return _active.get(chat_id)


async def refuse_if_busy(client, chat_id: int, mint: str, reply, tg,
                         reply_to=None, top_n: int = 50) -> bool:
    """Show the busy card if a scan is running here. True if it refused.

    The same card `run()` shows, from the same place, so the two cannot
    drift -- the caller is only moving the check earlier, not making a
    second one.
    """
    running = busy(chat_id)
    if not running:
        return False
    await reply(client, chat_id,
                scan_busy(running.get("mint"), mint,
                          int(time.time() - (running.get("at") or 0))),
                reply_to, scan_busy_keyboard(mint, top_n))
    return True


async def run(client: httpx.AsyncClient, chat_id: int, mint: str, reply, tg,
              reply_to=None, top_n: int = 50, user_id=None,
              who: dict | None = None, view: str = "summary",
              mode: str = "both"):
    """Runs a scan and posts the result. `reply` and `tg` come from commands.py
    so all Telegram I/O stays in one place.

    `mode` (`/scan <CA> notable|both`): "both" -- the default, plain /scan
    exactly as before -- records the holders and asks for the top-traders
    walk; "notable" records the holders only, and the card carries no
    top-traders line. (A traders-only /scan is a walk, handled in
    commands.py, and never reaches here.)

    `view` "B" or "K" opens the finished scan on its bundle or cluster page:
    /bundle and /cluster run the same holder read themselves when no scan of
    the token is kept, instead of telling the user to /scan first."""
    scan_began = time.time()

    running = _active.get(chat_id)
    if running:
        # An offer, not a refusal. Naming what is already running matters: the
        # answer to "can I scan this" is different when the thing in the way is
        # the same token you just asked about.
        await reply(client, chat_id,
                    scan_busy(running.get("mint"), mint,
                              int(time.time() - (running.get("at") or 0))),
                    reply_to, scan_busy_keyboard(mint, top_n))
        return
    _active[chat_id] = {"task": asyncio.current_task(), "mint": mint,
                        "at": int(time.time())}

    try:
        # The identity and start time go IN. `_run_inner` used all three and
        # received none: every Telegram scan since .165 raised NameError after
        # its card, so the scan-to-scan diff silently dropped and the global
        # ledger never got the run -- Scan History showed no Telegram scans.
        await _run_inner(client, chat_id, mint, reply, tg, reply_to, top_n,
                         view=view, user_id=user_id, who=who,
                         scan_began=scan_began, mode=mode)
    except asyncio.CancelledError:
        # Cancelled on purpose, by the button. The progress message is left
        # saying so by whoever pressed it -- rewriting it here would race with
        # that edit and the reader would see whichever landed second.
        raise
    finally:
        _active.pop(chat_id, None)
        _inflight.pop(chat_id, None)
        _write_inflight()


async def cancel_scan(chat_id: int) -> dict:
    """Stop the scan running for this chat.

    Returns what it was scanning and which message was showing its progress, so
    the caller can leave that message saying what happened. A progress bar that
    simply stops updating reads as a crash, and this one stopped because
    somebody asked it to.

    The task is cancelled rather than flagged, because what hangs a scan is an
    await on an explorer that will not answer -- a cooperative flag would not be
    read until that await returned, which is exactly the moment nobody is
    waiting for any more.
    """
    running = _active.pop(chat_id, None)
    inflight = _inflight.pop(chat_id, None)
    _write_inflight()
    if not running:
        return {}
    task = running.get("task")
    if task and not task.done():
        task.cancel()
    return {"mint": running.get("mint"),
            "mid": (inflight or {}).get("mid")}


async def _run_inner(client, chat_id, mint, reply, tg, reply_to, top_n,
                     view: str = "summary", user_id=None, who=None,
                     scan_began: float | None = None, mode: str = "both"):
    scan_began = scan_began or time.time()
    global _waiting, _running_for

    sent = await reply(client, chat_id, progress(mint, "Starting"), reply_to)
    mid = ((sent or {}).get("result") or {}).get("message_id")
    if mid:
        _inflight[chat_id] = {"mid": mid, "mint": mint, "client": client,
                              "tg": tg, "at": int(time.time())}
        _write_inflight()

    # Telegram allows roughly one edit per second per chat, and the scan emits
    # progress far faster during enrichment. Dropping intermediate frames costs
    # nothing; not dropping them earns a 429.
    #
    # Each edit is fired as a task rather than awaited, so a slow Telegram call
    # cannot stall the scan. That creates a race the obvious way round: a paint
    # queued just before the scan finished can land after the summary and
    # overwrite it, leaving the message frozen on "Pricing entries" while the
    # result it replaced is gone. `stop` closes the window, and the last task is
    # awaited before the summary is written so nothing is still in flight.
    last = [0.0]
    inflight: list = []
    stop = [False]
    began = time.time()

    def paint(**kw):
        if not mid or stop[0]:
            return
        now = time.time()
        if now - last[0] < 2.5:
            return
        last[0] = now
        text = progress(mint, kw.get("stage", ""), kw.get("done", 0),
                        kw.get("total", 0), elapsed=int(now - began))
        task = asyncio.create_task(_safe_edit(client, tg, chat_id, mid, text))
        inflight.append(task)
        if len(inflight) > 4:
            inflight[:] = [t for t in inflight if not t.done()]

    async def settle():
        """No paint may land after the summary."""
        stop[0] = True
        pending = [t for t in inflight if not t.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    finished = [False]

    async def watchdog():
        """Says something once, if the scan outlives the usual worst case.

        A separate message rather than an edit, so it survives whatever state
        the progress message is in — the failure this exists for is the progress
        message being wrong.
        """
        try:
            await asyncio.sleep(WARN_AFTER)
            if finished[0]:
                return
            await reply(client, chat_id,
                        "⏳ This scan has been going over three minutes, which is "
                        "longer than usual but not broken — it is still running and the "
                        "result will replace the progress message above."
                        "\n\nIf nothing appears in another couple of minutes, run the "
                        "scan again. A second run is usually fast, because the wallets "
                        "are cached by then.", None)
        except asyncio.CancelledError:
            pass

    _waiting += 1
    dog = None
    try:
        async with _queue_lock:
            _waiting -= 1
            _running_for = chat_id
            # Started inside the lock: a scan waiting its turn is not slow, and
            # warning about it would be a lie.
            dog = asyncio.create_task(watchdog())
            # The card's chart, drawn WHILE the scan runs (.184) -- at the
            # moment it starts, not when it was queued -- so it costs the
            # answer nothing and shows the market at this scan.
            shot = asyncio.create_task(_scan_chart(client, mint))
            try:
                # Which scanner, by what the address is. The EVM one produces
                # the same result shape and the same cards; it reads different
                # sources and answers three fewer questions, which it says on
                # the result rather than leaving the card to imply it checked.
                runner = (run_scan_evm(mint, raw_params={"topN": top_n},
                                       on_progress=paint)
                          if _evm.family_of(mint) == "evm"
                          else run_scan(mint, {"topN": top_n}, paint))
                result = await asyncio.wait_for(runner, timeout=HARD_TIMEOUT)
            finally:
                _running_for = None
    except asyncio.TimeoutError:
        _running_for = None
        finished[0] = True
        if dog:
            dog.cancel()
        _cancel(locals().get("shot"))
        await settle()
        await _safe_edit(client, tg, chat_id, mid,
                         f"❌ This scan gave up after {HARD_TIMEOUT // 60} minutes. "
                         "Something upstream is not answering — try again, and if it "
                         "keeps happening the API keys or their quotas are the place to look.")
        await _record(None, mint=mint, chat_id=chat_id, user_id=user_id,
                      who=who, began=scan_began, ok=False,
                      error=f"timed out after {HARD_TIMEOUT // 60} minutes",
                      mode=mode)
        return
    except Exception as e:
        _running_for = None
        finished[0] = True
        if dog:
            dog.cancel()
        _cancel(locals().get("shot"))
        await settle()
        await _safe_edit(client, tg, chat_id, mid, f"❌ {e}")
        await _record(None, mint=mint, chat_id=chat_id, user_id=user_id,
                      who=who, began=scan_began, ok=False,
                      error=f"{type(e).__name__}: {str(e)[:160]}",
                      mode=mode)
        return

    finished[0] = True
    if dog:
        dog.cancel()

    await settle()

    # What changed since THIS ROOM last scanned THIS token.
    #
    # Attached to the result rather than rendered separately, so the diff goes
    # through render.fit() with the rest of the card and cannot push it past
    # Telegram's cap on its own. Wrapped because a scan has always worked
    # without a durable store and still must -- a failure here costs the
    # section, never the scan.
    try:
        from services import scan_diff
        result["diff"] = scan_diff.for_scan(
            result, chat_id=chat_id,
            chain=_chain_of(result),
            token=(result.get("token") or {}).get("mint") or mint,
            telegram_id=user_id)
    except Exception as e:
        print("[scan diff]", type(e).__name__, str(e)[:100])

    # ---- scantraders ---- Whether recording this scan will ask for its
    # token's top-traders walk (.399), through the hook: the card's one line
    # says so, and says nothing where no walk will be asked for (EVM, off,
    # a "notable" scan). The hook also decides the pool from the market this
    # scan read as it began -- 30, or 100 above a verified $50M cap -- and
    # the recorded walk uses that decision, so the line and the walk agree.
    if scan_top_traders is not None and mode != "notable":
        try:
            result["topTraders"] = scan_top_traders(
                _chain_of(result),
                (result.get("token") or {}).get("mint") or mint,
                market=result.get("market"), read_at=int(scan_began),
                mode=mode)
        except Exception:                                    # noqa: BLE001
            result["topTraders"] = None

    # A few seconds' grace for the chart, never more: the card does not wait
    # on a picture, and one that is not ready goes out without it.
    try:
        result["chartUrl"] = await asyncio.wait_for(shot, timeout=6)
    except Exception:                                        # noqa: BLE001
        result["chartUrl"] = None

    sid = keep(result)
    if view in ("B", "K"):
        text, kb = coordination_view(sid, result, view)
        preview = None
    else:
        text, kb = summary(result), tier_keyboard(result, sid)
        preview = result.get("chartUrl")
    await _safe_edit(client, tg, chat_id, mid, text, markup=kb, preview=preview)
    # After the card, never before it: the ledger must not slow the answer.
    await _record(result, mint=mint, chat_id=chat_id, user_id=user_id,
                  who=who, began=scan_began, mode=mode)


def _chain_of(result: dict) -> str:
    """Which chain a scan result belongs to: `chains.chain_for` over what
    the scanner itself said.

    The EVM scanner stamps the chain it READ on the result (`run_scan_evm`
    returns `"chain": chain.key`); the Solana scanner stamps none, and its
    mints are base58, which the helper files as Solana. This used to ask
    `_evm.chain_of(mint)` -- Base for ANY 0x address -- so every Ethereum
    /scan's diff snapshot, top-traders request and chart button were filed
    and linked as Base (the owner, 2026-10-15: "in reality they are on
    eth").
    """
    tok = result.get("token") or {}
    return _chains.chain_for(tok.get("mint") or result.get("mint") or "",
                             tok.get("chain"), result.get("chain"))


def _cancel(task) -> None:
    if task is not None and not task.done():
        task.cancel()


async def _scan_chart(client, mint: str, word: str = "at scan") -> str | None:
    """The public URL of this scan's chart, or None (.184).

    The chart is the card's LINK PREVIEW, large and above the text -- a photo
    caption stops at 1,024 characters and the scan card is longer. Telegram
    fetches it from `/chart/{key}.png`, so there is no chart without a
    PUBLIC_URL for it to fetch from.
    """
    import config
    if not config.PUBLIC_URL:
        return None
    try:
        from . import chains as _chains
        m = await market_for(client, mint)
        ch = _chains.from_index((m or {}).get("chainId")) if m else None
        key = await chart.scan_shot(client, m, ch.gecko if ch else None,
                                    word=word)
    except Exception as e:                                   # noqa: BLE001
        print("[scan chart]", type(e).__name__, str(e)[:80])
        return None
    return f"{config.PUBLIC_URL}/chart/{key}.png" if key else None


def preview_options(url: str | None) -> dict:
    """A chart as the message's preview: large, ABOVE the card (.184). With
    no url the preview is off, as on every other card."""
    if not url:
        return {"is_disabled": True}
    return {"url": url, "prefer_large_media": True, "show_above_text": True}


async def _safe_edit(client, tg, chat_id, mid, text, markup=None,
                     preview: str | None = None):
    if not mid:
        return
    payload = {"chat_id": chat_id, "message_id": mid, "text": text,
               "parse_mode": "HTML", "link_preview_options": preview_options(preview)}
    if markup:
        payload["reply_markup"] = markup
    try:
        got = await tg(client, "editMessageText", **payload) or {}
    except Exception as e:
        print("[edit]", type(e).__name__, str(e)[:90])
        return False

    # A response with no "ok" field at all is not a Telegram answer -- it is a
    # stub, or a sender that returns something else -- and guessing "refused"
    # there would put every such caller through the plain-text fallback for no
    # reason. Only an explicit false is a refusal.
    if got.get("ok") or "ok" not in got:
        return True

    # Everything below exists because this used to be a bare `pass`.
    #
    # tg() does not RAISE on a Telegram error -- it returns
    # {"ok": false, "description": ...} -- so the try/except above caught
    # nothing and the description was dropped on the floor. A card Telegram
    # refused therefore left the old message on screen with its buttons
    # intact, which is indistinguishable from a button that does nothing.
    #
    # Reported as "after the 8th it won't go further" on a scan pager, and
    # before that as a dormant list that would not open. Two reports, months
    # apart, same silence.
    why = str(got.get("description") or "")
    if "not modified" in why:
        return True          # the card already says this. Nothing failed.

    print(f"[edit] refused: {why[:120]} (len={len(text)})")

    # A refused preview must not cost the card: the same text again, with no
    # picture, before anything is done to the text itself.
    if preview and not ("entit" in why.lower() or "tag" in why.lower()):
        payload["link_preview_options"] = preview_options(None)
        try:
            got = await tg(client, "editMessageText", **payload) or {}
        except Exception:                                    # noqa: BLE001
            got = {}
        if got.get("ok"):
            return True

    # Repair the markup first and keep the formatting: the plain fallback
    # below drops every tag, and a /walletcheck arrived with no bold, no
    # code and no sections because a refusal went straight to it.
    if "entit" in why.lower() or "tag" in why.lower():
        from .render import repair_html
        fixed = repair_html(text)
        if fixed != text:
            try:
                got = await tg(client, "editMessageText", **{**payload, "text": fixed}) or {}
            except Exception:                                # noqa: BLE001
                got = {}
            if got.get("ok"):
                return True

    # A refusal is usually the text: an entity Telegram will not parse, or a
    # length its own counting makes longer than ours. Neither is worth a dead
    # button, so fall back to the same card as plain text -- no parse_mode, no
    # tags to be unbalanced -- keeping the markup so navigation still works.
    plain = _re.sub(r"<[^>]+>", "", text)
    plain = (plain.replace("&lt;", "<").replace("&gt;", ">")
                  .replace("&amp;", "&").replace("&quot;", '"'))
    payload.pop("parse_mode", None)
    payload["text"] = plain[:3500]
    try:
        got = await tg(client, "editMessageText", **payload) or {}
    except Exception as e:
        print("[edit] plain fallback failed", type(e).__name__, str(e)[:60])
        return False
    if not got.get("ok"):
        print(f"[edit] plain fallback refused too: "
              f"{str(got.get('description'))[:90]}")
    return bool(got.get("ok"))


# Tokens whose sleep lengths are being read right now. Opening the same card
# twice while the first read is in flight would pay for the same signature
# walks twice and have the two of them fight over the message.
_dormant_filling: set = set()


async def _dormant_rows(client, mint: str, chat_id: int) -> list[dict]:
    """The sleepers, with their positions priced at today's number.

    One market lookup for the whole card rather than one per wallet: what each
    holds is stored as a token count, so the same price values all of them.
    """
    rows = watch.dormant_buyers(mint, chat_id)
    spot = supply = None
    try:
        m = await market_for(client, mint) or {}
        # priceUsd is what the market row carries; `price` is the name the
        # watch snapshot uses. Reading only the second one gave every row a
        # cost and no bag, which reads as a wallet that spent and got nothing.
        spot = m.get("priceUsd") or m.get("price")
        # Supply from the two figures the index already returned, so the
        # average entry can be quoted as a market cap without another call.
        if spot and m.get("marketCap"):
            supply = m["marketCap"] / spot
    except Exception as e:
        print("[dormant price]", mint[:8], type(e).__name__, e)
    return watch.value_positions(rows, spot, supply)


async def _dormant_fill(client, tg, chat_id: int, mid: int, mint: str,
                        edit_now: bool = True, page: int = 1) -> None:
    """Work out the missing sleep lengths and rewrite the card with them.

    This used to be a button, on the reasoning that reading a signature history
    per wallet is not free and spending somebody's credits should be their
    call. In practice the button sat below twelve rows of wallet addresses, so
    the answer to "how long were they asleep" was another instruction to scroll
    and press -- which is not an answer.

    It costs a few Helius calls per wallet, once, and what it reads is written
    down. That is cheap enough to just do.
    """
    key = (chat_id, mint)
    if key in _dormant_filling:
        return
    _dormant_filling.add(key)
    try:
        entry = watch.entry(mint) or {}
        if edit_now:
            await _safe_edit(client, tg, chat_id, mid,
                             "🔍 <b>Reading the chain…</b>\n\n"
                             "<i>Working out how long each of them had been "
                             "asleep.</i>", markup={"inline_keyboard": []})
        filled = 0
        try:
            # Sleep lengths first: they decide the order, and the order decides
            # which twelve rows are worth reading a position for.
            filled = await watch.backfill_gaps(mint, chat_id)
        except Exception as e:
            print("[dormant fill]", mint[:8], type(e).__name__, e)
        try:
            filled += await watch.backfill_positions(mint, chat_id)
        except Exception as e:
            print("[dormant positions]", mint[:8], type(e).__name__, e)
        seat = (entry.get("chats") or {}).get(str(chat_id)) or {}
        text, kb = dormant_card(entry.get("symbol"), mint,
                                await _dormant_rows(client, mint, chat_id),
                                since=seat.get("at"),
                                chain=entry.get("chain"), page=page)
        if not filled:
            text += ("\n<i>Nothing came back — either the index would not "
                     "answer, or those wallets have been active since and no "
                     "longer read as dormant.</i>")
        await _safe_edit(client, tg, chat_id, mid, text, markup=kb)
    finally:
        _dormant_filling.discard(key)


async def _watchlist_page(client, tg, chat_id: int, mid: int, page) -> None:
    """Turn /watchlist to another page, in the same message."""
    try:
        from commands import watchlist_card
        text, kb = await watchlist_card(client, chat_id, page)
        await _safe_edit(client, tg, chat_id, mid, text,
                         markup=kb or {"inline_keyboard": []})
    except Exception as e:                                   # noqa: BLE001
        print("[watchlist page]", type(e).__name__, str(e)[:120])


async def handle_callback(client: httpx.AsyncClient, data: str, chat_id: int,
                          mid: int, tg, user_id=None, has_photo: bool = False,
                          who: str | None = None) -> bool:
    """Handles the audit buttons. Returns True if it owned the callback."""
    if not data.startswith("a:"):
        return False
    parts = data.split(":")

    if parts[1] == "noop":
        return True

    # Leave the running scan alone.
    if parts[1] == "sk":
        await _safe_edit(client, tg, chat_id, mid,
                         "<i>Left it running.</i>", markup={"inline_keyboard": []})
        return True

    # Stop the running scan and start the one that was asked for.
    #
    # Works the same on every chain because it acts on the TASK, not on
    # anything chain-specific: whatever a scan is waiting for -- Helius, a
    # Blockscout page, a market index -- cancelling the task unwinds it.
    if parts[1] == "sx":
        wanted = ":".join(parts[2:])
        if not wanted:
            return True
        stopped = await cancel_scan(chat_id)
        # The old progress message, left saying what happened. It is a
        # different message from this one, and a bar that just stops updating
        # reads as a crash.
        old_mid = stopped.get("mid")
        if old_mid and old_mid != mid:
            await _safe_edit(client, tg, chat_id, old_mid,
                             scan_cancelled(stopped.get("mint")))
        await _safe_edit(client, tg, chat_id, mid,
                         scan_cancelled(stopped.get("mint"),
                                        "stopped to start the next one"),
                         markup={"inline_keyboard": []})
        # A SCAN IS A SCAN, however it was started. This path ran a full
        # one with no `quota.spend`, so "cancel it and scan this" was a
        # way round the daily cap that the plain /scan honours -- and the
        # button sits on the card you get for asking too fast, which is
        # exactly where somebody in a hurry is.
        import quota
        allowed, _ = quota.spend(chat_id, "scan")
        if not allowed:
            await tg(client, "sendMessage", chat_id=chat_id,
                     text=quota.denied("scan"), parse_mode="HTML")
            return True
        # Detached, exactly as the command path starts one: this callback is
        # answered inside the webhook request and a scan takes minutes.
        asyncio.create_task(
            run(client, chat_id, wanted, _reply_via(tg), tg, user_id=user_id,
                who={"username": who}))
        return True

    # Which chain the pasted wallet meant. The address is not in the callback:
    # Telegram allows 64 bytes and "a:wc:ethereum:" plus 42 characters leaves
    # nothing to grow into, so it is read back off the message the button is
    # attached to -- which is the message that printed it.
    if parts[1] == "wc":
        # The address rides in the callback after all: "a:wc:ethereum:" is
        # fourteen bytes and an EVM address is forty-two, which is fifty-six of
        # Telegram's sixty-four. Reading it back out of the message text would
        # have been the fragile version -- the text can be edited away.
        chain = chains.get(parts[2] if len(parts) > 2 else None)
        address = ":".join(parts[3:]) if len(parts) > 3 else ""
        if not chain.is_evm or not _evm.is_evm(address):
            return True
        await _safe_edit(client, tg, chat_id, mid,
                         f"⏳ Reading <code>{address}</code> on "
                         f"<b>{chain.name}</b>", markup={"inline_keyboard": []})
        try:
            report = await _attach(await check_wallet_evm(address, chain))
            sid = keep(report)
            await _safe_edit(client, tg, chat_id, mid, wallet_check(report, "o"),
                             markup=check_keyboard(sid, "o"))
        except Exception as e:
            await _safe_edit(client, tg, chat_id, mid, f"❌ {e}")
        return True

    # /audit panels: one message that swaps its own contents.

    # The watch offer that follows a pasted address. Handled here rather than in
    # commands.py because every audit button already routes through this one
    # function, and splitting the prefix across two files is how a callback goes
    # unanswered.
    # The buttons on "already watching": add time, set a length, stop, or go.
    if parts[1] == "E":
        what, mint = parts[2], ":".join(parts[3:])
        if not mint:
            return True
        if what == "n":
            await _safe_edit(client, tg, chat_id, mid,
                             "<i>Left as it was.</i>", markup={"inline_keyboard": []})
            return True
        if what == "x":
            chain = watch.entry_chain(mint)      # before the entry can go
            gone = await watch.remove(mint, chat_id)
            if gone:
                _tracking_off(chat_id, [(chain, mint)])
            await _safe_edit(client, tg, chat_id, mid,
                             "🛑 <b>Stopped watching.</b>" if gone else
                             "<i>It was not being watched here.</i>",
                             markup={"inline_keyboard": []})
            if gone:
                from commands import sync_webhook
                await sync_webhook(client)
            return True
        if what == "c":
            sent = await tg(client, "sendMessage", chat_id=chat_id,
                            text=watch_ask_custom((watch.entry(mint) or {}).get("symbol")),
                            parse_mode="HTML", reply_to_message_id=mid,
                            allow_sending_without_reply=True,
                            reply_markup={"force_reply": True, "selective": True,
                                          "input_field_placeholder": "90m"})
            pid = ((sent or {}).get("result") or {}).get("message_id")
            if pid:
                watch.ask_custom(chat_id, pid, mint, user_id)
            return True
        secs = watch.parse_duration(what)
        if secs:
            # Added to what is left rather than replacing it: "+1d" on a watch
            # with four days to run means five, which is what adding time means
            # everywhere else.
            e = watch.entry(mint) or {}
            left = max(0, (((e.get("chats") or {}).get(str(chat_id)) or {})
                           .get("until") or 0) - int(time.time()))
            asyncio.create_task(
                start_watch(client, tg, chat_id, user_id, mint, left + secs,
                            mid=mid, extending=True))
        return True

    # Clearing a whole watchlist, in two presses.
    #
    # One press would be wrong. In a group anybody can reach this button, and
    # what it takes away is not just the watches: every starting market cap and
    # every alert count goes with them, and re-watching starts the "since you
    # started watching" line again from today. So the first press asks, names
    # what would go, and says who is asking.
    #
    # Only these words: the "Watch this token?" offer is `a:W:<length>:<mint>`
    # and is answered further down. This block used to take every `a:W:`, so
    # those buttons (30m, 2h, 24h, Custom, No thanks) did nothing at all.
    if parts[1] == "W" and len(parts) > 2 and parts[2] in ("no", "ask", "all", "pg"):
        what = parts[2]
        if what == "pg":
            # Priced per page, so off the webhook request like every lookup.
            asyncio.create_task(_watchlist_page(
                client, tg, chat_id, mid, parts[3] if len(parts) > 3 else "1"))
            return True
        rows = watch.watching(chat_id)
        if what == "no":
            await _safe_edit(client, tg, chat_id, mid,
                             "<i>Kept. Nothing was stopped.</i>",
                             markup={"inline_keyboard": []})
            return True
        if what == "ask":
            if not rows:
                await _safe_edit(client, tg, chat_id, mid,
                                 "<i>Nothing is being watched here any more.</i>",
                                 markup={"inline_keyboard": []})
                return True
            text, kb = watch_list_confirm(rows, who or "someone")
            await _safe_edit(client, tg, chat_id, mid, text, markup=kb)
            return True
        if what == "all":
            stopped = await watch.remove_all(chat_id)
            if stopped:
                _tracking_off(chat_id, [
                    (chains.chain_for(t.get("mint"), t.get("chain")), t["mint"])
                    for t in rows if t.get("mint")])
                from commands import sync_webhook
                await sync_webhook(client)
            await _safe_edit(
                client, tg, chat_id, mid,
                watch_list_stopped(stopped, who or "someone") if stopped
                else "<i>Nothing was being watched here.</i>",
                markup={"inline_keyboard": []})
            return True
        return True

    # /dormantlist: pick a watched token, then the sleepers that bought it.
    # Both directions edit the one message rather than sending a new card, so
    # flipping between tokens does not bury the chat.
    #
    # See _dormant_fill for why the reading is automatic.
    if parts[1] == "D":
        # "f" was a button. It is kept because older cards still carry it, but
        # nothing needs to press it any more: opening a token reads the chain
        # on its own. The button sat under twelve rows of wallets, which is a
        # long way to scroll to find out that the thing you asked for needs
        # asking for again.
        if len(parts) > 3 and parts[2] == "f":
            mint = ":".join(parts[3:])
            await _dormant_fill(client, tg, chat_id, mid, mint)
            return True
        # A PAGE of the card (owner, 2026-10-20: "no arrow or any navigation
        # button to go to second page"): "a:D:p:<n>:<mint>".
        page = 1
        if len(parts) > 4 and parts[2] == "p" and parts[3].isdigit():
            page, parts = int(parts[3]), parts[:2] + parts[4:]

        target = ":".join(parts[2:])
        if not target or target == "-":
            text, kb = dormant_picker(watch.watching(chat_id),
                                      watch.dormant_counts(chat_id))
            await _safe_edit(client, tg, chat_id, mid, text, markup=kb)
            return True
        entry = watch.entry(target) or {}
        seat = (entry.get("chats") or {}).get(str(chat_id)) or {}
        rows = await _dormant_rows(client, target, chat_id)
        # Anything still unread gets read now, in the background. The card goes
        # up immediately saying so, and rewrites itself when the numbers land:
        # a card that answers in one step is worth thirty seconds of "reading".
        stale = int(time.time()) - watch.POSITION_TTL
        # A position worth re-reading, but only on a chain that can read one.
        # Asking about posAt on an EVM token queued a fill on every single open,
        # because nothing there ever sets it -- and a failed read is recorded
        # under posFailedAt now, so both have to count toward the TTL or the
        # same unreadable wallet is retried forever.
        # A delivered buy (`sentTo`) is never walked (`backfill_positions`),
        # so it must not ask for a fill either, or every open queues one.
        pos_stale = watch.positions_readable(target) and any(
            not r.get("sentTo")
            and max(r.get("posAt") or 0, r.get("posFailedAt") or 0) < stale
            for r in rows[:watch.POSITION_ROWS])
        if pos_stale or any(not r["gapSec"] and not r.get("checked")
                            for r in rows[:watch.POSITION_ROWS]):
            asyncio.create_task(
                _dormant_fill(client, tg, chat_id, mid, target, edit_now=False,
                              page=page))
        text, kb = dormant_card(entry.get("symbol"), target, rows,
                                since=seat.get("at"),
                                chain=entry.get("chain"), page=page)
        await _safe_edit(client, tg, chat_id, mid, text, markup=kb)
        return True

    # The window buttons under a holder card.
    if parts[1] == "H":
        span, mint = parts[2], ":".join(parts[3:])
        if not mint:
            return True
        secs = watch.parse_duration(span) if span != "-" else None
        await holder_report(client, chat_id, mint, secs,
                            span if secs else None, _reply_via(tg), tg)
        return True

    # The buttons under a quote: refresh it, deepen it, or start watching.
    if parts[1] == "Q":
        what, mint = parts[2], ":".join(parts[3:])
        if not mint:
            return True
        if what == "r":
            await quote_card(client, chat_id, mint, _reply_via(tg), tg,
                             edit_mid=mid, had_photo=has_photo, fresh=True)
            return True
        if what == "w":
            await tg(client, "sendMessage", chat_id=chat_id,
                     text=watch_offer(mint, (watch.entry(mint) or {}).get("symbol")),
                     parse_mode="HTML", link_preview_options={"is_disabled": True},
                     reply_markup=watch_offer_keyboard(mint, watch.OFFERS))
            return True
        if what == "s":
            # A scan spends minutes and a daily allowance, so the button asks
            # for it explicitly rather than the quote starting one quietly.
            import quota
            allowed, _ = quota.spend(chat_id, "scan")
            if not allowed:
                await tg(client, "sendMessage", chat_id=chat_id,
                         text=quota.denied("scan"), parse_mode="HTML")
                return True
            asyncio.create_task(run(client, chat_id, mint, _reply_via(tg), tg,
                                    user_id=user_id, who={"username": who}))
        return True

    if parts[1] == "W":
        label = parts[2]
        if label == "x":
            await _safe_edit(client, tg, chat_id, mid,
                             "<i>Not watching that one.</i>", markup={"inline_keyboard": []})
            return True
        mint = ":".join(parts[3:])
        if label == "c":
            # force_reply so the answer comes back attached to this exact
            # question. In a group the alternative -- treat the next message as
            # the answer -- hands one person's duration to someone else's watch.
            sent = await tg(client, "sendMessage", chat_id=chat_id,
                            text=watch_ask_custom(
                                (watch.entry(mint) or {}).get("symbol")),
                            parse_mode="HTML", reply_to_message_id=mid,
                            allow_sending_without_reply=True,
                            reply_markup={"force_reply": True, "selective": True,
                                          "input_field_placeholder": "90m"})
            pid = ((sent or {}).get("result") or {}).get("message_id")
            if pid:
                watch.ask_custom(chat_id, pid, mint, user_id)
            return True

        seconds = dict(watch.OFFERS).get(label)
        if not seconds or not mint:
            return True
        asyncio.create_task(
            start_watch(client, tg, chat_id, user_id, mint, seconds, mid))
        return True

    # The wallet-check offer that follows a pasted wallet address.
    if parts[1] == "C":
        addr = ":".join(parts[2:])
        if not addr:
            return True
        # Which chain, before anything is read. The same forty hex digits are
        # live on Ethereum and Base at once holding different things, so this
        # asks -- exactly as /walletcheck does. Before the paste handler
        # accepted EVM addresses this branch could only ever be reached with a
        # base58 one, and it ran the Solana path unconditionally; the moment a
        # pasted 0x address could get here, that would have read the wrong
        # chain and headed the card with the right address.
        if _evm.is_evm(addr):
            await _safe_edit(client, tg, chat_id, mid, wallet_chain_ask(addr),
                             markup=wallet_chain_keyboard(addr))
            return True
        import quota
        allowed, _ = quota.spend(chat_id, "walletcheck")
        if not allowed:
            await _safe_edit(client, tg, chat_id, mid, quota.denied("walletcheck"),
                             markup={"inline_keyboard": []})
            return True
        await _safe_edit(client, tg, chat_id, mid,
                         f"⏳ Reading <code>{esc(addr)}</code>",
                         markup={"inline_keyboard": []})
        # Backgrounded like every other lookup: this runs inside the Telegram
        # webhook request and holding it open makes Telegram redeliver.
        asyncio.create_task(_check_into(client, tg, chat_id, mid, addr))
        return True

    # /walletcheck: two pages, one message.
    if parts[1] == "w":
        result = get_scan(parts[2])
        if not result:
            await _safe_edit(client, tg, chat_id, mid,
                             "That wallet report has expired. Run "
                             "<code>/walletcheck</code> again.")
            return True
        page = parts[3] if len(parts) > 3 else "o"
        await _safe_edit(client, tg, chat_id, mid, wallet_check(result, page),
                         markup=check_keyboard(parts[2], page))
        return True

    if parts[1] == "s":
        result = get_scan(parts[2])
        if not result:
            await _safe_edit(client, tg, chat_id, mid, "That scan has expired. Run it again.")
            return True
        await _safe_edit(client, tg, chat_id, mid, summary(result),
                         markup=tier_keyboard(result, parts[2]),
                         preview=result.get("chartUrl"))
        return True

    if parts[1] in ("B", "K"):
        result = get_scan(parts[2])
        if not result:
            await _safe_edit(client, tg, chat_id, mid, "That scan has expired. Run it again.")
            return True
        idx = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        text, kb = coordination_view(parts[2], result, parts[1], idx)
        await _safe_edit(client, tg, chat_id, mid, text, markup=kb)
        return True

    if parts[1] == "L":
        result = get_scan(parts[2])
        if not result:
            await _safe_edit(client, tg, chat_id, mid, "That scan has expired. Run it again.")
            return True
        await _attach_win_rates(result)
        for i, page in enumerate(full_list(result)):
            await tg(client, "sendMessage", chat_id=chat_id, text=page,
                     parse_mode="HTML", link_preview_options={"is_disabled": True})
            if i:
                # Telegram throttles bursts into one chat; a pause keeps a long
                # list from arriving out of order or being dropped.
                await asyncio.sleep(0.4)
        return True

    if parts[1] in ("t", "td"):
        if len(parts) != 5 or not parts[4].isdigit():
            return True
        details = parts[1] == "td"
        sid, tier, idx = parts[2], parts[3], int(parts[4])
        result = get_scan(sid)
        if not result:
            await _safe_edit(client, tg, chat_id, mid, "That scan has expired. Run it again.")
            return True
        rows = notable(result)
        if tier != "all":
            labels = group_labels(tier)
            rows = [h for h in rows if any(l in labels for l in h["labels"])]
        if not rows:
            return True
        i = min(idx, len(rows) - 1)
        # One wallet that will not draw must not end the tour.
        #
        # Reported as "after the 8th it won't go further". The render is
        # evaluated before _safe_edit, so an exception in it -- one holder
        # missing a field every other holder has -- propagated out of the
        # callback entirely. app.py catches it so Telegram is not handed a 500,
        # which means it was logged and the message on screen never changed:
        # a Next button that does nothing, forever, with no way for the reader
        # to get past that wallet to the ones after it.
        try:
            text = wallet(holder_view(result, rows[i]), i, len(rows), details=details)
        except Exception as e:
            print(f"[pager] wallet {i + 1}/{len(rows)} would not render:",
                  type(e).__name__, str(e)[:120])
            text = (f"⚠️ <b>Wallet {i + 1} of {len(rows)}</b> could not be drawn."
                    + "\n\n" + f"<code>{esc(rows[i].get('owner') or '?')}</code>"
                    + "\n\n" + "<i>Something in this one's data broke the card. "
                      "It is logged, and the rest still open — use Next.</i>")
        await _safe_edit(client, tg, chat_id, mid, text,
                         markup=wallet_keyboard(sid, tier, i, len(rows), details=details))
        return True

    return False


# Part 41: what RayTrack already holds on a wallet, handed in by the app.
# `audit/` may not import `services/`, so /walletcheck could not show the
# stored record the dashboard's wallet page shows. `commands.py` sets this to
# `services.wallet_intel.stored_record` at import; left None (tests, a store
# that will not open) the card simply has no RayTrack section.
stored_record = None

# EVERY contract address in a paste (owner, 2026-10-17, bulk scan: "paste
# any number of contract addresses at once"): Solana base58 mints (32-44)
# and EVM 0x addresses (40 hex), anywhere -- one per line, after commas or
# spaces, or inside a DexScreener / Birdeye / pump.fun / explorer URL. The
# EVM form is tried first at each position, so the base58 run that an 0x
# address's hex can contain is never read as a second address; each match
# must end where the alphabet ends, so a longer word is no address. A URL
# carries whatever address it names -- a DexScreener link's is often the
# PAIR, and a scan of a pair is said as not a token, never guessed.
_ANY_ADDRESS = _re.compile(
    r"(?<![0-9A-Za-z])(0x[0-9a-fA-F]{40})(?![0-9A-Za-z])"
    r"|(?<![1-9A-HJ-NP-Za-km-z])([1-9A-HJ-NP-Za-km-z]{32,44})"
    r"(?![1-9A-HJ-NP-Za-km-z])")


def extract_all_token_addresses(text: str) -> list[str]:
    """Every address in `text`, in the order pasted, each once (an EVM
    address compared case-folded, a Solana one exactly -- base58 is
    case-sensitive). One address in, one out: a single-address paste reads
    exactly as it always did."""
    out, seen = [], set()
    for m in _ANY_ADDRESS.finditer(str(text or "")):
        a = m.group(1) or m.group(2)
        k = a.lower() if a.startswith("0x") else a
        if k not in seen:
            seen.add(k)
            out.append(a)
    return out

# The notable list's 30D / 60D / 90D win rates (owner, 2026-10-15: "when I
# open notable wallets in dashboard, also in telegram, make sure to add a
# column of winrate"). `commands.py` sets this to
# `services.wallet_overview.window_records` -- the Good list's ledger
# records, cached; None (tests, no store): the list prints no win-rate line.
window_records = None


async def _attach_win_rates(result: dict) -> None:
    """Each notable holder's `windows` {"30d","60d","90d"} record, one batch,
    off the event loop and bounded. A failed or slow read attaches nothing:
    the list then says nothing about win rate rather than "no trades"."""
    if window_records is None:
        return
    shown = [h for h in (result.get("holders") or [])
             if h.get("notable") and h.get("owner")]
    if not shown:
        return
    try:
        got = await asyncio.wait_for(asyncio.to_thread(
            window_records, _chain_of(result), [h["owner"] for h in shown]),
            timeout=20)
    except Exception as e:                                   # noqa: BLE001
        print("[scan win rates]", type(e).__name__, str(e)[:80])
        return
    if got is None:
        return
    for h in shown:
        e = got.get(h["owner"]) or got.get(str(h["owner"]).lower())
        h["windows"] = ({k: e.get(k) for k in ("30d", "60d", "90d")}
                        if e else None)

# The owner's category for the wallet itself -- whale / rich / dormant /
# freshie (.200, "add the tag of category ... Like we have on dashboard and
# telegram"). Set by commands.py to `services.wallet_intel.categorise`, for
# the same reason as the hook above: the bands belong to
# `services/wallet_discovery.py` and `audit/` may not import it, so the one
# rule is applied there and its ANSWER rides in the payload. Unset, the card
# simply has no tag -- never a guess made from audit/'s own thresholds, which
# would be the second place deciding one fact.
categorise = None


def _attach_record(report: dict) -> dict:
    """Put the stored record on a wallet report. Never the reason it fails."""
    if not isinstance(report, dict):
        return report
    if stored_record is not None:
        try:
            report["raytrack"] = stored_record(
                _chains.chain_for(report.get("address"), report.get("chain")),
                report.get("address") or "")
        except Exception:                                    # noqa: BLE001
            report["raytrack"] = None
    if categorise is not None:
        try:
            report["category"] = categorise(report)
        except Exception:                                    # noqa: BLE001
            report["category"] = None
    return report


# v36: the bounded history read an explicit /walletcheck triggers, handed in by
# the app like `stored_record` (`services.wallet_backfill.investigate`). It runs
# BEFORE the stored record is read, for a few seconds at most, so the card's
# ledger lines describe a wallet whose past was just read -- not the empty
# ledger of a wallet RayTrack has never followed, which is what made the card
# and the dashboard disagree ("$148K, 31 positions" beside "0 trades").
investigate = None

# The global discovery ledger (services.wallet_discovery.record_scan), set by
# commands.py like the two hooks above. None in tests and without a store: a
# scan then works exactly as it always has and simply is not recorded.
record_scan = None

# ---- scantraders ---- `services.wallet_discovery.scan_top_traders`, set by
# commands.py: (chain, token) -> {"recent": bool} when recording this scan
# asks for its token's top-30 walk, else None. Unset: no line on the card.
scan_top_traders = None

# ---- tracking follows /watch (owner 2026-11-06: "after I do /watch the
# notifications are off, keep them on"). Set by commands.py to
# the tracking service's `follow_watch` / `end_with_watch`. None in tests
# and without a store: the watch is placed and stopped exactly as before.
watch_tracking_on = None
watch_tracking_off = None


def _tracking_on(chat_id, mint, entry, until, extended, user_id):
    """The hook, wrapped: a watch never fails because tracking could not
    start. Returns the tracking state for the card, or None unset."""
    if watch_tracking_on is None:
        return None
    try:
        return watch_tracking_on(
            chat_id, chains.chain_for(mint, (entry or {}).get("chain")), mint,
            until=int(until), symbol=(entry or {}).get("symbol"),
            extended=extended, user_id=user_id)
    except Exception as e:                                   # noqa: BLE001
        print("[watch tracking on]", type(e).__name__, str(e)[:120])
        return None


def _tracking_off(chat_id, pairs) -> None:
    """Every (chain, mint) the room just unwatched leaves tracking too."""
    if watch_tracking_off is None:
        return
    for chain, mint in pairs:
        try:
            watch_tracking_off(chat_id, chain, mint)
        except Exception as e:                               # noqa: BLE001
            print("[watch tracking off]", type(e).__name__, str(e)[:120])


async def _attach(report: dict) -> dict:
    """Investigate (bounded), then attach the canonical record. Never raises."""
    if investigate is not None and isinstance(report, dict) \
            and report.get("address"):
        try:
            await investigate(_chains.chain_for(report["address"],
                                                report.get("chain")),
                              report["address"])
        except Exception as e:                               # noqa: BLE001
            print("[walletcheck investigate]", type(e).__name__, str(e)[:100])
    return _attach_record(report)


async def check(client: httpx.AsyncClient, chat_id: int, address: str, reply, tg,
                reply_to=None):
    """/walletcheck — one wallet, no token attached.

    Four calls rather than three hundred, so it does not queue behind a scan and
    is not worth a progress bar beyond a single edit.
    """
    sent = await reply(client, chat_id, f"⏳ Reading <code>{address}</code>", reply_to)
    mid = ((sent or {}).get("result") or {}).get("message_id")
    try:
        report = await _attach(await check_wallet(address))
        # Held against a short id for the same reason a scan is: the button has
        # 64 bytes and the address alone eats 44, and re-reading the wallet on
        # every tap would spend four API calls to redraw a message we already
        # have.
        sid = keep(report)
        await _safe_edit(client, tg, chat_id, mid, wallet_check(report, "o"),
                         markup=check_keyboard(sid, "o"))
    except Exception as e:
        await _safe_edit(client, tg, chat_id, mid, f"❌ {e}")


async def abort_inflight(reason: str = "the bot restarted") -> None:
    """Tell every running scan it is not going to finish.

    Called on shutdown. A scan killed by a redeploy leaves its progress message
    frozen at whatever frame it last painted, which reads exactly like a hang —
    and a message that says what happened is the difference between "wait longer"
    and "run it again".

    Best effort by definition: the process is going away, and a shutdown that
    stalls trying to send Telegram messages is worse than one that misses a few.
    """
    for chat_id, info in list(_inflight.items()):
        try:
            await _safe_edit(info["client"], info["tg"], chat_id,
                             info["mid"], INTERRUPTED)
        except Exception:
            pass
    _inflight.clear()
    _write_inflight()


INTERRUPTED = (
    "⚠️ This scan was interrupted because the bot restarted, part-way "
    "through.\n\nNothing is wrong with the token — run <code>/scan</code> "
    "again. It will usually be much faster, because the wallets it already read "
    "are cached."
)


async def recover_interrupted(client: httpx.AsyncClient, tg) -> int:
    """On boot, close out any scan the previous process died holding.

    The shutdown hook covers a graceful stop. This covers everything else — a
    crash, an OOM kill, a platform yanking the container — where no hook runs and
    a progress message is left frozen at whatever frame it reached, looking for
    all the world like a hang.
    """
    try:
        with open(_INFLIGHT_FILE, encoding="utf-8") as f:
            stale = json.load(f)
    except Exception:
        return 0

    closed = 0
    for chat_id, info in (stale or {}).items():
        try:
            await _safe_edit(client, tg, int(chat_id), info["mid"], INTERRUPTED)
            closed += 1
        except Exception:
            pass
    try:
        _INFLIGHT_FILE.unlink(missing_ok=True)
    except Exception:
        pass
    return closed


# Rounds of trying to place a watch, and how long to wait between them. Three,
# because that is what was asked for, and spaced rather than immediate: the
# failures being retried are a closed socket or an index that has not indexed a
# minute-old token yet, and both are fixed by waiting rather than by asking
# faster.
WATCH_TRIES = 3
WATCH_BACKOFF = (8, 20)

def watch_gave_up() -> str:
    """Why it failed, in enough detail to act on.

    "The price index is not answering" was true and useless: it named no index,
    so the same sentence covered a rate limit, an outage and a token that does
    not exist -- and every occurrence cost a screenshot and a round trip to
    tell apart. It now carries what each index has actually been doing, which
    is the same line /health reports.
    """
    from .market import health
    return ("I could not set that watch up after three tries.\n\n"
            "Neither price index would name a pool for that address just now."
            "\n\n<i>What they have been doing: " + health() + "</i>\n\n"
            "It is worth sending <code>/watch</code> again in a minute — a "
            "watch placed later still catches everything from that point on. "
            "If it keeps failing, send this message on: the line above says "
            "which index is refusing.")


async def _token_snapshot_safe(client, mint):
    """The token's market cap, or nothing. Never the reason a card fails."""
    try:
        from .watch import _token_snapshot
        return (await _token_snapshot(client, mint) or {}).get("mcap")
    except Exception:
        return None


async def start_watch(client: httpx.AsyncClient, tg, chat_id, user_id, mint: str,
                      seconds: int, mid: int | None = None, reply_to=None,
                      extending: bool = False) -> None:
    """Place a watch, and keep trying if it does not take.

    Runs detached from whatever asked for it, because it can now spend a minute
    waiting and neither a Telegram webhook nor a button tap can be held open
    that long.

    Retries cover the two failures that pass on their own: a stale connection,
    and a token minted moments ago that the index has not picked up yet. The
    message says which attempt it is on, so a wait is visibly a wait rather than
    something that might have died.
    """
    # Already running here. Silently extending it was the old behaviour and it
    # took the decision away from whoever asked -- usually somebody who had
    # forgotten it was on, and who learned nothing from the clock quietly
    # moving. Say what is set, and offer the choices.
    if watch.is_watching(mint, chat_id) and not extending:
        e = watch.entry(mint) or {}
        until = ((e.get("chats") or {}).get(str(chat_id)) or {}).get("until") or 0
        snap = await _token_snapshot_safe(client, mint)
        await tg(client, "sendMessage", chat_id=chat_id, parse_mode="HTML",
                 disable_web_page_preview=True,
                 text=watch_already(mint, e.get("symbol"), until,
                                    snap, e.get("mcapAtWatch")),
                 reply_markup=watch_already_keyboard(mint),
                 reply_to_message_id=reply_to,
                 allow_sending_without_reply=True)
        return

    if mid is None:
        sent = await tg(client, "sendMessage", chat_id=chat_id,
                        text=f"⏳ Setting up a watch on <code>{esc(mint)}</code>",
                        parse_mode="HTML", disable_web_page_preview=True,
                        reply_to_message_id=reply_to,
                        allow_sending_without_reply=True)
        mid = ((sent or {}).get("result") or {}).get("message_id")
        if not mid:
            return

    for attempt in range(1, WATCH_TRIES + 1):
        # Bounded. Everything inside can retry, but nothing inside was capped,
        # so one call that hung left "Setting up a watch on..." on screen for
        # good -- the task was alive and waiting, which is indistinguishable
        # from dead to anybody reading the chat.
        try:
            added, why, entry = await asyncio.wait_for(
                watch.add(client, mint, chat_id, user_id, seconds), timeout=45)
        except asyncio.TimeoutError:
            added, why, entry = False, "unreachable", None
        except Exception as e:
            # Named, not folded into "unreachable". A bug in here spent hours
            # looking like a rate limit, because both produced the same
            # sentence and that sentence blamed somebody else's service.
            print("[watch add]", type(e).__name__, e)
            import traceback
            traceback.print_exc()
            added, why, entry = False, "crash:" + type(e).__name__, None

        if entry and why in ("ok", "extended"):
            room_watch = entry["chats"][str(chat_id)]
            until = room_watch["until"]
            tracking = _tracking_on(chat_id, mint, entry, until,
                                    why == "extended", user_id)
            await _safe_edit(client, tg, chat_id, mid,
                             watch_started(mint, entry.get("symbol") or mint[:4],
                                           until, extended=(why == "extended"),
                                           mcap=room_watch.get("mcapAt") or entry.get("mcapAtWatch"),
                                           chain=entry.get("chain"),
                                           tracking=tracking),
                             markup=watch_started_keyboard(mint))
            if added:
                # The pool has to reach Helius before anything streams. Imported
                # here rather than at module scope: commands.py imports this
                # module, and a top-level import back would be a cycle.
                from commands import sync_webhook
                await sync_webhook(client)
            return

        # A crash is not transient, so it is answered at once, not retried.
        if str(why).startswith("crash:"):
            await _safe_edit(client, tg, chat_id, mid,
                             "❌ <b>That failed inside the bot, not upstream.</b>\n\n"
                             "<code>" + str(why).split(":", 1)[1] + "</code>\n\n"
                             "<i>Retrying will not help. Send this on — it is "
                             "logged with a traceback.</i>",
                             markup={"inline_keyboard": []})
            return

        if attempt < WATCH_TRIES:
            wait = WATCH_BACKOFF[min(attempt - 1, len(WATCH_BACKOFF) - 1)]
            await _safe_edit(
                client, tg, chat_id, mid,
                ("⏳ No pool for that address yet. Trying again"
                 if why == "nopool" else
                 "⏳ The price index did not answer. Trying again")
                + f" — attempt {attempt + 1} of {WATCH_TRIES}."
                + f"\n<code>{esc(mint)}</code>",
                markup={"inline_keyboard": []})
            await asyncio.sleep(wait)

    await _safe_edit(client, tg, chat_id, mid, watch_gave_up(),
                     markup={"inline_keyboard": []})

async def _check_into(client: httpx.AsyncClient, tg, chat_id: int, mid: int,
                      address: str) -> None:
    """Run a wallet check and put it in the message the button was on."""
    try:
        report = await _attach(await check_wallet(address))
        sid = keep(report)
        await _safe_edit(client, tg, chat_id, mid, wallet_check(report, "o"),
                         markup=check_keyboard(sid, "o"))
    except Exception as e:
        await _safe_edit(client, tg, chat_id, mid, f"❌ {e}",
                         markup={"inline_keyboard": []})

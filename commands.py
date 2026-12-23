"""Telegram command handling.

Commands work for anyone in an allowed chat; the admin ones are listed in
ADMIN_ONLY. /add, /remove, /trackedwallets, /wallet and /status act on the
SENDER's own list in this chat (`personal`, keyed chat:user, resolved by
`_invoker`), never on anybody else's.
"""
from audit.redact import redact
import asyncio
import difflib, html, re, time
import httpx

import config, store, db
from audit import market
from audit import evm as audit_evm
from audit import render as audit_render
from audit.render import _left, quoted
from audit import watch
from audit import command as audit_cmd
from audit.chains import chain_for
# Part 41: /walletcheck shows the stored RayTrack record. Handed across here
# because `audit/` may not import `services/`.
def _stored_verdict(chain: str, addr: str) -> tuple[bool, dict | None]:
    """(read, verdict) -- the wallet's STORED quality verdict (section 46),
    one primary-key read of `data.wallet_verdicts`. Never `assess` on a
    Telegram command: the wallet-alpha clock builds verdicts off this path.
    `read` is False when the store could not be reached, so a card prints
    "not assessed yet" only after a read that answered."""
    try:
        from data import wallet_verdicts as _wv
        from data.models import norm_address as _norm
        a = _norm(chain, addr)
        # The same read the alert path makes, unwrapped from `@safe`: its
        # default `{}` on a failed read is indistinguishable from "no row",
        # and "not assessed yet" said over a dead store is a claim from our
        # own failure.
        read = getattr(_wv.for_alert, "__wrapped__", _wv.for_alert)
        return True, (read(chain, [a]) or {}).get(a)
    except Exception as e:                                   # noqa: BLE001
        print("[wallet verdict]", type(e).__name__, str(e)[:100])
        return False, None


def _walletcheck_record(chain: str, addr: str) -> dict | None:
    """/walletcheck's stored record: `wallet_intel.stored_record`, plus the
    stored verdict under `verdict` (absent when it could not be read, so the
    card then shows no verdict section rather than "not assessed")."""
    rec = _wallet_intel.stored_record(chain, addr)
    if isinstance(rec, dict):
        read, v = _stored_verdict(chain, addr)
        if read:
            rec["verdict"] = v
    return rec


try:
    from services import wallet_intel as _wallet_intel
    audit_cmd.stored_record = _walletcheck_record
    # .200: and the owner's category for the wallet itself, from the one
    # module that owns those bands (services/wallet_discovery.py).
    audit_cmd.categorise = _wallet_intel.categorise
except Exception:                                            # noqa: BLE001
    pass
# The notable list's 30D / 60D / 90D win rates: the Good list's records.
try:
    from services import wallet_overview as _wallet_overview
    audit_cmd.window_records = _wallet_overview.window_records
except Exception:                                            # noqa: BLE001
    pass
# v36: /walletcheck is an explicit investigation -- a bounded history read runs
# before the record is attached, so the card and the dashboard read one ledger.
try:
    from services import wallet_backfill as _wallet_backfill
    audit_cmd.investigate = _wallet_backfill.investigate
except Exception:                                            # noqa: BLE001
    pass
# One scan ledger: a Telegram /scan lands in the same discovery_runs the
# dashboard writes, with the user and chat that asked.
try:
    from services import wallet_discovery as _wallet_discovery
    audit_cmd.record_scan = _wallet_discovery.record_scan
    # .399: the /scan card's one line about its token's top-30 walk.
    audit_cmd.scan_top_traders = _wallet_discovery.scan_top_traders
except Exception:                                            # noqa: BLE001
    pass
# Tracking follows /watch (owner 2026-11-06): on with the watch, off with
# /unwatch. The one rule is tracking_service's; this only hands it over.
try:
    from services import tracking_service as _tracking_for_watch
    audit_cmd.watch_tracking_on = _tracking_for_watch.follow_watch
    audit_cmd.watch_tracking_off = _tracking_for_watch.end_with_watch
except Exception:                                            # noqa: BLE001
    pass


def install_nickname_hook() -> bool:
    """Section 38: every card names a wallet from the ONE store. `audit/`
    may not import `data/`, so the store's in-process `get` (no query on
    read, so the alert path stays query-free) is handed to the renderer
    here, like the hooks above. Without a store the cards print bare
    addresses, exactly as before names existed."""
    try:
        from data import nicknames as _nicknames
        audit_render.NICKNAME = _nicknames.get
        return True
    except Exception:                                        # noqa: BLE001
        return False


install_nickname_hook()
from services import tracking_service
import helpmenu
import access
import alertprefs
import intro
import notify
import chatlist
import dmusers
import announce
import broadcast
import flaglist
import flags
import usage
import quota
import selftest
import trackprefs
import tracked
import personal
from config import CHAT_IDS, ADMIN_IDS, TELEGRAM_TOKEN, short
from config import BOT_OWNER as OWNER

B58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
# Either chain. Only /watch takes this: the scanner, the price card and
# the holder series all read Solana-only indexes, and accepting a Base
# address into them would fail three calls deep instead of at the door.
CA = re.compile(r"^(?:[1-9A-HJ-NP-Za-km-z]{32,44}|0x[0-9a-fA-F]{40})$")
API = "https://api.telegram.org/bot{}/{}"

# The old single-message help lived here. It is helpmenu.py now: two pages,
# because one message carrying fourteen commands, an alert policy and a
# glossary is a message nobody reads the middle of.


# What went wrong, as something a caller can branch on. §22.
#
# Every Telegram failure used to arrive as `{"ok": False}` and a print, so a
# timeout, a chat that no longer exists, a message the user deleted and a rate
# limit were the same value. They call for opposite responses -- retry, stop
# sending to this chat forever, ignore silently, back off -- and none of them
# was expressible.
#
# `NOT_MODIFIED` matters most in practice: tapping the button you are already
# on is a normal thing to do, and Telegram calls it a 400. Treating it as a
# failure is how a menu came to log an error every time somebody pressed the
# same tab twice.
TG_OK = "ok"
TG_NOT_MODIFIED = "not_modified"      # benign: the user re-tapped the same state
TG_MESSAGE_GONE = "message_gone"      # deleted or too old to edit
TG_BLOCKED = "blocked"                # the user or chat has cut us off
TG_CHAT_GONE = "chat_gone"            # chat not found / bot removed
TG_RATE_LIMITED = "rate_limited"      # 429, with retry_after
TG_TOO_LONG = "too_long"              # our fault: the card did not fit
TG_BAD_MARKUP = "bad_markup"          # our fault: keyboard or HTML rejected
# The last few refusals, for /health: what Telegram said and when.
import collections as _collections
TG_REFUSALS: "_collections.deque" = _collections.deque(maxlen=8)
TG_BAD_REQUEST = "bad_request"        # some other 400 we have not named
TG_SERVER = "server"                  # 5xx at Telegram's end; retryable
TG_NETWORK = "network"                # never reached Telegram; retryable

# Which failures are worth trying again. A 400 is our own mistake repeated,
# and retrying it is how one bad card becomes a hundred API calls.
TG_RETRYABLE = frozenset({TG_RATE_LIMITED, TG_SERVER, TG_NETWORK})
# ...and which mean stop sending to this chat rather than try harder.
TG_PERMANENT = frozenset({TG_BLOCKED, TG_CHAT_GONE})


def _classify(status: int | None, description: str) -> str:
    d = (description or "").lower()
    if status == 429:
        return TG_RATE_LIMITED
    if status and status >= 500:
        return TG_SERVER
    if "not modified" in d:
        return TG_NOT_MODIFIED
    if "message to edit not found" in d or "message can't be edited" in d \
            or "message to delete not found" in d:
        return TG_MESSAGE_GONE
    if "blocked" in d or "user is deactivated" in d:
        return TG_BLOCKED
    if "chat not found" in d or "kicked" in d or "not a member" in d:
        return TG_CHAT_GONE
    if "too long" in d:
        return TG_TOO_LONG
    if "button_data_invalid" in d or "reply markup" in d \
            or "can't parse" in d or "entities" in d:
        return TG_BAD_MARKUP
    return TG_BAD_REQUEST


def _meter_tg(method: str, *, ok: bool, t0: float, status=None,
              rate_limited: bool = False) -> None:
    """One row in api_usage per Telegram call: Part 58's send latency and
    failures, readable on API usage beside every other provider. Buffered by
    `data.usage`, so the send path gains no database write of its own."""
    try:
        from data import usage as _usage
        _usage.record("telegram", method, ok=ok,
                      latency_ms=int((time.monotonic() - t0) * 1000),
                      status=None if status is None else str(status),
                      rate_limited=rate_limited)
    except Exception:                                        # noqa: BLE001
        pass


async def tg(client: httpx.AsyncClient, method: str, **payload):
    """One Telegram API call, with the failure named rather than flattened.

    Always returns a dict carrying `ok`. On failure it also carries `kind`
    (one of the TG_* codes), `error_code` and `description`, so a caller can
    tell a re-tap from a deleted chat. Callers that only check `ok` are
    unaffected, which is why this shape rather than an exception.

    Never raises: a Telegram outage must not take a webhook handler with it.
    """
    t0 = time.monotonic()
    try:
        r = await client.post(API.format(TELEGRAM_TOKEN, method),
                              json=payload, timeout=20)
    except Exception as e:
        print(f"[tg] {method} {TG_NETWORK} {type(e).__name__}: {redact(e)[:120]}")
        _meter_tg(method, ok=False, t0=t0, status=type(e).__name__)
        # Redacted here too, not only in the log line: callers keep this
        # description, and a deployment send's failure reasons are published
        # on /health. An httpx error's text is the request URL, and the bot
        # token is in that URL's path.
        return {"ok": False, "kind": TG_NETWORK,
                "description": f"{type(e).__name__}: {redact(e)[:120]}"}
    try:
        body = r.json()
    except Exception:                                    # noqa: BLE001
        body = {}
    if body.get("ok"):
        _meter_tg(method, ok=True, t0=t0, status=r.status_code)
        return body
    kind = _classify(r.status_code, body.get("description") or "")
    # Classified BEFORE it is metered, because one of these outcomes is not a
    # failure and was being counted as one.
    #
    # A re-tap on an unchanged message answers 400 "message is not modified".
    # Nothing failed: the message already says what the edit was going to make
    # it say. The log line below has always known that -- it deliberately stays
    # quiet for this kind -- but the meter did not, so API usage reported
    # Telegram at **45 failures in 321 calls** on production, a 14% fault rate
    # made almost entirely of taps. A health number that counts an expected
    # no-op as a fault is worse than no number: it sends somebody looking for
    # a problem that is not there, and it hides the real ones in the noise.
    #
    # Still metered, and the 400 is still the recorded status -- it is the
    # `ok` flag that is wrong, not the row.
    # The status carries the NAMED kind beside the code: "400 bad_markup" and
    # "403 blocked" are different problems, and API usage grouped every
    # refusal under a bare "400"/"403", so 63 failures in a day could not be
    # told apart from the dashboard.
    _meter_tg(method, ok=kind == TG_NOT_MODIFIED, t0=t0,
              status=f"{r.status_code} {kind}",
              rate_limited=r.status_code == 429)
    body.setdefault("ok", False)
    body["kind"] = kind
    body.setdefault("error_code", r.status_code)
    # A card Telegram refused is recorded -- method, reason, when, length;
    # never the text -- and shown on /health, so the next "why has this card
    # lost its formatting" has an answer instead of a guess.
    if kind == TG_BAD_MARKUP:
        TG_REFUSALS.append({"at": int(time.time()), "method": method,
                            "why": redact(str(body.get("description") or ""))[:160],
                            "length": len(str(payload.get("text") or ""))})
    # A re-tap is not an error and must not read like one in the log; it is
    # the single most common "failure" the bot sees.
    if kind != TG_NOT_MODIFIED:
        print(f"[tg] {method} {kind} {r.status_code} "
              f"{str(body.get('description'))[:120]}")
    return body


async def reply(client, chat_id, text, reply_to=None, markup=None):
    p = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
         "disable_web_page_preview": True}
    if reply_to:
        p["reply_to_message_id"] = reply_to
    if markup:
        p["reply_markup"] = markup
    got = await tg(client, "sendMessage", **p)
    # Refused HTML: repair it and keep the formatting; only then plain text.
    # A refused reply used to vanish -- the command simply never answered.
    if not (got or {}).get("ok") and _markup_refused(got):
        fixed = audit_render.repair_html(text)
        if fixed != text:
            again = await tg(client, "sendMessage", **{**p, "text": fixed})
            if (again or {}).get("ok"):
                return again
        plain = re.sub(r"<[^>]+>", "", text)
        plain = (plain.replace("&lt;", "<").replace("&gt;", ">")
                      .replace("&amp;", "&").replace("&quot;", '"'))
        q = {k: v for k, v in p.items() if k != "parse_mode"}
        return await tg(client, "sendMessage", **{**q, "text": plain[:4000]})
    return got


def _markup_refused(got: dict | None) -> bool:
    d = str((got or {}).get("description") or "").lower()
    return "entit" in d or "can't parse" in d or "tag" in d


def main_webhook_addresses() -> list[str]:
    """What the MAIN (SWAP-typed) webhook carries: the watched pools and
    mints, plus the tracked wallets UNLESS their own webhook -- every
    transaction type -- is SYNCED (`transfer_feed.streaming`).

    Owner, 2026-10-10: a tracked wallet's exits showed on the dashboard and
    no card went to the room. A sell Helius does not type as SWAP never
    reached the SWAP webhook, so the tracked wallets' own webhook now asks
    for every type. With both carrying a tracked wallet, each of its swaps
    would be delivered -- and billed -- twice, so the main one drops them
    while theirs is live. Not live (TRACK_TRANSFERS=0, UNSUPPORTED, ERROR,
    UNKNOWN before the boot sync answers): back on the main webhook exactly
    as before, so a tracked wallet's swaps never stop streaming. Helius is
    never sent an empty list: with no pool watched the tracked wallets stay
    here too (their swaps then arrive on both feeds, deduplicated by
    signature in `app.hook`). One function, so the sync and the ops
    verification (`app._ops_webhook_state`) cannot disagree."""
    import transfer_feed as TF
    pools = set(watch.pools())
    if pools and TF.streaming():
        return sorted(pools)
    return sorted(personal.tracked_addresses("solana") | pools)


def _main_fp(addrs: list[str]) -> str:
    """What the main webhook is told, as one fingerprint: the sorted
    addresses, its types and status filter, and a hash of the secret (a
    rotated one is pushed) -- the transfers webhook's recipe, so a sync that
    changes nothing costs no 100-credit edit (the 2026-10-21 watchlist
    audit: every sync PUT, a second room joining a token included)."""
    import hashlib
    import transfer_feed as TF
    secret = config.WEBHOOK_SECRET or ""
    return hashlib.sha256((
        "\n".join(sorted(addrs)) + "|"
        + hashlib.sha256(secret.encode()).hexdigest() + "|"
        + ",".join(TF.main_types()) + "|" + TF.TXN_STATUS).encode()
    ).hexdigest()[:24]


def main_webhook_expected() -> dict:
    """What the main webhook SHOULD carry now, for /health beside what it
    was last told: `expected` (the count) and `in_step` (True / False, or
    None when nothing has been pushed in this process). In memory -- the
    watch registry and the tracked lists; no store, no Helius call."""
    import transfer_feed as TF
    addrs = main_webhook_addresses()
    pushed = TF.main_fingerprint()
    return {"expected": len(addrs),
            "in_step": (None if pushed is None
                        else pushed == _main_fp(addrs))}


def main_webhook_drift() -> bool:
    """Did the main webhook's last successful push carry a different list
    from the one it should carry now? The retry's in-memory check: a watch
    started (or stopped) somewhere that did not sync is put right within a
    retry window instead of at the next deploy. False when nothing was
    pushed in this process, or there is nothing to stream (Helius is never
    sent an empty list)."""
    try:
        import transfer_feed as TF
        pushed = TF.main_fingerprint()
        if pushed is None:
            return False
        addrs = main_webhook_addresses()
        return bool(addrs) and pushed != _main_fp(addrs)
    except Exception:                                        # noqa: BLE001
        return False


def _dead_tunnel_hook(hooks, url: str) -> dict | None:
    """THIS bot's own webhook left on an old quick tunnel, or None. Read by
    both syncs, the main one and the tracked wallets' (`?feed=`).

    A `*.trycloudflare.com` name is random and dies with its tunnel, so each
    restart arrived with a new PUBLIC_URL, matched no webhook and CREATED
    one. Helius refused the sixth (403, 2026-12-23): five webhooks on dead
    names, none on the live one, and no Solana buy reached the bot while
    every command still answered. The old one is moved to the new address
    instead. Only our own path on a quick-tunnel host, and only when we are
    on a quick tunnel ourselves: a webhook on a real host is never taken."""
    from urllib.parse import urlsplit
    here = urlsplit(url)
    if not (here.hostname or "").endswith(".trycloudflare.com"):
        return None
    for w in hooks or []:
        at = urlsplit(str(w.get("webhookURL") or ""))
        if ((at.hostname or "").endswith(".trycloudflare.com")
                and at.hostname != here.hostname and at.path == here.path
                # `?feed=`: the tracked wallets' own webhook is another one.
                and at.query == here.query
                and w.get("webhookID")):
            return w
    return None


async def sync_webhook(client: httpx.AsyncClient) -> str:
    """Push the current address lists to Helius so new wallets actually
    stream: the tracked wallets' own webhook (every type) FIRST, then the
    main one (SWAP and UNKNOWN by default, `transfer_feed.main_types`), whose set
    depends on whether the first is live (`main_webhook_addresses`). One
    webhook-list read serves both.

    The main one is EDITED only when its fingerprint changed (`_main_fp`):
    against the in-memory one, or after a restart the durable copy (read
    and written off the event loop) -- and only while Helius still lists
    the webhook, so one deleted out of band is created again."""
    import transfer_feed as TF
    if not (config.HELIUS_KEY and config.PUBLIC_URL):
        # No network either way: the transfer feed only records that it is
        # OFF, so /health says so rather than UNKNOWN.
        TF.note_main(0, with_tracked=False, ok=None,
                     why="HELIUS_API_KEY or PUBLIC_URL unset")
        return ("webhook not synced (PUBLIC_URL unset); tracked feed "
                + await sync_transfers_webhook(client))
    url = f"{config.PUBLIC_URL}/helius"
    # The registry of eighty-nine wallets is NOT here any more: nobody chose
    # them, and every one of their swaps was a Helius delivery that no alert
    # used. What streams is what somebody is tracking, plus watched pools.
    if not (personal.tracked_addresses("solana") or watch.pools()):
        TF.note_main(0, with_tracked=False, ok=None,
                     why="nothing tracked or watched")
        return ("webhook not synced (nothing tracked or watched); tracked feed "
                + await sync_transfers_webhook(client))
    base = f"https://api.helius.xyz/v0/webhooks?api-key={config.HELIUS_KEY}"
    cur, why = await _helius_hooks(client, base)
    # The tracked wallets' own webhook FIRST: whether it is live decides
    # what the main one carries. Reusing the list read above costs no
    # second GET (a list that could not be read, it reads again itself).
    got = await sync_transfers_webhook(client, cur=cur)
    addrs = main_webhook_addresses()
    tracked = personal.tracked_addresses("solana")
    with_tracked = bool(tracked) and bool(set(tracked) & set(addrs))
    fp = _main_fp(addrs)
    edited = None
    try:
        held = TF.main_fingerprint() == fp
        if cur is None and not held:
            # An error body is not "no webhooks": creating one here would
            # be a duplicate (release review, the transfers webhook).
            raise RuntimeError(f"webhook list {why}")
        mine = (None if cur is None
                else next((w for w in cur if w.get("webhookURL") == url), None))
        # Unchanged: nothing new since a push that landed (an unreadable
        # list is then no reason to call the webhook broken -- the
        # transfers webhook reads it the same way), or Helius lists it and
        # the durable fingerprint says it already carries this set.
        unchanged = (held if cur is None else bool(mine) and (
            held or await asyncio.to_thread(TF.stored_main) == fp))
        if unchanged:
            ok, edited = True, False
            out = (f"webhook unchanged ({len(addrs)} addresses"
                   + ("" if with_tracked
                      else ", tracked wallets on their own feed") + ")")
        else:
            body = {"webhookURL": url,
                    "transactionTypes": list(TF.main_types()),
                    "accountAddresses": addrs, "webhookType": "enhanced",
                    "txnStatus": TF.TXN_STATUS}
            if config.WEBHOOK_SECRET:
                body["authHeader"] = config.WEBHOOK_SECRET
            # Never matched above, so `unchanged` cannot be claimed for it.
            mine = mine or _dead_tunnel_hook(cur, url)
            if mine:
                r = await client.put(
                    f"https://api.helius.xyz/v0/webhooks/{mine['webhookID']}"
                    f"?api-key={config.HELIUS_KEY}", json=body, timeout=40)
            else:
                r = await client.post(base, json=body, timeout=40)
            ok = r.status_code < 300
            edited = ok
            if ok:
                # Durable, off the loop: the next boot compares against it.
                await asyncio.to_thread(TF.store_main, fp)
            out = (f"webhook synced ({len(addrs)} addresses"
                   + ("" if with_tracked else ", tracked wallets on their own feed")
                   + ")" if ok else
                   f"webhook sync failed: {r.status_code}"
                   + (" (Helius quota exhausted)" if _quota_refused(r) else ""))
    except Exception as e:
        ok = False
        # A list unread because the allowance is used up says so, not
        # "RuntimeError" -- the owner has to act on it.
        out = (f"webhook not synced: {why}" if cur is None and why
               and str(why).startswith(_quota_reason_prefix())
               else f"webhook sync error: {type(e).__name__}")
    try:
        TF.note_main(len(addrs), with_tracked=with_tracked, ok=ok,
                     why=None if ok else out, fingerprint=fp, edited=edited)
    except Exception:                                        # noqa: BLE001
        pass
    return f"{out}; tracked feed {got}"


#: Helius' answers that mean "your plan / this request will not do that" --
#: a refusal to record as UNSUPPORTED with its words, not a blip to retry.
_REFUSALS = (400, 401, 402, 403, 404, 405, 409, 422)


def _helius_words(r) -> str:
    """Helius' reason, with the key and any URL taken out (/health shows
    it)."""
    try:
        body = r.json()
        why = (body.get("error") or body.get("message") or str(body)) \
            if isinstance(body, dict) else str(body)
    except Exception:                                        # noqa: BLE001
        why = getattr(r, "text", "") or ""
    why = str(why)
    if config.HELIUS_KEY:
        why = why.replace(config.HELIUS_KEY, "…")
    return f"{r.status_code}: {redact(why)[:160]}"


#: One transfers-webhook sync or removal at a time, per event loop. Two at
#: once -- the boot sync and the worker's resync on a first deploy, or a
#: dashboard Track and a Telegram /add -- both read "no webhook" and both
#: POSTed, and every later PUT and DELETE touched only the first (release
#: review): the duplicate billed every transfer twice and outlived "removed".
_transfers_mutex: tuple | None = None


def _transfers_lock() -> asyncio.Lock:
    global _transfers_mutex
    loop = asyncio.get_running_loop()
    if _transfers_mutex is None or _transfers_mutex[0] is not loop:
        _transfers_mutex = (loop, asyncio.Lock())
    return _transfers_mutex[1]


def _quota_reason_prefix() -> str:
    from audit import helius_quota as HQ
    return HQ.REASON


def _raw_body(r) -> str:
    """A response's body as text, for the quota check (`helius_quota`)."""
    t = getattr(r, "text", "") or ""
    if t:
        return str(t)
    try:
        import json as _json
        return _json.dumps(r.json())
    except Exception:                                        # noqa: BLE001
        return ""


def _quota_refused(r) -> bool:
    """Did Helius refuse this because the alert key's allowance is used up
    ("max usage reached")? Trips the process-wide state, so every later
    webhook sync, history read and walk skips its call instead of being
    refused again (PRODUCTION 2026-10-14: 2,748 refused calls in ~40 min)."""
    from audit import helius_quota as HQ
    return HQ.observe(HQ.ALERT, _raw_body(r),
                      status=getattr(r, "status_code", None))


async def _helius_hooks(client, base: str) -> tuple:
    """(Helius' webhook list, None), or (None, why) when it could not be
    read. Reported (release review): `cur if isinstance(cur, list) else []`
    read a 429 / JSON 5xx error body as "there are no webhooks" -- the
    removal then recorded REMOVED while the webhook kept delivering, and the
    sync POSTed a duplicate. A list Helius did not return is not empty.

    While the alert key's allowance is used up the list is not asked for at
    all (no request): the why is "Helius quota exhausted (HELIUS_API_KEY)",
    which /health's `transfers_webhook.why` then shows. Every EDIT here
    follows a list read, so this one gate stops the PUT/POST/DELETE too."""
    from audit import helius_quota as HQ
    gate = HQ.admit(HQ.ALERT)
    if gate == HQ.SKIP:
        return None, HQ.reason(HQ.ALERT)
    if gate == HQ.PROBE:
        from audit.helius import quota_probe
        try:
            await quota_probe(client, config.HELIUS_KEY, HQ.ALERT)
        except Exception as e:                               # noqa: BLE001
            return None, (redact(str(e)) if isinstance(e, HQ.QuotaExhausted)
                          else type(e).__name__)
    try:
        r = await client.get(base, timeout=40)
    except Exception as e:                                   # noqa: BLE001
        return None, type(e).__name__
    try:
        cur = r.json()
    except Exception:                                        # noqa: BLE001
        cur = None
    if r.status_code != 200 or not isinstance(cur, list):
        if _quota_refused(r):
            return None, f"{HQ.reason(HQ.ALERT)}: {_helius_words(r)}"
        return None, _helius_words(r)
    return cur, None


async def _drop_hooks(client, hooks: list) -> str | None:
    """DELETE each webhook given; None when every one went, else Helius'
    words for the first refusal."""
    for h in hooks:
        r = await client.delete(
            f"https://api.helius.xyz/v0/webhooks/{h['webhookID']}"
            f"?api-key={config.HELIUS_KEY}", timeout=40)
        if r.status_code >= 300:
            _quota_refused(r)
            return _helius_words(r)
    return None


async def sync_transfers_webhook(client: httpx.AsyncClient,
                                 cur: list | None = None) -> str:
    """The SECOND Helius webhook: tracked wallets only, EVERY type.

    Reported: "the bot didn't alert ... if wallet sold any, or it took
    profits, or transferred". The main webhook is SWAP-only and shared with
    watched pools, so a plain wallet-to-wallet transfer never arrived, and
    adding a type there would bill a credit for it on every watched pool.
    This one carries exactly `personal.tracked_addresses`.

    `transfer_feed.TYPES` = ["ANY"], not ["TRANSFER"] (owner, 2026-10-10:
    a tracked wallet's exits at 2.5x and 0.1x reached the dashboard and no
    room). A sell Helius does not type as SWAP reached neither webhook and
    entered `trades` only through a history backfill, which never alerts.
    `app.hook` reads legs from every delivery, so such a sell now reaches
    `app.evaluate` live. While this webhook is SYNCED the main one drops
    the tracked wallets (`main_webhook_addresses`), so a swap is delivered
    once; `sync_webhook` syncs this one first for exactly that reason.

    Helius' free plan allows a handful of webhooks (legacy plans one); each
    EDIT costs 100 credits and each delivery one. So it is PUT only when the
    tracked set actually changed (a fingerprint of the sorted list, and the
    live webhook compared after a restart), and a refusal is recorded as
    UNSUPPORTED with Helius' own words, redacted -- never the key.
    `TRACK_TRANSFERS=0` switches it off. State: `transfer_feed.state()`.

    OFF means OFF AT HELIUS. Switching it off, or untracking the last
    wallet, used to record OFF in memory and leave the webhook in place --
    still delivering, at a credit each, every transfer of the last address
    list it was given, while /health said OFF. Now the webhook is DELETED
    (once: "removed" is remembered, so a resync while off asks nothing).

    `cur` is the webhook list the caller already read successfully (it
    saves a GET when it shows this webhook). A list that does NOT show it
    is read again under the lock before anything is created, a list that
    could not be read is ERROR -- never "none exists" -- and a duplicate
    found at Helius is deleted, keeping the first.
    """
    import hashlib
    import transfer_feed as TF
    if not (config.HELIUS_KEY and config.PUBLIC_URL):
        TF.note(TF.OFF, why="HELIUS_API_KEY or PUBLIC_URL unset")
        return "off (PUBLIC_URL unset)"
    addrs = sorted(personal.tracked_addresses("solana"))
    if not TF.enabled() or not addrs:
        why = ("TRACK_TRANSFERS is off" if not TF.enabled()
               else "nothing is tracked")
        return await _remove_transfers_webhook(client, cur, why)
    secret = config.WEBHOOK_SECRET or ""
    types = list(TF.TYPES)
    # The types are inside the fingerprint, so the switch from TRANSFER to
    # ANY is pushed once -- one 100-credit edit after the deploy -- and an
    # unchanged boot after that edits nothing (the durable copy matches).
    fp = hashlib.sha256(("\n".join(addrs) + "|" + hashlib.sha256(
        secret.encode()).hexdigest() + "|" + ",".join(types) + "|"
        + TF.TXN_STATUS).encode()).hexdigest()[:24]
    url = f"{config.PUBLIC_URL}/helius?feed={TF.FEED}"
    # "Unchanged" only while Helius still LISTS the webhook. Reported
    # (review): deleted out of band (the Helius dashboard, or another
    # process with the same key), the in-memory SYNCED kept the tracked
    # wallets off the main webhook too, so their swaps reached neither. A
    # list the caller already read and that lacks it falls through to the
    # locked path, which re-creates it.
    listed = cur is None or any(w.get("webhookURL") == url for w in cur or [])
    if listed and TF.state()["state"] == TF.SYNCED and TF.fingerprint() == fp:
        return f"unchanged ({len(addrs)} addresses)"
    base = f"https://api.helius.xyz/v0/webhooks?api-key={config.HELIUS_KEY}"
    async with _transfers_lock():
        # Another sync may have finished while this one waited.
        if (listed and TF.state()["state"] == TF.SYNCED
                and TF.fingerprint() == fp):
            return f"unchanged ({len(addrs)} addresses)"
        try:
            mine = [w for w in (cur or []) if w.get("webhookURL") == url]
            if not mine:
                cur, why = await _helius_hooks(client, base)
                if cur is None:
                    TF.note(TF.ERROR, addresses=len(addrs),
                            why=f"could not read the webhook list: {why}")
                    return "error (webhook list unreadable)"
                mine = [w for w in cur if w.get("webhookURL") == url]
            extra = await _drop_hooks(client, mine[1:])
            dup = (f"; a duplicate could not be removed: {extra}"
                   if extra else "")
            # After a restart the in-memory fingerprint is gone. The webhook
            # still listed at Helius plus the DURABLE fingerprint of what it
            # was last told (the secret is inside it, so a rotated one is
            # pushed) is enough to skip a 100-credit edit. The list view
            # cannot be compared itself: it omits the address list.
            if mine and TF.stored() == fp:
                TF.note(TF.SYNCED, addresses=len(addrs), fingerprint=fp,
                        synced=True, why=dup or None)
                return f"synced ({len(addrs)} addresses, no edit needed)"
            body = {"webhookURL": url, "transactionTypes": types,
                    "accountAddresses": addrs, "webhookType": "enhanced",
                    "txnStatus": TF.TXN_STATUS}
            if secret:
                body["authHeader"] = secret
            if not mine and (old := _dead_tunnel_hook(cur, url)):
                mine = [old]
            if mine:
                r = await client.put(
                    f"https://api.helius.xyz/v0/webhooks/{mine[0]['webhookID']}"
                    f"?api-key={config.HELIUS_KEY}", json=body, timeout=40)
            else:
                r = await client.post(base, json=body, timeout=40)
            if r.status_code < 300:
                TF.store(fp)
                TF.note(TF.SYNCED, addresses=len(addrs), fingerprint=fp,
                        synced=True, why=dup or None)
                return f"synced ({len(addrs)} addresses)"
            if _quota_refused(r):
                # The allowance, not the plan: ERROR (it comes back with a
                # new key), never UNSUPPORTED.
                TF.note(TF.ERROR, addresses=len(addrs),
                        why=f"{_quota_reason_prefix()}: {_helius_words(r)}")
                return f"error ({r.status_code}, Helius quota exhausted)"
            state = TF.UNSUPPORTED if r.status_code in _REFUSALS else TF.ERROR
            TF.note(state, addresses=len(addrs), why=_helius_words(r))
            return f"{state.lower()} ({r.status_code})"
        except Exception as e:                               # noqa: BLE001
            TF.note(TF.ERROR, why=type(e).__name__)
            return f"error ({type(e).__name__})"


async def _remove_transfers_webhook(client, cur, why: str) -> str:
    """Delete the transfers webhook at Helius -- every copy of it -- once,
    and say OFF only when nothing is left delivering. A refused delete, or
    a webhook list that could not be read, is ERROR with Helius' words:
    /health must not claim OFF while transfers are still billed."""
    import transfer_feed as TF
    if TF.stored() == TF.REMOVED:
        TF.note(TF.OFF, addresses=0, why=why)
        return f"off ({why})"
    url = f"{config.PUBLIC_URL}/helius?feed={TF.FEED}"
    base = f"https://api.helius.xyz/v0/webhooks?api-key={config.HELIUS_KEY}"
    async with _transfers_lock():
        if TF.stored() == TF.REMOVED:
            TF.note(TF.OFF, addresses=0, why=why)
            return f"off ({why})"
        try:
            mine = [w for w in (cur or []) if w.get("webhookURL") == url]
            if not mine:
                # "Not there" is decided on a list read under the lock: one
                # read before it may predate a sync that just created it.
                cur, err = await _helius_hooks(client, base)
                if cur is None:
                    TF.note(TF.ERROR,
                            why=f"could not read the webhook list: {err}")
                    return "error (webhook list unreadable)"
                mine = [w for w in cur if w.get("webhookURL") == url]
            refused = await _drop_hooks(client, mine)
            if refused:
                TF.note(TF.ERROR, why=f"could not remove it: {refused}")
                return "error (remove refused)"
            TF.store(TF.REMOVED)
            TF.note(TF.OFF, addresses=0, why=f"{why}; webhook removed")
            return f"off ({why}; removed)"
        except Exception as e:                               # noqa: BLE001
            TF.note(TF.ERROR, why=f"could not remove it: {type(e).__name__}")
            return f"error ({type(e).__name__})"


def _scope_title(scope, uid) -> str | None:
    """The group a personal list belongs to, for the heading. None for a DM."""
    if int(scope) == int(uid or 0):
        return None
    for c in access.chats():
        if str(c.get("id")) == str(scope):
            return c.get("title") or c.get("name") or "a group"
    return "a group"


async def _resync_if_changed(client, before: set) -> None:
    if personal.tracked_addresses("solana") != before:
        print("[tracked]", await sync_webhook(client))


PAGE = 12          # full addresses are long; keep under Telegram's 4096 cap


def _fmt_w(n: int, a: str, w: dict, show_tier: bool = True) -> str:
    """Numbered entry: stats first, then the address alone so it copies clean."""
    import alerts
    parts = []
    if show_tier:
        parts.append(f"{w.get('tier', '?')}-tier")
    st = alerts.stats_line(w)
    if st:
        parts.append(st)
    return f"<b>{n}.</b> {' · '.join(parts)}\n<code>{a}</code>"


def _page_args(args: list[str]) -> tuple[str | None, int]:
    """Accepts '/list', '/list a', '/list 2', '/list a 2' in any order."""
    tier, page = None, 1
    for x in args:
        if x.upper() in ("A", "B"):
            tier = x.upper()
        elif x.isdigit():
            page = max(1, int(x))
    return tier, page


def _rows(kind: str, tier: str | None) -> list:
    """Sorted wallet rows for /list or /top, optionally filtered by tier."""
    rows = [(a, w) for a, w in store.all().items()
            if not tier or w.get("tier") == tier]
    if kind == "top":
        rows.sort(key=lambda kv: -(kv[1].get("realized_sol_pnl") or 0))
    else:
        rows.sort(key=lambda kv: (kv[1].get("tier", "Z"),
                                  -(kv[1].get("realized_sol_pnl") or 0)))
    return rows


def _nav(kind: str, tier: str | None, page: int, pages: int) -> dict | None:
    """Arrow keyboard. callback_data must stay under Telegram's 64 bytes."""
    if pages < 2:
        return None
    t = tier or "-"
    row = []
    if page > 1:
        row.append({"text": "◀", "callback_data": f"p|{kind}|{t}|{page - 1}"})
    row.append({"text": f"{page} / {pages}", "callback_data": "noop"})
    if page < pages:
        row.append({"text": "▶", "callback_data": f"p|{kind}|{t}|{page + 1}"})
    return {"inline_keyboard": [row]}


def _paged(kind: str, tier: str | None, page: int) -> tuple[str, dict | None]:
    rows = _rows(kind, tier)
    total = len(rows)
    pages = max(1, (total + PAGE - 1) // PAGE)
    page = max(1, min(page, pages))
    lo = (page - 1) * PAGE
    chunk = rows[lo:lo + PAGE]
    label = ("Most profitable" if kind == "top" else "Tracked wallets")
    if tier:
        label = f"{tier}-tier" + (" · most profitable" if kind == "top" else " wallets")
    head = f"<b>{label}</b> — {total} wallet(s)"
    if pages > 1:
        head += f"   ·   page {page}/{pages}"
    body = "\n\n".join(_fmt_w(lo + i + 1, a, w, show_tier=not tier)
                       for i, (a, w) in enumerate(chunk))
    return f"{head}\n\n{body}", _nav(kind, tier, page, pages)


async def handle_callback(client: httpx.AsyncClient, cq: dict) -> None:
    """Arrow presses edit the message in place instead of spamming the chat."""
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    mid = msg.get("message_id")
    access.touch(chat_id, ((cq.get("from") or {}).get("username")
                           or (cq.get("from") or {}).get("first_name")))
    await tg(client, "answerCallbackQuery", callback_query_id=cq.get("id"))
    if not chat_id:
        return
    # Buttons outlive access. A keyboard sent while a room was unlocked keeps
    # working after its access is taken back or lockdown closes it -- and a
    # custom client can send any callback data for a message it can see. So a
    # press counts only where a typed command would: in an allowed room, or
    # from the owner (whose own callbacks check `is_admin` below). Anything
    # else is acknowledged, so the spinner stops, and does nothing -- a
    # tracking button in a locked room no longer starts spending provider
    # calls, and a list button no longer pages through tracked wallets.
    if (not access.is_allowed(chat_id)
            and not access.is_admin((cq.get("from") or {}).get("id"))):
        return
    # Who pressed it, for the buttons that take something away from a whole
    # room. A press is anonymous otherwise, and "somebody cleared the
    # watchlist" is not an answer anyone can act on.
    _from = cq.get("from") or {}
    pressed_by = ("@" + _from["username"] if _from.get("username")
                  else html.escape(_from.get("first_name") or "someone"))

    # Tracking buttons share the "a:" prefix but are handled HERE, before the
    # audit router sees them. audit/ imports no service by design -- that
    # direction is what keeps the whole layer deletable -- so the one prefix
    # that needs a service is peeled off first.
    if data.startswith("a:tk:"):
        await _track_callback(client, data.split(":"), chat_id, mid,
                              who=pressed_by)
        return

    # Audit buttons carry an "a:" prefix so the two keyboards cannot collide.
    if await audit_cmd.handle_callback(client, data, chat_id, mid, tg,
                                      _from.get('id'), who=pressed_by,
                                      has_photo=bool(msg.get("photo"))):
        return

    # /flaglist: paging, removing one, and adding one by hand. Open to
    # everybody, unlike the access panels above -- flagging is a shared job.
    if data.startswith("fl|"):
        parts = data.split("|")
        who_id = (cq.get("from") or {}).get("id")
        who = ("@" + (cq.get("from") or {}).get("username", "")
               if (cq.get("from") or {}).get("username")
               else html.escape((cq.get("from") or {}).get("first_name") or "someone"))
        if parts[1] == "noop":
            return
        page = int(parts[2] or 0)
        if parts[1] == "add":
            sent = await tg(client, "sendMessage", chat_id=chat_id,
                            text=flaglist.ASK, parse_mode="HTML",
                            reply_markup={"force_reply": True, "selective": True,
                                          "input_field_placeholder": "address kind note"})
            asked = ((sent or {}).get("result") or {}).get("message_id")
            if asked:
                flaglist.ask_manual(chat_id, asked, who_id)
            return
        if parts[1] == "rm":
            wallet = parts[3]
            row = flags.get(wallet)
            if not row:
                pass                      # already gone; fall through and redraw
            elif not flaglist.may_remove(row, who, access.is_admin(who_id)):
                await tg(client, "sendMessage", chat_id=chat_id, parse_mode="HTML",
                         text=f"That one was flagged by "
                              f"{html.escape(str(row.get('by') or 'someone'))}. "
                              "They can remove it, or an admin can.")
                return
            else:
                flags.clear(wallet)
        text_, kb = flaglist.panel(page)
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text_, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb)
        return

    # Outbound messages waiting on the owner. Anything the bot wants to say to
    # rooms that did not ask for it stops here first.
    if data.startswith("bc|"):
        _, what, bid = (data.split("|") + ["", ""])[:3]
        uid = (cq.get("from") or {}).get("id")
        if not access.is_admin(uid):
            return
        row = broadcast.get(bid)
        if not row:
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     text="<i>That proposal is gone.</i>", parse_mode="HTML")
            return
        if what == "who":
            names = {str(r["id"]): (r.get("title") or r.get("who") or r["id"])
                     for r in access.chats()}
            await tg(client, "sendMessage", chat_id=chat_id, parse_mode="HTML",
                     text=broadcast.recipients(row, names))
            return
        if what == "no":
            broadcast.settle(bid, "discarded", uid)
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     text="🚫 <b>Discarded.</b> Nothing was sent.",
                     parse_mode="HTML", reply_markup={"inline_keyboard": []})
            return
        if what == "ok":
            # Claimed before anything is sent, so a double tap cannot send it
            # twice -- the same race that once produced two changelogs.
            if not broadcast.settle(bid, "sending", uid):
                return
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     text="📤 <i>Sending…</i>", parse_mode="HTML",
                     reply_markup={"inline_keyboard": []})
            sent = await send_broadcast(client, bid)
            broadcast.settle(bid, "sent", uid, sent)
            n = len(row.get("chats") or [])
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     parse_mode="HTML",
                     text=(f"✅ <b>Sent to {sent} of {n}.</b>"
                           + ("" if sent == n else
                              "\n<i>The rest could not be reached — removed, "
                              "blocked, or gone.</i>")))
        return

    # A departure that is already running: change it, keep it, or call it off.
    if data.startswith("tb|"):
        _, what, arg = (data.split("|") + ["", ""])[:3]
        uid = (cq.get("from") or {}).get("id")
        if not access.is_admin(uid):
            return
        if what == "keep":
            at = access.leaving_at(chat_id)
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     parse_mode="HTML", reply_markup={"inline_keyboard": []},
                     text=(f"✅ <b>Unchanged.</b> Still leaving {_stamp(at)}."
                           if at else "<i>Nothing is scheduled here.</i>"))
            return
        if what == "off":
            gone = access.cancel_leave(chat_id)
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     parse_mode="HTML", reply_markup={"inline_keyboard": []},
                     text=("✅ <b>Cancelled — the bot is staying.</b>" if gone
                           else "<i>Nothing was scheduled here.</i>"))
            return
        if what == "set":
            try:
                secs = int(arg)
            except (TypeError, ValueError):
                return
            at = access.schedule_leave(chat_id, secs, by=uid)
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     parse_mode="HTML", reply_markup={"inline_keyboard": []},
                     text=f"⏳ <b>Moved.</b> Leaving {_stamp(at)}.\n\n"
                          "<i>Access here ends when it goes.</i>")
        return

    # The access list: two tabs, paging, and taking access back.
    if data.startswith("cl|"):
        parts = data.split("|")
        uid = (cq.get("from") or {}).get("id")
        if not access.is_admin(uid):
            return
        if parts[1] == "noop":
            return
        kind, page = parts[2], int(parts[3])

        if parts[1] == "home":
            text, kb = chatlist.chooser()
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     text=text, parse_mode="HTML", disable_web_page_preview=True,
                     reply_markup=kb)
            return

        # Schedule a departure from a chat the owner is not in. /terminatebot
        # only ever worked from inside the room, which is no use for a private
        # server somebody is testing the bot in.
        if parts[1] == "term":
            target = parts[4]
            row = next((r for r in access.chats() if str(r["id"]) == str(target)), {})
            text, kb = chatlist.leave_options(
                kind, page, target, row.get("title") or row.get("who") or target)
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     text=text, parse_mode="HTML", reply_markup=kb)
            return
        if parts[1] == "go":
            target, span = parts[4], parts[5]
            try:
                cid = int(target)
            except (TypeError, ValueError):
                return
            if config.CHAT_IDS and cid in config.CHAT_IDS:
                # The home rooms are where the alerts land. Removing the bot
                # from one should be a deliberate act in Telegram, not a tap.
                await tg(client, "answerCallbackQuery", callback_query_id=cq.get("id"),
                         text="That is a home room.", show_alert=True)
                return
            if span == "now":
                try:
                    await tg(client, "sendMessage", chat_id=cid, text=LEAVING_NOW,
                             parse_mode="HTML")
                except Exception:
                    pass          # say goodbye if we can; leave either way
                try:
                    await tg(client, "leaveChat", chat_id=cid)
                except Exception as e:
                    print("[leave now]", cid, type(e).__name__, e)
                access.forget(cid)
            else:
                secs = _leave_span(span)
                if not secs:
                    return
                at = access.schedule_leave(cid, secs, by=uid)
                try:
                    await tg(client, "sendMessage", chat_id=cid, parse_mode="HTML",
                             text=f"⏳ <b>This bot is leaving on {_stamp(at)}.</b>\n\n"
                                  "<i>Access here ends when it goes. Ask "
                                  f"{OWNER} if that is not what you expected.</i>")
                except Exception as e:
                    print("[leave notice]", cid, type(e).__name__, e)
            text, kb = chatlist.panel(kind, page)
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     text=text, parse_mode="HTML", disable_web_page_preview=True,
                     reply_markup=kb)
            return

        # Ask, then act. Revoke sits one tap from Terminate and takes access
        # back for good -- the row, the schedule and the greeting all go, and
        # returning needs a code somebody has to issue.
        if parts[1] == "revq":
            text, kb = chatlist.revoke_confirm(kind, page, parts[4])
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     text=text, parse_mode="HTML", disable_web_page_preview=True,
                     reply_markup=kb)
            return

        if parts[1] == "rev":
            target = parts[4]
            access.forget(target)
            try:
                await tg(client, "sendMessage", chat_id=int(target),
                         text=dmusers.revoked_notice(OWNER), parse_mode="HTML",
                         disable_web_page_preview=True)
            except Exception as e:
                print("[revoke] could not notify", target, type(e).__name__, e)
        text, kb = chatlist.panel(kind, page)
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb)
        return

    # /dmuser: paging, and taking somebody's access back.
    if data.startswith("du|"):
        parts = data.split("|")
        uid = ((cq.get("from") or {}).get("id"))
        if not access.is_admin(uid):
            return
        if parts[1] == "noop":
            return
        if parts[1] == "rev":
            target = parts[2]
            access.forget(target)
            try:
                await tg(client, "sendMessage", chat_id=int(target),
                         text=dmusers.revoked_notice(OWNER), parse_mode="HTML",
                         disable_web_page_preview=True)
            except Exception as e:
                # Logged, not swallowed. A bare pass here hid a wrong attribute
                # name for a whole release: the revocation worked, the person was
                # never told, and nothing anywhere said why.
                print("[revoke] could not notify", target, type(e).__name__, e)
        page = int(parts[2]) if parts[1] == "p" else 0
        text, kb = dmusers.panel(page)
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb)
        return

    # The setup read, and the button that ends it.
    if data.startswith("su|"):
        parts = data.split("|")
        if parts[1] == "ok":
            access.set_agreed(chat_id)
            notify.fire(client, tg, "setup", chat=(cq.get("message") or {}).get("chat"),
                        user=cq.get("from"))
            await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                     text="✅ <b>You are set up.</b>" + '\n\n'
                          + "Everything works from here. <code>/help</code> "
                            "for what it can do.",
                     parse_mode="HTML", reply_markup={"inline_keyboard": []})
            # No "keep the eighty-four?" question any more: a new chat starts
            # with nothing tracked, and nothing to inherit.
            return
        page = int(parts[2]) if len(parts) > 2 else 0
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=intro.page(page), parse_mode="HTML",
                 disable_web_page_preview=True, reply_markup=intro.keyboard(page))
        return

    # Landing choices offered at the end of setup.
    if data.startswith("go|"):
        where = data.split("|", 1)[1]
        if where == "track":
            uid = ((cq.get("from") or {}).get("id"))
            text, kb = tracked.panel(chat_id, uid, where=_scope_title(chat_id, uid))
        else:
            uid = ((cq.get("from") or {}).get("id"))
            which = "audit" if where == "audit" else "home"
            text = helpmenu.panel(which, is_admin=uid in ADMIN_IDS)
            kb = helpmenu.keyboard(which, is_admin=uid in ADMIN_IDS)
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb)
        return

    if data.startswith("tpw|"):
        # /topwallets' period switch: the same card, redrawn in place.
        # Admin-only like the command: a period button on a card an admin
        # posted must not become a way for anyone else to page the
        # system-wide leaderboard.
        if not access.is_admin((cq.get("from") or {}).get("id")):
            await tg(client, "answerCallbackQuery",
                     callback_query_id=cq.get("id"),
                     text="Only an admin can change this view.",
                     show_alert=False)
            return
        text, kb = _topwallets_card(data.split("|", 1)[1])
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb or {"inline_keyboard": []})
        return

    if data.startswith("ttr|"):
        # /toptraders paging: "ttr|<run id>|<page>". The stored run is
        # re-read, never re-walked, so anyone in the room may page it.
        parts = (data.split("|") + ["", ""])[:3]
        try:
            run_id, page = int(parts[1]), int(parts[2] or 0)
        except ValueError:
            return
        text, kb = _toptraders_page(run_id, page)
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb or {"inline_keyboard": []})
        return

    if data.startswith("st|"):
        adv = data == "st|adv"
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=_settings_card(chat_id, advanced=adv), parse_mode="HTML",
                 disable_web_page_preview=True, reply_markup=_settings_keyboard(adv))
        return

    # [➕ Track Wallet] on a candidate card that .395 already sent. No new
    # card is sent (candidates are reviewed on the dashboard since .396),
    # but a button sitting in the chat must still do what it says.
    # `wallet_import.track` is the one implementation the dashboard uses too.
    if data.startswith("wc|"):
        parts = (data.split("|") + ["", ""])[:3]
        uid = _from.get("id")
        if parts[1] != "t" or not parts[2].isdigit():
            return
        if not uid:
            await reply(client, chat_id, ANON_LIST, None)
            return
        from services import wallet_import as _wi
        cand = _wi.candidate_by_id(int(parts[2]))
        if not cand:
            await reply(client, chat_id, "⚠️ That candidate is no longer on "
                        "record — it went 14 days without another winner.",
                        None)
            return
        before = personal.tracked_addresses("solana")
        got = _wi.track(cand, chat_id, uid, by=pressed_by)
        if not got.get("ok"):
            await reply(client, chat_id,
                        f"⚠️ {html.escape(str(got.get('outcome')))}", None)
            return
        text, kb = tracked.added_card(got["entry"], got["address"],
                                      got["outcome"], chat_id, uid)
        await reply(client, chat_id, text, None, markup=kb)
        await _resync_if_changed(client, before)
        return

    if data.startswith("tw|"):
        parts = (data.split("|") + ["", "", "", "", ""])[:6]
        uid = ((cq.get("from") or {}).get("id"))
        if not uid:
            return
        owner = parts[5]
        scope_raw = parts[1]
        if not scope_raw.lstrip("-").isdigit():
            # A card from before per-person lists (tw|setup, tw|all, tw|on...).
            # "Follow all" and the shared list no longer exist, so every old
            # button opens the presser's own list rather than doing nothing.
            scope, action, arg, check = chat_id, "p", "0", ""
        else:
            scope, action, arg, check = int(scope_raw), parts[2], parts[3], parts[4]
        if action == "noop":
            return
        before = personal.tracked_addresses("solana")
        where = _scope_title(scope, uid)
        # In the group itself (.176): the card is edited where it is. The
        # list is (scope, owner); a member pressing someone else's card gets
        # THEIR own list as a new message here, and the owner's card is left
        # alone -- a press must never draw one person's list over another's.
        if owner.isdigit() and int(owner) and int(owner) != int(uid):
            text, kb = tracked.panel(scope, uid, where=where)
            await reply(client, chat_id, text, None, markup=kb)
            return
        text, kb = tracked.handle(scope, uid, action, arg, check, where=where)
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb)
        await _resync_if_changed(client, before)
        return

    # Buttons on /walletalerts cards already sitting in chats. That command has
    # been folded into /trackedwallets, but a card someone scrolls back to
    # should still work rather than do nothing when tapped.
    if data.startswith("wa|"):
        parts = data.split("|")
        if parts[1] == "p":
            secs = int(parts[2])
            alertprefs.pause(chat_id, secs)
            said = (f"Alerts paused here for {secs // 3600}h."
                    if secs else "Alerts paused here until you resume them.")
        else:
            alertprefs.resume(chat_id)
            said = "Alerts resumed here."
        uid = ((cq.get("from") or {}).get("id"))
        # IT SAYS WHAT IT DID, in the room where it did it. This wrote the
        # group's alert setting and then hit `if chat_id != uid: return`
        # -- the guard sits BELOW the write for a good reason, since the
        # setting belongs to the room and anyone in it may change it, but
        # the return left a tap with no redraw, no confirmation and no
        # acknowledgement at all. In a group that is a button that
        # silently turns the room's alerts off, which is the one thing a
        # button must never do.
        await tg(client, "answerCallbackQuery", callback_query_id=cq.get("id"),
                 text=said, show_alert=False)
        if chat_id != uid:
            return
        text, kb = tracked.panel(chat_id, uid)
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb)
        return

    if data.startswith("h|"):
        which = data.split("|", 1)[1]
        uid = ((cq.get("from") or {}).get("id"))
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=helpmenu.panel(which, is_admin=uid in ADMIN_IDS),
                 parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=helpmenu.keyboard(which,
                                                is_admin=uid in ADMIN_IDS))
        return
    if not data.startswith("p|"):
        return
    try:
        _, kind, tier, page = data.split("|")
    except ValueError:
        return
    text, kb = _paged(kind, None if tier == "-" else tier, int(page))
    await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
             text=text, parse_mode="HTML", disable_web_page_preview=True,
             reply_markup=kb or {"inline_keyboard": []})


async def handle_membership(client: httpx.AsyncClient, mcm: dict) -> None:
    """Added to a group, or someone opened a DM.

    Whoever did it is owed an immediate answer about whether the bot works here
    and what to do if not — a silent bot in a locked chat is one nobody can work
    out how to turn on.
    """
    chat = mcm.get("chat") or {}
    status = ((mcm.get("new_chat_member") or {}).get("status"))
    was = ((mcm.get("old_chat_member") or {}).get("status"))
    if status not in ("member", "administrator") or not chat.get("id"):
        return
    cid = chat["id"]

    # Promoted in a room it was already in. This is the moment plain commands
    # start being delivered here -- Telegram withholds them from a privacy-mode
    # bot that is not an admin -- and it is worth saying out loud, because the
    # room has probably been typing them into silence.
    if (status == "administrator" and was in ("member", "restricted")
            and not config.BOT_READS_ALL):
        await reply(client, cid,
                    "✅ <b>Admin here now, so plain commands work.</b>\n\n"
                    "<code>/price &lt;mint&gt;</code> and the rest no longer need "
                    "my handle, and pasting a contract address on its own works "
                    "again.")
        if access.is_allowed(cid) and access.has_agreed(cid):
            return
    # The same three steps as a DM, because being added to a group is the same
    # moment: nobody in the room has been told what this is either, and the
    # people who will read it are mostly not whoever added it.
    notify.fire(client, tg, "added", chat=chat, user=mcm.get("from"))
    if not access.is_allowed(cid):
        access.mark_greeted(cid)
        # Joined (or promoted) as ADMIN: plain commands DO arrive, so the
        # greeting carries no "only commands addressed to me" hint. It did,
        # straight after "Admin here now, so plain commands work" above --
        # two consecutive messages saying opposite things.
        await reply(client, cid, intro.greeting(
            OWNER, chat.get("type"), is_admin=(status == "administrator")))
    elif not access.has_agreed(cid):
        await reply(client, cid, intro.page(0), None, markup=intro.keyboard(0))
    else:
        await reply(client, cid, helpmenu.panel("home"), None,
                    markup=helpmenu.keyboard("home"))


# Every command the router answers to, so a typo can be pointed at the
# real one -- and so the LOCK GATE answers it at all.
#
# DERIVED FROM WHAT IS PUBLISHED, not typed a second time. A command
# missing here is not a cosmetic gap: the gate answers only
# `private or (addressed and cmd in KNOWN)`, and the silence it falls
# through to is the signal this code reserves for "the message was
# never delivered -- privacy mode, not this gate". Four published
# commands (walletalpha, dailyreport, deployerstatus, flaglist) were
# missing, so a locked group asking for one got the symptom of a
# different problem entirely.
#
# Hand-maintaining a second list of the same facts is the drift this
# repo loses releases to; publishing a command now adds it here by
# construction, and `_EXTRA_KNOWN` is only for the ones that route but
# are deliberately not in Telegram's "/" menu (aliases, admin verbs).
_EXTRA_KNOWN = (
    "home", "info", "holdercount", "dormantlist",
    "cluster", "lock", "selftest", "announce", "usage",
    "terminatebot", "lockdown",
    # Routed and NOT in the "/" menu. Checked against the previous
    # hand-written list rather than assumed: deriving the set is only
    # safe if nothing it used to contain quietly drops out.
    "flags", "walletalerts", "testalert",
)


def _known_commands() -> tuple:
    try:
        import setup_telegram as _st
        published = tuple(c[0] for c in
                          (list(_st.COMMANDS) + list(_st.ADMIN_COMMANDS)))
    except Exception:                                        # noqa: BLE001
        # The gate must not depend on an import. A locked group going
        # silent because a helper module moved would be this bug again
        # with a different cause.
        published = ()
    return tuple(dict.fromkeys(published + _EXTRA_KNOWN))


KNOWN = _known_commands()


def _nick_usage() -> str:
    return ("🏷 <b>Nickname a wallet</b>" + NL2
            + "<code>/nick &lt;wallet&gt; &lt;name&gt;</code> sets it, "
            + "<code>/nick &lt;wallet&gt;</code> clears it." + NL2
            + "<i>One name per wallet, shown on every card, the dashboard "
            + "and exports. The address stays its identity.</i>")


def _nick_command(args: list, uid) -> str:
    """/nick <wallet> <name> sets the wallet's ONE nickname; /nick <wallet>
    clears it (section 38). Same store as the dashboard's pencil, so a name
    set here is on the next card and the next page load."""
    if not args or not personal.chain_of(args[0]):
        return _nick_usage()
    addr = personal.norm(args[0])
    name = " ".join(args[1:]).strip()
    try:
        from data import nicknames as _nicknames
        before = _nicknames.get(addr)
    except Exception:                                        # noqa: BLE001
        return "⚠️ <i>Nicknames are not available: the store is not open.</i>"
    who = f"telegram:{uid}" if uid else "telegram"
    if not name:
        if not before:
            return (f"<code>{html.escape(addr)}</code> has no nickname." + NL2
                    + "<i>Nothing was changed.</i>")
        _nicknames.clear(addr)
        return (f"🏷 Nickname <b>{html.escape(before)}</b> cleared from "
                f"<code>{html.escape(addr)}</code>." + NL2
                + "<i>Cards and the dashboard show the address again.</i>")
    if not _nicknames.set(addr, name, by=who):
        return "⚠️ <i>The nickname could not be saved.</i>"
    now = _nicknames.get(addr) or name
    return (f"🏷 <code>{html.escape(addr)}</code> is now "
            f"<b>{html.escape(now)}</b>"
            + (f" <i>(was {html.escape(before)})</i>"
               if before and before != now else "")
            + NL2 + "<i>On every card, the dashboard and exports.</i>")


# Commands that work in a locked chat, because they are how it stops being one.
def _flag_usage() -> str:
    """What /flag accepts, built from the kinds themselves.

    Generated rather than written out, so adding a kind cannot leave the help
    describing a different set from the one the command accepts.
    """
    kinds = "\n".join(f"<code>{k}</code> — {v['help']}"
                      for k, v in flags.KINDS.items())
    return ("🏷 <b>Flag a wallet</b>\n\n"
            "<code>/flag &lt;address&gt; &lt;what&gt;</code> <i>and an optional note</i>\n"
            "<code>/unflag &lt;address&gt;</code> · <code>/flags</code> <i>lists them</i>\n\n"
            "<b>What it can be</b>\n" + kinds + "\n\n"
            "<i>Example: </i><code>/flag 7xKq…dR2 kol OGTANT</code>\n"
            "<i>Anyone here can flag. Whoever set one can take it back.</i>")


def esc_(v) -> str:
    return html.escape(str(v), quote=False)


NL2 = '\n\n'

# The ids Telegram puts in `from` when there is no person to name: an
# anonymous group admin (GroupAnonymousBot), a channel posting into its linked
# group (Channel_Bot) and Telegram's own service account. A personal list is
# keyed (chat, user), so treating one of these as a user would give every
# anonymous admin in a group ONE shared list -- each could read, rename and
# switch alerts on the others' wallets, which is the exact inheritance
# per-person lists exist to end.
ANON_SENDERS = frozenset({1087968824, 136817688, 777000})


def _invoker(msg: dict) -> int | None:
    """The person who typed this, or None when Telegram does not say.

    Every command that shows or changes a personal list resolves its owner
    HERE, from the message's own `from`. Never from a reply, a mention or the
    chat: in a group each member's list is theirs alone.
    """
    if msg.get("sender_chat"):
        return None
    frm = msg.get("from") or {}
    uid = frm.get("id")
    if not uid or frm.get("is_bot") or int(uid) in ANON_SENDERS:
        return None
    return int(uid)


ANON_LIST = ("⚠️ <i>Telegram did not say who sent that — an anonymous admin "
             "or a channel has no list of its own. Send it as yourself to "
             "see or change yours.</i>")


def _my_list_line(chat_id, me) -> str:
    """/status's one line about the invoker's OWN list in this chat.

    `personal.listing(chat, user)` and nothing else: the webhook set
    (`tracked_addresses`) is every list in every chat, and printing its size
    here told each group member the whole bot's count as theirs.
    """
    if not me:
        return "Your list — <i>send /status as yourself to see it</i>"
    try:
        rows = personal.listing(chat_id, me)
    except Exception:                                        # noqa: BLE001
        return "Your list — <i>could not be read just now</i>"
    if not rows:
        return ("Your list here — <b>empty</b> "
                "<i>· /add &lt;wallet&gt; &lt;name&gt; starts one</i>")
    tracking = sum(1 for _, e in rows if e.get("tracking"))
    # The list's own rule (`tracked._alerting`): switched on AND a category
    # that can fire. Counting the switch alone counted an entry with every
    # box unticked, which /trackedwallets says sends nothing.
    alerting = sum(1 for _, e in rows if tracked._alerting(chat_id, e))
    return (f"Your list here — <b>{len(rows)}</b> saved · {tracking} tracking "
            f"· {alerting} with alerts on")


def _status_lines(chat_id, me, registry=()) -> list[str]:
    """/status's body down to the routing line, each figure what it is.

    * The counter is `db.stats()['alerts']`, whose only writer is
      `app.py`'s `db.log_alert` -- once per LANDED tracked-wallet BUY, in
      every room together. It was labelled "alerts sent", which read as this
      room's every card (sells, exits, watches, confluence, follow-ups).
    * The buy bar shown is the one `trackprefs.clears` applies: this room's
      USD bar, else a SOL bar it set itself, else the USD default with the
      SOL floor named as what it is (the bar for an UNPRICED buy). It
      printed `min_buy_sol` as "min buy here", beside /settings showing the
      dollar bar that actually governs.
    * Confluence size is per chat (`PER_CHAT_KEYS`, enforced by `app.py`
      through `trackprefs.setting`); it printed the global. The window is
      global (worked out once before any room is considered) and says so.
    """
    try:
        s = db.stats(24)
        day = (f"last 24h: {s['events']} swaps seen · {s['alerts']} "
               "tracked-wallet buy cards (all rooms)")
    except Exception:                                        # noqa: BLE001
        # An unreadable counter is not "0 swaps": say it failed.
        day = "last 24h: <i>the counters could not be read just now</i>"
    try:
        own = trackprefs.overrides(chat_id)
        if "min_buy_usd" in own:
            bar = f"<b>{_setting_words('min_buy_usd', own['min_buy_usd'])}</b> <i>(yours)</i>"
        elif "min_buy_sol" in own:
            bar = f"<b>{_setting_words('min_buy_sol', own['min_buy_sol'])}</b> <i>(yours)</i>"
        else:
            bar = (f"<b>{_setting_words('min_buy_usd', trackprefs.setting(chat_id, 'min_buy_usd'))}</b>"
                   f" <i>· unpriced: {_setting_words('min_buy_sol', trackprefs.setting(chat_id, 'min_buy_sol'))}</i>")
        size = trackprefs.setting(chat_id, "cluster_min_wallets")
    except Exception:                                        # noqa: BLE001
        bar = "<i>could not be read just now</i>"
        size = config.CLUSTER_MIN_WALLETS
    return (["📊 <b>STATUS</b>", "", _my_list_line(chat_id, me), *registry,
             "", day,
             f"buy bar here: {bar}",
             f"confluence here: {size}+ wallets in "
             f"{config.CONFLUENCE_WINDOW_MIN}m (window shared by every chat)",
             f"routing to {len(CHAT_IDS)} chat(s)"])


def _wallet_card(chat_id, me, args: list) -> str:
    """/wallet <address> [ethereum|base], from the ledger.

    The name shown is the INVOKER's own name for the wallet (`me` in this
    chat), never anybody else's: another member having saved it is not
    something this card may reveal.
    """
    from audit import chains as _chains
    raw = args[0]
    kind = personal.chain_of(raw)
    if not kind:
        return ("⚠️ That is not a Solana or EVM wallet address." + NL2
                + "usage: <code>/wallet &lt;address&gt; [ethereum|base]</code>")
    addr = personal.norm(raw)
    mine = personal.get(chat_id, me, addr) if me else None
    name = (mine or {}).get("name") or None
    want = args[1].lower() if len(args) > 1 else ""
    if kind == "solana":
        chains_ = ["solana"]
    elif want in ("ethereum", "eth", "base"):
        chains_ = ["base" if want == "base" else "ethereum"]
    else:
        # An EVM address exists on every EVM chain at once. Read each one
        # RayTrack keeps wallet history for and show the one with trades,
        # naming the other, rather than guessing a chain and showing its
        # emptiness as the wallet's record.
        chains_ = [c.key for c in _chains.EVM_CHAINS]
    try:
        from services import wallet_terminal as _wt
    except Exception:                                        # noqa: BLE001
        return audit_render.wallet_record_card(
            None, addr, chain=chains_[0], name=name,
            reason="wallet records are not available here")
    reads = [(c, _wt.quick(c, addr)) for c in chains_]
    ok = [(c, q) for c, q in reads if q and q.get("ok")]
    if not ok:
        why = next((q.get("reason") for _, q in reads if q and q.get("reason")),
                   None)
        return audit_render.wallet_record_card(None, addr, chain=chains_[0],
                                               name=name, reason=why)

    def seen(q):
        return (q.get("financials") or {}).get("trades") or 0
    traded = [(c, q) for c, q in ok if seen(q)]
    pick = max(traded, key=lambda cq: seen(cq[1])) if traded else ok[0]
    others = [c for c, _ in traded if c != pick[0]]
    # Section 46: the stored verdict for the chain shown, one primary-key
    # read; only for a wallet with recorded trades, because the evaluator
    # never assesses one without (a verdict over nothing is no verdict).
    v_read, verdict = (_stored_verdict(pick[0], addr) if seen(pick[1])
                       else (False, None))
    return audit_render.wallet_record_card(
        pick[1], addr, chain=pick[0], name=name,
        searched=[c for c, _ in ok], others=others,
        verdict=verdict, verdict_read=v_read)


def _topwallets_card(period: str) -> tuple[str, dict]:
    """/topwallets and its period buttons: `services.top_wallets` rendered.

    The periods are the ones top_wallets offers (it has no 7d), and an
    unknown one is answered as 30d by the service -- the card prints the
    period it actually got back, so the label can never disagree with the
    figures under it.
    """
    try:
        from services import top_wallets as _top
        res = _top.top_wallets(period=period, limit=10)
    except Exception as e:                                   # noqa: BLE001
        # Never a stack trace into a room, and never an empty list: a store
        # that would not answer is not "no top wallets".
        print("[topwallets]", type(e).__name__, str(e)[:160])
        return ("🏆 <b>TOP WALLETS</b>" + NL2
                + "<i>Top wallets could not be read just now. That is a "
                  "failed read, not an empty list.</i>", None)
    got = res.get("period") or period
    return (audit_render.top_wallets_card(res),
            audit_render.top_wallets_keyboard(res.get("periods")
                                              or getattr(_top, "PERIODS", ()),
                                              got))


def _toptraders_page(run_id: int, page: int = 0) -> tuple[str, dict | None]:
    """A stored /toptraders run, one page of it. Store reads only: a page
    button never walks the chain again."""
    try:
        from services import top_traders as _tt
        res = _tt.result(int(run_id))
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders]", type(e).__name__, str(e)[:160])
        res = None
    if not res:
        return ("🏅 <b>TOP TRADERS</b>" + NL2
                + "<i>That run could not be read just now. A failed read, "
                  "not an empty list.</i>", None)
    return (audit_render.top_traders_card(res, page),
            audit_render.top_traders_keyboard(res.get("run_id"), page,
                                              len(res.get("rows") or [])))


SCAN_USAGE = ("usage: <code>/scan &lt;contract address&gt; "
              "[notable|traders|both]</code>")


def _scan_mode(args) -> str | None:
    """The mode `/scan <CA> [word]` asks for (`wallet_discovery.
    scan_mode_of`): "both" with no word -- today's scan -- and None for a
    word that names no mode. Without the store the words still parse."""
    word = args[1] if args and len(args) > 1 else None
    try:
        from services import wallet_discovery as _wd
        return _wd.scan_mode_of(word)
    except Exception:                                        # noqa: BLE001
        w = str(word or "").strip().lower()
        return {"": "both", "both": "both", "notable": "notable",
                "traders": "traders"}.get(w)


async def _toptraders_start(client, chat_id, mid, msg, chat, uid, token,
                            chain_word, *, source: str) -> None:
    """ONE start for a typed top-traders walk -- `/toptraders <CA>` (source
    TELEGRAM) and `/scan <CA> traders` (SCAN_TRADERS): the same UNSUPPORTED
    card for EVM, the stored page for a walk the reuse rule allows
    (`top_traders.reusable_for_any_ask`), the BUSY card while another walk
    runs (no scan spent), then ONE scan spent, ONE market read for the pool
    (30, or 100 above a verified $50M cap), the progress message with that
    pool's budget, and the walk off the handler."""
    from services import top_traders as _tt
    tt_chain = _tt.chain_of(token, chain_word)
    ok_, why_ = _tt.supported(tt_chain)
    if not ok_ or (token or "").lower().startswith("0x"):
        await reply(client, chat_id, audit_render.top_traders_card(
            {"token": token, "chain": tt_chain, "state": _tt.UNSUPPORTED,
             "why": why_ or "that is an EVM address, not a Solana mint"}), mid)
        return
    prior = _tt.recent_run(tt_chain, token)
    if _tt.reusable_for_any_ask(prior):
        text_, kb_ = _toptraders_page(prior["id"], 0)
        await reply(client, chat_id, text_, mid, markup=kb_)
        return
    if _tt.busy():
        await reply(client, chat_id, audit_render.top_traders_card(
            {"token": token, "chain": tt_chain, "state": _tt.BUSY,
             "why": "another top-traders walk is running; try again in "
                    "a minute"}), mid)
        return
    allowed, left = quota.spend(chat_id, "scan")
    if not allowed:
        await reply(client, chat_id, quota.denied("scan"), mid)
        return
    pool = await _tt.read_pool(tt_chain, token, client=client)
    sent_ = await reply(client, chat_id, audit_render.top_traders_progress(
        token, tt_chain, _tt.walk_budget(_tt.pool_size(pool))), mid)
    pmid = ((sent_ or {}).get("result") or {}).get("message_id")
    _frm = msg.get("from") or {}
    asyncio.create_task(_toptraders_finish(
        client, chat_id, pmid, tt_chain, token, {
            "telegram_id": uid, "username": _frm.get("username"),
            "name": " ".join(x for x in (_frm.get("first_name"),
                                         _frm.get("last_name")) if x)
            or None, "chat_id": chat_id, "chat_type": chat.get("type")},
        source=source, pool=pool))


async def _toptraders_finish(client, chat_id, mid, chain, token, identity, *,
                             source: str = "TELEGRAM",
                             pool: dict | None = None):
    """The walk, off the webhook handler: it reads up to twenty Helius pages
    (25 at the large pool) and Telegram redelivers an update whose handler
    is still running. The progress message is edited into the card, or
    into the reason it failed -- never left saying "reading" forever.
    `source` is the door (TELEGRAM for /toptraders, SCAN_TRADERS for
    `/scan <CA> traders`: its traders join Discovery's All wallets); `pool`
    the decision the handler already read (None: `run` reads it)."""
    try:
        from services import top_traders as _tt
        ctx = {"mode": "traders"} if source == "SCAN_TRADERS" else None
        res = await _tt.run(chain, token, source=source, identity=identity,
                            pool=pool, context=ctx)
        if res.get("start") == _tt.OK or res.get("run_id"):
            text = audit_render.top_traders_card(res, 0)
            kb = audit_render.top_traders_keyboard(
                res.get("run_id"), 0, len(res.get("rows") or []))
        else:
            text, kb = audit_render.top_traders_card(
                {**res, "token": token, "chain": res.get("chain") or chain}), None
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders]", type(e).__name__, str(e)[:160])
        # The walk's own chain word, as asked ("evm" for an 0x token with
        # none): the card decides what it may name (`render._tt_chain`). A
        # `chain_for` here turned "evm" into the Base default and headed an
        # Ethereum token's card "Base" (the review).
        text, kb = audit_render.top_traders_card(
            {"token": token, "chain": chain, "state": "FAILED",
             "why": "the walk stopped on an internal error"}), None
    if mid:
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True,
                 reply_markup=kb or {"inline_keyboard": []})
    else:
        await reply(client, chat_id, text, markup=kb)

UNLOCK_CMDS = {"redeem"}

LEAVING_NOW = ("👋 Leaving now. Access here is revoked, so adding this bot back "
               "will need a fresh code.")

USAGE_TERMINATE = ("usage: <code>/terminatebot 5d</code> · <code>2h</code> · "
                   "<code>30m</code> · <code>now</code> · <code>cancel</code>")


def _stamp(ts) -> str:
    return time.strftime("%b %d at %H:%M UTC", time.gmtime(int(ts)))
# ...and the ones an admin needs to mint a code or check what is unlocked. Note
# what is NOT here: scan, walletcheck, watch, status, list, top. Being an admin
# does not make an unauthorised room authorised.
# selftest is here too: a diagnostic that only runs once everything else
# already works is a diagnostic for the wrong day.
ADMIN_UNLOCK_CMDS = {"newcode", "chats", "lock", "terminatebot", "selftest",
                     "dmuser", "lockdown", "health"}

# Commands only the owner can run. Listed so a stranger typing one gets a plain
# refusal: falling through to the near-miss handler produced "No /newcode. Did
# you mean /newcode?", which is worse than silence and worse than a refusal.
# Note what is NOT here any more: add, remove and set. Each of those acts on
# the chat it is typed in -- which wallets this room follows and where its own
# thresholds sit -- so the room decides, not the bot's owner.
ADMIN_ONLY = {"lockdown", "newcode", "chats", "lock", "terminatebot", "selftest", "dmuser",
              "usage", "credits", "health", "state", "announce", "post",
              "dmusers", "users", "leavein", "diagnose", "checkup",
              # The system registry. Shown to everybody it read as "the
              # wallets you track" -- the inheritance per-person lists end.
              "list", "top",
              # SYSTEM-WIDE LEADERBOARD. Its rows come from the shared trade
              # ledger, which every person's privately tracked wallets feed:
              # shown to any room, it would hand one user's research to
              # another. Section 47 of the brief, and the reason /list and
              # /top above are admin-only too.
              "topwallets", "topwallet",
              # Operations. Routing decides what every room hears, so a
              # non-admin changing it would change other people's rooms.
              "notifications", "notify", "routing", "ops", "opsstatus",
              "qa", "dashboardqa",
              # Stops a bulk scan an admin started (bulk scans are admin-only).
              "cancelscan",
              # The ONE nickname every card, list and file shows (section
              # 38). A member's own name stays in their own list (/add).
              "nick"}

NOT_ADMIN_DAILY = (
    "🔒 <b>Not that part.</b>" + '\n\n'
    + "<code>/dailyreport</code> on its own shows this room's report and is "
    + "open to everybody here. Sending it to the room, or reading another "
    + "chat's, is limited to whoever runs the bot." + '\n\n'
    + "<i>Try</i> <code>/dailyreport</code><i> with nothing after it.</i>")

NOT_ADMIN = ("🔒 <b>That one is not for you.</b>" + '\n\n'
             + "It is limited to whoever runs this bot." + '\n\n'
             + "<i>Everything you can use is in</i> <code>/help</code>.")


def _near(cmd: str) -> str | None:
    """The command they probably meant. Prefix matches first — "walletscan" is a
    wrong ending on a right beginning, which edit distance ranks poorly."""
    for k in KNOWN:
        if k != cmd and (k.startswith(cmd[:6]) or cmd.startswith(k[:6])):
            return k
    hit = [h for h in difflib.get_close_matches(cmd, KNOWN, n=2, cutoff=0.7) if h != cmd]
    return hit[0] if hit else None


#: The one parser of a paste's addresses (`audit.command`), re-exported so
#: Telegram and the dashboard read a paste identically.
extract_all_token_addresses = audit_cmd.extract_all_token_addresses

#: The words a bulk paste may carry for its mode (`/scan <ca> <ca> notable`).
_BULK_MODE_WORDS = {"both": "both", "holders": "notable", "notable": "notable",
                    "traders": "traders"}


def _bulk_mode(words) -> str:
    """The mode a bulk paste asked for: the first mode word in it, else
    "both" (holders + top traders)."""
    for w in words or []:
        m = _BULK_MODE_WORDS.get(str(w).strip().lower())
        if m:
            return m
    return "both"


async def _bulk_scan_start(client: httpx.AsyncClient, chat: dict, uid, mid,
                           addrs: list, mode: str, who: str) -> None:
    """BULK SCAN from Telegram (owner, 2026-10-17): resolve each 0x
    address's chain (one at a time, bounded), queue the paste as ONE job
    (`discovery_queue.enqueue_bulk_scans`), and answer with ONE status card
    whose message the worker edits as the batch moves and when it ends
    (`app._bulk_reports`). Runs as a task: the webhook never waits on it."""
    chat_id = chat["id"]
    try:
        from services import discovery_queue as Q
        resolved: dict = {}
        for a in addrs:
            if not a.lower().startswith("0x"):
                continue
            try:
                ch = await asyncio.wait_for(audit_evm.resolve_chain(client, a), 10)
            except Exception:                                # noqa: BLE001
                ch = None
            key = getattr(ch, "key", ch)
            if key:
                resolved[a] = key
        out = await asyncio.to_thread(Q.enqueue_bulk_scans, addrs, None, mode,
                                      who, resolved=resolved,
                                      meta={"source": "TELEGRAM"})
        if not (out or {}).get("batch_id"):
            await reply(client, chat_id, audit_render.bulk_scan_refused(out or {}), mid)
            return
        rep = await asyncio.to_thread(Q.bulk_report, int(out["batch_id"]))
        dash = (f"{config.PUBLIC_URL}/admin/discovery" if config.PUBLIC_URL
                else None)
        got = await reply(client, chat_id,
                          audit_render.bulk_scan_card(rep or {}, dashboard=dash), mid)
        msg_id = ((got or {}).get("result") or {}).get("message_id") \
            if isinstance(got, dict) else None
        if msg_id:
            Q.set_job_meta(int(out["batch_id"]), chat_id=chat_id,
                           message_id=int(msg_id), progress_at=int(time.time()),
                           progress_n=0)
    except Exception as e:                                   # noqa: BLE001
        print("[bulk scan]", type(e).__name__, str(e)[:120])
        await reply(client, chat_id, "The bulk scan could not be queued: "
                    f"{html.escape(type(e).__name__)}.", mid)


async def _offer_watch(client: httpx.AsyncClient, chat: dict, text: str, mid) -> None:
    """One address in the message, and offer whatever it actually is.

    A mint and a wallet are both 44 base58 characters, so this used to offer to
    watch whatever was pasted -- including a wallet somebody had shared to say
    "this is so-and-so", which got asked how long to watch it for. One RPC call
    settles which it is, and the offer follows.
    """
    # CA, not B58. A pasted Ethereum or Base contract used to fall through this
    # test and get silence -- reported as "it is not taking the ca pasted to
    # scan on base", which read like a Base fault and was really this line:
    # `0x...` is not base58, so the address never reached any chain code at all.
    found = [w for w in re.split(r"[\s,]+", text) if CA.match(w)]
    if len(found) != 1:
        return  # two addresses, or none: a guess would be worse than silence
    addr = found[0]
    if watch.is_watching(addr, chat["id"]):
        return

    if audit_evm.is_evm(addr):
        kind, _on = await audit_evm.identify(client, addr)
    else:
        kind = await watch.identify(addr)
    if kind == "mint":
        await reply(client, chat["id"], audit_render.watch_offer(addr), mid,
                    markup=audit_render.watch_offer_keyboard(addr, watch.OFFERS))
    elif kind == "wallet":
        await reply(client, chat["id"], audit_render.wallet_offer(addr), mid,
                    markup=audit_render.wallet_offer_keyboard(addr))
    # Anything else -- a pool, a program, an address with nothing behind it --
    # gets no prompt. There is nothing useful to offer and a wrong guess is
    # worse than silence.


async def watchlist_card(client: httpx.AsyncClient, chat_id: int,
                         page=1) -> tuple[str, dict | None]:
    """/watchlist as (text, keyboard), one page of it. The command and the
    page arrows (`a:W:pg:n`) both draw it here."""
    rows = watch.watching(chat_id)
    # Only the page on screen is priced: the list has no limit, and opening
    # it must not cost a market read for every token in it.
    page, _pages, shown = audit_render.watch_page(rows, page)
    # Priced on demand, and only when someone actually asks -- the
    # alternative is storing a cap that goes stale the moment it is written.
    #
    # Every index gets asked, as it must: this used to be DexScreener alone,
    # which refuses most calls from this one IP, and a refused row loses
    # both its cap and its "since watched" move -- the reason the list is
    # opened at all -- while reading exactly like a token with no market.
    #
    # But asking each row through the whole chain made a ten-row list up to
    # thirty calls. So: DexScreener per row first, because a row it answers
    # carries the same numbers that token's own card will show. Then ONE
    # GeckoTerminal call for every row it refused, instead of a call each.
    # Then Jupiter for whatever is still blank, per row, because Jupiter is
    # the only index that has a launchpad token before its curve migrates
    # and those are exactly the tokens a watchlist is full of -- there are
    # usually none left by this point, and dropping it would regress the
    # newest tokens to keep the oldest ones cheap.
    if rows:
        # §11. The STORE first, and only then a provider.
        #
        # Opening a list is not a reason to spend a provider call per row.
        # The performance sweep already writes a market snapshot for every
        # token it measures, so for anything this bot has alerted on the
        # number is already here -- one query for the whole list, no
        # provider call, no rate limit, and it works during a DexScreener
        # cooldown when the live chain below would return nothing at all.
        #
        # Ten minutes, because a watchlist answers "roughly where is this
        # now" rather than "what is the price this second"; anything older
        # falls through to the live chain exactly as before. The age
        # travels with the row so the card can say how fresh it is instead
        # of implying it is current.
        SNAPSHOT_FRESH = 600
        try:
            from data import repo as _repo
            snaps = _repo.latest_snapshots(
                [(chain_for(t["mint"], t.get("chain")), t["mint"])
                 for t in shown if t.get("mint")])
        except Exception:                            # noqa: BLE001
            snaps = {}
        if snaps:
            from data.models import norm_address as _norm
            nowts = int(time.time())
            for t in shown:
                ch = chain_for(t.get("mint"), t.get("chain"))
                s = snaps.get((ch, _norm(ch, t.get("mint") or "")))
                age = nowts - int((s or {}).get("ts") or 0) if s else None
                if s and s.get("mcap_usd") and age is not None \
                        and age <= SNAPSHOT_FRESH:
                    t["mcap"] = s["mcap_usd"]
                    t["mcap_age"] = age

        # Part 35: then the bot's OWN recent reading, before any provider.
        # The watch sweep keeps the last market read per token in
        # `market._cache`; a row the store had nothing fresh for is very
        # often one the sweep read a few minutes ago. Same ten-minute bar,
        # and the age travels with the row just as a snapshot's does.
        nowts = int(time.time())
        for t in shown:
            if t.get("mcap"):
                continue
            hit = market._cache.get(t.get("mint") or "")
            if hit and isinstance(hit[1], dict) and hit[1].get("marketCap"):
                age = nowts - int(hit[0])
                if 0 <= age <= SNAPSHOT_FRESH:
                    t["mcap"] = hit[1]["marketCap"]
                    t["mcap_age"] = age

        async def dex(t):
            try:
                t["mcap"] = (await market.get_market(client, t["mint"]) or {}).get("marketCap")
            except Exception:
                t["mcap"] = None
        # Only the rows the store and the cache could not answer.
        await asyncio.gather(*(dex(t) for t in shown if not t.get("mcap")))

        if blanks := [t for t in shown if not t.get("mcap")]:
            try:
                # The chains are known here -- each watch recorded one --
                # so pass them. Without the map gecko_caps has to probe
                # every EVM network per token, which is the call it exists
                # to avoid.
                caps = await market.gecko_caps(
                    client, [t["mint"] for t in blanks],
                    on={t["mint"]: t.get("chain") for t in blanks})
            except Exception:
                caps = {}
            for t in blanks:
                t["mcap"] = caps.get(t["mint"])

        # Solana only, for the same reason market_for skips it: Jupiter
        # knows nothing about an EVM contract, and asking is a wasted call
        # that reports its silence as if the token were the problem.
        #
        # Tested for Solana rather than against Base. It read `!= "base"`,
        # which was the whole truth while Base was the only other chain and
        # became wrong the day Ethereum arrived -- every Ethereum row went
        # to Jupiter, which is exactly the call the line exists to prevent.
        # A row written before the field existed has no chain and is Solana.
        #
        # ONE call for the lot, not one per row. Measured against the live
        # endpoint before relying on it -- 2/2, 4/4 and 8/8 mints returned,
        # caps agreeing with the single reads to 0.013% -- because
        # CLAUDE.md records DexScreener's multi-address endpoint looking
        # exactly like a batch and silently capping at 30 pairs. A full
        # ten-row watchlist that reaches this far went from ten Jupiter
        # calls to two.
        still = [t for t in shown if not t.get("mcap")
                 and chain_for(t.get("mint"), t.get("chain")) == "solana"]
        if still:
            try:
                jrows = await market.jupiter_markets(
                    client, [t["mint"] for t in still])
            except Exception:                        # noqa: BLE001
                jrows = {}
            for t in still:
                t["mcap"] = (jrows.get(t["mint"]) or {}).get("marketCap")
    # Tracking state per row, read in ONE query rather than one per token.
    # The list is opened often and a per-row lookup here is the N+1 the
    # dashboard work spent a release removing; this is the same mistake
    # with a Telegram front end.
    live = tracking_service.tracked_tokens()
    from data.models import norm_address as _norm_t
    for t in shown:
        chain = chain_for(t.get("mint"), t.get("chain"))
        # The STORED spelling: tracking lower-cases an EVM token at its
        # constraint, so a checksummed watch mint read 🔕 beside live
        # tracking.
        if (chat_id, chain, _norm_t(chain, t.get("mint") or "")) in live:
            t["tracking"] = tracking_service.get(chat_id, chain, t["mint"])
        else:
            t["tracking"] = {"tracking": False}
    # §4: one watch system, two views. `watch_service.start` already
    # syncs what this room typed into the engine's token watches; this
    # closes the other direction, so what a TRACKED WALLET'S BUY opened
    # shows up where the operator actually looks. Read here rather than
    # in `render`, which imports nothing from `data/`.
    #
    # Home rooms only: the engine's watchlist is the product's, not a
    # per-chat list, and a room that redeemed a code never asked for it.
    engine_rows = []
    if not config.CHAT_IDS or chat_id in config.CHAT_IDS:
        try:
            from data import universe as _U
            from services import watch_service as _ws_list
            # A hand-added watch whose room watch is over is ENDED here
            # as on the dashboard (`watch_service.manual_ended`): it
            # stayed on this list ~12h as "added by hand".
            _seats = _ws_list.seat_keys()
            # Seats that can ALERT, in any room: an engine row holding
            # one is sending buyer alerts to that room, and the box's
            # "no buyer alerts" would be false about it (the watchlist
            # review, 2026-10-21). This room's own are already left out
            # of the box (`render._engine_watches`' `already`).
            _alerting = _ws_list.seat_keys(alerting_only=True)
            engine_rows = [
                {"symbol": w.get("symbol"), "token": w.get("token"),
                 # THE ENUM STAYS AN ENUM HERE. `audit/render.py`
                 # owns the words; folding `reason` into `why` meant
                 # a watch with no note yet printed RADAR_DISCOVERY.
                 "reason": w.get("reason"),
                 "why": w.get("last_note") or "",
                 "alerting_elsewhere": _ws_list.seated(w.get("token"),
                                                       _alerting)}
                for w in (_U.watches(status="open", limit=40) or [])
                # MANUAL_WATCH BELONGS HERE TOO: a contract added by
                # hand is recorded as one. Without it this list would
                # quietly lose everything the owner added. RADAR_DISCOVERY
                # stays in the set after the radar's retirement because
                # watches opened by it are still open -- a retired source
                # is not a blank one, and a stored row must still render.
                if w.get("reason") in (_U.RADAR_DISCOVERY,
                                       _U.TRACKED_WALLET_BUY,
                                       _U.MANUAL_WATCH)
                and not _ws_list.manual_ended(w, _seats)]
        except Exception as e:                           # noqa: BLE001
            # A card that cannot read the engine says nothing about it.
            # "Nothing found" would be a claim made from our own failure.
            print("[watchlist] engine rows unavailable:",
                  type(e).__name__, str(e)[:120])
    return (audit_render.watch_list(rows, engine=engine_rows, page=page),
            audit_render.watch_list_keyboard(rows, page=page))


async def _watch_command(client: httpx.AsyncClient, cmd: str, args: list,
                         chat: dict, uid, mid) -> None:
    chat_id = chat["id"]

    if cmd in ("watchlist", "watcherlist", "watching", "watches"):
        text, kb = await watchlist_card(client, chat_id, args[0] if args else 1)
        await reply(client, chat_id, text, mid, markup=kb)
        return

    # Who woke up for what. Costs nothing to open: it reads alerts this chat
    # has already been sent, so there is no lookup and no rate limit behind it.
    if cmd in ("dormantlist", "dormants", "sleepers"):
        text, kb = audit_render.dormant_picker(watch.watching(chat_id),
                                               watch.dormant_counts(chat_id))
        await reply(client, chat_id, text, mid, markup=kb)
        return

    if not args or not CA.match(args[0]):
        await reply(client, chat_id,
                    f"usage: <code>/{cmd} &lt;contract address&gt;</code>"
                    + (" <code>[30m|6h|3d]</code>" if cmd == "watch" else "")
                    + "\n\n<i>Solana or Base — it reads which from the "
                      "address.</i>", mid)
        return
    mint = args[0]

    if cmd == "unwatch":
        chain = watch.entry_chain(mint)          # before the entry can go
        ok = await watch.remove(mint, chat_id)
        if ok:
            tracking_service.end_with_watch(chat_id, chain, mint)
            await sync_webhook(client)
            await reply(client, chat_id, "👀 Stopped watching that token.", mid)
            return
        # The mirror of the /remove case, and reachable the same way: these two
        # commands take the same shaped address and do different jobs, so the
        # one that cannot help says which one can rather than a flat refusal.
        # The SENDER's own list: whether somebody else tracks it is not
        # theirs to learn from a hint.
        if uid and personal.get(chat_id, uid, mint):
            await reply(client, chat_id,
                        f"⚠️ <code>{short(mint, 5)}</code> is one of your "
                        "<b>tracked wallets</b>, not a watched token." + NL2
                        + "<i>Remove it with</i> "
                          f"<code>/remove {html.escape(mint)}</code>"
                          "<i>, or see yours with</i> "
                          "<code>/trackedwallets</code><i>.</i>", mid)
            return
        await reply(client, chat_id, "That token is not being watched here.", mid)
        return

    # Duration is optional: none means NO END, until /unwatch (owner,
    # 2026-11-06). Anything unparseable is rejected rather than silently
    # defaulted -- "/watch mint 3x" meant something, and guessing which
    # something is how you get a watch running for a length nobody chose.
    seconds = watch.DEFAULT_SECONDS
    if len(args) > 1:
        seconds = watch.parse_duration(args[1])
        if not seconds:
            await reply(client, chat_id,
                        f"I could not read <code>{html.escape(args[1])}</code> as a "
                        "length of time. Try <code>30m</code>, <code>6h</code> "
                        "or <code>300d</code> — or leave it out to watch until "
                        "<code>/unwatch</code>.", mid)
            return
    await _start_watch(client, chat_id, uid, mint, seconds, mid)


async def _start_watch(client: httpx.AsyncClient, chat_id, uid, mint: str,
                       seconds: int, mid=None) -> None:
    """Hand off to the retrying starter and return at once.

    Detached because placing a watch can now spend a minute retrying, and this
    runs inside the Telegram webhook request -- holding that open makes Telegram
    time out and redeliver the update, which is how one /watch becomes three.
    """
    asyncio.create_task(
        audit_cmd.start_watch(client, tg, chat_id, uid, mint, seconds, reply_to=mid))


def _same_chat(candidate, wanted: str) -> bool:
    """Whether these two name the same chat.

    Ids get copied around in several shapes: with the minus, without it, and
    sometimes as the bare internal id with the -100 supergroup prefix dropped.
    Comparing them as strings meant "1003707400468" did not match
    "-1003707400468", which is the same chat with the sign missing.
    """
    import re as _re
    a = _re.sub(r"\D", "", str(candidate))
    b = _re.sub(r"\D", "", str(wanted))
    if not a or not b:
        return False
    return a == b or a.removeprefix("100") == b or b.removeprefix("100") == a


def _leave_span(text: str) -> int | None:
    """A departure delay. Wider than a watch's: leaving in a month is a sensible
    thing to schedule, watching a token for one is not."""
    import re as _re
    m = _re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|min|mins|h|hr|hrs|hour|hours|d|day|days|w|week|weeks)",
                      (text or "").strip().lower())
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2)
    mult = 60 if unit.startswith("m") and unit != "w" else         3600 if unit.startswith("h") else 604800 if unit.startswith("w") else 86400
    secs = int(n * mult)
    return secs if 60 <= secs <= 365 * 86400 else None


async def _run_selftest(client: httpx.AsyncClient, chat_id, mid) -> None:
    try:
        text = await selftest.run(client, tg, chat_id)
    except Exception as e:
        text = f"❌ The check itself failed: {type(e).__name__}: {e}"
    try:
        await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        await reply(client, chat_id, text)


def _lockdown_card(lifted: bool) -> str:
    """What the rooms are told about a lockdown, once the owner approves it
    (CARD SYSTEM v3, PANEL). Both were hand-built v2 strings with no
    fixture, so the gallery never drew the one message every room gets."""
    from audit import cardkit as kit
    if lifted:
        return kit.card(
            kit.head("done", tag="BACK ON", slot_html="Phooka Wallets"),
            top=["The pause has been lifted and everything works again."],
            foot=[kit.meta(bits=["/help for what it does"])],
            budget=kit.PANEL, name="commands.LOCKDOWN_LIFTED")
    return kit.card(
        kit.head("lockdown", tag="PAUSED", slot_html="Phooka Wallets"),
        top=["This bot has been paused everywhere by its owner. It will not "
             "answer any command until that is lifted."],
        foot=[kit.meta(bits=["Nothing is lost — your access is intact and "
                             "everything resumes when it comes back"])],
        budget=kit.PANEL, name="commands.LOCKDOWN_NOTICE")


LOCKDOWN_NOTICE = _lockdown_card(False)
LOCKDOWN_LIFTED = _lockdown_card(True)

# What the owner is told. It said "Telling them now." -- but `_broadcast`
# only PROPOSES (`propose_broadcast`): the notice waits in the owner's DMs
# for the Send button, and with no reachable admin it stays queued. A reply
# claiming the rooms were being told was a claim about a send that had not
# happened and might never.
_NOTICE_WAITS = ("The notice to them is in your DMs to approve; nothing is "
                 "sent until you press Send.")


def _notice_words(reach: int) -> str:
    # No room outside the home ones means nothing is proposed at all
    # (`propose_broadcast` returns early on an empty list).
    return (_NOTICE_WAITS if reach else
            "No other chat has access, so there is nobody to tell.")


def lockdown_on_reply(reach: int) -> str:
    return (f"🛑 <b>Lockdown on.</b> Every chat except the home rooms is "
            f"closed — {reach} of them. {_notice_words(reach)}")


def lockdown_lifted_reply(reach: int) -> str:
    return ("🟢 <b>Lockdown lifted.</b> Everything is open again where it "
            f"was before. {_notice_words(reach)}")


def sample_alert_hit(now: int) -> dict:
    """/testalert's hit: `audit.sample_alert`'s, in `watch.judge`'s own key
    set (a label the judges write, reasons in the judge's words, a `token`
    snapshot as `watch._token_snapshot` builds it so the market row has Liq
    and 24h) -- the one builder the gallery reads too. Minus `mcapAtWatch`:
    that is a fact about a watching room, and the home rooms watch
    nothing."""
    from audit import sample_alert as _sample
    hit = _sample.watch_alert_hit(
        audit_render.dashboard_wallet_url(config.PUBLIC_URL, "solana",
                                          _sample.OWNER), now=now)
    hit.pop("mcapAtWatch", None)
    return hit


def sample_alert_card(hit: dict) -> tuple[str, dict]:
    """The SAMPLE banner over the card a home room gets for this hit
    (`ops.cards.wallet_alert`), and the copy buttons a real one carries."""
    from ops import cards as _ocards
    card = (_ocards.wallet_alert(hit)
            or "<i>The card could not be drawn for this sample.</i>")
    text = ("🧪 <b>SAMPLE ALERT</b> — not a real signal. Nothing "
            "was bought; this is the card format, rendered by the "
            "same code a real alert uses." + NL2 + card)
    kb = audit_render.alert_keyboard(chain_for(hit.get("mint"), hit.get("chain")),
                                     hit.get("mint"), hit.get("owner"))
    return text, kb


def _lockdown_reach() -> int:
    """The rooms `_broadcast` would propose to: every chat but the home ones."""
    n = 0
    for row in access.chats():
        try:
            cid = int(row["id"])
        except (TypeError, ValueError):
            continue
        if not (config.CHAT_IDS and cid in config.CHAT_IDS):
            n += 1
    return n


def _leaving_card(room: str, at: int, asked: int | None) -> tuple[str, dict]:
    """A departure that is already scheduled, and what to do about it.

    Running the command again used to move the clock silently, so somebody who
    had set three minutes and wanted to check on it quietly got three fresh
    minutes instead. The standing time is shown, with the remaining time
    spelled out, and changing it takes a press.
    """
    left = max(0, at - int(time.time()))
    L = [f"⏳ <b>{room} is already scheduled to lose the bot</b>", "",
         quoted([f"<b>{_left(left)} left</b> · <i>{_stamp(at)}</i>"])]
    kb = [[{"text": "🛑 Cancel departure", "callback_data": f"tb|off|{at}"}]]
    if asked:
        when = int(time.time()) + asked
        L += ["", f"<i>You asked for a new time — that would be "
                  f"{_stamp(when)}.</i>"]
        kb.insert(0, [{"text": f"🔁 Move to {_left(asked)}",
                       "callback_data": f"tb|set|{asked}"},
                      {"text": "✅ Leave it as is", "callback_data": "tb|keep|0"}])
    else:
        kb.insert(0, [{"text": "✅ Leave it as is", "callback_data": "tb|keep|0"}])
    return "\n".join(L), {"inline_keyboard": kb}


async def propose_broadcast(client: httpx.AsyncClient, kind: str, text: str,
                            chats: list, note: str = "") -> str | None:
    """Queue a message for other people's chats, and ask the owner first.

    The bot answering a command is one thing. The bot walking into thirteen
    rooms and starting a conversation is another, and it should not be able to
    do the second on its own -- the addressing notice went out everywhere
    before anybody had read it.
    """
    chats = [int(c) for c in chats]
    if not chats:
        return None
    bid = broadcast.propose(kind, text, chats, note)
    row = broadcast.get(bid)
    reached = 0
    for admin in config.ADMIN_IDS:
        try:
            r = await tg(client, "sendMessage", chat_id=admin,
                         text=broadcast.card(bid, row), parse_mode="HTML",
                         disable_web_page_preview=True,
                         reply_markup=broadcast.keyboard(bid, len(chats)))
            reached += 1 if (r or {}).get("ok") else 0
        except Exception as e:
            print("[broadcast] could not ask", admin, type(e).__name__, e)
    if not reached:
        # Nobody could be asked. It stays queued rather than being sent
        # unapproved -- an unreachable owner is not consent.
        print(f"[broadcast] {bid} queued but no admin could be reached")
    return bid


async def send_broadcast(client: httpx.AsyncClient, bid: str) -> int:
    """Send an approved proposal. Forgiving: some chats will have removed the
    bot, and one unreachable room must not stop the rest."""
    row = broadcast.get(bid) or {}
    sent = 0
    for cid in row.get("chats") or []:
        try:
            r = await tg(client, "sendMessage", chat_id=cid, text=row["text"],
                         parse_mode="HTML", disable_web_page_preview=True)
            if (r or {}).get("ok"):
                sent += 1
                if row.get("kind") == "addressing":
                    access.mark_told(cid, "addressing")
        except Exception as e:
            print("[broadcast] could not reach", cid, type(e).__name__, e)
        await asyncio.sleep(0.05)          # Telegram's own rate limit
    return sent


async def _broadcast(client: httpx.AsyncClient, text: str) -> None:
    """Tell every chat that is not a home room.

    Detached and forgiving: some will have blocked the bot or removed it, and a
    lockdown that half-fails because one chat is unreachable is worse than one
    that tells whoever it can.
    """
    targets = []
    for row in access.chats():
        try:
            cid = int(row["id"])
        except (TypeError, ValueError):
            continue
        if config.CHAT_IDS and cid in config.CHAT_IDS:
            continue
        targets.append(cid)
    # Even this one asks. A lockdown notice is still the bot addressing rooms
    # full of people; the lockdown itself takes effect either way, so the
    # message is the courtesy rather than the mechanism.
    await propose_broadcast(client, "lockdown", text, targets,
                            note="lockdown notice")


async def _privately(client: httpx.AsyncClient, chat_id, uid, mid, text, kb) -> None:
    """Send a page that lists other people to the asker alone.

    These carry handles, chat ids and the codes people used. Asked for in a
    group -- which is where the owner usually is -- rendering it in place shows
    all of that to the room. So it goes to the asker's own chat, and the room is
    told only that it went, with nothing about what was in it.
    """
    if chat_id == uid:                       # already a direct chat
        await reply(client, chat_id, text, mid, markup=kb)
        return
    p = {"chat_id": uid, "text": text, "parse_mode": "HTML",
         "disable_web_page_preview": True}
    if kb:
        p["reply_markup"] = kb
    # `tg` never raises -- it returns ok=False -- so this was a try/except
    # that could not fail: a refused DM still told the room "Sent to your
    # direct messages" and the asker received nothing.
    r = await tg(client, "sendMessage", **p)
    if (r or {}).get("ok"):
        await reply(client, chat_id, "🔒 Sent to your direct messages.", mid)
        return
    await reply(client, chat_id,
                "🔒 That one only goes to a direct message, and I could not "
                "open one with you. Send me <code>/start</code> privately first.",
                mid)


async def _flag_command(client: httpx.AsyncClient, cmd: str, args: list,
                        chat: dict, user: dict | None, mid) -> None:
    """Anyone can say what a wallet is. Anyone can look, and take one back.

    Open to everybody in an unlocked chat rather than to admins: the value is
    that whoever recognises a wallet can record it in the moment, and a queue
    for approval is a queue nobody joins.
    """
    chat_id = chat["id"]
    who = "@" + (user or {}).get("username", "") if (user or {}).get("username")         else html.escape((user or {}).get("first_name") or "someone")

    if cmd in ("flags", "flagged", "flaglist"):
        text, kb = flaglist.panel(0)
        await reply(client, chat_id, text, mid, markup=kb)
        return

    # EITHER CHAIN. This validated with `B58`, and base58 has no "0" --
    # so every EVM address was rejected at the door while the alert path
    # reads flags for EVM buyers on every leg it judges. A wallet you
    # could not flag was a wallet whose flag the watcher kept asking
    # about and never found.
    #
    # And the address is normalised on the way in: EVM lower-cased,
    # Solana never (`data-store.md`). A checksummed write is a flag
    # `flags.get` can never match, which would have been this same bug
    # arriving one layer later.
    if not args or not CA.match(args[0]):
        await reply(client, chat_id, _flag_usage(), mid)
        return
    wallet = args[0]
    if wallet.startswith("0x"):
        wallet = wallet.lower()

    if cmd == "unflag":
        f = flags.get(wallet)
        if not f:
            await reply(client, chat_id, "That wallet is not flagged.", mid)
            return
        # Whoever set it, or an admin. A flag anybody can erase is a flag
        # nobody can rely on.
        if f.get("by") != who and not access.is_admin((user or {}).get("id")):
            await reply(client, chat_id,
                        f"That one was flagged by {esc_(f.get('by') or 'someone')}. "
                        "They can remove it, or an admin can.", mid)
            return
        flags.clear(wallet)
        await reply(client, chat_id, "✅ Flag removed.", mid)
        return

    if len(args) < 2:
        await reply(client, chat_id, _flag_usage(), mid)
        return
    ok, what = flags.set_flag(wallet, args[1], " ".join(args[2:]), who, chat_id)
    if not ok:
        await reply(client, chat_id, what, mid)
        return
    quiet = flags.KINDS[flags.normalise(args[1])]["quiet"]
    await reply(client, chat_id,
                f"🏷 Flagged as <b>{esc_(what)}</b>."
                + ('\n\n' + "<i>Alerts from this wallet are silenced from "
                     "now on.</i>" if quiet
                   else '\n\n' + "<i>Every alert from this wallet will "
                        "say so.</i>"), mid)


async def handle(client: httpx.AsyncClient, msg: dict) -> None:
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    uid = (msg.get("from") or {}).get("id")
    # The owner of any personal list this command reads or writes. `uid` is
    # still what admin checks use; `me` is None for an anonymous sender.
    me = _invoker(msg)
    text = (msg.get("text") or msg.get("caption") or "").strip()
    mid = msg.get("message_id")
    if not chat_id or not text:
        return

    # A contract address with no command attached. Offer rather than act:
    # sharing a token in a group is not a request for two minutes of work and
    # forty wallets, and a bot that scans on sight is a bot that gets muted.
    if not text.startswith("/"):
        if not access.is_allowed(chat_id):
            # A DM is one person talking to the bot and nobody else, so anything
            # they send is addressed to it -- including "hi", which used to get
            # silence. In a group the same rule would answer every message in
            # the room, so there it takes being named: "@thebot" with nothing
            # after it is somebody prodding it to see if it is alive.
            named = (config.BOT_USERNAME
                     and f"@{config.BOT_USERNAME}".lower() in text.lower())
            if (chat.get("type") == "private" or named) and not access.greeted(chat_id):
                access.mark_greeted(chat_id)
                notify.fire(client, tg, "dm" if chat.get("type") == "private" else "blocked",
                            chat=chat, user=msg.get("from"))
                await reply(client, chat_id,
                            intro.greeting(OWNER, chat.get("type")), mid)
            return
        # An answer to the "flag a wallet" prompt. Before the paste handler,
        # which would see the address in it and offer to watch the token.
        rt0 = ((msg.get("reply_to_message") or {}).get("message_id"))
        if rt0 and flaglist.take_manual(chat_id, rt0, uid):
            await _flag_command(client, "flag", text.split(), chat,
                                msg.get("from"), mid)
            return

        # An answer to the Custom-duration prompt, recognised by what it replies
        # to. Checked before the paste handler, which would otherwise see "90m",
        # find no address in it, and drop it on the floor.
        rt = ((msg.get("reply_to_message") or {}).get("message_id"))
        if rt and (pending := watch.take_custom(chat_id, rt, uid)):
            seconds = watch.parse_duration(text)
            if not seconds:
                await reply(client, chat_id,
                            f"I could not read <code>{html.escape(text[:24])}</code> as a "
                            "length of time. Tap <b>⏱ Custom</b> again and try "
                            "<code>90m</code>, <code>6h</code> or <code>3d</code>.", mid)
                return
            await _start_watch(client, chat_id, uid, pending, seconds, mid)
            return
        # TWO OR MORE CONTRACTS PASTED by an admin: one bulk scan, queued
        # and scanned one by one in the background, ONE status card (owner,
        # 2026-10-17). One address keeps exactly what it always did.
        pasted = extract_all_token_addresses(text)
        if len(pasted) >= 2 and access.is_admin(uid):
            _frm = msg.get("from") or {}
            asyncio.create_task(_bulk_scan_start(
                client, chat, uid, mid, pasted, _bulk_mode(text.split()),
                f"@{_frm['username']}" if _frm.get("username") else str(uid)))
            return
        await _offer_watch(client, chat, text, mid)
        return

    # Note that this chat is alive before any gate can turn it away. Somebody
    # stuck on the setup page is still somebody using the bot, and they were the
    # ones showing as "never used it" -- the stamp sat below the gate that was
    # sending them back.
    access.touch(chat_id, ((msg.get("from") or {}).get("username")
                           or (msg.get("from") or {}).get("first_name")))

    parts = text.split()
    head = parts[0].lstrip("/")
    cmd = head.split("@")[0].lower()
    # "/scan@otherbot" is not ours to answer; "/scan@phookabot" very much is.
    suffix = head.split("@")[1].lower() if "@" in head else ""
    addressed = not suffix or suffix == (config.BOT_USERNAME or "").lower()
    args = parts[1:]


    # The lock is on the CHAT, not on the person.
    #
    # It used to let any admin straight through, which meant a group the bot had
    # been dropped into was never asked for a code so long as an admin was the
    # one typing -- and everyone else in the room got to watch it work. Being
    # trusted does not make a room of thirty-two strangers authorised; that is
    # the whole thing a code is for.
    #
    # Admins keep the commands that let them open the door, and nothing else.
    if (not access.is_allowed(chat_id)
            and cmd not in UNLOCK_CMDS
            and not (access.is_admin(uid) and cmd in ADMIN_UNLOCK_CMDS)):
        # Answered when it was meant for us, silent otherwise: a bot that
        # replies to every stray command in a room it was added to is noise.
        #
        # Note that a PLAIN /price counts as addressed -- `addressed` is false
        # only when the command carries somebody else's handle. So a delivered
        # command always gets an answer here, which is how we know a group that
        # gets no answer at all never had the message delivered: privacy mode,
        # not this gate.
        if chat.get("type") == "private" or (addressed and cmd in KNOWN):
            if not access.greeted(chat_id):
                access.mark_greeted(chat_id)
                notify.fire(client, tg, "dm" if chat.get("type") == "private" else "blocked",
                            chat=chat, user=msg.get("from"), detail=f"tried /{cmd}")
                await reply(client, chat_id,
                            intro.greeting(OWNER, chat.get("type")), mid)
            else:
                # The group hint is the card's own section now (built from
                # the chat it is handed), never a paragraph after its meta.
                await reply(client, chat_id, access.locked_message(chat, OWNER),
                            mid)
        return

    # Unlocked is not the same as set up. Redeeming proves somebody was given
    # access; it does not mean anyone told them what this does or what it costs.
    # Nothing runs until the three pages have been read and agreed to.
    # The admin commands that open a chat are exempt as well: an admin has to be
    # able to mint a code in a chat that is not set up, which is precisely the
    # chat they would be minting it from.
    if (not access.has_agreed(chat_id)
            and cmd not in ("redeem", "start", "help")
            and not (access.is_admin(uid) and cmd in ADMIN_UNLOCK_CMDS)):
        await reply(client, chat_id, intro.NUDGE, mid, markup=intro.nudge_keyboard())
        return

    if cmd == "start" and args and args[0].startswith("tw_") \
            and chat.get("type") == "private":
        # The "Open DM" link a group posts when somebody's list is private.
        # Only ever the presser's own list for that group -- knowing a group
        # id reveals nothing, because the other half of the key is you.
        scope = args[0][3:]
        if scope.lstrip("-").isdigit():
            text, kb = tracked.panel(int(scope), uid,
                                     where=_scope_title(int(scope), uid))
            await reply(client, chat_id, text, mid, markup=kb)
            return
    if cmd in ("start", "help"):
        await reply(client, chat_id,
                    helpmenu.panel("home", is_admin=uid in ADMIN_IDS,
                                   chat_type=chat.get("type")), mid,
                    markup=helpmenu.keyboard("home", is_admin=uid in ADMIN_IDS))

    elif cmd in ("status", "stats"):
        # TWO CARDS, TWO ANSWERS, ONE QUESTION. This printed
        # `config.MIN_BUY_SOL` -- the global default -- while /settings
        # printed `trackprefs.setting(chat_id, ...)`, this room's own
        # value. A room that had tuned its minimum saw one number on one
        # card and a different one on the other, with nothing on either
        # saying which governed its alerts. The chat's value is the one
        # that decides, so it is the one shown, and the global is named as
        # the default it falls back to.
        #
        # "Your list" is the INVOKER's list in THIS chat. It read
        # `personal.tracked_addresses()` -- the Helius webhook set, every
        # wallet anybody tracks in any chat -- so each member of a group was
        # told the whole bot's count as "your list", and could watch it move
        # as other people added wallets. personal is keyed (chat, user) and
        # `listing` is the only per-person read.
        #
        # The legacy registry count is the SYSTEM's, chosen by nobody in the
        # room: admins only, labelled as what it is.
        registry = []
        if access.is_admin(uid):
            try:
                a, b = store.counts()
                registry.append(f"System registry — <b>{a + b}</b> "
                                f"<i>({a} A-tier · {b} B-tier, admin view)</i>")
            except Exception:                                # noqa: BLE001
                pass
        lines = _status_lines(chat_id, me, registry)
        if not ADMIN_IDS:
            lines += ["", "⚠️ TELEGRAM_ADMIN_IDS unset — anyone here can edit the list"]
        # Ephemeral storage is why "0 swaps seen" can follow a day of real
        # alerts: the counters live in a database inside the app directory,
        # which the host wipes on every redeploy. Say so, rather than letting a
        # reset read as a bug in the alerting.
        if not config.storage_is_persistent():
            lines += ["", "⚠️ storage is not persistent — counters and any wallets "
                          "added with /add reset on every redeploy. Mount a volume "
                          "and set DATA_DIR to it."]
        # What is left of today's paid allowance, when there is a limit here.
        s_left, w_left = (quota.remaining(chat_id, "scan"),
                          quota.remaining(chat_id, "walletcheck"))
        if s_left is not None:
            lines += ["", f"today: <b>{s_left}</b> scans and <b>{w_left}</b> wallet "
                      f"checks left · resets in {quota.until_reset()}"]
        await reply(client, chat_id, audit_render.fit(lines), mid)

    elif cmd in ("list", "top") and not access.is_admin(uid):
        # The registry is the SYSTEM's list, not anybody's own. Shown to
        # everybody it read as "the wallets you track", which is the
        # inheritance per-person lists exist to end.
        await reply(client, chat_id,
                    "🔒 The system wallet registry is admin-only." + NL2
                    + "<i>Your own list:</i> <code>/trackedwallets</code>", mid)

    elif cmd in ("list", "top"):
        tier, page = _page_args(args)
        if not _rows(cmd, tier):
            await reply(client, chat_id, "nothing tracked", mid); return
        text, kb = _paged(cmd, tier, page)
        await reply(client, chat_id, text, mid, markup=kb)

    elif cmd == "testalert":
        # WHAT A REAL ALERT LOOKS LIKE, on demand, in the room you want
        # to judge it in. Asked for as "send a dummy alert to the home
        # group so that I can see if its good enough" -- and there was
        # no way to do it: every card this bot sends is produced by a
        # real event, so the only way to see one was to wait for one.
        #
        # It goes through `ops.cards.wallet_alert`, the SAME function the
        # home rooms' copy of a real alert goes through (which draws it with
        # `audit_render.alert_card`, the watcher's own dispatcher). A second
        # "preview" renderer would drift and then the preview would be the
        # one thing that never shows the bug -- and it did: this drew
        # `audit_render.watch_alert` with an `mcapAtWatch`, so the home room
        # saw "▲ 18% since you watched" about a token it never watched (the
        # home copy strips that field), and no Liq or 24h because the
        # sample carried no market snapshot. The payload is
        # `audit.sample_alert`'s, in the judge's own key set: the
        # hand-written one here had a label no judge emits (so the WHO lost
        # "dormant") and a reason the why line kept, restating the Worth
        # row -- a preview unlike the cards it previews.
        #
        # Admin-only, and the card says SAMPLE on its first line --
        # anything in a room that looks like a signal and is not one is
        # worse than no preview at all.
        if not access.is_admin(uid):
            await reply(client, chat_id, "🔒 Admins only.", mid)
            return
        import time as _t
        now = int(_t.time())
        hit = sample_alert_hit(now)
        text, sample_kb = sample_alert_card(hit)
        # THROUGH THE REAL DELIVERY PATH, not a reply. This used to answer
        # in the chat it was typed in, so it proved the card and nothing
        # else -- while every routed alert was failing in the sender. It
        # now goes where a real wallet alert goes (the WALLET family, the
        # home rooms' rules, the same `_send`), and the reply says where
        # it arrived and why anything did not.
        rows, why = [], None
        try:
            from ops import delivery as _del
            from ops import destinations as _dst
            # A SUBJECT OF ITS OWN per test. Two facts about one subject in
            # one 180s window are one card (§12), so a second /testalert a
            # minute later was folded into the first and sent nothing --
            # right for a whale buying twice, wrong for a delivery check.
            tag = f"testalert:{uid}:{chat_id}:{now}"
            # The copy buttons ride with it, as `producers.wallet_alert`
            # sends them with a real alert.
            got = await _del.dispatch(
                "WHALE_BUY", chain="solana", subject=tag, event=tag,
                text=text, meta={"test": True, "reply_markup": sample_kb})
            rows = got.get("rows") or []
            if got.get("state") != "RAN":
                why = got.get("why") or got.get("state")
            names = {int(d["id"]): (d.get("name") or d.get("kind") or "room")
                     for d in (_dst.all_rows() or [])}
            where = {int(d["id"]): str(d.get("address"))
                     for d in (_dst.all_rows() or [])}
        except Exception as e:                               # noqa: BLE001
            why, names, where = f"delivery raised {type(e).__name__}", {}, {}
        sent = [r for r in rows if r.get("state") == "SENT"]
        failed = [r for r in rows if r.get("state") == "FAILED"]
        skipped = [r for r in rows if r.get("state") not in ("SENT", "FAILED")]
        L = ["🧪 <b>Test alert — delivery check</b>"]
        if why:
            L.append(f"Not routed: <i>{audit_render.esc(why)}</i>")
        L.append(f"✅ Delivered to <b>{len(sent)}</b> room(s)"
                 + (": " + ", ".join(audit_render.esc(names.get(
                     int(r["destination_id"]), "room")) for r in sent)
                    if sent else ""))
        for r in failed:
            L.append(f"❌ {audit_render.esc(names.get(int(r['destination_id']), 'room'))}"
                     f" — <i>{audit_render.esc(r.get('why') or 'failed')}</i>")
        # Every other room, grouped by the delivery layer's own reason --
        # not a guess at one.
        why_skip: dict = {}
        for r in skipped:
            w = str(r.get("why") or r.get("state") or "not sent")
            why_skip[w] = why_skip.get(w, 0) + 1
        for w, n in sorted(why_skip.items(), key=lambda kv: -kv[1])[:3]:
            L.append(f"<i>{n} room(s) not sent one: "
                     f"{audit_render.esc(w[:120])}</i>")
        await reply(client, chat_id, "\n".join(L), mid)
        # The card itself, here too, when this room was not one it went to.
        # Its own message: the card is already fitted to Telegram's limit,
        # and a summary prepended to it could push the whole thing over,
        # which Telegram refuses outright.
        if not any(where.get(int(r["destination_id"])) == str(chat_id)
                   for r in sent):
            await reply(client, chat_id, text, mid, markup=sample_kb)

    elif cmd == "wallet":
        # REBUILT ON THE LEDGER. This read `store` -- the legacy registry
        # nothing outside tests writes -- and printed SOL profit, a
        # win rate and "None%" for anything unprofiled, so a wallet a user
        # had just added answered "not tracked" and every figure it did show
        # came from a store no live path updates. It now reads
        # `wallet_terminal.quick`: the same book, horizons and coverage
        # /walletcheck and the dashboard's wallet page read, in USD, with
        # what RayTrack could and could not see said on the card.
        if not args:
            await reply(client, chat_id,
                        "usage: <code>/wallet &lt;address&gt; "
                        "[ethereum|base]</code>", mid)
            return
        await reply(client, chat_id, _wallet_card(chat_id, me, args), mid)

    elif cmd == "redeem":
        # State before syntax. Asking someone to supply a code for a chat that
        # is already unlocked sends them hunting for one they do not need.
        if access.is_allowed(chat_id):
            await reply(client, chat_id,
                        "✅ This chat is already unlocked — no code needed.\n\n"
                        "Send /help to see what it does.", mid)
            return
        code = args[0] if args else ""
        if not code:
            await reply(client, chat_id,
                        "🔒 This chat is locked.\n\nSend the code with the "
                        "command: <code>/redeem ABCD-EFGH</code>\n\n"
                        f'No code? Ask <a href="https://t.me/{OWNER}">@{OWNER}</a>.', mid)
            return
        ok, why = access.redeem(code, chat)
        if ok:
            notify.fire(client, tg, "redeemed", chat=chat, user=msg.get("from"),
                        detail=f"code {html.escape(code.upper())}")
            await reply(client, chat_id,
                        f"✅ Unlocked <b>{html.escape(chat.get('title') or 'this chat')}</b>.",
                        mid)
            await reply(client, chat_id, intro.page(0), None,
                        markup=intro.keyboard(0))

        else:
            await reply(client, chat_id, {
                "unknown": f'That code is not one of mine. Ask '
                           f'<a href="https://t.me/{OWNER}">@{OWNER}</a> for one.',
                "spent": "That code has already been used. Ask for a fresh one.",
                "already": "This chat is already unlocked.",
            }.get(why, "That code did not work."), mid)

    elif cmd in ("walletcheck", "walletscan", "walletinfo", "wc"):
        if not args or not CA.match(args[0]):
            await reply(client, chat_id,
                        "usage: <code>/walletcheck &lt;wallet address&gt;</code>", mid)
            return
        # A wallet's chain cannot be looked up the way a token's can. The same
        # forty hex digits are live on Ethereum and Base at once, holding
        # different things, so this asks instead of guessing -- a card headed
        # with the right address and filled with the other chain's balances is
        # worse than a question, because nothing on it looks wrong.
        if audit_evm.is_evm(args[0]):
            await reply(client, chat_id,
                        audit_render.wallet_chain_ask(args[0]), mid,
                        markup=audit_render.wallet_chain_keyboard(args[0]))
            return
        allowed, left = quota.spend(chat_id, "walletcheck")
        if not allowed:
            await reply(client, chat_id, quota.denied("walletcheck"), mid)
            return
        # Backgrounded for the same reason /scan is: this runs inside the
        # Telegram webhook request, and holding it open makes Telegram redeliver
        # the update and blocks every other command in the chat.
        asyncio.create_task(
            audit_cmd.check(client, chat_id, args[0], reply, tg, reply_to=mid))

    elif cmd in ("terminatebot", "leavein") and access.is_admin(uid):
        # Not the home rooms. Everything else the bot is in is somewhere it was
        # invited and can be uninvited from; TELEGRAM_CHAT_IDS is where it
        # lives, where the alerts land, and where a mistyped duration would be
        # discovered five days later by its absence.
        # Naming a chat targets that one instead of this one. A room the owner
        # is not in cannot be typed in, and that is exactly the room worth
        # scheduling out of -- somebody else's server, testing the bot.
        if len(args) >= 2:
            wanted, span = " ".join(args[:-1]).strip(), args[-1]
            rows = [r for r in access.chats()
                    if _same_chat(r["id"], wanted)
                    or wanted.lower() in str(r.get("title") or r.get("who") or "").lower()]
            rows = [r for r in rows
                    if not (config.CHAT_IDS and int(r["id"]) in config.CHAT_IDS)]
            if not rows:
                await _privately(client, chat_id, uid, mid,
                                 f"No chat matching <b>{html.escape(wanted)}</b>."
                                 "\n\n<i>Names come from </i><code>/chats</code>"
                                 "<i>, and home rooms cannot be scheduled out.</i>",
                                 None)
                return
            if len(rows) > 1:
                listed = "\n".join(f"• <b>{html.escape(str(r.get('title') or r.get('who') or r['id']))}</b> "
                                  f"<code>{r['id']}</code>" for r in rows[:8])
                await _privately(client, chat_id, uid, mid,
                                 f"<b>{len(rows)} chats match that.</b> Use the id:"
                                 "\n\n" + listed, None)
                return
            target = int(rows[0]["id"])
            name = html.escape(str(rows[0].get("title") or rows[0].get("who") or target))
            if span.lower() in ("cancel", "off", "stop"):
                await _privately(client, chat_id, uid, mid,
                                 f"✅ Cancelled — staying in <b>{name}</b>."
                                 if access.cancel_leave(target)
                                 else f"Nothing was scheduled for <b>{name}</b>.", None)
                return
            secs = _leave_span(span)
            if not secs:
                await _privately(client, chat_id, uid, mid, USAGE_TERMINATE, None)
                return
            at = access.schedule_leave(target, secs, by=uid)
            try:
                await tg(client, "sendMessage", chat_id=target, parse_mode="HTML",
                         text=f"⏳ <b>This bot is leaving on {_stamp(at)}.</b>\n\n"
                              "<i>Access here ends when it goes. Ask "
                              f"{OWNER} if that is not what you expected.</i>")
            except Exception as e:
                print("[leave notice]", target, type(e).__name__, e)
            await _privately(client, chat_id, uid, mid,
                             f"⏳ <b>{name}</b> is scheduled to lose the bot on "
                             f"<b>{_stamp(at)}</b>, and has been told.", None)
            return

        if config.CHAT_IDS and chat_id in config.CHAT_IDS:
            await reply(client, chat_id,
                        "🏠 This is a home chat — <code>/terminatebot</code> does not "
                        "work here." + '\n\n'
                        + "<i>It is where the alerts land, and removing the bot "
                          "from it should be a deliberate act in Telegram rather "
                          "than a typed duration.</i>", mid)
            return

        arg = (args[0] if args else "").lower()

        if arg in ("cancel", "off", "stop"):
            await reply(client, chat_id,
                        "✅ Cancelled — the bot is staying."
                        if access.cancel_leave(chat_id)
                        else "Nothing was scheduled here.", mid)
            return

        if arg == "now":
            await reply(client, chat_id, LEAVING_NOW, mid)
            access.forget(chat_id)
            await tg(client, "leaveChat", chat_id=chat_id)
            return

        secs = _leave_span(arg)
        standing = access.leaving_at(chat_id)
        if standing and standing > time.time():
            # One is already running. Say so, with the time left on it,
            # rather than quietly restarting the clock -- somebody checking
            # on a three-minute timer got three fresh minutes instead.
            room = html.escape(chat.get("title") or "this chat")
            text, kb = _leaving_card(room, standing, secs)
            await reply(client, chat_id, text, mid, markup=kb)
            return
        if not secs:
            await reply(client, chat_id, USAGE_TERMINATE, mid)
            return

        at = access.schedule_leave(chat_id, secs, by=uid)
        room = html.escape(chat.get("title") or "this chat")
        await reply(client, chat_id,
                    f"⏳ Leaving <b>{room}</b> on <b>{_stamp(at)}</b>." + '\n\n'
                    + "<i>Access here is revoked when it goes, so adding it back "
                      "needs a fresh code. </i><code>/terminatebot cancel</code>"
                      "<i> calls it off.</i>", mid)

    elif cmd in ADMIN_ONLY and not access.is_admin(uid):
        # One refusal for all of them, before the individual handlers, so none
        # can fall through to the near-miss suggester.
        await reply(client, chat_id, NOT_ADMIN, mid)

    elif cmd == "lockdown":
        want = (args[0].lower() if args else "")
        if want in ("off", "end", "lift", "resume"):
            access.set_lockdown(False)
            await reply(client, chat_id,
                        lockdown_lifted_reply(_lockdown_reach()), mid)
            asyncio.create_task(_broadcast(client, LOCKDOWN_LIFTED))
            return
        if want not in ("on", "", "start"):
            await reply(client, chat_id, "usage: <code>/lockdown</code> · "
                        "<code>/lockdown off</code>", mid)
            return
        access.set_lockdown(True)
        await reply(client, chat_id, lockdown_on_reply(_lockdown_reach()), mid)
        asyncio.create_task(_broadcast(client, LOCKDOWN_NOTICE))

    elif cmd in ("dmuser", "dmusers", "users"):
        # Never rendered in a group, even for the owner. The page carries other
        # people's handles, chat ids and the codes they used; asking for it in a
        # room shows all of that to the room. It goes to the asker's own chat and
        # the room is told only that it went somewhere.
        await _privately(client, chat_id, uid, mid, *chatlist.chooser())

    elif cmd == "chats" and access.is_admin(uid):
        # Groups or direct messages first, then the list with its buttons.
        # It used to print a flat list of ids and titles with nothing to press,
        # so the one thing somebody opens this to do -- take an access back --
        # meant reading an id off the screen and finding another command.
        await _privately(client, chat_id, uid, mid, *chatlist.chooser())

    elif cmd in ("announce", "post") and access.is_admin(uid):
        # Written for the rooms rather than for whoever runs this -- the
        # changelog is the other one, and it goes to the home group per
        # release. Proposed, never sent: it is the bot addressing every chat
        # it has, which is the whole reason the gate exists.
        everyone = [int(r["id"]) for r in access.chats()
                    if str(r.get("id", "")).lstrip("-").isdigit()
                    and int(r["id"]) not in set(CHAT_IDS)]
        if args:
            # Naming somebody sends it to them alone. An id that is not on the
            # access list is still allowed -- somebody who has talked to the
            # bot but never redeemed a code has no row here, and Telegram will
            # refuse the send if they have never opened a chat with it, which
            # the result reports honestly rather than this guessing.
            wanted = " ".join(args).strip()
            named = [c for c in everyone if _same_chat(c, wanted)]
            if not named:
                named = [int(r["id"]) for r in access.chats()
                         if wanted.lower() in
                         str(r.get("title") or r.get("who") or "").lower()
                         and int(r["id"]) not in set(CHAT_IDS)]
            if not named and wanted.lstrip("-").isdigit():
                named = [int(wanted)]
            if not named:
                await _privately(client, chat_id, uid, mid,
                                 f"No chat or user matching "
                                 f"<b>{html.escape(wanted)}</b>.", None)
                return
            targets = named
        else:
            targets = everyone
        if not targets:
            await _privately(client, chat_id, uid, mid,
                             "Nowhere to post: no chats outside the home "
                             "rooms have access.", None)
            return
        bid = await propose_broadcast(client, "announcement", announce.post(),
                                      targets, note=announce.preview_note(len(targets)))
        await _privately(client, chat_id, uid, mid,
                         f"📤 Queued as <code>{bid}</code>.\n\n"
                         f"<i>Sent you the note with the exact text and the "
                         f"{len(targets)} recipient"
                         f"{'' if len(targets) == 1 else 's'}. Nothing goes "
                         "anywhere until you press the button.</i>", None)

    elif cmd in ("usage", "credits") and access.is_admin(uid):
        # Private like every other admin command: what the key is costing is
        # nobody else's business, and the answer names the plan.
        usage.flush()
        # A number means "this is what the dashboard says". Two of those
        # bracket an interval the tally also measured, and the ratio between
        # them is the real cost of these calls -- the only way to find out
        # whether the published per-call figures hold for this key.
        if args and args[0].replace(",", "").replace("_", "").isdigit():
            row = usage.set_reading(int(args[0].replace(",", "").replace("_", "")))
            cal = usage.calibration()
            note = (f"📐 Recorded: dashboard <b>{row['credits']:,}</b>, this "
                    f"meter <b>{row['tally']:,}</b>.")
            note += (f"\n\nTwo readings now: real usage is running at "
                     f"<b>×{cal['factor']:.1f}</b> what this counts."
                     if cal else
                     "\n\n<i>Send it again in a few hours and the gap between "
                     "the two becomes a correction factor.</i>")
            await _privately(client, chat_id, uid, mid, note, None)
            return
        await _privately(client, chat_id, uid, mid, usage.card(), None)

    elif cmd in ("health", "state") and access.is_admin(uid):
        # The endpoint by the same name, as a message. Typing /health into the
        # chat when the bot has gone quiet is the obvious thing to try, and it
        # answered with silence.
        await _privately(client, chat_id, uid, mid, selftest.state_card(), None)

    elif cmd in ("dailyreport", "dailyintel"):
        # The report, posted where it was asked for.
        #
        # This went through `_privately` and that was the wrong helper: it exists
        # for pages listing other PEOPLE -- handles, chat ids, the codes they
        # redeemed -- which must not render into a room. A room's own daily
        # report is not that. The bot posts it to the whole group every day, so
        # nothing in it is privileged there, and DMing it left three "Sent to
        # your direct messages" stubs in the group and the answer somewhere
        # nobody had asked for it. Reported with a screenshot of exactly that.
        #
        # Another room's report IS another room's business, so naming a chat
        # still answers privately -- and that form is admin-only anyway.
        from data import daily_report as _sched
        from services import daily_report as _reports
        target = chat_id
        lower = [str(a).lower() for a in args]
        named_other = bool(args and str(args[0]).lstrip("-").isdigit())
        force = "now" in lower
        want_status = "status" in lower or "schedule" in lower
        if (named_other or force) and not access.is_admin(uid):
            await reply(client, chat_id, NOT_ADMIN_DAILY, mid)
            return
        if named_other:
            target = int(args[0])
        state = _sched.state(target, config.DAILY_REPORT_HOUR)

        async def _out(text, first=False):
            """One place decides where the answer goes."""
            if named_other:
                await _privately(client, chat_id, uid, mid, text, None)
            else:
                # Only the first part quotes the command. Replying to it on all
                # three made the group a wall of quoted /dailyreport lines.
                await reply(client, chat_id, text, mid if first else None)

        if force:
            # Forced sends go to the ROOM through the delivery path, so a manual
            # send pins and closes the period exactly as the scheduled one does
            # rather than being a preview the worker then duplicates.
            async def _send(cid, text):
                r = await tg(client, "sendMessage", chat_id=cid, text=text,
                             parse_mode="HTML", disable_web_page_preview=True)
                if not (r and r.get("ok")):
                    return False
                return ((r.get("result") or {}).get("message_id")) or True

            async def _pin(cid, message_id):
                r = await tg(client, "pinChatMessage", chat_id=cid,
                             message_id=message_id)
                return bool(r and r.get("ok"))

            async def _unpin(cid, message_id):
                r = await tg(client, "unpinChatMessage", chat_id=cid,
                             message_id=message_id)
                return bool(r and r.get("ok"))

            async def _mentions(cid):
                r = await tg(client, "getChatAdministrators", chat_id=cid)
                if not (r and r.get("ok")):
                    return []
                return [{"id": (m.get("user") or {}).get("id"),
                         "name": ((m.get("user") or {}).get("first_name")
                                  or (m.get("user") or {}).get("username")
                                  or "member")}
                        for m in (r.get("result") or [])
                        if (m.get("user") or {}).get("id")
                        and not (m.get("user") or {}).get("is_bot")]

            out = await _reports.deliver(
                target, _send, hour=config.DAILY_REPORT_HOUR,
                pin=_pin if config.DAILY_REPORT_PIN else None,
                unpin=_unpin if config.DAILY_REPORT_PIN else None,
                mentions=_mentions if config.DAILY_REPORT_MENTION else None)
            await reply(client, chat_id,
                        audit_render.daily_report_sent(out, target), mid)
        elif want_status:
            await _out(audit_render.daily_report_status(
                state, target, enabled=config.DAILY_REPORT,
                hour=config.DAILY_REPORT_HOUR), first=True)
        else:
            # The SAME window the scheduled report will use -- the period's own
            # end, not "now". Built from now, the preview covered
            # [now-24h, now) while the real report covers the period, and the
            # two disagreed about the same data: the preview said no wallet had
            # bought anything while the send that followed counted four. A
            # preview that does not match the report is worse than none.
            snap = _reports.build(target, now=state["period_end"])
            parts = audit_render.daily_report(snap)
            # The schedule as one line under the report rather than a card of
            # its own, and riding the last part rather than costing a message:
            # answering one command with four messages in a group is how a
            # useful command becomes an annoying one. Appended only when it
            # fits, because a part is already measured against the cap.
            foot = audit_render.daily_report_footer(
                state, enabled=config.DAILY_REPORT)
            if parts and len(parts[-1]) + len(foot) + 2 <= audit_render.CAP:
                parts[-1] = parts[-1] + "\n\n" + foot
            else:
                parts.append(foot)
            for i, part in enumerate(parts):
                await _out(part, first=(i == 0))

    elif cmd in ("selftest", "diagnose", "checkup") and access.is_admin(uid):
        sent = await reply(client, chat_id, "🩺 Checking every part…", mid)
        pid = ((sent or {}).get("result") or {}).get("message_id")
        # Backgrounded: the probes take seconds and this runs inside the
        # Telegram webhook request, which must not be held open.
        asyncio.create_task(_run_selftest(client, chat_id, pid))

    elif cmd == "newcode" and access.is_admin(uid):
        code = access.mint(" ".join(args))
        await reply(client, chat_id,
                    f"Code: <code>{code}</code>\n\nOne use. It unlocks <i>the chat it is "
                    f"redeemed in</i> — in a group, that is everyone in the group.", mid)

    elif cmd == "lock" and access.is_admin(uid):
        target = args[0] if args else str(chat_id)
        gone = access.revoke(target)
        if gone:
            # Told, for the same reason /dmuser tells people: access vanishing
            # with no explanation looks like the bot breaking, and whoever it
            # happened to has no way left to ask what changed.
            try:
                await tg(client, "sendMessage", chat_id=int(target),
                         text=dmusers.revoked_notice(OWNER), parse_mode="HTML",
                         disable_web_page_preview=True)
            except Exception:
                pass  # blocked, or already gone; the revocation still stands
        await reply(client, chat_id,
                    f"Locked {target}." if gone
                    else f"No chat with id {target} was unlocked by code.", mid)

    elif cmd in ("price", "p"):
        # One or two API calls rather than a scan's hundreds, so it is not
        # rationed -- but it still runs detached, because a slow DexScreener
        # must not hold the webhook open behind it.
        # CA, not B58: an Ethereum or Base contract is answerable here now. The
        # chain comes from the index that prices it, so nothing has to be typed.
        if not args or not CA.match(args[0]):
            await reply(client, chat_id,
                        "usage: <code>/price &lt;contract address&gt;</code>\n\n"
                        "<i>Price, liquidity, volume, the last hour's buys and "
                        "sells, and how concentrated the holders are — in about "
                        "a second. Use</i> <code>/scan</code> <i>for who those "
                        "holders actually are.</i>", mid)
            return
        asyncio.create_task(
            audit_cmd.quote_card(client, chat_id, args[0], reply, tg, reply_to=mid))

    elif cmd in ("holders", "holdercount", "hc"):
        # One call, so no quota: this is the cheap question about a token, the
        # way /price is the cheap question about its market.
        # CA: an EVM contract answers here too. The count is exact on those
        # chains and the movement windows are absent rather than invented --
        # Blockscout keeps no history, so the series builds from being asked.
        if not args or not CA.match(args[0]):
            await reply(client, chat_id,
                        "usage: <code>/holders &lt;contract&gt;</code> "
                        "<i>or</i> <code>/holders &lt;mint&gt; 14h</code>\n\n"
                        "<i>How many wallets hold it, and which way that has "
                        "been moving. An hour, six hours and a day come from "
                        "the index; any other window is answered from what I "
                        "have recorded for that token myself.</i>", mid)
            return
        secs = watch.parse_duration(args[1]) if len(args) > 1 else None
        if len(args) > 1 and not secs:
            await reply(client, chat_id,
                        f"I could not read <code>{html.escape(args[1][:16])}</code> "
                        "as a length of time. Try <code>6h</code>, "
                        "<code>14h</code> or <code>2d</code>.", mid)
            return
        asyncio.create_task(
            audit_cmd.holder_report(client, chat_id, args[0], secs,
                                    args[1] if secs else None, reply, tg,
                                    reply_to=mid))

    elif cmd in ("bundle", "bundles", "cluster", "clusters"):
        # Deep dives on coordination among a token's top holders. A scan of
        # the token kept from the last hour is reused (no credit spent);
        # otherwise the command reads the holders itself through the same
        # pipeline, queue and daily quota as /scan, and opens on its own page.
        # It used to answer "/scan first", which made two commands of one.
        which = "B" if cmd.startswith("bundle") else "K"
        if not args or not CA.match(args[0]):
            await reply(client, chat_id,
                        f"usage: <code>/{'bundle' if which == 'B' else 'cluster'} "
                        "&lt;ca&gt;</code>" + NL2
                        + "<i>Bundle-like groups and funding clusters among the "
                          "token's top 50 holders. Experimental.</i>", mid)
            return
        hit = audit_cmd.latest_scan(args[0])
        if hit:
            sid, result = hit
            text, kb = audit_cmd.coordination_view(sid, result, which)
            await reply(client, chat_id, text, mid, markup=kb)
            return
        # ASK BEFORE PAYING. `run()` refuses a second concurrent scan, and
        # this spent one of the day's twenty first -- so asking twice in a
        # row cost an allowance and returned a refusal.
        if await audit_cmd.refuse_if_busy(client, chat_id, args[0], reply, tg,
                                          reply_to=mid):
            return
        allowed, left = quota.spend(chat_id, "scan")
        if not allowed:
            await reply(client, chat_id, quota.denied("scan"), mid)
            return
        _frm = msg.get("from") or {}
        asyncio.create_task(
            audit_cmd.run(client, chat_id, args[0], reply, tg, reply_to=mid,
                          user_id=uid, view=which, who={
                              "username": _frm.get("username"),
                              "name": " ".join(x for x in (
                                  _frm.get("first_name"), _frm.get("last_name"))
                                  if x) or None,
                              "chat_type": chat.get("type")}))

    elif cmd == "walletalpha":
        # Section 32: exactly ONE dedicated wallet-alpha command. Compact,
        # and every number in it is a stored row -- a summary that triggered
        # provider calls would cost money per glance, and a glance is what
        # this is for.
        try:
            from services import wallet_alpha_card
            s_ = wallet_alpha_card.summary()
            await reply(client, chat_id, wallet_alpha_card.render(s_), mid,
                        markup=wallet_alpha_card.keyboard())
        except Exception as e:                               # noqa: BLE001
            # Never a stack trace into a room. The store being unreadable is
            # a real state and it gets a sentence, not a traceback.
            print("[walletalpha]", type(e).__name__, str(e)[:160])
            await reply(client, chat_id,
                        "Wallet Alpha could not be read just now.", mid)
        return

    elif cmd in ("topwallets", "topwallet"):
        # The best measured wallets, from the same ledger the dashboard's
        # Top Wallets page reads. A wallet somebody saved under a name in
        # their own list is never shown with THAT name here; only the one
        # nickname an admin set (/nick, section 38) is.
        period = (args[0].lower() if args else "30d")
        text_, kb_ = _topwallets_card(period)
        await reply(client, chat_id, text_, mid, markup=kb_)
        return

    elif cmd == "nick":
        # Admin only (ADMIN_ONLY refuses everybody else above).
        await reply(client, chat_id, _nick_command(args, uid), mid)
        return

    elif cmd == "cancelscan":
        # Cancel a bulk scan (owner, 2026-10-25): `/cancelscan` stops the
        # newest one running, `/cancelscan <id>` a named one. The contract
        # being scanned finishes; the waiting ones are cancelled and kept.
        from services import discovery_queue as Q
        want = None
        if args:
            if not args[0].lstrip("#").isdigit():
                await reply(client, chat_id,
                            "usage: <code>/cancelscan [batch number]</code>", mid)
                return
            want = int(args[0].lstrip("#"))
        out = await asyncio.to_thread(Q.cancel_batch, want)
        if not out.get("ok"):
            await reply(client, chat_id, html.escape(
                (out.get("error") or "Nothing to cancel.").capitalize() + "."), mid)
            return
        n = int(out.get("cancelled") or 0)
        await reply(client, chat_id,
                    f"Bulk scan #{out['batch_id']} cancelled: {n} waiting "
                    f"contract{'' if n == 1 else 's'} will not be scanned. "
                    "One being scanned right now finishes and is kept.", mid)
        return

    elif cmd == "toptraders":
        # The best HISTORICAL traders of one token -- not its holders. The
        # walk spends the Helius key the alerts run on, so it is asked for
        # by name only, takes one of the room's scans, runs one at a time,
        # and a token walked in the last half hour is shown from the store.
        if not args or not CA.match(args[0]):
            await reply(client, chat_id,
                        "usage: <code>/toptraders &lt;contract address&gt; "
                        "[chain]</code>", mid)
            return
        await _toptraders_start(client, chat_id, mid, msg, chat, uid, args[0],
                                args[1] if len(args) > 1 else None,
                                source="TELEGRAM")
        return

    elif cmd == "scan":
        # A scan is slow and spends a shared Helius quota, so it only ever runs
        # when asked for by name — never off a pasted address.
        # CA: Ethereum and Base contracts scan too. Fewer categories on those
        # chains -- sniper, bundle and insider have no equivalent there -- and
        # the card says which were not looked for rather than implying a pass.
        # MODES (owner, 2026-10-11): `/scan <CA>` is "both" -- exactly the
        # scan it always was, the holder card plus the token's top traders
        # walked in the background. `notable` is the holders alone (no
        # walk); `traders` is the top-traders walk alone, the /toptraders
        # path. A second word that names no mode gets the usage, before a
        # scan is spent.
        # `/scan <ca> <ca> ...`: a BULK scan (owner, 2026-10-17) -- queued as
        # one job, one status card. One contract is the scan it always was.
        many = extract_all_token_addresses(" ".join(args))
        if len(many) >= 2:
            if not access.is_admin(uid):
                await reply(client, chat_id,
                            "Scanning several contracts at once is for the "
                            "bot's admins. Scan one at a time: "
                            "<code>/scan CA</code>.", mid)
                return
            _frm = msg.get("from") or {}
            asyncio.create_task(_bulk_scan_start(
                client, chat, uid, mid, many, _bulk_mode(args),
                f"@{_frm['username']}" if _frm.get("username") else str(uid)))
            return
        scan_mode = _scan_mode(args)
        if not args or not CA.match(args[0]) or scan_mode is None:
            await reply(client, chat_id, SCAN_USAGE, mid)
            return
        if scan_mode == "traders":
            await _toptraders_start(client, chat_id, mid, msg, chat, uid,
                                    args[0], None, source="SCAN_TRADERS")
            return
        if await audit_cmd.refuse_if_busy(client, chat_id, args[0], reply, tg,
                                          reply_to=mid):
            return
        allowed, left = quota.spend(chat_id, "scan")
        if not allowed:
            await reply(client, chat_id, quota.denied("scan"), mid)
            return
        # Fire and forget. A scan takes minutes and this runs inside the
        # Telegram webhook handler — awaiting it holds the HTTP response open
        # until the scan finishes, so Telegram times out and redelivers the
        # update, and every other command in the chat is stuck behind it. The
        # client is the app's long-lived one, so it outlives this request.
        notify.fire(client, tg, "scan", chat=chat, user=msg.get("from"),
                    detail=f"<code>{html.escape(args[0])}</code>")
        _frm = msg.get("from") or {}
        asyncio.create_task(
            audit_cmd.run(client, chat_id, args[0], reply, tg, reply_to=mid,
                          user_id=uid, who={
                              "username": _frm.get("username"),
                              "name": " ".join(x for x in (
                                  _frm.get("first_name"), _frm.get("last_name"))
                                  if x) or None,
                              "chat_type": chat.get("type")},
                          mode=scan_mode))

    elif cmd in ("trackedwallets", "tracked", "following",
                 "walletalerts", "alerts"):
        # Answered in the chat it was asked in (.176): a group's list is
        # shown in the group, where its alerts now post too. Always the
        # SENDER's list (`me`); an anonymous sender has none to show.
        if not me:
            await reply(client, chat_id, ANON_LIST, mid)
            return
        text, kb = tracked.panel(chat_id, me, where=_scope_title(chat_id, me))
        await reply(client, chat_id, text, mid, markup=kb)

    elif cmd in ("watch", "unwatch", "watchlist", "watcherlist", "watching", "watches",
                 "dormantlist", "dormants", "sleepers"):
        await _watch_command(client, cmd, args, chat, uid, mid)

    elif cmd == "settings":
        # It passed store.current_settings() -- a dict -- as the chat id, so
        # the card read no chat's overrides and every room saw the defaults
        # and never its own "← yours".
        await reply(client, chat_id, _settings_card(chat_id), mid,
                    markup=_settings_keyboard(False))

    # ---- operations (admin only) -----------------------------------------
    #
    # NOT `/alerts`: that has meant the tracked-wallets panel since .176 and
    # a room typing it expects that panel. Pointing it somewhere new would
    # be a silent behaviour change, which is the one kind nothing catches.
    elif cmd in ("notifications", "notify", "routing"):
        if not access.is_admin(uid):
            await reply(client, chat_id,
                        "⚠️ <i>Admins only.</i> Alert routing decides what "
                        "every room hears.", mid)
            return
        try:
            from ops import telegram as _ops_tg
            await reply(client, chat_id,
                        _ops_tg.handle(args, str(uid or "telegram")), mid)
        except Exception as e:                               # noqa: BLE001
            await reply(client, chat_id,
                        f"⚠️ <i>The operations layer is not available: "
                        f"{type(e).__name__}</i>", mid)

    elif cmd in ("qa", "dashboardqa"):
        if not access.is_admin(uid):
            await reply(client, chat_id, "⚠️ <i>Admins only.</i>", mid)
            return
        try:
            from ops import telegram as _ops_tg
            await reply(client, chat_id,
                        await _ops_tg.qa_card(str(uid or "telegram")), mid)
        except Exception as e:                               # noqa: BLE001
            await reply(client, chat_id,
                        f"⚠️ <i>QA is not available: "
                        f"{type(e).__name__}</i>", mid)

    elif cmd in ("ops", "opsstatus"):
        if not access.is_admin(uid):
            await reply(client, chat_id, "⚠️ <i>Admins only.</i>", mid)
            return
        try:
            from ops import telegram as _ops_tg
            await reply(client, chat_id, _ops_tg.status_card(), mid)
        except Exception as e:                               # noqa: BLE001
            await reply(client, chat_id,
                        f"⚠️ <i>The operations layer is not available: "
                        f"{type(e).__name__}</i>", mid)

    # ---- mutating ---------------------------------------------------------
    elif cmd in ("flag", "unflag", "flags", "flagged", "flaglist"):
        await _flag_command(client, cmd, args, chat, msg.get("from"), mid)

    elif cmd in ("add", "remove", "set"):

        if cmd == "add":
            # /add <wallet> <name>. A NAMED wallet in the sender's own list for
            # this chat, no tier, no shared registry. Outside a tracking room
            # nothing is tracked or alerted until they choose it on the card
            # that comes back; an admin in one tracks it (see below).
            if not args or not personal.chain_of(args[0]):
                await reply(client, chat_id,
                            "⚠️ <b>Usage</b>" + NL2
                            + "<code>/add &lt;wallet&gt; &lt;name&gt;</code>" + NL2
                            + "<i>e.g.</i> <code>/add 7xKX…9fGh UncleWhale</code>"
                            + NL2 + "<i>Solana or EVM (0x…) addresses.</i>", mid)
                return
            rest = args[1:]
            legacy_tier = len(rest) == 1 and rest[0].upper() in ("A", "B")
            name = "" if legacy_tier else " ".join(rest)
            if not me:
                await reply(client, chat_id, ANON_LIST, mid)
                return
            # ONE tracking service for /add, the dashboard's Track and the
            # candidate inbox (`services/tracked_wallets`). An admin's /add
            # in a tracking room (Home, Godfather) IS the owner's Track: the
            # same entry, categories, bars and alerts the dashboard writes.
            # Anywhere else /add saves to the sender's own list exactly as it
            # always has -- per (chat, user), nothing streamed until asked.
            # An admin's name is the canonical nickname; anybody else's stays
            # in their own list.
            from services import tracked_wallets as _tw
            admin = bool(access.is_admin(me))
            owner_room = admin and personal.is_tracking_room(chat_id)
            before = personal.tracked_addresses("solana")
            if owner_room:
                got = _tw.track(args[0], scope=chat_id, user_id=me,
                                nickname=name or None, canonical_name=True,
                                by=f"telegram:{me}")
            else:
                got = _tw.save(args[0], scope=chat_id, user_id=me,
                               nickname=name or None, canonical_name=admin,
                               by=f"telegram:{me}")
            if not got.get("ok"):
                await reply(client, chat_id,
                            f"⚠️ {html.escape(str(got.get('outcome')))}", mid)
                return
            addr = got["address"]
            text, kb = tracked.added_card(got["entry"], addr, got["outcome"],
                                          chat_id, me)
            # An ADMIN's name is the wallet's nickname everywhere (section
            # 38), written by the service above; a member's stays theirs.
            if got.get("named"):
                text += (NL2 + "<i>🏷 Also its nickname on every card, the "
                         "dashboard and exports.</i>")
            if legacy_tier:
                text += (NL2 + "<i>Tiers are not set by /add any more — a name "
                         "is not a rating. Rename with</i> "
                         f"<code>/add {html.escape(addr)} &lt;name&gt;</code>")
            if admin and not owner_room:
                text += (NL2 + "<i>To track it for the Home or Godfather "
                         "group, /add it there or press Track on the "
                         "dashboard.</i>")
            await reply(client, chat_id, text, mid, markup=kb)
            await _resync_if_changed(client, before)

        elif cmd == "remove":
            if not args:
                await reply(client, chat_id,
                            "usage: <code>/remove &lt;wallet&gt;</code>", mid)
                return
            target = args[0]
            if not me:
                await reply(client, chat_id, ANON_LIST, mid)
                return
            before = personal.tracked_addresses("solana")
            if personal.remove(chat_id, me, target):
                await reply(client, chat_id,
                            f"🗑 Removed <code>{html.escape(personal.norm(target))}"
                            "</code> from your list." + NL2
                            + "<i>What RayTrack recorded about it is kept.</i>", mid)
                await _resync_if_changed(client, before)
                return
            # /remove and /unwatch take the same shaped address and do
            # different jobs; a watched token gets pointed at the right one.
            if watch.is_watching(target, chat_id):
                await reply(client, chat_id,
                            f"⚠️ <code>{short(target, 5)}</code> is a "
                            "<b>watched token</b>, not a tracked wallet."
                            + NL2
                            + "<i>Stop watching it with</i> "
                              f"<code>/unwatch {html.escape(target)}</code>"
                              "<i>, or see them all with</i> "
                              "<code>/watchlist</code><i>.</i>", mid)
                return
            await reply(client, chat_id,
                        f"⚠️ <code>{short(target, 5)}</code> is not in your "
                        "tracked wallets." + NL2
                        + "<i>Nothing was changed.</i> <code>/trackedwallets</code>"
                          "<i> lists yours.</i>", mid)

        elif cmd == "set":
            if len(args) < 2:
                await reply(client, chat_id,
                            "usage: <code>/set &lt;key&gt; &lt;value&gt;</code>" + NL2
                            + "<i>Applies to this chat only. "
                              "</i><code>/settings</code><i> lists them.</i>", mid)
                return
            if args[1].lower() in ("default", "reset", "clear"):
                cleared = trackprefs.clear_setting(chat_id, args[0].lower())
                await reply(client, chat_id,
                            f"↩️ <b>{html.escape(args[0])}</b> is back to the default here."
                            if cleared else "That was not set here.", mid)
                return
            ok, why = trackprefs.set_setting(chat_id, args[0], args[1])
            await reply(client, chat_id, f"{'✅' if ok else '⚠️'} {why}", mid)

    # Anything else. Silence is the wrong answer: a mistyped command looks
    # exactly like a broken bot, and /walletscan for /walletcheck cost a real
    # user two attempts and a bug report. Only near-misses and private chats
    # get an answer, so a group shared with other bots stays quiet.
    elif addressed and (chat.get("type") == "private" or _near(cmd)):
        near = _near(cmd)
        await reply(client, chat_id,
                    (f"No <code>/{html.escape(cmd)}</code>. Did you mean <code>/{near}</code>?"
                     if near else f"No <code>/{html.escape(cmd)}</code> here.")
                    + '\n\nSend /help for everything this bot does.', mid)


# What each threshold actually decides. A bare "min_buy_sol = 1.0" tells you
# the number and nothing about what moves if you change it, and these are the
# only knobs anyone tunes.
SETTING_HELP = {
    "min_buy_sol": ("Buy size floor (SOL)",
                    "Used when a buy cannot be priced in dollars, and instead of the "
                    "dollar bars when this chat set it itself."),
    "min_sell_sol": ("Sell size floor (SOL)",
                     "The same for sells: the bar for an unpriced sell, or this "
                     "chat's own choice."),
    "alert_a_sells": ("Alert on sells",
                      "Whether a tracked wallet's sells alert at all, or only its buys "
                      "(lists saved before alert categories; a wallet tracked with "
                      "categories ticks Important sells instead)."),
    "min_buy_usd": ("Important buy",
                    "A tracked wallet's buy alerts when it is worth at least this. "
                    "An unpriced buy is measured by the SOL floor, never as $0."),
    "min_sell_usd": ("Important sell",
                     "A sell alerts when it is worth at least this."),
    "min_new_usd": ("New position",
                    "A buy into a token the wallet held none of alerts when it is "
                    "worth at least this."),
    "min_dca_usd": ("Heavy DCA",
                    "Three or more buys of one token in a week alert when at least "
                    "this much was bought across them."),
    "min_change_usd": ("Large position change",
                       "A trade that moves a position by half or more alerts when it "
                       "is worth at least this."),
    # What `trackprefs.clears_position` does, not what a bar usually does: a
    # position update under the room's entry card goes at ANY size unless
    # this was SET here (or on the wallet); only a standalone card is held
    # to it -- and a defaulted exit standing alone answers to a sell bar you
    # set first (`_exit_bar_kind`). "Alerts when it is worth at least this"
    # was false for every reply.
    "min_exit_usd": ("Take profit / exit",
                     "A take profit, trim or exit is posted under the room's entry "
                     "card at any size unless this is set here. A standalone card "
                     "needs at least this (or, where the wallet's list never chose "
                     "this category, a sell bar you set)."),
    # Tracked-wallet confluence (services/confluence): ONE card when
    # several tracked wallets move one token together, again only when more
    # independent wallets join.
    "cluster_min_wallets": ("Confluence size",
                            "How many INDEPENDENT tracked wallets must buy one token inside "
                            "the window before it is one confluence card. Wallets linked as "
                            "one operator count once."),
    "cluster_min_usd": ("Confluence floor",
                        "Combined USD a confluence must reach before this chat hears it."),
    "confluence_window_min": ("Confluence window",
                              "Buys (or sells) this many minutes apart still count as one move."),
    "confluence_min_usd": ("Per-wallet floor",
                           "A wallet counts only once it has put in (or taken out) this much "
                           "USD in the window. An unpriced trade never counts as $0."),
    "confluence_min_sellers": ("Distribution size",
                               "Independent tracked wallets that must sell one token inside the "
                               "window before the one distribution warning goes out. A seller "
                               "that only trimmed a bag RayTrack recorded (under the follow-up's "
                               "material-sell share) does not count; one whose bag it never saw "
                               "always does."),
    # Counted in window buckets (`confluence.cooldown_keys`), so the quiet
    # lasts at least this long and up to two windows more -- "about".
    "confluence_cooldown_min": ("Confluence cooldown",
                                "Minutes (about) before the same confluence -- same token, "
                                "same or fewer independent wallets -- is announced again. "
                                "More independent wallets still go out at once."),
    "confluence_min_add_pct": ("Bag growth bar",
                               "A buyer whose RECORDED bag grew less than this % in the window "
                               "is a light top-up and does not count. 0 = off. A bag RayTrack "
                               "has no record of always counts."),
    "token_cooldown_min": ("Per-token cooldown",
                           "Minutes of silence after alerting on a token, so one runner "
                           "cannot fill the channel."),
    "followup_min": ("Follow-up delay",
                     "Minutes after an alert to post how the call actually went."),
}

# Grouped by the question each answers, rather than by however the dict happens
# to be ordered.
SETTING_GROUPS = [
    ("When one wallet alerts on its own", ["min_buy_usd", "min_sell_usd", "min_new_usd",
                                           "min_dca_usd", "min_change_usd", "min_exit_usd",
                                           "min_buy_sol", "min_sell_sol", "alert_a_sells"]),
    ("When several wallets together alert",
     ["cluster_min_wallets", "cluster_min_usd", "confluence_window_min",
      "confluence_min_usd", "confluence_min_sellers",
      "confluence_cooldown_min", "confluence_min_add_pct"]),
    ("Noise control", ["token_cooldown_min", "followup_min"]),
]


def _settings_keyboard(advanced: bool) -> dict:
    return {"inline_keyboard": [[
        {"text": "‹ Main" if advanced else "⚙️ Advanced",
         "callback_data": "st|main" if advanced else "st|adv"},
        {"text": "🏠 Home", "callback_data": "h|home"}]]}


def _settings_card(chat_id, advanced: bool = False) -> str:
    """This chat's alert thresholds, and which of them it chose itself.

    Per chat, because they are set per chat now. One global set meant tuning for
    one room retuned every other one -- silently, and with no way for those
    rooms to see it had happened.

    The main view is values only; what each one means, and the values shared
    by every chat, are behind Advanced. The one screen with an explanation
    under every row was most of a phone before the first number.

    CARD SYSTEM v3 (owner 2026-10-10, "design it like a pro"): line 1 the
    screen and its scope, the notification state under it, each group one
    titled box of `Label <b>value</b>` rows -- every value in words, "1.0
    SOL", "On", "30 min" -- and how to change one in the meta.
    """
    kit = audit_render.cardkit
    own = trackprefs.overrides(chat_id)
    try:
        until = alertprefs.paused_until(chat_id)
    except Exception:                                        # noqa: BLE001
        until = None
    notif = ("Notifications <b>paused</b>"
             + (f" · until {time.strftime('%b %d %H:%M UTC', time.gmtime(until))}"
                if until and until < 4e9 else "")
             if until else "Notifications <b>on</b>")
    titles = {"When one wallet alerts on its own": "Wallet alerts",
              "When several wallets together alert": "Confluence alerts",
              "Noise control": "Cooldowns"}
    sections = []
    for heading, keys in SETTING_GROUPS:
        rows = [k for k in keys if k in trackprefs.PER_CHAT_KEYS]
        Q = []
        for k in rows:
            label, why = SETTING_HELP.get(k, (k, ""))
            mark = " · <i>yours</i>" if k in own else ""
            # The default exit bar holds back STANDALONE cards only: a reply
            # under the room's entry card goes at any size until a bar is set.
            if k == "min_exit_usd" and k not in own:
                mark = " · standalone cards"
            Q.append(f"{audit_render.esc(label)} "
                     f"<b>{_setting_words(k, trackprefs.setting(chat_id, k))}</b>{mark}")
            if why and advanced:
                Q.append(f"<i>{audit_render.esc(why)}</i>")
        if heading == "When one wallet alerts on its own" and Q:
            # `trackprefs.clears` reads a wallet's own `thresholds` before
            # any value here, and nothing on this screen said so.
            # 2026-10-21: a box TICKED in a wallet's Track answers to that
            # wallet's own number only (blank = every size); these bars hold
            # lists saved before categories and an /add's unseen defaults.
            Q.append("<i>A box ticked in a wallet's Track uses only that "
                     "wallet's number (blank = every size). These bars apply to "
                     "lists saved before categories and to /add defaults.</i>")
        sections.append(audit_render._kit_section(
            titles.get(heading, heading), Q))

    if advanced:
        shared = [k for _, keys in SETTING_GROUPS for k in keys
                  if k not in trackprefs.PER_CHAT_KEYS and k in config.TUNABLE]
        Q = []
        for k in shared:
            label, _why = SETTING_HELP.get(k, (k, ""))
            attr, _cast = config.TUNABLE[k]
            Q.append(f"{audit_render.esc(label)} "
                     f"<b>{_setting_words(k, getattr(config, attr))}</b>")
        if Q:
            Q.append("<i>Worked out once before any chat is considered, so "
                     "they cannot differ per room.</i>")
        sections.append(audit_render._kit_section("Shared by every chat", Q))
        how = ("<code>/set min_buy_sol 2.5</code> changes one here · "
               "<code>/set min_buy_sol default</code> puts it back")
    else:
        how = ("<code>/set &lt;key&gt; &lt;value&gt;</code> changes one here · "
               "<code>default</code> puts it back")
    return kit.card(
        kit.head("settings", tag="SETTINGS", slot_html="this chat"),
        top=["When a tracked wallet's trade is worth a message", notif],
        sections=sections, foot=[audit_render._kit_meta(how)],
        budget=kit.PANEL, name="settings")


def _setting_words(key: str, value) -> str:
    """A setting's value as a reader says it: On/Off, SOL, minutes, wallets."""
    if isinstance(value, bool):
        return "On" if value else "Off"
    if key.endswith("_sol"):
        return f"{value:g} SOL" if isinstance(value, (int, float)) else f"{value} SOL"
    if key.endswith("_usd"):
        return f"${value:,.0f}" if isinstance(value, (int, float)) else f"${value}"

    if key.endswith("_usd"):
        return (f"${value:,.0f}" if isinstance(value, (int, float))
                else f"${value}")
    if key.endswith("_min"):
        return f"{value:g} min" if isinstance(value, (int, float)) else f"{value} min"
    if key in ("cluster_min_wallets", "confluence_min_sellers"):
        return f"{value} wallets"
    if key.endswith("_pct"):
        # 0 is the bar switched off, not "0%" (which reads as "every buy").
        return (f"{value:g}%" if isinstance(value, (int, float)) and value
                else "Off")
    return str(value)


# --------------------------------------------------------------- tracking --
#
# The configuration form, as an inline keyboard that edits itself.
#
# The draft lives in memory keyed by the MESSAGE, not in the database. A form
# somebody abandoned must not become a subscription, and a form that survived a
# redeploy would be a subscription nobody pressed Save on. Losing a draft to a
# restart costs one re-open; the other failure costs provider calls forever.
#
# Callback data has 64 bytes. "a:tk:ed:ethereum:" plus a 44-character Solana
# mint is already 61, so only the ENTRY point carries the address -- every
# button inside the form is "a:tk:e:dca" and reads the token off the draft.
_TRACK_DRAFTS: dict = {}
_TRACK_DRAFT_CAP = 200

# The threshold ladders a Telegram button cycles through. The dashboard takes a
# number; a phone gets a tap. Values come from the service's own bands so a
# ladder cannot offer something the service would clamp.
_TRACK_LADDERS = {
    "price_pct":     [10, 20, 30, 50, 100],
    "mcap_pct":      [10, 25, 50, 100, 200],
    "liquidity_pct": [10, 25, 50, 75],
    "volume_x":      [1.5, 2, 3, 5, 10],
    "add_usd":       [100, 500, 1000, 5000, 25000],
    "reduce_pct":    [10, 25, 50, 75, 100],
    "position_usd":  [1000, 10000, 50000, 250000],
}


def _track_draft(chat_id, mid, chain=None, token=None, symbol=None):
    """The form state for one message, created on first open.

    Seeded from the live subscription when there is one, so Edit opens on what
    is actually running rather than on the defaults -- a form that silently
    resets somebody's choices is worse than no form.
    """
    key = (chat_id, mid)
    if key in _TRACK_DRAFTS:
        return _TRACK_DRAFTS[key]
    if not chain or not token:
        return None
    # Bounded, because this is a process-lifetime dict on a long-running bot.
    # Oldest first: a draft nobody has touched in hours is not being filled in.
    if len(_TRACK_DRAFTS) >= _TRACK_DRAFT_CAP:
        for k in list(_TRACK_DRAFTS)[:_TRACK_DRAFT_CAP // 4]:
            _TRACK_DRAFTS.pop(k, None)
    live = tracking_service.get(chat_id, chain, token)
    d = {
        "chain": chain, "token": token,
        "symbol": symbol or live.get("symbol"),
        "duration": tracking_service.DEFAULTS["duration"],
        "intervals": list(live.get("intervals")
                          or tracking_service.DEFAULTS["intervals"]),
        "events": list(live.get("events")
                       or tracking_service.DEFAULTS["events"]),
        "thresholds": dict(live.get("thresholds")
                           or tracking_service.normalise_thresholds({})),
    }
    _TRACK_DRAFTS[key] = d
    return d


def _track_vocab() -> dict:
    """Display names, taken from the service so nothing is spelled twice."""
    return {"events": {k: v["label"]
                       for k, v in tracking_service.EVENTS.items()}}


def _track_keyboard(d: dict) -> dict:
    """The form. Built from the service's vocabulary, never from a literal list.

    Every row is generated, so adding an event to tracking_service.EVENTS puts
    it on this keyboard with no edit here. That is the point: a checkbox that
    exists in one place and not the other is how a user selects something the
    worker will never evaluate.
    """
    def tick(on, text):
        return ("✅ " if on else "▫️ ") + text

    # SAVE FIRST, and again at the end. This keyboard runs to about thirty
    # buttons, so a commit row only at the bottom is a commit nobody
    # reaches -- reported as a loop between the offer and the form, with
    # tracking never starting. The top row is the one always on screen.
    save = [{"text": "💾 Save tracking", "callback_data": "a:tk:sv"},
            {"text": "✕ Cancel", "callback_data": "a:tk:x"}]
    rows = [list(save), [{"text": "⏱ How long", "callback_data": "a:tk:noop"}]]
    # SIX ON ONE ROW WAS THE WORST OF IT: "1h ... ... ... ... ...".
    # "Until I stop" is a duration too (owner 2026-11-06), named in words
    # by the service, never by a second list here.
    rows += audit_render.fit_rows([{"text": tick(d["duration"] == name,
                                     tracking_service.duration_label(name)),
                        "callback_data": f"a:tk:d:{name}"}
                       for name in tracking_service.DURATIONS])

    rows.append([{"text": "🔁 Check every", "callback_data": "a:tk:noop"}])
    ivals = [n for n in tracking_service.INTERVALS
             if tracking_service.INTERVALS[n] >= tracking_service.MIN_INTERVAL_SEC]
    rows += audit_render.fit_rows([{"text": tick(n in d["intervals"], n),
                        "callback_data": f"a:tk:i:{n}"} for n in ivals])

    for title, group in (("👛 Wallet events", tracking_service.WALLET_EVENTS),
                         ("📈 Token events", tracking_service.TOKEN_EVENTS),
                         ("💼 Position events", tracking_service.POSITION_EVENTS)):
        rows.append([{"text": title, "callback_data": "a:tk:noop"}])
        # TWO PER ROW TRUNCATED THE LONG ONES. "Dormant / re-entry"
        # came out "Dormant / re-..." beside a short label that fit,
        # because the row is only as readable as its widest member.
        rows += audit_render.fit_rows(
            [{"text": tick(k in d["events"],
                           group[k].get("short") or group[k]["label"]),
              "callback_data": f"a:tk:e:{k}"} for k in group])

    # Thresholds, and only for the events that actually use them. A band for a
    # switched-off event is a control with no effect, which trains people to
    # ignore the ones that do something.
    bands = [(k, spec) for k, spec in tracking_service.EVENTS.items()
             if spec.get("threshold") and k in d["events"]]
    if bands:
        rows.append([{"text": "🎚 Thresholds (tap to change)",
                      "callback_data": "a:tk:noop"}])
        made = []
        for k, spec in bands:
            tk = spec["threshold"]
            val = d["thresholds"].get(tk)
            unit = tracking_service.THRESHOLDS[tk]["unit"]
            shown = (f"${val:,.0f}" if unit == "$" else f"{val:g}{unit}")
            made.append({"text": f"{spec.get('short') or spec['label']}:"
                                 f" {shown}",
                         "callback_data": f"a:tk:t:{tk}"})
        # These carry a label AND a number, so most of them need a row
        # of their own -- which the width rule works out rather than
        # being told.
        rows += audit_render.fit_rows(made)

    rows.append(list(save))
    return {"inline_keyboard": rows}


def _track_form_text(d: dict, chat_id) -> str:
    """What the form says above the buttons, including what it will cost."""
    state = tracking_service.get(chat_id, d["chain"], d["token"])
    costs = any(tracking_service.EVENTS.get(e, {}).get("needs") == "market"
                for e in d["events"])
    L = [f"🔔 <b>Set alerts — {audit_render.esc(d.get('symbol') or 'token')}</b>",
         f"<code>{audit_render.esc(d['token'])}</code>",
         "", audit_render.tracking_line(state), ""]
    if not d["intervals"] and not d["events"]:
        L.append("<i>Pick at least one interval or one event, then save.</i>")
    else:
        every = " · ".join(d["intervals"]) or "no clock"
        until = ("until you stop it" if d["duration"] == tracking_service.NO_END
                 else f"for {d['duration']}")
        L.append(f"<i>Will check {audit_render.esc(every)} for "
                 f"{len(d['events'])} kind(s) of event, "
                 f"{audit_render.esc(until)}.</i>")
    L.append("<i>" + ("Token events need a price lookup each check."
                      if costs else
                      "Nothing selected needs a lookup — this costs no API "
                      "calls at all.") + "</i>")
    return "\n".join(L)


async def _track_callback(client, parts, chat_id, mid, who=None) -> bool:
    """The a:tk: buttons. Returns True when it owned the press.

    Lives here rather than in audit/command.py because tracking is a service,
    and audit/ imports no service by design -- that direction is what makes the
    whole layer deletable, and one convenient import would end it.
    """
    what = parts[2] if len(parts) > 2 else ""
    if what == "noop":
        return True

    if what == "on":                       # START TRACKING, now
        # The button says "Track this token", so it tracks the token. It
        # used to open the form, whose commit was a Save row at the bottom
        # of thirty buttons -- reported as a loop between two screens that
        # never started anything.
        #
        # DEFAULTS, and they cost nothing: `costs_provider_calls` is False
        # for the wallet events, so starting without asking cannot spend a
        # provider call on somebody's behalf. Everything is editable after.
        chain = parts[3] if len(parts) > 3 else "solana"
        token = ":".join(parts[4:])
        if not token:
            return True
        live = tracking_service.get(chat_id, chain, token)
        res = tracking_service.enable(
            chat_id, chain, token, symbol=live.get("symbol"),
            duration=tracking_service.DEFAULTS["duration"],
            intervals=list(tracking_service.DEFAULTS["intervals"]),
            events=list(tracking_service.DEFAULTS["events"]),
            thresholds=dict(live.get("thresholds") or {}))
        state = tracking_service.get(chat_id, chain, token)
        await _safe_edit_or_send(
            client, chat_id, mid,
            audit_render.tracking_panel(state, token, state.get("symbol"),
                                        _track_vocab()),
            audit_render.track_keyboard(chain, token, state))
        if not res.get("ok"):
            # Said out loud. A button that silently does nothing is the bug
            # this whole change exists to remove.
            await reply(client, chat_id,
                        f"<i>{audit_render.esc(res.get('detail') or res.get('error') or 'could not start tracking')}</i>",
                        mid)
        return True

    if what == "ed":                       # open the form
        chain = parts[3] if len(parts) > 3 else "solana"
        token = ":".join(parts[4:])
        if not token:
            return True
        _TRACK_DRAFTS.pop((chat_id, mid), None)
        d = _track_draft(chat_id, mid, chain, token)
        await _safe_edit_or_send(client, chat_id, mid,
                                 _track_form_text(d, chat_id),
                                 _track_keyboard(d))
        return True

    if what in ("pa", "re", "st"):         # pause / resume / stop
        chain = parts[3] if len(parts) > 3 else "solana"
        token = ":".join(parts[4:])
        sub = tracking_service.get(chat_id, chain, token)
        if not sub.get("id"):
            await reply(client, chat_id, "<i>Nothing is tracked here.</i>", mid)
            return True
        res = ({"pa": tracking_service.pause, "re": tracking_service.resume,
                "st": tracking_service.stop}[what])(sub["id"])
        state = tracking_service.get(chat_id, chain, token)
        await _safe_edit_or_send(
            client, chat_id, mid,
            audit_render.tracking_panel(state, token, state.get("symbol"),
                                        _track_vocab()),
            audit_render.track_keyboard(chain, token, state))
        if not res.get("ok"):
            await reply(client, chat_id,
                        f"<i>{audit_render.esc(res.get('detail') or res.get('error') or 'that did not work')}</i>",
                        mid)
        return True

    d = _track_draft(chat_id, mid)
    if d is None:
        # A form from a previous process. Said plainly rather than ignored: a
        # button that does nothing reads as a broken bot.
        await reply(client, chat_id,
                    "<i>That form expired — open the token again to set "
                    "alerts.</i>", mid)
        return True

    if what == "x":
        _TRACK_DRAFTS.pop((chat_id, mid), None)
        state = tracking_service.get(chat_id, d["chain"], d["token"])
        await _safe_edit_or_send(
            client, chat_id, mid,
            audit_render.tracking_panel(state, d["token"], d.get("symbol"),
                                        _track_vocab()),
            audit_render.track_keyboard(d["chain"], d["token"], state))
        return True

    if what == "d" and len(parts) > 3:
        d["duration"] = parts[3]
    elif what == "i" and len(parts) > 3:
        n = parts[3]
        d["intervals"] = ([x for x in d["intervals"] if x != n]
                          if n in d["intervals"] else d["intervals"] + [n])
    elif what == "e" and len(parts) > 3:
        n = parts[3]
        d["events"] = ([x for x in d["events"] if x != n]
                       if n in d["events"] else d["events"] + [n])
    elif what == "t" and len(parts) > 3:
        key = parts[3]
        ladder = _TRACK_LADDERS.get(key) or []
        if ladder:
            cur = d["thresholds"].get(key)
            try:
                i = ladder.index(cur)
            except ValueError:
                i = -1
            d["thresholds"][key] = ladder[(i + 1) % len(ladder)]
    elif what == "sv":
        res = tracking_service.enable(
            chat_id, d["chain"], d["token"], symbol=d.get("symbol"),
            duration=d["duration"], intervals=d["intervals"],
            events=d["events"], thresholds=d["thresholds"])
        if not res.get("ok"):
            await reply(client, chat_id,
                        f"<i>{audit_render.esc(res.get('detail') or 'Could not save that.')}</i>",
                        mid)
            return True
        _TRACK_DRAFTS.pop((chat_id, mid), None)
        # The baseline is taken on the first check that reads a market rather
        # than here. Saving must not make a provider call: a form somebody
        # tapped twice would be two lookups for one subscription.
        state = tracking_service.get(chat_id, d["chain"], d["token"])
        await _safe_edit_or_send(
            client, chat_id, mid,
            audit_render.tracking_panel(state, d["token"], d.get("symbol"),
                                        _track_vocab()),
            audit_render.track_keyboard(d["chain"], d["token"], state))
        return True

    await _safe_edit_or_send(client, chat_id, mid,
                             _track_form_text(d, chat_id), _track_keyboard(d))
    return True


async def _safe_edit_or_send(client, chat_id, mid, text, markup) -> None:
    """Edit the panel in place, and fall back to a new message.

    Telegram refuses an edit whose text and markup are both unchanged, and it
    refuses one on a message too old to edit. Neither is worth an error to the
    user, but neither may swallow the panel either -- so a refused edit becomes
    a fresh message rather than silence.
    """
    r = await tg(client, "editMessageText", chat_id=chat_id, message_id=mid,
                 text=text, parse_mode="HTML",
                 disable_web_page_preview=True, reply_markup=markup)
    if (r or {}).get("ok"):
        return
    desc = str((r or {}).get("description") or "")
    if "not modified" in desc:
        return
    await tg(client, "sendMessage", chat_id=chat_id, text=text,
             parse_mode="HTML", disable_web_page_preview=True,
             reply_markup=markup)

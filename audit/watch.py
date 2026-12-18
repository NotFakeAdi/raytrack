"""Watch a token, and say something when the right kind of wallet buys it.

/scan answers "who holds this now". This answers "tell me when someone worth
noticing gets in", which is the same question asked continuously instead of
once.

It rides the webhook the tracker already owns. That webhook is registered
against a list of addresses; the tracker fills it with the wallets it follows,
and a watch adds the token's POOL address. Every swap against that pool then
arrives at /helius within seconds — no polling, and no second integration.

Only three kinds of buyer are worth waking a group for, and they are the three
asked for: whales, wallets that have been dormant, and wallets created days
ago. Everyone else is dropped without a lookup.

    THE COST PROBLEM, AND THE PRE-FILTER

Deciding whether a buyer is dormant or fresh needs its signature history, which
is several Helius calls for a wallet nobody has seen before. A token that is
actually running produces hundreds of buyers a minute, and enriching all of
them would burn a day's quota in an afternoon.

So the buy's dollar size is checked first. That number is already in the
webhook payload — SOL moved against a cached SOL price — and costs nothing.
Buys under the floor are discarded unread, and only what survives is looked up.
This ordering is the whole reason the feature is affordable.
"""
import asyncio
import itertools
import json
import os
import time
from typing import NamedTuple

import config
from . import store
from . import worth as _worth
import flags
import repairs

from . import chains
from . import gecko as _gecko
from .classify import DEFAULTS, apply_trader_tags
from .helius import Helius
from . import cardkit
from .cardkit import cap_fits
from .market import gecko_market, jupiter_market, known_chain, market_for
from .solana import SolanaAdapter, dormancy_gap, waking_span
from . import evm

FILE = config.DATA_DIR / "watches.json"

# Under this, a buy is not worth the calls it would take to judge it. Deliberately
# low relative to the whale threshold: a freshly made wallet putting in $600 is
# exactly the thing worth seeing, and it is the BUY that is small, not the
# wallet. Tunable per deployment, not per chat — it protects a shared quota.
MIN_BUY_USD = float(os.getenv("WATCH_MIN_BUY_USD", "250"))

# What a buy can be paid in and still be priced for free.
#
# A purchase does not have to move native lamports. Reported 2026-09-12: a
# wallet put $14,000 into a watched token through a Jupiter route and `buys()`
# sized it at SIXTY-SIX CENTS, because the only lamports that left the wallet
# were the fee. It paid in another token entirely, and the same reads for USDC,
# for USDT, and for wrapped SOL a wallet already holds -- all of which are
# token transfers rather than balance changes. Anything else is priced from the
# token side in `_leg_usd`, because "we could not price what it paid" must not
# arrive at the size floor looking like "it paid nothing".
WSOL = "So11111111111111111111111111111111111111112"
# CASH is Phantom's dollar (issued through Bridge, redeemable 1:1, 6
# decimals; mint from docs.phantom.com/cash). Owner's report 2026-10-20,
# $FTR: the dormant wallet paid for its buy in CASH, and a payment in a
# stable this table did not list could only ever be "some third token".
STABLE_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": 1.0,   # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": 1.0,   # USDT
    # World Liberty Financial's USD1: the quote of LetsBonk / Raydium's USD1
    # pairs. Missing, a USD1-paid buy was token-for-token -- unpriced, and a
    # SELL of the USD1 stored beside it (review of the owner's 2026-10-20
    # "not accuracy in market cap bought, sold"). Also in config.QUOTE_MINTS.
    "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB": 1.0,   # USD1
    # Phantom's CASH (Bridge / Stripe Open Issuance), the dollar of Phantom
    # Cash accounts and swaps -- the same hole as USD1 (review of the
    # 2026-10-20 accuracy branch). Every stablecoin list carries both:
    # STABLE_SYMBOLS below (flows imports it), config.QUOTE_MINTS,
    # wallet_ledger.CASH_*, audit.solana.STABLE_MINTS, providers.solscan.
    # STABLES, providers.zerion.STABLE_ADDRESSES.
    "CASHx9KJUStyftLFWGvEVf59SGeG9sh5FfcnZMVPCASH": 1.0,   # CASH
}
# How a card names each one. Beside the table it describes, so a stable
# added above cannot be printed as another one's ticker ("USDT" was the
# answer for anything that was not USDC while there were only two).
STABLE_SYMBOLS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
    "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB": "USD1",
    "CASHx9KJUStyftLFWGvEVf59SGeG9sh5FfcnZMVPCASH": "CASH",
}

# When a buy's native side is a PAYMENT, not the fee. Defined here because
# `flows` imports this module (flows.MIN_TRADE_SOL / flows.FEE_CEILING_SOL are
# these two): the watch judge (`_leg_usd`) and the tracked valuation
# (`flows.value_leg`) decide that one fact by one pair of numbers.
#
# Below MIN_TRADE_SOL a "payment" is the network fee and the rent for an
# associated token account (0.00204 SOL), not a purchase. A claim that creates
# an ATA spends real lamports and would otherwise be recorded as a buy of
# whatever it claimed -- at a cost basis of about thirty cents, which then
# reads as a 1000x when the token is sold.
MIN_TRADE_SOL = 0.003
# A leg paid in STABLES still carries the fee payer's own lamports: the network
# fee, the ATA rent (0.00204 SOL), a priority fee or a Jito tip, and a pump.fun
# volume account -- together up to about 0.015 SOL on a bot's "turbo" setting.
# That is not a SOL payment beside the stables. The second review of the
# 2026-10-20 accuracy branch: judged against MIN_TRADE_SOL, a $14,000 USDC
# first buy carrying 0.003244 SOL (rent + base fee + a 0.0012 priority fee)
# with no SOL price read was UNPRICED -- "USD unpriced" on the card and NO
# cost basis in the ledger, for good. Read only for a leg that also paid in
# stables; a pure-SOL leg's SOL IS the payment.
FEE_CEILING_SOL = 0.02

# What the size floor turned away and could not price. Reported through
# `lookup_health`, because a buy nobody could size is a buy nobody looked at,
# and that is a decision the bot made rather than a silence to be discovered.
UNPRICED = {"seen": 0, "valued_from_token": 0, "unknown": 0}

# Longest the whole pricing effort may take before the card falls back to
# the chain balance. The webhook is answered from this call path, and
# Helius redelivers what it is not answered about.
PRICE_BUDGET = float(os.getenv("WATCH_PRICE_BUDGET", "25"))

# How long a wallet's claim may stand before it is treated as abandoned.
# A claim ends inside the judgement that set it -- a label, a decline, or a
# release on a raise -- except when that judgement never finishes in this
# process: a deploy mid-judgement (the claim is in watches.json), a
# cancellation, a hang. Such a claim held every later buy from the wallet
# with no card and no count, for the life of the watch (the 2026-10-21
# review). The slowest honest judgement is the pricing budget, a GMGN read
# (60s) and the history retry; five minutes is well past all of them, and
# `claimId` keeps a judgement that outlives it from writing over its
# successor.
CLAIM_TTL = float(os.getenv("WATCH_CLAIM_TTL", "300"))
_CLAIM_SEQ = itertools.count(1)

# A wallet gets one full card per token: its first buy. Everything after that is
# the same wallet adding to a position it already took, which is a smaller fact
# and gets a smaller message. Six identical cards for one whale averaging in is
# how a group mutes a bot.
#
# Those follow-ups are rate-limited on their own. Someone buying in ten clips
# over a minute is one decision, not ten.
DCA_COOLDOWN = 5 * 60

# The ceiling on how far back a position is walked. Every signature on the token
# account is read below this, so the totals mean "since the first buy" rather
# than "recently" -- which was the whole point of showing them. Past it, the
# card says the window was capped instead of implying a complete history.
MAX_POSITION_TXS = 2000

# Top-ups have their own floor, far below the one that guards a first buy. That
# floor exists to protect an expensive lookup; a top-up costs a market cap call
# and nothing else, so a wallet worth five thousand dollars adding two hundred
# more is worth reporting. Applying the big floor to both is why a fresh wallet
# adding to its position went unmentioned.
MIN_DCA_USD = float(os.getenv("WATCH_MIN_DCA_USD", "100"))

# How many of one quiet window's clips are kept, each under its OWN signature.
# They are the trades the top-up records (`data.record.watch_alert`), one row
# per swap -- not the window's sum under its last signature ($Dacity,
# 2026-10-21: "these 'added' 10k or 5k messages looks like it's not reading
# the right buys"). The window lasts DCA_COOLDOWN (five minutes), so this
# binds only on a program buying every second or so; a clip past it gets no
# row from the top-up and is left to the per-signature writers (the tracked
# feed, the history backfill) -- less recorded, never a row counted twice.
# Most watched wallets are UNTRACKED, so neither of those may ever store it:
# the cut is counted (`clipsCut`, frozen on the alert as `clips_unstored`)
# and every follow-up whose period holds that window says "AT LEAST". Was 50:
# compact entries (usd, ts, sig, qty), so a much higher cap costs a few KB
# in watches.json for the rare wallet that reaches it.
CLIPS_KEPT = 250

# A ceiling on how many wallets a single token may put through enrichment per
# hour. A token going vertical can produce qualifying buys faster than they can
# be judged, and the quota is shared with every scan and every other watch.
HOURLY_LOOKUPS = 40

# There was a MM_MIN_TXS here, and a "market maker" label built on it: dozens of
# transactions with one token, therefore a desk quoting both sides.
#
# It was wrong. A wallet with a hundred trades on one token turned out to be an
# ordinary very active trader -- 341 tokens in a month, 820 buys against 382
# sells, and one token it had created. A transaction count cannot separate that
# from market making, because the thing that separates them is whether the flow
# is balanced, and counting signatures does not say which direction any of them
# went.
#
# The count itself is on the card, which is the honest version of the same
# observation: "already 100+ transactions on this token" lets the reader draw
# the conclusion the data actually supports.

# What the prompt offers when an address is pasted. A watch is a standing cost
# — it holds a pool on the webhook and spends quota on every qualifying buy.
OFFERS = (("30m", 1800), ("2h", 7200), ("12h", 43200), ("24h", 86400), ("3d", 259200))
# NO LIMIT, NO DEFAULT END (owner, 2026-11-06: "I want the number of days to
# be custom, not only 7 days max, if I put 300 days, it watches for 300
# days, remove limit, and simply if I do /watch ca, it puts infinite time").
# A bare /watch runs until /unwatch; any typed length is taken as typed. It
# was 6h by default and 14 days at most. "No end" is a clock set
# `cardkit.NO_END_S` ahead, so every `until > now` reader needs no change.
NO_END_SECONDS = cardkit.NO_END_S
DEFAULT_SECONDS = NO_END_SECONDS
MAX_SECONDS = NO_END_SECONDS
#: Words that ask for no end, beside a bare /watch.
NO_END_WORDS = ("forever", "inf", "infinite", "always", "noend", "no-end",
                "nonstop", "∞")

# Watches per chat. Any number of tokens can be watched at once -- the registry
# is keyed by mint and they are independent -- but each one holds a pool on a
# shared webhook and can spend quota at any moment, so there is a ceiling rather
# than an invitation to watch a hundred.
MAX_PER_CHAT = 10

_db: dict = {"tokens": {}}
_lock = asyncio.Lock()

# Custom durations asked for but not yet answered, keyed by the prompt message
# a reply will point back at. A button cannot collect text, so the flow is:
# tap Custom -> the bot asks with force_reply -> the reply arrives as an
# ordinary message carrying reply_to_message, which is what makes it findable
# again in a busy group. In memory only, and short-lived by design: an
# unanswered prompt is not worth surviving a restart.
_pending: dict[tuple, dict] = {}
PENDING_TTL = 600


def ask_custom(chat_id, prompt_mid: int, mint: str, user_id) -> None:
    now = time.time()
    for k, v in list(_pending.items()):
        if now - v["at"] > PENDING_TTL:
            del _pending[k]
    _pending[(int(chat_id), int(prompt_mid))] = {"mint": mint, "user": user_id, "at": now}


def take_custom(chat_id, reply_to_mid: int, user_id) -> str | None:
    """The mint this reply is answering, if it is answering one.

    Checks who replied. In a group the prompt is visible to everyone, and a
    watch started by whoever typed first rather than whoever asked is a watch
    nobody chose.
    """
    key = (int(chat_id), int(reply_to_mid))
    p = _pending.get(key)
    if not p or time.time() - p["at"] > PENDING_TTL:
        _pending.pop(key, None)
        return None
    if p["user"] and user_id and int(p["user"]) != int(user_id):
        return None
    del _pending[key]
    return p["mint"]


#: Claims a previous process left in the registry, dropped at load, for
#: /health (`lookups.funnel.claims_released_at_boot`).
BOOT_CLAIMS: dict = {"claims": 0, "held_buys": 0}


def _drop_boot_claims(tokens: dict) -> None:
    """A claim in the file on boot is a judgement the previous process never
    finished -- a deploy or restart mid-judgement. Nothing in this process
    will ever finish it, and it held every later buy from the wallet with
    no card and no count (the 2026-10-21 review). Dropped, so the wallet's
    next buy is judged from scratch; the buys held behind it are counted,
    never sent as a label-less top-up."""
    for t in tokens.values():
        alerted = t.get("alerted") if isinstance(t, dict) else None
        if not isinstance(alerted, dict):
            continue
        for wallet in [w for w, r in alerted.items()
                       if isinstance(r, dict) and r.get("claimed")]:
            rec = alerted.pop(wallet)
            BOOT_CLAIMS["claims"] += 1
            BOOT_CLAIMS["held_buys"] += int(rec.get("pendingBuys") or 0)
    if BOOT_CLAIMS["claims"]:
        print(f"[watch] dropped {BOOT_CLAIMS['claims']} unfinished claim(s) "
              f"left by the previous process ({BOOT_CLAIMS['held_buys']} "
              "held buy(s) behind them)")


def _load() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
        tokens = d.get("tokens") or {}
    except Exception:
        return {"tokens": {}}
    try:
        _drop_boot_claims(tokens)
    except Exception as e:                                   # noqa: BLE001
        print("[watch] boot claims not checked:", type(e).__name__)
    return {"tokens": tokens}


# The state written here is two very different things. A watch itself -- which
# tokens this chat is following, until when -- must survive a restart or the
# feature is broken. The per-wallet bookkeeping under it, which wallets have
# already been alerted on, is a duplicate-suppression cache: losing a few
# seconds of it costs at most one repeated alert.
#
# They were written the same way: a full re-serialisation of the file on every
# buy of a watched token. At a realistic size that is 21ms of blocking CPU
# inside the event loop, per buy, which stalls every Telegram reply and every
# other webhook behind it. The cheap half is now coalesced and the durable
# half still writes through.
_SAVE_EVERY = 2.0
_dirty = False
_saved_at = 0.0

#: The last registry write that failed, IN MEMORY, for /health
#: (`lookup_health()["registry_save"]`). A failed save used to be a bare
#: `pass` (the 2026-10-21 watchlist audit): the watch kept working until the
#: next deploy and then vanished, with nothing anywhere saying it had never
#: reached the volume.
SAVE_STATE: dict = {"last_error": None, "at": None, "last_ok_at": None,
                    "failures": 0}


def _save(force: bool = True) -> None:
    """Written and renamed, so a crash mid-write cannot leave a half-written
    file that silently drops every watch on the next boot.

    force=False marks it dirty and writes only if the last write was a moment
    ago; flush() catches whatever is left on the minute worker.
    """
    global _dirty, _saved_at
    if not force and time.time() - _saved_at < _SAVE_EVERY:
        _dirty = True
        return
    try:
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            # No indent: the file is machine-read, and at this size the
            # whitespace is a quarter of the write time and half the bytes.
            json.dump(_db, f, separators=(",", ":"))
        os.replace(tmp, FILE)
        _dirty, _saved_at = False, time.time()
        SAVE_STATE["last_ok_at"] = int(_saved_at)
    except Exception as e:
        # A watch that cannot be persisted still works until restart -- and
        # is gone after it, so the failure is said (log + /health), never
        # swallowed. The exception's NAME only: a path can carry the volume.
        SAVE_STATE.update(last_error=type(e).__name__, at=int(time.time()),
                          failures=SAVE_STATE.get("failures", 0) + 1)
        print("[watch] registry not saved:", type(e).__name__,
              "-- watches survive only until the next restart")


def flush() -> None:
    """Write anything the coalescing left behind."""
    if _dirty:
        _save(force=True)


_db = _load()


# ---------------------------------------------------------------- registry --

def parse_duration(text: str) -> int | None:
    """"90m", "2h", "3d" -> seconds. Minutes to days, because the span asked for
    ranges from watching a launch for ten minutes to sitting on a token for a
    week, and one unit cannot cover both. No upper limit (owner, 2026-11-06):
    "300d" is 300 days, anything past `NO_END_SECONDS` is no end, and the
    `NO_END_WORDS` ("forever") ask for no end outright."""
    import re
    t = (text or "").strip().lower()
    if t in NO_END_WORDS:
        return NO_END_SECONDS
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|min|mins|h|hr|hrs|hour|hours|d|day|days|w)",
                     t)
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2)
    mult = 60 if unit.startswith("m") else 3600 if unit.startswith("h")         else 604800 if unit == "w" else 86400
    secs = int(min(n * mult, MAX_SECONDS))
    return secs if secs >= 60 else None


def _alerts_since_seat(t: dict, seat: dict) -> int:
    """How many alerts THIS room's watch has seen: labelled records at or
    after the room's own seat.

    The alert record lives on the token and is shared by every room watching
    it (the rule `dormant_buyers` already applies). Counted whole, a room
    that started watching an hour ago was shown "3 alerts" from before it
    joined. A record with no time (an old shape) counts only for a seat with
    no time either -- neither can be placed after the other."""
    seat_at = (seat or {}).get("at") or 0
    n = 0
    for v in (t.get("alerted") or {}).values():
        if isinstance(v, dict):
            if v.get("labels") and (v.get("at") or 0) >= seat_at:
                n += 1
        elif not seat_at:
            n += 1
    return n


def watching(chat_id) -> list[dict]:
    """Every live watch in this chat, soonest to expire first -- the one about
    to lapse is the one worth seeing."""
    now = time.time()
    out = [{**t, "mint": m, "until": t["chats"][str(chat_id)].get("until"),
            # This room's own starting cap wins over the token-wide one, which
            # belongs to whichever chat watched it first.
            "mcapAtWatch": (t["chats"][str(chat_id)].get("mcapAt")
                            or t.get("mcapAtWatch")),
            "alerts": _alerts_since_seat(t, t["chats"][str(chat_id)])}
           for m, t in _db["tokens"].items()
           if str(chat_id) in (t.get("chats") or {})
           and (t["chats"][str(chat_id)].get("until") or 0) > now]
    return sorted(out, key=lambda t: t["until"])


def is_watching(mint: str, chat_id) -> bool:
    e = _db["tokens"].get(mint) or {}
    seat = (e.get("chats") or {}).get(str(chat_id))
    return bool(seat and (seat.get("until") or 0) > time.time())


DORMANT_LABELS = ("dormant_7d", "dormant_10d")

# Below this, "it woke up and then moved" is not a claim the data supports.
#
# On an EVM chain a buy is almost always preceded by an `approve()` a few
# seconds earlier, and the swap itself lands in the wallet's own history too, so
# `waking_span` legitimately returns single-digit seconds for most buyers. That
# is one cluster of activity, not a wallet stirring and then acting on it.
#
# Both judges and the dormant card read this ONE constant, because they did not
# and the card contradicted itself: the summary said "moved 1m before buying"
# above a reasons block that had declined to say any such thing. Reported on a
# 58-row $ASTEROID list where all but one row read "moved 1m".
WOKE_MIN_SEC = 60


def dormant_buyers(mint: str, chat_id) -> list[dict]:
    """Every dormant wallet that bought this token since THIS chat started.

    Since this chat, not since the token was first watched: the alert record
    lives on the token and is shared by every room watching it, so a room that
    joined yesterday would otherwise be shown a week of buys it never saw.

    Sorted by how long each wallet had been asleep, longest first. That is the
    ordering the list exists for -- a wallet that woke after two years is a
    different event from one that woke after eight days, and by alert time they
    are indistinguishable.
    """
    entry = _db["tokens"].get(mint) or {}
    since = ((entry.get("chats") or {}).get(str(chat_id)) or {}).get("at") or 0

    out = []
    for wallet, rec in (entry.get("alerted") or {}).items():
        if not isinstance(rec, dict):
            continue
        if not any(l in DORMANT_LABELS for l in (rec.get("labels") or [])):
            continue
        at = rec.get("at") or 0
        if since and at < since:
            continue
        gap = rec.get("gapSec") or 0
        if not gap:
            # Alerted before the gap was recorded. The wallet's own history can
            # still answer it while the enrichment cache is warm; when it is
            # not, the row says so rather than sorting on a zero it invented.
            try:
                from .solana import dormancy_gap
                # The token's chain, not the default. The wallet cache is keyed
                # by chain now, so asking without one looks in Solana's
                # namespace and finds nothing for every Ethereum and Base
                # wallet -- which read as "length not yet read back" forever on
                # exactly the rows this list is sorted by.
                w = store.get_wallet(wallet, entry_chain(mint, entry)) or {}
                gap = dormancy_gap(w.get("recentTs") or [],
                                   rec.get("buyTs") or at) or 0
            except Exception:
                gap = 0
        out.append({"wallet": wallet, "gapSec": gap,
                    "wokeSec": rec.get("wokeSec") or 0,
                    "at": at, "buyUsd": rec.get("buyUsd") or 0,
                    "buys": rec.get("buys") or 1,
                    "buyTs": rec.get("buyTs") or 0,
                    "checked": rec.get("gapChecked") or 0,
                    # The alert's own sentences, when it kept them.
                    "why": rec.get("why") or [],
                    "labels": rec.get("labels") or [],
                    # The position, kept price-free. What it is worth today is
                    # worked out at the render, from one price for the card,
                    # rather than stored per wallet and wrong within the hour.
                    "posAt": rec.get("posAt") or 0,
                    # When the read was ATTEMPTED and failed, which is not the
                    # same fact as posAt and must never be collapsed into it:
                    # posAt is what licenses the card to value the row.
                    "posFailedAt": rec.get("posFailedAt") or 0,
                    "heldTokens": rec.get("heldTokens") or 0,
                    "costUsd": rec.get("costUsd") or 0,
                    "boughtUsd": rec.get("boughtUsd") or 0,
                    "soldUsd": rec.get("soldUsd") or 0,
                    "realisedUsd": rec.get("realisedUsd") or 0,
                    "posBuys": rec.get("posBuys") or 0,
                    "posSells": rec.get("posSells") or 0,
                    "posPartial": rec.get("posPartial") or False,
                    # The alerted buy was DELIVERED to this wallet
                    # (`judge` keeps it): the payer's own token account
                    # never held it, so no walk of it is this row's bag.
                    "sentTo": rec.get("recipient")})
    # Longest sleep first; an unknown gap sorts last rather than as zero days.
    return sorted(out, key=lambda r: (r["gapSec"] or -1), reverse=True)


def value_positions(rows: list[dict], spot: float | None,
                    supply: float | None = None) -> list[dict]:
    """Price each stored position at today's number, once, for the whole card.

    Average entry is given as a market cap rather than a price per token,
    because that is the unit every other line on these cards uses and the one
    people actually compare -- "got in at $340k" means something on sight,
    "$0.00000034 a token" does not.
    """
    for r in rows:
        held, cost = r.get("heldTokens") or 0, r.get("costUsd") or 0
        # Zero held is a reading, not a gap: the wallet is out. Only an unread
        # position or a missing price leaves this unknown -- a sold-out sleeper
        # that printed nothing looked the same as one nobody had checked.
        read = bool(r.get("posAt")) and spot
        r["bagUsd"] = (held * spot) if read else None
        # Realised is money already out. Unrealised is only knowable with a
        # price; without one the row shows what is certain and says so.
        r["unrealUsd"] = ((r["bagUsd"] - cost) if r["bagUsd"] is not None
                          else None)
        r["pnlUsd"] = ((r.get("realisedUsd") or 0) + r["unrealUsd"]
                       if r["unrealUsd"] is not None else None)
        # Cost per token, then the cap that price implies.
        avg = (cost / held) if (held and cost) else None
        r["avgEntryUsd"] = avg
        r["avgEntryMc"] = (avg * supply) if (avg and supply) else None
    return rows


def dormant_counts(chat_id) -> dict:
    """{mint: how many dormant buyers} for every token this chat watches."""
    return {t["mint"]: len(dormant_buyers(t["mint"], chat_id))
            for t in watching(chat_id)}


# How many wallets one open of the card will go and read. Each is a handful of
# signature pages at roughly a second and a half, so this is a bound on how
# long the card takes to fill itself in -- and on what one open can cost when
# a token has had two hundred sleepers through it.
BACKFILL_BATCH = 30

# Signers read per pool per sweep. Each is one call, and past this the
# buy is left unattributed rather than blamed on the router the log
# named -- so the cap costs coverage, never correctness.
BASE_SIGNERS = 8

# How many log windows one sweep will read while catching up. Bounded because
# this shares a worker with follow-ups and watch expiry: a chain that has been
# down for a day should catch up over several minutes rather than holding
# everything else while it reads a day of blocks.
MAX_LOG_CHUNKS = 6

# Above this many transactions sent, a wallet is machinery.
#
# A card went out reading "WHALE added to $CUBE" about an address tagged
# "Relay: Solver" -- a bridge filler. It is an EOA, so asking the chain whether
# it is a contract says no; it holds real money, so the size test says whale;
# it trades constantly, so there is no dormancy to disqualify it. The one
# unambiguous thing about it is that it had sent SIXTEEN MILLION transactions,
# and no person has. An active trader might reach twenty thousand over years.
#
# The point of an alert is somebody who CHOSE to buy this token. A solver
# filling an order did not choose it, and a room reading these has no use for
# knowing that a bridge routed through the pool.
MACHINE_TXS = int(os.getenv("WATCH_MACHINE_TXS", "50000"))


async def backfill_gaps(mint: str, chat_id, limit: int = BACKFILL_BATCH) -> int:
    """Work out, from the chain, how long the sleepers on this token had slept.

    For alerts that fired before the gap was being written down. The alert
    said it at the time -- "silent for 15 days before this" -- and then the
    sentence went out to the chat and nowhere else, so the list built from
    those records has nothing to sort on and nothing to show.

    The wallet address and roughly when it bought are both on the record, and
    the wallet's signature history still answers the question, so it is
    recoverable. It is just not free, which is why it is a button and why it
    stops after `limit` wallets.

    Returns how many were filled in.
    """
    # Already-read wallets are skipped, not read again: one that came back with
    # no gap has been answered, and paying for that answer twice is how a read
    # that looks free stops being free.
    #
    # These facts are about the wallet, not about the room asking, so they are
    # cached on the token's own record and every chat watching it gets the
    # benefit. What is per-chat is which rows you are shown, which comes from
    # your own start time.
    rows = [r for r in dormant_buyers(mint, chat_id)
            if not r["gapSec"] and not r.get("checked")][:limit]
    if not rows:
        return 0

    filled = 0
    # Whichever chain the token is actually on.
    #
    # This asked Helius unconditionally, and the dormant list exists for every
    # watched token including the EVM ones -- so pressing "read the gaps" on a
    # Base or Ethereum token asked SOLANA about an 0x wallet. Helius answers
    # with no signatures, which reads as no history, which produces no gap, and
    # the row was then marked checked and rendered as "length not recorded, and
    # the chain no longer shows a gap". The chain shows it perfectly well; the
    # wrong chain was asked. A confident sentence built on a lookup that was
    # never going to work.
    on = chains.get(entry_chain(mint))

    async def _reader():
        """The right client for this chain, and how to close it.

        Two clients with unrelated lifecycles -- httpx closes with aclose, the
        Helius wrapper is an async context manager -- so the closer comes back
        alongside the reader rather than being sniffed for later. Guessing
        which one to call inside a finally block is how a connection leaks on
        the branch nobody exercised.
        """
        if on.is_evm:
            import httpx as _hx
            web = _hx.AsyncClient(timeout=_hx.Timeout(30.0, connect=8.0))
            return evm.EvmChain(web, on), web.aclose
        h = Helius(os.getenv("HELIUS_API_KEY", ""))
        await h.__aenter__()

        async def shut():
            await h.__aexit__(None, None, None)
        return SolanaAdapter(h), shut

    reader, close = await _reader()
    try:
        for r in rows:
            wallet = r["wallet"]
            try:
                w = store.get_wallet(wallet, on.key)
                if not (w or {}).get("recentTs"):
                    w = await reader.enrich(wallet)
                    store.put_wallet(w)
                # The buy time when it was kept, the alert time otherwise --
                # they are seconds apart, which does not move a gap measured
                # in days.
                when = r.get("buyTs") or r["at"]
                gap = dormancy_gap(w.get("recentTs") or [], when)
                woke = waking_span(w.get("recentTs") or [], when)
            except Exception as e:
                print("[backfill]", wallet[:8], type(e).__name__, e)
                continue
            if not gap:
                # Read successfully, and the history does not support a gap any
                # more -- the wallet has been busy since. Marked so the next
                # press does not pay to learn the same thing again.
                async with _lock:
                    rec = ((_db["tokens"].get(mint) or {}).get("alerted") or {}).get(wallet)
                    if isinstance(rec, dict):
                        rec["gapChecked"] = int(time.time())
                        _save(force=False)
                continue
            async with _lock:
                rec = ((_db["tokens"].get(mint) or {}).get("alerted") or {}).get(wallet)
                if isinstance(rec, dict):
                    rec.update({"gapSec": gap, "wokeSec": woke or 0,
                                "gapChecked": int(time.time())})
                    filled += 1
        _save()
    finally:
        try:
            await close()
        except Exception:
            pass
    return filled


# Only the rows a card actually shows. Reading a position is a signature walk
# and a parse per wallet, so doing it for a hundred sleepers to print twelve of
# them would be paying for eighty-eight answers nobody reads.
POSITION_ROWS = 12
POSITION_TTL = 6 * 3600


def positions_readable(mint: str) -> bool:
    """Can this token's positions be walked at all?

    One function rather than an `is_evm` test at each call site, because there
    are two and they must agree: the backfill decides whether to read, and the
    card's staleness check decides whether to ASK for a read. With only the
    first of them chain-aware, every open of an EVM dormant card would queue a
    background fill that had already decided to do nothing.
    """
    on = chains.get(entry_chain(mint))
    return not on.is_evm


async def backfill_positions(mint: str, chat_id, sol_price: float | None = None,
                             limit: int = POSITION_ROWS) -> int:
    """What each sleeper actually did with the token: cost, bag, realised.

    Stored in the price-independent form -- tokens still held, what they cost,
    what was taken out -- so the card can value the bag at today's price
    without going back to the chain. A stored dollar figure would be wrong
    within the hour; a stored token count stays right until they trade again.

    Read only for the rows that get shown, and only once every few hours.

    Solana only, and it returns 0 rather than trying elsewhere. `token_position`
    walks a token ACCOUNT's signature history through Helius, and an 0x wallet
    has no such account -- so on an EVM token this asked Solana about every row,
    got None for every row, and then stamped each failure as a completed read.
    See the posFailedAt note below for what the card did with that.
    `backfill_gaps` learned the same lesson one function up; the fix was applied
    there and missed here.
    """
    if not positions_readable(mint):
        return 0

    rows = [r for r in dormant_buyers(mint, chat_id)][:limit]
    now = int(time.time())
    # A failed read counts toward the TTL as well, so the don't-retry-on-every-
    # open behaviour survives it being recorded separately from a success.
    #
    # A sleeper whose alerted buy was delivered to another wallet (`sentTo`)
    # is never walked: the walk is the PAYER's token account, and the real
    # $FTR route left one open behind it -- read, that was a $3.9k bag at a
    # $643 entry cap on the owner's own sleeper row (the release review).
    # The card says where the tokens went instead (`render._dormant_position`).
    todo = [r for r in rows
            if not r.get("sentTo")
            and now - max(r.get("posAt") or 0,
                          r.get("posFailedAt") or 0) > POSITION_TTL]
    if not todo:
        return 0

    px = sol_price or sol_price_hint()
    done = 0
    # Four at a time. Serial made a twelve-row card take half a minute; all
    # twelve at once is twelve concurrent signature walks into the same rate
    # limit, which is how the whole batch comes back empty.
    for i in range(0, len(todo), 4):
        chunk = todo[i:i + 4]
        got = await asyncio.gather(
            *(token_position(r["wallet"], mint, px) for r in chunk),
            return_exceptions=True)
        async with _lock:
            alerted = (_db["tokens"].get(mint) or {}).get("alerted") or {}
            for r, p in zip(chunk, got):
                rec = alerted.get(r["wallet"])
                if not isinstance(rec, dict):
                    continue
                if not isinstance(p, dict):
                    # A failed read is not a position of zero.
                    #
                    # This used to set posAt -- the field whose whole meaning is
                    # "this position HAS been read". value_positions took a
                    # truthy posAt as permission to value the row, found
                    # heldTokens defaulted to 0, and the card printed
                    # "sold out - P&L +$0" about a wallet nobody had managed to
                    # read. On an EVM token that was every row at once: reported
                    # as 58 sleepers who had each exited at exactly breakeven.
                    #
                    # Its own key, so a wallet whose history will not parse is
                    # still not retried on every open -- which is the thing this
                    # branch exists for -- without the failure being mistaken
                    # for an answer.
                    rec["posFailedAt"] = now
                    continue
                rec.update({
                    "posAt": now,
                    "heldTokens": p.get("heldTokens") or 0,
                    "costUsd": round(p.get("openCostUsd") or 0, 2),
                    "boughtUsd": round(p.get("boughtUsd") or 0, 2),
                    "soldUsd": round(p.get("soldUsd") or 0, 2),
                    "realisedUsd": round(p.get("realisedUsd") or 0, 2),
                    "posBuys": p.get("buys") or 0,
                    "posSells": p.get("sells") or 0,
                    "posPartial": bool(p.get("partial"))})
                # An earlier failure, cleared. Left behind, it would keep a
                # row that reads fine now looking like it had never been read.
                rec.pop("posFailedAt", None)
                done += 1
        _save()
    return done


class Seat(NamedTuple):
    """One room's seat on one watch, as `expire_seats` dropped it."""
    mint: str
    chat_id: int
    chain: str | None
    until: int


def expire_seats() -> tuple[list[str], list[Seat]]:
    """Drop every seat whose time is up. Returns (the mints that went away
    entirely, every seat dropped).

    THE SEATS ARE THE NEW HALF. Only the mints came back, which is all the
    webhook resync needs -- and nothing else learned that a watch had
    ended: its `watch_targets` row stayed `active=1` for ever, and the
    Watches history said "active" about a watch that ran out days ago. The
    caller hands the seats to `watch_service.close_expired` IN A THREAD
    (a store write must never run on the loop). Pure registry work here:
    no store, no call. The chain is read before the entry can go."""
    now = time.time()
    gone, dropped, changed = [], [], False
    for mint, t in list(_db["tokens"].items()):
        seats = t.get("chats") or {}
        live = {c: v for c, v in seats.items()
                if (v.get("until") or 0) > now}
        if live == t.get("chats"):
            continue
        changed = True
        chain = entry_chain(mint, t)
        for c, v in seats.items():
            if c in live:
                continue
            try:
                dropped.append(Seat(mint, int(c), chain,
                                    int(v.get("until") or 0)))
            except (TypeError, ValueError):
                pass        # a malformed seat key: dropped, nothing to close
        t["chats"] = live
        if not live:
            del _db["tokens"][mint]
            gone.append(mint)
    if changed:
        _save()
    return gone, dropped


def expire() -> list[str]:
    """Drop every watch whose time is up. Returns the mints that went away
    entirely, so the caller knows whether the webhook needs resyncing.
    (`expire_seats` also returns the seats, for the durable record.)"""
    return expire_seats()[0]


def pools() -> list[str]:
    """Addresses to hand Helius for the watched tokens. These join the tracked
    wallets on the one webhook — it takes a flat address list and does not care
    what each one is.

    **The mint goes on the list too, and it is the important half.** A pool
    list is a guess about where a token will trade, and it is wrong in three
    ways at once: pools created after the watch started are not on it, pools
    the index did not return are not on it, and a fill that crosses no pool at
    all can never be on it. Reported 2026-09-12: a $14,000 buy was filled
    straight out of a market maker's own wallet through a Jupiter route, so it
    touched none of the token's eleven pools and the bot never heard about it.

    The mint has none of those problems, because SPL's checked transfer names
    it: measured over 56 real swaps on the pools this bot listens to, the mint
    was in the transaction's account list **56 times, always in the static keys
    rather than only behind a lookup table**. So it is a superset of the pools
    and costs one slot per token instead of one per pool.

    The pools stay. They cost little, they are already registered, and a
    measurement of fifty-six swaps is a good reason to add an address, not a
    good reason to remove the one that has been working.
    """
    out = []
    for mint, t in _db["tokens"].items():
        # Solana only. Helius takes a flat address list and does not check what
        # is on it, so a Base pool would be accepted, never match anything, and
        # quietly spend one of the webhook's address slots forever. A
        # chainless entry is Solana only when its mint is: an 0x mint in an
        # old registry row is an EVM token whatever the row forgot.
        if entry_chain(mint, t) != "solana":
            continue
        out.append(mint)
        # Older entries carry a single pool; both shapes are read.
        out += list(t.get("pools") or ([t["pool"]] if t.get("pool") else []))
    return sorted(set(out))


async def backfill_pools(client) -> int:
    """Give older watches the rest of their pools.

    A watch made before this listened on one pool. The others carried a fifth
    of the volume on the token that prompted it, so those buys simply never
    arrived. Runs once per entry and reports how many were widened, so the
    caller knows whether the webhook needs re-syncing.
    """
    from .market import market_for
    widened = 0
    for mint, t in list(_db["tokens"].items()):
        if entry_chain(mint, t) != "solana":
            continue
        if t.get("pools") or t.get("poolsChecked"):
            continue
        t["poolsChecked"] = int(time.time())   # once, even if it comes back empty
        try:
            m = await market_for(client, mint)
        except Exception as e:
            print("[pools]", mint[:8], type(e).__name__, e)
            continue
        found = [p for p in ((m or {}).get("pools") or []) if p]
        if found and set(found) != {t.get("pool")}:
            t["pools"] = found
            widened += 1
            print(f"[pools] {mint[:8]} now listening on {len(found)} pools")
    if widened:
        _save(force=True)
    return widened


def mints() -> set[str]:
    return set(_db["tokens"])


def entry(mint: str) -> dict | None:
    return _db["tokens"].get(mint)


def mcap_at_watch(mint: str, chat_id) -> float | None:
    """The market cap when THIS chat started watching.

    Falls back to the token-wide figure for watches placed before this was
    recorded per chat, which is the old behaviour rather than nothing.
    """
    entry = _db["tokens"].get(mint) or {}
    row = (entry.get("chats") or {}).get(str(chat_id)) or {}
    return row.get("mcapAt") or entry.get("mcapAtWatch")


def started_at(mint: str, chat_id) -> int | None:
    """The start of this room's watch, independent of other rooms."""
    token = _db["tokens"].get(mint) or {}
    return ((token.get("chats") or {}).get(str(chat_id)) or {}).get("at")


def buy_context(hit: dict, watch_start: int | None) -> dict:
    """Token entry and watch timing are independent of the wallet's age."""
    if hit.get("recipient") or hit.get("recipientMixed"):
        return {"kind": "sent"}
    position = hit.get("position") or {}
    history = position.get("buyHistory") or []
    sig = hit.get("sig")
    index = next((i for i, row in enumerate(history)
                  if sig and row.get("sig") == sig), None)
    trade_ts = hit.get("tradeTs") if hit.get("kind") == "dca" else hit.get("ts")
    if index is None:
        earlier = [row for row in history
                   if trade_ts and 0 < row.get("ts", 0) < trade_ts]
        through = earlier
    else:
        earlier = history[:index]
        through = history[:index + 1]
    if earlier:
        before = history[index].get("heldBefore") if index is not None else None
        if before and not position.get("partial"):
            kind = "add"
        elif before == 0 and not position.get("partial"):
            kind = "reentry"
        else:
            kind = "repeat"
    elif index == 0 and not position.get("partial"):
        kind = "first"
    elif hit.get("priorWatchBuyTs") and trade_ts and hit["priorWatchBuyTs"] < trade_ts:
        kind = "repeat"
    elif hit.get("priorTxs") == 0 and not position.get("partial"):
        kind = "no_prior_activity"
    else:
        kind = "unknown"

    result = {"kind": kind}
    if watch_start:
        known_first = hit.get("priorWatchBuyTs") or 0
        result["before_watch"] = (0 < known_first < watch_start or any(
            0 < row.get("ts", 0) < watch_start for row in earlier))
        result["watched_buys"] = sum(
            row.get("ts", 0) >= watch_start for row in through)
        if result["watched_buys"] == 0 and trade_ts and trade_ts >= watch_start:
            result["watched_buys"] = 1
        if watch_start <= known_first < (trade_ts or 0):
            result["watched_buys"] = max(2, result["watched_buys"])
    return result


def chats_for(mint: str) -> list[int]:
    now = time.time()
    return [int(c) for c, v in (_db["tokens"].get(mint, {}).get("chats") or {}).items()
            if (v.get("until") or 0) > now]


def _span_words(seconds: float) -> str:
    """A dormancy gap in the units a person would use.

    There is no upper bound on how long a wallet may have been asleep -- two
    years is as valid a gap as eight days, and more interesting -- but "silent
    for 730 days" makes the reader do the division.
    """
    # Below a day it has to say minutes and hours. The waking span uses this
    # too, and "woke up 0 days before the buy" was the result of rounding a
    # minute into days -- which read as nonsense on the one line that explains
    # why a two-month-dormant wallet had a transaction in it moments earlier.
    if seconds < 90:
        return "moments"
    if seconds < 3600:
        return f"{round(seconds / 60)} minutes"
    if seconds < 86400:
        hours = seconds / 3600
        return "an hour" if hours < 1.5 else f"{round(hours)} hours"
    days = seconds / 86400
    if days < 2:
        return "a day"
    if days >= 365:
        years = days / 365
        return "about a year" if years < 1.5 else f"{years:.0f} years"
    if days >= 60:
        return f"{round(days / 30)} months"
    return f"{round(days)} days"


# The two program owners that settle what a pasted address actually is.
TOKEN_PROGRAMS = {"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                  "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"}
SYSTEM_PROGRAM = "11111111111111111111111111111111"


async def identify(address: str) -> str:
    """"mint", "wallet", or "unknown", from one RPC call.

    A mint and a wallet are both 44 base58 characters and nothing about the text
    separates them. The chain does: a mint is owned by the token program and
    parses as one, a wallet is owned by the system program. Offering to watch a
    token when somebody pasted a wallet to say "this is so-and-so" is the kind of
    wrong guess that teaches people to ignore the prompt.
    """
    try:
        async with Helius(os.getenv("HELIUS_API_KEY", "")) as h:
            v = await h.get_account_info(address) or {}
    except Exception:
        return "unknown"
    if not v:
        return "unknown"
    owner = v.get("owner")
    data = v.get("data")
    parsed = (data.get("parsed") or {}) if isinstance(data, dict) else {}
    if owner in TOKEN_PROGRAMS:
        return "mint" if parsed.get("type") == "mint" else "unknown"
    return "wallet" if owner == SYSTEM_PROGRAM else "unknown"


async def token_history(owner: str, mint: str, before_ts: int,
                        slot: int | None = None) -> int | None:
    """How many transactions this wallet had with this token before this one.

    Two calls: find the account holding that balance, then read its signatures.
    That account is created by the first buy and touched by every trade after,
    so its history is exactly this wallet's history with this token.

    None means the question could not be answered, which is not the same as zero
    and must never be reported as a first buy.
    """
    # Tried twice. A None here is not a small loss: it costs the top-up
    # detection AND the market-maker check, so a single failed lookup turns a
    # desk quoting both sides into a whale making a first buy -- which is the
    # most wrong this bot can be about a wallet.
    #
    # Read at `confirmed`, no older than the buy's own slot when it is known
    # (the 2026-10-21 watchlist audit). `getTokenAccountsByOwner` with no
    # commitment reads at `finalized`, ~13s behind -- and a genuine FIRST buy
    # creates this very account in the transaction being judged, so a quick
    # judge found no account and declined to alert on exactly the buy a
    # watch is for (`enrich.holdings` fixed the same lag the same way). A
    # missing account is asked once more after a moment before it counts.
    #
    # LIMITATION (the 2026-10-21 review), made more frequent by reading at
    # `confirmed`: the count is ONE ACCOUNT's history. An associated token
    # account closed after a full exit and re-opened sits at the same
    # address, so its signatures (indexed by address) still show the
    # earlier trades. A bot trading through a fresh, non-associated account
    # per entry has no such history: a re-buy reads 0 here and the card says
    # "first buy". Telling those apart needs the wallet's own signatures
    # searched for an earlier account of this mint -- a paged history read
    # on the alert path -- and is not done.
    sigs = None
    missing = 0
    for attempt in range(3):
        try:
            async with Helius(os.getenv("HELIUS_API_KEY", "")) as h:
                acct = await h.token_account(owner, mint,
                                             commitment="confirmed",
                                             min_slot=slot)
                if not acct:
                    missing += 1
                    if missing > 1:
                        return None
                    sigs = None
                else:
                    sigs = await h.get_signatures(acct, limit=100,
                                                  commitment="confirmed",
                                                  min_slot=slot)
            if isinstance(sigs, list):
                break
        except Exception:
            sigs = None
        if attempt < 2:
            await asyncio.sleep(2.0 if missing and not isinstance(sigs, list)
                                else 1.5 * (attempt + 1))
    if not isinstance(sigs, list):
        return None
    return sum(1 for s in sigs
               if (s or {}).get("blockTime") and s["blockTime"] < before_ts)


async def _token_snapshot(client, mint: str) -> dict:
    """What the token itself looks like, for the alert that names it.

    The market lookup already happens for the cap; everything else in the same
    response was being thrown away. A buy reads completely differently against
    a token with $40k of liquidity than one with two million, and that context
    was a field access away the whole time.
    """
    try:
        # market_for, not get_market: this is the card's own numbers, and going
        # to DexScreener alone means a rate limit blanks the market cap,
        # liquidity and price on an alert that has already been earned. The
        # fallbacks exist; this call was not using them.
        m = await market_for(client, mint) or {}
    except Exception:
        return {}
    return _snap_of(m)


def _snap_of(m: dict | None) -> dict:
    """One index row as the card's market: every figure from that ONE row.

    Where it came from travels with it (`source`, `pairAddress`,
    `quoteSide`, `capIsFdv`): the $Dacity misread (owner, 2026-10-21) could
    not be traced from the stored alert because the snapshot dropped which
    index and which pair answered."""
    m = m or {}
    if not m:
        return {}
    cap = m.get("marketCap") or m.get("fdv")
    return {"mcap": cap,
            "price": m.get("priceUsd"),
            "liquidity": (m.get("liquidityUsd")),
            "volume24h": m.get("volume24h"),
            "change24h": m.get("change24h"),
            "pairCreatedAt": m.get("pairCreatedAt"),
            "source": m.get("source"),
            "pairAddress": m.get("pairAddress"),
            "quoteSide": m.get("quoteSide") or None,
            # FDV standing in for a cap the row did not report -- said, so a
            # baseline is never compared with a real cap as one measure.
            "capIsFdv": (True if cap and (m.get("capIsFdv")
                                          or not m.get("marketCap"))
                         else None)}


async def _market_reading(client, mint: str, buy_usd=None) -> dict:
    """The market a buy's card and its stored baseline are read from: ONE
    index row whose cap can be this token's cap at this buy.

    $Dacity (owner, 2026-10-21: "ADD $5.0k ... at $3.5k MC", then "▲ 3,919x
    since the alert"; and "BUY $1.6k · MC $2.8k · ▼ 100% since you
    watched · Liq $706k"). Dacity is the QUOTE of most of its pairs --
    pump.fun children launched against it -- and the old `_mcap` fallback
    took a Jupiter search's FIRST row with no id check: a child's $3k cap
    beside Dacity's own liquidity. That fallback is gone (`market_for`
    already asks Jupiter, with the id check), and every reading is held to
    `cardkit.cap_fits` (the one rule): a cap that cannot hold its own buy
    sends this to the OTHER indexes for the first plausible row; none
    plausible drops the WHOLE reading -- price, cap and liquidity come from
    one row, so a misread row lends none of them -- and returns only
    `misread` (the rejected source, pair and cap) for the hit's
    `marketMisread`. A missing cap (a quote-side row) also asks the other
    indexes, the old fallback's job, but a row without a cap is never
    called a misread."""
    snap = await _token_snapshot(client, mint)
    cap = snap.get("mcap")
    if cap and cap_fits(cap, buy_usd):
        return snap
    rejected = ({"source": snap.get("source") or "market index",
                 "cap": cap, "pairAddress": snap.get("pairAddress"),
                 "quoteSide": snap.get("quoteSide"),
                 "buyUsd": buy_usd or None}
                if cap else None)
    # By INDEX: a row CoinGecko onchain answered (`gecko.FALLBACK_SOURCE`)
    # is GeckoTerminal's, and asking gecko_market again re-reads that row.
    asked = {_gecko.index_of(snap.get("source"))} if snap.get("source") \
        else set()
    for name, ask in (("jupiter", jupiter_market),
                      ("geckoterminal", gecko_market)):
        if name in asked or (name == "jupiter"
                             and chains.family(mint) == "evm"):
            continue
        try:
            alt = _snap_of(await ask(client, mint))
        except Exception:                                    # noqa: BLE001
            alt = {}
        if alt.get("mcap") and cap_fits(alt["mcap"], buy_usd):
            if rejected:
                alt["replaced"] = rejected
            return alt
    if rejected:
        print(f"[watch] market misread on {mint[:10]}: {rejected['source']} "
              f"cap {cap} for a {buy_usd} USD buy -- reading dropped")
        return {"misread": rejected}
    return snap


async def token_position(owner: str, mint: str, sol_price: float | None,
                         spot_usd: float | None = None,
                         slot: int | None = None, *,
                         read_wallet: bool = False) -> dict | None:
    """This wallet's whole history with this token, and where it stands.

    Read the token account's own transactions. For the fresh-wallet route,
    include the owner's signatures to cover buys through a separate token
    account. That lookup is limited to 100 wallet transactions.

    Cost basis is a moving average, the same choice the scanner makes: a
    memecoin position is not a tax return, and the question is whether a sale
    was above or below what the position had cost by that point.

    SOL is valued at today's price throughout. Over the hours or days one of
    these positions lives that is close, and it is stated as approximate rather
    than dressed up -- pricing every leg at its own moment would cost a call per
    transaction.

    No SOL price, no position (the 2026-10-21 watchlist audit): `-native *
    sol_price` at an unread price is a $0 cost basis, a claim nobody
    measured. Unknown is None here, the shape every caller already handles.
    """
    if not sol_price:
        return None
    # Every signature, not the first page.
    #
    # A hundred was the first page and it made the totals mean "recently",
    # which is not the question. The account is walked back to its first
    # transaction -- getSignaturesForAddress pages backwards with `before` --
    # and only a wallet past the ceiling below is reported as partial.
    try:
        async with Helius(os.getenv("HELIUS_API_KEY", "")) as h:
            # `confirmed`, like `token_history`: at the default `finalized`
            # the buy that just landed is not in the account's history yet.
            acct = await h.token_account(owner, mint, commitment="confirmed",
                                         min_slot=slot)
            if not acct:
                return None
            sigs: list[dict] = []
            before = None
            while len(sigs) < MAX_POSITION_TXS:
                page = await h.get_signatures(acct, limit=1000, before=before,
                                              commitment="confirmed")
                if not isinstance(page, list):
                    return None
                if not page:
                    break
                sigs += page
                if len(page) < 1000:
                    break
                before = page[-1]["signature"]
            if not sigs:
                return None
            capped = len(sigs) >= MAX_POSITION_TXS
            sigs = sigs[:MAX_POSITION_TXS]
            account_txs = len(sigs)
            if read_wallet:
                page = await h.get_signatures(owner, limit=100,
                                              commitment="confirmed",
                                              min_slot=slot)
                capped = capped or not isinstance(page, list) or len(page) == 100
                if isinstance(page, list):
                    seen = {row.get("signature") for row in sigs}
                    sigs.extend(row for row in page if row.get("signature") not in seen)
                    sigs.sort(key=lambda row: row.get("slot") or 0, reverse=True)
            txs = await h.parse_transactions([x["signature"] for x in sigs
                                              if x.get("signature")])
    except Exception:
        return None
    if not txs:
        return None

    import flows

    held = cost = 0.0            # tokens held, and what they cost in USD
    bought_usd = sold_usd = realised = 0.0
    buys = sells = 0

    first_ts = last_buy_ts = last_sell_ts = None
    first_price = None
    legs: list[dict] = []
    buy_history: list[dict] = []
    parsed = {tx.get("signature") for tx in txs if tx.get("signature")}
    capped = capped or any(row.get("signature") not in parsed for row in sigs)
    order = {row.get("signature"): i for i, row in enumerate(sigs)}
    for tx in sorted(txs, key=lambda t: (
            t.get("timestamp") or 0, -order.get(t.get("signature"), 0))):
        if tx.get("transactionError"):
            continue
        leg = next((item for item in flows.read(tx, {owner})["legs"]
                    if item["mint"] == mint and not item.get("recipient")), None)
        if leg is None:
            if any(t.get("mint") == mint and owner in
                   (t.get("toUserAccount"), t.get("fromUserAccount"))
                   for t in tx.get("tokenTransfers") or []):
                capped = True  # Transfers make the trade-only bag incomplete.
            continue
        when = tx.get("timestamp") or 0
        value, _ = flows.value_leg(leg, sol_price)
        if value is None:
            capped = True
        if leg["side"] == "buy":
            spent = value or 0
            got = leg["qty"]
            buy_history.append({"sig": tx.get("signature"), "ts": when,
                                "heldBefore": held})
            bought_usd += spent
            held += got
            cost += spent
            buys += 1
            # The timing and the first price, kept as the walk goes past them.
            # Both were being thrown away, and both are what turn "6 buys" into
            # "averaging down over three days" -- a count alone cannot say
            # whether a wallet is accumulating or just busy.
            if first_ts is None and when:
                first_ts = when
                if got:
                    first_price = spent / got
            last_buy_ts = when or last_buy_ts
            legs.append({"side": "buy", "usd": round(spent, 2), "ts": when})
        elif leg["side"] == "sell":
            proceeds = value or 0
            out = leg["qty"]
            sold = min(out, held) or out
            basis = (cost / held * sold) if held > 0 else 0.0
            realised += proceeds - basis
            sold_usd += proceeds
            held = max(0.0, held - sold)
            cost = max(0.0, cost - basis)
            sells += 1
            last_sell_ts = when or last_sell_ts
            legs.append({"side": "sell", "usd": round(proceeds, 2), "ts": when})

    if not buys and not sells:
        return None

    open_value = held * spot_usd if spot_usd else None
    unrealised = (open_value - cost) if open_value is not None else None
    net = realised + (unrealised or 0.0)
    return {"buys": buys, "sells": sells, "boughtUsd": bought_usd,
            "soldUsd": sold_usd, "realisedUsd": realised, "heldTokens": held,
            "openUsd": open_value, "openCostUsd": cost,
            "unrealisedUsd": unrealised, "netUsd": net,
            "txs": account_txs, "partial": capped,
            # Timing and the entry price, so a top-up can be told from an
            # accumulation. `partial` still governs all of it: a walk that hit
            # the ceiling has not seen the first buy, so firstTs is the oldest
            # SEEN rather than the oldest, and nothing may print it as an age.
            "firstTs": first_ts, "lastBuyTs": last_buy_ts,
            "lastSellTs": last_sell_ts, "firstPriceUsd": first_price,
            "avgEntryUsd": (cost / held) if held > 0 else None,
            # Every leg, oldest first. The sum says a wallet is averaging in;
            # the legs say how -- five even clips a minute apart is a program,
            # one large entry and four small adds is somebody working an order.
            "legs": legs[-12:], "buyHistory": buy_history}


async def _resolve_pool(client, mint: str) -> tuple[dict | None, str]:
    """Find the token's pool, and say which kind of failure it was if there is
    one.

    Asks BOTH indexes, which is the whole point. This used to call DexScreener
    alone through get_market, and when DexScreener rate-limited the address --
    164 refusals out of 226 calls in one hour, measured -- every /watch in
    every chat failed with "the price index did not answer", while Jupiter sat
    there answering the same question. A watch is not a price: any index that
    knows the pool is enough to place one.

    Three attempts, because a single refusal is usually transient, and on the
    last failure one raw request to tell "no pool" from "no answer".
    """
    for attempt in range(3):
        market = await market_for(client, mint)
        if (market or {}).get("pairAddress"):
            return market, "ok"
        if attempt < 2:
            await asyncio.sleep(1.5 * (attempt + 1))

    try:
        r = await client.get(
            "https://api.dexscreener.com/latest/dex/tokens/" + mint, timeout=10)
        if r.status_code != 200:
            return None, "unreachable"
        return None, "nopool" if not ((r.json() or {}).get("pairs") or []) else "unreachable"
    except Exception:
        return None, "unreachable"

async def add(client, mint: str, chat_id, user_id,
              seconds: int = DEFAULT_SECONDS) -> tuple[bool, str, dict | None]:
    """Returns (added, why, token). Resolving the pool is the one step that can
    fail for a reason worth explaining: a token with no pool cannot be watched,
    because there is nothing for the webhook to listen to."""
    async with _lock:
        entry = _db["tokens"].get(mint)
        if entry and is_watching(mint, chat_id):
            # Extending rather than refusing: asking again is how someone says
            # "keep going", and making them unwatch first to do it is a chore.
            # Only the clock moves. The cap this room started from is the one
            # its alerts are measured against, and extending a watch is not a
            # new decision at a new price.
            #
            # And it never SHORTENS (the 2026-10-21 watchlist audit): the
            # dashboard's Watch button sends 24h by default, so "extending"
            # a 3-day watch made it end in 24h -- while the engine row kept
            # GREATEST and Telegram's +time buttons add to the time left.
            seat = entry["chats"][str(chat_id)]
            seat["until"] = max(int(seat.get("until") or 0),
                                int(time.time()) + seconds)
            _save()
            return False, "extended", entry

        if len(watching(chat_id)) >= MAX_PER_CHAT and not is_watching(mint, chat_id):
            return False, "full", None

        # Defined before the branch, because the branch below is skipped
        # whenever the token is already being watched by somebody else -- and
        # the per-chat mark reads it either way. Leaving it to the branch meant
        # a second chat joining an existing watch raised UnboundLocalError,
        # which start_watch caught and reported as "the price index did not
        # answer": a programming error wearing an outage's clothes, for hours.
        market = None
        if not entry:
            market, why = await _resolve_pool(client, mint)
            pool = (market or {}).get("pairAddress")
            if not pool:
                return False, why, None
            # The ticker is the only thing wanted here, and the pool lookup
            # that just ran already returned it. Reading the mint account for
            # it cost three more calls -- one of them DAS, at ten times the
            # credits -- to learn something already in hand.
            meta = {"symbol": (market or {}).get("symbol")}
            # Which chain, from the index that just answered about this token,
            # rather than from the address. An 0x address is valid on Ethereum
            # and on Base at once and says nothing about which one it trades
            # on, so this used to resolve every EVM token to Base -- correct
            # while Base was the only EVM chain and a silent mis-file the
            # moment it was not. The market row carries chainId already, so the
            # right answer costs nothing. It falls back to the address only
            # when the row named no chain at all.
            named = (market or {}).get("chainId")
            resolved = chains.from_index(named)
            if named and not resolved:
                # The index knows this token and says it trades somewhere this
                # bot does not read. Refused by name rather than filed under
                # the default: falling back would have registered a BNB token
                # as a Base watch, whose poller would then read Base's chain
                # for a pool that is not on it and report, forever and
                # truthfully, that nobody is buying.
                return False, (f"that token trades on {named}, which this bot "
                               "does not read — Solana, Ethereum and Base only"), None
            # `chains.chain_for`, the one decision every writer shares: the
            # index's reading first. With none, an 0x address falls to the
            # labelled Base default -- never to Solana, and never ahead of a
            # reading (`evm.chain_of` returned Base for ANY 0x address, so an
            # Ethereum token whose row named no chain became a Base watch).
            chain = chains.chain_for(mint, resolved.key if resolved else None,
                                     known_chain(mint))
            if not meta["symbol"] and chain == "solana":
                try:
                    async with Helius(os.getenv("HELIUS_API_KEY", "")) as h:
                        meta = await SolanaAdapter(h).get_token(mint) or {}
                except Exception:
                    pass  # a watch without a ticker still works, it just reads worse
            entry = {
                "chain": chain,
                # What the pool is priced in, and to how many places. Needed to
                # turn a Base swap log into dollars, and free here because the
                # pool lookup already returned it.
                "quote": (market or {}).get("quoteAddress"),
                "quoteDecimals": evm.quote_decimals(
                    (market or {}).get("quoteAddress") or ""),
                # Filled from the token contract on the first sweep. Left
                # unset rather than defaulted, so a missing value is visibly
                # missing instead of being eighteen and wrong.
                "decimals": None,
                "pool": pool,
                "pools": (market or {}).get("pools") or [pool],
                "symbol": meta.get("symbol") or mint[:4],
                "name": meta.get("name") or "",
                "mcapAtWatch": (market or {}).get("marketCap"),
                "chats": {},
                "alerted": {},
                "lookups": [],
                "added": int(time.time()),
            }
            _db["tokens"][mint] = entry

        if entry and market is None:
            # Joining a watch somebody else placed: this room's mark is the cap
            # now, not the cap they started from. Cached, so usually free, and
            # never allowed to stop the watch being placed.
            try:
                market = await market_for(client, mint)
            except Exception as e:
                print("[watch mark]", mint[:8], type(e).__name__, e)

        # The cap this chat started from, kept per chat rather than per token.
        # It was stored once on the token, by whoever watched it first, so a
        # room that started watching at $3M was told the move since somebody
        # else's $712k -- a number about a different room's decision.
        started_at = ((market or {}).get("marketCap")
                      or (market or {}).get("fdv")
                      or entry.get("mcapAtWatch"))
        entry["chats"][str(chat_id)] = {"by": user_id, "at": int(time.time()),
                                        "until": int(time.time()) + seconds,
                                        "mcapAt": started_at}
        _save()
        return True, "ok", entry


async def remove(mint: str, chat_id) -> bool:
    async with _lock:
        entry = _db["tokens"].get(mint)
        if not entry or str(chat_id) not in (entry.get("chats") or {}):
            return False
        del entry["chats"][str(chat_id)]
        # The last chat to leave takes the token with it, which drops the pool
        # from the webhook. Keeping a pool nobody listens to would spend the
        # webhook's address budget on nothing.
        if not entry["chats"]:
            del _db["tokens"][mint]
        _save()
        return True


async def remove_all(chat_id) -> list[str]:
    """Stop every watch in one chat. Returns the symbols that were stopped.

    One pass and one write rather than a loop over remove(): eight watches was
    eight file writes and eight chances to be interrupted half-done, which
    would leave the room with a list it had asked to be rid of.
    """
    async with _lock:
        stopped = []
        for mint, entry in list(_db["tokens"].items()):
            if str(chat_id) not in (entry.get("chats") or {}):
                continue
            stopped.append(entry.get("symbol") or mint[:4])
            del entry["chats"][str(chat_id)]
            # The last chat to leave takes the token with it, so the pool stops
            # costing the webhook its address budget.
            if not entry["chats"]:
                del _db["tokens"][mint]
        if stopped:
            _save()
        return stopped


# Of the hourly budget, this many are reserved for buys worth reserving it for.
#
# Reported live 2026-09-09: a wallet dormant for a month put $2.26k into PURR
# and no alert arrived. PURR was watched, the buy was nine times the size
# floor, and the wallet was exactly the kind this bot exists to find -- but
# PURR is busy, forty first-time buyers had already been enriched that hour,
# and the budget is first-come-first-served. The forty-first buyer is dropped
# whether it put in $260 or $26,000.
#
# So the budget is split rather than raised: small buys may consume only the
# unreserved part, and the reserve stays available for the ones that are worth
# a Helius call. This spends no more credits per hour than before -- it spends
# them on better buys.
BIG_BUY_USD = float(os.getenv("WATCH_BIG_BUY_USD", "1000"))
RESERVED_LOOKUPS = int(os.getenv("WATCH_RESERVED_LOOKUPS", "15"))

# How stale a "looked at, nothing to say" verdict may get before a BIG buy from
# the same wallet is allowed to ask again.
REJUDGE_AFTER = float(os.getenv("WATCH_REJUDGE_AFTER", str(6 * 3600)))


def _relook(rec: dict, usd: float, sized: bool,
            ts: float | None = None) -> bool:
    """Should a wallet that was passed over once be judged again?

    The record it leaves behind says "looked at, nothing to say", and that memo
    is permanent and free -- which is right for a wallet that really is
    ordinary and wrong in two ways that both end in silence.

    **A failed read is not a finding.** If the portfolio would not price when
    the wallet was first seen, "not a whale" was never established; it was
    unavailable. Rate limits are exactly why that happens, and the wallet then
    goes quiet on that token for as long as the watch lives.

    **And the labels describe the wallet, not the buy.** Worth and dormancy are
    both statements about a moment. A wallet holding $80k this morning holds
    $3m tonight, and the memo would still be answering this morning's question.
    Re-asking is rationed rather than free: only for a buy big enough to have
    the reserved budget behind it, and only once the verdict has gone stale.

    **And a wallet that slept since is a new question** (the 2026-10-21
    watchlist audit). The memo is per token and lives as long as the watch:
    a wallet passed over on Monday that went silent for a week and woke up
    into the same token was dismissed for free, although "dormant" is the
    one thing a watch is for. A buy at least the dormant gap
    (`dormantShortDays`) after the verdict is judged again -- still through
    the size floor and the hourly budget, so it is rationed like any other
    first buy.
    """
    if rec.get("passUnpriced"):
        return True
    passed = rec.get("passAt") or rec.get("at") or 0
    if passed and ts and (float(ts) - passed) >= (
            DEFAULTS["dormantShortDays"] * 86400):
        return True
    if not (sized and usd >= BIG_BUY_USD):
        return False
    return bool(passed) and (time.time() - passed) >= REJUDGE_AFTER

# What the budget turned away, so it stops being invisible. A skip used to be a
# bare `return None` with no log line and nothing on /health, which is
# indistinguishable from "no dormant wallet bought" -- and that is precisely
# how this was reported: a real ape, no notification, and no way to tell why.
#
# Keyed by MINT. It read `entry.get("mint")`, which `add()` never stores, so
# in practice every skip was filed under the ticker (the 2026-10-21 audit):
# two tokens sharing a symbol shared a count. The caller passes the mint now.
SKIPPED: dict[str, int] = {}


# ------------------------------------------------------------- the funnel --
#
# Owner, 2026-10-21: "it feels like the watchlist is rigged and not working
# properly with alerts". Every exit between a Helius delivery and a card was
# a bare `return` / `continue`: the quiet flag, the two size floors, the memo,
# a buy received without paying, a judgement with no label, a label the
# evidence check took away, a token no room watches any more, a card Telegram
# refused. From the outside each is the same silence as "nobody bought".
#
# IN MEMORY ONLY, and that is a rule, not a shortcut: production went down on
# 2026-10-21 from synchronous store work on the event loop, and these are
# counted on the alert path. Reset on every deploy, so every block carries
# the boot time it counts from and a trailing-hour figure beside the
# since-boot total -- a number with no "since" reads as a lifetime.
FUNNEL_BOOT = int(time.time())

#: Every stage a watched buy can stop at (or reach), in the order it meets
#: them, with the words /health and the dashboard print. A stage not listed
#: here is still counted -- the words are for the reader, not a gate.
FUNNEL_STAGES: dict[str, str] = {
    "not_trade_type": "delivered as a type that is never a buy (not SWAP / UNKNOWN)",
    "received_without_paying": "received the token without paying for it "
                               "(a transfer, the pool, or a buy paid by another wallet)",
    "no_live_room": "no room is watching the token any more",
    "flagged_quiet": "wallet flagged quiet (bot / market maker)",
    "sol_price_unread": "SOL price could not be read: the buy went on unsized, not as $0",
    "unpriced_let_through": "neither side of the buy could be priced: went on unsized",
    "memo_dismissed": "wallet already looked at on this token and judged unremarkable",
    "under_dca_floor": "top-up under the top-up floor",
    "under_floor": "first buy under the first-buy floor",
    "held_behind_claim": "held while an earlier buy from the same wallet was "
                         "judged: a top-up if that judgement labels it",
    "claim_in_flight": "an earlier buy from the same wallet was being judged "
                       "(EVM): not judged again",
    "claim_expired": "a judgement that never finished (restart, cancel, hang) "
                     "released after the claim limit",
    "held_buys_dropped": "buys held behind a claim that never finished: "
                         "dropped, never sent without a label",
    "budget_skipped": "the token's hourly lookup budget was spent",
    "judge_error": "judging raised: claim released, no card",
    "judge_cancelled": "judging was cancelled part-way: claim released, no card",
    "claim_lost": "judging outlived its claim (released or re-claimed): no card",
    "history_unread": "its history with this token could not be read: no card",
    "judged_no_label": "looked up and earned no label",
    "machinery": "wallet sends too many transactions to be a person (EVM)",
    "evidence_removed_label": "every label removed by the evidence check",
    "alert": "judged worth a card",
    "render_error": "the card raised while being written for a room: not sent",
    "send_error": "sending raised (network, timeout): not known to be delivered",
    "refused_send": "Telegram answered ok:false to the card",
    "delivered": "card delivered to a room",
}

_FUNNEL: dict[str, dict[str, int]] = {}       # stage -> {mint: n}, since boot
_FUNNEL_MIN: dict[str, dict[int, int]] = {}   # stage -> {minute: n}, last hour
_FUNNEL_LAST: dict[str, int] = {}             # stage -> when it last happened
_DELIVERIES: dict[str, dict[str, int]] = {}   # feed -> {TYPE: n}, since boot
_DELIVERIES_MIN: dict[str, dict[int, int]] = {}  # feed -> {minute: n}
#: Distinct mints kept per stage before the rest are summed as "other": a
#: token that is never watched again must not grow the dict for weeks.
FUNNEL_MINTS = 200


def _bump(minutes: dict[int, int], now: float, n: int) -> None:
    """Add to the minute bucket, keeping only the trailing hour's."""
    m = int(now // 60)
    minutes[m] = minutes.get(m, 0) + n
    if len(minutes) > 61:
        for k in [k for k in minutes if k <= m - 60]:
            del minutes[k]


def _last_hour(minutes: dict[int, int], now: float) -> int:
    m = int(now // 60)
    # A copy first (one C-level call): /health runs this on a worker thread
    # while the loop adds and deletes buckets, and a dict that changes size
    # mid-iteration raises -- which replaced the whole lookups block.
    return sum(v for k, v in dict(minutes).items() if k > m - 60)


def funnel(stage: str, mint: str | None = None, n: int = 1) -> None:
    """Count one watched buy at one stage, in memory. Never raises: it runs
    on the alert path, where a bookkeeping error must cost nothing."""
    try:
        now = time.time()
        by = _FUNNEL.setdefault(stage, {})
        key = mint or "?"
        if key not in by and len(by) >= FUNNEL_MINTS:
            key = "other"
        by[key] = by.get(key, 0) + n
        _bump(_FUNNEL_MIN.setdefault(stage, {}), now, n)
        _FUNNEL_LAST[stage] = int(now)
    except Exception:                                        # noqa: BLE001
        pass


def note_delivery(feed: str | None, tx_type: str | None) -> None:
    """One transaction Helius delivered, by webhook and by Helius' type.
    In memory, and called from the webhook route: no store, no await."""
    try:
        now = time.time()
        f = feed or "main"
        t = str(tx_type or "").upper() or "(none)"
        by = _DELIVERIES.setdefault(f, {})
        if t not in by and len(by) >= 60:
            t = "other"
        by[t] = by.get(t, 0) + 1
        _bump(_DELIVERIES_MIN.setdefault(f, {}), now, 1)
    except Exception:                                        # noqa: BLE001
        pass


def funnel_health(now: float | None = None) -> dict:
    """The funnel for /health: per stage the since-boot total, the trailing
    hour, when it last happened and the tokens it happened to most (by
    mint); deliveries per feed and per type. Counts only what happened in
    THIS process -- `since` says from when."""
    now = now or time.time()
    stages = {}
    # Every live dict copied before it is iterated: this runs on /health's
    # worker thread (`asyncio.to_thread(_health_doc)`) while the event loop
    # adds mints and minute buckets -- the trap `personal._lists` documents.
    for stage, by in list(_FUNNEL.items()):
        by = dict(by)
        stages[stage] = {
            "since_boot": sum(by.values()),
            "last_hour": _last_hour(_FUNNEL_MIN.get(stage) or {}, now),
            "last_at": _FUNNEL_LAST.get(stage),
            "by_token": dict(sorted(by.items(), key=lambda kv: -kv[1])[:5]),
            "means": FUNNEL_STAGES.get(stage)}
    deliveries = {}
    for f, by in list(_DELIVERIES.items()):
        by = dict(by)
        deliveries[f] = {
            "since_boot": sum(by.values()),
            "last_hour": _last_hour(_DELIVERIES_MIN.get(f) or {}, now),
            "by_type": dict(sorted(by.items(), key=lambda kv: -kv[1]))}
    return {"since": FUNNEL_BOOT, "window_s": 3600,
            "min_buy_usd": MIN_BUY_USD, "min_dca_usd": MIN_DCA_USD,
            "claim_ttl_s": CLAIM_TTL,
            "claims_released_at_boot": dict(BOOT_CLAIMS),
            "deliveries": deliveries, "stages": stages}


def _may_look_up(entry: dict, usd: float = 0.0, mint: str | None = None) -> bool:
    """Is this token's hourly enrichment budget available for a buy this size?

    `usd` defaults to 0 so the EVM caller, which has its own size floor before
    this point, keeps its previous behaviour until it passes one.
    """
    now = time.time()
    entry["lookups"] = [t for t in (entry.get("lookups") or []) if now - t < 3600]
    used = len(entry["lookups"])
    # A big buy may use the whole budget; a small one may not touch the reserve.
    ceiling = (HOURLY_LOOKUPS if usd >= BIG_BUY_USD
               else max(0, HOURLY_LOOKUPS - RESERVED_LOOKUPS))
    if used >= ceiling:
        mint = mint or entry.get("mint") or entry.get("symbol") or "?"
        SKIPPED[mint] = SKIPPED.get(mint, 0) + 1
        funnel("budget_skipped", mint)
        # Logged once per token per budget window rather than per buy: a busy
        # token would otherwise print this hundreds of times an hour, which is
        # the log noise SS30 asks to avoid.
        if SKIPPED[mint] == 1 or SKIPPED[mint] % 25 == 0:
            print(f"[watch] {entry.get('symbol') or mint} enrichment budget "
                  f"spent ({used}/{HOURLY_LOOKUPS} this hour); skipped a "
                  f"${usd:,.0f} buy — {SKIPPED[mint]} skipped so far")
        return False
    entry["lookups"].append(now)
    return True


# Receivers of a watched token that `buys()` dropped because they paid
# nothing (owner, 2026-10-21: "it feels like the watchlist is rigged"; the
# $FTR buy was paid by one wallet and delivered to another, and the
# delivery was dropped here without a trace). Split by what the receiver
# is: `wallets` (on the ed25519 curve -- a transfer, or a delivered buy the
# destination rule could not credit) and `program_accounts` (a pool taking
# the token in on a sell, the ordinary case). Per token for wallets only,
# capped so a busy process cannot grow it without bound. IN MEMORY, reset
# on deploy: this is counted on the webhook loop, which must not touch the
# store (the 2026-10-21 outage).
RECEIVED_WITHOUT_PAYING: dict = {"wallets": 0, "program_accounts": 0,
                                 "unreadable": 0, "by_token": {}}
_UNPAID_TOKENS_MAX = 200


def _count_unpaid(mint: str, wallet: str) -> None:
    try:
        from flows import _on_curve
        kind = _on_curve(wallet)
    except Exception:                                        # noqa: BLE001
        kind = None
    c = RECEIVED_WITHOUT_PAYING
    if kind is True:
        c["wallets"] += 1
        by = c["by_token"]
        if mint in by or len(by) < _UNPAID_TOKENS_MAX:
            by[mint] = by.get(mint, 0) + 1
    elif kind is False:
        c["program_accounts"] += 1
    else:
        c["unreadable"] += 1


def lookup_health() -> dict:
    """What the budget turned away, for /health -- and, since 2026-10-21,
    every other place a watched buy stopped (`funnel`) and whether the
    registry is reaching the volume (`registry_save`). All in memory.

    Non-zero here means real buyers went unexamined, which is a decision the
    bot made and should be able to show rather than a silence somebody has to
    notice from the outside.
    """
    skipped = dict(SKIPPED)      # copied: read off the loop (funnel_health)
    unpaid = RECEIVED_WITHOUT_PAYING
    return {"hourly_budget": HOURLY_LOOKUPS,
            "reserved_for_big": RESERVED_LOOKUPS,
            "big_buy_usd": BIG_BUY_USD,
            "skipped_by_token": dict(sorted(skipped.items(),
                                            key=lambda kv: -kv[1])[:10]),
            "skipped_total": sum(skipped.values()),
            # Buys paid for in something the size floor cannot read directly.
            # `unknown` is the one that matters: those went through unsized
            # rather than being dropped, and if it grows the answer is another
            # quote asset here, not a lower floor.
            "paid_in_other_tokens": dict(UNPRICED),
            "funnel": funnel_health(),
            "registry_save": dict(SAVE_STATE),
            # Receivers dropped for paying nothing, since this process
            # started. `wallets` is the one to read: a wallet handed a
            # watched token, which is a transfer -- or a buy paid from
            # another wallet that `flows.destination_buy` could not credit.
            "received_without_paying": {
                "wallets": unpaid["wallets"],
                "program_accounts": unpaid["program_accounts"],
                "unreadable": unpaid["unreadable"],
                "wallets_by_token": dict(sorted(
                    unpaid["by_token"].items(), key=lambda kv: -kv[1])[:10]),
                "since": "process start"}}


def _prior(entry: dict, wallet: str) -> dict | None:
    """What was already said about this wallet on this token, if anything.

    Tolerates the older shape, where this held a bare timestamp: a redeploy
    should not turn every wallet already alerted on into a first-time buyer and
    fire a second round of full cards.
    """
    rec = (entry.get("alerted") or {}).get(wallet)
    if rec is None:
        return None
    if not isinstance(rec, dict):
        return {"at": rec, "labels": [], "buys": 1, "lastNote": 0}
    return rec


def _stale_claim(rec, now: float | None = None) -> bool:
    """A claim older than CLAIM_TTL: a judgement that will never land."""
    return (isinstance(rec, dict) and bool(rec.get("claimed"))
            and (now or time.time()) - (rec.get("at") or 0) >= CLAIM_TTL)


def _expire_claim(entry: dict, wallet: str, mint: str | None) -> None:
    """Drop an abandoned claim and the buys held behind it, counted. They
    are never sent: a top-up is about a wallet the judge LABELLED, and this
    one was never judged."""
    rec = (entry.get("alerted") or {}).pop(wallet, None)
    held = int((rec or {}).get("pendingBuys") or 0)
    funnel("claim_expired", mint)
    if held:
        funnel("held_buys_dropped", mint, held)
    _save(force=False)
    print(f"[watch] {wallet[:8]} on {entry.get('symbol') or mint}: claim "
          f"older than {int(CLAIM_TTL)}s released ({held} held buy(s) dropped)")


class _ClaimLost(Exception):
    """The judgement's claim is gone -- expired and dropped, or replaced by
    a newer judgement's -- so its verdict must not be written over it."""


def _owned(entry: dict, wallet: str, claim_id: int) -> dict:
    """The record this judgement claimed, or `_ClaimLost`. A judgement that
    outlived CLAIM_TTL finds its claim released or re-claimed; writing its
    verdict there would label someone else's claim, or send a second card."""
    rec = (entry.get("alerted") or {}).get(wallet)
    if (not isinstance(rec, dict) or rec.get("claimId") != claim_id
            or not rec.get("claimed")):
        raise _ClaimLost()
    return rec


# ------------------------------------------------------------- the sifting --

def buys(tx: dict, watched: set[str]) -> list[dict]:
    """Buyers of a watched mint in one transaction, whoever they are.

    The tracker's own parser only looks at wallets it already follows, which is
    the opposite of what is needed here: the entire point is the buyer nobody
    knows yet. The pool's own leg is excluded by requiring that the account paid
    SOL — a pool receives it.

    A buy paid in something other than native SOL is priced too, and that half
    is newer than the rest of this function. It is restricted to the fee payer,
    which is not a heuristic dressed up as a rule: measured over 37 buys on the
    pools this bot actually listens to, **36 were the fee payer**, so the
    restriction changes nothing about who is called a buyer. Lifting it does:
    24 further accounts — routers, curves and pool authorities, which receive
    the token and pay out a token in exactly the same shape a buyer does —
    would start being announced as whales. A pool is never the fee payer.
    """
    if tx.get("transactionError"):
        return []
    native = {a.get("account"): (a.get("nativeBalanceChange") or 0) / 1e9
              for a in (tx.get("accountData") or []) if a.get("account")}
    payer = tx.get("feePayer")

    # Where a wallet ENDED UP, per token, rather than what moved past it.
    #
    # This exists for wrapped SOL and nothing else. Wrapping inside the swap
    # moves lamports from the wallet into a wSOL account it owns, so the same
    # payment is reported twice -- once as the wallet's native balance change,
    # once as a wSOL transfer out of it -- and adding both charged a buyer
    # exactly **2.00x** what it spent. Measured on two live Jupiter swaps:
    # 4.100013 SOL read as 8.200013, 4.95 read as 9.956. The balance delta
    # cannot be fooled by it: a wrap-and-spend nets to zero, spending wSOL the
    # wallet already held nets to what it spent.
    balances: dict[tuple, float] = {}
    for a in tx.get("accountData") or []:
        for tb in a.get("tokenBalanceChanges") or []:
            owner, m = tb.get("userAccount"), tb.get("mint")
            raw = tb.get("rawTokenAmount") or {}
            if not owner or not m:
                continue
            try:
                amt = int(raw.get("tokenAmount") or 0) / (
                    10 ** int(raw.get("decimals") or 0))
            except (TypeError, ValueError):
                continue
            balances[(owner, m)] = balances.get((owner, m), 0.0) + amt
    # An older or trimmed payload carries no balance changes at all. Falling
    # back to the transfer sum is the pre-existing behaviour, double count and
    # all -- wrong, but wrong in a way that has been shipping, where reading
    # zero would silence every buy on the chain.
    weighed = bool(balances)

    got: dict[tuple, float] = {}
    # Net, not gross. A route that borrows USDC and hands it back inside the
    # same transaction has not spent any, and the whale in the report moved
    # 13,513 USDC out and 13,513 back on the way to what it actually paid with.
    flow: dict[tuple, float] = {}
    for t in tx.get("tokenTransfers") or []:
        mint = t.get("mint")
        amount = float(t.get("tokenAmount") or 0)
        if not mint or amount <= 0:
            continue
        to, frm = t.get("toUserAccount"), t.get("fromUserAccount")
        if mint in watched and to:
            got[(to, mint)] = got.get((to, mint), 0.0) + amount
        if to:
            flow[(to, mint)] = flow.get((to, mint), 0.0) + amount
        if frm:
            flow[(frm, mint)] = flow.get((frm, mint), 0.0) - amount

    # A swap the signer paid for that delivered the token to ANOTHER wallet
    # (owner's report, 2026-10-20, $FTR: DFlow `Swap2WithDestination`, paid
    # in CASH). Everything below asks who ended up HOLDING the token, so it
    # saw the recipient receive without paying and the payer pay without
    # receiving, and named nobody. `flows.destination_buy` is the one
    # decision -- the tracked-wallet parser and every history backfill read
    # the same function -- and a failure in it costs this transaction's
    # destination buy, never the ordinary buyers in it.
    dest = None
    try:
        import flows
        dest = flows.destination_buy(tx)
    except Exception as e:                                   # noqa: BLE001
        print("[watch] destination read failed:", type(e).__name__)
    if dest and dest["mint"] not in watched:
        dest = None

    out = []
    for (wallet, mint), _gross in got.items():
        if dest and mint == dest["mint"] and wallet in (dest["recipient"],
                                                        dest["payer"]):
            # The recipient received what someone else paid for: not a
            # buyer. The payer's leg is added once, below -- a route that
            # passed the token through its own account must not add a
            # second one of float noise.
            continue
        # NET, and this guard is load-bearing now that a token payment counts.
        # A route can pass THROUGH a watched token -- USDC in, the watched
        # token bought and sold again, SOL out -- and the wallet ends holding
        # none of it. Gross receipts call that a purchase. The native-only
        # sizing used to reject it by accident, because such a wallet ends the
        # transaction with MORE lamports than it started with; nothing rejects
        # it by accident once USDC counts as payment.
        qty = flow.get((wallet, mint), 0.0)
        # Against what it RECEIVED, not against zero: a route through the
        # wallet's own account nets to float residue (1.16e-10 of the
        # 1,287,248 $FTR that passed through the payer in a split delivery),
        # and that residue was announced as a $3.9k buy of nothing.
        if qty <= 1e-9 * _gross:
            continue
        # What the wallet GOT is its balance change, when the payload weighed
        # it: a Token-2022 mint with a transfer fee withholds the fee in the
        # recipient's account, so the transfer says more than arrived. The
        # same rule as `flows._ended_up` (the tracked path; flows imports
        # this module, so it is not imported here).
        got_net = balances.get((wallet, mint)) if weighed else None
        if got_net and got_net > 0:
            qty = got_net
        spent = -native.get(wallet, 0.0)
        paid_usd, unpriced = 0.0, False
        if wallet == payer:
            for (who, m), net in flow.items():
                if who != wallet or net >= 0 or m == mint:
                    continue
                if m == WSOL:
                    # Taken from the balance delta below when there is one, so
                    # a wrap is not charged twice.
                    if not weighed:
                        spent += -net      # same asset, same price
                elif m in STABLE_MINTS:
                    paid_usd += -net * STABLE_MINTS[m]
                else:
                    # Paid with some third token. Not zero, not guessable here:
                    # `_leg_usd` values it from what was bought instead.
                    unpriced = True
            if weighed:
                spent += max(0.0, -balances.get((wallet, WSOL), 0.0))
        if spent <= 0 and paid_usd <= 0 and not unpriced:
            # Received the token without paying: a transfer, or the pool.
            # Counted, never silent (the owner's "rigged watchlist" report,
            # 2026-10-21): a WALLET (on the curve) taking a watched token
            # for nothing is the shape a delivered buy `destination_buy`
            # could not credit leaves behind; a program account is a pool
            # taking the token in on a sell. In memory only -- this runs on
            # the webhook loop.
            _count_unpaid(mint, wallet)
            funnel("received_without_paying", mint)
            continue
        out.append({"wallet": wallet, "mint": mint, "qty": qty,
                    "sol": max(spent, 0.0), "usd": round(paid_usd, 2),
                    "unpriced": unpriced,
                    "sig": tx.get("signature"),
                    "ts": tx.get("timestamp") or int(time.time())})
    if dest:
        # The PAYER's buy, of what the recipient received. `unpriced` keeps
        # this function's meaning -- it paid in something not priced here
        # -- so `_leg_usd` can still value it from the token side.
        out.append({"wallet": dest["payer"], "mint": dest["mint"],
                    "qty": dest["qty"], "sol": dest["sol"],
                    "usd": round(dest["usd_quote"], 2),
                    "unpriced": bool(dest["spent_unpriced"]),
                    "recipient": dest["recipient"],
                    "sig": tx.get("signature"),
                    "ts": tx.get("timestamp") or int(time.time())})
    return out


async def _leg_usd(client, leg: dict, sol_price: float) -> tuple[float, bool]:
    """What this buy cost, and whether that figure can be stood behind.

    Priced from what the wallet handed over when that is SOL, wrapped SOL or a
    stable. When it paid in some third token, the buy is valued from the other
    side instead — the quantity received times the price of the token being
    watched, which is the one price this bot always has and which `market_for`
    has already cached for the card that is about to be drawn.

    Returns `(usd, known)`. `known=False` means neither side could be priced,
    which is not the same as a small buy and must not be dropped as one — the
    caller lets it through to the enrichment budget, and the card says the size
    is unknown rather than printing a zero.

    A real SOL side with no SOL price read is UNPRICED too, never a known
    figure: `sol * 0` returned a SOL+stable buy at its stables (a floor taken
    as the size) and a pure-SOL buy at a KNOWN $0.00 -- under the size floor,
    dropped. The second review of the 2026-10-20 accuracy branch (the
    sibling of `flows.value_leg`'s rule, by the same two numbers: a native
    side under FEE_CEILING_SOL beside stables is the fee, under MIN_TRADE_SOL
    alone the fee). It is valued from the token side like a third-token
    payment; failing that, unknown, its stables only a floor (`_hold`).

    **An unread SOL price is not a free buy** (the 2026-10-21 watchlist
    audit). `enrich.sol_price` answered 0.0 for two minutes after any failed
    read -- a quota refusal included -- and a SOL-paid leg was then valued at
    `sol * 0` = $0, KNOWN, and dropped under the floor without a trace. Now
    the SOL half is UNKNOWN: the buy is valued from the token side like a
    third-token payment, and when that will not price either it goes on
    unsized through the budget -- never as a known $0.
    """
    sol = float(leg.get("sol") or 0.0)
    stable = float(leg.get("usd") or 0.0)
    # ONE decider for "the SOL side is an unread PAYMENT" (wf/integrate-3:
    # the watchlist lane read any SOL > 0, the accuracy lane only a side
    # past the fee). The fee, rent and a tip are no payment priced or not.
    sol_unread = not (sol_price and sol_price > 0) and sol >= (
        FEE_CEILING_SOL if stable > 0 else MIN_TRADE_SOL)
    if sol_unread:
        funnel("sol_price_unread", leg.get("mint"))
        usd = stable
    else:
        usd = sol * (sol_price or 0) + stable
        if usd >= MIN_BUY_USD or not leg.get("unpriced"):
            return usd, True
        # Paid in a third token: what `paid_in_other_tokens` counts. An
        # unread SOL price is not that, and stays out of it.
        UNPRICED["seen"] += 1

    price, qty = None, leg.get("qty") or 0.0
    try:
        price = (await _token_snapshot(client, leg["mint"])).get("price")
    except Exception:
        pass                    # an index that will not answer is not a verdict
    if price and qty:
        if not sol_unread:
            UNPRICED["valued_from_token"] += 1
        return max(usd, qty * float(price)), True
    if not sol_unread:
        UNPRICED["unknown"] += 1
    funnel("unpriced_let_through", leg.get("mint"))
    return usd, False


def _hold(rec: dict, usd: float, leg: dict, sized: bool = True) -> None:
    """Remember a buy that is not being reported on its own.

    The individual swaps, not just their sum. "Topped up $5.2k across 5 buys"
    tells you a whale is averaging in but not how -- five even clips a minute
    apart is a program, one large add and four small ones is somebody working an
    order, and those read completely differently.

    Capped, because a wallet doing this two hundred times does not need two
    hundred entries to make the point.

    A clip nobody could price still counts as a buy and adds nothing to the
    total, which makes the total a floor rather than a sum -- `pendingFloor`
    says so, and the line prints "at least". Dropping the clip instead would
    lose the buy; adding a zero would quietly understate it while looking exact.
    """
    rec["pendingUsd"] = (rec.get("pendingUsd") or 0) + usd
    rec["pendingBuys"] = (rec.get("pendingBuys") or 0) + 1
    rec["buys"] = (rec.get("buys") or 1) + 1
    rec["lastSig"] = leg["sig"]
    rec["lastBuyTs"] = leg["ts"]
    if not sized:
        rec["pendingFloor"] = True
    # The quantity, summed only while EVERY held clip carried one. A fully
    # unpriced top-up said "Got unpriced" with no measure at all, while the
    # first-buy card for the same kind of buy showed "Got 9.87M" -- the legs
    # had the quantity and this threw it away. One clip without a quantity
    # makes the sum unknown (None), never a smaller number: adding a zero for
    # it would understate the add while looking exact, the trap above.
    q = leg.get("qty")
    if "pendingQty" not in rec:
        rec["pendingQty"] = q
    elif rec["pendingQty"] is not None and q is not None:
        rec["pendingQty"] += q
    else:
        rec["pendingQty"] = None
    # Where the held clips' tokens went (`flows.destination_buy`): one wallet
    # for every clip is a "Sent to" the top-up card can say; clips that went
    # to different places -- or some to the buyer itself -- are False, and
    # the card then says nowhere rather than naming one place for all.
    sent = leg.get("recipient")
    if "pendingSentTo" not in rec:
        rec["pendingSentTo"] = sent
    elif rec["pendingSentTo"] != sent:
        rec["pendingSentTo"] = False
    # Each clip keeps its own signature, chain time and quantity: the top-up
    # stores ONE TRADE PER CLIP from these. It stored the window's sum under
    # `lastSig` instead, at the note's clock time, and when the history
    # backfill or the tracked feed later wrote the window's other clips under
    # their own signatures, the sum and the clips were both in `trades`: the
    # $Dacity follow-up read "ADDED $12.5k · Buys 3" for three $2.5k buys.
    clips = rec.setdefault("pendingClips", [])
    if len(clips) < CLIPS_KEPT:
        clips.append({"usd": round(usd, 2), "ts": leg["ts"],
                      "sig": leg.get("sig"),
                      **({"qty": q} if q is not None else {}),
                      **({} if sized else {"unpriced": True})})
    else:
        rec["pendingClipsCut"] = (rec.get("pendingClipsCut") or 0) + 1


def _clear_window(rec: dict) -> None:
    """Empty a wallet's held top-up window: every key `_hold` writes, in ONE
    place. `_note` calls it once it has read the window; the three paths
    that DECLINE a wallet (`judge`'s and `judge_base`'s no-label, `judge`'s
    evidence check) drop the window with the verdict.

    Each path reset its own subset, and they drifted: a decline kept the
    cut count and where the clips went, so the NEXT window's top-up said
    "N more not recorded" / "at least" and named (or refused to name) a
    recipient from clips a declined window had held (the wf/integrate-3
    review; one decline path had been fixed, two had not)."""
    rec["pendingUsd"] = 0.0
    rec["pendingBuys"] = 0
    rec["pendingClips"] = []
    rec["pendingClipsCut"] = 0
    rec["pendingFloor"] = False
    # Popped, not zeroed: `_hold` starts the next window's sum and its
    # recipient from the first clip it sees, and a 0 or a None left here
    # would read as a known quantity and a decided "delivered nowhere".
    rec.pop("pendingQty", None)
    rec.pop("pendingSentTo", None)


_LAST_SOL_PRICE = 210.0


def sol_price_hint() -> float:
    """The last SOL price a buy was valued at.

    The top-up sweep runs from a timer rather than from a swap, so it has no leg
    to read one off. Close enough for a position summary, and better than
    refusing to show one.
    """
    return _LAST_SOL_PRICE


async def _note(client, mint: str, wallet: str) -> dict | None:
    """Turn whatever a wallet has accumulated into one top-up line, and clear it.

    Everything in it was decided on the first buy, so this costs a single market
    snapshot, a cache read for the wallet's worth, and -- on Solana only -- the
    position walk. Every key a card reads is carried here: a field the gallery
    shows and this does not send is a card that looks finished only there.
    """
    entry = _db["tokens"].get(mint) or {}
    rec = (entry.get("alerted") or {}).get(wallet)
    # Buys, not dollars. A top-up nobody could price adds nothing to the total
    # and is still a top-up; testing the total alone dropped it on the floor of
    # the one function whose whole promise is that nothing is silently held.
    if not isinstance(rec, dict) or not (rec.get("pendingUsd")
                                         or rec.get("pendingBuys")):
        return None
    # A top-up is about a wallet the judge LABELLED. Buys held behind a claim
    # still being judged, or behind a verdict of nothing, are no card (the
    # 2026-10-21 watchlist audit: a claim a raise never released was swept
    # into a label-less top-up, which the renderer called NOTABLE).
    if not rec.get("labels"):
        return None

    usd, count = rec.get("pendingUsd") or 0.0, rec.get("pendingBuys") or 1
    clips = rec.get("pendingClips") or []
    clips_cut = int(rec.get("pendingClipsCut") or 0)
    floor = bool(rec.get("pendingFloor"))
    qty = rec.get("pendingQty")
    sent = rec.get("pendingSentTo")
    _clear_window(rec)
    rec["lastNote"] = int(time.time())
    _save(force=False)

    # The token's own chain. This dict had no `chain`, so every reader fell
    # back to Solana: a Base top-up linked dexscreener.com/solana/0x…,
    # Solscan and GMGN's /sol/ page, offered /admin/wallets/solana/0x…, was
    # recorded under the wrong chain and could not find the first-buy card it
    # should reply to (judge_base stores that one under the real chain).
    #
    # And when the ENTRY has none (a registry row older than the field), the
    # token decides, through the one helper: `or "solana"` here filed every
    # such 0x top-up under Solana -- the CUBE duplicate on the Tokens page.
    snap = await _market_reading(client, mint, usd)
    chain = entry_chain(mint, entry)
    # The position walk is a Solana token ACCOUNT's signatures through Helius.
    # An 0x wallet has none, so off Solana it spent a call to return None --
    # the same None judge_base passes, said here rather than discovered.
    #
    # Nor for a window whose clips went to ANOTHER wallet (`sent`: one
    # recipient, or False for clips sent to different places): the walk is
    # the payer's own token account, which never held what this top-up
    # bought, so "Holds" and the conviction metrics beside "Sent to" would
    # be about the wrong bag (the release review: the real $FTR route
    # printed "Holds $3.9k" here). None, which the card already words.
    position = (await token_position(wallet, mint, sol_price_hint(),
                                     snap.get("price"),
                                     read_wallet="fresh" in rec["labels"])
                if positions_readable(mint) and sent is None else None)
    # The wallet's worth, from the cache the first buy filled -- a dict read,
    # no call. Without it the card fell to "Worth could not be read just
    # now" about a read nobody attempted. Expired (6h) means none of these
    # keys at all, and the card says it was not re-read; never a defaulted 0.
    w = store.get_wallet(wallet, chain) or {}
    worth = {"usdKnown": bool(w.get("usdKnown")),
             "usdTotal": w.get("usdTotal") or 0,
             "stableUsd": w.get("stableUsd"),
             "positions": w.get("positions") or [],
             "positionCount": w.get("positionCount") or 0,
             "solOnlyUsd": w.get("solOnlyUsd"),
             "priceError": w.get("priceError"),
             "unpricedCount": w.get("unpricedCount") or 0,
             "pricedTokensUsd": w.get("pricedTokensUsd"),
             "nativeSymbol": w.get("nativeSymbol") or chains.get(chain).native,
             } if w else {}
    return {"kind": "dca", "chain": chain, "owner": wallet,
            "labels": rec.get("labels") or [],
            "buyUsd": usd, "buys": count,
            # The window's swaps, each with its own signature: the trades the
            # recorder stores. `buyUsd` is the CARD's sum of them, never a row.
            "clips": clips, "clipsCut": clips_cut,
            "buyUsdIsFloor": floor,
            # What every clip got, summed, or None when any clip's quantity
            # was unknown: the Got row's only measure of an unpriced add.
            "qty": qty or None,
            # The one wallet every summed clip was delivered to, else None.
            "recipient": sent if isinstance(sent, str) else None,
            # Clips that went to different places (`_hold` stored False):
            # the stored trade then claims no quantity for this wallet.
            "recipientMixed": sent is False,
            "position": position,
            "mcap": snap.get("mcap"),
            # The index row whose cap could not be this token's at this
            # buy, when no index had a plausible one: the card says "MC
            # misread", and nothing is stored from it ($Dacity, 2026-10-21).
            "marketMisread": snap.get("misread"),
            # Already fetched; it was dropped, so a top-up had no Liq/24h on
            # its market row, conviction had no price to measure the add
            # against, and the stored alert row had no trigger price.
            "token": snap,
            **worth,
            "symbol": entry.get("symbol"), "mint": mint,
            "sig": rec.get("lastSig"), "ts": int(time.time()),
            "tradeTs": rec.get("lastBuyTs"),
            "priorWatchBuyTs": rec.get("buyTs"),
            "freshAtFirstAlert": "fresh" in (rec.get("labels") or []),
            "nth": rec.get("buys") or 2}


def due_notes() -> list[tuple[str, str]]:
    """(mint, wallet) for every wallet whose quiet window has closed with buys
    still unreported.

    Without this a top-up that arrives during the window is only sent when the
    NEXT one does, so a wallet that buys twice and stops is never mentioned
    again. The sweep closes that gap: nothing is silently held.
    """
    now = time.time()
    out, stale = [], []
    for mint, t in _db["tokens"].items():
        for wallet, rec in (t.get("alerted") or {}).items():
            # A claim no judgement will ever finish (a hang, a cancellation
            # this process missed): released here too, so a wallet that
            # never buys again does not keep its held buys -- uncounted --
            # for the life of the watch. Collected, then dropped after the
            # walk: the dict cannot change size under it.
            if _stale_claim(rec, now):
                stale.append((mint, wallet))
                continue
            # Same reason as in `_note`: a held buy is counted in pendingBuys
            # whether or not anything could put a dollar figure on it.
            if not isinstance(rec, dict) or not (rec.get("pendingUsd")
                                                 or rec.get("pendingBuys")):
                continue
            # No label, no top-up: a claim still being judged or a wallet
            # judged unremarkable (`_note` refuses them too).
            if not rec.get("labels"):
                continue
            if now - (rec.get("lastNote") or rec.get("at") or 0) >= DCA_COOLDOWN:
                out.append((mint, wallet))
    for mint, wallet in stale:
        _expire_claim(_db["tokens"][mint], wallet, mint)
    return out


async def flush_notes(client) -> list[dict]:
    return [n for n in [await _note(client, m, w) for m, w in due_notes()] if n]


def _supported(w: dict, record, labels: list, reasons: list,
               position: dict | None = None) -> tuple[list, list]:
    """Drop any label the data going out cannot evidence.

    Given the same position the card will be rendered with, so this and the
    card reach the same verdict. When they were computed from different inputs
    a badge could survive one check and not the other.
    """
    out = list(labels)
    if "whale" in out and not _worth.is_whale(w, position):
        out.remove("whale")
        reasons = [r for r in reasons if not r.startswith("wallet holds ")]
    # "mm" is not in this list because nothing here infers it: it arrives only
    # when a person has flagged the wallet, and that assertion is its own
    # evidence.
    if not record:
        # kol, smart_money, bot and arb all come from the GMGN record. Without
        # one in hand there is nothing behind them -- unless a person asserted
        # it, which is its own evidence and is added after this runs.
        for l in ("kol", "smart_money", "bot", "arb"):
            if l in out:
                out.remove(l)
    return out, reasons


def entry_chain(mint: str, entry: dict | None = None, *,
                guess: bool = True) -> str | None:
    """The chain a watched token is on: `chains.chain_for` over its entry.

    The registry is keyed by mint alone and rows older than the `chain`
    field carry none. Every `entry.get("chain") or "solana"` read such a
    row of an 0x token as Solana -- a top-up filed under Solana, a Base pool
    offered to Helius. The entry's own chain first, then any market row
    already in hand; an 0x mint is never Solana. `guess=False`: None for an
    0x mint neither names, for a caller with another reading to try before
    the Base default (a failed /scan asks the store next).
    """
    if entry is None:
        entry = _db["tokens"].get(mint) or {}
    return chains.chain_for(mint, (entry or {}).get("chain"), known_chain(mint),
                            guess=guess)


def registry_chains() -> dict:
    """{mint: chain} for every registry entry that NAMES a chain.

    Evidence for the boot-time chain repair (`data/chain_repair.py`), which
    may not call anything: what the watch registry recorded when the watch
    was placed from the index's reading. Entries with no chain are left out
    -- an absent field is not a reading.
    """
    return {m: t.get("chain") for m, t in (_db.get("tokens") or {}).items()
            if isinstance(t, dict) and t.get("chain")}


def live_seats() -> list[tuple]:
    """(chat_id, chain, mint, until, symbol) for every room's live watch.

    For the boot pass that switches tracking on for watches placed before
    /watch did it itself (owner 2026-11-06, `tracking_service.adopt_watches`).
    A seat whose chat id is not a number is left out rather than guessed."""
    now = time.time()
    out = []
    for m, t in list((_db.get("tokens") or {}).items()):
        if not isinstance(t, dict):
            continue
        for c, seat in list((t.get("chats") or {}).items()):
            until = int((seat or {}).get("until") or 0)
            if until <= now:
                continue
            try:
                chat = int(c)
            except (TypeError, ValueError):
                continue
            out.append((chat, entry_chain(m, t), m, until, t.get("symbol")))
    return out


def evm_mints(chain_key: str) -> list[str]:
    """Watched tokens on one EVM chain. Empty on a bot nobody has pointed at
    that chain, and then its poller costs nothing at all."""
    now = time.time()
    return [m for m, t in _db["tokens"].items()
            if t.get("chain") == chain_key
            and any((v.get("until") or 0) > now
                    for v in (t.get("chats") or {}).values())]


def base_mints() -> list[str]:
    """Watched tokens on Base. Kept because the tests and the health line ask
    for it by name; it is evm_mints("base")."""
    return evm_mints("base")


def _cursor_key(chain_key: str) -> str:
    """Where the sweep cursor for a chain lives in the store.

    Base's is "baseBlock" and stays that way: the running instance has one on
    its volume with a real block number in it, and renaming the key would
    silently reset the cursor to head -- which skips every buy between the last
    sweep and the deploy, without saying so. New chains get "<chain>Block".
    """
    return "baseBlock" if chain_key == "base" else f"{chain_key}Block"


async def poll_evm(client, chain, quote_usd: dict | None = None) -> list[dict]:
    """Read every watched pool on one EVM chain, forward from the last sweep.

    Solana pushes: Helius holds a webhook open and the bot is told. No EVM
    chain has such a thing for free, so this pulls -- and it pulls every pool
    in ONE request, because eth_getLogs takes an address array. Thirty tokens
    cost the same two calls as one, which is what makes this affordable to
    leave running.

    The cost is latency, bounded and stated: a sweep a minute means a buy is
    seen within a minute of it happening rather than within a second. That is
    the same on every chain -- what differs is how many blocks a minute is,
    which is why the block time comes off the chain row rather than a constant.
    """
    mints = evm_mints(chain.key)
    if not mints:
        return []

    pools, by_pool = [], {}
    for mint in mints:
        entry = _db["tokens"].get(mint) or {}
        pool = (entry.get("pool") or "").lower()
        if not pool or not entry.get("quote"):
            continue
        pools.append(pool)
        by_pool[pool] = mint
    if not pools:
        return []

    b = evm.EvmChain(client, chain)
    try:
        head = await b.block_number()
    except Exception as e:
        print(f"[{chain.key} poll] head", type(e).__name__, str(e)[:90])
        return []

    # One cursor for the sweep rather than one per pool: they are all read in
    # the same request, so they are all at the same block afterwards.
    cursor = _cursor_key(chain.key)
    since = _db.get(cursor) or (head - 1)
    if head <= since:
        return []

    # How far back this chain's RPC will actually serve, which is not the same
    # as how wide one call may be. Ethereum's public node refuses anything past
    # roughly a hundred blocks as an archive request.
    lookback = min(evm.MAX_BLOCK_SPAN, getattr(chain, "max_log_lookback", evm.MAX_BLOCK_SPAN))
    frm = max(since + 1, head - lookback)
    if frm > since + 1:
        # Said out loud. The alternative is a gap nobody can see: a sweep that
        # was stalled for two hours quietly skips everything before its window
        # and the buys inside it are simply never mentioned.
        skipped = frm - (since + 1)
        print(f"[{chain.key} poll] behind by {skipped} blocks "
              f"(~{skipped * chain.block_seconds // 60}m); reading from {frm}")

    # Read in chunks the node will answer, and ADVANCE THE CURSOR AS EACH ONE
    # LANDS.
    #
    # The version without this asked for one span of up to two thousand blocks
    # and advanced the cursor only if the whole thing succeeded. On Ethereum
    # that span is refused outright, so after any stall longer than about
    # thirteen minutes the sweep asked for a range the node would never serve,
    # failed, left the cursor where it was, and asked for the same refused
    # range on every subsequent minute -- permanently, until a restart reset
    # the cursor to head. A chain that cannot catch up is a chain that has
    # silently stopped watching.
    logs: list = []
    read_to = since
    chunks = 0
    while frm <= head and chunks < MAX_LOG_CHUNKS:
        upto = min(head, frm + lookback - 1)
        try:
            logs += await b.logs(pools, frm, upto)
        except Exception as e:
            print(f"[{chain.key} poll]", type(e).__name__, str(e)[:90])
            break
        read_to = upto
        frm = upto + 1
        chunks += 1
    if read_to <= since:
        return []           # nothing was read; leave the cursor for next time
    if read_to < head:
        print(f"[{chain.key} poll] caught up to {read_to} of {head}; "
              f"the rest follows next sweep")
    _db[cursor] = read_to
    _save(force=False)

    grouped: dict[str, list] = {}
    for lg in logs:
        grouped.setdefault((lg.get("address") or "").lower(), []).append(lg)

    legs: list[dict] = []
    now = int(time.time())
    for pool, rows in grouped.items():
        mint = by_pool.get(pool)
        if not mint:
            continue
        entry = _db["tokens"].get(mint) or {}
        quote = entry.get("quote") or ""
        px = (quote_usd or {}).get(quote.lower())
        if not px:
            continue        # no price for the quote side: nothing to value in
        dec = entry.get("decimals")
        if dec is None:
            # Read once, off the token itself, and kept. Guessing eighteen was
            # wrong for a nine-decimal token by a factor of a billion, which
            # printed a real $680 buy as "0 CUBE" -- and repairs every watch
            # placed before this, without anyone having to re-place it.
            dec = await b.token_decimals(mint)
            if dec is None:
                print(f"[{chain.key} poll] {entry.get('symbol')}: could not read "
                      "decimals; skipping until it answers")
                continue
            entry["decimals"] = dec
            _save(force=False)
            print(f"[{chain.key} poll] {entry.get('symbol')}: {dec} decimals")
        found = evm.parse_swaps(rows, mint, quote, int(dec),
                                int(entry.get("quoteDecimals") or 18), px,
                                chain=chain.key)
        big = [l for l in found if l["usd"] >= MIN_BUY_USD]
        if not big:
            continue
        big.sort(key=lambda l: -l["usd"])
        if len(big) > BASE_SIGNERS:
            print(f"[{chain.key} poll] {entry.get('symbol')}: {len(big)} buys over the "
                  f"floor, reading the largest {BASE_SIGNERS}")
        resolved = await evm.resolve_signers(b, big, limit=BASE_SIGNERS)
        for l in resolved:
            # Block time rather than wall clock: dormancy is measured against
            # when the buy happened, and a sweep can be a minute behind it.
            l["ts"] = now - max(0, (head - l["block"])) * chain.block_seconds
        legs += resolved
    _save()
    return legs


async def poll_base(client, quote_usd: dict | None = None) -> list[dict]:
    """Base's sweep. What app.py has always called, unchanged in behaviour."""
    return await poll_evm(client, chains.BASE, quote_usd)


async def poll_all_evm(client, quote_usd: dict | None = None) -> list[dict]:
    """Every EVM chain's sweep, one after another.

    Sequential rather than concurrent, deliberately. Each chain is its own RPC
    with its own rate limit, so running them together would not be faster in
    any way that matters -- a sweep is two calls -- and it would make a refusal
    on one chain look like a refusal on the other in the logs. A chain that
    nobody is watching returns immediately, so this costs nothing until someone
    actually places a watch on it.

    The legs come back carrying their own chain, set by parse_swaps, so
    everything downstream reads it rather than re-deriving it from an address
    that cannot answer.
    """
    legs: list[dict] = []
    for chain in chains.EVM_CHAINS:
        try:
            legs += await poll_evm(client, chain, quote_usd)
        except Exception as e:
            # One chain failing is not the others failing. This used to be a
            # single sweep, so there was nothing to isolate.
            print(f"[{chain.key} poll] swept nothing:", type(e).__name__, str(e)[:90])
    return legs


async def _nothing():
    """A completed coroutine, so gather() can hold a slot for a read that is
    already cached without branching the call apart."""
    return None


# The record-read outcomes that are a failure rather than a finding. Everything
# else evm_record.build returns is a sentence about the wallet.
_READ_FAILED = ("timed out", "TimeoutError", "HTTPStatusError", "ReadTimeout",
                "ConnectError", "the explorer returned no token transfers "
                "for this wallet")


async def _evm_record(b, wallet: str) -> tuple:
    """This wallet's last thirty days, rebuilt from its token transfers.

    The alert card used to say "Not available on this chain — the trading
    record covers Solana wallets only", which was true of GMGN and stopped
    being true of the bot when evm_record was written. The wallet card has been
    reading it since; the alert path was still printing the old sentence, so
    the most useful block on the card was blank on two chains out of three.

    Returns (record, why_not) exactly as evm_record.build does, so the caller
    never has to guess whether an absent record means the wallet does not trade
    or the read failed. Those print differently.
    """
    from . import evm_record as _rec
    moves = await b.transfers(wallet, since=int(time.time()) - _rec.WINDOW)
    for m in moves:
        m["_ts"] = _iso_ts(m.get("timestamp"))
    # Today's coin price, for the trades quoted in wrapped native. Free: it is
    # the same /stats call the balance read already makes, and the card says
    # the figure is approximate because of it.
    coin = await b.coin_price()
    return _rec.build(moves, wallet, b.chain, coin)


def _iso_ts(stamp) -> int:
    """Blockscout's ISO-8601 into epoch seconds. The record builder works in
    seconds and a string sorts as a string."""
    if not stamp:
        return 0
    try:
        import calendar
        return calendar.timegm(time.strptime(str(stamp)[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return 0


async def judge_base(client, leg: dict, entry: dict) -> dict | None:
    """The same three questions, asked of a Base wallet.

    A separate function rather than a chain switch threaded through judge().
    judge() is the path that works today and the one every alert goes through;
    the useful thing about a second chain is that it cannot break the first,
    and a shared function with eleven `if chain ==` branches gives that up for
    nothing. What is shared is what should be: the dormancy walk, the label
    rules, the evidence check and the card.

    Three differences from Solana, all of them things Base will not tell us
    cheaply, and all of them said rather than papered over:

      - Worth is a floor from the native balance, not a full portfolio.
      - Whether this is the wallet's first buy of the token is not read, so
        the card says what it saw rather than claiming a first entry.
      - There is no trading record; GMGN is asked for Solana wallets.
    """
    wallet, mint = leg["wallet"], leg["mint"]
    usd = leg.get("usd") or 0
    if usd < MIN_BUY_USD:
        return None

    prior = _prior(entry, wallet)
    if prior and _stale_claim(prior):
        # A judgement that never finished (the 90s batch timeout, a restart):
        # released, and this buy judged from scratch -- it used to dismiss
        # the wallet for the life of the watch, through the branch below.
        _expire_claim(entry, wallet, mint)
        prior = None
    if prior:
        # Already reported on this token: accumulate, same as Solana.
        if not prior.get("labels"):
            funnel("claim_in_flight" if prior.get("claimed")
                   else "memo_dismissed", mint)
            return None
        if usd < MIN_DCA_USD:
            return None
        _hold(prior, usd, leg)
        _save(force=False)
        if time.time() - (prior.get("lastNote") or prior.get("at") or 0) < DCA_COOLDOWN:
            return None
        return await _note(client, mint, wallet)

    if not _may_look_up(entry, usd, mint):
        return None
    # From the claim to the record, guarded exactly as in `judge` (the
    # 2026-10-21 review): `base_sweep.judged()` caught a raise and its 90s
    # batch timeout cancelled judgements part-way, both with the claim still
    # set -- and a claimed wallet with no labels is dismissed above, so the
    # wallet was never judged again on that token.
    cid = next(_CLAIM_SEQ)
    try:
        entry.setdefault("alerted", {})[wallet] = {
            "at": int(time.time()), "labels": [], "claimed": True,
            "claimId": cid, "buys": 1,
            "lastNote": 0, "pendingUsd": 0.0, "pendingBuys": 0}
        _save(force=False)

        # The leg's own chain, not Base. judge_base was written when Base was the
        # only EVM chain and kept its name when Ethereum arrived -- but the client
        # stayed hardcoded, so an Ethereum buyer was being judged on Base's
        # explorer: Base history for its dormancy, a Base balance for its worth.
        # A wallet quiet on Base and busy on Ethereum would have been alerted on as
        # a dormant whale waking up, from facts about a different chain, and every
        # number on the card would have looked perfectly reasonable.
        on = chains.get(leg.get("chain"))
        b = evm.EvmChain(client, on)
        # Per chain here too, for the same reason: the cache is keyed by address
        # AND chain now, so asking for a Base entry cannot answer an Ethereum one.
        w = store.get_wallet(wallet, on.key) or {}
        # Together, not one after the other. They are two independent reads of the
        # same explorer and running them in turn made a judgement take twenty-five
        # seconds -- long enough that a wallet buying twice in a minute could be
        # judged twice before the first finished.
        need_history = not w.get("recentTs")
        # Tried once per cache entry, not once per wallet forever. `worth` reads
        # the whole priced portfolio when it can and the native floor when it
        # cannot, so "we already have a floor" is not a reason to stop asking for a
        # total -- but it is a reason not to spend the twelve-second budget again
        # on the same alert-storm minute. The stamp expires with the entry.
        need_worth = not w.get("usdKnown") and not w.get("worthTriedAt")
        # The cross-token record, rebuilt from the chain. Cached per chain, because
        # the same forty hex digits trade differently on Ethereum and on Base and a
        # shared key would report one wallet's record under the other's address.
        record = store.get_gmgn(wallet, on.key)
        record_error = None
        need_record = record is None
        if need_history or need_worth or need_record:
            try:
                hist, money, rec = await asyncio.wait_for(asyncio.gather(
                    b.enrich(wallet) if need_history else _nothing(),
                    b.worth(wallet) if need_worth else _nothing(),
                    _evm_record(b, wallet) if need_record else _nothing(),
                    return_exceptions=True), timeout=PRICE_BUDGET)
            except asyncio.TimeoutError:
                hist = money = rec = None
                record_error = "timed out"
            if isinstance(hist, dict):
                w = {**w, **hist}
            elif need_history:
                print(f"[{on.key} judge] history", wallet[:10], repr(hist)[:80])
                w.setdefault("address", wallet)
                w.setdefault("recentTs", [])
            if isinstance(money, dict):
                w.update(money)
            elif need_worth:
                print(f"[{on.key} judge] worth", wallet[:10], repr(money)[:80])
            if need_worth:
                w["worthTriedAt"] = int(time.time())
            if isinstance(rec, tuple):
                record, record_error = rec
                if record:
                    store.put_gmgn(wallet, record, on.key)
            elif need_record and record_error is None:
                record_error = type(rec).__name__ if rec is not None else None
                print(f"[{on.key} judge] record", wallet[:10], repr(rec)[:80])
            if w.get("recentTs") is not None:
                store.put_wallet(w)

        # Machinery, before anything is decided about it. Checked here rather than
        # inside the size test because it disqualifies the wallet entirely: a
        # solver is not a fresh wallet, not a dormant one, and not a whale worth
        # interrupting a room for, whatever its balance says.
        sent = w.get("txCount") or 0
        if w.get("txCountExact") and sent >= MACHINE_TXS:
            rec = _owned(entry, wallet, cid)
            rec.update({"claimed": False, "labels": [], "machine": sent})
            _save(force=False)
            print(f"[base] {wallet[:10]}: {sent:,} transactions sent — machinery, "
                  "not a buyer; not alerting")
            funnel("machinery", mint)
            return None

        labels, reasons = [], []
        p = DEFAULTS

        gap = dormancy_gap(w.get("recentTs") or [], leg["ts"])
        woke = waking_span(w.get("recentTs") or [], leg["ts"])
        if gap and gap >= p["dormantShortDays"] * 86400:
            labels.append("dormant_10d" if gap >= p["dormantLongDays"] * 86400
                          else "dormant_7d")
            last = time.gmtime(int(leg["ts"] - gap))
            reasons.append(f"silent for {_span_words(gap)} before this — last active "
                           + time.strftime("%b %d %Y, %H:%M UTC", last))
            if woke >= WOKE_MIN_SEC:
                reasons.append(f"woke up {_span_words(woke)} before the buy and "
                               "moved straight into it")

        age = leg["ts"] - (w.get("firstTxTs") or 0)
        if w.get("firstTxTs") and 0 <= age <= p["freshAgeDays"] * 86400             and (w.get("txCount") or 0) < p["freshMaxTx"]:
            labels.append("fresh")
            days = max(1, round(age / 86400))
            txs = w.get("txCount", 0)
            reasons.append(f"wallet is {days} day{'' if days == 1 else 's'} old, "
                           f"{txs} transaction{'' if txs == 1 else 's'} all in")

        known = _worth.reading(w)
        if known["usd"] and known["usd"] >= p["whaleUsd"]:
            labels.append("whale")
            # Worded off the reading, exactly as the Solana judge does. It used to
            # be the "at least" sentence unconditionally, because the only reading
            # an EVM wallet could get was a floor -- now that `worth` returns a real
            # total for most of them, printing "at least" over an exact figure
            # would understate a number this can stand behind.
            reasons.append(
                f"wallet holds ${round(known['usd']):,} across everything"
                if known["kind"] == "exact" else
                f"wallet holds at least ${round(known['usd']):,} — in "
                + " and ".join(known.get("parts") or ["what it holds"])
                + " alone, with the rest unpriced")

        labels, reasons = _supported(w, record, labels, reasons)
        if not labels:
            rec = _owned(entry, wallet, cid)
            rec.update({"claimed": False, "labels": []})
            _clear_window(rec)    # the held window goes with the verdict
            _save(force=False)
            funnel("judged_no_label", mint)
            return None

        snap = await _market_reading(client, mint, usd)
        mcap = snap.get("mcap")

        if (f := flags.get(wallet)):
            lbl = flags.KINDS[f["kind"]]["label"]
            if lbl not in labels:
                labels.append(lbl)
            reasons.append(f"flagged as {flags.KINDS[f['kind']]['name']} by "
                           f"{f.get('by') or 'someone'}"
                           + (f" — {f['note']}" if f.get("note") else ""))

        rec = _owned(entry, wallet, cid)
        rec.update({"at": int(time.time()), "labels": labels, "claimed": False,
                    "lastNote": int(time.time()), "gapSec": gap or 0,
                    "wokeSec": woke or 0, "buyUsd": round(usd),
                    "buyTs": leg["ts"], "why": [r[:160] for r in reasons[:3]]})
        _save(force=False)

        print(f"[{on.key}] {wallet[:10]} on {entry.get('symbol')}: usd={round(usd)} "
              f"labels={labels} worth={known['kind']}:{round(known.get('usd') or 0)} "
              f"record={'yes' if record else (record_error or 'none')}")
        funnel("alert", mint)

        return {"kind": "major", "chain": on.key,
                # Not read on Base, and not guessed: None makes the card say what
                # it saw -- "Bought $4.1k" -- instead of announcing a first entry
                # it has no way to know is one.
                "priorTxs": None, "heldBefore": None,
                "labels": labels, "reasons": reasons, "buyUsd": usd,
                "qty": leg.get("qty"), "mcap": mcap, "token": snap, "position": None,
                "marketMisread": snap.get("misread"),
                "mcapAtWatch": entry.get("mcapAtWatch"), "gmgn": record,
                "owner": wallet,
                "usdKnown": bool(w.get("usdKnown")),
                "usdTotal": w.get("usdTotal") or 0,
                # Carried, not dropped. This was the empty list, so a card that had
                # just been told the wallet is worth $9,275 across three positions
                # could not name one of them -- the ALSO HOLDS block reads this and
                # had nothing to read.
                "positionCount": w.get("positionCount") or 0,
                "positions": w.get("positions") or [],
                "unpricedCount": w.get("unpricedCount") or 0,
                "solOnlyUsd": w.get("solOnlyUsd"),
                "pricedTokensUsd": w.get("pricedTokensUsd"),
                "nativeSymbol": w.get("nativeSymbol") or on.native,
                "priceError": w.get("priceError"),
                "firstTxTs": w.get("firstTxTs"), "lastTxTs": w.get("lastTxTs"),
                "dormantGapSec": gap, "wokeSec": woke,
                "txCount": w.get("txCount"), "recentTs": w.get("recentTs"),
                # Whether the history walk reached the wallet's FIRST
                # transaction: without it `firstTxTs` is only the oldest one
                # SEEN, and a big buy's card says "Age at least 1.9y", never
                # an age the walk did not reach (owner, 2026-10-21).
                "txCountExact": w.get("txCountExact"),
                # Carried so the dormancy assessment can tell "we read the history
                # and it was quiet" from "we could not read the history". Without
                # it an unreadable wallet looks like a silent one, which is the
                # single worst way to be wrong about dormancy.
                "historyUnknown": bool(w.get("historyUnknown")),
                # Two different absences, kept apart. `gmgnError` means the read
                # failed and is the card's "could not read" branch; `gmgnWhy` is a
                # finding about the wallet -- "no swaps in the last 30 days",
                # "3 tokens bought and none sold yet" -- which is an answer and
                # must not be printed as a failure. Collapsing them is how "no
                # trading record found" got said about a wallet nobody looked up.
                "gmgnError": record_error if record_error in _READ_FAILED else None,
                "gmgnWhy": None if record_error in _READ_FAILED else record_error,
                "symbol": entry.get("symbol"), "mint": mint, "sig": leg["sig"],
                "ts": leg["ts"]}
    except _ClaimLost:
        funnel("claim_lost", mint)
        print(f"[{leg.get('chain') or 'evm'} judge] {wallet[:10]}: judging "
              "outlived its claim; not alerting")
        return None
    except Exception as e:                                   # noqa: BLE001
        _release_claim(entry, wallet, cid)
        funnel("judge_error", mint)
        print(f"[{leg.get('chain') or 'evm'} judge] {wallet[:10]}: judging "
              f"raised {type(e).__name__}; claim released, not alerting")
        return None
    except BaseException:
        # Cancelled part-way -- the sweep's 90s batch timeout, a shutdown:
        # the claim is released and the cancellation goes on.
        _release_claim(entry, wallet, cid)
        funnel("judge_cancelled", mint)
        raise


def _release_claim(entry: dict, wallet: str, claim_id: int | None = None) -> None:
    """Drop a claim whose judgement will never land, so the wallet's next
    buy is judged from scratch -- never held behind it, never swept into a
    label-less top-up card. Only a CLAIM, and only THIS judgement's: a
    record the judge already finished (labels written, `claimed` False) is
    left exactly as it is, and so is a newer judgement's claim that replaced
    an expired one (`claimId`)."""
    rec = (entry.get("alerted") or {}).get(wallet)
    if (isinstance(rec, dict) and rec.get("claimed")
            and (claim_id is None or rec.get("claimId") == claim_id)):
        entry["alerted"].pop(wallet, None)
        _save(force=False)


async def judge(client, leg: dict, sol_price: float) -> dict | None:
    """What, if anything, to say about this buy.

    Two answers rather than one. A wallet's FIRST buy of a watched token is the
    event — someone worth noticing just took a position — and earns the full
    card. Every buy after that is the same wallet averaging into a position
    already reported, which is worth a line, not a card.

    Returns a hit tagged "major" or "dca", or None, which is what most buys get.
    """
    entry = _db["tokens"].get(leg["mint"])
    if not entry:
        return None

    global _LAST_SOL_PRICE
    if sol_price:
        _LAST_SOL_PRICE = sol_price
    # Somebody has already told the bot what this wallet is. A flag that says
    # "bot" or "market maker" is a decision not to be interrupted by it, and
    # honouring that before any work is done is the point of having made it.
    if flags.is_quiet(leg["wallet"]):
        funnel("flagged_quiet", leg["mint"])
        return None

    # Sized before anything is decided, and from whichever side can be priced.
    # This used to be `leg["sol"] * sol_price` and nothing else, which valued a
    # $14,000 purchase paid in another token at sixty-six cents and dropped it
    # under the floor without a trace.
    usd, sized = await _leg_usd(client, leg, sol_price)

    # Already known here. No enrichment, no classification, no record lookup --
    # all of that was done and stored on the first buy, and none of it has
    # changed in a way this message reports.
    # Everything below is about a wallet already reported on this token, and
    # costs nothing to decide: the enrichment, classification and record lookup
    # all happened on its first buy.
    prior = _prior(entry, leg["wallet"])
    if prior and _stale_claim(prior):
        # A claim no judgement in this process will finish -- cancelled, or
        # hung past CLAIM_TTL (a restart's are dropped at load). It held
        # every later buy below with no card and no count (the 2026-10-21
        # review); released, and this buy judged from scratch.
        _expire_claim(entry, leg["wallet"], leg["mint"])
        prior = None
    if (prior and prior.get("labels") is not None and not prior.get("labels")
            and not prior.get("claimed")
            and _relook(prior, usd, sized, leg.get("ts"))):
        # The earlier "nothing to say" was reached without pricing the wallet,
        # or is old enough that a buy this size deserves a fresh answer. Fall
        # through to the first-buy path, which claims the wallet and enriches
        # it again. Reported as a whale that added to a position it opened
        # before the watch began and was never mentioned.
        prior = None
    if prior:
        if not prior.get("labels"):
            if not prior.get("claimed"):
                funnel("memo_dismissed", leg["mint"])
                return None  # looked at once, judged unremarkable, still is
            # Claimed but not yet judged: another buy from this wallet is being
            # worked on right now. Hold this one rather than dropping it -- the
            # labels land in a moment and the sweep turns it into a top-up.
            # Counted: while a claim stands this is the ONLY thing its
            # wallet's buys do, and it was the one exit with no stage.
            _hold(prior, usd, leg, sized)
            _save(force=False)
            funnel("held_behind_claim", leg["mint"])
            return None
        if sized and usd < MIN_DCA_USD:
            funnel("under_dca_floor", leg["mint"])
            return None

        # Accumulated, not dropped. A top-up inside the quiet window used to be
        # discarded outright, so a wallet buying five times in ten minutes
        # produced exactly nothing after its first card -- which reads as the
        # bot having missed them. They are summed instead, and reported as one
        # line covering the lot.
        _hold(prior, usd, leg, sized)
        _save(force=False)

        if time.time() - (prior.get("lastNote") or prior.get("at") or 0) < DCA_COOLDOWN:
            return None  # still quiet; the sweep will send it when the window ends
        return await _note(client, leg["mint"], leg["wallet"])

    # First buy from an unknown wallet: the expensive path, and the only one the
    # size floor guards.
    #
    # A buy nobody could size does not meet the floor and is not turned away by
    # it either -- unknown is not small. It goes through on the ordinary budget
    # rather than the reserve big buys get, so the cost of being honest about it
    # is bounded by `_may_look_up` exactly like every other buy.
    if sized and usd < MIN_BUY_USD:
        funnel("under_floor", leg["mint"])
        return None
    if not _may_look_up(entry, usd if sized else 0.0, leg["mint"]):
        return None

    # Claim the wallet NOW, before anything is awaited.
    #
    # Judging a first buy takes seconds -- signature history, then a portfolio,
    # then a GMGN record -- and a wallet buying in rapid clips has several of
    # those in flight at once. Every one of them read "no prior alert", because
    # the first had not finished writing one yet, and each produced its own full
    # card. Two identical alerts, one second apart, for the same wallet and the
    # same token.
    #
    # There is no await between reading _prior above and this write, so the
    # event loop cannot interleave another buy between them. Concurrent buys now
    # see the claim, take the top-up path, and accumulate.
    # From the claim to the final record, ONE guarded block (the 2026-10-21
    # watchlist audit). `sol.enrich` raises HeliusError / quota refusals
    # unwrapped, and an exception here used to escape with the claim still
    # set: every later buy from the wallet was HELD behind a judgement that
    # would never land, and the sweep then sent them as a top-up card with no
    # label at all ("NOTABLE" by the renderer's fallback) for a wallet
    # nobody judged. Any raise releases the claim -- exactly as an unread
    # history does below -- and says no card. So does a cancellation (it is
    # a BaseException, which `except Exception` never saw), and a claim no
    # handler reaches -- a restart, a hang -- ages out (CLAIM_TTL).
    cid = next(_CLAIM_SEQ)
    try:
        entry.setdefault("alerted", {})[leg["wallet"]] = {
            "at": int(time.time()), "labels": [], "claimed": True,
            "claimId": cid, "buys": 1,
            "lastNote": 0, "pendingUsd": 0.0, "pendingBuys": 0}
        _save(force=False)

        async with Helius(os.getenv("HELIUS_API_KEY", "")) as h:
            sol = SolanaAdapter(h)
            w = store.get_wallet(leg["wallet"])
            if not w:
                w = await sol.enrich(leg["wallet"])
                store.put_wallet(w)
            # Pricing is tried twice, and a failure is not cached.
            #
            # An alert went out reading "WHALE" above "Wallet worth could not be
            # priced" -- the label came from a figure the card then could not show.
            # A failed portfolio also used to be remembered as "usdKnown: False",
            # which meant the next buy from that wallet inherited the failure
            # instead of asking again.
            # Three attempts, widening. Two was not enough under load: the DAS
            # call is rate-limited alongside everything else the bot is doing, and
            # an alert that says "could not be priced" about a wallet that prices
            # fine a minute later is worse than an alert that took four seconds
            # longer.
            #
            # Each attempt is capped, and so is the lot. The DAS client backs off
            # on its own -- five doublings, up to half a minute for one call -- so
            # three uncapped attempts could sit here for a minute and a half while
            # Helius, hearing nothing back from the webhook, redelivered the same
            # transaction and started the whole judgement again alongside this one.
            # A bounded failure that falls through to the chain balance below beats
            # an unbounded wait that produces a duplicate card.
            deadline = time.time() + PRICE_BUDGET
            for attempt, wait in enumerate((1.5, 4.0, 0)):
                if w.get("usdKnown") or time.time() >= deadline:
                    break
                try:
                    w.update(await asyncio.wait_for(
                        sol.portfolio(leg["wallet"]),
                        timeout=max(2.0, deadline - time.time())))
                except asyncio.TimeoutError:
                    w["usdKnown"] = False
                    w["priceError"] = "timed out"
                    break
                if w.get("usdKnown"):
                    # The failed attempt's reason, dropped. It was left behind on a
                    # success, so a wallet that priced fine on the second try still
                    # carried "ReadTimeout" into the card, where it reads as a
                    # failure that did not happen.
                    w.pop("priceError", None)
                    store.put_wallet(w)
                    break
                if wait:
                    await asyncio.sleep(wait)

            # The indexer would not answer. The chain still will: one getBalance
            # is a definite number about SOL, and a definite floor beats "could
            # not be priced" -- which was printed for a wallet that had simply
            # sold everything and held nothing at all.
            if not w.get("usdKnown"):
                lamports = None
                try:
                    lamports = await asyncio.wait_for(
                        h.get_balance(leg["wallet"]), timeout=8)
                except Exception:
                    pass          # a floor of nothing is still better than a stall
                if lamports is not None and sol_price:
                    w["solOnlyUsd"] = lamports / 1e9 * sol_price

        labels, reasons = [], []
        p = DEFAULTS

        # Dormancy first, because it is the thing being watched for. A wallet that
        # has been silent for weeks and wakes up for one token is the event whether
        # it is worth ten thousand dollars or ten million; size only decides how
        # loud it is. Measured against this buy rather than the token's launch --
        # the question a watch answers is what woke up just now.
        # Seven days and up, with nothing capping the top: a wallet asleep for two
        # years counts, and counts for more. Size and trading style do not enter
        # into it -- an ordinary trader waking up after a year is the signal just as
        # much as a whale doing it.
        gap = dormancy_gap(w.get("recentTs") or [], leg["ts"])
        woke = waking_span(w.get("recentTs") or [], leg["ts"])
        if gap and gap >= p["dormantShortDays"] * 86400:
            labels.append("dormant_10d" if gap >= p["dormantLongDays"] * 86400 else "dormant_7d")
            last = time.gmtime(int(leg["ts"] - gap))
            reasons.append(f"silent for {_span_words(gap)} before this — last active "
                           + time.strftime("%b %d %Y, %H:%M UTC", last))
            # What it did on the way to the buy. A wallet funded from an exchange
            # minutes before it bought is the more interesting version of dormant,
            # not the less -- and the funding hop is exactly what used to hide it.
            if woke >= WOKE_MIN_SEC:
                reasons.append(f"woke up {_span_words(woke)} before the buy and "
                               "moved straight into it")

        # Freshness describes the wallet's earliest activity, not its entry.
        age = leg["ts"] - (w.get("firstTxTs") or 0)
        if (w.get("txCountExact") is True and not w.get("historyUnknown")
                and w.get("firstTxTs") and 0 <= age <= p["freshAgeDays"] * 86400
                and (w.get("txCount") or 0) < p["freshMaxTx"]):
            labels.append("fresh")
            txs = w.get("txCount", 0)
            reasons.append(f"first activity {_span_words(age)} ago, "
                           f"{txs} transaction{'' if txs == 1 else 's'} on record")

        # Size last. On its own it is a reason to look; alongside either of the
        # above it is what makes them worth interrupting a room for.
        # From the largest figure the card can stand behind, not from the index
        # alone. When the index refuses, the chain's own SOL balance is still a
        # definite number, and a wallet sitting on three hundred SOL is a whale
        # whether or not anything will price the rest of it. Refusing to say so
        # meant one rate limit could silence the alert entirely.
        known = _worth.reading(w)
        if known["usd"] and known["usd"] >= p["whaleUsd"]:
            labels.append("whale")
            reasons.append(
                f"wallet holds ${round(known['usd']):,} across everything"
                if known["kind"] == "exact" else
                f"wallet holds at least ${round(known['usd']):,} — in "
                + " and ".join(known.get("parts") or ["what it holds"])
                + " alone, with the rest unpriced")

        # A label the card cannot stand behind is worse than no alert. Whale is a
        # claim about money, and if the money could not be priced by now the claim
        # has nothing under it.
        if "whale" in labels and not _worth.is_whale(w):
            labels.remove("whale")
            reasons = [r for r in reasons if not r.startswith("wallet holds ")]

        if not labels:
            # Remembered as looked-at-and-passed, so its next buy costs nothing to
            # dismiss instead of paying for the same enrichment again.
            rec = _owned(entry, leg["wallet"], cid)
            rec.update({"claimed": False, "labels": [],
                        # When this verdict was reached, and whether it rests on a
                        # portfolio that actually priced. Without the second field
                        # a rate limit is indistinguishable from an ordinary
                        # wallet, and `_relook` cannot tell them apart later.
                        "passAt": int(time.time()),
                        "passUnpriced": not w.get("usdKnown")})
            _clear_window(rec)    # the held window goes with the verdict
            _save(force=False)
            funnel("judged_no_label", leg["mint"])
            return None

        # Only now, once the wallet has earned an alert, is it worth paying for the
        # context around it. Both of these are one call each and both can fail
        # without costing the alert: a missing market cap prints nothing, a missing
        # record prints nothing. Neither is invented.
        snap = await _market_reading(client, leg["mint"], usd if sized else None)
        mcap = snap.get("mcap")

        record = store.get_gmgn(leg["wallet"])
        record_error = None
        if record is None:
            from .gmgn import configured as gmgn_configured
            from .gmgn import wallet_records
            if not gmgn_configured():
                record_error = "no key"
            else:
                # Sixty seconds, not twenty. Two calls go into a record and the
                # GMGN throttle spaces every call in the whole bot two seconds
                # apart, so a busy moment puts this behind a queue -- and twenty
                # seconds of queue was being reported to the reader as "no trading
                # record found for this wallet". The wallet in the report had a
                # record: six buys, two sells, tagged fresh by GMGN itself.
                try:
                    got, err = await asyncio.wait_for(
                        wallet_records(client, [leg["wallet"]]), timeout=60)
                    record = got.get(leg["wallet"])
                    if record:
                        store.put_gmgn(leg["wallet"], record)
                    else:
                        record_error = err        # None here means genuinely none
                except asyncio.TimeoutError:
                    record_error = "timed out"
                except Exception as e:
                    record_error = type(e).__name__

        # Identity, once the record is in hand. A whale that is also a KOL is a
        # different event from a whale nobody follows -- the entry becomes public
        # the moment they post it -- and it is exactly the tag not to miss on an
        # alert. Same pass the scanner uses, so "KOL" means one thing across the
        # bot: GMGN's own kol / top_followed / top_copytraded tags, wallets others
        # copy-trade, and public handles over ten thousand followers.
        subject = {"owner": leg["wallet"], "labels": labels, "reasons": reasons,
                   "gmgn": record}
        apply_trader_tags([subject])
        labels = subject["labels"]
        # The scanner carries reasons as {label, text} so its cards can group them;
        # the ones built above are plain strings. Flattened here rather than at the
        # render, so an alert never prints a dict at somebody.
        reasons = [r.get("text", "") if isinstance(r, dict) else str(r)
                   for r in subject["reasons"]]
        reasons = [r for r in reasons if r]

        # Is this really a first buy, or the tenth?
        #
        # The old test compared the wallet's position value against the buy: a
        # bigger position meant it held some already. That fails exactly when the
        # portfolio cannot be priced, because an unpriced wallet looks empty and
        # empty looks new -- which is how a wallet with nine hours of buying and
        # selling behind it was announced as a first buy, over and over.
        #
        # The token account's own signature history answers it outright: created by
        # the first buy, touched by every trade after.
        # Unless the tokens went to ANOTHER wallet (`flows.destination_buy`, the
        # $FTR report): the payer holds no account for this token, so the
        # account that received them is read, its count carried as the
        # RECIPIENT's (`recipientPriorTxs`), never as the payer's own.
        recipient = leg.get("recipient")
        prior = await token_history(recipient or leg["wallet"], leg["mint"], leg["ts"],
                                    slot=leg.get("slot"))

        # The history is not optional.
        #
        # Whether this is a first buy or the hundredth is the single most important
        # thing the card says, and it is the one thing that cannot be guessed from
        # anything else: an unpriced wallet looks empty, and empty looks new. When
        # the chain will not say, the honest output is no alert -- not a hedged
        # sentence, which is what shipped three times and read as a first buy each
        # time.
        #
        # The claim is released rather than kept, so the wallet's next buy is judged
        # from scratch instead of inheriting this failure.
        if prior is None:
            _release_claim(entry, leg["wallet"], cid)
            print(f"[watch] {leg['wallet'][:8]} on {entry.get('symbol')}: could not "
                  "read its history with this token, so not alerting")
            funnel("history_unread", leg["mint"])
            return None

        # Where the wallet actually stands on this token, when it has a history to
        # stand on. Read from the same transactions that produced the count, so it
        # costs one parse call and answers the question the count only raises.
        #
        # It has to come after that count. It used to sit fifty lines above, where
        # `prior` still held the previous alert record rather than the transaction
        # count -- and on this path that record is always None, because a wallet
        # with one goes to the top-up branch and never reaches here. So the guard
        # was never true, the call never ran, and the position panel had been
        # silently missing from every first-alert card since it was added. Nothing
        # failed; the block just rendered empty, which is the kind of bug that
        # survives because it looks like a design decision.
        position = None
        if (prior or "fresh" in labels) and not recipient:
            position = await token_position(leg["wallet"], leg["mint"], sol_price,
                                            snap.get("price"),
                                            slot=leg.get("slot"),
                                            read_wallet="fresh" in labels)

        held_before = None
        if prior and not recipient:
            sym = (entry.get("symbol") or "").strip().lower()
            for pos in (w.get("positions") or []):
                if sym and (pos.get("symbol") or "").strip().lower() == sym:
                    held_before = max(0.0, pos["usd"] - usd)
                    break

        # Every label has to be supported by the data going out with it.
        #
        # This call went missing: it was inserted into a block that a later edit
        # rewrote, and the rewrite took the call with it while leaving the function
        # behind. The unit test kept passing because it called the function
        # directly, so a guard that was never reached looked healthy for four
        # releases. There is now a test that asserts the CALL exists.
        # What a person asserted, added last so it survives the evidence check: the
        # evidence is that somebody recognised the wallet and put their name to it.
        if (f := flags.get(leg["wallet"])):
            lbl = flags.KINDS[f["kind"]]["label"]
            if lbl not in labels:
                labels.append(lbl)
            who = f.get("by") or "someone"
            reasons.append(f"flagged as {flags.KINDS[f['kind']]['name']} by {who}"
                           + (f" — {f['note']}" if f.get("note") else ""))

        labels, reasons = _supported(w, record, labels, reasons, position)
        if not labels:
            # Declined like the no-label path above, pending buys and all
            # (the 2026-10-21 watchlist audit): the buys held while this was
            # judged were kept here, and the sweep sent them as a top-up card
            # -- "NOTABLE" by the renderer's fallback -- for a wallet the
            # judge had just declined.
            rec = _owned(entry, leg["wallet"], cid)
            rec.update({"claimed": False, "labels": [],
                        "passAt": int(time.time())})
            _clear_window(rec)    # the held window goes with the verdict
            _save(force=False)
            print(f"[watch] {leg['wallet'][:8]}: nothing left after the evidence "
                  f"check, not alerting")
            funnel("evidence_removed_label", leg["mint"])
            return None

        # Logged with the inputs, so the next card that looks wrong can be checked
        # against what the code actually saw rather than guessed at from the card.
        print(f"[watch] {leg['wallet'][:8]} on {entry.get('symbol')}: "
              f"prior={prior} usdKnown={w.get('usdKnown')} "
              f"usdTotal={round(w.get('usdTotal') or 0)} record={bool(record)} "
              f"labels={labels}")

        rec = _owned(entry, leg["wallet"], cid)
        rec.update({"at": int(time.time()), "labels": labels, "claimed": False,
                    "lastNote": int(time.time()),
                    # How long it had been asleep, kept rather than recomputed.
                    # The label says a wallet was dormant; only the number says
                    # which of them was dormant longest, and it is expensive to
                    # work out again later -- the signature history it comes from
                    # falls out of cache in six hours, and by then the answer is
                    # gone. One integer at the moment it is known.
                    "gapSec": gap or 0, "wokeSec": woke or 0,
                    "buyUsd": round(usd) if sized else None, "buyTs": leg["ts"],
                    # What the alert actually said about this wallet, in the words
                    # it said it. The card that lists these afterwards was
                    # rebuilding a worse version of a sentence the bot had already
                    # written and thrown away -- and for anything alerted before
                    # the gap was kept, could not rebuild it at all.
                    "why": [r[:160] for r in reasons[:3]],
                    # Where the alerted buy's tokens went (`flows.destination_buy`).
                    "recipient": recipient})
        # Buys that arrived while this was being judged are kept, not discarded:
        # they are real top-ups and the sweep will report them together.
        _save(force=False)
        # What this card could not read, written down for the sweep to go back for
        # later. One dictionary write: the alert waits for nothing, and the answer
        # is in the cache before this wallet's next buy, which for these wallets is
        # usually minutes away.
        missing = ([] if w.get("usdKnown") else ["portfolio"]) +               (["record"] if record_error else [])
        if missing:
            # Guarded on its own: past the record above, a raise must not
            # turn an earned card into no card with the wallet marked alerted.
            try:
                repairs.note(leg["wallet"], missing, leg["mint"])
            except Exception as e:                           # noqa: BLE001
                print("[watch] repair not noted:", type(e).__name__)
        funnel("alert", leg["mint"])

        # Every field the card reads, named. Spreading the whole wallet in with
        # **w meant the payload's shape depended on whichever keys that dict
        # happened to carry, and which of them a literal before or after the spread
        # would win -- so a card could disagree with its own badge, claiming a
        # whale above "could not be priced", and nothing in the code said which
        # line was the lie. Named fields cannot drift apart like that.
        return {"kind": "major", "heldBefore": held_before,
                # The payer's own history, or None for a buy delivered elsewhere --
                # unknown, never "first buy" -- with the recipient's beside it.
                "priorTxs": None if recipient else prior,
                "recipient": recipient,
                "recipientPriorTxs": prior if recipient else None,
                # None, not zero, when neither what it paid nor what it bought
                # could be priced. The card prints the quantity in that case and
                # says the dollar size is unknown -- "Bought $0" about a real
                # purchase is the same class of lie as announcing a first buy
                # nobody verified.
                "labels": labels, "reasons": reasons,
                "buyUsd": usd if sized else None,
                "qty": leg.get("qty"), "mcap": mcap, "token": snap,
                "marketMisread": snap.get("misread"),
                "position": position,
                "mcapAtWatch": entry.get("mcapAtWatch"), "gmgn": record,
                "owner": leg["wallet"],
                "usdKnown": bool(w.get("usdKnown")),
                "usdTotal": w.get("usdTotal") or 0,
                "stableUsd": w.get("stableUsd"),
                "positionCount": w.get("positionCount") or 0,
                "positions": w.get("positions") or [],
                "solOnlyUsd": w.get("solOnlyUsd"),
                "priceError": w.get("priceError"),
                "firstTxTs": w.get("firstTxTs"), "lastTxTs": w.get("lastTxTs"),
                "dormantGapSec": gap, "wokeSec": woke,
                "txCount": w.get("txCount"), "recentTs": w.get("recentTs"),
                # Whether the history walk reached the wallet's FIRST
                # transaction: without it `firstTxTs` is only the oldest one
                # SEEN, and a big buy's card says "Age at least 1.9y", never
                # an age the walk did not reach (owner, 2026-10-21).
                "txCountExact": w.get("txCountExact"),
                # Carried so the dormancy assessment can tell "we read the history
                # and it was quiet" from "we could not read the history". Without
                # it an unreadable wallet looks like a silent one, which is the
                # single worst way to be wrong about dormancy.
                "historyUnknown": bool(w.get("historyUnknown")),
                # Carried so the card can tell "this wallet has no record" from "I
                # could not read its record" -- the second was being printed as the
                # first, which is an assertion about a wallet nobody checked.
                "gmgnError": record_error,
                "symbol": entry.get("symbol"), "mint": leg["mint"], "sig": leg["sig"],
                "ts": leg["ts"]}
    except _ClaimLost:
        # Outlived its claim (CLAIM_TTL): the wallet was released or
        # re-claimed meanwhile, and a verdict written now would land on
        # someone else's claim or send a second card.
        funnel("claim_lost", leg["mint"])
        print(f"[watch] {leg['wallet'][:8]} on {entry.get('symbol')}: "
              "judging outlived its claim; not alerting")
        return None
    except Exception as e:                                   # noqa: BLE001
        _release_claim(entry, leg["wallet"], cid)
        funnel("judge_error", leg["mint"])
        print(f"[watch] {leg['wallet'][:8]} on {entry.get('symbol')}: "
              f"judging raised {type(e).__name__}; claim released, "
              "not alerting")
        return None
    except BaseException:
        # Cancelled part-way (a shutdown, a caller's timeout): released, so
        # the wallet's next buy is judged rather than held, and the
        # cancellation goes on -- swallowing it would hang whoever asked.
        _release_claim(entry, leg["wallet"], cid)
        funnel("judge_cancelled", leg["mint"])
        raise

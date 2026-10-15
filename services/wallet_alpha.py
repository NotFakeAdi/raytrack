"""The wallet-first loop: a tracked wallet trades, and a token gets watched.

Specification sections 6, 7, 10 and 11. `docs/RAYTRACK_OBJECTIVE.md` is what
this implements, and the sentence that matters most is this one:

    The new wallet-first system must NOT depend on /watch existing first.

A tracked wallet buying an unknown contract is the NORMAL case. Everything
here is built so that case needs no prior setup: no watch, no watchlist
entry, nobody having scanned anything.

WHERE THIS SITS. `data/repo.ingest_trade` is the one place a trade becomes
durable, and it already applies a trade to its position ONLY when the row was
new -- so hanging this off the same test gives redelivery protection for
free, and Helius redelivers. It is reached through a hook (`repo.on_trade`)
rather than an import, because `data/` must not import `services/`; the same
arrangement `audit.command.stored_record` uses, for the same reason.

WHAT THIS DOES NOT DO. It does not send anything. It returns what it
observed and leaves delivery to the notification layer, because section 31
requires exactly one delivery owner per category and a service that both
decides and sends cannot be given one.
"""
from __future__ import annotations

import time

from data import universe as U

#: Section 11 -- the judges' verdicts are CONTEXT on a watch, never a second
#: watch system. Stored against the participation row as it was AT THE TIME,
#: because "this wallet was dormant when it bought" stops being checkable the
#: moment the wallet trades again.
CONTEXT_TAGS = ("whale", "dormant", "fresh", "smart_money")


def _now() -> int:
    return int(time.time())


def observe_trade(trade, *, market: dict | None = None,
                  tags: list | None = None) -> dict:
    """One trade by a wallet that may or may not be tracked.

    Returns what happened, for the caller to decide about. Never raises: it
    is called from the durable-write path, and an exception here would cost
    a trade that had already been recorded.

    The return shape is deliberately a decision and not a message:

        {"tracked": bool, "watch_id": int|None, "opened": bool,
         "wallets_on_token": int, "tracked_capital_usd": float|None,
         "milestone": str|None}

    `opened` distinguishes the first tracked wallet in a token from the
    fifth. Section 10 wants those to read differently -- one is a discovery,
    the other is a crowd -- and only the caller knows which card it is
    building.
    """
    out = {"tracked": False, "watch_id": None, "opened": False,
           "wallets_on_token": 0, "tracked_capital_usd": None,
           "milestone": None}
    try:
        wallet = getattr(trade, "wallet", None)
        token = getattr(trade, "token", None)
        # The token decides (`audit.chains.chain_for`): a trade handed over
        # without a chain must not open a Solana token watch for an 0x token.
        from audit.chains import chain_for
        chain = chain_for(token, getattr(trade, "chain", None))
        side = (getattr(trade, "side", None) or "buy").lower()
        if not (wallet and token):
            return out
        if not U.is_tracked(chain, wallet):
            return out
        out["tracked"] = True
        U.mark_observed(chain, wallet, getattr(trade, "ts", None))

        m = market or {}
        # A SELL by a tracked wallet is recorded against an existing watch
        # and never opens one. "A wallet sold something" is not a reason to
        # start watching a token -- it is close to the opposite -- and
        # opening a watch on every exit would fill the watchlist with tokens
        # the product has just been told to lose interest in.
        existing = U.get_watch(chain, token)
        if side != "buy" and not existing:
            return out

        watch_id = existing["id"] if existing else None
        if side == "buy":
            before = existing
            watch_id = U.open_watch(
                chain, token, reason=U.TRACKED_WALLET_BUY,
                symbol=m.get("symbol"), first_wallet=wallet,
                mc=m.get("mcap"), liquidity=m.get("liquidity"),
                holders=m.get("holders"), dex=m.get("dex"),
                pool=m.get("pool"), token_age_sec=m.get("age_sec"))
            out["opened"] = before is None
        if not watch_id:
            return out
        out["watch_id"] = int(watch_id)

        U.join_watch(watch_id, chain, token, wallet, side=side,
                     usd=getattr(trade, "usd", None), mc=m.get("mcap"),
                     ts=getattr(trade, "ts", None),
                     tags=[t for t in (tags or []) if t in CONTEXT_TAGS])
        if m.get("mcap") is not None:
            moved = U.update_market(
                watch_id, mc=m.get("mcap"), liquidity=m.get("liquidity"),
                holders=m.get("holders"), volume_24h=m.get("volume24h"))
            out["milestone"] = moved.get("new_milestone")

        w = U.get_watch(chain, token) or {}
        out["wallets_on_token"] = w.get("tracked_wallets") or 0
        out["tracked_capital_usd"] = w.get("tracked_capital_usd")
        if not out["opened"]:
            U.note_watch(int(watch_id), "wallet_joined",
                         f"{side} by a tracked wallet")
        return out
    except Exception as e:                                   # noqa: BLE001
        # Swallowed on purpose, and reported. This runs inside the durable
        # write path; a raise here would cost a trade that is already safely
        # recorded, to save a watch that can be rebuilt on the next trade.
        print("[wallet_alpha]", type(e).__name__, str(e)[:120])
        return out


def watch_manually(chain: str, token: str, *, symbol=None, chat_id=None,
                   seconds: int | None = None, market: dict | None = None):
    """`/watch CA`, through the same Token Watch system (section 12).

    Enhanced, not replaced. A manual watch is a watch with reason
    MANUAL_WATCH; everything downstream -- tracked-wallet participation,
    milestones, market updates, the detail page -- is identical, which is the
    whole point of section 12. A token already watched because a wallet
    bought it keeps its original reason and its baseline.
    """
    m = market or {}
    return U.open_watch(
        chain, token, reason=U.MANUAL_WATCH, symbol=symbol or m.get("symbol"),
        seconds=seconds or U.DEFAULT_WATCH_SECONDS, chat_id=chat_id,
        mc=m.get("mcap"), liquidity=m.get("liquidity"),
        holders=m.get("holders"), dex=m.get("dex"), pool=m.get("pool"),
        token_age_sec=m.get("age_sec"))


def describe(chain: str, token: str) -> dict:
    """Everything the product knows about a watched token.

    One composed read for `/scan`, the token detail page and the alert
    builder, so all three describe the token the same way. Section 81: one
    canonical definition, a compact rendering in Telegram and a detailed one
    on the dashboard -- never two implementations that drift.
    """
    w = U.get_watch(chain, token)
    if not w:
        return {"watched": False}
    wallets = U.watch_wallets(chain, token)
    base, latest = w.get("first_mc"), w.get("latest_mc")
    multiple = (latest / base) if (base and latest and base > 0) else None
    peak = w.get("peak_mc")
    return {
        "watched": True,
        "watch": w,
        "reason": w.get("reason"),
        "status": w.get("status"),
        "multiple": multiple,
        "peak_multiple": (peak / base) if (base and peak and base > 0)
        else None,
        "milestone": w.get("milestone"),
        "tracked_wallets": w.get("tracked_wallets") or 0,
        # Section 26: linked participants count once. One batched read over
        # every participant; `crowd` never raises and claims nothing when
        # the operator table cannot be read.
        "crowd": _crowd(chain, wallets),
        "tracked_capital_usd": w.get("tracked_capital_usd"),
        "wallets": wallets,
        # Section 11: the judges' verdicts, counted, as context.
        "context": _context_counts(wallets),
        "expires_at": w.get("expires_at"),
        "history": U.watch_history(int(w["id"]), limit=20),
    }


def _crowd(chain: str, wallets: list[dict]) -> dict:
    """The participants as independent entities (`token_intel.crowd`)."""
    try:
        from services import token_intel as TI
        cr = TI.crowd(chain, [r.get("wallet") for r in wallets or []])
        return {**cr, "words": TI.crowd_words(cr, "tracked wallet")}
    except Exception as e:                                   # noqa: BLE001
        print("[wallet_alpha crowd]", type(e).__name__, str(e)[:100])
        return None


def _context_counts(wallets: list[dict]) -> dict:
    """How many of the participants each judge flagged, and as what."""
    from data import engine
    out = {t: 0 for t in CONTEXT_TAGS}
    for row in wallets or []:
        for tag in engine.decode(row.get("tags")) or []:
            if tag in out:
                out[tag] += 1
    return out


def install() -> None:
    """Hook this into the durable write path.

    Called once at startup. Set rather than imported, so `data/` keeps
    importing nothing from `services/` and the store still works with this
    module deleted -- the additive guarantee the whole package rests on.
    """
    from data import repo
    repo.on_trade = observe_trade

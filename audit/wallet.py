"""One wallet, on its own — /walletcheck.

The scanner answers "who holds this token". This answers "who is this", which was
otherwise only reachable by scanning a token the wallet happened to hold and
hunting for it in the list.

Everything here is free. Net worth and current holdings come from Helius, which
prices every fungible position in one call. Average hold, win rate and the
outcome spread come from GMGN's wallet_stats. Top wins and losses are derived
from wallet_activity, which carries the buy cost and the sale proceeds on each
trade — that is the only route to per-token profit without a signed request, and
signed requests need the private key that wallet_holdings would demand.

Cost: two Helius calls, one GMGN stats call, and a page or two of activity.
"""
import asyncio
import os
import time

import httpx

from . import store
from .classify import apply_trader_tags, normalise_params
from .gmgn import configured as gmgn_configured
from .gmgn import wallet_records
from .helius import Helius
from .rating import rate_holder
from .solana import SolanaAdapter

# Two pages. Each is a throttled GMGN call, and the wins and losses this yields
# are explicitly "recent" rather than all-time — pulling a wallet's entire
# history would be dozens of calls against a tier that bans on overuse.
ACTIVITY_PAGES = 2
ACTIVITY_LIMIT = 100


async def _recent_trades(client: httpx.AsyncClient, address: str) -> list[dict]:
    """Per-token realised profit from recent sells.

    Each sell carries what the tokens cost and what they sold for, so the
    difference is realised profit on that trade. Grouped by token, because "you
    lost $2,800 on REXLER" is a fact someone can act on and forty individual
    sells are not.
    """
    import uuid

    if not gmgn_configured():
        return []

    acts: list[dict] = []
    cursor = None
    for _ in range(ACTIVITY_PAGES):
        params = {
            "chain": "sol", "wallet_address": address, "limit": ACTIVITY_LIMIT,
            "timestamp": int(time.time()), "client_id": str(uuid.uuid4()),
        }
        if cursor:
            params["cursor"] = cursor
        try:
            r = await client.get(
                "https://openapi.gmgn.ai/v1/user/wallet_activity", params=params,
                headers={"X-APIKEY": os.getenv("GMGN_API_KEY", ""), "User-Agent": "raytrack"},
                timeout=15)
            if r.status_code != 200:
                break
            data = (r.json() or {}).get("data") or {}
        except Exception:
            break
        acts += data.get("activities") or []
        cursor = data.get("next")
        if not cursor:
            break
        await asyncio.sleep(2)  # the same throttle every GMGN call respects

    by_token: dict[str, dict] = {}
    for a in acts:
        if a.get("event_type") != "sell":
            continue
        tok = a.get("token") or {}
        sym = tok.get("symbol") or (tok.get("address") or "?")[:4]
        try:
            pnl = float(a.get("cost_usd") or 0) - float(a.get("buy_cost_usd") or 0)
        except (TypeError, ValueError):
            continue
        e = by_token.setdefault(sym, {"symbol": sym, "address": tok.get("address"),
                                      "pnl": 0.0, "sells": 0})
        e["pnl"] += pnl
        e["sells"] += 1

    return sorted(by_token.values(), key=lambda e: e["pnl"], reverse=True)


def trader_style(gmgn: dict | None, wallet: dict) -> tuple[str, str]:
    """What kind of trader this is, and why.

    Hold time is the clearest single tell and the one people actually mean by
    "is this a bot". A tag beats it when there is one: an arbitrageur holding for
    minutes and a scalper holding for minutes are the same number and completely
    different wallets.
    """
    tags = [str(t).lower() for t in ((gmgn or {}).get("tags") or [])]
    if any(t in tags for t in ("sandwich_bot", "mev_bot", "arbitrager")):
        return "Bot", "tagged as an MEV, sandwich or arbitrage wallet"

    # Throughput outranks hold time. A wallet pushing hundreds of transactions a
    # day is automated whatever its average hold says -- one that dusts or funds
    # thousands of addresses can still average fifteen hours and read as a "day
    # trader", which is exactly wrong. Safe to state even off a capped scan: the
    # count is a floor and the window is real, so the rate is a lower bound.
    rate = _per_day(wallet)
    if rate and rate >= 200:
        return "Bot", (f"at least {round(rate):,} transactions a day"
                       + (" — mass transfers, not trading"
                          if (wallet.get("positionCount") or 0) <= 3 else ""))

    hold = (gmgn or {}).get("avgHoldSec")
    if not hold:
        # No hold time. Transaction count against wallet age is a blunt
        # substitute, and only worth stating when it is extreme.
        if rate and rate >= 100:
            return "Bot", f"about {round(rate):,} transactions a day"
        return "Unknown", "not enough history to tell"

    if hold < 900:
        return "Bot or sniper", f"holds for {_dur(hold)} on average"
    if hold < 3 * 3600:
        return "Scalper", f"holds for {_dur(hold)} on average"
    if hold < 24 * 3600:
        return "Day trader", f"holds for {_dur(hold)} on average"
    if hold < 7 * 86400:
        return "Swing trader", f"holds for {_dur(hold)} on average"
    return "Holder", f"holds for {_dur(hold)} on average"


def _per_day(wallet: dict) -> float | None:
    """Transactions per day over the window actually observed.

    Deliberately not txCount / wallet age: when the signature scan is capped the
    count is a floor and the age is wrong, and dividing one by the other gives a
    number that is wrong in both directions. First-seen to last-seen is a window
    that really was covered, so the rate is a genuine lower bound.
    """
    span = (wallet.get("lastTxTs") or 0) - (wallet.get("firstTxTs") or 0)
    if span < 3600 or not wallet.get("txCount"):
        return None
    return wallet["txCount"] / (span / 86400)


def _dur(sec) -> str:
    s = float(sec or 0)
    if s >= 86400:
        return f"{s / 86400:.0f} days" if s >= 172800 else "a day"
    if s >= 3600:
        return f"{s / 3600:.0f} hours"
    return f"{max(1, round(s / 60))} minutes"


async def check_wallet(address: str, on_progress=None) -> dict:
    progress = on_progress or (lambda **_: None)
    params = normalise_params({})
    started = time.time()

    async with Helius(os.getenv("HELIUS_API_KEY", "")) as h, httpx.AsyncClient() as web:
        sol = SolanaAdapter(h)

        progress(stage="Reading the wallet")
        # The same cache the scanner fills, so a wallet checked here is warm for
        # the next scan that contains it, and the other way round.
        w = store.get_wallet(address)
        if not w:
            w = await sol.enrich(address)
            store.put_wallet(w)
        if "usdKnown" not in w:
            w.update(await sol.portfolio(address))
            store.put_wallet(w)

        gmgn = store.get_gmgn(address)
        gmgn_status = None if gmgn_configured() else "no key"
        if not gmgn and gmgn_configured():
            progress(stage="Looking up the trading record")
            try:
                records, gmgn_status = await wallet_records(web, [address])
                gmgn = records.get(address)
                if gmgn:
                    store.put_gmgn(address, gmgn)
            except Exception:
                gmgn_status = "unreachable"

        progress(stage="Reading recent trades")
        trades = await _recent_trades(web, address)

        # Shaped like a holder so the rating and the tag pass work unchanged.
        # There is no token position here, so the fields describing one are None
        # and the rating falls through to age, spread, stables and the record.
        subject = {
            "owner": address, "labels": [], "reasons": [],
            "firstTxTs": w.get("firstTxTs") or 0, "lastTxTs": w.get("lastTxTs") or 0,
            "txCount": w.get("txCount") or 0, "txCountExact": w.get("txCountExact") is not False,
            "usdKnown": w.get("usdKnown") is True, "usdTotal": w.get("usdTotal") or 0,
            "stableUsd": w.get("stableUsd") or 0, "positionCount": w.get("positionCount") or 0,
            "positions": w.get("positions") or [], "positionUsd": None, "buys": None,
            "gmgn": gmgn,
        }
        apply_trader_tags([subject])
        style, why = trader_style(gmgn, subject)

        return {
            "address": address,
            "elapsed": round(time.time() - started),
            "apiCalls": h.calls,
            "gmgnStatus": gmgn_status,
            "style": style,
            "styleWhy": why,
            "labels": subject["labels"],
            "firstTxTs": subject["firstTxTs"],
            "lastTxTs": subject["lastTxTs"],
            "txCount": subject["txCount"],
            "txExact": subject["txCountExact"],
            "usdKnown": subject["usdKnown"],
            "usdTotal": round(subject["usdTotal"]),
            "stableUsd": round(subject["stableUsd"]),
            "positionCount": subject["positionCount"],
            "positions": [{"symbol": p["symbol"], "usd": round(p["usd"])}
                          for p in subject["positions"]],
            "wins": [t for t in trades if t["pnl"] > 0][:5],
            "losses": [t for t in trades if t["pnl"] < 0][-5:][::-1],
            "tradesSeen": len(trades),
            "gmgn": gmgn,
            "rating": rate_holder(subject, record=None, params=params, gmgn=gmgn),
        }

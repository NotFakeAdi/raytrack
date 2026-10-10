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
from . import evm_record as _rec
from .evm import _when as _when_iso
from .classify import apply_trader_tags, classify_all, normalise_params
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

# GMGN labels that mean automation and nothing else. Deliberately short.
#
# "arbitrager" used to be in here and was responsible for every bot call in a
# 40-wallet sample -- none of the heuristics below fired once. Arbitrage is a
# strategy, not a statement about who is pressing the button, and GMGN applies
# the tag broadly. It is now reported as what it is rather than promoted to a
# verdict about automation.
BOT_TAGS = {"sandwich_bot", "mev_bot", "bot", "sniper_bot"}
STRATEGY_TAGS = {"arbitrager": "Arbitrage trader"}

# Transactions a day past which a wallet is not being driven by hand. Named
# "high frequency" rather than "bot" deliberately: speed is not intent, and the
# old 200/day bot threshold was labelling ordinary busy traders as machines.
HIGH_FREQUENCY = 200

# Tokens needed before a buy-once-sell-once run counts as a cycle rather than a
# coincidence.
MIN_CYCLE_TOKENS = 8


async def _recent_trades(client: httpx.AsyncClient, address: str) -> tuple[list[dict], dict]:
    """Per-token realised profit from recent sells.

    Each sell carries what the tokens cost and what they sold for, so the
    difference is realised profit on that trade. Grouped by token, because "you
    lost $2,800 on REXLER" is a fact someone can act on and forty individual
    sells are not.
    """
    import uuid

    # A read that never happened says so (`read` False and why), apart from
    # a read that answered with no sells. Both used to come back as
    # ([], {"known": False}) and the card printed "No closed trades in the
    # recent activity read" for a wallet whose activity nobody read.
    if not gmgn_configured():
        return [], {"known": False, "read": False, "why": "no GMGN key"}

    acts: list[dict] = []
    cursor = None
    for page in range(ACTIVITY_PAGES):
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
                if page == 0:
                    return [], {"known": False, "read": False,
                                "why": "GMGN refused the activity read "
                                       f"(HTTP {r.status_code})"}
                break
            data = (r.json() or {}).get("data") or {}
        except Exception as e:
            if page == 0:
                return [], {"known": False, "read": False,
                            "why": "GMGN's activity read failed "
                                   f"({type(e).__name__})"}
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

    return sorted(by_token.values(), key=lambda e: e["pnl"], reverse=True), _cycle(acts)


def _cycle(acts: list[dict]) -> dict:
    """Does this wallet average into positions, or does it run a cycle?

    The distinction people actually mean by "bot" is not speed, it is shape. A
    person builds a position — two, three, five buys into the same token as it
    moves, then scales out. An automated wallet buys once, sells once, moves to
    the next token, and repeats without ever adding to anything.

    So count buys per token rather than transactions per day. One buy per token
    across a run of tokens is a cycle; anything above that is someone averaging
    in, which is the one thing the cycle never does.
    """
    buys: dict[str, int] = {}
    sells: dict[str, int] = {}
    for a in acts:
        tok = (a.get("token") or {}).get("address") or (a.get("token") or {}).get("symbol")
        if not tok:
            continue
        if a.get("event_type") == "buy":
            buys[tok] = buys.get(tok, 0) + 1
        elif a.get("event_type") == "sell":
            sells[tok] = sells.get(tok, 0) + 1

    bought = len(buys)
    nbuys, nsells = sum(buys.values()), sum(sells.values())
    # The sample is two pages of activity, so a wallet spread across many tokens
    # shows about one event per token no matter how it trades -- and "one buy per
    # token" is exactly what the cycle test looks for. Without enough depth per
    # token to have SEEN a repeat, the absence of repeats means nothing.
    deep_enough = bought and (nbuys + nsells) >= 3 * bought
    if bought < MIN_CYCLE_TOKENS or not deep_enough:
        # Too few tokens to call it a pattern. Three tokens bought once each is
        # three trades, not a machine.
        return {"known": False, "tokens": bought, "buys": nbuys, "sells": nsells}

    per_token = nbuys / bought
    repeated = sum(1 for n in buys.values() if n > 1)
    return {
        "known": True,
        "tokens": bought,
        "buys": nbuys,
        "sells": nsells,
        "buysPerToken": per_token,
        # Share of tokens it added to at least once. A wallet that averages into
        # even a third of its positions is making decisions about them.
        "dcaShare": repeated / bought,
        "dca": repeated / bought >= 0.25,
        "cycling": per_token <= 1.15 and repeated / bought < 0.1,
        "sampleDepth": round((nbuys + nsells) / bought, 1),
    }


def trader_style(gmgn: dict | None, wallet: dict, cycle: dict | None = None) -> tuple[str, str]:
    """What kind of trader this is, and why.

    Ordered by how much the evidence is worth. A GMGN flag is somebody else's
    finished analysis and beats anything inferred here. Below that, the shape of
    the trading beats its speed: buying once and selling once across dozens of
    tokens is mechanical whatever the clock says, and a fast wallet that
    averages into its positions is a fast human.

    Speed alone now says "high-frequency trader" rather than "bot". It was
    calling ordinary busy wallets bots, which is a claim about intent that
    transaction count cannot support on its own.
    """
    tags = [str(t).lower() for t in ((gmgn or {}).get("tags") or [])]
    flagged = [t for t in tags if t in BOT_TAGS or t.endswith("_bot")]
    if flagged:
        return "Bot", f"GMGN flags it as {', '.join(sorted(flagged)).replace('_', ' ')}"
    for tag, name in STRATEGY_TAGS.items():
        if tag in tags:
            return name, "GMGN tags it as an arbitrageur — a strategy, not necessarily a bot"

    c = cycle or {}
    hold = (gmgn or {}).get("avgHoldSec")

    # The pattern the user described: buy, sell, repeat, never adding to a
    # position. Only claimed with enough tokens behind it to be a pattern.
    if c.get("known") and c.get("cycling"):
        # Hedged, because this is inferred and the thing it infers is contested.
        # A disciplined human running one-in-one-out across dozens of tokens
        # produces the same trace, and there is nothing on chain that separates
        # them. "Likely" is the honest strength of this claim.
        return "Likely bot", (f"buys once and sells once across {c['tokens']} tokens, "
                              "never averaging in — a repeating cycle")

    rate = _per_day(wallet)
    fast = rate and rate >= HIGH_FREQUENCY

    if fast and (wallet.get("positionCount") or 0) <= 3 and not c.get("known"):
        # Thousands of transactions, nothing held, and no trading behind them:
        # this is a wallet moving funds around rather than taking positions.
        return "Likely distributor", (f"at least {round(rate):,} transactions a day "
                                      "with almost nothing held — transfers, not trading")
    if fast:
        # Not "bot". Fast humans exist, and nothing in a transaction count tells
        # the two apart -- so this says what was measured and stops there.
        return "High-frequency trader", (f"at least {round(rate):,} transactions a day"
                                         + (", and averages into positions" if c.get("dca") else ""))

    if not hold:
        if rate and rate >= HIGH_FREQUENCY / 2:
            return "High-frequency trader", f"about {round(rate):,} transactions a day"
        return "Unknown", "not enough history to tell"

    # Hold time, with the cycle test as the tie-break at the fast end: a sniper
    # who averages in is a sniper, one who never does is running a script.
    if hold < 900:
        return ("Sniper", f"in and out inside {_dur(hold)} on average")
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

    async with Helius(os.getenv("HELIUS_API_KEY", "")) as h, httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=8.0),
            transport=httpx.AsyncHTTPTransport(retries=2)) as web:
        sol = SolanaAdapter(h)

        progress(stage="Reading the wallet")
        # Four independent lookups: the wallet's history and its holdings from
        # Helius, its record and its recent trades from GMGN. None of them
        # needs any of the others, and running them one after another was most
        # of the thirteen seconds this used to take -- the two services were
        # each idle while the other was being waited on.
        #
        # The store is the same cache the scanner fills, so a wallet checked
        # here is warm for the next scan containing it, and the other way
        # round.
        cached = store.get_wallet(address)
        gmgn = store.get_gmgn(address)
        gmgn_status = None if gmgn_configured() else "no key"

        async def history():
            return cached if cached else await sol.enrich(address)

        async def holdings():
            if cached and "usdKnown" in cached:
                return None
            return await sol.portfolio(address)

        async def record():
            if gmgn or not gmgn_configured():
                return gmgn, gmgn_status
            progress(stage="Looking up the trading record")
            try:
                records, status = await wallet_records(web, [address])
                return records.get(address), status
            except Exception:
                return None, "unreachable"

        progress(stage="Reading recent trades")
        got_hist, got_hold, got_rec, got_trades = await asyncio.gather(
            history(), holdings(), record(), _recent_trades(web, address),
            return_exceptions=True)

        w = got_hist if isinstance(got_hist, dict) else (cached or {"owner": address})
        # The history read raised and nothing was cached: the wallet's age,
        # last activity and transaction count were never read. The subject
        # keeps its 0 defaults (the rating's arithmetic expects numbers); the
        # REPORT says None and why, or the card printed "Transactions 0" --
        # a failed read worded as an exact count.
        misses: dict = {}
        hist_failed = not isinstance(got_hist, dict) and not cached
        if hist_failed:
            misses["history"] = (f"{type(got_hist).__name__}: "
                                 f"{str(got_hist)[:90]}")
        if isinstance(got_hold, dict):
            w.update(got_hold)

        # The index would not answer. The chain still will, and one getBalance
        # is a definite number: /walletcheck used to print "could not be
        # priced" at somebody who had explicitly asked how much a wallet was
        # worth, when the answer was sitting one cheap call away.
        if not w.get("usdKnown"):
            try:
                import enrich as _enrich
                lam, px = await asyncio.gather(h.get_balance(address),
                                               _enrich.sol_price(web))
                if lam is not None and px:
                    w["solOnlyUsd"] = lam / 1e9 * px
            except Exception:
                pass

        store.put_wallet(w)

        if isinstance(got_rec, tuple):
            fetched, gmgn_status = got_rec
            if fetched and not gmgn:
                store.put_gmgn(address, fetched)
            gmgn = fetched or gmgn
        trades, cycle = (got_trades if isinstance(got_trades, tuple)
                         else ([], {"known": False, "read": False,
                                    "why": "the activity read failed "
                                           f"({type(got_trades).__name__})"}))
        trades_read = cycle.get("read") is not False

        # Shaped like a holder so the rating and the tag pass work unchanged.
        # There is no token position here, so the fields describing one are None
        # and the rating falls through to age, spread, stables and the record.
        subject = {
            "owner": address, "labels": [], "reasons": [],
            "firstTxTs": w.get("firstTxTs") or 0, "lastTxTs": w.get("lastTxTs") or 0,
            "txCount": w.get("txCount") or 0, "txCountExact": w.get("txCountExact") is not False,
            "usdKnown": w.get("usdKnown") is True, "usdTotal": w.get("usdTotal") or 0,
            "solOnlyUsd": w.get("solOnlyUsd"), "priceError": w.get("priceError"),
            "stableUsd": w.get("stableUsd") or 0, "positionCount": w.get("positionCount") or 0,
            "positions": w.get("positions") or [], "positionUsd": None, "buys": None,
            "gmgn": gmgn,
        }
        apply_trader_tags([subject])
        style, why = trader_style(gmgn, subject, cycle)

        return {
            "address": address,
            # Stamped, like the EVM report has been. Absent, every reader fell
            # back to chains.DEFAULT -- which IS Solana, so the links happened
            # to come out right and nothing looked wrong. That is the shape of
            # the bug this file keeps hitting: a default that is correct today
            # and silently wrong the moment a second chain reaches the same
            # renderer. The two wallet paths now describe themselves the same
            # way rather than one of them relying on the fallback.
            "chain": "solana",
            "elapsed": round(time.time() - started),
            "apiCalls": h.calls,
            "gmgnStatus": gmgn_status,
            "misses": misses,
            "style": style,
            "styleWhy": why,
            "labels": subject["labels"],
            "firstTxTs": None if hist_failed else subject["firstTxTs"],
            "lastTxTs": None if hist_failed else subject["lastTxTs"],
            "txCount": None if hist_failed else subject["txCount"],
            "txExact": None if hist_failed else subject["txCountExact"],
            "usdKnown": subject["usdKnown"],
            "usdTotal": round(subject["usdTotal"]),
            # Carried so the card can print a floor rather than a shrug.
            "solOnlyUsd": subject.get("solOnlyUsd"),
            "priceError": subject.get("priceError"),
            "stableUsd": round(subject["stableUsd"]),
            "positionCount": subject["positionCount"],
            "positions": [{"symbol": p["symbol"], "usd": round(p["usd"])}
                          for p in subject["positions"]],
            "wins": [t for t in trades if t["pnl"] > 0][:5],
            "losses": [t for t in trades if t["pnl"] < 0][-5:][::-1],
            # None when the activity was never read (no key, the first page
            # refused or failed), with the reason: the card tells that apart
            # from a read that answered with no sells.
            "tradesSeen": len(trades) if trades_read else None,
            "tradesWhy": None if trades_read else cycle.get("why"),
            "cycle": cycle,
            "gmgn": gmgn,
            "rating": rate_holder(subject, record=None, params=params, gmgn=gmgn),
        }


async def check_wallet_evm(address: str, chain, on_progress=None) -> dict:
    """/walletcheck on an EVM chain, in the shape the same card renders.

    Two reads and no trading record. GMGN covers Solana only, so `gmgn` is None
    and `gmgnStatus` says which -- the card already tells "not on this chain"
    apart from "the lookup failed", because the Base alerts needed that
    distinction first.

    The priced read is the slow one, thirty seconds against a wallet carrying
    thousands of airdrops, and it is used HERE where /walletcheck already shows
    a "reading" message and somebody is waiting. The alert path still takes the
    one-call floor. That split is the whole reason portfolio_priced exists as a
    separate method.

    Wins, losses and the trade cycle are absent rather than zero: nothing free
    reconstructs an EVM wallet's realised P&L, and an empty list rendered as
    "no winning trades" would be a finding about a wallet nobody examined.
    """
    import httpx as _httpx

    from . import evm as _evm

    progress = on_progress or (lambda **_: None)
    params = normalise_params({})
    started = time.time()

    async with _httpx.AsyncClient(
            timeout=_httpx.Timeout(60.0, connect=10.0),
            transport=_httpx.AsyncHTTPTransport(retries=2)) as web:
        x = _evm.EvmChain(web, chain)

        progress(stage=f"Reading the wallet on {chain.name}")
        history, priced, moves, coin = await asyncio.gather(
            x.enrich(address), x.portfolio_priced(address),
            x.transfers(address, since=int(time.time()) - _rec.WINDOW),
            x.coin_price(),
            return_exceptions=True)

        # Why each read failed, per read, rather than one shrug for the card.
        # Asked for after a card came back with most of its values empty and no
        # way to tell which service had refused, which had answered with
        # nothing, and which was never going to work on this chain.
        misses: dict = {}

        def _took(name, value, default):
            if isinstance(value, BaseException):
                misses[name] = f"{type(value).__name__}: {str(value)[:90]}"
                print(f"[{chain.key} walletcheck] {address[:10]} {name}: "
                      f"{type(value).__name__} {str(value)[:90]}")
                return default
            return value

        history = _took("history", history, {}) or {}
        # The history read RAISED (nothing came back at all, not even the
        # nonce): every activity figure is unread. They used to default to
        # txCount 0 with txCountExact True, and the card printed
        # "Transactions 0" as an exact count. A `historyUnknown` answer is
        # different and keeps its txCount: that is the chain nonce from
        # eth_getTransactionCount, a real exact count.
        history_raised = "history" in misses and not history
        priced = _took("worth", priced, {}) or {}
        moves = _took("transfers", moves, []) or []
        coin = _took("coin price", coin, None)

        if history.get("historyUnknown"):
            misses["history"] = (
                "the explorer's history page failed"
                if history.get("historyFailed") else
                "the explorer returned transactions with no timestamps on them")
        elif history and not history.get("firstTxTs") \
                and max(len(history.get("recentTs") or []),
                        int(history.get("txCount") or 0)) >= 50:
            # Not a failure, and worth saying which. The explorer pages fifty
            # transactions at a time and enrich only claims an age when the
            # page it read was NOT full -- otherwise the oldest row it saw is
            # just where it stopped looking, and dating a wallet from that
            # turns a two-year-old wallet into a fresh one. Only a FULL page
            # says that: a failed page or a wallet that has sent nothing
            # read "more than one page of history" too.
            misses["age"] = ("the wallet has more than one page of history, so "
                             "its first transaction was not read back")
        if priced.get("priceError"):
            misses["worth"] = f"the explorer would not price it: {priced['priceError']}"

        # The cross-token record, rebuilt from the chain rather than asked of a
        # service that does not cover it.
        for m in moves:
            m["_ts"] = _when_iso(m.get("timestamp"))
        record, why_no_record = _rec.build(moves, address, chain, coin)
        if why_no_record:
            misses["record"] = why_no_record
            print(f"[{chain.key} walletcheck] {address[:10]} record: {why_no_record}")

        subject = {
            "owner": address,
            "firstTxTs": history.get("firstTxTs") or 0,
            "lastTxTs": history.get("lastTxTs") or 0,
            "txCount": history.get("txCount") or 0,
            "txCountExact": history.get("txCountExact") is not False,
            "usdKnown": bool(priced.get("usdKnown")),
            "usdTotal": float(priced.get("usdTotal") or 0),
            "stableUsd": 0.0,
            "positionCount": int(priced.get("positionCount") or 0),
            "positions": priced.get("positions") or [],
            "solOnlyUsd": priced.get("solOnlyUsd"),
            # The token half of a portfolio whose native half would not read.
            # Without it the card falls all the way back to "could not be
            # priced" for a wallet whose holdings are sitting in `positions`
            # right underneath the sentence.
            "pricedTokensUsd": priced.get("pricedTokensUsd"),
            "unpricedCount": priced.get("unpricedCount") or 0,
            "nativeSymbol": chain.native,
            "priceError": priced.get("priceError"),
            "labels": [],
            "reasons": [],
            "entryTs": 0,
            "entrySlot": 0,
            "nativeSol": 0.0,
            "pctSupply": 0.0,
            "pctCirculating": 0.0,
            "amount": 0,
        }
        classify_all([subject], {"launchTs": 0, "launchSlot": 0, "deployer": None},
                     params)

        return {
            "address": address,
            "chain": chain.key,
            "chainName": chain.name,
            "elapsed": round(time.time() - started),
            "apiCalls": x.calls,
            # A record built from the chain, when the chain had enough to
            # build one. The reason it did not, when it did not -- "nothing has
            # closed yet" and "the explorer refused" are different facts and
            # the card prints whichever applies.
            "gmgnStatus": None if record else (why_no_record or "not on this chain"),
            "misses": misses,
            "style": None,
            "styleWhy": None,
            "labels": subject["labels"],
            "firstTxTs": None if history_raised else subject["firstTxTs"],
            "lastTxTs": None if history_raised else subject["lastTxTs"],
            "txCount": None if history_raised else subject["txCount"],
            "txExact": None if history_raised else subject["txCountExact"],
            "usdKnown": subject["usdKnown"],
            "usdTotal": round(subject["usdTotal"]),
            "solOnlyUsd": subject.get("solOnlyUsd"),
            # The token half when the native half would not read: copied onto
            # the subject and never returned, so `worth.reading` found no
            # floor and the card said "Worth could not be read just now"
            # above its own "Holds USDC $9.3k" row.
            "pricedTokensUsd": subject.get("pricedTokensUsd"),
            "nativeSymbol": chain.native,
            "priceError": subject.get("priceError"),
            "stableUsd": 0,
            "positionCount": subject["positionCount"],
            "positions": [{"symbol": p["symbol"], "usd": round(p["usd"])}
                          for p in subject["positions"][:8]],
            # Empty lists would render as "no winning trades", which is a
            # finding. There is no trade history read here at all.
            "wins": [],
            "losses": [],
            "tradesSeen": None,
            "cycle": None,
            "gmgn": record,
            "historyUnknown": bool(history.get("historyUnknown")),
            "unpricedCount": int(priced.get("unpricedCount") or 0),
            "rating": rate_holder(subject, record=None, params=params, gmgn=None),
        }

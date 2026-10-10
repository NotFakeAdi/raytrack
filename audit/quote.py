"""One fast look at a token: what /scan opens with, without the two minutes.

A scan reads every holder's first transaction, which is where its time goes and
also where its value is. Most of the time the question is smaller than that --
what is this, what is it worth, is anyone trading it -- and that question is
answerable in about a second from indexes that are already wired up.

So this is the cheap front door. DexScreener for price and flow, the mint
account for what can still be done to the supply, and the token accounts for
how concentrated it is. Three reads, run together, none of them fatal: a token
with no pool yet still has a mint, and a mint that will not load still has a
price.

The holder pass is capped hard. Paging every account of a forty-thousand-holder
token is a scan's job, not a quote's, so it stops early and says the count is a
floor rather than quietly reporting a wrong number.
"""
import asyncio
import os
import time

import httpx

from . import evm as _evm
from .helius import Helius
from .market import jupiter_holders, market_for
from .solana import SolanaAdapter, exclusion_kind

COUNT_PAGES = 3        # 3,000 token accounts, purely to count holders
COUNT_BUDGET = 4.0     # seconds; a bigger token just reports a floor
CHAIN_BUDGET = 12.0    # seconds; past this the card ships without the chain half
TOP_N = 10             # the concentration line everyone reads first


async def _mint(h, mint: str) -> dict | None:
    """Supply, decimals and both authorities, in one call.

    The scanner's get_token also fetches DAS metadata for a name and symbol,
    which costs a second call and ten times the credits -- and DexScreener has
    already handed over the name by the time this runs. The parsed mint account
    carries everything a quote actually needs.
    """
    try:
        info = await h.get_account_info(mint)
    except Exception:
        return None
    parsed = ((info or {}).get("data") or {}).get("parsed", {}).get("info", {}) or {}
    if not parsed:
        return None
    try:
        supply = int(parsed.get("supply") or 0)
    except (TypeError, ValueError):
        supply = 0
    return {"mint": mint, "supply": supply,
            "decimals": parsed.get("decimals") or 0,
            "mintAuthority": parsed.get("mintAuthority"),
            "freezeAuthority": parsed.get("freezeAuthority")}


async def _largest(h, mint: str) -> tuple | None:
    """The biggest holders, by balance, with the pools taken out.

    Three calls: the twenty largest token accounts, who owns them, and whether
    those owners are programs. The last one matters more than it sounds -- on
    most tokens the largest account by a distance is the liquidity pool, and a
    concentration line that counts it is describing the DEX rather than anybody
    holding the token.
    """
    try:
        largest = await h.largest_accounts(mint)
    except Exception:
        return None
    if not largest:
        return None

    accounts = [a["address"] for a in largest if a.get("address")]
    infos = await h.get_multiple_accounts(accounts)
    owners: dict[str, str] = {}
    for addr in accounts:
        parsed = (((infos.get(addr) or {}).get("data") or {})
                  .get("parsed", {}).get("info", {}) or {})
        if parsed.get("owner"):
            owners[addr] = parsed["owner"]

    owner_infos = await h.get_multiple_accounts(sorted(set(owners.values())))
    return largest, owners, owner_infos


def _concentration(largest, owners, owner_infos, supply: int) -> dict | None:
    """Turn the biggest accounts into percentages, once the supply is known."""
    if not largest or not supply:
        return None
    wallets: list[float] = []
    pooled = 0.0
    for a in largest:
        amount = int(a.get("amount") or 0)
        if not amount:
            continue
        share = amount / supply * 100
        owner = owners.get(a["address"])
        # No owner resolved means the account did not parse; treating it as a
        # wallet would inflate the number, so it is counted as neither.
        if not owner:
            continue
        if exclusion_kind(owner, owner_infos.get(owner)):
            pooled += share
            continue
        wallets.append(share)

    return _shares(wallets, pooled)


def _shares(wallets: list[float], pooled: float) -> dict:
    """The concentration block, from whichever chain worked it out.

    Two chains arrive at these numbers from completely different inputs -- an
    account list with an owner map on Solana, an address list with the pools
    already dropped on an EVM chain -- but the card reads ONE shape. Built here
    so the shape cannot drift between them: a renamed key would otherwise be
    correct on the chain its author tested and silently absent on the other.
    """
    return {"top": wallets[:TOP_N], "top10Pct": sum(wallets[:TOP_N]),
            "pooledPct": pooled, "ofSupply": True}


def _concentration_evm(page, supply: int) -> dict | None:
    """The same block, from an EVM holder page.

    get_holders has already dropped the contracts, and pools are contracts, so
    the split between held and pooled is made there rather than here -- which
    is why this needs no owner map and no second call to ask what an address
    is. excluded_amount is what it took out, which is the pooled share.
    """
    if not supply or not getattr(page, "holders", None):
        return None
    wallets = [h.amount / supply * 100 for h in page.holders if h.amount]
    pooled = (page.excluded_amount / supply * 100) if page.excluded_amount else 0.0
    return _shares(wallets, pooled)


async def _chain_evm(client, mint: str, chain) -> dict:
    """The mint account, the holders and the count -- on an EVM chain.

    Two calls where Solana needs nine, because the holder count arrives with
    the token metadata instead of having to be paged for. That also makes the
    number exact here where the Solana path reports a floor of "4,000+".

    The holder list is fetched but not required. It is the flakier of the two
    reads -- Blockscout 500s on that endpoint intermittently -- and a quote
    that loses its concentration line is still a quote, where one that loses
    the market cap is not. So a failure drops the line rather than the card.
    """
    x = _evm.EvmChain(client, chain)
    out: dict = {}
    try:
        token = await asyncio.wait_for(x.get_token(mint), CHAIN_BUDGET)
    except Exception:
        return out
    out["token"] = token

    holders: dict = {}
    if token.get("holderCount"):
        # Exact, and said to be exact: nothing here was capped or paged.
        holders = {"owners": token["holderCount"], "capped": False}
    else:
        # The explorer gave no count. Nothing was paged, so this is never
        # "too many accounts to read" -- the count simply was not read.
        holders = {"countFailed": True}
    try:
        page = await asyncio.wait_for(
            x.get_holders(mint, top_n=TOP_N, max_pages=1), CHAIN_BUDGET)
        conc = _concentration_evm(page, token.get("supply") or 0)
        if conc:
            holders.update(conc)
    except Exception:
        # The count still stands; only the concentration is missing -- and
        # said as missing. Left unflagged, the card printed "too many
        # accounts to weigh quickly" over a Blockscout 500: a refusal read
        # as a verdict on the token's size.
        holders["topFailed"] = True
    out["holders"] = holders
    return out


async def _chain(mint: str, client=None) -> dict:
    """The mint account, the biggest holders and the holder count.

    All three start together. They used to run one after another -- and the
    first of them fetched DAS metadata nothing here reads -- which made a quote
    nine sequential Helius calls when it needs three round trips.
    """
    out: dict = {}
    async with Helius(os.getenv("HELIUS_API_KEY", "")) as h:
        sol = SolanaAdapter(h)

        # The holder COUNT is a different question from the concentration and
        # answered by paging, a call per thousand holders. Capped hard and
        # reported as a floor: knowing there are "4,000+" is worth a second,
        # knowing the exact number of a hundred thousand is not.
        async def count():
            """Owners, counted directly rather than through the scanner's
            holder reader.

            That reader resolves exclusions and SOL balances it is asked for
            elsewhere, and pages strictly one after another -- four sequential
            round trips for a number. This wants the number only: one page,
            and the rest fetched together only when the first comes back full,
            so a token with under a thousand holders costs a single call.
            """
            # Jupiter first, because it answers this exactly and for free.
            #
            # Counted on /price for BONK: paging Helius cost THREE
            # getTokenAccounts calls and produced a floor ("4,000+"), because
            # a full first page means there are more and the cap stops at
            # three thousand. Jupiter returns the real number in one call,
            # 0.1s, and no Helius credits at all -- and /holders has been
            # reading it that way all along, so the two commands were paying
            # different prices for the same fact and printing different
            # answers for it.
            #
            # The paging stays as the fallback: Jupiter does not know a token
            # minutes old, which is exactly the kind people paste.
            if client is not None:
                try:
                    jup = await asyncio.wait_for(
                        jupiter_holders(client, mint), COUNT_BUDGET)
                    if jup and jup.get("now"):
                        return int(jup["now"]), False
                except Exception:
                    pass
            lost = False
            try:
                first = await asyncio.wait_for(
                    h.get_token_accounts(mint, page=1), COUNT_BUDGET)
                rows = list((first or {}).get("token_accounts") or [])
                if len(rows) >= 1000:
                    rest = await asyncio.wait_for(asyncio.gather(
                        *[h.get_token_accounts(mint, page=p)
                          for p in range(2, COUNT_PAGES + 1)],
                        return_exceptions=True), COUNT_BUDGET)
                    for r in rest:
                        if isinstance(r, dict):
                            rows += list(r.get("token_accounts") or [])
                        else:
                            # A page that failed leaves the count short:
                            # a floor, never an exact number.
                            lost = True
            except asyncio.TimeoutError:
                # Running out of budget IS an answer -- it takes a lot of
                # holders to page for that long. The card drops the number
                # rather than the whole line, which still has the
                # concentration in it.
                return None, True
            except Exception:
                # Anything else is a failed read, not a large token: it gets
                # its own state, or "too many accounts to read quickly" is
                # printed over an RPC error.
                return None, None
            owners = {r["owner"] for r in rows
                      if r.get("owner") and int(r.get("amount") or 0) > 0}
            return len(owners), lost or len(rows) >= COUNT_PAGES * 1000

        token, big, counted = await asyncio.gather(
            _mint(h, mint), _largest(h, mint), count(), return_exceptions=True)

        out["token"] = token if isinstance(token, dict) else None
        supply = (out.get("token") or {}).get("supply") or 0
        conc = (_concentration(*big, supply) if isinstance(big, tuple) else None)
        owners, capped = counted if isinstance(counted, tuple) else (None, None)
        # Each half says whether it was READ, so the card can tell a failed
        # call from an answer: `_largest` (or the mint read the shares
        # divide by) failing is not "too many accounts to weigh", and a count
        # that raised is not a token too big to page.
        top_failed = conc is None
        count_failed = owners is None and not capped

        if conc or owners is not None or capped or top_failed or count_failed:
            out["holders"] = {"owners": owners, "capped": capped,
                              "topFailed": top_failed,
                              "countFailed": count_failed, **(conc or {})}
    return out


async def _already(value):
    """A value that is already in hand, wrapped so gather can take it."""
    return value


_UNSET = object()


async def quote(client: httpx.AsyncClient, mint: str, market=_UNSET) -> dict:
    """Everything the card needs. Never raises: missing halves are said so.

    `market` may be passed in by a caller that already fetched it -- the chart
    needs the pool address before it can start, so the caller fetches that one
    cheap call first and then runs both halves at once. A caller that fetched
    it and got NOTHING passes None, which is an answer: passing it as "not
    supplied" made a failed read happen twice, and with the retry and the
    Jupiter fallback behind it that is six calls to learn the same thing.
    """
    started = time.time()
    # Which chain the card links to. Solana for a base58 mint; for an 0x
    # address, whichever EVM chain the market half named, and None when
    # nothing did -- the card then leaves the ticker unlinked rather than
    # pointing a Base token at a Solana chart (it defaulted to Solana).
    evm = _evm.family_of(mint) == "evm"
    on = None
    if evm:
        # Sequential here, and only here. An 0x address does not say which EVM
        # chain it is on, so the chain half cannot start until the market half
        # has named it -- running them together would mean guessing, and
        # guessing Base for an Ethereum token reads the wrong explorer and
        # reports a token that does not exist. The reads are ~2s each, so the
        # cost of ordering them is small and the cost of guessing is a wrong
        # card.
        # Guarded, because this function promises never to raise and the
        # Solana branch below gets that from gather(return_exceptions=True).
        # Awaiting these two bare gave the EVM path the one behaviour the
        # docstring rules out -- and /price runs detached, so it would have
        # surfaced as a card that never arrives rather than as an error.
        try:
            market = await (market_for(client, mint) if market is _UNSET
                            else _already(market))
        except Exception:
            market = None
        # Index first, explorers after -- a /price with no market row still
        # has a token to describe, and the chain question is answerable
        # without any index at all.
        chain = {}
        try:
            on = await _evm.resolve_chain(client, mint, market)
        except Exception:
            on = None
        if on and on.is_evm:
            try:
                chain = await _chain_evm(client, mint, on)
            except Exception:
                chain = {}
    else:
        # Bounded rather than merely awaited: a token with a million accounts
        # pages forever, and a quote that takes twenty seconds is not a quote.
        # The market half is what people came for, so it ships with or without
        # the other one.
        market, chain = await asyncio.gather(
            market_for(client, mint) if market is _UNSET else _already(market),
            asyncio.wait_for(_chain(mint, client), CHAIN_BUDGET),
            return_exceptions=True,
        )
    if isinstance(market, BaseException):
        market = None
    if isinstance(chain, BaseException):
        chain = {}

    token = (chain or {}).get("token") or {}
    m = market or {}
    age = None
    if m.get("pairCreatedAt"):
        age = max(0, int(time.time() - m["pairCreatedAt"] / 1000))

    liq, mcap = m.get("liquidityUsd"), m.get("marketCap") or m.get("fdv")
    return {
        "mint": mint,
        "chain": (getattr(on, "key", None) if evm else "solana"),
        "found": bool(market or token),
        "name": m.get("name") or token.get("name"),
        "symbol": m.get("symbol") or token.get("symbol"),
        "market": m,
        "token": token,
        "holders": (chain or {}).get("holders"),
        "ageSeconds": age,
        # Liquidity against market cap: the multiple every card prints, and the
        # one number that says how much of the price is real.
        "liqRatio": (mcap / liq) if (liq and mcap) else None,
        "tookMs": int((time.time() - started) * 1000),
    }

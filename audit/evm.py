"""The EVM chains, answering the same three questions Solana does.

The watch asks three things about whoever just bought: how long had this wallet
been asleep, how new is it, and how much is it worth. On Solana all three come
from Helius. On an EVM chain none of them do, and every vendor that offers the
equivalent wants an account and a card.

So this uses two things that need neither:

  Blockscout   An Etherscan-shaped explorer API, one host per chain. A wallet's
               transaction list with timestamps answers dormancy and age; the
               address endpoint carries the native balance and the coin price
               alongside it, which is the size floor.
  Public RPC   One per chain, for eth_getLogs against a pool. Neither chain has
               a webhook the way Helius does, so buys are polled rather than
               pushed -- one call per sweep however many pools, since
               eth_getLogs takes an address array.

Both are rate-limited and free, which is the trade being made: a watch here
notices a buy within about half a minute rather than within a second, and the
size floor is a floor rather than a full portfolio. Everything the cards say
about that is already written for it -- worth.reading() has had a "floor" state
since the Solana index started refusing.

Which chain is a parameter, not a copy of this file. Everything that differs
between Ethereum and Base is a row in audit/chains.py; everything below is
identical on both, which is most of the reason it is worth keeping them in one
place. What is NOT here is any way to tell from an address which chain it is on
-- that question has no answer, and pretending otherwise is what `family_of`
exists to prevent.
"""
from audit.redact import redact
import os
import asyncio
import re
import time

import httpx

from . import chains
# The holder shapes are defined on the Solana side because that is where they
# were needed first, and a scan reads that shape whichever chain filled it.
# Importing rather than redeclaring: two dataclasses that "should" match is the
# same trap as two functions that should, and audit/scan.py would only find out
# on the chain nobody tested.
from .answers import MalformedResponse
from .solana import Holder, HolderPage

# 0x and forty hex digits, which no base58 mint can look like -- so one regex
# each is enough to tell an EVM address from a Solana one without asking
# anybody. Which EVM chain it is on is a different question entirely, and one
# the address cannot answer: see chain_of.
EVM_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
B58_ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")

# Kept as module names because app.py and the sweep read them, but they are the
# Base row's values now rather than the only values there are. Anything that
# knows which chain it is on should read the chain, not these.
RPC = chains.BASE.rpc
SCAN = chains.BASE.scan

# The cap is what one eth_getLogs will answer for without being refused, so it
# does not vary with block time. How much wall-clock a sweep covers does: Base
# makes a block every two seconds and Ethereum every twelve, so the same span
# is six times as long a window on Ethereum.
# The holder list, which is the slowest and flakiest read here.
#
# Timed against the token that kept failing (Basecat on Base): every SUCCESS
# took 23 to 26 seconds, and the timeout was 25. So the request that worked was
# being killed about half the time by our own clock, and reported as "the
# explorer would not answer" -- which is how a token that reads fine kept
# coming back unreadable. The refusals are real but cheap: the 500s returned in
# under nine seconds. Waiting longer therefore costs almost nothing and buys
# nearly every success.
HOLDER_TIMEOUT = 60.0
HOLDER_TRIES = 5
# Enough wall-clock for several slow successes rather than one. A scan already
# takes minutes and the card now says what it is waiting for.
HOLDER_DEADLINE = 150.0

MAX_BLOCK_SPAN = 2000
BLOCK_SECONDS = chains.BASE.block_seconds

# How many times an explorer call is worth repeating, and how long to wait.
#
# One retry was not enough, and the number comes from a measurement rather than
# a feeling. Six identical calls to base.blockscout.com on 2026-09-07, per
# endpoint:
#
#   base      /addresses/W                  200x5  500x1
#   base      /addresses/W/token-balances   200x5  500x1
#   base      /addresses/W/transactions     200x3  500x3
#   ethereum  all three                     200x6
#
# So Base's instance refuses somewhere between one call in six and one in two,
# at random, while Ethereum's does not refuse at all -- which is exactly the
# shape of "base keeps on failing" as reported. At a 50% refusal rate two
# attempts still leave one history read in four unanswered, and an unanswered
# history read means no dormancy, which means a dormant wallet buys and the
# room is told nothing.
#
# The refusals are cheap: every 500 above came back in about a second, against
# successes of one to four. So attempts are nearly free and four of them take
# the /transactions failure rate from 50% to about 6%. The pauses are short for
# the same reason -- this is a backend picking a random request to drop, not a
# rate limit that needs waiting out, and the old flat two-second sleep was
# spending more time asleep than the call itself takes.
SCAN_TRIES = 4
SCAN_BACKOFF = (0.5, 1.2, 2.5)

# ...but a TIMEOUT is not a 500 and must not be repeated as often.
#
# The two failures cost completely different amounts. A refusal comes back in
# about a second, so four attempts cost four seconds and buy nearly every
# answer. A timeout costs the full request timeout before it fails at all, so
# four attempts cost four times the timeout -- measured at 101 seconds for a
# single token_entry call on Base, against 25 before this retry rule existed.
# Making the refusals better made the slow calls four times worse, which is the
# opposite of the trade this was for.
#
# Twice, then. A request that took twenty-five seconds and did not finish is
# telling us something about the query, not about luck.
TIMEOUT_TRIES = 2

# What one holder's entry point may cost before a scan gives up on it. See
# token_entry: the field is optional by design and the scan is not.
ENTRY_TIMEOUT = 8.0
ENTRY_DEADLINE = 20.0

# Blockscout's paid API, used for exactly ONE call. Optional: absent, everything
# below falls back to the free per-chain hosts and behaves as before.
#
# It is one call because that is what the measurements support, and they say
# something different from what the sales page does:
#
#   * It is NOT more reliable. Twelve calls each on 2026-09-07: the paid host
#     answered 7/12 on history where the free host answered 5/5. Same Blockscout
#     backend behind a gateway, same random 500s. It does not fix Base.
#   * It cannot price a portfolio. `tokenlist` returns balance, decimals, name,
#     symbol and type, and no rate at all -- where the free REST endpoint
#     returns `exchange_rate` per token. Every net-worth figure on every card
#     comes from the free host and always will.
#   * It does not serve the REST v2 paths. `api/v2/addresses/{w}` answers
#     "Network not supported" for Base AND Ethereum even with a valid key, so
#     this cannot be a host swap.
#
# What it IS good for is one query the free host is pathologically slow at.
# Measured against real DEGEN holders, same data both ways:
#
#     holder            free      paid
#     0x82d4cD9b       61.6s      5.8s
#     0x9773C9e7       27.2s      1.7s   (6 rows both)
#
# That is token_entry, which was measured at 18 to 101 seconds per holder and
# is the single reason a Base scan took 299 seconds.
# The chain's coin price, per chain. One number shared by every caller: see
# coin_price. Two minutes is well inside how long a card stays on screen.
_COIN_CACHE: dict = {}
COIN_TTL = 120.0

PRO_KEY = os.getenv("BLOCKSCOUT_API_KEY", "").strip()
PRO_URL = "https://api.blockscout.com/v2/api"
PRO_TIMEOUT = 15.0

# How long a priced-portfolio read may take before the alert path gives up on
# it and prints a floor instead. See EvmChain.worth for the timings.
WORTH_BUDGET = 12.0

# What a swap looks like on the three pool shapes Base actually trades on.
#
#   V3      Swap(sender, recipient, int256 amount0, int256 amount1, ...)
#           Aerodrome's concentrated pools use this ABI too, which is most of
#           Base's volume in one topic.
#   V2      Swap(sender, amount0In, amount1In, amount0Out, amount1Out, to)
#   Solidly Aerodrome's basic pools: same fields, `to` indexed as well.
V3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
V2_SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
SOLIDLY_SWAP = "0xb3e2773606abfd36b5bd91394b3a54d1398336c65005baf7bf7a05efeffaf75b"
SWAP_TOPICS = (V3_SWAP, V2_SWAP, SOLIDLY_SWAP)


# Every quote token on every EVM chain, in one lookup. Keyed by address, and
# addresses do not collide across chains, so one table is safe where sharing by
# symbol would not be -- see the note on Chain.quotes.
QUOTES = {addr: pair
          for c in chains.ALL if c.is_evm
          for addr, pair in c.quotes.items()}


def quote_decimals(address: str) -> int:
    return QUOTES.get((address or "").lower(), ("", 18))[1]


def family_of(address: str) -> str | None:
    """"evm", "solana", or None when it is not an address at all.

    The honest version of the question. An address says which FAMILY it belongs
    to and nothing more: the same forty hex digits are a valid address on
    Ethereum and on Base simultaneously, usually with different activity on
    each, so no amount of looking at the string will say which one somebody
    meant.
    """
    a = (address or "").strip()
    if EVM_ADDRESS.match(a):
        return "evm"
    if B58_ADDRESS.match(a):
        return "solana"
    return None


def chain_of(address: str) -> str | None:
    """The chain key an address can be assumed to be on, or None.

    Solana is answerable from the string. EVM is NOT, and this returns Base for
    it purely because Base is the default and every EVM record written before
    Ethereum existed is a Base one. It is a fallback, not a reading.

    Anything that can afford a lookup should not call this. A token's real
    chain comes from the price indexes, which return it -- see
    market.resolve_chain -- and a wallet's cannot be derived at all, which is
    why pasting one asks with buttons instead of guessing.

    NO WRITER calls it (2026-10-15): the scan ledger did, and filed every
    Ethereum /scan as Base. Writers file through `chains.chain_for`, which
    takes what was READ first and falls to this default only without one.
    """
    fam = family_of(address)
    if fam == "solana":
        return "solana"
    if fam == "evm":
        return chains.DEFAULT_EVM.key
    return None


def is_evm(address: str) -> bool:
    return bool(EVM_ADDRESS.match((address or "").strip()))




# Usage accounting. Imported defensively for the same reason audit/store.py
# does: audit/ predates data/ and must not gain a hard dependency on it.
try:
    from data import usage as _usage
except Exception:                                   # pragma: no cover
    _usage = None


def _meter(source, category, **kw):
    if _usage is None:
        return
    try:
        _usage.record(source, category, **kw)
    except Exception:
        pass

_SEEN: dict = {}


def _seen(key: str, ok: bool, why: str = "") -> None:
    r = _SEEN.setdefault(key, {"ok": 0, "refused": 0, "last": None})
    if ok:
        r["ok"] += 1
    else:
        r["refused"] += 1
        r["last"] = f"{why} at {time.strftime('%H:%M:%SZ', time.gmtime())}"


def explorer_health() -> dict | str:
    """What the explorers have actually been doing, counted since boot.

    Observed rather than probed: every number here comes from a call the bot
    was making anyway, so this costs nothing and describes the traffic that
    matters instead of one synthetic request that may get lucky.

    It exists because base.blockscout.com went fully down on 2026-09-08 -- 503
    to every request, /stats included, and the paid host proxying the same
    upstream returned "Service unavailable" -- and there was no way to see that
    from outside. "Base keeps failing" was a guess nobody could check against
    anything, which is the same gap /health was built to close for lockdown and
    the market indexes.

    Only the OUTCOME of a call is counted, not each attempt: a 500 that the
    retry turns into an answer is the retry working, and counting it as a
    refusal would make a healthy chain look broken.
    """
    out = {}
    for k, r in _SEEN.items():
        tried = r["ok"] + r["refused"]
        out[k] = ("answering" if not r["refused"]
                  else f"{r['refused']} refused of {tried} since boot — "
                       f"last {r['last']}")
    return out or "no explorer calls yet"


class NoExplorer(Exception):
    """This chain has no explorer to ask, and never had one.

    Distinct from ExplorerDown, which means an explorer exists and is refusing.
    The two produce different sentences because they are different facts: one
    is worth retrying in a minute, the other is a permanent property of the
    chain that a card should state plainly rather than dress up as an outage.
    """


class ExplorerDown(Exception):
    """The explorer refused. Nothing was learned about the token.

    Its own type because it produces a different sentence from a contract that
    genuinely is not there, and the two were sharing one. Reported live and
    measured 2026-09-08: base.blockscout.com answered 503 to every call,
    /stats included, while DexScreener and GeckoTerminal both described the
    pasted token (CUBES OS, $569k FDV) without trouble. /scan replied "That
    contract does not answer on Base", which reads as a verdict on the token
    and was a verdict on the explorer.
    """


def _refusal(e) -> bool:
    """Was that the explorer failing, rather than answering?

    A 404 is an answer -- resolve_chain reads it as "this chain has never heard
    of that address", which is how the two chains are told apart. A 5xx, a 429,
    a timeout or a dropped connection are the host being unavailable, and
    anything said about the token on the strength of one is a finding invented
    out of a failed lookup.
    """
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        return code >= 500 or code == 429
    return isinstance(e, BaseException)


async def resolve_chain(client, ca: str, market: dict | None = None):
    """Which EVM chain a contract is on. The index first, the explorers after.

    Reported live: "/holders 0xf280…4126" answered "I could not read a holder
    count for that contract" for ASTEROID, a token with 28,465 holders that
    eth.blockscout.com describes perfectly well. The chain was being resolved
    from the price index alone, and /health showed DexScreener refusing four
    calls out of four at the time. So a rate limit on a price index made a
    command that needs no price fail outright.

    The index stays first because it is one call and authoritative -- it knows
    where the token TRADES, which is the question a chart or a market cap is
    about. But when it will not answer, the explorers can be asked directly:
    the chain whose Blockscout knows the contract is the chain it is on. Two
    calls, run together, and a definite answer where there was a shrug.

    When more than one answers -- the same address deployed on both chains,
    which CREATE2 makes possible -- the one with more holders wins, because
    the alternative is picking by list order and being quietly wrong on one of
    them.
    """
    named = _chain_from_market(market)
    if named:
        return named

    async def ask(chain):
        # The token endpoint alone, not get_token. This is a probe -- "does
        # this chain know the contract" -- and get_token also reads
        # /addresses/{ca} for the verified and proxy flags, which doubles the
        # cost of a question that is answered by whether the first call returns
        # anything at all. Every chain is probed on every miss, so it is the
        # difference between two calls and four.
        try:
            row = await EvmChain(client, chain)._scan(f"/tokens/{ca}")
        except Exception:
            return chain, False, 0
        if not isinstance(row, dict) or not row.get("address_hash"):
            return chain, False, 0
        # Knowing the token and having holders are separate facts, and keeping
        # them in one number was a bug: a token deployed an hour ago has no
        # holders yet, or none Blockscout has counted, and ranking on the count
        # alone made "known with zero holders" indistinguishable from "never
        # heard of it" -- so the freshest tokens, which are the ones people
        # paste, resolved to no chain at all.
        return chain, True, int(row.get("holders_count") or 0)

    got = await asyncio.gather(*(ask(c) for c in chains.EVM_CHAINS),
                               return_exceptions=True)
    known = [r for r in got if isinstance(r, tuple) and r[1]]
    if not known:
        return None
    # More holders wins when both chains know the address. The same contract
    # can exist at one address on both -- CREATE2 makes that ordinary -- and
    # picking by list order would be quietly wrong on one of them.
    known.sort(key=lambda r: r[2], reverse=True)
    return known[0][0]


async def identify(client, address: str, market: dict | None = None) -> tuple:
    """"mint", "wallet" or "unknown" for an EVM address, and which chain.

    The counterpart of watch.identify, which asks Solana the same question and
    could not be asked this one: a pasted `0x...` fell through the base58 test
    that guards the paste handler, so sharing a Base contract in a chat got
    silence. Reported as "it is not taking the ca pasted to scan on base", and
    it was not a Base fault at all -- the address never reached any chain code.

    Two questions, in the cheap order. Does any chain's explorer know it as a
    token? If so it is a token, and which chain comes free with the answer. If
    not, does it have code on any chain? An address with no code anywhere is an
    ordinary wallet and worth offering a wallet check for; one with code that
    is not a token is a router, a proxy or a pool, and gets no offer rather
    than a wrong one.
    """
    on = await resolve_chain(client, address, market)
    if on:
        return "mint", on

    async def code(chain):
        try:
            got = await EvmChain(client, chain).rpc("eth_getCode", [address, "latest"])
            return len(got or "0x") > 2
        except Exception:
            return False

    got = await asyncio.gather(*(code(c) for c in chains.EVM_CHAINS),
                               return_exceptions=True)
    if any(g is True for g in got):
        return "unknown", None
    # Every chain answered "no code", or none answered at all. Both read as a
    # plain address here, and the wallet check itself asks which chain -- the
    # one question this genuinely cannot settle, because the same forty hex
    # digits are live on both at once.
    return "wallet", None


def _chain_from_market(market: dict | None):
    return chains.from_index((market or {}).get("chainId"))


def _u256(word: str) -> int:
    return int(word, 16)


def _i256(word: str) -> int:
    """Two's complement. V3 reports one side of a swap as negative -- the side
    the pool paid out -- and reading it unsigned turns a small sell into a
    number with seventy digits."""
    v = int(word, 16)
    return v - (1 << 256) if v >= (1 << 255) else v


def _words(data: str) -> list[str]:
    d = (data or "0x")[2:]
    return [d[i:i + 64] for i in range(0, len(d), 64)]


def _addr(topic: str) -> str:
    return "0x" + topic[-40:]


class EvmChain:
    """One client for both endpoints, so a sweep opens no connections of its own.

    Was `Base`, with the RPC and the explorer baked in as module constants. It
    takes a chain row now, because Ethereum differs from Base in six strings
    and nothing else -- and a second copy of this class was how the Solana and
    Base judges ended up unable to share a bug fix.
    """

    def __init__(self, client: httpx.AsyncClient, chain=None):
        self.c = client
        self.chain = chain or chains.DEFAULT_EVM
        self.calls = 0

    @property
    def native(self) -> str:
        """ETH on Ethereum and on Base, and not assumed to be either."""
        return self.chain.native

    # ---------------- chain ----------------

    async def rpc(self, method: str, params: list):
        self.calls += 1
        # Metered by METHOD, which is the useful grouping: eth_getLogs is the
        # call a sweep lives on and eth_call is the cheap one, and a total that
        # merged them would hide which of the two a chain is actually spending.
        _t0 = time.time()
        try:
            r = await self.c.post(self.chain.rpc,
                                  json={"jsonrpc": "2.0", "id": 1,
                                        "method": method, "params": params},
                                  timeout=20)
            r.raise_for_status()
        except Exception as e:
            _meter("rpc", method, chain=self.chain.key, ok=False,
                   status=type(e).__name__,
                   latency_ms=int((time.time() - _t0) * 1000))
            raise
        _meter("rpc", method, chain=self.chain.key, ok=True,
               latency_ms=int((time.time() - _t0) * 1000))
        data = r.json()
        if data.get("error"):
            raise RuntimeError(f"{method}: {str(data['error'])[:120]}")
        return data.get("result")

    async def block_number(self) -> int:
        return int(await self.rpc("eth_blockNumber", []), 16)

    async def logs(self, pools, from_block: int, to_block: int) -> list[dict]:
        """One call for every pool, not one call per pool.

        eth_getLogs takes an address array, so watching thirty Base tokens
        costs the same single request as watching one. Splitting them back out
        afterwards is free -- every log names the address it came from.
        """
        addr = pools if isinstance(pools, str) else list(pools)
        if not addr:
            return []
        return await self.rpc("eth_getLogs", [{
            "address": addr,
            "fromBlock": hex(from_block),
            "toBlock": hex(to_block)}]) or []

    # keccak("decimals()")[:4]. The one thing about an ERC-20 that cannot be
    # guessed and that no price index returns.
    DECIMALS_SELECTOR = "0x313ce567"

    async def token_decimals(self, token: str) -> int | None:
        """How many places this token divides into, from the token itself.

        Assuming eighteen is right most of the time and silently catastrophic
        the rest: a token with nine decimals had every buy quantity divided by
        a billion too many, so an alert about a real $680 purchase said
        "0 CUBE". The dollar figure was right, which is what made it survive --
        the wrong number was the one nobody checks first.

        One eth_call, once per token, kept on the watch.
        """
        try:
            raw = await self.rpc("eth_call", [
                {"to": token, "data": self.DECIMALS_SELECTOR}, "latest"])
            if not raw or raw == "0x":
                return None
            d = int(raw, 16)
            return d if 0 <= d <= 36 else None
        except Exception as e:
            print(f"[{self.chain.key} decimals]", token[:10], type(e).__name__, redact(e)[:80])
            return None

    async def tx_sender(self, tx_hash: str) -> str | None:
        """Who signed the swap.

        A pool log names the recipient, which on Base is usually a router
        rather than the person -- so the alert would be about Uniswap. The
        signer is the wallet. Only asked for swaps that already cleared the
        size floor, the same way the Solana side only enriches wallets worth
        enriching.
        """
        tx = await self.rpc("eth_getTransactionByHash", [tx_hash])
        return (tx or {}).get("from")

    # ---------------- explorer ----------------

    async def _scan(self, path: str, attempt: int = 0, timeout: float = 25.0, **params):
        """One explorer call, repeated while the failure is the explorer's.

        See SCAN_TRIES for the measurement that set the count. The short
        version: Base's Blockscout drops a random share of requests with a 500,
        it does it fast, and repeating is the only thing that turns those back
        into answers.

        A 404 is NOT repeated, and that distinction is the point of separating
        the two. "This chain has never heard of that address" is an answer --
        it is how resolve_chain tells the chains apart -- and asking four times
        makes every chain probe four times as slow to reach the same conclusion.
        Only a refusal is worth repeating.
        """
        # No explorer on this chain, and that is a stated fact rather than a
        # missing config. BNB has no keyless Blockscout and Robinhood's is
        # behind Cloudflare -- both measured, both in chains.py -- so the URL
        # would be built as "None/tokens/0x..." and fail as a garbled 404 that
        # reads like the token's fault. Raised before the call so the sentence
        # names the real limitation.
        if not self.chain.scan:
            raise NoExplorer(
                f"{self.chain.name} has no free explorer, so wallet and holder "
                "data cannot be read there.")
        self.calls += 1
        _t0 = time.time()
        try:
            r = await self.c.get(f"{self.chain.scan}{path}", params=params,
                                 timeout=timeout)
            r.raise_for_status()
            _seen(self.chain.key, True)
            _meter("blockscout", path.strip("/").split("/")[0] or "root",
                   chain=self.chain.key, latency_ms=int((time.time() - _t0) * 1000),
                   ok=True, retries=attempt)
            return r.json()
        except httpx.HTTPStatusError as e:
            code = e.response.status_code
            # 404 and the other 4xx are the server answering. 429 is the one
            # exception: it is a refusal wearing a client-error code.
            if code < 500 and code != 429:
                # Counted as an answer, because it is one. A chain probe leans
                # on exactly this -- see resolve_chain -- and marking every
                # miss a refusal would report a healthy explorer as failing
                # every time somebody pasted an address it had not seen.
                _seen(self.chain.key, True)
                _meter("blockscout", path.strip("/").split("/")[0] or "root",
                       chain=self.chain.key, ok=True, status=str(code),
                       retries=attempt)
                raise
            if attempt >= SCAN_TRIES - 1:
                _seen(self.chain.key, False, f"HTTP {code}")
                _meter("blockscout", path.strip("/").split("/")[0] or "root",
                       chain=self.chain.key, ok=False, status=str(code),
                       retries=attempt, rate_limited=(code == 429))
                raise
        except Exception as e:
            # A timeout or a dropped connection, and priced differently -- see
            # TIMEOUT_TRIES. Repeating a call that already burned the full
            # timeout is the expensive kind of hope.
            if attempt >= TIMEOUT_TRIES - 1:
                _seen(self.chain.key, False, type(e).__name__)
                _meter("blockscout", path.strip("/").split("/")[0] or "root",
                       chain=self.chain.key, ok=False,
                       status=type(e).__name__, retries=attempt)
                raise
        await asyncio.sleep(SCAN_BACKOFF[min(attempt, len(SCAN_BACKOFF) - 1)])
        return await self._scan(path, attempt + 1, timeout, **params)

    async def coin_price(self) -> float | None:
        """Cached, because this is one number for a whole chain and it was
        being fetched once per wallet.

        Measured: a judged buyer costs six calls and one of them was /stats.
        A sweep that alerts on ten wallets asked ten times for the same ETH
        price -- and the record builder asks again, and the scan asks per
        holder. The price moves in cents over the TTL and every caller already
        treats it as approximate, so this is free.
        """
        hit = _COIN_CACHE.get(self.chain.key)
        if hit and time.time() - hit[1] < COIN_TTL:
            return hit[0]
        got = await self._coin_price()
        if got:
            _COIN_CACHE[self.chain.key] = (got, time.time())
        return got

    async def _coin_price(self) -> float | None:
        """What ETH is worth, from the explorer that is already being asked.

        DexScreener was the obvious place and it was the wrong one: WETH has
        pairs on a dozen chains, so the "best" pair for it is a lottery and
        came back without a price at all -- which left every WETH-quoted pool
        unvalued, which is nearly all of Base. One number, one call, same
        source as the balance it is multiplied against.
        """
        try:
            row = await self._scan("/stats")
            return float((row or {}).get("coin_price") or 0) or None
        except Exception as e:
            print(f"[{self.chain.key} coin price]", type(e).__name__, redact(e)[:90])
            return None

    async def enrich(self, owner: str) -> dict:
        """Age, activity and recent timestamps -- the Solana adapter's shape.

        recentTs is what makes dormancy answerable: the same dormancy_gap walk
        runs over it, so a Base wallet and a Solana wallet are judged by
        identical rules rather than by two sets that drift apart.
        """
        # The nonce first, and never conditional on the explorer.
        #
        # It is the wallet's own count of transactions sent, straight from the
        # chain, and it is the one number that identifies machinery: a bridge
        # solver had sent sixteen million. The explorer 500s on exactly those
        # wallets -- too much history to page -- so reading the nonce only
        # after the history succeeded meant the busiest addresses, the ones
        # most in need of disqualifying, were the ones it could not measure.
        count, exact = 0, False
        try:
            count = int(await self.rpc("eth_getTransactionCount",
                                       [owner, "latest"]), 16)
            exact = True
        except Exception as e:
            print("[base nonce]", owner[:10], type(e).__name__, redact(e)[:80])

        rows = []
        try:
            page = await self._scan(f"/addresses/{owner}/transactions",
                                    filter="from")
            rows = (page or {}).get("items") or []
        except Exception as e:
            print(f"[{self.chain.key} enrich]", owner[:10], type(e).__name__, redact(e)[:90])
            # `historyFailed`: the explorer's page itself failed, which
            # /walletcheck words apart from rows that came back undated.
            return {"address": owner, "chain": self.chain.key,
                    "txCount": count, "txCountExact": exact,
                    "recentTs": [], "historyUnknown": True,
                    "historyFailed": True,
                    "enrichedAt": int(time.time())}

        ts = sorted((_when(r.get("timestamp")) for r in rows), reverse=True)
        ts = [t for t in ts if t]
        if not exact:
            count = len(ts)

        # Rows came back and not one of them carried a time.
        #
        # Ethereum does this on its busiest wallets: eth.blockscout.com answered
        # for a Binance hot wallet with fifty rows whose `timestamp` AND
        # `block_number` were both null. Dropping the nulls above then leaves an
        # empty list, which is indistinguishable from a wallet that has never
        # transacted -- so a wallet with millions of transactions would read as
        # having no history, which reads in turn as "never dormant", and the
        # signal would be silently absent on exactly the addresses that most
        # need judging. Base fails the same class of address by timing out,
        # which at least raises.
        #
        # Unknown history is not zero history. Said out loud here so a card can
        # say it too, rather than reporting silence it never actually observed.
        unknown = bool(rows) and not ts

        return {
            "address": owner,
            # Stamped so the cache can key by it. Without this an EVM wallet is
            # stored under the bare address, which is the Solana namespace, and
            # the two chains share one entry again.
            "chain": self.chain.key,
            # Only the first page came back, so the oldest timestamp here is
            # the wallet's first only when the page was not full. Claiming an
            # age from a truncated page is how a two-year-old wallet gets
            # called fresh.
            "firstTxTs": (ts[-1] if len(rows) < 50 and ts else 0),
            "lastTxTs": ts[0] if ts else 0,
            "txCount": count,
            "txCountExact": exact,
            "funder": None,
            "recentTs": ts,
            "historyUnknown": unknown,
            "enrichedAt": int(time.time()),
        }

    async def portfolio(self, owner: str) -> dict:
        """What the wallet is worth, as far as a free explorer will say.

        The native balance and the ETH price come back in one call. Token
        holdings do not, so this is a floor rather than a total -- which the
        cards already know how to say, because the Solana side has had to say
        it whenever its index refused.
        """
        try:
            row = await self._scan(f"/addresses/{owner}")
        except Exception as e:
            print(f"[{self.chain.key} portfolio]", owner[:10], type(e).__name__, redact(e)[:90])
            return {"usdKnown": False, "priceError": type(e).__name__}

        wei = int((row or {}).get("coin_balance") or 0)
        rate = float((row or {}).get("exchange_rate") or 0)
        if not rate:
            return {"usdKnown": False, "priceError": f"no {self.native} price"}
        # The coin price arrives free with the balance, so seed the cache with
        # it. It is the same number /stats returns, and the record builder used
        # to spend a whole extra call fetching it a moment later.
        _COIN_CACHE[self.chain.key] = (rate, time.time())
        # Reported as a floor, never as a total: usdKnown stays false and the
        # figure goes in as the native-balance floor, which is exactly the
        # state worth.reading() calls "floor".
        return {"usdKnown": False, "priceError": None, "chain": self.chain.key,
                "solOnlyUsd": wei / 1e18 * rate, "nativeSymbol": self.native}

    # ---------------- token ----------------

    async def get_token(self, ca: str) -> dict:
        """The token itself, in the shape the Solana adapter returns.

        Deliberately WITHOUT mintAuthority and freezeAuthority, and that is the
        whole point of this method rather than an omission.

        On Solana those two being empty MEANS revoked, and the cards render it
        as "Mint and freeze authority both revoked" -- a padlock and a
        reassurance. An ERC-20 has no such authorities to revoke, so returning
        them empty would print that reassurance over a token where it is not
        true, not false, but meaningless: an ERC-20 can carry an owner-only
        mint function and there is no authority field to check.

        What this chain CAN answer goes in instead. Whether the contract is
        verified, and whether it sits behind a proxy and can therefore be
        swapped out under whoever holds it -- which is the nearest real
        equivalent of the question "can this rug me from the inside".
        authorityModel tells a card which set of questions it is looking at, so
        it asks the right one rather than answering the wrong one confidently.
        """
        meta, addr = await asyncio.gather(
            self._scan(f"/tokens/{ca}"),
            self._scan(f"/addresses/{ca}"),
            return_exceptions=True)
        # Held before either result is flattened into a dict, because the
        # difference between "the explorer said no" and "the explorer said
        # nothing" only exists here, and both halves of the card below depend
        # on it.
        refused = [e for e in (meta, addr) if _refusal(e)]
        addr_ok = isinstance(addr, dict)
        addr = addr if addr_ok else {}
        # /addresses carries the whole token object alongside the contract
        # flags, so when /tokens 500s -- which it does intermittently on Base,
        # measured at two failures in eight calls -- the answer is already in
        # the other half of this gather. Both endpoints failing is a real
        # refusal; one of them failing is not, and used to read as one.
        if not isinstance(meta, dict) or not meta.get("address_hash"):
            meta = addr.get("token") if isinstance(addr.get("token"), dict) else None
        if not isinstance(meta, dict) or not meta.get("address_hash"):
            # Which of the two sentences depends on why, not on the outcome.
            # Both end with no token; only one of them is about the token.
            if refused:
                raise ExplorerDown(
                    f"{self.chain.name}'s explorer is not answering right now, "
                    "so that contract could not be read. That is the explorer "
                    "rather than the token — it is worth asking again shortly.")
            raise ValueError(f"That contract does not answer on {self.chain.name}.")

        dec = int(meta.get("decimals") or 18)
        supply = int(meta.get("total_supply") or 0)
        return {
            "mint": ca,
            "chain": self.chain.key,
            "decimals": dec,
            "supply": supply,
            "uiSupply": supply / (10 ** dec) if dec else supply,
            "name": meta.get("name"),
            "symbol": meta.get("symbol"),
            # Free here and expensive anywhere else: the count comes back with
            # the metadata, so /holders on this chain costs one call.
            "holderCount": int(meta.get("holders_count") or 0) or None,
            "authorityModel": "erc20",
            # None, not False, when the read that carries them failed. Both
            # come from /addresses, which refuses about one call in six on
            # Base, and False there printed "Source not published — nobody
            # outside can read what it does" over tokens whose source is
            # published perfectly well. An unread flag is not a finding.
            "verified": bool(addr.get("is_verified")) if addr_ok else None,
            "proxy": (bool(addr.get("proxy_type") or addr.get("implementations"))
                      if addr_ok else None),
            # Free: it comes back in the /addresses call already being made for
            # the two flags above. It was simply not read, so the `team` label
            # -- "this wallet deployed the token" -- could never fire on an EVM
            # scan, while the code that passes it to the classifier carried a
            # comment saying that it could.
            "deployer": addr.get("creator_address_hash"),
            "creationTx": addr.get("creation_transaction_hash"),
        }

    async def _pro_entry(self, ca: str, holder: str):
        """When this holder first RECEIVED this token, from the paid API.

        Returns the timestamp, 0 for "definitely never received it", or None
        for "could not tell" -- and None is what sends token_entry back to the
        free host. Three outcomes rather than two because the paid host 500s
        about as often as the free one does, so a failure here must not be
        mistaken for a finding.

        Oldest-first, so the first incoming row is the answer. A wallet cannot
        send a token before it receives one, so scanning a small page for the
        first `to == holder` is enough; asking for one row would break on a
        token whose first row for this address happens to be an outgoing leg
        of the same transaction.
        """
        try:
            r = await self.c.get(PRO_URL, timeout=PRO_TIMEOUT, params={
                "chain_id": str(self.chain.chain_id), "apikey": PRO_KEY,
                "module": "account", "action": "tokentx", "address": holder,
                "contractaddress": ca, "sort": "asc", "page": "1",
                "offset": "20"})
            r.raise_for_status()
            body = r.json()
        except Exception as e:
            print(f"[{self.chain.key} pro entry]", holder[:10],
                  type(e).__name__, redact(e)[:60])
            return None

        rows = body.get("result")
        if not isinstance(rows, list):
            # "No token transfers found" arrives with result as a string, and
            # it is an answer: this holder never received it in a way the index
            # can see. Zero rather than None so the caller does not spend
            # another minute on the free host asking the same question.
            msg = str(body.get("message") or "")
            return 0 if "No token transfers" in msg else None

        me = (holder or "").lower()
        for row in rows:
            if (row.get("to") or "").lower() != me:
                continue
            try:
                return int(row.get("timeStamp") or 0) or None
            except (TypeError, ValueError):
                return None
        # Rows came back but none were incoming inside this page. Not an
        # answer -- fall through to the free host rather than claim one.
        return None

    async def token_entry(self, ca: str, holder: str, max_pages: int = 3) -> int | None:
        """When this holder first received this token, or None if unknowable.

        The anchor the dormancy and freshness labels hang off. On Solana it is
        one call against the holder's token account; here it is the holder's
        transfer history for this token, newest first, so the FIRST one is on
        the last page.

        None rather than the oldest thing seen, which is the whole point. A
        full page means there are older transfers that were not read, and
        taking the oldest visible would date a holder's entry to whenever this
        happened to stop looking -- turning a two-year holder into a fresh one
        and inventing a dormancy gap that never existed. Measured on PEPE: its
        top holders all return a full first page, so this genuinely does not
        know for them, and says so.

        The same rule as enrich's firstTxTs, which only claims an age when the
        page it read was not full.
        """
        # Bounded by a clock, because on Base this is the single most expensive
        # call in a scan and nothing else was stopping it.
        #
        # Measured on DEGEN, per holder: 18, 19, 20, 22, 57, 58, 101 seconds.
        # A fifty-holder scan spends most of an hour here, which is why a Base
        # /scan timed out having read twelve wallets in four minutes while the
        # same scan on Ethereum finished in 105 seconds. The query is the
        # reason -- filtering one holder's transfers down to one token is cheap
        # on a token with thousands of transfers and brutal on one with
        # millions, and Base's popular tokens are all the second kind.
        #
        # Giving up early costs a field that is ALREADY allowed to be missing:
        # None here means "not knowable", the labels that read it skip the
        # holder, and that path is exercised constantly because a full first
        # page produces the same None. So the deadline degrades a scan; the
        # absence of one was killing it.
        # The paid API first, when there is a key. Same data, 10 to 16 times
        # faster on the holders that actually hold the token -- and it answers
        # the question BETTER, not just quicker: sorted oldest-first, the first
        # incoming row IS the entry, so there is no full-page ambiguity and no
        # paging. See PRO_KEY for what this deliberately is not used for.
        if PRO_KEY and self.chain.chain_id:
            got = await self._pro_entry(ca, holder)
            if got is not None:
                # 0 means "definitely never received it". That is an answer, so
                # it short-circuits the slow path -- but it goes out as None,
                # because the callers read an int as a timestamp and 0 would
                # date every such holder's entry to 1970.
                return got or None

        deadline = time.time() + ENTRY_DEADLINE
        params, oldest = {"token": ca, "filter": "to"}, None
        for _ in range(max_pages):
            if time.time() > deadline:
                return None
            try:
                page = await self._scan(f"/addresses/{holder}/token-transfers",
                                        timeout=ENTRY_TIMEOUT, **params)
            except Exception:
                return None
            items = (page or {}).get("items") or []
            if not items:
                # The history ended here, so whatever was found on the pages
                # before this one IS the first acquisition. This used to break
                # and return None, throwing away a perfectly good answer and
                # dropping the dormancy label for that holder -- a miss in the
                # safe direction, but still a miss.
                return oldest
            stamps = [_when(i.get("timestamp")) for i in items]
            stamps = [s for s in stamps if s]
            if stamps:
                oldest = min(stamps) if oldest is None else min(oldest, min(stamps))
            nxt = (page or {}).get("next_page_params")
            if not nxt:
                return oldest      # the end of the history: this really is first
            params = {"token": ca, "filter": "to", **nxt}
        # Ran out of pages with more still behind them.
        return None

    async def get_holders(self, ca: str, *, top_n: int = 50, max_pages: int = 3,
                          deadline: float = HOLDER_DEADLINE, on_progress=None) -> "HolderPage":
        """The biggest holders, in the shape a scan already reads.

        Contracts are excluded rather than ranked. The largest holder of almost
        every ERC-20 is its own liquidity pool, and the ones after it are
        bridges, staking contracts and the router -- so a card that ranked them
        would open by reporting that Uniswap owns 40% of the token, which is
        true, useless, and reads as a concentration warning.

        Blockscout 500s on this endpoint intermittently -- four calls, one
        failure, measured on Base -- so _scan's single retry is doing real work
        here rather than being defensive for its own sake.

        There are no token accounts on an EVM chain: a holder is an address, so
        n_accounts is always one and there is no owner-to-account collapse to
        do. native_balance is left at zero rather than guessed; it would cost
        one call per holder, and nothing on an EVM card reads it yet.
        """
        # Bounded in wall-clock, and it says what it is doing.
        #
        # Reported live: a /scan on Base failed with the explorer refusing, and
        # the retry then sat at 0% under "Reading the holder list" for long
        # enough to look dead. It was not dead -- this endpoint 500s
        # intermittently on Base, each attempt waits 25 seconds, _scan retries
        # once, and three pages of that is over two minutes of silence. A bar
        # that has not moved is indistinguishable from a bot that has stopped,
        # so this now reports every page and gives up on a clock rather than
        # only on a page count.
        say = on_progress or (lambda _msg: None)
        started = time.time()
        rows, params, answered = [], {}, False
        # WHAT A LATER PAGE COST (Track D, 2026-10-14: "pagination failures
        # ... never read as success"). The pages that answered are kept --
        # below -- but a list cut short by a refusal or the clock was
        # handed on as if it were the whole top N, and the run read
        # COMPLETE. Said on the page (`HolderPage.partial_why`), so the scan
        # is PARTIAL and Rescan all asks again.
        partial_why = failed = None
        for page_no in range(1, max_pages + 1):
            if time.time() - started > deadline:
                print(f"[{self.chain.key} holders] {ca[:10]} out of time after "
                      f"{page_no - 1} page(s)")
                if answered:
                    partial_why = (f"{self.chain.name}'s holder list ran out "
                                   f"of time after {page_no - 1} page(s); "
                                   f"later pages were not read")
                break
            say(f"Reading the holder list (page {page_no})")
            page, failed = None, None
            # Kept trying while there is time, rather than twice and out.
            #
            # Measured on Base: this endpoint answered 6 of 8 calls, and the two
            # failures were CONSECUTIVE (a 500 then a timeout). Two attempts is
            # not enough against that -- it is roughly a one-in-sixteen chance
            # of reporting "the explorer would not answer" about a token that
            # is perfectly readable a second later, which is exactly what kept
            # happening. The deadline, not the attempt count, is what stops it.
            for attempt in range(1, HOLDER_TRIES + 1):
                try:
                    page = await self._scan(f"/tokens/{ca}/holders",
                                            timeout=HOLDER_TIMEOUT, **params)
                    answered = True
                    break
                except Exception as e:
                    failed = e
                    print(f"[{self.chain.key} holders]", ca[:10],
                          f"attempt {attempt}", type(e).__name__, redact(e)[:70])
                    if answered or time.time() - started > deadline:
                        break
                    if attempt < HOLDER_TRIES:
                        say(f"The explorer refused — retrying ({attempt} of "
                            f"{HOLDER_TRIES - 1})")
                        await asyncio.sleep(min(2 * attempt, 5))
            if page is None:
                # A refusal on a later page is not a refusal of the read: the
                # rows already in hand are real, and returning them beats
                # throwing away two good pages over a bad third -- said as
                # a gap, never as the whole list.
                if answered:
                    partial_why = (f"{self.chain.name}'s explorer refused "
                                   f"holder page {page_no} after "
                                   f"{page_no - 1} answered "
                                   f"({type(failed).__name__ if failed else 'no answer'}); "
                                   f"later holders were not read")
                    break
                print(f"[{self.chain.key} holders]", ca[:10], "gave up",
                      type(failed).__name__ if failed else "?")
                break
            # AN ANSWER WE CANNOT READ is the explorer's, not a token with
            # no holders and not our bug: the first page raises as itself,
            # a later one is a gap like a refusal.
            items = page.get("items") if isinstance(page, dict) else None
            if items is None and isinstance(page, dict):
                items = []
            if not isinstance(items, list):
                if page_no == 1:
                    raise MalformedResponse(
                        f"{self.chain.name}'s explorer answered the holder "
                        f"list in a shape RayTrack could not read (could not "
                        f"read the answer)")
                partial_why = (f"{self.chain.name}'s explorer answered holder "
                               f"page {page_no} in a shape RayTrack could not "
                               f"read; later holders were not read")
                break
            rows += items
            nxt = (page or {}).get("next_page_params")
            # Stop as soon as enough NON-contract rows are in hand, rather than
            # after a fixed number of pages. Contracts are dropped below, so
            # the old count fetched three pages for every token whether or not
            # the first one already held fifty real holders -- two wasted calls
            # against a free explorer on the common case, where pools are a
            # handful of rows rather than two thirds of them.
            kept = sum(1 for r in rows
                       if not ((r.get("address") or {}).get("is_contract")
                               or str((r.get("address") or {}).get("hash")
                                      or "").lower() in BURNED))
            if not items or not nxt or kept >= top_n:
                break
            params = dict(nxt)

        # Not one page answered, which is a refusal and not an empty token.
        #
        # Returning an empty page here sent scan.py down its "No holders found.
        # Check the mint address." path -- about BRETT, which has 948,041 of
        # them. This endpoint 500s intermittently on Base (four calls, one
        # failure, measured) and _scan's retry does not always win, so the
        # difference has to be raised rather than inferred from an empty list.
        if not answered:
            # A body that is not JSON is the explorer ANSWERING badly (an
            # HTML error page with a 200), not refusing -- its own outcome.
            if isinstance(failed, ValueError):
                raise MalformedResponse(
                    f"{self.chain.name}'s explorer answered the holder list "
                    f"with something that is not JSON (could not read the "
                    f"answer)")
            raise RuntimeError(
                f"{self.chain.name}'s explorer would not answer for this "
                "token's holders — that is the explorer refusing, not a token "
                "with no holders. Worth trying again in a moment.")

        out = HolderPage(total_accounts=len(rows), unique_owners=len(rows),
                         partial_why=partial_why)
        for row in rows:
            who = row.get("address") or {}
            addr = who.get("hash")
            if not addr:
                continue
            try:
                amount = int(row.get("value") or 0)
            except (TypeError, ValueError):
                continue
            if amount <= 0:
                continue

            kind = None
            if addr.lower() in BURNED:
                # Burned supply is nobody's: PEPE's 0x...dEaD ranked tenth as
                # a "normal" holder with 1.6% (2026-10-26).
                kind = "burned"
            elif who.get("is_contract"):
                # Named where the explorer knows the name, so the excluded list
                # reads as "the pool" rather than as an address nobody can place.
                kind = (who.get("name") or "").strip() or "contract"
            elif is_contract_like(addr):
                kind = "router"
            if kind:
                out.excluded_amount += amount
                if len(out.excluded) < 12:
                    out.excluded.append({"owner": addr, "kind": kind, "amount": amount})
                continue

            out.holders.append(Holder(owner=addr, amount=amount,
                                      token_account=addr, n_accounts=1,
                                      native_balance=0))
            if len(out.holders) >= top_n:
                break
        return out


    async def transfers(self, wallet: str, max_pages: int = 3,
                        since: int = 0) -> list[dict]:
        """This wallet's token movements, newest first.

        The raw material for a trading record. Bounded by pages rather than by
        time because the explorer pages newest-first and there is no way to ask
        it for a window -- so `since` stops the walk early once the rows are
        older than the window being asked about, and the page cap stops it on a
        wallet that trades a hundred times a day.
        """
        out, params = [], {}
        for _ in range(max_pages):
            try:
                page = await self._scan(f"/addresses/{wallet}/token-transfers",
                                        timeout=HOLDER_TIMEOUT, **params)
            except Exception as e:
                print(f"[{self.chain.key} transfers]", wallet[:10],
                      type(e).__name__, redact(e)[:70])
                break
            items = (page or {}).get("items") or []
            out += items
            if since and items:
                oldest = min((_when(i.get("timestamp")) or 0) for i in items)
                if oldest and oldest < since:
                    break
            nxt = (page or {}).get("next_page_params")
            if not items or not nxt:
                break
            params = dict(nxt)
        return out

    async def worth(self, owner: str, budget: float = WORTH_BUDGET) -> dict:
        """What the wallet is worth: the real total when it can be had in time,
        the native floor when it cannot.

        This exists because the alert path was reading the floor ALWAYS, on the
        strength of one measurement taken on the worst wallet available. An
        Ethereum card went out reading "Wallet holds at least $1.0k -- ETH
        alone" about a wallet holding $9,275, most of it the token the card was
        reporting on. Both sentences were true; only one of them was useful,
        and the reader had no way to get from the first to the second.

        The measurement was right about vitalik.eth and wrong about everybody
        else. Re-timed on 2026-09-07 against ordinary buyers rather than the
        most airdropped address on the chain:

            ordinary wallet, Ethereum      0.8s   3 priced holdings
            ordinary wallet, Base          1.4s   0 priced, 6 unpriced
            vitalik.eth, Base             27.4s   thousands of dust rows
            WETH's own contract          125.5s   gave up with a 524

        So the expensive case is real and rare, and a clock separates it from
        the ordinary one better than a blanket refusal does. Inside the budget
        the card gets a total and a holdings list; past it, the floor -- which
        is the same sentence the card printed before, now reserved for the
        wallets that actually earn it.

        The budget is deliberately well under the judge's PRICE_BUDGET, because
        the floor read still has to happen afterwards and the sweep is shared
        with every other watch on the chain.
        """
        try:
            full = await asyncio.wait_for(self.portfolio_priced(owner), budget)
            # A floor coming back from the priced read is still a better floor
            # than the native one -- it carries the holdings list.
            if full.get("usdKnown") or full.get("pricedTokensUsd"):
                return full
        except asyncio.TimeoutError:
            print(f"[{self.chain.key} worth] {owner[:10]} priced read past "
                  f"{budget:.0f}s — falling back to the native floor")
        except Exception as e:
            print(f"[{self.chain.key} worth]", owner[:10], type(e).__name__, redact(e)[:90])
        return await self.portfolio(owner)

    async def portfolio_priced(self, owner: str) -> dict:
        """Everything the wallet holds, priced. For the paths that can wait.

        Slow on one kind of wallet, and `worth` above is what decides whether
        this path or the floor is the one an alert gets. The measurement that
        made this look unusable everywhere:
        On 2026-09-07 this endpoint answered for vitalik.eth with 7,990 token
        rows and 3.2MB in 34.3 seconds on Ethereum, and 3,496 rows in 30.1
        seconds on Base. The judge's ENTIRE price budget is thirty seconds, so
        a single one of these would spend it and stall the sweep behind it --
        and the sweep is shared with every other watch on the chain.

        Airdrop dust is the reason. Any EVM wallet with a history carries
        thousands of worthless tokens and the explorer returns every one, so
        the cost scales with how spammed a wallet is rather than with how much
        it holds. CLAUDE.md called this "verified working", which was true and
        left out the part that decides where it can be used.

        What it left out in the other direction is that the wallets in that
        measurement are not the wallets this reads. An address that has just
        bought a token off a pool is usually three or four priced rows and
        under two seconds -- so the rule is a clock, not a ban, and it lives in
        `worth` so one function decides it for every caller.

        Unpriced tokens are counted, never valued. A holding the explorer has
        no rate for is not worth zero; it is worth an unknown amount, and the
        difference is the whole reason usdKnown exists.
        """
        try:
            body = await self._scan(f"/addresses/{owner}/token-balances")
        except Exception as e:
            print(f"[{self.chain.key} priced]", owner[:10], type(e).__name__, redact(e)[:90])
            return {"usdKnown": False, "priceError": type(e).__name__}

        rows = body if isinstance(body, list) else ((body or {}).get("items") or [])
        positions, unpriced = [], 0
        for row in rows:
            tok = row.get("token") or {}
            rate = tok.get("exchange_rate")
            if not rate:
                unpriced += 1
                continue
            try:
                qty = int(row.get("value") or 0) / (10 ** int(tok.get("decimals") or 18))
                usd = qty * float(rate)
            except (TypeError, ValueError):
                unpriced += 1
                continue
            if usd <= 0:
                continue
            positions.append({"symbol": (tok.get("symbol") or "?").strip(),
                              "address": tok.get("address_hash") or tok.get("address"),
                              "qty": qty, "usd": usd})

        positions.sort(key=lambda p: -p["usd"])
        held = sum(p["usd"] for p in positions)

        # The native balance is not in this endpoint and has to be added, or a
        # wallet holding nothing but ETH reads as worth nothing at all.
        native = await self.portfolio(owner)

        if native.get("solOnlyUsd") is None:
            # Half the answer, reported as half. The token side read and the
            # native side did not, so the sum is short by an unknown amount of
            # ETH -- which makes it a floor, not a total, and floor is a state
            # worth.reading() already has. Returning usdKnown here would print
            # "Wallet worth $9,275 across 3 positions" for a wallet that also
            # holds ten ETH nobody managed to read.
            return {
                "usdKnown": False,
                "priceError": native.get("priceError") or f"no {self.native} balance",
                "pricedTokensUsd": held,
                "positions": positions,
                "positionCount": len(positions),
                "unpricedCount": unpriced,
                "nativeSymbol": self.native,
            }

        total = held + (native.get("solOnlyUsd") or 0)

        return {
            "usdKnown": True,
            "priceError": None,
            "usdTotal": total,
            "positions": positions,
            "positionCount": len(positions),
            # Said rather than swallowed: a total that skipped four hundred
            # holdings is a different number from one that skipped none, and
            # only the card can decide whether that matters to the reader.
            "unpricedCount": unpriced,
            "solOnlyUsd": native.get("solOnlyUsd"),
            "nativeSymbol": self.native,
        }


def _when(stamp) -> int:
    """Blockscout hands back ISO-8601; everything here works in epoch seconds."""
    if not stamp:
        return 0
    try:
        import calendar
        return calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return 0


def parse_swaps(logs: list[dict], token: str, quote: str,
                token_decimals: int, quote_decimals: int,
                quote_usd: float, chain: str = None) -> list[dict]:
    """Buys of `token` out of one pool's logs.

    A buy is the pool receiving the quote asset and paying out the token. Which
    side is which comes from the addresses themselves: Uniswap orders a pair by
    the two token addresses, so the smaller one is token0 on every pool shape
    here, and no extra call is needed to find out.
    """
    token_is_0 = token.lower() < quote.lower()
    out = []
    for lg in logs:
        topics = lg.get("topics") or []
        if not topics or topics[0] not in SWAP_TOPICS:
            continue
        w = _words(lg.get("data"))
        try:
            if topics[0] == V3_SWAP:
                if len(w) < 2:
                    continue
                a0, a1 = _i256(w[0]), _i256(w[1])
                token_delta = a0 if token_is_0 else a1
                quote_delta = a1 if token_is_0 else a0
                # The pool paying the token out is somebody buying it.
                if token_delta >= 0 or quote_delta <= 0:
                    continue
                got, paid = -token_delta, quote_delta
            else:
                if len(w) < 4:
                    continue
                in0, in1, out0, out1 = (_u256(w[0]), _u256(w[1]),
                                        _u256(w[2]), _u256(w[3]))
                got = out0 if token_is_0 else out1
                paid = in1 if token_is_0 else in0
                if got <= 0 or paid <= 0:
                    continue
        except Exception:
            continue

        usd = paid / (10 ** quote_decimals) * quote_usd
        out.append({
            "wallet": None,                  # the signer, fetched only if big
            "recipient": _addr(topics[-1]) if len(topics) > 2 else None,
            "mint": token,
            "qty": got / (10 ** token_decimals),
            "usd": usd,
            "sig": lg.get("transactionHash"),
            "block": int(lg.get("blockNumber"), 16) if lg.get("blockNumber") else 0,
            # Carried on the leg rather than inferred later. Every card, link
            # and explorer lookup downstream reads this, and the address it
            # would otherwise be re-derived from cannot answer the question.
            "chain": chain or chains.DEFAULT_EVM.key,
        })
    return out


# Contracts that receive tokens on somebody else's behalf. A pool log names
# the recipient, and on Base that is usually one of these -- so a leg whose
# signer could not be read must be dropped rather than attributed to whatever
# the log said. Routers hold real ETH balances and transact constantly, which
# is exactly the shape of a wallet this bot would call a whale.
NOT_A_PERSON = {
    "0x2626664c2603336e57b271c5c0b26f421741e481",  # Uniswap SwapRouter02
    "0x6ff5693b99212da76ad316178a184ab56d299b43",  # Uniswap UniversalRouter
    "0x198ef79f1f515f02dfe9e3115ed9fc07183f02fc",  # Uniswap UniversalRouter v1.2
    "0xcf77a3ba9a5ca399b7c97c74d54e5b1beb874e43",  # Aerodrome Router
    "0x6cb442acf35158d5eda88fe602221b67b400be3e",  # Aerodrome Slipstream Router
    "0x3fc91a3afd70395cd496c647d5a6cc9d4b2b7fad",  # Universal Router (multichain)
    "0x1111111254eeb25477b68fb85ed929f73a960582",  # 1inch v5
    "0x6a000f20005980200259b80c5102003040001068",  # ParaSwap v6
    "0x0000000000001ff3684f28c67538d4d072c22734",  # 0x AllowanceHolder
    "0xdef1c0ded9bec7f1a1670819833240f027b25eff",  # 0x Exchange Proxy
}


# Where tokens go to be destroyed: not a holder, and not circulating.
BURNED = {
    "0x000000000000000000000000000000000000dead",
    "0x0000000000000000000000000000000000000000",
}


def is_contract_like(address: str) -> bool:
    return (address or "").lower() in NOT_A_PERSON


# What this class was called when Base was the only EVM chain. Kept because the
# sweep and app.py open one by name, and because an alias costs nothing next to
# a rename that has to land everywhere at once to keep the watches running.
# `EvmChain(client)` with no chain is a Base client, exactly as before.
Base = EvmChain


async def resolve_signers(base: "EvmChain", legs: list[dict], limit: int = 8) -> list[dict]:
    """Turn recipients into signers, for the few legs worth alerting on.

    One call each, so it runs only over legs that already cleared the size
    floor. A leg whose signer will not read is DROPPED, not attributed to the
    recipient: the recipient is usually a router, a router holds real ETH and
    trades constantly, and the alert would have announced Uniswap as a whale
    that just bought. Missing a buy is a cost; naming the wrong buyer is a lie.
    """
    todo = legs[:limit]
    got = await asyncio.gather(*(base.tx_sender(l["sig"]) for l in todo),
                               return_exceptions=True)
    for leg, who in zip(todo, got):
        leg["wallet"] = who if isinstance(who, str) else None
    for leg in legs[limit:]:
        leg["wallet"] = None      # past the cap: not read, so not claimed
    return [l for l in legs
            if l.get("wallet") and not is_contract_like(l["wallet"])]

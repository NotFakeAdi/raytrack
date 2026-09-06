"""Base, answering the same three questions Solana does.

The watch asks three things about whoever just bought: how long had this wallet
been asleep, how new is it, and how much is it worth. On Solana all three come
from Helius. On Base none of them do, and every vendor that offers the
equivalent wants an account and a card.

So this uses two things that need neither:

  Blockscout   base.blockscout.com, an Etherscan-shaped explorer API. A
               wallet's transaction list with timestamps answers dormancy and
               age; the address endpoint carries the native balance and the
               ETH price alongside it, which is the size floor.
  Public RPC   mainnet.base.org, for eth_getLogs against a pool. Base has no
               webhook the way Helius does, so buys are polled rather than
               pushed -- one call per pool per sweep, whatever the volume.

Both are rate-limited and free, which is the trade being made: a watch on Base
notices a buy within about half a minute rather than within a second, and the
size floor is a floor rather than a full portfolio. Everything the cards say
about that is already written for it -- worth.reading() has had a "floor" state
since the Solana index started refusing.
"""
import asyncio
import os
import re
import time

import httpx

# 0x and forty hex digits, which no base58 mint can look like -- so one regex
# each is enough to tell the two chains apart without asking anybody.
EVM_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
B58_ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")

RPC = os.getenv("BASE_RPC_URL", "https://mainnet.base.org")
SCAN = os.getenv("BASE_SCAN_URL", "https://base.blockscout.com/api/v2")

# Base makes a block every two seconds, so a sweep covers a few hundred. The
# cap is what one eth_getLogs will answer for without being refused.
MAX_BLOCK_SPAN = 2000
BLOCK_SECONDS = 2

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


# What Base pools quote in, and to how many places. USDC has six, not
# eighteen, and defaulting to eighteen would price every USDC-quoted buy at a
# trillionth of its size -- which reads as no buys at all rather than as an
# error.
QUOTES = {
    "0x4200000000000000000000000000000000000006": ("WETH", 18),
    "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913": ("USDC", 6),
    "0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca": ("USDbC", 6),
    "0x50c5725949a6f0c72e6c4a641f24049a917db0cb": ("DAI", 18),
    "0xc1cba3fcea344f92d9239c08c0568f6f2f0ee452": ("wstETH", 18),
}


def quote_decimals(address: str) -> int:
    return QUOTES.get((address or "").lower(), ("", 18))[1]


def chain_of(address: str) -> str | None:
    """"base", "solana", or None when it is not an address at all."""
    a = (address or "").strip()
    if EVM_ADDRESS.match(a):
        return "base"
    if B58_ADDRESS.match(a):
        return "solana"
    return None


def is_evm(address: str) -> bool:
    return bool(EVM_ADDRESS.match((address or "").strip()))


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


class Base:
    """One client for both endpoints, so a sweep opens no connections of its own."""

    def __init__(self, client: httpx.AsyncClient):
        self.c = client
        self.calls = 0

    # ---------------- chain ----------------

    async def rpc(self, method: str, params: list):
        self.calls += 1
        r = await self.c.post(RPC, json={"jsonrpc": "2.0", "id": 1,
                                         "method": method, "params": params},
                              timeout=20)
        r.raise_for_status()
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
            print("[base decimals]", token[:10], type(e).__name__, str(e)[:80])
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

    async def _scan(self, path: str, attempt: int = 0, **params):
        """One explorer call, retried once on a server error.

        A free explorer returns the occasional 500, and every one of those
        costs a real answer: no history means no dormancy, which means a
        dormant wallet buys and nothing is said. One retry after a pause turns
        most of them into an answer; more than one would just queue behind
        whatever is actually wrong.
        """
        self.calls += 1
        try:
            r = await self.c.get(f"{SCAN}{path}", params=params, timeout=25)
            r.raise_for_status()
            return r.json()
        except Exception:
            if attempt >= 1:
                raise
            await asyncio.sleep(2)
            return await self._scan(path, attempt + 1, **params)

    async def coin_price(self) -> float | None:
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
            print("[base coin price]", type(e).__name__, str(e)[:90])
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
            print("[base nonce]", owner[:10], type(e).__name__, str(e)[:80])

        rows = []
        try:
            page = await self._scan(f"/addresses/{owner}/transactions",
                                    filter="from")
            rows = (page or {}).get("items") or []
        except Exception as e:
            print("[base enrich]", owner[:10], type(e).__name__, str(e)[:90])
            return {"address": owner, "txCount": count, "txCountExact": exact,
                    "recentTs": [], "enrichedAt": int(time.time())}

        ts = sorted((_when(r.get("timestamp")) for r in rows), reverse=True)
        ts = [t for t in ts if t]
        if not exact:
            count = len(ts)

        return {
            "address": owner,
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
            print("[base portfolio]", owner[:10], type(e).__name__, str(e)[:90])
            return {"usdKnown": False, "priceError": type(e).__name__}

        wei = int((row or {}).get("coin_balance") or 0)
        rate = float((row or {}).get("exchange_rate") or 0)
        if not rate:
            return {"usdKnown": False, "priceError": "no ETH price"}
        # Reported as a floor, never as a total: usdKnown stays false and the
        # figure goes in as the native-balance floor, which is exactly the
        # state worth.reading() calls "floor".
        return {"usdKnown": False, "priceError": None,
                "solOnlyUsd": wei / 1e18 * rate, "nativeSymbol": "ETH"}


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
                quote_usd: float) -> list[dict]:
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
            "chain": "base",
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


def is_contract_like(address: str) -> bool:
    return (address or "").lower() in NOT_A_PERSON


async def resolve_signers(base: "Base", legs: list[dict], limit: int = 8) -> list[dict]:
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

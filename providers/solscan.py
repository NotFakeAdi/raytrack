"""Solscan Pro API v2: a SECOND Solana index, behind Helius, never instead of it.

What it would add: a wallet's DeFi activities with the swap already resolved
(`routers`: what left, what arrived, and a USD `value`), SPL and SOL transfers
with a `flow`, token accounts and a priced portfolio -- one index Helius does
not share an outage with.

Measured 2026-09-18 with the SOLSCAN_API_KEY supplied: the key authenticates
(no "invalid token"), and EVERY account and token endpoint answers
`401 "Unauthorized: Please upgrade your api key level."` The legacy
public-api host and v1.0 paths are gone (404). So on this key Solscan is
configured and UNSUPPORTED by plan: the first refusal is remembered for six
hours, every caller in that time gets UNSUPPORTED at once with the reason,
and the backfill moves on to the next provider in the plan. Nothing is
retried against a plan that cannot answer.

The request shapes and the normalisation below follow Solscan's v2 docs and
are pinned by fixture tests; they have not been seen against a live answer,
and the report says so.
"""
from __future__ import annotations

from .core import OK, UNSUPPORTED, Provider, Result

PROVIDER = Provider("solscan", ("SOLSCAN_API_KEY",), rps=2.0, concurrency=1,
                    tries=2)

BASE = "https://pro-api.solscan.io/v2.0"
PAGE = 100
PLAN_SCOPE = "plan"
NATIVE = {"So11111111111111111111111111111111111111111",
          "So11111111111111111111111111111111111111112"}
#: Every stablecoin `audit.watch.STABLE_MINTS` values at a dollar. USD1 and
#: CASH were missing (review of the 2026-10-20 accuracy branch): a swap
#: quoted in either was token-for-token here -- two unpriced legs -- while
#: the webhook's own reader priced it.
STABLES = {"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
           "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
           "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB": "USD1",
           "CASHx9KJUStyftLFWGvEVf59SGeG9sh5FfcnZMVPCASH": "CASH"}


def _headers() -> dict:
    return {"token": PROVIDER.key() or "", "accept": "application/json"}


async def _get(path: str, params: dict, *, feature: str, wallet: str,
               priority: int = 5) -> Result:
    if PROVIDER.configured and PROVIDER.is_unsupported(PLAN_SCOPE):
        return Result(UNSUPPORTED, provider="solscan",
                      why="this Solscan key's plan does not include the "
                          "account endpoints (Pro API v2 answered 401: "
                          "upgrade your api key level)")

    def parse(b):
        if isinstance(b, dict) and b.get("success") is False:
            from .core import Refused
            raise Refused(str((b.get("errors") or {}).get("message")
                              or "Solscan refused")[:160])
        return (b or {}).get("data")

    r = await PROVIDER.request("GET", f"{BASE}{path}", params=params,
                               headers=_headers(), feature=feature,
                               chain="solana", entity=wallet,
                               priority=priority, parse=parse)
    if r.state == UNSUPPORTED:
        PROVIDER.mark_unsupported(PLAN_SCOPE, 6 * 3600)
    return r


async def probe_plan() -> str:
    """One call to learn whether this key's plan serves account endpoints.

    Solscan is only the SECOND Solana index, so with Helius healthy nothing
    ever called it, the refusal was never seen, and /health went on printing
    "ok" for a provider that can answer nothing. A single cheap request at
    boot settles it; the answer is cached on disk for six hours, so a crash
    loop does not become a probe loop. No key, no call.
    """
    if not PROVIDER.configured:
        return "unavailable"
    if PROVIDER.is_unsupported(PLAN_SCOPE):
        return "unsupported"
    r = await _get("/account/transfer",
                   {"address": "So11111111111111111111111111111111111111112",
                    "page": "1", "page_size": "10"},
                   feature="plan_probe", wallet="probe", priority=9)
    return r.state


async def defi_activities(wallet: str, *, before_ts: int | None = None,
                          priority: int = 5) -> Result:
    params = {"address": wallet, "page": "1", "page_size": str(PAGE),
              "sort_by": "block_time", "sort_order": "desc",
              "activity_type[]": ["ACTIVITY_TOKEN_SWAP",
                                  "ACTIVITY_AGG_TOKEN_SWAP"]}
    if before_ts:
        params["block_time[]"] = ["0", str(int(before_ts))]
    return await _get("/account/defi/activities", params, feature="history",
                      wallet=wallet, priority=priority)


async def transfers(wallet: str, *, before_ts: int | None = None,
                    priority: int = 5) -> Result:
    params = {"address": wallet, "page": "1", "page_size": str(PAGE),
              "sort_by": "block_time", "sort_order": "desc",
              "exclude_amount_zero": "true"}
    if before_ts:
        params["block_time[]"] = ["0", str(int(before_ts))]
    return await _get("/account/transfer", params, feature="history",
                      wallet=wallet, priority=priority)


async def portfolio(wallet: str, *, priority: int = 5) -> Result:
    r = await _get("/account/portfolio", {"address": wallet},
                   feature="holdings", wallet=wallet, priority=priority)
    if not r.ok:
        return r
    d = r.data or {}
    rows = []
    nb = d.get("native_balance") or {}
    if nb.get("balance"):
        rows.append({"token": None, "native": True, "symbol": "SOL",
                     "qty": float(nb.get("balance") or 0),
                     "price_usd": nb.get("token_price"),
                     "usd": nb.get("token_value")})
    for t in d.get("tokens") or []:
        qty = float(t.get("balance") or 0)
        if qty <= 0:
            continue
        rows.append({"token": t.get("token_address"), "native": False,
                     "symbol": t.get("token_symbol"), "qty": qty,
                     "price_usd": t.get("token_price"),
                     "usd": t.get("token_value")})
    return Result(OK, {"rows": rows, "more": False}, provider="solscan")


def _amt(raw, dec) -> float:
    try:
        return float(raw or 0) / (10 ** int(dec or 0))
    except (TypeError, ValueError):
        return 0.0


def _quote(mint: str | None) -> str | None:
    if mint in NATIVE:
        return "native"
    if mint in STABLES:
        return "stable"
    return None


def normalise(wallet: str, swaps: list, moves: list) -> dict:
    """Solscan activities + transfers -> the canonical {legs, transfers, funding}.

    A swap's `routers.token1` is what left the wallet and `token2` what
    arrived. The quote side is valued the way every other leg is (SOL at the
    hour's price, stables at a dollar); a token-for-token swap takes
    Solscan's own USD `value` for both halves, or is two unpriced legs.
    Transfers that belong to a swap are dropped -- they ARE the swap.
    """
    legs, transfers, funding = [], [], []
    swap_tx = set()
    oldest = newest = None
    for a in swaps or []:
        sig, ts = a.get("trans_id"), int(a.get("block_time") or 0)
        rt = a.get("routers") or {}
        t1, t2 = rt.get("token1"), rt.get("token2")
        if not sig or not ts or not t1 or not t2:
            continue
        swap_tx.add(sig)
        oldest = ts if oldest is None else min(oldest, ts)
        newest = ts if newest is None else max(newest, ts)
        out_q = _amt(rt.get("amount1"), rt.get("token1_decimals"))
        in_q = _amt(rt.get("amount2"), rt.get("token2_decimals"))
        base = {"sig": sig, "wallet": wallet, "ts": ts, "slot": a.get("block_id"),
                "venue": a.get("platform") if isinstance(a.get("platform"), str)
                else None, "type": "SWAP"}
        q1, q2 = _quote(t1), _quote(t2)
        value = a.get("value")
        if q1 and not q2:
            legs.append({**base, "mint": t2, "side": "buy", "qty": in_q,
                         "sol": out_q if q1 == "native" else 0.0,
                         "usd_quote": out_q if q1 == "stable" else 0.0,
                         "unpriced": False, "usd": None})
        elif q2 and not q1:
            legs.append({**base, "mint": t1, "side": "sell", "qty": out_q,
                         "sol": in_q if q2 == "native" else 0.0,
                         "usd_quote": in_q if q2 == "stable" else 0.0,
                         "unpriced": False, "usd": None})
        elif not q1 and not q2:
            usd = float(value) if value is not None else None
            for mint, side, qty in ((t2, "buy", in_q), (t1, "sell", out_q)):
                legs.append({**base, "mint": mint, "side": side, "qty": qty,
                             "sol": 0.0, "usd_quote": 0.0,
                             "unpriced": usd is None, "usd": usd,
                             "usd_basis": "solscan_value_at_trade"
                             if usd is not None else None})
    for m in moves or []:
        sig, ts = m.get("trans_id"), int(m.get("block_time") or 0)
        if not sig or not ts or sig in swap_tx:
            continue
        oldest = ts if oldest is None else min(oldest, ts)
        newest = ts if newest is None else max(newest, ts)
        mint = m.get("token_address")
        inbound = m.get("flow") == "in"
        qty = _amt(m.get("amount"), m.get("token_decimals"))
        if qty <= 0:
            continue
        other = m.get("from_address") if inbound else m.get("to_address")
        q = _quote(mint)
        if q:
            funding.append({
                "sig": sig, "ts": ts, "src": other if inbound else wallet,
                "dst": wallet if inbound else other,
                "asset": "SOL" if q == "native" else STABLES.get(mint),
                "amount": qty, "usd": qty if q == "stable" else None,
                "kind": "funding_in" if inbound else "funding_out",
                "signer": None, "tx_type": m.get("activity_type"),
                "source": "solscan"})
            continue
        minted = m.get("activity_type") == "ACTIVITY_SPL_MINT" and inbound
        transfers.append({
            "sig": sig, "ts": ts, "wallet": wallet, "token": mint,
            "direction": "in" if inbound else "out", "counterparty": other,
            "qty": qty, "kind": "mint" if minted else
            ("transfer_in" if inbound else "transfer_out"),
            "why": ("Solscan reports an SPL mint to this wallet" if minted else
                    "origin unknown — not classified as an airdrop"
                    if inbound else ""),
            "tx_type": m.get("activity_type"), "source": "solscan",
            "signer": None, "recipients": None,
            "usd": m.get("value"), "confidence": "high"})
    return {"legs": legs, "transfers": transfers, "funding": funding,
            "oldest_ts": oldest, "newest_ts": newest}

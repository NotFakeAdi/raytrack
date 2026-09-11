"""§16: who put money into this deployer, bounded.

The pattern §14 calls the highest-value one is a rich wallet funding a fresh
wallet that deploys minutes later. Finding it means answering one question --
"where did this wallet's money come from" -- and answering it cheaply enough
to run on a candidate rather than on every deployment.

**One hop by default.** §16 allows two or three "where practical", but the
first hop is where the evidence is: the wallet that funded a fresh deployer
directly is the relationship. Each further hop multiplies the calls and dilutes
the claim, and §51 forbids crawling an unlimited graph. `MAX_HOPS` is the
ceiling and the default is 1.

**A CEX is not a funder** (§17). `A -> Binance -> B` is sharing a bank, and an
exchange hop terminates the walk rather than scoring low -- `intel/funding.py`
already carries that rule for wallet relationships and it is the same rule.
The edge is still stored, flagged `is_exchange`, because knowing the money
came from an exchange is a real answer; it is just not a relationship.

WHAT EACH CHAIN CAN ANSWER, measured 2026-09-10
-----------------------------------------------
    solana              yes -- the wallet's oldest signature is its funding
    ethereum, base      yes -- Blockscout lists incoming transactions
    bnb, robinhood      NO explorer exists, so no funding trace

That last row is not a bug to work around. Those chains can name a deployer
(the RPC route needs no index) but cannot walk its history, so the funding
axis is permanently absent there and the card must say so rather than print
an empty section that reads as "nobody funded it".
"""
from __future__ import annotations
from audit.redact import redact

import time

from audit import chains
from intel import funding as base_funding

MAX_HOPS = 3
DEFAULT_HOPS = 1

# Below this a transfer is gas money, not funding. A deployer needs a few
# dollars to deploy at all, and treating that as a rich wallet backing them
# would make every launch look funded.
MIN_FUNDING_USD = 1_000.0

# Native-token prices are read from the market layer by the caller; when it
# cannot price the asset the edge is stored with usd=None. Unknown is not
# zero -- an unpriced $80k transfer must not read as a $0 one.


async def trace(client, chain, wallet: str, *, hops: int = DEFAULT_HOPS,
                before_ts: int | None = None) -> dict:
    """Who funded `wallet`. Never raises.

    `before_ts` bounds the search to funding that arrived BEFORE the
    deployment -- money that landed afterwards did not pay for it, and
    including it would build the §14 sequence backwards.
    """
    ch = chains.get(chain) if isinstance(chain, str) else chain
    # `searched` is the difference between "we looked and this wallet has no
    # backer" and "we could not look". Both used to come back as an identical
    # shape -- funder None, usd None, a reason nobody read -- and
    # `deploy_score` scored the funding axis 0.0 for both, so a Base explorer
    # having a bad minute cost a candidate 21 points and read exactly like a
    # wallet nobody had funded. That is the "a failed lookup is not a finding"
    # rule, which this file was on the wrong side of.
    #
    # False until a provider actually answers. Only the paths below that
    # completed a search set it True.
    out = {"chain": getattr(ch, "key", chain), "wallet": wallet,
           "funder": None, "usd": None, "amount": None, "asset": None,
           "tx": None, "ts": None, "gap_seconds": None, "is_exchange": False,
           "hops": 0, "quality": "unknown", "reason": None, "calls": 0,
           "searched": False, "path": []}
    if ch is None:
        out["reason"] = "unknown chain"
        return out
    if not ch.can(chains.WALLET_HISTORY):
        # The honest answer on BNB and Robinhood, and it is NOT "no funder".
        # Permanent on those chains, which is why scoring it as zero funding
        # penalised every candidate there forever for a capability the chain
        # does not have.
        out["reason"] = f"{ch.key} has no wallet history source"
        return out

    try:
        if ch.family == "solana":
            first = await _solana_funder(client, ch, wallet, before_ts, out)
        else:
            first = await _evm_funder(client, ch, wallet, before_ts, out)
    except Exception as e:                                    # noqa: BLE001
        out["reason"] = f"{type(e).__name__}: {redact(e)[:80]}"
        return out

    if not first:
        # A helper sets `reason` when it was PREVENTED (an explorer refusing,
        # a history too deep to page). Reaching here with no reason means it
        # searched and there was nothing -- which IS a finding, and the only
        # case that legitimately scores zero.
        if not out["reason"]:
            out["searched"] = True
            out["reason"] = "no incoming funding found"
        return out
    out["searched"] = True

    out.update(first)
    out["hops"] = 1
    out["path"] = [{"from": first.get("funder"), "to": wallet,
                    "usd": first.get("usd"), "ts": first.get("ts"),
                    "tx": first.get("tx"),
                    "is_exchange": first.get("is_exchange")}]
    if first.get("funder") and base_funding.is_exchange(ch.key,
                                                        first["funder"]):
        out["is_exchange"] = True
        out["quality"] = "high"
        out["reason"] = "funded from an exchange — not a relationship"
        return out                    # §17: the walk stops at a bank

    out["quality"] = "high"
    if before_ts and first.get("ts"):
        out["gap_seconds"] = max(0, int(before_ts) - int(first["ts"]))
    return out


async def _solana_funder(client, ch, wallet: str, before_ts, out) -> dict | None:
    """The oldest signature on a wallet is what created and funded it.

    Only meaningful for a young wallet -- which is exactly the §14 case, a
    fresh recipient that deploys minutes later. An old wallet's first funding
    is years of history away and is not what paid for this deployment, so the
    page cap doubles as the honesty bound: if we cannot reach the start, we
    say so rather than naming whatever the deepest page happened to hold.
    """
    rpc = ch.rpc or "https://api.mainnet-beta.solana.com"
    r = await client.post(rpc, json={
        "jsonrpc": "2.0", "id": 1, "method": "getSignaturesForAddress",
        "params": [wallet, {"limit": 1000}]}, timeout=20)
    out["calls"] += 1
    r.raise_for_status()
    sigs = (r.json() or {}).get("result") or []
    if not sigs:
        return None
    if len(sigs) >= 1000:
        out["reason"] = "wallet history too deep to reach its funding"
        return None

    oldest = sigs[-1]
    r = await client.post(rpc, json={
        "jsonrpc": "2.0", "id": 1, "method": "getTransaction",
        "params": [oldest.get("signature"),
                   {"encoding": "jsonParsed",
                    "maxSupportedTransactionVersion": 0}]}, timeout=20)
    out["calls"] += 1
    r.raise_for_status()
    tx = (r.json() or {}).get("result") or {}
    meta, msg = tx.get("meta") or {}, (tx.get("transaction") or {}).get("message") or {}
    keys = [k.get("pubkey") if isinstance(k, dict) else k
            for k in (msg.get("accountKeys") or [])]
    pre, post = meta.get("preBalances") or [], meta.get("postBalances") or []
    if not keys or len(pre) != len(keys) or len(post) != len(keys):
        return None
    try:
        idx = keys.index(wallet)
    except ValueError:
        return None
    gained = (post[idx] - pre[idx]) / 1e9
    if gained <= 0:
        return None
    # Whoever lost the most in the same transaction is who paid.
    losses = [(pre[i] - post[i], keys[i]) for i in range(len(keys))
              if i != idx and (pre[i] - post[i]) > 0]
    if not losses:
        return None
    _, funder = max(losses)
    ts = oldest.get("blockTime") or tx.get("blockTime")
    if before_ts and ts and int(ts) > int(before_ts):
        return None                       # arrived after the deploy; not funding
    return {"funder": funder, "amount": round(gained, 6), "asset": "SOL",
            "tx": oldest.get("signature"), "ts": ts,
            "is_exchange": base_funding.is_exchange(ch.key, funder)}


async def _evm_funder(client, ch, wallet: str, before_ts, out) -> dict | None:
    """The first incoming transaction Blockscout lists for this wallet."""
    if not ch.scan:
        out["reason"] = f"{ch.key} has no explorer"
        return None
    r = await client.get(f"{ch.scan}/addresses/{wallet}/transactions",
                         params={"filter": "to"}, timeout=20)
    out["calls"] += 1
    if r.status_code != 200:
        # A refusal is a refusal. §37 forbids reading it as "unfunded", and
        # Base's explorer refuses about one call in six.
        out["reason"] = f"explorer HTTP {r.status_code}"
        return None
    items = (r.json() or {}).get("items") or []
    best = None
    for it in items:
        value = it.get("value")
        try:
            native = int(value) / 1e18 if value is not None else 0.0
        except (TypeError, ValueError):
            native = 0.0
        if native <= 0:
            continue
        ts = it.get("timestamp")
        epoch = None
        if ts:
            try:
                import datetime as dt
                epoch = int(dt.datetime.fromisoformat(
                    str(ts).replace("Z", "+00:00")).timestamp())
            except (ValueError, TypeError):
                epoch = None
        if before_ts and epoch and epoch > int(before_ts):
            continue
        frm = ((it.get("from") or {}).get("hash")
               if isinstance(it.get("from"), dict) else it.get("from"))
        if not frm:
            continue
        cand = {"funder": frm.lower(), "amount": round(native, 8),
                "asset": ch.native, "tx": it.get("hash"), "ts": epoch,
                "is_exchange": base_funding.is_exchange(ch.key, frm.lower())}
        # Oldest wins: the funding that made the wallet usable, not the most
        # recent top-up.
        if best is None or (epoch or 0) < (best.get("ts") or 0):
            best = cand
    return best

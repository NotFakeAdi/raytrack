"""EVM transfers -> trades, transfers and funding, by one rule.

Etherscan and Alchemy both hand back TRANSFERS, not swaps. A swap is the
wallet giving one thing and receiving another in the same transaction, so the
rule pairs within a transaction hash and nowhere else:

* quote out (the native coin, its wrapped form, a dollar stable) and a token
  in -> a BUY of that token;
* a token out and quote in -> a SELL;
* a token out and another token in -> two UNPRICED legs, the quantities exact
  and the cost unknown -- the same state `flows.read` gives a token-for-token
  Solana swap;
* anything unpaired is a transfer (or, for the native coin and stables, a
  funding edge). A lone arrival is `transfer_in`, never an airdrop; one from
  the zero address is a `mint`.

Deliberately NOT here: pool-event decoding (`intel/decoders.py` did that,
had no production caller, and was deleted on the 2026-10-09 brief). This
reads what a free explorer can give for an arbitrary wallet's whole history,
and `source` on every row says where it came from.
The output shape is `flows.read`'s, so one writer stores all of it.
"""
from __future__ import annotations

ZERO = "0x0000000000000000000000000000000000000000"
WRAPPED = {"WETH", "WBNB", "ETH", "BNB"}
STABLES = {"USDC", "USDT", "DAI", "USDE", "PYUSD", "FDUSD", "USDS", "USDC.E",
           "USDBC", "USD1", "BUSD"}
MIN_NATIVE = 0.0005            # dust: address poisoning moves less than this


def _quote(m: dict) -> str | None:
    if m.get("native"):
        return "native"
    sym = (m.get("symbol") or "").upper()
    if sym in WRAPPED:
        return "native"
    if sym in STABLES:
        return "stable"
    return None


def pair(chain: str, wallet: str, moves: list, *, source: str) -> dict:
    by_hash: dict[str, list] = {}
    for m in moves or []:
        if m.get("hash"):
            by_hash.setdefault(m["hash"], []).append(m)
    legs, transfers, funding = [], [], []
    oldest = newest = None
    for h, ms in by_hash.items():
        ts = max(m.get("ts") or 0 for m in ms)
        if ts:
            oldest = ts if oldest is None else min(oldest, ts)
            newest = ts if newest is None else max(newest, ts)
        block = next((m.get("block") for m in ms if m.get("block")), None)
        toks_in = [m for m in ms if not _quote(m) and m["direction"] == "in"]
        toks_out = [m for m in ms if not _quote(m) and m["direction"] == "out"]
        native = sum((m["qty"] if m["direction"] == "in" else -m["qty"])
                     for m in ms if _quote(m) == "native")
        stable = sum((m["qty"] if m["direction"] == "in" else -m["qty"])
                     for m in ms if _quote(m) == "stable")
        base = {"sig": h, "wallet": wallet, "ts": ts, "slot": block,
                "venue": None, "type": "SWAP", "usd": None}

        def leg(m, side, paid_native, paid_stable, unpriced):
            return {**base, "mint": m["token"], "side": side, "qty": m["qty"],
                    "symbol": m.get("symbol"), "sol": max(0.0, paid_native),
                    "usd_quote": max(0.0, paid_stable), "unpriced": unpriced}

        net_in = _net(toks_in, toks_out)
        got = [m for m in net_in if m["qty"] > 0]
        gave = [{**m, "qty": -m["qty"]} for m in net_in if m["qty"] < 0]
        paid = native <= -MIN_NATIVE or stable <= -0.5
        took = native >= MIN_NATIVE or stable >= 0.5
        if got and paid and not gave:
            t = max(got, key=lambda m: m["qty"])
            legs.append(leg(t, "buy", -native, -stable, False))
            continue
        if gave and took and not got:
            t = max(gave, key=lambda m: m["qty"])
            legs.append(leg(t, "sell", native, stable, False))
            continue
        if got and gave:
            b = max(got, key=lambda m: m["qty"])
            s = max(gave, key=lambda m: m["qty"])
            legs.append(leg(b, "buy", 0.0, 0.0, True))
            legs.append(leg(s, "sell", 0.0, 0.0, True))
            continue

        for m in ms:
            q = _quote(m)
            inbound = m["direction"] == "in"
            if q:
                if (q == "native" and m["qty"] < MIN_NATIVE) or \
                        (q == "stable" and m["qty"] < 1.0):
                    continue
                funding.append({
                    "sig": h, "ts": m.get("ts") or ts,
                    "src": m["counterparty"] if inbound else wallet,
                    "dst": wallet if inbound else m["counterparty"],
                    "asset": m.get("symbol") or "native",
                    "amount": m["qty"],
                    "usd": m["qty"] if q == "stable" else None,
                    "kind": "funding_in" if inbound else "funding_out",
                    "signer": None, "tx_type": "TRANSFER", "source": source})
                continue
            minted = inbound and (m.get("counterparty") or "") == ZERO
            transfers.append({
                "sig": h, "ts": m.get("ts") or ts, "wallet": wallet,
                "token": m["token"], "direction": "in" if inbound else "out",
                "counterparty": m.get("counterparty"), "qty": m["qty"],
                "kind": "mint" if minted else
                        ("transfer_in" if inbound else "transfer_out"),
                "why": ("minted from the zero address" if minted else
                        "origin unknown — not classified as an airdrop"
                        if inbound else ""),
                "tx_type": "TRANSFER", "source": source, "signer": None,
                "recipients": None, "confidence": "high"})
    return {"legs": legs, "transfers": transfers, "funding": funding,
            "oldest_ts": oldest, "newest_ts": newest}


def _net(ins: list, outs: list) -> list[dict]:
    """Net token movement per token inside one transaction."""
    net: dict = {}
    for m in ins:
        net.setdefault(m["token"], {**m, "qty": 0.0})["qty"] += m["qty"]
    for m in outs:
        net.setdefault(m["token"], {**m, "qty": 0.0})["qty"] -= m["qty"]
    return [m for m in net.values() if m["token"] and abs(m["qty"]) > 0]

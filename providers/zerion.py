"""Zerion: a wallet's positions and its CLASSIFIED, USD-VALUED history.

What it adds that nothing else here has: every transfer in a transaction comes
back with its USD value AT THE TIME, on Solana and on all four EVM chains
this bot supports (measured 2026-09-18: `solana`, `ethereum`, `base`,
`binance-smart-chain`, `robinhood` are all in /v1/chains). That turns an
arbitrary wallet's swaps into priced trades without a price history of our
own -- the one thing an untracked wallet never had.

The cost is the quota. The demo tier measured the same day: **1 request a
second and 300 a day, per organisation** (`ratelimit-org-day-limit: 300`).
So Zerion is spent on explicit investigations and nothing else, a page is the
maximum size (100), and the core keeps a reserve the background never touches.

Normalisation is deliberately conservative. A "trade" becomes a buy or sell
leg only when one side is a quote asset (the native coin, its wrapped form or
a dollar stablecoin), or when both sides carry a value -- a token-for-token
swap Zerion priced is two priced legs, one it did not is two UNPRICED legs.
Everything else is a transfer, a claim, a mint or funding, with the operation
Zerion reported kept as the evidence. A "receive" is never called an airdrop:
Zerion does not say who else received the token, and the rule here is that
an unexplained arrival is `transfer_in`.
"""
from __future__ import annotations

import base64
from datetime import datetime

from .core import EXPLICIT, OK, PARTIAL, Provider, Result

PROVIDER = Provider("zerion", ("ZERION_API_KEY",), rps=1.0, concurrency=1,
                    day_budget=300, reserve=40, tries=3,
                    budget_env="ZERION_DAILY_BUDGET")

BASE = "https://api.zerion.io/v1"
PAGE = 100

CHAIN_IDS = {"solana": "solana", "ethereum": "ethereum", "base": "base",
             "bnb": "binance-smart-chain", "robinhood": "robinhood"}

# What counts as paying for something. Symbols, because Zerion names the
# native coin with an empty implementation address, and the wrapped forms and
# dollar stables are the same few symbols on every chain.
NATIVE = {"solana": "SOL", "ethereum": "ETH", "base": "ETH", "bnb": "BNB",
          "robinhood": "ETH"}
WRAPPED = {"WSOL", "SOL", "WETH", "ETH", "WBNB", "BNB"}
STABLES = {"USDC", "USDT", "DAI", "USDE", "PYUSD", "FDUSD", "USDS", "USDC.E",
           "USDBC", "USD1", "BUSD"}
# And by ADDRESS where the ticker is not reserved: Phantom's CASH on Solana
# (the $FTR report paid in it). "CASH" is a common memecoin name, so never
# by its symbol. The mints `audit.watch.STABLE_MINTS` prices at $1 -- USD1
# too, by mint (the 2026-10-20 accuracy review), so an EVM token called
# "CASH" is never a dollar. One table: the accuracy lane's
# SOLANA_STABLE_MINTS said the same and was folded in here.
STABLE_ADDRESSES = {"solana": {"USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB",
                               "CASHx9KJUStyftLFWGvEVf59SGeG9sh5FfcnZMVPCASH"}}


def _headers() -> dict:
    key = PROVIDER.key() or ""
    return {"Authorization": "Basic "
            + base64.b64encode((key + ":").encode()).decode(),
            "accept": "application/json"}


def supports(chain: str) -> bool:
    return chain in CHAIN_IDS


# Zerion is 300 calls a DAY on this plan, so holdings get three of them at
# most -- 300 positions, sorted by value, which is every position that can
# move a wallet's worth. The bound is low on purpose: Zerion's budget is
# the scarcest thing this process spends, and page four of a dusted
# wallet is not worth an investigation somebody is waiting on.
POSITION_MAX_PAGES = 3


async def positions(chain: str, wallet: str, *, priority: int = EXPLICIT) -> Result:
    """What the wallet holds on ONE chain, priced by Zerion.

    IT READS THE `next` LINK INSTEAD OF GUESSING FROM THE PAGE SIZE. The
    caller used to infer "there is more" from `len(rows) >= PAGE`, which is
    wrong in both directions: a wallet holding exactly 100 tokens was
    reported as incomplete when it was not, and `complete` is the flag that
    turns the ledger's reconciliation on -- the "sold or sent in history
    RayTrack has not read" rows are only emitted for a complete read. So
    one wallet in a hundred lost its reconciliation to arithmetic, and the
    rest lost it to a cursor nobody followed.
    """
    if chain not in CHAIN_IDS:
        return Result("unsupported", provider="zerion",
                      why=f"Zerion does not cover {chain}")

    def parse(b):
        return {"rows": [_position(chain, p) for p in (b.get("data") or [])],
                "next": (b.get("links") or {}).get("next")}

    url = f"{BASE}/wallets/{wallet}/positions/"
    params = {"filter[positions]": "only_simple", "currency": "usd",
              "filter[chain_ids]": CHAIN_IDS[chain],
              "filter[trash]": "only_non_trash", "sort": "value",
              "page[size]": str(PAGE)}
    rows: list = []
    seen: set = set()
    pages = 0
    while pages < POSITION_MAX_PAGES:
        r = await PROVIDER.request(
            "GET", url, params=params, headers=_headers(), feature="holdings",
            chain=chain, entity=wallet, priority=priority, parse=parse)
        if not r.ok:
            if rows:
                # Pages already read are still true; the set is not complete.
                return Result(PARTIAL, {"rows": rows, "more": True},
                              provider="zerion",
                              why=r.why or "a later page was refused",
                              status=r.status)
            return r
        pages += 1
        for x in (r.data or {}).get("rows") or []:
            k = (x.get("token") or "", bool(x.get("native")),
                 x.get("symbol") or "")
            if k in seen:
                continue
            seen.add(k)
            rows.append(x)
        nxt = (r.data or {}).get("next")
        if not nxt:
            return Result(OK, {"rows": rows, "more": False},
                          provider="zerion", cached=r.cached)
        url, params = nxt, None
    return Result(OK, {"rows": rows, "more": True}, provider="zerion")


def _impl(fi: dict, chain: str) -> str | None:
    for imp in fi.get("implementations") or []:
        if imp and imp.get("chain_id") == CHAIN_IDS.get(chain):
            return imp.get("address") or None
    return None


def _position(chain: str, p: dict) -> dict:
    a = p.get("attributes") or {}
    fi = a.get("fungible_info") or {}
    token = _impl(fi, chain)
    sym = (fi.get("symbol") or "").upper()
    return {"token": token, "symbol": fi.get("symbol"),
            "native": token is None and sym == NATIVE.get(chain),
            "qty": ((a.get("quantity") or {}).get("float")),
            "price_usd": a.get("price"), "usd": a.get("value"),
            "name": fi.get("name")}


async def transactions(chain: str, wallet: str, *, cursor: str | None = None,
                       priority: int = 5) -> Result:
    """One page (newest first) of the wallet's history on one chain.

    `cursor` is the `next` link Zerion returned for the previous page.

    The default is 5 and NOT `EXPLICIT`, which is what it was. Zerion is 300
    calls a day and `Provider.reserve` keeps the last of them for an
    operator's own investigation -- so a default of EXPLICIT meant every
    caller that did not think about it, the background history crawl
    included, spent the reserve the investigation was waiting on. An
    omitted priority has to fail toward the cheap tier. `positions` keeps
    EXPLICIT because its one caller is `snapshot_holdings`, which passes a
    priority anyway and is only reached from an investigation.
    """
    if chain not in CHAIN_IDS:
        return Result("unsupported", provider="zerion",
                      why=f"Zerion does not cover {chain}")
    if cursor:
        url, params = cursor, None
    else:
        url = f"{BASE}/wallets/{wallet}/transactions/"
        params = {"currency": "usd", "page[size]": str(PAGE),
                  "filter[chain_ids]": CHAIN_IDS[chain],
                  "filter[trash]": "only_non_trash"}
    return await PROVIDER.request(
        "GET", url, params=params, headers=_headers(), feature="history",
        chain=chain, entity=wallet, priority=priority,
        parse=lambda b: {"items": b.get("data") or [],
                         "next": (b.get("links") or {}).get("next")})


# ---------------------------------------------------------- normalisation --

def _ts(s: str | None) -> int:
    if not s:
        return 0
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _side_of(chain: str, t: dict) -> str:
    fi = t.get("fungible_info") or {}
    sym = (fi.get("symbol") or "").upper()
    if _impl(fi, chain) is None and sym == NATIVE.get(chain):
        return "native"
    if sym in WRAPPED:
        return "native"
    if sym in STABLES or _impl(fi, chain) in STABLE_ADDRESSES.get(chain, ()):
        return "stable"
    return "token"


def _qty(t: dict) -> float:
    try:
        return float((t.get("quantity") or {}).get("float") or 0)
    except (TypeError, ValueError):
        return 0.0


def _val(t: dict):
    v = t.get("value")
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def normalise(chain: str, wallet: str, items: list) -> dict:
    """Zerion transactions -> the canonical {legs, transfers, funding}.

    The shape is `flows.read`'s, so the backfill writes Zerion's history and
    Helius's through the same writer, and the ledger cannot tell (or care)
    which door a trade came in by -- the `source` column says.
    """
    legs, transfers, funding = [], [], []
    oldest = newest = None
    for x in items or []:
        a = x.get("attributes") or {}
        if (a.get("status") or "confirmed") != "confirmed":
            continue                 # a failed transaction moved no value
        ts = _ts(a.get("mined_at"))
        sig = a.get("hash")
        if not sig or not ts:
            continue
        oldest = ts if oldest is None else min(oldest, ts)
        newest = ts if newest is None else max(newest, ts)
        op = (a.get("operation_type") or "").lower()
        app = ((x.get("relationships") or {}).get("dapp") or {}).get(
            "data", {}) or {}
        venue = (a.get("application_metadata") or {}).get("name") \
            or app.get("id")
        moves = [t for t in (a.get("transfers") or [])
                 if t.get("direction") in ("in", "out") and _qty(t) > 0]
        ins = [t for t in moves if t["direction"] == "in"]
        outs = [t for t in moves if t["direction"] == "out"]
        base = {"sig": sig, "wallet": wallet, "ts": ts, "venue": venue,
                "slot": a.get("mined_at_block"), "type": op.upper()}

        if op == "trade" and ins and outs:
            got_tok = [t for t in ins if _side_of(chain, t) == "token"]
            gave_tok = [t for t in outs if _side_of(chain, t) == "token"]
            paid_q = [t for t in outs if _side_of(chain, t) != "token"]
            took_q = [t for t in ins if _side_of(chain, t) != "token"]
            if got_tok and paid_q and not gave_tok:
                t = max(got_tok, key=_qty)
                legs.append(_leg(base, chain, t, "buy", paid_q))
                continue
            if gave_tok and took_q and not got_tok:
                t = max(gave_tok, key=_qty)
                legs.append(_leg(base, chain, t, "sell", took_q))
                continue
            if got_tok and gave_tok:
                # Token for token. Each side is valued by what Zerion says it
                # was worth; a side it did not value is an UNPRICED leg.
                b = max(got_tok, key=_qty)
                s = max(gave_tok, key=_qty)
                legs.append(_leg(base, chain, b, "buy", [s]))
                legs.append(_leg(base, chain, s, "sell", [b]))
                continue
            # A "trade" of quote for quote (SOL -> USDC) is not a position in
            # anything; it is the wallet changing what it holds its cash in.
            continue

        for t in moves[:8]:
            inbound = t["direction"] == "in"
            side = _side_of(chain, t)
            other = (t.get("sender") if inbound else t.get("recipient")) or None
            if side != "token":
                if (_val(t) or 0) < 1.0 and side == "stable":
                    continue
                funding.append({
                    "sig": sig, "ts": ts,
                    "src": other if inbound else wallet,
                    "dst": wallet if inbound else other,
                    "asset": (t.get("fungible_info") or {}).get("symbol"),
                    "amount": _qty(t), "usd": _val(t),
                    "kind": "funding_in" if inbound else "funding_out",
                    "signer": a.get("sent_from"), "tx_type": op.upper(),
                    "source": venue})
                continue
            kind, why = _kind(op, venue, inbound)
            transfers.append({
                "sig": sig, "ts": ts, "wallet": wallet,
                "token": _impl(t.get("fungible_info") or {}, chain),
                "direction": "in" if inbound else "out",
                "counterparty": other, "qty": _qty(t), "kind": kind,
                "why": why, "tx_type": op.upper(), "source": venue,
                "signer": a.get("sent_from"), "recipients": None,
                "usd": _val(t), "confidence": "high"})
    return {"legs": legs, "transfers": [t for t in transfers if t["token"]],
            "funding": funding, "oldest_ts": oldest, "newest_ts": newest}


def _kind(op: str, venue: str | None, inbound: bool) -> tuple[str, str]:
    if venue and "bridge" in venue.lower():
        return "bridge", f"Zerion attributes this to {venue}"
    if op == "claim" and inbound:
        return "claim", "Zerion reports this transaction as a claim"
    if op == "mint" and inbound:
        return "mint", "Zerion reports this transaction as a mint"
    if op == "burn":
        return "burn", "Zerion reports this transaction as a burn"
    if op in ("deposit", "withdraw"):
        return "other", (f"Zerion reports a {op}"
                         + (f" on {venue}" if venue else "")
                         + " — staking or liquidity, not established which")
    if inbound:
        return "transfer_in", "origin unknown — not classified as an airdrop"
    return "transfer_out", ""


def _leg(base: dict, chain: str, t: dict, side: str, quote: list) -> dict:
    fi = t.get("fungible_info") or {}
    paid = [q for q in quote if _val(q) is not None]
    usd = sum(_val(q) for q in paid) if paid else None
    if usd is None:
        usd = _val(t)          # the token side's own value, when the quote had none
    return {**base, "mint": _impl(fi, chain), "side": side, "qty": _qty(t),
            "symbol": fi.get("symbol"), "sol": 0.0, "usd_quote": 0.0,
            "usd": usd, "usd_basis": "zerion_value_at_trade" if usd is not None
            else None, "unpriced": usd is None}

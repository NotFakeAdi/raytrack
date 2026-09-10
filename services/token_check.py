"""Fill in one token's validation result, from providers already in use.

§1 says reuse, and this adds no provider: the quote endpoint lives on
`lite-api.jup.ag`, the same host `audit/market.py` already calls for Jupiter
market data, and everything else here is `audit/quote`, `audit/evm` and the
market blob the deployment already carries.

## The round trip, and why the obvious version is worse than nothing

Sellability is established by quoting a buy, then quoting a sell of THE AMOUNT
THAT BUY WOULD PRODUCE. Sizing the sell independently does not work, and the
failure is not subtle -- measured against six live Solana deployments:

    fixed dust sell amount   6 of 6 "No routes found"
    round-trip sell amount   4 of 6 route fine, 97.2-99.7% back

The dust version would have hard-blocked four tokens that trade perfectly.
A check that manufactures its own positives is worse than no check, because it
is trusted.

## Two calls, and only where they can pay for themselves

Validation runs on candidates that are ALREADY going to be alerted on -- after
the trigger matched and the score cleared. That keeps it off the 36-a-minute
enrichment path entirely and puts it on the handful that would otherwise have
become a card. A token nobody was going to be told about is not worth two
provider calls to validate.
"""
from __future__ import annotations

import asyncio

from audit import chains
from intel import token_validation as tv

# Jupiter's quote endpoint. Same host as the market read in audit/market.py.
QUOTE_URL = "https://lite-api.jup.ag/swap/v1/quote"
WSOL = "So11111111111111111111111111111111111111112"

# What the buy leg is sized at. Big enough that an aggregator will route it,
# small enough to be a realistic first ticket rather than a whale print --
# a quote for 50 SOL on a $3k pool would report an impact nobody would pay.
PROBE_LAMPORTS = 50_000_000            # 0.05 SOL
SLIPPAGE_BPS = 500

# Below this the pool cannot support a meaningful quote, and a route through it
# says nothing. Deliberately the same floor the deployment feed already uses to
# call something tradeable, so two parts of the system do not disagree.
MIN_QUOTE_LIQ_USD = 500.0

# How much of the buy a sell must return before the round trip counts as
# verified. Not a slippage judgement -- it is there to catch a token that
# routes but returns nothing, which is a sell restriction wearing a route.
MIN_ROUND_TRIP_PCT = 50.0

TIMEOUT = 12.0

# Which chains this build can quote a route on. ONE place, read by the
# actionability policy rather than restated there -- a chain that gains a
# quote path gains actionable alerts without a second edit, and cannot be
# claimed to have one it does not (§4, §17).
QUOTABLE = frozenset({"solana"})

# What the route evidence actually is, for the card. §17: "Jupiter route
# verified", never "Axiom tradable" -- the system has evidence about an
# aggregator's routing, not about any particular venue's UI.
ROUTE_SOURCE = {"solana": "Jupiter route"}


def can_quote(chain: str | None) -> bool:
    return (chain or "") in QUOTABLE


def route_source(chain: str | None) -> str:
    return ROUTE_SOURCE.get(chain or "", "no quote path")



async def _quote(client, inp: str, out: str, amount: int) -> tuple[dict | None, str | None]:
    """One quote. Returns (body, error-code). Never raises, never mutates."""
    try:
        r = await client.get(QUOTE_URL, params={
            "inputMint": inp, "outputMint": out, "amount": int(amount),
            "slippageBps": SLIPPAGE_BPS}, timeout=TIMEOUT)
    except Exception as e:                                   # noqa: BLE001
        return None, f"{type(e).__name__}"
    if r.status_code == 200:
        try:
            return r.json(), None
        except Exception:                                    # noqa: BLE001
            return None, "unparseable"
    # Jupiter distinguishes "this token is not tradable" from "no route for
    # this size" with an errorCode, and the two mean different things to the
    # state machine below, so the code is kept rather than the status.
    try:
        body = r.json()
    except Exception:                                        # noqa: BLE001
        body = {}
    return None, str(body.get("errorCode") or body.get("error")
                     or f"HTTP{r.status_code}")[:60]


async def _solana_routes(client, mint: str, v: dict) -> None:
    """Quote both directions and write the tradeability block."""
    t = v["tradeability"]
    buy, buy_err = await _quote(client, WSOL, mint, PROBE_LAMPORTS)

    if buy is None:
        # TOKEN_NOT_TRADABLE is the venue itself saying so. That is the one
        # confirmable negative here, and the only thing allowed to hard-block.
        if buy_err and "NOT_TRADABLE" in buy_err.upper():
            t["state"] = tv.NO_ACTIONABLE_ROUTE
            t["buy_route"] = False
            t["quote_error"] = buy_err
            tv.record(v, "buy_route", tv.FAIL, "the venue reports it as not tradable")
            tv.record(v, "sell_route", tv.UNKNOWN, "not attempted; no buy route")
            return
        t["state"] = tv.BUYABILITY_UNKNOWN
        t["quote_error"] = buy_err
        tv.record(v, "buy_route", tv.UNKNOWN, buy_err or "no answer")
        tv.record(v, "sell_route", tv.UNKNOWN, "not attempted; no buy route")
        return

    t["buy_route"] = True
    try:
        t["price_impact_pct"] = round(float(buy.get("priceImpactPct") or 0) * 100, 4)
    except (TypeError, ValueError):
        t["price_impact_pct"] = None
    tv.record(v, "buy_route", tv.PASS, "a buy routes")

    got = buy.get("outAmount")
    if not got or int(got) <= 0:
        t["state"] = tv.SELLABILITY_UNKNOWN
        tv.record(v, "sell_route", tv.UNKNOWN, "the buy quote returned no amount")
        return

    # THE ROUND TRIP. Sell back exactly what the buy would have produced.
    sell, sell_err = await _quote(client, mint, WSOL, int(got))
    if sell is None:
        # Not proof of a honeypot -- see the module docstring. A pool minutes
        # old may simply not have its reverse leg indexed, and one call cannot
        # tell that from a sell restriction.
        t["state"] = tv.BUYABLE_ONLY
        t["sell_route"] = False
        t["quote_error"] = sell_err
        tv.record(v, "sell_route", tv.FAIL,
                  f"the sell leg was refused ({sell_err})")
        return

    t["sell_route"] = True
    back = int(sell.get("outAmount") or 0)
    pct = (back / PROBE_LAMPORTS * 100.0) if PROBE_LAMPORTS else None
    t["round_trip_pct"] = round(pct, 1) if pct is not None else None
    if pct is not None and pct < MIN_ROUND_TRIP_PCT:
        # It routes, and returns almost nothing. That IS a reading, and it is
        # a bad one -- but it is a warning rather than a block, because a thin
        # pool produces the same shape as a transfer fee.
        t["state"] = tv.SELLABILITY_UNKNOWN
        tv.record(v, "sell_route", tv.UNKNOWN,
                  f"a sell routes but returns only {pct:.1f}% of the buy")
        return
    t["state"] = tv.BUYABLE_SELLABLE_VERIFIED
    tv.record(v, "sell_route", tv.PASS,
              f"a sell routes, returning {pct:.1f}%" if pct else "a sell routes")


def _from_market(v: dict, market: dict | None, event: dict) -> None:
    """Liquidity, venue and the Solana authority flags an index already gave us.

    Free: this is the market blob the deployment already carries.
    """
    m = market or {}
    liq = m.get("liquidityUsd") if m.get("liquidityUsd") is not None else event.get("liq_usd")
    fdv = m.get("fdv") or m.get("marketCap") or event.get("fdv_usd")
    v["liquidity"].update({
        "usd": liq, "pool": m.get("pairAddress") or event.get("pool"),
        "pool_count": m.get("pairCount"), "fdv_usd": fdv,
        "liq_to_mc": (round(float(liq) / float(fdv), 4)
                      if liq and fdv and float(fdv) > 0 else None)})
    v["venue"].update({"dex": m.get("dex"), "pair": m.get("pairAddress"),
                       "pair_created_at": m.get("pairCreatedAt")})
    if liq is None:
        tv.record(v, "liquidity", tv.UNKNOWN, "no liquidity figure available")
    else:
        tv.record(v, "liquidity", tv.PASS if float(liq) >= MIN_QUOTE_LIQ_USD
                  else tv.FAIL, f"${float(liq):,.0f} in the pool")

    # Jupiter states these as "disabled" flags. Only trusted when actually
    # present -- absent is unknown, not revoked.
    md, fd = m.get("mintAuthorityDisabled"), m.get("freezeAuthorityDisabled")
    if md is not None:
        v["security"]["mint_authority"] = tv.AUTH_REVOKED if md else tv.AUTH_ACTIVE
        v["security"]["authority_model"] = "spl"
    if fd is not None:
        v["security"]["freeze_authority"] = tv.AUTH_REVOKED if fd else tv.AUTH_ACTIVE
        v["security"]["authority_model"] = "spl"


async def _solana_security(v: dict, mint: str, helius) -> None:
    """Mint account authorities, read directly. One call, and only with Helius."""
    if helius is None:
        return
    try:
        info = await helius.get_account_info(mint)
    except Exception:                                        # noqa: BLE001
        return
    parsed = ((info or {}).get("data") or {}).get("parsed", {}).get("info", {}) or {}
    if not parsed:
        # The account did not parse. That is UNKNOWN, and emphatically not
        # "both authorities revoked" -- the empty-means-revoked rule only
        # applies to an account that was actually read.
        return
    s = v["security"]
    s["authority_model"] = "spl"
    s["mint_authority"] = tv.authority_state(parsed.get("mintAuthority"))
    s["freeze_authority"] = tv.authority_state(parsed.get("freezeAuthority"))


def _evm_security(v: dict, resolution: dict | None) -> None:
    """What an EVM chain can say, from the read the resolver already did."""
    r = resolution or {}
    s = v["security"]
    s["authority_model"] = "erc20"
    # An ERC-20 has no authorities to revoke. Saying NOT_APPLICABLE is the
    # difference between "there is nothing to check" and "we checked and it
    # was fine", and `authorityModel` exists in audit/evm for this reason.
    s["mint_authority"] = tv.AUTH_NOT_APPLICABLE
    s["freeze_authority"] = tv.AUTH_NOT_APPLICABLE
    tv.record(v, "mint_authority", tv.NOT_APPLICABLE, "ERC-20 has no mint authority field")
    tv.record(v, "freeze_authority", tv.NOT_APPLICABLE, "ERC-20 has no freeze authority field")
    if r.get("verified") is not None:
        s["verified"] = bool(r["verified"])
        tv.record(v, "contract_verified", tv.PASS if r["verified"] else tv.FAIL,
                  "source is published" if r["verified"] else "source is not published")
    if r.get("proxy") is not None:
        s["proxy"] = bool(r["proxy"])
        tv.record(v, "proxy", tv.FAIL if r["proxy"] else tv.PASS,
                  "sits behind a proxy and can be swapped out" if r["proxy"]
                  else "not a proxy")
    if r.get("creator"):
        s["creator"] = r["creator"]


async def validate(client, event: dict, *, market: dict | None = None,
                   resolution: dict | None = None, helius=None) -> dict:
    """The canonical validation result for one deployment. Never raises.

    Non-mutating throughout: quotes are GETs, nothing is signed, no transaction
    is ever built or sent. A quote proves a ROUTE EXISTS at a price; it does
    not prove a transfer would succeed, and nothing here claims it does.
    """
    chain = event.get("chain")
    mint = event.get("token")
    v = tv.empty(chain)
    v["sources"].append("event")

    _from_market(v, market, event)

    # LP: nothing in this codebase can establish a lock or a burn (§7). Saying
    # so explicitly is the requirement -- inferring "unlocked" from "unknown"
    # is the exact mistake the section forbids.
    v["security"]["lp_status"] = tv.LP_UNKNOWN
    tv.record(v, "lp_status", tv.UNKNOWN,
              "no lock registry is available to this build")

    liq = (v["liquidity"] or {}).get("usd")
    # NO_POOL means there is no MARKET, not that a pool ADDRESS field is
    # empty. A feed can report $25,000 of liquidity without handing over the
    # pair address, and reading that as "no pool exists" is the missing-is-not
    # -zero mistake §29 forbids -- it would hard-block a token that trades.
    has_market = bool(event.get("pool") or (v["liquidity"] or {}).get("pool")
                      or (liq is not None and float(liq) > 0))
    if not has_market:
        v["tradeability"]["state"] = tv.NO_POOL
        tv.record(v, "buy_route", tv.UNKNOWN, "no pool to route through")
        tv.record(v, "sell_route", tv.UNKNOWN, "no pool to route through")
    elif liq is not None and float(liq) < MIN_QUOTE_LIQ_USD:
        v["tradeability"]["state"] = tv.TOO_ILLIQUID
        tv.record(v, "buy_route", tv.UNKNOWN, "pool too thin to quote meaningfully")
        tv.record(v, "sell_route", tv.UNKNOWN, "pool too thin to quote meaningfully")
    elif can_quote(chain):
        v["sources"].append("jupiter-quote")
        await _solana_routes(client, mint, v)
    else:
        # No free quote path exists for the EVM chains in this build. Stated
        # rather than guessed: §6 forbids calling a token sellable because a
        # pool exists, and that is the only thing an EVM chain could offer.
        v["tradeability"]["state"] = tv.UNSUPPORTED
        tv.record(v, "buy_route", tv.UNKNOWN, f"no quote path for {chain}")
        tv.record(v, "sell_route", tv.UNKNOWN, f"no quote path for {chain}")

    if chain == "solana":
        await _solana_security(v, mint, helius)
        s = v["security"]
        for key, val in (("mint_authority", s["mint_authority"]),
                         ("freeze_authority", s["freeze_authority"])):
            tv.record(v, key,
                      tv.PASS if val == tv.AUTH_REVOKED else
                      tv.FAIL if val == tv.AUTH_ACTIVE else tv.UNKNOWN,
                      f"{key.replace('_', ' ')} is {val.lower()}")
        # The mirror of what `_evm_security` does for the two authorities:
        # say NOT_APPLICABLE rather than saying nothing.
        #
        # An unrecorded check is reported as "not checked", so a Solana card
        # was telling the reader that contract verification and proxy status
        # had not been established -- implying they could have been. There is
        # no published source to verify and no proxy pattern on an SPL mint;
        # those questions do not exist here. Padding "WHAT WAS NOT CHECKED"
        # with items that can NEVER be filled is how a reader learns to skip
        # the block, and then it fails to warn on the day it matters.
        tv.record(v, "contract_verified", tv.NOT_APPLICABLE,
                  "an SPL mint has no published source to verify")
        tv.record(v, "proxy", tv.NOT_APPLICABLE,
                  "SPL mints are not proxied the way an ERC-20 can be")
    else:
        _evm_security(v, resolution)

    return tv.stamp(v, "token_check")


def apply_concentration(v: dict, conc: dict | None, holder_count=None) -> dict:
    """Fold in a concentration block if one is already in hand.

    §8: the pooled share is NOT holder concentration. `audit/quote` already
    separates them -- pool and burn accounts go to `pooledPct` and only real
    wallets reach `top10Pct` -- so this reads that split rather than
    recomputing it and getting the exclusion list subtly different.
    """
    if not conc:
        tv.record(v, "holder_concentration", tv.UNKNOWN, "holders were not read")
        return v
    s = v["security"]
    s["top10_pct"] = conc.get("top10Pct")
    s["pooled_pct"] = conc.get("pooledPct")
    s["holder_count"] = holder_count
    top = conc.get("top10Pct")
    if top is None:
        tv.record(v, "holder_concentration", tv.UNKNOWN, "no percentage could be worked out")
    else:
        tv.record(v, "holder_concentration", tv.PASS,
                  f"top 10 wallets hold {float(top):.1f}% "
                  f"(pool share {float(conc.get('pooledPct') or 0):.1f}% excluded)")
    return v

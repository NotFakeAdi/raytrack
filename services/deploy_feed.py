"""Stage 1: watch the whole chain for new deployments, as cheaply as possible.

§2 is explicit that this must not be "monitor the wallets already known to
Raytrack", and §3 is equally explicit that it must not deeply analyse
everything. Those two pull against each other, so the split matters: this
module is the wide, cheap half. It learns that a deployment happened and
nothing else. Everything expensive lives behind `services/deploy_intel.py`
and runs only on what survives the filters.

WHAT DETECTS DEPLOYMENTS, and the honest limit of it
----------------------------------------------------
GeckoTerminal's `/networks/{net}/new_pools`, measured 2026-09-10 against all
five supported chains: 200 OK everywhere, 20 pools a page, 10-164ms, no key,
no payment. It is the only free source found that is genuinely chain-wide on
all five rather than four.

That endpoint reports **new pools, not every contract creation.** A token
deployed with no pool is invisible here, and this module must never be
described as full deployment coverage -- `source` is stored on every row so
the record says where the claim came from. The gap is deliberate rather than
hidden: a token with no pool cannot be bought, so it cannot be the "should I
know about this RIGHT NOW" event §54 is about. When a cheaper full-creation
feed exists, it plugs in beside this one and rows carry a different `source`.

RATE, and why the cadence is what it is
---------------------------------------
Measured the same day, paging until the feed passed an hour old:

    solana     120 pools over 3.1 minutes = 38.75/min = ~55,795/day
    ethereum    20 pools spanned 144 minutes
    base        20 pools spanned 14.6 minutes
    bnb         20 pools spanned 3.1 minutes
    robinhood   20 pools spanned 3.6 minutes

So Solana alone produces roughly fifty-five thousand new pools a day, and a
single 20-row page covers about thirty seconds of it. §49 says not to assume
a handful of deployments, and that is the number it means. One page a minute
would miss most of Solana, so busy chains take several pages while quiet ones
take one -- `PAGES` below, per chain, from those measurements rather than
from a guess.

The ceiling is the other half: GeckoTerminal's free tier 429s past roughly 30
calls a minute (hit while measuring, at page 7). The cadence here spends 8 of
those, leaving the market reads the rest of the bot already makes.
"""
from __future__ import annotations
from audit.redact import redact

import asyncio
import datetime as dt
import time

from audit import chains
from data import repo
from data.repo import safe

GT = "https://api.geckoterminal.com/api/v2"

# Pages per poll, per chain, from the measured rate above. Solana needs three
# to cover a minute; the others produce less than one page in that time.
PAGES = {"solana": 3, "ethereum": 1, "base": 1, "bnb": 1, "robinhood": 1}
DEFAULT_PAGES = 1

# Anything older than this on arrival is a pool the feed is showing us late,
# not a new deployment. It still gets STORED -- history is what §6 is for --
# but it is not eligible for an alert, because §35's whole premise is that
# this is time-sensitive and a card about a two-hour-old launch is noise.
FRESH_SECONDS = 25 * 60

# A pool with no liquidity at all is not yet a tradeable deployment. Below
# this it is stored and left alone rather than enriched, because enriching it
# spends the calls §36 exists to protect on something nobody could buy.
MIN_LIQ_USD = 1_000.0

# Seconds between successive feed pages. See `poll` for why this is not zero.
PAGE_PAUSE = 0.2


def _age_seconds(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return max(0, int(time.time() - t.timestamp()))
    except (ValueError, TypeError):
        return None


def _num(v):
    """GeckoTerminal returns these as strings, and sometimes as null."""
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


async def poll(client, chain, *, pages: int | None = None) -> dict:
    """Read the new-pool feed for one chain. Never raises.

    Returns the normalised events (§5) plus what it cost, so the caller can
    meter the surveillance layer separately from the enrichment layer -- which
    is the whole point of keeping them apart.
    """
    ch = chains.get(chain) if isinstance(chain, str) else chain
    out = {"chain": getattr(ch, "key", chain), "events": [], "calls": 0,
           "pages": 0, "error": None}
    if ch is None or not ch.can(chains.DEPLOY_FEED):
        out["error"] = f"{getattr(ch, 'key', chain)} has no deployment feed"
        return out

    want = pages or PAGES.get(ch.key, DEFAULT_PAGES)
    seen: set[str] = set()
    for page in range(1, want + 1):
        # Paced. The seven calls a pass makes are well inside the free tier's
        # ~30/min, but issued as a burst they still drew a 429 on Solana's
        # third page on every live run -- the limiter objects to the rate, not
        # just the count. A fifth of a second between pages removed it and
        # costs the pass about a second in total.
        if page > 1:
            await asyncio.sleep(PAGE_PAUSE)
        t0 = time.monotonic()
        try:
            r = await client.get(f"{GT}/networks/{ch.gecko}/new_pools",
                                 params={"page": page}, timeout=20)
            out["calls"] += 1
        except Exception as e:                       # noqa: BLE001
            out["error"] = f"{type(e).__name__}: {redact(e)[:80]}"
            _meter(ch.key, t0, ok=False, status=type(e).__name__)
            break
        # Metered per page. The feed's calls were counted on the pass result
        # and nowhere else, so API usage showed GeckoTerminal at 7 calls in a
        # day while it was the source of 147,511 stored launches -- the one
        # provider the whole Solana pipeline rests on was invisible.
        _meter(ch.key, t0, ok=r.status_code == 200,
               status=None if r.status_code == 200 else str(r.status_code),
               rate_limited=r.status_code == 429)
        if r.status_code == 429:
            # Not an error worth shouting about -- it means the shared free
            # index is busy. Stop paging and keep what we have; the next poll
            # is a minute away and the feed is cumulative.
            out["error"] = "rate limited"
            break
        if r.status_code != 200:
            out["error"] = f"HTTP {r.status_code}"
            break
        try:
            data = (r.json() or {}).get("data") or []
        except ValueError:
            out["error"] = "unparseable response"
            break
        if not data:
            break
        out["pages"] += 1
        for row in data:
            ev = _event(ch, row)
            if ev and ev["token"] not in seen:
                seen.add(ev["token"])
                out["events"].append(ev)
    return out


def _meter(chain: str, t0: float, *, ok: bool, status: str | None = None,
           rate_limited: bool = False) -> None:
    """One `api_usage` row per new-pools page. Buffered by `data.usage`, so
    the poll gains no database write of its own; never raises."""
    try:
        from data import usage
        usage.record("geckoterminal", "new_pools", chain=chain, ok=ok,
                     latency_ms=int((time.monotonic() - t0) * 1000),
                     status=status, rate_limited=rate_limited)
    except Exception:                                # noqa: BLE001
        pass


def _event(ch, row: dict) -> dict | None:
    """One pool row -> the normalised deployment event §5 asks for.

    Returns None rather than a half-filled row when the token cannot be
    identified: §5 says do not fabricate token information, and a row whose
    address we had to guess is worse than no row.
    """
    a = row.get("attributes") or {}
    rel = row.get("relationships") or {}
    token = (((rel.get("base_token") or {}).get("data") or {})
             .get("id") or "").split("_", 1)[-1]
    if not token:
        return None

    # The pool's display name is "SYMBOL / QUOTE" or "SYMBOL / QUOTE 1%".
    # Splitting it is how the symbol arrives without a second call; anything
    # that does not split cleanly stays None rather than becoming a guess.
    name = a.get("name") or ""
    symbol = name.split("/")[0].strip() or None

    age = _age_seconds(a.get("pool_created_at"))
    created = int(time.time() - age) if age is not None else None
    return {
        "chain": ch.key,
        "token": token,
        "pool": (((rel.get("base_token") or {}).get("data") or {})
                 and (row.get("id") or "").split("_", 1)[-1]) or None,
        "symbol": symbol,
        "name": a.get("name") or None,
        "deployed_at": created,
        "detected_at": int(time.time()),
        "age_seconds": age,
        "source": "geckoterminal/new_pools",
        "kind": "pool_created",
        # The pool's venue, free on every row -- `relationships.dex` -- and
        # previously discarded, so `attribute()` never received venue
        # evidence from this feed at all. The weakest tier: a venue says
        # where a token trades, which is not always where it was born.
        "dex": ((rel.get("dex") or {}).get("data") or {}).get("id") or None,
        "fdv_usd": _num(a.get("fdv_usd")),
        "liq_usd": _num(a.get("reserve_in_usd")),
        # FREE, and previously thrown away. The same row carries 24h
        # volume and 24h price change, so the radar's volume bound could
        # only ever answer "quiet (no volume_24h in the listing)" and a
        # price-change bound was written off in the status doc as needing
        # a provider call per token. It needs no call at all -- this
        # response was already paid for by the pool poll.
        "vol24h_usd": _num((a.get("volume_usd") or {}).get("h24")),
        "change24h_pct": _num((a.get("price_change_percentage") or {})
                              .get("h24")),
        # Whether this one is worth spending anything on. Kept as a field
        # rather than a filter so the caller stores everything and enriches
        # some -- §6 wants the boring ones on record.
        "fresh": age is not None and age <= FRESH_SECONDS,
        "tradeable": (_num(a.get("reserve_in_usd")) or 0) >= MIN_LIQ_USD,
    }


@safe([])
def unseen(events: list[dict]) -> list[dict]:
    """Drop the ones already on record, in ONE query rather than per event.

    A poll returns the same pools repeatedly -- the feed is a window, not a
    queue -- so nearly every event on every poll after the first is a
    duplicate. Asking the database once per event would be sixty reads a
    minute to learn nothing.
    """
    if not events:
        return []
    chain = events[0]["chain"]
    tokens = [e["token"] for e in events]
    marks = ",".join("?" for _ in tokens)
    known = {r["token"] for r in repo.engine.query(
        f"SELECT token FROM deployments WHERE chain=? AND token IN ({marks})",
        (chain, *tokens))}
    return [e for e in events if e["token"] not in known]

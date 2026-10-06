"""Read ONE token's market NOW, because a person asked for it.

Every GET on this dashboard is a stored read, and §40 forbids a dashboard
GET from reaching a provider. The reason is not purity: the token page
refreshes on a thirty-second clock, so a GET that fetched would be a
provider call every thirty seconds per open tab, for ever, whether anyone
was looking or not.

This is the other half of that rule rather than an exception to it. A POST
is an action somebody took -- one read, once, on request -- and the reading
is STORED rather than returned and forgotten, so the tiles, the chart and
every later read of the page see the same number instead of one that lived
for the length of a response.

Reported as: "when I am opening any token from tokens coming in dex radar I
am not able to see any info ... is it possible when I click any token it
loads on my request. there's no need to keep tracking it 24/7." Exactly
right, and the two halves are separable: watching a token costs a provider
call every sweep for as long as the watch lives; reading it once costs one
call. A radar that surfaces a token nobody has ever sampled should be able
to answer "what is it worth" without being asked to follow it around.

WHAT IT DOES NOT DO. It does not open a watch, start tracking, or schedule
anything. Nothing recurring begins here -- that is the whole point of the
report.
"""
from __future__ import annotations

import time

from audit.redact import redact
from data.models import norm_address

#: Per-token cooldown. A page that auto-reads on open is one reload away
#: from being a polling loop with a human in it, and the browser's own
#: refresh button is the fastest poller there is. `audit.market` has a
#: 25-second in-process TTL which absorbs a burst; this is the durable
#: half, and it answers with the reading we already have rather than
#: refusing -- a refusal would make the page look broken for a minute.
COOLDOWN_S = 90

#: And a floor even a PRESS cannot cross. `force` exists so the button is
#: not a lie -- an operator who wants a fresh number should get one -- but
#: with no floor at all the only throttle on it was the in-flight
#: `disabled` attribute, so twenty presses on a token with no index
#: coverage (the tiles stay empty, which reads as a broken button, so it
#: IS pressed twenty times) is twenty full DexScreener -> Jupiter ->
#: GeckoTerminal fan-outs. DexScreener rate-limits this bot by IP and
#: `_fetch_market` then parks the index for EVERY caller -- including the
#: watcher's alert path. A person losing fourteen seconds beats the
#: alerting path losing the index.
FORCE_FLOOR_S = 15

#: What "a useful answer" means. A response that named neither a price nor
#: a market cap told us nothing, and storing it as a snapshot would put a
#: row of NULLs in front of every later reader -- which reads as "we looked
#: and it is worth nothing" rather than "the indexes do not carry it".
def _useful(m: dict | None) -> bool:
    return bool(m) and (m.get("priceUsd") is not None
                        or m.get("marketCap") is not None
                        or m.get("fdv") is not None
                        or m.get("liquidityUsd") is not None)


#: (when, did-it-produce-a-reading). The second half is load-bearing: a
#: read that stored nothing still opens a cooldown -- it has to, it is the
#: expensive case -- and answering the next caller "reusing it" about a
#: reading that does not exist is a claim the data does not support, made
#: by the very guard that was added to be careful with money.
_last: dict[tuple[str, str], tuple[float, bool]] = {}


def _no(why: str, **kw) -> dict:
    return {"ok": False, "why": why, "spent": False, **kw}


def cooled(chain: str, token: str, *, now: float | None = None,
           force: bool = False) -> int:
    """Seconds left before this token may be read. 0 when it may.

    Two windows, not one: `COOLDOWN_S` for a read nobody asked for and
    `FORCE_FLOOR_S` for one somebody pressed. A single window either makes
    the button useless or makes it unbounded.
    """
    now = time.time() if now is None else now
    last = _last.get((chain, norm_address(chain, token)))
    if not last:
        return 0
    window = FORCE_FLOOR_S if force else COOLDOWN_S
    return max(0, int(window - (now - last[0])))


def reset_for_tests() -> None:
    _last.clear()


async def read_now(chain: str, token: str, *, client=None,
                   force: bool = False) -> dict:
    """One market read for one token, stored, with its provenance.

    Returns what was read and what could not be read, separately. A field
    the index did not carry comes back as None and is NAMED in `missing`:
    the page must be able to say "the index does not report a market cap
    for this" rather than printing a zero or an empty tile that reads as
    a verdict on the token.
    """
    from audit import chains
    # BY_KEY, not `get()`. `get` RESOLVES an unknown key to Solana, which is
    # right for a card reading an eight-release-old record and wrong here:
    # it would send a Base address to a Solana index and report the refusal
    # as "no market index carries this token".
    if (chain or "").lower() not in chains.BY_KEY:
        return _no(f"{chain} is not a chain RayTrack reads")
    chain = chain.lower()
    addr = norm_address(chain, token)
    if not addr:
        return _no("no token address")

    left = cooled(chain, addr, force=force)
    if left:
        # NOT A REFUSAL. The caller gets the reading that already exists
        # and is told why nothing was spent, because a page that says
        # "try again in 74 seconds" about a token it can already price is
        # reporting our rate limit as the token's problem.
        window = FORCE_FLOOR_S if force else COOLDOWN_S
        got_one = bool((_last.get((chain, addr)) or (0, False))[1])
        return {"ok": got_one, "spent": False, "chain": chain, "token": addr,
                # ALWAYS THE PRESS WINDOW. `cooldown_s` has exactly one
                # consumer -- the button's countdown -- and the button
                # always forces, so handing it the 90-second automatic
                # window greyed it out for 90 seconds while the server
                # would have honoured a press at 15.
                "cooldown_s": cooled(chain, addr, force=True),
                "why": (f"read {window - left}s ago; reusing it" if got_one
                        else f"tried {window - left}s ago and no index "
                             f"answered; not asking again yet")}

    import httpx
    from audit import market as _market

    own = client is None
    try:
        if own:
            client = httpx.AsyncClient(timeout=15)
        m = await _market.market_for(client, addr)
    except Exception as e:                                   # noqa: BLE001
        # A FAILED READ IS NOT A FINDING, and it does not stamp the
        # cooldown either: a provider having a bad second must not lock
        # the button for a minute and a half.
        return _no(f"{type(e).__name__}: {redact(e)[:160]}", chain=chain,
                   token=addr)
    finally:
        if own and client is not None:
            await client.aclose()

    # STAMPED BEFORE THE ANSWER IS JUDGED, and that ordering is the
    # point. The indexes ANSWERED; what they said is a separate question.
    # Stamping only on success left the useless reads uncooled -- a token
    # no index carries is exactly the one a person reloads, and each
    # reload was another round through DexScreener, Jupiter AND
    # GeckoTerminal for a token that will keep saying nothing. The
    # expensive case was the unrationed one.
    #
    # An EXCEPTION is different and returns above without stamping: a
    # provider having a bad second must not lock the button for a minute
    # and a half.
    read_at = int(time.time())
    _last[(chain, addr)] = (read_at, _useful(m))
    # BOUNDED. One entry per token ever read, in a process that runs for
    # weeks -- `audit/market` bounds its own cache for the same reason.
    # Dropping the oldest half can only ever allow an extra read.
    if len(_last) > 500:
        for old in sorted(_last, key=lambda k: _last[k][0])[:250]:
            _last.pop(old, None)

    if not _useful(m):
        # A FAILED LOOKUP IS NOT A FINDING. `market_for` returns None the
        # same way for a token no index lists, a rate-limited DexScreener,
        # a Jupiter miss and a GeckoTerminal non-200 -- so "no index
        # carries this token" was our own failure printed as a fact about
        # somebody's token. Both possibilities, named, is the whole of
        # what we actually know.
        return _no("no index answered with a price — it may not be "
                   "listed yet, or an index may be rate-limiting us",
                   chain=chain, token=addr, spent=True,
                   cooldown_s=FORCE_FLOOR_S)

    # FDV IS NOT A MARKET CAP, and the store has one column. `cap_of` is
    # the one place that falls back and the one place that says which it
    # fell back to -- the watch sweep and the wallet holdings refresh
    # copied this fallback and all three then dropped the distinction, so
    # every reader called an FDV a market cap and a token with most of
    # its supply locked was shown a figure several times its own cap
    # under the heading "Current MC".
    # THE READING'S OWN CHAIN. `market_for` takes no chain -- it resolves
    # from the address shape and returns the deepest pool across every
    # network DexScreener lists -- and an 0x address is valid on all of
    # them at once. Filing that row under the chain in the URL is how a
    # Base pool gets stored as an Ethereum reading, and `audit/watch.py`
    # documents the same trap. Mismatch is refused rather than relabelled:
    # the operator asked about this token on THIS chain.
    from audit import chains as _chains
    said = _chains.from_index(m.get("chainId"))
    if said and said.key != chain:
        return _no(f"that address prices on {said.key}, not {chain}",
                   chain=chain, token=addr, spent=True,
                   cooldown_s=FORCE_FLOOR_S, priced_on=said.key)

    from data import repo
    mcap, measure = repo.cap_of(m)

    # STORED IS A FACT, NOT AN ASSUMPTION. `snapshot_token` is `@safe()`
    # -- it swallows every exception, prints, and returns None -- so an
    # `except` around it can never fire and `stored = True` beside it was
    # unconditional. The page would have been told its reading was on
    # record while the write had failed, which is the "never print a
    # claim the data does not support" rule breaking in the one place
    # that was written to honour it. One indexed read settles it.
    stored = False
    repo.snapshot_token(chain, addr, price_usd=m.get("priceUsd"),
                        mcap_usd=mcap, measure=measure,
                        liquidity_usd=m.get("liquidityUsd"),
                        volume24h=m.get("volume24h"),
                        source=m.get("source") or "market index",
                        # The venue that priced it, free. The radar's
                        # source gate needs to know a token reached
                        # Raydium and nothing was writing it down.
                        venue=m.get("dex"))
    # FREE, AND IT ARRIVED IN THIS RESPONSE. DexScreener's pair row
    # carries the project's links in `info` and `audit/market` has parsed
    # them for years with nowhere to put them -- so the radar's Socials
    # tab held three controls it could not offer. This is the only place
    # they can come from: the launch feed the radar sweeps has no socials
    # at all, and a read PER TOKEN to collect them is the spray this
    # product is built to avoid. So they are filled by the reads that
    # were going to happen anyway, and the tab prints its own coverage
    # rather than implying it covers everything.
    from data import deploy_store as _ds
    _ds.set_socials(chain, addr, m)

    try:
        from data import engine as _engine
        newest = _engine.scalar(
            "SELECT MAX(ts) AS n FROM token_performance_snapshots "
            "WHERE chain=? AND token=?", (chain, addr), default=None)
        stored = newest is not None and int(newest) >= int(read_at)
    except Exception as e:                                   # noqa: BLE001
        print("[token_read] could not confirm the snapshot",
              type(e).__name__, str(e)[:120])

    # THE NAME CAME FREE WITH THE PRICE. `data/record.py` already upserts
    # it after a scan, and a radar token with no `tokens` row reads as an
    # unnamed contract on every page that mentions it -- half the empty
    # page the report is about. `upsert_token` COALESCEs every column, so
    # it can never blank a better value.
    try:
        if m.get("symbol") or m.get("name"):
            repo.upsert_token(chain, addr, symbol=m.get("symbol"),
                              name=m.get("name"))
    except Exception as e:                                   # noqa: BLE001
        print("[token_read] identity not stored", type(e).__name__,
              str(e)[:120])

    reading = {"ts": read_at, "price_usd": m.get("priceUsd"),
               "mcap_usd": mcap, "measure": measure,
               "liquidity_usd": m.get("liquidityUsd"),
               "volume24h": m.get("volume24h"),
               "change24h": m.get("change24h"),
               "symbol": m.get("symbol"), "name": m.get("name"),
               "source": m.get("source") or "market index"}
    # FROM THE RAW RESPONSE, not from `reading`. By this point `mcap_usd`
    # holds the FDV when no market cap was reported, so asking `reading`
    # what is missing reported nothing missing in exactly the case the
    # field was written for -- the operator wants to know the index gave
    # no market cap, and the tile shows a number, so nothing else says it.
    missing = [name for name, have in
               (("price", m.get("priceUsd")), ("market cap", m.get("marketCap")),
                ("liquidity", m.get("liquidityUsd"))) if have is None]
    return {"ok": True, "spent": True, "stored": stored,
            "chain": chain, "token": addr, "reading": reading,
            "missing": missing, "cooldown_s": FORCE_FLOOR_S}

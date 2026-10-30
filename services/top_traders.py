"""/toptraders <CA>: the best HISTORICAL traders of one token.

Not the top holders. A holder list answers "who has it now"; this answers
"who made money trading it", and the wallets that made the most usually SOLD
-- they are exactly the ones a holder list cannot show. No free provider
lists a token's historical traders (the audit looked), so this walks the
token's own on-chain history and rebuilds every wallet's position on it.

WHERE THE TRADES COME FROM (Solana)
    `getSignaturesForAddress` on the MINT. SPL's checked transfer names the
    mint in its static keys (measured 56/56 on real swaps, solana-buys.md),
    so the mint's signature list is a superset of every pool's -- including
    fills that crossed no pool at all. Each transaction is parsed by the
    Helius enhanced endpoint and read with `flows.read`, the webhook's own
    parser: size from where the wallet ENDED UP (net tokenBalanceChanges),
    a payment in a third token is UNPRICED, never zero, and a token transfer
    is not a trade. A trade is credited to the transaction's FEE PAYER only
    -- the measured rule from the alert path (36 of 37 real buyers are the
    fee payer; lifting it turned 24 routers and pool authorities into
    whales). A buy signed by a relayer is therefore missed, never credited
    to the pool it crossed.

THE WALK IS BOUNDED, AND SAYS SO
    Per request, at most:
      * SIG_CALLS (10) signature calls of 1,000 -- up to 10,000 signatures,
        one credit each, newest first;
      * NEWEST_PAGES (6) + EARLIEST_PAGES (4) parse calls of 100 -- up to
        1,000 transactions. The newest 600 and the EARLIEST 400 the
        signature walk reached, so the launch-week traders -- the ones a
        newest-first read never gets to on a busy token -- are seen too.
    So one run costs at most 20 Helius calls -- plus up to LAUNCH_SIG_CALLS
    (20) more SIGNATURE calls, a credit each, only while the walk has not
    reached the first signature: the search for the LAUNCH, so a busy
    token's earliest slice is its first buyers and not the middle of its
    history (the 2026-10-15 Cali report). The coverage block reports
    pages read, signatures seen, the span covered and whether the walk was
    COMPLETE (reached the first signature and parsed every live one). A
    partial walk ranks what it read and SAYS SO on every surface
    (`scope_of`: "most profitable in N of at least M transactions read",
    never "top 30"): a wallet whose trades fell in the unread middle is
    absent, not unprofitable. "Read the full history" (`ask_full_history`)
    queues one deeper walk at the same pool, its cost said first.

EVM
    No free source enumerates a token's historical swaps cheaply: the public
    Ethereum RPC serves ~96 blocks of logs (evm-chains.md), and Blockscout's
    token-transfer pages are transfers, not trades. Those chains answer
    UNSUPPORTED with that reason -- never a list built from what happened to
    be cheap.

THE POOL IS 30, OR 100 ABOVE A VERIFIED $50M CAP (owner, 2026-10-11)
    `pool_for` decides it from a CURRENT market reading (`market_state`):
    over LARGE_CAP_USD ($50M) of real market cap -> LARGE_CANDIDATES (100),
    else 30. A cap the index gave only as FDV, a stale reading, a reading
    with no price, or no reading at all stays at 30 with the reason stored
    on the walk (`stages.top_traders.pool`). A 100 walk reads more of the
    history (`walk_budget`: up to 25 Helius calls, not 20) and its pool is
    exactly 100 unique wallets -- more candidates, never 100 good wallets:
    large caps bring exchanges, market makers and routers, and those are
    left out (`_infrastructure`).

THE POOL IS A CANDIDATE POOL, NOT GOOD WALLETS
    Exactly N UNIQUE wallets (30, or 100) taken in turn from three
    rankings ON THIS TOKEN -- TOTAL P&L (realised, plus the open bag marked
    at the walk's price, `_mark_of`), realised P&L, and return % over the
    cost floor (`rank`, `interleave`) -- go through the same
    pipeline as
    /scan and Discovery: a sighting (`registry.observe`, source TOP_TRADERS),
    a `discovery_runs` row (source TOPTRADERS: Scan History's TOPTRADERS
    filter lists it; a walk a scan asked for is otherwise shown once, as
    its scan) and a bounded history read at the discovery priority, in the
    backfill's scan line. A wallet's QUALITY is
    `services.wallet_quality` over whatever the ledger holds; the ranking
    here is only ever shown as "on this token".

Dashboard GETs read the stored run only (`result`); nothing here is called
from a GET that reaches a provider.
"""
from __future__ import annotations

import asyncio
import os
import time

import flows
from data import engine, registry
from data.models import norm_address
from data.repo import safe
from intel import positions as _positions

# ------------------------------------------------------------- vocabulary --

#: What `registry.observe` records as the sighting's source.
OBSERVE_SOURCE = "TOP_TRADERS"
#: What `discovery_runs.source` carries, so Scan History lists the run.
RUN_SOURCE = "TOPTRADERS"
#: The default size of the candidate pool (`pool_for` may raise it).
CANDIDATES = 30
#: HOW the pool is filled, stored on every walk (`stages.top_traders.
#: pool_rule`). "interleaved" (owner, 2026-10-14 master prompt section 5:
#: the pool must be EXACTLY the number of UNIQUE wallets it claims): N
#: unique wallets taken in turn from the total, realised and return-%
#: rankings (`interleave`). A walk stored before carries no rule and was
#: the UNION of three top-N cuts -- up to N + 60 wallets under a "top 30"
#: heading -- and every surface says so for it.
POOL_RULE = "interleaved"
#: The rankings the pool is filled from, in turn order. Total first: the
#: owner's rank is total P&L; realised keeps a real seller a paper-gain
#: holder would push out (the review); return % (over the cost floor)
#: keeps a small, sharp trader the dollar cuts miss (the 2026-10-14
#: report: "top traders based on pnl $ and pnl %").
POOL_RANKINGS = ("total", "realised", "return")
#: What the pool is ranked by, stored on every walk: realised plus the open
#: bag at the walk's price (the 2026-10-10 report). A walk stored before
#: this carries no basis and was ranked by realised alone.
RANK_BASIS = "total"
#: Rows per Telegram page.
PAGE_SIZE = 10

OK, UNSUPPORTED, UNAVAILABLE, FAILED, BUSY = (
    "OK", "UNSUPPORTED", "UNAVAILABLE", "FAILED", "BUSY")

UNSUPPORTED_WHY = (
    "No free source lists a token's historical swaps on {name}: the public "
    "RPC serves about 96 blocks of logs, and the explorer's token-transfer "
    "pages are transfers, not trades. Top traders read Solana only.")


def _env_int(name: str, default: int, lo: int = 1, hi: int = 50) -> int:
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return default


def sig_calls() -> int:
    """Signature calls per run (1,000 signatures each)."""
    return _env_int("TOPTRADERS_SIG_CALLS", 10)


def newest_pages() -> int:
    """Parse calls (100 transactions each) for the newest slice."""
    return _env_int("TOPTRADERS_NEWEST_PAGES", 6)


def earliest_pages() -> int:
    """Parse calls for the earliest slice the signature walk reached."""
    return _env_int("TOPTRADERS_EARLIEST_PAGES", 4)


def launch_sig_calls() -> int:
    """Signature calls a walk may spend PAST `sig_calls()` looking for the
    token's LAUNCH, only while the newest 10,000 signatures did not reach
    it (the 2026-10-15 Cali report). Without them a busy token's "earliest
    slice" was the oldest of the newest 10,000 -- the middle of its
    history, neither its newest traders nor its first buyers, who made the
    big multiples. A signature call is one credit (a parse call is 100),
    so 20 more cost about 2% of a walk's credits; the parse budget is
    unchanged. 0 switches the search off. Env TOPTRADERS_LAUNCH_SIG_CALLS."""
    return _env_int("TOPTRADERS_LAUNCH_SIG_CALLS", 20, lo=0, hi=90)


#: How deep a walk reads: STANDARD (the budget above, every scan's walk)
#: or FULL ("Read the full history", pressed on a partial walk -- the Cali
#: report). Stored on the walk's context (`depth`) and the request row.
STANDARD, FULL = "standard", "full"


def deep_sig_calls() -> int:
    """Signature calls a FULL walk may make (1,000 each): its ceiling on
    how many transactions it can find. Env TOPTRADERS_DEEP_SIG_CALLS."""
    return _env_int("TOPTRADERS_DEEP_SIG_CALLS", 50, lo=1, hi=200)


def deep_parse_pages() -> int:
    """Parse calls a FULL walk may make (100 transactions each, 100 credits
    each): its ceiling on how many it can READ. A token with more live
    transactions than this stays partial after a full read, and the offer
    says so before the press. Env TOPTRADERS_DEEP_PARSE_PAGES."""
    return _env_int("TOPTRADERS_DEEP_PARSE_PAGES", 120, lo=1, hi=500)


# ------------------------------------------------------------- the pool --
#
# Owner, 2026-10-11: "Top 30 traders by default; Top 100 when VERIFIED
# current market cap > $50M". Verified means a CURRENT reading
# (`market_state.describe`: young, with a price and a cap) whose cap is a
# market cap -- never the FDV GeckoTerminal stands in with (`capIsFdv`),
# never a birth-time figure. Anything less stays at 30 and says why.

def large_pool() -> int:
    """The pool above the cap line (env TOPTRADERS_LARGE_POOL)."""
    return _env_int("TOPTRADERS_LARGE_POOL", 100, lo=CANDIDATES, hi=200)


def large_cap_usd() -> float:
    """The verified market cap a token must be OVER for the large pool."""
    try:
        return float(os.environ.get("TOPTRADERS_LARGE_CAP_USD", 50_000_000))
    except (TypeError, ValueError):
        return 50_000_000.0


def large_newest_pages() -> int:
    """Parse calls for the newest slice on a large-pool walk."""
    return _env_int("TOPTRADERS_LARGE_NEWEST_PAGES", 9)


def large_earliest_pages() -> int:
    """Parse calls for the earliest slice on a large-pool walk."""
    return _env_int("TOPTRADERS_LARGE_EARLIEST_PAGES", 6)


def _usd_words(v) -> str:
    """$72M / $820K / $950: a cap in the words a reason prints."""
    v = float(v)
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            n = v / div
            return f"${n:,.1f}{unit}".replace(".0" + unit, unit)
    return f"${v:,.0f}"


def pool_size(pool: dict | None) -> int:
    """The size a stored pool decision asks for; CANDIDATES when none (a
    walk stored before the rule was a 30 walk)."""
    try:
        n = int((pool or {}).get("size") or 0)
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 else CANDIDATES


def default_pool(why: str | None = None) -> dict:
    """The 30 pool when no market cap was looked at (a bulk path, a test,
    a walk asked before the rule): said as that, never as a cap verdict."""
    return {"size": CANDIDATES, "basis": "default", "state": None,
            "mcap_usd": None, "source": None, "age_s": None,
            "threshold_usd": large_cap_usd(), "large_size": large_pool(),
            "why": why or "no market cap was read for this walk"}


def pool_for(market: dict | None, *, read_at: int | float | None,
             now: float | None = None) -> dict:
    """THE pool decision, pure: {size, basis, state, mcap_usd, source,
    age_s, threshold_usd, large_size, why}.

    `market` is an index row (`audit.market.market_for`: marketCap,
    priceUsd, capIsFdv, source) or a scan summary (`token_summary`: mcap,
    price, mcap_is_fdv, market_source); `read_at` is when it was read.
    basis "verified_mcap" when the cap was verified current (either size);
    "fallback" when it could not be, and the pool stays at CANDIDATES with
    the reason -- the run shows it."""
    from services import market_state as _ms
    line = large_cap_usd()
    out = {"size": CANDIDATES, "basis": "fallback", "state": None,
           "mcap_usd": None, "source": None, "age_s": None,
           "threshold_usd": line, "large_size": large_pool(), "why": None}
    m = market if isinstance(market, dict) else None
    if not m:
        out.update(state=_ms.UNAVAILABLE, why="market cap could not be read")
        return out

    def num(*keys):
        for k in keys:
            v = m.get(k)
            if v is None or v == "":
                continue
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
        return None
    mcap, price = num("marketCap", "mcap"), num("priceUsd", "price")
    out["source"] = m.get("source") or m.get("market_source")
    out["mcap_usd"] = mcap
    if m.get("capIsFdv") or m.get("mcap_is_fdv"):
        # GeckoTerminal's FDV standing in for a cap it did not report: a
        # fully diluted figure is not the market cap the rule names.
        out.update(state=_ms.PARTIAL, mcap_usd=None,
                   why="the index reported FDV only, never used as market cap")
        return out
    if mcap is None or mcap <= 0:
        out.update(state=_ms.PARTIAL, mcap_usd=None,
                   why="no market cap was reported (FDV is never used)")
        return out
    if read_at is None:
        out.update(state=_ms.UNAVAILABLE,
                   why="when the market cap was read is unknown")
        return out
    d = _ms.describe({"ts": int(read_at), "price_usd": price,
                      "mcap_usd": mcap, "source": out["source"]},
                     now=now, core=("price_usd", "mcap_usd"))
    out.update(state=d["state"], age_s=d.get("age_s"))
    if d["state"] != _ms.CURRENT:
        out["why"] = ("market cap not verified current: "
                      + (d.get("why") or d["state"].lower()))
        return out
    out["basis"] = "verified_mcap"
    if mcap > line:
        out.update(size=large_pool(),
                   why=f"current market cap {_usd_words(mcap)}, over "
                       f"{_usd_words(line)}")
    else:
        out["why"] = (f"current market cap {_usd_words(mcap)} (not over "
                      f"{_usd_words(line)})")
    return out


#: Seconds one market read for a typed walk may take before it stays 30.
POOL_READ_TIMEOUT = 8.0


async def read_pool(chain: str, token: str, *, client=None) -> dict:
    """The pool for a walk nobody's scan has read the market for (a typed
    walk, a traders-only scan): ONE `audit.market.market_for` call -- the
    full chain, DexScreener -> Jupiter -> GeckoTerminal, never Helius --
    then `pool_for`. Any failure is the 30 pool with its reason, never a
    raise and never a guess."""
    if chain != "solana" or (token or "").lower().startswith("0x"):
        return default_pool("top traders read Solana only")
    try:
        import httpx
        from audit import market as _market
        if client is not None:
            m = await asyncio.wait_for(_market.market_for(client, token),
                                       timeout=POOL_READ_TIMEOUT)
        else:
            async with httpx.AsyncClient(timeout=POOL_READ_TIMEOUT) as c:
                m = await asyncio.wait_for(_market.market_for(c, token),
                                           timeout=POOL_READ_TIMEOUT)
        return pool_for(m, read_at=_now())
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        out = pool_for(None, read_at=None)
        out["why"] = f"market cap could not be read ({type(e).__name__})"
        return out


def walk_budget(size: int | None = None, depth: str | None = None) -> dict:
    """What a walk of this pool may read: the signature calls and the two
    parse slices. 30 is 10 + 6 + 4 = 20 calls; the large pool reads more
    transactions (default 10 + 9 + 6 = 25 calls), so the extra candidates
    are traders the walk actually saw, not the 31st-100th of the same
    1,000 transactions. Either may spend up to `launch_sig_calls()` (20)
    more SIGNATURE calls looking for the launch when the newest 10,000 did
    not reach it, so its earliest slice is the first buyers (the Cali
    report) -- at most 40 (45) calls, the winner excavation's measured
    worst case. `depth` FULL is the "Read the full history" walk."""
    large = int(size or CANDIDATES) > CANDIDATES
    if depth == FULL:
        # "Read the full history" (the Cali report): a deeper walk, asked
        # by a person with its cost said first (`full_history_offer`).
        sig, launch = deep_sig_calls(), 0
        pages = deep_parse_pages()
        newest = -(-pages // 2)
        earliest = pages - newest
    else:
        sig, launch = sig_calls(), launch_sig_calls()
        newest = large_newest_pages() if large else newest_pages()
        earliest = large_earliest_pages() if large else earliest_pages()
    return {"signature_calls": sig, "launch_signature_calls": launch,
            "newest_pages": newest,
            "earliest_pages": earliest, "page": PARSE_CHUNK,
            "signature_block": SIG_BLOCK, "depth": depth or STANDARD,
            "max_calls": sig + launch + newest + earliest}


#: A finished run this young is shown again rather than walked again: the
#: second person asking about a token in the same half hour costs nothing.
REUSE_SECONDS = 30 * 60
#: A run still "running" after this belonged to a process that died.
STALE_RUNNING = 15 * 60
#: Seconds slept between provider calls on a walk nobody is waiting on (the
#: ones a /scan or a Discovery run asked for, `top_traders_queue`): <= 2
#: calls a second on the key the alerts use, like the winner excavation.
BACKGROUND_PAUSE_S = 0.5

PARSE_CHUNK = 100
SIG_BLOCK = 1000

# One walk at a time across the process. The Helius key the walk spends is
# the one the wallet webhooks run on (~35% rate-limited already), so two
# simultaneous 20-call walks are a cost the alert path pays.
_ACTIVE: set = set()

# How a background run is started. Replaced in tests so a POST can be
# asserted without an event loop outliving the request.
SPAWN = None


def _now() -> int:
    return int(time.time())


def chain_of(token: str, chain: str | None = None) -> str:
    """The chain asked for, checked against the address by the one shared
    helper (`audit.chains.chain_for`). An EVM address with no EVM chain
    stays 'evm' -- every EVM chain answers UNSUPPORTED alike, so nothing is
    guessed -- and is never 'solana', whatever the caller passed: `chain`
    was returned as given, so a scan whose chain fell back to Solana asked
    for a Solana walk (and filed a Solana run) for an 0x token. A chain this
    bot does not read is returned as asked, to be refused by name."""
    from audit import chains as _chains
    c = (chain or "").strip().lower()
    if c and c not in _chains.BY_KEY:
        return c
    got = _chains.chain_for(token, c, guess=False)
    if got is None or (got == "solana"
                       and (token or "").lower().startswith("0x")):
        return "evm"
    return got


def supported(chain: str) -> tuple[bool, str | None]:
    if chain == "solana":
        return True, None
    try:
        from audit import chains as _chains
        name = _chains.BY_KEY[chain].name if chain in _chains.BY_KEY else (
            "EVM chains" if chain == "evm" else chain)
    except Exception:                                        # noqa: BLE001
        name = chain
    return False, UNSUPPORTED_WHY.format(name=name)


# ------------------------------------------------------------------- walk --

async def walk_solana(mint: str, *, newest: int | None = None,
                      earliest: int | None = None,
                      sig_budget: int | None = None,
                      pause_s: float = 0.0,
                      earliest_first: bool = False,
                      launch_sig_calls: int = 0) -> dict:
    """The mint's history, bounded: {"state", "why", "legs", "txs",
    "coverage", "earliest_sigs", "earliest_complete"}.

    `legs` are the mint's trades and transfers out (`legs_of`), made from
    each parse page AS IT ARRIVES; `txs` is always empty. THE RAW
    TRANSACTIONS ARE NEVER HELD (the Cali review, D3): a full read keeps up
    to 12,000 enhanced transactions -- measured at about 32 KB each in
    Python, ~380 MB at peak inside the process serving the webhooks and
    Telegram -- where its legs are a few hundred bytes each. The signature
    list keeps only what the walk reads of it (signature, time, err).

    Signatures first (cheap: 1,000 per call), then the enhanced parse of
    the newest slice and the earliest slice. A failure part-way keeps what
    was read and says where it stopped; a failure before anything was read
    is the provider's state (UNAVAILABLE with no key, RATE_LIMITED, FAILED)
    -- never an empty list, which would read as "nobody traded it".

    `newest` / `earliest` / `sig_budget` override the page budgets (the
    winner excavation wants the launch only), and `pause_s` is slept
    between consecutive provider calls: each call opens its own 4-rps
    client, so nothing else spaces calls ACROSS them.

    `earliest_first` parses the EARLIEST slice before the newest (the
    winner excavation: the launch is what it cannot get anywhere else, and
    parsed last, one refused newest page lost the first buyers and forced a
    full re-walk -- the "more wallets" review). The slices themselves are
    the same; only the order, and so which one a refusal cuts, changes.
    `earliest_complete` says every signature of a non-empty earliest slice
    was parsed.

    `launch_sig_calls`: signature calls it may spend PAST `sig_budget`,
    only while the walk has not reached the first signature -- the search
    for the LAUNCH (the 2026-10-15 Cali report: the earliest slice of a
    busy token was the middle of its history). Signatures only; the parse
    budget is the same, and the earliest slice is then the first buyers.
    A refusal on the way stops the walk like any other (`stopped`), and
    whatever was read is kept.
    """
    from providers import solana_history
    budget = sig_calls() if sig_budget is None else int(sig_budget)
    launch = max(0, int(launch_sig_calls or 0))
    n_newest = newest_pages() if newest is None else int(newest)
    n_earliest = earliest_pages() if earliest is None else int(earliest)
    sigs: list = []
    calls = 0
    before = None
    more = True
    fail_state, stopped = None, None
    # The base budget, then -- only if the start is still not reached -- the
    # launch search: one loop, because a call past the base is the same
    # call, and `more` ends both the moment the first signature is read.
    while more and calls < budget + launch:
        if calls and pause_s:
            await asyncio.sleep(pause_s)
        r = await solana_history.signature_block(mint, before=before,
                                                 limit=SIG_BLOCK)
        calls += 1
        if not r.ok:
            fail_state, stopped = r.state, (r.why or r.state)
            break
        got = (r.data or {}).get("sigs") or []
        more = bool((r.data or {}).get("more")) and bool(got)
        # Only what the walk reads (a full read sees up to 50,000).
        sigs.extend({"signature": s.get("signature"),
                     "blockTime": s.get("blockTime"), "err": s.get("err")}
                    for s in got)
        if got:
            before = got[-1].get("signature")
    # The first signature was reached only if the last block came back
    # short AND nothing failed on the way.
    reached_start = not more and fail_state is None
    live = [s["signature"] for s in sigs
            if s.get("signature") and not s.get("err")]
    times = {s["signature"]: s.get("blockTime") for s in sigs
             if s.get("signature")}
    newest = live[:n_newest * PARSE_CHUNK]
    earliest = live[max(len(newest),
                        len(live) - n_earliest * PARSE_CHUNK):]
    slices: list = []
    legs: list = []
    seen_legs: set = set()
    got_txs = 0
    parse_calls = 0
    parse_failed = False
    # The earliest slice's signatures that were parsed: the winner
    # excavation takes a launch's first buyers from THESE only, because the
    # newest slice's buyers sit after an unread gap and are not "first".
    earliest_read: list = []
    order = (("newest", newest), ("earliest", earliest))
    if earliest_first:
        order = order[::-1]
    for which, part in order:
        if not part:
            continue
        read_here = 0
        for i in range(0, len(part), PARSE_CHUNK):
            chunk = part[i:i + PARSE_CHUNK]
            if pause_s:
                await asyncio.sleep(pause_s)
            pr = await solana_history.parse_page(chunk)
            parse_calls += 1
            if not pr.ok:
                # A refused parse (a 429 most likely) is not retried in a
                # loop: the walk stops and keeps what it has.
                parse_failed = True
                fail_state, stopped = pr.state, (pr.why or pr.state)
                break
            page = (pr.data or {}).get("txs") or []
            got_txs += len(page)
            # Into legs NOW, the page dropped (D3, above).
            legs.extend(legs_of(page, mint, seen=seen_legs))
            del page
            read_here += len(chunk)
        if read_here:
            span = [times.get(s) for s in part[:read_here] if times.get(s)]
            slices.append({"which": which, "signatures": read_here,
                           "from_ts": min(span) if span else None,
                           "to_ts": max(span) if span else None})
            if which == "earliest":
                earliest_read = part[:read_here]
        if parse_failed:
            break
    parsed = sum(s["signatures"] for s in slices)
    cov = _coverage(sigs, calls, budget, reached_start, slices, parse_calls,
                    parsed, stopped, more,
                    parse_budget=n_newest + n_earliest)
    if launch:
        # The launch search, said apart: what it may spend, what it spent,
        # and whether it found the first signature.
        cov["launch_search"] = {"budget": launch,
                                "calls": max(0, calls - budget),
                                "reached": bool(reached_start)}
    # Something read is a result, with the stop recorded in the coverage.
    # Nothing read after a failure is the provider's state -- never an empty
    # list. Nothing read because the mint has no signatures is an honest
    # empty walk (complete, zero trades).
    if fail_state and not got_txs:
        return {"state": fail_state, "why": stopped, "legs": [], "txs": [],
                "coverage": cov, "earliest_sigs": [],
                "earliest_complete": False}
    return {"state": OK, "why": None, "legs": legs, "txs": [],
            "coverage": cov, "earliest_sigs": earliest_read,
            "earliest_complete": bool(earliest)
            and len(earliest_read) == len(earliest)}


def _coverage(sigs, calls, budget, reached_start, slices, parse_calls,
              parsed, stopped, more, parse_budget=None) -> dict:
    times = [s.get("blockTime") for s in sigs if s.get("blockTime")]
    live = sum(1 for s in sigs if not s.get("err"))
    return {
        "signature_calls": calls,
        "signature_call_budget": budget,
        "signatures_seen": len(sigs),
        "failed_signatures": len(sigs) - live,
        "reached_start": bool(reached_start),
        "more_history": bool(more) and not reached_start,
        "parse_calls": parse_calls,
        "parse_budget": (newest_pages() + earliest_pages()
                         if parse_budget is None else parse_budget),
        "transactions_read": parsed,
        "unread_transactions": max(0, live - parsed),
        "newest_ts": max(times) if times else None,
        "oldest_ts": min(times) if times else None,
        "slices": slices,
        "complete": bool(reached_start) and parsed >= live and not stopped,
        "stopped": stopped or None,
        "provider_calls": calls + parse_calls,
    }


#: The coverage keys `scope_of` reads -- all a play keeps of a partial
#: walk's coverage (`_play_of`), so the Top traders tab can say the same
#: words without decoding every walk.
_SCOPE_KEYS = ("transactions_read", "signatures_seen", "failed_signatures",
               "unread_transactions", "slices", "reached_start",
               "oldest_ts", "complete", "stopped", "signature_calls")


def scope_of(cov: dict | None) -> dict | None:
    """WHAT A WALK'S RANKING IS RANKED OVER, in the words every surface
    prints -- the run page's panel, the walk's own page, the Top traders
    tab, /toptraders and the /scan card's line (one source, so Telegram and
    the web never disagree).

    THE 2026-10-15 REPORT ("watching Cali, it shows wrong Top traders
    data"): "Top traders — 30 of top 30" sat over $1-$30 traders of a $268K
    token. The walk had read the NEWEST 1,000 of at least 10,000
    transactions; the token's real top traders -- above all the early
    buyers, who made the big multiples -- were in the 9,000 it never read.
    A ranking of part of a history is "most profitable in what was read",
    never "top 30" (a floor is not a total).

    {complete, read, seen, seen_floor, launch, newest, earliest, unread,
    stopped, short, headline, caveat} -- None with no coverage (a walk that
    failed or is still running). `seen` is a FLOOR while the signature walk
    did not reach the first transaction (`seen_floor`), and is said "at
    least". `launch`: the earliest slice read IS the token's first
    transactions. A COMPLETE walk read every transaction from the launch,
    and its surfaces keep their words."""
    if not isinstance(cov, dict) or not cov:
        return None

    def n(key):
        try:
            return int(cov.get(key) or 0)
        except (TypeError, ValueError):
            return 0
    read, seen, unread = (n("transactions_read"), n("signatures_seen"),
                          n("unread_transactions"))
    slices = {s.get("which"): s for s in cov.get("slices") or []
              if isinstance(s, dict)}
    new = int((slices.get("newest") or {}).get("signatures") or 0)
    ear_s = slices.get("earliest") or {}
    ear = int(ear_s.get("signatures") or 0)
    reached = bool(cov.get("reached_start"))
    launch = bool(reached and ear and ear_s.get("from_ts") is not None
                  and ear_s.get("from_ts") == cov.get("oldest_ts"))
    complete = bool(cov.get("complete"))
    floor = not reached
    stopped = cov.get("stopped") or None
    out = {"complete": complete, "read": read, "seen": seen,
           "seen_floor": floor, "launch": launch, "newest": new,
           "earliest": ear, "unread": unread, "stopped": stopped}
    if complete:
        out.update(short="complete",
                   headline=(f"Every one of its {read:,} transactions read, "
                             "from the launch"),
                   caveat=None)
        return out
    total = f"at least {seen:,}" if floor else f"{seen:,}"
    if new and ear:
        what = (f"the launch's first {ear:,} and the newest {new:,}"
                if launch else f"the newest {new:,} and {ear:,} older ones")
    elif new:
        what = f"the newest {new:,}"
    elif ear:
        what = (f"the launch's first {ear:,}" if launch
                else f"{ear:,} of the oldest the walk reached")
    else:
        what = None
    head = (f"Most profitable in {read:,} of {total} transactions read"
            + (f" ({what})" if what else ""))
    if stopped:
        caveat = ("the provider refused part-way, so the rest was not read: "
                  "a trader whose trades fell there is absent, not "
                  "unprofitable")
    elif launch:
        caveat = (f"the {unread:,} in between were not read: a trader whose "
                  "trades fell there is absent, not unprofitable")
    else:
        caveat = ("the token's biggest (often earliest) traders may be in "
                  "the part not read: absent, not unprofitable")
    out.update(short="partial read", headline=head, caveat=caveat)
    return out


# ------------------------------------------------------------ the trades --

#: The two sides that are trades. A `transfer_out` row (`legs_of`) is not
#: one: it is never priced, never counted as a trade, and never a mark.
TRADE_SIDES = ("buy", "sell")
TRANSFER_OUT = "transfer_out"


def legs_of(txs: list, mint: str, *, seen: set | None = None) -> list:
    """Every trade of `mint`, one leg per (transaction, fee payer) -- plus
    every movement of it OUT of the fee payer's wallet that was not a trade.

    `flows.read` decides buy/sell and the payment, exactly as it does for a
    tracked wallet; `_sent_out` the movement out when it was no trade. Only legs naming THIS mint are kept: a route
    that touched it in passing produced no leg for it, and a transfer is a
    transfer, not a trade -- never a buy, a sell, a price or a P&L.

    TOKENS THAT LEFT THE WALLET LEAVE THE BAG (the review of the total-P&L
    rank). Kept as `transfer_out` rows, they go through
    `intel.positions.replay`'s own branch: the moved share of the quantity
    AND of the cost leaves the bag pro rata and nothing is realised. Without
    them a bundler that bought at launch and sent its supply on stayed
    "holding" here and ranked first on a paper gain for tokens it no longer
    had. Every outbound non-trade movement counts (a send, a burn, an LP
    deposit, a stake): the ledger leaves a burn or an LP deposit out of its
    MONEY, but the only question here is what is still in this wallet to
    mark, and none of those is. A plain (unchecked) SPL transfer names no
    mint, so the mint's signature list never shows it: "still holding" is
    only ever within what was read.

    `seen` is shared across calls when a walk turns its parse pages into
    legs one page at a time (`walk_solana`): one leg per (transaction, fee
    payer) across the whole walk.
    """
    out = []
    seen = set() if seen is None else seen
    for tx in txs or []:
        signer = (tx or {}).get("feePayer")
        sig = (tx or {}).get("signature")
        if not signer or not sig or (sig, signer) in seen:
            continue
        seen.add((sig, signer))
        got = flows.read(tx, {signer})
        mine = [leg for leg in got.get("legs") or []
                if leg.get("mint") == mint and leg.get("wallet") == signer]
        out.extend(mine)
        if mine:
            continue
        sent = _sent_out(tx, signer, mint)
        if sent > 0:
            out.append({"sig": sig, "wallet": signer, "mint": mint,
                        "side": TRANSFER_OUT, "qty": sent,
                        "ts": int(tx.get("timestamp") or 0),
                        "unpriced": True})
    return out


def _sent_out(tx: dict, wallet: str, mint: str) -> float:
    """How much of `mint` LEFT `wallet` in a transaction that was no trade
    for it: what the transfer list sent out less what came back, so a route
    that passed the token through moved nothing. Read from the transaction
    in hand and kept nowhere -- RayTrack stores no token transfers (owner,
    2026-10-30); this only stops a bag that left being marked as held."""
    net = 0.0
    for t in tx.get("tokenTransfers") or []:
        if t.get("mint") != mint:
            continue
        try:
            q = float(t.get("tokenAmount") or 0)
        except (TypeError, ValueError):
            continue
        if t.get("fromUserAccount") == wallet:
            net += q
        if t.get("toUserAccount") == wallet:
            net -= q
    return net if net > 1e-12 else 0.0


async def price_legs(legs: list) -> list:
    """Each leg as a ledger trade: USD from `flows.value_leg` at the hourly
    SOL price of its own hour. No price within 2h -> UNPRICED (usd None).
    A `transfer_out` row is never valued: usd None, and no price is asked
    for its hour."""
    from providers import prices as _prices
    need = sorted({int(l.get("ts") or 0) for l in legs
                   if l.get("side") in TRADE_SIDES
                   and l.get("ts") and float(l.get("sol") or 0) > 0
                   and not l.get("unpriced")})
    px = await _prices.native_prices("solana", need) if need else {}
    out = []
    for leg in legs:
        if leg.get("side") == TRANSFER_OUT:
            out.append({"wallet": leg["wallet"], "side": TRANSFER_OUT,
                        "qty": float(leg.get("qty") or 0), "usd": None,
                        "usd_basis": None, "ts": int(leg.get("ts") or 0),
                        "tx_hash": leg.get("sig"), "kind": leg.get("kind")})
            continue
        usd, basis = flows.value_leg(leg, (px or {}).get(int(leg.get("ts") or 0)))
        out.append({"wallet": leg["wallet"], "side": leg["side"],
                    "qty": float(leg.get("qty") or 0), "usd": usd,
                    "usd_basis": basis, "ts": int(leg.get("ts") or 0),
                    "tx_hash": leg.get("sig"),
                    # A buy delivered to another wallet leaves this one's
                    # bag at once (`intel.positions._with_deliveries`): no
                    # open bag marked at the walk's price that it never held.
                    "recipient": leg.get("recipient")})
    return out


def trader_stats(wallet: str, trades: list, mint: str,
                 now: int | None = None, mark: dict | None = None) -> dict:
    """One wallet's record ON THIS TOKEN, through `intel.positions.replay`
    -- weighted average cost, the ledger's own arithmetic.

    Realised P&L is over the PRICED share of the bag only; a sell of a bag
    whose cost was never known realises UNKNOWN, never 0. Return % is the
    realised P&L over the cost those priced sales took out of the bag.

    UNREALISED (the 2026-10-10 report) is the open bag at `mark` (the
    walk's price, `_token_facts`) minus the cost still in it -- only when
    EVERY token in the bag carried a priced cost: a bag partly bought in a
    token nobody priced has an unknown cost, and marking it would charge a
    known cost against an unknown one. `total_usd` adds the halves that are
    known, and `pnl_basis` says which they were; with neither it is None
    (counted, not ranked), never 0.
    """
    events = _positions.replay(trades, chain="solana", wallet=wallet,
                               token=mint)
    p = events[-1]["position"] if events else _positions.Position(
        chain="solana", wallet=wallet, token=mint)
    realised_here = [e["realised_here"] for e in events
                     if e.get("realised_here") is not None]
    cost_out = sum((e["cost_before"] - e["cost_after"]) for e in events
                   if e.get("realised_here") is not None)
    realised = sum(realised_here) if realised_here else None
    # CONSISTENCY: of the sales that realised a priced result, how many made
    # money. One lucky exit and four losing ones is a different trader from
    # five winners with the same total; an unpriced sale is not graded.
    wins = sum(1 for x in realised_here if x > 0)
    total = p.buys + p.sells
    priced = p.priced_buys + p.priced_sells
    open_ = p.is_open
    if total and priced == total:
        confidence = "all_priced"
    elif priced:
        confidence = "partly_priced"
    else:
        confidence = "unpriced"
    first = p.first_entry_ts
    last_ts = max((t.get("ts") or 0) for t in trades) if trades else None
    unreal, unreal_why = None, None
    px = (mark or {}).get("usd")
    after = (mark or {}).get("after")
    first_seen = min((int(t.get("ts") or 0) for t in trades), default=None)
    if open_:
        if not p.priced_buys or p.priced_qty < p.qty * (1 - 1e-6):
            unreal_why = ("no buy of it carried a price" if not p.priced_buys
                          else "part of the open bag has no priced cost")
        elif after is not None and (first_seen or 0) < after:
            # A PARTIAL walk skips the middle of the history. A wallet seen
            # before that gap may have sold in it: "still holding" is only
            # within what was read, and marking that bag would rank a
            # launch buyer who sold long ago by a paper gain on tokens it
            # no longer has.
            unreal_why = ("it traded before the part of the history the "
                          "walk did not read, so what it holds now is not "
                          "known")
        elif not px or px <= 0:
            unreal_why = "no priced trade to mark the open bag at"
        else:
            unreal = p.qty * float(px) - p.cost_basis_usd
    known = [x for x in (realised, unreal) if x is not None]
    total_pnl = sum(known) if known else None
    # THE POSITION'S SIZE, priced (`rank_min_size_usd`, the Cali report):
    # the larger of what went in and what came out plus what is still held
    # at the mark. None when nothing of it carried a price.
    held_value = p.qty * float(px) if unreal is not None else None
    size = (max(p.invested_usd if p.priced_buys else 0.0,
                (p.proceeds_usd if p.priced_sells else 0.0)
                + (held_value or 0.0))
            if (p.priced_buys or p.priced_sells or held_value is not None)
            else None)
    basis = ("realised+unrealised" if realised is not None and unreal is not None
             else "realised" if realised is not None
             else "unrealised" if unreal is not None else None)
    # NO REALISED FIGURE IS TWO DIFFERENT FACTS (the review: a wallet that
    # sold half at an unquotable moment read "nothing realised"). A wallet
    # that never sold realised nothing; one that sold with no priced result
    # realised an UNKNOWN amount, and says why -- unknown is not zero.
    if realised is not None:
        realised_state, realised_why = "realised", None
    elif not p.sells:
        realised_state, realised_why = "none", "it has not sold"
    else:
        realised_state = "unknown"
        realised_why = (
            "a sale could not be priced (paid in a token nobody prices, or "
            "no SOL price within 2h of it)" if p.unpriced_exits else
            "it sold tokens whose cost is unknown (bought unpriced, before "
            "what was read, or received)")
    return {
        "wallet": wallet,
        "realised_usd": round(realised, 2) if realised is not None else None,
        "return_pct": (round(100.0 * realised / cost_out, 1)
                       if realised is not None and cost_out > 0 else None),
        # The priced cost that return is OVER (what its priced sales took
        # out of the bag): the floor the pool's return half checks, so a
        # dust sale of a big bag is not a "+4,900%" either.
        "return_cost_usd": (round(cost_out, 2)
                            if realised is not None and cost_out > 0
                            else None),
        "invested_usd": round(p.invested_usd, 2) if p.priced_buys else None,
        "proceeds_usd": round(p.proceeds_usd, 2) if p.priced_sells else None,
        "size_usd": round(size, 2) if size is not None else None,
        "unbacked_proceeds_usd": (round(p.unbacked_proceeds_usd, 2)
                                  if p.unbacked_proceeds_usd else None),
        "avg_entry_usd": p.avg_entry_usd,
        "avg_exit_usd": p.avg_exit_usd,
        "buys": p.buys, "sells": p.sells, "trades": total,
        "bought_qty": p.bought_qty, "sold_qty": p.sold_qty,
        "held_qty": p.qty if open_ else 0.0,
        "first_ts": first, "last_ts": last_ts or None,
        "last_exit_ts": p.last_exit_ts,
        # Closed: entry to last exit. Open: unknown length (still running),
        # so the start is given instead of a number that keeps growing.
        "hold_seconds": p.holding_seconds,
        "still_holding": bool(open_),
        "status": ("holding" if open_ else "sold_out" if p.sells
                   else "sent_away" if p.transfers_out else "no_sells"),
        # Tokens it moved out without selling (`legs_of`): they left the
        # bag, and the open bag is marked on what is left.
        "transfers_out": p.transfers_out,
        "transferred_out_qty": (p.transferred_out_qty
                                if p.transfers_out else None),
        "realised_state": realised_state,
        "realised_why": realised_why,
        "best_trade_usd": (round(max(realised_here), 2)
                           if realised_here else None),
        "worst_trade_usd": (round(min(realised_here), 2)
                            if realised_here else None),
        "graded_sales": len(realised_here),
        "profitable_sales": wins,
        "consistency": (round(100.0 * wins / len(realised_here), 1)
                        if realised_here else None),
        "priced_trades": priced,
        "priced_share": round(priced / total, 3) if total else None,
        "confidence": confidence,
        "unpriced_exits": p.unpriced_exits,
        # Sold more than the read window shows it buying: it bought before
        # the window, or received tokens by transfer. Its realised figure is
        # over what WAS seen, and the row says so.
        "unbacked_sells": int((p.evidence or {}).get("unbacked_sells") or 0),
        # The open bag at the walk's price, the sum the rank uses, and what
        # that sum is made of. `open_unmarked`: it still holds, and the
        # total leaves that bag out (`unrealised_why` says why).
        "unrealised_usd": round(unreal, 2) if unreal is not None else None,
        "unrealised_why": unreal_why,
        "total_usd": round(total_pnl, 2) if total_pnl is not None else None,
        "pnl_basis": basis,
        "open_unmarked": bool(open_ and unreal is None),
        # What the bag was valued at, and when (`_token_facts`' mark).
        "mark_usd": float(px) if unreal is not None else None,
        "mark_ts": ((mark or {}).get("ts") if unreal is not None else None),
    }


def _infrastructure(wallets: list) -> dict:
    """{wallet: why} for the ones that are not traders: a known service,
    or a stored label naming an exchange, pool, router or machinery --
    `wallet_quality.infrastructure`, the rule Top Wallets applies."""
    out: dict = {}
    try:
        from audit.known_services import is_service
        for w in wallets:
            if is_service("solana", w):
                out[w] = "a known exchange or service address"
    except Exception:                                        # noqa: BLE001
        pass
    try:
        from services import wallet_quality as _wq
        ctxs = _wq.contexts_for("solana", [w for w in wallets
                                           if w not in out]) or {}
        for w, ctx in ctxs.items():
            inf = _wq.infrastructure(ctx)
            if inf.get("excluded_from_rankings"):
                out[w] = inf.get("why") or "infrastructure"
    except Exception:                                        # noqa: BLE001
        pass
    return out


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def strong_min_return() -> float:
    """Return % on the token a play needs to count as STRONG."""
    return _env_float("TOPTRADERS_STRONG_MIN_RETURN", 50.0)


def strong_min_usd() -> float:
    """Priced cost a play needs, so a $3 bag that tripled is not 'strong'."""
    return _env_float("TOPTRADERS_STRONG_MIN_USD", 100.0)


def pct_min_cost_usd() -> float:
    """The priced cost a return must be measured over before it can put a
    wallet in the pool by RETURN %. A $5 buy sold at 50x is +4,900% and
    $245: ranked by % alone, launch dust would fill every slot. Read at
    call time, like every other knob here."""
    return max(0.0, _env_float("TOPTRADERS_PCT_MIN_COST_USD", 250.0))


def rank_min_size_usd() -> float:
    """The smallest priced POSITION a trader needs to be RANKED at all --
    by total, by realised or by return % (the 2026-10-15 Cali report: the
    "top 30" of a $268K token were $1-$30 traders, #3 "$2.52 on $19.86").
    The size is `trader_stats`' `size_usd`: the larger of what it put in
    (priced buys) and what it took out plus what it still holds at the
    walk's mark -- so a $50 buy now worth $5,000 is no dust. Under it a
    trader is COUNTED (`dust`), never ranked; the panels say the floor.
    Read at call time, like every other knob here."""
    return max(0.0, _env_float("TOPTRADERS_RANK_MIN_SIZE_USD", 100.0))


#: Share of the wallet's trades on the token that must carry a price: a
#: result over a tenth of its trades is mostly unknown, not strong.
STRONG_MIN_PRICED_SHARE = 0.5


#: THE COPYABLE PLAY (owner, 2026-10-25: airdrop and transfer dumpers
#: "inflate win rates but are impossible to copy-trade"). A play that SOLD
#: more than UNBACKED_SELL_RATIO of what it bought on this token was fed by
#: an airdrop or a transfer in -- its "win" is proceeds of tokens nobody
#: could have bought beside it; one that bought under MIN_COPY_BUY_USD on
#: the open market is not a trade anybody follows.
UNBACKED_SELL_RATIO = 1.15
MIN_COPY_BUY_USD = 50.0


def copyable_play(row: dict) -> tuple[bool, str | None]:
    """(copyable, why not) for one trader's play on this token -- the ONE
    test `strong_of` and the realised / return ranking turns read, so a
    dumper is never ranked "top realised" nor proposed. Unknown sizes are
    said as unknown by `strong_of`; this only refuses what is KNOWN."""
    bought = float(row.get("bought_qty") or 0.0)
    sold = float(row.get("sold_qty") or 0.0)
    if sold > 0 and sold > bought * UNBACKED_SELL_RATIO:
        return False, (f"sold {'all of a bag it never bought' if bought <= 0 else f'{100.0 * sold / bought:.0f}% of what it bought'}"
                       " on this token (an airdrop or a transfer in)")
    inv = row.get("invested_usd")
    if inv is not None and inv < MIN_COPY_BUY_USD:
        return False, (f"bought ${inv:,.0f} on the open market, under "
                       f"${MIN_COPY_BUY_USD:,.0f}")
    return True, None


def strong_of(row: dict) -> tuple[bool, list]:
    """(strong, why) for one trader ON THIS TOKEN.

    The filter between "top 30 by total P&L" and "worth proposing": the
    rank is never the verdict. A strong play made money (realised > 0), by a
    margin (return >= TOPTRADERS_STRONG_MIN_RETURN), on a size that is not
    dust (priced cost >= TOPTRADERS_STRONG_MIN_USD), with most of its trades
    priced. Every failed condition is named -- an unknown is said as
    unknown, never as a loss. It is about the PLAY: whether the WALLET is
    good is its own ledger's verdict, which promote_pass asks separately.

    UNREALISED NEVER MAKES A PLAY STRONG. The rank counts the open bag at
    the walk's price; a strong play still needs a realised exit -- a paper
    gain is not money made, so an unrealised-only row is never strong.
    """
    why: list = []
    r, ret, inv = (row.get("realised_usd"), row.get("return_pct"),
                   row.get("invested_usd"))
    lo_ret, lo_usd = strong_min_return(), strong_min_usd()
    if r is None:
        why.append("no realised result on the token"
                   + (" (an open bag's paper gain is not an exit)"
                      if row.get("unrealised_usd") is not None else ""))
    elif r <= 0:
        why.append(f"realised {'-' if r < 0 else ''}${abs(r):,.0f} on the token")
    if ret is None:
        why.append("return not measurable over a priced cost")
    elif ret < lo_ret:
        why.append(f"return {ret:.0f}%, under {lo_ret:.0f}%")
    if inv is None:
        why.append("size unknown (no priced buy)")
    elif inv < lo_usd:
        why.append(f"bought ${inv:,.0f}, under ${lo_usd:,.0f}")
    ok, not_copyable = copyable_play(row)
    if not ok:
        why.append(not_copyable)
    share = row.get("priced_share")
    if row.get("confidence") == "unpriced":
        why.append("none of its trades priced")
    elif share is not None and share < STRONG_MIN_PRICED_SHARE:
        why.append(f"only {share:.0%} of its trades priced")
    if why:
        return False, why
    return True, [f"+${r:,.0f} realised, {ret:.0f}% on ${inv:,.0f} bought"]


#: THE MARK (what an open bag is valued at) is the MEDIAN price of the
#: newest MARK_TRADES priced trades of at least `mark_min_usd()`, by
#: wallets that are not infrastructure, within MARK_WINDOW_S of the newest
#: of them. Not one trade's price (the review): a trade's USD is the fee
#: payer's whole lamport change -- fees, tips, and the 0.00204 SOL rent of
#: a token account it opened (refunded when a sell closes one) -- so a
#: 0.004 SOL bot buy implied about twice the swap price, and that one dust
#: trade re-marked every bag and reordered the pool. The floor drops dust;
#: the median drops what is left of an outlier; the window keeps a price
#: from days ago out of "the price now".
MARK_TRADES = 5
MARK_WINDOW_S = 3600


def mark_min_usd() -> float:
    """The smallest trade (USD) whose price can be a mark."""
    return _env_float("TOPTRADERS_MARK_MIN_USD", 5.0)


def _mark_of(priced: list) -> dict | None:
    """The mark over `priced` (priced buys and sells, infrastructure already
    left out): {usd, ts (the newest trade used), from_ts, trades, min_usd,
    basis}, or None when nothing was priced. When no trade reaches the
    floor, every size is used -- and the basis says so."""
    if not priced:
        return None
    floor = mark_min_usd()
    big = [t for t in priced if float(t["usd"]) >= floor]
    pool = big or priced
    key = lambda t: (int(t.get("ts") or 0), str(t.get("tx_hash") or ""))
    pool = sorted(pool, key=key, reverse=True)
    newest = int(pool[0].get("ts") or 0)
    used = [t for t in pool
            if int(t.get("ts") or 0) >= newest - MARK_WINDOW_S][:MARK_TRADES]
    prices = sorted(float(t["usd"]) / float(t["qty"]) for t in used)
    mid = len(prices) // 2
    med = (prices[mid] if len(prices) % 2
           else (prices[mid - 1] + prices[mid]) / 2.0)
    n = len(used)
    size = (f"of at least ${floor:,.0f} " if big
            else f"(none reached ${floor:,.0f}, so every size) ")
    return {"usd": med, "ts": newest or None,
            "from_ts": int(used[-1].get("ts") or 0) or None,
            "trades": n, "min_usd": floor if big else None,
            "basis": (f"the median price of the newest {n} priced trade"
                      f"{'s' if n != 1 else ''} {size}the walk read"
                      if n > 1 else
                      f"the newest priced trade {size}the walk read"),
            "after": None}


def _mark_words(mark: dict | None) -> str:
    """What an open bag was valued at, and when, in words: "$0.0123 a
    token (the median price of ..., to 2026-10-10 14:02 UTC)". A walk
    stored before the median says its newest priced trade, as it was."""
    if not mark or mark.get("usd") is None:
        return "the walk's price (no priced trade to value it at)"
    when = (time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(int(mark["ts"])))
            if mark.get("ts") else "time not recorded")
    return (f"${float(mark['usd']):.6g} a token ("
            f"{mark.get('basis') or 'the newest priced trade the walk read'}"
            f", to {when})")


def _token_facts(trades: list, infra: dict, coverage: dict | None) -> dict:
    """What the whole read says about the token, computed ONCE per run:
    the lowest and highest priced price, the MARK (`_mark_of`: the median
    of the newest few real-sized trades read -- the walk reads the newest
    slice first, so on a live token it is the price now, and it is said
    with its time), each wallet's place among the first buyers, and up to
    when that place is exact.

    Entry order is exact only over a stretch read from the LAUNCH: the walk
    reached the first signature and either read everything or read the
    earliest slice whole (its oldest transaction is the walk's oldest). A
    wallet whose first buy fell after that stretch has no exact place --
    the unread middle may hold earlier buyers -- so its rank is None.
    """
    priced = [t for t in trades
              if t.get("side") in TRADE_SIDES
              and t.get("usd") is not None and float(t.get("usd") or 0) > 0
              and float(t.get("qty") or 0) > 0]
    px = [float(t["usd"]) / float(t["qty"]) for t in priced]
    mark = _mark_of([t for t in priced if t.get("wallet") not in infra])
    # WHAT A MARK MAY VALUE. Everything from the newest slice's oldest
    # transaction to now was read; a walk that left transactions unread
    # (`unread_transactions`) has a gap before that, and a bag seen before
    # the gap may have been sold inside it. `after` is where the read
    # stretch reaching now begins; with none read, nothing is marked.
    cov0 = coverage or {}
    if mark and (cov0.get("unread_transactions") or 0) > 0:
        new = next((s for s in cov0.get("slices") or []
                    if s.get("which") == "newest"), None)
        if new and new.get("from_ts") is not None:
            mark["after"] = int(new["from_ts"])
        else:
            mark = None
    order: dict = {}
    first: dict = {}
    for t in sorted((t for t in trades if t.get("side") == "buy"
                     and t.get("wallet") not in infra),
                    key=lambda t: (int(t.get("ts") or 0),
                                   str(t.get("tx_hash") or ""))):
        w = t["wallet"]
        if w not in order:
            order[w] = len(order) + 1
            first[w] = int(t.get("ts") or 0)
    cov = coverage or {}
    exact_to = None
    if cov.get("complete"):
        exact_to = float("inf")
    elif cov.get("reached_start"):
        ear = next((s for s in cov.get("slices") or []
                    if s.get("which") == "earliest"), None)
        if ear and ear.get("from_ts") is not None \
                and ear.get("from_ts") == cov.get("oldest_ts"):
            exact_to = ear.get("to_ts")
    return {"low": min(px) if px else None, "high": max(px) if px else None,
            "mark": mark,
            "order": order, "first_buy": first, "exact_to": exact_to}


def entry_exit(stats: dict, facts: dict) -> dict:
    """Entry and exit QUALITY on the token, against the whole read.

    entry_rank    its first buy's place among the token's buyers (None when
                  the read cannot place it exactly, see `_token_facts`)
    entry_vs_low  its average entry over the lowest price read (1.0 = it
                  bought the low; 3.0 = paid three times the low)
    exit_capture  its average exit as % of the highest price read
    Each is None when its own side was never priced: unknown, not zero.
    """
    w = stats.get("wallet")
    low, high = facts.get("low"), facts.get("high")
    ent, ex = stats.get("avg_entry_usd"), stats.get("avg_exit_usd")
    rank_ = (facts.get("order") or {}).get(w)
    exact_to = facts.get("exact_to")
    fb = (facts.get("first_buy") or {}).get(w)
    return {
        "entry_rank": (rank_ if rank_ is not None and exact_to is not None
                       and fb is not None and fb <= exact_to else None),
        "entry_vs_low": (round(ent / low, 2)
                         if ent is not None and low else None),
        "exit_capture": (round(100.0 * ex / high, 1)
                         if ex is not None and high else None),
    }


def interleave(n: int, rankings) -> dict:
    """{wallet: the ranking that took it}: EXACTLY `n` unique wallets (fewer
    only when the rankings together hold fewer), taken ONE AT A TIME in
    turn -- the best not-yet-taken wallet of the first ranking, then of the
    second, then of the third, round after round. A ranking that runs out
    is skipped; a wallet two rankings share is taken once, by the first to
    reach it.

    THE OWNER'S RULE (2026-10-14 master prompt, section 5): "the trader
    candidate pool must be EXACTLY the number of UNIQUE wallets it claims".
    The union this replaces kept the top N of EACH ranking -- up to N + 60
    wallets under a "top 30" heading -- so every surface's "top 30" was a
    floor nobody stated. Pure; no provider, no store."""
    n = max(0, int(n))
    picked: dict = {}
    seq = [(name, list(rows)) for name, rows in rankings]
    pos = [0] * len(seq)
    while len(picked) < n:
        moved = False
        for i, (name, rows) in enumerate(seq):
            if len(picked) >= n:
                break
            while pos[i] < len(rows) and rows[pos[i]]["wallet"] in picked:
                pos[i] += 1
            if pos[i] < len(rows):
                picked[rows[pos[i]]["wallet"]] = name
                pos[i] += 1
                moved = True
        if not moved:
            break
    return picked


def rank(trades: list, mint: str, *, limit: int = CANDIDATES,
         coverage: dict | None = None) -> dict:
    """Group by wallet, rebuild each position, drop infrastructure, and
    keep EXACTLY `limit` unique wallets taken in turn from three rankings
    on the token (`interleave`): TOTAL P&L -- realised plus the open bag
    marked at the walk's price (`_mark_of`, `trader_stats`) -- realised
    P&L, and return % over the cost floor (below).

    THE 2026-10-10 REPORT: ranked by realised alone, $QI's walk saw 68
    traders and ranked 2 -- a wallet that never sold had no number, so the
    "top 30 traders" were the two that had exited. The owner asked for the
    top 30 traders, holders and sellers alike. A wallet with NEITHER a
    realised figure NOR a priced open bag (every buy unpriced, say) is
    still counted, not ranked: it has no number to rank by, and a zero
    would be a claim.

    Each ranked row also carries its entry/exit quality (`entry_exit`,
    against token-wide facts computed once), its consistency, and whether
    it was a STRONG play (`strong_of`) -- the filter that keeps the rank
    from being read as the verdict.

    REALISED TAKES ITS TURNS (the review). Cut by total alone, 35 launch
    holders each +$400 on paper filled all 30 slots and the 10 traders who
    actually sold for +100% were never judged, never observed, never read
    -- "Strong plays: 0" on exactly the winning tokens, and a strong play
    needs a realised exit. A wallet the realised ranking took is
    `kept_for` "realised" and, shown in total order, may rank below
    wallets the total ranking took.

    AND RETURN % TAKES ITS TURNS (the 2026-10-14 report: "if we find 25 top
    traders based on pnl $ and pnl %"). A trader who turned $400 into
    $4,000 is a top trader the dollar cut can miss on a token where whales
    made $20K. Ranked by `return_pct` (realised over the priced cost its
    sales took out) only where that cost is at least `pct_min_cost_usd()`
    ($250): by % alone, launch dust at 50x would fill every slot. Unknown
    return is never ranked. Kept as `kept_for` "return".

    EXACTLY `limit` UNIQUE WALLETS (owner, 2026-10-14 master prompt,
    section 5). The three cuts used to be a UNION of top-N each -- up to
    N + 60 wallets under a "top 30" heading. Now the turns stop at N, so
    "top 30" / "top 100" is the count, and the backfill's scan line takes
    at most N from one walk. Shown in total order; `by_total`,
    `realised_extra` and `return_extra` count which ranking took each."""
    by: dict = {}
    for t in trades:
        by.setdefault(t["wallet"], []).append(t)
    # A wallet seen only SENDING the token (`legs_of`' transfer rows) is not
    # a trader of it: it is neither counted nor ranked.
    by = {w: ts for w, ts in by.items()
          if any(t.get("side") in TRADE_SIDES for t in ts)}
    infra = _infrastructure(list(by))
    facts = _token_facts(trades, infra, coverage)
    stats = [trader_stats(w, ts, mint, mark=facts.get("mark"))
             for w, ts in by.items() if w not in infra]
    measured = [s for s in stats if s["total_usd"] is not None]
    n = max(0, int(limit))
    floor = pct_min_cost_usd()
    # NO DUST AS "TOP" (the 2026-10-15 Cali report: the ranked rows of a
    # $268K token were $1-$30 positions, #1 "$22.32 on $730", #3 "$2.52 on
    # $19.86"). A trader whose priced position is under the size floor is
    # COUNTED (`dust`) and ranked by none of the three: a P&L of cents on
    # a few dollars is not a top trader's, however few traders there are.
    size_floor = rank_min_size_usd()
    sized = [s for s in measured if (s.get("size_usd") or 0) >= size_floor]
    dust = len(measured) - len(sized)
    by_total = sorted(sized, key=lambda s: (-s["total_usd"], s["wallet"]))
    # THE BEST OF EACH RANKING, NOT ITS TAIL (the review). In strict turns,
    # once the profitable sellers ran out the realised and return turns took
    # LOSING wallets -- a $-2,000 seller labelled "top realised P&L on this
    # token" -- and pushed out positive-total traders the old union always
    # kept. Only a realised PROFIT and a positive return take a turn there;
    # a ranking with nothing positive left gives its turns to the others.
    # And only a COPYABLE play (`copyable_play`): an airdrop dumper's
    # proceeds are not a realised profit anybody could have followed.
    by_realised = sorted((s for s in sized
                          if s["realised_usd"] is not None
                          and s["realised_usd"] > 0 and copyable_play(s)[0]),
                         key=lambda s: (-s["realised_usd"], s["wallet"]))
    # Unknown return is never ranked, and a return over less than the floor
    # of priced cost is not a top trader's return -- it is dust.
    by_return = sorted((s for s in sized
                        if s.get("return_pct") is not None
                        and s["return_pct"] > 0
                        and (s.get("return_cost_usd") or 0) >= floor
                        and copyable_play(s)[0]),
                       key=lambda s: (-s["return_pct"], s["wallet"]))
    took = interleave(n, (("total", by_total), ("realised", by_realised),
                          ("return", by_return)))
    top = [s for s in by_total if s["wallet"] in took]
    for i, s in enumerate(top, 1):
        s["rank"] = i
        s["kept_for"] = took[s["wallet"]]
        s.update(entry_exit(s, facts))
        s["strong"], s["strong_why"] = strong_of(s)
    return {"rows": top,
            "strong": sum(1 for s in top if s.get("strong")),
            "low_usd": facts["low"], "high_usd": facts["high"],
            "mark": facts.get("mark"),
            "rank_basis": RANK_BASIS,
            # How the pool was made: N unique wallets in turn, and how many
            # each ranking took (they add up to the pool).
            "pool_rule": POOL_RULE,
            "by_total": sum(1 for s in top if s["kept_for"] == "total"),
            "realised_extra": sum(1 for s in top
                                  if s["kept_for"] == "realised"),
            "return_extra": sum(1 for s in top if s["kept_for"] == "return"),
            # The pool's size (30, or 100) and the cost floor the return
            # ranking applied.
            "candidate_cap": n, "return_min_cost_usd": floor,
            "traders": len(by),
            "measured": len(measured),
            # With a P&L but a priced position under the size floor:
            # counted, never ranked (`rank_min_size_usd`).
            "dust": dust, "rank_min_size_usd": size_floor,
            # Of the ranked pool: how many had a realised figure, and how
            # many an open bag marked at the walk's price.
            "realised_count": sum(1 for s in measured
                                  if s["realised_usd"] is not None),
            "marked": sum(1 for s in measured
                          if s["unrealised_usd"] is not None),
            "unmeasured": len(stats) - len(measured),
            "excluded": [{"wallet": w, "why": why}
                         for w, why in sorted(infra.items())][:20],
            "excluded_count": len(infra)}


# --------------------------------------------------------------- the run --

def _run_row(run_id: int) -> dict | None:
    r = engine.one("SELECT * FROM discovery_runs WHERE id=?", (run_id,))
    if not r or (r.get("source") or "") != RUN_SOURCE:
        return None
    return r


def _stored_pool(stages) -> dict | None:
    st = stages if isinstance(stages, dict) else (engine.decode(stages) or {})
    tt = st.get("top_traders") if isinstance(st, dict) else None
    if not isinstance(tt, dict):
        return None
    pool = tt.get("pool")
    if isinstance(pool, dict):
        return pool
    if tt.get("candidate_cap"):
        return {"size": tt.get("candidate_cap")}
    return None


#: Finished walks of one token a reuse check looks through (newest first).
_REUSE_LOOKBACK = 5


@safe(None)
def recent_run(chain: str, token: str, *, max_age: int = REUSE_SECONDS,
               min_pool: int | None = None, complete_only: bool = False,
               full_only: bool = False):
    """The newest finished run of this token younger than `max_age` whose
    pool was at least `min_pool` -- {"id", "pool"} or None.

    A TOP 30 WALK NEVER ANSWERS A TOP 100 ASK (owner, 2026-10-11): reused
    inside the half hour, a 30 walk would have handed a large cap's ask 30
    candidates and called it done. A walk stored before the pool rule was
    a 30 walk. A 100 walk answers a 30 ask (it holds those 30).

    `complete_only`: a walk a refusal cut short (`coverage.stopped`) is no
    answer either -- a Rescan's ask (and Retry of a PARTIAL contract) must
    walk again, or it is handed back the same gap it is retrying.

    `full_only`: only a walk that read the token's WHOLE history
    (`coverage.complete`) answers -- a "Read the full history" ask is never
    handed back the partial walk it was pressed on.

    A FULL READ A REFUSAL CUT SHORT ANSWERS NOBODY (the Cali review, D1):
    its press failed and is offered again, and it may hold LESS than the
    walk it was pressed on (a 429 on its 2nd signature call left 10
    transactions where the partial walk had 20) -- handed to the next
    /scan in the half hour, it was a worse answer than before the press."""
    rows = engine.query(
        "SELECT id, stages FROM discovery_runs WHERE source=? AND chain=? "
        "AND token=? AND status='done' AND started_at>=? ORDER BY id DESC "
        "LIMIT ?",
        (RUN_SOURCE, chain, norm_address(chain, token), _now() - max_age,
         _REUSE_LOOKBACK)) or []
    need = int(min_pool or 0)
    for r in rows:
        st = engine.decode(r.get("stages")) or {}
        stored = _stored_pool(st)
        size = pool_size(stored)
        if complete_only and _cut_short(st):
            continue
        tt = st.get("top_traders") if isinstance(st, dict) else None
        if isinstance(tt, dict) and tt.get("depth") == FULL and _cut_short(st):
            continue
        cov = tt.get("coverage") if isinstance(tt, dict) else None
        if full_only and not (isinstance(cov, dict) and cov.get("complete")):
            continue
        if size >= need:
            # What it read (`scope_of`): the /scan card says a partial
            # recent walk as what it is, never as "top 30" (the Cali report).
            return {"id": r["id"], "pool": size,
                    "basis": (stored or {}).get("basis"),
                    "scope": scope_of(cov)}
    return None


def _cut_short(stages) -> bool:
    """Did a refusal stop this walk part-way (`coverage.stopped`, which only
    a refusal sets -- `walk_solana`)?"""
    st = stages if isinstance(stages, dict) else (engine.decode(stages) or {})
    tt = st.get("top_traders") if isinstance(st, dict) else None
    cov = tt.get("coverage") if isinstance(tt, dict) else None
    return bool(isinstance(cov, dict) and cov.get("stopped"))


def reusable_for_any_ask(prior: dict | None) -> bool:
    """Whether a recent walk answers an ask whose pool nobody has read yet
    (a typed /toptraders, before its market read): a large-pool walk holds
    any smaller pool, and a 30 walk made on a VERIFIED sub-$50M cap inside
    the reuse window is that token's answer. A 30 walk that fell back (cap
    unread, FDV only, stale) or predates the rule is not: the ask reads the
    market itself and `start` decides."""
    if not prior:
        return False
    return (int(prior.get("pool") or 0) >= large_pool()
            or prior.get("basis") == "verified_mcap")


@safe(None)
def open_run(chain: str, token: str, *, source: str = "DASHBOARD",
             identity: dict | None = None,
             requested_by=None, context: dict | None = None) -> int | None:
    """A discovery_runs row, opened before any work so a crash is a FAILED
    run rather than nothing. Through `wallet_discovery.start_run` (one
    INSERT for every kind of run), then stamped TOPTRADERS -- start_run
    only knows TELEGRAM/DASHBOARD, and who asked is still in the identity
    columns. `context` (the asking discovery run, for a walk a /scan or a
    Discovery run requested) rides in the token context beside it."""
    from services import wallet_discovery as _wd
    run_id = _wd.start_run(chain, token, requested_by=requested_by,
                           source=source, identity=identity,
                           token_context={**(context or {}),
                                          "kind": "top_traders",
                                          "asked_from": source})
    if run_id:
        engine.execute("UPDATE discovery_runs SET source=? WHERE id=?",
                       (RUN_SOURCE, run_id), write=True)
    return run_id


def _origin(ctx: dict | None) -> dict:
    """Where a walk came from, from its token context: `found_via` (the
    page's word: /scan, Discovery, /toptraders, Top Traders page) and the
    discovery run that asked, when one did."""
    ctx = ctx or {}
    asked = str(ctx.get("asked_from") or "").upper() or None
    try:
        from services.top_traders_queue import origin_label
        via = origin_label(asked)
    except Exception:                                        # noqa: BLE001
        via = None
    return {"origin": asked, "found_via": via,
            "discovery_run_id": ctx.get("discovery_run_id")}


def _context_of(run_id: int) -> dict:
    try:
        return engine.decode((engine.one(
            "SELECT token_context FROM discovery_runs WHERE id=?",
            (int(run_id),)) or {}).get("token_context")) or {}
    except Exception:                                        # noqa: BLE001
        return {}


def _play_of(r: dict, coverage: dict | None,
             origin: dict | None = None) -> dict:
    """One ranked row as a `wallet_plays` row: the play's facts, with what
    the columns cannot hold kept as evidence."""
    cov = coverage or {}
    org = origin or {}
    return {
        "wallet": r["wallet"], "rank": r.get("rank"),
        "entry_rank": r.get("entry_rank"), "entry_ts": r.get("first_ts"),
        "exit_ts": r.get("last_exit_ts"),
        "avg_entry_usd": r.get("avg_entry_usd"),
        "avg_exit_usd": r.get("avg_exit_usd"),
        "entry_vs_low": r.get("entry_vs_low"),
        "exit_capture": r.get("exit_capture"),
        "invested_usd": r.get("invested_usd"),
        "realised_usd": r.get("realised_usd"),
        "unrealised_usd": r.get("unrealised_usd"),
        "total_usd": r.get("total_usd"),
        "pnl_basis": r.get("pnl_basis"),
        "return_pct": r.get("return_pct"),
        "hold_seconds": r.get("hold_seconds"),
        "still_holding": r.get("still_holding"),
        "consistency": r.get("consistency"), "trades": r.get("trades"),
        "confidence": r.get("confidence"), "strong": bool(r.get("strong")),
        "evidence": {k: v for k, v in {
            "buys": r.get("buys"), "sells": r.get("sells"),
            "proceeds_usd": r.get("proceeds_usd"),
            "priced_share": r.get("priced_share"),
            "graded_sales": r.get("graded_sales"),
            "profitable_sales": r.get("profitable_sales"),
            "best_trade_usd": r.get("best_trade_usd"),
            "worst_trade_usd": r.get("worst_trade_usd"),
            "unbacked_sells": r.get("unbacked_sells") or None,
            "transfers_out": r.get("transfers_out") or None,
            "strong_why": r.get("strong_why"),
            "kept_for": r.get("kept_for"),
            "realised_why": r.get("realised_why"),
            "mark_usd": r.get("mark_usd"),
            "mark_ts": r.get("mark_ts"),
            "unrealised_why": r.get("unrealised_why"),
            "walk_complete": cov.get("complete") if cov else None,
            # How much of the token's history the ranking is over (the Cali
            # report): the Top traders tab says "#3 of 30" of a partial read
            # in these words (`scope_of`), never as the token's top 30.
            "walk_scope": ({k: cov.get(k) for k in _SCOPE_KEYS}
                           if cov and not cov.get("complete") else None),
            # Which door the walk came through (/scan, Discovery, ...), so
            # the plays list can say it.
            "found_via": org.get("found_via"),
            "discovery_run_id": org.get("discovery_run_id"),
        }.items() if v is not None},
    }


def pool_rule_of(tt: dict | None) -> str | None:
    """How a stored walk's pool was filled: "interleaved" (exactly N
    unique wallets, `interleave`), "union" (a walk stored before: top N by
    total + top N by realised [+ top N by return %], up to N + 60), or None
    (ranked by a single cut, before either)."""
    tt = tt if isinstance(tt, dict) else {}
    if tt.get("pool_rule"):
        return str(tt["pool_rule"])
    return "union" if tt.get("by_total") is not None else None


def pool_sentence(tt: dict | None, cap: int, count: int | None = None) -> str:
    """The pool's rule in one sentence, for THIS walk -- an interleaved
    walk says how many unique wallets it HOLDS (`count`, its ranked rows),
    up to its cap; an older union walk keeps the words that were true of it
    (its own stored cuts), never the new rule.

    THE COUNT, NOT THE CAP (the review): a token with fewer traders with a
    P&L than the pool printed "the top 30 unique wallets" over three rows."""
    tt = tt if isinstance(tt, dict) else {}
    floor = tt.get("return_min_cost_usd")
    rule = pool_rule_of(tt)
    if rule == POOL_RULE:
        n = int(cap) if count is None else min(int(cap), int(count))
        # A PARTIAL walk's pool is the most profitable in what it read,
        # never "the top N" of the token (the Cali report, `scope_of`).
        partial = (scope_of(tt.get("coverage")) or {}).get("complete") is False
        read = " most profitable in what was read" if partial else ""
        top = (f"the {n} unique wallets{read}" if partial
               else f"the top {n} unique wallets")
        size = (top if n >= int(cap) else
                f"{n} unique wallet{'' if n == 1 else 's'}{read} (of up to "
                f"{int(cap)}: no more had a P&L"
                + (" on a real size" if tt.get("dust") else "") + ")")
        return (f"The pool is {size}, taken in "
                f"turn from the best by total, by realised and by return % "
                f"over at least ${float(floor if floor is not None else pct_min_cost_usd()):,.0f}"
                f" of priced cost. ")
    if rule == "union":
        rcap = tt.get("realised_cap") or min(int(cap), CANDIDATES)
        return (f"The top {rcap} by realised are kept beside the top "
                f"{int(cap)} by total (walked before the pool was exactly "
                f"{int(cap)}). "
                + (f"So are the top {tt.get('return_cap')} by return % "
                   f"over at least ${float(floor or 0):,.0f} of priced cost. "
                   if tt.get("return_cap") is not None else ""))
    return ""


def _because(r: dict, cap: int | None = None) -> str:
    """Why a trader was kept, in the words of what its rank was made of --
    an unrealised-only row is never called a realised result. `cap` is the
    walk's own pool (30, or 100 above a verified $50M cap)."""
    basis = r.get("pnl_basis")
    # One pool of `cap` unique wallets, filled in turn (`interleave`): the
    # words name the ranking that took this one, never "kept beside" a
    # second pool that no longer exists.
    pool = f"one of the top {int(cap or CANDIDATES)}"
    if r.get("kept_for") == "realised":
        return f"top realised P&L on this token ({pool})"
    if r.get("kept_for") == "return":
        return ("top return % on this token, over at least "
                f"${pct_min_cost_usd():,.0f} of priced cost ({pool})")
    if basis == "unrealised":
        return "top P&L on this token (open bag, unrealised)"
    if basis == "realised+unrealised":
        return "top P&L on this token (realised + open bag)"
    return "top realised P&L on this token"


def adopt(run_id: int, chain: str, token: str, rows: list,
          symbol: str | None = None, coverage: dict | None = None,
          origin: dict | None = None, cap: int | None = None) -> dict:
    """Every candidate through the Discovery pipeline: a sighting with its
    performance on this token, a PLAY row (`data/plays.record`, role
    trader -- the Top Traders from Plays page and the repeat-trader view
    read it), and a history read at the discovery priority, in the
    backfill's SCAN line (`scan=True`, the 2026-10-09 brief): a walk only
    happens because a person or a scan asked for one, so its traders are
    read ahead of the backlog and past the background cap. The line's own
    ceiling is `wallet_backfill.request`'s -- a refusal comes back as
    NOT_QUEUED and is recorded on the row, never reported as queued.

    `origin` (`_origin`) is the door the walk came through: a walk a /scan
    or a Discovery run asked for carries that run's id on every sighting,
    so the provenance stays in `wallet_observations`, the one store.

    A WINNER walk's traders (origin `top_traders_queue.WINNER`) are the one
    exception to "a person asked": they join the line BEHIND every person's
    scan and never push one out (`wallet_backfill.request(winner=True)`;
    the adversarial review of "more wallets")."""
    org = origin or {}
    try:
        from services.top_traders_queue import WINNER as _WINNER
        from services.top_traders_queue import RESCAN as _RESCAN
    except Exception:                                        # noqa: BLE001
        _WINNER = _RESCAN = None
    # A Rescan-all walk's traders are bulk work too (master prompt
    # 2026-10-14, 3.4): behind every person's scan, never pushing one out
    # of the line -- forty-one walks of 30 would otherwise fill it.
    winner = bool(_WINNER) and org.get("origin") in (_WINNER, _RESCAN)
    try:
        from services import wallet_backfill as _bf
        from services.wallet_discovery import DISCOVERY_BACKFILL_PRIORITY
    except Exception:                                        # noqa: BLE001
        _bf, DISCOVERY_BACKFILL_PRIORITY = None, 3
    try:
        from data import plays as _plays
        _plays.record(chain, token, _plays.TOP_TRADERS,
                      [_play_of(r, coverage, org) for r in rows],
                      role=_plays.TRADER, symbol=symbol, run_id=run_id)
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders] plays", type(e).__name__, str(e)[:120])
    try:
        # A WALLET THIS WALK DID NOT RANK keeps no old mark as current (the
        # review): its open bag was valued at an EARLIER walk's price, the
        # token may have rugged since, and From Plays sorted that dead paper
        # gain to the top. Only a finished walk gets here.
        from data import plays as _plays
        _plays.retire_marks(chain, token, _plays.TOP_TRADERS,
                            [r["wallet"] for r in rows], role=_plays.TRADER,
                            run_id=run_id)
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders] retire", type(e).__name__, str(e)[:120])
    observed = queued = 0
    for r in rows:
        w = r["wallet"]
        evidence = {
            "run_id": run_id, "scan_source": RUN_SOURCE, "role": "trader",
            "category": "top_trader", "rank": r.get("rank"),
            "selected_because": [_because(r, cap)],
            "realised_usd": r.get("realised_usd"),
            "unrealised_usd": r.get("unrealised_usd"),
            "total_usd": r.get("total_usd"),
            "pnl_basis": r.get("pnl_basis"),
            "return_pct": r.get("return_pct"),
            "invested_usd": r.get("invested_usd"),
            "trades": r.get("trades"), "buys": r.get("buys"),
            "sells": r.get("sells"), "hold_seconds": r.get("hold_seconds"),
            "still_holding": r.get("still_holding"),
            "priced_share": r.get("priced_share"),
            "entry_rank": r.get("entry_rank"),
            "entry_vs_low": r.get("entry_vs_low"),
            "exit_capture": r.get("exit_capture"),
            "consistency": r.get("consistency"),
            "strong": r.get("strong"),
            "found_via": org.get("found_via"),
            "discovery_run_id": org.get("discovery_run_id"),
        }
        oid = registry.observe(
            chain, w, source=OBSERVE_SOURCE, token=token, symbol=symbol,
            event_type="top_trader", confidence=r.get("confidence"),
            position_state=r.get("status"),
            evidence={k: v for k, v in evidence.items() if v is not None},
            data_quality=r.get("confidence"))
        if oid is not None:
            observed += 1
        state = None
        if _bf is not None:
            try:
                got = _bf.request(chain, w,
                                  priority=DISCOVERY_BACKFILL_PRIORITY,
                                  reason=f"top traders run #{run_id}",
                                  requested_by="discovery", scan=True,
                                  winner=winner)
                state = got.get("state")
                if state in (_bf.QUEUED, _bf.RUNNING):
                    queued += 1
            except Exception:                                # noqa: BLE001
                state = None
        r["backfill_state"] = state
    return {"observed": observed, "queued": queued}


async def execute(run_id: int, chain: str, token: str, *,
                  pause_s: float = 0.0, sig_budget: int | None = None,
                  keep_walk: bool = False,
                  earliest_first: bool = False) -> dict:
    """Walk, price, rank, adopt, store. Never raises: a failure is a FAILED
    run with its reason, which is what Scan History and the page show.
    `pause_s` paces a background walk's provider calls (`walk_solana`).

    `sig_budget` overrides the signature calls (the winner excavation walks
    up to 30 to reach the LAUNCH), and `keep_walk` hands the raw walk back
    under "walk" -- so the excavation takes the launch's first buyers from
    the SAME walk this ranked, one walk per winner instead of two (owner,
    2026-10-14: "I need more wallets"). `earliest_first` parses the launch
    slice first (`walk_solana`)."""
    from services import wallet_discovery as _wd
    began = time.time()
    key = (chain, token)
    _ACTIVE.add(key)
    walk = None
    kept = (lambda w: {"walk": w} if keep_walk else {})
    # Read once: the asking run (a /scan's or a Discovery run's) and the
    # door, kept on the run's context and carried onto every sighting.
    ctx = _context_of(run_id)
    # The pool this walk was asked at (`pool_for`, decided by whoever asked
    # and carried in the context); a walk asked without one is the 30 pool,
    # said as "no market cap was read", never as a cap verdict.
    pool = ctx.get("pool") if isinstance(ctx.get("pool"), dict) else None
    pool = dict(pool) if pool else default_pool()
    size = pool_size(pool)
    # STANDARD, or FULL for a "Read the full history" ask (`ask_full_history`
    # -> the queue -> `start(depth=FULL)`, carried in the context).
    depth = FULL if ctx.get("depth") == FULL else STANDARD
    budget = walk_budget(size, depth)
    try:
        # A caller's own signature budget (the winner excavation's 30, to
        # reach the launch) is the whole budget: no launch search on top.
        walk = await walk_solana(
            token, newest=budget["newest_pages"],
            earliest=budget["earliest_pages"],
            sig_budget=(budget["signature_calls"] if sig_budget is None
                        else sig_budget),
            launch_sig_calls=(budget["launch_signature_calls"]
                              if sig_budget is None else 0),
            pause_s=pause_s, earliest_first=earliest_first)
        cov = walk["coverage"]
        if walk["state"] != OK:
            out = {"state": walk["state"], "why": walk.get("why"),
                   "coverage": cov, "rows": [], "pool": pool,
                   "candidate_cap": size, "depth": depth}
            _wd.finish_run(run_id, counts={}, stages={"top_traders": out},
                           provider_calls=cov.get("provider_calls") or 0,
                           duration_ms=int((time.time() - began) * 1000),
                           status=_wd.FAILED,
                           error=str(walk.get("why") or walk["state"])[:300])
            return {"run_id": run_id, **out, **kept(walk)}
        # The walk made the legs page by page (it holds no transactions);
        # a walk handed back raw transactions is turned into legs here.
        legs = (walk["legs"] if walk.get("legs") is not None
                else legs_of(walk.get("txs"), token))
        trades = await price_legs(legs)
        ranked = rank(trades, token, coverage=cov, limit=size)
        # Trades are buys and sells: a transfer row is neither a trade nor
        # an "unpriced trade" (it is never priced at all).
        swaps = [t for t in trades if t["side"] in TRADE_SIDES]
        cov.update({"trades": len(swaps),
                    "unpriced_trades": sum(1 for t in swaps
                                           if t["usd"] is None),
                    "transfers_out": len(trades) - len(swaps),
                    "traders": ranked["traders"],
                    "low_usd": ranked.get("low_usd"),
                    "high_usd": ranked.get("high_usd"),
                    "mark": ranked.get("mark")})
        symbol = _symbol(chain, token)
        pipe = adopt(run_id, chain, token, ranked["rows"], symbol=symbol,
                     coverage=cov, origin=_origin(ctx), cap=size)
        out = {"state": OK, "why": None, "coverage": cov, "depth": depth,
               "rows": ranked["rows"], "measured": ranked["measured"],
               "strong": ranked.get("strong"),
               "rank_basis": ranked.get("rank_basis"),
               "pool_rule": ranked.get("pool_rule"),
               "by_total": ranked.get("by_total"),
               "realised_extra": ranked.get("realised_extra"),
               "return_extra": ranked.get("return_extra"),
               # The pool this walk was made at and why, and its size
               # (`rank`): every surface prints these, never the constant.
               "pool": pool,
               "candidate_cap": ranked.get("candidate_cap"),
               "return_min_cost_usd": ranked.get("return_min_cost_usd"),
               "realised_count": ranked.get("realised_count"),
               "marked": ranked.get("marked"),
               "dust": ranked.get("dust"),
               "rank_min_size_usd": ranked.get("rank_min_size_usd"),
               "unmeasured": ranked["unmeasured"],
               "excluded": ranked["excluded"],
               "excluded_count": ranked["excluded_count"],
               "observed": pipe["observed"], "queued": pipe["queued"]}
        _wd.finish_run(
            run_id,
            counts={"analysed": ranked["traders"],
                    "qualified": len(ranked["rows"]),
                    "excluded": ranked["excluded_count"],
                    "usable": ranked["measured"],
                    "enriched": pipe["queued"]},
            stages={"top_traders": out},
            provider_calls=cov.get("provider_calls") or 0,
            duration_ms=int((time.time() - began) * 1000))
        if symbol:
            # MERGED, not replaced: `set_token` writes the whole context,
            # and a bare {"kind"} here erased who asked and from where.
            _wd.set_token(run_id, symbol=symbol,
                          token_context={**ctx, "kind": "top_traders"})
        return {"run_id": run_id, **out, **kept(walk)}
    except Exception as e:                                   # noqa: BLE001
        why = f"{type(e).__name__}: {str(e)[:200]}"
        print("[toptraders]", why)
        _wd.finish_run(run_id, counts={},
                       stages={"top_traders": {"state": FAILED, "why": why,
                                               "rows": [], "pool": pool,
                                               "candidate_cap": size}},
                       duration_ms=int((time.time() - began) * 1000),
                       status=_wd.FAILED, error=why)
        return {"run_id": run_id, "state": FAILED, "why": why, "rows": [],
                **(kept(walk) if walk is not None else {})}
    finally:
        _ACTIVE.discard(key)
        # The slot is free: close the requests this walk answered and let
        # the next queued one (a /scan's or a Discovery run's) start.
        try:
            from services import top_traders_queue as _ttq
            _ttq.after_walk(run_id)
        except Exception as e:                               # noqa: BLE001
            print("[toptraders] queue", type(e).__name__, str(e)[:100])


def _symbol(chain: str, token: str) -> str | None:
    try:
        from services import query_service as _qs
        return ((_qs.token_labels([(chain, token)]) or {})
                .get((chain, token)) or {}).get("symbol")
    except Exception:                                        # noqa: BLE001
        return None


def busy() -> bool:
    return bool(_ACTIVE)


def release(chain: str, token: str) -> None:
    """Give back a claim `start` made for a run that never got going."""
    _ACTIVE.discard((chain, norm_address(chain, token)))


def start(chain: str | None, token: str, *, source: str = "DASHBOARD",
          identity: dict | None = None, requested_by=None,
          fresh: bool = False, context: dict | None = None,
          pool: dict | None = None, complete_only: bool = False,
          depth: str | None = None) -> dict:
    """Open (or reuse) a run. Returns {"state", "run_id", "reused", "why",
    "pool"}. `complete_only` reuses no walk a refusal cut short
    (`recent_run`): a Rescan's asks pass it. `depth` FULL (a "Read the
    full history" ask) reuses only a walk that read the whole history, and
    a new walk carries it in its context, where `execute` reads it.

    The caller decides how to run it: the dashboard spawns `execute` and
    returns at once; Telegram awaits it behind a progress message.
    `context` goes onto a NEW run's token context (the asking discovery
    run); a reused run keeps its own. `pool` (`pool_for`) is the size this
    ask needs: a finished walk is reused only when it was walked at least
    that wide (a 30 walk never answers a 100 ask), and a new walk carries
    it in its context, where `execute` reads it.
    """
    pool = dict(pool) if isinstance(pool, dict) else None
    token = (token or "").strip()
    chain = chain_of(token, chain)
    ok, why = supported(chain)
    if not ok:
        return {"state": UNSUPPORTED, "chain": chain, "why": why}
    if not token:
        return {"state": FAILED, "why": "a token contract address is required"}
    if token.lower().startswith("0x"):
        # "solana" typed beside an EVM address: walking Helius for it would
        # spend calls to learn nothing.
        return {"state": FAILED, "chain": chain,
                "why": "that is an EVM address, not a Solana mint"}
    token = norm_address(chain, token)
    full = depth == FULL
    if not fresh:
        prior = recent_run(chain, token, min_pool=pool_size(pool),
                           complete_only=complete_only, full_only=full)
        if prior:
            return {"state": OK, "run_id": prior["id"], "reused": True,
                    "chain": chain, "token": token, "pool": pool,
                    "walked_pool": prior.get("pool")}
    if busy():
        return {"state": BUSY, "chain": chain, "token": token, "pool": pool,
                "why": "another top-traders walk is running; one at a time "
                       "keeps the Helius key the alerts use clear"}
    ctx = dict(context or {})
    if pool:
        ctx["pool"] = pool
    if full:
        ctx["depth"] = FULL
    run_id = open_run(chain, token, source=source, identity=identity,
                      requested_by=requested_by, context=ctx)
    if not run_id:
        return {"state": FAILED, "why": "the store would not open a run"}
    _ACTIVE.add((chain, token))       # claimed now, released by execute
    return {"state": OK, "run_id": run_id, "reused": False, "chain": chain,
            "token": token, "pool": pool}


def _needs_pool_read(chain: str, token: str, fresh: bool) -> bool:
    """Whether a typed ask must read the market for its pool: not when a
    recent walk already answers any ask (`reusable_for_any_ask`) -- a second
    person asking in the half hour still costs nothing -- and never for a
    chain or address the walk cannot read."""
    tok = (token or "").strip()
    if not tok or tok.lower().startswith("0x") or not supported(chain)[0]:
        return False
    if fresh:
        return True
    return not reusable_for_any_ask(
        recent_run(chain, norm_address(chain, tok)))


async def begin(chain: str | None, token: str, *, source: str,
                identity: dict | None = None, requested_by=None,
                fresh: bool = False, context: dict | None = None,
                pool: dict | None = None) -> dict:
    """THE background starter for a walk somebody typed (the Top Traders
    page, a Discovery traders-only run): read the pool (`read_pool`, one
    market read, unless the caller already decided it), `start`, and spawn
    the walk. Returns `start`'s answer with the pool. The caller answers at
    once; the walk runs on the loop."""
    token = (token or "").strip()
    ch = chain_of(token, chain)
    ok, why = supported(ch)
    if not ok:
        return {"state": UNSUPPORTED, "chain": ch, "why": why}
    if pool is None and _needs_pool_read(ch, token, fresh):
        pool = await read_pool(ch, token)
    st = start(ch, token, source=source, identity=identity,
               requested_by=requested_by, fresh=fresh, context=context,
               pool=pool)
    if st.get("state") == OK and not st.get("reused"):
        try:
            spawn(st["run_id"], st["chain"], st["token"])
        except Exception:
            release(st["chain"], st["token"])
            raise
    return {**st, "pool": st.get("pool") or pool}


def spawn(run_id: int, chain: str, token: str, *, pause_s: float = 0.0):
    """Run `execute` in the background (the dashboard's POST, and a walk a
    /scan or Discovery run asked for -- paced by `pause_s`)."""
    coro = execute(run_id, chain, token, pause_s=pause_s)
    if SPAWN is not None:
        return SPAWN(coro)
    task = asyncio.ensure_future(coro)
    # Held until done: the loop keeps only a weak reference to a task, and
    # a walk collected half way is a run left "running" forever.
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


_TASKS: set = set()


# ------------------------------------------------------- the full history --
#
# THE 2026-10-15 CALI REPORT, item 4: a partial walk ranks what it read; the
# owner can ask for the rest. "Read the full history" queues ONE deeper walk
# of the token (`walk_budget(depth=FULL)`) through the same queue every
# scan's walk uses -- one at a time, paced, refused while the Helius
# allowance is used up -- at the SAME pool as the walk it was pressed on,
# with its cost said BEFORE the press, from the transactions the walk saw.
# When it lands, the scans that walk answered move to it
# (`top_traders_queue._relink_deepened`) and the ranking says "complete".

#: Helius credits per call, as `providers/solana_history` and providers.md
#: state them: a signatures call is one credit, an enhanced parse of 100
#: transactions is 100.
CREDITS_PER_SIG_CALL = 1
CREDITS_PER_PARSE_CALL = 100


def full_history_estimate(cov: dict | None) -> dict | None:
    """What reading the token's WHOLE history would cost, from what the
    partial walk saw -- said before the press. None with no coverage or a
    complete walk (nothing left to read).

    {sig_calls, parse_calls, calls, credits, max_calls, max_credits,
    at_least, will_complete ("yes" | "if_no_more" | "no"), reads, of,
    sentence}. While the walk did not reach the first transaction its
    count is a FLOOR, so the cost is "at least" (with the ceiling a full
    read stops at), never a total."""
    if not isinstance(cov, dict) or not cov or cov.get("complete"):
        return None
    seen = int(cov.get("signatures_seen") or 0)
    live = max(0, seen - int(cov.get("failed_signatures") or 0))
    floor = not cov.get("reached_start")
    sig_cap, parse_cap = deep_sig_calls(), deep_parse_pages()
    # What it took to reach the start, when it did; one more than it spent
    # when it did not (a floor: there is more).
    sig_need = int(cov.get("signature_calls") or -(-seen // SIG_BLOCK) or 1)
    if floor:
        sig_need += 1
    parse_need = -(-live // PARSE_CHUNK)
    sig, parse = min(sig_need, sig_cap), min(parse_need, parse_cap)
    calls = sig + parse
    credits = sig * CREDITS_PER_SIG_CALL + parse * CREDITS_PER_PARSE_CALL
    mx = sig_cap + parse_cap
    mxc = sig_cap * CREDITS_PER_SIG_CALL + parse_cap * CREDITS_PER_PARSE_CALL
    cap = min(parse_cap * PARSE_CHUNK, sig_cap * SIG_BLOCK)
    if sig_need > sig_cap or parse_need > parse_cap:
        will = "no"
    else:
        will = "if_no_more" if floor else "yes"
    of = f"at least {seen:,}" if floor else f"{seen:,}"
    if will == "yes":
        sentence = (f"About {calls:,} Helius calls (~{credits:,} credits) to "
                    f"read all {live:,} of its transactions, from the launch.")
    elif will == "if_no_more":
        sentence = (f"At least {calls:,} Helius calls (~{credits:,} credits), "
                    f"at most {mx:,} (~{mxc:,}): it has {of} transactions and "
                    f"a full read covers up to {cap:,}, so it is complete only "
                    f"if it has no more.")
    else:
        sentence = (f"About {calls:,} Helius calls (~{credits:,} credits) to "
                    f"read {min(live, cap):,} of its {of} transactions: "
                    f"deeper, but a full read stops at {cap:,}, so it stays "
                    f"partial.")
    return {"sig_calls": sig, "parse_calls": parse, "calls": calls,
            "credits": credits, "max_calls": mx, "max_credits": mxc,
            "at_least": floor, "will_complete": will,
            "reads": min(live, cap), "of": seen, "cap": cap,
            "sentence": sentence}


def _request_view(row: dict | None) -> dict | None:
    """A FULL_HISTORY request row as the panels show it."""
    if not row:
        return None
    from services import top_traders_queue as Q
    out = {"state": row.get("state"), "requested_at": row.get("requested_at"),
           "started_at": row.get("started_at"),
           "finished_at": row.get("finished_at"),
           "walk_run_id": row.get("walk_run_id"), "error": row.get("error")}
    if row.get("state") == Q.QUEUED:
        out["position"] = Q.position(row)
    return out


#: What a "Read the full history" walk came to (`full_read_answer`): it
#: read everything; it read further but stopped at a full read's CEILING
#: (still partial, and pressing again would stop there too); a provider
#: refusal CUT it short (the press failed -- offered again); or it never
#: finished (failed, lost) -- offered again.
READ_IN_FULL, STILL_PARTIAL, CUT_SHORT, NOT_FINISHED = (
    "complete", "still_partial", "cut_short", "not_finished")


def _ceiling_words(cov: dict | None) -> str:
    """Why a full read that was NOT cut short still left history unread:
    which of its two ceilings it met, in the env var's name."""
    cov = cov if isinstance(cov, dict) else {}
    read = int(cov.get("transactions_read") or 0)
    seen = int(cov.get("signatures_seen") or 0)
    live = max(0, seen - int(cov.get("failed_signatures") or 0))
    if not cov.get("reached_start"):
        return (f"its signature walk stopped at {seen:,} transactions without "
                "reaching the launch, the most a full read looks through "
                "(TOPTRADERS_DEEP_SIG_CALLS)")
    return (f"it read {read:,} of {live:,} transactions, the most a full "
            "read parses (TOPTRADERS_DEEP_PARSE_PAGES)")


def _answer_from(walk_run_id: int, status: str | None, stages) -> dict:
    """`full_read_answer` from a walk's stored status and stages (pure)."""
    st = stages if isinstance(stages, dict) else (engine.decode(stages) or {})
    tt = st.get("top_traders") if isinstance(st, dict) else None
    cov = tt.get("coverage") if isinstance(tt, dict) else None
    wid = int(walk_run_id)
    if status != "done" or not isinstance(cov, dict):
        return {"walk_run_id": wid, "outcome": NOT_FINISHED, "read": None,
                "sentence": f"The full read (walk #{wid}) did not finish"}
    read = int(cov.get("transactions_read") or 0)
    if cov.get("stopped"):
        return {"walk_run_id": wid, "outcome": CUT_SHORT, "read": read,
                "sentence": (f"The full read (walk #{wid}) was cut short by "
                             f"a provider refusal after {read:,} "
                             "transactions")}
    if cov.get("complete"):
        return {"walk_run_id": wid, "outcome": READ_IN_FULL, "read": read,
                "sentence": f"Read in full on request: walk #{wid}"}
    ceiling = _ceiling_words(cov)
    return {"walk_run_id": wid, "outcome": STILL_PARTIAL, "read": read,
            "ceiling": ceiling,
            "sentence": (f"Read further on request, still partial: walk "
                         f"#{wid} — {ceiling}")}


def full_read_answer(walk_run_id: int | None) -> dict | None:
    """What the walk a "Read the full history" ask landed on came to:
    {walk_run_id, outcome, read, sentence} -- `READ_IN_FULL`,
    `STILL_PARTIAL`, `CUT_SHORT` or `NOT_FINISHED` (a walk the store no
    longer has is that too). Store reads only.

    A DONE REQUEST IS NOT A FULL READ (the Cali review, D1): a full read
    whose 2nd signature call met a 429 ended done with `coverage.stopped`
    after 10 transactions, and every surface said "read in full by walk
    #3" with the button dead everywhere."""
    if not walk_run_id:
        return None
    r = engine.one("SELECT status, stages FROM discovery_runs WHERE id=?",
                   (int(walk_run_id),)) or {}
    return _answer_from(int(walk_run_id), r.get("status"), r.get("stages"))


def full_history_offer(walk_id: int, cov: dict | None, *,
                       depth: str | None, status: str | None,
                       chain: str | None = "solana",
                       request: dict | None = None,
                       blocked: dict | None = None,
                       answer: dict | None = None) -> dict | None:
    """The "Read the full history" control of ONE walk: {walk_run_id,
    estimate, available, why_not, blocked, request, answer, retry}. None
    when there is nothing to offer -- a walk not finished, not Solana, or
    complete.

    Not available (with the reason ON the control, services.md: a control
    that cannot fire must say why): a full read already queued or running,
    one that landed and read everything (its walk named), one that read
    further but met a full read's ceiling (still partial, and so would a
    second), a walk that IS a full read and met its ceiling, and a used-up
    Helius allowance (`helius_block`, the state only).

    `answer` (`full_read_answer`) is what a DONE ask's walk came to. A full
    read a refusal CUT SHORT, or one that never finished, is neither read
    in full nor final (the Cali review, D1): the press is offered again
    with `retry` saying why -- on the scan, the partial walk and the full
    read's own page alike."""
    from services import top_traders_queue as Q
    if (chain or "solana") != "solana" or status != "done" \
            or not isinstance(cov, dict) or not cov or cov.get("complete"):
        return None
    est = full_history_estimate(cov)
    out = {"walk_run_id": int(walk_id), "estimate": est, "available": True,
           "why_not": None, "blocked": False,
           "request": _request_view(request), "answer": None, "retry": None}
    st = (request or {}).get("state")
    if st == Q.QUEUED:
        pos = (out["request"] or {}).get("position")
        out.update(available=False,
                   why_not="a full read of it is queued"
                           + (f" (#{pos} in line)" if pos else ""))
    elif st == Q.RUNNING:
        out.update(available=False, why_not="a full read of it is running")
    elif st == Q.DONE and request.get("walk_run_id") and not (
            depth == FULL and int(request["walk_run_id"]) == int(walk_id)):
        # (A full read's own page, when it IS the ask's answer, is worded
        # by the depth branch below: "read further by walk #<itself>" is
        # no sentence.)
        ans = answer or {"walk_run_id": int(request["walk_run_id"]),
                         "outcome": NOT_FINISHED, "read": None,
                         "sentence": ("The full read (walk "
                                      f"#{int(request['walk_run_id'])}) "
                                      "could not be read back")}
        out["answer"] = ans
        wid = ans.get("walk_run_id")
        if ans.get("outcome") == READ_IN_FULL:
            out.update(available=False, why_not=f"read in full by walk #{wid}")
        elif ans.get("outcome") == STILL_PARTIAL:
            out.update(available=False,
                       why_not=(f"read further by walk #{wid}, still partial: "
                                + str(ans.get("ceiling")
                                      or "it met a full read's ceiling")))
        else:
            out["retry"] = f"{ans.get('sentence')}: press to read it again."
    if out["available"] and depth == FULL and not out["retry"]:
        # This walk IS a full read. Cut short by a refusal it is offered
        # again (the ask is its partial walk's -- `ask_full_history`);
        # stopped at its ceiling it is final, and says WHICH ceiling (it
        # said "it stops at 2,000 transactions" over a walk a 429 had
        # stopped at 10).
        if cov.get("stopped"):
            out["retry"] = (
                "This full read was cut short by a provider refusal after "
                f"{int(cov.get('transactions_read') or 0):,} transactions: "
                "press to read it again.")
        else:
            out.update(available=False,
                       why_not=("this walk is a full read already: "
                                + _ceiling_words(cov)))
    if out["available"] and blocked:
        out.update(available=False, blocked=True,
                   why_not=("refused while the Helius allowance is used up: "
                            + str(blocked.get("why") or "quota exhausted")))
    return out


def _helius_walk_block() -> dict | None:
    try:
        from services import scan_outcome as _so
        return _so.helius_block("walk")
    except Exception:                                        # noqa: BLE001
        return None


def _ask_walk(walk_id: int, depth: str | None, deepens) -> int:
    """The walk whose ONE ask a walk's control reads and presses: its own,
    or -- for a full read -- the partial walk it read further (the ask is
    keyed on that walk, so a re-press shows on both pages)."""
    if depth == FULL and deepens:
        try:
            return int(deepens)
        except (TypeError, ValueError):
            pass
    return int(walk_id)


def full_history_of(walk_id: int, res: dict | None = None) -> dict | None:
    """`full_history_offer` for one stored walk (`result`'s fields), with
    its request row, what that ask's walk came to and the allowance read
    here. Store reads only."""
    from services import top_traders_queue as Q
    res = res if res is not None else (result(int(walk_id),
                                              with_quality=False) or {})
    row = Q.for_run(_ask_walk(walk_id, res.get("depth"), res.get("deepens")))
    if row and (row.get("origin") or "") != Q.FULL_HISTORY:
        row = None
    answer = (full_read_answer(row.get("walk_run_id"))
              if row and row.get("state") == Q.DONE else None)
    return full_history_offer(
        int(walk_id), res.get("coverage"), depth=res.get("depth"),
        status=res.get("status"), chain=res.get("chain"), request=row,
        blocked=_helius_walk_block(), answer=answer)


def full_history_offers(walks: dict) -> dict:
    """{walk id: offer} for many walks at once (the Top traders tab's
    page): `walks` is {walk id: coverage} -- a play's compact coverage is
    enough for the estimate -- and the status, depth, request rows and what
    each DONE ask's walk came to are read in three batched queries. Store
    reads only."""
    from services import top_traders_queue as Q
    ids = sorted({int(i) for i in walks if i is not None})
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    runs = {int(r["id"]): r for r in engine.query(
        f"SELECT id, status, chain, token_context FROM discovery_runs "
        f"WHERE id IN ({marks})", tuple(ids)) or []}
    ctxs = {i: (engine.decode(r.get("token_context")) or {})
            for i, r in runs.items()}
    asks = {i: _ask_walk(i, c.get("depth"), c.get("deepens"))
            for i, c in ctxs.items()}
    want = sorted(set(asks.values()))
    reqs = {}
    if want:
        am = ",".join("?" * len(want))
        reqs = {int(r["discovery_run_id"]): r for r in engine.query(
            f"SELECT * FROM top_traders_requests WHERE origin=? AND "
            f"discovery_run_id IN ({am})", (Q.FULL_HISTORY, *want)) or []}
    landed = sorted({int(r["walk_run_id"]) for r in reqs.values()
                     if r.get("state") == Q.DONE and r.get("walk_run_id")})
    answers = {}
    if landed:
        lm = ",".join("?" * len(landed))
        answers = {int(r["id"]): _answer_from(r["id"], r.get("status"),
                                              r.get("stages"))
                   for r in engine.query(
                       f"SELECT id, status, stages FROM discovery_runs "
                       f"WHERE id IN ({lm})", tuple(landed)) or []}
    blocked = _helius_walk_block()
    out = {}
    for i in ids:
        r = runs.get(i)
        if not r:
            continue
        req = reqs.get(asks[i])
        ans = None
        if req and req.get("state") == Q.DONE and req.get("walk_run_id"):
            wid = int(req["walk_run_id"])
            ans = answers.get(wid) or _answer_from(wid, None, None)
        got = full_history_offer(i, walks.get(i), depth=ctxs[i].get("depth"),
                                 status=r.get("status"), chain=r.get("chain"),
                                 request=req, blocked=blocked, answer=ans)
        if got:
            out[i] = got
    return out


def _walk_of(run_id: int) -> int | None:
    """The walk a run id names: a walk's own id, or the walk a holder scan
    is linked to (its request row, else its stages' link)."""
    r = engine.one("SELECT id, source, stages FROM discovery_runs WHERE id=?",
                   (int(run_id),))
    if not r:
        return None
    if (r.get("source") or "").upper() == RUN_SOURCE:
        return int(r["id"])
    from services import top_traders_queue as Q
    req = Q.for_run(int(run_id)) or {}
    if req.get("walk_run_id"):
        return int(req["walk_run_id"])
    st = engine.decode(r.get("stages")) or {}
    link = st.get("top_traders") if isinstance(st, dict) else None
    wid = link.get("run_id") if isinstance(link, dict) else None
    return int(wid) if wid else None


def ask_full_history(run_id: int, *, identity: dict | None = None) -> dict:
    """"Read the full history" pressed on a run's partial walk (the run is
    the walk, or the holder scan it answered): ONE FULL_HISTORY ask queued
    in `top_traders_requests` at the walk's own pool, `depth` full, and the
    drain kicked. {ok, state, walk_run_id, position, offer} -- or {ok:
    False, code, why}: 404 no walk, 409 nothing to read / already asked /
    the allowance used up. A second press while it is queued or running
    answers its state (idempotent: one ask per walk).

    Pressed on a FULL READ's own page (or a scan it answers) the ask is the
    partial walk's it read further -- one ask per walk -- so a full read a
    refusal cut short is asked again on the same row (the Cali review, D1:
    every one of those presses was a 409 "read in full by walk #3")."""
    from services import top_traders_queue as Q
    wid = _walk_of(int(run_id))
    if not wid:
        return {"ok": False, "code": 404,
                "why": "this run has no top-traders walk to read further"}
    res = result(wid, with_quality=False) or {}
    ask = _ask_walk(wid, res.get("depth"), res.get("deepens"))
    if ask != wid and not (res.get("coverage") or {}).get("complete"):
        # (A full read that read everything answers for itself: "this walk
        # read the token's whole history already".)
        wid = ask
        res = result(wid, with_quality=False) or {}
    row = Q.for_run(wid)
    if row and (row.get("origin") or "") != Q.FULL_HISTORY:
        row = None
    offer = full_history_offer(wid, res.get("coverage"),
                               depth=res.get("depth"),
                               status=res.get("status"),
                               chain=res.get("chain"), request=row,
                               blocked=_helius_walk_block(),
                               answer=(full_read_answer(row.get("walk_run_id"))
                                       if row and row.get("state") == Q.DONE
                                       else None))
    if offer is None:
        cov = res.get("coverage") or {}
        why = ("this walk read the token's whole history already"
               if cov.get("complete") else
               "top traders read Solana only"
               if (res.get("chain") or "solana") != "solana" else
               "the walk has not finished")
        return {"ok": False, "code": 409, "why": why, "walk_run_id": wid}
    if row and row.get("state") in (Q.QUEUED, Q.RUNNING):
        return {"ok": True, "state": row["state"], "already": True,
                "walk_run_id": wid, "offer": offer,
                "position": (offer.get("request") or {}).get("position")}
    if not offer["available"]:
        return {"ok": False, "code": 409, "why": offer["why_not"],
                "walk_run_id": wid, "offer": offer}
    pool = res.get("pool") if isinstance(res.get("pool"), dict) else None
    if row:
        # A full read that failed, was cut short by a refusal, or whose walk
        # was lost, asked again: the same row back in the line, never a
        # second.
        engine.execute(
            "UPDATE top_traders_requests SET state=?, requested_at=?, "
            "started_at=NULL, finished_at=NULL, walk_run_id=NULL, reused=0, "
            "error=NULL, depth=? WHERE id=?",
            (Q.QUEUED, _now(), FULL, int(row["id"])), write=True)
        row = Q.for_run(wid)
    else:
        row = Q.enqueue(wid, res.get("chain") or "solana", res.get("token"),
                        origin=Q.FULL_HISTORY, identity=identity, pool=pool,
                        depth=FULL)
    if not row:
        return {"ok": False, "code": 503, "why": "the store would not queue it",
                "walk_run_id": wid}
    try:
        asyncio.get_running_loop()
        Q.remember_loop()
        Q.schedule_drain()
    except RuntimeError:
        Q.kick()
    return {"ok": True, "state": Q.QUEUED, "walk_run_id": wid,
            "position": Q.position(row), "offer": full_history_of(wid, res)}


# ------------------------------------------------------------------ reads --

def _backfill_states(chain: str, wallets: list) -> dict:
    if not wallets:
        return {}
    marks = ",".join("?" for _ in wallets)
    try:
        return {r["wallet"]: r for r in engine.query(
            f"SELECT wallet, state, finished_ts, reached_start FROM "
            f"wallet_backfills WHERE chain=? AND wallet IN ({marks})",
            (chain, *wallets)) or []}
    except Exception:                                        # noqa: BLE001
        return {}


def _quality(chain: str, wallets: list) -> dict:
    """Each wallet's verdicts from `wallet_quality`, over the ledger as it
    stands now (store only). A wallet the ledger has nothing on is absent:
    no word, rather than a word nobody measured."""
    out: dict = {}
    try:
        from services import wallet_quality as _wq
        for a, got in _wq.iter_wallets(chain, wallets):
            q = got.get("quality") or {}
            out[a] = {
                # How many trades the ledger holds for the wallet. Zero means
                # the verdicts below describe an empty book ("NEW"), which a
                # card must not print as if it were a finding.
                "ledger_trades": len((got.get("book") or {}).get("trades")
                                     or []),
                "evidence_state": q.get("evidence_state"),
                "trader_quality": q.get("trader_quality"),
                "concerns": q.get("concerns") or [],
                "characteristics": q.get("characteristics") or [],
                "behaviour": q.get("behaviour"),
                "signal_quality": q.get("signal_quality"),
                "wallet_data_confidence": q.get("data_confidence"),
            }
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders] quality", type(e).__name__, str(e)[:120])
    return out


@safe(None)
def result(run_id: int, *, with_quality: bool = True) -> dict | None:
    """A stored run, as both front ends show it. Reads the store only: no
    provider is called, so a dashboard GET and a Telegram page button cost
    nothing however often they are pressed."""
    r = _run_row(run_id)
    if not r:
        return None
    stages = engine.decode(r.get("stages")) or {}
    tt = stages.get("top_traders") or {}
    status = r.get("status") or "running"
    if status == "running" and (r.get("started_at") or 0) < _now() - STALE_RUNNING:
        status = "stalled"
    rows = [dict(x) for x in (tt.get("rows") or [])]
    chain = chain_of(r.get("token") or "", r.get("chain"))
    symbol = r.get("symbol") or _symbol(chain, r.get("token"))
    if rows:
        wallets = [x["wallet"] for x in rows]
        q = _quality(chain, wallets) if with_quality else {}
        bf = _backfill_states(chain, wallets)
        for x in rows:
            x.update(q.get(x["wallet"]) or {})
            x["in_ledger"] = bool((q.get(x["wallet"]) or {})
                                  .get("ledger_trades"))
            job = bf.get(x["wallet"])
            if job:
                x["backfill_state"] = job.get("state")
    ctx = engine.decode(r.get("token_context")) or {}
    org = _origin(ctx)
    # The walk's OWN pool: stored on the finished walk, else the one it was
    # asked at (a running walk), else a walk from before the rule (30).
    pool = _stored_pool(stages) or (ctx.get("pool") if isinstance(
        ctx.get("pool"), dict) else None)
    cap = pool_size(pool)
    rule = pool_rule_of(tt)
    depth = FULL if (tt.get("depth") or ctx.get("depth")) == FULL else STANDARD
    return {"run_id": r["id"], "chain": chain, "token": r.get("token"),
            "symbol": symbol, "status": status,
            # Which door the walk came through, and the Discovery run that
            # asked for it (a /scan's or a Discovery page's) when one did.
            "origin": org["origin"], "found_via": org["found_via"],
            "discovery_run_id": org["discovery_run_id"],
            "state": tt.get("state") or ("RUNNING" if status == "running"
                                         else None),
            "why": tt.get("why") or r.get("error"),
            "started_at": r.get("started_at"),
            "finished_at": r.get("finished_at"),
            "coverage": tt.get("coverage"),
            "rows": rows,
            "candidates": len(rows),
            # 30, or 100 above a verified $50M cap -- this walk's, with the
            # reason (`pool.why`). `pool_rule` says how it was filled:
            # "interleaved" = exactly that many unique wallets; "union" (a
            # walk stored before) = up to three top-N cuts together, which
            # every surface words as such; None = ranked by one cut.
            "candidate_cap": cap,
            "pool_rule": rule,
            "realised_cap": tt.get("realised_cap"),
            "pool": pool or default_pool("walked before the pool rule (30)"),
            "measured": tt.get("measured"),
            # What the rank was by: "total" (realised + the open bag at the
            # walk's price) or, for a walk stored before that, "realised".
            "rank_basis": (tt.get("rank_basis")
                           or ("realised" if tt.get("state") == OK else None)),
            "realised_count": tt.get("realised_count"),
            "marked": tt.get("marked"),
            # With a P&L, under the size floor: counted, never ranked (the
            # Cali report). None on a walk stored before the floor.
            "dust": tt.get("dust"),
            "rank_min_size_usd": tt.get("rank_min_size_usd"),
            # What the ranking is over, in words (`scope_of`): a partial
            # walk is "most profitable in what was read", never "top 30".
            "scope": scope_of(tt.get("coverage")),
            "mark": (tt.get("coverage") or {}).get("mark"),
            # How many each ranking took (they add up to the pool on an
            # interleaved walk; None on a walk stored before the union).
            "by_total": tt.get("by_total"),
            "realised_extra": tt.get("realised_extra"),
            # The best returns over the cost floor kept beside them (the
            # 2026-10-14 report); None on a walk stored before.
            "return_extra": tt.get("return_extra"),
            "return_cap": tt.get("return_cap"),
            "return_min_cost_usd": tt.get("return_min_cost_usd"),
            # Runs walked before the strong rule existed carry no flag:
            # None (not judged), never 0.
            "strong": tt.get("strong"),
            "strong_rule": {"min_return_pct": strong_min_return(),
                            "min_invested_usd": strong_min_usd(),
                            "min_priced_share": STRONG_MIN_PRICED_SHARE},
            "unmeasured": tt.get("unmeasured"),
            "excluded": tt.get("excluded") or [],
            "excluded_count": tt.get("excluded_count"),
            "observed": tt.get("observed"),
            "queued": tt.get("queued"),
            # STANDARD, or FULL for a "Read the full history" walk -- and,
            # for one, the partial walk it read further (its ask is that
            # walk's: `ask_full_history`, `full_history_of`).
            "depth": depth,
            "deepens": ctx.get("deepens"),
            "budget": walk_budget(cap, depth),
            "note": (("Ranked by total P&L on this token only: realised, "
                      "plus the open bag valued at "
                      + _mark_words((tt.get("coverage") or {}).get("mark"))
                      + " (unrealised, said apart). "
                      + pool_sentence(tt, cap, len(rows))
                      + (f"A trader whose priced position is under "
                         f"${float(tt['rank_min_size_usd']):,.0f} is "
                         f"counted, not ranked. "
                         if tt.get("rank_min_size_usd") is not None else "")
                      if tt.get("rank_basis") == RANK_BASIS else
                      "Ranked by realised P&L on this token only (walked "
                      "before open bags were marked). ") + "These are "
                     "candidates for the wallet pipeline, not "
                     "good wallets: a STRONG play is one that "
                     "made money by a margin on a real size, and only a "
                     "strong play whose wallet's own ledger reaches "
                     "MEASURED (and is not poor) is proposed as a "
                     "candidate.")}


def runs(limit: int = 20, offset: int = 0) -> dict:
    """Recent top-traders runs, newest first (Scan History's own reader)."""
    from services import wallet_discovery as _wd
    page = _wd.runs_page(source=RUN_SOURCE, limit=limit, offset=offset,
                         order="desc")
    rows = page.get("rows") or []
    # WHERE EACH WALK CAME FROM, in one batched read of the contexts: a
    # /scan or a Discovery run asks for walks now, and a list that could
    # not tell those from a typed /toptraders read as walks nobody asked for.
    ctx: dict = {}
    ids = [int(r["id"]) for r in rows if r.get("id") is not None]
    if ids:
        try:
            for c in engine.query(
                    f"SELECT id, token_context FROM discovery_runs WHERE id IN "
                    f"({','.join('?' for _ in ids)})", tuple(ids)) or []:
                ctx[c["id"]] = engine.decode(c.get("token_context")) or {}
        except Exception:                                    # noqa: BLE001
            ctx = {}
    for r in rows:
        r.update(_origin(ctx.get(r.get("id"))))
    return {"runs": rows, "total": page.get("total") or 0}


async def run(chain: str | None, token: str, *, source: str = "TELEGRAM",
              identity: dict | None = None, requested_by=None,
              fresh: bool = False, pool: dict | None = None,
              context: dict | None = None) -> dict:
    """Start (or reuse) and finish one run, returning the stored result
    plus the start state. What Telegram awaits behind its progress
    message. With no `pool` it reads one (`read_pool`), so a typed
    /toptraders follows the same 30/100 rule as a scan's walk."""
    tok = (token or "").strip()
    ch = chain_of(tok, chain)
    if pool is None and _needs_pool_read(ch, tok, fresh):
        pool = await read_pool(ch, tok)
    st = start(chain, token, source=source, identity=identity,
               requested_by=requested_by, fresh=fresh, pool=pool,
               context=context)
    if st["state"] != OK:
        return st
    if not st.get("reused"):
        await execute(st["run_id"], st["chain"], st["token"])
    got = result(st["run_id"]) or {}
    return {**got, "reused": bool(st.get("reused")), "start": st["state"]}


# ----------------------------------------------------------------- export --

EXPORT_COLUMNS = [
    ("rank", "rank"), ("wallet", "wallet"), ("chain", "chain"),
    ("total_usd", "total_pnl_usd_on_token_rank_basis"),
    ("realised_usd", "realised_pnl_usd_on_token"),
    ("unrealised_usd", "unrealised_pnl_usd_open_bag"),
    ("pnl_basis", "pnl_basis"),
    ("mark_usd", "open_bag_marked_at_usd"),
    ("mark_ts", "open_bag_marked_as_of"),
    ("unrealised_why", "open_bag_not_marked_because"),
    ("realised_why", "realised_unknown_because"),
    ("held_qty", "held_qty"),
    ("transferred_out_qty", "qty_sent_away_not_sold"),
    ("kept_for", "kept_for"),
    ("return_pct", "realised_return_pct_on_token"),
    ("invested_usd", "invested_usd"), ("proceeds_usd", "proceeds_usd"),
    ("unbacked_proceeds_usd", "proceeds_of_unknown_cost_usd"),
    ("avg_entry_usd", "avg_entry_usd"), ("avg_exit_usd", "avg_exit_usd"),
    ("buys", "buys"), ("sells", "sells"), ("trades", "trades"),
    ("status", "status"), ("hold_seconds", "hold_seconds"),
    ("first_ts", "first_trade"), ("last_ts", "last_trade"),
    ("best_trade_usd", "best_trade_usd"), ("worst_trade_usd", "worst_trade_usd"),
    ("priced_share", "priced_share"), ("confidence", "on_token_confidence"),
    ("unbacked_sells", "sells_beyond_window"),
    ("entry_rank", "entry_rank_among_buyers"),
    ("entry_vs_low", "entry_vs_lowest_price_x"),
    ("exit_capture", "exit_pct_of_highest_price"),
    ("consistency", "profitable_sales_pct"),
    ("strong", "strong_play"), ("strong_why", "strong_why"),
    ("evidence_state", "evidence_state"), ("trader_quality", "trader_quality"),
    ("concerns", "concerns"), ("characteristics", "characteristics"),
    ("behaviour", "behaviour"), ("signal_quality", "signal_quality"),
    ("wallet_data_confidence", "wallet_data_confidence"),
    ("backfill_state", "history_read"),
]


def export(run_id: int, fmt: str = "csv") -> tuple | None:
    """(body, media type, filename) for a stored run, or None. CSV and
    XLSX through `wallet_export`'s own writers, so an unknown cell is EMPTY
    -- never a zero a spreadsheet would sum."""
    from services import wallet_export as _we
    res = result(run_id)
    if res is None:
        return None
    rows = []
    for r in res.get("rows") or []:
        row = {**r, "chain": res.get("chain")}
        for k in ("concerns", "characteristics", "strong_why"):
            if isinstance(row.get(k), list):
                row[k] = ", ".join(row[k]) or None
        rows.append(row)
    name = f"top-traders-{res.get('symbol') or str(res.get('token'))[:8]}-run{run_id}"
    if fmt == "xlsx":
        if not _we._xlsx_ready():
            return None
        return (_we._xlsx(rows, EXPORT_COLUMNS, "Top traders"),
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet", f"{name}.xlsx")
    if fmt == "csv":
        return _we._csv(rows, EXPORT_COLUMNS), "text/csv", f"{name}.csv"
    return None


# -------------------------------------------------------------- promotion --
#
# "Promote strong wallets into the canonical Wallet DB" (section 6). Every
# one of the 30 is already in the registry (a TOP_TRADERS sighting with its
# token, time and role) and queued for its history; what was missing was
# the step from a strong PLAY to a CANDIDATE. Two gates, never the rank:
#   1. the play was STRONG (`strong_of`): made money by a margin, on a real
#      size, mostly priced;
#   2. the wallet's OWN stored verdict (`data.wallet_verdicts`, filled by
#      the verdict sweep once its history is read) is at least the ranking
#      gate (MEASURED) and carries no POOR concern -- one lucky token on a
#      losing record is not proposed.
# A candidate goes to the dashboard's Candidates inbox; nothing is sent to
# Telegram (.396), and a person decides. Each play proposes at most once
# (`wallet_plays.proposed_at`), so a rejected wallet comes back only on a
# NEW strong play.

#: How far back a strong play may still propose its wallet: its history
#: read and verdict usually land within days.
PROMOTE_WINDOW_S = 30 * 86400
#: Strong plays looked at per pass (an indexed read; no provider call).
PROMOTE_SCAN = 1000


def _reason(play: dict, n_plays: int) -> str:
    """The candidate's found_reason. Starts with the source name, which is
    how `wallet_import.universe_source` knows where it came from."""
    sym = play.get("symbol") or str(play.get("token") or "")[:8]
    r, ret = play.get("realised_usd"), play.get("return_pct")
    bits = f"{OBSERVE_SOURCE}: #{play.get('rank') or '?'} on {sym}"
    if r is not None:
        bits += f" {'+' if r >= 0 else '-'}${abs(r):,.0f}"
    if ret is not None:
        bits += f" ({ret:+.0f}%)"
    if n_plays > 1:
        bits += f"; strong on {n_plays} plays"
    return bits


def _known(table: str, col: str, chain: str, wallets: list) -> set:
    out: set = set()
    for i in range(0, len(wallets), 200):
        part = wallets[i:i + 200]
        marks = ",".join("?" for _ in part)
        out |= {r[col] for r in engine.query(
            f"SELECT {col} FROM {table} WHERE chain=? AND {col} IN ({marks})",
            (chain, *part)) or []}
    return out


def promote_pass(now: int | None = None, *,
                 window_s: int = PROMOTE_WINDOW_S) -> dict:
    """Strong, measured, not-poor top traders become Candidates.

    Runs on the wallet-alpha clock after the verdict sweep (app.py), in a
    thread. Store reads and candidate writes only -- no provider call, no
    message. A play whose wallet has no verdict yet (its history is still
    queued) or is below MEASURED stays unstamped and is asked again on the
    next pass, until the window closes.
    """
    from data import plays as P, universe as U, wallet_verdicts as WV
    from services import wallet_quality as wq
    t = int(now or _now())
    out = {"looked": 0, "proposed": 0, "waiting": 0, "below": 0, "poor": 0,
           "low_confidence": 0, "do_not_follow": 0, "known": 0,
           "backfilled": 0, "at": t}
    # The one-time fill of `wallet_plays` from runs walked before it
    # existed, so their strong plays are not invisible here.
    try:
        from services import plays as _plays_svc
        out["backfilled"] = int(_plays_svc.backfill_once() or 0)
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders] plays backfill", type(e).__name__, str(e)[:120])
    rows = engine.query(
        "SELECT chain, wallet, token, symbol, rank, realised_usd, return_pct, "
        "run_id FROM wallet_plays WHERE source=? AND strong=1 AND "
        "proposed_at IS NULL AND updated_at >= ? "
        "ORDER BY realised_usd DESC, id ASC LIMIT ?",
        (P.TOP_TRADERS, t - int(window_s), PROMOTE_SCAN)) or []
    by: dict = {}
    for r in rows:
        by.setdefault((r["chain"], r["wallet"]), []).append(r)
    out["looked"] = len(by)
    gate = wq.EVIDENCE_RANK[wq.RANKING_GATE]
    chains: dict = {}
    for ch, w in by:
        chains.setdefault(ch, []).append(w)
    for ch, wallets in chains.items():
        known = (_known("wallet_candidates", "address", ch, wallets)
                 | _known("wallet_universe", "address", ch, wallets))
        verdicts = WV.for_alert(ch, wallets) or {}
        for w in wallets:
            plays = by[(ch, w)]
            tokens = sorted({p["token"] for p in plays})
            if w in known:
                # Already proposed, decided or curated through another door:
                # this play adds nothing, and is not looked at again.
                out["known"] += 1
                P.mark_proposed(ch, w, tokens, now=t)
                continue
            v = verdicts.get(w)
            if not v or not v.get("evidence_state"):
                out["waiting"] += 1       # history not read or judged yet
                continue
            # A poor record is a finding about the wallet whatever its rung:
            # one lucky token on a losing record is luck, not a trader.
            if "POOR" in (v.get("concerns") or []) or \
                    v.get("trader_quality") == "POOR":
                out["poor"] += 1          # its record may change: unstamped
                continue
            if wq.EVIDENCE_RANK.get(v["evidence_state"], 0) < gate:
                out["below"] += 1         # may still rise: not stamped
                continue
            # LOW CONFIDENCE is filtered too (section 6): a record read over
            # too little priced data is not a measured one, whatever its
            # rung. Unstamped -- a fuller read may lift it.
            if v.get("data_confidence") == "INSUFFICIENT":
                out["low_confidence"] += 1
                continue
            # The quality engine's own follow verdict, once the verdict row
            # carries it (absent until then, and absence is not a refusal).
            if v.get("follow_state") == "DO_NOT_FOLLOW":
                out["do_not_follow"] += 1
                continue
            best = plays[0]               # the highest realised comes first
            U.put_candidate(
                ch, w, found_via_token=best["token"],
                found_reason=_reason(best, len(tokens)),
                early_entries=len(tokens),
                sample=int(v.get("graded_positions") or 0))
            P.mark_proposed(ch, w, tokens, now=t)
            out["proposed"] += 1
    return out

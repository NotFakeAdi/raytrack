"""Stage A, the half that does not need a pool: chain-wide token creation.

§1 is the whole reason this file exists. `services/deploy_feed.py` watches
GeckoTerminal for new POOLS, which is a real signal and is not the same thing
as a deployment: a token can be created with no pool at all, or get one hours
later, and in both cases the pool feed either misses it or dates it wrong.

This module watches the chain itself.

## What it detects

An ERC-20 comes into existence when it first mints — a `Transfer` event whose
`from` is the zero address. That log is emitted by the token contract, in the
transaction that created the supply, whether or not a pool ever follows. So a
single **address-less** `eth_getLogs` over a block range, filtered to
`topic0 = Transfer` and `topic1 = 0x0`, is chain-wide token-creation detection
in one call per range.

It is not *contract*-creation detection — a contract that never mints is
invisible, and so is one that mints to nobody. That is the honest limit and it
is stored: rows carry `source = "rpc_first_mint"` so the record says what kind
of claim it is, next to the pool feed's `source = "gt_new_pools"`.

## Which chains, measured 2026-09-10

Address-less `eth_getLogs` is a privileged query and most free RPCs refuse it.
Measured against every supported chain before this was written:

    base        mainnet.base.org         200 blocks -> 1,359 logs / 83 tokens, 504ms
    robinhood   rpc.mainnet.chain...     200 blocks ->   365 logs / 12 tokens, 650ms
    ethereum    eth.drpc.org              30 blocks ->   223 logs / 79 tokens, 342ms
    ethereum    publicnode              REFUSED -- "specify an address"
    bnb         4 public RPCs tried     ALL REFUSED -- "limit exceeded" / rate limit
    solana      n/a -- see below

So three of five chains get real deployment detection and two do not. BNB has
no free RPC that will answer an address-less log query. Solana has no contract
creation model at all, and the route that would stand in for one -- paging the
SPL token program's signatures -- returned 100 signatures spanning **zero
seconds**, i.e. more than 100 per second, which cannot be paged on any budget.

Those two chains keep the pool feed and say so. §37 asks for the per-chain
truth rather than a uniform claim, and `COVERAGE` below is that claim in a
form the dashboard and the tests both read.

## Cost

One `eth_getLogs` per chain per pass, plus one `eth_blockNumber`. The range is
bounded by `MAX_BLOCKS` so a long outage re-reads a bounded window rather than
asking for a day of logs and being refused — and the cursor means a restart
resumes instead of rescanning (§39).
"""
from __future__ import annotations
from audit.redact import redact

import time

from audit import chains
from data import engine
from intel import deploy_resolution as _rs
from data.repo import safe

# keccak256("Transfer(address,address,uint256)") and a zero 32-byte topic.
TRANSFER_TOPIC = ("0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55"
                  "a4df523b3ef")
ZERO_TOPIC = "0x" + "00" * 32

SOURCE = "rpc_first_mint"

# Per-chain RPC for this query specifically.
#
# NOT `chain.rpc`: the RPC the rest of the bot uses for Ethereum
# (publicnode) refuses address-less log queries outright, and swapping the
# shared endpoint to satisfy this one caller would change every other call
# the bot makes. One override, named, with the measurement that justifies it.
LOG_RPC = {
    "ethereum": "https://eth.drpc.org",
}

# What each chain can actually do, measured rather than assumed. Read by the
# dashboard, the /health block and the tests, so there is one answer.
COVERAGE = {
    "ethereum": {"creation": "full", "via": "address-less eth_getLogs",
                 "note": "public RPC refuses this; a named endpoint answers"},
    "base": {"creation": "full", "via": "address-less eth_getLogs",
             "note": None},
    "robinhood": {"creation": "full",
                  "via": "address-less eth_getLogs, creation proven from "
                         "the chain's own state at detection",
                  "note": None},
    "bnb": {"creation": "none", "via": None,
            "note": "no free RPC answers an address-less log query; pools only"},
    "solana": {"creation": "none", "via": None,
               "note": "the token program emits >100 signatures a second, "
                       "which cannot be paged on any budget; pools only"},
}

# How many blocks one request asks for. Sized from the measurements above so
# the answer stays inside what each RPC will serve in one response.
#
# Robinhood is 1,500, not the 240 it was. Its blocks are 0.1s (measured
# 2026-09-15; the chain table said 2s), so it makes about 600 a minute and a
# 240-block pass read 24 seconds of chain per minute of wall clock. Production
# on 2026-09-16 had the scan 3.9 MILLION blocks -- four and a half days --
# behind the head: every Robinhood "first mint" enriched that day was days
# old, too old for the creation proof and past the mint search, and that is
# where its 1,021 daily HISTORY_TOO_DEEP came from. 1,500 blocks answered in
# about a second with ~100 tokens.
MAX_BLOCKS = {"ethereum": 40, "base": 240, "robinhood": 1_500}
DEFAULT_MAX_BLOCKS = 40

# How many requests one pass may make per chain while it is behind. One
# window per pass cannot catch up on a chain that produces more blocks per
# pass than one window holds.
MAX_CHUNKS = {"ethereum": 3, "base": 3, "robinhood": 4}
DEFAULT_MAX_CHUNKS = 2

# How far behind the head the scan is allowed to be. Further than this and
# the cursor jumps forward, SAYING how many blocks it skipped: a mint older
# than the worker's two-hour freshness window is swept STALE the moment it is
# stored, so reading days of backlog costs calls to produce rows nobody can
# act on -- while the launches happening NOW wait behind them.
MAX_BACKLOG_SECONDS = 2 * 3600

# How many times one request halves a window the node refused. Eight takes a
# 1,500-block window to a single block. Base was stuck on three blocks holding
# 5,016 mint events: ten blocks answered HTTP 500, thirty "backend response
# too large", and the three halvings this used to allow stopped at thirty.
NARROW_ATTEMPTS = 8

# The creation proof needs the node's state at the block before the mint,
# which Robinhood keeps for 3,600-7,200 blocks. A mint older than this is not
# asked about: the answer is an error, and the call is spent for nothing.
PROOF_MAX_AGE_BLOCKS = 3_000

# Never start further back than this on a cold cursor. A first run should
# cover the recent past, not attempt the chain's history.
COLD_START_BLOCKS = 30

# Chains whose RPC answers `eth_getCode` at a PAST block truthfully, so "was
# there code the block before this mint" proves or refutes a creation with no
# explorer at all.
#
# Measured 2026-09-15 on rpc.mainnet.chain.robinhood.com, 12 tokens from one
# scan window: 7 had no code the block before their first mint and code from
# that block on -- launches -- and 5 had code before, including one that
# minted exactly once in one transaction. That last one passes every free
# test this scan has, and is precisely the routine mint the explorer check
# exists to catch. Asked about block 1, the node returns an ERROR ("metadata
# is not found"), never a wrong empty answer, so a refusal stays unknown.
#
# The node keeps that state for minutes, not hours: 3,600 blocks back
# answered, 7,200 did not. So the proof is taken HERE, while the scan is
# minutes behind the head, and never at enrichment, which on production runs
# hours behind. Transactions by hash were still served 3,000,000 blocks back,
# so the deployer can be read from the proven transaction whenever the queue
# gets to it.
#
# Not on Ethereum or Base: free RPCs there were measured ignoring the block
# argument and answering with current code, which would refute every launch.
HISTORIC_STATE = frozenset({"robinhood"})

# A bound on the proof calls one pass may spend per chain. A window holds a
# handful of genuinely new tokens; the rest are established tokens already in
# the store, which are not asked about again.
MAX_CODE_PROOFS = 25

# Proven at detection: how the verdict was reached, stored with the row.
CREATION_VIA_CODE = "code_before_first_mint"

# A token that mints to many addresses in its first block is a distribution,
# not a launch, and a token minted thousands of times is a rebasing or
# wrapper contract. Neither is the "somebody just launched something" event
# this feed is for. Cheap, computed from logs already in hand.
MAX_MINTS_PER_TOKEN = 40


def _now() -> int:
    return int(time.time())


def supported(chain) -> bool:
    key = getattr(chain, "key", chain)
    return COVERAGE.get(key, {}).get("creation") == "full"


@safe(None)
def cursor(chain: str) -> dict | None:
    return engine.one("SELECT * FROM deploy_cursors WHERE chain=? AND source=?",
                      (chain, SOURCE))


@safe(False)
def advance(chain: str, block: int, note: str | None = None) -> bool:
    """Move the cursor. Called only AFTER the range's rows are committed.

    A crash between the read and the write re-reads the range, and re-reading
    is free of consequence because `record_deployment` is an upsert keyed on
    (chain, token). Advancing first would lose whatever was in flight.
    """
    return engine.execute(
        "INSERT INTO deploy_cursors(chain,source,cursor_num,cursor_ts,"
        "updated_at,note) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT (chain,source) DO UPDATE SET cursor_num=excluded.cursor_num, "
        "cursor_ts=excluded.cursor_ts, updated_at=excluded.updated_at, "
        "note=excluded.note",
        (chain, SOURCE, int(block), _now(), _now(), note), write=True)


async def _rpc(client, url: str, method: str, params: list):
    r = await client.post(url, json={"jsonrpc": "2.0", "id": 1,
                                     "method": method, "params": params},
                          timeout=25)
    j = r.json()
    if isinstance(j, dict) and j.get("error"):
        raise RuntimeError(str(j["error"])[:140])
    return (j or {}).get("result")


async def poll(client, chain) -> dict:
    """One chain-wide scan for tokens that came into existence.

    Returns the same event shape `deploy_feed` produces, so the worker can
    treat both feeds identically and the store can merge them onto one row.
    Never raises: a refusing RPC is an error string and an empty event list,
    which §36 requires to mean "we do not know", never "nothing was deployed".
    """
    ch = chains.get(chain) if isinstance(chain, str) else chain
    key = getattr(ch, "key", str(chain))
    out = {"chain": key, "events": [], "calls": 0, "error": None,
           "from_block": None, "to_block": None, "source": SOURCE}
    if ch is None or not supported(ch):
        out["error"] = (COVERAGE.get(key, {}).get("note")
                        or f"{key} has no creation feed")
        return out

    url = LOG_RPC.get(key) or (ch.rpc[0] if isinstance(ch.rpc, (list, tuple))
                               else ch.rpc)
    if not url:
        out["error"] = f"{key} has no RPC configured"
        return out

    try:
        head = int(await _rpc(client, url, "eth_blockNumber", []), 16)
        out["calls"] += 1
    except Exception as e:
        out["error"] = f"head: {type(e).__name__}: {redact(e)[:90]}"
        return out

    width = MAX_BLOCKS.get(key, DEFAULT_MAX_BLOCKS)
    cur = cursor(key) or {}
    start = cur.get("cursor_num")
    if not start or start > head:
        start = head - COLD_START_BLOCKS
    start = int(start)

    # Too far behind to be worth reading: jump, and say so.
    backlog = backlog_blocks(ch)
    if backlog and head - start > backlog:
        out["skipped_blocks"] = head - backlog - start
        start = head - backlog

    from_block = max(0, start + 1)
    if from_block > head:
        return out                          # nothing new since last pass
    out["from_block"] = from_block

    logs: list = []
    read_to = None
    for _chunk in range(MAX_CHUNKS.get(key, DEFAULT_MAX_CHUNKS)):
        if from_block > head:
            break
        got, to_block, err = await _read_window(
            client, url, from_block, min(head, from_block + width - 1), out)
        if err:
            out["error"] = err
            break
        logs += got
        read_to = to_block
        from_block = to_block + 1
    if read_to is None:
        if out.get("skipped_blocks"):
            # Keep the jump, so the next pass does not re-read days of
            # backlog because this one's first read failed.
            out["advance_to"] = start
        # Otherwise nothing was read and the cursor is NOT advanced: the
        # range is retried next pass, which is what stops a bad minute
        # becoming a permanent hole in the record.
        return out
    out["to_block"] = read_to

    out["events"] = _events(key, logs, read_to)
    if key in HISTORIC_STATE and out["events"]:
        out["calls"] += await _prove_creations(client, url, key, out["events"],
                                               head=head)
    # The cursor is NOT moved here. `advance` documents itself as being called
    # only after the range's rows are committed, and calling it from inside the
    # read broke that promise: `collect()` writes the rows AFTERWARDS, and
    # `record_deployment` is @safe, so a write that failed returned None while
    # this had already stepped past the range. Those blocks would never be read
    # again -- a permanent hole in the record, produced by exactly the kind of
    # bad minute the cursor exists to survive. The caller advances once the
    # rows are in.
    out["advance_to"] = read_to
    return out


#: How far back a node will actually SERVE logs, where that is shorter than
#: the time-derived backlog above.
#:
#: Two hours of Ethereum is 600 blocks, and the public endpoints this bot
#: uses do not keep that depth: `eth.drpc.org` answers a range that old with
#: error code 27 rather than with logs, so a scan that fell behind asked for
#: a window it could never be given and stayed behind for ever. CLAUDE.md
#: records the shape of this -- "Ethereum's RPC serves about 96 blocks of
#: logs" -- and 96 is the measured number, not a guess.
#:
#: A CAP, NEVER A FLOOR. `min` with the time-derived value, so a chain whose
#: blocks are slow enough that two hours is FEWER blocks than this keeps the
#: smaller window; this can only ever ask for less history, never more.
MAX_BACKLOG_BLOCKS = {"ethereum": 96}


def backlog_blocks(ch) -> int | None:
    """MAX_BACKLOG_SECONDS in this chain's blocks, bounded by what the
    chain's node will serve. None if its block time is unknown."""
    secs = getattr(ch, "block_seconds", None)
    by_time = int(MAX_BACKLOG_SECONDS / float(secs)) if secs else None
    cap = MAX_BACKLOG_BLOCKS.get(getattr(ch, "key", None))
    if cap is None:
        return by_time
    return cap if by_time is None else min(by_time, cap)


def _size_refusal(text: str) -> bool:
    """A node saying the range was too big -- as opposed to being down.

    Robinhood's node says it as "logs matched by query exceeds limit of
    10000" (code -32000). That wording matched none of these, so a dense range
    was treated as an outage: no narrowing, the pass ended on the error, and
    the scan fell 59,161 blocks behind in a day (measured 2026-09-16, after
    sitting 216 blocks behind that morning).
    """
    t = text.lower()
    return ("too large" in t or "413" in t or "limit exceeded" in t
            or "-32020" in t or "response size" in t
            or "exceeds limit" in t or "query exceeds" in t
            or "too many logs" in t or "more than 10000" in t)


async def _read_window(client, url: str, lo: int, hi: int, out: dict):
    """One window of mint logs, narrowed until the node answers.

    A size refusal, or an HTTP 500 (which Base returns for a range too heavy
    to build), halves the window and asks again in the same pass. A single
    block the node still refuses FOR SIZE is stepped over and named in
    `out["skipped_block"]` -- the one permanent hole this scan accepts, bounded
    to one block that holds thousands of mints, which is an airdrop and not a
    launch. Any other failure is returned as an error and nothing is skipped.

    Returns (logs, last_block_read, error).
    """
    for attempt in range(NARROW_ATTEMPTS + 1):
        try:
            logs = await _rpc(client, url, "eth_getLogs", [{
                "fromBlock": hex(lo), "toBlock": hex(hi),
                "topics": [TRANSFER_TOPIC, ZERO_TOPIC]}])
            out["calls"] += 1
            return (logs or []), hi, None
        except Exception as e:
            out["calls"] += 1
            text = str(e)
            size = _size_refusal(text)
            heavy = size or "500" in text or "internal server error" in text.lower()
            if heavy and hi > lo and attempt < NARROW_ATTEMPTS:
                hi = lo + max(1, (hi - lo + 1) // 2) - 1
                out["narrowed"] = out.get("narrowed", 0) + 1
                continue
            if size and hi == lo:
                out["skipped_block"] = lo
                return [], lo, None
            return [], None, f"getLogs: {type(e).__name__}: {redact(e)[:90]}"
    return [], None, "getLogs: the node refused every narrowing of this window"


async def _prove_creations(client, url: str, key: str,
                           events: list[dict], head: int | None = None) -> int:
    """Mark each new token CONFIRMED or REFUTED from the chain's own state.

    One `eth_getCode` at the block before the token's first mint in this
    window. Empty means the contract did not exist yet, so this block created
    it; code means it already existed and this was a later mint. A refusal
    leaves the event with no verdict -- the node declining is not a finding.

    Tokens already in the store are skipped: an established token mints over
    and over, and asking about it each window would spend a call to relearn
    what the first answer said.
    """
    from data import deploy_store
    known = deploy_store.stored_tokens(key, [e["token"] for e in events])
    spent = 0
    for ev in events:
        if spent >= MAX_CODE_PROOFS:
            break
        if ev["token"] in known or not ev.get("block"):
            continue
        # Past the node's state window the answer is an error. Not asked.
        if head is not None and int(ev["block"]) < head - PROOF_MAX_AGE_BLOCKS:
            continue
        # Supply scattered across several transactions AND several blocks is
        # swept as routine minting for free; no call is worth spending on it.
        if (ev.get("mint_txs") or 0) > 2 and (ev.get("mint_blocks") or 0) > 1:
            continue
        try:
            code = await _rpc(client, url, "eth_getCode",
                              [ev["token"], hex(int(ev["block"]) - 1)])
        except Exception:                                    # noqa: BLE001
            spent += 1
            continue
        spent += 1
        if not isinstance(code, str):
            continue
        ev["creation_state"] = (_rs.CREATION_CONFIRMED
                                if code in ("0x", "0x0", "")
                                else _rs.CREATION_REFUTED)
        ev["creation_via"] = CREATION_VIA_CODE
    return spent


def _events(key: str, logs: list, to_block: int) -> list[dict]:
    """Group mint logs into one event per token, oldest log first.

    A token mints many times; the FIRST mint is the creation and the rest are
    the same event repeated. Keeping the earliest log per contract is what
    makes `deployed_at` the deployment time rather than the time of whichever
    mint happened to be in this window (§41 Case B).
    """
    by_token: dict[str, dict] = {}
    for log in logs:
        addr = (log.get("address") or "").lower()
        if not addr:
            continue
        try:
            blk = int(log.get("blockNumber") or "0x0", 16)
            idx = int(log.get("logIndex") or "0x0", 16)
        except (TypeError, ValueError):
            continue
        # The mint RECIPIENT, free from the log we already have. A
        # Transfer(from, to, value) puts `to` in the third topic, right-
        # padded to 32 bytes. It is who received the initial supply -- the
        # deployer, a launchpad, or the pool -- and it costs nothing, which
        # is the whole of A2: a fact the source handed us must never have to
        # be rediscovered by a lookup that can expire.
        topics = log.get("topics") or []
        to_addr = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else None

        hit = by_token.get(addr)
        if hit is None:
            by_token[addr] = {"block": blk, "index": idx, "count": 1,
                              "tx": log.get("transactionHash"),
                              "to": to_addr,
                              "txs": {log.get("transactionHash")},
                              "blocks": {blk}}
        else:
            hit["count"] += 1
            hit["txs"].add(log.get("transactionHash"))
            hit["blocks"].add(blk)
            if (blk, idx) < (hit["block"], hit["index"]):
                hit.update(block=blk, index=idx, to=to_addr,
                           tx=log.get("transactionHash"))

    events = []
    for addr, hit in by_token.items():
        if hit["count"] > MAX_MINTS_PER_TOKEN:
            continue                # a rebasing/wrapper contract, not a launch
        events.append({
            "chain": key,
            "token": addr,
            "pool": None,
            "symbol": None,
            "name": None,
            "deploy_tx": hit["tx"],
            # Deliberately absent: a block number is not a timestamp, and
            # guessing one from the head block would put a wrong time on a
            # permanent record. `deploy_intel` fills it from the block when it
            # enriches, and until then the row honestly has none.
            "deployed_at": None,
            "block": hit["block"],
            "detected_at": _now(),
            "source": SOURCE,
            # NOT `token_creation`. Measured 2026-09-11 against the
            # explorer's own creation_transaction_hash, on the events this
            # scan was emitting: ethereum 14/14 were NOT creations, base 7/14
            # were not and 7 unresolvable, confirmed creations ZERO. A
            # chain-wide mint scan sees established tokens minting far more
            # often than it sees a launch, because minting is routine and
            # launching happens once. This is the observation; the verdict
            # comes later, from something independent.
            "kind": _rs.FIRST_MINT,
            "liq_usd": None,
            "fdv_usd": None,
            # How many times this contract minted inside the detection
            # window. The only cheap signal that separates a launch from an
            # established token doing its ordinary business, and the reason
            # `deploy_tx` cannot be trusted as a creation on its own:
            # measured on Base over 200 blocks, genuine new tokens showed 1-2
            # mints while established ones showed 45-343, and USDC showed 41.
            # Stored as evidence rather than acted on as a threshold here.
            "mint_logs": hit["count"],
            # How many DISTINCT transactions and blocks those mints came
            # from. Free from the same logs, and a sharper discriminator than
            # the count alone: supply appears in ONE transaction when a token
            # is created, while an established token's mints are scattered
            # across the window. Measured 2026-09-12 over one scan window per
            # chain against the explorer's own creation record -- 143
            # candidates: every confirmed creation minted in exactly one
            # transaction in one block, and 21 provably established tokens
            # minted in three or more.
            "mint_txs": len(hit["txs"]),
            "mint_blocks": len(hit["blocks"]),
            "mint_to": hit.get("to"),
            # Read by `deploy_filter.free_exclusion`. `fresh` is true because
            # this IS the block it happened in -- the scan reads a range that
            # ends at the head. `tradeable` is left FALSE rather than faked:
            # there is no pool, and the awaiting-pool carve-out is what lets
            # the row through to enrichment without pretending otherwise.
            "fresh": True,
            "tradeable": False,
        })
    # Oldest block first, so the earliest creation in the window is recorded
    # first and a budget that runs out cuts the newest rather than the oldest.
    events.sort(key=lambda e: e["block"])
    return events


@safe({})
def health() -> dict:
    """Where each chain's scan has reached, and what it cannot do."""
    rows = {r["chain"]: r for r in
            (engine.query("SELECT * FROM deploy_cursors WHERE source=?",
                          (SOURCE,)) or [])}
    out = {}
    for key, cov in COVERAGE.items():
        cur = rows.get(key) or {}
        out[key] = {**cov,
                    "cursor_block": cur.get("cursor_num"),
                    "updated_at": cur.get("updated_at"),
                    "note_last": cur.get("note")}
    return out

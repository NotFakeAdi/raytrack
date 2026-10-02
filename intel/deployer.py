"""Who launched this token, and how sure are we.

This is the one question the whole deployment feed rests on, and it is not
the same question on any two chain families. Measured 2026-09-10 against all
five supported chains before any of this was written:

    EVM, via Blockscout `/addresses` -> creator_address_hash
        ethereum   10 of 10 resolved, ages 4.2m .. 80.4m
        base        1 of 10 resolved
        bnb        no Blockscout instance exists (404)
        robinhood  no Blockscout instance exists (404)

Base's nine misses were NOT failures -- every one answered HTTP 200 with a
null creator, and the tokens were named `ClankerToken` and `LaunchToken`.
They are deployed by a FACTORY, from inside another transaction, so no
top-level transaction created them and `creator_address_hash` is correctly
empty. That field answers "which EOA transaction created this contract",
which on a factory chain is a different question from "who launched this
token" and increasingly has no answer at all.

So the primary route is the one that needs no index:

    EVM, via RPC
        eth_getLogs(address=token, recent range) -> the token's oldest log
        eth_getTransactionByHash(that log's tx)  -> `from` is the EOA

Measured the same day: ethereum 3/3, base 2/3, bnb 3/3, robinhood 3/3, three
calls and 496-999ms each. On Ethereum it returned 0xf4633dc8... for a token
Blockscout independently named 0xf4633DC8... -- the two methods agreeing on
a token both could read is the reason to trust the one on chains only it can
reach.

    SOLANA
        getSignaturesForAddress(mint) -> the oldest signature
        getTransaction(it)            -> the fee payer

Solana has no contract-creation model, and §4 says not to fake one. A mint is
an account; the transaction that first touched it is its creation, and the
account that paid for that transaction is the human who pressed launch. On
Solana that IS the person even for launchpad tokens, because the user signs
the create instruction -- which is exactly why the EVM factory problem has no
Solana equivalent.

Every answer carries a quality, and the quality is the point. `VERIFIED`
means two independent sources agreed. `HIGH` means one method answered
cleanly. `PARTIAL` means we found something we do not fully trust. `UNKNOWN`
means we could not tell -- and §37 exists because "could not tell" must never
render as "nobody deployed it".
"""
from __future__ import annotations
from audit.redact import redact

import os
import time

from audit import chains
from intel import deploy_resolution as rs

# The roles §4 says must stay distinct, and what each one means.
#
# Collapsing them into a single "deployer" is what §4 forbids, and the reason
# is a real disagreement rather than a taxonomy: on a factory chain the EOA
# that sent the transaction and the address the explorer calls the contract's
# creator are DIFFERENT ADDRESSES, and both answers are correct to different
# questions. Storing one silently means the card names whichever the code
# happened to prefer.
#
#   INITIATOR       the EOA whose transaction brought the token into being.
#                   The human who pressed go, and what the card names.
#   CREATOR         whoever the chain records as having created the contract.
#                   On a factory launch this is the factory's own deployer.
#   FACTORY         the contract the initiator called, if any. `to == null`
#                   means they deployed it themselves.
#   ECONOMIC        which of the above we are treating as the actor. Always
#                   the initiator today; named so the choice is visible
#                   rather than implied by which field the card reads.
ROLE_DIRECT = "direct_creator"      # the EOA deployed it with no factory
ROLE_VIA_FACTORY = "factory_user"   # the EOA called a factory that deployed it
ROLE_UNCLEAR = "initiator_only"     # we know who sent it and nothing more

# The four quality states §38 asks for. Ordered worst to best so a caller can
# compare them without a lookup table.
UNKNOWN = "unknown"
PARTIAL = "partial"
HIGH = "high"
VERIFIED = "verified"
RANK = {UNKNOWN: 0, PARTIAL: 1, HIGH: 2, VERIFIED: 3}

# How far back to ask for a token's logs. A deployment reaches us within
# minutes of its pool appearing, so the window only has to cover detection
# lag -- and asking for more is what produces the 413 below.
#
# Ethereum is 64 rather than 2000 because its public RPC serves about 96
# blocks of logs and refuses beyond that as an archive request; that is the
# same ceiling `Chain.max_log_lookback` already carries for the sweep, and it
# is read from there rather than repeated here.
LOOKBACK_FALLBACK = 2000

# eth_getLogs answered HTTP 413 on Base for a token whose range held too many
# logs. Narrowing and retrying is cheaper than missing the deployment, and
# halving twice covers every case measured.
NARROW_STEPS = (1.0, 0.25, 0.06)

# A Solana signature page is 1000 entries. If a mint comes back with exactly
# that many, the oldest one in hand is NOT the oldest that exists, and calling
# it the creation transaction would name the wrong wallet with total
# confidence. Measured: a two-minute-old token returned 1000 -- so this is the
# common case on a launch that is going well, not an edge case.
SIG_PAGE = 1000
MAX_SIG_PAGES = 4


class Resolution(dict):
    """What we concluded, and how. A dict so it stores and serialises."""

    @property
    def ok(self) -> bool:
        return bool(self.get("deployer"))


def _out(deployer=None, *, quality=UNKNOWN, via=None, tx=None, ts=None,
         factory=None, reason=None, calls=0, initiator=None, creator=None,
         creator_source=None, role=None, resolution=None) -> Resolution:
    """One resolution. `deployer` is the ECONOMIC actor; the rest is evidence.

    `initiator` defaults to `deployer` because on every route here the
    economic actor IS the initiator -- but they are separate fields so that a
    future route which finds a different economic actor does not have to
    overload one of them to say so.
    """
    return Resolution(deployer=deployer, quality=quality, via=via, tx=tx,
                      deployed_at=ts, factory=factory, reason=reason,
                      calls=calls,
                      initiator=initiator if initiator is not None else deployer,
                      creator=creator, creator_source=creator_source,
                      role=role,
                      # A6: the STATE, beside the sentence. `classify` is the
                      # fallback so a route that has not been taught the
                      # vocabulary still lands in a bucket rather than in a
                      # free-text field nothing can group on.
                      resolution=(resolution or (rs.RESOLVED if deployer
                                                 else rs.classify(reason))),
                      resolution_detail=reason)


async def resolve(client, chain, token: str, *, known_tx: str | None = None,
                  mint_logs: int | None = None) -> Resolution:
    """Name the deployer of `token` on `chain`, or say why not.

    A3's ordering: the EXACT transaction first, a bounded log range second.
    That ordering is the whole fix for resolution expiry. Measured
    2026-09-10 on Base: `eth_getTransactionByHash` answered for a
    transaction 6.7 minutes old, one 60 minutes old and one 360 minutes old,
    in ~240ms each -- a transaction hash does not expire. A log RANGE does:
    the walk-back route is bounded by `max_log_lookback`, which is 64 blocks
    on Ethereum, or 12.8 minutes, against a queue running hours behind. That
    single asymmetry produced NO_DEPLOYER on 33 of 50 enriched candidates.

    `known_tx` is what the creation feed already saw and stored. `mint_logs`
    is how many times the contract minted in that detection window, and it
    decides whether the transaction can be called a CREATION at all:
    measured over 200 Base blocks, genuine new tokens minted 1-2 times while
    established ones minted 45-343, and USDC minted 41. Without that check an
    earlier attempt at this fix would have named whoever triggered a routine
    USDC mint as its deployer, at HIGH confidence.

    Never raises: a provider that refuses is UNKNOWN with a reason, and §37
    forbids reading that as "this token has no deployer".
    """
    ch = chains.get(chain) if isinstance(chain, str) else chain
    if ch is None or not ch.can(chains.DEPLOYER):
        return _out(reason=f"{getattr(ch, 'key', chain)} cannot name deployers",
                    resolution=rs.UNSUPPORTED)
    try:
        if ch.family == "solana":
            return await _solana(client, ch, token)
        if known_tx:
            direct = await _evm_from_tx(client, ch, token, known_tx,
                                        mint_logs)
            # None means the node would not serve the hash. Fall through
            # rather than give up: a stored hash we cannot read is a reason
            # to look the long way round, not a finding about the token.
            if direct is not None:
                return direct
        return await _evm(client, ch, token)
    except Exception as e:                       # noqa: BLE001 - see docstring
        return _out(reason=f"{type(e).__name__}: {redact(e)[:90]}",
                    resolution=rs.classify(str(e)))


# --------------------------------------------------------------------- EVM --

# How many mints in the detection window still reads as a launch rather than
# an established token going about its business. Measured on Base over 200
# blocks: real new tokens 1-2, established ones 45-343, USDC 41. Set at 8 to
# leave room for a launch that mints a team allocation, an LP position and an
# airdrop separately, which is the most legitimate multi-mint shape there is.
CREATION_MAX_MINTS = 8


async def _evm_from_tx(client, ch, token: str, tx_hash: str,
                       mint_logs: int | None):
    """A3's first choice: the transaction we already saw, read by hash.

    Age-independent, and one call. Returns None when the node will not serve
    the hash, so the caller can fall back to the log walk.

    What it can and cannot conclude is the careful part. The sender of the
    transaction that minted supply is the INITIATOR of that mint -- always
    true. That it is the token's DEPLOYER is only true when the mint we saw
    was the token's creation, and the mint count is the only free evidence
    for that. Above the threshold the initiator is still recorded, because it
    is a real fact, and the deployer is left unknown with a state saying why.
    """
    tx = await _rpc(client, ch, "eth_getTransactionByHash", [tx_hash])
    if not tx or not tx.get("from"):
        return None
    eoa = tx["from"].lower()
    to = (tx.get("to") or None)
    to = to.lower() if to else None

    ts, calls = None, 1
    if tx.get("blockNumber"):
        try:
            b = await _rpc(client, ch, "eth_getBlockByNumber",
                           [tx["blockNumber"], False])
            calls += 1
            ts = int((b or {}).get("timestamp") or "0x0", 16) or None
        except Exception:
            pass                       # a missing time is not a bad deployer

    if mint_logs is not None and int(mint_logs) > CREATION_MAX_MINTS:
        # An established token minting. The initiator is real and kept; the
        # deployer is not claimed. This is the case that made an earlier
        # attempt at this shortcut unsafe -- it would have named whoever
        # triggered a routine USDC mint as a deployer.
        return _out(None, quality=UNKNOWN, via="creation_tx", tx=tx_hash,
                    ts=ts, factory=to, calls=calls, initiator=eoa,
                    role=ROLE_UNCLEAR, resolution=rs.NOT_A_CREATION,
                    reason=f"{int(mint_logs)} mints in the detection window; "
                           f"an established token, not a launch")

    return _out(eoa, quality=HIGH, via="creation_tx", tx=tx_hash, ts=ts,
                factory=to, calls=calls, initiator=eoa,
                role=ROLE_DIRECT if to is None else ROLE_VIA_FACTORY,
                resolution=rs.RESOLVED)


TRANSFER_TOPIC = ("0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55"
                  "a4df523b3ef")
ZERO_TOPIC = "0x" + "00" * 32


async def _first_mint(client, ch, token: str, head: int):
    """The token's earliest mint inside the chain's mint-search range.

    Returns (tx_hash, mints_found, calls) or None. Never raises: a node that
    refuses the search -- BNB's answers 403 past its recency limit -- sends
    the caller to the ordinary log walk, and must not be recorded as the
    provider forbidding access, which is a permanent verdict.
    """
    span = getattr(ch, "mint_search_blocks", None)
    if not span:
        return None
    try:
        mints = await _rpc(client, ch, "eth_getLogs", [{
            "address": token, "fromBlock": hex(max(0, head - int(span))),
            "toBlock": "latest", "topics": [TRANSFER_TOPIC, ZERO_TOPIC]}])
    except Exception:                                        # noqa: BLE001
        return None
    if not mints:
        return None
    first = min(mints, key=lambda l: (int(l.get("blockNumber") or "0x0", 16),
                                      int(l.get("logIndex") or "0x0", 16)))
    tx = first.get("transactionHash")
    return (tx, len(mints), 1) if tx else None


async def _evm(client, ch, token: str) -> Resolution:
    """The token's oldest log, then that transaction's sender.

    Corroborated against Blockscout where an instance exists AND answers --
    two sources agreeing is what VERIFIED means, and it is the only thing
    that distinguishes a deployer we are sure of from one we merely read.

    On chains whose RPC serves a mint-filtered search over a wide range
    (`Chain.mint_search_blocks`), that search runs first: a token's mints are
    one or two logs where its full log history is every swap it ever had, so
    the same node reaches back hours further. The mint is then read exactly
    as a creation transaction the feed saw would be, guard included -- more
    than CREATION_MAX_MINTS in range and no deployer is claimed.
    """
    calls = 0
    head = int(await _rpc(client, ch, "eth_blockNumber", []), 16)
    calls += 1

    found = await _first_mint(client, ch, token, head)
    if found:
        tx_hash, mints, spent = found
        calls += spent
        direct = await _evm_from_tx(client, ch, token, tx_hash, mints)
        if direct is not None:
            direct["calls"] = int(direct.get("calls") or 0) + calls
            direct["via"] = "first_mint_search"
            return direct
    elif getattr(ch, "mint_search_blocks", None):
        calls += 1                                  # the search was asked

    span = ch.max_log_lookback or LOOKBACK_FALLBACK

    logs = None
    for factor in NARROW_STEPS:
        width = max(1, int(span * factor))
        try:
            logs = await _rpc(client, ch, "eth_getLogs", [{
                "address": token,
                "fromBlock": hex(max(0, head - width)),
                "toBlock": "latest"}])
            calls += 1
            break
        except Exception as e:
            calls += 1
            # 413 is "that range holds too much", not "no such token". Only
            # a size complaint is worth narrowing for; anything else is real.
            if "413" not in str(e) and "too large" not in str(e).lower():
                raise
    if not logs:
        # The window closed. A3/A6: this is the chain declining to serve
        # history that old, not a statement about the token.
        return _out(reason="no logs in the recent range", calls=calls,
                    resolution=rs.HISTORY_TOO_DEEP)

    oldest = min(logs, key=lambda l: (int(l.get("blockNumber") or "0x0", 16),
                                      int(l.get("logIndex") or "0x0", 16)))
    tx_hash = oldest.get("transactionHash")
    if not tx_hash:
        return _out(reason="log carried no transaction", calls=calls)

    tx = await _rpc(client, ch, "eth_getTransactionByHash", [tx_hash])
    calls += 1
    eoa = (tx or {}).get("from")
    if not eoa:
        return _out(reason="transaction had no sender", calls=calls)
    eoa = eoa.lower()

    # `to` is the contract the EOA called. None means it created a contract
    # directly; an address means a factory stood between them, and knowing
    # which factory is what lets §18 filter launchpad infrastructure without
    # filtering the human who used it.
    factory = ((tx or {}).get("to") or None)
    factory = factory.lower() if factory else None

    ts = None
    blk = oldest.get("blockNumber")
    if blk:
        try:
            b = await _rpc(client, ch, "eth_getBlockByNumber", [blk, False])
            calls += 1
            ts = int((b or {}).get("timestamp") or "0x0", 16) or None
        except Exception:
            pass                                  # a missing time is not a bad deployer

    quality, note = HIGH, None
    creator = None
    second = await _blockscout(client, ch, token)
    creator_source = "blockscout" if second else None
    if not second:
        # v35: the explorer's creator field, from Etherscan V2 where the free
        # plan serves the chain (Ethereum, Robinhood). Corroboration exactly
        # like Blockscout's: it can raise VERIFIED or record a disagreement,
        # never replace what the chain itself said.
        second = await _etherscan_creator(ch, token)
        creator_source = "etherscan" if second else None
    if second:
        calls += 1
        creator = second.lower()
        if creator == eoa:
            quality = VERIFIED
        else:
            # Both are true and they answer different questions: Blockscout
            # names whoever created the contract, which for a factory token is
            # the factory's own deployer, while the RPC route names the EOA
            # that called it. Reporting the disagreement is honest; picking a
            # winner silently is not.
            #
            # §4: the disagreement is now KEPT rather than reduced to a note.
            # It used to be flattened into a `reason` string and the explorer's
            # answer was discarded, so the one case where the two roles are
            # genuinely different addresses was also the case where we threw
            # one of them away.
            quality = PARTIAL
            note = f"explorer names {creator[:10]}…, chain names sender"

    role = (ROLE_VIA_FACTORY if factory else
            ROLE_DIRECT if creator and creator == eoa else
            ROLE_UNCLEAR)

    return _out(eoa, quality=quality, via="rpc_first_log", tx=tx_hash, ts=ts,
                factory=factory, reason=note, calls=calls,
                initiator=eoa, creator=creator,
                creator_source=creator_source if creator else None, role=role)


# The explorer's row for one contract, fetched at most once per token per
# minute however many things ask for it.
#
# Two callers wanted two fields out of ONE response and each fetched it:
# `resolve` below reads `creator_address_hash`, and
# `deploy_intel._confirm_creation` reads `creation_transaction_hash` off the
# identical URL, seconds earlier in the same `assess` call. So every EVM
# creation candidate spent two Blockscout calls to read two fields of the same
# body -- against the provider that refuses about one call in six on Base, and
# whose refusals are the ones that cost a deployer attribution.
#
# In-process and deliberately short. This is a de-duplicator for one pass, not
# a cache: a token's creator never changes, but a row that could not be read a
# minute ago is worth asking about again, and holding a null for longer would
# turn one bad minute into a permanent unknown.
_ROW_TTL = 60.0
_ROW_MAX = 2_000
_rows: dict[tuple, tuple] = {}


async def contract_row(client, ch, token: str) -> dict | None:
    """`/addresses/{token}` from the explorer, or None. Never raises.

    None means "could not read", not "no such contract" -- callers must not
    turn it into a finding. Both fields anybody wants are in the one body.
    """
    if not getattr(ch, "scan", None) or not token:
        return None
    key = (ch.key, str(token).lower())
    hit = _rows.get(key)
    if hit and (time.time() - hit[0]) < _ROW_TTL:
        return hit[1]
    row = None
    try:
        r = await client.get(f"{ch.scan}/addresses/{token}", timeout=12)
        if r.status_code == 200:
            body = r.json()
            row = body if isinstance(body, dict) else None
    except Exception:                                        # noqa: BLE001
        row = None
    if len(_rows) >= _ROW_MAX:
        for k in list(_rows)[: _ROW_MAX // 10]:
            _rows.pop(k, None)
    _rows[key] = (time.time(), row)
    return row


async def _blockscout(client, ch, token: str) -> str | None:
    """Corroboration only. Absent on BNB and Robinhood, null on most of Base."""
    return (await contract_row(client, ch, token) or {}).get(
        "creator_address_hash")


async def _etherscan_creator(ch, token: str) -> str | None:
    """The contract creator from Etherscan V2, or None. Never raises.

    Optional (ETHERSCAN_API_KEY / BSCSCAN_API_KEY), cached as `deployer`
    (stable: a creator never changes), and skipped on chains the free plan
    refuses -- Base and BNB answered "not supported" on 2026-09-18.
    """
    try:
        from providers import etherscan
        key = getattr(ch, "key", None)
        if not key or not etherscan.PROVIDER.configured \
                or not etherscan.supports(key):
            return None
        r = await etherscan.contract_creation(key, [token])
        # PARTIAL carries the contracts it DID read. Asking for one, that
        # means the endpoint had no creation record for it -- so there is
        # nothing in the map and this returns None through the same line.
        # Asking for several, a refusal over a half-filled batch must not
        # discard the half that answered.
        if not (r.ok or r.state == "partial"):
            return None
        return ((r.data or {}).get(token.lower()) or {}).get("creator") or None
    except Exception:                                        # noqa: BLE001
        return None


async def _rpc(client, ch, method: str, params: list):
    # Same host cooldown the Solana path uses -- see `_rpc_park`. An EVM RPC
    # refuses for the same reason and the flood has the same shape.
    _rpc_check(ch.rpc)
    r = await client.post(ch.rpc, json={"jsonrpc": "2.0", "id": 1,
                                        "method": method, "params": params},
                          timeout=20)
    if r.status_code == 413:
        raise RuntimeError("413 payload too large")
    if r.status_code == 429:
        _rpc_park(ch.rpc)
        raise RuntimeError(f"{method}: 429 too many requests")
    r.raise_for_status()
    data = r.json()
    if data.get("error"):
        text = str(data["error"])[:110]
        if "429" in text or "rate limit" in text.lower()                 or "too many requests" in text.lower():
            _rpc_park(ch.rpc)
        raise RuntimeError(f"{method}: {text}")
    return data.get("result")


# ------------------------------------------------------------------ Solana --

SOL_RPC = "https://api.mainnet-beta.solana.com"


def _helius_rpc() -> str | None:
    """The Helius RPC endpoint for the key the bot already holds, or None.

    Read at call time, not import time, so a key set after boot is used --
    the same reason ADMIN_API_TOKEN is read per request.
    """
    key = (os.getenv("HELIUS_API_KEY") or "").strip()
    return f"https://mainnet.helius-rpc.com/?api-key={key}" if key else None


def _solana_endpoints(ch) -> list[tuple[str, str]]:
    """Where a Solana deployer lookup is asked, in order.

    Helius first when a key is configured, the public RPC second. Both answer
    `getSignaturesForAddress` and `getTransaction` identically -- it is the
    same JSON-RPC -- so this changes WHO is asked, never what is concluded.

    Measured before the change, production: the public endpoint's host
    cooldown entered 228 times and skipped 1,594 calls in an hour, and a third
    of every enrichment budget came back PROVIDER_RATE_LIMITED. The public RPC
    rate limits per IP, and Railway's egress IP is shared.
    """
    public = getattr(ch, "rpc", None) or SOL_RPC
    helius = _helius_rpc()
    return ([("helius", helius)] if helius else []) + [("public", public)]


# Which endpoint answered each Solana resolution, so the effect of routing is
# measured rather than assumed. `fallback` counts lookups the public RPC had
# to take over after Helius refused; `over_budget` counts lookups sent to the
# public RPC because this path had spent its Helius allowance for the hour.
SOLANA_RPC_USE = {"helius": 0, "public": 0, "fallback": 0, "over_budget": 0}

# What deployer resolution may spend on Helius in an hour, in calls.
#
# Helius bills in credits and the same key carries the wallet webhooks, the
# scans and /watch -- the features the bot exists for. Deployer resolution is
# the bulkiest caller on Solana, so it gets an allowance rather than the whole
# key: past it, lookups go to the public RPC exactly as they did before Helius
# was added, and nothing else on the key can be starved by a busy launch hour.
# 300 calls is roughly 150 resolutions (a signatures page and a transaction
# each), at most ~216k credits a month -- small beside the key's measured
# 3,249 calls in an hour, which already drew 157 rate-limit refusals (public
# /health, 2026-09-13). Set HELIUS_DEPLOYER_CALLS_PER_HOUR to change it; 0
# turns Helius off for this path.
HELIUS_DEPLOYER_CALLS_PER_HOUR_DEFAULT = 300
_helius_spend = {"hour": 0, "calls": 0}


def _helius_allowance() -> int:
    try:
        return max(0, int(os.getenv("HELIUS_DEPLOYER_CALLS_PER_HOUR",
                                    HELIUS_DEPLOYER_CALLS_PER_HOUR_DEFAULT)))
    except ValueError:
        return HELIUS_DEPLOYER_CALLS_PER_HOUR_DEFAULT


def _helius_spent() -> int:
    hour = int(time.time() // 3600)
    if _helius_spend["hour"] != hour:
        _helius_spend["hour"], _helius_spend["calls"] = hour, 0
    return _helius_spend["calls"]


def _is_helius(url: str) -> bool:
    return "helius-rpc.com" in (url or "")


async def _solana(client, ch, mint: str) -> Resolution:
    """Resolve a Solana deployer on the first endpoint that will answer.

    A refusal (rate limit, provider error) moves to the next endpoint. A real
    answer does not: "history too deep" and "no signatures" are facts about
    the mint, and asking a second provider the same question would only spend
    a call to be told the same thing.
    """
    endpoints = _solana_endpoints(ch)
    last: Exception | None = None
    for i, (name, url) in enumerate(endpoints):
        final = i == len(endpoints) - 1
        if not final and rpc_cooling(url) > 0:
            continue          # parked: ask the next host rather than nobody
        if name == "helius" and not final \
                and _helius_spent() >= _helius_allowance():
            SOLANA_RPC_USE["over_budget"] += 1
            continue          # this hour's allowance is spent
        try:
            out = await _solana_on(client, url, mint)
        except Exception as e:                           # noqa: BLE001
            last = e
            if not final and rs.classify(str(e)) in (rs.RATE_LIMITED,
                                                     rs.PROVIDER_ERROR):
                SOLANA_RPC_USE["fallback"] += 1
                continue
            raise
        SOLANA_RPC_USE[name] += 1
        out["rpc_source"] = name
        return out
    raise last or RuntimeError("no Solana RPC endpoint available")


async def _solana_on(client, rpc: str, mint: str) -> Resolution:
    """The mint's oldest signature is its creation; its fee payer is the human.

    Pages backwards rather than trusting one page. A busy launch returns a
    full page within minutes of existing, and the last entry of a full page is
    not the first thing that ever happened -- it is just the last thing this
    page held. Naming that transaction's payer would be a confident answer
    that is simply the wrong wallet.
    """
    calls = 0
    before = None
    oldest = None
    for _ in range(MAX_SIG_PAGES):
        params = [mint, {"limit": SIG_PAGE}]
        if before:
            params[1]["before"] = before
        sigs = await _sol_rpc(client, rpc, "getSignaturesForAddress", params)
        calls += 1
        if not sigs:
            break
        oldest = sigs[-1]
        if len(sigs) < SIG_PAGE:
            break                                 # this page reached the start
        before = oldest.get("signature")
    else:
        # Ran out of pages with every one full. We do not know the first
        # transaction, so we do not know the deployer -- and §38 says say so.
        return _out(quality=UNKNOWN, calls=calls,
                    reason=f"history deeper than {MAX_SIG_PAGES * SIG_PAGE} "
                           f"signatures; creation not reached")
    if not oldest:
        return _out(reason="mint has no signatures", calls=calls)

    sig = oldest.get("signature")
    tx = await _sol_rpc(client, rpc, "getTransaction",
                        [sig, {"encoding": "jsonParsed",
                               "maxSupportedTransactionVersion": 0}])
    calls += 1
    msg = ((tx or {}).get("transaction") or {}).get("message") or {}
    keys = msg.get("accountKeys") or []
    signers = [k.get("pubkey") for k in keys
               if isinstance(k, dict) and k.get("signer")]
    if not signers:
        return _out(reason="creation transaction named no signer", calls=calls)

    programs = sorted({str(i.get("programId") or i.get("program") or "")
                       for i in (msg.get("instructions") or [])} - {""})

    # SS5: the roles, from the transaction already in hand.
    #
    # The FEE PAYER is `accountKeys[0]` by protocol, not merely the first
    # signer -- and on Solana it is the human, because the user signs the
    # create instruction even for launchpad tokens. That is why the EVM
    # factory problem has no Solana equivalent and why `creator` and
    # `initiator` are the same address here rather than being guessed apart.
    #
    # The MINT AUTHORITY is deliberately NOT read. It is a real and different
    # role -- on a bonding-curve launch it is the curve, not the human --
    # but it costs a `getAccountInfo` per deployment and SS34 asks for cheap
    # collection. It stays UNKNOWN rather than being assumed equal to the
    # payer, which is what SS33 means by never fabricating certainty.
    payer = (keys[0].get("pubkey") if keys and isinstance(keys[0], dict)
             else signers[0])
    out = _out(payer, quality=HIGH, via="oldest_signature", tx=sig,
               ts=oldest.get("blockTime") or (tx or {}).get("blockTime"),
               factory=programs[0] if programs else None, calls=calls,
               initiator=payer, creator=payer,
               creator_source="fee_payer_of_creation_tx",
               role=ROLE_VIA_FACTORY if programs else ROLE_DIRECT)
    # ALL of them, not just the first. `factory` keeps the one address a card
    # prints; launchpad attribution needs the whole set, because the program
    # that identifies the platform is not reliably the first one listed --
    # measured, pump.fun's own program sat beside its fee program and the
    # token program in every transaction read.
    #
    # Free: these came back in the transaction that was already fetched.
    out["programs"] = programs
    return out


def _meter_sol(url: str, method: str, *, ok: bool, t0: float,
               status=None, rate_limited: bool = False) -> None:
    """One row in api_usage per Solana deployer call.

    These were not metered at all: the API usage page could not show the
    public RPC's refusals on this path, and would not have shown a single
    Helius credit spent on it either.
    """
    try:
        from data import usage as _usage
        _usage.record("helius" if _is_helius(url) else "rpc",
                      f"deployer:{method}", chain="solana", ok=ok,
                      latency_ms=int((time.time() - t0) * 1000),
                      status=None if status is None else str(status),
                      rate_limited=rate_limited)
    except Exception:                                        # noqa: BLE001
        pass


async def _sol_rpc(client, url: str, method: str, params: list):
    _rpc_check(url)
    if _is_helius(url):
        _helius_spent()                   # rolls the hour over if it changed
        _helius_spend["calls"] += 1
    t0 = time.time()
    try:
        r = await client.post(url, json={"jsonrpc": "2.0", "id": 1,
                                         "method": method, "params": params},
                              timeout=20)
    except Exception as e:
        _meter_sol(url, method, ok=False, t0=t0, status=type(e).__name__)
        raise
    if r.status_code == 429:
        _meter_sol(url, method, ok=False, t0=t0, status=429, rate_limited=True)
        _rpc_park(url)
        raise RuntimeError(f"{method}: 429 too many requests")
    if r.status_code >= 400:
        _meter_sol(url, method, ok=False, t0=t0, status=r.status_code)
    r.raise_for_status()
    data = r.json()
    body_error = str(data.get("error") or "")
    _meter_sol(url, method, ok=not body_error, t0=t0,
               status=(r.status_code if not body_error else "rpc_error"),
               rate_limited=("429" in body_error
                             or "too many requests" in body_error.lower()))
    if data.get("error"):
        # A node can answer 200 and refuse in the body. Solana's public RPC
        # does exactly this for its per-second limit, so the status code alone
        # misses most of them.
        text = str(data["error"])[:110]
        if "429" in text or "rate limit" in text.lower() \
                or "too many requests" in text.lower():
            _rpc_park(url)
        raise RuntimeError(f"{method}: {text}")
    return data.get("result")


# ------------------------------------------------------- host cooldown ----
#
# A 429 is a statement about the HOST for the next little while, not about
# the token that happened to ask -- and that sentence is lifted from
# `audit/market.py`, which learned it against DexScreener. The same shape
# was here and unguarded.
#
# Measured live 2026-09-11 against production: of 22,442 resolution attempts,
# 7,233 came back PROVIDER_RATE_LIMITED. Every one after the first in a given
# window was a call we already knew would fail, because the refusal before it
# had said so. Worse than the wasted call: each one consumes an enrichment
# slot AND the candidate returns through `retry_due` to consume another, so a
# refusing minute spends the whole budget learning the same fact repeatedly.
#
# Parking the host instead means the slot goes to a candidate on a chain that
# CAN answer, and the RPC gets a moment to recover rather than being leaned
# on harder. The candidate is untouched -- it comes back with the same
# RATE_LIMITED state it would have got, having cost nothing.
#
# Per host, not global: Solana's public RPC refusing says nothing about
# Ethereum's. Deliberately short, for the same reason the DexScreener
# cooldown is -- a per-IP ceiling clears fast, and a long park would starve
# a chain the host would happily have served.
RPC_COOLDOWN_SECONDS = float(os.getenv("DEPLOY_RPC_COOLDOWN", "15"))
_rpc_parked: dict[str, float] = {}
RPC_SKIPPED = {"skipped": 0, "cooldowns": 0}


def _rpc_park(url: str) -> None:
    host = (url or "").split("/")[2] if "//" in (url or "") else str(url)
    if rpc_cooling(url) <= 0:
        RPC_SKIPPED["cooldowns"] += 1
    _rpc_parked[host] = time.time() + RPC_COOLDOWN_SECONDS


def rpc_cooling(url: str) -> float:
    """Seconds left on this host's cooldown, 0 when it is open."""
    host = (url or "").split("/")[2] if "//" in (url or "") else str(url)
    return max(0.0, _rpc_parked.get(host, 0.0) - time.time())


def _rpc_check(url: str) -> None:
    """Refuse locally rather than spend a refusal.

    Raises the same shape a real 429 would, so `rs.classify` reaches
    RATE_LIMITED and the candidate is retried exactly as before -- the only
    difference is that nobody was asked.
    """
    if rpc_cooling(url) > 0:
        RPC_SKIPPED["skipped"] += 1
        raise RuntimeError(
            f"429 rate limited; host cooling for "
            f"{rpc_cooling(url):.0f}s")


def cooling_for_chain(chain) -> float:
    """Seconds left on the cooldown of the host THIS chain's resolver uses.

    `resolve` routes every chain to `ch.rpc` (Solana falling back to the
    public endpoint), so this is the only place that can answer "is this
    candidate's provider refusing right now" without repeating the routing.

    The caller is the worker, which uses it to leave a candidate in the queue
    rather than spend a slot and an attempt learning what the cooldown
    already knows.
    """
    ch = chains.get(chain) if isinstance(chain, str) else chain
    if ch is None:
        return 0.0
    if getattr(ch, "family", None) == "solana":
        # Servable while ANY endpoint is open: a parked public RPC is not a
        # reason to hand back a Solana candidate Helius would answer. Helius
        # past its hourly allowance is not open, whatever its cooldown says.
        waits = [rpc_cooling(url) for name, url in _solana_endpoints(ch)
                 if name != "helius" or _helius_spent() < _helius_allowance()]
        return min(waits) if waits else 0.0
    return rpc_cooling(getattr(ch, "rpc", None) or SOL_RPC)


def rpc_health() -> dict:
    return {"solana_rpc_use": dict(SOLANA_RPC_USE),
            "solana_helius_configured": _helius_rpc() is not None,
            "solana_helius_calls_this_hour": _helius_spent(),
            "solana_helius_allowance_per_hour": _helius_allowance(),
            "cooldown_seconds": RPC_COOLDOWN_SECONDS,
            "calls_skipped": RPC_SKIPPED["skipped"],
            "cooldowns_entered": RPC_SKIPPED["cooldowns"],
            "cooling": {h: round(max(0.0, t - time.time()), 1)
                        for h, t in _rpc_parked.items()
                        if t > time.time()}}

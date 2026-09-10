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

import time

from audit import chains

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
         creator_source=None, role=None) -> Resolution:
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
                      role=role)


async def resolve(client, chain, token: str) -> Resolution:
    """Name the deployer of `token` on `chain`, or say why not.

    Never raises: a provider that refuses is UNKNOWN with a reason, and §37
    forbids reading that as "this token has no deployer".
    """
    ch = chains.get(chain) if isinstance(chain, str) else chain
    if ch is None or not ch.can(chains.DEPLOYER):
        return _out(reason=f"{getattr(ch, 'key', chain)} cannot name deployers")
    try:
        if ch.family == "solana":
            return await _solana(client, ch, token)
        return await _evm(client, ch, token)
    except Exception as e:                       # noqa: BLE001 - see docstring
        return _out(reason=f"{type(e).__name__}: {str(e)[:90]}")


# --------------------------------------------------------------------- EVM --

async def _evm(client, ch, token: str) -> Resolution:
    """The token's oldest log, then that transaction's sender.

    Corroborated against Blockscout where an instance exists AND answers --
    two sources agreeing is what VERIFIED means, and it is the only thing
    that distinguishes a deployer we are sure of from one we merely read.
    """
    calls = 0
    head = int(await _rpc(client, ch, "eth_blockNumber", []), 16)
    calls += 1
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
        return _out(reason="no logs in the recent range", calls=calls)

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
                creator_source="blockscout" if creator else None, role=role)


async def _blockscout(client, ch, token: str) -> str | None:
    """Corroboration only. Absent on BNB and Robinhood, null on most of Base."""
    if not ch.scan:
        return None
    try:
        r = await client.get(f"{ch.scan}/addresses/{token}", timeout=12)
        if r.status_code != 200:
            return None
        return (r.json() or {}).get("creator_address_hash")
    except Exception:
        return None


async def _rpc(client, ch, method: str, params: list):
    r = await client.post(ch.rpc, json={"jsonrpc": "2.0", "id": 1,
                                        "method": method, "params": params},
                          timeout=20)
    if r.status_code == 413:
        raise RuntimeError("413 payload too large")
    r.raise_for_status()
    data = r.json()
    if data.get("error"):
        raise RuntimeError(f"{method}: {str(data['error'])[:110]}")
    return data.get("result")


# ------------------------------------------------------------------ Solana --

SOL_RPC = "https://api.mainnet-beta.solana.com"


async def _solana(client, ch, mint: str) -> Resolution:
    """The mint's oldest signature is its creation; its fee payer is the human.

    Pages backwards rather than trusting one page. A busy launch returns a
    full page within minutes of existing, and the last entry of a full page is
    not the first thing that ever happened -- it is just the last thing this
    page held. Naming that transaction's payer would be a confident answer
    that is simply the wrong wallet.
    """
    rpc = ch.rpc or SOL_RPC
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
    return _out(payer, quality=HIGH, via="oldest_signature", tx=sig,
                ts=oldest.get("blockTime") or (tx or {}).get("blockTime"),
                factory=programs[0] if programs else None, calls=calls,
                initiator=payer, creator=payer,
                creator_source="fee_payer_of_creation_tx",
                role=ROLE_VIA_FACTORY if programs else ROLE_DIRECT)


async def _sol_rpc(client, url: str, method: str, params: list):
    r = await client.post(url, json={"jsonrpc": "2.0", "id": 1,
                                     "method": method, "params": params},
                          timeout=20)
    r.raise_for_status()
    data = r.json()
    if data.get("error"):
        raise RuntimeError(f"{method}: {str(data['error'])[:110]}")
    return data.get("result")

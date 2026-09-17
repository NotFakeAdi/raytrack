"""The five stages, in order, with the expensive ones behind the cheap ones.

§3 is the whole design constraint: roughly fifty-five thousand new pools a
day on Solana alone, and only a handful of them may ever reach an enrichment
call. So the stages narrow hard and early:

    1  DETECT     one feed call per chain per poll        services/deploy_feed
    2  FILTER     free -- the row and what is on record   intel/deploy_filter
    3  RESOLVE    2-5 calls, only for survivors           intel/deployer
    4  ENRICH     wealth, history, funding -- candidates  intel/deploy_funding
    5  SIGNAL     deterministic, no calls                 intel/deploy_score

Stage 2 runs BEFORE stage 3 on purpose, even though the deployer is what most
filters want: liquidity and freshness dismiss the large majority for nothing,
and paying three RPC calls to learn a pool has $40 in it would spend the
budget §36 exists to protect on tokens nobody could trade.

§35's latency rule shapes the rest: the alert must go out on cheap evidence,
and anything slow is deferred rather than waited for. What is deferred is
reported as pending -- never fabricated, and never rendered as absent.
"""
from __future__ import annotations

import os
import time

from audit import chains
from data import deploy_store
from data.models import norm_address
from data.repo import safe
from intel import deploy_resolution
from intel import launchpads
from intel import (deploy_filter, deploy_funding, deploy_history, deploy_score,
                   deployer as deployer_intel)
from services import deploy_settings

# Enrichment ceiling per poll, across all chains. The detector is cheap and
# unbounded; this is the line the expensive half may not cross, so a chain
# going vertical costs the same as a quiet one.
# Raised from 12, and ONLY because the tier gate below made each candidate
# cheaper. Measured live at 4.68 provider calls per enriched candidate, 12
# was already ~56 calls a pass; raising the count without cutting the cost
# would have bought queue throughput with provider load, which §B says not to
# do. With most candidates stopping at Tier 2 the average falls well under
# two, so this spends about the same and serves three times as many.
MAX_ENRICH_PER_POLL = 36

# ------------------------------------------------------------- the tiers --
#
# §B1. What `assess` does is not one cost, it is four, and they were all
# being paid for every candidate that got a slot:
#
#   TIER 1  resolve the deployer        1-5 calls, and the point of the pass
#   TIER 2  stored reputation           0 calls, a local read
#   TIER 3  wallet worth + funding      1-3 calls, the expensive half
#   TIER 4  score and decide            0 calls
#
# Tier 3 is a live portfolio read and a funding trace, and it was running for
# a $40 pool with the same enthusiasm as for an eight-figure wallet. Measured
# live: 4.68 provider calls per enriched candidate against a budget that
# could therefore only afford ten a minute, while 41 a minute arrived.
#
# So Tier 3 is now earned rather than automatic. Nothing is discarded by this
# -- a candidate that does not earn it is still stored, still resolved, still
# scored on what is known, and `deploy_score` already refuses to invent a
# number from too few axes. It simply stops buying an eight-figure answer
# about a wallet that launched a pool with sixty dollars in it.
#
# The floor is deliberately well above `deploy_feed.MIN_LIQ_USD` (1,000),
# which only decides whether a token is tradeable at all.
TIER3_MIN_LIQ_USD = float(os.getenv("DEPLOY_TIER3_MIN_LIQ", "15000"))

# ---------------------------------------------------- is the money real? --
#
# A portfolio total prices every holding at whatever the index says, which is
# not the same as what could be sold.
#
# Live 2026-09-11, a card announced a "$6.4M deployer" behind a token nobody
# could trade. The wallet was read directly afterwards: ONE priced position,
# 100% of the portfolio, $1,243,804 of a token whose entire pool reserve was
# $39,822. The number was arithmetically correct and completely unrealisable,
# and it is exactly the shape a spammer produces -- print a token, hold the
# supply, let an index quote a market cap against a pool with nothing in it.
#
# So concentration is the guard, and majors are exempt because a wallet
# holding only SOL is holding something it can actually sell.
CONCENTRATION_MAX = 0.90
LIQUID_MAJORS = {"SOL", "WSOL", "USDC", "USDT", "ETH", "WETH", "WBTC",
                 "BNB", "WBNB", "DAI", "USDS"}


def wealth_reading(portfolio: dict) -> tuple[float | None, str | None]:
    """(usable worth, caveat). None means we will not call this wealth.

    Refuses rather than discounts. A wallet whose worth is one illiquid bag
    has an unknown net worth, not a smaller one -- guessing a haircut would
    be inventing a number, and "unknown" is a state the cards already print
    honestly.
    """
    if not (portfolio or {}).get("usdKnown"):
        return None, None
    total = float(portfolio.get("usdTotal") or 0)
    if total <= 0:
        return None, None
    positions = portfolio.get("positions") or []
    illiquid = [p for p in positions
                if str(p.get("symbol") or "").upper() not in LIQUID_MAJORS]
    if not illiquid:
        return total, None
    top = max(illiquid, key=lambda p: float(p.get("usd") or 0))
    share = float(top.get("usd") or 0) / total
    if share >= CONCENTRATION_MAX:
        return None, (f"{share * 100:.0f}% of it is one position "
                      f"({top.get('symbol')}), which is a bag rather than a "
                      f"balance")
    return total, None


def earns_deep_enrichment(event: dict, res: dict, *, known_deployer: bool,
                          creation_state: str | None = None) -> tuple[bool, str]:
    """Is this candidate worth a portfolio read and a funding trace? (§B3)

    Returns (yes, why). Every input is free -- a field on the event, or
    something already read from the local store -- so deciding costs nothing
    and the decision itself is what saves the calls.
    """
    from intel import deploy_resolution as _rs
    if creation_state == _rs.CREATION_CONFIRMED:
        return True, "a confirmed token creation"
    if known_deployer:
        # We have an opinion about this wallet already, which is exactly the
        # case where more detail pays: §B3's rich / dormant / repeat deployer.
        return True, "a deployer already on record"
    liq = event.get("liq_usd")
    if liq is not None and float(liq) >= TIER3_MIN_LIQ_USD:
        return True, f"a pool with ${float(liq):,.0f} in it"
    if event.get("kind") in (_rs.FIRST_MINT, _rs.CREATION):
        # A creation candidate with no pool yet cannot be judged on
        # liquidity, and it is the one shape the whole creation feed exists
        # to catch. Cheap to keep: it has no funding trace to run either.
        return True, "a creation candidate with no pool to rank on"
    return False, (f"a pool with "
                   f"{'no liquidity reading' if liq is None else f'${float(liq):,.0f}'}"
                   f" and an unknown deployer")

# A wallet's worth, deployment history and funding do not change between two
# polls a minute apart. Cached by the durable cache's own tiers so a deployer
# that launches three tokens in an hour is read once.
WEALTH_TTL_KIND = "wallet_worth"


def _trigger_for(history: dict, funding: dict | None,
                 worth: float | None, settings: dict) -> str | None:
    """Which of §22's five triggers this deployment is, if any.

    Ordered by §20's priority, and it returns the FIRST match rather than a
    list -- §34 wants one logical alert per sequence, and a deployment that
    is both dormant and funded is one event with two pieces of evidence, not
    two cards.
    """
    t = settings.get("triggers") or {}
    th = settings.get("thresholds") or {}
    rich = worth is not None and worth >= float(th.get("min_wealth") or 0)
    kind = history.get("classification")

    funded = bool(
        funding and funding.get("funder") and not funding.get("is_exchange")
        and (funding.get("usd") or 0) >= float(th.get("min_funding") or 0))

    if t.get("dormant_deploy", True) and kind == deploy_history.DORMANT and rich:
        return "dormant_deploy"
    if t.get("first_deploy", True) and rich and kind in (
            deploy_history.FIRST_VERIFIED, deploy_history.FIRST_OBSERVED):
        return "first_deploy"
    if t.get("funded_deploy", True) and funded:
        return "funded_deploy"
    if t.get("rich_deploy", True) and rich:
        return "rich_deploy"
    return None


@safe(None)
def _stored_scores(chain: str, wallet: str) -> dict | None:
    """Behavioural verdicts we already hold. Reads only -- never computes.

    Shaped like `services/wallet_discovery` reads them, from the `detail`
    JSON rather than a column: `wallet_scores` has no `confidence` column,
    and selecting one there raised inside a @safe wrapper and returned {} --
    which meant an exclusion that could never once have fired.
    """
    from data import engine
    # The column is `score`. Selecting `value` raised OperationalError inside
    # the @safe wrapper, which returned None -- so every bot, MM and
    # arbitrage exclusion would have been skipped, silently, forever. Exactly
    # the shape of the `confidence` bug in the discovery pipeline, and the
    # reason this is driven against a real store rather than a stub.
    rows = engine.query(
        "SELECT kind, score, detail FROM wallet_scores WHERE chain=? AND "
        "wallet=?", (chain, wallet))
    out = {}
    for r in rows:
        detail = engine.decode(r.get("detail")) or {}
        out[r["kind"]] = {"value": r.get("score"),
                          "confidence": detail.get("confidence")}
    return out or None


@safe(None)
def _worth(chain: str, wallet: str) -> float | None:
    """What we ALREADY believe this wallet is worth. No provider call.

    §12 says wealth is not read from the deployment transaction, and this is
    where that is enforced: the number comes from the permanent wallet record
    or it is None, and None means unknown rather than poor.
    """
    from data import engine
    return engine.scalar(
        "SELECT worth_usd AS n FROM wallets WHERE chain=? AND address=?",
        (chain, wallet))


async def _live_worth(client, ch, wallet: str) -> tuple[float | None, int]:
    """Price a deployer we have never seen before. Returns (usd, calls).

    Needed because almost every deployer IS new to us: measured on a live
    pass, 111 deployments produced zero wallets already in the `wallets`
    table, so a wealth axis fed only from the permanent record would be
    permanently None and RICH DEPLOYER could never fire at all. §12 lists
    current holdings as an input to wealth, and this is the only way to have
    them for a wallet nobody has profiled.

    It is the most expensive call in the pipeline, so it runs LAST -- after
    liquidity, freshness, deployer resolution and the behavioural filters
    have already dismissed everything they can. Anything unreadable stays
    None, which the card prints as unknown rather than as zero.
    """
    if not ch or not ch.can(chains.PORTFOLIO):
        return None, 0                    # BNB and Robinhood, permanently
    try:
        if ch.family == "solana":
            # SolanaAdapter takes a HELIUS client, not an httpx one, so the
            # caller has to supply it -- passing the httpx client would fail
            # on the first attribute it reaches for.
            if not hasattr(client, "search_fungible"):
                return None, 0
            from audit.solana import SolanaAdapter
            p = await SolanaAdapter(client).portfolio(wallet)
        else:
            from audit.evm import EvmChain
            p = await EvmChain(client, ch).worth(wallet)
        # `usdTotal` is only a total when `usdKnown` is true. Both adapters
        # otherwise return a FLOOR (`pricedTokensUsd` / `solOnlyUsd`) with
        # usdKnown false, and a floor is not a total -- reading one as wealth
        # is what printed "at least $1.0k" over a wallet holding $9,275. An
        # unknown worth stays None here and prints as unknown on the card.
        # A total is only wealth if it could be realised. See
        # `wealth_reading` for the $6.4M card that could not be.
        usable, caveat = wealth_reading(p or {})
        if caveat:
            print(f"[deploy worth] {wallet[:10]} ${float((p or {}).get('usdTotal') or 0):,.0f} "
                  f"not counted: {caveat}")
        return usable, 1
    except Exception:                                        # noqa: BLE001
        return None, 1


@safe(None)
def _remember_worth(chain: str, wallet: str, usd: float) -> None:
    """Fold a freshly priced deployer into the permanent wallet record.

    So the second deployment by the same wallet costs nothing, and so the
    wallet pages can see a wallet the deployment feed found before anything
    else did. `upsert_wallet` COALESCEs, so this cannot blank a better
    reading taken elsewhere.
    """
    from data import repo
    repo.upsert_wallet(chain, wallet, worth_usd=float(usd),
                       worth_kind="priced")


def launchpad_view(protocol: dict | None) -> dict | None:
    """What a card may say about the launch platform, as flat strings.

    Only an attribution that rests on evidence ABOUT THE CHAIN is printed: the
    creation transaction ran the platform's program (verified), or an index
    that read the chain names it (provider). A venue match is not printed --
    a token trading on a platform's pool was not necessarily born there, and
    routing is not attribution. `audit/` may not import `intel/`, so the card
    receives this dict rather than the registry.
    """
    p = protocol or {}
    conf = p.get("confidence")
    if p.get("protocol") in (None, launchpads.UNKNOWN):
        return None
    if conf == launchpads.CONF_VERIFIED:
        how = "verified on-chain"
    elif conf == launchpads.PROVIDER:
        how = "per data provider"
    else:
        return None
    return {"name": launchpads.display(p["protocol"]), "confidence": how}


def _one_transaction_mint(event: dict) -> bool:
    """Did this contract's whole supply appear in ONE transaction, one block?

    What a creation looks like, from facts the scan already had. Measured
    2026-09-12 against the explorer's own creation record: every confirmed
    creation minted in exactly one transaction in one block. Absent counts
    are not a yes -- a pool-feed row, or one stored before these columns
    existed, has nothing to say here and must not be read as evidence.
    """
    txs, blocks = event.get("mint_txs"), event.get("mint_blocks")
    if not txs or not blocks:
        return False
    return (int(txs) == 1 and int(blocks) == 1
            and int(event.get("mint_logs") or 0)
            <= deployer_intel.CREATION_MAX_MINTS)


async def _confirm_creation(client, ch, event) -> tuple[str | None, int, bool]:
    """Did the transaction we saw actually create this token? (§A1)

    The cheapest trustworthy test in the current provider set. Two others
    were measured and ruled out: `eth_getCode` at a historical block, because
    free RPCs ignore the block and answer with current code, and a receipt's
    `contractAddress`, which is null for every factory deploy.

    A chain with no explorer cannot answer, and says so rather than guessing.
    """
    tx = event.get("first_mint_tx") or event.get("deploy_tx")
    # A decisive verdict already on the row -- proven at detection from the
    # chain's state, or by the explorer on an earlier attempt -- is not asked
    # for again. On a chain with no explorer it is the ONLY verdict there can
    # be: without this, Robinhood's launches never reached the exact-
    # transaction route and 662 a day ended HISTORY_TOO_DEEP (production,
    # 2026-09-15).
    stored = event.get("creation_state")
    if tx and stored in (deploy_resolution.CREATION_CONFIRMED,
                         deploy_resolution.CREATION_REFUTED):
        return stored, 0, True
    if not tx or not ch or not getattr(ch, "scan", None):
        return deploy_resolution.CREATION_UNKNOWN, 0, False
    # `deployer_intel.contract_row` rather than a GET here, and that is the
    # whole of the change: `deployer.resolve` reads `creator_address_hash`
    # off this exact URL moments later, so every EVM creation candidate was
    # fetching one body twice to read one field from each half of it.
    row = await deployer_intel.contract_row(client, ch, event["token"])
    if row is None:
        # The explorer could not be read. That is OUR failure and not a fact
        # about the token, and the third value says so: a caller must never
        # read an unanswered call as "the explorer holds no creation record".
        return deploy_resolution.CREATION_UNKNOWN, 1, False
    got = row.get("creation_transaction_hash")
    return deploy_resolution.confirm_creation(got, tx), 1, True


async def assess(client, event: dict, settings: dict, *,
                 now: int | None = None, helius=None) -> dict:
    """Stages 2-5 for one detected deployment.

    Returns everything needed to store it and, if it qualifies, to render a
    card. Never raises: a deployment that cannot be judged is stored with its
    reason and skipped, which is the difference between a quiet feed and a
    broken one.
    """
    now = int(now or time.time())
    chain = event["chain"]
    ch = chains.get(chain)
    out = {"event": event, "resolution": None, "excluded": None,
           "history": None, "funding": None, "score": None, "trigger": None,
           "worth": None, "calls": 0, "stage": 1}

    # Which launch platform, from the evidence that is FREE -- the provider
    # label read at claim time and the pool's venue. Done first, so a
    # candidate dismissed below still leaves with its platform: those exits
    # returned before the stage-3 call and stored no protocol at all, which is
    # why half the Stonk.fun rows in a live pass had none. Stage 3 repeats
    # this with the creation programs added, and supersedes it.
    out["protocol"] = launchpads.attribute(
        provider_name=event.get("launchpad"),
        venue=event.get("dex") or event.get("venue"))

    # --- stage 2a: free dismissal that needs no deployer -------------------
    cheap = deploy_filter.free_exclusion(event, None, settings)
    if cheap and cheap[0] in (deploy_filter.NOT_TRADEABLE,
                              deploy_filter.STALE):
        out["excluded"] = cheap
        return out

    # --- stage 3: resolve the deployer -------------------------------------
    # A3: the exact transaction the creation feed already saw, before any
    # range query. A tx hash does not expire; a log range does, and that
    # asymmetry is the whole of the resolution-expiry problem.
    # --- A1: establish CREATION before naming a deployer from a mint ------
    #
    # One call, and only for a candidate that survived the free filters. It
    # compares the explorer's own `creation_transaction_hash` with the mint
    # we saw: equal means that mint WAS the creation, different means the
    # token already existed, null means the explorer cannot say (which is
    # every factory-deployed contract, and those are the launches worth
    # finding). Measured 2026-09-11: on Ethereum this refuted 14 of 14 mint
    # events, and on Base 7 of 14 with the rest unresolvable.
    known_tx = event.get("deploy_tx")
    creation = None
    if event.get("kind") in (deploy_resolution.FIRST_MINT,
                             deploy_resolution.CREATION):
        creation, spent, explorer_answered = await _confirm_creation(
            client, ch, event)
        out["calls"] += spent
        out["creation_state"] = creation
        if creation == deploy_resolution.CREATION_REFUTED:
            # An established token minting. Recorded, never enriched further,
            # and explicitly NOT a deployment -- this is the USDC case.
            out["excluded"] = (deploy_filter.ESTABLISHED_TOKEN,
                               "the explorer names a different creation "
                               "transaction; this was a later mint")
            out["resolution"] = {"creation_state": creation}
            return out
        if creation == deploy_resolution.CREATION_CONFIRMED:
            known_tx = event.get("first_mint_tx") or known_tx
        elif (creation == deploy_resolution.CREATION_UNKNOWN
              and explorer_answered and _one_transaction_mint(event)):
            # A6/A3. The explorer ANSWERED and holds no creation record --
            # which is what a factory deploy looks like, and the comment
            # above says those are the launches worth finding. So the mint
            # this scan saw is the only creation evidence there is, and
            # handing it to `resolve` is the narrowest trustworthy route:
            # one transaction, read by hash, age-independent.
            #
            # Without it `resolve` falls back to a log walk bounded by the
            # chain's lookback -- 64 blocks on Ethereum, about 13 minutes --
            # which a row that waited in the queue has usually outlived. That
            # is where NO_DEPLOYER comes from: 23-32 of every 35 enriched
            # candidates on production, measured 2026-09-12.
            #
            # Guarded twice over. The free evidence must say the supply
            # appeared in ONE transaction in one block, and `_evm_from_tx`
            # independently refuses to name a deployer above
            # CREATION_MAX_MINTS -- the guard that stops a routine USDC mint
            # naming whoever triggered it.
            known_tx = event.get("first_mint_tx") or known_tx

    res = await deployer_intel.resolve(
        client, ch, event["token"],
        known_tx=known_tx,
        mint_logs=event.get("mint_logs"))
    res["creation_state"] = creation
    if creation == deploy_resolution.CREATION_CONFIRMED:
        res["creation_tx"] = known_tx

    # Which launch platform, from evidence already in hand. FREE: the
    # creation transaction's programs came back with the resolution, the
    # venue came with the pool event, and the provider's launchpad field
    # rides along on the market blob the feed already read. No call is made
    # for this.
    #
    # `launchpads.attribute` has no parameter for a token's name or symbol,
    # which is §3 enforced by the signature rather than by a comment.
    out["protocol"] = launchpads.attribute(
        programs=res.get("programs") or ([res["factory"]]
                                         if res.get("factory") else []),
        provider_name=event.get("launchpad"),
        venue=event.get("dex") or event.get("venue"))
    out["launchpad_view"] = launchpad_view(out["protocol"])
    out["resolution"] = dict(res)
    out["calls"] += int(res.get("calls") or 0)
    out["stage"] = 3

    gate = deploy_filter.free_exclusion(event, res, settings)
    if gate:
        out["excluded"] = gate
        return out

    deployer = res["deployer"]
    scores = _stored_scores(chain, deployer)
    scored = deploy_filter.scored_exclusion(scores, settings)
    if scored:
        out["excluded"] = scored
        return out

    # --- stage 4: enrich, on a candidate only ------------------------------
    out["stage"] = 4
    deployed_at = event.get("deployed_at") or res.get("deployed_at") or now
    prior = deploy_store.prior_deployments(chain, deployer, before=deployed_at)
    history = deploy_history.classify(
        prior, now,
        dormant_days=int((settings.get("thresholds") or {})
                         .get("dormant_days") or deploy_history.DEFAULT_DORMANT_DAYS),
        coverage_from=deploy_store.coverage_from(chain))
    out["history"] = history

    # --- TIER 3 gate -------------------------------------------------------
    stored_worth = _worth(chain, deployer)
    deep, why_deep = earns_deep_enrichment(
        event, res, known_deployer=stored_worth is not None or bool(prior),
        creation_state=out.get("creation_state"))
    out["tier"] = 3 if deep else 2
    out["tier_reason"] = why_deep
    if not deep:
        # Scored on what is already known. `deploy_score` needs three axes
        # and will decline rather than invent one, so this reads as
        # INSUFFICIENT_EVIDENCE -- which is true, and costs nothing.
        out["worth"] = stored_worth
        out["score"] = deploy_score.score(
            worth_usd=stored_worth, history=history, funding=None,
            token={"liq_usd": event.get("liq_usd"),
                   "fdv_usd": event.get("fdv_usd")},
            automation=None)
        out["trigger"] = _trigger_for(history, None, stored_worth, settings)
        out["stage"] = 5
        return out

    worth = stored_worth
    if worth is None:
        # Never profiled. Price it live -- see `_live_worth` for why this is
        # not optional. Solana needs the Helius client rather than the httpx
        # one, so it is skipped when the caller did not supply it.
        live, spent = await _live_worth(
            helius if (ch and ch.family == "solana") else client, ch, deployer)
        out["calls"] += spent
        if live is not None:
            worth = live
            # Fold it into the permanent record so the next deployment by
            # this wallet costs nothing, and so the wallet pages can see it.
            _remember_worth(chain, deployer, live)
    out["worth"] = worth

    # Funding is the most expensive read and the only one that is skipped on
    # a chain that cannot serve it. A deployment that already qualifies on
    # dormancy does not need it to fire -- §35 says defer rather than wait.
    funding = None
    if ch and ch.can(chains.WALLET_HISTORY):
        funding = await deploy_funding.trace(client, ch, deployer,
                                             before_ts=deployed_at)
        out["calls"] += int(funding.get("calls") or 0)
        if funding.get("funder"):
            fw = _worth(chain, funding["funder"])
            funding["funder_worth"] = fw
            funding["usd"] = funding.get("usd")
        out["funding"] = funding

    # --- stage 5: the deterministic signal ---------------------------------
    out["stage"] = 5
    automation = None
    if scores and (scores.get("bot") or {}).get("value") is not None:
        automation = float(scores["bot"]["value"])
    out["score"] = deploy_score.score(
        worth_usd=worth, history=history, funding=funding,
        token={"liq_usd": event.get("liq_usd"), "fdv_usd": event.get("fdv_usd")},
        automation=automation)
    out["trigger"] = _trigger_for(history, funding, worth, settings)
    return out


def trigger_for(assessment: dict, settings: dict) -> str | None:
    """Re-name the trigger for ONE chat, from an assessment already made.

    §4/§6. `assess` runs once per deployment under `_widest` -- the union of
    every listening chat's triggers -- and stamps a single `trigger` on the
    result. That is the right way to spend the provider calls and the wrong
    way to decide what a room gets: `_trigger_for` returns the FIRST match in
    priority order, so a launch that is both dormant and rich is stamped
    `dormant_deploy`, and a chat that turned dormant off but left rich on was
    told TRIGGER_DISABLED for a card it had asked for.

    Cheap: pure arithmetic over what enrichment already resolved, no provider
    call, no re-assessment. Only the naming is per chat.
    """
    a = assessment or {}
    return _trigger_for(a.get("history") or {}, a.get("funding"),
                        a.get("worth"), settings or {})


def qualifies(assessment: dict, settings: dict) -> tuple[bool, str | None]:
    """Does this reach the bar this chat set? Returns (yes, why-not).

    Kept separate from `assess` so the same assessment can be judged against
    several chats' settings without being recomputed -- the enrichment is the
    expensive part and it does not depend on whose floor it is being measured
    against.
    """
    if assessment.get("excluded"):
        return False, f"excluded: {assessment['excluded'][0]}"
    # Enriched, but not actionable yet. The creation scan finds tokens before
    # they have a pool; that is worth knowing and worth recording, and it is
    # not worth a card, because nobody can act on a token nobody can buy.
    # The row keeps its deployer and will alert if a pool follows.
    if deploy_filter.awaiting_pool(assessment.get("event") or {}):
        return False, "detected before it has a pool; nothing to act on yet"
    trigger = assessment.get("trigger")
    if not trigger:
        return False, "no configured trigger matched"
    sc = assessment.get("score") or {}
    if sc.get("value") is None:
        # §19's refusal, honoured: too few axes is "we cannot say", and a
        # card that cannot show a score should not lead with one.
        return False, sc.get("reason") or "not enough evidence to score"
    floor = float((settings.get("thresholds") or {}).get("min_score") or 0)
    if float(sc["value"]) < floor:
        return False, f"score {sc['value']:.0f} below the {floor:.0f} floor"
    return True, None


# ---------------------------------------------------------------- priority --

@safe({})
def priority_stats(event: dict, deployer: str | None = None) -> dict:
    """What we already know about this candidate, for free (§22).

    Local reads only -- `wallets`, `deployments`, `funding_edges`. Nothing
    here calls a provider, which is what lets the worker rank three hundred
    candidates before deciding which twelve to spend calls on.

    `deployer` is optional: the mint feed knows the creating transaction and
    can name the sender cheaply, while the pool feed usually cannot. An
    unknown deployer produces a thinner score, not a wrong one -- the fields
    it could not read come back absent and `intel.deploy_priority` reports
    them rather than scoring them as zero.
    """
    from data import deploy_store, engine
    chain = event.get("chain")
    out = {
        "liq_usd": event.get("liq_usd"),
        "age_seconds": None,
        "deployer_known": False,
        "deployer_worth": None,
        "prior_deploys": None,
        "days_since_last_deploy": None,
        "best_prior_roi": None,
        "funding_gap_seconds": None,
        "funding_usd": None,
        # Part 33: what kind of launch, both free on the event. Read BEFORE
        # the early return below, because a pool with no deployer yet is
        # exactly the row these two exist to rank.
        "launchpad": None,
        "creation_state": event.get("creation_state"),
    }
    if event.get("dex"):
        lp = launchpads.attribute(venue=event.get("dex"))
        if lp.get("protocol") not in (None, launchpads.UNKNOWN):
            out["launchpad"] = lp["protocol"]
    ts = event.get("deployed_at") or event.get("detected_at")
    if ts:
        out["age_seconds"] = max(0, int(time.time()) - int(ts))
    if not deployer or not chain:
        return out

    addr = norm_address(chain, deployer)
    w = engine.one("SELECT worth_usd, discovery_value, observed_capital "
                   "FROM wallets WHERE chain=? AND address=?",
                   (chain, addr)) or {}
    if w:
        out["deployer_known"] = True
        out["deployer_worth"] = w.get("worth_usd") or w.get("observed_capital")

    prior = deploy_store.prior_deployments(chain, addr, before=ts, limit=50)
    out["prior_deploys"] = len(prior)
    if prior:
        last = prior[0].get("deployed_at")
        if last and ts:
            out["days_since_last_deploy"] = round((int(ts) - int(last)) / 86400.0, 1)
        # What their previous launches did, from alerts already measured.
        # A LEFT JOIN over at most fifty tokens, not a per-row read.
        toks = [r["token"] for r in prior if r.get("token")][:50]
        if toks:
            marks = ",".join("?" for _ in toks)
            best = engine.scalar(
                f"SELECT MAX(peak_roi_pct) AS n FROM alerts "
                f"WHERE chain=? AND token IN ({marks})", (chain, *toks))
            out["best_prior_roi"] = best

    edge = engine.one(
        "SELECT usd, ts FROM funding_edges WHERE chain=? AND dst=? "
        "AND COALESCE(is_exchange,0)=0 ORDER BY ts DESC LIMIT 1",
        (chain, addr)) or {}
    if edge.get("ts") and ts:
        gap = int(ts) - int(edge["ts"])
        if gap >= 0:
            out["funding_gap_seconds"] = gap
            out["funding_usd"] = edge.get("usd")
    return out

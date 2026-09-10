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

import time

from audit import chains
from data import deploy_store
from data.models import norm_address
from data.repo import safe
from intel import (deploy_filter, deploy_funding, deploy_history, deploy_score,
                   deployer as deployer_intel)
from services import deploy_settings

# Enrichment ceiling per poll, across all chains. The detector is cheap and
# unbounded; this is the line the expensive half may not cross, so a chain
# going vertical costs the same as a quiet one.
MAX_ENRICH_PER_POLL = 12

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
        if not (p or {}).get("usdKnown"):
            return None, 1
        return (p or {}).get("usdTotal"), 1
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
    res = await deployer_intel.resolve(
        client, ch, event["token"],
        known_tx=event.get("deploy_tx"),
        mint_logs=event.get("mint_logs"))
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

    worth = _worth(chain, deployer)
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
    }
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

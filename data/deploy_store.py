"""Durable storage for deployment intelligence (§6, §32, §33).

Additive like the rest of `data/`: every writer is wrapped, nothing here is
awaited by anything that decides an alert, and deleting the tables leaves the
bot working. The deployment worker treats a storage failure as a storage
failure -- it still sends the card.

The thing this file exists to guarantee is §6's list of questions:

    Has this wallet ever deployed?  When?  How many times?  What did it
    deploy?  Was it rich?  Who funded it?  Was that funding from a CEX?

None of those are answerable from watchlist state, and all of them are
answerable from `deployments` joined to what the wallet tables already hold.
That is why the boring deployments are stored too -- §7's first-ever check is
only as good as the record of launches nobody alerted on.

**Unwatching a token does not touch any of this** (§32). There is no DELETE
in this module at all, which is the structural version of that promise.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import norm_address, safe

_now = engine.now


# The lifecycle §24 asks for. A deployment moves forward through these and
# never backwards -- `_advance` enforces that, because the bug it prevents is
# silent: a second feed re-detecting an already-enriched token would otherwise
# reset it to RAW and it would be enriched again, or worse, alerted again.
RAW, QUEUED, ENRICHED, ALERTED, FILTERED, FAILED, STALE = (
    "RAW", "QUEUED", "ENRICHED", "ALERTED", "FILTERED", "FAILED", "STALE")
STATUS_RANK = {RAW: 0, QUEUED: 1, FAILED: 1, STALE: 1, ENRICHED: 2,
               FILTERED: 2, ALERTED: 3}

# ---------------------------------------------------------------- fairness

# A queued candidate gains priority as it waits, so a stream of newer arrivals
# cannot hold it under forever. Measured live before this existed: collection
# ~200/pass against a budget of 12, backlog 2,250 and climbing -- so anything
# below the top twelve scores was never going to be reached.
#
# Capped, and deliberately below the weight of a known rich deployer, because
# §1A says age must not completely override meaningful priority. An hour of
# waiting is worth about as much as a decent liquidity reading; it is never
# worth as much as "this wallet is worth $8M".
AGE_FULL_BONUS = 25.0
AGE_FULL_AFTER = 6 * 3600

# Stop enriching a candidate this long after it was detected. It stays in the
# table -- §1C is explicit that raw evidence is never deleted -- but it leaves
# the queue, which is what stops `waiting` growing without bound. A deployment
# nobody could afford to examine within a day is still a permanent record of
# "this wallet deployed on this date", which is what the history is for.
STALE_AFTER = 24 * 3600

#: Exclusions a reader may choose to look past, because they are a verdict
#: about WHEN the feed saw a token rather than about the token.
#:
#: `sweep_free_rejections` marks everything past the worker's freshness
#: window STALE -- correct for the deployment ALERT path, which exists to
#: announce launches while they are live. It is wrong for the radar, whose
#: whole premise is a thirty-day window: reading `excluded IS NULL` there
#: meant a launch was banned from a month-long universe for being two
#: hours old.
#:
#: ESTABLISHED_TOKEN and NOT_TRADEABLE are deliberately NOT here. "This
#: was never a launch" and "there is nothing to buy" do not become untrue
#: with time, and `sweep_free_rejections`' own comment explains why the
#: second is never swept in the first place.
SOFT_EXCLUSIONS = ("STALE",)

# Retry spacing for a candidate whose enrichment failed. Exponential on the
# attempt count so a provider having a bad hour is not hammered.
RETRY_BASE = 900
RETRY_MAX = 6 * 3600

# Slots reserved for the OLDEST waiting candidates regardless of score. The
# aging bonus alone is a soft guarantee; this is the hard one, and §1B asks
# for a robust mechanism rather than a hopeful formula.
OLDEST_RESERVE = 2

# ---------------------------------------------------------------- urgency
#
# A4. Some candidates stop being resolvable; most do not. A deployment whose
# chain will refuse the lookup in four minutes is worth claiming ahead of an
# equally good one that will still be resolvable in an hour -- and worth
# NOTHING extra once that window has already closed, because spending a slot
# on it buys a failure.
#
# Slots reserved for candidates about to expire, taken from the ranked share
# and never from the oldest reserve: A4 is explicit that urgency must not
# starve old candidates, so the fairness guarantee is untouched by design
# rather than by tuning.
EXPIRING_RESERVE = 3

# How close to the deadline counts as expiring. Generous, because a claimed
# candidate still has to make its calls.
EXPIRING_WITHIN = 600


def effective_priority(row: dict, now: int | None = None) -> float:
    """Stored priority plus what waiting has earned it.

    Pure arithmetic on a row, so the ordering can be tested without a database
    and so the same number can be shown in diagnostics.
    """
    now = int(now or _now())
    base = float(row.get("priority") or 0.0)
    seen = row.get("detected_at") or now
    waited = max(0, now - int(seen))
    bonus = AGE_FULL_BONUS * min(1.0, waited / float(AGE_FULL_AFTER))
    return base + bonus + _urgency(row, now)


def _urgency(row: dict, now: int) -> float:
    """Extra weight for a candidate whose resolution window is closing.

    Zero once the window has already shut: an expired candidate cannot be
    rescued by ranking it higher, and spending a slot on one buys a failure
    instead of a deployer. It is worth exactly nothing extra, which is what
    stops "expiring" quietly becoming "expired and still hogging the queue".
    """
    by = row.get("resolve_by")
    if not by:
        return 0.0
    left = int(by) - now
    if left <= 0 or left > EXPIRING_WITHIN:
        return 0.0
    # Linear inside the window, capped below the aging bonus so urgency
    # tilts the ranking without overturning it.
    return round(AGE_FULL_BONUS * 0.8 * (1.0 - left / float(EXPIRING_WITHIN)), 2)


def expiring(row: dict, now: int | None = None) -> bool:
    now = int(now or _now())
    by = row.get("resolve_by")
    return bool(by) and 0 < (int(by) - now) <= EXPIRING_WITHIN


def expired(row: dict, now: int | None = None) -> bool:
    now = int(now or _now())
    by = row.get("resolve_by")
    return bool(by) and (int(by) - now) <= 0


def retry_due(row: dict, now: int | None = None) -> int:
    """When this row may be attempted again. Exponential, bounded."""
    now = int(now or _now())
    attempts = int(row.get("attempts") or 0)
    last = int(row.get("last_attempt") or 0)
    if not attempts or not last:
        return 0
    wait = min(RETRY_MAX, RETRY_BASE * (2 ** (attempts - 1)))
    return last + wait


def _status_of(stage: int | None, excluded=None) -> str:
    """The status a row deserves from what we know about it.

    Derives rather than defaults, so rows written before the column existed
    get a truthful status from their `stage` instead of all being relabelled
    RAW by the migration.
    """
    if excluded:
        return FILTERED
    if (stage or 1) >= 3:
        return ENRICHED
    if (stage or 1) >= 2:
        return QUEUED
    return RAW


# Columns where the FIRST value seen is the true one and a later arrival must
# not overwrite it. §A2: `first_mint_tx` records the first mint we ever saw,
# and a second mint rewriting it would make the evidence field track the
# newest mint -- which is exactly the thing it exists to be distinguished
# from.
#: Columns where the FIRST sighting wins and a later poll cannot replace it.
#:
#: `venue` JOINED THIS LIST AND IT WAS THE WHOLE RADAR. The usual rule
#: here is "a new value wins", which for a venue means the most recent
#: pool the feed saw -- so a Pump.fun token that graduated onto Raydium
#: had `pump-fun` overwritten with `raydium`, and one column was being
#: asked to hold two different facts.
#:
#: Measured on production the day the source gate shipped: 740 tokens
#: seen, 0 admitted, 480 refused for NO_PUMPFUN_ORIGIN and 163 for
#: NO_RAYDIUM_POOL. The gate wanted both halves and the column could only
#: ever show one -- a token read as born-on-the-curve-but-never-graduated
#: or as on-Raydium-from-nowhere, with the intersection permanently empty.
#:
#: So the two facts live in two places now, which is what they always
#: were: `deployments.venue` is WHERE IT WAS BORN and never changes;
#: `dex_pools.venue` is WHERE IT TRADES NOW and is rewritten freely.
_KEEP_EARLIEST = ("first_mint_tx", "first_mint_block", "first_mint_at",
                  "venue")


@safe(False)
def set_socials(chain: str, token: str, market: dict | None) -> bool:
    """Record a token's links from a market read that SUCCEEDED.

    Call this only with the result of a read that returned -- never with
    `None` for a lookup that failed. The whole value of `socials_at` is
    that it means "looked, on this date"; stamping it after a timeout
    would record a failure as the finding that this token has no X
    account, which is the one mistake this column exists to prevent.

    The three URLs are written AS FOUND, including to NULL. That is not
    the usual COALESCE-keep used everywhere else in this module, and
    the difference is deliberate: a project that deleted its Telegram
    should stop showing one, and because the stamp proves the read
    happened, a NULL written here is evidence rather than absence.

    Returns False for a row that is not on `deployments` -- nothing is
    inserted. A token the radar has never seen gains nothing from a
    half-built row, and `record_deployment` is the only writer allowed
    to create one.
    """
    if not isinstance(market, dict):
        return False
    chain = (chain or "").strip().lower()
    token = norm_address(chain, (token or "").strip())
    if not chain or not token:
        return False
    row = engine.one(
        "SELECT id FROM deployments WHERE chain=? AND token=?", (chain, token))
    if not row:
        return False
    def _url(v):
        v = (v or "").strip() if isinstance(v, str) else None
        return v[:300] if v else None
    engine.execute(
        "UPDATE deployments SET website=?, twitter=?, telegram=?, "
        "socials_at=? WHERE id=?",
        (_url(market.get("website")), _url(market.get("twitter")),
         _url(market.get("telegram")), int(time.time()), int(row["id"])),
        write=True)
    return True


@safe(None)
def record_deployment(event: dict, resolution: dict | None = None,
                      *, excluded: tuple[str, str] | None = None,
                      stage: int = 1, priority: float | None = None,
                      priority_why=None, status: str | None = None,
                      protocol: dict | None = None) -> int | None:
    """Store one deployment. Idempotent on (chain, token), and MERGING.

    Two feeds see the same launch -- the chain-wide mint scan and the pool
    feed -- and §38 wants one canonical record, not two rows and not a row
    that flips between their answers. Three rules make that work, and each
    one is a bug that was there before it:

    **`deployed_at` takes the EARLIEST, not the first writer.** COALESCE keeps
    whichever feed happened to arrive first with a value. The mint scan
    detects a token before it has a pool and stores no timestamp yet; the pool
    feed then arrives with the POOL's creation time, and COALESCE would stamp
    that on the row as the deployment time. §41 Case B says the deployment
    time must survive a pool created ten minutes later, so this takes the
    minimum of the two.

    **`stage` and `status` only go forward.** Both were plain assignments, and
    `stage` is never NULL, so a later stage-1 detection of an
    already-enriched token reset it to 1 -- putting it back in the enrichment
    queue and making it eligible to alert twice.

    **`source` is remembered, not replaced.** `first_source` records which
    feed saw it first (the interesting fact: "we knew before it had a pool"),
    and `sources` accumulates every feed that has seen it.
    """
    chain = event.get("chain")
    token = event.get("token")
    if not chain or not token:
        return None
    # One spelling per token, per chain (.197). Both feeds write here -- the
    # pool feed from GeckoTerminal and the mint scanner from an RPC log -- and
    # they hand back EVM addresses in different casings, so the merge that
    # this whole function exists to perform was silently creating two rows for
    # one token. Solana is untouched: norm_address folds only the chains that
    # may be folded.
    token = norm_address(chain, token)
    res = resolution or {}
    src = event.get("source")

    prior = engine.one(
        "SELECT id, stage, status, deployed_at, sources, excluded, pool, "
        "liq_usd, mint_windows, first_mint_tx, kind, creation_state, "
        "protocol, protocol_confidence "
        "FROM deployments WHERE chain=? AND token=?", (chain, token))

    # --- the three merge rules -------------------------------------------
    incoming_ts = event.get("deployed_at") or res.get("deployed_at")
    old_ts = (prior or {}).get("deployed_at")
    deployed_at = min([t for t in (incoming_ts, old_ts) if t], default=None)

    stage = max(int(stage or 1), int((prior or {}).get("stage") or 1))
    want = status or _status_of(stage, excluded)
    old_status = (prior or {}).get("status") or _status_of(
        (prior or {}).get("stage"), (prior or {}).get("excluded"))
    if prior and STATUS_RANK.get(old_status, 0) > STATUS_RANK.get(want, 0):
        want = old_status

    # The ONE deliberate exception to forward-only status: a pool arriving for
    # a token that did not have one.
    #
    # The mint scan finds a token before it is tradeable. It is enriched, its
    # deployer is resolved, and the disposition is AWAITING_POOL -- correct,
    # because nobody can act on a token nobody can buy. The row is then marked
    # ENRICHED, and ENRICHED rows are not claimable, so when the pool feed
    # brought the pool ten minutes later NOTHING looked at the candidate
    # again. `qualifies` says "the row keeps its deployer and will alert if a
    # pool follows"; it could not. Every AWAITING_POOL candidate was a
    # permanent dead end, which is the whole §1 case for watching creations.
    #
    # Keyed on the data rather than on the disposition string: an enriched row
    # with no pool IS the awaiting-pool case, and `data/` should not have to
    # know how `intel/` spells its verdicts.
    requeue = bool(
        prior and old_status in (ENRICHED, FILTERED)
        and not (prior.get("pool") or prior.get("liq_usd"))
        and (event.get("pool") or event.get("liq_usd")))
    if requeue:
        want = RAW

    seen = engine.decode((prior or {}).get("sources")) or []
    if src and src not in seen:
        seen.append(src)

    # §A2/§A3. A mint event for a token we have ALREADY seen mint is proof
    # the earlier one was not a creation: launching happens once, minting
    # does not. Counted here because it is free -- a column, not a call --
    # and it is the only discriminator that works on chains with no explorer.
    from intel import deploy_resolution as _rs
    # A stored launchpad verdict is never DOWNGRADED. The protocol columns
    # merged "the new value wins", so a re-claimed row whose resolution failed
    # -- no programs, but a provider label -- replaced a VERIFIED verdict with
    # a PROVIDER one, and a re-poll carrying only the venue would replace
    # either with WEAK. Evidence does not get weaker by being asked about
    # again. The one exception is a REFINEMENT: a front end (Stonk.fun) named
    # on top of the infrastructure the stored verdict already is (LaunchLab)
    # is more specific, not less sure.
    if protocol and prior and prior.get("protocol"):
        from intel import launchpads as _lp
        rank = _lp.CONFIDENCE_RANK
        weaker = (rank.get(protocol.get("confidence"), 0)
                  < rank.get(prior.get("protocol_confidence"), 0))
        refines = protocol.get("infrastructure") == prior.get("protocol")
        if weaker and not refines:
            protocol = None

    is_mint = event.get("kind") == _rs.FIRST_MINT
    mint_windows = (prior or {}).get("mint_windows") or 0
    if is_mint:
        # Same window re-delivering the same event must not inflate this, so
        # it counts a window only when the TRANSACTION differs from the one
        # already on record.
        seen_tx = (prior or {}).get("first_mint_tx")
        if not prior or (seen_tx and seen_tx != event.get("deploy_tx")):
            mint_windows = int(mint_windows) + 1
        elif not seen_tx:
            mint_windows = max(1, int(mint_windows))

    cols = ("pool", "symbol", "name", "deployer", "deploy_tx",
            "source", "kind", "deployer_via", "quality", "factory",
            "fdv_usd", "liq_usd", "vol24h_usd", "change24h_pct",
            "excluded", "exclude_detail",
            "initiator", "creator", "creator_source", "deployer_role",
            # A2: detection-time facts. Every one of these is free from the
            # source that found the deployment, and every one was previously
            # discarded on the way to the table -- so a candidate whose log
            # window had closed had nothing to fall back on.
            "deploy_block", "mint_to", "mint_logs", "mint_txs",
            "mint_blocks",
            # A6: why the deployer is or is not known, as a state.
            "resolution", "resolution_detail", "resolve_by",
            "first_mint_tx", "first_mint_block", "first_mint_at",
            "creation_state", "creation_tx",
            # Which launch platform, and on what grounds. Four columns
            # because "pump.fun" and "pump.fun, because the creation
            # transaction ran their program" are different claims.
            "protocol", "protocol_confidence", "protocol_method",
            "protocol_evidence",
            # §C2: the venue and the provider's raw label, kept as found.
            "venue", "launchpad_label")
    vals = [
        event.get("pool"), event.get("symbol"), event.get("name"),
        norm_address(chain, res.get("deployer")) if res.get("deployer") else None,
        # §A2: a MINT does not get to claim `deploy_tx`. That column means
        # "the transaction that created this token", and an unconfirmed mint
        # is not that -- it goes to `first_mint_tx` and is promoted here only
        # once creation is established. A resolver that DID establish it
        # passes `res["tx"]`.
        res.get("tx") or (None if is_mint else event.get("deploy_tx")),
        src, event.get("kind"),
        res.get("via"),
        # NULL rather than "unknown" when nothing was resolved, so COALESCE
        # leaves an earlier good verdict alone. Writing the literal string
        # made a failed re-read overwrite `high` with `unknown` -- a provider
        # having a bad minute silently downgrading a deployer we had already
        # confirmed, which is the "a failed lookup is not a finding" rule
        # losing to a default value.
        (res.get("quality") if res.get("deployer") else None),
        res.get("factory"),
        event.get("fdv_usd"), event.get("liq_usd"),
        # Same order as `cols`, and the COALESCE below is what makes a
        # later poll that carried no volume leave the number we had.
        event.get("vol24h_usd"), event.get("change24h_pct"),
        excluded[0] if excluded else None,
        excluded[1] if excluded else None,
        # §4: the roles that were collapsed into one "deployer".
        norm_address(chain, res.get("initiator")) if res.get("initiator") else None,
        norm_address(chain, res.get("creator")) if res.get("creator") else None,
        res.get("creator_source"),
        res.get("role"),
        event.get("block"), event.get("mint_to"), event.get("mint_logs"),
        event.get("mint_txs"), event.get("mint_blocks"),
        res.get("resolution"), res.get("resolution_detail"),
        event.get("resolve_by"),
        # §A2: the mint stays as evidence in its OWN fields. It must never
        # overwrite `deploy_tx`/`creator`/`deployer`, which are claims about
        # creation, unless creation was actually established.
        event.get("deploy_tx") if is_mint else None,
        event.get("block") if is_mint else None,
        event.get("deployed_at") if is_mint else None,
        res.get("creation_state"), res.get("creation_tx"),
        # NULL when nothing established it. Never a guess from the token's
        # own name -- `launchpads.attribute` has no parameter for one.
        (protocol or {}).get("protocol") if (protocol or {}).get(
            "protocol") not in (None, "unknown") else None,
        (protocol or {}).get("confidence"),
        (protocol or {}).get("method"),
        (protocol or {}).get("evidence"),
        event.get("dex") or event.get("venue"),
        event.get("launchpad"),
    ]
    # The usual rule -- a new value wins, a stored value survives a NULL.
    sets = ", ".join(f"{c}=COALESCE(excluded.{c}, deployments.{c})"
                     for c in cols if c not in _KEEP_EARLIEST)
    # ...with the argument order REVERSED for the first-mint evidence, so the
    # stored value wins and the earliest sighting is what stays.
    sets += ", " + ", ".join(
        f"{c}=COALESCE(deployments.{c}, excluded.{c})" for c in _KEEP_EARLIEST)
    # These four are decided above and assigned outright: COALESCE would
    # defeat the merge rules, which is exactly how the bugs above happened.
    sets += (", deployed_at=excluded.deployed_at, stage=excluded.stage, "
             "status=excluded.status, sources=excluded.sources")
    if is_mint:
        sets += ", mint_windows=excluded.mint_windows"
    if priority is not None:
        sets += ", priority=excluded.priority, priority_why=excluded.priority_why"
    if requeue:
        # A fresh question, not a retry of a failure -- so the attempt count
        # that got it enriched the first time must not count against the
        # `max_attempts` budget for the second look.
        sets += ", attempts=0, last_attempt=NULL, last_error=NULL"

    engine.execute(
        f"INSERT INTO deployments(chain,token,{','.join(cols)},deployed_at,"
        f"stage,status,sources,first_source,priority,priority_why,"
        f"mint_windows,detected_at) "
        f"VALUES(?,?,{','.join('?' * len(cols))},?,?,?,?,?,?,?,?,?) "
        f"ON CONFLICT (chain,token) DO UPDATE SET {sets}",
        (chain, token, *vals, deployed_at, stage, want,
         engine.encode(seen), src, priority, engine.encode(priority_why),
         mint_windows or None,
         event.get("detected_at") or _now()), write=True)
    _note_pool_venue(chain, token, event)
    row = engine.one("SELECT id FROM deployments WHERE chain=? AND token=?",
                     (chain, token))
    return (row or {}).get("id")


@safe(False)
def _note_pool_venue(chain: str, token: str, event: dict) -> bool:
    """Record where this token trades now, from the pool just seen.

    THE RULE LIVES IN `repo.note_pool_venue`, not here. Two callers need
    it -- this feed and every market read -- and the one-way graduation
    rule is subtle enough that a second copy would drift within a month.
    This one only knows how to find the venue on a deployment event.
    """
    from . import repo as _repo
    return _repo.note_pool_venue(
        chain, token, event.get("dex") or event.get("venue"))


@safe(0)
def retire_stale(now: int | None = None, limit: int = 500) -> int:
    """Move candidates nobody could afford to examine out of the QUEUE.

    Not out of the table. §1C: raw deployment evidence is never deleted, and a
    STALE row is still "this wallet deployed this token on this date" -- which
    is the input to every later first-ever and dormancy verdict. What it stops
    is `waiting` growing without limit, which it was: 2,250 and climbing when
    this was written, against a budget that can spend 12 a minute.
    """
    now = int(now or _now())
    cutoff = now - STALE_AFTER
    rows = engine.query(
        "SELECT id FROM deployments "
        "WHERE (status IN ('RAW','QUEUED','FAILED') OR status IS NULL) "
        "AND detected_at < ? LIMIT ?", (cutoff, int(limit))) or []
    n = 0
    for r in rows:
        if engine.execute(
                "UPDATE deployments SET status=?, last_error=? WHERE id=?",
                (STALE, f"not enriched within {STALE_AFTER // 3600}h", r["id"]),
                write=True):
            n += 1
    return n


# How many separate transactions a token's supply may appear in and still be
# a launch. One is the creation itself; the allowance covers a launch that
# mints a team allocation or an LP position separately, which is the most
# legitimate multi-mint shape there is. Above it, this is an established
# token going about its business.
MAX_CREATION_MINT_TXS = 2


@safe({})
def sweep_free_rejections(*, fresh_within: int, min_liq_usd: float,
                          now: int | None = None, limit: int = 2000) -> dict:
    """Give a verdict to rows that need no provider call to judge, in bulk.

    Measured live 2026-09-11: a pass claimed 36 candidates, spent a slot on
    each, and 13 of them -- 36% of the whole budget -- were dismissed by
    `deploy_filter.free_exclusion` before a single provider call. Meanwhile
    6,025 rows sat in the queue already past the freshness window, each one a
    future wasted slot, while arrivals outran enrichment 51 to 25 a minute.

    The verdicts are IDENTICAL to the ones `free_exclusion` reaches, and the
    reasons are the same sentences -- this is where they are applied, not a
    second opinion about them. Nothing is deleted and nothing is silently
    dropped: every row still leaves the queue FILTERED with its reason, which
    is what the funnel and the unresolved view read.

    The thresholds are passed IN rather than imported. `data/` must not
    import `services/`, and `STALE_AFTER` is the worker's window while
    `MIN_LIQ_USD` is the feed's -- borrowing either through a back door is how
    two copies of a threshold start disagreeing.
    """
    now = int(now or _now())
    out = {"established": 0, "not_tradeable": 0, "stale": 0}
    live = ("(status IN ('RAW','QUEUED','FAILED') OR status IS NULL)")

    def bulk(where: str, params: tuple, code: str, reason: str,
             key: str) -> None:
        rows = engine.query(
            f"SELECT id FROM deployments WHERE {live} AND {where} LIMIT ?",
            (*params, int(limit))) or []
        for r in rows:
            if engine.execute(
                    "UPDATE deployments SET status=?, excluded=?, "
                    "exclude_detail=?, assessed_at=?, disposition=?, "
                    "disposition_why=? WHERE id=?",
                    (FILTERED, code, reason, now, code, reason, r["id"]),
                    write=True):
                out[key] += 1

    # 1. An established token minting again. `free_exclusion`'s first and
    #    largest rejection, and it reads one column.
    bulk("COALESCE(mint_windows,0) > 1", (),
         "ESTABLISHED_TOKEN",
         "minted in separate scan windows; an established token, not a launch",
         "established")

    # 1b. Routine minting, from the same free evidence one step sharper:
    #     supply that appeared across SEVERAL transactions in several blocks
    #     was not created here. `mint_windows` above only catches a token on
    #     its SECOND sighting; this catches it on the first, which is where
    #     the explorer call was being spent. Measured 2026-09-12 against the
    #     explorer's creation record over one window per chain: of 143
    #     candidates this refutes 38 -- 21 of them provably established, the
    #     rest unresolvable -- and refutes NO confirmed creation.
    bulk(f"COALESCE(mint_txs,0) > {MAX_CREATION_MINT_TXS} "
         f"AND COALESCE(mint_blocks,0) > 1", (),
         "ESTABLISHED_TOKEN",
         "supply minted in separate transactions across separate blocks; "
         "routine minting, not a launch",
         "established")

    # 1c. Refuted by the chain itself at detection: the contract had code the
    #     block before its first mint in the scan (`deploy_mints`). The same
    #     verdict the explorer check reaches at enrichment, reached for free.
    bulk("creation_state = 'CREATION_REFUTED' AND excluded IS NULL", (),
         "ESTABLISHED_TOKEN",
         "the contract already had code before this mint; an established "
         "token minting, not a launch",
         "established")

    # 2. Too late to be actionable. Age only ever increases, so this verdict
    #    cannot become wrong -- and it is the same one the claim path already
    #    reaches for these rows, just without spending a slot to reach it.
    #    Spares the creation feed's candidates: a token found before it has a
    #    pool has no freshness claim to fail, which is `awaiting_pool`.
    awaiting = ("(kind IN ('token_creation','first_mint_observed') "
                "AND COALESCE(liq_usd,0) = 0)")
    bulk(f"COALESCE(deployed_at, detected_at, 0) < ? AND NOT {awaiting}",
         (now - int(fresh_within),),
         "STALE", "the feed showed this one late; not a live event", "stale")

    # NOT_TRADEABLE is deliberately NOT swept, and this is the important part
    # of the file.
    #
    # A thin pool is the one free verdict that can become WRONG: almost every
    # real launch is first seen with nearly nothing in it and fills minutes
    # later. The claim path re-derives `tradeable` on every pass, so a row
    # that fills is judged on what it is worth NOW.
    #
    # A swept row cannot come back. `record_deployment`'s requeue exception
    # fires only when the stored row has NO pool and NO liquidity at all --
    # it exists for the mint scan's pool-less tokens -- so a row filtered at
    # $3 stays FILTERED at $200,000. Measured directly: status FILTERED,
    # liq_usd updated to 200000.0, still not claimable.
    #
    # So sweeping it would silently delete real launches to save a slot,
    # which is a worse trade than any throughput number justifies. Caught by
    # `test_a_queued_candidate_is_judged_on_what_it_is_worth_now`, which
    # asserts a $3 pool still reaches `assess`.
    out["total"] = sum(v for k, v in out.items() if k != "total")
    return out


@safe(0)
def claim_for_enrichment(limit: int = 12, *, retry_after: int = 900,
                         max_attempts: int = 3,
                         reserve_creations: int = 3,
                         reserve_oldest: int = OLDEST_RESERVE,
                         skip_chains: tuple = (),
                         now: int | None = None) -> list[dict]:
    """The enrichment queue, ordered so nothing waits forever.

    Three mechanisms, in order of how hard a guarantee each gives (§1B):

    1. **Age bonus.** `effective_priority` adds up to `AGE_FULL_BONUS` as a
       row waits. Soft: it lifts a mediocre candidate above a fresh mediocre
       one, and correctly never above a known rich deployer.
    2. **Oldest reserve.** `reserve_oldest` slots go to the longest-waiting
       rows whatever they score. Hard: a candidate at the bottom of the
       ranking still gets a turn, which the bonus alone cannot promise while
       arrivals outrun the budget 16 to 1.
    3. **Creation reserve.** Unchanged -- a pool-less token has no liquidity
       to rank on and would otherwise never win a slot.

    Ordering is computed in Python rather than SQL because the age bonus is a
    function of `now`, and an expression over `detected_at` in the ORDER BY
    would have to be repeated in three queries and kept in step with the
    constants. Each rule draws its own bounded candidate set, so this sorts
    hundreds of rows, not the table.
    """
    now = int(now or _now())
    # Anything past the stale horizon leaves the queue before it is ranked, so
    # a long backlog does not make every pass sort through it.
    retire_stale(now=now)

    # How many rows to consider for the ranked rule. Enough that the ranking is
    # meaningful and bounded so the sort cannot grow with the backlog.
    POOL = max(200, int(limit) * 20)

    # THREE queries, one per rule, rather than one ranked pool sliced three
    # ways. The pool was `ORDER BY priority DESC LIMIT 240`, which decided
    # MEMBERSHIP by score before either fairness rule was applied -- so with
    # 3,700 rows waiting, the longest-waiting row was not in the pool at all
    # and `reserve_oldest` could only pick the oldest of the top 240 by score.
    # In production that showed as `oldest_waiting_age` climbing by exactly
    # one second per second: the row the reserve existed to rescue was
    # invisible to it. Each rule now selects its own candidates and `take`
    # de-duplicates where they overlap.
    #
    # FAILED is in the filter because a row whose provider call blew up is
    # meant to come back: `retry_due` spaces the attempts and `max_attempts`
    # bounds them. Without it here, `mark(id, FAILED)` was terminal and the
    # whole backoff apparatus below could never fire once.
    WHERE = ("WHERE (status IN ('RAW','QUEUED','FAILED') OR status IS NULL) "
             "AND COALESCE(attempts,0) < ?")
    # Chains whose resolver is currently refusing. Claiming them would spend
    # the budget on rows that cannot be served this pass; they keep their
    # place and their attempts, and the slots go to a chain that can answer.
    skip = tuple(c for c in (skip_chains or ()) if c)
    if skip:
        WHERE += f" AND chain NOT IN ({','.join('?' for _ in skip)})"

    def pool(order: str, n: int, extra: str = "", params: tuple = ()) -> list:
        return engine.query(
            f"SELECT * FROM deployments {WHERE} {extra} ORDER BY {order} "
            f"LIMIT ?", (int(max_attempts), *skip, *params, int(n))) or []

    by_priority = pool("COALESCE(priority,0) DESC, detected_at ASC", POOL)
    # Bounded by the reserve rather than by POOL: this only has to find the
    # handful of longest waiters, and asking for 240 of them sorts for nothing.
    #
    # Priority is the tie-break, and it matters more than it looks: a pass
    # stores a whole poll's events with the SAME `detected_at`, so without it
    # the reserve picked whichever row the backend happened to return first --
    # in practice the earliest inserted, which is arrival order, which is the
    # thing the priority ranking exists to stop mattering. Rows that arrived in
    # the same second have not been starved relative to each other.
    by_age = pool("detected_at ASC, COALESCE(priority,0) DESC",
                  max(int(reserve_oldest) * 4, 8))
    # A4: candidates whose resolution window is about to shut. Their own
    # bounded query for the same reason each other rule has one -- ranking
    # them inside a pool chosen by score means the ones that most need the
    # slot may not be in the pool at all.
    expiring_soon = pool(
        "resolve_by ASC",
        max(int(EXPIRING_RESERVE) * 4, 8),
        extra="AND resolve_by IS NOT NULL AND resolve_by > ? "
              "AND resolve_by <= ?",
        params=(now, now + EXPIRING_WITHIN))
    creations = pool("COALESCE(priority,0) DESC, detected_at ASC",
                     max(int(reserve_creations) * 4, 8),
                     extra="AND kind IN ('token_creation','first_mint_observed')")

    rows, byid = [], set()
    for r in (*by_age, *expiring_soon, *creations, *by_priority):
        if r["id"] not in byid:
            byid.add(r["id"])
            rows.append(r)

    # Backoff is applied here rather than in SQL so the spacing can grow with
    # the attempt count -- a fixed `retry_after` hammered a failing provider
    # at the same rate on the third attempt as on the first.
    ready = [r for r in rows if retry_due(r, now) <= now]
    if not ready:
        return []

    picked: list = []
    seen: set = set()

    def take(candidates, n):
        for r in candidates:
            if len(picked) >= int(limit) or n <= 0:
                return
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            picked.append(r)
            n -= 1

    # 1. The longest waiters, whatever they score.
    take(sorted(ready, key=lambda r: r.get("detected_at") or 0),
         min(int(reserve_oldest), max(0, int(limit) - 1)))
    # 2. Candidates about to become unresolvable. AFTER the oldest reserve,
    # never instead of it: A4 requires that urgency not starve old rows, and
    # taking these slots from the ranked share rather than the fairness share
    # is what makes that structural instead of hopeful.
    take([r for r in ready if expiring(r, now)],
         min(int(EXPIRING_RESERVE), max(0, int(limit) - len(picked))))
    # 3. Pool-less creations, which cannot earn liquidity points.
    take([r for r in ready
          if r.get("kind") in ("token_creation", "first_mint_observed")],
         min(int(reserve_creations), max(0, int(limit) - len(picked))))
    # 4. The rest, by age-adjusted priority.
    take(sorted(ready, key=lambda r: -effective_priority(r, now)),
         int(limit) - len(picked))

    for r in picked:
        engine.execute(
            "UPDATE deployments SET status=?, attempts=COALESCE(attempts,0)+1, "
            "last_attempt=? WHERE id=?", (QUEUED, now, r["id"]), write=True)
    return picked


@safe(False)
def record_assessment(deployment_id: int, assessment: dict, code: str,
                      why: str = "", now: int | None = None) -> bool:
    """Stamp what the scorer concluded on the deployment itself.

    Written for EVERY enriched candidate, alerted or not. `deployment_alerts`
    only ever holds rows for deployments somebody was sent, so replaying a
    verdict from that table gave NULL for every candidate the diagnostic
    exists to explain -- which is why `/health` reported the last hundred as
    `INSUFFICIENT_EVIDENCE 55, NO_DEPLOYER 45` while the worker's own in-pass
    counters, computed from the live assessment, said two of them were
    WOULD_ALERT and both chats had rejected them on score.

    Holds only what was known at assessment time; the same rule as
    `record_alert`. Nothing here can name a later fact.
    """
    a = assessment or {}
    sc = a.get("score") or {}
    return engine.execute(
        "UPDATE deployments SET disposition=?, disposition_why=?, score=?, "
        "score_band=?, trigger_name=?, deployer_worth=?, funding_usd=?, "
        "dormancy_days=?, assessed_at=? WHERE id=?",
        (code, (why or "")[:300], sc.get("value"), sc.get("band"),
         a.get("trigger"), a.get("worth"),
         (a.get("funding") or {}).get("usd"),
         (a.get("history") or {}).get("gap_days"),
         int(now or _now()), deployment_id), write=True)


@safe(False)
def record_validation(deployment_id: int, validation: dict | None,
                      risk: dict | None) -> bool:
    """Store the token validation and risk result on the deployment.

    Written whether or not the alert goes out. §16: a blocked alert keeps its
    intelligence -- the record and the card are separate products, and gating
    the second must never quietly discard the first.
    """
    v, r = validation or {}, risk or {}
    return engine.execute(
        "UPDATE deployments SET validation=?, risk_level=?, risk_flags=?, "
        "tradeability=? WHERE id=?",
        (engine.encode(v), r.get("risk_level"),
         engine.encode(r.get("risk_flags") or []),
         (v.get("tradeability") or {}).get("state"), deployment_id), write=True)


@safe(False)
def record_actionability(deployment_id: int, mode: str, code: str,
                         why: str = "") -> bool:
    """What RayTrack decided to DO about this deployment, and why.

    Stored per deployment rather than per chat: two chats can differ on it,
    and the row keeps the most actionable verdict any chat reached, because
    the question the record answers is "could this ever have been acted on"
    rather than "what did the last chat looked at decide".
    """
    rank = {"BLOCKED": 0, "INTELLIGENCE_ONLY": 1, "ACTIONABLE": 2}
    row = engine.one("SELECT actionability FROM deployments WHERE id=?",
                     (deployment_id,))
    if not row:
        return False
    if rank.get(mode, 0) < rank.get(row.get("actionability"), -1):
        return False
    return engine.execute(
        "UPDATE deployments SET actionability=?, actionability_code=?, "
        "actionability_why=? WHERE id=?",
        (mode, code, (why or "")[:300], deployment_id), write=True)


@safe(False)
def record_funnel(deployment_id: int, stage: str, detail: str = "") -> bool:
    """How far this deployment got. Forward-only, like `status`.

    Two chats evaluate the same row and one may get further; the row keeps the
    best, because the question is how far the deployment CAN get.
    """
    from intel import deploy_funnel
    row = engine.one("SELECT funnel_stage FROM deployments WHERE id=?",
                     (deployment_id,))
    if not row:
        return False
    best = deploy_funnel.furthest(row.get("funnel_stage"), stage)
    if best != stage and row.get("funnel_stage"):
        return False
    return engine.execute(
        "UPDATE deployments SET funnel_stage=?, funnel_detail=? WHERE id=?",
        (best, (detail or "")[:300], deployment_id), write=True)


@safe({})
def funnel_counts(since: int | None = None, fresh: bool = False) -> dict:
    """How many deployments reached each stage. For /health and the dashboard."""
    now = _now()
    if (since is None and not fresh and _funnel_cache["value"] is not None
            and now - _funnel_cache["at"] < RESOLUTION_TTL):
        return _funnel_cache["value"]
    where, params = "", []
    if since:
        # `detected_at` is NOT NULL, so the COALESCE changed no result -- it
        # only hid the column from `ix_deploy_detected` and made every
        # windowed read a full scan. Measured at 1M rows: 101ms, all of it
        # spent on rows outside the window.
        where, params = "WHERE detected_at >= ?", [int(since)]
    rows = engine.query(
        f"SELECT COALESCE(funnel_stage,'DETECTED') AS stage, COUNT(*) AS n "
        f"FROM deployments {where} GROUP BY COALESCE(funnel_stage,'DETECTED')",
        tuple(params)) or []
    value = {r["stage"]: r["n"] for r in rows}
    if since is None:
        _funnel_cache.update(at=now, value=value)
    return value


@safe({})
def queue_by_chain(now: int | None = None) -> dict:
    """Waiting rows and the oldest wait, per chain. One grouped read.

    Part 27: "is enrichment behind?" is a per-chain question -- Robinhood's
    backlog says nothing about Base's -- and the whole-queue number hid which
    chain the wait belonged to.
    """
    now = int(now or _now())
    out: dict = {}
    for r in engine.query(
            "SELECT chain, COUNT(*) AS n, MIN(detected_at) AS oldest "
            "FROM deployments WHERE (status IN ('RAW','QUEUED','FAILED') "
            "OR status IS NULL) GROUP BY chain") or []:
        out[r["chain"]] = {"waiting": int(r["n"] or 0),
                           "oldest_age": (now - int(r["oldest"]))
                           if r.get("oldest") else None}
    return out


@safe(None)
def send_failures(since: int) -> int | None:
    """Deployment cards Telegram refused in the window.

    The same delivery test `delivered_for` uses: a row without a message id
    was attempted and not delivered. None when it cannot be read -- never a
    zero that would claim alerting is healthy.
    """
    return int(engine.scalar(
        "SELECT COUNT(*) AS n FROM deployment_alerts "
        "WHERE sent_at >= ? AND message_id IS NULL", (int(since),)) or 0)


@safe({})
def surveillance(since: int | None = None, now: int | None = None) -> dict:
    """What the DETECTOR has actually seen, per chain and per protocol.

    §12 is the reason this is separate from anything about alerts: an
    operator asking "is RayTrack catching launches right now" is asking about
    COLLECTION, and answering with an alert count says nothing -- a feed
    catching four hundred launches an hour and alerting on none is working
    exactly as configured. Detection, storage, enrichment and alerts are four
    numbers here and never one.

    `detection_lag` is the age of the newest thing we saw. It is the number
    that separates "the feed is broken" from "the feed is fine and enrichment
    is behind", which are the two states this command exists to distinguish
    and which look identical from an alert count.
    """
    now = int(now or _now())
    where, params = "", ()
    if since:
        where, params = "WHERE detected_at >= ?", (int(since),)

    out: dict = {"now": now, "since": since, "chains": {}, "protocols": {},
                 "sources": {}}

    for r in engine.query(
            f"SELECT chain, COUNT(*) AS detected, "
            f"MAX(detected_at) AS newest, MIN(detected_at) AS oldest, "
            f"SUM(CASE WHEN deployer IS NOT NULL THEN 1 ELSE 0 END) AS resolved, "
            f"SUM(CASE WHEN COALESCE(stage,1) >= 3 THEN 1 ELSE 0 END) AS enriched, "
            f"SUM(CASE WHEN status='ALERTED' THEN 1 ELSE 0 END) AS alerted, "
            f"SUM(CASE WHEN protocol IS NOT NULL THEN 1 ELSE 0 END) AS attributed "
            f"FROM deployments {where} GROUP BY chain", params) or []:
        newest = r.get("newest")
        out["chains"][r["chain"]] = {
            "detected": r.get("detected") or 0,
            "resolved": r.get("resolved") or 0,
            "enriched": r.get("enriched") or 0,
            "alerted": r.get("alerted") or 0,
            "attributed": r.get("attributed") or 0,
            "newest_ts": newest,
            # None rather than a large number when nothing has been seen:
            # "no detection in this window" and "detection is 9 hours behind"
            # are different sentences.
            "detection_lag": (now - int(newest)) if newest else None,
        }

    for r in engine.query(
            f"SELECT protocol, protocol_confidence AS conf, COUNT(*) AS n, "
            f"MAX(detected_at) AS newest, "
            f"SUM(CASE WHEN status='ALERTED' THEN 1 ELSE 0 END) AS alerted "
            f"FROM deployments {where}{' AND' if where else ' WHERE'} "
            f"protocol IS NOT NULL GROUP BY protocol, protocol_confidence",
            params) or []:
        p = out["protocols"].setdefault(
            r["protocol"], {"detected": 0, "alerted": 0, "newest_ts": None,
                            "by_confidence": {}})
        p["detected"] += r["n"] or 0
        p["alerted"] += r.get("alerted") or 0
        if r.get("newest") and (not p["newest_ts"]
                                or r["newest"] > p["newest_ts"]):
            p["newest_ts"] = r["newest"]
        if r.get("conf"):
            p["by_confidence"][r["conf"]] = r["n"] or 0
    for p in out["protocols"].values():
        p["last_seen_age"] = ((now - int(p["newest_ts"]))
                              if p["newest_ts"] else None)

    # Every provider label seen in the window, RAW. Which of them the
    # registry does not understand is asked by `deploy_status` against
    # `launchpads.recognises` -- the version of this that asked the TABLE
    # ("label present, protocol NULL") measured whether attribution had RUN,
    # and reported pump.fun as unrecognised because an early-excluded row
    # never reached `attribute()`.
    out["label_counts"] = {
        r["launchpad_label"]: r["n"] for r in engine.query(
            f"SELECT launchpad_label, COUNT(*) AS n FROM deployments {where}"
            f"{' AND' if where else ' WHERE'} launchpad_label IS NOT NULL "
            f"GROUP BY launchpad_label", params) or []}

    for r in engine.query(
            f"SELECT COALESCE(first_source, source) AS src, COUNT(*) AS n, "
            f"MAX(detected_at) AS newest FROM deployments {where} "
            f"GROUP BY COALESCE(first_source, source)", params) or []:
        out["sources"][r["src"] or "unknown"] = {
            "detected": r["n"] or 0,
            "lag": (now - int(r["newest"])) if r.get("newest") else None}

    totals = out["chains"].values()
    out["totals"] = {
        "detected": sum(c["detected"] for c in totals),
        "resolved": sum(c["resolved"] for c in totals),
        "enriched": sum(c["enriched"] for c in totals),
        "alerted": sum(c["alerted"] for c in totals),
        "attributed": sum(c["attributed"] for c in totals),
        "detection_lag": min([c["detection_lag"] for c in totals
                              if c["detection_lag"] is not None] or [None]
                             ) if any(c["detection_lag"] is not None
                                      for c in totals) else None,
    }
    return out


@safe(False)
def mark(deployment_id: int, status: str, *, error: str | None = None) -> bool:
    """Move one row to a terminal-ish state, forward only."""
    row = engine.one("SELECT status, stage, excluded FROM deployments WHERE id=?",
                     (deployment_id,))
    if not row:
        return False
    current = row.get("status") or _status_of(row.get("stage"), row.get("excluded"))
    if STATUS_RANK.get(current, 0) > STATUS_RANK.get(status, 0):
        return False
    return engine.execute(
        "UPDATE deployments SET status=?, last_error=? WHERE id=?",
        (status, error, deployment_id), write=True)


@safe(False)
def release(deployment_id: int) -> bool:
    """Put a claimed row back, as though it had never been claimed.

    For the one case where nothing was asked of anybody: the provider's host
    was already parked, so the candidate was returned untouched. `mark(...,
    FAILED)` would be a lie about what happened and -- worse -- would spend
    one of the three attempts `claim_for_enrichment` allows, so a token could
    be written off as unresolvable having never once been looked up.

    Only ever moves a row backwards from QUEUED, so it cannot resurrect
    anything already judged.
    """
    return engine.execute(
        "UPDATE deployments SET status=?, attempts=GREATEST(COALESCE(attempts,1)-1,0) "
        "WHERE id=? AND COALESCE(status,'RAW')=?",
        (RAW, int(deployment_id), QUEUED), write=True)


@safe(None)
def latest_detected() -> dict | None:
    """The newest thing the feed saw -- one row, off the detected_at index."""
    return engine.one(
        "SELECT chain, token, symbol, detected_at FROM deployments "
        "ORDER BY detected_at DESC LIMIT 1")


# How resolution went for deployments detected in the last day, split by
# chain, by the feed that found them and by launchpad.
#
# The all-time `resolution` totals cannot say WHICH route is failing:
# HISTORY_TOO_DEEP is written both by Solana ("more than 4,000 signatures")
# and by EVM ("no logs in the recent range"), and in production it passed
# 37,000 rows with no way to tell the two apart. Bounded to a day on
# `ix_deploy_detected`, and recomputed at most every ten minutes -- the queue
# view runs every pass, and a day of rows grouped again each minute would
# change nothing anyone reads.
RESOLUTION_WINDOW = 86400
RESOLUTION_TTL = 600
_resolution_cache: dict = {"at": 0, "value": None}


@safe([])
def resolution_breakdown(now: int | None = None, *, fresh: bool = False) -> list:
    now = int(now or time.time())
    if (not fresh and _resolution_cache["value"] is not None
            and now - _resolution_cache["at"] < RESOLUTION_TTL):
        return _resolution_cache["value"]
    rows = engine.query(
        "SELECT chain, COALESCE(source,'?') AS source, "
        "COALESCE(protocol,'none') AS protocol, resolution, COUNT(*) AS n "
        "FROM deployments WHERE detected_at >= ? AND resolution IS NOT NULL "
        "GROUP BY chain, source, protocol, resolution",
        (now - RESOLUTION_WINDOW,)) or []
    value = sorted(
        ([r["chain"], r["source"], r["protocol"], r["resolution"], int(r["n"])]
         for r in rows),
        key=lambda x: -x[4])[:60]
    _resolution_cache.update(at=now, value=value)
    return value


_outcome_cache: dict = {"at": 0, "value": None}
#: The unwindowed funnel, which /health asks for on every poll.
#:
#: Measured on production once /health timed its own calls: 1,040ms, on
#: an endpoint the dashboard status bar polls. It is a GROUP BY over 1.2M
#: rows and the answer moves by a handful of rows a minute, so paying for
#: it per request was buying precision nobody can see at a price
#: everything else waits behind.
#:
#: Only the unwindowed call is cached. A `since` is a different question
#: each time it is asked and caching it by key would be a memory leak
#: wearing a cache's clothes.
_funnel_cache: dict = {"at": 0, "value": None}
_totals_cache: dict = {"at": 0, "value": None}
_sources_cache: dict = {"at": 0, "value": None}


def reset_caches() -> None:
    """Forget every cached aggregate. Called when the store itself is swapped
    (tests); in production the store never is, and the caches simply expire."""
    for c in (_resolution_cache, _outcome_cache, _totals_cache,
              _sources_cache, _funnel_cache):
        c.update(at=0, value=None)


@safe({})
def resolution_totals(now: int | None = None, *, fresh: bool = False) -> dict:
    """All-time resolution counts, recomputed at most every ten minutes.

    A GROUP BY over every deployment ever recorded, and the queue view runs it
    every pass. All-time totals move by a few dozen rows a minute; re-reading
    the whole table each pass to learn that was the largest single cost in the
    queue view.
    """
    now = int(now or _now())
    if (not fresh and _totals_cache["value"] is not None
            and now - _totals_cache["at"] < RESOLUTION_TTL):
        return _totals_cache["value"]
    value = {r["resolution"]: r["n"] for r in (engine.query(
        "SELECT resolution, COUNT(*) AS n FROM deployments "
        "WHERE resolution IS NOT NULL GROUP BY resolution "
        "ORDER BY n DESC") or [])}
    _totals_cache.update(at=now, value=value)
    return value


def _percentile(sorted_vals: list, q: float):
    """Nearest-rank percentile: a value that actually occurred, never an
    interpolation between two waits nobody had."""
    if not sorted_vals:
        return None
    import math
    i = min(len(sorted_vals) - 1, max(0, math.ceil(q * len(sorted_vals)) - 1))
    return int(sorted_vals[i])


# Part 61's bands, on the stored triage score (intel/deploy_priority). HIGH
# needs more than freshness and a pool -- a known, rich, dormant or funded
# deployer -- which is what the queue exists to reach first.
VALUE_HIGH = 40.0
VALUE_MEDIUM = 20.0
_ASSESSED = ("ENRICHED", "ALERTED", "FILTERED")


def _value_coverage(rows: list) -> dict:
    """Did the valuable launches get assessed before they went stale?

    Part 61: the target is not "enrich everything" but "reach what matters".
    Per priority band -- and separately for launches a launchpad was
    attributed to -- how many were assessed, how many were lost to STALE, how
    many still wait, and what share of all assessment work went to the LOW
    band. A row with no priority score is counted as unscored, never as low.
    """
    def band(r):
        pr = r.get("priority")
        if pr is None:
            return "unscored"
        pr = float(pr)
        return "high" if pr >= VALUE_HIGH else "medium" if pr >= VALUE_MEDIUM else "low"

    out: dict = {b: {"detected": 0, "assessed": 0, "stale": 0, "waiting": 0}
                 for b in ("high", "medium", "low", "unscored", "launchpad")}
    assessed_total = 0
    for r in rows:
        keys = [band(r)] + (["launchpad"] if r.get("protocol") else [])
        st = r.get("status")
        # Stale FIRST, and "assessed" from `assessed_at`: the free sweep marks
        # a stale row FILTERED, so reading the status called every launch the
        # queue lost "assessed" -- production read 0 stale in every band on
        # a day that was 32% stale.
        stale = r.get("excluded") == "STALE"
        assessed = bool(r.get("assessed_at")) and not stale
        for k in keys:
            b = out[k]
            b["detected"] += 1
            if stale:
                b["stale"] += 1
            elif assessed:
                b["assessed"] += 1
            elif st in (RAW, QUEUED, FAILED):
                b["waiting"] += 1
        if assessed:
            assessed_total += 1
    for b in out.values():
        done = b["assessed"] + b["stale"]
        # Of the ones whose fate is decided, how many were reached in time.
        b["assessed_before_stale_pct"] = (round(100.0 * b["assessed"] / done, 1)
                                          if done else None)
    out["low_share_of_work_pct"] = (round(100.0 * out["low"]["assessed"]
                                          / assessed_total, 1)
                                    if assessed_total else None)
    out["bands"] = {"high": f">= {VALUE_HIGH:g}", "medium": f">= {VALUE_MEDIUM:g}",
                    "low": f"< {VALUE_MEDIUM:g}"}
    return out


def _creation_precision(rows: list) -> dict:
    """Part 35: of the mints the chain-wide scan called launches, how many were.

    Per chain, for the creation feed only (`rpc_first_mint`): proven new
    (CREATION_CONFIRMED), proven existing (CREATION_REFUTED), not proven either
    way, and dropped as an established token. A routine mint of an old token
    is not a deployment, and this is the number that says how often the scan
    mistakes one for the other before anything is spent on it.
    """
    out: dict = {}
    for r in rows:
        if r.get("source") != "rpc_first_mint":
            continue
        c = out.setdefault(r.get("chain") or "?", {
            "mints": 0, "confirmed": 0, "refuted": 0, "unproven": 0,
            "established": 0})
        c["mints"] += 1
        state = (r.get("creation_state") or "").upper()
        if state == "CREATION_CONFIRMED":
            c["confirmed"] += 1
        elif state == "CREATION_REFUTED":
            c["refuted"] += 1
        else:
            c["unproven"] += 1
        if r.get("excluded") == "ESTABLISHED_TOKEN":
            c["established"] += 1
    for c in out.values():
        n = c["mints"] or 1
        c["confirmed_pct"] = round(100.0 * c["confirmed"] / n, 1)
        c["refuted_pct"] = round(100.0 * c["refuted"] / n, 1)
        c["established_pct"] = round(100.0 * c["established"] / n, 1)
    return out


@safe({})
def queue_outcomes(now: int | None = None, *, fresh: bool = False) -> dict:
    """What happened to the last day's detections, and how long they waited.

    Part 45 asks for p50/p95 wait, and the share that was enriched, that
    ended NO_DEPLOYER and that was an ESTABLISHED_TOKEN. The queue view had
    the backlog and the oldest row, which say whether the queue is behind but
    not what a candidate typically waits or how its day tends to end.

    `enrich_wait` is `assessed_at - detected_at` for rows assessed in the
    window: the wait the queue actually delivered, not an estimate.
    `waiting_age` is how long what is still queued has waited so far. Both
    are over the same day on `ix_deploy_detected`, and recomputed at most
    every ten minutes, like the resolution breakdown beside it.
    """
    now = int(now or _now())
    if (not fresh and _outcome_cache["value"] is not None
            and now - _outcome_cache["at"] < RESOLUTION_TTL):
        return _outcome_cache["value"]
    since = now - RESOLUTION_WINDOW
    rows = engine.query(
        "SELECT COALESCE(status,'RAW') AS status, excluded, detected_at, "
        "assessed_at, priority, protocol, chain, source, creation_state "
        "FROM deployments "
        "WHERE detected_at >= ? AND detected_at <= ?",
        (since, now)) or []
    total = len(rows)
    by_status: dict = {}
    by_excluded: dict = {}
    waits, ages = [], []
    for r in rows:
        st = r["status"]
        by_status[st] = by_status.get(st, 0) + 1
        if r.get("excluded"):
            by_excluded[r["excluded"]] = by_excluded.get(r["excluded"], 0) + 1
        if r.get("assessed_at") and r.get("detected_at"):
            waits.append(max(0, int(r["assessed_at"]) - int(r["detected_at"])))
        elif st in (RAW, QUEUED, FAILED) and r.get("detected_at"):
            ages.append(max(0, now - int(r["detected_at"])))
    waits.sort()
    ages.sort()

    def share(n):
        return round(100.0 * n / total, 1) if total else None

    enriched = by_status.get(ENRICHED, 0) + by_status.get(ALERTED, 0)
    value = {
        "window_seconds": RESOLUTION_WINDOW,
        "detected": total,
        "enriched": enriched, "enriched_pct": share(enriched),
        "alerted": by_status.get(ALERTED, 0),
        "filtered": by_status.get(FILTERED, 0),
        "still_waiting": (by_status.get(RAW, 0) + by_status.get(QUEUED, 0)
                          + by_status.get(FAILED, 0)),
        "no_deployer_pct": share(by_excluded.get("NO_DEPLOYER", 0)),
        "established_pct": share(by_excluded.get("ESTABLISHED_TOKEN", 0)),
        "stale_pct": share(by_excluded.get("STALE", 0)),
        "excluded": dict(sorted(by_excluded.items(), key=lambda kv: -kv[1])),
        "enrich_wait_p50": _percentile(waits, 0.50),
        "enrich_wait_p95": _percentile(waits, 0.95),
        "waiting_age_p50": _percentile(ages, 0.50),
        "waiting_age_p95": _percentile(ages, 0.95),
        "value_coverage": _value_coverage(rows),
        "creation_precision": _creation_precision(rows),
    }
    _outcome_cache.update(at=now, value=value)
    return value


#: What "still waiting" means, in one place.
#:
#: FAILED is waiting too: it is claimable again once its backoff
#: expires, so leaving it out understated the backlog by every row a
#: provider had dropped. The clause lived in six queries inside
#: `queue_health` and that is how two of its figures would eventually
#: start disagreeing -- the same drift rule the rest of this package is
#: built around.
WAITING_SQL = ("(status IN ('RAW','QUEUED','FAILED') OR status IS NULL)")


@safe({})
def queue_health(now: int | None = None, throughput: float | None = None,
                 arrivals: float | None = None,
                 fresh_within: int | None = None) -> dict:
    """What the queue is holding, and how long it would take to drain.

    §1E. `throughput` is the measured recent enrichment rate, passed in by the
    worker -- the drain estimate is useless if it divides by a constant that
    has nothing to do with what the pass actually managed.

    `arrivals` is the measured rate of NEW candidates. Without it, dividing the
    backlog by the throughput answers "how long if nothing else ever arrives",
    which in production was reported as 311 minutes while the queue grew for
    every one of those minutes. A queue taking 37 rows a minute and draining 12
    does not have a drain time, and saying so is the §3 requirement.
    """
    now = int(now or _now())
    rows = engine.query(
        "SELECT COALESCE(status,'RAW') AS status, COUNT(*) AS n "
        "FROM deployments GROUP BY COALESCE(status,'RAW')") or []
    out = {r["status"]: r["n"] for r in rows}
    for k in (RAW, QUEUED, ENRICHED, ALERTED, FILTERED, FAILED, STALE):
        out.setdefault(k, 0)
    # FAILED is waiting too: it is claimable again once its backoff expires,
    # so leaving it out understated the backlog by every row a provider had
    # dropped.
    out["waiting"] = out[RAW] + out[QUEUED] + out[FAILED]

    # ONE PASS OVER THE WAITING SET, not six.
    #
    # Every figure below asks about the same rows -- the ones still
    # waiting -- and each used to re-derive that set with its own query.
    # Six scans of `(status IN (...) OR status IS NULL)` over 1.2M rows,
    # on the route the dashboard status bar polls: measured at 289ms per
    # call against 200,000 rows, which is about 1.7 SECONDS at
    # production's volume, inside a /health that took 4.2s in total.
    #
    # Conditional aggregation answers all of them from a single pass.
    # The predicate is written once, so the figures also cannot drift
    # apart the way six copies of one WHERE clause eventually do.
    agg = engine.one(
        "SELECT MIN(detected_at) AS oldest, "
        " SUM(CASE WHEN resolve_by IS NOT NULL AND resolve_by > ? "
        "          AND resolve_by <= ? THEN 1 ELSE 0 END) AS expiring, "
        " SUM(CASE WHEN resolve_by IS NOT NULL AND resolve_by <= ? "
        "          THEN 1 ELSE 0 END) AS expired, "
        " SUM(CASE WHEN resolve_by IS NULL THEN 1 ELSE 0 END) AS undated, "
        " SUM(CASE WHEN detected_at < ? THEN 1 ELSE 0 END) AS past_window "
        "FROM deployments WHERE " + WAITING_SQL,
        (now, now + EXPIRING_WITHIN, now,
         now - int(fresh_within) if fresh_within else 0)) or {}
    oldest = agg.get("oldest")
    out["oldest_waiting_ts"] = oldest
    out["oldest_waiting_age"] = (now - int(oldest)) if oldest else None

    # How many rows share that oldest second -- WITHOUT this, the age above is
    # unfalsifiable.
    #
    # `detected_at` is the write time, and one collect pass writes ~200 rows
    # across about five seconds: 79 of them shared a single second when this
    # was measured. So a MIN that does not move for half an hour is what BOTH
    # "the oldest cohort is draining two rows a pass" and "nothing is ever
    # claimed" look like, and those are opposite conclusions about whether the
    # queue works. It cost a full measurement window to tell them apart by
    # other means. The cohort size settles it: if it is falling, the reserve
    # is reaching the oldest rows.
    out["oldest_waiting_cohort"] = engine.scalar(
        "SELECT COUNT(*) AS n FROM deployments WHERE " + WAITING_SQL
        + " AND detected_at = ?", (oldest,)) if oldest else 0

    # Rows that will be excluded as STALE the moment they ARE claimed, because
    # they aged past the freshness window while queued. Enrichment spent on
    # these buys a record and never a card, and a backlog deep enough to
    # produce them is the queue's capacity problem showing up as wasted calls.
    if fresh_within:
        out["past_freshness_window"] = int(agg.get("past_window") or 0)
        out["freshness_window_seconds"] = int(fresh_within)
    out["stale_after_hours"] = STALE_AFTER // 3600
    out["age_bonus_max"] = AGE_FULL_BONUS
    out["reserved_oldest"] = OLDEST_RESERVE

    # A5. Three different populations, and the operator needs all three:
    # what is about to become unresolvable, what already has, and how many
    # rows carry no deadline at all (chains where none can be derived, and
    # every row written before the column existed).
    out["expiring_soon"] = int(agg.get("expiring") or 0)
    out["expired_before_enrichment"] = int(agg.get("expired") or 0)
    out["no_deadline"] = int(agg.get("undated") or 0)
    out["expiring_within_seconds"] = EXPIRING_WITHIN
    out["reserved_expiring"] = EXPIRING_RESERVE

    # And the outcome side: how resolution actually went, grouped by the
    # semantic state rather than by free text. This is what makes
    # "PROVIDER_RATE_LIMITED 40" distinguishable from "HISTORY_TOO_DEEP 300",
    # which read identically as NO_DEPLOYER before.
    out["resolution"] = resolution_totals(now=now)
    out["resolution_24h"] = resolution_breakdown(now=now)
    out["outcomes_24h"] = queue_outcomes(now=now)

    # Honest about not knowing: a drain estimate with no measured throughput
    # is a made-up number, and §1E asks for the measured one.
    out["arrivals_per_min"] = round(arrivals, 2) if arrivals is not None else None
    if not throughput or throughput <= 0:
        out["throughput_per_min"] = None
        out["estimated_drain_minutes"] = None
        out["drain_note"] = "no throughput measured yet"
    else:
        out["throughput_per_min"] = round(throughput, 2)
        net = throughput - float(arrivals or 0.0)
        if arrivals is None:
            out["estimated_drain_minutes"] = round(out["waiting"] / throughput, 1)
            out["drain_note"] = ("assumes nothing else arrives; no arrival rate "
                                 "measured")
        elif net <= 0:
            out["estimated_drain_minutes"] = None
            out["growing_per_min"] = round(-net, 2)
            out["drain_note"] = (
                f"never at this rate: {arrivals:.1f} arriving a minute against "
                f"{throughput:.1f} enriched. The backlog is capped only by the "
                f"{STALE_AFTER // 3600}h stale horizon, so candidates over that "
                f"age are retired unexamined.")
        else:
            out["estimated_drain_minutes"] = round(out["waiting"] / net, 1)
            out["drain_note"] = (f"net {net:.1f}/min after {arrivals:.1f}/min "
                                 f"arriving")

    # Scoped to the QUEUE, which is what every other key in this payload
    # describes. It counted the whole table -- so it reported 1,454 rows from a
    # source that no longer writes, sat next to `waiting`, and read as "1,454
    # of the backlog are legacy rows" when the real answer was "1,454 rows have
    # ever existed with no recorded source, most of them long since enriched".
    # The table-wide figure is still useful, so it is kept and named as such.
    def by_src(where: str, params=()) -> dict:
        return {r["first_source"] or "unknown": r["n"] for r in
                (engine.query(f"SELECT first_source, COUNT(*) AS n FROM "
                              f"deployments {where} GROUP BY first_source",
                              params) or [])}

    out["by_source"] = by_src("WHERE " + WAITING_SQL)
    # All-time, so it moves slowly: read at most every ten minutes, like the
    # resolution totals, rather than as a full-table grouping every pass.
    now_ = int(now or _now())
    if (_sources_cache["value"] is None
            or now_ - _sources_cache["at"] >= RESOLUTION_TTL):
        _sources_cache.update(at=now_, value=by_src(""))
    out["by_source_all_time"] = _sources_cache["value"]
    return out


@safe([])
def enriched_recent(limit: int = 100) -> list[dict]:
    """The last N candidates that reached enrichment, for the diagnostic view."""
    return engine.query(
        "SELECT * FROM deployments "
        "WHERE COALESCE(status,'RAW') IN ('ENRICHED','ALERTED','FILTERED') "
        "ORDER BY COALESCE(last_attempt, detected_at) DESC LIMIT ?",
        (int(limit),)) or []


@safe(None)
@safe(set())
def stored_tokens(chain: str, tokens: list[str]) -> set:
    """Which of these tokens already have a row, in one indexed read."""
    tokens = [t for t in dict.fromkeys(tokens) if t]
    if not tokens:
        return set()
    marks = ",".join("?" for _ in tokens)
    return {r["token"] for r in (engine.query(
        f"SELECT token FROM deployments WHERE chain=? AND token IN ({marks})",
        (chain, *tokens)) or [])}


def deployer_of(chain: str, token: str) -> str | None:
    """Whoever an earlier pass resolved for this token, or None.

    Read by the priority scorer, which must cost nothing: on the first sight
    of a token this is None and the score is thinner, which is correct. On the
    second sight -- a pool arriving for a token the mint scan already
    enriched -- it is the real deployer, and the candidate ranks on who it is
    rather than on how deep its pool happens to be.
    """
    row = engine.one("SELECT deployer FROM deployments WHERE chain=? AND token=?",
                     (chain, token))
    return (row or {}).get("deployer")


@safe([])
def prior_deployments(chain: str, deployer: str, *,
                      before: int | None = None, limit: int = 200) -> list[dict]:
    """Every earlier deployment by this wallet. The input to §7-§11.

    `before` excludes the deployment being judged, so a row cannot be its own
    predecessor -- which would make every deployment a repeat of itself.
    """
    a = norm_address(chain, deployer)
    if not a:
        return []
    sql = ("SELECT id, token, symbol, deployed_at, detected_at, fdv_usd, "
           "liq_usd, quality FROM deployments "
           "WHERE chain=? AND deployer=? AND deployed_at IS NOT NULL")
    params: list = [chain, a]
    if before:
        sql += " AND deployed_at < ?"
        params.append(int(before))
    sql += " ORDER BY deployed_at DESC LIMIT ?"
    params.append(int(limit))
    return engine.query(sql, tuple(params))


@safe(None)
def coverage_from(chain: str) -> int | None:
    """The oldest deployment we hold for a chain.

    §7's verified/observed split rests on this: a first-ever claim needs our
    record to reach back far enough to mean anything, and this is how far it
    actually reaches. Returning None means we have no history at all, which
    correctly makes every first deploy merely OBSERVED.
    """
    return engine.scalar(
        "SELECT MIN(deployed_at) AS n FROM deployments WHERE chain=?",
        (chain,))


@safe(None)
def record_alert(deployment_id: int, *, chain: str, token: str, chat_id,
                 trigger: str, score=None, band=None, deployer=None,
                 deployer_worth=None, funder=None, funder_worth=None,
                 funding_usd=None, funding_gap_s=None, dormancy_days=None,
                 dormancy_conf=None, prior_deploys=None, evidence=None,
                 quality=None, message_id=None) -> int | None:
    """Freeze what the scorer knew at alert time (§33).

    Holds no column that could name a future fact -- the same rule
    `alert_intel` follows. What the token did afterwards belongs with the
    token's performance, joined on the deployment, never written back here.
    """
    engine.execute(
        "INSERT INTO deployment_alerts(deployment_id,chain,token,chat_id,"
        "trigger,score,band,deployer,deployer_worth,funder,funder_worth,"
        "funding_usd,funding_gap_s,dormancy_days,dormancy_conf,prior_deploys,"
        "evidence,quality,sent_at,message_id) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,deployment_id,chat_id,trigger) DO UPDATE SET "
        "message_id=COALESCE(excluded.message_id, deployment_alerts.message_id)",
        (deployment_id, chain, token, chat_id, trigger, score, band,
         norm_address(chain, deployer) if deployer else None, deployer_worth,
         norm_address(chain, funder) if funder else None, funder_worth,
         funding_usd, funding_gap_s, dormancy_days, dormancy_conf,
         prior_deploys, engine.encode(evidence), quality, _now(), message_id),
        write=True)
    row = engine.one(
        "SELECT id FROM deployment_alerts WHERE deployment_id=? AND "
        "trigger=? ORDER BY id DESC", (deployment_id, trigger))
    return (row or {}).get("id")


@safe(False)
def already_alerted(deployment_id: int, chat_id, trigger: str) -> bool:
    """§34: one real-world sequence, one card.

    Checked per (deployment, chat, trigger) rather than per deployment,
    because a funding story and a dormancy story about the same launch are
    two findings -- but the SAME finding arriving twice, which is what a
    re-poll produces, is not.

    `message_id IS NOT NULL` is the delivery test, not the row's existence.
    `record_alert` writes the row either way -- what the scorer concluded is
    worth keeping even when Telegram refused it -- so counting rows made a
    refused card indistinguishable from a delivered one, and the candidate was
    then reported as DUPLICATE forever. A chat that never received the card
    has not already got it.
    """
    return bool(engine.one(
        "SELECT 1 AS n FROM deployment_alerts WHERE deployment_id=? AND "
        "chat_id=? AND trigger=? AND message_id IS NOT NULL",
        (deployment_id, chat_id, trigger)))


@safe(set())
def delivered_for(deployment_ids: list) -> set:
    """Every (deployment, chat, trigger) already DELIVERED, in one query.

    `already_alerted` is right for the worker, which asks about one candidate
    it has in its hand. It is the wrong shape for anything looking at a page
    of rows: the diagnostic asked it once per row per chat, so explaining a
    hundred candidates to two chats cost two hundred queries -- and that runs
    inside `/health`, which is polled.

    Same delivery test as the singular version (`message_id IS NOT NULL`), and
    it must stay the same: a refused send writes the row without an id, and
    counting rows would report a card nobody received as already sent.
    """
    ids = [int(i) for i in (deployment_ids or []) if i]
    if not ids:
        return set()
    out = set()
    # Chunked because SQLite refuses more than 999 bound parameters and
    # Postgres slows down long before its own limit.
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        for r in engine.query(
                f"SELECT deployment_id, chat_id, trigger FROM "
                f"deployment_alerts WHERE deployment_id IN ({marks}) "
                f"AND message_id IS NOT NULL", tuple(chunk)) or []:
            out.add((r["deployment_id"], r["chat_id"], r["trigger"]))
    return out


@safe({})
def verdicts_for(deployment_ids: list) -> dict:
    """Tradeability, risk and actionability for many deployments, in one query.

    Returns {deployment_id: row}. The alerts table shows these beside the
    signal -- which is the whole point of computing them apart -- and read one
    row at a time that is one query per line of the table.
    """
    ids = [int(i) for i in (deployment_ids or []) if i]
    if not ids:
        return {}
    out: dict = {}
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        for r in engine.query(
                f"SELECT id, tradeability, risk_level, risk_flags, "
                f"funnel_stage, actionability, actionability_why "
                f"FROM deployments WHERE id IN ({marks})", tuple(chunk)) or []:
            out[r["id"]] = r
    return out


@safe({})
def alert_rows_for(deployment_ids: list) -> dict:
    """The latest alert row per deployment, in one query.

    Returns {deployment_id: row}. The diagnostic reads these for the handful
    of facts that are genuinely alert-time only -- the funder, the dormancy
    confidence, the prior count -- and was fetching them one row at a time.
    """
    ids = [int(i) for i in (deployment_ids or []) if i]
    if not ids:
        return {}
    out: dict = {}
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        # Ascending, so the LAST row written for a deployment is the one that
        # survives the overwrite -- which is what `ORDER BY sent_at DESC
        # LIMIT 1` meant per row.
        for r in engine.query(
                f"SELECT * FROM deployment_alerts WHERE deployment_id "
                f"IN ({marks}) ORDER BY sent_at ASC", tuple(chunk)) or []:
            out[r["deployment_id"]] = r
    return out


def _recent_where(*, since=None, chain=None, excluded=None, protocol=None,
                  tradeability=None, risk=None, actionability=None,
                  trigger=None, min_score=None, status=None, q=None,
                  max_age=None, chains=None, min_fdv=None,
                  min_fdv_waived_since=None, min_fdv_waived_liq=None,
                  min_liq=None, allow_excluded=None,
                  before_ts=None, before_id=None):
    """The WHERE clause every deployments list and its count share.

    One builder, so a page's rows and the "of N" beside them are always the
    same filter -- a count computed from a second, drifted copy is how a pager
    ends up claiming rows that no page will ever show.
    """
    where, params = ["1=1"], []
    if since:
        where.append("detected_at >= ?")
        params.append(int(since))
    # THE KEYSET, for a reader walking the window instead of re-reading
    # its head. Spelled out rather than as a row value `(a,b) < (?,?)`:
    # SQLite understands that only from 3.15, and it reads as a tuple
    # comparison to anybody skimming. Paired with the list's own
    # `ORDER BY detected_at DESC, id DESC`, so "before" is "further down
    # the same page" -- and unlike OFFSET it cannot skip a row because
    # something was inserted above it between pages.
    if before_ts is not None:
        where.append("(detected_at < ? OR (detected_at = ? AND id < ?))")
        params += [int(before_ts), int(before_ts),
                   int(before_id if before_id is not None else 1 << 62)]
    if chain:
        where.append("chain = ?")
        params.append(chain)
    # A SET of chains, for the radar's "which chains are swept" switch.
    # In SQL rather than in Python afterwards, because a filter applied
    # after LIMIT does not filter the universe -- it filters the page.
    if chains is not None:
        chains = [c for c in chains if c]
        if not chains:
            where.append("1 = 0")
        else:
            where.append("chain IN (" + ",".join("?" for _ in chains) + ")")
            params += list(chains)
    # THE RADAR'S FLOOR, AND THE REASON IT IS HERE RATHER THAN IN PYTHON.
    # It used to run on the rows LIMIT had already chosen, so "the newest
    # 200 detected" became "whichever of those 200 happened to clear
    # $100k" -- often a handful out of a table holding 820,000 rows. The
    # page then said it had judged 17 launches and reported a quiet
    # market, while thousands of qualifying pools in the same window were
    # never read at all. Reported as "it should have a lot more ca's
    # being on radar, but it shows very less".
    #
    # NULL IS KEPT. A pool the feed could not price is unknown, not zero,
    # and refusing it would narrow the universe to whatever the feed
    # happened to value.
    #
    # AND A BIRTH FDV IS NOT A MARKET CAP EITHER. `fdv_usd` is frozen at
    # the moment the pool was detected, and on Solana that moment is the
    # bonding curve: measured against the live feed, 1 pool in 60 is over
    # $100k at birth and the median is $3,900. A floor applied to that
    # number discards the shape of the whole chain -- every token that
    # pumps past it later was already gone before anything could notice.
    # `min_fdv_waived_since` is how a launch young enough to still be
    # moving gets in on its age instead, to be judged on a fresh reading
    # by `passes` rather than on the price it was born at.
    # EITHER TEST ADMITS A LAUNCH, and that is the whole of it:
    #
    #   it was worth something when detected   -- the original floor, or
    #   there is something in the pool NOW     -- `min_liq`.
    #
    # One alone is wrong in both directions. Birth FDV alone is what hid
    # an 18-day-old pool with $14k of liquidity and $101k of daily volume
    # because of what it had been worth on the day it opened, reported as
    # "qualifies everything, but not on radar". Liquidity alone drops a
    # $110k launch whose pool is thin, which the scanner should READ and
    # reject with "thin liquidity" -- a rejection you can see beats a row
    # that was never looked at.
    #
    # NULL FDV IS STILL KEPT. A pool the feed could not price is unknown,
    # not worthless.
    if min_fdv is not None and min_liq is not None:
        where.append("(fdv_usd IS NULL OR fdv_usd >= ? OR liq_usd >= ?)")
        params += [float(min_fdv), float(min_liq)]
    elif min_fdv is not None:
        if min_fdv_waived_since:
            # THE WAIVER IS NOT "ANYTHING YOUNG". A pool born on a curve
            # at $3,900 with $50,000 of liquidity is a real launch; one
            # at $4,000 with $900 in it is dust, and letting dust in
            # would undo the fix this clause was written for -- a page of
            # it, being the newest rows, is what used to empty the radar.
            # Liquidity is what separates them, and the bar is the
            # project's own `tradeable`: is there anything to buy.
            where.append("(fdv_usd IS NULL OR fdv_usd >= ? "
                         "OR (COALESCE(deployed_at, detected_at, 0) >= ? "
                         "AND COALESCE(liq_usd, 0) >= ?))")
            params += [float(min_fdv), int(min_fdv_waived_since),
                       float(min_fdv_waived_liq or 0)]
        else:
            where.append("(fdv_usd IS NULL OR fdv_usd >= ?)")
            params.append(float(min_fdv))
    # THE UNIVERSE GATE: IS THERE ANYTHING TO BUY.
    #
    # The market-cap decision belongs to `passes` and to the operator's
    # own `min_mc`, not to a constant in a SQL builder. `MIN_MC_USD` was
    # both, and being a module constant it silently overruled the filter:
    # an operator could set Min MC to $10,000 in Controls and the
    # universe would still demand $100,000, because the two numbers were
    # never the same number. Reported with a contract that "qualifies
    # everything, but not on radar" -- an 18-day-old pool, $14k of
    # liquidity and $101k of daily volume, which the universe had never
    # read because of what it was worth on the day it was born.
    if excluded is True:
        where.append("excluded IS NOT NULL")
    elif excluded is False:
        # A SOFT EXCLUSION IS A STATEMENT ABOUT TIME, NOT ABOUT THE TOKEN.
        # `sweep_free_rejections` marks everything older than the worker's
        # two-hour freshness window STALE, and the radar read `excluded
        # IS NULL` -- so a universe that advertises thirty days could only
        # ever contain two hours of it, and a token was banned from the
        # radar for the crime of being three hours old.
        #
        # The hard verdicts stay hard: ESTABLISHED_TOKEN is "this was
        # never a launch" and NOT_TRADEABLE is "there is nothing to buy".
        # Neither becomes untrue with time, and neither is softened here.
        if allow_excluded:
            marks = ",".join("?" for _ in allow_excluded)
            where.append(f"(excluded IS NULL OR excluded IN ({marks}))")
            params += list(allow_excluded)
        else:
            where.append("excluded IS NULL")
    if protocol:
        if protocol == "none":
            where.append("protocol IS NULL")
        elif protocol == "any":
            # "Attributed to some launchpad, I do not mind which." The
            # Launchpads tab wants the newest ATTRIBUTED launches, and
            # without this it had to fetch an unfiltered page and sieve
            # it in the browser -- which finds nothing as soon as the
            # unattributed ones outnumber the page.
            where.append("protocol IS NOT NULL")
        else:
            where.append("protocol = ?")
            params.append(protocol)
    if tradeability:
        if tradeability == "NOT_CHECKED":
            where.append("tradeability IS NULL")
        else:
            where.append("tradeability = ?")
            params.append(tradeability)
    if risk:
        if risk == "NOT_CHECKED":
            where.append("risk_level IS NULL")
        else:
            where.append("risk_level = ?")
            params.append(risk)
    if actionability:
        if actionability == "NOT_DECIDED":
            where.append("actionability IS NULL")
        else:
            where.append("actionability = ?")
            params.append(actionability)
    if trigger:
        where.append("trigger_name = ?")
        params.append(trigger)
    if min_score is not None:
        # A row with no score is not a low score; it is excluded by a floor,
        # which is what the operator asked for, and it is not counted as 0.
        where.append("score IS NOT NULL AND score >= ?")
        params.append(float(min_score))
    if status:
        where.append("COALESCE(status,'RAW') = ?")
        params.append(status)
    if max_age:
        # Part 29's AGE: how young the TOKEN is, from its deployment time
        # where known and its detection otherwise -- a launch the mint scan
        # saw before its pool is dated from the mint, not the pool.
        where.append("COALESCE(deployed_at, detected_at) >= ?")
        params.append(int(time.time()) - int(max_age))
    if q:
        text = q.strip()
        where.append("(token = ? OR token = ? OR symbol = ? OR symbol = ? "
                     "OR deployer = ? OR deployer = ?)")
        params += [text, text.lower(), text, text.upper(), text, text.lower()]
    return " AND ".join(where), params


# Whitelisted rather than interpolated: these reach the dashboard's sort
# control, and a column name arriving from a query string is a place an
# injection would otherwise live.
RECENT_ORDERS = {"detected_at": "detected_at", "deployed_at": "deployed_at",
                 "fdv": "fdv_usd", "liq": "liq_usd", "score": "score",
                 "worth": "deployer_worth"}

# Which of those can actually be NULL. Only a nullable column needs the
# nulls-last CASE in the ORDER BY, and the CASE is not free: wrapping the
# sort column in an expression stops either backend using an index on it,
# so `ORDER BY CASE WHEN detected_at IS NULL ...` made the DEFAULT sort of
# the page -- on a NOT NULL column, with `ix_deploy_detected` sitting right
# there -- sort the whole filtered set every time. The CASE was always 0.
NULLABLE_ORDERS = {"deployed_at", "fdv_usd", "liq_usd", "score",
                   "deployer_worth"}


@safe([])
def recent(*, since: int | None = None, chain: str | None = None,
           excluded: bool | None = None, limit: int = 100,
           order: str = "detected_at", direction: str = "desc",
           offset: int = 0, **filters) -> list[dict]:
    """The dashboard's list, with the §40 window filters and Part 26's."""
    where, params = _recent_where(since=since, chain=chain, excluded=excluded,
                                  **filters)
    col = RECENT_ORDERS.get(order, "detected_at")
    way = "ASC" if str(direction).lower() == "asc" else "DESC"
    # Absent values sink whichever way the column is ordered: an unscored
    # launch is not the lowest-scored one, and must not top an ascending
    # sort. Only for a column that CAN be absent, though -- see
    # NULLABLE_ORDERS. `detected_at` is NOT NULL, so its CASE evaluated to
    # 0 for every row and bought nothing but the loss of its index.
    nulls = (f"CASE WHEN {col} IS NULL THEN 1 ELSE 0 END, "
             if col in NULLABLE_ORDERS else "")
    params += [int(limit), max(0, int(offset))]
    return engine.query(
        f"SELECT * FROM deployments WHERE {where} "
        f"ORDER BY {nulls}{col} {way}, id DESC "
        f"LIMIT ? OFFSET ?", tuple(params))


@safe(dict)
def recent_page(*, limit: int = 200, **filters) -> dict:
    """One page of the list, with the key the next page starts from.

    THE RADAR'S UNIVERSE WAS ITS OWN HEAD. `from_deployments` asked for
    `ORDER BY detected_at DESC LIMIT 200` on every pass, so thirty days
    of launches were represented, for ever, by the newest two hundred
    detections -- and a token that arrived while the sweep was busy was
    never judged once. This returns the same page plus the keyset to
    resume from, so a caller can walk the window across passes instead
    of re-reading its first page.

    `total` comes from the SAME builder as the rows, so "page 1 of N" is
    the filter's own count and not a second, drifted one.
    """
    rows = recent(limit=int(limit), **filters) or []
    last = rows[-1] if rows else None
    # THE TOTAL IS THE WINDOW, NOT WHAT IS LEFT OF IT. Counting with the
    # keyset still applied answers "how many rows after this cursor",
    # so the last page of ten reported a universe of one -- a pager
    # counting its own remainder, which is the same class of mistake as
    # one counting its own visible rows.
    whole = {k: v for k, v in filters.items()
             if k not in ("before_ts", "before_id")}
    return {
        "rows": rows,
        "total": recent_count(**whole),
        # None when the page was not full: there is nothing after it, and
        # handing back a cursor that resolves to an empty page is how a
        # caller loops for ever.
        "next": ({"before_ts": last.get("detected_at"),
                  "before_id": last.get("id")}
                 if last is not None and len(rows) >= int(limit) else None),
    }


@safe(None)
def recent_count(*, since: int | None = None, chain: str | None = None,
                 excluded: bool | None = None, **filters) -> int | None:
    """How many rows `recent` would page through. None if it cannot count."""
    where, params = _recent_where(since=since, chain=chain, excluded=excluded,
                                  **filters)
    return int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM deployments WHERE {where}",
        tuple(params)) or 0)


@safe([])
def recent_alerts(*, since: int | None = None, trigger: str | None = None,
                  limit: int = 100, **filters) -> list[dict]:
    """Alerts joined to their deployment, which is how every view reads them.

    `filters` are the deployments list's own (chain, protocol, tradeability,
    risk, actionability, min_score, status, q), applied through the SAME
    builder as a subquery on the deployment -- so an export of the filtered
    page is the filtered page, not every alert in the window. Until .147 the
    export took the window and trigger only.
    """
    where, params = ["1=1"], []
    if since:
        where.append("a.sent_at >= ?")
        params.append(int(since))
    if trigger:
        where.append("a.trigger = ?")
        params.append(trigger)
    wanted = {k: v for k, v in filters.items() if v not in (None, "")}
    if wanted:
        sub, sub_params = _recent_where(**wanted)
        where.append(f"a.deployment_id IN (SELECT id FROM deployments WHERE {sub})")
        params += sub_params
    params.append(int(limit))
    rows = engine.query(
        f"SELECT a.*, d.symbol, d.name, d.fdv_usd, d.liq_usd, d.deployed_at, "
        f"d.source, d.deployer_via, d.factory, d.protocol, d.protocol_confidence "
        f"FROM deployment_alerts a "
        f"JOIN deployments d ON d.id = a.deployment_id "
        f"WHERE {' AND '.join(where)} ORDER BY a.sent_at DESC LIMIT ?",
        tuple(params))
    for r in rows:
        r["evidence"] = engine.decode(r.get("evidence"))
    return rows


@safe([])
def recent_alerts_grouped(*, since: int | None = None,
                          trigger: str | None = None,
                          limit: int = 100, **filters) -> list[dict]:
    """The same alerts, one row per (deployment, trigger). §15.

    The table showed `FLY first-ever deploy` twice and `ROCK first-ever
    deploy` twice, which reads as duplicate DEPLOYMENTS. They were not: they
    were one deployment delivered to two chats, and the table had no column
    saying so. Aggregated here rather than in the page, because the page
    cannot tell a real second finding from a second delivery -- the key is
    (deployment, trigger), which is exactly what `already_alerted` dedupes on,
    so two genuinely different findings about one launch stay two rows.

    `deliveries` keeps each chat and its message id, so the detail view can
    still show who actually received what and whether it landed.
    """
    rows = recent_alerts(since=since, trigger=trigger, limit=limit * 4,
                         **filters) or []
    out: dict = {}
    for r in rows:
        key = (r.get("deployment_id"), r.get("trigger"))
        head = out.get(key)
        if head is None:
            head = dict(r)
            head["deliveries"] = []
            head["chats"] = 0
            head["delivered"] = 0
            out[key] = head
        head["deliveries"].append({
            "chat_id": r.get("chat_id"), "message_id": r.get("message_id"),
            "sent_at": r.get("sent_at"),
            # A row with no message id was written by a send that FAILED --
            # `record_alert` keeps what the scorer knew either way. Counting
            # it as a delivery would repeat the §5 accounting bug in a new
            # place.
            "delivered": r.get("message_id") is not None})
        head["chats"] += 1
        if r.get("message_id") is not None:
            head["delivered"] += 1
        head["sent_at"] = max(head.get("sent_at") or 0, r.get("sent_at") or 0)
    return sorted(out.values(), key=lambda r: r.get("sent_at") or 0,
                  reverse=True)[:limit]


@safe(None)
def deployer_summary(chain: str, deployer: str) -> dict | None:
    """§30's header: how many, when first, when last.

    One row from one query. The deployer detail page asks this on open and
    it is on the index `ix_deploy_deployer` covers.
    """
    a = norm_address(chain, deployer)
    if not a:
        return None
    return engine.one(
        "SELECT COUNT(*) AS deploys, MIN(deployed_at) AS first_deploy, "
        "MAX(deployed_at) AS last_deploy, "
        "SUM(CASE WHEN excluded IS NULL THEN 1 ELSE 0 END) AS kept "
        "FROM deployments WHERE chain=? AND deployer=?", (chain, a))


@safe([])
def top_deployers(*, since: int | None = None, limit: int = 50,
                  only_alerted: bool = False,
                  chain: str | None = None) -> list[dict]:
    """DISCOVERED deployers -- §B12 -- not merely the ones that alerted.

    This read `deployment_alerts` and grouped by its deployer column, so a
    wallet only appeared once a card had been sent about it. That made the
    page a second view of the alert list rather than a view of what the feed
    had actually discovered, and with zero alerts it was empty while
    thousands of deployers sat in the record.

    It reads `deployments` now and LEFT JOINs the alerts, so a deployer with
    no alert appears with `alerts = 0` and everything else we know about it.
    Grouped in SQL for the same reason as before: one query, not one per
    deployer.
    """
    where, params = ["d.deployer IS NOT NULL"], []
    if since:
        where.append("d.detected_at >= ?")
        params.append(int(since))
    if chain:
        where.append("d.chain = ?")
        params.append(chain)
    if only_alerted:
        where.append("EXISTS (SELECT 1 FROM deployment_alerts x "
                     "WHERE x.deployment_id = d.id)")
    params.append(int(limit))
    rows = engine.query(
        f"SELECT d.chain, d.deployer, "
        f"COUNT(DISTINCT d.id) AS deployments, "
        f"COUNT(DISTINCT a.id) AS alerts, "
        f"MIN(d.deployed_at) AS first_deploy, "
        f"MAX(d.deployed_at) AS latest_deploy, "
        f"MAX(d.detected_at) AS last_seen, "
        # THE SCORE IS ON THE DEPLOYMENT, not only on the alert. This read
        # `a.score` alone -- the alert join -- so a deployer the feed had
        # scored but never alerted on came back NULL and the column said
        # "not scored", which is a claim about the pipeline that is false:
        # it scored, and decided not to send. Exactly the fault this
        # function's own docstring describes one level up, left behind in
        # one column when the rest of the query moved off the alert table.
        f"MAX(COALESCE(a.score, d.score)) AS best_score, "
        f"MAX(COALESCE(a.deployer_worth, d.deployer_worth)) AS worth, "
        f"MAX(d.dormancy_days) AS dormancy_days, "
        f"MAX(d.resolution) AS resolution, "
        f"MAX(d.creation_state) AS creation_state "
        f"FROM deployments d "
        f"LEFT JOIN deployment_alerts a ON a.deployment_id = d.id "
        f"WHERE {' AND '.join(where)} "
        f"GROUP BY d.chain, d.deployer "
        f"ORDER BY deployments DESC, last_seen DESC LIMIT ?",
        tuple(params)) or []
    for r in rows:
        # A repeat deployer is the interesting shape, and it is derivable
        # here rather than by a second query per row.
        r["repeat"] = int(r.get("deployments") or 0) > 1
        r["alerted"] = int(r.get("alerts") or 0) > 0
    return rows


@safe({})
def funnel(*, since: int | None = None, chain: str | None = None) -> dict:
    """§B14: why a quiet period was quiet, as counts rather than an inference.

    "deployers = 0" was being read off "alerts = 0", which conflates a
    system that judged everything and found nothing worth sending with one
    that never got far enough to judge. These are the stages between, so an
    operator can see which of the two it is at a glance.
    """
    where, params = ["1=1"], []
    if since:
        where.append("detected_at >= ?")
        params.append(int(since))
    # `chain`, because the page this feeds has a chain filter that reached
    # every other panel on it. A funnel over every chain, under a table
    # narrowed to one, answers a question nobody asked -- and the funnel is
    # the panel whose whole job is to explain why the table is short.
    if chain:
        where.append("chain = ?")
        params.append(chain)
    w = " AND ".join(where)
    one = lambda sql: engine.scalar(  # noqa: E731
        f"SELECT COUNT(*) AS n FROM deployments WHERE {w} AND {sql}",
        tuple(params)) or 0

    out = {
        "detected": engine.scalar(
            f"SELECT COUNT(*) AS n FROM deployments WHERE {w}",
            tuple(params)) or 0,
        "deployer_resolved": one("deployer IS NOT NULL"),
        "deployer_unknown": one("deployer IS NULL"),
        "enriched": one("COALESCE(stage,1) >= 3"),
        "alerted": one("COALESCE(status,'RAW') = 'ALERTED'"),
    }
    # Why the unresolved ones are unresolved, and why the resolved ones did
    # not alert -- two different questions with two different vocabularies.
    out["resolution"] = {
        r["resolution"]: r["n"] for r in (engine.query(
            f"SELECT resolution, COUNT(*) AS n FROM deployments WHERE {w} "
            f"AND resolution IS NOT NULL GROUP BY resolution ORDER BY n DESC",
            tuple(params)) or [])}
    out["disposition"] = {
        r["disposition"]: r["n"] for r in (engine.query(
            f"SELECT disposition, COUNT(*) AS n FROM deployments WHERE {w} "
            f"AND disposition IS NOT NULL GROUP BY disposition ORDER BY n DESC",
            tuple(params)) or [])}
    out["excluded"] = {
        r["excluded"]: r["n"] for r in (engine.query(
            f"SELECT excluded, COUNT(*) AS n FROM deployments WHERE {w} "
            f"AND excluded IS NOT NULL GROUP BY excluded ORDER BY n DESC",
            tuple(params)) or [])}
    # §C5. Three different events, and calling them all "deployments" is
    # what let a routine mint into the deployment record.
    out["by_creation_state"] = {
        r["creation_state"]: r["n"] for r in (engine.query(
            f"SELECT creation_state, COUNT(*) AS n FROM deployments WHERE {w} "
            f"AND creation_state IS NOT NULL GROUP BY creation_state "
            f"ORDER BY n DESC", tuple(params)) or [])}
    out["by_event"] = {
        r["kind"]: r["n"] for r in (engine.query(
            f"SELECT kind, COUNT(*) AS n FROM deployments WHERE {w} "
            f"AND kind IS NOT NULL GROUP BY kind ORDER BY n DESC",
            tuple(params)) or [])}

    # The distinction §B14 exists for: of the deployments with no alert, how
    # many were never evaluable at all?
    from intel import deploy_resolution as _rs
    blocked = sum(n for code, n in out["resolution"].items()
                  if not _rs.evaluable(code))
    out["not_evaluable"] = blocked
    out["evaluable"] = max(0, out["detected"] - blocked)
    return out


@safe({})
def deployer_summary_stats(*, since: int | None = None) -> dict:
    """§7's header: how many deployers, and how many of each kind.

    One grouped query rather than counting the rows the page happens to be
    showing -- a summary computed from a paginated list describes the page,
    not the window.
    """
    where, params = ["deployer IS NOT NULL"], []
    if since:
        where.append("detected_at >= ?")
        params.append(int(since))
    w = " AND ".join(where)
    # ONE grouped pass over the window. This was six -- a distinct count, a
    # repeat count, and one grouping each for rich and dormant -- and on the
    # Command Centre's thirty-second poll it measured 1.7s at 160k rows.
    row = engine.one(
        f"SELECT COUNT(*) AS unique_deployers, SUM(n) AS deployments, "
        f"SUM(CASE WHEN n > 1 THEN 1 ELSE 0 END) AS repeat_n, "
        f"SUM(rich) AS rich_n, SUM(dormant) AS dormant_n FROM ("
        f"SELECT chain, deployer, COUNT(*) AS n, "
        f"MAX(CASE WHEN deployer_worth > 0 THEN 1 ELSE 0 END) AS rich, "
        f"MAX(CASE WHEN dormancy_days > 0 THEN 1 ELSE 0 END) AS dormant "
        f"FROM deployments WHERE {w} GROUP BY chain, deployer) x",
        tuple(params)) or {}
    # WINDOWED, LIKE EVERY OTHER FIGURE IN THIS DICT. It was not, and
    # the two numbers end up in one sentence: the Command Centre prints
    # "N alerted - M deployers" and the Deployments page puts them in
    # one stat row under a note reading "Counted over the window". So a
    # quiet day read "412 alerted - 9 deployers" -- more deployers
    # alerted on than existed in the window -- and the implied alert
    # rate was wrong by orders of magnitude.
    #
    # `deployer IS NOT NULL` for the same reason the grouped query
    # above has it: `deployment_alerts.deployer` is nullable, so every
    # alert with an unresolved deployer collapsed into one extra
    # phantom group and added one to the count.
    #
    # And it is a scan of the whole table on every /command build,
    # which the window fixes as a side effect: `ix_deployalert_sent`
    # covers `sent_at`.
    alerted = engine.scalar(
        "SELECT COUNT(*) AS n FROM (SELECT a.chain, a.deployer FROM "
        "deployment_alerts a WHERE a.deployer IS NOT NULL"
        + (" AND a.sent_at >= ?" if since else "")
        + " GROUP BY a.chain, a.deployer) x",
        (int(since),) if since else ()) or 0

    return {
        "unique_deployers": int(row.get("unique_deployers") or 0),
        "deployments": int(row.get("deployments") or 0),
        "repeat": int(row.get("repeat_n") or 0),
        "alerted": int(alerted),
        "rich": int(row.get("rich_n") or 0),
        "dormant": int(row.get("dormant_n") or 0),
        # Deployments whose wallet could not be identified: counted apart,
        # because "unresolved" is a property of the DEPLOYMENT and the rest
        # of this table counts wallets.
        "unresolved_deployments": engine.scalar(
            "SELECT COUNT(*) AS n FROM deployments WHERE deployer IS NULL"
            + (" AND detected_at >= ?" if since else ""),
            (int(since),) if since else ()) or 0,
    }

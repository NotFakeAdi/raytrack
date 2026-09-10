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
RAW, QUEUED, ENRICHED, ALERTED, FILTERED, FAILED = (
    "RAW", "QUEUED", "ENRICHED", "ALERTED", "FILTERED", "FAILED")
STATUS_RANK = {RAW: 0, QUEUED: 1, FAILED: 1, ENRICHED: 2, FILTERED: 2,
               ALERTED: 3}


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


@safe(None)
def record_deployment(event: dict, resolution: dict | None = None,
                      *, excluded: tuple[str, str] | None = None,
                      stage: int = 1, priority: float | None = None,
                      priority_why=None, status: str | None = None) -> int | None:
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
    res = resolution or {}
    src = event.get("source")

    prior = engine.one(
        "SELECT id, stage, status, deployed_at, sources, excluded "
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

    seen = engine.decode((prior or {}).get("sources")) or []
    if src and src not in seen:
        seen.append(src)

    cols = ("pool", "symbol", "name", "deployer", "deploy_tx",
            "source", "kind", "deployer_via", "quality", "factory",
            "fdv_usd", "liq_usd", "excluded", "exclude_detail",
            "initiator", "creator", "creator_source", "deployer_role")
    vals = [
        event.get("pool"), event.get("symbol"), event.get("name"),
        norm_address(chain, res.get("deployer")) if res.get("deployer") else None,
        res.get("tx") or event.get("deploy_tx"),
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
        excluded[0] if excluded else None,
        excluded[1] if excluded else None,
        # §4: the roles that were collapsed into one "deployer".
        norm_address(chain, res.get("initiator")) if res.get("initiator") else None,
        norm_address(chain, res.get("creator")) if res.get("creator") else None,
        res.get("creator_source"),
        res.get("role"),
    ]
    sets = ", ".join(f"{c}=COALESCE(excluded.{c}, deployments.{c})"
                     for c in cols)
    # These four are decided above and assigned outright: COALESCE would
    # defeat the merge rules, which is exactly how the bugs above happened.
    sets += (", deployed_at=excluded.deployed_at, stage=excluded.stage, "
             "status=excluded.status, sources=excluded.sources")
    if priority is not None:
        sets += ", priority=excluded.priority, priority_why=excluded.priority_why"

    engine.execute(
        f"INSERT INTO deployments(chain,token,{','.join(cols)},deployed_at,"
        f"stage,status,sources,first_source,priority,priority_why,detected_at) "
        f"VALUES(?,?,{','.join('?' * len(cols))},?,?,?,?,?,?,?,?) "
        f"ON CONFLICT (chain,token) DO UPDATE SET {sets}",
        (chain, token, *vals, deployed_at, stage, want,
         engine.encode(seen), src, priority, engine.encode(priority_why),
         event.get("detected_at") or _now()), write=True)
    row = engine.one("SELECT id FROM deployments WHERE chain=? AND token=?",
                     (chain, token))
    return (row or {}).get("id")


@safe(0)
def claim_for_enrichment(limit: int = 12, *, retry_after: int = 900,
                         max_attempts: int = 3,
                         reserve_creations: int = 3) -> list[dict]:
    """The enrichment queue: highest priority first, never the same row twice.

    §23 and §24. Before this, a deployment that missed the per-pass budget was
    stored and never looked at again -- the budget did not defer the work, it
    discarded it. Now the row stays QUEUED and comes back next pass, ranked
    against everything else waiting.

    `retry_after` keeps a failing row from being retried every minute, and
    `max_attempts` stops it being retried forever; a row past both is left
    FAILED with its last error, which is a state somebody can look at rather
    than a silence.
    """
    now = _now()
    window = now - int(retry_after)
    base = ("FROM deployments WHERE COALESCE(status,'RAW') IN ('RAW','QUEUED') "
            "AND COALESCE(attempts,0) < ? "
            "AND (last_attempt IS NULL OR last_attempt < ?) ")
    order = "ORDER BY COALESCE(priority,0) DESC, detected_at DESC LIMIT ?"

    # A slice reserved for pool-less creations, the same way `audit/watch.py`
    # reserves lookups for big buys and for the same reason: without it the
    # reserved kind never wins.
    #
    # A token detected before it has a pool has no liquidity to score on, so on
    # a cold store it ranks below every pool event and the creation feed --
    # which exists precisely to find launches early -- contributes nothing but
    # unexamined rows. It cannot alert either way; what the call buys is the
    # DEPLOYER, which is what makes tomorrow's first-ever and dormancy verdicts
    # true rather than merely observed.
    reserve = min(int(reserve_creations), max(0, int(limit) - 1))
    rows: list = []
    if reserve:
        rows = engine.query(
            f"SELECT * {base}AND kind='token_creation' {order}",
            (int(max_attempts), window, reserve)) or []

    seen = {r["id"] for r in rows}
    rest = engine.query(f"SELECT * {base}{order}",
                        (int(max_attempts), window, int(limit))) or []
    for r in rest:
        if len(rows) >= int(limit):
            break
        if r["id"] not in seen:
            rows.append(r)
    for r in rows:
        engine.execute(
            "UPDATE deployments SET status=?, attempts=COALESCE(attempts,0)+1, "
            "last_attempt=? WHERE id=?", (QUEUED, now, r["id"]), write=True)
    return rows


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


@safe({})
def queue_health() -> dict:
    """What the queue is holding, for /health and the dashboard."""
    rows = engine.query(
        "SELECT COALESCE(status,'RAW') AS status, COUNT(*) AS n "
        "FROM deployments GROUP BY COALESCE(status,'RAW')") or []
    out = {r["status"]: r["n"] for r in rows}
    out["waiting"] = (out.get(RAW, 0) + out.get(QUEUED, 0))
    oldest = engine.scalar(
        "SELECT MIN(detected_at) AS n FROM deployments "
        "WHERE COALESCE(status,'RAW') IN ('RAW','QUEUED')")
    out["oldest_waiting_ts"] = oldest
    out["by_source"] = {r["first_source"] or "unknown": r["n"] for r in
                        (engine.query("SELECT first_source, COUNT(*) AS n "
                                      "FROM deployments GROUP BY first_source")
                         or [])}
    return out


@safe(None)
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
    """
    return bool(engine.one(
        "SELECT 1 AS n FROM deployment_alerts WHERE deployment_id=? AND "
        "chat_id=? AND trigger=?", (deployment_id, chat_id, trigger)))


@safe([])
def recent(*, since: int | None = None, chain: str | None = None,
           excluded: bool | None = None, limit: int = 100,
           order: str = "detected_at") -> list[dict]:
    """The dashboard's list, with the §40 window filters."""
    where, params = ["1=1"], []
    if since:
        where.append("detected_at >= ?")
        params.append(int(since))
    if chain:
        where.append("chain = ?")
        params.append(chain)
    if excluded is True:
        where.append("excluded IS NOT NULL")
    elif excluded is False:
        where.append("excluded IS NULL")
    # Whitelisted rather than interpolated: this reaches the dashboard's sort
    # control, and a column name arriving from a query string is a place an
    # injection would otherwise live.
    col = {"detected_at": "detected_at", "deployed_at": "deployed_at",
           "fdv": "fdv_usd", "liq": "liq_usd"}.get(order, "detected_at")
    params.append(int(limit))
    return engine.query(
        f"SELECT * FROM deployments WHERE {' AND '.join(where)} "
        f"ORDER BY {col} DESC LIMIT ?", tuple(params))


@safe([])
def recent_alerts(*, since: int | None = None, trigger: str | None = None,
                  limit: int = 100) -> list[dict]:
    """Alerts joined to their deployment, which is how every view reads them."""
    where, params = ["1=1"], []
    if since:
        where.append("a.sent_at >= ?")
        params.append(int(since))
    if trigger:
        where.append("a.trigger = ?")
        params.append(trigger)
    params.append(int(limit))
    rows = engine.query(
        f"SELECT a.*, d.symbol, d.name, d.fdv_usd, d.liq_usd, d.deployed_at, "
        f"d.source, d.deployer_via, d.factory "
        f"FROM deployment_alerts a "
        f"JOIN deployments d ON d.id = a.deployment_id "
        f"WHERE {' AND '.join(where)} ORDER BY a.sent_at DESC LIMIT ?",
        tuple(params))
    for r in rows:
        r["evidence"] = engine.decode(r.get("evidence"))
    return rows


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
def top_deployers(*, since: int | None = None, limit: int = 50) -> list[dict]:
    """§41: what are the notable wallets deploying right now.

    Grouped in SQL rather than by walking alerts in Python -- the difference
    between one query and one per deployer, which is the N+1 shape this
    codebase has already paid for twice.
    """
    where, params = ["a.score IS NOT NULL"], []
    if since:
        where.append("a.sent_at >= ?")
        params.append(int(since))
    params.append(int(limit))
    return engine.query(
        f"SELECT a.chain, a.deployer, COUNT(*) AS alerts, "
        f"MAX(a.score) AS best_score, MAX(a.deployer_worth) AS worth, "
        f"MAX(a.sent_at) AS last_seen "
        f"FROM deployment_alerts a WHERE {' AND '.join(where)} "
        f"GROUP BY a.chain, a.deployer ORDER BY best_score DESC LIMIT ?",
        tuple(params))

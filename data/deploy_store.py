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


@safe(None)
def record_deployment(event: dict, resolution: dict | None = None,
                      *, excluded: tuple[str, str] | None = None,
                      stage: int = 1) -> int | None:
    """Store one deployment. Idempotent on (chain, token).

    Returns the row id. COALESCE throughout for the same reason
    `upsert_contract` uses it: a later poll that could not resolve a deployer
    must never blank the one an earlier pass found.
    """
    chain = event.get("chain")
    token = event.get("token")
    if not chain or not token:
        return None
    res = resolution or {}
    cols = ("pool", "symbol", "name", "deployer", "deploy_tx", "deployed_at",
            "source", "kind", "deployer_via", "quality", "factory",
            "fdv_usd", "liq_usd", "stage", "excluded", "exclude_detail")
    vals = [
        event.get("pool"), event.get("symbol"), event.get("name"),
        norm_address(chain, res.get("deployer")) if res.get("deployer") else None,
        res.get("tx"),
        event.get("deployed_at") or res.get("deployed_at"),
        event.get("source"), event.get("kind"),
        res.get("via"),
        # NULL rather than "unknown" when nothing was resolved, so COALESCE
        # leaves an earlier good verdict alone. Writing the literal string
        # made a failed re-read overwrite `high` with `unknown` -- a provider
        # having a bad minute silently downgrading a deployer we had already
        # confirmed, which is the "a failed lookup is not a finding" rule
        # losing to a default value.
        (res.get("quality") if res.get("deployer") else None),
        res.get("factory"),
        event.get("fdv_usd"), event.get("liq_usd"), stage,
        excluded[0] if excluded else None,
        excluded[1] if excluded else None,
    ]
    sets = ", ".join(f"{c}=COALESCE(excluded.{c}, deployments.{c})"
                     for c in cols)
    engine.execute(
        f"INSERT INTO deployments(chain,token,{','.join(cols)},detected_at) "
        f"VALUES(?,?,{','.join('?' * len(cols))},?) "
        f"ON CONFLICT (chain,token) DO UPDATE SET {sets}",
        (chain, token, *vals, event.get("detected_at") or _now()), write=True)
    row = engine.one("SELECT id FROM deployments WHERE chain=? AND token=?",
                     (chain, token))
    return (row or {}).get("id")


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

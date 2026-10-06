"""Why did nothing alert? A dry run that answers it without sending anything.

§8. The live system was producing zero alerts and there was no way to tell
which of a dozen reasons applied -- every rejection path did `continue` and
the reason went nowhere. §10 forbids tuning thresholds until that is legible,
so this is the thing that makes tuning possible rather than guesswork.

**It never sends.** Nothing here touches Telegram, and nothing here re-runs
enrichment: it reads deployments that have ALREADY been assessed and replays
the decision against each chat's current settings. So it is free to call, it
cannot double-spend a provider call, and it cannot deliver a card by accident.

The one thing it deliberately cannot do is explain a candidate that was never
enriched. A row sitting in the queue has no assessment to replay, and inventing
one would be the fabrication the rest of this codebase refuses -- the queue
metrics say how many are waiting and why, which is a different question.
"""
from __future__ import annotations

import time

from data import deploy_store, engine
from data.repo import safe
from intel import deploy_disposition as disposition
from services import deploy_intel, deploy_settings


def _rebuild(row: dict, alert: dict | None = None) -> dict:
    """The assessment shape, reconstructed from what was stored.

    Not a re-assessment. Everything here was written when the candidate was
    enriched; this only puts it back into the shape `disposition` reads, so
    the replayed verdict is the one that was actually reached.

    `alert` is passed in by the caller, which fetches every row's in one
    query. It used to be read here, per row -- see `explain` for the cost.
    """
    ev = {"chain": row.get("chain"), "token": row.get("token"),
          "symbol": row.get("symbol"), "kind": row.get("kind"),
          "liq_usd": row.get("liq_usd"), "source": row.get("source"),
          "deployed_at": row.get("deployed_at"),
          "detected_at": row.get("detected_at")}
    excluded = ((row.get("excluded"), row.get("exclude_detail") or "")
                if row.get("excluded") else None)

    # The DEPLOYMENT row carries what the scorer concluded, for every enriched
    # candidate. This used to read `deployment_alerts` instead -- a table with
    # a row only for deployments somebody was actually sent. So for every
    # candidate this function exists to explain, `score` and `trigger` came
    # back NULL and the verdict was always INSUFFICIENT_EVIDENCE / NO_TRIGGER,
    # whatever had really happened. The alert row is still read, but only for
    # the things that are genuinely alert-time facts.
    alert = alert or {}

    def pick(col, alert_col=None):
        """Prefer the stamped assessment; fall back to the alert row.

        Rows enriched before the assessment columns existed have NULL there
        and their alert row, if any, is all there is. Reporting those as
        unknown rather than inventing a verdict is the point.
        """
        v = row.get(col)
        return v if v is not None else alert.get(alert_col or col)

    return {
        "event": ev,
        "excluded": excluded,
        "resolution": {"deployer": row.get("deployer"),
                       "quality": row.get("quality"),
                       "role": row.get("deployer_role"),
                       "factory": row.get("factory")},
        "score": {"value": pick("score"), "band": pick("score_band", "band")},
        "trigger": pick("trigger_name", "trigger"),
        "worth": pick("deployer_worth"),
        "funding": {"usd": pick("funding_usd"),
                    "funder": alert.get("funder"),
                    "gap_seconds": alert.get("funding_gap_s")},
        "history": {"gap_days": pick("dormancy_days"),
                    "confidence": alert.get("dormancy_conf"),
                    "prior_deploys": alert.get("prior_deploys")},
        "_alerted": bool(alert),
        "_assessed": row.get("assessed_at") is not None,
        "_stage": row.get("stage"),
        "_status": row.get("status"),
        # The launchpad the worker attributed. Without it `for_chat` saw no
        # protocol at all, so every chat with a launchpad filter was replayed
        # as PROTOCOL_EXCLUDED for every candidate -- production reported one
        # chat 100 of 100 excluded while the worker's own live counts for the
        # same chat said 2 of 8.
        "protocol": {"protocol": row.get("protocol"),
                     "confidence": row.get("protocol_confidence")},
    }


@safe({"rows": [], "summary": {}})
def explain(limit: int = 100, chain: str | None = None) -> dict:
    """The last N enriched candidates, and what became of each. Sends nothing.

    Returns rows for a human to read and a summary for `/health` to lead with.
    """
    now = int(time.time())
    chats = deploy_settings.enabled_chats()
    rows = deploy_store.enriched_recent(limit=limit)
    if chain:
        rows = [r for r in rows if r.get("chain") == chain]

    # Two queries for the whole page, not two per row per chat.
    #
    # This function runs inside `/health`, which is polled. Measured against a
    # seeded store: 100 rows and 2 chats cost 232 of the endpoint's 254
    # queries -- 100 alert reads and 132 delivery checks -- and the total grew
    # with the number of listening chats, so adding a room made the health
    # check slower. Both are now one batched read each, and the verdicts are
    # identical because the delivery test is the same one.
    ids = [r["id"] for r in rows if r.get("id")]
    alerts_by_id = deploy_store.alert_rows_for(ids)
    delivered = deploy_store.delivered_for(ids)

    out, codes = [], []
    per_chat: dict = {}
    unassessed = 0
    for row in rows:
        item, assessed = _explain_row(row, alerts_by_id.get(row.get("id")),
                                      chats, delivered, now)
        if not assessed:
            unassessed += 1
        codes.append(item["disposition"])
        for cv in item["chats"]:
            key = str(cv["chat_id"])
            per_chat.setdefault(key, {})
            per_chat[key][cv["verdict"]] = per_chat[key].get(cv["verdict"], 0) + 1
        out.append(item)

    return {"rows": out,
            "summary": {**disposition.tally(codes),
                        "examined": len(out),
                        "enabled_chats": len(chats),
                        # Rows enriched before the assessment columns existed.
                        # Counted rather than hidden: their verdict is a
                        # reconstruction, and a panel that did not say so would
                        # be presenting a guess as a measurement.
                        "unassessed_legacy_rows": unassessed,
                        "per_chat": per_chat},
            "note": ("Replayed from stored assessments. Nothing was sent and "
                     "nothing was re-enriched. Candidates still waiting in the "
                     "queue have no assessment to explain -- see the queue "
                     "metrics for those.")}


def _explain_row(row: dict, alert: dict | None, chats: list, delivered: set,
                 now: int) -> tuple[dict, bool]:
    """One candidate: its stamped verdict and what each chat would decide.

    Shared by the page-of-rows view and the single deployment detail, so the
    two can never describe the same deployment differently.
    """
    a = _rebuild(row, alert)
    # The stamped verdict is the one the worker actually reached, with the
    # live assessment in front of it. Recomputing it from the row can only
    # be a worse copy, so it is the fallback for rows written before the
    # assessment columns existed.
    code = row.get("disposition")
    why = row.get("disposition_why") or ""
    if not code:
        code, why = disposition.candidate(a, enabled_chats=len(chats))

    chat_view = []
    for c in chats:
        # The chat's OWN trigger, not the one stamped under `_widest` --
        # the same §4 conflation the worker fixes, and a diagnostic that
        # disagreed with the worker would be worse than none.
        trig = deploy_intel.trigger_for(a, c["settings"])
        dup = bool(trig) and (row["id"], c["chat_id"], trig) in delivered
        verdict, cwhy = disposition.for_chat(a, c["settings"],
                                             already_sent=dup,
                                             trigger=trig)
        chat_view.append({"chat_id": c["chat_id"], "verdict": verdict,
                          "why": cwhy})

    item = {
        "id": row["id"], "chain": row.get("chain"),
        "token": row.get("token"), "symbol": row.get("symbol"),
        "source": row.get("first_source") or row.get("source"),
        "kind": row.get("kind"),
        "status": row.get("status"), "stage": row.get("stage"),
        "deployer": row.get("deployer"),
        "deployer_role": row.get("deployer_role"),
        "deployer_quality": row.get("quality"),
        "liq_usd": row.get("liq_usd"),
        "priority": row.get("priority"),
        "effective_priority": round(
            deploy_store.effective_priority(row, now), 1),
        "age_seconds": (now - int(row["detected_at"])
                        if row.get("detected_at") else None),
        "attempts": row.get("attempts"),
        "last_error": row.get("last_error"),
        "score": (a["score"] or {}).get("value"),
        "trigger": a.get("trigger"),
        "worth": a.get("worth"),
        "funding_usd": (a.get("funding") or {}).get("usd"),
        "dormancy_days": (a.get("history") or {}).get("gap_days"),
        "excluded": row.get("excluded"),
        "disposition": code,
        "why": why,
        "chats": chat_view,
    }
    return item, bool(a.get("_assessed"))


# The pipeline, in order, with the stored fact that says each step happened.
# Part 32. Read off the row -- nothing is recomputed -- so a stage is DONE only
# when something was written for it, and a step the row has no record of is
# NOT REACHED rather than assumed.
PIPELINE = [
    ("DETECT", "a feed saw this token"),
    ("STORE", "the event was written"),
    ("CLASSIFY", "cheap checks: established token, stale, refuted creation"),
    ("DEPLOYER", "who deployed it"),
    ("ENRICH", "wealth, funding and history were read"),
    ("TRADEABILITY", "a route was looked for"),
    ("RISK", "authorities and contract state were read"),
    ("TRIGGER", "a trigger describes it"),
    ("ACTIONABILITY", "something to act on, not only to record"),
    ("TELEGRAM", "a card was delivered"),
]
_MEANING = dict(PIPELINE)


def pipeline_trail(row: dict, alerts_sent: int = 0) -> tuple[list, dict | None]:
    """Each stage DONE / STOPPED / UNKNOWN / PENDING / NOT_REACHED, and the
    first place it did not go on.

    PENDING is the queue -- a row still waiting has not been refused anything.
    A provider that could not answer is UNKNOWN with its reason, never a
    STOPPED: a coverage gap is not a rejection.
    """
    from intel import deploy_resolution as _rs
    status = (row.get("status") or "RAW").upper()
    excluded = (row.get("excluded") or "").upper()
    waiting = status in ("RAW", "QUEUED")
    enriched = (status in ("ENRICHED", "FILTERED", "ALERTED")
                or (row.get("stage") or 1) >= 3)
    trail: list = []
    halted = [False]

    def add(name, state, detail=""):
        if halted[0]:
            state, detail = "NOT_REACHED", ""
        trail.append({"stage": name, "state": state, "detail": detail or "",
                      "meaning": _MEANING[name]})
        if state in ("STOPPED", "UNKNOWN", "PENDING"):
            halted[0] = True

    add("DETECT", "DONE",
        f"{row.get('source') or 'feed'} · {(row.get('kind') or 'event').replace('_', ' ')}")
    add("STORE", "DONE")
    refuted = (row.get("creation_state") or "").upper() == "CREATION_REFUTED"
    if excluded == "ESTABLISHED_TOKEN" or refuted:
        add("CLASSIFY", "STOPPED", row.get("exclude_detail") or (
            "the contract existed before this event: not a new launch"
            if refuted else "an established token, not a new launch"))
    elif excluded == "STALE" and not enriched:
        add("CLASSIFY", "STOPPED", row.get("exclude_detail")
            or "went stale waiting for enrichment")
    else:
        add("CLASSIFY", "DONE")
    res = row.get("resolution")
    if row.get("deployer"):
        add("DEPLOYER", "DONE", f"via {row.get('deployer_via') or 'resolution'}")
    elif waiting:
        add("DEPLOYER", "PENDING", "still in the enrichment queue")
    elif res and not _rs.evaluable(res):
        add("DEPLOYER", "UNKNOWN",
            f"{_rs.label(res)} — a coverage gap, not a rejection")
    else:
        add("DEPLOYER", "STOPPED", _rs.label(res) if res else "no deployer recorded")
    if enriched:
        add("ENRICH", "DONE")
    elif waiting:
        add("ENRICH", "PENDING", "still in the enrichment queue")
    else:
        add("ENRICH", "STOPPED", row.get("last_error") or status.lower())
    trad = (row.get("tradeability") or "").upper()
    if not trad:
        add("TRADEABILITY", "UNKNOWN", "not recorded")
    elif trad == "NOT_TRADEABLE" or excluded == "NOT_TRADEABLE":
        add("TRADEABILITY", "STOPPED", "no tradeable route")
    else:
        add("TRADEABILITY", "DONE", trad.replace("_", " ").lower())
    risk = row.get("risk_level")
    add("RISK", "DONE" if risk else "UNKNOWN", risk or "not recorded")
    trig = row.get("trigger_name")
    add("TRIGGER", "DONE" if trig else "STOPPED",
        trig or "no trigger describes it")
    act = (row.get("actionability") or "").upper()
    if act == "ACTIONABLE":
        add("ACTIONABILITY", "DONE", row.get("actionability_why") or "")
    elif act:
        why = row.get("actionability_why") or ""
        add("ACTIONABILITY", "STOPPED",
            act.replace("_", " ").lower() + (f" — {why}" if why else ""))
    else:
        add("ACTIONABILITY", "UNKNOWN", "not recorded")
    if alerts_sent:
        add("TELEGRAM", "DONE",
            f"{alerts_sent} card{'s' if alerts_sent != 1 else ''} delivered")
    else:
        add("TELEGRAM", "STOPPED",
            row.get("disposition_why") or row.get("disposition") or "not sent")
    first = next((t for t in trail
                  if t["state"] in ("STOPPED", "UNKNOWN", "PENDING")), None)
    return trail, first


@safe({"ok": False, "reason": "could not read this deployment"})
def explain_one(chain: str, token: str) -> dict:
    """One deployment, end to end: evidence, the pipeline, and every chat.

    The deployment detail page. Stored rows only; sends nothing, enriches
    nothing -- the same promise as `explain`.
    """
    from data.models import norm_address
    now = int(time.time())
    addr = norm_address(chain, token)
    row = engine.one("SELECT * FROM deployments WHERE chain=? AND token=?",
                     (chain, addr))
    if not row:
        return {"ok": False,
                "reason": "detection has no record of this token"}
    chats = deploy_settings.enabled_chats()
    alerts = engine.query(
        "SELECT id, chat_id, trigger, sent_at, message_id FROM "
        "deployment_alerts WHERE deployment_id=? ORDER BY sent_at DESC",
        (row["id"],)) or []
    delivered = deploy_store.delivered_for([row["id"]])
    item, assessed = _explain_row(
        row, (deploy_store.alert_rows_for([row["id"]]) or {}).get(row["id"]),
        chats, delivered, now)
    sent = sum(1 for a in alerts if a.get("message_id") is not None)
    trail, first = pipeline_trail(row, alerts_sent=sent)
    evidence = {k: row.get(k) for k in (
        "detected_at", "deployed_at", "source", "kind", "pool", "deploy_tx",
        "protocol", "protocol_confidence", "protocol_method", "deployer",
        "deployer_via", "quality", "deployer_role", "resolution",
        "resolution_detail", "creation_state", "fdv_usd", "liq_usd",
        "deployer_worth", "funding_usd", "dormancy_days", "score",
        "score_band", "trigger_name", "tradeability", "risk_level",
        "actionability", "actionability_why", "disposition",
        "disposition_why", "funnel_stage", "funnel_detail", "excluded",
        "exclude_detail", "attempts", "last_error", "name")}
    evidence["risk_flags"] = engine.decode(row.get("risk_flags")) or []
    # THE TICKER, the same way the list that links here gets one. The launch
    # feed often has no symbol at the moment it detects a pool, so
    # `deployments.symbol` is NULL on most rows -- the LIST fills it from
    # `tokens` through `fill_symbols`, and this page did not, so clicking
    # "$SOME" opened a header reading "Deployment". A row that already
    # carries one keeps it.
    try:
        from services import query_service as _qs
        _qs.fill_symbols([item])
    except Exception:                                        # noqa: BLE001
        pass
    return {"ok": True, **item, "assessed": assessed, "evidence": evidence,
            "pipeline": trail, "first_stop": first,
            # Delivered or refused, never the Telegram message id itself.
            "alerts": [{"id": a["id"], "chat_id": a["chat_id"],
                        "trigger": a.get("trigger"), "sent_at": a.get("sent_at"),
                        "delivered": a.get("message_id") is not None}
                       for a in alerts],
            "enabled_chats": len(chats),
            "note": ("Replayed from the stored row. Nothing was sent and "
                     "nothing was re-enriched to draw this page.")}


#: What `summary` is allowed to serve from memory, in seconds.
#:
#: Ten minutes, matching `deploy_store.RESOLUTION_TTL`, because this is
#: the same kind of figure: a slow-moving diagnostic read by a polled
#: endpoint.
SUMMARY_TTL = 600
_summary_cache: dict = {"at": 0.0, "limit": None, "value": None}


@safe({})
def summary(limit: int = 100, fresh: bool = False) -> dict:
    """Just the counts, for the health panel.

    CACHED, BECAUSE IT BUILDS A HUNDRED EXPLANATIONS TO RETURN SIX
    NUMBERS. `explain` replays each row through the disposition rules to
    say why it stopped where it did, and this throws all of that away
    and keeps the tally. Measured on production once /health timed its
    own calls: 1,896ms, the single largest item in a 3.7s status check
    that the dashboard polls.

    The counts move by a handful of rows a minute, so paying for them
    per request was buying precision nobody can see at a price
    everything else waits behind. `fresh=True` forces the read for a
    caller that genuinely needs this second's answer.
    """
    now = time.time()
    if (not fresh and _summary_cache["value"] is not None
            and _summary_cache["limit"] == limit
            and now - _summary_cache["at"] < SUMMARY_TTL):
        return _summary_cache["value"]
    value = (explain(limit=limit) or {}).get("summary") or {}
    _summary_cache.update(at=now, limit=limit, value=value)
    return value

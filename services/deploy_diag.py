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
        a = _rebuild(row, alerts_by_id.get(row.get("id")))
        if not a.get("_assessed"):
            unassessed += 1
        # The stamped verdict is the one the worker actually reached, with the
        # live assessment in front of it. Recomputing it from the row can only
        # be a worse copy, so it is the fallback for rows written before the
        # assessment columns existed.
        code = row.get("disposition")
        why = row.get("disposition_why") or ""
        if not code:
            code, why = disposition.candidate(a, enabled_chats=len(chats))
        codes.append(code)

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
            key = str(c["chat_id"])
            per_chat.setdefault(key, {})
            per_chat[key][verdict] = per_chat[key].get(verdict, 0) + 1

        out.append({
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
        })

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


@safe({})
def summary(limit: int = 100) -> dict:
    """Just the counts, for the health panel."""
    return (explain(limit=limit) or {}).get("summary") or {}

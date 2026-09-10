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
from services import deploy_settings


def _rebuild(row: dict) -> dict:
    """The assessment shape, reconstructed from what was stored.

    Not a re-assessment. Everything here was written when the candidate was
    enriched; this only puts it back into the shape `disposition` reads, so
    the replayed verdict is the one that was actually reached.
    """
    ev = {"chain": row.get("chain"), "token": row.get("token"),
          "symbol": row.get("symbol"), "kind": row.get("kind"),
          "liq_usd": row.get("liq_usd"), "source": row.get("source"),
          "deployed_at": row.get("deployed_at"),
          "detected_at": row.get("detected_at")}
    excluded = ((row.get("excluded"), row.get("exclude_detail") or "")
                if row.get("excluded") else None)

    # The alert row, when one was written, carries what the scorer concluded.
    alert = engine.one(
        "SELECT * FROM deployment_alerts WHERE deployment_id=? "
        "ORDER BY sent_at DESC LIMIT 1", (row.get("id"),)) or {}
    return {
        "event": ev,
        "excluded": excluded,
        "resolution": {"deployer": row.get("deployer"),
                       "quality": row.get("quality"),
                       "role": row.get("deployer_role"),
                       "factory": row.get("factory")},
        "score": {"value": alert.get("score"), "band": alert.get("band")},
        "trigger": alert.get("trigger"),
        "worth": alert.get("deployer_worth"),
        "funding": {"usd": alert.get("funding_usd"),
                    "funder": alert.get("funder"),
                    "gap_seconds": alert.get("funding_gap_s")},
        "history": {"gap_days": alert.get("dormancy_days"),
                    "confidence": alert.get("dormancy_conf"),
                    "prior_deploys": alert.get("prior_deploys")},
        "_alerted": bool(alert),
        "_stage": row.get("stage"),
        "_status": row.get("status"),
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

    out, codes = [], []
    per_chat: dict = {}
    for row in rows:
        a = _rebuild(row)
        code, why = disposition.candidate(a, enabled_chats=len(chats))
        codes.append(code)

        chat_view = []
        for c in chats:
            dup = bool(a.get("trigger")) and deploy_store.already_alerted(
                row["id"], c["chat_id"], a["trigger"])
            verdict, cwhy = disposition.for_chat(a, c["settings"],
                                                 already_sent=dup)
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
                        "per_chat": per_chat},
            "note": ("Replayed from stored assessments. Nothing was sent and "
                     "nothing was re-enriched. Candidates still waiting in the "
                     "queue have no assessment to explain -- see the queue "
                     "metrics for those.")}


@safe({})
def summary(limit: int = 100) -> dict:
    """Just the counts, for the health panel."""
    return (explain(limit=limit) or {}).get("summary") or {}

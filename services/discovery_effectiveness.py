"""Which discovery source finds wallets that turn out to be worth knowing?

Section 27. RayTrack first meets a wallet through a Telegram `/scan`, a
dashboard Discovery run, `/toptraders`, or an alert. This counts, per
source and per period of FIRST discovery, how many of those wallets later
reached:

  * MEASURED or better on the evidence ladder,
  * PROVEN or NOTABLE,
  * positive expectancy over at least `CONCERN_MIN_POSITIONS` graded
    positions (the quality engine's own minimum for a concern -- a $9
    "expectancy" over two positions is not a finding),
  * useful signal quality (USEFUL or better),
  * repeat appearances across strong plays (two or more distinct watched
    tokens that reached a milestone or closed a winner, or winner
    archaeology's early buyers).

IT COMPUTES NOTHING NEW ABOUT A WALLET. Every verdict is
`services/wallet_quality.assess`'s, copied onto `wallet_classes` by the
cleanup's classification run (`services/wallet_cleanup.preview`), with the
first sighting's provenance beside it. This module only groups and counts,
deterministically -- no learning, no model, no weights. So the report is as
of the last classification run, and says when that was.

UNKNOWN IS NOT FAILURE. A wallet with no recorded trades has no ledger to
judge; it is counted as discovered and as `without_record`, and the rates
are given over BOTH denominators -- of everything discovered, and of the
wallets with a record -- so a source whose wallets RayTrack never saw trade
does not read as a source that finds bad wallets.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe

#: The four sources the section names, then everything else.
SOURCES = ("SCAN", "DISCOVERY", "TOP_TRADERS", "ALERT", "OTHER", "UNKNOWN")
SOURCE_LABELS = {"SCAN": "/scan (Telegram)", "DISCOVERY": "Discovery (dashboard)",
                 "TOP_TRADERS": "/toptraders", "ALERT": "Alerts",
                 "OTHER": "Tracking / manual / other",
                 "UNKNOWN": "No sighting recorded"}
PERIODS = (("7d", 7), ("30d", 30), ("90d", 90), ("all", None))
#: "Repeat" means at least this many distinct strong plays.
REPEAT_MIN = 2


def source_of(obs_source: str | None, evidence: dict | None) -> str:
    """The discovery source of one sighting, from what the writer stored.

    A Discovery sighting carries `scan_source` in its evidence
    (`wallet_discovery.discovery_provenance`): TELEGRAM is a `/scan`,
    DASHBOARD (or absent -- `_run_provenance` defaults it) is a Discovery
    run. `/toptraders` is credited whether its writer names itself as the
    observation source or as the scan source.
    """
    s = str(obs_source or "").upper()
    ev = evidence or {}
    scan = str(ev.get("scan_source") or "").upper()
    if s in ("TOP_TRADERS", "TOPTRADERS") or scan in ("TOP_TRADERS",
                                                      "TOPTRADERS"):
        return "TOP_TRADERS"
    if s == "WATCH_ALERT":
        return "ALERT"
    if s == "SCAN":
        return "SCAN"            # the legacy name older rows carry
    if s == "WALLET_DISCOVERY":
        return "SCAN" if scan == "TELEGRAM" else "DISCOVERY"
    return "OTHER" if s else "UNKNOWN"


def _pct(n, d):
    return round(100.0 * n / d, 1) if d else None


@safe({})
def report() -> dict:
    """Every source, every period, from the stored classification."""
    from services import wallet_quality as wq
    last = engine.one(
        "SELECT id, state, finished_at FROM wallet_cleanup_runs WHERE "
        "state IN ('previewed','applied') ORDER BY id DESC LIMIT 1")
    now = int(time.time())
    measured = wq.EVIDENCE_RANK[wq.RANKING_GATE]
    proven = wq.EVIDENCE_RANK["PROVEN"]
    useful = wq.SIGNAL_RANK["USEFUL"]
    periods = {}
    for name, days in PERIODS:
        where, args = "", []
        if days:
            where, args = "WHERE first_seen_at >= ?", [now - days * 86400]
        rows = engine.query(
            "SELECT COALESCE(first_source, 'UNKNOWN') AS source, "
            "COUNT(*) AS discovered, "
            "SUM(CASE WHEN evidence_rank IS NOT NULL THEN 1 ELSE 0 END) "
            "AS with_record, "
            "SUM(CASE WHEN evidence_rank >= ? THEN 1 ELSE 0 END) AS measured, "
            "SUM(CASE WHEN evidence_rank >= ? THEN 1 ELSE 0 END) AS proven, "
            "SUM(CASE WHEN expectancy_usd > 0 AND graded_positions >= ? "
            "THEN 1 ELSE 0 END) AS positive_expectancy, "
            "SUM(CASE WHEN signal_rank >= ? THEN 1 ELSE 0 END) AS useful_signal, "
            "SUM(CASE WHEN strong_plays >= ? THEN 1 ELSE 0 END) AS repeat_strong "
            f"FROM wallet_classes {where} "
            "GROUP BY COALESCE(first_source, 'UNKNOWN')",
            tuple([measured, proven, wq.CONCERN_MIN_POSITIONS, useful,
                   REPEAT_MIN] + args)) or []
        by = {r["source"]: r for r in rows}
        out = []
        for src in SOURCES:
            r = by.get(src) or {}
            disc = int(r.get("discovered") or 0)
            rec = int(r.get("with_record") or 0)
            counts = {k: int(r.get(k) or 0) for k in (
                "measured", "proven", "positive_expectancy", "useful_signal",
                "repeat_strong")}
            out.append({
                "source": src, "label": SOURCE_LABELS[src],
                "discovered": disc, "with_record": rec,
                "without_record": disc - rec,
                "measured_or_better": counts["measured"],
                "proven_or_notable": counts["proven"],
                "positive_expectancy": counts["positive_expectancy"],
                "useful_signal": counts["useful_signal"],
                "repeat_strong_plays": counts["repeat_strong"],
                "pct_of_discovered": {k: _pct(v, disc)
                                      for k, v in counts.items()},
                "pct_of_with_record": {k: _pct(v, rec)
                                       for k, v in counts.items()},
            })
        periods[name] = out
    return {
        "periods": periods, "sources": list(SOURCES),
        "as_of": (last or {}).get("finished_at"),
        "classification_run": (last or {}).get("id"),
        "basis": ("Counts wallets by the source and time of their FIRST "
                  "sighting, against the quality engine's verdicts as of the "
                  "last classification run (Cleanup preview)."),
        "note": ("Rates are given over everything discovered and over the "
                 "wallets with a recorded trading record: a wallet RayTrack "
                 "never saw trade is unknown, not a miss."
                 + ("" if last else " No classification run yet -- run a "
                    "Cleanup preview first; until then every count is 0 "
                    "because nothing has been classified, not because the "
                    "sources found nothing.")),
        "definitions": {
            "measured_or_better": f"evidence {wq.RANKING_GATE} or above",
            "proven_or_notable": "evidence PROVEN or above (NOTABLE, "
                                 "EXCEPTIONAL)",
            "positive_expectancy": (f"lifetime expectancy > $0 over "
                                    f"{wq.CONCERN_MIN_POSITIONS}+ graded "
                                    f"positions"),
            "useful_signal": "signal quality USEFUL or better",
            "repeat_strong_plays": (f"{REPEAT_MIN}+ distinct strong plays "
                                    f"(watched tokens at a 2x+ milestone or "
                                    f"a WINNER, or winner archaeology)"),
        },
    }

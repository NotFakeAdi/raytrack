"""What RayTrack actually holds, per component, said out loud.

`data_quality = "thin"` is one word for six different situations, and the six
are not interchangeable: a wallet with no trades and a wallet with no funding
edges are both "thin" and nothing downstream can tell them apart. §24 asks for
component coverage instead, and this is that.

## The finding this module exists to report

An audit of the ingestion path (2026-09-09) found that most of the activity
schema **has no writer at all**:

| Table | Written by | Populated |
|---|---|---|
| `wallet_observations` | `repo.record_alert` | yes, every alert |
| `alerts`, `alert_intel` | `data.record.watch_alert` | yes |
| `trades` | `repo.ingest_trade` | **buys only** -- one per alerted buy that had a USD value |
| `positions` | folded from those buys | never closes: no sell is ever ingested |
| `transactions` | `repo.record_transaction` | **no caller** |
| `transaction_events` | -- | **no writer** |
| `token_transfers` | `repo.record_transfer` | **no caller** |
| `swaps` | `repo.record_swap` | **no caller** |
| `funding_edges` | `intel.funding.record_edge` | **no caller** |
| `wallet_relationships` | `intel.relations.record` | **no caller** |

Everything downstream of an empty table returns None and says "not enough
evidence", which is correct and is also indistinguishable from "we looked and
this wallet is unremarkable". That ambiguity is the actual bug: the scores are
honest, and the ABSENCE of an explanation for them is not.

So nothing here fabricates coverage to make a page look fuller. It reports the
gap by name, per component, so a reader can tell "we have no opinion" from "we
have no data" — and so a future ingestion pass has a number to move.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe

# The components a reader actually asks about, in the order they are shown.
# Each names the table it is measured from, because a coverage figure whose
# source is not obvious is a coverage figure nobody can check.
COMPONENTS = ("history", "trades", "positions", "funding", "relationships",
              "first_activity")

# What each component is worth to a wallet being judgeable at all. Used only
# for the single roll-up figure; the per-component detail is what matters and
# is never collapsed away.
WEIGHTS = {"history": 25, "trades": 25, "positions": 20, "funding": 10,
           "relationships": 10, "first_activity": 10}

# The five words. Deliberately the brief's vocabulary (§34) rather than a
# private one, so the dashboard, the export and the card all say the same thing.
VERIFIED, HIGH, PARTIAL, LOW, NONE = ("VERIFIED", "HIGH", "PARTIAL", "LOW",
                                      "NONE")


def _band(fraction: float | None) -> str:
    if fraction is None:
        return NONE
    if fraction >= 0.9:
        return HIGH
    if fraction >= 0.5:
        return PARTIAL
    if fraction > 0:
        return LOW
    return NONE


@safe({})
def for_wallet(chain: str, wallet: str) -> dict:
    """Per-component coverage for one wallet, with the reason for each.

    Six bounded counts. Called from the dossier, which is allowed to be
    expensive; the list pages read the single stored `data_quality` word.
    """
    addr = norm_address(chain, wallet)
    w = engine.one("SELECT tx_count, tx_count_exact, first_tx_ts, worth_usd "
                   "FROM wallets WHERE chain=? AND address=?",
                   (chain, addr)) or {}
    t = engine.one("SELECT COUNT(*) AS n, "
                   "SUM(CASE WHEN side='sell' THEN 1 ELSE 0 END) AS sells, "
                   "SUM(CASE WHEN usd IS NOT NULL THEN 1 ELSE 0 END) AS priced "
                   "FROM trades WHERE chain=? AND wallet=?",
                   (chain, addr)) or {}
    p = engine.one("SELECT COUNT(*) AS n, "
                   "SUM(CASE WHEN closed_ts IS NOT NULL THEN 1 ELSE 0 END) AS closed "
                   "FROM positions WHERE chain=? AND wallet=?",
                   (chain, addr)) or {}
    f = engine.one("SELECT COUNT(*) AS n FROM funding_edges "
                   "WHERE chain=? AND dst=?", (chain, addr)) or {}
    r = engine.one("SELECT COUNT(*) AS n FROM wallet_relationships "
                   "WHERE chain=? AND (wallet_a=? OR wallet_b=?)",
                   (chain, addr, addr)) or {}
    o = engine.one("SELECT COUNT(*) AS n, MIN(observed_at) AS first "
                   "FROM wallet_observations WHERE chain=? AND wallet=?",
                   (chain, addr)) or {}

    trades, sells = t.get("n") or 0, t.get("sells") or 0
    positions, closed = p.get("n") or 0, p.get("closed") or 0

    out: dict = {}

    # 1. History. `tx_count_exact` is the whole distinction: a floor from a
    #    paged read that stopped is not a count.
    txs = w.get("tx_count")
    out["history"] = {
        "state": (NONE if not txs else
                  VERIFIED if w.get("tx_count_exact") else PARTIAL),
        "detail": ("no transaction history read" if not txs else
                   f"{int(txs):,} transactions, exact"
                   if w.get("tx_count_exact") else
                   f"at least {int(txs):,} transactions — the explorer stopped "
                   f"paging before the end"),
        "value": txs,
    }

    # 2. Trades. The honest answer is usually "buys only", and saying that is
    #    the point: every wallet looks like it never sells otherwise.
    out["trades"] = {
        "state": NONE if not trades else (PARTIAL if not sells else HIGH),
        "detail": ("no trade recorded — RayTrack ingests a trade only from an "
                   "alerted buy" if not trades else
                   f"{trades} buys, no sells — sells are not ingested, so "
                   f"nothing here closes" if not sells else
                   f"{trades} trades ({sells} sells), "
                   f"{t.get('priced') or 0} priced"),
        "value": trades,
    }

    # 3. Positions. A position that never closes cannot be graded, and every
    #    win rate and realised figure downstream depends on one that has.
    out["positions"] = {
        "state": NONE if not positions else (PARTIAL if not closed else HIGH),
        "detail": ("no position derived" if not positions else
                   f"{positions} open, none closed — win rate, realised PnL "
                   f"and profit capture need a closed position"
                   if not closed else
                   f"{positions} positions, {closed} closed and gradeable"),
        "value": positions,
    }

    # 4/5. Funding and relationships. Both tables currently have no writer, so
    #      this is nearly always NONE — and it says so rather than leaving the
    #      Connections panel to imply the wallet has no connections.
    out["funding"] = {
        "state": HIGH if (f.get("n") or 0) else NONE,
        "detail": (f"{f['n']} funding edge(s)" if f.get("n") else
                   "no funding edges — nothing currently writes them"),
        "value": f.get("n") or 0,
    }
    out["relationships"] = {
        "state": HIGH if (r.get("n") or 0) else NONE,
        "detail": (f"{r['n']} relationship(s)" if r.get("n") else
                   "no relationships derived for this wallet yet"),
        "value": r.get("n") or 0,
    }

    # 6. First activity. "First-ever" is the claim most likely to be quoted
    #    back as fact, so it gets the strictest reading.
    out["first_activity"] = {
        "state": (VERIFIED if (w.get("first_tx_ts") and w.get("tx_count_exact"))
                  else PARTIAL if (w.get("first_tx_ts") or o.get("first"))
                  else NONE),
        "detail": ("nothing recorded" if not (w.get("first_tx_ts") or o.get("first"))
                   else "first transaction is exact"
                   if (w.get("first_tx_ts") and w.get("tx_count_exact"))
                   else "the earliest thing we HOLD, not the earliest there is"),
        "value": w.get("first_tx_ts") or o.get("first"),
    }

    have = sum(WEIGHTS[k] for k in COMPONENTS
               if out[k]["state"] in (VERIFIED, HIGH))
    part = sum(WEIGHTS[k] * 0.5 for k in COMPONENTS
               if out[k]["state"] == PARTIAL)
    score = (have + part) / sum(WEIGHTS.values()) * 100.0

    return {
        "components": out,
        "score": round(score, 1),
        "band": _band(score / 100.0),
        "observations": o.get("n") or 0,
        "gaps": [f"{k}: {out[k]['detail']}" for k in COMPONENTS
                 if out[k]["state"] in (NONE, LOW)],
        "note": ("Coverage is about OUR data, not about the wallet. A component "
                 "at NONE means we hold nothing, which is different from having "
                 "looked and found nothing."),
    }


# How the system-wide report describes each table: what fills it, and what
# stops working when it is empty. Written here rather than derived, because the
# useful half is the consequence and no query knows it.
SOURCES = {
    "wallet_observations": ("every alert, plus the holders a scan flagged",
                            "the permanent record itself"),
    "alerts": ("every alert fired", "signal history and performance"),
    "alert_intel": ("the reasoning behind each alert, frozen at alert time",
                    "dormancy verdicts, gap statistics, buy significance"),
    "alert_performance": ("the follow-up worker, per horizon",
                          "every win rate and ROI figure"),
    "trades": ("one buy per alerted buy that carried a USD value",
               "trade counts, and everything positions are built from"),
    "positions": ("folded from those buys",
                  "win rate, realised PnL, hold time, profit capture"),
    "transactions": ("nothing — `repo.record_transaction` has no caller",
                     "bot and machine scores, which need 30 transactions"),
    "transaction_events": ("nothing — no writer exists",
                           "the swap decoder, and therefore sells"),
    "token_transfers": ("nothing — `repo.record_transfer` has no caller",
                        "transfer-based relationship inference"),
    "swaps": ("nothing — `repo.record_swap` has no caller",
              "decoded trades, and therefore sells"),
    "funding_edges": ("nothing — `intel.funding.record_edge` has no caller",
                      "funding links and first non-CEX funder"),
    "wallet_relationships": ("the co-trading pass over observations",
                             "the Connections panel"),
    "wallet_clusters": ("nothing — `intel.relations.save_cluster` has no caller",
                        "cluster views"),
}


@safe({})
def system() -> dict:
    """What the whole store holds, and what each gap costs.

    One COUNT per table. Shown on the System page so the answer to "why is
    every bot score a dash" is one click away rather than a code read.
    """
    rows = []
    for table, (writer, affects) in SOURCES.items():
        n = (engine.one(f"SELECT COUNT(*) AS n FROM {table}") or {}).get("n")
        rows.append({"table": table, "rows": n, "written_by": writer,
                     "affects": affects,
                     "state": HIGH if (n or 0) > 0 else NONE})

    sells = (engine.one("SELECT COUNT(*) AS n FROM trades "
                        "WHERE side='sell'") or {}).get("n") or 0
    closed = (engine.one("SELECT COUNT(*) AS n FROM positions "
                         "WHERE closed_ts IS NOT NULL") or {}).get("n") or 0
    scored_bot = (engine.one("SELECT COUNT(*) AS n FROM wallet_scores "
                             "WHERE kind='bot' AND score IS NOT NULL")
                  or {}).get("n") or 0

    # The consequences, stated rather than left to be inferred from a table of
    # zeroes. This is the part somebody reads.
    limits = []
    if not sells:
        limits.append("No sell has ever been ingested, so no position closes: "
                      "win rate, realised PnL, hold time and profit capture "
                      "are structurally unavailable, not merely empty.")
    if not closed:
        limits.append("No closed position exists, so the Trust score's largest "
                      "component cannot be measured for any wallet.")
    if not scored_bot:
        limits.append("No bot score has been computed, because `transactions` "
                      "is empty. Bot exclusion is therefore inert — it hides "
                      "nothing, and nothing is being wrongly hidden either.")

    return {"tables": rows, "limits": limits, "generated_at": int(time.time()),
            "note": ("Measured from row counts, not from configuration. A table "
                     "at zero has no writer or has never been reached.")}

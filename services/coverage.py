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
| `trades` | `repo.ingest_trade` | alerted buys, and since 2026-09-15 every tracked wallet's webhook buy AND sell |
| `positions` | folded from those trades | closes for tracked wallets; still never for untracked ones |
| `transactions` | `repo.record_transaction` | tracked wallets' signed transactions, from the webhook |
| `transaction_events` | -- | **no writer** |
| `token_transfers` | `repo.record_flow`, from the webhook | tracked wallets, since 2026-09-18 |
| `swaps` | `repo.record_swap` | **no caller** |
| `funding_edges` | `repo.record_funding`, from the webhook | tracked wallets, since 2026-09-18 |
| `wallet_relationships` | `intel.relations.record` | the co-trading pass, and the funding-cluster pass since .198 |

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

# A SIXTH, and it is not a coverage band: it is what to say when the COUNT
# itself failed. NONE means "this table is empty", which is a finding; a
# refused store is not one, and rendering it as NONE put the page that
# exists to name gaps in the position of inventing them.
UNREAD = "UNREAD"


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
        "detail": ("no trade recorded — RayTrack records trades from alerted "
                   "buys and from the swaps of wallets it tracks"
                   if not trades else
                   f"{trades} buys, no sells — no sell recorded for this "
                   f"wallet, so nothing here closes" if not sells else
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
    "trades": ("alerted buys, plus every buy and sell of a tracked wallet "
               "from the webhook, plus the bounded history backfill of any "
               "wallet somebody investigated (v35)",
               "trade counts, and everything positions are built from"),
    "positions": ("folded from those trades",
                  "win rate, realised PnL, hold time, profit capture"),
    "transactions": ("tracked wallets' signed transactions, from the webhook",
                     "bot and machine scores, which need 30 transactions"),
    "transaction_events": ("nothing — no writer exists",
                           "the swap decoder, and therefore sells"),
    "token_transfers": ("the Helius webhook, for tracked wallets, and the "
                        "history backfill for investigated ones: transfers, "
                        "airdrops, claims and mints that were not trades",
                        "airdrops, free value, and transfer-based inference"),
    "swaps": ("nothing — `repo.record_swap` has no caller",
              "decoded trades, and therefore sells"),
    "funding_edges": ("the Helius webhook, for tracked wallets, and the "
                      "history backfill for investigated ones: native and "
                      "stablecoin movement that was not a trade",
                      "funding links, first non-CEX funder, freshie evidence"),
    # BOTH passes, because both write it. Naming one sent anybody asking
    # "why is Connections empty" to look at half the machinery -- and the
    # funding pass is the half that runs on EVM, where the co-trading pass
    # has the least to work with.
    "wallet_relationships": ("the co-trading pass "
                             "(`wallet_intel.derive_cotrading`) and the "
                             "funding pass "
                             "(`wallet_intel.derive_funding_relationships`), "
                             "both through `intel.relations.record`",
                             "the Connections panel"),
    "wallet_clusters": ("the funding-cluster pass "
                        "(`wallet_intel.derive_clusters`, .198), over the "
                        "funding edges the webhook and the backfill write",
                        "cluster views"),
}


@safe({})
def system() -> dict:
    """What the whole store holds, and what each gap costs.

    One COUNT per table. Shown on the System page so the answer to "why is
    every bot score a dash" is one click away rather than a code read.
    """
    # ONE QUERY, not one per table. Fourteen COUNTs on a page poll is the
    # N+1 the Database page already removed; a UNION ALL of counts is one
    # round trip and one plan.
    #
    # And a COUNT THAT FAILED IS NOT A ZERO. `engine.one` returns None when
    # the store refuses, and `.get("n")` on `{}` gave None, which the state
    # below read as NONE -- so a refused store rendered as "this table is
    # empty" on the one page whose whole job is to say which tables are
    # empty. `rows=None` with its own state keeps the two apart.
    counts: dict = {}
    tables = list(SOURCES)
    try:
        union = " UNION ALL ".join(
            f"SELECT '{t}' AS t, COUNT(*) AS n FROM {t}" for t in tables)
        for r in engine.query(union) or []:
            counts[r["t"]] = r["n"]
    except Exception:                                        # noqa: BLE001
        # One table missing on an older store must not lose the other
        # thirteen, so fall back to asking individually.
        for t in tables:
            got = engine.one(f"SELECT COUNT(*) AS n FROM {t}")
            if got is not None:
                counts[t] = got.get("n")

    rows = []
    for table, (writer, affects) in SOURCES.items():
        if table not in counts:
            rows.append({"table": table, "rows": None, "written_by": writer,
                         "affects": affects, "state": UNREAD})
            continue
        n = counts[table]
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
        limits.append("No sell has been recorded yet, so no position closes: "
                      "win rate, realised PnL, hold time and profit capture "
                      "are structurally unavailable, not merely empty. Sells "
                      "arrive only for wallets the bot tracks.")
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


# ---------------------------------------------- what each chain can see --
#
# §21. "Never make unsupported look like broken." The distinction matters
# more here than anywhere: a blank dormancy column on BNB is not a fault to
# investigate, it is a chain with no explorer, and an operator who cannot
# tell those apart will chase the wrong thing every time.
#
# Read from the capability table rather than restated, because a second
# description of what a chain can do is the thing that goes stale.

FULL = "FULL"
UNSUPPORTED = "UNSUPPORTED"


def chains_matrix() -> dict:
    """Per chain, per signal: what we can actually answer."""
    from audit import chains as ch

    rows = []
    for c in ch.ALL:
        rows.append({
            "chain": c.key,
            "name": c.name,
            "signals": {
                "Market data": FULL if c.can(ch.PRICES) else UNSUPPORTED,
                "Buy detection": FULL if c.can(ch.BUYS) else UNSUPPORTED,
                "Wallet history": FULL if c.can(ch.WALLET_HISTORY)
                                  else UNSUPPORTED,
                "Dormancy": FULL if c.can(ch.WALLET_HISTORY) else UNSUPPORTED,
                "Fresh wallets": FULL if c.can(ch.WALLET_AGE) else UNSUPPORTED,
                "Whale (portfolio)": FULL if c.can(ch.PORTFOLIO)
                                     else UNSUPPORTED,
                "Holder lists": FULL if c.can(ch.HOLDERS) else UNSUPPORTED,
            },
            # The sentence that stops UNSUPPORTED reading as a bug.
            "why": (None if c.can(ch.WALLET_HISTORY) else
                    "no block explorer serves this chain, so nothing about a "
                    "wallet's history can be read here"),
        })
    return {
        "chains": rows,
        "legend": {
            FULL: "We can answer this on this chain.",
            UNSUPPORTED: "No free source can answer this on this chain. Not a "
                         "fault, and not something waiting to be fixed.",
        },
        "signals": ["Market data", "Buy detection", "Wallet history",
                    "Dormancy", "Fresh wallets", "Whale (portfolio)",
                    "Holder lists"],
    }


# ----------------------------------------------- is the system healthy? --
#
# §19. /health reports thirty keys of provider counters, which answers "what
# are the numbers" and not "is anything wrong". This is the second question,
# and it is the one an operator opens the page for.
#
# Every verdict is derived from a counter that already exists. Nothing here
# collects anything, and nothing here is a threshold somebody has to keep
# in step with reality -- a pipeline is DEGRADED when its own reported
# failures say so.

HEALTHY, DEGRADED, BLOCKED, UNSUPPORTED_P = ("HEALTHY", "DEGRADED",
                                             "BLOCKED", "UNSUPPORTED")


def _rate(ok, bad) -> float:
    total = (ok or 0) + (bad or 0)
    return (bad or 0) / total if total else 0.0


def pipelines(state: dict) -> list[dict]:
    # NOTE: every block below must tolerate a shape it did not expect. This
    # reads /health, which assembles from a dozen subsystems, and any one of
    # them returning a string, None or an error dict must degrade ONE row
    # rather than replacing the whole panel with a stack trace.
    """One row per thing that can be broken, with a sentence saying why.

    `state` is the `state` block /health already assembles, so this is a
    reading of it rather than a second source of truth.
    """
    api = state.get("api") or {}
    out = []

    def add(name, status, why, detail=None):
        out.append({"name": name, "status": status, "why": why,
                    "detail": detail})

    # --- the store ---------------------------------------------------------
    store = state.get("store") or {}
    if store.get("connected"):
        add("Database", HEALTHY,
            f"{store.get('backend')}, {store.get('tables')} tables, schema "
            f"v{store.get('schema_version')}")
    else:
        add("Database", BLOCKED, "the store is not connected")

    # --- market data -------------------------------------------------------
    dex = api.get("dexscreener") or {}
    cool = (state.get("market_cooldown") or {})
    rl = _rate(dex.get("calls", 0) - dex.get("failures", 0),
               dex.get("failures", 0))
    if cool.get("cooling_for"):
        add("Market data", DEGRADED,
            f"DexScreener is cooling down for "
            f"{cool['cooling_for']:.0f}s; fallbacks are answering",
            state.get("market"))
    elif rl > 0.5:
        add("Market data", DEGRADED,
            f"{rl * 100:.0f}% of DexScreener calls are failing; fallbacks "
            f"are answering", state.get("market"))
    else:
        add("Market data", HEALTHY, state.get("market") or "answering")

    # --- explorers / wallet history ---------------------------------------
    # `explorer_health` returns a DICT once calls have been made and a plain
    # STRING before then ("no explorer calls yet"). Assuming the dict turned
    # the whole panel into one AttributeError row -- caught by opening the
    # page rather than by any test, because a fresh store is the one state
    # the fixtures never had.
    exp = state.get("explorers")
    if isinstance(exp, dict) and exp:
        bad = [k for k, v in exp.items() if "refused" in str(v)]
        if bad:
            add("Wallet history", DEGRADED,
                f"{', '.join(bad)} refusing some calls", exp)
        else:
            add("Wallet history", HEALTHY, "explorers answering", exp)
    elif isinstance(exp, str) and exp:
        add("Wallet history", HEALTHY, exp)
    else:
        add("Wallet history", UNSUPPORTED_P, "no explorer configured")

    return out

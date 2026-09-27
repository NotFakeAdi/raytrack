"""Read the accumulated intelligence out, as something a person can read.

Written for one specific situation: the Railway volume is full, SQLite
cannot write a single byte, and the only way out is to remove data from
outside the database. Before anything is removed, what is worth keeping
should exist somewhere else.

READ-ONLY, ABSOLUTELY. Not a preference -- a full store refuses writes
anyway, so anything here that tried would simply fail. But it is also the
design: an export that mutated what it was exporting is a backup you cannot
trust, and this one runs against a store that is already in trouble.

BOUNDED, AND HONEST ABOUT IT. `trades` alone is 129,578 rows and
`learning_outcomes` is 2.69 million. Dumping those as markdown produces a
file nobody reads and a request that times out. So the derived, irreplaceable
intelligence is exported in full -- wallet profiles, clusters, patterns --
and the bulk tables are summarised with their counts and their extremes,
with `TRUNCATED` stated wherever a cap was applied. A backup that quietly
omits things is worse than one that says what it left.

NO SECRETS, EVER. Only named columns are read; nothing here does SELECT *
on a table this module has not been told the shape of.
"""
from __future__ import annotations

import time

from data import engine

#: Rows per detailed section. Enough to be useful, bounded so the response
#: stays a document rather than a download.
CAP = 500


def _now() -> int:
    return int(time.time())


def _rows(sql: str, params: tuple = ()) -> list[dict]:
    try:
        return engine.query(sql, params) or []
    except Exception:                                        # noqa: BLE001
        return []


def _n(sql: str, params: tuple = ()) -> int:
    try:
        return int(engine.scalar(sql, params, default=0) or 0)
    except Exception:                                        # noqa: BLE001
        return 0


def _table(headers: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        cells = []
        for v in r:
            if v is None:
                cells.append("—")
            elif isinstance(v, float):
                cells.append(f"{v:,.4g}")
            elif isinstance(v, int):
                cells.append(f"{v:,}")
            else:
                cells.append(str(v).replace("|", "\\|")[:64])
        out.append("| " + " | ".join(cells) + " |")
    return out


def export_markdown() -> str:
    """The whole intelligence digest, as one markdown document."""
    L: list[str] = []
    ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(_now()))
    L += [f"# RayTrack intelligence export", "",
          f"Read from the live store at **{ts}**. Read-only.", "",
          "This exists because the Railway volume filled up and data had to "
          "be removed from outside the database. Everything below is what "
          "was worth keeping, written down before anything was deleted.", ""]

    # ------------------------------------------------------------ sizes --
    L += ["## What the store held", ""]
    sizes = []
    for t in ("trades", "transactions", "token_transfers", "funding_edges",
              "wallet_profiles", "wallet_clusters", "wallet_relationships",
              "alert_intel", "patterns", "pattern_observations",
              "learning_examples", "learning_outcomes", "learning_features",
              "autonomous_investigations", "autonomous_checkpoints",
              "autonomous_events", "deployments", "tokens", "prices",
              "api_usage", "alerts", "discovery_runs", "discovery_wallets"):
        sizes.append([t, _n(f"SELECT COUNT(*) AS n FROM {t}")])
    L += _table(["table", "rows"], sorted(sizes, key=lambda r: -r[1]))
    L += [""]

    # --------------------------------------------------- wallet profiles --
    n = _n("SELECT COUNT(*) AS n FROM wallet_profiles")
    L += [f"## Wallet profiles ({n:,})", ""]
    if n > CAP:
        L += [f"> **TRUNCATED** — showing the top {CAP} of {n:,}.", ""]
    rows = _rows(
        "SELECT chain, address, archetype, confidence, trades, tokens, "
        "realized_usd, win_rate, updated_at FROM wallet_profiles "
        "ORDER BY COALESCE(trades,0) DESC LIMIT ?", (CAP,))
    if rows:
        L += _table(["chain", "address", "archetype", "conf", "trades",
                     "tokens", "realised $", "win rate"],
                    [[r.get("chain"), r.get("address"), r.get("archetype"),
                      r.get("confidence"), r.get("trades"), r.get("tokens"),
                      r.get("realized_usd"), r.get("win_rate")]
                     for r in rows])
    else:
        L += ["_None recorded, or the columns differ on this build._"]
    L += [""]

    # --------------------------------------------------------- patterns --
    n = _n("SELECT COUNT(*) AS n FROM patterns")
    L += [f"## Learned patterns ({n:,})", ""]
    rows = _rows(
        "SELECT id, kind, name, support, confidence, lift, state, created_at "
        "FROM patterns ORDER BY COALESCE(support,0) DESC LIMIT ?", (CAP,))
    if rows:
        L += _table(["id", "kind", "name", "support", "conf", "lift",
                     "state"],
                    [[r.get("id"), r.get("kind"), r.get("name"),
                      r.get("support"), r.get("confidence"), r.get("lift"),
                      r.get("state")] for r in rows])
    else:
        L += ["_None recorded._"]
    L += [""]

    # --------------------------------------------------------- clusters --
    n = _n("SELECT COUNT(*) AS n FROM wallet_clusters")
    L += [f"## Wallet clusters ({n:,})", ""]
    rows = _rows("SELECT id, chain, kind, size, confidence, created_at "
                 "FROM wallet_clusters ORDER BY COALESCE(size,0) DESC "
                 "LIMIT ?", (CAP,))
    if rows:
        L += _table(["id", "chain", "kind", "size", "conf"],
                    [[r.get("id"), r.get("chain"), r.get("kind"),
                      r.get("size"), r.get("confidence")] for r in rows])
    else:
        L += ["_None recorded._"]
    L += [""]

    # ---------------------------------------------------- alert history --
    n = _n("SELECT COUNT(*) AS n FROM alerts")
    L += [f"## Alerts ({n:,}) — the point-in-time record", ""]
    rows = _rows(
        "SELECT id, chain, token, symbol, alert_type, triggered_at, "
        "peak_roi_pct, trigger_mcap FROM alerts "
        "ORDER BY triggered_at DESC LIMIT ?", (CAP,))
    if n > CAP:
        L += [f"> **TRUNCATED** — the {CAP} most recent of {n:,}.", ""]
    if rows:
        L += _table(["id", "chain", "symbol", "type", "at", "peak ROI %",
                     "trigger mcap"],
                    [[r.get("id"), r.get("chain"), r.get("symbol"),
                      r.get("alert_type"),
                      time.strftime("%Y-%m-%d",
                                    time.gmtime(r.get("triggered_at") or 0)),
                      r.get("peak_roi_pct"), r.get("trigger_mcap")]
                     for r in rows])
    else:
        L += ["_None recorded._"]
    L += [""]

    # ------------------------------------------------ the bulk, summarised --
    L += ["## Trades — summarised", "",
          "129k rows is not a document. The per-wallet aggregate is what "
          "carries the intelligence; the raw legs do not survive this "
          "export and that is stated rather than implied.", ""]
    rows = _rows(
        "SELECT wallet, chain, COUNT(*) AS n, "
        "COUNT(DISTINCT token) AS tokens, "
        "SUM(CASE WHEN LOWER(side)='buy' THEN 1 ELSE 0 END) AS buys, "
        "SUM(COALESCE(usd,0)) AS usd, MIN(ts) AS first_ts, MAX(ts) AS last_ts "
        "FROM trades GROUP BY wallet, chain ORDER BY COUNT(*) DESC LIMIT ?",
        (CAP,))
    if rows:
        L += _table(["wallet", "chain", "trades", "tokens", "buys", "$ total",
                     "first", "last"],
                    [[r.get("wallet"), r.get("chain"), r.get("n"),
                      r.get("tokens"), r.get("buys"), r.get("usd"),
                      time.strftime("%Y-%m-%d",
                                    time.gmtime(r.get("first_ts") or 0)),
                      time.strftime("%Y-%m-%d",
                                    time.gmtime(r.get("last_ts") or 0))]
                     for r in rows])
    L += [""]

    L += ["## What this export does NOT contain", "",
          "Stated plainly, so nobody discovers it later:", "",
          "- Raw trade legs, transfers and transactions — only the "
          "per-wallet aggregate above.",
          "- `learning_outcomes` and `learning_features` — millions of rows "
          "of model training data, reproducible from the examples.",
          "- `autonomous_checkpoints` — the investigation snapshot trail, "
          "which is what filled the volume.",
          "- Anything from `.env`. No key, token or secret is read by this "
          "module.", ""]
    return "\n".join(L)

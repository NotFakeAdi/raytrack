"""Wallet intelligence: the leaderboard, the dossier, the candidate queue.

One implementation, called by both front ends. `/wallets` in Telegram and the
dashboard's Wallet Intelligence page end here, for the reason `services/`
exists at all: two front ends is two chances to drift, and the one that drifts
is always the one nobody checked by reading a file.

Two performance rules the brief is explicit about (§35) and that shape every
query below:

**No per-row queries.** A list page must not run one profile query, one
relationship query and one performance query per wallet — at two hundred rows
that is six hundred round trips and a page that times out against Postgres
while looking fine on a local SQLite file. Everything on a list comes from the
wallet row's own rollup columns, which exist for exactly this.

**Aggregate in SQL, not in Python.** Reading ten thousand rows to count them is
the same mistake wearing a loop.

The dossier is allowed to be expensive — it is one wallet, opened deliberately.
The list is not.
"""
from __future__ import annotations

import time

from data import engine, registry
from data.models import norm_address
from data.repo import safe
from intel import discovery


def _now() -> int:
    return int(time.time())


# What a list page may sort by, mapped to a column that is actually indexed.
#
# An allowlist rather than string interpolation: `order_by` arrives from a
# query string, and the alternative is a SQL injection with a friendly name.
ORDERS = {
    "discovery": "w.discovery_value DESC NULLS LAST",
    "signals": "w.discovery_count DESC NULLS LAST",
    "tokens": "w.unique_tokens DESC NULLS LAST",
    "best_signal": "w.best_signal DESC NULLS LAST",
    "worth": "w.worth_usd DESC NULLS LAST",
    "recent": "w.last_observed_ts DESC NULLS LAST",
}
DEFAULT_ORDER = "discovery"


@safe({"rows": [], "total": 0})
def leaderboard(*, limit: int = 50, offset: int = 0, chain: str | None = None,
                status: str | None = None, order_by: str = DEFAULT_ORDER,
                min_observations: int | None = None,
                min_tokens: int | None = None,
                min_signal: float | None = None,
                source: str | None = None,
                search: str | None = None) -> dict:
    """The ranked wallet list, in one query plus one count.

    Joined to `wallet_status` rather than subqueried per row, and LEFT joined
    so the wallets with no status row — which is most of them, because
    OBSERVED is not written — are still returned. An INNER join here would
    produce a leaderboard containing only the wallets somebody had already
    triaged, which is the opposite of a discovery queue.
    """
    where = ["1=1"]
    args: list = []
    if chain:
        where.append("w.chain = ?")
        args.append(chain)
    if min_observations:
        where.append("COALESCE(w.discovery_count,0) >= ?")
        args.append(min_observations)
    if min_tokens:
        where.append("COALESCE(w.unique_tokens,0) >= ?")
        args.append(min_tokens)
    if min_signal is not None:
        where.append("COALESCE(w.best_signal,0) >= ?")
        args.append(min_signal)
    if search:
        where.append("w.address LIKE ?")
        args.append(f"%{search}%")
    if status:
        if status == "OBSERVED":
            # The default is absence, so "observed" means "no row, or a row
            # that says so". Filtering on the column alone would return the
            # handful explicitly set back to OBSERVED and none of the rest.
            where.append("(s.status IS NULL OR s.status = 'OBSERVED')")
        else:
            where.append("s.status = ?")
            args.append(status)
    if source:
        where.append("EXISTS (SELECT 1 FROM wallet_observations o "
                     "WHERE o.chain=w.chain AND o.wallet=w.address "
                     "AND o.source=?)")
        args.append(source)

    # Only wallets we have actually observed. The `wallets` table also holds
    # rows written by enrichment and scans that never produced a sighting, and
    # a discovery leaderboard listing wallets we never discovered anything
    # about is a list of addresses.
    where.append("COALESCE(w.discovery_count,0) > 0")

    clause = " AND ".join(where)
    order = ORDERS.get(order_by, ORDERS[DEFAULT_ORDER])

    rows = engine.query(
        f"SELECT w.chain, w.address, w.worth_usd, w.worth_kind, "
        f"w.discovery_count, w.unique_tokens, w.unique_alerts, w.alert_types, "
        f"w.best_signal, w.avg_signal, w.discovery_value, w.observed_capital, "
        f"w.first_observed_ts, w.last_observed_ts, w.data_quality, "
        f"COALESCE(s.status,'OBSERVED') AS status, s.changed_at AS status_at, "
        f"p.quality AS quality, p.trade_count AS trade_count "
        f"FROM wallets w "
        f"LEFT JOIN wallet_status s ON s.chain=w.chain AND s.wallet=w.address "
        f"LEFT JOIN wallet_profiles p ON p.chain=w.chain AND p.wallet=w.address "
        f"WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?",
        tuple(args) + (limit, offset)) or []

    total = engine.one(
        f"SELECT COUNT(*) AS n FROM wallets w "
        f"LEFT JOIN wallet_status s ON s.chain=w.chain AND s.wallet=w.address "
        f"WHERE {clause}", tuple(args)) or {}

    for r in rows:
        r["alert_types"] = engine.decode(r.get("alert_types")) or []
    return {"rows": rows, "total": total.get("n", 0),
            "limit": limit, "offset": offset, "order_by": order_by}


@safe({})
def discovery_stats(chain: str, wallet: str) -> dict:
    """The inputs the discovery score reads, in one query each.

    Kept apart from `score()` so the arithmetic can be tested against fixed
    numbers without a database, which is how every other scorer here is
    tested and why they can be trusted at all.
    """
    addr = norm_address(chain, wallet)
    base = engine.one(
        "SELECT COUNT(*) AS observations, COUNT(DISTINCT token) AS unique_tokens, "
        "AVG(signal_score) AS avg_signal, MAX(signal_score) AS best_signal, "
        "MAX(observed_at) AS last_ts, MIN(observed_at) AS first_ts "
        "FROM wallet_observations WHERE chain=? AND wallet=?",
        (chain, addr)) or {}

    # Outcomes, from the alerts this wallet was actually in. LEFT-joined
    # through alert_performance, which is where the market side already lives
    # -- a second outcome store would be a second answer to "did it work".
    # Peak and drawdown are running values on `alerts`, not per-horizon rows --
    # checked rather than assumed, because a column that does not exist makes
    # the whole aggregate return nothing and the wallet look ungraded.
    graded = engine.one(
        "SELECT COUNT(*) AS graded, "
        "SUM(CASE WHEN ap.pct_change > 0 THEN 1 ELSE 0 END) AS wins, "
        "AVG(ap.pct_change) AS avg_change "
        "FROM wallet_observations o "
        "JOIN alert_performance ap ON ap.alert_id = o.alert_id "
        "WHERE o.chain=? AND o.wallet=? AND ap.status='done' "
        "AND ap.pct_change IS NOT NULL", (chain, addr)) or {}
    peaks = engine.one(
        "SELECT MAX(a.peak_roi_pct) AS best_peak, "
        "AVG(a.peak_roi_pct) AS avg_peak, "
        "MIN(a.max_drawdown_pct) AS worst_drawdown "
        "FROM wallet_observations o JOIN alerts a ON a.id = o.alert_id "
        "WHERE o.chain=? AND o.wallet=?", (chain, addr)) or {}

    bot = engine.one(
        "SELECT score FROM wallet_scores WHERE chain=? AND wallet=? AND kind='bot'",
        (chain, addr)) or {}

    last_ts = base.get("last_ts")
    return {
        "observations": base.get("observations") or 0,
        "unique_tokens": base.get("unique_tokens") or 0,
        "avg_signal": base.get("avg_signal"),
        "best_signal": base.get("best_signal"),
        "first_ts": base.get("first_ts"),
        "last_ts": last_ts,
        "days_since_last": (None if not last_ts
                            else round((_now() - last_ts) / 86400.0, 1)),
        "graded": graded.get("graded") or 0,
        "wins": graded.get("wins") or 0,
        "avg_change": graded.get("avg_change"),
        "best_peak": peaks.get("best_peak"),
        # AVG, and named AVG. The brief asks for a median and this is not one:
        # a true median needs the rows, which is affordable on one dossier and
        # is a per-row query on a leaderboard. `median_peak` is computed in the
        # dossier where the rows are already read, and a card that has only
        # this one says average.
        "avg_peak": peaks.get("avg_peak"),
        "worst_drawdown": peaks.get("worst_drawdown"),
        "bot_score": bot.get("score"),
    }


@safe(None)
def refresh_discovery(chain: str, wallet: str) -> dict | None:
    """Score one wallet and write the result onto its registry row.

    Stored so the leaderboard can sort on it without scoring ten thousand
    wallets per page load. The detail — every part, and what was missing — is
    stored beside it, because a number whose reasoning is not available is a
    number nobody can argue with.
    """
    stats = discovery_stats(chain, wallet)
    d = discovery.score(stats)
    rec = discovery.recommend(stats, d)
    engine.execute(
        "UPDATE wallets SET discovery_value=?, discovery_detail=?, "
        "discovery_computed_at=? WHERE chain=? AND address=?",
        (d.value, engine.encode({"score": d.as_dict(), "recommend": rec}),
         _now(), chain, norm_address(chain, wallet)), write=True)
    return {"score": d.as_dict(), "recommend": rec, "stats": stats}


@safe(0)
def refresh_all_discovery(limit: int = 2000, stale_after: int = 3600) -> int:
    """Rescore the wallets whose score is missing or old.

    Bounded and staleness-filtered rather than "everything, every time": this
    is called from the minute worker, and a full rescore of every wallet the
    bot has ever seen would grow without limit and eventually be the most
    expensive thing it does.
    """
    cutoff = _now() - stale_after
    rows = engine.query(
        "SELECT chain, address FROM wallets "
        "WHERE COALESCE(discovery_count,0) > 0 "
        "AND (discovery_computed_at IS NULL OR discovery_computed_at < ?) "
        "ORDER BY COALESCE(discovery_computed_at,0) ASC LIMIT ?",
        (cutoff, limit)) or []
    n = 0
    for r in rows:
        if refresh_discovery(r["chain"], r["address"]):
            n += 1
    return n


@safe([])
def candidates(limit: int = 50, include_recommended_only: bool = True) -> list:
    """Wallets worth a person's attention, with the evidence on each.

    Recommendation only. Nothing here promotes anything — §41 of the brief is
    explicit that the system recommends and a person approves, and a queue
    that empties itself is a queue nobody reviews.
    """
    rows = engine.query(
        "SELECT w.chain, w.address, w.discovery_value, w.discovery_detail, "
        "w.discovery_count, w.unique_tokens, w.best_signal, w.avg_signal, "
        "w.worth_usd, w.last_observed_ts, "
        "COALESCE(s.status,'OBSERVED') AS status "
        "FROM wallets w "
        "LEFT JOIN wallet_status s ON s.chain=w.chain AND s.wallet=w.address "
        "WHERE w.discovery_value IS NOT NULL "
        # Already triaged is not a candidate. A wallet somebody ignored coming
        # back on the queue every hour is how a queue becomes noise.
        "AND COALESCE(s.status,'OBSERVED') IN ('OBSERVED','INTERESTING','CANDIDATE') "
        "ORDER BY w.discovery_value DESC LIMIT ?", (limit * 3,)) or []

    out = []
    for r in rows:
        detail = engine.decode(r.get("discovery_detail")) or {}
        rec = detail.get("recommend") or {}
        if include_recommended_only and not rec.get("recommended"):
            continue
        r["recommend"] = rec
        r["score_detail"] = detail.get("score")
        r.pop("discovery_detail", None)
        out.append(r)
        if len(out) >= limit:
            break
    return out


@safe({})
def dossier(chain: str, wallet: str) -> dict:
    """Everything known about one wallet.

    Allowed to be expensive — it is one wallet, opened deliberately, and the
    list page is what had to be cheap. Still bounded: every list inside is
    limited, because a wallet with nine thousand observations should render a
    page rather than a download.
    """
    addr = norm_address(chain, wallet)
    row = engine.one("SELECT * FROM wallets WHERE chain=? AND address=?",
                     (chain, addr))
    stats = discovery_stats(chain, addr)
    d = discovery.score(stats)

    # The true median, here only. Reading every graded peak for ONE wallet is
    # a few dozen rows; doing it per row on a leaderboard is the N+1 the whole
    # module is shaped to avoid, so the list carries the average and says so.
    peaks = [r["peak_roi_pct"] for r in engine.query(
        "SELECT a.peak_roi_pct FROM wallet_observations o "
        "JOIN alerts a ON a.id = o.alert_id "
        "WHERE o.chain=? AND o.wallet=? AND a.peak_roi_pct IS NOT NULL "
        "LIMIT 500", (chain, addr)) or []]
    peaks.sort()
    stats["median_peak"] = (None if not peaks else
                            peaks[len(peaks) // 2] if len(peaks) % 2
                            else (peaks[len(peaks) // 2 - 1]
                                  + peaks[len(peaks) // 2]) / 2)
    stats["graded_peaks"] = len(peaks)

    detail = engine.decode((row or {}).get("discovery_detail")) or {}
    out = {
        "chain": chain,
        "address": addr,
        "registry": dict(row) if row else None,
        "known": bool(row),
        "status": registry.status_of(chain, addr),
        "status_history": registry.status_history(chain, addr, limit=20),
        "watcher": registry.get_watcher(chain, addr),
        "discovery": {"score": d.as_dict(),
                      "recommend": discovery.recommend(stats, d),
                      "stats": stats},
        "trail": registry.discovery_trail(chain, addr, limit=50),
        "observations": registry.observations(chain, addr, limit=50),
        "labels": registry.labels_for_wallet(chain, addr, limit=20),
    }
    if out["registry"]:
        out["registry"]["alert_types"] = \
            engine.decode(out["registry"].get("alert_types")) or []
        out["registry"].pop("discovery_detail", None)
    out["discovery"]["stored"] = detail.get("score")
    return out


@safe([])
def token_wallets(chain: str, token: str, limit: int = 500,
                  offset: int = 0) -> list:
    """Every wallet a token taught us about, with what each did.

    Reads observations, never the watch. This is the query that must keep
    answering after the token is unwatched, and it is the one the export is
    built from.
    """
    rows = registry.wallets_for_token(chain, token, limit=limit, offset=offset)
    if not rows:
        return []

    # The registry columns for all of them, in ONE query rather than one per
    # row. At five hundred wallets the difference is a page and a timeout.
    addrs = [r["wallet"] for r in rows]
    marks = ",".join("?" for _ in addrs)
    extra = {
        (x["chain"], x["address"]): x
        for x in engine.query(
            f"SELECT w.chain, w.address, w.worth_usd, w.worth_kind, "
            f"w.discovery_count, w.unique_tokens, w.discovery_value, "
            f"w.first_observed_ts, w.data_quality, "
            f"COALESCE(s.status,'OBSERVED') AS status, p.quality AS quality "
            f"FROM wallets w "
            f"LEFT JOIN wallet_status s ON s.chain=w.chain AND s.wallet=w.address "
            f"LEFT JOIN wallet_profiles p ON p.chain=w.chain AND p.wallet=w.address "
            f"WHERE w.chain=? AND w.address IN ({marks})",
            (chain, *addrs)) or []
    }
    positions = {
        (x["wallet"]): x
        for x in engine.query(
            f"SELECT wallet, qty, cost_usd, realised_usd, buys, sells, "
            f"opened_ts, closed_ts FROM positions "
            f"WHERE chain=? AND token=? AND wallet IN ({marks})",
            (chain, norm_address(chain, token), *addrs)) or []
    }
    for r in rows:
        # A NULL from the registry must not overwrite a figure the
        # observations already carry. `wallets.worth_usd` is often unset --
        # nothing writes it unless an enrichment ran -- and a blind update
        # blanked the worth every alert had recorded, so an export said
        # "unknown" about a wallet it had priced at $88k three lines earlier.
        # Same rule put_wallet follows, arriving through a different door.
        for k, v in (extra.get((chain, r["wallet"])) or {}).items():
            if k in ("chain", "address"):
                continue
            if v is not None or r.get(k) is None:
                r[k] = v
        r["position"] = positions.get(r["wallet"])
    return rows


@safe({})
def health() -> dict:
    h = registry.health()
    scored = engine.one("SELECT COUNT(*) AS n FROM wallets "
                        "WHERE discovery_value IS NOT NULL") or {}
    h["discovery_scored"] = scored.get("n", 0)
    return h

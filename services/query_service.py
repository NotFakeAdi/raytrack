"""Read-only questions the dashboard and Telegram both ask.

Everything here is a query against the durable store plus a little arithmetic.
No fetching, no side effects, and nothing that can change what the bot does --
which is what makes it safe to expose to a browser behind an admin check.

The recurring rule: **a small sample is labelled as one.** Signal performance
over four alerts is not a statistic, and a dashboard that prints "Dormant+Whale
+340%" over three data points is worse than one that prints nothing, because a
number on a screen reads as a finding. `MEANINGFUL_SAMPLE` gates every rate,
and the count travels beside it.
"""
from __future__ import annotations

import time

try:
    from data import engine, usage
    from data import store as datastore
except Exception:                                   # pragma: no cover
    engine = usage = datastore = None

# Below this many measured alerts, a performance figure is reported with
# `meaningful: False` and the caller is expected to say so. Chosen small enough
# to be reachable and large enough that one lucky call cannot set the tone.
MEANINGFUL_SAMPLE = 10

HORIZONS = ("5m", "15m", "30m", "1h", "6h", "24h")


def _ready() -> bool:
    return bool(engine and datastore and datastore.ready())


def _safe(default):
    """A dashboard page degrades; it does not 500.

    Every function here is a read, and a read that fails should produce a panel
    saying so rather than an error page. The gap this closes was real: a
    connected-but-unmigrated store answered `ready()` truthfully and then raised
    "no such table" from inside a query, which reached the browser as a 500 --
    an admin surface that breaks hardest exactly when something is already
    wrong with the store it exists to show you.
    """
    def wrap(fn):
        import functools

        @functools.wraps(fn)
        def inner(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:
                print(f"[query.{fn.__name__}]", type(e).__name__, str(e)[:120])
                out = dict(default)
                out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
                return out
        return inner
    return wrap


@_safe({"ok": False})
def overview(hours: int = 24) -> dict:
    """The dashboard's front page."""
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from data import repo
    base = repo.overview(hours=hours)
    from . import watch_service
    base["watches"] = watch_service.counts()
    base["api"] = usage.summary(hours=hours)["sources"]
    base["alerts_by_type"] = engine.query(
        "SELECT alert_type, COUNT(*) AS n FROM alerts WHERE triggered_at>=? "
        "GROUP BY alert_type ORDER BY n DESC",
        (int(time.time()) - hours * 3600,))
    return {"ok": True, **base}


# ------------------------------------------------------------- alerts -----

@_safe({"ok": False, "alerts": []})
def alerts(limit: int = 50, chain: str | None = None,
           alert_type: str | None = None, token: str | None = None) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    where, args = ["1=1"], []
    if chain:
        where.append("chain=?")
        args.append(chain)
    if alert_type:
        where.append("alert_type=?")
        args.append(alert_type)
    if token:
        where.append("token=?")
        args.append(token.lower() if token.startswith("0x") else token)
    rows = engine.query(
        f"SELECT id, chain, token, symbol, alert_type, triggered_at, "
        f"trigger_price, trigger_mcap, trigger_liquidity, wallets_involved, "
        f"dormant_count, freshie_count, whale_count, smart_money_count, "
        f"ath_price, peak_roi_pct, max_drawdown_pct "
        f"FROM alerts WHERE {' AND '.join(where)} "
        f"ORDER BY triggered_at DESC LIMIT ?", (*args, limit))
    for r in rows:
        r["performance"] = _performance_for(r["id"])
    return {"ok": True, "alerts": rows}


def _performance_for(alert_id: int) -> dict:
    rows = engine.query(
        "SELECT horizon, status, pct_change, measured_at FROM "
        "alert_performance WHERE alert_id=?", (alert_id,))
    out = {h: None for h in HORIZONS}
    for r in rows:
        # A horizon that could not be read stays None rather than becoming 0.
        # A rug and a dead index would otherwise both read as "flat".
        out[r["horizon"]] = (round(r["pct_change"], 1)
                             if r["status"] == "ok" and r["pct_change"] is not None
                             else None)
    return out


@_safe({"ok": False})
def alert_detail(alert_id: int) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    row = engine.one("SELECT * FROM alerts WHERE id=?", (alert_id,))
    if not row:
        return {"ok": False, "reason": "no such alert"}
    row["payload"] = engine.decode(row.get("payload"))
    row["wallets"] = engine.query(
        "SELECT wallet, labels, buy_usd, worth_usd, worth_kind FROM "
        "alert_wallets WHERE alert_id=?", (alert_id,))
    for w in row["wallets"]:
        w["labels"] = engine.decode(w.get("labels")) or []
    row["performance"] = engine.query(
        "SELECT horizon, due_ts, measured_at, price_usd, mcap_usd, pct_change,"
        " status FROM alert_performance WHERE alert_id=?", (alert_id,))
    return {"ok": True, "alert": row}


# -------------------------------------------------- signal performance ----

@_safe({"ok": False, "signals": []})
def signal_performance(horizon: str = "24h") -> dict:
    """How each signal type has actually done, with the sample size attached.

    The rates the brief asks for -- positive, 2x, 5x, 10x -- are computed from
    the measured rows only. An alert whose horizon was never read contributes
    nothing rather than a zero: averaging unmeasured calls in as flat
    understates a good signal and flatters a bad one by exactly the same
    amount, so it is not even a conservative error.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    rows = engine.query(
        "SELECT a.alert_type AS kind, p.pct_change AS pct "
        "FROM alert_performance p JOIN alerts a ON a.id=p.alert_id "
        "WHERE p.horizon=? AND p.status='ok' AND p.pct_change IS NOT NULL",
        (horizon,))
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["kind"], []).append(float(r["pct"]))

    out = []
    for kind, pcts in sorted(groups.items()):
        pcts.sort()
        n = len(pcts)
        out.append({
            "signal": kind,
            "samples": n,
            # Said explicitly rather than left for a reader to judge from n.
            "meaningful": n >= MEANINGFUL_SAMPLE,
            "median_roi": round(pcts[n // 2], 1),
            "avg_roi": round(sum(pcts) / n, 1),
            "positive_rate": round(100 * sum(1 for p in pcts if p > 0) / n, 1),
            "x2_rate": round(100 * sum(1 for p in pcts if p >= 100) / n, 1),
            "x5_rate": round(100 * sum(1 for p in pcts if p >= 400) / n, 1),
            "x10_rate": round(100 * sum(1 for p in pcts if p >= 900) / n, 1),
            "best": round(max(pcts), 1),
            "worst": round(min(pcts), 1),
        })
    return {"ok": True, "horizon": horizon, "signals": out,
            "meaningful_sample": MEANINGFUL_SAMPLE,
            "note": "rates are over MEASURED alerts only; unreadable horizons "
                    "are excluded rather than counted as flat"}


@_safe({"ok": False, "tokens": []})
def token_performance(limit: int = 50, chain: str | None = None) -> dict:
    """Every watched contract, with what happened after its alerts."""
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    where, args = [], []
    if chain:
        where.append("a.chain=?")
        args.append(chain)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    rows = engine.query(
        f"SELECT a.chain, a.token, MAX(a.symbol) AS symbol, COUNT(*) AS alerts, "
        f"MIN(a.triggered_at) AS first_alert, MAX(a.triggered_at) AS last_alert, "
        f"SUM(a.dormant_count) AS dormant, SUM(a.freshie_count) AS freshie, "
        f"SUM(a.whale_count) AS whale, MAX(a.peak_roi_pct) AS peak_roi, "
        f"MIN(a.max_drawdown_pct) AS drawdown "
        f"FROM alerts a {clause} GROUP BY a.chain, a.token "
        f"ORDER BY last_alert DESC LIMIT ?", (*args, limit))
    return {"ok": True, "tokens": rows}


# ------------------------------------------------------- users / scans ----

@_safe({"ok": False, "users": []})
def users(limit: int = 100, days: int = 30) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    return {"ok": True, "users": engine.query(
        "SELECT telegram_id, username, first_seen, last_seen, command_count "
        "FROM users WHERE last_seen>=? ORDER BY last_seen DESC LIMIT ?",
        (cutoff, limit))}


@_safe({"ok": False, "recent": [], "frequency": []})
def commands(limit: int = 100, days: int = 7) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    return {"ok": True,
            "recent": engine.query(
                "SELECT telegram_id, command, chain, entity, ok, duration_ms, ts "
                "FROM commands WHERE ts>=? ORDER BY ts DESC LIMIT ?",
                (cutoff, limit)),
            "frequency": engine.query(
                "SELECT command, COUNT(*) AS n, "
                "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failures, "
                "AVG(duration_ms) AS avg_ms FROM commands WHERE ts>=? "
                "GROUP BY command ORDER BY n DESC", (cutoff,))}


@_safe({"ok": False, "scans": []})
def scans(limit: int = 100, days: int = 30) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    return {"ok": True, "scans": engine.query(
        "SELECT chain, token, telegram_id, holders_read, notable, duration_ms,"
        " ok, error, ts FROM scans WHERE ts>=? ORDER BY ts DESC LIMIT ?",
        (cutoff, limit))}


# ------------------------------------------------------------- wallets ----

@_safe({"ok": False, "wallets": []})
def wallets(limit: int = 50, chain: str | None = None,
            order_by: str = "worth") -> dict:
    """Wallets with intelligence attached, for the dashboard list."""
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    order = {"worth": "w.worth_usd DESC", "recent": "w.last_seen DESC",
             "trades": "trade_count DESC"}.get(order_by, "w.worth_usd DESC")
    where, args = [], []
    if chain:
        where.append("w.chain=?")
        args.append(chain)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    rows = engine.query(
        f"SELECT w.chain, w.address, w.worth_usd, w.worth_kind, w.tx_count, "
        f"w.first_tx_ts, w.last_seen, "
        f"(SELECT COUNT(*) FROM trades t WHERE t.chain=w.chain AND "
        f" t.wallet=w.address) AS trade_count, "
        f"p.quality, p.computed_at "
        f"FROM wallets w LEFT JOIN wallet_profiles p "
        f"  ON p.chain=w.chain AND p.wallet=w.address "
        f"{clause} ORDER BY {order} LIMIT ?", (*args, limit))
    for r in rows:
        prof = engine.one("SELECT profile FROM wallet_profiles WHERE chain=? "
                          "AND wallet=?", (r["chain"], r["address"]))
        doc = engine.decode(prof["profile"]) if prof else None
        r["scores"] = (doc or {}).get("scores") if doc else None
    return {"ok": True, "wallets": rows}


@_safe({"ok": False})
def database_stats() -> dict:
    """Row counts and size, for /admin/database."""
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from data import schema
    counts = {}
    for name in schema.TABLES:
        try:
            counts[name] = engine.scalar(f"SELECT COUNT(*) AS n FROM {name}",
                                         default=0)
        except Exception:
            counts[name] = None
    return {"ok": True, "backend": engine.backend(), "tables": counts,
            "schema_version": schema.current_version()}

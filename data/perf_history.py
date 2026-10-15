"""A tracked wallet's performance over time: the ONE writer and reader of
`wallet_perf_daily`.

Asked for with a tracked buy that went ~12x unremarked: "make a database of
its performance over time and all other wallets which get added to
tracking". Every per-wallet performance table here is overwritten in place
(`wallet_verdicts`, `wallet_metrics`, `wallet_forward_stats`), so the only
answer to "how has this wallet done since we started tracking it" was
today's number. One row per (chain, wallet, UTC day), written by the daily
snapshot pass from the ONE ledger build (`services/tracked_wallets`).

UNKNOWN IS NOT ZERO. A day whose unrealised value could not be priced keeps
`unrealised_usd` NULL beside `unvalued_positions`; `COALESCE(excluded.x, x)`
on every column, so a later pass that read less cannot blank a day an
earlier pass measured.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe

DAY = 86400

#: The measured columns, in table order. NULL unless the caller has them.
FIELDS = ("realised_usd", "unrealised_usd", "total_pnl_usd", "value_usd",
          "cost_basis_usd", "invested_usd", "open_positions",
          "closed_positions", "graded_closed", "won_closed", "win_rate_pct",
          "valued_positions", "unvalued_positions", "trades", "buys", "sells",
          "last_trade_ts", "coverage_mode", "trader_quality",
          "lifetime_quality", "follow_state", "entries_open", "entries_2x",
          "entries_5x", "entries_10x", "best_multiple", "detail")

_COLS = ("chain", "wallet", "day", *FIELDS, "computed_at")

_SQL = (f"INSERT INTO wallet_perf_daily({','.join(_COLS)}) "
        f"VALUES({','.join('?' for _ in _COLS)}) "
        "ON CONFLICT (chain, wallet, day) DO UPDATE SET "
        + ", ".join(f"{c}=COALESCE(excluded.{c}, wallet_perf_daily.{c})"
                    for c in FIELDS)
        + ", computed_at=excluded.computed_at")


def day_of(ts: int | None = None) -> int:
    """The UTC midnight a timestamp falls on."""
    t = int(ts if ts is not None else time.time())
    return t - (t % DAY)


@safe(0)
def put(rows: list[dict], *, now: int | None = None) -> int:
    """Upsert one row per wallet for the day `now` falls on. Returns how
    many were written. Each row: {chain, wallet, <FIELDS>...}."""
    now = int(now or time.time())
    day = day_of(now)
    batch = []
    from audit.chains import chain_for
    for r in rows or []:
        # The one chain decision (`audit.chains.chain_for`): an 0x wallet is
        # never a Solana row, whatever the caller handed in (it read
        # `or "solana"`, the default the CUBE duplicate came from).
        chain = chain_for(r.get("wallet"), r.get("chain"))
        wallet = norm_address(chain, r.get("wallet") or "")
        if not wallet:
            continue
        vals = {"chain": chain, "wallet": wallet,
                "day": int(r.get("day") or day), "computed_at": now}
        for k in FIELDS:
            v = r.get(k)
            vals[k] = engine.encode(v) if (k == "detail" and v is not None) else v
        batch.append(tuple(vals[c] for c in _COLS))
    if not batch:
        return 0
    engine.executemany(_SQL, batch)
    return len(batch)


@safe(dict)
def series(chain: str, wallets: list, days: int = 30,
           now: int | None = None) -> dict:
    """{wallet: [row, ...]} oldest day first, the last `days` days, in one
    read per 200 wallets. A wallet with no rows gets no key -- not tracked
    long enough is not a flat line."""
    chain = (chain or "solana").lower()
    addrs = [norm_address(chain, w) for w in dict.fromkeys(wallets or []) if w]
    since = day_of(now) - max(1, int(days)) * DAY
    out: dict = {}
    for i in range(0, len(addrs), 200):
        part = addrs[i:i + 200]
        rows = engine.query(
            "SELECT * FROM wallet_perf_daily WHERE chain=? AND wallet IN "
            f"({','.join('?' for _ in part)}) AND day > ? ORDER BY day ASC",
            (chain, *part, since)) or []
        for r in rows:
            row = dict(r)
            if row.get("detail") is not None:
                row["detail"] = engine.decode(row["detail"])
            out.setdefault(row["wallet"], []).append(row)
    return out


@safe(None)
def last_day(chain: str | None = None) -> int | None:
    """The newest day any row was written for, or None (never run)."""
    if chain:
        return engine.scalar("SELECT MAX(day) FROM wallet_perf_daily "
                             "WHERE chain=?", ((chain or "").lower(),))
    return engine.scalar("SELECT MAX(day) FROM wallet_perf_daily", ())

"""Stored OHLCV candles: the ONE writer and reader of `token_candles` and
`token_candle_state`.

Reported (owner, 2026-10-10, "also see empty spaces"): a backfilled
wallet's Top wins and losses showed Entry timing, MFE 24h and Capture as
dashes on every row. Those columns were read from post-buy SNAPSHOTS, and
RayTrack only takes snapshots of tokens it watched live -- a trade a history
read turned up never has one. `services/token_candles.py` fetches each
position's window from GeckoTerminal in a background pass and stores it
here; the wallet page reads aggregates of it and never calls the provider.

Chain is part of identity (EVM lower-cased, Solana never). Every key column
is NOT NULL. Candle prices are the token's own USD price (the OHLCV call
names the token, so the pool's other side is never read by mistake).
"""
from __future__ import annotations

import time

from data import engine
from data import repo as _repo
from data.models import norm_address
from data.repo import safe

#: GeckoTerminal's (timeframe, aggregate) as one label, and its width.
TF_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400,
          "12h": 43200, "1d": 86400}

#: States of a token's candle record.
OK = "OK"                 # candles stored for the ranges listed
NO_POOL = "NO_POOL"       # the index lists no pool for the token
NO_CANDLES = "NO_CANDLES"  # the pool answered with no candles for the window
FAILED = "FAILED"         # a refusal or an error: retried, never a verdict

#: Ranges remembered per token (newest kept).
MAX_RANGES = 12

_PUT = ("INSERT INTO token_candles(chain,token,tf,ts,pool,o,h,l,c,v) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT (chain, token, tf, ts) "
        "DO UPDATE SET pool=COALESCE(excluded.pool, token_candles.pool), "
        "o=COALESCE(excluded.o, token_candles.o), "
        "h=COALESCE(excluded.h, token_candles.h), "
        "l=COALESCE(excluded.l, token_candles.l), "
        "c=COALESCE(excluded.c, token_candles.c), "
        "v=COALESCE(excluded.v, token_candles.v)")


def tf_label(step) -> str | None:
    """`audit.prices.STEPS` entry -> "1m" / "4h" / "1d"."""
    try:
        unit, agg, _ = step
    except (TypeError, ValueError):
        return None
    suffix = {"minute": "m", "hour": "h", "day": "d"}.get(unit)
    label = f"{int(agg)}{suffix}" if suffix else None
    return label if label in TF_SEC else None


@safe(0)
def put(chain: str, token: str, pool: str | None, tf: str, rows) -> int:
    """Upsert candles `(ts, o, h, l, c, v)` for one token and timeframe.
    A later fetch completes a candle (the newest one is still forming); a
    missing value never blanks a stored one."""
    # Candles READ on a chain the token cannot be on are no candles of it:
    # dropped, never re-filed over the real chain's (`read_on_wrong_chain`).
    if _repo.read_on_wrong_chain(chain, token, "candles.put"):
        return 0
    chain = _repo.filed(chain, token, "candles.put")
    if tf not in TF_SEC:
        return 0
    tok = norm_address(chain, token)
    batch = []
    for r in rows or []:
        try:
            ts, o, h, lo, c = (int(r[0]), float(r[1]), float(r[2]),
                               float(r[3]), float(r[4]))
            v = float(r[5]) if len(r) > 5 and r[5] is not None else None
        except (TypeError, ValueError, IndexError):
            continue
        if h <= 0 or lo <= 0:
            continue
        batch.append((chain, tok, tf, ts, pool, o, h, lo, c, v))
    if not batch:
        return 0
    engine.executemany(_PUT, batch)
    return len(batch)


def _merge(ranges: list, new: dict) -> list:
    """Add a fetched range, folding it into an overlapping one of the same
    timeframe, newest last, bounded."""
    out, cur = [], dict(new)
    for r in ranges or []:
        if (r.get("tf") == cur["tf"] and r.get("from") is not None
                and r.get("to") is not None
                and r["from"] <= cur["to"] and cur["from"] <= r["to"]):
            cur["from"] = min(cur["from"], r["from"])
            cur["to"] = max(cur["to"], r["to"])
        else:
            out.append(r)
    out.append(cur)
    return out[-MAX_RANGES:]


@safe(None)
def put_state(chain: str, token: str, state: str, *, why: str | None = None,
              pool: str | None = None, add_ranges=(),
              first_pool_ts: int | None = None,
              now: int | None = None) -> bool:
    """Record what the pass learned about a token. `add_ranges` are the
    windows just fetched ({tf, from, to}); a FAILED attempt keeps every
    range already stored -- a refusal is not a finding. `first_pool_ts` is
    when the earliest pool the index listed was created: the launch time the
    candle-filled Entry timing ages a token by when nothing else is stored."""
    # A state READ on a chain the token cannot be on -- GeckoTerminal's
    # Solana network asked about an 0x token -- is no finding about the
    # token: re-filed, its NO_POOL "on solana" overwrote the Base token's
    # own state and bumped its attempts (the review). Dropped instead.
    if _repo.read_on_wrong_chain(chain, token, "candles.put_state"):
        return None
    chain = _repo.filed(chain, token, "candles.put_state")
    tok = norm_address(chain, token)
    t = int(now or time.time())
    cur = engine.one("SELECT pool, ranges, attempts FROM token_candle_state "
                     "WHERE chain=? AND token=?", (chain, tok)) or {}
    ranges = engine.decode(cur.get("ranges")) or []
    for r in add_ranges or []:
        if r.get("tf") in TF_SEC and r.get("from") is not None \
                and r.get("to") is not None:
            ranges = _merge(ranges, {"tf": r["tf"], "step": TF_SEC[r["tf"]],
                                     "from": int(r["from"]),
                                     "to": int(r["to"])})
    attempts = (0 if state == OK else int(cur.get("attempts") or 0) + 1)
    return engine.execute(
        "INSERT INTO token_candle_state(chain,token,pool,state,why,ranges,"
        "attempts,tried_at,fetched_at,first_pool_ts) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, token) DO UPDATE SET "
        "pool=COALESCE(excluded.pool, token_candle_state.pool), "
        "state=excluded.state, why=excluded.why, ranges=excluded.ranges, "
        "attempts=excluded.attempts, tried_at=excluded.tried_at, "
        "fetched_at=COALESCE(excluded.fetched_at, token_candle_state.fetched_at), "
        "first_pool_ts=COALESCE(excluded.first_pool_ts, "
        "token_candle_state.first_pool_ts)",
        (chain, tok, pool or cur.get("pool"), state, why,
         engine.encode(ranges), attempts, t, t if state == OK else None,
         int(first_pool_ts) if first_pool_ts else None),
        write=True)


@safe(dict)
def states(chain: str, tokens) -> dict:
    """{token: {pool, state, why, ranges, attempts, tried_at, fetched_at,
    first_pool_ts}} in one read per 200 tokens. A token never asked about
    has no key."""
    uniq = list(dict.fromkeys(norm_address(chain, t) for t in tokens or [] if t))
    out: dict = {}
    for i in range(0, len(uniq), 200):
        part = uniq[i:i + 200]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT token, pool, state, why, ranges, attempts, tried_at, "
                f"fetched_at, first_pool_ts FROM token_candle_state WHERE "
                f"chain=? AND token "
                f"IN ({marks})", (chain, *part)) or []:
            r = dict(r)
            r["ranges"] = engine.decode(r.get("ranges")) or []
            out[r.pop("token")] = r
    return out


def covering(st: dict | None, lo: int, hi: int, *,
             max_step: int | None = None) -> dict | None:
    """The FINEST stored range that covers [lo, hi] (within one candle at
    either end), or None. `max_step` refuses coarser timeframes -- a 24h
    move is not read off day candles, and a position's holding window is
    not read off the coarser candles another, longer position on the same
    token was fetched at (`token_candles.read` passes the step that
    position's own window is fetched at)."""
    best = None
    for r in (st or {}).get("ranges") or []:
        step = int(r.get("step") or TF_SEC.get(r.get("tf"), 0) or 0)
        if not step or (max_step and step > max_step):
            continue
        if r["from"] <= lo + step and r["to"] >= hi - step:
            if best is None or step < best["step"]:
                best = {**r, "step": step}
    return best


#: The most candles one `series` read returns.
SERIES_MAX = 2000


@safe(list)
def series(chain: str, token: str, tf: str, lo: int, hi: int, *,
           limit: int = SERIES_MAX) -> list:
    """Stored candles of ONE token at ONE timeframe starting inside [lo, hi],
    oldest first, as (ts, o, h, l, c) -- the wallet replay's price chart.
    One read on the table's unique key (chain, token, tf, ts), LIMITed;
    nothing here fetches."""
    if tf not in TF_SEC or not token:
        return []
    lim = max(1, min(int(limit), SERIES_MAX))
    rows = engine.query(
        "SELECT ts, o, h, l, c FROM token_candles WHERE chain=? AND token=? "
        "AND tf=? AND ts>=? AND ts<=? ORDER BY ts ASC LIMIT ?",
        (chain, norm_address(chain, token), tf, int(lo), int(hi), lim)) or []
    out = []
    for r in rows:
        try:
            out.append((int(r["ts"]), float(r["o"]), float(r["h"]),
                        float(r["l"]), float(r["c"])))
        except (TypeError, ValueError):
            continue
    return out


@safe(list)
def aggregate(chain: str, asks: list) -> list:
    """One aggregate per ask -- {token, tf, lo, hi} -> {hi, lo, n} (the
    highest high, the lowest low and how many candles START inside
    [lo, hi]) -- in a handful of reads: indexed range aggregates joined by
    UNION ALL, chunked under SQLite's compound-select limit."""
    out: list = [None] * len(asks)
    idx = [i for i, a in enumerate(asks)
           if a and a.get("token") and a.get("tf") and a.get("lo") is not None
           and a.get("hi") is not None]
    for start in range(0, len(idx), 150):
        part = idx[start:start + 150]
        sql, params = [], []
        for i in part:
            a = asks[i]
            # The tag is a literal int from enumerate, never input: a bound
            # parameter in a UNION's select list has no type on Postgres.
            sql.append(f"SELECT {int(i)} AS k, MAX(h) AS hi, MIN(l) AS lo, "
                       "COUNT(*) AS n FROM token_candles WHERE chain=? AND "
                       "token=? AND tf=? AND ts>=? AND ts<=?")
            params += [chain, norm_address(chain, a["token"]), a["tf"],
                       int(a["lo"]), int(a["hi"])]
        for r in engine.query(" UNION ALL ".join(sql), tuple(params)) or []:
            k = int(r["k"])
            out[k] = {"hi": r.get("hi"), "lo": r.get("lo"),
                      "n": int(r.get("n") or 0)}
    return out

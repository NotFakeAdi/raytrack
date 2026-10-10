"""Candles for the tokens in wallets' positions: queued by the page, fetched
in the background, read from the store.

Reported (owner, 2026-10-10, "also see empty spaces", a screenshot of a
wallet's Top wins and losses): Entry timing, MFE 24h and Capture were
dashes on EVERY row, and Peak MC was missing or impossible. Those columns
came from post-buy snapshots, and RayTrack only samples tokens it watched
live -- a position a history backfill turned up never has one.

So, three parts and one rule (no dashboard GET calls a provider):

    want()      the wallet page's reader queues a token's window here (in
                memory, bounded) when a cell needs candles it has not got;
                the cell says "fetching", never a dash
    run_pass()  the worker: GeckoTerminal's pool list, then OHLCV for the
                window (`audit.prices._candles`, full rows, the token's own
                side), into `token_candles` via `data/candles.py`. Bounded
                per pass (CALLS_PER_PASS); a refusal cools the pass down and
                is never recorded as "no candles"
    read()      aggregates for the page: the highest high while held, the
                lowest low from a day before the first buy, the highest
                hourly high in the 24h after the opening buy

`cells()` turns those into the row's Entry timing / MFE 24h / Capture.
Snapshot-based values (`forward_returns`) WIN when present; candles fill
the gaps; every cell says its basis.
"""
from __future__ import annotations

import asyncio
import time

from data import candles as DC
from data.models import norm_address

#: GeckoTerminal's free tier is ~30 calls a minute for the whole process,
#: shared with the entry sampler, scans, charts and the market fallback.
#: This pass takes at most CALLS_PER_PASS every PASS_EVERY seconds: 9 a
#: minute, under a third of it, and a first answer within ~20s of a page
#: asking. A refusal stops the pass and cools it for COOL_DOWN.
CALLS_PER_PASS = 3
PASS_EVERY = 20
COOL_DOWN = 5 * 60

#: How far before the first buy the "low" of entry timing looks.
PRE_ENTRY = 86400
#: MFE is the 24h after the opening buy, read off candles no coarser than 1h.
MFE_WINDOW = 86400
MFE_MAX_STEP = 3600
#: The main fetch's resolution: the finest step that spans the window in at
#: most this many candles (one call, and a page read that stays small).
MAX_CANDLES = 500
#: An OPEN position's window ends now; its candles count as covering it
#: when they reach within this of now (re-fetched after that).
OPEN_REFRESH = 6 * 3600
#: A token the index had nothing for is asked again after this.
RETRY_NEGATIVE = 7 * 86400
#: A refused or failed attempt is retried after this.
RETRY_FAILED = 30 * 60
#: Entry timing thresholds: where the average entry sits between the low
#: and the peak (0 = at the low, 1 = at the peak).
EARLY_BELOW = 1 / 3
LATE_FROM = 2 / 3

#: The want-list's bound: a page cannot grow it without limit.
MAX_WANT = 500
#: The background sweep (only when nothing is queued): tokens traded in the
#: last RETENTION with no candle record and no snapshot since their first
#: trade, a few per sweep.
SWEEP_EVERY = 15 * 60
SWEEP_TOKENS = 8

PAGE, SWEEP = 0, 5

_want: dict = {}
_busy: set = set()
_STATE: dict = {"passes": 0, "calls": 0, "stored": 0, "refused": 0,
                "no_pool": 0, "no_candles": 0, "swept": 0,
                "last_pass_ts": None, "last_error": None, "cool_until": 0,
                "last_sweep": 0}


def _now() -> int:
    return int(time.time())


def _retention() -> int:
    try:
        from audit.prices import RETENTION
        return int(RETENTION)
    except Exception:                                        # noqa: BLE001
        return 190 * 86400


# ------------------------------------------------------------- the queue --

def want(chain: str, token: str, lo: int, hi: int, *, buys=(),
         priority: int = PAGE, now: int | None = None) -> bool:
    """Queue [lo, hi] of a token's candles (and the 24h after each opening
    buy in `buys`) for the worker. No provider call, no store write -- the
    page's reader calls this. Windows of one token merge; the most urgent
    priority wins (the page's PAGE before the sweep's SWEEP)."""
    if not token or lo is None or hi is None:
        return False
    key = (chain, norm_address(chain, token))
    cur = _want.get(key)
    if cur is None and len(_want) >= MAX_WANT:
        return False
    t = int(now or _now())
    if cur is None:
        cur = _want[key] = {"from": int(lo), "to": int(hi), "buys": [],
                            "priority": priority, "at": t}
    else:
        cur["from"] = min(cur["from"], int(lo))
        cur["to"] = max(cur["to"], int(hi))
        cur["priority"] = min(cur["priority"], priority)
    for b in buys or ():
        if b and int(b) not in cur["buys"] and len(cur["buys"]) < 6:
            cur["buys"].append(int(b))
    return True


def queued(chain: str, token: str) -> bool:
    key = (chain, norm_address(chain, token))
    return key in _want or key in _busy


# ------------------------------------------------------------ the reader --

def window_for(b: dict, now: int) -> tuple | None:
    """A position's holding window: its first buy to its last event (closed)
    or now (open). None with no buy."""
    a = b.get("first_buy_ts")
    if not a:
        return None
    z = now if b.get("open") else (b.get("last_event_ts")
                                   or b.get("last_sell_ts") or a)
    return int(a), int(max(a, z))


def read(chain: str, books: dict, *, need: dict | None = None,
         now: int | None = None) -> dict:
    """{token: candle facts} for the given positions, from the store only.

    Each: `state` ok | partial | fetching | unavailable, `why`, the main
    timeframe `tf`, `high` (highest high while held), `low` (lowest low from
    PRE_ENTRY before the first buy to the window's end), `mfe_high` (highest
    <=1h high in the 24h after the opening buy) with `mfe_tf`/`mfe_hours`.
    A token in `need` whose window is not covered is QUEUED here (`want`)
    and reads `fetching`; one the index had nothing for reads `unavailable`
    with the reason. Three bounded reads for the whole table."""
    t = int(now or _now())
    need = need or {}
    ret = _retention()
    sts = DC.states(chain, list(books)) or {}
    out: dict = {}
    asks: list = []
    plan: dict = {}
    for token, b in books.items():
        w = window_for(b, t)
        if not w:
            out[token] = {"state": "unavailable",
                          "why": "no buy of this position is recorded"}
            continue
        a, z = w
        if a < t - ret:
            out[token] = {"state": "unavailable",
                          "why": ("bought before GeckoTerminal's free "
                                  "candles begin (about "
                                  f"{ret // 86400} days back)")}
            continue
        st = sts.get(norm_address(chain, token))
        z_need = z if not b.get("open") else max(a, z - OPEN_REFRESH)
        main = DC.covering(st, max(a - PRE_ENTRY, t - ret), z_need)
        mfe_hi = min(a + MFE_WINDOW, t)
        mfe = DC.covering(st, a, mfe_hi, max_step=MFE_MAX_STEP)
        plan[token] = (a, z, main, mfe, st)
        if main:
            asks.append({"token": token, "tf": main["tf"], "lo": a, "hi": z,
                         "k": (token, "high")})
            asks.append({"token": token, "tf": main["tf"],
                         "lo": a - PRE_ENTRY, "hi": z, "k": (token, "low")})
        if mfe:
            asks.append({"token": token, "tf": mfe["tf"], "lo": a,
                         "hi": a + MFE_WINDOW - 1, "k": (token, "mfe")})
    got = DC.aggregate(chain, asks) if asks else []
    agg: dict = {}
    for ask, g in zip(asks, got or []):
        agg[ask["k"]] = g or {}
    for token, (a, z, main, mfe, st) in plan.items():
        hi_ = agg.get((token, "high")) or {}
        lo_ = agg.get((token, "low")) or {}
        mf = agg.get((token, "mfe")) or {}
        row = {"tf": main["tf"] if main else None,
               "high": hi_.get("hi") if hi_.get("n") else None,
               "high_n": hi_.get("n") or 0,
               "low": lo_.get("lo") if lo_.get("n") else None,
               "mfe_high": mf.get("hi") if mf.get("n") else None,
               "mfe_tf": mfe["tf"] if mfe else None,
               "mfe_hours": (min(MFE_WINDOW, t - a) / 3600.0),
               "pool": (st or {}).get("pool"), "window": (a, z)}
        if main and mfe:
            # Fetched, and the index may still have had nothing inside the
            # window (a pool created after it): a finding, said as one.
            row.update(state="ok", why=(
                None if row["high"] is not None and row["mfe_high"] is not None
                else "GeckoTerminal has no candle inside this window"))
        else:
            stt = (st or {}).get("state")
            since = t - int((st or {}).get("tried_at") or 0)
            if stt in (DC.NO_POOL, DC.NO_CANDLES) and since < RETRY_NEGATIVE:
                row.update(state="partial" if (main or mfe) else "unavailable",
                           why=(st or {}).get("why"))
            elif need.get(token):
                want(chain, token, a - PRE_ENTRY, max(z, mfe_hi_for(a, t)),
                     buys=[a], now=t)
                row.update(state="fetching",
                           why=("candles for this position's window are "
                                "queued for the background pass "
                                "(GeckoTerminal)"
                                + ("; the last attempt was refused and is "
                                   "being retried" if stt == DC.FAILED
                                   else "")))
            else:
                row.update(state="partial" if (main or mfe) else "none",
                           why=None)
        out[token] = row
    return out


def mfe_hi_for(a: int, now: int) -> int:
    return min(a + MFE_WINDOW, now)


def main_step(span: int):
    """The finest GeckoTerminal step that spans `span` in MAX_CANDLES."""
    from audit.prices import STEPS
    for step in STEPS:
        if step[2] * MAX_CANDLES >= span:
            return step
    return STEPS[-1]


# ------------------------------------------------------------- the cells --

def _short(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "?"
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            return f"${v / div:.2f}{unit}"
    return f"${v:.4g}"


def _cell(value=None, basis=None, source=None, state=None, why=None) -> dict:
    return {"value": value, "basis": basis, "source": source,
            "state": state or ("measured" if value is not None else "missing"),
            "why": why}


def _missing(cs: dict, own_why: str | None, entry_why: str | None) -> dict:
    """A cell with no value: `fetching` while queued, else why."""
    if cs.get("state") == "fetching":
        return _cell(state="fetching", why=cs.get("why"))
    return _cell(why=own_why or cs.get("why") or entry_why
                 or "no candle or snapshot covers this")


def cells(row: dict, b: dict, cs: dict | None, *, now: int | None = None) -> None:
    """Fill one outcome row's `timing`, `mfe_24h` and `capture` cells.

    Snapshot values (`row["entry"]`, the stored forward measurement of the
    opening buy) win; candles fill what they left empty. Each cell is
    {value, basis, source, state, why}; state `fetching` while the candles
    are queued."""
    t = int(now or _now())
    cs = cs or {}
    e = row.get("entry") or {}
    ewhy = row.get("entry_why")
    supply = b.get("mcap_supply")
    tf = cs.get("tf")
    a = b.get("first_buy_ts")
    first = next((x for x in b.get("events") or [] if x.get("side") == "buy"),
                 None)
    open_px = (first or {}).get("price_usd")
    avg_in, avg_out = b.get("avg_entry_usd"), b.get("avg_exit_usd")
    th = (b.get("traded_high") or {}).get("price_usd")
    peak_px = max([v for v in (cs.get("high"), th, avg_out) if v] or [0]) \
        or None

    def cap(px):
        return _short(px * supply) if supply else _short(px)

    # MFE 24h -- the opening buy's best move in its first day.
    if e.get("mfe_pct") is not None:
        row["mfe_24h"] = _cell(e["mfe_pct"], (
            "sampled: the best stored snapshot in the 24h after the opening "
            "buy, against that buy's price"), "snapshots")
    elif cs.get("mfe_high") and open_px:
        hours = cs.get("mfe_hours") or 24
        part = (f" — only {hours:.0f}h of the 24h have passed"
                if a and t < a + MFE_WINDOW else "")
        row["mfe_24h"] = _cell(
            round((cs["mfe_high"] / open_px - 1.0) * 100.0, 1),
            (f"candles: the highest {cs.get('mfe_tf')} high in the 24h after "
             f"the opening buy (GeckoTerminal), against that buy's own "
             f"price{part}"), "candles")
    else:
        row["mfe_24h"] = _missing(
            cs, ("the opening buy has no price" if not open_px and
                 cs.get("state") != "fetching" else None), ewhy)

    # Capture -- the share of the move from the average entry to the peak
    # that the average exit kept.
    if e.get("peak_capture") is not None:
        row["capture"] = _cell(e["peak_capture"], (
            "sampled: share of the sampled move after the opening buy that "
            "its exit kept"), "snapshots")
    elif row.get("still_open") or b.get("open"):
        row["capture"] = _missing({}, "position still open — capture is "
                                  "measured once it is closed", ewhy)
    elif cs.get("high") and avg_in and avg_out:
        if peak_px <= avg_in:
            row["capture"] = _cell(
                why=("nothing traded above the average entry while held — "
                     "there was no move up to capture"))
        else:
            row["capture"] = _cell(
                round((avg_out - avg_in) / (peak_px - avg_in), 3),
                (f"candles: (avg exit − avg entry) ÷ (peak − avg entry); the "
                 f"peak is the highest {tf} high while held ({cap(peak_px)}), "
                 f"never below a price it traded at"), "candles")
    else:
        row["capture"] = _missing(
            cs, ("an exit or the entry has no price" if not (avg_in and avg_out)
                 and cs.get("state") != "fetching" else None), ewhy)

    # Entry timing -- where the average entry sat between the low and the
    # peak.
    if e.get("entry_timing") and e["entry_timing"] != "UNKNOWN":
        row["timing"] = _cell(e["entry_timing"], e.get("timing_basis"),
                              "snapshots")
    elif cs.get("high") and cs.get("low") and avg_in and peak_px:
        low = min(cs["low"], avg_in)
        if peak_px <= low:
            row["timing"] = _cell(why="the window's candles never rose above "
                                  "their low — no move to place the entry in")
        else:
            pos = max(0.0, min(1.0, (avg_in - low) / (peak_px - low)))
            label = ("EARLY" if pos < EARLY_BELOW else
                     "MID" if pos < LATE_FROM else "LATE")
            row["timing"] = _cell(label, (
                f"candles: the average entry sat {round(pos * 100)}% of the "
                f"way from the low ({cap(low)}, the lowest {tf} low from a "
                f"day before the first buy) to the peak while held "
                f"({cap(peak_px)})"), "candles")
    else:
        row["timing"] = _missing(cs, None, e.get("timing_basis") or ewhy)

    row["candles"] = {"state": cs.get("state") or "none",
                      "why": cs.get("why"), "tf": tf,
                      "pool": cs.get("pool")}


# ------------------------------------------------------------ the worker --

def _choose_pool(pools: list, start: int) -> str | None:
    """The deepest pool that existed when the window starts -- a migrated
    token's deepest pool was created at migration, and its candles do not
    reach a buy made before it -- else the deepest."""
    older = [p for p in pools if p.get("created_ts")
             and p["created_ts"] <= start]
    return (older or pools)[0]["address"] if (older or pools) else None


def _record(chain, token, ok, *, rate_limited=False, status=None):
    try:
        from data import usage
        usage.record("geckoterminal", "candles", chain=chain, entity=token,
                     ok=ok, rate_limited=rate_limited, status=status)
    except Exception:                                        # noqa: BLE001
        pass


async def _fetch(client, chain: str, token: str, w: dict, st: dict | None,
                 now: int, room: int) -> dict:
    """One token's window: the pool (once), the main candles, and the 24h
    after each opening buy at 1h when the main step is coarser. Returns
    {calls, done, refused}. Never raises."""
    from audit import chains, chart, prices
    net = chains.get(chain).gecko
    ret = _retention()
    calls = 0
    pool = (st or {}).get("pool")
    if not pool:
        if room < 2:
            return {"calls": 0, "done": False, "refused": False}
        got = await chart.pools(client, token, net)
        calls += 1
        _record(chain, token, got is not None, rate_limited=got is None)
        if got is None:
            DC.put_state(chain, token, DC.FAILED, now=now,
                         why="GeckoTerminal refused the pool lookup")
            return {"calls": calls, "done": False, "refused": True}
        if not got:
            DC.put_state(chain, token, DC.NO_POOL, now=now,
                         why=f"GeckoTerminal lists no pool for this token "
                             f"on {chain}")
            _STATE["no_pool"] += 1
            return {"calls": calls, "done": True, "refused": False}
        pool = _choose_pool(got, w["from"] + PRE_ENTRY)
    lo = max(int(w["from"]), now - ret)
    hi = min(now, int(w["to"]))
    ranges: list = []
    stored = 0
    if hi > lo:
        step = main_step(hi - lo)
        limit = min(prices.LIMIT, (hi - lo) // step[2] + 3)
        rows = await prices._candles(client, pool, step, hi + step[2],
                                     net=net, token=token, full=True,
                                     limit=limit)
        calls += 1
        _record(chain, token, rows is not None, rate_limited=rows is None)
        if rows is None:
            DC.put_state(chain, token, DC.FAILED, pool=pool, now=now,
                         why="GeckoTerminal refused the candle read")
            return {"calls": calls, "done": False, "refused": True}
        tf = DC.tf_label(step)
        # The window is recorded as FETCHED even when it came back empty:
        # otherwise every page open would queue it again, for ever.
        stored += DC.put(chain, token, pool, tf, rows) if rows else 0
        ranges.append({"tf": tf, "from": lo, "to": hi})
        coarse = step[2] > MFE_MAX_STEP
    else:
        coarse = True
    done = True
    for b0 in (w.get("buys") or [])[:2] if coarse else []:
        mlo, mhi = int(b0), min(now, int(b0) + MFE_WINDOW)
        if mhi <= mlo or mlo < now - ret:
            continue
        if calls >= room:
            done = False
            break
        rows = await prices._candles(client, pool, ("hour", 1, 3600),
                                     mhi + 3600, net=net, token=token,
                                     full=True, limit=26)
        calls += 1
        _record(chain, token, rows is not None, rate_limited=rows is None)
        if rows is None:
            DC.put_state(chain, token, DC.FAILED, pool=pool, now=now,
                         add_ranges=ranges,
                         why="GeckoTerminal refused the candle read")
            return {"calls": calls, "done": False, "refused": True}
        stored += DC.put(chain, token, pool, "1h", rows) if rows else 0
        ranges.append({"tf": "1h", "from": mlo, "to": mhi})
    _STATE["stored"] += stored
    if stored:
        DC.put_state(chain, token, DC.OK, pool=pool, add_ranges=ranges,
                     now=now)
    else:
        _STATE["no_candles"] += 1
        DC.put_state(chain, token, DC.NO_CANDLES, pool=pool, now=now,
                     add_ranges=ranges,
                     why=(f"GeckoTerminal returned no candles for this "
                          f"window (pool {pool[:8]}…)"))
    return {"calls": calls, "done": done, "refused": False}


def sweep(now: int | None = None, limit: int = SWEEP_TOKENS) -> int:
    """Queue (at SWEEP priority) tokens traded in the free history's reach
    that have no candle record and no snapshot since their first trade --
    positions the owner has not opened yet. Store reads only."""
    from data import engine
    t = int(now or _now())
    rows = engine.query(
        "SELECT chain, token, MIN(ts) AS a, MAX(ts) AS z FROM trades "
        "WHERE ts >= ? AND token IS NOT NULL GROUP BY chain, token "
        "ORDER BY MAX(ts) DESC LIMIT 200", (t - _retention(),)) or []
    by: dict = {}
    for r in rows:
        by.setdefault(r["chain"], []).append(r)
    n = 0
    for chain, rs in by.items():
        toks = [r["token"] for r in rs]
        have = DC.states(chain, toks) or {}
        marks = ",".join("?" for _ in toks)
        sampled = {r["token"] for r in engine.query(
            f"SELECT DISTINCT token FROM token_performance_snapshots WHERE "
            f"chain=? AND token IN ({marks}) AND ts >= ?",
            (chain, *toks, min(int(r["a"]) for r in rs))) or []}
        for r in rs:
            if n >= limit:
                return n
            tok = r["token"]
            if norm_address(chain, tok) in have or tok in sampled \
                    or queued(chain, tok):
                continue
            a, z = int(r["a"]), int(r["z"])
            if want(chain, tok, a - PRE_ENTRY, max(z, min(a + MFE_WINDOW, t)),
                    buys=[a], priority=SWEEP, now=t):
                n += 1
    return n


async def run_pass(client, *, budget: int = CALLS_PER_PASS,
                   now: int | None = None) -> dict:
    """One bounded pass over the want-list, most urgent first (the page's
    asks before the sweep's). Never raises; a refusal ends the pass and
    cools the next ones."""
    t = int(now or _now())
    out = {"calls": 0, "tokens": 0, "done": 0, "queued": len(_want)}
    if _STATE["cool_until"] > t:
        out["cooling"] = True
        return out
    if not _want and t - _STATE["last_sweep"] >= SWEEP_EVERY:
        _STATE["last_sweep"] = t
        try:
            _STATE["swept"] += await asyncio.to_thread(sweep, t)
        except Exception as e:                               # noqa: BLE001
            _STATE["last_error"] = f"sweep: {type(e).__name__}"
    items = sorted(_want.items(), key=lambda kv: (kv[1]["priority"],
                                                  kv[1]["at"]))
    for (chain, token), w in items:
        if out["calls"] >= budget:
            break
        st = (DC.states(chain, [token]) or {}).get(token)
        if st and st.get("state") == DC.FAILED \
                and t - int(st.get("tried_at") or 0) < RETRY_FAILED:
            continue
        _busy.add((chain, token))
        _want.pop((chain, token), None)
        try:
            got = await _fetch(client, chain, token, w, st, t,
                               budget - out["calls"])
        except Exception as e:                               # noqa: BLE001
            got = {"calls": 1, "done": False, "refused": False}
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:80]}"
        finally:
            _busy.discard((chain, token))
        out["calls"] += got["calls"]
        out["tokens"] += 1
        if got["done"]:
            out["done"] += 1
        elif not got.get("refused") and got["calls"] == 0:
            # No room this pass for its pool + candles: back in line.
            want(chain, token, w["from"], w["to"], buys=w.get("buys"),
                 priority=w["priority"], now=w["at"])
            break
        elif not got["done"]:
            want(chain, token, w["from"], w["to"], buys=w.get("buys"),
                 priority=w["priority"], now=w["at"])
        if got.get("refused"):
            _STATE["refused"] += 1
            _STATE["cool_until"] = t + COOL_DOWN
            break
    _STATE["passes"] += 1
    _STATE["calls"] += out["calls"]
    _STATE["last_pass_ts"] = t
    return out


async def worker(get_client, stop: asyncio.Event | None = None) -> None:
    """The loop: one bounded pass every PASS_EVERY seconds."""
    await asyncio.sleep(30)
    while not (stop and stop.is_set()):
        try:
            client = get_client()
            if client is not None:
                await asyncio.wait_for(run_pass(client), 90)
        except asyncio.CancelledError:
            raise
        except Exception as e:                               # noqa: BLE001
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:80]}"
        await asyncio.sleep(PASS_EVERY)


def health() -> dict:
    """For /health: counts the pass keeps itself, and what it may spend."""
    return {**{k: v for k, v in _STATE.items() if k != "last_sweep"},
            "queued": len(_want),
            "budget": {"provider": "geckoterminal (free, keyless)",
                       "calls_per_pass": CALLS_PER_PASS,
                       "every_sec": PASS_EVERY,
                       "max_calls_per_min": CALLS_PER_PASS * 60 // PASS_EVERY,
                       "cool_down_sec": COOL_DOWN}}

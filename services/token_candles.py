"""Candles for the tokens in wallets' positions: queued by the page, fetched
in the background, read from the store.

Reported (owner, 2026-10-10, "also see empty spaces", a screenshot of a
wallet's Top wins and losses): Entry timing, MFE 24h and Capture were
dashes on EVERY row, and Peak MC was missing or impossible. Those columns
came from post-buy snapshots, and RayTrack only samples tokens it watched
live -- a position a history backfill turned up never has one.

So, three parts and one rule (no dashboard GET calls a provider):

    want()      the wallet page's reader queues a POSITION's window here (in
                memory, bounded) when a cell needs candles it has not got;
                the cell says "fetching" -- only when it really is queued
    run_pass()  the worker: GeckoTerminal's pool list, then OHLCV for the
                window (`audit.prices._candles`, full rows, the token's own
                side), into `token_candles` via `data/candles.py`. Bounded
                per pass (CALLS_PER_PASS, retries counted); a refusal cools
                the pass down and is never recorded as "no candles"
    read()      aggregates for the page: the highest high while held (never
                a candle that runs past the exit), the highest <=1h high in
                the 24h after the opening buy and how many candles that is,
                and the token's launch time

`cells()` turns those into the row's Entry timing / MFE 24h / Capture.
Snapshot-based values (`forward_returns`) WIN when present; candles fill
the gaps; every cell says its basis. Entry timing is ONE classifier
(`forward_returns.entry_timing`) whichever source fed it.

ONE POSITION, ONE WINDOW, ONE RESOLUTION (review, 2026-10-10). The first
cut merged every position on a token into one fetch span (the page's
asks, and a sweep that took MIN..MAX across all wallets) and accepted ANY
stored range covering a window, however coarse -- so a two-day trade could
be read off the 12h candles a half-year position was fetched at, and its
"peak while held" included hours after it sold. Now each position's window
is its own queue entry, `plan()` is the one place its resolution is
decided (the reader's acceptance and the worker's fetch both use it), and
a coarser stored range than that is not coverage.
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

#: How far before the first buy a position's fetch starts (the pool picked
#: is the one that existed by then).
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
#: A token the index listed no pool for is asked again after this.
RETRY_NEGATIVE = 7 * 86400
#: A refused or failed attempt is retried after this.
RETRY_FAILED = 30 * 60

#: The want-list's bound: a page cannot grow it without limit.
MAX_WANT = 500
#: The background sweep (only when nothing is queued): positions traded in
#: the last RETENTION whose window no stored range covers and whose token
#: has no snapshot since, a few windows per sweep.
SWEEP_EVERY = 15 * 60
SWEEP_TOKENS = 8
#: How many of the newest-inserted trades the sweep groups (`sweep`).
SWEEP_ROWS = 50_000

PAGE, SWEEP = 0, 5

#: (chain, token, window start) -> the window. One entry per POSITION.
_want: dict = {}
#: Keys being fetched right now.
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


# ------------------------------------------------------- one position ----

def main_step(span: int):
    """The finest GeckoTerminal step that spans `span` in MAX_CANDLES."""
    from audit.prices import STEPS
    for step in STEPS:
        if step[2] * MAX_CANDLES >= span:
            return step
    return STEPS[-1]


def _span(lo: int, hi: int, now: int, ret: int) -> tuple:
    """The part of a requested window the free index can answer: no older
    than its RETENTION, no later than now. `_fetch` reads exactly this."""
    return max(int(lo), now - ret), min(now, int(hi))


def plan(a: int, z: int, is_open: bool, now: int,
         ret: int | None = None) -> dict:
    """One position's windows, decided in ONE place for the reader, the
    sweep and the worker:

        req    what is queued: a day before the first buy to the later of
               its end and the opening buy's first 24h
        main   what must be covered for the peak: the fetch's start to the
               position's end (an open one: within OPEN_REFRESH of now)
        step   the resolution `_fetch` reads `req` at -- and the COARSEST
               stored range that counts as covering `main`
        mfe    the opening buy's first 24h (so far), at <= MFE_MAX_STEP

    The step comes from the same span `_fetch` measures, so the worker never
    stores a range the reader then refuses; as time passes an open
    position's span only grows, so its step only coarsens."""
    ret = _retention() if ret is None else ret
    req = (int(a) - PRE_ENTRY, max(int(z), int(a) + MFE_WINDOW))
    lo, hi = _span(*req, now, ret)
    step = main_step(max(1, hi - lo))[2]
    end = max(int(a), int(z) - OPEN_REFRESH) if is_open else int(z)
    return {"req": req, "main": (lo, end), "step": step,
            "mfe": (int(a), min(int(a) + MFE_WINDOW, now))}


# ------------------------------------------------------------- the queue --

def _key(chain: str, token: str, lo) -> tuple:
    return (chain, norm_address(chain, token), int(lo))


def want(chain: str, token: str, lo: int, hi: int, *, buys=(),
         is_open: bool = False, priority: int = PAGE,
         now: int | None = None) -> bool:
    """Queue ONE position's window [lo, hi] (and the 24h after its opening
    buy in `buys`) for the worker. No provider call, no store write -- the
    page's reader calls this.

    Keyed by the window's START (`lo` is the opening buy less PRE_ENTRY):
    the same position asked again -- a page re-read, an open position's end
    moving to now -- updates its own entry; another position on the token
    (another wallet, another first buy) is its own entry and its own fetch.
    They are never merged into one span (the module docstring says why).
    The most urgent priority wins (the page's PAGE before the sweep's).

    True when the window is queued or being fetched now; False when it is
    not -- the list is full -- and the reader must not say "fetching"."""
    if not token or lo is None or hi is None:
        return False
    # A position filed under a chain its token cannot be on -- an 0x stray
    # the chain repair could not place, still under Solana -- is never
    # fetched: GeckoTerminal would be asked the wrong network, and its "no
    # pool on solana" is no finding about the token (the review of the
    # chain repair; `data.candles.put_state` drops such a write too).
    from audit.chains import family
    fam, on = family(token), str(chain or "").strip().lower()
    if (fam == "evm" and on == "solana") or (fam == "solana"
                                             and on not in ("", "solana")):
        return False
    k = _key(chain, token, lo)
    if k in _busy:
        return True
    cur = _want.get(k)
    if cur is None and len(_want) >= MAX_WANT:
        return False
    t = int(now or _now())
    if cur is None:
        cur = _want[k] = {"from": int(lo), "to": int(hi), "buys": [],
                          "open": bool(is_open), "priority": priority,
                          "at": t}
    else:
        cur["to"] = max(cur["to"], int(hi))
        cur["open"] = bool(cur.get("open")) or bool(is_open)
        cur["priority"] = min(cur["priority"], priority)
    for b in buys or ():
        if b and int(b) not in cur["buys"] and len(cur["buys"]) < 6:
            cur["buys"].append(int(b))
    return True


def queued(chain: str, token: str) -> bool:
    """Any window of this token queued or being fetched."""
    tok = norm_address(chain, token)
    return any(k[0] == chain and k[1] == tok for k in (*_want, *_busy))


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


def _launches(chain: str, tokens: list, sts: dict) -> dict:
    """{token: (launch ts, basis)}: the launch time STORED for the token
    (`forward_returns.launch_times`: contract creation, else a watch's age),
    else when the earliest pool GeckoTerminal listed was created. Store
    reads only."""
    stored: dict = {}
    try:
        from services import forward_returns as fr
        stored = fr.launch_times(chain, tokens) or {}
    except Exception:                                        # noqa: BLE001
        stored = {}
    words = {"contract": "the contract's creation on chain",
             "watch": "its market age when a watch opened"}
    out: dict = {}
    for tok in tokens:
        got = stored.get(tok)
        if got and got[0]:
            out[tok] = (int(got[0]), words.get(got[1], got[1]))
            continue
        fp = (sts.get(norm_address(chain, tok)) or {}).get("first_pool_ts")
        if fp:
            out[tok] = (int(fp), "the earliest pool GeckoTerminal lists for "
                                 "it was created then")
    return out


def read(chain: str, books: dict, *, need: dict | None = None,
         now: int | None = None) -> dict:
    """{token: candle facts} for the given positions, from the store only.

    Each: `state` ok | partial | fetching | queue_full | unavailable | none,
    `why`, the main timeframe `tf`, `high` (the highest high of the candles
    that START at or after the first buy and END by the exit -- an open
    position's up to now), `mfe_high` (highest <=1h high in the 24h after
    the opening buy) with `mfe_n` candles, `mfe_tf`, `mfe_hours`, and
    `launch_ts`/`launch_basis`. A token in `need` whose window is not
    covered AT ITS OWN RESOLUTION is queued here (`want`) and reads
    `fetching` -- or `queue_full`, said as such, when the list had no
    room. One the index listed no pool for reads `unavailable` with the
    reason. A handful of bounded reads for the whole table."""
    t = int(now or _now())
    need = need or {}
    ret = _retention()
    sts = DC.states(chain, list(books)) or {}
    launch = _launches(chain, list(books), sts)
    out: dict = {}
    asks: list = []
    plans: dict = {}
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
        p = plan(a, z, bool(b.get("open")), t, ret)
        main = DC.covering(st, *p["main"], max_step=p["step"])
        mfe = DC.covering(st, *p["mfe"], max_step=MFE_MAX_STEP)
        plans[token] = (a, z, main, mfe, st, p)
        if main:
            # The peak WHILE HELD: a candle straddling the last sell holds
            # time after it, so a closed position counts only candles that
            # end by its exit (review, 2026-10-10).
            end = z if b.get("open") else z - int(main["step"])
            asks.append({"token": token, "tf": main["tf"], "lo": a,
                         "hi": end, "k": (token, "high")})
        if mfe:
            asks.append({"token": token, "tf": mfe["tf"], "lo": a,
                         "hi": a + MFE_WINDOW - int(mfe["step"]),
                         "k": (token, "mfe")})
    got = DC.aggregate(chain, asks) if asks else []
    agg: dict = {}
    for ask, g in zip(asks, got or []):
        agg[ask["k"]] = g or {}
    for token, (a, z, main, mfe, st, p) in plans.items():
        hi_ = agg.get((token, "high")) or {}
        mf = agg.get((token, "mfe")) or {}
        lt, lb = launch.get(token) or (None, None)
        row = {"tf": main["tf"] if main else None,
               "high": hi_.get("hi") if hi_.get("n") else None,
               "high_n": hi_.get("n") or 0,
               "mfe_high": mf.get("hi") if mf.get("n") else None,
               "mfe_n": mf.get("n") or 0,
               "mfe_tf": mfe["tf"] if mfe else None,
               "mfe_hours": (min(MFE_WINDOW, t - a) / 3600.0),
               "launch_ts": lt, "launch_basis": lb,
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
            # NO_POOL is about the token, so it answers every window. An
            # empty answer (NO_CANDLES) is about the windows it was asked
            # for -- those are covered above and read "no candle"; another
            # position's window has not been asked yet.
            if stt == DC.NO_POOL and since < RETRY_NEGATIVE:
                row.update(state="partial" if (main or mfe) else "unavailable",
                           why=(st or {}).get("why"))
            elif need.get(token):
                if want(chain, token, *p["req"], buys=[a],
                        is_open=bool(books[token].get("open")), now=t):
                    row.update(state="fetching",
                               why=("candles for this position's window are "
                                    "queued for the background pass "
                                    "(GeckoTerminal)"
                                    + ("; the last attempt was refused and "
                                       "is being retried" if stt == DC.FAILED
                                       else "")))
                else:
                    # Not queued, so not "fetching" (review, 2026-10-10):
                    # a cell that promises a fetch nobody will make.
                    row.update(state="queue_full",
                               why=(f"not queued: the background candle list "
                                    f"is full ({MAX_WANT} windows waiting) — "
                                    f"opening this page again asks again"))
            else:
                row.update(state="partial" if (main or mfe) else "none",
                           why=None)
        out[token] = row
    return out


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


def _age(a, cs: dict) -> tuple:
    """(the token's age at the opening buy, None) or (None, why)."""
    launch = cs.get("launch_ts")
    if not a or launch is None:
        return None, "no launch time stored for this token"
    if int(a) < int(launch):
        # The same rule as the stored measurement (`entry_context`): clocks
        # that disagree claim no age.
        return None, ("the launch time on record is after the buy — the "
                      "clocks disagree, so no age is claimed")
    return int(a) - int(launch), None


def cells(row: dict, b: dict, cs: dict | None, *, now: int | None = None) -> None:
    """Fill one outcome row's `timing`, `mfe_24h` and `capture` cells.

    Snapshot values (`row["entry"]`, the stored forward measurement of the
    opening buy) win; candles fill what they left empty. Each cell is
    {value, basis, source, state, why}; state `fetching` while the candles
    are queued."""
    from services import forward_returns as fr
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

    # The opening buy's best move in its first day, off candles.
    mfe_c = (round((cs["mfe_high"] / open_px - 1.0) * 100.0, 1)
             if cs.get("mfe_high") and open_px else None)

    # MFE 24h -- the opening buy's best move in its first day.
    if e.get("mfe_pct") is not None:
        row["mfe_24h"] = _cell(e["mfe_pct"], (
            "sampled: the best stored snapshot in the 24h after the opening "
            "buy, against that buy's price"), "snapshots")
    elif mfe_c is not None:
        hours = cs.get("mfe_hours") or 24
        part = (f" — only {hours:.0f}h of the 24h have passed"
                if a and t < a + MFE_WINDOW else "")
        row["mfe_24h"] = _cell(
            mfe_c,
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

    # Entry timing -- ONE definition for the column (review, 2026-10-10):
    # `forward_returns.entry_timing`, the classifier the stored measurement
    # uses, fed here with the candle 24h MFE, the candle count as its
    # samples and the token's age from the launch time `read` found. The
    # first cut placed the average entry between a low and a peak instead,
    # so one column meant two things depending on which source filled it.
    if e.get("entry_timing") and e["entry_timing"] != "UNKNOWN":
        row["timing"] = _cell(e["entry_timing"], e.get("timing_basis"),
                              "snapshots")
    else:
        age, age_why = _age(a, cs)
        label, why = fr.entry_timing(
            age, mfe_c, (cs.get("mfe_n") or 0) if mfe_c is not None else 0,
            source="candles")
        if label == "UNKNOWN":
            row["timing"] = _missing(cs, cs.get("why") or why,
                                     e.get("timing_basis") or ewhy)
        elif why.startswith("age:"):
            row["timing"] = _cell(label, (
                f"{why} (launch: {cs.get('launch_basis')})"), "launch")
        else:
            row["timing"] = _cell(label, (
                f"candles ({cs.get('mfe_tf')}, GeckoTerminal, "
                f"{cs.get('mfe_n') or 0} in the 24h): {why}"), "candles")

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


async def _read(client, chain: str, token: str, pool: str, step, before: int,
                net: str, limit: int) -> tuple:
    """One OHLCV read: (rows or None on a refusal, HTTP requests made).

    Every request is a call and gets its usage row: `prices._candles`
    retries a 429/5xx twice inside, and the pass's budget counted the three
    as one (review, 2026-10-10). Never raises -- an error is a refusal."""
    from audit import prices
    tries: list = []
    try:
        rows = await prices._candles(client, pool, step, before, net=net,
                                     token=token, full=True, limit=limit,
                                     attempts=tries)
    except Exception as e:                                   # noqa: BLE001
        rows = None
        tries.append(type(e).__name__)
    tries = tries or [None]
    for i, s in enumerate(tries):
        last = i == len(tries) - 1
        _record(chain, token, (rows is not None) if last else False,
                rate_limited=(s == 429),
                status=None if s is None else str(s))
    return rows, len(tries)


async def _fetch(client, chain: str, token: str, w: dict, st: dict | None,
                 now: int, room: int) -> dict:
    """One position's window: the pool (once per token), the main candles,
    and the 24h after its opening buy at 1h when the main step is coarser.
    Returns {calls, done, refused}. Never raises."""
    from audit import chains, chart
    net = chains.get(chain).gecko
    ret = _retention()
    calls = 0
    pool = (st or {}).get("pool")
    first_pool = None
    if not pool:
        if room < 2:
            return {"calls": 0, "done": False, "refused": False}
        # Every HTTP request is a call: a public 429 answered by a CoinGecko
        # key (`audit/gecko.py`) is two, and the pass's budget counts both.
        tries: list = []
        got = await chart.pools(client, token, net, attempts=tries)
        calls += max(1, len(tries))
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
        # The token cannot have traded before its first pool: the launch
        # time the candle-filled Entry timing falls back on.
        first_pool = min((int(p["created_ts"]) for p in got
                          if p.get("created_ts")), default=None)
    lo, hi = _span(w["from"], w["to"], now, ret)
    ranges: list = []
    stored = 0
    if hi > lo:
        step = main_step(hi - lo)
        from audit import prices
        limit = min(prices.LIMIT, (hi - lo) // step[2] + 3)
        rows, n = await _read(client, chain, token, pool, step,
                              hi + step[2], net, limit)
        calls += n
        if rows is None:
            DC.put_state(chain, token, DC.FAILED, pool=pool, now=now,
                         first_pool_ts=first_pool,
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
        rows, n = await _read(client, chain, token, pool, ("hour", 1, 3600),
                              mhi + 3600, net, 26)
        calls += n
        if rows is None:
            DC.put_state(chain, token, DC.FAILED, pool=pool, now=now,
                         add_ranges=ranges, first_pool_ts=first_pool,
                         why="GeckoTerminal refused the candle read")
            return {"calls": calls, "done": False, "refused": True}
        stored += DC.put(chain, token, pool, "1h", rows) if rows else 0
        ranges.append({"tf": "1h", "from": mlo, "to": mhi})
    _STATE["stored"] += stored
    if stored:
        DC.put_state(chain, token, DC.OK, pool=pool, add_ranges=ranges,
                     first_pool_ts=first_pool, now=now)
    else:
        _STATE["no_candles"] += 1
        DC.put_state(chain, token, DC.NO_CANDLES, pool=pool, now=now,
                     add_ranges=ranges, first_pool_ts=first_pool,
                     why=(f"GeckoTerminal returned no candles for this "
                          f"window (pool {pool[:8]}…)"))
    return {"calls": calls, "done": done, "refused": False}


def sweep(now: int | None = None, limit: int = SWEEP_TOKENS) -> int:
    """Queue (at SWEEP priority) the windows of POSITIONS traded within the
    free history's reach -- one per (wallet, token): its first buy to its
    last trade -- that no stored range covers at that position's own
    resolution and whose token has no snapshot since. Positions the owner
    has not opened yet. Store reads only; returns the windows queued.

    Per position, not per token: one MIN..MAX span across every wallet on a
    token was fetched at the resolution of the widest, which the reader
    then refused for the short positions -- a fetch that filled nothing."""
    from data import engine
    t = int(now or _now())
    ret = _retention()
    # THE NEWEST ROWS ONLY (owner, 2026-10-29: "web is slow as fuck"). The
    # GROUP BY over every trade of the last ~190 days ran 302 s on .572's
    # boot -- on the store's one connection, so every write, the event
    # loop's included, waited for it. A position traded lately has its
    # trades among the newest inserted rows; the sweep reads those
    # (SWEEP_ROWS, the rowid range) and groups them. The rows sit in a
    # LIMITed subquery: written flat, SQLite walked `ix_trades_wallet_token`
    # whole to get the GROUP BY's order, testing the id on every entry.
    rows = engine.query(
        "SELECT chain, token, wallet, "
        "MIN(CASE WHEN side='buy' THEN ts END) AS a, MAX(ts) AS z FROM "
        "(SELECT chain, token, wallet, side, ts FROM trades "
        " WHERE id > (SELECT COALESCE(MAX(id), 0) FROM trades) - ? "
        " AND ts >= ? AND token IS NOT NULL LIMIT ?) "
        "GROUP BY chain, token, wallet ORDER BY MAX(ts) DESC LIMIT 200",
        (SWEEP_ROWS, t - ret, SWEEP_ROWS)) or []
    by: dict = {}
    for r in rows:
        if r.get("a") is not None:
            by.setdefault(r["chain"], []).append(r)
    n = 0
    for chain, rs in by.items():
        toks = list(dict.fromkeys(r["token"] for r in rs))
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
            if tok in sampled:
                continue
            st = have.get(norm_address(chain, tok))
            if (st or {}).get("state") == DC.NO_POOL and \
                    t - int(st.get("tried_at") or 0) < RETRY_NEGATIVE:
                continue
            a = int(r["a"])
            z = max(a, int(r["z"]))
            p = plan(a, z, False, t, ret)
            if DC.covering(st, *p["main"], max_step=p["step"]) and \
                    DC.covering(st, *p["mfe"], max_step=MFE_MAX_STEP):
                continue
            k = _key(chain, tok, p["req"][0])
            if k in _want or k in _busy:
                continue
            if want(chain, tok, *p["req"], buys=[a], priority=SWEEP, now=t):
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
    for k, w in items:
        chain, token = k[0], k[1]
        if out["calls"] >= budget:
            break
        st = (DC.states(chain, [token]) or {}).get(token)
        if st and st.get("state") == DC.FAILED \
                and t - int(st.get("tried_at") or 0) < RETRY_FAILED:
            continue
        _busy.add(k)
        _want.pop(k, None)
        try:
            got = await _fetch(client, chain, token, w, st, t,
                               budget - out["calls"])
        except Exception as e:                               # noqa: BLE001
            got = {"calls": 1, "done": False, "refused": False}
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:80]}"
        finally:
            _busy.discard(k)
        out["calls"] += got["calls"]
        out["tokens"] += 1
        again = dict(buys=w.get("buys"), is_open=bool(w.get("open")),
                     priority=w["priority"], now=w["at"])
        if got["done"]:
            out["done"] += 1
        elif not got.get("refused") and got["calls"] == 0:
            # No room this pass for its pool + candles: back in line.
            want(chain, token, w["from"], w["to"], **again)
            break
        elif not got["done"]:
            want(chain, token, w["from"], w["to"], **again)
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
            "budget": {"provider": "geckoterminal (free, keyless; CoinGecko "
                                   "onchain keys answer its 429s)",
                       "calls_per_pass": CALLS_PER_PASS,
                       "every_sec": PASS_EVERY,
                       "max_calls_per_min": CALLS_PER_PASS * 60 // PASS_EVERY,
                       "cool_down_sec": COOL_DOWN}}

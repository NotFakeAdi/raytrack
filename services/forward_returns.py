"""What happened AFTER each tracked-wallet buy, measured from stored samples.

THE QUESTION THIS ANSWERS. "Is this wallet worth following" was answered
from two things: its own realised P&L (the ledger) and how the bot's ALERTS
on it turned out (`alert_performance`). Neither says what a follower cares
about -- if I had bought when it bought, or a few minutes later, what would
the next day have looked like? `snapshot_pass` (services/watch_passes.py)
now samples every wallet-bought token into `token_performance_snapshots`,
and this module turns those samples into one row per buy.

READS ONLY WHAT IS STORED. No provider is asked anything: the entry is the
wallet's own fill (`trades.price_usd`), every later price is a stored
snapshot. That is the only reason it can run on a clock.

THE RULES IT KEEPS (each of them a way this kind of number has lied):

  * NEAREST SAMPLE, WITHIN A TOLERANCE, OR UNKNOWN. A horizon is read from
    the snapshot nearest its offset and only if that snapshot is inside the
    documented tolerance (HORIZONS). A horizon with nothing in tolerance is
    UNKNOWN with the reason -- never 0, and never interpolated across the
    gap between two samples either side of it. A price the store did not
    see is not a price.
  * SAMPLED, AND SAYS SO. Snapshots are ~30 minutes apart (SNAPSHOT_EVERY),
    so the peak, the drawdown and the time to the first move are the SAMPLED
    ones: the true peak is at least the sampled peak, and the first move
    happened at or before the snapshot that shows it. Short horizons (+5m,
    +1m follow) are often unknown for exactly this reason, and that is the
    honest answer rather than a gap to fill.
  * ONLY MATURED BUYS. A buy is measured once its longest horizon plus that
    horizon's tolerance has passed (MATURE_AFTER), so no row is ever written
    with a horizon that could still arrive.
  * PEAK CAPTURE ON ONE BASELINE. The audit found the older "profit capture"
    divided exit ROI against the wallet's cost basis by peak ROI against the
    ALERT trigger price -- two different entries in one ratio. Here both
    sides start from the wallet's own entry: (exit - entry) / (peak - entry),
    and only when a sampled peak exists inside the holding window.

Followability, the episode dedupe and every threshold are documented on the
constants below. `wallet_stats` / `stats_for` are the readers: one indexed
read each, never a recomputation.
"""
from __future__ import annotations

import time

from data import cursors, engine
from data.models import norm_address
from data.repo import safe

# ------------------------------------------------------------- constants --

#: (label, offset seconds, tolerance seconds). The tolerance is how far the
#: nearest snapshot may sit from the offset and still BE that horizon. Each
#: is under half the offset, so +5m can never be answered by the buy's own
#: moment and +4h never by the +1h sample. With the 30-minute sampling
#: cadence the +1h tolerance (15m) is exactly half a sampling interval, so
#: a token sampled on schedule always answers it; +5m/+15m/+30m only when a
#: sample happened to land close (the snapshot pass takes wallet-bought
#: tokens first, so the first sample usually lands within one worker turn).
HORIZONS: tuple = (
    ("5m", 5 * 60, 2 * 60),
    ("15m", 15 * 60, 5 * 60),
    ("30m", 30 * 60, 10 * 60),
    ("1h", 3600, 15 * 60),
    ("4h", 4 * 3600, 40 * 60),
    ("24h", 24 * 3600, 3 * 3600),
)
HORIZON_LABELS = tuple(h[0] for h in HORIZONS)

#: The window MFE, MAE, time to peak, followability and the first move are
#: read over: (buy, buy + 24h].
PEAK_WINDOW = 24 * 3600

#: A buy is measured only once every horizon could have been sampled:
#: the longest offset plus its tolerance.
MATURE_AFTER = HORIZONS[-1][1] + HORIZONS[-1][2]

#: Followability: (label, delay, tolerance). The share of the move still
#: available to somebody who bought `delay` after the wallet, at the nearest
#: snapshot within tolerance of that moment (and after the buy).
FOLLOW_DELAYS: tuple = (
    ("1m", 60, 60),
    ("5m", 5 * 60, 2 * 60),
    ("15m", 15 * 60, 5 * 60),
)

#: THE FIRST MEANINGFUL MOVE: the first sampled price at least this far ABOVE
#: the wallet's entry. Twenty percent because it clears what a follower pays
#: to get in and out of a thin pool (slippage both ways plus fees routinely
#: reach 5-10% on the tokens tracked wallets buy) by a margin, so a move this
#: size is one a follower could actually have kept. Up only: a follower's
#: question is how long they have before the opportunity starts running.
MEANINGFUL_MOVE_PCT = 20.0

#: ONE DECISION, ONE SAMPLE. A wallet laddering into one token -- ten buys in
#: forty minutes -- made one decision, and counted per buy it would cross
#: every sample floor on a single token. Aggregates and the signal gate count
#: EPISODES: buys of one token within this long of the episode's first buy
#: collapse to that first buy.
EPISODE_SEC = 3600

#: Buys measured per pass, at most. Two indexed reads each (the token's
#: snapshots and the wallet's trades in it). The alpha worker turns every ten
#: minutes, so this is ~29K buys a day -- far above what tracked wallets make.
PER_PASS = 200

#: Open positions re-checked for peak capture per pass, how often each, and
#: for how long after the buy. After CAPTURE_MAX_AGE an unclosed position
#: stays OPEN -- "open when last checked", which is what it was.
CAPTURE_PER_PASS = 50
CAPTURE_RECHECK = 6 * 3600
CAPTURE_MAX_AGE = 30 * 86400

#: A buy stamped more than this far in the FUTURE is a bad timestamp, not an
#: immature buy. Without the skip it would never mature and would hold the
#: cursor in place for ever.
FUTURE_SKEW = 86400

#: Trades read per (wallet, token) when replaying the round trip.
TRIP_ROWS = 2000

JOB = "forward:buys"

# Peak-capture states. Only MEASURED carries a number.
CAP_MEASURED = "MEASURED"
CAP_OPEN = "OPEN"                 # position not closed (yet, or when last checked)
CAP_NO_PEAK = "NO_PEAK"           # no snapshot inside the holding window
CAP_NO_UPSIDE = "NO_UPSIDE"       # nothing sampled above the entry: ratio undefined
CAP_UNPRICED = "UNPRICED"         # an exit had no price
CAP_UNKNOWN_QTY = "UNKNOWN_QTY"   # a trade had no quantity: the round trip is unknowable
CAP_NO_RECORD = "NO_RECORD"       # the buy is not in the trades read back

_DUST = 1e-9


def _now() -> int:
    return int(time.time())


def _pct(price: float, entry: float) -> float:
    return round((float(price) / float(entry) - 1.0) * 100.0, 2)


def _median(vals: list):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    m = len(v) // 2
    return float(v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2)


def _mins(sec: int) -> str:
    return f"{int(sec) // 60}m" if sec < 3600 else f"{sec / 3600:g}h"


# ------------------------------------------------------------ the measure --

def nearest(snaps: list, target: int, tol: int, *, after: int):
    """The (ts, price) nearest `target` within `tol`, strictly after `after`.

    None when nothing is in tolerance. Never an interpolation: two samples
    either side of a gap are two samples, not a line through it. Ties go to
    the earlier sample, which is the one a follower could have acted on.
    """
    best = None
    for ts, p in snaps:
        if ts <= after or abs(ts - target) > tol:
            continue
        if best is None or abs(ts - target) < abs(best[0] - target):
            best = (ts, p)
    return best


def measure(entry: float, buy_ts: int, snaps: list) -> dict:
    """Every forward figure for ONE buy, from (ts, price) samples. Pure.

    `snaps` are the token's stored snapshots, any order; only those after
    the buy are read. Returns the horizon returns (%), the sampled MFE/MAE
    (%), time to peak, followability shares, the first meaningful move and
    `unknown` -- one reason per figure that could not be read.
    """
    buy_ts = int(buy_ts)
    entry = float(entry)
    s = sorted((int(t), float(p)) for t, p in snaps
               if t is not None and p is not None and float(p) > 0)
    after = [x for x in s if x[0] > buy_ts]
    out: dict = {"returns": {}, "unknown": {}, "coverage": 0}
    for label, off, tol in HORIZONS:
        got = nearest(s, buy_ts + off, tol, after=buy_ts)
        if got is None:
            if not after:
                why = "no snapshot of this token after the buy"
            else:
                gap = min(abs(t - (buy_ts + off)) for t, _ in after)
                why = (f"no snapshot within ±{_mins(tol)} of +{label} "
                       f"(nearest {_mins(gap)} away)")
            out["returns"][label] = None
            out["unknown"][label] = why
        else:
            out["returns"][label] = _pct(got[1], entry)
            out["coverage"] += 1

    win = [x for x in after if x[0] <= buy_ts + PEAK_WINDOW]
    out["samples_24h"] = len(win)
    out.update(mfe_pct=None, mae_pct=None, time_to_peak_sec=None,
               peak_price_usd=None, time_to_move_sec=None,
               follow={lab: None for lab, _, _ in FOLLOW_DELAYS})
    if not win:
        why = "no snapshot in the 24h after the buy"
        for k in ("mfe", "mae", "time_to_peak", "first_move"):
            out["unknown"][k] = why
        for lab, _, _ in FOLLOW_DELAYS:
            out["unknown"][f"follow_{lab}"] = why
        return out

    peak_ts, peak = max(win, key=lambda x: (x[1], -x[0]))   # first at the max
    low = min(p for _, p in win)
    out["peak_price_usd"] = peak
    out["mfe_pct"] = _pct(peak, entry)
    # MAE as a signed excursion capped at zero: 0.0 is MEASURED ("never
    # sampled below the entry"), which is why it needs at least one sample
    # and is None without one.
    out["mae_pct"] = min(0.0, _pct(low, entry))
    out["time_to_peak_sec"] = peak_ts - buy_ts

    hit = next((t for t, p in win
                if p >= entry * (1 + MEANINGFUL_MOVE_PCT / 100.0)), None)
    if hit is None:
        out["unknown"]["first_move"] = (f"no sampled move of "
                                        f"+{MEANINGFUL_MOVE_PCT:g}% in 24h")
    else:
        out["time_to_move_sec"] = hit - buy_ts

    if peak <= entry:
        for lab, _, _ in FOLLOW_DELAYS:
            out["unknown"][f"follow_{lab}"] = ("nothing sampled above the "
                                              "entry: no move to follow")
        return out
    for lab, delay, tol in FOLLOW_DELAYS:
        f = nearest(win, buy_ts + delay, tol, after=buy_ts)
        if f is None:
            out["unknown"][f"follow_{lab}"] = (f"no snapshot within "
                                              f"±{_mins(tol)} of +{lab}")
            continue
        # The peak still AHEAD of the follower, not the wallet's peak: a
        # follower who bought after the top had only what came after it.
        ahead = max(p for t, p in win if t >= f[0])
        out["follow"][lab] = round((ahead - f[1]) / (peak - entry), 3)
    return out


def round_trip(trades: list, buy_id) -> dict:
    """The round trip (first buy from flat to back to flat) holding `buy_id`.

    `trades` are this wallet's rows in this token, any order. Quantities
    decide where a trip ends -- a dust remainder counts as flat, the same
    threshold `intel.positions` uses. A missing quantity anywhere before the
    trip closes makes it unknowable, and it says so rather than guessing.
    """
    rows = sorted(trades, key=lambda r: (int(r.get("ts") or 0),
                                         int(r.get("id") or 0)))
    qty = bought = 0.0
    trip: list = []
    in_trip = contains = broken = False
    for r in rows:
        side = r.get("side")
        q = r.get("qty")
        if not in_trip:
            if side != "buy":
                continue             # an exit with nothing open: an orphan
            in_trip, trip, qty, bought = True, [], 0.0, 0.0
        trip.append(r)
        if r.get("id") == buy_id:
            contains = True
        if q is None or float(q) <= 0:
            broken = True
        elif side == "buy":
            qty += float(q)
            bought += float(q)
        else:
            qty -= float(q)
        if contains and broken:
            return {"state": CAP_UNKNOWN_QTY, "trades": trip}
        if not broken and qty <= max(_DUST, bought * _DUST):
            if contains:
                return {"state": "closed", "trades": trip,
                        "close_ts": int(r.get("ts") or 0)}
            in_trip = False
    if contains:
        return {"state": CAP_OPEN, "trades": trip}
    return {"state": CAP_NO_RECORD, "trades": []}


def peak_capture(entry: float, buy_id, buy_ts: int, trip: dict,
                 peak_price) -> dict:
    """(exit - entry) / (peak - entry), both from the wallet's own entry.

    `peak_price` is the highest SAMPLED price in (buy, close], or None when
    no snapshot fell inside the holding window. The exit is the
    quantity-weighted price of the trip's sells after this buy. The token
    traded at the exit price, so the true peak is at least the exit: a
    sampled peak below it is raised to it (capture 1.0), never left to read
    as a capture above 100%.
    """
    st = trip.get("state")
    if st != "closed":
        why = {CAP_OPEN: "position still open",
               CAP_UNKNOWN_QTY: "a trade in this position has no quantity",
               CAP_NO_RECORD: "the buy was not found in the wallet's trades"}
        return {"state": st, "value": None, "exit_price_usd": None,
                "why": why.get(st, st)}
    seen = False
    sells = []
    for r in trip["trades"]:
        if r.get("id") == buy_id:
            seen = True
            continue
        if seen and r.get("side") == "sell":
            sells.append(r)
    if not sells:
        return {"state": CAP_UNPRICED, "value": None, "exit_price_usd": None,
                "why": "no exit after this buy"}
    if any(r.get("price_usd") is None or float(r["price_usd"]) <= 0
           for r in sells):
        return {"state": CAP_UNPRICED, "value": None, "exit_price_usd": None,
                "why": "an exit could not be priced"}
    qty = sum(float(r["qty"]) for r in sells)
    exit_px = sum(float(r["qty"]) * float(r["price_usd"]) for r in sells) / qty
    if peak_price is None:
        return {"state": CAP_NO_PEAK, "value": None, "exit_price_usd": exit_px,
                "why": "no snapshot while the position was held"}
    peak = max(float(peak_price), exit_px)
    if peak <= entry:
        return {"state": CAP_NO_UPSIDE, "value": None,
                "exit_price_usd": exit_px,
                "why": "nothing sampled above the entry while held"}
    return {"state": CAP_MEASURED, "exit_price_usd": exit_px, "why": None,
            "value": round((exit_px - entry) / (peak - entry), 3)}


# ---------------------------------------------------------------- reading --

def _snaps(chain: str, token: str, lo: int, hi: int) -> list:
    return [(r["ts"], r["price_usd"]) for r in engine.query(
        "SELECT ts, price_usd FROM token_performance_snapshots "
        "WHERE chain=? AND token=? AND ts > ? AND ts <= ? "
        "AND price_usd IS NOT NULL AND price_usd > 0 ORDER BY ts",
        (chain, token, int(lo), int(hi))) or []]


def _trades_of(chain: str, wallet: str, token: str) -> list:
    return engine.query(
        "SELECT id, side, qty, price_usd, ts FROM trades "
        "WHERE chain=? AND wallet=? AND token=? ORDER BY ts, id LIMIT ?",
        (chain, wallet, token, TRIP_ROWS)) or []


def _capture_for(chain: str, buy: dict, entry: float, snaps: list) -> dict:
    trip = round_trip(_trades_of(chain, buy["wallet"], buy["token"]),
                      buy["id"])
    peak = None
    if trip.get("state") == "closed":
        close = trip["close_ts"]
        buy_ts = int(buy["ts"])
        inside = [p for t, p in snaps if buy_ts < t <= close]
        if close > buy_ts + PEAK_WINDOW + HORIZONS[-1][2]:
            # Held past what the forward read covered: one aggregate read
            # for the rest of the holding window, not every row of it.
            row = engine.one(
                "SELECT MAX(price_usd) AS hi FROM token_performance_snapshots "
                "WHERE chain=? AND token=? AND ts > ? AND ts <= ? "
                "AND price_usd IS NOT NULL AND price_usd > 0",
                (chain, buy["token"], buy_ts, close)) or {}
            if row.get("hi") is not None:
                inside.append(float(row["hi"]))
        peak = max(inside) if inside else None
    return peak_capture(entry, buy["id"], int(buy["ts"]), trip, peak)


# ---------------------------------------------------------------- writing --

_COLS = ("chain", "wallet", "token", "tx_hash", "trade_id", "buy_ts",
         "entry_price_usd", "entry_usd",
         "ret_5m_pct", "ret_15m_pct", "ret_30m_pct", "ret_1h_pct",
         "ret_4h_pct", "ret_24h_pct", "samples_24h", "mfe_pct", "mae_pct",
         "time_to_peak_sec", "peak_price_usd", "follow_1m", "follow_5m",
         "follow_15m", "time_to_move_sec", "capture_state", "peak_capture",
         "exit_price_usd", "capture_checked_at", "unknown", "coverage",
         "computed_at")
_KEY = ("chain", "tx_hash", "wallet", "token")


def _store(buy: dict, m: dict, cap: dict, now: int) -> bool:
    unknown = dict(m["unknown"])
    if cap.get("why"):
        unknown["peak_capture"] = cap["why"]
    vals = {
        "chain": buy["chain"], "wallet": buy["wallet"], "token": buy["token"],
        "tx_hash": buy["tx_hash"], "trade_id": buy["id"],
        "buy_ts": int(buy["ts"]), "entry_price_usd": float(buy["price_usd"]),
        "entry_usd": buy.get("usd"),
        **{f"ret_{h}_pct": m["returns"].get(h) for h in HORIZON_LABELS},
        "samples_24h": m["samples_24h"], "mfe_pct": m["mfe_pct"],
        "mae_pct": m["mae_pct"], "time_to_peak_sec": m["time_to_peak_sec"],
        "peak_price_usd": m["peak_price_usd"],
        **{f"follow_{lab}": m["follow"].get(lab) for lab, _, _ in FOLLOW_DELAYS},
        "time_to_move_sec": m["time_to_move_sec"],
        "capture_state": cap["state"], "peak_capture": cap.get("value"),
        "exit_price_usd": cap.get("exit_price_usd"),
        "capture_checked_at": now, "unknown": engine.encode(unknown),
        "coverage": m["coverage"], "computed_at": now,
    }
    sets = ", ".join(
        f"{c}=COALESCE(excluded.{c}, buy_forward_returns.{c})"
        for c in _COLS if c not in _KEY)
    return engine.execute(
        f"INSERT INTO buy_forward_returns({','.join(_COLS)}) "
        f"VALUES({','.join('?' for _ in _COLS)}) "
        f"ON CONFLICT (chain, tx_hash, wallet, token) DO UPDATE SET {sets}",
        tuple(vals[c] for c in _COLS), write=True)


def measure_buy(buy: dict, *, now: int | None = None) -> dict:
    """Measure and store one buy (a `trades` row). Returns what was stored."""
    t = int(now or _now())
    chain = buy["chain"]
    buy_ts = int(buy["ts"])
    entry = float(buy["price_usd"])
    snaps = _snaps(chain, buy["token"], buy_ts, buy_ts + MATURE_AFTER)
    m = measure(entry, buy_ts, snaps)
    cap = _capture_for(chain, buy, entry, snaps)
    _store(buy, m, cap, t)
    return {"measure": m, "capture": cap}


def _recheck_open(now: int, limit: int = CAPTURE_PER_PASS) -> set:
    """Positions that were open when measured, re-asked whether they closed."""
    touched: set = set()
    rows = engine.query(
        "SELECT id, chain, wallet, token, trade_id, buy_ts, entry_price_usd, "
        "unknown FROM buy_forward_returns WHERE capture_state=? "
        "AND capture_checked_at <= ? AND buy_ts >= ? "
        "ORDER BY capture_checked_at LIMIT ?",
        (CAP_OPEN, now - CAPTURE_RECHECK, now - CAPTURE_MAX_AGE,
         int(limit))) or []
    for r in rows:
        buy = {"id": r["trade_id"], "chain": r["chain"], "wallet": r["wallet"],
               "token": r["token"], "ts": r["buy_ts"]}
        snaps = _snaps(r["chain"], r["token"], r["buy_ts"],
                       r["buy_ts"] + MATURE_AFTER)
        cap = _capture_for(r["chain"], buy, float(r["entry_price_usd"]), snaps)
        unknown = engine.decode(r.get("unknown")) or {}
        if cap.get("why"):
            unknown["peak_capture"] = cap["why"]
        else:
            unknown.pop("peak_capture", None)
        engine.execute(
            "UPDATE buy_forward_returns SET capture_state=?, peak_capture=?, "
            "exit_price_usd=?, capture_checked_at=?, unknown=? WHERE id=?",
            (cap["state"], cap.get("value"), cap.get("exit_price_usd"), now,
             engine.encode(unknown), r["id"]), write=True)
        if cap["state"] != CAP_OPEN:
            touched.add((r["chain"], r["wallet"]))
    return touched


# ------------------------------------------------------------- aggregates --

def episodes(rows: list) -> list:
    """One row per decision: the first buy of each token-episode."""
    kept: list = []
    last: dict = {}
    for r in sorted(rows, key=lambda r: (int(r.get("buy_ts") or 0),
                                         int(r.get("trade_id") or 0))):
        tok = r.get("token")
        start = last.get(tok)
        if start is not None and int(r["buy_ts"]) - start < EPISODE_SEC:
            continue
        last[tok] = int(r["buy_ts"])
        kept.append(r)
    return kept


def _stat(vals: list, key: str = "median") -> dict:
    v = [x for x in vals if x is not None]
    med = _median(v)
    return {key: (round(med, 3) if med is not None else None), "n": len(v)}


def _hit(vals: list) -> dict:
    v = [x for x in vals if x is not None]
    return {"pct": (round(100.0 * sum(1 for x in v if x > 0) / len(v), 1)
                    if v else None), "n": len(v)}


def aggregate(rows: list) -> dict:
    """Per-wallet figures over its stored buys, deduped to episodes. Pure.

    Every figure carries its own `n`: a median of three is not a median of
    thirty, and a reader must be able to tell which it was handed. A figure
    with n=0 is None -- unknown, never zero.
    """
    eps = episodes(rows)
    caps = [r for r in eps if r.get("capture_state") == CAP_MEASURED]
    return {
        "buys": len(rows), "episodes": len(eps),
        "with_series": sum(1 for r in eps if (r.get("samples_24h") or 0) > 0),
        "horizons": {h: _stat([r.get(f"ret_{h}_pct") for r in eps],
                              "median_pct") for h in HORIZON_LABELS},
        "hit_rate_1h": _hit([r.get("ret_1h_pct") for r in eps]),
        "hit_rate_24h": _hit([r.get("ret_24h_pct") for r in eps]),
        "mfe": _stat([r.get("mfe_pct") for r in eps], "median_pct"),
        "mae": _stat([r.get("mae_pct") for r in eps], "median_pct"),
        "time_to_peak": _stat([r.get("time_to_peak_sec") for r in eps],
                              "median_sec"),
        "peak_capture": {**_stat([r.get("peak_capture") for r in caps]),
                         "open": sum(1 for r in eps
                                     if r.get("capture_state") == CAP_OPEN)},
        "followability": {lab: _stat([r.get(f"follow_{lab}") for r in eps],
                                     "median_share")
                          for lab, _, _ in FOLLOW_DELAYS},
        "first_move": {**_stat([r.get("time_to_move_sec") for r in eps],
                               "median_sec"),
                       "threshold_pct": MEANINGFUL_MOVE_PCT,
                       "of": sum(1 for r in eps
                                 if (r.get("samples_24h") or 0) > 0)},
        "episode_sec": EPISODE_SEC,
    }


def refresh_stats(chain: str, wallet: str, *, now: int | None = None) -> dict:
    """Recompute and store one wallet's aggregate. Called by the pass only."""
    from data.retention import FORWARD_KEEP_PER_WALLET
    rows = engine.query(
        "SELECT * FROM buy_forward_returns WHERE chain=? AND wallet=? "
        "ORDER BY buy_ts DESC LIMIT ?",
        (chain, wallet, FORWARD_KEEP_PER_WALLET)) or []
    agg = aggregate(rows)
    engine.execute(
        "INSERT INTO wallet_forward_stats(chain, wallet, buys, episodes, "
        "with_series, stats, computed_at) VALUES(?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, wallet) DO UPDATE SET buys=excluded.buys, "
        "episodes=excluded.episodes, with_series=excluded.with_series, "
        "stats=excluded.stats, computed_at=excluded.computed_at",
        (chain, wallet, agg["buys"], agg["episodes"], agg["with_series"],
         engine.encode(agg), int(now or _now())), write=True)
    return agg


def _decode_stats(r: dict) -> dict:
    got = engine.decode(r.get("stats")) if isinstance(r.get("stats"), str) \
        else r.get("stats")
    return {**(got or {}), "computed_at": r.get("computed_at")}


@safe(None)
def wallet_stats(chain: str, wallet: str) -> dict | None:
    """One wallet's forward-return aggregate: ONE primary-key read.

    None when the pass has never measured a buy of it -- unknown, which the
    wallet page must not render as "no edge".
    """
    r = engine.one("SELECT stats, computed_at FROM wallet_forward_stats "
                   "WHERE chain=? AND wallet=?",
                   (chain, norm_address(chain, wallet)))
    return _decode_stats(r) if r else None


@safe({})
def stats_for(chain: str, wallets: list) -> dict:
    """Many wallets' aggregates, one read per 200 -- never one per wallet."""
    addrs = list(dict.fromkeys(norm_address(chain, w) for w in wallets if w))
    out: dict = {}
    for i in range(0, len(addrs), 200):
        part = addrs[i:i + 200]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT wallet, stats, computed_at FROM wallet_forward_stats "
                f"WHERE chain=? AND wallet IN ({marks})", (chain, *part)) or []:
            out[r["wallet"]] = _decode_stats(r)
    return out


# ------------------------------------------------------------------ pass --

def forward_pass(limit: int = PER_PASS, *, now: int | None = None) -> dict:
    """Measure matured buys from the cursor, re-check open captures, and
    refresh the aggregates of every wallet touched. Store only.

    THE CURSOR IS THE TRADE ID. Buys are read in insertion order and the
    pass stops at the first one that has not matured: the webhook writes
    trades as they happen, so everything after it is younger still. A
    backfilled (old, already mature) buy written after a live one waits at
    most MATURE_AFTER behind it -- the price of never re-reading a row.
    `cursor_ts` carries the same id, because `cursors.advance` keeps the pair
    monotone on it and a wall-clock stamp from an injected `now` would not be.
    """
    t = int(now or _now())
    out = {"measured": 0, "immature": False, "skipped_bad_ts": 0,
           "rechecked_closed": 0, "wallets": 0, "error": None}
    try:
        cid = int((cursors.cursor(JOB) or {}).get("cursor_id") or 0)
        rows = engine.query(
            "SELECT id, chain, tx_hash, wallet, token, ts, qty, usd, price_usd "
            "FROM trades WHERE id > ? AND side='buy' AND usd IS NOT NULL "
            "AND price_usd IS NOT NULL AND price_usd > 0 ORDER BY id LIMIT ?",
            (cid, int(limit))) or []
        last = cid
        touched: set = set()
        for r in rows:
            ts = int(r.get("ts") or 0)
            if ts > t + FUTURE_SKEW:
                out["skipped_bad_ts"] += 1
                last = int(r["id"])
                continue
            if ts > t - MATURE_AFTER:
                out["immature"] = True
                break
            measure_buy(r, now=t)
            out["measured"] += 1
            touched.add((r["chain"], r["wallet"]))
            last = int(r["id"])
        if last > cid:
            cursors.advance(JOB, ts=last, row_id=last)
        closed = _recheck_open(t)
        out["rechecked_closed"] = len(closed)
        touched |= closed
        for chain, wallet in touched:
            refresh_stats(chain, wallet, now=t)
        out["wallets"] = len(touched)
    except Exception as e:                                   # noqa: BLE001
        # Never raised into the worker: the passes after this one (and the
        # alerts) do not depend on it. Reported, so "off" and "failing" do
        # not look the same.
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out

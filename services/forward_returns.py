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

ENTRY QUALITY rides on the same row (owner section 14): the market cap and
liquidity AT the buy, the token's age at it from a stored launch time, where
in the move it landed (`entry_timing`), how much of the move was still there
at +24h (`persistence`) and how near the top the exit sold
(`exit_efficiency`). `buy_rows` / `wallet_rows` / `rows_for_txs` read the
rows; `trade_quality` summarises them for the wallet page. Only buys of at
least MEANINGFUL_BUY_USD are signal samples; every buy is still stored.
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
    # +6h (owner, 2026-10-25: "+1h, +6h, +24h ... one canonical helper"):
    # ±1h, so it never meets the +4h window (which ends at 4h40m).
    ("6h", 6 * 3600, 60 * 60),
    ("24h", 24 * 3600, 3 * 3600),
)
HORIZON_LABELS = tuple(h[0] for h in HORIZONS)
_HORIZON = {lab: (off, tol) for lab, off, tol in HORIZONS}

#: The horizons a TRACKED ENTRY carries (`tracked_outcomes._fold`), read by
#: the same `horizon_point` as every buy's forward returns -- one window,
#: one tolerance, one nearest-sample rule for the wallet page and Tracked
#: Alerts.
ENTRY_HORIZONS = ("1h", "6h", "24h")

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

#: A MEANINGFUL BUY, for the owner's "forward performance per meaningful
#: buy". Every priced buy is still MEASURED and STORED (the row is evidence,
#: and the per-buy table shows it), but a buy under this many dollars is
#: never a signal sample: a $3 test buy, a dust swap or a fee-sized fill
#: crossing the episode floor would let noise climb the signal ladder.
#: $25 clears dust and fee-sized fills while keeping the small real
#: positions memecoin wallets do take; an UNKNOWN size is not dust (the pass
#: only measures priced buys, so this is a guard, not a path).
MEANINGFUL_BUY_USD = 25.0

#: The market AT the buy, when the trade row did not record one: the nearest
#: stored snapshot within this of the buy's moment. Tighter than any forward
#: horizon, because liquidity and cap at the entry are the question and a
#: reading an hour away is a different market.
ENTRY_CONTEXT_TOL = 15 * 60

#: ENTRY TIMING -- where in the token's move the buy landed (the owner:
#: "distinguish good early entry from late entry"). Decided in this order:
#:   EARLY  the token was under EARLY_AGE_SEC old at the buy (basis "age"),
#:          or its SAMPLED 24h peak reached EARLY_MOVE_X times the entry --
#:          the buy came before at least half of what followed ("move");
#:   LATE   nothing sampled more than LATE_MFE_PCT above the entry in 24h --
#:          it bought at or near the top of what followed ("move");
#:   MID    a measured move between the two;
#:   UNKNOWN no age, and fewer than TIMING_MIN_SAMPLES samples in the 24h.
#: Never a quality score on its own: an early buy into a token that died is
#: still early, and the return beside it says how it went.
EARLY_AGE_SEC = 3600
EARLY_MOVE_X = 2.0
LATE_MFE_PCT = 10.0
TIMING_MIN_SAMPLES = 2
TIMINGS = ("EARLY", "MID", "LATE", "UNKNOWN")

#: Bumped when `aggregate` gains a figure, so the pass re-reads stored
#: aggregates written before it (`refresh_stale`), a few per pass -- an old
#: aggregate would otherwise lack the figure until the wallet's next buy.
AGG_VERSION = 2
STALE_PER_PASS = 50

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


def horizon_point(snaps: list, buy_ts: int, label: str):
    """THE price at +`label` after a buy: the (ts, price) sample nearest
    buy + offset inside the horizon's tolerance (`HORIZONS`), or None.
    Pure. `measure` (the wallet page's forward returns) and the tracked
    entries (`horizon_marks`) both read it, so the two can never answer
    +6h from different samples."""
    off, tol = _HORIZON[label]
    return nearest(snaps, int(buy_ts) + off, tol, after=int(buy_ts))


def horizon_marks(buy_ts: int, snaps: list, prior: dict | None = None,
                  labels: tuple = ENTRY_HORIZONS) -> dict:
    """{label: (ts, price)} for an entry folded in passes: `snaps` are the
    new (ts, price) samples, `prior` the marks an earlier pass kept
    ({label: {"ts", "price"}}), and they compete on the same rule -- a
    later, closer sample replaces an earlier one. A label with nothing in
    tolerance is absent, never a zero."""
    out: dict = {}
    for lab in labels:
        pool = list(snaps)
        old = (prior or {}).get(lab) or {}
        if old.get("ts") is not None and old.get("price") is not None:
            pool.append((int(old["ts"]), float(old["price"])))
        got = horizon_point(pool, buy_ts, lab)
        if got is not None:
            out[lab] = got
    return out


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
    p24 = None
    for label, off, tol in HORIZONS:
        got = horizon_point(s, buy_ts, label)
        if got is not None and label == HORIZONS[-1][0]:
            p24 = got[1]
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
               peak_price_usd=None, time_to_move_sec=None, persistence=None,
               follow={lab: None for lab, _, _ in FOLLOW_DELAYS})
    if not win:
        why = "no snapshot in the 24h after the buy"
        for k in ("mfe", "mae", "time_to_peak", "first_move", "persistence"):
            out["unknown"][k] = why
        for lab, _, _ in FOLLOW_DELAYS:
            out["unknown"][f"follow_{lab}"] = why
        return out

    peak_ts, peak = max(win, key=lambda x: (x[1], -x[0]))   # first at the max
    low = min(p for _, p in win)
    out["peak_price_usd"] = peak
    out["mfe_pct"] = _pct(peak, entry)
    # PERSISTENCE: the share of the sampled move still there at +24h --
    # (price at +24h - entry) / (peak - entry). 1.0 held all of it, 0.0
    # gave it all back, below 0 is under the entry. The +24h sample may sit
    # just past the peak window, so the peak it is measured against is the
    # higher of the two: a share is never above 1. No upside or no +24h
    # sample is UNKNOWN, never 0.
    top = max(peak, p24) if p24 is not None else peak
    if p24 is None:
        out["unknown"]["persistence"] = "no +24h snapshot in tolerance"
    elif top <= entry:
        out["unknown"]["persistence"] = ("nothing sampled above the entry: "
                                         "no move to keep")
    else:
        out["persistence"] = round((p24 - entry) / (top - entry), 3)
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
    # EXIT EFFICIENCY: the exit as a share of the sampled peak price while
    # held -- how near the top it sold. A different question from capture
    # (the share of the MOVE kept): a 1.0 -> 10.0 -> 8.0 trip captures 78%
    # of the move at 80% of the peak price; a 1.0 -> 1.1 -> 0.9 trip has no
    # capture at all (no upside) and still sold at 82% of the high.
    eff = round(exit_px / peak, 3) if peak > 0 else None
    if peak <= entry:
        return {"state": CAP_NO_UPSIDE, "value": None,
                "exit_price_usd": exit_px, "exit_efficiency": eff,
                "why": "nothing sampled above the entry while held"}
    return {"state": CAP_MEASURED, "exit_price_usd": exit_px, "why": None,
            "exit_efficiency": eff,
            "value": round((exit_px - entry) / (peak - entry), 3)}


def entry_timing(age_sec, mfe_pct, samples_24h, *,
                 source: str = "snapshots") -> tuple:
    """(EARLY | MID | LATE | UNKNOWN, basis) for one buy. Pure.

    The rules and thresholds are on the constants above. `age_sec` is the
    token's age at the buy (None when no launch time is stored); `mfe_pct`
    and `samples_24h` are this buy's 24h figures.

    THE ONE DEFINITION of the wallet page's Entry timing column. Its gaps
    are filled from stored candles (`services/token_candles.cells`), which
    had a classifier of its own -- where the average entry sat between a
    low and a peak -- so one column carried two definitions (review,
    2026-10-10). Now the candle path calls this, with the candle 24h MFE and
    the candle count as the samples; `source` only WORDS the basis
    ("snapshots" or "candles"), never the thresholds or their order.
    """
    candles = source == "candles"
    unit = "candles" if candles else "snapshots"
    peak = "24h candle high" if candles else "sampled 24h peak"
    if age_sec is not None and 0 <= age_sec < EARLY_AGE_SEC:
        return "EARLY", (f"age: the token was under {_mins(EARLY_AGE_SEC)} "
                         f"old at the buy")
    if mfe_pct is None or (samples_24h or 0) < TIMING_MIN_SAMPLES:
        return "UNKNOWN", ("no launch time stored and fewer than "
                           f"{TIMING_MIN_SAMPLES} {unit} in the 24h after "
                           "the buy — where it bought in the move is unknown")
    if mfe_pct >= (EARLY_MOVE_X - 1.0) * 100.0:
        return "EARLY", (f"move: the {peak} reached "
                         f"{EARLY_MOVE_X:g}x the entry — it bought before "
                         f"most of the move")
    if mfe_pct < LATE_MFE_PCT:
        return "LATE", (("move: no candle high more than " if candles else
                         "move: nothing sampled more than ")
                        + f"+{LATE_MFE_PCT:g}% above the entry in 24h — it "
                        f"bought at or near the top of what followed")
    return "MID", (f"move: the {peak} was +{LATE_MFE_PCT:g}% to "
                   f"{EARLY_MOVE_X:g}x the entry")


# ---------------------------------------------------------------- reading --

def _launch_ts(chain: str, token: str, memo: dict | None = None) -> tuple:
    """(launch ts, basis) from what is STORED, or (None, None).

    Two sources, and each says which it is:
      contract   `contracts.creation_ts` -- the chain's own creation time
                 (EVM, from an explorer read somebody already made);
      watch      `token_watches`: the token's market age when the watch
                 opened (`token_age_sec`, taken once at `started_at` and
                 never rewritten), so launch = started_at - token_age_sec.
    `tokens.first_seen` is when THIS BOT first saw the token, not when it
    launched, and is deliberately not a source (intel/early.py's trap).
    """
    key = (chain, token)
    if memo is not None and key in memo:
        return memo[key]
    got: tuple = launch_times(chain, [token]).get(token) or (None, None)
    if memo is not None:
        memo[key] = got
    return got


def launch_times(chain: str, tokens) -> dict:
    """{token: (launch ts, basis)} for the tokens with a launch time STORED,
    by `_launch_ts`'s rule (contract creation, else a watch's age) -- which
    reads one token through this, so the wallet page's candle-filled Entry
    timing ages a token exactly as the stored measurement does. Two reads
    per 200 tokens; a token with neither has no key."""
    toks = list(dict.fromkeys(t for t in tokens or [] if t))
    out: dict = {}
    for i in range(0, len(toks), 200):
        part = toks[i:i + 200]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT address, creation_ts FROM contracts WHERE chain=? AND "
                f"address IN ({marks}) AND creation_ts IS NOT NULL",
                (chain, *part)) or []:
            if r.get("creation_ts") and r["address"] not in out:
                out[r["address"]] = (int(r["creation_ts"]), "contract")
        rest = [t for t in part if t not in out]
        if not rest:
            continue
        marks = ",".join("?" for _ in rest)
        for r in engine.query(
                f"SELECT token, started_at, token_age_sec FROM token_watches "
                f"WHERE chain=? AND token IN ({marks}) AND token_age_sec IS "
                f"NOT NULL", (chain, *rest)) or []:
            if r.get("started_at") and r["token"] not in out:
                out[r["token"]] = (int(r["started_at"])
                                   - int(r["token_age_sec"]), "watch")
    return out


def entry_context(chain: str, buy: dict, *, memo: dict | None = None) -> dict:
    """The market AT this buy and the token's age at it, from stored rows.

    Entry cap and liquidity: the trade's own recorded reading first; else
    the nearest snapshot within ENTRY_CONTEXT_TOL of the buy -- the cap
    scaled to the wallet's own fill (fill price x the supply that snapshot
    implies), the liquidity as read. Age: buy time minus the launch time
    `_launch_ts` found, with its basis. Anything not found is None with its
    reason in `unknown` -- never 0, never the cap at some later moment.
    """
    buy_ts = int(buy["ts"])
    entry = float(buy["price_usd"])
    out = {"entry_mcap_usd": None, "entry_liq_usd": None,
           "entry_market_basis": None, "token_age_sec": None,
           "age_basis": None, "unknown": {}}
    # A recorded reading taken far from the buy (`cached_reading` is the
    # last one the bot happened to hold) is a different market: it is
    # passed over for a snapshot near the buy rather than called the entry.
    mts = buy.get("market_ts")
    recorded_near = (mts is None
                     or abs(int(mts) - buy_ts) <= ENTRY_CONTEXT_TOL)
    if buy.get("mcap_usd") is not None and recorded_near:
        out["entry_mcap_usd"] = float(buy["mcap_usd"])
        out["entry_liq_usd"] = (float(buy["liq_usd"])
                                if buy.get("liq_usd") is not None else None)
        out["entry_market_basis"] = (f"recorded at the buy "
                                     f"({buy.get('market_basis') or 'trade'})")
    if out["entry_mcap_usd"] is None or out["entry_liq_usd"] is None:
        near = engine.query(
            "SELECT ts, price_usd, mcap_usd, liquidity_usd, measure FROM "
            "token_performance_snapshots WHERE chain=? AND token=? "
            "AND ts >= ? AND ts <= ? ORDER BY ts",
            (chain, buy["token"], buy_ts - ENTRY_CONTEXT_TOL,
             buy_ts + ENTRY_CONTEXT_TOL)) or []
        near.sort(key=lambda r: (abs(int(r["ts"]) - buy_ts), int(r["ts"])))
        if out["entry_mcap_usd"] is None:
            snap = next((r for r in near if r.get("mcap_usd")), None)
            if snap:
                away = _mins(abs(int(snap["ts"]) - buy_ts))
                px = snap.get("price_usd")
                # Which number the snapshot's cap was (`.262`): an FDV
                # fallback says so rather than passing as a market cap.
                fdv = " (an FDV reading)" if snap.get("measure") == "fdv" else ""
                if px and float(px) > 0:
                    out["entry_mcap_usd"] = round(
                        entry * float(snap["mcap_usd"]) / float(px), 2)
                    out["entry_market_basis"] = (
                        f"derived: the fill price x the supply the snapshot "
                        f"{away} from the buy implies{fdv}")
                else:
                    out["entry_mcap_usd"] = float(snap["mcap_usd"])
                    out["entry_market_basis"] = (f"snapshot {away} from the "
                                                 f"buy{fdv}")
            else:
                out["unknown"]["entry_mcap"] = (
                    f"no cap recorded at the buy and no snapshot within "
                    f"±{_mins(ENTRY_CONTEXT_TOL)} of it")
        if out["entry_liq_usd"] is None:
            snap = next((r for r in near if r.get("liquidity_usd")), None)
            if snap:
                out["entry_liq_usd"] = float(snap["liquidity_usd"])
            else:
                out["unknown"]["entry_liq"] = (
                    f"no liquidity recorded at the buy and no snapshot "
                    f"within ±{_mins(ENTRY_CONTEXT_TOL)} of it")
    launch, basis = _launch_ts(chain, buy["token"], memo)
    if launch is None:
        out["unknown"]["token_age"] = ("no launch time stored for this token "
                                       "(no contract creation, no watch age)")
    elif buy_ts < launch:
        out["unknown"]["token_age"] = ("the stored launch time is after the "
                                       "buy — the clocks disagree, so no age "
                                       "is claimed")
    else:
        out["token_age_sec"] = buy_ts - launch
        out["age_basis"] = basis
    return out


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
         "ret_4h_pct", "ret_6h_pct", "ret_24h_pct", "samples_24h",
         "mfe_pct", "mae_pct",
         "time_to_peak_sec", "peak_price_usd", "follow_1m", "follow_5m",
         "follow_15m", "time_to_move_sec", "capture_state", "peak_capture",
         "exit_price_usd", "capture_checked_at", "unknown", "coverage",
         "computed_at",
         # Entry quality (section 14) and persistence (17).
         "entry_mcap_usd", "entry_liq_usd", "entry_market_basis",
         "token_age_sec", "age_basis", "entry_timing", "timing_basis",
         "persistence", "exit_efficiency")
_KEY = ("chain", "tx_hash", "wallet", "token")


def _store(buy: dict, m: dict, cap: dict, now: int,
           ctx: dict | None = None) -> bool:
    unknown = dict(m["unknown"])
    if cap.get("why"):
        unknown["peak_capture"] = cap["why"]
    ctx = ctx or {}
    unknown.update(ctx.get("unknown") or {})
    timing, timing_why = entry_timing(ctx.get("token_age_sec"),
                                      m.get("mfe_pct"), m.get("samples_24h"))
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
        "entry_mcap_usd": ctx.get("entry_mcap_usd"),
        "entry_liq_usd": ctx.get("entry_liq_usd"),
        "entry_market_basis": ctx.get("entry_market_basis"),
        "token_age_sec": ctx.get("token_age_sec"),
        "age_basis": ctx.get("age_basis"),
        "entry_timing": timing, "timing_basis": timing_why,
        "persistence": m.get("persistence"),
        "exit_efficiency": cap.get("exit_efficiency"),
    }
    sets = ", ".join(
        f"{c}=COALESCE(excluded.{c}, buy_forward_returns.{c})"
        for c in _COLS if c not in _KEY)
    return engine.execute(
        f"INSERT INTO buy_forward_returns({','.join(_COLS)}) "
        f"VALUES({','.join('?' for _ in _COLS)}) "
        f"ON CONFLICT (chain, tx_hash, wallet, token) DO UPDATE SET {sets}",
        tuple(vals[c] for c in _COLS), write=True)


def measure_buy(buy: dict, *, now: int | None = None,
                memo: dict | None = None) -> dict:
    """Measure and store one buy (a `trades` row). Returns what was stored.

    `memo` carries launch-time lookups across one pass, so a ladder of
    buys in one token asks for its launch once."""
    t = int(now or _now())
    chain = buy["chain"]
    buy_ts = int(buy["ts"])
    entry = float(buy["price_usd"])
    snaps = _snaps(chain, buy["token"], buy_ts, buy_ts + MATURE_AFTER)
    m = measure(entry, buy_ts, snaps)
    cap = _capture_for(chain, buy, entry, snaps)
    try:
        ctx = entry_context(chain, buy, memo=memo)
    except Exception as e:                                   # noqa: BLE001
        # The entry context is extra evidence. A failed read of it must not
        # cost the forward row -- or hold the cursor on this buy for ever.
        ctx = {"unknown": {"entry_context": f"could not be read "
                                            f"({type(e).__name__})"}}
    _store(buy, m, cap, t, ctx)
    return {"measure": m, "capture": cap, "entry": ctx}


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
            "exit_price_usd=?, exit_efficiency=?, capture_checked_at=?, "
            "unknown=? WHERE id=?",
            (cap["state"], cap.get("value"), cap.get("exit_price_usd"),
             cap.get("exit_efficiency"), now, engine.encode(unknown),
             r["id"]), write=True)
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


def is_dust(r: dict) -> bool:
    """A buy KNOWN to be under MEANINGFUL_BUY_USD. An unknown size is not
    dust: unknown is not zero."""
    usd = r.get("entry_usd")
    return usd is not None and float(usd) < MEANINGFUL_BUY_USD


def aggregate(rows: list) -> dict:
    """Per-wallet figures over its stored buys, deduped to episodes. Pure.

    Every figure carries its own `n`: a median of three is not a median of
    thirty, and a reader must be able to tell which it was handed. A figure
    with n=0 is None -- unknown, never zero.

    Only MEANINGFUL buys are samples (MEANINGFUL_BUY_USD): `buys` still
    counts every stored row, `dust_buys` says how many were left out, and
    `episodes` -- the number the signal ladder gates on -- counts decisions
    among the meaningful ones only.
    """
    real = [r for r in rows if not is_dust(r)]
    eps = episodes(real)
    caps = [r for r in eps if r.get("capture_state") == CAP_MEASURED]
    effs = [r for r in eps if r.get("capture_state") in (CAP_MEASURED,
                                                         CAP_NO_UPSIDE)]
    return {
        "version": AGG_VERSION,
        "buys": len(rows), "episodes": len(eps),
        "dust_buys": len(rows) - len(real),
        "meaningful_buy_usd": MEANINGFUL_BUY_USD,
        "persistence": _stat([r.get("persistence") for r in eps],
                             "median_share"),
        "exit_efficiency": _stat([r.get("exit_efficiency") for r in effs],
                                 "median_share"),
        "entry_timing": _timing_mix(eps),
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


def _timing_mix(rows: list) -> dict:
    """How many of these buys were EARLY / MID / LATE / UNKNOWN, with the
    share of the CLASSIFIED ones (an unknown is never a late)."""
    counts = {t: 0 for t in TIMINGS}
    for r in rows:
        t = r.get("entry_timing")
        counts[t if t in counts else "UNKNOWN"] += 1
    known = sum(counts[t] for t in TIMINGS if t != "UNKNOWN")
    return {**counts, "classified": known,
            "early_pct": (round(100.0 * counts["EARLY"] / known, 1)
                          if known else None),
            "late_pct": (round(100.0 * counts["LATE"] / known, 1)
                         if known else None)}


def trade_quality(rows: list) -> dict:
    """The wallet page's TRADE QUALITY figures over stored buy rows. Pure.

    The owner's profile line: entry quality, peak capture, exit efficiency,
    position size -- each a median WITH its n, so a figure from three buys
    cannot pass for one from thirty, and n=0 is None (unknown, never 0).
    Over meaningful buys, deduped to decisions like `aggregate`, except the
    typical size: a ladder's clips are each a size the wallet chose.
    """
    real = [r for r in rows if not is_dust(r)]
    eps = episodes(real)
    caps = [r for r in eps if r.get("capture_state") == CAP_MEASURED]
    effs = [r for r in eps if r.get("capture_state") in (CAP_MEASURED,
                                                         CAP_NO_UPSIDE)]
    exits = [r for r in eps if r.get("exit_price_usd")
             and r.get("entry_price_usd")]
    return {
        "buys": len(rows), "meaningful_buys": len(real),
        "dust_buys": len(rows) - len(real), "episodes": len(eps),
        "meaningful_buy_usd": MEANINGFUL_BUY_USD,
        "entry_mcap": _stat([r.get("entry_mcap_usd") for r in eps],
                            "median_usd"),
        "entry_liquidity": _stat([r.get("entry_liq_usd") for r in eps],
                                 "median_usd"),
        "token_age": _stat([r.get("token_age_sec") for r in eps],
                           "median_sec"),
        "entry_timing": _timing_mix(eps),
        "peak_capture": _stat([r.get("peak_capture") for r in caps],
                              "median_share"),
        "exit_efficiency": _stat([r.get("exit_efficiency") for r in effs],
                                 "median_share"),
        "exit_return": _stat([_exit_return(r) for r in exits],
                             "median_pct"),
        "typical_size": _stat([r.get("entry_usd") for r in real],
                              "median_usd"),
        "mfe": _stat([r.get("mfe_pct") for r in eps], "median_pct"),
        "mae": _stat([r.get("mae_pct") for r in eps], "median_pct"),
        "persistence": _stat([r.get("persistence") for r in eps],
                             "median_share"),
        "thresholds": {"early_age_sec": EARLY_AGE_SEC,
                       "early_move_x": EARLY_MOVE_X,
                       "late_mfe_pct": LATE_MFE_PCT,
                       "timing_min_samples": TIMING_MIN_SAMPLES,
                       "entry_context_tol_sec": ENTRY_CONTEXT_TOL},
    }


def _exit_return(r: dict):
    """The round trip's return from THIS buy's fill to the trip's exit, in %."""
    x, e = r.get("exit_price_usd"), r.get("entry_price_usd")
    if not x or not e or float(e) <= 0:
        return None
    return round((float(x) / float(e) - 1.0) * 100.0, 2)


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
        "with_series, stats, computed_at, version) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, wallet) DO UPDATE SET buys=excluded.buys, "
        "episodes=excluded.episodes, with_series=excluded.with_series, "
        "stats=excluded.stats, computed_at=excluded.computed_at, "
        "version=excluded.version",
        (chain, wallet, agg["buys"], agg["episodes"], agg["with_series"],
         engine.encode(agg), int(now or _now()), AGG_VERSION), write=True)
    return agg


def refresh_stale(limit: int = STALE_PER_PASS, *,
                  now: int | None = None) -> int:
    """Re-aggregate stored aggregates written before AGG_VERSION, a few per
    pass. Without it a wallet measured before the meaningful-buy floor kept
    counting its dust as signal episodes -- and lacked persistence and the
    exit efficiency -- until it happened to buy again."""
    rows = engine.query(
        "SELECT chain, wallet FROM wallet_forward_stats "
        "WHERE version IS NULL OR version < ? ORDER BY computed_at LIMIT ?",
        (AGG_VERSION, int(limit))) or []
    for r in rows:
        refresh_stats(r["chain"], r["wallet"], now=now)
    return len(rows)


# ---------------------------------------------------- per-buy readers --

_ROW_COLS = ("tx_hash, token, trade_id, buy_ts, entry_price_usd, entry_usd, "
             "ret_5m_pct, ret_15m_pct, ret_30m_pct, ret_1h_pct, ret_4h_pct, "
             "ret_6h_pct, ret_24h_pct, samples_24h, mfe_pct, mae_pct, time_to_peak_sec, "
             "peak_price_usd, follow_1m, follow_5m, follow_15m, "
             "time_to_move_sec, capture_state, peak_capture, exit_price_usd, "
             "unknown, coverage, computed_at, entry_mcap_usd, entry_liq_usd, "
             "entry_market_basis, token_age_sec, age_basis, entry_timing, "
             "timing_basis, persistence, exit_efficiency")


def _decorate(r: dict) -> dict:
    got = dict(r)
    got["unknown"] = (engine.decode(r.get("unknown"))
                      if isinstance(r.get("unknown"), str)
                      else r.get("unknown")) or {}
    got["meaningful"] = not is_dust(r)
    got["exit_return_pct"] = _exit_return(r)
    return got


@safe([])
def wallet_rows(chain: str, wallet: str, *, limit: int | None = None) -> list:
    """One wallet's stored buy rows, newest first: ONE indexed read, bounded
    by the retention keep (the same rows the aggregate reads)."""
    from data.retention import FORWARD_KEEP_PER_WALLET
    n = FORWARD_KEEP_PER_WALLET if limit is None else int(limit)
    return [_decorate(r) for r in engine.query(
        f"SELECT {_ROW_COLS} FROM buy_forward_returns WHERE chain=? "
        f"AND wallet=? ORDER BY buy_ts DESC, id DESC LIMIT ?",
        (chain, norm_address(chain, wallet), n)) or []]


@safe({"rows": [], "total": 0, "limit": 0, "offset": 0})
def buy_rows(chain: str, wallet: str, *, limit: int = 50,
             offset: int = 0) -> dict:
    """The per-buy entry-quality table, newest first, paged. Stored reads
    only (two indexed queries); never measures, never asks a provider."""
    addr = norm_address(chain, wallet)
    total = int(engine.scalar(
        "SELECT COUNT(*) FROM buy_forward_returns WHERE chain=? AND wallet=?",
        (chain, addr)) or 0)
    rows = [_decorate(r) for r in engine.query(
        f"SELECT {_ROW_COLS} FROM buy_forward_returns WHERE chain=? "
        f"AND wallet=? ORDER BY buy_ts DESC, id DESC LIMIT ? OFFSET ?",
        (chain, addr, int(limit), int(offset))) or []]
    return {"rows": rows, "total": total, "limit": int(limit),
            "offset": int(offset), "meaningful_buy_usd": MEANINGFUL_BUY_USD,
            "timings": list(TIMINGS)}


@safe({})
def rows_for_txs(chain: str, wallet: str, txs: list) -> dict:
    """{tx_hash: stored buy row} for these transactions -- one read, for
    joining a table of positions to the entry-quality row of exactly the
    buy that opened each one."""
    want = [t for t in dict.fromkeys(txs or []) if t][:200]
    if not want:
        return {}
    marks = ",".join("?" for _ in want)
    return {r["tx_hash"]: _decorate(r) for r in engine.query(
        f"SELECT {_ROW_COLS} FROM buy_forward_returns WHERE chain=? "
        f"AND wallet=? AND tx_hash IN ({marks})",
        (chain, norm_address(chain, wallet), *want)) or []}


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
           "rechecked_closed": 0, "wallets": 0, "restated": 0, "error": None}
    try:
        cid = int((cursors.cursor(JOB) or {}).get("cursor_id") or 0)
        rows = engine.query(
            "SELECT id, chain, tx_hash, wallet, token, ts, qty, usd, price_usd, "
            "mcap_usd, liq_usd, market_basis, market_ts "
            "FROM trades WHERE id > ? AND side='buy' AND usd IS NOT NULL "
            "AND price_usd IS NOT NULL AND price_usd > 0 ORDER BY id LIMIT ?",
            (cid, int(limit))) or []
        last = cid
        touched: set = set()
        memo: dict = {}
        for r in rows:
            ts = int(r.get("ts") or 0)
            if ts > t + FUTURE_SKEW:
                out["skipped_bad_ts"] += 1
                last = int(r["id"])
                continue
            if ts > t - MATURE_AFTER:
                out["immature"] = True
                break
            measure_buy(r, now=t, memo=memo)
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
        out["restated"] = refresh_stale(now=t)
    except Exception as e:                                   # noqa: BLE001
        # Never raised into the worker: the passes after this one (and the
        # alerts) do not depend on it. Reported, so "off" and "failing" do
        # not look the same.
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out

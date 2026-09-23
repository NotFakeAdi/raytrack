"""What happened after T0. The only module allowed to look forward.

Everything else in this package is bounded at the cutoff. This one is
deliberately not -- an outcome IS the future of an example -- and the thing
that keeps that from being a leak is that outcomes are written to their own
table, joined to an example only after its features are frozen, and never
read by a feature builder. `cutoff.py` refuses `alert_performance` for
exactly that reason; this module reads it openly, because here it is the
answer rather than a clue.

Four rules, each of which has a way of quietly producing a beautiful number:

**A horizon that has not elapsed has no result.** Not a flat one. NOT_MATURE.

**A reading from before T0 cannot answer for after it.** The obvious
implementation -- "the newest price at or before T0+h" -- returns the T0
reading itself when nothing was recorded in between, and the forward return
computes as exactly 0.0%. A confident zero meaning "we never looked again".
Every reading used here is STRICTLY after T0.

**A reading four hours early cannot answer for 24h.** The stored series is
opportunistic, so a tolerance is unavoidable; it is a quarter of the window
and it is named on the row.

**UNAVAILABLE stays in the dataset.** A token nothing would quote is a fact
about what happened, and dropping those rows conditions every rate on the
token still being quotable -- which is itself close to the outcome being
measured.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import measured_sql
from intel import positions as ipos
from . import contract as c
from . import sources as src
from .cutoff import Cutoff


def _now() -> int:
    return int(time.time())


def _pct(after, before):
    """100 * (after/before - 1), or None. Never a zero from a missing side."""
    try:
        if after is None or before in (None, 0):
            return None
        return 100.0 * (float(after) / float(before) - 1.0)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


class Outcome(dict):
    """One measurement, or one honest refusal to make it."""

    @classmethod
    def make(cls, metric: str, horizon: str, due_ts: int, maturity: str, *,
             value=None, reference=None, observed=None, samples: int = 0,
             source: str = "", reading_ts=None, why: str = "",
             data_state: str = c.UNKNOWN):
        meta = c.METRICS.get(metric) or {}
        return cls({
            "metric": metric, "family": meta.get("family", ""),
            "horizon": horizon, "due_ts": int(due_ts), "maturity": maturity,
            "value": value, "reference": reference, "observed": observed,
            "samples": int(samples), "source": source or "",
            "reading_ts": reading_ts, "why": why, "data_state": data_state,
            "measured_at": _now(),
        })


# ------------------------------------------------------------ the readings --

class Series:
    """The whole forward window for one example, read ONCE.

    The first version asked the store for readings per metric per horizon:
    price, market cap and liquidity each re-running the same query, times
    eight horizons, times every example. Twenty-four identical scans to
    answer one question, and it made the outcome pass take a hundred
    milliseconds per example -- which on a worker with a wall-clock budget is
    the pass doing nothing else.

    So the widest window is fetched once and sliced in Python. The rows are
    the same rows; what changes is that the store is asked for them once.
    """

    __slots__ = ("rows", "t0", "read", "end", "_trades_after", "_buyers",
                 "_events", "_cut", "_chain", "_token", "_wallet")

    def __init__(self, cut: Cutoff, chain: str, token: str, t0: int,
                 horizons, now: int, wallet: str | None = None):
        self.t0 = int(t0)
        self.read = False
        self.rows = []
        self.end = self.t0
        self._trades_after = None
        self._buyers = None
        self._events = None
        self._cut, self._chain = cut, chain
        self._token, self._wallet = token, wallet
        if not token or not horizons:
            return
        longest = max(horizons, key=lambda h: c.horizon_seconds(h) or 0)
        widest = c.horizon_seconds(longest) or 0
        if not widest:
            return
        end = self.t0 + widest + c.tolerance_for(longest)
        # Never past now: a window that has not closed has no readings to
        # find, and asking for them would make an immature horizon look
        # merely empty.
        if end > int(now):
            end = int(now)
        if end <= self.t0:
            return
        self.end = end
        self.read = True
        self.rows = src.readings_between(cut, chain, token, self.t0, end)

    # The forward TRADES, read once for the widest window and sliced the same
    # way the readings are. The position and corroboration families each ran
    # their own query per horizon, which is another sixteen scans per example
    # answering with rows the first one already had.

    def trades_after(self, due: int) -> list:
        if self._trades_after is None:
            self._trades_after = (
                src.trades_after(self._cut, self._chain, self._wallet,
                                 self._token, self.t0, self.end)
                if self._wallet and self._token else [])
        return [t for t in self._trades_after
                if self.t0 < int(t.get("ts") or 0) <= int(due)]

    def buyers_after(self, due: int, exclude: str | None) -> set:
        if self._buyers is None:
            if not self._token or not self.read:
                self._buyers = []
            else:
                forward = Cutoff(as_of=self.end, world=self._cut.world)
                got = forward.rows(
                    "trades", "wallet, side, ts",
                    where="chain=? AND token=? AND side='buy' AND ts>?",
                    params=(self._chain,
                            norm_address(self._chain, self._token), self.t0),
                    order="ts ASC", limit=500)
                self._buyers = [dict(r) for r in got.rows]
        return {r["wallet"] for r in self._buyers
                if r.get("wallet") and r["wallet"] != exclude
                and int(r.get("ts") or 0) <= int(due)}

    def events(self) -> list:
        """The full position replay, computed once. Every horizon slices it."""
        if self._events is None:
            if not (self._wallet and self._token):
                self._events = []
            else:
                before = src.trades_before(self._cut, self._chain,
                                           self._wallet, self._token)["trades"]
                after = self.trades_after(self.end)
                self._events = ipos.replay(
                    before + after, chain=self._chain,
                    wallet=norm_address(self._chain, self._wallet),
                    token=norm_address(self._chain, self._token))
        return self._events

    def window(self, horizon: str, now: int) -> tuple[list, str, str]:
        """(readings inside this horizon's window, maturity, why)."""
        secs = c.horizon_seconds(horizon)
        if secs is None:
            return [], c.NOT_COMPUTED, (
                f"{horizon!r} is not a horizon this layer defines")
        due = self.t0 + int(secs)
        if int(now) < due:
            return [], c.M_NOT_MATURE, (
                f"the {horizon} window closes at {due}; it is {now}")
        tol = c.tolerance_for(horizon)
        rows = [r for r in self.rows if self.t0 < int(r["ts"]) <= due + tol]
        if not rows:
            return [], c.M_UNAVAILABLE, (
                f"the {horizon} window closed and nothing was recorded for "
                f"this token after T0 -- no reading, rather than no movement")
        if any(abs(int(r["ts"]) - due) <= tol for r in rows):
            return rows, c.MATURE, ""
        return rows, c.M_PARTIAL, (
            f"readings exist after T0 but none within {tol}s of the "
            f"{horizon} mark, so the figure describes a different moment "
            f"than it claims to")


def _window(series, cut: Cutoff, chain: str, token: str, t0: int,
            horizon: str, now: int) -> tuple[list, str, str]:
    """The slice for one horizon, from the series the caller already read."""
    if series is None:
        series = Series(cut, chain, token, t0, (horizon,), now)
    return series.window(horizon, now)


def _nearest(rows: list, due: int):
    return min(rows, key=lambda r: abs(int(r["ts"]) - due)) if rows else None


# --------------------------------------------------------------- the price --

def _price_family(cut: Cutoff, ex: dict, horizon: str, now: int,
                  ref: dict, series=None) -> list:
    chain, token = ex["chain"], ex.get("token")
    t0 = int(ex["reference_ts"])
    secs = c.horizon_seconds(horizon) or 0
    due = t0 + secs
    out = []

    ref_price = ref.get("price_usd")
    if not token:
        return [Outcome.make(m, horizon, due, c.NOT_COMPUTED,
                             why="the example names no token",
                             data_state=c.UNKNOWN)
                for m in ("forward_return_pct", "max_favorable_pct",
                          "max_adverse_pct")]

    # An alert has already been measured against its own trigger price by the
    # performance ledger. That reading was taken at the time; preferring it
    # over a reconstruction is preferring a measurement to an inference.
    if ex.get("origin") == "alert" and ex.get("origin_id"):
        row = engine.one(
            f"SELECT pct_change, price_usd, measured_at, status "
            f"FROM alert_performance WHERE alert_id=? AND horizon=? "
            f"AND {measured_sql()}",
            (int(ex["origin_id"]), horizon))
        if row and row.get("pct_change") is not None:
            out.append(Outcome.make(
                "forward_return_pct", horizon, due, c.MATURE,
                value=float(row["pct_change"]), reference=ref_price,
                observed=row.get("price_usd"), samples=1,
                source="alert_performance", reading_ts=row.get("measured_at"),
                data_state=c.AVAILABLE))

    rows, maturity, why = _window(series, cut, chain, token, t0, horizon, now)
    priced = [r for r in rows if r.get("price_usd")]

    if not any(o["metric"] == "forward_return_pct" for o in out):
        at = _nearest(priced, due)
        out.append(Outcome.make(
            "forward_return_pct", horizon, due, maturity,
            value=_pct(at.get("price_usd") if at else None, ref_price),
            reference=ref_price, observed=(at or {}).get("price_usd"),
            samples=len(priced), source=(at or {}).get("source", ""),
            reading_ts=(at or {}).get("ts"), why=why,
            data_state=(c.AVAILABLE if at and ref_price else
                        c.UNAVAILABLE if maturity == c.M_UNAVAILABLE else
                        c.PARTIAL if priced else c.UNKNOWN)))

    # Excursions need at least two readings to mean anything. One reading is
    # the same number as the forward return wearing a different name.
    inside = [r for r in priced if int(r["ts"]) <= due]
    enough = len(inside) >= 2
    hi = max((float(r["price_usd"]) for r in inside), default=None)
    lo = min((float(r["price_usd"]) for r in inside), default=None)
    for metric, val in (("max_favorable_pct", hi), ("max_adverse_pct", lo)):
        out.append(Outcome.make(
            metric, horizon, due,
            maturity if enough else (
                c.M_NOT_MATURE if maturity == c.M_NOT_MATURE
                else c.M_PARTIAL if inside else maturity),
            value=_pct(val, ref_price) if enough else None,
            reference=ref_price, observed=val, samples=len(inside),
            source="stored readings",
            why=why or ("" if enough else
                        f"{len(inside)} reading(s) inside the window; an "
                        f"excursion over fewer than two is the forward "
                        f"return under another name"),
            data_state=c.AVAILABLE if enough else c.INSUFFICIENT))
    return out


def _mcap_family(cut: Cutoff, ex: dict, horizon: str, now: int,
                 ref: dict, series=None) -> list:
    chain, token = ex["chain"], ex.get("token")
    t0 = int(ex["reference_ts"])
    due = t0 + (c.horizon_seconds(horizon) or 0)
    if not token:
        return []
    rows, maturity, why = _window(series, cut, chain, token, t0, horizon, now)
    have = [r for r in rows if r.get("mcap_usd")]
    at = _nearest(have, due)
    return [Outcome.make(
        "forward_mcap_pct", horizon, due,
        maturity if have else (c.M_UNAVAILABLE
                               if maturity != c.M_NOT_MATURE else maturity),
        value=_pct(at.get("mcap_usd") if at else None, ref.get("mcap_usd")),
        reference=ref.get("mcap_usd"), observed=(at or {}).get("mcap_usd"),
        samples=len(have), source="token_performance_snapshots",
        reading_ts=(at or {}).get("ts"),
        why=why or ("" if have else "no reading after T0 carried a market cap"),
        data_state=(c.AVAILABLE if at and ref.get("mcap_usd") else
                    c.UNAVAILABLE if maturity != c.M_NOT_MATURE else
                    c.UNKNOWN))]


def _liquidity_family(cut: Cutoff, ex: dict, horizon: str, now: int,
                      ref: dict, series=None) -> list:
    chain, token = ex["chain"], ex.get("token")
    t0 = int(ex["reference_ts"])
    due = t0 + (c.horizon_seconds(horizon) or 0)
    if not token:
        return []
    rows, maturity, why = _window(series, cut, chain, token, t0, horizon, now)
    have = [r for r in rows if r.get("liquidity_usd") is not None]
    at = _nearest(have, due)
    ref_liq = ref.get("liquidity_usd")
    change = _pct(at.get("liquidity_usd") if at else None, ref_liq)
    out = [Outcome.make(
        "forward_liquidity_pct", horizon, due,
        maturity if have else (c.M_UNAVAILABLE
                               if maturity != c.M_NOT_MATURE else maturity),
        value=change, reference=ref_liq,
        observed=(at or {}).get("liquidity_usd"), samples=len(have),
        source="token_performance_snapshots", reading_ts=(at or {}).get("ts"),
        why=why or ("" if have else "no reading after T0 carried a liquidity "
                                    "figure"),
        data_state=c.AVAILABLE if change is not None else c.UNKNOWN)]
    # Survival is a threshold on the same number, kept separate because a
    # rug and a drift both show as a negative percentage and only one of them
    # is the thing anybody wants to predict.
    survived = None
    if at is not None and ref_liq:
        survived = 1.0 if float(at["liquidity_usd"]) >= 0.5 * float(ref_liq) \
            else 0.0
    out.append(Outcome.make(
        "liquidity_survived", horizon, due,
        maturity if survived is not None else (
            c.M_UNAVAILABLE if maturity != c.M_NOT_MATURE else maturity),
        value=survived, reference=ref_liq,
        observed=(at or {}).get("liquidity_usd"), samples=len(have),
        source="token_performance_snapshots",
        why=("" if survived is not None else
             "liquidity at T0 or at the horizon was not recorded, so "
             "survival cannot be decided either way"),
        data_state=c.AVAILABLE if survived is not None else c.UNKNOWN))
    return out


# ------------------------------------------------------------- the wallet --

def _position_family(cut: Cutoff, ex: dict, horizon: str, now: int,
                     ref: dict, series=None) -> list:
    chain = ex["chain"]
    wallet, token = ex.get("wallet"), ex.get("token")
    t0 = int(ex["reference_ts"])
    secs = c.horizon_seconds(horizon) or 0
    due = t0 + secs
    if not (wallet and token):
        return []
    if now < due:
        return [Outcome.make(m, horizon, due, c.M_NOT_MATURE,
                             why=f"the {horizon} window has not closed")
                for m in ("position_continued", "position_exited",
                          "wallet_realised_usd")]

    after = (series.trades_after(due) if series is not None
             else src.trades_after(cut, chain, wallet, token, t0, due))
    buys = [t for t in after if (t.get("side") or "") == "buy"]
    sells = [t for t in after if (t.get("side") or "") == "sell"]

    # Silence here is genuinely ambiguous and the honest answer differs by
    # chain: on Solana the token account's own history is read, so no trade
    # means no trade; on EVM the sweep sees only buys crossing watched pools,
    # so silence is silence. `data/followup.py` already draws that line and
    # this follows it rather than inventing a second one.
    evm = chain != "solana"
    state = c.PARTIAL if evm else c.AVAILABLE
    basis = ("EVM coverage sees buys crossing watched pools only, so an "
             "absent sell is not evidence of holding" if evm else
             "Solana coverage reads the token account's own history, so "
             "silence is evidence")

    out = [
        Outcome.make("position_continued", horizon, due, c.MATURE,
                     value=1.0 if buys else 0.0, samples=len(after),
                     source="trades", why=basis, data_state=state),
        Outcome.make("position_exited", horizon, due, c.MATURE,
                     value=1.0 if sells else 0.0, samples=len(after),
                     source="trades", why=basis,
                     # An absent sell on EVM is not a held position, so the
                     # 0 here is weaker than the 1. Saying so is the whole
                     # difference between this and a clean binary label.
                     data_state=state if sells else
                     (c.PARTIAL if evm else c.AVAILABLE)),
    ]

    # Realised money, replayed over the FULL history so the cost basis is the
    # real one, then read only for the sells inside the window. Replaying
    # only the window would charge every sale against a basis built from
    # nothing.
    if series is not None:
        events = series.events()
    else:
        before = src.trades_before(cut, chain, wallet, token)["trades"]
        events = ipos.replay(before + after, chain=chain,
                             wallet=norm_address(chain, wallet),
                             token=norm_address(chain, token))
    booked = [e for e in events
              if e["side"] == "sell" and t0 < int(e.get("ts") or 0) <= due
              and e.get("realised_here") is not None]
    out.append(Outcome.make(
        "wallet_realised_usd", horizon, due,
        c.MATURE if booked else (c.M_UNAVAILABLE if sells else c.MATURE),
        value=(sum(e["realised_here"] for e in booked) if booked
               else (0.0 if not sells else None)),
        samples=len(booked), source="trades replayed by intel/positions.py",
        why=("" if booked else
             "the wallet sold inside the window and none of those sells "
             "could be priced, so the amount realised is unknown -- not zero"
             if sells else
             "the wallet did not sell inside the window, so nothing was "
             "realised. This zero is a measurement"),
        data_state=c.AVAILABLE if booked or not sells else c.UNKNOWN))
    return out


def _signal_family(cut: Cutoff, ex: dict, horizon: str, now: int,
                   ref: dict, series=None) -> list:
    """Was anybody else seen buying this token after T0?

    Corroboration, not correctness. It says other wallets this bot watches
    did the same thing shortly afterwards, which is a fact about the bot's
    own coverage as much as about the market -- so the denominator is named
    and the metric is never called accuracy.
    """
    chain, token = ex["chain"], ex.get("token")
    t0 = int(ex["reference_ts"])
    due = t0 + (c.horizon_seconds(horizon) or 0)
    if not token:
        return []
    if now < due:
        return [Outcome.make("signal_corroborated", horizon, due,
                             c.M_NOT_MATURE,
                             why=f"the {horizon} window has not closed")]
    mine = norm_address(chain, ex.get("wallet") or "")
    if series is not None:
        others = series.buyers_after(due, mine)
    else:
        forward = Cutoff(as_of=due, world=cut.world)
        got = forward.rows(
            "trades", "wallet, side, ts",
            where="chain=? AND token=? AND side='buy' AND ts>?",
            params=(chain, norm_address(chain, token), t0),
            order="ts ASC", limit=500)
        others = {r["wallet"] for r in got.rows
                  if r.get("wallet") and r["wallet"] != mine}
    return [Outcome.make(
        "signal_corroborated", horizon, due, c.MATURE,
        value=1.0 if others else 0.0, samples=len(others), source="trades",
        why="counts OTHER wallets whose buy this bot recorded in the window. "
            "A zero means this bot saw nobody else, which is not the same as "
            "nobody else buying",
        data_state=c.PARTIAL)]


FAMILIES = {
    c.O_PRICE: _price_family,
    c.O_MCAP: _mcap_family,
    c.O_LIQUIDITY: _liquidity_family,
    c.O_POSITION: _position_family,
    c.O_SIGNAL: _signal_family,
}


# ------------------------------------------------------------ the entry point --

def reference_for(ex: dict, features: dict | None = None) -> dict:
    """The denominator every forward figure is measured against.

    Taken from the example's own frozen token features where they exist,
    because those were read at T0. Re-reading the market here would measure
    against whatever the newest snapshot happens to say, and two runs over
    the same example would disagree.
    """
    tok = ((features or {}).get(c.F_TOKEN) or {})
    payload = tok.get("payload") if isinstance(tok, dict) else {}
    payload = payload or {}
    return {
        "price_usd": payload.get("price_usd"),
        "mcap_usd": payload.get("mcap_usd"),
        "liquidity_usd": payload.get("liquidity_usd"),
        "basis": payload.get("market_basis") or "no token features stored",
    }


def evaluate(ex: dict, *, features: dict | None = None,
             horizons=None, now: int | None = None) -> list:
    """Every outcome for one example, at every horizon. Pure: writes nothing.

    Returns a row per (metric, horizon), INCLUDING the ones that could not be
    measured. A caller that wanted only the answers could filter; a caller
    that is building a dataset must not, because the rows it would drop are
    the ones that say what the coverage looks like.
    """
    now = now or _now()
    cut = Cutoff(as_of=int(ex["reference_ts"]),
                 world=ex.get("as_of_world") or c.DEFAULT_WORLD)
    ref = reference_for(ex, features)
    wanted = tuple(horizons) if horizons else tuple(h for h, _ in c.HORIZONS)
    # ONE read of the market series, for every horizon and every family. See
    # `Series` -- the per-horizon version of this made the outcome pass cost
    # a hundred milliseconds an example and it was all the same rows.
    series = Series(cut, ex["chain"], ex.get("token"),
                    int(ex["reference_ts"]), wanted, now,
                    wallet=ex.get("wallet"))
    out = []
    for horizon in wanted:
        for build in FAMILIES.values():
            try:
                out.extend(build(cut, ex, horizon, now, ref, series) or [])
            except Exception as e:                           # noqa: BLE001
                # A family that raises must not take the others with it, and
                # must not look like a family that measured nothing.
                out.append(Outcome.make(
                    "forward_return_pct", horizon,
                    int(ex["reference_ts"]) + (c.horizon_seconds(horizon) or 0),
                    c.NOT_COMPUTED,
                    why=f"{type(e).__name__} while measuring: {str(e)[:80]}",
                    data_state=c.UNAVAILABLE))
    return out


def maturity_of(ex: dict, rows: list) -> tuple[str, int | None]:
    """(overall maturity, when the longest horizon closed).

    An example is MATURE when its longest DEFINED horizon has closed, not
    when every metric produced a number: a token nothing would quote has a
    mature example with unavailable outcomes, and conflating the two would
    park it as "still waiting" for ever.
    """
    if not rows:
        return c.NOT_COMPUTED, None
    longest = max((int(r["due_ts"]) for r in rows), default=None)
    states = {r["maturity"] for r in rows}
    if states == {c.M_NOT_MATURE}:
        return c.M_NOT_MATURE, longest
    if c.MATURE in states:
        return (c.MATURE if c.M_NOT_MATURE not in states else c.M_PARTIAL,
                longest)
    if c.M_PARTIAL in states:
        return c.M_PARTIAL, longest
    if c.M_UNAVAILABLE in states:
        return c.M_UNAVAILABLE, longest
    return c.NOT_COMPUTED, longest

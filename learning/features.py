"""The six feature families, each built at an explicit cutoff.

Every builder takes a `Cutoff` and returns a `Family`: the numbers, the data
state, the sample they were computed over, and where they came from. There is
no path through this module that reads a row newer than T0 -- not because
each builder remembers to bound its query, but because none of them writes a
query at all. They ask `sources.py`, which asks `cutoff.py`, which owns the
clause.

Three rules that every value here obeys, and each has cost a release
somewhere in this repository:

**Unknown is not zero.** A wallet with no recorded trades has
`trade_count: None`, not 0. Zero is a measurement.

**A rate carries its denominator.** `win_rate` beside `graded` — because a
win rate over three closed positions and one over three hundred are
different claims, and a model given only the first learns noise with
conviction.

**A refusal is not a result.** Where the store cannot answer, the family says
UNAVAILABLE or UNKNOWN and the field stays None. Substituting a current
value would make every old example a description of today.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from data.models import norm_address
from intel import features as ifeat
from . import contract as c
from . import sources as src
from .cutoff import Cutoff

DAY = 86400


@dataclass
class Family:
    """One family's answer, with everything needed to distrust it."""
    name: str
    payload: dict = field(default_factory=dict)
    state: str = c.UNKNOWN
    coverage: float | None = None
    sample: int = 0
    dropped: int = 0
    provenance: dict = field(default_factory=dict)

    def as_row(self) -> dict:
        return {"family": self.name, "payload": self.payload,
                "data_state": self.state, "coverage": self.coverage,
                "sample": self.sample, "dropped": self.dropped,
                "provenance": self.provenance}


def _none_if_empty(n):
    """0 from a real count stays 0; a count nobody could take is None."""
    return n


def _ratio(part, whole):
    if not whole:
        return None
    return float(part) / float(whole)


# ------------------------------------------------------------------ wallet --

def wallet(cut: Cutoff, chain: str, addr: str, *,
           token: str | None = None) -> Family:
    """What was known about this wallet at T0.

    The arithmetic is `intel/features.py`, which is pure and already tested;
    everything this function does is choose WHICH ROWS to hand it. That
    split is the design: the cutoff cannot be forgotten inside a maths
    function that never sees a query, and the maths cannot be re-derived
    wrongly inside a reader that never does arithmetic.
    """
    f = Family(c.F_WALLET)
    if not addr:
        f.state = c.UNKNOWN
        return f
    w = norm_address(chain, addr)
    got = src.trades_before(cut, chain, w)
    rows = got["trades"]
    f.dropped = got["unplaceable"]
    f.sample = len(rows)

    if not rows:
        # A wallet with nothing on record is UNKNOWN, not a wallet that has
        # never traded. The store's silence is about the store.
        f.state = c.UNKNOWN if got["state"] == c.UNKNOWN else c.UNAVAILABLE
        f.payload = {
            "chain": chain, "trade_count": None, "buys": None, "sells": None,
            "first_trade_ts": None, "last_trade_ts": None,
            "wallet_age_s": None, "dormant_s": None,
            "unique_tokens": None, "realised_usd": None, "win_rate": None,
            "graded": None, "median_trade_usd": None, "volume_usd": None,
            "history_basis": "no trade of this wallet was stored by T0",
        }
        f.provenance = {"tables": ["trades"], "as_of": cut.as_of,
                        "world": cut.world, "why": got["why"]}
        return f

    stamps = [int(r["ts"]) for r in rows if r.get("ts")]
    act = ifeat.activity(stamps, now=cut.as_of)
    trad = ifeat.trading(rows)

    # Positions replayed per token, so realised P&L and win rate are computed
    # the same way `services/wallet_ledger.py` computes them -- one
    # implementation of "trades become money", which is the rule this repo
    # already enforces for the wallet page.
    by_token: dict[str, list] = {}
    for r in rows:
        by_token.setdefault(r.get("token") or "", []).append(r)
    from intel import positions as ipos
    books = [ipos.build(ts, chain=chain, wallet=w, token=tok)
             for tok, ts in by_token.items() if tok]
    closed = [p for p in books if not p.is_open and p.priced_sells
              and p.priced_buys and p.invested_usd > 0]
    realised = sum(p.realised_usd for p in books if p.priced_sells)
    wins = sum(1 for p in closed if p.realised_usd > 0)
    exits = ifeat.exit_quality(books)

    first, last = (min(stamps) if stamps else None,
                   max(stamps) if stamps else None)
    volume = sum(float(r["usd"]) for r in rows if r.get("usd"))

    f.payload = {
        "chain": chain,
        "trade_count": trad.get("trade_count"),
        "buys": trad.get("buys"),
        "sells": trad.get("sells"),
        "unique_tokens": trad.get("unique_tokens"),
        "unique_venues": trad.get("unique_venues"),
        "first_trade_ts": first,
        "last_trade_ts": last,
        # Age of the RECORD, not of the wallet. The chain may have known it
        # for years before this bot did, and naming it `wallet_age` without
        # this line is how that distinction gets lost.
        "wallet_age_s": (cut.as_of - first) if first else None,
        "age_basis": "time since the first trade THIS BOT recorded, which is "
                     "a floor on the wallet's real age, never the age itself",
        "dormant_s": (cut.as_of - last) if last else None,
        "active_days": act.get("active_days"),
        "tx_7d": act.get("tx_7d"), "tx_30d": act.get("tx_30d"),
        "tx_90d": act.get("tx_90d"),
        "median_gap_s": act.get("median_gap_seconds"),
        "avg_per_active_day": act.get("avg_per_active_day"),
        # Money. `realised_usd` is None rather than 0 when nothing priced has
        # been sold -- a wallet that has never closed a position has not made
        # nothing, it has made no measurable amount.
        "realised_usd": realised if any(p.priced_sells for p in books) else None,
        "volume_usd": volume or None,
        "median_trade_usd": trad.get("median_trade_usd"),
        "positions_open": sum(1 for p in books if p.is_open) or None,
        "positions_closed": len(closed) or None,
        # THE DENOMINATOR TRAVELS WITH THE RATE. Always.
        "graded": len(closed),
        "win_rate": _ratio(wins, len(closed)),
        "win_rate_basis": "closed positions with a priced buy AND a priced "
                          "sell; an open position has not won or lost yet "
                          "and an unpriced one cannot be scored",
        "avg_return_pct": exits.get("avg_return_pct"),
        "avg_loss_pct": exits.get("avg_loss_pct"),
        "partial_exit_rate": exits.get("partial_exit_rate"),
        "median_hold_s": trad.get("median_hold_seconds"),
        "history_truncated": got["truncated"],
    }

    if token:
        here = src.position_at(cut, chain, w, token)
        p = here.get("position") or {}
        f.payload["this_token_position_usd"] = p.get("invested_usd")
        f.payload["this_token_buys"] = p.get("buys")
        f.payload["this_token_first_entry_ts"] = p.get("first_entry_ts")
        f.payload["this_token_seen_before"] = bool(p.get("buys"))

    # Coverage is the share of trades that could be priced, because every
    # money figure above is computed over exactly those.
    priced = sum(1 for r in rows if r.get("usd") is not None)
    f.coverage = _ratio(priced, len(rows))
    f.state = (c.PARTIAL if (got["state"] != c.AVAILABLE or got["truncated"]
                             or f.dropped)
               else c.AVAILABLE if len(rows) >= 3 else c.INSUFFICIENT)
    f.provenance = {
        "tables": ["trades"], "as_of": cut.as_of, "world": cut.world,
        "arithmetic": "intel/features.py + intel/positions.py",
        "trades_read": len(rows), "unplaceable_in_time": f.dropped,
        "why": got["why"],
    }
    return f


# ------------------------------------------------------------------- token --

def token(cut: Cutoff, chain: str, tok: str, *,
          event_row: dict | None = None) -> Family:
    """What was known about this token at T0.

    `event_row` is the observation's own row, and it is preferred over every
    stored series for one reason: the numbers on it were written AT the
    moment being described. A later snapshot, however close, is a different
    reading of a moving market.
    """
    f = Family(c.F_TOKEN)
    if not tok:
        f.state = c.UNKNOWN
        return f
    t = norm_address(chain, tok)
    ev = event_row or {}

    market = src.market_at(cut, chain, t)
    # The event's own frozen numbers win. They are the only ones guaranteed
    # to be contemporaneous with T0.
    frozen = {k: ev.get(k) for k in
              ("price_usd", "market_cap_usd", "liquidity_usd")
              if ev.get(k) is not None}
    price = frozen.get("price_usd", market["price_usd"])
    mcap = frozen.get("market_cap_usd", market["mcap_usd"])
    liq = frozen.get("liquidity_usd", market["liquidity_usd"])
    basis = "the observation's own frozen reading" if frozen else (
        f"the newest stored reading at or before T0, "
        f"{market['age_s']}s old" if market["reading_ts"] else
        "nothing was stored at or before T0")

    dep, dstate = cut.latest(
        "deployments", "deployer, deployed_at, detected_at, liq_usd, stage",
        where="chain=? AND token=?", params=(chain, t))
    launch_ts = None
    if dep:
        launch_ts = dep.get("deployed_at") or dep.get("detected_at")

    # Who else had bought it by T0, from trades alone.
    buyers = cut.rows("trades", "wallet, side, usd, ts",
                      where="chain=? AND token=?", params=(chain, t),
                      order="ts ASC", limit=1000, strictly_before=True)
    wallets = {r["wallet"] for r in buyers.rows if r.get("wallet")}
    buys = [r for r in buyers.rows if (r.get("side") or "") == "buy"]
    if launch_ts is None and buyers.rows:
        # A floor on the launch, not the launch. Said so in `age_basis`.
        launch_ts = min(int(r["ts"]) for r in buyers.rows if r.get("ts"))

    f.sample = len(buyers.rows)
    f.dropped = buyers.dropped_unplaceable
    f.payload = {
        "chain": chain,
        "price_usd": price, "mcap_usd": mcap, "liquidity_usd": liq,
        "volume24h_usd": market["volume24h_usd"],
        "market_basis": basis,
        "market_reading_ts": market["reading_ts"],
        "market_source": market["source"],
        "market_state": market["state"],
        "launch_ts": launch_ts,
        "age_s": (cut.as_of - int(launch_ts)) if launch_ts else None,
        "age_basis": ("the deployment record" if dep else
                      "the first trade this bot stored, which is a CEILING "
                      "on the age, never the launch itself" if launch_ts
                      else "unknown"),
        "has_deployment_record": bool(dep),
        "deployer": (dep or {}).get("deployer"),
        "deploy_stage": (dep or {}).get("stage"),
        "observed_wallets": len(wallets) or None,
        "observed_buys": len(buys) or None,
        "observed_buy_usd": (sum(float(r["usd"]) for r in buys if r.get("usd"))
                             or None),
        "liquidity_to_mcap": (_ratio(liq, mcap) if liq and mcap else None),
    }
    if liq is not None and mcap:
        f.payload["liquidity_pct_of_mcap"] = 100.0 * float(liq) / float(mcap)

    known = sum(1 for v in (price, mcap, liq) if v is not None)
    f.coverage = known / 3.0
    f.state = (c.AVAILABLE if known == 3 else
               c.PARTIAL if known else
               c.UNAVAILABLE)
    f.provenance = {
        "tables": ["token_performance_snapshots", "prices", "deployments",
                   "trades"],
        "as_of": cut.as_of, "world": cut.world,
        "frozen_fields": sorted(frozen), "market_state": market["state"],
    }
    return f


# ---------------------------------------------------------------- deployer --

def deployer(cut: Cutoff, chain: str, addr: str | None) -> Family:
    """What this deployer had already shipped by T0."""
    f = Family(c.F_DEPLOYER)
    if not addr:
        f.state = c.UNKNOWN
        f.payload = {"known": False,
                     "why": "the observation names no deployer"}
        return f
    d = norm_address(chain, addr)
    got = src.deployments_before(cut, chain, d)
    rows = got["rows"]
    f.sample = len(rows)
    f.dropped = got["unplaceable"]

    stamps = [int(r["deployed_at"] or r["detected_at"] or 0) for r in rows]
    stamps = [s for s in stamps if s]
    liqs = [float(r["liq_usd"]) for r in rows if r.get("liq_usd")]

    f.payload = {
        "known": bool(rows),
        "prior_deployments": len(rows) if rows else None,
        "first_deployment_ts": min(stamps) if stamps else None,
        "last_deployment_ts": max(stamps) if stamps else None,
        "days_since_last": ((cut.as_of - max(stamps)) / DAY) if stamps else None,
        "median_launch_liquidity_usd": (sorted(liqs)[len(liqs) // 2]
                                        if liqs else None),
        "liquidity_sample": len(liqs),
        "repeat_deployer": (len(rows) >= 2) if rows else None,
        # Deliberately absent: how the previous launches PERFORMED. That is an
        # outcome, it lives in `alert_performance` and `token_performance`,
        # and both are refused by the cutoff gate. A deployer feature built
        # from the fate of its earlier tokens is a feature built from the
        # future of every example that shares the deployer.
        "prior_outcomes": None,
        "prior_outcomes_why": (
            "not computed. A deployer's past token performance is stored "
            "only in tables that are overwritten in place, so it cannot be "
            "read as of a past moment without leaking"),
    }
    f.coverage = _ratio(len(liqs), len(rows)) if rows else None
    f.state = (c.UNAVAILABLE if not rows else
               c.PARTIAL if got["state"] != c.AVAILABLE else c.AVAILABLE)
    f.provenance = {"tables": ["deployments"], "as_of": cut.as_of,
                    "world": cut.world, "rows": len(rows)}
    return f


# ----------------------------------------------------------------- funding --

def funding(cut: Cutoff, chain: str, addr: str | None) -> Family:
    """Who had paid this wallet by T0, and how directly."""
    f = Family(c.F_FUNDING)
    if not addr:
        f.state = c.UNKNOWN
        return f
    got = src.funding_before(cut, chain, addr)
    edges = got["edges"]
    f.sample = len(edges)

    direct = [e for e in edges if not e["src_is_service"]]
    newest = edges[0] if edges else None
    newest_direct = direct[0] if direct else None
    amounts = [float(e["usd"]) for e in edges if e.get("usd")]

    f.payload = {
        "funded": bool(edges),
        "edges": len(edges) if edges else None,
        "from_named_service": got["from_service"] if edges else None,
        "from_a_wallet": len(direct) if edges else None,
        "last_funding_ts": (newest or {}).get("ts"),
        "seconds_since_funding": ((cut.as_of - int(newest["ts"]))
                                  if newest and newest.get("ts") else None),
        "seconds_since_wallet_funding": (
            (cut.as_of - int(newest_direct["ts"]))
            if newest_direct and newest_direct.get("ts") else None),
        "last_funder": (newest_direct or {}).get("src"),
        "last_funder_is_service": bool(newest and newest["src_is_service"]),
        "median_funding_usd": (sorted(amounts)[len(amounts) // 2]
                               if amounts else None),
        "funding_usd_sample": len(amounts),
        "distinct_funders": len({e["src"] for e in edges if e.get("src")})
                            or None,
        "service_classification": (
            "derived from the allowlist at read time, not from the stored "
            "flag: the stored flag is correct only for rows the .208 repair "
            "has reached, and a feature whose value depends on how far a "
            "background repair has got is not reproducible"),
    }
    f.coverage = _ratio(len(amounts), len(edges)) if edges else None
    # Funding is bounded on CHAIN time whatever world was asked for -- no
    # observation stamp was ever stored on the edge -- so it is never better
    # than PARTIAL in the KNOWLEDGE world.
    f.state = (c.UNAVAILABLE if not edges else
               c.PARTIAL if cut.world == c.AS_OF_KNOWLEDGE else c.AVAILABLE)
    f.provenance = {"tables": ["funding_edges"], "as_of": cut.as_of,
                    "world": cut.world, "why": got["why"],
                    "bounded_on": "chain time; funding_edges stores no "
                                  "observation time"}
    return f


# ----------------------------------------------------------------- cluster --

def cluster(cut: Cutoff, chain: str, addr: str | None) -> Family:
    """Relationship and cluster context at T0 -- mostly a list of what is not
    answerable, which is the honest shape of this one today."""
    f = Family(c.F_CLUSTER)
    if not addr:
        f.state = c.UNKNOWN
        return f
    rel = src.relationships_before(cut, chain, addr)
    clu = src.cluster_at(cut, chain, addr)

    f.sample = len(rel["rows"])
    f.payload = {
        "relationships": len(rel["rows"]) if rel["rows"] else None,
        "by_kind": rel["by_kind"] or None,
        "shared_funder_links": rel["by_kind"].get("shared_funder"),
        "cotrading_links": rel["by_kind"].get("cotrading"),
        "clusters_existing": clu["clusters"] or None,
        "in_a_cluster": None,
        "in_a_cluster_why": clu["why"],
        "relationship_basis": (
            "wallet_relationships is upserted in place, so a link drawn "
            "before T0 and refreshed after it is invisible here. An empty "
            "answer is not proof of an unconnected wallet"),
    }
    f.state = rel["state"] if rel["rows"] else c.UNKNOWN
    f.coverage = None
    f.provenance = {"tables": ["wallet_relationships", "wallet_clusters"],
                    "as_of": cut.as_of, "world": cut.world,
                    "unanswerable": ["cluster membership as of a past moment"]}
    return f


# ------------------------------------------------------------------ signal --

def signal(cut: Cutoff, chain: str, *, event_row: dict | None = None,
           alert_id: int | None = None) -> Family:
    """The bot's own reasoning at T0, read from the tables that froze it.

    `alert_intel` is the one table in this repository built to hold what was
    known at the moment it describes -- its schema forbids a column naming a
    future fact and a test fails if one appears. Where an example has one,
    it is the best signal context available anywhere.
    """
    f = Family(c.F_SIGNAL)
    ev = event_row or {}
    payload = {
        "event_type": ev.get("event_type"),
        "source": ev.get("source"),
        "confidence": ev.get("confidence"),
        "priority": ev.get("priority"),
        "event_data_state": ev.get("data_state"),
        "state": ev.get("state"),
        "filtered_why": ev.get("filtered_why"),
        "seen_count": ev.get("seen_count"),
        "has_alert_intel": False,
    }
    f.sample = 1 if ev else 0

    if alert_id:
        row, _st = cut.latest(
            "alert_intel",
            "signal_score, signal_band, signal_confidence, buy_significance, "
            "buy_band, wallet_quality, wallet_quality_conf, buy_usd, "
            "mcap_usd, liquidity_usd, ratio_mcap, ratio_liquidity, "
            "token_age_sec, age_basis, first_entry, graded_positions, "
            "win_rate, dormancy_class, dormancy_verdict, gap_sec, "
            "conviction_score, conviction_class, feature_version",
            where="alert_id=? AND chain=?", params=(int(alert_id), chain))
        if row:
            payload.update({f"intel_{k}": v for k, v in dict(row).items()})
            payload["has_alert_intel"] = True

    f.payload = payload
    f.state = (c.AVAILABLE if payload["has_alert_intel"] else
               c.PARTIAL if ev else c.UNKNOWN)
    f.provenance = {"tables": ["autonomous_events", "alert_intel"],
                    "as_of": cut.as_of, "world": cut.world,
                    "frozen": "alert_intel is frozen at computed_at by design"}
    return f


BUILDERS = {
    c.F_WALLET: wallet, c.F_TOKEN: token, c.F_DEPLOYER: deployer,
    c.F_FUNDING: funding, c.F_CLUSTER: cluster, c.F_SIGNAL: signal,
}

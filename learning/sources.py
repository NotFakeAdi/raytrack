"""Bounded reads of what this bot already stored. No provider is ever called.

Every function here takes a `Cutoff` and answers a question about the world
at or before it. Nothing fetches, nothing enriches and nothing refreshes: the
dataset builder has to be runnable over fifty thousand examples without
touching a rate limit, and a single provider call per example is fifty
thousand calls.

The division of labour matters. `cutoff.py` owns WHICH ROWS may be seen;
this module owns TURNING THEM INTO NUMBERS; and the arithmetic itself is
`intel/positions.py` and `intel/features.py`, which are pure functions that
already ship with tests. Three layers rather than one because the leakage
rule, the shaping and the maths fail differently, and a bug in one should
not need the other two read to find.
"""
from __future__ import annotations

from data.models import norm_address
from intel import positions as pos
from . import contract as c
from .cutoff import Cutoff

# How far back a wallet's history is read. A wallet with forty thousand
# trades would otherwise make one example cost more than the rest of the
# dataset; the cap is reported on the feature row so a truncated history is
# never mistaken for a short one.
MAX_TRADES = 3000
MAX_EDGES = 400
MAX_READINGS = 400

TRADE_COLS = ("id, tx_hash, token, wallet, side, qty, usd, price_usd, ts, "
              "observed_ts, venue, source, mcap_usd, liq_usd")


# ------------------------------------------------------------- the market --

def market_at(cut: Cutoff, chain: str, token: str) -> dict:
    """Price, market cap and liquidity as of T0, from stored readings only.

    Two stores answer this and they are asked in order: the performance
    snapshot carries all three numbers together, and `prices` carries only a
    price but is written far more often. Mixing a price from one moment with
    a market cap from another would produce a supply that never existed, so
    the snapshot is taken whole or not at all, and a price-only answer says
    so through its own `state`.

    NOTHING here falls back to a current reading. A current price standing in
    for a historical one is the single most damaging thing this layer could
    do: every old example would be measured against today, and the model
    would learn the shape of the last week of the market.
    """
    tok = norm_address(chain, token or "")
    out = {"price_usd": None, "mcap_usd": None, "liquidity_usd": None,
           "volume24h_usd": None, "reading_ts": None, "source": None,
           "state": c.UNKNOWN, "age_s": None}
    if not tok:
        return out

    snap, _st = cut.latest(
        "token_performance_snapshots",
        "ts, price_usd, mcap_usd, liquidity_usd, volume24h, source",
        where="chain=? AND token=?", params=(chain, tok))
    if snap:
        out.update({
            "price_usd": snap.get("price_usd"),
            "mcap_usd": snap.get("mcap_usd"),
            "liquidity_usd": snap.get("liquidity_usd"),
            "volume24h_usd": snap.get("volume24h"),
            "reading_ts": snap.get("ts"),
            "source": snap.get("source") or "token_performance_snapshots",
            "state": c.AVAILABLE if snap.get("price_usd") else c.PARTIAL,
            "age_s": max(0, int(cut.as_of) - int(snap.get("ts") or 0)),
        })
        if out["price_usd"] is not None:
            return out

    price, _ps = cut.latest("prices", "ts, price_usd, source",
                            where="chain=? AND token=?", params=(chain, tok))
    if price:
        out.update({
            "price_usd": price.get("price_usd"),
            "reading_ts": price.get("ts"),
            "source": price.get("source") or "prices",
            # A price with no market cap beside it is a partial answer, not a
            # complete one -- which is exactly what a caller asking for a
            # market cap needs to be told.
            "state": c.PARTIAL,
            "age_s": max(0, int(cut.as_of) - int(price.get("ts") or 0)),
        })
        return out

    out["state"] = c.UNAVAILABLE
    return out


def readings_between(cut: Cutoff, chain: str, token: str, start: int,
                     end: int) -> list:
    """Every stored price reading strictly after `start`, up to `end`.

    STRICTLY after, and that is the whole guard against a forward return of
    exactly zero. `prices.latest(at=T0+h)` answers with the nearest reading
    at or before T0+h -- which, when nothing was recorded in between, is the
    reading from T0 itself. The return then computes as 0.0%: a confident
    number meaning "we never looked again".
    """
    tok = norm_address(chain, token or "")
    if not tok or int(end) <= int(start):
        return []
    forward_cut = Cutoff(as_of=int(end), world=cut.world)
    got = forward_cut.rows(
        "token_performance_snapshots",
        "ts, price_usd, mcap_usd, liquidity_usd, source",
        where="chain=? AND token=? AND ts>?",
        params=(chain, tok, int(start)), order="ts ASC", limit=MAX_READINGS)
    rows = [dict(r) for r in got.rows]
    if rows:
        return rows
    got = forward_cut.rows(
        "prices", "ts, price_usd, source",
        where="chain=? AND token=? AND ts>?",
        params=(chain, tok, int(start)), order="ts ASC", limit=MAX_READINGS)
    return [dict(r) for r in got.rows]


# -------------------------------------------------------------- the trades --

def trades_before(cut: Cutoff, chain: str, wallet: str | None,
                  token: str | None = None, *, strictly: bool = True) -> dict:
    """A wallet's trades up to T0, oldest first, ready for a position replay.

    Oldest first because average-cost accounting replays from the beginning;
    a page of the newest trades computes against a basis that never existed.
    When the cap bites it is the NEWEST that are dropped, and `truncated`
    says so -- the opposite choice would silently change every cost basis.
    """
    out = {"trades": [], "truncated": False, "state": c.UNKNOWN,
           "unplaceable": 0, "why": ""}
    if not wallet:
        return out
    w = norm_address(chain, wallet)
    where, params = "chain=? AND wallet=?", [chain, w]
    if token:
        where += " AND token=?"
        params.append(norm_address(chain, token))
    got = cut.rows("trades", TRADE_COLS, where=where, params=tuple(params),
                   order="ts ASC, id ASC", limit=MAX_TRADES + 1,
                   strictly_before=strictly)
    rows = [dict(r) for r in got.rows]
    out["truncated"] = len(rows) > MAX_TRADES
    out["trades"] = rows[:MAX_TRADES]
    out["unplaceable"] = got.dropped_unplaceable
    out["why"] = got.why
    if not rows:
        out["state"] = c.UNAVAILABLE if got.state == c.AVAILABLE else got.state
    elif out["truncated"] or got.state != c.AVAILABLE:
        out["state"] = c.PARTIAL
    else:
        out["state"] = c.AVAILABLE
    return out


def trades_after(cut: Cutoff, chain: str, wallet: str | None, token: str,
                 start: int, end: int) -> list:
    """This wallet's trades in `(start, end]`. For OUTCOMES, never features."""
    if not wallet or not token:
        return []
    forward_cut = Cutoff(as_of=int(end), world=cut.world)
    got = forward_cut.rows(
        "trades", TRADE_COLS,
        where="chain=? AND wallet=? AND token=? AND ts>?",
        params=(chain, norm_address(chain, wallet),
                norm_address(chain, token), int(start)),
        order="ts ASC, id ASC", limit=500)
    return [dict(r) for r in got.rows]


def position_at(cut: Cutoff, chain: str, wallet: str, token: str) -> dict:
    """The wallet's bag in one token as of T0, replayed from its trades.

    Replayed rather than read: the `positions` table is upserted as trades
    arrive, so its row describes the bag NOW. `cutoff.py` refuses to read it
    for exactly this reason, and the replay is point-in-time by construction
    because it can only see the trades it was handed.
    """
    got = trades_before(cut, chain, wallet, token)
    if not got["trades"]:
        return {"state": got["state"], "position": None}
    p = pos.build(got["trades"], chain=chain,
                  wallet=norm_address(chain, wallet),
                  token=norm_address(chain, token))
    return {"state": got["state"], "position": pos.summarise(p),
            "raw": p, "truncated": got["truncated"]}


# ------------------------------------------------------------- the funding --

def funding_before(cut: Cutoff, chain: str, wallet: str) -> dict:
    """Who paid this wallet, up to T0. Service sources marked, not dropped.

    Marked rather than dropped because "funded by an exchange" is itself a
    feature -- it says the wallet was topped up from a venue rather than by
    another wallet -- and throwing those rows away would leave a wallet
    looking unfunded when it was funded in the least interesting way.
    """
    from audit.known_services import is_service

    out = {"edges": [], "state": c.UNKNOWN, "from_service": 0,
           "direct": 0, "why": ""}
    if not wallet:
        return out
    got = cut.rows(
        "funding_edges", "src, dst, ts, usd, is_exchange, dst_is_service, flags_at",
        where="chain=? AND dst=? AND ts IS NOT NULL",
        params=(chain, norm_address(chain, wallet)),
        order="ts DESC", limit=MAX_EDGES)
    rows = []
    for r in got.rows:
        row = dict(r)
        # Derived from the allowlist, not read off the row. The stored flag
        # is correct only for rows the .208 repair has reached, and a feature
        # that changes as a background repair catches up is a feature whose
        # value depends on when it was computed.
        row["src_is_service"] = bool(row.get("src")
                                     and is_service(chain, row["src"]))
        rows.append(row)
    out["edges"] = rows
    out["from_service"] = sum(1 for r in rows if r["src_is_service"])
    out["direct"] = sum(1 for r in rows if not r["src_is_service"])
    out["state"] = c.AVAILABLE if rows else c.UNAVAILABLE
    out["why"] = got.why
    return out


# ---------------------------------------------------------- the deployments --

def deployments_before(cut: Cutoff, chain: str, deployer: str) -> dict:
    """What this deployer had shipped by T0."""
    out = {"rows": [], "state": c.UNKNOWN, "unplaceable": 0}
    if not deployer:
        return out
    got = cut.rows(
        "deployments", "token, deployed_at, detected_at, liq_usd, stage, source",
        where="chain=? AND deployer=?",
        params=(chain, norm_address(chain, deployer)),
        order="COALESCE(deployed_at, detected_at) DESC", limit=200)
    out["rows"] = [dict(r) for r in got.rows]
    out["unplaceable"] = got.dropped_unplaceable
    out["state"] = (c.UNAVAILABLE if not out["rows"]
                    else c.PARTIAL if got.state != c.AVAILABLE
                    else c.AVAILABLE)
    return out


# ------------------------------------------------------------ the graph ----

def relationships_before(cut: Cutoff, chain: str, wallet: str) -> dict:
    """Links involving this wallet that were already drawn at T0.

    Always PARTIAL at best. `wallet_relationships` is upserted in place, so a
    link first drawn before T0 and refreshed after it carries an `updated_at`
    past the cutoff and disappears from this read. That is the conservative
    direction -- it cannot leak a link that did not exist -- but it means an
    empty answer here is never proof that the wallet had no links.
    """
    out = {"rows": [], "state": c.UNKNOWN, "by_kind": {}}
    if not wallet:
        return out
    w = norm_address(chain, wallet)
    got = cut.rows(
        "wallet_relationships",
        "wallet_a, wallet_b, kind, score, confidence, updated_at",
        where="chain=? AND (wallet_a=? OR wallet_b=?)", params=(chain, w, w),
        order="updated_at DESC", limit=200)
    rows = [dict(r) for r in got.rows]
    out["rows"] = rows
    for r in rows:
        k = r.get("kind") or "unknown"
        out["by_kind"][k] = out["by_kind"].get(k, 0) + 1
    # Never AVAILABLE, whatever came back. See the docstring.
    out["state"] = c.PARTIAL if rows else c.UNKNOWN
    return out


def cluster_at(cut: Cutoff, chain: str, wallet: str) -> dict:
    """Cluster context as of T0 -- which this store cannot actually answer.

    `cluster_members` carries no timestamp of any kind, so "was this wallet
    in that cluster at T0?" has no stored answer. The cluster ROW has a
    `created_at`, so the existence of a cluster can be bounded even though
    its membership cannot; that is reported as PARTIAL and the missing half
    is named rather than filled in with today's membership.
    """
    from .cutoff import refused_reason

    out = {"clusters": 0, "state": c.UNAVAILABLE, "members_known": False,
           "why": refused_reason("cluster_members")}
    if not wallet:
        return out
    got = cut.rows("wallet_clusters", "id, size, kind, created_at",
                   where="chain=?", params=(chain,), order="created_at DESC",
                   limit=200)
    if not got.rows:
        return out
    # The cluster existed by T0; whether this wallet was in it then does not
    # survive as a fact. Counting the clusters that existed is the honest
    # remainder.
    out["clusters"] = len(got.rows)
    out["state"] = c.PARTIAL
    return out


# ------------------------------------------------------- what to exclude ---

def exclusion_for(chain: str, entity_type: str, entity_id: str) -> str:
    """An exclusion reason, or "". NOT a judgement about the subject.

    An exchange is not a bad trader, and a bot is not a criminal. They are
    excluded because a model fitted over them learns a venue's flow or a
    program's schedule and calls it insight -- and because scoring them would
    be making a claim about an operator this bot cannot identify.
    """
    from audit.known_services import is_service

    if not entity_id:
        return c.INVALID_REFERENCE
    if entity_type in (c.E_WALLET, c.E_DEPLOYER) and is_service(chain,
                                                               entity_id):
        return c.EXCLUDED_SERVICE
    return ""


# ------------------------------------------- what the scan's holders show --

# Bounded: the scan's own top holders, not every address it saw. Sixty is
# past the point where one more wallet changes what the axis says, and it
# keeps the IN-clause a size the store answers instantly.
MAX_HOLDERS_CHECKED = 60


def holder_evidence(cut: Cutoff, chain: str, wallets: list) -> dict:
    """Funding and relationship evidence for the wallets a scan FOUND.

    This exists because the funding and coordination axes were computed for
    the token's DEPLOYER while describing themselves as being about the
    holders. Most deployers have no funding edge, so both axes read UNKNOWN
    on every scan while the holders' own edges sat unread -- a hundred per
    cent missing coverage caused entirely by asking about the wrong address.

    Two queries, both bounded at T0 and both over rows this bot already
    wrote. No provider, and no per-wallet loop.
    """
    from audit.known_services import is_service

    picked = [norm_address(chain, w) for w in (wallets or [])
              if w][:MAX_HOLDERS_CHECKED]
    out = {"funding": {"checked": len(picked)},
           "cluster": {"checked": len(picked)}}
    if not picked:
        return out

    marks = ",".join("?" * len(picked))

    # --- who paid them -----------------------------------------------------
    got = cut.rows(
        "funding_edges", "src, dst, ts, usd",
        where=f"chain=? AND dst IN ({marks}) AND ts IS NOT NULL",
        params=(chain, *picked), order="ts DESC", limit=800)
    edges = [dict(r) for r in got.rows]
    funders: dict = {}
    funded, direct, just_before = set(), 0, 0
    for e in edges:
        funded.add(e["dst"])
        src = e.get("src")
        if src and not is_service(chain, src):
            direct += 1
            funders.setdefault(src, set()).add(e["dst"])
        if e.get("ts") and (int(cut.as_of) - int(e["ts"])) <= 3600:
            just_before += 1
    shared = sum(1 for dsts in funders.values() if len(dsts) > 1)

    missing = []
    if got.dropped_unplaceable:
        missing.append(
            f"{got.dropped_unplaceable} funding edge(s) carry no observation "
            f"time and are excluded from this world rather than dated from "
            f"chain time")
    out["funding"] = {
        "checked": len(picked), "funded": len(funded),
        "edges": len(edges), "from_a_wallet": direct,
        "shared_funders": shared, "funded_just_before": just_before,
        "state": got.state, "missing": missing,
    }

    # --- who was already linked to whom ------------------------------------
    rel = cut.rows(
        "wallet_relationships", "wallet_a, wallet_b, kind",
        where=f"chain=? AND wallet_a IN ({marks}) AND wallet_b IN ({marks})",
        params=(chain, *picked, *picked), order="first_observed DESC",
        limit=400)
    kinds: dict = {}
    for r in rel.rows:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    rel_missing = []
    if rel.dropped_unplaceable:
        rel_missing.append(
            f"{rel.dropped_unplaceable} relationship(s) were drawn before "
            f".212 and carry no first-observed stamp, so they cannot be "
            f"placed before this moment")
    out["cluster"] = {
        "checked": len(picked), "links": len(rel.rows),
        "link_kinds": kinds, "state": rel.state, "missing": rel_missing,
    }
    return out

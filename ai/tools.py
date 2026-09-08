"""Narrow, deterministic tools. Each answers exactly one question.

Deliberately NOT one generic `query_blockchain(sql)` tool, and the reason is
not tidiness. A generic tool makes the model responsible for deciding what data
to fetch and how to combine it, which is precisely the work Phase 3 spent its
whole length making deterministic. It would also make every answer
unreproducible, because the same question would pull different data depending
on how the model felt about phrasing it.

So: thirteen tools, each a thin call onto code that already computes the
answer. Every one of them is pure-read, none of them fetches from a provider,
and none can change what the bot does. A model that calls all thirteen has read
the database and moved nothing.

**These are the only way a model sees chain data.** Nothing here returns a raw
API response, and nothing returns thousands of rows -- `LIMITS` caps every
list, because a context stuffed with four thousand transfers is both expensive
and worse at answering than a summary.
"""
from __future__ import annotations

import time

try:
    from data import engine
    from data import store as datastore
    from intel import funding, profile, relations
except Exception:                                   # pragma: no cover
    engine = datastore = None
    funding = profile = relations = None

# Row caps per tool. A model asking for "recent activity" wants a shape, not a
# ledger, and an unbounded list is how a cheap question becomes an expensive
# one without anybody choosing that.
LIMITS = {"trades": 50, "activity": 50, "positions": 25, "relationships": 20,
          "events": 30, "funding": 20}


def _ready() -> bool:
    return bool(engine and datastore and datastore.ready())


def _no(reason: str) -> dict:
    """A refusal a model can read and repeat.

    Shaped as data rather than raised, because an exception inside a tool call
    becomes a retry loop, and a retry loop against a store that is down is the
    most expensive possible way to learn nothing.
    """
    return {"available": False, "reason": reason}


def _norm(chain: str, address: str) -> str:
    a = (address or "").strip()
    return a.lower() if a.startswith("0x") else a


# ----------------------------------------------------------------- wallet --

def get_wallet_summary(chain: str, wallet: str) -> dict:
    """Identity, activity, balances and data quality. The usual first call."""
    if not _ready():
        return _no("no durable store")
    doc = profile.load(chain, wallet) or profile.build(chain, wallet)
    return {
        "available": True,
        "identity": doc.get("identity"),
        "activity": doc.get("activity"),
        "balances": doc.get("balances"),
        "trading": doc.get("trading"),
        "pnl": doc.get("pnl"),
        # Always included, never optional. Everything above is worth exactly
        # what this section says it is worth.
        "data_quality": doc.get("data_quality"),
    }


def get_wallet_features(chain: str, wallet: str) -> dict:
    """The measured features: activity, trading, entry, exit, automation."""
    if not _ready():
        return _no("no durable store")
    doc = profile.load(chain, wallet) or profile.build(chain, wallet)
    return {"available": True,
            "activity": doc.get("activity"), "trading": doc.get("trading"),
            "entry": doc.get("entry"), "exit": doc.get("exit"),
            "automation": doc.get("automation"),
            "data_quality": doc.get("data_quality")}


def get_wallet_scores(chain: str, wallet: str) -> dict:
    """The ten scores, each with the evidence that produced it.

    The evidence is returned deliberately. A model told "bot: 82" can only
    repeat the number; one told "bot: 82, regularity 0.94, one contract in 97%
    of transactions" can explain it, which is the entire job it is here to do.
    """
    if not _ready():
        return _no("no durable store")
    doc = profile.load(chain, wallet) or profile.build(chain, wallet)
    return {"available": True, "scores": doc.get("scores"),
            "data_quality": doc.get("data_quality")}


def get_wallet_classification(chain: str, wallet: str) -> dict:
    """Labels asserted about this wallet, and who asserted them."""
    if not _ready():
        return _no("no durable store")
    from data import repo
    return {"available": True,
            "labels": repo.labels_for(chain, wallet),
            "note": "source 'human' is an assertion someone made; 'judge' and "
                    "'gmgn' are inferred and die with the evidence"}


def get_recent_activity(chain: str, wallet: str, limit: int = 30) -> dict:
    if not _ready():
        return _no("no durable store")
    n = min(int(limit), LIMITS["activity"])
    return {"available": True, "transactions": engine.query(
        "SELECT tx_hash, ts, block_number FROM transactions WHERE chain=? AND "
        "signer=? ORDER BY ts DESC LIMIT ?", (chain, _norm(chain, wallet), n))}


def get_trades(chain: str, wallet: str, token: str | None = None,
               limit: int = 50) -> dict:
    if not _ready():
        return _no("no durable store")
    n = min(int(limit), LIMITS["trades"])
    sql = ("SELECT tx_hash, token, side, qty, usd, price_usd, ts, venue, source "
           "FROM trades WHERE chain=? AND wallet=?")
    args = [chain, _norm(chain, wallet)]
    if token:
        sql += " AND token=?"
        args.append(_norm(chain, token))
    sql += " ORDER BY ts DESC LIMIT ?"
    args.append(n)
    rows = engine.query(sql, tuple(args))
    return {"available": True, "trades": rows,
            "note": "usd is null where the quote side could not be priced; "
                    "that is an unknown cost, not a free purchase"}


def get_positions(chain: str, wallet: str, limit: int = 25) -> dict:
    if not _ready():
        return _no("no durable store")
    doc = profile.load(chain, wallet) or profile.build(chain, wallet)
    return {"available": True,
            "positions": (doc.get("positions") or [])[:min(int(limit), LIMITS["positions"])],
            "pnl": doc.get("pnl")}


def get_funding_graph(chain: str, wallet: str) -> dict:
    """Who paid for this wallet, back to an exchange or to the end of the trail."""
    if not _ready():
        return _no("no durable store")
    hops = funding.chain_to_root(chain, wallet)
    return {"available": True, "hops": hops,
            "funders": funding.funders_of(chain, wallet,
                                          limit=LIMITS["funding"]),
            "note": "a funder that is an exchange says nothing about this "
                    "wallet's relationships -- exchanges fund millions"}


def get_wallet_relationships(chain: str, wallet: str) -> dict:
    if not _ready():
        return _no("no durable store")
    rows = engine.query(
        "SELECT wallet_a, wallet_b, kind, score, confidence, evidence FROM "
        "wallet_relationships WHERE chain=? AND (wallet_a=? OR wallet_b=?) "
        "ORDER BY score DESC LIMIT ?",
        (chain, _norm(chain, wallet), _norm(chain, wallet),
         LIMITS["relationships"]))
    for r in rows:
        r["evidence"] = engine.decode(r.get("evidence"))
    return {"available": True, "relationships": rows,
            "clusters": relations.clusters_for(chain, wallet),
            # Repeated at the tool boundary because this is the last place it
            # can be stated before a model starts writing sentences.
            "note": "behavioural association only. Never describe these "
                    "wallets as having the same owner"}


def compare_wallets(chain: str, wallet_a: str, wallet_b: str) -> dict:
    """Two wallets side by side, plus whatever links them."""
    if not _ready():
        return _no("no durable store")
    a = get_wallet_summary(chain, wallet_a)
    b = get_wallet_summary(chain, wallet_b)
    links = relations.between(chain, wallet_a, wallet_b)
    return {"available": True, "a": a, "b": b,
            "relationship": relations.strength(links)}


# ------------------------------------------------------------- token -------

def get_token_summary(chain: str, token: str) -> dict:
    if not _ready():
        return _no("no durable store")
    tok = engine.one("SELECT * FROM tokens WHERE chain=? AND address=?",
                     (chain, _norm(chain, token)))
    snap = engine.one(
        "SELECT ts, price_usd, mcap_usd, liquidity_usd FROM "
        "token_performance_snapshots WHERE chain=? AND token=? "
        "ORDER BY ts DESC LIMIT 1", (chain, _norm(chain, token)))
    alerts = engine.query(
        "SELECT alert_type, COUNT(*) AS n, MAX(triggered_at) AS last FROM "
        "alerts WHERE chain=? AND token=? GROUP BY alert_type",
        (chain, _norm(chain, token)))
    return {"available": True, "token": tok, "latest_snapshot": snap,
            "alerts": alerts}


def get_contract_summary(chain: str, address: str) -> dict:
    if not _ready():
        return _no("no durable store")
    row = engine.one("SELECT * FROM contracts WHERE chain=? AND address=?",
                     (chain, _norm(chain, address)))
    if not row:
        return {"available": True, "contract": None,
                "note": "nothing recorded; this is not a finding about the "
                        "contract"}
    return {"available": True, "contract": row,
            "note": "verified/proxy of null means nobody read them, which is "
                    "different from false"}


def get_watch_events(chain: str | None = None, token: str | None = None,
                     limit: int = 30) -> dict:
    if not _ready():
        return _no("no durable store")
    where, args = ["1=1"], []
    if chain:
        where.append("chain=?")
        args.append(chain)
    if token:
        where.append("token=?")
        args.append(_norm(chain or "", token))
    rows = engine.query(
        f"SELECT chain, token, wallet, kind, labels, buy_usd, ts FROM "
        f"watch_events WHERE {' AND '.join(where)} ORDER BY ts DESC LIMIT ?",
        (*args, min(int(limit), LIMITS["events"])))
    for r in rows:
        r["labels"] = engine.decode(r.get("labels")) or []
    return {"available": True, "events": rows}


# The tool table a model is given. Names are the contract; changing one is a
# breaking change to every cached analysis keyed on it.
REGISTRY = {
    "get_wallet_summary": get_wallet_summary,
    "get_wallet_features": get_wallet_features,
    "get_recent_activity": get_recent_activity,
    "get_trades": get_trades,
    "get_positions": get_positions,
    "get_wallet_scores": get_wallet_scores,
    "get_wallet_classification": get_wallet_classification,
    "get_funding_graph": get_funding_graph,
    "get_wallet_relationships": get_wallet_relationships,
    "get_token_summary": get_token_summary,
    "get_contract_summary": get_contract_summary,
    "compare_wallets": compare_wallets,
    "get_watch_events": get_watch_events,
}


def call(name: str, **kw) -> dict:
    """Dispatch by name, refusing anything not in the registry.

    The allowlist is the security boundary: a model cannot reach a function
    that was not written to be reachable, whatever it asks for.
    """
    fn = REGISTRY.get(name)
    if not fn:
        return _no(f"no such tool: {name}")
    try:
        return fn(**kw)
    except TypeError as e:
        return _no(f"wrong arguments for {name}: {str(e)[:120]}")
    except Exception as e:
        return _no(f"{type(e).__name__}: {str(e)[:120]}")

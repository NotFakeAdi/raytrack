"""Tokens that PAID DexScreener, which is a statement of intent.

WHY THIS IS A SIGNAL AND NOT A VANITY METRIC. Paying for a DexScreener
token profile or a boost costs real money and is done by somebody who
wants the token found. It does not say the token is good -- plenty of
paid profiles are exit liquidity with a logo -- but it does separate a
team that spent on being seen from the forty thousand pools a day that
nobody is behind at all. Asked for directly: "All the tokens whose dex
has been paid i.e. they are on dex screener they have to be shown here".

WHAT IT COSTS: three calls a pass, no key, no per-token lookup. The
endpoints return a LIST -- the newest profiles, the newest boosts and
the most-boosted -- so the whole feed is read in one go rather than by
asking about each token we hold. That is the only reason this can run
beside the radar, whose first stage spends nothing.

WHAT IT IS NOT. It is not every token on DexScreener. That would be a
chain-wide scan, which `docs/RAYTRACK_OBJECTIVE.md` rules out and which
costs a call per page per chain for ever. This is the subset somebody
paid to put in front of people, which is both cheaper and more
interesting.

THE ADDRESSES ARE NORMALISED ON THE WAY IN, because chain is part of
identity here as everywhere: EVM lower-cased, Solana never (base58 is
case-sensitive and folding it corrupts the mint).
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe

#: The three lists, and what each one means. `kind` is stored so a reader
#: can tell "paid for a profile" from "paid to be boosted" -- they are
#: different amounts of money and different claims.
ENDPOINTS = (
    ("profile", "https://api.dexscreener.com/token-profiles/latest/v1"),
    ("boost", "https://api.dexscreener.com/token-boosts/latest/v1"),
    ("boost_top", "https://api.dexscreener.com/token-boosts/top/v1"),
)

#: DexScreener's chain ids are not ours in one place, and a token filed
#: under a chain we do not run is dropped rather than guessed at.
CHAIN_OF = {
    "solana": "solana",
    "ethereum": "ethereum",
    "base": "base",
    "bsc": "bnb",
    "robinhood": "robinhood",
}

#: A profile has no amount. A boost does, and the two feeds overlap, so
#: the larger of what we knew and what we just read wins -- a token that
#: drops off the "top" list has not un-paid.
_HTTP_TIMEOUT = 12


def _rows(payload) -> list:
    """The list, whichever shape the endpoint returns it in."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        got = payload.get("data")
        return got if isinstance(got, list) else []
    return []


def shape(kind: str, row: dict) -> dict | None:
    """One API row as a store row, or None if it is not ours.

    Returns None rather than a half-filled row for a chain this bot does
    not run: a token on a sixth chain is not a token with an unknown
    chain, and storing it would put a row in the radar that nothing can
    ever price or watch.
    """
    if not isinstance(row, dict):
        return None
    chain = CHAIN_OF.get(str(row.get("chainId") or "").strip().lower())
    raw = str(row.get("tokenAddress") or "").strip()
    if not chain or not raw:
        return None
    token = norm_address(chain, raw)
    if not token:
        return None
    links = row.get("links")
    return {
        "chain": chain,
        "token": token,
        "kind": kind,
        # `amount` is this purchase, `totalAmount` everything bought so
        # far. The top list carries only the total; the latest list
        # carries both.
        "amount": _num(row.get("amount")),
        "total_amount": _num(row.get("totalAmount")),
        "url": _trim(row.get("url"), 300),
        "icon": _trim(row.get("icon"), 300),
        "description": _trim(row.get("description"), 600),
        "links": engine.encode(links) if links else None,
    }


def _num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _trim(v, n: int):
    if v is None:
        return None
    s = str(v).strip()
    return s[:n] or None


@safe(dict)
def record(rows: list) -> dict:
    """Store what one pass read. Idempotent by (chain, token).

    `first_paid_at` IS WRITTEN ONCE, like every other first-seen in this
    store: it is the answer to "when did somebody start spending on
    this", and a re-read must not reset it to today. `total_amount`
    takes the LARGER of the two, because a token falling off the top
    list has not refunded what it spent.
    """
    t = int(time.time())
    out = {"seen": len(rows or []), "written": 0}
    for r in rows or []:
        engine.execute(
            "INSERT INTO dex_paid(chain,token,kind,amount,total_amount,"
            "url,icon,description,links,first_paid_at,last_seen_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,token) DO UPDATE SET "
            "kind=excluded.kind, "
            "amount=COALESCE(excluded.amount, dex_paid.amount), "
            "total_amount=GREATEST(COALESCE(dex_paid.total_amount,0), "
            "COALESCE(excluded.total_amount,0)), "
            "url=COALESCE(excluded.url, dex_paid.url), "
            "icon=COALESCE(excluded.icon, dex_paid.icon), "
            "description=COALESCE(excluded.description, "
            "dex_paid.description), "
            "links=COALESCE(excluded.links, dex_paid.links), "
            "first_paid_at=COALESCE(dex_paid.first_paid_at, "
            "excluded.first_paid_at), "
            "last_seen_at=excluded.last_seen_at",
            (r["chain"], r["token"], r["kind"], r.get("amount"),
             r.get("total_amount"), r.get("url"), r.get("icon"),
             r.get("description"), r.get("links"), t, t), write=True)
        out["written"] += 1
    return out


async def poll(client) -> dict:
    """Read the three lists and store what they hold. Never raises.

    A refused endpoint is reported and the other two are still read: the
    three are independent lists and losing one is a smaller loss than
    losing the pass.
    """
    out = {"calls": 0, "seen": 0, "written": 0, "failed": []}
    rows: list = []
    for kind, url in ENDPOINTS:
        try:
            res = await client.get(url, timeout=_HTTP_TIMEOUT)
            out["calls"] += 1
            if res.status_code != 200:
                out["failed"].append(f"{kind}: HTTP {res.status_code}")
                continue
            for raw in _rows(res.json()):
                got = shape(kind, raw)
                if got:
                    rows.append(got)
        except Exception as e:                               # noqa: BLE001
            out["failed"].append(f"{kind}: {type(e).__name__}")
    # DEDUPED BEFORE THE WRITE, newest kind last, because the three lists
    # overlap heavily and twenty redundant upserts per pass is twenty
    # writes on the one connection everything else is queued behind.
    best: dict = {}
    for r in rows:
        best[(r["chain"], r["token"])] = r
    got = record(list(best.values())) or {}
    out["seen"] = got.get("seen", 0)
    out["written"] = got.get("written", 0)
    return out


@safe(list)
def unpriced(limit: int = 90, max_age: int = 24 * 3600) -> list[dict]:
    """Paid tokens with no recent market reading of our own.

    The paid feed says WHO SPENT, never what the pool is worth, so these
    arrive with no market cap at all and land in the "unpriced" band
    where no size condition can judge them. That is honest and useless.
    """
    cutoff = int(time.time()) - int(max_age)
    return engine.query(
        "SELECT p.chain, p.token FROM dex_paid p WHERE NOT EXISTS ("
        " SELECT 1 FROM token_performance_snapshots s"
        " WHERE s.chain=p.chain AND s.token=p.token AND s.ts >= ?"
        " AND s.mcap_usd IS NOT NULL) ORDER BY p.first_paid_at DESC "
        "LIMIT ?", (cutoff, int(limit))) or []


async def price(client, limit: int = 90) -> dict:
    """Give the paid tokens a market cap, in batches.

    GeckoTerminal's `tokens/multi` is a REAL batch -- one entry per
    token, thirty per call, no pair budget -- which is why it is used
    here and DexScreener's comma-separated endpoint is not: that one
    caps at thirty PAIRS across every address, so each token comes back
    with an arbitrary subset of its pools. `audit/market.py` measured it
    on BONK: $330k alone, $155k asked alongside two others.

    Written into `token_performance_snapshots`, which is where every
    other reader already looks for the newest reading -- so the radar,
    the cards and the ledger all get it without a second path.
    """
    out = {"asked": 0, "priced": 0, "calls": 0}
    rows = unpriced(limit) or []
    if not rows:
        return out
    out["asked"] = len(rows)
    try:
        from audit import market as _mkt
    except Exception as e:                                   # noqa: BLE001
        print("[dex-paid] market unavailable", type(e).__name__)
        return out
    on = {r["token"]: r["chain"] for r in rows}
    try:
        caps = await _mkt.gecko_caps(client, list(on), on=on) or {}
        out["calls"] = max(1, (len(rows) + 29) // 30)
    except Exception as e:                                   # noqa: BLE001
        print("[dex-paid] pricing failed", type(e).__name__, str(e)[:90])
        return out
    t = int(time.time())
    for token, cap in caps.items():
        if cap is None:
            continue
        engine.execute(
            "INSERT INTO token_performance_snapshots(chain,token,ts,"
            "mcap_usd) VALUES(?,?,?,?)",
            (on.get(token), token, t, float(cap)), write=True)
        out["priced"] += 1
    return out


@safe(list)
def recent(limit: int = 200, chain: str | None = None) -> list[dict]:
    """What has paid, newest first. Stored reads only."""
    where, args = ["1=1"], []
    if chain:
        where.append("chain = ?")
        args.append(chain)
    return engine.query(
        f"SELECT * FROM dex_paid WHERE {' AND '.join(where)} "
        f"ORDER BY first_paid_at DESC LIMIT ?", (*args, int(limit))) or []


@safe(dict)
def flags(rows: list) -> dict:
    """{(chain, token): row} for a batch, so a reader can mark its list.

    One query for the whole page rather than one per row, the same shape
    every other enrichment on the radar uses.
    """
    pairs = [(r.get("chain"), r.get("token")) for r in rows or []
             if r.get("chain") and r.get("token")]
    if not pairs:
        return {}
    out: dict = {}
    marks = ",".join("(?,?)" for _ in pairs)
    flat: list = []
    for c, tok in pairs:
        flat += [c, tok]
    for g in engine.query(
            f"SELECT chain, token, kind, total_amount, first_paid_at "
            f"FROM dex_paid WHERE (chain, token) IN ({marks})",
            tuple(flat)) or []:
        out[(g["chain"], g["token"])] = g
    return out

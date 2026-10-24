"""What became of each position a tracked wallet opened: the ONE writer and
reader of `tracked_entry_outcomes`.

Reported with a tracked buy at $338k that went ~12x and was never mentioned:
no 2x, no 3x, nothing about whether the wallet sold, took profit or moved
the tokens. `buy_forward_returns` stops at 24h and is written 27h after the
buy, so it cannot carry a live rung. This row is updated as stored
snapshots arrive (`services/tracked_outcomes`), keeps the rungs crossed and
when, and what the wallet itself did -- which is also the per-entry half of
"a database of its performance over time".

One row per ENTRY, keyed (chain, wallet, token, entry_tx): the buy that
opened the position. UNKNOWN IS NOT ZERO: an unpriced entry has no
multiple, a cost never priced realises NULL, and `COALESCE(excluded.x, x)`
on every measured column keeps a later pass that read less from blanking
what an earlier one measured.

States: HOLDING (no sell seen), TRIMMED (sold or moved part), EXITED (the
ledger's bag is flat after a sell), TRANSFERRED (emptied by transfers, not
sales), UNKNOWN (nothing RayTrack can stand behind).
"""
from __future__ import annotations

import time

from audit.chains import chain_for
from data import engine
from data.models import norm_address
from data.repo import safe

HOLDING, TRIMMED, EXITED, TRANSFERRED, UNKNOWN = (
    "HOLDING", "TRIMMED", "EXITED", "TRANSFERRED", "UNKNOWN")
STATES = (HOLDING, TRIMMED, EXITED, TRANSFERRED, UNKNOWN)
#: Rows still worth sampling: the position is open, or partly so.
OPEN_STATES = (HOLDING, TRIMMED, UNKNOWN)

#: The measured columns, in table order. NULL unless the caller has them.
FIELDS = ("symbol", "entry_price_usd", "entry_mcap_usd", "entry_market_basis",
          "cost_usd", "qty_bought", "buys", "last_price_usd", "last_mcap_usd",
          "last_price_ts", "multiple_now", "peak_price_usd", "peak_mcap_usd",
          "peak_ts", "peak_multiple", "milestones", "milestone_top",
          "horizons",
          "qty_sold", "qty_transferred_out", "sold_share", "realised_usd",
          "first_sell_ts", "exited_at", "exit_multiple", "unknown")

_JSON = ("milestones", "unknown", "horizons")

_COLS = ("chain", "wallet", "token", "entry_tx", "entry_ts", *FIELDS,
         "state", "samples", "created_at", "updated_at")

_SQL = (f"INSERT INTO tracked_entry_outcomes({','.join(_COLS)}) "
        f"VALUES({','.join('?' for _ in _COLS)}) "
        "ON CONFLICT (chain, wallet, token, entry_tx) DO UPDATE SET "
        + ", ".join(f"{c}=COALESCE(excluded.{c}, tracked_entry_outcomes.{c})"
                    for c in FIELDS)
        + ", state=excluded.state, "
        "samples=GREATEST(excluded.samples, tracked_entry_outcomes.samples), "
        "updated_at=excluded.updated_at")


def _now() -> int:
    return int(time.time())


@safe(None)
def upsert(row: dict, *, now: int | None = None) -> int | None:
    """Write one entry's outcome. Returns its id. `row` carries chain,
    wallet, token, entry_tx, entry_ts, state and any FIELDS it measured."""
    now = int(now or _now())
    chain = chain_for(row.get("token"), row.get("chain"))
    vals = {"chain": chain,
            "wallet": norm_address(chain, row.get("wallet") or ""),
            "token": norm_address(chain, row.get("token") or ""),
            "entry_tx": str(row.get("entry_tx") or ""),
            "entry_ts": int(row.get("entry_ts") or now),
            "state": str(row.get("state") or HOLDING),
            "samples": int(row.get("samples") or 0),
            "created_at": int(row.get("created_at") or now),
            "updated_at": now}
    if not (vals["wallet"] and vals["token"] and vals["entry_tx"]):
        return None
    for k in FIELDS:
        v = row.get(k)
        vals[k] = engine.encode(v) if (k in _JSON and v is not None) else v
    engine.execute(_SQL, tuple(vals[c] for c in _COLS), write=True)
    got = engine.one(
        "SELECT id FROM tracked_entry_outcomes WHERE chain=? AND wallet=? "
        "AND token=? AND entry_tx=?",
        (chain, vals["wallet"], vals["token"], vals["entry_tx"]))
    return int(got["id"]) if got else None


def _row(r: dict) -> dict:
    out = dict(r)
    for k in _JSON:
        if out.get(k) is not None:
            out[k] = engine.decode(out[k])
    return out


@safe(None)
def get(chain: str, wallet: str, token: str, entry_tx: str) -> dict | None:
    chain = chain_for(token, chain)
    r = engine.one(
        "SELECT * FROM tracked_entry_outcomes WHERE chain=? AND wallet=? "
        "AND token=? AND entry_tx=?",
        (chain, norm_address(chain, wallet), norm_address(chain, token),
         str(entry_tx)))
    return _row(r) if r else None


@safe(None)
def open_for(chain: str, wallet: str, token: str) -> dict | None:
    """The newest still-open entry of this wallet on this token -- the
    position a new buy adds to, or a sell trims."""
    chain = chain_for(token, chain)
    marks = ",".join("?" for _ in OPEN_STATES)
    r = engine.one(
        "SELECT * FROM tracked_entry_outcomes WHERE chain=? AND wallet=? "
        f"AND token=? AND state IN ({marks}) "
        "ORDER BY entry_ts DESC, id DESC LIMIT 1",
        (chain, norm_address(chain, wallet), norm_address(chain, token),
         *OPEN_STATES))
    return _row(r) if r else None


@safe(list)
def open_rows(limit: int = 500, *, since: int | None = None) -> list[dict]:
    """Open entries, least recently updated first -- the sampling pass's
    work list. `since` bounds it to entries opened after that time."""
    marks = ",".join("?" for _ in OPEN_STATES)
    rows = engine.query(
        f"SELECT * FROM tracked_entry_outcomes WHERE state IN ({marks}) "
        "AND entry_ts >= ? ORDER BY updated_at ASC, id ASC LIMIT ?",
        (*OPEN_STATES, int(since or 0), max(1, int(limit)))) or []
    return [_row(r) for r in rows]


@safe(list)
def followed(limit: int = 2000, *, since: int | None = None,
             closed_since: int | None = None) -> list[dict]:
    """Entries still worth following, YOUNGEST first: open ones opened at or
    after `since`, plus ones that closed (EXITED / TRANSFERRED) at or after
    `closed_since`.

    The closed half is the reported case seen from the room's side: a
    wallet that sold at 1.5x does not stop the token running to 12x, and
    the room that got its buy card still wants to hear it. Youngest first,
    not least-recently-updated: a row with nothing new is not rewritten,
    so an updated_at order would let a long tail of quiet rows fill the
    window and starve the young ones the 5-minute sampling is for."""
    marks = ",".join("?" for _ in OPEN_STATES)
    cond, args = f"state IN ({marks})", list(OPEN_STATES)
    if closed_since is not None:
        cond = f"({cond} OR (exited_at IS NOT NULL AND exited_at >= ?))"
        args.append(int(closed_since))
    rows = engine.query(
        f"SELECT * FROM tracked_entry_outcomes WHERE entry_ts >= ? AND {cond} "
        "ORDER BY entry_ts DESC, id DESC LIMIT ?",
        (int(since or 0), *args, max(1, int(limit)))) or []
    return [_row(r) for r in rows]


@safe(None)
def next_entry_ts(chain: str, wallet: str, token: str,
                  after: int) -> int | None:
    """When this wallet next entered this token after `after`: the
    entry_ts, 0 when it has not, None when the read failed. Bounds which
    cards belong to a closed entry (`tracked_outcomes.multiples_pass`)."""
    chain = chain_for(token, chain)
    r = engine.one(
        "SELECT MIN(entry_ts) AS n FROM tracked_entry_outcomes WHERE chain=? "
        "AND wallet=? AND token=? AND entry_ts > ?",
        (chain, norm_address(chain, wallet), norm_address(chain, token),
         int(after or 0)))
    return int((r or {}).get("n") or 0)


@safe(None)
def newest(chain: str, wallet: str, limit: int = 20) -> list | None:
    """ONE wallet's newest `limit` entries, newest first, with only what
    `tracked_performance.calls_summary` counts -- the size-tiered buy card's
    Calls line (`services/alert_brief`, on the alert path). The index
    (ix_entryout_wallet: chain, wallet, entry_ts) answers the order and the
    LIMIT stops it: never a whole busy wallet's rows -- so a full read is
    the newest `limit`, a floor the card says as "last N". None when the
    read failed, never [] (that is "no entries").

    `cost_usd` and `buys` with the rest: `tracked_outcomes.credible_entry`
    judges a cap against the entry's single buy, and without them the card
    never ran that test -- the $Dacity shape (a $3.5k cap under one $5k
    buy, a stored 3,919x peak) was unpriced on the Tracked page and a 2x
    hit, median 3,919x, on the card's Calls line (the wf/integrate-3
    review)."""
    chain = (chain or "solana").lower()
    return engine.query(
        "SELECT token, entry_ts, entry_mcap_usd, peak_multiple, cost_usd, "
        "buys FROM tracked_entry_outcomes WHERE chain=? AND wallet=? "
        "ORDER BY entry_ts DESC, id DESC LIMIT ?",
        (chain, norm_address(chain, wallet), max(1, int(limit))))


@safe(None)
def for_wallets(chain: str, wallets: list, limit_each: int = 50) -> dict | None:
    """{wallet: [row, ...]} newest entry first, in one read per 200
    wallets. A wallet with no entries gets no key. None when the read
    failed: {} is "no entries", and the rebuild treating a failure as that
    would re-key a row the rooms were told about (reviewed)."""
    chain = (chain or "solana").lower()
    addrs = [norm_address(chain, w) for w in dict.fromkeys(wallets or []) if w]
    out: dict = {}
    # The cut is the QUERY's (2026-10-21): every row of every wallet was read
    # and cut in Python, so one busy wallet's thousands held the store's one
    # lock for each Tracked page read -- the server stopped answering.
    for i in range(0, len(addrs), 200):
        part = addrs[i:i + 200]
        rows = engine.query(
            "SELECT * FROM (SELECT t.*, ROW_NUMBER() OVER (PARTITION BY wallet "
            "ORDER BY entry_ts DESC, id DESC) AS rn_ FROM tracked_entry_outcomes t "
            f"WHERE chain=? AND wallet IN ({','.join('?' for _ in part)})) q "
            "WHERE rn_ <= ? ORDER BY entry_ts DESC, id DESC",
            (chain, *part, int(limit_each))) or []
        for r in rows:
            r.pop("rn_", None)
            out.setdefault(r["wallet"], []).append(_row(r))
    return out

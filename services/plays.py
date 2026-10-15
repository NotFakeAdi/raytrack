"""Top Traders from Plays: wallets found because of how they did on a token.

Owner sections 6 and 7. A PLAY is one wallet on one token it was found on:
a /toptraders candidate with its whole record there (role `trader`), or
one of a winner's first buyers with its entry (role `early_buyer`). The
rows live in `wallet_plays` (written only by `data/plays.record`); this
module reads them two ways:

  plays_page      every play, filtered, sorted and paged IN SQL -- token,
                  entry, exit, P&L $, return %, hold, size, confidence,
                  source -- with the wallet's stored verdict beside it
  repeat_traders  wallets with plays on two or more DISTINCT tokens: the
                  repeatable traders the page exists to surface

DISCOVERY IS NOT QUALITY. A play says WHY RAYTRACK FOUND the wallet; the
stored verdict (`data.wallet_verdicts`, the quality engine's, read in one
batched lookup) says whether the wallet is any good. They are separate
fields on every row and never folded into one number. A wallet nobody has
assessed carries `verdict: None` -- not assessed, never "NEW".

UNKNOWN IS NOT ZERO. An early buy has no P&L (NULL), a sum of realised
counts only the plays that HAVE a realised figure and says how many did
(`priced_plays`), and a median return is over the plays that have one.

No provider is called anywhere here: every route that reads this module is
a stored read.
"""
from __future__ import annotations

import statistics
import time

from audit.chains import chain_for
from data import engine
from data.models import norm_address
from data.repo import safe

SOURCES = ("TOP_TRADERS", "WINNER_EXCAVATION")
ROLES = ("trader", "early_buyer")
SOURCE_LABELS = {"TOP_TRADERS": "/toptraders", "WINNER_EXCAVATION":
                 "winner excavation"}

#: Which plays count. `notable` (the default): a STRONG top-trader play or
#: an early buy of a winner -- what "performed strongly on a play" means.
#: `all`: every recorded play, the 30-wallet candidate pools included.
BASES = ("notable", "all")
_NOTABLE = "(strong=1 OR role='early_buyer')"

ORDERS = {
    "recent": "found_at DESC",
    # The walk's own rank basis (realised + the open bag at its price); a
    # play recorded before 2026-10-10 has no total and sorts last.
    "total": "total_usd DESC NULLS LAST",
    "realised": "realised_usd DESC NULLS LAST",
    "return": "return_pct DESC NULLS LAST",
    "size": "invested_usd DESC NULLS LAST",
    "hold": "hold_seconds ASC NULLS LAST",
    "entry": "entry_rank ASC NULLS LAST",
    "consistency": "consistency DESC NULLS LAST",
}
REPEAT_ORDERS = {
    "plays": "plays DESC, realised_total DESC NULLS LAST",
    "realised": "realised_total DESC NULLS LAST, plays DESC",
    "recent": "last_at DESC",
}
#: An export writes every matching row up to this, and says when it stopped.
EXPORT_MAX = 50000


def _now() -> int:
    return int(time.time())


def _num(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _where(f: dict | None) -> tuple[list, list]:
    """The WHERE clause both the page and its export use: one filter set,
    one query, so the file and the screen cannot disagree."""
    f = f or {}
    where, args = [], []
    chain = (f.get("chain") or "").strip().lower()
    if chain:
        where.append("chain=?")
        args.append(chain)
    if f.get("source") in SOURCES:
        where.append("source=?")
        args.append(f["source"])
    if f.get("role") in ROLES:
        where.append("role=?")
        args.append(f["role"])
    if f.get("basis") != "all":          # notable unless 'all' is asked for
        where.append(_NOTABLE)
    if str(f.get("strong") or "") in ("1", "true", "True"):
        where.append("strong=1")
    tok = (f.get("token") or "").strip()
    if tok:
        # An address, or a ticker: either finds the play.
        addr = norm_address(chain or ("ethereum" if tok.lower().startswith(
            "0x") else "solana"), tok)
        where.append("(token=? OR LOWER(COALESCE(symbol,''))=?)")
        args += [addr, tok.lstrip("$").lower()]
    w = (f.get("wallet") or "").strip()
    if w:
        where.append("wallet=?")
        args.append(norm_address(chain or ("ethereum" if w.lower().startswith(
            "0x") else "solana"), w))
    for key, col in (("min_return", "return_pct"),
                     ("min_realised", "realised_usd"),
                     ("min_size", "invested_usd")):
        v = _num(f.get(key))
        if v is not None:
            # NULL is unknown: a play with no measured return does not pass
            # a "return at least" filter, and is not counted as failing it.
            where.append(f"{col} >= ?")
            args.append(v)
    if f.get("confidence"):
        where.append("confidence=?")
        args.append(str(f["confidence"]))
    days = _num(f.get("since_days"))
    if days:
        where.append("found_at >= ?")
        args.append(_now() - int(days * 86400))
    mp = _num(f.get("min_plays"))
    if mp and mp > 1:
        inner = " AND ".join(where) or "1=1"
        where.append(
            f"(chain, wallet) IN (SELECT chain, wallet FROM wallet_plays "
            f"WHERE {inner} GROUP BY chain, wallet "
            f"HAVING COUNT(DISTINCT token) >= ?)")
        args = args + list(args) + [int(mp)]
    return where, args


def _verdicts(pairs) -> dict:
    """{(chain, wallet): stored verdict} in one indexed read per chain."""
    by: dict = {}
    for ch, w in pairs:
        by.setdefault(ch, set()).add(w)
    out: dict = {}
    try:
        from data import wallet_verdicts as WV
        for ch, ws in by.items():
            for w, v in (WV.for_alert(ch, sorted(ws)) or {}).items():
                out[(ch, w)] = v
    except Exception as e:                                   # noqa: BLE001
        print("[plays] verdicts", type(e).__name__, str(e)[:120])
    return out


def _names(addresses) -> dict:
    try:
        from data import nicknames
        return nicknames.many(list(addresses)) or {}
    except Exception:                                        # noqa: BLE001
        return {}


def _verdict_view(v: dict | None) -> dict | None:
    """The stored verdict as the page shows it, or None (not assessed).
    Passed through whole, so columns the verdict row gains later (the
    follow / recent-form states) reach the page without a change here."""
    if not v:
        return None
    return dict(v)


def _shape(r: dict) -> dict:
    r = dict(r)
    r["evidence"] = engine.decode(r.get("evidence")) or {}
    if r.get("still_holding") is not None:
        r["still_holding"] = bool(r["still_holding"])
    r["strong"] = bool(r.get("strong"))
    r["source_label"] = SOURCE_LABELS.get(r.get("source"), r.get("source"))
    # What the P&L columns mean on this row, so a blank one is never read
    # as a zero: measured, an open bag marked at the walk's price with no
    # realised exit (never called realised), an early buy nobody priced, or
    # unpriced.
    ev = r["evidence"] if isinstance(r["evidence"], dict) else {}
    # A trader still holding whose bag carries no mark: never valued (an
    # unpriced cost), or its old mark retired by a later walk that did not
    # rank it (`data.plays.retire_marks`) -- `unrealised_why` says which.
    # Before this, a retired holder with no exit read "unpriced".
    r["open_unmarked"] = bool(r.get("role") == "trader"
                              and r.get("still_holding")
                              and r.get("unrealised_usd") is None)
    r["unrealised_why"] = ev.get("unrealised_why")
    # Why there is no realised figure (the walk's `realised_why`): it never
    # sold, or it sold and no sale could be priced -- unknown, not zero.
    r["sells"] = ev.get("sells")
    r["realised_why"] = ev.get("realised_why")
    r["pnl_state"] = ("measured" if r.get("realised_usd") is not None
                      else "unrealised_only"
                      if r.get("unrealised_usd") is not None
                      else "entry_only" if r.get("role") == "early_buyer"
                      else "open_unmarked" if r["open_unmarked"]
                      else "unpriced")
    return r


@safe({"rows": [], "total": 0})
def plays_page(filters: dict | None = None, order: str = "recent",
               limit: int = 50, offset: int = 0) -> dict:
    """Every play under the filters, one page of it, with the total."""
    where, args = _where(filters)
    clause = " AND ".join(where) or "1=1"
    order_sql = ORDERS.get(order, ORDERS["recent"])
    total = int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM wallet_plays WHERE {clause}",
        tuple(args), default=0) or 0)
    rows = [_shape(r) for r in engine.query(
        f"SELECT * FROM wallet_plays WHERE {clause} "
        f"ORDER BY {order_sql}, id DESC LIMIT ? OFFSET ?",
        (*args, max(1, int(limit)), max(0, int(offset)))) or []]
    pairs = {(r["chain"], r["wallet"]) for r in rows}
    verdicts = _verdicts(pairs)
    counts = _play_counts(pairs)
    names = _names({w for _, w in pairs})
    for r in rows:
        key = (r["chain"], r["wallet"])
        r["verdict"] = _verdict_view(verdicts.get(key))
        r["wallet_plays"] = counts.get(key)
        r["nickname"] = names.get(r["wallet"])
    return {"rows": rows, "total": total, "order": order,
            "orders": list(ORDERS), "limit": int(limit),
            "offset": int(offset), "sources": list(SOURCES),
            "roles": list(ROLES), "bases": list(BASES),
            "note": ("A play is why RayTrack found the wallet; the verdict "
                     "beside it is the wallet's own record. A blank P&L on "
                     "an early buy is unpriced, not zero.")}


def _play_counts(pairs) -> dict:
    """{(chain, wallet): distinct tokens it has plays on}, all plays."""
    by: dict = {}
    for ch, w in pairs:
        by.setdefault(ch, set()).add(w)
    out: dict = {}
    for ch, ws in by.items():
        ws = sorted(ws)
        for i in range(0, len(ws), 200):
            part = ws[i:i + 200]
            for r in engine.query(
                    f"SELECT wallet, COUNT(DISTINCT token) AS n FROM "
                    f"wallet_plays WHERE chain=? AND wallet IN "
                    f"({','.join('?' for _ in part)}) GROUP BY wallet",
                    (ch, *part)) or []:
                out[(ch, r["wallet"])] = int(r["n"] or 0)
    return out


@safe({"rows": [], "total": 0})
def repeat_traders(chain: str | None = None, min_plays: int = 2, *,
                   basis: str = "notable", source: str | None = None,
                   order: str = "plays", limit: int = 50,
                   offset: int = 0) -> dict:
    """Wallets with plays on `min_plays`+ DISTINCT tokens.

    Per wallet: how many plays, which tokens, the realised P&L summed over
    the plays that HAVE one (and how many did), the median return over the
    plays with a return, and its stored verdict -- the repeatability the
    page exists for, beside the record that says whether it is good.
    """
    b = basis if basis in BASES else "notable"
    where, args = _where({"chain": chain, "basis": b, "source": source})
    clause = " AND ".join(where) or "1=1"
    n = max(2, int(min_plays or 2))
    order_sql = REPEAT_ORDERS.get(order, REPEAT_ORDERS["plays"])
    group = (f"FROM wallet_plays WHERE {clause} GROUP BY chain, wallet "
             f"HAVING COUNT(DISTINCT token) >= ?")
    total = int(engine.scalar(f"SELECT COUNT(*) AS n FROM (SELECT 1 {group}) q",
                              (*args, n), default=0) or 0)
    rows = engine.query(
        "SELECT chain, wallet, COUNT(DISTINCT token) AS plays, "
        "SUM(realised_usd) AS realised_total, "
        "SUM(CASE WHEN realised_usd IS NOT NULL THEN 1 ELSE 0 END) "
        "AS priced_plays, "
        "SUM(invested_usd) AS invested_total, "
        "SUM(CASE WHEN strong=1 THEN 1 ELSE 0 END) AS strong_plays, "
        "SUM(CASE WHEN role='early_buyer' THEN 1 ELSE 0 END) AS early_plays, "
        "MIN(found_at) AS first_at, MAX(updated_at) AS last_at "
        f"{group} ORDER BY {order_sql}, wallet ASC LIMIT ? OFFSET ?",
        (*args, n, max(1, int(limit)), max(0, int(offset)))) or []
    pairs = [(r["chain"], r["wallet"]) for r in rows]
    detail = _plays_of(pairs, where, args)
    verdicts = _verdicts(pairs)
    names = _names({w for _, w in pairs})
    out = []
    for r in rows:
        key = (r["chain"], r["wallet"])
        ps = detail.get(key) or []
        rets = [p["return_pct"] for p in ps if p.get("return_pct") is not None]
        out.append({
            "chain": r["chain"], "wallet": r["wallet"],
            "nickname": names.get(r["wallet"]),
            "plays": int(r["plays"] or 0),
            "strong_plays": int(r["strong_plays"] or 0),
            "early_plays": int(r["early_plays"] or 0),
            # Summed over the plays with a realised figure only; None when
            # none had one -- an early buy's P&L is unknown, not $0.
            "realised_usd": (round(float(r["realised_total"]), 2)
                             if r.get("realised_total") is not None else None),
            "priced_plays": int(r["priced_plays"] or 0),
            "invested_usd": (round(float(r["invested_total"]), 2)
                             if r.get("invested_total") is not None else None),
            "median_return_pct": (round(statistics.median(rets), 1)
                                  if rets else None),
            "returns_measured": len(rets),
            "tokens": [{"token": p["token"], "symbol": p.get("symbol"),
                        "source": p["source"], "role": p["role"],
                        "rank": p.get("rank"),
                        "entry_rank": p.get("entry_rank"),
                        "realised_usd": p.get("realised_usd"),
                        "unrealised_usd": p.get("unrealised_usd"),
                        "total_usd": p.get("total_usd"),
                        "pnl_basis": p.get("pnl_basis"),
                        "return_pct": p.get("return_pct"),
                        "strong": bool(p.get("strong")),
                        "found_at": p.get("found_at")} for p in ps],
            "first_at": r.get("first_at"), "last_at": r.get("last_at"),
            "verdict": _verdict_view(verdicts.get(key)),
        })
    return {"rows": out, "total": total, "min_plays": n, "basis": b,
            "order": order, "orders": list(REPEAT_ORDERS),
            "limit": int(limit), "offset": int(offset),
            "note": ("Wallets found on two or more distinct plays. Realised "
                     "is summed over the plays that have a priced result, "
                     "and the median return over those with a return; an "
                     "early buy's P&L was never priced. The verdict is the "
                     "wallet's own record, not the plays.")}


def _plays_of(pairs: list, where: list, args: list) -> dict:
    """{(chain, wallet): [play, ...]} under the same filter, oldest first."""
    by: dict = {}
    for ch, w in pairs:
        by.setdefault(ch, []).append(w)
    out: dict = {}
    clause = " AND ".join(where) or "1=1"
    for ch, ws in by.items():
        for i in range(0, len(ws), 200):
            part = ws[i:i + 200]
            for r in engine.query(
                    f"SELECT chain, wallet, token, symbol, source, role, rank, "
                    f"entry_rank, realised_usd, unrealised_usd, total_usd, "
                    f"pnl_basis, return_pct, strong, found_at "
                    f"FROM wallet_plays WHERE {clause} AND chain=? AND wallet "
                    f"IN ({','.join('?' for _ in part)}) "
                    f"ORDER BY found_at ASC, id ASC",
                    (*args, ch, *part)) or []:
                out.setdefault((r["chain"], r["wallet"]), []).append(r)
    return out


# ----------------------------------------------------------------- export --

PLAY_COLUMNS = [
    ("chain", "chain"), ("wallet", "wallet"), ("nickname", "nickname"),
    ("token", "token"), ("symbol", "symbol"), ("source", "source"),
    ("role", "role"), ("rank", "rank_on_play"),
    ("entry_rank", "entry_rank_among_buyers"),
    ("entry_ts", "entry"), ("exit_ts", "exit"),
    ("avg_entry_usd", "avg_entry_usd"), ("avg_exit_usd", "avg_exit_usd"),
    ("entry_vs_low", "entry_vs_lowest_price_x"),
    ("exit_capture", "exit_pct_of_highest_price"),
    ("invested_usd", "position_size_usd"),
    # Three P&L columns, named for what each is: the rank's total, the
    # realised exits, the open bag at the walk's price. "pnl_usd" held the
    # realised figure alone and is renamed so it is not read as the total.
    ("total_usd", "total_pnl_usd_rank_basis"),
    ("realised_usd", "realised_pnl_usd"),
    ("unrealised_usd", "unrealised_pnl_usd_open_bag"),
    ("pnl_basis", "pnl_basis"),
    ("return_pct", "realised_return_pct"), ("hold_seconds", "hold_seconds"),
    ("still_holding", "still_holding"), ("consistency", "profitable_sales_pct"),
    ("trades", "trades"), ("confidence", "confidence"),
    ("pnl_state", "pnl_state"), ("strong", "strong_play"),
    ("wallet_plays", "wallet_plays_total"),
    ("evidence_state", "wallet_evidence"), ("trader_quality", "trader_quality"),
    ("signal_quality", "signal_quality"),
    ("data_confidence", "wallet_data_confidence"),
    ("follow_state", "follow"), ("concerns", "concerns"),
    ("run_id", "run_id"), ("found_at", "found_at"),
]

REPEAT_COLUMNS = [
    ("chain", "chain"), ("wallet", "wallet"), ("nickname", "nickname"),
    ("plays", "plays"), ("strong_plays", "strong_plays"),
    ("early_plays", "early_buys_of_winners"),
    ("tokens_text", "tokens"), ("realised_usd", "realised_usd_priced_plays"),
    ("priced_plays", "priced_plays"), ("invested_usd", "invested_usd"),
    ("median_return_pct", "median_return_pct"),
    ("returns_measured", "returns_measured"),
    ("evidence_state", "wallet_evidence"), ("trader_quality", "trader_quality"),
    ("signal_quality", "signal_quality"),
    ("data_confidence", "wallet_data_confidence"),
    ("follow_state", "follow"), ("concerns", "concerns"),
    ("first_at", "first_found"), ("last_at", "last_seen"),
]


def _flatten_verdict(row: dict) -> dict:
    v = row.get("verdict") or {}
    out = dict(row)
    for k in ("evidence_state", "trader_quality", "signal_quality",
              "data_confidence", "follow_state"):
        out[k] = v.get(k)
    c = v.get("concerns")
    out["concerns"] = ", ".join(c) if isinstance(c, list) and c else None
    return out


def export(view: str = "plays", filters: dict | None = None,
           order: str | None = None, fmt: str = "xlsx") -> tuple | None:
    """(body, media type, filename) for the WHOLE filtered set -- every
    matching row, not the visible page -- or None for an unknown format.
    Written by `wallet_export`'s own writers, so an unknown is an EMPTY
    cell, never a zero a spreadsheet would sum."""
    from services import wallet_export as _we
    f = dict(filters or {})
    if view == "repeat":
        got = repeat_traders(f.get("chain"), int(_num(f.get("min_plays")) or 2),
                             basis=f.get("basis") or "notable",
                             source=f.get("source"),
                             order=order or "plays", limit=EXPORT_MAX)
        rows = []
        for r in got.get("rows") or []:
            x = _flatten_verdict(r)
            x["tokens_text"] = ", ".join(
                (t.get("symbol") or t["token"][:8]) for t in r["tokens"])
            rows.append(x)
        columns, sheet, name = REPEAT_COLUMNS, "Repeat traders", "repeat-traders"
    else:
        got = plays_page(f, order or "recent", limit=EXPORT_MAX)
        rows = [_flatten_verdict(r) for r in got.get("rows") or []]
        columns, sheet, name = PLAY_COLUMNS, "Plays", "plays"
    total = int(got.get("total") or 0)
    meta = {"view": view, "total_matching": total, "count": len(rows),
            "truncated": len(rows) < total,
            **{k: v for k, v in f.items() if v not in (None, "")},
            "order": order, "exported_at": _now()}
    if fmt == "xlsx":
        if not _we._xlsx_ready():
            return None
        return (_we._xlsx(rows, columns, sheet, about=_we._about(meta)),
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet", f"top-traders-from-{name}.xlsx")
    if fmt == "csv":
        return (_we._csv(rows, columns), "text/csv",
                f"top-traders-from-{name}.csv")
    return None


# --------------------------------------------------------------- backfill --

def _obs_row(o: dict) -> dict:
    """A TOP_TRADERS sighting's evidence as a play row (what adopt wrote
    before plays existed). Entry/exit quality was never recorded on those:
    left None, never estimated."""
    ev = engine.decode(o.get("evidence")) or {}
    return {"wallet": o["wallet"], "rank": ev.get("rank"),
            "realised_usd": ev.get("realised_usd"),
            "return_pct": ev.get("return_pct"),
            "invested_usd": ev.get("invested_usd"),
            "hold_seconds": ev.get("hold_seconds"),
            "still_holding": ev.get("still_holding"),
            "trades": ev.get("trades"), "confidence": o.get("confidence"),
            "priced_share": ev.get("priced_share"),
            "run_id": ev.get("run_id")}


def backfill_once() -> int:
    """Fill `wallet_plays` ONCE from what was recorded before it existed:
    every /toptraders sighting (its evidence), every finished /toptraders
    run's stored rows (fuller: entry and exit prices too), and every
    winner's launch-read early buyers. Oldest first, through the one
    writer, so a re-walked token ends on its newest reading. Idempotent:
    the writer upserts, and a schema_meta stamp makes it a no-op after the
    first complete pass. Returns the rows written."""
    from data import plays as P
    from services import top_traders as TT
    # One primary-key read per ten-minute pass once done; no in-process
    # flag, which would outlive a store swapped under it.
    if P.backfilled():
        return 0
    n = 0
    # 1. Sightings, grouped per (chain, token, run) so each run is one write.
    groups: dict = {}
    for o in engine.query(
            "SELECT chain, wallet, token, symbol, observed_at, confidence, "
            "evidence FROM wallet_observations WHERE source=? AND token IS "
            "NOT NULL ORDER BY observed_at ASC, id ASC",
            (P.TOP_TRADERS,)) or []:
        row = _obs_row(o)
        row["strong"], why = TT.strong_of(row)
        row["evidence"] = {"strong_why": why, "from": "sighting"}
        key = (o["chain"], o["token"], row.get("run_id"))
        g = groups.setdefault(key, {"rows": [], "symbol": o.get("symbol"),
                                    "at": o.get("observed_at")})
        g["rows"].append(row)
    for (ch, tok, run_id), g in groups.items():
        n += P.record(ch, tok, P.TOP_TRADERS, g["rows"], role=P.TRADER,
                      symbol=g["symbol"], run_id=run_id, now=g["at"])
    # 2. The runs' own stored rows, which hold the prices the sightings did
    #    not.
    for run in engine.query(
            "SELECT id FROM discovery_runs WHERE source=? AND status='done' "
            "ORDER BY id ASC", (TT.RUN_SOURCE,)) or []:
        r = engine.one("SELECT id, chain, token, symbol, stages, "
                       "finished_at, started_at FROM discovery_runs "
                       "WHERE id=?", (run["id"],)) or {}
        tt = (engine.decode(r.get("stages")) or {}).get("top_traders") or {}
        rows = []
        for x in tt.get("rows") or []:
            x = dict(x)
            if "strong" not in x:
                x["strong"], x["strong_why"] = TT.strong_of(x)
            rows.append(TT._play_of(x, tt.get("coverage")))
        if rows and r.get("token"):
            n += P.record(chain_for(r["token"], r.get("chain")), r["token"],
                          P.TOP_TRADERS, rows, role=P.TRADER,
                          symbol=r.get("symbol"), run_id=r["id"],
                          now=r.get("finished_at") or r.get("started_at"))
    # 3. Winners' first buyers -- the launch read only ('helius'); stored-
    #    trade buyers are the bot's own view, not a token's first buyers.
    wb: dict = {}
    for b in engine.query(
            "SELECT b.chain, b.token, b.wallet, b.buy_rank, b.buy_ts, "
            "b.found_at, w.symbol, w.milestone FROM winner_buyers b "
            "LEFT JOIN token_watches w ON w.chain=b.chain AND w.token=b.token "
            "WHERE b.source='helius' ORDER BY b.found_at ASC, b.id ASC") or []:
        g = wb.setdefault((b["chain"], b["token"]),
                          {"rows": [], "symbol": b.get("symbol"),
                           "at": b.get("found_at")})
        g["rows"].append({
            "wallet": b["wallet"], "rank": b.get("buy_rank"),
            "entry_rank": b.get("buy_rank"), "entry_ts": b.get("buy_ts"),
            "confidence": "entry_only",
            "evidence": {k: v for k, v in {
                "milestone": b.get("milestone"),
                "basis": "the launch read (helius)"}.items() if v}})
    for (ch, tok), g in wb.items():
        n += P.record(ch, tok, P.WINNER_EXCAVATION, g["rows"],
                      role=P.EARLY_BUYER, symbol=g["symbol"], now=g["at"])
    P.mark_backfilled(str(_now()))
    return n

"""What became of every tracked wallet's buy.

Reported with a tracked buy of $HeeHaw at a $338k entry that went ~12x:
"if hit like 12-13x but the bot didn't alert about it being 2-3x up even or
the wallet position if wallet sold any, or it took profits, or transferred
or anything like that, implement all these then also make a database of
its performance over time". Nothing followed a tracked buy after its card:
`buy_forward_returns` is written 27h after the buy and stops at 24h, the
milestone sender had no caller, and a wallet on a group's personal list
never had its tokens sampled at all.

Four passes, each store-only except the sampling, run by `run()` on the
follow-up worker's clock (about once a minute):

  entries_pass   trades and transfers-out of TRACKED Solana wallets past a
                 durable cursor -> one `tracked_entry_outcomes` row per
                 ENTRY (the first buy into an empty bag; later buys add to
                 it; a buy after an exit is a new row). Quantities from the
                 ledger's replay, realised money from `wallet_ledger` --
                 THE one place trades become money. Nothing here does P&L
                 arithmetic of its own.
  (sampling)     `watch_passes.entry_snapshot_pass`: the tokens of those
                 entries, through GeckoTerminal's batch (the budget is
                 documented there and on /health).
  sample_pass    stored snapshots newer than each entry's last reading ->
                 price now, the multiple (a PRICE ratio against the wallet's
                 own fill -- never a cap against an FDV), the sampled peak,
                 and the rungs crossed with when.
  multiples_pass a reply to the buy card, in each room that got it, when an
                 entry crosses a rung higher than any that room was told.

EVM tracked wallets are save-only (nothing streams their trades), so this
is Solana only, and says so rather than producing rows of blanks.
"""
from __future__ import annotations

import asyncio
import time

import personal
from data import cursors, engine, entry_outcomes as EO
from data import tracked_alerts as TA

CHAIN = "solana"

#: The rungs, as multiples of the wallet's own entry price. 3x is here
#: because the report asked for it by name ("2-3x up"), which the watch
#: ladder (`universe.MILESTONES`: 2/5/10/20, per TOKEN) never had -- and
#: that ladder drives `token_watches` status, so it is not changed for this.
RUNGS = (2, 3, 5, 10, 20, 50, 100)

#: The cursors, like `forward_returns.JOB`: one per source table, each on
#: the row id, so a redelivered or backfilled row is read once.
JOB_TRADES = "outcomes:trades"
JOB_TRANSFERS = "outcomes:transfers"

#: Rows read per pass from each table, and (wallet, token) pairs rebuilt.
#: A history backfill can hand one wallet thousands of trades at once; the
#: pair cap stops the cursor at that row and the next pass carries on.
TRADES_PER_PASS = 2000
TRANSFERS_PER_PASS = 2000
PAIRS_PER_PASS = 100

DAY = 86400

#: A position opened longer ago than this gets no NEW row. Backfilled
#: history reaches months back; a row for every old round trip would be
#: sampled for nothing (no snapshot exists that far back) and announce
#: nothing. A row that already exists is always kept up to date.
ENTRY_WINDOW = 30 * DAY

#: Where the cursors start the FIRST time the job runs (no stored row).
#: Reviewed: they started at id 0 with no age filter in the read, so the
#: first pass after the deploy walked ~350k rows of mostly backfilled
#: history 2000 a minute, and a tracked buy made an hour after the deploy
#: had no entry row -- nothing sampled its token, its 3x was never seen --
#: for hours. A buy older than this at the first run gets no row then; a
#: rung reply needs a `tracked_alerts` card, which nothing before this
#: release has, so none of those could have been announced anyway, and its
#: entry is rebuilt (from its whole history) the next time the wallet
#: trades or moves that token.
SEED_WINDOW = DAY

#: A wallet whose rebuild failed holds both cursors below its first row
#: for at most this many passes, then lets them go and says so on /health:
#: a failure that repeats every time must not stall every other wallet.
HOLD_PASSES = 10

#: How long after a closed entry's exit a card can still be one of its own
#: (the webhook and the card build lag the chain by seconds). See
#: `_cycle_end`.
CARD_LAG = 120

#: Entries are sampled and announced for this long after the buy...
SAMPLE_MAX_AGE = 14 * DAY

#: ...and for this long after the wallet EXITED. The room that got the buy
#: card bought on it; the wallet selling at 1.5x does not stop the token
#: running to 12x, and that is the reported case seen from the room.
FOLLOW_AFTER_EXIT = 48 * 3600

#: Followed entries read per pass, youngest first.
FOLLOWED_LIMIT = 2000

#: Telegram replies per pass, at most. A pass that hits it leaves the rest
#: for the next minute rather than bursting a room.
SENDS_PER_PASS = 20

#: An entry whose rooms were all handled at its current rung is not looked
#: at again until it crosses a higher one, or this long has passed (a room
#: whose buy card was recorded after the first look).
RECHECK = 15 * 60

#: Said on the card's market line when the index gave an FDV, not a cap.
FDV_NOTE = "an FDV reading: the index gave no market cap"

#: What the sampling spends, said on /health (`health()["budget"]`).
BUDGET = ("GeckoTerminal tokens/multi only (30 tokens a call, never a "
          "per-token DexScreener call): at most 60 tokens = 2 calls a pass, "
          "about one pass a minute (~2,900 calls/day ceiling). A token is "
          "asked every 5 min while an entry in it is under 72h old, every "
          "30 min after, and not at all when any writer stored a snapshot "
          "that recently.")

_STATE: dict = {"last_pass_ts": None, "followed": None, "open_entries": None,
                "entries": None, "sampling": None, "rows_sampled": 0,
                "multiples_sent": 0, "multiples_failed": 0,
                "multiples_suppressed": 0, "last_multiples": None,
                "last_error": None, "last_error_at": None}

#: {entry id: (top rung handled, when)} -- see RECHECK. In-process only: a
#: restart costs one tracked_alerts read per candidate, never a resend
#: (the claim is the lock).
_announced: dict = {}

#: {wallet: consecutive passes its failed rebuild held the cursors}. See
#: HOLD_PASSES. In-process: a restart gives a stuck wallet a fresh count.
_held: dict = {}


def _now() -> int:
    return int(time.time())


def _num(v) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def health() -> dict:
    """/health `state.tracked_outcomes`: the last pass, the counts, what
    the sampling may spend. Counts from the last pass -- no store read."""
    return {**_STATE, "budget": BUDGET}


def _fail(where: str, e: Exception) -> str:
    msg = f"{where}: {type(e).__name__}: {str(e)[:120]}"
    _STATE["last_error"], _STATE["last_error_at"] = msg, _now()
    return msg


# --------------------------------------------------------------- entries --

def _cash_like(token: str, symbol) -> bool:
    """A swap INTO a stablecoin or wrapped SOL is cash, not a position --
    it can never 2x, and a row for it would be sampled for ever."""
    from services import wallet_ledger as WL
    return (token in WL.CASH_MINTS
            or str(symbol or "").upper() in WL.CASH_SYMBOLS)


def _cycles(events: list) -> list[dict]:
    """The ledger's replay of one token cut into round trips: a cycle opens
    at a buy into an empty bag and closes at the sell or transfer after
    which the ledger's own `Position.is_open` is false -- the same dust
    rule `wallet_ledger.closed_positions` uses, so the two cannot disagree
    about when a position ended. `before` is the position as it stood just
    before the cycle, so every money figure is a difference of two ledger
    states, never a sum done here."""
    out, cur, prev = [], None, None
    for e in events or []:
        side = e.get("side")
        if side == "buy":
            if cur is None:
                cur = {"before": prev, "events": [], "closed_by": None,
                       "closed_ts": None}
            cur["events"].append(e)
        elif cur is not None:
            cur["events"].append(e)
            pos = e.get("position")
            if pos is not None and not pos.is_open:
                cur["closed_by"], cur["closed_ts"] = side, e.get("ts")
                out.append(cur)
                cur = None
        prev = e.get("position")
    if cur is not None:
        out.append(cur)
    return out


def _delta(cyc: dict, attr: str) -> float:
    after = cyc["events"][-1].get("position")
    before = cyc.get("before")
    a = float(getattr(after, attr, 0) or 0) if after is not None else 0.0
    b = float(getattr(before, attr, 0) or 0) if before is not None else 0.0
    return a - b


def _entry_market(token: str, trade: dict, entry_ts: int, price,
                  memo: dict) -> tuple:
    """(entry cap, its basis, why unknown) -- `forward_returns.entry_context`
    when the fill is priced: the trade's recorded reading if taken near the
    buy, else the nearest snapshot within 15 minutes scaled to the fill.
    Never the cap at some later moment."""
    if price:
        from services import forward_returns
        ctx = forward_returns.entry_context(CHAIN, {
            "ts": entry_ts, "price_usd": price, "token": token,
            "mcap_usd": trade.get("mcap_usd"), "liq_usd": trade.get("liq_usd"),
            "market_ts": trade.get("market_ts"),
            "market_basis": trade.get("market_basis")}, memo=memo)
        return (ctx.get("entry_mcap_usd"), ctx.get("entry_market_basis"),
                (ctx.get("unknown") or {}).get("entry_mcap"))
    if trade.get("mcap_usd") is not None and (
            trade.get("market_ts") is None
            or abs(int(trade["market_ts"]) - entry_ts) <= 15 * 60):
        return (float(trade["mcap_usd"]),
                f"recorded at the buy ({trade.get('market_basis') or 'trade'})",
                None)
    return None, None, "no cap recorded at the buy and the fill was not priced"


def _entry_row(token: str, symbol, cyc: dict, known: list, now: int,
               memo: dict) -> dict | None:
    """One cycle as a `tracked_entry_outcomes` row, or None (a round trip
    opened before ENTRY_WINDOW that has no row yet).

    THE ROW KEEPS ITS IDENTITY. A history read after tracking began can
    find older buys of a bag the wallet already held, which moves the
    cycle's first buy earlier; the row the rooms were told about (its
    `entry_tx`) stays the entry rather than a second row appearing beside
    an orphan."""
    evs = cyc["events"]
    buys = [e for e in evs if e.get("side") == "buy"]
    sells = [e for e in evs if e.get("side") == "sell"]
    moves = [e for e in evs if e.get("side") == "transfer_out"]
    txs = {(e.get("trade") or {}).get("tx_hash"): e for e in buys}
    ident = next((k for k in sorted(known, key=lambda k: k.get("entry_ts") or 0)
                  if k.get("entry_tx") in txs), None)
    first = txs[ident["entry_tx"]] if ident else buys[0]
    tr = first.get("trade") or {}
    entry_tx = str(tr.get("tx_hash") or "")
    entry_ts = int(first.get("ts") or tr.get("ts") or 0)
    if not entry_tx or (ident is None and entry_ts < now - ENTRY_WINDOW):
        return None
    price = _num(tr.get("price_usd")) or _num(first.get("price_usd"))
    unknown = dict((ident or {}).get("unknown") or {})

    row = {"chain": CHAIN, "wallet": None, "token": token,
           "entry_tx": entry_tx, "entry_ts": entry_ts, "symbol": symbol,
           "entry_price_usd": price, "buys": len(buys)}
    if ident is None or ident.get("entry_mcap_usd") is None:
        mc, basis, why = _entry_market(token, tr, entry_ts, price, memo)
        row["entry_mcap_usd"], row["entry_market_basis"] = mc, basis
        if mc is None:
            unknown["entry_mcap"] = why
        else:
            unknown.pop("entry_mcap", None)
    if not price:
        unknown["multiple"] = ("the entry was not priced, so no multiple is "
                               "claimed")

    bought = _delta(cyc, "bought_qty")
    row["qty_bought"] = round(bought, 9) if bought > 0 else None
    priced_buys = int(round(_delta(cyc, "priced_buys")))
    row["cost_usd"] = (round(_delta(cyc, "invested_usd"), 6)
                       if priced_buys > 0 else None)
    if priced_buys <= 0:
        unknown["cost"] = "no buy in this position carried a price"
    elif priced_buys < len(buys):
        unknown["cost"] = (f"{len(buys) - priced_buys} of {len(buys)} buys "
                           f"could not be priced -- cost is the priced part")
    else:
        unknown.pop("cost", None)

    # Quantities that LEFT the bag (before - after), so an over-sell from
    # history the ledger never saw cannot push a share past 100%.
    sold = sum(max(0.0, (e.get("qty_before") or 0) - (e.get("qty_after") or 0))
               for e in sells)
    moved = sum(max(0.0, (e.get("qty_before") or 0) - (e.get("qty_after") or 0))
                for e in moves)
    row["qty_sold"] = round(sold, 9)
    row["qty_transferred_out"] = round(moved, 9)
    # A QUANTITY ratio (services.md): what share of the tokens bought were
    # sold. Not dollars, which a price move would make a different number.
    row["sold_share"] = (round(min(1.0, sold / bought), 4)
                         if bought > 0 else None)

    # Realised: the ledger's own `realised_here`, per sell. A sell from a
    # bag of unknown cost realises UNKNOWN, never 0 -- with no known sell
    # the row stays NULL; with some unknown, the figure covers the priced
    # sells and says so (the ledger's per-token book reads the same way).
    if sells:
        got = [e.get("realised_here") for e in sells]
        known_r = [v for v in got if v is not None]
        row["realised_usd"] = round(sum(known_r), 6) if known_r else None
        if not known_r:
            unknown["realised"] = ("no sell in this position realised a known "
                                   "figure (unpriced sell or unknown cost)")
        elif len(known_r) < len(got):
            unknown["realised"] = (f"{len(got) - len(known_r)} of {len(got)} "
                                   f"sells could not be valued -- realised "
                                   f"covers the priced ones only")
        else:
            unknown.pop("realised", None)
        row["first_sell_ts"] = int(sells[0].get("ts") or 0) or None

    if cyc.get("closed_by") == "sell":
        state = EO.EXITED
    elif cyc.get("closed_by") == "transfer_out":
        state = EO.TRANSFERRED
    elif sells or moves:
        state = EO.TRIMMED
    else:
        state = EO.HOLDING
    row["state"] = state
    if state in (EO.EXITED, EO.TRANSFERRED):
        row["exited_at"] = int(cyc.get("closed_ts") or 0) or None
    if state == EO.EXITED and price:
        # The cycle's average PRICED sell price over the entry fill: a
        # price ratio from the ledger's own running proceeds and quantity.
        sq = _delta(cyc, "sold_qty_priced")
        if sq > 0:
            row["exit_multiple"] = round(
                (_delta(cyc, "proceeds_usd") / sq) / price, 4)
    row["unknown"] = unknown
    return row


def _rebuild(wallet: str, tokens: list, now: int, memo: dict,
             out: dict) -> bool:
    """Every entry of `wallet` in `tokens`, from the ledger. False when a
    read or a write failed, so the caller keeps this wallet's rows ahead
    of its cursors (see HOLD_PASSES).

    The ledger is handed only these tokens' trades (`prefetch`, the same
    three reads `wallet_ledger.ledgers` makes for a batch): its arithmetic
    is per token, so the books are exactly what the whole-wallet ledger
    would say about them, for a fraction of the read."""
    from services import wallet_ledger as WL
    toks = sorted(set(t for t in tokens if t))
    if not toks:
        return True
    marks = ",".join("?" for _ in toks)
    trades = engine.query(
        f"SELECT {WL._TRADE_COLS} FROM trades WHERE chain=? AND wallet=? "
        f"AND token IN ({marks}) ORDER BY ts ASC, id ASC",
        (CHAIN, wallet, *toks)) or []
    sent = WL.transfers_out(CHAIN, [wallet])
    if sent is None:
        # A failed transfer read is not "no transfers": a bag sent away
        # would read as still held.
        out["failed"] += 1
        return False
    syms = WL.symbols(CHAIN, toks) or {}
    book = WL.ledger(CHAIN, wallet, prefetch={
        "trades": {wallet: trades}, "truncated": {wallet: False},
        "truncated_after_ts": {wallet: None}, "market": {},
        "symbols": syms, "transfers": sent})
    if not book or book.get("books") is None:
        out["failed"] += 1
        return False
    got = EO.for_wallets(CHAIN, [wallet], limit_each=1000)
    if got is None:
        # Not "no entries yet": read as that, a backfilled older buy would
        # re-key the row the rooms were told about into a second row.
        out["failed"] += 1
        return False
    known_all = got.get(wallet) or []
    ok = True
    for token in toks:
        b = (book.get("books") or {}).get(token)
        if not b or _cash_like(token, b.get("symbol")):
            continue
        known = [k for k in known_all if k.get("token") == token]
        for cyc in _cycles(b.get("events") or []):
            row = _entry_row(token, b.get("symbol"), cyc, known, now, memo)
            if row is None:
                out["skipped_old"] += 1
                continue
            row["wallet"] = wallet
            exists = any(k.get("entry_tx") == row["entry_tx"] for k in known)
            if EO.upsert(row, now=now) is not None:
                out["updated" if exists else "opened"] += 1
            else:
                ok = False
    if not ok:
        out["failed"] += 1
    return ok


def _start(job: str, table: str, t: int) -> int:
    """Where a cursor resumes: its stored id, or -- the first time the job
    runs -- just before the first row of the last SEED_WINDOW (see there),
    stored at once so the next pass resumes rather than re-seeds."""
    got = cursors.cursor(job) or {}
    if got.get("job"):
        return int(got.get("cursor_id") or 0)
    row = engine.one(f"SELECT MIN(id) AS lo FROM {table} WHERE chain=? "
                     "AND ts >= ?", (CHAIN, t - SEED_WINDOW)) or {}
    if row.get("lo") is not None:
        seed = int(row["lo"]) - 1
    else:
        # Nothing that recent: start at the head, so the first new row is
        # the first one read.
        seed = int((engine.one(f"SELECT MAX(id) AS hi FROM {table}")
                    or {}).get("hi") or 0)
    if seed > 0:
        cursors.advance(job, ts=seed, row_id=seed)
    return seed


def _read(table: str, cols: str, where: str, lo: int, cutoff: int,
          limit: int) -> tuple[list, int]:
    """(rows past `lo` young enough to open an entry, the highest id this
    read covers). The age filter is in the SQL so a stretch of backfilled
    history cannot fill the LIMIT with rows `take()` would drop (reviewed:
    the first pass after the deploy read 2000 rows of old history a
    minute). A short read covered everything up to the head as it stood
    when the read began, so the cursor may jump there; a full one covers
    only up to its last row."""
    hi = int((engine.one(f"SELECT MAX(id) AS hi FROM {table}") or {}).get("hi")
             or 0)
    if hi <= lo:
        return [], lo
    rows = engine.query(
        f"SELECT {cols} FROM {table} WHERE id > ? AND id <= ? AND chain=? "
        f"AND {where} ORDER BY id LIMIT ?",
        (lo, hi, CHAIN, cutoff, int(limit))) or []
    if len(rows) >= int(limit):
        hi = int(rows[-1]["id"])
    return rows, hi


def entries_pass(*, now: int | None = None, limit: int = TRADES_PER_PASS,
                 pairs_cap: int = PAIRS_PER_PASS) -> dict:
    """Bring every touched tracked entry up to date. Store only.

    Reads trades and `transfer_out` rows past their cursors, keeps the
    (wallet, token) pairs of wallets tracked NOW (`personal`), and rebuilds
    each pair's entries from its whole history through the ledger -- so a
    redelivered webhook, an out-of-order trade or a backfilled older buy
    lands on the same rows with the same numbers. Cursors advance only past
    what was read AND rebuilt: a wallet whose rebuild failed keeps both
    cursors below its first row read (for up to HOLD_PASSES passes), and an
    exception leaves them where they were."""
    t = int(now or _now())
    out = {"trades": 0, "transfers": 0, "pairs": 0, "opened": 0,
           "updated": 0, "skipped_old": 0, "failed": 0, "held": 0,
           "error": None}
    try:
        tracked = set(personal.tracked_addresses(CHAIN) or ())
        cutoff = t - ENTRY_WINDOW
        pairs: dict = {}
        count = [0]
        first: dict = {"t": {}, "x": {}}

        def take(wallet, token, rid, src) -> bool:
            """False when this row would exceed the pair cap."""
            if wallet not in tracked or not token:
                return True
            got = pairs.setdefault(wallet, set())
            if token not in got:
                if count[0] >= int(pairs_cap):
                    return False
                got.add(token)
                count[0] += 1
            # Rows come in id order: the first one kept is the wallet's
            # lowest, which is where a failed rebuild holds the cursor.
            first[src].setdefault(wallet, int(rid))
            return True

        tc = _start(JOB_TRADES, "trades", t)
        rows, end_t = _read("trades", "id, wallet, token, ts", "ts >= ?",
                            tc, cutoff, limit)
        for r in rows:
            if not take(r["wallet"], r["token"], r["id"], "t"):
                end_t = int(r["id"]) - 1
                break
            out["trades"] += 1
        xc = _start(JOB_TRANSFERS, "token_transfers", t)
        rows, end_x = _read(
            "token_transfers", "id, from_address, token, ts",
            "kind='transfer_out' AND (ts IS NULL OR ts >= ?)", xc, cutoff,
            limit)
        for r in rows:
            if not take(r["from_address"], r["token"], r["id"], "x"):
                end_x = int(r["id"]) - 1
                break
            out["transfers"] += 1
        out["pairs"] = count[0]
        memo: dict = {}
        for wallet, toks in pairs.items():
            if _rebuild(wallet, list(toks), t, memo, out):
                _held.pop(wallet, None)
                continue
            # Reviewed: the cursors moved past a wallet whose rebuild had
            # failed, so its buy got no entry row until it traded that
            # token AGAIN -- a bag held to 10x was never followed. Holding
            # re-reads the rows next pass; the rebuild is idempotent.
            _held[wallet] = _held.get(wallet, 0) + 1
            if _held[wallet] > HOLD_PASSES:
                _held.pop(wallet, None)
                _STATE["last_error"] = (
                    f"entries: gave up on {wallet[:8]}... after {HOLD_PASSES} "
                    "failed rebuilds; its entries wait for its next trade")
                _STATE["last_error_at"] = _now()
                continue
            out["held"] += 1
            if wallet in first["t"]:
                end_t = min(end_t, first["t"][wallet] - 1)
            if wallet in first["x"]:
                end_x = min(end_x, first["x"][wallet] - 1)
        if len(_held) > 5000:
            _held.clear()
        if end_t > tc:
            cursors.advance(JOB_TRADES, ts=end_t, row_id=end_t)
        if end_x > xc:
            cursors.advance(JOB_TRANSFERS, ts=end_x, row_id=end_x)
    except Exception as e:                                   # noqa: BLE001
        out["error"] = _fail("entries", e)
    return out


# --------------------------------------------------------------- samples --

def followed(now: int | None = None) -> list[dict]:
    """The entries the sampling and the replies work on (see
    SAMPLE_MAX_AGE and FOLLOW_AFTER_EXIT)."""
    t = int(now or _now())
    return EO.followed(FOLLOWED_LIMIT, since=t - SAMPLE_MAX_AGE,
                       closed_since=t - FOLLOW_AFTER_EXIT) or []


def _rung_of(key) -> int | None:
    try:
        return int(str(key).rstrip("x"))
    except (TypeError, ValueError):
        return None


def _fold(r: dict, new: list) -> dict:
    """One entry plus the snapshots newer than its last reading."""
    entry = _num(r.get("entry_price_usd"))
    last = new[-1]
    unknown = dict(r.get("unknown") or {})
    upd = {k: r.get(k) for k in ("chain", "wallet", "token", "entry_tx",
                                 "entry_ts", "state")}
    upd["samples"] = int(r.get("samples") or 0) + len(new)
    upd["last_price_usd"] = float(last["price_usd"])
    upd["last_price_ts"] = int(last["ts"])
    if last.get("mcap_usd") is not None:
        upd["last_mcap_usd"] = float(last["mcap_usd"])
        if last.get("measure") == "fdv":
            unknown["last_mcap"] = FDV_NOTE
        else:
            unknown.pop("last_mcap", None)
    else:
        # The newer reading had no cap: the stored one is from an older
        # reading, and the card must not print it beside this price.
        unknown["last_mcap"] = "the last reading carried no market cap"
    best = max(new, key=lambda s: float(s["price_usd"]))
    if float(best["price_usd"]) > (_num(r.get("peak_price_usd")) or 0.0):
        upd["peak_price_usd"] = float(best["price_usd"])
        upd["peak_mcap_usd"] = _num(best.get("mcap_usd"))
        upd["peak_ts"] = int(best["ts"])
        if entry:
            upd["peak_multiple"] = round(float(best["price_usd"]) / entry, 4)
    if entry:
        upd["multiple_now"] = round(float(last["price_usd"]) / entry, 4)
        ms = dict(r.get("milestones") or {})
        for s in new:
            m = float(s["price_usd"]) / entry
            for rung in RUNGS:
                k = f"{rung}x"
                # The FIRST sample at or past the rung. A spike between two
                # samples was never seen, and is not claimed.
                if m >= rung and k not in ms:
                    ms[k] = int(s["ts"])
        if ms:
            upd["milestones"] = ms
            tops = [x for x in (_rung_of(k) for k in ms) if x]
            upd["milestone_top"] = float(max(tops)) if tops else None
        unknown.pop("multiple", None)
    else:
        unknown["multiple"] = ("the entry was not priced, so no multiple is "
                               "claimed")
    upd["unknown"] = unknown
    return upd


def sample_pass(rows: list | None = None, *, now: int | None = None) -> dict:
    """Fold stored snapshots into each followed entry. Store only.

    One batched read finds which tokens have anything newer than their
    entries' last readings; each of those is then one indexed range read
    shared by every entry in it."""
    from data import repo
    t = int(now or _now())
    out = {"rows": 0, "tokens": 0, "sampled": 0, "error": None}
    try:
        rows = followed(t) if rows is None else rows
        out["rows"] = len(rows)
        by_tok: dict = {}
        for r in rows:
            by_tok.setdefault((r.get("chain") or CHAIN, r["token"]), []).append(r)
        latest = repo.latest_snapshots(list(by_tok)) or {}
        for (ch, tok), group in by_tok.items():
            newest = int((latest.get((ch, tok)) or {}).get("ts") or 0)
            lo = min(int(r.get("last_price_ts") or r.get("entry_ts") or 0)
                     for r in group)
            if newest <= lo:
                continue
            snaps = engine.query(
                "SELECT ts, price_usd, mcap_usd, measure FROM "
                "token_performance_snapshots WHERE chain=? AND token=? "
                "AND ts > ? AND price_usd IS NOT NULL AND price_usd > 0 "
                "ORDER BY ts, id", (ch, tok, lo)) or []
            out["tokens"] += 1
            for r in group:
                since = int(r.get("last_price_ts") or r.get("entry_ts") or 0)
                new = [s for s in snaps if int(s["ts"]) > since]
                if not new:
                    continue
                if EO.upsert(_fold(r, new), now=t) is not None:
                    out["sampled"] += 1
    except Exception as e:                                   # noqa: BLE001
        out["error"] = _fail("samples", e)
    return out


# ------------------------------------------------------------- multiples --

def _claimed(r: dict) -> dict:
    """{chat_id: highest rung already claimed} for this entry, from the
    `multiple` rows themselves -- sent, failed or suppressed alike, so a
    refused reply is not retried into a loop and a lower rung is never
    sent after a higher one."""
    prefix = f"multiple:{r['token']}:{r['wallet']}:{r['entry_tx']}:"
    got: dict = {}
    for a in TA.feed(chain=r.get("chain") or CHAIN, wallet=r["wallet"],
                     token=r["token"], kinds=["multiple"],
                     since=int(r.get("entry_ts") or 0), limit=500) or []:
        ev = str(a.get("event_id") or "")
        if not ev.startswith(prefix):
            continue
        rung = _rung_of(ev[len(prefix):])
        if rung:
            chat = int(a["chat_id"])
            got[chat] = max(got.get(chat, 0), rung)
    return got


def _who(wallet: str, rcp: dict | None) -> str | None:
    """The room's own name for the wallet, else its nickname, else None
    (the card then shows the short address)."""
    if rcp and rcp.get("name"):
        return rcp["name"]
    try:
        from data import nicknames
        return (nicknames.many([wallet]) or {}).get(wallet)
    except Exception:                                        # noqa: BLE001
        return None


def payload(r: dict, rung: int, who: str | None,
            dashboard_url: str | None = None) -> dict:
    """What `render.tracked_multiple` needs from one entry row."""
    unknown = r.get("unknown") or {}
    bought = _num(r.get("qty_bought"))
    moved = _num(r.get("qty_transferred_out"))
    cap_note = unknown.get("last_mcap")
    return {"chain": r.get("chain") or CHAIN, "token": r["token"],
            "wallet": r["wallet"], "symbol": r.get("symbol"), "rung": rung,
            "who": who, "entry_mcap": _num(r.get("entry_mcap_usd")),
            "now_mcap": (_num(r.get("last_mcap_usd"))
                         if cap_note in (None, FDV_NOTE) else None),
            "now_is_fdv": cap_note == FDV_NOTE,
            "multiple_now": _num(r.get("multiple_now")),
            "peak_multiple": _num(r.get("peak_multiple")),
            "state": r.get("state"), "sold_share": _num(r.get("sold_share")),
            "moved_share": (round(min(1.0, moved / bought), 4)
                            if bought and moved else None),
            "realised_usd": _num(r.get("realised_usd")),
            "realised_partial": "realised" in unknown,
            "exit_multiple": _num(r.get("exit_multiple")),
            "entry_tx": r.get("entry_tx"), "dashboard_url": dashboard_url}


def _dashboard_url(wallet: str, token: str) -> str | None:
    try:
        import config
        base = (getattr(config, "PUBLIC_URL", "") or "").rstrip("/")
    except Exception:                                        # noqa: BLE001
        base = ""
    return (f"{base}/admin/tracked-alerts?chain={CHAIN}&wallet={wallet}"
            f"&token={token}") if base else None


def _cycle_end(r: dict) -> tuple[bool, int | None]:
    """(read ok, the last moment a card can belong to this entry).

    None while the entry is open: every entry card since its first buy is
    this cycle's (a buy after an exit is a NEW entry, so an open one is
    always the newest). A closed one ends at its exit plus CARD_LAG, and
    never reaches the wallet's next entry in this token -- that one's
    cards are its own (reviewed: a closed entry's 10x was threaded under
    the next entry's buy card). (False, None) when the next entry could
    not be read: a failed read must not decide which card a reply is
    threaded under."""
    if r.get("state") not in (EO.EXITED, EO.TRANSFERRED) or not r.get(
            "exited_at"):
        return True, None
    end = int(r["exited_at"]) + CARD_LAG
    nxt = EO.next_entry_ts(r.get("chain") or CHAIN, r["wallet"], r["token"],
                           int(r.get("entry_ts") or 0))
    if nxt is None:
        return False, None
    if nxt:
        end = min(end, int(nxt) - 1)
    return True, end


def _room_rung(milestones: dict, first_at) -> int:
    """The highest rung a room can be told about: one first SAMPLED at or
    after the room's first card for this entry.

    Reviewed: the rungs are the entry's whole history -- folded from its
    first fill, including snapshots stored before this release -- while a
    room qualifies by ANY entry card since the entry (a later add, a DCA, a
    confluence). A room whose first card came at 6x was told "5x since W's
    buy" under it, about a move made before it had heard of the position."""
    first = int(first_at or 0)
    best = 0
    for k, ts in (milestones or {}).items():
        rung = _rung_of(k)
        if rung and int(ts or 0) >= first:
            best = max(best, rung)
    return best


async def multiples_pass(send, rows: list | None = None, *,
                         now: int | None = None) -> dict:
    """Reply to the buy card when an entry crosses a higher rung.

    For each followed entry whose sampled top rung is above what a room was
    already told, and for each room that was SENT an entry card for this
    wallet on this token during this entry (`tracked_alerts.rooms_for`
    between the entry and `_cycle_end` -- a follow-up nobody asked for is
    not sent), claim a `multiple` row (the INSERT is the lock) and, if the
    bot is not muted, the room not paused, its list still has the wallet
    with "multiples" ticked (`trackprefs.kinds_on`, `personal.still_wants`)
    and the card's thread has not already been told this rung, send ONE
    reply carrying the highest rung newly crossed since that room's first
    card (`_room_rung`): a jump from 1.5x to 12x says 10x once, never 2x,
    3x, 5x and 10x in a burst. Telegram refusing is FAILED, never SENT."""
    import alertprefs
    import store as bot_store
    import trackprefs
    from audit import render
    t = int(now or _now())
    out = {"candidates": 0, "sent": 0, "failed": 0, "suppressed": 0,
           "deferred": False, "error": None}
    try:
        rows = followed(t) if rows is None else rows
        # Reviewed: these replies went out through a bare sendMessage, past
        # the two gates `alerts.deliver` puts on every other tracked card,
        # so a paused group still got "3x since W's buy". Same gates, same
        # order, same SUPPRESSED reasons -- and, like deliver, the rung is
        # spent: a stale "3x" does not arrive hours after the pause ends.
        left = bot_store.muted()
        for r in rows:
            top = int(_num(r.get("milestone_top")) or 0)
            if top < RUNGS[0] or not _num(r.get("entry_price_usd")):
                continue
            memo = _announced.get(r.get("id"))
            if memo and memo[0] >= top and t - memo[1] < RECHECK:
                continue
            out["candidates"] += 1
            chain = r.get("chain") or CHAIN
            ok, until = _cycle_end(r)
            if not ok:
                continue
            rooms = TA.rooms_for(chain, r["wallet"], r["token"],
                                 since=int(r.get("entry_ts") or 0),
                                 until=until) or []
            todo = []
            if rooms:
                claimed = _claimed(r)
                for x in rooms:
                    rung = _room_rung(r.get("milestones"), x.get("first_at"))
                    if rung >= RUNGS[0] and claimed.get(
                            int(x["chat_id"]), 0) < rung:
                        todo.append((x, rung))
            if todo:
                recips = {int(x["deliver_to"]): x
                          for x in personal.recipients(r["wallet"]) or []}
            finished = True
            for room, rung in todo:
                if out["sent"] + out["failed"] >= SENDS_PER_PASS:
                    out["deferred"], finished = True, False
                    break
                chat = int(room["chat_id"])
                rcp = recips.get(chat)
                thread = TA.thread_rung(chain, chat, r["token"],
                                        room["message_id"])
                if thread is None:
                    # Unknown, not "nothing replied yet": a second reply
                    # under a confluence card is the thing being avoided.
                    finished = False
                    continue
                event = (f"multiple:{r['token']}:{r['wallet']}:"
                         f"{r['entry_tx']}:{rung}")
                rid = TA.claim(
                    chain, r["token"], r["wallet"], "multiple", event, chat,
                    symbol=r.get("symbol"),
                    user_id=(rcp or {}).get("user_id"),
                    reply_to=room.get("message_id"), tx_hash=r.get("entry_tx"),
                    price_usd=_num(r.get("last_price_usd")),
                    mcap_usd=_num(r.get("last_mcap_usd")),
                    multiple=_num(r.get("multiple_now")),
                    detail={"rung": rung, "state": r.get("state"),
                            "peak_multiple": _num(r.get("peak_multiple")),
                            "entry_mcap_usd": _num(r.get("entry_mcap_usd"))},
                    created_at=t)
                if not rid:
                    continue
                why = None
                if left:
                    why = f"the bot is muted ({left} min left)"
                elif not alertprefs.awake({chat: None}):
                    why = "paused"
                elif rcp is None:
                    why = "tracking or alerts are off for this wallet here"
                elif "multiples" not in trackprefs.kinds_on(
                        chat, rcp.get("alerts_on"), rcp.get("alerts_offered")):
                    why = "price multiples are not ticked for this wallet"
                elif not personal.still_wants(rcp, r["wallet"]):
                    why = "tracking or alerts changed before send"
                elif thread >= rung:
                    why = (f"this card's thread already has a {thread}x "
                           "reply, sent or tried (one per rung per card, "
                           "however many wallets it names)")
                if why:
                    TA.settle(rid, TA.SUPPRESSED, why=why)
                    out["suppressed"] += 1
                    continue
                text = render.tracked_multiple(payload(
                    r, rung, _who(r["wallet"], rcp),
                    _dashboard_url(r["wallet"], r["token"])))
                kb = {"inline_keyboard": render.fit_rows(
                    render.copy_row(r["wallet"], r["token"]))}
                try:
                    res = await send(chat_id=chat, text=text,
                                     reply_to_message_id=room.get("message_id"),
                                     allow_sending_without_reply=True,
                                     reply_markup=kb)
                except Exception as e:                       # noqa: BLE001
                    res = {"ok": False,
                           "description": f"{type(e).__name__}: {str(e)[:100]}"}
                if (res or {}).get("ok"):
                    TA.settle(rid, TA.SENT, reply_to=room.get("message_id"),
                              message_id=((res.get("result") or {})
                                          .get("message_id")))
                    out["sent"] += 1
                else:
                    TA.settle(rid, TA.FAILED, why=str(
                        (res or {}).get("description")
                        or "telegram refused with no description"))
                    out["failed"] += 1
            if finished:
                _announced[r.get("id")] = (top, t)
        if len(_announced) > 20000:
            _announced.clear()
    except Exception as e:                                   # noqa: BLE001
        out["error"] = _fail("multiples", e)
    _STATE["multiples_sent"] += out["sent"]
    _STATE["multiples_failed"] += out["failed"]
    _STATE["multiples_suppressed"] += out["suppressed"]
    return out


# ------------------------------------------------------------------- run --

async def run(send, *, client=None, batch=None,
              now: int | None = None) -> dict:
    """One full pass: entries, sampling, samples, replies -- in that order,
    each in its own try so one failing costs the others nothing. Entries
    first so a reply's "sold 40%" includes a sell that landed this minute;
    the replies last because sending is the part allowed to fail.

    Sequential awaits, never concurrent: the store passes run in a thread
    (ledger replays and range reads must not stall the webhook on the event
    loop) but one finishes before the next starts, so no two writers of an
    entry row overlap."""
    t = int(now or _now())
    out: dict = {"at": t}
    try:
        out["entries"] = await asyncio.to_thread(entries_pass, now=t)
    except Exception as e:                                   # noqa: BLE001
        out["entries"] = {"error": _fail("entries", e)}
    try:
        rows = await asyncio.to_thread(followed, t)
    except Exception as e:                                   # noqa: BLE001
        rows = []
        out["followed_error"] = _fail("followed", e)
    try:
        from services import watch_passes
        out["sampling"] = await asyncio.wait_for(
            watch_passes.entry_snapshot_pass(rows, client=client, batch=batch,
                                             now=t), 40)
    except Exception as e:                                   # noqa: BLE001
        out["sampling"] = {"error": _fail("sampling", e)}
    try:
        out["samples"] = await asyncio.to_thread(sample_pass, rows, now=t)
    except Exception as e:                                   # noqa: BLE001
        out["samples"] = {"error": _fail("samples", e)}
    try:
        # Re-read: the sample pass just moved the rungs these rows carry.
        fresh = await asyncio.to_thread(followed, t)
        out["multiples"] = await multiples_pass(send, fresh, now=t)
    except Exception as e:                                   # noqa: BLE001
        out["multiples"] = {"error": _fail("multiples", e)}
    _STATE.update({
        "last_pass_ts": t, "followed": len(rows),
        "open_entries": sum(1 for r in rows
                            if r.get("state") in EO.OPEN_STATES),
        "entries": out.get("entries"), "sampling": out.get("sampling"),
        "rows_sampled": (out.get("samples") or {}).get("sampled", 0),
        "last_multiples": out.get("multiples")})
    return out

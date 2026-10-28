"""The wallet ledger: trades in, accounting out, and the coverage beside it.

Everything a wallet page says about money is computed here, once, from the
`trades` table -- open positions, cost basis, realised and unrealised P&L,
per-token outcomes, the horizon table and the trade-by-trade replay. The
sections that read it (`services/wallet_terminal.py`) do no arithmetic of their
own, because the alternative is what this codebase has been bitten by twice: a
list and a detail page computing the same number two ways and disagreeing.

Four rules, and every one of them is a decision that could have gone the easy
way:

**Accounting is `intel/positions.py`, not a second copy.** Weighted average
cost, the priced-share rule, an unpriced sell still taking its basis out of the
bag -- all of it lives in one module and is replayed here. `data/repo.py`
writes the position rows from the same function, so the row and the page agree
by construction.

**A price is a reading with an age, or it is nothing.** Nothing in this module
fetches: §40 forbids a dashboard GET from reaching a provider, so "current
value" means *the most recent reading we stored, and when*. A reading older
than `PRICE_USABLE` is not used to value anything at all -- a six-hour-old
price on a memecoin is not a valuation, and a position marked at one looks
exactly like a position marked at a real price.

**Unknown never becomes zero, and a floor never becomes a total.** An unpriced
buy contributes quantity and no cost. A position whose token nobody will quote
has `value: None` and a reason, not `$0`. A realised figure computed over a
part of the bag says so, with `realised_state`.

**A window is a filter on when the TRADE happened.** Nothing filters on when a
price was read or when a position was measured; that is the survivorship filter
`services/wallet_perf.py` documents at length, and it flatters every wallet in
the same direction.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe
from intel import positions as _positions

#: A bag at or under this share of its peak is flat (`trackprefs.EXIT_DUST`,
#: restated rather than imported: `trackprefs` imports this module's
#: callers, and a cycle here would cost the alert path an import).
_EXIT_DUST = 0.001

DAY = 86400

# The horizons the wallet page offers. 30D and 60D are both here because they
# are both asked for and they are NOT interchangeable: substituting one for the
# other is the specific thing v33 forbids, so a 60D figure the ledger cannot
# cover is refused with its reason rather than quietly answered with 30D.
HORIZONS: dict[str, int | None] = {
    "5d": 5 * DAY, "7d": 7 * DAY, "30d": 30 * DAY, "60d": 60 * DAY,
    "90d": 90 * DAY, "180d": 180 * DAY, "1y": 365 * DAY, "all": None,
}
DEFAULT_HORIZON = "30d"

# A stored reading this fresh is LIVE; older is STALE and still shown, with its
# age, because a figure from forty minutes ago is useful and a figure presented
# as current is not.
PRICE_LIVE = 600
# Past this nothing is valued from it at all.
PRICE_USABLE = 24 * 3600

# Ceilings. A wallet page is one wallet opened deliberately, so it may be
# expensive -- it may not be unbounded.
#
# MAX_TRADES WAS 5000 AND IT SILENTLY BROKE EVERY RECENT WINDOW of the
# busiest wallets. `load` reads OLDEST first (average cost replays from the
# beginning), so the cap dropped the NEWEST trades: a wallet with 7,000
# trades had a 7D, a 30D and an open-position list computed from trades
# months old, with nothing on the page saying so. Neither truncation is
# honest -- dropping the oldest corrupts every cost basis, dropping the
# newest corrupts every window ending now -- so the ledger now reads
# EVERYTHING, in keyset pages of LOAD_PAGE. The ceiling below is only a
# backstop against a machine with millions of swaps; past it the book is
# marked `truncated` and `horizons` REFUSES every window (each one ends now,
# so each one is missing the newest trades) rather than answering wrong.
MAX_TRADES = 50_000
LOAD_PAGE = 5000
MAX_TOKENS = 400

# The count-based window: the last N COMPLETED positions, whenever they
# closed. A wallet that trades twice a month and one that trades twice an
# hour are compared on the same number of decisions rather than the same
# number of days. Kept apart from HORIZONS because every reader of HORIZONS
# does arithmetic on its seconds.
COUNT_WINDOWS: dict[str, int] = {"last100": 100}

# Windows asked for by name and NEVER offered on a page. The 14-day cold-form
# brake (`wallet_quality.cold_form`) reads its window here; it is not in
# HORIZONS because `wallet_terminal` serves `list(HORIZONS)` as the page's
# selectable windows, and a 14D button nobody asked for is a control the
# owner would have to read past.
FORM_WINDOWS: dict[str, int] = {"14d": 14 * DAY}

# The states this module reports, in the vocabulary the dashboard already
# uses (`lib/ui.tsx`). Served rather than restated so a filter cannot drift.
STATES = ("measured", "partial", "insufficient", "not_measured", "stale",
          "unavailable", "unknown")


def _now() -> int:
    return int(time.time())


def _median(values: list) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    mid = len(vals) // 2
    return float(vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2)


def _window_secs(horizon: str) -> int | None:
    if horizon in FORM_WINDOWS:
        return FORM_WINDOWS[horizon]
    return HORIZONS.get(horizon, HORIZONS[DEFAULT_HORIZON])


def cutoff(horizon: str, now: int | None = None) -> int | None:
    secs = _window_secs(horizon)
    return None if secs is None else (now or _now()) - secs


# --------------------------------------------------------------- the market --

@safe({})
def market_map(chain: str, tokens: list) -> dict:
    """The newest stored reading per token: price, market cap, liquidity, age.

    Three sources, newest wins, none of them a network call:

        the bot's own in-process market cache   (seconds old, if a sweep ran)
        token_performance_snapshots             (written by scans and horizons)
        prices                                  (written by the intel engine)

    `state` is LIVE / STALE / UNAVAILABLE and travels with every row, because
    every number computed from this inherits it.
    """
    uniq = [t for t in dict.fromkeys(tokens or []) if t][:MAX_TOKENS]
    if not uniq:
        return {}
    now = _now()
    out: dict = {}

    def put(token, price, mcap, liq, ts, source):
        if token not in uniq:
            return
        cur = out.get(token)
        if cur and (cur.get("ts") or 0) >= (ts or 0):
            return
        out[token] = {"price_usd": price, "mcap_usd": mcap, "liq_usd": liq,
                      "ts": ts, "source": source}

    marks = ",".join("?" for _ in uniq)
    for r in engine.query(
            f"SELECT s.token, s.ts, s.price_usd, s.mcap_usd, s.liquidity_usd "
            f"FROM token_performance_snapshots s JOIN ("
            f"SELECT token, MAX(ts) AS mts FROM token_performance_snapshots "
            f"WHERE chain=? AND token IN ({marks}) GROUP BY token) m "
            f"ON s.token=m.token AND s.ts=m.mts WHERE s.chain=?",
            (chain, *uniq, chain)) or []:
        put(r["token"], r.get("price_usd"), r.get("mcap_usd"),
            r.get("liquidity_usd"), r.get("ts"), "stored snapshot")

    for r in engine.query(
            f"SELECT p.token, p.ts, p.price_usd, p.source FROM prices p JOIN ("
            f"SELECT token, MAX(ts) AS mts FROM prices WHERE chain=? "
            f"AND token IN ({marks}) GROUP BY token) m "
            f"ON p.token=m.token AND p.ts=m.mts WHERE p.chain=?",
            (chain, *uniq, chain)) or []:
        put(r["token"], r.get("price_usd"), None, None, r.get("ts"),
            r.get("source") or "price record")

    # The bot's own last reading, if a sweep took one. Read from memory, never
    # fetched -- this is the same cache `query_service._cached_market` reads,
    # and it is what keeps a watched token's page current without the browser
    # causing a provider call.
    try:
        from audit import market as _market
        for t in uniq:
            hit = _market._cache.get(t)
            if not hit or not isinstance(hit[1], dict):
                continue
            row = hit[1]
            put(t, row.get("priceUsd"),
                row.get("marketCap") if row.get("marketCap") is not None
                else row.get("fdv"),
                row.get("liquidityUsd"), int(hit[0]),
                "last reading the bot took")
    except Exception:                                        # noqa: BLE001
        pass

    # The supply the market itself implies, so an execution price can be put
    # on the same scale as a market cap. Derived, never stored, and labelled
    # everywhere it is used: `mcap / price` from one reading is the only
    # supply figure available without a chain call, and a token that mints or
    # burns makes it wrong. It is used for NOTHING except describing a trade
    # whose own cap was not recorded, and the basis says so on the row.
    for token, row in out.items():
        age = None if not row.get("ts") else max(0, now - int(row["ts"]))
        row["age"] = age
        row["state"] = ("unavailable" if row.get("price_usd") is None
                        else "live" if age is not None and age <= PRICE_LIVE
                        else "stale")
        row["usable"] = bool(row.get("price_usd")) and age is not None \
            and age <= PRICE_USABLE
        row["supply_implied"] = (
            row["mcap_usd"] / row["price_usd"]
            if row.get("mcap_usd") and row.get("price_usd") else None)
    # The supply on record for the token (Helius DAS, kept by the backfill),
    # for tokens no stored reading gives a cap for. A token with no reading at
    # all gets a supply-only row: no price, so it values nothing, but its
    # trades can still be put on a market-cap scale.
    try:
        marks2 = ",".join("?" for _ in uniq)
        for r in engine.query(
                f"SELECT address, supply FROM tokens WHERE chain=? AND "
                f"address IN ({marks2}) AND supply IS NOT NULL",
                (chain, *uniq)) or []:
            try:
                sup = float(r["supply"])
            except (TypeError, ValueError):
                continue
            if sup <= 0:
                continue
            row = out.setdefault(r["address"], {
                "price_usd": None, "mcap_usd": None, "liq_usd": None,
                "ts": None, "source": None, "age": None,
                "state": "unavailable", "usable": False,
                "supply_implied": None})
            row["supply_onchain"] = sup
    except Exception:                                        # noqa: BLE001
        pass
    return out


@safe({})
def symbols(chain: str, tokens: list) -> dict:
    uniq = [t for t in dict.fromkeys(tokens or []) if t][:MAX_TOKENS]
    if not uniq:
        return {}
    marks = ",".join("?" for _ in uniq)
    return {r["address"]: r.get("symbol") for r in engine.query(
        f"SELECT address, symbol FROM tokens WHERE chain=? "
        f"AND address IN ({marks})", (chain, *uniq)) or []}


def derived_mcap(price: float | None, supply: float | None):
    """A market cap implied by an execution price. Always labelled, never stored."""
    if not price or not supply:
        return None
    return price * supply


# ---------------------------------------------------------------- the ledger --

# `recipient`: a buy this wallet paid for that delivered the tokens to
# another wallet (`flows.destination_buy`). `intel.positions.replay` takes
# them back out at once, so every reader of these columns closes that bag.
_TRADE_COLS = ("id, tx_hash, token, side, qty, usd, price_usd, quote_symbol, "
               "ts, venue, source, mcap_usd, liq_usd, market_ts, "
               "market_basis, slot, usd_basis, recipient")


@safe({"trades": [], "truncated": False, "truncated_after_ts": None})
def load(chain: str, wallet: str, *, limit: int | None = None,
         page: int | None = None) -> dict:
    """Every recorded trade for one wallet, OLDEST first, read in pages.

    Oldest first is not a preference. Average-cost accounting replays from the
    beginning, so a page of the NEWEST trades would compute every position
    against a cost basis that never existed.

    It is read WHOLE, in keyset pages on (ts, id), because the old single
    `LIMIT 5000` dropped the newest trades without anybody reading the flag
    (see MAX_TRADES). Only past the `limit` backstop is anything left out,
    and then `truncated` is set together with `truncated_after_ts` -- the
    last moment the book can speak for -- which `horizons` uses to refuse
    every window that runs past it.
    """
    # Read at CALL time, not bound as defaults at import: a ceiling a test or
    # an operator moves must move for every reader, `ledgers` included.
    limit = MAX_TRADES if limit is None else int(limit)
    page = max(1, LOAD_PAGE if page is None else int(page))
    addr = norm_address(chain, wallet)
    rows: list = []
    last_ts, last_id = None, None
    while len(rows) <= limit:
        want = min(page, limit + 1 - len(rows))
        if last_ts is None:
            got = engine.query(
                f"SELECT {_TRADE_COLS} FROM trades WHERE chain=? AND wallet=? "
                f"ORDER BY ts ASC, id ASC LIMIT ?", (chain, addr, want)) or []
        else:
            got = engine.query(
                f"SELECT {_TRADE_COLS} FROM trades WHERE chain=? AND wallet=? "
                f"AND (ts > ? OR (ts = ? AND id > ?)) "
                f"ORDER BY ts ASC, id ASC LIMIT ?",
                (chain, addr, last_ts, last_ts, last_id, want)) or []
        rows.extend(got)
        if len(got) < want:
            break
        last_ts, last_id = got[-1]["ts"], got[-1]["id"]
    truncated = len(rows) > limit
    kept = rows[:limit]
    return {"trades": kept, "truncated": truncated,
            "truncated_after_ts": (kept[-1]["ts"] if truncated and kept
                                   else None)}


def _price_of(trade: dict) -> float | None:
    """What one token cost in this trade. Stored, or the two numbers over each
    other -- never a guess, because both come off the same row."""
    if trade.get("price_usd"):
        return float(trade["price_usd"])
    usd, qty = trade.get("usd"), trade.get("qty")
    return (float(usd) / float(qty)) if usd and qty else None


def _trade_market(trade: dict, market: dict) -> dict:
    """The market at a trade, and WHICH market it is.

    Three answers, and they are not the same claim:

        recorded    a reading taken at the time, with its basis
        derived     this trade's own execution price times the supply the
                    latest reading implies -- arithmetic, not a measurement
        unknown     nothing to say

    §25: the detection cap must not be substituted for the entry cap silently.
    It is not silent here; `basis` is on every row and the page prints it.
    """
    if trade.get("mcap_usd") is not None:
        return {"mcap_usd": trade["mcap_usd"], "liq_usd": trade.get("liq_usd"),
                "at": trade.get("market_ts"),
                "basis": trade.get("market_basis") or "recorded",
                "kind": "recorded"}
    price = _price_of(trade)
    m = market.get(trade.get("token")) or {}
    # The token's own supply on record first -- it is a fact about the token,
    # where the implied one is arithmetic on a reading -- then the implied.
    supply, source = ((m.get("supply_onchain"), "the token's supply on record")
                      if m.get("supply_onchain")
                      else (m.get("supply_implied"),
                            "the supply the latest stored reading implies"))
    got = derived_mcap(price, supply)
    if got is None:
        return {"mcap_usd": None, "liq_usd": None, "at": None,
                "basis": ("no priced trade" if not price
                          else "no supply on record for this token yet"),
                "kind": "unknown"}
    return {"mcap_usd": got, "liq_usd": None, "at": trade.get("ts"),
            "basis": f"derived: this trade's price times {source}",
            "kind": "derived"}


def _supply_for(token: str, events: list, market: dict) -> tuple:
    """ONE supply for every market cap a position prints -- its average
    entry, its average exit, its peak and the highest cap it traded at --
    and where that supply came from.

    Reported (owner, 2026-10-10, "eeeh"): STONK's row read Entry $9.74M,
    Exit $169.16M -- seventeen times -- beside an ROI of +7%. The two caps
    were the FIRST buy and the LAST sell, each put on whatever basis that one
    trade happened to have (a recorded reading, or price x a supply), so
    they described two moments on possibly two scales, and neither was the
    average price the ROI is made of. With one supply, Exit / Entry is the
    price ratio behind the ROI and the columns cannot contradict it.

    The token's supply on record first (a fact about the token), then the
    supply the latest stored reading implies, then the supply the readings
    recorded AT its trades imply (cap / that trade's price, the median) --
    so a token never sampled still gets one basis from its own trades.
    """
    m = market.get(token) or {}
    if m.get("supply_onchain"):
        return float(m["supply_onchain"]), "the token's supply on record"
    if m.get("supply_implied"):
        return (float(m["supply_implied"]),
                "the supply the latest stored reading implies")
    implied = []
    for e in events:
        t = e.get("trade") or {}
        px = _price_of(t) if t.get("mcap_usd") else None
        if px:
            implied.append(float(t["mcap_usd"]) / px)
    if implied:
        return (_median(implied),
                "the supply the readings recorded at its trades imply")
    return None, None


def _avg_market(events: list, side: str, supply, source) -> dict:
    """A position's AVERAGE market cap on one side, on ONE supply.

    Buys: the COST-weighted average -- every dollar spent counts once, which
    is total cost / tokens bought (the average price the ROI is built on)
    times the supply. Sells: the same with proceeds. Unpriced trades carry
    no weight (they have no dollars), and the basis counts them.

    A reading recorded at a trade is NOT mixed in when a supply exists: a
    recorded cap may sit on another supply basis (circulating vs total), and
    one of those beside a derived one was half of the STONK contradiction.
    With no supply anywhere, the readings recorded at its trades are
    averaged (quantity-weighted) and the basis says it is that and why.
    """
    rows = [e for e in events if e.get("side") == side]
    if not rows:
        return {}
    word = "buy" if side == "buy" else "sell"
    of = len(rows)
    priced = [e for e in rows if e.get("usd") is not None and e.get("qty")]
    recorded = [e for e in rows
                if (e.get("trade") or {}).get("mcap_usd") is not None]
    qty = sum(float(e["qty"]) for e in priced)
    usd = sum(float(e["usd"]) for e in priced)
    avg_px = (usd / qty) if (qty > 0 and usd > 0) else None
    if supply and avg_px:
        n = len(priced)
        weight = "cost" if side == "buy" else "proceeds"
        basis = (f"derived: avg of {n} {word}{'' if n == 1 else 's'} — the "
                 f"{weight}-weighted price ({weight} ÷ tokens) times {source}")
        if n < of:
            basis += f"; {of - n} unpriced {word}{'' if of - n == 1 else 's'} carry no weight"
        if recorded:
            basis += (f"; {len(recorded)} also carried a reading recorded at "
                      f"the time, not mixed in, so entry, exit and peak "
                      f"share one supply")
        return {"mcap_usd": avg_px * supply, "price_usd": avg_px,
                "liq_usd": None, "at": None, "basis": basis,
                "kind": "derived", "n": n, "of": of}
    weighted = [(float(e["qty"]), float(e["trade"]["mcap_usd"]))
                for e in recorded if e.get("qty")]
    wq = sum(q for q, _ in weighted)
    if weighted and wq > 0:
        k = len(weighted)
        return {"mcap_usd": sum(q * c for q, c in weighted) / wq,
                "price_usd": avg_px, "liq_usd": None, "at": None,
                "basis": (f"recorded: avg of the readings recorded at {k} of "
                          f"{of} {word}s (quantity-weighted) — no supply on "
                          f"record to put every trade on one basis"),
                "kind": "recorded", "n": k, "of": of}
    return {"mcap_usd": None, "price_usd": avg_px, "liq_usd": None,
            "at": None, "kind": "unknown", "n": 0, "of": of,
            "basis": ("no priced trade" if not avg_px
                      else "no supply on record for this token yet")}


def _traded_high(events: list, supply) -> dict:
    """The highest market cap this wallet itself traded at, on the same
    supply: a floor no peak may sit below, because the token demonstrably
    traded there (the Agency row printed a peak under both its entry and
    its exit)."""
    best = None
    for e in events:
        if e.get("side") not in ("buy", "sell"):
            continue
        px = e.get("price_usd")
        if supply and px:
            mc = float(px) * supply
        else:
            mc = (e.get("trade") or {}).get("mcap_usd")
            mc = float(mc) if mc is not None else None
        if mc is not None and (best is None or mc > best["mcap_usd"]):
            best = {"mcap_usd": mc, "price_usd": px, "ts": e.get("ts"),
                    "side": e.get("side")}
    return best or {}



# How many wallets one batched ledger covers. A run's table lists up to 500
# and the whole point is to answer all of them in a handful of reads.
MAX_BATCH_WALLETS = 500


@safe({})
def ledgers(chain: str, wallets: list, *, held: dict | None = None) -> dict:
    """A ledger for each of many wallets, in a handful of reads rather than
    five per wallet.

    `run_records` asks for up to 500 wallets' records at once, and called
    `ledger` in a loop -- so one page was 500 trade reads, 1500 market reads
    and 500 symbol reads, about 2,500 queries to fill one table. Measured on
    a seeded store the loop was the whole cost of the route; the accounting
    itself is pure CPU.

    The arithmetic is NOT duplicated here. This makes the three reads for
    every wallet at once and hands them to `ledger`, which is still the one
    place trades become money (`wallet-ledger.md`). A second implementation
    that agreed today would disagree within a month, and the disagreement
    would be somebody's P&L.
    """
    addrs = list(dict.fromkeys(
        norm_address(chain, w) for w in (wallets or []) if w))[
            :MAX_BATCH_WALLETS]
    if not addrs:
        return {}

    # ONE trade read for every wallet. Ordered oldest-first per wallet
    # because average-cost accounting replays from the beginning, which is
    # the same reason `load` orders that way.
    by_wallet: dict = {a: [] for a in addrs}
    truncated: dict = {a: False for a in addrs}
    for chunk in _wallet_chunks(addrs):
        marks = ",".join("?" for _ in chunk)
        for r in engine.query(
                f"SELECT wallet, id, tx_hash, token, side, qty, usd, "
                f"price_usd, quote_symbol, ts, venue, source, mcap_usd, "
                f"liq_usd, market_ts, market_basis, slot, usd_basis, "
                f"recipient "
                f"FROM trades WHERE chain=? AND wallet IN ({marks}) "
                f"ORDER BY wallet ASC, ts ASC, id ASC",
                (chain, *chunk)) or []:
            rows = by_wallet.get(r["wallet"])
            if rows is None:
                continue
            # THE SAME BACKSTOP PER WALLET as `load`, and the same meaning:
            # past it the NEWEST trades are dropped (a replay never runs
            # against a cost basis that never existed) and the book is
            # marked, so `horizons` refuses the windows that run past it.
            if len(rows) >= MAX_TRADES:
                truncated[r["wallet"]] = True
                continue
            rows.append(r)

    cut_after = {a: (by_wallet[a][-1]["ts"] if truncated[a] and by_wallet[a]
                     else None) for a in addrs}
    tokens = list(dict.fromkeys(
        t["token"] for rows in by_wallet.values() for t in rows))

    # CHUNKED BY `MAX_TOKENS`, and this is not a detail. That cap bounds ONE
    # market read; five hundred wallets touch far more than 400 tokens
    # between them, so passing the whole union would have silently kept the
    # first 400 and left every other token looking unpriceable -- which
    # reads as "this wallet has no unrealised profit" rather than as a
    # missing row. An absent price is not a zero price (`wallet-ledger.md`),
    # and a cap that turns one into the other is worse than the loop it
    # replaced.
    market: dict = {}
    syms: dict = {}
    for i in range(0, len(tokens), MAX_TOKENS):
        part = tokens[i:i + MAX_TOKENS]
        market.update(market_map(chain, part) or {})
        syms.update(symbols(chain, part) or {})

    pre = {"trades": by_wallet, "truncated": truncated,
           "truncated_after_ts": cut_after,
           "market": market, "symbols": syms,
           # The batch's tokens SENT OUT, one read per 200 wallets -- the
           # same rows `ledger` would read alone (see `transfers_out`).
           "transfers": transfers_out(chain, addrs)}
    return {a: ledger(chain, a, held=held, prefetch=pre) for a in addrs}


def _wallet_chunks(addrs: list, size: int = 100):
    for i in range(0, len(addrs), size):
        yield addrs[i:i + size]


# How many wallets one transfer read covers.
TRANSFER_CHUNK = 200


def transfers_out(chain: str, wallets: list, *,
                  token: str | None = None) -> dict | None:
    """Every token each wallet SENT that was not a sale: {wallet: [rows]}.

    `token` narrows the read to ONE token (`ix_transfers_from_token`), for
    a caller that books only that token (the smart-money map): without it
    the map read every transfer of 150 wallets across all their tokens to
    keep one token's, a read that grew with the wallets' histories.

    Section 31, reconstruction accuracy. `flows.read` classifies a movement
    that was not a trade (`kind='transfer_out'`) and the webhook and the
    backfill both store it in `token_transfers` -- but the ledger read
    trades only, so a bag a wallet sent to its own second wallet stayed
    OPEN here for ever, marked to today's price as unrealised profit on
    tokens it no longer had, and its round trip never closed.

    Only `transfer_out`. A burn, an LP deposit or a stake is a different
    movement with a different meaning and is left alone rather than
    guessed at. One indexed read (`ix_transfers_from`) per TRANSFER_CHUNK
    wallets, never one per wallet. None when the read FAILED, which the
    book reports (`transfers_read`) -- a failed read is not "no transfers".
    """
    addrs = list(dict.fromkeys(norm_address(chain, w) for w in wallets or []
                               if w))
    out: dict = {a: [] for a in addrs}
    # ONE ROW PER TRANSFER. token_transfers' unique key holds two nullable
    # columns, so a transfer with no recorded counterparty bypassed ON
    # CONFLICT and was stored again on redelivery (/health duplicate_keys,
    # .397: 49 groups, 61 extra rows). Read twice, one send would take the
    # bag down twice; the natural key here keeps the first copy only.
    seen: set = set()
    one_token = "AND token=? " if token else ""
    try:
        for i in range(0, len(addrs), TRANSFER_CHUNK):
            part = addrs[i:i + TRANSFER_CHUNK]
            marks = ",".join("?" for _ in part)
            for r in engine.query(
                    f"SELECT from_address, to_address, tx_hash, log_index, "
                    f"token, amount_ui, ts FROM token_transfers WHERE chain=? "
                    f"AND kind='transfer_out' AND from_address IN ({marks}) "
                    f"{one_token}"
                    f"AND amount_ui IS NOT NULL AND amount_ui > 0 "
                    f"ORDER BY ts ASC, id ASC",
                    (chain, *part, *((token,) if token else ()))) or []:
                key = (r["from_address"], r["tx_hash"], r.get("log_index"),
                       r["token"], r.get("to_address"))
                if key in seen:
                    continue
                seen.add(key)
                rows = out.get(r["from_address"])
                if rows is not None:
                    rows.append(dict(r))
    except Exception as e:                                   # noqa: BLE001
        print("[ledger transfers]", type(e).__name__, str(e)[:120])
        return None
    _tag_internal(chain, out)
    return out


def _tag_internal(chain: str, by_wallet: dict) -> None:
    """Mark each transfer `internal` when its counterparty sits in the
    sender's own operator group (POSSIBLE / LIKELY, `services/operators`) --
    the same operator moving its own bag, the case section 31 names.

    ONE batched read for the whole set (`assignments` reads 200 addresses a
    query), and none at all when nothing was sent. Never a claim of common
    ownership: the tag says "a linked wallet", in the operators' own words.
    A failed read tags nothing -- internal is a finding, external is not.
    """
    pairs = [(w, r) for w, rows in by_wallet.items() for r in rows]
    for _, r in pairs:
        r["internal"] = False
    if not pairs:
        return
    addrs = {w for w, _ in pairs} | {r["to_address"] for _, r in pairs
                                     if r.get("to_address")}
    try:
        from services import operators as _ops
        got = _ops.assignments(chain, list(addrs)) or {}
    except Exception:                                        # noqa: BLE001
        return
    for w, r in pairs:
        mine = (got.get(w) or {}).get("operator_id")
        theirs = (got.get(r.get("to_address")) or {}).get("operator_id")
        r["internal"] = bool(mine and mine == theirs)


def _transfer_rows(chain: str, wallet: str, sent: list, trades: list) -> list:
    """Transfer-out rows shaped for `intel.positions.replay`, deduplicated.

    Two observations of one movement are one movement: the webhook and the
    backfill can both store a transaction, so rows are kept once per
    (tx, token). And a transaction that is ALSO a recorded trade of this
    wallet in this token is the trade -- a provider that read the same
    swap as a plain transfer must not take the tokens out a second time.
    Only tokens the wallet has a recorded trade in are kept: a transfer of
    a token it never bought (an airdrop passed on) is not a position.
    """
    traded = {(t.get("tx_hash"), t.get("token")) for t in trades}
    tokens = {t.get("token") for t in trades}
    out, seen = [], set()
    for r in sent:
        key = (r.get("tx_hash"), r.get("token"))
        if key in seen or key in traded or r.get("token") not in tokens:
            continue
        seen.add(key)
        out.append({"id": None, "tx_hash": r.get("tx_hash"),
                    "token": r.get("token"), "side": "transfer_out",
                    "qty": r.get("amount_ui"), "usd": None, "price_usd": None,
                    "ts": r.get("ts"), "counterparty": r.get("to_address"),
                    "internal": bool(r.get("internal")),
                    "source": "token_transfers"})
    return out


def fold_bag(rows: list, wallet: str, token: str,
             chain: str = "solana") -> dict | None:
    """Trades and transfers out, folded by the ledger's own arithmetic
    (`intel.positions.replay`), as a `positions`-shaped dict -- or None
    when there is nothing to fold.

    `opened_ts` is when the CURRENT bag opened: the first buy after the
    last time it went flat, where flat is the exit classifier's own dust
    rule (`trackprefs.EXIT_DUST` of the bag before a sell or transfer) --
    so the crumbs a FULL EXIT leaves behind are a closed bag (`closed_ts`
    set), never an open one a later sweep of them could "move 100% of".
    `priced_qty` is the part of the bag that carried a cost, so an average
    entry is cost over THAT, never over a bag part bought unpriced.

    Moved here from `app` (owner, 2026-10-10: position updates the live
    webhook never handled are caught up by `services/tracked_outcomes`),
    so the live card and the catch-up card read ONE bag."""
    import trackprefs
    # No per-row copies: only the end state and the running quantities are
    # read here, and the copies cost ~2 s a webhook leg (2026-10-21).
    events = _positions.replay(rows, chain=chain, wallet=wallet, token=token,
                               snapshots=False)
    if not events:
        return None
    start = closed = None
    for e in events:
        if e["side"] == "buy":
            if start is None:
                start, closed = int(e["ts"] or 0), None
        elif start is not None and e["qty_after"] <= max(
                e["qty_before"] * trackprefs.EXIT_DUST, 1e-9):
            start, closed = None, int(e["ts"] or time.time())
    p = events[-1]["position"]
    return {"qty": p.qty, "cost_usd": p.cost_basis_usd,
            "realised_usd": p.realised_usd, "buys": p.buys, "sells": p.sells,
            "transfers_out": p.transfers_out, "priced_qty": p.priced_qty,
            "opened_ts": start, "closed_ts": closed if start is None else None}


#: The live webhook folds at most this many of a wallet's trades in one token
#: per leg. A volume bot's thousands, folded on every one of its legs, held
#: the event loop ~2 s a leg, over and over: the dashboard and the Telegram
#: bot stopped answering (the loop watchdog, 2026-10-21). Past it the live
#: bag is NOT READ (None): the card says less, never more.
LIVE_BAG_MAX_ROWS = 1000


def bag_around(wallet: str, token: str, sig: str | None, *,
               chain: str = "solana", in_order: bool = False,
               max_rows: int | None = None) -> dict | None:
    """The ledger's bag of this token just BEFORE and just AFTER one
    transaction (`sig`), transfers out included: {"before", "after",
    "last", "next_ts", "traded"}, each bag a `fold_bag` dict or None; `last`
    is True when no other row of the pair comes after this transaction
    (`next_ts`, in order only: when the first one that does happened), and
    `traded` when `sig` is a recorded TRADE of the pair (so a transfer row
    in it is that trade, never a second movement). Raises on a store that
    will not answer: the caller says less, never more.

    ONE indexed read (the wallet's trades in the token and its transfers
    out of it). Reported (release review): the stored `positions` row folds
    TRADES ONLY, so a wallet that moved its bag out and bought again printed
    "ADD · held 1,000 before" when it held nothing, and `opened_ts` there is
    the first buy EVER.

    The live path (`in_order=False`) reads "before" as every other row, so
    a trade a history backfill stored seconds earlier is never read as its
    own "before" (that called a first buy an add). The catch-up
    (`in_order=True`) handles a sell hours after later rows may exist, so
    "before" is the rows the ledger orders BEFORE it (`replay` sorts on
    (ts, tx_hash)) -- every other row would fold a later sell or re-entry
    into the bag this sell came out of. Transfers are de-duplicated by the
    ledger's own rule (`_transfer_rows`).

    `max_rows` (the live path's LIVE_BAG_MAX_ROWS): a pair with more trades
    than that returns None -- one index probe that stops at the cap."""
    w, t = norm_address(chain, wallet), norm_address(chain, token)
    if max_rows is not None and engine.query(
            "SELECT 1 AS x FROM trades WHERE chain=? AND wallet=? AND token=? "
            "LIMIT 1 OFFSET ?", (chain, w, t, int(max_rows))):
        return None
    rows = engine.query(
        "SELECT 'trade' AS src, tx_hash, token, side, qty, usd, price_usd,"
        " ts, NULL AS amount_ui, NULL AS to_address, recipient FROM trades"
        " WHERE chain=? AND wallet=? AND token=?"
        " UNION ALL SELECT 'transfer' AS src, tx_hash, token, NULL, NULL,"
        " NULL, NULL, ts, amount_ui, to_address, NULL FROM token_transfers"
        " WHERE chain=? AND from_address=? AND token=?"
        " AND kind='transfer_out' AND amount_ui > 0",
        (chain, w, t, chain, w, t)) or []
    trades = [dict(r) for r in rows if r["src"] == "trade"]
    moves = _transfer_rows(chain, w, [dict(r) for r in rows
                                      if r["src"] == "transfer"], trades)
    every = trades + moves
    mine = [r for r in every if r.get("tx_hash") == sig]
    others = [r for r in every if r.get("tx_hash") != sig]
    later = False
    next_ts = None
    if in_order and mine:
        at = (int(mine[0].get("ts") or 0), str(sig or ""))

        def key(r):
            return (int(r.get("ts") or 0), str(r.get("tx_hash") or ""))
        after_rows = [key(r) for r in others if key(r) > at]
        later = bool(after_rows)
        before_rows = [r for r in others if key(r) < at]
        # When the NEXT BAG opened: the catch-up's thread bound. A re-buy
        # carded within CARD_LAG of a sale won the "newest card before the
        # sale + 2 min" range (review), so the cap is needed -- but at the
        # first buy into a FLAT bag, the rule `_cycle_end` applies, not at the
        # next row: a sniper's second sell seconds later cut this bag's own
        # buy card out of range, and the room read as never told.
        bag = fold_bag(before_rows + mine, w, t, chain) or {}
        qty = float(bag.get("qty") or 0.0)
        prev = fold_bag(before_rows, w, t, chain) or {}
        peak = max(qty, float(prev.get("qty") or 0.0), 1e-12)
        for r in sorted((r for r in others if key(r) > at), key=key):
            moved = float(r.get("qty") or r.get("amount_ui") or 0.0)
            if r.get("recipient"):
                # Delivered to another wallet: in and straight out again
                # (`intel.positions._with_deliveries`). It opens no bag here.
                continue
            if r.get("side") == "buy":
                if qty <= peak * _EXIT_DUST:
                    next_ts = int(r.get("ts") or 0)
                    break
                qty += moved
                peak = max(peak, qty)
            else:
                qty = max(0.0, qty - moved)
        others = before_rows
    return {"before": fold_bag(others, w, t, chain),
            "after": fold_bag(others + mine, w, t, chain) if mine else None,
            "last": bool(mine) and not later,
            "next_ts": next_ts,
            "traded": any(r.get("tx_hash") == sig for r in trades)}


@safe({})
def ledger(chain: str, wallet: str, *, held: dict | None = None,
           prefetch: dict | None = None) -> dict:
    """The whole accounting picture for one wallet, from its trades.

    One pass. Everything downstream -- positions, holdings, horizons, wins,
    losses, per-token performance, the replay, the behaviour statistics --
    reads this dict rather than the database, so they cannot disagree with
    each other about a number they all describe.

    `held` is {token: quantity} from a COMPLETE holdings snapshot, when there
    is one. The ledger only sees trades, so a bag sent to another wallet, or
    sold before the history it read begins, still looks open -- and marking
    that bag to today's price is an unrealised profit on tokens the wallet
    does not have. With a snapshot, an open position is valued on the
    quantity actually held (`held_state`: held / partly_held / not_held), and
    cost is scaled to match. Without one, nothing changes.

    `prefetch` is the SAME three reads this function would make, already
    made for a whole batch of wallets -- see `ledgers`. It changes nothing
    about the arithmetic: a caller asking about five hundred wallets was
    paying five reads each, and the accounting below must stay the one
    implementation or the batch and the single call would drift.
    """
    addr = norm_address(chain, wallet)
    pre = prefetch or {}
    if "trades" in pre:
        trades = pre["trades"].get(addr) or []
        got = {"trades": trades, "truncated": bool(
            pre.get("truncated", {}).get(addr)),
            "truncated_after_ts": (pre.get("truncated_after_ts") or {}).get(
                addr)}
    else:
        got = load(chain, addr)
        trades = got["trades"]
    now = _now()
    tokens = list(dict.fromkeys(t["token"] for t in trades))
    if "market" in pre:
        market = {t: pre["market"][t] for t in tokens if t in pre["market"]}
        syms = {t: pre["symbols"].get(t) for t in tokens}
    else:
        market = market_map(chain, tokens)
        syms = symbols(chain, tokens)
    # Tokens SENT OUT (not sold), beside the trades: see `transfers_out`.
    # Read only when the wallet has trades -- with none there is no bag for
    # a transfer to leave.
    sent_all = ((pre["transfers"] if "transfers" in pre
                 else transfers_out(chain, [addr])) if trades else {})
    transfers_read = sent_all is not None
    sent = _transfer_rows(chain, addr, (sent_all or {}).get(addr) or [],
                          trades) if trades else []

    by_token: dict = {}
    for t in trades:
        by_token.setdefault(t["token"], []).append(t)
    for t in sent:
        by_token[t["token"]].append(t)

    books: dict = {}
    events: list = []
    for token, rows in by_token.items():
        replay = _positions.replay(rows, chain=chain, wallet=addr, token=token)
        if not replay:
            continue
        p = replay[-1]["position"]
        m = market.get(token) or {}
        price = m.get("price_usd") if m.get("usable") else None
        value = (p.qty * price) if (price and p.qty) else None
        # Unrealised over the PRICED share of the bag only -- the rule realised
        # already follows (v36). It was the whole bag's value minus the cost of
        # its priced part, so a bag bought mostly in trades nobody could price
        # read as almost pure profit: measured live, a $317 holding with $0.51
        # of known cost showed +$321 "if still held". The unpriced remainder
        # still counts in `value`; it has no cost to be a profit against.
        priced_share = (p.priced_qty / p.qty) if p.qty else 0.0
        unrealised = ((p.priced_qty * price - p.cost_basis_usd)
                      if (price and p.priced_qty) else None)
        held_state = held_qty = None
        if held is not None and p.qty:
            held_qty = float(held.get(token) or 0.0)
            if held_qty <= p.qty * 0.001:
                held_state, value, unrealised = "not_held", None, None
            elif held_qty < p.qty * 0.98:
                share = held_qty / p.qty
                held_state = "partly_held"
                value = (held_qty * price) if price else None
                unrealised = ((held_qty * priced_share * price
                               - p.cost_basis_usd * share)
                              if (price and p.priced_qty) else None)
            else:
                held_state = "held"
        first_buy = next((e for e in replay if e["side"] == "buy"), None)
        last_sell = next((e for e in reversed(replay)
                          if e["side"] == "sell"), None)
        moved_out = [e for e in replay if e["side"] == "transfer_out"]
        # Closed BY a transfer: the event that emptied the bag was one. It
        # left; it was not sold, so it has no result to grade.
        closed_by = None
        if moved_out and not p.is_open:
            last_move = next((e for e in reversed(replay)
                              if e["qty_before"] > e["qty_after"]), None)
            closed_by = ("transfer" if last_move
                         and last_move["side"] == "transfer_out" else "sell")
        elif not p.is_open and p.sells:
            closed_by = "sell"
        internal_moves = sum(1 for e in moved_out
                             if (e.get("trade") or {}).get("internal"))
        # ROI over the cost that stayed to be TRADED: the part that left by
        # transfer took its cost with it and earned nothing here. With no
        # transfer this is the old formula exactly.
        traded_cost = ((p.invested_usd or 0.0) - p.transferred_cost_usd)
        if not moved_out:
            roi = ((100.0 * ((p.realised_usd if (p.priced_sells and
                                                  p.priced_buys) else 0)
                             + (unrealised or 0)) / p.invested_usd)
                   if p.invested_usd else None)
        else:
            known = bool(p.priced_sells and p.priced_buys) \
                or unrealised is not None
            roi = ((100.0 * ((p.realised_usd if (p.priced_sells and
                                                  p.priced_buys) else 0)
                             + (unrealised or 0)) / traded_cost)
                   if (known and traded_cost > 1e-9) else None)
        # The position's Entry / Exit MC are AVERAGES on one supply (see
        # `_supply_for`); the first buy's and last sell's own caps are kept
        # under their own names for the readers that mean exactly those
        # moments (how the wallet ENTERS, the first-buy record).
        supply, supply_src = _supply_for(token, replay, market)
        entry_market = _avg_market(replay, "buy", supply, supply_src)
        exit_market = _avg_market(replay, "sell", supply, supply_src)
        first_buy_market = (_trade_market(first_buy["trade"], market)
                            if first_buy else {})
        last_sell_market = (_trade_market(last_sell["trade"], market)
                            if last_sell else {})

        # Realised against WHAT? A bag whose cost was never known cannot
        # produce a realised result: selling it for $900 is $900 of proceeds
        # and an unknown profit, and reporting that as 0 would say the wallet
        # broke even on a trade nobody priced. The proceeds are carried in
        # `unbacked_proceeds_usd`, where they read as what they are.
        backed = bool(p.priced_sells and p.priced_buys)
        realised_state = ("not_measured" if not p.sells else
                          "measured" if backed and p.priced_sells == p.sells
                          and not p.unbacked_proceeds_usd else
                          "insufficient" if not backed else "partial")
        realised_why = (None if backed else
                        "nothing this position was sold from carried a known "
                        "cost, so the profit on it is unknown — the proceeds "
                        "are reported separately")
        books[token] = {
            "token": token, "symbol": syms.get(token),
            "position": p, "events": replay,
            "qty": p.qty, "open": p.is_open,
            "invested_usd": p.invested_usd or None,
            "cost_basis_usd": p.cost_basis_usd if p.qty else 0.0,
            "avg_entry_usd": p.avg_entry_usd,
            "avg_exit_usd": p.avg_exit_usd,
            "realised_usd": p.realised_usd if backed else None,
            "realised_state": realised_state,
            "realised_why": realised_why,
            "unbacked_proceeds_usd": p.unbacked_proceeds_usd or None,
            "unrealised_usd": unrealised,
            "value_usd": value,
            "held_state": held_state,
            "held_qty": held_qty,
            "held_note": ("the ledger still counts this bag, and the wallet's "
                          "current holdings do not contain it — sold or sent "
                          "in history RayTrack has not read"
                          if held_state == "not_held" else
                          "valued on the quantity the wallet holds now, which "
                          "is less than its trades account for"
                          if held_state == "partly_held" else None),
            "price_usd": price,
            "price_state": m.get("state") or "not_measured",
            "price_at": m.get("ts"),
            "price_age": m.get("age"),
            "price_source": m.get("source"),
            "mcap_usd": m.get("mcap_usd"),
            "liq_usd": m.get("liq_usd"),
            "entry_market": entry_market,
            "exit_market": exit_market,
            "first_buy_market": first_buy_market,
            "last_sell_market": last_sell_market,
            "mcap_supply": supply,
            "mcap_supply_source": supply_src,
            "traded_high": _traded_high(replay, supply),
            "last_event_ts": max((e.get("ts") or 0) for e in replay) or None,
            "buys": p.buys, "sells": p.sells,
            "priced_buys": p.priced_buys, "priced_sells": p.priced_sells,
            "cost_coverage": p.cost_coverage,
            "first_buy_ts": p.first_entry_ts,
            "last_buy_ts": p.last_entry_ts,
            "last_sell_ts": p.last_exit_ts,
            "hold_seconds": (p.holding_seconds if not p.is_open else
                             (now - p.first_entry_ts) if p.first_entry_ts
                             else None),
            "unpriced_exits": p.unpriced_exits,
            "evidence": p.evidence or None,
            "roi_pct": roi,
            # Section 31: what left by transfer rather than by sale.
            "transfers_out": p.transfers_out,
            "transferred_out_qty": p.transferred_out_qty or None,
            "transferred_cost_usd": (p.transferred_cost_usd
                                     if p.transfers_out else None),
            "internal_transfers": internal_moves,
            "closed_by": closed_by,
            "transfer_note": (
                None if not moved_out else
                ("sent to a linked wallet (same operator group) — a transfer, "
                 "not a sale: its cost left the bag, nothing was realised and "
                 "it is never graded"
                 if internal_moves == len(moved_out) else
                 "sent to another wallet — a transfer, not a sale: its cost "
                 "left the bag, nothing was realised and it is never graded")),
        }
        for e in replay:
            # The wallet-wide event list stays TRADES: every period, the
            # trade ledger and the activity readers count buys and sells,
            # and a transfer is neither. The per-token replay keeps it.
            if e["side"] not in ("buy", "sell"):
                continue
            events.append({**e, "token": token, "symbol": syms.get(token)})

    events.sort(key=lambda e: (e.get("ts") or 0))

    open_books = [b for b in books.values() if b["open"]]
    closed_books = [b for b in books.values() if not b["open"]]
    valued = [b for b in open_books if b["value_usd"] is not None]
    gone = [b for b in open_books if b.get("held_state") == "not_held"]
    unvalued = [b for b in open_books
                if b["value_usd"] is None and b.get("held_state") != "not_held"]

    realised_total = sum((b["realised_usd"] or 0) for b in books.values())
    any_realised = any(b["realised_usd"] is not None for b in books.values())
    # Positions that were sold but never had a cost: their proceeds are real
    # and their profit is not knowable. Counted, so the page can say how much
    # of the realised total is missing rather than implying none is.
    unknown_cost = sum(1 for b in books.values()
                       if b["realised_state"] == "insufficient")
    unrealised_total = sum(b["unrealised_usd"] or 0 for b in valued)

    return {
        "chain": chain, "wallet": addr, "now": now,
        "books": books, "events": events,
        "trades": trades, "truncated": got["truncated"],
        "truncated_after_ts": got.get("truncated_after_ts"),
        "market": market, "symbols": syms,
        "totals": {
            "value_usd": sum(b["value_usd"] for b in valued) if valued else None,
            "valued_positions": len(valued),
            "unvalued_positions": len(unvalued),
            "not_held_positions": len(gone) if held is not None else None,
            "holdings_reconciled": held is not None,
            # None when there is no open position: "$0 of cost" was printed
            # for wallets RayTrack had simply never seen trade (v36).
            "cost_basis_usd": (sum(b["cost_basis_usd"] or 0 for b in open_books)
                               if open_books else None),
            "invested_usd": sum(b["invested_usd"] or 0 for b in books.values()),
            "realised_usd": realised_total if any_realised else None,
            "unrealised_usd": unrealised_total if valued else None,
            "total_pnl_usd": ((realised_total if any_realised else 0)
                              + unrealised_total) if (any_realised or valued)
                             else None,
            "unbacked_proceeds_usd": sum(b["unbacked_proceeds_usd"] or 0
                                         for b in books.values()) or None,
            "positions_without_cost": unknown_cost or None,
            "open_positions": len(open_books),
            "closed_positions": len(closed_books),
            "tokens": len(books),
            "trades": len(trades),
            "buys": sum(1 for t in trades if t["side"] == "buy"),
            "sells": sum(1 for t in trades if t["side"] == "sell"),
            "priced_trades": sum(1 for t in trades if t.get("usd") is not None),
            "first_trade_ts": trades[0]["ts"] if trades else None,
            "last_trade_ts": trades[-1]["ts"] if trades else None,
            # Section 31. Transfers out are not trades and are not counted
            # in `trades`, `buys` or `sells` above; they are counted here.
            "transfers_out": len(sent),
            "internal_transfers": sum(1 for t in sent if t.get("internal")),
            "transferred_positions": sum(1 for b in books.values()
                                         if b.get("closed_by") == "transfer"),
            # False when the transfer read FAILED: "no transfer" would then
            # be a claim made from our own failure.
            "transfers_read": transfers_read,
        },
    }


# ------------------------------------------------------- completed positions --

def closed_positions(book: dict) -> dict:
    """Every COMPLETED position -- one round trip, flat to flat -- from the
    replay already computed. No new accounting: each figure is a sum of the
    `realised_here` the replay produced, so a position here and the same
    sells in the horizon table are one arithmetic.

    Why round trips rather than the per-token book: a token bought, sold out,
    and bought again months later is two decisions, and folding them into one
    "position" let one lucky re-entry hide a loss (or the reverse). A trade
    sequence opens a position at the first buy into an empty bag and closes
    it at the sell that empties it, by the same dust rule `Position.is_open`
    uses.

    THE NAMES ARE DELIBERATE. This codebase already says "win" for three
    different things -- a sell that realised a profit (`winning_trades`), a
    token that reached 2x after an alert (`wallet_evaluator`), and an alert
    that went up (`wallet_perf`). Everything here is a POSITION: a
    `winning_position` is a completed round trip whose realised result is
    positive, and nothing else.

    A position is GRADED only when its result is fully known: it had a priced
    buy and every sell in it realised a figure. A sell nobody could price
    still takes its cost out of the bag (`intel/positions.py`) and realises
    UNKNOWN -- so a position containing one is `partial`, counted, and never
    graded on the part that happened to be priced. A sell from a bag opened
    before the visible history (`orphan_exits`) is not a position at all:
    there is no entry to measure it against.
    """
    rows: list = []
    transferred: list = []
    orphans = 0
    for token, b in (book.get("books") or {}).items():
        trips, lost = _round_trips(b)
        orphans += lost
        for evs, end in trips:
            if end == TRIP_OPEN:
                continue
            cyc = _trip_sums(token, b, evs)
            if end == TRIP_TRANSFERRED:
                transferred.append(_finish_transferred(cyc, evs[-1].get("ts")))
            else:
                rows.append(_finish_position(cyc, evs[-1].get("ts")))
    rows.sort(key=lambda r: (r["closed_ts"] or 0, r["token"]))
    transferred.sort(key=lambda r: (r["closed_ts"] or 0, r["token"]))
    return {"rows": rows, "orphan_exits": orphans, "transferred": transferred}


#: How a round trip ended (`_round_trips`): sold flat, emptied by a
#: transfer (section 31: never graded), or still open.
TRIP_SOLD, TRIP_TRANSFERRED, TRIP_OPEN = "sold", "transferred", "open"


def _round_trips(b: dict) -> tuple:
    """ONE token book's events cut into ROUND TRIPS -- the one rule
    `closed_positions` and `outcomes` both read, so "a position" means the
    same thing in a win rate and in the list of wins and losses.

    A trip opens at the first buy into an empty bag and ends at the sell (or
    the transfer out, section 31) that empties it, by the dust rule
    `Position.is_open` uses; the trailing trip that never emptied is OPEN.
    A sell before any buy (`orphan_exits`) is no trip: there is no entry to
    measure it against. Returns ([(events, end)], orphan sells)."""
    trips: list = []
    cur = None
    orphans = 0
    bought_total = 0.0
    for e in b.get("events") or []:
        side = e["side"]
        if side == "buy":
            bought_total += e["qty"] or 0.0
            if cur is None:
                cur = []
            cur.append(e)
        elif side in ("sell", "transfer_out"):
            if cur is None:
                orphans += int(side == "sell")
                continue
            cur.append(e)
            if (e.get("qty_after") or 0.0) <= max(1e-9, bought_total * 1e-9):
                trips.append((cur, TRIP_SOLD if side == "sell"
                              else TRIP_TRANSFERRED))
                cur = None
    if cur:
        trips.append((cur, TRIP_OPEN))
    return trips, orphans


def _trip_sums(token: str, b: dict, evs: list) -> dict:
    """One round trip's sums, from the replay's own per-event figures -- no
    new accounting: realised is the `realised_here` each sell produced."""
    cyc = {"token": token, "symbol": b.get("symbol"),
           "opened_ts": evs[0].get("ts") if evs else None, "cost_usd": 0.0,
           "buys": 0, "priced_buys": 0, "sells": 0,
           "proceeds_usd": 0.0, "realised": [],
           "ungraded_sells": 0, "transfers_out": 0,
           "internal_transfers": 0,
           "transferred_cost_usd": 0.0}
    for e in evs:
        if e["side"] == "buy":
            cyc["buys"] += 1
            if e.get("usd") is not None:
                cyc["cost_usd"] += e["usd"]
                cyc["priced_buys"] += 1
        elif e["side"] == "transfer_out":
            # Section 31: tokens that LEFT, not sold. The cost they took with
            # them is not capital this round trip traded, so a later sale is
            # graded over the cost that stayed. A round trip that a transfer
            # EMPTIED is not a completed trade at all: it is listed apart
            # (`transferred`), never graded, never in a win rate, never in a
            # "last 100".
            cyc["transfers_out"] += 1
            cyc["transferred_cost_usd"] += max(
                0.0, (e.get("cost_before") or 0.0)
                - (e.get("cost_after") or 0.0))
            if (e.get("trade") or {}).get("internal"):
                cyc["internal_transfers"] += 1
        elif e["side"] == "sell":
            cyc["sells"] += 1
            if e.get("usd") is not None:
                cyc["proceeds_usd"] += e["usd"]
            if e.get("realised_here") is None:
                cyc["ungraded_sells"] += 1
            else:
                cyc["realised"].append(e["realised_here"])
    return cyc


def _finish_transferred(c: dict, closed_ts) -> dict:
    """A round trip a TRANSFER emptied: listed, explained, never graded."""
    internal = bool(c["internal_transfers"])
    return {
        "token": c["token"], "symbol": c["symbol"],
        "opened_ts": c["opened_ts"], "closed_ts": closed_ts,
        "buys": c["buys"], "sells": c["sells"],
        "cost_usd": c["cost_usd"] if c["priced_buys"] else None,
        "transferred_cost_usd": (c["transferred_cost_usd"]
                                 if c["priced_buys"] else None),
        "transfers_out": c["transfers_out"],
        "internal": internal,
        "graded": False, "state": "transferred_out",
        "realised_usd": None, "return_pct": None,
        "why": ("the bag was sent to a linked wallet (same operator group); "
                "a transfer is not a sale, so this position has no result "
                "to grade" if internal else
                "the bag was sent to another wallet; a transfer is not a "
                "sale, so this position has no result to grade"),
    }


def _finish_position(c: dict, closed_ts) -> dict:
    graded = bool(c["sells"] and not c["ungraded_sells"] and c["cost_usd"] > 0
                  and c["realised"])
    realised = sum(c["realised"]) if graded else None
    # The cost this round trip actually TRADED: what went in, less what a
    # transfer took out (section 31). Equal to `cost_usd` with no transfer.
    traded = c["cost_usd"] - c.get("transferred_cost_usd", 0.0)
    if graded and traded <= 1e-9:
        graded, realised = False, None
    return {
        "token": c["token"], "symbol": c["symbol"],
        "opened_ts": c["opened_ts"], "closed_ts": closed_ts,
        "hold_seconds": (max(0, closed_ts - c["opened_ts"])
                         if closed_ts and c["opened_ts"] else None),
        "buys": c["buys"], "sells": c["sells"],
        "cost_usd": c["cost_usd"] if c["priced_buys"] else None,
        "proceeds_usd": c["proceeds_usd"] or None,
        "cost_coverage": (c["priced_buys"] / c["buys"]) if c["buys"] else None,
        "graded": graded,
        "state": ("measured" if graded else
                  "partial" if c["realised"] else "unknown"),
        "why": ("" if graded else
                "no buy in this position carried a cost, so its result is "
                "unknown — never zero"
                if not c["priced_buys"] else
                "a sell in this position could not be priced — its cost still "
                "left the bag, its result did not arrive — so the position is "
                "known only in part and is not graded"),
        "realised_usd": realised,
        # Over the priced cost that went in. A bag bought partly in trades
        # nobody could price realises over the priced share only (v36), so
        # this is the return on the money that is actually accounted for.
        # Less any cost a transfer took out, which earned nothing here.
        "return_pct": (100.0 * realised / traded) if graded else None,
        "traded_cost_usd": traded if c["priced_buys"] else None,
        "transfers_out": c.get("transfers_out", 0),
    }


def _mean(values: list) -> float | None:
    return (sum(values) / len(values)) if values else None


def _position_stats(positions: list) -> dict:
    """Per-POSITION statistics over a set of completed positions.

    Pure, and only over GRADED positions for anything about money: an
    ungraded position is counted (`ungraded_positions`) so a reader can see
    how much of the record the figures leave out, and never folded in as a
    zero. Every ratio that has no denominator is None with no fallback --
    a profit factor with no losing position is UNDEFINED, not infinite and
    not zero, and the note beside it says so.
    """
    graded = [p for p in positions if p["graded"]]
    pnl = [p["realised_usd"] for p in graded]
    rets = [p["return_pct"] for p in graded]
    wins = [v for v in pnl if v > 0]
    losses = [v for v in pnl if v < 0]
    win_rets = [p["return_pct"] for p in graded if p["realised_usd"] > 0]
    loss_rets = [p["return_pct"] for p in graded if p["realised_usd"] < 0]
    total = sum(pnl) if pnl else None
    holds = [p["hold_seconds"] for p in positions
             if p.get("hold_seconds") is not None]

    # Drawdown on the CUMULATIVE REALISED series, in the order the positions
    # closed, starting from zero so an opening loss is a drawdown too. As a
    # share of the capital those positions put in, because the series has no
    # equity base to be a percentage of -- the ledger records trades, not a
    # balance history -- and a drawdown in dollars alone ranks every small
    # wallet as the steadiest.
    cum = peak = dd = 0.0
    streak = longest = 0
    for p in graded:                    # already in close order
        cum += p["realised_usd"]
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
        if p["realised_usd"] < 0:
            streak += 1
            longest = max(longest, streak)
        else:
            streak = 0
    capital = sum((p.get("traded_cost_usd", p["cost_usd"]) or 0.0)
                  for p in graded)

    by_token: dict = {}
    syms: dict = {}
    for p in graded:
        by_token[p["token"]] = by_token.get(p["token"], 0.0) + p["realised_usd"]
        syms.setdefault(p["token"], p.get("symbol"))
    profitable = sum(1 for v in by_token.values() if v > 0)
    losing = sum(1 for v in by_token.values() if v < 0)
    ranked = sorted(pnl, reverse=True)
    best = ranked[0] if ranked else None
    best_tok = (max(by_token.items(), key=lambda kv: (kv[1], kv[0]))
                if by_token else None)
    # DOWNSIDE DEVIATION: the root mean square of the graded returns below
    # zero, over EVERY graded position (a win contributes 0). It is how far
    # the bad trades go, which a win rate cannot say: two wallets losing 40%
    # of the time, one cutting at -10% and one riding to -90%. A wallet with
    # graded positions and no loss has a MEASURED 0 -- nothing went below
    # zero -- the same reasoning as MAE's 0.0; with nothing graded it is
    # None, unknown.
    downside = ((sum(min(r, 0.0) ** 2 for r in rets) / len(rets)) ** 0.5
                if rets else None)

    return {
        "closed_positions": len(positions),
        "graded_positions": len(graded),
        "ungraded_positions": len(positions) - len(graded),
        "winning_positions": len(wins),
        "losing_positions": len(losses),
        "breakeven_positions": len(graded) - len(wins) - len(losses),
        "position_win_rate": (round(100.0 * len(wins) / len(graded), 1)
                              if graded else None),
        "realised_positions_usd": total,
        "graded_cost_usd": capital or None,
        # Return on the capital the graded positions put in -- the ROI the
        # positions themselves earned, never mixed with unrealised value.
        "graded_roi_pct": (round(100.0 * total / capital, 1)
                           if graded and capital else None),
        "profit_factor": (round(sum(wins) / abs(sum(losses)), 2)
                          if losses else None),
        "profit_factor_note": (
            None if losses else
            "no graded position yet" if not graded else
            "no losing position — undefined, not infinite"),
        "expectancy_usd": _mean(pnl),
        "expectancy_pct": _mean(rets),
        "avg_win_usd": _mean(wins), "median_win_usd": _median(wins),
        "avg_loss_usd": _mean(losses), "median_loss_usd": _median(losses),
        "avg_win_pct": _mean(win_rets), "median_win_pct": _median(win_rets),
        "avg_loss_pct": _mean(loss_rets), "median_loss_pct": _median(loss_rets),
        "max_gain_pct": max(win_rets) if win_rets else None,
        "max_loss_pct": min(loss_rets) if loss_rets else None,
        "avg_return_pct": _mean(rets), "median_return_pct": _median(rets),
        "max_drawdown_usd": dd if graded else None,
        "max_drawdown_pct_of_capital": (round(100.0 * dd / capital, 1)
                                        if graded and capital else None),
        "longest_loss_streak": longest if graded else None,
        "avg_hold_seconds": _mean(holds),
        "median_hold_seconds": _median(holds),
        "min_hold_seconds": min(holds) if holds else None,
        "max_hold_seconds": max(holds) if holds else None,
        "graded_tokens": len(by_token),
        "profitable_tokens": profitable if by_token else None,
        "profitable_tokens_pct": (round(100.0 * profitable / len(by_token), 1)
                                  if by_token else None),
        # Per TOKEN, all its graded round trips summed: a token traded five
        # times at a small loss each is one losing token, not five.
        "losing_tokens": losing if by_token else None,
        "losing_tokens_pct": (round(100.0 * losing / len(by_token), 1)
                              if by_token else None),
        "best_token": ({"token": best_tok[0], "symbol": syms.get(best_tok[0]),
                        "usd": best_tok[1]} if best_tok else None),
        # The best TOKEN's share of the realised total -- the per-token twin
        # of `outlier_share_pct`, which one lucky token traded in several
        # clips would escape. The same rule: only while both are profits.
        "best_token_share_pct": (
            round(100.0 * best_tok[1] / total, 1)
            if (best_tok and total and total > 0 and best_tok[1] > 0)
            else None),
        # REALISED WITHOUT ITS BEST TOKEN (owner, 2026-10-25: "9 rugs and 1
        # lucky 50x"): every graded round trip in the single most profitable
        # token taken out. The per-token twin of `pnl_excl_best_usd`; None
        # with one graded token (nothing would be left to judge).
        "realised_ex_top1_usd": ((total - best_tok[1])
                                 if best_tok and len(by_token) > 1 else None),
        "downside_deviation_pct": (round(downside, 2)
                                   if downside is not None else None),
        # What is left when the luckiest trade is taken away. Undefined when
        # nothing would be left: "excluding its only position, it made $0"
        # is a claim about positions that do not exist.
        "pnl_excl_best_usd": (total - best) if len(graded) > 1 else None,
        "pnl_excl_top3_usd": ((total - sum(ranked[:3])) if len(graded) > 3
                              else None),
        # The best position's share of the realised total. Only meaningful
        # while both are profits: a best trade of +$50 against a total of
        # -$400 is not "12% dependence", it is a losing wallet.
        "outlier_share_pct": (round(100.0 * best / total, 1)
                              if (total and total > 0 and best and best > 0)
                              else None),
        "best_position": (_pos_ref(max(graded, key=lambda p: p["realised_usd"]))
                          if graded else None),
        "worst_position": (_pos_ref(min(graded, key=lambda p: p["realised_usd"]))
                           if graded else None),
    }


def _pos_ref(p: dict) -> dict:
    return {"token": p["token"], "symbol": p.get("symbol"),
            "usd": p["realised_usd"], "return_pct": p["return_pct"],
            "closed_ts": p["closed_ts"]}


# ------------------------------------------------------------- the horizons --

def horizons(book: dict, wanted=None, observed_from: int | None = None,
             history_complete: bool = False) -> dict:
    """Realised, unrealised and total over each period, from one replay.

    Sliced from the events already computed rather than re-read per window --
    five reads that differ only in a cutoff is the shape `wallet_perf.windows`
    already fixed once.

    A window the ledger cannot cover is INSUFFICIENT and says how many days it
    actually holds. That is the whole of the 30D/60D rule: a wallet with 41
    days of recorded trades has no 60-day figure, and answering with its
    41-day figure under a 60D label is the substitution this brief forbids.

    `observed_from` is when RAYTRACK started being able to see this wallet --
    when tracking began, or the first time it was seen at all -- and it is not
    the same as its first recorded trade. A wallet streamed for thirty days
    that traded on day four HAS a thirty-day figure; judging coverage by the
    first trade would mark it insufficient for the crime of not trading
    immediately.

    `history_complete` is the other side of the same rule. When a backfill
    read a wallet's WHOLE history (it reached the wallet's first transaction,
    not an age bound), there is nothing before `observed_from` to miss: a
    four-day-old wallet's 60 days ARE its four days, fully seen. Refusing the
    figure then would call complete evidence insufficient.

    Beside the trade figures, every window carries the PER-POSITION record
    (`_position_stats`): completed positions that CLOSED inside it. And one
    window is counted rather than dated -- `last100`, the last hundred
    completed positions -- refused the same way when fewer exist, because
    37 positions under a "last 100" label is the 60D-answered-with-30D
    substitution wearing a count instead of a date.

    A TRUNCATED book (more trades than the MAX_TRADES backstop) is missing
    its NEWEST trades, and every window here ends now -- so every window is
    refused, figures and all, with the reason. Answering from the older
    trades is exactly the silent wrong answer the old 5,000 cap produced.
    """
    now = book.get("now") or _now()
    events = book.get("events") or []
    books = book.get("books") or {}
    first = observed_from or (book.get("totals") or {}).get("first_trade_ts")
    cp = closed_positions(book)
    closed = cp["rows"]
    moved = cp.get("transferred") or []
    out: dict = {}

    for name in (wanted or (*HORIZONS, *COUNT_WINDOWS)):
        count = COUNT_WINDOWS.get(name)
        if count:
            # The last N by CLOSE time; the trade figures beside them span
            # from the oldest of those positions' first buys, so the window
            # is the same kind of slice as a dated one.
            in_window = closed[-count:]
            cut = (min((p["opened_ts"] or 0) for p in in_window)
                   if in_window else now + 1)
        else:
            cut = cutoff(name, now)
            in_window = [p for p in closed
                         if cut is None or (p["closed_ts"] or 0) >= cut]
        rows = [e for e in events if cut is None or (e.get("ts") or 0) >= cut]
        sells = [e for e in rows if e["side"] == "sell"]
        buys = [e for e in rows if e["side"] == "buy"]
        realised_rows = [e["realised_here"] for e in sells
                         if e.get("realised_here") is not None]
        realised = sum(realised_rows) if realised_rows else None

        # Open positions this window actually touched. A position bought two
        # years ago and untouched since is not part of "what did it do in the
        # last 30 days", and folding its unrealised P&L in would make every
        # window report the same number.
        touched = {e["token"] for e in rows}
        open_now = [b for b in books.values()
                    if b["open"] and b["token"] in touched]
        valued = [b for b in open_now if b["unrealised_usd"] is not None]
        unrealised = sum(b["unrealised_usd"] for b in valued) if valued else None

        wins = [r for r in realised_rows if r > 0]
        losses = [r for r in realised_rows if r < 0]
        volume = sum(abs(e["usd"]) for e in rows if e.get("usd") is not None)
        # Only sells with a KNOWN result can be the best or the worst. A sell
        # from a bag whose cost was never known realises None, and comparing
        # it raised TypeError the first time a wallet had both kinds -- which
        # every backfilled wallet has, because history starts mid-position.
        graded = [e for e in sells if e.get("realised_here") is not None]
        best = max(graded, key=lambda e: e["realised_here"], default=None)
        worst = min(graded, key=lambda e: e["realised_here"], default=None)

        days_held = None if not first else max(0.0, (now - first) / DAY)
        wanted_days = (None if count else
                       (_window_secs(name) / DAY) if _window_secs(name) else None)
        covers = True
        if book.get("truncated"):
            state, covers = "insufficient", False
            cut_at = book.get("truncated_after_ts")
            why = (f"{name.upper()} unavailable — RayTrack holds more than "
                   f"{MAX_TRADES:,} trades for this wallet and read the oldest "
                   f"{MAX_TRADES:,}"
                   + (f" (to {time.strftime('%Y-%m-%d', time.gmtime(cut_at))})"
                      if cut_at else "")
                   + ", so every period ending now is missing its newest "
                     "trades. Nothing is shown rather than a wrong figure.")
        elif not rows:
            state, why = "not_measured", "no recorded trade in this period"
        elif count and len(in_window) < count and history_complete:
            state, why = "measured", (
                f"the wallet's whole history was read — it has completed "
                f"{len(in_window)} positions, so this window covers all of them")
        elif count and len(in_window) < count:
            state, covers = "insufficient", False
            why = (f"{name.upper()} unavailable — RayTrack has seen this wallet "
                   f"complete {len(in_window)} positions, not {count}. The "
                   f"figures shown cover those {len(in_window)}.")
        elif history_complete and wanted_days and days_held is not None \
                and days_held < wanted_days:
            state, why = "measured", (
                f"the wallet's whole history was read — it is "
                f"{days_held:.0f} days old, so this period covers all of it")
        elif wanted_days and days_held is not None and days_held < wanted_days:
            # Said the way the brief asks for it: unavailable FIRST, then the
            # reason, then what the figure actually covers. A 60-day label over
            # a 41-day figure is the substitution this whole section exists to
            # refuse, so the period it really spans leads the sentence.
            state, covers = "insufficient", False
            why = (f"{name.upper()} unavailable — RayTrack has been able to "
                   f"see this wallet for {days_held:.0f} days, not "
                   f"{wanted_days:.0f}. The figures shown cover those "
                   f"{days_held:.0f} days.")
        else:
            state, why = "measured", ""

        row = {
            "horizon": name, "since_ts": cut, "state": state, "why": why,
            "covers_full_period": covers,
            "truncated": bool(book.get("truncated")),
            "days_covered": None if days_held is None else round(days_held, 1),
            "days_requested": wanted_days,
            "positions_requested": count,
            "realised_usd": realised,
            "realised_state": ("not_measured" if not sells else
                               "measured" if len(realised_rows) == len(sells)
                               else "partial"),
            "unrealised_usd": unrealised,
            "unrealised_state": ("not_measured" if not open_now else
                                 "measured" if len(valued) == len(open_now)
                                 else "partial"),
            "total_pnl_usd": (None if realised is None and unrealised is None
                              else (realised or 0) + (unrealised or 0)),
            "volume_usd": volume or None,
            "volume_coverage": (round(
                sum(1 for e in rows if e.get("usd") is not None) / len(rows), 3)
                if rows else None),
            "buys": len(buys), "sells": len(sells),
            # How many of those sells produced a result at all: a sell from a
            # bag whose cost was never seen realises UNKNOWN. A provider's
            # 30-day figure counts those too, which is most of why the two
            # disagree -- and the reconciliation needs the number to say so.
            "graded_sells": len(realised_rows),
            "tokens": len(touched),
            "winning_trades": len(wins), "losing_trades": len(losses),
            "win_rate": (round(100.0 * len(wins) / len(realised_rows), 1)
                         if realised_rows else None),
            "avg_trade_usd": (sum(realised_rows) / len(realised_rows)
                              if realised_rows else None),
            "median_trade_usd": _median(realised_rows),
            "best_trade": ({"token": best["token"], "symbol": best.get("symbol"),
                            "usd": best["realised_here"], "ts": best["ts"]}
                           if best else None),
            "worst_trade": ({"token": worst["token"],
                             "symbol": worst.get("symbol"),
                             "usd": worst["realised_here"], "ts": worst["ts"]}
                            if worst else None),
            "max_position_cost_usd": max(
                [e["cost_after"] for e in rows] + [0.0]) or None,
            # Open positions this window touched, and round trips a TRANSFER
            # emptied inside it -- counted, never graded (section 31).
            "open_positions": len(open_now),
            "transferred_out_positions": sum(
                1 for p in moved
                if cut is None or (p["closed_ts"] or 0) >= cut),
            # Deliberately not computed. Turnover needs the capital that was
            # available, and a wallet's balance history is not something this
            # bot records -- a ratio against cost basis would be a different
            # number wearing the name.
            "turnover": None,
            "turnover_note": ("not measured — turnover needs a capital base, "
                              "and no balance history is recorded"),
            **_position_stats(in_window),
        }
        if row["truncated"]:
            # Refused means refused: every figure is withheld, not just
            # relabelled, so no reader can sort or sum a wrong number.
            keep = {"horizon", "since_ts", "state", "why", "covers_full_period",
                    "truncated", "days_covered", "days_requested",
                    "positions_requested", "turnover_note",
                    "profit_factor_note"}
            row = {k: (v if k in keep else None) for k, v in row.items()}
        out[name] = row
    return out


# ---------------------------------------------------------------- outcomes --

def outcomes(book: dict, *, order_by: str = "pnl", limit: int = 10,
             since: int | None = None, min_capital: float | None = None) -> dict:
    """Wins and losses, from realised results only: ONE ROW PER ROUND TRIP
    (`_round_trips`, the cut `closed_positions` makes), never per token.

    Reported (the wallet-pages QA, 2026-10-15): a wallet that traded each of
    12 tokens three or four times read "32 won / 8 lost", "Worst position
    -$180" -- and, two panels down, "No position has been sold at a loss
    that could be priced", with a Wins & losses table of winners only. This
    list summed every trip in a token into one row, every token netted a
    profit, and the eight losing trips vanished inside them: "position" meant
    a round trip in the win rate and a token here. A re-entry is a second
    decision (`closed_positions`), so it is a second row.

    An open position is NOT a win. It may be up, it may be a bag, and a page
    that ranks it beside realised results is inviting somebody to read an
    unsold position as money made. The OPEN trip's sells so far are a row
    (`still_open`, "part open"); its bag is in the positions section.

    Each row carries `_trip` (the trip's events and windows) for
    `wallet_terminal.outcomes_for`, which pops it before serving.
    """
    rows = []
    for b in (book.get("books") or {}).values():
        supply, src = b.get("mcap_supply"), b.get("mcap_supply_source")
        trips, _ = _round_trips(b)
        for evs, end in trips:
            c = _trip_sums(b["token"], b, evs)
            # Realised against a known cost only (`ledger`'s `backed`): a
            # trip with no priced buy, or no sell that realised a figure,
            # has no realised result to list -- unknown, never zero.
            if not c["priced_buys"] or not c["realised"]:
                continue
            sells = [e for e in evs if e["side"] == "sell"]
            last_sell_ts = max((e.get("ts") or 0) for e in sells) or None
            # The custom query: only results realised since a date, and only
            # positions that put at least this much in. Filters, never a new
            # sum.
            if since and (last_sell_ts or 0) < since:
                continue
            if min_capital and (c["cost_usd"] or 0) < min_capital:
                continue
            realised = sum(c["realised"])
            # The cost that stayed to be traded: a part sent away by transfer
            # took its cost with it and earned nothing here (section 31).
            traded = c["cost_usd"] - c["transferred_cost_usd"]
            first_buy = next((e for e in evs if e["side"] == "buy"), None)
            is_open = end == TRIP_OPEN
            entry_market = _avg_market(evs, "buy", supply, src)
            exit_market = _avg_market(evs, "sell", supply, src)
            first_ts = c["opened_ts"]
            last_ts = max((e.get("ts") or 0) for e in evs) or None
            now = int(book.get("now") or _now())
            trip = {"token": b["token"], "symbol": b.get("symbol"),
                    "events": evs, "open": is_open,
                    "first_buy_ts": first_ts, "last_event_ts": last_ts,
                    "last_sell_ts": last_sell_ts,
                    "mcap_supply": supply, "mcap_supply_source": src,
                    "traded_high": _traded_high(evs, supply),
                    "avg_entry_usd": entry_market.get("price_usd"),
                    "avg_exit_usd": exit_market.get("price_usd")}
            rows.append({
                "token": b["token"], "symbol": b.get("symbol"),
                "capital_usd": c["cost_usd"],
                "realised_usd": realised,
                # Every sell of the trip realised a figure, or only some.
                "realised_state": ("partial" if c["ungraded_sells"]
                                   else "measured"),
                "roi_pct": (100.0 * realised / traded
                            if traded > 1e-9 else None),
                "transferred_cost_usd": c["transferred_cost_usd"] or None,
                # The entry's own transaction, so the wallet page can join
                # the stored entry-quality row of exactly that buy -- not
                # whichever buy of the token happened to be measured.
                "first_buy_tx": ((first_buy.get("trade") or {}).get("tx_hash")
                                 if first_buy else None),
                # AVERAGES on one supply (`_avg_market`) over THIS trip's
                # trades: Exit / Entry is the price ratio its ROI is made of.
                "entry_mcap": entry_market.get("mcap_usd"),
                "entry_mcap_basis": entry_market.get("basis"),
                "entry_mcap_kind": entry_market.get("kind"),
                "exit_mcap": exit_market.get("mcap_usd"),
                "exit_mcap_basis": exit_market.get("basis"),
                "exit_mcap_kind": exit_market.get("kind"),
                "avg_entry_usd": trip["avg_entry_usd"],
                "avg_exit_usd": trip["avg_exit_usd"],
                # Filled by `peak_caps` (wallet_terminal.outcomes_for): the
                # highest reading over THIS trip's holding window, never
                # below a cap it traded at.
                "peak_mcap": None, "peak_mcap_note": None,
                "peak_mcap_kind": None,
                "hold_seconds": ((now - first_ts) if is_open and first_ts
                                 else (max(0, last_ts - first_ts)
                                       if last_ts and first_ts else None)),
                "first_buy_ts": first_ts,
                "last_sell_ts": last_sell_ts,
                "buys": c["buys"], "sells": c["sells"],
                "still_open": is_open,
                "unrealised_usd": b["unrealised_usd"] if is_open else None,
                "_trip": trip,
            })

    keys = {"pnl": lambda r: r["realised_usd"] or 0,
            "roi": lambda r: r["roi_pct"] if r["roi_pct"] is not None else 0,
            "capital": lambda r: r["capital_usd"] or 0}
    key = keys.get(order_by, keys["pnl"])
    wins = sorted([r for r in rows if (r["realised_usd"] or 0) > 0],
                  key=key, reverse=True)[:limit]
    losses = sorted([r for r in rows if (r["realised_usd"] or 0) < 0],
                    key=lambda r: key(r))[:limit]
    return {"wins": wins, "losses": losses, "order_by": order_by,
            "measured": len(rows),
            "note": ("Realised results only. An open position is not a win "
                     "until it is sold, and is listed under positions.")}


def window(book: dict, since: int | None, until: int | None = None) -> dict:
    """P&L over a CUSTOM window, from the same replay `horizons` slices.

    The wallet page's custom range. The same rules as a named period:
    realised only from sells whose cost was seen; proceeds from sells whose
    cost was NOT seen are counted as proceeds, never as profit; and
    unrealised is measured only for a window that ends now -- the ledger
    holds no price history of what the wallet held last month.
    """
    now = book.get("now") or _now()
    end = min(int(until), now) if until else now
    events = book.get("events") or []
    books = book.get("books") or {}
    rows = [e for e in events
            if (since is None or (e.get("ts") or 0) >= since)
            and (e.get("ts") or 0) <= end]
    sells = [e for e in rows if e["side"] == "sell"]
    buys = [e for e in rows if e["side"] == "buy"]
    graded = [e for e in sells if e.get("realised_here") is not None]
    realised_rows = [e["realised_here"] for e in graded]
    ends_now = until is None or end >= now - 60
    touched = {e["token"] for e in rows}
    valued = [b for b in books.values() if b["open"] and b["token"] in touched
              and b["unrealised_usd"] is not None]
    unrealised = (sum(b["unrealised_usd"] for b in valued)
                  if (ends_now and valued) else None)
    realised = sum(realised_rows) if realised_rows else None
    best = max(graded, key=lambda e: e["realised_here"], default=None)
    worst = min(graded, key=lambda e: e["realised_here"], default=None)

    def exit_row(e):
        return ({"token": e.get("token"), "symbol": e.get("symbol"),
                 "usd": e["realised_here"], "ts": e.get("ts")} if e else None)

    return {
        "since_ts": since, "until_ts": end,
        "buys": len(buys), "sells": len(sells), "graded_sells": len(graded),
        "ungraded_sells": len(sells) - len(graded),
        "capital_usd": sum(e["usd"] for e in buys if e.get("usd") is not None) or None,
        "proceeds_usd": sum(e["usd"] for e in sells if e.get("usd") is not None) or None,
        "volume_usd": sum(abs(e["usd"]) for e in rows if e.get("usd") is not None) or None,
        "realised_usd": realised,
        "unrealised_usd": unrealised,
        "unrealised_why": ("" if ends_now else
                           "measured only for a window that ends now"),
        "total_pnl_usd": (None if realised is None and unrealised is None
                          else (realised or 0) + (unrealised or 0)),
        "win_rate": (round(100.0 * sum(1 for r in realised_rows if r > 0)
                           / len(realised_rows), 1) if realised_rows else None),
        "wins": sum(1 for r in realised_rows if r > 0),
        "losses": sum(1 for r in realised_rows if r < 0),
        "best_exit": exit_row(best), "worst_exit": exit_row(worst),
        "tokens": len(touched),
    }


@safe({})
def peak_caps(chain: str, book: dict, tokens: list | None = None, *,
              candles: dict | None = None, now: int | None = None) -> dict:
    """Each position's PEAK market cap: the highest reading over ITS holding
    window (first buy -> last event, or now while open), on the position's
    one supply, and never below a cap the wallet itself traded at.

    {token: {mcap_usd, kind, note}}, `kind` one of:
        candles   the highest stored candle high in the window (`candles`,
                  from `token_candles.read`) x the supply
        sampled   the highest stored snapshot in the window -- readings are
                  taken when something causes one, so the true high between
                  two of them is invisible, and the note says so
        at_least  the readings were lower or missing, so the peak is the
                  highest cap the wallet traded at -- the token demonstrably
                  got there, and the true high is at least that

    Reported (owner, 2026-10-10): Agency's row printed Peak $5.62M under an
    entry of $12.73M and an exit of $14.70M. The peak was the max snapshot
    cap since the EARLIEST first buy of ANY token in the book, with no end,
    on the snapshots' own supply -- three ways to disagree with the entry
    and exit beside it. One grouped read for every token.
    """
    books = book.get("books") or {}
    want = [t for t in (tokens if tokens is not None else list(books))
            if t in books][:MAX_TOKENS]
    if not want:
        return {}
    t_now = int(now or book.get("now") or _now())
    wins = {}
    for t in want:
        b = books[t]
        a = b.get("first_buy_ts")
        if not a:
            continue
        z = t_now if b.get("open") else (b.get("last_event_ts")
                                         or b.get("last_sell_ts") or a)
        wins[t] = (int(a), int(max(a, z)))
    snaps: dict = {}
    items = list(wins.items())
    for i in range(0, len(items), 200):
        part = items[i:i + 200]
        where = " OR ".join("(token=? AND ts>=? AND ts<=?)" for _ in part)
        params = [x for t, (a, z) in part for x in (t, a, z)]
        for r in engine.query(
                f"SELECT token, MAX(price_usd) AS px, MAX(mcap_usd) AS mc, "
                f"COUNT(*) AS n FROM token_performance_snapshots WHERE "
                f"chain=? AND ({where}) GROUP BY token",
                (chain, *params)) or []:
            snaps[r["token"]] = r
    candles = candles or {}
    out = {}
    for t in want:
        b = books[t]
        supply, src = b.get("mcap_supply"), b.get("mcap_supply_source")
        end = "now" if b.get("open") else "its last sell"
        s = snaps.get(t) or {}
        sampled = ((float(s["px"]) * supply) if (supply and s.get("px"))
                   else (float(s["mc"]) if s.get("mc") is not None else None))
        c = candles.get(t) or {}
        candle = (float(c["high"]) * supply
                  if (supply and c.get("high")) else None)
        floor_row = b.get("traded_high") or {}
        floor = floor_row.get("mcap_usd")
        best = max([v for v in (sampled, candle, floor) if v is not None]
                   or [None], key=lambda v: v or 0)
        if best is None:
            out[t] = {"mcap_usd": None, "kind": None,
                      "note": ("no reading and no priced trade in this "
                               "position's window")}
            continue
        on = f" times {src}" if supply and src else ""
        if candle is not None and best == candle:
            note = (f"the highest {c.get('tf')} candle high between this "
                    f"wallet's first buy and {end} (GeckoTerminal){on}")
            kind = "candles"
        elif sampled is not None and best == sampled and (
                floor is None or sampled >= floor):
            note = (f"highest SAMPLED reading between this wallet's first buy "
                    f"and {end}{on} — readings are taken when something "
                    f"causes one, so the true high may be higher")
            kind = "sampled"
        else:
            had = ("the readings in the window were lower"
                   if (sampled is not None or candle is not None)
                   else "no reading was stored in the window")
            note = (f"at least: the highest price this wallet itself traded "
                    f"at ({floor_row.get('side') or 'a trade'}){on}; {had}, "
                    f"so the true high is at least this")
            kind = "at_least"
        out[t] = {"mcap_usd": best, "kind": kind, "note": note}
    return out


# --------------------------------------------------------------- behaviour --

def behaviour(book: dict) -> dict:
    """How this wallet enters and how it exits, as distributions.

    Descriptive, never graded. §15 is explicit: no subjective "good" score --
    the numbers are the finding, and a reader who wants to know whether buying
    at a $90k cap is good can see the outcomes beside it.
    """
    books = (book.get("books") or {}).values()
    entries, liquidity, sizes, exits, holds, multiples, sell_shares = \
        [], [], [], [], [], [], []
    full_exits = partial_exits = 0

    for b in books:
        # HOW it enters: the first buy's own market, not the position's
        # average (which the outcome rows print) -- a distribution of where
        # this wallet gets in. A hand-built book may carry only the average.
        first = b.get("first_buy_market") or b["entry_market"]
        last = b.get("last_sell_market") or b["exit_market"]
        em = first.get("mcap_usd")
        if em:
            entries.append(em)
        if first.get("liq_usd"):
            liquidity.append(first["liq_usd"])
        if b["invested_usd"]:
            sizes.append(b["invested_usd"])
        if b["sells"]:
            # A bag whose last tokens LEFT by transfer was only partly sold:
            # the sells are an exit, the transfer is not (section 31).
            if b["open"] or b.get("closed_by") == "transfer":
                partial_exits += 1
            else:
                full_exits += 1
            xm = last.get("mcap_usd")
            if xm:
                exits.append(xm)
            if b["hold_seconds"] and not b["open"]:
                holds.append(b["hold_seconds"])
            if b["avg_entry_usd"] and b["avg_exit_usd"]:
                multiples.append(b["avg_exit_usd"] / b["avg_entry_usd"])
        for e in b["events"]:
            if e["side"] == "sell" and e["qty_before"] > 0:
                sell_shares.append(min(1.0, e["qty"] / e["qty_before"]))

    def below(limit):
        return sum(1 for e in entries if e < limit)

    bands = {}
    for label, limit in (("100k", 100_000), ("250k", 250_000),
                         ("500k", 500_000), ("1m", 1_000_000)):
        bands[label] = {"count": below(limit),
                        "pct": (round(100.0 * below(limit) / len(entries), 1)
                                if entries else None)}

    ladders = {}
    for label, floor in (("x2", 2.0), ("x3", 3.0), ("x5", 5.0),
                         ("x10", 10.0), ("x20", 20.0)):
        ladders[label] = sum(1 for m in multiples if m >= floor)

    return {
        "entry": {
            "measured": len(entries),
            "median_mcap": _median(entries),
            "avg_mcap": (sum(entries) / len(entries)) if entries else None,
            "median_liquidity": _median(liquidity),
            "avg_position_usd": (sum(sizes) / len(sizes)) if sizes else None,
            "median_position_usd": _median(sizes),
            "bands": bands,
            "note": ("Entry market caps are the reading recorded at the buy, "
                     "or that trade's price against the supply the latest "
                     "reading implies. Every row says which."),
        },
        "exit": {
            "measured": len(exits),
            "avg_hold_seconds": (sum(holds) / len(holds)) if holds else None,
            "median_hold_seconds": _median(holds),
            "avg_exit_mcap": (sum(exits) / len(exits)) if exits else None,
            "median_exit_mcap": _median(exits),
            "avg_sell_share": ((sum(sell_shares) / len(sell_shares))
                               if sell_shares else None),
            "full_exits": full_exits,
            "partial_exits": partial_exits,
            "typical_multiple": _median(multiples),
            "multiples_measured": len(multiples),
            "ladder": ladders,
            "largest_position_usd": max(sizes) if sizes else None,
            "note": ("Multiples are average exit over average entry, over the "
                     "priced trades only."),
        },
        "size": size_profile(book),
    }


# Position-size bands, in dollars put in: (key, floor, ceiling).
SIZE_BANDS: tuple = (("under_100", 0.0, 100.0), ("100_1k", 100.0, 1_000.0),
                     ("1k_10k", 1_000.0, 10_000.0),
                     ("10k_100k", 10_000.0, 100_000.0),
                     ("100k_plus", 100_000.0, None))


def _dist(values: list) -> dict:
    """avg / median / p90 / max with the sample. Nothing in it is None-for-0:
    an empty sample is n=0 with every figure None."""
    v = sorted(float(x) for x in values if x is not None)
    if not v:
        return {"n": 0, "avg": None, "median": None, "p90": None, "max": None}
    # Nearest-rank p90: a value that actually occurred, never interpolated.
    rank = max(1, -(-9 * len(v) // 10))
    return {"n": len(v), "avg": sum(v) / len(v), "median": _median(v),
            "p90": v[rank - 1], "max": v[-1]}


def size_profile(book: dict) -> dict:
    """How BIG this wallet trades, and whether it scales in and out.

    The owner's line: "$100 10x is not $20,000 3x." A win rate and a median
    return treat those as the same trade, so the size of every buy and sell
    (priced ones only -- an unpriced buy has no size, not a size of $0), the
    completed positions by size band WITH what each band realised, and how
    many buys and sells a position takes (scaling in / out) sit beside the
    returns. Descriptive, never graded, like the rest of `behaviour`.
    """
    evs = book.get("events") or []
    buys = [e for e in evs if e["side"] == "buy"]
    sells = [e for e in evs if e["side"] == "sell"]
    rounds = closed_positions(book)["rows"]
    sized = [p for p in rounds if p.get("cost_usd") is not None]
    bands = {}
    for key, lo, hi in SIZE_BANDS:
        inb = [p for p in sized
               if p["cost_usd"] >= lo and (hi is None or p["cost_usd"] < hi)]
        graded = [p for p in inb if p["graded"]]
        bands[key] = {
            "floor_usd": lo, "ceiling_usd": hi,
            "count": len(inb),
            "pct": (round(100.0 * len(inb) / len(sized), 1) if sized else None),
            "graded": len(graded),
            "realised_usd": (sum(p["realised_usd"] for p in graded)
                             if graded else None),
            "median_return_pct": _median([p["return_pct"] for p in graded]),
        }
    return {
        "buy_usd": _dist([e["usd"] for e in buys]),
        "sell_usd": _dist([e["usd"] for e in sells]),
        "unpriced_buys": sum(1 for e in buys if e.get("usd") is None),
        "unpriced_sells": sum(1 for e in sells if e.get("usd") is None),
        "position_usd": _dist([p["cost_usd"] for p in sized]),
        "positions": len(rounds),
        "positions_unknown_size": len(rounds) - len(sized),
        "bands": bands,
        # Scaling in = buys per completed position; scaling out = sells.
        "avg_buys_per_position": _mean([p["buys"] for p in rounds]),
        "avg_sells_per_position": _mean([p["sells"] for p in rounds]),
        "scaled_in_pct": (round(100.0 * sum(1 for p in rounds if p["buys"] > 1)
                                / len(rounds), 1) if rounds else None),
        "scaled_out_pct": (round(100.0 * sum(1 for p in rounds
                                             if p["sells"] > 1)
                                 / len(rounds), 1) if rounds else None),
        "note": ("Sizes are the dollars of PRICED buys and sells; an unpriced "
                 "one is counted apart, never as $0. Bands are completed "
                 "positions by the dollars put in, each with what it "
                 "realised — a $100 position that went 10x and a $20,000 one "
                 "that went 3x are different trades."),
    }


# ------------------------------------------------------------ paged readers --

TRADE_SORTS = ("ts", "usd", "qty", "price", "mcap")


def trade_rows(book: dict, *, side: str | None = None, token: str | None = None,
               q: str | None = None, since: int | None = None,
               until: int | None = None, order_by: str = "ts",
               order_dir: str = "desc", limit: int = 50,
               offset: int = 0) -> dict:
    """The trade ledger, filtered and sorted, with the position around it.

    Built from the replay rather than from a second query, so `position_before`
    and `position_after` are the numbers that actually applied at that trade --
    which is the whole difference between a trade list and a ledger.
    """
    market = book.get("market") or {}
    rows = []
    for e in book.get("events") or []:
        t = e["trade"]
        m = _trade_market(t, market)
        rows.append({
            "ts": e["ts"], "side": e["side"], "action": e["side"].upper(),
            "token": e["token"], "symbol": e.get("symbol"),
            "qty": e["qty"], "usd": e["usd"], "price_usd": e["price_usd"],
            "mcap_usd": m["mcap_usd"], "mcap_basis": m["basis"],
            "mcap_kind": m["kind"], "liq_usd": m["liq_usd"],
            "venue": t.get("venue"), "source": t.get("source"),
            "tx_hash": t.get("tx_hash"), "slot": t.get("slot"),
            "quote_symbol": t.get("quote_symbol"),
            "usd_basis": t.get("usd_basis"),
            "position_before": e["qty_before"], "position_after": e["qty_after"],
            "cost_before": e["cost_before"], "cost_after": e["cost_after"],
            "realised_usd": e["realised_here"],
            "invested_to_date": e["invested_to_date"],
            # Not recorded anywhere and deliberately not guessed: the webhook
            # carries balance CHANGES, never balances, so there is no before
            # and after to report.
            "wallet_balance_before": None, "wallet_balance_after": None,
        })

    if side in ("buy", "sell"):
        rows = [r for r in rows if r["side"] == side]
    if token:
        rows = [r for r in rows if r["token"] == token]
    if since:
        rows = [r for r in rows if (r["ts"] or 0) >= since]
    if until:
        rows = [r for r in rows if (r["ts"] or 0) <= until]
    if q:
        needle = q.strip().lower()
        rows = [r for r in rows if needle in (r["token"] or "").lower()
                or needle in (r["symbol"] or "").lower()
                or needle in (r["tx_hash"] or "").lower()]

    keys = {"ts": lambda r: r["ts"] or 0,
            "usd": lambda r: r["usd"] or 0,
            "qty": lambda r: r["qty"] or 0,
            "price": lambda r: r["price_usd"] or 0,
            "mcap": lambda r: r["mcap_usd"] or 0}
    rows.sort(key=keys.get(order_by, keys["ts"]),
              reverse=(order_dir or "desc").lower() != "asc")
    total = len(rows)
    return {"rows": rows[offset:offset + limit], "total": total,
            "limit": limit, "offset": offset, "order_by": order_by,
            "order_dir": (order_dir or "desc").lower(),
            "sortable": list(TRADE_SORTS),
            "truncated": book.get("truncated", False)}


TOKEN_SORTS = ("total", "realised", "unrealised", "capital", "roi", "recent",
               "trades")


def token_rows(book: dict, *, status: str | None = None,
               order_by: str = "total", order_dir: str = "desc",
               limit: int = 50, offset: int = 0) -> dict:
    """Token-by-token performance: what was put in, what came back, what is left."""
    rows = []
    for b in (book.get("books") or {}).values():
        total = None
        if b["realised_usd"] is not None or b["unrealised_usd"] is not None:
            total = (b["realised_usd"] or 0) + (b["unrealised_usd"] or 0)
        state = ("OPEN" if b["open"] and not b["sells"] else
                 "PARTIAL" if b["open"] else
                 # Emptied by a transfer, not a sale (section 31).
                 "TRANSFERRED" if b.get("closed_by") == "transfer" else
                 "CLOSED")
        # The play as a whole (owner, 2026-10-28: "full play or partial
        # holds, no transaction by transaction history"): when it last
        # moved, and how much of what it BOUGHT it has sold -- quantities,
        # never dollars (a sale's price says nothing about its share). A
        # wallet selling more than its recorded buys held tokens from before
        # the record: no share is claimed for it.
        evs = b.get("events") or []
        bought = sum(float(e.get("qty") or 0) for e in evs if e.get("side") == "buy")
        sold = sum(float(e.get("qty") or 0) for e in evs if e.get("side") == "sell")
        oversold = bought > 0 and sold > bought * (1 + QTY_TOLERANCE)
        sold_pct = (None if bought <= 0 or oversold
                    else min(100.0, 100.0 * sold / bought))
        last_ts = max((e.get("ts") or 0 for e in evs), default=0) or None
        rows.append({
            "token": b["token"], "symbol": b["symbol"],
            "buys": b["buys"], "sells": b["sells"],
            "capital_usd": b["invested_usd"],
            "realised_usd": b["realised_usd"],
            "realised_state": b["realised_state"],
            "realised_why": b.get("realised_why"),
            "unrealised_usd": b["unrealised_usd"],
            "total_pnl_usd": total,
            "roi_pct": b["roi_pct"],
            "status": state,
            "qty": b["qty"],
            "value_usd": b["value_usd"],
            "price_state": b["price_state"],
            "first_buy_ts": b["first_buy_ts"],
            "last_sell_ts": b["last_sell_ts"],
            "hold_seconds": b["hold_seconds"],
            "cost_coverage": b["cost_coverage"],
            "last_ts": last_ts,
            "sold_pct": sold_pct,
            "sold_more_than_bought": oversold,
        })
    if status:
        rows = [r for r in rows if r["status"] == status.upper()]
    keys = {"total": lambda r: r["total_pnl_usd"] or 0,
            "realised": lambda r: r["realised_usd"] or 0,
            "unrealised": lambda r: r["unrealised_usd"] or 0,
            "capital": lambda r: r["capital_usd"] or 0,
            "roi": lambda r: r["roi_pct"] or 0,
            # The play's LATEST trade: an add after the last sell is recent.
            "recent": lambda r: r["last_ts"] or r["last_sell_ts"] or r["first_buy_ts"] or 0,
            "trades": lambda r: (r["buys"] or 0) + (r["sells"] or 0)}
    rows.sort(key=keys.get(order_by, keys["total"]),
              reverse=(order_dir or "desc").lower() != "asc")
    return {"rows": rows[offset:offset + limit], "total": len(rows),
            "limit": limit, "offset": offset, "order_by": order_by,
            "order_dir": (order_dir or "desc").lower(),
            "sortable": list(TOKEN_SORTS)}


def replay_for(book: dict, token: str) -> dict:
    """One token's position, trade by trade, with the phase each event was.

    The question this answers is "how did this wallet actually trade it" --
    first buy, adds, the peak of the position, partial sells, the exit -- and
    it is answered from the same replay everything else here is built on.
    """
    b = (book.get("books") or {}).get(token)
    if not b:
        return {"ok": False, "reason": "no recorded trade in this token"}
    market = book.get("market") or {}
    events = b["events"]
    peak_qty = max((e["qty_after"] for e in events), default=0.0)
    peak_seen = False
    rows = []
    for i, e in enumerate(events):
        t = e["trade"]
        m = _trade_market(t, market)
        phase = "ADD"
        if e["side"] == "buy" and i == 0:
            phase = "FIRST BUY"
        elif e["side"] == "sell":
            phase = "FINAL EXIT" if e["qty_after"] <= 0 else "PARTIAL SELL"
        elif e["side"] == "transfer_out":
            # Not an exit: the tokens left without a sale (section 31).
            phase = ("SENT TO A LINKED WALLET" if t.get("internal")
                     else "TRANSFERRED OUT")
        if not peak_seen and e["qty_after"] >= peak_qty > 0:
            phase += " · POSITION PEAK"
            peak_seen = True
        price = e["price_usd"]
        # Marked at this trade's own price: the only price that was certainly
        # true at this moment. Labelled, because it is a mark rather than a
        # measurement of what the rest of the bag was worth.
        held_value = (e["qty_after"] * price) if price else None
        rows.append({
            "ts": e["ts"], "phase": phase, "side": e["side"],
            "qty": e["qty"], "usd": e["usd"], "price_usd": price,
            "mcap_usd": m["mcap_usd"], "mcap_basis": m["basis"],
            "liq_usd": m["liq_usd"],
            "invested_to_date": e["invested_to_date"],
            "position_after": e["qty_after"],
            "cost_after": e["cost_after"],
            "realised_here": e["realised_here"],
            "realised_to_date": e["realised_to_date"],
            "marked_value_usd": held_value,
            "marked_unrealised_usd": (held_value - e["cost_after"]
                                      if held_value is not None else None),
            "tx_hash": t.get("tx_hash"), "venue": t.get("venue"),
        })
    return {
        "ok": True, "token": token, "symbol": b["symbol"],
        "rows": rows,
        "open": b["open"], "qty": b["qty"], "value_usd": b["value_usd"],
        "price_state": b["price_state"], "price_at": b["price_at"],
        "realised_usd": b["realised_usd"], "unrealised_usd": b["unrealised_usd"],
        "invested_usd": b["invested_usd"], "avg_entry_usd": b["avg_entry_usd"],
        "avg_exit_usd": b["avg_exit_usd"],
        "note": ("Unrealised figures inside the replay are marked at the price "
                 "of that trade — the only price known to be true at that "
                 "moment. The current value above uses the latest stored "
                 "reading."),
    }


def series(book: dict, *, limit: int = 400) -> list[dict]:
    """Realised P&L over time, cumulative, from the sells that were priced.

    **Realised, not cash flow.** The chart this replaces plotted sells minus
    buys and called it realised P&L, so a wallet that had just bought showed a
    plunging line and a wallet that sold a position it was handed showed a
    vertical one. Neither is a profit. Points are taken at the sells, because
    that is when a result exists; a buy moves cost, not profit.
    """
    out, running, invested = [], 0.0, 0.0
    for e in book.get("events") or []:
        if e["side"] == "buy":
            invested += e["usd"] or 0.0
            continue
        if e.get("realised_here") is None:
            continue
        running += e["realised_here"]
        out.append({"ts": e["ts"], "realised_usd": round(running, 2),
                    "invested_usd": round(invested, 2),
                    "token": e["token"], "symbol": e.get("symbol")})
    if len(out) <= limit:
        return out
    # Thinned by taking every nth point, keeping the last: a line of four
    # hundred points and a line of four thousand look identical and one of
    # them ships four thousand rows to a browser.
    step = len(out) // limit + 1
    return out[::step] + [out[-1]]


def holdings(book: dict, *, limit: int = 5, balances: list | None = None,
             balance_meta: dict | None = None) -> dict:
    """What the wallet holds now, biggest first.

    With `balances` (a real balance read: what the chain says the wallet
    holds), this is the CANONICAL holdings view -- see `canonical_holdings`.
    Without one, it falls back to the ledger's own open positions, which is
    all RayTrack knew before v36 and all it knows about a wallet whose
    balances were never read.

    Ranked by CURRENT value where there is a usable price. A holding nobody
    will quote is listed after the valued ones with its quantity and its cost,
    never sorted as though it were worth nothing.
    """
    if balances:
        return canonical_holdings(book, balances, balance_meta or {},
                                  limit=limit)
    rows = []
    total = 0.0
    for b in (book.get("books") or {}).values():
        if not b["open"]:
            continue
        rows.append({
            "held_state": b.get("held_state"), "held_note": b.get("held_note"),
            "token": b["token"], "symbol": b["symbol"], "qty": b["qty"],
            "value_usd": b["value_usd"], "cost_basis_usd": b["cost_basis_usd"],
            "invested_usd": b["invested_usd"],
            "unrealised_usd": b["unrealised_usd"],
            "unrealised_pct": (100.0 * b["unrealised_usd"] / b["cost_basis_usd"]
                               if b["unrealised_usd"] is not None
                               and b["cost_basis_usd"] else None),
            "roi_pct": b["roi_pct"],
            "avg_entry_usd": b["avg_entry_usd"], "price_usd": b["price_usd"],
            "price_state": b["price_state"], "price_age": b["price_age"],
            "price_source": b["price_source"],
            "entry_mcap": b["entry_market"].get("mcap_usd"),
            "entry_mcap_basis": b["entry_market"].get("basis"),
            "mcap_usd": b["mcap_usd"], "liq_usd": b["liq_usd"],
            "first_buy_ts": b["first_buy_ts"], "last_buy_ts": b["last_buy_ts"],
            "age_seconds": b["hold_seconds"],
            "buys": b["buys"], "sells": b["sells"],
            "cost_coverage": b["cost_coverage"],
            # Said explicitly (.201). This path builds every row FROM the
            # ledger, so a bag with a cost basis is measured and one without
            # is not -- but it said nothing at all, and the page's default for
            # a missing state is "NOT MEASURED: nothing has ever collected
            # this", printed over a cost the ledger had computed.
            "cost_state": ("measured" if b["cost_basis_usd"] is not None
                           else "not_measured"),
            "cost_why": (None if b["cost_basis_usd"] is not None else
                         "no buy of this token could be priced, so its cost "
                         "is unknown, not zero"),
        })
        total += b["value_usd"] or 0.0
    rows.sort(key=lambda r: (r["held_state"] == "not_held",
                             r["value_usd"] is None, -(r["value_usd"] or 0)))
    for r in rows:
        r["portfolio_pct"] = (100.0 * r["value_usd"] / total
                              if r["value_usd"] is not None and total else None)
    # A bag the wallet no longer holds is not a top HOLDING. It stays in
    # `all` (the positions table) with its state, never in the top five.
    top = [r for r in rows if r["held_state"] != "not_held"]
    return {"rows": top[:limit], "all": rows, "valued_total_usd": total or None,
            "source": "ledger",
            "note": ("Built from the trades RayTrack has recorded; no balance "
                     "read is stored for this wallet, so these are positions "
                     "the ledger opened, not a verified list of what it "
                     "holds. Share of portfolio is over what the ledger can "
                     "value.")}


# A balance and the ledger's quantity for the same token agreeing within this
# are the same position; beyond it, the difference is reported, never absorbed.
QTY_TOLERANCE = 0.02


def canonical_holdings(book: dict, balances: list, meta: dict, *,
                       limit: int = 5) -> dict:
    """What the wallet holds, from its BALANCES, costed from its LEDGER.

    v36, and the fix for "$148K across 31 positions" on the card beside "0
    positions" on the page. The two were different questions answered by
    different data: the card read the wallet's balances, the page read only
    the positions its ledger had rebuilt from trades -- and for a wallet
    RayTrack never followed, the ledger had none. Neither was wrong; nothing
    joined them.

    So a holding is what the chain says the wallet holds (quantity, value,
    the read's source and age), and the ledger answers only what it can:

    * a token with recorded buys gets its cost basis, average entry and
      unrealised P&L -- over the quantity those buys account for;
    * a token with none gets `cost_state: not_measured` and says why --
      bought before the history read, transferred in, or received free. Its
      value is real; its cost is unknown, never zero;
    * where the balance and the ledger's quantity differ, the row carries a
      `discrepancy` with both numbers rather than silently picking one;
    * a ledger position the balances do not contain (a COMPLETE read only)
      is listed as `not_held`, never as a holding.
    """
    books = book.get("books") or {}
    market = dict(book.get("market") or {})
    now = book.get("now") or _now()
    age = meta.get("age")
    # Stored readings for held tokens the ledger never traded, so "MC now"
    # is not blank merely because RayTrack has no trade in the token. One
    # grouped read (market_map), never a provider.
    missing = [b.get("token") for b in balances
               if b.get("token") and b.get("token") not in market]
    if missing and book.get("chain"):
        try:
            market.update(market_map(book["chain"], missing) or {})
        except Exception:                                    # noqa: BLE001
            pass
    usable = age is not None and age <= PRICE_USABLE
    src = meta.get("source") or "a balance read"
    rows, seen = [], set()
    for bal in balances:
        tok = bal.get("token")
        native = bool(bal.get("native"))
        qty = _f(bal.get("qty"))
        usd = _f(bal.get("usd"))
        price = _f(bal.get("price")) or ((usd / qty) if usd and qty else None)
        b = books.get(tok) if tok else None
        if tok:
            seen.add(tok)
        m = market.get(tok) or {} if tok else {}
        # A stored market reading NEWER than the balance read wins the price
        # (the wallet page's Refresh stores one): the quantity is the
        # balance's, the price and its age are the reading's.
        read_at = (now - age) if age is not None else None
        fresher = (m.get("price_usd") is not None and m.get("ts")
                   and (read_at is None or m["ts"] > read_at))
        row_age = (now - int(m["ts"])) if fresher else age
        if fresher:
            price = _f(m["price_usd"])
            usd = (qty * price) if (qty is not None and price) else usd
        row = {
            "token": tok, "symbol": bal.get("symbol") or (b or {}).get("symbol"),
            "native": native, "qty": qty,
            "value_usd": usd if (usable or fresher) else None,
            "value_at_read_usd": usd,
            "price_usd": price,
            # A token nobody quotes is UNAVAILABLE, not STALE (.201). The
            # state was derived from the READ's age alone, so a row with no
            # price at all still carried "stale" -- and the badge's own
            # tooltip then described the age of a reading that does not
            # exist. Three different facts: live, stale, and never quoted.
            "price_state": ("unavailable" if price is None else
                            ("live" if row_age <= PRICE_LIVE else "stale")
                            if row_age is not None else "unknown"),
            "price_age": row_age,
            "price_source": (m.get("source") if fresher
                             else f"{src} balance read"),
            # No stored cap: the row's own price times the token's supply on
            # record, so "MC now" is filled for tokens nobody sampled.
            "mcap_usd": ((b or {}).get("mcap_usd") or m.get("mcap_usd")
                         or derived_mcap(price, m.get("supply_onchain"))),
            "liq_usd": (b or {}).get("liq_usd") or m.get("liq_usd"),
            "held_state": "held", "held_note": None,
            "cost_basis_usd": None, "avg_entry_usd": None,
            "unrealised_usd": None, "unrealised_pct": None, "roi_pct": None,
            "invested_usd": None, "entry_mcap": None, "entry_mcap_basis": None,
            "first_buy_ts": None, "last_buy_ts": None, "age_seconds": None,
            "buys": 0, "sells": 0, "cost_coverage": None,
            "ledger_qty": None, "discrepancy": None,
        }
        pos = (b or {}).get("position")
        cash = _cash_like(tok, bal.get("symbol"))
        if native or cash:
            row.update(cost_state="not_applicable",
                       cost_why=("the chain's own coin: what trades are paid "
                                 "with, not a position the ledger costs"
                                 if native else
                                 f"{cash}: cash the wallet trades WITH, not a "
                                 f"position the ledger costs"))
        elif not pos or not pos.qty or not b.get("buys"):
            row.update(cost_state="not_measured",
                       cost_why="no buy of this token is in RayTrack's ledger "
                                "— bought before the history RayTrack read, "
                                "transferred in, or received free. Its value "
                                "is real; its cost is unknown, not zero.")
            if b:
                row["ledger_qty"] = b.get("qty")
        else:
            # A read that carried no quantity (entries stored before v36)
            # cannot contradict the ledger's; it is costed on the ledger's
            # quantity and says so, rather than being costed at nothing.
            held = pos.qty if qty is None else min(qty, pos.qty)
            share = (pos.priced_qty / pos.qty) if pos.qty else 0.0
            unit = (pos.cost_basis_usd / pos.priced_qty) if pos.priced_qty else None
            costed = held * share
            cost = costed * unit if unit is not None else None
            val = costed * price if (price and costed) else None
            # The ROW's own freshness, not the snapshot's (.201). `usable`
            # is the age of the BALANCE READ, while the value two lines above
            # is granted on `usable or fresher` -- so a row carrying a price
            # stored one minute ago showed a value and a cost basis and then
            # NOT MEASURED for unrealised, with a LIVE badge beside it saying
            # the price was current. Three freshness rules on one row, and the
            # badge blamed for a refusal it had nothing to do with.
            row_usable = usable or (row_age is not None
                                    and row_age <= PRICE_USABLE)
            unreal = (val - cost) if (val is not None and cost is not None
                                      and row_usable) else None
            row.update({
                "ledger_qty": pos.qty,
                "cost_basis_usd": cost, "avg_entry_usd": unit,
                "unrealised_usd": unreal,
                "unrealised_pct": (100.0 * unreal / cost
                                   if unreal is not None and cost else None),
                "invested_usd": b.get("invested_usd"),
                "entry_mcap": (b.get("entry_market") or {}).get("mcap_usd"),
                "entry_mcap_basis": (b.get("entry_market") or {}).get("basis"),
                "first_buy_ts": b.get("first_buy_ts"),
                "last_buy_ts": b.get("last_buy_ts"),
                "age_seconds": (now - b["first_buy_ts"])
                if b.get("first_buy_ts") else None,
                "buys": b.get("buys"), "sells": b.get("sells"),
                "cost_coverage": (costed / qty) if qty else None,
                "cost_state": ("partial" if qty is None and costed else
                               "measured" if qty and costed >= qty * (1 - QTY_TOLERANCE)
                               else "partial" if costed else "not_measured"),
                # `costed == 0` with buys ON RECORD is its own fact (.201):
                # the buys exist and not one of them could be priced. It used
                # to fall through to the "only part of this balance" sentence
                # while the state said not_measured, so the badge said nobody
                # ever looked and the reason said we looked and found some --
                # about a position where the truth is that every buy was
                # UNPRICED. An unpriced cost is unknown, never zero.
                "cost_why": ("the balance read carried no quantity; costed on "
                             "the ledger's own" if qty is None else
                             None if qty and costed >= qty * (1 - QTY_TOLERANCE)
                             else "only part of this balance is accounted for "
                                  "by buys with a known cost" if costed else
                             f"{b.get('buys') or 0} buy"
                             f"{'' if (b.get('buys') or 0) == 1 else 's'} of "
                             "this token "
                             f"{'is' if (b.get('buys') or 0) == 1 else 'are'} "
                             "recorded and none of them could be priced, so "
                             "its cost is unknown, not zero"),
            })
            row["roi_pct"] = row["unrealised_pct"]
            if qty is not None and abs(qty - pos.qty) > QTY_TOLERANCE * max(qty, pos.qty):
                row["discrepancy"] = {
                    "ledger_qty": pos.qty, "balance_qty": qty,
                    "why": ("holds MORE than its recorded trades account for "
                            "— the rest arrived by transfer, airdrop, or buys "
                            "before the history RayTrack read"
                            if qty > pos.qty else
                            "holds LESS than its recorded trades account for "
                            "— sold or sent in history RayTrack has not read")}
        rows.append(row)

    # A COMPLETE LIST AND A COMPLETE SET ARE DIFFERENT THINGS, and this
    # needed the second. `complete` means the stored positions are the
    # whole portfolio -- which the 200-row display cap makes false for any
    # wallet holding more, so a wallet with 300 tokens could never have a
    # bag reconciled however completely its balances were read.
    # `heldTokens` is every address the read saw, in both spellings, so
    # "the ledger counts this and the wallet does not hold it" can be said
    # about a wallet whose list was trimmed.
    held_ids = {t for t in (meta.get("heldTokens") or []) if t}
    if meta.get("complete") or (meta.get("heldComplete") and held_ids):
        for tok, b in books.items():
            if not b.get("open") or tok in seen or tok in held_ids:
                continue
            rows.append({
                "token": tok, "symbol": b.get("symbol"), "native": False,
                "qty": 0.0, "value_usd": None, "value_at_read_usd": None,
                "price_usd": b.get("price_usd"), "price_state": b.get("price_state"),
                "price_age": b.get("price_age"), "price_source": b.get("price_source"),
                "mcap_usd": b.get("mcap_usd"), "liq_usd": b.get("liq_usd"),
                "held_state": "not_held",
                "held_note": ("the ledger still counts this bag and the "
                              "wallet's current balances do not contain it "
                              "— sold or sent in history RayTrack has not read"),
                "cost_basis_usd": b.get("cost_basis_usd"),
                "avg_entry_usd": b.get("avg_entry_usd"),
                "unrealised_usd": None, "unrealised_pct": None, "roi_pct": None,
                "invested_usd": b.get("invested_usd"),
                "entry_mcap": (b.get("entry_market") or {}).get("mcap_usd"),
                "entry_mcap_basis": (b.get("entry_market") or {}).get("basis"),
                "first_buy_ts": b.get("first_buy_ts"),
                "last_buy_ts": b.get("last_buy_ts"),
                "age_seconds": b.get("hold_seconds"),
                "buys": b.get("buys"), "sells": b.get("sells"),
                "cost_coverage": b.get("cost_coverage"),
                "cost_state": "measured", "cost_why": None,
                "ledger_qty": b.get("qty"),
                "discrepancy": {"ledger_qty": b.get("qty"), "balance_qty": 0.0,
                                "why": "the ledger's open bag is not in the "
                                       "wallet's current balances"}})

    rows.sort(key=lambda r: (r["held_state"] == "not_held",
                             r["value_at_read_usd"] is None,
                             -(r["value_at_read_usd"] or 0)))

    # ONE BASIS FOR THE RATIO (.201).
    #
    # Reported with a screenshot: a holding showing "168% of valued". A share
    # of a portfolio cannot exceed 100%, and this one could reach any number.
    # The numerator is the row REVALUED at a fresher stored price (the
    # `fresher` branch above rewrites `usd = qty * price`); the denominator
    # was `meta["total_usd"]`, the balance snapshot's own total, which is
    # never revalued. So a token that had gone up 6.5x since the read divided
    # a current value by a stale total. Measured on a seeded reproduction:
    # 647.8%, with the shares summing to 648%.
    #
    # The denominator is now the sum of the very figures being shown, so the
    # shares are a share of what the reader can see and always sum to 100%.
    # The snapshot's own total is still carried, under its own name, because
    # it answers a different question ("what was this wallet worth when we
    # read it") and the two are RECONCILED rather than silently blended --
    # `balance_total_usd` beside `valued_total_usd`, with `revalued` saying
    # whether they can differ.
    priced = [r for r in rows if r["value_at_read_usd"] is not None]
    shown_total = sum(r["value_at_read_usd"] for r in priced) or None
    snapshot_total = meta.get("total_usd")
    for r in rows:
        # Only a row whose value is actually SHOWN gets a share. A row whose
        # value is withheld (no price, or a read too old to value) had a
        # percentage computed from `value_at_read_usd` anyway, so it printed
        # a share of a total beside a value it refused to state.
        r["portfolio_pct"] = (100.0 * r["value_at_read_usd"] / shown_total
                              if (r.get("value_usd") is not None
                                  and r["value_at_read_usd"] is not None
                                  and shown_total) else None)
    held = [r for r in rows if r["held_state"] != "not_held"]
    costed = [r for r in held if r.get("cost_state") in ("measured", "partial")]
    # Only tokens can have an unknown cost; cash and the native coin cannot.
    unreal = [r["unrealised_usd"] for r in costed if r["unrealised_usd"] is not None]
    # `valued_total_usd` is what the rows add up to NOW, so the page can never
    # show a wallet worth less than one of its own holdings -- which is what
    # the snapshot total did when a position had appreciated since the read.
    revalued = bool(snapshot_total and shown_total
                    and abs(shown_total - snapshot_total)
                    > max(1.0, 0.01 * snapshot_total))
    # A FLOOR IS NOT A TOTAL. A held row nobody would price is real value this
    # sum does not contain, so the figure is "at least" -- the rule this
    # module's own docstring opens with, applied to the number the fix above
    # made authoritative.
    unvalued = sum(1 for r in held if r.get("value_usd") is None)
    return {
        "rows": held[:limit], "all": rows,
        "valued_total_usd": shown_total if (usable or shown_total) else None,
        "valued_is_floor": bool(unvalued),
        "valued_floor_why": (
            f"at least: {unvalued} holding{'' if unvalued == 1 else 's'} "
            f"could not be priced and {'is' if unvalued == 1 else 'are'} not "
            f"in this total" if unvalued else None),
        "balance_total_usd": snapshot_total,
        "revalued_since_read": revalued,
        "totals_why": (
            "The holdings are valued at the newest stored price, so they add "
            "up to more than the balance read did. Both are shown: the read's "
            "own total is what the wallet was worth when it was read."
            if revalued else None),
        "source": "balances",
        "balance_source": src, "balance_at": meta.get("at"),
        "balance_age": age, "balance_complete": bool(meta.get("complete")),
        "counts": {"held": len(held), "costed": len(costed),
                   "cost_unknown": sum(1 for r in held
                                       if r.get("cost_state") == "not_measured"),
                   "discrepancies": sum(1 for r in rows if r.get("discrepancy")),
                   "not_held": len(rows) - len(held)},
        "unrealised_usd": sum(unreal) if unreal else None,
        "note": (f"What the wallet holds, from {src}"
                 + ("" if meta.get("complete") else " (its largest holdings)")
                 + ", costed from RayTrack's ledger where a buy was recorded. "
                   "A holding with no recorded buy has a real value and an "
                   "unknown cost."),
    }


# Quote assets. A stablecoin or wrapped SOL balance is money the wallet
# trades WITH; calling its cost "unknown" (as a live $10k USDT balance was)
# reads as a gap in evidence where there is none to have. Symbols as well as
# mints, because EVM stables differ per chain; a spoofed "USDC" is worth ~0
# and costs nothing to label this way.
#: By mint first: Solana's dollar coins by address -- USD1 and Phantom's
#: CASH too (review of the 2026-10-20 accuracy branch: neither was in any
#: stablecoin list, so a USD1 / CASH balance read as a holding of unknown
#: cost). CASH is by ADDRESS only, never in CASH_SYMBOLS: "CASH" is a
#: common token name on every EVM chain, where no dollar carries it, and
#: by the dollar prefixes below it would have read "wrapped ASH".
CASH_MINTS = {"So11111111111111111111111111111111111111112": "wrapped SOL",
              "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "a dollar stablecoin",
              "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "a dollar stablecoin",
              "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB": "a dollar stablecoin",
              "CASHx9KJUStyftLFWGvEVf59SGeG9sh5FfcnZMVPCASH": "a dollar stablecoin"}
CASH_SYMBOLS = {"USDC", "USDT", "DAI", "USDE", "PYUSD", "FDUSD", "USDS",
                "USD1", "BUSD", "USDC.E", "USDBC", "WSOL", "WETH", "WBNB"}


def _cash_like(token: str | None, symbol: str | None) -> str | None:
    if token in CASH_MINTS:
        return CASH_MINTS[token]
    sym = str(symbol or "").upper()
    if sym in CASH_SYMBOLS:
        return "a dollar stablecoin" if sym.startswith(("USD", "DAI", "PY",
                                                        "FD", "BUSD"))             else f"wrapped {sym[1:]}"
    return None


def _f(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None

"""The only place that writes to the store.

Every function here is best-effort and returns rather than raises. That is the
governing constraint of this whole package: persistence is a side effect of
alerting, never a precondition for it. A Postgres that is down, slow, or has
not been provisioned at all must cost the bot nothing except the rows it would
have written -- because the alternative is an exception inside judge() and a
dormant-whale card that never arrives.

So: no function here is awaited by anything that renders, none of them raise,
and `safe()` swallows what the engine does not. The bot ran for months with no
durable store and has to keep being able to.
"""
from __future__ import annotations
from audit.redact import redact

import copy
import functools
import os
import time

from audit.cardkit import cap_fits
from audit.chains import chain_for, family as _family

from . import engine
from .models import norm_address


def safe(default=None):
    """Nothing in here may take down its caller.

    THE DEFAULT IS BUILT FRESH ON EVERY FAILURE. `@safe(list)` and
    `@safe(dict)` -- 44 of them -- returned the TYPE itself, which is
    truthy, so `rows = f() or []` became `list` and the caller raised
    `'type' object is not iterable` instead of degrading; `@safe(bool)`
    returned something truthy, so a yes/no read said yes on a failed
    read. And `@safe({})` handed every failure the SAME dict, so one
    caller writing into it changed the next failure's answer.
    """
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:
                print(f"[data.{fn.__name__}]", type(e).__name__, redact(e)[:140])
                if isinstance(default, type):
                    return default()
                return copy.deepcopy(default)
        return inner
    return wrap


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------- the chain guard --

# Rows each writer below RE-FILED because the chain it was handed
# contradicted the address (an 0x token handed over as "solana"). Every
# caller decides through `audit.chains.chain_for` already, so this should
# stay empty; a count here is a writer that slipped, made visible on /health
# (`chain_repair.refiled_at_write`) instead of a duplicate on the Tokens page.
REFILED: dict = {}


def filed(chain, address, writer: str = "") -> str:
    """The chain a row about `address` is written under.

    The belt under every caller's own `chain_for`: chain is part of identity
    (CLAUDE.md), and CUBE -- a Base token -- reached the Tokens page twice
    because one writer handed "solana" to the writers here and they stored
    it. Not an address (a fixture, a key) -> the caller's word stands.
    """
    if _family(address) is None:
        return chain
    got = chain_for(address, chain)
    if got != str(chain or "").strip().lower():
        REFILED[writer or "?"] = REFILED.get(writer or "?", 0) + 1
    return got


def read_on_wrong_chain(chain, address, writer: str = "") -> bool:
    """True -- and counted under `<writer> (dropped)` -- when `address`
    cannot be on `chain` at all (an 0x address "on Solana", a base58 one on
    an EVM chain).

    For a writer whose row is a FINDING read on that chain, `filed` is the
    wrong belt: it moves the write and not the read that produced it. The
    candle pass over a leftover (solana, 0x) position asked GeckoTerminal's
    Solana network, found no pool, and the NO_POOL "on solana" was re-filed
    over the Base token's own candle state (the review). A finding about
    the wrong chain is dropped, never re-filed."""
    fam = _family(address)
    if fam is None:
        return False
    on = str(chain or "").strip().lower()
    wrong = (fam == "evm" and on == "solana") or (
        fam == "solana" and on not in ("", "solana"))
    if wrong:
        k = f"{writer or '?'} (dropped)"
        REFILED[k] = REFILED.get(k, 0) + 1
    return wrong


def _trade_chain(trade, writer: str) -> None:
    """File a Trade (or Transfer) by its addresses, in place -- only when
    every address-shaped field agrees on the family. A row whose token and
    wallet disagree is not one this guard can settle, so the caller's chain
    stands."""
    addrs = [a for a in (getattr(trade, "token", None),
                         getattr(trade, "wallet", None)) if _family(a)]
    if addrs and len({_family(a) for a in addrs}) == 1:
        trade.chain = filed(trade.chain, addrs[0], writer)


# ------------------------------------------------------------- entities ---

@safe()
def upsert_wallet(chain: str, address: str, **fields) -> None:
    """Remember a wallet, without ever forgetting something better.

    COALESCE on every optional column, and the argument order matters: the NEW
    value wins when it is present, and the STORED value survives when the new
    one is NULL. A failed enrichment therefore leaves the last good reading in
    place instead of blanking it -- the same rule audit/store.py.put_wallet
    enforces in memory, applied to the durable copy so a redeploy cannot
    resurrect the bug.
    """
    chain = filed(chain, address, "upsert_wallet")
    a = norm_address(chain, address)
    if not a:
        return
    now = _now()
    cols = ("first_tx_ts", "last_tx_ts", "tx_count", "tx_count_exact",
            "worth_usd", "worth_kind", "position_count", "funder")
    vals = [fields.get(c) for c in cols]
    sets = ", ".join(f"{c}=COALESCE(excluded.{c}, wallets.{c})" for c in cols)
    engine.execute(
        f"INSERT INTO wallets(chain,address,{','.join(cols)},first_seen,last_seen) "
        f"VALUES(?,?,{','.join('?' * len(cols))},?,?) "
        f"ON CONFLICT (chain,address) DO UPDATE SET {sets}, "
        f"last_seen=excluded.last_seen",
        (chain, a, *vals, now, now), write=True)


@safe()
def upsert_token(chain: str, address: str, **fields) -> None:
    chain = filed(chain, address, "upsert_token")
    a = norm_address(chain, address)
    if not a:
        return
    now = _now()
    cols = ("symbol", "name", "decimals", "supply", "holder_count")
    vals = [fields.get(c) for c in cols]
    sets = ", ".join(f"{c}=COALESCE(excluded.{c}, tokens.{c})" for c in cols)
    engine.execute(
        f"INSERT INTO tokens(chain,address,{','.join(cols)},first_seen,last_seen) "
        f"VALUES(?,?,{','.join('?' * len(cols))},?,?) "
        f"ON CONFLICT (chain,address) DO UPDATE SET {sets}, "
        f"last_seen=excluded.last_seen",
        (chain, a, *vals, now, now), write=True)


@safe()
def upsert_contract(chain: str, address: str, **fields) -> None:
    """Contract flags, where None means nobody looked.

    COALESCE matters more here than anywhere else: `verified=False` is a
    finding and `verified=None` is a failed read, and a failed read arriving
    over a good one used to print "Source not published" over published source.
    A NULL coming in leaves the stored value alone.
    """
    chain = filed(chain, address, "upsert_contract")
    a = norm_address(chain, address)
    if not a:
        return
    cols = ("is_token", "verified", "proxy", "deployer", "creation_tx",
            "creation_ts")
    vals = [fields.get(c) for c in cols]
    sets = ", ".join(f"{c}=COALESCE(excluded.{c}, contracts.{c})" for c in cols)
    engine.execute(
        f"INSERT INTO contracts(chain,address,{','.join(cols)},checked_at) "
        f"VALUES(?,?,{','.join('?' * len(cols))},?) "
        f"ON CONFLICT (chain,address) DO UPDATE SET {sets}, "
        f"checked_at=excluded.checked_at",
        (chain, a, *vals, _now()), write=True)


@safe()
def get_wallet(chain: str, address: str) -> dict | None:
    return engine.one("SELECT * FROM wallets WHERE chain=? AND address=?",
                      (chain, norm_address(chain, address)))


@safe()
def get_token(chain: str, address: str) -> dict | None:
    return engine.one("SELECT * FROM tokens WHERE chain=? AND address=?",
                      (chain, norm_address(chain, address)))


# --------------------------------------------------------------- ledger ---

# The v24 columns a caller may attach to a trade: what the market was at the
# moment, and how the dollar figure was arrived at. Named here so the INSERT
# and the callers cannot drift, and every one of them is nullable -- a trade
# nobody could price a market for is a trade with no market cap, never one
# with a market cap of zero.
TRADE_EXTRAS = ("mcap_usd", "liq_usd", "market_ts", "market_basis", "slot",
                "usd_basis", "recipient")


@safe(0)
def record_trade(trade, **extra) -> int:
    """One trade, idempotently.

    The unique key is (chain, tx_hash, wallet, token, side), which makes replay
    safe -- and replay is not hypothetical: Helius redelivers any webhook it is
    not answered about quickly enough, and the EVM sweep re-reads a block range
    whenever a cursor write loses a race.
    """
    _trade_chain(trade, "record_trade")
    # affected(), not execute(): 1 means this trade is NEW and 0 means it was
    # already stored. Callers fold a trade into a position only when it is new,
    # so the difference is the difference between a correct position and one
    # that counts a redelivered webhook twice.
    return engine.affected(*_trade_insert(trade, extra))


def _trade_insert(trade, extra: dict) -> tuple[str, tuple]:
    """The one INSERT a trade is stored with: `record_trade` runs it alone,
    `record_trades` runs several in one transaction."""
    cols = [k for k in TRADE_EXTRAS if extra.get(k) is not None]
    tail = "".join(f",{c}" for c in cols)
    marks = "".join(",?" for _ in cols)
    # `observed_ts` is stamped HERE and only here. DO NOTHING on conflict
    # means a redelivered webhook cannot move it forward, so it is genuinely
    # when this bot FIRST stored the trade -- which is the boundary a
    # backtest needs and `ts` cannot give, because the history backfill
    # writes months-old trades today.
    return (
        f"INSERT INTO trades(chain,tx_hash,wallet,token,side,qty,usd,price_usd,"
        f"quote_symbol,ts,venue,source,observed_ts{tail}) "
        f"VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?{marks}) "
        f"ON CONFLICT (chain,tx_hash,wallet,token,side) DO NOTHING",
        (trade.chain, trade.tx_hash, trade.wallet, trade.token, trade.side,
         trade.qty, trade.usd, trade.price_usd, trade.quote_symbol,
         trade.ts, trade.venue, trade.source, _now(),
         *[extra[c] for c in cols]))


@safe(None)
def record_trades(trades, **extra) -> list[bool] | None:
    """Several trades, idempotently, in ONE transaction: which were new.

    A top-up's clips (`data.record._clip_trades`). The note is sent from
    the webhook's own judge as well as the sweep, so its write must cost
    what the one summed row it replaces cost -- one commit -- however many
    swaps the window held. None when the store refused (nothing written:
    the transaction is rolled back whole)."""
    stmts = []
    for t in trades:
        _trade_chain(t, "record_trades")
        stmts.append(_trade_insert(t, extra))
    if not stmts:
        return []
    with engine.cursor(write=True) as cur:
        if cur is None:
            return None
        new = []
        for sql, params in stmts:
            cur.execute(engine._q(sql), params)
            n = cur.rowcount
            # sqlite3's -1 ("cannot count") is one row, as in `affected`.
            new.append(bool(n if n is not None and n >= 0 else 1))
        return new


@safe(0)
def attach_recipient(trade, recipient: str | None) -> int:
    """Name where an ALREADY STORED buy's tokens went, when it was stored
    without saying (1 when a row changed, else 0).

    The release review: `record_trade` keeps whichever row is written
    first, so a buy a reader stored with no `recipient` (Solscan's
    aggregated swap, Zerion's history -- neither knows the destination
    rule) kept the payer's bag open for good, and the Helius read that did
    know was dropped as a duplicate. Only fills a NULL: a named recipient
    is never moved, and a sell is never one. The caller rebuilds the
    position (the backfill does, once per touched token). Called by the
    history backfill only -- `app._record_leg` stays one INSERT (no new
    store work on the webhook path, the 2026-10-21 outage), so a webhook
    copy arriving after a recipient-less row keeps the LIMITATION in
    wallet-ledger.md."""
    if not recipient or getattr(trade, "side", None) != "buy":
        return 0
    # The Trade `record_trade` just filed (in place), so its chain is the
    # stored row's.
    return engine.affected(
        "UPDATE trades SET recipient=? WHERE chain=? AND tx_hash=? AND "
        "wallet=? AND token=? AND side='buy' AND recipient IS NULL",
        (recipient, trade.chain, trade.tx_hash, trade.wallet, trade.token))


@safe(0)
def record_transfer(t) -> int:
    _trade_chain(t, "record_transfer")
    return engine.affected(
        "INSERT INTO token_transfers(chain,tx_hash,log_index,token,"
        "from_address,to_address,amount,amount_ui,ts) VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT "
        "DO NOTHING",
        (t.chain, t.tx_hash, t.log_index, t.token, t.from_address,
         t.to_address, t.amount, t.amount_ui, t.ts))


@safe(0)
def record_flow(chain: str, row: dict) -> int:
    """One token movement that was NOT a trade, with what it was.

    Written from the webhook for tracked wallets (`flows.read`). Kept in
    `token_transfers` rather than in a new table because that is what the
    table is -- what changed is that something finally writes it, and that a
    row now carries the classification and the evidence for it.

    Addresses go through `norm_address`, which folds EVM and leaves Solana
    alone. `intel/funding.py` lower-cased unconditionally, which would have
    corrupted every base58 address it stored; it had no caller, so the bug was
    latent until this became the thing that calls it.
    """
    # Filed by the one chain decision, like every token-keyed writer here.
    chain = filed(chain, row.get("token") or row.get("wallet"), "record_flow")
    token = norm_address(chain, row.get("token") or "")
    if not token or not row.get("sig"):
        return 0
    inbound = row.get("direction") == "in"
    other = norm_address(chain, row.get("counterparty") or "") or None
    wallet = norm_address(chain, row.get("wallet") or "")
    return engine.affected(
        "INSERT INTO token_transfers(chain,tx_hash,log_index,token,"
        "from_address,to_address,amount,amount_ui,ts,kind,tx_type,source,"
        "signer,usd,note,confidence,recipients) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT "
        "DO NOTHING",
        (chain, row["sig"], -1, token,
         other if inbound else wallet, wallet if inbound else other,
         None, row.get("qty"), row.get("ts"), row.get("kind"),
         row.get("tx_type"), row.get("source"),
         norm_address(chain, row.get("signer") or "") or None,
         row.get("usd"), row.get("why") or None,
         row.get("confidence"), row.get("recipients")))


def service_flags(chain: str, src: str, dst: str) -> tuple:
    """(is_exchange, dst_is_service) for one edge. ONE meaning each.

    `is_exchange` is about the SOURCE and nothing else: "this wallet was
    funded by a named service". The schema comment has always said so, every
    reader in the repo assumes it, and this function was the one writer that
    stamped it when EITHER end matched -- so a wallet cashing OUT to an
    exchange was recorded as a wallet funded BY one, and relationship
    derivation, clustering and the funding watcher all dropped a real edge as
    service noise.

    The recipient fact is not thrown away to fix that; it moves to its own
    column. "Somebody sent money to an exchange" is a real and useful thing
    to know -- it is a cash-out -- and conflating it with the opposite claim
    was the bug, not keeping it.
    """
    try:
        from audit.known_services import is_known_funding_service as known
    except Exception:                                        # noqa: BLE001
        return 0, None
    return (1 if known(chain, src) else 0,
            1 if known(chain, dst) else 0)


@safe(0)
def record_funding(chain: str, row: dict) -> int:
    """One funding hop: value in or out that was not a trade.

    The service flags are stamped from the allowlist at write time, so a
    later reader cannot forget to ask -- a shared exchange funder relates
    millions of wallets and is the one relationship this codebase refuses to
    draw a conclusion from.
    """
    src = norm_address(chain, row.get("src") or "")
    dst = norm_address(chain, row.get("dst") or "")
    if not src or not dst or src == dst or not row.get("sig"):
        return 0
    cex, to_service = service_flags(chain, src, dst)
    now = _now()
    # WHEN THIS BOT SAW IT, which `ts` does not say: `ts` is chain time, and
    # on a backfilled edge the two are months apart. .211 added these columns
    # and forgot the writer, so they filled in never rather than going
    # forward -- the exact "a guard nothing invoked" failure this repo has
    # paid for before.
    #
    # `first_observed` is written once and never moved: DO UPDATE touches
    # only `last_observed`, so a repeat sighting of the same hop records that
    # it was seen again without rewriting when it was first known. A row from
    # before .212 keeps NULL in both, because inventing a stamp is worse than
    # admitting the gap -- an invented one reads as knowledge.
    return engine.affected(
        "INSERT INTO funding_edges(chain,src,dst,asset,amount,usd,tx_hash,ts,"
        "confidence,is_exchange,dst_is_service,flags_at,kind,tx_type,source,"
        "signer,first_observed,last_observed) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,src,dst,tx_hash) DO UPDATE SET "
        "last_observed=GREATEST(COALESCE(funding_edges.last_observed, 0), "
        "excluded.last_observed)",
        (chain, src, dst, row.get("asset"), row.get("amount"), row.get("usd"),
         row["sig"], row.get("ts"), "high", cex, to_service, now,
         row.get("kind"), row.get("tx_type"), row.get("source"),
         norm_address(chain, row.get("signer") or "") or None, now, now))


@safe({"examined": 0, "state": "UNAVAILABLE"})
def reconcile_funding_flags(after_id: int = 0, limit: int = 500) -> dict:
    """Recompute the service flags on stored edges. Bounded and resumable.

    NOT an invention of history. Both flags are DERIVED from the allowlist
    and the two addresses already on the row, so recomputing them is
    replaying a pure function over its own inputs -- the same statement the
    writer would make today. Nothing else on the row is touched.

    It is also the only honest way to repair rows written under the old
    either-end meaning: those rows cannot be told apart from correct ones by
    inspection, because `is_exchange=1` is a legitimate value for both. The
    addresses can be re-asked, and they are.

    Rows are counted rather than summarised: `changed` is the size of the
    problem that existed, and reporting only "done" would hide it.
    """
    rows = engine.query(
        "SELECT id, chain, src, dst, is_exchange, dst_is_service "
        "FROM funding_edges WHERE id>? ORDER BY id ASC LIMIT ?",
        (int(after_id), max(1, min(int(limit), 5000)))) or []
    out = {"examined": len(rows), "changed": 0, "unchanged": 0,
           "cleared": 0, "set": 0, "ambiguous": 0,
           "after_id": int(after_id), "state": "COMPUTED"}
    now = _now()
    for row in rows:
        out["after_id"] = int(row["id"])
        if not row.get("src") or not row.get("dst"):
            # An edge missing an end cannot be re-asked. Counted as ambiguous
            # rather than silently defaulted to "not a service".
            out["ambiguous"] += 1
            continue
        cex, to_service = service_flags(row["chain"], row["src"], row["dst"])
        was = 1 if row.get("is_exchange") else 0
        was_dst = row.get("dst_is_service")
        if cex == was and was_dst == to_service:
            out["unchanged"] += 1
            continue
        if engine.execute(
                "UPDATE funding_edges SET is_exchange=?, dst_is_service=?, "
                "flags_at=? WHERE id=?",
                (cex, to_service, now, row["id"]), write=True):
            out["changed"] += 1
            if was and not cex:
                # The population this whole repair exists for: an edge that
                # was excluded from every relationship because its RECIPIENT
                # was an exchange.
                out["cleared"] += 1
            elif cex and not was:
                out["set"] += 1
    out["done"] = len(rows) < max(1, min(int(limit), 5000))
    return out


@safe()
def record_transaction(tx) -> None:
    engine.execute(
        "INSERT INTO transactions(chain,tx_hash,block_number,ts,signer,"
        "success,fee,source) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,tx_hash) DO NOTHING",
        (tx.chain, tx.tx_hash, tx.block_number, tx.ts, tx.signer,
         tx.success, tx.fee, tx.source), write=True)


#: How old a trade's recorded market reading may be and still be handed
#: to the watch code as the market NOW. The webhook stamps a cached reading
#: up to 15 minutes old (`app.LEG_MARKET_MAX_AGE`); anything older is a
#: different market and must not become a watch's `latest_mc`.
HOOK_MARKET_MAX_AGE = 900


def _hook_market(extra: dict, trade=None) -> dict | None:
    """The market `on_trade` reads, from what the caller passed.

    THE HAND-OFF THAT NEVER HAPPENED. Every writer passes the reading as
    `mcap_usd=` / `liq_usd=` (the trade columns), and this handed the hook
    `market=extra.get("market")`, which nobody passes -- so the watch code
    always got nothing: `token_watches.first_mc` and `token_watch_wallets.
    first_buy_mc` were NULL for every webhook-opened watch, and no 2x / 5x /
    10x milestone could ever be computed against a baseline that was never
    stored. An explicit `market=` still wins; a reading without a
    timestamp, or more than HOOK_MARKET_MAX_AGE from now OR from the trade,
    is not handed on.

    From the trade too (reviewed): the hook stores this reading as the
    buy's baseline (`first_buy_mc`, `first_mc`) as well as the market now,
    and a webhook delivered or replayed half an hour late carried a fresh
    reading -- the cap half an hour AFTER the buy -- past an age check
    against the clock alone. The same 15 minutes the entry context
    (`forward_returns.entry_context`) allows between a fill and its cap."""
    if extra.get("market") is not None:
        return _plausible_market(extra["market"], trade)
    mc, liq, ts = extra.get("mcap_usd"), extra.get("liq_usd"), \
        extra.get("market_ts")
    if (mc is None and liq is None) or ts is None:
        return None
    if abs(_now() - int(ts)) > HOOK_MARKET_MAX_AGE:
        return None
    at = getattr(trade, "ts", None)
    if at and abs(int(at) - int(ts)) > HOOK_MARKET_MAX_AGE:
        return None
    return _plausible_market({k: v for k, v in (("mcap", mc),
                                                ("liquidity", liq))
                              if v is not None}, trade)


def _plausible_market(m: dict | None, trade=None) -> dict | None:
    """The reading, or None when its cap cannot be the token's cap at this
    BUY (`cardkit.cap_fits`, the one rule: held to its own size and the
    floor). The hook stores a buy's reading as its baseline (`first_buy_mc`,
    `first_mc`), and a misread one became the $Dacity "3,919x" winner the
    evaluator credited (owner, 2026-10-21). The WHOLE reading goes -- its
    liquidity came off the same row -- so the baseline stays unknown, never
    a child token's cap.

    A SELL's reading is never a baseline (a sell opens no watch and writes
    no first buy), so it passes whole: the floor dropped a real sub-$1k cap
    on a tracked wallet's exit from a rugged token, and the watch's
    `latest_mc` stopped following exits (the review)."""
    if not m:
        return m
    # No side reads as a buy, as `wallet_alpha.observe_trade` reads it (it
    # would open a watch on it): held to the rule, never waved through.
    side = (getattr(trade, "side", None) or "buy").lower()
    if side != "buy":
        return m
    if not cap_fits(m.get("mcap"), getattr(trade, "usd", None)):
        return None
    return m


#: Called with each NEW trade, once, by `ingest_trade`.
#:
#: A hook and not an import: `data/` must import nothing from `services/`,
#: which is what lets the store work with the whole package deleted. The
#: wallet-first engine sets it at startup (`services.wallet_alpha.install`),
#: exactly as `audit.command.stored_record` is set.
on_trade = None


@safe(0)
def ingest_trade(trade, **extra) -> int:
    """Record a trade and fold it into the position -- but only once.

    The pairing exists here rather than at the call sites because getting it
    wrong is silent: applying a redelivered trade a second time produces a
    position that is merely wrong, with no error anywhere, and the number it
    produces looks entirely reasonable.

    `on_trade` hangs off the same test for the same reason. A tracked wallet
    whose buy arrives twice must not appear in a token twice, and the
    cheapest place to get that right is the one place that already knows
    whether the row was new.
    """
    # Filed once, before both: the position must be rebuilt under the
    # chain the trade was stored under.
    _trade_chain(trade, "ingest_trade")
    n = record_trade(trade, **extra)
    if n:
        # Capped: this runs on the event loop for every webhook leg, and a
        # volume bot's whole history in the token, rebuilt per leg, held
        # it ~2-4 s a leg (the loop watchdog, 2026-10-21).
        apply_trade_to_position(trade, max_rows=LIVE_REBUILD_MAX_ROWS)
        if on_trade is not None:
            try:
                on_trade(trade, market=_hook_market(extra, trade),
                         tags=extra.get("tags"))
            except Exception as e:                           # noqa: BLE001
                # The trade is already durable. Nothing downstream of it may
                # cost us the row we just wrote.
                print("[on_trade]", type(e).__name__, str(e)[:120])
    return n


#: Trades in one (wallet, token) that a NEW trade rebuilds inline. Past it
#: `ingest_trade` -- on the event loop for every webhook leg -- marks the
#: stored position due (`positions.rebuild_due`) and the worker rebuilds it
#: in a thread (`rebuild_due_positions`): a volume bot's thousands of trades
#: in one token, rebuilt on every leg, held the loop ~2-4 s a leg (the loop
#: watchdog, 2026-10-21). The same bound as `wallet_ledger.LIVE_BAG_MAX_ROWS`.
LIVE_REBUILD_MAX_ROWS = 1000

#: Trades a rebuild reads per query. The store has ONE connection under ONE
#: lock, so a busy pair's whole history in one fetch held that lock for
#: seconds -- in a thread just as on the loop, since every webhook leg needs
#: the same lock. Per page, the lock is let go between pages.
REBUILD_PAGE_ROWS = 2000

#: Positions marked due that the worker rebuilds per pass, and the seconds
#: it may spend on them before leaving the rest for the next pass.
REBUILD_DUE_PER_PASS = 50
REBUILD_DUE_BUDGET_S = 10.0

#: One thread rebuilding a marked pair at a time. Two full rebuilds of the
#: same pair race: the one that STARTED first can write LAST and lay an
#: older snapshot over a newer one after the newer cleared the mark -- a
#: stale row nothing marks again. Held around reads and writes of the store
#: (order: this, then `engine._lock`; nothing under `engine._lock` takes
#: it) and NEVER by the event loop: the inline rebuild never touches a pair
#: that is marked, since a marked pair is over the cap for good.
import threading as _threading
_due_lock = _threading.Lock()


def _pair_trades(chain, wallet, token) -> list:
    """Every stored trade of one (wallet, token), a page at a time.

    Keyset on (ts, id) -- the (chain, wallet, token, ts) index carries the
    rowid as its last column, so each page is an index range, never a sort
    of the pair. A row written between two pages may be missed; the writer
    of that row marks the position due again (`rebuild_due` newer than this
    rebuild's start), so it is never missed for good.

    `recipient` with the rest: a buy delivered to another wallet leaves
    the payer's bag at its own cost (`intel.positions`, the $FTR rule) --
    a paged rebuild without it would put that buy back in the payer's bag."""
    cols = "id, tx_hash, token, side, qty, usd, price_usd, ts, recipient"
    base = "FROM trades WHERE chain=? AND wallet=? AND token=?"
    out: list = []
    page = engine.query(f"SELECT {cols} {base} ORDER BY ts, id LIMIT ?",
                        (chain, wallet, token, REBUILD_PAGE_ROWS)) or []
    while page:
        out.extend(page)
        if len(page) < REBUILD_PAGE_ROWS:
            break
        last = page[-1]
        # `ts >= ?` beside the OR so the planner seeks the index range;
        # the OR alone is a filter over the pair from its first row.
        page = engine.query(
            f"SELECT {cols} {base} AND ts >= ? AND (ts > ? OR id > ?) "
            f"ORDER BY ts, id LIMIT ?",
            (chain, wallet, token, last["ts"], last["ts"], last["id"],
             REBUILD_PAGE_ROWS)) or []
    return out


@safe(0)
def ingest_trades(trades, **extra) -> int:
    """`ingest_trade` for several trades of ONE (chain, wallet, token) --
    a top-up's clips -- with the position rebuilt once, not once per row.

    Each row is recorded idempotently on its own key; the position is
    rebuilt from all its trades when any row was new; `on_trade` sees each
    NEW trade once, in time order, as `ingest_trade` would have shown it.
    Returns how many rows were new."""
    trades = sorted(trades or [], key=lambda t: int(t.ts or 0))
    if not trades:
        return 0
    new = record_trades(trades, **extra)
    if not new:
        return 0
    fresh = [t for t, n in zip(trades, new) if n]
    # One rebuild per position from ALL its trades -- what `ingest_trade`'s
    # fold reaches one row at a time. Where the rebuild cannot run, the
    # fallback folds each new sized trade, as `ingest_trade` would have.
    # CAPPED like `ingest_trade` (the integration of the top-up and
    # loop-stall lanes): the note is sent from the webhook's judge, ON the
    # event loop, so a busy pair is MARKED for the worker rather than
    # rebuilt here, and `_due_lock` is never taken here --
    # `rebuild_position` takes it, and the loop would wait on a worker pass.
    for key in dict.fromkeys((t.chain, t.wallet, t.token)
                             for t in fresh if t.qty):
        if not _rebuild_live(*key, LIVE_REBUILD_MAX_ROWS, _now()):
            for t in fresh:
                if t.qty and (t.chain, t.wallet, t.token) == key:
                    apply_trade_to_position(
                        t, max_rows=LIVE_REBUILD_MAX_ROWS)
    if on_trade is not None:
        for t in fresh:
            try:
                on_trade(t, market=_hook_market(extra, t),
                         tags=extra.get("tags"))
            except Exception as e:                           # noqa: BLE001
                print("[on_trade]", type(e).__name__, str(e)[:120])
    return len(fresh)


def _rebuild_position(chain, wallet, token, now=None) -> None:
    """One (wallet, token) position rebuilt from ALL its stored trades by
    `intel.positions.build`. Raises on failure: the caller decides whether
    there is a fallback (the live fold) or not (a repair, which must never
    fold a trade it did not see).

    Settles a `rebuild_due` mark made BEFORE it started reading; a mark
    made since (a trade this read may have missed) is kept for the next
    pass. Whole seconds, so a mark in the same second is kept too."""
    from intel import positions as _positions
    started = _now()
    rows = _pair_trades(chain, wallet, token)
    p = _positions.build(rows, chain=chain, wallet=wallet, token=token)
    engine.execute(
        "INSERT INTO positions(chain,wallet,token,qty,cost_usd,"
        "realised_usd,buys,sells,opened_ts,closed_ts,updated_ts) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet,token) DO UPDATE SET qty=excluded.qty, "
        "cost_usd=excluded.cost_usd, realised_usd=excluded.realised_usd, "
        "buys=excluded.buys, sells=excluded.sells, "
        "opened_ts=COALESCE(excluded.opened_ts, positions.opened_ts), "
        "closed_ts=excluded.closed_ts, updated_ts=excluded.updated_ts, "
        "rebuild_due=CASE WHEN positions.rebuild_due >= ? "
        "THEN positions.rebuild_due ELSE NULL END",
        # `closed_ts`: the replay's one answer (`Position.closed_ts`), which
        # counts a bag emptied by a delivery as closed -- `last_exit_ts`
        # alone left it qty 0 and "open" (the release review).
        (chain, wallet, token, p.qty, p.cost_basis_usd,
         p.realised_usd, p.buys, p.sells, p.first_entry_ts,
         p.closed_ts, now or _now(), started),
        write=True)


def _defer_if_busy(chain, wallet, token, max_rows: int, now: int) -> bool:
    """True when the pair holds more than `max_rows` trades and its stored
    position was marked for the worker's rebuild instead of rebuilt here.

    One index probe that stops at the cap (as `wallet_ledger.bag_around`
    does). Only an EXISTING row is marked: a pair with no position yet is
    built here, once, so no reader meets a placeholder of zeros.

    A row ALREADY marked stays the worker's whatever its count (a chain
    repair can drop a pair's duplicates under the cap): rebuilt here on the
    loop while the worker's thread rebuilds it too, the older read could be
    written last -- a stale row with the mark cleared, never marked again.

    ONE statement answers both (the probe and the row's mark): this is the
    webhook's hot path, and a second read per leg is a second wait on the
    store's lock behind whatever a worker thread is doing."""
    got = engine.one(
        "SELECT (SELECT 1 FROM trades WHERE chain=? AND wallet=? AND token=? "
        "LIMIT 1 OFFSET ?) AS over_cap, (SELECT rebuild_due FROM positions "
        "WHERE chain=? AND wallet=? AND token=?) AS due_mark",
        (chain, wallet, token, int(max_rows), chain, wallet, token)) or {}
    if got.get("over_cap") is None and got.get("due_mark") is None:
        return False
    return engine.affected(
        "UPDATE positions SET rebuild_due=? WHERE chain=? AND wallet=? "
        "AND token=?", (now, chain, wallet, token)) > 0


def _rebuild_live(chain, wallet, token, max_rows, now) -> bool:
    """The live path's one decision for a pair a new trade touched: marked
    for the worker past `max_rows` (`_defer_if_busy`), else rebuilt here.
    True when that is done; False when it raised, and the caller folds.

    ONE decider for `apply_trade_to_position` (one trade) and
    `ingest_trades` (a top-up's clips), both on the event loop: neither
    takes `_due_lock`."""
    try:
        if max_rows is not None and _defer_if_busy(
                chain, wallet, token, max_rows, now):
            return True
        _rebuild_position(chain, wallet, token, now)
        return True
    except Exception as e:                                   # noqa: BLE001
        print("[position rebuild]", type(e).__name__, str(e)[:120])
        return False


@safe(dict)
def rebuild_due_positions(limit: int = REBUILD_DUE_PER_PASS,
                          budget_s: float = REBUILD_DUE_BUDGET_S) -> dict:
    """The positions busy pairs' new trades marked due, rebuilt in full.

    The worker's half of `LIVE_REBUILD_MAX_ROWS`, run in a thread (paged
    reads: the store's lock is let go between pages). Oldest mark first;
    a rebuild that raises keeps its mark and is retried next pass. A pass
    already running elsewhere (a worker pass a timeout orphaned) answers
    `busy` and does nothing."""
    import time as _time
    if not _due_lock.acquire(blocking=False):
        return {"busy": True}
    try:
        rows = engine.query(
            "SELECT chain, wallet, token FROM positions WHERE rebuild_due IS "
            "NOT NULL ORDER BY rebuild_due LIMIT ?", (int(limit),)) or []
        out = {"due": len(rows), "rebuilt": 0, "failed": 0}
        t0 = _time.monotonic()
        for r in rows:
            if _time.monotonic() - t0 > budget_s:
                out["cut_by_budget"] = True
                break
            try:
                _rebuild_position(r["chain"], r["wallet"], r["token"])
                out["rebuilt"] += 1
            except Exception as e:                           # noqa: BLE001
                out["failed"] += 1
                out["error"] = type(e).__name__
        return out
    finally:
        _due_lock.release()


@safe(False)
def rebuild_position(chain, wallet, token) -> bool:
    """`_rebuild_position`, wrapped, with NO fallback fold: False when the
    rebuild could not run (the boot chain repair counts it). Under
    `_due_lock`: the repair runs in a thread at boot, beside the worker's
    deferred pass, and may rebuild the same pair."""
    with _due_lock:
        _rebuild_position(chain, wallet, token)
    return True


@safe()
def apply_trade_to_position(trade, *, max_rows: int | None = None) -> None:
    """Bring this (wallet, token) position up to date with its trades.

    `max_rows` (the live path's LIVE_REBUILD_MAX_ROWS): a pair with more
    trades than that is marked due and rebuilt by the worker in a thread,
    by this same arithmetic -- never adjusted in place here.

    **Rebuilt from the token's trades, not adjusted in place**, and by the one
    function that owns average-cost accounting (`intel.positions.build`). Two
    reasons, and the second is the one that was actually costing money:

    * An in-place adjustment has to trust the position's current average cost,
      which is exactly the number a duplicate or an out-of-order arrival
      corrupts. Both happen here -- Helius redelivers, the EVM sweep re-reads a
      block range -- and a rebuild is idempotent by construction.
    * There were THREE implementations of average cost in this repository
      (here, `intel/positions.py`, `intel/incremental.py`), and they disagreed
      about the two cases that matter: an unpriced sell (this one left its cost
      in the bag, so the average entry drifted upward on every exit nobody
      could price) and a position with a mix of priced and unpriced buys (this
      one divided the priced cost by the whole quantity, which understates the
      average entry and therefore OVERSTATES realised profit). "Two places
      deciding one fact will drift" -- they had.

    A store without `intel/` still works: the fold below is the old arithmetic,
    kept as a fallback so the durable store stays additive rather than becoming
    a dependency of the alert path.
    """
    if not trade.qty:
        return
    now = _now()
    if _rebuild_live(trade.chain, trade.wallet, trade.token, max_rows, now):
        return

    row = engine.one(
        "SELECT qty, cost_usd, realised_usd, buys, sells, opened_ts FROM "
        "positions WHERE chain=? AND wallet=? AND token=?",
        (trade.chain, trade.wallet, trade.token))

    qty = float((row or {}).get("qty") or 0)
    cost = float((row or {}).get("cost_usd") or 0)
    realised = float((row or {}).get("realised_usd") or 0)
    buys = int((row or {}).get("buys") or 0)
    sells = int((row or {}).get("sells") or 0)
    opened = (row or {}).get("opened_ts") or trade.ts

    if trade.side == "buy":
        qty += trade.qty
        if trade.usd:
            cost += trade.usd
        buys += 1
    else:
        avg = (cost / qty) if qty > 0 else 0.0
        sold = min(trade.qty, qty) if qty > 0 else trade.qty
        if trade.usd and avg:
            realised += trade.usd - (avg * sold)
        qty = max(0.0, qty - trade.qty)
        cost = max(0.0, cost - avg * sold)
        sells += 1

    closed = now if qty <= 0 else None
    engine.execute(
        "INSERT INTO positions(chain,wallet,token,qty,cost_usd,realised_usd,"
        "buys,sells,opened_ts,closed_ts,updated_ts) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet,token) DO UPDATE SET qty=excluded.qty, "
        "cost_usd=excluded.cost_usd, realised_usd=excluded.realised_usd, "
        "buys=excluded.buys, sells=excluded.sells, "
        "closed_ts=excluded.closed_ts, updated_ts=excluded.updated_ts",
        (trade.chain, trade.wallet, trade.token, qty, cost, realised,
         buys, sells, opened, closed, now), write=True)


@safe()
def get_position(chain: str, wallet: str, token: str) -> dict | None:
    return engine.one(
        "SELECT * FROM positions WHERE chain=? AND wallet=? AND token=?",
        (chain, norm_address(chain, wallet), norm_address(chain, token)))


@safe()
def snapshot_position(chain, wallet, token, qty, price_usd) -> None:
    chain = filed(chain, token, "snapshot_position")
    engine.execute(
        "INSERT INTO position_snapshots(chain,wallet,token,ts,qty,price_usd,"
        "value_usd) VALUES(?,?,?,?,?,?,?)",
        (chain, norm_address(chain, wallet), norm_address(chain, token),
         _now(), qty, price_usd,
         (qty * price_usd) if (qty and price_usd) else None), write=True)


# ------------------------------------------------- features and labels ----

@safe()
def put_features(chain: str, wallet: str, features: dict) -> None:
    engine.execute(
        "INSERT INTO wallet_features(chain,wallet,features,computed_at) "
        "VALUES(?,?,?,?) ON CONFLICT (chain,wallet) DO UPDATE SET "
        "features=excluded.features, computed_at=excluded.computed_at",
        (chain, norm_address(chain, wallet), engine.encode(features), _now()),
        write=True)


@safe()
def put_score(chain: str, wallet: str, kind: str, score: float,
              detail: dict | None = None) -> None:
    engine.execute(
        "INSERT INTO wallet_scores(chain,wallet,kind,score,detail,computed_at) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT (chain,wallet,kind) DO UPDATE SET "
        "score=excluded.score, detail=excluded.detail, "
        "computed_at=excluded.computed_at",
        (chain, norm_address(chain, wallet), kind, score,
         engine.encode(detail), _now()), write=True)


@safe()
def put_classification(chain: str, wallet: str, label: str, source: str,
                       confidence: float | None = None,
                       detail: dict | None = None) -> None:
    """A label, and who said so.

    Keyed by source as well as label, so "GMGN thinks this is a bot" and "a
    person flagged this as a bot" are two rows rather than one overwriting the
    other. _supported() already treats those differently -- a human assertion
    is its own evidence and survives a missing record -- and the store has to
    be able to represent that difference or it cannot be rebuilt from it.
    """
    chain = filed(chain, wallet, "put_classification")
    now = _now()
    engine.execute(
        "INSERT INTO wallet_classifications(chain,wallet,label,source,"
        "confidence,detail,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet,label,source) DO UPDATE SET "
        "confidence=COALESCE(excluded.confidence, wallet_classifications.confidence), "
        "detail=COALESCE(excluded.detail, wallet_classifications.detail), "
        "last_seen=excluded.last_seen",
        (chain, norm_address(chain, wallet), label, source, confidence,
         engine.encode(detail), now, now), write=True)


@safe([])
def labels_for(chain: str, wallet: str) -> list[dict]:
    return engine.query(
        "SELECT label, source, confidence, first_seen, last_seen FROM "
        "wallet_classifications WHERE chain=? AND wallet=? ORDER BY last_seen DESC",
        (chain, norm_address(chain, wallet)))


# ------------------------------------------------------ watch and alerts --

@safe()
def open_watch(chain, token, chat_id, user_id=None, symbol=None, pool=None,
               ends_ts=None, params=None) -> int | None:
    chain = filed(chain, token, "open_watch")
    return engine.returning_id(
        "INSERT INTO watch_targets(chain,token,chat_id,user_id,symbol,pool,"
        "started_ts,ends_ts,params,active) VALUES(?,?,?,?,?,?,?,?,?,1)",
        (chain, norm_address(chain, token), chat_id, user_id, symbol,
         pool, _now(), ends_ts, engine.encode(params)))


@safe()
def close_watch(chain, token, chat_id, ended_ts=None) -> None:
    chain = filed(chain, token, "close_watch")
    if not ended_ts:
        engine.execute(
            "UPDATE watch_targets SET active=0, ended_ts=? WHERE chain=? AND "
            "token=? AND chat_id=? AND active=1",
            (_now(), chain, norm_address(chain, token), chat_id), write=True)
        return
    # AN EXPIRED SEAT CLOSES ONLY WHAT IT OPENED. The worker closes a seat
    # in a thread after `expire_seats` dropped it on the loop; a room that
    # watched the token again in that gap opened a fresh row, and closing
    # "every active row" ended the NEW watch at the OLD seat's time (the
    # watchlist review, 2026-10-21). A row that started at or after the
    # seat's end is not the seat's.
    engine.execute(
        "UPDATE watch_targets SET active=0, ended_ts=? WHERE chain=? AND "
        "token=? AND chat_id=? AND active=1 AND started_ts < ?",
        (int(ended_ts), chain, norm_address(chain, token), chat_id,
         int(ended_ts)), write=True)


@safe()
def record_watch_event(chain, token, wallet, kind, *, labels=None,
                       buy_usd=None, tx_hash=None, ts=None,
                       payload=None) -> int | None:
    """The judged signal, before anything is sent about it.

    Separate from `alerts` because one event fans out to every chat watching
    the token, and because an event that was judged and then suppressed (a
    cooldown, a muted room) is still a thing that happened and worth counting.
    """
    chain = filed(chain, token, "record_watch_event")
    return engine.returning_id(
        "INSERT INTO watch_events(chain,token,wallet,kind,labels,buy_usd,"
        "tx_hash,ts,payload) VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,token,wallet,tx_hash,kind) DO NOTHING",
        (chain, norm_address(chain, token), norm_address(chain, wallet), kind,
         engine.encode(labels or []), buy_usd, tx_hash or "", ts or _now(),
         engine.encode(payload)))


# The horizons an alert CAN be measured at, and the only place they are named.
HORIZONS: tuple[tuple[str, int], ...] = (
    ("5m", 300), ("15m", 900), ("30m", 1800),
    ("1h", 3600), ("6h", 21600), ("24h", 86400),
)

# The horizons an alert IS measured at when nobody asked for anything.
#
# This used to be all six, and it was the largest recurring provider cost in
# the bot: every alert, wanted or not, bought six market reads and produced up
# to six Telegram replies. Two is what a call still needs to be gradeable --
# an early reading and a settled one -- and it is a 67% cut in the passive
# bill without giving up the performance history the dashboard is built on.
#
# The full ladder is not gone; it is now something a person switches on per
# token (`services/tracking_service.py`), which is the whole point of the
# change. PERF_HORIZONS is settable back to HORIZONS from the environment for
# anybody who wants the old behaviour.
PASSIVE_HORIZONS: tuple[tuple[str, int], ...] = (
    ("1h", 3600), ("24h", 86400),
)


def perf_horizons() -> tuple[tuple[str, int], ...]:
    """Which horizons a new alert schedules. Read per call, not at import.

    Per call so a test can move it and so `/set` could reach it later without a
    restart -- an import-time tuple is a value nobody can change on a running
    Railway container without a redeploy.
    """
    names = os.getenv("ALERT_PERF_HORIZONS", "").strip()
    if not names:
        return PASSIVE_HORIZONS
    if names.lower() in ("all", "full"):
        return HORIZONS
    if names.lower() in ("none", "off", "0"):
        return ()
    wanted = {n.strip() for n in names.split(",") if n.strip()}
    picked = tuple(h for h in HORIZONS if h[0] in wanted)
    # An unreadable setting falls back to the default rather than to nothing.
    # Scheduling zero horizons because somebody typed a name wrong would stop
    # performance history silently, and silence is what this file exists to
    # avoid producing.
    return picked or PASSIVE_HORIZONS


@safe(None)
def alert_message_for(chain, token, chat_id, wallet) -> int | None:
    """The message id of the newest alert card this room got for this wallet
    on this token, or None. A top-up card replies to it, so an add reads as
    the next line of the conversation its first buy started rather than as a
    new card with no context (reported: "should be a reply message").

    `ix_alerts_token` answers it; only cards Telegram accepted have a row,
    so the id names a message that was actually delivered."""
    row = engine.one(
        "SELECT a.message_id AS message_id FROM alerts a "
        "JOIN alert_wallets w ON w.alert_id = a.id AND w.chain = a.chain "
        "WHERE a.chain=? AND a.token=? AND a.chat_id=? AND w.wallet=? "
        "AND a.message_id IS NOT NULL "
        "ORDER BY a.triggered_at DESC, a.id DESC LIMIT 1",
        (chain, norm_address(chain, token), int(chat_id),
         norm_address(chain, wallet)))
    return int(row["message_id"]) if row and row.get("message_id") else None


@safe()
def alert_dormancy_for(chain, token, wallet) -> dict | None:
    """The newest dormancy assessment an alert STORED for this wallet on this
    token -- the first buy's check, for the top-up that follows it -- or None.

    alert_intel carries chain, token and wallet itself (written through
    `norm_address` by `record.alert_intel`), so no join is needed and
    `ix_intel_wallet` answers it. Rows without an assessment (a top-up's,
    since it is no longer assessed) are skipped; an 'unknown' one is kept,
    so an unreadable newer check is never overruled by an older verdict.
    `dormancy_thin` rides along: the first check's thin-history words (too
    few past gaps, OR under a week visible -- that branch stores a ratio),
    which a top-up must not read as a refutation (`ai.enrich`, 2c); rows
    written before the column read NULL, and a NULL `gap_ratio` beside a
    re_entry still says the few-gaps branch for them."""
    row = engine.one(
        "SELECT dormancy_class, dormancy_confidence, dormancy_verdict, gap_sec, "
        "gap_ratio, dormancy_thin FROM alert_intel WHERE chain=? AND wallet=? "
        "AND token=? "
        "AND dormancy_class IS NOT NULL "
        "ORDER BY alert_id DESC LIMIT 1",
        (chain, norm_address(chain, wallet), norm_address(chain, token)))
    return dict(row) if row else None


@safe()
def record_alert(chain, token, alert_type, *, symbol=None, watch_event_id=None,
                 trigger_price=None, trigger_mcap=None, trigger_liquidity=None,
                 wallets=None, chat_id=None, message_id=None,
                 payload=None) -> int | None:
    """An alert that was actually sent, plus the counts that make it gradeable.

    `wallets` is a list of {wallet, labels, buy_usd, worth_usd, worth_kind}.
    The per-category counts are derived from the labels rather than passed in,
    so the row cannot disagree with the wallet rows underneath it -- the same
    one-place-decides-one-fact rule audit/worth.py exists for.

    trigger_price / mcap / liquidity stay NULL when they could not be read. A
    performance number computed against a fabricated trigger is worse than no
    performance number, because it looks like a measurement.
    """
    chain = filed(chain, token, "record_alert")
    wallets = wallets or []
    counts = {"dormant": 0, "freshie": 0, "whale": 0, "smart_money": 0}
    for w in wallets:
        labels = set(w.get("labels") or [])
        if labels & {"dormant_7d", "dormant_10d"}:
            counts["dormant"] += 1
        if "fresh" in labels:
            counts["freshie"] += 1
        if "whale" in labels:
            counts["whale"] += 1
        if "smart_money" in labels:
            counts["smart_money"] += 1

    alert_id = engine.returning_id(
        "INSERT INTO alerts(watch_event_id,chain,token,symbol,alert_type,"
        "triggered_at,trigger_price,trigger_mcap,trigger_liquidity,"
        "wallets_involved,dormant_count,freshie_count,whale_count,"
        "smart_money_count,chat_id,message_id,payload) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (watch_event_id, chain, norm_address(chain, token), symbol, alert_type,
         _now(), trigger_price, trigger_mcap, trigger_liquidity,
         len(wallets), counts["dormant"], counts["freshie"], counts["whale"],
         counts["smart_money"], chat_id, message_id, engine.encode(payload)))
    if not alert_id:
        return None

    for w in wallets:
        engine.execute(
            "INSERT INTO alert_wallets(alert_id,chain,wallet,labels,buy_usd,"
            "worth_usd,worth_kind) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT (alert_id,chain,wallet) DO NOTHING",
            (alert_id, chain, norm_address(chain, w.get("wallet") or ""),
             engine.encode(w.get("labels") or []), w.get("buy_usd"),
             w.get("worth_usd"), w.get("worth_kind")), write=True)

    # The measurement schedule, written at trigger time. Rows exist as
    # 'pending' from the start so a horizon that is never measured is visibly
    # missing rather than silently absent.
    now = _now()
    horizons = perf_horizons()
    if horizons and (trigger_price is not None or trigger_mcap is not None):
        engine.executemany(
            "INSERT INTO alert_performance(alert_id,horizon,due_ts,status) "
            "VALUES(?,?,?,'pending') ON CONFLICT (alert_id,horizon) DO NOTHING",
            [(alert_id, name, now + secs) for name, secs in horizons])

    # And the permanent record of the wallets themselves.
    #
    # Here rather than in the alert path, so no caller can forget: a new alert
    # kind captures its wallets because it recorded an alert at all, not
    # because somebody remembered a line. The rows above are the ALERT's
    # wallets and go when an alert is pruned; these are the WALLET's history
    # and are never pruned, never joined to a watch, and survive the token
    # being unwatched -- which is the whole product rule.
    #
    # Imported inside the function because data/registry.py imports from this
    # module; at module scope that is a cycle.
    try:
        from . import registry
        registry.observe_alert(
            alert_id, chain, token, alert_type, wallets, symbol=symbol,
            token_context={"price": trigger_price, "mcap": trigger_mcap,
                           "liquidity": trigger_liquidity},
            observed_at=now)
    except Exception as e:                       # never into the alert path
        print("[data.record_alert] observe:", type(e).__name__, redact(e)[:120])

    return alert_id


@safe(0)
def schedule_horizons(alert_id: int, horizons) -> int:
    """Add measurement horizons to an alert that is already recorded.

    What tracking uses to buy back the fine-grained ladder for ONE token that
    somebody asked about. ON CONFLICT DO NOTHING means calling it twice, or
    calling it for a horizon the passive schedule already holds, changes
    nothing -- so two rooms tracking one token schedule one set of readings
    between them rather than one each.
    """
    known = dict(HORIZONS)
    rows = [(alert_id, n, _now() + known[n]) for n in (horizons or [])
            if n in known]
    if not rows:
        return 0
    engine.executemany(
        "INSERT INTO alert_performance(alert_id,horizon,due_ts,status) "
        "VALUES(?,?,?,'pending') ON CONFLICT (alert_id,horizon) DO NOTHING",
        rows)
    return len(rows)


@safe([])
def due_performance(limit: int = 30) -> list[dict]:
    """Alert horizons that have come due and not been measured.

    With the alert's largest buy (`buy_usd`): `record_performance` holds
    the trigger cap to it ($Dacity, owner 2026-10-21 -- a child token's
    $3.5k cap under a $5.0k buy measured "+391,800%")."""
    return engine.query(
        "SELECT p.alert_id, p.horizon, p.due_ts, a.chain, a.token, a.symbol, "
        "a.trigger_price, a.trigger_mcap, "
        "(SELECT MAX(w.buy_usd) FROM alert_wallets w "
        " WHERE w.alert_id = p.alert_id) AS buy_usd "
        "FROM alert_performance p "
        "JOIN alerts a ON a.id = p.alert_id "
        "WHERE p.status='pending' AND p.due_ts<=? ORDER BY p.due_ts LIMIT ?",
        (_now(), limit))


# What a MEASURED horizon looks like in SQL, written once.
#
# `record_performance` below stores 'ok' when a reading landed and
# 'unreadable' when nothing would quote the token. Five readers across
# `services/` filtered `status='done'` instead -- a value nothing has ever
# written -- so every outcome in the dashboard read as ungraded: win rates,
# median ROI, the consistency ranking, the discovery stats and the outcome
# column on a wallet's alerts. The bot was measuring the horizons, storing
# them, and then failing to find them.
#
# It survived because the TESTS inserted `status='done'` by hand, so every
# reader was asserted against a spelling the writer does not produce. This
# constant exists so there is one place that decides, and 'done' stays in it
# for the rows those older fixtures wrote.
MEASURED_STATUSES = ("ok", "done")
MEASURED_SQL = "status IN ('ok','done')"


def measured_sql(alias: str = "") -> str:
    """`status IN (...)`, optionally qualified by a table alias."""
    prefix = f"{alias}." if alias else ""
    return f"{prefix}status IN ('ok','done')"


@safe()
def record_performance(alert_id: int, horizon: str, *, price_usd=None,
                       mcap_usd=None, liquidity_usd=None,
                       trigger_price=None, trigger_mcap=None,
                       buy_usd=None) -> None:
    """One measurement, and the running extremes it moves.

    pct_change prefers price and falls back to market cap, and is left NULL
    when neither the trigger nor the reading is available -- "we could not
    measure it" is a status, and `status` says which: 'ok' or 'unreadable'.

    And 'bad_baseline' (outside `measured_sql`, pct NULL, no extremes) when
    the trigger cap could not be the token's cap at the alert's buy
    (`cardkit.cap_fits`, the one rule): the $Dacity alert (owner,
    2026-10-21) was stored at a pump.fun child's $3.5k cap under a $5.0k
    buy and measured "+391,800%" into every win rate. The reading itself
    is real and is kept; only the multiple from that baseline is refused.
    """
    bad = bool(trigger_mcap) and not cap_fits(trigger_mcap, buy_usd)
    pct = None
    if bad:
        pass
    elif price_usd is not None and trigger_price:
        pct = (price_usd / trigger_price - 1) * 100
    elif mcap_usd is not None and trigger_mcap:
        pct = (mcap_usd / trigger_mcap - 1) * 100

    status = ("bad_baseline" if bad else
              "ok" if (price_usd is not None or mcap_usd is not None)
              else "unreadable")
    engine.execute(
        "INSERT INTO alert_performance(alert_id,horizon,due_ts,measured_at,"
        "price_usd,mcap_usd,liquidity_usd,pct_change,status) "
        "VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (alert_id,horizon) DO UPDATE SET measured_at=excluded.measured_at, "
        "price_usd=excluded.price_usd, mcap_usd=excluded.mcap_usd, "
        "liquidity_usd=excluded.liquidity_usd, pct_change=excluded.pct_change, "
        "status=excluded.status",
        (alert_id, horizon, _now(), _now(), price_usd, mcap_usd,
         liquidity_usd, pct, status), write=True)
    if price_usd is not None and not bad:
        _update_extremes(alert_id, price_usd, pct)


@safe()
def _update_extremes(alert_id: int, price: float, pct: float | None) -> None:
    """ATH, ATL, peak ROI and max drawdown, kept as running values.

    Computed from the measurements actually taken, so they are extremes OF WHAT
    WAS SAMPLED and not of the token's continuous price. A dashboard must say
    so; storing them as if they were true highs would be a claim the sampling
    does not support.
    """
    row = engine.one("SELECT ath_price, atl_price, peak_roi_pct, "
                     "max_drawdown_pct FROM alerts WHERE id=?", (alert_id,))
    if row is None:
        return
    ath = row.get("ath_price")
    atl = row.get("atl_price")
    peak = row.get("peak_roi_pct")
    dd = row.get("max_drawdown_pct")

    new_ath = price if ath is None or price > ath else ath
    new_atl = price if atl is None or price < atl else atl
    new_peak = pct if pct is not None and (peak is None or pct > peak) else peak
    # Drawdown from the highest point seen so far, which is what a reader means
    # by "how far did it give back".
    new_dd = dd
    if new_ath:
        fall = (price / new_ath - 1) * 100
        if dd is None or fall < dd:
            new_dd = fall
    engine.execute(
        "UPDATE alerts SET ath_price=?, ath_ts=CASE WHEN ?=1 THEN ? ELSE ath_ts END, "
        "atl_price=?, atl_ts=CASE WHEN ?=1 THEN ? ELSE atl_ts END, "
        "peak_roi_pct=?, max_drawdown_pct=? WHERE id=?",
        (new_ath, 1 if new_ath != ath else 0, _now(),
         new_atl, 1 if new_atl != atl else 0, _now(),
         new_peak, new_dd, alert_id), write=True)


@safe({})
def latest_snapshots(pairs: list) -> dict:
    """The most recent stored market reading per (chain, token). One query.

    `pairs` is [(chain, token), ...]. Returns {(chain, token): row}, and a
    token nobody has ever snapshotted is simply absent -- the caller renders
    that as NOT MEASURED rather than as a price of zero.

    This exists so the watchboard can show market data WITHOUT the browser
    causing a provider call. §22: the dashboard consumes snapshots, it does
    not recreate intelligence. Every row here was written by a sweep that was
    going to run anyway, so opening the page costs nothing.

    `ts` travels with every row, because a stored price is only useful beside
    its age -- a figure from two hours ago presented as current is the
    "unknown wearing a number" this codebase keeps finding.
    """
    keys = [(c, norm_address(c, t)) for c, t in (pairs or []) if c and t]
    if not keys:
        return {}
    out: dict = {}
    for i in range(0, len(keys), 200):
        chunk = keys[i:i + 200]
        marks = ",".join("(?,?)" for _ in chunk)
        flat: list = []
        for c, t in chunk:
            flat += [c, t]
        # The newest row per token by joining on its MAX(ts), which the
        # (chain, token, ts) index answers per group. It used to read EVERY
        # snapshot the token ever had, oldest first, and keep the last --
        # on the watchboard's ten-second poll, for tokens snapshotted at every
        # alert horizon for days. Still no window function, which SQLite's
        # older builds and the Postgres translation would have to agree about.
        for r in engine.query(
                f"SELECT s.chain AS chain, s.token AS token, s.ts AS ts, "
                f"s.price_usd AS price_usd, s.mcap_usd AS mcap_usd, "
                f"s.liquidity_usd AS liquidity_usd, s.volume24h AS volume24h "
                f"FROM token_performance_snapshots s JOIN ("
                f"SELECT chain, token, MAX(ts) AS mts FROM "
                f"token_performance_snapshots WHERE (chain, token) IN ({marks}) "
                f"GROUP BY chain, token) m ON s.chain = m.chain "
                f"AND s.token = m.token AND s.ts = m.mts ORDER BY s.id ASC",
                tuple(flat)) or []:
            out[(r["chain"], r["token"])] = r
    return out


def cap_of(market: dict | None) -> tuple:
    """The cap to store for a market row, and WHICH NUMBER IT IS.

    One function because three writers had this fallback copied -- the
    watch sweep, the wallet holdings refresh and the token read -- and
    all three dropped the distinction on the floor afterwards, so an FDV
    landed in `mcap_usd` and every reader called it a market cap. A token
    with most of its supply locked was then shown a figure several times
    its own market cap under the heading "Current MC".

    FDV IS A FALLBACK, NOT A SYNONYM. Storing it is right -- some number
    beats none -- and calling it the other thing is not.
    """
    m = market or {}
    if m.get("marketCap") is not None:
        return m["marketCap"], "market_cap"
    if m.get("fdv") is not None:
        return m["fdv"], "fdv"
    return None, None


@safe()
def snapshot_token(chain, token, *, price_usd=None, mcap_usd=None,
                   liquidity_usd=None, volume24h=None, source=None,
                   measure=None) -> None:
    chain = filed(chain, token, "snapshot_token")
    engine.execute(
        "INSERT INTO token_performance_snapshots(chain,token,ts,price_usd,"
        "mcap_usd,liquidity_usd,volume24h,source,measure) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (chain, norm_address(chain, token), _now(), price_usd, mcap_usd,
         liquidity_usd, volume24h, source, measure), write=True)


# ------------------------------------------------- users and analytics ----

@safe()
def touch_user(telegram_id: int, username: str | None = None) -> None:
    now = _now()
    engine.execute(
        "INSERT INTO users(telegram_id,username,first_seen,last_seen,"
        "command_count) VALUES(?,?,?,?,0) "
        "ON CONFLICT (telegram_id) DO UPDATE SET "
        "username=COALESCE(excluded.username, users.username), "
        "last_seen=excluded.last_seen",
        (telegram_id, username, now, now), write=True)


@safe()
def record_command(command: str, *, telegram_id=None, chat_id=None,
                   chain=None, entity=None, ok=True, error=None,
                   duration_ms=None) -> None:
    """One command, with the shape of its argument and never its text.

    `entity` is an address or a token when one was given, and NULL otherwise.
    Nothing here stores message contents, display names or chat titles -- the
    dashboard question is who uses the bot and what for, and that needs an id
    and a verb.
    """
    engine.execute(
        "INSERT INTO commands(telegram_id,chat_id,command,chain,entity,ok,"
        "error,duration_ms,ts) VALUES(?,?,?,?,?,?,?,?,?)",
        (telegram_id, str(chat_id) if chat_id is not None else None, command,
         chain, entity, 1 if ok else 0, (error or None), duration_ms, _now()),
        write=True)
    if telegram_id:
        engine.execute(
            "UPDATE users SET command_count=command_count+1, last_seen=? "
            "WHERE telegram_id=?", (_now(), telegram_id), write=True)


@safe()
def record_activity(telegram_id: int, kind: str, *, chat_id=None,
                    detail: str | None = None) -> None:
    engine.execute(
        "INSERT INTO user_activity(telegram_id,chat_id,kind,detail,ts) "
        "VALUES(?,?,?,?,?)",
        (telegram_id, str(chat_id) if chat_id is not None else None, kind,
         (detail or "")[:200] or None, _now()), write=True)


# `record_scan` WAS REMOVED HERE. It was the only writer of the `scans`
# table, nothing called it (its one caller, `data.record.scan`, was itself
# never called), and four surfaces read that table and reported zero.
# `services.wallet_discovery.record_scan` writes the `discovery_runs`
# ledger, which is the one every surface now reads.


# ------------------------------------------------------------- reading ----

@safe({})
def overview(hours: int = 24, fields=None) -> dict:
    """The numbers a dashboard opens with. One query each, all indexed.

    `fields` names which of them to actually run; the rest come back None,
    which is what they mean -- not asked for, as distinct from zero. The
    keys are always present so no caller has to learn a new shape.
    """
    cutoff = _now() - hours * 3600
    q = engine.scalar
    # `fields` IS NOT AN OPTIMISATION FOR ITS OWN SAKE. Every entry below is
    # a COUNT, one of them over `trades`, and this dict is built on the
    # Command Centre's thirty-second poll -- which reads five of them. The
    # rest were a full count of the largest table in the store, three times
    # a minute, for a number nothing rendered.
    #
    # The default is still EVERYTHING, so /overview and anything else that
    # asked for the whole picture keeps getting it; only a caller that
    # names what it reads pays less.
    want = None if fields is None else set(fields)

    def pick(key, value):
        return value() if (want is None or key in want) else None

    return {
        "hours": hours,
        "wallets": pick("wallets", lambda: q(
            "SELECT COUNT(*) AS n FROM wallets", default=0)),
        "tokens": pick("tokens", lambda: q(
            "SELECT COUNT(*) AS n FROM tokens", default=0)),
        "trades": pick("trades", lambda: q(
            "SELECT COUNT(*) AS n FROM trades", default=0)),
        "alerts_total": pick("alerts_total", lambda: q(
            "SELECT COUNT(*) AS n FROM alerts", default=0)),
        "alerts_window": pick("alerts_window", lambda: q(
            "SELECT COUNT(*) AS n FROM alerts WHERE triggered_at>=?",
            (cutoff,), default=0)),
        "watches_active": pick("watches_active", lambda: q(
            "SELECT COUNT(*) AS n FROM watch_targets WHERE active=1",
            default=0)),
        "commands_window": pick("commands_window", lambda: q(
            "SELECT COUNT(*) AS n FROM commands WHERE ts>=?",
            (cutoff,), default=0)),
        "users": pick("users", lambda: q(
            "SELECT COUNT(*) AS n FROM users", default=0)),
        # THE ONE LEDGER. `scans` has had no writer since .165, so this
        # number was 0 in every stats panel that read it while the bot
        # was running scans all day. `services.md`: never read it again.
        "scans_window": pick("scans_window", lambda: q(
            "SELECT COUNT(*) AS n FROM discovery_runs WHERE started_at>=?",
            (cutoff,), default=0)),
    }


# How many past signals a card or a page shows. Five is what fits on a phone
# without pushing the event itself off the screen.
RECENT_SIGNALS = 5


@safe([])
def recent_signals(chain: str, *, wallet: str | None = None,
                   token: str | None = None, limit: int = RECENT_SIGNALS,
                   before_id: int | None = None) -> list[dict]:
    """The last few alerts about this wallet, or this token, with outcomes.

    ONE implementation, read by the Telegram card and by the dashboard, so the
    two cannot show a different history of the same wallet.

    `before_id` exists for the card: an alert must not list itself among the
    signals that preceded it, and "the last five" computed a moment after the
    row is written would include the row.

    Alert-time and outcome fields are kept apart in the shape returned:
    `signal_score` is what was known then, `peak_roi_pct` is what happened
    after. Mixing them is how a history becomes future-leaky.
    """
    where, args = ["1=1"], []
    if chain:
        where.append("a.chain=?")
        args.append(chain)
    if wallet:
        where.append("aw.wallet=?")
        args.append(norm_address(chain, wallet))
    if token:
        where.append("a.token=?")
        args.append(norm_address(chain, token))
    if before_id:
        where.append("a.id<?")
        args.append(int(before_id))

    join = ("JOIN alert_wallets aw ON aw.alert_id=a.id " if wallet else "")
    return engine.query(
        f"SELECT a.id, a.chain, a.token, a.symbol, a.alert_type, "
        f"a.triggered_at, a.trigger_mcap, a.peak_roi_pct, a.max_drawdown_pct, "
        f"i.signal_score, i.buy_significance, i.wallet_quality "
        f"FROM alerts a {join}"
        f"LEFT JOIN alert_intel i ON i.alert_id=a.id AND i.chain=a.chain "
        f"WHERE {' AND '.join(where)} "
        f"ORDER BY a.triggered_at DESC LIMIT ?", (*args, limit))


#: How many of a wallet's newest alert ROWS `wallet_past` folds. Rows are
#: PER ROOM (one buy carded in three rooms is three rows), so this bounds the
#: read, not the tokens it finds -- a busy wallet's count is "at least".
WALLET_PAST_ROWS = 60


@safe(None)
def wallet_past(chain: str, wallet: str, *, token: str | None = None,
                before: int | None = None,
                limit: int = WALLET_PAST_ROWS) -> dict | None:
    """What RayTrack has already SEEN this wallet do, for a big or dormant
    buy's card (owner, 2026-10-21: "detailed analysis of that alert and
    simultaneosly use the wallet intellligence to judge if that wallet is
    good potential wallet etc. even if it has less trading history"), in
    ONE round trip:

      events / measured / hit_2x / best_pct -- the TOKENS it was alerted
          on before, and how each ran after (`peak_roi_pct`, the best
          SAMPLED horizon -- "at least"). Counted per token, never per row:
          rows are PER ROOM, and a watch event's id is not on every room's
          row (`record_watch_event` is ON CONFLICT DO NOTHING, so the
          second room's INSERT hands back no id -- `engine.returning_id`
          says None on both backends now; SQLite's was a stale one), so
          grouping by it counted one buy carded in three rooms as three;
      wakeups / last_wakeup_at -- the tokens whose first-buy dormancy
          check said DORMANT: the times it woke before. A check that refuted
          the gap (re-entry, infrequent) or could not judge it is not a
          wake-up -- counting every checked event would say "woke 5x" of a
          wallet whose quiet spells were ordinary for it;
      early_winners -- excavated winners it was an early buyer of
          (`winner_buyers` on a watch that reached a milestone -- the same
          rule `wallet_import.propose_from_winners` counts).

    EARLIER means earlier than THIS wake-up, and never this token: `token`
    (the hit's mint) is left out, and so is every alert triggered at or
    after `before` (the hit's `ts - wokeSec`). Being read before the rooms
    is not enough (the review, 2026-10-21): a top-up's own token already
    has its first-buy alert row, so a $2.6k top-up read "alerted on 1 token
    · best ▲ 35%" of the very token it was adding to, still running; and a
    transaction with two watched legs read the FIRST leg's fresh alert as
    "woke 1x before" for the same wake-up.

    Bounded where the scan stops: `ix_alertwallets_wallet_id` (chain,
    wallet, alert_id) walked newest-first -- ids rise with time -- so the
    LIMIT ends the read. ORDER BY `a.triggered_at` joined and sorted every
    one of a busy wallet's rows (one per room) under the store lock before
    the cut: the 2026-10-21 `for_wallets` outage, smaller. `alert_intel`
    by its (chain, alert_id) key, `ix_winbuy_wallet`. None when the read
    failed -- a failed read is not "never alerted"."""
    w = norm_address(chain, wallet)
    cut, args = "", [chain, w, chain, w]
    if token:
        cut += "            AND a.token <> ? "
        args.append(norm_address(chain, token))
    if before:
        cut += "            AND a.triggered_at < ? "
        args.append(int(before))
    args.append(int(limit))
    row = engine.one(
        "SELECT COUNT(*) AS events, "
        "SUM(CASE WHEN q.peak IS NOT NULL THEN 1 ELSE 0 END) AS measured, "
        "SUM(CASE WHEN q.peak >= 100 THEN 1 ELSE 0 END) AS hit_2x, "
        "MAX(q.peak) AS best_pct, SUM(q.woke) AS wakeups, "
        "MAX(CASE WHEN q.woke = 1 THEN q.at END) AS last_wakeup_at, "
        "(SELECT COUNT(DISTINCT b.token) FROM winner_buyers b "
        " JOIN token_watches t ON t.chain = b.chain AND t.token = b.token "
        " WHERE b.chain = ? AND b.wallet = ? AND t.milestone IS NOT NULL) "
        "AS early_winners "
        "FROM (SELECT r.token AS tok, "
        "      MAX(r.peak_roi_pct) AS peak, "
        "      MAX(CASE WHEN i.dormancy_class = 'dormant' "
        "          THEN r.triggered_at END) AS at, "
        "      MAX(CASE WHEN i.dormancy_class = 'dormant' THEN 1 ELSE 0 END) "
        "      AS woke "
        "      FROM (SELECT a.id, a.chain, a.token, a.peak_roi_pct, "
        "            a.triggered_at FROM alert_wallets aw "
        "            JOIN alerts a ON a.id = aw.alert_id "
        "            AND a.chain = aw.chain "
        "            WHERE aw.chain = ? AND aw.wallet = ? " + cut +
        "            ORDER BY aw.alert_id DESC LIMIT ?) r "
        "      LEFT JOIN alert_intel i ON i.alert_id = r.id "
        "      AND i.chain = r.chain "
        "      GROUP BY r.token) q",
        tuple(args))
    if row is None:
        return None

    def n(k):
        return int(row.get(k) or 0)
    best = row.get("best_pct")
    return {"events": n("events"), "measured": n("measured"),
            "hit_2x": n("hit_2x"),
            "best_pct": float(best) if best is not None else None,
            "wakeups": n("wakeups"),
            "last_wakeup_at": (int(row["last_wakeup_at"])
                               if row.get("last_wakeup_at") is not None
                               else None),
            "early_winners": n("early_winners")}


@safe([])
def signal_performance(horizon: str = "24h", min_alerts: int = 1) -> list[dict]:
    """Which alert type actually performed, at one horizon.

    Only measured rows count. An alert whose horizon was never read contributes
    nothing rather than contributing a zero -- averaging unmeasured calls in as
    flat would understate a good signal and flatter a bad one equally.
    """
    return engine.query(
        "SELECT a.alert_type, COUNT(*) AS measured, "
        "AVG(p.pct_change) AS avg_pct, "
        "SUM(CASE WHEN p.pct_change > 0 THEN 1 ELSE 0 END) AS winners, "
        "MAX(p.pct_change) AS best, MIN(p.pct_change) AS worst "
        "FROM alert_performance p JOIN alerts a ON a.id=p.alert_id "
        "WHERE p.horizon=? AND " + measured_sql("p") + " AND p.pct_change IS NOT NULL "
        "GROUP BY a.alert_type HAVING COUNT(*)>=? ORDER BY avg_pct DESC",
        (horizon, min_alerts))


# ---------------------------------------------------------- funder kinds ---

@safe(0)
def save_funder_kinds(chain: str, verdicts: dict, rule_version: int,
                      ts: int) -> int:
    """One `funder_kinds` row per classified funder (`intel/funder_kind.
    Memo`, the worker's passes). A whole verdict replaces the last one --
    `classify_many` raises on a failed read, so a partial verdict never
    reaches here. Kind None (not classified) is never stored."""
    rows = [(chain, norm_address(chain, a), v["kind"], v.get("rule"),
             v.get("fan_out"), (str(v.get("why"))[:300]
                                if v.get("why") else None),
             int(rule_version), int(ts))
            for a, v in (verdicts or {}).items() if a and v and v.get("kind")]
    for i in range(0, len(rows), 200):
        engine.executemany(
            "INSERT INTO funder_kinds(chain,address,kind,rule,fan_out,why,"
            "rule_version,computed_at) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain, address) DO UPDATE SET kind=excluded.kind, "
            "rule=excluded.rule, fan_out=excluded.fan_out, why=excluded.why, "
            "rule_version=excluded.rule_version, "
            "computed_at=excluded.computed_at", rows[i:i + 200])
    return len(rows)


# ------------------------------------------------------ the good roster ---

_ROSTER_EVENT_SQL = (
    "INSERT INTO wallet_roster_events(chain,wallet,change,ts,"
    "before_label,after_label,why,silent,announced_at,kind,actor) "
    "VALUES(?,?,?,?,?,?,?,?,NULL,?,?)")


def _roster_event_args(chain, wallet, change, ts, before, after, why,
                       silent, kind, actor) -> tuple:
    return (chain, wallet, change, int(ts), before, after,
            (str(why)[:300] if why else None), 1 if silent else 0, kind,
            (str(actor)[:60] if actor else None))


@safe(None)
def record_roster_event(chain: str, wallet: str, change: str, ts: int,
                        before, after, why, silent: bool,
                        kind: str | None, actor: str | None = None) -> None:
    """One `wallet_roster_events` row (`services/wallet_roster.observe`):
    ADDED / REMOVED with the word before and after, why, whether it is part
    of a silent baseline -- and `kind`, the classification decided NOW
    (promoted; manual for the owner's own changes, with `actor`). The card
    and the dashboard read `kind`, never a re-reading of the wallet's later
    verdict: a pending removal stored as quiet was re-labelled "demoted" by
    the next rules (the review of the quiet route). NULL only on rows
    written before the column."""
    engine.execute(_ROSTER_EVENT_SQL,
                   _roster_event_args(chain, wallet, change, ts, before,
                                      after, why, silent, kind, actor),
                   write=True)


@safe(0)
def roster_join(chain: str, wallet: str, ts: int, label, reason) -> int:
    """A PROMOTION: the roster row, unless the wallet is already a member
    (the row is the lock -- 1 only when this call added it, so the caller
    records the event once) or the owner REMOVED it by hand
    (`wallet_roster_manual.removed` 1: never re-added automatically, master
    prompt 6.2). One transaction on the store's one connection, so the
    check and the insert cannot be split by a manual removal."""
    with engine.cursor(write=True) as cur:
        if cur is None:
            return 0
        cur.execute(engine._q("SELECT 1 AS x FROM wallet_roster_manual WHERE "
                              "chain=? AND wallet=? AND removed=1"),
                    (chain, wallet))
        if engine._rows(cur):
            return 0
        cur.execute(engine._q(
            "INSERT INTO wallet_roster(chain,wallet,entered_at,label,reason,"
            "updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT (chain, wallet) "
            "DO NOTHING"),
            (chain, wallet, int(ts), label,
             (str(reason)[:300] if reason else None), int(ts)))
        n = cur.rowcount
        # sqlite3 says -1 for what it cannot count: one row, as `affected`.
        return n if n is not None and n >= 0 else 1


@safe(None)
def roster_meets(chain: str, wallet: str, ts: int, label, reason) -> None:
    """A member that meets the rule: its word and reason kept current (so a
    later warning says what it WAS), and any stored warning cleared.

    A wallet the owner REMOVED has no roster row but may hold the warning
    its removal kept (`wallet_roster_manual.lapsed_*`); meeting the rule
    while removed ends that warning too. Without it an Add back after the
    wallet recovered and fell again printed "under the rule since" the
    FIRST fall, over the weeks it met the rule (the fix review)."""
    engine.execute(
        "UPDATE wallet_roster SET label=?, reason=?, updated_at=?, "
        "lapsed_at=NULL, lapsed_label=NULL, lapsed_why=NULL, "
        "lapsed_basis=NULL WHERE chain=? AND wallet=?",
        (label, (str(reason)[:300] if reason else None), int(ts), chain,
         wallet), write=True)
    engine.execute(
        "UPDATE wallet_roster_manual SET lapsed_at=NULL, lapsed_label=NULL, "
        "lapsed_why=NULL, lapsed_basis=NULL, "
        "updated_at=? WHERE chain=? AND wallet=? AND removed=1 "
        "AND lapsed_at IS NOT NULL", (int(ts), chain, wallet), write=True)


@safe(None)
def roster_opened(chain: str, wallet: str, ts: int) -> int | None:
    """The owner opened a good wallet's page: it is no longer "new" on
    Good wallets. Only the first open counts; 0 when it is not a member or
    was opened before. None when the store did not answer."""
    return engine.affected(
        "UPDATE wallet_roster SET opened_at=? WHERE chain=? AND wallet=? "
        "AND opened_at IS NULL", (int(ts), chain, wallet))


@safe(None)
def roster_all_opened(ts: int, chain: str | None = None) -> int | None:
    """"Mark all as seen": every new member, of one chain or all."""
    if chain:
        return engine.affected(
            "UPDATE wallet_roster SET opened_at=? WHERE opened_at IS NULL "
            "AND chain=?", (int(ts), chain))
    return engine.affected(
        "UPDATE wallet_roster SET opened_at=? WHERE opened_at IS NULL",
        (int(ts),))


@safe(None)
def roster_unopened(chain: str | None = None) -> int | None:
    """How many members are still "new" (never opened since joining)."""
    if chain:
        return engine.scalar(
            "SELECT COUNT(*) AS n FROM wallet_roster WHERE opened_at IS NULL "
            "AND chain=?", (chain,), default=0)
    return engine.scalar("SELECT COUNT(*) AS n FROM wallet_roster WHERE "
                         "opened_at IS NULL", default=0)


@safe(0)
def roster_lapse(chain: str, wallet: str, ts: int, label, why) -> int:
    """A member whose verdict no longer meets the rule KEEPS its row (master
    prompt 6.2: "NEVER automatically remove a promoted wallet") and gets
    the stored warning: since when -- the FIRST pass that found it under
    the rule, kept by COALESCE across passes -- and `judge`'s word and why,
    kept current. Its earned `label` / `reason` are not touched. Returns 1
    when this call STARTED the lapse (it met the rule before), else 0."""
    started = engine.affected(
        "UPDATE wallet_roster SET lapsed_at=?, lapsed_label=?, lapsed_why=?, "
        "lapsed_basis=NULL, updated_at=? WHERE chain=? AND wallet=? "
        "AND lapsed_at IS NULL",
        (int(ts), label, (str(why)[:300] if why else None), int(ts), chain,
         wallet))
    if not started:
        engine.execute(
            "UPDATE wallet_roster SET lapsed_label=?, lapsed_why=?, "
            "updated_at=? WHERE chain=? AND wallet=?",
            (label, (str(why)[:300] if why else None), int(ts), chain,
             wallet), write=True)
    return 1 if started else 0


#: The roster row a manual removal takes away, kept on the manual row --
#: its stored warning too: dropping it made an add-back restart the
#: warning at the add-back ("no longer meets the rule since <today>" for a
#: wallet ten days under it; the review).
_ROSTER_KEEP = ("label", "reason", "entered_at", "lapsed_at", "lapsed_label",
                "lapsed_why", "lapsed_basis")

#: `wallet_roster.lapsed_basis` for a member the owner added back already
#: under the rule: when it fell under is not known, only that it was.
LAPSED_ADDED_BACK = "added_back"


@safe(None)
def roster_remove_manually(chain: str, wallet: str, ts: int, by: str | None,
                           note: str | None) -> dict | None:
    """The owner's MANUAL removal from Good Wallets (master prompt 6.2), in
    ONE transaction: the roster row goes, the `wallet_roster_manual` row
    records who, when and the note -- with the roster row's word, reason
    and entry time, so nothing is destroyed -- and stays `removed` 1, which
    every automatic path reads before adding (no silent re-addition); and a
    `wallet_roster_events` row (REMOVED, kind 'manual', `actor`) is the
    change log and the Home card's entry. The wallet's history, discovery
    records, verdict and trades are not touched.

    {"removed": True, label, reason, entered_at} when it was on the roster;
    {"removed": False} when it was not (nothing written); None when the
    store failed (nothing half-written: the transaction rolls back)."""
    note = (str(note).strip()[:300] or None) if note else None
    with engine.cursor(write=True) as cur:
        if cur is None:
            return None
        cur.execute(engine._q(f"SELECT {', '.join(_ROSTER_KEEP)} FROM "
                              "wallet_roster WHERE chain=? AND wallet=?"),
                    (chain, wallet))
        rows = engine._rows(cur)
        if not rows:
            return {"removed": False}
        row = {k: rows[0].get(k) for k in _ROSTER_KEEP}
        cur.execute(engine._q("DELETE FROM wallet_roster WHERE chain=? AND "
                         "wallet=?"), (chain, wallet))
        # A wallet removed before, added back and removed again keeps its
        # last add-back (restored_*) beside the new removal: the change log
        # has every action; this row is the current state. Its warning is
        # the roster row's NOW (a lapse that cleared before this removal is
        # no warning, so no COALESCE); its `entered_at` is the FIRST
        # promotion's -- the roster row's own is the add-back time, and
        # preferring it lost the original once the promotion event was
        # pruned (the review).
        cur.execute(engine._q(
            "INSERT INTO wallet_roster_manual(chain,wallet,removed,removed_at,"
            "removed_by,removed_note,label,reason,entered_at,updated_at,"
            "lapsed_at,lapsed_label,lapsed_why,lapsed_basis) "
            "VALUES(?,?,1,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (chain, wallet) "
            "DO UPDATE SET removed=1, removed_at=excluded.removed_at, "
            "removed_by=excluded.removed_by, removed_note=excluded.removed_note, "
            "label=COALESCE(excluded.label, wallet_roster_manual.label), "
            "reason=COALESCE(excluded.reason, wallet_roster_manual.reason), "
            "entered_at=COALESCE(wallet_roster_manual.entered_at, "
            "excluded.entered_at), updated_at=excluded.updated_at, "
            "lapsed_at=excluded.lapsed_at, lapsed_label=excluded.lapsed_label, "
            "lapsed_why=excluded.lapsed_why, "
            "lapsed_basis=excluded.lapsed_basis"),
            (chain, wallet, int(ts), by, note, row["label"], row["reason"],
             row["entered_at"], int(ts), row["lapsed_at"], row["lapsed_label"],
             row["lapsed_why"], row["lapsed_basis"]))
        cur.execute(engine._q(_ROSTER_EVENT_SQL), _roster_event_args(
            chain, wallet, "REMOVED", ts, row["label"], None, note, False,
            "manual", by))
    return {"removed": True, **row}


@safe(None)
def roster_restore_manually(chain: str, wallet: str, ts: int, by: str | None,
                            note: str | None, *, label: str | None,
                            reason: str | None, lapsed: dict | None) -> dict | None:
    """The owner's explicit "Add back to Good Wallets", in ONE transaction:
    only for a wallet the owner REMOVED (`wallet_roster_manual.removed` 1).
    The roster row comes back -- `label` / `reason` as the caller judged
    them, else the word it had when removed; `lapsed` ({label, why}) when
    its verdict does not meet the rule today, so the row carries its
    warning from the start: since the warning the removal KEPT when there
    is one (its start and basis), else `LAPSED_ADDED_BACK` at the add-back
    -- "under the rule when added back", never a start date nobody saw
    (the review) -- the manual row turns `removed` 0 with who, when and
    the note, and an ADDED event (kind 'manual', `actor`) is written.
    {"restored": True, label, lapsed_at, lapsed_basis} / {"restored":
    False} (not manually removed, nothing written) / None (the store
    failed, rolled back)."""
    note = (str(note).strip()[:300] or None) if note else None
    with engine.cursor(write=True) as cur:
        if cur is None:
            return None
        cur.execute(engine._q("SELECT removed, label, reason, lapsed_at, "
                              "lapsed_basis FROM wallet_roster_manual "
                              "WHERE chain=? AND wallet=?"), (chain, wallet))
        rows = engine._rows(cur)
        if not rows or not int(rows[0].get("removed") or 0):
            return {"restored": False}
        word = label or rows[0].get("label")
        why = reason or rows[0].get("reason")
        at = basis = lp_label = lp_why = None
        if lapsed:
            kept = rows[0].get("lapsed_at")
            at = int(kept) if kept is not None else int(ts)
            basis = (rows[0].get("lapsed_basis") if kept is not None
                     else LAPSED_ADDED_BACK)
            lp_label = lapsed.get("label")
            lp_why = str(lapsed["why"])[:300] if lapsed.get("why") else None
        cur.execute(engine._q(
            "INSERT INTO wallet_roster(chain,wallet,entered_at,label,reason,"
            "updated_at,lapsed_at,lapsed_label,lapsed_why,lapsed_basis) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT (chain, wallet) "
            "DO NOTHING"),
            (chain, wallet, int(ts), word, why, int(ts), at, lp_label, lp_why,
             basis))
        cur.execute(engine._q(
            "UPDATE wallet_roster_manual SET removed=0, restored_at=?, "
            "restored_by=?, restored_note=?, updated_at=? "
            "WHERE chain=? AND wallet=?"),
            (int(ts), by, note, int(ts), chain, wallet))
        cur.execute(engine._q(_ROSTER_EVENT_SQL), _roster_event_args(
            chain, wallet, "ADDED", ts, None, word, note, False, "manual", by))
    return {"restored": True, "label": word, "lapsed_at": at,
            "lapsed_basis": basis}


# ---------------------------------------------------- the recent checkup ---
#
# `wallet_checkups` (`services/wallet_checkup.py`): one row per wallet. The
# CHECKPOINT columns move only through `checkup_finish(checkpoint=...)` and
# only forward: a complete checkup, a first checkup's baseline, or a move
# past an unread gap (each said in its result). A blocked, busy, failed,
# interrupted or plain partial checkup records what happened in `result`
# and leaves where the next one starts exactly where it was.

@safe(False)
def checkup_begin(chain: str, wallet: str, started_at: int) -> bool:
    """Mark one wallet's checkup RUNNING (insert or claim the row). The
    checkpoint and the previous `result` are untouched until it finishes."""
    return bool(engine.execute(
        "INSERT INTO wallet_checkups(chain,wallet,state,stage,started_at,"
        "finished_at,runs) VALUES(?,?,'RUNNING','starting',?,NULL,1) "
        "ON CONFLICT (chain, wallet) DO UPDATE SET state='RUNNING', "
        "stage='starting', started_at=excluded.started_at, finished_at=NULL, "
        "runs=wallet_checkups.runs+1",
        (chain, norm_address(chain, wallet), int(started_at)), write=True))


@safe(False)
def checkup_stage(chain: str, wallet: str, stage: str) -> bool:
    """Where a RUNNING checkup is (reading / analysing), for the page's
    progress line."""
    return bool(engine.execute(
        "UPDATE wallet_checkups SET stage=? WHERE chain=? AND wallet=? AND "
        "state='RUNNING'", (str(stage)[:40], chain, norm_address(chain, wallet)),
        write=True))


@safe(False)
def checkup_finish(chain: str, wallet: str, state: str, finished_at: int,
                   result: dict, *, checkpoint: dict | None = None,
                   stretches: list | None = None) -> bool:
    """Store a finished checkup's `result`. With `checkpoint` the
    checkpoint moves too: the snapshot is replaced whole, `read_ts` /
    `through_ts` / `max_trade_id` only ever move forward (GREATEST) and a
    missing `through_ref` keeps the last one. `ok_at` -- when the last
    COMPLETE checkup was -- moves only when `checkpoint["complete"]`: a
    baseline or a move past an unread gap is a checkpoint, never a
    complete checkup. `stretches` (a list, [] included) replaces the
    checkup's own unread stretches; None leaves them as they were -- a
    checkup that stopped on an exception decided nothing about them, and
    writing [] there would erase a stretch nobody read."""
    addr = norm_address(chain, wallet)
    keep = stretches is None
    extra = "" if keep else ", stretches=?"
    tail = () if keep else (engine.encode(list(stretches)),)
    if checkpoint is None:
        return bool(engine.execute(
            "UPDATE wallet_checkups SET state=?, stage=NULL, finished_at=?, "
            f"result=?{extra} WHERE chain=? AND wallet=?",
            (state, int(finished_at), engine.encode(result), *tail, chain,
             addr), write=True))
    ok_at = int(finished_at) if checkpoint.get("complete") else None
    return bool(engine.execute(
        "UPDATE wallet_checkups SET state=?, stage=NULL, finished_at=?, "
        "result=?, ok_at=COALESCE(?, ok_at), read_ts=GREATEST(read_ts, ?), "
        "through_ts=GREATEST(through_ts, ?), "
        "through_ref=COALESCE(?, through_ref), "
        f"max_trade_id=GREATEST(max_trade_id, ?), snapshot=?{extra} "
        "WHERE chain=? AND wallet=?",
        (state, int(finished_at), engine.encode(result), ok_at,
         checkpoint.get("read_ts"), checkpoint.get("through_ts"),
         checkpoint.get("through_ref"), checkpoint.get("max_trade_id"),
         engine.encode(checkpoint.get("snapshot") or {}), *tail, chain,
         addr), write=True))

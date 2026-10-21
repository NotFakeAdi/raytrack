"""The wallet universe and the token watches. RayTrack 2.0's store layer.

`docs/RAYTRACK_OBJECTIVE.md` is what this implements. Everything here is
additive: `trades` remains the canonical trade record and nothing in this
module copies one, `wallets` remains the identity registry, and
`wallet_status` keeps its own vocabulary for the older screens.

Every writer is wrapped, like the rest of `data/`. Persistence is a side
effect of the product working, never a precondition for it -- an exception
raised in here must never reach the thing that decided to call it.

TWO RULES THIS MODULE ENFORCES, both of which are requirements rather than
preferences:

  * **Provenance, not scores.** Every lifecycle change records why, on what
    evidence, from which state. An operator who cannot see why a wallet is
    tracked cannot correct it, and "one opaque score" is named in the
    objective as a thing this product must not become.

  * **Archived is not deleted.** Nothing here removes a row. A watch that
    ends becomes ARCHIVED with an outcome; a wallet that fails becomes
    RETIRED and stays searchable and restorable.
"""
from __future__ import annotations

from audit.cardkit import cap_fits

from . import engine
from data import repo as _repo
from .repo import safe, _now
from .models import norm_address

# ------------------------------------------------------------ vocabulary --

SEED, TRACKING, PROBATION = "SEED", "TRACKING", "PROBATION"
PROMOTED, PAUSED, RETIRED = "PROMOTED", "PAUSED", "RETIRED"
WALLET_STATES = (SEED, TRACKING, PROBATION, PROMOTED, PAUSED, RETIRED)

#: The states whose wallets the engine actually streams and alerts on.
#: PROBATION is included deliberately -- a wallet on probation is being
#: OBSERVED, and observing it is the only way the seven days mean anything.
LIVE_STATES = (SEED, TRACKING, PROBATION, PROMOTED)

DISCOVERED, WATCHING, ACTIVE = "DISCOVERED", "WATCHING", "ACTIVE"
MILESTONE, WINNER, ARCHIVED = "MILESTONE", "WINNER", "ARCHIVED"
WATCH_PAUSED = "PAUSED"
WATCH_STATES = (DISCOVERED, WATCHING, ACTIVE, MILESTONE, WINNER,
                WATCH_PAUSED, ARCHIVED)
#: A watch in one of these is still being evaluated.
OPEN_WATCH_STATES = (DISCOVERED, WATCHING, ACTIVE, MILESTONE, WINNER)

TRACKED_WALLET_BUY = "TRACKED_WALLET_BUY"
RADAR_DISCOVERY = "RADAR_DISCOVERY"
MANUAL_WATCH = "MANUAL_WATCH"
SCAN = "SCAN"
#: The reasons a watch may be OPENED with. RADAR_DISCOVERY is not one: the
#: radar is retired, and a reason still accepted here is a write path a
#: revived caller could use without anyone noticing -- the owner's rule is
#: that a retired system cannot silently restart.
WATCH_REASONS = (TRACKED_WALLET_BUY, MANUAL_WATCH, SCAN)
#: Reasons only READ. Watches the radar opened are still stored, and a
#: retired source is not a blank one: the readers (/watchlist, the dashboard
#: watch list) keep the display word for them.
LEGACY_WATCH_REASONS = (RADAR_DISCOVERY,)

#: Default watch length. Section 7: 48 hours, configurable.
DEFAULT_WATCH_SECONDS = 48 * 3600
#: Section 20: a newly discovered wallet is observed for seven days before
#: anything is concluded about it.
PROBATION_SECONDS = 7 * 86400
#: Section 9's milestones, ascending. Order matters: `_milestone_for` walks
#: it backwards to find the highest one reached.
MILESTONES = ((2.0, "2x"), (5.0, "5x"), (10.0, "10x"), (20.0, "20x"))


def _key(chain: str, address: str) -> tuple[str, str]:
    """Chain is part of identity, and EVM folds case while Solana must not.

    `norm_address` is the one place that knows the difference. Calling it
    here rather than in each verb means a wallet imported checksummed from a
    CSV and the same wallet arriving lower-cased from a webhook are one row,
    not two that each hold half the history.
    """
    return (chain or "").strip().lower(), norm_address(chain, address)


# --------------------------------------------------------- wallet universe --

@safe(None)
def upsert_wallet(chain: str, address: str, *, name=None, source="manual",
                  status=None, added_by=None, found_via_token=None,
                  found_reason=None, notes=None) -> str | None:
    """Put a wallet in the universe, or enrich the row that is already there.

    Idempotent by constraint, which is what makes the import in section 5
    safe to run twice. Returns the address as stored, or None if the store
    refused it.

    `COALESCE(excluded.x, table.x)` on every optional column: a second import
    that omits a name must not blank the name somebody typed. The one
    exception is `status`, which is only ever set here when a caller asks --
    a re-import must not quietly drag a PROMOTED wallet back to SEED.
    """
    ch, addr = _key(chain, address)
    if not addr:
        return None
    now = _now()
    engine.execute(
        "INSERT INTO wallet_universe(chain,address,name,status,source,"
        "found_via_token,found_reason,added_by,notes,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,address) DO UPDATE SET "
        "name=COALESCE(excluded.name, wallet_universe.name), "
        "source=COALESCE(wallet_universe.source, excluded.source), "
        "found_via_token=COALESCE(wallet_universe.found_via_token, "
        "excluded.found_via_token), "
        "found_reason=COALESCE(wallet_universe.found_reason, "
        "excluded.found_reason), "
        "notes=COALESCE(excluded.notes, wallet_universe.notes), "
        "updated_at=excluded.updated_at",
        (ch, addr, name, status or SEED, source, found_via_token,
         found_reason, added_by, notes, now, now), write=True)
    return addr


@safe(False)
def set_wallet_status(chain: str, address: str, to_status: str, *,
                      why: str = "", evidence: dict | None = None,
                      actor: str = "system") -> bool:
    """Move a wallet through its lifecycle, and write down why.

    The event row is not optional bookkeeping -- it IS the feature. Section
    23 requires a promotion to record why, on what evidence, from which
    state; a status column answers "what" and never "why", and six months
    later "why is this wallet tracked" is the only question anybody asks.
    """
    ch, addr = _key(chain, address)
    if not addr or to_status not in WALLET_STATES:
        return False
    # Spec section 21: a DORMANT wallet is never retired by the machine.
    # The probation judge already holds them; this is the floor under every
    # other automated caller, present or future. An operator (any actor
    # other than "system") can still decide otherwise, and it is recorded.
    if to_status == RETIRED and actor == "system":
        from . import registry
        # None: a dormancy source could not be read -- not a finding that
        # the wallet is not dormant, so the machine does not retire it.
        known = registry.dormant_among(ch, [addr])
        if known is None or addr in known:
            return False
    now = _now()
    row = engine.one(
        "SELECT status FROM wallet_universe WHERE chain=? AND address=?",
        (ch, addr))
    was = (row or {}).get("status")
    stamp = {PROMOTED: "promoted_at", RETIRED: "retired_at",
             PAUSED: "paused_at", TRACKING: "tracking_started_at"}.get(
                 to_status)
    sets = "status=?, updated_at=?"
    args: list = [to_status, now]
    if stamp:
        sets += f", {stamp}=?"
        args.append(now)
    if to_status == PROBATION:
        sets += ", probation_until=?"
        args.append(now + PROBATION_SECONDS)
    args += [ch, addr]
    engine.execute(f"UPDATE wallet_universe SET {sets} "
                   "WHERE chain=? AND address=?", tuple(args), write=True)
    engine.execute(
        "INSERT INTO wallet_lifecycle_events(chain,address,ts,from_status,"
        "to_status,why,evidence,actor) VALUES(?,?,?,?,?,?,?,?)",
        (ch, addr, now, was, to_status, (why or "")[:400],
         engine.encode(evidence or {}), actor), write=True)
    return True


@safe(None)
def get_wallet(chain: str, address: str) -> dict | None:
    ch, addr = _key(chain, address)
    return engine.one(
        "SELECT * FROM wallet_universe WHERE chain=? AND address=?",
        (ch, addr))


@safe(False)
def is_tracked(chain: str, address: str) -> bool:
    """Is this wallet one the product is streaming?

    The hot question: asked once per incoming trade, so it is one indexed
    read and nothing else. A wallet that is PAUSED or RETIRED is in the
    universe and is not tracked -- membership and liveness are different
    questions and conflating them is how a retired wallet keeps alerting.
    """
    ch, addr = _key(chain, address)
    if not addr:
        return False
    marks = ",".join("?" for _ in LIVE_STATES)
    return bool(engine.scalar(
        f"SELECT 1 AS n FROM wallet_universe WHERE chain=? AND address=? "
        f"AND status IN ({marks})", (ch, addr, *LIVE_STATES), default=0))


@safe(list)
def tracked_addresses(chain: str | None = None) -> list[str]:
    """Every address the engine should be streaming, for the webhook sync."""
    marks = ",".join("?" for _ in LIVE_STATES)
    sql = (f"SELECT address FROM wallet_universe WHERE status IN ({marks})")
    args: tuple = LIVE_STATES
    if chain:
        sql += " AND chain=?"
        args = (*LIVE_STATES, (chain or "").strip().lower())
    return [r["address"] for r in engine.query(sql, args) or []]


@safe(list)
def wallets(status: str | None = None, chain: str | None = None,
            limit: int = 200, offset: int = 0) -> list[dict]:
    sql = "SELECT * FROM wallet_universe WHERE 1=1"
    args: list = []
    if status:
        sql += " AND status=?"
        args.append(status)
    if chain:
        sql += " AND chain=?"
        args.append((chain or "").strip().lower())
    sql += " ORDER BY COALESCE(last_observed, updated_at) DESC LIMIT ? OFFSET ?"
    args += [max(1, min(int(limit), 500)), max(0, int(offset))]
    return engine.query(sql, tuple(args)) or []


@safe(dict)
def counts_by_status() -> dict:
    rows = engine.query(
        "SELECT status, COUNT(*) AS n FROM wallet_universe GROUP BY status")
    return {r["status"]: r["n"] for r in rows or []}


@safe(None)
def mark_observed(chain: str, address: str, ts: int | None = None) -> None:
    """A tracked wallet did something. GREATEST, never MAX(a,b).

    SQLite's two-argument MAX does not exist on Postgres; `engine` registers
    GREATEST on SQLite with Postgres's NULL-ignoring meaning so one spelling
    works on both. `data-store.md` records what learning that cost.
    """
    ch, addr = _key(chain, address)
    if not addr:
        return
    t = int(ts or _now())
    engine.execute(
        "UPDATE wallet_universe SET last_observed=GREATEST(COALESCE("
        "last_observed,0), ?), first_observed=LEAST(COALESCE(first_observed,?"
        "), ?), updated_at=? WHERE chain=? AND address=?",
        (t, t, t, _now(), ch, addr), write=True)


@safe(list)
def lifecycle(chain: str, address: str, limit: int = 50) -> list[dict]:
    ch, addr = _key(chain, address)
    return engine.query(
        "SELECT * FROM wallet_lifecycle_events WHERE chain=? AND address=? "
        "ORDER BY ts DESC, id DESC LIMIT ?",
        (ch, addr, max(1, min(int(limit), 200)))) or []


@safe(list)
def due_probation(now: int | None = None, limit: int = 100) -> list[dict]:
    """Wallets whose seven days are up and which need a decision."""
    return engine.query(
        "SELECT * FROM wallet_universe WHERE status=? AND "
        "COALESCE(probation_until, 0) <= ? ORDER BY probation_until LIMIT ?",
        (PROBATION, int(now or _now()), max(1, min(int(limit), 500)))) or []


# ---------------------------------------------------------- wallet metrics --

@safe(False)
def put_metrics(chain: str, address: str, span: str, **fields) -> bool:
    """Store one measured window for a wallet.

    `sample` and `coverage` are written beside every figure, always. A win
    rate over three trades and one over three hundred are both "a win rate",
    and the only thing that tells them apart is the sample -- which is why
    the objective forbids collapsing this into a single score.
    """
    ch, addr = _key(chain, address)
    if not addr:
        return False
    cols = ("trades", "buys", "sells", "unique_tokens", "winning_tokens",
            "hits_2x", "hits_5x", "hits_10x", "hits_20x", "win_rate",
            "usual_win_multiple", "median_win_multiple", "best_multiple",
            "average_entry_mc", "early_entry_rate", "average_hold_sec",
            "realized_pnl_usd", "pnl_state", "sample", "coverage",
            "trader_type")
    # COUNTS DEFAULT TO ZERO, RATES STAY NULL, and the difference is the
    # "unknown is not zero" rule applied correctly rather than uniformly.
    # A count nobody supplied is genuinely zero observed -- no winners were
    # seen -- and those columns are NOT NULL because of it. A RATE nobody
    # supplied is unknown: a win rate of NULL over no sample is honest, and
    # writing 0.0 would claim the wallet never wins.
    counts = {"trades", "buys", "sells", "unique_tokens", "winning_tokens",
              "hits_2x", "hits_5x", "hits_10x", "hits_20x", "sample"}
    vals = [int(fields.get(c) or 0) if c in counts else fields.get(c)
            for c in cols]
    spec = engine.encode(fields.get("specialization") or {})
    names = ",".join(cols)
    marks = ",".join("?" for _ in cols)
    sets = ", ".join(f"{c}=excluded.{c}" for c in cols)
    engine.execute(
        f"INSERT INTO wallet_metrics(chain,address,span,{names},"
        f"specialization,computed_at) VALUES(?,?,?,{marks},?,?) "
        "ON CONFLICT (chain,address,span) DO UPDATE SET "
        f"{sets}, specialization=excluded.specialization, "
        "computed_at=excluded.computed_at",
        (ch, addr, span, *vals, spec, _now()), write=True)
    return True


@safe(dict)
def metrics(chain: str, address: str, span: str = "all") -> dict:
    ch, addr = _key(chain, address)
    return engine.one(
        "SELECT * FROM wallet_metrics WHERE chain=? AND address=? AND span=?",
        (ch, addr, span)) or {}


# ------------------------------------------------------------ token watches --

def _milestone_for(multiple: float | None) -> str | None:
    """The highest milestone this multiple has reached, or None.

    Walked backwards so 12x reports 10x rather than 2x. Returns None for a
    missing multiple rather than "1x": an unknown market cap is not a
    measurement of no movement.
    """
    if multiple is None:
        return None
    best = None
    for mult, label in MILESTONES:
        if multiple >= mult:
            best = label
    return best


@safe(None)
def open_watch(chain: str, token: str, *, reason: str, symbol=None,
               seconds: int = DEFAULT_WATCH_SECONDS, chat_id=None,
               first_wallet=None, mc=None, liquidity=None, holders=None,
               dex=None, pool=None, token_age_sec=None,
               token_type=None) -> int | None:
    """Start watching a token, or extend the watch that already exists.

    ONE row per (chain, token) by constraint. A token bought by a tracked
    wallet and then manually `/watch`ed is ONE watch carrying two reasons --
    not two watches that both evaluate it and both alert. The constraint
    guarantees that, not this function, because there are several callers
    and only one of them can be checked by reading this file.

    The FIRST reason wins and the first market cap is never overwritten:
    `first_mc` is the baseline every multiple is measured against, and a
    later read replacing it would silently reset every milestone.
    """
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`): an 0x token is never a Solana row.
    chain = _repo.filed(chain, token, "universe.open_watch")
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    if not tok or reason not in WATCH_REASONS:
        return None
    # Under the one floor no reading is any token's cap (`cardkit.cap_fits`;
    # $Dacity, owner 2026-10-21): it is never a baseline, unknown instead.
    if not cap_fits(mc):
        mc = None
    now = _now()
    engine.execute(
        "INSERT INTO token_watches(chain,token,symbol,reason,status,"
        "started_at,expires_at,first_tracked_wallet,first_mc,latest_mc,"
        "peak_mc,current_liquidity,holders,dex,pool,token_age_sec,"
        "token_type,chat_id,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,token) DO UPDATE SET "
        "symbol=COALESCE(excluded.symbol, token_watches.symbol), "
        # The baseline is written ONCE -- and only from the first tracked
        # buy or before it. Reviewed: a first buy with no fresh reading left
        # it NULL, and COALESCE then filled it from a LATER buy's cap (a
        # dump bought at $3M scored as a 10x off a $300k DCA). Once a
        # tracked buy is on the watch, a NULL baseline stays unknown.
        "first_mc=CASE WHEN token_watches.first_mc IS NULL AND "
        "token_watches.first_tracked_buy_ts IS NULL THEN excluded.first_mc "
        "ELSE token_watches.first_mc END, "
        "latest_mc=COALESCE(excluded.latest_mc, token_watches.latest_mc), "
        "peak_mc=GREATEST(COALESCE(token_watches.peak_mc,0), "
        "COALESCE(excluded.peak_mc,0)), "
        "current_liquidity=COALESCE(excluded.current_liquidity, "
        "token_watches.current_liquidity), "
        "holders=COALESCE(excluded.holders, token_watches.holders), "
        "dex=COALESCE(token_watches.dex, excluded.dex), "
        "token_type=COALESCE(token_watches.token_type, excluded.token_type), "
        # A watch that had ended comes back on its feet, not in its old state.
        "status=CASE WHEN token_watches.status=? THEN ? "
        "ELSE token_watches.status END, "
        "expires_at=GREATEST(COALESCE(token_watches.expires_at,0), ?), "
        "archived_at=NULL, updated_at=excluded.updated_at",
        (ch, tok, symbol, reason, DISCOVERED, now, now + int(seconds),
         first_wallet, mc, mc, mc, liquidity, holders, dex, pool,
         token_age_sec, token_type, chat_id, now, now,
         ARCHIVED, WATCHING, now + int(seconds)), write=True)
    wid = engine.scalar(
        "SELECT id FROM token_watches WHERE chain=? AND token=?", (ch, tok))
    if wid:
        note_watch(int(wid), "opened", f"{reason}", mc=mc, liquidity=liquidity,
                   holders=holders)
    return int(wid) if wid else None


@safe(None)
def note_watch(watch_id: int, kind: str, detail: str = "", *, mc=None,
               liquidity=None, holders=None, data: dict | None = None) -> None:
    """Append to a watch's history.

    Append-only, because "do not repeatedly extend forever without a reason"
    is only checkable if each reason was written down at the time.
    """
    engine.execute(
        "INSERT INTO token_watch_events(watch_id,ts,kind,detail,mc,liquidity,"
        "holders,data) VALUES(?,?,?,?,?,?,?,?)",
        (int(watch_id), _now(), kind, (detail or "")[:400], mc, liquidity,
         holders, engine.encode(data or {})), write=True)


@safe(None)
def join_watch(watch_id: int, chain: str, token: str, wallet: str, *,
               side: str = "buy", usd=None, mc=None, ts=None,
               tags: list | None = None) -> None:
    """Record a tracked wallet's participation in a watched token.

    Section 10: five wallets in one token must become ONE prominent card with
    a total, never five identical alerts. That aggregate is only possible
    because participation is a row here rather than an alert there.

    The FIRST buy is never overwritten -- it is the entry the wallet is
    judged on -- while totals accumulate and `last_action_ts` moves forward.
    """
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`): an 0x token is never a Solana row.
    chain = _repo.filed(chain, token, "universe.join_watch")
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    w = norm_address(chain, wallet)
    if not (tok and w):
        return
    t = int(ts or _now())
    buy = (side or "buy").lower() == "buy"
    # A cap that could not be the token's at this buy (`cardkit.cap_fits`,
    # the one rule) is never the wallet's entry: a misread `first_buy_mc`
    # became a 3,919x for the evaluator ($Dacity, owner 2026-10-21).
    if not cap_fits(mc, usd if buy else None):
        mc = None
    engine.execute(
        "INSERT INTO token_watch_wallets(watch_id,chain,token,wallet,"
        "first_buy_ts,first_buy_usd,first_buy_mc,last_action_ts,last_action,"
        "total_buy_usd,total_sell_usd,trade_count,tags) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,token,wallet) DO UPDATE SET "
        "first_buy_ts=COALESCE(token_watch_wallets.first_buy_ts, "
        "excluded.first_buy_ts), "
        # The first buy's size and cap travel WITH its timestamp. Reviewed:
        # COALESCE let a later buy fill a first buy's NULL cap (no fresh
        # reading at the time), so first_buy_ts named the $3M buy while
        # first_buy_mc was the $300k DCA's -- an invented 10x for the
        # evaluator. Unknown at the first buy stays unknown.
        "first_buy_usd=CASE WHEN token_watch_wallets.first_buy_ts IS NULL "
        "THEN excluded.first_buy_usd ELSE token_watch_wallets.first_buy_usd "
        "END, "
        "first_buy_mc=CASE WHEN token_watch_wallets.first_buy_ts IS NULL "
        "THEN excluded.first_buy_mc ELSE token_watch_wallets.first_buy_mc "
        "END, "
        "last_action_ts=GREATEST(COALESCE(token_watch_wallets.last_action_ts,"
        "0), excluded.last_action_ts), "
        "last_action=excluded.last_action, "
        "total_buy_usd=COALESCE(token_watch_wallets.total_buy_usd,0)"
        "+COALESCE(excluded.total_buy_usd,0), "
        "total_sell_usd=COALESCE(token_watch_wallets.total_sell_usd,0)"
        "+COALESCE(excluded.total_sell_usd,0), "
        "trade_count=token_watch_wallets.trade_count+1, "
        "tags=COALESCE(excluded.tags, token_watch_wallets.tags)",
        (int(watch_id), ch, tok, w, t if buy else None,
         usd if buy else None, mc if buy else None, t, side,
         usd if buy else 0, 0 if buy else usd, 1,
         engine.encode(tags or [])), write=True)
    _refresh_watch_aggregate(int(watch_id), ch, tok)


@safe(None)
def _refresh_watch_aggregate(watch_id: int, chain: str, token: str) -> None:
    """Recount the wallets and capital on a watch.

    Recomputed from the participation rows rather than incremented on the
    watch, because an increment that runs twice on a redelivered webhook is a
    number nobody can correct. Helius redelivers; `data/engine.affected`
    carries the same warning for the same reason.
    """
    row = engine.one(
        "SELECT COUNT(*) AS n, SUM(COALESCE(total_buy_usd,0)) AS usd, "
        "MIN(first_buy_ts) AS first_ts, MAX(last_action_ts) AS last_ts "
        "FROM token_watch_wallets WHERE chain=? AND token=?", (chain, token))
    if not row:
        return
    first = engine.one(
        "SELECT wallet FROM token_watch_wallets WHERE chain=? AND token=? "
        "AND first_buy_ts IS NOT NULL ORDER BY first_buy_ts LIMIT 1",
        (chain, token))
    engine.execute(
        "UPDATE token_watches SET tracked_wallets=?, tracked_capital_usd=?, "
        "first_tracked_buy_ts=COALESCE(first_tracked_buy_ts, ?), "
        "first_tracked_wallet=COALESCE(first_tracked_wallet, ?), "
        "last_activity_ts=GREATEST(COALESCE(last_activity_ts,0), "
        "COALESCE(?,0)), updated_at=? WHERE id=?",
        (row.get("n") or 0, row.get("usd"), row.get("first_ts"),
         (first or {}).get("wallet"), row.get("last_ts"), _now(),
         int(watch_id)), write=True)


#: The watch's OPENING tracked buy, joined (alias `w` = token_watches): ONE
#: spelling for every reader that holds `first_mc` to it -- `update_market`
#: and `misread_repair._watches`. (chain, token, wallet) is the table's key,
#: so it joins at most one row.
OPENING_JOIN = ("LEFT JOIN token_watch_wallets ow ON ow.chain=w.chain "
                "AND ow.token=w.token AND ow.wallet=w.first_tracked_wallet")
OPENING_COLS = ("ow.first_buy_usd AS opening_buy_usd, "
                "ow.first_buy_mc AS opening_buy_mc")


def baseline_from_opening_buy(w: dict) -> bool:
    """Was this watch's `first_mc` read AT its opening tracked buy?

    Yes for a watch a tracked buy OPENED (`open_watch` and `join_watch`
    take that buy's one reading, and `first_tracked_wallet` is the opener),
    and for any watch whose `first_mc` IS the opener's `first_buy_mc` --
    the same reading (a /watch with no cap, filled by the first tracked
    buy). NOT for a /watch or a scan that read its own cap: that cap is
    from the moment the watch began, and the first tracked buy may come
    hours later at another cap. The review: a /watch at $40k, a whale's
    $25k buy at $800k, and the $40k baseline was refused against the $25k
    buy -- a real 200x withdrawn. `w` carries `reason`, `first_mc` and
    `opening_buy_mc` (`OPENING_COLS`)."""
    if w.get("reason") == TRACKED_WALLET_BUY:
        return True
    base, own = w.get("first_mc"), w.get("opening_buy_mc")
    if base is None or own is None:
        return False
    try:
        return float(base) == float(own)
    except (TypeError, ValueError):
        return False


def baseline_fits(w: dict) -> bool:
    """`first_mc` held to the one rule (`cardkit.cap_fits`): against the
    opening buy's size when it was read at that buy, otherwise the floor
    alone. Unknown `first_mc` fits (nothing to contradict)."""
    buy = w.get("opening_buy_usd") if baseline_from_opening_buy(w) else None
    return cap_fits(w.get("first_mc"), buy)


@safe(None)
def update_market(watch_id: int, *, mc=None, liquidity=None, holders=None,
                  volume_24h=None) -> dict:
    """Store a market reading and return what it changed, milestone included.

    Unknown is not zero, throughout: a market cap that could not be read
    leaves the stored one alone rather than writing NULL over it, and the
    multiple is None rather than 1.0 when there is no baseline to measure
    against. A milestone announced from a fabricated baseline is the one
    mistake this whole table exists to avoid.
    """
    # With the opening buy's size and cap, from the same read (one keyed
    # join): the baseline is held to it below -- when it was read there.
    w = engine.one(
        f"SELECT w.*, {OPENING_COLS} FROM token_watches w {OPENING_JOIN} "
        "WHERE w.id=?", (int(watch_id),))
    if not w:
        return {}
    engine.execute(
        "UPDATE token_watches SET latest_mc=COALESCE(?, latest_mc), "
        "peak_mc=GREATEST(COALESCE(peak_mc,0), COALESCE(?,0)), "
        "current_liquidity=COALESCE(?, current_liquidity), "
        "holders=COALESCE(?, holders), volume_24h=COALESCE(?, volume_24h), "
        "updated_at=? WHERE id=?",
        (mc, mc, liquidity, holders, volume_24h, _now(), int(watch_id)),
        write=True)
    base, now_mc = w.get("first_mc"), (mc if mc is not None
                                       else w.get("latest_mc"))
    # A baseline that could not be the token's cap at its opening buy
    # (`cardkit.cap_fits`, the one rule) measures nothing: $Dacity's first
    # MC was a pump.fun child's $3.5k, and the watch was stamped a 3,919x
    # WINNER and excavated (owner, 2026-10-21). Unknown, never a milestone.
    # Held to that buy ONLY when it was read at that buy (`baseline_fits`):
    # a /watch at a $40k cap and a whale's $25k buy hours later at $800k are
    # two events, and comparing them refused a real 200x (the review).
    if base and not baseline_fits(w):
        base = None
    multiple = (now_mc / base) if (base and now_mc and base > 0) else None
    reached = _milestone_for(multiple)
    out = {"multiple": multiple, "milestone": reached,
           "was": w.get("milestone")}
    # HIGHER ONLY. This fired on any DIFFERENT rung, so a token that hit
    # 10x and fell back to 5x rewrote `milestone` to 5x, put the status
    # back to MILESTONE and emitted "5x" again -- a decline announced as a
    # milestone. The stored rung is the highest ever reached; a fall leaves
    # it (and the status) where it was.
    rank = {label: mult for mult, label in MILESTONES}
    if reached and rank.get(reached, 0) > rank.get(w.get("milestone"), 0):
        engine.execute(
            "UPDATE token_watches SET milestone=?, milestone_at=?, status=?, "
            "updated_at=? WHERE id=?",
            (reached, _now(), WINNER if reached in ("10x", "20x")
             else MILESTONE, _now(), int(watch_id)), write=True)
        note_watch(int(watch_id), "milestone", reached, mc=now_mc,
                   liquidity=liquidity, holders=holders)
        out["new_milestone"] = reached
    return out


@safe(False)
def extend_watch(watch_id: int, seconds: int, why: str) -> bool:
    """Push a watch's expiry out, and say what justified it."""
    engine.execute(
        "UPDATE token_watches SET expires_at=GREATEST(COALESCE(expires_at,0),"
        " ?), extended_count=extended_count+1, status=CASE WHEN status=? "
        "THEN ? ELSE status END, updated_at=? WHERE id=?",
        (_now() + int(seconds), DISCOVERED, ACTIVE, _now(), int(watch_id)),
        write=True)
    note_watch(int(watch_id), "extended", why)
    return True


@safe(False)
def archive_watch(watch_id: int, outcome: str, why: str = "") -> bool:
    """End a watch. ARCHIVED IS NOT DELETED -- the row and its history stay."""
    engine.execute(
        "UPDATE token_watches SET status=?, archived_at=?, outcome=?, "
        "updated_at=? WHERE id=?",
        (ARCHIVED, _now(), outcome, _now(), int(watch_id)), write=True)
    note_watch(int(watch_id), "archived", why or outcome)
    return True


@safe(None)
def get_watch(chain: str, token: str) -> dict | None:
    return engine.one(
        "SELECT * FROM token_watches WHERE chain=? AND token=?",
        ((chain or "").strip().lower(), norm_address(chain, token)))


@safe(list)
def watches(status: str | None = None, reason: str | None = None,
            limit: int = 100, offset: int = 0) -> list[dict]:
    where, args = _watch_filter(status, reason)
    return _watch_page(where, args, limit, offset)


@safe(None)
def watches_or_none(status: str | None = None, reason: str | None = None,
                    limit: int = 100, offset: int = 0) -> list[dict] | None:
    """`watches`, but None -- never [] -- when the read failed.

    `watches` is `@safe(list)`, so a locked or broken store came back as an
    empty list and the Watchboard said "0 engine watches" over a read that
    never happened (the watchlist review, 2026-10-21). A caller that COUNTS
    must be able to tell "none" from "could not read": this one can. A
    store that is down (`engine.connect()` None) is a failed read too --
    `engine.query` answers [] for it."""
    if engine.connect() is None:
        return None
    where, args = _watch_filter(status, reason)
    return _watch_page(where, args, limit, offset)


def _watch_page(where: str, args: list, limit, offset) -> list[dict]:
    """The one query both readers above run, over `_watch_filter`'s clause.
    Raises on a failed read; each caller's `@safe` decides what a failure
    reads as."""
    sql = ("SELECT * FROM token_watches " + where
           + " ORDER BY COALESCE(last_activity_ts, started_at) DESC "
             "LIMIT ? OFFSET ?")
    args += [max(1, min(int(limit), 500)), max(0, int(offset))]
    return engine.query(sql, tuple(args)) or []


def _watch_filter(status: str | None, reason: str | None) -> tuple:
    """The WHERE `watches` pages through, shared with the totals below.

    One clause both read, because a KPI counted over a different filter
    from the list under it is two answers to one question -- the drift
    CLAUDE.md records twice.
    """
    sql, args = "WHERE 1=1", []
    if status == "open":
        sql += " AND status IN (" + ",".join(
            "?" for _ in OPEN_WATCH_STATES) + ")"
        args += list(OPEN_WATCH_STATES)
    elif status:
        sql += " AND status=?"
        args.append(status)
    if reason:
        sql += " AND reason=?"
        args.append(reason)
    return sql, args


@safe(list)
def watch_wallets(chain: str, token: str) -> list[dict]:
    return engine.query(
        "SELECT * FROM token_watch_wallets WHERE chain=? AND token=? "
        "ORDER BY COALESCE(first_buy_ts, last_action_ts)",
        ((chain or "").strip().lower(), norm_address(chain, token))) or []


@safe(list)
def watch_history(watch_id: int, limit: int = 100) -> list[dict]:
    return engine.query(
        "SELECT * FROM token_watch_events WHERE watch_id=? "
        "ORDER BY ts DESC, id DESC LIMIT ?",
        (int(watch_id), max(1, min(int(limit), 300)))) or []


@safe(list)
def due_watches(now: int | None = None, limit: int = 200) -> list[dict]:
    """Open watches past their expiry, for the evaluator to decide about."""
    marks = ",".join("?" for _ in OPEN_WATCH_STATES)
    return engine.query(
        f"SELECT * FROM token_watches WHERE status IN ({marks}) AND "
        "COALESCE(expires_at,0) <= ? ORDER BY expires_at LIMIT ?",
        (*OPEN_WATCH_STATES, int(now or _now()),
         max(1, min(int(limit), 500)))) or []


# ------------------------------------------------------------- archaeology --

@safe(0)
def record_buyers(chain: str, token: str, buyers: list[dict]) -> int:
    """Store the first N buyers of a winner.

    `source` travels with every row so a thin read is never mistaken for a
    thorough one later: "the first twenty buyers" from the trade table and
    the same phrase from a provider sweep are different claims.
    """
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`): an 0x token is never a Solana row.
    chain = _repo.filed(chain, token, "universe.record_buyers")
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    n = 0
    for i, b in enumerate(buyers or [], start=1):
        w = norm_address(chain, b.get("wallet") or "")
        if not w:
            continue
        engine.execute(
            "INSERT INTO winner_buyers(chain,token,buy_rank,wallet,buy_ts,mc,"
            "liquidity,amount_usd,source,found_at) VALUES(?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT (chain,token,wallet) DO UPDATE SET "
            "buy_rank=LEAST(winner_buyers.buy_rank, excluded.buy_rank)",
            (ch, tok, int(b.get("rank") or i), w, b.get("ts"), b.get("mc"),
             b.get("liquidity"), b.get("usd"), b.get("source") or "trades",
             _now()), write=True)
        n += 1
    return n


@safe(list)
def buyers(chain: str, token: str, limit: int = 50) -> list[dict]:
    return engine.query(
        "SELECT * FROM winner_buyers WHERE chain=? AND token=? "
        "ORDER BY buy_rank LIMIT ?",
        ((chain or "").strip().lower(), norm_address(chain, token),
         max(1, min(int(limit), 200)))) or []


# -------------------------------------------------------------- candidates --

@safe(None)
def put_candidate(chain: str, address: str, **fields) -> None:
    """Propose a wallet. A proposal, deliberately -- not a tracked wallet.

    Section 22 is explicit: do not instantly track every buyer. A candidate
    carries its evidence and waits for a decision that is itself recorded.
    """
    ch, addr = _key(chain, address)
    if not addr:
        return
    now = _now()
    # ONLY WHAT THE CALLER PASSED IS UPDATED. Every column used to be
    # overwritten from `excluded`, so a second producer that knows less --
    # Discovery's "seen in N distinct scanned tokens" knows no winners and
    # no sample -- would have blanked the winner appearances and zeroed the
    # sample an excavation had measured, which is a failed read written over
    # a good one. `trader_type` keeps its COALESCE as before, and
    # `found_via_token` is the FIRST token that found the wallet, never moved.
    sets = []
    for col in ("winner_appearances", "early_entries", "win_rate",
                "usual_multiple", "token_types", "sample", "coverage",
                "found_reason"):
        if col in fields:
            sets.append(f"{col}=excluded.{col}")
    sets.append("trader_type=COALESCE(excluded.trader_type, "
                "wallet_candidates.trader_type)")
    sets.append("found_via_token=COALESCE(wallet_candidates.found_via_token, "
                "excluded.found_via_token)")
    sets.append("updated_at=excluded.updated_at")
    engine.execute(
        "INSERT INTO wallet_candidates(chain,address,state,found_via_token,"
        "found_reason,winner_appearances,early_entries,win_rate,"
        "usual_multiple,trader_type,token_types,sample,coverage,created_at,"
        "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,address) DO UPDATE SET " + ", ".join(sets),
        (ch, addr, fields.get("state") or "PENDING",
         fields.get("found_via_token"), fields.get("found_reason"),
         engine.encode(fields.get("winner_appearances") or []),
         fields.get("early_entries"), fields.get("win_rate"),
         fields.get("usual_multiple"), fields.get("trader_type"),
         engine.encode(fields.get("token_types") or []),
         fields.get("sample") or 0, fields.get("coverage"), now, now),
        write=True)


@safe(list)
def candidates(state: str = "PENDING", limit: int = 100) -> list[dict]:
    return engine.query(
        "SELECT * FROM wallet_candidates WHERE state=? "
        "ORDER BY COALESCE(sample,0) DESC, created_at DESC LIMIT ?",
        (state, max(1, min(int(limit), 500)))) or []


@safe(False)
def decide_candidate(chain: str, address: str, state: str, why: str) -> bool:
    ch, addr = _key(chain, address)
    engine.execute(
        "UPDATE wallet_candidates SET state=?, decided_at=?, decided_why=?, "
        "updated_at=? WHERE chain=? AND address=?",
        (state, _now(), (why or "")[:400], _now(), ch, addr), write=True)
    return True

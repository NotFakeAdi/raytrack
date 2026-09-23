"""The watcher runners: stored facts in, canonical events out.

Seven of them, in one module rather than seven, because they are seven
instances of the SAME four steps -- read a page of a table this bot already
writes, decide cheaply whether each row is a fact worth an event, emit through
`events`, return where the cursor reached -- and seven files spelling those
four steps slightly differently is precisely the drift that cost this package
four integration bugs in phase 1.

What none of them do:

* **No polling and no provider.** Every source here is a table the existing
  pipeline fills: `deployments`, `trades`, `funding_edges`, snapshots,
  relationships, clusters, `alert_performance`. The autonomous engine adds no
  new call to anybody's API, which is what keeps it from competing with the
  wallet backfill for a rate limit (section 38).
* **No second classifier.** Whale, rich, dormant and freshie come from
  `services/wallet_discovery` through `facts.category`, so an autonomous
  event and the Discovery page say the same word about the same wallet.
* **No alert rule and no dedupe of their own** (section 15). A runner emits a
  canonical event and stops. Triage, the investigation queue, the decision
  and the alert gate are shared, and a runner that shortcut any of them would
  be a second pipeline wearing a watcher's name.

Each returns the same dict: read, emitted, skipped, cursor, error, note. It
NEVER writes its own watcher row -- the engine books every watcher through
`watchers.touch`, so there is one owner of a cursor rather than two that can
disagree about where a feed reached.
"""
from __future__ import annotations

import time

from audit.redact import redact
from data import engine
from data.repo import measured_sql, norm_address, safe

from . import contract as c
from . import events, facts
# Imported rather than copied. `decisions` owns what "possible", "likely" and
# "strong" mean for a cluster and how wide a fan-out stops meaning anything;
# a second copy of either number here is the drift this package keeps writing
# tests against.
from .decisions import (CLUSTER_LEVELS, FUNDER_LOOSE, MIN_HISTORY_SAMPLE,
                        SERVICE_FAN_OUT)
# The owner's lower notable band ($20K). Anything under it is not a candidate
# by the product's own definition, so the wallet behind it is never looked up.
from services.wallet_discovery import RICH_USD

# How far back a watcher that has never run starts. A cold start must be a
# WINDOW and never "the beginning": on a live store the trades table holds
# months, and a first pass with no floor would read all of it as new.
COLD_START_S = 6 * 3600

# The most rows any one runner reads in one pass, whatever it is asked for.
# The engine's own limit is the first bound; this is the second, so a budget
# passed in by hand cannot turn one pass into a full table scan.
MAX_PAGE = 500

# A liquidity move has to be both PROPORTIONALLY large and ACTUALLY large: a
# pool going from $40 to $120 tripled and is still nothing, and one that moved
# $4,000 on a $2M pool is noise. Both gates, or neither means anything.
LIQ_MOVE_FRACTION = 0.35
LIQ_MOVE_USD = 2_500.0

# An outcome has to have MOVED to be worth re-reading a token for.
OUTCOME_MOVE_PCT = 50.0

# A trade this many times the wallet's own median is a departure from its own
# rhythm. Compared against the wallet, never against a global cutoff -- a
# $5,000 buy is routine for one wallet and unprecedented for another, and a
# single global number cannot say which.
BEHAVIOUR_MULTIPLE = 5.0

# HIGHER IS MORE URGENT. `events.pending` and `investigations.due` both
# order `priority DESC`, and `watchers.due` -- the queue right next to them --
# orders ASC, because a watcher's priority follows `wallet_backfills` where 1
# is urgent. Written with the watcher's direction, every runner here would
# have sorted its most interesting event to the BACK of the triage queue, and
# the more interesting it was the further back it would go. The scale is
# `pool_watcher`'s: 0 is the floor and about 4 is as urgent as an event gets.
BASE_PRIORITY = 2.0

# Observation buckets. A stateful reading with no transaction of its own is
# keyed by subject plus a bucket, so a source that rewrites the same fact
# every minute produces one event per bucket rather than one per write.
LIQ_BUCKET_S = 900
CLUSTER_BUCKET_S = 3600
BEHAVIOUR_BUCKET_S = 3600


def _now() -> int:
    return int(time.time())


def _out(**kw) -> dict:
    base = {"read": 0, "emitted": 0, "skipped": 0, "unknown": 0,
            "cursor": None, "error": None, "note": None}
    base.update(kw)
    return base


def _fail(out: dict, e: Exception) -> dict:
    out["error"] = f"{type(e).__name__}: {redact(e)[:120]}"
    return out


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _write(out: dict, batch: list) -> bool:
    """Persist a page's events in one round trip, and say whether it landed.

    `record_many` collapses duplicates inside the batch before the write, so a
    page carrying the same fact twice is one row -- and a re-read of a boundary
    row after a restart is free rather than a second event.

    THE RETURN VALUE IS THE POINT. `record_many` is wrapped in `@safe`, so a
    store that refused the write comes back as zeros rather than as an
    exception -- indistinguishable, to a caller that only reads `new`, from a
    page where every event was already known. A runner that took that for
    success would advance its cursor past rows whose events were never
    written, and those rows are then gone: nothing re-reads them, and no
    counter anywhere goes up. Every event is accounted for as new, repeated or
    rejected, so the totals adding up is the proof the statement ran.
    """
    if not batch:
        return True
    got = events.record_many(batch) or {}
    new = int(got.get("new") or 0)
    repeat = int(got.get("repeat") or 0)
    rejected = int(got.get("rejected") or 0)
    out["emitted"] += new
    out["repeat"] = out.get("repeat", 0) + repeat
    out["rejected"] = out.get("rejected", 0) + rejected
    if new + repeat + rejected != len(batch):
        out["error"] = (f"the event writer accounted for "
                        f"{new + repeat + rejected} of {len(batch)} events")
        return False
    return True


def _page_bounds(watcher: dict, now: int, window: int = COLD_START_S):
    return facts.cold_start(watcher, window, now)


# ===========================================================================
# DEPLOYMENT -- somebody shipped a contract, and who they are is the question
# ===========================================================================

_DEPLOY_COLS = ("id, chain, token, pool, symbol, deployer, deploy_tx, "
                "deployed_at, detected_at, source, kind, quality, factory, "
                "fdv_usd, liq_usd")


@safe(_out(error="the deployment watcher could not run"))
def deployments(watcher: dict, limit: int = 200) -> dict:
    """New deployments, as a fact about the DEPLOYER.

    The pool watcher already reads this table and emits POOL_CREATED and
    TOKEN_CREATED from it; this is deliberately not a duplicate of either.
    Those two events are about the token appearing. This one is about the
    wallet that made it -- whether they have shipped before, what they are
    worth, whether they had been quiet -- which is the question section 5 of
    the brief asks and the one a deployment card actually answers.

    Both land on the same subject, so they JOIN one investigation rather than
    opening rival ones: `investigation_key` excludes the trigger exactly so
    that two reasons to look at one token are two pieces of evidence.
    """
    out = _out()
    now = _now()
    after_ts, after_id = _page_bounds(watcher, now)
    try:
        rows = facts.page(
            f"SELECT {_DEPLOY_COLS} FROM deployments "
            "WHERE (detected_at>? OR (detected_at=? AND id>?)) "
            "ORDER BY detected_at ASC, id ASC",
            (after_ts, after_ts, after_id), min(limit, MAX_PAGE))
    except Exception as e:                                       # noqa: BLE001
        return _fail(out, e)

    out["read"] = len(rows)

    # Both stored facts about every deployer on this page, in two statements
    # rather than three per row. The per-row calls below then hit the cache.
    by_chain: dict = {}
    for r in rows:
        if c.is_chain(r.get("chain")) and r.get("deployer"):
            by_chain.setdefault(r["chain"], set()).add(r["deployer"])
    for ch, who in by_chain.items():
        facts.deployer_histories(ch, list(who))
        facts.wallets(ch, list(who))

    batch, last = [], None
    for row in rows:
        chain = row.get("chain")
        last = row
        if not c.is_chain(chain):
            out["skipped"] += 1
            continue
        deployer = row.get("deployer")
        if not deployer:
            # Not a failure and not a gap in this watcher: a row whose
            # deployer has not been resolved is still covered as a token by
            # the pool watcher. Counted so an unresolved backlog is visible.
            out["unknown"] += 1
            continue

        hist = facts.deployer_history(chain, deployer)
        wfacts = (facts.wallets(chain, [deployer]) or {}).get(
            norm_address(chain, deployer)) or {}
        ts = int(row.get("deployed_at") or row.get("detected_at") or now)
        cat = facts.category(wfacts, at_ts=ts, now=now)

        prior = int(hist.get("prior") or 0)
        # The sharper reason, when the evidence on the row supports one. The
        # engine's triage reads this hint; it never invents a reason of its
        # own from evidence, because "why did we look at this" is half of the
        # label a later phase will train on and it must be written once, here.
        hint = c.R_INTERESTING_DEPLOYER if (prior or cat.get("category")) \
            else c.R_NEW_DEPLOYMENT
        batch.append({
            "chain": chain, "event_type": c.DEPLOYMENT,
            "ts": ts, "observed_at": int(row.get("detected_at") or ts),
            "token": row.get("token"), "pool": row.get("pool") or None,
            "deployer": deployer, "tx_hash": row.get("deploy_tx") or None,
            "liquidity_usd": _num(row.get("liq_usd")),
            "source": row.get("source") or "deployments",
            "priority": _deploy_priority(prior, cat, row),
            "data_state": cat.get("data_state") or c.S_OBSERVED,
            "evidence": {
                "watcher": watcher.get("watcher_id"),
                "reason_hint": hint,
                "deployment_id": row.get("id"),
                "symbol": row.get("symbol") or None,
                "kind": row.get("kind") or None,
                "quality": row.get("quality") or None,
                "factory": row.get("factory") or None,
                # Named `fdv_usd` and not written to market_cap_usd: a fully
                # diluted valuation is not a market cap, and a card reading
                # the wrong column would print one as the other.
                "fdv_usd": _num(row.get("fdv_usd")),
                "deployer_prior": prior,
                "deployer_first_seen": hist.get("first_seen"),
                "deployer_basis": hist.get("why"),
                "deployer_category": cat.get("category"),
                "deployer_groups": cat.get("groups"),
                "deployer_worth_usd": cat.get("size_usd"),
                "deployer_worth_kind": cat.get("worth_kind"),
                "deployer_quiet_days": cat.get("quiet_days"),
                "unknowns": cat.get("unknowns"),
            },
        })

    # The cursor moves ONLY when every event this page owed was written.
    # Otherwise the rows behind it are re-read next pass, which the event key
    # makes free -- the alternative is losing them silently.
    if _write(out, batch) and last is not None:
        out["cursor"] = facts.at(last.get("detected_at") or after_ts,
                                 last.get("id") or after_id)
    return out


def _deploy_priority(prior: int, cat: dict, row: dict) -> float:
    """An ORDERING, not a verdict. Higher goes first."""
    p = BASE_PRIORITY
    if cat.get("category"):
        p += 1.5
    if prior:
        p += 1.0
    if (row.get("quality") or "").lower() in ("good", "high"):
        p += 0.5
    return round(p, 2)


# ===========================================================================
# WALLET -- a notable wallet bought something, and nobody asked us to look
# ===========================================================================

_TRADE_COLS = ("id, chain, wallet, token, side, qty, usd, price_usd, ts, "
               "tx_hash, venue, source")

# Which fact each category is reported AS. The three names are the bot's own
# alert kinds (dormant, fresh, whale) and deliberately not a fourth: a wallet
# that is merely rich is notable enough for the Discovery page and has never
# been an alert kind here, so it earns no event -- it is counted instead, so
# the silence is visible rather than assumed.
_CATEGORY_EVENT = (
    ("dormant", c.DORMANT_REENTRY),
    ("whale", c.WHALE_BUY),
    ("freshie", c.FRESHIE_BUY),
)


@safe(_out(error="the wallet watcher could not run"))
def wallet(watcher: dict, limit: int = 300) -> dict:
    """Buys by wallets this bot already has a reason to find notable.

    Nobody adds the wallet and nobody runs /walletcheck: the trade is already
    in the store, and the question is whether the wallet behind it is one of
    the kinds the product alerts on. The gate is deliberately in two stages
    (section 6): every wallet on the page is identified from ONE batched read
    of `wallets`, and only the ones that reading makes candidates cost a
    second query.

    A wallet nothing is stored about produces NO event. That is the honest
    outcome -- an unread history is not a short one and an unknown balance is
    not a small one -- and `unknown` counts them so the gap can be read off
    the watcher rather than guessed at.
    """
    out = _out()
    now = _now()
    after_ts, after_id = _page_bounds(watcher, now)
    try:
        rows = facts.page(
            f"SELECT {_TRADE_COLS} FROM trades "
            "WHERE (ts>? OR (ts=? AND id>?)) AND side='buy' "
            "ORDER BY ts ASC, id ASC",
            (after_ts, after_ts, after_id), min(limit, MAX_PAGE))
    except Exception as e:                                       # noqa: BLE001
        return _fail(out, e)
    out["read"] = len(rows)
    if not rows:
        return out

    # One read of `wallets` for the whole page, per chain.
    by_chain: dict = {}
    for r in rows:
        if c.is_chain(r.get("chain")) and r.get("wallet"):
            by_chain.setdefault(r["chain"], set()).add(r["wallet"])
    known = {ch: facts.wallets(ch, list(ws)) for ch, ws in by_chain.items()}

    batch, last = [], None
    for row in rows:
        last = row
        chain = row.get("chain")
        if not c.is_chain(chain) or not row.get("wallet"):
            out["skipped"] += 1
            continue
        addr = norm_address(chain, row["wallet"])
        wfacts = (known.get(chain) or {}).get(addr) or {}
        usd = _num(row.get("usd"))
        ts = int(row.get("ts") or now)

        if not _candidate(wfacts, usd, ts, now):
            # Two different sentences, counted separately. "We know what this
            # wallet is worth and how it behaves, and it is not notable" is a
            # finding; "nothing stored about it says anything either way" is
            # not. A row that EXISTS but holds nothing but NULLs is the second
            # one, and testing the dict for truthiness got that backwards --
            # an all-NULL row is a truthy dict, so an entirely unknown wallet
            # was being counted as one we had looked at and dismissed.
            out["skipped" if _says_anything(wfacts) else "unknown"] += 1
            continue

        # Only now, and only for candidates: the wallet's own last activity
        # before this trade, which is the dormancy evidence.
        prev = (facts.previous_activity(chain, [(addr, ts)]) or {}).get(addr)
        cat = facts.category(wfacts, position_usd=usd, at_ts=ts,
                             previous_ts=prev, now=now)
        category = cat.get("category")
        if not category:
            out["unknown"] += 1
            continue

        etype = None
        for word, kind in _CATEGORY_EVENT:
            if word in (category or ""):
                etype = kind
                break
        if etype is None:
            # `rich` on its own. Real, notable on the Discovery page, and not
            # one of the three kinds this bot alerts on.
            out["skipped"] += 1
            continue

        batch.append({
            "chain": chain, "event_type": etype, "ts": ts, "observed_at": now,
            "wallet": addr, "token": row.get("token"),
            "tx_hash": row.get("tx_hash") or None,
            "action": "buy", "amount": _num(row.get("qty")),
            "usd_value": usd, "price_usd": _num(row.get("price_usd")),
            "venue": row.get("venue") or None,
            "source": row.get("source") or "trades",
            "priority": _wallet_priority(category, usd),
            "data_state": cat.get("data_state") or c.S_OBSERVED,
            "evidence": {
                "watcher": watcher.get("watcher_id"),
                "trade_id": row.get("id"),
                "category": category,
                "groups": cat.get("groups"),
                # What the size was measured ON, carried so a card can say
                # "at least $X in the wallet" rather than an unqualified
                # number that might be a floor.
                "size_basis": cat.get("size_basis"),
                "size_usd": cat.get("size_usd"),
                "worth_kind": cat.get("worth_kind"),
                "quiet_days": cat.get("quiet_days"),
                "fresh": cat.get("fresh"),
                "last_activity_ts": prev,
                "unknowns": cat.get("unknowns"),
                "basis": "stored wallet record and this bot's own trade "
                         "history; no provider was asked",
            },
        })

    if _write(out, batch) and last is not None:
        out["cursor"] = facts.at(last.get("ts") or after_ts,
                                 last.get("id") or after_id)
    return out


def _says_anything(wfacts: dict) -> bool:
    """Whether the stored row establishes ANY of the three facts a category is
    built from. A row of NULLs is a row that was created and never filled."""
    return any((wfacts or {}).get(k) is not None
               for k in ("worth_usd", "first_tx_ts", "last_tx_ts"))


def _candidate(wfacts: dict, usd, ts: int, now: int) -> bool:
    """Cheap, and from the batched row alone -- no query may happen here."""
    if usd is not None and usd >= RICH_USD:
        return True
    worth = _num((wfacts or {}).get("worth_usd"))
    if worth is not None and worth >= RICH_USD:
        return True
    last = (wfacts or {}).get("last_tx_ts")
    if last and ts > int(last) and (ts - int(last)) >= 7 * 86400:
        return True
    first = (wfacts or {}).get("first_tx_ts")
    if first and (wfacts or {}).get("tx_count_exact"):
        return (now - int(first)) <= 45 * 86400
    return False


def _wallet_priority(category: str, usd) -> float:
    """Higher goes first. A notable buy has minutes, so it starts above a
    pool: the triage window is the same six hours for both, and the wallet is
    the one whose card is stale first."""
    p = BASE_PRIORITY + 1.0
    if "whale" in category:
        p += 1.5
    if "dormant" in category:
        p += 1.0
    if usd is not None and usd >= 100_000:
        p += 0.5
    return round(p, 2)


# ===========================================================================
# FUNDING -- who paid for this wallet, and how many others did they pay for
# ===========================================================================

@safe(_out(error="the funding watcher could not run"))
def funding(watcher: dict, limit: int = 300) -> dict:
    """New funding edges, minus the ones that mean nothing.

    An exchange is not a relationship. Half of a centralised exchange's users
    share a funder, so an edge the pipeline already flagged `is_exchange`, or
    whose source is a NAMED service, is consumed and counted rather than
    emitted -- and an unknown address with a wide fan-out is reported as a
    wide fan-out, never as an exchange, because we do not know that it is one.
    """
    out = _out()
    now = _now()
    # Id-ordered, not time-ordered. `funding_edges.ts` is nullable, and a
    # cursor on the timestamp would leave every NULL-stamped edge sitting at
    # zero -- permanently behind the mark and therefore never read.
    _, after_id = facts.cold_start_id(watcher, "funding_edges", now)
    try:
        rows = facts.page(
            "SELECT id, chain, src, dst, asset, amount, usd, tx_hash, ts, "
            "confidence, is_exchange FROM funding_edges "
            "WHERE id>? ORDER BY id ASC", (after_id,), min(limit, MAX_PAGE))
    except Exception as e:                                       # noqa: BLE001
        return _fail(out, e)
    out["read"] = len(rows)

    batch, last = [], None
    for row in rows:
        last = row
        chain = row.get("chain")
        if not c.is_chain(chain) or not row.get("dst"):
            out["skipped"] += 1
            continue
        # The SOURCE, asked directly -- not the stored flag.
        #
        # Two writers disagree about what `is_exchange` means.
        # `repo.record_funding` sets it when EITHER end is a known service;
        # `intel/funding.record_edge` sets it from the source alone. Every
        # reader in the repo means "the funder is a service", so on a
        # webhook-written row the flag can mean only that the RECIPIENT was
        # an exchange -- a wallet cashing out to Binance -- and trusting it
        # silently deleted a whole real funding edge from every relationship
        # and cluster computation downstream.
        src = row.get("src")
        if src and facts.is_known_service(chain, src):
            out["skipped"] += 1
            continue

        spread = facts.fan_out(chain, src) if src else 0
        if spread >= SERVICE_FAN_OUT:
            # Past this, one shared funder says nothing about two wallets --
            # it is infrastructure by behaviour even when nothing names it.
            # Said as what it is: a fan-out, not an exchange.
            out["skipped"] += 1
            continue
        usd = _num(row.get("usd"))
        if spread > FUNDER_LOOSE and (usd is None or usd < 5_000):
            out["skipped"] += 1
            continue

        ts = int(row.get("ts") or now)
        batch.append({
            "chain": chain, "event_type": c.FUNDING, "ts": ts,
            "observed_at": now,
            "wallet": row.get("dst"), "counterparty": src or None,
            "tx_hash": row.get("tx_hash") or None,
            "amount": _num(row.get("amount")), "usd_value": usd,
            "source": "funding_edges",
            "priority": 3.0 if spread and spread <= FUNDER_LOOSE else 1.0,
            "confidence": row.get("confidence") or None,
            "data_state": c.S_OBSERVED,
            "evidence": {
                "watcher": watcher.get("watcher_id"),
                "edge_id": row.get("id"),
                "asset": row.get("asset") or None,
                "funder_fan_out": spread,
                "funder_is_named_service": False,
                "basis": "the funding edges this bot recorded; a fan-out is a "
                         "count of what we have seen, which is a floor",
            },
        })

    if _write(out, batch) and last is not None:
        out["cursor"] = facts.at(0, last.get("id") or after_id)
    return out


# ===========================================================================
# TOKEN -- a token we already watch moved, measured against its own last read
# ===========================================================================

@safe(_out(error="the token watcher could not run"))
def token(watcher: dict, limit: int = 200) -> dict:
    """Liquidity moves, read off snapshots the bot already takes.

    No metric is polled and no provider is asked (section 11): this compares
    each new `token_performance_snapshots` row with the one before it for the
    same token. A move counts only when BOTH readings exist -- a snapshot with
    no liquidity is not a pool with no liquidity -- and only when it is both
    proportionally and absolutely large.
    """
    out = _out()
    now = _now()
    after_ts, after_id = _page_bounds(watcher, now, 12 * 3600)
    try:
        rows = facts.page(
            "SELECT id, chain, token, ts, price_usd, mcap_usd, liquidity_usd, "
            "volume24h, source FROM token_performance_snapshots "
            "WHERE (ts>? OR (ts=? AND id>?)) ORDER BY ts ASC, id ASC",
            (after_ts, after_ts, after_id), min(limit, MAX_PAGE))
    except Exception as e:                                       # noqa: BLE001
        return _fail(out, e)
    out["read"] = len(rows)

    batch, last = [], None
    for row in rows:
        last = row
        chain, tok = row.get("chain"), row.get("token")
        if not c.is_chain(chain) or not tok:
            out["skipped"] += 1
            continue
        liq = _num(row.get("liquidity_usd"))
        if liq is None:
            out["unknown"] += 1
            continue
        prev = _previous_snapshot(chain, tok, int(row.get("ts") or now))
        before = _num((prev or {}).get("liquidity_usd"))
        if before is None:
            # Nothing to compare against yet. Not a move of zero.
            out["unknown"] += 1
            continue
        delta = liq - before
        if abs(delta) < LIQ_MOVE_USD or not before or \
                abs(delta) / before < LIQ_MOVE_FRACTION:
            out["skipped"] += 1
            continue

        ts = int(row.get("ts") or now)
        batch.append({
            "chain": chain,
            "event_type": c.LIQUIDITY_ADDED if delta > 0 else c.LIQUIDITY_REMOVED,
            "ts": ts, "observed_at": now, "token": tok,
            "liquidity_usd": liq, "price_usd": _num(row.get("price_usd")),
            "market_cap_usd": _num(row.get("mcap_usd")),
            "source": row.get("source") or "token_performance_snapshots",
            "priority": 3.0 if delta < 0 else 2.0,
            "bucket": LIQ_BUCKET_S,
            "data_state": c.CURRENT,
            "evidence": {
                "watcher": watcher.get("watcher_id"),
                "reason_hint": c.R_LIQUIDITY_ANOMALY,
                "liquidity_before_usd": before,
                "liquidity_after_usd": liq,
                "change_usd": round(delta, 2),
                "change_pct": round(100.0 * delta / before, 1),
                "measured_over_s": ts - int((prev or {}).get("ts") or ts),
                "basis": "two stored snapshots of the same token; no provider "
                         "was asked for either",
            },
        })

    if _write(out, batch) and last is not None:
        out["cursor"] = facts.at(last.get("ts") or after_ts,
                                 last.get("id") or after_id)
    return out


@safe(None)
def _previous_snapshot(chain: str, tok: str, before: int) -> dict | None:
    return engine.one(
        "SELECT ts, liquidity_usd, price_usd, mcap_usd FROM "
        "token_performance_snapshots WHERE chain=? AND token=? AND ts<? "
        "ORDER BY ts DESC LIMIT 1", (chain, tok, int(before)))


# ===========================================================================
# CLUSTER -- two wallets got closer, or a cluster grew
# ===========================================================================

@safe(_out(error="the cluster watcher could not run"))
def cluster(watcher: dict, limit: int = 200) -> dict:
    """Relationships and clusters that reached a level worth a second look.

    Both tables are read from the same `updated_at` mark and INCLUSIVELY --
    `>=`, not `>`. Neither carries a row id that orders within a second, so a
    strict comparison would skip a row written in the cursor's own second;
    re-reading the boundary is free because the event key is deterministic and
    the second delivery merges onto the first row.

    The levels are `decisions.CLUSTER_LEVELS`, imported rather than copied.
    Nothing here calls a pair a verified bundle: this watcher reports that a
    relationship exists and how strong the stored evidence says it is.
    """
    out = _out()
    now = _now()
    after_ts, _ = _page_bounds(watcher, now, 24 * 3600)
    batch, high = [], after_ts
    try:
        rels = facts.page(
            "SELECT chain, wallet_a, wallet_b, kind, score, confidence, "
            "updated_at FROM wallet_relationships WHERE updated_at>=? "
            "ORDER BY updated_at ASC", (after_ts,), min(limit, MAX_PAGE))
        groups = facts.page(
            "SELECT id, chain, kind, score, confidence, size, updated_at "
            "FROM wallet_clusters WHERE updated_at>=? AND size>1 "
            "ORDER BY updated_at ASC", (after_ts,), min(limit, MAX_PAGE))
    except Exception as e:                                       # noqa: BLE001
        return _fail(out, e)
    out["read"] = len(rels) + len(groups)

    for row in rels:
        chain = row.get("chain")
        high = max(high, int(row.get("updated_at") or 0))
        score = _num(row.get("score"))
        if not c.is_chain(chain) or score is None:
            out["skipped"] += 1
            continue
        level = _cluster_level(score)
        if not level:
            out["skipped"] += 1
            continue
        ts = int(row.get("updated_at") or now)
        batch.append({
            "chain": chain,
            "event_type": (c.COORDINATED_ACTIVITY if level == "strong"
                           else c.CLUSTER_ACTIVITY),
            "ts": ts, "observed_at": now,
            "wallet": row.get("wallet_a"), "counterparty": row.get("wallet_b"),
            "source": "wallet_relationships",
            "priority": 4.0 if level == "strong" else 2.0,
            "bucket": CLUSTER_BUCKET_S,
            "confidence": row.get("confidence") or None,
            "data_state": c.S_OBSERVED,
            "evidence": {
                "watcher": watcher.get("watcher_id"),
                "relationship": row.get("kind"),
                "score": score, "level": level,
                # Said exactly: this is coordination EVIDENCE, and the words
                # "verified bundle" are reserved for a same-block proof that
                # this watcher does not have.
                "claim": f"{level} evidence of a {row.get('kind')} link",
                "basis": "one stored relationship row; not proof of shared "
                         "ownership and not a verified bundle",
            },
        })

    for row in groups:
        chain = row.get("chain")
        high = max(high, int(row.get("updated_at") or 0))
        if not c.is_chain(chain):
            out["skipped"] += 1
            continue
        size = int(row.get("size") or 0)
        ts = int(row.get("updated_at") or now)
        lead = _cluster_lead(chain, row.get("id"))
        if not lead:
            # A cluster with no readable member names no subject, and an event
            # with no subject is filtered by triage the moment it is written.
            # Counted rather than emitted into that dead end.
            out["unknown"] += 1
            continue
        batch.append({
            "chain": chain, "event_type": c.CLUSTER_ACTIVITY,
            "ts": ts, "observed_at": now,
            "source": "wallet_clusters",
            # The cluster has no address of its own, so the investigation is
            # opened on a MEMBER -- the funder when there is one. The event
            # key below is the cluster's, so which member is named cannot
            # split one cluster into several events.
            "wallet": lead,
            "priority": 2.0,
            "bucket": CLUSTER_BUCKET_S,
            "confidence": row.get("confidence") or None,
            "data_state": c.S_OBSERVED,
            "evidence": {
                "watcher": watcher.get("watcher_id"),
                "cluster_id": row.get("id"), "cluster_kind": row.get("kind"),
                "size": size, "score": _num(row.get("score")),
                "basis": "a stored cluster row; membership is evidence of a "
                         "shared funder or a shared trade, not of ownership",
            },
            # A cluster has no address of its own, so its identity is its id.
            "event_key": c.event_key(chain, c.CLUSTER_ACTIVITY,
                                     token=f"cluster:{row.get('id')}",
                                     ts=ts, bucket=CLUSTER_BUCKET_S),
        })

    if _write(out, batch):
        out["cursor"] = facts.at(high, 0)
    return out


@safe(None)
def _cluster_lead(chain: str, cluster_id) -> str | None:
    """A cluster's funder, or any member -- something to investigate.

    Ordered so the funder wins when the cluster has one: a shared-funder
    cluster's story is the funder's, and opening the investigation on a
    random member would bury it.
    """
    if not cluster_id:
        return None
    row = engine.one(
        "SELECT wallet, role FROM cluster_members WHERE cluster_id=? AND "
        "chain=? ORDER BY CASE WHEN role='funder' THEN 0 ELSE 1 END, wallet "
        "LIMIT 1", (int(cluster_id), chain))
    return (row or {}).get("wallet")


def _cluster_level(score: float) -> str | None:
    best = None
    for name, floor in sorted(CLUSTER_LEVELS.items(), key=lambda kv: kv[1]):
        if score >= floor:
            best = name
    return best


# ===========================================================================
# BEHAVIOR -- a wallet stopped behaving like itself
# ===========================================================================

@safe(_out(error="the behaviour watcher could not run"))
def behaviour(watcher: dict, limit: int = 300) -> dict:
    """A trade that departs from the wallet's OWN recorded rhythm.

    Not a global cutoff: section 13 asks for entities compared against their
    own baseline, and a $5,000 buy is routine for one wallet and
    unprecedented for another. The baseline is built strictly from trades
    BEFORE this page, so a burst cannot raise the bar it is being measured
    against, and a wallet with fewer than `MIN_HISTORY_SAMPLE` prior trades
    has no baseline at all -- a rate over three attempts is not a rate.
    """
    out = _out()
    now = _now()
    after_ts, after_id = _page_bounds(watcher, now)
    try:
        rows = facts.page(
            f"SELECT {_TRADE_COLS} FROM trades "
            "WHERE (ts>? OR (ts=? AND id>?)) ORDER BY ts ASC, id ASC",
            (after_ts, after_ts, after_id), min(limit, MAX_PAGE))
    except Exception as e:                                       # noqa: BLE001
        return _fail(out, e)
    out["read"] = len(rows)
    if not rows:
        return out

    by_chain: dict = {}
    for r in rows:
        if c.is_chain(r.get("chain")) and r.get("wallet"):
            by_chain.setdefault(r["chain"], set()).add(r["wallet"])
    base = {}
    for ch, ws in by_chain.items():
        base[ch] = _baselines(ch, list(ws), after_ts)

    batch, last = [], None
    for row in rows:
        last = row
        chain = row.get("chain")
        if not c.is_chain(chain) or not row.get("wallet"):
            out["skipped"] += 1
            continue
        addr = norm_address(chain, row["wallet"])
        b = (base.get(chain) or {}).get(addr) or {}
        n = int(b.get("n") or 0)
        usual = _num(b.get("avg_usd"))
        usd = _num(row.get("usd"))
        if n < MIN_HISTORY_SAMPLE or not usual or usd is None:
            # No baseline, or nothing to compare. Counted, never guessed at:
            # a wallet we have barely seen is not a wallet behaving normally.
            out["unknown"] += 1
            continue
        if usd < usual * BEHAVIOUR_MULTIPLE:
            out["skipped"] += 1
            continue

        ts = int(row.get("ts") or now)
        batch.append({
            "chain": chain, "event_type": c.BEHAVIOR_CHANGE, "ts": ts,
            "observed_at": now, "wallet": addr, "token": row.get("token"),
            "tx_hash": row.get("tx_hash") or None,
            "action": row.get("side") or None, "usd_value": usd,
            "source": "trades", "priority": 3.0,
            "bucket": BEHAVIOUR_BUCKET_S,
            "data_state": c.S_OBSERVED,
            "evidence": {
                "watcher": watcher.get("watcher_id"),
                "trade_id": row.get("id"),
                "usual_trade_usd": round(usual, 2),
                "this_trade_usd": round(usd, 2),
                "multiple": round(usd / usual, 1),
                "sample": n,
                "baseline_from_ts": b.get("first_ts"),
                "basis": f"this wallet's own {n} earlier trades in this "
                         f"bot's record, which is a floor on its history",
            },
        })

    if _write(out, batch) and last is not None:
        out["cursor"] = facts.at(last.get("ts") or after_ts,
                                 last.get("id") or after_id)
    return out


@safe({})
def _baselines(chain: str, addrs: list, before: int) -> dict:
    """One grouped read of every candidate's history before this page."""
    out: dict = {}
    for i in range(0, len(addrs), 200):
        chunk = addrs[i:i + 200]
        marks = ",".join("?" for _ in chunk)
        for r in engine.query(
                f"SELECT wallet, COUNT(*) AS n, AVG(usd) AS avg_usd, "
                f"MIN(ts) AS first_ts FROM trades WHERE chain=? AND ts<? "
                f"AND usd IS NOT NULL AND wallet IN ({marks}) "
                f"GROUP BY wallet",
                (chain, int(before), *chunk)) or []:
            out[r["wallet"]] = dict(r)
    return out


# ===========================================================================
# PERFORMANCE -- a signal we already made has moved
# ===========================================================================

@safe(_out(error="the performance watcher could not run"))
def performance(watcher: dict, limit: int = 200) -> dict:
    """Measured outcomes on alerts this bot already sent.

    Reads `alert_performance` through `repo.measured_sql()` -- the ONE place
    that decides what counts as measured -- so this cannot become the seventh
    reader that filters on `status='done'` and quietly sees nothing.

    It invents no score and predicts nothing (section 14). It reports that a
    horizon matured and what it measured, and says which basis the number is
    on: a price return and a market-cap return are different numbers and
    `pct_change` is whichever one was available.
    """
    out = _out()
    now = _now()
    after_ts, _ = _page_bounds(watcher, now, 24 * 3600)
    try:
        rows = facts.page(
            "SELECT p.alert_id, p.horizon, p.measured_at, p.pct_change, "
            "p.price_usd, p.mcap_usd, p.liquidity_usd, a.chain, a.token, "
            "a.symbol, a.alert_type, a.triggered_at, a.trigger_price, "
            "a.trigger_mcap FROM alert_performance p "
            "JOIN alerts a ON a.id=p.alert_id "
            f"WHERE p.measured_at>? AND {measured_sql('p')} "
            "ORDER BY p.measured_at ASC", (after_ts,), min(limit, MAX_PAGE))
    except Exception as e:                                       # noqa: BLE001
        return _fail(out, e)
    out["read"] = len(rows)

    batch, high = [], after_ts
    for row in rows:
        high = max(high, int(row.get("measured_at") or 0))
        chain, tok = row.get("chain"), row.get("token")
        pct = _num(row.get("pct_change"))
        if not c.is_chain(chain) or not tok:
            out["skipped"] += 1
            continue
        if pct is None:
            # Measured, but neither a price nor a cap could be compared. Not
            # a flat outcome -- an unmeasurable one.
            out["unknown"] += 1
            continue
        if abs(pct) < OUTCOME_MOVE_PCT:
            out["skipped"] += 1
            continue

        priced = row.get("price_usd") is not None and row.get("trigger_price")
        ts = int(row.get("measured_at") or now)
        batch.append({
            "chain": chain, "event_type": c.OUTCOME_CHANGE, "ts": ts,
            "observed_at": now, "token": tok,
            "price_usd": _num(row.get("price_usd")),
            "market_cap_usd": _num(row.get("mcap_usd")),
            "liquidity_usd": _num(row.get("liquidity_usd")),
            "source": "alert_performance", "priority": 2.0,
            "data_state": c.CURRENT,
            "evidence": {
                "watcher": watcher.get("watcher_id"),
                "reason_hint": c.R_OUTCOME_CHANGE,
                "alert_id": row.get("alert_id"),
                "alert_type": row.get("alert_type"),
                "symbol": row.get("symbol") or None,
                "horizon": row.get("horizon"),
                "change_pct": round(pct, 1),
                # Named, because "return" without a definition is the
                # ambiguity section 33 rules out.
                "return_basis": ("price return against the price at the time "
                                 "of the alert") if priced else
                                ("market cap return against the cap at the "
                                 "time of the alert"),
                "triggered_at": row.get("triggered_at"),
                "measured_at": ts,
            },
            # One event per alert per horizon, whatever re-measures it.
            "event_key": c.event_key(
                chain, c.OUTCOME_CHANGE,
                token=f"{tok}:{row.get('alert_id')}:{row.get('horizon')}"),
        })

    if _write(out, batch):
        out["cursor"] = facts.at(high, 0)
    return out

"""Rows filed under the wrong chain, re-filed from evidence the store holds.

The owner, 2026-10-15, with a Tokens-page screenshot: CUBE (CUBES OS, a Base
token) listed twice -- once as Solana with 12 alerts and "Stale 9d", once as
Base with 8 -- and "a lot of other plays with duplicates on sol and eth, in
reality they are on eth, base. it happened with asteroid on eth as well".
Chain is part of identity, so every reader grouping by (chain, token) split
one token's alerts, performance and links in two.

The writers are fixed at the source (`audit.chains.chain_for`, with
`repo.filed` under them). This is the repair of what they had already
written, run once at boot, and it keeps five promises:

* **Evidence only, never a guess, never a call.** An 0x address filed under
  Solana is moved to chain C only when the store already names C for it --
  a sibling row of the same address under C in a table whose writer READ its
  chain (alerts, tokens, token watches, trades, finished scans, ...) or the
  watch registry handed in by the caller -- and names no other EVM chain.
  Rows a writer GUESSED (scan snapshots and failed scans, both filed through
  `evm.chain_of`'s Base default) are not evidence.
* **Unresolved is counted, not moved.** An address with no evidence, or with
  evidence for two EVM chains, stays where it is and is counted, so /health
  says how much is left rather than implying there is nothing.
* **History is kept.** Alerts keep their ids and their children follow them
  (`alert_wallets`, `alert_intel`, `alert_followups`). Where the Base copy of
  a row already exists, the same event recorded twice is dropped (the EVM
  copy wins) with anything pointing at it re-pointed, and an aggregate --
  the token row, a token watch, a tracking subscription, a wallet -- is
  folded into the EVM row field by field (COALESCE, earliest first-seen,
  latest last-seen, counters summed; a baseline and the buy it was read at
  travel TOGETHER, from the row whose first buy is earliest) before the
  duplicate goes. A position that lost a duplicate is rebuilt from its (now
  complete) trades; a merged watch's wallet count and a merged wallet's
  rollups are recomputed from their (now complete) rows.
* **Idempotent and bounded.** Each pass walks its addresses in pages of
  `MAX_ADDRESSES`, in address order, until it has read them all or its
  seconds run out. A `schema_meta` marker (`MARKER`) is stamped only when
  every pass read its whole range with nothing failing; a pass the clock
  cut short is reported PARTIAL, leaves where it stopped (`CURSOR`), and
  the next boot carries on from there. A second run moves nothing.
* **Counts on /health, never an address or a key** (`health()`; error
  text is scrubbed of anything address-shaped, `_scrub`).

SQL is written once and runs on SQLite and Postgres: no UPDATE ... FROM, no
ON CONFLICT on an UPDATE -- colliding rows are deleted or folded first, so
the plain UPDATE that moves the rest can never hit a unique key.
"""
from __future__ import annotations

import os
import re
import time

from audit import chains as _chains
from audit.redact import redact

from . import engine, schema

MARKER = "chain_repair_v1"
# Where a pass the clock cut short stopped: {pass: last address done}.
CURSOR = MARKER + ":cursor"
SOLANA = _chains.SOLANA.key
EVM = _chains.EVM_KEYS

# The page size each pass reads its addresses in, and the whole run's
# seconds. A page is never a cap: a pass reads page after page until its
# range is done (the review: a cap that cut the EVM pass at its first
# page stamped "done" with the rest of the suspects never looked at). Only
# the clock stops a pass early, and then it is PARTIAL, leaves the marker
# unstamped and keeps its place (`CURSOR`) for the next boot.
MAX_ADDRESSES = int(os.getenv("CHAIN_REPAIR_MAX_ADDRESSES", "3000"))
BUDGET_S = float(os.getenv("CHAIN_REPAIR_BUDGET_S", "120"))

MOVE, DEDUPE, MERGE = "move", "dedupe", "merge"

# Every table keyed by (chain, token-like address), with its unique key minus
# the chain (None: no key but the id) and what a collision means:
#   MOVE    no unique key: the row just changes chain.
#   DEDUPE  a collision is the SAME event or a derived row recorded twice:
#           the stray goes, anything pointing at it is re-pointed first.
#   MERGE   a collision is two aggregates of one thing: the stray is folded
#           into the EVM row, its children re-pointed, then it goes.
# `test_every_chain_keyed_table_is_covered_by_the_chain_repair` fails when a
# schema table with a chain and an address column is in neither this list,
# WALLET_TABLES, CHILDREN nor NOT_REPAIRED.
TOKEN_TABLES = (
    ("tokens", "address", ("address",), MERGE),
    ("contracts", "address", ("address",), MERGE),
    ("token_watches", "token", ("token",), MERGE),
    ("tracking", "token", ("chat_id", "token"), MERGE),
    ("discovery_queue", "token", ("token",), DEDUPE),
    ("token_candle_state", "token", ("token",), DEDUPE),
    ("positions", "token", ("wallet", "token"), DEDUPE),
    # MERGE, not DEDUPE: the same trade recorded twice, but a Base copy
    # with no price must not win over a priced Solana one (the review) --
    # the survivor's NULLs are filled from the stray first (COALESCE).
    ("trades", "token", ("tx_hash", "wallet", "token", "side"), MERGE),
    ("token_transfers", "token",
     ("tx_hash", "log_index", "token", "from_address", "to_address"), DEDUPE),
    ("watch_events", "token", ("token", "wallet", "tx_hash", "kind"), DEDUPE),
    ("buy_forward_returns", "token", ("tx_hash", "wallet", "token"), DEDUPE),
    ("tracked_alerts", "token", ("event_id", "chat_id"), DEDUPE),
    ("tracked_entry_outcomes", "token", ("wallet", "token", "entry_tx"), DEDUPE),
    ("token_candles", "token", ("token", "tf", "ts"), DEDUPE),
    ("prices", "token", ("token", "ts", "source"), DEDUPE),
    ("winner_buyers", "token", ("token", "wallet"), DEDUPE),
    ("wallet_plays", "token", ("wallet", "token", "source"), DEDUPE),
    # MERGE: a row of RUNNING TOTALS per wallet (trade count, dollars in
    # and out, the first buy). Dropping the stray lost every top-up it had
    # counted (the review); the totals are summed and the first buy is the
    # earlier one's, whole.
    ("token_watch_wallets", "token", ("token", "wallet"), MERGE),
    ("alerts", "token", None, MOVE),
    ("watch_targets", "token", None, MOVE),
    ("position_snapshots", "token", None, MOVE),
    ("tracking_checks", "token", None, MOVE),
    ("discovery_runs", "token", None, MOVE),
    ("token_performance_snapshots", "token", None, MOVE),
    ("scan_snapshots", "token", None, MOVE),
    ("wallet_observations", "token", None, MOVE),
)

# Rows that follow their PARENT's chain, whatever address they carry: an
# alert's wallets, intel and follow-ups; a scan's wallets and its top-traders
# request. (table, parent-id column, parent table, unique key minus chain).
CHILDREN = (
    ("alert_wallets", "alert_id", "alerts", ("alert_id", "wallet")),
    ("alert_intel", "alert_id", "alerts", ("alert_id",)),
    ("alert_followups", "alert_id", "alerts", ("alert_id", "horizon")),
    ("discovery_wallets", "run_id", "discovery_runs", ("run_id", "wallet")),
    ("top_traders_requests", "discovery_run_id", "discovery_runs",
     ("discovery_run_id",)),
)

# Tables keyed by (chain, WALLET). An 0x wallet under Solana came from the
# same writers (the alert recorder upserted the buyer under the hit's chain),
# and moves to the one EVM chain the wallet's own rows name, after the token
# pass has re-filed its trades and alerts.
WALLET_TABLES = (
    ("wallets", "address", ("address",), MERGE),
    ("wallet_classifications", "wallet", ("wallet", "label", "source"), MERGE),
    ("wallet_features", "wallet", ("wallet",), DEDUPE),
    ("wallet_scores", "wallet", ("wallet", "kind"), DEDUPE),
    ("wallet_profiles", "wallet", ("wallet",), DEDUPE),
    ("wallet_status", "wallet", ("wallet",), DEDUPE),
    ("wallet_forward_stats", "wallet", ("wallet",), DEDUPE),
    ("wallet_perf_daily", "wallet", ("wallet", "day"), DEDUPE),
    ("wallet_backfills", "wallet", ("wallet",), DEDUPE),
    ("intel_cursors", "wallet", ("wallet", "job"), DEDUPE),
    ("wallet_universe", "address", ("address",), DEDUPE),
    ("wallet_metrics", "address", ("address", "span"), DEDUPE),
    ("wallet_verdicts", "wallet", ("wallet",), DEDUPE),
    ("wallet_roster", "wallet", ("wallet",), DEDUPE),
    ("wallet_roster_manual", "wallet", ("wallet",), DEDUPE),
    ("wallet_candidates", "address", ("address",), DEDUPE),
    ("wallet_checkups", "wallet", ("wallet",), DEDUPE),
    ("wallet_watchers", "wallet", ("wallet",), DEDUPE),
    ("wallet_operators", "wallet", ("wallet",), DEDUPE),
    ("wallet_classes", "wallet", ("wallet",), DEDUPE),
    ("cluster_members", "wallet", ("cluster_id", "wallet"), DEDUPE),
    ("funder_kinds", "address", ("address",), DEDUPE),
    ("nansen_labels", "address", ("address", "label"), DEDUPE),
    ("wallet_status_events", "wallet", None, MOVE),
    ("wallet_roster_events", "wallet", None, MOVE),
    ("wallet_lifecycle_events", "address", None, MOVE),
    ("observation_labels", "wallet", None, MOVE),
)

# Chain-keyed tables deliberately left alone, and why. Named so the coverage
# test can tell a decision from an omission.
NOT_REPAIRED = {
    "transactions": "keyed by tx hash, written only by chain-specific readers",
    "funding_edges": "a pair of wallets, written by the Solana webhook and "
                     "the EVM backfill, each with its own chain",
    "wallet_relationships": "derived from funding_edges and trades, rebuilt "
                            "by the relationship pass",
    "cache_entries": "a TTL cache: a stray entry expires on its own",
    "commands": "a log of what was asked, in the chain it was asked about",
    "api_usage": "a provider-call ledger, not identity",
    "api_usage_daily": "a provider-call ledger, not identity",
    "pattern_cursors": "per-job cursors, no address",
    "nansen_facts": "a provider ledger keyed by fact",
    "nansen_calls": "a provider-call ledger",
    "nansen_reconciliations": "a provider ledger keyed by reconciliation",
    "ops_deliveries": "a delivery log keyed by dedup key",
    "wallet_clusters": "cluster ids only; members are in cluster_members",
    "user_activity": "a log of what was asked",
    "chains": "the chain registry itself",
}

# Who points at a row's id, so a dropped duplicate's references move to the
# row that survives instead of dangling.
REFS = {
    "watch_events": (("alerts", "watch_event_id"),),
    "trades": (("buy_forward_returns", "trade_id"),),
    "token_watches": (("token_watch_events", "watch_id"),
                      ("token_watch_wallets", "watch_id")),
    "tracking": (("tracking_checks", "tracking_id"),),
}

# How an aggregate folds into its survivor. Unlisted columns: the survivor's
# value, else the stray's (COALESCE) -- a failed read is never allowed to
# blank a good one, and a known value is never invented.
#
# `together`: (op, key columns, columns) -- the columns are taken WHOLE from
# whichever row's key (COALESCE of the key columns) is smaller ("<") or
# larger (">"), the survivor on a tie or an unknown. A baseline belongs to
# the buy it was read at: folded column by column, a Base watch started at
# $800k by wallet A and a stray started later at $200k by wallet B merged
# into "started by A at $200k", and `update_market` measured 4.5x where the
# truth was about 1.1x -- a MILESTONE or WINNER from a fabricated baseline,
# the one mistake that table exists to avoid (the review).
FOLD = {
    "tokens": {"least": ("first_seen",), "greatest": ("last_seen",)},
    "contracts": {"greatest": ("checked_at",)},
    "token_watches": {
        "least": ("started_at", "created_at"),
        "greatest": ("last_activity_ts", "tracked_wallets", "peak_mc",
                     "updated_at", "expires_at", "extended_count",
                     "priority"),
        # The milestone was measured against its own baseline, so it rides
        # with it. `tracked_wallets` / `tracked_capital_usd` are recounted
        # from the merged wallet rows afterwards (`_refresh_watches`).
        "together": (("<", ("first_tracked_buy_ts", "started_at"),
                      ("first_tracked_buy_ts", "first_tracked_wallet",
                       "first_mc", "milestone", "milestone_at")),)},
    "token_watch_wallets": {
        "sum": ("trade_count", "total_buy_usd", "total_sell_usd"),
        "together": (("<", ("first_buy_ts",),
                      ("first_buy_ts", "first_buy_usd", "first_buy_mc")),
                     (">", ("last_action_ts",),
                      ("last_action_ts", "last_action")))},
    "trades": {"least": ("observed_ts",)},
    "tracking": {
        "least": ("created_at", "starts_at"),
        "greatest": ("updated_at", "expires_at", "last_check_ts"),
        "sum": ("checks", "no_change", "events_fired", "failures",
                "provider_calls")},
    # The rollups added by migrate.py (`first_observed_ts`, `unique_alerts`,
    # ...) are columns too (`_cols`); a merged wallet's are recomputed from
    # its observations afterwards (`_refresh_rollups`).
    "wallets": {"least": ("first_seen", "first_tx_ts", "first_observed_ts"),
                "greatest": ("last_seen", "last_tx_ts", "last_observed_ts")},
    "wallet_classifications": {"least": ("first_seen",),
                               "greatest": ("last_seen",)},
}

# Where a TOKEN's chain was READ by its writer, so a row there is evidence.
# scan_snapshots is not here (filed by `_chain_of`'s Base default until the
# fix), nor are failed scans (the same default, with no result to read).
TOKEN_EVIDENCE = (
    ("tokens", "address", ""),
    ("contracts", "address", ""),
    ("alerts", "token", ""),
    ("watch_events", "token", ""),
    ("token_watches", "token", ""),
    ("trades", "token", ""),
    ("positions", "token", ""),
    ("tracking", "token", ""),
    ("watch_targets", "token", ""),
    ("token_performance_snapshots", "token", ""),
    ("winner_buyers", "token", ""),
    ("wallet_plays", "token", ""),
    ("tracked_alerts", "token", ""),
    ("token_candle_state", "token", ""),
    ("discovery_queue", "token", ""),
    ("discovery_runs", "token", " AND status <> 'failed'"),
)

# Where a WALLET's chain shows, once the token pass has re-filed its trades.
WALLET_EVIDENCE = (
    ("wallets", "address", ""),
    ("trades", "wallet", ""),
    ("watch_events", "wallet", ""),
    ("alert_wallets", "wallet", ""),
    ("token_watch_wallets", "wallet", ""),
    ("wallet_observations", "wallet", ""),
)

# Rows filed by a writer that GUESSED the EVM chain (`evm.chain_of`, Base for
# any 0x): an Ethereum /scan's diff snapshot and a failed 0x scan. Moved to
# another EVM chain only when the evidence names exactly that one.
EVM_SUSPECTS = (
    ("scan_snapshots", "token", ""),
    ("discovery_runs", "token", " AND status = 'failed'"),
)

# What the last pass in THIS process did; /health reads it (or the marker).
_LAST: dict = {}


def _forget() -> None:
    """A fresh store (tests) must not inherit the last store's pass."""
    _LAST.clear()


try:
    from . import store as _store
    _store.ON_RESET.append(_forget)
except Exception:                                            # noqa: BLE001
    pass


def _cols(table: str) -> list:
    """Every column the table has: its CREATE TABLE and every column
    `migrate.COLUMN_MIGRATIONS` added since. The DDL alone left the later
    columns out of a MERGE's fold -- a stray wallet's `first_observed_ts`,
    `unique_alerts`, `alert_types`, `discovery_count` ... were simply lost
    with its row (the review)."""
    from .store import _ddl_columns
    out = list(_ddl_columns(schema.TABLES.get(table, "")))
    try:
        from .migrate import COLUMN_MIGRATIONS
    except Exception:                                        # noqa: BLE001
        return out
    for t, clause in COLUMN_MIGRATIONS:
        m = re.match(r"\s*ADD COLUMN\s+([a-z_][a-z0-9_]*)\b", clause or "")
        if t == table and m and m.group(1) not in out:
            out.append(m.group(1))
    return out


# Anything address-shaped, for `_scrub`: an EVM address or hash, and a
# base58 run as long as a Solana address.
_ADDRESSY = re.compile(r"0[xX][0-9a-fA-F]{6,}|[1-9A-HJ-NP-Za-km-z]{32,}")


def _scrub(text) -> str:
    """Error text fit for /health: `redact` strips credentials, and this
    strips addresses. On Postgres a unique violation's DETAIL quotes the
    key -- "Key (chain, address)=(base, 0x…)" -- and /health promises
    counts, never an address (the review)."""
    return _ADDRESSY.sub("<address>", redact(text))


def _evm_shaped(a) -> bool:
    return _chains.family(a) == "evm"


def _marks(n: int) -> str:
    return ",".join("?" * n)


def _match(a: str, b: str, key) -> str:
    return " AND ".join(f"{a}.{k}={b}.{k}" for k in key)


class _Run:
    """One pass's counters and clock. Counts only: never an address."""

    def __init__(self, budget_s: float, max_addresses: int,
                 cursor: dict | None = None):
        self.t0 = time.time()
        self.deadline = self.t0 + budget_s
        self.max_addresses = max(1, int(max_addresses))
        self.partial = False
        self.rows: dict = {}
        self.errors: list = []
        # Where each pass starts (a previous boot's cut), and where each
        # pass the clock cut stopped this time: {pass: last address done}.
        self.cursor_in: dict = dict(cursor or {})
        self.cursor_out: dict = {}
        # Passes that read their whole range this run.
        self.completed: set = set()
        # (chain, wallet, token) positions that lost a duplicate.
        self.rebuild: set = set()
        # (chain, token) watches and (chain, wallet) wallets whose rows were
        # merged: their counts are recounted from the merged rows.
        self.rewatch: set = set()
        self.rollups: set = set()
        # Mixed-case 0x strays: never folded by guesswork, counted.
        self.mixed: set = set()
        self.out = {"tokens": {"candidates": 0, "moved": 0, "unresolved": 0,
                               "ambiguous": 0},
                    "wallets": {"candidates": 0, "moved": 0, "unresolved": 0,
                                "ambiguous": 0},
                    "evm": {"moved": 0, "ambiguous": 0, "unverified": 0},
                    "children": 0, "positions_rebuilt": 0}

    def late(self) -> bool:
        if time.time() > self.deadline:
            self.partial = True
            return True
        return False

    def count(self, table: str, what: str, n: int) -> None:
        if n:
            t = self.rows.setdefault(table, {})
            t[what] = t.get(what, 0) + int(n)

    def error(self, where: str, e: Exception) -> None:
        msg = f"{where}: {type(e).__name__}: {_scrub(e)[:100]}"
        if len(self.errors) < 20:
            self.errors.append(msg)
        print("[chain repair]", msg)


# ------------------------------------------------------------- candidates --

def _page(specs, run: _Run, chain_sql: str, chain_args: tuple,
           after: str) -> tuple:
    """One page of 0x-prefixed addresses after `after`, in address order:
    ({address: the tables it is in}, the page's last address or None, more?).

    Each table is read in order with `LIMIT page + 1`, and only the first
    `page` addresses of the union are kept: every address up to that cut is
    then complete in every table (a table cut short holds more than `page`
    addresses up to its own last one, so the union's cut cannot pass it).
    The range test is index-served on (chain, address)."""
    seen: dict = {}
    more = False
    lim = run.max_addresses
    for spec in specs:
        table, col, extra = spec[0], spec[1], (spec[2] if len(spec) == 3
                                               and isinstance(spec[2], str)
                                               else "")
        try:
            got = engine.query(
                f"SELECT DISTINCT {col} AS a FROM {table} WHERE {chain_sql} "
                f"AND {col} > ? AND {col} < '0y'{extra} ORDER BY a LIMIT ?",
                (*chain_args, after or "0x", lim + 1)) or []
        except Exception as e:                               # noqa: BLE001
            run.error(f"candidates {table}", e)
            continue
        if len(got) > lim:
            more = True
        for r in got:
            if r.get("a"):
                seen.setdefault(r["a"], set()).add(table)
    if len(seen) > lim:
        more = True
    keep = sorted(seen)[:lim]
    return {a: seen[a] for a in keep}, (keep[-1] if keep else None), more


def _candidates(specs, run: _Run, after: str) -> tuple:
    """{0x address filed under Solana: the tables it is in}, one page.

    The shape test in Python drops anything that is not a lower-cased
    forty-hex address, which every writer has produced since
    `norm_address` -- a mixed-case stray would need a case fold the repair
    does not guess at, so it is counted unresolved instead."""
    page, last, more = _page(specs, run, "chain=?", (SOLANA,), after)
    found: dict = {}
    for a, tables in page.items():
        if not _evm_shaped(a):
            continue
        if a != a.lower():
            run.mixed.add(a)
            continue
        found[a] = tables
    return found, last, more


def _evidence(run: _Run | None, addresses: list, specs,
              registry: dict | None = None) -> dict:
    """{address: set(EVM chain)} from rows the store already holds."""
    got = {a: set() for a in addresses}
    for i in range(0, len(addresses), 200):
        batch = addresses[i:i + 200]
        for table, col, extra in specs:
            try:
                rows = engine.query(
                    f"SELECT DISTINCT chain, {col} AS a FROM {table} "
                    f"WHERE chain IN ({_marks(len(EVM))}) "
                    f"AND {col} IN ({_marks(len(batch))}){extra}",
                    (*EVM, *batch)) or []
            except Exception as e:                           # noqa: BLE001
                if run is not None:
                    run.error(f"evidence {table}", e)
                continue
            for r in rows:
                if r.get("a") in got:
                    got[r["a"]].add(r["chain"])
    for mint, chain in (registry or {}).items():
        a = (mint or "").strip()
        a = a.lower() if _evm_shaped(a) else a
        on = _chains.BY_KEY.get((chain or "").lower())
        if a in got and on is not None and on.is_evm:
            got[a].add(on.key)
    return got


def stored_chain(address: str | None) -> str | None:
    """The ONE EVM chain the store's READ evidence names for an 0x token,
    else None (none, or two of them). No call: the same rows the boot
    repair trusts (`TOKEN_EVIDENCE` -- alerts, token rows, watches, trades,
    finished scans, ...), never a guessed row.

    A reading for `chains.chain_for`, for a writer that read nothing itself:
    a failed /scan of an Ethereum token whose finished scan, alerts or watch
    already say Ethereum took the Base default and split the token across
    two chains again -- ASTEROID listed under Base and Ethereum in Scan
    History, and Rescan all queuing a Base scan of an Ethereum contract
    (the review of the chain repair)."""
    if not _evm_shaped(address):
        return None
    a = str(address).strip().lower()
    try:
        got = _evidence(None, [a], TOKEN_EVIDENCE).get(a) or set()
    except Exception:                                        # noqa: BLE001
        return None
    return next(iter(got)) if len(got) == 1 else None


# ------------------------------------------------------------------ moves --

def _fold_sets(table: str, cols: list, key, frm: str) -> tuple:
    """(SET clauses, their parameters) folding the stray row (under `frm`,
    the same key) into the survivor, per `FOLD`. Every subquery reads the
    one stray row; SET expressions all see the survivor's OLD values, so
    a `together` group is decided on both rows as they were."""
    fold = FOLD.get(table, {})
    together = fold.get("together", ())
    grouped = {c for _, _, cs in together for c in cs}
    special = (set(fold.get("least", ())) | set(fold.get("greatest", ()))
               | set(fold.get("sum", ())) | grouped)
    match = _match("s", table, key)

    def sub(expr: str) -> str:
        return (f"(SELECT {expr} FROM {table} s WHERE s.chain=? AND "
                f"{match})")

    sets, params = [], []
    for op, kcols, cs in together:
        mine = ("COALESCE(" + ", ".join(kcols) + ")" if len(kcols) > 1
                else kcols[0])
        theirs = sub("COALESCE(" + ", ".join(f"s.{k}" for k in kcols) + ")"
                     if len(kcols) > 1 else f"s.{kcols[0]}")
        # The stray's row wins only on a KNOWN key that beats the
        # survivor's (or a survivor whose key is unknown).
        wins = f"{theirs} IS NOT NULL AND ({mine} IS NULL OR {theirs} {op} {mine})"
        for c in cs:
            if c not in cols:
                continue
            sets.append(f"{c}=CASE WHEN {wins} THEN {sub('s.' + c)} "
                        f"ELSE {c} END")
            params += [frm, frm, frm]
    for c in cols:
        if c in ("id", "chain") or c in key or c in grouped:
            continue
        s = sub(f"s.{c}")
        if c in fold.get("least", ()):
            sets.append(f"{c}=LEAST({c}, {s})")
            params.append(frm)
        elif c in fold.get("greatest", ()):
            sets.append(f"{c}=GREATEST({c}, {s})")
            params.append(frm)
        elif c in fold.get("sum", ()):
            # Unknown on both sides stays unknown; a known total is never
            # blanked by the other side's NULL.
            sets.append(f"{c}=CASE WHEN {c} IS NULL AND {s} IS NULL THEN "
                        f"{c} ELSE COALESCE({c}, 0) + COALESCE({s}, 0) END")
            params += [frm, frm]
        elif c not in special:
            sets.append(f"{c}=COALESCE({c}, {s})")
            params.append(frm)
    return sets, params


def _move_table(cur, run: _Run, spec, address: str, to: str,
                frm: str = SOLANA) -> int:
    """Move one address's rows in one table from `frm` to `to`."""
    table, col, key, kind = spec
    q = engine._q
    cols = _cols(table)
    has_id = "id" in cols
    if key and kind in (DEDUPE, MERGE):
        clash = (f"EXISTS (SELECT 1 FROM {table} x WHERE x.chain=? AND "
                 f"{_match('x', table, key)})")
        # Anything pointing at a duplicate about to go is re-pointed to
        # the survivor first: an alert keeps its watch event, a check its
        # subscription, a watch event its watch.
        if has_id:
            for rt, rc in REFS.get(table, ()):
                cur.execute(q(
                    f"UPDATE {rt} SET {rc}=(SELECT x.id FROM {table} x, "
                    f"{table} s WHERE s.id={rt}.{rc} AND x.chain=? AND "
                    f"{_match('x', 's', key)}) WHERE {rc} IN (SELECT s.id "
                    f"FROM {table} s WHERE s.chain=? AND s.{col}=? AND "
                    f"EXISTS (SELECT 1 FROM {table} x WHERE x.chain=? AND "
                    f"{_match('x', 's', key)}))"),
                    (to, frm, address, to))
        if kind == MERGE:
            sets, params = _fold_sets(table, cols, key, frm)
            if sets:
                cur.execute(q(
                    f"UPDATE {table} SET {', '.join(sets)} WHERE chain=? AND "
                    f"{col}=? AND EXISTS (SELECT 1 FROM {table} s WHERE "
                    f"s.chain=? AND {_match('s', table, key)})"),
                    (*params, to, address, frm))
            # Counts DERIVED from rows that just merged are recounted
            # once everything has moved (`_refresh_watches`,
            # `_refresh_rollups`): a fold cannot sum "distinct wallets".
            cur.execute(q(f"SELECT 1 AS x FROM {table} WHERE chain=? AND "
                          f"{col}=? AND {clash} LIMIT 1"), (frm, address, to))
            if engine._rows(cur):
                if table in ("token_watches", "token_watch_wallets"):
                    run.rewatch.add((to, address))
                elif table == "wallets":
                    run.rollups.add((to, address))
        # Positions that lose a duplicate are rebuilt from their trades
        # once those have moved (`_rebuild_positions`).
        if table == "positions":
            cur.execute(q(
                f"SELECT wallet FROM positions WHERE chain=? AND token=? AND "
                f"{clash}"), (frm, address, to))
            run.rebuild.update((to, r["wallet"], address)
                               for r in engine._rows(cur))
        cur.execute(q(f"DELETE FROM {table} WHERE chain=? AND {col}=? AND "
                      f"{clash}"), (frm, address, to))
        dropped = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        run.count(table, "merged", dropped)
    cur.execute(q(f"UPDATE {table} SET chain=? WHERE chain=? AND {col}=?"),
                (to, frm, address))
    moved = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    run.count(table, "moved", moved)
    return moved


def _move_address(run: _Run, specs, address: str, to: str,
                  frm: str = SOLANA) -> bool:
    """Every table's rows for one address, one table per transaction.

    Per table rather than per address: one bad table (an unexpected
    constraint on one backend) costs its own rows, logged and counted, and
    never the alerts' move.
    """
    ok = True
    for spec in specs:
        try:
            with engine.cursor(write=True) as cur:
                if cur is None:
                    return False
                _move_table(cur, run, spec, address, to, frm)
        except Exception as e:                               # noqa: BLE001
            ok = False
            run.error(f"move {spec[0]}", e)
    return ok


def _children(run: _Run) -> None:
    """Children follow their parent's chain: an alert's wallets, intel and
    follow-ups; a scan's wallets and its top-traders request."""
    q = engine._q
    for table, fk, parent, key in CHILDREN:
        for to in EVM:
            try:
                with engine.cursor(write=True) as cur:
                    if cur is None:
                        return
                    clash = (f"EXISTS (SELECT 1 FROM {table} x WHERE "
                             f"x.chain=? AND {_match('x', table, key)})")
                    stray = (f"chain<>? AND {fk} IN (SELECT id FROM {parent} "
                             f"WHERE chain=?)")
                    cur.execute(q(f"DELETE FROM {table} WHERE {stray} AND "
                                  f"{clash}"), (to, to, to))
                    run.count(table, "merged", max(cur.rowcount or 0, 0))
                    cur.execute(q(f"UPDATE {table} SET chain=? WHERE {stray}"),
                                (to, to, to))
                    n = max(cur.rowcount or 0, 0)
                    run.count(table, "moved", n)
                    run.out["children"] += n
            except Exception as e:                           # noqa: BLE001
                run.error(f"children {table}", e)


def _rebuild_positions(run: _Run) -> None:
    """A position that lost its Solana-filed duplicate, rebuilt from every
    trade it now has -- local reads, the one average-cost implementation."""
    from . import repo
    for chain, wallet, token in sorted(run.rebuild):
        if repo.rebuild_position(chain, wallet, token):
            run.out["positions_rebuilt"] += 1
        else:
            run.errors.append("positions: a rebuild did not run")


# ------------------------------------------------------------------ passes --

def _solana_pass(run: _Run, specs, evidence_specs, out_key: str,
                 registry: dict | None) -> None:
    """0x addresses filed under Solana -> the one EVM chain evidence names.

    Page after page in address order (`_candidates`), from where a previous
    boot's clock stopped; an address left unresolved stays under Solana, so
    the pages move past it rather than re-reading it every time."""
    after = run.cursor_in.get(out_key) or ""
    while True:
        found, last, more = _candidates(specs, run, after)
        run.out[out_key]["candidates"] += len(found)
        ev = _evidence(run, sorted(found), evidence_specs, registry)
        for a in sorted(found):
            if run.late():
                # Keep the place: the next boot starts after the last
                # address this one finished.
                run.cursor_out[out_key] = after
                return
            chains = ev.get(a) or set()
            if len(chains) != 1:
                run.out[out_key]["unresolved" if not chains
                                 else "ambiguous"] += 1
            else:
                # Only the tables this address is actually in, in list
                # order (an aggregate before the rows that point at it).
                mine = [s for s in specs if s[0] in found[a]]
                if _move_address(run, mine, a, next(iter(chains))):
                    run.out[out_key]["moved"] += 1
            after = a
        if not more or last is None:
            run.completed.add(out_key)
            return
        after = max(after, last)


def _evm_pass(run: _Run, registry: dict | None) -> None:
    """Rows a writer filed under a GUESSED EVM chain, moved only where the
    read evidence names exactly one other EVM chain.

    Every suspect row is read, page after page: the suspects include the
    rows already filed right (a scan snapshot under its real chain), so a
    pass that read only its first page saw the same addresses every boot
    and stamped "done" over the rest (the review: three Base-guessed
    Ethereum snapshots at a page of one -- one moved, two never looked at)."""
    after = run.cursor_in.get("evm") or ""
    while True:
        page, last, more = _page(EVM_SUSPECTS, run,
                                 f"chain IN ({_marks(len(EVM))})", EVM, after)
        addresses = sorted(a for a in page if _evm_shaped(a))
        rows: dict = {a: set() for a in addresses}
        for i in range(0, len(addresses), 200):
            batch = addresses[i:i + 200]
            for table, col, extra in EVM_SUSPECTS:
                try:
                    for r in engine.query(
                            f"SELECT DISTINCT chain, {col} AS a FROM {table} "
                            f"WHERE chain IN ({_marks(len(EVM))}) AND {col} "
                            f"IN ({_marks(len(batch))}){extra}",
                            (*EVM, *batch)) or []:
                        if r.get("a") in rows:
                            rows[r["a"]].add(r["chain"])
                except Exception as e:                       # noqa: BLE001
                    run.error(f"evm suspects {table}", e)
        ev = _evidence(run, addresses, TOKEN_EVIDENCE, registry)
        for a in addresses:
            if run.late():
                run.cursor_out["evm"] = after
                return
            read = ev.get(a) or set()
            if len(read) > 1:
                run.out["evm"]["ambiguous"] += 1
            elif not read:
                run.out["evm"]["unverified"] += 1
            else:
                to = next(iter(read))
                for frm in sorted(rows[a] - {to}):
                    for table, col, extra in EVM_SUSPECTS:
                        try:
                            with engine.cursor(write=True) as cur:
                                if cur is None:
                                    return
                                cur.execute(engine._q(
                                    f"UPDATE {table} SET chain=? WHERE "
                                    f"chain=? AND {col}=?{extra}"),
                                    (to, frm, a))
                                n = max(cur.rowcount or 0, 0)
                                run.count(table, "moved", n)
                                run.out["evm"]["moved"] += n
                        except Exception as e:               # noqa: BLE001
                            run.error(f"evm move {table}", e)
            after = a
        if not more or last is None:
            run.completed.add("evm")
            return
        after = max(after, last)


def _refresh_watches(run: _Run) -> None:
    """A watch whose stray copy was folded in: its wallet count and capital
    recounted from the merged participation rows (the fold took the larger
    count, and two copies may each have counted a different wallet)."""
    if not run.rewatch:
        return
    from . import universe
    for chain, token in sorted(run.rewatch):
        wid = engine.scalar("SELECT id FROM token_watches WHERE chain=? AND "
                            "token=?", (chain, token))
        if wid:
            universe._refresh_watch_aggregate(int(wid), chain, token)


def _refresh_rollups(run: _Run) -> None:
    """A wallet whose stray row was folded in: its rollups recomputed from
    its observations, which the token pass has re-filed."""
    if not run.rollups:
        return
    from . import registry
    for chain, wallet in sorted(run.rollups):
        registry.refresh_rollups(chain, wallet)


def _summary(run: _Run, state: str) -> dict:
    out = {"state": state, "at": int(run.t0),
           "ms": int((time.time() - run.t0) * 1000), **run.out,
           "mixed_case_unresolved": len(run.mixed), "rows": run.rows}
    if run.errors:
        out["errors"] = run.errors
    return out


def run(registry: dict | None = None, *, force: bool = False,
        budget_s: float | None = None,
        max_addresses: int | None = None) -> dict:
    """The boot-time repair. Never raises; returns (and keeps) its counts.

    `registry` is {mint: chain} from the watch registry
    (`audit.watch.registry_chains`) -- handed in by the caller because
    `data/` does not import the watcher. `force` re-runs a store already
    stamped; a second run of a finished repair moves nothing.
    """
    try:
        if engine.connect() is None:
            _LAST.clear()
            _LAST.update(state="unavailable")
            return dict(_LAST)
        if not force:
            row = engine.one("SELECT value FROM schema_meta WHERE key=?",
                             (MARKER,))
            if row and row.get("value"):
                _LAST.clear()
                _LAST.update(state="done earlier",
                             last=engine.decode(row["value"]))
                return dict(_LAST)
        cur_row = engine.one("SELECT value FROM schema_meta WHERE key=?",
                             (CURSOR,))
        resume = (engine.decode(cur_row["value"]) if cur_row
                  and cur_row.get("value") else None)
        r = _Run(BUDGET_S if budget_s is None else budget_s,
                 MAX_ADDRESSES if max_addresses is None else max_addresses,
                 cursor=resume if isinstance(resume, dict) else None)
        _solana_pass(r, TOKEN_TABLES, TOKEN_EVIDENCE, "tokens", registry)
        if not r.late():
            _evm_pass(r, registry)
        if not r.late():
            _children(r)
        if not r.late():
            _solana_pass(r, WALLET_TABLES, WALLET_EVIDENCE, "wallets", None)
        for step in (_rebuild_positions, _refresh_watches, _refresh_rollups):
            try:
                step(r)
            except Exception as e:                               # noqa: BLE001
                r.error(step.__name__.strip("_"), e)
        state = "partial" if (r.partial or r.errors) else "done"
        out = _summary(r, state)
        # Where each unfinished pass stopped (or, if it never ran this
        # time, where the last boot left it); none once all are done.
        keep = {k: r.cursor_out.get(k, r.cursor_in.get(k))
                for k in ("tokens", "evm", "wallets")
                if k not in r.completed}
        keep = {k: v for k, v in keep.items() if v}
        if r.cursor_in:
            out["resumed"] = True
        upsert = ("INSERT INTO schema_meta(key, value, updated_at) "
                  "VALUES(?,?,?) ON CONFLICT (key) DO UPDATE SET "
                  "value=excluded.value, updated_at=excluded.updated_at")
        if state == "done":
            engine.execute(upsert, (MARKER, engine.encode(out), engine.now()),
                           write=True)
        if keep and state != "done":
            engine.execute(upsert, (CURSOR, engine.encode(keep),
                                    engine.now()), write=True)
        elif cur_row:
            engine.execute("DELETE FROM schema_meta WHERE key=?", (CURSOR,),
                           write=True)
        print("[chain repair]", state,
              f"tokens={out['tokens']} wallets={out['wallets']} "
              f"evm={out['evm']} children={out['children']} "
              f"tables={len(out['rows'])} {out['ms']}ms")
        _LAST.clear()
        _LAST.update(out)
        return out
    except Exception as e:                                   # noqa: BLE001
        _LAST.clear()
        _LAST.update(state="failed",
                     error=f"{type(e).__name__}: {_scrub(e)[:120]}")
        print("[chain repair] failed", _LAST["error"])
        return dict(_LAST)


def health() -> dict:
    """What /health shows: this process's pass, else the stamped one, plus
    what the writers re-filed since boot (`repo.REFILED`, which should stay
    empty). Counts only -- no address, no key. Cheap: one indexed read at
    most, and only until a pass has run in this process."""
    from . import repo
    out = dict(_LAST) if _LAST else {}
    if not out:
        try:
            row = engine.one("SELECT value FROM schema_meta WHERE key=?",
                             (MARKER,))
            out = ({"state": "done earlier",
                    "last": engine.decode(row["value"])}
                   if row and row.get("value") else {"state": "not run yet"})
        except Exception:                                    # noqa: BLE001
            out = {"state": "unknown"}
    out["refiled_at_write"] = dict(repo.REFILED)
    return out

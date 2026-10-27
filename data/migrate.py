"""Bring the store up to date, safely, every boot.

Three properties, in the order they matter:

**Idempotent.** Every statement is CREATE TABLE IF NOT EXISTS, CREATE INDEX IF
NOT EXISTS, or an ALTER guarded by a catch. Running this twice is running it
once. That is what makes it safe to call unconditionally on every boot rather
than behind a flag somebody has to remember.

**Additive.** Nothing here drops a table, drops a column, renames anything, or
deletes a row. If a future migration needs to change a column's meaning it adds
a new one and leaves the old alone. A migration that can destroy data on boot
is one bad deploy away from destroying it.

**Non-destructive toward the legacy store.** db.py's SQLite file is opened
READ-ONLY here, copied out of, and never written to. The old bot keeps its
tables exactly as they are, so a rollback to the previous release loses nothing
at all -- the new store is purely a second place the same facts also live.
"""
from __future__ import annotations
from audit.redact import redact

import os
import sqlite3
import time

from . import engine, schema

# Columns added after v1. Each is tried and its failure swallowed, because
# "already applied" is indistinguishable from "already applied" across two
# backends that word the error differently.
COLUMN_MIGRATIONS: list[tuple[str, str]] = [
    # v12: the deployment queue and the attribution split.
    #
    # STATUS is the lifecycle SS24 asks for. Nullable with no DEFAULT on
    # purpose: an existing row has no status and must not be silently
    # relabelled RAW by a migration -- `_status_of` derives it from `stage`
    # for rows written before this column existed.
    # v29: `is_exchange` split into the two things it was conflating. The
    # source flag keeps its name and its meaning narrows to the one every
    # reader already assumed; the recipient gets its own column instead of
    # being folded into the same bit.
    # v29: when the bot first stored a trade, as distinct from when the chain
    # produced it. NULL on every existing row means UNKNOWN, and nothing may
    # fill it in from `ts`.
    ("trades", "ADD COLUMN observed_ts INT_"),
    # v31: when this bot LEARNED a thing, on the three tables that could not
    # answer the question at all. NULL on every existing row and never
    # backfilled -- a fabricated stamp is worse than an honest unknown,
    # because it reads as knowledge. They fill in going forward only.
    ("funding_edges", "ADD COLUMN first_observed INT_"),
    ("funding_edges", "ADD COLUMN last_observed INT_"),
    ("wallet_relationships", "ADD COLUMN first_observed INT_"),
    ("wallet_relationships", "ADD COLUMN derivation_version INT_"),
    # The one that makes cluster membership answerable as-of at all: the row
    # had no timestamp of any kind, so "was this wallet in that cluster in
    # March" had no stored answer.
    ("cluster_members", "ADD COLUMN observed_at INT_"),
    ("funding_edges", "ADD COLUMN dst_is_service BOOL_"),
    ("funding_edges", "ADD COLUMN flags_at INT_"),
    # v17: §21. "QUALIFIED: 40" counted every wallet that was not EXCLUDED --
    # including the ones labelled INSUFFICIENT DATA, which are wallets nothing
    # could be established about. A low-sample wallet then sat in the same
    # number as a proven one, which is the opposite of what the count is read
    # for. `usable` and `needs_evidence` split it; `qualified` is kept so old
    # rows still mean what they meant when they were written.
    # A leading-wildcard LIKE over a JSON blob cannot use an index, and the
    # `fresh` ranking was the only predicate in the whole codebase shaped
    # that way. Computed at write time by `data/registry.observe` and
    # backfilled once (DATA_BACKFILLS) for rows written before it.
    ("wallet_observations", "ADD COLUMN is_fresh BOOL_"),
    ("discovery_runs", "ADD COLUMN usable INT_"),
    ("discovery_runs", "ADD COLUMN needs_evidence INT_"),
    # v26: ONE scan/discovery ledger for both front ends. A Telegram /scan
    # wrote only per-chat snapshots and the dashboard's Scans page read a
    # `scans` table nothing wrote -- two histories, one of them empty. Every
    # run now says where it came from and who asked; the Telegram user ID is
    # the identity, the username only a label (it changes, or is absent).
    ("discovery_runs", "ADD COLUMN source TEXT_"),
    ("discovery_runs", "ADD COLUMN telegram_id INT_"),
    ("discovery_runs", "ADD COLUMN telegram_username TEXT_"),
    ("discovery_runs", "ADD COLUMN telegram_name TEXT_"),
    ("discovery_runs", "ADD COLUMN chat_id INT_"),
    ("discovery_runs", "ADD COLUMN chat_type TEXT_"),
    ("discovery_runs", "ADD COLUMN holders_read INT_"),
    ("discovery_runs", "ADD COLUMN notable INT_"),
    ("discovery_runs", "ADD COLUMN enriched INT_"),
    ("discovery_runs", "ADD COLUMN not_notable INT_"),
    # v6: the dormancy verdict, frozen at alert time. Added rather than
    # rebuilt, so a store that already holds alert_intel rows keeps them.
    ("alert_intel", "ADD COLUMN dormancy_confidence REAL_"),
    ("alert_intel", "ADD COLUMN dormancy_class TEXT_"),
    ("alert_intel", "ADD COLUMN dormancy_verdict TEXT_"),
    ("alert_intel", "ADD COLUMN gap_sec INT_"),
    ("alert_intel", "ADD COLUMN gap_median_sec INT_"),
    ("alert_intel", "ADD COLUMN gap_max_sec INT_"),
    ("alert_intel", "ADD COLUMN gap_ratio REAL_"),
    ("alert_intel", "ADD COLUMN active_days_90d INT_"),
    ("alert_intel", "ADD COLUMN trades_in_gap INT_"),
    # v7: the conviction verdict for an add.
    ("alert_intel", "ADD COLUMN conviction_score REAL_"),
    ("alert_intel", "ADD COLUMN conviction_class TEXT_"),
    ("alert_intel", "ADD COLUMN position_before_usd REAL_"),
    ("alert_intel", "ADD COLUMN position_after_usd REAL_"),
    ("alert_intel", "ADD COLUMN position_change_pct REAL_"),
    ("alert_intel", "ADD COLUMN position_buys INT_"),
    ("alert_intel", "ADD COLUMN position_sells INT_"),
    ("alert_intel", "ADD COLUMN position_vs_cost_pct REAL_"),

    # The wallet registry's rollups (schema 9).
    #
    # Added to `wallets` rather than kept in a second table: there is already a
    # canonical row per (chain, address) and a parallel one would be two places
    # deciding one fact. Every column here is DERIVABLE from
    # wallet_observations -- they are a cache of a GROUP BY, maintained on
    # write so a leaderboard over ten thousand wallets is one indexed scan
    # rather than ten thousand subqueries, and repairable by
    # `registry.rebuild_rollups` when they drift.
    ("wallets", "ADD COLUMN discovery_count INT_"),
    ("wallets", "ADD COLUMN unique_tokens INT_"),
    ("wallets", "ADD COLUMN unique_alerts INT_"),
    ("wallets", "ADD COLUMN alert_types JSON_"),
    ("wallets", "ADD COLUMN first_observed_ts INT_"),
    ("wallets", "ADD COLUMN last_observed_ts INT_"),
    ("wallets", "ADD COLUMN best_signal REAL_"),
    ("wallets", "ADD COLUMN avg_signal REAL_"),
    ("wallets", "ADD COLUMN discovery_value REAL_"),
    ("wallets", "ADD COLUMN discovery_detail JSON_"),
    # The recommendation, out of the JSON blob beside it. The Suggested tab
    # and its count both tested `discovery_detail.recommend.recommended`,
    # which SQL cannot read -- so showing five wallets meant selecting every
    # scored wallet in the store, with its blob, and decoding all of them.
    ("wallets", "ADD COLUMN recommended BOOL_"),
    ("wallets", "ADD COLUMN discovery_computed_at INT_"),
    ("wallets", "ADD COLUMN observed_capital REAL_"),
    ("wallets", "ADD COLUMN data_quality TEXT_"),
    ("wallets", "ADD COLUMN profile_refreshed_at INT_"),
    # v24: what a token movement WAS, not just that it happened.
    #
    # `token_transfers` finally has a writer (the Helius webhook, for tracked
    # wallets), and a row that says only "5,000 of this token arrived" cannot
    # answer the question the table exists for. `kind` is the classification
    # flows.py produced, `note` is the evidence for it in words, and
    # `confidence` keeps "one transaction handed this token to 40 wallets"
    # (likely an airdrop) apart from "it arrived from an address we know
    # nothing about" -- which is NOT an airdrop and must never be counted as
    # free value on that guess.
    ("token_transfers", "ADD COLUMN kind TEXT_"),
    ("token_transfers", "ADD COLUMN tx_type TEXT_"),
    ("token_transfers", "ADD COLUMN source TEXT_"),
    ("token_transfers", "ADD COLUMN signer TEXT_"),
    ("token_transfers", "ADD COLUMN usd REAL_"),
    ("token_transfers", "ADD COLUMN note TEXT_"),
    ("token_transfers", "ADD COLUMN confidence TEXT_"),
    ("token_transfers", "ADD COLUMN recipients INT_"),
    # The same for funding: which transaction shape produced the edge.
    ("funding_edges", "ADD COLUMN kind TEXT_"),
    ("funding_edges", "ADD COLUMN tx_type TEXT_"),
    ("funding_edges", "ADD COLUMN source TEXT_"),
    ("funding_edges", "ADD COLUMN signer TEXT_"),
    # v24: the market AT THE TRADE, captured when it is free and left NULL
    # otherwise. `market_basis` is what stops this being read as an entry
    # market cap that was measured: 'read_at_detection' is the snapshot the
    # alert took seconds after the buy, 'cached_reading' is the last reading
    # the bot happened to hold, and a row with neither says so. Nothing here
    # is ever derived at write time -- a derivation belongs beside the number
    # it was derived from, where a reader can see it.
    ("trades", "ADD COLUMN mcap_usd REAL_"),
    ("trades", "ADD COLUMN liq_usd REAL_"),
    ("trades", "ADD COLUMN market_ts INT_"),
    ("trades", "ADD COLUMN market_basis TEXT_"),
    ("trades", "ADD COLUMN slot INT_"),
    # How `usd` was arrived at: the stablecoin it was paid in, a SOL price
    # under half an hour old, the card's own figure, or nothing at all.
    ("trades", "ADD COLUMN usd_basis TEXT_"),
    # The wallet a BUY's tokens were delivered to, when it is not the buyer
    # (`flows.destination_buy`, the $FTR report: paid by one wallet, the
    # tokens sent to another). NULL for every ordinary trade. The replay
    # (`intel.positions`) takes such a buy back out of the payer's bag at
    # once -- it never held those tokens.
    ("trades", "ADD COLUMN recipient TEXT_"),
    # v22: the pinned notification message. A daily report pins itself so
    # every member is notified -- Telegram has no API to list non-admin
    # members, so a pin is the only mechanism that reaches all of them --
    # and the id is kept so the next day can unpin the last one.
    ("daily_reports", "ADD COLUMN pinned_message_id INT_"),
    # market_cap or fdv; see the schema comment.
    ("token_performance_snapshots", "ADD COLUMN measure TEXT_"),
    # One excavation per winner; see the schema comment.
    ("token_watches", "ADD COLUMN excavated_at INT_"),
    ("token_watches", "ADD COLUMN excavation TEXT_"),
    # Digs per winner, capped, and the last outcome's reason (the "more
    # wallets" review: a failing winner retried every 6h for ever).
    ("token_watches", "ADD COLUMN excavation_attempts INT_"),
    ("token_watches", "ADD COLUMN excavation_why TEXT_"),
    # ---- verdicts ---- the separate verdict dimensions; see the schema.
    ("wallet_verdicts", "ADD COLUMN follow_state TEXT_"),
    ("wallet_verdicts", "ADD COLUMN follow_basis TEXT_"),
    ("wallet_verdicts", "ADD COLUMN follow_why TEXT_"),
    ("wallet_verdicts", "ADD COLUMN lifetime_quality TEXT_"),
    ("wallet_verdicts", "ADD COLUMN recent_form TEXT_"),
    ("wallet_verdicts", "ADD COLUMN activity_state TEXT_"),
    # Sticky dormancy: the first / newest assessment that called the wallet
    # DORMANT, kept after the characteristic goes (see the schema comment).
    ("wallet_verdicts", "ADD COLUMN dormant_first_at INT_"),
    ("wallet_verdicts", "ADD COLUMN dormant_last_at INT_"),
    # The roster card's discovered section and win rate; see the schema.
    # NO DATA_BACKFILL for first_assessed_at: copying assessed_at would make
    # every wallet judged before this release read as newly discovered.
    ("wallet_verdicts", "ADD COLUMN first_assessed_at INT_"),
    ("wallet_verdicts", "ADD COLUMN win_rate_pct REAL_"),
    ("wallet_verdicts", "ADD COLUMN win_rate_90d_pct REAL_"),
    ("wallet_verdicts", "ADD COLUMN graded_90d INT_"),
    # The 14-day cold-form brake; NULL until the next assessment measures
    # it (the VERSION 4 wave re-judges every reachable wallet).
    ("wallet_verdicts", "ADD COLUMN cold_14d BOOL_"),
    ("wallet_verdicts", "ADD COLUMN form_14d_graded INT_"),
    ("wallet_verdicts", "ADD COLUMN form_14d_win_pct REAL_"),
    ("wallet_verdicts", "ADD COLUMN form_14d_realised_usd REAL_"),
    # A roster change's classification, stored when written (schema
    # comment). NO DATA_BACKFILL: NULL is "written before the column", and
    # `wallet_roster.legacy_quiet` reads those -- a guess written into old
    # rows would re-label an announced 💤.
    ("wallet_roster_events", "ADD COLUMN kind TEXT_"),
    # Permanent membership (owner, 2026-10-14): a member under the rule
    # keeps its row with a stored warning, and a manual change says who.
    # NO DATA_BACKFILL: NULL is "meets the rule" / "an automatic change".
    ("wallet_roster", "ADD COLUMN lapsed_at INT_"),
    ("wallet_roster", "ADD COLUMN lapsed_label TEXT_"),
    ("wallet_roster", "ADD COLUMN lapsed_why TEXT_"),
    ("wallet_roster_events", "ADD COLUMN actor TEXT_"),
    # What a stored warning's time IS, and the warning a manual removal
    # keeps for an add-back (the review: "since <today>" after an add-back
    # of a wallet under the rule for days). NULL basis = a pass found it.
    ("wallet_roster", "ADD COLUMN lapsed_basis TEXT_"),
    ("wallet_roster_manual", "ADD COLUMN lapsed_at INT_"),
    ("wallet_roster_manual", "ADD COLUMN lapsed_label TEXT_"),
    ("wallet_roster_manual", "ADD COLUMN lapsed_why TEXT_"),
    ("wallet_roster_manual", "ADD COLUMN lapsed_basis TEXT_"),
    # "New" on Good wallets until the owner opens the wallet (2026-10-27).
    # Seeded ONCE (DATA_BACKFILLS) for members older than the newest day.
    ("wallet_roster", "ADD COLUMN opened_at INT_"),

    # ---- metrics ---- entry quality per buy (section 14), persistence
    # (17), exit efficiency, and the aggregate's version; see the schema.
    ("buy_forward_returns", "ADD COLUMN entry_mcap_usd REAL_"),
    # +6h (2026-10-25): NULL on rows measured before it, never backfilled
    # (their samples may be pruned; a median over fewer is said by its n).
    ("buy_forward_returns", "ADD COLUMN ret_6h_pct REAL_"),
    ("tracked_entry_outcomes", "ADD COLUMN horizons JSON_"),
    ("buy_forward_returns", "ADD COLUMN entry_liq_usd REAL_"),
    ("buy_forward_returns", "ADD COLUMN entry_market_basis TEXT_"),
    ("buy_forward_returns", "ADD COLUMN token_age_sec INT_"),
    ("buy_forward_returns", "ADD COLUMN age_basis TEXT_"),
    ("buy_forward_returns", "ADD COLUMN entry_timing TEXT_"),
    ("buy_forward_returns", "ADD COLUMN timing_basis TEXT_"),
    ("buy_forward_returns", "ADD COLUMN persistence REAL_"),
    ("buy_forward_returns", "ADD COLUMN exit_efficiency REAL_"),
    ("wallet_forward_stats", "ADD COLUMN version INT_"),

    # Every discovery source a wallet came through, beside the first one
    # (discovery effectiveness's any-sighting view); see the schema comment.
    ("wallet_classes", "ADD COLUMN sources JSON_"),

    # The reply thread of a routed card (schema comment on ops_deliveries).
    ("ops_deliveries", "ADD COLUMN thread TEXT_"),
    ("ops_deliveries", "ADD COLUMN actor TEXT_"),

    # A top trader's rank P&L beside its realised (the 2026-10-10 report):
    # the open bag at the walk's price, the total, and its basis. NULL on
    # every older play, which was ranked by realised alone.
    ("wallet_plays", "ADD COLUMN unrealised_usd REAL_"),
    ("wallet_plays", "ADD COLUMN total_usd REAL_"),
    ("wallet_plays", "ADD COLUMN pnl_basis TEXT_"),

    # The earliest pool's created time for the candle-filled Entry timing
    # (schema comment on token_candle_state), on a store that made the
    # table before the column.
    ("token_candle_state", "ADD COLUMN first_pool_ts INT_"),

    # The pool a queued top-traders ask was decided at (30, or 100 above a
    # verified $50M cap; schema comment on top_traders_requests).
    ("top_traders_requests", "ADD COLUMN pool JSON_"),
    # A "Read the full history" ask (schema comment on top_traders_requests).
    ("top_traders_requests", "ADD COLUMN depth TEXT_"),

    # A re-scan row's job, its outcome code, its bounded retry and what it
    # found (schema comment on discovery_jobs). NULL on every older row: a
    # row queued before jobs belongs to none, and an outcome nobody
    # classified is unknown, never COMPLETE.
    ("discovery_queue", "ADD COLUMN job_id INT_"),
    ("discovery_queue", "ADD COLUMN outcome TEXT_"),
    ("discovery_queue", "ADD COLUMN retryable INT_"),
    ("discovery_queue", "ADD COLUMN attempts INT_"),
    ("discovery_queue", "ADD COLUMN next_at INT_"),
    ("discovery_queue", "ADD COLUMN holders INT_"),
    ("discovery_queue", "ADD COLUMN holders_read INT_"),
    # When Retry last resumed a job (schema comment on discovery_jobs).
    ("discovery_jobs", "ADD COLUMN resumed_at INT_"),
    # BULK SCAN (owner, 2026-10-17: paste any number of contracts, scanned
    # one by one): the scan mode a row runs in (NULL = both, every row
    # queued before), a job's mode, and its `meta` -- where it was asked
    # from and the Telegram status message to report into.
    ("discovery_queue", "ADD COLUMN mode TEXT_"),
    ("discovery_jobs", "ADD COLUMN mode TEXT_"),
    ("discovery_jobs", "ADD COLUMN meta JSON_"),
    # The checkup's own unread stretches (schema comment on wallet_checkups);
    # for a store created before the column was in the table.
    ("wallet_checkups", "ADD COLUMN stretches JSON_"),
    # A busy pair's rebuild left to the worker (schema comment on positions).
    ("positions", "ADD COLUMN rebuild_due INT_"),
    # Why a first buy's dormancy check could not judge it (`assess`'s
    # thin_history words), so its top-up keeps the WHO the first card kept
    # (owner, 2026-10-21: dormant wallets "handled with care"). A NULL
    # ratio beside a re_entry says the few-gaps branch; only this says the
    # span branch (under a week visible), which stores a ratio.
    ("alert_intel", "ADD COLUMN dormancy_thin TEXT_"),
]



# ---------------------------------------------------------------------------
# ONE-TIME BACKFILLS, for the half of a column migration that nobody had a
# place to put.
#
# A hundred-odd entries in COLUMN_MIGRATIONS above each added a NULL column,
# and every reader of one then had to decide what NULL means. Usually "we
# never measured it", which is right. But sometimes the value IS derivable
# from rows already stored, and then NULL is not a fact -- it is work nobody
# had anywhere to do, so the reader kept a slow fallback forever and the
# column never paid for itself.
#
# Each entry is (key, SQL). The key is stamped in `schema_meta` when the
# statement succeeds, so it runs ONCE per store and a restart is free. Keep
# them ADDITIVE in the same sense as everything else here: an UPDATE that
# fills a column from columns in the same row is fine; one that could
# overwrite a measurement is not, which is why every one of these carries
# `WHERE <col> IS NULL`.
DATA_BACKFILLS: list[tuple[str, str]] = [
    # `opened_at` on wallet_roster: nobody knows which members the owner
    # already opened before the column, and 56 "new" rows would be no
    # signal at all. Members that joined more than a day before the newest
    # one count as seen; the newest day's stay new. Relative to the roster's
    # own newest row, not the clock: portable, and a store restored from a
    # backup keeps its last day new.
    ("roster_opened_seed_v1",
     "UPDATE wallet_roster SET opened_at = entered_at WHERE opened_at IS "
     "NULL AND entered_at < (SELECT MAX(entered_at) - 86400 FROM "
     "wallet_roster)"),
    # `is_fresh` on wallet_observations. The `fresh` ranking tested
    # `alert_type LIKE '%fresh%' OR labels LIKE '%fresh%'` -- a
    # leading-wildcard over a JSON blob, which no index can answer, on a
    # table that only grows. The flag is computed at write time now
    # (`data/registry.observe`); this fills the rows written before it.
    # `recommended` on wallets. Lifted out of `discovery_detail`, which is
    # JSON and so could only ever be tested in Python -- see the column
    # migration.
    #
    # CAST(... AS TEXT) IS NOT DECORATION. A `JSON_` column is TEXT on
    # SQLite and JSONB on Postgres, and `jsonb LIKE '...'` is not a slow
    # query there, it is `operator does not exist: jsonb ~~ unknown`. Caught
    # before this shipped by checking the type token rather than by running
    # it on SQLite and assuming. The cast is valid on both.
    #
    # LIKE rather than a JSON extraction because the two backends spell
    # extraction differently and this file has to produce one statement.
    # Two spacings because SQLite stores what `engine.encode` wrote
    # (`"recommended":true`) and Postgres stores jsonb's canonical form
    # (`"recommended": true`). A row matching neither keeps its NULL and is
    # rescored by the worker, which is the honest outcome.
    ("backfill_wallets_recommended",
     "UPDATE wallets SET recommended = CASE WHEN "
     "CAST(discovery_detail AS TEXT) LIKE '%\"recommended\": true%' "
     "OR CAST(discovery_detail AS TEXT) LIKE '%\"recommended\":true%' "
     "THEN 1 ELSE 0 END "
     "WHERE recommended IS NULL AND discovery_detail IS NOT NULL"),
    #
    # `labels` is cast for the same reason: JSONB on Postgres, and
    # COALESCE(jsonb, '') does not typecheck there either.
    ("backfill_obs_is_fresh",
     "UPDATE wallet_observations SET is_fresh = CASE WHEN "
     "LOWER(COALESCE(alert_type,'')) LIKE '%fresh%' "
     "OR LOWER(COALESCE(CAST(labels AS TEXT),'')) LIKE '%fresh%' "
     "THEN 1 ELSE 0 END WHERE is_fresh IS NULL"),
    #
    # Sticky dormancy for verdicts stored before the columns existed: a row
    # whose CURRENT characteristics say DORMANT was dormant at `assessed_at`.
    # A wallet that already traded out of it before this ran is not
    # recoverable from this table (other sources in `registry.known_dormant`
    # may still hold it). Cast for JSONB, as above.
    ("backfill_verdict_dormant_marks",
     "UPDATE wallet_verdicts SET dormant_first_at = assessed_at, "
     "dormant_last_at = assessed_at WHERE dormant_first_at IS NULL "
     "AND CAST(characteristics AS TEXT) LIKE '%\"DORMANT\"%'"),
]


def migrate(verbose: bool = False) -> dict:
    """Create everything missing. Returns what it did, for /health and tests."""
    done = {"backend": engine.backend(), "tables": 0, "indexes": 0,
            "columns": 0, "errors": []}
    if engine.connect() is None:
        done["errors"].append("store unavailable")
        return done

    for name, sql in schema.TABLES.items():
        try:
            engine.execute(engine.ddl(sql), write=True)
            done["tables"] += 1
        except Exception as e:
            done["errors"].append(f"{name}: {type(e).__name__}: {redact(e)[:120]}")
            if verbose:
                print("[migrate]", name, e)

    for table, clause in COLUMN_MIGRATIONS:
        try:
            engine.execute(engine.ddl(f"ALTER TABLE {table} {clause}"), write=True)
            done["columns"] += 1
        except Exception:
            pass            # already there; both backends say so differently

    # Indexes AFTER the columns they may name. Running them first meant an
    # index over a newly added column failed on the release that introduced
    # it, then appeared on the next restart -- so the deploy that most needed
    # the index was the one deploy without it, and the error was in a list
    # nobody reads.

    # BEFORE the indexes: the NULL-safe transfer key (`schema.INDEXES`,
    # `ux_transfers_nullsafe`) cannot be built over the duplicates it
    # forbids.
    #
    # ONCE: with the index built nothing can be duplicated again, and the
    # GROUP BY over 1.6M transfer rows held the store lock 95 s on EVERY
    # boot (the store-lock record, 2026-10-25: "website loading is very
    # slow" -- every deploy froze the site for minutes).
    try:
        done["transfers_deduped"] = (
            0 if _index_exists("ux_transfers_nullsafe")
            else dedupe_token_transfers())
    except Exception as e:                                   # noqa: BLE001
        done["errors"].append(
            f"dedupe transfers: {type(e).__name__}: {redact(e)[:120]}")

    for sql in schema.INDEXES:
        try:
            engine.execute(sql, write=True)
            done["indexes"] += 1
        except Exception as e:
            done["errors"].append(f"index: {type(e).__name__}: {redact(e)[:120]}")

    # AFTER the indexes, because a backfill scans the table it fills and
    # the index it will be read through should exist before that scan does.
    done["backfills"] = 0
    for key, sql in DATA_BACKFILLS:
        if _stamped(key):
            continue
        try:
            engine.execute(sql, write=True)
            _stamp(key, str(engine.now()))
            done["backfills"] += 1
        except Exception as e:
            # NOT stamped on failure, so the next boot tries again. A
            # backfill that silently gave up once would leave the column
            # half-filled and the reader with no way to tell.
            done["errors"].append(
                f"backfill {key}: {type(e).__name__}: {redact(e)[:120]}")

    # STATISTICS, LAST, because the indexes above are what it measures.
    #
    # Nothing ever ran ANALYZE, so a 5.4 GB file had no `sqlite_stat1` and
    # every one of 181 indexes was planned on fixed heuristic guesses. The
    # cost was measured, not assumed: the wallet page's transfer read is
    # 188ms without statistics and 0.09ms with them, because the planner
    # will only take the MULTI-INDEX OR path once it knows an address is
    # selective. 2,000x, from a table it had never looked at.
    #
    # `analysis_limit` IS NOT OPTIONAL. Unbounded, ANALYZE reads all 181
    # index b-trees to the end while holding the one connection's lock --
    # on this file that is an outage. Bounded, it samples ~400 entries per
    # index, so the cost is the number of indexes rather than the number of
    # rows. The PRAGMA is SQLite-only; `ANALYZE` alone is valid on both.
    #
    # NOT EVERY BOOT. Even bounded it held the lock 135 s at boot on the
    # 6 GB file (the store-lock record, 2026-10-25), so each deploy was
    # minutes of a frozen site. Statistics barely move in a week: it runs
    # when a release changed the schema (new indexes want theirs), when it
    # never ran, or once ANALYZE_EVERY_S has passed.
    try:
        if not _analyze_due():
            done["analyzed"] = "not due"
        else:
            if engine.backend() != "postgres":
                engine.execute("PRAGMA analysis_limit=400", write=True)
            engine.execute("ANALYZE", write=True)
            _stamp("analyzed_at", str(engine.now()))
            _stamp("analyzed_version", str(schema.SCHEMA_VERSION))
            done["analyzed"] = True
    except Exception as e:                                   # noqa: BLE001
        # A store too full to write statistics still serves reads, and the
        # bot still alerts. Persistence is a side effect of alerting, never
        # a precondition for it.
        done["analyzed"] = False
        done["errors"].append(f"analyze: {type(e).__name__}: {redact(e)[:120]}")

    _stamp("schema_version", str(schema.SCHEMA_VERSION))
    _stamp("last_migration", str(engine.now()))
    return done


#: Every column a duplicate may carry that its keeper lacks (the base row
#: from `record_transfer`, the classification from `record_flow`).
_TRANSFER_FILL = ("amount", "amount_ui", "ts", "kind", "tx_type", "source",
                  "signer", "usd", "note", "confidence", "recipients")
_DEDUPE_GROUPS_MAX = 20_000


def dedupe_token_transfers() -> int:
    """Fold the token-transfer rows a NULL let past the unique key (the Oct
    15 open item, "67 duplicate token-transfer rows"; 203 extra rows in 162
    groups by 2026-10-25). `from_address` / `to_address` are nullable and in
    the table's UNIQUE key, and NULLs are distinct in a unique key on both
    backends (`ops.md`), so `ON CONFLICT` never fired for a transfer with an
    unknown counterparty and every re-delivery inserted again.

    Each group (the key with NULL read as '') keeps its EARLIEST row; a NULL
    column on it is filled from the later copies (oldest first -- the
    classification may have arrived on the second write), then the copies
    are deleted. Idempotent: a store with no duplicates reads one GROUP BY
    and changes nothing. Returns the rows removed. The NULL-safe unique
    index that keeps it at zero is built right after (`ux_transfers_nullsafe`).
    """
    groups = engine.query(
        "SELECT chain, tx_hash, log_index, token, COALESCE(from_address,'') AS f, "
        "COALESCE(to_address,'') AS t, MIN(id) AS keep FROM token_transfers "
        "WHERE from_address IS NULL OR to_address IS NULL "
        "GROUP BY chain, tx_hash, log_index, token, COALESCE(from_address,''), "
        "COALESCE(to_address,'') HAVING COUNT(*) > 1 LIMIT ?",
        (_DEDUPE_GROUPS_MAX,)) or []
    removed = 0
    cols = ",".join(_TRANSFER_FILL)
    for g in groups:
        rows = engine.query(
            f"SELECT id,{cols} FROM token_transfers WHERE chain=? AND tx_hash=? "
            "AND log_index=? AND token=? AND COALESCE(from_address,'')=? "
            "AND COALESCE(to_address,'')=? ORDER BY id",
            (g["chain"], g["tx_hash"], g["log_index"], g["token"], g["f"],
             g["t"])) or []
        if len(rows) < 2:
            continue
        keep, rest = rows[0], rows[1:]
        fill = {}
        for c in _TRANSFER_FILL:
            if keep.get(c) is None:
                got = next((r[c] for r in rest if r.get(c) is not None), None)
                if got is not None:
                    fill[c] = got
        if fill:
            engine.execute(
                "UPDATE token_transfers SET "
                + ",".join(f"{c}=?" for c in fill) + " WHERE id=?",
                (*fill.values(), keep["id"]), write=True)
        ids = [r["id"] for r in rest]
        removed += engine.affected(
            "DELETE FROM token_transfers WHERE id IN ("
            + ",".join("?" for _ in ids) + ")", tuple(ids)) or 0
    return removed


#: How often the boot may re-run ANALYZE when the schema has not changed.
ANALYZE_EVERY_S = 7 * 86400


def _analyze_due() -> bool:
    """ANALYZE is due when it never ran, the schema version moved since it
    last ran, or it is older than ANALYZE_EVERY_S."""
    at = engine.one("SELECT value FROM schema_meta WHERE key='analyzed_at'")
    ver = engine.one("SELECT value FROM schema_meta WHERE key='analyzed_version'")
    if not (at and at.get("value")):
        return True
    if str((ver or {}).get("value")) != str(schema.SCHEMA_VERSION):
        return True
    try:
        return engine.now() - int(float(at["value"])) >= ANALYZE_EVERY_S
    except (TypeError, ValueError):
        return True


def _index_exists(name: str) -> bool:
    """Whether the store already has this index (either backend)."""
    if engine.backend() == "postgres":
        row = engine.one("SELECT 1 AS x FROM pg_indexes WHERE indexname=?",
                         (name,))
    else:
        row = engine.one("SELECT 1 AS x FROM sqlite_master WHERE type='index' "
                         "AND name=?", (name,))
    return bool(row)


def _stamped(key: str) -> bool:
    """Whether this one-time step has already run on this store."""
    row = engine.one("SELECT value FROM schema_meta WHERE key=?", (key,))
    return bool(row and row.get("value"))


def _stamp(key: str, value: str) -> None:
    engine.execute(
        "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at",
        (key, value, engine.now()), write=True)


def sync_chains() -> int:
    """Mirror audit/chains.py into the chains table.

    chains.py stays authoritative -- it is what the adapters read, and a row in
    a database cannot grow a `quotes` dict or an RPC client. This copy exists so
    a dashboard can join on chain and so the capability set a decision was made
    under is recorded rather than inferred later from whatever the code says by
    then.
    """
    from audit import chains as ch
    n = 0
    for c in ch.ALL:
        caps = getattr(c, "capabilities", None)
        engine.execute(
            "INSERT INTO chains(key,name,family,native,chain_id,capabilities,"
            "enabled,updated_at) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET name=excluded.name, "
            "family=excluded.family, native=excluded.native, "
            "chain_id=excluded.chain_id, capabilities=excluded.capabilities, "
            "enabled=excluded.enabled, updated_at=excluded.updated_at",
            (c.key, c.name, c.family, c.native, c.chain_id,
             engine.encode(sorted(caps) if caps else []),
             1, engine.now()), write=True)
        n += 1
    return n


# ------------------------------------------------- the legacy import ------

def legacy_path() -> str:
    import config
    return str(getattr(config, "DB_PATH", ""))


def import_legacy(path: str | None = None, limit: int = 200_000) -> dict:
    """Copy what db.py's SQLite file already knows into the new store.

    Read-only, one direction, and safe to run repeatedly: every insert is an
    upsert on a natural key, so a second run writes nothing new.

    What can honestly be carried across, and what cannot:

      events      -> trades      A Solana buy or sell with a wallet, a mint, a
                                 signature and a SOL size. It becomes a trade
                                 with chain 'solana'. `sol` is a SOL amount and
                                 NOT dollars, so usd is left NULL rather than
                                 guessed -- there is no historical SOL price in
                                 that table and inventing one would poison
                                 every P&L computed from it afterwards.
      first_seen  -> tokens      Mint plus when it was first seen.
      alerts      -> alerts      Only mint, kind, ts and a wallet count exist,
                                 so trigger_price, mcap and liquidity stay
                                 NULL. That is the honest shape: those alerts
                                 were never measured and back-filling a price
                                 from today would read as a measurement.

    followups and seen are deliberately not imported. followups is live
    scheduling state the running bot still owns, and seen is dedup scratch.
    """
    src = path or legacy_path()
    # Counts are rows OFFERED to the store, not rows newly created: every
    # insert is an upsert, so a second run offers the same rows and creates
    # none. `alerts` is the exception and is counted exactly, because it has
    # to be de-duplicated by hand.
    out = {"path": src, "trades": 0, "tokens": 0, "alerts": 0, "skipped": []}
    if not src or not os.path.exists(src):
        out["skipped"].append("no legacy database at that path")
        return out
    if engine.connect() is None:
        out["skipped"].append("store unavailable")
        return out

    try:
        # Opened read-only through a URI so a bug here cannot write to the file
        # the live bot is using.
        old = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=10)
        old.row_factory = sqlite3.Row
    except Exception as e:
        out["skipped"].append(f"could not open: {type(e).__name__}")
        return out

    try:
        out["tokens"] = _copy_first_seen(old, limit)
        out["trades"] = _copy_events(old, limit)
        out["alerts"] = _copy_alerts(old, limit)
    finally:
        old.close()
    return out


def _legacy_chain(mint) -> str | None:
    """The chain a legacy row is imported under, or None to leave it out.

    db.py's tables carry no chain: they were the Solana webhook's. A base58
    mint is Solana; an 0x one has no reading anywhere in that file, and
    importing it as "solana" -- what every insert here did -- is the CUBE
    duplicate made by hand. `chain_for(..., guess=False)` refuses to guess.
    """
    from audit.chains import chain_for
    return chain_for(mint, guess=False)


def _tables(old) -> set:
    return {r[0] for r in old.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def _copy_first_seen(old, limit: int) -> int:
    if "first_seen" not in _tables(old):
        return 0
    rows = old.execute("SELECT mint, ts FROM first_seen LIMIT ?",
                       (limit,)).fetchall()
    n = 0
    for r in rows:
        chain = _legacy_chain(r["mint"])
        if not chain:
            continue
        # DO NOTHING rather than taking the earlier of the two timestamps.
        #
        # The obvious version of that reaches for a scalar minimum, and the two
        # backends spell it differently -- SQLite's MIN() is scalar with two
        # arguments, Postgres wants LEAST and treats MIN as an aggregate, so
        # the "portable" statement is a runtime error on one of them. It is
        # also unnecessary: first_seen in the legacy table is already the
        # earliest sighting of that mint, so an existing row is either the same
        # value or one this import has no better answer than.
        if engine.execute(
                "INSERT INTO tokens(chain,address,first_seen,last_seen) "
                "VALUES(?,?,?,?) ON CONFLICT (chain,address) DO NOTHING",
                (chain, r["mint"], int(r["ts"] or 0), int(r["ts"] or 0)),
                write=True):
            n += 1
    return n


def _copy_events(old, limit: int) -> int:
    if "events" not in _tables(old):
        return 0
    cols = {c[1] for c in old.execute("PRAGMA table_info(events)").fetchall()}
    qty = "qty" if "qty" in cols else "0 AS qty"
    venue = "venue" if "venue" in cols else "NULL AS venue"
    rows = old.execute(
        f"SELECT sig, wallet, mint, side, sol, ts, {qty}, {venue} "
        f"FROM events ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
    n = 0
    for r in rows:
        chain = _legacy_chain(r["mint"])
        if not chain:
            continue
        ok = engine.execute(
            "INSERT INTO trades(chain,tx_hash,wallet,token,side,qty,usd,"
            "price_usd,quote_symbol,ts,venue,source) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,tx_hash,wallet,token,side) DO NOTHING",
            (chain, r["sig"], r["wallet"], r["mint"], r["side"],
             float(r["qty"] or 0) or None,
             None,          # see the docstring: sol is not dollars
             None, "SOL", int(r["ts"] or 0), r["venue"], "legacy"),
            write=True)
        n += 1 if ok else 0
    return n


def _copy_alerts(old, limit: int) -> int:
    if "alerts" not in _tables(old):
        return 0
    rows = old.execute("SELECT mint, kind, ts, wallets FROM alerts "
                       "ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
    n = 0
    for r in rows:
        chain = _legacy_chain(r["mint"])
        if not chain:
            continue
        # Natural-keyed by hand, because the legacy table has no id and no
        # unique constraint: the same mint and kind at the same second is the
        # same alert, and re-running the import must not duplicate it.
        seen = engine.one(
            "SELECT id FROM alerts WHERE chain=? AND token=? AND alert_type=? "
            "AND triggered_at=?", (chain, r["mint"], r["kind"], int(r["ts"] or 0)))
        if seen:
            continue
        engine.execute(
            "INSERT INTO alerts(chain,token,alert_type,triggered_at,"
            "wallets_involved,payload) VALUES(?,?,?,?,?,?)",
            (chain, r["mint"], r["kind"], int(r["ts"] or 0),
             int(r["wallets"] or 0), engine.encode({"imported": "legacy"})),
            write=True)
        n += 1
    return n


def setup(verbose: bool = False) -> dict:
    """What app.py calls on boot: migrate, mirror the chains, report."""
    t0 = time.time()
    out = migrate(verbose=verbose)
    try:
        out["chains"] = sync_chains()
    except Exception as e:
        out["errors"].append(f"chains: {type(e).__name__}")
    out["ms"] = int((time.time() - t0) * 1000)
    return out

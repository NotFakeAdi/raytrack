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
    # March" had no stored answer and `cutoff.py` refuses the table outright.
    ("cluster_members", "ADD COLUMN observed_at INT_"),
    ("funding_edges", "ADD COLUMN dst_is_service BOOL_"),
    ("funding_edges", "ADD COLUMN flags_at INT_"),
    ("deployments", "ADD COLUMN status TEXT_"),
    ("deployments", "ADD COLUMN priority REAL_"),
    ("deployments", "ADD COLUMN priority_why JSON_"),
    ("deployments", "ADD COLUMN attempts INT_"),
    ("deployments", "ADD COLUMN last_attempt INT_"),
    ("deployments", "ADD COLUMN last_error TEXT_"),
    # SS4: the roles a single "deployer" was collapsing. `deployer` stays as
    # the ECONOMIC actor -- the one the card names -- and these record what it
    # was derived from, so a factory launch can say both things at once.
    ("deployments", "ADD COLUMN initiator TEXT_"),
    ("deployments", "ADD COLUMN creator TEXT_"),
    ("deployments", "ADD COLUMN creator_source TEXT_"),
    ("deployments", "ADD COLUMN deployer_role TEXT_"),
    # Which feed saw it first, kept even when a second feed later updates the
    # row -- SS38 wants one canonical record, and "we found this before it had
    # a pool" is the fact that record would otherwise lose.
    ("deployments", "ADD COLUMN first_source TEXT_"),
    ("deployments", "ADD COLUMN sources JSON_"),
    # v13: what the scorer concluded, for candidates that did NOT alert.
    #
    # `deploy_diag` replayed the verdict out of `deployment_alerts`, and that
    # table has a row only for a deployment somebody was sent. So for every
    # candidate the diagnostic exists to explain, `score` and `trigger` came
    # back NULL and the answer was always INSUFFICIENT_EVIDENCE -- the tool
    # built to say why nothing alerted could not see the reason. Stamped here
    # at enrichment time instead, for every enriched row.
    ("deployments", "ADD COLUMN disposition TEXT_"),
    ("deployments", "ADD COLUMN disposition_why TEXT_"),
    ("deployments", "ADD COLUMN score REAL_"),
    ("deployments", "ADD COLUMN score_band TEXT_"),
    ("deployments", "ADD COLUMN trigger_name TEXT_"),
    ("deployments", "ADD COLUMN deployer_worth REAL_"),
    ("deployments", "ADD COLUMN funding_usd REAL_"),
    ("deployments", "ADD COLUMN dormancy_days REAL_"),
    ("deployments", "ADD COLUMN assessed_at INT_"),
    # v16: the token validation and risk result, stored beside the assessment
    # rather than folded into it. A deployment whose alert is BLOCKED still
    # keeps all of this -- the intelligence record and the actionable alert
    # are separate products, and only the second one is gated.
    ("deployments", "ADD COLUMN validation JSON_"),
    ("deployments", "ADD COLUMN risk_level TEXT_"),
    ("deployments", "ADD COLUMN risk_flags JSON_"),
    ("deployments", "ADD COLUMN tradeability TEXT_"),
    ("deployments", "ADD COLUMN funnel_stage TEXT_"),
    ("deployments", "ADD COLUMN funnel_detail TEXT_"),
    # The per-chat risk policy. Its own column so a chat that never opens the
    # new menu keeps the conservative defaults rather than a NULL that reads
    # as "allow everything".
    ("deployintel_settings", "ADD COLUMN risk JSON_"),
    # v18: §5. What RayTrack is telling you to DO -- separate from status,
    # tradeability and risk, because "SIGNAL 98 · TRADEABLE: not checked" was
    # accurate in every field and still told an operator nothing.
    ("deployments", "ADD COLUMN actionability TEXT_"),
    ("deployments", "ADD COLUMN actionability_code TEXT_"),
    ("deployments", "ADD COLUMN actionability_why TEXT_"),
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
    # A2: facts the SOURCE already had, which enrichment must never have to
    # rediscover. `deploy_block` was captured by the mint scan and thrown
    # away on the way to the table -- so a candidate whose log window had
    # closed had no block to fall back on either. `mint_to` and `mint_logs`
    # are free from the log itself: the recipient of the first mint, and how
    # many times this contract minted in the detection window, which is the
    # only cheap signal separating a launch from an established token.
    ("deployments", "ADD COLUMN deploy_block INT_"),
    ("deployments", "ADD COLUMN mint_to TEXT_"),
    ("deployments", "ADD COLUMN mint_logs INT_"),
    # How many distinct transactions and blocks those mints came from. The
    # free refutation: a creation happens in one transaction.
    ("deployments", "ADD COLUMN mint_txs INT_"),
    ("deployments", "ADD COLUMN mint_blocks INT_"),
    # A5/A6: why the deployer is or is not known, as a state, plus when the
    # chain stops being able to answer.
    ("deployments", "ADD COLUMN resolution TEXT_"),
    ("deployments", "ADD COLUMN resolution_detail TEXT_"),
    ("deployments", "ADD COLUMN resolve_by INT_"),
    # §A2/§A3. How many DISTINCT scan windows this contract has minted in.
    # The free discriminator: launching is something a token does once,
    # minting is something an established token does forever, so a second
    # sighting is proof the first was not a creation -- and it costs a
    # counter rather than a provider call.
    ("deployments", "ADD COLUMN mint_windows INT_"),
    ("deployments", "ADD COLUMN first_mint_tx TEXT_"),
    ("deployments", "ADD COLUMN first_mint_block INT_"),
    ("deployments", "ADD COLUMN first_mint_at INT_"),
    # §A4: what we can actually say about creation, as a state.
    ("deployments", "ADD COLUMN creation_state TEXT_"),
    ("deployments", "ADD COLUMN creation_tx TEXT_"),
    # Which launch platform, and on what evidence. Four columns rather than
    # one, because "pump.fun" and "pump.fun, because the creation transaction
    # ran their program" are different claims and a card that cannot tell
    # them apart is guessing out loud. `protocol` is NULL when nothing
    # established it -- never a guess from the token's name (§3).
    ("deployintel_settings", "ADD COLUMN protocols JSON_"),
    ("deployments", "ADD COLUMN protocol TEXT_"),
    ("deployments", "ADD COLUMN protocol_confidence TEXT_"),
    ("deployments", "ADD COLUMN protocol_method TEXT_"),
    ("deployments", "ADD COLUMN protocol_evidence TEXT_"),
    # §C2: two facts detection already had and threw away. The pool's venue
    # comes free on every GeckoTerminal row; the provider's launchpad label
    # is what the claim-time batch read returns. Stored RAW, so a label no
    # registry entry recognises survives as evidence and can be counted --
    # the count is how an unrecognised platform stops being invisible.
    ("deployments", "ADD COLUMN venue TEXT_"),
    ("deployments", "ADD COLUMN launchpad_label TEXT_"),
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
    # v22: the pinned notification message. A daily report pins itself so
    # every member is notified -- Telegram has no API to list non-admin
    # members, so a pin is the only mechanism that reaches all of them --
    # and the id is kept so the next day can unpin the last one.
    ("daily_reports", "ADD COLUMN pinned_message_id INT_"),
    # v37: the model lifecycle hangs off `learning_models` rather than off a
    # second registry table. Every one of these is NULL on the rows Phase 4
    # wrote, and NULL means "fitted before there was a lifecycle" -- it is
    # never backfilled, because a dataset id invented for a model that was
    # fitted from a live query would be a lineage that reads as real.
    ("learning_models", "ADD COLUMN dataset_id INT_"),
    ("learning_models", "ADD COLUMN stage TEXT_"),
    ("learning_models", "ADD COLUMN seed INT_"),
    ("learning_models", "ADD COLUMN algorithm TEXT_"),
    ("learning_models", "ADD COLUMN hyperparams JSON_"),
    ("learning_models", "ADD COLUMN rows_hash TEXT_"),
    ("learning_models", "ADD COLUMN definition_hash TEXT_"),
    ("learning_models", "ADD COLUMN code_version TEXT_"),
    ("learning_models", "ADD COLUMN baseline_key TEXT_"),
    ("learning_models", "ADD COLUMN parent_model_key TEXT_"),
    ("learning_models", "ADD COLUMN entity_holdout_n INT_"),
    ("learning_models", "ADD COLUMN combined_holdout_n INT_"),
    ("learning_models", "ADD COLUMN nansen_state TEXT_"),
    ("learning_models", "ADD COLUMN promoted_at INT_"),
    ("learning_models", "ADD COLUMN promoted_by TEXT_"),
    ("learning_models", "ADD COLUMN retired_at INT_"),
    ("learning_models", "ADD COLUMN drift_state TEXT_"),
    # v38: whether a prediction was made on a row the model was fitted on.
    #
    # NULL on every existing row and never treated as OOS. That is the whole
    # migration: a prediction written before this column existed cannot be
    # shown to be out of sample, so it is not, and the gate that reads
    # `oos_state = 'OOS'` can never be satisfied by one. Nothing is deleted
    # and nothing is rewritten -- `candidates.label_predictions` fills them
    # in going forward, and until it has run the answer is the safe one.
    ("learning_predictions", "ADD COLUMN oos_state TEXT_"),
    # The lineage the gate checks against. `model_id` alone cannot say which
    # dataset a prediction belongs to once a model has been refitted.
    ("learning_predictions", "ADD COLUMN dataset_id INT_"),
    ("learning_predictions", "ADD COLUMN training_cutoff INT_"),
    # How a candidate reached the radar. Existing rows were all swept,
    # which is exactly what the default says, so the backfill is free.
    ("radar_candidates", "ADD COLUMN source TEXT_ NOT NULL DEFAULT 'SWEEP'"),
    # Two bounds the free universe can now answer. Nullable, so every
    # preset that already exists keeps meaning exactly what it meant.
    ("radar_presets", "ADD COLUMN max_holders INT_"),
    ("radar_presets", "ADD COLUMN dev_sold BOOL_"),
    # The activity bounds. Nullable, so every preset that already
    # exists keeps meaning exactly what it meant.
    ("radar_presets", "ADD COLUMN min_tx INT_"),
    ("radar_presets", "ADD COLUMN max_tx INT_"),
    ("radar_presets", "ADD COLUMN min_buys INT_"),
    ("radar_presets", "ADD COLUMN max_buys INT_"),
    ("radar_presets", "ADD COLUMN min_sells INT_"),
    ("radar_presets", "ADD COLUMN max_sells INT_"),
    ("radar_presets", "ADD COLUMN min_buy_ratio REAL_"),
    ("radar_presets", "ADD COLUMN min_unique_buyers INT_"),
    ("radar_presets", "ADD COLUMN max_unique_buyers INT_"),
    ("radar_presets", "ADD COLUMN min_tracked_buyers INT_"),
    ("radar_presets", "ADD COLUMN max_dev_pct REAL_"),
    # The sweep's keyset over the thirty-day window; see the schema
    # comment. Without it the sweep re-read the newest 200 for ever.
    ("radar_presets", "ADD COLUMN dex_paid BOOL_"),
    ("dex_pools", "ADD COLUMN buys_24h INT_"),
    ("dex_pools", "ADD COLUMN sells_24h INT_"),
    ("dex_pools", "ADD COLUMN buyers_24h INT_"),
    ("dex_pools", "ADD COLUMN market_at INT_"),
    ("radar_candidates", "ADD COLUMN evaluated_at INT_"),
    ("radar_candidates", "ADD COLUMN watch_opened_at INT_"),
    ("radar_presets", "ADD COLUMN cursor_ts INT_"),
    ("radar_presets", "ADD COLUMN cursor_id INT_"),
    # Already in the feed's own response; see the schema comment.
    ("deployments", "ADD COLUMN vol24h_usd REAL_"),
    ("deployments", "ADD COLUMN change24h_pct REAL_"),
    ("radar_presets", "ADD COLUMN max_volume REAL_"),
    ("radar_presets", "ADD COLUMN min_change_24h REAL_"),
    ("radar_presets", "ADD COLUMN max_change_24h REAL_"),
    # market_cap or fdv; see the schema comment.
    ("token_performance_snapshots", "ADD COLUMN measure TEXT_"),
    ("radar_presets", "ADD COLUMN min_dev_pct REAL_"),
    ("radar_presets", "ADD COLUMN hide_risky BOOL_"),
    # The Socials tab had no controls and one apology. These are what it
    # takes to give it three. `socials_at` is the one that matters: it is
    # how a reader tells "no X account" from "never read", which NULL in
    # the three URL columns cannot do on its own.
    ("deployments", "ADD COLUMN website TEXT_"),
    ("deployments", "ADD COLUMN twitter TEXT_"),
    ("deployments", "ADD COLUMN telegram TEXT_"),
    ("deployments", "ADD COLUMN socials_at INT_"),
    ("radar_presets", "ADD COLUMN has_twitter BOOL_"),
    ("radar_presets", "ADD COLUMN has_telegram BOOL_"),
    ("radar_presets", "ADD COLUMN has_website BOOL_"),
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
    try:
        if engine.backend() != "postgres":
            engine.execute("PRAGMA analysis_limit=400", write=True)
        engine.execute("ANALYZE", write=True)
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
                ("solana", r["mint"], int(r["ts"] or 0), int(r["ts"] or 0)),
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
        ok = engine.execute(
            "INSERT INTO trades(chain,tx_hash,wallet,token,side,qty,usd,"
            "price_usd,quote_symbol,ts,venue,source) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,tx_hash,wallet,token,side) DO NOTHING",
            ("solana", r["sig"], r["wallet"], r["mint"], r["side"],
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
        # Natural-keyed by hand, because the legacy table has no id and no
        # unique constraint: the same mint and kind at the same second is the
        # same alert, and re-running the import must not duplicate it.
        seen = engine.one(
            "SELECT id FROM alerts WHERE chain=? AND token=? AND alert_type=? "
            "AND triggered_at=?", ("solana", r["mint"], r["kind"], int(r["ts"] or 0)))
        if seen:
            continue
        engine.execute(
            "INSERT INTO alerts(chain,token,alert_type,triggered_at,"
            "wallets_involved,payload) VALUES(?,?,?,?,?,?)",
            ("solana", r["mint"], r["kind"], int(r["ts"] or 0),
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

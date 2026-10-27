"""Every table, written once in the dialect both backends understand.

Three rules run through all of it.

**Chain is part of identity, never a column you filter on afterwards.** The
same forty hex digits are a live wallet on Ethereum, on Base, on BNB and on
Robinhood, with different balances, different history and different dormancy.
Every unique constraint that mentions an address mentions a chain first.
audit/store.py learned this as a bug -- one chain's enrichment answered for
another and a wallet quiet on Base was alerted on as dormant using Ethereum's
history -- and the schema is not allowed to make it expressible again.

**Nothing here is destructive and nothing here is pruned by default.** The
legacy store deletes events, alerts and seen signatures after seven days
(db.py :: prune). That is why "what happened after our dormant alerts last
month" cannot be answered today, and it is the single thing this schema exists
to fix. Raw api_usage is the one table with a retention policy, because it is
the only one whose rows are worth less than their disk.

**Unknown is not zero.** Columns that can be unknown are nullable and are left
NULL rather than defaulted to 0. A missing market cap is not a market cap of
nothing; a wallet whose worth would not price is not a wallet worth $0. Every
reader in this package has to handle NULL, which is the point.
"""
from __future__ import annotations

from . import engine

# Bumped when TABLES or INDEXES change. Migrations are additive and idempotent,
# so this is a marker for /health and for humans, not a gate.
SCHEMA_VERSION = 58

# Tables a deleted subsystem left behind.
#
# Removing a table from TABLES stops it being CREATED; it does not remove the
# one already on the volume, and four abandoned tables full of rows is exactly
# the kind of thing that fills a disk quietly. So a deletion names its tables
# here and `migrate.migrate()` drops them on the next boot.
#
# DROP IF EXISTS is idempotent and costs nothing once the table is gone, so
# there is no marker to keep in step. It can still FAIL -- freeing space in
# SQLite is a transaction and a transaction needs journal room, which is the
# lesson `data-store.md` records -- so migrate treats a refusal as an error to
# report and carries on rather than failing the boot.
DROPPED_TABLES = (
    # The investigation agent, deleted entire. It read what the bot had
    # already recorded and wrote a verdict nothing was allowed to act on:
    # SHADOW was the only mode it ever ran in and no alert could read it.
    "agent_evaluations",        # child rows first; SQLite does not care,
    "agent_evidence",           # but a reader following the FKs will
    "agent_tool_calls",
    "agent_investigations",

    # DEPLOYMENT TRACKING, retired entire. Both detection feeds, all five
    # pipeline stages, the per-chat settings and the alert ledger. The
    # reason is on the volume: `deployments` was 844MB of a 2,542MB store
    # at roughly 1.2M rows -- the largest table by a wide margin, on a
    # plan billed by usage -- and chain-wide token monitoring is a thing
    # `docs/RAYTRACK_OBJECTIVE.md` names as what this product is NOT.
    #
    # Child rows first, as above.
    "deployment_alerts",
    "deploy_cursors",
    "deployintel_settings",
    "deployments",

    # THE DEX RADAR, retired with it, and for the same reason: a second
    # way for a token to enter the system, secondary to the wallet-first
    # loop by its own docstring, which never justified its surface.
    #
    # `docs/ARCHIVE_RADAR_AND_DEPLOYMENT_TRACKING.md` is what was kept:
    # the architecture, the measured numbers behind every threshold, and
    # the four source-gate corrections that came from production counts
    # rather than from reading the code.
    "radar_candidates",
    "radar_presets",
    "radar_chains",
    "dex_pools",
    "dex_paid",

    # THE AUTONOMOUS ENGINE, THE PATTERN LAYER AND THE LEARNING LAYER,
    # retired entire. All three had been switched off by default since
    # 2026-09-30 and none of them could reach an alert; what they still
    # did was hold most of the volume -- `learning_outcomes` (3.1M rows)
    # and `autonomous_checkpoints` (2.25M rows of JSON) were the two tables
    # that filled the disk on 2026-09-27. A DROP unlinks a page tree rather
    # than journalling millions of rows, which is the only deletion a store
    # this close to full can complete.
    #
    # `pattern_cursors` is NOT here and must never be: it holds the live
    # `relations:funding` and `funding:flags` cursors (`data/cursors.py`),
    # and dropping it would rebuild the relationship graph from zero.
    #
    # docs/ARCHIVE_AUTONOMOUS_AND_LEARNING.md keeps the architecture and
    # the measured lessons. Child rows first, as above; the two biggest
    # tables are children, so they also go first.
    "autonomous_checkpoints",
    "autonomous_investigations",
    "autonomous_watchers",
    "autonomous_events",
    "entity_anomalies",
    "entity_archetypes",
    "pattern_observations",
    "patterns",
    "learning_drift",
    "learning_replays",
    "learning_promotions",
    "learning_dataset_members",
    "learning_datasets",
    "calibration_candidates",
    "assessment_evaluations",
    "learning_case_links",
    "learning_cases",
    "scan_assessments",
    "learning_evaluations",
    "learning_predictions",
    "learning_outcomes",
    "learning_features",
    "learning_models",
    "learning_examples",

    # TABLES WITH NO WRITER AND NO READER, which is a table only in name:
    # created on every boot, migrated, counted by every storage pass and
    # shown on the Database page as an empty row that means nothing.
    # Each was checked by grep before it went here (2026-10-08):
    #
    #   transaction_events  never had a writer; the coverage report
    #                       listed it as "no writer exists" for a month.
    #   swaps               `repo.record_swap` existed and nothing called
    #                       it; trades come from the ledger, not from here.
    #   scans               DEAD SINCE .165, and now dropped. Reaching for
    #                       a scan? you want `discovery_runs`, THE scan
    #                       ledger. Four surfaces once reported zero scans
    #                       by reading this one.
    #   watchlists          never written, never read: watches live in
    #                       `watch_targets` and `token_watches`.
    #
    # `test_every_table_in_the_schema_has_a_writer` keeps the list from
    # growing back: a table with no writer is an empty row on the
    # Database page that someone will one day read as a broken pipeline.
    "transaction_events",
    "swaps",
    "scans",
    "watchlists",
)


# Indexes superseded by a wider one that starts with the same columns.
#
# AN INDEX ON (a, b) IS DEAD THE DAY (a, b, c) IS CREATED. SQLite answers
# every lookup and every ordering the narrow one could serve from the wide
# one -- the leading columns are identical -- so the narrow index is a
# second copy of the same keys, paid for on disk and written again on
# every INSERT. These two were not replaced when their `_ts` versions were
# added, because `CREATE INDEX IF NOT EXISTS` adds and never removes: the
# old pair simply stayed. On `funding_edges` that is 223,185 rows indexed
# twice over for nothing.
#
# Dropping an index is the safest schema change there is. No row is
# touched, every query still has a plan, and the worst case is a query
# reading a slightly wider key.
DROPPED_INDEXES = (
    "ix_funding_dst",           # superseded by ix_funding_dst_ts
    "ix_funding_src",           # superseded by ix_funding_src_ts
    "ix_alertwallets_wallet",   # superseded by ix_alertwallets_wallet_id
)


# --------------------------------------------------------------- reference --

TABLES: dict[str, str] = {}

TABLES["schema_meta"] = """
CREATE TABLE IF NOT EXISTS schema_meta (
  key   TEXT_ PRIMARY KEY,
  value TEXT_,
  updated_at INT_
)"""

# The chain registry, mirrored from audit/chains.py rather than replacing it.
# chains.py stays the single source of truth in code -- it is what the adapters
# read -- and this table is its shadow, so a dashboard can join on chain and a
# capability can be reported historically. capabilities is the same JSON the
# Chain row carries.
TABLES["chains"] = """
CREATE TABLE IF NOT EXISTS chains (
  key          TEXT_ PRIMARY KEY,
  name         TEXT_ NOT NULL,
  family       TEXT_ NOT NULL,
  native       TEXT_,
  chain_id     INT_,
  capabilities JSON_,
  enabled      BOOL_ NOT NULL DEFAULT 1,
  updated_at   INT_
)"""


# -------------------------------------------------------------- core data --

TABLES["wallets"] = """
CREATE TABLE IF NOT EXISTS wallets (
  id             PK_,
  chain          TEXT_ NOT NULL,
  address        TEXT_ NOT NULL,
  first_tx_ts    INT_,
  last_tx_ts     INT_,
  tx_count       INT_,
  tx_count_exact BOOL_,
  worth_usd      REAL_,
  worth_kind     TEXT_,
  position_count INT_,
  funder         TEXT_,
  first_seen     INT_ NOT NULL,
  last_seen      INT_ NOT NULL,
  UNIQUE (chain, address)
)"""

TABLES["tokens"] = """
CREATE TABLE IF NOT EXISTS tokens (
  id          PK_,
  chain       TEXT_ NOT NULL,
  address     TEXT_ NOT NULL,
  symbol      TEXT_,
  name        TEXT_,
  decimals    INT_,
  supply      TEXT_,
  holder_count INT_,
  first_seen  INT_ NOT NULL,
  last_seen   INT_ NOT NULL,
  UNIQUE (chain, address)
)"""

# Separate from tokens on purpose: a contract is not always a token (a router,
# a proxy, a pool), and the flags a card prints about it -- verified, proxy,
# deployer -- answer a different question from "what is this token worth".
# Nullable throughout, because "we did not read it" and "it is false" are
# different and audit/render.py now distinguishes them.
TABLES["contracts"] = """
CREATE TABLE IF NOT EXISTS contracts (
  id            PK_,
  chain         TEXT_ NOT NULL,
  address       TEXT_ NOT NULL,
  is_token      BOOL_,
  verified      BOOL_,
  proxy         BOOL_,
  deployer      TEXT_,
  creation_tx   TEXT_,
  creation_ts   INT_,
  checked_at    INT_,
  UNIQUE (chain, address)
)"""

TABLES["transactions"] = """
CREATE TABLE IF NOT EXISTS transactions (
  id           PK_,
  chain        TEXT_ NOT NULL,
  tx_hash      TEXT_ NOT NULL,
  block_number INT_,
  ts           INT_,
  signer       TEXT_,
  success      BOOL_,
  fee          REAL_,
  source       TEXT_,
  UNIQUE (chain, tx_hash)
)"""

TABLES["token_transfers"] = """
CREATE TABLE IF NOT EXISTS token_transfers (
  id           PK_,
  chain        TEXT_ NOT NULL,
  tx_hash      TEXT_ NOT NULL,
  log_index    INT_ NOT NULL DEFAULT -1,
  token        TEXT_ NOT NULL,
  from_address TEXT_,
  to_address   TEXT_,
  amount       TEXT_,
  amount_ui    REAL_,
  ts           INT_,
  UNIQUE (chain, tx_hash, log_index, token, from_address, to_address)
)"""

# A trade is the interpreted form of a swap: which side of it a wallet was on,
# in one token, priced. side is 'buy' or 'sell'. usd and price_usd are NULL
# when nothing would price the quote side -- a real state, and the reason
# poll_evm drops unpriced legs rather than valuing them at zero.
TABLES["trades"] = """
CREATE TABLE IF NOT EXISTS trades (
  id           PK_,
  chain        TEXT_ NOT NULL,
  tx_hash      TEXT_ NOT NULL,
  wallet       TEXT_ NOT NULL,
  token        TEXT_ NOT NULL,
  side         TEXT_ NOT NULL,
  qty          REAL_,
  usd          REAL_,
  price_usd    REAL_,
  quote_symbol TEXT_,
  ts           INT_ NOT NULL,
  venue        TEXT_,
  source       TEXT_,
  -- WHEN THIS BOT FIRST STORED THE ROW, which is not when the chain did it.
  --
  -- `ts` is the chain's moment. This is ours, and the two are not the same
  -- question: the history backfill writes months-old trades today, so a
  -- trade's presence at time T never proved the bot knew it at T -- and a
  -- backtest built on `ts` alone would be trading on information it did not
  -- have. The conflict clause on this table is DO NOTHING, so a redelivered
  -- webhook keeps the FIRST stamp rather than moving it forward.
  --
  -- NULL means the row predates this column: observation time UNKNOWN, which
  -- is deliberately not the same as "observed when it happened". Nothing may
  -- substitute `ts` for it.
  observed_ts  INT_,
  UNIQUE (chain, tx_hash, wallet, token, side)
)"""

TABLES["positions"] = """
CREATE TABLE IF NOT EXISTS positions (
  chain        TEXT_ NOT NULL,
  wallet       TEXT_ NOT NULL,
  token        TEXT_ NOT NULL,
  qty          REAL_ NOT NULL DEFAULT 0,
  cost_usd     REAL_ NOT NULL DEFAULT 0,
  realised_usd REAL_ NOT NULL DEFAULT 0,
  buys         INT_  NOT NULL DEFAULT 0,
  sells        INT_  NOT NULL DEFAULT 0,
  opened_ts    INT_,
  closed_ts    INT_,
  updated_ts   INT_,
  -- When a new trade found this pair too busy to rebuild on the event loop
  -- (`repo.LIVE_REBUILD_MAX_ROWS`); NULL = up to date. The worker rebuilds
  -- it in a thread and clears it (`repo.rebuild_due_positions`).
  rebuild_due  INT_,
  PRIMARY KEY (chain, wallet, token)
)"""

TABLES["position_snapshots"] = """
CREATE TABLE IF NOT EXISTS position_snapshots (
  id        PK_,
  chain     TEXT_ NOT NULL,
  wallet    TEXT_ NOT NULL,
  token     TEXT_ NOT NULL,
  ts        INT_ NOT NULL,
  qty       REAL_,
  price_usd REAL_,
  value_usd REAL_
)"""

TABLES["wallet_features"] = """
CREATE TABLE IF NOT EXISTS wallet_features (
  chain       TEXT_ NOT NULL,
  wallet      TEXT_ NOT NULL,
  features    JSON_,
  computed_at INT_ NOT NULL,
  PRIMARY KEY (chain, wallet)
)"""

TABLES["wallet_scores"] = """
CREATE TABLE IF NOT EXISTS wallet_scores (
  chain       TEXT_ NOT NULL,
  wallet      TEXT_ NOT NULL,
  kind        TEXT_ NOT NULL,
  score       REAL_,
  detail      JSON_,
  computed_at INT_ NOT NULL,
  PRIMARY KEY (chain, wallet, kind)
)"""

# source records WHO said so -- 'gmgn', 'judge', 'human' -- because a label a
# person asserted is its own evidence and a label inferred from a record dies
# with the record. _supported() already depends on that distinction.
TABLES["wallet_classifications"] = """
CREATE TABLE IF NOT EXISTS wallet_classifications (
  chain      TEXT_ NOT NULL,
  wallet     TEXT_ NOT NULL,
  label      TEXT_ NOT NULL,
  source     TEXT_ NOT NULL,
  confidence REAL_,
  detail     JSON_,
  first_seen INT_ NOT NULL,
  last_seen  INT_ NOT NULL,
  PRIMARY KEY (chain, wallet, label, source)
)"""


# ------------------------------------------------------- watch and alerts --

TABLES["watch_targets"] = """
CREATE TABLE IF NOT EXISTS watch_targets (
  id         PK_,
  chain      TEXT_ NOT NULL,
  token      TEXT_ NOT NULL,
  chat_id    INT_ NOT NULL,
  user_id    INT_,
  symbol     TEXT_,
  pool       TEXT_,
  started_ts INT_ NOT NULL,
  ends_ts    INT_,
  ended_ts   INT_,
  params     JSON_,
  active     BOOL_ NOT NULL DEFAULT 1
)"""

# One row per judged buyer that earned something to say. kind is the label set
# the judge produced. This is the raw signal; `alerts` is what was sent about
# it, and they are separate because one event fans out to several chats.
TABLES["watch_events"] = """
CREATE TABLE IF NOT EXISTS watch_events (
  id        PK_,
  chain     TEXT_ NOT NULL,
  token     TEXT_ NOT NULL,
  wallet    TEXT_ NOT NULL,
  kind      TEXT_ NOT NULL,
  labels    JSON_,
  buy_usd   REAL_,
  tx_hash   TEXT_,
  ts        INT_ NOT NULL,
  payload   JSON_,
  UNIQUE (chain, token, wallet, tx_hash, kind)
)"""

# Everything needed to grade the call later, captured at the moment it was
# made. trigger_* are nullable for the reason stated at the top of this file:
# a card that could not read a market cap must not persist one, or every
# performance number computed from it afterwards is fiction.
TABLES["alerts"] = """
CREATE TABLE IF NOT EXISTS alerts (
  id                PK_,
  watch_event_id    INT_,
  chain             TEXT_ NOT NULL,
  token             TEXT_ NOT NULL,
  symbol            TEXT_,
  alert_type        TEXT_ NOT NULL,
  triggered_at      INT_ NOT NULL,
  trigger_price     REAL_,
  trigger_mcap      REAL_,
  trigger_liquidity REAL_,
  wallets_involved  INT_ NOT NULL DEFAULT 0,
  dormant_count     INT_ NOT NULL DEFAULT 0,
  freshie_count     INT_ NOT NULL DEFAULT 0,
  whale_count       INT_ NOT NULL DEFAULT 0,
  smart_money_count INT_ NOT NULL DEFAULT 0,
  chat_id           INT_,
  message_id        INT_,
  ath_price         REAL_,
  ath_ts            INT_,
  atl_price         REAL_,
  atl_ts            INT_,
  peak_roi_pct      REAL_,
  max_drawdown_pct  REAL_,
  payload           JSON_
)"""

TABLES["alert_wallets"] = """
CREATE TABLE IF NOT EXISTS alert_wallets (
  alert_id INT_ NOT NULL,
  chain    TEXT_ NOT NULL,
  wallet   TEXT_ NOT NULL,
  labels   JSON_,
  buy_usd  REAL_,
  worth_usd REAL_,
  worth_kind TEXT_,
  PRIMARY KEY (alert_id, chain, wallet)
)"""

# One row per horizon per alert. horizon is the label ('5m'...'24h'), and
# measured_at records when it was actually taken, which is not the same as when
# it was due -- a worker that ran late must not claim the 5m price was read at
# five minutes.
TABLES["alert_performance"] = """
CREATE TABLE IF NOT EXISTS alert_performance (
  alert_id    INT_ NOT NULL,
  horizon     TEXT_ NOT NULL,
  due_ts      INT_ NOT NULL,
  measured_at INT_,
  price_usd   REAL_,
  mcap_usd    REAL_,
  liquidity_usd REAL_,
  pct_change  REAL_,
  status      TEXT_ NOT NULL DEFAULT 'pending',
  PRIMARY KEY (alert_id, horizon)
)"""

# What the scoring layer knew AT THE MOMENT the alert fired.
#
# Separate from `alerts` because it answers a different question and has a
# different rule. `alerts` is what was sent; this is the evidence the score was
# built from, kept so that "does an 80+ signal actually perform better" can be
# asked later against the numbers that existed then rather than the numbers
# that exist now.
#
# **Nothing in this table may describe the future.** No price after the alert,
# no realised return, no wallet behaviour that had not happened yet. Outcomes
# live in `alert_performance` and are joined on alert_id when the two are
# compared. A feature table that quietly absorbs an outcome trains a model to
# predict something it was told, and the resulting number looks excellent and
# means nothing -- so the separation is structural rather than a convention,
# and there is a test that fails if a column here starts naming a future fact.
#
# Every column is nullable. A dimension that could not be read is NULL, and the
# scores were computed over the ones that were not -- `inputs_missing` says
# which, so a score over four dimensions is never mistaken for one over six.
TABLES["alert_intel"] = """
CREATE TABLE IF NOT EXISTS alert_intel (
  alert_id            INT_ NOT NULL,
  chain               TEXT_ NOT NULL,
  token               TEXT_ NOT NULL,
  wallet              TEXT_,
  signal_score        REAL_,
  signal_band         TEXT_,
  signal_confidence   TEXT_,
  buy_significance    REAL_,
  buy_band            TEXT_,
  buy_confidence      TEXT_,
  wallet_quality      REAL_,
  wallet_quality_conf TEXT_,
  buy_usd             REAL_,
  mcap_usd            REAL_,
  liquidity_usd       REAL_,
  volume24h_usd       REAL_,
  wallet_worth_usd    REAL_,
  worth_kind          TEXT_,
  ratio_mcap          REAL_,
  ratio_liquidity     REAL_,
  ratio_volume        REAL_,
  ratio_wallet        REAL_,
  token_age_sec       REAL_,
  age_basis           TEXT_,
  first_entry         BOOL_,
  graded_positions    INT_,
  win_rate            REAL_,
  -- The dormancy verdict AS IT WAS at alert time, so a later re-read of the
  -- wallet cannot change what this alert claimed. Its own confidence, kept
  -- apart from signal_score: a card can carry a strong signal and a weak
  -- dormancy, and one number cannot say that.
  dormancy_confidence REAL_,
  dormancy_class      TEXT_,
  dormancy_verdict    TEXT_,
  gap_sec             INT_,
  gap_median_sec      INT_,
  gap_max_sec         INT_,
  gap_ratio           REAL_,
  active_days_90d     INT_,
  trades_in_gap       INT_,
  -- `assess`'s thin_history words when the check could not judge (too few
  -- past gaps, or under a week visible); NULL when it could, or never ran.
  dormancy_thin       TEXT_,
  -- What the ADD did to the position, frozen like everything else here. A
  -- wallet that buys again tomorrow must not change what this alert claimed.
  conviction_score    REAL_,
  conviction_class    TEXT_,
  position_before_usd REAL_,
  position_after_usd  REAL_,
  position_change_pct REAL_,
  position_buys       INT_,
  position_sells      INT_,
  -- The position against what was PAID for it, at alert time. Not an
  -- outcome: it describes money already spent and today's price, and
  -- says nothing about what happens after the alert. Named for what it
  -- measures rather than as an ROI, because the leakage guard is
  -- name-based and a name that reads like a result should fail it.
  position_vs_cost_pct REAL_,
  wallet_scores       JSON_,
  reasons             JSON_,
  inputs_used         JSON_,
  inputs_missing      JSON_,
  aggregate           JSON_,
  feature_version     INT_,
  computed_at         INT_ NOT NULL,
  -- chain leads the key like every other table here. alert_id alone would be
  -- unique, but "chain is part of identity" is the rule this schema enforces
  -- everywhere else and an exception is how the rule stops being one.
  PRIMARY KEY (chain, alert_id)
)"""

# What the WALLET did after the alert, checkpoint by checkpoint.
#
# `alert_performance` answers what the market did; this answers what the buyer
# did, and they are different questions with different answers. "Token +84%" is
# a fact about a chart. "The wallet sold 72% of its position while the token
# was +84%" is a fact about the person the alert was about, and it is the one
# the reader wanted.
#
# `state` is what was OBSERVED, and 'unknown' is a real value: on EVM the sweep
# watches buys, so a sell that never crossed a watched pool is not visible here
# and must not be reported as holding. `basis` records what the observation was
# built from so a reader can tell a measured exit from an unobserved one.
TABLES["alert_followups"] = """
CREATE TABLE IF NOT EXISTS alert_followups (
  alert_id      INT_ NOT NULL,
  horizon       TEXT_ NOT NULL,
  chain         TEXT_ NOT NULL,
  token         TEXT_ NOT NULL,
  wallet        TEXT_,
  observed_at   INT_ NOT NULL,
  state         TEXT_ NOT NULL,
  basis         TEXT_,
  buys_since    INT_,
  sells_since   INT_,
  added_usd     REAL_,
  sold_usd      REAL_,
  position_usd  REAL_,
  position_qty  REAL_,
  entry_usd     REAL_,
  market_pct    REAL_,
  significant   BOOL_ NOT NULL DEFAULT 0,
  notified      BOOL_ NOT NULL DEFAULT 0,
  detail        JSON_,
  PRIMARY KEY (chain, alert_id, horizon)
)"""

# ------------------------------------------------------------- tracking --

# A tracking subscription: somebody asked to be told about THIS token.
#
# The table exists because an alert and a subscription are different facts and
# the bot used to treat them as one. Every alert scheduled six market reads and
# up to six Telegram replies whether anybody wanted them or not, which is both
# the noise and the provider bill. Detection is unchanged; only the recurring
# work behind it is now something a person has to ask for.
#
# UNIQUE (chat_id, chain, token) is the idempotency rule, not a tidiness one.
# Saving the same form twice, or from two dashboard tabs, must update one
# subscription rather than create a second one that double-sends every check.
# A room that genuinely wants two configurations edits the one it has.
#
# Times are absolute. `expires_at` is a timestamp rather than a duration so an
# expiry cannot drift with a restart, and `next_check_ts` is what the worker
# orders by -- a subscription with nothing due costs the worker one indexed
# row comparison, which is the whole point of scheduling rather than sweeping.
TABLES["tracking"] = """
CREATE TABLE IF NOT EXISTS tracking (
  id             PK_,
  chat_id        INT_ NOT NULL,
  chain          TEXT_ NOT NULL,
  token          TEXT_ NOT NULL,
  symbol         TEXT_,
  created_at     INT_ NOT NULL,
  updated_at     INT_,
  starts_at      INT_ NOT NULL,
  expires_at     INT_ NOT NULL,
  status         TEXT_ NOT NULL DEFAULT 'active',
  intervals      JSON_,
  events         JSON_,
  thresholds     JSON_,
  baseline       JSON_,
  last_check_ts  INT_,
  next_check_ts  INT_,
  checks         INT_ NOT NULL DEFAULT 0,
  no_change      INT_ NOT NULL DEFAULT 0,
  events_fired   INT_ NOT NULL DEFAULT 0,
  failures       INT_ NOT NULL DEFAULT 0,
  provider_calls INT_ NOT NULL DEFAULT 0,
  last_error     TEXT_,
  created_by     INT_,
  UNIQUE (chat_id, chain, token)
)"""

# One row per check a subscription actually performed.
#
# This is the cost ledger the whole change is justified by: without it,
# "tracking is cheaper" is a claim nobody can check. `result` distinguishes
# NO_CHANGE from EVENT_TRIGGERED (SS23) so the ratio between them is visible,
# and `provider_calls` is counted at the point the call is made rather than
# estimated afterwards.
#
# It is a debugging and accounting record, never a user-facing one -- a
# NO_CHANGE row is written and nothing is sent.
TABLES["tracking_checks"] = """
CREATE TABLE IF NOT EXISTS tracking_checks (
  id             PK_,
  tracking_id    INT_ NOT NULL,
  chat_id        INT_,
  chain          TEXT_,
  token          TEXT_,
  ts             INT_ NOT NULL,
  reason         TEXT_,
  result         TEXT_ NOT NULL,
  events         JSON_,
  provider_calls INT_ NOT NULL DEFAULT 0,
  detail         TEXT_
)"""


# ---------------------------------------------------- wallet discovery --

# One run of the discovery pipeline over one contract.
#
# A RUN, not a result. The same CA analysed twice is two runs and both are
# kept, because "this wallet was rank 8 in March and rank 2 in June" is the
# question the permanent database exists to answer -- and a table that
# overwrote the earlier answer could never be asked it.
#
# The counts are stored rather than derived so a finished run reads the same
# forever. Recomputing "excluded" from discovery_wallets would silently change
# an old run's summary the day an exclusion rule is tightened, which is the
# future-leakage rule (SS36) wearing a different hat.
TABLES["discovery_runs"] = """
CREATE TABLE IF NOT EXISTS discovery_runs (
  id              PK_,
  chain           TEXT_ NOT NULL,
  token           TEXT_ NOT NULL,
  symbol          TEXT_,
  started_at      INT_ NOT NULL,
  finished_at     INT_,
  status          TEXT_ NOT NULL DEFAULT 'running',
  requested_by    INT_,
  analysed        INT_ NOT NULL DEFAULT 0,
  excluded        INT_ NOT NULL DEFAULT 0,
  qualified       INT_ NOT NULL DEFAULT 0,
  high_confidence INT_ NOT NULL DEFAULT 0,
  token_context   JSON_,
  stages          JSON_,
  provider_calls  INT_ NOT NULL DEFAULT 0,
  duration_ms     INT_,
  error           TEXT_
)"""

# One wallet as it looked DURING one run.
#
# Every score here is frozen at discovery time and must never be rewritten
# from later performance (SS36). That is not a convention: the whole point of
# keeping runs is to be able to ask "what did we know then, and was it right",
# and a row that improves itself with hindsight makes that question
# unanswerable while looking better every day.
#
# Excluded wallets are STORED, not dropped (SS10). A wallet excluded as a bot
# is a finding about that wallet, and deleting it means the next run pays to
# discover and re-exclude it.
TABLES["discovery_wallets"] = """
CREATE TABLE IF NOT EXISTS discovery_wallets (
  run_id          INT_ NOT NULL,
  chain           TEXT_ NOT NULL,
  wallet          TEXT_ NOT NULL,
  rank            INT_,
  discovery_score REAL_,
  alpha_quality   REAL_,
  trust_score     REAL_,
  early_entry     REAL_,
  wallet_quality  REAL_,
  bot_score       REAL_,
  mm_score        REAL_,
  excluded        BOOL_ NOT NULL DEFAULT 0,
  exclusion_code  TEXT_,
  exclusion_reason TEXT_,
  exclusion_confidence TEXT_,
  classification  TEXT_,
  label           TEXT_,
  sample_size     INT_,
  data_quality    TEXT_,
  token_metrics   JSON_,
  performance     JSON_,
  early           JSON_,
  evidence        JSON_,
  observed_at     INT_ NOT NULL,
  PRIMARY KEY (run_id, chain, wallet)
)"""


TABLES["token_performance_snapshots"] = """
CREATE TABLE IF NOT EXISTS token_performance_snapshots (
  id            PK_,
  chain         TEXT_ NOT NULL,
  token         TEXT_ NOT NULL,
  ts            INT_ NOT NULL,
  price_usd     REAL_,
  mcap_usd      REAL_,
  liquidity_usd REAL_,
  volume24h     REAL_,
  source        TEXT_,
  -- WHICH NUMBER `mcap_usd` IS. Three writers fall back to FDV when the
  -- index reports no market cap, and every one of them then threw away
  -- which it had written -- so `_token_market` labelled all of them
  -- "Current MC" and a token with most of its supply locked was shown a
  -- figure several times its market cap under the wrong heading. NULL on
  -- rows written before `.262`, which reads as "not stated" and is
  -- rendered as a market cap exactly as it was before: unknown provenance
  -- is not a licence to relabel history.
  measure       TEXT_
)"""

# WHAT HAPPENED AFTER EACH TRACKED-WALLET BUY (`services/forward_returns.py`),
# measured from the snapshots above and nothing else. One row per buy, keyed
# like the trade it came from minus `side`. Every figure is NULLABLE and NULL
# means "no snapshot in tolerance" -- `unknown` carries the reason per figure.
# A horizon is never 0 for want of a sample. Returns are percent from the
# wallet's own fill; follow_* are shares of the wallet's move (1.0 = all of
# it still there). Bounded per wallet in `data/retention.py`.
TABLES["buy_forward_returns"] = """
CREATE TABLE IF NOT EXISTS buy_forward_returns (
  id                 PK_,
  chain              TEXT_ NOT NULL,
  wallet             TEXT_ NOT NULL,
  token              TEXT_ NOT NULL,
  tx_hash            TEXT_ NOT NULL,
  trade_id           INT_,
  buy_ts             INT_ NOT NULL,
  entry_price_usd    REAL_ NOT NULL,
  entry_usd          REAL_,
  ret_5m_pct         REAL_,
  ret_15m_pct        REAL_,
  ret_30m_pct        REAL_,
  ret_1h_pct         REAL_,
  ret_4h_pct         REAL_,
  ret_6h_pct         REAL_,
  ret_24h_pct        REAL_,
  samples_24h        INT_,
  mfe_pct            REAL_,
  mae_pct            REAL_,
  time_to_peak_sec   INT_,
  peak_price_usd     REAL_,
  follow_1m          REAL_,
  follow_5m          REAL_,
  follow_15m         REAL_,
  time_to_move_sec   INT_,
  capture_state      TEXT_,
  peak_capture       REAL_,
  exit_price_usd     REAL_,
  capture_checked_at INT_,
  unknown            JSON_,
  coverage           INT_ NOT NULL DEFAULT 0,
  computed_at        INT_ NOT NULL,
  -- Entry quality (section 14): the market at the buy, the token's age at
  -- it, where in the move it landed, and what was kept. Each NULL means not
  -- found, with the reason in `unknown`; each basis says where it came from.
  entry_mcap_usd     REAL_,
  entry_liq_usd      REAL_,
  entry_market_basis TEXT_,
  token_age_sec      INT_,
  age_basis          TEXT_,
  entry_timing       TEXT_,
  timing_basis       TEXT_,
  persistence        REAL_,
  exit_efficiency    REAL_,
  UNIQUE (chain, tx_hash, wallet, token)
)"""

# The per-wallet aggregate of the table above, written by the pass and read
# with ONE primary-key lookup by the quality engine and the wallet page --
# never recomputed on read. One row per wallet, so it does not grow per event.
TABLES["wallet_forward_stats"] = """
CREATE TABLE IF NOT EXISTS wallet_forward_stats (
  chain        TEXT_ NOT NULL,
  wallet       TEXT_ NOT NULL,
  buys         INT_,
  episodes     INT_,
  with_series  INT_,
  stats        JSON_,
  computed_at  INT_ NOT NULL,
  -- forward_returns.AGG_VERSION the row was written under; older (or NULL)
  -- rows are re-aggregated a few per pass (`refresh_stale`).
  version      INT_,
  PRIMARY KEY (chain, wallet)
)"""


# Every tracked-wallet card a room was sent, and every one it was not sent
# with the reason. Reported: "I got this alert, now I want to see this
# tracking alert on the dashboard in the respective category and it didn't
# show". `alerts.deliver` wrote only the legacy `db.notifications` ledger --
# no token, no message id, no reader -- so no page could show a tracked buy,
# and nothing could reply to the card later. One row per (event, room).
#
# `message_id` is what a follow-up replies to (a sell, a take-profit, a 2x);
# `reply_to` is the card THIS one answered. `kind` is the card's own name
# (buy, add, sell, take_profit, trim, exit, transfer_out, multiple,
# confluence, ...); `categories` the alert categories that fired for it.
# Every key column NOT NULL: a NULL in a unique key turns the dedup off.
TABLES["tracked_alerts"] = """
CREATE TABLE IF NOT EXISTS tracked_alerts (
  id          PK_,
  chain       TEXT_ NOT NULL,
  token       TEXT_ NOT NULL,
  symbol      TEXT_,
  wallet      TEXT_ NOT NULL,
  kind        TEXT_ NOT NULL,
  event_id    TEXT_ NOT NULL,
  chat_id     INT_ NOT NULL,
  user_id     INT_,
  message_id  INT_,
  reply_to    INT_,
  state       TEXT_ NOT NULL,
  why         TEXT_,
  categories  JSON_,
  tx_hash     TEXT_,
  usd         REAL_,
  qty         REAL_,
  price_usd   REAL_,
  mcap_usd    REAL_,
  multiple    REAL_,
  detail      JSON_,
  created_at  INT_ NOT NULL,
  UNIQUE (chain, event_id, chat_id)
)"""

# What became of each position a TRACKED wallet opened: the entry, the
# token's path after it (now, peak, the 2x/3x/5x... rungs it crossed, with
# when), and what the wallet itself did (sold, transferred out, exited, at
# what multiple). Reported: a tracked buy at $338k went ~12x and nothing
# was said, and "make a database of its performance over time and all
# other wallets which get added to tracking". `buy_forward_returns` stops
# at 24h and is written only 27h after the buy, so it cannot carry a live
# 2x; this row is updated from stored snapshots as they arrive.
#
# One row per ENTRY (the first buy of a position; a laddered entry adds to
# it), keyed by its transaction. Unknown is NULL, never 0: a position whose
# cost was never priced realises UNKNOWN.
TABLES["tracked_entry_outcomes"] = """
CREATE TABLE IF NOT EXISTS tracked_entry_outcomes (
  id                  PK_,
  chain               TEXT_ NOT NULL,
  wallet              TEXT_ NOT NULL,
  token               TEXT_ NOT NULL,
  entry_tx            TEXT_ NOT NULL,
  symbol              TEXT_,
  entry_ts            INT_ NOT NULL,
  entry_price_usd     REAL_,
  entry_mcap_usd      REAL_,
  entry_market_basis  TEXT_,
  cost_usd            REAL_,
  qty_bought          REAL_,
  buys                INT_,
  last_price_usd      REAL_,
  last_mcap_usd       REAL_,
  last_price_ts       INT_,
  multiple_now        REAL_,
  peak_price_usd      REAL_,
  peak_mcap_usd       REAL_,
  peak_ts             INT_,
  peak_multiple       REAL_,
  milestones          JSON_,
  milestone_top       REAL_,
  -- {"1h"|"6h"|"24h": {"ts", "price", "x"}}: the sample nearest each
  -- horizon inside its tolerance (`forward_returns.horizon_point`, the
  -- wallet page's rule), x over the entry's credible base. A horizon with
  -- no sample in tolerance is absent, never 0.
  horizons            JSON_,
  qty_sold            REAL_,
  qty_transferred_out REAL_,
  sold_share          REAL_,
  realised_usd        REAL_,
  state               TEXT_ NOT NULL,
  first_sell_ts       INT_,
  exited_at           INT_,
  exit_multiple       REAL_,
  samples             INT_ NOT NULL DEFAULT 0,
  unknown             JSON_,
  created_at          INT_ NOT NULL,
  updated_at          INT_ NOT NULL,
  UNIQUE (chain, wallet, token, entry_tx)
)"""

# One row per tracked wallet per UTC day: its money, positions and verdict
# as RayTrack's one ledger read them that day. Every per-wallet performance
# table was overwritten in place, so "how has this wallet done over time"
# had no answer. Grows wallets x days, never per event. A failed read never
# blanks a day already written (COALESCE on the upsert); unvalued positions
# leave unrealised NULL with the count, never 0.
TABLES["wallet_perf_daily"] = """
CREATE TABLE IF NOT EXISTS wallet_perf_daily (
  chain              TEXT_ NOT NULL,
  wallet             TEXT_ NOT NULL,
  day                INT_ NOT NULL,
  realised_usd       REAL_,
  unrealised_usd     REAL_,
  total_pnl_usd      REAL_,
  value_usd          REAL_,
  cost_basis_usd     REAL_,
  invested_usd       REAL_,
  open_positions     INT_,
  closed_positions   INT_,
  graded_closed      INT_,
  won_closed         INT_,
  win_rate_pct       REAL_,
  valued_positions   INT_,
  unvalued_positions INT_,
  trades             INT_,
  buys               INT_,
  sells              INT_,
  last_trade_ts      INT_,
  coverage_mode      TEXT_,
  trader_quality     TEXT_,
  lifetime_quality   TEXT_,
  follow_state       TEXT_,
  entries_open       INT_,
  entries_2x         INT_,
  entries_5x         INT_,
  entries_10x        INT_,
  best_multiple      REAL_,
  detail             JSON_,
  computed_at        INT_ NOT NULL,
  PRIMARY KEY (chain, wallet, day)
)"""

# Stored OHLCV candles (GeckoTerminal) for the tokens in wallets' positions,
# written ONLY by `data/candles.py`. Reported (owner, 2026-10-10, "also see
# empty spaces"): Entry timing, MFE 24h and Capture were dashes on every row
# of a backfilled wallet, because RayTrack only samples tokens it watched
# live and a backfilled trade never has a post-buy snapshot. A background
# pass fetches each position's window once; the wallet page reads them and
# never calls the provider. Every key column is NOT NULL (a NULL in a unique
# key turns the dedup off). Bounded by `retention.prune_token_candles`.
TABLES["token_candles"] = """
CREATE TABLE IF NOT EXISTS token_candles (
  chain   TEXT_ NOT NULL,
  token   TEXT_ NOT NULL,
  tf      TEXT_ NOT NULL,
  ts      INT_ NOT NULL,
  pool    TEXT_,
  o       REAL_,
  h       REAL_,
  l       REAL_,
  c       REAL_,
  v       REAL_,
  PRIMARY KEY (chain, token, tf, ts)
)"""

# What the candle pass knows about each token: the pool it read, the windows
# it has fetched (`ranges`, [{tf, step, from, to}]), and -- when the provider
# had nothing -- why, so the page says it instead of a dash. `first_pool_ts`
# is when the earliest pool the index listed was created: the token's age at
# a buy for the candle-filled Entry timing when no launch time is stored.
TABLES["token_candle_state"] = """
CREATE TABLE IF NOT EXISTS token_candle_state (
  chain       TEXT_ NOT NULL,
  token       TEXT_ NOT NULL,
  pool        TEXT_,
  state       TEXT_ NOT NULL,
  why         TEXT_,
  ranges      JSON_,
  attempts    INT_ NOT NULL DEFAULT 0,
  tried_at    INT_,
  fetched_at  INT_,
  first_pool_ts INT_,
  PRIMARY KEY (chain, token)
)"""

# ---------------------------------------------------- users and analytics --

# Telegram id and an optional username, and deliberately nothing else. No
# names, no chat contents, no message text. The dashboard question is "who uses
# the bot and what do they use", and that needs an id and a count.
TABLES["users"] = """
CREATE TABLE IF NOT EXISTS users (
  id           PK_,
  telegram_id  INT_ NOT NULL UNIQUE,
  username     TEXT_,
  first_seen   INT_ NOT NULL,
  last_seen    INT_ NOT NULL,
  command_count INT_ NOT NULL DEFAULT 0
)"""

TABLES["user_activity"] = """
CREATE TABLE IF NOT EXISTS user_activity (
  id      PK_,
  telegram_id INT_ NOT NULL,
  chat_id TEXT_,
  kind    TEXT_ NOT NULL,
  detail  TEXT_,
  ts      INT_ NOT NULL
)"""

# args is the SHAPE of what was passed, never the text of a message: an address
# or a token where one was given, and nothing otherwise.
TABLES["commands"] = """
CREATE TABLE IF NOT EXISTS commands (
  id          PK_,
  telegram_id INT_,
  chat_id     TEXT_,
  command     TEXT_ NOT NULL,
  chain       TEXT_,
  entity      TEXT_,
  ok          BOOL_,
  error       TEXT_,
  duration_ms INT_,
  ts          INT_ NOT NULL
)"""


# ------------------------------------------------------------- api usage ---

# One row per outbound call, cache hits included -- a cache hit is the cheapest
# and most interesting row in the table, because the ratio is the whole point.
# One row per /scan, holding enough to compare the NEXT one against it.
#
# Keyed by (chat_id, chain, token) rather than by scan id, because the question
# a repeated scan asks is "what changed since the last time THIS ROOM looked at
# THIS TOKEN". Two rooms scanning the same contract must not see each other's
# diffs -- they have watched for different lengths of time and a change since
# somebody else's scan is not a change the reader saw.
#
# `holders` is the comparable slice of the scan, not the whole result: owner,
# position, percentage, labels and the scores that a diff can move. Storing the
# full result would put a megabyte per scan into the database for the sake of
# fields nothing compares.
#
# Retention is bounded -- data/repo.py :: prune_scan_snapshots keeps the most
# recent SCAN_HISTORY_KEEP per key. This is the one table besides api_usage
# with a retention policy, for the same reason: a scan snapshot from March is
# worth less than the disk it sits on.
TABLES["scan_snapshots"] = """
CREATE TABLE IF NOT EXISTS scan_snapshots (
  id           PK_,
  chat_id      TEXT_ NOT NULL,
  chain        TEXT_ NOT NULL,
  token        TEXT_ NOT NULL,
  telegram_id  INT_,
  ts           INT_ NOT NULL,
  mcap_usd     REAL_,
  liquidity_usd REAL_,
  volume24h_usd REAL_,
  price_usd    REAL_,
  holder_count INT_,
  scanned      INT_,
  notable      INT_,
  notable_pct  REAL_,
  holders      JSON_,
  summary      JSON_
)"""

TABLES["api_usage"] = """
CREATE TABLE IF NOT EXISTS api_usage (
  id           PK_,
  source       TEXT_ NOT NULL,
  category     TEXT_ NOT NULL,
  chain        TEXT_,
  entity       TEXT_,
  cache_hit    BOOL_ NOT NULL DEFAULT 0,
  latency_ms   INT_,
  ok           BOOL_,
  status       TEXT_,
  retries      INT_ NOT NULL DEFAULT 0,
  rate_limited BOOL_ NOT NULL DEFAULT 0,
  est_cost     REAL_,
  ts           INT_ NOT NULL
)"""

# Rolled up so the dashboard never scans the raw table, and so raw rows can be
# pruned without losing the history. Kept forever.
TABLES["api_usage_daily"] = """
CREATE TABLE IF NOT EXISTS api_usage_daily (
  day          INT_ NOT NULL,
  source       TEXT_ NOT NULL,
  category     TEXT_ NOT NULL,
  chain        TEXT_ NOT NULL DEFAULT '',
  calls        INT_ NOT NULL DEFAULT 0,
  cache_hits   INT_ NOT NULL DEFAULT 0,
  failures     INT_ NOT NULL DEFAULT 0,
  rate_limited INT_ NOT NULL DEFAULT 0,
  latency_ms_total INT_ NOT NULL DEFAULT 0,
  est_cost     REAL_ NOT NULL DEFAULT 0,
  PRIMARY KEY (day, source, category, chain)
)"""


# ---------------------------------------------------------- durable cache --

# The cache that survives a redeploy, which is the largest single API saving
# available to this bot: every wallet enrichment, portfolio and trader record
# is a six-hour in-process dict today, and Railway redeploys on every push.
#
# status is carried, not implied. A row can be a good answer, a known-empty
# answer, or a failure -- and a failure must never overwrite a good answer.
# That rule already exists in audit/store.py :: put_wallet and it is enforced
# here in cache.py rather than being left to callers.
TABLES["cache_entries"] = """
CREATE TABLE IF NOT EXISTS cache_entries (
  chain      TEXT_ NOT NULL,
  source     TEXT_ NOT NULL,
  kind       TEXT_ NOT NULL,
  entity     TEXT_ NOT NULL,
  payload    JSON_,
  status     TEXT_ NOT NULL DEFAULT 'ok',
  fetched_at INT_ NOT NULL,
  expires_at INT_,
  PRIMARY KEY (chain, source, kind, entity)
)"""




# ------------------------------------------------ intelligence (phase 3) --

# Prices, kept apart from everything that uses them.
#
# Separate because a price is the one fact here with a shelf life, and mixing
# it into the position row would make "what is this worth" and "what did they
# pay" the same column. confidence and stale are stored rather than derived:
# a spot read from a deep pool and a last-known price from six hours ago are
# both usable and are not the same claim, and only the row can say which.
#
# There is no zero. A price that could not be read is an ABSENT ROW, never a
# 0.0 -- that is the difference between "this token is worthless" and "nobody
# would quote it", and it is the single most repeated rule in this codebase.
TABLES["prices"] = """
CREATE TABLE IF NOT EXISTS prices (
  chain      TEXT_ NOT NULL,
  token      TEXT_ NOT NULL,
  ts         INT_ NOT NULL,
  price_usd  REAL_ NOT NULL,
  source     TEXT_ NOT NULL,
  confidence TEXT_ NOT NULL DEFAULT 'medium',
  PRIMARY KEY (chain, token, ts, source)
)"""

# Who paid for whom. One row per funding hop, with the evidence attached.
#
# confidence matters here more than anywhere: a native transfer straight from
# A to B is a fact, and "these two were funded by the same exchange hot wallet"
# is not evidence of anything at all -- exchanges fund millions of wallets.
# is_exchange marks the funder so the relationship code can refuse to draw a
# conclusion from it.
TABLES["funding_edges"] = """
CREATE TABLE IF NOT EXISTS funding_edges (
  id          PK_,
  chain       TEXT_ NOT NULL,
  src         TEXT_ NOT NULL,
  dst         TEXT_ NOT NULL,
  asset       TEXT_,
  amount      REAL_,
  usd         REAL_,
  tx_hash     TEXT_,
  ts          INT_,
  confidence  TEXT_ NOT NULL DEFAULT 'high',
  -- THE SOURCE is a named service, and nothing else. Not "the transaction
  -- touched an exchange", not "the recipient is one" -- `data/repo.py` used
  -- to stamp it when either end matched, which recorded a wallet cashing OUT
  -- to Binance as a wallet funded BY Binance, and every reader dropped that
  -- real edge as service noise.
  is_exchange BOOL_ NOT NULL DEFAULT 0,
  -- The recipient fact, kept rather than conflated. A wallet sending money
  -- TO an exchange is cashing out, which is worth knowing; it is simply not
  -- the same claim as the column above. NULL means the row predates the
  -- split and has not been reconciled, which is distinct from a measured 0.
  dst_is_service BOOL_,
  -- When the two flags above were last computed. A flag derived from an
  -- allowlist is only as current as the list was when it was stamped, and
  -- adding an address later does not rewrite old rows -- so this is how a
  -- reader tells a fresh verdict from one taken before the list grew.
  flags_at    INT_,
  UNIQUE (chain, src, dst, tx_hash)
)"""

# What KIND of address each funder is (`intel/funder_kind.py`): WALLET,
# DISTRIBUTOR, EXCHANGE, PROGRAM, CROWD or UNREAD, as the worker's passes
# last classified it (`funder_kind.Memo`; `data/repo.py` writes). Only a
# WALLET links wallets. The escalated alert path (`intel.connections`) READS
# this row beside the live fan-out and never classifies: classifying there
# doubled its round trips (the 2026-10-14 review measured 24 against 12). A
# row from an older `rule_version` is "not classified yet", never trusted.
# `fan_out` is the floor it was classified at. One row per funder, so it is
# bounded by the funder population.
TABLES["funder_kinds"] = """
CREATE TABLE IF NOT EXISTS funder_kinds (
  chain        TEXT_ NOT NULL,
  address      TEXT_ NOT NULL,
  kind         TEXT_ NOT NULL,
  rule         TEXT_,
  fan_out      INT_,
  why          TEXT_,
  rule_version INT_ NOT NULL,
  computed_at  INT_ NOT NULL,
  PRIMARY KEY (chain, address)
)"""

# A relationship between two wallets, always with the reason that produced it.
#
# Stored as an ordered pair (a < b) so one relationship is one row rather than
# two that can disagree. `kind` is the mechanism -- shared_funder, co_trading,
# same_deployer -- and several kinds between the same pair are several rows,
# because the strength of "funded by the same wallet AND traded the same three
# tokens within a minute" is the combination, and flattening it to one score
# loses the ability to say why.
TABLES["wallet_relationships"] = """
CREATE TABLE IF NOT EXISTS wallet_relationships (
  chain      TEXT_ NOT NULL,
  wallet_a   TEXT_ NOT NULL,
  wallet_b   TEXT_ NOT NULL,
  kind       TEXT_ NOT NULL,
  score      REAL_ NOT NULL DEFAULT 0,
  confidence TEXT_ NOT NULL DEFAULT 'low',
  evidence   JSON_,
  updated_at INT_ NOT NULL,
  PRIMARY KEY (chain, wallet_a, wallet_b, kind)
)"""

# Which wallets are PROBABLY one operator (`services/operators.py`).
#
# The rankings counted twenty wallets funded by one private address as
# twenty independent opinions, so "20 wallets agree" could be one person
# with twenty keys. One row per wallet in a group, never per event: the
# derivation rewrites a row only when its assignment changes and removes a
# wallet's row when it is no longer linked -- the WALLET is never touched.
# `strength` stops at LIKELY; nothing here says verified or owned.
# `derivation_version` is which rule drew it, so a reader comparing two
# assignments knows whether they are the same claim. Bounded in
# `data/retention.py` (`prune_operator_assignments`).
TABLES["wallet_operators"] = """
CREATE TABLE IF NOT EXISTS wallet_operators (
  chain        TEXT_ NOT NULL,
  wallet       TEXT_ NOT NULL,
  operator_id  TEXT_ NOT NULL,
  strength     TEXT_ NOT NULL,
  size         INT_ NOT NULL DEFAULT 0,
  evidence     JSON_,
  links        JSON_,
  derivation_version INT_ NOT NULL,
  computed_at  INT_ NOT NULL,
  first_assigned_at INT_ NOT NULL,
  PRIMARY KEY (chain, wallet)
)"""

# The wallet population cleanup (`services/wallet_cleanup.py`): one row per
# wallet holding its CURRENT classification, the reason, and the ranking
# flag a person applied. Classification (preview) and the flag (apply) are
# separate columns on purpose: a preview writes `class`/`proposed_flag` and
# never `ranking_flag`, so looking can never change a ranking. Nothing here
# deletes a wallet, and a dormant wallet's flag is never written (section
# 21). The quality summary columns are copies of `wallet_quality.assess`
# output at `classified_at`, so discovery effectiveness can be read without
# replaying 2,600 ledgers inside a GET.
TABLES["wallet_classes"] = """
CREATE TABLE IF NOT EXISTS wallet_classes (
  chain           TEXT_ NOT NULL,
  wallet          TEXT_ NOT NULL,
  class           TEXT_ NOT NULL,
  reason          TEXT_,
  run_id          INT_,
  classified_at   INT_ NOT NULL,
  dormant         BOOL_ NOT NULL DEFAULT 0,
  dormant_why     TEXT_,
  operator_id     TEXT_,
  evidence_state  TEXT_,
  evidence_rank   INT_,
  trader_quality  TEXT_,
  signal_quality  TEXT_,
  signal_rank     INT_,
  expectancy_usd  REAL_,
  graded_positions INT_,
  strong_plays    INT_,
  first_source    TEXT_,
  first_seen_at   INT_,
  -- {source: first time} for EVERY discovery source the wallet came
  -- through, not only the first (discovery_effectiveness's any-sighting)
  sources         JSON_,
  proposed_flag   TEXT_,
  ranking_flag    TEXT_,
  flag_changed_at INT_,
  flag_changed_by TEXT_,
  flag_run_id     INT_,
  derivation_version INT_ NOT NULL,
  PRIMARY KEY (chain, wallet)
)"""

# One row per cleanup run: who asked, what the preview counted, and who
# applied it. Grows per click, so it is bounded (`prune_cleanup_runs`).
TABLES["wallet_cleanup_runs"] = """
CREATE TABLE IF NOT EXISTS wallet_cleanup_runs (
  id            PK_,
  state         TEXT_ NOT NULL,
  created_at    INT_ NOT NULL,
  created_by    TEXT_,
  finished_at   INT_,
  population    INT_,
  classified    INT_,
  counts        JSON_,
  examples      JSON_,
  changes       JSON_,
  applied_at    INT_,
  applied_by    TEXT_,
  applied       JSON_,
  derivation_version INT_ NOT NULL,
  error         TEXT_
)"""

TABLES["wallet_clusters"] = """
CREATE TABLE IF NOT EXISTS wallet_clusters (
  id         PK_,
  chain      TEXT_ NOT NULL,
  kind       TEXT_ NOT NULL,
  score      REAL_,
  confidence TEXT_ NOT NULL DEFAULT 'low',
  evidence   JSON_,
  size       INT_ NOT NULL DEFAULT 0,
  created_at INT_ NOT NULL,
  updated_at INT_ NOT NULL
)"""

TABLES["cluster_members"] = """
CREATE TABLE IF NOT EXISTS cluster_members (
  cluster_id INT_ NOT NULL,
  chain      TEXT_ NOT NULL,
  wallet     TEXT_ NOT NULL,
  role       TEXT_,
  PRIMARY KEY (cluster_id, chain, wallet)
)"""

# The canonical profile, cached whole.
#
# Built from the tables above and stored as one document because that is how it
# is read -- a card, or eventually a dashboard, wants all of it at once, and
# recomputing eleven sections for every render is the shape of a slow bot.
# `quality` travels inside it: a profile built from four trades is not the same
# object as one built from four hundred, and a reader must be able to tell.
TABLES["wallet_profiles"] = """
CREATE TABLE IF NOT EXISTS wallet_profiles (
  chain       TEXT_ NOT NULL,
  wallet      TEXT_ NOT NULL,
  profile     JSON_,
  quality     TEXT_,
  trade_count INT_ NOT NULL DEFAULT 0,
  computed_at INT_ NOT NULL,
  PRIMARY KEY (chain, wallet)
)"""

# How far each incremental job has read.
#
# The whole point of Phase 3's §12: new activity appends and updates what it
# touches, and nothing recomputes a wallet's entire history because one
# transaction arrived. A cursor per (wallet, job) is what makes that possible,
# and storing it beside the data means a restart resumes rather than restarts.
# --------------------------------------------------------------------------
# The permanent wallet record. Token watching is temporary; this is not.
# --------------------------------------------------------------------------
#
# Removing a token from the watchlist must not lose the wallets that token
# taught us about. Nothing below is keyed on a watch, joined to one, or
# deleted with one -- `watch_targets` can go entirely and every row here
# survives, which is the whole point and is pinned by a test.

# Every time the bot meaningfully SAW a wallet, and why.
#
# `alert_wallets` already links an alert to the wallets in it, and this does
# not replace it: that table answers "who was in alert 91", this one answers
# "why does RayTrack know this wallet at all" -- including the times it was
# not an alert. A scan that found a notable holder is a real observation and
# has no alert row to hang off.
#
# Immutable by construction. A wallet's CURRENT score changes constantly; what
# we believed at the moment we saw it must not, or every historical question
# ("did our high scores actually do better") is being asked of today's numbers
# wearing yesterday's date. Same rule alert_intel follows, for the same reason.
TABLES["wallet_observations"] = """
CREATE TABLE IF NOT EXISTS wallet_observations (
  id            PK_,
  chain         TEXT_ NOT NULL,
  wallet        TEXT_ NOT NULL,
  token         TEXT_,
  symbol        TEXT_,
  observed_at   INT_ NOT NULL,
  source        TEXT_ NOT NULL,
  alert_type    TEXT_,
  event_type    TEXT_,
  alert_id      INT_,
  labels        JSON_,
  signal_score  REAL_,
  wallet_quality REAL_,
  significance  REAL_,
  confidence    TEXT_,
  buy_usd       REAL_,
  worth_usd     REAL_,
  worth_kind    TEXT_,
  position_state TEXT_,
  token_context JSON_,
  evidence      JSON_,
  data_quality  TEXT_,
  -- Whether this sighting was a FRESH wallet, decided when the row was
  -- written. It used to be asked as `alert_type LIKE '%fresh%' OR labels
  -- LIKE '%fresh%'` -- a leading wildcard over a JSON blob, the one shape
  -- no index can answer, on a table that only grows.
  is_fresh      BOOL_
)"""

# Where a wallet stands with us, and who put it there.
#
# One row per wallet holding the CURRENT state; the audit trail is
# wallet_status_events. Absence of a row means OBSERVED -- the default is not
# written, so discovering ten thousand wallets does not write ten thousand
# status rows to say nothing happened.
TABLES["wallet_status"] = """
CREATE TABLE IF NOT EXISTS wallet_status (
  chain       TEXT_ NOT NULL,
  wallet      TEXT_ NOT NULL,
  status      TEXT_ NOT NULL,
  reason      TEXT_,
  notes       TEXT_,
  changed_at  INT_ NOT NULL,
  changed_by  TEXT_,
  snoozed_until INT_,
  recommended TEXT_,
  recommended_at INT_,
  PRIMARY KEY (chain, wallet)
)"""

# Every status change, kept. "Why was this promoted" is a question asked months
# later, and the answer is worth more than the current state -- it is the
# feedback a future ranking model would be trained against.
TABLES["wallet_status_events"] = """
CREATE TABLE IF NOT EXISTS wallet_status_events (
  id          PK_,
  chain       TEXT_ NOT NULL,
  wallet      TEXT_ NOT NULL,
  from_status TEXT_,
  to_status   TEXT_ NOT NULL,
  reason      TEXT_,
  notes       TEXT_,
  evidence    JSON_,
  changed_at  INT_ NOT NULL,
  changed_by  TEXT_
)"""

# Wallets the bot is explicitly monitoring, which is a different thing from
# wallets it has seen. Separate from `tracking` because that authorises
# recurring work on a TOKEN in a ROOM; this authorises it on a WALLET.
#
# Deliberately carries the monitoring configuration and the schedule columns
# now, with nothing reading them yet: the structure is the part that has to be
# right before a poller exists, and a poller added later against a table it
# had to reshape is a migration on live data.
TABLES["wallet_watchers"] = """
CREATE TABLE IF NOT EXISTS wallet_watchers (
  id           PK_,
  chain        TEXT_ NOT NULL,
  wallet       TEXT_ NOT NULL,
  status       TEXT_ NOT NULL DEFAULT 'active',
  added_at     INT_ NOT NULL,
  added_by     TEXT_,
  reason       TEXT_,
  config       JSON_,
  chat_id      INT_,
  last_checked_ts INT_,
  next_check_ts   INT_,
  enabled      BOOL_ NOT NULL DEFAULT 1,
  UNIQUE (chain, wallet)
)"""

# A human's verdict on an observation. Not a model, not a score -- a label
# somebody typed, kept so a future one can be trained against it.
TABLES["observation_labels"] = """
CREATE TABLE IF NOT EXISTS observation_labels (
  id           PK_,
  chain        TEXT_ NOT NULL,
  wallet       TEXT_ NOT NULL,
  alert_id     INT_,
  observation_id INT_,
  verdict      TEXT_ NOT NULL,
  reason       TEXT_,
  labelled_at  INT_ NOT NULL,
  labelled_by  TEXT_
)"""

TABLES["intel_cursors"] = """
CREATE TABLE IF NOT EXISTS intel_cursors (
  chain      TEXT_ NOT NULL,
  wallet     TEXT_ NOT NULL,
  job        TEXT_ NOT NULL,
  cursor_ts  INT_ NOT NULL DEFAULT 0,
  cursor_id  TEXT_,
  updated_at INT_ NOT NULL,
  PRIMARY KEY (chain, wallet, job)
)"""
# One row per (chat, reporting period) for the 24h wallet intelligence report.
#
# A row, rather than a timestamp in a JSON file, because the question "has this
# period already been delivered" has to survive a redeploy landing in the
# minute the report was due -- and because `usage.digest_due()`, the existing
# precedent for a once-a-day message, marks the day done BEFORE the send and
# therefore loses the digest whenever Telegram refuses. The lifecycle here is
# the one db.py's follow-up queue arrived at after the same bug:
#
#   pending -> sending -> sent
#                      -> failed (retryable, with backoff) -> permanent
#
# `period_start` IS the idempotency key. Two workers, or one worker either side
# of a restart, compute the same period for the same wall clock, so the PRIMARY
# KEY refuses the second insert rather than a flag in memory refusing it.
# Nothing is marked sent until Telegram has confirmed every message part.
TABLES["daily_reports"] = """
CREATE TABLE IF NOT EXISTS daily_reports (
  chat_id         INT_ NOT NULL,
  period_start    INT_ NOT NULL,
  period_end      INT_ NOT NULL,
  status          TEXT_ NOT NULL DEFAULT 'pending',
  attempts        INT_ NOT NULL DEFAULT 0,
  first_attempt_ts INT_,
  last_attempt_ts INT_,
  next_try_ts     INT_,
  sent_ts         INT_,
  parts           INT_ NOT NULL DEFAULT 0,
  tokens          INT_ NOT NULL DEFAULT 0,
  error           TEXT_,
  summary         JSON_,
  -- The message that was pinned to notify the room, so tomorrow's report can
  -- unpin it. Without it every day leaves another pin behind.
  pinned_message_id INT_,
  PRIMARY KEY (chat_id, period_start)
)"""

# v25. One row per (chain, wallet): the state of its bounded history backfill.
#
# The ROW is the job. An investigation asked twice is the same wallet asked
# twice, and a second row would run the same pages twice -- so re-requesting
# only raises the priority and re-queues. `cursor` is where the next OLDER
# page starts and `newest_ref` is the newest transaction already read, so a
# re-run fetches what is new and then continues backwards, never repeating a
# page it already paid for. The writes it makes are idempotent on their own
# keys (trades, token_transfers, funding_edges), which is what makes a crash
# mid-page safe to simply run again.
#
# `reached_start` is the difference between "we read ALL of this wallet's
# history inside the bound" and "we stopped at the page budget". Horizon
# coverage reads it: a 60D figure over a backfill that stopped at day 20 is
# the substitution the ledger refuses.
TABLES["wallet_backfills"] = """
CREATE TABLE IF NOT EXISTS wallet_backfills (
  chain          TEXT_ NOT NULL,
  wallet         TEXT_ NOT NULL,
  state          TEXT_ NOT NULL DEFAULT 'QUEUED',
  priority       INT_ NOT NULL DEFAULT 5,
  reason         TEXT_,
  requested_by   TEXT_,
  requested_ts   INT_ NOT NULL,
  started_ts     INT_,
  finished_ts    INT_,
  next_run_ts    INT_,
  attempts       INT_ NOT NULL DEFAULT 0,
  provider       TEXT_,
  cursor         TEXT_,
  newest_ref     TEXT_,
  pages          INT_ NOT NULL DEFAULT 0,
  tx_seen        INT_ NOT NULL DEFAULT 0,
  trades_new     INT_ NOT NULL DEFAULT 0,
  transfers_new  INT_ NOT NULL DEFAULT 0,
  funding_new    INT_ NOT NULL DEFAULT 0,
  oldest_ts      INT_,
  newest_ts      INT_,
  reached_start  BOOL_ NOT NULL DEFAULT 0,
  holdings_ts    INT_,
  error          TEXT_,
  detail         JSON_,
  PRIMARY KEY (chain, wallet)
)"""


# Where each named background job reached (`data/cursors.py`).
#
# Its own table rather than `intel_cursors`, which is keyed per WALLET for the
# incremental profile jobs. A job's position is per job and per chain, and
# squeezing it into a wallet-keyed table would mean inventing a fake wallet
# value -- the kind of shortcut that makes the next reader of either table
# wrong about what it holds.
#
# The NAME outlived the pattern layer that created it, on purpose. It holds
# the live `relations:funding` and `funding:flags` cursors of the wallet
# intelligence jobs and the `nansen:*` cadence stamps; renaming it would
# reset both cursors and rebuild the relationship graph from zero.
TABLES["pattern_cursors"] = """
CREATE TABLE IF NOT EXISTS pattern_cursors (
  job        TEXT_ NOT NULL,
  chain      TEXT_ NOT NULL DEFAULT '',
  cursor_ts  INT_  NOT NULL DEFAULT 0,
  cursor_id  INT_  NOT NULL DEFAULT 0,
  state      JSON_,
  runs       INT_  NOT NULL DEFAULT 0,
  last_error TEXT_,
  updated_at INT_  NOT NULL,
  PRIMARY KEY (job, chain)
)"""


# --------------------------------------------------------------- nansen ----
#
# Four tables, and the shape of them is the whole of §3: a Nansen answer
# becomes a RayTrack fact with its source, its endpoint and its clocks
# attached, and NEVER a value merged into a RayTrack column. There is no
# `wallets.nansen_pnl`; there is a fact that says Nansen reported a figure,
# at a time, from an endpoint, and a reconciliation row beside RayTrack's
# own if both have one.

# One normalized enrichment fact. `fact_key` is the dedupe identity from
# §5 -- endpoint, chain, subject, timeframe and point-in-time anchor -- so
# the scan, the dashboard, the wallet page and the learning worker asking
# the same question share one row instead of buying four answers.
#
# `timeframe` is part of that identity on purpose (§11): 1h and 24h net
# flow are two facts. Storing them under one name with the window in the
# payload is how they end up averaged.
TABLES["nansen_facts"] = """
CREATE TABLE IF NOT EXISTS nansen_facts (
  id            PK_,
  fact_key      TEXT_ NOT NULL UNIQUE,
  chain         TEXT_ NOT NULL,
  subject_type  TEXT_ NOT NULL,
  subject       TEXT_ NOT NULL,
  name          TEXT_ NOT NULL,
  timeframe     TEXT_,
  source        TEXT_ NOT NULL,
  endpoint      TEXT_ NOT NULL,
  value         REAL_,
  value_text    TEXT_,
  payload       JSON_,
  sample        INT_,
  data_state    TEXT_ NOT NULL,
  point_in_time BOOL_ NOT NULL DEFAULT 0,
  as_of_date    TEXT_,
  requested_as_of_ts INT_,
  provider_reference_ts INT_,
  retrieved_at  INT_ NOT NULL,
  knowledge_ts  INT_ NOT NULL,
  staleness_s   INT_,
  request_id    TEXT_,
  credits       REAL_,
  schema_version INT_ NOT NULL DEFAULT 1,
  updated_at    INT_ NOT NULL
)"""

# A label is evidence with a source, never a verdict (§18). The RAW label
# is kept alongside the normalized flags, so a change in Nansen's taxonomy
# shows up as a label this code does not recognise rather than as a wallet
# quietly ceasing to be Smart Money.
TABLES["nansen_labels"] = """
CREATE TABLE IF NOT EXISTS nansen_labels (
  chain         TEXT_ NOT NULL,
  address       TEXT_ NOT NULL,
  label         TEXT_ NOT NULL,
  category      TEXT_,
  kind          JSON_,
  is_smart_money BOOL_ NOT NULL DEFAULT 0,
  is_service    BOOL_ NOT NULL DEFAULT 0,
  source        TEXT_ NOT NULL,
  endpoint      TEXT_ NOT NULL,
  data_state    TEXT_ NOT NULL,
  provider_reference_ts INT_,
  retrieved_at  INT_ NOT NULL,
  knowledge_ts  INT_ NOT NULL,
  first_observed INT_,
  updated_at    INT_ NOT NULL,
  PRIMARY KEY (chain, address, label)
)"""

# Every call, with what it cost. §2 asks for provider, endpoint, chain,
# subject, request identity, status, latency, credits and timestamp, and
# this is the only place a credit figure is stored -- in CREDITS, because
# the credit-to-dollar rate belongs to a plan this process cannot see and a
# fabricated dollar total on a cost page is worse than an honest blank.
TABLES["nansen_calls"] = """
CREATE TABLE IF NOT EXISTS nansen_calls (
  id            PK_,
  endpoint      TEXT_ NOT NULL,
  chain         TEXT_,
  subject       TEXT_,
  request_hash  TEXT_,
  state         TEXT_ NOT NULL,
  http_status   INT_,
  latency_ms    INT_,
  credits       REAL_,
  request_id    TEXT_,
  ok            BOOL_ NOT NULL DEFAULT 0,
  cached        BOOL_ NOT NULL DEFAULT 0,
  error_class   TEXT_,
  why           TEXT_,
  created_at    INT_ NOT NULL
)"""

# Where the two sources disagree (§12). A row here is a RECORD of a
# disagreement, not a resolution of one: there is no winner column and no
# blended value, because the useful thing about two sources is knowing
# which one moved.
TABLES["nansen_reconciliations"] = """
CREATE TABLE IF NOT EXISTS nansen_reconciliations (
  id            PK_,
  recon_key     TEXT_ NOT NULL UNIQUE,
  chain         TEXT_ NOT NULL,
  subject_type  TEXT_ NOT NULL,
  subject       TEXT_ NOT NULL,
  field         TEXT_ NOT NULL,
  raytrack_value REAL_,
  raytrack_text TEXT_,
  raytrack_state TEXT_ NOT NULL,
  nansen_value  REAL_,
  nansen_text   TEXT_,
  nansen_state  TEXT_ NOT NULL,
  difference    REAL_,
  difference_pct REAL_,
  tolerance     REAL_,
  state         TEXT_ NOT NULL,
  why           TEXT_,
  nansen_endpoint TEXT_,
  nansen_retrieved_at INT_,
  computed_at   INT_ NOT NULL
)"""


# ------------------------------------------------------------ operations --
#
# Routing, supervision, repair and dashboard QA. Seven tables, and the
# reason there are not more is that the existing ledgers were checked
# first: `db.notifications` stays the wallet-alert recipient ledger and is
# not touched here and `api_usage` stays the provider cost ledger. What
# these add is the one thing neither of them could say -- which CATEGORY of finding went to which DESTINATION,
# under which policy, and why it did or did not go.

# A place messages can be sent. DISCOVERED, never typed: `address` is only
# ever a room the system already knows about (an env chat id, a room that
# redeemed a code, an admin DM), and `provenance` records which. A row
# whose provenance is not one of those three is refused at delivery, so a
# chat id reaching the database by any other route still cannot be sent to.
TABLES["notification_destinations"] = """
CREATE TABLE IF NOT EXISTS notification_destinations (
  id            PK_,
  kind          TEXT_ NOT NULL,
  address       TEXT_ NOT NULL,
  name          TEXT_,
  provenance    TEXT_ NOT NULL,
  authorized    BOOL_ NOT NULL DEFAULT 0,
  paused        BOOL_ NOT NULL DEFAULT 0,
  -- Health is measured from deliveries, not declared. A destination that
  -- has never been sent to is UNKNOWN, which is not HEALTHY: the
  -- difference is the whole reason §37 exists.
  health        TEXT_,
  last_delivery_at INT_,
  last_error    TEXT_,
  consecutive_failures INT_ NOT NULL DEFAULT 0,
  created_at    INT_ NOT NULL,
  updated_at    INT_ NOT NULL,
  UNIQUE (kind, address)
)"""

# One row per (destination, family): where a family of signals goes, how
# often, and above what priority. Keyed on the FAMILY rather than the
# category so the common case is one row and not forty; a category-level
# override is a row whose `category` is set, and the resolver prefers it.
TABLES["notification_routes"] = """
CREATE TABLE IF NOT EXISTS notification_routes (
  id            PK_,
  destination_id INT_ NOT NULL,
  family        TEXT_ NOT NULL,
  -- EMPTY means "the whole family"; a category name is an override and
  -- wins over the family row for that one category.
  --
  -- NOT NULL, and that is the whole reason this comment exists. NULLs are
  -- DISTINCT in a unique index on both backends, so with a nullable
  -- column `ON CONFLICT (destination_id, family, category)` never fired
  -- for a family-level rule: changing a room from IMMEDIATE to OFF
  -- inserted a SECOND row, `decide` found whichever came back first, and
  -- switching a family off appeared to do nothing at all.
  category      TEXT_ NOT NULL DEFAULT '',
  mode          TEXT_ NOT NULL,
  min_priority  TEXT_,
  cooldown_s    INT_,
  updated_at    INT_ NOT NULL,
  updated_by    TEXT_,
  UNIQUE (destination_id, family, category)
)"""

# Every routed signal, whether or not it left the process. §31: a signal
# can be detected and not delivered, delivered to one room and held for
# digest in another, and the reason has to be recoverable afterwards.
TABLES["ops_deliveries"] = """
CREATE TABLE IF NOT EXISTS ops_deliveries (
  id            PK_,
  -- Identity of the FACT, not of the send. Two providers reporting one
  -- event share a dedup_key and therefore reach a room once.
  dedup_key     TEXT_ NOT NULL,
  category      TEXT_ NOT NULL,
  family        TEXT_ NOT NULL,
  priority      TEXT_ NOT NULL,
  chain         TEXT_,
  subject       TEXT_,
  -- NOT NULL for the same reason `notification_routes.category` is: this
  -- column is half of the unique key that IS the dedup, and a NULL in a
  -- unique index is distinct from every other NULL, so one nullable
  -- column would quietly turn the dedup off.
  destination_id INT_ NOT NULL,
  mode          TEXT_,
  state         TEXT_ NOT NULL,
  why           TEXT_,
  -- Set when this row was folded into another. §12: three whale buys on
  -- one token inside a window become ONE card, and the two that did not
  -- send still have a row saying which one carried them.
  coalesced_into TEXT_,
  coalesce_group TEXT_,
  attempts      INT_ NOT NULL DEFAULT 0,
  created_at    INT_ NOT NULL,
  sent_at       INT_,
  message_id    TEXT_,
  -- The conversation a card belongs to, so the next card about it can
  -- REPLY (reported with a repeat-buy card: "should be a reply message").
  -- `thread` is chain:token, `actor` the wallet. Plain columns, in no
  -- unique key, so a NULL here turns no dedup off.
  thread        TEXT_,
  actor         TEXT_,
  UNIQUE (dedup_key, destination_id)
)"""

# A thing that is wrong. Deduplicated on a FINGERPRINT rather than on the
# text, so the same stalled watcher seen forty times is one incident with
# an occurrence count and not forty rows and forty messages.
TABLES["ops_incidents"] = """
CREATE TABLE IF NOT EXISTS ops_incidents (
  id            PK_,
  fingerprint   TEXT_ NOT NULL UNIQUE,
  subsystem     TEXT_ NOT NULL,
  kind          TEXT_ NOT NULL,
  severity      TEXT_ NOT NULL,
  title         TEXT_ NOT NULL,
  detail        JSON_,
  -- The compact hand-over for an unknown code defect (§17). Evidence
  -- only: symptom, timestamps, the route or worker, the likely module.
  -- Never a patch, because nothing here may write source.
  repair_packet JSON_,
  needs_human   BOOL_ NOT NULL DEFAULT 0,
  state         TEXT_ NOT NULL,
  occurrences   INT_ NOT NULL DEFAULT 1,
  detected_at   INT_ NOT NULL,
  last_seen_at  INT_ NOT NULL,
  updated_at    INT_ NOT NULL,
  acked_at      INT_,
  acked_by      TEXT_,
  resolved_at   INT_,
  reported_at   INT_
)"""

# What was done about it. Separate from the incident because one incident
# can be attempted several times, and because "detected" and "repaired"
# are different facts with different clocks.
TABLES["ops_repairs"] = """
CREATE TABLE IF NOT EXISTS ops_repairs (
  id            PK_,
  incident_id   INT_,
  playbook      TEXT_ NOT NULL,
  subsystem     TEXT_ NOT NULL,
  issue         TEXT_ NOT NULL,
  severity      TEXT_ NOT NULL,
  action        TEXT_ NOT NULL,
  previous_state TEXT_,
  new_state     TEXT_,
  -- REPAIRED means the action ran. VERIFIED means a separate check proved
  -- the new state. They are two columns because a repair that "succeeds"
  -- without changing anything is the exact failure §51 asks to be tested.
  verification_result TEXT_,
  verified      BOOL_ NOT NULL DEFAULT 0,
  attempts      INT_ NOT NULL DEFAULT 1,
  duration_ms   INT_,
  repair_version INT_ NOT NULL,
  status        TEXT_ NOT NULL,
  detected_at   INT_,
  created_at    INT_ NOT NULL,
  reported_at   INT_
)"""

# One audit of the dashboard. A run is also the JOB: a browser run that
# no runner has claimed sits here PENDING, which is how "the PC is off"
# stays distinguishable from "it passed".
TABLES["ops_qa_runs"] = """
CREATE TABLE IF NOT EXISTS ops_qa_runs (
  id            PK_,
  run_key       TEXT_ NOT NULL UNIQUE,
  kind          TEXT_ NOT NULL,
  release       TEXT_,
  trigger       TEXT_ NOT NULL,
  state         TEXT_ NOT NULL,
  routes_total  INT_,
  routes_checked INT_,
  passed        INT_,
  warned        INT_,
  failed        INT_,
  viewports     JSON_,
  detail        JSON_,
  why           TEXT_,
  runner        TEXT_,
  lease_until   INT_,
  created_at    INT_ NOT NULL,
  started_at    INT_,
  finished_at   INT_
)"""

# One problem on one route at one width. Fingerprinted so the same
# overflow found every six hours is one finding that is still open,
# rather than a table that grows until nobody reads it.
TABLES["ops_qa_findings"] = """
CREATE TABLE IF NOT EXISTS ops_qa_findings (
  id            PK_,
  fingerprint   TEXT_ NOT NULL UNIQUE,
  run_id        INT_,
  route         TEXT_ NOT NULL,
  viewport      INT_,
  kind          TEXT_ NOT NULL,
  severity      TEXT_ NOT NULL,
  problem       TEXT_ NOT NULL,
  evidence      JSON_,
  screenshot    TEXT_,
  state         TEXT_ NOT NULL,
  occurrences   INT_ NOT NULL DEFAULT 1,
  first_seen_at INT_ NOT NULL,
  last_seen_at  INT_ NOT NULL,
  resolved_at   INT_,
  qa_version    INT_ NOT NULL
)"""


# ---------------------------------------------------------------------------
# RayTrack 2.0 -- the wallet-first alpha engine.  docs/RAYTRACK_OBJECTIVE.md
# ---------------------------------------------------------------------------
#
# ADDITIVE, and deliberately so. None of this replaces a table: `trades` stays
# the canonical trade record, `wallets` stays the identity registry, and
# `wallet_status` keeps its own vocabulary for the old wallet screens. The
# specification is explicit -- prefer existing canonical data, do not create a
# duplicate copy of a trade -- so nothing here stores a trade. What these
# tables hold is the PRODUCT's view: who is tracked and why, which tokens that
# made interesting, and what happened next.
#
# Two rules run through all of it:
#
#   * PROVENANCE OVER SCORES. Every promotion, retirement, watch and candidate
#     records WHY, on what evidence, from which state. "Do not reduce this to
#     one opaque wallet score" is a requirement, not a preference: an operator
#     who cannot see why a wallet is tracked cannot correct it.
#   * ARCHIVED IS NOT DELETED. Every lifecycle here ends in a state, never in
#     a DELETE. History is the product.

# The wallet universe: who is tracked, how they got here, and what state they
# are in. Identity still lives in `wallets`; this is the PRODUCT's opinion of
# that wallet.
#
# Separate from `wallet_status` on purpose. That table has its own vocabulary
# and its own screens, and overloading it would mean one column meaning two
# things depending on who wrote it -- the exact drift `audit/worth.py` exists
# to prevent, one table further down.
TABLES["wallet_universe"] = """
CREATE TABLE IF NOT EXISTS wallet_universe (
  chain             TEXT_ NOT NULL,
  address           TEXT_ NOT NULL,
  name              TEXT_,
  -- SEED | TRACKING | PROBATION | PROMOTED | PAUSED | RETIRED
  status            TEXT_ NOT NULL DEFAULT 'SEED',
  -- manual | import | discovery | archaeology | top_traders | legacy
  -- (a promoted candidate's comes from its found_reason:
  -- wallet_import.universe_source)
  source            TEXT_ NOT NULL DEFAULT 'manual',
  first_observed    INT_,
  last_observed     INT_,
  tracking_started_at INT_,
  probation_until   INT_,
  promoted_at       INT_,
  retired_at        INT_,
  paused_at         INT_,
  -- Where this wallet came from, when it was found rather than given.
  found_via_token   TEXT_,
  found_reason      TEXT_,
  added_by          INT_,
  notes             TEXT_,
  created_at        INT_ NOT NULL,
  updated_at        INT_ NOT NULL,
  UNIQUE (chain, address)
)"""

# Measured wallet performance, one row per window.
#
# NOT on the universe row. A metric is a measurement with a window and a
# sample, and folding it into the identity row would make "win rate" a fact
# about the wallet rather than a fact about a window of its history -- which
# is how a wallet with three trades ends up next to one with three hundred.
# `sample` and `coverage` are stored beside every figure for the same reason.
TABLES["wallet_metrics"] = """
CREATE TABLE IF NOT EXISTS wallet_metrics (
  chain             TEXT_ NOT NULL,
  address           TEXT_ NOT NULL,
  -- recent | 7d | 30d | all
  -- NOT `window`: that is a reserved word in Postgres, and this store is
  -- written once in SQLite's spelling and translated. See data-store.md.
  span              TEXT_ NOT NULL,
  trades            INT_ NOT NULL DEFAULT 0,
  buys              INT_ NOT NULL DEFAULT 0,
  sells             INT_ NOT NULL DEFAULT 0,
  unique_tokens     INT_ NOT NULL DEFAULT 0,
  winning_tokens    INT_ NOT NULL DEFAULT 0,
  hits_2x           INT_ NOT NULL DEFAULT 0,
  hits_5x           INT_ NOT NULL DEFAULT 0,
  hits_10x          INT_ NOT NULL DEFAULT 0,
  hits_20x          INT_ NOT NULL DEFAULT 0,
  win_rate          REAL_,
  usual_win_multiple  REAL_,
  median_win_multiple REAL_,
  best_multiple     REAL_,
  average_entry_mc  REAL_,
  early_entry_rate  REAL_,
  average_hold_sec  INT_,
  realized_pnl_usd  REAL_,
  -- measured | partial | unknown.  Never a number pretending to be measured.
  pnl_state         TEXT_,
  sample            INT_ NOT NULL DEFAULT 0,
  coverage          REAL_,
  trader_type       TEXT_,
  specialization    JSON_,
  computed_at       INT_ NOT NULL,
  PRIMARY KEY (chain, address, span)
)"""

# Each measured wallet's stored quality verdict (`data/wallet_verdicts.py`).
#
# Written by the wallet-alpha clock (`services/wallet_evaluator`), READ by the
# alert path in one primary-key lookup -- so an alert can name a proven wallet
# without replaying its ledger. The verdicts are kept as separate columns,
# never a score (`services/wallet_quality`). One row per wallet, upserted:
# it grows with the universe, not per event. Dormant wallets keep theirs.
TABLES["wallet_verdicts"] = """
CREATE TABLE IF NOT EXISTS wallet_verdicts (
  chain             TEXT_ NOT NULL,
  wallet            TEXT_ NOT NULL,
  evidence_state    TEXT_,
  trader_quality    TEXT_,
  signal_quality    TEXT_,
  data_confidence   TEXT_,
  characteristics   JSON_,
  concerns          JSON_,
  behaviour         TEXT_,
  why               TEXT_,
  -- Lifetime realised PnL in USD as the ledger measured it; NULL when it
  -- could not be (unknown, not zero). realised_state says how complete.
  realised_usd      REAL_,
  realised_state    TEXT_,
  graded_positions  INT_,
  coverage_mode     TEXT_,
  history_complete  BOOL_ NOT NULL DEFAULT 0,
  -- "trade count:newest trade ts" the verdict was reached over; a different
  -- mark is new evidence and the next pass re-assesses.
  evidence_mark     TEXT_,
  quality_version   INT_ NOT NULL,
  assessed_at       INT_ NOT NULL,
  -- The separate dimensions (sections 23/25/29), each its own column and
  -- none derived from another: FOLLOW / WATCH / DO_NOT_FOLLOW / UNPROVEN
  -- with its basis and one-line why; the LIFETIME quality ladder without
  -- the form gates; the RECENT form (STRONG..WEAK, QUIET, UNKNOWN); and
  -- CURRENT activity. NULL on a row written before they existed.
  follow_state      TEXT_,
  follow_basis      TEXT_,
  follow_why        TEXT_,
  lifetime_quality  TEXT_,
  recent_form       TEXT_,
  activity_state    TEXT_,
  -- STICKY DORMANCY (the 2026-10-11 brief: dormant wallets are kept for
  -- good, whatever their quality). `characteristics` is replaced whole on
  -- every assessment, so a wallet that traded again lost its DORMANT mark
  -- and with it every protection `registry.known_dormant` gives. The first
  -- and newest assessment that called it DORMANT; never cleared by `put`.
  dormant_first_at  INT_,
  dormant_last_at   INT_,
  -- When this wallet was FIRST judged: written by the INSERT half of the
  -- upsert only, so a re-assessment never moves it. NULL on a row judged
  -- before the column existed -- unknown, never backfilled from
  -- assessed_at (that would make every old wallet look newly found to the
  -- roster card's "newly judged" count).
  first_assessed_at INT_,
  -- The POSITION win rate (`wallet_overview._win_record`: graded completed
  -- positions closed at a profit), lifetime and over 90 days, with the 90
  -- days' graded count. NULL when the window was refused or held fewer than
  -- WIN_RATE_MIN_GRADED graded positions: no figure, never 0%.
  win_rate_pct      REAL_,
  win_rate_90d_pct  REAL_,
  graded_90d        INT_,
  -- The 14-day form (`wallet_quality.cold_form`): graded positions closed
  -- in the last 14 days, the share won, their realised P&L, and whether
  -- that is COLD (>= 6 graded, < 25% won, realised < 0). NULL = the window
  -- was not measured: unknown, never warm and never cold.
  cold_14d          BOOL_,
  form_14d_graded   INT_,
  form_14d_win_pct  REAL_,
  form_14d_realised_usd REAL_,
  PRIMARY KEY (chain, wallet)
)"""

# The GOOD-WALLET ROSTER (`services/wallet_roster.py`): one row per wallet
# PROMOTED to the Good Wallets roster. It is a category over the one wallet
# store (wallets + wallet_verdicts), never a second wallet list. MEMBERSHIP
# IS PERMANENT (owner, 2026-10-14, master prompt 6.2: "NEVER automatically
# remove a promoted wallet"): no verdict sweep, rules wave, build, cleanup
# or retention deletes a row; only the owner's manual removal does
# (`wallet_roster_manual`). `label` / `reason` are the quality word and why
# it earned its place, kept current while it meets the rule. `lapsed_*`
# is the stored warning while it does NOT: since when (the first pass that
# found it under the rule, kept across passes), the word `judge` gave and
# its why -- all NULL again once it meets the rule. `lapsed_basis` says
# what `lapsed_at` IS: NULL = the pass that first found it under the rule
# (a start date), 'added_back' = the owner added it back already under the
# rule and no start is known (the review: an add-back printed "since
# <today>" for a wallet under the rule for ten days). Bounded by the
# population.
TABLES["wallet_roster"] = """
CREATE TABLE IF NOT EXISTS wallet_roster (
  chain         TEXT_ NOT NULL,
  wallet        TEXT_ NOT NULL,
  entered_at    INT_ NOT NULL,
  label         TEXT_,
  reason        TEXT_,
  updated_at    INT_ NOT NULL,
  lapsed_at     INT_,
  lapsed_label  TEXT_,
  lapsed_why    TEXT_,
  lapsed_basis  TEXT_,
  -- When the owner first opened its wallet page since it joined: NULL is
  -- "new" on Good wallets (owner, 2026-10-27). A re-join is a new row.
  opened_at     INT_,
  PRIMARY KEY (chain, wallet)
)"""

# The owner's MANUAL roster actions (master prompt 6.2): one row per wallet
# ever removed from Good Wallets by hand, its CURRENT state -- `removed` 1
# while it is off and must never be re-added automatically, 0 once it was
# added back -- with who, when and the optional note of each side, and the
# roster row it took away (`label`, `reason`, `entered_at`, and its stored
# warning `lapsed_*`) so a removal destroys nothing: an add-back reuses the
# warning's start, and `entered_at` is the FIRST promotion's, never
# overwritten by a later removal (the review: the add-back time replaced
# it, and the promotion event that also had it is pruned at six months).
# Every action is ALSO a `wallet_roster_events` row (kind 'manual',
# `actor`), the change log. Written only by `data/repo.py`; bounded by the
# population, kept for good.
TABLES["wallet_roster_manual"] = """
CREATE TABLE IF NOT EXISTS wallet_roster_manual (
  chain          TEXT_ NOT NULL,
  wallet         TEXT_ NOT NULL,
  removed        BOOL_ NOT NULL DEFAULT 1,
  removed_at     INT_ NOT NULL,
  removed_by     TEXT_,
  removed_note   TEXT_,
  restored_at    INT_,
  restored_by    TEXT_,
  restored_note  TEXT_,
  label          TEXT_,
  reason         TEXT_,
  entered_at     INT_,
  updated_at     INT_ NOT NULL,
  lapsed_at      INT_,
  lapsed_label   TEXT_,
  lapsed_why     TEXT_,
  lapsed_basis   TEXT_,
  PRIMARY KEY (chain, wallet)
)"""

# Every change to the roster: a wallet ADDED to or REMOVED from the good
# category, with the quality word before and after and why. `silent` marks a
# change made while the verdicts were being re-assessed under new rules, or
# before the roster's first complete build -- recorded, never announced.
# `announced_at` is stamped only once ops delivery ACCEPTED the digest card.
# Key columns are NOT NULL; grows per change, so `retention` keeps 180 days.
TABLES["wallet_roster_events"] = """
CREATE TABLE IF NOT EXISTS wallet_roster_events (
  id            PK_,
  chain         TEXT_ NOT NULL,
  wallet        TEXT_ NOT NULL,
  -- ADDED | REMOVED
  change        TEXT_ NOT NULL,
  ts            INT_ NOT NULL,
  before_label  TEXT_,
  after_label   TEXT_,
  why           TEXT_,
  silent        BOOL_ NOT NULL DEFAULT 0,
  announced_at  INT_,
  -- promoted | demoted (| quiet) | manual: the classification decided when
  -- the change was written, so a card never re-labels it from a later
  -- verdict. NULL on rows written before the column (`legacy_quiet`).
  -- Since permanent membership (2026-10-14) a REMOVED is only ever manual;
  -- demoted / quiet rows are history and render as they were.
  kind          TEXT_,
  -- Who made a MANUAL change ('dashboard'); NULL for the automatic ones.
  actor         TEXT_
)"""

# The ONE human label for a wallet (section 38). Keyed by the address alone:
# an EVM address is the same wallet on every EVM chain, and Solana and EVM
# spellings cannot collide; `family` is 'solana' or 'evm'.
# Before this a name lived only inside one person's /add list, so a card in
# another room, the dashboard and the exports all printed a bare address.
# One row per named wallet, upserted; it needs no bound in data/retention.py.
# `family` leads the key the way chain leads every other address key.
TABLES["wallet_nicknames"] = """
CREATE TABLE IF NOT EXISTS wallet_nicknames (
  family    TEXT_ NOT NULL,
  address   TEXT_ NOT NULL,
  nickname  TEXT_ NOT NULL,
  set_by    TEXT_,
  set_at    INT_ NOT NULL,
  PRIMARY KEY (family, address)
)"""

# Every state change a wallet makes, with the evidence that caused it.
#
# Append-only. "Why is this wallet promoted" must be answerable months later,
# and a status column alone answers "what" and never "why".
TABLES["wallet_lifecycle_events"] = """
CREATE TABLE IF NOT EXISTS wallet_lifecycle_events (
  id           PK_,
  chain        TEXT_ NOT NULL,
  address      TEXT_ NOT NULL,
  ts           INT_ NOT NULL,
  from_status  TEXT_,
  to_status    TEXT_ NOT NULL,
  why          TEXT_,
  evidence     JSON_,
  actor        TEXT_
)"""

# A wallet the system found and has not yet decided about.
#
# Deliberately not the same thing as a tracked wallet: the specification says
# "do not instantly track every buyer". A candidate is a proposal with its
# evidence attached, and promotion is a separate, recorded act.
TABLES["wallet_candidates"] = """
CREATE TABLE IF NOT EXISTS wallet_candidates (
  id                PK_,
  chain             TEXT_ NOT NULL,
  address           TEXT_ NOT NULL,
  -- PENDING | PROMOTED | REJECTED | INSUFFICIENT
  state             TEXT_ NOT NULL DEFAULT 'PENDING',
  found_via_token   TEXT_,
  found_reason      TEXT_,
  winner_appearances JSON_,
  early_entries     INT_,
  win_rate          REAL_,
  usual_multiple    REAL_,
  trader_type       TEXT_,
  token_types       JSON_,
  sample            INT_ NOT NULL DEFAULT 0,
  coverage          REAL_,
  decided_at        INT_,
  decided_why       TEXT_,
  created_at        INT_ NOT NULL,
  updated_at        INT_ NOT NULL,
  UNIQUE (chain, address)
)"""

# A token the product is watching, whatever put it there.
#
# ONE row per (chain, token) by constraint. A token bought by a tracked wallet
# and then manually `/watch`ed is ONE watch with two reasons, not two watches
# that both fire -- the same accumulation rule the investigation queue learned.
TABLES["token_watches"] = """
CREATE TABLE IF NOT EXISTS token_watches (
  id                PK_,
  chain             TEXT_ NOT NULL,
  token             TEXT_ NOT NULL,
  symbol            TEXT_,
  -- TRACKED_WALLET_BUY | RADAR_DISCOVERY | MANUAL_WATCH | SCAN
  reason            TEXT_ NOT NULL,
  -- DISCOVERED | WATCHING | ACTIVE | MILESTONE | WINNER | PAUSED | ARCHIVED
  status            TEXT_ NOT NULL DEFAULT 'DISCOVERED',
  started_at        INT_ NOT NULL,
  expires_at        INT_,
  archived_at       INT_,
  first_tracked_wallet TEXT_,
  first_tracked_buy_ts INT_,
  last_activity_ts  INT_,
  tracked_wallets   INT_ NOT NULL DEFAULT 0,
  tracked_capital_usd REAL_,
  first_mc          REAL_,
  latest_mc         REAL_,
  peak_mc           REAL_,
  current_liquidity REAL_,
  holders           INT_,
  volume_24h        REAL_,
  token_age_sec     INT_,
  dex               TEXT_,
  pool              TEXT_,
  token_type        TEXT_,
  -- The highest milestone reached: 2x | 5x | 10x | 20x
  milestone         TEXT_,
  milestone_at      INT_,
  priority          INT_ NOT NULL DEFAULT 0,
  extended_count    INT_ NOT NULL DEFAULT 0,
  -- Set once the watch closes: WINNER | FADED | ARCHIVED_QUIET | UNKNOWN
  outcome           TEXT_,
  chat_id           INT_,
  -- When this winner's first buyers were last dug for, and how it went
  -- (OK | PARTIAL | FAILED | RATE_LIMITED | UNSUPPORTED | GAVE_UP): one
  -- excavation per winner, retried only after a failure, and only up to
  -- `wallet_import.EXCAVATE_MAX_ATTEMPTS` digs (the count, and the last
  -- outcome's reason, beside it).
  excavated_at      INT_,
  excavation        TEXT_,
  excavation_attempts INT_,
  excavation_why    TEXT_,
  created_at        INT_ NOT NULL,
  updated_at        INT_ NOT NULL,
  UNIQUE (chain, token)
)"""

# Which tracked wallets are in a watched token, and on what terms.
#
# This is what makes section 10 possible: five wallets in one token is ONE
# prominent card with a total, not five identical alerts.
TABLES["token_watch_wallets"] = """
CREATE TABLE IF NOT EXISTS token_watch_wallets (
  watch_id      INT_ NOT NULL,
  chain         TEXT_ NOT NULL,
  token         TEXT_ NOT NULL,
  wallet        TEXT_ NOT NULL,
  first_buy_ts  INT_,
  first_buy_usd REAL_,
  first_buy_mc  REAL_,
  last_action_ts INT_,
  last_action   TEXT_,
  total_buy_usd REAL_,
  total_sell_usd REAL_,
  trade_count   INT_ NOT NULL DEFAULT 0,
  -- whale / dormant / fresh / smart_money, as the judges saw it AT THE TIME
  tags          JSON_,
  PRIMARY KEY (chain, token, wallet)
)"""

# What happened to a watch, in order.
#
# The archive/extension history the token detail page shows, and the evidence
# behind a milestone. A watch that was extended four times should be able to
# say what justified each one -- "do not repeatedly extend forever without a
# reason" is only checkable if the reasons were written down.
TABLES["token_watch_events"] = """
CREATE TABLE IF NOT EXISTS token_watch_events (
  id         PK_,
  watch_id   INT_ NOT NULL,
  ts         INT_ NOT NULL,
  -- opened | extended | milestone | wallet_joined | archived | paused
  -- | resumed | evaluated | outcome
  kind       TEXT_ NOT NULL,
  detail     TEXT_,
  mc         REAL_,
  liquidity  REAL_,
  holders    INT_,
  data       JSON_
)"""

# Winner archaeology: who actually got in first.
TABLES["winner_buyers"] = """
CREATE TABLE IF NOT EXISTS winner_buyers (
  id         PK_,
  chain      TEXT_ NOT NULL,
  token      TEXT_ NOT NULL,
  buy_rank   INT_ NOT NULL,
  wallet     TEXT_ NOT NULL,
  buy_ts     INT_,
  mc         REAL_,
  liquidity  REAL_,
  amount_usd REAL_,
  -- Which read produced this, so a thin result is not mistaken for a thorough
  -- one: trades | helius | provider | unknown
  source     TEXT_,
  outcome    TEXT_,
  found_at   INT_ NOT NULL,
  UNIQUE (chain, token, wallet)
)"""

# Top Traders from Plays: one row per wallet per play (token) per source.
#
# A PLAY is a token a wallet was found on because of how it did there: a
# /toptraders candidate (role `trader`, its full record ON THAT TOKEN) or an
# early buyer of a winner (role `early_buyer`, entry only -- its P&L there is
# NULL, never 0, because nothing priced it). Before this the per-token rows
# lived only in `discovery_runs.stages` JSON and the sightings' evidence, so
# "who traded strongly on several plays" had nothing to GROUP BY.
# Every key column is NOT NULL: a NULL in the unique key would make two rows
# distinct and turn ON CONFLICT off (ops.md). Upserts COALESCE. It grows per
# wallet x play, so `retention.prune_wallet_plays` bounds it -- and never
# takes a dormant wallet's rows, a strong play or a repeat trader's.
TABLES["wallet_plays"] = """
CREATE TABLE IF NOT EXISTS wallet_plays (
  id             PK_,
  chain          TEXT_ NOT NULL,
  wallet         TEXT_ NOT NULL,
  token          TEXT_ NOT NULL,
  -- TOP_TRADERS | WINNER_EXCAVATION (the registry sources)
  source         TEXT_ NOT NULL,
  -- trader | early_buyer
  role           TEXT_ NOT NULL,
  symbol         TEXT_,
  run_id         INT_,
  -- trader: rank by total P&L on the token (realised + the open bag at
  -- the walk's price; realised alone before 2026-10-10); early_buyer: buy
  -- order
  rank           INT_,
  -- order of its first buy among the token's buyers; NULL when the read
  -- did not reach the launch
  entry_rank     INT_,
  entry_ts       INT_,
  exit_ts        INT_,
  avg_entry_usd  REAL_,
  avg_exit_usd   REAL_,
  -- average entry over the lowest price read (1.0 = bought the low)
  entry_vs_low   REAL_,
  -- average exit as % of the highest price read
  exit_capture   REAL_,
  invested_usd   REAL_,
  realised_usd   REAL_,
  -- the open bag at the walk's mark (the median of its newest few
  -- real-sized priced trades) minus its cost; NULL
  -- when it holds nothing, or any of the bag's cost was unpriced
  unrealised_usd REAL_,
  -- what the rank used: realised + unrealised, over the halves known;
  -- NULL when neither is (counted, never ranked)
  total_usd      REAL_,
  -- realised | unrealised | realised+unrealised
  pnl_basis      TEXT_,
  return_pct     REAL_,
  hold_seconds   INT_,
  still_holding  BOOL_,
  -- % of its priced sales that realised a profit
  consistency    REAL_,
  trades         INT_,
  confidence     TEXT_,
  strong         BOOL_ NOT NULL DEFAULT 0,
  evidence       JSON_,
  -- when promote_pass turned this play into a candidate: once per play
  proposed_at    INT_,
  found_at       INT_ NOT NULL,
  updated_at     INT_ NOT NULL,
  UNIQUE (chain, wallet, token, source)
)"""

# Contracts waiting to be re-scanned, one at a time.
#
# Asked for with a screenshot of forty-one previously-scanned tokens: "I
# want to scan them all at one time, or maybe add to queue do something
# about it." A queue rather than "all at once", because stage 1 of a
# discovery run reads holders from a provider -- forty-one of those in
# parallel is the spike this whole product is built to avoid, and the
# rate limit it would earn is shared with the watcher's alert path.
#
# UNIQUE (chain, token) so queueing the same contract twice is one entry
# rather than two scans of the same thing. A finished row is KEPT until
# cleared: "scanned 12 minutes ago, failed, here is why" is a different
# answer from an empty queue.
TABLES["discovery_queue"] = """
CREATE TABLE IF NOT EXISTS discovery_queue (
  id           PK_,
  chain        TEXT_ NOT NULL,
  token        TEXT_ NOT NULL,
  symbol       TEXT_,
  state        TEXT_ NOT NULL,
  requested_at INT_ NOT NULL,
  requested_by TEXT_,
  started_at   INT_,
  finished_at  INT_,
  run_id       INT_,
  error        TEXT_,
  job_id       INT_,
  outcome      TEXT_,
  retryable    INT_,
  attempts     INT_,
  next_at      INT_,
  holders      INT_,
  holders_read INT_,
  mode         TEXT_,
  UNIQUE (chain, token)
)"""

# Rescan all / Queue selected as ONE persistent JOB (owner, 2026-10-14
# master prompt 3.3-3.4): what was asked, what was skipped and why, and --
# once it ends -- the frozen summary. The contracts themselves are
# `discovery_queue` rows carrying `job_id` (their `outcome` is the
# `services/scan_outcome` code, `attempts` / `next_at` the bounded retry);
# progress is computed from those rows and the linked walks on every read,
# so a reload or a restart shows the same job, and a job whose rows are
# all finished is never shown running. `skipped_detail` = {reason: count}
# plus a few examples; `summary` is written once, when the job ends, so a
# later job reusing a contract's row cannot rewrite this one's history.
# `resumed_at` is when Retry last resumed it: elapsed and the ETA count from
# there, never across the original run's day-old rows.
TABLES["discovery_jobs"] = """
CREATE TABLE IF NOT EXISTS discovery_jobs (
  id             PK_,
  kind           TEXT_ NOT NULL,
  state          TEXT_ NOT NULL,
  requested_by   TEXT_,
  created_at     INT_ NOT NULL,
  finished_at    INT_,
  cancelled_at   INT_,
  resumed_at     INT_,
  asked          INT_,
  total          INT_,
  skipped        INT_,
  skipped_detail JSON_,
  summary        JSON_,
  mode           TEXT_,
  meta           JSON_
)"""

# ---- scantraders ----
# Every /scan and dashboard Discovery run on a Solana token also walks that
# token's top 30 historical traders (`services/top_traders_queue.py`). One
# walk at a time (the Helius key it spends is the alert path's), so a
# request that arrives while another walk runs WAITS here, durably, and is
# drained one at a time -- never dropped, never two at once. The row is
# also the link both ways: which discovery run asked, and which walk
# answered it (`walk_run_id`, a TOPTRADERS discovery_runs row; a walk of
# the same token inside REUSE_SECONDS is reused, `reused=1`).
# UNIQUE (chain, discovery_run_id), NOT NULL: one request per run (a run
# has one chain, and every key here names its chain first), so recording
# a scan twice cannot queue a second walk.
TABLES["top_traders_requests"] = """
CREATE TABLE IF NOT EXISTS top_traders_requests (
  id               PK_,
  discovery_run_id INT_ NOT NULL,
  chain            TEXT_ NOT NULL,
  token            TEXT_ NOT NULL,
  origin           TEXT_ NOT NULL,
  identity         JSON_,
  state            TEXT_ NOT NULL,
  requested_at     INT_ NOT NULL,
  started_at       INT_,
  finished_at      INT_,
  walk_run_id      INT_,
  reused           BOOL_ NOT NULL DEFAULT 0,
  error            TEXT_,
  pool             JSON_,
  depth            TEXT_,
  UNIQUE (chain, discovery_run_id)
)"""
# `pool` is the asking scan's pool decision (`top_traders.pool_for`: 30, or
# 100 above a verified $50M market cap, with its reason). A queued ask
# carries it so the walk that answers it -- riders included -- is walked at
# the largest pool asked. NULL on a request stored before the rule (= 30).
# `depth` is 'full' for a "Read the full history" ask (the 2026-10-15 Cali
# report: origin FULL_HISTORY, `discovery_run_id` = the PARTIAL WALK it was
# pressed on -- one ask per walk); NULL = the standard walk. The walk that
# answers is walked at the deepest depth any rider asked.

# ---- recent checkup ----
# The wallet page's Run recent checkup (`services/wallet_checkup.py`, owner
# 2026-10-14 section 9): ONE row per wallet ever checked, upserted -- it
# grows with the wallets somebody pressed the button on, never per press,
# so it needs no bound in `retention`. `result` is the LATEST checkup
# whatever its state (a blocked or partial one included, so the page says
# what happened after a reload); the CHECKPOINT -- `read_ts` (when that
# checkup read the chain: the next one's period starts there), `through_ts`
# (newest trade the store held: the next one's trade window starts after
# it), `through_ref` (the history read's newest signature), `max_trade_id`
# and `snapshot` (the ledger figures the next checkup is diffed against) --
# moves on a complete checkup (`ok_at` with it), or as a BASELINE (a first
# checkup that read only part) / past an UNREAD GAP no later read covers,
# each said in its result; a blocked, failed, busy or plain partial one
# keeps it, so no checkup claims a period it did not read. `stretches`
# (JSON list, NULL = none yet) is the checkup's OWN record of history it
# learned nobody read -- a refresh short of the mark leaves no gap in the
# backfill row -- carried by every later checkup until one of its own reads
# covers it (the fifth review); written only by a checkup that finished.
TABLES["wallet_checkups"] = """
CREATE TABLE IF NOT EXISTS wallet_checkups (
  chain         TEXT_ NOT NULL,
  wallet        TEXT_ NOT NULL,
  state         TEXT_ NOT NULL,
  stage         TEXT_,
  started_at    INT_ NOT NULL,
  finished_at   INT_,
  result        JSON_,
  ok_at         INT_,
  read_ts       INT_,
  through_ts    INT_,
  through_ref   TEXT_,
  max_trade_id  INT_,
  snapshot      JSON_,
  runs          INT_ NOT NULL DEFAULT 0,
  stretches     JSON_,
  PRIMARY KEY (chain, wallet)
)"""
INDEXES = [
    # RayTrack 2.0. Each serves a query the engine makes on every pass: the
    # activity worker asks "is this wallet tracked", the watch worker asks
    # "which watches are due", and the dashboard asks for both by status.
    "CREATE INDEX IF NOT EXISTS ix_wuniverse_status ON wallet_universe(status, chain)",
    "CREATE INDEX IF NOT EXISTS ix_wuniverse_probation ON wallet_universe(status, probation_until)",
    "CREATE INDEX IF NOT EXISTS ix_wmetrics_span ON wallet_metrics(span, computed_at)",
    # The evaluator's TTL sweep and the dashboard's "how old are verdicts".
    "CREATE INDEX IF NOT EXISTS ix_wverdicts_assessed ON wallet_verdicts(assessed_at)",
    # The roster card's "new from scans and plays" read: verdicts first
    # judged since the last accepted card.
    "CREATE INDEX IF NOT EXISTS ix_wverdicts_first ON wallet_verdicts(first_assessed_at)",
    # The roster digest's pending read, the dashboard's latest changes and
    # the 180-day bound; and one wallet's own history of changes.
    "CREATE INDEX IF NOT EXISTS ix_roster_ev_pending ON wallet_roster_events(announced_at, silent, id)",
    "CREATE INDEX IF NOT EXISTS ix_roster_ev_ts ON wallet_roster_events(ts)",
    "CREATE INDEX IF NOT EXISTS ix_roster_ev_wallet ON wallet_roster_events(chain, wallet, ts)",
    "CREATE INDEX IF NOT EXISTS ix_wlifecycle_wallet ON wallet_lifecycle_events(chain, address, ts)",
    "CREATE INDEX IF NOT EXISTS ix_wcand_state ON wallet_candidates(state, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_twatch_status ON token_watches(status, expires_at)",
    "CREATE INDEX IF NOT EXISTS ix_twatch_activity ON token_watches(last_activity_ts)",
    "CREATE INDEX IF NOT EXISTS ix_twatch_reason ON token_watches(reason, status)",
    "CREATE INDEX IF NOT EXISTS ix_tww_wallet ON token_watch_wallets(chain, wallet)",
    "CREATE INDEX IF NOT EXISTS ix_twe_watch ON token_watch_events(watch_id, ts)",
    "CREATE INDEX IF NOT EXISTS ix_winbuy_token ON winner_buyers(chain, token, buy_rank)",
    "CREATE INDEX IF NOT EXISTS ix_winbuy_wallet ON winner_buyers(chain, wallet)",
    # Top Traders from Plays: the page's newest-first list, a token's plays,
    # and promote_pass's scan. A wallet's plays (repeat traders) are a seek
    # on the UNIQUE (chain, wallet, token, source) key, so no index of its own.
    "CREATE INDEX IF NOT EXISTS ix_plays_found ON wallet_plays(source, found_at)",
    "CREATE INDEX IF NOT EXISTS ix_plays_token ON wallet_plays(chain, token)",
    "CREATE INDEX IF NOT EXISTS ix_plays_strong ON wallet_plays(strong, updated_at)",
    # A chain's recent TRADER plays (`wallet_backfill.scan_refill`, every
    # 10 minutes): no index led with role or recency, so each refill scanned
    # the table -- 8.3 s holding the store lock (2026-10-27).
    "CREATE INDEX IF NOT EXISTS ix_plays_trader_recent ON wallet_plays(chain, updated_at, wallet) WHERE role='trader'",

    # Operations. Each one serves a query the supervisor, the delivery
    # gate or the dashboard actually makes -- the routing resolver reads
    # routes by destination on every signal, and the Command Centre reads
    # open incidents on every poll.
    "CREATE INDEX IF NOT EXISTS ix_ndest_kind ON notification_destinations(kind, authorized)",
    "CREATE INDEX IF NOT EXISTS ix_nroute_dest ON notification_routes(destination_id, family)",
    "CREATE INDEX IF NOT EXISTS ix_nroute_family ON notification_routes(family, mode)",
    "CREATE INDEX IF NOT EXISTS ix_opsdel_created ON ops_deliveries(created_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsdel_state ON ops_deliveries(state, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsdel_group ON ops_deliveries(coalesce_group, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsdel_cat ON ops_deliveries(category, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsdel_thread ON ops_deliveries(destination_id, thread, id)",
    "CREATE INDEX IF NOT EXISTS ix_opsinc_state ON ops_incidents(state, severity, last_seen_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsinc_sub ON ops_incidents(subsystem, last_seen_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsrep_created ON ops_repairs(created_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsrep_inc ON ops_repairs(incident_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsqa_state ON ops_qa_runs(state, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsqa_kind ON ops_qa_runs(kind, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsqaf_state ON ops_qa_findings(state, last_seen_at)",
    "CREATE INDEX IF NOT EXISTS ix_opsqaf_run ON ops_qa_findings(run_id)",

    # Nansen. Every one of these serves a lookup the enrichment ladder
    # makes before it decides whether to spend a request.
    "CREATE INDEX IF NOT EXISTS ix_nfact_subject ON nansen_facts(chain, subject, name)",
    "CREATE INDEX IF NOT EXISTS ix_nfact_endpoint ON nansen_facts(endpoint, retrieved_at)",
    "CREATE INDEX IF NOT EXISTS ix_nfact_fresh ON nansen_facts(name, retrieved_at)",
    "CREATE INDEX IF NOT EXISTS ix_nlabel_addr ON nansen_labels(chain, address)",
    "CREATE INDEX IF NOT EXISTS ix_nlabel_smart ON nansen_labels(chain, is_smart_money)",
    "CREATE INDEX IF NOT EXISTS ix_ncall_endpoint ON nansen_calls(endpoint, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_ncall_at ON nansen_calls(created_at)",
    "CREATE INDEX IF NOT EXISTS ix_nrecon_subject ON nansen_reconciliations(chain, subject, field)",
    "CREATE INDEX IF NOT EXISTS ix_nrecon_state ON nansen_reconciliations(state, computed_at)",
    "CREATE INDEX IF NOT EXISTS ix_wallets_chain ON wallets(chain)",
    "CREATE INDEX IF NOT EXISTS ix_tokens_chain ON tokens(chain)",
    "CREATE INDEX IF NOT EXISTS ix_tx_chain_ts ON transactions(chain, ts)",
    "CREATE INDEX IF NOT EXISTS ix_transfers_token ON token_transfers(chain, token, ts)",
    "CREATE INDEX IF NOT EXISTS ix_trades_wallet ON trades(chain, wallet, ts)",
    "CREATE INDEX IF NOT EXISTS ix_trades_token ON trades(chain, token, ts)",
    "CREATE INDEX IF NOT EXISTS ix_possnap ON position_snapshots(chain, wallet, token, ts)",
    "CREATE INDEX IF NOT EXISTS ix_wclass_label ON wallet_classifications(label)",
    "CREATE INDEX IF NOT EXISTS ix_targets_active ON watch_targets(active, chain, token)",
    "CREATE INDEX IF NOT EXISTS ix_wevents_token ON watch_events(chain, token, ts)",
    "CREATE INDEX IF NOT EXISTS ix_wevents_wallet ON watch_events(chain, wallet, ts)",
    "CREATE INDEX IF NOT EXISTS ix_alerts_token ON alerts(chain, token, triggered_at)",
    "CREATE INDEX IF NOT EXISTS ix_alerts_type ON alerts(alert_type, triggered_at)",
    "CREATE INDEX IF NOT EXISTS ix_perf_due ON alert_performance(status, due_ts)",
    "CREATE INDEX IF NOT EXISTS ix_tokensnap ON token_performance_snapshots(chain, token, ts)",
    # Forward returns: the aggregate's per-wallet read and the retention cap
    # (newest first per wallet), and the open-capture re-check queue.
    "CREATE INDEX IF NOT EXISTS ix_fwdret_wallet ON buy_forward_returns(chain, wallet, buy_ts)",
    "CREATE INDEX IF NOT EXISTS ix_fwdret_capture ON buy_forward_returns(capture_state, capture_checked_at)",
    "CREATE INDEX IF NOT EXISTS ix_tralert_wallet ON tracked_alerts(chain, wallet, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_tralert_token ON tracked_alerts(chain, token, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_tralert_thread ON tracked_alerts(chat_id, chain, wallet, token, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_tralert_kind ON tracked_alerts(kind, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_tralert_ts ON tracked_alerts(created_at)",
    "CREATE INDEX IF NOT EXISTS ix_entryout_wallet ON tracked_entry_outcomes(chain, wallet, entry_ts)",
    "CREATE INDEX IF NOT EXISTS ix_entryout_token ON tracked_entry_outcomes(chain, token, entry_ts)",
    "CREATE INDEX IF NOT EXISTS ix_entryout_state ON tracked_entry_outcomes(state, updated_at)",
    # The Signal Scoreboard reads every tracked buy of its window by time.
    "CREATE INDEX IF NOT EXISTS ix_entryout_ts ON tracked_entry_outcomes(entry_ts)",
    "CREATE INDEX IF NOT EXISTS ix_perfday_day ON wallet_perf_daily(day)",
    # The candle retention keeps the most recently fetched tokens.
    "CREATE INDEX IF NOT EXISTS ix_candlestate_fetched ON token_candle_state(fetched_at)",
    "CREATE INDEX IF NOT EXISTS ix_dqueue_state ON discovery_queue(state, requested_at)",
    # A job's contracts, read on every Discovery poll (`discovery_queue.status`).
    "CREATE INDEX IF NOT EXISTS ix_dqueue_job ON discovery_queue(job_id, state)",
    # ---- scantraders ---- the drain's "oldest waiting", and the Discovery
    # list's "tokens a discovery request walked".
    "CREATE INDEX IF NOT EXISTS ix_ttreq_state ON top_traders_requests(state, requested_at)",
    "CREATE INDEX IF NOT EXISTS ix_ttreq_token ON top_traders_requests(chain, token)",
    "CREATE INDEX IF NOT EXISTS ix_ttreq_run ON top_traders_requests(discovery_run_id)",
    "CREATE INDEX IF NOT EXISTS ix_ttreq_walk ON top_traders_requests(walk_run_id)",
    "CREATE INDEX IF NOT EXISTS ix_activity_ts ON user_activity(ts)",
    "CREATE INDEX IF NOT EXISTS ix_commands_ts ON commands(ts)",
    "CREATE INDEX IF NOT EXISTS ix_commands_user ON commands(telegram_id, ts)",
    "CREATE INDEX IF NOT EXISTS ix_usage_ts ON api_usage(ts)",
    "CREATE INDEX IF NOT EXISTS ix_usage_source ON api_usage(source, ts)",
    "CREATE INDEX IF NOT EXISTS ix_cache_expiry ON cache_entries(expires_at)",
    "CREATE INDEX IF NOT EXISTS ix_prices_token ON prices(chain, token, ts)",
    # The (chain, dst) and (chain, src) pair that used to live here is gone:
    # `ix_funding_dst_ts` and `ix_funding_src_ts` below start with the same
    # columns and answer everything those two did. See DROPPED_INDEXES, which
    # removes them from stores that already built them.
    "CREATE INDEX IF NOT EXISTS ix_rel_a ON wallet_relationships(chain, wallet_a)",
    "CREATE INDEX IF NOT EXISTS ix_rel_b ON wallet_relationships(chain, wallet_b)",
    # The operator list groups by id; the cleanup reads one run's rows and
    # discovery effectiveness groups by first source.
    "CREATE INDEX IF NOT EXISTS ix_wop_operator ON wallet_operators(operator_id)",
    "CREATE INDEX IF NOT EXISTS ix_wop_computed ON wallet_operators(computed_at)",
    "CREATE INDEX IF NOT EXISTS ix_wclasses_run ON wallet_classes(run_id, class)",
    "CREATE INDEX IF NOT EXISTS ix_wclasses_source ON wallet_classes(first_source, first_seen_at)",
    "CREATE INDEX IF NOT EXISTS ix_wcleanup_created ON wallet_cleanup_runs(created_at)",
    "CREATE INDEX IF NOT EXISTS ix_cluster_members ON cluster_members(chain, wallet)",
    "CREATE INDEX IF NOT EXISTS ix_profiles_computed ON wallet_profiles(computed_at)",
    "CREATE INDEX IF NOT EXISTS ix_trades_wallet_token ON trades(chain, wallet, token, ts)",
    # Asked by every "did a high score actually do better" question, which
    # is the one this table exists for.
    "CREATE INDEX IF NOT EXISTS ix_intel_signal ON alert_intel(signal_score)",
    "CREATE INDEX IF NOT EXISTS ix_intel_wallet ON alert_intel(chain, wallet)",
    # The scan diff reads the most recent row for one room and one token,
    # which is exactly this index and nothing else.
    "CREATE INDEX IF NOT EXISTS ix_scansnap ON scan_snapshots(chat_id, chain, token, ts)",
    # "which follow-ups are worth sending and have not been sent".
    "CREATE INDEX IF NOT EXISTS ix_followup_send ON alert_followups(notified, significant)",
    # The worker's only question every minute: is anything due? Ordered by the
    # timestamp so an idle bot with a hundred subscriptions still reads none.
    "CREATE INDEX IF NOT EXISTS ix_tracking_due ON tracking(status, next_check_ts)",
    # "is this token tracked in this room", asked by the notification gate on
    # every follow-up checkpoint and by every card that prints TRACKING: OFF.
    "CREATE INDEX IF NOT EXISTS ix_tracking_token ON tracking(chain, token, status)",
    "CREATE INDEX IF NOT EXISTS ix_tracking_chat ON tracking(chat_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_trackcheck_ts ON tracking_checks(tracking_id, ts)",
    # "show me the runs for this contract, newest first" -- the Discovery
    # page's history panel, and the only query it makes on open.
    "CREATE INDEX IF NOT EXISTS ix_drun_token ON discovery_runs(chain, token, started_at)",
    "CREATE INDEX IF NOT EXISTS ix_drun_started ON discovery_runs(started_at)",
    # v26: Scan History filters by source and by who asked, newest first.
    "CREATE INDEX IF NOT EXISTS ix_drun_source ON discovery_runs(source, started_at)",
    "CREATE INDEX IF NOT EXISTS ix_drun_tg ON discovery_runs(telegram_id, started_at)",
    # v57: holder scans RUNNING now, read on every Discovery poll
    # (`wallet_discovery.running_scans`) and by the stale-run sweep
    # (`close_interrupted`): a handful of rows out of every run ever.
    "CREATE INDEX IF NOT EXISTS ix_drun_status ON discovery_runs(status, id)",
    # The results table, ordered the way the page reads it: qualified first,
    # best rank first, for one run.
    "CREATE INDEX IF NOT EXISTS ix_dwallet_run ON discovery_wallets(run_id, excluded, rank)",
    # "every run that has ever seen this wallet" -- the cross-token evidence
    # SS18 is built on, and the reason a wallet page can show its own history.
    "CREATE INDEX IF NOT EXISTS ix_dwallet_wallet ON discovery_wallets(chain, wallet, observed_at)",


    # The permanent wallet record. Every one of these answers a question the
    # dashboard asks on a list page, where an unindexed scan is the difference
    # between a page and a timeout.
    #
    # "everything we know about this wallet, newest first" -- the wallet
    # dossier, and the discovery trail on it.
    "CREATE INDEX IF NOT EXISTS ix_obs_wallet ON wallet_observations(chain, wallet, observed_at)",
    # "which wallets did this token teach us about" -- the token page and the
    # per-token export, and the reason unwatching cannot be allowed to cascade.
    "CREATE INDEX IF NOT EXISTS ix_obs_token ON wallet_observations(chain, token, observed_at)",
    # The live feed and "what did we discover today", which is a scan of the
    # newest rows across every wallet.
    "CREATE INDEX IF NOT EXISTS ix_obs_recent ON wallet_observations(observed_at)",
    # "how did wallets found by dormant alerts do" -- the question the whole
    # discovery-value idea rests on.
    "CREATE INDEX IF NOT EXISTS ix_obs_source ON wallet_observations(source, observed_at)",
    "CREATE INDEX IF NOT EXISTS ix_obs_alert ON wallet_observations(alert_id)",
    # The `fresh` ranking's predicate. It was two leading-wildcard LIKEs,
    # one of them over a JSON blob, which is the one shape no index can
    # answer; `is_fresh` is written with the row and this is how it is read.
    "CREATE INDEX IF NOT EXISTS ix_obs_fresh "
    "ON wallet_observations(is_fresh, observed_at)",
    # The candidate queue and the watcher list, both filtered by status first.
    "CREATE INDEX IF NOT EXISTS ix_wstatus_status ON wallet_status(status, changed_at)",
    "CREATE INDEX IF NOT EXISTS ix_wstatus_events ON wallet_status_events(chain, wallet, changed_at)",
    "CREATE INDEX IF NOT EXISTS ix_watchers_status ON wallet_watchers(status, next_check_ts)",
    "CREATE INDEX IF NOT EXISTS ix_obslabel_wallet ON observation_labels(chain, wallet)",
    # Leaderboards sort on these, and a sort without an index reads the table.
    "CREATE INDEX IF NOT EXISTS ix_wallets_discovery ON wallets(discovery_value)",
    "CREATE INDEX IF NOT EXISTS ix_wallets_seen ON wallets(last_seen)",
    # The daily worker's only question every minute: is a report owed, and to
    # whom. Status first because the common answer is "none are pending".
    "CREATE INDEX IF NOT EXISTS ix_dailyrep_due ON daily_reports(status, next_try_ts)",
    # "what is the newest period this room has been sent", for /dailyreport
    # status and for deciding whether the current period is already covered.
    "CREATE INDEX IF NOT EXISTS ix_dailyrep_chat ON daily_reports(chat_id, period_start)",
    # The 24h window scan: every alert this room got since a cutoff. Without
    # it the report reads the whole alerts table once per tracked chat.
    "CREATE INDEX IF NOT EXISTS ix_alerts_chat_ts ON alerts(chat_id, triggered_at)",
    # "alerts in the last N hours" across every room: the Command Centre's
    # count and trend, the alerts list's time filter and repo.overview. The
    # two indexes above both lead with another column, so each of those read
    # the whole table.
    "CREATE INDEX IF NOT EXISTS ix_alerts_ts ON alerts(triggered_at)",

    # v24. The wallet intelligence page asks five questions about ONE wallet,
    # and every one of them was a table scan.
    #
    # "what arrived at this wallet, and what left it" -- the transfer and
    # airdrop sections. `ix_transfers_token` leads with the token, so a
    # per-wallet read could not use it.
    "CREATE INDEX IF NOT EXISTS ix_transfers_to ON token_transfers(chain, to_address, ts)",
    "CREATE INDEX IF NOT EXISTS ix_transfers_from ON token_transfers(chain, from_address, ts)",
    # One wallet's transfers out of ONE token: `wallet_ledger.bag_around`,
    # read on every webhook leg. By (chain, from_address) alone it walked a
    # busy wallet's every transfer of every token, ~2 s a leg on the event
    # loop (the loop watchdog, 2026-10-21, while the site stopped answering).
    "CREATE INDEX IF NOT EXISTS ix_transfers_from_token ON token_transfers(chain, from_address, token, ts)",
    # The tokens a batch of wallets SENT (`wallet_ledger.transfers_out`, every
    # ledger batch). By `ix_transfers_from` it visited each wallet's every
    # transfer of every kind in a 2M-row table to keep the `transfer_out`
    # ones: 17.99 s holding the store lock while All wallets loaded (owner,
    # 2026-10-27: "certain pages load very slow"). Partial and covering, so
    # the read never touches the table.
    "CREATE INDEX IF NOT EXISTS ix_transfers_out ON token_transfers(chain, from_address, ts, token, amount_ui, to_address, tx_hash, log_index) WHERE kind='transfer_out'",
    # The storage audit's duplicate count (`store.measure_duplicates`) asks
    # only for the rows whose nullable key column IS NULL, and nothing
    # indexed them: a scan of 1.2M funding edges holding the store lock for
    # half a minute (2026-10-27). Partial, so each holds only those rows.
    "CREATE INDEX IF NOT EXISTS ix_funding_nohash ON funding_edges(chain, src, dst, tx_hash) WHERE tx_hash IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_wevents_nohash ON watch_events(chain, token, wallet, tx_hash, kind) WHERE tx_hash IS NULL",
    # NULL-SAFE TRANSFER KEY (2026-10-25): the table's UNIQUE key holds two
    # nullable columns, and NULLs are distinct in a unique key, so a
    # transfer with an unknown counterparty was inserted on every
    # re-delivery (203 extra rows). This one reads NULL as ''; the writers
    # use a target-less ON CONFLICT DO NOTHING so it is the one that fires.
    # Built after `migrate.dedupe_token_transfers` folds what got in.
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_transfers_nullsafe ON token_transfers("
    "chain, tx_hash, log_index, token, (COALESCE(from_address, '')), "
    "(COALESCE(to_address, '')))",
    # "who funded this wallet, newest first". The existing pair stops at the
    # address, so the ordering was a sort of everything that address ever did.
    "CREATE INDEX IF NOT EXISTS ix_funding_dst_ts ON funding_edges(chain, dst, ts)",
    "CREATE INDEX IF NOT EXISTS ix_funding_src_ts ON funding_edges(chain, src, ts)",
    # "every alert this wallet has been in". The primary key is
    # (alert_id, chain, wallet), so asking by wallet read the whole table --
    # on a page that also asks for its trades, its transfers and its funding.
    # With alert_id last (2026-10-21, the review): `repo.wallet_past` reads
    # a wallet's newest alerts by id, and on (chain, wallet) alone its
    # LIMIT came after joining and sorting EVERY row of a busy wallet (one
    # per room) under the store lock. Supersedes ix_alertwallets_wallet.
    "CREATE INDEX IF NOT EXISTS ix_alertwallets_wallet_id ON alert_wallets(chain, wallet, alert_id)",
    # "how many transactions of this wallet have we actually seen", which is
    # what the coverage panel reports rather than guessing from trades.
    "CREATE INDEX IF NOT EXISTS ix_tx_signer ON transactions(chain, signer, ts)",
    # A deployer is four roles (SOURCE_OF_TRUTH: "The deployer is four roles").
    # The wallet page asks about all of them, and only `deployer` was indexed.

    # "WHICH CHAINS HAS THIS WALLET TRADED ON", which is the one question
    # that cannot name a chain -- finding the OTHER chains is the whole
    # point of it. Every other index on `trades` leads with `chain`, so the
    # planner could only SCAN: `wallet_dna.dna()` and `behaviour()` each
    # read the entire `ix_trades_wallet` index end to end, and both are in
    # the wallet page's default sections, so one page load walked every
    # trade in a 5.4 GB store twice -- holding the single connection's lock
    # while it did, which is why opening one wallet slowed everything else.
    "CREATE INDEX IF NOT EXISTS ix_trades_wallet_any ON trades(wallet, chain, ts)",

    # v25. The backfill worker's only question: what is the most urgent job
    # that is due. State first because nearly every row is finished.
    "CREATE INDEX IF NOT EXISTS ix_backfill_queue ON wallet_backfills(state, priority, requested_ts)",

    # --- From the full-dashboard audit: sorts and lookups with no index.
    #
    # /activity and the Command Centre both ORDER BY these and neither
    # column was indexed, so the two busiest read paths in the product
    # sorted a whole table to show twenty rows.
    "CREATE INDEX IF NOT EXISTS ix_wevents_ts ON watch_events(ts)",
    "CREATE INDEX IF NOT EXISTS ix_targets_started ON watch_targets(started_ts)",
    "CREATE INDEX IF NOT EXISTS ix_targets_active ON watch_targets(active)",
    # `_attach_wallet_facts` filters `wallets` by ADDRESS alone, and the
    # only index on that table leads with `chain` -- so every ranking
    # full-scanned it. Keeping the lookup address-first is right (the
    # caller has addresses from several chains at once); it just needed
    # an index that matches.
    "CREATE INDEX IF NOT EXISTS ix_wallets_address ON wallets(address)",

    # ------------------------------------------------------------ v35 --
    # THREE TABLES THAT EVERY QUERY SCANNED.
    #
    # `positions` has a primary key of (chain, wallet, token), which covers
    # every `WHERE chain=? AND wallet=?` read -- most of this file's. It
    # does NOT cover the two that matter on a polled page:
    #
    #   * the token side (`WHERE chain=? AND token=?`), which every
    #     per-token page asks;
    #   * the rankings, which filter `closed_ts >= ?` or `opened_ts >= ?`
    #     and GROUP BY (chain, wallet) -- a full aggregate of the table
    #     behind a window the page offers five of.
    #
    # `users` had NO index at all beyond its primary key, and the Users
    # page orders the whole table by `last_seen`.
    "CREATE INDEX IF NOT EXISTS ix_positions_token "
    "ON positions(chain, token)",
    "CREATE INDEX IF NOT EXISTS ix_positions_closed "
    "ON positions(chain, closed_ts)",
    "CREATE INDEX IF NOT EXISTS ix_positions_opened "
    "ON positions(chain, opened_ts)",
    "CREATE INDEX IF NOT EXISTS ix_users_seen ON users(last_seen)",
    # Dormancy is filtered on this and nothing covered it.
    "CREATE INDEX IF NOT EXISTS ix_alertintel_dormancy ON alert_intel(dormancy_confidence)",

    # ------------------------------------------------- the home page's counts --
    # `wallet_intel.counts()` is on the Command Centre's path and ran five
    # COUNT(*) passes, three of which no index could serve.
    #
    #   * `wallet_scores` has a primary key of (chain, wallet, kind), and
    #     the bot count filters on `kind` alone -- the leading-column rule
    #     again, so every home page scanned the whole table to count bots.
    #   * `wallets.first_observed_ts` is the "discovered in 24h" filter and
    #     nothing covered it.
    #   * `wallets.discovery_count` is the "observed" filter. It was written
    #     `COALESCE(discovery_count,0) > 0`, which no index can serve and
    #     which means exactly what `discovery_count > 0` means -- NULL > 0
    #     is not true on either backend.
    "CREATE INDEX IF NOT EXISTS ix_wscores_kind ON wallet_scores(kind, score)",
    "CREATE INDEX IF NOT EXISTS ix_wallets_first_seen ON wallets(first_observed_ts)",
    "CREATE INDEX IF NOT EXISTS ix_wallets_disc_count ON wallets(discovery_count)",
    # The worker's deferred rebuilds (`repo.rebuild_due_positions`) find
    # the few marked rows without a pass over every position. Partial: only
    # a marked row is in it (both backends take the WHERE).
    "CREATE INDEX IF NOT EXISTS ix_positions_rebuild_due "
    "ON positions(rebuild_due) WHERE rebuild_due IS NOT NULL",
]


def current_version() -> int | None:
    row = engine.one("SELECT value FROM schema_meta WHERE key='schema_version'")
    if not row:
        return None
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return None

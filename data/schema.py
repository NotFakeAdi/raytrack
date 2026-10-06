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
SCHEMA_VERSION = 48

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
    # SHADOW was the only mode it ever ran in, no alert could read it, and
    # the DEX radar replaced what it was for.
    "agent_evaluations",        # child rows first; SQLite does not care,
    "agent_evidence",           # but a reader following the FKs will
    "agent_tool_calls",
    "agent_investigations",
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
    # AN EXACT DUPLICATE OF THE UNIQUE CONSTRAINT, on the largest table in
    # the store. `deployments` declares `UNIQUE (chain, token)`, which
    # SQLite backs with an index of its own, and this one indexed the same
    # two columns in the same order -- 1.2M rows of 44-character Solana
    # mints stored a second time for a plan no query can distinguish.
    # Measured at roughly 84MB, and `deployments` is 844MB of a 2,542MB
    # file to begin with.
    #
    # Verified on 120,000 seeded rows before removing it: the point lookup
    # ALREADY preferred the constraint's index, the three-role MULTI-INDEX
    # OR is untouched, and the `(chain, token) IN (...)` form -- the only
    # read that used this one -- moves to the constraint index and stays a
    # COVERING INDEX seek at the same 0.02ms.
    "ix_deploy_token",          # superseded by UNIQUE (chain, token)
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

# log_index is part of the key and defaults to -1 for Solana, which has no such
# thing. Without it a transaction touching one token twice would collapse to
# one row and the second leg would vanish.
TABLES["transaction_events"] = """
CREATE TABLE IF NOT EXISTS transaction_events (
  id        PK_,
  chain     TEXT_ NOT NULL,
  tx_hash   TEXT_ NOT NULL,
  log_index INT_ NOT NULL DEFAULT -1,
  kind      TEXT_ NOT NULL,
  address   TEXT_,
  payload   JSON_,
  ts        INT_,
  UNIQUE (chain, tx_hash, log_index, kind)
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

TABLES["swaps"] = """
CREATE TABLE IF NOT EXISTS swaps (
  id         PK_,
  chain      TEXT_ NOT NULL,
  tx_hash    TEXT_ NOT NULL,
  log_index  INT_ NOT NULL DEFAULT -1,
  pool       TEXT_,
  wallet     TEXT_,
  token_in   TEXT_,
  token_out  TEXT_,
  amount_in  REAL_,
  amount_out REAL_,
  usd        REAL_,
  ts         INT_,
  venue      TEXT_,
  UNIQUE (chain, tx_hash, log_index)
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

TABLES["watchlists"] = """
CREATE TABLE IF NOT EXISTS watchlists (
  id         PK_,
  chat_id    INT_ NOT NULL,
  name       TEXT_,
  created_ts INT_ NOT NULL,
  UNIQUE (chat_id, name)
)"""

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

# DEAD SINCE .165, kept only so an old volume still migrates. The ONE scan
# ledger is `discovery_runs`: a Telegram /scan writes it through the
# `record_scan` hook, a dashboard run through the POST route. Nothing writes
# this table and NOTHING MAY READ IT -- four surfaces did, and each one
# reported zero scans while the bot was running them all day. If you are
# reaching for a scan here, you want `discovery_runs`.
TABLES["scans"] = """
CREATE TABLE IF NOT EXISTS scans (
  id           PK_,
  chain        TEXT_ NOT NULL,
  token        TEXT_ NOT NULL,
  telegram_id  INT_,
  chat_id      TEXT_,
  holders_read INT_,
  notable      INT_,
  duration_ms  INT_,
  ok           BOOL_,
  error        TEXT_,
  params       JSON_,
  ts           INT_ NOT NULL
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

# ------------------------------------------------------- deployment intel --
#
# One row per deployment the chain-wide feed showed us, whether or not it was
# ever interesting. Storing the boring ones is the point: "has this wallet
# ever deployed before" is answerable only from a record that kept the
# deployments nobody alerted on, and a table holding only the alerts would
# answer "first-ever deploy" wrong for every wallet whose earlier launches
# were unremarkable.
#
# It is SEPARATE from `contracts`, which is a cache of what an explorer says
# about a contract address. This is an event: a thing that happened at a time,
# with a deployer attached and a data-quality verdict on that attachment.
# Folding them together would make `checked_at` mean two things.
TABLES["deployments"] = """
CREATE TABLE IF NOT EXISTS deployments (
  id            PK_,
  chain         TEXT_ NOT NULL,
  token         TEXT_ NOT NULL,
  pool          TEXT_,
  symbol        TEXT_,
  name          TEXT_,
  deployer      TEXT_,
  deploy_tx     TEXT_,
  deployed_at   INT_,
  detected_at   INT_ NOT NULL,
  source        TEXT_ NOT NULL,
  kind          TEXT_,
  deployer_via  TEXT_,
  -- Nullable, and deliberately without a DEFAULT. NULL is "we have not
  -- resolved this one", which is what lets COALESCE leave an earlier good
  -- verdict alone when a later read fails. With NOT NULL DEFAULT 'unknown'
  -- the re-read wrote the literal string, and the whole upsert then failed
  -- the constraint -- so a provider having a bad minute stopped the row's
  -- liquidity and market cap updating too. Readers treat NULL as unknown.
  quality       TEXT_,
  factory       TEXT_,
  fdv_usd       REAL_,
  liq_usd       REAL_,
  -- FREE. GeckoTerminal's new_pools row carries `volume_usd.h24` and
  -- `price_change_percentage.h24` in the SAME response that gives us
  -- fdv and liquidity, and `_shape` discarded both -- so the radar's
  -- volume bound could only ever answer "quiet (no volume_24h in the
  -- listing)" and a price-change bound was written off as needing a
  -- provider call per token. It needs no call at all. NULL where the
  -- feed did not carry it, which `passes` treats as unknown.
  vol24h_usd    REAL_,
  change24h_pct REAL_,
  -- NOT free, unlike the four above. The launch feed we sweep
  -- (GeckoTerminal's new_pools) carries no socials at all; DexScreener's
  -- pair row does, in `info`, and `audit/market` has parsed them for
  -- years without anywhere to put them. So these are filled only by a
  -- market read that actually happened -- a watch sweep or somebody
  -- pressing "Read now" -- and are NULL on every row nobody has read.
  --
  -- `socials_at` IS THE POINT OF THIS GROUP. Without it, NULL in
  -- `twitter` means both "this token has no X account" and "nobody has
  -- ever looked", and a filter cannot tell those apart -- the "unknown
  -- is not zero" rule, with a column per axis to get wrong. It holds
  -- the time of the last SUCCESSFUL read, so NULL here is the only
  -- thing that means unchecked, and a read that found nothing stamps
  -- it while leaving the three URLs NULL.
  website       TEXT_,
  twitter       TEXT_,
  telegram      TEXT_,
  socials_at    INT_,
  stage         INT_ NOT NULL DEFAULT 1,
  excluded      TEXT_,
  exclude_detail TEXT_,
  UNIQUE (chain, token)
)"""

# One row per deployment we actually judged worth a card, frozen at alert
# time. Separate from `deployments` for the same reason `alert_intel` is
# separate from `alerts`: this holds what the scorer knew THEN, and must never
# acquire a column that could name a future fact. The outcome of a deployment
# belongs beside the token's performance, not here.
# Where the chain-wide log scan got to, per chain.
#
# The mint feed reads a block RANGE, so it needs to remember where it stopped
# or a restart either re-reads a day of blocks or skips whatever landed while
# the process was down. §39 asks for restart recovery and this is the whole of
# it: one row per chain, advanced only after the rows from that range are
# committed, so a crash mid-range re-reads rather than loses.
TABLES["deploy_cursors"] = """
CREATE TABLE IF NOT EXISTS deploy_cursors (
  chain       TEXT_ NOT NULL,
  source      TEXT_ NOT NULL,
  cursor_num  INT_,
  cursor_ts   INT_,
  updated_at  INT_ NOT NULL,
  note        TEXT_,
  PRIMARY KEY (chain, source)
)"""

TABLES["deployment_alerts"] = """
CREATE TABLE IF NOT EXISTS deployment_alerts (
  id             PK_,
  deployment_id  INT_ NOT NULL,
  chain          TEXT_ NOT NULL,
  token          TEXT_ NOT NULL,
  chat_id        INT_,
  trigger        TEXT_ NOT NULL,
  score          REAL_,
  band           TEXT_,
  deployer       TEXT_,
  deployer_worth REAL_,
  funder         TEXT_,
  funder_worth   REAL_,
  funding_usd    REAL_,
  funding_gap_s  INT_,
  dormancy_days  REAL_,
  dormancy_conf  REAL_,
  prior_deploys  INT_,
  evidence       JSON_,
  quality        TEXT_,
  sent_at        INT_ NOT NULL,
  message_id     INT_,
  -- Chain leads the key even though `deployment_id` already implies it:
  -- the schema's own test asserts that every key naming an address or a
  -- token names a chain first, and this table names both. The rule is worth
  -- more than the redundancy it costs -- weakening the guard so a new table
  -- could pass is how the guard stops catching the next one.
  UNIQUE (chain, deployment_id, chat_id, trigger)
)"""

# Settings are per chat, because two rooms watching the same chain want
# different floors -- and because a global setting is a setting one person can
# change for everybody. Defaults live in the service, not here: a DEFAULT in
# DDL is a second place the number is written, and the two drift.
TABLES["deployintel_settings"] = """
CREATE TABLE IF NOT EXISTS deployintel_settings (
  chat_id     INT_ NOT NULL,
  enabled     BOOL_ NOT NULL DEFAULT 0,
  chains      JSON_,
  triggers    JSON_,
  filters     JSON_,
  thresholds  JSON_,
  updated_at  INT_ NOT NULL,
  updated_by  INT_,
  PRIMARY KEY (chat_id)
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


# ------------------------------------------------ autonomous intelligence --
#
# The autonomous subsystem's OWN tables, and only the facts nothing else owns.
#
# Everything this engine reasons about already has a canonical owner and is
# read from it: deployments from `deployments`, wallet money from the ledger,
# funding from `funding_edges`, relationships from `wallet_relationships`,
# market from the market services, alert outcomes from `alert_performance`.
# What none of them holds is the engine's own working state -- what it has
# SEEN, what it is LOOKING at, what it DECIDED and why -- so that is all these
# four tables carry. A fifth table holding a second copy of a wallet's trades
# would be the failure this whole boundary exists to prevent.
#
# Prefixed `autonomous_` so the isolation is visible in a table listing, and
# so dropping the subsystem is dropping four tables and nothing else.

# One row per normalized event, whatever door it came in through.
#
# `event_key` is a DETERMINISTIC fingerprint of the underlying fact, not of
# the delivery: the same pool creation seen by the poller, then again by a
# retry after a restart, then again by a backfill, produces one key and
# therefore one row, one investigation and one decision. Without it a restart
# during a burst duplicates every downstream consequence, which is the failure
# mode the brief names first.
TABLES["autonomous_events"] = """
CREATE TABLE IF NOT EXISTS autonomous_events (
  id            PK_,
  event_key     TEXT_ NOT NULL UNIQUE,
  chain         TEXT_ NOT NULL,
  event_type    TEXT_ NOT NULL,
  ts            INT_ NOT NULL,
  observed_at   INT_ NOT NULL,
  block_or_slot INT_,
  tx_hash       TEXT_,
  log_index     INT_,
  wallet        TEXT_,
  counterparty  TEXT_,
  token         TEXT_,
  contract      TEXT_,
  pool          TEXT_,
  deployer      TEXT_,
  action        TEXT_,
  amount        REAL_,
  usd_value     REAL_,
  price_usd     REAL_,
  market_cap_usd REAL_,
  liquidity_usd REAL_,
  venue         TEXT_,
  launchpad     TEXT_,
  source        TEXT_ NOT NULL,
  confidence    TEXT_,
  data_state    TEXT_,
  priority      REAL_ NOT NULL DEFAULT 0,
  state         TEXT_ NOT NULL DEFAULT 'NEW',
  filtered_why  TEXT_,
  evidence      JSON_,
  seen_count    INT_ NOT NULL DEFAULT 1,
  last_seen_at  INT_
)"""

# The system's own watchers. NOT personal tracking: `personal.py` owns what a
# person asked to follow and this owns what the machine looks at on its own.
# Keeping them in separate tables is what makes "the engine must never
# subscribe a user" enforceable rather than a convention.
TABLES["autonomous_watchers"] = """
CREATE TABLE IF NOT EXISTS autonomous_watchers (
  watcher_id   TEXT_ PRIMARY KEY,
  name         TEXT_ NOT NULL,
  kind         TEXT_ NOT NULL,
  scope_type   TEXT_ NOT NULL,
  scope_id     TEXT_,
  chain        TEXT_,
  source       TEXT_,
  venue        TEXT_,
  event_types  JSON_,
  status       TEXT_ NOT NULL DEFAULT 'ACTIVE',
  config       JSON_,
  priority     INT_ NOT NULL DEFAULT 5,
  cooldown_s   INT_ NOT NULL DEFAULT 0,
  created_at   INT_ NOT NULL,
  updated_at   INT_ NOT NULL,
  last_seen_at INT_,
  last_error   TEXT_,
  cursor       TEXT_,
  next_check   INT_,
  events_seen  INT_ NOT NULL DEFAULT 0
)"""

# One investigation per subject, carried across observations.
#
# `next_check_at` is the whole of the self-follow-up: a candidate with
# insufficient evidence is not thrown away, it is scheduled. And the UNIQUE
# key means a second event about the same subject JOINS the investigation
# already open rather than starting a rival one -- the difference between an
# engine that accumulates evidence and one that keeps starting over.
TABLES["autonomous_investigations"] = """
CREATE TABLE IF NOT EXISTS autonomous_investigations (
  id             PK_,
  investigation_key TEXT_ NOT NULL UNIQUE,
  trigger_event_id  INT_,
  entity_type    TEXT_ NOT NULL,
  entity_id      TEXT_ NOT NULL,
  chain          TEXT_ NOT NULL,
  reason         TEXT_ NOT NULL,
  status         TEXT_ NOT NULL DEFAULT 'QUEUED',
  priority       REAL_ NOT NULL DEFAULT 0,
  cost_budget    INT_ NOT NULL DEFAULT 0,
  cost_spent     INT_ NOT NULL DEFAULT 0,
  created_at     INT_ NOT NULL,
  started_at     INT_,
  updated_at     INT_ NOT NULL,
  next_check_at  INT_,
  attempt_count  INT_ NOT NULL DEFAULT 0,
  observations   INT_ NOT NULL DEFAULT 0,
  evidence       JSON_,
  decision       TEXT_,
  decision_why   TEXT_,
  decided_at     INT_,
  alert_id       INT_,
  error          TEXT_
)"""

# What changed between one observation and the next. The "what changed?"
# engine reads nothing else: each row is a diff the worker already computed,
# so the answer never depends on re-deriving a past state that has moved.
TABLES["autonomous_checkpoints"] = """
CREATE TABLE IF NOT EXISTS autonomous_checkpoints (
  id          PK_,
  investigation_id INT_ NOT NULL,
  ts          INT_ NOT NULL,
  kind        TEXT_ NOT NULL,
  summary     TEXT_,
  changed     JSON_,
  snapshot    JSON_,
  cost        INT_ NOT NULL DEFAULT 0
)"""


# ---------------------------------------------------------------------------
# Pattern intelligence. What the bot has learned from its own observations.
# ---------------------------------------------------------------------------
#
# Additive and read by one package. Nothing outside `autonomous/patterns/`
# writes a row here, and nothing that decides an alert reads one unless the
# pattern has reached ACTIVE -- which is a state only validation on held-back
# observations can grant.

# One row per pattern PER VERSION. Never updated in a way that destroys the
# past reading.
#
# A pattern is a claim about the world, and the claim changes as evidence
# arrives: a funding-before-buy structure that looked strong over forty
# observations may be ordinary over four hundred. Overwriting the row would
# make "what did we believe in September" unanswerable, and the whole value of
# keeping patterns is being able to ask that later. So a material change
# closes the current version (`valid_to`) and opens the next, and the pair
# (pattern_key, version) is the identity. `pattern_key` is built from the
# predicate set, so the same combination rediscovered next week lands on the
# same lineage rather than forking a rival.
#
# Every rate here is NULLABLE on purpose. A pattern with no measured outcome
# has no rate; storing 0.0 would render as a measured failure, and this table
# is read by a page whose whole job is to say how much evidence there is.
TABLES["patterns"] = """
CREATE TABLE IF NOT EXISTS patterns (
  pattern_key     TEXT_ NOT NULL,
  version         INT_  NOT NULL DEFAULT 1,
  family          TEXT_ NOT NULL,
  entity_type     TEXT_ NOT NULL,
  chain           TEXT_,
  name            TEXT_ NOT NULL,
  description     TEXT_,
  predicates      JSON_ NOT NULL,
  status          TEXT_ NOT NULL DEFAULT 'DISCOVERED',
  quality         TEXT_,
  first_seen      INT_  NOT NULL,
  last_seen       INT_  NOT NULL,
  observations    INT_  NOT NULL DEFAULT 0,
  sample          INT_  NOT NULL DEFAULT 0,
  positive        INT_  NOT NULL DEFAULT 0,
  negative        INT_  NOT NULL DEFAULT 0,
  pattern_rate    REAL_,
  baseline_rate   REAL_,
  lift            REAL_,
  coverage        REAL_,
  median_outcome  REAL_,
  baseline_median REAL_,
  horizon         TEXT_,
  holdout_sample  INT_  NOT NULL DEFAULT 0,
  holdout_rate    REAL_,
  population      INT_  NOT NULL DEFAULT 0,
  valid_from      INT_  NOT NULL,
  valid_to        INT_,
  change_why      TEXT_,
  status_why      TEXT_,
  created_at      INT_  NOT NULL,
  updated_at      INT_  NOT NULL,
  PRIMARY KEY (pattern_key, version)
)"""

# One row per time a pattern was TRUE of an entity at a moment.
#
# `as_of` is the moment described and is part of the key, so a wallet matching
# the same pattern on three different days is three observations -- collapsing
# them would undercount exactly the recurrence a pattern exists to measure.
#
# `split` is the whole anti-overfitting argument. An observation is assigned
# to DISCOVERY or HOLDOUT deterministically from its own key, BEFORE any
# outcome is known, so a pattern cannot be validated on the observations that
# produced it. Assigning the split from a clock or a random number would make
# the assignment differ between runs and the holdout meaningless.
#
# `features` is what was true AT as_of, never now. Everything in it is read
# from an append-only source; a value read from a column that is updated in
# place is a fact from the future carrying a historical timestamp.
TABLES["pattern_observations"] = """
CREATE TABLE IF NOT EXISTS pattern_observations (
  id              PK_,
  observation_key TEXT_ NOT NULL UNIQUE,
  pattern_key     TEXT_ NOT NULL,
  chain           TEXT_ NOT NULL,
  entity_type     TEXT_ NOT NULL,
  entity_id       TEXT_ NOT NULL,
  as_of           INT_  NOT NULL,
  split           TEXT_ NOT NULL DEFAULT 'DISCOVERY',
  features        JSON_,
  outcome_pct     REAL_,
  outcome_basis   TEXT_,
  outcome_horizon TEXT_,
  outcome_at      INT_,
  outcome_state   TEXT_ NOT NULL DEFAULT 'NOT_COMPUTED',
  alert_id        INT_,
  created_at      INT_  NOT NULL
)"""

# A behavioural trait an entity has earned, with the measurement behind it.
#
# Multi-label by construction: the primary key includes the archetype, so a
# wallet is every trait it qualifies for and most wallets are none. Forcing
# one label per wallet would mean choosing between "enters early" and "takes
# profit", which are not alternatives.
TABLES["entity_archetypes"] = """
CREATE TABLE IF NOT EXISTS entity_archetypes (
  chain       TEXT_ NOT NULL,
  entity_type TEXT_ NOT NULL,
  entity_id   TEXT_ NOT NULL,
  archetype   TEXT_ NOT NULL,
  score       REAL_,
  sample      INT_  NOT NULL DEFAULT 0,
  quality     TEXT_,
  evidence    JSON_,
  first_seen  INT_  NOT NULL,
  last_seen   INT_  NOT NULL,
  PRIMARY KEY (chain, entity_type, entity_id, archetype)
)"""

# Something an entity did that its OWN history does not explain.
#
# UNUSUAL, and nothing more. `baseline` and `observed` are both stored so the
# row can always show its own arithmetic, and `sample` says how much history
# the baseline was built from -- a deviation from three observations is not a
# deviation, and a row that could not say so would be a finding invented from
# a short record.
TABLES["entity_anomalies"] = """
CREATE TABLE IF NOT EXISTS entity_anomalies (
  id          PK_,
  anomaly_key TEXT_ NOT NULL UNIQUE,
  chain       TEXT_ NOT NULL,
  entity_type TEXT_ NOT NULL,
  entity_id   TEXT_ NOT NULL,
  kind        TEXT_ NOT NULL,
  ts          INT_  NOT NULL,
  baseline    REAL_,
  observed    REAL_,
  deviation   REAL_,
  sample      INT_  NOT NULL DEFAULT 0,
  data_state  TEXT_ NOT NULL DEFAULT 'COMPUTED',
  why         TEXT_,
  evidence    JSON_,
  investigation_id INT_,
  created_at  INT_  NOT NULL
)"""

# Where each mining job reached.
#
# Its own table rather than `intel_cursors`, which is keyed per WALLET for the
# incremental profile jobs. A pattern job's position is per job and per chain,
# and squeezing it into a wallet-keyed table would mean inventing a fake
# wallet value -- the kind of shortcut that makes the next reader of either
# table wrong about what it holds.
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


# ------------------------------------------------ the learning layer (v30) --
#
# Training examples, the features that were true at one moment, and what
# happened afterwards. Six tables rather than one wide nullable row, because
# the four things being stored have four different lifecycles: an example is
# written once and never changes, its features are written once per schema
# version, its outcomes fill in over days as horizons close, and a prediction
# arrives later still from a model that did not exist when the example was
# made. One table holding all four would be rewritten on every horizon.
#
# NOTHING IN THIS GROUP DECIDES ANYTHING. No alert path reads it, no model
# here has an ACTIVE state, and the absence of one is deliberate.

# One moment, with every clock it has, kept apart.
#
# The columns look repetitive and are not: `chain_ts` is when the chain did
# it, `observed_ts` is when THIS BOT stored it, and on a backfilled row they
# are months apart. A dataset that keeps one column called "timestamp" has
# already decided that question wrongly and cannot be asked about it later.
TABLES["learning_examples"] = """
CREATE TABLE IF NOT EXISTS learning_examples (
  id              PK_,
  example_key     TEXT_ NOT NULL UNIQUE,
  dataset_version INT_ NOT NULL,
  chain           TEXT_ NOT NULL,
  origin          TEXT_ NOT NULL,
  origin_id       INT_,
  event_type      TEXT_,
  entity_type     TEXT_ NOT NULL,
  entity_id       TEXT_ NOT NULL,
  wallet          TEXT_,
  token           TEXT_,
  deployer        TEXT_,
  cluster_id      INT_,
  funding_src     TEXT_,
  as_of_world     TEXT_ NOT NULL,
  reference_ts    INT_ NOT NULL,
  chain_ts        INT_,
  observed_ts     INT_,
  processed_ts    INT_,
  investigated_ts INT_,
  decided_ts      INT_,
  alerted_ts      INT_,
  feature_ts      INT_,
  outcome_ts      INT_,
  matured_ts      INT_,
  signal_state    TEXT_,
  decision        TEXT_,
  label           TEXT_,
  eligibility     TEXT_ NOT NULL DEFAULT 'NOT_MATURE',
  eligibility_why TEXT_,
  data_state      TEXT_,
  split           TEXT_,
  split_method    TEXT_,
  feature_version INT_,
  provenance      JSON_,
  created_at      INT_ NOT NULL,
  updated_at      INT_ NOT NULL
)"""

# One family of features for one example. JSON because a feature family is a
# document with its own shape and its own coverage, and a column per feature
# would be a migration every time a builder learns a new one.
#
# `data_state` is per FAMILY, not per example: a token whose market history
# is complete and whose deployer is unknown is one example with two different
# answers, and a single flag would have to pick the flattering one.
TABLES["learning_features"] = """
CREATE TABLE IF NOT EXISTS learning_features (
  example_id      INT_ NOT NULL,
  family          TEXT_ NOT NULL,
  feature_version INT_ NOT NULL,
  as_of           INT_ NOT NULL,
  as_of_world     TEXT_ NOT NULL,
  data_state      TEXT_ NOT NULL,
  coverage        REAL_,
  sample          INT_,
  dropped         INT_,
  payload         JSON_ NOT NULL,
  provenance      JSON_,
  computed_at     INT_ NOT NULL,
  PRIMARY KEY (example_id, family, feature_version)
)"""

# What happened after T0, one row per (example, metric, horizon).
#
# `maturity` is the column that stops this table lying. A row may exist with
# no value at all: NOT_MATURE means the window has not closed, UNAVAILABLE
# means it closed and nothing would quote the token. Neither is zero, and a
# reader that filters on `value IS NOT NULL` gets a population conditioned on
# the token still being quotable -- which is itself an outcome.
TABLES["learning_outcomes"] = """
CREATE TABLE IF NOT EXISTS learning_outcomes (
  example_id   INT_ NOT NULL,
  family       TEXT_ NOT NULL,
  metric       TEXT_ NOT NULL,
  horizon      TEXT_ NOT NULL,
  value        REAL_,
  reference    REAL_,
  observed     REAL_,
  samples      INT_,
  maturity     TEXT_ NOT NULL,
  data_state   TEXT_ NOT NULL,
  source       TEXT_,
  reading_ts   INT_,
  due_ts       INT_ NOT NULL,
  measured_at  INT_,
  why          TEXT_,
  PRIMARY KEY (example_id, metric, horizon)
)"""

# A fitted model, and every number needed to know whether to believe it.
#
# There is no ACTIVE status. Nothing in this repository reads a prediction
# to decide anything, and a state that promised otherwise would be the one
# line of this schema somebody acts on.
TABLES["learning_models"] = """
CREATE TABLE IF NOT EXISTS learning_models (
  id               PK_,
  model_key        TEXT_ NOT NULL UNIQUE,
  name             TEXT_ NOT NULL,
  kind             TEXT_ NOT NULL,
  target           TEXT_ NOT NULL,
  target_kind      TEXT_ NOT NULL,
  horizon          TEXT_,
  version          INT_ NOT NULL DEFAULT 1,
  status           TEXT_ NOT NULL DEFAULT 'CANDIDATE',
  dataset_version  INT_ NOT NULL,
  feature_version  INT_ NOT NULL,
  split_method     TEXT_ NOT NULL,
  training_cutoff  INT_,
  train_n          INT_,
  validation_n     INT_,
  holdout_n        INT_,
  positive_n       INT_,
  base_rate        REAL_,
  features_used    JSON_,
  params           JSON_,
  metrics          JSON_,
  calibration      JSON_,
  refused_why      TEXT_,
  created_at       INT_ NOT NULL,
  updated_at       INT_ NOT NULL
)"""

# What a model said, before anything was known about whether it was right.
#
# Written once and never rewritten: the prediction and the outcome it is
# eventually judged against are separate rows joined by the example, so a
# model cannot be made to look better by a later pass touching its old
# predictions.
TABLES["learning_predictions"] = """
CREATE TABLE IF NOT EXISTS learning_predictions (
  id             PK_,
  model_id       INT_ NOT NULL,
  example_id     INT_ NOT NULL,
  model_key      TEXT_ NOT NULL,
  target         TEXT_ NOT NULL,
  horizon        TEXT_,
  reference_ts   INT_ NOT NULL,
  prediction     REAL_,
  probability    REAL_,
  band           TEXT_,
  feature_version INT_ NOT NULL,
  dataset_version INT_ NOT NULL,
  split          TEXT_,
  predicted_at   INT_ NOT NULL,
  outcome_value  REAL_,
  outcome_maturity TEXT_,
  evaluated_at   INT_,
  evaluation     TEXT_ NOT NULL DEFAULT 'PENDING',
  UNIQUE (model_id, example_id)
)"""

# One evaluation of one model, on one split, at one horizon.
#
# `sample` is NOT NULL on purpose. A metric without its denominator is the
# thing this whole layer exists to stop being printed.
TABLES["learning_evaluations"] = """
CREATE TABLE IF NOT EXISTS learning_evaluations (
  id           PK_,
  model_id     INT_ NOT NULL,
  model_key    TEXT_ NOT NULL,
  split        TEXT_ NOT NULL,
  horizon      TEXT_,
  target_kind  TEXT_ NOT NULL,
  sample       INT_ NOT NULL,
  positives    INT_,
  excluded     INT_,
  metrics      JSON_ NOT NULL,
  coverage     JSON_,
  split_method TEXT_,
  entity_split BOOL_,
  evaluated_at INT_ NOT NULL,
  UNIQUE (model_id, split, horizon)
)"""


# ------------------------------------------- scans and the case lab (v31) --
#
# THERE IS NO NEW SCAN TABLE. `discovery_runs` is already the one scan
# ledger -- Telegram and the dashboard both end in it, it carries the source,
# the identity, the counts and the market context frozen at scan time, and
# `discovery_wallets` holds the per-wallet verdict with its own `observed_at`.
# A second scan table would be a second answer to "what was scanned", which
# is the split this repo closed in `.165`.
#
# What was missing is the layer ABOVE: a shadow reading of one scan, and a
# place to keep the cases an operator wants investigated.

# One shadow assessment of one scan, from what was knowable when it ran.
#
# Nine axes rather than one score. A single number cannot say "the wallets
# look strong and the deployer is unknown", and a reader given one would
# supply the missing half themselves. `axes` is JSON because an axis is a
# document -- state, evidence, what was missing, the sample it rests on --
# and a column per axis would be a migration every time one learns a new
# kind of evidence.
TABLES["scan_assessments"] = """
CREATE TABLE IF NOT EXISTS scan_assessments (
  run_id        INT_ NOT NULL,
  chain         TEXT_ NOT NULL,
  token         TEXT_ NOT NULL,
  version       INT_ NOT NULL DEFAULT 1,
  reference_ts  INT_ NOT NULL,
  assessment    TEXT_ NOT NULL,
  headline      TEXT_,
  axes          JSON_ NOT NULL,
  favourable    JSON_,
  adverse       JSON_,
  unknown       JSON_,
  coverage      REAL_,
  sample        JSON_,
  data_state    TEXT_ NOT NULL,
  source        TEXT_,
  computed_at   INT_ NOT NULL,
  -- chain leads the key, as it does everywhere else in this store. `run_id`
  -- is already globally unique, so this is redundant on its own terms -- and
  -- a schema with one exception to "chain is part of identity" is a schema
  -- where the rule has stopped being one. `ix_scanassess_run` carries the
  -- lookups that go by run alone.
  PRIMARY KEY (chain, run_id, version)
)"""

# A contract an operator wants investigated, and what they say about it.
#
# `annotation` is a HUMAN CLAIM with provenance, never ground truth. It is
# deliberately kept out of every feature vector: a label applied today
# describes what somebody knows today, and letting it reach a snapshot of
# last month would be the purest form of the leak this whole layer exists
# to prevent.
TABLES["learning_cases"] = """
CREATE TABLE IF NOT EXISTS learning_cases (
  id             PK_,
  case_key       TEXT_ NOT NULL UNIQUE,
  chain          TEXT_ NOT NULL,
  token          TEXT_ NOT NULL,
  case_type      TEXT_ NOT NULL DEFAULT 'UNKNOWN_CASE',
  annotation     TEXT_,
  annotated_by   TEXT_,
  annotated_at   INT_,
  annotation_confidence TEXT_,
  external_reference TEXT_,
  status         TEXT_ NOT NULL DEFAULT 'IMPORTED',
  reconstructable TEXT_,
  why            TEXT_,
  scans          INT_,
  observations   INT_,
  first_observed INT_,
  last_observed  INT_,
  examples       INT_,
  trainable      INT_,
  outcome_coverage REAL_,
  assessment     TEXT_,
  evidence       JSON_,
  created_at     INT_ NOT NULL,
  updated_at     INT_ NOT NULL
)"""

# What the store actually holds about one case, row by row.
#
# Separate from the case so a re-run replaces the findings without touching
# the operator's annotation, and so "we found nothing" is a visible empty
# set rather than a case that looks un-run.
TABLES["learning_case_links"] = """
CREATE TABLE IF NOT EXISTS learning_case_links (
  case_id     INT_ NOT NULL,
  kind        TEXT_ NOT NULL,
  ref_id      INT_ NOT NULL,
  ref_ts      INT_,
  world       TEXT_,
  usable      TEXT_,
  why         TEXT_,
  linked_at   INT_ NOT NULL,
  PRIMARY KEY (case_id, kind, ref_id)
)"""


# ---------------------------------- assessment evaluation (v32) ----------
#
# What was said at T0, beside what happened afterwards -- as a SEPARATE ROW.
#
# The assessment itself is never touched once written. An evaluation that
# mutated the thing it evaluates would destroy the only property that makes
# any of this evidence: that the reading existed before the outcome did. So
# maturing outcomes produce rows here and nothing else.
#
# One row per (scan, assessment version, metric, horizon). The verdict and
# the nine axis states are copied onto it, frozen as they were, because an
# evaluation has to survive the assessment being superseded by a later
# version -- and because a report that re-read the axes from the assessment
# would silently change when the assessment rules did.
TABLES["assessment_evaluations"] = """
CREATE TABLE IF NOT EXISTS assessment_evaluations (
  chain         TEXT_ NOT NULL,
  run_id        INT_ NOT NULL,
  version       INT_ NOT NULL,
  metric        TEXT_ NOT NULL,
  horizon       TEXT_ NOT NULL,
  token         TEXT_,
  example_id    INT_,
  verdict       TEXT_ NOT NULL,
  axes          JSON_,
  coverage      REAL_,
  usable_wallets INT_,
  value         REAL_,
  reference     REAL_,
  observed      REAL_,
  samples       INT_,
  maturity      TEXT_ NOT NULL,
  data_state    TEXT_ NOT NULL,
  source        TEXT_,
  reference_ts  INT_ NOT NULL,
  due_ts        INT_,
  outcome_ts    INT_,
  evaluated_at  INT_ NOT NULL,
  evaluator     INT_ NOT NULL DEFAULT 1,
  PRIMARY KEY (chain, run_id, version, metric, horizon)
)"""

# A threshold somebody might change, measured against the population it
# would have changed -- and NEVER applied.
#
# There is no promote route and no ACTIVE state. A calibration row says what
# the rule would have done differently and what the outcomes were on both
# sides of the line; turning that into a production change is a decision a
# person makes by editing the constant, not something this table can do.
TABLES["calibration_candidates"] = """
CREATE TABLE IF NOT EXISTS calibration_candidates (
  id             PK_,
  candidate_key  TEXT_ NOT NULL UNIQUE,
  setting        TEXT_ NOT NULL,
  current_value  REAL_,
  candidate_value REAL_,
  metric         TEXT_ NOT NULL,
  horizon        TEXT_ NOT NULL,
  population     TEXT_ NOT NULL,
  affected       INT_ NOT NULL,
  sample_current INT_ NOT NULL,
  sample_candidate INT_ NOT NULL,
  current_summary JSON_,
  candidate_summary JSON_,
  verdict        TEXT_ NOT NULL,
  why            TEXT_,
  applied        BOOL_ NOT NULL DEFAULT 0,
  computed_at    INT_ NOT NULL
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


#
# Three tables, and §32 asked for the smallest practical set. A decision is
# a COLUMN on the investigation rather than a table of its own: there is
# exactly one decision per investigation and a separate table would only
# add a join and the possibility of two.

# ------------------------------------------ the model lifecycle (v37) ------
#
# Phase 7. Four tables and one rule: DATA, MODEL, EVALUATION and PROMOTION
# are separate rows, so each arrow between them is something a reader can
# look at afterwards rather than something inferred from a status.
#
# There is deliberately NO new model table. `learning_models` is already the
# registry -- Phase 4 built it and the dashboard reads it -- and a second
# one would be a second answer to "what models exist", which is the split
# this repo has closed three times now. The lifecycle hangs off it by
# columns (`dataset_id`, `stage`, `seed`, the hashes) added in
# COLUMN_MIGRATIONS.

# One dataset version. IMMUTABLE, and the key is what makes it so.
#
# `dataset_key` is a hash of the DEFINITION -- target, horizon, population,
# the three version integers, split method, world, cutoff -- so asking for
# the same dataset twice returns the same row rather than building a second
# one, and changing any part of the definition produces a different key and
# therefore a different dataset. Nothing reinterprets an old dataset in
# place, because there is no name under which it could.
#
# `rows_hash` is the other half: the frozen member ids and their reference
# times, hashed. It is what lets "the same dataset version reproduces the
# same rows" be CHECKED rather than asserted -- a member table that quietly
# gained a row would change this hash and fail its own gate.
TABLES["learning_datasets"] = """
CREATE TABLE IF NOT EXISTS learning_datasets (
  id               PK_,
  dataset_key      TEXT_ NOT NULL UNIQUE,
  target           TEXT_ NOT NULL,
  horizon          TEXT_,
  population       TEXT_ NOT NULL,
  feature_schema_version   INT_ NOT NULL,
  dataset_version          INT_ NOT NULL,
  outcome_contract_version INT_ NOT NULL,
  split_method     TEXT_ NOT NULL,
  world            TEXT_ NOT NULL,
  training_cutoff  INT_ NOT NULL,
  maturity_required TEXT_ NOT NULL,
  -- What was there, what was kept, and what the difference was made of.
  -- `eligible_n` without `excluded_n` is a survivor count, which is the
  -- number this layer exists not to print on its own.
  candidate_n      INT_ NOT NULL DEFAULT 0,
  eligible_n       INT_ NOT NULL DEFAULT 0,
  excluded_n       INT_ NOT NULL DEFAULT 0,
  member_n         INT_ NOT NULL DEFAULT 0,
  positives_n      INT_,
  negatives_n      INT_,
  entities_n       INT_,
  -- All THREE splits are frozen at build time, not one. A candidate has to
  -- pass TIME, ENTITY and COMBINED, and deriving two of them later from a
  -- population that has grown would be measuring a different dataset.
  train_n          INT_, validation_n INT_, holdout_n INT_, purged_n INT_,
  time_train_n     INT_, time_validation_n INT_, time_holdout_n INT_,
  entity_train_n   INT_, entity_validation_n INT_, entity_holdout_n INT_,
  entities_both_sides INT_,
  exclusions       JSON_,
  coverage         JSON_,
  source_versions  JSON_,
  definition       JSON_ NOT NULL,
  definition_hash  TEXT_ NOT NULL,
  rows_hash        TEXT_ NOT NULL,
  feature_hash     TEXT_,
  nansen_state     TEXT_,
  readiness        TEXT_ NOT NULL,
  not_ready_why    JSON_,
  leakage_findings JSON_,
  created_at       INT_ NOT NULL,
  frozen_at        INT_
)"""

# The frozen membership. One row per example that is IN the dataset.
#
# A dataset that stored only its filters would be a query, and a query
# returns different rows every day. Freezing the ids is what makes
# "reproducible" a property rather than a hope, and it is why the split
# columns live here rather than on `learning_examples`: that column carries
# ONE split from one method, and a dataset needs all three at once.
TABLES["learning_dataset_members"] = """
CREATE TABLE IF NOT EXISTS learning_dataset_members (
  id             PK_,
  dataset_id     INT_ NOT NULL,
  example_id     INT_ NOT NULL,
  chain          TEXT_,
  entity_type    TEXT_,
  entity_id      TEXT_,
  origin         TEXT_,
  reference_ts   INT_ NOT NULL,
  outcome_value  REAL_,
  label          REAL_,
  split_time     TEXT_,
  split_entity   TEXT_,
  split_combined TEXT_,
  UNIQUE (dataset_id, example_id)
)"""

# Every lifecycle action a PERSON took, and the evidence in front of them.
#
# Append-only. An approval that could be edited afterwards is not a record
# of a decision, it is a record of the last person to touch the row, and
# "who approved this and what did they see" is the whole question this
# table exists to answer. `gates` is the gate report as it stood at the
# moment of the action, copied rather than joined, for the same reason
# a promotion copies the gate report.
TABLES["learning_promotions"] = """
CREATE TABLE IF NOT EXISTS learning_promotions (
  id           PK_,
  model_id     INT_,
  model_key    TEXT_ NOT NULL,
  dataset_id   INT_,
  action       TEXT_ NOT NULL,
  from_status  TEXT_,
  to_status    TEXT_,
  stage        TEXT_,
  operator     TEXT_ NOT NULL,
  note         TEXT_,
  gates        JSON_,
  gates_passed INT_,
  gates_total  INT_,
  restored_key TEXT_,
  created_at   INT_ NOT NULL
)"""

# One controlled historical replay.
#
# Separate from `learning_evaluations` on purpose. An evaluation measures a
# model on a SPLIT of the dataset it was fitted from; a replay walks a
# window of history in order, asks what the model would have said at each
# T0 from what was knowable then, and compares it with what actually
# happened. They answer different questions and pooling them would let the
# easier number stand in for the harder one.
TABLES["learning_replays"] = """
CREATE TABLE IF NOT EXISTS learning_replays (
  id            PK_,
  replay_key    TEXT_ NOT NULL UNIQUE,
  model_id      INT_,
  model_key     TEXT_ NOT NULL,
  dataset_id    INT_,
  target        TEXT_ NOT NULL,
  horizon       TEXT_,
  grouped_by    TEXT_,
  window_from   INT_ NOT NULL,
  window_to     INT_ NOT NULL,
  sample        INT_ NOT NULL,
  matured       INT_,
  not_mature    INT_,
  unavailable   INT_,
  -- Named for what is actually skipped. A member at or before the
  -- training cutoff was part of the fit, so replaying it is a memory test
  -- with a performance metric's name on it; a member outside the window
  -- was simply not asked about. Two different exclusions, two columns.
  skipped_trained INT_,
  outside_window INT_,
  metrics       JSON_,
  entities      JSON_,
  by_window     JSON_,
  concentration JSON_,
  bounded       BOOL_ NOT NULL DEFAULT 1,
  state         TEXT_ NOT NULL,
  why           TEXT_,
  created_at    INT_ NOT NULL
)"""

# One drift observation. A RECOMMENDATION at most.
#
# `kind` keeps four different questions apart: did performance move, did
# coverage move, did the target distribution move, and is one signal family
# losing its relationship with outcomes. A single "drift score" over the
# four would be the universal model score this layer refuses to build,
# wearing a different hat.
TABLES["learning_drift"] = """
CREATE TABLE IF NOT EXISTS learning_drift (
  id            PK_,
  model_key     TEXT_ NOT NULL,
  model_id      INT_,
  kind          TEXT_ NOT NULL,
  subject       TEXT_ NOT NULL,
  metric        TEXT_,
  horizon       TEXT_,
  window_from   INT_,
  window_to     INT_,
  recent_sample INT_ NOT NULL DEFAULT 0,
  reference_sample INT_,
  recent_value  REAL_,
  reference_value REAL_,
  delta_pct     REAL_,
  detail        JSON_,
  state         TEXT_ NOT NULL,
  why           TEXT_,
  observed_at   INT_ NOT NULL,
  UNIQUE (model_key, kind, subject, horizon, observed_at)
)"""


# ------------------------------------------------------------ operations --
#
# Routing, supervision, repair and dashboard QA. Seven tables, and the
# reason there are not more is that the existing ledgers were checked
# first: `db.notifications` stays the wallet-alert recipient ledger and is
# not touched here, `api_usage` stays the provider cost ledger, and
# `learning_*` stays the model record. What these add is the one thing none
# of them could say -- which CATEGORY of finding went to which DESTINATION,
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
  -- manual | import | discovery | archaeology | legacy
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
  UNIQUE (chain, token)
)"""

# A saved DEX Radar filter.
TABLES["radar_presets"] = """
CREATE TABLE IF NOT EXISTS radar_presets (
  id            PK_,
  name          TEXT_ NOT NULL,
  chain         TEXT_,
  enabled       BOOL_ NOT NULL DEFAULT 1,
  min_age_sec   INT_,
  max_age_sec   INT_,
  min_mc        REAL_,
  max_mc        REAL_,
  min_liquidity REAL_,
  max_liquidity REAL_,
  min_holders   INT_,
  max_holders   INT_,
  min_volume    REAL_,
  max_volume    REAL_,
  -- 24h price change as a PERCENT, signed: -40 is "down no more than
  -- 40%", 20 is "up at least 20%". Free from the same feed row as the
  -- volume above.
  min_change_24h REAL_,
  max_change_24h REAL_,
  min_dev_pct   REAL_,
  -- Tri-state like `dev_sold`: NULL is "do not care", 1 is "hide the
  -- ones the validator flagged". `deployments.risk_level` is ours and
  -- already on the row the radar reads, so this costs no call.
  hide_risky    BOOL_,
  -- Tri-state, same as the two above: NULL do not care, 1 must have
  -- one, 0 must not. They read `deployments.twitter` and friends,
  -- which are filled only by a market read that happened -- so a token
  -- nobody has read is UNKNOWN on all three, not absent. `passes`
  -- refuses an unknown for a `1` and the page prints the coverage
  -- beside the controls, because a filter whose reach is a tenth of
  -- the universe and does not say so is a filter that lies by omission.
  has_twitter   BOOL_,
  has_telegram  BOOL_,
  has_website   BOOL_,
  -- Has the DEPLOYER sold this token? Tri-state and nullable, which is
  -- the whole point: NULL is "do not care", 0 is "only tokens the dev
  -- is still holding", 1 is "only tokens the dev has dumped". A
  -- BOOLEAN defaulted to 0 would silently turn every preset into the
  -- second of those.
  --
  -- Answerable from our OWN tables: `deployments.deployer` is the
  -- address and `trades` already holds its sells. No provider call,
  -- which is why it may be a bound at all.
  dev_sold      BOOL_,
  -- ACTIVITY. Every one of these is answerable from `trades`, which
  -- this bot writes for itself -- so they are bounds in the CHEAP
  -- filter rather than a second stage. Volume and price change are
  -- not here for exactly the opposite reason: they need a provider
  -- call per token, which is the spray the funnel exists to prevent.
  min_tx            INT_,
  max_tx            INT_,
  min_buys          INT_,
  max_buys          INT_,
  min_sells         INT_,
  max_sells         INT_,
  -- Buys per sell. A ratio rather than a difference: 40 buys and 20
  -- sells is a different token from 22 and 2, and the difference
  -- calls them the same.
  min_buy_ratio     REAL_,
  min_unique_buyers INT_,
  max_unique_buyers INT_,
  -- Wallets in OUR universe that bought it. The wallet-first engine
  -- is the product; this is the radar asking it a question.
  min_tracked_buyers INT_,
  -- What the DEPLOYER still holds, as a percent of supply. From
  -- `positions` and `tokens.supply`, both ours.
  max_dev_pct       REAL_,
  dex           TEXT_,
  -- Did somebody PAY DexScreener for this token. Tri-state like
  -- `dev_sold`: 1 only paid, 0 only unpaid, NULL do not care.
  dex_paid      BOOL_,
  token_type    TEXT_,
  last_run_ts   INT_,
  last_run_seen INT_,
  -- WHERE THE SWEEP HAD READ UP TO. Without it every pass re-read the
  -- newest 200 detections for ever, so the thirty-day window the radar
  -- claims to judge was really "the newest 200, again" -- and a launch
  -- that arrived while the sweep was busy was never looked at once.
  -- A keyset over (detected_at, id), not an OFFSET: an offset into a
  -- table that is being written to skips rows as it goes.
  cursor_ts     INT_,
  cursor_id     INT_,
  created_at    INT_ NOT NULL,
  updated_at    INT_ NOT NULL,
  UNIQUE (name)
)"""

# What radar saw, and whether it was ever worth more than a look.
#
# The cheap half of the funnel. A row here costs nothing but a row; it becomes
# a `token_watch` only on evidence, which is what keeps radar from being a
# provider bill.
# Which chains the radar may sweep at all.
#
# SEPARATE FROM A PRESET'S `chain`. A preset's chain says "this filter is
# about Solana"; this says "do not look at BNB at all today", and it has to
# outrank every preset or turning a chain off would mean editing each one
# and remembering to put them all back. An ABSENT row means enabled: a new
# chain is on by default, so adding one to `audit/chains.py` needs nothing
# here, and the table only ever holds the exceptions.
TABLES["radar_chains"] = """
CREATE TABLE IF NOT EXISTS radar_chains (
  chain      TEXT_ PRIMARY KEY,
  enabled    BOOL_ NOT NULL DEFAULT 1,
  updated_at INT_ NOT NULL
)"""


# Tokens that are ON the dex, from the lists that answer "what is being
# traded" rather than "what was just made".
#
# `deployments` is the launch feed and can only ever hold what it caught
# arriving -- it reads `new_pools`, which covers about thirty seconds of
# Solana per page against fifty-five thousand new pools a day, and a pool
# missed in a gap is missed for ever because that endpoint never shows it
# again. This table is the other half: top-by-volume and trending, where
# one page spans ages from hours to three years.
#
# They arrive PRICED -- the pool payload carries fdv, reserve, 24h volume
# and the venue -- so unlike the paid feed these need no follow-up call
# before the radar can judge them.
TABLES["dex_pools"] = """
CREATE TABLE IF NOT EXISTS dex_pools (
  id              PK_,
  chain           TEXT_ NOT NULL,
  token           TEXT_ NOT NULL,
  symbol          TEXT_,
  venue           TEXT_,
  -- FDV and market cap are different numbers and the feed carries both
  -- separately, so they are stored separately: a threshold set against
  -- one must not be silently applied to the other.
  fdv_usd         REAL_,
  mcap_usd        REAL_,
  liq_usd         REAL_,
  vol24h_usd      REAL_,
  change24h_pct   REAL_,
  -- Trade counts for the day, free in the same pool payload.
  buys_24h        INT_,
  sells_24h       INT_,
  buyers_24h      INT_,
  -- The POOL's age, which is the only age this source knows. Not a
  -- deployment date and never presented as one.
  pool_created_at INT_,
  kind            TEXT_,
  first_seen_at   INT_ NOT NULL,
  last_seen_at    INT_ NOT NULL,
  -- When the NUMBERS above were last read. Not `last_seen_at`: a market
  -- read that only learns the venue bumps that one and carries no
  -- liquidity, so "seen today" said nothing about how old the liquidity
  -- was -- and the radar judged graduated tokens on launch-day numbers.
  market_at       INT_,
  UNIQUE (chain, token)
)"""

# Tokens somebody PAID DexScreener to put in front of people.
#
# NOT a launch feed and not a second deployments table. `deployments`
# means "the chain made this and we saw it"; this means "somebody spent
# money to be found", which is a claim about intent rather than about
# origin, and the two are different enough that folding them would make
# both unreadable. A token can be in one, the other, both or neither.
#
# It is the cheap half of "watch the dex": three list endpoints, no key,
# no per-token lookup -- so it can run beside a radar whose first stage
# spends nothing. What it is NOT is every token on the exchange; that is
# a chain-wide scan, which the objective rules out.
TABLES["dex_paid"] = """
CREATE TABLE IF NOT EXISTS dex_paid (
  id             PK_,
  chain          TEXT_ NOT NULL,
  token          TEXT_ NOT NULL,
  -- profile | boost | boost_top. Different amounts of money and
  -- different claims, so the one that was seen last is kept rather than
  -- flattened into a boolean.
  kind           TEXT_,
  amount         REAL_,
  total_amount   REAL_,
  url            TEXT_,
  icon           TEXT_,
  description    TEXT_,
  links          JSON_,
  -- WRITTEN ONCE. "When did somebody start spending on this" is the
  -- question this answers, and a re-read must not reset it to today.
  first_paid_at  INT_ NOT NULL,
  last_seen_at   INT_ NOT NULL,
  UNIQUE (chain, token)
)"""

TABLES["radar_candidates"] = """
CREATE TABLE IF NOT EXISTS radar_candidates (
  id           PK_,
  preset_id    INT_,
  chain        TEXT_ NOT NULL,
  token        TEXT_ NOT NULL,
  symbol       TEXT_,
  seen_at      INT_ NOT NULL,
  mc           REAL_,
  liquidity    REAL_,
  holders      INT_,
  volume_24h   REAL_,
  age_sec      INT_,
  dex          TEXT_,
  -- SEEN | OBSERVING | ESCALATED | DROPPED
  state        TEXT_ NOT NULL DEFAULT 'SEEN',
  -- HOW IT GOT HERE: SWEEP | MANUAL | WATCHLIST. A token somebody
  -- typed in and a token a preset found are different claims and the
  -- page separates them, so the difference is a column rather than an
  -- inference from `preset_id`.
  --
  -- NOTE THE SENTINELS, in `services/radar.py`: a MANUAL row carries
  -- preset_id 0 and a WATCHLIST row -1, never NULL. `UNIQUE (chain,
  -- token, preset_id)` holds this column, and two NULLs are DISTINCT
  -- on both backends -- a nullable column in a unique key is a dedup
  -- that is quietly off, which is the trap `data-store.md` records.
  -- With NULL there, adding the same CA twice would insert twice.
  source       TEXT_ NOT NULL DEFAULT 'SWEEP',
  escalated_at INT_,
  -- WHEN THE SECOND STAGE LAST LOOKED AT THIS ONE. Without it the
  -- evaluator took the newest 200 by `seen_at` every pass, so a
  -- backlog of more than 200 meant the older candidates were never
  -- judged once -- they simply aged out three days later. Ordering
  -- by this instead gives every candidate a turn, and a backlog
  -- drains at a bounded rate rather than never.
  evaluated_at INT_,
  -- WHEN A LIVE WATCH WAS OPENED FOR IT. `escalate` writes the
  -- engine's own `token_watches` row, which is what the dashboard
  -- reads -- but the judges that alert on a whale DCA or a dormant
  -- wallet re-entering run over `audit/watch.py`'s registry, and
  -- nothing ever put a radar promotion into it. So the funnel
  -- ended at a row in a table and no trade on a promoted token was
  -- ever watched for. Stamped by the bridge so a promotion opens
  -- its watch once and not on every pass.
  watch_opened_at INT_,
  escalate_why TEXT_,
  dropped_why  TEXT_,
  updated_at   INT_ NOT NULL,
  UNIQUE (chain, token, preset_id)
)"""


INDEXES = [
    # RayTrack 2.0. Each serves a query the engine makes on every pass: the
    # activity worker asks "is this wallet tracked", the watch worker asks
    # "which watches are due", and the dashboard asks for both by status.
    "CREATE INDEX IF NOT EXISTS ix_wuniverse_status ON wallet_universe(status, chain)",
    "CREATE INDEX IF NOT EXISTS ix_wuniverse_probation ON wallet_universe(status, probation_until)",
    "CREATE INDEX IF NOT EXISTS ix_wmetrics_span ON wallet_metrics(span, computed_at)",
    "CREATE INDEX IF NOT EXISTS ix_wlifecycle_wallet ON wallet_lifecycle_events(chain, address, ts)",
    "CREATE INDEX IF NOT EXISTS ix_wcand_state ON wallet_candidates(state, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_twatch_status ON token_watches(status, expires_at)",
    "CREATE INDEX IF NOT EXISTS ix_twatch_activity ON token_watches(last_activity_ts)",
    "CREATE INDEX IF NOT EXISTS ix_twatch_reason ON token_watches(reason, status)",
    "CREATE INDEX IF NOT EXISTS ix_tww_wallet ON token_watch_wallets(chain, wallet)",
    "CREATE INDEX IF NOT EXISTS ix_twe_watch ON token_watch_events(watch_id, ts)",
    "CREATE INDEX IF NOT EXISTS ix_winbuy_token ON winner_buyers(chain, token, buy_rank)",
    "CREATE INDEX IF NOT EXISTS ix_winbuy_wallet ON winner_buyers(chain, wallet)",
    "CREATE INDEX IF NOT EXISTS ix_radarcand_state ON radar_candidates(state, seen_at)",
    # "what has paid, newest first" -- the radar's own list, and
    # the join it makes when marking a page of launches.
    "CREATE INDEX IF NOT EXISTS ix_dexpaid_seen ON dex_paid(chain, first_paid_at)",
    # "what is on this chain, busiest first" -- the one question
    # the radar asks of it.
    "CREATE INDEX IF NOT EXISTS ix_dexpools_vol ON dex_pools(chain, vol24h_usd)",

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
    "CREATE INDEX IF NOT EXISTS ix_swaps_wallet ON swaps(chain, wallet, ts)",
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
    "CREATE INDEX IF NOT EXISTS ix_dqueue_state ON discovery_queue(state, requested_at)",
    "CREATE INDEX IF NOT EXISTS ix_activity_ts ON user_activity(ts)",
    "CREATE INDEX IF NOT EXISTS ix_commands_ts ON commands(ts)",
    "CREATE INDEX IF NOT EXISTS ix_commands_user ON commands(telegram_id, ts)",
    "CREATE INDEX IF NOT EXISTS ix_scans_ts ON scans(ts)",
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
    "CREATE INDEX IF NOT EXISTS ix_cluster_members ON cluster_members(chain, wallet)",
    "CREATE INDEX IF NOT EXISTS ix_profiles_computed ON wallet_profiles(computed_at)",
    "CREATE INDEX IF NOT EXISTS ix_patterns_status ON patterns(status, last_seen)",
    "CREATE INDEX IF NOT EXISTS ix_patterns_family ON patterns(family, chain)",
    "CREATE INDEX IF NOT EXISTS ix_patterns_current ON patterns(valid_to, status)",
    "CREATE INDEX IF NOT EXISTS ix_pobs_pattern ON pattern_observations(pattern_key, as_of)",
    "CREATE INDEX IF NOT EXISTS ix_pobs_entity ON pattern_observations(chain, entity_type, entity_id)",
    "CREATE INDEX IF NOT EXISTS ix_pobs_outcome ON pattern_observations(outcome_state, as_of)",
    "CREATE INDEX IF NOT EXISTS ix_arch_entity ON entity_archetypes(chain, entity_type, entity_id)",
    "CREATE INDEX IF NOT EXISTS ix_arch_kind ON entity_archetypes(archetype, last_seen)",
    "CREATE INDEX IF NOT EXISTS ix_anom_entity ON entity_anomalies(chain, entity_type, entity_id, ts)",
    "CREATE INDEX IF NOT EXISTS ix_anom_ts ON entity_anomalies(ts)",
    # The learning layer. Every one of these serves a read the worker or the
    # dashboard actually makes; an index nothing uses is a write nobody needs.
    "CREATE INDEX IF NOT EXISTS ix_lex_ref ON learning_examples(dataset_version, reference_ts)",
    "CREATE INDEX IF NOT EXISTS ix_lex_elig ON learning_examples(dataset_version, eligibility, reference_ts)",
    "CREATE INDEX IF NOT EXISTS ix_lex_entity ON learning_examples(chain, entity_type, entity_id)",
    "CREATE INDEX IF NOT EXISTS ix_lex_origin ON learning_examples(origin, origin_id)",
    "CREATE INDEX IF NOT EXISTS ix_lex_split ON learning_examples(dataset_version, split)",
    "CREATE INDEX IF NOT EXISTS ix_lfeat_family ON learning_features(family, data_state)",
    "CREATE INDEX IF NOT EXISTS ix_lout_due ON learning_outcomes(maturity, due_ts)",
    "CREATE INDEX IF NOT EXISTS ix_lout_metric ON learning_outcomes(metric, horizon, maturity)",
    "CREATE INDEX IF NOT EXISTS ix_lmodel_status ON learning_models(status, target)",
    "CREATE INDEX IF NOT EXISTS ix_lpred_model ON learning_predictions(model_id, evaluation)",
    "CREATE INDEX IF NOT EXISTS ix_lpred_example ON learning_predictions(example_id)",
    # v38: the one query the promotion gate makes. Without it, asking "does
    # this model have matured out-of-sample evidence" walks the prediction
    # log, and that log grows by five hundred rows a pass.
    "CREATE INDEX IF NOT EXISTS ix_lpred_oos ON learning_predictions(model_id, oos_state, outcome_maturity)",
    "CREATE INDEX IF NOT EXISTS ix_leval_model ON learning_evaluations(model_id, split)",
    # Scans and cases.
    "CREATE INDEX IF NOT EXISTS ix_scanassess_token ON scan_assessments(chain, token, reference_ts)",
    "CREATE INDEX IF NOT EXISTS ix_scanassess_run ON scan_assessments(run_id, version)",
    "CREATE INDEX IF NOT EXISTS ix_scanassess_state ON scan_assessments(assessment, reference_ts)",
    # Every report in learning/validate.py filters version THEN a time
    # bound, and /health counts the current version on every poll. Without
    # this the cheap operational answer is a full scan of the table.
    "CREATE INDEX IF NOT EXISTS ix_scanassess_version ON scan_assessments(version, reference_ts)",
    "CREATE INDEX IF NOT EXISTS ix_lcase_token ON learning_cases(chain, token)",
    "CREATE INDEX IF NOT EXISTS ix_lcase_status ON learning_cases(status, case_type)",
    "CREATE INDEX IF NOT EXISTS ix_lcaselink_case ON learning_case_links(case_id, kind)",
    # The model lifecycle. Each one serves a query the lifecycle, the gate
    # or the Model Lab makes; none of them is speculative.
    "CREATE INDEX IF NOT EXISTS ix_lds_target ON learning_datasets(target, population, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_lds_ready ON learning_datasets(readiness, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_ldsm_dataset ON learning_dataset_members(dataset_id, split_combined)",
    "CREATE INDEX IF NOT EXISTS ix_ldsm_example ON learning_dataset_members(example_id)",
    "CREATE INDEX IF NOT EXISTS ix_ldsm_entity ON learning_dataset_members(dataset_id, chain, entity_id)",
    "CREATE INDEX IF NOT EXISTS ix_lprom_model ON learning_promotions(model_key, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_lprom_action ON learning_promotions(action, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_lreplay_model ON learning_replays(model_key, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_lreplay_dataset ON learning_replays(dataset_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_ldrift_model ON learning_drift(model_key, kind, observed_at)",
    "CREATE INDEX IF NOT EXISTS ix_ldrift_state ON learning_drift(state, observed_at)",
    "CREATE INDEX IF NOT EXISTS ix_lmodel_stage ON learning_models(stage, status)",
    "CREATE INDEX IF NOT EXISTS ix_lmodel_dataset ON learning_models(dataset_id, target)",
    # Evaluation. Every one of these serves a report the dashboard makes.
    "CREATE INDEX IF NOT EXISTS ix_aeval_verdict ON assessment_evaluations(metric, horizon, verdict)",
    "CREATE INDEX IF NOT EXISTS ix_aeval_run ON assessment_evaluations(run_id, version)",
    "CREATE INDEX IF NOT EXISTS ix_aeval_mature ON assessment_evaluations(maturity, reference_ts)",
    "CREATE INDEX IF NOT EXISTS ix_calib_setting ON calibration_candidates(setting, computed_at)",
    "CREATE INDEX IF NOT EXISTS ix_auto_events_ts ON autonomous_events(chain, ts)",
    "CREATE INDEX IF NOT EXISTS ix_auto_events_state ON autonomous_events(state, priority)",
    "CREATE INDEX IF NOT EXISTS ix_auto_events_token ON autonomous_events(chain, token)",
    "CREATE INDEX IF NOT EXISTS ix_auto_inv_due ON autonomous_investigations(status, next_check_at)",
    "CREATE INDEX IF NOT EXISTS ix_auto_inv_entity ON autonomous_investigations(entity_type, entity_id)",
    "CREATE INDEX IF NOT EXISTS ix_auto_ckpt ON autonomous_checkpoints(investigation_id, ts)",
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
    # The results table, ordered the way the page reads it: qualified first,
    # best rank first, for one run.
    "CREATE INDEX IF NOT EXISTS ix_dwallet_run ON discovery_wallets(run_id, excluded, rank)",
    # "every run that has ever seen this wallet" -- the cross-token evidence
    # SS18 is built on, and the reason a wallet page can show its own history.
    "CREATE INDEX IF NOT EXISTS ix_dwallet_wallet ON discovery_wallets(chain, wallet, observed_at)",

    # "has this wallet deployed before, and when" -- asked once per candidate
    # deployment, and the whole of first-ever and dormant classification rests
    # on it. Without the index it is a scan of every deployment ever seen, on
    # the latency path of an alert that is supposed to be fast.
    "CREATE INDEX IF NOT EXISTS ix_deploy_deployer ON deployments(chain, deployer, deployed_at)",
    # The feed's own dedupe check, on every polled pool, is served by the
    # `UNIQUE (chain, token)` constraint's own index -- so the explicit
    # copy that used to sit here was 1.2M rows indexed twice for a plan no
    # query can tell apart. See DROPPED_INDEXES.
    # The dashboard's recent list, and the 1h/6h/24h/7d/30d filters.
    "CREATE INDEX IF NOT EXISTS ix_deploy_detected ON deployments(detected_at)",
    # The enrichment queue is read on every pass as "highest priority, not
    # yet enriched, not attempted too recently". Without this it is a scan
    # of every deployment ever recorded, which grows without limit.
    "CREATE INDEX IF NOT EXISTS ix_deploy_queue ON deployments(status, priority)",
    "CREATE INDEX IF NOT EXISTS ix_deploy_attempt ON deployments(status, last_attempt)",
    "CREATE INDEX IF NOT EXISTS ix_deployalert_sent ON deployment_alerts(sent_at)",
    "CREATE INDEX IF NOT EXISTS ix_deployalert_deployer ON deployment_alerts(chain, deployer)",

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
    # "who funded this wallet, newest first". The existing pair stops at the
    # address, so the ordering was a sort of everything that address ever did.
    "CREATE INDEX IF NOT EXISTS ix_funding_dst_ts ON funding_edges(chain, dst, ts)",
    "CREATE INDEX IF NOT EXISTS ix_funding_src_ts ON funding_edges(chain, src, ts)",
    # "every alert this wallet has been in". The primary key is
    # (alert_id, chain, wallet), so asking by wallet read the whole table --
    # on a page that also asks for its trades, its transfers and its funding.
    "CREATE INDEX IF NOT EXISTS ix_alertwallets_wallet ON alert_wallets(chain, wallet)",
    # "how many transactions of this wallet have we actually seen", which is
    # what the coverage panel reports rather than guessing from trades.
    "CREATE INDEX IF NOT EXISTS ix_tx_signer ON transactions(chain, signer, ts)",
    # A deployer is four roles (SOURCE_OF_TRUTH: "The deployer is four roles").
    # The wallet page asks about all of them, and only `deployer` was indexed.
    "CREATE INDEX IF NOT EXISTS ix_deploy_initiator ON deployments(chain, initiator)",
    "CREATE INDEX IF NOT EXISTS ix_deploy_creator ON deployments(chain, creator)",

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
    #   * the token side (`WHERE chain=? AND token=?`), which the radar's
    #     dev-holding check asks once per sweep;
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
    # `deployment_alerts` is read by window on every Command Centre build.
    "CREATE INDEX IF NOT EXISTS ix_deployalert_deployer ON deployment_alerts(chain, deployer)",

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
]


def current_version() -> int | None:
    row = engine.one("SELECT value FROM schema_meta WHERE key='schema_version'")
    if not row:
        return None
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return None

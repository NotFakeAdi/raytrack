// The wallet intelligence document, and the words it uses.
//
// Loose like `intel.ts`, and for the same reason: the API is the source of
// truth and pinning every field twice is two definitions that drift. What IS
// pinned here is the vocabulary — the data states, the horizons, the activity
// kinds — because those are compared against strings in a dozen places and a
// typo in one of them is a filter that silently matches nothing.
//
// The other thing this file owns is INVESTIGATION CONTEXT. A wallet opened
// from a whale alert and the same wallet opened from the dormant list are two
// different questions, and the page should not have to guess which one was
// asked. `from` travels in the query string, survives a refresh and a copied
// link, and is resolved server-side against the record — so the caption can
// never claim a context the store does not hold.

import type { State } from "./ui";
import type { FunderKind, OperatorGroup, SharedFunders } from "./operators";
import type { TrackedAlert, TrackedChip } from "./tracked";
import type { LifeRecord, WindowRecord } from "../components/WalletSetTable";

export const HORIZONS = ["5d", "7d", "30d", "60d", "90d", "180d", "1y", "all"] as const;
export type Horizon = (typeof HORIZONS)[number];

// The two the brief names explicitly. They are shown side by side and never
// substituted for one another: a wallet with 41 days of history has a 30D
// figure and no 60D figure, and saying so is the point.
export const HEADLINE_HORIZONS: Horizon[] = ["30d", "60d"];

export const ACTIVITY_KINDS = [
  "BUY", "SELL", "TRANSFER", "AIRDROP", "CLAIM", "FUNDING", "BRIDGE",
  "STAKE", "LP", "MINT", "ALERT", "SIGHTING", "STATUS", "OTHER",
] as const;

/** Server-side data states, mapped onto the dashboard's own words. */
export const STATE_OF: Record<string, State> = {
  measured: "live",
  live: "live",
  partial: "insufficient",
  insufficient: "insufficient",
  not_measured: "not_measured",
  // The question does not apply to this row -- the native coin and cash have
  // no cost basis because they are what trades are PAID WITH (.201). Missing
  // from this map, `not_applicable` fell through to "unknown", which reads as
  // "no value, and no reason recorded for why not" about the one row whose
  // reason is recorded and certain.
  not_applicable: "not_applicable",
  stale: "stale",
  unavailable: "unavailable",
  unknown: "unknown",
};

export const stateOf = (s: string | null | undefined): State =>
  STATE_OF[(s ?? "unknown").toLowerCase()] ?? "unknown";

export interface Reading {
  mcap_usd: number | null;
  liq_usd?: number | null;
  at?: number | null;
  basis?: string;
  kind?: "recorded" | "derived" | "unknown";
}

export interface FoundContext {
  found_from_type: string | null;
  signal: string | null;
  action: string | null;
  token: string | null;
  symbol: string | null;
  alert_id: number | null;
  detected_at: number | null;
  capital_usd: number | null;
  amount: number | null;
  entry_price_usd: number | null;
  entry_mcap: number | null;
  entry_mcap_basis: string | null;
  entry_liquidity: number | null;
  tx_hash: string | null;
  venue: string | null;
  labels: string[];
  signal_score: number | null;
  reasons?: string[] | null;
  /** Which figures came from the wallet's own buy in the ledger (.171). */
  filled_from?: string | null;
  /** What the holder scan read about this wallet on this token (.178). */
  scan_read?: { held_qty: number | null; held_usd: number | null;
                share_pct: number | null; read_at: number | null;
                run_id: number | null } | null;
  entry_ts?: number | null;
  categories?: string[] | null;
  /** The wallet's position in this token today, from the ledger. */
  position_now?: {
    qty: number | null; value_usd: number | null; cost_basis_usd: number | null;
    avg_entry_usd: number | null; unrealised_usd: number | null;
    realised_usd: number | null; buys: number | null; sells: number | null;
    open: boolean | null;
  } | null;
  worth_usd?: number | null;
  worth_kind?: string | null;
  dormant_gap_sec?: number | null;
  portfolio_at_alert?: {
    read_at: number | null; usd_total: number | null;
    position_count: number | null;
    holdings: { symbol: string | null; usd: number | null; token?: string | null }[];
  } | null;
}

export interface HorizonRow {
  horizon: string;
  state: string;
  why: string;
  covers_full_period: boolean;
  days_covered: number | null;
  days_requested: number | null;
  realised_usd: number | null;
  realised_state: string;
  unrealised_usd: number | null;
  unrealised_state: string;
  total_pnl_usd: number | null;
  volume_usd: number | null;
  volume_coverage: number | null;
  buys: number;
  sells: number;
  tokens: number;
  winning_trades: number;
  losing_trades: number;
  win_rate: number | null;
  avg_trade_usd: number | null;
  median_trade_usd: number | null;
  /** Sells whose cost was seen, so whose result is known. */
  graded_sells?: number;
  best_trade: { token: string; symbol: string | null; usd: number; ts: number } | null;
  worst_trade: { token: string; symbol: string | null; usd: number; ts: number } | null;
  max_position_cost_usd: number | null;
  turnover: number | null;
  turnover_note: string;
  // Per-POSITION figures (`wallet_ledger._position_stats`), the ones the
  // quality engine compares. Optional: an older response has none.
  closed_positions?: number;
  graded_positions?: number;
  winning_positions?: number;
  losing_positions?: number;
  position_win_rate?: number | null;
  realised_positions_usd?: number | null;
  graded_cost_usd?: number | null;
  graded_roi_pct?: number | null;
  profit_factor?: number | null;
  profit_factor_note?: string | null;
  expectancy_usd?: number | null;
  expectancy_pct?: number | null;
  median_return_pct?: number | null;
  max_gain_pct?: number | null;
  max_loss_pct?: number | null;
  max_drawdown_usd?: number | null;
  max_drawdown_pct_of_capital?: number | null;
  longest_loss_streak?: number | null;
  median_hold_seconds?: number | null;
  graded_tokens?: number;
  profitable_tokens?: number | null;
  profitable_tokens_pct?: number | null;
  pnl_excl_best_usd?: number | null;
  pnl_excl_top3_usd?: number | null;
  outlier_share_pct?: number | null;
  best_position?: PositionRef | null;
  worst_position?: PositionRef | null;
  // Every other figure `_position_stats` computes (metrics, sections 8/19).
  ungraded_positions?: number;
  breakeven_positions?: number;
  avg_win_usd?: number | null;
  median_win_usd?: number | null;
  avg_loss_usd?: number | null;
  median_loss_usd?: number | null;
  avg_win_pct?: number | null;
  median_win_pct?: number | null;
  avg_loss_pct?: number | null;
  median_loss_pct?: number | null;
  avg_return_pct?: number | null;
  avg_hold_seconds?: number | null;
  min_hold_seconds?: number | null;
  max_hold_seconds?: number | null;
  losing_tokens?: number | null;
  losing_tokens_pct?: number | null;
  best_token?: { token: string; symbol: string | null; usd: number } | null;
  best_token_share_pct?: number | null;
  /** Realised over the graded tokens WITHOUT the best one (the anti-lottery
   *  gate: CONSISTENT and better need it at least $0). Null with one token. */
  realised_ex_top1_usd?: number | null;
  /** RMS of graded returns below zero; 0 measured when nothing lost. */
  downside_deviation_pct?: number | null;
  /** Open positions this window touched. */
  open_positions?: number;
  /** Round trips a TRANSFER emptied: counted, never graded (section 31). */
  transferred_out_positions?: number;
  positions_requested?: number | null;
}

export interface PositionRef {
  token: string; symbol: string | null; usd: number;
  return_pct: number | null; closed_ts: number | null;
}

/** A rung on one of the quality engine's ladders, with its reasons. */
export interface QualityRung {
  state: string;
  why: string[];
  why_not: string[];
  next: string | null;
}

/**
 * `services/wallet_quality.assess`, as the wallet terminal serves it in its
 * `quality` section. Separate verdicts on purpose -- evidence, trader
 * quality, concerns, characteristics, behaviour, signal, confidence -- and
 * nothing here blends them into one number.
 */
export interface WalletQuality {
  evidence_state: string;
  evidence: QualityRung;
  trader_quality: string;
  quality: QualityRung;
  concerns: string[];
  concern_detail: { code: string; why: string }[];
  characteristics: string[];
  characteristic_detail: { label: string; why: string }[];
  behaviour: string | null;
  behaviour_detail: { label: string; evidence?: string[]; unavailable?: string[] };
  signal_quality: string;
  signal: { state: string; events: number; why: string[];
            positive_outcome_rate: number | null;
            median_outcome_pct: number | null };
  data_confidence: string;
  confidence: { state: string; why: string[] };
  infrastructure: { excluded_from_rankings: boolean; kind: string | null;
                    why: string | null };
  excluded_from_rankings: boolean;
  ranking_gate_passed: boolean;
  form_90d: { state: string; why: string; realised_usd?: number | null;
              expectancy_usd?: number | null };
  wealth: { tier: string | null; worth_usd: number | null; basis: string | null;
            why: string };
  activity: { last_trade_ts: number | null; days_since_last_trade: number | null;
              dormant: boolean; note: string;
              /** ACTIVE / RECENT / QUIET / DORMANT / UNKNOWN (section 23).
               *  Optional: an older response has none. */
              state?: string; why?: string };
  /** FOLLOW / WATCH / DO_NOT_FOLLOW / UNPROVEN, with its basis. A thin-data
   *  DO_NOT_FOLLOW has basis `insufficient_evidence` and reads "not yet". */
  follow?: { state: string; basis: string | null; why: string[] };
  /** The trader-quality ladder without the 90-day form gates (section 29). */
  lifetime_quality?: QualityRung;
  /** STRONG / GOOD / FLAT / WEAK / QUIET / UNKNOWN, from the 90-day window,
   *  with every other window beside it -- never substituted for it. */
  recent_form?: { state: string; basis: string; why: string[];
                  windows: Record<string, { state: string; why: string | null;
                                            realised_usd: number | null;
                                            graded_positions: number | null }> };
  recency: Record<string, {
    state: string; why: string; closed_positions?: number;
    graded_positions?: number; realised_positions_usd?: number | null;
    expectancy_usd?: number | null; position_win_rate?: number | null;
    profit_factor?: number | null; max_drawdown_pct_of_capital?: number | null;
  }>;
  outlier_adjusted: { realised_usd: number | null; excl_best_usd: number | null;
                      excl_top3_usd: number | null;
                      outlier_share_pct: number | null;
                      best_position: PositionRef | null };
  why_notable: string[];
  why_not: { evidence: { next: string | null; missing: string[] };
             quality: { next: string | null; missing: string[] } };
  observed_from?: number | null;
  coverage_mode?: string | null;
  history_complete?: boolean;
  /** Provenance (section 59): the source, when the section was read, and
   *  one sentence per figure on how it is computed (metric_methods). */
  source?: string;
  read_at?: number;
  methods?: Record<string, string>;
  /** What the token did after this wallet's own buys (.389). Optional: an
   *  older response has none, and `stats` null is NEVER MEASURED. */
  forward_returns?: ForwardSection;
  /** Entry quality, capture, exit efficiency, size, and how the book was
   *  reconstructed (sections 14/15/31). Optional: older responses lack it. */
  trade_quality?: TradeQuality;
  /** The operator group the wallet sits in, or null (.389). */
  operator_group?: OperatorGroup | null;
  /** The GOOD-ROSTER row (`wallet_roster.membership`): the header's verdict
   *  word when `good`, with the member's `warnings` (membership is
   *  permanent; a record under the rule is said, never a removal); off the
   *  roster, `removed` when the OWNER took it off (the ••• menu then offers
   *  Add back). null = the read failed -- the header then shows the trader
   *  quality, never "not good", and the menu offers neither action. */
  roster?: {
    good: boolean; label: string | null; reason: string | null;
    since?: number | null;
    warnings?: { kind: string; text: string; since: number | null;
                 label: string | null; why: string | null }[];
    removed?: { at: number | null; by: string | null; note: string | null;
                label: string | null } | null;
    removed_known?: boolean;
  } | null;
  /** Every shared funder of the wallet with its kind, fan-out and whether it
   *  is counted (2026-10-14) -- present even when no group was drawn, so a
   *  refused link is said. null = the reader would not load. */
  shared_funders?: SharedFunders | null;
}

/** A median with its sample. `n` 0 means unknown -- the value is null. */
export interface FwdStat { median_pct?: number | null; median_sec?: number | null;
                           median_share?: number | null; median?: number | null;
                           median_usd?: number | null;
                           n: number }

/** Where in the move each buy landed (`forward_returns.entry_timing`). */
export interface TimingMix {
  EARLY: number; MID: number; LATE: number; UNKNOWN: number;
  classified: number; early_pct: number | null; late_pct: number | null;
}

/** `wallet_terminal.trade_quality_section`. */
export interface TradeQuality {
  measured: boolean;
  buys: number;
  meaningful_buys: number;
  dust_buys: number;
  episodes: number;
  meaningful_buy_usd: number;
  entry_mcap: FwdStat;
  entry_liquidity: FwdStat;
  token_age: FwdStat;
  entry_timing: TimingMix;
  peak_capture: FwdStat;
  exit_efficiency: FwdStat;
  exit_return: FwdStat;
  typical_size: FwdStat;
  mfe: FwdStat;
  mae: FwdStat;
  persistence: FwdStat;
  thresholds: { early_age_sec: number; early_move_x: number; late_mfe_pct: number;
                timing_min_samples: number; entry_context_tol_sec: number };
  reconstruction: {
    trades: number | null; transfers_out: number | null;
    internal_transfers: number | null; transferred_positions: number | null;
    transfers_read: boolean | null; orphan_exits: number | null;
    unbacked_proceeds_usd: number | null; positions_without_cost: number | null;
    note: string;
  };
}

/** One stored buy's entry quality (`forward_returns.buy_rows`). */
export interface EntryRow {
  tx_hash: string; token: string; buy_ts: number;
  entry_price_usd: number; entry_usd: number | null; meaningful: boolean;
  entry_mcap_usd: number | null; entry_liq_usd: number | null;
  entry_market_basis: string | null;
  token_age_sec: number | null; age_basis: string | null;
  entry_timing: string | null; timing_basis: string | null;
  mfe_pct: number | null; mae_pct: number | null;
  time_to_peak_sec: number | null; ret_24h_pct: number | null;
  capture_state: string | null; peak_capture: number | null;
  exit_price_usd: number | null; exit_return_pct: number | null;
  exit_efficiency: number | null; persistence: number | null;
  unknown: Record<string, string>;
}

export interface EntryPage {
  rows: EntryRow[]; total: number; limit: number; offset: number;
  meaningful_buy_usd: number; timings: string[];
}

/** The entry-quality brief joined onto a wins/losses row. */
export type EntryBrief = Pick<EntryRow,
  "buy_ts" | "entry_usd" | "meaningful" | "entry_mcap_usd" | "entry_liq_usd" |
  "entry_market_basis" | "token_age_sec" | "age_basis" | "entry_timing" |
  "timing_basis" | "mfe_pct" | "mae_pct" | "time_to_peak_sec" | "capture_state" |
  "peak_capture" | "exit_efficiency" | "persistence" | "exit_return_pct">;

/** `services/forward_returns.aggregate`, as stored per wallet. */
export interface ForwardStats {
  buys: number;
  episodes: number;
  /** Buys under the meaningful-buy floor: stored, never a sample. */
  dust_buys?: number;
  meaningful_buy_usd?: number;
  persistence?: FwdStat;
  exit_efficiency?: FwdStat;
  entry_timing?: TimingMix;
  with_series: number;
  horizons: Record<string, FwdStat>;
  hit_rate_1h: { pct: number | null; n: number };
  hit_rate_24h: { pct: number | null; n: number };
  mfe: FwdStat;
  mae: FwdStat;
  time_to_peak: FwdStat;
  peak_capture: FwdStat & { open: number };
  followability: Record<string, FwdStat>;
  first_move: FwdStat & { threshold_pct: number; of: number };
  episode_sec: number;
  computed_at?: number | null;
}

export interface ForwardSection {
  stats: ForwardStats | null;
  method: {
    horizons: { label: string; offset_sec: number; tolerance_sec: number }[];
    follow_delays: { label: string; delay_sec: number; tolerance_sec: number }[];
    meaningful_move_pct: number;
    episode_sec: number;
    peak_window_sec: number;
    mature_after_sec: number;
    snapshot_every_sec: number | null;
    note: string;
  };
}

export interface Holding {
  /** Where a held-for figure came from when the ledger has no buy (.178). */
  age_basis?: string | null;
  // null for the chain's own coin (SOL/ETH/BNB): a real holding, not a token.
  token: string | null;
  native?: boolean;
  // v36: holdings are balance-led. `cost_state` says whether the ledger could
  // cost this balance, and `cost_why` why not; `discrepancy` carries both
  // quantities when the balance and the recorded trades disagree.
  cost_state?: string;
  cost_why?: string | null;
  ledger_qty?: number | null;
  discrepancy?: { ledger_qty: number | null; balance_qty: number | null; why: string } | null;
  held_state?: string | null;
  held_note?: string | null;
  symbol: string | null;
  qty: number;
  value_usd: number | null;
  cost_basis_usd: number | null;
  invested_usd: number | null;
  unrealised_usd: number | null;
  unrealised_pct: number | null;
  roi_pct: number | null;
  avg_entry_usd: number | null;
  price_usd: number | null;
  price_state: string;
  price_age: number | null;
  price_source: string | null;
  entry_mcap: number | null;
  entry_mcap_basis: string | null;
  mcap_usd: number | null;
  liq_usd: number | null;
  first_buy_ts: number | null;
  last_buy_ts: number | null;
  age_seconds: number | null;
  buys: number;
  sells: number;
  portfolio_pct: number | null;
  cost_coverage: number | null;
}

export interface TradeRow {
  ts: number;
  side: string;
  action: string;
  token: string;
  symbol: string | null;
  qty: number;
  usd: number | null;
  price_usd: number | null;
  mcap_usd: number | null;
  mcap_basis: string;
  mcap_kind: string;
  liq_usd: number | null;
  venue: string | null;
  source: string | null;
  tx_hash: string | null;
  slot: number | null;
  usd_basis: string | null;
  position_before: number;
  position_after: number;
  cost_before: number;
  cost_after: number;
  realised_usd: number | null;
  invested_to_date: number;
  wallet_balance_before: number | null;
  wallet_balance_after: number | null;
}

export interface TokenRow {
  token: string;
  symbol: string | null;
  buys: number;
  sells: number;
  capital_usd: number | null;
  realised_usd: number | null;
  realised_state: string;
  unrealised_usd: number | null;
  total_pnl_usd: number | null;
  roi_pct: number | null;
  status: string;
  qty: number;
  value_usd: number | null;
  price_state: string;
  first_buy_ts: number | null;
  last_sell_ts: number | null;
  hold_seconds: number | null;
  cost_coverage: number | null;
  /** The play's latest trade; the share of what it BOUGHT that it sold (a
   *  quantity; null when it sold more than its recorded buys). */
  last_ts?: number | null;
  sold_pct?: number | null;
  sold_more_than_bought?: boolean;
}

/** One outcome cell filled by the server (`token_candles.cells`): the
 *  stored snapshot measurement where there is one, else stored candles
 *  ("launch" when Entry timing was decided by the token's age alone).
 *  `state` "fetching" while the row's candles are queued. */
export interface OutcomeCell {
  value: number | string | null;
  basis: string | null;
  source: "snapshots" | "candles" | "launch" | null;
  state: "measured" | "missing" | "fetching";
  why: string | null;
}

export interface OutcomeRow {
  token: string;
  symbol: string | null;
  capital_usd: number | null;
  realised_usd: number | null;
  realised_state: string;
  roi_pct: number | null;
  /** AVERAGES on one supply: cost-weighted entry, proceeds-weighted exit. */
  entry_mcap: number | null;
  entry_mcap_basis: string | null;
  entry_mcap_kind?: string | null;
  exit_mcap: number | null;
  exit_mcap_basis?: string | null;
  exit_mcap_kind?: string | null;
  avg_entry_usd?: number | null;
  avg_exit_usd?: number | null;
  /** The highest reading while held; "at_least" when only the highest
   *  price the wallet traded at is known. */
  peak_mcap: number | null;
  peak_mcap_note: string | null;
  peak_mcap_kind?: "candles" | "sampled" | "at_least" | null;
  timing?: (OutcomeCell & { value: string | null }) | null;
  mfe_24h?: (OutcomeCell & { value: number | null }) | null;
  capture?: (OutcomeCell & { value: number | null }) | null;
  candles?: { state: string; why: string | null; tf: string | null;
              pool: string | null } | null;
  hold_seconds: number | null;
  first_buy_ts: number | null;
  last_sell_ts: number | null;
  buys: number;
  sells: number;
  still_open: boolean;
  unrealised_usd: number | null;
  /** The opening buy's transaction, and its stored entry quality (null with
   *  `entry_why` when that buy was never measured forward). */
  first_buy_tx?: string | null;
  entry?: EntryBrief | null;
  entry_why?: string | null;
  transferred_cost_usd?: number | null;
}

/** One size distribution (`wallet_ledger._dist`). n 0 = every figure null. */
export interface SizeDist { n: number; avg: number | null; median: number | null;
                            p90: number | null; max: number | null }

/** `wallet_ledger.size_profile`: how big it trades, and how it scales. */
export interface SizeProfile {
  buy_usd: SizeDist;
  sell_usd: SizeDist;
  unpriced_buys: number;
  unpriced_sells: number;
  position_usd: SizeDist;
  positions: number;
  positions_unknown_size: number;
  bands: Record<string, { floor_usd: number; ceiling_usd: number | null;
                          count: number; pct: number | null; graded: number;
                          realised_usd: number | null;
                          median_return_pct: number | null }>;
  avg_buys_per_position: number | null;
  avg_sells_per_position: number | null;
  scaled_in_pct: number | null;
  scaled_out_pct: number | null;
  note: string;
}

export interface ActivityRow {
  ts: number;
  kind: string;
  token?: string | null;
  symbol?: string | null;
  amount?: number | null;
  usd?: number | null;
  detail?: string;
  counterparty?: string | null;
  tx_hash?: string | null;
  source?: string | null;
  direction?: string;
  alert_id?: number | null;
  signal_score?: number | null;
  position_after?: number | null;
  is_exchange?: boolean;
}

export interface ReplayRow {
  ts: number;
  phase: string;
  side: string;
  qty: number;
  usd: number | null;
  price_usd: number | null;
  mcap_usd: number | null;
  mcap_basis: string;
  liq_usd: number | null;
  invested_to_date: number;
  position_after: number;
  cost_after: number;
  realised_here: number | null;
  realised_to_date: number;
  marked_value_usd: number | null;
  marked_unrealised_usd: number | null;
  tx_hash: string | null;
  venue: string | null;
}

export interface Intel {
  ok: boolean;
  reason?: string;
  chain: string;
  address: string;
  generated_at: number;
  profile: {
    status: { status: string; default?: boolean; reason?: string } | null;
    watcher: { status?: string } | null;
    tracked: { tier: string | null; added?: number } | null;
    coverage_mode: string;
    first_observed: number | null;
    last_observed: number | null;
    first_tx_ts: number | null;
    last_tx_ts: number | null;
    age_seconds: number | null;
    age_basis: string | null;
    tx_count: number | null;
    tx_count_exact: boolean;
    worth_usd: number | null;
    worth_kind: string | null;
    native_usd: number | null;
    stable_usd: number | null;
    portfolio_usd: number | null;
    portfolio_state: string;
    portfolio_read_at: number | null;
    funder: string | null;
    discovery_count: number | null;
    unique_tokens: number | null;
    observed_capital: number | null;
    data_quality: string | null;
    labels: { label: string; source: string }[];
    chain_support: { capabilities?: string[]; missing_signals?: string[] };
    ledger_trades: number | null;
  };
  discovery_context: {
    found: FoundContext | null;
    latest: FoundContext | null;
    opened_from: {
      source?: string; kind?: string; label?: string;
      resolved?: Record<string, unknown> | null;
    };
    by_source: { source: string; alert_type: string | null; n: number }[];
    trail: { token: string; symbol: string | null; sightings: number;
             best_signal: number | null; alert_type: string | null;
             source: string | null; first_seen: number; last_seen: number }[];
    note: string;
  };
  financials: {
    // v36: the canonical (balance-led) holdings, summarised beside the ledger.
    holdings?: { source?: string; value_usd?: number | null;
                 unrealised_usd?: number | null;
                 counts?: { held: number; costed: number; cost_unknown: number;
                            discrepancies: number; not_held: number } };
    value_usd: number | null;
    cost_basis_usd: number | null;
    invested_usd: number | null;
    realised_usd: number | null;
    unrealised_usd: number | null;
    total_pnl_usd: number | null;
    unbacked_proceeds_usd: number | null;
    open_positions: number;
    closed_positions: number;
    tokens: number;
    trades: number;
    buys: number;
    sells: number;
    priced_trades: number;
    valued_positions: number;
    unvalued_positions: number;
    first_trade_ts: number | null;
    last_trade_ts: number | null;
    holding_verified: boolean;
    holding_note: string;
    unrealised_label?: string;
    portfolio: {
      state: string; why?: string; read_at?: number | null; age?: number | null;
      fresh?: boolean; usd_total?: number | null; floor_usd?: number | null;
      native_usd?: number | null; stable_usd?: number | null;
      position_count?: number | null; unpriced_count?: number | null;
      holdings?: { symbol: string | null; usd: number | null; token?: string | null }[];
    };
    reported: {
      source: string; period: string; read_at: number | null; age: number | null;
      realised_usd: number | null; unrealised_usd: number | null;
      net_usd: number | null; win_rate: number | null; tokens: number | null;
      buys: number | null; sells: number | null; avg_hold_seconds: number | null;
      distribution: Record<string, number> | null; tags: string[] | null;
      note: string;
    } | null;
  };
  performance: {
    horizons: Record<string, HorizonRow>;
    available: string[];
    series: { ts: number; realised_usd: number; invested_usd: number }[];
    note: string;
    /** The Good list's own records over this horizon table
     *  (`wallet_overview.records_from`): 30D / 60D / 90D win rates and the
     *  lifetime consistency, each a state with its why. null = not built. */
    records?: ({ lifetime?: LifeRecord } & Record<string, WindowRecord | LifeRecord | undefined>) | null;
  };
  holdings: { rows: Holding[]; valued_total_usd: number | null; note: string;
              source?: string };
  reconciliation?: Reconciliation;
  positions: {
    open: Holding[];
    closed: { token: string; symbol: string | null; invested_usd: number | null;
              realised_usd: number | null; realised_state: string;
              roi_pct: number | null; buys: number; sells: number;
              first_buy_ts: number | null; last_sell_ts: number | null;
              hold_seconds: number | null; entry_mcap: number | null;
              exit_mcap: number | null;
              entry_mcap_basis?: string | null; exit_mcap_basis?: string | null;
              /** "transfer" when a transfer, not a sale, emptied it. */
              closed_by?: string | null; transfer_note?: string | null;
              internal_transfers?: number }[];
    holding_verified: boolean;
  };
  outcomes: { wins: OutcomeRow[]; losses: OutcomeRow[]; order_by: string;
              measured: number; note: string };
  token_performance: { rows: TokenRow[]; total: number; sortable: string[] };
  /** The page's Recent plays: the same rows, latest trade first. */
  plays?: { rows: TokenRow[]; total: number };
  trades: { rows: TradeRow[]; total: number; limit: number; offset: number;
            sortable: string[]; truncated: boolean };
  activity: { rows: ActivityRow[]; total: number; kinds: string[] };
  freshie: Record<string, unknown> & { applies: boolean; state: string };
  dormant: Record<string, unknown> & { applies: boolean; state: string };
  inflows: {
    rows: {
      ts: number; kind: string; direction: string; token: string;
      symbol: string | null; amount: number | null;
      value_at_event_usd: number | null; current_value_usd: number | null;
      price_state: string; counterparty: string | null; source: string | null;
      tx_type: string | null; tx_hash: string | null; why: string | null;
      confidence: string | null; recipients: number | null;
    }[];
    summary: Record<string, number | null>;
    state: string; why?: string; note?: string;
  };
  /** Parts 24/25: descriptive fingerprint and deviations from its own
   *  baseline. Optional: older API responses have neither. */
  dna?: WalletDNA;
  behaviour_change?: BehaviourChange;
  leader_follower?: LeaderFollower;
  behaviour: {
    entry: Record<string, unknown> & {
      measured: number; median_mcap: number | null; avg_mcap: number | null;
      median_liquidity: number | null; avg_position_usd: number | null;
      median_position_usd: number | null;
      bands: Record<string, { count: number; pct: number | null }>;
      note: string;
    };
    exit: Record<string, unknown> & {
      measured: number; avg_hold_seconds: number | null;
      median_hold_seconds: number | null; avg_exit_mcap: number | null;
      median_exit_mcap: number | null; avg_sell_share: number | null;
      full_exits: number; partial_exits: number; typical_multiple: number | null;
      multiples_measured: number; ladder: Record<string, number>;
      largest_position_usd: number | null; note: string;
    };
    /** Buy/sell sizes, size bands and scaling (metrics). Optional: older
     *  responses have none. */
    size?: SizeProfile;
  };
  funding: {
    rows: Record<string, unknown>[];
    counterparties: {
      wallet: string; direction: string; transfers: number; amount: number;
      usd: number | null; usd_partial: boolean; first_seen: number;
      last_seen: number; is_exchange: boolean; assets: string[];
      labels: { label: string; source: string }[]; relationship: string;
      /** An inbound counterparty's FUNDER kind -- the decision LINKED
       *  WALLETS reads (2026-10-14). null for outbound rows or a failed read. */
      funder_kind?: {
        kind: FunderKind | null; word: string | null; counted: boolean;
        fan_out: number | null; why: string | null;
      } | null;
    }[];
    state: string; why?: string; note?: string;
    first_funding?: Record<string, unknown> | null;
  };
  relationships: {
    rows: { wallet: string; kind: string; score: number; confidence: string;
            evidence: Record<string, unknown>; last_seen: number | null;
            basis: string }[];
    shared_activity: { wallet: string; tokens: number; last_seen: number;
                       basis: string }[];
    note: string;
  };
  alerts: {
    rows: (Record<string, unknown> & {
      id: number; token: string; symbol: string | null; alert_type: string;
      triggered_at: number; trigger_mcap: number | null; buy_usd: number | null;
      labels: string[]; signal_score: number | null;
      outcome_pct: number | null; outcome_horizon: string | null;
      peak_roi_pct: number | null;
    })[];
    by_type: { alert_type: string; n: number }[];
    note: string;
    /** The cards it raised as a TRACKED wallet (`tracked_alerts`). null is
     *  a read that failed -- not "none". */
    tracked?: {
      rows: TrackedAlert[];
      total: number;
      chips: TrackedChip[];
      link: string;
      note: string;
    } | null;
  };
  coverage: {
    components: Record<string, { state: string; value: number | null; detail: string }>;
    gaps: string[];
    last_indexed_event: number | null;
    ledger_truncated: boolean;
    coverage_mode: string;
    note: string;
  };
  replay?: {
    ok: boolean; reason?: string; token: string; symbol: string | null;
    rows: ReplayRow[]; open: boolean; qty: number; value_usd: number | null;
    price_state: string; price_at: number | null; realised_usd: number | null;
    unrealised_usd: number | null; invested_usd: number | null;
    avg_entry_usd: number | null; avg_exit_usd: number | null; note: string;
  };
  vocabulary: Record<string, string[]>;
  methodology: Record<string, string>;
  /** The quality engine's verdicts (.387). Optional: the section can fail
   *  on its own (`@safe({})`), and then it is `{}` -- said, not invented. */
  quality?: Partial<WalletQuality>;
}

/** The quick-view shape: a different question, not a smaller document. */
export interface QuickIntel {
  ok: boolean;
  reason?: string;
  chain: string;
  address: string;
  profile: Record<string, unknown> & {
    status: { status: string } | null; tracked: { tier: string | null } | null;
    coverage_mode: string; portfolio_usd: number | null;
    portfolio_state: string; worth_usd: number | null;
    discovery_count: number | null; unique_tokens: number | null;
  };
  found: FoundContext | null;
  opened_from: { label?: string; kind?: string };
  financials: {
    value_usd: number | null; cost_basis_usd: number | null;
    realised_usd: number | null; unrealised_usd: number | null;
    total_pnl_usd: number | null; open_positions: number; trades: number;
    holding_verified: boolean;
  };
  pnl_30d: HorizonRow | null;
  pnl_60d: HorizonRow | null;
  holdings: Holding[];
  latest_alert: { id: number; token: string; symbol: string | null;
                  alert_type: string; triggered_at: number;
                  buy_usd: number | null } | null;
  last_activity: ActivityRow | null;
  coverage: { trades: number; priced: number; sells_visible: boolean;
              price_state: string };
}

// --------------------------------------------------------------- context ----

/**
 * Where a wallet was opened from, as a URL fragment.
 *
 * `token:<ca>` / `alert:91` / `dormant` / `discovery:7` … Every list that
 * links to a wallet passes one, so the wallet page can lead with the event
 * that sent you there rather than with its oldest sighting.
 */
export type From = string | null | undefined;

export function walletHref(chain: string, address: string, from?: From): string {
  const base = `/admin/wallets/${chain}/${address}`;
  return from ? `${base}?from=${encodeURIComponent(from)}` : base;
}

export function intelPath(chain: string, address: string, from?: From,
                          extra?: Record<string, string | number | undefined>): string {
  const p = new URLSearchParams();
  if (from) p.set("from", from);
  for (const [k, v] of Object.entries(extra ?? {})) {
    if (v !== undefined && v !== "") p.set(k, String(v));
  }
  const q = p.toString();
  return `/wallets/${chain}/${address}/intelligence${q ? `?${q}` : ""}`;
}

/**
 * The `from` a detail page should use when no link supplied one.
 *
 * Derived from the in-app navigation stack, which Breadcrumbs already keeps:
 * arriving at a wallet from `/admin/alerts/91` means the alert is the context
 * whether or not the link said so. Best effort, and only ever a label — the
 * server resolves it against the record before anything is printed.
 */
export function inferFrom(previousPath: string | undefined): From {
  if (!previousPath) return null;
  const parts = previousPath.split("?")[0].split("/").filter(Boolean);
  // ["admin", <page>, ...rest]
  if (parts[0] !== "admin" || !parts[1]) return null;
  const page = parts[1];
  const rest = parts.slice(2);
  if (page === "alerts" && rest[0]) return `alert:${rest[0]}`;
  if (page === "tokens" && rest[1]) return `token:${rest[1]}`;
  if (["dormant", "candidates", "watchers", "discovery", "alpha", "rankings",
       "wallets", "compare", "live", "search"].includes(page)) {
    return page;
  }
  return null;
}

/** Why the wallet's numbers from different sources differ (v36). */
export interface Reconciliation {
  statements: { kind: string; text: string; state: string }[];
  metrics: Record<string, {
    value: number | null; source?: string | null; at?: number | null;
    age?: number | null; coverage?: string | null; state?: string | null;
  } | null>;
}

export interface DNALine {
  value: number | null;
  sample: number;
  unit: string;
  state: string;
  why: string;
}

export interface WalletDNA {
  sample: { trades: number; buys: number; positions: number; closed: number };
  dca_share: DNALine;
  reentries: DNALine;
  partial_exit_share: DNALine;
  concentration: DNALine;
  chains: { chain: string; trades: number }[];
  recent: { trades_7d: number; trades_30d: number };
  funding: { edges: number; from_exchange: number;
             first: { src: string; usd: number | null; ts: number } | null };
  launchpads: DNALine;
  note: string;
}

export interface BehaviourChange {
  changes: { kind: string; baseline: string; current: string;
             deviation: string; sample: number; ts: number; token?: string }[];
  baseline_buys: number;
  state: string;
  why: string;
  note?: string;
}

export interface LeaderFollower {
  followers: { wallet: string; shared_tokens: number; median_delay_s: number;
               consistency: number | null; label: string }[];
  leaders: { wallet: string; shared_tokens: number; median_delay_s: number;
             consistency: number | null; label: string }[];
  tokens_examined: number;
  min_shared: number;
  note: string;
}

/** P&L over a custom window (GET /wallets/{chain}/{address}/pnl). */
export interface PnlWindow {
  since_ts: number | null; until_ts: number;
  buys: number; sells: number; graded_sells: number; ungraded_sells: number;
  capital_usd: number | null; proceeds_usd: number | null; volume_usd: number | null;
  realised_usd: number | null; unrealised_usd: number | null; unrealised_why: string;
  total_pnl_usd: number | null; win_rate: number | null; wins: number; losses: number;
  best_exit: { token: string; symbol: string | null; usd: number; ts: number } | null;
  worst_exit: { token: string; symbol: string | null; usd: number; ts: number } | null;
  tokens: number;
}

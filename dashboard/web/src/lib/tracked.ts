// Tracked wallets: the shapes of the ONE tracking service
// (`services/tracked_wallets.py`) as the dashboard sees them.
//
// The Track modal, the Candidates inbox and the Tracked Wallet Performance
// page all read these. Nothing here keeps its own list of categories or
// rooms: both come from the server (`/tracked/vocabulary`, `/tracked/rooms`),
// so a checkbox can appear only for an alert `app.evaluate` can fire, and a
// room only if configuration names it.

import { api } from "./api";

export interface TrackRecordKind {
  key: string;
  label: string;
  how: string;
  /** The alert category that fires on it, or null: recorded, not alerted. */
  alert: string | null;
  /** Why it does not alert (or, beside an alert, what part never does):
   *  e.g. the tracked-wallets webhook's state. The server's own words. */
  why?: string | null;
}

export interface TrackAlertKind {
  key: string;
  label: string;
  what: string;
  /** null for a bar-free follow-up (price multiples, tokens moved out):
   *  it fires on what happened, not on a dollar size, so it has no bar. */
  usd_key: string | null;
}

export interface TrackBar {
  key: string;
  kind: string;
  label: string;
  unit: string;
  default: number;
  min: number;
  max: number;
}

export interface TrackVocab {
  record: TrackRecordKind[];
  alerts: TrackAlertKind[];
  defaults: { alerts_on: string[] };
  thresholds: TrackBar[];
  not_alerted: string[];
  not_alerted_why: string;
  evm: string;
  rules: {
    dca_min_buys: number;
    dca_window_days: number;
    large_change_pct: number;
    unpriced: string;
    /** The dust floor no ticked box goes under (the server's words). */
    dust?: string;
    /** How an airdrop or a mint is valued (a stored price, not proceeds). */
    inbound_price?: string;
    airdrop_recipients?: number;
  };
}

export interface TrackRoom {
  id: string;
  label: string;
  kind: string;
  /** This room's effective USD bars, by key. */
  thresholds: Record<string, number>;
}

export interface TrackEntry {
  address: string;
  chain: string;
  name: string | null;
  tracking: boolean;
  alerts: boolean;
  alerts_on: string[] | null;
  /** What the entry actually fires on (`trackprefs.kinds_on`, limited to
   * what a Track offers now) -- what the modal pre-fills. */
  alerts_effective?: string[] | null;
  thresholds: Record<string, number>;
  streamed: boolean;
  added: number | null;
  tracked_since: number | null;
  activated: number | null;
  room?: string;
  room_label?: string;
}

export interface TrackState {
  ok: boolean;
  address: string;
  family: string | null;
  nickname: string | null;
  entries: TrackEntry[];
}

export interface TrackResult {
  ok: boolean;
  address: string;
  outcome: string;
  room?: string;
  room_label?: string | null;
  entry?: TrackEntry | null;
  webhook?: string | null;
  tracking?: boolean;
  alerts?: boolean;
  /** The canonical nickname as stored after this Track (null: none, or the
   *  store did not answer). */
  nickname?: string | null;
  /** This Track wrote the canonical nickname. */
  named?: boolean;
}

export interface TrackBody {
  room: string;
  nickname?: string;
  alerts_on?: string[];
  thresholds?: Record<string, number>;
  tracking?: boolean;
  /** Remove from this room's list (its record is kept). */
  remove?: boolean;
}

/** The family a chain belongs to: Solana is streamed, the rest are EVM. */
export const isEvm = (chain: string) => chain !== "solana";

export const trackPath = (chain: string, address: string) =>
  `/wallets/${chain}/${encodeURIComponent(address)}/track`;

export const postTrack = (chain: string, address: string, body: TrackBody) =>
  api.post<TrackResult>(`/wallets/${chain}/${encodeURIComponent(address)}/track`, body);

// ------------------------------------------------- the performance page --

export interface TrackedPosition {
  token: string;
  symbol: string | null;
  qty: number | null;
  cost_basis_usd: number | null;
  /** Accumulated buy size: every PRICED buy of the token on record (the
   *  ledger's lifetime figure, not only this bag). Null, never $0, when no
   *  buy was priced; `invested_floor` = some buys were not, so "at least". */
  invested_usd: number | null;
  invested_floor: boolean;
  avg_entry_usd: number | null;
  value_usd: number | null;
  unrealised_usd: number | null;
  realised_usd: number | null;
  roi_pct: number | null;
  hold_seconds: number | null;
  buys: number | null;
  sells: number | null;
  first_buy_ts: number | null;
  last_buy_ts: number | null;
  price_state: string | null;
  price_age: number | null;
  held_state: string | null;
}

export interface TrackedTrade {
  ts: number | null;
  side: string;
  token: string;
  symbol: string | null;
  qty: number | null;
  usd: number | null;
  price_usd: number | null;
  position_before: number | null;
  position_after: number | null;
  usd_basis: string | null;
  /** A sale's realised P&L; null when unknown (never $0) and on a buy. */
  realised_usd?: number | null;
  /** The sale closed its bag, by the ledger's own rule; null on a buy. */
  bag_closed?: boolean | null;
  tx_hash: string | null;
}

export interface TrackedList {
  room: string;
  room_label: string;
  owner: boolean;
  tracking: boolean;
  alerts: boolean;
  alerts_on: string[] | null;
  thresholds: Record<string, number>;
  since: number | null;
}

export interface TrackedRow {
  address: string;
  chain: string;
  family: string;
  nickname: string | null;
  nickname_source: string | null;
  lists: TrackedList[];
  tracked_by_others: number;
  tracking: boolean;
  alerts: boolean;
  coverage: { mode: string; observed_from: number | null; note: string };
  read: boolean;
  read_error?: string;
  no_trades?: boolean;
  totals: {
    realised_usd: number | null;
    unrealised_usd: number | null;
    total_pnl_usd: number | null;
    value_usd: number | null;
    cost_basis_usd: number | null;
    invested_usd: number | null;
    open_positions: number | null;
    closed_positions: number | null;
    valued_positions: number | null;
    unvalued_positions: number | null;
    positions_without_cost: number | null;
    unbacked_proceeds_usd: number | null;
    trades: number | null;
    buys: number | null;
    sells: number | null;
    first_trade_ts: number | null;
    last_trade_ts: number | null;
    /** Closed positions with a known result, and how many made money. */
    graded_closed: number;
    won_closed: number;
    /** None when no closed position has a known result -- never 0%. */
    win_rate_pct: number | null;
    /** Open bags with a price but no priced buy: unrealised unknown. With
     *  this or `unvalued_positions` above 0 the unrealised sum is partial. */
    uncosted_positions?: number;
  } | null;
  positions: TrackedPosition[];
  positions_more?: number;
  recent: TrackedTrade[];
  buys_7d: number | null;
  sells_7d: number | null;
  dca_adds_7d: number | null;
  /** Dollars across those adds: priced adds only (null when none was
   *  priced); `dca_usd_floor_7d` = some adds were not, so "at least". */
  dca_usd_7d: number | null;
  dca_usd_floor_7d: boolean;
  dca_unpriced_7d: number | null;
  dca_tokens: {
    token: string;
    symbol: string | null;
    adds: number;
    usd: number | null;
    usd_floor: boolean;
  }[];
  last_activity_ts: number | null;
  truncated?: boolean;
}

export interface TrackedPerformance {
  ok: boolean;
  reason?: string;
  /** When the SERVER built these figures (epoch seconds) -- not when the
   *  browser fetched them -- and how long its cache may serve them. */
  generated_at: number;
  cache_ttl_s: number;
  who: string;
  chain: string | null;
  rows: TrackedRow[];
  summary: {
    wallets: number;
    streamed: number;
    alerting: number;
    realised_usd: number | null;
    unrealised_usd: number | null;
    value_usd: number | null;
    open_positions: number | null;
    /** Over the wallets whose ledger answered; null when some did not and
     *  none of the rest traded -- unknown, never 0. */
    active_24h: number | null;
    dca_adds_7d: number | null;
    dca_usd_7d: number | null;
    dca_usd_floor_7d: boolean;
    /** Open positions with a stored price, and without: Unrealised and Open
     *  value are sums over the priced ones only. */
    valued_positions: number | null;
    unvalued_positions: number | null;
    with_pnl: number;
    /** Wallets with a realised result: what the realised sum is over. */
    with_realised?: number;
    /** Open bags whose unrealised is unknown (priced, no priced buy). */
    uncosted_positions?: number | null;
    /** Wallets whose ledger could not be read: counts are floors. */
    unread?: number;
    /** Wallets with at least one recorded trade (0: an empty answer). */
    with_trades?: number;
  };
  rooms: { id: string; label: string }[];
  note: string;
  provider_calls: number;
}

// ------------------------------------------------ performance over time --

/** One stored day of a tracked wallet (`wallet_perf_daily`). A blank is a
 *  figure the snapshot could not establish -- never $0. */
export interface PerfDay {
  day: number;
  realised_usd: number | null;
  unrealised_usd: number | null;
  total_pnl_usd: number | null;
  value_usd: number | null;
  cost_basis_usd: number | null;
  open_positions: number | null;
  valued_positions: number | null;
  unvalued_positions: number | null;
  win_rate_pct: number | null;
  graded_closed: number | null;
  trades: number | null;
  entries_open: number | null;
  entries_2x: number | null;
  entries_5x: number | null;
  entries_10x: number | null;
  best_multiple: number | null;
}

/** What became of a wallet's entries, in one line for its card. */
export interface EntrySummary {
  total: number;
  capped: boolean;
  open: number;
  exited: number;
  hit_2x: number;
  hit_5x: number;
  hit_10x: number;
  /** The best peak multiple MEASURED; null when none was. */
  best_peak: number | null;
  unmeasured: number;
  newest_ts: number | null;
}

/** The Tracked Wallets row, with the history the build attaches. */
export type TrackedRowWithHistory = TrackedRow & {
  series_30d?: PerfDay[];
  entries?: EntrySummary | null;
};

// --------------------------------------------------- the tracked alerts --

export interface TrackedChip {
  key: string;
  label: string;
  n: number;
}

/** One card a tracked wallet raised, in one room (`tracked_alerts`). */
export interface TrackedAlert {
  id: number;
  chain: string;
  token: string;
  symbol: string | null;
  wallet: string;
  nickname: string | null;
  kind: string;
  kind_label: string;
  /** entry / exit / transfer / multiple / confluence: the badge's tone. */
  group: string;
  state: string;
  sent: boolean;
  /** "Sent", or "Not sent: <why>" -- the server's own sentence. */
  status: string;
  why: string | null;
  room: string;
  room_label: string;
  message_id: number | null;
  reply_to: number | null;
  replied_to: { id: number | null; kind: string | null; kind_label: string | null;
                created_at: number | null; message_id: number } | null;
  /** null is an unpriced card, never $0. */
  usd: number | null;
  qty: number | null;
  price_usd: number | null;
  mcap_usd: number | null;
  multiple: number | null;
  tx_hash: string | null;
  categories: string[];
  detail: Record<string, unknown> | null;
  created_at: number;
}

export interface TrackedAlertFeed {
  ok: boolean;
  reason?: string;
  rows: TrackedAlert[];
  total: number;
  offset: number;
  limit: number;
  chips: TrackedChip[];
  by_state: Record<string, number>;
  note: string;
}

export interface TrackedEntry {
  token: string;
  symbol: string | null;
  entry_tx: string;
  entry_ts: number;
  entry_price_usd: number | null;
  entry_mcap_usd: number | null;
  entry_market_basis: string | null;
  cost_usd: number | null;
  buys: number | null;
  multiple_now: number | null;
  last_mcap_usd: number | null;
  last_price_ts: number | null;
  peak_multiple: number | null;
  peak_mcap_usd: number | null;
  peak_ts: number | null;
  milestones: { rung: string; ts: number }[];
  state: string;
  /** holding / sold N% / exited at Nx / moved out (not sold) / unknown. */
  state_label: string;
  sold_pct: number | null;
  realised_usd: number | null;
  exit_multiple: number | null;
  exited_at: number | null;
  /** Why this entry has no multiple (`tracked_outcomes.entry_view`: the
   *  fill's own cap failed the credibility test), else null. */
  multiple_why?: string | null;
  /** The multiple at +1h / +6h / +24h: the sample nearest each inside its
   *  tolerance, by the wallet page's forward-return rule
   *  (`forward_returns.horizon_point`). Null = no sample landed there. */
  x_1h?: number | null;
  x_6h?: number | null;
  x_24h?: number | null;
}

export interface TrackedHistory {
  ok: boolean;
  reason?: string;
  chain: string;
  wallet: string;
  nickname: string | null;
  days: number;
  series: PerfDay[];
  first_day: number | null;
  entries: TrackedEntry[];
  entries_capped: boolean;
  summary: EntrySummary;
  chips: TrackedChip[];
  total_cards: number;
  rooms: { room: string; room_label: string; tracking: boolean; alerts: boolean }[];
  tracked_by_others: number;
  links: { wallet: string; tracked: string; alerts: string };
  note: string;
}

/** The Tracked Alerts page for a wallet (and optionally a token). */
export const trackedAlertsHref = (chain: string | null | undefined, wallet: string,
                                  token?: string) => {
  const q = new URLSearchParams();
  if (chain && chain !== "evm") q.set("chain", chain);
  q.set("wallet", wallet);
  if (token) q.set("token", token);
  return `/admin/tracked-alerts?${q}`;
};

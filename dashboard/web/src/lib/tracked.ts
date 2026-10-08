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
}

export interface TrackAlertKind {
  key: string;
  label: string;
  what: string;
  usd_key: string;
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
}

export interface TrackBody {
  room: string;
  nickname?: string;
  alerts_on?: string[];
  thresholds?: Record<string, number>;
  tracking?: boolean;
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
  } | null;
  positions: TrackedPosition[];
  positions_more?: number;
  recent: TrackedTrade[];
  buys_7d: number | null;
  sells_7d: number | null;
  dca_adds_7d: number | null;
  dca_tokens: { token: string; symbol: string | null; adds: number }[];
  last_activity_ts: number | null;
  truncated?: boolean;
}

export interface TrackedPerformance {
  ok: boolean;
  reason?: string;
  generated_at: number;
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
    active_24h: number;
    dca_adds_7d: number | null;
    with_pnl: number;
  };
  rooms: { id: string; label: string }[];
  note: string;
  provider_calls: number;
}

// The shapes the wallet-intelligence routes return, and the words they use.
//
// Loose on purpose, like `api.ts`: the API is the source of truth and pinning
// every field twice is two definitions that drift. What IS pinned here is the
// vocabulary — statuses, windows, sort keys — because those are compared
// against strings in a dozen components and a typo in one of them is a filter
// that silently matches nothing.

import { api, download } from "./api";

export const STATUSES = [
  "OBSERVED",
  "INTERESTING",
  "CANDIDATE",
  "REVIEWED",
  "WATCHER",
  "IGNORED",
  "SNOOZED",
] as const;
export type Status = (typeof STATUSES)[number];

export const WINDOWS = ["30d", "90d", "6m", "1y", "all"] as const;
export type Window = (typeof WINDOWS)[number];

export const SOURCES = [
  "WATCH_ALERT",
  // Every wallet a /scan or a dashboard Discovery run surfaces is observed
  // under this source, and it was missing here -- so the Sources filter
  // could not select the largest single origin of wallets in the store.
  "WALLET_DISCOVERY",
  // /toptraders candidates: the best historical traders of one token.
  "TOP_TRADERS",
  // Early buyers of a 5x+ winner who were early in another winner too.
  "WINNER_EXCAVATION",
  "SCAN",
  "DCA",
  "CLUSTER",
  "MANUAL",
  "TRACKING",
] as const;

// Mirrors `wallet_intel.ORDERS`. A key not in that dict falls back to the
// default server-side rather than erroring, so a stale option here degrades to
// "sorted by discovery" instead of an empty page.
export const ORDERS: [string, string][] = [
  ["discovery", "Discovery value"],
  ["signals", "Signals seen"],
  ["tokens", "Tokens"],
  ["best_signal", "Best signal"],
  ["avg_signal", "Average signal"],
  ["worth", "Wallet worth"],
  ["capital", "Observed capital"],
  ["recent", "Last active"],
  ["discovered", "Date discovered"],
  ["trades", "Trades"],
  ["smart_money", "Smart money"],
  ["bot", "Automation"],
];

export interface WalletRow {
  chain: string;
  address: string;
  status: Status;
  status_at: number | null;
  worth_usd: number | null;
  worth_kind: string | null;
  observed_capital: number | null;
  discovery_count: number | null;
  unique_tokens: number | null;
  unique_alerts: number | null;
  alert_types: string[];
  best_signal: number | null;
  avg_signal: number | null;
  discovery_value: number | null;
  first_observed_ts: number | null;
  last_observed_ts: number | null;
  data_quality: string | null;
  quality: string | null;
  trade_count: number | null;
  bot_score: number | null;
  smart_money_score: number | null;
  tx_count: number | null;
  tx_count_exact: number | null;
}

export interface Leaderboard {
  rows: WalletRow[];
  total: number;
  limit: number;
  offset: number;
  order_by: string;
  order_dir?: "asc" | "desc";
  /** The order_by keys the DATABASE accepts, served with the rows. */
  sortable?: string[];
  filters: Record<string, unknown>;
  bot_note: string;
  // Whether anything has EVER written an automation score. False means
  // the three bot controls cannot filter and are shown switched off.
  bot_scored?: boolean;
}

export interface Perf {
  window: string;
  signals: number;
  graded: number;
  ungraded: number;
  wins: number;
  losses: number;
  win_rate: number | null;
  median_roi: number | null;
  avg_roi: number | null;
  best_roi: number | null;
  worst_roi: number | null;
  median_peak: number | null;
  peak_roi: number | null;
  graded_peaks: number;
  max_drawdown: number | null;
  closed_positions: number;
  open_positions: number;
  realised_usd: number | null;
  unrealised_usd: number | null;
  unrealised_note: string;
  position_roi_median: number | null;
  median_hold_seconds: number | null;
  x2_rate: number | null;
  x5_rate: number | null;
  x10_rate: number | null;
}

export interface TrustScore {
  score: number | null;
  band: string;
  why: string[];
  cautions: string[];
  missing: string[];
  parts: Record<string, number>;
}

export interface StyleTag {
  label: string;
  evidence: string[];
  confidence: string;
}

export interface Dossier {
  chain: string;
  address: string;
  known: boolean;
  registry: Record<string, unknown> | null;
  status: { status: Status; reason?: string; changed_at?: number;
            changed_by?: string; default?: boolean;
            snoozed_until?: number | null };
  status_history: { to_status: string; from_status: string | null;
                    changed_at: number; changed_by: string | null;
                    reason: string | null }[];
  watcher: Record<string, unknown> | null;
  discovery: {
    score: { score: number | null; confidence: string; reason: string;
             evidence: Record<string, unknown>; missing: string[] };
    recommend: { recommended: boolean; evidence: string[]; blockers: string[];
                 thresholds: Record<string, number>; confidence: string };
    stats: Record<string, number | null>;
  };
  trust: TrustScore;
  style: { styles: StyleTag[]; unavailable: string[]; note: string };
  origin: {
    confidence: "VERIFIED" | "PARTIAL" | "UNKNOWN";
    why: string;
    first_tx_ts: number | null;
    tx_count: number | null;
    tx_count_exact: boolean;
    first_trade: { token: string; symbol: string | null; side: string;
                   usd: number | null; ts: number } | null;
    first_observation: { token: string; symbol: string | null;
                         observed_at: number; alert_type: string | null;
                         source: string } | null;
    first_funding: { src: string; usd: number | null; ts: number | null;
                     is_exchange: number } | null;
    first_non_exchange_funder: { src: string; usd: number | null;
                                 ts: number | null } | null;
    note: string;
  };
  windows: Record<string, Perf>;
  profit_capture: {
    rows: { token: string; symbol: string | null; cost_usd: number;
            realised_usd: number; exit_roi_pct: number;
            token_peak_pct: number | null; capture_pct: number | null;
            closed_ts: number; why_unmeasured: string | null }[];
    median_capture: number | null;
    measured: number;
    unmeasurable: number;
    note: string;
  };
  timeline: TimelineEvent[];
  relationships: { other: string; kind: string; score: number;
                   confidence: string; evidence: Record<string, unknown>;
                   first_seen: number | null; last_seen: number | null }[];
  trail: { token: string; symbol: string | null; sightings: number;
           best_signal: number | null; alert_type: string | null;
           source: string | null; first_seen: number;
           last_seen: number }[];
  observations: Record<string, unknown>[];
  labels: Record<string, unknown>[];
}

export interface TimelineEvent {
  ts: number;
  kind: string;
  token?: string | null;
  symbol?: string | null;
  detail?: string;
  usd?: number | null;
  signal_score?: number | null;
  alert_id?: number | null;
  labels?: string[];
  by?: string | null;
}

export interface Tracking {
  tracking: boolean;
  chain?: string;
  wallet?: string;
  status?: string;
  chat_id?: number | null;
  intervals: string[];
  events: string[];
  thresholds: Record<string, number>;
  expires_in?: number | null;
  expires_at?: number | null;
  checks?: number;
  events_fired?: number;
  no_change?: number;
  last_checked?: number | null;
  next_check?: number | null;
  last_error?: string | null;
  coverage: string;
  provider_calls?: number;
}

/** Build the query string BOTH the list and the export are driven by (§25). */
export function filterParams(f: Record<string, unknown>): URLSearchParams {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(f)) {
    if (v === null || v === undefined || v === "") continue;
    p.set(k, typeof v === "boolean" ? (v ? "1" : "0") : String(v));
  }
  return p;
}

/**
 * Export whatever the screen is currently showing.
 *
 * Takes the SAME filter object the list is built from and hands it to the same
 * parameter names. That is what makes "42 wallets match" and the file agree —
 * on this side by construction, on the server side because both routes end in
 * one `leaderboard` call.
 */
export function exportWallets(f: Record<string, unknown>, fmt: string) {
  const p = filterParams(f);
  p.set("fmt", fmt);
  p.delete("limit");
  p.delete("offset");
  return download(`/intel/export?${p}`);
}

/** The token's wallets through the VIEW the panel is showing -- the server
 *  applies the same filter and order (`wallet_export.TOKEN_VIEWS`) over the
 *  whole set. It sent no view, so "Biggest sellers" downloaded everyone. */
export const exportToken = (chain: string, token: string, fmt: string,
                            view?: string) =>
  download(`/intel/tokens/${chain}/${token}/export?fmt=${fmt}`
           + (view && view !== "all" ? `&view=${encodeURIComponent(view)}` : ""));

export const exportWallet = (chain: string, address: string, fmt: string) =>
  download(`/intel/wallets/${chain}/${address}/export?fmt=${fmt}`);

export const setStatus = (chain: string, address: string, body: unknown) =>
  api.post(`/intel/wallets/${chain}/${address}/status`, body);

export const setWatcher = (chain: string, address: string, body: unknown) =>
  api.post(`/intel/wallets/${chain}/${address}/watcher`, body);

export const setTracking = (chain: string, address: string, body: unknown) =>
  api.post<Tracking>(`/intel/wallets/${chain}/${address}/tracking`, body);

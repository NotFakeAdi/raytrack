// Wallet Discovery: paste a contract, get the wallets worth watching.
//
// Web only (§1). There is deliberately no Telegram command for this — the
// alert path is unchanged and discovery is a research tool somebody opens,
// not something that interrupts a room.
//
// The page holds no scoring, no exclusion rules and no thresholds. Every
// number and every word comes from /discovery/*, including the exclusion
// codes and the sort keys, because a TypeScript copy of those silently stops
// matching the day one is renamed in Python.
//
// ONE WORKSPACE, in the order a person works it (Track D, 2026-10-14,
// owner priority 2): what the page is for; the scan's configuration
// (contract, chain, mode, the pool rule in a line); the work in flight (a
// scan, or the Rescan-all job as a Mission Control card -- 168.jpg); the
// latest result, its good wallets first; what needs attention (each
// failure's sentence, its action, Retry -- status first, 165.jpg); then
// every contract scanned before. ONE poll (`/discovery/queue`) feeds the
// progress; a run's own reads happen when it is opened.

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { TrackButton } from "../components/TrackWalletModal";
import { RosterWarnings, type RosterWarning } from "../components/RosterAction";
import { holdScroll, useUrlNumber, useUrlState } from "../lib/urlstate";
import { REFRESH, causeOf, useLive, useRefresh, type FailureCause, type Freshness } from "../lib/refresh";
import { scrollBehavior } from "../lib/motion";
import { useSearchParams } from "react-router-dom";
import { Segmented, type SegOption } from "../components/Segmented";
import { WalletRowActions } from "../components/WalletActions";
import { Who, type LedgerRun } from "./Scans";
import Pager from "../components/Pager";
import { usePeek } from "../components/QuickView";
import { Kpi, dur } from "../components/WalletIntel";
import { StoredVerdictChips, type StoredVerdict } from "../components/StoredVerdict";
import type { FeatureCell } from "../components/ChainTabs";
import {
  AttentionLine, AttentionSummary, BlockerBlock, JobFailures, JobFigures, JobProgress,
  OUTCOME_TONE, OutcomeNotice,
  RefusedNow, ScanLine, TechDetails, bySeverity, jobIsLive, nameOf, refusedWhy, refusedWords, severityNow,
  type AttentionItem, type BlockedNow, type LocalScan, type RescanJob, type RunningScan,
  type ScanOutcome,
} from "../components/ScanProgress";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock, NoticeBlock, PartialBlock, ReadFailedBlock } from "../components/StateBlock";
import {
  FullHistoryAction, PartialRead, isPartial, type FullHistory, type WalkScope,
} from "../components/FullHistory";
import { toast } from "../lib/toast";
import type { WindowRecord } from "../components/WalletSetTable";
import BulkScan from "../components/BulkScan";
import {
  Badge, Chain, Copy, DataState, Panel, Skeleton, StaleNote, Table, WalletLink,
  ago, num, price, stamp, usd,
} from "../lib/ui";

interface ChainOpt {
  key: string;
  name: string;
  /** The pipeline's own gate (`wallet_discovery.chain_supported`). */
  can_discover: boolean;
  missing: string[];
  /** The capability map's discover cell: UNSUPPORTED chains are not
   *  offered, UNAVAILABLE ones are offered with the button saying which
   *  key would serve them. */
  discover?: FeatureCell;
}
/** A scan mode, served by `/discovery/vocabulary` (`modes_vocabulary`):
 *  `chains` null = every chain Discovery runs; traders is Solana only, with
 *  the walk's own reason for the rest. */
interface ScanMode {
  key: "both" | "notable" | "traders" | string;
  label: string;
  hint: string | null;
  default: boolean;
  chains: string[] | null;
  unsupported_why: string | null;
}
/** The top-traders pool rule, served: the page never types its numbers. */
interface PoolRule {
  default: number;
  large: number;
  large_cap_usd: number;
  /** "interleaved": EXACTLY `default` (or `large`) unique wallets, taken in
   *  turn from `rankings` -- never a union of top-N cuts. */
  rule?: string;
  rankings?: string[];
  return_min_cost_usd?: number;
}
interface Vocab {
  exclusions: { code: string; label: string }[];
  labels: string[];
  sorts: string[];
  caps: { max_holders: number; max_deep: number };
  chains: ChainOpt[];
  modes?: ScanMode[];
  pool?: PoolRule;
}

/** A pool decision (`top_traders.pool_for`): 30, or 100 above a verified
 *  market-cap line, with why -- a fallback always says why. */
interface PoolDecision {
  size: number;
  basis: "verified_mcap" | "fallback" | "default" | string;
  state: string | null;
  mcap_usd: number | null;
  source: string | null;
  why: string | null;
}
interface Run {
  id: number;
  chain: string;
  token: string;
  symbol: string | null;
  started_at: number;
  finished_at: number | null;
  status: string;
  analysed: number;
  excluded: number;
  qualified: number;
  /** §21. `qualified` counts every wallet that was not EXCLUDED, INSUFFICIENT
   *  DATA ones included — so it was being read as "these are good" while
   *  meaning "we did not reject these". These two say which. Nullable
   *  because runs recorded before the split have neither. */
  usable: number | null;
  needs_evidence: number | null;
  high_confidence: number;
  duration_ms: number | null;
  error: string | null;
  stages?: Record<string, number>;
  token_context?: Record<string, unknown>;
  /** The global ledger (.165): where the run came from and who asked, and
   *  the counts kept apart -- read, notable, enriched, not notable. */
  source?: string;
  telegram_id?: number | null;
  telegram_username?: string | null;
  telegram_name?: string | null;
  holders_read?: number | null;
  notable?: number | null;
  enriched?: number | null;
  not_notable?: number | null;
  what_changed?: LedgerRun["what_changed"];
  /** .399: the run's linked top-30 walk (`wallet_discovery.top_traders_of`). */
  top_traders?: TTBlock | null;
  /** The 2026-10-09 brief: the wallet check of this scan's own wallets
   *  (`wallet_discovery.run_check`). Absent on a server that does not
   *  compute it -- the panel is then not drawn, never drawn as zeros. */
  wallet_check?: WalletCheck | null;
  /** The 2026-10-10 report: a top-traders walk opened as a holder scan read
   *  "68 holders read, and none is a top wallet" (68 was the traders it
   *  saw). `kind` says which it is; a walk links the scan that asked for it
   *  (`asked_by_run`) and counts in its own words (`walk_counts`). */
  kind?: "holder_scan" | "top_traders_walk" | string;
  asked_by_run?: { id: number; source: string; started_at: number | null; status: string } | null;
  walk_counts?: {
    traders_seen: number | null; with_pnl: number | null; ranked: number | null;
    realised?: number | null; marked?: number | null; strong?: number | null;
    /** Traders with NO P&L at all (`not_ranked` is its older name): the
     *  wallets with a P&L below the cut are `below_cut`, never in it. */
    no_pnl?: number | null; below_cut?: number | null; realised_extra?: number | null;
    not_ranked?: number | null; excluded?: number | null; rank_basis?: string | null;
    /** "interleaved" (exactly the top N unique wallets) or "union" (older). */
    pool_rule?: string | null;
    /** With a P&L on a position under the size floor: counted, never
     *  ranked (the Cali report). Absent on a walk stored before. */
    dust?: number | null; rank_min_size_usd?: number | null;
    /** What the ranking is over (`top_traders.scope_of`). */
    scope?: WalkScope | null;
  } | null;
  /** The scan's outcome in one vocabulary (`services/scan_outcome`, the
   *  2026-10-14 master prompt 3.2): COMPLETE / EMPTY / PARTIAL / rate-limited
   *  / quota or key / timeout / invalid address / unsupported chain /
   *  internal error. On a run page it is the CONTRACT's (holders combined
   *  with the walk); `derived` = read from an older run's status. */
  outcome?: ScanOutcome | null;
  /** A holder scan that is NOT a result (failed, or answered with no
   *  holders): the contract's saved result it left in place (Track D). */
  preserved_run_id?: number | null;
}

const isWalk = (r: Run | null | undefined) => r?.kind === "top_traders_walk";

/** An interleaved pool in words: the COUNT it holds, never the cap alone
 *  (the review: "exactly 30 unique wallets" beside a 12-row title). A token
 *  with fewer traders with a P&L than the pool holds fewer, and says so. */
const poolWords = (held: number | null, cap: number, partial = false) =>
  held != null && held < cap
    ? `${num(held)} unique wallet${held === 1 ? "" : "s"}${partial ? " most profitable in what was read" : ""} (of up to ${num(cap)}: no more had a P&L)`
    // A PARTIAL read's pool is never "the top N" of the token (the Cali
    // report, `top_traders.pool_sentence`).
    : partial ? `the ${num(cap)} unique wallets most profitable in what was read`
    : `exactly the top ${num(cap)} unique wallets`;

/** One contract in "Previously scanned" (`wallet_discovery.recent_contracts`):
 *  its newest HOLDER SCAN, or -- for a contract only ever walked -- its walk,
 *  marked `walk_only`. `scans` counts the kind shown; `walks` sits beside.
 *  `last_attempt`: a NEWER holder scan of it that did not finish (failed, or
 *  running now) -- the row's result is the older one, and says so. */
type ContractRow = Run & {
  scans?: number; walks?: number; walk_only?: boolean; kind?: string;
  last_attempt?: { run_id: number; status: string; started_at: number | null;
                   finished_at: number | null; outcome: ScanOutcome | null } | null;
  /** The CONTRACT's outcome: the holder read with its walk (`combine`) --
   *  holders read but the walk failed is PARTIAL, never complete. */
  contract_outcome?: ScanOutcome | null;
  /** What its run's wallet check counts (`_attach_found_counts`, the
   *  latest result's own numbers): kept holders, the token's traders (null
   *  with `traders_why` while the walk has not answered -- never 0) and the
   *  good wallets over both. Absent when the count could not be read. */
  found?: { holders: number | null; traders: number | null; good: number | null;
            traders_why: string | null;
            /** Found wallets with a verdict, and those still waiting for their
             *  history to be read (`_attach_found_counts`). Absent from an
             *  older server. */
            judged?: number; waiting?: number;
            /** Of the waiting, never put in the history line (it was full). */
            not_queued?: number } | null;
};

/** The contracts whose EVERY holder scan failed (`wallet_discovery.
 *  never_read_contracts`): no row in "Previously scanned", so Needs
 *  attention lists them -- the ones a person can act on (worth asking again,
 *  or a key to fix) first, then the permanent ones (a bad address, an
 *  unsupported chain; `permanent` counts those), each with its newest
 *  failed run and its sentence; `total` counts past the listed rows. */
interface NeverRead {
  rows: { chain: string; token: string; symbol: string | null; run_id: number;
          started_at: number | null; finished_at: number | null; source: string | null;
          outcome: ScanOutcome }[];
  total: number;
  permanent: number;
}

/** A history row's unknown trader count, in a word under its dash; the
 *  server's `traders_why` (`_TRADERS_WHY`) is its hover. */
type FoundCounts = NonNullable<ContractRow["found"]>;
/** "12 queued · 30 not queued": the waiting wallets split by whether the
 *  history line took them (`not_queued`: it was full, so a bulk scan's
 *  extra wallets wait for a later sweep, if ever). An older server sends
 *  no split: "N waiting". */
function waitWords(f: FoundCounts): string {
  const w = f.waiting ?? 0;
  const out = f.not_queued ?? 0;
  if (!out) return `${num(w)} waiting`;
  return w - out > 0 ? `${num(w - out)} queued · ${num(out)} not queued` : `${num(out)} not queued`;
}
function waitWhy(f: FoundCounts): string {
  const w = f.waiting ?? 0;
  const out = f.not_queued ?? 0;
  return `${num(w)} of its wallets have no verdict yet: a wallet is judged once its trading history is read.`
    + (w - out > 0 ? ` ${num(w - out)} are queued for that read.` : "")
    + (out ? ` ${num(out)} were not queued — the history line was full — and wait for a later sweep.` : "");
}

const TRADERS_SHORT: Record<string, string> = {
  "still being walked": "walking", "the walk failed": "walk failed",
  "not read on this chain": "unsupported", "not asked for": "not asked",
};

/** A chain's name in a sentence (the chip shows the key). */
const CHAIN_WORD: Record<string, string> = {
  solana: "Solana", ethereum: "Ethereum", base: "Base", bnb: "BNB Chain", robinhood: "Robinhood Chain",
};

/** Of Rescan all's set, how many the press skips NOW (`discovery_queue.
 *  refused_counts`): listed rows and failed-only contracts on a chain
 *  refused by a key nobody set, and that refusal's short words by chain. */
interface RefusedCounts {
  listed: number;
  failed_only: number;
  chains: Record<string, string>;
}

/** Scroll `el` into view BELOW the sticky top bar, whose bottom edge is
 *  MEASURED now (`--stuck-top`, read by the element's scroll margin): one
 *  row on a desktop, two on a phone. A copied 72px left the jump's panel
 *  title under the phone's taller bar (the Track D re-review, N6). */
function jumpTo(el: HTMLElement | null, block: ScrollLogicalPosition = "start") {
  if (!el) return;
  const bar = Math.max(0, document.querySelector(".topbar")?.getBoundingClientRect().bottom ?? 0);
  el.style.setProperty("--stuck-top", `${Math.round(bar)}px`);
  el.scrollIntoView({ behavior: scrollBehavior(), block });
}

/** An outcome as a badge, its ONE sentence on hover (what happened, what
 *  was kept, what to do -- `scan_outcome.sentence`); an older payload's
 *  why and retry word instead. The tones are the progress panel's. */
function OutcomeBadge({ o, prefix }: { o: ScanOutcome; prefix?: string }) {
  const title = o.sentence ?? [o.why, o.pending,
                 o.retryable === false ? "permanent: asking again changes nothing"
                   : o.retryable ? "worth asking again" : null]
    .filter(Boolean).join("\n");
  return (
    <Badge tone={OUTCOME_TONE[o.code] ?? "muted"} title={title || undefined}>
      {prefix ? `${prefix} ` : ""}{o.label ?? o.code}
    </Badge>
  );
}

/** A good top trader's figures ON THE TOKEN (`wallet_discovery.
 *  _trader_figures`): the total the walk ranked by, realised and the open
 *  bag apart, return %. Unknown stays unknown. */
interface GoodTrader {
  rank: number | null;
  total_usd: number | null;
  realised_usd: number | null;
  unrealised_usd: number | null;
  pnl_basis: string | null;
  return_pct: number | null;
  invested_usd: number | null;
  still_holding: boolean | null;
  sells: number | null;
  realised_state: string | null;
  realised_why: string | null;
  open_unmarked: boolean;
  unrealised_why: string | null;
  mark_usd: number | null;
  mark_ts: number | null;
  kept_for: string | null;
}
/** A good wallet the check names: an address, or a row with its chain.
 *  Since the 2026-10-14 report each carries its `role` -- found as a top
 *  trader (with its P&L on the token) or a notable holder (with its
 *  position) -- for the run's lead section. */
type GoodRef = string | { chain?: string | null; wallet: string; nickname?: string | null;
                          label?: string | null; why?: string | null;
                          /** Kept on Good wallets under the rule, or in a
                           *  weak quarter (`wallet_roster.warnings`). */
                          warnings?: RosterWarning[] | null;
                          role?: "traders" | "holders" | string;
                          also_holder?: boolean;
                          trader?: GoodTrader | null;
                          position_usd?: number | null;
                          worth_usd?: number | null };

/** How far the second wallet check has got for one scan. Each count is
 *  nullable: a count the server could not read is said so, never 0. */
interface WalletCheck {
  found?: number | null;
  holders?: number | null;
  traders?: number | null;
  /** Wallets whose history has been read. */
  read?: number | null;
  /** In the history-reading line, not read yet. */
  waiting?: number | null;
  /** Never asked for: not in the line at all. */
  not_queued?: number | null;
  judged?: number | null;
  good?: number | null;
  good_wallets?: GoodRef[] | null;
  /** Owner, 2026-10-11: the scan's mode, the split by role (inclusive: a
   *  wallet found both ways counts in each) and the ONE outcome sentence
   *  (`wallet_discovery._outcome`) -- never "none good" while a wallet is
   *  still unread. Absent on an older server: nothing is drawn for it. */
  mode?: "both" | "notable" | "traders" | string;
  overlap?: number | null;
  insufficient?: number | null;
  pending?: number | null;
  by_role?: Record<"holders" | "traders", {
    found: number; read: number; waiting: number; failed: number;
    not_queued: number; judged: number; good: number; insufficient: number;
    pending: number;
  }> | null;
  /** The trader half: a failure, or a wait on the allowance, in ONE
   *  sentence (`_walk_said`); the raw why only in technical details. */
  walk?: { state: string; why: string | null; sentence?: string | null;
           outcome?: ScanOutcome | null } | null;
  outcome?: { code: string; text: string; parts: string[] } | null;
}

/** One of the walk's top 30, with the wallet's STORED verdict beside it.
 *  The rank's P&L is said apart: `total_usd` (what it ranked by) =
 *  realised + the open bag marked at the walk's price (`unrealised_usd`);
 *  `pnl_basis` names the halves. Absent on a walk ranked by realised. */
interface TTRow {
  chain: string;
  wallet: string;
  rank: number | null;
  realised_usd: number | null;
  unrealised_usd?: number | null;
  total_usd?: number | null;
  pnl_basis?: string | null;
  open_unmarked?: boolean;
  unrealised_why?: string | null;
  /** No realised figure: "none" (never sold) or "unknown" (sold, no sale
   *  priced -- `realised_why`). Absent on an older walk: `sells` decides. */
  realised_state?: string | null;
  realised_why?: string | null;
  /** What the open bag was valued at, and when. */
  mark_usd?: number | null;
  mark_ts?: number | null;
  /** "realised": a realised winner kept below the total cut. */
  kept_for?: string | null;
  /** trader, or holder+trader when the scan also kept it as a holder. */
  found_as?: string;
  return_pct: number | null;
  invested_usd: number | null;
  hold_seconds: number | null;
  still_holding: boolean | null;
  first_ts: number | null;
  trades: number | null;
  buys: number | null;
  sells: number | null;
  confidence: string | null;
  strong?: boolean;
  strong_why?: string[];
  verdict: StoredVerdict | null;
}

/** The 'Top traders' panel: the walk a /scan or Discovery run asked for. */
interface TTBlock {
  discovery_run_id: number;
  state: "queued" | "running" | "done" | "unsupported" | "failed" | "off" | "not_requested" | string;
  why: string | null;
  /** A failed walk, or one waiting on the used-up allowance, in ONE
   *  sentence (`wallet_discovery._walk_said`, the Track D review: the raw
   *  why was the message); the raw why rides in `outcome`, folded. */
  sentence?: string | null;
  outcome?: ScanOutcome | null;
  origin: string | null;
  found_via: string | null;
  requested_at: number | null;
  queued_at: number | null;
  reused: boolean;
  walk_run_id: number | null;
  position?: number | null;
  rows: TTRow[];
  /** This walk's pool (the default, or the large pool above a verified cap).
   *  `pool_rule` "interleaved" = exactly that many unique wallets; "union" =
   *  an older walk's cuts together (`realised_cap` was its realised cut). */
  candidate_cap: number;
  pool_rule?: string | null;
  realised_cap?: number | null;
  pool?: PoolDecision | null;
  page: string;
  symbol?: string | null;
  started_at?: number | null;
  finished_at?: number | null;
  strong?: number | null;
  measured?: number | null;
  unmeasured?: number | null;
  realised_count?: number | null;
  marked?: number | null;
  /** What open bags were valued at: the median of the walk's newest few
   *  real-sized priced trades (`basis` says which), up to `ts`. */
  mark?: { usd: number; ts: number | null; basis: string } | null;
  /** How many wallets each ranking took into the pool: by total, by
   *  realised, by return % over the priced-cost floor (on an interleaved
   *  walk they add up to the pool; absent on an older walk). */
  by_total?: number | null;
  realised_extra?: number | null;
  return_extra?: number | null;
  return_min_cost_usd?: number | null;
  /** "total" (realised + open bag) or "realised" (a walk stored before). */
  rank_basis?: string | null;
  /** The walk's own page: this block IS the run, not a walk it asked for. */
  is_walk?: boolean;
  /** What the ranking is over (`top_traders.scope_of`, the Cali report): a
   *  partial walk is "most profitable in what was read", never "top 30". */
  scope?: WalkScope | null;
  /** With a P&L, under the size floor: counted, never ranked. */
  dust?: number | null;
  rank_min_size_usd?: number | null;
  /** "Read the full history": the cost said first, its state once asked.
   *  null when there is nothing to offer (complete, not finished). */
  full_history?: FullHistory | null;
  depth?: string | null;
  /** The partial walk a full read replaced on this scan. */
  deepened_from?: number | null;
  /** On a full-read walk's own page: the partial walk it read further. */
  deepens?: number | null;
  coverage?: { complete?: boolean; reached_start?: boolean; more_history?: boolean;
               transactions_read?: number; signatures_seen?: number;
               unread_transactions?: number; stopped?: string | null;
               trades?: number; traders?: number } | null;
  /** The token's top traders the wallet check COUNTS that this walk does
   *  not list (`_traders_beside_walk`, the rd-discovery review D2): ranked
   *  by another walk of the token (`walk_run_id`). Walk rows + these = the
   *  "Top traders" count the found card and the history say. */
  others?: (TTRow & { walk_run_id?: number | null })[];
}

interface DWallet {
  /** 30D / 60D / 90D position win rate (the Good list's ledger records);
   *  null when the read failed -- never "no trades". */
  windows?: Record<string, WindowRecord | null> | null;
  category?: string | null;
  groups?: string[];
  wallet: string;
  chain: string;
  rank: number | null;
  alpha_quality: number | null;
  discovery_score: number | null;
  trust_score: number | null;
  early_entry: number | null;
  wallet_quality: number | null;
  bot_score: number | null;
  mm_score: number | null;
  excluded: number;
  exclusion_code: string | null;
  exclusion_reason: string | null;
  label: string | null;
  sample_size: number | null;
  data_quality: string | null;
  token_metrics: (Record<string, number | string | null> & {
    /** What the holder scan read about this wallet: facts, not scores. */
    scan?: {
      worth_usd?: number | null; tx_count?: number | null;
      buys?: number | null; sells?: number | null;
      entry_mcap?: number | null; pnl_pct?: number | null;
      net_usd?: number | null; realised_usd?: number | null;
      record_closes?: number | null; record_wins?: number | null;
      record_win_rate?: number | null;
      gmgn_period?: string | null; gmgn_win_rate?: number | null;
      gmgn_tokens?: number | null; gmgn_realised_usd?: number | null;
      first_ever_action?: boolean | null;
      dormant_gap_days?: number | null; dormant_gap_sec?: number | null;
      woke_sec?: number | null; last_active_before_ts?: number | null;
      first_tx_ts?: number | null; last_tx_ts?: number | null;
      entry_ts?: number | null; position_usd?: number | null;
      reasons?: unknown[];
      /** How it came to hold the token (.189): bought, airdropped (one
       *  transaction to 3+ wallets) or received by transfer; and whether the
       *  entry was priced from the pool's candles or from the buy itself. */
      entry_how?: "buy" | "airdrop" | "transfer" | null; entry_from?: string | null;
      entry_price_basis?: "candles" | "the buy" | null; entry_miss?: string | null;
    };
  }) | null;
  performance: Record<string, number | string | null> | null;
  early: { score?: number | null; band?: string; evidence?: string[];
           timing?: { median_sec?: number | null } } | null;
  evidence: { alpha?: string[]; cautions?: string[]; missing?: string[];
              early?: string[]; trust?: string[] } | null;
  /** IS IT GOOD (owner section 5): the wallet's stored verdict, from its own
   *  ledger -- a separate question from why this scan found it. null = not
   *  assessed yet. */
  verdict?: StoredVerdict | null;
}

const LABEL_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  ELITE: "ok",
  STRONG: "ok",
  PROMISING: "info",
  WATCH: "warn",
  "INSUFFICIENT DATA": "muted",
  EXCLUDED: "bad",
};

const THIN = "INSUFFICIENT DATA";

/** One top wallet's own record over the chosen window (from the ledger). */
interface WRecord {
  realised_usd: number | null; unrealised_usd: number | null;
  win_rate: number | null; wins: number; losses: number;
  buys: number; sells: number; ungraded_sells: number;
  entry_mcap: number | null; entry_from: "ledger" | "scan" | null;
  exit_mcap: number | null; history: string; history_tx: number | null;
  ledger_trades: number;
  /** What the scan read, for cells the ledger cannot answer yet (.186) --
   *  each shown with its source, never mixed into the ledger's figures. */
  gmgn_30d?: { win_rate: number | null; tokens: number | null;
               realised_usd: number | null; unrealised_usd: number | null } | null;
  token_realised_usd?: number | null; token_unrealised_usd?: number | null;
  token_buys?: number | null; token_sells?: number | null;
}
interface Records {
  days: number;
  rows: Record<string, WRecord>;
  summary: { wallets: number; avg_entry_mcap: number | null; entries: number;
             avg_exit_mcap: number | null; exits: number;
             realised_usd: number | null; realised_wallets: number;
             unrealised_usd: number | null; unrealised_wallets: number;
             win_rate: number | null; graded: number; read: number; queued?: number;
             token_realised_usd?: number | null; token_realised_wallets?: number;
             token_unrealised_usd?: number | null; token_unrealised_wallets?: number };
}
const WINDOWS: [string, string][] = [["7", "7D"], ["30", "30D"], ["120", "120D"], ["360", "360D"]];
const HISTORY_WORD: Record<string, [string, "ok" | "info" | "warn" | "muted" | "bad"]> = {
  COMPLETE: ["history read", "ok"], PARTIAL: ["part-read", "info"],
  RUNNING: ["reading…", "warn"], QUEUED: ["queued", "warn"],
  FAILED: ["read failed", "bad"], RATE_LIMITED: ["rate-limited", "warn"],
  NOT_STARTED: ["not read", "muted"],
};
const pnl = (v: number | null | undefined, why: string) =>
  v == null ? <span className="muted small">{why}</span>
    : <span className={v >= 0 ? "ok" : "bad"}>{usd(v)}</span>;

/** The owner's categories: size (whale $100K+, rich $20K-$100K in the
 *  wallet, stables or any holding) and behaviour (dormant, freshie), decided
 *  on the server (`wallet_discovery.category_of`) -- never here. Four tiles,
 *  not the eight combinations (.183: "under dormant no need to give them all
 *  separate"): a dormant whale is listed under Whales AND Dormants, and its
 *  combination stays on the row as a label. */
type Cat = "all" | "whale" | "rich" | "dormant" | "freshie";
const CAT_KEYS: Cat[] = ["all", "whale", "rich", "dormant", "freshie"];
// The middle field is the tile's category TONE (a dot in the category
// colour), not an emoji: emoji render differently on every platform.
const CAT_TILE: [Cat, string, string][] = [
  ["whale", "whale", "Whales"], ["rich", "rich", "Rich"],
  ["dormant", "dormant", "Dormants"], ["freshie", "freshie", "Freshies"],
  ["all", "all", "All top wallets"]];
const catLabel = (c: string) => (CAT_TILE.find(([k]) => k === c)?.[2] ?? c.replace(/_/g, " "));
/** The groups a wallet is listed under (the server sends them). */
const catsOf = (w: DWallet): string[] => w.groups ?? (w.category ? w.category.split("_") : []);
/** A wallet's own combination, as a label: "dormant whale". */
const comboOf = (w: DWallet) => (w.category ? w.category.replace(/_/g, " ") : null);
const GROUP_ICON: Record<string, string> = { whale: "whale", rich: "rich",
                                             dormant: "dormant", freshie: "freshie" };
const HOW_ICON: Record<string, string> = { airdrop: "airdropped", transfer: "received" };
/** What else a wallet is, beside the group being looked at -- only the words
 *  that distinguish it (.189: "just mention if rich or dormant or freshie"),
 *  and how it got the token when that was not a buy. Nothing when nothing. */
const alsoOf = (w: DWallet, cat: string): string =>
  [...catsOf(w).filter((g) => g !== cat).map((g) => GROUP_ICON[g]),
   HOW_ICON[w.token_metrics?.scan?.entry_how ?? ""]].filter(Boolean).join(" · ");

function reasonsOf(w: DWallet): string[] {
  // Runs recorded in .165-.167 stored the classifier's {label, text}
  // objects; newer ones store the text.
  const raw = w.token_metrics?.scan?.reasons ?? [];
  return raw
    .map((r) => (typeof r === "string" ? r
      : r && typeof r === "object" ? String((r as { text?: unknown }).text ?? "") : ""))
    .filter(Boolean);
}

/** A figure from somewhere other than the ledger, with its source beside
 *  it -- so a GMGN 30-day number or a scan-time figure on this token is never
 *  read as RayTrack's own record for the window. */
const Src = ({ children }: { children: string }) => <span className="src-tag">{children}</span>;

/** Entry MC, the window's record, RPNL, UPNL and history for one wallet.
 *  The ledger first; where its history is not read yet, what the scan read
 *  (GMGN's 30 days in the 30D window, this token's own P&L), labelled (.186:
 *  "I need all entries filled"); and a wallet still being read says so. */
function recordCells(r: WRecord | undefined, _w: DWallet) {
  if (!r) return ["", "", "", "", <span key="h" className="muted small">loading…</span>];
  const [word, tone] = HISTORY_WORD[r.history] ?? [r.history.toLowerCase(), "muted"];
  const graded = r.wins + r.losses;
  const reading = r.history === "QUEUED" || r.history === "RUNNING";
  const read = r.history === "COMPLETE" || r.history === "PARTIAL";
  const waiting = reading ? "reading history…" : read ? "no trades in window" : "history not read yet";
  const gm = r.gmgn_30d;
  const record = graded
    ? <span key="r"><b>{r.wins}W / {r.losses}L</b> <span className="muted small">{r.win_rate != null ? `${r.win_rate.toFixed(0)}%` : ""}</span></span>
    : gm && gm.win_rate != null
      ? <span key="r" title="GMGN's own 30-day record for this wallet, every token"><b>{gm.win_rate.toFixed(0)}%</b>{gm.tokens != null ? <span className="muted small"> of {gm.tokens}</span> : null} <Src>GMGN 30D</Src></span>
      : r.buys || r.sells
        ? <span key="r" className="muted small">{`${r.buys}b / ${r.sells}s, no graded exit`}</span>
        : r.token_buys != null
          ? <span key="r" title="Its trades on this token, from the scan"><b>{r.token_buys}b / {r.token_sells ?? 0}s</b> <Src>this token</Src></span>
          : <span key="r" className="muted small">{waiting}</span>;
  const realised = r.realised_usd != null
    ? pnl(r.realised_usd, "")
    : gm && gm.realised_usd != null
      ? <>{pnl(gm.realised_usd, "")} <Src>GMGN 30D</Src></>
      : r.token_realised_usd != null && (r.token_sells ?? 0) > 0
        ? <>{pnl(r.token_realised_usd, "")} <Src>this token</Src></>
        : <span className="muted small">{r.sells ? "cost unknown" : read ? "no sells" : (r.token_sells === 0 ? "no sells here" : waiting)}</span>;
  const unrealised = r.unrealised_usd != null
    ? pnl(r.unrealised_usd, "")
    : r.token_unrealised_usd != null
      ? <span title="Its open position on this token, at the scan">{pnl(r.token_unrealised_usd, "")} <Src>this token</Src></span>
      : gm && gm.unrealised_usd != null
        ? <>{pnl(gm.unrealised_usd, "")} <Src>GMGN 30D</Src></>
        : <span className="muted small">{read ? "not priced" : waiting}</span>;
  return [
    r.entry_mcap != null
      ? <span key="e" title={r.entry_from === "scan" ? "the holder scan's first buy" : "RayTrack's ledger"}>{usd(r.entry_mcap)}{r.entry_from === "scan" ? <i className="muted"> ~</i> : null}</span>
      : <span key="e" className="muted small">{read ? "not priced" : waiting}</span>,
    record,
    <span key="rp">{realised}</span>,
    <span key="up">{unrealised}</span>,
    <Badge key="h" tone={tone} title={r.history_tx ? `${r.history_tx} transactions read · ${r.ledger_trades} trades recorded` : `${r.ledger_trades} trades recorded`}>
      {word}{r.ledger_trades ? ` · ${r.ledger_trades}` : ""}
    </Badge>,
  ];
}

/** A measured fact, or what is missing about it -- never a bare dash. */
function Fact({ v, missing = "not read" }: { v: string | null | undefined; missing?: string }) {
  return v ? <span>{v}</span> : <span className="muted small">{missing}</span>;
}

/** A score, or a dash. Never a zero — an unmeasured score is not a low one.
 *  On a wallet with too little record the number is shown greyed and marked,
 *  so an 80 earned on two trades cannot look like an 80 earned on forty. */
function Score({ v, hint, thin }: { v: number | null | undefined; hint?: string;
                                    thin?: boolean }) {
  if (v === null || v === undefined)
    return <span className="muted" title="not measured">—</span>;
  if (thin)
    return (
      <span className="muted" title={`${hint ? hint + " · " : ""}too little record to rely on`}>
        {v.toFixed(0)}<sup>?</sup>
      </span>
    );
  return (
    <span title={hint} className={v >= 70 ? "ok" : v >= 50 ? "" : "muted"}>
      {v.toFixed(0)}
    </span>
  );
}

function PnlHere({ w }: { w: DWallet }) {
  const sc = w.token_metrics?.scan;
  // Said, not dashed: the scan reads PnL only for the holders it read trades
  // for, and a blank here meant "not read", never "zero".
  if (sc?.pnl_pct == null)
    return <span className="muted" title="The scan did not read this wallet's trades on this token.">not read</span>;
  return (
    <span className={sc.pnl_pct >= 0 ? "ok" : "bad"}
          title={sc.net_usd != null ? `net ${usd(sc.net_usd)} on this token` : undefined}>
      {sc.pnl_pct > 0 ? "+" : ""}{sc.pnl_pct.toFixed(0)}%
    </span>
  );
}

/** The run's rows as the screen shows them, as CSV. Built from what the page
 *  already holds -- no new request, nothing the table did not display. */
/** An exclusion code as the server words it, or the code made readable.
 *
 *  Falling back to the code rather than to "unknown": a code the
 *  vocabulary has not got is still a fact about the row, and hiding it
 *  behind a word is how a renamed code becomes invisible. */
/**
 * WALLET CHECK (the 2026-10-09 brief): "41 found (28 holders, 13 traders) ·
 * 12 read · 29 waiting · 3 good". The scan found the wallets; this says how
 * far the second check -- read each history, judge it -- has got. Waiting
 * is never written as "not good", and a wallet that was never put in the
 * line is said to be not queued. The good ones by name are the tiles above
 * the fold it sits in (`PlayGoodWallets`; the rd-discovery review, D3).
 */
function WalletCheckPanel({ check, walk = false }: {
  check: WalletCheck; walk?: boolean;
}) {
  const n = (v: number | null | undefined) => (v == null ? "?" : num(v));
  const good = check.good_wallets ?? [];
  const out = check.outcome;
  const roles = check.by_role;
  // ONE vocabulary (the qa-discovery audit, M8: "14 waiting" beside "11
  // pending" beside "11 still being analysed", and "3 judged" beside "0
  // read"): a role's line is good of found, judged, and still being
  // checked -- the outcome's words.
  const role = (k: "holders" | "traders", label: string) => {
    const r = roles?.[k];
    if (!r) return null;
    return `${label}: ${num(r.good)} good of ${num(r.found)} found · ${num(r.judged)} judged`
      + (r.pending ? ` · ${num(r.pending)} still being checked` : "")
      + (r.insufficient ? ` · ${num(r.insufficient)} with too little history` : "");
  };
  const roleLines = [
    check.mode !== "traders" ? role("holders", "Notable holders") : null,
    check.mode !== "notable" ? role("traders", "Top traders") : null,
  ].filter(Boolean) as string[];
  return (
    <Panel title="Wallet check"
           note={walk
             ? "this token's top traders: history read, then judged by the Good wallets rule"
             : "this scan's wallets: history read, then judged by the Good wallets rule"}>
      {/* NOT THE HEADLINE AGAIN (the rd-discovery review, D3): the outcome
          and the good wallets by name lead the result above this fold
          (`PlayGoodWallets`, always drawn with the check); repeated here
          word for word they were the redundant counter the brief removes.
          This panel is HOW the wallets were checked: each role's good of
          found, and the history reads. */}
      {roleLines.length > 0 && (
        <p className="small muted">
          {roleLines.join("  |  ")}
          {!!check.overlap && ` · ${num(check.overlap)} found as both, judged once`}
        </p>
      )}
      {/* THE HISTORY READS, said as what they are: a wallet can already be
          judged from a record RayTrack held before this scan while this
          scan's own read of it still waits -- "3 judged" beside "0 read"
          was that, unlabelled (M8). Judged and good are the lines above. */}
      <p className="small">
        <span className="muted">History reads for this scan's {n(check.found)} wallets
          {(check.holders != null || check.traders != null)
            ? ` (${n(check.holders)} holders, ${n(check.traders)} traders)` : ""}:</span>{" "}
        {n(check.read)} done
        {" · "}<span title="In the history-reading line, not read yet. Never not good.">
          {n(check.waiting)} in the line</span>
        {!!check.not_queued && (
          <span title="Never put in the history-reading line, so nothing has been read for these.">
            {" · "}{num(check.not_queued)} not queued</span>
        )}
      </p>
      {!out && !good.length && (
        <p className="muted small">
          {check.good == null ? "Which wallets are good could not be read."
            : check.waiting || check.not_queued
              ? "None good yet. The rest are waiting for their history to be read, not judged not good."
              : check.judged === 0
                ? "No wallet from this scan has been judged yet."
                : "None of this scan's judged wallets passes the Good wallets rule."}
        </p>
      )}
    </Panel>
  );
}

/** A good top trader's P&L on the token: the total the walk ranked by, and
 *  what it is made of beneath it. A sale nobody priced is "realised
 *  unknown", never "nothing realised". */
function GoodPnl({ t }: { t: GoodTrader }) {
  const money = (v: number | null) => (v == null ? null : <span className={v >= 0 ? "ok" : "bad"}>{usd(v)}</span>);
  const total = t.total_usd ?? (t.pnl_basis == null ? t.realised_usd : null);
  return (
    <span className="stack">
      <b>{money(total) ?? <span className="muted">not measured</span>}</b>
      <span className="muted small">
        {t.realised_usd != null ? <>realised {usd(t.realised_usd)}</>
          : t.realised_state === "unknown"
            ? <span title={t.realised_why ?? "it sold, but no sale could be priced — unknown, not zero"}>realised unknown</span>
            : "nothing realised"}
        {t.unrealised_usd != null
          ? <span title={t.mark_usd != null ? `open bag valued at ${price(t.mark_usd)} a token${t.mark_ts ? ` (${stamp(t.mark_ts)})` : ""}` : undefined}>
              {" "}· open {usd(t.unrealised_usd)}</span>
          : t.open_unmarked ? <span title={t.unrealised_why ?? undefined}> · open bag not marked</span> : null}
      </span>
    </span>
  );
}

/** The return on the token: none yet for a wallet that never sold, unknown
 *  for one that sold unpriced -- never 0%. */
function GoodReturn({ t }: { t: GoodTrader }) {
  if (t.return_pct != null)
    return <span className={t.return_pct >= 0 ? "ok" : "bad"}>{`${t.return_pct > 0 ? "+" : ""}${t.return_pct.toFixed(0)}%`}</span>;
  if (t.realised_state === "unknown") return <span className="muted" title={t.realised_why ?? undefined}>unknown</span>;
  return t.still_holding
    ? <span className="muted" title="It has not sold: a return is measured on sales">not sold yet</span>
    : <DataState state="not_measured" />;
}

/**
 * GOOD WALLETS FROM THIS PLAY (the 2026-10-14 report: "if we find 25 top
 * traders based on pnl $ and pnl %, we might get 2-5 good wallets, from
 * notable wallets, might get 2-3 good wallets, I need them all together").
 * What a run LEADS with: the run's outcome in one line, then the good
 * wallets in two divisions -- Top traders (P&L $ and % on the token) and
 * Notable holders (their position). Everything else the run shows is
 * behind "Show every wallet from this scan". Waiting is never "not good":
 * a division with none says how many are still being checked.
 *
 * ONE SHAPE AT EVERY WIDTH (the redesign brief, 2026-10-15): each good
 * wallet is a tile -- the wallet, how it was found, its figure, why it
 * qualified in one line, Track and Open. It was a table on a wide page and
 * a second, phone-only list beside it (M6); a tile reads the same at 1440
 * and at 375, and the decision needs no sideways scroll at either.
 */
function PlayGoodWallets({ check, chain, runId, walk = false }: {
  check: WalletCheck; chain: string; runId: number; walk?: boolean;
}) {
  const good: Exclude<GoodRef, string>[] = (check.good_wallets ?? []).map((g) =>
    typeof g === "string" ? { wallet: g, chain, role: "holders" } : g);
  const traders = good.filter((g) => g.role === "traders");
  const holders = good.filter((g) => g.role !== "traders");
  const more = (check.good ?? 0) - good.length;
  const out = check.outcome;
  const tone = out?.code === "GOOD_FOUND" ? "ok" : out?.code === "PENDING" ? "muted" : undefined;
  const from = `discovery:${runId}`;
  // The member's warning under its reason: one kept under the rule read
  // as qualifying on its old reason alone (the review).
  // The label is left out when the reason already starts with it (the
  // qa-discovery audit, M6: "consistent · consistent record across 15
  // tokens").
  const why = (g: { label?: string | null; why?: string | null;
                    warnings?: RosterWarning[] | null }) => {
    const word = g.label ? String(g.label).replace(/_/g, " ").toLowerCase() : "";
    const said = !!word && !!g.why && g.why.toLowerCase().startsWith(word);
    return (
      <span key="y" className="stack play-why">
        <span className="small" title={g.why ?? undefined}>
          {word && !said ? <b>{word}</b> : null}
          {word && !said && g.why ? " · " : null}
          {g.why ?? (word ? null : <span className="muted">on the good-wallet roster</span>)}
        </span>
        <RosterWarnings warnings={g.warnings} />
      </span>
    );
  };
  const cards = (rows: Exclude<GoodRef, string>[], role: "traders" | "holders",
                 figure: (g: Exclude<GoodRef, string>) => ReactNode) => (
    <ul className="play-grid">
      {rows.map((g) => {
        const c = g.chain || chain;
        return (
          <li key={`${c}:${g.wallet}`} className="play-tile">
            <div className="play-top">
              <WalletLink chain={c} address={g.wallet} from={from} />
              <span className="play-src">
                <span className="chip">{role === "traders" ? "Top trader" : "Notable holder"}</span>
                {g.also_holder && <Badge tone="info" title="This scan also kept it as a notable holder">also a holder</Badge>}
              </span>
            </div>
            {figure(g)}
            {why(g)}
            <div className="play-acts">
              <TrackButton chain={c} address={g.wallet} label="Track" />
              <Link className="button-link tiny" to={`/admin/wallets/${c}/${g.wallet}?from=${encodeURIComponent(from)}`}>
                Open
              </Link>
            </div>
          </li>
        );
      })}
    </ul>
  );
  /** "None of 12 passed". While some are still being checked the division's
   *  head says so ("0 good of 5 found · 5 still being checked") and the
   *  outcome line above it: a third line saying it again, with an internal
   *  rule as copy, was the M7 report. Waiting is never "not good". */
  const none = (k: "holders" | "traders") => {
    const r = check.by_role?.[k];
    if (!r) return "None good.";
    if (r.pending) return "";
    if (!r.found) return "None found to judge.";
    return `None of ${num(r.found)} passed the Good wallets rule${r.insufficient ? ` (${num(r.insufficient)} had too little history to judge)` : ""}.`;
  };
  const head = (k: "holders" | "traders", label: string, n: number) => {
    const r = check.by_role?.[k];
    return (
      <h3 className="play-div">
        {label} <span className="play-div-n">· {num(n)} good</span>
        {r ? <span className="muted small"> of {num(r.found)} found{r.pending ? ` · ${num(r.pending)} still being checked` : ""}</span> : null}
      </h3>
    );
  };
  const showTraders = check.mode !== "notable";
  const showHolders = !walk && check.mode !== "traders";
  return (
    <Panel title="Good wallets from this play"
           note="judged by the Good wallets rule — how a wallet was found never makes it good">
      <div className="play-good">
      {out && (
        <p className="discovery-outcome">
          <b className={tone}>{out.text}</b>
          {out.parts?.length > 0 && <span className="muted"> · {out.parts.join(" · ")}</span>}
        </p>
      )}
      {!out && check.good == null && (
        <p className="muted small">Which wallets are good could not be read.</p>
      )}
      {showTraders && (
        <>
          {head("traders", "Top traders", traders.length)}
          {traders.length ? (
            <>
            {cards(traders, "traders", (g) => (
              <div className="play-fig">
                <span className="play-fig-label">P&amp;L on token</span>
                {g.trader
                  ? <span className="play-fig-row"><GoodPnl t={g.trader} /><span className="play-ret"><GoodReturn t={g.trader} /></span></span>
                  : <span className="muted">not read</span>}
              </div>
            ))}
            </>
          ) : (
            <>
              {/* The walk's state in its SENTENCE, the raw why folded (the
                  Track D review: "The walk: HeliusError: ..."). */}
              {(() => {
                const line = (check.walk && check.walk.state !== "done"
                  && (check.walk.sentence || check.walk.why)
                  ? `${none("traders")} ${check.walk.sentence
                      ?? `The walk: ${check.walk.why}.`}` : none("traders")).trim();
                return line ? <p className="muted small">{line}</p> : null;
              })()}
              {check.walk?.outcome && <TechDetails o={check.walk.outcome} />}
            </>
          )}
        </>
      )}
      {showHolders && (
        <>
          {head("holders", "Notable holders", holders.length)}
          {traders.some((g) => g.also_holder) && (
            <p className="muted small play-both">
              {num(traders.filter((g) => g.also_holder).length)} more found both ways — listed once, under Top traders.
            </p>
          )}
          {holders.length ? (
            <>
            {cards(holders, "holders", (g) => (
              <div className="play-fig">
                <span className="play-fig-label">Position</span>
                {g.position_usd != null
                  ? <b className="play-fig-val" title={g.worth_usd != null ? `wallet worth ${usd(g.worth_usd)} at the scan` : undefined}>{usd(g.position_usd)}</b>
                  : <span className="muted">not read</span>}
              </div>
            ))}
            </>
          ) : none("holders") ? <p className="muted small">{none("holders")}</p> : null}
        </>
      )}
      {more > 0 && (
        <p className="muted small">and {num(more)} more on <Link to="/admin/good-wallets">Good wallets</Link>.</p>
      )}
      </div>
    </Panel>
  );
}

/** A run's status in its badges: scanning, the CONTRACT's outcome (3.2) --
 *  never "complete" for a partial read: holders read but the walk failed is
 *  PARTIAL; a walk still going says so -- or, for a run with none, its
 *  status word. */
function RunStatus({ run }: { run: Run }) {
  if (run.status === "running") return <Badge tone="info">scanning</Badge>;
  if (run.outcome)
    return (
      <>
        <OutcomeBadge o={run.outcome} />
        {run.outcome.pending && <Badge tone="info">{run.outcome.pending}</Badge>}
      </>
    );
  return run.status === "done" ? <Badge tone="ok">complete</Badge> : <Badge tone="bad">{run.status}</Badge>;
}

/**
 * THE TOKEN CARD (the redesign brief, 2026-10-15): what was scanned, at a
 * glance -- its chain and outcome, the symbol and name, the contract with
 * its Copy, the market the scan read (market cap, liquidity, holders: a
 * figure the scan did not record says "not recorded", never 0), when it was
 * scanned and by whom, then Open token and Rescan. It replaced the result's
 * one-line header strip. A walk is headed as the walk OF its scan, with the
 * way back (the 2026-10-10 "empty" report).
 */
function TokenCard({ run, busy, refused, refusalSaid, rescanWhy, onOpenToken, onOpenRun, onRescan }: {
  run: Run; busy: boolean; refused: ScanOutcome | null; refusalSaid: boolean; rescanWhy?: string;
  onOpenToken: () => void; onOpenRun: (id: number) => void; onRescan: () => void;
}) {
  const ctx = run.token_context ?? {};
  const fig = (v: unknown, f: (n: number) => string) => (typeof v === "number"
    ? <b>{f(v)}</b>
    : <span className="muted" title="The scan recorded no figure for this — not measured, not zero.">not recorded</span>);
  const took = run.duration_ms == null ? null
    : run.duration_ms >= 1000 ? `${(run.duration_ms / 1000).toFixed(1)}s` : `${run.duration_ms}ms`;
  return (
    <section className="card token-card">
      <div className="tc-top">
        <Chain chain={run.chain} />
        <span className="tc-status"><RunStatus run={run} /></span>
      </div>
      <div className="tc-name">
        <h2 className="tc-symbol">{run.symbol ? `$${run.symbol}` : "Unnamed token"}</h2>
        {typeof ctx.name === "string" && <span className="dim">{ctx.name as string}</span>}
      </div>
      {/* L3: the address and its Copy are one unit (on a phone the address
          shortens, never leaving "copy" alone on a line). */}
      <div className="addr">
        <span className="addr-ca">
          <code title={run.token}>{run.token}</code>
          <Copy value={run.token} />
        </span>
      </div>
      {/* A walk is the top-30 read OF A SCAN: it says so and goes back to
          it. A walk nobody's scan asked for says that. */}
      {isWalk(run) && (
        <p className="small tc-walk">
          {run.asked_by_run ? (
            <>The top-traders walk of{" "}
              <a href={`/admin/discovery?run=${run.asked_by_run.id}`}
                 onClick={(e) => { e.preventDefault(); onOpenRun(run.asked_by_run!.id); }}>
                holder scan #{run.asked_by_run.id}</a>
              {run.asked_by_run.started_at ? <span className="muted"> · scanned {stamp(run.asked_by_run.started_at)}</span> : null}
              . Its holders are on the scan's page.</>
          ) : (
            <span className="muted">A top-traders walk asked for on its own — no holder scan asked for it, so there are no holders here. Rescan reads them.</span>
          )}
        </p>
      )}
      <dl className="tc-figs">
        <div><dt>Market cap</dt><dd>{fig(ctx.mcap, usd)}</dd></div>
        <div><dt>Liquidity</dt><dd>{fig(ctx.liquidity, usd)}</dd></div>
        <div><dt>Holders</dt><dd>{fig(ctx.holders, num)}</dd></div>
        <div><dt>Scanned</dt><dd><b title={stamp(run.started_at)}>{ago(run.started_at)} ago</b></dd></div>
      </dl>
      <p className="small tc-meta">
        <span>{isWalk(run) ? "Top-traders walk" : "Run"} #{run.id}</span>
        {isWalk(run) ? null : (
          <Badge tone={run.source === "TELEGRAM" ? "info" : "muted"}>
            {run.source === "TELEGRAM" ? "Telegram" : "Dashboard"}
          </Badge>
        )}
        {/* "by" never strands at a line end without its user (the
            qa-discovery audit, L3). */}
        {!isWalk(run) && run.source === "TELEGRAM" && (
          <span className="small dim run-by">by <Who r={run as unknown as LedgerRun} /></span>
        )}
        {took && <span>took {took}</span>}
      </p>
      <div className="tc-actions">
        <button onClick={onOpenToken}>Open token</button>
        {/* A fresh holder scan of this contract: a new run, this one kept.
            Greyed, saying why, on a chain refused NOW (`blocked_now`). */}
        <button className="ghost" disabled={busy || !!refused}
                title={rescanWhy ?? "Scan this contract's holders again, now — a new run; this one is kept"}
                onClick={onRescan}>
          ↻ Rescan
        </button>
      </div>
      {/* The reason as words, not only the greyed button's hover title (a
          phone has none; the Discovery adoption, L3) -- once on the screen:
          a notice above that already says it is enough. */}
      {refused && !refusalSaid && <RefusedNow b={refused} />}
    </section>
  );
}

/**
 * WHAT THIS SCAN FOUND (the redesign brief, 2026-10-15: "the counts of
 * holders and traders discovered with the full lists one click away"): the
 * holders read, the ones kept as notable, the top traders ranked and the
 * good wallets among them -- four tiles, each saying what it counts. A
 * count this run never recorded is "not recorded", never 0; a walk still
 * going says so. `onShowEvery` opens "Show every wallet from this scan".
 */
function FoundCard({ run, notable, onShowEvery }: {
  run: Run; notable: number | null; onShowEvery: () => void;
}) {
  const chk = run.wallet_check ?? null;
  const tt = run.top_traders ?? null;
  const wc = run.walk_counts ?? null;
  const missing = run.status === "running" ? "still reading" : "not recorded";
  // A LIST, NOT TILES (the redesign brief: "no cards inside cards"): each
  // count on its own line -- what it counts and its basis on the left, the
  // figure on the right.
  const tile = (label: string, v: number | null | undefined, basis: string) => (
    <div className="fl-row" key={label}>
      <dt><span className="fl-label">{label}</span>
        <span className="fl-basis">{v == null ? missing : basis}</span></dt>
      <dd className={`fl-value${v == null ? " muted" : ""}`}>{v == null ? "—" : num(v)}</dd>
    </div>
  );
  // The trader half, in its own state's words: ranked once walked, never a
  // 0 for a walk still going, failed, or not asked for.
  // The check counts 0 traders for a notable-holders-only run and for a walk
  // still queued: neither is "0 ranked" (the history table's rule,
  // `_attach_found_counts`), so both are a dash with their why.
  const walking = tt?.state === "queued" || tt?.state === "running";
  const counted = chk?.by_role?.traders?.found ?? (tt?.state === "done" ? tt.rows.length : null);
  const traders = chk?.mode === "notable" || (walking && !counted) ? null : counted;
  const tradersWhy = chk?.mode === "notable" ? "not asked for"
    : walking ? "still being walked"
    : tt?.state === "unsupported" ? "not read on this chain"
      : tt?.state === "failed" ? "the walk failed — nothing said about who traded it"
        : tt?.state === "off" || tt?.state === "not_requested" || chk?.mode === "notable" ? "not asked for"
          : missing;
  // A partial walk's ranked traders are the most profitable in what it
  // read, never the token's top traders (the Cali report).
  const partialRead = tt?.state === "done" && isPartial(tt.scope);
  const good = chk?.good ?? null;
  const goodBasis = !chk ? "no wallet check recorded"
    : chk.pending ? `${num(chk.pending)} still being checked` : "by the Good wallets rule";
  return (
    <section className="card found-card">
      <div className="card-head"><h2 className="card-title">What this scan found</h2></div>
      <dl className="found-list">
        {isWalk(run) ? (<>
          {tile("Traders seen", wc?.traders_seen, "traded it in what the walk read")}
          {tile("With a P&L", wc?.with_pnl, "a priced result or open bag")}
          {tile("Ranked", wc?.ranked, isPartial(wc?.scope) ? "from a partial read of its history" : "the pool this walk judged")}
        </>) : (<>
          {tile("Holders read", run.holders_read ?? run.stages?.stage1_holders, "from the top of its holder list")}
          {tile("Kept as notable", notable, "whales, rich, dormant, fresh")}
        </>)}
        {!isWalk(run) && (traders != null ? tile("Top traders", traders, partialRead ? "from a partial read of its history" : "ranked on this token") : (
          <div className="fl-row" key="Top traders">
            <dt><span className="fl-label">Top traders</span>
              <span className="fl-basis">{tradersWhy}</span></dt>
            <dd className="fl-value muted">—</dd>
          </div>
        ))}
        {tile("Good wallets", good, goodBasis)}
      </dl>
      <button className="found-more" onClick={onShowEvery}>
        See every {isWalk(run) ? "trader" : "holder and trader"} from this scan
      </button>
    </section>
  );
}

function exclusionLabel(vocab: Vocab | null, code: string | null): string {
  if (!code) return "unknown";
  const hit = (vocab?.exclusions ?? []).find((e) => e.code === code);
  return hit?.label ?? code.replace(/_/g, " ").toLowerCase();
}

function exportRun(id: number, rows: DWallet[]) {
  const cols = ["rank", "chain", "wallet", "label", "discovery_score", "alpha_quality",
                "early_entry", "trust_score", "bot_score", "sample_size",
                "excluded", "exclusion_code"] as const;
  const esc = (v: unknown) => {
    const t = v == null ? "" : String(v);
    return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
  };
  const csv = [cols.join(","), ...rows.map((r) => cols.map((c) => esc(r[c])).join(","))].join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  a.download = `raytrack-discovery-run-${id}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

// TWENTY A PAGE, not ten. Reported as "too sparse ... too small ...
// feels like a tiny 10-row widget", and it was: the history is the
// dataset this page is FOR, and ten rows of it reads as a preview of
// something else. Nothing is truncated -- every scan is still kept and
// the pager walks all of them -- this is how many are on screen at once.
const HISTORY_PAGE = 20;

interface QueueState {
  // No `rows`. The route used to send sixty whole queue rows on every
  // poll and this page has never rendered one: the counts and the ETA
  // below are the whole of what it shows. `/discovery/queue` only reads
  // them when asked now.
  waiting: number; running: number;
  eta_seconds: number | null; gap_seconds: number;
  counts: Record<string, number>;
  /** Rescan all skips a contract rescanned inside this with a complete result. */
  fresh_seconds?: number;
  /** The current -- or latest -- Rescan job's live progress (3.3), computed
   *  from its rows on every read; a finished job's frozen summary. */
  job?: RescanJob | null;
  /** Holder scans running now, whoever pressed; None when unread. */
  scans_running?: RunningScan[] | null;
  server_time?: number;
}

/** A finished job's summary stays on the page this long, then goes (the
 *  job and its rows are kept; the next press starts a new one). */
const JOB_SUMMARY_SHOWN_S = 24 * 3600;

/** What each result sort means, in the words the columns use. The KEYS come
 *  from the server -- it is what implements them -- and these are only the
 *  display names, so a key the server adds still renders rather than
 *  disappearing from the control. */
const ORDER_LABEL: Record<string, string> = {
  rank: "Rank", alpha: "Alpha", discovery: "Discovery", trust: "Trust",
  early: "Early entry", sample: "Sample", bot: "Least automated",
};

/** A hand-made read in the live store's vocabulary. No good read yet and a
 *  failure is ERROR; a failure after a good read is STALE -- the rows stay,
 *  and the page says how old they are. */
function readState(r: { at: number | null; error: string | null }): Freshness {
  if (r.error) return r.at === null ? "error" : "stale";
  return r.at === null ? "loading" : "live";
}

export default function Discovery() {
  const nav = useNavigate();
  const [, peek] = usePeek();
  const [vocab, setVocab] = useState<Vocab | null>(null);
  // A link can hand this page a token to analyse (a token page's "Run a
  // holder scan") and ask for the box to be focused (the Command Centre's
  // quick action). Prefilled, never auto-run: a run reads a provider, and
  // only a click should spend that.
  const [params, setParams] = useSearchParams();
  const [chain, setChain] = useState(params.get("chain") || "solana");
  const [ca, setCa] = useState(params.get("token") ?? "");
  const input = useRef<HTMLInputElement>(null);
  // THE PAGE'S READS IN FLIGHT -- the run's wallets, its track record and
  // the scanned-contracts ledger -- so a held press waits for the read it
  // set off (the review, SJ-2; `heldWrite`, below).
  const reads = useRef(0);
  const readsBusy = () => reads.current > 0;
  // FOCUSED WHEN A LINK ASKS, NOT ON EVERY URL WRITE (owner, 2026-10-15:
  // "whenever I click on any category it auto scrolls me to the top
  // position where I have to put ca to scan"). Keyed on the whole `params`
  // object, this ran again on EVERY write to the query string -- a category
  // tile, Notable / Excluded / Not notable, a sort -- and with the Command
  // Centre's `?focus=1` or a token page's `?token=` still in the URL,
  // `focus()` scrolled the window up to this box each time (reproduced at
  // 1536px: 6 of 7 presses in the fold landed at scrollY 0). Keyed on the
  // two values that ask for it, it runs when a link asks.
  //
  // AND THE ASK IS USED UP ONCE ANSWERED (the review, SJ-1): left in the
  // URL, every later mount of this page -- the browser's Back, the app's
  // Back, a refresh -- read the old ask again and focused the box, so
  // "Run holder scan" -> Open -> the fold -> Whales -> a wallet -> Back
  // landed at scrollY 0 on the box (?focus=1&run=7&every=1&cat=whale),
  // the owner's complaint again from one whale to the next. One write,
  // with replace, drops both: the box keeps the prefilled contract (`ca`
  // is read once, above), and the in-app Back's remembered place follows
  // the URL (a query change replaces the top entry, `advance`).
  const focusAsk = params.get("focus");
  const tokenAsk = params.get("token");
  useEffect(() => {
    if (!focusAsk && !tokenAsk) return;
    input.current?.focus();
    setParams((old) => {
      const n = new URLSearchParams(old);
      n.delete("focus");
      n.delete("token");
      return n;
    }, { replace: true });
  }, [focusAsk, tokenAsk]);
  const [busy, setBusy] = useState(false);
  const [localScan, setLocalScan] = useState<LocalScan | null>(null);
  // WHAT WENT WRONG, in a sentence; the raw text only behind "Technical
  // details" (Track D, 2026-10-14: "the raw exception only in collapsed
  // technical details"). A press refused before any run opened keeps its
  // outcome (`press`): its ONE sentence leads.
  // `cause` classifies it (`causeOf`, the live store's one classifier), so
  // the block says "could not reach the server" or "the server failed" from
  // the status -- never from the text, which may quote a provider.
  const [error, setError] = useState<{ what: string; raw: string; cause: FailureCause } | null>(null);
  const fail = (what: string) => (e: unknown) =>
    setError({ what, raw: e instanceof ApiError ? e.message : String(e), cause: causeOf(e) });
  // THE PRESS'S OWN ANSWER (the Track D review, D1): a press refused
  // BEFORE any run opened -- the Helius allowance used up, a malformed
  // address, a store that would not open a run -- records nothing, so the
  // contract's read-back has no last try to show. With a saved result the
  // page opened it and threw the refusal away: the old result read as what
  // the press produced. Kept here: `runId` the try it recorded (null =
  // none), `savedId` the saved result it opened (null = none).
  const [press, setPress] = useState<{
    chain: string; token: string; outcome: ScanOutcome | null; raw: string;
    cause: FailureCause; runId: number | null; savedId: number | null; at: number } | null>(null);
  // Every press moves this, so the open contract's row is read again (D2:
  // a Rescan of the result already open re-opened the same id, nothing
  // re-read its row, and its new last try never showed).
  const [pressSeq, setPressSeq] = useState(0);
  // Where the latest result is drawn: a press or an Open scrolls there.
  const resultsRef = useRef<HTMLDivElement>(null);
  // Where a press with nothing to open says its sentence (under the form).
  const pressNoticeRef = useRef<HTMLDivElement>(null);

  const [run, setRun] = useState<Run | null>(null);
  // Previously scanned contracts -- one row each, the latest run -- so a CA
  // scanned before is one click away (the per-run table was removed).
  const [recent, setRecent] = useState<ContractRow[]>([]);
  const [recentTotal, setRecentTotal] = useState(0);
  // Contracts Rescan all ALSO takes: every scan of them failed for a reason
  // worth asking again, so they are no row of this list (the server's count,
  // `failed_only`). The button was disabled on a ledger of failed scans only.
  const [failedOnly, setFailedOnly] = useState(0);
  // THE CONTRACTS WHOSE EVERY SCAN FAILED (the Track D review, D3): no row
  // of "Previously scanned" -- a quota-refused /scan was on the page only as
  // "+ 2 failed" on Rescan all. The same read lists them (`never_read`), for
  // Needs attention; null when that read failed (never "nothing failed").
  const [neverRead, setNeverRead] = useState<NeverRead | null>(null);
  // THAT read failing is said (the Track D re-review, N5): the server sends
  // null precisely so a failed read is not "nothing failed", and the page
  // turned null into zero rows with no note. Absent (an older server) is
  // not a failure.
  const [neverReadFailed, setNeverReadFailed] = useState(false);
  // What refuses a scan NOW (N3): the rows' outcomes are each try's.
  const [blockedNow, setBlockedNow] = useState<BlockedNow | null>(null);
  // Of Rescan all's set, the contracts the press SKIPS now (a key nobody
  // set: `discovery_queue.refused_counts`), so the button counts what it
  // queues (the qa-discovery audit, H3). Null = not read: nothing claimed.
  const [refusedNow, setRefusedNow] = useState<RefusedCounts | null>(null);
  const [recentOffset, setRecentOffset] = useUrlNumber("roff", 0);
  // WHEN the ledger was last read, and whether the latest read failed. The
  // failure was swallowed (`.catch(() => undefined)`), so a ledger that
  // never loaded rendered "Nothing scanned yet" -- a finding made out of
  // our own failure to read -- and one that stopped refreshing kept its
  // old rows with nothing saying so.
  const [recentRead, setRecentRead] = useState<{ at: number | null; error: string | null;
                                                 cause: FailureCause }>(
    { at: null, error: null, cause: null });
  const loadRecent = useCallback(() => {
    reads.current += 1;
    api.get<{ rows: ContractRow[]; total: number; failed_only?: number | null;
              never_read?: NeverRead | null; blocked_now?: BlockedNow | null;
              refused_now?: RefusedCounts | null }>(
      `/discovery/contracts?limit=${HISTORY_PAGE}&offset=${recentOffset}`)
      .then((d) => {
        setRecent(d.rows);
        setRecentTotal(d.total);
        setFailedOnly(d.failed_only ?? 0);
        setNeverRead(d.never_read ?? null);
        setNeverReadFailed(d.never_read === null);
        setBlockedNow(d.blocked_now ?? null);
        setRefusedNow(d.refused_now ?? null);
        setRecentRead({ at: Date.now(), error: null, cause: null });
      })
      .catch((e) => setRecentRead((r) => ({
        ...r, error: e instanceof ApiError ? e.message : String(e), cause: causeOf(e) })))
      .finally(() => { reads.current -= 1; });
  }, [recentOffset]);
  const recentState = readState(recentRead);
  // "Refresh now" reaches this page too (.190): its reads are its own, not
  // the live store's, so they follow the store's tick -- the rows on screen
  // stay until the new ones land, and the URL (run, tab, window) is untouched.
  const { tick } = useRefresh();
  useEffect(() => { loadRecent(); }, [loadRecent, tick]);

  // The open run, its view and its sort live in the URL. Held in state
  // alone, opening a wallet and pressing Back returned to an empty page.
  const [runParam, setRunParam] = useUrlNumber("run", 0);
  const [scope, setScope] = useUrlState<"qualified" | "excluded" | "not_notable">(
    "scope", "qualified", ["qualified", "excluded", "not_notable"]);
  // SORTABLE. All seven keys are implemented in SQL and the page pinned
  // "rank" with no control, so six of them existed only for somebody
  // editing the URL by hand. The list comes from the server because the
  // server is what implements them.
  const [order, setOrder] = useUrlState<string>("sort", "rank");
  const [orders, setOrders] = useState<string[] | null>(null);
  const [cat] = useUrlState<Cat>("cat", "all", CAT_KEYS);
  // "SHOW EVERY WALLET FROM THIS SCAN" IS OPEN WHEN THE URL SAYS SO
  // (`every`; owner report B, 2026-10-15, the guard). Held by the element
  // alone, anything that remounted the result -- a run set to null and
  // back, a Back from a wallet opened from a category -- drew the fold
  // CLOSED: the page collapsed under the person, the scroll clamped near
  // the top, and the category they had picked was behind a shut fold.
  // Closed by default, as the run's ONE collapsed disclosure always was.
  const [every, setEvery] = useUrlState<"" | "1">("every", "", ["1"]);
  const everyOpen = every === "1";
  const [catCounts, setCatCounts] = useState<Record<string, number> | null>(null);
  const [notableCount, setNotableCount] = useState<number | null>(null);
  // The track-record window (7/30/120/360 days) and the records behind it.
  const [recDays, setRecDays] = useUrlState<string>("days", "30", ["7", "30", "120", "360"]);
  const [records, setRecords] = useState<Records | null>(null);
  const [rows, setRows] = useState<DWallet[]>([]);
  const [total, setTotal] = useState(0);
  /** A run recorded before the top-wallet rule, shown through it: how many
   *  of its stored rows could not prove they qualify. */
  const [legacy, setLegacy] = useState<{ hidden: number; rule: string } | null>(null);

  // Filters (§21). Held as strings so an empty box means "no filter" rather
  // than 0 — a minimum of zero and no minimum are different requests.
  const [minAlpha, setMinAlpha] = useState("");
  const [minTrust, setMinTrust] = useState("");
  const [minEarly, setMinEarly] = useState("");
  const [minSample, setMinSample] = useState("");
  const [maxBot, setMaxBot] = useState("");

  useEffect(() => {
    api
      .get<Vocab>("/discovery/vocabulary")
      .then((v) => {
        setVocab(v);
        // The default is a chain that can scan NOW (the qa-discovery audit,
        // M4: the select opened on "Solana (needs HELIUS_API_KEY)", the one
        // offered chain that could not, with the main button greyed). A
        // chain the URL names still wins; an older server has no cell.
        const first = v.chains.find((c) => c.can_discover && (c.discover?.state ?? "OK") === "OK")
          ?? v.chains.find((c) => c.can_discover);
        const asked = v.chains.find((c) => c.key === params.get("chain") && c.can_discover);
        if (asked) setChain(asked.key);
        else if (first) setChain(first.key);
      })
      .catch(fail("The scan options could not be loaded"));
  }, []);


  // Reopen the run named in the URL -- after Back, a refresh or a pasted link.
  useEffect(() => {
    if (!runParam || run?.id === runParam) return;
    api.get<Run>(`/discovery/runs/${runParam}`)
      .then(setRun)
      .catch(fail(`Run #${runParam} could not be opened`));
  }, [runParam, run?.id]);

  const query = useMemo(() => {
    const p = new URLSearchParams({ scope, order, limit: "200" });
    if (minAlpha) p.set("min_alpha", minAlpha);
    if (minTrust) p.set("min_trust", minTrust);
    if (minEarly) p.set("min_early", minEarly);
    if (minSample) p.set("min_sample", minSample);
    if (maxBot) p.set("max_bot", maxBot);
    return p.toString();
  }, [scope, order, minAlpha, minTrust, minEarly, minSample, maxBot]);
  void setMinAlpha; void setMinTrust; void setMinEarly; void setMinSample; void setMaxBot;

  // The open run's wallets are re-read on every refresh tick; a failed
  // re-read kept the old rows on screen, which is right, but silently.
  const [walletsRead, setWalletsRead] = useState<{ at: number | null; error: string | null }>(
    { at: null, error: null });
  // The newest wallets read asked for. Excluded then Notable pressed
  // inside one slow read sends two, and whichever answered LAST was drawn
  // -- the excluded rows under the Notable tab when the first was slower
  // (found behind SJ-2, whose hold waits on these reads; reproduced with
  // Excluded's answer 2.5s late: Notable lit over 0 rows instead of 14).
  const loadSeq = useRef(0);
  const load = useCallback(
    async (runId: number, q: string) => {
      const mine = ++loadSeq.current;
      reads.current += 1;
      try {
        const d = await api.get<{ rows: DWallet[]; total: number; legacy?: boolean;
                                  hidden?: number; rule?: string;
                                  group_counts?: Record<string, number>; notable?: number;
                                  /** Which sorts the server implements. */
                                  orders?: string[] }>(
          `/discovery/runs/${runId}/wallets?${q}`,
        );
        if (mine !== loadSeq.current) return;
        setRows(d.rows);
        setTotal(d.total);
        // CLEARED WHEN ABSENT, not kept. These two only come back on the
        // qualified scope, and `if (x)` left the PREVIOUS scope's numbers
        // on screen -- so switching to Excluded showed the category tiles
        // and the "Top wallets" figure from the qualified view, beside a
        // table of excluded rows. A stale number is worse than no number,
        // because nothing says it is stale.
        setCatCounts(d.group_counts ?? null);
        setNotableCount(d.notable ?? null);
        setOrders(d.orders ?? null);
        setLegacy(d.legacy ? { hidden: d.hidden ?? 0, rule: d.rule ?? "" } : null);
        setWalletsRead({ at: Date.now(), error: null });
      } catch (e) {
        if (mine !== loadSeq.current) return;
        const msg = e instanceof ApiError ? e.message : String(e);
        setError({ what: "This run's wallets could not be read", raw: msg, cause: causeOf(e) });
        setWalletsRead((r) => ({ ...r, error: msg }));
      } finally {
        reads.current -= 1;
      }
    },
    [],
  );

  // A different run starts with no good read of ITS wallets: the previous
  // run's timestamp would turn this one's first failure into "stale".
  useEffect(() => { setWalletsRead({ at: null, error: null }); }, [run?.id]);
  // "Refresh now" re-reads the open run too: its good wallets and its
  // outcome line move as its wallets are read and judged.
  useEffect(() => {
    // The run in the URL, or the latest result a plain visit opened.
    const id = runParam || run?.id;
    if (!tick || !id) return;
    api.get<Run>(`/discovery/runs/${id}`)
      .then(setRun)
      .catch(fail("The open run could not be re-read"));
  }, [tick]);
  // A PLAIN VISIT OPENS ON ITS CONCLUSION (the Track D review, D10: the
  // workspace's main slot read "No contract open." and the newest result's
  // good wallets needed a click). With no ?run= in the URL, the newest
  // contract's SAVED result opens once -- a stored read, never a scan --
  // without scrolling and without writing the URL, so Back and a reload
  // still mean "the latest". A person's Open or press replaces it.
  const autoOpened = useRef(false);
  // WHICH run that opened: the "Latest result" label belongs to it, never
  // to a URL with no ?run= in it (N1, below).
  const [autoId, setAutoId] = useState(0);
  const latestId = recent[0]?.id ?? 0;
  useEffect(() => {
    if (autoOpened.current || runParam || run || !latestId || recentOffset) return;
    autoOpened.current = true;
    api.get<Run>(`/discovery/runs/${latestId}`)
      .then((r) => { setRun((cur) => cur ?? r); setAutoId(r.id); })
      .catch(() => { autoOpened.current = false; });
  }, [latestId, runParam, run, recentOffset]);
  // ?run= REMOVED WHILE THE PAGE STAYS MOUNTED -- the sidebar's Discovery
  // link, a breadcrumb, the palette -- is a plain visit again (the Track D
  // re-review, N1: after Open on $DELTA run #1 and the sidebar link, the
  // page said "Latest result — the newest contract with a saved result"
  // over run #1). The run it named, its rows and the press's answer go, and
  // the newest saved result opens as on any plain visit.
  const prevRunParam = useRef(runParam);
  useEffect(() => {
    const was = prevRunParam.current;
    prevRunParam.current = runParam;
    if (!was || runParam) return;
    setRun(null);
    setRows([]);
    setTotal(0);
    setPress(null);
    autoOpened.current = false;
  }, [runParam]);
  // A walk has no holders: its page reads none (its traders come with
  // the run, `top_traders`). Keyed on the run's id, not the object, so the
  // re-read above does not read its wallets a second time.
  const runId = run?.id ?? 0;
  const walkRun = isWalk(run);
  // THE OPEN RUN'S CONTRACT (Track D, 2026-10-14: "show the good result,
  // with the failed last try beside it"): the same row "Previously
  // scanned" draws -- its saved result and its last try -- read once when
  // a run opens and on "Refresh now", never polled.
  const [contract, setContract] = useState<ContractRow | null>(null);
  const runChain = run?.chain ?? "";
  const runToken = run?.token ?? "";
  useEffect(() => {
    if (!runChain || !runToken || walkRun) { setContract(null); return; }
    let gone = false;
    api.get<{ rows: ContractRow[] }>(`/discovery/contracts?chain=${encodeURIComponent(runChain)}`
      + `&token=${encodeURIComponent(runToken)}&limit=1`)
      .then((d) => { if (!gone) setContract(d.rows[0] ?? null); })
      .catch(() => { if (!gone) setContract(null); });
    return () => { gone = true; };
  }, [runChain, runToken, walkRun, runId, tick, pressSeq]);
  useEffect(() => {
    if (runId && !walkRun) load(runId, query);
  }, [runId, walkRun, query, load, tick]);
  useEffect(() => {
    if (!runId || walkRun) return;
    // An answer for a window (or run) already left is dropped, as the
    // wallets read's is: 7D then 30D inside one slow read could draw 7D's
    // figures under 30D.
    let gone = false;
    reads.current += 1;
    api.get<Records>(`/discovery/runs/${runId}/records?days=${recDays}`)
      .then((r) => { if (!gone) setRecords(r); })
      .catch(() => { if (!gone) setRecords(null); })
      .finally(() => { reads.current -= 1; });
    return () => { gone = true; };
  }, [runId, walkRun, recDays, tick]);

  const selected = vocab?.chains.find((c) => c.key === chain);
  // THE SCAN MODE (owner, 2026-10-11), from the served modes: notable
  // holders + top traders (the default -- today's run), notable holders
  // only, or top traders only. A mode the chosen chain cannot run is shown
  // greyed with the server's own reason.
  const modes = vocab?.modes ?? [];
  const [scanMode, setScanMode] = useState<string>("");
  const modeKey = scanMode || modes.find((m) => m.default)?.key || "both";
  const modeOf = modes.find((m) => m.key === modeKey);
  const modeWhy = (m: ScanMode | undefined) =>
    m && m.chains && !m.chains.includes(chain)
      ? (m.unsupported_why || `not available on ${selected?.name ?? chain}`)
      : undefined;
  const modeBlocked = modeWhy(modeOf);
  // HIDDEN, NOT DISABLED (the owner: hide unsupported chains rather than
  // show misleading options). A chain with no discovery path is not an
  // option; it is named under the form with the server's why. An older
  // server without the cell falls back to its `can_discover`.
  const offeredChain = (c: ChainOpt) =>
    c.discover ? c.discover.state !== "UNSUPPORTED" : c.can_discover;
  const offered = (vocab?.chains ?? []).filter(offeredChain);
  const notOffered = (vocab?.chains ?? []).filter((c) => !offeredChain(c));
  const keyless = selected?.discover?.state === "UNAVAILABLE";

  async function discover(override?: { chain: string; token: string }) {
    const token = (override?.token ?? ca).trim();
    const onChain = override?.chain ?? chain;
    if (override) { setChain(override.chain); setCa(override.token); }
    if (!token) return;
    setBusy(true);
    setError(null);
    setPress(null);
    // LIVE PROGRESS for the press (3.3): drawn from this moment; the run row
    // the server opens shows in `scans_running` too, so a reload or another
    // tab still sees it scanning.
    setLocalScan({ chain: onChain, token, startedAt: Date.now() / 1000,
                   traders: !override && modeKey === "traders" });
    try {
      // A re-run from "Previously scanned" is the default run; the box
      // sends the mode chosen above. A traders-only run answers with the
      // WALK's id (`kind` top_traders_walk), opened like any walk.
      const res = await api.post<{ run_id: number; kind?: string;
                                   preserved_run_id?: number | null;
                                   outcome?: ScanOutcome | null }>("/discovery/runs", {
        chain: onChain,
        token,
        ...(override ? {} : { mode: modeKey }),
      });
      // AN EMPTY ANSWER NEVER REPLACES A SAVED RESULT ON THE PAGE (Track D):
      // a try that came back with no holders opens the contract's saved
      // result, this try beside it (the contract's read-back above).
      if (res.preserved_run_id != null) {
        setPress({ chain: onChain, token, outcome: res.outcome ?? null, raw: "", cause: null,
                   runId: res.run_id ?? null, savedId: res.preserved_run_id,
                   at: Date.now() / 1000 });
      }
      await openRun(res.preserved_run_id ?? res.run_id, true);
      loadRecent();
    } catch (e) {
      // EVERY REFUSED PRESS KEEPS ITS ANSWER (D1): its outcome and sentence,
      // the try it recorded (`run_id`, null when refused before any run
      // opened) and the saved result it left in place. That result -- or,
      // with none, the recorded try -- opens with the press's sentence
      // beside it; with neither, the sentence is said under the form.
      const body = e instanceof ApiError ? e.body : undefined;
      const kept = typeof body?.preserved_run_id === "number" ? body.preserved_run_id : null;
      const tried = typeof body?.run_id === "number" ? body.run_id : null;
      setPress({ chain: onChain, token,
                 outcome: (body?.outcome as ScanOutcome | undefined) ?? null,
                 raw: e instanceof ApiError ? e.message : String(e), cause: causeOf(e),
                 runId: tried, savedId: kept, at: Date.now() / 1000 });
      // With neither, the sentence is drawn under the form and scrolled
      // into view (the effect on `press`, below) -- never off screen.
      if (kept ?? tried) await openRun((kept ?? tried) as number, true);
      loadRecent();
    } finally {
      setBusy(false);
      setLocalScan(null);
      setPressSeq((n) => n + 1);
    }
  }

  // RE-SCANNING MANY. Asked for as "scan them all at one time, or maybe
  // add to queue". A queue, because stage 1 of a run reads holders from a
  // provider and forty-one of those at once is the spike that earns a
  // rate limit -- one shared with the watcher's alert path.
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [queueBusy, setQueueBusy] = useState(false);
  const key = (r: { chain: string; token: string }) => `${r.chain}:${r.token}`;
  // A FIFTEEN-SECOND CLOCK FOR A QUEUE THAT IS USUALLY EMPTY. The queue
  // is empty almost all the time -- it fills only when somebody presses
  // one of the two buttons below -- and this polled it four times a
  // minute for the life of every visit, to re-read "nothing is running".
  // It watches fast while there IS something to watch, and drops to the
  // steady tier when there is not. Enqueueing calls `queue.reload()`, so
  // the fast clock is back before the first scan reports.
  //
  // THE ONE CLOCK FOR LIVE PROGRESS (3.3; dashboard.md: a new poll is a new
  // clock). The Rescan job's progress and the holder scans running now ride
  // this same read (`discovery_queue.status`), at the `live` tier while
  // anything is moving -- a job, a scan, this page's own press.
  const [qWaiting, setQWaiting] = useState(false);
  const queue = useLive<QueueState>("/discovery/queue", {
    interval: qWaiting ? REFRESH.live : REFRESH.steady,
  });
  const job = queue.data?.job ?? null;
  const qBusy = !!(queue.data?.waiting || queue.data?.running || jobIsLive(job)
                   || (queue.data?.scans_running?.length ?? 0) > 0 || busy);
  useEffect(() => { setQWaiting(qBusy); }, [qBusy]);
  // As each contract of a job finishes, Previously scanned re-reads, so a
  // bulk scan's tokens appear one by one (owner, 2026-10-17).
  const jobDone = job?.processed ?? null;
  useEffect(() => { if (jobDone) loadRecent(); }, [jobDone]);  // eslint-disable-line react-hooks/exhaustive-deps
  // The server's clock minus this browser's, from the last read: elapsed
  // times count on the server's clock, never a skewed local one.
  const skew = queue.data?.server_time && queue.updatedAt
    ? queue.data.server_time - queue.updatedAt / 1000 : 0;
  // A finished job's summary stays a day; a live one always shows.
  const showJob = !!job && (jobIsLive(job) || (!!job.finished_at
    && (queue.data?.server_time ?? Date.now() / 1000) - job.finished_at < JOB_SUMMARY_SHOWN_S));
  // Scans running on the server, minus this page's own press (drawn from
  // the press) and the job's current one (drawn in the job).
  const serverScans = (queue.data?.scans_running ?? []).filter((s) =>
    !(localScan && s.token === localScan.token && s.chain === localScan.chain)
    && !(jobIsLive(job) && s.rescan_job === job?.id));

  // WHAT A RESCAN FROM THIS LIST WOULD DO NOW (the qa-discovery audit, H3:
  // Needs attention greyed every Solana Rescan as refused while this list
  // offered the same press live, and Rescan all / Rescan selected counted
  // and queued them). A row's own Rescan is greyed on a chain refused now
  // (`blocked_now`, the press the server refuses before a run opens); the
  // two bulk buttons leave out what the job would skip (`refused_now`: a key
  // nobody set -- a used-up allowance is HELD by the job, not skipped).
  const skipsNow = refusedNow?.chains ?? {};
  const pickedRows = recent.filter((r) => picked.has(key(r)));
  const pickedOk = pickedRows.filter((r) => !(r.chain in skipsNow));
  const allListed = Math.max(0, recentTotal - (refusedNow?.listed ?? 0));
  const allFailed = Math.max(0, failedOnly - (refusedNow?.failed_only ?? 0));
  const allHeld = (refusedNow?.listed ?? 0) + (refusedNow?.failed_only ?? 0);
  const blockedRows = Object.entries(blockedNow ?? {})
    .filter((e): e is [string, ScanOutcome] => !!e[1] && recent.some((r) => r.chain === e[0]));

  const toggle = (k: string) =>
    setPicked((p) => {
      const n = new Set(p);
      if (n.has(k)) n.delete(k); else n.add(k);
      return n;
    });

  async function enqueue(all: boolean) {
    setQueueBusy(true);
    setError(null);
    try {
      // `skip_refused`: what a key nobody set refuses is left out, by name
      // -- the button counted only the rest (the qa-discovery audit, H3).
      const body = all
        ? { all: true, skip_refused: true }
        : { items: pickedOk
              .map((r) => ({ chain: r.chain, token: r.token,
                             symbol: r.symbol })), skip_refused: true };
      // ONE JOB (3.4): Rescan all and Rescan selected open -- or join --
      // the persistent job drawn below. What was skipped is said, by
      // reason, never silently dropped.
      // `job_id` is null when nothing was eligible: no job is opened for a
      // press with nothing to do (it read "completed, 0 of 0" in green and
      // replaced the last job's summary). `failed_only`: OF THE ADDED, the
      // contracts whose every scan failed for a reason worth asking again
      // (never counted before the skips, so it never exceeds `added`).
      const res = await api.post<{
        job_id: number | null; joined: boolean; requested: number; added: number;
        failed_only?: number;
        skipped: number; skipped_by_reason?: Record<string, number>;
      }>("/discovery/queue", body);
      const why = Object.entries(res.skipped_by_reason ?? {})
        .map(([k, n]) => `${num(n)} ${k}`).join(", ");
      const extra = res.failed_only
        ? ` (incl. ${num(res.failed_only)} whose every scan failed for a reason worth retrying)` : "";
      const head = `${res.joined ? `Added to rescan job #${res.job_id}` : `Rescan job #${res.job_id} started`}: `
        + `${num(res.added)} of ${num(res.requested)} queued${extra}`;
      if (res.job_id != null && (res.added || res.joined)) toast.ok(why ? `${head}; skipped ${why}.` : `${head}.`);
      else toast.err(`Nothing queued: ${why || "nothing eligible"}.`);
      setPicked(new Set());
      queue.reload();
    } catch (e) {
      fail("The rescan could not be queued")(e);
    } finally {
      setQueueBusy(false);
    }
  }

  async function jobAction(what: "cancel" | "retry") {
    if (!job) return;
    setQueueBusy(true);
    try {
      // Retry: `rescans` contracts read again, `walks` partial ones whose
      // holders WERE read get only their top-traders walk asked again.
      const res = await api.post<{ cancelled?: number; requeued?: number;
                                   rescans?: number; walks?: number }>(
        // Each route spelled out: the QA audit matches a page's reads
        // against the mounted routes, and `${what}` matched none.
        what === "cancel" ? `/discovery/jobs/${job.id}/cancel`
          : `/discovery/jobs/${job.id}/retry`,
        // Retry leaves a chain refused now as it is (M1), as its N says.
        what === "cancel" ? {} : { skip_refused: true });
      toast.ok(what === "cancel"
        ? `Rescan job #${job.id} cancelled: ${num(res.cancelled ?? 0)} waiting contracts stopped (kept, with the reason).`
        : `Rescan job #${job.id} resumed: ${num(res.rescans ?? res.requeued ?? 0)} contracts back in the line`
          + (res.walks ? `, ${num(res.walks)} top-traders walk${res.walks === 1 ? "" : "s"} asked again.` : "."));
      queue.reload();
    } catch (e) {
      toast.err(e instanceof ApiError ? e.message : String(e));
    } finally {
      setQueueBusy(false);
    }
  }

  /** `fromPress`: the press's own open (its answer stays beside what it
   *  opened). Any other Open is a person moving on, so the last press's
   *  answer goes (the Track D re-review, N4: reopening the pressed
   *  contract minutes later said "Your rescan just now did not start"). */
  async function openRun(id: number, fromPress = false) {
    setError(null);
    if (!fromPress) setPress(null);
    try {
      const full = await api.get<Run>(`/discovery/runs/${id}`);
      // A different run starts with none of the last one's wallets on
      // screen; the same run (a press whose saved result was already open)
      // keeps them -- its wallets effect will not run again to refill.
      if (full.id !== run?.id) { setRows([]); setTotal(0); }
      setRun(full);
      setRunParam(id);
      jumpTo(resultsRef.current);
    } catch (e) {
      fail(`Run #${id} could not be opened`)(e);
    }
  }

  // NEEDS ATTENTION (Track D, 2026-10-14: "partial failures (what failed,
  // why, the action, Retry)"): the Rescan job's failures and partials, then
  // each listed contract whose last try failed or whose walk did not
  // finish -- once each, the job's word first. An empty answer that is an
  // answer ("no action needed") and a walk still going are not listed.
  const attention = useMemo<AttentionItem[]>(() => {
    const out: AttentionItem[] = [];
    const seen = new Set<string>();
    const add = (it: AttentionItem) => {
      const k = `${it.chain}:${it.token}`;
      if (seen.has(k)) return;
      seen.add(k);
      out.push(it);
    };
    if (job && (jobIsLive(job) || showJob)) {
      for (const f of job.failures ?? []) {
        add({ key: `job-${f.id}`, chain: f.chain, token: f.token, symbol: f.symbol,
              outcome: { code: f.code, label: f.label ?? undefined, why: f.why,
                         retryable: f.retryable, helius: f.helius,
                         sentence: f.sentence ?? undefined, fact: f.fact ?? undefined,
                         severity: f.severity ?? undefined },
              source: `Rescan job #${job.id}`, attempts: f.attempts, run_id: f.run_id,
              preserved_run_id: f.preserved_run_id });
      }
    }
    for (const r of recent) {
      const la = r.last_attempt;
      const quiet = (o: ScanOutcome) => o.code === "COMPLETE"
        || (o.code === "EMPTY" && o.retryable === false);
      if (la && la.status !== "running" && la.outcome && !quiet(la.outcome)) {
        add({ key: `try-${la.run_id}`, chain: r.chain, token: r.token, symbol: r.symbol,
              outcome: la.outcome, source: "last try", when: la.started_at,
              run_id: la.run_id, preserved_run_id: r.walk_only ? null : r.id });
      } else if (r.contract_outcome?.code === "PARTIAL" && !r.contract_outcome.pending) {
        add({ key: `part-${r.id}`, chain: r.chain, token: r.token, symbol: r.symbol,
              outcome: r.contract_outcome, source: "saved result", when: r.started_at,
              run_id: r.id });
      }
    }
    // Contracts whose EVERY scan failed (D3): no saved result, so their
    // sentence says so; the newest failed run is one click away.
    for (const f of neverRead?.rows ?? []) {
      add({ key: `never-${f.run_id}`, chain: f.chain, token: f.token, symbol: f.symbol,
            outcome: f.outcome, source: "every scan failed", when: f.started_at,
            run_id: f.run_id });
    }
    // SEVERITY FIRST (D10, after 165.jpg): a key or an allowance refusing
    // NOW, then RayTrack's own failures, then what is worth retrying, then
    // the permanent ones -- in the order found inside each. Judged against
    // what refuses a scan now (`severityNow`, N3), never the try's word alone.
    return bySeverity(out.map((it) => ({ ...it, severity: severityNow(it, blockedNow) })));
  }, [job, showJob, recent, neverRead, blockedNow]);
  // What refuses a scan now, said once at the top of Needs attention and
  // in the header's line -- even when no listed contract is affected.
  const nowBlocked = useMemo(
    () => Object.values(blockedNow ?? {}).filter((b): b is ScanOutcome => !!b),
    [blockedNow]);
  // Needs attention, one click from the header's status line.
  const attentionRef = useRef<HTMLDivElement>(null);
  // A PRESS REFUSED WITH NOTHING TO OPEN SAYS SO WHERE IT CAN BE SEEN (the
  // Track D re-review, N2): its sentence is drawn under the form, and a
  // Rescan pressed in Needs attention -- the used-up allowance refusing
  // every Solana row -- left it 739px above the window, nothing changing
  // near the button. Every such press scrolls it into view.
  useEffect(() => {
    if (press && press.savedId == null && press.runId == null) {
      jumpTo(pressNoticeRef.current, "nearest");
    }
  }, [press]);

  // Only wallets with a record worth the name. A thin wallet can carry a
  // high alpha score off two trades, and the top of the page is exactly
  // where that would be read as proven.
  const top = rows.filter((r) => !r.excluded && r.label !== THIN).slice(0, 3);
  // A walk's count it has not recorded: still walking, or never recorded
  // (failed, or walked before the count existed) -- never a 0.
  const walkMissing = run?.status === "running" ? "walking…" : "not recorded";

  // Anything moving -- a press, a scan the server is running, the job (or
  // its summary, a day) -- earns the progress section; idle, it is gone.
  const legacyQueue = !jobIsLive(job) && !!(queue.data?.waiting || queue.data?.running);
  const moving = !!localScan || serverScans.length > 0 || (showJob && !!job) || legacyQueue;
  // The open run's newest try that did not replace it (the contract's own
  // row says which), and whether the run itself is a try that is no result.
  const lastTry = contract && run && contract.id === run.id ? contract.last_attempt ?? null : null;
  // The press's answer beside the SAVED result it opened (D1) -- unless the
  // contract's own read-back already shows that very try (D2).
  // The saved result's id names the pressed contract (the server's, so a
  // checksummed EVM address typed into the box still matches).
  const pressHere = !!press && !!run && press.savedId === run.id
    && !(press.runId != null && lastTry?.run_id === press.runId);
  // Nothing opened for it: said under the form, naming the contract -- the
  // press may have come from a row far below (N2).
  const pressAlone = !!press && press.savedId == null && press.runId == null;
  const pressName = press
    ? nameOf({ token: press.token,
               symbol: ([...attention, ...recent] as { chain: string; token: string; symbol?: string | null }[])
                 .find((r) => r.chain === press.chain && !!r.symbol
                   // A Solana mint is case-sensitive; an EVM address is not.
                   && (r.token === press.token || (press.chain !== "solana"
                       && r.token.toLowerCase() === press.token.toLowerCase())))?.symbol })
    : "";
  // A PLAIN VISIT OPENS ON THE CONCLUSION (D10): no ?run= in the URL, so the
  // page shows the newest saved result -- said as such, the URL untouched.
  // The label is the RUN's (N1): the one the visit opened, while it is still
  // the newest row of the list's first page -- a newer scan landing moves
  // it, and a run a person opened is never "the latest" for want of a ?run=.
  const autoShown = !!run && !runParam && run.id === autoId
    && !recentOffset && recent[0]?.id === run.id;
  const notResult = !!run && run.status !== "running" && !isWalk(run)
    && (run.status === "failed" || run.preserved_run_id != null);

  // What refuses the OPEN run's Rescan now (`blocked_now`): its notices say
  // the refusal in their action's place and grey their Rescan, as Needs
  // attention's rows do -- the sibling of L1 / L3.
  const refusedRun = run ? blockedNow?.[run.chain] ?? null : null;
  const rescanWhy = refusedRun ? `${refusedWords(refusedRun)} — ${refusedWhy(refusedRun)}` : undefined;
  // Whether a notice over the result already says that refusal (each one
  // says it beside its own greyed Rescan): the token card then does not.
  const refusalSaid = !!refusedRun && (
    (notResult && !!run?.outcome && run.outcome.retryable !== false)
    || (pressHere && !!press?.outcome && press.outcome.retryable !== false)
    || (!!lastTry && lastTry.status !== "running" && !!lastTry.outcome
        && lastTry.outcome.retryable !== false));

  // THE REDESIGN'S TWO FOLDS (2026-10-15). Needs attention is part of
  // Previously scanned's status now, a fold rather than a panel of its own:
  // the header's pill and the job card's Review open it and jump there.
  const foldRef = useRef<HTMLDetailsElement>(null);
  function openAttention() {
    if (foldRef.current) foldRef.current.open = true;
    jumpTo(attentionRef.current);
  }
  // "See every holder and trader" opens the run's one disclosure and jumps
  // to it -- the full lists one click from the counts.
  const moreRef = useRef<HTMLDivElement>(null);
  function showEvery() {
    const d = moreRef.current?.querySelector("details");
    if (d) d.open = true;
    jumpTo(moreRef.current);
  }
  // A FILTER INSIDE THE FOLD NEVER MOVES THE PAGE (owner report B, the
  // guard behind the focus fix above): every write there -- a category
  // tile, Notable / Excluded / Not notable, a sort, the track-record window
  // -- and Previously scanned's pager holds the pressed control where it is
  // on screen through the write, whatever it sets off and the read it
  // starts (`holdScroll`, `readsBusy`: SJ-2).
  //
  // THE PRESSED CONTROL IS THE CLICK'S, never `document.activeElement`
  // (the review, SJ-3): Safari and Firefox on macOS do not focus a clicked
  // button, so the focused element was whatever had focus before -- after
  // the Command Centre's ?focus=1, the contract box at the top -- and the
  // hold kept the box still while the pressed tab moved 714px. Segmented's
  // onChange carries no event, so one capture listener notes each click's
  // control before its handler runs (a key's press is a click too); with
  // none noted, the fold is held. Named `heldWrite`: the module's
  // `held(r)` is a Top traders cell (SJ-4).
  const pressedRef = useRef<Element | null>(null);
  useEffect(() => {
    const note = (e: Event) => {
      pressedRef.current = e.target instanceof Element
        ? e.target.closest("button, a, summary, [role]") : null;
    };
    document.addEventListener("click", note, true);
    return () => document.removeEventListener("click", note, true);
  }, []);
  function heldWrite<V>(write: (v: V) => void): (v: V) => void {
    return (v: V) => {
      const pressed = pressedRef.current;
      pressedRef.current = null;
      holdScroll(pressed?.isConnected ? pressed : moreRef.current, readsBusy);
      write(v);
    };
  }
  // The chain the form would scan, refused NOW (`blocked_now`): said in the
  // form, beside the button it greys -- a key nobody set is the keyless
  // notice's, so only another refusal (a used-up allowance) is said here.
  const selectedBlocked = blockedNow?.[chain] ?? null;

  return (
    <>
      {/* THE SHARED HEADER (the Discovery adoption, 2026-10-15): the title,
          the registry's one-line purpose, the longer explanation one hover
          away, Scan History as the secondary action. The scan form right
          under it is the page's primary action area. */}
      <PageHeader
        note="Paste a contract to find the wallets worth tracking: its notable holders and its top traders, each judged by the Good wallets rule. Every past run — Telegram /scan and dashboard — is in Scan History."
        meta={(attention.length > 0 || nowBlocked.length > 0) ? (
          // STATUS FIRST (D10, 165.jpg): what needs a person, counted by
          // severity, one click from the fold below. Nothing when nothing does.
          <AttentionSummary items={attention} compact now={nowBlocked}
                            onOpen={openAttention} />
        ) : undefined}
        actions={<Link className="button-link" to="/admin/scans">Scan History</Link>}
      />

      <StaleNote reads={[
        { what: "the scanned-contracts ledger", state: recentState,
          updatedAt: recentRead.at, error: recentRead.error, cause: recentRead.cause,
          reload: loadRecent },
        { what: "the re-scan queue", ...queue },
        ...(run ? [{ what: `run #${run.id}'s wallets`, state: readState(walletsRead),
                     updatedAt: walletsRead.at, error: walletsRead.error,
                     reload: () => load(run.id, query) }] : []),
      ]} />

      {/* 1. CONFIGURE -- THE HERO (the redesign brief, 2026-10-15): chain,
          contract and the primary Scan on ONE row of labelled fields (172.jpg),
          what to find and the pool rule under it, every control visible at
          once on a desktop. */}
      <div className="scan-hero">
      <Panel
        title="Scan a contract"
        note={
          vocab
            ? `reads the top ${vocab.caps.max_holders} holders and keeps only top wallets — freshies, dormant wallets and whales, plus any holder with $100K+ in the wallet, the holding or stablecoins — and enriches only those`
            : undefined
        }
      >
        <div className="discover-input lfields">
          <label className="lfield scan-chain">
            <span>Chain</span>
            <select value={chain} onChange={(e) => setChain(e.target.value)}>
              {offered.map((c) => (
                <option key={c.key} value={c.key}
                        title={c.discover?.state === "UNAVAILABLE" ? (c.discover.why ?? undefined) : undefined}>
                  {c.name}
                  {/* Plain words in the control; the variable is in the line
                      under the form and this option's title (M4). */}
                  {c.discover?.state === "UNAVAILABLE" ? " — not set up" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="lfield scan-ca">
            <span>Token contract</span>
            <input
              ref={input}
              value={ca}
              aria-label="Token contract address"
              placeholder="Paste a token contract address to read its holders and rank the wallets"
              onChange={(e) => setCa(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") discover();
              }}
            />
          </label>
          {/* A DISABLED CONTROL MUST SAY WHY. Three different things
              switch this off -- a scan already running, an empty box,
              and a chain that cannot be scanned -- and all three looked
              identical: a grey button and no explanation. §29's rule is
              that a control which does nothing must not exist; one that
              does nothing RIGHT NOW has to say what would change it. */}
          <button
            className="primary scan-go"
            onClick={() => discover()}
            disabled={busy || !ca.trim() || !selected?.can_discover || !!modeBlocked || keyless}
            title={              busy
                ? "A scan is already running."
                : !ca.trim()
                  ? "Paste a contract address first."
                  : !selected?.can_discover
                    // The chain's own `missing` list, not a sentence of
                    // my own: it names the provider that is absent, and
                    // "Solscan is not on this plan" is actionable where
                    // "this chain is unsupported" is not.
                    ? `${selected?.name ?? "This chain"} cannot be scanned`
                      + (selected?.missing?.length
                          ? `: ${selected.missing.join(", ")}`
                          : " — no holder source is configured for it.")
                    : keyless
                      // Built, but the key its scan opens is not set: the
                      // server's sentence, naming the variable.
                      ? `${selected?.name ?? "This chain"} cannot be scanned right now: `
                        + (selected?.discover?.why
                           ?? `set ${(selected?.discover?.env ?? []).join(" or ")}`)
                      : modeBlocked
                        ? `${modeOf?.label ?? "This mode"}: ${modeBlocked}`
                        : (modeOf?.hint ? `Read ${modeOf.hint}.` : "Read the top holders of this contract.")}
          >
            {busy ? (modeKey === "traders" ? "starting the walk…" : "scanning holders…")
              : modeKey === "traders" ? "Read top traders" : "Scan contract"}
          </button>
        </div>
        {modes.length > 0 && (
          <div className="discover-mode">
            <Segmented label="Find" value={modeKey} onChange={setScanMode}
                       options={modes.map((m) => [m.key, m.label, modeWhy(m)] as SegOption)}
                       title={modeOf?.hint ?? undefined} />
            {vocab?.pool && modeKey !== "notable" && (
              <span className="muted small pool-rule">
                Top traders: {num(vocab.pool.default)} by default, {num(vocab.pool.large)} when
                the current market cap is verified above {usd(vocab.pool.large_cap_usd)} —
                more candidates, never that many good wallets.
              </span>
            )}
          </div>
        )}
        {selectedBlocked && !keyless && selected?.can_discover && (
          <div className="form-state"><BlockerBlock b={selectedBlocked} /></div>
        )}

        {/* §38: a chain that cannot answer says so, rather than returning an
            empty list that reads as "no good wallets here". */}
        {/* A chain offered but not set up says so ON the page, not only in
            the greyed button's hover title, which a phone never shows (M4). */}
        {selected && selected.can_discover && keyless && (
          <NoticeBlock kind="chain-unavailable" tone="warn" icon="plug" className="form-state"
                       title={`${selected.name} cannot be scanned right now`}>
            <p className="sb-line">
              {selected.discover?.why
                ? `${selected.discover.why.charAt(0).toUpperCase()}${selected.discover.why.slice(1)}.`
                : `Nothing configured on the server serves it.`}
              {offered.some((c) => c.discover?.state === "OK")
                ? ` Pick ${offered.filter((c) => c.discover?.state === "OK").map((c) => c.name).join(" or ")} to scan now.`
                : ""}
            </p>
          </NoticeBlock>
        )}
        {selected && !selected.can_discover && (
          <NoticeBlock kind="chain-refused" tone="warn" icon="plug" className="form-state"
                       title={`${selected.name} cannot be scanned right now`}>
            <p className="sb-line">
              {selected.discover?.why ?? (
                `${selected.name} cannot supply wallet history on a free provider, so `
                + `there would be nothing to judge. Missing: `
                + `${selected.missing.join(", ") || "wallet history"}.`)}
            </p>
          </NoticeBlock>
        )}
        {/* BULK SCAN (owner, 2026-10-17): paste many contracts, scanned one
            by one as ONE job; its progress is the job card below. */}
        <BulkScan onQueued={() => { queue.reload(); loadRecent(); }} />
        {notOffered.length > 0 && (
          <p className="muted small not-offered">
            Not offered here:{" "}
            <span className="chain-note" tabIndex={0}
                  title={notOffered.map((c) => `${c.name}: ${c.discover?.why ?? "no discovery path"}`).join("\n")}>
              {notOffered.map((c) => c.name).join(" · ")}
              {/* One shared short reason inline; differing ones live in the title. */}
              {new Set(notOffered.map((c) => c.discover?.short ?? "")).size === 1
                && notOffered[0]?.discover?.short ? ` — ${notOffered[0].discover.short}` : ""}
            </span>
          </p>
        )}
        {press && pressAlone && (
          <div ref={pressNoticeRef} className="press-notice">
            {press.outcome ? (
              <OutcomeNotice o={press.outcome}
                             title={<>That scan of {pressName} did not start</>}
                             extra={<><dt>Server said</dt><dd><code>{press.raw}</code></dd></>} />
            ) : (
              <ReadFailedBlock title="That scan could not be started" error={press.raw}
                               cause={press.cause} />
            )}
          </div>
        )}
        {error && (
          <div className="form-state">
            <ReadFailedBlock title={error.what} error={error.raw} cause={error.cause} />
          </div>
        )}
      </Panel>
      </div>

      {/* 2. THE WORK IN FLIGHT (3.3) AS MISSION CONTROL (174.jpg): the job's
          card -- its bar, Start / Progress / ETA, the outcome chips, what it
          reads now and what blocks it -- then its four figures as a KPI row
          of cards under it; a scan pressed here or running on the server is
          a line in the card. From the server's rows on every read of the ONE
          queue poll, so a reload, another tab or a restart shows the same
          job and never a dead one running. */}
      {moving && (
        <div className="mission">
        {/* A job that has ENDED stays a day as the "Last job", never under
            "Scan progress" with a full bar (the qa-discovery audit, L1); and
            the note is the reader's word, not the implementation's (L2). */}
        <Panel title={localScan || serverScans.length || jobIsLive(job) ? "Scan progress" : "Last job"}
               note={jobIsLive(job) ? "updates as it runs" : undefined}>
          <div className="progress-stack">
            {showJob && job && (
              <JobProgress job={job} skew={skew} busy={queueBusy}
                           onCancel={() => jobAction("cancel")} onReview={openAttention} />
            )}
            {localScan && (
              <ScanLine name={`${localScan.token.slice(0, 4)}…${localScan.token.slice(-4)}`}
                        chain={localScan.chain} since={localScan.startedAt} skew={0}
                        stage={localScan.traders ? "Starting the top-traders walk of" : "Reading the holders of"} />
            )}
            {serverScans.map((s) => (
              <ScanLine key={s.run_id} name={s.symbol ? `$${s.symbol}` : `${s.token.slice(0, 4)}…${s.token.slice(-4)}`}
                        chain={s.chain} since={s.started_at} skew={skew}
                        stage={s.rescan_job ? "Rescan: reading the holders of" : "Reading the holders of"} />
            ))}
            {/* Rows queued before jobs existed (no job) still drain; said
                plainly, with the old stop. */}
            {legacyQueue && queue.data ? (
              <div className="gap-note">
                {queue.data.running ? <b>Scanning now</b> : <b>Queued</b>}
                {" · "}{num(queue.data.waiting)} waiting
                {queue.data.counts?.FAILED
                  ? <> · <span className="bad">{num(queue.data.counts.FAILED)} failed</span></>
                  : null}
                {" "}
                <button className="ghost tiny"
                        onClick={async () => {
                          await api.del("/discovery/queue?state=QUEUED");
                          queue.reload();
                        }}>stop queue</button>
              </div>
            ) : null}
          </div>
        </Panel>
        {showJob && job && <JobFigures job={job} skew={skew} />}
        </div>
      )}

      {/* 3. THE LATEST RESULT (the redesign brief): the token card and what
          the scan found beside the good wallets as cards, then every wallet
          one click away in ONE disclosure. */}
      <div ref={resultsRef} className="results-anchor" />
      {run && (
        <section className="result" aria-label="The open result">
          <div className="result-head">
            <h2 className="result-overline">{autoShown ? "Latest result" : "Result"}</h2>
            {autoShown && <span className="result-sub">the newest contract with a saved result</span>}
          </div>
          <div className="result-notices">
          {/* PRESERVE OLD DATA (Track D, 2026-10-14): a try that is not a
              result names the saved result it left in place; a saved result
              shows the newer try that did not replace it, beside it. Each in
              its ONE sentence, the raw text collapsed. */}
          {notResult && run.outcome && (
            <OutcomeNotice o={run.outcome}
                           title={run.preserved_run_id
                             ? "This try did not replace the saved result"
                             : "This try did not produce a result"}
                           actions={<>
                             {run.preserved_run_id ? (
                               <button className="primary tiny" onClick={() => openRun(run.preserved_run_id!)}>
                                 Open saved result #{run.preserved_run_id}
                               </button>
                             ) : null}
                             {run.outcome.retryable !== false && (
                               <button className="tiny" disabled={busy || !!refusedRun} title={rescanWhy}
                                       onClick={() => discover({ chain: run.chain, token: run.token })}>
                                 Rescan
                               </button>
                             )}
                           </>}
                           now={run.outcome.retryable !== false ? refusedRun : null} />
          )}
          {!notResult && run.outcome && run.status !== "running"
            && !["COMPLETE"].includes(run.outcome.code) && (
            <OutcomeNotice o={run.outcome} title="This result" />
          )}
          {pressHere && press && (
            press.outcome ? (
              <OutcomeNotice o={press.outcome}
                             title={press.runId == null
                               ? <>Your rescan just now did not start — this saved result was kept</>
                               : <>Your rescan just now did not replace this saved result</>}
                             extra={press.raw ? <><dt>Server said</dt><dd><code>{press.raw}</code></dd></> : undefined}
                             actions={<>
                               {press.runId != null && (
                                 <button className="ghost tiny" onClick={() => openRun(press.runId!)}>
                                   Open that try
                                 </button>
                               )}
                               {press.outcome.retryable !== false && (
                                 <button className="tiny" disabled={busy || !!refusedRun} title={rescanWhy}
                                         onClick={() => discover({ chain: run.chain, token: run.token })}>
                                   Rescan
                                 </button>
                               )}
                             </>}
                             now={press.outcome.retryable !== false ? refusedRun : null} />
            ) : (
              <div className="outcome-notice">
                <ReadFailedBlock title="Your rescan just now could not be started; this saved result was kept"
                                 error={press.raw} cause={press.cause} />
              </div>
            )
          )}
          {lastTry && lastTry.status !== "running" && lastTry.outcome && (
            <OutcomeNotice o={lastTry.outcome}
                           title={<>Latest try · {stamp(lastTry.started_at)} — this saved result was kept</>}
                           actions={<>
                             <button className="ghost tiny" onClick={() => openRun(lastTry.run_id)}>
                               Open that try
                             </button>
                             {lastTry.outcome.retryable !== false && (
                               <button className="tiny" disabled={busy || !!refusedRun} title={rescanWhy}
                                       onClick={() => discover({ chain: run.chain, token: run.token })}>
                                 Rescan
                               </button>
                             )}
                           </>}
                           now={lastTry.outcome.retryable !== false ? refusedRun : null} />
          )}
          {lastTry && lastTry.status === "running" && (
            <p className="muted small">
              A newer scan of this contract is running now (started {stamp(lastTry.started_at)});
              this saved result stays until one reads holders.
            </p>
          )}
          </div>

          <div className="page-grid result-grid">
            <aside className="result-side">
              <TokenCard run={run} busy={busy} refused={refusedRun} rescanWhy={rescanWhy}
                         refusalSaid={refusalSaid}
                         onOpenToken={() => nav(`/admin/tokens/${run.chain}/${run.token}`)}
                         onOpenRun={(id) => openRun(id)}
                         onRescan={() => discover({ chain: run.chain, token: run.token })} />
              <FoundCard run={run} notable={notableCount ?? run.notable ?? null} onShowEvery={showEvery} />
            </aside>
            <div className="result-main">
          {/* THE RUN LEADS WITH ITS GOOD WALLETS (the 2026-10-14 report: "the
              dashboard is full of noise ... keep it very simple"): the
              outcome line, then the good top traders and the good notable
              holders. Everything else this page shows for a run -- the
              counts, every holder, the category tables, the top-traders
              table and their filters -- is one click away, collapsed. */}
          {run.wallet_check ? (
            <>
            <PlayGoodWallets check={run.wallet_check} chain={run.chain} runId={run.id}
                             walk={isWalk(run)} />
            </>
          ) : (
            <section className="card">
              <p className="muted small play-none">
                {run.status === "running"
                  ? "Still reading — its good wallets appear here once its wallets are read and judged."
                  : "No wallet check was recorded for this run."}
              </p>
            </section>
          )}
            </div>
          </div>

          {/* THE LIVE CHART, THE FULL WIDTH UNDER THE ROW (owner, 2026-10-25:
              "empty block space on left ... fix this once for all"). In the
              good panel's column it made that column the taller one and the
              side cards ended over empty canvas; a sticky side only moved
              the hole. Now the row is two columns of equal height and the
              chart is its own row. */}
          {run.wallet_check && (
            <TokenChart chain={run.chain} token={run.token}
                        symbol={typeof run.token_context?.symbol === "string"
                          ? run.token_context.symbol : null} />
          )}

          <div ref={moreRef} className="results-anchor run-more-anchor">
          {/* Open from the URL, and every open or close -- the summary,
              "See every holder and trader" -- written back to it. */}
          <details className="run-more" open={everyOpen}
                   onToggle={(e) => {
                     const o = e.currentTarget.open;
                     if (o !== everyOpen) setEvery(o ? "1" : "");
                   }}>
            <summary>Show every wallet from this scan</summary>

          {/* §21. A low-sample wallet must never sit in the same number as a
              proven one. `Usable` is what a reader thought `Qualified` meant;
              `Needs more evidence` is the rest of it, named rather than
              folded in. Older runs have neither, and fall back rather than
              rendering a confident zero. */}
          {/* The .165 workflow, counted apart: the top 50 read, the notable
              ones among them, the ones enriched, and how the notable split.
              Older runs recorded fewer of these and fall back to their stages
              or say "not recorded" -- never a confident zero. */}
          {isWalk(run) ? (
            <div className="kpi-strip" style={{ marginBottom: 10 }}>
              {/* A WALK'S OWN COUNTS. Its `analysed` is the traders it saw,
                  never holders read; null is "not recorded", never 0. */}
              <Kpi label="Traders seen"
                   value={run.walk_counts?.traders_seen != null ? num(run.walk_counts.traders_seen) : walkMissing}
                   hint="every wallet with a trade of this token in what the walk read" />
              <Kpi label="With a P&L"
                   value={run.walk_counts?.with_pnl != null ? num(run.walk_counts.with_pnl) : walkMissing}
                   hint={run.walk_counts?.rank_basis === "total"
                     ? `a realised result (${num(run.walk_counts?.realised ?? null)}) or an open bag marked at the walk's price (${num(run.walk_counts?.marked ?? null)})`
                     : "a realised result (walked before open bags were marked)"} />
              <Kpi label="Ranked"
                   value={run.walk_counts?.ranked != null ? num(run.walk_counts.ranked) : walkMissing}
                   /* A partial read: the most profitable in it, never "the
                      top 30" (the Cali report); dust is counted apart. */
                   hint={`${isPartial(run.walk_counts?.scope)
                     ? `${run.walk_counts?.scope?.headline}; ` : ""}${run.walk_counts?.pool_rule === "interleaved"
                     ? `${poolWords(run.walk_counts?.ranked ?? null, run.top_traders?.candidate_cap ?? 30, isPartial(run.walk_counts?.scope))}, taken in turn by total P&L (realised + open bag), realised and return %`
                     : `the top ${run.top_traders?.candidate_cap ?? 30} by ${run.walk_counts?.rank_basis === "total" ? `total P&L (realised + open bag)${run.walk_counts?.realised_extra != null ? ", and the top ones by realised kept beside them" : ""}` : "realised P&L"}`} on this token${run.walk_counts?.below_cut != null ? ` · ${num(run.walk_counts.below_cut)} more with a P&L fell below the cut` : ""}${run.walk_counts?.dust ? ` · ${num(run.walk_counts.dust)} under the ${usd(run.walk_counts.rank_min_size_usd ?? null)} size floor, counted, never ranked` : ""}`} />
              {/* NAMED FOR WHAT IT COUNTS (the review: "Not ranked 1" beside
                  38 with a P&L and 30 ranked). The 8 below the cut are not
                  ranked either; this tile is the traders with no P&L at all. */}
              <Kpi label="No P&L"
                   value={(run.walk_counts?.no_pnl ?? run.walk_counts?.not_ranked) != null
                     ? num((run.walk_counts?.no_pnl ?? run.walk_counts?.not_ranked) as number) : walkMissing}
                   hint="traded it with no priced result and no priced open bag — counted, never ranked as $0" />
              <Kpi label="Strong plays"
                   value={run.walk_counts?.strong != null ? num(run.walk_counts.strong) : walkMissing}
                   hint="made money by a margin on a real size — realised, never a paper gain" />
            </div>
          ) : (
          // THE SCAN AS ONE FUNNEL SENTENCE (the qa-discovery audit, M8: seven
          // raw counter tiles led the section -- the brief's "group them into
          // a meaning"). Each figure keeps its definition one hover away, and
          // null is "this run never recorded it", never 0.
          <p className="run-funnel">
            <span title="the holders the scan read for this contract (top 50)">
              <b>{run.holders_read != null ? num(run.holders_read)
                : run.stages?.stage1_holders != null ? num(run.stages.stage1_holders) : "not recorded"}</b>{" "}
              top holders read</span>
            {" → "}
            <span title="freshie, dormant, whale — or $100K+ in the wallet, the holding or stablecoins">
              <b>{notableCount != null ? num(notableCount)
                : run.notable != null ? num(run.notable) : "not recorded"}</b> kept as top wallets</span>
            {run.usable != null ? (
              <span className="muted">
                {" "}(<span title="top wallets with enough history to judge">{num(run.usable)} with enough history to judge</span>,{" "}
                <span title="top wallets RayTrack has too few of its own sightings of to judge yet">
                  {run.needs_evidence != null ? num(run.needs_evidence) : "not recorded"} needing more evidence</span>)
              </span>
            ) : (
              <span className="muted" title="this run predates the usable / needs-evidence split, so this is the old combined count">
                {" "}({num(run.qualified)} not excluded — an older run)</span>
            )}
            <span className="muted">
              {" · "}<span title="a filter rejected these — exchange, pool, bot, dust">{num(run.excluded)} excluded by a filter</span>
              {" · "}<span title="under $100K in wallet, holding and stables, and not a freshie, dormant wallet or whale — never enriched">
                {run.not_notable != null ? num(run.not_notable) : "not recorded"} not notable</span>
              {" · "}<span title="profiled from RayTrack's records; their trade history is queued for reading">
                {run.enriched != null ? num(run.enriched) : "not recorded"} enriched</span>
            </span>
          </p>
          )}

          {run.wallet_check && (
            <WalletCheckPanel check={run.wallet_check} walk={isWalk(run)} />
          )}

          {/* A walk's page is its traders: none of the holder sections
              below (categories, candidates, track record, top wallets)
              exist for it -- they rendered "68 holders read, and none is a
              top wallet" over a list of traders. */}
          {!isWalk(run) && <>

          {/* Part 42: who the run found, and how much of the holder list it
              did NOT examine closely -- so "40 analysed" is never read as the
              whole population. Older runs recorded no cohorts and show none. */}
          {/* The three categories, first and clickable (.177): they were one
              sentence in a yellow note and a small toggle inside the table,
              and read as "no trace of whales, dormants and freshies". A tile
              filters the stored rows -- never a request, never a rescan. */}
          {(() => {
            const count = (k: Cat) => (k === "all"
              ? (notableCount ?? run.notable ?? rows.length)
              : catCounts?.[k] ?? rows.filter((r) => catsOf(r).includes(k)).length);
            // `replace`, as every filter in urlstate.ts is written: the tile
            // PUSHED, so Back walked through each category picked before it
            // left the page (found driving owner report B's flows).
            const pick = (k: Cat) => setParams((old) => {
              const n = new URLSearchParams(old);
              n.delete("scope");                 // one write: scope back to the notable list
              if (k === "all") n.delete("cat"); else n.set("cat", k);
              return n;
            }, { replace: true });
            const tiles = CAT_TILE;
            return (
              <div className="cat-tiles">
                {tiles.map(([k, icon, label]) => (
                  <button key={k} className={`cat-tile${cat === k && scope === "qualified" ? " active" : ""}`}
                          onClick={(e) => { holdScroll(e.currentTarget, readsBusy); pick(k); }}>
                    <span className={`cat-icon tone-${icon}`} aria-hidden="true" />
                    <span className="cat-name">{label}</span>
                    <b className="cat-count">{num(count(k))}</b>
                  </button>
                ))}
              </div>
            );
          })()}


          {/* The run's top wallets in five numbers, over the chosen window
              (asked: "average entry of holders, all wallets, average exit,
              RPNL, UPNL"). From RayTrack's ledger of their trades. */}
          {scope === "qualified" && records && (
            <div style={{ marginBottom: 10 }}>
              <div className="row" style={{ gap: 8, marginBottom: 6, alignItems: "center" }}>
                <Segmented label="Track record" value={recDays} onChange={heldWrite(setRecDays)} options={WINDOWS} />
                <span className="muted small">
                  from the trades RayTrack recorded for these {num(records.summary.wallets)} wallets ·{" "}
                  {num(records.summary.read)} with their history read
                  {records.summary.queued ? ` · ${num(records.summary.queued)} being read now` : ""}
                  {" "}· a <span className="src-tag">tagged</span> figure comes from the scan, not the ledger
                </span>
              </div>
              {/* The labels wrap here (the qa-discovery audit, L4: "AVG
                  ENTRY MC · THIS T…" at 375); the shared strip clamps them. */}
              <div className="kpi-strip rec-strip">
                <Kpi label="Avg entry MC · this token"
                     value={records.summary.avg_entry_mcap != null
                       ? usd(records.summary.avg_entry_mcap)
                       : <DataState state="not_measured" />}
                     hint={`over ${records.summary.entries} of ${records.summary.wallets} wallets (the ledger's entry, else the scan's first buy)`} />
                <Kpi label="Avg exit MC · this token"
                     value={records.summary.avg_exit_mcap != null ? usd(records.summary.avg_exit_mcap) : "no exits"}
                     hint={`over ${records.summary.exits} wallets that sold`} />
                <Kpi label={`RPNL · ${recDays}D`}
                     tone={(records.summary.realised_usd ?? 0) >= 0 ? "ok" : "bad"}
                     value={records.summary.realised_usd != null ? usd(records.summary.realised_usd) : "no graded sells"}
                     hint={`realised, summed over ${records.summary.realised_wallets} wallets with a sell of known cost`
                           + (records.summary.token_realised_usd != null
                              ? ` · this token, at the scan: ${usd(records.summary.token_realised_usd)} over ${records.summary.token_realised_wallets}`
                              : "")} />
                <Kpi label="UPNL · now"
                     tone={(records.summary.unrealised_usd ?? records.summary.token_unrealised_usd ?? 0) >= 0 ? "ok" : "bad"}
                     value={records.summary.unrealised_usd != null ? usd(records.summary.unrealised_usd)
                            : records.summary.token_unrealised_usd != null ? `${usd(records.summary.token_unrealised_usd)} · this token`
                            : "not priced"}
                     hint={records.summary.unrealised_usd != null
                           ? `unrealised, summed over ${records.summary.unrealised_wallets} wallets with a priced open position`
                           : `no ledger figure yet; their open positions on this token at the scan, over ${records.summary.token_unrealised_wallets ?? 0} wallets`} />
                <Kpi label={`Win rate · ${recDays}D`}
                     value={records.summary.win_rate != null ? `${records.summary.win_rate.toFixed(0)}%` : "no graded exits"}
                     hint={`${records.summary.graded} exits with a known cost`} />
              </div>
            </div>
          )}

          <Panel
            title={scope === "qualified"
              ? (cat === "all" ? "Top wallets" : catLabel(cat))
              : scope === "excluded" ? "Excluded wallets" : "Read, not notable"}
            note={scope === "qualified"
              ? `${total} top wallets: whales ($100K+), rich ($20K–$100K) — in the wallet, stables or any holding — and dormant and fresh wallets. A wallet is listed under every group it belongs to, so a dormant whale is under Whales and Dormants. Everything else under $20K is discarded.`
              : scope === "excluded"
                ? `${total} excluded — a filter rejected these`
                : `${total} read and not notable — no whale, fresh, dormant, early or cluster signal, so never enriched`}
            actions={
              <>
                <Segmented value={scope}
                           onChange={heldWrite((v) => setScope(v as "qualified" | "excluded" | "not_notable"))}
                           options={[["qualified", "Notable"], ["excluded", "Excluded"],
                                     ["not_notable", "Not notable"]]} />
                {/* The seven sorts the server implements. It pinned "rank"
                    with no control at all, so six of them were reachable
                    only by editing the URL. */}
                {(orders ?? []).length > 1 && (
                  <Segmented label="Sort" value={order} onChange={heldWrite(setOrder)}
                             options={(orders ?? []).map((k) =>
                               [k, ORDER_LABEL[k] ?? k] as [string, string])} />
                )}
                <button onClick={() => exportRun(run.id, rows)} disabled={!rows.length}
                        title="The rows on screen, as CSV">
                  Export {num(rows.length)}
                </button>
              </>
            }
          >
            {scope === "qualified" && legacy && (
              <div className="gap-note" style={{ marginBottom: 10 }}>
                Run #{run.id} was recorded before the top-wallet rule, so its rows carry no
                category. Shown through the rule ({legacy.rule}):{" "}
                <b>{num(legacy.hidden)}</b> stored row{legacy.hidden === 1 ? "" : "s"} could not
                prove {legacy.hidden === 1 ? "it qualifies" : "they qualify"} and {legacy.hidden === 1 ? "is" : "are"} hidden.{" "}
                <button className="primary" disabled={busy}
                        onClick={() => discover({ chain: run.chain, token: run.token })}>
                  {busy ? "scanning holders…" : "Re-run this contract"}
                </button>
              </div>
            )}
            {scope === "qualified" && cat !== "all" && (
              <p className="muted small" style={{ margin: "0 0 8px" }}>
                {cat === "whale" ? "Every wallet with $100K+ in the wallet, stables or any holding — dormant and fresh ones included."
                  : cat === "rich" ? "Every wallet with $20K–$100K in the wallet, stables or any holding — dormant and fresh ones included."
                  : cat === "dormant" ? "Every dormant wallet, whatever its size: how long each slept, when it woke, and how fast it bought after."
                  : "Every fresh wallet, whatever its size: how new each was when it bought, and what else it has done."}
              </p>
            )}
            {scope === "qualified" && cat !== "all" ? (
              <CategoryTable cat={cat} rows={rows.filter((r) => catsOf(r).includes(cat))} records={records}
                             run={run} onPeek={(w) => peek("wallet", w.chain, w.wallet)} />
            ) : scope === "qualified" ? (
              <Table
                head={["Wallet", "Win rate 30D", "Category", "Why it surfaced", "Is it good", "Position", "Worth",
                       "PnL here", "Entry MC", `Record · ${recDays}D`, "RPNL", "UPNL", "History", ""]}
                onRow={(i) => peek("wallet", rows[i].chain, rows[i].wallet)}
                empty={legacy
                  ? "No stored row of this older run proves it is a top wallet. Re-run the contract to apply the rule."
                  : `${num(run.holders_read ?? run.analysed)} holders read, and none is a top wallet (whale $100K+, rich $20K+, dormant or freshie).`}
                rows={rows.map((w) => {
                  const cats = catsOf(w);
                  const because = (w.token_metrics?.selected_because as string[] | undefined) ?? [];
                  const reasons = reasonsOf(w);
                  const why = reasons.length ? reasons : because.filter((b) => b.startsWith("top wallet"));
                  return [
                    <WalletLink key="w" chain={w.chain} address={w.wallet}
                                from={run ? `discovery:${run.id}` : "discovery"} />,
                    <WinRates key="wr" w={w} gm={records?.rows[w.wallet]?.gmgn_30d} />,
                    cats.length
                      ? <Badge key="c" tone="info">{comboOf(w)}{w.token_metrics?.scan?.entry_how === "airdrop" ? " · airdropped" : ""}</Badge>
                      : because.some((b) => b.startsWith("top wallet"))
                        ? <Badge key="c" tone="ok">top wallet</Badge>
                        : <span key="c" className="muted">not recorded</span>,
                    why.length
                      ? <span key="y" className="small">{why.slice(0, 2).join(" · ")}</span>
                      : <span key="y" className="muted small">no reason recorded</span>,
                    // A separate axis from the reason it surfaced: the
                    // wallet's own stored verdict, or "not assessed yet".
                    <StoredVerdictChips key="g" v={w.verdict} />,
                    usd((w.token_metrics?.usd as number) ?? null),
                    w.token_metrics?.scan?.worth_usd != null
                      ? usd(w.token_metrics.scan.worth_usd)
                      : <span key="wo" className="muted">not read</span>,
                    <PnlHere key="p" w={w} />,
                    ...recordCells(records?.rows[w.wallet], w),
                    <WalletRowActions key="a" chain={w.chain} address={w.wallet} />,
                  ];
                })}
              />
            ) : (
              <Table
                head={["Wallet", scope === "excluded" ? "Why excluded" : "State", "Reason", "Position"]}
                /* THE SERVER'S OWN WORDS for an exclusion code.
                   `/discovery/vocabulary` sends {code, label} for every one,
                   and its docstring says this tab is built from it because a
                   TypeScript copy stops matching the day a code is renamed.
                   The page fetched it and rendered the CODE instead, with a
                   single underscore replaced -- so NO_PRICED_HOLDING read as
                   "no_priced holding". */
                rows={rows.map((w) => [
                  <WalletLink key="w" chain={w.chain} address={w.wallet} />,
                  <Badge key="b" tone={scope === "excluded" ? "bad" : "muted"}
                         title={w.exclusion_code ?? undefined}>
                    {exclusionLabel(vocab, w.exclusion_code)}</Badge>,
                  <span key="r" className="small">{w.exclusion_reason ?? "no reason recorded"}</span>,
                  usd((w.token_metrics?.usd as number) ?? null),
                ])}
              />
            )}
          </Panel>

          {/* BELOW THE WALLETS (owner, 2026-10-29: "these dormants are way
              below. I want them to show up as I click dormant or whale or
              anything"): the candidate cards sat between the category
              tiles and the category's own list, so a click on Dormants
              showed the cards and the owner missed the list under them. */}
          {/* §32: "why this wallet?" is one of the most prominent things on
              the page, not something behind a click. */}
          {top.length === 0 && rows.some((r) => !r.excluded) && (
            <div className="gap-note">
              No wallet in this run has enough record to be a top candidate
              yet. The kept list above still has them, marked as thin.
            </div>
          )}
          {top.length > 0 && (
            <Panel title="Top candidates" note="why each one ranks — only wallets with enough record to judge">
              <div className="candidates">
                {top.map((w) => (
                  <div className="candidate" key={w.wallet}>
                    <div className="cand-head">
                      <span className="cand-rank">#{w.rank}</span>
                      <WalletLink chain={w.chain} address={w.wallet}
                                  from={run ? `discovery:${run}` : "discovery"} />
                      <Badge tone={LABEL_TONE[w.label ?? ""] ?? "muted"}>
                        {w.label ?? "—"}
                      </Badge>
                    </div>
                    <div className="cand-scores">
                      <span><em>Discovery</em><b><Score v={w.discovery_score ?? w.alpha_quality} /></b></span>
                      <span><em>Early</em><b><Score v={w.early_entry} /></b></span>
                      <span><em>Trust</em><b><Score v={w.trust_score} /></b></span>
                      <span><em>Automation</em><b><Score v={w.bot_score} /></b></span>
                      <span><em>Sample</em><b>{num(w.sample_size)}</b></span>
                      <span><em>Tokens</em><b>{num(w.token_metrics?.scan?.gmgn_tokens ?? null)}</b></span>
                      <span><em>Wealth</em><b>{usd(w.token_metrics?.scan?.worth_usd ?? null)}</b></span>
                    </div>
                    <h4 className="sub-head" style={{ margin: "8px 0 4px" }}>Why</h4>
                    <ul className="cand-why" style={{ display: "block" }}>
                      {(w.evidence?.alpha ?? []).slice(0, 5).map((e, i) => (
                        <li key={i}>✓ {e}</li>
                      ))}
                      {!(w.evidence?.alpha ?? []).length && <li className="muted">no reasons recorded</li>}
                    </ul>
                    {/* Cautions are shown, not hidden. A capped score with no
                        visible reason is a number somebody acts on. */}
                    {(w.evidence?.cautions ?? []).map((c, i) => (
                      <div className="cand-caution" key={i}>! {c}</div>
                    ))}
                    <h4 className="sub-head" style={{ margin: "8px 0 4px" }}>Missing evidence</h4>
                    <div className="small muted">
                      {(w.evidence?.missing ?? []).length
                        ? (w.evidence?.missing ?? []).join(", ")
                        : "nothing named — every input this score reads was present"}
                    </div>
                    {/* OPEN + ••• and Compare, never the full WalletActions
                        row: its eleven controls were 573px in a 356px card,
                        so card #1's "txt copy explorer compare" was drawn
                        under card #2's buttons and a phone scrolled the whole
                        page sideways to 613px (the qa-discovery audit, H1/H2).
                        The rest sit in the row menu, as on every table. */}
                    <div className="cand-actions">
                      <WalletRowActions chain={w.chain} address={w.wallet} />
                      <button className="tiny" title="compare the top candidates side by side"
                              onClick={() => nav(
                                `/admin/compare?w=${top.map((x) => `${x.chain}:${x.wallet}`).join(",")}`)}>
                        compare
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </Panel>
          )}

          </>}

          {/* .399: the same contract's top 30 TRADERS -- the wallets that
              made the most usually sold, which the holder list above cannot
              show. Walked in the background; keyed by run so its state
              starts fresh for each one. On a walk's own page it is the
              walk's rows. */}
          <TopTradersPanel key={run.id} runId={run.id} initial={run.top_traders ?? null} />
          </details>
          </div>
        </section>
      )}
      {!run && (
        <Panel title="Latest result">
          {/* Only the list's first page opens the latest by itself. */}
          <EmptyBlock
            title={recent[0] && !recentOffset ? "Opening the latest result…" : "No contract open."}
            why="Scan one above, or open one you scanned before — its good wallets from the play show here first, the rest of its wallets one click below them."
            action={recent[0] ? (
              <button onClick={() => openRun(recent[0].id)}>
                Open the latest: {nameOf(recent[0])}
              </button>
            ) : undefined} />
        </Panel>
      )}

      {/* 4. EVERY CONTRACT SCANNED BEFORE, once each: its saved result, in
          rows as cards (175.jpg) -- the contract, when, its status, its
          holders -- with what needs a person FOLDED into its status at the
          top (the redesign brief: "needs-attention items fold into the job /
          history status, not a separate wall"). */}
      <Panel
        title="Previously scanned"
        note="Every contract scanned from Telegram or here, once each — its latest holder scan that read holders (a newer try that failed or came back empty is shown beside it, never in its place; a scan's top-traders walk is opened from the scan). Open shows the stored result; Rescan reads the holders again (a new run — the old one is kept). Rescan all does that for every contract as one background job — holders, then top traders — with its progress above, even after a reload."
        actions={<>
          {/* QUEUE, NOT "ALL AT ONCE". The button says what it will do
              and how long it takes, because a press that starts 41
              provider reads should not be a surprise. RESCAN ALL (3.4) is
              ONE background job: holders again, then each top-traders walk
              behind every person's, one at a time; a contract rescanned
              recently with a complete result is skipped and said. */}
          <button disabled={queueBusy || pickedOk.length === 0}
                  title={"Rescan the ticked contracts as one background job, one at a time"
                    + (pickedRows.length > pickedOk.length
                      ? ` — ${num(pickedRows.length - pickedOk.length)} ticked on a chain that cannot be scanned now are left out`
                      : "")}
                  onClick={() => enqueue(false)}>
            Rescan {pickedOk.length || ""} selected
          </button>
          {/* NOT THE PAGE'S PRIMARY (the rd-discovery review, D8): idle,
              with the hero's Scan greyed for an empty field, a blue
              Rescan all was the strongest button on the page. The scan
              hero is the primary action; the history's is secondary. */}
          <button disabled={queueBusy || allListed + allFailed === 0}
                  title={`Rescan every previously scanned contract as one background job — one scan every ${
                    queue.data?.gap_seconds ?? 20}s, so it costs no burst; its holders, then its top traders. `
                    + `Also takes contracts whose every scan failed for a reason worth retrying (a used-up allowance, a refusal, a timeout). `
                    + `Skips unsupported chains, bad addresses, anything already queued, contracts whose top traders are still being walked, and contracts rescanned `
                    + (queue.data?.fresh_seconds != null
                      ? `in the last ${dur(queue.data.fresh_seconds)} with a complete result. `
                      : "recently with a complete result. ")
                    + `${jobIsLive(job) ? "A job is running: pressing again adds to it." : ""}`}
                  onClick={() => enqueue(true)}>
            {jobIsLive(job) ? "Add all to the job" : "Rescan all"} · {num(allListed + allFailed)}
          </button>
          <Pager offset={recentOffset} limit={HISTORY_PAGE}
                 total={recentTotal} onOffset={heldWrite(setRecentOffset)} />
        </>}
      >
        {/* NEEDS ATTENTION, FOLDED (the redesign): what failed or stopped
            short, its count by severity on ONE line -- the status -- and the
            list one click below it: what refuses a scan now, the tiles, each
            contract's sentence with its Rescan and the saved result, and the
            job's Retry. */}
        <div ref={attentionRef} className="results-anchor" />
        {(attention.length > 0 || nowBlocked.length > 0 || neverReadFailed
          || (showJob && !!job && !jobIsLive(job) && !!job.retryable)) && (
          <details className="attention-fold" ref={foldRef}>
            <summary>
              <AttentionLine items={attention} now={nowBlocked}
                             empty={neverReadFailed ? "The failed contracts could not be read just now"
                               : `Rescan job #${job?.id ?? ""} can be asked again`} />
            </summary>
            <div className="attention-body">
              <p className="attention-note">
                Needs attention: what failed or stopped short, most urgent first — each says what
                happened, whether a saved result was kept, and what to do.
              </p>
              {/* THE STATE NOW, once, before the tries (N3): what refuses a
                  scan at this moment, from the server's read of it -- the
                  tiles below count each listed contract against it. */}
              {nowBlocked.length > 0 && (
                <div className="attention-now">
                  {nowBlocked.map((b, i) => <BlockerBlock key={i} b={b} />)}
                </div>
              )}
              {attention.length > 0 && <AttentionSummary items={attention} now={nowBlocked} />}
              <JobFailures items={attention} job={showJob ? job : null} busy={queueBusy || busy}
                           onRetry={() => jobAction("retry")}
                           onRescan={(c, t) => discover({ chain: c, token: t })}
                           onOpenRun={(id) => openRun(id)} now={blockedNow} />
              {(neverRead?.total ?? 0) > (neverRead?.rows.length ?? 0) && (
                <p className="muted small">
                  and {num((neverRead?.total ?? 0) - (neverRead?.rows.length ?? 0))} more contracts whose every
                  scan failed — Rescan all takes the ones worth asking again, and{" "}
                  <Link to="/admin/scans?result=false">Scan History</Link> lists each try.
                </p>
              )}
              {neverReadFailed && (
                <div className="attention-partial">
                  <PartialBlock
                    title="The contracts whose every scan failed could not be read just now"
                    read={["each scanned contract's last try", ...(job ? ["the Rescan job"] : [])]}
                    failed={["the contracts whose every scan failed"]}
                    note={<>Any of them are missing from this list — it is not "none failed".{" "}
                      <Link to="/admin/scans?result=false">Scan History</Link> lists each failed try.</>}
                    onRetry={loadRecent} />
                </div>
              )}
            </div>
          </details>
        )}
        {/* Loading is a skeleton and a failed FIRST read is an error with a
            retry -- never the empty sentence, which is a claim that nothing
            was ever scanned. */}
        {/* WHAT RESCAN ALL TAKES, in words (L8: "Rescan all 12 + 4 failed"
            never said what the second number was), and what cannot be
            rescanned now, once for the list (H3) -- never per row. */}
        {recentState !== "loading" && recentState !== "error" && (allFailed > 0 || allHeld > 0 || blockedRows.length > 0) && (
          <p className="rescan-scope">
            Rescan all asks again for {num(allListed + allFailed)} contract{allListed + allFailed === 1 ? "" : "s"}
            {allFailed > 0 ? <>: {num(allListed)} listed here and {num(allFailed)} whose every scan
              failed (under Needs attention)</> : ""}.
            {blockedRows.map(([c, b]) => (
              <span key={c}>
                {" "}{CHAIN_WORD[c] ?? c}: {refusedWords(b)}, so its rows cannot be rescanned now
                {c in skipsNow ? " and Rescan all leaves them out" : " — Rescan all holds them until it resets"}.
              </span>
            ))}
          </p>
        )}
        {recentState === "loading" ? <Skeleton rows={5} /> : recentState === "error" ? (
          <ReadFailedBlock what="the scanned-contracts ledger" error={recentRead.error}
                           cause={recentRead.cause} onRetry={loadRecent} />
        ) : recent.length === 0 ? (
          // The read SUCCEEDED with no row. Contracts whose every scan
          // failed have none, so they are said, never "nothing scanned";
          // and a page past the last row is that, never an empty ledger.
          recentTotal > 0 ? (
            <EmptyBlock title="No contract on this page."
                        why={`The ledger holds ${num(recentTotal)}; the pager goes back to them.`}
                        at={recentRead.at} />
          ) : (
            <EmptyBlock
              title={failedOnly || (neverRead?.total ?? 0) ? "No contract has a saved result yet." : "Nothing scanned yet."}
              checked="every contract scanned from Telegram or here"
              why={failedOnly || (neverRead?.total ?? 0)
                ? "No scan has saved holders yet — the failed ones are under Needs attention, and Rescan all asks again for the ones worth retrying."
                : "Paste a contract above, or /scan one in Telegram."}
              at={recentRead.at} />
          )
        ) : <div className="ps-list"><Table
          // A COMPACT TABLE (the redesign brief, 2026-10-15: "SCAN HISTORY: a
          // clear compact table (symbol + short CA + chain, when, holders /
          // traders / good counts, status pill, Rescan)"; it SUPERSEDES the
          // rows-as-cards of the restructure's first pass, 90px a contract).
          // One line of figures a contract, its counts its run's OWN wallet
          // check (`found`, the latest result's numbers). Where the page is
          // too narrow for seven columns the SAME rows restack in CSS
          // (`.ps-list`): identity and status, then when, the counts and
          // Open / Rescan -- so the only actions never sit behind a sideways
          // scroll (M12) and no row is drawn twice.
          stickyFirst
          label="Previously scanned contracts"
          head={[
            <span key="all" className="ps-id-head">
              <input type="checkbox" aria-label="select every row"
                     checked={recent.length > 0
                       && recent.every((r) => picked.has(key(r)))}
                     onChange={(e) => setPicked(e.target.checked
                       ? new Set(recent.map(key)) : new Set())} />
              Token
            </span>,
            "Last scanned", "Holders", "Traders", "Good", "Status", ""]}
          align={[undefined, undefined, "right", "right", "right", undefined, "right"]}
          empty="Nothing scanned yet. Paste a contract above, or /scan one in Telegram."
          rows={recent.map((r) => {
            // ITS OUTCOME AS A STATUS PILL (3.2): the shown scan's -- a plain
            // complete read included now, so every row has one.
            const o = r.contract_outcome ?? r.outcome;
            const pill = r.walk_only
              ? <Badge tone={r.status === "done" ? "muted" : "bad"}>{r.status === "done" ? "walked" : r.status}</Badge>
              : !o ? <Badge tone={r.status === "done" ? "ok" : "bad"}>{r.status === "done" ? "complete" : r.status}</Badge>
                : <OutcomeBadge o={o} />;
            const f = r.found;
            // The column's word, drawn only where the row restacks (its
            // header is out of sight there): "Holders 3 of 3 read".
            const k = (word: string) => <span className="ps-k">{word}</span>;
            // A count the run's check could not give is a dash with its why
            // in a word under it (the full why on hover) -- never 0.
            const unknown = (word: string, why: string | null | undefined, short: string) => (
              <span className="ps-n ps-unknown" title={why ?? undefined}>
                {k(word)}<b className="muted">—</b><span className="ps-why">{short}</span>
              </span>
            );
            const noCount = "could not be counted just now — the contract's wallet check did not answer";
            return [
            <span key="t" className="ps-id">
              <input type="checkbox"
                     aria-label={`select ${r.symbol || r.token}`}
                     checked={picked.has(key(r))}
                     onChange={() => toggle(key(r))} />
              <span className="ps-who" title={r.token}>
                <span className="ps-sym">
                  {r.symbol ? <b>${r.symbol}</b> : <span className="muted">unnamed</span>}
                  {/* The result showing above, said beside its name -- on
                      the name's line, which is shorter than the address
                      line under it, so it never widens the column. */}
                  {run?.chain === r.chain && run?.token === r.token && (
                    <Badge tone="info">open above</Badge>)}
                </span>
                <span className="ps-sub">
                  <span className="mono">{r.token.slice(0, 4)}…{r.token.slice(-4)}</span>
                  <Chain chain={r.chain} />
                </span>
              </span>
            </span>,
            // WHEN, WHO ASKED AND HOW OFTEN, in one cell: the time ago (the
            // exact moment on hover), then Telegram and its user, or the
            // dashboard, and the scans of it when there was more than one.
            <span key="w" className="pair ps-when" title={stamp(r.started_at)}>
              <b>{ago(r.started_at)} ago</b>
              <span>{r.walk_only ? "Top traders walk"
                : r.source === "TELEGRAM"
                  ? <>Telegram · <Who r={r as unknown as LedgerRun} /></> : "Dashboard"}
                {(r.scans ?? 1) > 1 && (
                  <span title={r.walks ? `${r.walks} top-traders walk${r.walks === 1 ? "" : "s"} beside ${r.walk_only ? "no holder scan" : "these scans"}` : undefined}>
                    {" · "}{num(r.scans ?? 1)} {r.walk_only ? "walks" : "scans"}</span>
                )}</span>
            </span>,
            // A contract only ever WALKED was never holder-scanned: it has
            // no top wallets to rank, which is not "not ranked". The holders
            // it KEPT as notable, of the ones it read.
            r.walk_only
              ? <span key="n" className="ps-n ps-unknown" title="Only its top traders were walked; Rescan reads its holders">
                  {k("Holders")}<b className="muted">—</b><span className="ps-why">no holder scan</span>
                </span>
              : r.notable != null
                ? <span key="n" className="ps-n">
                    {k("Holders")}<b>{num(r.notable)}</b>
                    {r.holders_read != null && <span className="ps-of">of {num(r.holders_read)}</span>}
                  </span>
                : unknown("Holders", "Recorded before the top-wallet rule — rescan to rank", "not ranked"),
            // The token's top traders the run's check counts; a walk that has
            // not answered says why (still walking, not asked for, failed).
            !f ? unknown("Traders", noCount, "unavailable")
              : f.traders != null
                ? <span key="tr" className="ps-n">{k("Traders")}<b>{num(f.traders)}</b></span>
                : unknown("Traders", f.traders_why, TRADERS_SHORT[f.traders_why ?? ""] ?? "unknown"),
            // The good wallets among them, by the Good wallets rule -- the
            // latest result's own count for the contract open above.
            // A GOOD COUNT SAYS HOW MANY WERE JUDGED (owner, 2026-10-25: "how
            // is it no scan is giving any good wallet?"): most of a fresh
            // scan's wallets wait hours for their history read, so a bare 0
            // read as "none good". Nothing judged yet is a dash and
            // "N waiting"; otherwise the count "of N judged", the rest waiting.
            !f || f.good == null ? unknown("Good", noCount, "unavailable")
              : f.judged === 0 && (f.waiting ?? 0) > 0
                ? unknown("Good", waitWhy(f), waitWords(f))
                : <span key="g" className="ps-n" title={f.waiting ? waitWhy(f) : undefined}>
                    {k("Good")}<b className={f.good > 0 ? "ok" : undefined}>{num(f.good)}</b>
                    {f.judged != null && <span className="ps-of">of {num(f.judged)} judged</span>}
                    {f.waiting ? <span className="ps-why">{waitWords(f)}</span> : null}
                  </span>,
            // The pill, and a NEWER attempt that did not finish (refused,
            // timed out, or running now) beside it, so the row never passes
            // an old answer off as the latest read.
            <span key="s" className="ps-status">
              <span className="ps-pills">
                {pill}
                {!r.walk_only && o?.pending && <Badge tone="info" title={o.pending}>walking traders</Badge>}
              </span>
              {r.last_attempt && (
                <span className="contract-attempt small">
                  {r.last_attempt.status === "running"
                    ? <Badge tone="info" title={`started ${stamp(r.last_attempt.started_at)}`}>scanning now</Badge>
                    : r.last_attempt.outcome
                      ? <OutcomeBadge o={r.last_attempt.outcome} prefix="last try:" />
                      : <Badge tone="bad">last try: {r.last_attempt.status}</Badge>}
                  <span className="muted" title={stamp(r.last_attempt.started_at)}> {ago(r.last_attempt.started_at)} ago</span>
                </span>
              )}
            </span>,
            <span key="a" className="ps-acts">
              <button className="tiny" onClick={() => openRun(r.id)}>Open</button>
              {/* A fresh holder scan of the same contract: a new run, the old
                  one kept. It reads the holders again, so it is a button. */}
              <button className="tiny" disabled={busy || !!blockedNow?.[r.chain]}
                      title={blockedNow?.[r.chain]
                        ? `${refusedWords(blockedNow[r.chain]!)} — ${refusedWhy(blockedNow[r.chain]!)}`
                        : "Scan this contract's holders again, now"}
                      onClick={() => discover({ chain: r.chain, token: r.token })}>
                {busy && ca === r.token ? "scanning…" : "↻ Rescan"}
              </button>
            </span>,
            ];
          })}
        /></div>}
      </Panel>
    </>
  );
}

const TT_MOVING = (b: TTBlock | null | undefined) =>
  b?.state === "queued" || b?.state === "running"
  // An asked full read moves too: the panel follows it until it lands.
  || b?.full_history?.request?.state === "QUEUED"
  || b?.full_history?.request?.state === "RUNNING";

function held(r: TTRow): string {
  if (r.still_holding) return "holding";
  const s = r.hold_seconds;
  if (s == null) return "—";
  if (s >= 86400) return `${Math.round(s / 86400)}d`;
  if (s >= 3600) return `${Math.round(s / 3600)}h`;
  return `${Math.max(1, Math.round(s / 60))}m`;
}

/** The run's top-30 walk: its state (with why) and, once walked, its rows
 *  with each wallet's stored verdict. Shown from the run payload; it polls
 *  its own small route ONLY while the walk is queued or running, and stops
 *  when it ends -- a finished walk is a fixed record. */
function TopTradersPanel({ runId, initial }: { runId: number; initial: TTBlock | null }) {
  const nav = useNavigate();
  const [watch, setWatch] = useState(TT_MOVING(initial));
  const [last, setLast] = useState<TTBlock | null>(null);
  const live = useLive<TTBlock>(`/discovery/runs/${runId}/top-traders`, {
    skip: !watch, interval: REFRESH.active,
  });
  useEffect(() => {
    if (!live.data) return;
    setLast(live.data);
    if (!TT_MOVING(live.data)) setWatch(false);
  }, [live.data]);
  const d = last ?? initial;
  if (!d) return null;
  const others = d.state === "done" ? d.others ?? [] : [];
  // The others' own basis: a play stores a total only when its walk ranked
  // by one (a realised-only play has no total to show).
  const othersTotal = others.some((r) => r.total_usd != null || r.pnl_basis != null);
  const sym = d.symbol ? `$${d.symbol}` : "this token";
  const cov = d.coverage;
  const byTotal = d.rank_basis === "total"
    || d.rows.some((r) => r.pnl_basis != null || r.total_usd != null);
  // What the open bags were valued at, and when -- never just "the price".
  const valued = d.mark
    ? `${price(d.mark.usd)} a token (${d.mark.basis}${d.mark.ts ? `, to ${stamp(d.mark.ts)}` : ""})`
    : "the walk's price";
  // How THIS walk's pool was filled (`top_traders.pool_rule_of`).
  const interleaved = d.pool_rule === "interleaved";
  const takes = [
    d.by_total ? `${num(d.by_total)} by total` : "",
    d.realised_extra ? `${num(d.realised_extra)} by realised` : "",
    d.return_extra ? `${num(d.return_extra)} by return %` : "",
  ].filter(Boolean);
  const pickedBy = takes.length ? ` (${takes.join(", ")})` : "";
  // A PARTIAL walk ranks the most profitable IN WHAT IT READ (the Cali
  // report: "Top traders — 30 of top 30" over the newest 1,000 of at least
  // 10,000 transactions). Its title, note and lead say so in the server's
  // words (`scope`), never "top 30".
  const partial = d.state === "done" && isPartial(d.scope) ? d.scope : null;
  const floorUsd = d.rank_min_size_usd ?? null;
  const floorWords = floorUsd != null
    ? ` A trader whose priced position is under ${usd(floorUsd)} is counted, never ranked.` : "";
  return (
    <Panel
      title={`${d.is_walk ? "This walk's top traders" : "Top traders"}${d.rows.length
        // EXACTLY the pool (master prompt 2026-10-14, section 5): an
        // interleaved walk's rows ARE its top N -- "30 of top 30", or
        // fewer when the token had fewer traders with a P&L. An older
        // walk was a union of cuts and says so in its own numbers.
        ? (partial
          ? ` — ${num(d.rows.length)} ranked from a partial read`
          : interleaved
          ? ` — ${num(d.rows.length)} of top ${num(d.candidate_cap)}`
          : d.realised_extra || d.return_extra
            ? ` — top ${num(d.by_total ?? null)} by total${d.realised_extra ? ` + ${num(d.realised_extra)} by realised` : ""}${d.return_extra ? ` + ${num(d.return_extra)} by return %` : ""}`
            : ` — ${d.rows.length} of ${d.candidate_cap}`)
        : ""}`}
      note={byTotal
        ? (partial
          ? `The ${num(d.rows.length)} most profitable traders of ${sym} in what the walk read — not the token's top ${num(d.candidate_cap)}: ${partial.headline}. Taken in turn from the best by total P&L (realised plus the open bag valued at ${valued}), by realised, and by return % over ${usd(d.return_min_cost_usd ?? null)} of priced cost${pickedBy}.${floorWords} Each figure is shown apart; a paper gain is never counted as realised. Not its holders. Why a wallet was found is kept apart from whether it is good: "Is it good" is its own stored record.`
          : interleaved
          ? `${d.rows.length < d.candidate_cap ? `The ${num(d.rows.length)} traders of ${sym} with a P&L` : `The top ${d.candidate_cap} traders of ${sym}`} — ${poolWords(d.rows.length, d.candidate_cap)}, taken in turn from the best by total P&L (realised plus the open bag valued at ${valued}), by realised, and by return % over ${usd(d.return_min_cost_usd ?? null)} of priced cost${pickedBy}.${floorWords} Each figure is shown apart; a paper gain is never counted as realised. Not its holders. Why a wallet was found is kept apart from whether it is good: "Is it good" is its own stored record.`
          : `The ${d.candidate_cap} wallets that made the most trading ${sym}, by total P&L on it — realised plus the open bag valued at ${valued}, each shown apart; a paper gain is never counted as realised${d.by_total != null ? `, and the top ${d.realised_cap ?? d.candidate_cap} by realised were kept beside them (walked before the pool was exactly ${d.candidate_cap})` : ""}${d.return_extra ? `, and the best returns % over ${usd(d.return_min_cost_usd ?? null)} of priced cost` : ""}. Not its holders. Why a wallet was found is kept apart from whether it is good: "Is it good" is its own stored record.`)
        : `The ${d.candidate_cap} wallets that made the most trading ${sym}, by realised P&L on it — not its holders. Why a wallet was found is kept apart from whether it is good: "Is it good" is its own stored record.`}
      actions={!d.is_walk && d.walk_run_id ? (
        // The walk's own run page (its counts, its whole pool, its export
        // via Scan History). The Top traders tab lists good wallets now,
        // not walks (the 2026-10-14 report).
        <button onClick={() => nav(d.page)} title="This token's walk, on its own run page">
          Open the walk
        </button>
      ) : undefined}
    >
      <div className="small muted" style={{ marginBottom: 8 }}>
        {d.found_via ? <>Asked for by {d.found_via}</> : null}
        {d.requested_at ? <> · {stamp(d.requested_at)}</> : null}
        {d.reused ? <> · answered by a walk of the same token read in the last half hour</> : null}
        {d.walk_run_id ? <> · walk #{d.walk_run_id}</> : null}
        {/* Why 30 or 100 (`top_traders.pool_for`): a verified current cap,
            or the reason it fell back to the default. */}
        {d.pool?.why
          ? <> · {partial ? "pool of" : "top"} {num(d.pool.size ?? d.candidate_cap)}: {d.pool.why}</>
          : null}
      </div>
      {/* A full read replaced a partial walk on this scan, or this walk IS
          the full read of one (`_relink_deepened`): said, with the walk. */}
      {/* "In full" only over a walk that READ everything: a full read that
          met its ceiling read further and is still partial (the Cali
          review, D6) -- its notice below says so in the server's words. */}
      {d.deepened_from ? (
        <p className="small muted tt-deepened">
          {partial ? "Read further on request (still partial)" : "Read in full on request"} — it replaced the partial{" "}
          <Link to={`/admin/discovery?run=${d.deepened_from}`}>walk #{d.deepened_from}</Link>.
        </p>
      ) : null}
      {d.is_walk && d.deepens ? (
        <p className="small muted tt-deepened">
          The full read of the history asked on the partial{" "}
          <Link to={`/admin/discovery?run=${d.deepens}`}>walk #{d.deepens}</Link>.
        </p>
      ) : null}
      {d.state === "queued" && (
        <div className="gap-note">
          <Badge tone="warn">queued</Badge>{" "}
          {d.position ? <>#{num(d.position)} in line. </> : null}
          {d.sentence ?? d.why ?? "Waiting for the walk running now."} This updates by itself.
          {d.outcome && <TechDetails o={d.outcome} />}
        </div>
      )}
      {d.state === "running" && (
        <div className="gap-note">
          <Badge tone="warn">walking</Badge> Reading the token's history in the background… this updates by itself.
        </div>
      )}
      {d.state === "unsupported" && (
        <div className="gap-note">
          <Badge tone="muted">not on this chain</Badge> {d.why ?? "Top traders read Solana only."}
        </div>
      )}
      {d.state === "off" && (
        <div className="gap-note"><Badge tone="muted">off</Badge> {d.why}</div>
      )}
      {d.state === "not_requested" && (
        <p className="muted small">No walk was asked for: {d.why ?? "no reason was recorded"}.</p>
      )}
      {/* THE WALK'S FAILURE IN ITS SENTENCE (the Track D review, D7: the
          raw why was the message); the raw text only in technical details. */}
      {d.state === "failed" && (
        <NoticeBlock kind="walk-failed" tone="bad" icon="alert" className="outcome-notice"
                     title="The top-traders walk failed"
                     details={<TechDetails o={d.outcome ?? { code: "INTERNAL_ERROR", why: d.why }} />}>
          {d.sentence && <p className="sb-line">{d.sentence}</p>}
          <p className="sb-line sb-hint">
            A failed read is not a finding — nothing is said about who traded this token.
          </p>
        </NoticeBlock>
      )}
      {/* WHAT THE RANKING IS OVER leads a partial walk's table (the Cali
          report), with the one action that reads the rest. */}
      {partial && (
        <PartialRead scope={partial} floorUsd={floorUsd} dust={d.dust}
                     action={d.full_history
                       ? <FullHistoryAction runId={runId} fh={d.full_history}
                                            onAsked={() => { setWatch(true); live.reload(); }} />
                       : null} />
      )}
      {d.state === "done" && cov && (
        <p className="muted small" style={{ margin: "0 0 8px" }}>
          {cov.complete ? "Complete walk" : "Partial walk"} · {num(cov.transactions_read ?? null)} of{" "}
          {partial?.seen_floor ? "at least " : ""}
          {num(cov.signatures_seen ?? null)} transactions read · {num(cov.traders ?? null)} traders seen
          {d.measured != null ? <> · {num(d.measured)} with a P&amp;L</> : null}
          {byTotal && d.realised_count != null
            ? <> ({num(d.realised_count)} realised · {num(d.marked ?? null)} open bag marked)</> : null}
          {" · "}{num(d.rows.length)} ranked
          {d.dust ? <> · {num(d.dust)} under the {usd(floorUsd)} size floor (counted, not ranked)</> : null}
          {d.unmeasured ? <> · {num(d.unmeasured)} not ranked (no priced result or bag)</> : null}
          {d.strong != null ? <> · <b>{num(d.strong)}</b> strong plays</> : null}
          {!cov.complete ? " · a wallet whose trades fell in the unread part is absent, not unprofitable" : ""}
        </p>
      )}
      {d.state === "done" && (
        <Table
          dense
          stickyFirst
          label={others.length ? `Walk #${d.walk_run_id}'s top traders` : undefined}
          head={byTotal
            ? ["Wallet", "#", "P&L on token", "Realised", "Unrealised", "Realised return", "Held", "Size", "Play", "Is it good"]
            : ["Wallet", "#", "Realised on token", "Return", "Held", "Size", "Play", "Is it good"]}
          // With counted traders below, the empty table is said as the
          // TABLE's (its walk may have recorded them without storing rows:
          // the QA seed's reused walk did), never "no wallet has a result".
          empty={others.length
            ? `${d.walk_run_id ? `Walk #${d.walk_run_id}'s` : "This walk's"} table lists no wallet — the ${num(others.length)} counted on ${sym} are below.`
            // Every trader with a P&L was under the size floor: said as
            // that, never "no wallet has a result" (the Cali report).
            : d.dust
              ? `No trader in what was read had a real size: ${num(d.dust)} with a P&L, every one under the ${usd(floorUsd)} size floor (counted, not ranked).`
            : byTotal
              ? "No wallet has a realised result or a priced open bag on this token in what was read."
              : "No wallet has a realised result on this token in what was read."}
          rows={d.rows.map((r) => [
            <span key="w">
              <WalletLink chain={r.chain} address={r.wallet} from="Top Traders from Plays" />
              {r.found_as === "holder+trader" && (
                <Badge tone="info" title="This scan also kept it as a top holder">holder+trader</Badge>)}
            </span>,
            <span key="k">{r.rank ?? "—"}</span>,
            ...(byTotal ? [
              r.total_usd != null
                ? <b key="t" className={r.total_usd >= 0 ? "ok" : "bad"}
                     title={r.pnl_basis ? `made of: ${r.pnl_basis.replace("+", " + ")}` : undefined}>{usd(r.total_usd)}</b>
                : <span key="t" className="muted">not measured</span>,
              r.realised_usd != null
                ? <span key="p" className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</span>
                // "Nothing realised" only for a wallet that never sold; one
                // that sold with no priced result is UNKNOWN, never zero.
                : (r.realised_state ? r.realised_state === "unknown" : (r.sells ?? 0) > 0)
                  ? <span key="p" className="muted" title={r.realised_why ?? "it sold, but no sale could be priced against a known cost — realised is unknown, not zero"}>realised unknown</span>
                  : <span key="p" className="muted">nothing realised</span>,
              r.unrealised_usd != null
                ? <span key="u" className={r.unrealised_usd >= 0 ? "ok" : "bad"}
                        title={r.mark_usd != null ? `open bag valued at ${price(r.mark_usd)} a token${r.mark_ts ? ` (${stamp(r.mark_ts)})` : ""}` : undefined}>{usd(r.unrealised_usd)}</span>
                : r.open_unmarked
                  ? <span key="u" className="muted" title={r.unrealised_why ?? undefined}>not marked</span>
                  : <span key="u" className="muted">—</span>,
            ] : [
              r.realised_usd != null
                ? <b key="p" className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</b>
                : <span key="p" className="muted">not measured</span>,
            ]),
            r.return_pct != null
              ? <span key="r">{`${r.return_pct >= 0 ? "+" : ""}${r.return_pct.toFixed(0)}%`}</span>
              : <span key="r" className="muted">—</span>,
            <span key="h" className={r.still_holding ? "muted" : undefined}>{held(r)}</span>,
            r.invested_usd != null ? usd(r.invested_usd) : <span key="s" className="muted">unpriced</span>,
            r.strong === undefined
              ? <span key="g" className="muted">—</span>
              : <Badge key="g" tone={r.strong ? "ok" : "muted"} title={(r.strong_why ?? []).join("; ")}>
                  {r.strong ? "strong" : "not strong"}
                </Badge>,
            <StoredVerdictChips key="v" v={r.verdict} />,
          ])}
        />
      )}
      {/* THE REST OF WHAT THE COUNT COUNTS (the rd-discovery review, D2):
          "Top traders 4" opened onto a walk that listed none, because the
          count reads the token's traders from EVERY walk Discovery asked
          for (a re-walk moves them to the newer walk) and the table above
          is one walk's. These are the counted ones it lacks, each with the
          walk that ranked it -- the two together are the count. */}
      {others.length > 0 && (
        <div className="tt-others">
          <h3 className="tt-others-title">
            {num(others.length)} more counted on {sym}, not in this walk's table
          </h3>
          <p className="muted small">
            The scan's Top traders count is every top trader Discovery has recorded on {sym}, from
            every walk of it; these are the ones {d.walk_run_id ? `walk #${d.walk_run_id}'s` : "this walk's"} table
            does not list, each with the walk that recorded it.
          </p>
          <Table
            dense
            stickyFirst
            label={`Top traders of ${sym} not in this walk's table`}
            head={["Wallet", "Recorded by", "#", ...(othersTotal ? ["P&L on token", "Realised"] : ["Realised on token"]),
                   "Return", "Play", "Is it good"]}
            rows={others.map((r) => [
              <span key="w">
                <WalletLink chain={r.chain} address={r.wallet} from="Top Traders from Plays" />
                {r.found_as === "holder+trader" && (
                  <Badge tone="info" title="This scan also kept it as a top holder">holder+trader</Badge>)}
              </span>,
              r.walk_run_id
                ? <Link key="k" to={`/admin/discovery?run=${r.walk_run_id}`}>#{r.walk_run_id}</Link>
                : <span key="k" className="muted">—</span>,
              <span key="n">{r.rank ?? "—"}</span>,
              // A play stores no sale count: no realised figure is said as
              // not recorded here, never "nothing realised" (it may have sold).
              ...(othersTotal ? [
                r.total_usd != null
                  ? <b key="t" className={r.total_usd >= 0 ? "ok" : "bad"}
                       title={r.pnl_basis ? `made of: ${r.pnl_basis.replace("+", " + ")}` : undefined}>{usd(r.total_usd)}</b>
                  : <span key="t" className="muted">not measured</span>,
                r.realised_usd != null
                  ? <span key="p" className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</span>
                  : <span key="p" className="muted">not recorded</span>,
              ] : [
                r.realised_usd != null
                  ? <b key="p" className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</b>
                  : <span key="p" className="muted">not recorded</span>,
              ]),
              r.return_pct != null
                ? <span key="r">{`${r.return_pct >= 0 ? "+" : ""}${r.return_pct.toFixed(0)}%`}</span>
                : <span key="r" className="muted">—</span>,
              r.strong == null
                ? <span key="g" className="muted">—</span>
                : <Badge key="g" tone={r.strong ? "ok" : "muted"}>{r.strong ? "strong" : "not strong"}</Badge>,
              <StoredVerdictChips key="v" v={r.verdict} />,
            ])}
          />
        </div>
      )}
    </Panel>
  );
}

/** A wallet's win rate over 30D (large) with 60D / 90D beneath -- the Good
 *  list's position records. Owner, 2026-10-15: "add a column of winrate,
 *  30d, 60d, 90d ... for me to quickly check if it's a wallet worth
 *  watching". A window the ledger cannot answer is a dash with its why on
 *  hover; a failed read says so once, never 0%. */
function WinRates({ w, gm }: { w: DWallet; gm?: { win_rate: number | null; tokens?: number | null } | null }) {
  const r = w.windows;
  // EMPTY ACROSS CAs (owner, 2026-10-15): most scan wallets have only part
  // of their history read, and a full window refuses to answer from less.
  // Each slot is the full window when measured, else what the READ SPAN
  // showed labelled with its days ("62% · 41d"), else -- when RayTrack has
  // nothing at all -- GMGN's own 30 days, labelled GMGN. Never 0%.
  type Slot = { v: number; days?: number | null } | null;
  const slot = (h: string): Slot => {
    const x = r?.[h];
    if (!x) return null;
    if (x.state === "measured" && x.win_rate != null) return { v: x.win_rate };
    const p = x.partial;
    return p && p.win_rate != null ? { v: p.win_rate, days: p.days } : null;
  };
  const why = (h: string) => {
    const x = r?.[h];
    if (!x) return `${h.toUpperCase()}: not read`;
    if (x.state === "measured" && x.win_rate != null) {
      return `${h.toUpperCase()}: ${x.win_rate.toFixed(0)}% of ${x.graded ?? "?"} closed positions won`;
    }
    const s = slot(h);
    return s
      ? `${h.toUpperCase()}: only ${s.days ?? "?"} days of history read -- ${s.v.toFixed(0)}% won over those`
      : `${h.toUpperCase()}: ${x.why || "not measured"}`;
  };
  const tip = ["30d", "60d", "90d"].map(why).join("\n");
  const word = (s: Slot) => (s ? `${s.v.toFixed(0)}%${s.days ? ` · ${s.days}d` : ""}` : "—");
  const main = slot("30d"), s60 = slot("60d"), s90 = slot("90d");
  if (!main && !s60 && !s90) {
    if (gm && gm.win_rate != null) {
      return (
        <span className="stack" title={`RayTrack has no closed position read for this wallet yet.\nGMGN's own 30-day win rate, every token${gm.tokens != null ? ` (${gm.tokens} tokens)` : ""}.`}>
          <b className={gm.win_rate >= 50 ? "ok" : ""}>{gm.win_rate.toFixed(0)}%</b>
          <span className="muted small">GMGN 30D</span>
        </span>
      );
    }
    return <span className="muted" title={r === null ? "The win-rate read for this page did not answer." : tip}>—</span>;
  }
  return (
    <span className="stack" title={tip}>
      {main
        ? <b className={main.v >= 50 ? "ok" : ""}>{word(main)}</b>
        : <span className="muted">—</span>}
      <span className="muted small">60D {word(s60)} · 90D {word(s90)}</span>
    </span>
  );
}

/** One category's own evidence (hardening brief, Part 15). Only facts the
 *  scan read; a missing one says so. */
/** The coin's LIVE chart, in the result's right column (owner, 2026-10-16:
 *  the column sat empty under the good panel -- "fill that space with the
 *  current chart of the coin ... like realtime chart"). GeckoTerminal's
 *  embed of the coin's deepest pool: live, free, and no call of OURS -- the
 *  BROWSER finds the pool (DexScreener's public pairs list, once per run
 *  opened, never a poll) and loads the widget; the server spends nothing.
 *  DexScreener's own embed was tried first and never left "Loading pair".
 *  A refused lookup says so; "no pool listed" only when it answered empty;
 *  a chain neither charts draws nothing. */
const GT_SLUG: Record<string, string> = {
  solana: "solana", ethereum: "eth", base: "base", bnb: "bsc",
};
const DS_CHAIN: Record<string, string> = {
  solana: "solana", ethereum: "ethereum", base: "base", bnb: "bsc",
};

function TokenChart({ chain, token, symbol }: {
  chain: string; token: string; symbol?: string | null;
}) {
  const gt = GT_SLUG[chain], ds = DS_CHAIN[chain];
  // undefined = looking, null = the list answered with no pool.
  const [pool, setPool] = useState<string | null | undefined>(undefined);
  // When GeckoTerminal says the charted pool was created (its list's
  // `pool_created_at`); null when the pool came from DexScreener.
  const [born, setBorn] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!gt || !ds || !token) return;
    let gone = false;
    setPool(undefined);
    setBorn(null);
    setFailed(false);
    // GECKOTERMINAL'S OWN POOL LIST FIRST (owner, 2026-10-17: a Twin chart
    // read "No data here" -- DexScreener's deepest pair was Twin/PUMP on
    // PumpSwap, a pool GeckoTerminal draws no candles for). A pool GT lists,
    // in GT's own order, is one GT charts. DexScreener's pairs are the
    // fallback, a SOL / stablecoin quote before an exotic one.
    const json = (u: string) => fetch(u).then((r) =>
      (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))));
    const fromDs = () => json(`https://api.dexscreener.com/token-pairs/v1/${ds}/${encodeURIComponent(token)}`)
      .then((pairs: { pairAddress?: string; liquidity?: { usd?: number };
                      quoteToken?: { symbol?: string } }[]) => {
        const main = (p: { quoteToken?: { symbol?: string } }) =>
          /^(W?SOL|USDC|USDT|W?ETH|W?BNB)$/i.test(p.quoteToken?.symbol ?? "") ? 1 : 0;
        const best = (Array.isArray(pairs) ? pairs : []).filter((p) => p.pairAddress)
          .sort((x, y) => main(y) - main(x)
                || (y.liquidity?.usd ?? 0) - (x.liquidity?.usd ?? 0))[0];
        return best?.pairAddress ?? null;
      });
    json(`https://api.geckoterminal.com/api/v2/networks/${gt}/tokens/${encodeURIComponent(token)}/pools?page=1&sort=h24_volume_usd_desc`)
      .then((d: { data?: { attributes?: { address?: string; pool_created_at?: string };
                           relationships?: { dex?: { data?: { id?: string } } } }[] }) => {
        // NOT THE BONDING CURVE (owner, 2026-10-17: "it's showing the
        // pumpfun chart I think before bonding"): GeckoTerminal lists a
        // launchpad's curve as a pool, and just after graduation it can
        // still lead on 24h volume. A curve is charted only when the coin
        // has no other pool (it has not graduated).
        const pools = d?.data ?? [];
        const curve = (p: (typeof pools)[number]) =>
          /pump-?fun|launchlab|launchpad|dbc|bonding|moonshot|boop/i.test(
            p.relationships?.dex?.data?.id ?? "");
        const pick = pools.find((p) => !curve(p)) ?? pools[0];
        const at = Date.parse(pick?.attributes?.pool_created_at ?? "");
        if (!gone && pick && Number.isFinite(at)) setBorn(at);
        return pick?.attributes?.address ?? fromDs();
      })
      .catch(() => fromDs())
      .then((addr) => { if (!gone) setPool(addr ?? null); })
      .catch(() => { if (!gone) setFailed(true); });
    return () => { gone = true; };
  }, [gt, ds, token]);
  if (!gt || !ds || !token) return null;
  const light = document.documentElement.getAttribute("data-theme") === "light";
  const page = pool ? `https://www.geckoterminal.com/${gt}/pools/${pool}`
    : `https://dexscreener.com/${ds}/${encodeURIComponent(token)}`;
  // CANDLES SIZED TO THE POOL'S AGE (owner, 2026-10-29: "it's bugging" --
  // a $BUG chart an hour old drew four 15-minute candles against the right
  // edge of an empty chart). GeckoTerminal opens the embed at the asked
  // resolution whatever the history, so a young pool gets finer candles.
  const age = born == null ? null : Date.now() - born;
  const [res, resWords] = age == null || age >= 12 * 3_600_000 ? ["15m", "15-minute"]
    : age >= 2 * 3_600_000 ? ["5m", "5-minute"] : ["1m", "1-minute"];
  return (
    <Panel title="Live chart" note={`market cap, ${resWords} candles, updating live (GeckoTerminal)`}
           actions={<a className="button-link tiny" href={page} target="_blank"
                       rel="noreferrer noopener">Open full chart ↗</a>}>
      <div className="token-chart">
        {pool ? (
          <iframe key={`${gt}:${pool}:${light}:${res}`}
                  title={`${symbol ? `$${symbol}` : "Token"} live chart`}
                  src={`${page}?embed=1&info=0&swaps=0&grayscale=0&light_chart=${light ? 1 : 0}`
                       + `&chart_type=market_cap&resolution=${res}`}
                  loading="lazy" referrerPolicy="no-referrer" />
        ) : (
          <p className="muted small token-chart-note">
            {failed ? "The chart could not be loaded: the pool lookup did not answer."
              : pool === null ? "No trading pool is listed for this coin, so there is no chart yet."
              : "Finding the coin's pool…"}
          </p>
        )}
      </div>
    </Panel>
  );
}

function CategoryTable({ cat, rows, run, onPeek, records }: {
  cat: Cat; rows: DWallet[]; run: Run; onPeek: (w: DWallet) => void; records?: Records | null;
}) {
  const from = `discovery:${run.id}`;
  const pos = (w: DWallet) => (w.token_metrics?.usd as number | undefined) ?? null;
  const empty = `No ${catLabel(cat).toLowerCase()} among this run's top wallets.`;
  const wallet = (w: DWallet) => <WalletLink key="w" chain={w.chain} address={w.wallet} from={from} />;
  const actions = (w: DWallet) => <WalletRowActions key="a" chain={w.chain} address={w.wallet} />;
  // The entry MC, or what the wallet's entry actually was (.189: "entry not
  // priced in?"). The scan's price -- from the pool's candles, or from the buy
  // transaction itself when the candles do not reach it (a launch-curve buy)
  // -- then RayTrack's ledger once the wallet's history is read; an airdrop or
  // a transfer is said as one, never as a price that failed.
  const entry = (w: DWallet) => {
    const sc = w.token_metrics?.scan ?? {};
    if (sc.entry_mcap != null) {
      return <span key="e" title={sc.entry_price_basis === "the buy" ? "priced from its own buy transaction" : "the pool's price at its first buy"}>
        {usd(sc.entry_mcap)}</span>;
    }
    const led = records?.rows[w.wallet];
    if (led?.entry_mcap != null && led.entry_from === "ledger") {
      return <span key="e" title="from its trade history">{usd(led.entry_mcap)}</span>;
    }
    if (sc.entry_how === "airdrop") return <span key="e" className="chip">airdropped</span>;
    if (sc.entry_how === "transfer") {
      return <span key="e" title={sc.entry_from ? `sent by ${sc.entry_from}` : undefined}>received, not bought</span>;
    }
    return <span key="e" className="muted small"
                 title="The pool's price history does not reach this buy (usually an early buy on the launch curve). Scans from .189 price it from the buy transaction itself; this run is older.">
      {sc.entry_miss ?? "early buy, not priced"}</span>;
  };
  // The "Also" column only when some wallet in the table has something to say.
  const withAlso = rows.some((w) => alsoOf(w, cat));
  const also = (w: DWallet) => <span key="z" className="small">{alsoOf(w, cat)}</span>;
  const cols = (head: string[], cells: (w: DWallet) => ReactNode[]) => (
    <Table
      head={[head[0], "Win rate 30D", ...(withAlso ? ["Also"] : []), ...head.slice(1)]}
      onRow={(i) => onPeek(rows[i])} empty={empty}
      rows={rows.map((w) => {
        const c = cells(w);
        return [c[0], <WinRates key="wr" w={w} gm={records?.rows[w.wallet]?.gmgn_30d} />, ...(withAlso ? [also(w)] : []), ...c.slice(1)];
      })}
    />
  );
  if (cat === "whale" || cat === "rich") {
    return cols(["Wallet", "Holding", "Wallet value", "Entry MC", "MC at scan", "PnL here", "Why", ""], (w) => [
      wallet(w),
      <Fact key="p" v={pos(w) != null ? usd(pos(w)) : null} />,
      <Fact key="v" v={w.token_metrics?.scan?.worth_usd != null ? usd(w.token_metrics.scan.worth_usd) : null} />,
      entry(w),
      <Fact key="m" v={typeof run.token_context?.mcap === "number" ? usd(run.token_context.mcap as number) : null} />,
      <PnlHere key="pnl" w={w} />,
      <span key="y" className="small">{reasonsOf(w).find((r) => /hold|worth|\$/.test(r)) ?? reasonsOf(w)[0] ?? "no reason recorded"}</span>,
      actions(w),
    ]);
  }
  if (cat === "dormant") {
    return cols(["Wallet", "Silent for", "Last active", "Woke → bought", "Bought", "Holding", "Entry MC", "PnL here", ""], (w) => {
      const sc = w.token_metrics?.scan ?? {};
      const gap = sc.dormant_gap_sec ?? (sc.dormant_gap_days != null ? sc.dormant_gap_days * 86400 : null);
      return [
        wallet(w),
        <Fact key="g" v={gap != null ? dur(gap) : null} missing="gap not measured" />,
        <Fact key="l" v={sc.last_active_before_ts ? stamp(sc.last_active_before_ts) : null} missing="older run" />,
        <Fact key="k" v={sc.woke_sec != null ? (sc.woke_sec === 0 ? "bought first" : dur(sc.woke_sec)) : null} missing="older run" />,
        <Fact key="b" v={sc.entry_ts ? stamp(sc.entry_ts) : null} />,
        <Fact key="p" v={pos(w) != null ? usd(pos(w)) : null} />,
        entry(w),
        <PnlHere key="pnl" w={w} />,
        actions(w),
      ];
    });
  }
  return cols(["Wallet", "Age at buy", "First activity", "Bought", "Transactions", "Holding", "Entry MC", "PnL here", ""], (w) => {
    const sc = w.token_metrics?.scan ?? {};
    const age = sc.first_tx_ts && sc.entry_ts ? Math.max(0, sc.entry_ts - sc.first_tx_ts) : null;
    const first = sc.entry_how === "airdrop" ? "airdropped first" : sc.entry_how === "transfer" ? "received first" : "bought first";
    return [
      wallet(w),
      <Fact key="a" v={age != null ? (age < 60 ? first : dur(age)) : null} missing="older run" />,
      <Fact key="f" v={sc.first_tx_ts ? stamp(sc.first_tx_ts) : null} missing="older run" />,
      <Fact key="b" v={sc.entry_ts ? stamp(sc.entry_ts) : null} />,
      <Fact key="t" v={sc.tx_count != null ? num(sc.tx_count) : null} />,
      <Fact key="p" v={pos(w) != null ? usd(pos(w)) : null} />,
      entry(w),
      <PnlHere key="pnl" w={w} />,
      actions(w),
    ];
  });
}

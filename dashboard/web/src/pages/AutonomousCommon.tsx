// The words the autonomous pages agree on. NOT a page -- nothing routes here.
//
// Seven pages read one engine, and the alternative to this file is seven
// spellings of WATCHING and seven ideas of what INSUFFICIENT_EVIDENCE looks
// like. That is the failure `autonomous/contract.py` exists to prevent on the
// Python side, one language further out; every constant below is a mirror of
// that file and a rename there is a grep for the same word here.
//
// Three rules this file enforces for all seven pages:
//
//   1. A value the engine did not measure renders as its REASON, never as 0
//      and never as a blank cell. The engine's data states are a superset of
//      the dashboard's nine words, so `DataFlag` maps the ones that match and
//      says the other two out loud rather than rounding them to the nearest.
//   2. An unread list and an empty one are different answers. The API returns
//      `total: null` for "the store did not answer" and `0` for "there is
//      genuinely nothing", and `Rows` is the one place that difference is
//      turned into words -- because a table that prints "nothing recorded"
//      over a failed query is the blank-defaulted-to-zero bug with a
//      sentence on it.
//   3. A status the server sends that is not in a list here still RENDERS.
//      Tone tables fall back to muted and words fall back to the raw string:
//      a row must never disappear because the frontend has not been taught a
//      new state, which is how a filter comes to hide the rows it was opened
//      to find. The API surfaces those words itself (`unknown_states`), and
//      `Unknown` puts them on screen.

import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  Badge, Chain, DataState, Dot, WalletLink, short, type State,
} from "../lib/ui";

// --------------------------------------------------------------- routes --

export const AUTO = "/admin/autonomous";
/** The API base, under the one `lib/api.ts` already prefixes. */
export const API = "/autonomous";

// ------------------------------------------------------------ vocabulary --
//
// Mirrors of `autonomous/contract.py`, used only as the FALLBACK for a filter
// control: every list route sends its own vocabulary (`statuses`, `kinds`,
// `types`, `reasons`) and the server's copy wins, so a word added in Python
// appears here without a frontend change.

export const EVENT_STATES = ["NEW", "FILTERED", "PROMOTED"];

export const WATCHER_STATES = [
  "ACTIVE", "PAUSED", "DEGRADED", "ERROR", "DISABLED", "EXPIRED",
];

export const WATCHER_KINDS = [
  "POOL", "DEPLOYMENT", "TOKEN", "WALLET", "FUNDING", "CLUSTER", "BEHAVIOR",
  "PERFORMANCE",
];

export const INVESTIGATION_STATES = [
  "OBSERVED", "QUEUED", "INVESTIGATING", "EVIDENCE_FOUND",
  "INSUFFICIENT_EVIDENCE", "WATCHING", "CONFIRMED", "ALERTED",
  "OUTCOME_TRACKING", "COMPLETED", "FAILED",
];

export const REASONS = [
  "NEW_POOL", "NEW_DEPLOYMENT", "INTERESTING_DEPLOYER", "KNOWN_WHALE",
  "KNOWN_FRESHIE", "DORMANT_REENTRY", "UNUSUAL_FUNDING", "CLUSTER_FORMATION",
  "BEHAVIOR_CHANGE", "LIQUIDITY_ANOMALY", "EARLY_BUYER_PATTERN",
  "SMART_MONEY_LIKE_ACTIVITY", "HISTORICAL_PATTERN_MATCH",
];

export const EVENT_TYPES = [
  "TOKEN_CREATED", "DEPLOYMENT", "POOL_CREATED", "POOL_UPDATED",
  "LIQUIDITY_ADDED", "LIQUIDITY_REMOVED", "BUY", "ADD", "DCA", "SELL", "EXIT",
  "TRANSFER", "FUNDING", "WHALE_BUY", "FRESHIE_BUY", "DORMANT_REENTRY",
  "CLUSTER_ACTIVITY", "COORDINATED_ACTIVITY", "BEHAVIOR_CHANGE",
  "LARGE_HOLDER_CHANGE", "SMART_MONEY_LIKE_ACTIVITY",
];

/** The states an investigation may still change from. Mirrors OPEN_STATES. */
export const OPEN_STATES = [
  "OBSERVED", "QUEUED", "INVESTIGATING", "EVIDENCE_FOUND",
  "INSUFFICIENT_EVIDENCE", "WATCHING", "CONFIRMED", "OUTCOME_TRACKING",
];

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

/** UPPER_SNAKE as a sentence, for anything a tone table has no entry for. */
export const words = (v: string | null | undefined, fallback = "—"): string =>
  v === null || v === undefined || v === ""
    ? fallback
    : String(v).replace(/_/g, " ").toLowerCase();

const INVESTIGATION_TONE: Record<string, Tone> = {
  OBSERVED: "muted",
  QUEUED: "info",
  INVESTIGATING: "info",
  EVIDENCE_FOUND: "ok",
  // Deliberately NOT a warning. Insufficient evidence is the engine refusing
  // to conclude, which is the behaviour this subsystem is judged on -- painting
  // it amber would send an operator hunting a fault that is a correct answer.
  INSUFFICIENT_EVIDENCE: "muted",
  WATCHING: "info",
  CONFIRMED: "ok",
  ALERTED: "ok",
  OUTCOME_TRACKING: "info",
  COMPLETED: "muted",
  FAILED: "bad",
};

const WATCHER_TONE: Record<string, Tone> = {
  ACTIVE: "ok",
  PAUSED: "warn",
  DEGRADED: "warn",
  ERROR: "bad",
  DISABLED: "muted",
  EXPIRED: "muted",
};

const DECISION_TONE: Record<string, Tone> = {
  IGNORE: "muted",
  MONITOR: "info",
  INVESTIGATE: "info",
  WATCH: "info",
  ALERT: "ok",
  BLOCKED: "bad",
  INSUFFICIENT_EVIDENCE: "muted",
};

const EVENT_STATE_TONE: Record<string, Tone> = {
  NEW: "info",
  // Filtered is not a failure: it is the cheap gate doing its job, and the
  // count of it is how an operator sees the engine is not opening an
  // investigation per event.
  FILTERED: "muted",
  PROMOTED: "ok",
};

export function InvestigationState({ status }: { status: string | null | undefined }) {
  const s = status ?? "";
  return (
    <Badge tone={INVESTIGATION_TONE[s] ?? "muted"}
           title={OPEN_STATES.includes(s) ? "Still open — this can still change."
             : "Closed — the engine has stopped working on this."}>
      {words(s, "no state")}
    </Badge>
  );
}

export function WatcherState({ status }: { status: string | null | undefined }) {
  return (
    <Badge tone={WATCHER_TONE[status ?? ""] ?? "muted"}
           title={status === "DEGRADED"
             ? "Still answering, but one of its sources is failing. Not the same as stopped."
             : undefined}>
      {words(status, "no state")}
    </Badge>
  );
}

export function Decision({ decision }: { decision: string | null | undefined }) {
  if (!decision)
    return <span className="muted small">not decided yet</span>;
  return (
    <Badge tone={DECISION_TONE[decision] ?? "muted"}>{words(decision)}</Badge>
  );
}

export function EventState({ state, why }: {
  state: string | null | undefined;
  /** The reason the filter gave. A FILTERED row without one is a gap. */
  why?: string | null;
}) {
  return (
    <Badge tone={EVENT_STATE_TONE[state ?? ""] ?? "muted"}
           title={why ?? undefined}>
      {words(state, "no state")}
    </Badge>
  );
}

// ------------------------------------------------------------ data state --

/** The engine's data states that the dashboard already has a word for. */
const AS_DASHBOARD: Record<string, State> = {
  CURRENT: "live",
  STALE: "stale",
  NOT_MEASURED: "not_measured",
  INSUFFICIENT_DATA: "insufficient",
  UNKNOWN: "unknown",
  UNAVAILABLE: "unavailable",
  NOT_APPLICABLE: "not_applicable",
};

/**
 * One of the engine's data states, said in the dashboard's own vocabulary.
 *
 * OBSERVED and NOT_COMPUTED have no entry in §18's nine words and are NOT
 * rounded into one: "we saw this happen" and "we measured this" are different
 * claims, and NOT COMPUTED is not NOT MEASURED -- the input exists, nothing
 * has run over it yet. Forcing either into a neighbouring word is exactly the
 * kind of quiet overstatement this component exists to stop.
 */
export function DataFlag({ state, note }: {
  state: string | null | undefined;
  note?: string | null;
}) {
  const s = (state ?? "").toUpperCase();
  const known = AS_DASHBOARD[s];
  if (known) return <DataState state={known} note={note ?? undefined} />;
  if (s === "OBSERVED")
    return (
      <Badge tone="muted"
             title={note ?? "What the engine saw happen. A record of an event, not a measurement of a value."}>
        OBSERVED
      </Badge>
    );
  if (s === "NOT_COMPUTED")
    return (
      <Badge tone="muted"
             title={note ?? "The inputs exist; nothing has computed this yet. It is not zero, and it is not a failed read."}>
        NOT COMPUTED
      </Badge>
    );
  if (!s) return <DataState state="unknown" note={note ?? undefined} />;
  return (
    <Badge tone="muted"
           title={note ?? "A data state this page has not been taught. Shown as sent."}>
      {words(s)}
    </Badge>
  );
}

/** SUPPORTED / PARTIAL / UNAVAILABLE, from the contract's capability words. */
export function Capability({ state, why }: {
  state: string | null | undefined;
  why?: string | null;
}) {
  const s = (state ?? "").toUpperCase();
  const tone: Tone = s === "SUPPORTED" ? "ok" : s === "PARTIAL" ? "info"
    : s === "NOT_APPLICABLE" ? "muted" : "warn";
  return <Badge tone={tone} title={why ?? undefined}>{words(s, "unknown")}</Badge>;
}

// ---------------------------------------------------------------- pieces --

/**
 * The engine's off switch, said before any figure derived from it.
 *
 * AUTONOMOUS_ENGINE=0 is a first-class state, not a fault. But a page of
 * counters above a stopped worker reads as live activity, and the counts ARE
 * real -- they are simply the state the engine left behind. Saying so is the
 * difference between an operator who knows nothing is moving and one who
 * spends an hour wondering why the numbers never change.
 */
export function EngineOff({ engine }: {
  engine: { enabled: boolean; env?: string; note?: string; why?: string | null }
    | null | undefined;
}) {
  if (!engine || engine.enabled !== false) return null;
  return (
    <div className="gap-note">
      <b>The autonomous engine is switched off</b>
      {engine.env ? <> (<code>{engine.env}</code>)</> : null}. Nothing is being
      observed, investigated or decided right now. Everything below is the
      state the engine left behind when it last ran — real, and not moving.
      {engine.why ? ` ${engine.why}` : engine.note ? ` ${engine.note}` : ""}
    </div>
  );
}

/**
 * Words found in a column that the contract does not contain.
 *
 * The API goes looking for these on purpose. `status='done'` was a spelling no
 * writer produced and six readers filtered on, and it survived for months
 * because nothing ever showed anybody which words were actually in the column.
 * An empty list here is the normal case and renders as nothing.
 */
export function Unknown({ words: found, what }: {
  words: string[] | undefined;
  what: string;
}) {
  if (!found?.length) return null;
  return (
    <div className="gap-note">
      <b>Words in {what} that the contract does not define:</b>{" "}
      {found.map((w) => <code key={w}>{w}</code>)}. Either a writer is spelling
      a state the readers do not filter on, or the vocabulary has moved and
      this page has not. Rows holding them are counted and shown, never hidden.
    </div>
  );
}

/** A subsystem card, the same shape the Health page uses for its services. */
export function Svc({ name, status, why, foot }: {
  name: string;
  status: string;
  why: string;
  foot?: ReactNode;
}) {
  const tone =
    status === "HEALTHY" || status === "OK" || status === "SUPPORTED"
      || status === "CURRENT" || status === "ok" ? "ok"
      : status === "DEGRADED" || status === "PARTIAL" || status === "STALE" ? "warn"
        : status === "OFF" || status === "NOT_APPLICABLE"
          || status === "NOT_MEASURED" || status === "OBSERVED" ? "muted"
          : "bad";
  return (
    <div className={`svc svc-${tone}`}>
      <div className="svc-head">
        <Dot tone={tone === "muted" ? "off" : tone} />
        <b>{name}</b>
        <Badge tone={tone === "muted" ? "muted" : tone}>{words(status)}</Badge>
      </div>
      <p className="muted small">{why}</p>
      {foot}
    </div>
  );
}

/**
 * Whatever an investigation or an event is ABOUT, as a link to the page that
 * owns it.
 *
 * The engine holds no token page and no wallet page of its own, and it must
 * not grow one: every subject here already has a page elsewhere in this
 * dashboard, and a second one would be the second opinion the whole boundary
 * exists to prevent. A pool has no page anywhere, so it is shown as what it
 * is -- an address -- rather than linked somewhere wrong.
 *
 * A STORED DEPLOYMENT SUBJECT IS A TOKEN ADDRESS, and the deployment page it
 * used to open no longer exists. Those rows are still in `autonomous_events`,
 * so the word stays in the vocabulary and the link goes to the token page
 * rather than to a route that would render "No page here".
 */
export function Subject({ kind, id, chain, symbol }: {
  kind: string | null | undefined;
  id: string | null | undefined;
  chain: string | null | undefined;
  symbol?: string | null;
}) {
  if (!id) return <span className="muted">no subject recorded</span>;
  const k = (kind ?? "").toUpperCase();
  const c = chain ?? "";
  if (k === "WALLET" && c)
    return <WalletLink chain={c} address={id} from="autonomous" />;
  if ((k === "TOKEN" || k === "CONTRACT" || k === "DEPLOYMENT") && c)
    return (
      <Link className="entity" to={`/admin/tokens/${c}/${id}`}>
        {symbol ? `$${symbol}` : short(id, 8, 4)}
      </Link>
    );
  return (
    <span className="mono" title={`${words(k, "subject")} ${id}`}>
      {short(id, 8, 4)}
    </span>
  );
}

/** Subject plus its chain, the pairing every list repeats. */
export function SubjectCell({ kind, id, chain, symbol }: {
  kind: string | null | undefined;
  id: string | null | undefined;
  chain: string | null | undefined;
  symbol?: string | null;
}) {
  return (
    <span>
      <Subject kind={kind} id={id} chain={chain} symbol={symbol} />{" "}
      {chain ? <Chain chain={chain} /> : null}
    </span>
  );
}

/** A link to one investigation, by id. */
export function InvestigationLink({ id, children }: {
  id: number | null | undefined;
  children?: ReactNode;
}) {
  if (!id) return <span className="muted">—</span>;
  return (
    <Link className="entity" to={`${AUTO}/investigations/${id}`}>
      {children ?? `#${id}`}
    </Link>
  );
}

/**
 * "in 4m" / "due — 2m late" / why there is no next check.
 *
 * A blank next-check column was read as "nothing scheduled" on rows that were
 * simply finished, so closed work says so and only an OPEN row can be overdue.
 */
export function NextCheck({ at, status }: {
  at: number | null | undefined;
  status?: string | null;
}) {
  const open = status === undefined || status === null || OPEN_STATES.includes(status);
  if (!open) return <span className="muted">done — nothing scheduled</span>;
  if (!at) return <span className="muted">not scheduled</span>;
  const left = at - Math.floor(Date.now() / 1000);
  const word = (s: number) =>
    s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m`
      : s < 86400 ? `${Math.floor(s / 3600)}h` : `${Math.floor(s / 86400)}d`;
  if (left <= 0) return <span className="warn">due — {word(-left)} late</span>;
  return <span>in {word(left)}</span>;
}

/**
 * Cost as spent-of-budget.
 *
 * Cost here is provider CALLS, not money: this project runs on free tiers and
 * a dollar figure would be an invention. What it is really measuring is how
 * much of a key's allowance one investigation is allowed to spend.
 */
export function Cost({ spent, budget }: {
  spent: number | null | undefined;
  budget: number | null | undefined;
}) {
  if (spent == null) return <DataState state="not_measured" />;
  if (!budget)
    return <span title="No budget set for this investigation.">{spent}</span>;
  const over = spent >= budget;
  return (
    <span className={over ? "warn" : ""}
          title={over ? "Budget spent — this investigation will make no further provider calls."
            : `${spent} of ${budget} provider calls used`}>
      {spent}/{budget}
    </span>
  );
}

// ------------------------------------------------------------- envelopes --

/** The list envelope every autonomous list route returns (`_page`). */
export interface Page<T> {
  rows: T[];
  /** null when the store did not answer. NOT 0 — the difference is the point. */
  total: number | null;
  limit: number;
  offset: number;
  data_state: string;
  why?: string | null;
}

/**
 * The three things a list can be, kept apart.
 *
 * UNREAD is not EMPTY. The API answers `total: null` when the durable store
 * did not reply, and a table that printed its ordinary "nothing recorded yet"
 * over that would be making a claim about the chain out of a database
 * timeout. The page supplies its own explanation of a genuine zero; this
 * supplies the one for a failure, because no page should have to remember to.
 */
export function Rows<T>({ doc, empty, children }: {
  doc: Page<T>;
  empty: ReactNode;
  children: (rows: T[]) => ReactNode;
}) {
  if (doc.total === null)
    return (
      <div className="gap-note">
        <b>This list could not be read.</b>{" "}
        {doc.why ?? "The durable store did not answer."} It is unread, not
        empty — nothing here says anything about what the engine has or has
        not seen.
      </div>
    );
  if (!doc.rows?.length) return <>{empty}</>;
  return <>{children(doc.rows)}</>;
}

/** Filter options from the server's own vocabulary, with a fallback. */
export const options = (
  served: string[] | undefined,
  fallback: string[],
  allLabel = "ALL",
): [string, string][] => [
  ["", allLabel],
  ...(served?.length ? served : fallback).map((v) => [v, v] as [string, string]),
];

// ----------------------------------------------------------------- types --
//
// Loose in the same way `lib/api.ts` is loose, and for the same reason: the
// API is the source of truth for these shapes and a second full definition
// here is one that drifts. What IS pinned is every field a page reads, and
// each is spelled exactly as the SQL column it comes from -- a field-name
// mismatch renders as a column of dashes, which is indistinguishable from the
// dash convention telling the truth.

export interface Counts { [key: string]: number }

export interface Overview {
  engine: { enabled: boolean; env: string; note: string };
  window_hours: number;
  events: {
    total: number | null;
    in_window: number | null;
    by_state: Counts | null;
    unknown_states: string[];
    last_observed_at: number | null;
    last_event_ts: number | null;
    data_state: string;
  };
  watchers: {
    total: number | null;
    by_status: Counts | null;
    unknown_statuses: string[];
    data_state: string;
  };
  investigations: {
    total: number | null;
    open: number | null;
    by_status: Counts | null;
    unknown_statuses: string[];
    next_check_at: number | null;
    checkpoints: number | null;
    data_state: string;
  };
  signals: {
    reached_signal: number | null;
    handed_to_the_alert_gate: number | null;
    note: string;
  };
  cost: { spent: number | null; budget: number | null; unit: string;
          /** The sentence under the panel. It used to be read off
           *  `signals.note`, which no route sends. */
          note?: string };
  data_state: string;
  why: string | null;
}

export interface WatcherRow {
  watcher_id: string;
  name: string;
  kind: string;
  scope_type: string;
  scope_id: string | null;
  chain: string | null;
  source: string | null;
  venue: string | null;
  event_types: string[];
  status: string;
  priority: number | null;
  cooldown_s: number | null;
  created_at: number;
  updated_at: number | null;
  last_seen_at: number | null;
  last_error: string | null;
  next_check: number | null;
  events_seen: number | null;
}

export interface EventRow {
  id: number;
  event_key: string;
  chain: string;
  event_type: string;
  ts: number;
  observed_at: number | null;
  block_or_slot: number | null;
  tx_hash: string | null;
  log_index: number | null;
  wallet: string | null;
  counterparty: string | null;
  token: string | null;
  contract: string | null;
  pool: string | null;
  deployer: string | null;
  action: string | null;
  amount: number | null;
  usd_value: number | null;
  price_usd: number | null;
  market_cap_usd: number | null;
  liquidity_usd: number | null;
  venue: string | null;
  launchpad: string | null;
  source: string;
  confidence: string | null;
  data_state: string | null;
  priority: number | null;
  state: string;
  filtered_why: string | null;
  seen_count: number | null;
  last_seen_at: number | null;
}

export interface InvestigationRow {
  id: number;
  investigation_key: string;
  trigger_event_id: number | null;
  entity_type: string;
  entity_id: string;
  chain: string;
  reason: string;
  status: string;
  priority: number | null;
  cost_budget: number | null;
  cost_spent: number | null;
  created_at: number;
  started_at: number | null;
  updated_at: number | null;
  next_check_at: number | null;
  attempt_count: number | null;
  observations: number | null;
  decision: string | null;
  decision_why: string | null;
  decided_at: number | null;
  alert_id: number | null;
  error: string | null;
  /** The subject's ticker, attached by `_name_tokens` on every route that
   *  returns these rows. It was being fetched on every poll and dropped:
   *  `Subject` has rendered `$SYM` for releases and the two investigation
   *  surfaces never passed it, so they paid for the lookup and printed
   *  the address -- which `Signals`, reading the same route helper, does
   *  not. "A page never shows a bare address it could name." */
  symbol?: string | null;
  /** Detail route only. Whatever the worker recorded; shape is the worker's. */
  evidence?: unknown;
}

/** One measured horizon, from `alert_performance`. */
export interface Horizon {
  pct_change: number | null;
  price_usd: number | null;
  mcap_usd: number | null;
  liquidity_usd: number | null;
  measured_at: number | null;
  status: string | null;
}

export interface OutcomeDoc {
  alert_id: number | null;
  horizons: Record<string, Horizon>;
  measured?: number | null;
  scheduled?: number | null;
  data_state: string;
  why: string | null;
  measured_by?: string;
}

/** A wallet relationship, as `services/wallet_intel.relationships` returns it. */
export interface RelationRow {
  other: string;
  kind: string;
  score: number | null;
  confidence: string | null;
  evidence: Record<string, unknown> | null;
  first_seen: number | null;
  last_seen: number | null;
}

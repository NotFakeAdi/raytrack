// Live progress for Discovery's scans: one holder scan pressed now, the
// scans running on the server, and the Rescan-all JOB (owner, 2026-10-14
// master prompt, 3.3) -- and every outcome as the ONE sentence a person
// reads (Track D, 2026-10-14: what happened, what was preserved, the
// action; the raw exception only in collapsed technical details).
//
// NOTHING HERE FETCHES. Every figure comes from the ONE read the Discovery
// page already polls (`/discovery/queue` -> `discovery_queue.status()`:
// `job` and `scans_running`), handed down as props -- a component that
// polled would be a second clock on the page (dashboard.md). The only timer
// is the shared one-second RENDER tick (`useSecondTick`) behind the elapsed
// counters, mounted only while something is running.
//
// The job card follows the Mission Control reference (168.jpg): a timeline
// bar with start / progress / ETA under it, a row of status chips, then four
// figures each with what it is counted against. The rules it keeps, each
// from the brief:
//   * the state is the SERVER's, computed from the job's rows on every read
//     -- a job whose rows all ended is never drawn running, and partial is
//     never drawn as completed;
//   * an ETA only from OBSERVED throughput (`eta_s`), and "not enough
//     measurements yet" until there is one -- never a guess;
//   * the blocker is the most useful one the server names, in its sentence;
//     the Helius advice appears ONLY when the server marks the evidence as
//     Helius's, and names the env var, never a key;
//   * the indicator animates only while work is live and stops under
//     reduced motion (`.scan-progress` in styles.css).

import type { ReactNode } from "react";
import { useSecondTick } from "../lib/ticker";
import { dur } from "./WalletIntel";
import { Badge, num, stamp } from "../lib/ui";

/** One outcome in `services/scan_outcome`'s vocabulary. */
export interface ScanOutcome {
  code: string;
  label?: string;
  retryable?: boolean;
  why?: string | null;
  helius?: boolean;
  /** The owner's Helius sentence (3.2): present only on Helius evidence.
   *  Kept in the payload; the page reads `sentence`, which carries it. */
  message?: string;
  /** THE line a person reads (`scan_outcome.sentence`): what happened, what
   *  was preserved, what to do. Absent on an older server. */
  sentence?: string;
  /** How urgently a person is needed (`scan_outcome.severity`): critical
   *  (a key or an allowance), high (RayTrack's own failure), medium (worth
   *  retrying), low (permanent). Served with the sentence, never stored. */
  severity?: Severity | null;
  pending?: string;
  derived?: boolean;
  env?: string;
  retry_at?: number | null;
  /** A few words for a pill (`blocked_now` only): "Helius allowance used up". */
  short?: string;
}

export type Severity = "critical" | "high" | "medium" | "low";

/** WHAT REFUSES A HOLDER SCAN NOW, per chain the server read
 *  (`scan_outcome.blocked_now`, on the contracts read): an outcome =
 *  refused now, null = read and answering. A chain ABSENT was not read --
 *  unknown, never "answering". */
export type BlockedNow = Record<string, ScanOutcome | null>;

export interface JobFailure {
  id: number;
  chain: string;
  token: string;
  symbol?: string | null;
  code: string;
  label?: string | null;
  why?: string | null;
  retryable: boolean;
  helius: boolean;
  attempts: number;
  run_id?: number | null;
  /** The ONE sentence, said for a job (`discovery_queue._explain`). */
  sentence?: string | null;
  severity?: Severity | null;
  /** The contract's saved result this failure left in place. */
  preserved_run_id?: number | null;
}

export type JobState =
  | "queued" | "running" | "paused" | "completed" | "partial" | "failed" | "cancelled";

/** `discovery_queue.job_status` (or a finished job's frozen summary). */
export interface RescanJob {
  id: number;
  kind?: string | null;
  state: JobState | string;
  created_at?: number | null;
  started_at?: number | null;
  /** When Retry last resumed the job; elapsed and the ETA count from it. */
  resumed_at?: number | null;
  /** The moment elapsed is counted from (the first start, or the resume). */
  timed_from?: number | null;
  /** What Retry would put back: retryable failures, partials, cancelled --
   *  never a permanent failure. */
  retryable?: number | null;
  finished_at?: number | null;
  elapsed_s?: number | null;
  total: number;
  processed: number;
  remaining: number;
  succeeded: number;
  partial: number;
  failed: number;
  cancelled?: number;
  skipped?: number;
  skipped_by_reason?: Record<string, number | null>;
  holders?: number | null;
  holders_read?: number | null;
  traders?: number | null;
  walks_pending?: number | null;
  eta_s?: number | null;
  eta_basis?: string | null;
  /** measured (an ETA), warming (too few finished yet) or on_hold (the
   *  contract being read has overrun what a contract has taken: an ETA
   *  from the finished ones would understate the job -- the review, D9). */
  eta_state?: "measured" | "warming" | "on_hold" | string | null;
  current?: { chain: string; token: string; symbol?: string | null;
              started_at?: number | null; stage?: string } | null;
  blocker?: ScanOutcome | null;
  failures?: JobFailure[];
  failures_more?: number;
  frozen?: boolean;
  fresh_seconds?: number;
  max_attempts?: number;
}

/** A holder scan RUNNING on the server (`wallet_discovery.running_scans`). */
export interface RunningScan {
  run_id: number;
  chain: string;
  token: string;
  symbol?: string | null;
  started_at?: number | null;
  source?: string | null;
  rescan_job?: number | null;
}

/** The scan THIS page pressed and is waiting on (the POST is in flight). */
export interface LocalScan {
  chain: string;
  token: string;
  startedAt: number;
  traders: boolean;
}

const LIVE_STATES = ["queued", "running", "paused"];
export const jobIsLive = (j: RescanJob | null | undefined) =>
  !!j && LIVE_STATES.includes(String(j.state));

const STATE_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  queued: "info", running: "info", paused: "warn", completed: "ok",
  partial: "warn", failed: "bad", cancelled: "muted",
};
const STATE_WORD: Record<string, string> = {
  queued: "queued", running: "running", paused: "paused", completed: "completed",
  partial: "partial", failed: "failed", cancelled: "cancelled",
};

/** The tone an outcome code reads in: a failure red, a gap or a refusal
 *  amber, an empty answer muted. */
export const OUTCOME_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  COMPLETE: "ok", EMPTY: "muted", PARTIAL: "warn",
  PROVIDER_RATE_LIMITED: "warn", QUOTA_OR_KEY: "bad", TIMEOUT: "warn",
  INVALID_ADDRESS: "bad", UNSUPPORTED_CHAIN: "bad", INTERNAL_ERROR: "bad",
  MALFORMED_RESPONSE: "warn", NOT_SAVED: "bad",
};

export const nameOf = (r: { symbol?: string | null; token: string }) =>
  r.symbol ? `$${r.symbol}` : `${r.token.slice(0, 4)}…${r.token.slice(-4)}`;

/** Seconds since `since`, on the shared tick, on the SERVER's clock (`skew`
 *  = server time minus this browser's, from the read). */
function Elapsed({ since, skew, mono = true }: {
  since: number | null | undefined; skew: number; mono?: boolean;
}) {
  useSecondTick();
  if (!since) return <span className="muted">—</span>;
  const now = Date.now() / 1000 + skew;
  return <span className={mono ? "mono" : undefined}>{dur(Math.max(0, now - since))}</span>;
}

/** An outcome's words when the server sent no sentence (an older payload):
 *  its label and why, never a bare code. */
export const outcomeLine = (o: ScanOutcome) =>
  o.sentence ?? `${o.label ?? o.code}${o.why ? ` — ${o.why}` : ""}`;

/** The raw details of an outcome, collapsed: the code, whether asking again
 *  can help, and the server's redacted why. Nothing here is a sentence a
 *  person has to read to know what to do. */
export function TechDetails({ o, extra }: { o?: ScanOutcome | null; extra?: ReactNode }) {
  if (!o && !extra) return null;
  return (
    <details className="tech-details">
      <summary>Technical details</summary>
      <dl>
        {o && <><dt>Outcome</dt><dd className="mono">{o.code}{o.label ? ` (${o.label})` : ""}</dd></>}
        {o?.retryable != null && <><dt>Retry</dt><dd>{o.retryable ? "worth asking again" : "permanent: asking again changes nothing"}</dd></>}
        {o?.why && <><dt>Reported</dt><dd><code>{o.why}</code></dd></>}
        {o?.pending && <><dt>Pending</dt><dd>{o.pending}</dd></>}
        {extra}
      </dl>
    </details>
  );
}

/** The blocker, in its sentence (the Helius advice only when the server
 *  says the evidence is Helius's), the raw why behind a disclosure. */
export function BlockerLine({ b, lead }: { b: ScanOutcome; lead?: ReactNode }) {
  return (
    <div className={`scan-blocker ${b.helius ? "helius" : ""}`} role="status">
      <span><b>{lead ?? b.label ?? b.code}</b> — {outcomeLine(b)}</span>
      {b.retry_at ? <span className="muted"> · next try {stamp(b.retry_at)}</span> : null}
      {b.sentence && b.why ? <TechDetails o={b} /> : null}
    </div>
  );
}

/** One outcome as a notice: its sentence first, actions beside it, the raw
 *  details collapsed. `tone` follows the code; `title` says which try. */
export function OutcomeNotice({ o, title, actions, extra }: {
  o: ScanOutcome; title?: ReactNode; actions?: ReactNode; extra?: ReactNode;
}) {
  const tone = OUTCOME_TONE[o.code] ?? "muted";
  return (
    <div className={`outcome-notice tone-${tone}`} role="status">
      <div className="outcome-notice-head">
        <Badge tone={tone}>{o.label ?? o.code}</Badge>
        {title ? <span className="outcome-notice-title">{title}</span> : null}
        {actions ? <span className="outcome-notice-actions">{actions}</span> : null}
      </div>
      <p className="outcome-notice-text">{outcomeLine(o)}</p>
      <TechDetails o={o} extra={extra} />
    </div>
  );
}

/** A holder scan in flight: this page's press, or one the server says is
 *  running (pressed before a reload, or in another tab). One contract: the
 *  bar cannot say how far a single read has got, so it says it is moving. */
export function ScanLine({ name, chain, since, skew, stage }: {
  name: string; chain: string; since: number | null | undefined; skew: number; stage: string;
}) {
  return (
    <div className="scan-progress live" role="status" aria-live="polite">
      <div className="scan-head">
        <span className="dot pulse ok" aria-hidden="true" />
        <b>{stage}</b> <span>{name}</span> <span className="muted small">{chain}</span>
        <span className="muted small">
          {" "}· started {stamp(since ?? null)} · <Elapsed since={since} skew={skew} /> elapsed · 0 of 1 done
        </span>
      </div>
      <div className="scan-bar indeterminate" aria-hidden="true"><span /></div>
    </div>
  );
}

/** One figure on the job card: a value and what it is counted against. */
function JobStat({ label, value, sub, tone }: {
  label: string; value: ReactNode; sub?: ReactNode; tone?: "ok" | "warn" | "bad";
}) {
  return (
    <div className="job-stat">
      <span className="job-stat-label">{label}</span>
      <b className={`job-stat-value ${tone ?? ""}`}>{value}</b>
      {sub ? <span className="job-stat-sub">{sub}</span> : null}
    </div>
  );
}

/** The Rescan-all job: live while it runs, its summary once it ends. Its
 *  failures are listed by the page under "Needs attention" (`JobFailures`),
 *  with the job's Retry. */
export function JobProgress({ job, skew, busy, onCancel }: {
  job: RescanJob;
  skew: number;
  busy?: boolean;
  onCancel: () => void;
}) {
  const st = String(job.state);
  const live = jobIsLive(job);
  const pct = job.total > 0 ? Math.min(100, Math.round((job.processed / job.total) * 100)) : 0;
  // A resumed job is timed from the resume (the server's `timed_from`), so
  // a retry the next morning never reads "1d elapsed".
  const began = job.timed_from ?? job.started_at ?? job.created_at ?? null;
  const skipped = Object.entries(job.skipped_by_reason ?? {}).filter(([, n]) => !!n);
  const attention = (job.failed || 0) + (job.partial || 0);
  // The final sentence: partial is never success, and failed says so.
  const summary = !live && (
    st === "completed"
      ? `Finished: ${num(job.succeeded)} of ${num(job.total)} contracts rescanned with a complete result.`
      : st === "partial"
        ? `Finished with gaps — ${num(job.succeeded)} complete, ${num(job.partial)} partial, ${num(job.failed)} failed. Partial is not success: those contracts still need a full read (under Needs attention).`
        : st === "failed"
          ? `Finished: every one of ${num(job.failed)} contracts failed — the reasons are under Needs attention.`
          : st === "cancelled"
            ? `Cancelled: ${num(job.processed)} of ${num(job.total)} were scanned before it stopped; ${num(job.cancelled ?? 0)} were not.`
            : null);
  // THE ETA, said only from observed throughput: the server's `eta_s`, or
  // its own words for why there is none yet.
  const eta = live
    ? (job.eta_s != null ? `about ${dur(job.eta_s)}` : null)
    : null;
  const etaWhy = live && job.eta_s == null ? (job.eta_basis ?? "no estimate yet") : null;
  const etaHeld = live && job.eta_state === "on_hold";
  const dotTone = live ? (st === "paused" ? "warn" : "ok pulse")
    : st === "completed" ? "ok" : st === "cancelled" ? "off" : st === "failed" ? "bad" : "warn";
  return (
    <section className={`scan-progress job-card ${live ? "live" : "done"} ${st}`}
             role="status" aria-live="polite">
      <div className="scan-head">
        <span className={`dot ${dotTone}`} aria-hidden="true" />
        <b className="job-title">{job.kind === "SELECTED" ? "Rescan selected" : "Rescan all"}</b>
        <span className="muted small">job #{job.id}</span>
        <Badge tone={STATE_TONE[st] ?? "muted"}>{STATE_WORD[st] ?? st}</Badge>
        <span className="scan-actions">
          {live && (
            <button className="ghost tiny" disabled={busy} onClick={onCancel}
                    title="Stop: the contracts still waiting are cancelled (kept, with the reason); the one being scanned finishes">
              Cancel
            </button>
          )}
        </span>
      </div>

      <div className="job-timeline">
        <div className={`scan-bar job-bar ${live && st !== "paused" ? "moving" : ""}`}
             role="progressbar" aria-valuemin={0} aria-valuemax={job.total}
             aria-valuenow={job.processed}
             aria-label={`${job.processed} of ${job.total} contracts processed`}>
          <span style={{ transform: `scaleX(${pct / 100})` }} />
        </div>
        <div className="job-axis small">
          <span>
            <span className="job-axis-label">{job.resumed_at ? "Resumed" : "Started"}</span>
            <b>{stamp(began)}</b>
          </span>
          <span className="job-axis-mid">
            <span className="job-axis-label">Progress</span>
            <b>{pct}%</b>
          </span>
          <span className="job-axis-end">
            <span className="job-axis-label">{live ? "ETA" : "Finished"}</span>
            {live
              ? (eta ? <b>{eta}</b>
                : etaHeld ? <><b className="warn">on hold</b><span className="muted job-eta-why">{etaWhy?.replace(/^on hold: /, "")}</span></>
                  : <span className="muted job-eta-why">{etaWhy}</span>)
              : job.finished_at ? <b>{stamp(job.finished_at)}</b>
                : <span className="muted job-eta-why">its end is not known</span>}
          </span>
        </div>
      </div>

      <div className="job-chips small">
        <span className="job-chip ok">{num(job.succeeded)} complete</span>
        <span className={`job-chip ${job.partial ? "warn" : "zero"}`}>{num(job.partial)} partial</span>
        <span className={`job-chip ${job.failed ? "bad" : "zero"}`}>{num(job.failed)} failed</span>
        {live && <span className="job-chip info">{num(job.remaining)} waiting</span>}
        {!!job.cancelled && <span className="job-chip zero">{num(job.cancelled)} cancelled</span>}
        {!!job.skipped && <span className="job-chip zero" title={skipped.map(([why, n]) => `${num(n ?? null)} ${why}`).join(" · ")}>{num(job.skipped)} skipped</span>}
      </div>

      <div className="job-stats">
        <JobStat label="Contracts processed"
                 value={<>{num(job.processed)} <span className="job-stat-of">/ {num(job.total)}</span></>}
                 sub={live ? `${num(job.remaining)} still to scan` : attention ? `${num(attention)} need attention` : "every one finished"} />
        {/* The axis above says WHEN; this says HOW LONG, and from what. */}
        <JobStat label={live ? "Elapsed" : "Took"}
                 value={live ? <Elapsed since={began} skew={skew} mono={false} /> : dur(job.elapsed_s ?? null)}
                 sub={job.resumed_at ? "since it was resumed"
                   : live ? "since the first contract started"
                     : "first contract to the last walk"} />
        <JobStat label="Holders found"
                 value={num(job.holders ?? null)}
                 sub={job.holders_read != null ? `notable, of ${num(job.holders_read)} read` : "notable holders kept"} />
        <JobStat label="Traders ranked"
                 value={num(job.traders ?? null)}
                 sub={job.walks_pending ? `${num(job.walks_pending)} walk${job.walks_pending === 1 ? "" : "s"} still to finish` : "each walk counted once"} />
      </div>

      {live && job.current && (
        <div className="job-now small">
          <span className="job-axis-label">Now</span>{" "}
          {job.current.stage ?? "scanning"} of <b>{nameOf(job.current)}</b>{" "}
          <span className="muted">{job.current.chain}</span>
          {job.current.started_at ? <span className="muted"> · <Elapsed since={job.current.started_at} skew={skew} /></span> : null}
        </div>
      )}
      {job.blocker && <BlockerLine b={job.blocker} />}
      {summary && <p className="scan-summary">{summary}</p>}
      {skipped.length > 0 && (
        <p className="muted small job-skipped">
          Skipped: {skipped.map(([why, n]) => `${num(n ?? null)} ${why}`).join(" · ")}
        </p>
      )}
    </section>
  );
}

/** A contract that needs a person: a job's failure or partial, or a
 *  contract whose last try failed. The page builds the list. */
export interface AttentionItem {
  key: string;
  chain: string;
  token: string;
  symbol?: string | null;
  outcome: ScanOutcome;
  /** Where it came from, said small: "Rescan job #4", "last try". */
  source: string;
  when?: number | null;
  attempts?: number | null;
  run_id?: number | null;
  preserved_run_id?: number | null;
  /** Its severity NOW (`severityNow`), set by the page; else the try's. */
  severity?: Severity;
}

const SEVERITY_RANK: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };
/** The words each severity is counted under, most urgent first. "Blocked"
 *  is a PRESENT state, so what it counts is judged against `blocked_now`
 *  (`severityNow`), never a try's stored word alone. */
export const SEVERITY_WORDS: [Severity, string, string, "bad" | "warn" | "muted", string][] = [
  ["critical", "Blocked", "a key or an allowance refusing now — rescan once it is fixed or resets", "bad", "blocked"],
  ["high", "RayTrack's error", "not saved, or failed inside RayTrack", "bad", "RayTrack's error"],
  ["medium", "Worth retrying", "refused, timed out, unreadable, or cut short", "warn", "worth retrying"],
  ["low", "Permanent", "a bad address or an unsupported chain — nothing to do now", "muted", "permanent"],
];
const sevOf = (it: AttentionItem): Severity =>
  (it.severity ?? it.outcome.severity ?? "medium") as Severity;

/** AN ITEM'S SEVERITY NOW (the Track D re-review, N3). A try's severity is
 *  the state AT the try: a /scan the used-up allowance refused long ago read
 *  "Blocked — nothing moves until it is" beside an allowance that answered,
 *  and with the allowance used up NOW a timed-out Solana row read "worth
 *  retrying" though its Rescan would be refused. On a chain the server read
 *  (`blocked_now`): refused now -> Blocked (a permanent one stays
 *  permanent); answering now -> a Helius key/allowance refusal of the past
 *  is worth retrying. A chain not read keeps the try's word. */
export function severityNow(it: AttentionItem, now: BlockedNow | null | undefined): Severity {
  const stored = (it.outcome.severity ?? "medium") as Severity;
  if (!now || !(it.chain in now)) return stored;
  if (now[it.chain]) return stored === "low" ? stored : "critical";
  return it.outcome.code === "QUOTA_OR_KEY" && it.outcome.helius ? "medium" : stored;
}

/** Most urgent first (the Track D review, after 165.jpg: a permanent bad
 *  address led the list and pushed a Helius 429 under "1 more"); found
 *  order inside each severity. */
export function bySeverity(items: AttentionItem[]): AttentionItem[] {
  return items.map((it, i) => [it, i] as const)
    .sort((a, b) => (SEVERITY_RANK[sevOf(a[0])] ?? 2) - (SEVERITY_RANK[sevOf(b[0])] ?? 2) || a[1] - b[1])
    .map(([it]) => it);
}

/** STATUS FIRST: what needs a person, counted by severity -- four tiles at
 *  the top of Needs attention, or (`compact`) one line in the page header
 *  that jumps there. Counts the listed items; zero tiles stay quiet. */
export function AttentionSummary({ items, compact, onOpen, now = [] }: {
  items: AttentionItem[]; compact?: boolean; onOpen?: () => void;
  /** What refuses a scan NOW (`blocked_now`): said in the header's line
   *  even when no listed contract is affected -- "0 blocked" beside a used-up
   *  allowance was the N3 report. */
  now?: ScanOutcome[];
}) {
  const n: Record<string, number> = {};
  for (const it of items) n[sevOf(it)] = (n[sevOf(it)] ?? 0) + 1;
  if (compact) {
    const top = SEVERITY_WORDS.find(([k]) => n[k]);
    if (!top && !now.length) return null;
    return (
      <button className={`attention-pill tone-${now.length ? "bad" : top![3]}`} onClick={onOpen}
              title="Jump to Needs attention">
        {items.length
          ? <>{num(items.length)} need{items.length === 1 ? "s" : ""} attention</>
          : "Blocked now"}
        <span className="attention-pill-split">
          {[...now.map((b) => `${b.short ?? b.label ?? b.code}${items.length ? " now" : ""}`),
            ...SEVERITY_WORDS.filter(([k]) => n[k]).map(([k, , , , short]) => `${num(n[k])} ${short}`)]
            .join(" · ")}
        </span>
      </button>
    );
  }
  return (
    <div className="attention-sev" role="list" aria-label="Needs attention, by severity">
      {SEVERITY_WORDS.map(([k, word, hint, tone]) => (
        <div key={k} role="listitem" className={`sev-tile ${n[k] ? `tone-${tone}` : "zero"}`} title={hint}>
          <b className="sev-count">{num(n[k] ?? 0)}</b>
          <span className="sev-word">{word}</span>
          <span className="sev-hint">{hint}</span>
        </div>
      ))}
    </div>
  );
}

/** NEEDS ATTENTION (Track D, 2026-10-14: "partial failures (what failed,
 *  why, the action, Retry)"): each contract's sentence first, its own
 *  Rescan, the saved result one click away, the raw details collapsed --
 *  and the job's Retry, whose N is the SERVER's count (a permanent failure
 *  is not in it). */
export function JobFailures({ items, job, busy, shown = 6, onRetry, onRescan, onOpenRun, now }: {
  items: AttentionItem[];
  job?: RescanJob | null;
  busy?: boolean;
  shown?: number;
  onRetry: () => void;
  onRescan: (chain: string, token: string) => void;
  onOpenRun: (id: number) => void;
  /** What refuses a scan NOW (`blocked_now`): a row on a chain refused now
   *  keeps its Rescan, greyed with the reason -- the server refuses that
   *  press before any run opens (the Track D re-review, N2: every Solana
   *  Rescan under the used-up allowance failed, its answer out of view). */
  now?: BlockedNow | null;
}) {
  const live = jobIsLive(job);
  const retryable = job ? (job.retryable ?? ((job.failed || 0) + (job.partial || 0) + (job.cancelled || 0))) : 0;
  const row = (it: AttentionItem) => {
    const refused = now?.[it.chain] ?? null;
    return (
    <li key={it.key} className="attention-item">
      <div className="attention-head">
        <b>{nameOf(it)}</b> <span className="muted small">{it.chain}</span>
        <Badge tone={OUTCOME_TONE[it.outcome.code] ?? "muted"}
               title={it.outcome.retryable ? "worth asking again" : it.outcome.retryable === false ? "permanent: asking again changes nothing" : undefined}>
          {it.outcome.label ?? it.outcome.code}
        </Badge>
        <span className="muted small">{it.source}{it.when ? ` · ${stamp(it.when)}` : ""}</span>
        <span className="attention-actions">
          {it.preserved_run_id ? (
            <button className="ghost tiny" onClick={() => onOpenRun(it.preserved_run_id!)}
                    title="The saved result this try left in place">Open saved result</button>
          ) : null}
          {/* A key failure is not retried on a timer, but its sentence says
              "fix it, then rescan": the button is the "then". */}
          {(it.outcome.retryable !== false || it.outcome.code === "QUOTA_OR_KEY") && (
            <button className="tiny" disabled={busy || !!refused} onClick={() => onRescan(it.chain, it.token)}
                    title={refused
                      ? `${refused.short ?? refused.label ?? "Refused now"} — a Rescan of this contract will not start until that is fixed or resets`
                      : "Scan this contract's holders again, now"}>Rescan</button>
          )}
        </span>
      </div>
      <p className="attention-text">{outcomeLine(it.outcome)}</p>
      <TechDetails o={it.outcome} extra={<>
        {it.attempts ? <><dt>Attempts</dt><dd>{num(it.attempts)}</dd></> : null}
        {it.run_id ? <><dt>Run</dt><dd><button className="ghost tiny" onClick={() => onOpenRun(it.run_id!)}>Open run #{it.run_id}</button></dd></> : null}
        <dt>Contract</dt><dd className="mono">{it.token}</dd>
      </>} />
    </li>
    );
  };
  const first = items.slice(0, shown);
  const rest = items.slice(shown);
  return (
    <div className="attention">
      {job && !live && retryable > 0 && (
        <div className="attention-retry small">
          <span>
            Rescan job #{job.id}: {num(retryable)} can be asked again (a permanent failure — a bad
            address, an unsupported chain — is left as it is).
          </span>
          <button className="primary tiny" disabled={busy} onClick={onRetry}
                  title="Put the retryable failures and the cancelled contracts back in the line, attempts cleared; a partial one gets back only what it is missing (its top-traders walk, or its holders). A permanent failure stays as it is.">
            Retry {num(retryable)}
          </button>
        </div>
      )}
      <ul className="attention-list">{first.map(row)}</ul>
      {rest.length > 0 && (
        <details className="attention-more">
          <summary>{num(rest.length)} more need attention</summary>
          <ul className="attention-list">{rest.map(row)}</ul>
        </details>
      )}
      {!!job?.failures_more && (
        <p className="muted small">and {num(job.failures_more)} more in rescan job #{job.id}.</p>
      )}
    </div>
  );
}

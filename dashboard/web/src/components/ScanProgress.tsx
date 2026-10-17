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
// The job card follows the Mission Control reference (168.jpg, then 174.jpg
// in the 2026-10-15 redesign brief): a timeline bar with start / progress /
// ETA under it and a row of status chips IN the card, then its four figures
// as a KPI row of cards UNDER it (`JobFigures`) -- the redesign's "no cards
// inside cards": they were four bordered boxes inside a bordered box inside
// the panel. The rules it keeps, each from the brief:
//   * the state is the SERVER's, computed from the job's rows on every read
//     -- a job whose rows all ended is never drawn running, and partial is
//     never drawn as completed;
//   * an ETA only from OBSERVED throughput (`eta_s`), and "not enough
//     measurements yet" until there is one -- never a guess;
//   * the blocker is the most useful one the server names, in its sentence;
//     the Helius advice appears ONLY when the server marks the evidence as
//     Helius's, and names the env var, never a key;
//   * the bar is the shared ProgressBar (the Discovery adoption,
//     2026-10-15): the REAL fraction, its sheen only while work is live,
//     none under reduced motion -- a single scan in flight is 0 of 1, never
//     a sweep standing in for progress;
//   * every outcome, blocker and refusal is a state block (StateBlock's
//     NoticeBlock / ProviderFailureBlock): the served sentence is the line,
//     the raw why folded under Technical details.

import type { ReactNode } from "react";
import { useSecondTick } from "../lib/ticker";
import type { IconName } from "../lib/icons";
import { dur } from "./WalletIntel";
import { ProgressBar } from "./ProgressBar";
import { NoticeBlock, ProviderFailureBlock, type ProviderState } from "./StateBlock";
import { SummaryRow, SummaryTile } from "./SummaryTile";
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
  /** The same line WITHOUT its action (`with_sentence`'s `fact`): what
   *  happened and what was kept. A row on a chain refused NOW says the
   *  refusal in the action's place -- "Rescan it in a moment" sat beside a
   *  Rescan greyed for that refusal (the Discovery adoption, L1). */
  fact?: string;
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
  /** That sentence without its action (see `ScanOutcome.fact`). */
  fact?: string | null;
  severity?: Severity | null;
  /** The contract's saved result this failure left in place. */
  preserved_run_id?: number | null;
}

export type JobState =
  | "queued" | "running" | "paused" | "completed" | "partial" | "failed" | "cancelled";

/** `discovery_queue.job_status` (or a finished job's frozen summary). */
/** The job card's name: a bulk paste, the ticked contracts, or all of them. */
export function jobTitle(job: { kind?: string | null }) {
  return job.kind === "BULK" ? "Bulk scan"
    : job.kind === "SELECTED" ? "Rescan selected" : "Rescan all";
}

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
  /** The rows Retry leaves as they are because their chain is refused NOW
   *  by a key nobody set (`discovery_queue.refused_chains`): not in
   *  `retryable`, said beside the button (the qa-discovery audit, M1). */
  retry_held?: { count: number; chains: Record<string, string> } | null;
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

/** The outcome's FACT -- what happened, what was kept -- for a line that
 *  says the action itself (a chain refused now). An older payload has no
 *  `fact`: its whole sentence, never nothing. */
export const factOf = (o: ScanOutcome) => o.fact ?? outcomeLine(o);

/** Each outcome's icon in the state blocks' vocabulary (StateBlock.tsx): a
 *  provider's refusal is the plug, a cooldown or a timeout the clock, a gap
 *  the layers, an empty answer the search, a bad address the filter, and
 *  our own failure the alert. */
const OUTCOME_ICON: Record<string, IconName> = {
  COMPLETE: "chart", EMPTY: "search", PARTIAL: "layers",
  PROVIDER_RATE_LIMITED: "clock", QUOTA_OR_KEY: "plug", TIMEOUT: "clock",
  INVALID_ADDRESS: "filter", UNSUPPORTED_CHAIN: "shield", INTERNAL_ERROR: "alert",
  MALFORMED_RESPONSE: "alert", NOT_SAVED: "alert",
};

/** The raw details of an outcome, collapsed: the code, whether asking again
 *  can help, and the server's redacted why. Nothing here is a sentence a
 *  person has to read to know what to do. (`sb-tech`: the state blocks'
 *  disclosure, so it reads as theirs.) */
export function TechDetails({ o, extra }: { o?: ScanOutcome | null; extra?: ReactNode }) {
  if (!o && !extra) return null;
  return (
    <details className="sb-tech tech-details">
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

/** Why a Rescan is greyed on a chain refused NOW, in words: the button's
 *  title AND a line on the row (the Discovery adoption, L3: the reason lived
 *  only in a hover title, so a phone -- and anyone not hovering -- saw a
 *  grey button and no reason). */
/** A refusal in PLAIN words (the qa-discovery audit, M2-M4): "Helius not set
 *  up", never "HELIUS_API_KEY not set" as a headline, a pill or a row tag --
 *  the variable's NAME is said once, in the provider block's sentence and the
 *  technical details. Helius's own refusals only on the payload's Helius
 *  flag; anything else keeps its served words. */
const KEY_NOT_SET = /\bnot set\b/i;
export function refusedWords(b: ScanOutcome): string {
  if (b.helius && b.code === "QUOTA_OR_KEY") {
    if (b.retryable) return "Helius allowance used up";
    return KEY_NOT_SET.test(`${b.why ?? ""} ${b.short ?? ""}`) ? "Helius not set up" : "Helius refused the key";
  }
  return b.short ?? b.label ?? "Refused now";
}
/** What the refusal waits for. A key nobody set does not RESET: "fixed or
 *  resets" was the allowance's wording said of both (M3). */
export function refusedUntil(b: ScanOutcome): string {
  if (b.retryable) return "it resets";
  return b.helius && KEY_NOT_SET.test(`${b.why ?? ""} ${b.short ?? ""}`) ? "it is set up" : "it is fixed";
}
export const refusedWhy = (b: ScanOutcome) =>
  `a Rescan of this contract will not start until ${refusedUntil(b)}`;

/** The present refusal, said on the row in its action's place (L1: "Rescan
 *  it in a moment" beside a Rescan greyed for that very refusal). One open
 *  result says it once; a LIST says it once above its rows and tags each
 *  held row (`HeldTag`) -- the sentence under every Solana row was the same
 *  fact eleven times on one screen (M3). */
export function RefusedNow({ b }: { b: ScanOutcome }) {
  return (
    <p className="sb-line refused-now">
      <b>Now</b> {refusedWords(b)} — {refusedWhy(b)}.
    </p>
  );
}

/** A held row's few words beside its greyed Rescan: the reason without a
 *  hover (a phone has none), short enough to repeat down a list. */
export function HeldTag({ b }: { b: ScanOutcome }) {
  return <span className="held-tag" title={`${refusedWords(b)} — ${refusedWhy(b)}`}>{refusedWords(b)}</span>;
}

/** A blocker -- what refuses a holder scan NOW (`blocked_now`), or what
 *  holds the Rescan job (`job.blocker`) -- as a state block, its ONE
 *  sentence the line and the next try beside it, the raw why folded. One
 *  the payload marks as Helius's is a NAMED provider's (ProviderFailureBlock:
 *  the allowance used up, the key not set, a cooldown, no answer); its
 *  sentence already says what to do, so no second action line. Anything
 *  else -- or a key Helius REFUSED, which "not set up" would misname --
 *  keeps its own label. */
export function BlockerBlock({ b }: { b: ScanOutcome }) {
  const line = <>{outcomeLine(b)}{b.retry_at ? ` Next try ${stamp(b.retry_at)}.` : ""}</>;
  const state: ProviderState | null = !b.helius ? null
    : b.code === "QUOTA_OR_KEY"
      ? (b.retryable ? "exhausted" : /\bnot set\b/i.test(b.why ?? "") ? "unavailable" : null)
      : b.code === "PROVIDER_RATE_LIMITED" ? "rate_limited"
        : b.code === "TIMEOUT" ? "failed" : null;
  if (state)
    return <ProviderFailureBlock provider="Helius" state={state} reason={line} action={null}
                                 details={b.why ?? null} />;
  const tone = OUTCOME_TONE[b.code] === "bad" ? "bad" : "warn";
  return (
    <NoticeBlock kind="blocker" tone={tone} icon={OUTCOME_ICON[b.code] ?? "alert"}
                 title={b.label ?? b.code} details={b.why ?? null}>
      <p className="sb-line">{line}</p>
    </NoticeBlock>
  );
}

/** One outcome as a state block: its badge and which try lead the title,
 *  its ONE sentence is the line, its actions under it, the raw details
 *  collapsed. `tone` and the icon follow the code; `title` says which try.
 *  `now`: what refuses this contract's Rescan at this moment -- the line is
 *  then the outcome's FACT and the refusal is said in its action's place
 *  (the caller greys its Rescan). */
export function OutcomeNotice({ o, title, actions, extra, now }: {
  o: ScanOutcome; title?: ReactNode; actions?: ReactNode; extra?: ReactNode;
  now?: ScanOutcome | null;
}) {
  const tone = OUTCOME_TONE[o.code] ?? "muted";
  return (
    <NoticeBlock kind="outcome" tone={tone} icon={OUTCOME_ICON[o.code] ?? "alert"}
                 className="outcome-notice"
                 title={<><Badge tone={tone}>{o.label ?? o.code}</Badge>{title ? <> {title}</> : null}</>}
                 actions={actions} details={<TechDetails o={o} extra={extra} />}>
      <p className="sb-line">{now ? factOf(o) : outcomeLine(o)}</p>
      {now && <RefusedNow b={now} />}
    </NoticeBlock>
  );
}

/** A holder scan in flight: this page's press, or one the server says is
 *  running (pressed before a reload, or in another tab). One contract, 0 of
 *  1 done until it ends: the bar shows that real fraction (an empty track)
 *  and never a sweep pretending to know how far one read has got -- the
 *  pulsing dot and the elapsed clock say it is moving. */
export function ScanLine({ name, chain, since, skew, stage }: {
  name: string; chain: string; since: number | null | undefined; skew: number; stage: string;
}) {
  return (
    <div className="scan-progress live" role="status" aria-live="polite">
      <div className="scan-head">
        <span className="dot pulse ok" aria-hidden="true" />
        <b>{stage}</b> <span>{name}</span> <span className="muted small">{chain}</span>
        {/* Each part its own phrase, no leading "·" to strand at the start
            of a wrapped line on a phone (the qa-discovery audit, L2). */}
        <span className="muted small scan-meta">
          <span>started {stamp(since ?? null)}</span>
          <span><Elapsed since={since} skew={skew} /> elapsed</span>
          <span>0 of 1 done</span>
        </span>
      </div>
      <ProgressBar value={0} max={1} running size="sm" label={`${stage} ${name}`}
                   valueText="0 of 1 contracts done, reading now" />
    </div>
  );
}

/** The Rescan-all job: live while it runs, its summary once it ends. Its
 *  failures are listed by the page in Previously scanned's Needs attention
 *  fold (`JobFailures`), with the job's Retry; `onReview` opens that fold
 *  from the card once the job has ended with some (the redesign: needs
 *  attention folds into the job and history status, never a wall of its
 *  own). The card is the panel's own content -- no box inside the panel. */
export function JobProgress({ job, skew, busy, onCancel, onReview }: {
  job: RescanJob;
  skew: number;
  busy?: boolean;
  onCancel: () => void;
  onReview?: () => void;
}) {
  const st = String(job.state);
  const live = jobIsLive(job);
  // FLOORED, as the bar's own figure is (ProgressBar): 199 of 200 was
  // rounded to "100%" beside a job still running.
  const pct = job.total > 0
    ? (job.processed >= job.total ? 100 : Math.floor((job.processed / job.total) * 100)) : 0;
  // The fill's status hue: done green, a gap or a pause amber, failed red;
  // a live or cancelled job keeps the accent (cancelled is no success).
  const barTone = st === "completed" ? "ok" : st === "partial" || st === "paused" ? "warn"
    : st === "failed" ? "bad" : "accent";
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
    <section className={`job-card ${live ? "live" : "done"} ${st}`}
             role="status" aria-live="polite">
      <div className="job-head">
        <span className={`dot ${dotTone}`} aria-hidden="true" />
        <b className="job-title">{jobTitle(job)}</b>
        <span className="muted small">job #{job.id}</span>
        <Badge tone={STATE_TONE[st] ?? "muted"}>{STATE_WORD[st] ?? st}</Badge>
        <span className="scan-actions">
          {!live && attention > 0 && onReview && (
            <button className="ghost tiny" onClick={onReview}
                    title="Each one's sentence, its Rescan and the job's Retry, under Previously scanned">
              Review {num(attention)} that need{attention === 1 ? "s" : ""} attention
            </button>
          )}
          {live && (
            <button className="ghost tiny" disabled={busy} onClick={onCancel}
                    title="Stop: the contracts still waiting are cancelled (kept, with the reason); the one being scanned finishes">
              Cancel
            </button>
          )}
        </span>
      </div>

      {/* A BULK scan's line (owner, 2026-10-17): which token of how many,
          and the notable wallets its scans have saved so far. */}
      {job.kind === "BULK" && (
        <p className="small bulk-now">
          {live && job.current
            ? <>Scanning {num(Math.min(job.processed + 1, job.total))} of {num(job.total)}
                {job.current.symbol ? <>: <b>${job.current.symbol}</b></> : null}</>
            : <>{num(job.processed)} of {num(job.total)} scanned</>}
          {" — "}{num(job.holders ?? 0)} notable wallet{(job.holders ?? 0) === 1 ? "" : "s"} saved so far
          {job.traders ? <> · {num(job.traders)} top traders ranked</> : null}
        </p>
      )}
      <div className="job-timeline">
        {/* The shared bar: processed / total, its sheen only while the job
            is moving (never paused), none under reduced motion. */}
        <ProgressBar value={job.processed} max={job.total} running={live && st !== "paused"}
                     size="lg" showValue
                     tone={barTone} label={`${jobTitle(job)} job #${job.id}`}
                     valueText={`${num(job.processed)} of ${num(job.total)} contracts processed`} />
        <div className="job-axis small">
          <span>
            <span className="job-axis-label">{job.resumed_at ? "Resumed" : "Started"}</span>
            <b>{stamp(began)}</b>
          </span>
          {/* A FINISHED job says what it processed, not "100%" in the
              accent over an amber bar -- two status colours, and it read as
              done for a job that ended 1 complete / 1 partial / 2 failed
              (the qa-discovery audit, L1). */}
          <span className="job-axis-mid">
            <span className="job-axis-label">{live ? "Progress" : "Processed"}</span>
            {live ? <b>{pct}%</b>
              : <b className="job-axis-done">{num(job.processed)} of {num(job.total)}</b>}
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
        {/* Skipped contracts never entered the job, so they are not part
            of the bar's total: said apart (L2: 3 + 4 + 3 chips over a bar
            of 7). */}
        {!!job.skipped && <span className="job-chip zero job-chip-apart" title={skipped.map(([why, n]) => `${num(n ?? null)} ${why}`).join(" · ")}>{num(job.skipped)} skipped, not in the {num(job.total)}</span>}
      </div>

      {live && job.current && (
        <div className="job-now small">
          <span className="job-axis-label">Now</span>{" "}
          {job.current.stage ?? "scanning"} of <b>{nameOf(job.current)}</b>{" "}
          <span className="muted">{job.current.chain}</span>
          {job.current.started_at ? <span className="muted"> · <Elapsed since={job.current.started_at} skew={skew} /></span> : null}
        </div>
      )}
      {job.blocker && <BlockerBlock b={job.blocker} />}
      {summary && <p className="scan-summary">{summary}</p>}
      {skipped.length > 0 && (
        <p className="muted small job-skipped">
          Skipped: {skipped.map(([why, n]) => `${num(n ?? null)} ${why}`).join(" · ")}
        </p>
      )}
    </section>
  );
}

/** THE JOB IN FOUR FIGURES, a KPI row of its own under the job card
 *  (174.jpg's ETA / Duration / Data loaded / Reconciliation cards, each with
 *  its "vs" line): processed of the total, how long, holders found, traders
 *  ranked -- each figure with what it is counted against, a dash for one
 *  the server could not give (never 0). Cards on the page, never boxes
 *  inside the job's card. */
export function JobFigures({ job, skew }: { job: RescanJob; skew: number }) {
  const live = jobIsLive(job);
  // The same start the axis reads: a resumed job is timed from the resume.
  const began = job.timed_from ?? job.started_at ?? job.created_at ?? null;
  const attention = (job.failed || 0) + (job.partial || 0);
  return (
    <div className="job-stats">
      <SummaryRow min={150} label={`Rescan job #${job.id} in figures`}>
        <SummaryTile label="Contracts processed"
                     value={<>{num(job.processed)} <span className="job-stat-of">/ {num(job.total)}</span></>}
                     basis={live ? `${num(job.remaining)} still to scan` : attention ? `${num(attention)} need attention` : "every one finished"} />
        {/* The axis says WHEN; this says HOW LONG, and from what. */}
        <SummaryTile label={live ? "Elapsed" : "Took"}
                     value={live ? <Elapsed since={began} skew={skew} mono={false} /> : dur(job.elapsed_s ?? null)}
                     basis={job.resumed_at ? "since it was resumed"
                       : live ? "since the first contract started"
                         : "first contract to the last walk"} />
        <SummaryTile label="Holders found"
                     value={num(job.holders ?? null)}
                     basis={job.holders_read != null ? `notable, of ${num(job.holders_read)} read` : "notable holders kept"} />
        <SummaryTile label="Traders ranked"
                     value={num(job.traders ?? null)}
                     basis={job.walks_pending ? `${num(job.walks_pending)} walk${job.walks_pending === 1 ? "" : "s"} still to finish` : "each walk counted once"} />
      </SummaryRow>
    </div>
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
  // The tile's hint when no chain is read as refusing NOW: each try's own
  // refusal. A chain refused now replaces it with that refusal by name.
  ["critical", "Blocked", "a key or an allowance refused the last try — rescan once it is fixed or resets", "bad", "blocked"],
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
 *  is worth retrying. A chain not read keeps the try's word.
 *  RayTrack's OWN failure (high: not saved, failed inside RayTrack) stays
 *  RayTrack's under a refusal too (the Discovery adoption, L2): a store that
 *  would not write is ours to fix whatever the allowance does, and counting
 *  it under "Blocked" sent the owner to Helius for our bug. */
export function severityNow(it: AttentionItem, now: BlockedNow | null | undefined): Severity {
  const stored = (it.outcome.severity ?? "medium") as Severity;
  if (!now || !(it.chain in now)) return stored;
  if (now[it.chain]) return stored === "low" || stored === "high" ? stored : "critical";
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
    // ONE count and the most urgent part of it (the qa-discovery audit, M2):
    // the pill repeated all four tiles and printed "HELIUS_API_KEY not set
    // now" as headline content -- a three-line red blob on a phone. The
    // tiles and the provider block are one click away. A refusal now that
    // touches no listed contract is still said, in plain words (N3).
    const split = now.length && !n.critical
      ? now.map(refusedWords).join(" · ")
      : top ? `${num(n[top[0]])} ${top[4]}${top[0] === "critical" && now.length ? " now" : ""}` : "";
    return (
      <button className={`attention-pill tone-${now.length ? "bad" : top![3]}`} onClick={onOpen}
              title="Jump to Needs attention">
        <span className="attention-pill-head">
          {items.length
            ? <>{num(items.length)} need{items.length === 1 ? "s" : ""} attention</>
            : "Blocked now"}
        </span>
        {split && <span className="attention-pill-split">{split}</span>}
      </button>
    );
  }
  return (
    <div className="attention-sev" role="list" aria-label="Needs attention, by severity">
      {SEVERITY_WORDS.map(([k, word, hint, tone]) => {
        // THE BLOCKED TILE SAYS WHAT BLOCKS (the Discovery adoption, L4):
        // "Blocked · a key or an allowance refusing now" counted a timed-out
        // Solana row beside "Timed out" and never named the refusal that
        // moved it there. With a chain refused NOW it is "Blocked now" and
        // names it; with none read as refusing, the count is each try's
        // own refusal and says so -- never a present state it did not read.
        const blocked = k === "critical" && !!n[k];
        const w = blocked && now.length ? "Blocked now" : word;
        const h = blocked && now.length
          ? `${now.map(refusedWords).join(" · ")} — their Rescan waits until ${now.length === 1 ? refusedUntil(now[0]) : "each is fixed or resets"}`
          : hint;
        return (
          <div key={k} role="listitem" className={`sev-tile ${n[k] ? `tone-${tone}` : "zero"}`} title={h}>
            <b className="sev-count">{num(n[k] ?? 0)}</b>
            <span className="sev-word">{w}</span>
            <span className="sev-hint">{h}</span>
          </div>
        );
      })}
    </div>
  );
}

/** THE FOLD'S ONE LINE (the redesign, 2026-10-15: needs attention folds into
 *  the history's status, never a wall of its own): how many need a person,
 *  then each severity that counts something as a status pill, most urgent
 *  first, and what refuses a scan now in plain words. `empty` is the line
 *  when no contract is listed (only the job's Retry, or a failed read). */
export function AttentionLine({ items, now = [], empty }: {
  items: AttentionItem[]; now?: ScanOutcome[]; empty: string;
}) {
  const n: Record<string, number> = {};
  for (const it of items) n[sevOf(it)] = (n[sevOf(it)] ?? 0) + 1;
  return (
    <span className="attention-line">
      <b>{items.length
        ? <>{num(items.length)} need{items.length === 1 ? "s" : ""} attention</>
        : now.length ? "Blocked now" : empty}</b>
      {SEVERITY_WORDS.filter(([k]) => n[k]).map(([k, , , tone, short]) => (
        <Badge key={k} tone={tone}>
          {num(n[k])} {short}{k === "critical" && now.length ? " now" : ""}
        </Badge>
      ))}
      {now.length > 0 && (
        <span className="attention-line-now">{now.map(refusedWords).join(" · ")}</span>
      )}
    </span>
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
    // A key failure is not retried on a timer, but its sentence says "fix
    // it, then rescan": the button is the "then".
    const offered = it.outcome.retryable !== false || it.outcome.code === "QUOTA_OR_KEY";
    // Its Rescan greyed by a refusal NOW: the row says that refusal in the
    // action's place, as text (L1 / L3), and the try's fact before it.
    const held = offered && !!refused;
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
          {held && refused && <HeldTag b={refused} />}
          {offered && (
            <button className="tiny" disabled={busy || held} onClick={() => onRescan(it.chain, it.token)}
                    title={held && refused ? `${refusedWords(refused)} — ${refusedWhy(refused)}`
                      : "Scan this contract's holders again, now"}>Rescan</button>
          )}
        </span>
      </div>
      <p className="attention-text">{held ? factOf(it.outcome) : outcomeLine(it.outcome)}</p>
      <TechDetails o={it.outcome} extra={<>
        {it.attempts ? <><dt>Attempts</dt><dd>{num(it.attempts)}</dd></> : null}
        {it.run_id ? <><dt>Run</dt><dd><button className="ghost tiny" onClick={() => onOpenRun(it.run_id!)}>Open run #{it.run_id}</button></dd></> : null}
        <dt>Contract</dt><dd className="mono">{it.token}</dd>
      </>} />
    </li>
    );
  };
  // Retry's N leaves out a chain refused NOW by a key nobody set (M1: "Retry
  // 2" over a Solana row whose own Rescan was greyed): said, never offered.
  // The press asks the server to skip them too (`skip_refused`).
  const heldN = Math.min(job?.retry_held?.count ?? 0, retryable);
  const canRetry = retryable - heldN;
  const heldOn = Object.entries(job?.retry_held?.chains ?? {}).map(([c, short]) => {
    const b = now?.[c];
    return `${c}, ${b ? refusedWords(b) : short}`;
  }).join("; ");
  const first = items.slice(0, shown);
  const rest = items.slice(shown);
  return (
    <div className="attention">
      {job && !live && retryable > 0 && (
        <div className="attention-retry small">
          <span>
            Rescan job #{job.id}: {canRetry > 0
              ? <>{num(canRetry)} can be asked again</>
              : <>nothing can be asked again now</>}
            {heldN > 0 && <> · {num(heldN)} held ({heldOn})</>}
            {" "}— a permanent failure (a bad address, an unsupported chain) is left as it is.
          </span>
          {canRetry > 0 && (
            <button className="primary tiny" disabled={busy} onClick={onRetry}
                    title="Put the retryable failures and the cancelled contracts back in the line, attempts cleared; a partial one gets back only what it is missing (its top-traders walk, or its holders). A permanent failure stays as it is, and so does a contract on a chain that cannot be scanned now.">
              Retry {num(canRetry)}
            </button>
          )}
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

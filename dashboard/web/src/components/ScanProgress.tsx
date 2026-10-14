// Live progress for Discovery's scans: one holder scan pressed now, the
// scans running on the server, and the Rescan-all JOB (owner, 2026-10-14
// master prompt, 3.3).
//
// NOTHING HERE FETCHES. Every figure comes from the ONE read the Discovery
// page already polls (`/discovery/queue` -> `discovery_queue.status()`:
// `job` and `scans_running`), handed down as props -- a component that
// polled would be a second clock on the page (dashboard.md). The only timer
// is the shared one-second RENDER tick (`useSecondTick`) behind the elapsed
// counters, mounted only while something is running.
//
// The rules the panel keeps, each from the brief:
//   * the state is the SERVER's, computed from the job's rows on every read
//     -- a job whose rows all ended is never drawn running, and partial is
//     never drawn as completed;
//   * an ETA only from OBSERVED throughput (`eta_s`), and "not enough
//     measurements yet" until there is one -- never a guess;
//   * the blocker is the most useful one the server names; the Helius
//     sentence appears ONLY when the server marks the blocker as Helius
//     evidence, and names the env var, never a key;
//   * the indicator animates only while work is live and stops under
//     reduced motion (`.scan-progress` in styles.css).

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
  /** The owner's Helius sentence: present only on Helius evidence. */
  message?: string;
  pending?: string;
  derived?: boolean;
  env?: string;
  retry_at?: number | null;
}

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

const nameOf = (r: { symbol?: string | null; token: string }) =>
  r.symbol ? `$${r.symbol}` : `${r.token.slice(0, 4)}…${r.token.slice(-4)}`;

/** Seconds since `since`, on the shared tick, on the SERVER's clock (`skew`
 *  = server time minus this browser's, from the read). */
function Elapsed({ since, skew }: { since: number | null | undefined; skew: number }) {
  useSecondTick();
  if (!since) return <span className="muted">—</span>;
  const now = Date.now() / 1000 + skew;
  return <span className="mono">{dur(Math.max(0, now - since))}</span>;
}

/** The blocker, in the server's words. The Helius sentence only when the
 *  server says the evidence is Helius's. */
export function BlockerLine({ b }: { b: ScanOutcome }) {
  return (
    <div className={`scan-blocker ${b.helius ? "helius" : ""}`} role="status">
      <b>{b.label ?? b.code}</b>
      {b.why ? <> — {b.why}</> : null}
      {b.retry_at ? <span className="muted"> · next try {stamp(b.retry_at)}</span> : null}
      {b.helius && b.message ? <p className="scan-helius">{b.message}</p> : null}
    </div>
  );
}

/** A holder scan in flight: this page's press, or one the server says is
 *  running (pressed before a reload, or in another tab). */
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

/** The Rescan-all job: live while it runs, its summary once it ends. */
export function JobProgress({ job, skew, busy, onCancel, onRetry, onOpenRun }: {
  job: RescanJob;
  skew: number;
  busy?: boolean;
  onCancel: () => void;
  onRetry: () => void;
  onOpenRun: (id: number) => void;
}) {
  const st = String(job.state);
  const live = jobIsLive(job);
  const pct = job.total > 0 ? Math.min(100, Math.round((job.processed / job.total) * 100)) : 0;
  // A resumed job is timed from the resume (the server's `timed_from`), so
  // a retry the next morning never reads "1d elapsed".
  const began = job.timed_from ?? job.started_at ?? job.created_at ?? null;
  const skipped = Object.entries(job.skipped_by_reason ?? {}).filter(([, n]) => !!n);
  const failures = job.failures ?? [];
  // The SERVER's count of what Retry puts back: a permanent failure
  // (invalid address, unsupported chain) is not in it.
  const retryable = job.retryable ?? ((job.failed || 0) + (job.partial || 0) + (job.cancelled || 0));
  // The final sentence: partial is never success, and failed says so.
  const summary = !live && (
    st === "completed"
      ? `Finished: ${num(job.succeeded)} of ${num(job.total)} contracts rescanned with a complete result.`
      : st === "partial"
        ? `Finished with gaps — ${num(job.succeeded)} complete, ${num(job.partial)} partial, ${num(job.failed)} failed. Partial is not success: those contracts still need a full read.`
        : st === "failed"
          ? `Finished: every one of ${num(job.failed)} contracts failed — reasons below.`
          : st === "cancelled"
            ? `Cancelled: ${num(job.processed)} of ${num(job.total)} were scanned before it stopped; ${num(job.cancelled ?? 0)} were not.`
            : null);
  return (
    <div className={`scan-progress ${live ? "live" : "done"} ${st}`} role="status" aria-live="polite">
      <div className="scan-head">
        <span className={`dot ${live ? (st === "paused" ? "warn" : "ok pulse") : st === "completed" ? "ok" : st === "cancelled" ? "off" : st === "failed" ? "bad" : "warn"}`}
              aria-hidden="true" />
        <b>{job.kind === "SELECTED" ? "Rescan selected" : "Rescan all"}</b>
        <span className="muted small">job #{job.id}</span>
        <Badge tone={STATE_TONE[st] ?? "muted"}>{STATE_WORD[st] ?? st}</Badge>
        <span className="muted small">
          {job.resumed_at ? "resumed" : "started"} {stamp(began)} · {live
            ? <><Elapsed since={began} skew={skew} /> elapsed</>
            : <>took {dur(job.elapsed_s ?? null)}</>}
        </span>
        <span className="scan-actions">
          {live && (
            <button className="ghost tiny" disabled={busy} onClick={onCancel}
                    title="Stop: the contracts still waiting are cancelled (kept, with the reason); the one being scanned finishes">
              Cancel
            </button>
          )}
          {!live && retryable > 0 && (
            <button className="tiny" disabled={busy} onClick={onRetry}
                    title="Put the retryable failures and the cancelled contracts back in the line, attempts cleared; a partial one gets back only what it is missing (its top-traders walk, or its holders). A permanent failure stays as it is.">
              Retry {num(retryable)}
            </button>
          )}
        </span>
      </div>
      <div className={`scan-bar ${live && st !== "paused" ? "moving" : ""}`}
           role="progressbar" aria-valuemin={0} aria-valuemax={job.total}
           aria-valuenow={job.processed}
           aria-label={`${job.processed} of ${job.total} contracts processed`}>
        <span style={{ transform: `scaleX(${pct / 100})` }} />
      </div>
      <div className="scan-facts small">
        <span><b>{num(job.processed)}</b> of {num(job.total)} processed</span>
        <span className="ok">{num(job.succeeded)} complete</span>
        {!!job.partial && <span className="warn">{num(job.partial)} partial</span>}
        {!!job.failed && <span className="bad">{num(job.failed)} failed</span>}
        {!!job.cancelled && <span className="muted">{num(job.cancelled)} cancelled</span>}
        {!!job.skipped && <span className="muted">{num(job.skipped)} skipped</span>}
        <span title="notable holders kept, of the holders read">
          {num(job.holders ?? null)} holders found{job.holders_read != null ? ` (of ${num(job.holders_read)} read)` : ""}
        </span>
        <span title="traders the job's top-traders walks ranked, each walk once">
          {num(job.traders ?? null)} traders ranked
        </span>
        {!!job.walks_pending && <span className="muted">{num(job.walks_pending)} walk{job.walks_pending === 1 ? "" : "s"} still to finish</span>}
        {live && (
          <span className="muted" title={job.eta_basis ?? undefined}>
            {job.eta_s != null ? <>about {dur(job.eta_s)} left</> : (job.eta_basis ?? "no estimate yet")}
          </span>
        )}
      </div>
      {live && job.current && (
        <div className="small">
          Now: {job.current.stage ?? "scanning"} of <b>{nameOf(job.current)}</b>{" "}
          <span className="muted">{job.current.chain}</span>
          {job.current.started_at ? <span className="muted"> · <Elapsed since={job.current.started_at} skew={skew} /></span> : null}
        </div>
      )}
      {job.blocker && <BlockerLine b={job.blocker} />}
      {summary && <p className="scan-summary">{summary}</p>}
      {skipped.length > 0 && (
        <p className="muted small" style={{ margin: "4px 0 0" }}>
          Skipped: {skipped.map(([why, n]) => `${num(n ?? null)} ${why}`).join(" · ")}
        </p>
      )}
      {failures.length > 0 && (
        <details className="scan-failures" open={!live && failures.length <= 5}>
          <summary>{num(failures.length + (job.failures_more || 0))} failed or partial — why</summary>
          <ul>
            {failures.map((f) => (
              <li key={f.id}>
                <b>{nameOf(f)}</b> <span className="muted small">{f.chain}</span>{" "}
                <Badge tone={f.code === "PARTIAL" ? "warn" : "bad"}
                       title={f.retryable ? "worth asking again" : "permanent: asking again changes nothing"}>
                  {f.label ?? f.code}
                </Badge>{" "}
                <span className="small">{f.why ?? ""}</span>
                <span className="muted small">
                  {" "}· {f.retryable ? "retryable" : "permanent"}
                  {f.attempts ? ` · ${f.attempts} attempt${f.attempts === 1 ? "" : "s"}` : ""}
                </span>
                {f.run_id ? <>{" "}<button className="ghost tiny" onClick={() => onOpenRun(f.run_id!)}>Open run</button></> : null}
              </li>
            ))}
          </ul>
          {!!job.failures_more && <p className="muted small">and {num(job.failures_more)} more.</p>}
        </details>
      )}
    </div>
  );
}

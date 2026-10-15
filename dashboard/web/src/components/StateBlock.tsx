// Every "nothing to show here" a page can be in, said ONE way.
//
// The 2026-10-14 UX brief: the interface "too often exposes raw backend
// information without explaining it". A failed read was "Could not load
// this panel." over the raw exception, an empty one "Nothing recorded yet."
// whatever had been looked at, and each page that wanted better wrote its
// own. Each block here leads with the CONCLUSION (what the reader is
// looking at), then one or two plain lines (why, and how reliable), then
// the action -- and the raw text only under a collapsed "Technical
// details". It never draws a conclusion the read does not support: a
// failed read is not a finding, unknown is not zero, a refusal is not a
// verdict, and our own server's error is never a provider's.
//
//   LoadingBlock          the shaped skeleton (reserves the height)
//   EmptyBlock            the read succeeded and there is nothing: what was
//                         checked, why nothing
//   PartialBlock          what was read / what failed / what is missing
//   StaleBlock            the last good update, and the refresh pending or
//                         failed
//   ProviderFailureBlock  a NAMED provider, its reason in plain words, the
//                         action (only where the payload names one)
//   InsufficientBlock     which evidence is missing; no conclusion
//   ReadFailedBlock       our own read failed, classified from its cause
//
// `ui.tsx` renders these (Body, Loading, StaleNote, Skeleton), so this file
// imports only react, the icon set, the shared tick and a type -- never
// ui.tsx, the rule TableFrame keeps for the same reason.

import { Icon, type IconName } from "../lib/icons";
import { useSecondTick } from "../lib/ticker";
import type { FailureCause } from "../lib/refresh";

// "ok" only for a NoticeBlock whose payload concluded success (a scan's
// COMPLETE outcome); no read state below is ever ok.
type Tone = "bad" | "warn" | "info" | "muted" | "ok";

/** The raw text, folded. Nothing at all when there is none. */
export function TechDetails({ text }: { text?: string | null }) {
  if (!text) return null;
  return (
    <details className="sb-tech">
      <summary>Technical details</summary>
      <code>{text}</code>
    </details>
  );
}

function Block({ kind, tone, icon, title, children, actions, details, className }: {
  kind: string;
  tone: Tone;
  icon: IconName;
  title: React.ReactNode;
  children?: React.ReactNode;
  actions?: React.ReactNode;
  /** The raw text, folded; or a caller's own folded list (NoticeBlock). */
  details?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={`state-block sb-${tone}${className ? ` ${className}` : ""}`}
         data-state={kind} role="status">
      <span className="sb-icon" aria-hidden="true"><Icon name={icon} size={16} /></span>
      <div className="sb-body">
        <p className="sb-title">{title}</p>
        {children}
        {actions && <div className="sb-actions">{actions}</div>}
        {typeof details === "string" || details == null
          ? <TechDetails text={details as string | null | undefined} /> : details}
      </div>
    </div>
  );
}

/**
 * A state its PAYLOAD already explains in its own words, in the same shape
 * as every block here: Discovery's scan outcomes (the Discovery adoption,
 * 2026-10-15), whose badge and which-try lead the title, whose ONE served
 * sentence (`scan_outcome.sentence`) is the line, and whose actions --
 * Open saved result, Rescan -- sit under it. The caller picks the tone and
 * the icon from the payload's code; nothing here classifies or rewords it.
 * The raw details are folded like every block's (`details`: the raw text,
 * or the caller's own collapsed list).
 */
export function NoticeBlock({ kind = "notice", tone, icon, title, children, actions,
                              details, className }: {
  kind?: string;
  tone: Tone;
  icon: IconName;
  title: React.ReactNode;
  children?: React.ReactNode;
  actions?: React.ReactNode;
  details?: React.ReactNode;
  className?: string;
}) {
  return (
    <Block kind={kind} tone={tone} icon={icon} title={title} actions={actions}
           details={details} className={className}>
      {children}
    </Block>
  );
}

function Retry({ onRetry }: { onRetry?: () => void }) {
  // A real (secondary) button: as a ghost it read as a stray word.
  return onRetry
    ? (
      <button type="button" className="tiny" onClick={onRetry}>
        <Icon name="refresh" size={12} /> Retry
      </button>
    )
    : null;
}

/** "14:02" -- a clock time does not need a ticking re-render to stay true. */
function clockOf(ms: number): string {
  return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** "4 min" / "2 h" / "3 d": an age in words, from epoch ms. */
function ageWords(ms: number): string {
  const s = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  if (s < 60) return "under a minute";
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h`;
  return `${Math.floor(s / 86400)} d`;
}

const listOf = (xs: React.ReactNode[]) =>
  xs.map((x, i) => <span key={i}>{i > 0 && " · "}{x}</span>);

// ----------------------------------------------------------------- loading --

/** A placeholder shaped like the rows it stands for. It reserves their
 *  height, so nothing jumps when the data lands; `label` is what a screen
 *  reader hears ("Loading the token list"). */
export function LoadingBlock({ rows = 4, label = "Loading" }: {
  rows?: number;
  label?: string;
}) {
  return (
    <div className="skel" aria-busy="true" aria-label={label}>
      {Array.from({ length: Math.max(1, rows) }).map((_, i) => (
        <span key={i} className="skel-row" style={{ width: `${92 - i * 11}%` }} />
      ))}
    </div>
  );
}

// ------------------------------------------------------------------- empty --

/**
 * The read SUCCEEDED and there is nothing. Says what was checked and why
 * nothing is there; with neither given, it says the one thing it knows --
 * the read answered, at that time, with nothing in it -- so an empty list
 * never looks like a failure, or a failure like an empty list.
 * (`empty` stays in the class list: ops/qa.py reads `.empty` as a page's
 * legitimate empty state.)
 */
export function EmptyBlock({ title, checked, why, action, at, details }: {
  /** The conclusion: "No token matches these filters." */
  title: React.ReactNode;
  /** What was looked at: "every alerted token on SOLANA". */
  checked?: React.ReactNode;
  /** Why nothing is there: "no scan has run yet". */
  why?: React.ReactNode;
  /** One next step: a button or a link. */
  action?: React.ReactNode;
  /** Epoch ms the read answered (`useLive`'s `updatedAt`). */
  at?: number | null;
  /** The raw answer or query, folded like every block's. */
  details?: string | null;
}) {
  return (
    <Block kind="empty" tone="muted" icon="search" title={title}
           className="sb-empty empty" actions={action} details={details}>
      {checked && <p className="sb-line"><span className="sb-key">Checked</span> {checked}</p>}
      {why && <p className="sb-line">{why}</p>}
      {!checked && !why && (
        <p className="sb-line sb-hint">
          {at ? `Checked at ${clockOf(at)}: ` : ""}the read succeeded and returned nothing.
        </p>
      )}
    </Block>
  );
}

// ----------------------------------------------------------------- partial --

/**
 * Some of it came back. Each list is left out when empty, so "Failed" is
 * never printed over nothing. The page still renders what WAS read below.
 */
export function PartialBlock({ title = "Only part of this could be read", read, failed,
                               missing, note, details, onRetry }: {
  title?: React.ReactNode;
  /** What succeeded. */
  read?: React.ReactNode[];
  /** What was asked for and failed. */
  failed?: React.ReactNode[];
  /** What is not there at all (never collected, not offered). */
  missing?: React.ReactNode[];
  /** One line on what the gap means for the figures shown. */
  note?: React.ReactNode;
  details?: string | null;
  onRetry?: () => void;
}) {
  const rows: [string, React.ReactNode[] | undefined][] =
    [["Read", read], ["Failed", failed], ["Missing", missing]];
  return (
    <Block kind="partial" tone="warn" icon="layers" title={title} details={details}
           actions={<Retry onRetry={onRetry} />}>
      <dl className="sb-list">
        {rows.filter(([, xs]) => xs && xs.length).map(([k, xs]) => (
          <div key={k} className="sb-row">
            <dt>{k}</dt>
            <dd>{listOf(xs!)}</dd>
          </div>
        ))}
      </dl>
      {note && <p className="sb-line sb-hint">{note}</p>}
    </Block>
  );
}

// ------------------------------------------------------------------- stale --

/**
 * §39: the figures below are the last GOOD read, and they are older than
 * they look. Names the last successful update and whether a refresh is on
 * its way or failed. A stale read always had a good one before it (no data
 * at all is a failed read), so `updatedAt` is there; if it ever is not,
 * its age is not known -- said as that, never as zero.
 */
export function StaleBlock({ what, updatedAt, refresh = "failed", error, cause, onRetry }: {
  /** The read(s), in the reader's words: "the token list". */
  what?: string;
  /** Epoch ms of the last SUCCESSFUL read (`useLive`'s `updatedAt`). */
  updatedAt: number | null;
  refresh?: "failed" | "pending";
  /** The raw failure, for Technical details. */
  error?: string | null;
  cause?: FailureCause;
  onRetry?: () => void;
}) {
  useSecondTick();
  const why = refresh === "failed" && (error || cause != null)
    ? describeFailure(error, cause).because : "";
  return (
    <Block kind="stale" tone="warn" icon="clock"
           title={<><b className="stale-word">Stale</b> Showing the last good read</>}
           details={error} actions={<Retry onRetry={onRetry} />}>
      <p className="sb-line">
        {updatedAt
          ? <>Last successful update {ageWords(updatedAt)} ago, at {clockOf(updatedAt)}.</>
          : "The last successful update's age is not known."}
      </p>
      <p className="sb-line sb-hint">
        {refresh === "pending"
          ? `A refresh${what ? ` of ${what}` : ""} is on its way.`
          : `The latest refresh${what ? ` of ${what}` : ""} failed${why ? `: ${why}` : ""}.`}
      </p>
    </Block>
  );
}

// -------------------------------------------------------- provider failure --

/** The provider vocabulary (`providers/core.py`), plus Helius's used-up
 *  allowance, which is not a 429 burst. */
export type ProviderState =
  | "unavailable" | "rate_limited" | "exhausted" | "unsupported" | "failed" | "partial";

const PROVIDER_SAYS: Record<ProviderState, { title: string; tone: Tone; why: string; act: string }> = {
  unavailable: { title: "is not set up", tone: "muted",
                 why: "No key is configured, so nothing is asked of it.",
                 act: "Add its key in Railway to turn it on." },
  rate_limited: { title: "asked us to slow down", tone: "warn",
                  why: "It refused calls for asking too often. Nothing was concluded from the refusal.",
                  act: "Nothing to do: calls resume on their own after the cooldown." },
  exhausted: { title: "has no credits left", tone: "bad",
               why: "Its allowance is used up, so calls are skipped rather than retried.",
               act: "Set a new key in Railway, or wait for the allowance to reset." },
  unsupported: { title: "does not serve this", tone: "muted",
                 why: "Its plan or this chain is not covered. A limit of the provider, not a fault.",
                 act: "Nothing to fix here." },
  failed: { title: "did not answer", tone: "bad",
            why: "The call failed. What is missing here is not a finding about the data.",
            act: "Retry later; Providers shows how it is answering." },
  partial: { title: "answered in part", tone: "warn",
             why: "Some of what was asked came back; the rest did not.",
             act: "The figures shown are what came back." },
};

/**
 * A NAMED provider could not serve this. Only for a payload that names the
 * provider and its state: a read of OUR server that failed is a
 * `ReadFailedBlock`, whatever its text mentions. `env` is the variable's
 * NAME, never its value.
 */
export function ProviderFailureBlock({ provider, state, reason, env, until, action,
                                       details, onRetry }: {
  /** "Helius", "Zerion". */
  provider: string;
  state: ProviderState;
  /** Plain words that replace the state's default sentence. */
  reason?: React.ReactNode;
  /** The env var to set, by NAME (unavailable / exhausted). */
  env?: string;
  /** Epoch SECONDS when calls resume (cooldown end, next probe). */
  until?: number | null;
  /** Replaces the state's default action line; `null` draws none, for a
   *  `reason` that already says what to do (a served sentence: a second
   *  "Set HELIUS_API_KEY" line under "Check Helius usage/quota" said the
   *  action twice, the Discovery adoption). */
  action?: React.ReactNode;
  details?: string | null;
  onRetry?: () => void;
}) {
  const s = PROVIDER_SAYS[state];
  const resume = until ? ` Calls resume at ${clockOf(until * 1000)}.` : "";
  const act = action !== undefined ? action
    : env && (state === "unavailable" || state === "exhausted") ? `Set ${env} in Railway.` : s.act;
  return (
    <Block kind="provider" tone={s.tone} icon="plug" title={`${provider} ${s.title}`}
           details={details} actions={<Retry onRetry={onRetry} />}>
      <p className="sb-line">{reason ?? s.why}{resume}</p>
      {act && <p className="sb-line sb-hint">{act}</p>}
    </Block>
  );
}

// ------------------------------------------------------------ insufficient --

/**
 * Some evidence exists, not enough to conclude. Names what is missing and,
 * if known, what would settle it -- and draws NO conclusion: thin data is
 * not a bad verdict and not a good one.
 */
export function InsufficientBlock({ title = "Not enough evidence to conclude", missing = [],
                                    reasons = [], have, need, details }: {
  title?: React.ReactNode;
  /** Which evidence is missing, as ITEMS: "a closed position", "a 30D
   *  window". Joined on one line. */
  missing?: React.ReactNode[];
  /** Why, as SENTENCES: one line each. Behaviour's gaps are explanations
   *  ("bot and arbitrage scores need per-transaction timing; ..."), and
   *  joined with " · " under "Missing" they read as one run-on list of
   *  things that do not exist (the adopt review, 2026-10-15). */
  reasons?: React.ReactNode[];
  /** What IS there, one line: "2 buys, no sells yet". */
  have?: React.ReactNode;
  /** What would settle it: "one closed position". */
  need?: React.ReactNode;
  details?: string | null;
}) {
  return (
    <Block kind="insufficient" tone="info" icon="chart" title={title} details={details}>
      {missing.length > 0 && (
        <p className="sb-line"><span className="sb-key">Missing</span> {listOf(missing)}</p>
      )}
      {reasons.length > 0 && (
        <ul className="sb-reasons">{reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
      )}
      {have && <p className="sb-line"><span className="sb-key">On record</span> {have}</p>}
      {need && <p className="sb-line sb-hint">Needs {need} before it can say anything.</p>}
    </Block>
  );
}

// ------------------------------------------------------------- read failed --

export type FailureKind =
  | "auth" | "rate" | "server" | "unreachable" | "timeout" | "missing" | "refused"
  | "answer" | "unknown";

export interface Failure {
  kind: FailureKind;
  /** Three or four words: "No answer in time". */
  headline: string;
  /** One plain sentence: what happened, never whose fault it was not. */
  plain: string;
  /** What to do. */
  action: string;
  /** The same cause as a clause, for "the refresh failed: <because>";
   *  empty when nothing is known beyond "it failed". */
  because: string;
  tone: Tone;
  icon: IconName;
  /** The HTTP status, when there was one. */
  status: number | null;
}

const KINDS: Record<FailureKind, Omit<Failure, "kind" | "status">> = {
  auth: { because: "the server refused this dashboard's sign-in",
    headline: "Not allowed to read this", tone: "warn", icon: "shield",
          plain: "The server refused this dashboard's sign-in for this read.",
          action: "Sign in again with the admin token." },
  rate: { because: "the server asked the dashboard to slow down",
    headline: "Too many requests", tone: "warn", icon: "clock",
          plain: "The server asked the dashboard to slow down.",
          action: "It retries on its own, or press Retry in a minute." },
  server: { because: "the server answered with an error",
    headline: "The server failed on this read", tone: "bad", icon: "alert",
            plain: "RayTrack's own server answered with an error. Nothing here is a finding about the data.",
            action: "Retry. If it keeps failing, Health shows what is down." },
  unreachable: { because: "the server could not be reached",
    headline: "Could not reach the server", tone: "warn", icon: "plug",
                 plain: "No answer came back: the server may be restarting after a deploy, or the connection dropped.",
                 action: "Retry in a moment." },
  timeout: { because: "the server did not answer in time",
    headline: "No answer in time", tone: "warn", icon: "clock",
             plain: "The server did not answer in time, so the read was stopped.",
             action: "Retry: a heavy first read can be slow." },
  missing: { because: "the server has no record here",
    headline: "Nothing at this address", tone: "muted", icon: "search",
             plain: "The server has no record here.",
             action: "Check the link, or go back to the list." },
  refused: { because: "the server refused the request",
    headline: "The server refused the request", tone: "warn", icon: "filter",
             plain: "It did not accept the request as asked.",
             action: "Clear the filters and retry." },
  answer: { because: "its answer could not be read",
    headline: "The answer could not be read", tone: "bad", icon: "alert",
            plain: "The server sent something other than the data this page reads, usually while a new release lands.",
            action: "Reload the page." },
  unknown: { because: "",
    headline: "The read failed", tone: "bad", icon: "alert",
             plain: "Nothing came back that this page could show. Nothing here is a finding about the data.",
             action: "Retry." },
};

// A hand-fetched read has only its text. Only OUR strings and the bare HTTP
// status texts `api.ts` falls back to are read: "429" or "rate limit"
// INSIDE a server's detail is that server quoting a provider, and calling
// it our rate limit would blame the wrong party.
const STATUS_TEXT: Record<string, number> = {
  "unauthorized": 401, "forbidden": 403, "not found": 404, "too many requests": 429,
  "internal server error": 500, "bad gateway": 502, "service unavailable": 503,
  "gateway timeout": 504,
};

function causeFromText(error: string): FailureCause {
  const t = error.trim().replace(/^(Api)?Error:\s*/i, "");
  const status = STATUS_TEXT[t.toLowerCase()];
  if (status) return status;
  if (/^the server did not answer in \d+s$/i.test(t)) return "timeout";
  if (/^(TypeError:\s*)?(Failed to fetch|NetworkError when attempting to fetch resource\.?|Load failed)$/i.test(t))
    return "network";
  if (/^SyntaxError:/i.test(t)) return "answer";
  return null;
}

/** A failed read, in plain words, from its cause -- or, for a read that
 *  kept only its text, from our own strings and nothing else. */
export function describeFailure(error?: string | null, cause?: FailureCause): Failure {
  const c = cause ?? (error ? causeFromText(error) : null);
  const status = typeof c === "number" ? c : null;
  const kind: FailureKind =
    c === "timeout" ? "timeout"
      : c === "network" ? "unreachable"
        : c === "answer" ? "answer"
          : status === 401 || status === 403 ? "auth"
            : status === 429 ? "rate"
              : status === 404 || status === 410 ? "missing"
                : status === 502 || status === 504 ? "unreachable"
                  : status !== null && status >= 500 ? "server"
                    : status !== null && status >= 400 ? "refused"
                      : "unknown";
  return { kind, status, ...KINDS[kind] };
}

/**
 * OUR read failed: the conclusion ("Could not load the token list"), why in
 * plain words, what to do, a Retry, and the raw exception folded under
 * Technical details. A 200 that says `ok: false` passes its `refusal`: the
 * server's own reason is plain words, said as the server's.
 */
export function ReadFailedBlock({ what, error, cause, refusal, onRetry, title: said }: {
  /** The read, in the reader's words: "the token list". */
  what?: string;
  error?: string | null;
  cause?: FailureCause;
  /** A 200 `{ok: false, reason}`: the server could not read it, and said why. */
  refusal?: string;
  onRetry?: () => void;
  /** The conclusion when what failed was an ACTION of ours, not a read
   *  ("That scan could not be started"): "Could not load" would misname it. */
  title?: string;
}) {
  const title = said ?? `Could not ${refusal !== undefined ? "read" : "load"} ${what ?? "this"}`;
  if (refusal !== undefined)
    return (
      <Block kind="refused-read" tone="warn" icon="alert" title={title}
             actions={<Retry onRetry={onRetry} />}>
        <p className="sb-line"><span className="sb-key">The server said</span> {refusal}</p>
        <p className="sb-line sb-hint">A refusal to read is not a finding about the data.</p>
      </Block>
    );
  const f = describeFailure(error, cause);
  const details = [f.status !== null ? `HTTP ${f.status}` : null, error]
    .filter(Boolean).join(" · ");
  return (
    <Block kind={`failed-${f.kind}`} tone={f.tone} icon={f.icon} title={title}
           details={details || null}
           actions={<Retry onRetry={onRetry} />}>
      <p className="sb-line"><b>{f.headline}.</b> {f.plain}</p>
      <p className="sb-line sb-hint">{f.action}</p>
    </Block>
  );
}

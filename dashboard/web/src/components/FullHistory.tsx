// What a top-traders walk ranked over, and "Read the full history".
//
// THE 2026-10-15 CALI REPORT ("watching Cali, it shows wrong Top traders
// data"): "Top traders — 30 of top 30" sat over $1-$30 traders of a $268K
// token. The walk had read the NEWEST 1,000 of at least 10,000 transactions;
// the token's real top traders -- above all its early buyers -- were in the
// 9,000 it never read. A partial walk's ranking is "most profitable in what
// was read", never "top 30", and every surface says so in the SERVER's
// words (`top_traders.scope_of`), so the web and Telegram never disagree.
//
// `FullHistoryAction` asks for the rest: ONE deeper walk, queued through
// the same line every scan's walk uses, at the walk's own pool. Its cost is
// said BEFORE the press (`full_history_estimate`, from the transactions the
// walk saw -- a floor said as a floor), and it is refused, with the reason
// on the control, while the Helius allowance is used up. The run page's
// panel and the Top traders tab both draw it.

import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { toast } from "../lib/toast";
import { NoticeBlock } from "./StateBlock";

/** `top_traders.scope_of`: what a walk's ranking is over. */
export interface WalkScope {
  complete: boolean;
  read: number;
  seen: number;
  /** The signature walk did not reach the first transaction: `seen` is a
   *  floor ("at least"). */
  seen_floor: boolean;
  /** The earliest slice read is the token's launch (its first buyers). */
  launch: boolean;
  newest?: number;
  earliest?: number;
  unread?: number;
  stopped?: string | null;
  short?: string;
  headline?: string | null;
  caveat?: string | null;
}

/** `top_traders.full_history_offer`: the control's state for one walk. */
export interface FullHistory {
  walk_run_id: number;
  estimate: {
    calls: number; credits: number; max_calls?: number; max_credits?: number;
    at_least: boolean; will_complete: "yes" | "if_no_more" | "no" | string;
    reads?: number; of?: number; cap?: number; sentence: string;
  } | null;
  available: boolean;
  why_not: string | null;
  blocked?: boolean;
  request: {
    state: "QUEUED" | "RUNNING" | "DONE" | "FAILED" | string;
    position?: number | null;
    walk_run_id?: number | null;
    error?: string | null;
    requested_at?: number | null;
  } | null;
  /** `top_traders.full_read_answer`: what a DONE ask's walk came to. A
   *  DONE ask is NOT a full read by itself (the Cali review, D1: a 429 on
   *  the full read's 2nd signature call left 10 transactions, and the
   *  panel said "Read in full on request"). Null when nothing landed, or
   *  on the full read's own page (its depth words say it). */
  answer?: {
    walk_run_id: number;
    outcome: "complete" | "still_partial" | "cut_short" | "not_finished" | string;
    read?: number | null;
    ceiling?: string | null;
    sentence?: string | null;
  } | null;
  /** The server's sentence when the press is offered AGAIN: a full read a
   *  refusal cut short, or one that never finished. */
  retry?: string | null;
}

/** Whether a walk's ranking is over only part of the history. */
export const isPartial = (s: WalkScope | null | undefined): s is WalkScope =>
  !!s && s.complete === false && !!s.headline;

/** The caveat as a sentence: "The token's biggest ... read." */
const sentence = (s: string) => `${s.charAt(0).toUpperCase()}${s.slice(1)}.`;

/** The partial-read notice that leads a walk's table: the scope in the
 *  server's words, the size floor when one hid dust, and the action. */
export function PartialRead({ scope, floorUsd, dust, action }: {
  scope: WalkScope;
  floorUsd?: number | null;
  dust?: number | null;
  action?: React.ReactNode;
}) {
  return (
    <NoticeBlock kind="partial-read" tone="warn" icon="layers" className="tt-scope"
                 title={scope.headline}>
      {scope.caveat && <p className="sb-line">{sentence(scope.caveat)}</p>}
      {floorUsd != null && (dust ?? 0) > 0 && (
        <p className="sb-line sb-hint">
          {dust} more with a P&amp;L had a position under ${floorUsd.toLocaleString("en-US")} priced — counted, not ranked.
        </p>
      )}
      {action}
    </NoticeBlock>
  );
}

/** "Read the full history": the estimate, then the press -- or why it
 *  cannot be pressed, or where the asked read stands. `compact` (a table
 *  cell) arms first and says the cost on the arming row; the panel says
 *  it beside the button. `runId` is the run the press is about: the walk,
 *  or the scan it answered. */
export function FullHistoryAction({ runId, fh, onAsked, compact = false }: {
  runId: number;
  fh: FullHistory;
  onAsked?: () => void;
  compact?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [armed, setArmed] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const req = fh.request;
  const est = fh.estimate;
  const press = async () => {
    setBusy(true);
    setSaid(null);
    try {
      const got = await api.post<{ state?: string; position?: number | null; already?: boolean }>(
        `/discovery/runs/${runId}/top-traders/full-history`, {});
      const words = got?.state === "RUNNING" ? "a full read of it is running"
        : `queued${got?.position ? ` (#${got.position} in line)` : ""} — one walk at a time`;
      setSaid(words);
      toast.ok(`Read the full history: ${words}`);
      onAsked?.();
    } catch (e) {
      const why = e instanceof ApiError ? e.message : String(e);
      setSaid(why);
      toast.err(`Read the full history: ${why}`);
    } finally {
      setBusy(false);
      setArmed(false);
    }
  };
  // Where an asked read stands, in words: queued, running, landed (named,
  // with its page), or failed (and pressable again).
  if (req?.state === "QUEUED" || req?.state === "RUNNING") {
    return (
      <p className="small fh-state" role="status">
        <b>{req.state === "QUEUED" ? "Full read queued" : "Reading the full history…"}</b>
        {req.state === "QUEUED" && req.position ? <> · #{req.position} in line</> : null}
        <span className="muted"> · this updates by itself</span>
      </p>
    );
  }
  // Landed: "in full" ONLY when the server says that walk read everything;
  // one that met a full read's ceiling read FURTHER and is still partial
  // (the Cali review, D6). A full read a refusal cut short is neither: the
  // press below is offered again, with the server's `retry` sentence.
  const landed = fh.answer?.outcome === "complete" || fh.answer?.outcome === "still_partial"
    ? fh.answer : null;
  if (req?.state === "DONE" && landed) {
    return (
      <p className="small fh-state">
        {landed.outcome === "complete" ? "Read in full on request: " : "Read further on request (still partial): "}
        <Link to={`/admin/discovery?run=${landed.walk_run_id}`}>walk #{landed.walk_run_id}</Link>
        {landed.outcome !== "complete" && landed.ceiling
          ? <span className="muted"> — {landed.ceiling}</span> : null}
      </p>
    );
  }
  const failed = req?.state === "FAILED" ? (req.error || "the last full read failed") : null;
  const retry = fh.retry ?? null;
  const cost = est?.sentence ?? null;
  if (compact && !armed) {
    return (
      <span className="fh-compact">
        <button type="button" className="tiny" disabled={!fh.available || busy}
                title={fh.available ? cost ?? undefined : fh.why_not ?? undefined}
                onClick={(e) => { e.stopPropagation(); setArmed(true); }}>
          Read the full history
        </button>
        {!fh.available && fh.why_not && <span className="small muted fh-why">{fh.why_not}</span>}
        {fh.available && retry && <span className="small warn fh-why">{retry}</span>}
        {said && <span className="small muted fh-why" role="status">{said}</span>}
      </span>
    );
  }
  return (
    <div className="fh-action" onClick={(e) => e.stopPropagation()}>
      {failed && <p className="small bad">The last full read failed: {failed}</p>}
      {retry && (
        <p className="small warn">
          {retry}
          {fh.answer?.walk_run_id ? <> (<Link to={`/admin/discovery?run=${fh.answer.walk_run_id}`}>walk #{fh.answer.walk_run_id}</Link>)</> : null}
        </p>
      )}
      {cost && <p className="small fh-cost">{cost}</p>}
      <div className="fh-buttons">
        <button type="button" className={compact ? "tiny" : undefined}
                disabled={!fh.available || busy} title={fh.why_not ?? undefined}
                onClick={press}>
          {busy ? "Asking…" : compact ? "Yes, read it" : "Read the full history"}
        </button>
        {compact && <button type="button" className="tiny ghost" onClick={() => setArmed(false)}>Cancel</button>}
      </div>
      {!fh.available && fh.why_not && <p className="small muted fh-why">{fh.why_not}</p>}
      {said && <p className="small muted fh-why" role="status">{said}</p>}
    </div>
  );
}

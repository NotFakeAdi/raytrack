// What the machinery is doing, in one line.
//
// §5 asks the Command Centre four questions beyond "what happened": is
// anything wrong, is it covered, are alerts reaching anybody, and did it
// repair itself. It got four PANELS, and that was the mistake. Measured on
// the owner's screen at 2000px: 671px -- a whole screen, sitting above the
// alerts and deployments the page exists for -- spent on "off", "not
// configured" and three zeros. ALERT DELIVERY alone was 499px to show four
// numbers.
//
// The owner's verdict was "before was better" and "looks ugly", and they
// were right. Four answers that are nearly always the same answer do not
// each need a card. They need a line, and the line needs to be able to
// shout when the answer changes.
//
// So: one strip of chips, each linking to the page that owns the fact, and
// NEEDS YOU promoted to a real panel above it ONLY when there is something
// in it. "NEEDS YOU is first and stays first" still holds -- it is first,
// it is the only thing here that may take a whole panel, and an empty one
// is still a RESULT, said in one word instead of a box.
//
// Nothing is lost. Every number here is one click away on /admin/ops, which
// is the page that owns it and already renders the full document.
//
// No read of its own. This used to call `useLive("/ops/overview")`, which
// made the home page poll a THIRD endpoint -- see `ops/summary.py`.

import { Link } from "react-router-dom";
import type { Freshness } from "../lib/refresh";
import { Badge, Freshly, ago } from "../lib/ui";

interface Incident {
  id: number; subsystem: string; severity: string; title: string;
  occurrences: number; detected_at: number;
}
interface Repair {
  id: number; subsystem: string; playbook: string; action: string;
  status: string; verified: number; created_at: number;
  verification_result: string | null;
}
export interface OpsDoc {
  /** The section was built from a failed read, not from a quiet system. */
  read_failed?: boolean;
  enabled: boolean;
  why_off: string | null;
  needs_you: Incident[];
  repairs: Repair[];
  coverage: { state: string; active: number; stale: number; why: string;
              counts: Record<string, number> };
  routing: { configured: boolean; why: string; destinations: number;
             live_rules: number; families_unrouted: string[] };
  delivery: { state: string; sent: number; failed: number; facts: number;
              coalesced: number; deferred: number; delivering: boolean;
              messages_per_fact: number | null; why: string | null };
  supervisor: {
    state: string; repairing: boolean;
    workers: { state: string; registered: number; declared: number;
               by_state: Record<string, number> };
  };
  qa: { state: string; open_findings: number;
        browser: { available: boolean; state: string; why: string } };
}

export interface OpsHandle {
  error: string | null;
  state: Freshness;
  updatedAt: number | null;
  reload?: () => void;
}

const TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  HEALTHY: "ok", ACTIVE: "ok", PASS: "ok", VERIFIED: "ok",
  DEGRADED: "warn", STALE: "warn", WARN: "warn", PENDING: "warn",
  BLOCKED: "bad", FAIL: "bad", FAILED: "bad",
  OFF: "muted", NOT_CONFIGURED: "muted", UNKNOWN: "muted",
  BROWSER_QA_UNAVAILABLE: "muted",
};

const word = (s: string | null | undefined) =>
  (s ?? "unknown").replace(/_/g, " ").toLowerCase();

/** One fact and the page that owns it. A chip links only where there is
 *  somewhere to go; §29's rule about controls that do nothing, applied to
 *  something small enough to be tempting. */
function Chip({ label, to, title, children }: {
  label: string;
  to?: string;
  title?: string;
  children: React.ReactNode;
}) {
  const body = (
    <>
      <span className="sb-label">{label}</span>
      <span className="sb-value">{children}</span>
    </>
  );
  return to
    ? <Link className="sb" to={to} title={title}>{body}</Link>
    : <span className="sb" title={title}>{body}</span>;
}

export default function CommandOps({ doc, live: page }: {
  /** The `ops` section of `/command`. Null until the page's read lands. */
  doc: OpsDoc | null | undefined;
  /** The page's own read, for the loading, error and retry states. */
  live: OpsHandle;
}) {
  // A failed read is not a clean bill of health -- and it is not four empty
  // panels either. One line, saying which of the two this is.
  if (!doc) {
    if (page.error) {
      return (
        <div className="sysbar bad">
          <b>The operations layer could not be read.</b>
          <span className="muted">
            Nothing here is being asserted: this is a failed read, not a
            quiet system.
          </span>
          <span className="spacer" />
          {page.reload && (
            <button className="ghost tiny" onClick={page.reload}>Retry</button>
          )}
        </div>
      );
    }
    return (
      <div className="sysbar" aria-busy="true" aria-label="Loading">
        <span className="skel-row sb-wait" />
      </div>
    );
  }

  const d = doc;

  // A failed read of the operations layer arrives as `enabled: false` with
  // everything zeroed, which is indistinguishable from a switched-off one
  // unless the server says which. Saying "operations off -- nothing is
  // being supervised" about a layer that might be supervising perfectly
  // well is a claim built out of our own failure to look.
  if (d.read_failed) {
    return (
      <div className="sysbar bad">
        <b>The operations layer could not be read.</b>
        <span className="muted">{d.why_off}</span>
        <span className="spacer" />
        <Link to="/admin/ops">Operations →</Link>
      </div>
    );
  }

  const needs = d.needs_you ?? [];
  const repairs = d.repairs ?? [];
  const verified = repairs.filter((r) => r.verified).length;

  // Switched off is one sentence. It used to be a 110px panel saying that,
  // and three more panels of zeros underneath explaining what the zeros of
  // a switched-off system mean.
  if (!d.enabled) {
    return (
      <div className="sysbar off">
        <Badge tone="muted">operations off</Badge>
        <span>
          Nothing is being supervised, repaired or routed. {d.why_off}
        </span>
        <span className="spacer" />
        <Link to="/admin/ops">What this would do →</Link>
      </div>
    );
  }

  return (
    <>
      {needs.length > 0 && (
        <section className="panel needs-you">
          <header>
            <h2>Needs you</h2>
            <span className="note">
              Only what the system cannot safely resolve itself
            </span>
            {/* An incident list with no age is a list you cannot tell is
                stuck. It rides on the page's read, so this is that read. */}
            <Freshly state={page.state} updatedAt={page.updatedAt}
                     error={page.error} />
            <span className="panel-actions">
              <Link to="/admin/ops/incidents">All incidents →</Link>
            </span>
          </header>
          {needs.map((i) => (
            <div className="ops-row" key={i.id}>
              <Badge tone="bad">{i.severity}</Badge>
              <b>{i.title}</b>
              <span className="muted">
                {i.subsystem} · seen {i.occurrences}× · first{" "}
                {ago(i.detected_at)}
              </span>
              <span className="spacer" />
              <Link to="/admin/ops/incidents">Open</Link>
            </div>
          ))}
        </section>
      )}

      <div className="sysbar">
        {needs.length === 0 && (
          <Chip label="Needs you" to="/admin/ops/incidents">
            <span className="ok">nothing</span>
          </Chip>
        )}
        <Chip label="Coverage" to="/admin/ops" title={d.coverage.why}>
          <Badge tone={TONE[d.coverage.state] ?? "muted"}>
            {word(d.coverage.state)}
          </Badge>
          <span className="muted">
            {d.coverage.active} active
            {d.coverage.stale > 0 ? ` · ${d.coverage.stale} stale` : ""}
          </span>
        </Chip>
        <Chip label="Workers" to="/admin/ops"
              title={Object.entries(d.supervisor.workers.by_state)
                .map(([k, v]) => `${v} ${word(k)}`).join(" · ")}>
          <span className={d.supervisor.workers.state === "HEALTHY"
            ? "ok" : "warn"}>
            {d.supervisor.workers.registered} / {d.supervisor.workers.declared}
          </span>
        </Chip>
        <Chip label="Routing" to="/admin/settings/notifications"
              title={d.routing.why}>
          <Badge tone={d.routing.configured ? "ok" : "muted"}>
            {d.routing.configured ? "configured" : "not configured"}
          </Badge>
          {d.routing.configured && (
            <span className="muted">
              {d.routing.destinations} destination
              {d.routing.destinations === 1 ? "" : "s"}
            </span>
          )}
        </Chip>
        <Chip label="Sent · 24h" to="/admin/settings/notifications"
              title={d.delivery.why
                ?? (d.delivery.messages_per_fact !== null
                  ? `${d.delivery.messages_per_fact} message(s) per fact · `
                    + `${d.delivery.coalesced} folded`
                  : `${d.delivery.facts} fact(s) routed`)}>
          <span>{d.delivery.sent}</span>
          {d.delivery.failed > 0 && (
            <span className="bad">{d.delivery.failed} failed</span>
          )}
          {!d.delivery.delivering && (
            <span className="muted">observe only</span>
          )}
        </Chip>
        <Chip label="Self-heal" to="/admin/ops"
              title="Repaired means it ran. Verified means a separate check proved the new state.">
          {!d.supervisor.repairing
            ? <span className="muted">watching only</span>
            : repairs.length === 0
              ? <span className="ok">nothing needed</span>
              : (
                <span>
                  {verified} verified{" "}
                  <span className="muted">of {repairs.length}</span>
                </span>
              )}
        </Chip>
        <Chip label="Dashboard QA" to="/admin/ops/qa"
              title={d.qa.browser.available
                ? `${d.qa.open_findings} open finding(s)`
                : d.qa.browser.why}>
          <Badge tone={TONE[d.qa.state] ?? "muted"}>{word(d.qa.state)}</Badge>
        </Chip>
        <span className="spacer" />
        <Link to="/admin/ops">Operations →</Link>
      </div>
    </>
  );
}

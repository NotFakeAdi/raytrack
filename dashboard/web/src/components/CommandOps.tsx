// The four operations blocks on the Command Centre.
//
// §5. The page already answered "what happened". These answer the other
// four questions an operator opens it with:
//
//   NEEDS YOU     ideally empty, and an empty one is a RESULT, not a gap
//   COVERAGE      is the bot watching what it is supposed to watch
//   DELIVERY      where alerts are going, and whether they arrive
//   SELF-HEAL     what it fixed, and whether the fix was verified
//
// NEEDS YOU is first and stays first. It is the only block on the page
// that can say "stop reading and do something", and a screen that put it
// under four panels of counters would be a screen where it is missed.
//
// NO read of its own. This component used to call
// `useLive("/ops/overview")`, which made the Command Centre poll a THIRD
// endpoint -- the page whose whole point is that it is one request, and
// whose own docstring in `dashboard/api.py` says a third request is how it
// reached 790 an hour before. The four blocks are a section of `/command`
// now (`ops/summary.py`), and this component renders what it is handed.
//
// Each block is its own grid cell. Wrapped in a single `.widget`, the four
// panels stacked in one 440px column of a four-column grid and left three
// quarters of the row empty -- which is how it looked in production.

import { Link } from "react-router-dom";
import type { Freshness } from "../lib/refresh";
import { Badge, Body, Panel, Stat, ago } from "../lib/ui";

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

const TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  HEALTHY: "ok", ACTIVE: "ok", PASS: "ok", VERIFIED: "ok",
  DEGRADED: "warn", STALE: "warn", WARN: "warn", PENDING: "warn",
  BLOCKED: "bad", FAIL: "bad", FAILED: "bad",
  OFF: "muted", NOT_CONFIGURED: "muted", UNKNOWN: "muted",
  BROWSER_QA_UNAVAILABLE: "muted",
};

const word = (s: string | null | undefined) =>
  (s ?? "unknown").replace(/_/g, " ").toLowerCase();

export interface OpsHandle {
  error: string | null;
  state: Freshness;
  updatedAt: number | null;
  reload?: () => void;
}

export default function CommandOps({ doc, live: page }: {
  /** The `ops` section of `/command`. Null until the page's read lands. */
  doc: OpsDoc | null | undefined;
  /** The page's own read, for the loading, error and retry states. */
  live: OpsHandle;
}) {
  // `empty` is the page's verdict on the page's payload, not on this
  // section; passing it through would replace four explained panels with
  // one generic "Nothing recorded yet."
  const live = {
    data: doc ?? null,
    error: page.error,
    updatedAt: page.updatedAt,
    state: page.state === "empty" ? ("live" as Freshness) : page.state,
    reload: page.reload,
  };

  return (
    <>
      <div className="widget w-ops-needs">
        <Panel title="Needs you" live={live}
               note="Only what the system cannot safely resolve itself">
          <Body live={live} rows={2}>
            {(d) => {
              if (!d.enabled)
                return (
                  <p className="empty">
                    The operations layer is off, so nothing is being watched,
                    repaired or routed. {d.why_off}
                  </p>
                );
              if (!d.needs_you.length)
                return (
                  <p className="empty">
                    Nothing requires you right now.
                    {!d.routing.configured &&
                      " (Alert routing is unconfigured — that is listed below" +
                      " rather than here, because nothing is broken by it.)"}
                  </p>
                );
              return (
                <div>
                  {d.needs_you.map((i) => (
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
                </div>
              );
            }}
          </Body>
        </Panel>
      </div>

      <div className="widget w-ops-coverage">
        <Panel title="Autonomous coverage" live={live}
               note="ACTIVE means recent activity, never that a table has rows">
          <Body live={live} rows={2}>
            {(d) => (
              <>
                <div className="kpis">
                  <Stat label="Coverage" big
                        value={<Badge tone={TONE[d.coverage.state] ?? "muted"}>
                          {word(d.coverage.state)}</Badge>}
                        hint={d.coverage.why} to="/admin/ops" />
                  <Stat label="Workers"
                        value={`${d.supervisor.workers.registered} / ${d.supervisor.workers.declared}`}
                        tone={d.supervisor.workers.state === "HEALTHY"
                          ? "ok" : "warn"}
                        hint={Object.entries(d.supervisor.workers.by_state)
                          .map(([k, v]) => `${v} ${word(k)}`).join(" · ")}
                        to="/admin/ops" />
                  <Stat label="Dashboard QA"
                        value={<Badge tone={TONE[d.qa.state] ?? "muted"}>
                          {word(d.qa.state)}</Badge>}
                        hint={d.qa.browser.available
                          ? `${d.qa.open_findings} open finding(s)`
                          : word(d.qa.browser.state)}
                        to="/admin/ops/qa" />
                </div>
                {d.coverage.stale > 0 && (
                  <p className="note">
                    {d.coverage.stale} area(s) have gone quiet for longer than
                    their ceiling. That is not an error — it is the difference
                    between "watching" and "seeing something".
                  </p>
                )}
              </>
            )}
          </Body>
        </Panel>
      </div>

      <div className="widget w-ops-delivery">
        <Panel title="Alert delivery" live={live}
               note="Where signals go, and what was folded together on the way">
          <Body live={live} rows={2}>
            {(d) => (
              <>
                <div className="kpis">
                  <Stat label="Routing" big
                        value={<Badge tone={d.routing.configured ? "ok" : "muted"}>
                          {d.routing.configured ? "configured" : "not configured"}
                        </Badge>}
                        hint={d.routing.why}
                        to="/admin/settings/notifications" />
                  <Stat label="Destinations" value={d.routing.destinations}
                        hint={`${d.routing.live_rules} live rule(s)`}
                        to="/admin/settings/notifications" />
                  <Stat label="Sent · 24h" value={d.delivery.sent}
                        hint={d.delivery.messages_per_fact !== null
                          ? `${d.delivery.messages_per_fact} per fact · ${d.delivery.coalesced} folded`
                          : `${d.delivery.facts} fact(s) routed`} />
                  <Stat label="Failed" value={d.delivery.failed}
                        tone={d.delivery.failed ? "bad" : "ok"} />
                </div>
                {!d.routing.configured && (
                  <p className="empty">
                    <b>Alert destinations are not configured.</b> Nothing is
                    being broadcast in the meantime — an unconfigured route is
                    not a default route.{" "}
                    <Link to="/admin/settings/notifications">Set one up</Link>.
                  </p>
                )}
                {d.routing.configured && !d.delivery.delivering && (
                  <p className="note">Observe mode: {d.delivery.why}</p>
                )}
              </>
            )}
          </Body>
        </Panel>
      </div>

      <div className="widget w-ops-heal">
        <Panel title="Self-heal" live={live}
               note="Repaired means it ran. Verified means a check proved it">
          <Body live={live} rows={2}>
            {(d) => {
              if (!d.supervisor.repairing)
                return (
                  <p className="empty">
                    Watching only — <code>OPS_REPAIR_ENABLED</code> is not 1, so
                    problems are recorded and nothing is attempted.
                  </p>
                );
              if (!d.repairs.length)
                return (
                  <p className="empty">
                    Nothing has needed repairing. That is the desired state.
                  </p>
                );
              return (
                <div>
                  {d.repairs.slice(0, 6).map((r) => (
                    <div className="ops-row" key={r.id}>
                      <Badge tone={r.verified ? "ok" : "warn"}>
                        {r.verified ? "verified" : word(r.status)}
                      </Badge>
                      <b>{r.subsystem}</b>
                      <span className="muted">{r.action}</span>
                      <span className="spacer" />
                      <span className="muted">{ago(r.created_at)}</span>
                    </div>
                  ))}
                  <p className="note">
                    <Link to="/admin/ops">Every repair, with its before and
                    after</Link>
                  </p>
                </div>
              );
            }}
          </Body>
        </Panel>
      </div>
    </>
  );
}

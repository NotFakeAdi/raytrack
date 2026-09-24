// Operations: what is running, what was repaired, and what this system is
// not allowed to do.
//
// The last panel is the one that matters most and is the one a dashboard
// like this normally leaves out. A system that restarts its own workers
// should be able to show an operator, on a screen, exactly where its
// authority stops -- otherwise the only way to find out is to read the
// source, and the people who most need to know are the ones who will not.
//
// §14 and §15. Two reads: the overview (shared with the Command Centre)
// and the repair ledger.

import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Panel, Stat, Table, ago } from "../lib/ui";
import { API, Row, State, words } from "./OpsCommon";

interface Worker {
  name: string; critical: boolean; enabled: boolean; running: boolean;
  task: string; state: string; last_pass_ts: number | null;
  errors: number | null; passes: number | null; restarts: number;
  queue_depth: number | null; why: string | null;
}

interface Repair {
  id: number; playbook: string; subsystem: string; issue: string;
  action: string; previous_state: string | null; new_state: string | null;
  verification_result: string | null; verified: number; status: string;
  attempts: number; duration_ms: number | null; created_at: number;
}

interface Playbook {
  key: string; kind: string; issue: string; action: string;
  severity: string; subsystem: string | null; verifies: boolean;
  automatic: string; needs_human: boolean;
}

interface Overview {
  enabled: boolean;
  why_off: string | null;
  switches: Record<string, boolean | number>;
  supervisor: {
    state: string; enabled: boolean; repairing: boolean;
    passes: number; last_pass_ts: number | null; last_pass_ms: number | null;
    errors: number; last_error: string | null;
    playbooks: number; repairable: number; observe_only: number;
    workers: { state: string; workers: Worker[]; registered: number;
               declared: number };
    incidents: { needs_human: number;
                 incidents: { open: number };
                 repairs: Record<string, number> };
  };
  playbooks: Playbook[];
  human_boundary: { automatic: string[]; needs_human: string[];
                    never: Record<string, string> };
}

export default function Ops() {
  const live = useLive<Overview>(`${API}/overview`, { interval: REFRESH.slow });
  const repairs = useLive<{ repairs: Repair[] }>(`${API}/repairs?limit=40`,
                                                 { interval: REFRESH.slow });

  return (
    <div className="page">
      <header className="page-head">
        <h1>Operations</h1>
        <p className="sub">
          What is running, what stopped, what was repaired — and, at the
          bottom, exactly what this system may never do on its own.
        </p>
      </header>

      <Panel title="Supervisor"
             note="Observing and repairing are separate switches on purpose"
             live={live}>
        <Body live={live}>
          {(d) => (
            <>
              <div className="kpis">
                <Stat label="Supervisor" big
                      value={<State value={d.supervisor.state} />} />
                <Stat label="Passes" value={d.supervisor.passes}
                      hint={d.supervisor.last_pass_ts
                        ? `last ${ago(d.supervisor.last_pass_ts)}`
                        : "none yet"} />
                <Stat label="Workers watched"
                      value={`${d.supervisor.workers.registered} / ${d.supervisor.workers.declared}`}
                      hint="registered in this process / declared in the contract" />
                <Stat label="Open incidents"
                      value={d.supervisor.incidents.incidents.open}
                      tone={d.supervisor.incidents.incidents.open ? "warn" : undefined} />
                <Stat label="Needs a person"
                      value={d.supervisor.incidents.needs_human}
                      tone={d.supervisor.incidents.needs_human ? "bad" : "ok"} />
              </div>
              {!d.enabled && <p className="empty">{d.why_off}</p>}
              {d.enabled && !d.supervisor.repairing && (
                <p className="empty">
                  Watching only. <code>OPS_REPAIR_ENABLED</code> is not 1, so
                  problems are recorded and nothing is attempted.
                </p>
              )}
              {d.supervisor.last_error && (
                <p className="note">Last error: {d.supervisor.last_error}</p>
              )}
            </>
          )}
        </Body>
      </Panel>

      <Panel title="Workers"
             note="Running and enabled are different columns: an optional layer that is switched off still has a task">
        <Body live={live} empty="No worker has registered in this process.">
          {(d) => (
            <Table
              head={["Worker", "State", "Task", "Enabled", "Last pass",
                     "Passes", "Errors", "Restarts", "Queue"]}
              empty="No worker has registered in this process."
              rows={d.supervisor.workers.workers.map((w) => [
                <>
                  {w.name}{" "}
                  {w.critical && (
                    <Badge tone="info" title="core to alerting">core</Badge>
                  )}
                </>,
                <State value={w.state} title={w.why ?? undefined} />,
                <span className="muted">{words(w.task)}</span>,
                w.enabled ? "yes" : <span className="muted">off</span>,
                w.last_pass_ts ? ago(w.last_pass_ts) : <span className="muted">—</span>,
                w.passes ?? <span className="muted">—</span>,
                w.errors ?? <span className="muted">—</span>,
                w.restarts || <span className="muted">0</span>,
                w.queue_depth ?? <span className="muted">—</span>,
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="Repairs"
             note="REPAIRED means the action ran. VERIFIED means a separate check proved it"
             live={repairs}>
        <Body live={repairs}
              empty="Nothing has been repaired. That is the desired state.">
          {(d) => (
            <Table
              head={["When", "Subsystem", "Playbook", "Status", "Before",
                     "After", "Verification"]}
              empty="Nothing has been repaired. That is the desired state."
              rows={d.repairs.map((r) => [
                ago(r.created_at),
                r.subsystem,
                <code>{r.playbook}</code>,
                <State value={r.status} />,
                <span className="muted">{r.previous_state ?? "—"}</span>,
                <span className="muted">{r.new_state ?? "—"}</span>,
                r.verified
                  ? <span className="ok">{r.verification_result}</span>
                  : <span className="muted">{r.verification_result ??
                      "not verified"}</span>,
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="What it can repair"
             note="A playbook with no verification is OBSERVE ONLY and never claims a fix">
        <Body live={live}>
          {(d) => (
            <Table
              head={["Playbook", "Kind", "Problem", "Action", "Verifies"]}
              rows={d.playbooks.map((p) => [
                <code>{p.key}</code>,
                <Badge tone={p.kind === "REPAIR" ? "info" : "muted"}>
                  {words(p.kind)}
                </Badge>,
                p.issue,
                p.action,
                p.verifies
                  ? <span className="ok">yes</span>
                  : <span className="muted">no — observation only</span>,
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="Where its authority stops"
             note="§32 and §42, as a screen rather than as a comment in the source">
        <Body live={live}>
          {(d) => (
            <div className="ops-grid">
              <section>
                <h3>It may do these on its own</h3>
                {d.human_boundary.automatic.map((a) => (
                  <Row key={a} label={a}><Badge tone="ok">automatic</Badge></Row>
                ))}
              </section>
              <section>
                <h3>These need a person</h3>
                {d.human_boundary.needs_human.map((a) => (
                  <Row key={a} label={a}><Badge tone="warn">you</Badge></Row>
                ))}
              </section>
              <section className="needs-you">
                <h3>These never happen, at any setting</h3>
                {Object.entries(d.human_boundary.never).map(([k, v]) => (
                  <Row key={k} label={k}>
                    <span className="muted">{v}</span>
                  </Row>
                ))}
              </section>
            </div>
          )}
        </Body>
      </Panel>

      <Panel title="Switches" note="Names and booleans. Never a value">
        <Body live={live}>
          {(d) => (
            <Table
              head={["Variable", "Value"]}
              rows={Object.entries(d.switches).map(([k, v]) => [
                <code>{k}</code>,
                typeof v === "boolean"
                  ? <Badge tone={v ? "ok" : "muted"}>{v ? "on" : "off"}</Badge>
                  : String(v),
              ])}
            />
          )}
        </Body>
      </Panel>
    </div>
  );
}

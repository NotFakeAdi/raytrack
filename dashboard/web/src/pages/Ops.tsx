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
import { Badge, Body, Freshly, Metric, Panel, Table, ago, num } from "../lib/ui";
import { API, LayerOff, Row, State, Verdict, sentence, stateValue, words } from "./OpsCommon";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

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

interface Alpha {
  state: string; why: string;
  detected_at: number | null; persisted_at: number | null;
  dispatched_at: number | null; delivered_at: number | null;
  detected_24h: number | null; engine_detected_24h: number | null;
  persisted_24h: number | null; dispatched_24h: number | null;
  delivered_24h: number | null;
}

interface Incident {
  id: number; kind: string; severity: string; subsystem: string | null;
  summary: string; state: string; detected_at: number;
  last_seen_at: number; occurrences: number;
}

interface Overview {
  enabled: boolean;
  alpha: Alpha;
  /** §27's list: only what the system cannot safely resolve itself. The
   *  route has sent this for releases and nothing rendered it, which is
   *  the same shape of bug as a panel reading a key no route sends --
   *  the operator's own list, computed every three minutes, invisible. */
  needs_you: Incident[];
  needs_you_note: string;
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
      <PageHeader
        title="Operations"
        purpose="What is running, what stopped, what was repaired, and what it may never do alone."
        note="Observing and repairing are separate switches on purpose. A repair is not VERIFIED until a separate check reads the new state back."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      {/* THE SWITCHES FIRST, as the shared verdict block (the brief's
          review, L5): with OPS off -- production's default -- the first
          state sentence on this page was a bare paragraph under the tiles.
          Off and watching-only are what every figure below is read in. */}
      {live.data && !live.data.enabled && <LayerOff why={live.data.why_off} />}
      {live.data?.enabled && !live.data.supervisor.repairing && (
        <Verdict tone="muted" icon="eye" title="Watching only: nothing is repaired">
          <p className="sb-line"><code>OPS_REPAIR_ENABLED</code> is not 1, so problems
            are recorded and nothing is attempted.</p>
        </Verdict>
      )}

      <Panel title="Supervisor"
             note="Observing and repairing are separate switches on purpose">
        <Body live={live} what="the operations overview">
          {(d) => (
            <>
              <SummaryRow label="The supervisor" min={130}>
                <SummaryTile label="Supervisor"
                             {...stateValue(d.supervisor.state)} />
                <SummaryTile label="Passes" value={d.supervisor.passes}
                             basis={d.supervisor.last_pass_ts
                               ? `last ${ago(d.supervisor.last_pass_ts)}`
                               : "none yet"} />
                <SummaryTile label="Workers watched"
                             value={`${d.supervisor.workers.registered} / ${d.supervisor.workers.declared}`}
                             basis="registered in this process / declared in the contract" />
                <SummaryTile label="Open incidents"
                             value={d.supervisor.incidents.incidents.open}
                             tone={d.supervisor.incidents.incidents.open ? "warn" : undefined} />
                {/* No green zero from a layer that is not looking (the
                    review, L7, on Incidents): off, a 0 is only what was
                    recorded before. */}
                <SummaryTile label="Needs a person"
                             value={d.supervisor.incidents.needs_human}
                             tone={d.supervisor.incidents.needs_human ? "bad"
                               : d.enabled ? "ok" : undefined} />
              </SummaryRow>
              {d.supervisor.last_error && (
                <p className="note">Last error: {d.supervisor.last_error}</p>
              )}
            </>
          )}
        </Body>
      </Panel>

      <Panel title="Needs you"
             note="Only what the system cannot safely resolve itself. An empty list is the desired state">
        <Body live={live} what="what needs a person" empty="Nothing needs a person.">
          {(d) => (!d.needs_you?.length
            ? <EmptyBlock title="Nothing needs a person."
                          why={d.needs_you_note
                            ? `${d.needs_you_note.charAt(0).toUpperCase()}${d.needs_you_note.slice(1)}.`
                            : undefined} />
            : <Table
                head={["Severity", "Subsystem", "What", "Seen", "Since",
                       "State"]}
                empty="Nothing needs a person."
                rows={d.needs_you.map((i) => [
                  <State value={i.severity} />,
                  i.subsystem ?? <span className="muted">—</span>,
                  <span title={i.kind}>{i.summary}</span>,
                  `${i.occurrences}x`,
                  ago(i.detected_at),
                  <State value={i.state} />,
                ])}
              />)}
        </Body>
      </Panel>

      {/* WHERE ALPHA STOPS. Computed for releases and served by nothing,
          so the one question the operator kept asking -- why has nothing
          arrived -- had an answer nobody could see. First panel after
          the supervisor, because it is the question. */}
      <Panel title="Where alpha stops"
             note="Four stages. The gap between two of them is the broken one — no reading of the others needed">
        <Body live={live} what="where alpha stops">
          {(d) => (
            <>
              <SummaryRow label="Where alpha stops" min={130}>
                <SummaryTile label="Pipeline"
                             {...stateValue(d.alpha?.state ?? "UNKNOWN")} />
                {/* `?? 0` TURNED AN UNREAD COUNT INTO A MEASURED ZERO,
                    and the tone below turned it into a RED VERDICT. "We
                    could not read how many were sent" and "none were
                    sent" are different sentences and only one of them is
                    an incident -- on the page somebody opens to find out
                    whether the pipeline is broken. `Metric` renders the
                    state instead, and the tone only judges a number that
                    exists. */}
                <SummaryTile label="Detected 24h"
                             value={<Metric value={
                               d.alpha?.detected_24h == null
                               && d.alpha?.engine_detected_24h == null
                                 ? null
                                 : (d.alpha?.detected_24h ?? 0)
                                   + (d.alpha?.engine_detected_24h ?? 0)} />}
                             basis={`${num(d.alpha?.engine_detected_24h ?? null)} from the `
                                   + `wallet engine · ${num(d.alpha?.detected_24h ?? null)} `
                                   + `from token watches`} />
                <SummaryTile label="Became an alert"
                             value={<Metric value={d.alpha?.persisted_24h ?? null} />}
                             basis={d.alpha?.persisted_at
                               ? `last ${ago(d.alpha.persisted_at)}` : "none yet"} />
                <SummaryTile label="Routed"
                             value={<Metric value={d.alpha?.dispatched_24h ?? null} />}
                             basis={d.alpha?.dispatched_at
                               ? `last ${ago(d.alpha.dispatched_at)}` : "none yet"} />
                <SummaryTile label="Actually sent"
                             value={<Metric value={d.alpha?.delivered_24h ?? null} />}
                             tone={d.alpha?.delivered_24h == null ? undefined
                               : d.alpha.delivered_24h ? "ok" : "bad"}
                             basis={d.alpha?.delivered_at
                               ? `last ${ago(d.alpha.delivered_at)}` : "none yet"} />
              </SummaryRow>
              {/* `sentence`: the server's why can already end in a period
                  ("Nothing can be delivered.." was on the page). */}
              {d.alpha?.why && <p className="note">{sentence(d.alpha.why)}</p>}
            </>
          )}
        </Body>
      </Panel>

      <Panel title="Workers"
             note="Running and enabled are different columns: an optional layer that is switched off still has a task">
        <Body live={live} what="the workers" empty="No worker has registered in this process.">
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
        <Body live={repairs} what="the repair ledger"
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
        <Body live={live} what="the playbooks">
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
        <Body live={live} what="where its authority stops">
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
        <Body live={live} what="the switches">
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

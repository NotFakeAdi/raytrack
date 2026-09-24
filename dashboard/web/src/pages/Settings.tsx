// Settings: what is switched on, and what that means.
//
// Booleans and names. Never a value — the rule this repository has
// followed since the first provider key, applied to the screen an
// operator is most likely to have open when somebody is looking at it.
//
// It is a READ. Everything here is an environment variable set on the
// host, and a dashboard that could write one would be a dashboard that
// could turn on model promotion from a browser tab. §42: this layer does
// not own the safety controls, and it does not get a button for them.

import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Panel, Stat, Table } from "../lib/ui";
import { API, State, words } from "./OpsCommon";

interface Doc {
  enabled: boolean;
  switches: Record<string, boolean | number>;
  supervisor: { repairing: boolean; playbooks: number; repairable: number;
                observe_only: number; state: string };
  routing: { configured: boolean; why: string; destinations: number;
             live_rules: number };
  qa: { enabled: boolean; browser: { available: boolean; why: string } };
  coverage: { state: string; active: number; stale: number };
  human_boundary: { automatic: string[]; needs_human: string[];
                    never: Record<string, string> };
}

// What each switch actually does, in a sentence. The variable name alone
// tells an operator nothing about the blast radius, and the blast radius
// is the only thing worth knowing before flipping one.
const MEANS: Record<string, string> = {
  OPS_ENABLED: "the master switch. Off, nothing in the operations layer runs",
  OPS_SUPERVISOR_ENABLED: "watch the workers, queues and providers, and " +
    "record what is wrong. Changes nothing",
  OPS_REPAIR_ENABLED: "act on what was observed, using the bounded " +
    "playbooks only. Separate from watching on purpose",
  OPS_ROUTING_ENABLED: "actually deliver routed signals. Off, they are " +
    "routed and recorded and nothing leaves the process",
  OPS_QA_ENABLED: "audit the dashboard on a schedule",
  OPS_QA_BROWSER_ENABLED: "allow a real browser audit. Never implies one " +
    "is available",
  OPS_QA_INTERVAL_S: "seconds between scheduled audits",
  OPS_QA_MAX_ROUTES: "the ceiling on routes a browser pass visits",
  OPS_QA_MAX_DURATION: "the wall clock on a browser pass",
  OPS_REPAIR_MAX_ATTEMPTS: "how many times one incident may be attempted",
  OPS_REPAIR_COOLDOWN_S: "the wait between attempts on one incident",
  OPS_INCIDENT_COOLDOWN_S: "how often one ongoing incident may be reported",
};

export default function Settings() {
  const live = useLive<Doc>(`${API}/overview`, { interval: REFRESH.slow });

  return (
    <div className="page">
      <header className="page-head">
        <h1>Settings</h1>
        <p className="sub">
          What is switched on. Names and booleans only — no value from the
          environment is rendered here, and nothing on this page writes one.
        </p>
      </header>

      <Panel title="Modes" live={live}>
        <Body live={live}>
          {(d) => (
            <>
              <div className="kpis">
                <Stat label="Operations" big
                      value={<State value={d.enabled ? "HEALTHY" : "OFF"} />} />
                <Stat label="Repairing" big
                      value={<State value={d.supervisor.repairing
                        ? "HEALTHY" : "OFF"} />}
                      hint={`${d.supervisor.repairable} playbooks repair, ` +
                            `${d.supervisor.observe_only} only observe`} />
                <Stat label="Delivering" big
                      value={<State value={d.routing.configured
                        ? "HEALTHY" : "NOT_CONFIGURED"} />}
                      hint={d.routing.why} />
                <Stat label="Dashboard QA" big
                      value={<State value={d.qa.enabled
                        ? "HEALTHY" : "OFF"} />}
                      hint={d.qa.browser.available
                        ? "a browser is available here"
                        : d.qa.browser.why} />
                <Stat label="Coverage" big
                      value={<State value={d.coverage.state} />}
                      hint={`${d.coverage.active} active, ` +
                            `${d.coverage.stale} stale`} />
              </div>
              <p className="note">
                Alert routing, destinations and per-category delivery live on
                the Notifications tab. Learning and model promotion are not
                configurable from here at all.
              </p>
            </>
          )}
        </Body>
      </Panel>

      <Panel title="Switches"
             note="Set on the host. This page reads them and cannot change one">
        <Body live={live}>
          {(d) => (
            <Table
              head={["Variable", "Value", "What it does"]}
              rows={Object.entries(d.switches).map(([k, v]) => [
                <code>{k}</code>,
                typeof v === "boolean"
                  ? <Badge tone={v ? "ok" : "muted"}>{v ? "on" : "off"}</Badge>
                  : <span>{String(v)}</span>,
                <span className="muted">{MEANS[k] ?? "—"}</span>,
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="What never happens"
             note="At any setting, including every switch above set to 1">
        <Body live={live}>
          {(d) => (
            <Table
              head={["Never", "Why it is impossible rather than discouraged"]}
              rows={Object.entries(d.human_boundary.never).map(([k, v]) => [
                <b>{words(k)}</b>,
                <span className="muted">{v}</span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </div>
  );
}

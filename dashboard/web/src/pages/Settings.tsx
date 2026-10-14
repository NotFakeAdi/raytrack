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
import { Badge, Body, Freshly, Panel, Table } from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { Segmented } from "../components/Segmented";
import { useTheme, type ThemePref } from "../lib/theme";
import { API, stateValue, words } from "./OpsCommon";

interface Doc {
  enabled: boolean;
  switches: Record<string, boolean | number>;
  supervisor: { repairing: boolean; playbooks: number; repairable: number;
                observe_only: number; state: string };
  // OPTIONAL, because `/ops/overview` returns a REDUCED payload when
  // OPS_ENABLED is off -- which is the shipped default. The page read
  // `d.routing.configured` unconditionally and threw, so Settings was a
  // blank page with a console error for anyone who had not turned the
  // operations layer on. Typed as present, it was a lie the compiler
  // happily agreed with.
  routing?: { configured: boolean; why: string; destinations: number;
              live_rules: number };
  qa?: { enabled: boolean; browser: { available: boolean; why: string } };
  coverage?: { state: string; active: number; stale: number };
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

const THEMES: [ThemePref, string][] = [["system", "System"], ["light", "Light"], ["dark", "Dark"]];

/** One host-settings table: variable, value, what it does. */
function SwitchTable({ rows }: { rows: [string, boolean | number][] }) {
  return (
    <Table
      head={["Variable", "Value", "What it does"]}
      rows={rows.map(([k, v]) => [
        <code>{k}</code>,
        typeof v === "boolean"
          ? <Badge tone={v ? "ok" : "muted"}>{v ? "on" : "off"}</Badge>
          : <span>{String(v)}</span>,
        <span className="muted">{MEANS[k] ?? "—"}</span>,
      ])}
    />
  );
}

export default function Settings() {
  const live = useLive<Doc>(`${API}/overview`, { interval: REFRESH.slow });
  // The SAME store as the top-bar toggle and the admin menu (lib/theme.ts):
  // three controls, one choice.
  const { pref, theme, setPref } = useTheme();

  return (
    <div className="page">
      {/* The shared header: the registry's purpose, the rule one hover
          away, the ONE live pill for the host read (the Modes panel drew
          its own). */}
      <PageHeader
        title="Settings"
        note="Host settings are environment variables: names and booleans only, never a value, and nothing on this page writes one. The display choice is this browser's alone."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      {/* Grouped by purpose: this browser first (the one thing here a
          click changes), then operations, the host's switches, and what no
          setting can do. */}
      <Panel title="Display" note="This browser only">
        <div className="filter-row">
          <Segmented label="Theme" value={pref}
                     onChange={(v) => setPref(v as ThemePref)} options={THEMES} />
          <span className="muted small">
            {pref === "system" ? `Following this device: ${theme} now.` : `Always ${theme}.`}
            {" "}Row density is in the admin menu (top right).
          </span>
        </div>
      </Panel>

      <Panel title="Modes">
        <Body live={live} what="the host's switches">
          {(d) => (
            <>
              <SummaryRow label="What the host has switched on" min={130}>
                <SummaryTile label="Operations"
                             {...stateValue(d.enabled ? "HEALTHY" : "OFF")}
                             basis={d.enabled ? "OPS_ENABLED is on" : "OPS_ENABLED is off"} />
                <SummaryTile label="Repairing"
                             {...stateValue(d.supervisor?.repairing
                               ? "HEALTHY" : "OFF")}
                             basis={d.supervisor
                               ? `${d.supervisor.repairable} playbooks repair, ` +
                                 `${d.supervisor.observe_only} only observe`
                               : "the operations layer is off"} />
                {/* OFF, not a dash. These blocks are absent from the
                    payload when the layer is off, and "we did not look"
                    reads very differently from "nothing is configured" --
                    so each says which, rather than rendering an empty
                    cell that looks like a missing number. */}
                <SummaryTile label="Delivering"
                             {...stateValue(!d.routing ? "OFF"
                               : d.routing.configured ? "HEALTHY"
                               : "NOT_CONFIGURED")}
                             basis={d.routing?.why
                               ?? "OPS_ENABLED is off, so nothing is routed"} />
                <SummaryTile label="Dashboard QA"
                             {...stateValue(d.qa?.enabled
                               ? "HEALTHY" : "OFF")}
                             basis={d.qa
                               ? (d.qa.browser.available
                                   ? "a browser is available here"
                                   : d.qa.browser.why)
                               : "the operations layer is off"} />
                <SummaryTile label="Coverage"
                             {...stateValue(d.coverage?.state ?? "OFF")}
                             basis={d.coverage
                               ? `${d.coverage.active} active, ` +
                                 `${d.coverage.stale} stale`
                               : "the operations layer is off"} />
              </SummaryRow>
              <p className="note">
                Alert routing, destinations and per-category delivery live on
                the Notifications tab.
              </p>
            </>
          )}
        </Body>
      </Panel>

      {/* Split by KIND of value, read off the payload (typeof), so a new
          switch lands in the right table without a list here. */}
      <Panel title="On / off"
             note="Set on the host. This page reads them and cannot change one">
        <Body live={live} what="the host's switches">
          {(d) => (
            <SwitchTable rows={Object.entries(d.switches ?? {})
              .filter(([, v]) => typeof v === "boolean")} />
          )}
        </Body>
      </Panel>

      <Panel title="Limits" note="Ceilings and intervals, set on the host">
        <Body live={live} what="the host's limits">
          {(d) => (
            <SwitchTable rows={Object.entries(d.switches ?? {})
              .filter(([, v]) => typeof v !== "boolean")} />
          )}
        </Body>
      </Panel>

      <Panel title="What never happens"
             note="At any setting, including every switch above set to 1">
        <Body live={live} what="what never happens">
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

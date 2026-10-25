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

import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Freshly, Panel } from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { Segmented } from "../components/Segmented";
import { useTheme, type ThemePref } from "../lib/theme";
import { useMotionPref, type MotionPref } from "../lib/motion";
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
const MOTIONS: [MotionPref, string][] = [["full", "Always animate"], ["system", "Follow device"],
  ["reduced", "Reduce"]];

/** A §37 word as a sentence-case status: "NOT_CONFIGURED" -> "Not configured". */
const said = (w: string) => {
  const t = words(w);
  return t.charAt(0).toUpperCase() + t.slice(1);
};

/**
 * ONE SETTING, ONE ROW (the redesign, 2026-10-15: "Settings as calm grouped
 * cards"): what it is and what it does on the left, its state on the right.
 * A table of variable / value / meaning read as a spreadsheet; a settings
 * page reads down one column of decisions.
 */
function SetRow({ name, mono, what, children }: {
  name: React.ReactNode;
  mono?: boolean;
  what?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <li className="set-row">
      <span className="set-text">
        <b className={mono ? "mono" : undefined}>{name}</b>
        {what && <span>{what}</span>}
      </span>
      {children && <span className="set-ctl">{children}</span>}
    </li>
  );
}

/** One host switch: its NAME (never a value), what it does, on or off. */
function SwitchRows({ rows }: { rows: [string, boolean | number][] }) {
  if (!rows.length) return <p className="empty">None set on this host.</p>;
  return (
    <ul className="set-list">
      {rows.map(([k, v]) => (
        <SetRow key={k} name={k} mono what={MEANS[k] ?? "—"}>
          {typeof v === "boolean"
            ? <Badge tone={v ? "ok" : "muted"}>{v ? "On" : "Off"}</Badge>
            : <b className="set-num">{String(v)}</b>}
        </SetRow>
      ))}
    </ul>
  );
}

export default function Settings() {
  const live = useLive<Doc>(`${API}/overview`, { interval: REFRESH.slow });
  // The SAME store as the top-bar toggle and the admin menu (lib/theme.ts):
  // three controls, one choice.
  const { pref, theme, setPref } = useTheme();
  const [motion, setMotion] = useMotionPref();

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
          click changes), then operations, the host's switches, and -- at
          the side -- what no setting can do. */}
      <div className="page-grid with-side sys-grid">
        <div>
          <section className="card">
            <div className="card-head">
              <h2 className="card-title">Display</h2>
              <span className="muted small">This browser only</span>
            </div>
            <ul className="set-list">
              <SetRow name="Theme"
                      what={pref === "system" ? `Following this device: ${theme} now.` : `Always ${theme}.`}>
                <Segmented label="Theme" value={pref} onChange={(v) => setPref(v as ThemePref)} options={THEMES} />
              </SetRow>
              <SetRow name="Motion"
                      what={motion === "full" ? "Pages, figures and charts animate, whatever the device says."
                        : motion === "system" ? "Animates unless this device asks for less motion."
                        : "Nothing slides, counts or fades."}>
                <Segmented label="Motion" value={motion} onChange={(v) => setMotion(v as MotionPref)} options={MOTIONS} />
              </SetRow>
              <SetRow name="Row density" what="How tall table rows are. In the admin menu, top right." />
            </ul>
          </section>

          <Panel title="Operations" note="What the host has switched on">
            <Body live={live} what="the host's switches">
              {(d) => {
                // OFF, not a dash. These blocks are absent from the payload
                // when the layer is off, and "we did not look" reads very
                // differently from "nothing is configured" -- so each says
                // which, rather than an empty cell that looks like a
                // missing number.
                const modes: [string, string, React.ReactNode][] = [
                  ["Operations", d.enabled ? "HEALTHY" : "OFF",
                   d.enabled ? "OPS_ENABLED is on" : "OPS_ENABLED is off"],
                  ["Repairing", d.supervisor?.repairing ? "HEALTHY" : "OFF",
                   d.supervisor
                     ? `${d.supervisor.repairable} playbooks repair, ${d.supervisor.observe_only} only observe`
                     : "the operations layer is off"],
                  ["Delivering", !d.routing ? "OFF"
                    : d.routing.configured ? "HEALTHY" : "NOT_CONFIGURED",
                   d.routing?.why ?? "OPS_ENABLED is off, so nothing is routed"],
                  ["Dashboard QA", d.qa?.enabled ? "HEALTHY" : "OFF",
                   d.qa
                     ? (d.qa.browser.available ? "a browser is available here" : d.qa.browser.why)
                     : "the operations layer is off"],
                  ["Coverage", d.coverage?.state ?? "OFF",
                   d.coverage
                     ? `${d.coverage.active} active, ${d.coverage.stale} stale`
                     : "the operations layer is off"],
                ];
                return (
                  <>
                    <ul className="set-list">
                      {modes.map(([name, state, why]) => {
                        const v = stateValue(state);
                        return (
                          <SetRow key={name} name={name} what={why}>
                            <Badge tone={v.tone ?? "info"}>{state === "HEALTHY" ? "On" : said(state)}</Badge>
                          </SetRow>
                        );
                      })}
                    </ul>
                    <p className="note set-foot">
                      Alert routing, destinations and per-category delivery live on
                      the <Link to="/admin/notifications">Notifications</Link> tab.
                    </p>
                  </>
                );
              }}
            </Body>
          </Panel>

          {/* Split by KIND of value, read off the payload (typeof), so a new
              switch lands in the right group without a list here. */}
          <Panel title="On / off"
                 note="Set on the host. This page reads them and cannot change one">
            <Body live={live} what="the host's switches">
              {(d) => (
                <SwitchRows rows={Object.entries(d.switches ?? {})
                  .filter(([, v]) => typeof v === "boolean")} />
              )}
            </Body>
          </Panel>

          <Panel title="Limits" note="Ceilings and intervals, set on the host">
            <Body live={live} what="the host's limits">
              {(d) => (
                <SwitchRows rows={Object.entries(d.switches ?? {})
                  .filter(([, v]) => typeof v !== "boolean")} />
              )}
            </Body>
          </Panel>
        </div>

        <aside>
          <Panel title="What never happens"
                 note="At any setting, including every switch set to 1">
            <Body live={live} what="what never happens">
              {/* Folded (owner, 2026-10-24: "keep technical configuration
                  accessible without letting internal system details
                  dominate"): the guarantees are one press away, a count
                  says how many. */}
              {(d) => (
                <details className="set-never">
                  <summary>{Object.keys(d.human_boundary.never).length} guarantees, at every setting</summary>
                  <ul className="set-list">
                    {Object.entries(d.human_boundary.never).map(([k, v]) => (
                      <SetRow key={k} name={said(k)} what={v} />
                    ))}
                  </ul>
                </details>
              )}
            </Body>
          </Panel>
        </aside>
      </div>
    </div>
  );
}

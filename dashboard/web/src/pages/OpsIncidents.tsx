// Incidents: what is wrong, and which of it needs a person.
//
// §17 and §27. The repair packet is the reason this page is not just a
// list: when the supervisor meets something it has no safe playbook for,
// it writes down the symptom, the timestamps, the worker, the likely
// module and a suggested test — and that block is meant to be copied
// straight into the next session. It carries evidence and never a patch,
// because nothing in this system may write source.

import { useState } from "react";
import { REFRESH, useLive } from "../lib/refresh";
import { Action, Badge, Body, Freshly, Panel, Table, ago, stamp } from "../lib/ui";
import { API, LayerOff, State, stateValue, words } from "./OpsCommon";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

interface Packet {
  symptom: string; subsystem: string; detected_at: number;
  route: string | null; worker: string | null;
  facts: Record<string, string>; ids: Record<string, unknown>;
  trace: string | null; likely_module: string | null;
  suggested_test: string | null; unknown: string[];
  // The release RUNNING when it was detected. Packets written before the
  // rename carry the same value as `last_healthy_release` (a mislabel: no
  // healthy-release lookup exists), so that key is the fallback.
  release_at_detection?: string | null;
  last_healthy_release?: string | null; note: string;
}

interface Incident {
  id: number; fingerprint: string; subsystem: string; kind: string;
  severity: string; title: string; state: string; occurrences: number;
  detected_at: number; last_seen_at: number; needs_human: number;
  acked_by: string | null; detail: Record<string, unknown> | null;
  repair_packet: Packet | null;
}

interface Doc {
  /** OPS_ENABLED (`_doc` puts it on every /ops read): off, nothing is
   *  recording incidents, and an empty list is not a clean bill. */
  enabled: boolean;
  why_off: string | null;
  incidents: Incident[];
  health: {
    incidents: { open: number; by_severity: Record<string, number> };
    repairs: Record<string, number>;
    needs_human: number;
    state: string;
  };
}

/** The block a person copies. Pre-formatted, selectable, never truncated. */
function PacketView({ p }: { p: Packet }) {
  const lines = [
    `SYMPTOM     ${p.symptom}`,
    `SUBSYSTEM   ${p.subsystem}`,
    `DETECTED    ${stamp(p.detected_at)}`,
    p.worker ? `WORKER      ${p.worker}` : null,
    p.route ? `ROUTE       ${p.route}` : null,
    `RELEASE     ${p.release_at_detection ?? p.last_healthy_release ?? "unknown"}`,
    p.likely_module ? `LIKELY      ${p.likely_module}` : null,
    p.suggested_test ? `TEST        ${p.suggested_test}` : null,
    "",
    ...Object.entries(p.facts ?? {}).map(([k, v]) => `${k}: ${v}`),
    ...(p.unknown?.length ? ["", "UNKNOWN:", ...p.unknown.map((u) => `  ${u}`)] : []),
    ...(p.trace ? ["", "TRACE:", p.trace] : []),
    "",
    p.note,
  ].filter(Boolean) as string[];
  return (
    <details className="packet">
      <summary>Repair packet — copy this into a session</summary>
      <pre>{lines.join("\n")}</pre>
    </details>
  );
}

export default function OpsIncidents() {
  const [showAll, setShowAll] = useState(false);
  // `scope=all`, NOT `state=DETECTED`. The toggle says "include
  // acknowledged" and asked for detected only -- which narrows the list
  // and hides the very rows it offers to show. There was no way to ask
  // for every state until the route grew one.
  const live = useLive<Doc>(
    `${API}/incidents${showAll ? "?scope=all" : ""}`,
    // No `isEmpty`: with no incident every panel drew Body's one empty
    // sentence -- three "Nothing has gone wrong yet." and no tiles -- where
    // the State tiles ARE the conclusion (healthy, 0 open). Each list says
    // its own empty below (seen in the 2026-10-14 UX brief's QA).
    { interval: REFRESH.steady });

  return (
    <div className="page">
      <PageHeader
        title="Incidents"
        purpose="What is wrong, and which of it needs a person."
        note="Deduplicated on a fingerprint, so one broken thing is one row with a count — not forty rows and forty messages."
        // The count is the tiles' (said once, not beside the title too).
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
        actions={
          <button className="ghost small" onClick={() => setShowAll((s) => !s)}>
            {showAll ? "Open only" : "Include acknowledged"}
          </button>
        }
      />

      {/* With OPS off (production's default) this page showed "Open 0" and
          "Needs a person 0" in green and "Nothing has gone wrong yet" beside
          an Overall of unknown: the layer that records incidents was not
          running, and nothing said so (the brief's review, L7). The switch
          leads; no zero is green while nothing is looking. */}
      {live.data && live.data.enabled === false && <LayerOff why={live.data.why_off} />}

      <Panel title="State">
        <Body live={live} what="the incident list">
          {(d) => (
            <SummaryRow label="Incidents at a glance" min={130}>
              <SummaryTile label="Overall" {...stateValue(d.health.state)} />
              <SummaryTile label="Open" value={d.health.incidents.open}
                           tone={d.health.incidents.open ? "warn" : d.enabled ? "ok" : undefined}
                           basis={d.enabled ? undefined : "recorded before the layer was switched off"} />
              <SummaryTile label="Needs a person" value={d.health.needs_human}
                           tone={d.health.needs_human ? "bad" : d.enabled ? "ok" : undefined}
                           basis="things with no safe automatic repair" />
              <SummaryTile label="Repairs verified"
                           value={d.health.repairs.verified ?? 0}
                           tone={d.health.repairs.verified ? "ok" : undefined} />
              <SummaryTile label="Repairs unverified"
                           value={(d.health.repairs.degraded ?? 0) +
                                  (d.health.repairs.failed ?? 0)}
                           tone={(d.health.repairs.degraded ?? 0) ? "warn" : undefined}
                           basis="an action that ran without a check confirming it" />
            </SummaryRow>
          )}
        </Body>
      </Panel>

      <Panel title="Needs you"
             note="§27: only what cannot be resolved safely without a person">
        <Body live={live} what="what needs you">
          {(d) => {
            const mine = d.incidents.filter((i) => i.needs_human);
            if (!mine.length)
              return d.enabled
                ? <EmptyBlock title="Nothing requires you right now."
                              checked="every incident with no safe automatic repair" />
                : <EmptyBlock title="Nothing on record needs a person."
                              checked="every incident recorded before the layer was switched off"
                              why="Nothing is recording new ones while it is off." />;
            return (
              <div>
                {mine.map((i) => (
                  <section key={i.id} className="panel needs-you">
                    <header>
                      <h2>{i.title}</h2>
                      <Badge tone="bad">{i.severity}</Badge>
                      <span className="note">
                        {i.subsystem} · {words(i.kind)} · seen {i.occurrences}×
                        · first {ago(i.detected_at)}
                      </span>
                      <span className="panel-actions">
                        <Action label="Acknowledge"
                                path={`${API}/incidents/ack`}
                                body={{ id: i.id }} onDone={live.reload} />
                      </span>
                    </header>
                    {i.repair_packet
                      ? <PacketView p={i.repair_packet} />
                      : <p className="muted small">
                          No repair packet was written for this one.
                        </p>}
                  </section>
                ))}
              </div>
            );
          }}
        </Body>
      </Panel>

      <Panel title="All incidents">
        <Body live={live} what="the incident list">
          {(d) => !d.incidents?.length ? (
            d.enabled
              ? <EmptyBlock title="Nothing has gone wrong yet."
                            checked={showAll ? "every incident, acknowledged ones included"
                              : "every open incident"}
                            at={live.updatedAt} />
              : <EmptyBlock title="No incident on record."
                            checked={showAll ? "every incident, acknowledged ones included"
                              : "every open incident"}
                            why="The operations layer is off, so nothing is recording them: an empty list is not a clean bill." />
          ) : (
            <Table
              head={["Severity", "Subsystem", "What", "State", "Seen",
                     "First", "Last", ""]}
              empty="Nothing has gone wrong yet."
              rows={d.incidents.map((i) => [
                <State value={i.severity} />,
                i.subsystem,
                i.title,
                <State value={i.state}
                       title={i.acked_by ? `acknowledged by ${i.acked_by}`
                                         : undefined} />,
                `${i.occurrences}×`,
                ago(i.detected_at),
                ago(i.last_seen_at),
                i.needs_human
                  ? <Badge tone="bad">you</Badge>
                  : <span className="muted">automatic</span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </div>
  );
}

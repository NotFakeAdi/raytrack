// What the agent has looked at, what it decided, and what each one cost.
//
// The columns are chosen so the cheap question — "is this thing working and
// is it expensive?" — is answerable without opening anything: coverage,
// tool calls, whether Nansen was touched, whether the self-check held.
//
// Two things the list is careful about:
//
//   · COVERAGE is shown beside every decision. A decision on 12% coverage
//     and the same decision on 95% are not the same statement, and a list
//     that showed only the word would make them look identical.
//   · A failed self-check is marked on the row. The check degrades the
//     decision already, but an operator scanning the list should be able to
//     see that it happened without reading the record.
//
// ONE read: `/agent/investigations`.

import { Link } from "react-router-dom";
import { Segmented } from "../components/Segmented";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Freshly, Panel, Stat, Table, ago, num, short,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/agent";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// Nothing is styled as good news. ALERT_CANDIDATE is the loudest state this
// layer has and it is still only "a person should look", so it is info and
// not a green tick.
const DECISION_TONE: Record<string, Tone> = {
  IGNORE: "muted",
  WATCH: "info",
  INVESTIGATE: "warn",
  ALERT_CANDIDATE: "info",
  INSUFFICIENT_EVIDENCE: "muted",
  BLOCKED: "bad",
};

interface Row {
  id: number;
  chain: string;
  subject_type: string;
  subject_id: string;
  reference_ts: number;
  is_historical: number;
  trigger: string;
  mode: string;
  status: string;
  decision: string | null;
  coverage: number | null;
  facts_total: number | null;
  facts_unknown: number | null;
  conflicts: number | null;
  self_check_ok: number | null;
  outcome_status: string | null;
  created_at: number;
  completed_at: number | null;
  tool_calls?: number | null;
  nansen_calls?: number | null;
  provider_calls?: number | null;
  duration_ms?: number | null;
}

interface Doc {
  ok: boolean;
  enabled: boolean;
  mode: string;
  why_off: string | null;
  rows: Row[] | null;
  by_decision: Record<string, number> | null;
  by_status: Record<string, number> | null;
  decisions: Record<string, string> | null;
  disclaimers: string[];
}

const pct = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v * 100)}%`;

export default function AgentInvestigations() {
  const [decision, setDecision] = useUrlState<string>("decision", "");
  const live = useLive<Doc>(
    `${API}/investigations?limit=100${decision ? `&decision=${decision}` : ""}`,
    { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Investigations</h1>
        <span className="sub">
          What the agent read, what it could not, and what it concluded. It
          cannot send an alert.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => (
          <>
            {!d.enabled && (
              <div className="gap-note"><b>The agent is off.</b>{" "}
                {d.why_off}</div>
            )}

            <Panel
              title="What has been decided"
              note="A decision is a reading of what could be found. It is not a forecast."
            >
              <div className="stats">
                <Stat label="Mode" big value={<span>{words(d.mode)}</span>}
                      hint={d.enabled ? "running" : "not running"} />
                {Object.entries(d.by_decision ?? {}).map(([k, n]) => (
                  <Stat key={k} label={words(k)}
                        value={<span>{num(n)}</span>}
                        hint={(d.decisions ?? {})[k] ?? ""} />
                ))}
              </div>
              <div className="filters" style={{ margin: "10px 0" }}>
                <Segmented
                  label="Decision"
                  value={decision}
                  onChange={setDecision}
                  options={[["", "all"] as [string, string]].concat(
                    Object.keys(d.by_decision ?? {}).map(
                      (k) => [k, words(k)] as [string, string]))}
                />
              </div>
            </Panel>

            <Panel
              title="Investigations"
              note="Coverage travels with every decision: the same word on 12% and on 95% are not the same statement."
            >
              <Table
                head={["When", "Subject", "Trigger", "Decision", "Coverage",
                       "Unknown", "Tools", "Nansen", "Checks", "Outcome"]}
                rows={(d.rows ?? []).map((r) => [
                  <Link key="t" to={`/admin/agent/investigation?id=${r.id}`}>
                    {ago(r.completed_at ?? r.created_at)}
                  </Link>,
                  <span key="s">
                    <b>{short(r.subject_id)}</b>{" "}
                    <span className="muted">
                      {r.subject_type} · {r.chain}
                      {r.is_historical ? " · historical" : ""}
                    </span>
                  </span>,
                  <span key="g" className="muted">{words(r.trigger)}</span>,
                  <Badge key="d"
                         tone={DECISION_TONE[r.decision ?? ""] ?? "muted"}
                         title={(d.decisions ?? {})[r.decision ?? ""] ?? ""}>
                    {words(r.decision ?? r.status)}
                  </Badge>,
                  <span key="c">{pct(r.coverage)}</span>,
                  // Not styled as a fault. An unreadable fact is a coverage
                  // fact, and the agent is required to report it.
                  <span key="u" className="muted">
                    {num(r.facts_unknown ?? 0)} of {num(r.facts_total ?? 0)}
                  </span>,
                  <span key="x">{num(r.tool_calls ?? 0)}</span>,
                  <span key="n" className="muted">
                    {r.nansen_calls ? num(r.nansen_calls) : "—"}
                  </span>,
                  <Badge key="k"
                         tone={r.self_check_ok ? "ok" : "warn"}
                         title={r.self_check_ok
                           ? "every fatal check passed"
                           : "a self-check failed and the decision was degraded"}>
                    {r.self_check_ok ? "held" : "degraded"}
                  </Badge>,
                  // Free: the column is already on the row. MATURE is
                  // not "good" and NOT_MATURE is not "bad" — neither is
                  // toned, because the outcome is a measurement and not
                  // a verdict on the decision.
                  <Badge key="o"
                         tone={r.outcome_status === "MATURE" ? "ok" : "muted"}
                         title="what followed, measured after the decision">
                    {r.outcome_status ? words(r.outcome_status) : "not yet"}
                  </Badge>,
                ])}
                empty="Nothing has been investigated yet."
              />
            </Panel>

            {(d.disclaimers ?? []).map((line, i) => (
              <p key={i} className="col-note">{line}</p>
            ))}
          </>
        )}
      </Body>
    </>
  );
}

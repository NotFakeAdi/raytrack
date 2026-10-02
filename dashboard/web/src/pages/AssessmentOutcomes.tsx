// What each verdict was followed by — and why that is not an accuracy table.
//
// The temptation this page exists to resist is a single number. "CAUTION was
// right 68% of the time" would be read, repeated, and acted on, and it means
// nothing: right about what, measured how, over which population, against
// which threshold somebody chose. So there are distributions with their
// denominators, and the disclaimer travels from the backend rather than being
// worded again here.
//
// Three things are always visible and must stay that way:
//
//   · the SAMPLE, on every group. A median over eleven observations is not a
//     finding, and the page marks it insufficient rather than styling it the
//     same as a median over eleven hundred.
//   · the OBSERVATIONS that could not be measured — not yet mature, and
//     unquotable. Dropping them would condition every figure on the token
//     still being quotable, which is close to the outcome itself.
//   · the ASSESSMENT VERSION. Two versions are two sets of rules, and a rate
//     across both describes a reading nothing ever made.
//
// ONE read: `/learning/outcomes`.

import { Segmented } from "../components/Segmented";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Freshly, Metric, Panel, Sample, Stat, Table, num,
} from "../lib/ui";
import { words, type Counts } from "./AutonomousCommon";

const API = "/learning";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// Nothing here is styled as good news. These are readings, and a green badge
// on FAVORABLE_EVIDENCE would make the page a recommendation.
const VERDICT_TONE: Record<string, Tone> = {
  FAVORABLE_EVIDENCE: "info",
  CAUTION: "warn",
  AVOID_EVIDENCE: "bad",
  INSUFFICIENT_EVIDENCE: "muted",
  BLOCKED: "muted",
  UNAVAILABLE: "muted",
};

interface Group {
  sample: number;
  median?: number | null;
  mean?: number | null;
  p25?: number | null;
  p75?: number | null;
  min?: number | null;
  max?: number | null;
  above_zero?: number;
  positive_share?: number | null;
  share_basis?: string;
  observations: number;
  mature: number;
  not_mature: number;
  unavailable: number;
  partial: number;
  denominator: string;
  state: string;
}

interface Doc {
  ok: boolean;
  note: string;
  shadow_note: string;
  metric: string;
  horizon: string;
  chain: string;
  population: string;
  assessment_version: number;
  versions_are_not_pooled: string;
  by_verdict: Record<string, Group> | null;
  verdict_meaning: Record<string, string> | null;
  metric_definition: { formula?: string; denominator?: string;
                       source?: string } | null;
  comparable_groups: string[];
  comparison_possible: boolean;
  min_group: number;
  why_not_comparable: string;
  not_accuracy: string;
  observational: string;
  horizons: string[];
  metrics: string[];
  assessments: string[];
  window_days: number;
  health: {
    evaluations?: number | null; runs?: number | null; mature?: number;
    assessments?: number | null; by_maturity?: Counts | null;
    by_version?: Counts | null; current_version?: number;
    assessment_is_immutable?: string;
  } | null;
  state: string;
}

const n2 = (v: number | null | undefined) =>
  v == null ? "—" : v.toFixed(2);

export default function AssessmentOutcomes() {
  const [horizon, setHorizon] = useUrlState<string>("horizon", "24h");
  const [metric, setMetric] = useUrlState<string>(
    "metric", "forward_return_pct");
  const live = useLive<Doc>(
    `${API}/outcomes?metric=${metric}&horizon=${horizon}`,
    { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Assessment Outcomes</h1>
        <span className="sub">
          What followed each reading — with the denominator attached, and no
          single number.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => {
          const groups = Object.entries(d.by_verdict ?? {})
            .sort((a, b) => b[1].observations - a[1].observations);
          return (
            <>
              <div className="gap-note">
                <b>This is not an accuracy table.</b> {d.not_accuracy}
              </div>

              <Panel
                title="What is being measured"
                note="One metric, one horizon, one assessment version at a time."
              >
                {/* `Segmented`, not a row of buttons: `.row-actions` is
                    `flex-wrap: nowrap` because it is built for controls
                    inside a table cell, and ten metric names in it pushed
                    the page 350px wider than the viewport at every width. */}
                <div className="filters" style={{ marginBottom: 10 }}>
                  <Segmented
                    label="Horizon"
                    value={d.horizon}
                    onChange={setHorizon}
                    options={(d.horizons ?? []).map((h) => [h, h] as
                      [string, string])}
                  />
                  <Segmented
                    label="Metric"
                    value={d.metric}
                    onChange={setMetric}
                    options={(d.metrics ?? []).map((m) => [m, m] as
                      [string, string])}
                  />
                </div>
                <div className="stats">
                  <Stat label="Population"
                        value={<span>{d.population}</span>}
                        hint="contracts somebody chose to scan" />
                  <Stat label="Horizon" value={<span>{d.horizon}</span>} />
                  <Stat label="Assessment version"
                        value={<span>v{d.assessment_version}</span>}
                        hint="versions are never pooled" />
                  <Stat label="Evaluations"
                        value={<Metric value={d.health?.evaluations ?? null}
                                       missing="unavailable" />}
                        // "over 0 scans" is a claim; an unknown count is
                        // not zero, and this page's whole subject is the
                        // difference between the two.
                        hint={d.health?.runs == null
                          ? "the scan count is not available"
                          : `over ${num(d.health.runs)} scans`} />
                </div>
                {d.metric_definition?.formula && (
                  <p className="col-note">
                    <b>{d.metric}</b>: {d.metric_definition.formula}.
                    Denominator: {d.metric_definition.denominator}. Source:{" "}
                    {d.metric_definition.source}.
                  </p>
                )}
                <p className="col-note">{d.versions_are_not_pooled}</p>
              </Panel>

              <Panel
                title="What followed each reading"
                note="Every group carries its own sample. A group under the floor is reported, never compared."
              >
                <Table
                  head={["Reading", "Observations", "Measured",
                         "Median (p25-p75)", "Above zero", "Not yet",
                         "Unquotable"]}
                  rows={groups.map(([verdict, g]) => [
                    <Badge key="v" tone={VERDICT_TONE[verdict] ?? "muted"}
                           title={(d.verdict_meaning ?? {})[verdict]}>
                      {words(verdict)}
                    </Badge>,
                    <span key="o">{num(g.observations)}</span>,
                    <Sample key="s" n={g.sample}
                            meaningful={g.sample >= d.min_group} />,
                    <span key="m">
                      {n2(g.median)}
                      <span className="muted">
                        {" "}({n2(g.p25)} to {n2(g.p75)})
                      </span>
                    </span>,
                    <span key="p">
                      {g.positive_share == null ? "—"
                        : `${(g.positive_share * 100).toFixed(0)}%`}
                    </span>,
                    <span key="n" className="muted">{num(g.not_mature)}</span>,
                    <span key="u" className="muted">{num(g.unavailable)}</span>,
                  ])}
                  empty="No assessment has been followed by a measured outcome yet."
                />

                {!d.comparison_possible && (
                  <p className="lead-line">
                    <b>These groups are not being compared.</b>{" "}
                    {d.why_not_comparable || `Fewer than two verdicts reached `
                      + `${d.min_group} measured outcomes.`} They are printed
                    so the shape of the data can be seen, not so a difference
                    can be read off them.
                  </p>
                )}

                {groups.map(([verdict, g]) => (
                  <p key={verdict} className="col-note">
                    <b>{words(verdict)}</b>: {g.denominator}
                  </p>
                ))}
                <p className="col-note">
                  "Above zero" is the share of MEASURED outcomes above zero.
                  It is not a win rate and not what anybody would have made.
                </p>
              </Panel>

              <Panel
                title="How much has matured"
                note="An evaluation is a separate row; the assessment it evaluates is never touched."
              >
                <div className="stats">
                  {Object.entries(d.health?.by_maturity ?? {}).map(([k, n]) => (
                    <Stat key={k} label={words(k)}
                          value={<span>{num(n)}</span>} />
                  ))}
                </div>
                <div className="stats">
                  {Object.entries(d.health?.by_version ?? {}).map(([v, n]) => (
                    <Stat key={v} label={`Assessments v${v}`}
                          value={<span>{num(n)}</span>}
                          hint={String(v) === String(d.health?.current_version)
                            ? "the current rules" : "an earlier set of rules"} />
                  ))}
                </div>
                <p className="col-note">
                  {d.health?.assessment_is_immutable}
                </p>
              </Panel>

              <p className="col-note">{d.observational}</p>
              <p className="col-note">{d.shadow_note}</p>
            </>
          );
        }}
      </Body>
    </>
  );
}

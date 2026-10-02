// Each of the nine axes on its own: how often it could see anything, and
// what followed when it did.
//
// The coverage half of this page is the one that earns its keep. Three axes
// read UNKNOWN on every scan for a whole release — EARLY_ENTRY because it
// asked for a wallet-level score that is almost never computed, FUNDING and
// COORDINATION because they were computed for the token's deployer while
// describing themselves as being about the holders. Nothing errored and the
// coverage figure quietly sat at 63%.
//
// So this page puts the missing evidence first and the outcome distributions
// second. An axis in UNKNOWN is a coverage fact; it is never folded into an
// adverse group, and it is never dropped from the denominator, which stays
// fixed at nine whatever the data did.
//
// ONE read: `/learning/axes`. The coverage decomposition rides on
// `/learning/coverage` and is shown on the same page through a second
// reader of a DIFFERENT path, which the refresh layer serves on its own
// clock — two paths, not two clocks on one path.

import { Segmented } from "../components/Segmented";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Freshly, Panel, Sample, Stat, Table, num,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/learning";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

const STATE_TONE: Record<string, Tone> = {
  FAVORABLE: "info",
  NEUTRAL: "muted",
  ADVERSE: "bad",
  UNKNOWN: "warn",
  NOT_APPLICABLE: "muted",
};

interface StateGroup {
  sample: number;
  median?: number | null;
  observations: number;
  denominator: string;
  state: string;
}

interface AxisRow {
  asks: string;
  observations: number;
  usable: number;
  unknown: number;
  usable_share: number | null;
  by_state: Record<string, StateGroup>;
  comparable_states: string[];
  comparison_possible: boolean;
  why_not_comparable: string;
}

interface AxisDoc {
  ok: boolean;
  shadow_note: string;
  metric: string;
  horizon: string;
  population: string;
  assessment_version: number;
  by_axis: Record<string, AxisRow> | null;
  axis_order: string[];
  min_group: number;
  unknown_is_not_adverse: string;
  not_accuracy: string;
  observational: string;
  horizons: string[];
  state: string;
}

interface CoverageDoc {
  ok: boolean;
  scans: number;
  assessment_version: number;
  median_coverage: number | null;
  denominator: string;
  axes_total: number;
  by_axis: Record<string, { known: number; unknown: number;
                            observations: number;
                            known_share: number | null;
                            recovery?: string | null }> | null;
  by_chain: Record<string, { scans: number;
                             median_coverage: number | null }> | null;
  worst_axes: string[];
  axis_asks: Record<string, string> | null;
  current_version: number;
  recovery_meaning: Record<string, string> | null;
  recovery_note: string;
  unknown_by_recovery: Record<string, { unknown: number;
                                        observations: number;
                                        axes: string[] }> | null;
  catch_up: {
    current_version?: number; cursor_run_id?: number;
    processed?: number | null; remaining?: number;
    remaining_is_capped?: boolean; caught_up?: boolean;
    latest_run_id?: number | null;
  } | null;
  calibrations: Array<{
    setting: string; current_value: number; candidate_value: number;
    affected: number; sample_candidate: number; verdict: string;
    why: string; applied: number;
  }>;
  calibration_note: string;
  state: string;
}

// Mirrors `learning.scan.RECOVERY_RETROACTIVE`. Anything else is treated as
// future-only, which is the safe way round: a new recovery class arriving
// unlabelled would otherwise be shown as already recovered.
const RETRO = "RETROACTIVELY_RECOVERABLE";

const pct = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v * 100)}%`;

const n2 = (v: number | null | undefined) =>
  v == null ? "—" : v.toFixed(2);

export default function AxisCoverage() {
  const [horizon, setHorizon] = useUrlState<string>("horizon", "24h");
  const axes = useLive<AxisDoc>(
    `${API}/axes?metric=forward_return_pct&horizon=${horizon}`,
    { interval: REFRESH.steady });
  const cover = useLive<CoverageDoc>(`${API}/coverage`,
                                     { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Axis Validation</h1>
        <span className="sub">
          What each of the nine lines of evidence could see, and what followed
          when it could.
        </span>
        <span className="spacer" />
        <Freshly state={axes.state} updatedAt={axes.updatedAt}
                 error={axes.error} />
      </div>

      <Body live={cover} rows={6}>
        {(cv) => (
          <>
            <Panel
              title="Where the evidence is missing"
              note="The denominator is the axis count and it never moves with the data."
            >
              <div className="stats">
                <Stat label="Scans read" big
                      value={<span>{num(cv.scans)}</span>} />
                <Stat label="Median coverage" big
                      value={<span>{pct(cv.median_coverage)}</span>}
                      hint={`of ${cv.axes_total} axes`} />
                <Stat label="Assessment version"
                      value={<span>v{cv.assessment_version}</span>} />
              </div>
              <Table
                dense
                head={["Axis", "Could see", "Could not", "Coverage",
                       "A gap here", "What it asks"]}
                rows={Object.entries(cv.by_axis ?? {})
                  .sort((a, b) => (a[1].known_share ?? 0)
                                  - (b[1].known_share ?? 0))
                  .map(([axis, v]) => [
                    <b key="a">{words(axis)}</b>,
                    <span key="k">{num(v.known)}</span>,
                    <span key="u"
                          className={v.unknown ? "" : "muted"}>
                      {num(v.unknown)}
                    </span>,
                    <Badge key="s"
                           tone={(v.known_share ?? 0) >= 0.9 ? "ok"
                             : (v.known_share ?? 0) >= 0.5 ? "warn" : "bad"}>
                      {pct(v.known_share)}
                    </Badge>,
                    // Which of the two kinds of gap this is. One closes by
                    // re-reading what is already stored; the other closes
                    // only as new rows are observed, and reading them as
                    // the same thing turns a wait into a promise.
                    <Badge key="r"
                           tone={v.recovery === RETRO ? "info" : "muted"}
                           title={(cv.recovery_meaning ?? {})[
                             v.recovery ?? ""] ?? ""}>
                      {v.recovery === RETRO ? "recoverable" : "future only"}
                    </Badge>,
                    <span key="w" className="col-note">
                      {(cv.axis_asks ?? {})[axis] ?? ""}
                    </span>,
                  ])}
                empty="No assessment has been made yet."
              />
              <p className="col-note">{cv.denominator}</p>
              <p className="col-note">{cv.recovery_note}</p>

              <div className="stats">
                {Object.entries(cv.unknown_by_recovery ?? {}).map(([k, v]) => (
                  <Stat key={k} label={`${words(k)} — could not see`}
                        value={<span>{num(v.unknown)}</span>}
                        hint={`of ${num(v.observations)} axis readings `
                              + `across ${v.axes.length} axes`} />
                ))}
                {/* An empty ledger makes "every stored scan has the
                    current version" true and useless, so the cursor is
                    always shown against the newest scan on record. */}
                <Stat
                  label="Current version reached"
                  tone={cv.catch_up?.caught_up ? undefined : "warn"}
                  value={<span>{cv.catch_up?.caught_up
                    ? "every stored scan" : "not yet"}</span>}
                  hint={cv.catch_up?.caught_up
                    ? `${num(cv.catch_up?.processed ?? 0)} assessments at `
                      + `v${cv.catch_up?.current_version}, cursor at `
                      + `${num(cv.catch_up?.cursor_run_id ?? 0)} of `
                      + `${num(cv.catch_up?.latest_run_id ?? 0)} scans`
                    : `${num(cv.catch_up?.remaining ?? 0)}`
                      + `${cv.catch_up?.remaining_is_capped ? "+" : ""} `
                      + `of ${num(cv.catch_up?.latest_run_id ?? 0)} scans `
                      + `still to re-assess`} />
              </div>
              {!cv.catch_up?.caught_up && (
                <p className="col-note">
                  A recoverable gap is only actually recovered once the
                  current assessment version has reached every stored scan.
                  Until then the recoverable column says what will be
                  recovered, not what has been.
                </p>
              )}
              {cv.by_chain && Object.keys(cv.by_chain).length > 1 && (
                <Table
                  dense
                  head={["Chain", "Scans", "Median coverage"]}
                  rows={Object.entries(cv.by_chain).map(([ch, v]) => [
                    <span key="c">{ch}</span>,
                    <span key="n">{num(v.scans)}</span>,
                    <span key="m">{pct(v.median_coverage)}</span>,
                  ])}
                />
              )}
            </Panel>

            <Panel
              title="Candidate thresholds"
              note="What a different line would have SEEN. Nothing applies one."
            >
              <Table
                dense
                head={["Setting", "Now", "Candidate", "Would move",
                       "Measured", "Verdict", "Applied"]}
                rows={(cv.calibrations ?? []).map((k) => [
                  <span key="s">{k.setting}</span>,
                  <span key="c" className="muted">{k.current_value}</span>,
                  <span key="v">{k.candidate_value}</span>,
                  <span key="a">{num(k.affected)}</span>,
                  <Sample key="m" n={k.sample_candidate}
                          meaningful={k.verdict === "AVAILABLE"} />,
                  <Badge key="w" tone={k.verdict === "AVAILABLE"
                    ? "info" : "muted"} title={k.why}>
                    {words(k.verdict)}
                  </Badge>,
                  <span key="p" className="muted">
                    {k.applied ? "yes" : "no"}
                  </span>,
                ])}
                empty="No calibration experiment has been run yet."
              />
              <p className="col-note">{cv.calibration_note}</p>
            </Panel>
          </>
        )}
      </Body>

      <Body live={axes} rows={6}>
        {(d) => (
          <>
            <div className="filters" style={{ margin: "10px 0" }}>
              <Segmented
                label="Horizon"
                value={d.horizon}
                onChange={setHorizon}
                options={(d.horizons ?? []).map((h) => [h, h] as
                  [string, string])}
              />
            </div>

            {/* A HORIZON WITH NO EVALUATIONS RENDERED NOTHING AT ALL --
                no panels, no sentence, just the picker over blank page.
                `if (!a) return null` per axis means an unevaluated horizon
                drops every one of them silently, which reads as a broken
                page rather than as "this horizon has not been measured".
                §18: an absence gets a word. */}
            {(d.axis_order ?? []).every((ax) => !(d.by_axis ?? {})[ax]) && (
              <p className="empty">
                Nothing has been evaluated at this horizon yet. The axes
                below are measured per horizon, so this is what has not
                been run — not a judgement that the axes fail here.
              </p>
            )}

            {(d.axis_order ?? []).map((axis) => {
              const a = (d.by_axis ?? {})[axis];
              if (!a) return null;
              return (
                <Panel key={axis} title={words(axis)} note={a.asks}>
                  <div className="stats">
                    <Stat label="Observations"
                          value={<span>{num(a.observations)}</span>} />
                    <Stat label="Could see"
                          value={<span>{num(a.usable)}</span>}
                          hint={pct(a.usable_share)} />
                    <Stat label="Could not"
                          tone={a.unknown ? "warn" : undefined}
                          value={<span>{num(a.unknown)}</span>} />
                  </div>
                  <Table
                    dense
                    head={["State", "Observations", "Measured", "Median",
                           "Denominator"]}
                    rows={Object.entries(a.by_state ?? {}).map(([st, g]) => [
                      <Badge key="s" tone={STATE_TONE[st] ?? "muted"}>
                        {words(st)}
                      </Badge>,
                      <span key="o">{num(g.observations)}</span>,
                      <Sample key="m" n={g.sample}
                              meaningful={g.sample >= d.min_group} />,
                      <span key="v">{n2(g.median)}</span>,
                      <span key="d" className="col-note">{g.denominator}</span>,
                    ])}
                    empty="Nothing recorded for this axis."
                  />
                  {!a.comparison_possible && (
                    <p className="col-note">
                      Not compared: {a.why_not_comparable
                        || `fewer than two states reached ${d.min_group} `
                           + `measured outcomes.`}
                    </p>
                  )}
                </Panel>
              );
            })}

            <p className="col-note">{d.unknown_is_not_adverse}</p>
            <p className="col-note">{d.not_accuracy}</p>
            <p className="col-note">{d.observational}</p>
            <p className="col-note">{d.shadow_note}</p>
          </>
        )}
      </Body>
    </>
  );
}

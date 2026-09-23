// Every scan somebody ran, and the shadow reading frozen beside it.
//
// The scans themselves are not new and neither is the ledger: `/scan` in
// Telegram and the dashboard's own run have always ended in the same
// `discovery_runs` row. What is new is reading that row as a learning
// observation and writing an assessment next to it — made from what was
// knowable when the scan finished, and never touched afterwards.
//
// Two things this page must never do, and both are easy to do by accident:
//
// It must not present an assessment as a recommendation. The verdicts are
// deliberately not "safe" or "legit": FAVORABLE_EVIDENCE means the evidence
// the scan could see pointed one way on a sample big enough to say so, and
// the sentence saying that travels with every count.
//
// It must not print an accuracy figure. "How often was CAUTION right?" needs
// matured outcomes, an explicit denominator and a population, and a card
// that answered it from these counts would be answering a different question.
//
// ONE read: `/learning/scans`.

import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import Pager from "../components/Pager";
import {
  Badge, Body, Freshly, Metric, Panel, Stat, Table, ago, num,
} from "../lib/ui";
import { words, type Counts } from "./AutonomousCommon";

const API = "/learning";
const PAGES = "/admin/learning";
const PAGE = 50;

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// FAVORABLE is the only one that reads as good news, and even it is muted
// into "info" rather than "ok": this is evidence about what was visible, and
// a green badge would be read as a recommendation.
const ASSESSMENT_TONE: Record<string, Tone> = {
  FAVORABLE_EVIDENCE: "info",
  CAUTION: "warn",
  AVOID_EVIDENCE: "bad",
  INSUFFICIENT_EVIDENCE: "muted",
  BLOCKED: "muted",
  UNAVAILABLE: "muted",
};

interface Row {
  id: number;
  chain: string;
  token: string;
  symbol: string | null;
  source: string | null;
  status: string;
  started_at: number;
  finished_at: number | null;
  holders_read: number | null;
  usable: number | null;
  notable: number | null;
  provider_calls: number | null;
  duration_ms: number | null;
  assessment: string | null;
  coverage: number | null;
  headline: string | null;
  example_id: number | null;
  eligibility: string | null;
}

interface Doc {
  ok: boolean;
  note: string;
  shadow_note: string;
  rows: Row[];
  total: number | null;
  limit: number;
  offset: number;
  window_days: number;
  scans_today: number | null;
  scans_window: number | null;
  unique_tokens: number | null;
  by_source: Counts | null;
  by_status: Counts | null;
  assessed: number | null;
  average_coverage: number | null;
  examples: number | null;
  by_eligibility: Counts | null;
  every_scan_counts: string;
  assessments: {
    by_assessment: Counts | null;
    coverage_by_assessment: Record<string, number | null> | null;
    meaning: Record<string, string> | null;
    total: number;
    not_a_score: string;
  } | null;
  data_state: string;
}

const short = (s: string | null | undefined) =>
  !s ? "—" : s.length > 14 ? `${s.slice(0, 6)}…${s.slice(-4)}` : s;

const asPct = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v * 100)}%`;

export default function ScanIntelligence() {
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const [assessment, setAssessment] = useUrlState("assessment", "");
  const query = `limit=${PAGE}&offset=${offset}`
    + (assessment ? `&assessment=${assessment}` : "");
  const live = useLive<Doc>(`${API}/scans?${query}`,
                            { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Scan Intelligence</h1>
        <span className="sub">
          Every scan somebody ran, and the reading that was frozen beside it
          at the time.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(d) => (
          <>
            <div className="gap-note">
              <b>None of this is a recommendation.</b> An assessment says
              which way the evidence a scan could see happened to point, on
              the sample it had. It is not a claim about what happens next,
              and nothing here has ever changed an alert.
            </div>

            <Panel
              title="Scans"
              note="A scan enters this record whether or not it found anything."
            >
              <div className="stats">
                <Stat label="Last 24 hours" big
                      value={<Metric value={d.scans_today}
                                     missing="unavailable" />} />
                <Stat label={`Last ${d.window_days} days`} big
                      value={<Metric value={d.scans_window}
                                     missing="unavailable" />} />
                <Stat label="Distinct tokens"
                      value={<Metric value={d.unique_tokens}
                                     missing="unavailable" />}
                      hint="the same CA scanned twice is two observations" />
                <Stat label="Average coverage"
                      value={<span>{asPct(d.average_coverage)}</span>}
                      hint="how much of the picture the scans could answer" />
              </div>
              <div className="stats">
                {Object.entries(d.by_source ?? {}).map(([k, n]) => (
                  <Stat key={k} label={words(k)}
                        value={<span>{num(n)}</span>}
                        hint="one ledger, both surfaces" />
                ))}
                {Object.entries(d.by_status ?? {}).map(([k, n]) => (
                  <Stat key={k} label={words(k)}
                        value={<span>{num(n)}</span>} />
                ))}
              </div>
              <p className="col-note">{d.every_scan_counts}</p>
            </Panel>

            <Panel
              title="How the readings fell"
              note="A count of assessments, which is not a count of correct assessments."
            >
              <div className="stats">
                {Object.entries(d.assessments?.by_assessment ?? {})
                  .map(([k, n]) => (
                    <Stat
                      key={k}
                      label={<Badge tone={ASSESSMENT_TONE[k] ?? "muted"}>
                        {words(k)}
                      </Badge>}
                      value={<span>{num(n)}</span>}
                      hint={`coverage ${asPct(
                        (d.assessments?.coverage_by_assessment ?? {})[k])}`}
                      to={`${PAGES}/scans?assessment=${k}`}
                    />
                  ))}
              </div>
              <Table
                dense
                head={["Reading", "What it means"]}
                rows={Object.entries(d.assessments?.meaning ?? {}).map(
                  ([k, v]) => [
                    <Badge key="k" tone={ASSESSMENT_TONE[k] ?? "muted"}>
                      {words(k)}
                    </Badge>,
                    <span key="v" className="col-note">{v}</span>,
                  ])}
                empty="No assessment vocabulary was published."
              />
              <p className="col-note">{d.assessments?.not_a_score}</p>
            </Panel>

            <Panel
              title="Learning from scans"
              note="A scan becomes an observation; whether it becomes a training row depends on what was knowable and what has since matured."
            >
              <div className="stats">
                <Stat label="Observations" big
                      value={<Metric value={d.examples}
                                     missing="unavailable" />} />
                <Stat label="Assessed"
                      value={<Metric value={d.assessed}
                                     missing="unavailable" />} />
                {Object.entries(d.by_eligibility ?? {}).map(([k, n]) => (
                  <Stat key={k} label={words(k)}
                        value={<span>{num(n)}</span>} />
                ))}
              </div>
            </Panel>

            <Panel
              title="History"
              actions={assessment
                ? <a href={`${PAGES}/scans`}
                     onClick={(e) => { e.preventDefault(); setAssessment(""); }}>
                    Clear filter →
                  </a>
                : undefined}
            >
              <Table
                dense
                head={["When", "Source", "Token", "Reading", "Coverage",
                       "Holders", "Usable", "Status", ""]}
                rows={(d.rows ?? []).map((r) => [
                  <span key="t" className="muted">{ago(r.finished_at)}</span>,
                  <span key="s">{words(r.source ?? "unknown")}</span>,
                  <span key="k" title={r.token}>
                    {r.symbol ? `${r.symbol} · ` : ""}{short(r.token)}
                  </span>,
                  r.assessment
                    ? <Badge key="a" tone={ASSESSMENT_TONE[r.assessment]
                                           ?? "muted"}
                             title={r.headline ?? undefined}>
                        {words(r.assessment)}
                      </Badge>
                    : <span key="a" className="muted">not read yet</span>,
                  <span key="c">{asPct(r.coverage)}</span>,
                  <span key="h">{r.holders_read != null
                    ? num(r.holders_read) : "—"}</span>,
                  <span key="u">{r.usable != null ? num(r.usable) : "—"}</span>,
                  <span key="st" className="muted">{words(r.status)}</span>,
                  <Link key="o" to={`${PAGES}/scan?run_id=${r.id}`}>Open</Link>,
                ])}
                empty="No scan has finished in this window."
              />
              <Pager offset={d.offset} limit={d.limit} total={d.total}
                     onOffset={setOffset} />
            </Panel>

            <p className="col-note">{d.shadow_note}</p>
          </>
        )}
      </Body>
    </>
  );
}

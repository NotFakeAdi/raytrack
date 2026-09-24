// The Model Lab: data, model, evaluation, promotion, kept apart.
//
// Four things a reader has to be able to tell apart on this page, because
// collapsing any two of them is how a shadow experiment gets described as a
// live model:
//
//   a CANDIDATE exists and is deployed nowhere
//   a SHADOW model predicts into a log nothing reads
//   an ELIGIBLE model would pass every automatic gate and nobody has asked
//   an ACTIVE model was approved by a person, at the ACTIVE_SHADOW stage,
//     and still changes no alert
//
// There is no AUTO PROMOTE button and there will not be one. What there is
// instead is a button that runs ONE step of the loop, which stops at step 10.
//
// ONE read: `/learning/lab`.

import { Link } from "react-router-dom";

import { REFRESH, useLive } from "../lib/refresh";
import {
  Action, Badge, Body, Freshly, Panel, Stat, Table, ago, num,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/learning";
const LAB = "/admin/learning/lab";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// Nothing here is green for being ACTIVE. ACTIVE means a person approved it
// for a stage that reads a page, which is worth marking and is not a win.
const STATUS_TONE: Record<string, Tone> = {
  CANDIDATE: "muted",
  VALIDATING: "info",
  SHADOW: "info",
  VALIDATED: "ok",
  PROMOTION_PENDING: "warn",
  ACTIVE: "warn",
  RETIRED: "muted",
  REJECTED: "muted",
};

const DRIFT_TONE: Record<string, Tone> = {
  NONE: "ok",
  WATCH: "info",
  RETRAIN_CANDIDATE: "warn",
};

interface DatasetRow {
  id: number;
  dataset_key: string;
  target: string;
  population: string;
  member_n: number;
  candidate_n: number;
  excluded_n: number;
  positives_n: number | null;
  readiness: string;
  not_ready_why: string[] | null;
  nansen_state: string | null;
  created_at: number;
}

interface QueueRow {
  model_key: string;
  target: string;
  status: string;
  stage: string | null;
  version: number;
  population?: string | null;
  member_n?: number | null;
  gates_passed?: number;
  gates_total?: number;
}

interface DriftRow {
  model_key: string;
  kind: string;
  subject: string;
  state: string;
  delta_pct: number | null;
  recent_sample: number;
  observed_at: number;
  why: string | null;
}

interface Doc {
  datasets: { datasets: number; ready: number; not_ready: number };
  models: { models: number; by_status: Record<string, number>;
            with_a_dataset: number; seed_note: string };
  promotion: {
    promotion_enabled: boolean; promotion_pending: number;
    active_shadow: number; active_production: number; approvals: number;
    active_production_reachable: boolean; why: string;
  };
  drift: { observations: number; by_state: Record<string, number>;
           retrain_candidate: number; why: string };
  replays: { replays: number; bounded_to: number };
  lifecycle: { autotrain: boolean; steps: string[]; populations: string[];
               why: string };
  queue: QueueRow[];
  eligible: QueueRow[];
  recent_datasets: DatasetRow[];
  recent_drift: DriftRow[];
  targets: Record<string, string | null>;
  populations: Record<string, string>;
  statuses: Record<string, string>;
  stages: Record<string, string>;
  gates: Record<string, string>;
  autotrain: boolean;
  promotion_enabled: boolean;
  active_production: string;
  no_alert_path: { highest_reachable_stage: string; why: string };
}

function Flag({ on, label, off }: { on: boolean; label: string;
                                    off: string }) {
  return (
    <Stat label={label} value={on ? "on" : "off"}
          tone={on ? "warn" : "ok"} hint={on ? undefined : off} />
  );
}

export default function ModelLab() {
  const live = useLive<Doc>(`${API}/lab`, { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Model Lab</h1>
        <span className="sub">
          Dataset versions, candidates, holdouts, replay, drift and the
          promotion gate — with the four states kept apart.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(d) => (
          <>
            <div className="gap-note">
              <b>No model here changes what the bot sends.</b>{" "}
              {d.no_alert_path.why}
            </div>

            <div className="stat-row">
              <Stat label="Dataset versions" value={num(d.datasets.datasets)}
                    hint={`${num(d.datasets.ready)} ready`} />
              <Stat label="Candidates"
                    value={num(d.models.by_status.CANDIDATE ?? 0)} />
              <Stat label="Shadow"
                    value={num(d.models.by_status.SHADOW ?? 0)} />
              <Stat label="Validated"
                    value={num(d.models.by_status.VALIDATED ?? 0)} />
              <Stat label="Waiting for a person"
                    value={num(d.promotion.promotion_pending)}
                    tone={d.promotion.promotion_pending ? "warn" : undefined} />
              <Stat label="Active (shadow)"
                    value={num(d.promotion.active_shadow)}
                    hint="reads a page; changes no alert" />
              <Stat label="Active (production)"
                    value={num(d.promotion.active_production)}
                    hint="not reachable in this phase" />
              <Stat label="Retrain suggested"
                    value={num(d.drift.retrain_candidate)}
                    hint="a suggestion; nothing retrains" />
            </div>

            <Panel
              title="The switches"
              note="Off by default, and off means off. The flag that names automatic training turns the Phase 4 daily baseline fit off too — a flag that leaves a trainer running is a flag that lies."
            >
              <div className="stat-row">
                <Flag on={d.autotrain} label="LEARNING_AUTOTRAIN"
                      off="nothing fits by itself" />
                <Flag on={d.promotion_enabled} label="MODEL_PROMOTION"
                      off="the approve action is closed; the gate still runs" />
                <Flag on={false} label="ACTIVE_PRODUCTION"
                      off="refused, not merely unset" />
              </div>
              <p className="col-note">{d.active_production}</p>
              <p className="col-note">{d.lifecycle.why}</p>
              <div className="row-actions">
                <Action label="Run one lifecycle step"
                        path={`${API}/lab/step`} body={{}}
                        onDone={live.reload} />
              </div>
            </Panel>

            {d.queue.length > 0 && (
              <Panel
                title="Waiting for a person"
                note="Somebody asked for this to be reviewed. Waiting is not approval, and it expires back to VALIDATED rather than forward."
              >
                <Table
                  dense
                  head={["Model", "Target", "Population", "Rows", "Status"]}
                  rows={d.queue.map((r) => [
                    <Link key="m" to={`${LAB}/model?key=${
                      encodeURIComponent(r.model_key)}`}>{r.model_key}</Link>,
                    <span key="t">{r.target}</span>,
                    <span key="p" className="muted">
                      {r.population ?? "—"}</span>,
                    <span key="n">{num(r.member_n ?? 0)}</span>,
                    <Badge key="s" tone={STATUS_TONE[r.status] ?? "muted"}
                           title={d.statuses[r.status]}>
                      {words(r.status)}</Badge>,
                  ])}
                />
              </Panel>
            )}

            <Panel
              title="Every automatic gate passes"
              note="Eligible, and nobody has asked. These are NOT pending: a person has to request the review, and a person has to approve it."
            >
              <Table
                dense
                head={["Model", "Target", "Gates", "Status", ""]}
                rows={d.eligible.map((r) => [
                  <Link key="m" to={`${LAB}/model?key=${
                    encodeURIComponent(r.model_key)}`}>{r.model_key}</Link>,
                  <span key="t">{r.target}</span>,
                  <span key="g">{num(r.gates_passed ?? 0)} of{" "}
                    {num(r.gates_total ?? 0)}</span>,
                  <Badge key="s" tone={STATUS_TONE[r.status] ?? "muted"}>
                    {words(r.status)}</Badge>,
                  <Link key="l" className="ghost tiny"
                        to={`${LAB}/model?key=${
                          encodeURIComponent(r.model_key)}`}>Review</Link>,
                ])}
                empty="No candidate passes every gate yet. That is the usual state while the dataset is young."
              />
            </Panel>

            <Panel
              title="Dataset versions"
              note="Frozen: the rows are a table rather than a query, so the same definition returns the same examples for ever."
              actions={
                <Link className="ghost tiny" to={`${LAB}/datasets`}>
                  All datasets
                </Link>
              }
            >
              <Table
                dense
                head={["Target", "Population", "Looked at", "Kept",
                       "Positives", "Outside evidence", "State", "Built"]}
                rows={d.recent_datasets.map((r) => [
                  <Link key="t" to={`${LAB}/datasets?dataset=${r.id}`}>
                    {r.target}</Link>,
                  <span key="p" className="muted"
                        title={d.populations[r.population]}>
                    {r.population}</span>,
                  <span key="c">{num(r.candidate_n)}</span>,
                  <span key="m">{num(r.member_n)}</span>,
                  <span key="q">{r.positives_n === null ? "—"
                    : num(r.positives_n)}</span>,
                  <span key="n" className="muted">
                    {words(r.nansen_state ?? "—")}</span>,
                  <Badge key="s"
                         tone={r.readiness === "READY" ? "ok" : "muted"}
                         title={(r.not_ready_why ?? []).join("; ")}>
                    {words(r.readiness)}</Badge>,
                  <span key="a" className="muted">{ago(r.created_at)}</span>,
                ])}
                empty="No dataset version has been built. Nothing builds one by itself."
              />
            </Panel>

            <Panel
              title="Drift"
              note={d.drift.why}
            >
              <Table
                dense
                head={["Model", "Kind", "Subject", "Move", "Sample", "State",
                       "Seen"]}
                rows={d.recent_drift.map((r) => [
                  <Link key="m" to={`${LAB}/model?key=${
                    encodeURIComponent(r.model_key)}`}>{r.model_key}</Link>,
                  <span key="k" className="muted">{words(r.kind)}</span>,
                  <span key="s">{r.subject}</span>,
                  <span key="d">{r.delta_pct === null ? "—"
                    : `${r.delta_pct > 0 ? "+" : ""}${r.delta_pct}%`}</span>,
                  <span key="n">{num(r.recent_sample)}</span>,
                  <Badge key="t" tone={DRIFT_TONE[r.state] ?? "muted"}
                         title={r.why ?? undefined}>
                    {words(r.state)}</Badge>,
                  <span key="a" className="muted">{ago(r.observed_at)}</span>,
                ])}
                empty="Nothing has been measured for drift yet."
              />
            </Panel>

            <Panel
              title="What a promotion has to clear"
              note="Configurable gates with visible definitions. They check that the evidence exists and is big enough to read — whether it is persuasive is the operator's judgement."
            >
              <Table
                dense
                head={["Gate", "Criterion"]}
                rows={Object.entries(d.gates).map(([k, v]) => [
                  <b key="k">{words(k)}</b>,
                  <span key="v" className="col-note">{v}</span>,
                ])}
              />
              <p className="col-note">
                <b>operator_review can never pass from data.</b> That is why
                there is no arrangement of numbers that promotes a model by
                itself.
              </p>
            </Panel>

            <Panel title="The stages" note={d.no_alert_path.why}>
              <Table
                dense
                head={["Stage", "What it means"]}
                rows={Object.entries(d.stages).map(([k, v]) => [
                  <b key="k">{words(k)}</b>,
                  <span key="v" className="col-note">{v}</span>,
                ])}
              />
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}

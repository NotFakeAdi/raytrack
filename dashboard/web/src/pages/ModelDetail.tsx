// One model, end to end: why it exists, what it was measured on, and what
// it would take to promote it.
//
// The promotion controls live here rather than on a list, deliberately. A
// button that approves a model from a table is a button somebody presses
// without the evidence in front of them, and the whole point of the gate is
// that a person looked. So the controls sit under the gate report, the three
// holdouts, the replay and the drift — in that order.
//
// `operator` is a text field and this page says so. It is authenticated by
// possession of the admin token and by nothing else; an approval record that
// reads like an identity and is a free-text box is worse than no name at all.
//
// ONE read: `/learning/lab/model`.

import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { REFRESH, useLive } from "../lib/refresh";
import {
  Action, Badge, Body, Freshly, Panel, Stat, Table, ago, num, stamp,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/learning";
const LAB = "/admin/learning/lab";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

interface Gate {
  gate: string;
  criterion: string;
  threshold: number | string | null;
  why: string;
  measured: unknown;
  verdict: string;
}

interface Doc {
  ok: boolean;
  model: Record<string, string | number | null>;
  features: number;
  algorithm: string | null;
  seed: number | null;
  seed_note: string;
  hyperparams: Record<string, unknown> | null;
  dataset: Record<string, string | number | null> | null;
  dataset_verified: { reproducible: boolean; why: string } | null;
  baseline_key: string | null;
  evaluations: Record<string, { split: string; sample: number;
                                positives: number | null;
                                split_method: string | null;
                                metrics: Record<string, unknown> | null }>;
  shadow: { predictions: number; matured: number; from: number | null;
            to: number | null; in_sample?: number; oos?: number;
            qualifying_oos?: number; mature_oos?: number;
            passes?: boolean; why?: string;
            entities_also_in_training?: number;
            by_state?: Record<string, number>;
            state_meaning?: Record<string, string> };
  replays: Array<{ replay_key: string; grouped_by: string | null;
                   window_from: number; window_to: number; sample: number;
                   matured: number | null; skipped_trained: number | null;
                   state: string }>;
  drift: Array<{ kind: string; subject: string; state: string;
                 delta_pct: number | null; recent_sample: number;
                 observed_at: number }>;
  promotions: Array<{ action: string; operator: string; note: string | null;
                      from_status: string | null; to_status: string | null;
                      stage: string | null; gates_passed: number | null;
                      gates_total: number | null; created_at: number }>;
  gates: { gates: Gate[]; passed: number; total: number;
           ready_for_review: boolean; failed: string[]; why: string;
           promotion_enabled: boolean; active_production: string };
  stage_meaning: Record<string, string>;
  no_alert_path: { highest_reachable_stage: string; why: string };
}

const VERDICT_TONE: Record<string, Tone> = {
  PASS: "ok", FAIL: "bad", NOT_MEASURED: "muted",
};

function metric(m: Record<string, unknown> | null, key: string): string {
  const v = m?.[key];
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return v.toFixed(3);
  return String(v);
}

export default function ModelDetail() {
  const [params] = useSearchParams();
  const key = params.get("key") ?? "";
  const [who, setWho] = useState("");
  const [note, setNote] = useState("");
  const live = useLive<Doc>(
    `${API}/lab/model?model_key=${encodeURIComponent(key)}`,
    { interval: REFRESH.steady, skip: !key });

  const q = (path: string) =>
    `${API}/lab/${path}?model_key=${encodeURIComponent(key)}`
    + `&operator=${encodeURIComponent(who)}`
    + `&note=${encodeURIComponent(note)}`;

  if (!key)
    return (
      <div className="gap-note">
        No model named. Open one from <Link to={LAB}>the Model Lab</Link>.
      </div>
    );

  return (
    <>
      <div className="page-head">
        <h1>{key}</h1>
        <span className="sub">
          Lineage, the three holdouts, the replay, drift, and the gate.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(d) => (
          <>
            <div className="gap-note">
              <b>{words(String(d.model.status ?? ""))}</b>
              {d.model.stage ? ` · ${words(String(d.model.stage))}` : ""}.{" "}
              {d.no_alert_path.why}
            </div>

            <Panel
              title="Why this model exists"
              note="MODEL → DATASET → FEATURE SCHEMA → TRAINING → VALIDATION → SHADOW → PROMOTION → OUTCOMES. One document, because each link has its own sample and a flattened row would carry one denominator for six numbers."
            >
              <div className="stat-row">
                <Stat label="Target" value={String(d.model.target ?? "—")}
                      hint={String(d.model.horizon ?? "")} />
                <Stat label="Algorithm" value={d.algorithm ?? "—"}
                      hint={`seed ${d.seed ?? "—"}`} />
                <Stat label="Features" value={num(d.features)} />
                <Stat label="Trained on"
                      value={num(Number(d.model.train_n ?? 0))} />
                <Stat label="Dataset"
                      value={d.dataset ? `#${d.dataset.id}` : "—"}
                      hint={d.dataset
                        ? `${d.dataset.population} · ${num(Number(
                            d.dataset.member_n ?? 0))} rows`
                        : "fitted before dataset versions existed"} />
                <Stat label="Reproducible"
                      value={d.dataset_verified?.reproducible ? "yes" : "no"}
                      tone={d.dataset_verified?.reproducible ? "ok" : "bad"} />
              </div>
              <p className="col-note">{d.seed_note}</p>
              {d.dataset && (
                <p className="col-note">
                  <Link to={`${LAB}/datasets?dataset=${d.dataset.id}`}>
                    Open the dataset
                  </Link>{" · "}
                  training cutoff {stamp(Number(d.model.training_cutoff ?? 0))}
                  {" · "}comparator{" "}
                  {d.baseline_key
                    ? <Link to={`${LAB}/model?key=${
                        encodeURIComponent(d.baseline_key)}`}>
                        {d.baseline_key}</Link>
                    : "none"}
                </p>
              )}
            </Panel>

            <Panel
              title="Measured three ways"
              note="TIME, ENTITY and COMBINED answer three different questions, and the easy one is the one a reader quotes. No metric here travels without its sample."
              actions={
                <Action label="Re-measure" path={`${API}/lab/validate?model_key=${
                  encodeURIComponent(key)}`} body={{}}
                        onDone={live.reload} />
              }
            >
              <Table
                head={["Split", "Method", "Sample", "Positives", "Base rate",
                       "Precision", "Recall", "F1", "ROC-AUC", "PR-AUC",
                       "MAE", "R²"]}
                rows={Object.values(d.evaluations).map((e) => [
                  <b key="s">{words(e.split)}</b>,
                  <span key="m" className="muted">{e.split_method ?? "—"}</span>,
                  <span key="n">{num(e.sample)}</span>,
                  <span key="p">{e.positives === null ? "—"
                    : num(e.positives)}</span>,
                  <span key="b">{metric(e.metrics, "base_rate")}</span>,
                  <span key="pr">{metric(e.metrics, "precision")}</span>,
                  <span key="re">{metric(e.metrics, "recall")}</span>,
                  <span key="f1">{metric(e.metrics, "f1")}</span>,
                  <span key="ro">{metric(e.metrics, "roc_auc")}</span>,
                  <span key="pa">{metric(e.metrics, "pr_auc")}</span>,
                  <span key="ma">{metric(e.metrics, "mae")}</span>,
                  <span key="r2">{metric(e.metrics, "r2")}</span>,
                ])}
                empty="Nothing has been measured yet."
              />
              <p className="col-note">
                A holdout is a sample of the dataset chosen by a hash and a
                date; a shadow figure is a prediction written BEFORE the
                outcome existed.
              </p>
            </Panel>

            <Panel
              title="Shadow predictions"
              note="Split by whether the model was fitted on the row. Until Phase 7.1 these were one number, so a model scored on its own training set reported itself as shadow evaluated."
              actions={
                <Action label="Write out-of-sample predictions"
                        path={`${API}/lab/shadow?model_key=${
                          encodeURIComponent(key)}`} body={{}}
                        onDone={live.reload} />
              }
            >
              <div className="stat-row">
                <Stat label="In sample"
                      value={num(d.shadow.in_sample ?? 0)}
                      hint="fitted on, or contemporaneous with the fit" />
                <Stat label="Out of sample"
                      value={num(d.shadow.oos ?? 0)}
                      hint="after the cutoff, not TRAIN, not VALIDATION" />
                <Stat label="Matured out of sample"
                      value={num(d.shadow.mature_oos ?? 0)}
                      tone={d.shadow.mature_oos ? "ok" : undefined}
                      hint="what the promotion gate counts" />
                <Stat label="Entities also in training"
                      value={num(d.shadow.entities_also_in_training ?? 0)}
                      hint="the ENTITY holdout is the gate for this" />
              </div>
              {d.shadow.mature_oos ? (
                <Table
                  dense
                  head={["State", "Rows", "What it means"]}
                  rows={Object.entries(d.shadow.by_state ?? {}).map(
                    ([st, n]) => [
                      <Badge key="s" tone={st === "OOS" ? "ok" : "muted"}>
                        {words(st)}</Badge>,
                      <span key="n">{num(n)}</span>,
                      <span key="w" className="col-note">
                        {(d.shadow.state_meaning ?? {})[st]
                          ?? ("written before the distinction existed, and "
                              + "never counted as evidence")}</span>,
                    ])}
                />
              ) : (
                <p className="gap-note">
                  {/* `why` is the same sentence when there is nothing to
                      report, so printing both said it twice. */}
                  <b>NO QUALIFYING OUT-OF-SAMPLE SHADOW DATA.</b>{" "}
                  {num(d.shadow.in_sample ?? 0)} prediction(s) exist on rows
                  this model was fitted on or had already seen; none of them
                  is evidence about anything.
                </p>
              )}
            </Panel>

            <Panel
              title="Historical replay"
              note="Walked in order, over moments AFTER the training cutoff, reading only the features frozen at each T0. Replaying rows it was fitted on would be a memory test with a performance metric's name on it."
              actions={
                <Action label="Run a replay"
                        path={`${API}/lab/replay?model_key=${
                          encodeURIComponent(key)}`} body={{}}
                        onDone={live.reload} />
              }
            >
              <Table
                dense
                head={["Window", "Grouped by", "Replayed", "Skipped (fitted on)",
                       "State"]}
                rows={d.replays.map((r) => [
                  <span key="w" className="muted">
                    {stamp(r.window_from)} → {stamp(r.window_to)}</span>,
                  <span key="g" className="muted">
                    {r.grouped_by ?? "—"}</span>,
                  <span key="s">{num(r.sample)}</span>,
                  <span key="m">{num(r.skipped_trained ?? 0)}</span>,
                  <Badge key="t"
                         tone={r.state === "AVAILABLE" ? "ok" : "muted"}>
                    {words(r.state)}</Badge>,
                ])}
                empty="No replay has been run for this model."
              />
            </Panel>

            <Panel
              title="Drift"
              note="A recommendation at most. RETRAIN_CANDIDATE means a person might want to build a new dataset — nothing retrains and nothing promotes."
              actions={
                <Action label="Check for drift"
                        path={`${API}/lab/drift?model_key=${
                          encodeURIComponent(key)}`} body={{}}
                        onDone={live.reload} />
              }
            >
              <Table
                dense
                head={["Kind", "Subject", "Move", "Sample", "State", "Seen"]}
                rows={d.drift.map((r) => [
                  <span key="k" className="muted">{words(r.kind)}</span>,
                  <span key="s">{r.subject}</span>,
                  <span key="d">{r.delta_pct === null ? "—"
                    : `${r.delta_pct > 0 ? "+" : ""}${r.delta_pct}%`}</span>,
                  <span key="n">{num(r.recent_sample)}</span>,
                  <Badge key="t" tone={r.state === "RETRAIN_CANDIDATE"
                    ? "warn" : r.state === "NONE" ? "ok" : "info"}>
                    {words(r.state)}</Badge>,
                  <span key="a" className="muted">{ago(r.observed_at)}</span>,
                ])}
                empty="Drift has not been measured for this model."
              />
            </Panel>

            <Panel
              title={`The gate — ${d.gates.passed} of ${d.gates.total} pass`}
              note={d.gates.why}
              actions={
                <Badge tone={d.gates.ready_for_review ? "ok" : "muted"}>
                  {d.gates.ready_for_review ? "eligible for review"
                    : `${d.gates.failed.length} outstanding`}
                </Badge>
              }
            >
              <Table
                head={["Gate", "Verdict", "Measured", "Criterion"]}
                rows={d.gates.gates.map((g) => [
                  <b key="g">{words(g.gate)}</b>,
                  <Badge key="v" tone={VERDICT_TONE[g.verdict] ?? "muted"}
                         title={g.why}>{words(g.verdict)}</Badge>,
                  <span key="m" className="mono">
                    {typeof g.measured === "object" && g.measured !== null
                      ? Object.entries(g.measured as Record<string, unknown>)
                          .map(([k, v]) => `${k}=${v}`).join(" ")
                      : String(g.measured ?? "—")}</span>,
                  <span key="c" className="col-note">{g.criterion}</span>,
                ])}
              />
              <p className="col-note">
                <b>operator_review can never pass from data.</b> That is what
                makes "all gates pass" impossible without a person, and it is
                why there is no arrangement of numbers that promotes a model
                by itself.
              </p>
            </Panel>

            <Panel
              title="The operator's act"
              note={d.gates.promotion_enabled
                ? "Every action is recorded with your name, the time, and the gate report as it stood."
                : "MODEL_PROMOTION is not set, so these are closed. The gate above still runs and still reports, because knowing a model would pass is what you need in order to decide about the flag."}
            >
              <div className="row-actions">
                <label>
                  Operator{" "}
                  <input value={who} onChange={(e) => setWho(e.target.value)}
                         placeholder="your name" />
                </label>
                <label>
                  Note{" "}
                  <input value={note} onChange={(e) => setNote(e.target.value)}
                         placeholder="why" />
                </label>
              </div>
              {d.gates.promotion_enabled && who.trim() ? (
                <div className="row-actions">
                  <Action label="Request review"
                          path={q("request-review")} body={{}}
                          onDone={live.reload} />
                  <Action label="Approve (shadow)" path={q("approve")}
                          body={{}} onDone={live.reload}
                          confirm="The model becomes ACTIVE at the ACTIVE_SHADOW stage. It changes no alert." />
                  <Action label="Reject" path={q("reject")} body={{}}
                          danger onDone={live.reload}
                          confirm="A rejected model does not come back by being retrained." />
                  <Action label="Retire" path={q("retire")} body={{}}
                          danger onDone={live.reload}
                          confirm="Nothing is deleted; its predictions stay attributed to it." />
                  <Action label="Roll back to this" path={q("rollback")}
                          body={{}} onDone={live.reload}
                          confirm="Only a model that was already approved can be restored." />
                </div>
              ) : (
                <p className="col-note">
                  {d.gates.promotion_enabled
                    ? "Type a name first: every lifecycle action records who took it."
                    : d.gates.active_production}
                </p>
              )}
              <p className="col-note">
                <b>About the name.</b> It is a text field authenticated by
                possession of the admin token and by nothing else. It is a
                claim about who acted, not proof of it.
              </p>
            </Panel>

            <Panel title="What people did"
                   note="Append-only. An approval that could be edited afterwards is a record of the last person to touch the row.">
              <Table
                dense
                head={["Action", "Operator", "From", "To", "Stage", "Gates",
                       "Note", "When"]}
                rows={d.promotions.map((p) => [
                  <b key="a">{words(p.action)}</b>,
                  <span key="o">{p.operator}</span>,
                  <span key="f" className="muted">
                    {words(p.from_status ?? "—")}</span>,
                  <span key="t" className="muted">
                    {words(p.to_status ?? "—")}</span>,
                  <span key="s" className="muted">
                    {words(p.stage ?? "—")}</span>,
                  <span key="g">{p.gates_total
                    ? `${p.gates_passed}/${p.gates_total}` : "—"}</span>,
                  <span key="n" className="col-note">{p.note || "—"}</span>,
                  <span key="w" className="muted">{ago(p.created_at)}</span>,
                ])}
                empty="Nobody has acted on this model."
              />
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}

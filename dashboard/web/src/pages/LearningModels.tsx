// Every baseline that was fitted — and every one that was refused.
//
// The refusals are the point of this page, not an error state. Most targets
// most of the time do not have enough matured, balanced, split data to fit
// anything, and a layer that silently skipped them would look identical to
// one that was never run. So a refusal gets a row with its numbers attached
// and the sentence saying which minimum it missed.
//
// Two things are never shown. There is no promote button, because there is no
// ACTIVE state to promote into and a button that cannot fire must not exist
// (`.claude/rules/services.md`). And there is no "best model" ranking: a model
// predicting liquidity survival and one predicting a forward return have not
// been asked the same question, and no number orders them.
//
// ONE read: `/learning/models`.

import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Freshly, Panel, Sample, Stat, Table, num,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/learning";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// None of these means "in use", because none of them can. SHADOW is the
// working state and it is deliberately quiet.
const STATUS_TONE: Record<string, Tone> = {
  CANDIDATE: "muted",
  SHADOW: "info",
  VALIDATED: "ok",
  RETIRED: "muted",
};

interface Metrics {
  sample?: number;
  positives?: number;
  base_rate?: number | null;
  accuracy?: number | null;
  precision?: number | null;
  recall?: number | null;
  f1?: number | null;
  roc_auc?: number | null;
  pr_auc?: number | null;
  lift_over_base?: number | null;
  mae?: number | null;
  rmse?: number | null;
  r2?: number | null;
  spearman?: number | null;
  state?: string;
  read_accuracy_against?: string;
  read_r2_against?: string;
  calibration?: { bins: Array<{ from: number; to: number; n: number;
                                predicted: number | null;
                                actual: number | null }> };
}

interface Evaluation {
  split: string;
  horizon: string | null;
  sample: number;
  positives: number | null;
  metrics: Metrics | null;
  coverage: Record<string, unknown> | null;
  entity_split: number | null;
  split_method: string | null;
}

interface ModelRow {
  id: number;
  model_key: string;
  name: string;
  kind: string;
  target: string;
  target_kind: string;
  horizon: string | null;
  status: string;
  dataset_version: number;
  feature_version: number;
  split_method: string;
  train_n: number | null;
  validation_n: number | null;
  holdout_n: number | null;
  positive_n: number | null;
  base_rate: number | null;
  refused_why: string | null;
  asks: string | null;
  updated_at: number | null;
  evaluations: Evaluation[];
}

interface Doc {
  ok: boolean;
  note: string;
  shadow_note: string;
  rows: ModelRow[];
  total: number;
  statuses: string[];
  status_meaning: Record<string, string> | null;
  targets: Record<string, { asks?: string; kind?: string;
                            horizon?: string }> | null;
  promotion_rule: string;
  minimums: Record<string, number> | null;
  data_state: string;
}

const n3 = (v: number | null | undefined) =>
  v == null ? "—" : v.toFixed(3);

/** A metric and the sample it was measured over. Never one without the other. */
function Cell({ value, sample }: { value: number | null | undefined;
                                   sample: number }) {
  if (value == null) return <span className="muted">—</span>;
  return (
    <span title={`measured over ${sample} examples`}>
      {value.toFixed(3)}
    </span>
  );
}

function Evaluations({ rows, kind }: { rows: Evaluation[]; kind: string }) {
  if (!rows.length)
    return <p className="empty">This model has not been evaluated.</p>;
  const regression = kind === "REGRESSION";
  return (
    <>
      <Table
        dense
        head={regression
          ? ["Split", "Sample", "MAE", "RMSE", "R²", "Rank corr."]
          : ["Split", "Sample", "Positives", "Base rate", "ROC-AUC",
             "PR-AUC", "Precision", "Recall", "F1"]}
        rows={rows.map((e) => {
          const m = e.metrics ?? {};
          const base = [
            <Badge key="s" tone={e.split === "HOLDOUT" ? "ok"
              : e.split === "TRAIN" ? "muted" : "info"}>
              {words(e.split)}
            </Badge>,
            <Sample key="n" n={e.sample} meaningful={e.sample >= 50} />,
          ];
          return regression
            ? [...base,
               <Cell key="mae" value={m.mae} sample={e.sample} />,
               <Cell key="rmse" value={m.rmse} sample={e.sample} />,
               <Cell key="r2" value={m.r2} sample={e.sample} />,
               <Cell key="rho" value={m.spearman} sample={e.sample} />]
            : [...base,
               <span key="p">{m.positives != null ? num(m.positives) : "—"}</span>,
               <span key="b" className="muted">{n3(m.base_rate)}</span>,
               <Cell key="auc" value={m.roc_auc} sample={e.sample} />,
               <Cell key="pr" value={m.pr_auc} sample={e.sample} />,
               <Cell key="pre" value={m.precision} sample={e.sample} />,
               <Cell key="rec" value={m.recall} sample={e.sample} />,
               <Cell key="f1" value={m.f1} sample={e.sample} />];
        })}
      />
      {/* The sentence that stops a good-looking number being misread. On an
          80% positive target, predicting yes for everything scores 0.80. */}
      {rows.map((e) => {
        const note = e.metrics?.read_accuracy_against
          ?? e.metrics?.read_r2_against;
        return note && e.split === "HOLDOUT" ? (
          <p key={e.split} className="col-note">{note}</p>
        ) : null;
      })}
      <p className="col-note">
        {rows[0]?.entity_split
          ? "Measured with entity isolation: no wallet or token appears in "
            + "both the training half and the holdout."
          : "Measured WITHOUT entity isolation — a wallet in training can "
            + "reappear in the holdout, so this may be recognition rather "
            + "than behaviour."}
      </p>
    </>
  );
}

export default function LearningModels() {
  const live = useLive<Doc>(`${API}/models`, { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Models</h1>
        <span className="sub">
          Baselines fitted against the learning dataset — and the ones that
          were refused, with the numbers that refused them.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => {
          const fitted = (d.rows ?? []).filter((r) => !r.refused_why);
          const refused = (d.rows ?? []).filter((r) => r.refused_why);
          return (
            <>
              <div className="gap-note">
                <b>Nothing here influences an alert.</b>{" "}
                {d.promotion_rule}
              </div>

              <Panel
                title="What each target asks"
                note="Several targets, never one combined score: a model that answers 'is this good' has been asked a question with no denominator."
              >
                <Table
                  dense
                  head={["Target", "Horizon", "Kind", "The question"]}
                  rows={Object.entries(d.targets ?? {}).map(([k, v]) => [
                    <b key="k">{k}</b>,
                    <span key="h">{v.horizon ?? "—"}</span>,
                    <span key="t" className="muted">{words(v.kind ?? "")}</span>,
                    <span key="a" className="col-note">{v.asks ?? "—"}</span>,
                  ])}
                  empty="No targets are defined."
                />
              </Panel>

              {refused.length > 0 && (
                <Panel
                  title="Refused for want of data"
                  note="The expected result while the dataset is young. A refusal is a finding, not an error."
                >
                  <Table
                    dense
                    head={["Target", "Kind", "Train", "Validation", "Holdout",
                           "Positives", "Why not"]}
                    rows={refused.map((r) => [
                      <b key="t">{r.target}</b>,
                      <span key="k" className="muted">{r.kind}</span>,
                      <span key="a">{num(r.train_n ?? 0)}</span>,
                      <span key="v">{num(r.validation_n ?? 0)}</span>,
                      <span key="h">{num(r.holdout_n ?? 0)}</span>,
                      <span key="p">{num(r.positive_n ?? 0)}</span>,
                      <span key="w" className="col-note">{r.refused_why}</span>,
                    ])}
                  />
                  <p className="col-note">
                    Minimums: {Object.entries(d.minimums ?? {})
                      .map(([k, v]) => `${k} ${v}`).join(", ")}. A target with
                    only one class is refused too — predicting the constant
                    scores perfectly and means nothing.
                  </p>
                </Panel>
              )}

              {fitted.map((r) => (
                <Panel
                  key={r.model_key}
                  title={`${r.target} · ${r.kind}`}
                  note={r.asks ?? undefined}
                  actions={<Badge tone={STATUS_TONE[r.status] ?? "muted"}
                                  title={(d.status_meaning ?? {})[r.status]}>
                    {words(r.status)}
                  </Badge>}
                >
                  <div className="stats">
                    <Stat label="Train" value={<span>{num(r.train_n ?? 0)}</span>} />
                    <Stat label="Validation"
                          value={<span>{num(r.validation_n ?? 0)}</span>} />
                    <Stat label="Holdout"
                          value={<span>{num(r.holdout_n ?? 0)}</span>} />
                    {/* Only for a classifier. A regression target has no
                        majority class, and a dash under "base rate" invites
                        the reading that one could not be computed. */}
                    {r.target_kind === "CLASSIFICATION" ? (
                      <Stat label="Base rate"
                            value={<span>{n3(r.base_rate)}</span>}
                            hint="what predicting the majority class scores" />
                    ) : (
                      <Stat label="Compared with"
                            value={<span>the mean</span>}
                            hint="R² of zero is what predicting the mean scores" />
                    )}
                  </div>
                  <Evaluations rows={r.evaluations ?? []}
                               kind={r.target_kind} />
                  <p className="col-note">
                    Split: {words(r.split_method)}. Dataset v
                    {r.dataset_version}, features v{r.feature_version}.
                  </p>
                </Panel>
              ))}

              {!fitted.length && !refused.length && (
                <p className="empty">
                  No model has been fitted or refused yet. The layer fits once
                  a day, and only when there is matured, split data to fit on.
                </p>
              )}

              <p className="col-note">{d.shadow_note}</p>
            </>
          );
        }}
      </Body>
    </>
  );
}

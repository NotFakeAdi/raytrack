// The promotion queue, the shadow comparison, and every act a person took.
//
// Two lists that look similar and mean different things, which is why they
// are separate panels with their own sentences:
//
//   ELIGIBLE  every automatic gate passes and NOBODY HAS ASKED. Computed on
//             demand, so a model that stops passing stops being listed.
//   PENDING   somebody asked for a review. Waiting is not approval, and it
//             expires back to VALIDATED rather than forward.
//
// The comparison panel puts shadow models beside each other for one target
// and declares no winner. Two models are comparable on a target, a horizon
// and a population or they are not comparable at all, and which of the
// comparable ones matters depends on what the reader intends to do with it.
//
// Two reads: `/learning/lab/promotions`, and `/learning/lab/candidates` for
// whichever target is selected.

import { Link } from "react-router-dom";

import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Freshly, Panel, Stat, Table, ago, num,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/learning";
const LAB = "/admin/learning/lab";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

const STATUS_TONE: Record<string, Tone> = {
  CANDIDATE: "muted", VALIDATING: "info", SHADOW: "info", VALIDATED: "ok",
  PROMOTION_PENDING: "warn", ACTIVE: "warn", RETIRED: "muted",
  REJECTED: "muted",
};

const ACTION_TONE: Record<string, Tone> = {
  REQUEST: "info", APPROVE: "warn", REJECT: "muted", RETIRE: "muted",
  ROLLBACK: "warn",
};

/** The fallback order, used only until the route answers.
 *
 *  This WAS the list: five target names copied into the page, which stops
 *  matching the day one is added or renamed -- and then the comparison
 *  picker quietly offers a target that no longer exists, or hides one that
 *  does. `learning.models.TARGETS` is the definition and the route serves
 *  it now. */
const TARGETS_FALLBACK = [
  "token_up_24h", "token_return_24h", "liquidity_survives_24h",
  "signal_corroborated_6h", "wallet_holds_24h",
] as const;

interface Row {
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

interface Act {
  action: string;
  model_key: string;
  operator: string;
  note: string | null;
  from_status: string | null;
  to_status: string | null;
  stage: string | null;
  gates_passed: number | null;
  gates_total: number | null;
  restored_key: string | null;
  created_at: number;
}

interface Doc {
  history: Act[];
  queue: Row[];
  eligible: Row[];
  actions: string[];
  /** Served by the route rather than copied into this file. */
  targets?: string[];
  promotion_enabled: boolean;
  promotion_pending: number;
  active_shadow: number;
  active_production: number;
  approvals: number;
  active_production_reachable: boolean;
  why: string;
}

interface CompareModel {
  model_key: string;
  status: string;
  stage: string | null;
  kind: string;
  version: number;
  horizon: string | null;
  population: string | null;
  dataset_id: number | null;
  dataset_members: number | null;
  train_n: number | null;
  base_rate: number | null;
  nansen_state: string | null;
  is_baseline: boolean;
  evaluations: Array<{ split: string; sample: number;
                       positives: number | null; split_method: string | null;
                       metrics: Record<string, unknown> | null }>;
  shadow: { predictions: number; matured: number };
}

interface CompareDoc {
  target: string;
  models: CompareModel[];
  count: number;
  compared_on: string[];
  why_no_winner: string;
}

function holdout(m: CompareModel, key: string): string {
  const row = m.evaluations.find((e) => e.split === "HOLDOUT:COMBINED");
  const v = row?.metrics?.[key];
  if (typeof v === "number") return v.toFixed(3);
  return "—";
}

function Comparison({ target }: { target: string }) {
  const live = useLive<CompareDoc>(
    `${API}/lab/candidates?target=${encodeURIComponent(target)}`,
    { interval: REFRESH.slow });
  return (
    <Body live={live} rows={4}>
      {(d) => (
        <Panel
          title={`Shadow models · ${d.target}`}
          note={`Compared on ${d.compared_on.join(", ")}. A model outside that group is not listed rather than listed with a caveat — a table showing two populations together is a table whose rows will be read as comparable.`}
        >
          <Table
            head={["Model", "Kind", "Population", "Rows", "Combined holdout",
                   "Base rate", "ROC-AUC", "F1", "Shadow", "Matured",
                   "Status"]}
            rows={d.models.map((m) => [
              <Link key="m" to={`${LAB}/model?key=${
                encodeURIComponent(m.model_key)}`}>{m.model_key}</Link>,
              <span key="k" className="muted">
                {m.kind}{m.is_baseline ? " · comparator" : ""}</span>,
              <span key="p" className="muted">{m.population ?? "—"}</span>,
              <span key="n">{num(m.dataset_members ?? 0)}</span>,
              <span key="h">{num(
                m.evaluations.find((e) => e.split === "HOLDOUT:COMBINED")
                  ?.sample ?? 0)}</span>,
              <span key="b">{m.base_rate === null ? "—"
                : m.base_rate.toFixed(3)}</span>,
              <span key="r">{holdout(m, "roc_auc")}</span>,
              <span key="f">{holdout(m, "f1")}</span>,
              <span key="s">{num(m.shadow.predictions)}</span>,
              <span key="t">{num(m.shadow.matured)}</span>,
              <Badge key="q" tone={STATUS_TONE[m.status] ?? "muted"}>
                {words(m.status)}{m.stage ? ` · ${words(m.stage)}` : ""}
              </Badge>,
            ])}
            empty="No shadow model exists for this target yet."
          />
          <p className="col-note"><b>No winner is declared.</b>{" "}
            {d.why_no_winner}</p>
        </Panel>
      )}
    </Body>
  );
}

export default function ModelPromotion() {
  const [target, setTarget] = useUrlState<string>("target", "token_up_24h");
  const live = useLive<Doc>(`${API}/lab/promotions`,
                            { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Promotion</h1>
        <span className="sub">
          What passes, what is waiting for a person, and what people did.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => (
          <>
            <div className="gap-note">
              <b>Promotion requires an explicit operator action.</b> No worker
              promotes, no route promotes silently, and no model promotes
              itself. {d.why}
            </div>

            <div className="stat-row">
              <Stat label="Waiting for a person"
                    value={num(d.promotion_pending)}
                    tone={d.promotion_pending ? "warn" : undefined} />
              <Stat label="Eligible, unasked" value={num(d.eligible.length)} />
              <Stat label="Active (shadow)" value={num(d.active_shadow)}
                    hint="changes no alert" />
              <Stat label="Active (production)"
                    value={num(d.active_production)}
                    hint="unreachable in this phase" />
              <Stat label="Approvals recorded" value={num(d.approvals)} />
              <Stat label="MODEL_PROMOTION"
                    value={d.promotion_enabled ? "on" : "off"}
                    tone={d.promotion_enabled ? "warn" : "ok"} />
            </div>

            <Panel
              title="Waiting for a person"
              note="Somebody asked. Waiting is not approval: PROMOTION_PENDING expires back to VALIDATED rather than forward, because a queue that ages into an approval is a queue nobody has to read."
            >
              <Table
                dense
                head={["Model", "Target", "Population", "Rows", "Status", ""]}
                rows={d.queue.map((r) => [
                  <Link key="m" to={`${LAB}/model?key=${
                    encodeURIComponent(r.model_key)}`}>{r.model_key}</Link>,
                  <span key="t">{r.target}</span>,
                  <span key="p" className="muted">{r.population ?? "—"}</span>,
                  <span key="n">{num(r.member_n ?? 0)}</span>,
                  <Badge key="s" tone={STATUS_TONE[r.status] ?? "muted"}>
                    {words(r.status)}</Badge>,
                  <Link key="r" className="ghost tiny"
                        to={`${LAB}/model?key=${
                          encodeURIComponent(r.model_key)}`}>Review</Link>,
                ])}
                empty="Nobody has asked for a review."
              />
            </Panel>

            <Panel
              title="Eligible, and nobody has asked"
              note="Every automatic gate passes. Computed on demand rather than stored, so a model that stops passing — because its dataset stopped hashing, say — stops being listed the moment it stops."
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
                  <Link key="r" className="ghost tiny"
                        to={`${LAB}/model?key=${
                          encodeURIComponent(r.model_key)}`}>Review</Link>,
                ])}
                empty="No candidate passes every gate. That is the usual state while the dataset is young, and it is a result rather than a failure."
              />
            </Panel>

            <Panel title="Compare shadow models"
                   actions={
                     <select value={target}
                             onChange={(e) => setTarget(e.target.value)}>
                       {(d.targets ?? TARGETS_FALLBACK).map((t) => (
                         <option key={t} value={t}>{t}</option>
                       ))}
                     </select>
                   }>
              <Comparison target={target} />
            </Panel>

            <Panel
              title="What people did"
              note="Append-only, with the gate report copied onto each row as it stood at the moment of the action. Joining would mean the record of what somebody approved changed every time the data underneath it did."
            >
              <Table
                head={["Action", "Model", "Operator", "From", "To", "Stage",
                       "Gates", "Note", "When"]}
                rows={d.history.map((p) => [
                  <Badge key="a" tone={ACTION_TONE[p.action] ?? "muted"}>
                    {words(p.action)}</Badge>,
                  <Link key="m" to={`${LAB}/model?key=${
                    encodeURIComponent(p.model_key)}`}>{p.model_key}</Link>,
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
                empty="Nobody has acted on a model. Nothing acts on one by itself."
              />
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}

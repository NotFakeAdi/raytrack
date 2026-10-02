// Dataset versions: what was frozen, what was left out, and the proof.
//
// The column that matters most is "Looked at" beside "Kept". A dataset that
// reports only its survivors is a dataset whose coverage nobody can question,
// and every figure this layer prints depends on being able to read "we have
// 240 examples" against "out of how many".
//
// The second thing this page exists for is the PROOF. `verify` recomputes the
// row hash from the member table: a dataset that has stopped hashing to its
// own rows cannot reproduce anything fitted from it, and that has to be
// visible rather than discovered later.
//
// Two reads: `/learning/datasets`, and `/learning/dataset` when one is open.

import { Link } from "react-router-dom";

import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Action, Badge, Body, Freshly, Metric, Panel, Stat, Table, ago, num, stamp,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/learning";
const LAB = "/admin/learning/lab";

interface DatasetRow {
  id: number;
  dataset_key: string;
  target: string;
  horizon: string | null;
  population: string;
  feature_schema_version: number;
  dataset_version: number;
  outcome_contract_version: number;
  split_method: string;
  world: string;
  training_cutoff: number;
  candidate_n: number;
  eligible_n: number;
  excluded_n: number;
  member_n: number;
  positives_n: number | null;
  negatives_n: number | null;
  entities_n: number | null;
  train_n: number | null;
  validation_n: number | null;
  holdout_n: number | null;
  purged_n: number | null;
  time_train_n: number | null;
  time_validation_n: number | null;
  time_holdout_n: number | null;
  entity_train_n: number | null;
  entity_validation_n: number | null;
  entity_holdout_n: number | null;
  entities_both_sides: number | null;
  exclusions: Record<string, number> | null;
  coverage: Record<string, { total: number; available_pct: number | null;
                             by_state: Record<string, number> }> | null;
  definition: Record<string, unknown> | null;
  rows_hash: string;
  nansen_state: string | null;
  readiness: string;
  not_ready_why: string[] | null;
  leakage_findings: Array<{ finding: string; count: number;
                            why: string }> | null;
  created_at: number;
}

interface ListDoc {
  datasets: DatasetRow[];
  populations: Record<string, string>;
  targets: string[];
  versions: { feature_schema: number; dataset: number;
              outcome_contract: number };
}

interface DetailDoc {
  dataset: DatasetRow;
  verification: {
    reproducible: boolean; rows_match: boolean; definition_match: boolean;
    members_now: number; members_frozen: number; why: string;
  };
  models: Array<{ model_key: string; kind: string; status: string;
                  stage: string | null; train_n: number | null;
                  holdout_n: number | null; created_at: number }>;
  sample: Array<{ example_id: number; chain: string; entity_id: string;
                  reference_ts: number; outcome_value: number | null;
                  label: number | null; split_combined: string | null;
                  split_time: string | null; split_entity: string | null }>;
  eligibility: Record<string, string>;
}

function Detail({ id, onGone }: { id: number; onGone: () => void }) {
  const live = useLive<DetailDoc>(`${API}/dataset?dataset_id=${id}`,
                                  { interval: REFRESH.fixed });
  return (
    <Body live={live} rows={6}>
      {(d) => {
        const ds = d.dataset;
        const v = d.verification;
        return (
          <>
            <Panel
              title={`Dataset ${ds.id} · ${ds.target} · ${ds.population}`}
              note={`Frozen ${stamp(ds.created_at)}. The definition hash is its identity: change any part of it and you get a different dataset, not a reinterpretation of this one.`}
              actions={
                <>
                  <Badge tone={v.reproducible ? "ok" : "bad"}
                         title={v.why}>
                    {v.reproducible ? "reproducible" : "NOT reproducible"}
                  </Badge>{" "}
                  <button className="ghost tiny" onClick={onGone}>Close</button>
                </>
              }
            >
              <div className="stat-row">
                <Stat label="Looked at" value={num(ds.candidate_n)} />
                <Stat label="Eligible at T0" value={num(ds.eligible_n)} />
                <Stat label="Frozen in" value={num(ds.member_n)} />
                <Stat label="Left out" value={num(ds.excluded_n)} />
                <Stat label="Positives"
                      value={ds.positives_n === null ? "—"
                        : num(ds.positives_n)} />
                <Stat label="Entities"
                      value={ds.entities_n === null ? "—"
                        : num(ds.entities_n)} />
              </div>

              <Table
                dense
                head={["", "Train", "Validation", "Holdout", "Purged"]}
                rows={[
                  [<b key="a">COMBINED</b>, <span key="b">{num(ds.train_n ?? 0)}</span>,
                   <span key="c">{num(ds.validation_n ?? 0)}</span>,
                   <span key="d">{num(ds.holdout_n ?? 0)}</span>,
                   <span key="e">{num(ds.purged_n ?? 0)}</span>],
                  // THE REAL FIGURES. `time_train_n`, `time_validation_n`,
                  // `entity_train_n` and `entity_validation_n` are columns on
                  // `learning_datasets`, written when the wall is built and
                  // returned by this very route -- and these four cells were
                  // hard-coded em-dashes. A dash here means "not measured",
                  // and the number was sitting in the payload the row came
                  // from.
                  [<b key="a">TIME</b>,
                   <Metric key="b" value={ds.time_train_n ?? null} />,
                   <Metric key="c" value={ds.time_validation_n ?? null} />,
                   <span key="d">{num(ds.time_holdout_n ?? 0)}</span>,
                   <span key="e" className="muted">none</span>],
                  [<b key="a">ENTITY</b>,
                   <Metric key="b" value={ds.entity_train_n ?? null} />,
                   <Metric key="c" value={ds.entity_validation_n ?? null} />,
                   <span key="d">{num(ds.entity_holdout_n ?? 0)}</span>,
                   <span key="e" className="muted">none</span>],
                ]}
              />
              <p className="col-note">
                All three walls are frozen with the dataset, because a
                candidate has to pass TIME, ENTITY and COMBINED — and
                deriving two of them later, from a population that has grown
                since, would be measuring a different dataset each time.
                COMBINED is a PURGE: an example is kept only where its entity
                bucket and its date agree, which costs roughly half the rows
                and is the price of a holdout that is evidence.{" "}
                <b>{num(ds.entities_both_sides ?? 0)}</b> entities appear on
                both sides of the wall.
              </p>
            </Panel>

            {(ds.leakage_findings ?? []).length > 0 && (
              <Panel title="Point-in-time findings"
                     note="A leak means the rows are not what they claim to be, so the gate refuses this dataset however healthy its counts look.">
                <Table
                  dense
                  head={["Finding", "Rows", "What it means"]}
                  rows={(ds.leakage_findings ?? []).map((f) => [
                    <b key="f">{words(f.finding)}</b>,
                    <span key="c">{num(f.count)}</span>,
                    <span key="w" className="col-note">{f.why}</span>,
                  ])}
                />
              </Panel>
            )}

            <Panel title="What was left out"
                   note="Every row that was looked at and not kept, with the reason. An eligible count on its own is a survivor count.">
              <Table
                dense
                head={["Reason", "Rows", "What it means"]}
                rows={Object.entries(ds.exclusions ?? {}).map(([k, n]) => [
                  <b key="k">{words(k)}</b>,
                  <span key="n">{num(n)}</span>,
                  <span key="w" className="col-note">
                    {d.eligibility[k] ?? "—"}</span>,
                ])}
                empty="Nothing was excluded."
              />
            </Panel>

            <Panel title="Feature coverage"
                   note="A model fitted where a whole family was UNKNOWN has learned the shape of a coverage gap.">
              <Table
                dense
                head={["Family", "Rows", "Available", "States"]}
                rows={Object.entries(ds.coverage ?? {}).map(([fam, v2]) => [
                  <b key="f">{fam}</b>,
                  <span key="t">{num(v2.total)}</span>,
                  // NOT `pct`: that helper SIGNS its input because it is
                  // for deltas, so a family that was 100% available
                  // rendered as "+1.0%" -- which reads as a tiny increase
                  // rather than complete coverage. A share is a share.
                  <span key="a">{v2.available_pct === null ? "—"
                    : `${v2.available_pct.toFixed(1)}%`}</span>,
                  <span key="s" className="muted">
                    {Object.entries(v2.by_state ?? {})
                      .map(([k, n]) => `${k} ${n}`).join(" · ") || "—"}</span>,
                ])}
                empty="No feature family was recorded for these members."
              />
              <p className="col-note">
                Outside evidence: <b>{words(ds.nansen_state ?? "—")}</b>. Two
                datasets built under different outside-evidence states are not
                the same experiment and are not pooled.
              </p>
            </Panel>

            <Panel title="Models fitted from it"
                   actions={
                     <Action label="Train a candidate"
                             path={`${API}/lab/train?dataset_id=${ds.id}`}
                             body={{}} onDone={live.reload} />
                   }>
              <Table
                dense
                head={["Model", "Kind", "Train", "Holdout", "Status",
                       "Fitted"]}
                rows={d.models.map((m) => [
                  <Link key="m" to={`${LAB}/model?key=${
                    encodeURIComponent(m.model_key)}`}>{m.model_key}</Link>,
                  <span key="k" className="muted">{m.kind}</span>,
                  <span key="t">{num(m.train_n ?? 0)}</span>,
                  <span key="h">{num(m.holdout_n ?? 0)}</span>,
                  <Badge key="s" tone={m.status === "ACTIVE" ? "warn" : "info"}>
                    {words(m.status)}{m.stage ? ` · ${words(m.stage)}` : ""}
                  </Badge>,
                  <span key="a" className="muted">{ago(m.created_at)}</span>,
                ])}
                empty="Nothing has been fitted from this dataset."
              />
            </Panel>

            <Panel title="The definition"
                   note="What decides which rows are in. It contains no clock reading: if it did, every build would produce a new dataset and the same definition would never return the same one.">
              <Table
                dense
                head={["Field", "Value"]}
                rows={Object.entries(ds.definition ?? {}).map(([k, v2]) => [
                  <b key="k">{k}</b>,
                  <span key="v">{String(v2)}</span>,
                ])}
              />
              <p className="col-note">
                rows_hash <code>{ds.rows_hash.slice(0, 16)}…</code> over{" "}
                {num(v.members_frozen)} frozen members;{" "}
                {num(v.members_now)} are there now. {v.why}
              </p>
            </Panel>

            <Panel title="A sample of the members"
                   note="Forty rows, to see what a member looks like. The splits are the frozen ones.">
              <Table
                dense
                head={["Example", "Entity", "At", "Outcome", "Label",
                       "TIME", "ENTITY", "COMBINED"]}
                rows={d.sample.map((m) => [
                  <span key="i">{m.example_id}</span>,
                  <span key="e" className="mono">
                    {m.entity_id.slice(0, 10)}…</span>,
                  <span key="t" className="muted">{stamp(m.reference_ts)}</span>,
                  <span key="o">{m.outcome_value === null ? "—"
                    : m.outcome_value.toFixed(2)}</span>,
                  <span key="l">{m.label === null ? "—" : m.label}</span>,
                  <span key="a" className="muted">{m.split_time ?? "—"}</span>,
                  <span key="b" className="muted">{m.split_entity ?? "—"}</span>,
                  <span key="c" className="muted">
                    {m.split_combined ?? "—"}</span>,
                ])}
                empty="This dataset has no members."
              />
            </Panel>
          </>
        );
      }}
    </Body>
  );
}

export default function ModelDatasets() {
  const [open, setOpen] = useUrlState<string>("dataset", "");
  const live = useLive<ListDoc>(`${API}/datasets`,
                                { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Dataset Versions</h1>
        <span className="sub">
          Frozen populations. The rows are a table, not a query.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => (
          <>
            <div className="gap-note">
              Three version integers and they are not the same thing. Feature
              schema <b>{d.versions.feature_schema}</b> moves when a feature's
              MEANING changes; dataset <b>{d.versions.dataset}</b> when the
              population or eligibility rules do; outcome contract{" "}
              <b>{d.versions.outcome_contract}</b> when what an outcome means
              does. A reader given one of them will assume the other two.
            </div>

            <Panel
              title="Build a dataset version"
              note="Idempotent by definition hash: asking twice returns the same dataset rather than building a second one. Nothing builds one by itself."
            >
              <div className="row-actions">
                {d.targets.map((t) => (
                  <Action key={t} label={`${t} · EVENT`}
                          path={`${API}/lab/build-dataset?target=${t}&population=EVENT`}
                          body={{}} onDone={live.reload} />
                ))}
              </div>
              <p className="col-note">
                Populations are never mixed:{" "}
                {Object.entries(d.populations)
                  .map(([k, v]) => `${k} — ${v}`).join(" · ")}
              </p>
            </Panel>

            <Panel title="Every version">
              <Table
                head={["Target", "Population", "Looked at", "Kept", "Left out",
                       "Positives", "Split", "State", "Built", ""]}
                rows={d.datasets.map((r) => [
                  <b key="t">{r.target}</b>,
                  <span key="p" className="muted"
                        title={d.populations[r.population]}>
                    {r.population}</span>,
                  <span key="c">{num(r.candidate_n)}</span>,
                  <span key="m">{num(r.member_n)}</span>,
                  <span key="x">{num(r.excluded_n)}</span>,
                  <span key="q">{r.positives_n === null ? "—"
                    : num(r.positives_n)}</span>,
                  <span key="s" className="muted">{r.split_method}</span>,
                  <Badge key="r" tone={r.readiness === "READY" ? "ok" : "muted"}
                         title={(r.not_ready_why ?? []).join("; ")}>
                    {words(r.readiness)}</Badge>,
                  <span key="a" className="muted">{ago(r.created_at)}</span>,
                  <button key="o" className="ghost tiny"
                          onClick={() => setOpen(String(r.id))}>Open</button>,
                ])}
                empty="No dataset version exists yet."
              />
            </Panel>

            {open && <Detail id={Number(open)} onGone={() => setOpen("")} />}
          </>
        )}
      </Body>
    </>
  );
}

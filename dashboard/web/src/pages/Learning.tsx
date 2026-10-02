// What the bot has assembled to learn FROM — and how much of it is usable.
//
// This is not a results page and must never read like one. Every figure here
// counts records: moments the bot observed, features it could reconstruct for
// those moments, and outcomes that have actually matured since. A page full
// of healthy numbers means the raw material is sound, not that anything has
// been learned from it.
//
// The one claim that matters most is the one the server puts on every
// document: no model in this layer influences an alert, and there is no
// ACTIVE state for one to be put into. It is printed rather than paraphrased.
//
// ONE read. `/learning/overview` is a single document the server composes —
// `.claude/rules/dashboard.md`: six panels with six live readers is six
// clocks on one page.

import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Freshly, Metric, Panel, Stat, Table, ago, num,
} from "../lib/ui";
import { DataFlag, words, type Counts } from "./AutonomousCommon";

const API = "/learning";
const PAGES = "/admin/learning";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// ELIGIBLE is the only word that means "usable". Everything else is a reason,
// and none of them is a bad result — an excluded exchange did not lose money
// and an immature horizon has not failed. They are deliberately quiet so an
// operator does not go hunting a fault that is the arithmetic working.
const ELIGIBILITY_TONE: Record<string, Tone> = {
  ELIGIBLE: "ok",
  NOT_MATURE: "info",
  INSUFFICIENT_HISTORY: "muted",
  INSUFFICIENT_OUTCOME: "muted",
  DATA_CONFLICT: "warn",
  UNAVAILABLE: "muted",
  EXCLUDED_SERVICE: "muted",
  EXCLUDED_BOT: "muted",
  EXCLUDED_INFRA: "muted",
  DUPLICATE: "muted",
  INVALID_REFERENCE: "warn",
};

const MATURITY_TONE: Record<string, Tone> = {
  MATURE: "ok",
  NOT_MATURE: "info",
  PARTIAL: "warn",
  UNAVAILABLE: "muted",
  NOT_COMPUTED: "muted",
};

const STATE_TONE: Record<string, Tone> = {
  AVAILABLE: "ok",
  PARTIAL: "warn",
  INSUFFICIENT: "muted",
  UNKNOWN: "muted",
  UNAVAILABLE: "muted",
};

// ---------------------------------------------------------------- shapes --

interface Knowledge {
  trades: number | null;
  usable_in_knowledge_world: number | null;
  invisible: number | null;
  why: string;
}

interface Dataset {
  dataset_version: number;
  feature_version: number;
  examples: number | null;
  by_eligibility: Counts | null;
  by_split: Counts | null;
  by_origin: Counts | null;
  by_data_state: Counts | null;
  eligible: number | null;
  excluded: number | null;
  waiting: number | null;
  eligibility_meaning: Record<string, string> | null;
  populations: string;
  knowledge_world_coverage: Knowledge | null;
  state: string;
}

interface Maturity {
  horizons: string[];
  by_horizon: Record<string, Counts> | null;
  states: string[];
  meaning: Record<string, string> | null;
  measured_without_a_provider_call: string;
  total: number | null;
}

interface FamilyCoverage {
  by_state: Counts;
  coverage: number | null;
  avg_sample: number | null;
}

interface Models {
  models: Counts | null;
  active: number;
  no_active_state: string;
  promotion_rule: string;
  predictions: Counts | null;
  targets: Record<string, string> | null;
  state: string;
}

interface Doc {
  ok: boolean;
  enabled: boolean;
  why_off: string | null;
  note: string;
  shadow_note: string;
  dataset: Dataset | null;
  maturity: Maturity | null;
  models: Models | null;
  /** THE WORKER THAT BUILDS EVERYTHING ELSE ON THIS PAGE. The route has
   *  composed this -- about sixteen queries a poll -- and the page
   *  declared the field and rendered nothing, so an operator looking at
   *  "what the learning layer has built" could not tell a layer that has
   *  built all it can from one whose worker stopped a week ago. Both
   *  look like a page of unchanging counts. */
  worker: {
    enabled?: boolean;
    passes?: number; last_pass_ts?: number | null;
    last_pass_ms?: number | null; errors?: number;
    last_error?: string | null;
  } | null;
  feature_coverage: { families: Record<string, FamilyCoverage>; why: string }
    | null;
  data_state_meaning: Record<string, string> | null;
  eligibility_meaning: Record<string, string> | null;
  data_state: string;
}

// --------------------------------------------------------------- helpers --

function share(part: number | null | undefined,
               whole: number | null | undefined): number | null {
  if (part == null || whole == null || whole <= 0) return null;
  return part / whole;
}

const asPct = (v: number) => `${(v * 100).toFixed(1)}%`;

/** A count and the share it represents. Neither alone says enough. */
function WithShare({ n, of }: { n: number | null; of: number | null }) {
  const s = share(n, of);
  return (
    <span>
      <Metric value={n} missing="unavailable" />
      {s != null && <span className="muted"> · {asPct(s)}</span>}
    </span>
  );
}

// ------------------------------------------------------------------ page --

/** What each example ORIGIN is, in its own words.
 *
 *  Everything that was not "alert" rendered as "From everything observed",
 *  which is the description of the EVENT population and not of a holder
 *  scan -- and a third origin would have inherited the same wrong
 *  sentence. Keyed, with a fallback that names the origin rather than
 *  guessing at it. */
const ORIGIN_LABEL: Record<string, string> = {
  alert: "From alerts sent",
  scan: "From holder scans",
  event: "From everything observed",
};
const ORIGIN_HINT: Record<string, string> = {
  alert: "cards the bot actually sent",
  scan: "wallets a /scan read, whether or not anything was sent",
  event: "including what it decided not to send",
};

export default function Learning() {
  const live = useLive<Doc>(`${API}/overview`, { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Learning Data</h1>
        <span className="sub">
          What the bot has assembled to learn from, and how much of it has
          matured enough to be usable.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(d) => {
          const ds = d.dataset;
          const counted = ds?.examples ?? null;
          const know = ds?.knowledge_world_coverage ?? null;
          const invisible = know?.invisible ?? null;

          return (
            <>
              {d.enabled === false && (
                <div className="gap-note">
                  <b>The learning layer is switched off.</b>{" "}
                  {d.why_off ?? "No new example is being built."} Everything
                  below is what was recorded before it stopped — real, and not
                  moving.
                </div>
              )}

              {d.data_state !== "AVAILABLE" && (
                <div className="gap-note">
                  <b>This document is not a fresh computation.</b> The layer
                  reported <DataFlag state={d.data_state} /> for it, so a
                  figure below may be unread rather than zero.
                </div>
              )}

              <div className="gap-note">
                <b>Nothing on this page is a prediction or a result.</b> These
                are counts of records: moments the bot observed, what it could
                reconstruct about each one, and what happened afterwards.{" "}
                {d.models?.no_active_state}
              </div>

              {/* One line, not a panel: this page is about what was
                  built, and the builder's state is context for all of it
                  rather than another section. UNKNOWN rather than
                  inferred -- a worker that has never passed and one that
                  cannot be read are different sentences. */}
              <div className="ops-row">
                <b>Learning worker</b>
                <span className="spacer" />
                {d.worker?.enabled === false ? (
                  <span className="muted">
                    off — nothing on this page is being added to
                  </span>
                ) : d.worker?.last_pass_ts ? (
                  <span>
                    last pass {ago(d.worker.last_pass_ts)}
                    {d.worker.last_pass_ms != null
                      ? `, ${num(d.worker.last_pass_ms)}ms` : ""}
                    {d.worker.passes != null
                      ? ` · ${num(d.worker.passes)} passes` : ""}
                    {d.worker.errors
                      ? <em className="bad"> · {num(d.worker.errors)} errors
                          {d.worker.last_error
                            ? `: ${d.worker.last_error}` : ""}</em>
                      : null}
                  </span>
                ) : (
                  <span className="muted">
                    not reporting a pass — so these counts are as old as the
                    last one that ran
                  </span>
                )}
              </div>

              <Panel
                title="The dataset"
                note="An example is one moment: an identity, the features that were true then, and what happened after."
                actions={<Link to={`${PAGES}/quality`}>Point-in-time quality →</Link>}
              >
                <div className="stats">
                  <Stat
                    label="Examples"
                    big
                    value={<Metric value={counted} missing="unavailable" />}
                    hint="moments recorded"
                  />
                  <Stat
                    label="Usable"
                    big
                    tone={ds?.eligible ? "ok" : undefined}
                    value={<WithShare n={ds?.eligible ?? null} of={counted} />}
                    hint="describable at the time, and matured since"
                  />
                  <Stat
                    label="Still waiting"
                    value={<WithShare n={ds?.waiting ?? null} of={counted} />}
                    hint="the horizons have not elapsed — not a failure"
                  />
                  <Stat
                    label="Excluded"
                    value={<WithShare n={ds?.excluded ?? null} of={counted} />}
                    hint="services and infrastructure, which are not traders"
                  />
                </div>

                <Table
                  dense
                  head={["Why", "Examples", "Share", "What it means"]}
                  rows={Object.entries(ds?.by_eligibility ?? {})
                    .sort((a, b) => b[1] - a[1])
                    .map(([k, n]) => [
                      <Badge key="k" tone={ELIGIBILITY_TONE[k] ?? "muted"}>
                        {words(k)}
                      </Badge>,
                      <span key="n">{num(n)}</span>,
                      <span key="s" className="muted">
                        {share(n, counted) != null
                          ? asPct(share(n, counted)!) : "—"}
                      </span>,
                      <span key="w" className="col-note">
                        {(d.eligibility_meaning ?? {})[k] ?? "—"}
                      </span>,
                    ])}
                  empty="No example has been built yet."
                />
                <p className="col-note">
                  None of these is an outcome. An excluded exchange did not
                  lose money, and a horizon that has not elapsed has not
                  failed.
                </p>
              </Panel>

              {invisible != null && invisible > 0 && (
                <Panel
                  title="What a live model could actually have read"
                  note="A feature bounded on observation time can only see a trade that has one."
                >
                  <div className="stats">
                    <Stat
                      label="Trades on record"
                      value={<Metric value={know?.trades ?? null}
                                     missing="unavailable" />}
                    />
                    <Stat
                      label="Carry an observation time"
                      tone={share(know?.usable_in_knowledge_world ?? null,
                                  know?.trades ?? null)! > 0.5 ? "ok" : "warn"}
                      value={<WithShare
                        n={know?.usable_in_knowledge_world ?? null}
                        of={know?.trades ?? null} />}
                      hint="usable for a point-in-time feature"
                    />
                    <Stat
                      label="Invisible"
                      value={<WithShare n={invisible}
                                        of={know?.trades ?? null} />}
                      hint="written before the column existed"
                    />
                  </div>
                  <p className="lead-line">
                    <b>{num(invisible)} trades cannot be placed in time.</b>{" "}
                    They are excluded from every feature rather than dated
                    from when the chain produced them — the bot did not know
                    them then, and pretending otherwise is the exact leak this
                    whole layer is built to prevent. It fills in going
                    forward, and never backwards.
                  </p>
                  <p className="col-note">{know?.why}</p>
                </Panel>
              )}

              <Panel
                title="Results, by how long the clock has run"
                note="A horizon that has not elapsed has no result — not a flat one, and not a bad one."
              >
                <Table
                  head={["Horizon", ...((d.maturity?.states ?? []).map(
                    (s) => <span key={s} title={
                      (d.maturity?.meaning ?? {})[s]}>{words(s)}</span>))]}
                  rows={(d.maturity?.horizons ?? []).map((h) => {
                    const row = (d.maturity?.by_horizon ?? {})[h] ?? {};
                    return [
                      <b key="h">{h}</b>,
                      ...((d.maturity?.states ?? []).map((s) => (
                        <span key={s} className={row[s] ? "" : "muted"}>
                          {row[s] ? num(row[s]) : "—"}
                        </span>
                      ))),
                    ];
                  })}
                  empty="Nothing has been measured yet."
                />
                <p className="col-note">
                  {d.maturity?.measured_without_a_provider_call}
                </p>
              </Panel>

              <Panel
                title="What could be reconstructed, family by family"
                note="A family's state is per example: one token can have complete market history and an unknown deployer."
              >
                <Table
                  dense
                  head={["Family", "Available", "Partial", "Unknown",
                         "Unavailable", "Avg sample"]}
                  rows={Object.entries(d.feature_coverage?.families ?? {})
                    .map(([fam, f]) => [
                      <b key="f">{words(fam)}</b>,
                      ...(["AVAILABLE", "PARTIAL", "UNKNOWN", "UNAVAILABLE"]
                        .map((s) => (
                          <span key={s}
                                className={f.by_state[s] ? "" : "muted"}>
                            {f.by_state[s] ? num(f.by_state[s]) : "—"}
                          </span>
                        ))),
                      <span key="n" className="muted">
                        {f.avg_sample != null
                          ? num(Math.round(f.avg_sample)) : "—"}
                      </span>,
                    ])}
                  empty="No features have been built."
                />
                <p className="col-note">{d.feature_coverage?.why}</p>
              </Panel>

              <Panel
                title="Models"
                note="Fitted against the dataset above, and read by nothing."
                actions={<Link to={`${PAGES}/models`}>All models →</Link>}
              >
                <div className="stats">
                  <Stat
                    label="Influencing an alert"
                    big
                    value={<span>0</span>}
                    hint="there is no state that would allow it"
                  />
                  {Object.entries(d.models?.models ?? {}).map(([k, n]) => (
                    <Stat key={k} label={words(k)}
                          value={<span>{num(n)}</span>} />
                  ))}
                </div>
                <p className="col-note">{d.models?.promotion_rule}</p>
              </Panel>

              <div className="stats">
                {Object.entries(d.dataset?.by_origin ?? {}).map(([k, n]) => (
                  <Stat
                    key={k}
                    // NAMED FOR WHAT IT IS. `by_origin` has two values,
                    // `alert` and `scan`, and everything that was not
                    // "alert" was labelled "From everything observed" --
                    // which is the description of the EVENT population,
                    // not of a holder scan. A third origin would have
                    // inherited the same wrong sentence.
                    label={ORIGIN_LABEL[k] ?? `From ${k}`}
                    value={<span>{num(n)}</span>}
                    hint={ORIGIN_HINT[k] ?? "recorded by this origin"}
                  />
                ))}
                {Object.entries(d.dataset?.by_data_state ?? {}).map(([k, n]) => (
                  <Stat key={k}
                        label={<Badge tone={STATE_TONE[k] ?? "muted"}>
                          {words(k)}</Badge>}
                        value={<span>{num(n)}</span>}
                        hint={(d.data_state_meaning ?? {})[k]} />
                ))}
              </div>
              <p className="col-note">{d.dataset?.populations}</p>
              <p className="col-note">{d.shadow_note}</p>
              <p className="col-note">
                Dataset version {d.dataset?.dataset_version}, feature schema{" "}
                {d.dataset?.feature_version}. Examples built under different
                versions are never pooled.
              </p>
            </>
          );
        }}
      </Body>
    </>
  );
}

export { MATURITY_TONE };

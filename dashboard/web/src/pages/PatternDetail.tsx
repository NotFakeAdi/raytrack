// One mined pattern, with the case against it on the same screen.
//
// The list says a pattern exists; this page is where somebody decides whether
// to believe it. That is a different job, and it is the reason every number
// here arrives beside the count it was computed from: a rate of 67% over six
// observations and the same rate over six hundred are not the same finding,
// and rendered alike they read as one. `sample`, `holdout_sample` and the
// quality band travel with every rate and every lift on this page for that
// reason, not as decoration.
//
// Three things this page must never say:
//
//   1. That a pattern predicts anything. It is a measured association over
//      observations that have already happened, and the document carries its
//      own sentence saying so (`shadow_note`) -- surfaced at the top, before
//      the first figure, because this is the page most likely to be misread
//      as a signal to act on.
//   2. That the baseline is the market. It is not: `baseline_is` says what it
//      actually is -- other alerts in the same window -- and a lift printed
//      without it invites the reader to supply the wrong comparison.
//   3. That an unmeasured outcome is a zero. NOT_COMPUTED means nothing has
//      run over the observation yet; rendering it as 0% would turn a queue
//      into a record of failure.
//
// ONE read. Everything below comes from `/patterns/detail`, because a second
// `useLive` is a second clock (`.claude/rules/dashboard.md`).

import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Chain, Copy, Field, Freshly, Metric, Panel, Sample, Stat,
  Table, ago, num, pct, stamp,
} from "../lib/ui";
import { DataFlag, SubjectCell, words } from "./AutonomousCommon";

/** The patterns router, under the prefix `lib/api.ts` already adds. NOT the
 *  autonomous one: the two layers are removable independently. */
const API = "/patterns";
const PAGES = "/admin/patterns";

// ----------------------------------------------------------------- shapes --
//
// Every field below is one the router actually sends (`dashboard/patterns_api
// .py`, `_shape`). A field name invented here renders as a dash, which is
// indistinguishable from the dash convention telling the truth -- the bug
// that cost the previous phase four integrations.

interface PatternRow {
  pattern_key: string;
  version: number;
  family: string;
  entity_type: string;
  chain: string | null;
  name: string;
  description: string;
  predicates: string[];
  status: string;
  quality: string;
  first_seen: number | null;
  last_seen: number | null;
  observations: number | null;
  sample: number | null;
  positive: number | null;
  negative: number | null;
  pattern_rate: number | null;
  baseline_rate: number | null;
  lift: number | null;
  coverage: number | null;
  median_outcome: number | null;
  baseline_median: number | null;
  horizon: string | null;
  holdout_sample: number | null;
  holdout_rate: number | null;
  population: number | null;
  valid_from: number | null;
  valid_to: number | null;
  change_why: string | null;
  status_why: string | null;
  created_at: number | null;
  updated_at: number | null;
  /** What the rates are measured AGAINST, in words. Printed, never assumed. */
  baseline_is: string;
  /** The percentage bar an outcome has to reach to count as positive. */
  positive_at: number | null;
}

interface Example {
  id: number;
  observation_key: string;
  pattern_key: string;
  chain: string;
  entity_type: string;
  entity_id: string;
  as_of: number | null;
  split: string;
  /** Whatever the miner recorded. Not read here; the row's own columns are. */
  features: Record<string, unknown>;
  outcome_pct: number | null;
  outcome_basis: string | null;
  outcome_horizon: string | null;
  outcome_at: number | null;
  outcome_state: string;
  alert_id: number | null;
  created_at: number | null;
}

interface Detail {
  ok: boolean;
  enabled: boolean;
  why_off: string | null;
  note: string;
  /**
   * The disclaimer every patterns document carries.
   *
   * `shadow_note` is the name the router settled on after the overview's
   * shadow COUNT, sent under `shadow`, silently overwrote the sentence and
   * took the disclaimer off the page most likely to need it. Both names are
   * read and only a string is used, so a build still serving the older
   * spelling still puts the sentence on screen.
   */
  shadow_note?: string | null;
  shadow?: string | number | null;
  pattern: PatternRow;
  versions: PatternRow[];
  examples: Example[];
  observations: number;
  graded: number;
  ungraded: number;
  splits: { discovery: number; holdout: number };
  split_note: string;
  data_state: string;
}

// ------------------------------------------------------------------ words --

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// Only ACTIVE is green. VALIDATED held up on the holdout and is still switched
// off -- painting it like ACTIVE would suggest something is reading it, and
// nothing is until an operator says so.
const STATUS_TONE: Record<string, Tone> = {
  DISCOVERED: "muted",
  CANDIDATE: "info",
  VALIDATING: "info",
  VALIDATED: "info",
  ACTIVE: "ok",
  DEGRADED: "warn",
  RETIRED: "muted",
};

// LOW and INSUFFICIENT are deliberately NOT warnings. Most mined correlations
// are coincidence and the bands are hard to reach on purpose; colouring the
// common, correct answer amber sends an operator hunting a fault.
const QUALITY_TONE: Record<string, Tone> = {
  HIGH: "ok",
  MEDIUM: "info",
  LOW: "muted",
  INSUFFICIENT: "muted",
};

/** A share of one, as a percentage. Rates here are fractions, not percents. */
const share = (v: number): string => `${(v * 100).toFixed(1)}%`;

/** A lift is a multiple of the baseline, and reads as one. */
const times = (v: number): string => `${v.toFixed(2)}×`;

function Status({ status, why }: { status: string; why?: string | null }) {
  const s = (status ?? "").toUpperCase();
  return (
    <Badge tone={STATUS_TONE[s] ?? "muted"}
           title={why ?? (s === "ACTIVE"
             ? "Switched on by an operator. May contribute evidence to a decision."
             : "Not switched on: nothing reads this pattern when it decides anything.")}>
      {words(s, "no status")}
    </Badge>
  );
}

/** The evidence band, never separated from the count that produced it. */
function Quality({ quality, sample }: {
  quality: string;
  sample: number | null;
}) {
  const q = (quality ?? "").toUpperCase();
  return (
    <span>
      <Badge tone={QUALITY_TONE[q] ?? "muted"}
             title="Measured from the sample, the holdout and the lift — not asserted.">
        {words(q, "no band")}
      </Badge>{" "}
      {sample == null
        ? <Metric value={null} missing="not_measured" />
        : <Sample n={sample} meaningful={q !== "INSUFFICIENT"} />}
    </span>
  );
}

/** The disclaimer, under whichever name this build sends it. */
const shadowOf = (d: Detail): string | null => {
  if (typeof d.shadow_note === "string" && d.shadow_note) return d.shadow_note;
  if (typeof d.shadow === "string" && d.shadow) return d.shadow;
  return null;
};

// ------------------------------------------------------------------- page --

export default function PatternDetail() {
  const [patternKey] = useUrlState<string>("pattern_key", "");
  const live = useLive<Detail>(
    `${API}/detail?pattern_key=${encodeURIComponent(patternKey)}`,
    // A pattern moves when the validator runs, which is a schedule, not a
    // stream. Asking faster cannot change the answer.
    { interval: REFRESH.slow, skip: !patternKey },
  );
  const d = live.data;
  const p = d?.pattern;

  // The router answers a key it does not hold with a 404 and the words "no
  // such pattern". That is an ANSWER -- the key is not filed -- and reading
  // it as a failed request would send somebody looking for an outage.
  const missing = live.state === "error"
    && /no such pattern/i.test(live.error ?? "");

  const head = (
    <div className="page-head">
      <h1>{p?.name ?? "Pattern"}</h1>
      <span className="sub">
        {p ? (
          <>
            {words(p.family)} · {words(p.entity_type)} · v{p.version}
            {p.chain ? <> · <Chain chain={p.chain} /></> : null}
          </>
        ) : (
          "What one mined pattern claims, and the evidence for doubting it"
        )}
      </span>
      <span className="spacer" />
      <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
    </div>
  );

  if (!patternKey)
    return (
      <>
        {head}
        <div className="empty-explained">
          <span className="empty-title">No pattern key in the address.</span>
          <p>
            This page shows one pattern, named by <code>?pattern_key=</code> in
            the URL. Without one there is nothing to read — and nothing here is
            missing.
          </p>
          <div className="page-actions">
            <Link className="button-link primary" to={`${PAGES}/all`}>All patterns</Link>
          </div>
        </div>
      </>
    );

  if (missing)
    return (
      <>
        {head}
        <div className="empty-explained">
          <span className="empty-title">
            No pattern is filed under this key.
          </span>
          <p>
            <b>This is an answer, not a failed read.</b> The store was asked
            and holds nothing under <code>{patternKey}</code> — a key that was
            mistyped, or a pattern from an install whose ledger this is not.
          </p>
          <p className="muted">
            A retired pattern is kept and still opens here, so a missing key is
            not the same as a pattern that was dropped for being wrong.
          </p>
          <div className="page-actions">
            <Link className="button-link primary" to={`${PAGES}/all`}>All patterns</Link>
          </div>
        </div>
      </>
    );

  return (
    <>
      {head}
      <Body live={live} rows={14}>
        {(doc) => {
          if (!doc.ok)
            return (
              // `ok` false is the router saying it could not compose the
              // document. It is unread, not a pattern with nothing in it.
              <div className="gap-note">
                <b>This pattern could not be read.</b> The durable store did
                not answer every query behind this page, so what it claims and
                what it is built from are unknown from here — not empty, and
                not zero.
              </div>
            );

          const row = doc.pattern;
          const note = shadowOf(doc);
          const bar = row.positive_at;
          // The API composes its counts from the most recent observations it
          // read, not from the whole ledger. When the pattern's own count is
          // larger, what follows is a FLOOR, and says so rather than letting
          // a truncated read pass for a total.
          const truncated = row.observations != null
            && doc.observations < row.observations;
          const versions = [...doc.versions].sort((a, b) => b.version - a.version);

          return (
            <>
              <p className="lead-line">
                <Badge tone="muted"
                       title="Nothing on this page is a prediction of what any wallet or token will do next.">
                  NOT A FORECAST
                </Badge>{" "}
                {note ?? "A pattern is a measured association over observations that have already happened."}
              </p>

              {doc.enabled === false && (
                <div className="gap-note">
                  <b>Pattern mining is switched off.</b>{" "}
                  {doc.why_off ?? "Nothing new is being mined."} What follows
                  is what was recorded before it stopped — real, and not
                  moving.
                </div>
              )}

              <div className="page-actions">
                <Status status={row.status} why={row.status_why} />
                <Quality quality={row.quality} sample={row.sample} />
                <Copy value={row.pattern_key} label="Copy key" />
                <Link className="button-link"
                      to={`${PAGES}/all?family=${encodeURIComponent(row.family)}`}>
                  Same family
                </Link>
              </div>

              {/* ------------------------------------- 1. what it claims -- */}
              <Panel
                title="What it claims"
                note="The claim as the miner filed it, not a summary written for this page."
              >
                <p className="lead-line">{row.description}</p>

                <div className="chips">
                  {row.predicates.length ? (
                    row.predicates.map((x) => (
                      <span key={x} className="chip" title={`predicate ${x}`}>
                        {words(x)}
                      </span>
                    ))
                  ) : (
                    <span className="muted small">
                      No predicate is recorded on this version, so what it
                      matches cannot be read from here. That is a gap in the
                      row, not a pattern that matches everything.
                    </span>
                  )}
                </div>

                <Field
                  label="It claims this of"
                  value={
                    <>
                      {words(row.entity_type, "an entity")}
                      {row.chain ? <> on <Chain chain={row.chain} /></> : (
                        <span className="muted"> · every chain, not chain-specific</span>
                      )}
                    </>
                  }
                />
                <Field label="Family" value={words(row.family)} />
                <Field label="Status" value={<Status status={row.status} why={row.status_why} />} />
                <Field label="Evidence band"
                       value={<Quality quality={row.quality} sample={row.sample} />} />
                <Field
                  label="Version"
                  value={
                    <>
                      v{row.version}{" "}
                      <span className="muted small">
                        {row.valid_to ? "superseded" : "in force"} · from{" "}
                        {stamp(row.valid_from)}
                      </span>
                    </>
                  }
                />
                <Field
                  label="Seen"
                  value={
                    row.first_seen || row.last_seen ? (
                      <span title={`${stamp(row.first_seen)} → ${stamp(row.last_seen)}`}>
                        first {ago(row.first_seen)} ago · last {ago(row.last_seen)} ago
                      </span>
                    ) : (
                      <Metric value={null} missing="not_measured" />
                    )
                  }
                />
                <Field label="Key"
                       value={<span className="mono small">{row.pattern_key}</span>} />
                {row.status_why ? (
                  <p className="col-note">Why it is {words(row.status)}: {row.status_why}</p>
                ) : null}
              </Panel>

              {/* ----------------------------------------- 2. the evidence -- */}
              <Panel
                title="The evidence"
                note="Every figure here is a measurement of observations already made."
                actions={<DataFlag state={doc.data_state} />}
              >
                <div className="stats">
                  <Stat
                    label="Graded sample"
                    big
                    value={
                      row.sample == null
                        ? <Metric value={null} missing="not_measured" />
                        : <Sample n={row.sample} meaningful={row.quality !== "INSUFFICIENT"} />
                    }
                    hint="observations with a measured outcome behind every figure on this page"
                  />
                  <Stat label="Positive" value={<Metric value={row.positive} />}
                        hint={bar == null ? "reached the bar" : `reached ${pct(bar)}`} />
                  <Stat label="Negative" value={<Metric value={row.negative} />}
                        hint="graded, and did not reach it" />
                  <Stat
                    label="Lift"
                    big
                    value={<Metric value={row.lift} missing="insufficient" format={times} />}
                    hint={`against ${row.baseline_is}`}
                  />
                  <Stat
                    label="Coverage"
                    value={<Metric value={row.coverage} missing="not_measured" format={share} />}
                    hint={<>of {num(row.population)} in the window it was mined over</>}
                  />
                  <Stat
                    label="Horizon"
                    value={row.horizon
                      ? <span>{row.horizon}</span>
                      : <Metric value={null} missing="unknown" />}
                    hint="when the outcome is read, after the observation"
                  />
                </div>

                <Table
                  head={["", "This pattern", row.baseline_is, "Measured over"]}
                  rows={[
                    [
                      <span key="l">
                        Reached {bar == null ? "the bar" : pct(bar)}
                        {row.horizon ? ` within ${row.horizon}` : ""}
                      </span>,
                      <Metric key="p" value={row.pattern_rate} missing="insufficient"
                              format={share} />,
                      <Metric key="b" value={row.baseline_rate} missing="insufficient"
                              format={share} />,
                      <span key="n" className="small">
                        {row.sample == null
                          ? <Metric value={null} missing="not_measured" />
                          : <Sample n={row.sample} meaningful={row.quality !== "INSUFFICIENT"} />}
                        {" graded"}
                      </span>,
                    ],
                    [
                      <span key="l">Median outcome</span>,
                      <Metric key="p" value={row.median_outcome} missing="not_measured"
                              format={pct} />,
                      <Metric key="b" value={row.baseline_median} missing="not_measured"
                              format={pct} />,
                      <span key="n" className="small muted">
                        the middle of the graded observations, not their average
                      </span>,
                    ],
                  ]}
                />

                <p className="col-note">
                  <b>The baseline is {row.baseline_is}.</b> Every rate and the
                  lift above compare this pattern with that, so a lift of{" "}
                  {row.lift == null ? "—" : times(row.lift)} says it did that
                  much better than the other alerts filed beside it — it says
                  nothing about the market, and nothing about what happens
                  next.
                </p>
              </Panel>

              {/* -------------------------------------------- 3. the split -- */}
              <Panel
                title="Discovery and holdout"
                note="The anti-overfitting story: what it was fitted on, and what it was tested on."
              >
                <p className="lead-line">{doc.split_note}</p>

                <div className="stats">
                  <Stat label="Discovery" big
                        value={<Metric value={doc.splits.discovery} />}
                        hint="observations the pattern was found in — it cannot fail here" />
                  <Stat label="Holdout" big
                        value={<Metric value={doc.splits.holdout} />}
                        hint="observations of entities it was never fitted to" />
                  <Stat label="Holdout sample"
                        value={<Metric value={row.holdout_sample} missing="not_measured" />}
                        hint="of those, the ones with a measured outcome" />
                  <Stat
                    label="Holdout rate"
                    value={<Metric value={row.holdout_rate} missing="insufficient"
                                   format={share} />}
                    hint={row.pattern_rate == null
                      ? "the share that reached the bar on the held-out side"
                      : `against ${share(row.pattern_rate)} on the side it was fitted on`}
                  />
                </div>

                {row.holdout_sample == null || row.holdout_sample === 0 ? (
                  <div className="gap-note">
                    <b>Nothing has been held out and measured yet.</b> Until it
                    has, every figure on this page comes from the observations
                    the pattern was found in, where it cannot fail. That is a
                    description of what was seen, not a result.
                  </div>
                ) : null}

                <p className="col-note">
                  {num(doc.graded)} of {truncated ? "at least " : ""}
                  {num(doc.observations)} observations have a measured outcome;{" "}
                  {num(doc.ungraded)} do not yet — ungraded is not failed, and
                  is left out of every rate above rather than counted as a
                  miss.
                  {truncated ? (
                    <>
                      {" "}The ledger records {num(row.observations)} in all;
                      the counts here are read from the most recent{" "}
                      {num(doc.observations)}, so they are a floor.
                    </>
                  ) : null}
                </p>
              </Panel>

              {/* ---------------------------------------- 4. example cases -- */}
              <Panel
                title="Example cases"
                note="The observations themselves. Newest first."
              >
                <Table
                  dense
                  head={["Subject", "When", "Side", "Outcome", "Read at", "Alert"]}
                  empty="No observation is filed under this pattern, so there is nothing behind the figures above. A pattern with a sample and no observations is a gap in the ledger, not an empty result."
                  rows={doc.examples.map((o) => {
                    const state = (o.outcome_state ?? "").toUpperCase();
                    const graded = state === "COMPUTED" && o.outcome_pct != null;
                    const hit = graded && bar != null && o.outcome_pct != null
                      && o.outcome_pct >= bar;
                    const held = (o.split ?? "").toUpperCase() === "HOLDOUT";
                    return [
                      <SubjectCell key="s" kind={o.entity_type} id={o.entity_id}
                                   chain={o.chain} />,
                      <span key="w" title={stamp(o.as_of)}>{ago(o.as_of)} ago</span>,
                      <Badge key="sp" tone={held ? "info" : "muted"}
                             title={held
                               ? "Held out — this pattern was never fitted to this entity."
                               : "Discovery — the pattern was found in this observation, so it matches by construction."}>
                        {words(o.split, "no side")}
                      </Badge>,
                      graded ? (
                        <span key="o" title={o.outcome_basis ?? undefined}>
                          {pct(o.outcome_pct)}{" "}
                          {bar == null ? null : (
                            <Badge tone={hit ? "ok" : "muted"}
                                   title={`Counts as a hit at ${pct(bar)}.`}>
                              {hit ? "hit" : "miss"}
                            </Badge>
                          )}
                        </span>
                      ) : (
                        // NOT_COMPUTED is a queue, not a result. Rendering it
                        // as 0% would turn "nothing has run over this" into a
                        // measured failure and drag every rate down with it.
                        <span key="o">
                          <DataFlag state={o.outcome_state} />
                          {state === "NOT_COMPUTED" ? (
                            <em className="muted small"> not measured yet</em>
                          ) : null}
                        </span>
                      ),
                      <span key="h" className="small muted">
                        {o.outcome_horizon ?? row.horizon ?? "—"}
                        {o.outcome_at ? ` · ${ago(o.outcome_at)} ago` : ""}
                      </span>,
                      o.alert_id ? (
                        <Link key="a"
                              to={`/admin/alerts?peek=alert:${o.chain}:${o.alert_id}`}>
                          #{o.alert_id}
                        </Link>
                      ) : (
                        <span key="a" className="muted small">no alert</span>
                      ),
                    ];
                  })}
                />
                <p className="col-note">
                  Showing {num(doc.examples.length)} of{" "}
                  {truncated ? "at least " : ""}{num(doc.observations)}{" "}
                  observations. An outcome is measured once, at the horizon —
                  a case with no outcome is waiting, not negative.
                </p>
              </Panel>

              {/* -------------------------------------------- 5. versions -- */}
              <Panel
                title="What we used to believe"
                note="A pattern opens a new version whenever its claim changes materially."
              >
                <Table
                  dense
                  head={["Version", "In force", "Lift", "Sample", "Holdout",
                         "Band", "Why it changed", "Status then"]}
                  empty="No version history is recorded. The claim above is the only one this pattern has ever made."
                  rows={versions.map((v) => [
                    <span key="v">
                      v{v.version}
                      {v.version === row.version ? (
                        <em className="muted small"> current</em>
                      ) : null}
                    </span>,
                    <span key="f" className="small"
                          title={`${stamp(v.valid_from)} → ${v.valid_to ? stamp(v.valid_to) : "still in force"}`}>
                      {stamp(v.valid_from)}
                      {v.valid_to ? ` → ${stamp(v.valid_to)}` : " → now"}
                    </span>,
                    <Metric key="l" value={v.lift} missing="insufficient" format={times} />,
                    <span key="s">
                      {v.sample == null
                        ? <Metric value={null} missing="not_measured" />
                        : <Sample n={v.sample} meaningful={v.quality !== "INSUFFICIENT"} />}
                    </span>,
                    <Metric key="h" value={v.holdout_sample} missing="not_measured" />,
                    <Badge key="q" tone={QUALITY_TONE[(v.quality ?? "").toUpperCase()] ?? "muted"}>
                      {words(v.quality, "no band")}
                    </Badge>,
                    <span key="c" className="small">
                      {v.change_why ?? <span className="muted">not recorded</span>}
                    </span>,
                    <span key="w" className="small">
                      <Status status={v.status} why={v.status_why} />
                    </span>,
                  ])}
                />
                <p className="col-note">
                  Each row is what this pattern claimed at the time, kept so a
                  decision made under an older version is still answerable.
                  Every lift in the column compares that version with{" "}
                  {row.baseline_is}.
                </p>
              </Panel>

              <p className="col-note">{doc.note}</p>
            </>
          );
        }}
      </Body>
    </>
  );
}

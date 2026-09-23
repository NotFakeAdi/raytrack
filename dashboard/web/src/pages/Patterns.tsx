// What this bot has learned from its own records — and what any of it is
// allowed to do.
//
// A pattern here is a MEASURED ASSOCIATION over observations that have already
// happened. It is not a forecast, and nothing on this page may be written as
// one: no "expects", no "predicts", no "likely to". The fact that makes the
// layer safe to look at is the ACTIVE / SHADOW split — only an ACTIVE pattern
// may contribute evidence to a decision, and only an operator can make one
// ACTIVE — so it is the first thing on the page rather than a line in a
// footer somebody scrolls past.
//
// Every figure arrives with its sample. A rate over six observations and a
// rate over six hundred are different claims, and a table that renders them
// alike is the whole reason this layer publishes `quality`: the server
// measures the evidence band from the sample and the holdout, and this page
// never re-derives it from a threshold of its own. Two places deciding what
// counts as "enough" would drift, and the one on this side would be the one
// nobody tests.
//
// And every lift is measured against OTHER ALERTS IN THE SAME WINDOW, never
// against the market. A reader who is not told that will assume the market,
// which turns a modest in-sample difference into a claim about trading. The
// row carries the sentence (`baseline_is`); this page prints it rather than
// paraphrasing it, because a paraphrase is a second wording of one fact.
//
// ONE read. `/patterns/overview` is a single document the server composes, for
// the reason `.claude/rules/dashboard.md` names by name: six panels with six
// live readers is six clocks on one page.

import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Copy, Freshly, Metric, Panel, Sample, Stat, Table, ago, num,
  stamp,
} from "../lib/ui";
import { DataFlag, words, type Counts } from "./AutonomousCommon";

/** The API base, under the prefix `lib/api.ts` already adds. */
const API = "/patterns";
/** Where the pattern pages live. */
const PAGES = "/admin/patterns";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// ACTIVE is the only word with consequences, so it is the only one that reads
// as good news. DEGRADED is the one worth chasing: it was good and has stopped
// being. Everything else is research in progress and is deliberately quiet —
// an amber CANDIDATE would send an operator hunting a fault that is a pattern
// behaving exactly as designed.
const STATUS_TONE: Record<string, Tone> = {
  DISCOVERED: "muted",
  CANDIDATE: "muted",
  VALIDATING: "info",
  VALIDATED: "info",
  ACTIVE: "ok",
  DEGRADED: "warn",
  RETIRED: "muted",
};

const STATUS_WHY: Record<string, string> = {
  DISCOVERED: "Seen often enough to be worth naming. No claim has been made about it.",
  CANDIDATE: "Recurred enough to be worth measuring. Not yet measured out of sample.",
  VALIDATING: "Being measured on observations it was not mined from.",
  VALIDATED: "Held up on the holdout. Still switched off — only an operator can change that.",
  ACTIVE: "May contribute evidence to a decision. An operator threw this switch.",
  DEGRADED: "Was good, has stopped being. Contributes nothing while it stays here.",
  RETIRED: "Kept as a record, read by nothing.",
};

// LOW and INSUFFICIENT are the COMMON answers — the contract says so, and a
// layer that painted them as faults would have an operator chasing the
// arithmetic working correctly.
const QUALITY_TONE: Record<string, Tone> = {
  HIGH: "ok",
  MEDIUM: "info",
  LOW: "muted",
  INSUFFICIENT: "muted",
};

// ----------------------------------------------------------------- shapes --
//
// Every field below is spelled as the API sends it. A field-name mismatch on
// this layer does not error — it renders as a column of dashes, which is
// exactly what the dash convention looks like when it is telling the truth.

/** One pattern row, as `_shape()` returns it. */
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
  quality: string | null;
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
  /** "other alerts in the same window, not the market". Printed, never rephrased. */
  baseline_is: string;
  positive_at: number | null;
}

/** A pattern whose claim has MOVED, read from its own version history. */
interface Mover {
  pattern_key: string;
  name: string;
  lift: number | null;
  /** The lift the previous version claimed. */
  was: number | null;
  change: number | null;
  since: number | null;
  why: string | null;
}

interface Worker {
  enabled: boolean | null;
  passes: number | null;
  last_pass_ts: number | null;
  errors: number | null;
  /** Job -> SECONDS until it is next due. A countdown, not a timestamp. */
  next_due: Record<string, number> | null;
  jobs: Record<string, {
    at: number | null;
    ms: number | null;
    state: string | null;
  }> | null;
}

interface Doc {
  ok: boolean;
  enabled: boolean;
  why_off: string | null;
  note: string;
  /** The disclaimer the whole layer is judged on. Carried on every document. */
  shadow_note: string;
  /** A COUNT of patterns that influence nothing — not the note above. */
  shadow: number | null;
  statuses: Counts | null;
  counts: Counts | null;
  active: number | null;
  observations: number | null;
  measured: number | null;
  entities: number | null;
  archetypes: number | null;
  anomalies: number | null;
  anomaly_kinds: Counts | null;
  strengthening: Mover[];
  weakening: Mover[];
  worker: Worker;
  best: PatternRow[];
  data_state: string;
}

// ---------------------------------------------------------------- helpers --

/**
 * Whether a `by_*` map was actually read.
 *
 * `counts_by_status()` zero-fills the whole vocabulary when the query answers
 * and returns `{}` when it raised, so an empty map is an UNREAD lifecycle, not
 * seven genuine zeros — and the `active` count computed from it is a 0 that
 * means "we could not look".
 */
const read = (c: Counts | null | undefined): boolean =>
  !!c && Object.keys(c).length > 0;

/** Lift is a ratio against the baseline, so it is written as one. */
const asLift = (v: number) => `×${v.toFixed(2)}`;

/** A share of the population, as a percentage of it. */
const asShare = (v: number) => `${(v * 100).toFixed(1)}%`;

/** A move in lift, with its direction. Not a percentage — it is ratio points. */
const asChange = (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(2)}`;

/** `next_due` counts down; 0 means the worker takes it on its next pass. */
const asDue = (s: number) =>
  s <= 0 ? "due now"
    : s < 60 ? `in ${s}s`
      : s < 3600 ? `in ${Math.round(s / 60)}m`
        : `in ${Math.round(s / 3600)}h`;

/**
 * A sample size carrying the server's own verdict on what it can support.
 *
 * `quality` is measured from the sample and the holdout by the one function
 * that assigns it. Asking "is this enough?" again here would be a second
 * definition of enough, and the two would drift.
 */
function Evidence({ n, quality }: { n: number | null; quality: string | null }) {
  if (n == null) return <Metric value={null} missing="not_measured" />;
  return <Sample n={n} meaningful={!!quality && quality !== "INSUFFICIENT"} />;
}

/** The out-of-sample count. Zero is a real answer: never tested out of sample. */
function Holdout({ n }: { n: number | null }) {
  if (n == null) return <Metric value={null} missing="not_measured" />;
  return (
    <span title={n > 0
      ? `Measured on ${n} observations the pattern was not mined from.`
      : "Never measured outside the observations it was mined from."}>
      <Sample n={n} meaningful={n > 0} />
    </span>
  );
}

function Quality({ quality }: { quality: string | null }) {
  if (!quality) return <Metric value={null} missing="not_measured" />;
  return (
    <Badge tone={QUALITY_TONE[quality] ?? "muted"}
           title="The evidence band, measured from the sample and the holdout — never asserted. LOW and INSUFFICIENT are the ordinary answers, not faults.">
      {words(quality)}
    </Badge>
  );
}

function Status({ status }: { status: string }) {
  return (
    <Badge tone={STATUS_TONE[status] ?? "muted"}
           title={STATUS_WHY[status]
             ?? "A status this page has not been taught. Shown as sent, never hidden."}>
      {words(status)}
    </Badge>
  );
}

/** The row's own sentence about what its rates are compared with. */
function Baseline({ text }: { text: string | null }) {
  if (!text)
    return (
      <p className="col-note">
        No pattern row was read here, so the comparison these figures are
        measured against cannot be named from this page. Do not read a lift
        below as a comparison with the market.
      </p>
    );
  return (
    <p className="col-note">
      Every rate and every lift on this page is measured against{" "}
      <b>{text}</b>. It is not a comparison with the market, and it is not a
      return.
    </p>
  );
}

/** One side of "what changed", with the reason the version was opened. */
function Movers({ rows, title, note, empty }: {
  rows: Mover[];
  title: string;
  note: string;
  empty: string;
}) {
  return (
    <Panel title={title} note={note}>
      <Table
        dense
        head={["Pattern", "Lift now", "Was", "Change", "Since"]}
        empty={empty}
        rows={rows.map((m) => [
          <span key="n">
            <Link className="entity" to={`${PAGES}/detail?pattern_key=${encodeURIComponent(m.pattern_key)}`}>
              <b>{m.name}</b>
            </Link>{" "}
            <Copy value={m.pattern_key} label="key" />
            <span className="muted small" style={{ display: "block" }}>
              {m.why ?? "no reason was recorded for the new version — that is a gap in the miner, not a reason"}
            </span>
          </span>,
          <Metric key="l" value={m.lift} format={asLift} missing="not_measured" />,
          <Metric key="w" value={m.was} format={asLift} missing="not_measured" />,
          <Metric key="c" value={m.change} format={asChange} missing="not_measured" />,
          <span key="s" title={m.since ? stamp(m.since) : undefined}>
            {m.since ? `${ago(m.since)} ago` : "not recorded"}
          </span>,
        ])}
      />
    </Panel>
  );
}

// ------------------------------------------------------------------- page --

export default function Patterns() {
  const live = useLive<Doc>(`${API}/overview`, { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Patterns</h1>
        <span className="sub">
          What the bot has noticed about its own records, and how much of it
          has earned the right to influence anything.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live} rows={12}>
        {(d) => {
          const counted = read(d.statuses);
          const best = d.best ?? [];
          const baselineIs = best.length ? best[0].baseline_is : null;
          const up = d.strengthening ?? [];
          const down = d.weakening ?? [];
          const due = d.worker?.next_due ?? null;
          const jobs = d.worker?.jobs ?? null;

          return (
            <>
              {d.enabled === false && (
                <div className="gap-note">
                  <b>Pattern mining is switched off.</b>{" "}
                  {d.why_off ?? "Nothing new is being mined."} Everything below
                  is what was recorded before it stopped — real, and not moving.
                </div>
              )}

              {d.data_state !== "COMPUTED" && (
                <div className="gap-note">
                  <b>This document is not a fresh computation.</b> The layer
                  reported <DataFlag state={d.data_state} /> for it, so a figure
                  below may be older than the page, or unread rather than zero.
                </div>
              )}

              {!counted && (
                <div className="gap-note">
                  <b>The pattern ledger did not answer.</b> The lifecycle counts
                  are unread, not empty — nothing here says whether this bot has
                  mined anything at all, and the zeros a failed count would
                  produce are shown as state words instead.
                </div>
              )}

              <Panel
                title="What may influence a decision"
                note="Only an ACTIVE pattern may contribute evidence, and only an operator can make one ACTIVE."
                actions={<Link to={`${PAGES}/all`}>All patterns →</Link>}
              >
                <div className="stats">
                  <Stat
                    label="Active"
                    big
                    tone={counted && d.active ? "ok" : undefined}
                    value={<Metric value={counted ? d.active : null}
                                   missing="unavailable" />}
                    hint="may contribute evidence to a decision"
                    to={`${PAGES}/all?status=ACTIVE`}
                  />
                  <Stat
                    label="Shadow"
                    big
                    value={<Metric value={counted ? d.shadow : null}
                                   missing="unavailable" />}
                    hint="discovered, candidate, validating or validated — influences nothing"
                    to={`${PAGES}/candidates`}
                  />
                </div>

                {counted && d.active === 0 && (
                  <p className="lead-line">
                    <b>Nothing this layer has mined is influencing anything.</b>{" "}
                    That is the expected state, and not a fault. A mined
                    correlation has to survive a holdout it was never mined from
                    before an operator is even offered the switch, and only an
                    operator can throw it. Everything on this page is research.
                  </p>
                )}

                <p className="col-note">{d.shadow_note}</p>
              </Panel>

              <div className="stats">
                {Object.keys(d.statuses ?? {}).map((s) => (
                  <Stat
                    key={s}
                    label={<span title={STATUS_WHY[s] ?? "A status this page has not been taught."}>
                      {words(s)}
                    </span>}
                    value={<Metric value={d.statuses?.[s] ?? null}
                                   missing="unavailable" />}
                    to={`${PAGES}/all?status=${s}`}
                  />
                ))}
              </div>

              <div className="grid two">
                <Movers
                  rows={up}
                  title="Strengthening"
                  note="Patterns whose measured lift has risen since the version before it."
                  empty="No pattern has strengthened. A pattern only opens a new version when its lift moves materially, so this is what 'nothing has moved' looks like."
                />
                <Movers
                  rows={down}
                  title="Weakening"
                  note="Patterns whose measured lift has fallen. The ones worth reading first."
                  empty="No pattern has weakened. Nothing that was measured before is measuring worse now."
                />
              </div>

              <p className="col-note">
                Both lists are read from the version history in one query: a
                pattern opens a new version when its claim changes, so the two
                most recent versions are "what we said then" and "what we say
                now". A store that refused that read produces two empty lists
                as well, which is why the worker's error count below is the
                check on this section and not the lists themselves.
              </p>

              <Panel
                title="Best measured"
                note="Ranked by lift. A rank is not a recommendation."
                actions={<Link to={`${PAGES}/all`}>All patterns →</Link>}
              >
                <Table
                  dense
                  head={[
                    "Pattern", "Status", "Quality", "Lift", "Sample",
                    "Holdout", "Coverage", "",
                  ]}
                  empty="No pattern has cleared the evidence floor, so there is no best. On a new install this means the miner has not run yet; after it has run, it means nothing recurred often enough to be measured."
                  rows={best.map((p) => [
                    <span key="n" title={p.description}>
                      <b>{p.name}</b>
                      <span className="muted small" style={{ display: "block" }}>
                        {words(p.entity_type)} · {words(p.family)}
                        {p.horizon ? ` · measured at ${words(p.horizon)}` : ""}
                      </span>
                    </span>,
                    <Status key="s" status={p.status} />,
                    <Quality key="q" quality={p.quality} />,
                    <Metric key="l" value={p.lift} format={asLift}
                            missing="insufficient" />,
                    <Evidence key="sm" n={p.sample} quality={p.quality} />,
                    <Holdout key="h" n={p.holdout_sample} />,
                    <span key="c" title="Share of the population this pattern describes. Past the ceiling it is the baseline, not a pattern.">
                      <Metric value={p.coverage} format={asShare}
                              missing="not_measured" />
                    </span>,
                    <Link key="k" className="button-link small"
                          to={`${PAGES}/detail?pattern_key=${encodeURIComponent(p.pattern_key)}`}>
                      open
                    </Link>,
                  ])}
                />
                <Baseline text={baselineIs} />
              </Panel>

              <div className="grid two">
                <Panel
                  title="What it has to work with"
                  note="The record the mining reads. Not findings — the material findings would have to come from."
                >
                  <div className="stats">
                    <Stat label="Observations" big
                          value={<Metric value={d.observations} missing="unavailable" />}
                          hint="one per subject, per pattern, at a point in time" />
                    <Stat label="Measured" big
                          value={<Metric value={d.measured} missing="unavailable" />}
                          hint="observations with an outcome read — the rest are ungraded, not negative" />
                    <Stat label="Entities"
                          value={<Metric value={d.entities} missing="unavailable" />}
                          hint="distinct subjects observed" />
                    <Stat label="Archetypes"
                          value={<Metric value={d.archetypes} missing="unavailable" />}
                          hint="groups of subjects that behave alike"
                          to={`${PAGES}/archetypes`} />
                    <Stat label="Anomalies"
                          value={<Metric value={d.anomalies} missing="unavailable" />}
                          hint="a subject departing from its OWN rhythm"
                          to={`${PAGES}/anomalies`} />
                  </div>
                  <Table
                    dense
                    head={["Anomaly kind", "Recorded"]}
                    empty="The anomaly counts could not be read. Unread, not zero."
                    rows={Object.entries(d.anomaly_kinds ?? {}).map(([kind, n]) => [
                      <Link key="k" to={`${PAGES}/anomalies?kind=${kind}`}>
                        {words(kind)}
                      </Link>,
                      num(n),
                    ])}
                  />
                  <p className="col-note">
                    An ungraded observation is one whose outcome has not been
                    read yet. It is not a failure and it is not a negative —
                    only the measured count above can carry a rate.
                  </p>
                </Panel>

                <Panel
                  title="The miner"
                  note="What the background worker has done, and what it will do next."
                >
                  <div className="stats">
                    <Stat
                      label="Worker"
                      value={
                        <Badge tone={d.worker?.enabled ? "ok" : "muted"}
                               title={d.worker?.enabled
                                 ? "Running its passes."
                                 : "Switched off. The figures on this page are the state it left behind."}>
                          {d.worker?.enabled ? "running" : "off"}
                        </Badge>
                      }
                      hint="mining only — it can never switch a pattern on"
                    />
                    <Stat label="Passes"
                          value={<Metric value={d.worker?.passes ?? null}
                                         missing="unavailable" />}
                          hint="since the process started" />
                    <Stat label="Errors"
                          tone={d.worker?.errors ? "warn" : undefined}
                          value={<Metric value={d.worker?.errors ?? null}
                                         missing="unavailable" />}
                          hint="a failed pass is retried, never skipped silently" />
                    <Stat
                      label="Last pass"
                      value={d.worker?.last_pass_ts
                        ? <span title={stamp(d.worker.last_pass_ts)}>
                            {ago(d.worker.last_pass_ts)} ago
                          </span>
                        : <Metric value={null} missing="not_measured" />}
                      hint="a quiet layer and a stopped worker look the same in a count"
                    />
                  </div>
                  <Table
                    dense
                    head={["Job", "Next due", "Last run", "Took", "State"]}
                    empty="The worker reported no schedule, so when each job next runs is unknown from here."
                    rows={Object.entries(due ?? {}).map(([job, secs]) => {
                      const last = jobs?.[job];
                      return [
                        <span key="j">{words(job)}</span>,
                        <Metric key="d" value={secs} format={asDue}
                                missing="unknown" />,
                        <span key="a" title={last?.at ? stamp(last.at) : undefined}>
                          {last?.at ? `${ago(last.at)} ago` : "not yet run"}
                        </span>,
                        <Metric key="m" value={last?.ms ?? null}
                                format={(v) => `${Math.round(v)}ms`}
                                missing="not_measured" />,
                        <span key="s" className="small">
                          {last?.state ? words(last.state) : "—"}
                        </span>,
                      ];
                    })}
                  />
                </Panel>
              </div>

              <p className="col-note">{d.note}</p>
            </>
          );
        }}
      </Body>
    </>
  );
}

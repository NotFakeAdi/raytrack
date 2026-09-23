// Found by a machine, proven by nobody: the patterns waiting on evidence.
//
// This is the one page in the layer whose subject is unfinished work, and the
// one most likely to be read -- or screenshotted -- as a result. Every row is
// a correlation the miner noticed in this bot's own records. It has not been
// measured on observations it was not discovered from, no operator has looked
// at it, and nothing in the product may read it. That sentence leads the page
// rather than footnoting it, because a table of names, rates and lifts reads
// as findings whatever is written underneath it.
//
// Four things this page must not do:
//
//   - Print a rate or a lift without the evidence behind it in the same row.
//     Six observations and six hundred are different claims and must never
//     render alike, which is what `sample`, `holdout_sample` and `quality`
//     are doing in columns of their own rather than on a detail page nobody
//     opens. A holdout of zero is the whole point of this page and is said in
//     words, not as a 0 sitting quietly in a numeric column.
//   - Let a reader assume the comparison is the market. It is not: it is
//     other alerts in the same window, and the ROW says so (`baseline_is`)
//     rather than this file asserting it, so a change to the comparison
//     changes the wording here without anybody editing the frontend.
//   - Offer a way to switch one of these on. Promotion is an operator
//     decision, taken on the detail of a VALIDATED pattern, with a typed
//     reason recorded against it; a candidate has nothing to promote yet, and
//     a button here would be the shortest path from "a machine noticed
//     something" to "the bot acts on it".
//   - Call an empty table quiet. Nothing here means the miner has not run, or
//     that nothing cleared the evidence floor -- the API says which, and the
//     empty state prints its answer instead of "no data".

import { Link } from "react-router-dom";
import Pager from "../components/Pager";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlNumber } from "../lib/urlstate";
import {
  Badge, Body, Chain, Freshly, Metric, Panel, Sample, Stat, Table, ago, num,
  stamp,
} from "../lib/ui";
import { Rows, words, type Counts, type Page } from "./AutonomousCommon";

/** The pattern layer's API, under the prefix `lib/api.ts` already adds, and
 *  its own pages. Deliberately not imported from `AutonomousCommon`: those
 *  constants belong to the engine one directory up, and either layer has to
 *  be deletable without touching the other. */
const API = "/patterns";
const PAGES = "/admin/patterns";

const LIMIT = 50;

/** One pattern's own page, named the way that page reads itself: by
 *  `?pattern_key=`, which is the identity the whole layer keys on. The key,
 *  not the name -- two versions of one pattern share a key and a rename is
 *  not a new pattern. */
const detail = (key: string) =>
  `${PAGES}/detail?pattern_key=${encodeURIComponent(key)}`;

/** The three stages of not-yet-proven, in the order the lifecycle runs them,
 *  each with what it does and does NOT mean. Mirrors the contract's
 *  DISCOVERED / CANDIDATE / VALIDATING. */
const STAGES: [string, string][] = [
  ["DISCOVERED", "noticed; no claim measured yet"],
  ["CANDIDATE", "recurs often enough to be worth measuring"],
  ["VALIDATING", "being measured on observations it did not come from"],
];

const STATUS_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  DISCOVERED: "muted",
  CANDIDATE: "info",
  VALIDATING: "info",
};

// INSUFFICIENT is muted on purpose. It is the honest and by far the most
// common answer for a freshly mined pattern, and painting it amber would send
// an operator hunting a fault where the floor is doing its job.
const QUALITY_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  HIGH: "ok",
  MEDIUM: "info",
  LOW: "muted",
  INSUFFICIENT: "muted",
};

const QUALITY_WHY: Record<string, string> = {
  HIGH: "Enough observations, enough holdout, and a lift worth a word. Measured from the sample, never chosen.",
  MEDIUM: "A real sample and a real lift, with less holdout behind it than HIGH asks for.",
  LOW: "Either too few observations to say much, or it describes so much (or so little) of the population that the rate is not about the pattern.",
  INSUFFICIENT: "Under the evidence floor. There is no rate here, only a coincidence with a name.",
};

/** A fraction as a percentage. One decimal under 10%, because coverage lives
 *  down at half a percent and "0%" is a different claim from "0.5%". */
const share = (v: number): string =>
  `${(v * 100).toFixed(v < 0.1 ? 1 : 0)}%`;

/** A count out of the status map. `{}` is what a failed read leaves behind
 *  and a successful one zero-fills every status, so a missing key is an
 *  unread number and renders as one -- never as a zero. */
const of = (c: Counts | null | undefined, key: string): number | null =>
  c && key in c ? c[key] : null;

/**
 * What a lift means, said in full, from the row itself.
 *
 * A bare "1.8x" invites the reader to supply the comparison, and the one they
 * supply is the market. The row carries the real one.
 */
const liftWhy = (r: PatternRow): string => {
  const hit = r.pattern_rate == null
    ? `an unmeasured share of ${num(r.sample)} observations`
    : `${share(r.pattern_rate)} of ${num(r.sample)} observations`;
  const base = r.baseline_rate == null
    ? "a baseline that could not be measured"
    : share(r.baseline_rate);
  const mark = r.positive_at == null ? "the positive mark"
    : `+${num(r.positive_at)}%`;
  return `${hit} reached ${mark} within ${r.horizon ?? "the recorded horizon"}`
    + `, against ${base} for ${r.baseline_is}.`;
};

/** One pattern row, spelled as the API sends it. Every name below is a
 *  column of `patterns`; a mismatch would render as a column of dashes, which
 *  is indistinguishable from the dash convention telling the truth. */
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
  /** What the rate is compared with. Sent on every row on purpose. */
  baseline_is: string;
  /** The move that counts as a positive outcome, as a percentage. */
  positive_at: number | null;
}

interface Doc extends Page<PatternRow> {
  ok: boolean;
  /** False when AUTONOMOUS_PATTERNS is off: nothing new is being mined. */
  enabled: boolean;
  why_off: string | null;
  note: string;
  /** The disclaimer the API puts on every document. Read with a fallback
   *  because an older server spelled it `shadow` and collided with a count --
   *  the one page that most needs the sentence must not be the one that
   *  loses it. */
  shadow_note: string;
  counts: Counts | null;
}

export default function PatternCandidates() {
  const [offset, setOffset] = useUrlNumber("offset", 0);

  // One read, one clock. The miner runs on the worker's schedule, so polling
  // faster than the aggregates move cannot change the answer.
  const live = useLive<Doc>(
    `${API}/candidates?limit=${LIMIT}${offset ? `&offset=${offset}` : ""}`,
    { interval: REFRESH.slow },
  );
  const d = live.data;

  return (
    <>
      <div className="page-head">
        <h1>Pattern Candidates</h1>
        <span className="sub">
          What the miner has found and nothing has yet proven. None of it is
          in use.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="gap-note">
        <b>Nothing on this page is a finding.</b> Every row is an association
        a miner noticed in this bot's own records. None of them may influence
        anything until it has held up on observations it was not discovered
        from <b>and</b> an operator has switched it on — two separate gates,
        and a row on this page has passed neither.
        <ul>
          <li>
            {d?.note
              ?? "found, not yet proven: none of these may influence anything until it has held up on observations it was not discovered from, and an operator has switched it on"}
          </li>
          <li>
            {d?.shadow_note
              ?? "a pattern is a measured association over past observations, never a forecast; only an ACTIVE pattern may contribute evidence to a decision, and only an operator can make one ACTIVE"}
          </li>
        </ul>
      </div>

      {d && d.enabled === false && (
        <div className="gap-note">
          <b>Pattern mining is switched off.</b>{" "}
          {d.why_off
            ?? "AUTONOMOUS_PATTERNS is off, so nothing new is being mined."}{" "}
          Nothing below is being measured or re-measured right now. The rows
          are the state the miner left behind, and the ages on them are how
          long ago that was.
        </div>
      )}

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat
          label="Waiting on evidence"
          big
          value={<Metric value={d?.total} />}
          hint="discovered, candidate and validating together"
        />
        {STAGES.map(([s, why]) => (
          <Stat key={s} label={words(s)}
                value={<Metric value={of(d?.counts, s)} />} hint={why} />
        ))}
        <Stat
          label="Validated"
          value={<Metric value={of(d?.counts, "VALIDATED")} />}
          hint="held up on its holdout — and still switched off until an operator says otherwise"
        />
        <Stat
          label="Active"
          value={<Metric value={of(d?.counts, "ACTIVE")} />}
          hint="the only status anything in the product is allowed to read"
        />
      </div>

      <div className="filters">
        <span className="note">
          Newest evidence first: the patterns with the most observations
          behind them are at the top, which is not the same as the best ones.
        </span>
        <span className="spacer" />
        <Pager offset={offset} limit={LIMIT} total={d?.total} onOffset={setOffset} />
      </div>

      <Panel
        title="Waiting on evidence"
        note="Every figure here carries the sample it came from, because a rate without one is a sentence with no subject."
      >
        <Body live={live} rows={8}>
          {(doc) => (
            <Rows
              doc={doc}
              empty={
                <div className="empty-explained">
                  <span className="empty-title">
                    No pattern is waiting on evidence.
                  </span>
                  <p>
                    {doc.why
                      ?? "Nothing has been recorded here yet."}
                  </p>
                  <p className="muted">
                    <b>This is not a quiet market.</b> An empty table here
                    means the miner has not run, or that everything it looked
                    at fell short of the evidence floor — which is the floor
                    working, not a fault. Both are ordinary, and neither says
                    anything about what the wallets did.
                  </p>
                </div>
              }
            >
              {(rows) => (
                <>
                  <Table
                    dense
                    head={[
                      "Pattern", "On", "Status", "Quality", "Sample",
                      "Holdout", "Lift", "Coverage", "First seen", "Last seen",
                    ]}
                    rows={rows.map((r) => [
                      <span key="n">
                        <Link className="entity" to={detail(r.pattern_key)}
                              title={r.description}>
                          {r.name}
                        </Link>
                        <em className="muted small"> v{num(r.version)}</em>
                        <div className="muted small">
                          {r.predicates.length
                            ? r.predicates.map((p) => words(p)).join(" + ")
                            : "no predicates recorded — a gap in the miner, not a pattern that matches everything"}
                        </div>
                      </span>,
                      <span key="on" className="small"
                            title={`family ${words(r.family)}`}>
                        {words(r.entity_type)}
                        {r.chain ? <> <Chain chain={r.chain} /></> : null}
                      </span>,
                      <Badge key="st" tone={STATUS_TONE[r.status] ?? "muted"}
                             title={r.status_why ?? undefined}>
                        {words(r.status)}
                      </Badge>,
                      <Badge key="q" tone={QUALITY_TONE[r.quality] ?? "muted"}
                             title={QUALITY_WHY[r.quality]
                               ?? "A quality band this page has not been taught. Shown as sent."}>
                        {words(r.quality, "no band")}
                      </Badge>,
                      // The sample is the figure every other figure on the
                      // row depends on, so it is never a bare number: under
                      // the floor it says so in the cell.
                      r.sample == null ? (
                        <Metric key="s" value={null} missing="not_measured" />
                      ) : (
                        <Sample key="s" n={r.sample}
                                meaningful={r.quality !== "INSUFFICIENT"} />
                      ),
                      // A holdout of zero is the headline of this page: the
                      // pattern has been measured on nothing it was not
                      // discovered from. It is said in words, not left as a 0
                      // in a numeric column.
                      r.holdout_sample == null ? (
                        <Metric key="h" value={null} missing="not_measured" />
                      ) : r.holdout_sample === 0 ? (
                        <span key="h" className="warn small"
                              title="Nothing has been held back from discovery yet, so this pattern has never been tested on anything it did not come from.">
                          none yet
                        </span>
                      ) : (
                        <span key="h"
                              title={r.holdout_rate == null
                                ? "Held back from discovery; the outcome on it has not been measured yet."
                                : `${share(r.holdout_rate)} of the held-back observations reached the mark.`}>
                          {num(r.holdout_sample)}
                        </span>
                      ),
                      r.lift == null ? (
                        <Metric key="l" value={null} missing="not_measured" />
                      ) : (
                        <span key="l"
                              className={r.quality === "INSUFFICIENT" ? "muted" : ""}
                              title={liftWhy(r)}>
                          {r.lift.toFixed(2)}×
                        </span>
                      ),
                      <span key="cv" title={r.population == null
                        ? "The population it was measured against was not recorded."
                        : `of ${num(r.population)} subjects in the window`}>
                        <Metric value={r.coverage} missing="not_measured"
                                format={share} />
                      </span>,
                      <span key="fs" title={r.first_seen ? stamp(r.first_seen) : undefined}>
                        {r.first_seen
                          ? `${ago(r.first_seen)} ago`
                          : <Metric value={null} missing="unknown" />}
                      </span>,
                      <span key="ls" title={r.last_seen ? stamp(r.last_seen) : undefined}>
                        {r.last_seen
                          ? `${ago(r.last_seen)} ago`
                          : <Metric value={null} missing="unknown" />}
                      </span>,
                    ])}
                  />
                  <p className="col-note">
                    Every rate and lift above is measured against{" "}
                    {rows[0].baseline_is}
                    {rows[0].positive_at == null
                      ? ""
                      : `, counting a move of +${num(rows[0].positive_at)}% or better as the outcome`}
                    . A lift of 1.00× is a pattern doing exactly as well as
                    that comparison group, which is the same as no pattern.
                  </p>
                </>
              )}
            </Rows>
          )}
        </Body>
      </Panel>

      <p className="col-note">
        There is no switch on this page. A pattern is promoted from its own
        page, only once it is VALIDATED, and only with a typed reason recorded
        against it — who decided and why is the point of the record, and a
        button here would skip both gates at once.
      </p>
    </>
  );
}

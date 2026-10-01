// Every pattern the miner has ever written down, with the evidence beside it.
//
// This page exists because the ledger's dangerous row is the one that reads
// well. A combination seen six times with a lift of 3.1 and a combination seen
// six hundred times with a lift of 1.4 render as the same two numbers, and the
// six-observation row is the one that looks better -- so the sample, the
// holdout sample and the measured quality band travel in the SAME cell as the
// figure they qualify, never on a detail page somebody may not open.
//
// What this page must never be read as saying:
//
//   * That a pattern forecasts anything. It is an association measured over
//     observations that have already happened and been graded. `shadow_note`
//     is the server's own sentence on this and it is printed at the top, not
//     tucked into a tooltip.
//   * That the comparison is the market. It is not: the baseline is what the
//     bot's OTHER alerts in the same window did, and `baseline_is` says so
//     beside the rate columns. A reader who assumes "market" reads a lift of
//     2.0 as a claim this project cannot make.
//   * That a blank lift is a bad lift. A pattern with nothing graded behind it
//     has no measured lift at all, and that renders as UNKNOWN. Zero would be
//     a claim; a bare dash would be an ambiguity.
//   * That a status is a verdict. Only ACTIVE may contribute evidence to a
//     decision, and only an operator can make one ACTIVE. Everything else on
//     this page is research.
//
// One read, one clock: the list route already carries its own vocabulary, its
// counts and its note, so there is nothing here worth a second `useLive`.

import { Link } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { Segmented } from "../components/Segmented";
import { useLive } from "../lib/refresh";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Chain, Freshly, Metric, NoteTip, Panel, Sample, Stat, Table,
  ago, num, stamp,
} from "../lib/ui";
import { Rows, options, words, type Counts, type Page } from "./AutonomousCommon";

/** The API base, under the prefix `lib/api.ts` already adds. NOT the
 *  autonomous engine's — the two layers are separate routers on purpose. */
const API = "/patterns";
/** Where this layer's pages live in the dashboard. */
const PAGES = "/admin/patterns";

const PAGE = 50;
const FILTER_KEYS = ["status", "family", "entity_type", "quality", "chain"] as const;
const FILTER_LABELS = { entity_type: "entity", quality: "evidence" };

/** Fallbacks only. Every one of these lists arrives on the document, and the
 *  server's copy wins — a word added in `contract.py` must appear here without
 *  a frontend change, or a filter starts hiding the rows it was opened to find. */
const STATUSES = ["DISCOVERED", "CANDIDATE", "VALIDATING", "VALIDATED",
                  "ACTIVE", "DEGRADED", "RETIRED"];
const FAMILIES = ["WALLET", "FUNDING", "DEPLOYER", "TOKEN", "CLUSTER",
                  "TEMPORAL", "OUTCOME"];
const ENTITY_TYPES = ["wallet", "token", "deployer", "cluster"];
const QUALITIES = ["HIGH", "MEDIUM", "LOW", "INSUFFICIENT"];

/** What `ledger.page` will sort on. Anything else falls back to lift server-side. */
const ORDERS: [string, string][] = [
  ["lift", "Lift"],
  ["sample", "Sample"],
  ["recent", "Last seen"],
  ["observations", "Observations"],
];

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// ACTIVE is the only word here that means "may be read by a decision", so it
// is the only one coloured like a conclusion. DEGRADED is amber because it is
// the one that used to be true and has stopped being.
const STATUS_TONE: Record<string, Tone> = {
  DISCOVERED: "muted",
  CANDIDATE: "info",
  VALIDATING: "info",
  VALIDATED: "info",
  ACTIVE: "ok",
  DEGRADED: "warn",
  RETIRED: "muted",
};

// Deliberately no red. LOW and INSUFFICIENT are the COMMON answers from a
// layer that measures its own evidence honestly, not faults to go and fix, and
// painting them as failures would send an operator hunting a correct result.
const QUALITY_TONE: Record<string, Tone> = {
  HIGH: "ok",
  MEDIUM: "info",
  LOW: "muted",
  INSUFFICIENT: "muted",
};

const QUALITY_WHY: Record<string, string> = {
  HIGH: "A large sample that also held up on observations it was not discovered from.",
  MEDIUM: "Enough observations for the lift to mean something, without a holdout behind it.",
  LOW: "Measured, but on too little — or it describes so much of the window that the rate is not about the pattern.",
  INSUFFICIENT: "Under the evidence floor. The figures on this row are arithmetic, not a finding.",
};

/** One pattern row, spelled as the SQL column it comes from. */
interface PatternRow {
  pattern_key: string;
  version: number;
  family: string | null;
  entity_type: string | null;
  chain: string | null;
  name: string;
  description: string | null;
  predicates: string[];
  status: string;
  quality: string | null;
  first_seen: number | null;
  last_seen: number | null;
  observations: number | null;
  sample: number | null;
  positive: number | null;
  negative: number | null;
  /** A fraction, 0–1. The share of this pattern's graded observations that
   *  reached `positive_at`. */
  pattern_rate: number | null;
  /** The same fraction over everything else in the window. See `baseline_is`. */
  baseline_rate: number | null;
  /** pattern_rate ÷ baseline_rate. null when either side was never measured. */
  lift: number | null;
  /** A fraction, 0–1: how much of the mined population this describes. */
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
  /** The server's own sentence naming what the rate is compared against. */
  baseline_is: string;
  /** The percentage move that counts as a positive outcome, e.g. 25. */
  positive_at: number | null;
}

interface Doc extends Page<PatternRow> {
  enabled: boolean;
  why_off: string | null;
  note: string;
  /** The disclaimer that travels on every document in this layer. */
  shadow_note?: string | null;
  counts: Counts | null;
  statuses: string[];
  families: string[];
  qualities: string[];
  entity_types: string[];
}

/** A fraction rendered as a percentage, or the reason there is no fraction. */
const Rate = ({ v, digits = 0 }: { v: number | null; digits?: number }) => (
  <Metric value={v} format={(x) => `${(x * 100).toFixed(digits)}%`} />
);

export default function PatternList() {
  const [status, setStatus] = useUrlState<string>("status", "");
  const [family, setFamily] = useUrlState<string>("family", "");
  const [entityType, setEntityType] = useUrlState<string>("entity_type", "");
  const [quality, setQuality] = useUrlState<string>("quality", "");
  const [order, setOrder] = useUrlState<string>("order", "lift");
  const [chain] = useUrlState<string>("chain", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (status) q.set("status", status);
  if (family) q.set("family", family);
  if (entityType) q.set("entity_type", entityType);
  if (quality) q.set("quality", quality);
  if (chain) q.set("chain", chain);
  if (order) q.set("order", order);
  if (offset) q.set("offset", String(offset));

  const live = useLive<Doc>(`${API}?${q}`, { interval: 60 });
  const d = live.data;

  // Taken from a row rather than hard-coded, so the sentence beside the rates
  // is the one the server actually stamped on them. If there are no rows there
  // is no rate on screen either, and the fallback is only a header line.
  const first = d?.rows?.[0];
  const baselineIs = first?.baseline_is
    ?? "other alerts in the same window, not the market";
  const positiveAt = first?.positive_at ?? null;

  return (
    <>
      <div className="page-head">
        <h1>Patterns</h1>
        <span className="sub">
          Combinations that recurred in this bot's own records, each shown with
          the evidence it rests on.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live} rows={12}>
        {(doc) => (
          <>
            <div className="gap-note">
              <b>Nothing on this page is a forecast.</b>{" "}
              {doc.shadow_note
                ?? "A pattern is a measured association over past observations, "
                 + "never a prediction; only an ACTIVE pattern may contribute "
                 + "evidence to a decision, and only an operator can make one "
                 + "ACTIVE."}
            </div>

            {doc.enabled === false && (
              <div className="gap-note">
                <b>The pattern miner is switched off.</b>{" "}
                {doc.why_off
                  ?? "Nothing new is being mined. What follows is what was recorded before it stopped."}{" "}
                The rows below are real and are not moving.
              </div>
            )}

            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat
                label="Matching"
                big
                value={<Metric value={doc.total} />}
                hint="for these filters"
              />
              {(doc.statuses?.length ? doc.statuses : STATUSES).map((s) => (
                <Stat
                  key={s}
                  label={words(s)}
                  value={<Metric value={doc.counts && Object.keys(doc.counts).length > 0
                      ? (doc.counts[s] ?? 0) : null} />}
                  to={`${PAGES}/all?status=${s}${chain ? `&chain=${chain}` : ""}`}
                  hint={
                    s === "ACTIVE" ? "switched on by an operator"
                      : s === "VALIDATED" ? "held up on a holdout, not switched on"
                        : s === "DEGRADED" ? "was good, has stopped being"
                          : s === "RETIRED" ? "kept as a record, read by nothing"
                            : "found, not yet proven"
                  }
                />
              ))}
            </div>

            <div className="filters">
              <Segmented
                label="Status"
                value={status}
                onChange={setStatus}
                options={options(doc.statuses, STATUSES)}
                title="A pattern cannot skip a state. Only ACTIVE may be read by anything that decides anything."
              />
              <span className="filter-group">
                <label htmlFor="pat-family">Family</label>
                <select id="pat-family" value={family}
                        onChange={(e) => setFamily(e.target.value)}>
                  <option value="">All families</option>
                  {(doc.families?.length ? doc.families : FAMILIES).map((f) => (
                    <option key={f} value={f}>{words(f)}</option>
                  ))}
                </select>
              </span>
              <span className="filter-group">
                <label htmlFor="pat-entity">Entity</label>
                <select id="pat-entity" value={entityType}
                        onChange={(e) => setEntityType(e.target.value)}>
                  <option value="">All entities</option>
                  {(doc.entity_types?.length ? doc.entity_types : ENTITY_TYPES).map((t) => (
                    <option key={t} value={t}>{words(t)}</option>
                  ))}
                </select>
              </span>
              <span className="filter-group">
                <label htmlFor="pat-quality">Evidence</label>
                <select id="pat-quality" value={quality}
                        onChange={(e) => setQuality(e.target.value)}>
                  <option value="">Any evidence band</option>
                  {(doc.qualities?.length ? doc.qualities : QUALITIES).map((qu) => (
                    <option key={qu} value={qu}>{words(qu)}</option>
                  ))}
                </select>
              </span>
              <span className="filter-group">
                <label htmlFor="pat-order">Order</label>
                <select id="pat-order" value={order}
                        onChange={(e) => setOrder(e.target.value)}>
                  {ORDERS.map(([v, label]) => (
                    <option key={v} value={v}>{label}</option>
                  ))}
                </select>
              </span>
              <ChainTabs />
              <span className="spacer" />
              <ClearFilters keys={FILTER_KEYS} labels={FILTER_LABELS} />
              <Pager offset={offset} limit={PAGE} total={doc.total}
                     onOffset={setOffset} />
            </div>

            <Panel
              title="All patterns"
              note={doc.note}
              actions={
                <NoteTip
                  text={
                    <>
                      Every rate and every lift on this page is measured against{" "}
                      <b>{baselineIs}</b>.
                      {positiveAt != null && (
                        <> A positive outcome means the subject was up at least{" "}
                          {positiveAt}% at the row's horizon.</>
                      )}{" "}
                      A row's sample is how many graded observations sit behind
                      those figures, and its holdout is how many of them the
                      pattern was never fitted to.
                    </>
                  }
                />
              }
            >
              <Rows
                doc={doc}
                empty={
                  <div className="empty-explained">
                    <span className="empty-title">
                      No pattern matches these filters.
                    </span>
                    <p>
                      <b>This is not evidence that there is nothing to find.</b>{" "}
                      Mining only writes down a combination that cleared the
                      evidence floor, and most combinations are coincidence and
                      are refused on purpose.
                    </p>
                    <p className="muted">
                      {doc.why
                        ?? "Nothing has been recorded here yet — on a new install that means the miner has not run."}
                    </p>
                    {/* BOTH OF THESE WENT TO NotFound. `/patterns/lab`
                        and `/patterns/health` exist as API routes and no
                        page was ever built for either, so the empty
                        state -- the one moment somebody needs a way
                        forward -- offered two dead ends. These two are
                        registered routes. */}
                    <div className="page-actions">
                      <Link className="button-link primary"
                            to={`${PAGES}/candidates`}>
                        Candidates
                      </Link>
                      <Link className="button-link" to={`${PAGES}/foundation`}>
                        Foundation
                      </Link>
                    </div>
                  </div>
                }
              >
                {(rows) => (
                  <Table
                    dense
                    head={[
                      "Pattern",
                      "Status",
                      "Evidence",
                      "Lift",
                      <span key="r" title={`Compared against ${baselineIs}.`}>
                        Rate vs baseline
                      </span>,
                      <span key="s" title="Graded observations behind the rate. A figure without one is arithmetic, not a finding.">
                        Sample
                      </span>,
                      <span key="h" title="Observations the pattern was never fitted to. Zero means it has not been tested out of sample.">
                        Holdout
                      </span>,
                      "Coverage",
                      "Horizon",
                      "Last seen",
                    ]}
                    rows={rows.map((r) => [
                      <span key="n">
                        <Link
                          className="entity"
                          to={`${PAGES}/detail?pattern_key=${encodeURIComponent(r.pattern_key)}`}
                          title={r.description ?? r.name}
                        >
                          {r.name}
                        </Link>
                        <br />
                        <em className="muted small">
                          {words(r.family, "no family")} ·{" "}
                          {words(r.entity_type, "no entity")}
                          {r.chain ? <> · <Chain chain={r.chain} /></> : null}
                          {r.version > 1 ? ` · v${r.version}` : ""}
                        </em>
                      </span>,
                      <Badge key="st" tone={STATUS_TONE[r.status] ?? "muted"}
                             title={r.status_why ?? undefined}>
                        {words(r.status, "no status")}
                      </Badge>,
                      <Badge key="q" tone={QUALITY_TONE[r.quality ?? ""] ?? "muted"}
                             title={QUALITY_WHY[r.quality ?? ""]
                               ?? "No evidence band was recorded for this pattern."}>
                        {words(r.quality, "not banded")}
                      </Badge>,
                      // Never 0 and never a bare dash: a pattern with nothing
                      // graded behind it has no measured lift at all, and
                      // saying UNKNOWN is the only honest answer.
                      <span key="l" title={r.lift == null
                        ? "Nothing graded behind this pattern yet, so no lift has been measured. This is not a lift of zero."
                        : `${r.lift.toFixed(2)}× the rate of ${baselineIs}.`}>
                        <Metric value={r.lift} format={(x) => `${x.toFixed(2)}×`} />
                      </span>,
                      <span key="r" title={`Baseline is ${baselineIs}.`}>
                        <Rate v={r.pattern_rate} />
                        <em className="muted small"> vs </em>
                        <Rate v={r.baseline_rate} />
                      </span>,
                      // The quality band IS the server's measured verdict on
                      // whether this sample is enough, so the thin flag reads
                      // from it rather than from a threshold invented here.
                      r.sample == null ? (
                        <Metric key="s" value={null} />
                      ) : (
                        <span key="s" title={`${num(r.positive)} positive, ${num(r.negative)} negative${
                          r.population != null ? ` · mined from a population of ${num(r.population)}` : ""}`}>
                          <Sample n={r.sample}
                                  meaningful={r.quality !== "INSUFFICIENT"} />
                        </span>
                      ),
                      <span key="h" title={r.holdout_sample
                        ? "Measured on observations this pattern was not discovered from. The holdout is split by entity."
                        : "Never tested out of sample. Everything it claims comes from the observations it was found in."}>
                        <Metric value={r.holdout_sample} />
                        {r.holdout_rate != null && (
                          <em className="muted small">
                            {" "}at <Rate v={r.holdout_rate} />
                          </em>
                        )}
                      </span>,
                      <span key="c" title="How much of the mined population this pattern describes. Near-everything or near-nothing means the rate is not about the pattern.">
                        <Rate v={r.coverage} digits={1} />
                      </span>,
                      <span key="hz" className="small">
                        {words(r.horizon, "no horizon")}
                      </span>,
                      <span key="ls" title={r.last_seen
                        ? `last observed ${stamp(r.last_seen)}${
                          r.first_seen ? ` · first ${stamp(r.first_seen)}` : ""}`
                        : "never observed"}>
                        {r.last_seen ? `${ago(r.last_seen)} ago`
                          : <span className="muted">never observed</span>}
                      </span>,
                    ])}
                  />
                )}
              </Rows>
            </Panel>

            <p className="col-note">
              Rates and lifts here are measured against {baselineIs}
              {positiveAt != null
                ? `, with a positive outcome meaning the subject was up at least ${positiveAt}% at the row's horizon`
                : ""}
              . A high lift on six observations is not a better finding than a
              modest one on six hundred — read the sample before the figure.
            </p>
          </>
        )}
      </Body>
    </>
  );
}

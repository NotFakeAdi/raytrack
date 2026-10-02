// Things an entity did that its OWN record does not explain.
//
// This page exists so that "unusual" can be read as unusual and nothing more.
// An anomaly is not a finding, not a warning and not a verdict: a wallet
// trading eighty times its usual size might be a fund rebalancing, a new
// owner, or nothing at all, and the only honest thing this table can say is
// that the row does not look like the rest of that entity's record. The
// subtitle, the empty state and the note under the table all say it, because
// a screen full of red-looking rows teaches the opposite lesson faster than a
// sentence at the bottom can unteach it.
//
// Two things must never be implied here.
//
// **The comparison is the entity against ITSELF.** Not the market, not the
// population, not a global cutoff. `baseline` is the median of that entity's
// own earlier rows, so a $50,000 buy is routine for one wallet and
// unprecedented for another. The column header, the bar above the table and
// the note below all name the comparison, because a reader who has not been
// told what a baseline is will assume it is the market.
//
// **A sigma is not a percentage.** `deviation` is (observed − median) ÷ MAD
// scale — median absolute deviation, chosen because one $400,000 buy moves a
// mean enough to hide itself inside it. Rendering it as a bare number invites
// it to be read as a percent change, so it carries its unit and its
// arithmetic on hover, and the threshold it had to clear is printed above the
// table rather than left as a thing the reader must trust.
//
// The unit of `baseline` and `observed` belongs to the KIND, not to the
// column: POSITION_SIZE is dollars, ACTIVITY_CADENCE is seconds between
// actions, SYNCHRONISED_ENTRY is a count of wallets. One formatter for the
// whole column would print a dollar sign over a gap in seconds, so a kind
// this page has not been taught renders as the recorded number with its
// sentence beside it, never as money.

import { Link } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { Segmented, type SegOption } from "../components/Segmented";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import {
  Body, Chain, Freshly, Metric, Panel, Sample, Stat, Table, TokenLink,
  WalletLink, ago, num, short, stamp, usd,
} from "../lib/ui";
import { DataFlag, Rows, options, words, type Counts, type Page } from "./AutonomousCommon";

/** The patterns API, under the base `lib/api.ts` already prefixes. */
const API = "/patterns";
/** Where the patterns pages live, for links between them. */
const PAGES = "/admin/patterns";

const PAGE = 100;
const FILTER_KEYS = ["chain", "entity_type", "kind"] as const;
const FILTER_LABELS = { entity_type: "entity", kind: "anomaly kind" };

/** Fallback only. The route sends `kinds` and the server's copy wins, so a
 *  kind added in `contract.py` appears here without a frontend change. */
const KINDS = [
  "POSITION_SIZE", "ENTRY_TIMING", "ACTIVITY_CADENCE", "HOLDING_PERIOD",
  "SYNCHRONISED_ENTRY",
];

/** This route sends no entity vocabulary, so this mirrors `contract.ENTITIES`
 *  — the one list on this page with no server copy behind it. */
const ENTITIES = ["wallet", "token", "deployer", "cluster"];

/** The arithmetic the writer kept, so a row can show its own working. */
interface Evidence {
  sample?: number | null;
  baseline?: number | null;
  /** The MAD scale one sigma is worth for this entity. */
  scale?: number | null;
  observed?: number | null;
  deviation?: number | null;
}

interface AnomalyRow {
  id: number;
  anomaly_key: string;
  chain: string;
  entity_type: string;
  entity_id: string;
  kind: string;
  ts: number;
  /** The median of this entity's own earlier rows. Never the population's. */
  baseline: number | null;
  observed: number | null;
  /** Robust sigmas: (observed − baseline) ÷ scale. Not a percentage. */
  deviation: number | null;
  /** How many earlier rows the baseline was built from. */
  sample: number | null;
  data_state: string | null;
  why: string | null;
  evidence: Evidence | null;
  investigation_id: number | null;
  created_at: number;
}

interface Doc extends Page<AnomalyRow> {
  enabled: boolean;
  why_off: string | null;
  note: string;
  /** The disclaimer every patterns document carries. Surfaced, not hidden. */
  shadow_note: string;
  /** By kind, over the whole table — not over these filters. */
  counts: Counts | null;
  kinds: string[];
  /** Earlier observations an entity needs before it has a baseline at all. */
  min_sample: number | null;
  /** How far from its own median a row must be to be recorded. */
  sigma: number | null;
}

/** Seconds as the gap a person reads: 45s, 12m, 3h, 2d. */
const gap = (s: number): string => {
  const a = Math.abs(s);
  if (a < 60) return `${Math.round(a)}s`;
  if (a < 3600) return `${Math.round(a / 60)}m`;
  if (a < 86400) return `${Math.round(a / 3600)}h`;
  return `${Math.round(a / 86400)}d`;
};

/** What each kind's numbers actually measure. Only the kinds a writer in
 *  `autonomous/patterns/anomalies.py` produces are here: ENTRY_TIMING and
 *  HOLDING_PERIOD are vocabulary with no writer yet, and guessing their unit
 *  would put a unit on the screen that nothing in the store supports. */
const UNIT: Record<string, { format: (v: number) => string; what: string }> = {
  POSITION_SIZE: { format: usd, what: "the size of one trade, in dollars" },
  ACTIVITY_CADENCE: { format: gap, what: "the gap between two actions" },
  SYNCHRONISED_ENTRY: {
    format: (v) => num(v),
    what: "wallets that bought inside one window",
  },
};

/** One of the two numbers a row compares, in the unit its kind measures in. */
function Amount({ value, kind }: { value: number | null; kind: string }) {
  if (value == null) return <Metric value={null} />;
  const u = UNIT[kind];
  if (!u)
    return (
      <span className="mono" title={
        "This page has not been taught what this kind measures, so the number "
        + "is shown exactly as recorded. The row's own sentence says what was "
        + "compared."}>
        {num(value, 2)}
      </span>
    );
  return <span title={u.what}>{u.format(value)}</span>;
}

/** Robust sigmas, carrying the arithmetic that produced them.
 *
 *  A bare "18" in this column is read as a percentage within a day of anyone
 *  using the page, so the unit is on the number and the working is on hover:
 *  a sigma here is a median absolute deviation, not a standard deviation and
 *  not a percent change. */
function Deviation({ row, sigma }: { row: AnomalyRow; sigma: number | null }) {
  if (row.deviation == null) return <Metric value={null} />;
  const d = row.deviation;
  const scale = row.evidence?.scale;
  const title = [
    `${d.toFixed(2)} robust sigmas from this entity's own median`,
    "— (observed − median) ÷ scale, where the scale is the median absolute",
    "deviation of its earlier rows. This is not a percentage and not a",
    "standard deviation.",
    scale == null ? "" : ` One sigma here is ${num(scale, 2)}.`,
    sigma == null ? "" : ` A row is only recorded past ${sigma}σ.`,
  ].join(" ");
  return (
    <span className="mono" title={title}>
      {d > 0 ? "+" : "−"}{Math.abs(d).toFixed(1)}σ
    </span>
  );
}

/** Whatever the row is about, as a link to the page that already owns it.
 *
 *  A deployer is a wallet address and has a wallet page; a token has its own.
 *  Anything else is shown as an address with its type named rather than
 *  linked somewhere that does not hold it. */
function Entity({ row }: { row: AnomalyRow }) {
  if (!row.entity_id)
    return <span className="muted">no entity recorded</span>;
  const t = (row.entity_type ?? "").toLowerCase();
  const link =
    t === "wallet" || t === "deployer" ? (
      <WalletLink chain={row.chain} address={row.entity_id} from="anomalies" />
    ) : t === "token" ? (
      <TokenLink chain={row.chain} token={row.entity_id} />
    ) : (
      <span className="mono" title={`${words(t, "entity")} ${row.entity_id}`}>
        {short(row.entity_id, 6, 4)}
      </span>
    );
  return (
    <span>
      {link} <em className="muted small">{words(row.entity_type, "unknown type")}</em>
    </span>
  );
}

export default function PatternAnomalies() {
  const [chain] = useUrlState<string>("chain", "");
  const [entityType, setEntityType] = useUrlState<string>("entity_type", "");
  const [kind, setKind] = useUrlState<string>("kind", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (chain) q.set("chain", chain);
  if (entityType) q.set("entity_type", entityType);
  if (kind) q.set("kind", kind);
  if (offset) q.set("offset", String(offset));

  const live = useLive<Doc>(`${API}/anomalies?${q}`, { interval: REFRESH.active });
  const d = live.data;

  // `counts_by_kind` answers {} when the query failed, and {} is not "none of
  // any kind". Anything derived from it is skipped rather than shown as zero.
  const counts = d?.counts && Object.keys(d.counts).length ? d.counts : null;
  const kinds = d?.kinds?.length ? d.kinds : KINDS;
  const min = d?.min_sample ?? null;

  // A filter that can only ever return an empty list is offered with the
  // reason it would, not as a button that quietly does nothing.
  const kindOptions: SegOption[] = [
    ["", "ALL"],
    ...kinds.map((k): SegOption => [
      k,
      words(k).toUpperCase(),
      counts && (counts[k] ?? 0) === 0
        ? "nothing has ever been recorded under this kind, so this filter can only return an empty list"
        : undefined,
    ]),
  ];

  return (
    <>
      <div className="page-head">
        <h1>Anomalies</h1>
        <span className="sub">
          {d?.note
            ?? "Unusual for this entity, measured against its own history — an "
            + "anomaly is a reason to look, never a verdict."}
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      {d?.enabled === false && (
        <div className="gap-note">
          <b>Pattern mining is switched off.</b>{" "}
          {d.why_off ?? "Nothing new is being recorded."} Every row below is
          what the last pass left behind — real, and not moving.
        </div>
      )}

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="Matching" big value={<Metric value={d?.total} />}
              hint="for these filters" />
        <Stat
          label="Threshold"
          value={<Metric value={d?.sigma} format={(v) => String(v)} suffix="σ" />}
          hint="how far from its own median a row must be to be recorded"
        />
        <Stat
          label="Baseline floor"
          value={<Metric value={min} />}
          hint="earlier observations an entity needs before anything about it can be called unusual"
        />
        {kinds.map((k) => (
          <Stat
            key={k}
            label={words(k)}
            value={<Metric value={counts ? (counts[k] ?? 0) : null} />}
            to={`${PAGES}/anomalies?kind=${k}${chain ? `&chain=${chain}` : ""}`}
            hint="all chains, all time"
          />
        ))}
      </div>

      <div className="filters">
        <Segmented label="Kind" value={kind} onChange={setKind}
                   options={kindOptions} />
        <Segmented label="Entity" value={entityType} onChange={setEntityType}
                   options={options(undefined, ENTITIES)} />
        <ChainTabs />
        <span className="spacer" />
        <ClearFilters keys={FILTER_KEYS} labels={FILTER_LABELS} />
        <Pager offset={offset} limit={PAGE} total={d?.total} onOffset={setOffset} />
      </div>

      <Panel
        title="Unusual against its own record"
        note={"Baseline is this entity's own median, never the market and never "
          + "the population. Deviation is in robust sigmas from that median, "
          + "and the sample beside it is how many of its earlier rows the "
          + "median was built from."}
      >
        <Body live={live} rows={10}>
          {(doc) => (
            <Rows
              doc={doc}
              empty={
                <div className="empty-explained">
                  <span className="empty-title">
                    No anomaly matches these filters.
                  </span>
                  <p>
                    <b>This is not a clean bill of health.</b> {doc.note} An
                    empty list here means nothing cleared the bar, not that
                    every entity behaved.
                  </p>
                  <p className="muted">
                    {doc.why
                      ?? "Nothing has been recorded under these filters yet."}{" "}
                    An entity needs {min === null ? "a minimum number of" : min}{" "}
                    earlier observations before it has a baseline at all, and the new
                    one has to sit {d?.sigma == null ? "several" : d.sigma}{" "}
                    robust sigmas from its own median — so a quiet table is the
                    normal state of this page.
                  </p>
                  <div className="page-actions">
                    <Link className="button-link primary" to={`${PAGES}`}>
                      Patterns overview
                    </Link>
                    <Link className="button-link" to={`${PAGES}/archetypes`}>
                      Archetypes
                    </Link>
                  </div>
                </div>
              }
            >
              {(rows) => (
                <Table
                  dense
                  head={[
                    "When",
                    "Entity",
                    "Chain",
                    "Kind",
                    <span key="b" title="The median of this entity's own earlier rows. Not the market, not the population.">
                      Baseline
                    </span>,
                    "Observed",
                    <span key="d" title="Robust sigmas from this entity's own median, computed with a median absolute deviation. Not a percentage.">
                      Deviation
                    </span>,
                    <span key="s" title="How many of this entity's earlier rows the baseline was built from.">
                      Sample
                    </span>,
                    "Why",
                  ]}
                  rows={rows.map((r) => [
                    <span key="w" title={`recorded ${stamp(r.created_at)}`}>
                      {ago(r.ts)} ago
                    </span>,
                    <Entity key="e" row={r} />,
                    <Chain key="c" chain={r.chain} />,
                    <span key="k" className="small">{words(r.kind)}</span>,
                    <Amount key="b" value={r.baseline} kind={r.kind} />,
                    <Amount key="o" value={r.observed} kind={r.kind} />,
                    <Deviation key="d" row={r} sigma={d?.sigma ?? null} />,
                    // The figure and its evidence never separate: a 60x
                    // departure from eight observations and the same departure
                    // from six hundred are different claims, and only the
                    // sample beside it tells them apart.
                    r.sample == null ? (
                      <Metric key="s" value={null} missing="not_measured" />
                    ) : (
                      <span key="s">
                        <Sample n={r.sample}
                                meaningful={min === null || r.sample >= min} />
                        {r.data_state && r.data_state !== "COMPUTED" ? (
                          <> <DataFlag state={r.data_state} note={r.why} /></>
                        ) : null}
                      </span>
                    ),
                    <span key="y" className="small">
                      {r.why ?? (
                        <span className="muted">
                          recorded with no sentence — that is a gap in the
                          writer, not a reason
                        </span>
                      )}
                      {/* NO LINK HERE, AND THAT IS THE ACCURATE STATE.
                          `entity_anomalies.investigation_id` is a column
                          with no writer: `anomalies._store` is the only
                          INSERT and it does not set one, and nothing
                          anywhere stamps an anomaly with an
                          investigation afterwards. So this branch could
                          never render -- a link that looks like a
                          missing value when the truth is that anomalies
                          are not handed to the engine at all. A control
                          that cannot fire must not exist
                          (`services.md`); when a writer appears, so can
                          the link. */}
                    </span>,
                  ])}
                />
              )}
            </Rows>
          )}
        </Body>
      </Panel>

      <p className="col-note">
        An anomaly is a departure from an entity's own rhythm and nothing more:
        it says this does not look like the rest of the record, and an
        investigation decides why. Nothing here predicts anything.
        {d?.shadow_note ? ` ${d.shadow_note}.` : ""}
      </p>
    </>
  );
}

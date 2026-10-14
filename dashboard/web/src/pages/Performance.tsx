// Does the Signal Score actually work? Measured, never assumed.
//
// The score is an ordering built from weights somebody chose. Whether that
// ordering holds is an empirical question, and until there are enough measured
// alerts in each band the honest answer is that we do not know yet -- which is
// what this page says, rather than drawing a confident line through four
// points.
//
// ONE question, ONE horizon at a time. The page used to open on the score
// bands, then every signal at every horizon flattened into one long table,
// then a chart pinned to 24h whatever horizon was selected -- three answers at
// three granularities before the reader had decided what they were asking.
// The breakdown is still here, one click away, and it follows the horizon.

import { HBars } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import { useNavigate } from "react-router-dom";
import {
  Body, Freshly, Panel, Sample, Signal, Table, Tabs, TokenLink, WalletLink,
  ago, num, pct, short, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { InsufficientBlock, PartialBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import Pager from "../components/Pager";
import { Segmented } from "../components/Segmented";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";

const HORIZONS = ["5m", "15m", "30m", "1h", "6h", "24h"] as const;
type H = (typeof HORIZONS)[number];

interface Rates {
  samples: number; meaningful: boolean; median_roi?: number; avg_roi?: number;
  positive_rate?: number; x2_rate?: number; x5_rate?: number; x10_rate?: number;
  best?: number; worst?: number;
}
interface Matrix {
  ok: boolean; days: number; horizons: string[];
  /** True when the window held more measurements than one read takes, so
   *  every rate below is over the most recent `cap` of them. A number
   *  computed over part of a set must not be printed as if it covered
   *  all of it. */
  capped?: boolean;
  cap?: number;
  capped_why?: string | null;
  matrix: Record<string, Record<string, Rates>>;
  coverage: Record<string, Record<string, number>>;
  totals: { kind: string; alerts: number; first_alert: number;
            last_alert: number }[];
  meaningful_sample: number;
  note: string;
}
interface Buckets {
  ok: boolean; horizon: string; measured: number;
  buckets: ({ band: string; low: number } & Rates)[];
  note: string;
}

/** One measured signal, as /alerts returns it. */
interface SignalRow {
  id: number; chain: string; token: string; symbol: string | null;
  alert_type: string; triggered_at: number; trigger_mcap: number | null;
  peak_roi_pct: number | null; max_drawdown_pct: number | null;
  performance: Record<string, number | null>;
  intel: { signal_score: number | null; signal_band: string | null } | null;
  lead_wallet: { wallet: string; buy_usd: number | null; labels: string[] } | null;
}
const DRILL = 25;

const rate = (v?: number) => (v != null ? `${v.toFixed(0)}%` : "—");
const roi = (v?: number) => (v != null ? pct(v) : "—");

export default function Performance() {
  const [horizon, setHorizon] = useUrlState<H>("horizon", "24h", HORIZONS);
  const nav = useNavigate();
  const [drillOff, setDrillOff] = useUrlNumber("offset", 0);

  const [chain] = useUrlState<string>("chain", "");
  const [kind, setKind] = useUrlState<string>("type", "");
  const types = useLive<{ types: { type: string; n: number }[] }>(
    "/alerts/types", { interval: 600 });
  const bq = new URLSearchParams({ horizon, days: "90" });
  if (chain) bq.set("chain", chain);
  if (kind) bq.set("alert_type", kind);
  const b = useLive<Buckets>(`/performance/score?${bq}`,
                             { interval: REFRESH.historical });
  // By signal type, always shown (hardening brief, Part 24): "which signals
  // work" is the question, and it sat behind a toggle under the score bands.
  // THE CHAIN TAB REACHES THE MATRIX TOO. It narrowed the alert list
  // below and not this table, so one page showed a matrix over every chain
  // above a list from one.
  const m = useLive<Matrix>(
    `/performance?days=90${chain ? `&chain=${chain}` : ""}`,
    { interval: REFRESH.historical });
  // The signals behind the numbers: the same chain and type, newest first,
  // each with its outcome at the chosen horizon. The alert list's own route.
  const dq = new URLSearchParams({ days: "90", limit: String(DRILL), offset: String(drillOff) });
  if (chain) dq.set("chain", chain);
  if (kind) dq.set("alert_type", kind);
  const drill = useLive<{ alerts: SignalRow[]; total: number | null }>(
    `/alerts?${dq}`, { interval: REFRESH.historical });

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief). The question is the
          purpose; the measuring rule is one hover away and in full below. */}
      {/* The title is the registry's ("Signal Outcomes"), the name the tab
          and the breadcrumb above it already use: the h1 said
          "Performance" under a tab called Outcomes. */}
      <PageHeader
        purpose="Does a stronger signal perform better? Measured per score band and signal type."
        note="Small samples are marked and never charted: a rate from a handful of alerts is not a finding. How each figure is measured is spelled out further down the page."
        meta={<Freshly state={b.state} updatedAt={b.updatedAt} error={b.error} cause={b.cause} />}
      />

      <div className="filters">
       <div className="filter-row">
        <label>Chain</label>
        <ChainTabs />
        <Segmented label="Horizon" value={horizon} onChange={(v) => setHorizon(v as H)}
                   options={HORIZONS.map((h) => [h, h] as [string, string])} />
       </div>
       <div className="filter-row">
        <Segmented label="Alert type" value={kind} onChange={setKind}
                   options={[["", "All"], ...(types.data?.types ?? []).map((t) =>
                     [t.type, `${t.type.replace(/_/g, " + ")} · ${t.n}`] as [string, string])]} />
        <ClearFilters keys={["chain", "type"]} />
       </div>
      </div>

      <Panel
        title={`Signal score vs outcome · ${horizon}`}
        actions={
          <Tabs value={horizon} onChange={setHorizon} options={HORIZONS} />
        }
      >
        <Body live={b} what="the score bands" empty="No scored alert has been measured yet.">
          {(d) => (
            <>
              <Table
                head={["Score band", "Sample", "Median", "Average", "Positive", "2x",
                       "5x", "10x", "Best", "Worst"]}
                rows={(d.buckets ?? []).map((r) => [
                  r.band,
                  <Sample n={r.samples} meaningful={r.meaningful} />,
                  roi(r.median_roi),
                  roi(r.avg_roi),
                  rate(r.positive_rate),
                  rate(r.x2_rate),
                  rate(r.x5_rate),
                  rate(r.x10_rate),
                  roi(r.best),
                  roi(r.worst),
                ])}
              />
              {!(d.buckets ?? []).some((r) => r.meaningful) ? (
                // Thin data draws NO conclusion -- not a flat line, not a
                // bad one: the insufficient-evidence block, never a chart.
                <InsufficientBlock
                  title={`Not enough measured alerts in any band at ${horizon} to conclude`}
                  missing={["a score band with the minimum measured sample"]}
                  have={d.measured != null ? `${num(d.measured)} measured alerts across every band` : undefined}
                  details={null} />
              ) : (
                // Only bands with a meaningful sample are drawn: a bar from
                // three alerts would be the most persuasive shape on the page.
                <div className="grid two" style={{ marginTop: 10 }}>
                  <div>
                    <h4 className="small muted">Median outcome by score band</h4>
                    <HBars
                      rows={(d.buckets ?? []).filter((r) => r.meaningful).map((r) => ({
                        label: r.band, value: r.median_roi ?? null, hint: `n=${r.samples}`,
                      }))}
                      format={(v) => pct(v)}
                    />
                  </div>
                  <div>
                    <h4 className="small muted">Positive rate by score band</h4>
                    <HBars
                      rows={(d.buckets ?? []).filter((r) => r.meaningful).map((r) => ({
                        label: r.band, value: r.positive_rate ?? null, hint: `n=${r.samples}`,
                      }))}
                      format={(v) => `${v.toFixed(0)}%`}
                    />
                  </div>
                </div>
              )}
              {d.note && <p className="note small">{d.note}</p>}
            </>
          )}
        </Body>
      </Panel>

      <Panel title="How these numbers are measured"
             note="The same rule for every row on this page.">
        <ul className="small" style={{ margin: 0, paddingLeft: 18, lineHeight: 1.6 }}>
          <li><b>Signal time</b> — when the alert fired. <b>Reference</b> — the token price the bot read at that moment (entry MC shown beside it).</li>
          <li><b>Outcome at a horizon</b> — the PRICE return from the reference to the reading taken at that horizon: (price at horizon ÷ reference price) − 1. It is a price move, not anybody's realised P&amp;L.</li>
          <li><b>Peak</b> — the highest sampled return after the alert; <b>drawdown</b> — the lowest. Sampled at the horizons, not continuously.</li>
          <li><b>Included</b> — alerts with a reference price and a successful reading at the horizon. <b>Excluded</b> — alerts whose reading failed or was never taken; they are unmeasured, never counted as flat or as losses.</li>
          <li><b>The Signal Score is an ordering</b>, not a probability: a 70 is ranked above a 60, not "70% likely". The bands above test whether that ordering holds.</li>
          <li>A row with fewer measured alerts than the minimum sample is marked and never charted — a rate from a handful of alerts is not a finding.</li>
        </ul>
      </Panel>

      <Body live={m} what="the signal-type matrix">
        {(d) => {
          const rows = Object.entries(d.matrix ?? {}).filter(([, hz]) => hz[horizon]);
          return (
            <>
              {d.capped && (
                // A number computed over part of a set is never printed as
                // if it covered all of it: what was read, and what was not.
                <PartialBlock
                  title="These rates are over part of the window"
                  read={[d.capped_why ?? (d.cap != null
                    ? `the most recent ${num(d.cap)} measurements` : "the most recent measurements")]}
                  missing={["the older measurements in this window"]}
                  note="Narrow the window to describe all of it." />
              )}
              {(d.totals ?? []).length > 0 && (
                <SummaryRow label="Alerts measured, by signal type">
                  {(d.totals ?? []).map((t) => (
                    <SummaryTile key={t.kind} label={t.kind.replace(/_/g, " ")}
                                 value={num(t.alerts)}
                                 basis={Object.entries(d.coverage[t.kind] ?? {})
                                   .map(([k, v]) => `${v} ${k}`).join(" · ") || undefined} />
                  ))}
                </SummaryRow>
              )}
              <Panel title={`By signal type · ${horizon}`} note={d.note}>
                <Table
                  head={["Signal", "Sample", "Median", "Average", "Positive",
                         "2x", "5x", "10x", "Best", "Worst"]}
                  onRow={(i) => setKind(rows[i][0])}
                  rows={rows.map(([k, hz]) => {
                    const r = hz[horizon];
                    return [
                      <Signal kind={k} />,
                      <Sample n={r.samples} meaningful={r.meaningful} />,
                      roi(r.median_roi), roi(r.avg_roi), rate(r.positive_rate),
                      rate(r.x2_rate), rate(r.x5_rate), rate(r.x10_rate),
                      roi(r.best), roi(r.worst),
                    ];
                  })}
                  empty={`No alert has been measured at ${horizon} yet.`}
                />
                <p className="small muted" style={{ marginTop: 6 }}>
                  Click a signal type to filter the page — and the signals below — to it.
                </p>
              </Panel>
            </>
          );
        }}
      </Body>

      <Panel
        title={`The signals behind these numbers${kind ? ` · ${kind.replace(/_/g, " + ")}` : ""}`}
        note={`Newest first, last 90 days. Outcome is the price return at ${horizon}; open a row for the alert, its token and its wallet.`}
        actions={drill.data
          ? <Pager offset={drillOff} limit={DRILL} total={drill.data.total ?? null}
                   onOffset={setDrillOff} />
          : undefined}
      >
        <Body live={drill} what="the signals behind these numbers"
              empty="No alert matches these filters in the last 90 days.">
          {(d) => (
            <Table
              head={["When", "Signal", "Token", "Lead wallet", "Score", "Entry MC",
                     `At ${horizon}`, "Peak", "Drawdown"]}
              onRow={(i) => nav(`/admin/alerts/${d.alerts[i].id}`)}
              rows={d.alerts.map((a) => {
                const at = a.performance?.[horizon];
                return [
                  <span key="t" title={new Date(a.triggered_at * 1000).toUTCString()}>{ago(a.triggered_at)} ago</span>,
                  <Signal key="s" kind={a.alert_type} />,
                  <span key="tok"><TokenLink chain={a.chain} token={a.token} symbol={a.symbol} />{" "}
                    <span className="mono small muted" title={a.token}>{short(a.token, 4, 4)}</span></span>,
                  a.lead_wallet
                    ? <span key="w"><WalletLink chain={a.chain} address={a.lead_wallet.wallet} />
                        {a.lead_wallet.buy_usd != null && <span className="muted small"> {usd(a.lead_wallet.buy_usd)}</span>}</span>
                    : <span key="w" className="muted small">not recorded</span>,
                  a.intel?.signal_score != null
                    ? <span key="sc" title="an ordering, not a probability">{a.intel.signal_score.toFixed(0)}</span>
                    : <span key="sc" className="muted small">not scored</span>,
                  a.trigger_mcap != null ? usd(a.trigger_mcap) : <span key="e" className="muted small">not read</span>,
                  at != null ? <span key="o" className={at >= 0 ? "ok" : "bad"}>{pct(at)}</span>
                    : <span key="o" className="muted small">unmeasured</span>,
                  a.peak_roi_pct != null ? pct(a.peak_roi_pct) : <span key="p" className="muted small">unmeasured</span>,
                  a.max_drawdown_pct != null ? pct(a.max_drawdown_pct) : <span key="dd" className="muted small">unmeasured</span>,
                ];
              })}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

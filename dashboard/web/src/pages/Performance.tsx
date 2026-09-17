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
import {
  Body, Freshly, Panel, Sample, Signal, Stat, Table, Tabs, num, pct,
} from "../lib/ui";
import { useUrlState } from "../lib/urlstate";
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

const rate = (v?: number) => (v != null ? `${v.toFixed(0)}%` : "—");
const roi = (v?: number) => (v != null ? pct(v) : "—");

export default function Performance() {
  const [horizon, setHorizon] = useUrlState<H>("horizon", "24h", HORIZONS);
  const [view, setView] = useUrlState<string>("view", "");
  const full = view === "full";

  const [chain] = useUrlState<string>("chain", "");
  const [kind, setKind] = useUrlState<string>("type", "");
  const types = useLive<{ types: { type: string; n: number }[] }>(
    "/alerts/types", { interval: 600 });
  const bq = new URLSearchParams({ horizon, days: "90" });
  if (chain) bq.set("chain", chain);
  if (kind) bq.set("alert_type", kind);
  const b = useLive<Buckets>(`/performance/score?${bq}`,
                             { interval: REFRESH.historical });
  // The matrix is only needed for the breakdown; closed, it costs nothing.
  const m = useLive<Matrix>("/performance?days=90",
                            { interval: REFRESH.historical, skip: !full });

  return (
    <>
      <div className="page-head">
        <h1>Performance</h1>
        <span className="sub">Does a stronger signal actually perform better? Small samples are marked and never charted.</span>
        <span className="spacer" />
        <Freshly state={b.state} updatedAt={b.updatedAt} error={b.error} />
      </div>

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
        <Body live={b} empty="No scored alert has been measured yet.">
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
                <p className="empty">
                  Not enough measured alerts in any band at {horizon} to draw a
                  conclusion. Rates below the minimum sample are shown, and
                  marked, rather than hidden — and nothing is charted from them.
                </p>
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

      <button
        className="breakdown-toggle"
        onClick={() => setView(full ? "" : "full")}
        aria-expanded={full}
      >
        {full ? "▾ Hide full breakdown" : "▸ View full breakdown"}
      </button>

      {full && (
        <Body live={m}>
          {(d) => {
            const rows = Object.entries(d.matrix ?? {}).filter(
              ([, hz]) => hz[horizon],
            );
            return (
              <>
                <div className="stats" style={{ margin: "12px 0" }}>
                  {(d.totals ?? []).map((t) => (
                    <Stat key={t.kind} label={t.kind.replace(/_/g, " ")}
                          value={num(t.alerts)}
                          hint={Object.entries(d.coverage[t.kind] ?? {})
                            .map(([k, v]) => `${v} ${k}`).join(" · ")} />
                  ))}
                </div>

                <Panel title={`Every signal at ${horizon}`} note={d.note}>
                  <Table
                    head={["Signal", "Sample", "Median", "Average", "Positive",
                           "2x", "5x", "10x", "Best", "Worst"]}
                    rows={rows.map(([kind, hz]) => {
                      const r = hz[horizon];
                      return [
                        <Signal kind={kind} />,
                        <Sample n={r.samples} meaningful={r.meaningful} />,
                        roi(r.median_roi), roi(r.avg_roi), rate(r.positive_rate),
                        rate(r.x2_rate), rate(r.x5_rate), rate(r.x10_rate),
                        roi(r.best), roi(r.worst),
                      ];
                    })}
                    empty={`No alert has been measured at ${horizon} yet.`}
                  />
                </Panel>

                <Panel title={`Median return by signal · ${horizon}`}
                       note="A missing bar is an unmeasured signal, not a flat one.">
                  <HBars
                    rows={Object.entries(d.matrix ?? {}).map(([kind, hz]) => ({
                      label: kind,
                      value: hz[horizon]?.median_roi ?? null,
                      hint: hz[horizon] ? `n=${hz[horizon].samples}` : "",
                    }))}
                    format={(v) => pct(v)}
                  />
                </Panel>
              </>
            );
          }}
        </Body>
      )}
    </>
  );
}

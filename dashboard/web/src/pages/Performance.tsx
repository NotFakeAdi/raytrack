// Does the Signal Score actually work? Measured, never assumed.
//
// The score is an ordering built from weights somebody chose. Whether that
// ordering holds is an empirical question, and until there are enough measured
// alerts in each band the honest answer is that we do not know yet -- which is
// what this page says, rather than drawing a confident line through four
// points.

import { useState } from "react";
import { HBars } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Body, Freshly, Panel, Sample, Signal, Stat, Table, Tabs, num, pct,
} from "../lib/ui";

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

export default function Performance() {
  const [horizon, setHorizon] = useState<H>("24h");
  const m = useLive<Matrix>("/performance?days=90", { interval: REFRESH.historical });
  const b = useLive<Buckets>(`/performance/score?horizon=${horizon}&days=90`,
                             { interval: REFRESH.historical });

  return (
    <>
      <div className="page-head">
        <h1>Performance</h1>
        <span className="sub">what each signal has actually been worth</span>
        <span className="spacer" />
        <Freshly state={m.state} updatedAt={m.updatedAt} error={m.error} />
      </div>

      <Panel title="Does a high Signal Score do better?"
             note={b.data?.note}>
        <Tabs value={horizon} onChange={setHorizon} options={HORIZONS} />
        <Body live={b} empty="No scored alert has been measured yet.">
          {(d) => (
            <>
              <Table
                head={["Score band", "Sample", "Median", "Positive", "2x", "5x", "10x"]}
                rows={(d.buckets ?? []).map((r) => [
                  r.band,
                  <Sample n={r.samples} meaningful={r.meaningful} />,
                  r.median_roi != null ? pct(r.median_roi) : "—",
                  r.positive_rate != null ? `${r.positive_rate.toFixed(0)}%` : "—",
                  r.x2_rate != null ? `${r.x2_rate.toFixed(0)}%` : "—",
                  r.x5_rate != null ? `${r.x5_rate.toFixed(0)}%` : "—",
                  r.x10_rate != null ? `${r.x10_rate.toFixed(0)}%` : "—",
                ])}
              />
              {/* Said plainly rather than implied by empty cells. */}
              {!(d.buckets ?? []).some((r) => r.meaningful) && (
                <p className="empty">
                  No band has reached {num(m.data?.meaningful_sample ?? 10)}{" "}
                  measured alerts yet, so none of these rates is a finding.
                  The scoring layer shipped recently; this fills in as alerts
                  are measured at each horizon.
                </p>
              )}
            </>
          )}
        </Body>
      </Panel>

      <Body live={m}>
        {(d) => (
          <>
            <div className="stats" style={{ marginBottom: 12 }}>
              {(d.totals ?? []).map((t) => (
                <Stat key={t.kind} label={t.kind.replace(/_/g, " ")}
                      value={num(t.alerts)}
                      hint={`${Object.entries(d.coverage[t.kind] ?? {})
                        .map(([k, v]) => `${v} ${k}`).join(" · ")}`} />
              ))}
            </div>

            <Panel title="Every signal at every horizon" note={d.note}>
              <Table
                head={["Signal", "Horizon", "Sample", "Median", "Average",
                       "Positive", "2x", "5x", "10x", "Best", "Worst"]}
                rows={Object.entries(d.matrix ?? {}).flatMap(([kind, hz]) =>
                  HORIZONS.filter((h) => hz[h]).map((h) => {
                    const r = hz[h];
                    return [
                      <Signal kind={kind} />, h,
                      <Sample n={r.samples} meaningful={r.meaningful} />,
                      r.median_roi != null ? pct(r.median_roi) : "—",
                      r.avg_roi != null ? pct(r.avg_roi) : "—",
                      r.positive_rate != null ? `${r.positive_rate.toFixed(0)}%` : "—",
                      r.x2_rate != null ? `${r.x2_rate.toFixed(0)}%` : "—",
                      r.x5_rate != null ? `${r.x5_rate.toFixed(0)}%` : "—",
                      r.x10_rate != null ? `${r.x10_rate.toFixed(0)}%` : "—",
                      r.best != null ? pct(r.best) : "—",
                      r.worst != null ? pct(r.worst) : "—",
                    ];
                  }),
                )}
                empty="No alert has been measured at any horizon yet."
              />
            </Panel>

            <Panel title="Median return by signal, at 24h"
                   note="Only signals with a measured sample appear. A missing bar is an unmeasured signal, not a flat one.">
              <HBars
                rows={Object.entries(d.matrix ?? {}).map(([kind, hz]) => ({
                  label: kind,
                  value: hz["24h"]?.median_roi ?? null,
                  hint: hz["24h"] ? `n=${hz["24h"].samples}` : "",
                }))}
                format={(v) => pct(v)}
              />
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}

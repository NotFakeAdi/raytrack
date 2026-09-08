import { useState } from "react";
import type { Alert, Signal } from "../lib/api";
import { Loading, Panel, Sample, Table, ago, pct, num, usd, useApi } from "../lib/ui";

const HORIZONS = ["5m", "15m", "30m", "1h", "6h", "24h"];

export default function Alerts() {
  const [horizon, setHorizon] = useState("24h");
  const alerts = useApi<{ alerts: Alert[] }>("/alerts?limit=60");
  const signals = useApi<{ signals: Signal[]; note: string }>(`/signals?horizon=${horizon}`, [horizon]);

  return (
    <>
      <h1>Alerts</h1>

      <Panel title="Signal performance" note={signals.data?.note}>
        <div className="tabs">
          {HORIZONS.map((h) => (
            <button key={h} className={h === horizon ? "active" : ""} onClick={() => setHorizon(h)}>{h}</button>
          ))}
        </div>
        {signals.loading || signals.error || !signals.data ? (
          <Loading error={signals.error} />
        ) : (
          <Table
            head={["Signal", "Sample", "Median", "Average", "Positive", "2x", "5x", "10x", "Best", "Worst"]}
            rows={signals.data.signals.map((s) => [
              s.signal,
              <Sample n={s.samples} meaningful={s.meaningful} />,
              pct(s.median_roi),
              pct(s.avg_roi),
              `${s.positive_rate.toFixed(0)}%`,
              `${s.x2_rate.toFixed(0)}%`,
              `${s.x5_rate.toFixed(0)}%`,
              `${s.x10_rate.toFixed(0)}%`,
              pct(s.best),
              pct(s.worst),
            ])}
            empty="No alert has been measured at this horizon yet."
          />
        )}
      </Panel>

      <Panel title="Recent alerts">
        {alerts.loading || alerts.error || !alerts.data ? (
          <Loading error={alerts.error} />
        ) : (
          <Table
            head={["When", "Token", "Chain", "Type", "D/F/W", "Entry mcap", ...HORIZONS, "Peak", "Drawdown"]}
            rows={alerts.data.alerts.map((a) => [
              `${ago(a.triggered_at)} ago`,
              <span className="mono small">{a.symbol ?? a.token.slice(0, 10)}</span>,
              a.chain,
              a.alert_type,
              `${a.dormant_count}/${a.freshie_count}/${a.whale_count}`,
              usd(a.trigger_mcap),
              ...HORIZONS.map((h) => {
                const v = a.performance?.[h];
                return v === null || v === undefined ? "—" : (
                  <span className={v >= 0 ? "ok" : "warn"}>{pct(v)}</span>
                );
              }),
              pct(a.peak_roi_pct),
              pct(a.max_drawdown_pct),
            ])}
          />
        )}
      </Panel>
    </>
  );
}

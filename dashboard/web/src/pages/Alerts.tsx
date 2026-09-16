import { Link, useNavigate } from "react-router-dom";
import { StackedBars } from "../lib/charts";
import { SavedViews } from "../components/Workspace";
import { useLive } from "../lib/refresh";
import {
  Body, Chain, Freshly, Panel, Sample, Signal, Stat, Table, Tabs, TokenLink,
  WalletLink, ago, num, pct, usd,
} from "../lib/ui";
import ChainOptions from "../components/ChainOptions";
import { useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";

const HORIZONS = ["5m", "15m", "30m", "1h", "6h", "24h"] as const;
type H = (typeof HORIZONS)[number];

interface Alert {
  id: number; chain: string; token: string; symbol: string | null;
  alert_type: string; triggered_at: number; trigger_mcap: number | null;
  wallets_involved: number; dormant_count: number; freshie_count: number;
  whale_count: number; peak_roi_pct: number | null;
  max_drawdown_pct: number | null;
  performance: Record<string, number | null>;
  intel: { signal_score: number | null; buy_significance: number | null;
           signal_band: string | null } | null;
  /** The largest buyer named on the alert. */
  lead_wallet: { wallet: string; buy_usd: number | null; labels: string[] } | null;
}
interface Sig {
  signal: string; samples: number; meaningful: boolean; median_roi: number;
  avg_roi: number; positive_rate: number; x2_rate: number; x5_rate: number;
  x10_rate: number; best: number; worst: number;
}

const FILTER_KEYS = ["chain", "type", "outcome", "days"] as const;

export default function Alerts() {
  const nav = useNavigate();
  const [horizon, setHorizon] = useUrlState<H>("horizon", "24h", HORIZONS);
  const [chain, setChain] = useUrlState<string>("chain", "");
  const [kind, setKind] = useUrlState<string>("type", "");
  const [outcome, setOutcome] = useUrlState<string>("outcome", "");
  const [days, setDays] = useUrlState<string>("days", "30");

  const q = new URLSearchParams({ limit: "80" });
  if (chain) q.set("chain", chain);
  if (kind) q.set("alert_type", kind);
  if (outcome) q.set("outcome", outcome);
  if (days) q.set("days", days);

  const alerts = useLive<{ alerts: Alert[] }>(`/alerts?${q}`, {
    interval: 20,
    isEmpty: (d) => !(d as { alerts: Alert[] }).alerts?.length,
  });
  const signals = useLive<{ signals: Sig[]; note: string }>(
    `/signals?horizon=${horizon}`, { interval: 120 });
  const series = useLive<{ series: { day: number; kind: string; n: number }[] }>(
    "/alerts/series?days=21", { interval: 300 });

  const rows = alerts.data?.alerts ?? [];
  const scored = rows.filter((r) => r.intel?.signal_score != null);

  return (
    <>
      <div className="page-head">
        <h1>Wallet alerts</h1>
        <span className="sub">
          buys by tracked and watched wallets — deployment alerts are in{" "}
          <Link to="/admin/deployments">Deployment intel</Link>
        </span>
        <span className="spacer" />
        <Freshly state={alerts.state} updatedAt={alerts.updatedAt}
                 error={alerts.error} />
      </div>

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="In view" value={num(rows.length)} big />
        <Stat label="Scored" value={num(scored.length)}
              hint={scored.length < rows.length
                ? `${rows.length - scored.length} fired before scoring` : undefined} />
        <Stat label="Median signal"
              value={scored.length
                ? scored.map((r) => r.intel!.signal_score!)
                    .sort((a, b) => a - b)[Math.floor(scored.length / 2)].toFixed(0)
                : "—"} />
        <Stat label="Measured positive"
              value={(() => {
                const m = rows.filter((r) => r.peak_roi_pct != null);
                return m.length ? `${Math.round(100 * m.filter((r) => r.peak_roi_pct! > 0).length / m.length)}%` : "—";
              })()}
              hint={`${rows.filter((r) => r.peak_roi_pct != null).length} measured`} />
      </div>

      <div className="filters">
        <label>Chain</label>
        <select value={chain} onChange={(e) => setChain(e.target.value)}>
          <option value="">all</option>
          <ChainOptions />
        </select>
        <label>Type</label>
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">all</option>
          <option value="dormant_whale">dormant_whale</option>
          <option value="dormant_fresh">dormant_fresh</option>
          <option value="dormant">dormant</option>
          <option value="fresh">fresh</option>
          <option value="whale">whale</option>
        </select>
        <label>Outcome</label>
        <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          <option value="">any</option>
          <option value="positive">positive</option>
          <option value="negative">negative</option>
          <option value="unmeasured">unmeasured</option>
        </select>
        <label>Days</label>
        <select value={days} onChange={(e) => setDays(e.target.value)}>
          <option value="1">1</option>
          <option value="7">7</option>
          <option value="30">30</option>
          <option value="365">365</option>
        </select>
        <ClearFilters keys={FILTER_KEYS} />
              <span className="spacer" />
        <SavedViews page="alerts" />
      </div>

      <Panel title="Alerts per day">
        <Body live={series} empty="No alerts in this window.">
          {(s) => {
            const byDay = new Map<number, Record<string, number>>();
            for (const r of s.series ?? []) {
              const v = byDay.get(r.day) ?? {};
              v[r.kind] = r.n;
              byDay.set(r.day, v);
            }
            const keys = [...new Set((s.series ?? []).map((r) => r.kind))];
            return (
              <StackedBars
                buckets={[...byDay.entries()].sort((a, b) => a[0] - b[0])
                  .map(([x, values]) => ({ x, values }))}
                keys={keys}
                label={(x) => new Date(x * 1000).toLocaleDateString()}
              />
            );
          }}
        </Body>
      </Panel>

      <Panel title="Signal performance" note={signals.data?.note}>
        <Tabs value={horizon} onChange={setHorizon} options={HORIZONS} />
        <Body live={signals} empty="No alert has been measured at this horizon.">
          {(s) => (
            <Table
              head={["Signal", "Sample", "Median", "Average", "Positive",
                     "2x", "5x", "10x", "Best", "Worst"]}
              rows={(s.signals ?? []).map((r) => [
                <Signal kind={r.signal} />,
                <Sample n={r.samples} meaningful={r.meaningful} />,
                pct(r.median_roi), pct(r.avg_roi),
                `${r.positive_rate.toFixed(0)}%`,
                `${r.x2_rate.toFixed(0)}%`,
                `${r.x5_rate.toFixed(0)}%`,
                `${r.x10_rate.toFixed(0)}%`,
                pct(r.best), pct(r.worst),
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="Recent alerts"
             note="Click a row for the full reasoning and outcome.">
        <Body live={alerts} empty="No alert matches these filters.">
          {(d) => (
            // Part 24: time, token, chain, type, wallet, signal, outcome.
            // The outcome column follows the horizon picked above; every
            // horizon is on the alert's own page.
            <Table
              head={["When", "Token", "Chain", "Type", "Wallet", "Signal",
                     "Entry mc", `Outcome ${horizon}`, "Peak"]}
              onRow={(i) => nav(`/admin/alerts/${d.alerts[i].id}`)}
              rows={d.alerts.map((a) => {
                const v = a.performance?.[horizon];
                return [
                  `${ago(a.triggered_at)} ago`,
                  <TokenLink chain={a.chain} token={a.token} symbol={a.symbol} />,
                  <Chain chain={a.chain} />,
                  <span title={`dormant ${a.dormant_count} · fresh ${a.freshie_count} · whale ${a.whale_count}`}>
                    <Signal kind={a.alert_type} />
                  </span>,
                  a.lead_wallet
                    ? <span>
                        <WalletLink chain={a.chain} address={a.lead_wallet.wallet} />
                        {a.wallets_involved > 1 && (
                          <span className="muted small"> +{a.wallets_involved - 1}</span>
                        )}
                      </span>
                    : <span className="muted">—</span>,
                  a.intel?.signal_score != null
                    ? <b className={a.intel.signal_score >= 70 ? "ok" : ""}
                         title={a.intel.buy_significance != null
                           ? `buy significance ${a.intel.buy_significance.toFixed(0)}` : undefined}>
                        {a.intel.signal_score.toFixed(0)}
                      </b>
                    : <span className="muted" title="fired before signal scoring existed">—</span>,
                  usd(a.trigger_mcap),
                  v == null ? <span className="muted">not measured</span>
                    : <span className={v >= 0 ? "ok" : "bad"}>{pct(v)}</span>,
                  a.peak_roi_pct != null ? pct(a.peak_roi_pct)
                    : <span className="muted">pending</span>,
                ];
              })}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

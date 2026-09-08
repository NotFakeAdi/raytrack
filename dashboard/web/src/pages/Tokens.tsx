import { Loading, Panel, Table, ago, num, pct, useApi } from "../lib/ui";

interface T {
  chain: string; token: string; symbol: string | null; alerts: number;
  first_alert: number; last_alert: number; dormant: number; freshie: number;
  whale: number; peak_roi: number | null; drawdown: number | null;
}

export default function Tokens() {
  const { data, error, loading } = useApi<{ tokens: T[] }>("/tokens?limit=80");
  if (loading || error || !data) return <Loading error={error} />;
  return (
    <>
      <h1>Tokens</h1>
      <Panel title="Every contract we have alerted on" note="Peak and drawdown are extremes of what was SAMPLED at the six horizons, not continuous highs.">
        <Table
          head={["Token", "Chain", "Alerts", "Dormant", "Freshie", "Whale", "First", "Last", "Peak ROI", "Drawdown"]}
          rows={(data.tokens ?? []).map((t) => [
            <span className="mono small">{t.symbol ?? t.token.slice(0, 12)}</span>,
            t.chain,
            num(t.alerts),
            num(t.dormant),
            num(t.freshie),
            num(t.whale),
            `${ago(t.first_alert)} ago`,
            `${ago(t.last_alert)} ago`,
            pct(t.peak_roi),
            pct(t.drawdown),
          ])}
        />
      </Panel>
    </>
  );
}

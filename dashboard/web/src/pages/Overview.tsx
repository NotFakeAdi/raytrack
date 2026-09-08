import { Link } from "react-router-dom";
import type { Overview as O } from "../lib/api";
import { Loading, Panel, Stat, Table, num, useApi } from "../lib/ui";

export default function Overview() {
  const { data, error, loading } = useApi<O>("/overview?hours=24");
  if (loading || error || !data) return <Loading error={error} />;

  const up = Math.floor(data.uptime_seconds / 3600);
  return (
    <>
      <h1>Overview</h1>

      <Panel title="Right now">
        <div className="stats">
          <Stat label="Uptime" value={up > 48 ? `${Math.floor(up / 24)}d` : `${up}h`} />
          <Stat label="Active watches" value={num(data.watches?.active)} />
          <Stat label="Tracked wallets" value={num(data.wallets)} />
          <Stat label="Tokens seen" value={num(data.tokens)} />
          <Stat label="Alerts (24h)" value={num(data.alerts_window)} hint={`${num(data.alerts_total)} all time`} />
          <Stat label="Users (24h cmds)" value={num(data.commands_window)} hint={`${num(data.users)} known`} />
          <Stat label="Scans (24h)" value={num(data.scans_window)} />
          <Stat label="Trades stored" value={num(data.trades)} />
        </div>
      </Panel>

      <Panel
        title="Chains"
        note="A chain with missing signals is one this bot cannot look for them on — not one where it looked and found nothing."
      >
        <Table
          head={["Chain", "Family", "Capabilities", "Cannot look for"]}
          rows={(data.chains ?? []).map((c) => [
            c.name,
            c.family,
            <span className="mono small">{c.capabilities.length}</span>,
            c.missing_signals.length ? (
              <span className="warn">{c.missing_signals.join(", ")}</span>
            ) : (
              <span className="ok">nothing</span>
            ),
          ])}
        />
      </Panel>

      <Panel title="Providers (24h)">
        <Table
          head={["Provider", "Calls", "Cache hits", "Live", "Failures", "Rate limited", "Avg ms"]}
          rows={Object.entries(data.api ?? {}).map(([name, u]) => [
            name,
            num(u.calls),
            num(u.cache_hits),
            num(u.live),
            u.failures ? <span className="warn">{num(u.failures)}</span> : "0",
            u.rate_limited ? <span className="warn">{num(u.rate_limited)}</span> : "0",
            num(u.avg_ms),
          ])}
          empty="No provider calls recorded in this window."
        />
      </Panel>

      <div className="row">
        <Panel title="Store">
          <div className="stats">
            <Stat label="Backend" value={data.store?.backend ?? "—"} />
            <Stat label="Connected" value={data.store?.connected ? "yes" : "no"} />
            <Stat label="Schema" value={num(data.store?.schema_version)} />
          </div>
        </Panel>
        <Panel title="Claude" note={data.claude?.note}>
          <div className="stats">
            <Stat label="Configured" value={data.claude?.configured ? "yes" : "no"} />
          </div>
        </Panel>
      </div>

      <Panel title="Alerts by type (24h)">
        <Table
          head={["Type", "Count"]}
          rows={(data.alerts_by_type ?? []).map((a) => [
            <Link to={`/admin/alerts?type=${a.alert_type}`}>{a.alert_type}</Link>,
            num(a.n),
          ])}
        />
      </Panel>
    </>
  );
}

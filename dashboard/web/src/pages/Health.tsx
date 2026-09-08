import { Loading, Panel, Stat, Table, num, useApi } from "../lib/ui";

export default function Health() {
  const { data, error, loading } = useApi<any>("/health");
  if (loading || error || !data) return <Loading error={error} />;
  const explorers = data.explorers ?? {};
  return (
    <>
      <h1>Health</h1>
      <Panel title="Bot">
        <div className="stats">
          <Stat label="Uptime" value={`${Math.floor((data.uptime_seconds ?? 0) / 3600)}h`} />
          <Stat label="Active watches" value={num(data.watches?.active)} />
          <Stat label="Store" value={data.store?.connected ? data.store.backend : "down"} />
          <Stat label="Claude" value={data.claude?.configured ? "configured" : "off"} hint="enrichment only" />
        </div>
      </Panel>
      <Panel title="Explorers" note="Counted from calls already made, not from probes.">
        {typeof explorers === "string" ? (
          <p className="empty">{explorers}</p>
        ) : (
          <Table head={["Chain", "State"]} rows={Object.entries(explorers).map(([k, v]) => [
            k, String(v).includes("refused") ? <span className="warn">{String(v)}</span> : <span className="ok">{String(v)}</span>,
          ])} />
        )}
      </Panel>
      <Panel title="Market indexes"><p className="mono small">{String(data.market ?? "—")}</p></Panel>
    </>
  );
}

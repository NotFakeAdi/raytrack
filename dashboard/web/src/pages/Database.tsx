import { Loading, Panel, Stat, Table, num, useApi } from "../lib/ui";

export default function Database() {
  const { data, error, loading } = useApi<any>("/database");
  if (loading || error || !data) return <Loading error={error} />;
  const tables: Record<string, number | null> = data.tables ?? {};
  const rows = Object.entries(tables).sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0));
  return (
    <>
      <h1>Database</h1>
      <Panel title="Store">
        <div className="stats">
          <Stat label="Backend" value={data.backend} />
          <Stat label="Schema version" value={num(data.schema_version)} />
          <Stat label="Tables" value={num(rows.length)} />
          <Stat label="Total rows" value={num(rows.reduce((a, [, v]) => a + (v ?? 0), 0))} />
        </div>
      </Panel>
      <Panel title="Row counts">
        <Table head={["Table", "Rows"]} rows={rows.map(([t, n]) => [t, n === null ? "—" : num(n)])} />
      </Panel>
    </>
  );
}

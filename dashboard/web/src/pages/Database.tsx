import { REFRESH, useLive } from "../lib/refresh";
import { Body, Freshly, Panel, Stat, Table, ago, num, stamp } from "../lib/ui";

interface D {
  ok: boolean; backend: string; schema_version: number | null;
  total_rows: number;
  tables: Record<string, number | null>;
  growth_24h: Record<string, number | null>;
  span: Record<string, { oldest: number; newest: number }>;
  reason?: string;
}

export default function Database() {
  const live = useLive<D>("/database", { interval: REFRESH.historical });

  return (
    <>
      <div className="page-head">
        <h1>Database</h1>
        <span className="sub">
          growth answers whether it is still being written to, which a row
          count cannot
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live}>
        {(d) => {
          if (!d.ok) return <p className="error">{d.reason}</p>;
          const rows = Object.entries(d.tables ?? {})
            .sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0));
          return (
            <>
              <div className="stats" style={{ marginBottom: 12 }}>
                <Stat label="Backend" value={d.backend} big />
                <Stat label="Schema" value={num(d.schema_version)} />
                <Stat label="Tables" value={num(rows.length)} />
                <Stat label="Total rows" value={num(d.total_rows)} big />
                <Stat label="Written today"
                      value={num(Object.values(d.growth_24h ?? {})
                        .reduce<number>((a, v) => a + (v ?? 0), 0))} />
              </div>

              <Panel title="Tables"
                     note="A table frozen since Tuesday is a broken writer, and a count alone cannot show that.">
                <Table
                  dense
                  head={["Table", "Rows", "Last 24h", "Oldest", "Newest"]}
                  rows={rows.map(([t, n]) => [
                    t,
                    n === null ? <span className="muted">unreadable</span> : num(n),
                    d.growth_24h?.[t] != null
                      ? (d.growth_24h[t]
                          ? <span className="ok">+{num(d.growth_24h[t])}</span>
                          : <span className="muted">0</span>)
                      : <span className="muted">—</span>,
                    d.span?.[t] ? `${ago(d.span[t].oldest)} ago` : "—",
                    d.span?.[t] ? stamp(d.span[t].newest) : "—",
                  ])}
                />
              </Panel>
            </>
          );
        }}
      </Body>
    </>
  );
}

import { Loading, Panel, Table, ago, num, useApi } from "../lib/ui";

interface S {
  chain: string; token: string; telegram_id: number | null; holders_read: number | null;
  notable: number | null; duration_ms: number | null; ok: number; error: string | null; ts: number;
}

export default function Scans() {
  const { data, error, loading } = useApi<{ scans: S[] }>("/scans?days=30&limit=100");
  if (loading || error || !data) return <Loading error={error} />;
  return (
    <>
      <h1>Scans</h1>
      <Panel title="Who scanned what">
        <Table
          head={["When", "User", "Token", "Chain", "Holders", "Notable", "Took", "Result"]}
          rows={(data.scans ?? []).map((s) => [
            `${ago(s.ts)} ago`,
            <span className="mono">{s.telegram_id ?? "—"}</span>,
            <span className="mono small">{s.token.slice(0, 12)}…</span>,
            s.chain,
            num(s.holders_read),
            num(s.notable),
            s.duration_ms ? `${(s.duration_ms / 1000).toFixed(1)}s` : "—",
            s.ok ? <span className="ok">ok</span> : <span className="warn">{s.error ?? "failed"}</span>,
          ])}
        />
      </Panel>
    </>
  );
}

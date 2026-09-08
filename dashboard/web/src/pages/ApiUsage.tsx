import type { ProviderUsage } from "../lib/api";
import { Loading, Panel, Stat, Table, num, useApi } from "../lib/ui";

interface Resp {
  summary: { hours: number; sources: Record<string, ProviderUsage> };
  busiest: { source: string; category: string; chain: string | null; calls: number; hits: number }[];
  cache: { lookups: number; hit_rate: number | null; hot_entries: number; refused: number };
}

export default function ApiUsage() {
  const { data, error, loading } = useApi<Resp>("/api-usage?hours=24");
  if (loading || error || !data) return <Loading error={error} />;
  const c = data.cache;
  return (
    <>
      <h1>API usage</h1>
      <Panel title="Cache" note="The hit rate is what says whether the durable cache is paying for itself.">
        <div className="stats">
          <Stat label="Lookups" value={num(c?.lookups)} />
          <Stat label="Hit rate" value={c?.hit_rate === null || c?.hit_rate === undefined ? "—" : `${(c.hit_rate * 100).toFixed(0)}%`} />
          <Stat label="Hot entries" value={num(c?.hot_entries)} />
          <Stat label="Refused writes" value={num(c?.refused)} hint="failures that did not overwrite good data" />
        </div>
      </Panel>
      <Panel title="Providers (24h)">
        <Table
          head={["Provider", "Calls", "Cache hits", "Live", "Failures", "Rate limited", "Avg ms", "Est cost"]}
          rows={Object.entries(data.summary?.sources ?? {}).map(([n, u]) => [
            n, num(u.calls), num(u.cache_hits), num(u.live),
            u.failures ? <span className="warn">{num(u.failures)}</span> : "0",
            u.rate_limited ? <span className="warn">{num(u.rate_limited)}</span> : "0",
            num(u.avg_ms),
            u.est_cost === null ? <span className="muted" title="free, or not billed per call">—</span> : `$${u.est_cost}`,
          ])}
        />
      </Panel>
      <Panel title="Most expensive workflows" note="Ranked by LIVE calls — the ones a cache did not absorb.">
        <Table
          head={["Provider", "Category", "Chain", "Calls", "Cache hits"]}
          rows={(data.busiest ?? []).map((b) => [b.source, b.category, b.chain ?? "—", num(b.calls), num(b.hits)])}
        />
      </Panel>
    </>
  );
}

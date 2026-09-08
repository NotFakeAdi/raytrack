import { StackedBars } from "../lib/charts";
import { useLive } from "../lib/refresh";
import { Body, Freshly, Panel, Stat, Table, num, usd } from "../lib/ui";

interface ProviderUsage {
  calls: number; cache_hits: number; live: number; failures: number;
  rate_limited: number; avg_ms: number | null; est_cost: number | null;
}
interface Resp {
  summary: { hours: number; sources: Record<string, ProviderUsage> };
  busiest: { source: string; category: string; chain: string | null;
             calls: number; hits: number }[];
  cache: { lookups: number; hit_rate: number | null; hot_entries: number;
           refused: number };
  series: { bucket: number; source: string; calls: number; hits: number;
            failures: number }[];
}

export default function ApiUsage() {
  const live = useLive<Resp>("/api-usage?hours=24", { interval: 60 });

  return (
    <>
      <div className="page-head">
        <h1>API usage</h1>
        <span className="sub">
          the cache hit rate is what says whether the durable layer pays for
          itself
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live}>
        {(d) => {
          const c = d.cache;
          const sources = Object.entries(d.summary?.sources ?? {});
          const byBucket = new Map<number, Record<string, number>>();
          for (const r of d.series ?? []) {
            const v = byBucket.get(r.bucket) ?? {};
            v[r.source] = (v[r.source] ?? 0) + r.calls;
            byBucket.set(r.bucket, v);
          }
          const keys = [...new Set((d.series ?? []).map((r) => r.source))];
          return (
            <>
              <div className="stats" style={{ marginBottom: 12 }}>
                <Stat label="Lookups" value={num(c?.lookups)} big />
                <Stat label="Hit rate" big
                      value={c?.hit_rate == null ? "—"
                        : `${(c.hit_rate * 100).toFixed(0)}%`}
                      tone={(c?.hit_rate ?? 0) > 0.5 ? "ok" : undefined} />
                <Stat label="Hot entries" value={num(c?.hot_entries)} />
                <Stat label="Refused writes" value={num(c?.refused)}
                      hint="failures that did not overwrite good data" />
                <Stat label="Live calls 24h"
                      value={num(sources.reduce((a, [, u]) => a + u.live, 0))} />
                <Stat label="Est. spend"
                      value={usd(sources.reduce((a, [, u]) => a + (u.est_cost ?? 0), 0) || null)}
                      hint="providers that bill per call" />
              </div>

              <Panel title="Calls per hour">
                <StackedBars
                  buckets={[...byBucket.entries()].sort((a, b) => a[0] - b[0])
                    .map(([x, values]) => ({ x, values }))}
                  keys={keys}
                  label={(x) => new Date(x * 1000).toLocaleTimeString([], {
                    hour: "2-digit", minute: "2-digit" })}
                  note="No provider call recorded in this window."
                />
              </Panel>

              <Panel title="Providers, last 24 hours">
                <Table
                  head={["Provider", "Calls", "Cached", "Live", "Failures",
                         "Rate limited", "Avg ms", "Est cost"]}
                  rows={sources.map(([n, u]) => [
                    n, num(u.calls), num(u.cache_hits), num(u.live),
                    u.failures ? <span className="bad">{num(u.failures)}</span> : "0",
                    u.rate_limited ? <span className="warn">{num(u.rate_limited)}</span> : "0",
                    num(u.avg_ms),
                    u.est_cost == null
                      ? <span className="muted" title="free, or not billed per call">—</span>
                      : `$${u.est_cost}`,
                  ])}
                  empty="No provider call recorded."
                />
              </Panel>

              <Panel title="Most expensive workflows"
                     note="Ranked by LIVE calls — the ones no cache absorbed.">
                <Table
                  dense
                  head={["Provider", "Category", "Chain", "Calls", "Cache hits"]}
                  rows={(d.busiest ?? []).map((b) => [
                    b.source, b.category, b.chain ?? "—", num(b.calls),
                    num(b.hits),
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

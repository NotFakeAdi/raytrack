import { StackedBars } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, DataState, Freshly, Panel, Table, ago, num, usd } from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

interface ProviderUsage {
  calls: number;
  /** null where nothing counts hits for this provider — see cache_counted. */
  cache_hits: number | null;
  cache_counted: boolean;
  live: number; failures: number;
  rate_limited: number; avg_ms: number | null; est_cost: number | null;
}
interface CategoryUsage {
  source: string; category: string; calls: number; cache_hits: number;
  live: number; failures: number; rate_limited: number; avg_ms: number;
  /** null where the recorded category does not say what it was for. */
  purpose: string | null;
}
interface Rollup {
  calls: number; cache_hits: number; live: number; failures: number;
  rate_limited: number; avg_ms: number; sources: Record<string, number>;
}
interface FailureRow {
  source: string; count: number; rate_limited: number;
  first_ts: number; last_ts: number; headline: string; detail: string;
}
interface Resp {
  by_category?: CategoryUsage[];
  by_feature?: (Rollup & { feature: string })[];
  by_chain?: (Rollup & { chain: string })[];
  failures?: FailureRow[];
  summary: { hours: number; sources: Record<string, ProviderUsage> };
  busiest: { source: string; category: string; chain: string | null;
             calls: number; hits: number }[];
  cache: { lookups: number; hit_rate: number | null; hot_entries: number;
           refused: number };
  series: { bucket: number; source: string; calls: number; hits: number;
            failures: number }[];
}

export default function ApiUsage() {
  const live = useLive<Resp>("/api-usage?hours=24", { interval: REFRESH.slow });

  return (
    <>
      <PageHeader
        title="API Usage"
        purpose="What the bot's provider calls cost, and what is being refused, over the last 24 hours."
        note="Counted from the calls the bot already made and recorded; opening this page calls no provider. Cache hits cost nothing -- live calls are the ones that count."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      {/* THE CONCLUSION FIRST (the 2026-10-14 UX brief): the totals, then
          what is being refused, then where the calls go. The tiles sat
          under four tables. */}
      <Body live={live} what="the usage report" rows={3}>
        {(d) => {
          const c = d.cache;
          const sources = Object.entries(d.summary?.sources ?? {});
          return (
            <SummaryRow label="The last 24 hours at a glance">
              <SummaryTile label="Live calls 24h"
                           value={num(sources.reduce((a, [, u]) => a + u.live, 0))}
                           basis={`${num(sources.reduce((a, [, u]) => a + u.calls, 0))} calls in all, cache hits included`} />
              <SummaryTile label="Est. spend"
                           value={usd(sources.reduce((a, [, u]) => a + (u.est_cost ?? 0), 0) || null)}
                           basis="providers that bill per call" />
              <SummaryTile label="Lookups" value={num(c?.lookups)} basis="answered through the cache layer" />
              <SummaryTile label="Hit rate"
                           value={c?.hit_rate == null ? "—"
                             : `${(c.hit_rate * 100).toFixed(0)}%`}
                           tone={(c?.hit_rate ?? 0) > 0.5 ? "ok" : undefined}
                           basis="of lookups, answered from memory" />
              <SummaryTile label="Hot entries" value={num(c?.hot_entries)} />
              <SummaryTile label="Refused writes" value={num(c?.refused)}
                           basis="failures that did not overwrite good data" />
            </SummaryRow>
          );
        }}
      </Body>

      {/* §20. What is costing me, and what is rate-limiting me. The
          per-provider total answers neither. `purpose` is only filled where
          the recorded category unambiguously says what the call was for --
          a guessed attribution on a cost page sends somebody optimising the
          wrong thing. */}
      {live.data?.failures && live.data.failures.length > 0 && (
        <Panel
          title="What is being refused"
          note="Repeated refusals grouped by provider. These are the calls to remove first."
        >
          <Table
            dense
            head={["Provider", "What", "Count", "First", "Latest"]}
            rows={live.data.failures.map((f) => [
              <b key="s">{f.source}</b>,
              <span key="h">
                <Badge tone={f.rate_limited >= f.count / 2 ? "warn" : "bad"}>
                  {f.rate_limited >= f.count / 2 ? "RATE LIMITED" : "FAILING"}
                </Badge>{" "}
                {f.detail}
              </span>,
              <b key="n">{num(f.count)}</b>,
              ago(f.first_ts),
              ago(f.last_ts),
            ])}
          />
        </Panel>
      )}

      {/* Part 32: WHAT IS COSTING ME, by feature and by chain. Both are
          rollups of the same rows as the operation table below. */}
      {(live.data?.by_feature?.length ?? 0) > 0 && (
        <div className="grid two">
          <Panel
            title="By feature"
            note="Only operations whose purpose is recorded unambiguously are attributed. The rest is shown as not attributed, not guessed."
          >
            <Table
              dense
              head={["Feature", "Calls", "Live", "429", "Failed", "Avg", "Providers"]}
              rows={(live.data?.by_feature ?? []).map((f) => [
                f.feature === "not attributed"
                  ? <i key="f" className="muted">not attributed</i>
                  : <b key="f">{f.feature}</b>,
                num(f.calls),
                num(f.live),
                f.rate_limited ? <span className="warn">{num(f.rate_limited)}</span> : "0",
                f.failures ? <span className="bad">{num(f.failures)}</span> : "0",
                f.avg_ms ? `${num(f.avg_ms)}ms` : "—",
                <span key="s" className="muted small">
                  {Object.entries(f.sources).map(([s, n]) => `${s} ${num(n)}`).join(" · ")}
                </span>,
              ])}
            />
          </Panel>
          <Panel title="By chain"
                 note="Calls that carry no chain (market lookups by address, Telegram) are listed as none recorded.">
            <Table
              dense
              head={["Chain", "Calls", "Live", "429", "Failed", "Providers"]}
              rows={(live.data?.by_chain ?? []).map((c) => [
                c.chain === "none recorded"
                  ? <i key="c" className="muted">none recorded</i>
                  : <b key="c">{c.chain}</b>,
                num(c.calls),
                num(c.live),
                c.rate_limited ? <span className="warn">{num(c.rate_limited)}</span> : "0",
                c.failures ? <span className="bad">{num(c.failures)}</span> : "0",
                <span key="s" className="muted small">
                  {Object.entries(c.sources).map(([s, n]) => `${s} ${num(n)}`).join(" · ")}
                </span>,
              ])}
            />
          </Panel>
        </div>
      )}

      {live.data?.by_category && live.data.by_category.length > 0 && (
        <Panel
          title="Where the calls go"
          note="Per provider and operation. Cache hits cost nothing; live calls are the ones that count."
        >
          <Table
            dense
            head={["Provider", "Operation", "What it is for", "Calls",
                   "Live", "Cached", "Failed", "Avg"]}
            rows={live.data.by_category.map((c) => [
              c.source,
              <code key="c">{c.category}</code>,
              c.purpose ?? (
                <i key="p" className="muted">
                  not recorded
                </i>
              ),
              num(c.calls),
              <b key="l">{num(c.live)}</b>,
              c.cache_hits ? num(c.cache_hits) : <i className="muted">—</i>,
              c.failures ? (
                <b key="f" className="bad">
                  {num(c.failures)}
                </b>
              ) : (
                "0"
              ),
              c.avg_ms ? `${num(c.avg_ms)}ms` : <i className="muted">—</i>,
            ])}
          />
          <p className="note">
            "What it is for" is filled only where the recorded operation says
            so unambiguously. RayTrack records the technical call, not the
            feature that made it, and a guessed attribution here would send
            you optimising the wrong thing.
          </p>
        </Panel>
      )}

      {/* The same read: on a failure the block above says so once. */}
      {live.data && (() => {
          const d = live.data;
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
                    n, num(u.calls),
                    // §15/§18. `0` here used to be printed for every
                    // provider -- 18,374 calls and not one hit -- because
                    // nothing outside ai/ ever recorded one. A zero says
                    // "the cache never helped"; NOT MEASURED says we do not
                    // count it, which is the true statement.
                    u.cache_counted
                      ? num(u.cache_hits)
                      : <DataState key="c" state="not_measured"
                                   note="No cache-hit accounting exists for this provider yet. It is not that there were none." />,
                    num(u.live),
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
        })()}
    </>
  );
}

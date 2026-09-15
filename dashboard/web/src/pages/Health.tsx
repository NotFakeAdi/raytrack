import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { REFRESH, liveResources, liveStats, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Dot, Freshly, Missing, Panel, Stat, Table, num,
} from "../lib/ui";

interface Pipeline {
  name: string;
  status: "HEALTHY" | "DEGRADED" | "BLOCKED" | "UNSUPPORTED";
  why: string;
  detail?: unknown;
}
interface H {
  ok: boolean;
  /** §19. What is wrong, in order, before any counters. */
  pipelines?: Pipeline[];
  overall?: string;
  store: { backend: string; connected: boolean; schema_version?: number;
           tables?: number };
  db_latency_ms: number | null; db_error: string | null;
  explorers: Record<string, string> | string;
  market: string;
  claude: { configured: boolean; note?: string };
  watches: { active: number; by_chain: Record<string, number> };
  providers_1h: Record<string, { calls: number; live: number; failures: number;
                                 rate_limited: number; avg_ms: number | null }>
                | { error: string };
  chains: { key: string; name: string; capabilities: string[];
            missing_signals: string[]; watching: number }[];
  db_queries?: { reads: number; writes: number; avg_ms: number | null;
                 per_min: number; slow: number; slowest_ms: number;
                 slowest_sql: string | null } | null;
  api_latency?: { route: string; calls: number; errors: number;
                  p50_ms: number; p95_ms: number }[];
  uptime_seconds: number;
}

/** The dashboard's own row: what this browser tab asked the server for.
 *  Read from the shared request store, so it costs no request to show. */
function useDashboardRow(): { pipeline: Pipeline; stats: typeof liveStats;
                              resources: ReturnType<typeof liveResources> } {
  const [, tick] = useState(0);
  useEffect(() => {
    const t = window.setInterval(() => tick((n) => n + 1), 5000);
    return () => window.clearInterval(t);
  }, []);
  const resources = liveResources();
  const failing = resources.filter((r) => r.state === "error");
  const stale = resources.filter((r) => r.state === "stale");
  const pipeline: Pipeline = failing.length
    ? { name: "Dashboard", status: "DEGRADED",
        why: `${failing.length} of ${resources.length} live reads failing: ${
          failing.map((r) => r.path.split("?")[0]).join(", ")}` }
    : stale.length
      ? { name: "Dashboard", status: "DEGRADED",
          why: `${stale.length} live read(s) showing their last good answer after a failed refresh` }
      : { name: "Dashboard", status: "HEALTHY",
          why: `${resources.length} live read(s) answering from this tab` };
  return { pipeline, stats: { ...liveStats }, resources };
}

export default function Health() {
  const live = useLive<H>("/health", { interval: REFRESH.active });
  const dash = useDashboardRow();
  const pipelines = live.data?.pipelines
    ? [...live.data.pipelines, dash.pipeline]
    : null;
  const minutes = Math.max(1, (Date.now() - dash.stats.startedAt) / 60000);

  return (
    <>
      <div className="page-head">
        <h1>Health</h1>
        <span className="sub">counted from calls already made, never probed</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      {/* §19. The counters below answer "what are the numbers". This
          answers "is anything wrong", which is why the page gets opened.
          Every verdict is derived from a counter already on this response,
          so the two cannot disagree. */}
      {pipelines && (
        <Panel
          title={`System health — ${live.data?.overall ?? "unknown"}`}
          note="Each part of the system, and one sentence saying why. Hover a reason for the technical detail."
        >
          <Table
            head={["", "Part", "State", "Why"]}
            rows={pipelines.map((p) => [
              <Dot
                key="d"
                tone={
                  p.status === "HEALTHY"
                    ? "ok"
                    : p.status === "DEGRADED"
                      ? "warn"
                      : p.status === "UNSUPPORTED"
                        ? "off"
                        : "bad"
                }
              />,
              <b key="n">{p.name}</b>,
              <Badge
                key="s"
                tone={
                  p.status === "HEALTHY"
                    ? "ok"
                    : p.status === "DEGRADED"
                      ? "warn"
                      : p.status === "UNSUPPORTED"
                        ? "muted"
                        : "bad"
                }
                title={
                  p.status === "UNSUPPORTED"
                    ? "Not a fault — this cannot be supported here."
                    : undefined
                }
              >
                {p.status}
              </Badge>,
              <span key="w" title={
                p.detail ? JSON.stringify(p.detail).slice(0, 400) : undefined
              }>
                {p.why}
              </span>,
            ])}
          />
        </Panel>
      )}

      <Body live={live}>
        {(d) => (
          <>
            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Bot" big
                    value={<><Dot tone="ok" /> online</>}
                    hint={`up ${Math.floor((d.uptime_seconds ?? 0) / 3600)}h`} />
              <Stat label="Active watches" value={num(d.watches?.active)}
                    to="/admin/live" big />
              <Stat label="Database"
                    value={<><Dot tone={d.store?.connected ? "ok" : "bad"} />{" "}
                      {d.store?.backend}</>}
                    hint={d.db_error ?? (d.db_latency_ms != null
                      ? `${d.db_latency_ms}ms round trip` : undefined)}
                    tone={d.db_error ? "bad" : undefined} />
              <Stat label="Schema" value={num(d.store?.schema_version)}
                    hint={`${num(d.store?.tables)} tables`} />
              <Stat label="Claude"
                    value={<><Dot tone={d.claude?.configured ? "ok" : "off"} />{" "}
                      {d.claude?.configured ? "on" : "off"}</>}
                    hint="enrichment only — watching never needs it" />
            </div>

            <div className="grid two">
              <Panel title="Explorers"
                     note="A refusal is the host having a bad minute, not a verdict on a token.">
                {typeof d.explorers === "object" ? (
                  <Table
                    dense
                    head={["Chain", "State"]}
                    rows={Object.entries(d.explorers).map(([k, v]) => [
                      <Chain chain={k} />,
                      String(v).includes("refus")
                        ? <Badge tone="warn">{String(v)}</Badge>
                        : <Badge tone="ok">{String(v)}</Badge>,
                    ])}
                  />
                ) : (
                  <p className="empty">{String(d.explorers)}</p>
                )}
                <p className="empty">{d.market}</p>
              </Panel>

              <Panel title="Providers, last hour"
                     actions={<Link to="/admin/api">detail →</Link>}>
                {"error" in (d.providers_1h ?? {}) ? (
                  <p className="empty">
                    {(d.providers_1h as { error: string }).error}
                  </p>
                ) : (
                  <Table
                    dense
                    head={["Provider", "Calls", "Live", "Fails", "429", "ms"]}
                    rows={Object.entries(
                      d.providers_1h as Record<string, {
                        calls: number; live: number; failures: number;
                        rate_limited: number; avg_ms: number | null }>,
                    ).map(([n, u]) => [
                      n, num(u.calls), num(u.live),
                      u.failures ? <span className="bad">{num(u.failures)}</span> : "0",
                      u.rate_limited ? <span className="warn">{num(u.rate_limited)}</span> : "0",
                      num(u.avg_ms),
                    ])}
                    empty="No provider call in the last hour."
                  />
                )}
              </Panel>
            </div>

            <div className="grid two">
              <Panel title="Database load"
                     note="Every query this process has run since it started. Slow means 250ms or more.">
                {d.db_queries ? (
                  <>
                    <div className="stats">
                      <Stat label="Queries a minute" value={num(d.db_queries.per_min)} />
                      <Stat label="Average" value={d.db_queries.avg_ms != null ? `${d.db_queries.avg_ms}ms` : "—"} />
                      <Stat label="Slow" value={num(d.db_queries.slow)}
                            tone={d.db_queries.slow ? "warn" : undefined} />
                      <Stat label="Reads / writes"
                            value={`${num(d.db_queries.reads)} / ${num(d.db_queries.writes)}`} />
                    </div>
                    {d.db_queries.slowest_sql && (
                      <p className="note">
                        Slowest, {d.db_queries.slowest_ms}ms: <code>{d.db_queries.slowest_sql}</code>
                      </p>
                    )}
                  </>
                ) : <p className="empty">Not measured on this server.</p>}
              </Panel>
              <Panel title="Dashboard API latency"
                     note="Per route, over its last 200 calls. The slowest first.">
                <Table
                  dense
                  head={["Route", "Calls", "p50", "p95", "5xx"]}
                  rows={(d.api_latency ?? []).map((r) => [
                    <code key="r">{r.route.replace("/admin/api", "")}</code>,
                    num(r.calls), `${r.p50_ms}ms`,
                    <span key="p" className={r.p95_ms >= 1000 ? "warn" : ""}>{r.p95_ms}ms</span>,
                    r.errors ? <span className="bad">{num(r.errors)}</span> : "0",
                  ])}
                  empty="No dashboard request measured yet."
                />
              </Panel>
            </div>

            <Panel title="This dashboard"
                   note="Requests this browser tab made to RayTrack's own API. The dashboard never calls a provider directly.">
              <div className="stats" style={{ marginBottom: 10 }}>
                <Stat label="Requests" value={num(dash.stats.requests)}
                      hint={`${(dash.stats.requests / minutes).toFixed(1)}/min since this tab opened`} />
                <Stat label="Shared" value={num(dash.stats.coalesced)}
                      hint="asked for while an identical request was in flight" />
                <Stat label="From memory" value={num(dash.stats.servedCached)}
                      hint="answered by a read another panel already made" />
                <Stat label="Failed" value={num(dash.stats.failures)}
                      tone={dash.stats.failures ? "warn" : undefined} />
              </div>
              <Table
                dense
                head={["Live read", "Panels", "Every", "State", "Age"]}
                rows={dash.resources.map((r) => [
                  <code key="p">{r.path}</code>,
                  num(r.readers),
                  r.every ? `${r.every}s` : "once",
                  <Badge key="s" tone={r.state === "error" ? "bad"
                    : r.state === "stale" ? "warn" : "ok"}>{r.state}</Badge>,
                  r.age == null ? "—" : `${Math.round(r.age)}s`,
                ])}
                empty="Nothing on this page is polling."
              />
            </Panel>

            <Panel title="Chains"
                   note="Cannot look for = a signal with no free source on that chain, not one the bot looked for and did not find.">
              <Table
                head={["Chain", "Watching", "Capabilities", "Cannot look for"]}
                rows={(d.chains ?? []).map((c) => [
                  <span><Chain chain={c.key} /> {c.name}</span>,
                  num(c.watching),
                  <span className="muted small">{c.capabilities.length}</span>,
                  <Missing signals={c.missing_signals} />,
                ])}
              />
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}

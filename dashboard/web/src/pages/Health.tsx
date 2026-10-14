import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { REFRESH, liveResources, liveStats, useLive } from "../lib/refresh";
import { navSamples, navSummary } from "../lib/perf";
import {
  Badge, Body, Chain, Dot, Freshly, Missing, Panel, Stat, Table, num,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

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
                  p50_ms: number; p95_ms: number; queries_p50?: number | null;
                  queries_max?: number | null; db_ms_avg?: number | null;
                  kb_avg?: number | null }[];
  uptime_seconds: number;
  providers?: { helius_quota?: HeliusQuota };
}

/** /health providers.helius_quota: a Helius key's allowance, apart from an
 *  ordinary 429 burst. `env` is the variable's NAME, never its value. */
interface HeliusQuota {
  state: "OK" | "EXHAUSTED" | "UNKNOWN";
  since?: number | null;
  next_probe_at?: number | null;
  key?: "alert" | "backfill";
  env?: string;
  calls_skipped?: number;
  why?: string | null;
  probing?: boolean;
  keys?: Record<string, HeliusQuota>;
}

function clockOf(ts?: number | null): string | null {
  return ts ? new Date(ts * 1000).toLocaleTimeString([], {
    hour: "2-digit", minute: "2-digit" }) : null;
}

/**
 * The Helius allowance banner. Production, 2026-10-14: the account answered
 * "max usage reached" to 2,748 calls in forty minutes and nothing on this
 * page said why wallets had stopped being judged. Shown only while a key is
 * EXHAUSTED; it names the env var to set in Railway, never a value.
 */
function HeliusQuotaBanner({ q }: { q?: HeliusQuota }) {
  const out = Object.values(q?.keys ?? {}).filter(
    (k) => k.state === "EXHAUSTED");
  if (!out.length) return null;
  return (
    <Panel title="Helius credits used up"
           note="Calls on this key are skipped, not retried, until one cheap probe call answers. Set a new key in Railway.">
      <div className="svc-grid">
        {out.map((k) => (
          <ServiceCard
            key={k.key}
            name={`Helius ${k.key === "backfill" ? "history" : "alert"} key`}
            status="BLOCKED"
            why={[
              `${k.env ?? "HELIUS_API_KEY"}: credit allowance used up`
                + (clockOf(k.since) ? ` since ${clockOf(k.since)}` : ""),
              k.probing ? "probing now"
                : clockOf(k.next_probe_at)
                  ? `next check ${clockOf(k.next_probe_at)}` : null,
              `${num(k.calls_skipped ?? 0)} calls skipped`,
              k.why ? `Helius said: ${k.why}` : null,
            ].filter(Boolean).join(" · ")}
          />
        ))}
      </div>
    </Panel>
  );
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


/**
 * One subsystem, one card.
 *
 * PARTIAL is deliberately not an error tone. A chain that cannot read wallet
 * history is not broken — it is a chain whose provider does not serve that,
 * and colouring it red would have an operator chasing a fault that does not
 * exist. That is the same distinction `chain.missing_signals()` exists for.
 */
function ServiceCard({ name, status, why, detail }: {
  name: string;
  status: string;
  why: string;
  detail?: unknown;
}) {
  const tone =
    status === "HEALTHY" ? "ok"
      : status === "DEGRADED" ? "warn"
        : status === "PARTIAL" || status === "UNSUPPORTED" ? "muted"
          : "bad";
  return (
    <div className={`svc svc-${tone}`}>
      <div className="svc-head">
        <Dot tone={tone === "muted" ? "off" : tone} />
        <b>{name}</b>
        <Badge tone={tone === "muted" ? "muted" : tone}>{status}</Badge>
      </div>
      <p title={detail ? JSON.stringify(detail).slice(0, 500) : undefined}>
        {why}
      </p>
    </div>
  );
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
      {/* The shared header (the 2026-10-14 UX brief). Its purpose is the
          registry's: it used to be the fragment "counted from calls already
          made, never probed" beside the title. */}
      <PageHeader
        title="Health"
        note="Every verdict below is derived from a counter already on this response -- calls the bot made, reads this dashboard served -- so a card and the numbers under it cannot disagree, and opening the page probes nothing."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      <HeliusQuotaBanner q={live.data?.providers?.helius_quota} />

      {/* §19. The counters below answer "what are the numbers". This
          answers "is anything wrong", which is why the page gets opened.
          Every verdict is derived from a counter already on this response,
          so the two cannot disagree. */}
      {pipelines && (
        <Panel
          title={`System health — ${live.data?.overall ?? "unknown"}`}
          // How a verdict is derived is the page header's note (said once).
          note="Each part of the system, and one sentence saying why."
        >
          {/* §25: cards rather than a table. An operations page is read by
              scanning for the one thing that is wrong, and a row of identical
              table rows is the worst shape for that -- the eye has nothing to
              catch on. A card carries its own state colour. */}
          <div className="svc-grid">
            {pipelines.map((p) => (
              <ServiceCard key={p.name} name={p.name} status={p.status}
                           why={p.why} detail={p.detail} />
            ))}
            {/* The chains are their own services and are NOT in `pipelines`,
                which folds them all into one "Wallet history" row. A chain
                that cannot read wallets at all is a different fact from an
                explorer having a bad minute, and §25 asks for both. */}
            {(live.data?.chains ?? []).map((c) => (
              <ServiceCard
                key={`chain:${c.key}`}
                name={c.name || c.key}
                status={c.missing_signals?.length ? "PARTIAL" : "HEALTHY"}
                why={
                  c.missing_signals?.length
                    ? `cannot look for: ${c.missing_signals.join(", ")}`
                    : `${c.capabilities.length} capabilities · watching ${c.watching}`
                }
                detail={{ capabilities: c.capabilities,
                          missing: c.missing_signals }}
              />
            ))}
          </div>
        </Panel>
      )}

      <Body live={live} what="the health report">
        {(d) => (
          <>
            {/* Conclusion-first tiles (SummaryTile): the figure, then what it
                was counted from. A row of five balances, never a hole. */}
            <SummaryRow label="System at a glance">
              <SummaryTile label="Bot" value={<><Dot tone="ok" /> online</>}
                           basis={`up ${Math.floor((d.uptime_seconds ?? 0) / 3600)}h`} />
              <SummaryTile label="Active watches" value={num(d.watches?.active)}
                           href="/admin/live" basis="live watches now · opens the Watchboard" />
              <SummaryTile label="Database"
                           value={<><Dot tone={d.store?.connected ? "ok" : "bad"} />{" "}
                             {d.store?.backend}</>}
                           basis={d.db_error ?? (d.db_latency_ms != null
                             ? `${d.db_latency_ms}ms round trip` : undefined)}
                           tone={d.db_error ? "bad" : undefined} />
              <SummaryTile label="Schema" value={num(d.store?.schema_version)}
                           basis={`${num(d.store?.tables)} tables`} />
              <SummaryTile label="Claude"
                           value={<><Dot tone={d.claude?.configured ? "ok" : "off"} />{" "}
                             {d.claude?.configured ? "on" : "off"}</>}
                           basis="enrichment only — watching never needs it" />
            </SummaryRow>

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
                  head={["Route", "Calls", "p50", "p95", "Queries", "DB", "Size", "5xx"]}
                  rows={(d.api_latency ?? []).map((r) => [
                    <code key="r">{r.route.replace("/admin/api", "")}</code>,
                    num(r.calls), `${r.p50_ms}ms`,
                    <span key="p" className={r.p95_ms >= 1000 ? "warn" : ""}>{r.p95_ms}ms</span>,
                    r.queries_p50 != null
                      ? <span key="q" title={`max ${r.queries_max}`}>{r.queries_p50}</span>
                      : <span key="q" className="muted">not measured</span>,
                    r.db_ms_avg != null ? `${r.db_ms_avg}ms` : <span key="d" className="muted">—</span>,
                    r.kb_avg != null ? `${r.kb_avg} KB` : <span key="k" className="muted">streamed</span>,
                    r.errors ? <span className="bad">{num(r.errors)}</span> : "0",
                  ])}
                  empty="No dashboard request measured yet."
                />
              </Panel>
            </div>

            {/* Part 46: what a click cost, split so the answer is actionable.
                A page that feels slow is one of three different problems and
                they need different work; this says which. */}
            <Panel title="Click latency"
                   note="Measured in this tab. Render is this browser building the page; the rest is waiting for the server.">
              {(() => {
                const sum = navSummary();
                const rows = navSamples();
                if (!rows.length)
                  return (
                    <p className="empty">
                      Nothing measured yet. Click through a few pages and come
                      back — this records the last {25} navigations in memory
                      and keeps none of it.
                    </p>
                  );
                return (
                  <>
                    <div className="stats" style={{ marginBottom: 10 }}>
                      <Stat label="Render" big
                            value={sum.render_p50 != null ? `${sum.render_p50}ms` : "—"}
                            hint="median, click to painted" />
                      <Stat label="To data" big
                            value={sum.data_p50 != null ? `${sum.data_p50}ms` : "—"}
                            hint={sum.data_p95 != null ? `p95 ${sum.data_p95}ms` : "not settled yet"}
                            tone={sum.data_p50 != null && sum.data_p50 > 1500 ? "warn" : undefined} />
                      <Stat label="Slowest API"
                            value={sum.api_p50 != null ? `${sum.api_p50}ms` : "—"}
                            hint="median of the slowest call per navigation"
                            tone={sum.api_p50 != null && sum.api_p50 > 500 ? "warn" : undefined} />
                      <Stat label="Render share"
                            value={sum.render_share != null ? `${Math.round(sum.render_share * 100)}%` : "—"}
                            hint="of the wait spent in this browser" />
                      <Stat label="Requests a click"
                            value={sum.requests_avg != null ? sum.requests_avg : "—"}
                            hint={sum.cache_rate != null
                              ? `${Math.round(sum.cache_rate * 100)}% answered from memory`
                              : undefined} />
                    </div>
                    <p className="note">{sum.verdict}</p>
                    <Table
                      dense
                      head={["Route", "Render", "To data", "Requests",
                             "From memory", "Slowest call"]}
                      rows={rows.map((r) => [
                        <code key="r">{r.route.replace("/admin/", "") || "home"}</code>,
                        r.render_ms != null ? `${r.render_ms}ms` : "—",
                        r.data_ms != null
                          ? <span key="d" className={r.data_ms > 1500 ? "warn" : ""}>{r.data_ms}ms</span>
                          : <span key="d" className="muted">still waiting</span>,
                        num(r.requests),
                        r.cached + r.coalesced
                          ? num(r.cached + r.coalesced)
                          : <span key="c" className="muted">0</span>,
                        r.slowest_api_ms != null
                          ? <span key="s" title={r.slowest_api ?? ""}>
                              {r.slowest_api_ms}ms <i className="muted">{r.slowest_api}</i>
                            </span>
                          : <span key="s" className="muted">no request</span>,
                      ])}
                      empty="Nothing measured yet."
                    />
                  </>
                );
              })()}
            </Panel>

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

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { REFRESH, liveResources, liveStats, useLive } from "../lib/refresh";
import { navSamples, navSummary } from "../lib/perf";
import {
  Badge, Body, Chain, Dot, Freshly, Missing, Panel, Table, ago, num,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import WorkspaceTabs from "../components/WorkspaceTabs";
import { EmptyBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { useChainSupport, type ChainRow, type FeatureCell, type FeatureKey } from "../components/ChainTabs";
import { HeliusQuotaBlocks, heliusExhausted, heliusKeyName, type HeliusQuota,
         Verdict, words } from "./OpsCommon";
import { ProgressBar } from "../components/ProgressBar";
import { hourWord } from "../lib/providerhour";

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
  watches: { active: number; by_chain: Record<string, number>;
             alerting?: number; cannot_alert?: number };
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
  /** What is SERVED (`dashboard/build_info`): null when it could not be read. */
  build?: BuildInfo | null;
}

interface BuildInfo {
  frontend: { entry: string | null; built_at: number | null;
              release_at_build: string | null; src_hash: string | null };
  backend: { release: string | null; commit: string | null; branch: string | null;
             deployment: string | null; process_started_at: number };
  source_hash: string | null;
  compatibility: "verified" | "mismatch" | "unknown";
  why: string;
}

const COMPAT_TONE = { verified: "ok", mismatch: "bad", unknown: "warn" } as const;

/** THE BUILD (owner, 2026-10-24: the live interface looked unchanged while
 *  the notes said otherwise). Every line is runtime metadata: the bundle's
 *  own build record, the backend's release and Railway's commit, and
 *  whether the bundle was built from the source deployed beside it. "This
 *  tab" compares the bundle THIS page loaded with the one the server holds,
 *  so a tab kept open across a deploy says so instead of looking unshipped. */
function BuildCard({ b }: { b: BuildInfo | null | undefined }) {
  if (!b) {
    return (
      <section className="card">
        <div className="card-head"><h2 className="card-title">Build</h2></div>
        <p className="muted">The server did not say what it is serving.</p>
      </section>
    );
  }
  const f = b.frontend, be = b.backend;
  const tabStale = !!f.src_hash && f.src_hash !== __RAYTRACK_SRC_HASH__;
  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">Build</h2>
        <Badge tone={COMPAT_TONE[b.compatibility]}>
          {b.compatibility === "verified" ? "Verified" : b.compatibility === "mismatch" ? "Mismatch" : "Unknown"}
        </Badge>
      </div>
      <dl className="kv-list">
        <div><dt>Frontend build</dt>
          <dd><code>{f.entry ?? "no build record"}</code>
            {f.built_at ? <> · built {ago(f.built_at)} ago</> : null}</dd></div>
        <div><dt>Backend release</dt>
          <dd>{be.release ?? "unknown"}
            {f.release_at_build && f.release_at_build !== be.release
              ? <> · bundle built at {f.release_at_build}</> : null}</dd></div>
        <div><dt>Commit</dt>
          <dd>{be.commit ? <code>{be.commit}</code> : "not reported by the host"}
            {be.branch ? <> · {be.branch}</> : null}</dd></div>
        <div><dt>Process started</dt>
          <dd>{ago(be.process_started_at)} ago{be.deployment ? <> · deployment <code>{be.deployment}</code></> : null}</dd></div>
        <div><dt>Compatibility</dt><dd>{b.why}</dd></div>
        <div><dt>This tab</dt>
          <dd>{tabStale
            ? <span className="warn">runs an older bundle — reload the page</span>
            : "runs the bundle the server holds"}</dd></div>
      </dl>
    </section>
  );
}

/** Problems first: BLOCKED, then DEGRADED (and a LIMITED chain), then
 *  everything else. */
const RANK: Record<string, number> = { BLOCKED: 0, DEGRADED: 1, LIMITED: 1 };

/** WHAT A CHAIN CAN DO NOW (the qa-discovery audit, H4): Health read
 *  "Every part of the system is working ... none degraded or blocked" and
 *  "Solana HEALTHY · 9 capabilities" -- the static registry's list -- while
 *  Providers said helius was not configured and Discovery refused every
 *  Solana holder scan. A chain's card is judged from the capability map
 *  (`coverage.chain_features`, `/chains`, the one map every chain control
 *  reads): a feature built but UNAVAILABLE now makes it LIMITED and names
 *  what cannot run and the key that would change it. UNSUPPORTED is no
 *  fault (no code path there). Before the map answers nothing is claimed. */
interface ChainNow { down: string[]; need: string; ok: number; built: number }
const featureName = (w: string | undefined, k: string) =>
  (w ?? k).replace(/\s*\(.*\)\s*$/, "");
function chainNow(row: ChainRow | undefined,
                  words: Partial<Record<FeatureKey, string>>): ChainNow | null {
  if (!row?.features) return null;
  const cells = Object.entries(row.features) as [FeatureKey, FeatureCell][];
  const down = cells.filter(([, f]) => f.state === "UNAVAILABLE");
  // The key that would change them ALL when there is one (Solana: the one
  // Helius key), else each feature's first.
  // A list of four alternatives is no instruction: past two, the map's own
  // short words for the first feature ("no history provider configured").
  const sets = down.map(([, f]) => f.env ?? []);
  const common = sets.length ? sets[0].filter((e) => sets.every((s) => s.includes(e))) : [];
  const env = common.length ? common : [...new Set(sets.map((s) => s[0]).filter(Boolean))];
  const need = env.length && env.length <= 2 ? `needs ${env.join(" or ")}`
    : (down[0]?.[1].short ?? "nothing configured serves them");
  return {
    down: down.map(([k]) => featureName(words[k], k)),
    need,
    ok: cells.filter(([, f]) => f.state === "OK").length,
    built: cells.filter(([, f]) => f.state !== "UNSUPPORTED").length,
  };
}
// What would change it FIRST, then the count, then the names: a card clamps
// its line, and the key is what an operator acts on.
const limitedWhy = (n: ChainNow) =>
  `${n.need} · ${n.down.length} of ${n.built} features cannot run now: ${n.down.join(", ")}`;
const byConcern = (a: Pipeline, b: Pipeline) =>
  (RANK[a.status] ?? 2) - (RANK[b.status] ?? 2);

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
          why: `${stale.length} live read${stale.length === 1 ? " is" : "s are"} showing the last good answer after a failed refresh` }
      : { name: "Dashboard", status: "HEALTHY",
          why: `${resources.length} live read${resources.length === 1 ? "" : "s"} answering from this tab` };
  return { pipeline, stats: { ...liveStats }, resources };
}


/** A §37 word as a sentence-case status: "LIMITED" -> "Limited". */
const said = (w: string) => {
  const t = words(w);
  return t.charAt(0).toUpperCase() + t.slice(1);
};

type Tone = "ok" | "warn" | "bad" | "muted";
const toneOf = (status: string): Tone =>
  status === "HEALTHY" ? "ok"
    : status === "DEGRADED" || status === "LIMITED" ? "warn"
      : status === "PARTIAL" || status === "UNSUPPORTED" ? "muted"
        : "bad";

/**
 * One subsystem, one tile (the redesign, 2026-10-15: Mission Control's
 * status tiles, 174.jpg). The name and its status chip, one sentence saying
 * why, and -- for a chain -- how many of the features built there can run
 * NOW, as the real fraction (the capability map's own count).
 *
 * PARTIAL is deliberately not an error tone. A chain that cannot read wallet
 * history is not broken — it is a chain whose provider does not serve that,
 * and colouring it red would have an operator chasing a fault that does not
 * exist. That is the same distinction `chain.missing_signals()` exists for.
 */
function ServiceRow({ name, status, why, detail, meter }: {
  name: string;
  status: string;
  why: string;
  detail?: unknown;
  meter?: { ok: number; of: number };
}) {
  const tone = toneOf(status);
  return (
    <tr>
      <th scope="row">{name}</th>
      <td><Badge tone={tone}>{said(status)}</Badge></td>
      <td title={detail ? JSON.stringify(detail).slice(0, 500) : undefined}>
        {why}
        {meter && (
        <div className="svc-meter">
          <ProgressBar value={meter.ok} max={meter.of} size="sm"
                       tone={meter.ok === meter.of ? "ok" : meter.ok ? "warn" : "bad"}
                       label={`${name}: features that can run now`}
                       valueText={`${meter.ok} of ${meter.of}`} />
          <span>{meter.ok} of {meter.of} features run now</span>
        </div>
        )}
      </td>
    </tr>
  );
}

/** The verdict card's tally: every part counted by its status, as one
 *  segmented bar and a legend of chips. Counted from the same parts the
 *  tiles draw, so the two cannot disagree. */
/** The statuses the verdict's title counts as needing attention: a degraded
 *  or blocked pipeline, a LIMITED chain (the title's own sets). */
const ATTENTION = ["BLOCKED", "DEGRADED", "LIMITED"];

function Tally({ statuses, label }: { statuses: string[]; label: string }) {
  const order = ["HEALTHY", "LIMITED", "DEGRADED", "BLOCKED", "PARTIAL", "UNSUPPORTED"];
  const counts = order.map((s) => [s, statuses.filter((x) => x === s).length] as const)
    .filter(([, n]) => n > 0);
  const total = statuses.length;
  // THE HEADLINE COUNTS WHAT NEEDS A LOOK, never "N healthy" (the review,
  // D6): the server calls a part with no calls yet ("Wallet history -- no
  // explorer calls yet") HEALTHY, and a big "4 of 9 healthy" amplified a
  // status nothing measured -- not called is not judged. The legend keeps
  // the server's own words, the same ones the tiles wear.
  const attention = statuses.filter((s) => ATTENTION.includes(s)).length;
  return (
    <div className="vh-tally">
      <div className="vh-count">
        <b>{attention}</b><span> of {total} {label} need{attention === 1 ? "s" : ""} attention</span>
      </div>
      <div className="vh-bar" role="img"
           aria-label={counts.map(([s, n]) => `${n} ${words(s)}`).join(", ")}>
        {counts.map(([s, n]) => (
          <span key={s} className={`vh-seg ${toneOf(s)}`} style={{ flexGrow: n }} />
        ))}
      </div>
      <ul className="vh-legend">
        {counts.map(([s, n]) => (
          <li key={s}><Dot tone={toneOf(s) === "muted" ? "off" : toneOf(s) as "ok" | "warn" | "bad"} />
            {said(s)} <b>{n}</b></li>
        ))}
      </ul>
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
  // The raw diagnostics are folded, and rendered only while open (as the
  // wallet page's Full analysis is): nothing below the fold measures,
  // reveals or re-renders for a reader who did not ask for it.
  const [diag, setDiag] = useState(false);

  // THE CONCLUSION, from the same rule the server's `overall` uses (any
  // BLOCKED, else any DEGRADED): the parts that need attention, by name.
  // This tab's own row is the dashboard's, and is named apart from them.
  const concerns = (live.data?.pipelines ?? [])
    .filter((p) => p.status === "BLOCKED" || p.status === "DEGRADED")
    .sort(byConcern);
  const dashBad = dash.pipeline.status !== "HEALTHY";
  const overall = live.data?.overall;
  // A used-up Helius allowance is not one of the server's pipelines, and
  // the verdict said "every part is working" directly above the block that
  // said Helius had no credits left. It is named in the conclusion too.
  const helius = heliusExhausted(live.data?.providers?.helius_quota);
  // Each chain against the capability map (H4): a LIMITED chain is a part
  // that needs attention too, named in the verdict.
  const support = useChainSupport();
  const nowOf = (key: string) => support.loaded
    ? chainNow(support.shown.find((r) => r.key === key), support.featureWords) : null;
  const limited = (live.data?.chains ?? [])
    .map((c) => ({ c, n: nowOf(c.key) }))
    .filter((x): x is { c: H["chains"][number]; n: ChainNow } => !!x.n && x.n.down.length > 0);
  // THIS DASHBOARD IS A PART TOO. `count` left it out, so with /health's
  // refreshes failing the header said STALE, the Dashboard card DEGRADED,
  // and the verdict -- amber, alert icon -- "Every part of the system is
  // working" over the line saying the reads had failed (the 2026-10-14 UX
  // brief's review, M1). When the server stops answering, the first thing
  // this page says must not be that everything works.
  const count = concerns.length + helius.length + limited.length + (dashBad ? 1 : 0);
  // The server's verdicts are its LAST GOOD answer while /health is stale.
  const lastGood = live.state === "stale";
  const verdictTone = overall === "BLOCKED" || helius.length ? "bad"
    : overall === "DEGRADED" || dashBad || limited.length ? "warn"
      : overall === "HEALTHY" ? "ok" : "muted";
  // The server's word covers its pipelines; a LIMITED chain is not
  // "HEALTHY" (H4). ONE word, for the verdict card and the tiles' title.
  const overallWord = live.data?.overall === "HEALTHY" && limited.length
    ? "LIMITED" : live.data?.overall ?? "unknown";

  // Each chain as a part, judged from the capability map (H4) -- the tiles
  // AND the verdict card's tally read this one list.
  const chainParts = (live.data?.chains ?? []).map((c) => {
    const n = nowOf(c.key);
    return {
      key: `chain:${c.key}`,
      name: c.name || c.key,
      status: n?.down.length ? "LIMITED"
        : c.missing_signals?.length ? "PARTIAL" : "HEALTHY",
      why: n?.down.length ? limitedWhy(n)
        : c.missing_signals?.length
          ? `cannot look for: ${c.missing_signals.join(", ")}`
          : n ? `${n.ok} of ${n.built} features working now · watching ${num(c.watching)}`
            : `watching ${num(c.watching)}`,
      detail: { capabilities: c.capabilities, missing: c.missing_signals },
      meter: n && n.built ? { ok: n.ok, of: n.built } : undefined,
    };
  });

  return (
    <div className="uniform-page">
      {/* The shared header (the 2026-10-14 UX brief). Its purpose is the
          registry's: it used to be the fragment "counted from calls already
          made, never probed" beside the title. */}
      <PageHeader
        title="Health"
        purpose="Pipeline, workers, and runtime"
        note="Every verdict below is derived from a counter already on this response -- calls the bot made, reads this dashboard served -- so a card and the numbers under it cannot disagree, and opening the page probes nothing."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />
      {!live.data && <WorkspaceTabs />}

      <HeliusQuotaBlocks q={live.data?.providers?.helius_quota} />

      <Body live={live} what="the health report">
        {(d) => {
          // What the folded diagnostics hold, counted, so the summary says
          // whether opening them is worth it (raw counters grouped into a
          // meaning -- the brief's own example).
          const p1h = "error" in (d.providers_1h ?? {}) ? null
            : d.providers_1h as Record<string, { calls: number; live: number;
                failures: number; rate_limited: number; avg_ms: number | null }>;
          const usage = p1h ? Object.values(p1h) : null;
          const calls = usage ? usage.reduce((a, u) => a + (u.calls ?? 0), 0) : null;
          const failed = usage ? usage.reduce((a, u) => a + (u.failures ?? 0), 0) : null;
          const rateLimited = usage ? usage.reduce((a, u) => a + (u.rate_limited ?? 0), 0) : null;
          const slow = (d.api_latency ?? []).filter((r) => r.p95_ms >= 1000).length;
          return (
          <>
            {/* THE KPI ROW (the redesign): four figures, each with what it
                was counted from. The schema rides the database's basis and
                the provider hour is a figure of its own -- it was a counter
                folded inside Diagnostics. */}
            {/* `wide`: above a phone a tile pads 24px, and at 1024 four
                across left ~125px inside -- "Provider calls · 1h" and
                "Active watches" broke onto two lines and dropped their
                figures below the others (the review, D7). Two by two there. */}
            <SummaryRow label="System at a glance" min={150} wide={200}>
              <SummaryTile label="Bot" value={<><Dot tone="ok" /> online</>}
                           basis={`up ${Math.floor((d.uptime_seconds ?? 0) / 3600)}h`} />
              <SummaryTile label="Provider calls · 1h" href="/admin/providers"
                           value={calls == null ? null : num(calls)}
                           basis={calls == null ? "the last hour's calls could not be read"
                             : `${num(failed)} failed · ${num(rateLimited)} rate limited`} />
              <SummaryTile label="Database"
                           value={<><Dot tone={d.store?.connected ? "ok" : "bad"} />{" "}
                             {d.store?.backend}</>}
                           basis={d.db_error ?? [
                             d.db_latency_ms != null ? `${d.db_latency_ms}ms round trip` : null,
                             d.store?.schema_version != null
                               ? `schema v${d.store.schema_version}, ${num(d.store?.tables)} tables` : null,
                           ].filter(Boolean).join(" · ")}
                           tone={d.db_error ? "bad" : undefined} />
              {/* The status bar's figure: seats that can alert, the rest said. */}
              <SummaryTile label="Active watches" value={num(d.watches?.alerting ?? d.watches?.active)}
                           href="/admin/live"
                           basis={d.watches?.alerting == null ? "live watches now · opens the Watchboard"
                             : `alerting now${d.watches.cannot_alert ? ` · +${num(d.watches.cannot_alert)} cannot alert` : ""} · opens the Watchboard`} />
            </SummaryRow>

            {/* MAIN + SIDE (the redesign): the parts are the working area;
                the provider hour and the runtime facts support it. */}
            <WorkspaceTabs />
            <div className="uniform-layout sys-grid">
              <div>
                {pipelines && (
                  <Panel title="Pipeline status"
                         // How a verdict is derived is the page header's note (said once).
                         note="Each part of the system, and one sentence saying why.">
                    {/* §25: tiles rather than a table. An operations page is read
                        by scanning for the one thing that is wrong, and a row of
                        identical table rows is the worst shape for that -- the
                        eye has nothing to catch on. A tile carries its state. */}
                    <div className="uniform-table-scroll">
                    <table className="uniform-service-table">
                      <thead><tr><th scope="col">Service</th><th scope="col">State</th><th scope="col">Detail</th></tr></thead>
                      <tbody>
                      {[...pipelines].sort(byConcern).map((p) => (
                        <ServiceRow key={p.name} name={p.name} status={p.status}
                                     why={p.why} detail={p.detail} />
                      ))}
                      {/* The chains are their own services and are NOT in
                          `pipelines`, which folds them all into one "Wallet
                          history" row. A chain that cannot read wallets at all
                          is a different fact from an explorer having a bad
                          minute, and §25 asks for both. */}
                      {chainParts.map((c) => (
                        <ServiceRow key={c.key} name={c.name} status={c.status}
                                     why={c.why} detail={c.detail} meter={c.meter} />
                      ))}
                      </tbody>
                    </table>
                    </div>
                  </Panel>
                )}
              </div>
              <aside>
                <section className="card">
                  <div className="card-head"><h2 className="card-title">Runtime</h2></div>
                  <dl className="kv-list">
                    <div><dt>Dashboard routes</dt>
                      <dd>{num((d.api_latency ?? []).length)} measured
                        {slow ? <>, <span className="warn">{slow} slow</span> (p95 1s or more)</> : ", none slow"}</dd></div>
                    <div><dt>Queries</dt>
                      <dd>{d.db_queries ? `${num(d.db_queries.per_min)} a minute, ${num(d.db_queries.slow)} slow`
                        : "not measured on this server"}</dd></div>
                    <div><dt>This tab</dt>
                      <dd>{num(dash.stats.requests)} requests, {num(dash.stats.failures)} failed</dd></div>
                    <div><dt>Claude</dt>
                      <dd>{d.claude?.configured ? "on" : "off"} · enrichment only, watching never needs it</dd></div>
                  </dl>
                </section>
                <BuildCard b={d.build} />
                <section className="card">
                  <div className="card-head">
                    <h2 className="card-title">Providers · last hour</h2>
                    <span className="card-actions"><Link to="/admin/providers">all providers →</Link></span>
                  </div>
                  {!p1h ? (
                    <p className="muted small">
                      Provider usage could not be read: {(d.providers_1h as { error: string }).error}
                    </p>
                  ) : !Object.keys(p1h).length ? (
                    <EmptyBlock title="No provider was called in the last hour."
                                checked="every provider call made in the last hour" />
                  ) : (
                    <ul className="hp-list">
                      {Object.entries(p1h)
                        .sort((x, y) => (y[1].calls ?? 0) - (x[1].calls ?? 0))
                        .map(([name, u]) => {
                          // The SAME word the Command Centre and Providers use.
                          const word = hourWord(u);
                          return (
                            <li key={name}>
                              <span className="hp-name"><b>{name}</b>
                                <span>{num(u.calls)} calls{u.failures ? ` · ${num(u.failures)} failed` : ""}</span>
                              </span>
                              <Badge tone={word === "OK" ? "ok" : word === "FAILING" ? "bad" : "warn"}>
                                {word === "OK" ? "OK" : said(word.replace(" ", "_"))}
                              </Badge>
                            </li>
                          );
                        })}
                    </ul>
                  )}
                </section>
              </aside>
            </div>

      {pipelines && (
        <section className={`card vh vh-${verdictTone}`} aria-label="System verdict">
          <div className="vh-main">
            <p className={`vh-word ${verdictTone}`}>{said(overallWord)}</p>
            <Verdict
              tone={verdictTone}
              icon={count ? "alert" : "heart"}
              title={count
                ? `${count} part${count === 1 ? "" : "s"} of the system need${count === 1 ? "s" : ""} attention: ${
                    [...concerns.map((p) => p.name), ...helius.map(heliusKeyName),
                     ...limited.map(({ c }) => c.name || c.key),
                     ...(dashBad ? ["This dashboard"] : [])].join(", ")}`
                : overall === "HEALTHY" ? "Every part of the system is working"
                  : `System health: ${(overall ?? "unknown").toLowerCase()}`}>
              {/* THE CONCLUSION, NOT THE REPORT (the rd-command review, D1,
                  2026-10-15): a line per part here -- env-var names and whole
                  feature lists -- repeated its tile word for word, ran ~530px
                  on a phone before the first figure, and showed three of five
                  named parts with no "more" hint for the rest. The title names
                  every part; each tile below says why. */}
              {(concerns.length + limited.length) > 0 && (
                <p className="sb-line sb-hint">Each part says why, and what would fix it, in its tile below.</p>
              )}
              {/* A used-up Helius key is NAMED in the title only: the provider
                  block directly below says it in full, and a line here said the
                  same thing again (the review, L6). */}
              {dashBad && (
                <p className="sb-line"><b>This dashboard</b> {dash.pipeline.why}
                  {lastGood ? "; the verdicts below are the server's last good answer." : "."}</p>
              )}
              {!count && overall === "HEALTHY" && (
                <p className="sb-line sb-hint">
                  Counted from calls already made: {live.data?.pipelines?.length ?? 0} parts and{" "}
                  {live.data?.chains?.length ?? 0} chains below, none degraded or blocked.
                </p>
              )}
            </Verdict>
          </div>
          <Tally label="parts"
                 statuses={[...pipelines.map((p) => p.status), ...chainParts.map((c) => c.status)]} />
        </section>
      )}

            <details className="run-more diag" open={diag}
                     onToggle={(e) => setDiag((e.target as HTMLDetailsElement).open)}>
              <summary>
                Diagnostics: explorers, provider calls, database load, latency,
                this dashboard and chains
                <span className="diag-sum">
                  {calls == null ? " · provider usage could not be read"
                    : ` · ${num(calls)} provider calls in the last hour, ${num(failed)} failed, ${num(rateLimited)} rate limited`}
                  {slow ? ` · ${slow} slow route${slow === 1 ? "" : "s"}` : ""}
                </span>
              </summary>
              {diag && (
              <>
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
                  <p className="muted">{String(d.explorers)}</p>
                )}
                <p className="muted small">{d.market}</p>
              </Panel>

              <Panel title="Providers, last hour"
                     actions={<Link to="/admin/api">detail →</Link>}>
                {"error" in (d.providers_1h ?? {}) ? (
                  <p className="muted">
                    Provider usage could not be read: {(d.providers_1h as { error: string }).error}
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
                    <SummaryRow label="Database load" min={130}>
                      <SummaryTile label="Queries a minute" value={num(d.db_queries.per_min)} />
                      <SummaryTile label="Average" value={d.db_queries.avg_ms != null ? `${d.db_queries.avg_ms}ms` : "—"} />
                      <SummaryTile label="Slow" value={num(d.db_queries.slow)}
                                   tone={d.db_queries.slow ? "warn" : undefined}
                                   basis="250ms or more" />
                      <SummaryTile label="Reads / writes"
                                   value={`${num(d.db_queries.reads)} / ${num(d.db_queries.writes)}`} />
                    </SummaryRow>
                    {d.db_queries.slowest_sql && (
                      <p className="note">
                        Slowest, {d.db_queries.slowest_ms}ms: <code>{d.db_queries.slowest_sql}</code>
                      </p>
                    )}
                  </>
                ) : <EmptyBlock title="Not measured on this server."
                                checked="this process's query counters" />}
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
                    <EmptyBlock title="Nothing measured yet."
                                checked="this tab's navigations"
                                why={`Click through a few pages and come back — this records the last ${25} navigations in memory and keeps none of it.`} />
                  );
                return (
                  <>
                    <SummaryRow label="Click latency" min={130}>
                      <SummaryTile label="Render"
                                   value={sum.render_p50 != null ? `${sum.render_p50}ms` : "—"}
                                   basis="median, click to painted" />
                      <SummaryTile label="To data"
                                   value={sum.data_p50 != null ? `${sum.data_p50}ms` : "—"}
                                   basis={sum.data_p95 != null ? `p95 ${sum.data_p95}ms` : "not settled yet"}
                                   tone={sum.data_p50 != null && sum.data_p50 > 1500 ? "warn" : undefined} />
                      <SummaryTile label="Slowest API"
                                   value={sum.api_p50 != null ? `${sum.api_p50}ms` : "—"}
                                   basis="median of the slowest call per navigation"
                                   tone={sum.api_p50 != null && sum.api_p50 > 500 ? "warn" : undefined} />
                      <SummaryTile label="Render share"
                                   value={sum.render_share != null ? `${Math.round(sum.render_share * 100)}%` : "—"}
                                   basis="of the wait spent in this browser" />
                      <SummaryTile label="Requests a click"
                                   value={sum.requests_avg != null ? sum.requests_avg : "—"}
                                   basis={sum.cache_rate != null
                                     ? `${Math.round(sum.cache_rate * 100)}% answered from memory`
                                     : undefined} />
                    </SummaryRow>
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
              <SummaryRow label="This dashboard's requests" min={130}>
                <SummaryTile label="Requests" value={num(dash.stats.requests)}
                             basis={`${(dash.stats.requests / minutes).toFixed(1)}/min since this tab opened`} />
                <SummaryTile label="Shared" value={num(dash.stats.coalesced)}
                             basis="asked for while an identical request was in flight" />
                <SummaryTile label="From memory" value={num(dash.stats.servedCached)}
                             basis="answered by a read another panel already made" />
                <SummaryTile label="Failed" value={num(dash.stats.failures)}
                             tone={dash.stats.failures ? "warn" : undefined} />
              </SummaryRow>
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
            </details>
          </>
          );
        }}
      </Body>
    </div>
  );
}

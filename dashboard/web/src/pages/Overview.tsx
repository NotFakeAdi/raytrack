// The Command Centre: what happened, what to look at, is anything wrong.
//
// §1 and §3. This is an operator's home screen, not a report. The six numbers
// are fixed at the top; below them, sections in the order of the questions
// somebody actually opens it with:
//
//   LIVE ALERTS               what fired
//   INTERESTING DEPLOYMENTS   the newest pipeline
//   LAUNCHPAD ACTIVITY        which platforms are launching, and how sure we are
//   TOP WALLETS TO WATCH      who to look at next
//   SYSTEM WARNINGS           only what is actually wrong
//   ALPHA FEED                a browse, for when none of the above answered
//
// The sections can be reordered or hidden, and the default restored. Held in
// this browser only: there is no per-operator settings store to put it in, and
// inventing one for a layout preference would be a second settings system.
//
// ONE request for the numbers, not ten. `/command` returns the lot on one
// clock, launchpad activity included; the only other read is the alert list,
// and hiding that section stops its request.

import { useCallback, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import Kpi, { type Trend } from "../components/Kpi";
import { Icon, type IconName } from "../lib/icons";
import { Actionable, RiskCell, Tradeable } from "../lib/verdicts";
import { lpStatus, strong, type Launchpads } from "../lib/launchpads";
import { REFRESH, useLive } from "../lib/refresh";
import { packGrid } from "../lib/masonry";
import { PinnedAndRecent } from "../components/Workspace";
import { eventHref, type Event as FeedEvent } from "../components/ActivityFeed";
import {
  Badge,
  Body,
  Chain,
  DataState,
  Freshly,
  Metric,
  Panel,
  Signal,
  Stat,
  Table,
  TokenLink,
  WalletLink,
  ago,
  num,
  usd,
} from "../lib/ui";

interface AlertRow {
  id: number; chain: string; token: string; symbol: string | null;
  alert_type: string; triggered_at: number; peak_roi_pct: number | null;
  wallet_count?: number | null;
}
interface DeployAlert {
  deployment_id: number; chain: string; token: string; symbol: string | null;
  trigger: string; score: number | null; deployer: string | null;
  deployer_worth: number | null; sent_at: number;
  tradeability_state?: string | null; risk_level?: string | null;
  // Optional, and the optionality is the point: `RiskCell` tells an absent
  // list ("this surface did not fetch them") from an empty one ("the
  // validator found none"), and only the second may say "nothing flagged".
  risk_flags?: string[] | null;
  actionability?: string | null;
}
interface Cand {
  chain: string; address: string; discovery_value: number | null;
  discovery_count: number | null; unique_tokens: number | null;
  recommend?: { evidence: string[]; confidence: string };
}
interface Warning { name: string; status: string; why: string }
interface Cmd {
  ok: boolean; reason?: string;
  alerts_window: number; alerts_total: number; uptime_seconds: number;
  watches: { active: number; by_chain: Record<string, number> };
  counts: { wallets: number; scored: number; watchers: number;
            discovered_24h: number; suggested: number;
            status: Record<string, number> };
  alpha: { chain?: string; wallet?: string; token?: string | null;
           symbol?: string | null; alert_type?: string | null; ts: number;
           why: string }[];
  candidates: Cand[];
  deployments: {
    recent: DeployAlert[];
    funnel: Record<string, number>;
    deployers: Record<string, number>;
  };
  tracking: { active: number; due_now: number; checks: number };
  /** Null when the launchpad read failed; absent from an older server. */
  launchpads?: Launchpads | null;
  queue?: {
    waiting: number | null; arrivals_per_min: number | null;
    throughput_per_min: number | null; oldest_waiting_age: number | null;
    freshness_window_seconds: number | null;
    outcomes_24h: { detected: number | null; enriched_pct: number | null;
                    stale_pct: number | null; enrich_wait_p50: number | null;
                    enrich_wait_p95: number | null };
  } | null;
  providers?: Record<string, { calls: number | null; failures: number | null;
                               rate_limited: number | null; avg_ms: number | null }> | null;
  /** Null when the feed could not be read; absent from an older server. */
  activity?: FeedEvent[] | null;
  warnings: Warning[];
  overall: "HEALTHY" | "DEGRADED" | "BLOCKED";
  hours: number;
  /** This window against the previous one; null when it could not be read. */
  trends?: {
    alerts: Trend & { series: number[] | null };
    deployments: Trend & { series: number[] | null };
    deployment_alerts: Trend;
    wallets_seen: Trend;
  } | null;
}

/** Part 15: the things an operator opens this page to do. Every one works:
 *  a route that exists, or the palette opened with a narrower prompt. */
const QUICK: { label: string; sub: string; icon: IconName; to?: string; hint?: string }[] = [
  { label: "Search token", sub: "CA, symbol or name", icon: "search",
    hint: "Paste a token contract, or type a symbol or name…" },
  { label: "Search wallet", sub: "address or label", icon: "wallet",
    hint: "Paste a wallet address…" },
  { label: "Deployments", sub: "deployment intel", icon: "radar", to: "/admin/deployments" },
  { label: "Wallet alerts", sub: "what fired", icon: "bell", to: "/admin/alerts" },
  { label: "Launchpads", sub: "per platform", icon: "rocket", to: "/admin/deployments?tab=launchpads" },
  { label: "Watchboard", sub: "live watches", icon: "eye", to: "/admin/live" },
  { label: "Discover wallets", sub: "from a token's holders", icon: "compass", to: "/admin/discovery" },
  { label: "Run holder scan", sub: "reads holders, ranks wallets", icon: "scan", to: "/admin/discovery?focus=1" },
];

function uptime(s: number): string {
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 172800) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

// ----------------------------------------------------------------- layout --

const DEFAULT_ORDER = [
  "alerts", "wallets", "deployments", "launchpads", "queue", "providers",
  "activity", "warnings", "alpha", "workspace",
] as const;
type WidgetId = (typeof DEFAULT_ORDER)[number];
const TITLES: Record<WidgetId, string> = {
  alerts: "Live alerts",
  deployments: "New deployments",
  launchpads: "Launchpad activity",
  wallets: "Wallet opportunities",
  queue: "Queue health",
  providers: "Provider health",
  activity: "Recent activity",
  warnings: "System warnings",
  alpha: "Alpha feed",
  workspace: "Pinned and recent",
};
const LAYOUT_KEY = "raytrack.command.layout";

interface Layout { order: WidgetId[]; hidden: WidgetId[] }

function loadLayout(): Layout {
  const known = DEFAULT_ORDER as readonly string[];
  try {
    const v = JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "") as Partial<Layout>;
    const order = (v.order ?? []).filter((id) => known.includes(id)) as WidgetId[];
    // A section added after the layout was saved is appended, not lost.
    for (const id of DEFAULT_ORDER) if (!order.includes(id)) order.push(id);
    const hidden = (v.hidden ?? []).filter((id) => known.includes(id)) as WidgetId[];
    return { order, hidden };
  } catch {
    return { order: [...DEFAULT_ORDER], hidden: [] };
  }
}

function useLayout() {
  const [layout, set] = useState<Layout>(loadLayout);
  const save = (next: Layout) => {
    set(next);
    try {
      localStorage.setItem(LAYOUT_KEY, JSON.stringify(next));
    } catch {
      /* not remembered, still applied */
    }
  };
  return {
    layout,
    move: (id: WidgetId, by: -1 | 1) => {
      const visible = layout.order.filter((w) => !layout.hidden.includes(w));
      const i = visible.indexOf(id);
      const j = i + by;
      if (i < 0 || j < 0 || j >= visible.length) return;
      const swap = visible[j];
      const order = [...layout.order];
      const a = order.indexOf(id);
      const b = order.indexOf(swap);
      [order[a], order[b]] = [order[b], order[a]];
      save({ ...layout, order });
    },
    hide: (id: WidgetId) => save({ ...layout, hidden: [...layout.hidden, id] }),
    show: (id: WidgetId) =>
      save({ ...layout, hidden: layout.hidden.filter((w) => w !== id) }),
    reset: () => save({ order: [...DEFAULT_ORDER], hidden: [] }),
  };
}

// ------------------------------------------------------------------- page --

//: The window this whole page describes. One constant, because the
//: header, the alerts KPI and the Live alerts widget all have to mean
//: the same 24 hours -- the widget used to ask for no window at all.
const COMMAND_HOURS = 24;

export default function Overview() {
  const nav = useNavigate();
  const { layout, move, hide, show, reset } = useLayout();
  const [editing, setEditing] = useState(false);
  const hidden = (id: WidgetId) => layout.hidden.includes(id);

  // A callback ref, not an effect: the grid element is replaced whenever
  // the widget list changes identity, and an effect keyed on [] would keep
  // observing the detached one.
  //
  // THE TEARDOWN IS CALLED BY HAND. `packGrid` returns a cleanup and this
  // returned it -- which React 18 IGNORES: a cleanup returned from a
  // callback ref is only honoured from React 19, and returning one there
  // is otherwise a type error waiting to be a leak. So every re-render
  // that replaced the grid left its MutationObserver, its ResizeObserver
  // and a pending timer attached to a detached node, for the life of the
  // tab. React calls the ref with null on detach; that is where the
  // cleanup belongs until the whole app is on 19.
  const teardown = useRef<null | (() => void)>(null);
  const packed = useCallback((el: HTMLDivElement | null) => {
    teardown.current?.();
    teardown.current = null;
    if (!el) return;
    teardown.current = packGrid(el);
  }, []);

  const live = useLive<Cmd>(`/command?hours=${COMMAND_HOURS}`,
                            { interval: REFRESH.active });
  // WINDOWED, like the header above it and the KPI beside it. The
  // route adds no time bound of its own, so this returned the newest
  // eight alerts of ALL TIME under a heading reading "last 24h" and
  // next to a count that really was 24h -- on a quiet day the widget
  // listed last week while the tile said 0.
  const alerts = useLive<{ alerts: AlertRow[] }>(
    `/alerts?limit=8&hours=${COMMAND_HOURS}`, {
    interval: REFRESH.active,
    skip: hidden("alerts"),
    // WITHOUT `isEmpty` THE PANEL'S OWN EMPTY STATE NEVER RENDERS.
    // `Body` shows it for `state === "empty"` and nothing else sets that
    // state, so a quiet 24 hours rendered an empty <Table> and the table's
    // generic "Nothing recorded yet." -- in place of the sentence written
    // here precisely because a quiet market is not a failure and the
    // generic line reads like one.
    isEmpty: (x) => !((x as { alerts?: unknown[] })?.alerts?.length),
  });
  const d = live.data;
  const dep = d?.deployments;

  const visible = layout.order.filter((id) => !hidden(id));

  const controls = (id: WidgetId, fallback: React.ReactNode) => {
    if (!editing) return fallback;
    const i = visible.indexOf(id);
    return (
      <span className="widget-ctl">
        <button className="tiny" disabled={i === 0} onClick={() => move(id, -1)}
                aria-label={`Move ${TITLES[id]} up`}>↑</button>
        <button className="tiny" disabled={i === visible.length - 1}
                onClick={() => move(id, 1)}
                aria-label={`Move ${TITLES[id]} down`}>↓</button>
        <button className="tiny" onClick={() => hide(id)}>Hide</button>
      </span>
    );
  };

  const widgets: Record<WidgetId, () => React.ReactNode> = {
    alerts: () => (
      <Panel title={TITLES.alerts} live={alerts}
             actions={controls("alerts", <Link to="/admin/alerts">all alerts →</Link>)}>
        <Body live={alerts}
              empty="No alert fired in this window. That is a quiet market or a quiet watchlist, not a failure.">
          {(a) => (
            <Table
              dense
              head={["When", "Token", "Chain", "Type", "Peak"]}
              onRow={(i) => nav(`/admin/alerts/${a.alerts[i].id}`)}
              rows={(a.alerts ?? []).map((r) => [
                ago(r.triggered_at),
                <TokenLink chain={r.chain} token={r.token} symbol={r.symbol} />,
                <Chain chain={r.chain} />,
                <Signal kind={r.alert_type} />,
                r.peak_roi_pct == null
                  ? <DataState state="not_measured" />
                  : <b className={r.peak_roi_pct >= 0 ? "ok" : "bad"}>
                      {r.peak_roi_pct.toFixed(0)}%
                    </b>,
              ])}
            />
          )}
        </Body>
      </Panel>
    ),

    deployments: () => (
      <Panel title={TITLES.deployments} live={live}
             note={editing ? undefined : "Signal is about the deployer; tradeability and risk are about the token."}
             actions={controls("deployments",
               <Link to="/admin/deployments">deployment intel →</Link>)}>
        <Body live={live} empty="No deployment alert in this window.">
          {() =>
            dep?.recent?.length ? (
              <Table
                dense
                head={["When", "Token", "Chain", "Trigger", "Signal",
                       "Tradeability", "Risk", "Deployer", "Wealth", "Action"]}
                // The token page, which exists. This used to open
                // /deployments?token=..., a filter the page never read, so
                // the click landed on an unfiltered table.
                onRow={(i) =>
                  nav(`/admin/tokens/${dep.recent[i].chain}/${dep.recent[i].token}`)}
                rows={dep.recent.map((r) => [
                  ago(r.sent_at),
                  <TokenLink chain={r.chain} token={r.token} symbol={r.symbol} />,
                  <Chain chain={r.chain} />,
                  <span className="small">{r.trigger?.replace(/_/g, " ")}</span>,
                  <Metric value={r.score} format={(v) => v.toFixed(0)} />,
                  <Tradeable state={r.tradeability_state} />,
                  <RiskCell level={r.risk_level} flags={r.risk_flags} />,
                  r.deployer
                    ? <WalletLink chain={r.chain} address={r.deployer} />
                    : <DataState state="unknown" />,
                  r.deployer_worth == null
                    ? <DataState state="unknown" />
                    : usd(r.deployer_worth),
                  <Actionable mode={r.actionability} />,
                ])}
              />
            ) : (
              <p className="empty">
                No deployment alert in this window —{" "}
                {num(dep?.funnel?.detected)} detected,{" "}
                {num(dep?.funnel?.deployer_resolved)} with a deployer identified.
              </p>
            )
          }
        </Body>
      </Panel>
    ),

    launchpads: () => (
      <Panel title={TITLES.launchpads} live={live}
             actions={controls("launchpads",
               <Link to="/admin/deployments?tab=launchpads">launchpads →</Link>)}>
        <Body live={live} empty="No launchpad data yet.">
          {(o) => {
            const l = o.launchpads;
            if (l === null)
              return (
                <p className="muted">
                  The launchpad read failed on the server. The Launchpads tab
                  shows the same table and says why.
                </p>
              );
            if (!l?.protocols?.length)
              return <p className="muted">No launchpad data yet.</p>;
            return (
              <Table
                dense
                head={["Launchpad", "Status", "Launches 24h", "Proven", "Last seen"]}
                onRow={() => nav("/admin/deployments?tab=launchpads")}
                rows={l.protocols.map((p) => {
                  const st = lpStatus(p);
                  return [
                    <b>{p.name}</b>,
                    <Badge tone={st.tone} title={p.why}>{st.word}</Badge>,
                    num(p.detected),
                    p.detected ? `${num(strong(p))} / ${num(p.detected)}` : "—",
                    p.last_seen_age == null ? "—" : ago(l.now - p.last_seen_age),
                  ];
                })}
              />
            );
          }}
        </Body>
      </Panel>
    ),

    wallets: () => (
      <Panel title={TITLES.wallets} live={live}
             note={editing ? undefined : "Suggestions. Nothing here promotes itself — you approve."}
             actions={controls("wallets", <Link to="/admin/candidates">queue →</Link>)}>
        <Body live={live} empty="Nothing is being suggested yet.">
          {(o) =>
            o.candidates?.length ? (
              <Table
                dense
                head={["Wallet", "Chain", "Discovery", "Sightings", "Tokens",
                       "Why", "Confidence"]}
                onRow={(i) => nav(
                  `/admin/wallets/${o.candidates[i].chain}/`
                  + `${o.candidates[i].address}?from=candidates`)}
                rows={o.candidates.map((r) => [
                  <WalletLink chain={r.chain} address={r.address}
                              from="candidates" />,
                  <Chain chain={r.chain} />,
                  <Metric value={r.discovery_value}
                          format={(v) => v.toFixed(0)}
                          missing="insufficient" />,
                  <Metric value={r.discovery_count} />,
                  <Metric value={r.unique_tokens} />,
                  <span className="small">
                    {(r.recommend?.evidence ?? []).slice(0, 2).join(" · ")}
                  </span>,
                  <Badge tone={r.recommend?.confidence === "high" ? "ok" : "muted"}>
                    {r.recommend?.confidence ?? "none"}
                  </Badge>,
                ])}
              />
            ) : (
              <p className="empty">
                Nothing is being suggested. Discovery value needs three
                sightings and three graded outcomes, so the queue fills over
                days rather than minutes.
              </p>
            )
          }
        </Body>
      </Panel>
    ),

    warnings: () => (
      <Panel title={TITLES.warnings} live={live}
             actions={controls("warnings", <Link to="/admin/health">health →</Link>)}>
        <Body live={live} empty="">
          {(o) =>
            o.warnings?.length ? (
              <Table
                dense
                head={["Subsystem", "State", "What is happening"]}
                onRow={() => nav("/admin/health")}
                rows={o.warnings.map((w) => [
                  <b>{w.name}</b>,
                  <Badge tone={w.status === "BLOCKED" ? "bad" : "warn"}>
                    {w.status}
                  </Badge>,
                  w.why,
                ])}
              />
            ) : (
              <p className="empty ok">Nothing is degraded or blocked.</p>
            )
          }
        </Body>
      </Panel>
    ),

    queue: () => (
      <Panel title={TITLES.queue} live={live}
             actions={controls("queue", <Link to="/admin/deployments?tab=unresolved">queue →</Link>)}>
        <Body live={live}>
          {(o) => {
            const q = o.queue;
            if (!q) return <p className="muted">The enrichment worker has not reported yet — <DataState state="not_measured" />.</p>;
            const a = q.arrivals_per_min, t = q.throughput_per_min;
            const behind = a != null && t != null && a > t;
            return (
              <div className="stats">
                <Stat label="Waiting" value={num(q.waiting)}
                      tone={behind ? "warn" : undefined} />
                <Stat label="In / out per min"
                      value={`${a != null ? a.toFixed(0) : "—"} / ${t != null ? t.toFixed(0) : "—"}`}
                      tone={behind ? "warn" : "ok"}
                      hint={behind ? "arriving faster than enriched" : "keeping up"} />
                <Stat label="Oldest waiting"
                      value={q.oldest_waiting_age != null ? `${Math.round(q.oldest_waiting_age / 60)}m` : "—"}
                      hint={q.freshness_window_seconds ? `stale after ${Math.round(q.freshness_window_seconds / 60)}m` : undefined} />
                <Stat label="Stale (24h)"
                      value={q.outcomes_24h?.stale_pct != null ? `${q.outcomes_24h.stale_pct}%` : "—"}
                      tone={(q.outcomes_24h?.stale_pct ?? 0) > 20 ? "warn" : undefined}
                      hint={q.outcomes_24h?.enriched_pct != null ? `${q.outcomes_24h.enriched_pct}% enriched` : undefined} />
              </div>
            );
          }}
        </Body>
      </Panel>
    ),

    providers: () => (
      <Panel title={TITLES.providers} live={live}
             note={editing ? undefined : "Last hour, from calls already made — nothing here probes a provider."}
             actions={controls("providers", <Link to="/admin/api">usage →</Link>)}>
        <Body live={live}>
          {(o) => !o.providers ? (
            <p className="muted">Usage could not be read — <DataState state="unavailable" />.</p>
          ) : !Object.keys(o.providers).length ? (
            <p className="muted">No provider was called in the last hour.</p>
          ) : (
            <Table
              dense
              head={["Provider", "Calls", "Failed", "429", "State"]}
              onRow={() => nav("/admin/api")}
              rows={Object.entries(o.providers)
                .sort((x, y) => (y[1].calls ?? 0) - (x[1].calls ?? 0))
                .map(([name, p]) => {
                  const calls = p.calls ?? 0;
                  const bad = calls ? (p.failures ?? 0) / calls : 0;
                  const word = (p.rate_limited ?? 0) > 0 ? "RATE LIMITED"
                    : bad > 0.5 ? "FAILING" : bad > 0.1 ? "DEGRADED" : "OK";
                  return [
                    <b key="n">{name}</b>, num(p.calls), num(p.failures), num(p.rate_limited),
                    <Badge key="s" tone={word === "OK" ? "ok" : word === "FAILING" ? "bad" : "warn"}>{word}</Badge>,
                  ];
                })}
            />
          )}
        </Body>
      </Panel>
    ),

    activity: () => (
      <Panel title={TITLES.activity} live={live}
             actions={controls("activity", <Link to="/admin/activity">all →</Link>)}>
        <Body live={live}>
          {(o) => o.activity == null ? (
            <p className="muted">The event feed could not be read — <DataState state="unavailable" />.</p>
          ) : !o.activity.length ? (
            <p className="empty">Nothing has happened in the last 24 hours.</p>
          ) : (
            <ul className="feed compact">
              {o.activity.map((e, i) => {
                const to = eventHref(e);
                return (
                  <li key={`${e.kind}-${e.ts}-${i}`}
                      className={`feed-row ${to ? "clickable" : ""}`}
                      onClick={to ? () => nav(to) : undefined}>
                    <span className="f-when">{ago(e.ts)} ago</span>
                    <Badge tone={e.kind === "provider_error" ? "bad" : e.ok === false ? "warn" : "muted"}>
                      {e.label}
                    </Badge>
                    {e.chain && <Chain chain={e.chain} />}
                    <span className="f-why">{e.title}</span>
                    {e.count != null && e.count > 1 && <b className="warn">× {e.count}</b>}
                  </li>
                );
              })}
            </ul>
          )}
        </Body>
      </Panel>
    ),

    workspace: () => (
      <Panel title={TITLES.workspace} actions={controls("workspace", null)}>
        {/* §30. Reads nothing from the network: this is the operator's own
            list, held in their browser, so it costs no request and cannot go
            stale. */}
        <PinnedAndRecent />
      </Panel>
    ),

    alpha: () => (
      <Panel title={TITLES.alpha} live={live}
             note={editing ? undefined : "Only what cleared the bar. Everything else is on Activity."}
             actions={controls("alpha", <Link to="/admin/alpha">feed →</Link>)}>
        <Body live={live} empty="Nothing has cleared the bar this week.">
          {(o) =>
            o.alpha?.length ? (
              <ul className="feed compact">
                {o.alpha.slice(0, 8).map((e, i) => (
                  <li key={i}
                      className={e.wallet ? "feed-row clickable" : "feed-row"}
                      onClick={e.wallet && e.chain
                        ? () => nav(`/admin/wallets/${e.chain}/${e.wallet}`)
                        : undefined}>
                    <span className="f-when">{ago(e.ts)}</span>
                    {e.chain && e.wallet && (
                      <WalletLink chain={e.chain} address={e.wallet} />
                    )}
                    {e.token && e.chain && (
                      <TokenLink chain={e.chain} token={e.token} symbol={e.symbol} />
                    )}
                    {e.alert_type && <Signal kind={e.alert_type} />}
                    <span className="f-why">{e.why}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="empty">Nothing has cleared the bar this week.</p>
            )
          }
        </Body>
      </Panel>
    ),
  };

  const t = d?.trends;
  const openPalette = (hint?: string) =>
    window.dispatchEvent(new CustomEvent("raytrack:palette", { detail: { hint } }));

  return (
    <>
      <div className="page-head">
        <h1>Command Centre</h1>
        <span className="sub">What happened, what to look at, and whether anything is wrong — last {d?.hours ?? 24}h.</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
        <button className={editing ? "primary" : ""}
                onClick={() => setEditing((e) => !e)}>
          {editing ? "Done" : "Customize"}
        </button>
      </div>

      {editing && (
        <div className="customize-bar">
          <span className="muted">
            Move or hide sections. Saved in this browser.
          </span>
          {layout.hidden.length > 0 && (
            <span className="chips">
              {layout.hidden.map((id) => (
                <button key={id} onClick={() => show(id)}>+ {TITLES[id]}</button>
              ))}
            </span>
          )}
          <span className="spacer" />
          <button onClick={reset}>Restore default layout</button>
        </div>
      )}

      {d && d.ok === false && (
        <div className="gap-note">
          The durable store is not answering, so the counters below are absent
          rather than zero. {d.reason}
        </div>
      )}

      {/* Part 14: six instruments. Each is a value, a direction against the
          previous window, the age of the read, and a link to the page that
          explains it. All from the one /command response. */}
      {live.data === null && live.error ? (
        <Body live={live}>{() => null}</Body>
      ) : (
        <section className="hero" aria-label="Key metrics">
          <Kpi icon="eye" label="Active watches" to="/admin/live" live={live}
               value={<Metric value={d?.watches?.active} missing="unknown" />}
               hint={Object.entries(d?.watches?.by_chain ?? {})
                 .map(([k, v]) => `${k} ${v}`).join(" · ") || (d ? "none running" : "")} />
          <Kpi icon="bell" label={`Alerts · ${d?.hours ?? 24}h`} to="/admin/alerts?range=24h" live={live}
               value={<Metric value={d?.alerts_window} />}
               trend={t?.alerts} trendLabel="previous window"
               series={t?.alerts?.series}
               hint={d ? `${num(d.alerts_total)} all time` : undefined} />
          <Kpi icon="radar" label="New deployments" to="/admin/deployments?tab=feed" live={live}
               value={<Metric value={t?.deployments?.current ?? dep?.funnel?.detected} />}
               trend={t?.deployments} trendLabel="previous window"
               series={t?.deployments?.series}
               hint={d ? `${num(dep?.deployers?.alerted)} alerted · ${num(dep?.deployers?.unique_deployers)} deployers` : undefined} />
          {/* `counts.suggested`, NOT `candidates.length`. The list beside
              this tile is capped at five by the route, so reading its
              length meant the number could never say more than 5 -- a
              page-size constant printed as a metric. */}
          <Kpi icon="sparkles" label="Interesting wallets" to="/admin/candidates" live={live}
               value={<Metric value={d?.counts?.suggested} />}
               hint={d ? `suggested · ${num(t?.wallets_seen?.current ?? d.counts?.discovered_24h)} wallets seen${
                 t?.wallets_seen?.previous != null ? ` (${num(t.wallets_seen.previous)} before)` : ""}` : undefined} />
          {/* …?scope=tracking, because the number is about tracking and
              the page opens on Active. The scope lives in the URL now. */}
          <Kpi icon="target" label="Tracking" to="/admin/watches?scope=tracking" live={live}
               value={<Metric value={d?.tracking?.active} />}
               hint={d ? `${num(d.tracking?.due_now)} due now · ${num(d.tracking?.checks)} checks` : undefined} />
          <Kpi icon="heart" label="System health" to="/admin/health" live={live}
               tone={!d ? undefined : d.overall === "HEALTHY" ? "ok"
                     : d.overall === "BLOCKED" ? "bad" : "warn"}
               value={d ? <span className="stat-word">{d.overall.toLowerCase()}</span> : "…"}
               hint={d ? (d.warnings?.length
                 ? `${d.warnings.length} subsystem${d.warnings.length === 1 ? "" : "s"} need attention`
                 : `up ${uptime(d.uptime_seconds)}`) : undefined} />
        </section>
      )}

      <nav className="quick" aria-label="Quick actions">
        {QUICK.map((q) => {
          const body = (
            <>
              <span className="qa-icon"><Icon name={q.icon} size={16} /></span>
              <span>{q.label}<small>{q.sub}</small></span>
            </>
          );
          return q.to ? (
            <Link key={q.label} className="quick-act" to={q.to}>{body}</Link>
          ) : (
            <button key={q.label} type="button" className="quick-act"
                    onClick={() => openPalette(q.hint)}>{body}</button>
          );
        })}
      </nav>

      {/* Part 10: an adaptive grid. One widget per full-width row left most
          of a desktop screen empty; these fill two or three columns as the
          width allows and stack on a phone. */}
      <div className="widget-grid" ref={packed}>
        {visible.map((id) => (
          <div key={id} className={`${editing ? "widget editing" : "widget"} w-${id}`}>
            {widgets[id]()}
          </div>
        ))}
      </div>

      {visible.length === 0 && (
        <p className="empty">
          Every section is hidden. <button onClick={reset}>Restore default layout</button>
        </p>
      )}
    </>
  );
}

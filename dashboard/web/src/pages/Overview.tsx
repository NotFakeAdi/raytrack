// The Command Centre: what happened, what to look at, is anything wrong.
//
// §1 and §3. This is an operator's home screen, not a report. The six numbers
// are fixed at the top; below them, sections in the order of the questions
// somebody actually opens it with:
//
//   LIVE ALERTS               what fired
//   TOP WALLETS TO WATCH      who to look at next
//   SYSTEM WARNINGS           only what is actually wrong
//   ALPHA FEED                a browse, for when none of the above answered
//
// The sections can be reordered or hidden, and the default restored. Held in
// this browser only: there is no per-operator settings store to put it in, and
// inventing one for a layout preference would be a second settings system.
//
// ONE request for the numbers, not ten. `/command` returns the lot on one
// clock; the only other read is the alert list, and hiding that section
// stops its request.

import { useCallback, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import Kpi, { type Trend } from "../components/Kpi";
import { Icon, type IconName } from "../lib/icons";
import { REFRESH, useLive } from "../lib/refresh";
import { packGrid } from "../lib/masonry";
import { hourWord } from "../lib/providerhour";
import { PinnedAndRecent } from "../components/Workspace";
import { eventHref, type Event as FeedEvent } from "../components/ActivityFeed";
import { EmptyBlock, PartialBlock } from "../components/StateBlock";
import { PageHeader } from "../components/PageHeader";
import { signalWord } from "../lib/words";
import {
  Badge,
  Body,
  Chain,
  DataState,
  Freshly,
  Metric,
  Panel,
  Signal,
  Table,
  TokenLink,
  WalletLink,
  ago,
  num,
} from "../lib/ui";

interface AlertRow {
  id: number; chain: string; token: string; symbol: string | null;
  alert_type: string; triggered_at: number; peak_roi_pct: number | null;
  wallet_count?: number | null;
}
interface Cand {
  chain: string; address: string; discovery_value: number | null;
  discovery_count: number | null; unique_tokens: number | null;
  recommend?: { evidence: string[]; confidence: string };
}
interface Warning { name: string; status: string; why: string }
/** `watch_service.counts()`. `alerting` (+ by chain) = the seats that can
 *  send a buyer alert; `solana_feed` = whether the main Helius webhook took
 *  its last push (null: not pushed yet, not known). Absent from an older
 *  server. */
interface Watches {
  active: number; by_chain: Record<string, number>;
  alerting?: number; alerting_by_chain?: Record<string, number>;
  cannot_alert?: number; solana_feed?: "synced" | "failed" | null;
}
interface Cmd {
  ok: boolean; reason?: string;
  alerts_window: number; alerts_total: number; uptime_seconds: number;
  /** `alerting` (+ by chain) = the seats that can send a buyer alert;
   *  absent from an older server. */
  watches: Watches;
  counts: { wallets: number; scored: number; watchers: number;
            discovered_24h: number; suggested: number;
            status: Record<string, number> };
  alpha: { chain?: string; wallet?: string; token?: string | null;
           symbol?: string | null; alert_type?: string | null; ts: number;
           why: string }[];
  candidates: Cand[];
  tracking: { active: number; due_now: number; checks: number };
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
  { label: "Wallet alerts", sub: "what fired", icon: "bell", to: "/admin/alerts" },
  { label: "Watchboard", sub: "live watches", icon: "eye", to: "/admin/live" },
  { label: "Discover wallets", sub: "from a token's holders", icon: "compass", to: "/admin/discovery" },
  { label: "Run holder scan", sub: "reads holders, ranks wallets", icon: "scan", to: "/admin/discovery?focus=1" },
];

/** "watch started" -> "Watch started": the feed's kind line is a sentence,
 *  and a CSS uppercase would be a shouting rule the type scale forbids. */
const sentence = (w: string | null | undefined) => (w ? w[0].toUpperCase() + w.slice(1) : w);

function uptime(s: number): string {
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 172800) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

/** The Active watches tile's hint. "alerting" only in front of a chain
 *  breakdown that has something in it: pushed unconditionally, it made the
 *  "none" fallback unreachable and a quiet board read "0" over a lone
 *  "alerting" (the watchlist review, 2026-10-21). */
function watchesHint(w: Watches | undefined): string {
  const counted = w?.alerting != null;
  const chains = Object.entries((counted ? w?.alerting_by_chain : w?.by_chain) ?? {})
    .filter(([, v]) => v > 0)
    .map(([k, v]) => `${k} ${v}`).join(" · ");
  return [
    chains ? (counted ? `alerting · ${chains}` : chains) : "",
    w?.cannot_alert ? `+${w.cannot_alert} cannot alert` : "",
    // The Solana seats are counted from the chain alone; a failed push is
    // the reason they may hear nothing, said beside the figure.
    w?.solana_feed === "failed" && (w.alerting_by_chain?.solana ?? 0) > 0
      ? "Solana webhook push failed" : "",
  ].filter(Boolean).join(" · ") || (counted ? "none alerting" : "none running");
}

// ----------------------------------------------------------------- layout --

const DEFAULT_ORDER = [
  "alerts", "wallets", "providers",
  "activity", "warnings", "alpha", "workspace",
] as const;
type WidgetId = (typeof DEFAULT_ORDER)[number];
const TITLES: Record<WidgetId, string> = {
  alerts: "Live alerts",
  wallets: "Wallet opportunities",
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
  // ONE FAILED READ IS SAID ONCE (the 2026-10-15 visual QA, D3). With
  // /command unanswered the page block above the tiles says why; each panel
  // that rides the same read printed the same "Could not reach the server"
  // block again, with its own Retry and an error pill -- seven copies of
  // one failure. Those panels now point at it in one quiet line. Live
  // alerts is its own read: it keeps its block unless it failed too, in
  // which case it is the same outage, said above.
  const down = d === null && !!live.error;
  const alertsDown = down && alerts.data === null && !!alerts.error;
  const retryAll = () => {
    live.reload();
    alerts.reload();
  };
  const notLoaded = (
    <p className="muted small">Not loaded: the Command Centre's read failed (see above).</p>
  );
  // While /command loads a tile has no number YET -- "UNKNOWN" is a verdict
  // about the data, not a loading state (D2). The same "…" System health
  // already used; a store that answered without a counter stays UNKNOWN.
  const pending = "…";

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
      <Panel title={TITLES.alerts} live={alertsDown ? undefined : alerts}
             actions={controls("alerts", <Link to="/admin/alerts">all alerts →</Link>)}>
        {alertsDown ? notLoaded : <Body live={alerts} what="the latest alerts"
              empty="No alert fired in this window. That is a quiet market or a quiet watchlist, not a failure.">
          {(a) => (
            <Table
              variant="cards"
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
        </Body>}
      </Panel>
    ),

    wallets: () => (
      <Panel title={TITLES.wallets} live={down ? undefined : live}
             note={editing ? undefined : "Suggestions. Nothing here promotes itself — you approve."}
             actions={controls("wallets", <Link to="/admin/candidates">queue →</Link>)}>
        {down ? notLoaded : <Body live={live} what="the suggested wallets" empty="Nothing is being suggested yet.">
          {(o) =>
            o.candidates?.length ? (
              <Table
                variant="cards"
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
              <EmptyBlock title="Nothing is being suggested."
                          why="Discovery value needs three sightings and three graded outcomes, so the queue fills over days rather than minutes." />
            )
          }
        </Body>}
      </Panel>
    ),

    warnings: () => (
      <Panel title={TITLES.warnings} live={down ? undefined : live}
             actions={controls("warnings", <Link to="/admin/health">health →</Link>)}>
        {down ? notLoaded : <Body live={live} what="the system warnings" empty="">
          {(o) =>
            o.warnings?.length ? (
              <Table
                variant="cards"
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
              // The shared block, like every empty panel beside it (the
              // 2026-10-15 visual QA, D26: two styles of "nothing here").
              <EmptyBlock title="Nothing is degraded or blocked."
                          checked="every pipeline the Health page reads" at={live.updatedAt} />
            )
          }
        </Body>}
      </Panel>
    ),

    providers: () => (
      <Panel title={TITLES.providers} live={down ? undefined : live}
             note={editing ? undefined : "Last hour, from calls already made — nothing here probes a provider."}
             actions={controls("providers", <Link to="/admin/api">usage →</Link>)}>
        {down ? notLoaded : <Body live={live} what="the provider usage">
          {(o) => !o.providers ? (
            // A section of the one /command answer came back unread: part of
            // the read failed, which is not a count of zero.
            <PartialBlock title="Usage could not be read" failed={["provider usage, last hour"]}
                          note="Not a count of zero: the rest of this page was read."
                          onRetry={live.reload} />
          ) : !Object.keys(o.providers).length ? (
            <EmptyBlock title="No provider was called in the last hour."
                        checked="every provider call made in the last hour" at={live.updatedAt} />
          ) : (
            <Table
              variant="cards"
              head={["Provider", "Calls", "Failed", "429", "State"]}
              onRow={() => nav("/admin/api")}
              rows={Object.entries(o.providers)
                .sort((x, y) => (y[1].calls ?? 0) - (x[1].calls ?? 0))
                .map(([name, p]) => {
                  // The SAME word the Providers page concludes from.
                  const word = hourWord(p);
                  return [
                    <b key="n">{name}</b>, num(p.calls), num(p.failures), num(p.rate_limited),
                    <Badge key="s" tone={word === "OK" ? "ok" : word === "FAILING" ? "bad" : "warn"}>{word}</Badge>,
                  ];
                })}
            />
          )}
        </Body>}
      </Panel>
    ),

    activity: () => (
      <Panel title={TITLES.activity} live={down ? undefined : live}
             actions={controls("activity", <Link to="/admin/activity">all →</Link>)}>
        {down ? notLoaded : <Body live={live} what="the event feed">
          {(o) => o.activity == null ? (
            <PartialBlock title="The event feed could not be read" failed={["the event feed"]}
                          note="Not a quiet day: the rest of this page was read."
                          onRetry={live.reload} />
          ) : !o.activity.length ? (
            <EmptyBlock title="Nothing has happened in the last 24 hours."
                        checked="the event feed, last 24 hours" at={live.updatedAt} />
          ) : (
            <ul className="feed compact cc-feed">
              {o.activity.map((e, i) => {
                const to = eventHref(e);
                // A CALM ROW (the rd-command review, D2): the subject on
                // top, what kind of event and where on a quiet line under
                // it, the time at the right. Two chips a row -- twenty in
                // the panel -- read as the dense dashboard the owner
                // rejected, and an amber "command" chip never said it
                // meant the command FAILED: that is a word now. Colour is
                // the status dot alone, and only for a problem.
                const problem = e.kind === "provider_error" ? "bad" : e.ok === false ? "warn" : null;
                return (
                  <li key={`${e.kind}-${e.ts}-${i}`}
                      className={`feed-row cc-ev ${to ? "clickable" : ""}`}
                      onClick={to ? () => nav(to) : undefined}>
                    <span className={`cc-dot ${problem ?? ""}`} aria-hidden="true" />
                    <span className="cc-ev-main">
                      <span className="cc-ev-title">{e.title}
                        {e.count != null && e.count > 1 && (
                          <span className="cc-ev-count" title="identical failures, grouped"> × {e.count}</span>
                        )}
                      </span>
                      <span className="cc-ev-sub">
                        {/* An alert's or a sighting's label is the judges'
                            type ("dormant_whale"): its word (D4). */}
                        <span>
                          {sentence(e.kind === "alert" || e.kind === "signal" ? signalWord(e.label) : e.label)}
                        </span>
                        {e.chain && <Chain chain={e.chain} />}
                        {e.ok === false && e.kind !== "provider_error" && (
                          <span className="warn">failed</span>
                        )}
                      </span>
                    </span>
                    <span className="f-when">{ago(e.ts)} ago</span>
                  </li>
                );
              })}
            </ul>
          )}
        </Body>}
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
      <Panel title={TITLES.alpha} live={down ? undefined : live}
             note={editing ? undefined : "Only what cleared the bar. Everything else is on Activity."}
             actions={controls("alpha", <Link to="/admin/alpha">feed →</Link>)}>
        {down ? notLoaded : <Body live={live} what="the alpha feed" empty="Nothing has cleared the bar this week.">
          {(o) =>
            o.alpha?.length ? (
              <ul className="feed compact cc-feed">
                {o.alpha.slice(0, 8).map((e, i) => (
                  // The same calm row (D2): WHO bought WHAT on top, the
                  // signal and why it cleared the bar under it, the time at
                  // the right -- the second line starts under the first, so
                  // a phone never wraps a name back under the time.
                  <li key={i}
                      className={e.wallet ? "feed-row cc-ev clickable" : "feed-row cc-ev"}
                      onClick={e.wallet && e.chain
                        ? () => nav(`/admin/wallets/${e.chain}/${e.wallet}`)
                        : undefined}>
                    <span className="cc-dot" aria-hidden="true" />
                    <span className="cc-ev-main">
                      <span className="cc-ev-title">
                        {e.chain && e.wallet && (
                          <WalletLink chain={e.chain} address={e.wallet} />
                        )}
                        {e.token && e.chain && (
                          <><span className="cc-ev-to" aria-hidden="true">→</span>
                            <TokenLink chain={e.chain} token={e.token} symbol={e.symbol} /></>
                        )}
                      </span>
                      <span className="cc-ev-sub">
                        {e.alert_type && <Signal kind={e.alert_type} />}
                        <span className="f-why">{e.why}</span>
                      </span>
                    </span>
                    <span className="f-when">{ago(e.ts)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyBlock title="Nothing has cleared the bar this week."
                          why="Everything quieter is on Activity." at={live.updatedAt} />
            )
          }
        </Body>}
      </Panel>
    ),
  };

  const t = d?.trends;
  const openPalette = (hint?: string) =>
    window.dispatchEvent(new CustomEvent("raytrack:palette", { detail: { hint } }));

  return (
    <>
      {/* The shared header (the redesign, 2026-10-15): the 30px title, the
          one-line purpose under it, the page's ONE live pill for /command
          beside the title and Customize top right. Same words, same place. */}
      <PageHeader
        title="Command Centre"
        purpose={`What happened, what to look at, and whether anything is wrong — last ${d?.hours ?? 24}h.`}
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
        actions={
          <button className={editing ? "primary" : ""}
                  onClick={() => setEditing((e) => !e)}>
            {editing ? "Done" : "Customize"}
          </button>
        }
      />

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
        <PartialBlock title="The durable store is not answering"
                      failed={["the stored counters"]}
                      note="The counters below are absent rather than zero."
                      details={d.reason ?? null} onRetry={live.reload} />
      )}

      {/* Part 14: six instruments. Each is a value, a direction against the
          previous window, the age of the read, and a link to the page that
          explains it. All from the one /command response. */}
      {live.data === null && live.error ? (
        <Body live={{ ...live, reload: retryAll }} what="the Command Centre">{() => null}</Body>
      ) : (
        <section className="hero" aria-label="Key metrics">
          {/* The same slot, better data (owner, 2026-10-21: "it feels like
              the watchlist is rigged"): the ALERTING seats, the status
              bar's figure, not every seat -- BNB and Robinhood ones can
              never alert. In memory on the server (`counts()`). */}
          <Kpi icon="eye" label="Active watches" to="/admin/live" live={live}
               value={d ? <Metric value={d.watches?.alerting ?? d.watches?.active} missing="unknown" /> : pending}
               hint={!d ? "" : watchesHint(d.watches)} />
          <Kpi icon="bell" label={`Alerts · ${d?.hours ?? 24}h`} to="/admin/alerts?range=24h" live={live}
               value={d ? <Metric value={d.alerts_window} /> : pending}
               trend={t?.alerts} trendLabel="previous window"
               series={t?.alerts?.series}
               hint={d ? `${num(d.alerts_total)} all time` : undefined} />
          {/* `counts.suggested`, NOT `candidates.length`. The list beside
              this tile is capped at five by the route, so reading its
              length meant the number could never say more than 5 -- a
              page-size constant printed as a metric. */}
          <Kpi icon="sparkles" label="Interesting wallets" to="/admin/candidates" live={live}
               value={d ? <Metric value={d.counts?.suggested} /> : pending}
               hint={d ? `suggested · ${num(t?.wallets_seen?.current ?? d.counts?.discovered_24h)} wallets seen${
                 t?.wallets_seen?.previous != null ? ` (${num(t.wallets_seen.previous)} before)` : ""}` : undefined} />
          {/* …?scope=tracking, because the number is about tracking and
              the page opens on Active. The scope lives in the URL now. */}
          <Kpi icon="target" label="Tracking" to="/admin/watches?scope=tracking" live={live}
               value={d ? <Metric value={d.tracking?.active} /> : pending}
               hint={d ? `${num(d.tracking?.due_now)} due now · ${num(d.tracking?.checks)} checks` : undefined} />
          <Kpi icon="heart" label="System health" to="/admin/health" live={live}
               tone={!d ? undefined : d.overall === "HEALTHY" ? "ok"
                     : d.overall === "BLOCKED" ? "bad" : "warn"}
               value={d ? <span className="stat-word">{d.overall.toLowerCase()}</span> : pending}
               hint={d ? (d.warnings?.length
                 ? `${d.warnings.length} subsystem${d.warnings.length === 1 ? "" : "s"} need attention`
                 : `up ${uptime(d.uptime_seconds)}`) : undefined} />
        </section>
      )}

      {/* The quick actions, where they always were, as ONE quiet strip of
          pill buttons (the redesign, 2026-10-15): six cards the size of the
          instruments above them competed with the figures for the eye. The
          sub-line is each pill's hover, and a screen reader's name. */}
      <nav className="quick" aria-label="Quick actions">
        <span className="quick-label">Jump to</span>
        {QUICK.map((q) => {
          const body = (
            <>
              <span className="qa-icon"><Icon name={q.icon} size={15} /></span>
              <span>{q.label}<small>{q.sub}</small></span>
            </>
          );
          return q.to ? (
            <Link key={q.label} className="quick-act" to={q.to} title={q.sub}>{body}</Link>
          ) : (
            <button key={q.label} type="button" className="quick-act" title={q.sub}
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

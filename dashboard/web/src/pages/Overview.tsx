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

import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { lpStatus, strong, type Launchpads } from "../lib/launchpads";
import { REFRESH, useLive } from "../lib/refresh";
import { PinnedAndRecent } from "../components/Workspace";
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
import { Term } from "../lib/glossary";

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
            discovered_24h: number; status: Record<string, number> };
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
  warnings: Warning[];
  overall: "HEALTHY" | "DEGRADED" | "BLOCKED";
  hours: number;
}

function uptime(s: number): string {
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 172800) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

/** ACTIONABLE / INTELLIGENCE_ONLY / BLOCKED, in one glance.
 *
 *  Only the verified state gets a success tone. An intelligence-only row is
 *  not a smaller version of an actionable one, and colouring it like one is
 *  how a 98 over an unsellable token came to look like a trade. */
function Act({ mode }: { mode: string | null | undefined }) {
  const m = (mode ?? "NOT_CHECKED").toUpperCase();
  if (m === "ACTIONABLE") return <Badge tone="ok">ACTIONABLE</Badge>;
  if (m === "BLOCKED") return <Badge tone="bad">BLOCKED</Badge>;
  if (m === "INTELLIGENCE_ONLY")
    return <Badge tone="muted" title="Worth recording. Not something to act on.">INTEL ONLY</Badge>;
  return <DataState state="not_measured" />;
}

// ----------------------------------------------------------------- layout --

const DEFAULT_ORDER = [
  "alerts", "deployments", "launchpads", "wallets", "warnings", "alpha",
  "workspace",
] as const;
type WidgetId = (typeof DEFAULT_ORDER)[number];
const TITLES: Record<WidgetId, string> = {
  alerts: "Live alerts",
  deployments: "Interesting deployments",
  launchpads: "Launchpad activity",
  wallets: "Top wallets to watch",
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

export default function Overview() {
  const nav = useNavigate();
  const { layout, move, hide, show, reset } = useLayout();
  const [editing, setEditing] = useState(false);
  const hidden = (id: WidgetId) => layout.hidden.includes(id);

  const live = useLive<Cmd>("/command?hours=24", { interval: REFRESH.active });
  const alerts = useLive<{ alerts: AlertRow[] }>("/alerts?limit=8", {
    interval: REFRESH.active,
    skip: hidden("alerts"),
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
                       "Deployer", "Worth", "Verdict"]}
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
                  r.deployer
                    ? <WalletLink chain={r.chain} address={r.deployer} />
                    : <DataState state="unknown" />,
                  r.deployer_worth == null
                    ? <DataState state="unknown" />
                    : usd(r.deployer_worth),
                  <Act mode={r.actionability} />,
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
                  `/admin/wallets/${o.candidates[i].chain}/${o.candidates[i].address}`)}
                rows={o.candidates.map((r) => [
                  <WalletLink chain={r.chain} address={r.address} />,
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

  return (
    <>
      <div className="page-head">
        <h1>Command centre</h1>
        <span className="sub">what happened, what to look at, what is wrong</span>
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

      <Body live={live}>
        {(o) => (
          <div className="stats" style={{ marginBottom: 14 }}>
            <Stat label="Active watches" big to="/admin/live"
                  value={<Metric value={o.watches?.active} missing="unknown" />}
                  hint={Object.entries(o.watches?.by_chain ?? {})
                    .map(([k, v]) => `${k} ${v}`).join(" · ") || "none running"} />
            <Stat label="Alerts today" big to="/admin/alerts"
                  value={<Metric value={o.alerts_window} />}
                  hint={`${num(o.alerts_total)} all time`} />
            <Stat label="New deployments" big to="/admin/deployments?tab=feed"
                  value={<Metric value={dep?.funnel?.detected} />}
                  hint={`${num(dep?.deployers?.alerted)} alerted · ${num(dep?.deployers?.unique_deployers)} deployers`} />
            <Stat label={<Term name="Discovery Value">Interesting wallets</Term>}
                  big to="/admin/candidates"
                  value={<Metric value={o.candidates?.length} />}
                  hint={`${num(o.counts?.discovered_24h)} seen in 24h`} />
            <Stat label={<Term name="Tracking" />} big to="/admin/watches"
                  value={<Metric value={o.tracking?.active} />}
                  hint={`${num(o.tracking?.due_now)} due now`} />
            <Stat label="System" big to="/admin/health"
                  tone={o.overall === "HEALTHY" ? "ok"
                        : o.overall === "BLOCKED" ? "bad" : "warn"}
                  value={<span className="stat-word">
                           {o.overall === "HEALTHY" ? "healthy"
                            : o.overall.toLowerCase()}
                         </span>}
                  hint={o.warnings?.length
                    ? `${o.warnings.length} need attention`
                    : `up ${uptime(o.uptime_seconds)}`} />
          </div>
        )}
      </Body>

      {visible.map((id) => (
        <div key={id} className={editing ? "widget editing" : "widget"}>
          {widgets[id]()}
        </div>
      ))}

      {visible.length === 0 && (
        <p className="empty">
          Every section is hidden. <button onClick={reset}>Restore default layout</button>
        </p>
      )}
    </>
  );
}

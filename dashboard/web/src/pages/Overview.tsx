// The Command Centre: what happened, what to look at, is anything wrong.
//
// §1 and §3. This is an operator's home screen, not a report. The order is
// fixed and it is the order of the questions somebody actually opens it with:
//
//   HOW ARE WE DOING          six numbers, nothing else
//   LIVE ALERTS               what fired
//   INTERESTING DEPLOYMENTS   the newest pipeline, which this page never had
//   TOP WALLETS TO WATCH      who to look at next
//   SYSTEM WARNINGS           only what is actually wrong
//
// What was removed is as deliberate as what stayed. The chain capability
// table, the provider call table, the store backend, the Claude panel and the
// triage breakdown all had a home already -- Coverage, API usage, Health --
// and repeating them here made an operator scroll past four panels of
// methodology to reach the alerts. §1: technical detail belongs in a tooltip
// or a detail page, never on the main screen.
//
// ONE request, not ten. Six polling loops on six clocks cost 790 requests an
// hour from a single open tab, and -- worse than the cost -- assembled the
// page from six moments up to three minutes apart while presenting them as
// one picture. `/command` returns the lot, on one clock.

import { Link, useNavigate } from "react-router-dom";
import { useLive } from "../lib/refresh";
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
 *  §5 of the previous pass and §18 of this one: only the verified state gets
 *  a success tone. An intelligence-only row is not a smaller version of an
 *  actionable one, and colouring it like one is how a 98 over an unsellable
 *  token came to look like a trade. */
function Act({ mode }: { mode: string | null | undefined }) {
  const m = (mode ?? "NOT_CHECKED").toUpperCase();
  if (m === "ACTIONABLE") return <Badge tone="ok">ACTIONABLE</Badge>;
  if (m === "BLOCKED") return <Badge tone="bad">BLOCKED</Badge>;
  if (m === "INTELLIGENCE_ONLY")
    return <Badge tone="muted" title="Worth recording. Not something to act on.">INTEL ONLY</Badge>;
  return <DataState state="not_measured" />;
}

export default function Overview() {
  const nav = useNavigate();
  const live = useLive<Cmd>("/command?hours=24", { interval: 30 });
  const alerts = useLive<{ alerts: AlertRow[] }>("/alerts?limit=8",
                                                 { interval: 30 });
  const d = live.data;
  const dep = d?.deployments;

  return (
    <>
      <div className="page-head">
        <h1>Command centre</h1>
        <span className="sub">what happened, what to look at, what is wrong</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      {d && d.ok === false && (
        <div className="gap-note">
          The durable store is not answering, so the counters below are absent
          rather than zero. {d.reason}
        </div>
      )}

      {/* ============================================== §3's top row, and only it */}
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
            <Stat label="New deployments" big to="/admin/deployments"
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
                  value={o.overall === "HEALTHY" ? "healthy"
                         : o.overall.toLowerCase()}
                  hint={o.warnings?.length
                    ? `${o.warnings.length} need attention`
                    : `up ${uptime(o.uptime_seconds)}`} />
          </div>
        )}
      </Body>

      {/* ========================================================== live alerts */}
      <Panel title="Live alerts"
             actions={<Link to="/admin/alerts">all alerts →</Link>}>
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

      {/* ============================================== interesting deployments */}
      <Panel title="Interesting deployments"
             note="Signal is about the DEPLOYER. Tradeability and risk are about the token — they are different questions."
             actions={<Link to="/admin/deployments">deployment intel →</Link>}>
        <Body live={live}
              empty="No deployment alert in this window.">
          {() =>
            dep?.recent?.length ? (
              <Table
                dense
                head={["When", "Token", "Chain", "Trigger", "Signal",
                       "Deployer", "Worth", "Verdict"]}
                onRow={(i) =>
                  nav(`/admin/deployments?token=${dep.recent[i].token}`)}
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
                No deployment alert in this window. The pipeline is still
                collecting — {num(dep?.funnel?.detected)} detected,{" "}
                {num(dep?.funnel?.resolved)} with a deployer identified.
              </p>
            )
          }
        </Body>
      </Panel>

      {/* ========================================================= top wallets */}
      <Panel title="Top wallets to watch"
             note="Suggestions. Nothing here promotes itself — you approve."
             actions={<Link to="/admin/candidates">queue →</Link>}>
        <Body live={live}
              empty="Nothing is being suggested yet.">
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

      {/* ==================================================== system warnings */}
      <Panel title="System warnings"
             actions={<Link to="/admin/health">health →</Link>}>
        <Body live={live} empty="">
          {(o) =>
            o.warnings?.length ? (
              <Table
                dense
                head={["Subsystem", "State", "What is happening"]}
                rows={o.warnings.map((w) => [
                  <b>{w.name}</b>,
                  <Badge tone={w.status === "BLOCKED" ? "bad" : "warn"}>
                    {w.status}
                  </Badge>,
                  w.why,
                ])}
              />
            ) : (
              <p className="empty ok">
                Nothing is degraded or blocked.
              </p>
            )
          }
        </Body>
      </Panel>

      {/* The high-value wallet feed, last, because it is a browse rather than
          a thing to act on. Everything above answers a question; this one is
          for when none of them did. */}
      <Panel title="Alpha feed"
             note="Only what cleared the bar. Everything else is on Activity."
             actions={<Link to="/admin/alpha">feed →</Link>}>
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
    </>
  );
}

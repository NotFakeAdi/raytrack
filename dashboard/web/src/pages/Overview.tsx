// The command centre. What is the bot doing, right now, in one screen.

import { Link } from "react-router-dom";
import ActivityFeed from "../components/ActivityFeed";
import { HBars } from "../lib/charts";
import { useLive } from "../lib/refresh";
import {
  Badge,
  Body,
  Chain,
  Dot,
  Freshly,
  Missing,
  Panel,
  Stat,
  Table,
  TokenLink,
  num,
  usd,
} from "../lib/ui";

interface ProviderUsage {
  calls: number; cache_hits: number; live: number; failures: number;
  rate_limited: number; avg_ms: number | null; est_cost: number | null;
}
interface ChainInfo {
  key: string; name: string; family: string;
  capabilities: string[]; missing_signals: string[];
}
interface O {
  ok: boolean; wallets: number; tokens: number; trades: number;
  alerts_total: number; alerts_window: number; commands_window: number;
  users: number; scans_window: number; uptime_seconds: number;
  reason?: string;
  watches: { active: number; by_chain: Record<string, number> };
  api: Record<string, ProviderUsage>;
  alerts_by_type: { alert_type: string; n: number }[];
  store: { backend: string; connected: boolean; schema_version?: number };
  claude: { configured: boolean; note: string };
  chains: ChainInfo[];
  providers: { explorers: Record<string, string> | string; market: string };
}

interface W { mint: string; symbol: string | null; chain: string;
  seconds_left: number; alerts: number; rooms: number | null; }

function uptime(s: number): string {
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 172800) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

export default function Overview() {
  const live = useLive<O>("/overview?hours=24", { interval: 30 });
  const watches = useLive<{ watches: W[] }>("/watches", { interval: 15 });
  const d = live.data;

  return (
    <>
      <div className="page-head">
        <h1>Overview</h1>
        <span className="sub">everything the bot is doing, last 24 hours</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      {d && d.ok === false && (
        <div className="gap-note">
          The durable store is not answering, so the counters below are absent
          rather than zero. {d.reason}
        </div>
      )}

      <Body live={live}>
        {(o) => (
          <>
            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Bot" value={<span className="ok">online</span>}
                    hint={`up ${uptime(o.uptime_seconds)}`} big />
              <Stat label="Active watches" value={num(o.watches?.active)} to="/admin/live" big
                    hint={Object.entries(o.watches?.by_chain ?? {})
                      .map(([k, v]) => `${k} ${v}`).join(" · ") || "none running"} />
              <Stat label="Alerts 24h" value={num(o.alerts_window)} to="/admin/alerts" big
                    hint={`${num(o.alerts_total)} all time`} />
              <Stat label="Tokens" value={num(o.tokens)} to="/admin/tokens" />
              <Stat label="Wallets" value={num(o.wallets)} to="/admin/wallets" />
              <Stat label="Trades" value={num(o.trades)} />
              <Stat label="Scans 24h" value={num(o.scans_window)} to="/admin/scans" />
              <Stat label="Commands 24h" value={num(o.commands_window)} to="/admin/users"
                    hint={`${num(o.users)} users known`} />
            </div>

            <div className="grid side">
              <ActivityFeed limit={26} interval={10} title="Live activity" />

              <div>
                <Panel title="Alerts by type · 24h">
                  {o.alerts_by_type?.length ? (
                    <HBars
                      rows={o.alerts_by_type.map((a) => ({
                        label: a.alert_type, value: a.n,
                      }))}
                      format={(v) => num(v)}
                    />
                  ) : (
                    <p className="empty">
                      No alert fired in this window. That is a quiet market or a
                      quiet watchlist, not a failure — the feed on the left
                      shows whether anything else is moving.
                    </p>
                  )}
                </Panel>

                <Panel
                  title="Ending soonest"
                  note="A watch about to lapse is the one worth seeing."
                  actions={<Link to="/admin/live">watchboard →</Link>}
                >
                  <Body live={watches} empty="No watches running.">
                    {(w) => (
                      <Table
                        dense
                        head={["Token", "Chain", "Rooms", "Alerts", "Left"]}
                        rows={[...(w.watches ?? [])]
                          .sort((a, b) => a.seconds_left - b.seconds_left)
                          .slice(0, 7)
                          .map((r) => [
                            <TokenLink chain={r.chain} token={r.mint} symbol={r.symbol} />,
                            <Chain chain={r.chain} />,
                            num(r.rooms),
                            r.alerts ? <b>{num(r.alerts)}</b> : "0",
                            <span className={r.seconds_left < 600 ? "warn" : ""}>
                              {Math.floor(r.seconds_left / 60)}m
                            </span>,
                          ])}
                      />
                    )}
                  </Body>
                </Panel>
              </div>
            </div>

            <div className="grid two">
              <Panel title="Chains"
                     note="“Cannot look for” is a signal with no free source on that chain — not one the bot looked for and did not find.">
                <Table
                  dense
                  head={["Chain", "Watching", "Capabilities", "Cannot look for"]}
                  rows={(o.chains ?? []).map((c) => [
                    <span><Chain chain={c.key} /> {c.name}</span>,
                    num(o.watches?.by_chain?.[c.key] ?? 0),
                    <span className="muted small">{c.capabilities.length}</span>,
                    <Missing signals={c.missing_signals} />,
                  ])}
                />
              </Panel>

              <Panel title="Providers · 24h"
                     actions={<Link to="/admin/api">detail →</Link>}>
                <Table
                  dense
                  head={["Provider", "Calls", "Cached", "Live", "Fails", "429", "ms"]}
                  rows={Object.entries(o.api ?? {}).map(([name, u]) => [
                    name,
                    num(u.calls),
                    num(u.cache_hits),
                    num(u.live),
                    u.failures ? <span className="bad">{num(u.failures)}</span> : "0",
                    u.rate_limited ? <span className="warn">{num(u.rate_limited)}</span> : "0",
                    num(u.avg_ms),
                  ])}
                  empty="No provider call recorded in this window."
                />
              </Panel>
            </div>

            <div className="grid three">
              <Panel title="Store">
                <div className="stats">
                  <Stat label="Backend" value={o.store?.backend ?? "—"} />
                  <Stat
                    label="Connected"
                    value={<><Dot tone={o.store?.connected ? "ok" : "bad"} />{" "}
                      {o.store?.connected ? "yes" : "no"}</>}
                  />
                  <Stat label="Schema" value={num(o.store?.schema_version)} />
                </div>
              </Panel>
              <Panel title="Explorers" note="Counted from calls already made.">
                {typeof o.providers?.explorers === "object" ? (
                  <Table dense head={["Chain", "State"]}
                    rows={Object.entries(o.providers.explorers).map(([k, v]) => [
                      k,
                      String(v).includes("refus")
                        ? <Badge tone="warn">{String(v)}</Badge>
                        : <Badge tone="ok">{String(v)}</Badge>,
                    ])} />
                ) : (
                  <p className="empty">{String(o.providers?.explorers ?? "—")}</p>
                )}
              </Panel>
              <Panel title="Claude" note={o.claude?.note}>
                <div className="stats">
                  <Stat label="Enrichment"
                        value={<><Dot tone={o.claude?.configured ? "ok" : "off"} />{" "}
                          {o.claude?.configured ? "on" : "off"}</>}
                        hint="optional — watching does not need it" />
                  <Stat label="Market" value={<span className="small">{o.providers?.market}</span>} />
                  <Stat label="Est. spend 24h"
                        value={usd(Object.values(o.api ?? {})
                          .reduce((a, u) => a + (u.est_cost ?? 0), 0) || null)}
                        hint="providers that bill per call" />
                </div>
              </Panel>
            </div>
          </>
        )}
      </Body>
    </>
  );
}

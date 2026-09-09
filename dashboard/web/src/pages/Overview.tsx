// The command centre, organised around three questions rather than three tables.
//
// §27 asks the page to answer, in order:
//
//   WHAT IS HAPPENING NOW?    live alerts, new discoveries, health
//   WHO IS INTERESTING?       candidates, top wallets, dormants, profit takers
//   WHAT IS PERFORMING?       signal and wallet outcomes
//
// The sections are headed with those questions because an operator opening this
// page has one of them in mind, and a screen of undifferentiated panels makes
// them read all of it to find out which panel they wanted.
//
// Everything here links somewhere. A number on this page that cannot be
// clicked through to its rows is a number nobody can act on.

import { Link, useNavigate } from "react-router-dom";
import ActivityFeed from "../components/ActivityFeed";
import { ScoreChip } from "../components/DataTable";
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
  Signal,
  Stat,
  Table,
  TokenLink,
  WalletLink,
  ago,
  num,
  pct,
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
interface Counts {
  wallets: number; observations: number; scored: number; watchers: number;
  bots: number; discovered_24h: number; observations_24h: number;
  status: Record<string, number>;
}
interface W { mint: string; symbol: string | null; chain: string;
  seconds_left: number; alerts: number; rooms: number | null; }
interface RankRow { chain: string; wallet: string; metric: number | null;
  sample: number | null; last_seen?: number | null; }
interface Cand { chain: string; address: string; discovery_value: number | null;
  discovery_count: number | null; unique_tokens: number | null;
  recommend: { evidence: string[]; confidence: string } }
interface Feed { kind: string; ts: number; why: string; chain?: string;
  wallet?: string; token?: string | null; symbol?: string | null;
  alert_type?: string | null; alert_id?: number | null }
interface SignalRow { signal: string; samples: number; meaningful: boolean;
  median_roi: number; positive_rate: number; x2_rate: number }

function uptime(s: number): string {
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 172800) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

function RankPanel({
  title,
  to,
  kind,
  note,
  format,
}: {
  title: string;
  to: string;
  kind: string;
  note: string;
  format: (v: number | null) => React.ReactNode;
}) {
  const nav = useNavigate();
  const live = useLive<{ rows: RankRow[]; meta: { floor_note: string } }>(
    `/intel/rankings/${kind}?limit=6`,
    { interval: 180, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  return (
    <Panel title={title} note={note} actions={<Link to={to}>all →</Link>}>
      <Body
        live={live}
        empty="No wallet clears this ranking's floor yet — a statement about how much history exists, not about the wallets."
      >
        {(d) => (
          <Table
            dense
            head={["Wallet", "", "Sample"]}
            onRow={(i) => nav(`/admin/wallets/${d.rows[i].chain}/${d.rows[i].wallet}`)}
            rows={d.rows.map((r) => [
              <span>
                <WalletLink chain={r.chain} address={r.wallet} />{" "}
                <Chain chain={r.chain} />
              </span>,
              format(r.metric),
              <span className="sample">{num(r.sample)}</span>,
            ])}
          />
        )}
      </Body>
    </Panel>
  );
}

export default function Overview() {
  const nav = useNavigate();
  const live = useLive<O>("/overview?hours=24", { interval: 30 });
  const counts = useLive<Counts>("/intel/counts", { interval: 60 });
  const watches = useLive<{ watches: W[] }>("/watches", { interval: 15 });
  const alpha = useLive<{ rows: Feed[] }>("/intel/alpha?limit=12", { interval: 45 });
  const cands = useLive<{ rows: Cand[] }>("/intel/candidates?limit=5", { interval: 120 });
  const signals = useLive<{ signals: SignalRow[] }>("/signals", { interval: 180 });
  const d = live.data;

  return (
    <>
      <div className="page-head">
        <h1>Command centre</h1>
        <span className="sub">what is happening, who is interesting, what is working</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      {d && d.ok === false && (
        <div className="gap-note">
          The durable store is not answering, so the counters below are absent
          rather than zero. {d.reason}
        </div>
      )}

      {/* ==================================================== what is happening */}
      <h2 className="section">What is happening now</h2>

      <Body live={live}>
        {(o) => (
          <div className="stats" style={{ marginBottom: 12 }}>
            <Stat label="Bot" value={<span className="ok">online</span>}
                  hint={`up ${uptime(o.uptime_seconds)}`} big />
            <Stat label="Active watches" value={num(o.watches?.active)} to="/admin/live" big
                  hint={Object.entries(o.watches?.by_chain ?? {})
                    .map(([k, v]) => `${k} ${v}`).join(" · ") || "none running"} />
            <Stat label="Alerts 24h" value={num(o.alerts_window)} to="/admin/alerts" big
                  hint={`${num(o.alerts_total)} all time`} />
            <Stat label="Wallets known" value={num(counts.data?.wallets)} to="/admin/wallets" big
                  hint={`${num(counts.data?.discovered_24h)} discovered in 24h`} />
            <Stat label="Observations" value={num(counts.data?.observations)}
                  hint={`${num(counts.data?.observations_24h)} in 24h · kept forever`} />
            <Stat label="Scored" value={num(counts.data?.scored)}
                  hint="wallets with a discovery value" />
            <Stat label="Watchers" value={num(counts.data?.watchers)} to="/admin/watchers"
                  hint="wallets under ongoing watch" />
            <Stat label="Machines" value={num(counts.data?.bots)}
                  hint="scored 60+ on automation — hidden by default, never deleted" />
          </div>
        )}
      </Body>

      <div className="grid side">
        <Panel
          title="Alpha — only what cleared the bar"
          note="A curated feed, not a transaction stream. Everything else is on Activity."
          actions={<Link to="/admin/alpha">feed →</Link>}
        >
          <Body live={alpha} empty="Nothing has cleared the bar this week.">
            {(a) => (
              <ul className="feed compact">
                {a.rows.slice(0, 10).map((e, i) => (
                  <li
                    key={i}
                    className={e.wallet ? "feed-row clickable" : "feed-row"}
                    onClick={e.wallet && e.chain
                      ? () => nav(`/admin/wallets/${e.chain}/${e.wallet}`)
                      : undefined}
                  >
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
            )}
          </Body>
        </Panel>

        <div>
          <Panel title="Alerts by type · 24h">
            <Body live={live}>
              {(o) =>
                o.alerts_by_type?.length ? (
                  <HBars
                    rows={o.alerts_by_type.map((a) => ({ label: a.alert_type, value: a.n }))}
                    format={(v) => num(v)}
                  />
                ) : (
                  <p className="empty">
                    No alert fired in this window. That is a quiet market or a
                    quiet watchlist, not a failure.
                  </p>
                )
              }
            </Body>
          </Panel>

          <Panel title="Ending soonest"
                 note="A watch about to lapse is the one worth seeing."
                 actions={<Link to="/admin/live">watchboard →</Link>}>
            <Body live={watches} empty="No watches running.">
              {(w) => (
                <Table
                  dense
                  head={["Token", "Chain", "Alerts", "Left"]}
                  rows={[...(w.watches ?? [])]
                    .sort((a, b) => a.seconds_left - b.seconds_left)
                    .slice(0, 6)
                    .map((r) => [
                      <TokenLink chain={r.chain} token={r.mint} symbol={r.symbol} />,
                      <Chain chain={r.chain} />,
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

      {/* ===================================================== who is interesting */}
      <h2 className="section">Who is interesting</h2>

      <Panel
        title="Suggested for promotion"
        note="The system recommends; you approve. Nothing here promotes itself."
        actions={<Link to="/admin/candidates">queue →</Link>}
      >
        <Body
          live={cands}
          empty="Nothing is being suggested. Discovery value needs three sightings and three graded outcomes, so the queue fills over days."
        >
          {(c) => (
            <Table
              dense
              head={["Wallet", "Discovery", "Signals", "Tokens", "Why", "Confidence"]}
              onRow={(i) => nav(`/admin/wallets/${c.rows[i].chain}/${c.rows[i].address}`)}
              rows={c.rows.map((r) => [
                <span>
                  <WalletLink chain={r.chain} address={r.address} />{" "}
                  <Chain chain={r.chain} />
                </span>,
                <ScoreChip value={r.discovery_value} />,
                num(r.discovery_count),
                num(r.unique_tokens),
                <span className="small">
                  {(r.recommend?.evidence ?? []).slice(0, 2).join(" · ")}
                </span>,
                <Badge tone={r.recommend?.confidence === "high" ? "ok" : "muted"}>
                  {r.recommend?.confidence ?? "none"}
                </Badge>,
              ])}
            />
          )}
        </Body>
      </Panel>

      <div className="grid three">
        <RankPanel
          title="Top discovery value"
          to="/admin/rankings"
          kind="discovery"
          note="Worth to us, not trading skill."
          format={(v) => <ScoreChip value={v} />}
        />
        <RankPanel
          title="Best dormant re-entries"
          to="/admin/rankings"
          kind="dormant"
          note="The bot's own dormancy confidence at the time."
          format={(v) => <ScoreChip value={v} />}
        />
        <RankPanel
          title="Best profit takers"
          to="/admin/rankings"
          kind="profit_takers"
          note="Realised only, over positions that closed."
          format={(v) => (
            <b className={(v ?? 0) >= 0 ? "ok" : "bad"}>{usd(v)}</b>
          )}
        />
      </div>

      {/* ====================================================== what is performing */}
      <h2 className="section">What is performing</h2>

      <div className="grid side">
        <Panel
          title="Signal performance"
          note="Rates over MEASURED alerts only. A horizon nobody could read is excluded, not counted as flat."
          actions={<Link to="/admin/performance">detail →</Link>}
        >
          <Body live={signals} empty="No alert has been measured at any horizon yet.">
            {(s) => (
              <Table
                dense
                head={["Signal", "Sample", "Median", "Positive", "2x"]}
                rows={(s.signals ?? []).slice(0, 10).map((r) => [
                  <Signal kind={r.signal} />,
                  <span className={r.meaningful ? "sample" : "sample thin"}>
                    {num(r.samples)}
                    {r.meaningful ? "" : " · too few to conclude"}
                  </span>,
                  pct(r.median_roi),
                  `${r.positive_rate?.toFixed(0) ?? "—"}%`,
                  `${r.x2_rate?.toFixed(0) ?? "—"}%`,
                ])}
              />
            )}
          </Body>
        </Panel>

        <div>
          <Panel title="Triage" note="Where the wallet database stands.">
            <Body live={counts}>
              {(c) => (
                <Table
                  dense
                  head={["Status", "Wallets"]}
                  onRow={() => nav("/admin/wallets")}
                  rows={Object.entries(c.status ?? {}).map(([k, v]) => [
                    <Badge tone={k === "WATCHER" ? "ok" : "info"}>{k.toLowerCase()}</Badge>,
                    num(v),
                  ])}
                  empty="Nobody has triaged a wallet yet — everything is OBSERVED, which is the default and is not stored."
                />
              )}
            </Body>
          </Panel>
          <ActivityFeed limit={14} interval={12} title="Everything else" />
        </div>
      </div>

      {/* ================================================================ system */}
      <h2 className="section">Is the machine healthy</h2>

      <Body live={live}>
        {(o) => (
          <>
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

              <Panel title="Providers · 24h" actions={<Link to="/admin/api">detail →</Link>}>
                <Table
                  dense
                  head={["Provider", "Calls", "Cached", "Live", "Fails", "429", "ms"]}
                  rows={Object.entries(o.api ?? {}).map(([name, u]) => [
                    name, num(u.calls), num(u.cache_hits), num(u.live),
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
                  <Stat label="Connected"
                        value={<><Dot tone={o.store?.connected ? "ok" : "bad"} />{" "}
                          {o.store?.connected ? "yes" : "no"}</>} />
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

// One token: what it is, why RayTrack watched it, what fired, and what came of it.

import { Link, useNavigate, useParams } from "react-router-dom";
import { LineChart } from "../lib/charts";
import { TrackingPanel, type TrackingState } from "../components/TrackingPanel";
import { TokenWallets } from "../components/TokenWallets";
import { PinButton } from "../components/Workspace";
import { useVisit } from "../lib/workspace";
import { useLive } from "../lib/refresh";
import {
  Action,
  Badge,
  Body,
  Chain,
  Copy,
  Countdown,
  Field,
  Missing,
  Panel,
  Sample,
  Signal,
  Stat,
  Table,
  WalletLink,
  ago,
  explorer,
  num,
  pct,
  short,
  stamp,
  usd,
} from "../lib/ui";

// Every horizon an alert CAN be measured at. Only two are scheduled passively
// now -- 1h and 24h -- and the rest arrive when somebody turns tracking on for
// a token. So a column here is often empty, and that is the honest reading:
// unmeasured, not flat. The table renders a dash for it rather than a zero.
const HORIZONS = ["5m", "15m", "30m", "1h", "6h", "24h"];

interface Reading {
  mcap: number | null;
  liquidity: number | null;
  at: number | null;
  source: string;
}

/**
 * The market caps, side by side and never merged.
 *
 * Reading order is deliberate: the most recent stored reading first, then the
 * moments that explain it. A tile is absent rather than dashed when that
 * moment never happened — a token nobody watched has no "at watch", and
 * printing "—" for it would suggest a reading that failed instead of an event
 * that did not occur.
 */
function MarketRow({ market }: { market: Detail["market"] }) {
  if (!market) return null;
  const tiles: [string, Reading | null][] = [
    ["Market cap now", market.latest],
    ["At watch", market.at_watch],
    ["At first alert", market.at_first_alert],
    ["At last alert", market.at_last_alert],
    ["Peak sampled", market.peak_sampled],
    ["At detection", market.at_detection],
  ];
  const have = tiles.filter(([, r]) => r);
  if (!have.length) {
    return (
      <div className="gap-note" style={{ marginBottom: 12 }}>
        No market reading has been stored for this token yet. Nothing on this
        page is fetched live, so there is nothing to show rather than nothing
        to find.
      </div>
    );
  }
  return (
    <>
      <div className="stats" style={{ marginBottom: 4 }}>
        {have.map(([label, r]) => (
          <Stat
            key={label}
            label={label}
            value={usd(r!.mcap)}
            hint={[
              r!.liquidity != null ? `${usd(r!.liquidity)} liquidity` : null,
              r!.at ? `read ${ago(r!.at)} ago` : null,
              r!.source,
            ].filter(Boolean).join(" · ")}
          />
        ))}
      </div>
      <p className="col-note" style={{ marginBottom: 12 }}>{market.note}</p>
    </>
  );
}

interface Detail {
  ok: boolean; chain: string; token: string; reason?: string;
  identity: { symbol: string | null; name: string | null;
              holder_count: number | null; first_seen: number | null;
              last_seen: number | null; known: boolean };
  contract: { verified: boolean | null; proxy: boolean | null;
              deployer: string | null } | null;
  /** The deployment record, when detection saw this token. */
  deployment: {
    detected_at: number; deployed_at: number | null; source: string;
    kind: string | null; status: string | null; protocol: string | null;
    protocol_confidence: string | null; deployer: string | null;
    deployer_via: string | null; quality: string | null;
    resolution: string | null; resolution_detail: string | null;
    creation_state: string | null; disposition: string | null;
    disposition_why: string | null; score: number | null;
    score_band: string | null; trigger_name: string | null;
    deployer_worth: number | null; funding_usd: number | null;
    dormancy_days: number | null; tradeability: string | null;
    risk_level: string | null; risk_flags: string[];
    actionability: string | null; actionability_why: string | null;
    alerts_sent: number;
  } | null;
  watch: { symbol: string | null; until: number; rooms: number | null;
           alerts: number; mcap_at_watch: number | null;
           missing_signals: string[]; chats: number[] | null } | null;
  watch_reason: string | null;
  alerts: { id: number; alert_type: string; triggered_at: number;
            trigger_mcap: number | null; wallets_involved: number;
            dormant_count: number; freshie_count: number; whale_count: number;
            peak_roi_pct: number | null; max_drawdown_pct: number | null;
            performance: Record<string, number | null>;
            intel: { signal_score: number | null; buy_significance: number | null;
                     signal_band: string | null } | null }[];
  alert_count: number;
  signal_quality: Record<string, Record<string, {
    samples: number; meaningful: boolean; median_roi?: number;
    positive_rate?: number; x2_rate?: number; x5_rate?: number;
    x10_rate?: number }>>;
  wallets: { wallet: string; labels: string[]; buy_usd: number | null;
             worth_usd: number | null; alert_type: string;
             triggered_at: number; alert_id: number }[];
  trades: { tx_hash: string; wallet: string; side: string; usd: number | null;
            price_usd: number | null; ts: number }[];
  snapshots: { ts: number; price_usd: number | null; mcap_usd: number | null;
               liquidity_usd: number | null }[];
  missing_signals: string[];
  capabilities?: string[];
  /** Each market reading, saying WHICH one it is and when it was taken. */
  market: {
    latest: Reading | null;
    at_watch: Reading | null;
    at_first_alert: Reading | null;
    at_last_alert: Reading | null;
    peak_sampled: Reading | null;
    at_detection: Reading | null;
    note: string;
  } | null;
  tracking: { id: number; chat_id: number; status: string; live: boolean;
              expires_at: number; expires_in: number; intervals: string[];
              events: string[]; thresholds: Record<string, number>;
              checks: number; no_change: number; events_fired: number;
              provider_calls: number }[];
  note: string;
}

/** The deployment, as four separate verdicts. Never one merged "safety". */
function DeploymentPanel({ d, chain }: { d: NonNullable<Detail["deployment"]>;
                                        chain: string }) {
  const tone = (v: string | null, good: string[], bad: string[]) =>
    v == null ? "muted" : good.includes(v) ? "ok" : bad.includes(v) ? "bad" : "warn";
  return (
    <Panel
      title="Deployment"
      note="What detection recorded. Signal says how interesting the deployer is; tradeability, risk and actionability are separate questions and are never averaged into one."
      actions={<Link to={`/admin/deployments?tab=feed&chain=${chain}`}>deployment intel →</Link>}
    >
      <div className="stats" style={{ marginBottom: 10 }}>
        <Stat label="Launchpad"
              value={d.protocol ?? <span className="muted">not attributed</span>}
              hint={d.protocol_confidence ? `${d.protocol_confidence.toLowerCase()} evidence` : undefined} />
        <Stat label="Signal"
              value={d.score != null ? d.score.toFixed(0) : "—"}
              hint={d.score_band ?? d.trigger_name ?? undefined} />
        <Stat label="Tradeability"
              value={<Badge tone={tone(d.tradeability, ["BUYABLE_SELLABLE_VERIFIED"],
                                       ["NOT_TRADEABLE", "SELL_BLOCKED"])}>
                       {(d.tradeability ?? "NOT CHECKED").replace(/_/g, " ")}</Badge>} />
        <Stat label="Risk"
              value={<Badge tone={tone(d.risk_level, ["LOW"], ["HIGH", "CRITICAL"])}>
                       {d.risk_level ?? "NOT CHECKED"}</Badge>} />
        <Stat label="Actionability"
              value={<Badge tone={tone(d.actionability, ["ACTIONABLE"], ["BLOCKED"])}>
                       {(d.actionability ?? "NOT DECIDED").replace(/_/g, " ")}</Badge>}
              hint={d.actionability_why ?? undefined} />
        <Stat label="Deployment alerts" value={num(d.alerts_sent)} />
      </div>
      <Field label="Deployer" value={d.deployer
        ? <WalletLink chain={chain} address={d.deployer} />
        : <span className="muted">{d.resolution?.replace(/_/g, " ").toLowerCase() ?? "not resolved"}</span>} />
      {d.deployer && (
        <Field label="How it was found"
               value={`${d.deployer_via ?? "—"} · ${d.quality ?? "unrated"}`} />
      )}
      <Field label="Deployer worth" value={usd(d.deployer_worth)} />
      <Field label="Funding" value={usd(d.funding_usd)} />
      <Field label="Dormancy" value={d.dormancy_days != null ? `${d.dormancy_days.toFixed(1)} days` : "—"} />
      <Field label="Seen" value={`${ago(d.detected_at)} ago via ${d.source}`} />
      {d.deployed_at && <Field label="Deployed" value={`${ago(d.deployed_at)} ago`} />}
      {d.creation_state && <Field label="Creation evidence" value={d.creation_state.replace(/_/g, " ").toLowerCase()} />}
      <Field label="Outcome" value={d.disposition
        ? <span><b>{d.disposition}</b>{d.disposition_why ? ` — ${d.disposition_why}` : ""}</span>
        : "—"} />
      {d.risk_flags.length > 0 && (
        <Field label="Risk flags" value={d.risk_flags.join(", ")} />
      )}
    </Panel>
  );
}

export default function TokenDetail() {
  const nav = useNavigate();
  const { chain, token } = useParams();
  const live = useLive<Detail>(`/tokens/${chain}/${token}`, { interval: 30 });
  const hist = useLive<{ signals: { id: number; symbol: string | null;
                                    alert_type: string; triggered_at: number;
                                    signal_score: number | null;
                                    peak_roi_pct: number | null }[] }>(
    `/signals/recent?chain=${chain}&token=${token}&limit=5`, { interval: 120 });

  // §30. Recorded from the page rather than from the click that opened it, so
  // a token reached from a link, the palette or a pasted URL is remembered the
  // same way. The symbol is only known once the payload lands, which is why
  // this takes the loaded value and not the route parameter.
  useVisit(
    "token",
    chain && token ? `/admin/tokens/${chain}/${token}` : null,
    live.data?.identity?.symbol ?? (token ? short(token, 6, 4) : null),
    live.data?.identity?.name ?? undefined,
    chain,
  );

  return (
    <Body live={live}>
      {(d) => {
        if (!d.ok) return <p className="error">{d.reason ?? "Not found."}</p>;
        return (
          <>
            <div className="detail-head">
              <div>
                <h1>{d.identity.symbol ?? short(d.token, 8, 6)}</h1>
                <div className="addr">
                  <Chain chain={d.chain} />
                  {d.identity.name && <span>{d.identity.name}</span>}
                  <code>{d.token}</code>
                  <Copy value={d.token} />
                </div>
              </div>
              <div className="detail-actions">
                {d.watch ? (
                  <>
                    <Badge tone="ok">watching</Badge>
                    <Countdown until={d.watch.until} />
                    <Action
                      label="Stop watch"
                      danger
                      path="/watches/stop"
                      body={{ mint: d.token, scope: "all", confirm: true }}
                      confirm={`This ends the watch in ${d.watch.rooms ?? "all"} room(s), including rooms you are not in.`}
                      onDone={live.reload}
                    />
                  </>
                ) : (
                  <Badge tone="muted">{d.watch_reason ?? "not watched"}</Badge>
                )}
                {explorer(d.chain, "token", d.token) && (
                  <a href={explorer(d.chain, "token", d.token)!}
                     target="_blank" rel="noreferrer"><button>Explorer</button></a>
                )}
                <PinButton entity={{
                  kind: "token",
                  href: `/admin/tokens/${d.chain}/${d.token}`,
                  label: d.identity.symbol ?? short(d.token, 6, 4),
                  sub: d.identity.name ?? undefined,
                  chain: d.chain,
                }} />
              </div>
            </div>

            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Alerts" value={num(d.alert_count)} big />
              <Stat label="Holders"
                    value={num(d.identity.holder_count)}
                    // §11: "If holders are unavailable: explain why." The
                    // capability string is lower-case (`holders`); matching on
                    // "HOLDERS" made every chain look incapable, so this said
                    // "holders cannot be read on solana" about a chain whose
                    // holder list the bot reads on demand. A capability check
                    // that silently never matches is worse than none, because
                    // it prints a confident wrong reason.
                    hint={d.identity.holder_count == null
                      ? (d.capabilities?.includes("holders")
                          ? "no holder count stored — nothing has read it yet"
                          : `holders cannot be read on ${d.chain}`)
                      : undefined} />
              <Stat label="First seen"
                    value={d.identity.first_seen ? `${ago(d.identity.first_seen)} ago` : "—"} />
              <Stat label="Wallets seen" value={num(d.wallets?.length)} />
            </div>

            {/*
              §11: four different market caps, never merged into one tile.
              The page used to print a single "Market cap —" while the alert
              timeline below it listed an entry cap of $1.84m on the same
              screen, which reads as a token nobody can price. They are
              different questions — what it is worth now, what it was worth
              when a room started watching, what it was worth when the bot
              interrupted one — and the answer to each is the reading stored
              at that moment. Nothing here is fetched: §40 forbids this page
              from calling a provider, so every figure says when it was taken.
            */}
            <MarketRow market={d.market} />

            {d.missing_signals?.length > 0 && (
              <div className="gap-note">
                On {d.chain} this bot cannot look for:{" "}
                {d.missing_signals.join(", ")}. Their absence below is a
                question nobody asked, not an answer.
              </div>
            )}

            {d.deployment && <DeploymentPanel d={d.deployment} chain={d.chain} />}

            <TrackingPanel
              chain={d.chain}
              token={d.token}
              symbol={d.identity.symbol}
              rooms={trackingRooms(d)}
              onChanged={live.reload}
            />

            <div className="grid side">
              <Panel title="Market cap since we started sampling"
                     note={d.note}>
                <LineChart
                  points={(d.snapshots ?? []).map((s) => ({
                    x: s.ts, y: s.mcap_usd,
                  }))}
                  format={(v) => usd(v)}
                  note="No market snapshots stored for this token yet. They are written as alert horizons are measured."
                />
              </Panel>

              <Panel title="Last 5 signals"
                     note="Score when called, result after.">
                <Body live={hist} empty="No signals recorded.">
                  {(h) => (
                    <Table
                      dense
                      head={["When", "Type", "Score", "Peak"]}
                      rows={(h.signals ?? []).map((s) => [
                        <Link to={`/admin/alerts/${s.id}`}>{ago(s.triggered_at)} ago</Link>,
                        <Signal kind={s.alert_type} />,
                        s.signal_score != null ? s.signal_score.toFixed(0)
                          : <span className="muted">—</span>,
                        s.peak_roi_pct != null ? pct(s.peak_roi_pct)
                          : <span className="muted">pending</span>,
                      ])}
                    />
                  )}
                </Body>
              </Panel>
            </div>

            <Panel title="Alert timeline"
                   note="Every alert on this contract, newest first. Click one for its full reasoning.">
              <Table
                head={["When", "Type", "Signal", "Buy sig", "D/F/W", "Entry mc",
                       ...HORIZONS, "Peak"]}
                // Router navigation, not window.location: a full reload
                // dropped the in-app history the Back link walks.
                onRow={(i) => nav(`/admin/alerts/${d.alerts[i].id}`)}
                rows={(d.alerts ?? []).map((a) => [
                  stamp(a.triggered_at),
                  <Signal kind={a.alert_type} />,
                  a.intel?.signal_score != null
                    ? <b>{a.intel.signal_score.toFixed(0)}</b>
                    : <span className="muted">—</span>,
                  a.intel?.buy_significance != null
                    ? a.intel.buy_significance.toFixed(0)
                    : <span className="muted">—</span>,
                  `${a.dormant_count}/${a.freshie_count}/${a.whale_count}`,
                  usd(a.trigger_mcap),
                  ...HORIZONS.map((h) => {
                    const v = a.performance?.[h];
                    return v == null ? <span className="muted">—</span>
                      : <span className={v >= 0 ? "ok" : "bad"}>{pct(v)}</span>;
                  }),
                  a.peak_roi_pct != null ? pct(a.peak_roi_pct)
                    : <span className="muted">pending</span>,
                ])}
                empty="No alert has fired on this token."
              />
            </Panel>

            <Panel title="Signal quality on this token"
                   note="Rates over MEASURED alerts only. A horizon nobody could read is excluded, not counted as flat.">
              <Table
                head={["Signal", "Horizon", "Sample", "Median", "Positive", "2x", "5x", "10x"]}
                rows={Object.entries(d.signal_quality ?? {}).flatMap(([kind, hz]) =>
                  Object.entries(hz).map(([h, r]) => [
                    <Signal kind={kind} />,
                    h,
                    <Sample n={r.samples} meaningful={r.meaningful} />,
                    r.median_roi != null ? pct(r.median_roi) : "—",
                    r.positive_rate != null ? `${r.positive_rate.toFixed(0)}%` : "—",
                    r.x2_rate != null ? `${r.x2_rate.toFixed(0)}%` : "—",
                    r.x5_rate != null ? `${r.x5_rate.toFixed(0)}%` : "—",
                    r.x10_rate != null ? `${r.x10_rate.toFixed(0)}%` : "—",
                  ]),
                )}
                empty="No alert on this token has been measured at any horizon yet."
              />
            </Panel>

            <TokenWallets chain={d.chain} token={d.token} />

            <div className="grid two">
              <Panel title="Wallets on the alerts themselves"
                     note="What each alert named, in order. The panel above is the permanent record across every sighting.">
                <Table
                  dense
                  head={["Wallet", "Signal", "Bought", "Worth", "When"]}
                  rows={(d.wallets ?? []).slice(0, 25).map((w) => [
                    <WalletLink chain={d.chain} address={w.wallet} />,
                    <Signal kind={w.alert_type} />,
                    usd(w.buy_usd),
                    usd(w.worth_usd),
                    `${ago(w.triggered_at)} ago`,
                  ])}
                  empty="No wallet has been recorded on an alert for this token."
                />
              </Panel>

              <Panel title="Recent trades"
                     note="What the watcher actually recorded — not a full chain history.">
                <Table
                  dense
                  head={["When", "Wallet", "Side", "USD"]}
                  rows={(d.trades ?? []).map((t) => [
                    `${ago(t.ts)} ago`,
                    <WalletLink chain={d.chain} address={t.wallet} />,
                    <span className={t.side === "buy" ? "ok" : "bad"}>{t.side}</span>,
                    usd(t.usd),
                  ])}
                  empty="No trades recorded for this token."
                />
              </Panel>
            </div>

            {d.contract && (
              <Panel title="Contract">
                <Field label="Source verified"
                       value={d.contract.verified == null ? "not read"
                         : d.contract.verified ? "yes" : "no"} />
                <Field label="Proxy"
                       value={d.contract.proxy == null ? "not read"
                         : d.contract.proxy ? "yes" : "no"} />
                <Field label="Deployer" value={d.contract.deployer
                  ? short(d.contract.deployer, 8, 6) : "—"} />
              </Panel>
            )}

            {d.watch && <Missing signals={d.watch.missing_signals} />}
          </>
        );
      }}
    </Body>
  );
}


// Which rooms the panel can act on: every room already tracking this token,
// plus every room watching it. Offered rather than typed -- a chat id somebody
// keys in wrongly is somebody else's follow-ups going to the wrong group.
function trackingRooms(d: Detail): { id: number; state: TrackingState }[] {
  const out = new Map<number, TrackingState>();
  for (const t of d.tracking ?? []) {
    out.set(t.chat_id, {
      tracking: t.live, id: t.id, status: t.status,
      expires_in: t.expires_in, intervals: t.intervals, events: t.events,
      thresholds: t.thresholds, checks: t.checks, no_change: t.no_change,
      events_fired: t.events_fired, provider_calls: t.provider_calls,
      chat_id: t.chat_id,
    });
  }
  for (const chat of d.watch?.chats ?? []) {
    if (!out.has(chat))
      out.set(chat, {
        tracking: false, status: null, expires_in: null,
        intervals: [], events: [], thresholds: {}, chat_id: chat,
      });
  }
  return [...out.entries()].map(([id, state]) => ({ id, state }));
}

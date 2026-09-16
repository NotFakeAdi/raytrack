// One token: what it is, why RayTrack watched it, what fired, and what came of it.

import { Link, useParams } from "react-router-dom";
import { LineChart } from "../lib/charts";
import { TrackingPanel, type TrackingState } from "../components/TrackingPanel";
import { TokenWallets } from "../components/TokenWallets";
import { PinButton } from "../components/Workspace";
import { useVisit } from "../lib/workspace";
import { useLive } from "../lib/refresh";
import { usePeek } from "../components/QuickView";
import { useUrlState } from "../lib/urlstate";
import {
  Action,
  Badge,
  Body,
  Chain,
  DataState,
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
  /** "fdv" when the figure is fully diluted value rather than market cap. */
  measure?: "market_cap" | "fdv";
  /** Only on the latest reading: LIVE, STALE or NOT_MEASURED. */
  freshness?: string;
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
  const moments: [string, Reading | null][] = [
    ["Latest", market.latest],
    ["At watch", market.at_watch],
    ["At first alert", market.at_first_alert],
    ["At last alert", market.at_last_alert],
    ["Peak sampled", market.peak_sampled],
    ["At detection", market.at_detection],
  ];
  const caps = moments.filter(([, r]) => r && r.mcap != null);
  // Liquidity is its own row: a cap and a pool depth are two facts, and the
  // hint under a cap tile was the only place a liquidity reading appeared.
  const liqs = moments.filter(([, r]) => r && r.liquidity != null);
  if (!caps.length && !liqs.length) {
    return (
      <div className="gap-note" style={{ marginBottom: 12 }}>
        No market reading has been stored for this token yet. Nothing on this
        page is fetched live, so there is nothing to show rather than nothing
        to find.
      </div>
    );
  }
  const when = (r: Reading) =>
    [r.at ? `read ${ago(r.at)} ago` : "time not recorded", r.source]
      .filter(Boolean).join(" · ");
  const fresh = (r: Reading | null) =>
    r?.freshness ? (
      <Badge tone={r.freshness === "LIVE" ? "ok" : r.freshness === "STALE" ? "warn" : "muted"}>
        {r.freshness.replace("_", " ")}
      </Badge>
    ) : null;
  return (
    <>
      {caps.length > 0 && (
        <div className="stats" style={{ marginBottom: 4 }}>
          {caps.map(([label, r]) => (
            <Stat
              key={`mc-${label}`}
              label={r!.measure === "fdv" ? `FDV ${label.toLowerCase()}` : `Market cap ${label.toLowerCase()}`}
              value={<>{usd(r!.mcap)} {label === "Latest" && fresh(r)}</>}
              hint={when(r!)}
            />
          ))}
        </div>
      )}
      {liqs.length > 0 && (
        <div className="stats" style={{ marginBottom: 4 }}>
          {liqs.map(([label, r]) => (
            <Stat
              key={`liq-${label}`}
              label={`Liquidity ${label.toLowerCase()}`}
              value={<>{usd(r!.liquidity)} {label === "Latest" && fresh(r)}</>}
              hint={when(r!)}
            />
          ))}
        </div>
      )}
      <p className="col-note" style={{ marginBottom: 12 }}>
        {market.note} Liquidity at watch is not recorded by a watch, so it has no tile.
      </p>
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
    /** Flattened validation, or null when nothing was ever validated. */
    validation_view: {
      state: string | null; state_meaning: string; buy: string; sell: string;
      round_trip_pct: number | null; venue: string | null;
      liquidity_usd: number | null; authority_model: string | null;
      mint_authority: string; freeze_authority: string;
      verified_source: boolean | null; proxy: boolean | null;
      lp_status: string; lp_unknown: boolean; top10_pct: number | null;
      pooled_pct: number | null; risk_level: string | null;
      warnings: string[]; not_checked: string[];
    } | null;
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
            price_usd: number | null; ts: number; venue: string | null }[];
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
  /** Concentration from the newest stored scan; null when never scanned. */
  holders: {
    scanned_at: number; source: string; holder_count: number | null;
    scanned: number | null; top1_pct: number | null; top5_pct: number | null;
    top10_pct: number | null; notable: number | null;
    whales: number; fresh: number; dormant: number;
    rows: { owner: string; usd: number | null; pct: number | null;
            worth: number | null; labels: string[]; trades: number | null }[];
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

/** Part 14/31: routes, authorities, LP and concentration. Unknown is said. */
function RiskPanel({ d }: { d: NonNullable<Detail["deployment"]> }) {
  const v = d.validation_view;
  const word = (s: string | null | undefined) =>
    !s || s === "unknown" ? <DataState state="unknown" note="Not readable when this token was validated." />
      : <span>{s.replace(/_/g, " ").toLowerCase()}</span>;
  if (!v) {
    return (
      <Panel title="Risk and tradeability">
        <p className="muted">
          This launch was never validated, so routes, authorities, LP and
          concentration are all <b>unknown</b> — not passed.
        </p>
      </Panel>
    );
  }
  return (
    <Panel title="Risk and tradeability"
           note="A verified route is not a guaranteed fill, and an unknown LP is not an unlocked one.">
      <div className="grid two">
        <div>
          <Field label="Tradeability" value={<span title={v.state_meaning}>{word(v.state)}</span>} />
          <Field label="Buy route" value={word(v.buy)} />
          <Field label="Sell route" value={word(v.sell)} />
          <Field label="Round trip" value={v.round_trip_pct != null ? pct(v.round_trip_pct) : word(null)} />
          <Field label="Venue" value={v.venue ?? word(null)} />
          <Field label="Liquidity (validated)" value={v.liquidity_usd != null ? usd(v.liquidity_usd) : word(null)} />
        </div>
        <div>
          <Field label="Mint authority" value={word(v.mint_authority)} />
          <Field label="Freeze authority" value={word(v.freeze_authority)} />
          <Field label="LP" value={v.lp_unknown ? word(null) : word(v.lp_status)} />
          <Field label="Top 10 holders" value={v.top10_pct != null ? `${v.top10_pct.toFixed(1)}%` : word(null)} />
          <Field label="In pools" value={v.pooled_pct != null ? `${v.pooled_pct.toFixed(1)}%` : word(null)} />
          <Field label="Source verified" value={v.verified_source == null ? word(null) : v.verified_source ? "yes" : "no"} />
        </div>
      </div>
      <Field label="Risk" value={word(v.risk_level)} />
      <Field label="Warnings" value={v.warnings.length ? v.warnings.join(" · ") : "none recorded"} />
      <Field label="Not checked" value={v.not_checked.length ? v.not_checked.join(", ") : "nothing — every check produced a verdict"} />
    </Panel>
  );
}

const RANGES: [string, number | null][] = [
  ["1H", 3600], ["6H", 21600], ["24H", 86400], ["7D", 604800], ["ALL", null],
];

export default function TokenDetail() {
  const { chain, token } = useParams();
  const [, peek] = usePeek();
  const [range, setRange] = useUrlState<string>("range", "ALL", RANGES.map((r) => r[0]));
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
              <Stat label="Age"
                    value={d.deployment?.deployed_at ? `${ago(d.deployment.deployed_at)}`
                      : d.identity.first_seen ? `${ago(d.identity.first_seen)}+` : "—"}
                    hint={d.deployment?.deployed_at ? "since deployment"
                      : d.identity.first_seen ? "since first seen by RayTrack — the token may be older"
                        : "no deployment or first sighting recorded"} />
              <Stat label="Tracking"
                    value={(d.tracking ?? []).some((t) => t.live)
                      ? <Badge tone="ok">{(d.tracking ?? []).filter((t) => t.live).length} room(s)</Badge>
                      : <span className="muted">none</span>}
                    hint="recurring checks on this token" />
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
            {d.deployment && <RiskPanel d={d.deployment} />}

            <TrackingPanel
              chain={d.chain}
              token={d.token}
              symbol={d.identity.symbol}
              rooms={trackingRooms(d)}
              onChanged={live.reload}
            />

            <div className="grid side">
              <Panel title="Market cap since we started sampling"
                     note={d.note}
                     actions={
                       <span className="tabs">
                         {RANGES.map(([k]) => (
                           <button key={k} className={range === k ? "active" : ""}
                                   onClick={() => setRange(k)}>{k}</button>
                         ))}
                       </span>
                     }>
                {(() => {
                  // Stored snapshots only, cut to the range: no continuous
                  // OHLC is invented between readings, and a marker is drawn
                  // only where a real timestamp exists.
                  const span = RANGES.find(([k]) => k === range)?.[1];
                  const now = Math.floor(Date.now() / 1000);
                  const inRange = (ts: number) => span == null || ts >= now - span;
                  const markers = [
                    ...(d.deployment?.detected_at && inRange(d.deployment.detected_at)
                      ? [{ x: d.deployment.detected_at, label: "deployment detected", kind: "deploy" }] : []),
                    ...(d.alerts ?? []).filter((a) => inRange(a.triggered_at)).map((a) => ({
                      x: a.triggered_at, label: `${a.alert_type.replace(/_/g, " ")} alert`,
                      kind: a.alert_type.includes("dormant") ? "dormant"
                        : a.alert_type.includes("whale") ? "whale" : "fresh",
                    })),
                  ];
                  return (
                    <>
                      <LineChart
                        points={(d.snapshots ?? []).filter((s) => inRange(s.ts)).map((s) => ({
                          x: s.ts, y: s.mcap_usd,
                        }))}
                        format={(v) => usd(v)}
                        markers={markers}
                        note={`No market snapshots stored in this range. They are written as alert horizons are measured.`}
                      />
                      {markers.length > 0 && (
                        <p className="chart-key small muted">
                          <i className="key key-deploy" /> deployment{" "}
                          <i className="key key-whale" /> whale{" "}
                          <i className="key key-dormant" /> dormant{" "}
                          <i className="key key-fresh" /> fresh — hover a line for its moment
                        </p>
                      )}
                    </>
                  );
                })()}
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
                onRow={(i) => peek("alert", d.chain, String(d.alerts[i].id))}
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

            <Panel title="Holders"
                   note={d.holders
                     ? `From the ${d.holders.source}, ${ago(d.holders.scanned_at)} ago — concentration moves, so its age matters.`
                     : undefined}>
              {d.holders ? (
                <>
                  <div className="stats" style={{ marginBottom: 8 }}>
                    <Stat label="Holders" value={num(d.holders.holder_count)} />
                    <Stat label="Top holder" value={d.holders.top1_pct != null ? `${d.holders.top1_pct.toFixed(1)}%` : "—"} />
                    <Stat label="Top 5" value={d.holders.top5_pct != null ? `${d.holders.top5_pct.toFixed(1)}%` : "—"}
                          hint="needs five holder shares read" />
                    <Stat label="Top 10" value={d.holders.top10_pct != null ? `${d.holders.top10_pct.toFixed(1)}%` : "—"}
                          hint="needs ten holder shares read" />
                    <Stat label="Observed wallets" value={num(d.wallets?.length)} hint="named on this token's alerts" />
                    <Stat label="Whales · fresh · dormant"
                          value={`${num(d.holders.whales)} · ${num(d.holders.fresh)} · ${num(d.holders.dormant)}`}
                          hint="by the labels the scan gave each holder" />
                  </div>
                  <Table
                    dense
                    head={["Wallet", "Value", "% supply", "Wallet worth", "Labels"]}
                    onRow={(i) => peek("wallet", d.chain, d.holders!.rows[i].owner)}
                    rows={d.holders.rows.slice(0, 25).map((h) => [
                      <WalletLink chain={d.chain} address={h.owner} />,
                      usd(h.usd),
                      h.pct != null ? `${h.pct.toFixed(2)}%` : <span className="muted">—</span>,
                      usd(h.worth),
                      (h.labels ?? []).length ? h.labels.join(", ") : <span className="muted">none</span>,
                    ])}
                    empty="The scan stored no holder rows."
                  />
                </>
              ) : (
                <p className="muted">
                  Never scanned, so holder shares are <b>not measured</b>. A <code>/scan</code> of
                  this token in Telegram stores them; nothing here fetches them.
                </p>
              )}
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
                  head={["When", "Wallet", "Side", "USD", "Price", "Venue"]}
                  rows={(d.trades ?? []).map((t) => [
                    `${ago(t.ts)} ago`,
                    <WalletLink chain={d.chain} address={t.wallet} />,
                    <span className={t.side === "buy" ? "ok" : "bad"}>{t.side}</span>,
                    usd(t.usd),
                    t.price_usd != null ? `$${t.price_usd.toPrecision(3)}` : <span className="muted">—</span>,
                    t.venue ?? <span className="muted">—</span>,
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

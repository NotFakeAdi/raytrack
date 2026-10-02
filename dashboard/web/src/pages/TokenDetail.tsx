// One token: what it is, why RayTrack watched it, what fired, and what came of it.

import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { LineChart } from "../lib/charts";
import { TrackingPanel, type TrackingState } from "../components/TrackingPanel";
import { TokenWallets } from "../components/TokenWallets";
import {
  ConsensusPanel, EarlyCohortsPanel, type Consensus, type EarlyCohorts,
} from "../components/TokenIntelPanels";
import { PinButton } from "../components/Workspace";
import { useVisit } from "../lib/workspace";
import { useLive } from "../lib/refresh";
import { usePeek } from "../components/QuickView";
import { useUrlState } from "../lib/urlstate";
import { useCrumbName } from "../components/Breadcrumbs";
import { Segmented } from "../components/Segmented";
import WatchButton from "../components/WatchButton";
import { Actionable, RiskCell, Tradeable } from "../lib/verdicts";
import {
  Action,
  Badge,
  Body,
  Chain,
  DataState,
  Copy,
  Countdown,
  Field,
  Metric,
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
 * Part 17 fixes the tiles: current, at watch, at first alert, at last alert,
 * at detection, peak sampled -- always in that order, so an operator learns
 * where each one lives. A moment that never happened says so ("never
 * watched") instead of vanishing, and a moment that happened without a
 * reading says NOT MEASURED. Neither is a dash, and neither is a zero.
 */
function MarketRow({ market, watched, alerted, detected }: {
  market: Detail["market"]; watched: boolean; alerted: boolean; detected: boolean;
}) {
  const m = market;
  const when = (r: Reading) =>
    [r.at ? `${ago(r.at)} ago · ${stamp(r.at)}` : "time not recorded", r.source]
      .filter(Boolean).join(" · ");
  const fresh = (r: Reading | null) =>
    r?.freshness ? (
      <Badge tone={r.freshness === "LIVE" ? "ok" : r.freshness === "STALE" ? "warn" : "muted"}>
        {r.freshness.replace("_", " ")}
      </Badge>
    ) : null;
  // [label, reading, did the moment happen, why absent]
  const caps: [string, Reading | null | undefined, boolean, string][] = [
    ["Current MC", m?.latest, true, "no market reading has been stored"],
    ["MC at watch", m?.at_watch, watched, "never watched"],
    ["MC at first alert", m?.at_first_alert, alerted, "no alert yet"],
    ["MC at last alert", m?.at_last_alert, alerted, "no alert yet"],
    // THE RADAR'S OWN SIGHTING. A token that ARRIVED from the radar
    // opened on a page saying "launch not detected by RayTrack", which
    // is true of the launch feed and says nothing about how this token
    // got here. It has been stored since the funnel was built.
    ["MC when radar saw it", m?.at_radar, !!m?.at_radar,
     "the radar has not picked this one up"],
    ["Detection MC", m?.at_detection, detected, "launch not detected by RayTrack"],
    ["Peak sampled MC", m?.peak_sampled, alerted, "nothing sampled after an alert"],
  ];
  const liqs: [string, Reading | null | undefined, boolean, string][] = [
    ["Current liquidity", m?.latest, true, "no market reading has been stored"],
    ["Liquidity at watch", null, watched,
     "a watch records the cap it started at, not the pool depth"],
    ["Liquidity at alert", m?.at_first_alert, alerted, "no alert yet"],
    ["Liquidity when radar saw it", m?.at_radar, !!m?.at_radar,
     "the radar has not picked this one up"],
    ["Liquidity at detection", m?.at_detection, detected, "launch not detected by RayTrack"],
  ];
  // A TILE FOR A MOMENT THAT NEVER HAPPENED IS NOISE. Six of them, each
  // saying "no alert yet" in its own box, was the wall reported as "too
  // many empty places inside" -- and a page of absences buries the three
  // readings that exist. The moments that DID happen keep their tile
  // whether or not a number was measured, because "we were there and
  // read nothing" is a finding and hiding it would be the opposite
  // failure. The rest are listed in one line underneath.
  const tile = ([label, r, happened, why]: [string, Reading | null | undefined, boolean, string],
                field: "mcap" | "liquidity", i: number) => {
    const v = r?.[field];
    const fdv = field === "mcap" && r?.measure === "fdv";
    return (
      <Stat key={`${field}-${i}`}
            label={fdv ? label.replace("MC", "FDV") : label}
            value={v != null
              ? <>{usd(v)} {i === 0 && fresh(r ?? null)}</>
              : happened
                ? <DataState state="not_measured" note={why} />
                : <span className="stat-word muted small">{why}</span>}
            hint={v != null && r ? when(r) : undefined} />
    );
  };
  return (
    <>
      <div className="stats">
        {caps.filter((c) => c[2]).map((c, i) => tile(c, "mcap", i))}
      </div>
      <div className="stats">
        {liqs.filter((c) => c[2]).map((c, i) => tile(c, "liquidity", i))}
      </div>
      {(() => {
        const absent = [...caps, ...liqs].filter((c) => !c[2]);
        if (!absent.length) return null;
        const seen = new Set<string>();
        const lines = absent.filter((c) => !seen.has(c[3]) && seen.add(c[3]));
        return (
          <p className="col-note" style={{ margin: "-6px 0 14px" }}>
            Not shown, because it never happened:{" "}
            {lines.map((c, i) => (
              <span key={c[0]}>{i ? " · " : ""}{c[3]}</span>
            ))}.
          </p>
        );
      })()}
      {m?.note && <p className="col-note" style={{ margin: "-6px 0 14px" }}>{m.note}</p>}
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
  consensus?: Consensus;
  early_cohorts?: EarlyCohorts;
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
  /** Whether the alert list below is the newest N of `alert_count`, so the
   *  panel's note can stop saying "every alert on this contract". */
  alerts_truncated?: boolean;
  /** Every trade recorded for this token, as against the capped `trades`
   *  list the tab label used to print as the count. */
  trade_count?: number;
  signal_quality: Record<string, Record<string, {
    samples: number; meaningful: boolean; median_roi?: number;
    positive_rate?: number; x2_rate?: number; x5_rate?: number;
    x10_rate?: number }>>;
  wallets: { wallet: string; labels: string[]; buy_usd: number | null;
             worth_usd: number | null; alert_type: string;
             triggered_at: number; alert_id: number }[];
  /** DISTINCT wallets named on this token's alerts, counted by the
   *  server. `wallets` above is a hundred alert APPEARANCES, so its
   *  length is neither a wallet count nor a total. */
  wallets_total?: number | null;
  wallets_truncated?: boolean;
  trades: { tx_hash: string; wallet: string; side: string; usd: number | null;
            price_usd: number | null; ts: number; venue: string | null }[];
  snapshots: { ts: number; price_usd: number | null; mcap_usd: number | null;
               liquidity_usd: number | null }[];
  // How many readings exist, and whether the chart holds all of them.
  // The panel's title and its ALL range both claim the whole history.
  snapshots_total: number;
  snapshots_truncated: boolean;
  missing_signals: string[];
  capabilities?: string[];
  /** Each market reading, saying WHICH one it is and when it was taken. */
  market: {
    latest: Reading | null;
    at_watch: Reading | null;
    at_first_alert: Reading | null;
    at_last_alert: Reading | null;
    peak_sampled: Reading | null;
    at_radar: Reading | null;
    at_detection: Reading | null;
    /** Set when the pool has all but emptied since detection. The two
     *  readings it came from travel with it, because the number means
     *  nothing without them. */
    liquidity_collapse: {
      from: number; to: number; pct: number;
      from_at: number | null; to_at: number | null;
    } | null;
    note: string;
  } | null;
  /** Concentration from the newest stored scan; null when never scanned. */
  holders: {
    scanned_at: number; source: string; holder_count: number | null;
    scanned: number | null; top1_pct: number | null; top5_pct: number | null;
    top10_pct: number | null; notable: number | null;
    whales: number; fresh: number; dormant: number; rich: number;
    kinds: string[];
    rows: { owner: string; usd: number | null; pct: number | null;
            worth: number | null; labels: string[]; trades: number | null;
            kinds: string[]; notable: boolean }[];
  } | null;
  tracking: { id: number; chat_id: number; status: string; live: boolean;
              expires_at: number; expires_in: number; intervals: string[];
              events: string[]; thresholds: Record<string, number>;
              checks: number; no_change: number; events_fired: number;
              provider_calls: number }[];
  note: string;
}

/** The deployment, as four separate verdicts. Never one merged "safety". */
function DeploymentPanel({ d, chain, token }: { d: NonNullable<Detail["deployment"]>;
                                               chain: string; token: string }) {
  return (
    <Panel
      title="Deployment"
      note="What detection recorded. Signal says how interesting the deployer is; tradeability, risk and actionability are separate questions and are never averaged into one."
      actions={<Link to={`/admin/deployments/${chain}/${token}`}>deployment detail →</Link>}
    >
      <div className="stats" style={{ marginBottom: 10 }}>
        <Stat label="Launchpad"
              value={d.protocol ? <Link to={`/admin/deployments/launchpads/${d.protocol}`}>{d.protocol}</Link>
                : <span className="muted">not attributed</span>}
              hint={d.protocol_confidence ? `${d.protocol_confidence.toLowerCase()} evidence` : undefined} />
        <Stat label="Signal"
              value={d.score != null ? d.score.toFixed(0) : "—"}
              hint={d.score_band ?? d.trigger_name ?? undefined} />
        <Stat label="Tradeability" value={<Tradeable state={d.tradeability} />} />
        <Stat label="Risk" value={<RiskCell level={d.risk_level} flags={d.risk_flags} />} />
        <Stat label="Actionability"
              value={<Actionable mode={d.actionability} why={d.actionability_why} />}
              hint={d.actionability_why ?? undefined} />
        <Stat label="Deployment alerts" value={num(d.alerts_sent)} />
        <Stat label="Deployer wealth" value={<Metric value={d.deployer_worth} format={usd} missing="not_measured" />} />
      </div>
      <Field label="Deployer" value={d.deployer
        ? <WalletLink chain={chain} address={d.deployer} />
        : <span className="muted">{d.resolution?.replace(/_/g, " ").toLowerCase() ?? "not resolved"}</span>} />
      {d.deployer && (
        <Field label="How it was found"
               value={`${d.deployer_via ?? "—"} · ${d.quality ?? "unrated"}`} />
      )}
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

const TABS: [string, string][] = [
  ["overview", "Overview"], ["holders", "Holders"], ["trades", "Trades"],
  ["alerts", "Alerts"], ["deployment", "Deployment"], ["risk", "Risk"],
];

const RANGES: [string, number | null][] = [
  ["1H", 3600], ["6H", 21600], ["24H", 86400], ["7D", 604800], ["ALL", null],
];

/**
 * Read this token's market once, on request, and store it.
 *
 * Reported as: opening a token off the DEX Radar showed an empty page,
 * because nothing had ever sampled it — and the only way to get a number
 * was to start watching, which spends a provider call every sweep for as
 * long as the watch lives. "There's no need to keep tracking it 24/7."
 *
 * OPENING THE PAGE IS THE REQUEST, so it fires on its own — but ONCE per
 * token, and only when there is nothing to show. The page is on a
 * thirty-second clock: a read tied to the payload instead of to the token
 * would re-fire on every refresh and turn one page into a permanent
 * poller, which is the exact cost the report asked to avoid.
 *
 * ASKED IS A MODULE SET, NOT A REF, and that is the whole of a bug worth
 * naming. A ref dies with the mount, and "already read" is not always
 * visible afterwards: `_useful` server-side accepts a reading that
 * carries only a PRICE, while `_token_market.entry()` returns null when
 * mcap and liquidity are both absent — so a fresh launch DexScreener
 * prices but does not cap can be read, stored and cooled, and still
 * leave `hasReading` false. With a ref, every navigation back to that
 * token re-fired, and once the server cooldown lapsed it spent again:
 * one token the operator keeps revisiting, a permanent poller, no tile
 * ever filling to stop it. The set outlives remounts, so the question is
 * asked once per token per browser session and a hard reload is the only
 * thing that asks again — which the server cooldown then absorbs.
 */
const ASKED = new Set<string>();

/** Mirrors `services/token_read.FORCE_FLOOR_S` — for WORDING only. The
 *  server owns the limit and returns the seconds it is actually holding
 *  (`cooldown_s`), which is what the countdown runs on; this is just the
 *  number the tooltip says out loud. */
const FORCE_FLOOR_S = 15;
function useReadNow(chain: string | undefined, token: string | undefined,
                    hasReading: boolean, loaded: boolean, reload: () => void) {
  const [reading, setReading] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  // Seconds the server says it is holding. Counted down here so a press
  // during the window disables the button and names the wait, instead of
  // silently doing nothing -- which is what a button that cannot spend
  // looks like from the outside.
  const [cooling, setCooling] = useState(0);
  useEffect(() => {
    if (cooling <= 0) return;
    const t = window.setInterval(() => setCooling((c) => Math.max(0, c - 1)), 1000);
    return () => window.clearInterval(t);
  }, [cooling > 0]);

  const read = useCallback(async (force: boolean) => {
    if (!chain || !token) return;
    setReading(true); setNote(null);
    try {
      const r = await api.post<{
        ok: boolean; why?: string; spent?: boolean; stored?: boolean;
        missing?: string[]; cooldown_s?: number;
      }>(`/tokens/${chain}/${token}/read${force ? "?force=1" : ""}`, {});
      if (!r.ok) { setNote(r.why ?? "could not read it");
                   setCooling(r.cooldown_s ?? 0); }
      else if (!r.spent) { setNote(r.why ?? "reusing a recent reading");
                           setCooling(r.cooldown_s ?? 0); }
      else {
        // NAMED, not counted. "2 fields missing" tells an operator
        // nothing; "the index reports no market cap for this" is the
        // reason the tile is empty and is the whole answer.
        setCooling(r.cooldown_s ?? 0);
        setNote(r.missing?.length
          ? `read · the index reports no ${r.missing
              .map((m) => m.replace(/_usd$/, "").replace("mcap", "market cap"))
              .join(" or ")}`
          : r.stored === false ? "read, but it could not be stored" : "read");
        reload();
      }
    } catch (e) {
      setNote(String(e));
    } finally { setReading(false); }
  }, [chain, token, reload]);

  useEffect(() => {
    const key = `${chain}/${token}`;
    if (!loaded || hasReading || ASKED.has(key)) return;
    ASKED.add(key);
    void read(false);
  }, [chain, token, hasReading, loaded, read]);

  return { reading, note, read, cooling };
}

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

  // A reading EXISTS when the latest entry actually carries a number. A
  // `latest` object whose mcap and liquidity are both null is what an
  // unsampled token has, and treating its presence as "already read"
  // would leave the page exactly as empty as it was reported.
  const latest = live.data?.market?.latest;
  const hasReading = !!latest && (latest.mcap != null || latest.liquidity != null);
  const readNow = useReadNow(chain, token, hasReading, !!live.data?.ok,
                             live.reload);

  const [tab, setTab] = useUrlState<string>("tab", "overview", TABS.map((t) => t[0]));
  // Which holders to list. NOTABLE by default: a fish is a size, not a
  // finding, and a table that is mostly dust buries the seven whales.
  const [holderKind, setHolderKind] = useState("notable");
  const holderRows = live.data?.holders?.rows ?? [];
  const notableRows = holderRows.filter((h) => h.notable);
  const shownHolders = holderKind === "all"
    ? holderRows
    : holderKind === "notable"
      ? notableRows
      : holderRows.filter((h) => h.kinds?.includes(holderKind));
  useCrumbName(`/admin/tokens/${chain}/${token}`,
                live.data?.identity?.symbol ? `$${live.data.identity.symbol}` : null);

  return (
    <Body live={live}>
      {(d) => {
        if (!d.ok) return <p className="error">{d.reason ?? "Not found."}</p>;
        const sym = d.identity.symbol;
        const age = d.deployment?.deployed_at
          ? { v: ago(d.deployment.deployed_at), why: "since deployment" }
          : d.identity.first_seen
            ? { v: `${ago(d.identity.first_seen)}+`, why: "since first seen — the token may be older" }
            : null;
        // Part 53: compare the wallets that matter on this token -- its
        // biggest stored holders, else the wallets its alerts named.
        const compareSet = [
          ...(d.holders?.rows ?? []).map((h) => h.owner),
          ...(d.wallets ?? []).map((w) => w.wallet),
        ].filter((w, i, all) => all.indexOf(w) === i).slice(0, 5);
        return (
          <>
            <div className="detail-head">
              <div style={{ minWidth: 0 }}>
                <h1>{sym ? `$${sym}` : short(d.token, 8, 6)}
                  {d.identity.name && <span className="sub">{d.identity.name}</span>}
                </h1>
                <div className="addr">
                  <Chain chain={d.chain} />
                  {age && <Badge tone="muted" title={age.why}>age {age.v}</Badge>}
                  {d.watch ? <Badge tone="ok">watching</Badge>
                    : <Badge tone="muted">{d.watch_reason ?? "not watched"}</Badge>}
                  {d.watch && <Countdown until={d.watch.until} />}
                  <code title="Contract address">{d.token}</code>
                  <Copy value={d.token} label="copy CA" />
                </div>
              </div>
              <div className="detail-actions">
                {d.watch ? (
                  <Action
                    label="Stop watch"
                    danger
                    path="/watches/stop"
                    body={{ mint: d.token, scope: "all", confirm: true }}
                    confirm={`This ends the watch in ${d.watch.rooms ?? "all"} room(s), including rooms you are not in.`}
                    onDone={live.reload}
                  />
                ) : (
                  <WatchButton mint={d.token} onDone={live.reload} />
                )}
                <button disabled={readNow.reading || readNow.cooling > 0}
                        title={readNow.cooling > 0
                          ? `Just read. A press can take a fresh one every ${FORCE_FLOOR_S}s — the indexes rate-limit this bot by IP, and parking one costs the alert path too.`
                          : "Read this token's price, market cap and liquidity now — one call, stored. It does not start a watch."}
                        onClick={() => readNow.read(true)}>
                  {readNow.reading ? "reading…"
                    : readNow.cooling > 0 ? `↻ ${readNow.cooling}s`
                    : "↻ Read now"}
                </button>
                <button onClick={() => {
                  setTab("overview");
                  window.setTimeout(() => document.getElementById("tracking")
                    ?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
                }}>Track</button>
                <Link className="button-link" to={`/admin/alerts?q=${encodeURIComponent(d.token)}&range=all`}>
                  Alerts · {num(d.alert_count)}
                </Link>
                {compareSet.length >= 2 ? (
                  <Link className="button-link"
                        title="Compare the biggest stored holders, or the wallets its alerts named"
                        to={`/admin/compare?w=${compareSet.map((w) => `${d.chain}:${w}`).join(",")}`}>
                    Compare wallets
                  </Link>
                ) : (
                  <button disabled title="Fewer than two wallets are stored for this token">Compare wallets</button>
                )}
                {explorer(d.chain, "token", d.token) && (
                  <a className="button-link" href={explorer(d.chain, "token", d.token)!}
                     target="_blank" rel="noreferrer">Explorer ↗</a>
                )}
                <PinButton entity={{
                  kind: "token",
                  href: `/admin/tokens/${d.chain}/${d.token}`,
                  label: sym ?? short(d.token, 6, 4),
                  sub: d.identity.name ?? undefined,
                  chain: d.chain,
                }} />
              </div>
            </div>

            {/*
              §11: the market caps, never merged into one tile. They are
              different questions — what it is worth now, what it was worth
              when a room started watching, when the bot interrupted one —
              and the answer to each is the reading stored at that moment.
              Nothing here is fetched ON A TIMER: the thirty-second refresh
              reads the store and never a provider, so every figure says
              when it was taken. The exceptions are both a person asking —
              opening a token nothing has sampled, once, and Read now —
              and they STORE what they read, so these tiles keep reading
              the store either way. The sentence this replaces said the
              page never calls a provider, six lines above the button that
              does; the user-facing note was corrected and the one the
              maintainer reads was not, which is how the next person
              decides a GET here may fetch.
            */}
            {/* THE POOL IS GONE, said before the tiles rather than left
                as a subtraction between two of them. Reported against a
                token reading $208.4K at detection and $55.52 now while
                the page called it "not_checked" three times and
                otherwise said nothing.

                NOT "RUG": that is a claim about intent, and a pool
                empties because somebody pulled it, because a migration
                moved it, or because the token died. The measurement is
                what there is. */}
            {d.market?.liquidity_collapse && (
              <div className="gap-note warn" style={{ marginBottom: 14 }}>
                <b>Its liquidity is gone.</b> The pool held{" "}
                <b>{usd(d.market.liquidity_collapse.from)}</b> when the
                launch feed first saw it
                {d.market.liquidity_collapse.from_at
                  ? <> ({ago(d.market.liquidity_collapse.from_at)} ago)</>
                  : null}
                {" "}and <b>{usd(d.market.liquidity_collapse.to)}</b> at the
                last reading — down {d.market.liquidity_collapse.pct}%.
                Nothing can be traded out of what is left. Why it emptied
                is not something RayTrack read, so this says what was
                measured and not who did it.
              </div>
            )}
            <MarketRow market={d.market} watched={!!d.market?.at_watch || !!d.watch}
                       alerted={d.alert_count > 0} detected={!!d.deployment} />
            {/* WHAT THE READ DID, beside the tiles it filled. A button
                whose only feedback is a tile that stays empty reads as a
                broken button, when the truthful answer is usually that
                no index carries this token yet. */}
            {(readNow.reading || readNow.note) && (
              <p className="col-note" style={{ margin: "-6px 0 14px" }}>
                {readNow.reading
                  ? "Reading this token's market now…"
                  : readNow.note}
              </p>
            )}

            {d.missing_signals?.length > 0 && (
              <div className="gap-note">
                On {d.chain} this bot cannot look for:{" "}
                {d.missing_signals.join(", ")}. Their absence below is a
                question nobody asked, not an answer.
              </div>
            )}

            <div className="filters" style={{ padding: "6px 8px" }}>
              <Segmented value={tab} onChange={setTab}
                         options={TABS.map(([k, label]) => [k,
                           // `trade_count`, NOT `trades.length`. The list is
                           // capped at 40 rows, so the tab was printing a
                           // page size as the token's trade count.
                           k === "alerts" ? `${label} · ${num(d.alert_count)}`
                             : k === "trades" ? `${label} · ${num(d.trade_count ?? d.trades?.length ?? 0)}`
                             : k === "deployment" && !d.deployment ? `${label} · none` : label])} />
            </div>

            {tab === "overview" && (
              <>
                <div className="stats">
                  <Stat label="Alerts" value={num(d.alert_count)} big
                        to={`/admin/alerts?q=${encodeURIComponent(d.token)}&range=all`} />
                  <Stat label="Holders"
                        // THE SCAN'S COUNT when `tokens.holder_count` has
                        // none. The Holders tab was reading 459 from the
                        // newest scan while this tile, reading only the
                        // token row, showed a dash on the same screen.
                        value={num(d.identity.holder_count
                                   ?? d.holders?.holder_count ?? null)}
                        // §11: "If holders are unavailable: explain why." The
                        // capability string is lower-case (`holders`); matching
                        // on "HOLDERS" made every chain look incapable.
                        hint={d.identity.holder_count == null
                          ? (d.holders?.holder_count != null
                              ? `from the scan ${d.holders.scanned_at ? ago(d.holders.scanned_at) + " ago" : ""}`
                              : d.capabilities?.includes("holders")
                                ? "no holder count stored — nothing has read it yet"
                                : `holders cannot be read on ${d.chain}`)
                          : undefined} />
                  <Stat label="Age" value={age?.v ?? "—"}
                        hint={age?.why ?? "no deployment or first sighting recorded"} />
                  <Stat label="Tracking"
                        value={(d.tracking ?? []).some((t) => t.live)
                          ? <Badge tone="ok">{(d.tracking ?? []).filter((t) => t.live).length} room(s)</Badge>
                          : <span className="muted">none</span>}
                        hint="recurring checks on this token" />
                  {/* The same correction as the holders tab: `wallets`
                      is a hundred alert appearances, so its length was
                      neither distinct wallets nor a total. */}
                  <Stat label="Wallets on its alerts"
                        value={<Metric value={d.wallets_total ?? null} />}
                        hint="distinct, over every alert this token has had" />
                </div>
                <div className="grid side">
                  <Panel title={d.snapshots_truncated
                                ? "Market cap, newest readings"
                                : "Market cap since sampling began"}
                         note={d.snapshots_truncated
                           ? `${d.note} Showing the most recent ${d.snapshots?.length ?? 0} of ${d.snapshots_total} readings — ALL means all of these, not all of the history.`
                           : d.note}
                         actions={
                           <Segmented value={range} onChange={setRange}
                                      options={RANGES.map(([k]) => [k, k] as [string, string])} />
                         }>
                    {(() => {
                      // Stored snapshots only, cut to the range: no continuous
                      // OHLC is invented between readings, and a marker is
                      // drawn only where a real timestamp exists.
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
                            points={(d.snapshots ?? []).filter((x) => inRange(x.ts)).map((x) => ({
                              x: x.ts, y: x.mcap_usd,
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

                  <Panel title="Recent signals" note="Score when called, result after.">
                    <Body live={hist} empty="No signals recorded.">
                      {(h) => (
                        <Table
                          dense
                          head={["When", "Type", "Score", "Peak"]}
                          onRow={(i) => peek("alert", d.chain, String(h.signals[i].id))}
                          rows={(h.signals ?? []).map((x) => [
                            `${ago(x.triggered_at)} ago`,
                            <Signal kind={x.alert_type} />,
                            x.signal_score != null ? x.signal_score.toFixed(0)
                              : <span className="muted">—</span>,
                            x.peak_roi_pct != null ? pct(x.peak_roi_pct)
                              : <span className="muted">pending</span>,
                          ])}
                        />
                      )}
                    </Body>
                  </Panel>
                </div>
                {d.deployment && (
                  <div className="stats">
                    <Stat label="Launchpad" value={d.deployment.protocol ?? "not attributed"}
                          to={d.deployment.protocol
                            ? `/admin/deployments/launchpads/${d.deployment.protocol}` : undefined} />
                    <Stat label="Deployment signal" value={<Metric value={d.deployment.score} format={(v) => v.toFixed(0)} />} />
                    <Stat label="Tradeability" value={<Tradeable state={d.deployment.tradeability} />} />
                    <Stat label="Risk" value={<RiskCell level={d.deployment.risk_level} flags={d.deployment.risk_flags} />} />
                    <Stat label="Actionability" value={<Actionable mode={d.deployment.actionability} why={d.deployment.actionability_why} />} />
                  </div>
                )}
                <div id="tracking">
                  <TrackingPanel
                    chain={d.chain}
                    token={d.token}
                    symbol={d.identity.symbol}
                    rooms={trackingRooms(d)}
                    onChanged={live.reload}
                  />
                </div>
              </>
            )}

            {tab === "holders" && (
              <>
                <Panel title="Holders"
                       note={d.holders
                         ? `From the ${d.holders.source}, ${ago(d.holders.scanned_at)} ago — concentration moves, so its age matters.`
                         : undefined}>
                  {/* Derived here rather than inline: the filter, the
                      counts on its options and the table all have to
                      agree about what "notable" means. */}
                  {d.holders ? (
                    <>
                      <div className="stats">
                        <Stat label="Holders" value={num(d.holders.holder_count)} />
                        <Stat label="Top holder" value={d.holders.top1_pct != null ? `${d.holders.top1_pct.toFixed(1)}%` : "—"} />
                        <Stat label="Top 5" value={d.holders.top5_pct != null ? `${d.holders.top5_pct.toFixed(1)}%` : "—"}
                              hint="needs five holder shares read" />
                        <Stat label="Top 10" value={d.holders.top10_pct != null ? `${d.holders.top10_pct.toFixed(1)}%` : "—"}
                              hint="needs ten holder shares read" />
                        {/* THE SET, NOT THE PAGE. `wallets` is a hundred
                            rows of alert APPEARANCES, so this counted one
                            wallet four times if four alerts named it, and
                            said exactly 100 for any token past that. It is
                            also a different set from the "observed wallets"
                            panel below -- that one reads every sighting,
                            this one only wallets an alert named -- so both
                            labels now say which. */}
                        <Stat label="Wallets on its alerts"
                              value={<Metric value={d.wallets_total ?? null} />}
                              hint="distinct wallets named on this token's alerts" />
                        <Stat label="Whales" value={num(d.holders.whales)} hint="by the scan's labels" />
                        <Stat label="Fresh" value={num(d.holders.fresh)} />
                        <Stat label="Dormant" value={num(d.holders.dormant)} />
                      </div>
                      {/* NOTABLE ONLY, BY DEFAULT. Asked for in these
                          words: "mainly notable wallets, so keep it to
                          notable wallets from holders. I dont wanna see
                          top 50 or any shit." A fish is a size, not a
                          finding; these four are what a scan actually
                          concludes. The counts above are the whole
                          scan either way, so nothing is hidden -- the
                          list is just no longer mostly dust. */}
                      <Segmented
                        label="Show"
                        value={holderKind}
                        onChange={setHolderKind}
                        options={[
                          ["notable", `Notable · ${num(notableRows.length)}`],
                          ...(d.holders.kinds ?? []).map((k) => [
                            k,
                            `${k[0].toUpperCase()}${k.slice(1)} · ${
                              num(d.holders!.rows.filter(
                                (h) => h.kinds?.includes(k)).length)}`,
                          ] as [string, string]),
                          ["all", `All · ${num(d.holders.rows.length)}`],
                        ]} />
                      <Table
                        head={["Wallet", "Wallet worth", "% supply", "Value", "Labels", "Actions"]}
                        onRow={(i) => peek("wallet", d.chain, shownHolders[i].owner)}
                        empty={holderKind === "notable"
                          ? "No whale, rich, dormant or fresh wallet in this scan — every holder it read was a fish."
                          : "No holder of that kind in this scan."}
                        rows={shownHolders.map((h) => [
                          <WalletLink chain={d.chain} address={h.owner} />,
                          // WORTH LEADS. It is the column somebody is
                          // scanning for, and the header moved without
                          // the cells the first time -- which prints
                          // every number under the wrong heading.
                          usd(h.worth),
                          h.pct != null ? `${h.pct.toFixed(2)}%` : <span className="muted">—</span>,
                          usd(h.usd),
                          (h.labels ?? []).length
                            ? <span className="row-actions" style={{ opacity: 1 }}>
                                {h.labels.map((l) => <Signal key={l} kind={l} />)}</span>
                            : <span className="muted">none</span>,
                          <span className="row-actions">
                            <Link className="button-link" to={`/admin/wallets/${d.chain}/${h.owner}`}>Open</Link>
                            <Copy value={h.owner} />
                            {explorer(d.chain, "addr", h.owner) && (
                              <a href={explorer(d.chain, "addr", h.owner)!} target="_blank"
                                 rel="noreferrer">explorer ↗</a>
                            )}
                          </span>,
                        ])}
                      />
                    </>
                  ) : (
                    <div className="empty-explained">
                      <span className="empty-title">Holders not measured yet</span>
                      <p className="muted">
                        Nothing has scanned this token, so holder shares are <b>not measured</b> —
                        not zero. A <code>/scan</code> in Telegram, or a Discovery run here, stores them.
                      </p>
                      {/* HERE, not on another page. The link sent you
                          to Discovery to paste the address you were
                          already looking at; the scan is the same
                          `run_pipeline` either way, so it may as well
                          run where the empty panel is. It spends
                          provider calls, so it stays a button. */}
                      <p className="row">
                        <ScanHolders chain={d.chain} token={d.token}
                                     onDone={live.reload} />
                        <Link className="button-link"
                              to={`/admin/discovery?chain=${d.chain}&token=${d.token}`}>
                          Open in Discovery
                        </Link>
                      </p>
                    </div>
                  )}
                </Panel>
                <TokenWallets chain={d.chain} token={d.token} />
                <div className="grid two">
                  <ConsensusPanel chain={d.chain} c={d.consensus} />
                  <EarlyCohortsPanel chain={d.chain} e={d.early_cohorts} />
                </div>
              </>
            )}

            {tab === "trades" && (
              <Panel title="Trades"
                     note="What the watcher actually recorded — buys on watched pools and every leg a tracked wallet made. Not a full chain history.">
                <Table
                  head={["When", "Side", "Wallet", "Value", "Price", "Venue", "Tx"]}
                  onRow={(i) => peek("wallet", d.chain, d.trades[i].wallet)}
                  rows={(d.trades ?? []).map((t) => [
                    <span title={stamp(t.ts)}>{ago(t.ts)} ago</span>,
                    <Badge tone={t.side === "buy" ? "ok" : "bad"}>{t.side.toUpperCase()}</Badge>,
                    <WalletLink chain={d.chain} address={t.wallet} />,
                    usd(t.usd),
                    t.price_usd != null ? `$${t.price_usd.toPrecision(3)}` : <DataState state="not_measured" />,
                    t.venue ?? <DataState state="unknown" />,
                    explorer(d.chain, "tx", t.tx_hash)
                      ? <a href={explorer(d.chain, "tx", t.tx_hash)!} target="_blank" rel="noreferrer"
                           className="mono">{short(t.tx_hash, 6, 4)} ↗</a>
                      : <span className="mono">{short(t.tx_hash, 6, 4)}</span>,
                  ])}
                  empty="No trades recorded for this token. Trades are recorded for watched pools and tracked wallets only."
                />
              </Panel>
            )}

            {tab === "alerts" && (
              <>
                <Panel title="Alert timeline"
                       note={d.alerts_truncated
                         ? `The ${num(d.alerts?.length ?? 0)} newest of ${num(d.alert_count)} alerts on this contract. Click one for a quick view with its full reasoning.`
                         : "Every alert on this contract, newest first. Click one for a quick view with its full reasoning."}>
                  <Table
                    head={["When", "Type", "Signal", "Buy sig", "D/F/W", "Entry MC",
                           ...HORIZONS, "Peak"]}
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
                <div className="grid two">
                  <Panel title="Wallets named on alerts"
                         note="What each alert named, in order. The Holders tab has the permanent record across every sighting.">
                    <Table
                      dense
                      head={["Wallet", "Signal", "Bought", "Worth", "When"]}
                      onRow={(i) => peek("wallet", d.chain, d.wallets[i].wallet)}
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
                  <Panel title="Signal quality on this token"
                         note="Rates over MEASURED alerts only. A horizon nobody could read is excluded, not counted as flat.">
                    <Table
                      dense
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
                </div>
              </>
            )}

            {tab === "deployment" && (d.deployment
              ? <DeploymentPanel d={d.deployment} chain={d.chain} token={d.token} />
              : (
                <div className="empty-explained">
                  <span className="empty-title">No deployment record</span>
                  <p className="muted">
                    RayTrack's detector did not see this token launch — it may predate
                    detection, or launch on a venue the feeds do not cover. Nothing is broken;
                    there is simply no launch evidence to show. Deployer, launchpad and
                    deployment signal are therefore <b>not measured</b>.
                  </p>
                  <p><Link className="button-link" to="/admin/deployments?tab=feed">Open Deployment Intel</Link></p>
                </div>
              ))}

            {tab === "risk" && (
              <>
                {d.deployment ? <RiskPanel d={d.deployment} /> : (
                  <Panel title="Risk and tradeability">
                    <p className="muted">
                      This token was never validated, so tradeability, routes, liquidity, LP,
                      mint and freeze authority and concentration are all <b>unknown</b> — not
                      passed. RayTrack never calls a token safe.
                    </p>
                    {d.holders?.top10_pct != null && (
                      <Field label="Top 10 holders (from the last scan)"
                             value={`${d.holders.top10_pct.toFixed(1)}%`} />
                    )}
                  </Panel>
                )}
                {d.contract && (
                  <Panel title="Contract">
                    <Field label="Source verified"
                           value={d.contract.verified == null ? <DataState state="unknown" />
                             : d.contract.verified ? "yes" : "no"} />
                    <Field label="Proxy"
                           value={d.contract.proxy == null ? <DataState state="unknown" />
                             : d.contract.proxy ? "yes" : "no"} />
                    <Field label="Deployer" value={d.contract.deployer
                      ? <WalletLink chain={d.chain} address={d.contract.deployer} /> : "—"} />
                  </Panel>
                )}
                {d.watch && <Missing signals={d.watch.missing_signals} />}
              </>
            )}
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

/**
 * Scan this token's holders, now, from the page that is missing them.
 *
 * The same `/discovery/runs` the Discovery page posts, so it is the one
 * pipeline rather than a second holder reader -- and it is a button
 * because stage 1 of a run reads holders from a provider.
 */
function ScanHolders({ chain, token, onDone }: {
  chain: string; token: string; onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  return (
    <>
      <button disabled={busy} onClick={async () => {
        setBusy(true); setNote(null);
        try {
          await api.post("/discovery/runs", { chain, token });
          onDone();
        } catch (e) {
          // Said out loud: a chain with no wallet history refuses with
          // its reason, and a button that goes quiet is the bug.
          setNote(String(e));
        } finally { setBusy(false); }
      }}>
        {busy ? "scanning holders…" : "Scan holders now"}
      </button>
      {note && <span className="muted small">{note}</span>}
    </>
  );
}

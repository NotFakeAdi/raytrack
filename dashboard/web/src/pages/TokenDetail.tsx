// One token: what it is, why RayTrack watched it, what fired, and what came of it.

import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { LineChart } from "../lib/charts";
import { TrackingPanel, type TrackingState } from "../components/TrackingPanel";
import { TokenWallets } from "../components/TokenWallets";
import SmartMoneyMap from "../components/SmartMoneyMap";
import {
  ConsensusPanel, EarlyCohortsPanel, type Consensus, type EarlyCohorts,
} from "../components/TokenIntelPanels";
import { PinButton } from "../components/Workspace";
import { useVisit } from "../lib/workspace";
import { useLive } from "../lib/refresh";
import { scrollBehavior } from "../lib/motion";
import { usePeek } from "../components/QuickView";
import { useUrlState } from "../lib/urlstate";
import { useCrumbName } from "../components/Breadcrumbs";
import { Segmented } from "../components/Segmented";
import WatchButton from "../components/WatchButton";
import { ENGINE_NOTE } from "../components/WatchKind";
import { EmptyBlock, InsufficientBlock, NoticeBlock, ReadFailedBlock } from "../components/StateBlock";
import { chainWord } from "../components/ChainTabs";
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
function MarketRow({ market, watched, alerted }: {
  market: Detail["market"]; watched: boolean; alerted: boolean;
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
    // A watch with no cap stored at its start is not "never watched": the
    // engine's watches carry no registry seat, and the header says they run.
    ["MC at watch", m?.at_watch, watched,
     watched ? "no cap was stored when the watch started" : "never watched"],
    ["MC at first alert", m?.at_first_alert, alerted, "no alert yet"],
    ["MC at last alert", m?.at_last_alert, alerted, "no alert yet"],
    ["Peak sampled MC", m?.peak_sampled, alerted, "nothing sampled after an alert"],
  ];
  const liqs: [string, Reading | null | undefined, boolean, string][] = [
    ["Current liquidity", m?.latest, true, "no market reading has been stored"],
    ["Liquidity at watch", null, watched,
     "a watch records the cap it started at, not the pool depth"],
    ["Liquidity at alert", m?.at_first_alert, alerted, "no alert yet"],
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
  watch: { symbol: string | null; until: number; rooms: number | null;
           alerts: number; mcap_at_watch: number | null;
           missing_signals: string[]; chats: number[] | null;
           /** `watch_service`'s word: a seat on BNB / Robinhood cannot alert. */
           kind?: "alerting" | "cannot_alert" } | null;
  watch_reason: string | null;
  /** The wallet engine's OPEN watch of this token (`token_watches`), which
   *  `watch` -- the /watch registry's alone -- cannot see. */
  engine_watch?: { reason: string | null; started_at: number | null;
                   expires_at: number | null;
                   /** The server's sentence for what it does (`watch_service.ENGINE_NOTE`). */
                   note?: string } | null;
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
    /** Set when the pool has all but emptied since the oldest reading. The two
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

/** Why the engine opened a watch, in words (`data/universe.WATCH_REASONS`;
 *  the retired radar's reason is still READ). */
const WATCH_WHY: Record<string, string> = {
  TRACKED_WALLET_BUY: "a tracked wallet bought it",
  MANUAL_WATCH: "watched by hand",
  SCAN: "opened by a scan",
  RADAR_DISCOVERY: "opened by the retired radar",
};

const TABS: [string, string][] = [
  ["overview", "Overview"], ["holders", "Holders"], ["trades", "Trades"],
  ["alerts", "Alerts"], ["risk", "Risk"],
];

const RANGES: [string, number | null][] = [
  ["1H", 3600], ["6H", 21600], ["24H", 86400], ["7D", 604800], ["ALL", null],
];

/**
 * Read this token's market once, on request, and store it.
 *
 * Reported as: opening a token nothing had ever sampled showed an empty
 * page — and the only way to get a number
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
    <Body live={live} what="this token">
      {(d) => {
        // A 200 that says ok:false is the server's refusal, in its words.
        if (!d.ok)
          return <ReadFailedBlock what="this token" refusal={d.reason ?? "Not found."}
                                  onRetry={live.reload} />;
        const sym = d.identity.symbol;
        const age = d.identity.first_seen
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
            {/* THE TOKEN, AS ONE HERO CARD (the redesign override,
                2026-10-15): its mark, the 30px symbol and name, then ONE
                line of facts -- chain, monitoring as a pill (the registry's
                watch, else the engine's: the Tokens list reads both, and
                this page said "not being watched" over a token the list
                called watching), age, the contract -- and the actions in
                three weights: the watch decision filled, the reads
                secondary, the links quiet. The full address is the copy's,
                never a line of the header. */}
            <section className="card td-hero">
              <div className="td-hero-id">
                <span className={`tok-mark td-mark chain-${d.chain}`} aria-hidden="true">
                  {(sym || d.token).slice(0, 1).toUpperCase()}
                </span>
                <div className="td-hero-names">
                  <h1>{sym ? `$${sym}` : short(d.token, 8, 6)}
                    {d.identity.name && <span className="sub">{d.identity.name}</span>}
                  </h1>
                  <div className="td-hero-meta">
                    <Chain chain={d.chain} />
                    {d.watch ? (
                      <>
                        {d.watch.kind === "cannot_alert"
                          ? <Badge tone="warn" title={`A live /watch in ${d.watch.rooms ?? "its"} room(s), on a chain nothing sweeps for buys: it tracks price but cannot alert on a wallet.`}>Watching · cannot alert</Badge>
                          : <Badge tone="ok" title={`A live /watch in ${d.watch.rooms ?? "its"} room(s)`}>Watching</Badge>}
                        <span className="td-fact">ends in <Countdown until={d.watch.until} /></span>
                      </>
                    ) : d.engine_watch ? (
                      <>
                        {/* NEUTRAL, and saying what it does: the alerting
                            watch's green "Watching" was drawn here for a
                            watch that never sends a buyer alert. */}
                        <Badge tone="muted" title={`The wallet engine is measuring it: ${WATCH_WHY[d.engine_watch.reason ?? ""] ?? "opened by the engine"}. It is not on the webhook and is never judged, so it sends no buyer alert.`}>
                          {d.engine_watch.note || ENGINE_NOTE}
                        </Badge>
                        <span className="td-fact">
                          {WATCH_WHY[d.engine_watch.reason ?? ""] ?? "opened by the engine"}
                        </span>
                        {d.engine_watch.expires_at
                          ? <span className="td-fact">ends in <Countdown until={d.engine_watch.expires_at} /></span>
                          : null}
                      </>
                    ) : (
                      <span className="chip" title={d.watch_reason ?? "No live watch on this token"}>
                        {d.watch_reason === "the watch has expired" ? "Watch expired" : "Not watching"}
                      </span>
                    )}
                    {age && <span className="td-fact" title={age.why}>age {age.v}</span>}
                    <span className="td-ca">
                      <code title={d.token}>{short(d.token, 6, 6)}</code>
                      <Copy value={d.token} label="Copy CA" />
                    </span>
                  </div>
                </div>
              </div>
              <div className="td-hero-actions">
                <span className="td-links">
                  <Link className="button-link ghost" to={`/admin/alerts?q=${encodeURIComponent(d.token)}&range=all`}>
                    Alerts · {num(d.alert_count)}
                  </Link>
                  {compareSet.length >= 2 ? (
                    <Link className="button-link ghost"
                          title="Compare the biggest stored holders, or the wallets its alerts named"
                          to={`/admin/compare?w=${compareSet.map((w) => `${d.chain}:${w}`).join(",")}`}>
                      Compare wallets
                    </Link>
                  ) : (
                    <button className="ghost" disabled title="Fewer than two wallets are stored for this token">Compare wallets</button>
                  )}
                  {explorer(d.chain, "token", d.token) && (
                    <a className="button-link ghost" href={explorer(d.chain, "token", d.token)!}
                       target="_blank" rel="noreferrer">Explorer ↗</a>
                  )}
                  <PinButton entity={{
                    kind: "token",
                    href: `/admin/tokens/${d.chain}/${d.token}`,
                    label: sym ?? short(d.token, 6, 4),
                    sub: d.identity.name ?? undefined,
                    chain: d.chain,
                  }} />
                </span>
                <span className="td-main-actions">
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
                      ?.scrollIntoView({ behavior: scrollBehavior(), block: "start" }), 50);
                  }}>Track</button>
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
                    <span title={d.engine_watch
                      ? "The engine is already watching it; Watch also opens a room watch that alerts a chat."
                      : undefined}>
                      <WatchButton mint={d.token} onDone={live.reload} />
                    </span>
                  )}
                </span>
              </div>
              {/* WHAT THE READ DID, beside the button that asked. A button
                  whose only feedback is a tile that stays empty reads as a
                  broken button, when the truthful answer is usually that no
                  index carries this token yet. */}
              {(readNow.reading || readNow.note) && (
                <p className="td-hero-note" role="status">
                  {readNow.reading
                    ? "Reading this token's market now…"
                    : readNow.note}
                </p>
              )}
            </section>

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
            {/* The shared state block (one shape for every state a read
                can be in), the measurement in its own words. */}
            {d.market?.liquidity_collapse && (
              <NoticeBlock kind="collapse" tone="bad" icon="alert" title="Its liquidity is gone.">
                The pool held <b>{usd(d.market.liquidity_collapse.from)}</b> when
                the launch feed first saw it
                {d.market.liquidity_collapse.from_at
                  ? <> ({ago(d.market.liquidity_collapse.from_at)} ago)</>
                  : null}
                {" "}and <b>{usd(d.market.liquidity_collapse.to)}</b> at the
                last reading — down {d.market.liquidity_collapse.pct}%.
                Nothing can be traded out of what is left. Why it emptied
                is not something RayTrack read, so this says what was
                measured and not who did it.
              </NoticeBlock>
            )}

            {/* THE CENTREPIECE (the next-level plan, 2026-10-21): who that
                matters is in this token -- good, tracked and dormant
                wallets as a bubble map linked by shared funders, beside
                the list of them, entry -> now and what each still holds.
                Its own read and clock (`services/token_map.py`, cached
                per token on the server), so the page's 30-second detail
                read is untouched. */}
            <SmartMoneyMap chain={d.chain} token={d.token} symbol={sym} />
            {/* NOTHING MEASURED AT ANY MOMENT is ONE state, not six tiles
                each saying NOT MEASURED (the redesign override: "remove
                ... excessive labels"). The finding the tiles carried --
                we were there and read nothing -- is the block's sentence:
                what was checked, and that unknown is not zero. One figure
                anywhere and the tiles come back, every moment in its own. */}
            {[d.market?.latest, d.market?.at_watch, d.market?.at_first_alert,
              d.market?.at_last_alert, d.market?.peak_sampled]
              .some((r) => r && (r.mcap != null || r.liquidity != null))
              ? <MarketRow market={d.market}
                           // The header's fact, both watch records: "never
                           // watched" under a Watching pill was the page
                           // contradicting itself (the rd-tokens QA).
                           watched={!!d.market?.at_watch || !!d.watch || !!d.engine_watch}
                           alerted={d.alert_count > 0} />
              : (
                <EmptyBlock
                  title="No market figure recorded for this token yet"
                  checked={`its stored readings, the bot's own newest reading${d.alert_count > 0
                    ? ` and the cap at ${d.alert_count === 1 ? "its alert" : `each of its ${num(d.alert_count)} alerts`}`
                    : ""}`}
                  why="Unknown, not zero: no index has priced it for RayTrack yet. Read now asks once and stores what it gets." />
              )}

            {d.missing_signals?.length > 0 && (
              <NoticeBlock kind="unsupported" tone="muted" icon="eye"
                           title={`On ${chainWord(d.chain)} this bot cannot look for: ${d.missing_signals.join(", ")}`}>
                Their absence below is a question nobody asked, not an answer.
              </NoticeBlock>
            )}

            <div className="filters" style={{ padding: "6px 8px" }}>
              <Segmented value={tab} onChange={setTab}
                         options={TABS.map(([k, label]) => [k,
                           // `trade_count`, NOT `trades.length`. The list is
                           // capped at 40 rows, so the tab was printing a
                           // page size as the token's trade count.
                           k === "alerts" ? `${label} · ${num(d.alert_count)}`
                             : k === "trades" ? `${label} · ${num(d.trade_count ?? d.trades?.length ?? 0)}`
                             : label])} />
            </div>

            {/* Keyed by the tab ONLY, so the body fades in on a tab change
                and a poll (same tab, new data) never replays it. */}
            <div className="tab-view" key={tab}>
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
                        hint={age?.why ?? "no first sighting recorded"} />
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
                            area grid height={180}
                            xLabel={(x) => new Date(x * 1000).toLocaleDateString(undefined,
                              { month: "short", day: "numeric" })}
                            note={`No market snapshots stored in this range. They are written as alert horizons are measured.`}
                          />
                          {markers.length > 0 && (
                            <p className="chart-key small muted">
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
                    <Body live={hist} what="the recent signals" empty="No signals recorded.">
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
                    <div>
                      {/* Not measured, never zero: the insufficient-evidence
                          block draws no conclusion, then the two ways to
                          measure it. */}
                      <InsufficientBlock title="Holders not measured yet"
                                         missing={["a holder scan of this token"]}
                                         have="no scan has read its holders, so holder shares are not measured — not zero"
                                         need={<>a <code>/scan</code> in Telegram, or a Discovery run here,</>} />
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

            {tab === "risk" && (
              <>
                {/* ROUTE AND AUTHORITY VALIDATION WENT WITH THE DEPLOYMENT
                    PIPELINE. What is left is read from the contract row and
                    the newest holder scan, and none of it is a safety
                    verdict -- RayTrack never calls a token safe. */}
                {d.holders?.top10_pct != null && (
                  <Panel title="Concentration"
                         note="From the newest stored holder scan. Concentration is a measurement, not a verdict.">
                    <Field label="Top 10 holders"
                           value={`${d.holders.top10_pct.toFixed(1)}%`} />
                    <Field label="Scanned" value={`${ago(d.holders.scanned_at)} ago`} />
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
                      ? <WalletLink chain={d.chain} address={d.contract.deployer} />
                      : <DataState state="unknown" />} />
                  </Panel>
                )}
                {!d.contract && d.holders?.top10_pct == null && (
                  <InsufficientBlock title="Nothing has been read about this contract"
                                     missing={["a contract read", "a holder scan"]}
                                     have="verification, proxy status and concentration are all unknown — not passed" />
                )}
                {d.watch && <Missing signals={d.watch.missing_signals} />}
              </>
            )}
            </div>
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

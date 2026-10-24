// WALLET ALERTS: the judges' buys on watched tokens, and what came after.
//
// Track A of the owner's UX brief (2026-10-14): "the interface too often
// exposes raw backend information without explaining it". Each alert reads
// WHAT happened, WHO and WHICH TOKEN, WHY IT MATTERS and where it was
// DELIVERED. A wallet alert is stored only once Telegram accepted it, so
// every row names the room it reached; a refused card leaves no row, and
// the page says so rather than listing a "0 failed".
//
// THE REDESIGN (owner, 2026-10-15, the SIEM reference 171.jpg): the page
// opens on the OUTCOME as four big tiles -- every alert in the window, then
// how many went up, went down or are not measured at the horizon on screen,
// the colour carrying the result -- each a filter whose number is what
// pressing it lists (`/alerts` `tiles`). Filters are labelled fields. The
// alerts are cards in the main column; beside them, the type distribution
// (also a filter), the alerts per day and how each signal did.

import { Link } from "react-router-dom";
import { StackedBars } from "../lib/charts";
import { SavedViews } from "../components/Workspace";
import { useLive } from "../lib/refresh";
import {
  Body, Freshly, Panel, Sample, Signal, StaleNote, Tabs,
  ago, pct, stamp, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";
import ChainTabs, { useChainSupport } from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import Pager from "../components/Pager";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import {
  Breakdown, DeliveryCell, EventList, GoodWord, StatusTiles, WhatTag, WhoCell, alertWhat,
  type Category, type Delivery, type Slot, type Tile, type TileGroup,
} from "../components/EventFeed";

const HORIZONS = ["5m", "15m", "30m", "1h", "6h", "24h"] as const;
type H = (typeof HORIZONS)[number];

interface Alert {
  id: number; chain: string; token: string; symbol: string | null;
  alert_type: string; triggered_at: number; trigger_mcap: number | null;
  wallets_involved: number; dormant_count: number; freshie_count: number;
  whale_count: number; peak_roi_pct: number | null;
  max_drawdown_pct: number | null;
  performance: Record<string, number | null>;
  intel: { signal_score: number | null; buy_significance: number | null;
           signal_band: string | null } | null;
  /** The largest buyer named on the alert, and its Good-roster word. */
  lead_wallet: { wallet: string; buy_usd: number | null; labels: string[];
                 roster?: { label: string; under_rule: boolean } | null } | null;
  /** Where it went (`query_service.alert_delivery`). */
  delivery?: Delivery;
}
interface Sig {
  signal: string; samples: number; meaningful: boolean; median_roi: number;
  avg_roi: number; positive_rate: number; x2_rate: number; x5_rate: number;
  x10_rate: number; best: number; worst: number;
}
/** The tiles' counts (`query_service._alert_tiles`): the types inside the
 *  window and outcome filter, the outcomes inside the window and type. */
interface Tiles {
  types: Record<string, number>; types_total: number;
  outcomes: { positive: number; negative: number; unmeasured: number };
  outcomes_total: number; horizon: string | null;
}

const FILTER_KEYS = ["chain", "type", "outcome", "range", "q"] as const;
/** Part 9: Recent alerts' columns, in the event order (Track A). What
 *  happened and who are the row and cannot be hidden. The outcome and its
 *  peak are ONE trailing figure now that the rows are the event list (the
 *  review: a seven-column table at 375 hid why and delivery behind "scroll
 *  for 5 more columns"); a new table id, so an old choice cannot hide it. */
const ALERT_COLS: { key: string; label: string; slot: Slot }[] = [
  { key: "when", label: "When", slot: "when" },
  { key: "what", label: "What happened", slot: "what" },
  { key: "who", label: "Wallet · token", slot: "who" },
  { key: "why", label: "Why it matters", slot: "why" },
  { key: "delivery", label: "Delivery", slot: "deliv" },
  { key: "outcome", label: "Outcome · peak", slot: "aux" },
];
const ALL_ON = () => true;
const ROW_LOCKED = (c: { key: string }) => c.key === "what" || c.key === "who";
const PAGE = 80;
// Buy, sell and DCA cards ARE written -- by tracked wallets, into their own
// ledger (`tracked_alerts`), which this page does not read. They were three
// greyed chips saying "not written"; the owner, holding a tracked BUY card,
// read that as "it is not on the dashboard". Now a link to where they are.
const TRACKED_HREF = "/admin/tracked-alerts";
/** Part 23's time ranges, as hours. "all" sends no bound. */
const RANGES: [string, number | null][] = [
  ["1h", 1], ["6h", 6], ["24h", 24], ["7d", 168], ["30d", 720], ["all", null],
];
/** The Period field's words for each range (172.jpg's labelled fields). */
const RANGE_WORDS: Record<string, string> = {
  "1h": "Last hour", "6h": "Last 6 hours", "24h": "Last 24 hours",
  "7d": "Last 7 days", "30d": "Last 30 days", all: "All time",
};

/** Alerts per day: the window, and its series -- ONE colour, ONE meaning
 *  (the 2026-10-15 visual QA, D6). The combinations share the dormant hue,
 *  so they are the dormant series; a type with no hue of its own (a KOL, a
 *  bot) is Other.
 *  THE WINDOW FOLLOWS THE TIME FILTER, in days, and the title says it (D27):
 *  a fixed 21 days read "over the last 21 days" under a Time filter saying
 *  30D. Under a day there is no "per day" to draw, so a week; All is the
 *  last 90 days, said so. */
const seriesDays = (hours: number | null | undefined): number =>
  hours == null ? 90 : Math.max(7, Math.round(hours / 24));
const DAY = 86400;
const SERIES: [string, string][] = [
  // The words say the grouping: the type card counts "Fresh" WITH the
  // dormant + fresh combination, and this series without it.
  ["dormant", "Dormant (any)"], ["fresh", "Fresh, not dormant"],
  ["whale", "Whale, not dormant"], ["smart_money", "Smart money"],
  ["other", "Other (KOL, bot …)"],
];
const seriesOf = (kind: string): string =>
  kind.includes("dormant") ? "dormant"
    : kind === "fresh" || kind === "whale" || kind === "smart_money" ? kind : "other";

/** The types, in the card's order: the filter value, its label and its
 *  hue. The combinations show only when the store holds one. */
const TYPE_TILES: [string, string, Category, boolean][] = [
  ["dormant", "Dormant", "dormant", false], ["fresh", "Fresh", "fresh", false],
  ["whale", "Whale", "whale", false], ["dormant_whale", "Dormant + Whale", "dormant", true],
  ["dormant_fresh", "Dormant + Fresh", "dormant", true],
  ["smart_money", "Smart money", "smart", true],
];

function WhyCell({ a }: { a: Alert }) {
  const bits: React.ReactNode[] = [];
  const lw = a.lead_wallet;
  if (lw?.buy_usd != null) bits.push(<b key="b">{usd(lw.buy_usd)} buy</b>);
  if (a.trigger_mcap != null) bits.push(<span key="m">at {usd(a.trigger_mcap)} MC</span>);
  if (a.intel?.signal_score != null)
    bits.push(
      <span key="s" title={a.intel.buy_significance != null
        ? `buy significance ${a.intel.buy_significance.toFixed(0)}` : undefined}>
        signal {a.intel.signal_score.toFixed(0)}
      </span>);
  if (lw?.roster) bits.push(<GoodWord key="r" roster={lw.roster} />);
  return (
    <span className="ev-why">
      <span className="ev-why-line">
        {bits.length ? bits.map((b, i) => <span key={i}>{i ? " · " : ""}{b}</span>)
          : <span className="muted">—</span>}
      </span>
    </span>
  );
}

/** How each signal did, one tile per signal (the side column's width): the
 *  sample, then the median and how often it was up, then how often it
 *  reached 2x / 5x / 10x, then the range -- every figure the seven-column
 *  table had, read down instead of across. */
function SignalTiles({ rows }: { rows: Sig[] }) {
  return (
    <ul className="sig-list">
      {rows.map((r) => (
        <li key={r.signal} className="sig-tile">
          <div className="sig-top">
            <Signal kind={r.signal} />
            <span className="sig-n">Sample <Sample n={r.samples} meaningful={r.meaningful} /></span>
          </div>
          <div className="sig-figs">
            <span><em>Median</em><b className={r.median_roi >= 0 ? "ok" : "bad"}>{pct(r.median_roi)}</b></span>
            <span><em>Positive</em><b>{r.positive_rate.toFixed(0)}%</b></span>
            <span><em>Average</em><b>{pct(r.avg_roi)}</b></span>
          </div>
          <div className="sig-line">
            Reached 2x · 5x · 10x{" "}
            <b>{`${r.x2_rate.toFixed(0)}% · ${r.x5_rate.toFixed(0)}% · ${r.x10_rate.toFixed(0)}%`}</b>
          </div>
          <div className="sig-line">Best · worst <b>{`${pct(r.best)} · ${pct(r.worst)}`}</b></div>
        </li>
      ))}
    </ul>
  );
}

export default function Alerts() {
  const [, peek] = usePeek();
  // HORIZON IS IN `KEEPS_PAGE`, AND ON THIS PAGE IT IS A FILTER. Keeping
  // the page is right where the horizon only changes what each row
  // SHOWS -- which is what that set was written for. Here the query
  // above sends it with `outcome`, so changing it changes the row SET,
  // and holding `offset` asked the new set for row 101 of a list that
  // may have twelve. `clears` is the escape hatch `useUrlState` already
  // has for a pager it cannot recognise; `offset` is this page's, so it
  // is named explicitly rather than taken off `KEEPS_PAGE` for every
  // other page that legitimately keeps it.
  const [horizon, setHorizon] = useUrlState<H>("horizon", "24h", HORIZONS,
                                               ["offset"]);
  const [chain] = useUrlState<string>("chain", "");
  const [kind, setKind] = useUrlState<string>("type", "");
  const [outcome, setOutcome] = useUrlState<string>("outcome", "");
  const [range, setRange] = useUrlState<string>("range", "30d",
                                                 RANGES.map(([k]) => k));
  // A token CA, from a quick view's "Alerts" action or typed here.
  const [tokenQ] = useUrlState<string>("q", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const alertCols = useColumnChoice("alerts-recent-v3", ALERT_COLS, ALL_ON, ROW_LOCKED);
  const hidden = ALERT_COLS.filter((c) => !alertCols.visible.includes(c)).map((c) => c.slot);

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (chain) q.set("chain", chain);
  if (kind) q.set("kind", kind);
  // THE HORIZON TRAVELS WITH THE OUTCOME FILTER, so "Positive" means
  // positive in the column on screen. It used to mean "the PEAK was
  // positive", which is a different question and a different set of
  // rows -- an alert down 71% at 24h could still have a positive peak.
  // And it is sent without one too (Track A): the outcome tiles count at
  // the horizon the Outcome column shows.
  if (outcome) q.set("outcome", outcome);
  q.set("horizon", horizon);
  const hours = RANGES.find(([k]) => k === range)?.[1];
  if (hours) q.set("hours", String(hours));
  if (tokenQ.trim()) q.set("token", tokenQ.trim());
  if (offset) q.set("offset", String(offset));

  // No `isEmpty`: the list says WHICH empty it is -- filters that match
  // nothing, a quiet window, or a store with no wallet alert at all (the
  // review: an empty store read "No alert matches these filters").
  const alerts = useLive<{ alerts: Alert[]; total: number | null;
                           /** Which horizons are actually measured. Four of
                            *  the six this page offers are not scheduled --
                            *  a budget cut made when every alert cost six
                            *  passive market reads -- so their tabs, and
                            *  every outcome filter under them, could only
                            *  ever return nothing. */
                           scheduled_horizons?: string[];
                           tiles?: Tiles | null }>(`/alerts?${q}`, { interval: 20 });
  // BOTH CARRY THE CHAIN. The tab narrowed the table and the KPIs and
  // left these two panels describing every chain, on the same page, under
  // headings that say nothing about it.
  //
  // `isEmpty` on both: without it `Body` never reached its empty state, so
  // the panels' own sentences ("No alert has been measured at this
  // horizon.") could never render and Signal performance drew Table's
  // generic "Nothing recorded yet." (the adopt review, 2026-10-15). Their
  // controls (the horizon tabs) sit outside `Body`, so an empty answer
  // hides nothing a reader needs to change it.
  const signals = useLive<{ signals: Sig[]; note: string }>(
    `/signals?horizon=${horizon}${chain ? `&chain=${chain}` : ""}`,
    { interval: 120, isEmpty: (d) => !(d as { signals?: unknown[] }).signals?.length });
  const days = seriesDays(hours);
  const series = useLive<{ series: { day: number; kind: string; n: number }[] }>(
    `/alerts/series?days=${days}${chain ? `&chain=${chain}` : ""}`,
    { interval: 300, isEmpty: (d) => !(d as { series?: unknown[] }).series?.length });
  // The chain in words ("BNB Chain"), never its key ("on bnb"; D27): the
  // registry's name, from the read the chain strip already makes.
  const chainRow = useChainSupport().shown.find((c) => c.key === chain);
  const onChain = chain ? ` on ${chainRow?.name ?? chain.toUpperCase()}` : "";

  const t = alerts.data?.tiles;
  const filtered = !!(chain || kind || outcome || tokenQ.trim());
  const scheduled = alerts.data?.scheduled_horizons;
  const unscheduled = !!scheduled && !scheduled.includes(horizon);
  // THE HORIZONS ON OFFER ARE THE ONES SAMPLED (the 2026-10-15 visual QA,
  // D5). Four of the six chips were permanently disabled ("only 1h and 24h
  // are scheduled") -- controls that can never fire -- while Signal
  // performance offered all six enabled, so the page's two pickers
  // disagreed. Both now offer the server's set; a horizon the URL carries
  // (an old link) stays, lit, so its empty columns are explained by the
  // note under them. Before the first answer only the one in force.
  const offered: H[] = HORIZONS.filter((h) =>
    h === horizon || (!!scheduled && scheduled.includes(h)));
  // THE PAGER COUNTS ROWS THAT WERE READ (D1). Before the list answered,
  // and after its read failed, `total ?? null` handed the pager "could not
  // count", which it draws as "1–80 of more" with Next enabled: rows that
  // were never read, and a page 2 of nothing, over the skeleton or the
  // failure block. No answer, no pager.
  const list = alerts.data && (alerts.data as { ok?: boolean }).ok !== false ? alerts.data : null;
  const pager = list ? (
    <Pager offset={offset} limit={PAGE} total={list.total ?? null} onOffset={setOffset} />
  ) : null;
  // ...and it is at the END of a long list too (D10): eighty rows run
  // thousands of pixels, and page 2 was back at the top.
  const morePages = !!list && (offset > 0 || (list.total != null
    ? list.total > PAGE : list.alerts.length >= PAGE));
  const typeTiles: Tile[] = TYPE_TILES
    .filter(([k, , , rare]) => !rare || k === kind || (t?.types[k] ?? 0) > 0)
    .map(([k, label, tone]) => ({ key: k, label, n: t?.types[k], tone }));
  const outcomeTiles: Tile[] = [
    { key: "", label: "All alerts", n: t?.outcomes_total, tone: "accent", icon: "all",
      basis: range === "all" ? "Every stored wallet alert" : `In the ${RANGE_WORDS[range]?.toLowerCase() ?? range}` },
    { key: "positive", label: "Positive", n: t?.outcomes.positive, tone: "ok", icon: "up",
      hint: `Up at ${horizon} from the alert`,
      disabled: unscheduled ? `nothing is measured at ${horizon}` : undefined },
    { key: "negative", label: "Negative", n: t?.outcomes.negative, tone: "bad", icon: "down",
      hint: `Flat or down at ${horizon}`,
      disabled: unscheduled ? `nothing is measured at ${horizon}` : undefined },
    { key: "unmeasured", label: "Unmeasured", n: t?.outcomes.unmeasured, tone: "muted", icon: "dash",
      hint: "Not a loss: no reading at this horizon yet" },
  ];
  // The two groups the old strip drew, each now its own shape: the OUTCOME
  // is the status row, the TYPE the distribution card beside the list.
  // The types OVERLAP, and the card says so (the 2026-10-15 visual QA,
  // D18): tiles summing to 57 beside "All alerts 41" read as a miscount. A
  // category counts every alert whose wallets carry it
  // (`query_service._kind_sql`); a type with no row is in All.
  const typeGroup: TileGroup = { label: "What happened", value: kind, onPick: setKind, tiles: typeTiles,
    note: "An alert can be several types at once (a dormant whale counts under Dormant, Whale and Dormant + Whale), so the rows overlap and add up to more than All alerts. A type with no row of its own (a KOL, a bot) is always in All alerts.",
    total: t?.types_total };
  const outcomeGroup: TileGroup = { label: `Outcome at ${horizon}`, value: outcome, onPick: setOutcome,
    tiles: outcomeTiles, total: t?.outcomes_total,
    note: `Each alert's token move at ${horizon}, the horizon picked under Outcome at. Unmeasured is not a loss: nothing has been sampled there yet.` };

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the registry's one
          line of purpose, what kinds of buys these are one hover away, the
          ONE live pill for the alerts read, and the way to the tracked
          wallets' own cards as its action. */}
      <PageHeader
        note="Dormant, fresh and whale buys the judges flagged on watched tokens, and what the token did next. A tracked wallet's own cards are on Tracked."
        meta={<Freshly state={alerts.state} updatedAt={alerts.updatedAt}
                       error={alerts.error} cause={alerts.cause} />}
        actions={
          <Link className="button-link" to={TRACKED_HREF}
                title="Tracked wallets' cards: buys, adds, sells, take profit, exits, transfers, multiples">
            {/* Says whose cards and where (D27): "Buy · Sell · DCA →
                Tracked" read as a code. */}
            Tracked wallets' buys &amp; sells →
          </Link>
        }
      />
      {/* A refresh that failed says so above what it kept. */}
      <StaleNote reads={[{ what: "the wallet alerts", ...alerts }]} />

      <StatusTiles {...outcomeGroup} />

      {/* Labelled fields (172.jpg): the word above its control. */}
      <div className="filters feed-filters">
        <div className="lfields">
          <div className="lfield"><span>Chain</span><ChainTabs /></div>
          <label className="lfield">
            <span>Period</span>
            <select value={range} onChange={(e) => setRange(e.target.value)}>
              {RANGES.map(([k]) => <option key={k} value={k}>{RANGE_WORDS[k]}</option>)}
            </select>
          </label>
          <label className="lfield">
            <span>Type</span>
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">All types</option>
              {typeTiles.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
            </select>
          </label>
          {/* Only the horizons that are sampled (`offered`). The set
              comes from the server because it is a budget decision that
              can change, and a copy here would drift from it. */}
          <label className="lfield">
            <span>Outcome at</span>
            <select value={horizon} onChange={(e) => setHorizon(e.target.value as H)}>
              {offered.map((h) => <option key={h} value={h}>{h} after the alert</option>)}
            </select>
          </label>
          {/* A chip only for the token (from a quick view: nothing else on
              screen says it); the fields and tiles show their own (D16). */}
          <ClearFilters keys={FILTER_KEYS} shown={["chain", "type", "outcome", "range"]}
                        labels={{ q: "token" }} />
        </div>
      </div>

      {/* THE LEAD ROW (owner, 2026-10-24, the SIEM / Option Tracker
          references: a page leads with its chart). Alerts over time, full
          width beside the type distribution -- which is also the Type
          filter. It sat under "By type" in the side column, below the
          fold. */}
      <div className="page-grid with-side">
        <div>
          <Panel title="Alerts over time" note={`Every wallet alert per day over the last ${days} days, by type.`}>
            <Body live={series} what="the alerts per day" empty="No alerts in this window."
                  checked={`every stored wallet alert over the last ${days} days${onChain}`}>
              {(s) => {
                // Every day of the window is a column: a day with no alert
                // is a count of none (the store was read), so one day of
                // data is one bar at the end -- it was a full-width block of
                // colour labelled "10/14/2026 … 10/14/2026".
                const today = Math.floor(Date.now() / 1000 / DAY) * DAY;
                const rows = s.series ?? [];
                const first = Math.min(today - (days - 1) * DAY, ...rows.map((r) => r.day));
                const byDay = new Map<number, Record<string, number>>();
                for (let d = first; d <= today; d += DAY) byDay.set(d, {});
                for (const r of rows) {
                  const v = byDay.get(r.day) ?? {};
                  const g = seriesOf(r.kind);
                  v[g] = (v[g] ?? 0) + r.n;
                  byDay.set(r.day, v);
                }
                const keys = SERIES.map(([k]) => k)
                  .filter((k) => rows.some((r) => seriesOf(r.kind) === k));
                return (
                  <StackedBars
                    height={190}
                    buckets={[...byDay.entries()].sort((a, b) => a[0] - b[0])
                      .map(([x, values]) => ({ x, values }))}
                    keys={keys}
                    legend={Object.fromEntries(SERIES)}
                    peak={(n) => `Busiest day: ${n} alert${n === 1 ? "" : "s"}`}
                    label={(x) => new Date(x * 1000).toLocaleDateString(undefined,
                      { timeZone: "UTC", month: "short", day: "numeric" })}
                  />
                );
              }}
            </Body>
          </Panel>
        </div>
        <aside className="feed-side">
          <Breakdown title="By type" {...typeGroup}
                     foot={t ? `Over ${t.types_total.toLocaleString()} alert${t.types_total === 1 ? "" : "s"} in this window; one alert can count under several types.` : undefined} />
        </aside>
      </div>

      <div className="page-grid with-side">
        <div>
          {/* No live pill here: the page head's is the one for this read
              (the review: two "live -- updated" pills for one request). */}
          <Panel title="Recent alerts"
                 note="A wallet alert is stored only once Telegram accepted it, so every row names the room it reached; a card Telegram refused leaves no row. Click a row for a quick view."
                 actions={<>
                   {pager}
                   <ColumnChooser choice={alertCols} />
                   <SavedViews page="alerts" />
                 </>}>
            <Body live={alerts} what="the wallet alerts">
              {(d) => d.alerts.length ? (
                // The event order (Track A): when, what, who and which
                // token, why it matters, where it went, and the outcome at
                // the horizon picked above with its peak (every horizon is
                // on the alert's own page). One card per alert.
                <EventList
                  label="Wallet alerts"
                  aux="figure"
                  auxHead={`Outcome ${horizon}`}
                  hide={hidden}
                  rows={d.alerts.map((a) => {
                    const v = a.performance?.[horizon];
                    // The type's word and hue from the ONE table (D4): a KOL
                    // alert was a grey "kol" chip, the only unworded type.
                    const [word, tone] = alertWhat(a.alert_type);
                    return {
                      key: a.id,
                      onOpen: () => peek("alert", a.chain, String(a.id)),
                      when: <span className="ev-when" title={stamp(a.triggered_at)}>{ago(a.triggered_at)} ago</span>,
                      what: <WhatTag label={word} tone={tone}
                                     title={`dormant ${a.dormant_count} · fresh ${a.freshie_count} · whale ${a.whale_count}`} />,
                      who: <WhoCell chain={a.chain} wallet={a.lead_wallet?.wallet} token={a.token}
                                    symbol={a.symbol} from={`alert:${a.id}`}
                                    more={a.wallets_involved > 1
                                      ? <span className="muted small">+{a.wallets_involved - 1}</span> : null} />,
                      why: <WhyCell a={a} />,
                      delivery: <DeliveryCell d={a.delivery} />,
                      aux: (
                        // The result as the card's figure, its horizon and
                        // peak on the quiet line under it.
                        <span className="ev-out">
                          {v == null
                            ? <span className="ev-out-v muted" title={unscheduled ? "this horizon is not scheduled" : "no reading at this horizon yet"}>Not measured</span>
                            : <b className={`ev-out-v ${v >= 0 ? "ok" : "bad"}`}>{pct(v)}</b>}
                          <span className="ev-out-at">
                            <span className="ev-out-h">at {horizon} · </span>
                            {a.peak_roi_pct != null ? `peak ${pct(a.peak_roi_pct)}` : "peak pending"}
                          </span>
                        </span>
                      ),
                    };
                  })}
                />
              ) : (
                // The shared empty block (the 2026-10-14 UX brief): the
                // conclusion, what was looked at, why, one way to widen it.
                <EmptyBlock
                  title={filtered ? "No alert matches these filters."
                    : range === "all" ? "No wallet alert recorded yet."
                    : `No wallet alert in the last ${range}.`}
                  checked={`every stored wallet alert${range === "all" ? "" : ` in the last ${range}`}${filtered ? ", with the filters above" : ""}`}
                  // WHAT WAS READ, AND NO REASSURANCE. "A quiet watchlist,
                  // not a failure" claimed what this read cannot know: it
                  // holds only cards Telegram ACCEPTED, so a buy the
                  // judges passed over, or a card refused on send, leaves
                  // no row here (owner, 2026-10-21: "it feels like the
                  // watchlist is rigged").
                  why={filtered ? "The alerts were read; clear a filter above to widen the list."
                    : range === "all"
                      ? "An alert is stored when a judge flags a dormant, fresh or whale buy on a watched token and Telegram accepts the card."
                      : `No watch card was delivered in the last ${range}. This list holds the cards Telegram accepted; buys the judges passed over are not recorded here, so it cannot say whether the watched tokens saw a buyer.`}
                  action={!filtered && range !== "all"
                    ? <button className="ghost tiny" onClick={() => setRange("all")}>Show all time</button>
                    : undefined}
                  at={alerts.updatedAt} />
              )}
            </Body>
            {morePages && <div className="table-foot ev-foot">{pager}</div>}
          </Panel>
        </div>

        {/* How each signal did, beside the list it measures. Stacked under
            the list when the content column is narrow (a container query). */}
        <aside className="feed-side">
          {/* Seven readings per signal, read DOWN a tile instead of across a
              table: the multiples one reading ("how often it went 2x / 5x /
              10x"), best and worst one range. The side column holds it at
              every width; the ten-column table was clipped mid-glyph in a
              half-width panel (D7). */}
          <Panel title="Signal performance" note={signals.data?.note}>
            <Tabs value={horizon} onChange={setHorizon} options={offered} />
            <Body live={signals} what="the signal performance"
                  empty="No alert has been measured at this horizon."
                  checked={`every alert's reading at ${horizon}${onChain}`}
                  why={unscheduled && scheduled
                    ? `Nothing is sampled at ${horizon}: only ${scheduled.join(" and ")} are scheduled.`
                    : "An alert is measured once its horizon has passed."}>
              {(s) => <SignalTiles rows={s.signals ?? []} />}
            </Body>
          </Panel>
        </aside>
      </div>
    </>
  );
}

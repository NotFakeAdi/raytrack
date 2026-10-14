// WALLET ALERTS: the judges' buys on watched tokens, and what came after.
//
// Track A of the owner's UX brief (2026-10-14): "the interface too often
// exposes raw backend information without explaining it". The page leads
// with a summary strip (the SIEM reference's severity tiles) -- what
// happened by type, and the outcome at the chosen horizon -- every tile a
// filter whose number is what pressing it lists (`/alerts` `tiles`). Each
// row then reads WHAT happened, WHO and WHICH TOKEN, WHY IT MATTERS and
// where it was DELIVERED. A wallet alert is stored only once Telegram
// accepted it, so every row names the room it reached; a refused card
// leaves no row, and the page says so rather than listing a "0 failed".

import { Link } from "react-router-dom";
import { StackedBars } from "../lib/charts";
import { SavedViews } from "../components/Workspace";
import { useLive } from "../lib/refresh";
import {
  Body, Freshly, Panel, Sample, Signal, StaleNote, Table, Tabs,
  ago, pct, stamp, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import Pager from "../components/Pager";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { Segmented } from "../components/Segmented";
import {
  DeliveryCell, EventList, FeedTiles, GoodWord, WhatTag, WhoCell,
  type Category, type Delivery, type Slot, type Tile, type Tone,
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
/** The strip's counts (`query_service._alert_tiles`): the types inside the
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

/** WHAT happened, by the judge's type: a word in its category's hue. The
 *  combinations are their own types (`data.record.alert_type`). */
const TYPE_WORD: Record<string, [string, Category | Tone]> = {
  whale: ["Whale bought", "whale"],
  dormant: ["Dormant wallet woke", "dormant"],
  fresh: ["Fresh wallet bought", "fresh"],
  dormant_whale: ["Dormant whale woke", "dormant"],
  dormant_fresh: ["Dormant fresh wallet", "dormant"],
  smart_money: ["Smart money bought", "smart"],
};
/** The type tiles, in the strip's order: the filter value, its label and
 *  its hue. The combinations show only when the store holds one. */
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
  const series = useLive<{ series: { day: number; kind: string; n: number }[] }>(
    `/alerts/series?days=21${chain ? `&chain=${chain}` : ""}`,
    { interval: 300, isEmpty: (d) => !(d as { series?: unknown[] }).series?.length });

  const t = alerts.data?.tiles;
  const filtered = !!(chain || kind || outcome || tokenQ.trim());
  const scheduled = alerts.data?.scheduled_horizons;
  const unscheduled = !!scheduled && !scheduled.includes(horizon);
  const typeTiles: Tile[] = [
    { key: "", label: "All alerts", n: t?.types_total, tone: "accent" },
    ...TYPE_TILES
      .filter(([k, , , rare]) => !rare || k === kind || (t?.types[k] ?? 0) > 0)
      .map(([k, label, tone]) => ({ key: k, label, n: t?.types[k], tone })),
  ];
  const outcomeTiles: Tile[] = [
    { key: "positive", label: "Positive", n: t?.outcomes.positive, tone: "ok",
      hint: `Up at ${horizon} from the alert`,
      disabled: unscheduled ? `nothing is measured at ${horizon}` : undefined },
    { key: "negative", label: "Negative", n: t?.outcomes.negative, tone: "bad",
      hint: `Flat or down at ${horizon}`,
      disabled: unscheduled ? `nothing is measured at ${horizon}` : undefined },
    { key: "unmeasured", label: "Unmeasured", n: t?.outcomes.unmeasured, tone: "muted",
      hint: "Not a loss: no reading at this horizon yet" },
  ];

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the registry's one
          line of purpose, what kinds of buys these are one hover away, and
          the ONE live pill for the alerts read. */}
      <PageHeader
        note="Dormant, fresh and whale buys the judges flagged on watched tokens, and what the token did next. A tracked wallet's own cards are on Tracked."
        meta={<Freshly state={alerts.state} updatedAt={alerts.updatedAt}
                       error={alerts.error} cause={alerts.cause} />}
      />
      {/* A refresh that failed says so above what it kept. */}
      <StaleNote reads={[{ what: "the wallet alerts", ...alerts }]} />

      <FeedTiles groups={[
        { label: "What happened", value: kind, onPick: setKind, tiles: typeTiles },
        { label: `Outcome at ${horizon}`, value: outcome, onPick: setOutcome, tiles: outcomeTiles,
          note: "Each alert's token move at the horizon picked on the table. Unmeasured is not a loss: nothing has been sampled there yet." },
      ]} />

      <div className="filters">
        <div className="filter-row">
          <ChainTabs />
          <Segmented label="Time" value={range} onChange={setRange}
                     options={RANGES.map(([k]) => [k, k.toUpperCase()] as [string, string])} />
          <ClearFilters keys={FILTER_KEYS} labels={{ q: "token" }} />
          <span className="spacer" />
          <Link className="tracked-link" to={TRACKED_HREF}
                title="Tracked wallets' cards: buys, adds, sells, take profit, exits, transfers, multiples">
            Buy · Sell · DCA → Tracked
          </Link>
          <ColumnChooser choice={alertCols} />
          <SavedViews page="alerts" />
        </div>
      </div>

      {/* No live pill here: the page head's is the one for this read (the
          review: two "live -- updated" pills for one request). */}
      <Panel title="Recent alerts"
             note="A wallet alert is stored only once Telegram accepted it, so every row names the room it reached; a card Telegram refused leaves no row. Click a row for a quick view."
             actions={<>
               {/* The unscheduled horizons are DISABLED, with the reason
                   on them, rather than offered and empty. The set comes
                   from the server because it is a budget decision that can
                   change, and a copy here would drift from it. */}
               <Segmented label="Outcome at" value={horizon}
                          onChange={(v) => setHorizon(v as H)}
                          options={HORIZONS.map((h) => [
                            h, h,
                            (alerts.data?.scheduled_horizons
                             && !alerts.data.scheduled_horizons.includes(h))
                              ? "nothing is measured at this horizon — only "
                                + alerts.data.scheduled_horizons.join(" and ")
                                + " are scheduled"
                              : undefined,
                          ] as [string, string, string | undefined])} />
               <Pager offset={offset} limit={PAGE}
                      total={alerts.data?.total ?? null} onOffset={setOffset} />
             </>}>
        <Body live={alerts} what="the wallet alerts">
          {(d) => d.alerts.length ? (
            // The event order (Track A): when, what, who and which token,
            // why it matters, where it went, and the outcome at the horizon
            // picked above with its peak (every horizon is on the alert's
            // own page). One line per alert at width, one card on a phone.
            <EventList
              label="Wallet alerts"
              aux="figure"
              auxHead={`Outcome ${horizon}`}
              hide={hidden}
              rows={d.alerts.map((a) => {
                const v = a.performance?.[horizon];
                const [word, tone] = TYPE_WORD[a.alert_type] ?? [a.alert_type.replace(/_/g, " "), "muted"];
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
                    <span className="ev-out">
                      {v == null
                        ? <span className="muted" title={unscheduled ? "this horizon is not scheduled" : "no reading at this horizon yet"}>not measured</span>
                        : <b className={v >= 0 ? "ok" : "bad"}>{pct(v)}</b>}
                      <span className="ev-out-at"> at {horizon}</span>
                      <span className="ev-out-peak">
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
              why={filtered ? "The alerts were read; clear a filter above to widen the list."
                : range === "all"
                  ? "An alert is stored when a judge flags a dormant, fresh or whale buy on a watched token and Telegram accepts the card."
                  : "The alerts were read: a quiet watchlist, not a failure."}
              action={!filtered && range !== "all"
                ? <button className="ghost tiny" onClick={() => setRange("all")}>Show all time</button>
                : undefined}
              at={alerts.updatedAt} />
          )}
        </Body>
      </Panel>
      <div className="grid two">
        <Panel title="Alerts per day">
        <Body live={series} what="the alerts per day" empty="No alerts in this window."
              checked={`every stored wallet alert over the last 21 days${chain ? ` on ${chain}` : ""}`}>
          {(s) => {
            const byDay = new Map<number, Record<string, number>>();
            for (const r of s.series ?? []) {
              const v = byDay.get(r.day) ?? {};
              v[r.kind] = r.n;
              byDay.set(r.day, v);
            }
            const keys = [...new Set((s.series ?? []).map((r) => r.kind))];
            return (
              <StackedBars
                buckets={[...byDay.entries()].sort((a, b) => a[0] - b[0])
                  .map(([x, values]) => ({ x, values }))}
                keys={keys}
                label={(x) => new Date(x * 1000).toLocaleDateString()}
              />
            );
          }}
        </Body>
      </Panel>

        <Panel title="Signal performance" note={signals.data?.note}>
        <Tabs value={horizon} onChange={setHorizon} options={HORIZONS} />
        <Body live={signals} what="the signal performance"
              empty="No alert has been measured at this horizon."
              checked={`every alert's reading at ${horizon}${chain ? ` on ${chain}` : ""}`}
              why={unscheduled && scheduled
                ? `Nothing is sampled at ${horizon}: only ${scheduled.join(" and ")} are scheduled.`
                : "An alert is measured once its horizon has passed."}>
          {(s) => (
            <Table
              head={["Signal", "Sample", "Median", "Average", "Positive",
                     "2x", "5x", "10x", "Best", "Worst"]}
              rows={(s.signals ?? []).map((r) => [
                <Signal kind={r.signal} />,
                <Sample n={r.samples} meaningful={r.meaningful} />,
                pct(r.median_roi), pct(r.avg_roi),
                `${r.positive_rate.toFixed(0)}%`,
                `${r.x2_rate.toFixed(0)}%`,
                `${r.x5_rate.toFixed(0)}%`,
                `${r.x10_rate.toFixed(0)}%`,
                pct(r.best), pct(r.worst),
              ])}
            />
          )}
        </Body>
      </Panel>

      </div>
    </>
  );
}

import { Link } from "react-router-dom";
import { StackedBars } from "../lib/charts";
import { SavedViews } from "../components/Workspace";
import { useLive } from "../lib/refresh";
import {
  Body, Chain, Freshly, Metric, Panel, Sample, Signal, Stat, Table, Tabs, TokenLink,
  WalletLink, ago, num, pct, usd,
} from "../lib/ui";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import Pager from "../components/Pager";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { Segmented } from "../components/Segmented";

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
  /** The largest buyer named on the alert. */
  lead_wallet: { wallet: string; buy_usd: number | null; labels: string[] } | null;
}
interface Sig {
  signal: string; samples: number; meaningful: boolean; median_roi: number;
  avg_roi: number; positive_rate: number; x2_rate: number; x5_rate: number;
  x10_rate: number; best: number; worst: number;
}

const FILTER_KEYS = ["chain", "type", "outcome", "range", "q"] as const;
/** Part 9: Recent alerts' columns. The token is the row and cannot be hidden. */
const ALERT_COLS = [
  { key: "when", label: "When" }, { key: "token", label: "Token" },
  { key: "chain", label: "Chain" }, { key: "type", label: "Type" },
  { key: "wallet", label: "Wallet" }, { key: "signal", label: "Signal" },
  { key: "entry", label: "Entry mc" }, { key: "outcome", label: "Outcome" },
  { key: "peak", label: "Peak" },
];
const ALL_ON = () => true;
const TOKEN_LOCKED = (c: { key: string }) => c.key === "token";
const PAGE = 80;
const NOT_WRITTEN = "Not a wallet-alert type this pipeline writes — this filter could only ever return nothing.";
// Buy, sell and DCA cards ARE written -- by tracked wallets, into their own
// ledger (`tracked_alerts`), which this page does not read. They were three
// greyed chips saying "not written"; the owner, holding a tracked BUY card,
// read that as "it is not on the dashboard". Now a link to where they are.
const TRACKED_HREF = "/admin/tracked-alerts";
/** Part 23's time ranges, as hours. "all" sends no bound. */
const RANGES: [string, number | null][] = [
  ["1h", 1], ["6h", 6], ["24h", 24], ["7d", 168], ["30d", 720], ["all", null],
];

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
  const alertCols = useColumnChoice("alerts-recent", ALERT_COLS, ALL_ON, TOKEN_LOCKED);

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (chain) q.set("chain", chain);
  if (kind) q.set("kind", kind);
  // THE HORIZON TRAVELS WITH THE OUTCOME FILTER, so "Positive" means
  // positive in the column on screen. It used to mean "the PEAK was
  // positive", which is a different question and a different set of
  // rows -- an alert down 71% at 24h could still have a positive peak.
  if (outcome) { q.set("outcome", outcome); q.set("horizon", horizon); }
  const hours = RANGES.find(([k]) => k === range)?.[1];
  if (hours) q.set("hours", String(hours));
  if (tokenQ.trim()) q.set("token", tokenQ.trim());
  if (offset) q.set("offset", String(offset));

  const types = useLive<{ types: { type: string; n: number }[];
                          /** How many alerts each CATEGORY filter would
                           *  match, counted the way the filter reads it. */
                          kinds?: Record<string, number> }>(
    "/alerts/types", { interval: 600 });
  const alerts = useLive<{ alerts: Alert[]; total: number | null;
                           /** Which horizons are actually measured. Four of
                            *  the six this page offers are not scheduled --
                            *  a budget cut made when every alert cost six
                            *  passive market reads -- so their tabs, and
                            *  every outcome filter under them, could only
                            *  ever return nothing. */
                           scheduled_horizons?: string[];
                           summary?: { total: number | null; today: number; measured: number;
                                       positive: number; unmeasured: number | null } | null }>(`/alerts?${q}`, {
    interval: 20,
    isEmpty: (d) => !(d as { alerts: Alert[] }).alerts?.length,
  });
  // BOTH CARRY THE CHAIN. The tab narrowed the table and the KPIs and
  // left these two panels describing every chain, on the same page, under
  // headings that say nothing about it.
  const signals = useLive<{ signals: Sig[]; note: string }>(
    `/signals?horizon=${horizon}${chain ? `&chain=${chain}` : ""}`,
    { interval: 120 });
  const series = useLive<{ series: { day: number; kind: string; n: number }[] }>(
    `/alerts/series?days=21${chain ? `&chain=${chain}` : ""}`,
    { interval: 300 });

  const sm = alerts.data?.summary;
  // A KPI link keeps the chain and type in view and changes one thing.
  const keep = (extra: Record<string, string>) => {
    const k = new URLSearchParams();
    if (chain) k.set("chain", chain);
    if (kind) k.set("type", kind);
    for (const [a, b] of Object.entries(extra)) k.set(a, b);
    return k.toString();
  };

  return (
    <>
      <div className="page-head">
        <h1>Wallet Alerts</h1>
        <span className="sub">
          Judge alerts on watched tokens (dormant, fresh and whale buyers), with
          what happened after. Tracked wallets' buy, sell and DCA cards are
          under <Link to={TRACKED_HREF}>Tracked</Link>.
        </span>
        <span className="spacer" />
        <Freshly state={alerts.state} updatedAt={alerts.updatedAt}
                 error={alerts.error} />
      </div>


      <div className="stats">
        <Stat label="Total" big value={<Metric value={sm?.total} />}
              hint={chain || kind ? "for this chain and type"
                : "every wallet alert"} />
        <Stat label="Today" big value={<Metric value={sm?.today} />}
              to={`/admin/alerts?${keep({ range: "24h" })}`} hint="last 24 hours" />
        {/* No "Measured" tile: it is Total minus Unmeasured, and Positive
            already names it as its denominator. One counter per fact. */}
        <Stat label="Positive" big tone="ok" value={<Metric value={sm?.positive} />}
              to={`/admin/alerts?${keep({ outcome: "positive" })}`}
              hint={!sm ? "of measured"
                : sm.measured ? `${Math.round(100 * sm.positive / sm.measured)}% of ${num(sm.measured)} measured`
                : "none measured yet"} />
        <Stat label="Unmeasured" big tone="muted" value={<Metric value={sm?.unmeasured} />}
              to={`/admin/alerts?${keep({ outcome: "unmeasured" })}`}
              hint="not a loss — nothing sampled yet" />
      </div>

      <div className="filters">
        <div className="filter-row">
          <ChainTabs />
          <span className="spacer" />
          <ColumnChooser choice={alertCols} />
          <SavedViews page="alerts" />
        </div>
        <div className="filter-row">
          {/* Part 18. Cluster is named by the brief but is not a wallet-alert
              type any pipeline writes; it is shown disabled, with the reason,
              rather than as a filter that can only ever return nothing. Buy,
              sell and DCA are tracked-wallet cards: a link, after the row. */}
          <Segmented label="Type" value={kind} onChange={setKind}
                     options={[["", "All"], ["dormant", "Dormant"], ["fresh", "Fresh"],
                               ["whale", "Whale"], ["dormant_whale", "Dormant + Whale"],
                               // GATED ON WHAT THE FILTER ACTUALLY READS.
                               // These two filter on a per-category counter
                               // (`dormant_count > 0 AND freshie_count > 0`,
                               // `smart_money_count > 0`) and were gated on
                               // an alert_type with that NAME -- so they hid
                               // themselves on a store full of rows they
                               // would have matched.
                               ...((types.data?.kinds?.dormant_fresh ?? 0) > 0
                                   || (types.data?.types ?? []).some((t) => t.type === "dormant_fresh"))
                                 ? [["dormant_fresh", "Dormant + Fresh"] as [string, string]] : [],
                               ...((types.data?.kinds?.smart_money ?? 0) > 0
                                   || (types.data?.types ?? []).some((t) => t.type === "smart_money"))
                                 ? [["smart_money", "Smart money"] as [string, string]] : [],
                               ["cluster", "Cluster", NOT_WRITTEN]]} />
          <Link className="tracked-link" to={TRACKED_HREF}
                title="Tracked wallets' cards: buys, adds, sells, take profit, exits, transfers, multiples">
            Buy · Sell · DCA → Tracked
          </Link>
        </div>
        <div className="filter-row">
          <Segmented label="Outcome" value={outcome} onChange={setOutcome}
                     options={[["", "All"], ["positive", "Positive"], ["negative", "Negative"],
                               ["unmeasured", "Unmeasured"]]} />
          <Segmented label="Time" value={range} onChange={setRange}
                     options={RANGES.map(([k]) => [k, k.toUpperCase()] as [string, string])} />
          <ClearFilters keys={FILTER_KEYS} labels={{ q: "token" }} />
        </div>
      </div>

      <Panel title="Recent alerts"
             note="Click a row for a quick view; Open in it for the full reasoning and outcome."
             live={alerts}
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
                              ? "nothing is measured at this horizon \u2014 only "
                                + alerts.data.scheduled_horizons.join(" and ")
                                + " are scheduled"
                              : undefined,
                          ] as [string, string, string | undefined])} />
               <Pager offset={offset} limit={PAGE}
                      total={alerts.data?.total ?? null} onOffset={setOffset} />
             </>}>
        <Body live={alerts} empty="No alert matches these filters.">
          {(d) => (
            // Part 24: time, token, chain, type, wallet, signal, outcome.
            // The outcome column follows the horizon picked above; every
            // horizon is on the alert's own page.
            <Table
              head={alertCols.visible.map((c) =>
                c.key === "outcome" ? `Outcome ${horizon}` : c.label)}
              onRow={(i) => peek("alert", d.alerts[i].chain, String(d.alerts[i].id))}
              rows={d.alerts.map((a) => {
                const v = a.performance?.[horizon];
                const cells: Record<string, React.ReactNode> = {
                  when: `${ago(a.triggered_at)} ago`,
                  token: <TokenLink chain={a.chain} token={a.token} symbol={a.symbol} />,
                  chain: <Chain chain={a.chain} />,
                  type: <span title={`dormant ${a.dormant_count} · fresh ${a.freshie_count} · whale ${a.whale_count}`}>
                    <Signal kind={a.alert_type} />
                  </span>,
                  wallet: a.lead_wallet
                    ? <span>
                        <WalletLink chain={a.chain} address={a.lead_wallet.wallet}
                                    from={`alert:${a.id}`} />
                        {a.wallets_involved > 1 && (
                          <span className="muted small"> +{a.wallets_involved - 1}</span>
                        )}
                      </span>
                    : <span className="muted">—</span>,
                  signal: a.intel?.signal_score != null
                    ? <b className={a.intel.signal_score >= 70 ? "ok" : ""}
                         title={a.intel.buy_significance != null
                           ? `buy significance ${a.intel.buy_significance.toFixed(0)}` : undefined}>
                        {a.intel.signal_score.toFixed(0)}
                      </b>
                    : <span className="muted" title="fired before signal scoring existed">—</span>,
                  entry: usd(a.trigger_mcap),
                  outcome: v == null ? <span className="muted">not measured</span>
                    : <span className={v >= 0 ? "ok" : "bad"}>{pct(v)}</span>,
                  peak: a.peak_roi_pct != null ? pct(a.peak_roi_pct)
                    : <span className="muted">pending</span>,
                };
                return alertCols.visible.map((c) => cells[c.key]);
              })}
            />
          )}
        </Body>
      </Panel>
      <div className="grid two">
        <Panel title="Alerts per day">
        <Body live={series} empty="No alerts in this window.">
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
        <Body live={signals} empty="No alert has been measured at this horizon.">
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

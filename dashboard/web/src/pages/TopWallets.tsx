// Top Wallets (Part 44): who made money, per period, from the RayTrack ledger.
//
// Not Rankings (which grade the bot's own alerts) and not Discovery (which
// finds wallets). Every column is one measured fact from the same ledger the
// wallet page reads, sorted by the SERVER over the whole filtered set -- the
// header asks the backend to order, it never sorts the visible page. There is
// no single "best wallet" score on purpose.

import { Column, DataTable } from "../components/DataTable";
import ChainTabs from "../components/ChainTabs";
import Pager from "../components/Pager";
import { usePeek } from "../components/QuickView";
import { ExportMenu, WalletRowActions } from "../components/WalletActions";
import { filterParams } from "../lib/intel";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Chain, DataState, Freshly, Metric, Panel, Stat, Tabs, WalletLink, ago, num, pct, type State, usd } from "../lib/ui";
import { useUrlFilters, useUrlNumber } from "../lib/urlstate";

const PAGE = 50;

interface Row {
  chain: string;
  wallet: string;
  state: string;
  why: string;
  days_covered: number | null;
  realised_usd: number | null;
  realised_state: string | null;
  unrealised_usd: number | null;
  unrealised_state: string | null;
  total_pnl_usd: number | null;
  capital_usd: number | null;
  roi_pct: number | null;
  win_rate: number | null;
  graded_sells: number;
  trades: number;
  buys: number;
  sells: number;
  volume_usd: number | null;
  open_positions: number | null;
  last_ts: number | null;
  early_entries: number | null;
  early_entries_state: string;
}

interface Payload {
  rows: Row[];
  total: number;
  sortable: string[];
  periods: string[];
  universe: { note: string; qualified: number; considered: number };
  summary?: { wallets: number; measured: number; in_profit: number; in_loss: number;
              total_pnl_usd: number | null; capital_usd: number | null };
  early_entries_note: string;
}

const PERIODS: [string, string][] = [
  ["30d", "30D"], ["60d", "60D"], ["90d", "90D"], ["180d", "180D"],
  ["1y", "1Y"], ["all", "All"],
];
const FLOORS = ["3", "5", "10", "20", "50"];

const empty = {
  chain: "",
  period: "30d",
  min_sample: "3",
  include_partial: false,
  order_by: "total_pnl_usd",
  order_dir: "desc",
};

/** A money cell that says WHY it is blank instead of printing a dash. */
function Money({ v, state }: { v: number | null; state?: string | null }) {
  // THE §18 WORDS, not two more of this page's own. "none" and "not
  // measured" were being chosen here from a state the server already
  // names, and `lib/ui.tsx` lists both spellings among the ones the
  // vocabulary replaced -- so one page said "none" where the next said
  // NOT MEASURED about the same null.
  if (v == null)
    return <DataState state={(state as State) ?? "not_measured"} />;
  return (
    <span className={v >= 0 ? "ok" : "bad"}>
      {usd(v)}
      {state === "partial" ? <sup title="Some of these trades could not be priced">*</sup> : null}
    </span>
  );
}

export default function TopWallets() {
  const [, peek] = usePeek();
  const [f, setF] = useUrlFilters(empty);
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const query = { ...f, include_partial: f.include_partial ? 1 : "", limit: PAGE, offset };
  const live = useLive<Payload>(`/intel/top-wallets?${filterParams(query)}`, {
    interval: REFRESH.slow,
    isEmpty: (d) => !(d as Payload).rows?.length,
  });
  const set = (k: string, v: unknown) => {
    setOffset(0);
    setF((old) => ({ ...old, [k]: v }));
  };
  const set2 = (by: string, dir: "asc" | "desc") => {
    setOffset(0);
    setF((old) => ({ ...old, order_by: by, order_dir: dir }));
  };

  const columns: Column<Row>[] = [
    { key: "wallet", label: "Wallet",
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from="Top Wallets" />
          <Chain chain={r.chain} />
        </span>
      ) },
    { key: "total", label: "Total P&L", align: "right", orderKey: "total_pnl_usd",
      hint: "Realised in the period plus unrealised on what is still open.",
      cell: (r) => <b><Money v={r.total_pnl_usd} /></b> },
    { key: "realised", label: "Realised", align: "right", orderKey: "realised_usd",
      cell: (r) => <Money v={r.realised_usd} state={r.realised_state} /> },
    { key: "unrealised", label: "Unrealised", align: "right", orderKey: "unrealised_usd",
      cell: (r) => <Money v={r.unrealised_usd} state={r.unrealised_state} /> },
    { key: "roi", label: "ROI", align: "right", orderKey: "roi_pct",
      hint: "Total P&L over the buy capital in the period.",
      cell: (r) => (r.roi_pct == null ? <span className="muted">not measured</span> : pct(r.roi_pct)) },
    { key: "win", label: "Win rate", align: "right", orderKey: "win_rate",
      hint: "Share of sells that realised a gain, over the sells whose cost was known.",
      cell: (r) => (r.win_rate == null
        ? <span className="muted">{r.sells ? "cost unknown" : "no sells"}</span>
        : <span>{r.win_rate.toFixed(0)}% <span className="muted">of {r.graded_sells}</span></span>) },
    { key: "trades", label: "Trades", align: "right", orderKey: "trades",
      cell: (r) => <span>{num(r.trades)} <span className="muted">{r.buys}b/{r.sells}s</span></span> },
    { key: "capital", label: "Capital", align: "right", orderKey: "capital_usd",
      cell: (r) => (r.capital_usd == null ? <span className="muted">no priced buys</span> : usd(r.capital_usd)) },
    { key: "open", label: "Open", align: "right", orderKey: "open_positions",
      cell: (r) => num(r.open_positions) },
    { key: "coverage", label: "Coverage", align: "right",
      cell: (r) => (r.state === "insufficient"
        ? <Badge tone="warn" title={r.why}>{r.days_covered ?? "?"}d seen</Badge>
        : <Badge tone="ok" title="The ledger covers the whole period">full period</Badge>) },
    { key: "last", label: "Last trade", align: "right",
      cell: (r) => (r.last_ts ? `${ago(r.last_ts)} ago` : "—") },
    // Open, and everything else behind one ⋯ (hardening brief, Part 21):
    // track, candidate, watcher, exports, copy and explorer were a wall of
    // nine buttons on every row.
    { key: "actions", label: "", cell: (r) => <WalletRowActions chain={r.chain} address={r.wallet} /> },
  ];

  return (
    <>
      <div className="page-head">
        <h1>Top Wallets</h1>
        <span className="sub">
          What wallets made or lost, per period, from the RayTrack ledger. Sorted over
          every matching wallet — not just this page. No combined score.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="filters wrap">
        <Tabs value={String(f.period)} onChange={(v) => set("period", v)} options={PERIODS} />
        <ChainTabs value={String(f.chain)} onChange={(v) => set("chain", v)} />
        <div className="filter-row">
          <label title="Trades a wallet needs in the period to be listed">Min trades</label>
          <select value={String(f.min_sample)} onChange={(e) => set("min_sample", e.target.value)}>
            {FLOORS.map((v) => <option key={v} value={v}>≥ {v}</option>)}
          </select>
          <label className="check" title="Wallets seen for less than the period, shown with their real span">
            <input type="checkbox" checked={!!f.include_partial}
                   onChange={(e) => set("include_partial", e.target.checked)} />
            Include partial periods
          </label>
        </div>
      </div>

      {live.data?.summary && (
        <div className="stats" style={{ marginBottom: 12 }}>
          <Stat label="Wallets listed" value={num(live.data.summary.wallets)}
                hint={`${num(live.data.summary.measured)} with a measured P&L in this period`} />
          <Stat label="In profit" value={num(live.data.summary.in_profit)} tone="ok" />
          <Stat label="In loss" value={num(live.data.summary.in_loss)} tone="bad" />
          <Stat label="Combined P&L"
                value={<Metric value={live.data.summary.total_pnl_usd}
                               missing="not_measured" format={(v) => usd(v)} />}
                hint="realised plus unrealised, over every listed wallet with a measured P&L" />
          <Stat label="Capital deployed"
                value={live.data.summary.capital_usd != null ? usd(live.data.summary.capital_usd) : "no priced buys"}
                hint="priced buys in the period" />
        </div>
      )}
      <p className="small muted" style={{ margin: "0 0 10px" }}>
        Early entries are not ranked: the ledger does not yet hold each token's launch time beside each buy.
      </p>

      <Panel
        title={`${num(live.data?.total)} wallets`}
        note={live.data?.universe?.note}
        actions={<>
          {/* The EXPORT takes the page's filters, not its rows: the
              file is what matched, not what happened to be on screen.
              Same reader both ends, so the two cannot disagree. */}
          {/* THE PAGE'S OWN FILTERS, minus paging: the file is what
              MATCHED, not the rows that happened to be on screen. */}
          <ExportMenu label="Export" run={(fmt) => {
            const p = filterParams({ ...f });
            p.set("fmt", fmt);
            p.delete("limit");
            p.delete("offset");
            return download(`/intel/top-wallets/export?${p}`);
          }} />
          <Pager offset={offset} limit={PAGE}
                 total={live.data?.total ?? null} onOffset={setOffset} />
        </>}
      >
        <Body live={live}
              empty="No wallet has enough recorded trades in this period yet. The ledger fills as alerts land and backfills run.">
          {(d) => (
            <DataTable
              rows={d.rows}
              columns={columns}
              dense
              rowKey={(r) => `${r.chain}:${r.wallet}`}
              onRow={(r) => peek("wallet", r.chain, r.wallet)}
              serverSort={{
                by: String(f.order_by),
                dir: f.order_dir === "asc" ? "asc" : "desc",
                keys: d.sortable ?? [],
                set: (by, dir) => set2(by, dir),
              }}
              note="An unmeasured value sorts last in either direction — it is not the smallest value."
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

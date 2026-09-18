// Eleven ways of asking "who is worth looking at", each with its floor stated.
//
// §16, §17 and §18. The thing that makes these useful rather than decorative is
// the minimum sample, and the thing that makes the minimum sample credible is
// printing it: every ranking says how many observations a wallet needed before
// it was allowed on the list at all, and that the floor is enforced in the
// query rather than applied afterwards.
//
// Bots are excluded by default here as everywhere (§7). A wallet with no
// automation score is still listed, because unscored is not the same as clean —
// and the note under each ranking says so rather than leaving it implied.

import { Link } from "react-router-dom";
import { Column, DataTable, ScoreChip } from "../components/DataTable";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import { WINDOWS, Window } from "../lib/intel";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { useLive } from "../lib/refresh";
import { SavedViews } from "../components/Workspace";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Chain, Freshly, Panel, Tabs, WalletLink, ago, num, pct, usd,
} from "../lib/ui";
import ClearFilters from "../components/ClearFilters";
import { ExportMenu, WalletActions } from "../components/WalletActions";
import { download } from "../lib/api";

interface Row {
  chain: string;
  wallet: string;
  metric: number | null;
  sample: number | null;
  tokens?: number | null;
  last_seen?: number | null;
  avg_peak?: number | null;
  drawdown?: number | null;
  realised?: number | null;
  cost?: number | null;
  closed?: number | null;
  wins?: number | null;
  win_rate?: number | null;
  roi_pct?: number | null;
  staged?: number | null;
  buys?: number | null;
  confidence?: number | null;
  longest_gap?: number | null;
  gap_ratio?: number | null;
  avg_signal?: number | null;
  best_peak?: number | null;
  score?: number | null;
  discovery_value?: number | null;
  worth_usd?: number | null;
  unique_tokens?: number | null;
  best_signal?: number | null;
}

interface Meta {
  kind: string;
  title: string;
  note: string;
  window: string;
  min_sample: number;
  sample_unit: string;
  excludes_bots: boolean;
  floor_note: string;
  bot_note: string;
}

const KINDS: [string, string][] = [
  ["discovery", "Discovery value"],
  ["profit_takers", "Profit takers"],
  ["consistent", "Most consistent"],
  ["early", "Early buyers"],
  ["x2", "2x hit rate"],
  ["x5", "5x hit rate"],
  ["x10", "10x hit rate"],
  ["dca", "DCA wallets"],
  ["dormant", "Dormant re-entries"],
  ["fresh", "Fresh wallets"],
  ["smart_money", "Smart money"],
];

function days(seconds: number | null | undefined): string {
  if (!seconds) return "—";
  return `${(seconds / 86400).toFixed(0)}d`;
}

/** The extra columns each ranking is actually about. */
function extras(kind: string): Column<Row>[] {
  if (kind === "profit_takers")
    return [
      { key: "realised", label: "Realised", align: "right",
        cell: (r) => <span className={(r.realised ?? 0) >= 0 ? "ok" : "bad"}>{usd(r.realised ?? null)}</span>,
        sort: (r) => r.realised },
      { key: "roi_pct", label: "ROI", align: "right",
        cell: (r) => pct(r.roi_pct), sort: (r) => r.roi_pct },
      { key: "win_rate", label: "Win", align: "right",
        cell: (r) => (r.win_rate != null ? `${r.win_rate.toFixed(0)}%` : "—"),
        sort: (r) => r.win_rate },
    ];
  if (kind === "dca")
    return [
      { key: "staged", label: "Staged positions", align: "right",
        cell: (r) => num(r.staged), sort: (r) => r.staged },
      { key: "buys", label: "Buys", align: "right",
        cell: (r) => num(r.buys), sort: (r) => r.buys },
      { key: "cost", label: "Committed", align: "right",
        cell: (r) => usd(r.cost ?? null), sort: (r) => r.cost },
    ];
  if (kind === "dormant")
    return [
      { key: "confidence", label: "Dormancy", align: "right",
        hint: "The bot's own confidence at the time that the gap was real dormancy.",
        cell: (r) => <ScoreChip value={r.confidence} />, sort: (r) => r.confidence },
      { key: "longest_gap", label: "Longest gap", align: "right",
        cell: (r) => days(r.longest_gap), sort: (r) => r.longest_gap },
      { key: "gap_ratio", label: "vs its median", align: "right",
        hint: "How unusual the gap was against this wallet's own history.",
        cell: (r) => (r.gap_ratio != null ? `${r.gap_ratio.toFixed(1)}×` : "—"),
        sort: (r) => r.gap_ratio },
      { key: "best_peak", label: "Best peak", align: "right",
        cell: (r) => pct(r.best_peak), sort: (r) => r.best_peak },
    ];
  if (kind === "fresh")
    return [
      { key: "avg_signal", label: "Avg signal", align: "right",
        cell: (r) => <ScoreChip value={r.avg_signal} />, sort: (r) => r.avg_signal },
      { key: "best_peak", label: "Best peak", align: "right",
        cell: (r) => pct(r.best_peak), sort: (r) => r.best_peak },
    ];
  if (kind === "smart_money" || kind === "discovery")
    return [
      { key: "worth_usd", label: "Worth", align: "right",
        cell: (r) => usd(r.worth_usd ?? null), sort: (r) => r.worth_usd },
      { key: "unique_tokens", label: "Tokens", align: "right",
        cell: (r) => num(r.unique_tokens), sort: (r) => r.unique_tokens },
    ];
  return [
    { key: "avg_peak", label: "Avg peak", align: "right",
      cell: (r) => pct(r.avg_peak), sort: (r) => r.avg_peak },
    { key: "drawdown", label: "Worst drawdown", align: "right",
      cell: (r) => pct(r.drawdown), sort: (r) => r.drawdown },
    { key: "tokens", label: "Tokens", align: "right",
      cell: (r) => num(r.tokens), sort: (r) => r.tokens },
  ];
}

const FILTER_KEYS = ["window", "chain", "bots", "floor"] as const;
/** Floors an operator can RAISE a ranking to. The ranking's own is the minimum. */
const FLOORS = ["", "5", "10", "20", "50"];

export default function Rankings() {
  const [, peek] = usePeek();
  // The ranking, window, chain and bot toggle are the view -- in the URL, so
  // a refresh or a pasted link opens the same list.
  const [kind, setKind] = useUrlState<string>("ranking", "discovery");
  const [win, setWin] = useUrlState<Window>("window", "all", WINDOWS);
  const [chain] = useUrlState<string>("chain", "");
  // Part 21: a sample floor the SERVER enforces in its HAVING clause. It can
  // raise the ranking's own minimum, never lower it.
  const [floor, setFloor] = useUrlState<string>("floor", "", FLOORS);
  const [botsFlag, setBotsFlag] = useUrlState<string>("bots", "");
  const bots = botsFlag === "1";
  const setBots = (v: boolean) => setBotsFlag(v ? "1" : "");
  const p = new URLSearchParams({ limit: "40", window: win,
                                  include_bots: bots ? "1" : "0" });
  if (chain) p.set("chain", chain);
  if (floor) p.set("min_sample", floor);
  const groups = useLive<{
    groups: { group: string; why: string;
              rankings: { kind: string; title: string }[] }[];
  }>("/intel/rankings", { interval: 600 });
  const live = useLive<{ rows: Row[]; meta: Meta }>(
    `/intel/rankings/${kind}?${p}`,
    { interval: 120, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  const meta = live.data?.meta;

  const allColumns: Column<Row>[] = [
    { key: "rank", label: "#", cell: (_r, i) => <b>{i + 1}</b>, width: 40 },
    {
      key: "wallet",
      label: "Wallet",
      cell: (r) => (
        <span>
          <WalletLink chain={r.chain} address={r.wallet} from="rankings" /> <Chain chain={r.chain} />
        </span>
      ),
      sort: (r) => r.wallet,
    },
    {
      key: "metric",
      label: meta?.title ?? "Score",
      align: "right",
      hint: meta?.note,
      cell: (r) =>
        r.metric == null ? (
          <span className="muted">—</span>
        ) : kind.startsWith("x") || kind === "consistent" ? (
          <b>{r.metric.toFixed(0)}%</b>
        ) : kind === "profit_takers" ? (
          <b className={r.metric >= 0 ? "ok" : "bad"}>{usd(r.metric)}</b>
        ) : kind === "early" ? (
          <b className="ok">{pct(r.metric)}</b>
        ) : (
          <b>{r.metric.toFixed(1)}</b>
        ),
      sort: (r) => r.metric,
    },
    {
      key: "sample",
      label: "Sample",
      align: "right",
      hint: meta?.floor_note,
      cell: (r) => (
        <span className={(r.sample ?? 0) < (meta?.min_sample ?? 0) * 2 ? "sample thin" : "sample"}>
          {num(r.sample)}
        </span>
      ),
      sort: (r) => r.sample,
    },
    ...extras(kind),
    {
      key: "wealth",
      label: "Wealth",
      align: "right",
      hint: "The wallet's stored worth. Not read by every ranking — a dash is 'not stored here', never zero.",
      cell: (r) => usd(r.worth_usd ?? null),
      sort: (r) => r.worth_usd,
    },
    {
      key: "last_seen",
      label: "Last seen",
      align: "right",
      cell: (r) => (r.last_seen ? `${ago(r.last_seen)} ago` : "—"),
      sort: (r) => r.last_seen,
    },
    {
      key: "actions",
      label: "",
      cell: (r) => <WalletActions chain={r.chain} address={r.wallet} />,
    },
  ];

  // §7. Rank, identity and the row's own controls stay: a ranking table whose
  // rows cannot be identified or opened is not a shorter table.
  const choice = useColumnChoice<Column<Row>>(
    "rankings", allColumns, () => true,
    (c) => c.key === "rank" || c.key === "wallet" || c.key === "actions",
  );

  return (
    <>
      <div className="page-head">
        <h1>Rankings</h1>
        <span className="sub">
          Quality, entry, behaviour and discovery — each ranking answers one question
          at its own sample floor. There is no overall winner.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      {/* §25. Eleven flat tabs asked the reader to already know which of
          them answered their question. The groups come from the backend so a
          ranking added there cannot go missing here — an unfiled one shows
          up under OTHER rather than silently disappearing. */}
      <div className="filters wrap">
        {groups.data?.groups?.length ? (
          groups.data.groups.map((g) => (
            <div key={g.group} className="rank-group">
              <label title={g.why}>{g.group}</label>
              <Tabs
                value={kind}
                onChange={setKind}
                options={g.rankings.map(
                  (r) => [r.kind, r.title] as [string, string],
                )}
              />
            </div>
          ))
        ) : (
          <Tabs value={kind} onChange={setKind}
                options={KINDS as [string, string][]} />
        )}
      </div>

      <div className="filters">
       <div className="filter-row">
        <label>Window</label>
        <Tabs value={win} onChange={setWin}
              options={WINDOWS.map((k) => [k, k.toUpperCase()] as [Window, string])} />
        <label>Chain</label>
        <ChainTabs />
       </div>
       <div className="filter-row">
        <label title="Raise the minimum sample a wallet needs to be ranked">Sample floor</label>
        <select value={floor} onChange={(e) => setFloor(e.target.value)}>
          <option value="">ranking's own</option>
          {FLOORS.filter(Boolean).map((v) => <option key={v} value={v}>≥ {v}</option>)}
        </select>
        <label className="check" title={meta?.bot_note}>
          <input type="checkbox" checked={bots} onChange={(e) => setBots(e.target.checked)} />
          Show bots
        </label>
        <ClearFilters keys={FILTER_KEYS} labels={{ floor: "floor ≥", bots: "with bots" }} />
        {meta && (
          <Badge tone="info" title={meta.floor_note}>
            floor: {meta.min_sample} {meta.sample_unit}
          </Badge>
        )}
              <span className="spacer" />
        <ColumnChooser choice={choice} />
        <ExportMenu
          label="Download ranking"
          run={(fmt) => {
            const p = new URLSearchParams({ fmt, window: win, limit: "200" });
            if (chain) p.set("chain", chain);
            if (bots) p.set("include_bots", "1");
            // The same parameters the list is showing, so the file is the
            // screen rather than a second opinion about it.
            return download(`/intel/rankings/${kind}/export?${p}`);
          }}
        />
        <SavedViews page="rankings" />
       </div>
      </div>

      <Panel
        title={meta?.title ?? "Ranking"}
        note={meta?.note}
      >
        {meta && (
          <p className="muted small">
            {meta.floor_note} {meta.bot_note}
          </p>
        )}
        <Body
          live={live}
          empty="No wallet clears this ranking's floor yet. That is a statement about how much history exists, not about the wallets."
        >
          {(d) => (
            <>
              {/* There is deliberately no overall "best wallet" across
                  rankings: each list answers one question at its own floor. */}
              {d.rows.length >= 2 && (
                <div className="page-actions">
                  <Link className="button-link" to={`/admin/compare?w=${d.rows.slice(0, 5)
                    .map((r) => `${r.chain}:${r.wallet}`).join(",")}`}>
                    Compare the top {Math.min(5, d.rows.length)}
                  </Link>
                </div>
              )}
              <DataTable
                rows={d.rows}
                columns={choice.visible}
                dense
                rowKey={(r) => `${r.chain}:${r.wallet}`}
                onRow={(r) => peek("wallet", r.chain, r.wallet)}
                note="Ordered by the ranking's metric in the database; the top rows shown are the top of the whole filtered set."
              />
            </>
          )}
        </Body>
      </Panel>
    </>
  );
}

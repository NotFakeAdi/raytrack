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

import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { Column, DataTable, ScoreChip } from "../components/DataTable";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import { WINDOWS, Window } from "../lib/intel";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { useLive } from "../lib/refresh";
import { SavedViews } from "../components/Workspace";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Chain, DataState, Freshly, Panel, Tabs, WalletLink, Worth,
  ago, num, pct, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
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
  // Attached to EVERY ranking by wallet_perf._attach_wallet_facts. Before
  // it, "Wealth" and "Last seen" rendered on all eleven rankings while
  // only two queries produced them -- a heading over a fact nobody asked
  // for, dashed on every row of the other nine.
  worth_kind?: string | null;
  discovery_confidence?: string | null;
  discovery_reason?: string | null;
  discovery_missing?: string[] | null;
  worth_state?: string | null;
  observed_capital?: number | null;
  position_count?: number | null;
  tx_count?: number | null;
  tx_count_exact?: number | boolean | null;
  first_observed_ts?: number | null;
  data_quality?: string | null;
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
  /** Present when this ranking reads a score nothing writes yet, so the
   *  generic "no wallet clears the floor" would be a claim about the
   *  wallets where the truth is a fact about the store. */
  unavailable?: string;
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
      // "Realised" was `r.metric` under a second heading -- the
      // profit_takers metric IS SUM(realised_usd) (wallet_perf.py sets
      // metric = realised), so the same dollar figure printed twice in
      // adjacent columns. Same deletion as Worth/Wealth below.
      { key: "roi_pct", label: "ROI", align: "right",
        cell: (r) => pct(r.roi_pct), sort: (r) => r.roi_pct },
      { key: "win_rate", label: "Win", align: "right",
        cell: (r) => (r.win_rate != null ? `${r.win_rate.toFixed(0)}%` : "—"),
        sort: (r) => r.win_rate },
    ];
  if (kind === "dca")
    return [
      // "Staged positions" is the dca metric (metric = staged) and the
      // sample too -- it was the same integer in three columns.
      { key: "buys", label: "Buys", align: "right",
        cell: (r) => num(r.buys), sort: (r) => r.buys },
      { key: "cost", label: "Committed", align: "right",
        cell: (r) => usd(r.cost ?? null), sort: (r) => r.cost },
    ];
  if (kind === "dormant")
    return [
      // "Dormancy" is the dormant metric (metric = confidence), already
      // the headline column.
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
      // "Worth" was `r.worth_usd` and so is the always-present "Wealth"
      // below -- one field under two headings, which is why the operator
      // saw $337.2K twice on one row and a dash twice on another.
      { key: "unique_tokens", label: "Tokens", align: "right",
        cell: (r) => (r.unique_tokens == null
          ? <DataState state="not_measured"
                       note="No sighting of this wallet has been rolled up yet. Not zero tokens." />
          : <span>{num(r.unique_tokens)}</span>),
        sort: (r) => r.unique_tokens },
      // SELECTED ALL ALONG AND THROWN AWAY. `w.best_signal` crossed the
      // wire on every poll and no column rendered it.
      { key: "best_signal", label: "Best signal", align: "right",
        hint: "The strongest signal score this wallet has ever carried.",
        cell: (r) => <ScoreChip value={r.best_signal} />,
        sort: (r) => r.best_signal },
    ];
  return [
    // `early` ranks ON AVG(peak_roi_pct), which is exactly what this
    // column showed, so the metric appeared twice for that kind alone.
    ...(kind === "early" ? [] : [
      { key: "avg_peak", label: "Avg peak", align: "right" as const,
        cell: (r: Row) => pct(r.avg_peak), sort: (r: Row) => r.avg_peak },
    ]),
    { key: "drawdown", label: "Worst drawdown", align: "right",
      cell: (r) => pct(r.drawdown), sort: (r) => r.drawdown },
    { key: "tokens", label: "Tokens", align: "right",
      cell: (r) => num(r.tokens), sort: (r) => r.tokens },
  ];
}

/** Worth bases that mean AT LEAST this much, so the cell must say so.
 *  `audit/worth.py` is the authority on the words; these are the ones
 *  that are a floor rather than a settled total. */
const FILTER_KEYS = ["window", "chain", "bots", "floor"] as const;
/** Floors an operator can RAISE a ranking to. The ranking's own is the minimum. */
const FLOORS = ["", "5", "10", "20", "50"];

/**
 * Price the wallets on this page, once, because somebody asked.
 *
 * Wealth is the one column that cannot be filled from what RayTrack
 * already stores — it is the wallet's whole portfolio, and only a
 * provider knows that. Everything else on this page was ours all along.
 *
 * A button rather than a page-load read: this is a league table of up to
 * forty wallets and a tab left open on it would price them for ever.
 * Only the rows that have no worth are asked about, so pressing it twice
 * costs nothing the second time.
 */
function PriceButton({ kind, chain, win, bots, floor, onDone }: {
  kind: string; chain: string; win: string; bots: boolean;
  floor: string; onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const run = async () => {
    setBusy(true); setNote(null);
    try {
      const p = new URLSearchParams({ window: win, wallets: "10" });
      if (chain) p.set("chain", chain);
      if (bots) p.set("include_bots", "1");
      if (floor) p.set("min_sample", floor);
      const r = await api.post<{
        asked: number; priced: number; failed_count?: number; why?: string;
      }>(`/intel/rankings/${kind}/price?${p}`, {});
      // "priced 6 of 10" is a different sentence from "priced", and a
      // reader who cannot tell them apart will believe the second one.
      setNote(r.why ?? (r.asked
        ? `priced ${r.priced} of ${r.asked}`
          + (r.failed_count ? ` · ${r.failed_count} had no answer` : "")
        : "nothing needed pricing"));
      if (r.priced) onDone();
    } catch (e) { setNote(String(e)); } finally { setBusy(false); }
  };
  return (
    <span className="row">
      {note && <span className="muted small">{note}</span>}
      <button disabled={busy} onClick={run}
              title="Read the portfolio of the top wallets on this page that have no worth on record. One call each, stored — it starts nothing.">
        {busy ? "pricing…" : "↻ Price top wallets"}
      </button>
    </span>
  );
}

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
      sticky: true,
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
        ) : kind === "discovery" ? (
          // THE SCORE'S OWN CONFIDENCE, beside the score. `intel/discovery.py`
          // computes a band and a list of the parts it could not measure, and
          // both were stored and never shown — so 41.3 resting on three
          // sightings with nothing graded looked exactly like 41.3 resting on
          // thirty with twelve graded.
          //
          // NOT a ScoreChip: that one rounds to whole numbers (the page has
          // always shown the tenth) and colours anything at or under 40 as a
          // warning using wallet-quality thresholds — a verdict the discovery
          // module never reaches. The band is a word, not a colour.
          <span title={[
            r.discovery_reason,
            r.discovery_missing?.length
              ? `not measured: ${r.discovery_missing.join(", ")}`
              : null,
          ].filter(Boolean).join(" · ") || undefined}>
            <b>{r.metric.toFixed(1)}</b>
            {r.discovery_confidence && (
              <em className="band"> {r.discovery_confidence.toLowerCase()}</em>
            )}
            {!!r.discovery_missing?.length && (
              <em className="band muted"> · {r.discovery_missing.length} not measured</em>
            )}
          </span>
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
      hint: "The wallet's whole portfolio, priced. Every ranking reads it now — and a floor says 'at least', because a floor is not a total.",
      cell: (r) =>
        r.worth_usd == null ? (
          // THREE DIFFERENT SENTENCES, not one dash. BNB and Robinhood
          // have no free portfolio source at all, so a blank there is a
          // limit and never a gap somebody should go and fix.
          <DataState
            state={r.worth_state === "unsupported" ? "unsupported" : "not_measured"}
            note={r.worth_state === "unsupported"
              ? "This chain has no free portfolio source, so worth can never be read here. A limit, not a fault."
              : "No portfolio read has ever answered for this wallet. Unknown, not zero — 'Capital watched' is what we did see it deploy."} />
        ) : (
          // A FLOOR IS NOT A TOTAL -- and the comment that used to sit
          // here said "every other wallet list in this dashboard prints
          // the basis beside the figure", which was false. Four of them
          // printed `usd(worth_usd)` bare, so a figure meaning "at
          // least this much" looked exactly like a settled sum. A
          // comment asserting the other callers are fine is worth less
          // than one component they all use.
          <Worth usd={r.worth_usd} kind={r.worth_kind} />
        ),
      sort: (r) => r.worth_usd,
    },
    {
      key: "observed_capital",
      label: "Capital watched",
      align: "right",
      hint: "What this wallet was seen putting into the tokens it was alerted on. Ours to know — it needs no price read — and a different question from what its portfolio is worth.",
      cell: (r) =>
        r.observed_capital == null ? (
          <DataState state="not_measured"
                     note="No sighting of this wallet carried a priced buy." />
        ) : (
          <span>{usd(r.observed_capital)}</span>
        ),
      sort: (r) => r.observed_capital,
    },
    {
      key: "position_count",
      label: "Positions",
      align: "right",
      hint: "Positions RayTrack has folded for this wallet.",
      cell: (r) =>
        r.position_count == null
          ? <DataState state="not_measured"
                       note="Nothing has folded this wallet's trades into positions yet." />
          : <span>{num(r.position_count)}</span>,
      sort: (r) => r.position_count,
    },
    {
      key: "last_seen",
      label: "Last seen",
      align: "right",
      hint: "The last time RayTrack saw this wallet in an alert.",
      cell: (r) =>
        r.last_seen ? (
          <span>{ago(r.last_seen)} ago</span>
        ) : (
          <DataState state="not_measured"
                     note="This wallet reached the ranking through its positions, not through a sighting, so there is no observation to date." />
        ),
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
      {/* The shared header (the 2026-10-14 UX brief). */}
      <PageHeader
        purpose="Quality, entry, behaviour and discovery: each ranking answers one question."
        note="Each ranking is computed at its own sample floor, and there is no overall winner across them."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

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
        {/* "history": rankings are built from stored trades. */}
        <ChainTabs feature="history" />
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
        <PriceButton kind={kind} chain={chain} win={win} bots={bots}
                     floor={floor} onDone={live.reload} />
        <ColumnChooser choice={choice} />
        <ExportMenu
          label="Download ranking"
          run={(fmt) => {
            // NO `limit`: the whole ranking, up to the server's ceiling. It
            // sent 200 and the file stopped there with nothing saying so;
            // the server now reads one row past its ceiling and the menu
            // says "truncated" only when more wallets really qualify.
            const p = new URLSearchParams({ fmt, window: win });
            if (chain) p.set("chain", chain);
            if (bots) p.set("include_bots", "1");
            // THE FLOOR TOO. It was in the URL and in FILTER_KEYS and was
            // the one filter the download left behind, so a file taken
            // from a screen raised to 20 sightings came back with every
            // row the ranking's own minimum allowed.
            if (floor) p.set("min_sample", floor);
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
          what="the ranking"
          empty={meta?.unavailable ?? "No wallet clears this ranking's floor yet."}
          checked={meta?.unavailable ? undefined : "every wallet against this ranking's floor"}
          why={meta?.unavailable ? undefined
            : "An empty ranking says how much history exists, not anything about the wallets."}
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

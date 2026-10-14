// Top Wallets (Part 44): who made money, per period, from the RayTrack ledger.
//
// Not Rankings (which grade the bot's own alerts) and not Discovery (which
// finds wallets). Every column is one measured fact from the same ledger the
// wallet page reads, sorted by the SERVER over the whole filtered set -- the
// header asks the backend to order, it never sorts the visible page. There is
// no single "best wallet" score on purpose.
//
// .388: the quality engine's verdicts are columns now -- evidence, trader
// quality, concerns, characteristics, behaviour, signal, confidence -- each
// its own chip with its WHY on hover. The API served them since .387 and the
// page drew none. The evidence gate (tested wallets first) and the
// infrastructure exclusion are toggles, both on by default, both one click
// from off.

import { Column, DataTable } from "../components/DataTable";
import { FoundFrom, type FoundEntry } from "../components/FoundFrom";
import ChainTabs from "../components/ChainTabs";
import Pager from "../components/Pager";
import { usePeek } from "../components/QuickView";
import { ExportMenu, WalletRowActions } from "../components/WalletActions";
import {
  CharacteristicChips, ConcernChips, QUALITY_TONES, VerdictChip,
} from "../components/WalletQuality";
import { filterParams } from "../lib/intel";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, DataState, Freshly, Metric, Panel, Prov, StaleNote, Tabs,
  WalletLink, ago, num, pct, type State, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { useUrlFilters, useUrlNumber } from "../lib/urlstate";

const PAGE = 50;

interface Row {
  chain: string;
  wallet: string;
  /** Where RayTrack found it (services/found_from): plays, scans, runs,
   *  alerts -- newest first, capped; the total counts them all. */
  found_from?: FoundEntry[];
  found_from_total?: number;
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
  // Per-position figures for the period, and the quality engine's verdicts.
  graded_positions?: number | null;
  position_win_rate?: number | null;
  profit_factor?: number | null;
  expectancy_usd?: number | null;
  max_drawdown_pct_of_capital?: number | null;
  form_90d?: string | null;
  form_90d_usd?: number | null;
  evidence_state?: string | null;
  evidence_next?: string | null;
  evidence_missing?: string[];
  trader_quality?: string | null;
  concerns?: string[];
  characteristics?: string[];
  behaviour?: string | null;
  signal_quality?: string | null;
  signal_events?: number | null;
  data_confidence?: string | null;
  ranking_gate_passed?: boolean;
  excluded_from_rankings?: boolean;
  exclusion_reason?: string | null;
  why_notable?: string[];
  // .389: what the token did after the wallet's own buys (stored forward
  // returns). `fwd_episodes` is the sample of the +24h figures; 0 is
  // never measured, and every fwd_* value is then null -- unknown.
  fwd_episodes?: number;
  fwd_state?: string | null;
  fwd_hit_rate_24h?: number | null;
  fwd_median_24h_pct?: number | null;
  fwd_median_mfe_pct?: number | null;
  fwd_follow_5m?: number | null;
  // The quality engine's follow / lifetime / recent verdicts (section 35's
  // contract): drawn as columns only when the rows carry them.
  follow_state?: string | null;
  lifetime_quality?: string | null;
  recent_form?: string | null;
}

interface Payload {
  rows: Row[];
  total: number;
  sortable: string[];
  periods: string[];
  universe: { note: string; qualified: number; considered: number;
              excluded_infrastructure?: number; insufficient_period?: number;
              built_at?: number };
  vocabulary?: { evidence_states?: string[]; characteristics?: string[];
                 behaviours?: string[]; follow_states?: string[] };
  /** How each figure is computed (services/metric_methods), and its source. */
  methods?: Record<string, string>;
  source?: string;
  summary?: { wallets: number; measured: number; in_profit: number; in_loss: number;
              total_pnl_usd: number | null; capital_usd: number | null };
  evidence_gate?: { applied: boolean; gate: string; passed: number; note: string };
  early_entries_note: string;
}

/** Labels for the periods the server serves (`top_wallets.PERIODS`). A
 *  period the server adds and this map lacks still appears, upper-cased. */
const PERIOD_LABEL: Record<string, string> = {
  "7d": "7D", "30d": "30D", "60d": "60D", "90d": "90D", "180d": "180D",
  "1y": "1Y", all: "All", last100: "Last 100",
};
const DEFAULT_PERIODS = ["7d", "30d", "60d", "90d", "180d", "1y", "all", "last100"];

/** The sorts the page offers by name. Each is ONE measured fact or one
 *  categorical verdict (`top_wallets.SORTABLE`) -- never a blend. */
const SORTS: [string, string][] = [
  ["total_pnl_usd", "PnL"],
  ["consistency", "Consistency (trader quality)"],
  ["expectancy_usd", "Expectancy per position"],
  ["form_90d_usd", "Recent form (90D realised)"],
  ["signal_quality", "Signal quality"],
  ["fwd_hit_rate_24h", "Forward hit rate (+24h)"],
  ["fwd_median_24h_pct", "Forward median (+24h)"],
  ["lowest_drawdown", "Lowest drawdown"],
  ["profit_factor", "Profit factor"],
  ["position_win_rate", "Position win rate"],
  ["roi_pct", "ROI"],
  ["realised_usd", "Realised"],
];
const FLOORS = ["1", "3", "5", "10", "20", "50"];

/** The evidence ladder, for the floor filter while the server's own
 *  vocabulary has not arrived. EXCEPTIONAL is the rung above NOTABLE. */
const EVIDENCE = ["NEW", "INSUFFICIENT", "EARLY_EVIDENCE", "MEASURED",
                  "CONSISTENT", "PROVEN", "NOTABLE", "EXCEPTIONAL"];

const empty = {
  chain: "",
  period: "30d",
  min_sample: "3",
  include_partial: false,
  evidence_gate: true,
  include_excluded: false,
  order_by: "total_pnl_usd",
  order_dir: "desc",
  // Section 35: behaviour, rankings and rich are filters here, not pages.
  behaviour: "",
  characteristic: "",
  min_evidence: "",
  follow: "",
};

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** A money cell that says WHY it is blank instead of printing a dash. */
function Money({ v, state }: { v: number | null | undefined; state?: string | null }) {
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
  const query = { ...f, limit: PAGE, offset };
  const live = useLive<Payload>(`/intel/top-wallets?${filterParams(query)}`, {
    interval: REFRESH.slow,
    isEmpty: (d) => !(d as Payload).rows?.length,
  });
  // ONE write per change. `useUrlFilters` drops the offset itself, so the
  // offset reset that preceded these was a second same-tick write from the
  // stale URL (dashboard.md).
  const set = (k: string, v: unknown) => setF((old) => ({ ...old, [k]: v }));
  const set2 = (by: string, dir: "asc" | "desc") =>
    setF((old) => ({ ...old, order_by: by, order_dir: dir }));

  const periods = (live.data?.periods?.length ? live.data.periods : DEFAULT_PERIODS)
    .map((p) => [p, PERIOD_LABEL[p] ?? p.toUpperCase()] as [string, string]);
  const sortable = live.data?.sortable ?? SORTS.map(([k]) => k);
  // PROVENANCE (section 59): every column hint and money cell reads the
  // server's one dictionary of methods, so this page and the wallet page
  // cannot describe one figure two ways. A key the server has not sent
  // falls back to the page's own sentence.
  const m = live.data?.methods ?? {};
  const vocab = live.data?.vocabulary ?? {};
  const builtAt = live.data?.universe?.built_at ?? null;
  const source = live.data?.source ?? "RayTrack ledger";
  const periodWord = PERIOD_LABEL[String(f.period)] ?? String(f.period).toUpperCase();
  const prov = (r: Row, key: string, v: React.ReactNode) => (
    <Prov source={source} at={builtAt} chain={r.chain} subject={r.wallet}
          method={m[key]}
          basis={r.state === "insufficient"
            ? `${periodWord}: ${r.why || `only ${r.days_covered ?? "?"} days seen`}`
            : `${periodWord}, the whole period covered`}>
      {v}
    </Prov>
  );
  const rowsHave = (k: keyof Row) => !!live.data?.rows?.some((r) => r[k]);

  const columns: Column<Row>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from="Top Traders" />
          <Chain chain={r.chain} />
          {r.excluded_from_rankings && (
            <Badge tone="warn" title={r.exclusion_reason ?? undefined}>infrastructure</Badge>
          )}
        </span>
      ) },
    // WHERE IT WAS FOUND, next to who it is: the play, scan or alert that
    // surfaced it. Why it was found -- never whether it is good.
    { key: "found_from", label: "Found from",
      hint: m.found_from ?? "Where RayTrack found this wallet: the /scan or Discovery run, the top-traders walk or the winner it was early in (with its rank and return there), or the alert that first named it. Hover for the full list.",
      cell: (r) => <FoundFrom chain={r.chain} entries={r.found_from} total={r.found_from_total} /> },
    // The engine's follow / lifetime / recent verdicts, when it sends them.
    ...(rowsHave("follow_state") ? [{
      key: "follow", label: "Follow",
      hint: m.follow_state ?? "Whether the record supports following this wallet's buys: FOLLOW, WATCH, DO NOT FOLLOW or UNPROVEN.",
      cell: (r: Row) => (r.follow_state
        ? <Badge tone={r.follow_state === "FOLLOW" ? "ok" : r.follow_state === "DO_NOT_FOLLOW" ? "bad" : "muted"}>
            {word(r.follow_state)}</Badge>
        : <DataState state="not_measured" />),
    }] : []),
    { key: "evidence", label: "Evidence",
      hint: m.evidence_state ?? "How much the record can bear (NEW → NOTABLE → EXCEPTIONAL). Hover for what earned it and what the next level needs.",
      cell: (r) => (
        <VerdictChip label="Evidence" state={r.evidence_state}
                     tone={QUALITY_TONES.evidence[r.evidence_state ?? ""]}
                     why={r.why_notable} missing={r.evidence_missing}
                     next={r.evidence_next}
                     empty="The quality engine has no verdict for this row." />
      ) },
    ...(rowsHave("lifetime_quality") ? [{
      key: "lifetime", label: "Lifetime quality", abbr: "Lifetime",
      hint: m.lifetime_quality ?? "The verdict on the wallet's whole recorded history.",
      cell: (r: Row) => (r.lifetime_quality
        ? <Badge tone={QUALITY_TONES.quality[r.lifetime_quality] ?? "muted"}>{word(r.lifetime_quality)}</Badge>
        : <DataState state="not_measured" />),
    }] : []),
    ...(rowsHave("recent_form") ? [{
      key: "recent", label: "Recent form", abbr: "Form",
      hint: m.recent_form ?? "How the wallet is doing lately, apart from its lifetime record.",
      cell: (r: Row) => (r.recent_form
        ? <Badge tone={/STRONG|GOOD/.test(r.recent_form) ? "ok" : /WEAK/.test(r.recent_form) ? "bad" : "muted"}>
            {word(r.recent_form)}</Badge>
        : <DataState state="unknown" />),
    }] : []),
    { key: "quality", label: "Trader", orderKey: "consistency",
      hint: m.consistency ?? "Trader quality from the ledger (UNPROVEN → EXCEPTIONAL). Sorts by the verdict, then by the evidence behind it.",
      cell: (r) => (
        <VerdictChip label="Trader quality" state={r.trader_quality}
                     tone={QUALITY_TONES.quality[r.trader_quality ?? ""]}
                     why={[r.form_90d ? `90-day form ${r.form_90d.toLowerCase()}` : "",
                           r.evidence_state ? `evidence ${r.evidence_state.toLowerCase()}` : ""]
                       .filter(Boolean)}
                     missing={r.concerns?.length ? r.concerns.map((c) => `concern: ${c.toLowerCase()}`) : undefined} />
      ) },
    { key: "concerns", label: "Concerns",
      cell: (r) => <ConcernChips codes={r.concerns} /> },
    { key: "characteristics", label: "Category",
      hint: m.characteristics ?? "DORMANT, FRESHIE, WHALE, RICH — what the wallet is, not how good it is.",
      cell: (r) => <CharacteristicChips labels={r.characteristics} /> },
    { key: "behaviour", label: "Behaviour", hint: m.behaviour,
      cell: (r) => (r.behaviour && r.behaviour !== "UNKNOWN"
        ? <Badge tone="info">{r.behaviour.toLowerCase()}</Badge>
        : <DataState state="insufficient" note="Too few completed positions to name how it trades." />) },
    { key: "total", label: "Total P&L", align: "right", orderKey: "total_pnl_usd",
      hint: m.total_pnl_usd ?? "Realised in the period plus unrealised on what is still open.",
      cell: (r) => (r.total_pnl_usd == null ? <Money v={null} />
        : prov(r, "total_pnl_usd", <b><Money v={r.total_pnl_usd} /></b>)) },
    { key: "realised", label: "Realised", align: "right", orderKey: "realised_usd",
      hint: m.realised_usd,
      cell: (r) => (r.realised_usd == null ? <Money v={null} state={r.realised_state} />
        : prov(r, "realised_usd", <Money v={r.realised_usd} state={r.realised_state} />)) },
    { key: "unrealised", label: "Unrealised", align: "right", orderKey: "unrealised_usd",
      hint: m.unrealised_usd,
      cell: (r) => <Money v={r.unrealised_usd} state={r.unrealised_state} /> },
    { key: "roi", label: "ROI", align: "right", orderKey: "roi_pct",
      hint: m.roi_pct ?? "Total P&L over the buy capital in the period.",
      cell: (r) => (r.roi_pct == null ? <DataState state="not_measured" /> : pct(r.roi_pct)) },
    { key: "pf", label: "Profit factor", abbr: "PF", align: "right", orderKey: "profit_factor",
      hint: m.profit_factor ?? "Profit factor: gross win over gross loss on completed positions in the period.",
      cell: (r) => (r.profit_factor == null
        ? <DataState state="insufficient" note="No losing position, or no completed one, in the period." />
        : prov(r, "profit_factor", r.profit_factor.toFixed(2))) },
    { key: "exp", label: "Expectancy", abbr: "Exp/pos", align: "right", orderKey: "expectancy_usd",
      hint: m.expectancy_usd ?? "Average result per completed position in the period.",
      cell: (r) => <Money v={r.expectancy_usd} state="insufficient" /> },
    { key: "dd", label: "Max drawdown", abbr: "Drawdown", align: "right", orderKey: "lowest_drawdown",
      hint: m.max_drawdown_pct_of_capital ?? "Worst realised drawdown as a share of the capital its positions put in. Sorting puts the smallest first.",
      cell: (r) => (r.max_drawdown_pct_of_capital == null
        ? <DataState state="insufficient" />
        : <span className={r.max_drawdown_pct_of_capital >= 50 ? "bad" : ""}>{r.max_drawdown_pct_of_capital.toFixed(0)}%</span>) },
    { key: "form", label: "90-day form", abbr: "90D form", align: "right", orderKey: "form_90d_usd",
      hint: m.form_90d_usd ?? "Realised over the last 90 days — only a MEASURED 90 days; a refused one is unknown, never a shorter window.",
      cell: (r) => (r.form_90d_usd == null
        ? <Badge tone="muted" title={r.form_90d ?? undefined}>{(r.form_90d ?? "unknown").toLowerCase()}</Badge>
        : <Money v={r.form_90d_usd} />) },
    { key: "win", label: "Win rate", align: "right", orderKey: "win_rate",
      hint: m.win_rate ?? "Share of sells that realised a gain, over the sells whose cost was known.",
      cell: (r) => (r.win_rate == null
        ? <span className="muted">{r.sells ? "cost unknown" : "no sells"}</span>
        : <span>{r.win_rate.toFixed(0)}% <span className="muted">of {r.graded_sells}</span></span>) },
    { key: "signal", label: "Signal quality", abbr: "Signal", orderKey: "signal_quality",
      hint: m.signal_quality ?? "How the bot's alerts on this wallet turned out, one per watch event.",
      cell: (r) => (
        <VerdictChip label="Signal quality" state={r.signal_quality}
                     tone={QUALITY_TONES.signal[r.signal_quality ?? ""]}
                     why={r.signal_events != null ? [`${r.signal_events} watch events`] : undefined} />
      ) },
    // THE SIGNAL GROUP (.389): forward returns after the wallet's own buys,
    // sampled from stored snapshots. Unknown is said, never drawn as 0.
    { key: "fwd_hit", label: "Forward hit rate +24h", abbr: "Fwd hit +24h", align: "right",
      orderKey: "fwd_hit_rate_24h",
      hint: m.fwd_hit_rate_24h ?? "Share of its buys (one per token episode) the token was up 24h later, from stored snapshots.",
      cell: (r) => (r.fwd_hit_rate_24h == null
        ? <DataState state="unknown" note={r.fwd_episodes ? "Too few buys with a +24h sample." : "No buy of it measured forward yet."} />
        : <span>{r.fwd_hit_rate_24h.toFixed(0)}% <span className="muted">of {num(r.fwd_episodes ?? 0)}</span></span>) },
    { key: "fwd_med", label: "Forward median +24h", abbr: "Fwd med +24h", align: "right",
      orderKey: "fwd_median_24h_pct",
      hint: m.fwd_median_24h_pct ?? "Median return 24h after its buys, over the buys with a +24h sample.",
      cell: (r) => (r.fwd_median_24h_pct == null
        ? <DataState state="unknown" note="No buy with a +24h sample." />
        : <span className={r.fwd_median_24h_pct >= 0 ? "ok" : "bad"}>{pct(r.fwd_median_24h_pct)}</span>) },
    { key: "fwd_mfe", label: "Forward max favourable excursion", abbr: "Fwd MFE", align: "right",
      hint: m.fwd_median_mfe_pct ?? "Median best sampled price within 24h of its buys.",
      cell: (r) => (r.fwd_median_mfe_pct == null
        ? <DataState state="unknown" note="No snapshot in the 24h after any buy." />
        : pct(r.fwd_median_mfe_pct)) },
    { key: "fwd_follow", label: "Followability +5m", abbr: "Follow +5m", align: "right",
      hint: m.fwd_follow_5m ?? "Median share of the wallet's sampled move still ahead of somebody buying 5 minutes later. Often unknown: snapshots are ~30 min apart.",
      cell: (r) => (r.fwd_follow_5m == null
        ? <DataState state="unknown" note="No snapshot near +5m after a buy that went up; sampling is ~30 min." />
        : `${Math.round(r.fwd_follow_5m * 100)}%`) },
    { key: "confidence", label: "Confidence",
      hint: m.data_confidence ?? "How much of the record could be read: INSUFFICIENT, PARTIAL, MEASURED, VERIFIED.",
      cell: (r) => (
        <VerdictChip label="Data confidence" state={r.data_confidence}
                     tone={QUALITY_TONES.confidence[r.data_confidence ?? ""]} />
      ) },
    { key: "trades", label: "Trades", align: "right", orderKey: "trades", hint: m.trades,
      cell: (r) => <span>{num(r.trades)} <span className="muted">{r.buys}b/{r.sells}s</span></span> },
    { key: "capital", label: "Capital", align: "right", orderKey: "capital_usd",
      hint: m.capital_usd,
      cell: (r) => (r.capital_usd == null ? <span className="muted">no priced buys</span> : usd(r.capital_usd)) },
    { key: "open", label: "Open positions", abbr: "Open", align: "right", orderKey: "open_positions",
      hint: m.open_positions,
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

  // Twenty-odd columns: every one is shown, and the chooser lets a reader
  // trim them for this browser. Identity and the row's controls stay.
  const choice = useColumnChoice<Column<Row>>(
    "top-wallets", columns, () => true,
    (c) => c.key === "wallet" || c.key === "actions",
  );
  const gate = live.data?.evidence_gate;
  const uni = live.data?.universe;

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief). The page's name is
          the registry's (nav.ts): "Top traders" now means only a play's top
          30 (the 2026-10-09 brief). ONE line of purpose, the method one
          hover away, the ONE live pill. */}
      <PageHeader
        purpose="What wallets made or lost, per period, from the RayTrack ledger."
        // The early-entries caveat floated as a line between the tiles and
        // the table; it is method, so it is here, one hover away.
        note="With the quality engine's verdicts beside each. Sorted over every matching wallet — not just this page. No combined score: behaviour, category and evidence are filters here. Early entries are not ranked: the ledger does not yet hold each token's launch time beside each buy."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />
      <StaleNote reads={[{ what: "the top wallets", ...live }]} />

      <div className="filters wrap">
        <Tabs value={String(f.period)} onChange={(v) => set("period", v)} options={periods} />
        {/* "history": the leaderboard is the ledger's P&L over the trades a
            history read stored -- every chain with a history provider. */}
        <ChainTabs feature="history" value={String(f.chain)}
                   onChange={(v) => set("chain", v)} />
        <div className="filter-row">
          <label>Sort</label>
          <select value={String(f.order_by)} aria-label="Sort by"
                  onChange={(e) => set2(e.target.value, "desc")}>
            {SORTS.filter(([k]) => sortable.includes(k)).map(([k, l]) => (
              <option key={k} value={k}>{l}</option>
            ))}
          </select>
          <label title="Trades a wallet needs in the period to be listed">Min trades</label>
          <select value={String(f.min_sample)} onChange={(e) => set("min_sample", e.target.value)}>
            {FLOORS.map((v) => <option key={v} value={v}>≥ {v}</option>)}
          </select>
          <label className="check" title={gate?.note ?? "Wallets past the evidence gate are listed first, so a tiny sample cannot outrank a tested one."}>
            <input type="checkbox" checked={!!f.evidence_gate}
                   onChange={(e) => set("evidence_gate", e.target.checked)} />
            Evidence gate{gate?.gate ? ` (${gate.gate.toLowerCase()}+ first)` : ""}
          </label>
          <label className="check" title="Exchanges, routers and machinery are left out of the ranking by default — never deleted. Tick to list them, each marked with its reason.">
            <input type="checkbox" checked={!!f.include_excluded}
                   onChange={(e) => set("include_excluded", e.target.checked)} />
            Show infrastructure{uni?.excluded_infrastructure ? ` (${num(uni.excluded_infrastructure)})` : ""}
          </label>
          <label className="check" title="Wallets seen for less than the period, shown with their real span">
            <input type="checkbox" checked={!!f.include_partial}
                   onChange={(e) => set("include_partial", e.target.checked)} />
            Include partial periods
          </label>
        </div>
        {/* SECTION 35: behaviour, category (rich, whale, ...) and the
            evidence floor are FILTERS of this one list rather than pages
            of their own -- applied on the server before the sort, sent to
            the export, and each option a value the engine produces. The
            follow verdict appears only once some row carries one: a select
            whose every option matches nothing is a control that cannot
            fire. */}
        <div className="filter-row compact-selects">
          <label htmlFor="tw-evidence">Evidence ≥</label>
          <select id="tw-evidence" value={String(f.min_evidence)}
                  onChange={(e) => set("min_evidence", e.target.value)}>
            <option value="">any</option>
            {(vocab.evidence_states?.length ? vocab.evidence_states : EVIDENCE)
              .filter((s) => s !== "NEW" && s !== "INSUFFICIENT")
              .map((s) => <option key={s} value={s}>{word(s)}</option>)}
          </select>
          <label htmlFor="tw-behaviour">Behaviour</label>
          <select id="tw-behaviour" value={String(f.behaviour)}
                  onChange={(e) => set("behaviour", e.target.value)}>
            <option value="">any</option>
            {(vocab.behaviours ?? []).filter((b) => b !== "UNKNOWN")
              .map((b) => <option key={b} value={b}>{word(b)}</option>)}
          </select>
          <label htmlFor="tw-category">Category</label>
          <select id="tw-category" value={String(f.characteristic)}
                  onChange={(e) => set("characteristic", e.target.value)}>
            <option value="">any</option>
            {(vocab.characteristics ?? ["DORMANT", "FRESHIE", "WHALE", "RICH"])
              .map((c) => <option key={c} value={c}>{word(c)}</option>)}
          </select>
          {(!!vocab.follow_states?.length || !!f.follow) && (
            <>
              <label htmlFor="tw-follow">Follow</label>
              <select id="tw-follow" value={String(f.follow)}
                      onChange={(e) => set("follow", e.target.value)}>
                <option value="">any</option>
                {(vocab.follow_states ?? []).map((s) => (
                  <option key={s} value={s}>{word(s)}</option>
                ))}
              </select>
            </>
          )}
        </div>
      </div>

      {/* The shared tiles (the 2026-10-14 UX brief): the figure, then ONE
          line of what it was counted from; six balance without a hole. */}
      {live.data?.summary && (
        <SummaryRow label="The leaderboard at a glance">
          <SummaryTile label="Wallets listed" value={num(live.data.summary.wallets)}
                basis={`${num(live.data.summary.measured)} with a measured P&L in this period`} />
          <SummaryTile label="Past the gate" value={num(gate?.passed)} tone="ok"
                basis={gate?.applied ? `evidence ${gate.gate.toLowerCase()} or better, listed first` : "gate off: raw sort"} />
          <SummaryTile label="In profit" value={num(live.data.summary.in_profit)} tone="ok" />
          <SummaryTile label="In loss" value={num(live.data.summary.in_loss)} tone="bad" />
          <SummaryTile label="Combined P&L"
                value={<Metric value={live.data.summary.total_pnl_usd}
                               missing="not_measured" format={(v) => usd(v)} />}
                basis="realised plus unrealised, over every listed wallet with a measured P&L" />
          <SummaryTile label="Capital deployed"
                value={live.data.summary.capital_usd != null ? usd(live.data.summary.capital_usd) : "no priced buys"}
                basis="priced buys in the period" />
        </SummaryRow>
      )}

      <Panel
        title={`${num(live.data?.total)} wallets`}
        note={uni?.note}
        actions={<>
          {builtAt ? (
            <Prov source={source} at={builtAt}
                  method="Every figure is the ledger's own: one replay per wallet feeds every period, cached ten minutes."
                  basis={uni?.note}>
              <span className="muted small">built {ago(builtAt)} ago</span>
            </Prov>
          ) : null}
          {/* THE PAGE'S OWN FILTERS, minus paging: the file is what
              MATCHED, not the rows that happened to be on screen. Same
              reader both ends, so the two cannot disagree -- and the
              gate and the infrastructure toggle travel too. */}
          <ColumnChooser choice={choice} />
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
        <Body live={live} rows={8} what="the leaderboard"
              empty="No wallet has enough recorded trades in this period yet."
              checked="every wallet's ledger over this period, with the filters above"
              why="The ledger fills as alerts land and backfills run.">
          {(d) => (
            <DataTable
              rows={d.rows}
              columns={choice.visible}
              dense
              rowKey={(r) => `${r.chain}:${r.wallet}`}
              onRow={(r) => peek("wallet", r.chain, r.wallet)}
              serverSort={{
                by: String(f.order_by),
                dir: f.order_dir === "asc" ? "asc" : "desc",
                keys: d.sortable ?? [],
                set: (by, dir) => set2(by, dir),
              }}
              note={gate?.applied
                ? `${gate.note} An unmeasured value sorts last in either direction — it is not the smallest value.`
                : "Raw sort, evidence gate off. An unmeasured value sorts last in either direction — it is not the smallest value."}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

// Dormant intelligence: the /dormantlist question, asked of the whole record.
//
// The Telegram command answers for one room and one live watch. This answers
// for everything RayTrack has ever judged, and keeps answering after the token
// is unwatched — which is why the download button belongs here.
//
// The rule this page exists to make visible: **an old timestamp is not
// dormancy.** Every row carries the wallet's own median gap beside the current
// one, the ratio between them, and how many trades happened during the
// supposed quiet period. A wallet that kept trading is shown as what it is
// rather than quietly dropped, because "we checked and it was not dormant" is
// a finding and an empty row is not.

import { Column, DataTable, ScoreChip } from "../components/DataTable";
import ChainTabs from "../components/ChainTabs";
import { Segmented } from "../components/Segmented";
import Pager from "../components/Pager";
import ClearFilters from "../components/ClearFilters";
import DormantCohorts from "../components/DormantCohorts";
import DormantSplit from "../components/DormantSplit";
import WalletSetTable from "../components/WalletSetTable";
import { usePeek } from "../components/QuickView";
import { SavedViews } from "../components/Workspace";
import { ExportMenu, WalletActions } from "../components/WalletActions";
import { download } from "../lib/api";
import { filterParams } from "../lib/intel";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, StaleNote, Tabs, TokenLink, WalletLink,
  ago, num, pct, stamp, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { useUrlFilters, useUrlNumber, useUrlState } from "../lib/urlstate";

// Part 18's presets. Each writes a filter the SERVER applies: a gap preset is
// `min_gap_days`, a confidence preset is `verified_only` or `min_confidence`.
const GAPS: [string, string][] = [["", "ANY"], ["7", "7D+"], ["30", "30D+"],
  ["90", "90D+"], ["180", "180D+"], ["365", "1Y+"]];
/** HIGH is a stricter floor than VERIFIED, and says its number. */
const HIGH_CONFIDENCE = "90";
const PAGE = 150;
const FILTER_KEYS = ["chain", "min_confidence", "min_gap_days", "min_signal",
                     "min_buy_usd", "classification", "verified_only"] as const;

interface Row {
  chain: string;
  wallet: string;
  token: string;
  symbol: string | null;
  observed_at: number;
  alert_id: number | null;
  alert_type: string | null;
  signal_score: number | null;
  buy_usd: number | null;
  worth_usd: number | null;
  wallet_worth: number | null;
  worth_kind: string | null;
  dormancy_confidence: number | null;
  dormancy_class: string | null;
  dormancy_verdict: string | null;
  verdict_derived?: boolean;
  verified: boolean;
  why: string;
  gap_days: number | null;
  gap_median_days: number | null;
  gap_max_days: number | null;
  gap_ratio: number | null;
  trades_in_gap: number | null;
  active_days_90d: number | null;
  wallet_quality: number | null;
  buy_significance: number | null;
  peak_roi_pct: number | null;
  max_drawdown_pct: number | null;
  trust_score: number | null;
  smart_money_score: number | null;
  bot_score: number | null;
  discovery_value: number | null;
  status: string;
  wallet_data_quality: string | null;
}

interface Summary {
  sightings: number;
  wallets: number;
  tokens: number;
  verified: number;
  longest_gap_days: number | null;
  most_unusual_ratio: number | null;
  avg_confidence: number | null;
  bought_usd: number | null;
  by_class: Record<string, number>;
  /** Every class in the window, computed WITHOUT the class filter, so
   *  choosing one does not erase the others. */
  classes?: string[];
  verified_from: number;
}

interface Payload {
  rows: Row[];
  total: number;
  order_by: string;
  order_dir?: "asc" | "desc";
  /** The order_by keys the DATABASE accepts, served with the rows. */
  sortable?: string[];
  note: string;
  verified_from: number;
  summary: Summary;
}

const ORDERS: [string, string][] = [
  ["confidence", "Dormancy confidence"],
  ["gap", "Longest gap"],
  ["unusual", "Most unusual vs its own history"],
  ["performance", "Best performing after"],
  ["buy", "Biggest re-entry"],
  ["signal", "Signal score"],
  ["quality", "Wallet quality"],
  ["worth", "Wallet worth"],
  ["discovery", "Discovery value"],
  ["recent", "Most recent"],
];

const empty = {
  chain: "",
  min_confidence: "",
  min_gap_days: "",
  min_signal: "",
  min_buy_usd: "",
  classification: "",
  verified_only: false,
  exclude_bots: true,
  order_by: "confidence",
  order_dir: "desc",
};

function Gap({ r }: { r: Row }) {
  if (r.gap_days == null) return <span className="muted">—</span>;
  return (
    <span className="chip-hover">
      <b>{r.gap_days.toFixed(0)}d</b>
      <span className="hover-card">
        <span className="hc-line">+ {r.why}</span>
        {r.gap_median_days != null && (
          <span className="hc-line">
            + its own median gap is {r.gap_median_days.toFixed(1)}d, longest{" "}
            {r.gap_max_days?.toFixed(0) ?? "—"}d
          </span>
        )}
        {r.trades_in_gap ? (
          <span className="hc-line caution">
            ! it traded {r.trades_in_gap}× during the gap
          </span>
        ) : null}
      </span>
    </span>
  );
}

export default function Dormant() {
  const [, peek] = usePeek();
  const [f, setF] = useUrlFilters(empty);
  const [offset, setOffset] = useUrlNumber("offset", 0);
  // Part 27. The default answers three questions -- who woke up, how long
  // were they gone, what did they do -- in seven columns. The rest of the
  // evidence the scorer judged on is one switch away, not the first screen.
  const [cols, setCols] = useUrlState<"answer" | "evidence">(
    "cols", "answer", ["answer", "evidence"]);

  // Part 89: the sightings list, or a cohort of dormant WALLETS built from
  // their graded re-entries. The sightings list stops polling while a cohort
  // is open -- one clock per thing on screen.
  // `view` is in KEEPS_PAGE for pages where it restyles the same rows.
  // Here it swaps the sightings list for a cohort list -- a different row
  // set entirely -- so it names the pager it invalidates. The
  // `setOffset(0)` on the tab handler was a second same-tick write from
  // the stale URL and never survived.
  // Section 21 adds the SPLIT: `proven` (good / proven dormants) and
  // `unproven` (bad / unproven), a classification of every dormant wallet
  // with the evidence that decided it. Classification only -- nothing on
  // either tab can delete or retire a wallet.
  // `classified` (section 36): the wallets whose stored verdict is DORMANT,
  // the exact set the Wallets overview's Dormant tile counts and opens.
  const [view, setView] = useUrlState<string>(
    "view", "sightings",
    ["sightings", "proven", "unproven", "best", "good", "bad", "all",
     "classified"],
    ["offset"]);
  const split = view === "proven" || view === "unproven";
  const query = { ...f, limit: PAGE, offset };
  const live = useLive<Payload>(`/intel/dormant?${filterParams(query)}`, {
    skip: view !== "sightings",
    interval: REFRESH.slow,
    isEmpty: (d) => !(d as Payload).rows?.length,
  });
  const s = live.data?.summary;
  // The tiles wait for the FIRST answer with a skeleton (SummaryTile).
  const waiting = live.data === null && !live.error;

  // ONE write each: `useUrlFilters` clears the offset itself, so a
  // `setOffset(0)` beside it was a second same-tick write from the stale URL.
  const set = (k: string, v: unknown) => setF((old) => ({ ...old, [k]: v }));
  // Order and direction move together in ONE update. Two calls to `set` in
  // the same tick would both compute from the params of the last render, and
  // the second would land without the first -- the same-tick trap in
  // CLAUDE.md, which is why `useUrlFilters` clears the offset itself.
  const set2 = (by: string, dir: "asc" | "desc") =>
    setF((old) => ({ ...old, order_by: by, order_dir: dir }));

  const columns: Column<Row>[] = [
    {
      key: "wallet",
      label: "Wallet",
      sticky: true,
      cell: (r) => (
        <span>
          <WalletLink chain={r.chain} address={r.wallet} from="dormant" /> <Chain chain={r.chain} />
        </span>
      ),
      sort: (r) => r.wallet,
    },
    {
      key: "confidence",
      orderKey: "confidence",
      label: "Dormancy",
      align: "right",
      hint: "The bot's own confidence AT ALERT TIME that the gap was real dormancy. Never recomputed.",
      cell: (r) => (
        <span>
          <ScoreChip
            value={r.dormancy_confidence}
            lines={[r.why]}
            cautions={r.trades_in_gap ? [`traded ${r.trades_in_gap}× during the gap`] : []}
          />
          {r.verified && <Badge tone="ok">verified</Badge>}
        </span>
      ),
      sort: (r) => r.dormancy_confidence,
    },
    {
      key: "verdict",
      label: "Verdict",
      cell: (r) => (
        <Badge
          tone={r.dormancy_verdict === "verified" ? "ok"
            : r.dormancy_verdict === "probable" ? "warn" : "muted"}
          title={r.verdict_derived
            ? "derived from the stored confidence — this row predates the verdict column"
            : "as recorded at alert time"}
        >
          {r.dormancy_verdict ?? "unknown"}
        </Badge>
      ),
      sort: (r) => r.dormancy_verdict,
    },
    {
      key: "gap",
      orderKey: "gap",
      label: "Gap",
      align: "right",
      hint: "Current quiet period. Hover for the wallet's own usual gap.",
      cell: (r) => <Gap r={r} />,
      sort: (r) => r.gap_days,
    },
    {
      key: "ratio",
      orderKey: "unusual",
      label: "vs median",
      align: "right",
      hint: "How unusual this gap is against the wallet's OWN history. This is the number that matters, not the raw duration.",
      cell: (r) =>
        r.gap_ratio == null ? <span className="muted">—</span>
          : <b className={r.gap_ratio >= 3 ? "ok" : ""}>{r.gap_ratio.toFixed(1)}×</b>,
      sort: (r) => r.gap_ratio,
    },
    {
      key: "trades_in_gap",
      label: "Traded in gap",
      align: "right",
      hint: "Anything above zero undermines the dormancy claim, and is shown rather than hidden.",
      cell: (r) =>
        r.trades_in_gap == null ? <span className="muted">—</span>
          : r.trades_in_gap > 0 ? <span className="bad">{r.trades_in_gap}</span>
            : <span className="ok">0</span>,
      sort: (r) => r.trades_in_gap,
    },
    {
      key: "token",
      label: "Woke on",
      cell: (r) => <TokenLink chain={r.chain} token={r.token} symbol={r.symbol} />,
    },
    {
      key: "buy_usd",
      orderKey: "buy",
      label: "Re-entry",
      align: "right",
      cell: (r) => usd(r.buy_usd),
      sort: (r) => r.buy_usd,
    },
    {
      key: "buy_significance",
      label: "Buy sig",
      align: "right",
      cell: (r) => <ScoreChip value={r.buy_significance} />,
      sort: (r) => r.buy_significance,
    },
    {
      key: "signal_score",
      orderKey: "signal",
      label: "Signal",
      align: "right",
      cell: (r) => <ScoreChip value={r.signal_score} />,
      sort: (r) => r.signal_score,
    },
    {
      key: "wallet_quality",
      orderKey: "quality",
      label: "Quality",
      align: "right",
      cell: (r) => <ScoreChip value={r.wallet_quality} />,
      sort: (r) => r.wallet_quality,
    },
    {
      key: "trust_score",
      label: "Trust",
      align: "right",
      cell: (r) => <ScoreChip value={r.trust_score} />,
      sort: (r) => r.trust_score,
    },
    {
      key: "peak_roi_pct",
      orderKey: "performance",
      label: "Peak after",
      align: "right",
      hint: "What the token did after this alert — the outcome of believing it.",
      cell: (r) =>
        r.peak_roi_pct == null ? <span className="muted">pending</span>
          : <span className={r.peak_roi_pct >= 0 ? "ok" : "bad"}>{pct(r.peak_roi_pct)}</span>,
      sort: (r) => r.peak_roi_pct,
    },
    {
      key: "wallet_worth",
      orderKey: "worth",
      label: "Worth",
      align: "right",
      cell: (r) => usd(r.wallet_worth ?? r.worth_usd),
      sort: (r) => r.wallet_worth ?? r.worth_usd,
    },
    {
      key: "observed_at",
      orderKey: "recent",
      label: "Seen",
      align: "right",
      cell: (r) => <span title={stamp(r.observed_at)}>{ago(r.observed_at)} ago</span>,
      sort: (r) => r.observed_at,
    },
    {
      key: "actions",
      label: "",
      cell: (r) => (
        <WalletActions chain={r.chain} address={r.wallet}
                       status={r.status as never} onDone={live.reload} />
      ),
    },
  ];

  const ANSWER = ["wallet", "token", "gap", "confidence", "buy_usd",
                  "signal_score", "peak_roi_pct", "observed_at", "actions"];
  // §7, composed with the answer/evidence preset rather than stacked on top of
  // it: the preset is the BASELINE and a tick is an override, resolved by one
  // function. Two controls that each filtered the list independently would be
  // two things deciding what is on screen.
  const choice = useColumnChoice<Column<Row>>(
    "dormant",
    columns,
    (c) => (cols === "answer" ? ANSWER.includes(c.key) : true),
    (c) => c.key === "wallet" || c.key === "actions",
  );
  const shown = choice.visible;

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): ONE line of
          purpose, the method one hover away, and the live pill of the
          sightings read while that tab is open (the other tabs' lists carry
          their own). */}
      <PageHeader
        purpose="Wallets that woke after a long silence: how sure RayTrack is, what they spent, what came next."
        // Classified's list blurb was a second floating line: it is the
        // note's end on that tab.
        note={`Every gap is judged against the wallet's OWN trading rhythm, never a fixed number of days. Sightings are the alert judge's, one per alert; the other tabs are the system's intelligence watch over stored verdicts — not anybody's tracked wallets.${view === "classified" ? " Classified: each row is a stored verdict marked DORMANT — quiet now against its own trading rhythm, or carrying a stored dormancy label. Classified, never deleted or retired." : ""}`}
        meta={view === "sightings"
          ? <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                     cause={live.cause} />
          : undefined}
      />
      {view === "sightings" && <StaleNote reads={[{ what: "the dormant sightings", ...live }]} />}

      <div className="filters wrap">
        <Tabs value={view} onChange={setView}
              options={[["sightings", "Sightings"], ["proven", "Good / Proven dormants"],
                        ["unproven", "Bad / Unproven dormants"], ["best", "Best"], ["good", "Good"],
                        ["bad", "Bad"], ["all", "All wallets"], ["classified", "Classified"]]} />
        {view !== "sightings" && (
          <span className="note">System intelligence watch — not anybody's tracked wallets.</span>
        )}
        {/* "quality": the population and its sides include dormancy a
            stored verdict found in recorded trades (`dormant_first_at`),
            so they reach every chain a history read serves -- unlike the
            sightings below, which only the alert judge writes. */}
        {view !== "sightings" && view !== "classified" && (
          <ChainTabs feature="quality" value={String(f.chain)}
                     onChange={(v) => set("chain", v)} />
        )}
      </div>

      {view === "classified" ? (
        <WalletSetTable
          label="DORMANT"
          title="Dormant wallets"
          from="dormant"
        />
      ) : split ? (
        <DormantSplit side={view as "proven" | "unproven"} chain={String(f.chain || "")} />
      ) : view !== "sightings" ? (
        <DormantCohorts cohort={view} chain={String(f.chain || "")} />
      ) : (
      <>
      {/* The shared tiles (the 2026-10-14 UX brief): each figure, then ONE
          line of what it was counted from; a skeleton until the first
          answer, a dash -- never 0 -- after a failed one. */}
      <SummaryRow label="Dormant sightings at a glance">
        <SummaryTile label="Sightings" value={num(s?.sightings)} loading={waiting}
              basis={`${num(s?.wallets)} wallets across ${num(s?.tokens)} tokens`} />
        <SummaryTile label="Verified" value={num(s?.verified)} tone="ok" loading={waiting}
              basis={`confidence ≥ ${s?.verified_from ?? 75} — the scorer believed the gap`} />
        <SummaryTile label="Longest gap" loading={waiting}
              value={s?.longest_gap_days != null ? `${s.longest_gap_days.toFixed(0)}d` : "—"} />
        <SummaryTile label="Most unusual" loading={waiting}
              value={s?.most_unusual_ratio != null ? `${s.most_unusual_ratio.toFixed(1)}×` : "—"}
              basis="the biggest jump against a wallet's own median" />
        <SummaryTile label="Average confidence" loading={waiting}
              value={s?.avg_confidence != null ? s.avg_confidence.toFixed(0) : "—"} />
        <SummaryTile label="Re-entry capital" value={usd(s?.bought_usd ?? null)} loading={waiting}
              basis="what these wallets spent waking up" />
      </SummaryRow>

      <div className="filters">
       <div className="filter-row">
        {/* "alert_signals": a DORMANT sighting is the alert judge reading a
            buyer's history on the alert path, which no explorer serves on
            BNB or Robinhood -- hidden there, named with the server's why. */}
        <ChainTabs feature="alert_signals" value={String(f.chain)}
                   onChange={(v) => set("chain", v)} />
        <span className="spacer" />
        <SavedViews page="dormant" />
        <ExportMenu
          label="Export"
          run={(fmt) => {
            const p = filterParams({ ...f, fmt });
            p.delete("limit");
            p.delete("offset");
            return download(`/intel/dormant/export?${p}`);
          }}
        />
       </div>
       <div className="filter-row">
        <label>Gap</label>
        <div className="tabs" role="tablist" aria-label="Gap">
          {GAPS.map(([v, l]) => (
            <button key={l} className={String(f.min_gap_days) === v ? "active" : ""}
                    onClick={() => set("min_gap_days", v)}>{l}</button>
          ))}
        </div>
        <label>Confidence</label>
        <div className="tabs" role="tablist" aria-label="Confidence">
          <button className={!f.verified_only && !f.min_confidence ? "active" : ""}
                  onClick={() => setF((o) => ({ ...o, verified_only: false, min_confidence: "" }))}>ANY</button>
          <button className={f.verified_only && String(f.min_confidence) !== HIGH_CONFIDENCE ? "active" : ""}
                  title={`the scorer rated the gap ${s?.verified_from ?? 75}+`}
                  onClick={() => setF((o) => ({ ...o, verified_only: true, min_confidence: "" }))}>VERIFIED</button>
          <button className={String(f.min_confidence) === HIGH_CONFIDENCE ? "active" : ""}
                  title={`confidence ${HIGH_CONFIDENCE}+`}
                  onClick={() => setF((o) => ({ ...o, verified_only: true, min_confidence: HIGH_CONFIDENCE }))}>HIGH</button>
        </div>
       </div>
       <div className="filter-row">
        <ClearFilters keys={FILTER_KEYS} labels={{ min_gap_days: "gap ≥ days",
          min_confidence: "confidence ≥", min_signal: "signal ≥", min_buy_usd: "re-entry ≥ $",
          verified_only: "verified" }} />
        <label>Sort</label>
        <select value={f.order_by} onChange={(e) => set("order_by", e.target.value)}>
          {ORDERS.map(([k, l]) => (
            <option key={k} value={k}>{l}</option>
          ))}
        </select>
        <label>Class</label>
        {/* `classes`, NOT `by_class`. The breakdown describes what is
            currently SHOWN, so feeding the dropdown from it meant picking
            a class erased every other option and the only way back was
            Clear. `classes` is the same list computed without the class
            filter applied. */}
        <select value={f.classification}
                onChange={(e) => set("classification", e.target.value)}>
          <option value="">any</option>
          {(s?.classes ?? Object.keys(s?.by_class ?? {})).map((k) => (
            <option key={k} value={k}>{k.replace(/_/g, " ")}</option>
          ))}
        </select>

        <label className="check">
          <input type="checkbox" checked={!f.exclude_bots}
                 onChange={(e) => set("exclude_bots", !e.target.checked)} />
          Show bots
        </label>
       </div>
       <div className="filter-row">
        <label>Min confidence</label>
        <input type="number" min={0} max={100} style={{ width: 70 }}
               value={f.min_confidence}
               onChange={(e) => set("min_confidence", e.target.value)} />
        <label>Min gap (days)</label>
        <input type="number" min={0} style={{ width: 70 }} value={f.min_gap_days}
               onChange={(e) => set("min_gap_days", e.target.value)} />
        <label>Min signal</label>
        <input type="number" min={0} max={100} style={{ width: 70 }}
               value={f.min_signal}
               onChange={(e) => set("min_signal", e.target.value)} />
        <label>Min re-entry $</label>
        <input type="number" min={0} style={{ width: 90 }} value={f.min_buy_usd}
               onChange={(e) => set("min_buy_usd", e.target.value)} />
        <button className="ghost tiny"
                onClick={() => setF({ ...empty })}>
          Clear all
        </button>
        <span className="spacer" />
        <Segmented label="Show" value={cols}
                   onChange={(v) => setCols(v as "answer" | "evidence")}
                   options={[["answer", "Who woke up"], ["evidence", "All evidence"]]} />
        <ColumnChooser choice={choice} />
       </div>
      </div>

      <Panel
        title={`${num(live.data?.total)} dormant sightings match`}
        note={live.data?.note}
        actions={<Pager offset={offset} limit={PAGE}
                        total={live.data?.total ?? null} onOffset={setOffset} />}
      >
        <Body
          live={live}
          what="the dormant sightings"
          empty="No dormant sighting matches."
          checked="every dormancy sighting the alert judge wrote, with the filters above"
          why="A sighting is written when an alert fires with a gap the scorer could assess, so the list fills in as alerts land."
        >
          {(d) => (
            <DataTable
              rows={d.rows}
              columns={shown}
              dense
              rowKey={(r) => `${r.chain}:${r.wallet}:${r.alert_id}`}
              onRow={(r) => peek("wallet", r.chain, r.wallet)}
              serverSort={{
                by: String(f.order_by),
                dir: f.order_dir === "asc" ? "asc" : "desc",
                keys: d.sortable ?? [],
                set: (by, dir) => set2(by, dir),
              }}
              note="One row per sighting — the same wallet waking on three tokens is three findings."
            />
          )}
        </Body>
      </Panel>
      </>
      )}
    </>
  );
}

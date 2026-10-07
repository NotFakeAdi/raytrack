// The wallet database: filtered, ranked, selectable, exportable.
//
// Three things this page has to get right, and they are all the same thing.
//
// **The count is about the filter, not the page.** "42 wallets match" comes
// from a COUNT over the same WHERE the rows came from. A page-size count is
// how somebody exports 50 of 4,000 and does not find out for a month.
//
// **The export is the filter.** The download buttons send the identical
// parameters to `/intel/export`, which ends in the identical `leaderboard`
// call. §25 is satisfied structurally rather than by two functions agreeing.
//
// **Bots are hidden, not deleted.** Default on, one toggle away, and a wallet
// with no automation score is shown — unscored is not the same as clean.

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Column, DataTable, ScoreChip } from "../components/DataTable";
import { SavedViews } from "../components/Workspace";
import { ExportMenu, WalletRowActions } from "../components/WalletActions";
import DiscoveredWallets from "../components/DiscoveredWallets";
import { ApiError, api } from "../lib/api";
import {
  Leaderboard,
  ORDERS,
  SOURCES,
  STATUSES,
  Status,
  WalletRow,
  exportWallets,
  filterParams,
} from "../lib/intel";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { REFRESH, type Live, useLive } from "../lib/refresh";
import { Link } from "react-router-dom";
import {
  Badge, Body, Chain, Freshly, Panel, StaleNote, Stat, Table, Tabs, WalletLink, Worth,
  ago, num, pct, usd,
} from "../lib/ui";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { usePeek } from "../components/QuickView";
import { useUrlFilters, useUrlNumber, useUrlState } from "../lib/urlstate";
import { Segmented } from "../components/Segmented";

// Part 16's behaviours. Each is a RANKING -- a server-side ordering with its
// own sample floor -- so a behaviour opens that ranking rather than pretending
// to be a column filter on this table, which the store does not hold.
const BEHAVIOURS: [string, string][] = [
  ["dormant", "DORMANT"], ["early", "EARLY"], ["dca", "DCA"],
  ["profit_takers", "PROFIT TAKER"], ["smart_money", "SMART MONEY"], ["fresh", "FRESH"],
];
const STATUS_TABS: [string, string][] = [
  ["", "All"], ["OBSERVED", "Observed"], ["INTERESTING", "Interesting"],
  ["CANDIDATE", "Candidate"], ["REVIEWED", "Approved"], ["WATCHER", "Watcher"],
  ["TRACKED", "Tracked"], ["IGNORED", "Ignored"], ["SNOOZED", "Snoozed"],
];
/** Part 19's WHALE: the same $100k floor the alert judge uses (audit/classify). */
const WHALE_USD = "100000";
const FILTER_KEYS = ["chain", "status", "tracked", "source", "search", "min_observations",
  "min_tokens", "min_signal", "min_discovery", "max_bot", "quality", "min_worth"] as const;

const PAGE = 100;

// §13. Dense exposes the columns a researcher wants and a scanner does not.
// Stored per browser, not per account: it is a preference about this screen on
// this monitor, and syncing it would be a setting nobody asked for.
type Density = "compact" | "normal" | "dense";
const DENSITY_KEY = "raytrack.wallets.density";

function loadDensity(): Density {
  try {
    const v = localStorage.getItem(DENSITY_KEY);
    if (v === "compact" || v === "normal" || v === "dense") return v;
  } catch {
    /* private mode; the default is fine */
  }
  return "normal";
}

interface RankRow {
  chain: string; wallet: string; metric: number | null; sample: number | null;
}
interface RankBatch {
  rankings: Record<string, { rows: RankRow[]; meta?: { error?: string } }>;
}

/** The four strips above the table, in ONE request. §3 and the dashboard
 *  rule "a new poll on a page is a new clock": each strip used to own a
 *  `useLive` on the per-kind ranking route, so this page opened with four
 *  reads of one table under four cache keys the store cannot fold. The
 *  batch route below runs the same four queries server-side.
 *
 *  Written without a quoted path on purpose: the test that checks every
 *  route the app calls exists scans these files for one, and it cannot
 *  tell a sentence about a path from a call to it. */
const STRIP_KINDS = ["discovery", "early", "dormant", "profit_takers"];

/** The ranking strips above the table (§3). Each links to its full page. */
function RankStrip({
  title,
  kind,
  note,
  format,
  live,
}: {
  title: string;
  kind: string;
  note: string;
  format: (v: number | null) => React.ReactNode;
  live: Live<RankBatch>;
}) {
  // The batch answers for every kind at once, so the empty state is this
  // strip's own: a sibling having rows does not mean this one does.
  const slot = live.data?.rankings?.[kind];
  const rows = slot?.rows ?? [];
  const strip: Live<RankBatch> = {
    ...live,
    state: live.state === "live" && !rows.length ? "empty" : live.state,
  };
  return (
    <Panel title={title} note={note}
           actions={<Link to="/admin/rankings">all →</Link>}>
      <Body live={strip} empty={slot?.meta?.error
        ?? "Nothing clears this ranking's floor yet."}>
        {() => (
          <Table
            dense
            head={["Wallet", "", "n"]}
            rows={rows.map((r) => [
              <WalletLink chain={r.chain} address={r.wallet} />,
              format(r.metric),
              <span className="sample">{num(r.sample)}</span>,
            ])}
          />
        )}
      </Body>
    </Panel>
  );
}

interface Overview {
  ok?: boolean;
  observed: number;
  evidence: { by_state: Record<string, number>; measured: number; proven: number;
              notable: number; examined: number; qualified: number;
              complete: boolean; note: string };
  characteristics: { dormant: number; freshie: number; whale: number; rich: number;
                     examined: number; of: number; complete: boolean; note: string };
  built_at: number;
}

/**
 * The counts above both views: wallets per evidence state and per
 * characteristic, counted by the SERVER from the quality engine
 * (`/intel/top-wallets/overview`) -- never by fetching every row here. A
 * count over a partial universe is printed as a floor ("≥"), with the
 * universe in its hint.
 */
function WalletsOverview({ chain }: { chain: string }) {
  const q = chain ? `?chain=${encodeURIComponent(chain)}` : "";
  const ov = useLive<Overview>(`/intel/top-wallets/overview${q}`,
                               { interval: REFRESH.slow });
  const floor = (complete: boolean | undefined, n: number | undefined) =>
    n == null ? "—" : `${complete ? "" : "≥ "}${num(n)}`;
  return (
    <>
      <StaleNote reads={[{ what: "the wallet overview", ...ov }]} />
      <Body live={ov} rows={2}>
        {(d) => {
          const e = d.evidence;
          const c = d.characteristics;
          return (
            <>
              <div className="stats overview-tiles">
                <Stat label="Observed" value={num(d.observed)}
                      hint="every wallet recorded, kept forever"
                      to="/admin/wallets?view=all" />
                <Stat label="Measured" value={floor(e.complete, e.measured)} tone="ok"
                      hint="evidence MEASURED or better"
                      to="/admin/top-wallets?period=all&order_by=consistency" />
                <Stat label="Proven" value={floor(e.complete, e.proven)} tone="ok"
                      hint="evidence PROVEN or better"
                      to="/admin/top-wallets?period=all&order_by=consistency" />
                <Stat label="Notable" value={floor(e.complete, e.notable)} tone="ok"
                      hint="evidence NOTABLE"
                      to="/admin/top-wallets?period=all&order_by=consistency" />
                <Stat label="Dormant" value={floor(c.complete, c.dormant)}
                      hint="quiet against their own rhythm"
                      to="/admin/dormant?view=proven" />
                <Stat label="Freshies" value={floor(c.complete, c.freshie)}
                      hint="bought early in their own life" />
                <Stat label="Whales" value={floor(c.complete, c.whale)}
                      hint="$100K+, largest known figure"
                      to={`/admin/wallets?view=all&min_worth=${WHALE_USD}`} />
                <Stat label="Rich" value={floor(c.complete, c.rich)}
                      hint="$20K–$100K, largest known figure" />
              </div>
              {/* What each half examined, said once rather than on every tile. */}
              <p className="muted small overview-note">
                Evidence: {e.note} Characteristics: {c.note}
              </p>
            </>
          );
        }}
      </Body>
    </>
  );
}

const emptyFilters = {
  chain: "",
  status: "",
  source: "",
  search: "",
  min_observations: "",
  min_tokens: "",
  min_signal: "",
  min_discovery: "",
  max_bot: "",
  quality: "",
  min_worth: "",
  tracked: false,
  since_ts: "",
  until_ts: "",
  exclude_bots: true,
  // Most recently observed first. It opened ranked by the Discovery score,
  // which says how useful a wallet has been to US -- read at the top of an
  // inventory, it looked like "the best wallets", which it is not.
  order_by: "recent",
  order_dir: "desc",
};

export default function Wallets() {
  const nav = useNavigate();
  const [, peek] = usePeek();
  // Filters and page in the URL; see useUrlFilters for why a filter change
  // clears the offset by itself.
  const [f, setF] = useUrlFilters(emptyFilters);
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [bulk, setBulk] = useState<string | null>(null);
  const [bulkMsg, setBulkMsg] = useState<string | null>(null);
  // Part 38. Two of the bulk moves need a second click: WATCHER starts
  // recurring checks on every wallet selected, and IGNORED takes wallets out
  // of every suggestion list -- both easy to do to forty wallets by accident.
  const [arming, setArming] = useState<string | null>(null);
  const [density, setDensity] = useState<Density>(loadDensity);
  // .172: the default view is the top wallets Discovery kept; the full
  // inventory -- every wallet ever glimpsed, mostly one sighting and
  // dashes -- is one click away and stops polling while it is not shown.
  const [view, setView] = useUrlState<string>("view", "discovered", ["discovered", "all"]);

  // SKIPPED ON THE DEFAULT VIEW, where nothing renders it. The six Stats
  // these numbers fill live inside `view === "all"`, and this polled every
  // two minutes regardless -- a clock running for a panel that is not on
  // screen, on the view the page opens with. The same rule the list below
  // already follows.
  const counts = useLive<{ wallets: number; scored: number; watchers: number;
                           bots: number; discovered_24h: number;
                           assessed?: number; with_trades?: number;
                           measured_plus?: number;
                           history_never_read?: number | null;
                           status: Record<string, number> }>(
    "/intel/counts", { interval: 120, skip: view !== "all" });

  // ONE read for the four Highlights strips, on the one view that renders
  // them. Four `useLive` calls inside `RankStrip` meant four requests,
  // four authentications and four cache entries for four queries over the
  // same table -- and the shared store folds readers of one PATH, so
  // there was nothing for it to fold.
  const strips = useLive<RankBatch>(
    `/intel/rankings/top?kinds=${STRIP_KINDS.join(",")}&limit=5`,
    { interval: REFRESH.slow, skip: view !== "all" });

  // The search box's own state, written to the URL after a pause. See the
  // input below; `Tokens.tsx` does the same thing for the same reason.
  const [typedSearch, setTypedSearch] = useState(String(f.search ?? ""));
  useEffect(() => setTypedSearch(String(f.search ?? "")), [f.search]);
  useEffect(() => {
    if (typedSearch === String(f.search ?? "")) return;
    const t = window.setTimeout(() => set("search", typedSearch), 350);
    return () => window.clearTimeout(t);
    // `set` is stable for a given key; listing it would re-arm on every
    // render and defeat the debounce.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [typedSearch, f.search]);

  const query = { ...f, limit: PAGE, offset };
  const live = useLive<Leaderboard>(`/intel/wallets?${filterParams(query)}`, {
    skip: view !== "all",
    interval: 60,
    isEmpty: (d) => !(d as Leaderboard).rows?.length,
  });
  // Only once the server has answered. Greying the controls out while
  // the first request is still in flight would be a claim about the
  // data made before reading any.
  const botDead = live.data ? live.data.bot_scored === false : false;

  // One write: `useUrlFilters` drops the offset itself (dashboard.md).
  const set = (k: string, v: unknown) => setF((old) => ({ ...old, [k]: v }));

  const key = (w: WalletRow) => `${w.chain}:${w.address}`;
  const togglePick = (k: string, on: boolean) =>
    setPicked((s) => {
      const next = new Set(s);
      if (on) next.add(k);
      else next.delete(k);
      return next;
    });

  const runBulk = async (status: Status) => {
    setBulk(status);
    setBulkMsg(null);
    try {
      const res = await api.post<{ changed: number; failed: unknown[] }>(
        "/intel/bulk/status",
        {
          status,
          wallets: [...picked].map((k) => {
            const [chain, ...rest] = k.split(":");
            return { chain, address: rest.join(":") };
          }),
        },
      );
      // The server reports per-wallet outcomes and so does this. A bulk action
      // that half worked and says "done" is worse than one that failed.
      setBulkMsg(
        `${res.changed} moved to ${status}` +
          (res.failed.length ? ` · ${res.failed.length} could not be` : ""),
      );
      setPicked(new Set());
      live.reload();
    } catch (e) {
      setBulkMsg(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBulk(null);
    }
  };

  // Which columns each density earns. Compact is for scanning a list; dense is
  // for deciding something. Padding alone would be a smaller font, not a more
  // useful screen.
  const LEVEL: Record<string, number> = { compact: 0, normal: 1, dense: 2 };
  const shown = (need: Density) => LEVEL[density] >= LEVEL[need];

  const all: (Column<WalletRow> & { need?: Density })[] = [
    {
      key: "address",
      label: "Wallet",
      cell: (w) => (
        <span>
          <WalletLink chain={w.chain} address={w.address} /> <Chain chain={w.chain} />
        </span>
      ),
      sort: (w) => w.address,
    },
    {
      key: "status",
      orderKey: "status",
      label: "Status",
      hint: "OBSERVED is the default and is not stored — absence of a row means it.",
      cell: (w) => (
        <Badge
          tone={
            w.status === "WATCHER"
              ? "ok"
              : w.status === "IGNORED"
                ? "muted"
                : w.status === "CANDIDATE"
                  ? "warn"
                  : "info"
          }
        >
          {w.status.toLowerCase()}
        </Badge>
      ),
      sort: (w) => w.status,
    },
    {
      key: "discovery_value",
      orderKey: "discovery",
      label: "Discovery",
      align: "right",
      hint: "How much this wallet has been worth to US — not how good a trader it is.",
      cell: (w) => (
        <ScoreChip
          value={w.discovery_value}
          lines={[
            `${w.discovery_count ?? 0} sightings across ${w.unique_tokens ?? 0} tokens`,
            `best signal ${w.best_signal?.toFixed(0) ?? "—"}`,
            `average signal ${w.avg_signal?.toFixed(0) ?? "—"}`,
          ]}
          absent="fewer than 3 sightings, or not scored yet"
        />
      ),
      sort: (w) => w.discovery_value,
    },
    {
      key: "signals",
      orderKey: "signals",
      label: "Signals",
      align: "right",
      cell: (w) => (
        <span>
          {num(w.discovery_count)}
          <em className="muted small"> /{num(w.unique_tokens)}t</em>
        </span>
      ),
      sort: (w) => w.discovery_count,
    },
    {
      key: "best_signal",
      orderKey: "best_signal",
      label: "Best",
      align: "right",
      cell: (w) => <ScoreChip value={w.best_signal} />,
      sort: (w) => w.best_signal,
    },
    {
      key: "smart_money_score",
      orderKey: "smart_money",
      label: "Smart $",
      align: "right",
      need: "normal",
      cell: (w) => <ScoreChip value={w.smart_money_score} />,
      sort: (w) => w.smart_money_score,
    },
    {
      key: "bot_score",
      orderKey: "bot",
      label: "Bot",
      align: "right",
      hint: "Automation. High is not bad — it means the buy says less about anyone's conviction.",
      cell: (w) => <ScoreChip value={w.bot_score} good={101} poor={-1} />,
      sort: (w) => w.bot_score,
    },
    {
      key: "worth_usd",
      orderKey: "worth",
      label: "Worth",
      align: "right",
      cell: (w) => (
        <Worth usd={w.worth_usd} kind={w.worth_kind} />
      ),
      sort: (w) => w.worth_usd,
    },
    {
      key: "observed_capital",
      orderKey: "capital",
      label: "Observed $",
      align: "right",
      need: "normal",
      hint: "What we have actually watched this wallet spend.",
      cell: (w) => usd(w.observed_capital),
      sort: (w) => w.observed_capital,
    },
    {
      key: "last_observed_ts",
      orderKey: "recent",
      label: "Last seen",
      align: "right",
      cell: (w) => (w.last_observed_ts ? `${ago(w.last_observed_ts)} ago` : "—"),
      sort: (w) => w.last_observed_ts,
    },
    {
      key: "tx_count",
      label: "Txs",
      align: "right",
      need: "dense",
      hint: "Transaction history we hold. 'at least' means the explorer stopped paging.",
      cell: (w) =>
        w.tx_count == null ? <span className="muted">—</span> : (
          <span title={w.tx_count_exact ? "exact" : "a floor, not a count"}>
            {num(w.tx_count)}{w.tx_count_exact ? "" : "+"}
          </span>
        ),
      sort: (w) => w.tx_count,
    },
    {
      key: "data_quality",
      label: "Data",
      need: "dense",
      cell: (w) => (
        <span className="muted small">{w.data_quality ?? w.quality ?? "—"}</span>
      ),
      sort: (w) => w.data_quality ?? w.quality,
    },
    {
      key: "first_observed_ts",
      orderKey: "discovered",
      label: "Found",
      align: "right",
      need: "dense",
      cell: (w) =>
        w.first_observed_ts ? `${ago(w.first_observed_ts)} ago` : "—",
      sort: (w) => w.first_observed_ts,
    },
    {
      key: "actions",
      label: "",
      cell: (w) => (
        <WalletRowActions
          chain={w.chain}
          address={w.address}
          status={w.status}
          onDone={live.reload}
        />
      ),
    },
  ];

  // Density chooses the baseline; the COLUMNS control overrides it per column
  // and remembers that for this browser. One resolved set, one place deciding.
  const choice = useColumnChoice<Column<WalletRow> & { need?: Density }>(
    "wallets",
    all,
    (c) => !c.need || shown(c.need),
    // Identity and the row's own controls are not negotiable: a table whose
    // rows cannot be identified or acted on is not a shorter table, it is a
    // broken one.
    (c) => c.key === "address" || c.key === "actions",
  );
  const columns: Column<WalletRow>[] = choice.visible;
  const total = live.data?.total ?? 0;
  const st = counts.data?.status ?? {};

  return (
    <>
      <div className="page-head">
        <h1>Wallets</h1>
        <span className="sub">
          The inventory: every wallet RayTrack has observed, kept forever. Being listed is not a
          qualification — judge a wallet by its measured columns (Top Wallets ranks by P&amp;L;
          Discovery shows why a scan surfaced one).
        </span>
        <span className="spacer" />
        {view === "all" && <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />}
      </div>
      {view === "all" && <StaleNote reads={[{ what: "the wallet database", ...live }]} />}

      <WalletsOverview chain={String(f.chain || "")} />

      <div className="filters wrap">
        <Tabs value={view} onChange={(v) => setView(v)}
              options={[["discovered", "Top wallets from Discovery"], ["all", "All observed"]]} />
        {/* THE CHAIN CONTROL BELONGS TO BOTH VIEWS. `DiscoveredWallets`
            takes a `chain` and forwards it to its own query, and the
            only ChainTabs on this page sat inside the `all` branch -- so
            on the view the page OPENS with, the filter existed, was sent
            to the server, and could only ever be set by hand-editing the
            URL. A control the page depends on and does not offer. */}
        {view === "discovered" && (
          <ChainTabs value={String(f.chain)} onChange={(v) => set("chain", v)} />
        )}
      </div>
      {view === "discovered" ? <DiscoveredWallets chain={String(f.chain || "")} /> : (
      <>

      <div className="stats">
        <Stat label="Observed" value={num(counts.data?.wallets)} big
              hint={`${num(counts.data?.discovered_24h)} found in the last 24h`} />
        <Stat label="Candidates" big value={num(counts.data ? (st.CANDIDATE ?? 0) : null)}
              to="/admin/candidates" hint="suggested, awaiting your call" />
        <Stat label="Watchers" big value={num(counts.data?.watchers)}
              to="/admin/watchers" hint="under ongoing watch" />
        <Stat label="Interesting" big value={num(counts.data ? (st.INTERESTING ?? 0) : null)}
              to="/admin/wallets?status=INTERESTING" hint="flagged by a person" />
        {/* THE QUALITY ENGINE'S COVERAGE. This tile counted the older
            discovery value ("needs 3 sightings") under the word SCORED, so
            it read as wallets scored while almost none had a verdict. A
            wallet with no recorded trade has nothing to judge until its
            history is read, which the hint says rather than hides. */}
        <Stat label="Assessed" big value={num(counts.data?.assessed ?? null)}
              to="/admin/top-wallets"
              hint={counts.data?.assessed == null
                ? "not measured yet"
                : `${num(counts.data?.measured_plus ?? null)} measured or better · `
                  + `${num(counts.data?.with_trades ?? null)} have trades · `
                  + `${num(counts.data?.history_never_read ?? null)} SOL awaiting history`} />
        <Stat label="Machines" big value={num(counts.data?.bots)}
              hint="60+ on automation, hidden by default" />
      </div>

      {/* Part 19's grouped sections: four questions, four short lists. Each
          is its own ranking with its own floor, and links to the full one. */}
      <div className="section-head"><h2>Highlights</h2><span className="spacer" />
        <Link to="/admin/rankings">all rankings →</Link></div>
      <div className="grid four">
        <RankStrip title="Top discovery" kind="discovery" live={strips}
                   note="Worth to us, not trading skill."
                   format={(v) => <ScoreChip value={v} />} />
        <RankStrip title="Best early buyers" kind="early" live={strips}
                   note="Average peak AFTER we saw them enter. The wallet's own page carries a median."
                   format={(v) => (v == null ? <span className="muted">—</span>
                     : <b className="ok">{pct(v)}</b>)} />
        <RankStrip title="Dormant re-entry" kind="dormant" live={strips}
                   note="The bot's own confidence at the time."
                   format={(v) => <ScoreChip value={v} />} />
        <RankStrip title="Profit takers" kind="profit_takers" live={strips}
                   note="Realised only, over positions that closed."
                   format={(v) => (
                     <b className={(v ?? 0) >= 0 ? "ok" : "bad"}>{usd(v)}</b>
                   )} />
      </div>

      <div className="section-head" style={{ marginTop: 18 }}><h2>Wallet database</h2></div>
      <div className="filters">
        <div className="filter-row">
          <ChainTabs value={String(f.chain)} onChange={(v) => set("chain", v)} />
          {/* DEBOUNCED, like the Tokens search. This wrote the URL on
              every keystroke, and the URL is what `useLive` keys on -- so
              typing a 44-character Solana address was 44 requests to
              `/intel/wallets`, each one a leading-wildcard LIKE over the
              wallet table, and the first 43 were thrown away. The typed
              value stays local until the typing stops. */}
          <input
            placeholder="Address contains…"
            aria-label="Search wallets"
            value={typedSearch}
            onChange={(e) => setTypedSearch(e.target.value)}
            style={{ minWidth: 220 }}
          />
          <span className="spacer" />
          <SavedViews page="wallets" />
          <ExportMenu label="Export" run={(fmt) => exportWallets(f, fmt)} />
        </div>
        <div className="filter-row">
          <Segmented label="Status"
                     value={f.tracked ? "TRACKED" : String(f.status)}
                     onChange={(k) => setF((o) => ({ ...o, status: k === "TRACKED" ? "" : k,
                                                    tracked: k === "TRACKED" }))}
                     options={STATUS_TABS.filter(([k]) => !k || k === "TRACKED"
                       || (STATUSES as readonly string[]).includes(k))} />
        </div>
        <div className="filter-row">
          <span className="filter-group">
            <label>Behaviour</label>
            <span className="tabs">
              {BEHAVIOURS.map(([k, l]) => (
                <Link key={k} to={`/admin/rankings?ranking=${k}${f.chain ? `&chain=${f.chain}` : ""}`}
                      className="button-link" style={{ height: 28, border: 0, background: "none" }}
                      title="Opens the ranking for this behaviour, with its sample floor enforced">
                  {l}
                </Link>
              ))}
              <button className={f.min_worth === WHALE_USD ? "active" : ""}
                      title="Wallets with a stored worth of $100k or more — the whale floor the alert judge uses"
                      onClick={() => set("min_worth", f.min_worth === WHALE_USD ? "" : WHALE_USD)}>
                WHALE
              </button>
              {/* OFF WHEN NOTHING SCORES IT. All three automation
                  controls rest on wallet_scores kind='bot', and the
                  function that would write those has no callers -- so
                  sorting by it returned the default order and hiding
                  by it hid nothing. The server says whether a score
                  has ever been written, so these come back by
                  themselves the day one does. */}
              <button disabled={botDead}
                      className={!f.exclude_bots && f.order_by === "bot" ? "active" : ""}
                      title={botDead ? live.data?.bot_note
                                     : "Show automated wallets, most automated first"}
                      onClick={() => setF((o) => ({ ...o, exclude_bots: false, order_by: "bot", order_dir: "desc" }))}>
                AUTOMATED
              </button>
            </span>
          </span>
          <Segmented label="Data quality" value={String(f.quality)}
                     onChange={(v) => set("quality", v)}
                     title="How much of the record behind a wallet's scores could be read"
                     options={[["", "Any"], ["ok", "Verified"], ["partial", "Partial"],
                               ["thin", "Insufficient"]]} />
        </div>
        <div className="filter-row">
          <span className="filter-group">
            <label>Found via</label>
            <select value={f.source} onChange={(e) => set("source", e.target.value)}>
              <option value="">any</option>
              {SOURCES.map((x) => (
                <option key={x} value={x}>{x.toLowerCase()}</option>
              ))}
            </select>
          </span>
          <span className="filter-group">
            <label>Sort</label>
            <select value={f.order_by} onChange={(e) => set("order_by", e.target.value)}>
              {ORDERS.map(([k, l]) => (
                <option key={k} value={k}>{l}</option>
              ))}
            </select>
          </span>
          <span className="filter-group">
            <label title="Minimum times we have seen it">Signals ≥</label>
            <input type="number" min={0} style={{ width: 64 }} value={f.min_observations}
                   onChange={(e) => set("min_observations", e.target.value)} />
          </span>
          <span className="filter-group">
            <label>Tokens ≥</label>
            <input type="number" min={0} style={{ width: 64 }} value={f.min_tokens}
                   onChange={(e) => set("min_tokens", e.target.value)} />
          </span>
          <span className="filter-group">
            <label>Best signal ≥</label>
            <input type="number" min={0} max={100} style={{ width: 64 }} value={f.min_signal}
                   onChange={(e) => set("min_signal", e.target.value)} />
          </span>
          <span className="filter-group">
            <label>Discovery ≥</label>
            <input type="number" min={0} max={100} style={{ width: 64 }} value={f.min_discovery}
                   onChange={(e) => set("min_discovery", e.target.value)} />
          </span>
          <label className={botDead ? "check muted" : "check"}
                 title={live.data?.bot_note}>
            <input type="checkbox" disabled={botDead}
                   checked={!f.exclude_bots}
                   onChange={(e) => set("exclude_bots", !e.target.checked)} />
            Show bots
          </label>
          <span className="filter-group">
            <label className={botDead ? "muted" : undefined}>Bot ≤</label>
            <input type="number" min={0} max={100} style={{ width: 64 }}
                   disabled={botDead}
                   title={botDead ? live.data?.bot_note
                          : "Hide anything scoring above this on automation. Blank uses the default of 60."}
                   value={f.max_bot} onChange={(e) => set("max_bot", e.target.value)} />
          </span>
          {botDead && (
            <span className="muted small">{live.data?.bot_note}</span>
          )}
        </div>
        <div className="filter-row">
          <ClearFilters keys={FILTER_KEYS} labels={{ min_observations: "signals ≥",
            min_tokens: "tokens ≥", min_signal: "best signal ≥", min_discovery: "discovery ≥",
            max_bot: "bot ≤", quality: "data", source: "found via", search: "search",
            min_worth: "whale ≥ $100k" }} />
          <button className="ghost tiny" onClick={() => setF({ ...emptyFilters })}>
            Reset every filter
          </button>
          <span className="spacer" />
          <Segmented
            label="View"
            value={density}
            onChange={(v) => {
              const d = v as Density;
              setDensity(d);
              try {
                localStorage.setItem(DENSITY_KEY, d);
              } catch {
                /* private mode; the choice just does not persist */
              }
            }}
            options={[["compact", "Compact"], ["normal", "Normal"], ["dense", "Dense"]]}
          />
          <ColumnChooser choice={choice} />
        </div>
      </div>

      {picked.size > 0 && (
        <div className="bulk-bar">
          <b>{picked.size} selected</b>
          {(["INTERESTING", "CANDIDATE", "WATCHER", "IGNORED"] as Status[]).map((s) => {
            const guarded = s === "WATCHER" || s === "IGNORED";
            const armed = arming === s;
            return (
              <button
                key={s}
                disabled={bulk !== null}
                className={armed ? "warn-btn" : undefined}
                title={s === "WATCHER"
                  ? "Starts a recurring check on every selected wallet."
                  : s === "IGNORED" ? "Removes every selected wallet from suggestions." : undefined}
                onClick={() => {
                  if (guarded && !armed) { setArming(s); return; }
                  setArming(null);
                  runBulk(s);
                }}
                onBlur={() => armed && setArming(null)}
              >
                {bulk === s ? "…"
                  : armed ? `confirm: mark ${picked.size} ${s.toLowerCase()}`
                    : `mark ${s.toLowerCase()}`}
              </button>
            );
          })}
          <button
            onClick={() => {
              // The selection, as the list shows it. Built from rows this
              // page already holds under the admin login -- no new request,
              // and nothing in it the table did not already display.
              const chosen = (live.data?.rows ?? []).filter((r) =>
                picked.has(`${r.chain}:${r.address}`));
              const cols = ["chain", "address", "status", "discovery_value",
                            "discovery_count", "unique_tokens", "best_signal",
                            "worth_usd", "bot_score", "last_observed_ts"] as const;
              const esc = (v: unknown) => {
                const t = v == null ? "" : String(v);
                return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
              };
              const csv = [cols.join(","),
                ...chosen.map((r) => cols.map((c) => esc(r[c])).join(","))].join("\n");
              const a = document.createElement("a");
              a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
              a.download = `raytrack-selected-wallets-${chosen.length}.csv`;
              a.click();
              URL.revokeObjectURL(a.href);
            }}
            title="The selected rows on this page, as CSV"
          >
            download {picked.size}
          </button>
          <button
            onClick={() => nav(`/admin/compare?w=${[...picked].join(",")}`)}
            disabled={picked.size < 2 || picked.size > 5}
            title="two to five wallets"
          >
            compare {picked.size}
          </button>
          <button className="ghost tiny" onClick={() => setPicked(new Set())}>
            clear
          </button>
          {bulkMsg && <span className="note">{bulkMsg}</span>}
        </div>
      )}

      <Panel
        title={`${num(total)} wallets match`}
        note={live.data?.bot_note}
        actions={<Pager offset={offset} limit={PAGE}
                        total={live.data ? total : null} onOffset={setOffset} />}
      >
        <Body
          live={live}
          empty="No wallet has been observed yet. They arrive as alerts fire."
        >
          {(d) => (
            <DataTable
              rows={d.rows}
              columns={columns}
              dense
              rowKey={key}
              selectable
              selected={picked}
              onSelect={togglePick}
              onRow={(w) => peek("wallet", w.chain, w.address)}
              serverSort={{
                by: String(f.order_by),
                dir: f.order_dir === "asc" ? "asc" : "desc",
                keys: d.sortable ?? [],
                // Through the same setter the dropdown uses, so the header and
                // the filter bar cannot end up describing different orderings.
                set: (by, dir) =>
                  setF((old) => ({ ...old, order_by: by, order_dir: dir })),
              }}
              note="A dash is 'not enough evidence to judge' and sorts as absent, never as zero."
            />
          )}
        </Body>
      </Panel>
      </>
      )}
    </>
  );
}

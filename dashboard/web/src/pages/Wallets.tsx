// ALL WALLETS: every wallet a scan found, then everything ever observed.
//
// The 2026-10-09 brief made this the first of three Wallets tabs (All
// wallets | Good wallets | Tracked). It opens on the wallets a /scan or a
// Discovery run kept -- top holders worth keeping and the top 30 traders --
// each with its verdict (Good / Not good / Not judged yet, and why), filtered
// on the server (`DiscoveredWallets`). The tiles, "Who is good" (a second,
// MEASURED-based meaning of good), the Highlights rankings and the Behaviour
// links went: good has one meaning now, the roster on Good wallets, and
// those reads cost a 200-wallet ledger replay per load. "All observed" stays
// one toggle away. The rest of this note is about that inventory.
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
import { CheckNowButton } from "../components/WalletCheck";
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
import { useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, StaleNote, Tabs,
  WalletLink, Worth, ago, num, usd,
} from "../lib/ui";
import { HeadCount, PageHeader } from "../components/PageHeader";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { usePeek } from "../components/QuickView";
import { useUrlFilters, useUrlNumber, useUrlState } from "../lib/urlstate";
import { Segmented } from "../components/Segmented";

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

/** What the page lists, in full: the header's tooltip. */
const ABOUT = "Found by scans: the top holders a /scan or Discovery run kept, the top traders "
  + "of every token one walked, and every wallet a /watch alert named — once each, every way "
  + "it was found kept on its one row, with whether it is good, not good or not judged yet and "
  + "why. Being listed is not a qualification: Good wallets lists the ones that pass. Opening a "
  + "wallet reads its history if it has not been read. All observed is everything RayTrack has "
  + "ever seen.";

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
  // The chains Found by scans holds rows on, from its own read (undefined
  // until it answers: the strip hides nothing).
  const [listChains, setListChains] = useState<string[] | undefined>(undefined);
  // How many wallets Found by scans holds under its filters (bar the
  // verdict), from its own read: the header's count. Null until known.
  const [found, setFound] = useState<number | null>(null);
  const [bulk, setBulk] = useState<string | null>(null);
  const [bulkMsg, setBulkMsg] = useState<string | null>(null);
  // Part 38. Two of the bulk moves need a second click: WATCHER starts
  // recurring checks on every wallet selected, and IGNORED takes wallets out
  // of every suggestion list -- both easy to do to forty wallets by accident.
  const [arming, setArming] = useState<string | null>(null);
  const [density, setDensity] = useState<Density>(loadDensity);
  // .172: the default view is the wallets scans found; the full inventory
  // -- every wallet ever glimpsed, mostly one sighting and dashes -- is one
  // click away and stops polling while it is not shown. The page itself
  // polls nothing else: no tiles, no rankings (the 2026-10-09 brief), and
  // scoring progress is on /health (`wallet_scoring`).
  const [view, setView] = useUrlState<string>("view", "discovered", ["discovered", "all"]);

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
      sticky: true,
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
  // How many of the folded filters are set: the fold says so, and opens.
  const advanced = [f.min_worth, f.quality, f.source, f.min_observations, f.min_tokens,
                    f.min_signal, f.min_discovery, f.max_bot].filter((v) => !!v).length
    + (f.exclude_bots ? 0 : 1);
  // THE FOLD IS THE USER'S ONCE OPEN (the review, 2026-10-14). It was
  // `open={advanced > 0 || undefined}`: back to 0 set filters, React took
  // the attribute away and the fold snapped shut mid-edit -- WHALE off,
  // or clearing Signals to retype it, closed it and dropped the focus to
  // BODY. Now: open at first when a filter is set, opened by code ONLY
  // when the count goes 0 -> N (a saved view, a URL), never closed by code.
  const [foldOpen, setFoldOpen] = useState(advanced > 0);
  const [foldSeen, setFoldSeen] = useState(advanced);
  if (foldSeen !== advanced) {
    setFoldSeen(advanced);
    if (foldSeen === 0 && advanced > 0) setFoldOpen(true);
  }
  const total = live.data?.total ?? 0;
  const filtered = !!(advanced || f.chain || f.status || f.tracked || f.search);

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the title, ONE line
          of purpose -- the registry's (lib/nav.ts), the same words the
          sidebar and palette use -- the rest one hover away (it was a
          four-line paragraph beside the title), and Run check now as the
          page's one primary action. The live pill is All observed's read;
          Found by scans draws its own list's state in its panel. */}
      {/* THE REDESIGN (the owner's override, 2026-10-15): the band of
          view and chain tabs that sat between the header and the list is
          gone. The view switch is a pill pair in the header's actions,
          beside the one primary action; the count of what the view holds
          sits by the title (`HeadCount`, never a 0 it could not read); the
          chain strip is the first labelled field of the workspace card. */}
      <PageHeader
        title="All wallets"
        note={ABOUT}
        meta={view === "all"
          ? <><HeadCount n={live.data ? total : null} label="match" />
              <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} /></>
          : <HeadCount n={found} label="found" />}
        actions={<Tabs value={view} onChange={(v) => setView(v)}
                       options={[["discovered", "Found by scans"], ["all", "All observed"]]} />}
        // The same Run check now as Good wallets (the 2026-10-10 report).
        // No status read here -- the page keeps its clocks; a press inside
        // the cooldown is told by the server when the next is allowed.
        primary={<CheckNowButton chain={String(f.chain || "")} />}
      />
      {view === "all" && <StaleNote reads={[{ what: "the wallet database", ...live }]} />}

      {/* THE CHAIN CONTROL BELONGS TO BOTH VIEWS. `DiscoveredWallets`
          takes a `chain` and forwards it to its own query, and the only
          ChainTabs on this page sat inside the `all` branch -- so on the
          view the page OPENS with, the filter existed, was sent to the
          server, and could only ever be set by hand-editing the URL. A
          control the page depends on and does not offer. */}
      {/* WHICH CHAINS: "discover". Found by scans lists what a holder
          scan, a Solana top-30 walk or a /watch alert found, and none of
          those reads BNB or Robinhood (no free holder list or wallet
          history; watches there never sweep wallets) -- so those tabs are
          hidden, named in the note with the server's why. */}
      {view === "discovered"
        ? <DiscoveredWallets chain={String(f.chain || "")} onChains={setListChains}
                             onCount={setFound}
                             chainField={
                               <ChainTabs feature="discover" value={String(f.chain)} only={listChains}
                                          onChange={(v) => set("chain", v)} />} /> : (
      <>

      <div className="filters">
        <div className="filter-row">
          {/* "history": every wallet RayTrack observed, whose record is
              what a history read stored -- built on all five chains, marked
              where no provider key is configured. */}
          <ChainTabs feature="history" value={String(f.chain)}
                     onChange={(v) => set("chain", v)} />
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
        {/* THE ADVANCED FILTERS, FOLDED (the 2026-10-14 UX brief: the
            decision first, the rest on demand). Opens by itself when one of
            them becomes set, closes only when the user closes it, and every
            set one is also a removable chip in the row below, so a folded
            filter is never a hidden one. */}
        <details className="more-filters" open={foldOpen}
                 onToggle={(e) => setFoldOpen(e.currentTarget.open)}>
          <summary>More filters{advanced ? ` · ${advanced} set` : ""}</summary>
        <div className="filter-row">
          <span className="filter-group">
            <label>Show</label>
            <span className="tabs">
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
        </details>
        <div className="filter-row">
          <ClearFilters keys={FILTER_KEYS} labels={{ min_observations: "signals ≥",
            min_tokens: "tokens ≥", min_signal: "best signal ≥", min_discovery: "discovery ≥",
            max_bot: "bot ≤", quality: "data", source: "found via", search: "search",
            min_worth: "whale ≥ $100k" }} />
          <button className="ghost tiny" onClick={() => setF({ ...emptyFilters })}>
            Reset every filter
          </button>
          <span className="spacer" />
          {/* Which columns show, NOT row spacing: the admin menu's Row
              density used the same three words for something else. The
              stored values are unchanged. */}
          <Segmented
            label="Columns"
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
            options={[["compact", "Essential"], ["normal", "Standard"], ["dense", "All"]]}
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
        // The count is the header's ("N match"); the panel names the set.
        title="Every observed wallet"
        note={live.data?.bot_note}
        actions={<Pager offset={offset} limit={PAGE}
                        total={live.data ? total : null} onOffset={setOffset} />}
      >
        <Body
          live={live}
          what="the wallet list"
          // The empty block says what was looked at (the 2026-10-14 UX
          // brief): "never observed" was printed under a filter, too.
          // What was looked at, then why, each its own line (the adopt
          // review, 2026-10-15: the reason was packed into "checked").
          empty={filtered ? "No wallet matches these filters." : "No wallet has been observed yet."}
          checked={filtered ? "every observed wallet, with the filters above"
            : "every wallet RayTrack has observed"}
          why={filtered ? undefined : "Wallets arrive as alerts fire."}
        >
          {(d) => (
            <DataTable
              rows={d.rows}
              columns={columns}
              dense
              // Row cards like Found by scans (the redesign, 2026-10-15):
              // the two views of one page read as one system.
              variant="cards"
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

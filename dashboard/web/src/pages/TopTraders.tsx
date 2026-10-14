// Top Traders from Plays (owner sections 6 and 7).
//
// Wallets RayTrack found BECAUSE OF HOW THEY DID ON A SPECIFIC TOKEN: a
// /toptraders walk's best historical traders (not its holders -- the
// wallets that made the most usually SOLD, which a holder list cannot show),
// and a winner's first buyers. Distinct from holders, from generic top
// wallets and from Discovery.
//
// Two questions, kept apart on every row: the PLAY says why RayTrack found
// the wallet (its trades on that token); the VERDICT chips say whether the
// wallet is any good (its own stored record). The rank on a token is never
// the verdict.
//
// The page has three parts: the runner (POST starts a bounded walk; the page
// polls the stored run, and the GET never calls a provider), the wallets that
// repeat across plays, and every play, filtered and paged by the server.

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Column, DataTable } from "../components/DataTable";
import Pager from "../components/Pager";
import { Segmented } from "../components/Segmented";
import { StoredVerdictChips, type StoredVerdict } from "../components/StoredVerdict";
import { WalletRowActions } from "../components/WalletActions";
import { useChainSupport } from "../components/ChainTabs";
import { ApiError, api, download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Freshly, Panel, StaleNote, Stat, TokenLink, WalletLink, ago, num, pct, price, stamp, usd } from "../lib/ui";
import { useUrlNumber, useUrlState } from "../lib/urlstate";

/** The rank's P&L, said apart (the 2026-10-10 report): `total_usd` is what
 *  the walk ranked by -- realised plus the open bag marked at its newest
 *  priced trade -- and `pnl_basis` names which halves it holds. Absent on a
 *  walk stored before, which was ranked by realised alone. */
interface PnlSplit {
  unrealised_usd?: number | null;
  total_usd?: number | null;
  pnl_basis?: "realised" | "unrealised" | "realised+unrealised" | string | null;
  open_unmarked?: boolean;
  unrealised_why?: string | null;
  /** No realised figure is two facts: it never sold ("none"), or it sold
   *  and no sale could be priced ("unknown", with `realised_why`). Absent
   *  on an older walk: `sells` then tells them apart. */
  realised_state?: "realised" | "none" | "unknown" | string | null;
  realised_why?: string | null;
  sells?: number | null;
  /** What the open bag was valued at, and when (the walk's mark). */
  mark_usd?: number | null;
  mark_ts?: number | null;
}

/** Whether a row with no realised figure SOLD -- then its realised result
 *  is unknown, never "nothing realised" (unknown is not zero). */
function realisedUnknown(r: PnlSplit & { realised_usd: number | null }): boolean {
  if (r.realised_usd != null) return false;
  if (r.realised_state) return r.realised_state === "unknown";
  return (r.sells ?? 0) > 0;
}

const REALISED_UNKNOWN_WHY = "it sold, but no sale could be priced against a known cost — realised is unknown, not zero";

/** The realised half when it is blank: never sold, or sold unpriced. */
function NoRealised({ r, none }: { r: PnlSplit & { realised_usd: number | null }; none: string }) {
  return realisedUnknown(r)
    ? <span className="muted" title={r.realised_why ?? REALISED_UNKNOWN_WHY}>realised unknown</span>
    : <span className="muted">{none}</span>;
}

/** "valued at $0.0123 · 10 Oct 14:02": what the open bag was marked at. */
function markTitle(r: PnlSplit): string | undefined {
  if (r.mark_usd == null) return undefined;
  return `open bag valued at ${price(r.mark_usd)} a token${r.mark_ts ? ` (${stamp(r.mark_ts)})` : ""}`;
}

interface Row extends PnlSplit {
  rank: number;
  wallet: string;
  realised_usd: number | null;
  return_pct: number | null;
  invested_usd: number | null;
  proceeds_usd: number | null;
  unbacked_proceeds_usd: number | null;
  avg_entry_usd: number | null;
  avg_exit_usd: number | null;
  buys: number;
  sells: number;
  trades: number;
  first_ts: number | null;
  last_ts: number | null;
  hold_seconds: number | null;
  still_holding: boolean;
  status: string;
  best_trade_usd: number | null;
  worst_trade_usd: number | null;
  priced_trades: number;
  confidence: string;
  unbacked_sells: number;
  /** Entry / exit quality and consistency (section 6). Absent on runs
   *  walked before they existed; null when the read cannot know them. */
  entry_rank?: number | null;
  entry_vs_low?: number | null;
  exit_capture?: number | null;
  consistency?: number | null;
  graded_sales?: number;
  profitable_sales?: number;
  strong?: boolean;
  strong_why?: string[];
  backfill_state?: string | null;
  in_ledger?: boolean;
  ledger_trades?: number;
  evidence_state?: string | null;
  trader_quality?: string | null;
  concerns?: string[];
  characteristics?: string[];
  behaviour?: string | null;
  signal_quality?: string | null;
  wallet_data_confidence?: string | null;
}

interface Coverage {
  signature_calls: number;
  signature_call_budget: number;
  signatures_seen: number;
  transactions_read: number;
  unread_transactions: number;
  parse_calls: number;
  reached_start: boolean;
  more_history: boolean;
  complete: boolean;
  stopped: string | null;
  newest_ts: number | null;
  oldest_ts: number | null;
  slices: { which: string; signatures: number; from_ts: number | null; to_ts: number | null }[];
  trades?: number;
  unpriced_trades?: number;
  traders?: number;
  /** What open bags were valued at: the median of the newest few
   *  real-sized priced trades read (`basis` says which), up to `ts`. */
  mark?: { usd: number; ts: number | null; basis: string; trades?: number;
           min_usd?: number | null; from_ts?: number | null } | null;
  transfers_out?: number;
}

interface Run {
  run_id: number;
  chain: string;
  token: string;
  symbol: string | null;
  status: string;
  state: string | null;
  why: string | null;
  started_at: number | null;
  finished_at: number | null;
  coverage: Coverage | null;
  rows: Row[];
  candidates: number;
  /** This walk's pool: 30, or 100 above a verified $50M market cap
   *  (`pool.why` says which, or why it fell back), and the realised
   *  winners kept beside it, at most `realised_cap`. */
  candidate_cap: number;
  realised_cap?: number | null;
  pool?: { size: number; basis: string; why: string | null } | null;
  measured: number | null;
  /** "total" (realised + open bag) or "realised" (a walk stored before). */
  rank_basis?: string | null;
  realised_count?: number | null;
  marked?: number | null;
  /** The pool: the top `candidate_cap` by total, plus the realised winners
   *  below that cut kept beside them (absent on an older walk). */
  by_total?: number | null;
  realised_extra?: number | null;
  strong?: number | null;
  strong_rule?: { min_return_pct: number; min_invested_usd: number; min_priced_share: number };
  unmeasured: number | null;
  excluded_count: number | null;
  queued: number | null;
  note: string;
  /** .399: the door the walk came through (/scan, Discovery, /toptraders,
   *  Top Traders page) and the Discovery run that asked for it. */
  found_via?: string | null;
  discovery_run_id?: number | null;
}

interface RunList {
  runs: { id: number; chain: string; token: string; symbol: string | null;
          status: string; started_at: number; qualified: number;
          analysed: number; error: string | null;
          found_via?: string | null; discovery_run_id?: number | null }[];
  total: number;
}

/** One `wallet_plays` row (GET /plays). */
interface Play extends PnlSplit {
  id: number;
  chain: string;
  wallet: string;
  nickname?: string | null;
  token: string;
  symbol: string | null;
  source: string;
  source_label?: string;
  role: "trader" | "early_buyer" | string;
  rank: number | null;
  entry_rank: number | null;
  entry_ts: number | null;
  exit_ts: number | null;
  avg_entry_usd: number | null;
  avg_exit_usd: number | null;
  entry_vs_low: number | null;
  exit_capture: number | null;
  invested_usd: number | null;
  realised_usd: number | null;
  return_pct: number | null;
  hold_seconds: number | null;
  still_holding: boolean | null;
  consistency: number | null;
  trades: number | null;
  confidence: string | null;
  strong: boolean;
  /** `open_unmarked`: still holding, no mark -- never valued, or its old
   *  mark retired by a later walk that did not rank it (`unrealised_why`). */
  pnl_state: "measured" | "unrealised_only" | "entry_only" | "open_unmarked" | "unpriced" | string;
  wallet_plays?: number | null;
  found_at: number;
  evidence?: { strong_why?: string[]; milestone?: string;
               /** .399: the walk's door, e.g. "/scan" or "Discovery". */
               found_via?: string; discovery_run_id?: number;
               /** What the open bag was valued at, and when. */
               mark_usd?: number; mark_ts?: number };
  verdict: StoredVerdict | null;
}

interface PlaysPage {
  ok: boolean;
  rows: Play[];
  total: number;
  limit: number;
  offset: number;
  note?: string;
}

/** One wallet with plays on two or more distinct tokens. */
interface Repeat {
  chain: string;
  wallet: string;
  nickname?: string | null;
  plays: number;
  strong_plays: number;
  early_plays: number;
  realised_usd: number | null;
  priced_plays: number;
  invested_usd: number | null;
  median_return_pct: number | null;
  returns_measured: number;
  tokens: { token: string; symbol: string | null; source: string; role: string;
            rank: number | null; entry_rank: number | null;
            realised_usd: number | null; return_pct: number | null;
            strong: boolean }[];
  first_at: number | null;
  last_at: number | null;
  verdict: StoredVerdict | null;
}

interface RepeatPage {
  ok: boolean;
  rows: Repeat[];
  total: number;
  min_plays: number;
  basis: string;
  note?: string;
}

const PAGE = 50;
const REPEAT_PAGE = 25;

function hold(s: number | null | undefined): string {
  if (s == null) return "—";
  if (s >= 86400) return `${Math.round(s / 86400)}d`;
  if (s >= 3600) return `${Math.round(s / 3600)}h`;
  return `${Math.max(1, Math.round(s / 60))}m`;
}

function word(v: string | null | undefined): string {
  return v ? v.replace(/_/g, " ").toLowerCase() : "";
}

/** A money cell: green/red, or the reason it is blank. */
function Money({ v, why }: { v: number | null; why: string }) {
  if (v == null) return <span className="muted">{why}</span>;
  return <span className={v >= 0 ? "ok" : "bad"}>{usd(v)}</span>;
}

/** The rank's P&L: the total it ranked by, then what it is made of --
 *  realised and the open bag, each named. Unrealised is never shown as
 *  realised; a row from before the total leads with its realised. */
function RankPnl({ r }: { r: PnlSplit & { realised_usd: number | null } }) {
  if (r.pnl_basis == null && r.total_usd == null) {
    return <b><Money v={r.realised_usd} why="not measured" /></b>;
  }
  return (
    <span>
      <b><Money v={r.total_usd ?? null} why="not measured" /></b>
      <div className="muted small">
        {r.realised_usd != null ? <>realised {usd(r.realised_usd)}</> : <NoRealised r={r} none="nothing realised" />}
        {r.unrealised_usd != null
          ? <span title={markTitle(r)}> · unrealised {usd(r.unrealised_usd)}</span>
          : r.open_unmarked
            ? <span title={r.unrealised_why ?? undefined}> · open bag not marked</span>
            : null}
      </div>
    </span>
  );
}

/** Entry quality: place among the first buyers and the entry over the low. */
function Entry({ rank, vsLow }: { rank: number | null | undefined; vsLow: number | null | undefined }) {
  if (rank == null && vsLow == null) {
    return <span className="muted" title="The read did not reach the launch, or the entry was unpriced">—</span>;
  }
  return (
    <span title="Its first buy's place among the token's buyers, and its average entry over the lowest price read (1.0x = bought the low)">
      {rank != null ? `#${rank}` : "—"}
      {vsLow != null && <span className="muted"> · {vsLow.toFixed(1)}x low</span>}
    </span>
  );
}

/** Track (the wallet page's tracking form) plus the row's other actions. */
function TrackActions({ chain, wallet }: { chain: string; wallet: string }) {
  const nav = useNavigate();
  return (
    <span className="row-actions" onClick={(e) => e.stopPropagation()}>
      <button className="tiny" title="Track this wallet: the tracking form on its own page"
              onClick={() => nav(`/admin/wallets/${chain}/${wallet}?more=lifecycle`)}>
        track
      </button>
      <WalletRowActions chain={chain} address={wallet} />
    </span>
  );
}

/** Export the WHOLE filtered set the panel shows, not the visible page. */
function ExportButtons({ path }: { path: string }) {
  const [err, setErr] = useState<string | null>(null);
  const run = async (fmt: "xlsx" | "csv") => {
    setErr(null);
    try {
      await download(`${path}&fmt=${fmt}`);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    }
  };
  return (
    <span className="export-menu">
      <span className="export-label">Export</span>
      <button className="ghost tiny" onClick={() => run("xlsx")}>xlsx</button>
      <button className="ghost tiny" onClick={() => run("csv")}>csv</button>
      {err && <span className="action failed">{err.slice(0, 40)}</span>}
    </span>
  );
}

function qs(o: Record<string, string | number | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) {
    if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  }
  return p.toString();
}

// ------------------------------------------------------- repeat traders --

function RepeatTraders() {
  const [minPlays, setMinPlays] = useUrlState<string>("rmin", "2", ["2", "3", "5"], ["roff"]);
  const [basis, setBasis] = useUrlState<string>("rbasis", "notable", ["notable", "all"], ["roff"]);
  const [order, setOrder] = useUrlState<string>("rorder", "plays", ["plays", "realised", "recent"], ["roff"]);
  const [off, setOff] = useUrlNumber("roff", 0);
  const q = qs({ min_plays: minPlays, basis, order });
  const live = useLive<RepeatPage>(`/plays/repeat?${q}&limit=${REPEAT_PAGE}&offset=${off}`, {
    interval: REFRESH.slow,
  });
  const columns: Column<Repeat>[] = [
    { key: "wallet", label: "Wallet",
      cell: (r) => <WalletLink chain={r.chain} address={r.wallet} from="Top Traders from Plays" /> },
    { key: "plays", label: "Plays", align: "right",
      hint: "Distinct tokens it was found on: strong top-trader plays, and early buys of winners.",
      cell: (r) => (
        <span title={`${r.strong_plays} strong top-trader play(s), ${r.early_plays} early buy(s) of a winner`}>
          <b>{num(r.plays)}</b>{" "}
          <span className="muted small">{r.strong_plays}s/{r.early_plays}e</span>
        </span>) },
    { key: "tokens", label: "Tokens",
      cell: (r) => (
        <span className="qchips">
          {r.tokens.slice(0, 6).map((t) => (
            <Badge key={`${t.token}:${t.source}`} tone={t.strong ? "ok" : t.role === "early_buyer" ? "info" : "muted"}
                   title={t.role === "early_buyer"
                     ? `early buyer #${t.entry_rank ?? "?"} of a winner — its P&L there was never priced`
                     : `top trader #${t.rank ?? "?"}${t.realised_usd != null ? `, ${usd(t.realised_usd)}` : ""}${t.return_pct != null ? ` (${pct(t.return_pct)})` : ""}`}>
              {t.symbol ?? t.token.slice(0, 6)}
            </Badge>
          ))}
          {r.tokens.length > 6 && <span className="muted small">+{r.tokens.length - 6}</span>}
        </span>) },
    { key: "realised", label: "Realised (priced plays)", align: "right",
      hint: "Summed over the plays that have a priced result only. An early buy's P&L was never priced: unknown, not $0.",
      cell: (r) => (
        <span>
          <Money v={r.realised_usd} why="no priced play" />{" "}
          <span className="muted small">{r.priced_plays}/{r.plays}</span>
        </span>) },
    { key: "median", label: "Median return", align: "right",
      hint: "Median of the plays that have a return.",
      cell: (r) => (r.median_return_pct == null
        ? <span className="muted">—</span>
        : <span title={`over ${r.returns_measured} play(s)`}>{pct(r.median_return_pct)}</span>) },
    { key: "verdict", label: "Is it good",
      hint: "The wallet's OWN stored record — a separate question from the plays that found it.",
      cell: (r) => <StoredVerdictChips v={r.verdict} /> },
    { key: "last", label: "Last play", align: "right",
      cell: (r) => (r.last_at ? `${ago(r.last_at)} ago` : "—") },
    { key: "act", label: "",
      cell: (r) => <TrackActions chain={r.chain} wallet={r.wallet} /> },
  ];
  return (
    <Panel
      title="Repeat traders across plays"
      note="Wallets found on two or more distinct tokens — the repeatable ones. Realised is summed over priced plays only; the verdict is the wallet's own record."
      actions={<ExportButtons path={`/plays/export?view=repeat&${q}`} />}
    >
      <div className="filters wrap">
        <Segmented label="At least" value={minPlays} onChange={setMinPlays}
                   options={[["2", "2 plays"], ["3", "3 plays"], ["5", "5 plays"]]} />
        <Segmented label="Plays" value={basis} onChange={setBasis}
                   options={[["notable", "strong or early"], ["all", "every recorded play"]]}
                   title="Strong or early: strong top-trader plays and early buys of winners. Every recorded play adds the rest of each /toptraders candidate pool." />
        <Segmented label="Sort" value={order} onChange={setOrder}
                   options={[["plays", "most plays"], ["realised", "realised"], ["recent", "recent"]]} />
      </div>
      <Body live={live} rows={6}>
        {(d) => (
          <>
            <DataTable
              rows={d.rows}
              columns={columns}
              dense
              rowKey={(r) => `${r.chain}:${r.wallet}`}
              empty={`No wallet has ${minPlays}+ ${basis === "notable" ? "strong or early " : ""}plays yet. Plays come from /toptraders walks and from the winner excavation.`}
            />
            <Pager offset={off} limit={REPEAT_PAGE} total={d.total} onOffset={setOff} />
          </>
        )}
      </Body>
    </Panel>
  );
}

// ------------------------------------------------------------ every play --

function PlayList() {
  const [source, setSource] = useUrlState<string>("psrc", "", ["", "TOP_TRADERS", "WINNER_EXCAVATION"]);
  const [basis, setBasis] = useUrlState<string>("pbasis", "notable", ["notable", "all"]);
  const [minRet, setMinRet] = useUrlState<string>("pret", "", ["", "0", "50", "100", "300"]);
  const [order, setOrder] = useUrlState<string>("porder", "recent",
    ["recent", "total", "realised", "return", "size", "hold", "entry", "consistency"]);
  const [token, setToken] = useUrlState<string>("ptok", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  // Typed locally and written after a pause: a filter per keystroke is a
  // request per keystroke.
  const [typed, setTyped] = useState(token);
  useEffect(() => {
    if (typed === token) return;
    const t = window.setTimeout(() => setToken(typed.trim()), 400);
    return () => window.clearTimeout(t);
  }, [typed, token, setToken]);
  const q = qs({ source, basis, min_return: minRet, order, token });
  const live = useLive<PlaysPage>(`/plays?${q}&limit=${PAGE}&offset=${offset}`, {
    interval: REFRESH.slow,
  });
  const columns: Column<Play>[] = [
    { key: "wallet", label: "Wallet",
      cell: (r) => (
        <span>
          <WalletLink chain={r.chain} address={r.wallet} from="Top Traders from Plays" />
          {(r.wallet_plays ?? 0) > 1 && (
            <span className="muted small" title="Distinct tokens this wallet has plays on"> · {r.wallet_plays} plays</span>
          )}
        </span>) },
    { key: "token", label: "Token",
      cell: (r) => <TokenLink chain={r.chain} token={r.token} symbol={r.symbol} /> },
    { key: "source", label: "Found by",
      cell: (r) => (r.role === "early_buyer"
        ? <Badge tone="info" title={r.evidence?.milestone ? `a ${r.evidence.milestone} winner` : "a winner"}>early buyer</Badge>
        : <span>
            <Badge tone={r.strong ? "ok" : "muted"}
                   title={(r.evidence?.strong_why ?? []).join("; ") || undefined}>
              {r.strong ? "strong play" : "top trader"}{r.rank != null ? ` #${r.rank}` : ""}
            </Badge>
            {r.evidence?.found_via && (
              <span className="muted small" title="The walk this play came from was asked for by this"> via {r.evidence.found_via}</span>
            )}
          </span>) },
    { key: "entry", label: "Entry", align: "right",
      cell: (r) => (
        <span>
          <Entry rank={r.entry_rank} vsLow={r.entry_vs_low} />
          {r.entry_ts && <div className="muted small">{stamp(r.entry_ts)}</div>}
        </span>) },
    { key: "exit", label: "Exit", align: "right",
      hint: "Its average exit as a share of the highest price read.",
      cell: (r) => (r.role === "early_buyer"
        ? <span className="muted">not read</span>
        : <span>
            {r.exit_capture != null ? `${r.exit_capture.toFixed(0)}% of high` : <span className="muted">—</span>}
            {r.exit_ts && <div className="muted small">{stamp(r.exit_ts)}</div>}
          </span>) },
    { key: "pnl", label: "PnL $", align: "right",
      hint: "The walk's rank P&L on this token: realised (over the priced share of its sales) plus the open bag at the walk's price, each said apart. An early buy was never priced.",
      cell: (r) => (r.pnl_basis == null && r.total_usd == null
        ? (r.pnl_state === "open_unmarked" && r.realised_usd == null
          ? <span className="muted" title={r.unrealised_why ?? undefined}>open bag not marked</span>
          : <b><Money v={r.realised_usd} why={r.pnl_state === "entry_only" ? "entry only" : "unpriced"} /></b>)
        : <RankPnl r={{ ...r, mark_usd: r.evidence?.mark_usd ?? null, mark_ts: r.evidence?.mark_ts ?? null }} />) },
    { key: "return", label: "Realised return", align: "right",
      cell: (r) => (r.return_pct == null ? <span className="muted">—</span> : pct(r.return_pct)) },
    { key: "hold", label: "Held", align: "right",
      cell: (r) => (r.still_holding ? <span className="muted">holding</span> : hold(r.hold_seconds)) },
    { key: "size", label: "Size", align: "right",
      hint: "Cost of its priced buys on this token.",
      cell: (r) => <Money v={r.invested_usd} why="—" /> },
    { key: "conf", label: "Confidence",
      hint: "How much of its trades on this token carried a price; 'entry only' is an early buy nobody priced.",
      cell: (r) => (r.confidence ? word(r.confidence) : <span className="muted">—</span>) },
    { key: "verdict", label: "Is it good",
      hint: "The wallet's OWN stored record — a separate question from this play.",
      cell: (r) => <StoredVerdictChips v={r.verdict} /> },
  ];
  return (
    <Panel
      title="Every play"
      note={live.data?.note ?? "One row per wallet, token and source."}
      actions={<ExportButtons path={`/plays/export?view=plays&${q}`} />}
    >
      <div className="filters wrap">
        <Segmented label="Found by" value={source} onChange={setSource}
                   options={[["", "all"], ["TOP_TRADERS", "/toptraders"], ["WINNER_EXCAVATION", "winner excavation"]]} />
        <Segmented label="Plays" value={basis} onChange={setBasis}
                   options={[["notable", "strong or early"], ["all", "every recorded play"]]} />
        <Segmented label="Return at least" value={minRet} onChange={setMinRet}
                   options={[["", "any"], ["0", "0%"], ["50", "50%"], ["100", "100%"], ["300", "300%"]]}
                   title="A play with no measured return is unknown: it does not pass a minimum, and is not counted as failing one." />
        <span className="filter-group">
          <label htmlFor="plays-token">Token</label>
          <input id="plays-token" value={typed} placeholder="address or ticker"
                 onChange={(e) => setTyped(e.target.value)} />
        </span>
        <Segmented label="Sort" value={order} onChange={setOrder}
                   options={[["recent", "recent"], ["total", "total PnL"], ["realised", "realised"], ["return", "return"],
                             ["size", "size"], ["entry", "earliest entry"], ["hold", "shortest hold"],
                             ["consistency", "consistency"]]} />
      </div>
      <Body live={live} rows={8}>
        {(d) => (
          <>
            <DataTable
              rows={d.rows}
              columns={columns}
              dense
              rowKey={(r) => String(r.id)}
              empty={basis === "notable"
                ? "No strong or early play matches. 'Every recorded play' adds the rest of each /toptraders pool."
                : "No play matches these filters."}
            />
            <Pager offset={offset} limit={PAGE} total={d.total} onOffset={setOffset} />
          </>
        )}
      </Body>
    </Panel>
  );
}

// ------------------------------------------------------------- the page --

export default function TopTraders() {
  const nav = useNavigate();
  const [runId, setRunId] = useUrlNumber("run", 0);
  const [ca, setCa] = useState("");
  const [fresh, setFresh] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runs = useLive<RunList>("/toptraders/runs?limit=15", {
    interval: REFRESH.slow,
    // Without this the Body's "No top-traders walk has run yet." could never
    // show: an empty list was drawn as an empty table instead.
    isEmpty: (d) => !(d as RunList).runs?.length,
  });
  // Polls quickly only while the walk is running; a finished run is read once
  // and then on the slow tier (its quality columns move as backfills land).
  const [running, setRunning] = useState(false);
  const live = useLive<Run>(`/toptraders/runs/${runId}`, {
    skip: !runId,
    interval: running ? REFRESH.live : REFRESH.slow,
  });
  const isRunning = live.data?.status === "running";
  useEffect(() => { setRunning(isRunning); }, [isRunning]);
  const [exportError, setExportError] = useState<string | null>(null);
  const exportAs = async (fmt: "xlsx" | "csv") => {
    setExportError(null);
    try {
      await download(`/toptraders/runs/${runId}/export?fmt=${fmt}`);
    } catch (e) {
      setExportError(e instanceof ApiError ? e.message : String(e));
    }
  };

  async function start() {
    const token = ca.trim();
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.post<{ run_id: number }>("/toptraders/runs", { token, fresh });
      setRunId(res.run_id);
      runs.reload?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const d = live.data;
  const chain = d?.chain ?? "solana";
  const columns: Column<Row>[] = [
    { key: "rank", label: "#", align: "right", sort: (r) => r.rank, cell: (r) => r.rank },
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => <WalletLink chain={chain} address={r.wallet} from="Top Traders from Plays" /> },
    { key: "pnl", label: "P&L on token", align: "right",
      sort: (r) => r.total_usd ?? r.realised_usd,
      hint: "What the rank used: realised on this token (over the priced share of each sale) plus the open bag at the walk's mark (the median price of its newest few real-sized trades) — each said apart. An open bag with any unpriced cost is not marked; tokens sent away leave the bag.",
      cell: (r) => <RankPnl r={r} /> },
    { key: "realised", label: "Realised", align: "right", sort: (r) => r.realised_usd,
      hint: "Realised P&L on this token only, over the priced share of each sale. 'Realised unknown': it sold, and no sale could be priced — never zero.",
      cell: (r) => (r.realised_usd != null ? <Money v={r.realised_usd} why="—" /> : <NoRealised r={r} none="nothing realised" />) },
    { key: "unrealised", label: "Unrealised", align: "right", sort: (r) => r.unrealised_usd ?? null,
      hint: "The open bag at the walk's mark (the median price of its newest few real-sized trades), minus the cost still in it.",
      cell: (r) => (r.unrealised_usd != null ? <span title={markTitle(r)}><Money v={r.unrealised_usd} why="—" /></span>
        : r.open_unmarked ? <span className="muted" title={r.unrealised_why ?? undefined}>not marked</span>
        : <span className="muted">—</span>) },
    { key: "return", label: "Realised return", align: "right", sort: (r) => r.return_pct,
      hint: "Realised P&L over the cost the priced sales took out of the bag.",
      cell: (r) => (r.return_pct == null ? <span className="muted">—</span> : pct(r.return_pct)) },
    { key: "strong", label: "Play",
      hint: "STRONG: made money by a margin, on a real size, mostly priced. The rank is never the verdict.",
      cell: (r) => (r.strong === undefined
        ? <span className="muted" title="Walked before the strong rule existed">—</span>
        : r.strong
          ? <Badge tone="ok" title={(r.strong_why ?? []).join("; ")}>strong</Badge>
          : <Badge tone="muted" title={(r.strong_why ?? []).join("; ")}>not strong</Badge>) },
    { key: "trades", label: "Trades", align: "right", sort: (r) => r.trades,
      cell: (r) => <span>{num(r.trades)} <span className="muted">{r.buys}b/{r.sells}s</span></span> },
    { key: "size", label: "Bought", align: "right", sort: (r) => r.invested_usd,
      hint: "Cost of the priced buys on this token.",
      cell: (r) => <Money v={r.invested_usd} why="unpriced" /> },
    { key: "entry", label: "Entry / exit", align: "right",
      cell: (r) => <span className="mono">{r.avg_entry_usd == null ? "—" : price(r.avg_entry_usd)} / {r.avg_exit_usd == null ? "—" : price(r.avg_exit_usd)}</span> },
    { key: "entryq", label: "Entry quality", align: "right", sort: (r) => r.entry_rank ?? null,
      hint: "Its first buy's place among the token's buyers (exact only when the read reached the launch), and its entry over the lowest price read.",
      cell: (r) => <Entry rank={r.entry_rank} vsLow={r.entry_vs_low} /> },
    { key: "exitq", label: "Exit quality", align: "right", sort: (r) => r.exit_capture ?? null,
      hint: "Its average exit as a share of the highest price read.",
      cell: (r) => (r.exit_capture == null ? <span className="muted">—</span> : `${r.exit_capture.toFixed(0)}% of high`) },
    { key: "consistency", label: "Consistency", align: "right", sort: (r) => r.consistency ?? null,
      hint: "Its priced sales on this token that made money.",
      cell: (r) => (r.consistency == null
        ? <span className="muted">—</span>
        : <span title={`${r.profitable_sales ?? 0} of ${r.graded_sales ?? 0} priced sales in profit`}>{r.consistency.toFixed(0)}%</span>) },
    { key: "hold", label: "Held", align: "right", sort: (r) => r.hold_seconds,
      cell: (r) => (r.still_holding
        ? <span className="muted">since {r.first_ts ? `${ago(r.first_ts)} ago` : "—"}</span>
        : hold(r.hold_seconds)) },
    { key: "status", label: "Position",
      cell: (r) => (r.still_holding
        ? <Badge tone="warn" title="Within the transactions read">holding</Badge>
        : <Badge tone="ok" title="Within the transactions read">sold out</Badge>) },
    { key: "best", label: "Best / worst sale", align: "right",
      cell: (r) => <span><Money v={r.best_trade_usd} why="—" /> / <Money v={r.worst_trade_usd} why="—" /></span> },
    { key: "conf", label: "Priced", align: "right", sort: (r) => r.priced_trades / Math.max(1, r.trades),
      hint: "How many of its trades on this token carried a price. Unpriced is never counted as $0.",
      cell: (r) => (
        <span title={r.unbacked_sells ? "Sold more than the read window shows it buying: bought earlier, or received by transfer" : undefined}>
          {r.priced_trades}/{r.trades}{r.unbacked_sells ? <sup>*</sup> : null}
        </span>) },
    // The wallet's OWN verdicts, from its ledger -- kept apart from the
    // on-token ranking on purpose. Blank until the ledger has its trades.
    { key: "evidence", label: "Evidence", sort: (r) => r.evidence_state ?? null,
      cell: (r) => (r.in_ledger
        ? word(r.evidence_state)
        : <span className="muted">not in ledger yet</span>) },
    { key: "quality", label: "Quality",
      cell: (r) => (r.in_ledger ? word(r.trader_quality) : <span className="muted">—</span>) },
    { key: "concerns", label: "Concerns",
      cell: (r) => (r.in_ledger && r.concerns?.length
        ? r.concerns.map((c) => <Badge key={c} tone="bad">{word(c)}</Badge>)
        : <span className="muted">—</span>) },
    { key: "behaviour", label: "Behaviour",
      cell: (r) => (r.in_ledger ? word(r.behaviour) : <span className="muted">—</span>) },
    { key: "history", label: "History read",
      hint: "The wallet's own backfill, queued at the discovery priority.",
      cell: (r) => (r.backfill_state ? word(r.backfill_state) : <span className="muted">not queued</span>) },
  ];

  const cov = d?.coverage;
  // WHICH CHAINS A WALK READS, from the server's capability map
  // (`top_traders.supported`, through `/chains`) -- this note was a typed
  // "Solana only" sentence beside the code that decides it. Hidden chains
  // are named with the server's short reason (a long note is an info tip).
  const tt = useChainSupport("top_traders");
  const ttNames = tt.shown.map((c) => c.name).join(", ");
  const ttHidden = tt.hidden.map((c) => c.name).join(", ");
  const ttShort = [...new Set(tt.hidden.map((c) => tt.cell(c)?.short).filter(Boolean))].join("; ");
  const ttNote = !tt.loaded ? undefined
    : `Reads ${ttNames || "no chain"}.`
      + (ttHidden ? ` Not offered: ${ttHidden} — ${ttShort || "no walk path"}.` : "");
  // The walk's own key: a chain it reads, with nothing configured to read it.
  const ttOff = tt.unavailable.length === tt.shown.length && tt.shown.length > 0
    ? tt.unavailable.map((c) => tt.cell(c)?.why).filter(Boolean).join("; ") : "";
  return (
    <>
      <div className="page-head">
        {/* "Top traders" on the Wallets strip again (owner, 2026-10-10: "I
            can't even see top traders list? where is it"). */}
        <h1>Top traders</h1>
        <span className="sub">
          The top traders of every token a /scan, a Discovery run or /toptraders walked (each walk's own pool), ranked
          by total P&amp;L on that token (realised plus the open bag, each shown apart) — sold out or
          still holding, not its holders — and a winner's first buyers. Why a wallet was found is
          kept apart from whether it is good: that comes from its own record (Good wallets).
        </span>
        <span className="spacer" />
        {runId ? <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} /> : null}
      </div>
      {/* A failed refresh keeps the last good read on screen; this says so
          above it, for the open run and for the list of walks. */}
      <StaleNote reads={[...(runId ? [{ what: "this run", ...live }] : []),
                         { what: "the recent walks", ...runs }]} />

      <Panel
        title="Walk a token"
        note={ttNote}
      >
        <div className="discover-input">
          <input
            value={ca}
            aria-label="Token contract address"
            placeholder="Paste a Solana token address to rank its historical traders"
            onChange={(e) => setCa(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") start(); }}
          />
          <label className="check" title="A token walked in the last 30 minutes is shown from the store unless this is ticked">
            <input type="checkbox" checked={fresh} onChange={(e) => setFresh(e.target.checked)} />
            Walk again
          </label>
          <button
            className="primary"
            onClick={() => start()}
            disabled={busy || !ca.trim() || !!ttOff}
            title={busy ? "Starting…" : ttOff ? `Unavailable: ${ttOff}`
              : !ca.trim() ? "Paste a contract address first." : undefined}
          >
            {busy ? "Starting…" : "Find top traders"}
          </button>
        </div>
        {error && <p className="bad small">{error}</p>}
      </Panel>

      {runId ? (
        <Panel
          title={d ? `${d.symbol ?? d.token.slice(0, 8)} — run #${d.run_id}` : `Run #${runId}`}
          note={d?.note}
          actions={d?.rows?.length ? (
            // Two formats, the two the route serves: a button for a format
            // the server would refuse is a control that cannot fire.
            <span className="export-menu">
              <span className="export-label">Export</span>
              <button className="ghost tiny" onClick={() => exportAs("xlsx")}>xlsx</button>
              <button className="ghost tiny" onClick={() => exportAs("csv")}>csv</button>
              {exportError && <span className="action failed">{exportError.slice(0, 40)}</span>}
            </span>
          ) : undefined}
        >
          <Body live={live}>
            {(run) => (
              <>
                {run.found_via && (
                  <p className="muted small" style={{ margin: "0 0 6px" }}>
                    Asked for by <b>{run.found_via}</b>
                    {run.discovery_run_id ? (
                      <> · <a href={`/admin/discovery?run=${run.discovery_run_id}`}
                              onClick={(e) => { e.preventDefault(); nav(`/admin/discovery?run=${run.discovery_run_id}`); }}>
                        Discovery run #{run.discovery_run_id}</a></>
                    ) : null}
                  </p>
                )}
                {run.status === "running" && (
                  <p className="muted">Reading the token's history… this updates by itself.</p>
                )}
                {run.status === "stalled" && (
                  <p className="bad">This walk stopped without finishing. Start it again.</p>
                )}
                {(run.status === "failed" || (run.state && run.state !== "OK" && run.state !== "RUNNING")) && (
                  <p className="bad">
                    The walk failed: {run.why ?? "no reason was recorded"}. A failed read is
                    not a finding — nothing is said about who traded this token.
                  </p>
                )}
                {cov && (
                  <div className="stats" style={{ marginBottom: 12 }}>
                    <Stat label="Transactions read"
                          value={`${num(cov.transactions_read)} of ${num(cov.signatures_seen)}`}
                          hint={`${cov.signature_calls} signature + ${cov.parse_calls} parse calls`} />
                    <Stat label="Walk" value={cov.complete ? "complete" : "partial"}
                          tone={cov.complete ? "ok" : "warn"}
                          hint={cov.complete ? "reached the first trade; every transaction read"
                            : [cov.more_history ? "older history not reached" : "",
                               cov.unread_transactions ? `${num(cov.unread_transactions)} in between not read` : "",
                               cov.stopped ? `stopped: ${cov.stopped}` : ""].filter(Boolean).join("; ")} />
                    <Stat label="Span"
                          value={cov.oldest_ts && cov.newest_ts ? `${stamp(cov.oldest_ts)} → ${stamp(cov.newest_ts)}` : "—"}
                          hint={cov.slices.map((s) => `${s.which}: ${num(s.signatures)}`).join(" · ")} />
                    <Stat label="Trades" value={num(cov.trades ?? null)}
                          hint={`${num(cov.traders ?? null)} wallets · ${num(cov.unpriced_trades ?? null)} unpriced${cov.transfers_out ? ` · ${num(cov.transfers_out)} sends out (not trades; they leave the bag)` : ""}`} />
                    <Stat label="Candidates"
                          value={run.realised_extra
                            ? `${num(run.by_total ?? null)} + ${num(run.realised_extra)}`
                            : `${num(run.candidates)} / ${run.candidate_cap}`}
                          hint={run.rank_basis === "total"
                            ? `${run.pool?.why ? `top ${run.candidate_cap}: ${run.pool.why} · ` : ""}${run.realised_extra ? `the top ${run.candidate_cap} by total P&L, plus ${num(run.realised_extra)} of the top ${run.realised_cap ?? run.candidate_cap} by realised that fell below that cut — a paper gain never pushes out a winner that sold · ` : ""}${num(run.measured)} with a P&L (${num(run.realised_count ?? null)} realised · ${num(run.marked ?? null)} with an open bag marked) · ${num(run.unmeasured)} with neither (counted, not ranked) · ${num(run.excluded_count)} infrastructure left out · ${num(run.queued)} queued for history`
                            : `${num(run.measured)} with a realised result · ${num(run.unmeasured)} without a priced sale · ${num(run.excluded_count)} infrastructure left out · ${num(run.queued)} queued for history`} />
                    <Stat label="Strong plays" value={run.strong == null ? "—" : num(run.strong)}
                          tone={run.strong ? "ok" : undefined}
                          hint={run.strong_rule
                            ? `realised > $0, return ≥ ${run.strong_rule.min_return_pct}%, bought ≥ $${run.strong_rule.min_invested_usd}, ≥ ${Math.round(run.strong_rule.min_priced_share * 100)}% of trades priced`
                            : "walked before the strong rule existed"} />
                  </div>
                )}
                {run.status === "done" && (
                  <DataTable
                    rows={run.rows}
                    columns={columns}
                    dense
                    tableId="top-traders-run"
                    rowKey={(r) => r.wallet}
                    empty={run.rank_basis === "total"
                      ? "No wallet has a realised result or a priced open bag on this token in what was read."
                      : "No wallet has a realised result on this token in what was read."}
                    note={`${run.rank_basis === "total"
                      ? `Ranked by total P&L on this token only: realised plus the open bag valued at ${cov?.mark ? `${price(cov.mark.usd)} a token (${cov.mark.basis}${cov.mark.ts ? `, to ${stamp(cov.mark.ts)}` : ""})` : "the walk's price"}, each shown apart — a paper gain is never counted as realised, and never makes a play strong.${run.by_total != null ? ` The top ${run.realised_cap ?? run.candidate_cap} by realised are kept beside the top ${run.candidate_cap} by total.` : ""}`
                      : "Ranked by realised P&L on this token only (walked before the total)."} A strong play becomes a candidate only when the wallet's own record is measured and not poor. A blank quality column means the wallet's own history has not been read yet — it is queued — not that it is poor.`}
                  />
                )}
              </>
            )}
          </Body>
        </Panel>
      ) : null}

      <RepeatTraders />
      <PlayList />

      <Panel title="Recent walks" note="Every run is also in Scan History, as TOPTRADERS.">
        <Body live={runs} empty="No top-traders walk has run yet.">
          {(l) => (
            <DataTable
              rows={l.runs}
              dense
              rowKey={(r) => String(r.id)}
              onRow={(r) => setRunId(r.id)}
              columns={[
                { key: "id", label: "Run", cell: (r) => `#${r.id}` },
                { key: "token", label: "Token",
                  cell: (r) => <span className="mono">{r.symbol ?? r.token.slice(0, 10)}</span> },
                // .399: a /scan or a Discovery run asks for walks now; a
                // list that could not tell those from a typed /toptraders
                // read as walks nobody asked for.
                { key: "from", label: "From",
                  cell: (r) => (r.found_via
                    ? <Badge tone={r.found_via === "/scan" || r.found_via === "Discovery" ? "info" : "muted"}
                             title={r.discovery_run_id ? `Discovery run #${r.discovery_run_id}` : undefined}>
                        {r.found_via}
                      </Badge>
                    : <span className="muted">—</span>) },
                { key: "status", label: "Status",
                  cell: (r) => (r.status === "done" ? <Badge tone="ok">done</Badge>
                    : r.status === "failed" ? <Badge tone="bad" title={r.error ?? undefined}>failed</Badge>
                    : <Badge tone="warn">{r.status}</Badge>) },
                { key: "qualified", label: "Candidates", align: "right", cell: (r) => num(r.qualified) },
                { key: "started", label: "Started", align: "right",
                  cell: (r) => (r.started_at ? `${ago(r.started_at)} ago` : "—") },
              ]}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

// Top traders: the GOOD wallets RayTrack found among a token's top traders.
//
// The 2026-10-14 report, on a screenshot of this tab with its walk form,
// "Repeat traders across plays" (at least 2 / 3 / 5 plays), "Every play"
// (found by, plays, return at least, token, sort) and "Recent walks": "in
// this category, only show top trader good wallets, not to scan top traders
// ... the dashboard is full of noise ... why would I need 2 plays or 3
// plays? ... I dont want 100 new infos and toggles, keep it very simple."
//
// So the page is ONE table. Every /scan and Discovery run already walks its
// token's top traders (the pool by P&L $ and by P&L % over a cost floor);
// each one's history is read and judged by the ONE quality rule (the
// good-wallet roster). This lists the wallets that passed, best P&L on the
// token first -- read from the roster through `wallet_overview.members`, so
// it can never list a wallet Good wallets does not. Under it, one line of
// honest counts: how many of the top traders are good, not good, or still
// being checked (waiting is never "not good").
//
// Gone from here, not from the product: walking a token is Discovery's
// "Find" (or /scan, /toptraders in Telegram), every walk is in Scan History,
// and the plays and repeat-trader exports keep their routes. An old link to
// a walk (`?run=<id>`) opens that walk's run page.

import { Navigate } from "react-router-dom";
import { Column, DataTable } from "../components/DataTable";
import { TrackButton } from "../components/TrackWalletModal";
import { WalletRowActions } from "../components/WalletActions";
import { NoRecord, type SetRow } from "../components/WalletSetTable";
import { RosterWarnings } from "../components/RosterAction";
import { FullHistoryAction, type FullHistory, type WalkScope } from "../components/FullHistory";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, DataState, Freshly, Prov, StaleNote, TokenLink, WalletLink,
  num, price, stamp, usd,
} from "../lib/ui";
import { useUrlNumber } from "../lib/urlstate";

/** The rank's P&L, said apart (the 2026-10-10 report): `total_usd` is what
 *  the walk ranked by -- realised plus the open bag marked at the walk's
 *  price -- and `pnl_basis` names which halves it holds. */
interface PnlSplit {
  realised_usd: number | null;
  unrealised_usd?: number | null;
  total_usd?: number | null;
  pnl_basis?: "realised" | "unrealised" | "realised+unrealised" | string | null;
  open_unmarked?: boolean;
  unrealised_why?: string | null;
  /** No realised figure is two facts: it never sold ("none"), or it sold
   *  and no sale could be priced ("unknown", with `realised_why`). */
  realised_state?: "realised" | "none" | "unknown" | string | null;
  realised_why?: string | null;
  sells?: number | null;
  /** What the open bag was valued at, and when (the walk's mark). */
  mark_usd?: number | null;
  mark_ts?: number | null;
}

/** The wallet's best top-trader play (`wallet_overview._play_view`). */
interface Play extends PnlSplit {
  token: string;
  symbol: string | null;
  rank: number | null;
  /** How many the walk ranked; null when the walk row is gone. */
  of: number | null;
  run_id: number | null;
  return_pct: number | null;
  invested_usd: number | null;
  still_holding: boolean | null;
  /** Why it is in the pool: "total", "realised" or "return". */
  kept_for?: string | null;
  /** Whether its walk read the token's whole history (null: an older play
   *  that did not keep it), and -- when it did not -- what the rank is over
   *  (the Cali report: "#3 of 30" of a partial read is not the token's #3). */
  walk_complete?: boolean | null;
  walk_scope?: WalkScope | null;
  /** "Read the full history" for that walk: the cost said first. */
  full_history?: FullHistory | null;
}

interface Row extends SetRow {
  found_group?: string;
  also_holder?: boolean;
  play?: Play | null;
  /** Distinct tokens it was a top trader on. */
  plays?: number;
}

interface Counts {
  tokens: number;
  traders: number;
  good: number;
  /** Of the good: members kept on Good wallets UNDER the rule. Absent on
   *  an older server. */
  good_under_rule?: number;
  not_good: number;
  /** Taken off Good wallets by the owner: never counted as not good.
   *  Absent on an older server. */
  removed?: number;
  /** In the history-reading line, or read and waiting for its verdict. */
  checking: number;
  /** Never put in that line: nothing is checking it yet. */
  not_read: number;
  /** Read failed, or read with no trades: nothing to judge. */
  no_verdict: number;
}

interface Payload {
  ok?: boolean;
  reason?: string;
  rows: Row[];
  total: number | null;
  counts?: Counts | null;
  horizon?: string | null;
  record_method?: string;
  record_error?: string | null;
  truncated?: boolean | null;
  grouped_max?: number | null;
  listed_max?: number;
  note?: string;
}

/** Whether a row with no realised figure SOLD -- then its realised result
 *  is unknown, never "nothing realised" (unknown is not zero). */
function realisedUnknown(r: PnlSplit): boolean {
  if (r.realised_usd != null) return false;
  if (r.realised_state) return r.realised_state === "unknown";
  return (r.sells ?? 0) > 0;
}

const REALISED_UNKNOWN_WHY = "it sold, but no sale could be priced against a known cost — realised is unknown, not zero";

/** The realised half when it is blank: never sold, or sold unpriced. */
function NoRealised({ r, none }: { r: PnlSplit; none: string }) {
  return realisedUnknown(r)
    ? <span className="muted" title={r.realised_why ?? REALISED_UNKNOWN_WHY}>realised unknown</span>
    : <span className="muted">{none}</span>;
}

/** "valued at $0.0123 · 10 Oct 14:02": what the open bag was marked at. */
function markTitle(r: PnlSplit): string | undefined {
  if (r.mark_usd == null) return undefined;
  return `open bag valued at ${price(r.mark_usd)} a token${r.mark_ts ? ` (${stamp(r.mark_ts)})` : ""}`;
}

/** A money figure: green/red, or the reason it is blank. */
function Money({ v, why }: { v: number | null | undefined; why: string }) {
  if (v == null) return <span className="muted">{why}</span>;
  return <span className={v >= 0 ? "ok" : "bad"}>{usd(v)}</span>;
}

/** The P&L on the token: the total the walk ranked by, then what it is
 *  made of -- realised and the open bag, each named. Unrealised is never
 *  shown as realised; a play from before the total leads with realised. */
function RankPnl({ r }: { r: PnlSplit }) {
  if (r.pnl_basis == null && r.total_usd == null) {
    return <b><Money v={r.realised_usd} why="not measured" /></b>;
  }
  return (
    <span className="stack">
      <b><Money v={r.total_usd} why="not measured" /></b>
      <span className="muted small">
        {r.realised_usd != null ? <>realised {usd(r.realised_usd)}</> : <NoRealised r={r} none="nothing realised" />}
        {r.unrealised_usd != null
          ? <span title={markTitle(r)}> · open {usd(r.unrealised_usd)}</span>
          : r.open_unmarked
            ? <span title={r.unrealised_why ?? undefined}> · open bag not marked</span>
            : null}
      </span>
    </span>
  );
}

/** The return on the token: realised over the priced cost its sales took
 *  out. A wallet that never sold has none yet; one that sold unpriced has
 *  an unknown one -- neither is 0%. */
function ReturnPct({ p }: { p: Play }) {
  if (p.return_pct != null) {
    return <span className={p.return_pct >= 0 ? "ok" : "bad"}>
      {`${p.return_pct > 0 ? "+" : ""}${p.return_pct.toFixed(0)}%`}</span>;
  }
  return realisedUnknown(p)
    ? <span className="muted" title={p.realised_why ?? REALISED_UNKNOWN_WHY}>unknown</span>
    : p.still_holding
      ? <span className="muted" title="It has not sold: a return is measured on sales">not sold yet</span>
      : <DataState state="not_measured" />;
}

const KEPT_WHY: Record<string, string> = {
  // Which ranking took the wallet into the walk's ONE pool (filled in turn
  // from total, realised and return %; an older walk's union said "kept").
  total: "taken for its total P&L on the token",
  realised: "taken for its realised P&L on the token",
  return: "taken for its return % on the token, over the priced-cost floor",
};

/** "From the top traders of N scanned tokens: X good · Y not good · Z still
 *  being checked" -- from stored reads; waiting is never "not good". */
function CountsLine({ c }: { c: Counts | null | undefined }) {
  if (c === undefined) return null;
  if (c === null) {
    return <p className="muted small">How many of the top traders are good could not be read.</p>;
  }
  return (
    <p className="muted small">
      From the top traders of {num(c.tokens)} scanned token{c.tokens === 1 ? "" : "s"}:{" "}
      {num(c.good)} good
      {(c.good_under_rule ?? 0) > 0 && (
        <span title="Kept on Good wallets (membership is permanent) though their record no longer meets the rule.">
          {" "}({num(c.good_under_rule)} under the rule now)</span>
      )}
      {" "}· {num(c.not_good)} not good · {num(c.checking)} still being checked
      {(c.removed ?? 0) > 0 && (
        <span title="You removed them from Good wallets — your call, not a verdict RayTrack reached.">
          {" "}· {num(c.removed)} removed by you</span>
      )}
      {c.not_read > 0 && (
        <span title="Never put in the history-reading line, so nothing is checking them yet — unknown, not 'not good'.">
          {" "}· {num(c.not_read)} not read yet</span>
      )}
      {c.no_verdict > 0 && (
        <span title="Their history read failed or held no trades, so there is nothing to judge — not a 'not good'.">
          {" "}· {num(c.no_verdict)} could not be judged</span>
      )}
    </p>
  );
}

export default function TopTraders() {
  // An old link to a walk (`?run=<id>`, Scan History and older pages): the
  // walk's own run page, which heads it as the walk of its scan.
  const [runId] = useUrlNumber("run", 0);
  const live = useLive<Payload>("/wallets/top-traders", { interval: REFRESH.slow, skip: !!runId });
  if (runId) return <Navigate to={`/admin/discovery?run=${runId}`} replace />;
  const d = live.data;
  const H = (d?.horizon ?? "30d").toUpperCase();

  const columns: Column<Row>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      hint: "The address, and its nickname when one is set.",
      // A member kept under the rule says so here too, as on Good wallets.
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from="Top traders" />
          <RosterWarnings warnings={r.good_warnings} />
        </span>
      ) },
    { key: "chain", label: "Chain", sort: (r) => r.chain,
      cell: (r) => <Chain chain={r.chain} /> },
    { key: "found", label: "Found on",
      hint: "The token it was a top trader of, and its rank in that walk. When it was a top trader of several, the one with the best P&L, and how many more.",
      cell: (r) => (r.play ? (
        <span className="stack">
          <span>
            <TokenLink chain={r.chain} token={r.play.token} symbol={r.play.symbol} />
            {(r.plays ?? 1) > 1 && (
              <span className="muted small" title={`a top trader of ${r.plays} scanned tokens`}> +{(r.plays ?? 1) - 1}</span>
            )}
          </span>
          <span className="muted small" title={r.play.kept_for ? KEPT_WHY[r.play.kept_for] : undefined}>
            {r.play.rank != null ? `#${r.play.rank}` : "ranked"}
            {r.play.of != null ? ` of ${num(r.play.of)}` : ""}
            {/* A partial walk's rank is within what it read, never the
                token's (the Cali report): said, the scope on hover. */}
            {r.play.walk_complete === false && (
              <span className="warn" title={r.play.walk_scope?.headline
                ? `${r.play.walk_scope.headline}${r.play.walk_scope.caveat ? ` — ${r.play.walk_scope.caveat}` : ""}`
                : "ranked within a partial read of the token's history"}> in a partial read</span>
            )}
          </span>
          {r.play.full_history && r.play.run_id != null && (
            <FullHistoryAction runId={r.play.run_id} fh={r.play.full_history} compact
                               onAsked={() => live.reload()} />
          )}
        </span>
      ) : <span className="muted">—</span>) },
    { key: "pnl", label: "P&L on token", align: "right",
      sort: (r) => (r.play ? (r.play.total_usd ?? r.play.realised_usd) : null),
      hint: "What the walk ranked by, on that token only: realised plus the open bag at the walk's mark, each said apart. Unknown stays unknown.",
      cell: (r) => (r.play ? <RankPnl r={r.play} /> : <span className="muted">—</span>) },
    { key: "return", label: "P&L % on token", align: "right",
      sort: (r) => r.play?.return_pct ?? null,
      hint: "Realised P&L over the priced cost its sales took out of the bag, on that token.",
      cell: (r) => (r.play ? <ReturnPct p={r.play} /> : <span className="muted">—</span>) },
    { key: "win_rate", label: `Win rate · ${H}`, align: "right",
      hint: d?.record_method,
      sort: (r) => (r.record?.state === "measured" ? r.record.win_rate : null),
      cell: (r) => (r.record?.state === "measured" && r.record.win_rate != null ? (
        <span className="stack wr-cell" title={r.record.why}>
          <b>{r.record.win_rate.toFixed(0)}%</b>
          <span className="muted small">{num(r.record.winning)}W / {num(r.record.losing)}L</span>
        </span>
      ) : <NoRecord rec={r.record} error={d?.record_error} brief />) },
    { key: "realised", label: "Realised · lifetime", align: "right",
      sort: (r) => r.realised_usd,
      hint: "Lifetime realised P&L as the ledger measured it when the verdict was stored. Unknown is never $0.",
      cell: (r) => (r.realised_usd == null
        ? <DataState state="not_measured" />
        : <Prov source="RayTrack ledger (stored verdict)" at={r.assessed_at}
                chain={r.chain} subject={r.wallet}
                method="Proceeds minus weighted-average cost of every sell, over the priced share of each bag.">
            <span className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</span>
          </Prov>) },
    { key: "track", label: "",
      cell: (r) => (
        <span className="row" onClick={(e) => e.stopPropagation()}>
          {/* Tracked already: said, not offered again. Unknown still
              offers Track -- the modal reads the wallet's own state. */}
          {r.tracked ? <Badge tone="ok">tracked</Badge>
            : <TrackButton chain={r.chain} address={r.wallet} onTracked={() => live.reload()} />}
          <WalletRowActions chain={r.chain} address={r.wallet} />
        </span>
      ) },
  ];

  return (
    <>
      <div className="page-head">
        <h1>Top traders</h1>
        <span className="sub">
          Good wallets found among the top traders of the tokens you scanned — best P&amp;L on that token first.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>
      {/* A failed refresh keeps the last good read on screen and says so. */}
      <StaleNote reads={[{ what: "the top traders", ...live }]} />
      <Body live={live} rows={8}>
        {(p) => (
          <>
            <DataTable
              rows={p.rows}
              columns={columns}
              dense
              box
              tableId="top-traders-good"
              rowKey={(r) => `${r.chain}:${r.wallet}`}
              empty="No good wallet has been found among a scanned token's top traders yet. Every /scan and Discovery run walks its token's top traders; each one's history is read and judged, and the ones that pass the Good wallets rule appear here."
              note={p.truncated
                ? `Only the first ${num(p.grouped_max ?? null)} wallets of the roster were read to find these — the list may be missing some.`
                : (p.total ?? 0) > p.rows.length
                  ? `The first ${num(p.rows.length)} of ${num(p.total)}, by P&L on the token.`
                  : undefined}
            />
            <CountsLine c={p.counts} />
          </>
        )}
      </Body>
    </>
  );
}

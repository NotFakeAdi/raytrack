// Every wallet Discovery has found, once each (.172; traders since .399).
//
// The Wallets page's default view. The general inventory lists every wallet
// RayTrack ever glimpsed and most of its columns were dashes; these are the
// wallets the top-wallet rule kept, with what the scan read, why each one
// qualified, and what RayTrack has since learned of its trades.
//
// Since .399 a /scan or Discovery run also walks its token's top 30
// historical TRADERS, and those wallets are listed here too -- ONE row per
// wallet, with how it was found (holder, trader, or both) as a chip and a
// server-side filter, so the wallets stay in one place and are told apart
// rather than split into a second list.
//
// The 2026-10-09 brief: this is "All wallets", and every row says whether
// the wallet is GOOD (on the good-wallet roster, the Good wallets tab's
// rule), NOT GOOD (judged, and not on it) or NOT JUDGED YET -- always with
// why it is waiting, because "history not read yet" is not a bad record.
// Verdict and Type (the holder's scan-time group) filter on the SERVER, so
// the pager's total and the export are the filtered set's.
//
// The 2026-10-10 report ("no list of wallets which were found from
// /watchlist ca's which were put under /watch"): every wallet a /watch alert
// named is here too, `found_as` "watch" -- merged into the same row when a
// scan also found it ("holder+watch") -- with the watched tokens it was seen
// on, and a "from watches" chip.
//
// THE SOURCE / ROLE FILTER (the master prompt, 2026-10-14, section 6: "Do
// not make a separate Top Traders primary navigation category ... All
// Wallets must offer a visible source/role filter (holder / top trader /
// watch / tracked ...)"): Found as is holders / top traders / from watches
// -- how each wallet was found -- plus TRACKED, a role (the listed wallets
// somebody tracks now; the server reads it per page, `tracked_count` its
// chip). The Top traders tab left the Wallets strip for this filter.
//
// THE UX PASS (owner, 2026-10-14: the site "exposes raw backend information
// without explaining it, grouping it, prioritising it"): SIX columns by
// default, in the owner's order -- the wallet (name, short address, a chain
// dot), how it was found and its role (holder / top trader / /watch /
// tracked, every source kept on its one row), its verdict (the why on
// hover), recent activity, the performance figure (realised USD and the
// verdict's stored win rate when measured) and Track / Open. Everything
// else -- worth, holding, found on, trades, history -- is one tick away in
// Columns (`secondary`, `tableId` v2 so an old saved choice cannot hide a
// new column). A cell the record cannot fill is LEFT BLANK with its why on
// hover ("if u cant fetch then simply eliminate it"), never "not read"
// repeated down a column. The filters are ONE row: Verdict (the counts are
// the page's summary: good / not good / not judged yet, each a filter),
// then Found as and Type as labelled selects.
//
// THE REDESIGN (the owner's override, 2026-10-15, redesign_brief.md: "the
// same dense, dark, table-heavy internal dashboard ... make visible
// structural changes"): the page is RECOMPOSED, not restyled. The verdict
// counts left the filter strip and became the page's KPI row -- four
// tiles, a big figure each, every tile a filter (pressed again: every
// verdict) -- above ONE workspace card: its title says which verdict it
// lists, its first row is the labelled fields (Chain, Found as, Type,
// Sort; 172.jpg), and the wallets are calm row cards (175.jpg) led by an
// identity mark drawn from the address. Where the card is too narrow for
// six columns, Found as and Recent activity fold INTO the wallet cell
// rather than pushing Track / Open off screen; on a phone each row is a
// stacked card. Every filter, count rule, export and column is the one it
// was.

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Column, DataTable } from "./DataTable";
import Pager from "./Pager";
import { usePeek } from "./QuickView";
import type { SegOption } from "./Segmented";
import { CountUp, SummaryRow } from "./SummaryTile";
import { RosterWarnings, type RosterWarning } from "./RosterAction";
import { TrackButton } from "./TrackWalletModal";
import { ExportMenu, WalletRowActions } from "./WalletActions";
import { VerdictChip } from "./WalletQuality";
import type { WindowRecord } from "./WalletSetTable";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, DataState, TokenLink, WalletLink, ago, num, price, stamp, usd } from "../lib/ui";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import { verdictWords, words } from "../lib/words";

/** What the walk measured for the wallet ON the token it was found on. */
interface TraderSide {
  token: string; symbol: string | null; rank: number | null; run_id: number | null;
  realised_usd: number | null; return_pct: number | null; invested_usd: number | null;
  /** The rank's P&L said apart (the 2026-10-10 report): the open bag at the
   *  walk's price, and the total it ranked by. Absent/null on a play ranked
   *  by realised alone. */
  unrealised_usd?: number | null; total_usd?: number | null; pnl_basis?: string | null;
  /** No realised figure is "never sold" (sells 0) or UNKNOWN (it sold, no
   *  sale priced -- `realised_why`). Null on a play recorded before. */
  sells?: number | null; realised_why?: string | null;
  /** What the open bag was valued at, and when; or why it has no mark. */
  mark_usd?: number | null; mark_ts?: number | null;
  still_holding?: boolean | null; unrealised_why?: string | null;
  strong: boolean; found_at: number | null; tokens: number | null;
  /** False: its walk read PART of the token's history, so the rank is
   *  within what was read, never the token's (the Cali review, D2). */
  walk_complete?: boolean | null;
}

/** The trader's realised word when it has no figure: "unknown" when it
 *  sold (never "nothing" -- unknown is not zero), "nothing" when it never
 *  sold, "unpriced" when the play does not say (recorded before sells). */
function noRealised(t: TraderSide | null | undefined): { word: string; why?: string } {
  if ((t?.sells ?? 0) > 0) {
    return { word: "unknown", why: t?.realised_why ?? "it sold, but no sale could be priced against a known cost" };
  }
  if (t?.sells === 0) return { word: "nothing", why: "it has not sold" };
  return { word: "unpriced" };
}

/** The watched tokens a /watch alert named the wallet on, newest first. */
interface WatchSide {
  tokens: { token: string; symbol: string | null; alerts: number; last_ts: number | null }[];
  token_count: number; alerts: number; first_ts: number | null; last_ts: number | null;
}

interface Row {
  chain: string; wallet: string; run_id: number | null;
  found_on: { token: string; symbol: string | null };
  found_at: number; runs: number; categories: string[]; because: string | null;
  category?: string | null;
  /** Every way it was found, "+"-joined in the order holder, trader,
   *  watch (holder+trader since .399; watch since the 2026-10-10 report).
   *  Absent on an older server. */
  found_as?: string;
  holder_rank?: number | null;
  trader?: TraderSide | null;
  /** Present when a /watch alert named it. */
  watch?: WatchSide | null;
  worth_usd: number | null; position_usd: number | null; stable_usd: number | null;
  trades: number; last_trade_ts: number | null; realised_usd: number | null;
  open_positions: number | null; history: string; evidence: string | null;
  /** Sales over its positions (0: buys only so far, said as such -- never
   *  "$0 realised"); null with no position row. Absent on an older server. */
  sells?: number | null;
  /** The roster's one rule on this wallet (the 2026-10-09 brief). Absent on
   *  a server that does not judge this list yet -- unknown, not "not good". */
  verdict_state?: "GOOD" | "NOT_GOOD" | "NOT_JUDGED" | "REMOVED" | null;
  /** Why a NOT_JUDGED wallet is waiting ("history not read yet", ...). */
  verdict_why?: string | null;
  /** Owner, 2026-10-11 (E): the one engine's words for the verdict --
   *  the roster's label and reason for GOOD, `wallet_roster.judge`'s for
   *  NOT_GOOD -- how much history backs it, and when RayTrack first and
   *  last observed the wallet. Absent on an older server. */
  verdict_label?: string | null;
  verdict_reason?: string | null;
  /** A GOOD member's stored warnings (`wallet_roster.warnings`): kept on
   *  Good wallets under the rule, or in a weak quarter. */
  verdict_warnings?: RosterWarning[] | null;
  evidence_state?: string | null;
  coverage_mode?: string | null;
  history_complete?: boolean | null;
  first_seen?: number | null;
  last_seen?: number | null;
  /** Every scan / Discovery run / walk that found it, with run ids (page
   *  slice only; null when the read failed -- unknown, never "nowhere"). */
  found_from?: { kind: string; label: string; token: string | null;
                 symbol: string | null; rank: number | null;
                 run_id: number | null; at: number | null }[] | null;
  found_from_text?: string | null;
  /** The holder's scan-time group (whales / rich / dormants / freshies);
   *  traders have no size category, so none. */
  group?: string | null;
  /** Somebody tracks it now (the TRACKED role, read per page); null when
   *  who is tracked could not be read -- unknown, never "not tracked". */
  tracked?: boolean | null;
  /** The POSITION win rate over the 90 days before NOW and over the
   *  recorded history, from the ledger (`wallet_overview.window_records`:
   *  the Good list's and the wallet page's one record, so the list and the
   *  page it opens print one figure). Null: no trade to measure, or the
   *  read failed (`records_error`). Absent on an older server. */
  win_records?: { "90d"?: WindowRecord | null; all?: WindowRecord | null } | null;
}

/** `verdict_counts` as the server writes it: keyed by `verdict_state`
 *  (GOOD / NOT_GOOD / NOT_JUDGED), never by the filter's own key. The page
 *  read `vc.good` and the Verdict options never showed a count (found in
 *  the 2026-10-14 UX pass: a field-name mismatch renders as missing data). */
type VerdictCounts = Partial<Record<"GOOD" | "NOT_GOOD" | "NOT_JUDGED" | "REMOVED", number>>;
/** The Verdict filter's key -> the state the server counts it under. */
const VERDICT_STATE: Record<string, keyof VerdictCounts> = {
  good: "GOOD", not_good: "NOT_GOOD", not_judged: "NOT_JUDGED", removed: "REMOVED",
};

interface Page {
  rows: Row[]; total: number;
  /** The chains the WHOLE list holds a row on (the page's chain strip
   *  offers only those); null when unknown, absent on an older server. */
  chains?: string[] | null;
  counts?: { holder: number; trader: number; "holder+trader": number };
  /** Per way found, inclusive (a holder+watch wallet counts under each):
   *  the Found as chips' numbers. Absent on an older server. */
  found_counts?: { holder: number; trader: number; watch: number };
  /** The listed wallets somebody tracks (the Tracked chip's number); null
   *  when who is tracked could not be read -- unknown, never 0. Absent on an
   *  older server. */
  tracked_count?: number | null;
  /** Said by the server when a filter could not be answered (who is
   *  tracked was unreadable) -- never an empty list read as "none". */
  error?: string;
  /** Per verdict over the rows the other filters keep; absent on a server
   *  that does not judge this list yet, NULL when the counts are unknown
   *  (Found as = tracked with who is tracked unreadable) -- never zeros. */
  verdict_counts?: VerdictCounts | null;
  /** Said when the page's win rates could not be read. */
  records_error?: string;
}

const PAGE = 50;
const HISTORY: Record<string, [string, "ok" | "warn" | "muted" | "info" | "bad"]> = {
  COMPLETE: ["history read", "ok"], PARTIAL: ["history part-read", "info"],
  RUNNING: ["reading…", "warn"], QUEUED: ["queued", "warn"],
  FAILED: ["read failed", "bad"], RATE_LIMITED: ["rate-limited", "warn"],
  NOT_STARTED: ["not read", "muted"],
};

/** "Removed by you" is offered only while it lists something (or is the
 *  URL's filter): the owner's own act, apart from every verdict RayTrack
 *  reached (the wallet-pages QA, H2), without a fifth option on every visit. */
const VERDICTS: [string, string][] = [
  ["all", "All"], ["good", "Good"], ["not_good", "Not good"], ["not_judged", "Not judged yet"],
  ["removed", "Removed by you"],
];
const GROUPS: [string, string][] = [
  ["all", "Any"], ["whales", "Whale"], ["rich", "Rich"], ["dormants", "Dormant"],
  ["freshies", "Freshie"],
];
/** The server's sort keys, as the table note says them. */
const ORDER_WORDS: Record<string, string> = {
  recent: "newest found first", worth: "largest wallet worth first",
  position: "largest holding first", trades: "most trades first",
  realised: "highest realised P&L first",
};
/** The Sort field: the same server keys as a person picks one (the column
 *  headers still sort too; both write `dorder`). */
const ORDER_OPTIONS: SegOption[] = [
  ["recent", "Newest found"], ["worth", "Largest wallet worth"],
  ["position", "Largest holding"], ["trades", "Most trades"],
  ["realised", "Highest realised P&L"],
];
/** The KPI row: one tile per verdict, each a filter. `basis` is what the
 *  count means in one line; the colour is the verdict's status (a dot),
 *  never the figure -- a count of not-good wallets is not a loss. */
const TILES: { k: string; label: string; dot: "ok" | "bad" | "muted" | "off";
               basis: string; title: string; card: string }[] = [
  { k: "good", label: "Good", dot: "ok", card: "Wallets judged good",
    basis: "On the Good wallets roster",
    title: "Good is the Good wallets tab's rule: a consistent or proven trader, not marked poor, do-not-follow or not a trader." },
  { k: "not_good", label: "Not good", dot: "bad", card: "Wallets judged not good",
    basis: "Judged, and not on the roster",
    title: "Judged on its record and not on the Good wallets roster. Hover a verdict in the list for why." },
  { k: "not_judged", label: "Not judged yet", dot: "muted", card: "Wallets not judged yet",
    basis: "Waiting on history: never a bad record",
    title: "Its history is not read yet, or it has no trades recorded. Waiting is never a bad record; each row says why." },
  { k: "removed", label: "Removed by you", dot: "off", card: "Wallets removed by you",
    basis: "Your call, never a verdict",
    title: "Wallets you took off Good wallets: your call, not a verdict RayTrack reached. Add back is on each wallet's ••• menu." },
];
/** Found as and Recent activity fold into the wallet cell below this card
 *  width (px), so the verdict, the figures and Track / Open stay on
 *  screen without a sideways scroll (1024 left Track / Open cut off). */
const COMPACT_W = 1040;
const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const VERDICT_WORD: Record<string, [string, "ok" | "bad" | "muted"]> = {
  GOOD: ["good", "ok"], NOT_GOOD: ["not good", "bad"], NOT_JUDGED: ["not judged yet", "muted"],
  // The owner's act, never a red verdict: a wallet removed by hand on a
  // proven record read "not good" (the wallet-pages QA, H2).
  REMOVED: ["removed by you", "muted"],
};

/** A cell the record cannot fill: LEFT BLANK, its why on hover and to a
 *  screen reader -- never "not read" repeated down a column (the owner,
 *  2026-10-14: "if u cant fetch then simply eliminate it"). */
function Blank({ why }: { why: string }) {
  return <span className="dw-blank" title={why} aria-label={why} role="note">{" "}</span>;
}

/** The Verdict cell: good / not good / not judged yet, WHY on hover -- the
 *  roster's label and reason, the not-judged reason, what backs it. A row
 *  with no verdict field at all is unknown, never "not good". */
function Verdict({ r, brief = false }: { r: Row; brief?: boolean }) {
  if (!r.verdict_state) {
    return <DataState state="unknown" note="This server does not report a verdict on this list yet." />;
  }
  // A member kept UNDER THE RULE leads with that, in amber -- never the
  // green word and the reason it joined on (the wallet-pages QA, M6: a
  // -$18.4K, 19%-won member read "good" first).
  const lapsed = r.verdict_state === "GOOD"
    && !!r.verdict_warnings?.some((x) => x.kind === "lapsed");
  const [w, tone]: [string, "ok" | "bad" | "muted" | "warn"] = lapsed
    ? ["good · under the rule", "warn"]
    : VERDICT_WORD[r.verdict_state] ?? [r.verdict_state.toLowerCase(), "muted"];
  // The verdict's own words, passing or failing (`_verdict_states`), and
  // what backs it -- in the chip's hover, no new column -- in plain words,
  // never the engine's enum values (the QA's M10: "REMOVED BY YOU",
  // "evidence early_evidence", "trader quality PROMISING").
  const backing = [r.evidence_state && `evidence: ${words(r.evidence_state)}`,
                   r.coverage_mode && `history ${r.coverage_mode.replace(/_/g, " ")}`
                     + (r.history_complete ? " (complete)" : "")]
    .filter(Boolean) as string[];
  const said = (s: string | null | undefined) => (s ? [verdictWords(s)] : []);
  const why = r.verdict_state === "NOT_JUDGED"
    ? [r.verdict_why || "no reason recorded"]
    : r.verdict_state === "REMOVED"
      ? ["You removed it from Good wallets; it is never re-added by itself (Add back is on its page's ••• menu)",
         ...backing]
    : r.verdict_state === "GOOD"
      ? [lapsed ? "on the good-wallet roster, kept under the rule (membership is permanent)"
                : "on the good-wallet roster",
         ...said(r.verdict_label && `joined as ${r.verdict_label}`),
         ...said(r.verdict_reason), ...backing]
      : [...said(r.verdict_label), ...said(r.verdict_reason), ...backing];
  return (
    <span className="stack">
      <VerdictChip label="Verdict" state={w} tone={tone} why={why.length ? why : undefined} />
      {/* A member kept under the rule showed plain "good" here with its
          old reason (the review): its warning, as on Good wallets. */}
      {r.verdict_state === "GOOD" && !brief && <RosterWarnings warnings={r.verdict_warnings} />}
    </span>
  );
}

/** The parts of `found_as`: "holder+watch" -> ["holder", "watch"]. */
const partsOf = (r: Row) => (r.found_as ?? "holder").split("+");

/** "$ABC, $DEF +2 more": the watched tokens a /watch alert named it on. */
function watchTokens(w: WatchSide | null | undefined): string {
  if (!w?.tokens?.length) return "a watched token";
  const named = w.tokens.slice(0, 3).map((t) => (t.symbol ? `$${t.symbol}` : `${t.token.slice(0, 6)}…`));
  const more = w.token_count - named.length;
  return named.join(", ") + (more > 0 ? ` +${more} more` : "");
}

/** The "Found as" chips: holder, trader, /watch alert -- each way it was
 *  found, with the rank on each side -- and the TRACKED role. Quiet tags:
 *  how a wallet was found never says whether it is good (the Verdict
 *  column carries the colour). */
function FoundAs({ r }: { r: Row }) {
  const parts = partsOf(r);
  const holder = parts.includes("holder");
  const trader = parts.includes("trader");
  const watch = parts.includes("watch");
  const tSym = r.trader?.symbol ? `$${r.trader.symbol}` : "its token";
  // A PARTIAL walk's rank is within what it read (the Cali report: "#3 of
  // top 30" over the newest 1,000 of at least 10,000 transactions) -- the
  // chip and its hover never call it the token's #3 (the review, D2).
  const partialRank = r.trader?.walk_complete === false;
  const hSym = r.found_on?.symbol ? `$${r.found_on.symbol}` : "a scanned token";
  // Ways found are CATEGORY tags (`.chip`, outlined); tracked is a role
  // with a status, so it keeps its badge (the system: badge = status, tag =
  // category).
  return (
    <span className="dw-roles">
      {holder && (
        <span className="chip" title={`Kept as a top holder of ${hSym} by a holder scan`}>
          holder{r.holder_rank != null ? ` #${r.holder_rank}` : ""}
        </span>
      )}
      {trader && (
        <span className="chip"
              title={(partialRank
                       ? `#${r.trader?.rank ?? "?"} by ${r.trader?.pnl_basis ? "total P&L (realised + open bag)" : "realised P&L"} in a PARTIAL read of ${tSym}'s history — the walk did not read all of it, so this is not the token's #${r.trader?.rank ?? "?"}`
                       : `Top trader #${r.trader?.rank ?? "?"} of ${tSym} by ${r.trader?.pnl_basis ? "total P&L (realised + open bag)" : "realised P&L"} on that token`)
                     + (r.trader?.strong ? " — a strong play" : "")
                     + ((r.trader?.tokens ?? 0) > 1 ? ` · trader on ${r.trader?.tokens} walked tokens` : "")}>
          top trader{r.trader?.rank != null ? ` #${r.trader.rank}${partialRank ? " · partial read" : ""}` : ""}
        </span>
      )}
      {watch && (
        <span className="chip"
              title={`Named by ${r.watch?.alerts ?? "a"} /watch alert${r.watch?.alerts === 1 ? "" : "s"} on ${watchTokens(r.watch)}`}>
          /watch{r.watch?.alerts ? ` ×${r.watch.alerts}` : ""}
        </span>
      )}
      {/* A role, not a way found: somebody tracks it now. */}
      {r.tracked && <Badge tone="info" title="Somebody tracks this wallet now; it is on the Tracked tab">tracked</Badge>}
    </span>
  );
}

/** The wallet's identity mark (175.jpg's tiles): a 5 x 5 pattern mirrored
 *  down its middle, drawn from the ADDRESS (FNV-1a), in its chain's
 *  colour on a tint of it. The same wallet always draws the same mark and
 *  two wallets almost never share one, so a row is recognised at a glance
 *  -- decoration only: it says nothing about the wallet's record. */
function WalletMark({ chain, address }: { chain: string; address: string }) {
  let h = 0x811c9dc5;
  for (let i = 0; i < address.length; i++) {
    h = Math.imul(h ^ address.charCodeAt(i), 0x01000193) >>> 0;
  }
  const cells: [number, number][] = [];
  for (let i = 0; i < 15; i++) {
    if (!((h >>> i) & 1)) continue;
    const x = Math.floor(i / 5);
    const y = i % 5;
    cells.push([x, y]);
    if (x < 2) cells.push([4 - x, y]);
  }
  return (
    <span className="dw-mark" aria-hidden="true"
          style={{ color: `var(--chain-${chain}, var(--muted))` }}>
      <svg viewBox="0 0 5 5" width="20" height="20" shapeRendering="crispEdges">
        {cells.map(([x, y]) => (
          <rect key={`${x}.${y}`} x={x} y={y} width="1" height="1" fill="currentColor" />
        ))}
      </svg>
    </span>
  );
}

/** Whether Recent activity has a time to say (the folded wallet cell
 *  leaves the line out rather than draw a blank after "Solana ·"). */
const hasActivity = (r: Row) => !!(r.last_trade_ts || r.last_seen || r.found_at);

/** Recent activity: the newest trade RayTrack holds; else the newest time
 *  it observed the wallet (a sighting -- a scan, an alert -- never said as
 *  a trade) or found it (the scan or walk that listed it), whichever is
 *  later; else blank with why. The review (2026-10-14): a trader the walk
 *  found minutes earlier has no registry sighting yet, and its cell was
 *  blank "no sighting with a time" beside its own found time. */
function Activity({ r }: { r: Row }) {
  if (r.last_trade_ts) {
    return <span title={`The newest trade RayTrack holds: ${stamp(r.last_trade_ts)}`}>traded {ago(r.last_trade_ts)} ago</span>;
  }
  if (r.last_seen && (!r.found_at || r.last_seen >= r.found_at)) {
    return (
      <span className="muted" title={`No trade recorded yet. RayTrack last observed it (a scan, an alert) ${stamp(r.last_seen)}.`}>
        seen {ago(r.last_seen)} ago
      </span>
    );
  }
  if (r.found_at) {
    return (
      <span className="muted" title={`No trade recorded yet. Found ${stamp(r.found_at)} (the scan, walk or alert that listed it).`}>
        found {ago(r.found_at)} ago
      </span>
    );
  }
  return <Blank why="No trade, sighting or find time is recorded for this wallet." />;
}

/** The win rate the LEDGER measures now (`win_records`: the Good list's
 *  and the wallet page's one record), 90D first, else Lifetime (its
 *  recorded history) -- each labelled with its window, the record's own
 *  sentence on hover, and why 90D was not shown (too few graded, or the
 *  window refused: a refusal is not a verdict). Null when neither is
 *  measured -- never 0%, never one window under another's label. */
function winRate(r: Row): { text: string; why: string } | null {
  const d90 = r.win_records?.["90d"];
  const life = r.win_records?.all;
  if (d90?.state === "measured" && d90.win_rate != null) {
    return { text: `${d90.win_rate.toFixed(0)}% won · 90D`, why: `90D: ${bare(d90.why)}.` };
  }
  if (life?.state === "measured" && life.win_rate != null) {
    return { text: `${life.win_rate.toFixed(0)}% won · Lifetime`,
             why: `Lifetime: ${bare(life.why)}.`
               + (r.history_complete === false
                 ? " Its history is not read back to its first trade, so this is the part RayTrack holds." : "")
               + (d90?.why ? ` Not shown for 90D: ${bare(d90.why)}.` : "") };
  }
  return null;
}

/** A record's sentence without its own full stop (the ledger's refusal
 *  ends with one), so a cell's hover never prints "90..". */
const bare = (s: string) => s.replace(/[.\s]+$/, "");

/** Why no win rate is shown, in the record's own words. */
function noWinRate(r: Row, recordsError?: string): string {
  if (!r.win_records) {
    return recordsError ? `the win rate could not be read (${recordsError})` : "no win rate is measured";
  }
  const d90 = r.win_records["90d"]?.why && bare(r.win_records["90d"].why);
  const life = r.win_records.all?.why && bare(r.win_records.all.why);
  return `no win rate: ${[d90 && `90D, ${d90}`, life && `lifetime, ${life}`].filter(Boolean).join("; ") || "not measured"}`;
}

/** Performance: realised USD from RayTrack's own positions, and the win
 *  rate beneath when measured. A wallet with buys and no recorded sale says
 *  so -- a finding, never "$0" and never a blank. Neither: blank, with why. */
function Performance({ r, recordsError }: { r: Row; recordsError?: string }) {
  const wr = winRate(r);
  if (!r.trades) return <Blank why="No trade recorded yet: nothing to measure." />;
  if (r.sells === 0 && !wr) {
    return (
      <span className="muted small"
            title={`RayTrack holds ${num(r.trades)} buy${r.trades === 1 ? "" : "s"} and no sale for this wallet: nothing is realised and no win rate is measured yet.`
                   + (r.history !== "COMPLETE" ? " Its history is not read in full, so a sale may not be recorded yet." : "")}>
        buys only
      </span>
    );
  }
  if (r.realised_usd == null && !wr) {
    return <Blank why={`No realised figure is recorded for its ${num(r.trades)} trades yet; ${noWinRate(r, recordsError)}.`} />;
  }
  // A PAIR (175.jpg's stacked periods): the realised figure, its win rate
  // quieter beneath it.
  return (
    <span className="pair dw-perf">
      {r.realised_usd != null && (
        <b className={r.realised_usd >= 0 ? "ok" : "bad"}
           title={"Realised P&L over the trades RayTrack holds for this wallet: proceeds minus the cost of what was sold."
                  + (wr ? "" : ` ${upper(noWinRate(r, recordsError))}.`)}>
          {usd(r.realised_usd)}
        </b>
      )}
      {wr && <span className="muted small" title={wr.why}>{wr.text}</span>}
    </span>
  );
}

/** A LABELLED FIELD (172.jpg's Period / Granularity / P&L / Status): the
 *  word above a 40px select. The same option shape as `Segmented` (an
 *  option can be disabled with its reason). */
function FilterSelect({ label, value, onChange, options, title }: {
  label: string; value: string; onChange: (v: string) => void;
  options: SegOption[]; title?: string;
}) {
  return (
    <label className="lfield" title={title}>
      <span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, text, why]) => (
          <option key={v} value={v} disabled={!!why} title={why}>
            {text}{why ? " (not offered)" : ""}
          </option>
        ))}
      </select>
    </label>
  );
}

/** ONE KPI tile that is also a filter: the verdict's count, big, with its
 *  share of the list and what it means. A <button>, pressed while its
 *  filter is on. Unknown counts draw a dash -- never a zero. */
function VerdictTile({ label, dot, n, total, basis, title, on, disabled, onPick }: {
  label: string; dot: string; n: number | null | undefined; total: number | null;
  basis: string; title: string; on: boolean; disabled?: string; onPick: () => void;
}) {
  const share = n == null || !total ? null
    : n > 0 && n * 100 < total ? "under 1%" : `${Math.round((n * 100) / total)}%`;
  return (
    <button type="button" className={`sum-tile dw-kpi${on ? " on" : ""}`}
            aria-pressed={on} disabled={!!disabled}
            title={disabled ?? (on ? `${title} Press again to list every verdict.` : title)}
            onClick={onPick}>
      <span className="sum-head">
        <i className={`dot ${dot}`} aria-hidden="true" />
        <span className="sum-label">{label}</span>
      </span>
      <span className="sum-value-row">
        <span className="sum-value">{n == null ? "—" : <CountUp text={num(n)} />}</span>
        {share && <span className="dw-share">{share} of {num(total)}</span>}
      </span>
      <span className="sum-basis">{basis}</span>
    </button>
  );
}

export default function DiscoveredWallets({ chain, onChains, chainField, onCount }: {
  chain: string;
  /** Hands the list's own chains up to the page's chain strip (`only=`):
   *  a tab over zero rows was offered (the wallet-pages QA, L1). */
  onChains?: (chains: string[]) => void;
  /** The page's chain strip, drawn as the first labelled field of the
   *  workspace card (the page owns its URL key and its `only=`). */
  chainField?: React.ReactNode;
  /** Hands up how many wallets the list holds under every filter but the
   *  verdict (the page header's "N found"); null when unknown. */
  onCount?: (n: number | null) => void;
}) {
  const [, peek] = usePeek();
  // `clears: ["doff"]` because this list's pager is not spelled `offset`
  // (two lists share this URL), so the automatic reset could not see it.
  // The old `set: (by) => { setOffset(0); setOrder(by); }` was two
  // same-tick URL writes and the second computed from the params of the
  // last render, so the reset was dropped and changing the sort left you
  // on page 4 of a different ordering.
  const [order, setOrder] = useUrlState<string>(
    "dorder", "recent", ["recent", "worth", "position", "trades", "realised"],
    ["doff"]);
  // Found as: filtered on the SERVER, so the pager's total and the export
  // are the filtered set's. One write clearing `doff`, like the sort above.
  const [foundAs, setFoundAs] = useUrlState<string>(
    "dfound", "all", ["all", "holder", "trader", "watch", "tracked"], ["doff"]);
  // Verdict and Type: server-side too, one write each clearing `doff`.
  const [verdict, setVerdict] = useUrlState<string>(
    "verdict", "all", VERDICTS.map(([k]) => k), ["doff"]);
  const [group, setGroup] = useUrlState<string>(
    "group", "all", GROUPS.map(([k]) => k), ["doff"]);
  const [offset, setOffset] = useUrlNumber("doff", 0);
  const q = new URLSearchParams({ order, limit: String(PAGE), offset: String(offset), found_as: foundAs });
  if (chain) q.set("chain", chain);
  // Only a SET filter is sent, so the default view is the call every
  // version of the server answers.
  if (verdict !== "all") q.set("verdict", verdict);
  if (group !== "all") q.set("group", group);
  const live = useLive<Page>(`/discovery/wallets?${q}`, {
    interval: REFRESH.slow,
    isEmpty: (d) => !(d as Page).rows?.length,
  });
  const chainKey = live.data?.chains ? live.data.chains.join(",") : null;
  useEffect(() => {
    // Unknown (null) hands nothing up: the strip keeps its last answer.
    if (chainKey != null) onChains?.(chainKey ? chainKey.split(",") : []);
  }, [chainKey, onChains]);
  const counts = live.data?.counts;
  // Inclusive per-way counts; an older server has only the exact combos.
  const fc = live.data?.found_counts;
  // The role chip: a count only when the server read who is tracked.
  const tc = live.data?.tracked_count;
  const vc = live.data?.verdict_counts;
  // A server that answered without verdicts cannot filter by them: the
  // options say so rather than returning an unfiltered list under a label.
  // NULL is different: the server judges, but these counts are unknown
  // (who is tracked could not be read) -- the options stay, uncounted.
  const noVerdicts = !!live.data && vc === undefined;
  // Every wallet the OTHER filters keep: the verdict counts' sum (each
  // count is over those rows), else -- an older server, or counts unknown
  // -- the list's own total, but only when no verdict narrows it.
  const vcSum = vc ? Object.values(vc).reduce((a, b) => a + (b ?? 0), 0) : null;
  const found = !live.data ? null : vcSum ?? (verdict === "all" ? live.data.total : null);
  useEffect(() => { onCount?.(found); }, [found, onCount]);

  // The card's own width decides whether six columns fit (measured, never
  // the viewport: the sidebar moves it). Not a clock: it fires when the
  // width changes, and only then. While the Columns panel is docked
  // (`data-cols-open` narrows the page) the layout HOLDS: the columns being
  // chosen must not refold under the chooser; the table scrolls instead.
  const tableBox = useRef<HTMLDivElement | null>(null);
  const [compact, setCompact] = useState(false);
  useLayoutEffect(() => {
    const el = tableBox.current;
    if (!el) return;
    const fit = () => {
      if (document.documentElement.hasAttribute("data-cols-open")) return;
      setCompact(el.clientWidth > 0 && el.clientWidth < COMPACT_W);
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // The owner's six, in order; the rest `secondary` (in Columns), listed
  // BEFORE the actions so a ticked column lands beside the figures.
  const columns: Column<Row>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="dw-id">
          <WalletMark chain={r.chain} address={r.wallet} />
          <span className="dw-id-text">
            <span className="dw-wallet">
              <WalletLink chain={r.chain} address={r.wallet}
                          from={r.run_id != null ? `discovery:${r.run_id}`
                            : partsOf(r).includes("trader") ? "Top Traders from Plays" : "All wallets: from watches"} />
            </span>
            {/* The chain in words under the name (a chain chip's dot and
                case, BNB stays upper case); in a narrow card the activity
                joins it. */}
            <span className="dw-sub">
              <span className={`chip chain-${r.chain} dw-chain`}>{r.chain}</span>
              {compact && hasActivity(r) && <><span aria-hidden="true">·</span><Activity r={r} /></>}
            </span>
            {/* A NARROW CARD (a phone, 1024 with the sidebar open): the
                verdict and how it was found ride under the name -- the
                verdict's chip first, the Found as tags beside it, a good
                member's warning under them (drawn on every surface that
                calls it good) -- so the decision, the figures and Track /
                Open are on screen without a sideways scroll. The wallet-
                pages QA's M8 (the decision columns off a 375px screen),
                now for every width six columns cannot hold. */}
            {compact && (
              <span className="dw-in">
                <span className="dw-in-tags"><Verdict r={r} brief /><FoundAs r={r} /></span>
                {r.verdict_state === "GOOD" && <RosterWarnings warnings={r.verdict_warnings} />}
              </span>
            )}
          </span>
        </span>
      ) },
    // `wide` (Found as, Verdict, Recent activity): left out on a phone,
    // where the verdict rides in the wallet cell, so the wallet, its
    // verdict and its Performance -- what a person decides on -- are on a
    // 375px screen (the wallet-pages QA, M8: Wallet, Found as and a cut
    // "not good" were; the figures sat four columns away). Since the
    // redesign a card too narrow for six columns folds all three into the
    // wallet cell (`compact`, `FOLDED`), so `wide` is the backstop.
    { key: "found_as", label: "Found as", wide: true,
      hint: "How the wallet was found — a top HOLDER a scan kept, one of the top TRADERS of a token a /scan or Discovery run walked, a /WATCH alert on a watched token, or several — and TRACKED when somebody tracks it now. Why it was found, never whether it is good.",
      cell: (r) => <FoundAs r={r} /> },
    { key: "verdict", label: "Verdict", wide: true,
      hint: "Good: on the good-wallet roster (a consistent or proven trader, not marked poor, do-not-follow or not a trader). Hover a verdict for why; not judged yet always says why, and waiting is never not good.",
      cell: (r) => <Verdict r={r} /> },
    { key: "activity", label: "Recent activity", abbr: "Activity", wide: true,
      hint: "The newest trade RayTrack holds for the wallet; with none, when RayTrack last saw it (a scan, an alert) or found it. Blank: no time recorded.",
      cell: (r) => <Activity r={r} /> },
    { key: "realised", label: "Performance", align: "right", orderKey: "realised",
      hint: "Realised P&L over the trades RayTrack holds, and the win rate the ledger measures now (90D, else Lifetime) — the same record as Good wallets and the wallet page. Blank: nothing measured yet — never $0 or 0%.",
      cell: (r) => <Performance r={r} recordsError={live.data?.records_error} /> },
    { key: "why", label: "Why found", secondary: true,
      cell: (r) => r.category
        ? <Badge tone="info" title={r.because ?? ""}>{r.category.replace(/_/g, " ")}</Badge>
        : r.found_as === "watch"
          ? <span className="small" title="Named by a /watch alert; no holder scan read its wallet worth">
              {r.because ?? "named by a /watch alert"}
            </span>
        : partsOf(r)[0] === "trader"
          ? <span className="small" title="Found by the token's top-traders walk; a holder scan never read its wallet worth">
              {r.trader?.realised_usd != null
                ? <span className={r.trader.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.trader.realised_usd)}</span>
                : <span className="muted" title={noRealised(r.trader).why}>{noRealised(r.trader).word}</span>}
              <span className="muted"> realised on the token{r.trader?.return_pct != null ? ` · ${r.trader.return_pct.toFixed(0)}%` : ""}</span>
              {/* The open bag, said as unrealised -- never folded into the
                  realised figure beside it -- with what it was valued at
                  and when. */}
              {r.trader?.unrealised_usd != null ? (
                <span title={r.trader.mark_usd != null ? `valued at ${price(r.trader.mark_usd)} a token${r.trader.mark_ts ? ` (${stamp(r.trader.mark_ts)})` : ""}` : undefined}>
                  {" · "}<span className={r.trader.unrealised_usd >= 0 ? "ok" : "bad"}>{usd(r.trader.unrealised_usd)}</span>
                  <span className="muted"> unrealised (open bag)</span></span>
              ) : r.trader?.still_holding && r.trader?.unrealised_why ? (
                <span className="muted" title={r.trader.unrealised_why}> · open bag not marked</span>
              ) : null}
            </span>
          // A classification, not a cell the record cannot fill (the
          // review, 2026-10-14): said as itself, never a blank.
          : <span className="muted small" title="Under $20K, and not dormant or fresh, by today's rule.">not a top wallet</span> },
    { key: "found", label: "Found on", secondary: true,
      cell: (r) => (
        <span>
          <TokenLink chain={r.chain} token={r.found_on.token} symbol={r.found_on.symbol} />
          <span className="muted small"
                title={[r.first_seen ? `first observed ${ago(r.first_seen)} ago` : null,
                        r.last_seen ? `last observed ${ago(r.last_seen)} ago` : null,
                        r.found_from_text ? `found from: ${r.found_from_text}` : null]
                  .filter(Boolean).join(" · ") || undefined}>
            {r.found_at ? ` · ${ago(r.found_at)} ago` : ""}{r.runs > 1 ? ` · ${r.runs} scans` : ""}</span>
          {partsOf(r).includes("holder") && partsOf(r).includes("trader") && r.trader && r.trader.token !== r.found_on.token && (
            <div className="muted small">
              trader on <TokenLink chain={r.chain} token={r.trader.token} symbol={r.trader.symbol} />
            </div>
          )}
          {/* The watched tokens a /watch alert named it on, newest first. */}
          {r.watch?.tokens?.length ? (
            <div className="muted small">
              /watch on {r.watch.tokens.slice(0, 3).map((t, i) => (
                <span key={t.token}>{i ? ", " : ""}<TokenLink chain={r.chain} token={t.token} symbol={t.symbol} /></span>
              ))}{r.watch.token_count > 3 ? ` +${r.watch.token_count - 3} more` : ""}
              {r.watch.last_ts ? ` · last ${ago(r.watch.last_ts)} ago` : ""}
            </div>
          ) : null}
        </span>
      ) },
    { key: "worth", label: "Worth", align: "right", orderKey: "worth", secondary: true,
      cell: (r) => (r.worth_usd != null ? usd(r.worth_usd)
        : <Blank why="No holder scan read this wallet's worth (a trader or /watch wallet only)." />) },
    { key: "position", label: "Holding", align: "right", orderKey: "position", secondary: true,
      cell: (r) => (r.position_usd != null ? usd(r.position_usd)
        : <Blank why="No holder scan read its holding of the token it was found on." />) },
    { key: "trades", label: "Trades", align: "right", orderKey: "trades", secondary: true,
      cell: (r) => (r.trades ? num(r.trades) : <Blank why="No trade recorded for this wallet yet." />) },
    { key: "history", label: "History", secondary: true,
      cell: (r) => {
        const [t, tone] = HISTORY[r.history] ?? [r.history.toLowerCase(), "muted"];
        return <Badge tone={tone}>{t}</Badge>;
      } },
    // RIGHT-aligned (the review, 2026-10-14): a tracked row has no Track,
    // and left-aligned its Open moved into Track's place, so the column
    // did not line up. Open and the menu now hold the right edge.
    { key: "actions", label: "", align: "right",
      cell: (r) => (
        <span className="gw-actions">
          {/* Tracked already: said in Found as, not offered again. Unknown
              (the tracking store did not answer) still offers Track -- the
              modal reads the wallet's own state. */}
          {!r.tracked && <TrackButton chain={r.chain} address={r.wallet} onTracked={() => live.reload()} />}
          <WalletRowActions chain={r.chain} address={r.wallet} />
        </span>
      ) },
  ];

  const both = counts?.["holder+trader"] ?? 0;
  // A narrow card folds Found as, the Verdict and Recent activity into the
  // wallet cell (above), so they leave the default columns there -- the
  // figures and Track / Open stay on screen. They stay in Columns
  // (`secondary`), so a person can still give one its own column.
  const FOLDED = ["found_as", "verdict", "activity"];
  const shown = compact
    ? columns.map((c) => (FOLDED.includes(c.key) ? { ...c, secondary: true } : c)) : columns;
  const lit = TILES.find((t) => t.k === verdict);
  return (
    <>
      {/* THE KPI ROW (the redesign brief, 172.jpg): the verdict counts ARE
          the page's summary, each a filter. Removed by you is a tile only
          while it lists something (or is the URL's filter): the owner's
          own act, apart from every verdict RayTrack reached (the
          wallet-pages QA, H2). On a phone the tiles sit two by two
          (`.dw-verdicts`), read whole, never cut. */}
      <div className="dw-verdicts">
        <SummaryRow min={150} label="Verdicts: each count is a filter">
          {TILES.filter(({ k }) => k !== "removed" || verdict === k || (vc?.REMOVED ?? 0) > 0)
            .map(({ k, ...t }) => {
              // No counts -- an older server, or unknown -- draws a dash,
              // never a zero.
              const n = !vc ? null : vc[VERDICT_STATE[k]];
              return (
                <VerdictTile key={k} label={t.label} dot={t.dot} n={n} total={vcSum}
                             basis={t.basis} title={t.title} on={verdict === k}
                             disabled={noVerdicts ? "This server does not judge this list yet." : undefined}
                             onPick={() => setVerdict(verdict === k ? "all" : k)} />
              );
            })}
        </SummaryRow>
      </div>

      {/* THE WORKSPACE CARD: which verdict it lists, its export and pager;
          the labelled fields; the wallets as row cards. */}
      <section className="card dw-card">
        <div className="card-head">
          <h2 className="card-title">{lit?.card ?? "Every wallet found"}</h2>
          <span className="card-actions">
            {lit && (
              <button className="ghost tiny" onClick={() => setVerdict("all")}
                      title="Clear the verdict filter: list every verdict again">
                Show every verdict
              </button>
            )}
            {/* THE DEFAULT VIEW'S OWN EXPORT. The page opens here, and its
                only menu exported the OTHER view -- a file about different
                wallets from the screen it was pressed on. Same chain, order
                and found-as filter as this list, every row rather than this
                page. */}
            <ExportMenu label="Export" run={(fmt) => {
              const p = new URLSearchParams({ fmt, order, found_as: foundAs });
              if (chain) p.set("chain", chain);
              if (verdict !== "all") p.set("verdict", verdict);
              if (group !== "all") p.set("group", group);
              return download(`/discovery/wallets/export?${p}`);
            }} />
            <Pager offset={offset} limit={PAGE} total={live.data?.total ?? null} onOffset={setOffset} />
          </span>
        </div>
        {/* ONE row of labelled fields (172.jpg): Chain, Found as, Type and
            Sort, each its word above its control. The chain strip is the
            page's; it draws nothing for a single chain, and its field goes
            with it (`.dw-chainfield`). */}
        <div className="lfields dw-filters">
          {chainField && <div className="lfield dw-chainfield"><span>Chain</span>{chainField}</div>}
          <FilterSelect label="Found as" value={foundAs} onChange={setFoundAs}
                     title="How each wallet was found — a scan's notable holder, one of a scanned token's top traders, a /watch alert — each including the wallets also found another way; and tracked, the listed wallets somebody tracks now."
                     options={[
                       ["all", "Any way"],
                       ["holder", fc ? `holders · ${num(fc.holder)}` : counts ? `holders · ${num(counts.holder + both)}` : "holders"],
                       ["trader", fc ? `top traders · ${num(fc.trader)}` : counts ? `top traders · ${num(counts.trader + both)}` : "top traders"],
                       ["watch", fc ? `from watches · ${num(fc.watch)}` : "from watches",
                        live.data && !fc ? "This server does not list /watch wallets yet." : undefined],
                       // A role, not a way found: the listed wallets somebody
                       // tracks now. Every tracked wallet is on the Tracked tab.
                       ["tracked", tc != null ? `tracked · ${num(tc)}` : "tracked",
                        live.data && tc === undefined ? "This server does not filter by tracked yet." : undefined],
                     ]} />
          <FilterSelect label="Type" value={group} onChange={setGroup}
                     title="The size or behaviour a holder was kept for at scan time. Traders have no size type."
                     options={GROUPS.map(([k, l]) => [k, l,
                       k !== "all" && noVerdicts ? "This server does not filter by type yet." : undefined])} />
          <FilterSelect label="Sort" value={order} onChange={setOrder}
                     title="The order of the whole list, from the database. The column headers sort the same way."
                     options={ORDER_OPTIONS} />
        </div>
        {live.data?.error && <p className="action failed" role="alert">{live.data.error}</p>}
        <div className="dw-table" ref={tableBox}>
          <Body live={live}
                empty={live.data?.error ? live.data.error
                  : verdict !== "all" || group !== "all"
                  ? "No wallet matches these filters."
                  : foundAs === "tracked"
                  ? "None of the wallets found here is tracked yet. Every tracked wallet is on the Tracked tab."
                  : foundAs === "trader"
                  ? "No trader yet. Every /scan or Discovery run on a Solana token walks its top traders; they land here when the walk finishes."
                  : foundAs === "watch"
                  ? "No /watch alert has named a wallet yet. When a watched token's buyer trips a judge, the wallet lands here with the token."
                  : "No top wallets yet. Run a Discovery scan on a contract; the wallets it keeps land here."}>
            {(d) => (
              <DataTable
                rows={d.rows} columns={shown} dense box variant="cards"
                // v2: the six-column default (2026-10-14) -- a choice saved
                // under the old eleven-column table cannot hide a new column.
                tableId="discovered-wallets-v2"
                rowKey={(r) => `${r.chain}:${r.wallet}`}
                onRow={(r) => peek("wallet", r.chain, r.wallet)}
                serverSort={{ by: order, dir: "desc",
                              // "recent" included, so there IS a way back to
                              // the default. Clicking a sorted column used to
                              // cycle between the four value sorts only, and
                              // "newest first" was reachable solely by editing
                              // the URL or reloading the page.
                              keys: ["recent", "worth", "position", "trades", "realised"],
                              set: setOrder }}
                // The ORDER the list is in (the review, 2026-10-14: it always
                // said "newest found first", also under a Performance sort).
                // "Over the whole list" is the server-sort cue's, beside it.
                // Words that hold on a phone too (the QA's M9: "hover" means
                // nothing on touch); a blank cell still carries its reason as
                // its tooltip and its label for a screen reader.
                note={`${upper(ORDER_WORDS[order] ?? ORDER_WORDS.recent)}. A blank cell means nothing is recorded there — never a zero.`}
              />
            )}
          </Body>
        </div>
      </section>
    </>
  );
}

// TRACKED WALLET PERFORMANCE (owner section 43), a PORTFOLIO WORKSPACE.
//
// The redesign override (owner, 2026-10-15, docs: the redesign brief): "The
// main pages must look visibly and meaningfully different in hierarchy,
// composition and usability" -- the 2026-10-14 page was a strip of tiles
// over a list of collapsed accordion rows, every figure the same size. It
// is now, in the brief's order:
//   1. the title and ONE line of purpose (the method one hover away, beside
//      ONE live pill), the primary action -- track a wallet by its address;
//   2. the scope as labelled fields (Whose / Chain, 172.jpg) with when the
//      server built the figures and the export;
//   3. the money as KPI cards (172.jpg's "Realized Profit $10,770.84"):
//      realised, unrealised ONLY when every open bag is priced and costed,
//      open value, active 24h, DCA adds 7d -- each with its basis line;
//   4. the main column: ONE LARGE CARD PER WALLET, always open -- who it is,
//      where its alerts go and since when, Alerts / Open wallet / Edit
//      tracking, four figure tiles (realised, open value with its
//      unrealised, last trade, the 30-day line), its LARGEST few positions
//      as a compact list and its newest few moves as a short timeline, each
//      line to that token's Tracked Alerts thread, the rest one link away;
//   5. the side column: EVERY wallet in view as one compact row (realised,
//      open value, last trade) that jumps to its card -- sticky beside the
//      cards, so the comparison is on screen at every scroll, and above
//      them when the content column is narrow.
//
// The review of the first build (2026-10-15, M1/M2/L3): the side column
// held latest moves and largest positions -- both repeated the first card
// right beside it (cards are newest-trade first) -- and ended at y=1570 of a
// 6,059px page, a dead right third for the rest; every card drew up to 8
// position rows and 5 moves, so comparing wallets meant scrolling it all.
//
// One read (`/tracked-wallets`, the ONE ledger batched once per chain,
// cached 45s on the server) on ONE clock at the `active` tier, so the page
// follows a streamed wallet within half a minute of the trade. The page
// prints when the server BUILT the figures (`generated_at`), never only the
// browser's fetch time, and every sum over priced positions says how much
// it covers ("at least", "on K of N open positions priced").
//
// A blank is a figure RayTrack cannot establish -- a wallet with no recorded
// trades has no P&L, not a P&L of $0 -- and an unrealised total is shown
// only while every open bag has a stored price AND a known cost: the
// ledger's sum covers the priced ones only, so with one bag left out it is
// a partial number that reads like a total.

import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { download } from "../lib/api";
import { LineChart, Spark } from "../lib/charts";
import { Icon } from "../lib/icons";
import { scrollBehavior } from "../lib/motion";
import { useNickname } from "../lib/nicknames";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { ExportMenu } from "../components/WalletActions";
import { Segmented } from "../components/Segmented";
import { useChainSupport } from "../components/ChainTabs";
import { TrackButton, TrackWalletModal } from "../components/TrackWalletModal";
import {
  trackedAlertsHref, type EntrySummary, type PerfDay, type TrackedPerformance,
  type TrackedPosition, type TrackedRowWithHistory, type TrackedTrade,
} from "../lib/tracked";
import {
  Badge, Body, Chain, Freshly, NoteTip, StaleNote, Tip, TokenLink,
  WalletLink, ago, clock, num, pct, short, stamp, usd,
} from "../lib/ui";
import { HeadCount, PageHeader } from "../components/PageHeader";
import { EmptyBlock, PartialBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

const WHO: [string, string][] = [["mine", "My tracked"], ["all", "Every streamed"]];
const CHAINS: [string, string][] = [["all", "All"], ["solana", "Solana"], ["evm", "EVM"]];
/** Lines of recent activity on a card; every trade is on the wallet page.
 *  At most the service's RECENT_SHOWN, or "Every trade" would never show. */
const ACTIVITY_SHOWN = 3;
/** Positions on a card: its largest priced bags (the service sends them
 *  value-first); the rest are counted in one link to the wallet page. At
 *  most the service's POSITIONS_SHOWN, so that count stays exact. */
const POSITIONS_ON_CARD = 3;

type Summary = TrackedPerformance["summary"];

/** A holding time in words: 3d 4h, 5h 12m, 40m. */
function held(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const m = Math.floor(seconds / 60);
  const h = Math.floor(m / 60);
  const d = Math.floor(h / 24);
  if (d >= 1) return `${d}d ${h % 24}h`;
  if (h >= 1) return `${h}h ${m % 60}m`;
  return `${Math.max(0, m)}m`;
}

function Money({ v }: { v: number | null | undefined }) {
  if (v === null || v === undefined) return <span className="muted">—</span>;
  return <span className={v > 0 ? "ok" : v < 0 ? "bad" : ""}>{usd(v)}</span>;
}

/** Green for money made, red for money lost, plain for nothing or unknown. */
const toneOf = (v: number | null | undefined) =>
  v === null || v === undefined || v === 0 ? "" : v > 0 ? "ok" : "bad";

/** The return of the bag held NOW: its unrealised over its cost (both over
 *  the priced share, the ledger's own figures). Null when either is unknown
 *  or nothing priced is held -- never 0%. */
function heldPct(p: TrackedPosition): number | null {
  if (p.unrealised_usd === null || p.unrealised_usd === undefined || !p.cost_basis_usd) return null;
  return (100 * p.unrealised_usd) / p.cost_basis_usd;
}

/** A dollar figure that is a floor says so -- "at least $1.2K" -- when
 *  part of what it sums could not be priced. A dash stays a dash. */
function atLeast(v: number | null | undefined, floor: boolean): string {
  if (v === null || v === undefined) return "—";
  return floor ? `at least ${usd(v)}` : usd(v);
}

/** "on 3 of 5 open positions priced" -- or nothing when every open position
 *  has a stored price (or none is open). */
function pricedOf(valued: number | null | undefined,
                  unvalued: number | null | undefined): string | undefined {
  const k = valued ?? 0;
  const u = unvalued ?? 0;
  if (!u) return undefined;
  return `on ${num(k)} of ${num(k + u)} open positions priced`;
}

function qty(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  if (a >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  if (v === 0) return "0";
  return num(v, a < 10 ? 2 : 0);
}

const plural = (n: number, one: string, many = `${one}s`) => (n === 1 ? one : many);

/** An unrealised figure, or why it is left out. Shown only when every open
 *  bag has a stored price AND a known cost (`uncosted_positions`: priced,
 *  no priced buy): the ledger's sum is over those only, so with any bag
 *  left out it is a partial number. The partial sum stays one hover away.
 *  `open` is a count the ledger ANSWERED with: a ledger that did not answer
 *  is the caller's to say, never folded in here as a finding. */
type Unrealised = { v: number | null; why: string | null; partial: number | null;
                    /** The why in a tile's few words: "1 of 10 unpriced". */
                    short?: string };
function unrealisedOf(v: number | null | undefined, open: number,
                      unvalued: number | null | undefined,
                      uncosted: number | null | undefined): Unrealised {
  if (!open) return { v: null, why: "no open position on record", partial: null };
  const u = unvalued ?? 0;
  const c = uncosted ?? 0;
  if (u || c) {
    const lack = u && c ? "unpriced or of unknown cost" : u ? "unpriced" : "of unknown cost";
    return { v: null, partial: v ?? null, short: `${num(u + c)} of ${num(open)} ${lack}`,
             why: `${num(u + c)} of ${num(open)} open ${plural(open, "position")} ${lack}, so no total` };
  }
  if (v === null || v === undefined)
    return { v: null, why: "no open position has a recent price", partial: null,
             short: "no open position has a recent price" };
  return { v, why: null, partial: null };
}

/** A blank's why, with the partial sum one hover away when there is one. */
function BlankWhy({ why, partial }: { why: string; partial: number | null }) {
  if (partial === null) return <>{why}</>;
  return (
    <Tip label={`${why}. A partial sum would read ${usd(partial)}.`}
         tip={`A partial sum would read ${usd(partial)}: it covers only the open bags `
           + "with a stored price and a known cost, so it is not shown as a total."}>
      {why}
    </Tip>
  );
}

/** The 30-day line on a card: total P&L per stored day, else realised when
 *  no day could price the open positions. A missing day is a gap. Fewer
 *  than two days draws nothing: not tracked long enough is not flat. */
function PerfSpark({ days }: { days: PerfDay[] | undefined }) {
  const rows = days ?? [];
  if (rows.length < 2) return null;
  const useTotal = rows.some((d) => d.total_pnl_usd !== null);
  const pick = (d: PerfDay) => (useTotal ? d.total_pnl_usd : d.realised_usd);
  const byDay = new Map(rows.map((d) => [d.day, d]));
  const pts: (number | null)[] = [];
  for (let day = rows[0].day; day <= rows[rows.length - 1].day; day += 86400) {
    const d = byDay.get(day);
    pts.push(d ? pick(d) : null);
  }
  const real = pts.filter((v): v is number => v !== null);
  const tone = real.length >= 2 && real[real.length - 1] < real[0] ? "bad" : "ok";
  return (
    <span className="tw-spark"
          title={`${useTotal ? "Total" : "Realised"} P&L per day, last ${rows.length} stored days`}>
      <Spark points={pts} width={160} height={36} tone={tone} />
    </span>
  );
}

/** THE LEAD CHART (owner, 2026-10-24, the Option Tracker reference: a
 *  portfolio page leads with its performance). Realised P&L summed over the
 *  wallets in view, per stored day, from each card's `series_30d` (the same
 *  read -- no new clock). A wallet counts from its OWN first stored day
 *  (before it, it was not being snapshotted); after that, a day it has no
 *  row for is a gap for the whole line -- never a sum of the wallets that
 *  happened to be read. The day a wallet joins is a marker: its realised
 *  total arrives as a step, which is not money made that day. A wallet
 *  with no realised result that day adds nothing (unknown is not $0).
 *  Realised only: a total would mix priced and unpriced open bags. */
function PortfolioChart({ rows }: { rows: TrackedRowWithHistory[] }) {
  const series = rows.map((r) => r.series_30d ?? []).filter((d) => d.length > 0);
  if (series.length === 0) return null;
  const maps = series.map((d) => new Map(d.map((x) => [x.day, x])));
  const starts = series.map((d) => d[0].day);
  const first = Math.min(...starts);
  const last = Math.max(...series.map((d) => d[d.length - 1].day));
  const points: { x: number; y: number | null }[] = [];
  for (let day = first; day <= last; day += 86400) {
    let sum = 0;
    let known = 0;
    let missing = false;
    maps.forEach((m, i) => {
      if (day < starts[i]) return;
      const d = m.get(day);
      if (!d) { missing = true; return; }
      if (d.realised_usd != null) { sum += d.realised_usd; known += 1; }
    });
    points.push({ x: day, y: missing || known === 0 ? null : sum });
  }
  const days = points.filter((p) => p.y !== null).length;
  const named = rows.filter((r) => (r.series_30d ?? []).length > 0);
  const markers = named
    .map((r, i) => ({ x: starts[i], label: `${r.nickname || short(r.address)} joined the line (its realised total arrives at once)`, kind: "join" }))
    .filter((m) => m.x > first);
  return (
    <section className="card tw-chart">
      <div className="card-head">
        <h2 className="card-title">Realised P&amp;L over time</h2>
        <span className="muted small">
          {series.length} wallet{series.length === 1 ? "" : "s"} · {days} stored day{days === 1 ? "" : "s"}
        </span>
      </div>
      <LineChart points={points} height={200} area grid zeroLine markers={markers}
                 format={(v) => usd(v)}
                 xLabel={(x) => new Date(x * 1000).toLocaleDateString(undefined,
                   { timeZone: "UTC", month: "short", day: "numeric" })}
                 note="Needs two stored days to draw: one snapshot is taken a day." />
    </section>
  );
}

/** What the 30-day line is drawn from, in words, for the tile's quiet line. */
function sparkBasis(days: PerfDay[] | undefined): string {
  const rows = days ?? [];
  if (rows.length < 2) return "needs two stored days to draw";
  const total = rows.some((d) => d.total_pnl_usd !== null);
  return `${total ? "total" : "realised"} P&L per day · ${num(rows.length)} stored days`;
}

/** Said once, in the card's tracking note: older entries were never kept,
 *  so none is not "it never entered" (the wallet-pages QA, L7: "recorded
 *  from this release on" is a developer's sentence). */
const ENTRIES_CAVEAT = "Entries before tracking began were not kept.";

/** What became of its entries, in one line -- drawn only when there is one
 *  to say (the review, L6: "No entry recorded yet; entries before tracking
 *  began were not kept." was the same sentence on 7 of 9 cards; its caveat
 *  is the tracking note's now). A peak never measured is left out of
 *  "best", and said. */
function EntryLine({ e }: { e: EntrySummary | null | undefined }) {
  if (!e) return <span className="muted">Entries could not be read.</span>;
  if (!e.total) return null;
  const best = e.best_peak === null ? null : `${e.best_peak.toFixed(e.best_peak >= 10 ? 0 : 1)}x`;
  return (
    <span>
      {num(e.total)}{e.capped ? "+" : ""} entr{e.total === 1 ? "y" : "ies"}
      {" · "}{num(e.open)} open · {num(e.exited)} exited
      {" · "}{num(e.hit_2x)} reached 2x{e.hit_10x ? ` (${num(e.hit_10x)} 10x)` : ""}
      {best && <> · best peak <b>{best}</b></>}
      {e.unmeasured > 0 && <em className="muted small"> · {num(e.unmeasured)} never priced after the buy</em>}
    </span>
  );
}

// ---------------------------------------------------------------- summary --

/** A count over the wallets whose ledger answered: a floor while any did
 *  not ("at least 3"), and a dash -- never a 0 -- when it found none and
 *  some were not read: that 0 is no finding. */
function countOf(v: number | null | undefined, unread: number): string {
  if (v === null || v === undefined) return "—";
  if (!unread) return num(v);
  return v ? `at least ${num(v)}` : "—";
}

/** The list's money as KPI cards, each with its basis. A FAILED READ IS NOT
 *  A FINDING (the 2026-10-14 review): a blank says whether the ledger did
 *  not answer (`unread`, said first) or answered with nothing ("no recorded
 *  trade in this view"); while any ledger did not answer, every figure over
 *  the rest says so -- counts are floors or a dash, unrealised has no total
 *  -- and when NONE answered the row is ONE block, not five cards each
 *  repeating it (the shared `PartialBlock`: the list was read, the ledgers
 *  were not).
 *  The redesign (2026-10-15): the Unrealised card is drawn ONLY when its
 *  total is reliable -- every open bag priced and costed, every ledger read.
 *  Otherwise it is left out (a dash card read as a fifth figure of equal
 *  weight) and its why rides Open value's basis, the partial sum one hover
 *  away: four cards, or five, and the row balances itself either way. */
function SummaryTiles({ s, onRetry }: { s: Summary; onRetry?: () => void }) {
  const n = s.wallets ?? 0;
  const unread = s.unread ?? 0;
  const read = Math.max(0, n - unread);
  if (unread > 0 && !read) {
    return (
      <PartialBlock
        title={`RayTrack's ledger could not be read for ${n === 1 ? "this wallet" : `any of the ${num(n)} wallets`} in this view`}
        read={["the tracked list"]}
        failed={[n === 1 ? "this wallet's ledger" : `the ledgers of all ${num(n)} wallets`]}
        note="Realised, unrealised, open value, activity and DCA adds are left out until it answers — never shown as zero. This page reads it again on its own."
        onRetry={onRetry} />
    );
  }
  const over = s.with_realised ?? s.with_pnl;
  const unreadNote = unread ? ` · ${num(unread)} of ${num(n)} could not be read` : "";
  // A blank's why. With some ledgers unread it LEADS with that, and what the
  // rest answered is said as the rest's -- never as the view's finding.
  const lead = (rest: string, plain: string) => unread
    ? `${num(unread)} of ${num(n)} could not be read · ${rest}`
    : plain;
  // Read, and nothing recorded (an EVM view of saved wallets): an empty
  // answer, never a failure. `with_trades` absent (an older build) = some.
  const nothing = (s.with_trades ?? 1) === 0;
  const noTrade = lead("no recorded trade among the rest", "no recorded trade in this view");
  const open = s.open_positions;
  const un: Unrealised = unread
    ? { v: null, partial: s.unrealised_usd ?? null,
        why: `${num(unread)} of ${num(n)} ${plural(n, "ledger")} could not be read, so no total` }
    : open == null ? { v: null, why: noTrade, partial: null }
    : unrealisedOf(s.unrealised_usd, open, s.unvalued_positions, s.uncosted_positions);
  // Why the Unrealised card is not drawn, said on Open value -- only when
  // there ARE open bags (with none, Open value's own basis already says so)
  // and every ledger answered: an unread one is already Open value's first
  // line, and saying it twice read as two problems.
  const unLeftOut = !unread && un.v == null && !!open && un.why;
  const dca = s.dca_adds_7d ?? null;
  // A floor says so in words, quieter than the figure (as on the cards), so
  // the figure keeps its line in a narrow card.
  const openValue = s.value_usd != null && ((s.unvalued_positions ?? 0) > 0 || unread > 0)
    ? <><span className="tw-floor">at least</span> {usd(s.value_usd)}</> : atLeast(s.value_usd, false);
  // Four across down to a 1024 window (the review, L1: at min 190 they went
  // 2x2, 340px tall, and the workspace fell below the fold): `.tw-kpis`
  // sets the figures a size smaller while the row is narrow.
  return (
    <div className="tw-kpis">
    <SummaryRow label="Your tracked wallets at a glance" min={150}>
      <SummaryTile label="Realised P&L" value={<Money v={s.realised_usd} />}
            basis={s.realised_usd == null
              ? (nothing ? noTrade
                : lead("no sale with a known result among the rest",
                       "no sale with a known result on record yet"))
              : `over the ${num(over)} ${plural(over, "wallet")} with a realised result${unreadNote}`} />
      {/* Both are sums over the PRICED open positions: an unrealised total
          is drawn only when it covers every open bag of every wallet; open
          value is a floor that says how many it covers. */}
      {un.v != null && (
        <SummaryTile label="Unrealised P&L" value={<Money v={un.v} />}
              basis={un.why ? <BlankWhy why={un.why} partial={un.partial} />
                : `on all ${num(open)} open ${plural(open ?? 0, "position")}, priced and costed`} />
      )}
      <SummaryTile label="Open value" value={openValue}
            basis={open == null ? noTrade
              : !open ? lead("no open position among the rest", "no open position on record")
              : <>
                  {`${pricedOf(s.valued_positions, s.unvalued_positions)
                    ?? `${num(open)} open ${plural(open, "position")}, all priced`}${unreadNote}`}
                  {unLeftOut && <span className="tw-basis-why">
                    <BlankWhy why={`no unrealised total · ${un.short ?? un.why}`} partial={un.partial} />
                  </span>}
                </>} />
      <SummaryTile label="Active 24h" value={countOf(s.active_24h, unread)}
            basis={unread && !s.active_24h
              ? lead("none of the rest traded in the last 24h", "")
              : `of ${num(n)} ${plural(n, "wallet")} traded in the last 24h${unreadNote}`} />
      <SummaryTile label="DCA adds 7d" value={countOf(dca, unread)}
            basis={dca == null ? noTrade
              : !dca ? lead("none of the rest bought into an open position in 7 days",
                            "no buy into an open position in 7 days")
              : `${s.dca_usd_7d != null
                  ? `${atLeast(s.dca_usd_7d, s.dca_usd_floor_7d || unread > 0)} across the priced adds`
                  : "none of the adds was priced"}${unreadNote}`} />
    </SummaryRow>
    </div>
  );
}

// ------------------------------------------------------------------ cards --

const chainOf = (r: TrackedRowWithHistory) => (r.chain === "evm" ? "ethereum" : r.chain);
const walletHref = (r: TrackedRowWithHistory) =>
  `/admin/wallets/${chainOf(r)}/${r.address}?from=tracked`;
/** The name a person reads in a list: the row's nickname, else the address. */
const nameOf = (r: TrackedRowWithHistory) => r.nickname || short(r.address, 4, 4);

/** The card's mark: the wallet's initials (two words: their first letters;
 *  one word: its first two), or the address's first two characters.
 *  Decoration only -- the name beside it is the title. */
function Avatar({ r }: { r: TrackedRowWithHistory }) {
  const name = useNickname(r.address) || r.nickname || "";
  const words = name.trim().split(/\s+/).filter(Boolean);
  const mark = words.length >= 2 ? `${words[0][0]}${words[1][0]}`
    : words.length === 1 ? words[0].slice(0, 2)
    : r.address.replace(/^0x/i, "").slice(0, 2);
  return <span className="tw-avatar" aria-hidden="true">{mark.toUpperCase()}</span>;
}

/** One figure tile: its label, its value, ONE quiet line under it. */
function Fig({ label, title, children, sub }: {
  label: string; title?: string; children: React.ReactNode; sub?: React.ReactNode;
}) {
  return (
    <div className="tw-fig" title={title}>
      <em>{label}</em>
      <b>{children}</b>
      {sub && <small>{sub}</small>}
    </div>
  );
}

/** Where its alerts go: the rooms with alerts on behind a bell, a room it
 *  is only saved in as itself, other people's lists counted, never named. */
function Rooms({ r }: { r: TrackedRowWithHistory }) {
  const lists = r.lists ?? [];
  const on = lists.filter((l) => l.alerts);
  const off = lists.filter((l) => !l.alerts);
  return (
    <>
      {on.length > 0 && (
        <span className="tw-alerts-to"
              title={on.map((l) => `alerts on in ${l.room_label}: ${
                (l.alerts_on ?? ["buys (legacy list)"]).join(", ")}`).join("\n")}>
          <Icon name="bell" size={13} />
          Alerts to {on.map((l) => l.room_label).join(" · ")}
        </span>
      )}
      {off.map((l) => (
        <Badge key={l.room} tone="muted" title={`in ${l.room_label}, alerts off`}>
          {l.room_label} · alerts off
        </Badge>
      ))}
      {r.tracked_by_others > 0 && (
        <Badge tone="muted" title="Other people's lists: counted, never named">
          +{r.tracked_by_others} other list{r.tracked_by_others === 1 ? "" : "s"}
        </Badge>
      )}
    </>
  );
}

/** The card's four figure tiles, each only what the ledger produced:
 *  realised (its closed record under it), open value (its unrealised under
 *  it when every open bag is priced and costed, else why not), the last
 *  trade (its 7 days under it, DCA adds included), and the 30-day line. */
function CardFigures({ r, un }: { r: TrackedRowWithHistory; un: Unrealised | null }) {
  const t = r.totals;
  if (!t) return null;
  const open = t.open_positions ?? 0;
  const unFloor = (t.unvalued_positions ?? 0) > 0;
  const spark = <PerfSpark days={r.series_30d} />;
  return (
    <div className="tw-figs">
      <Fig label="Realised P&L"
           title={t.realised_usd == null ? "nothing sold with a known result on record yet"
             : "realised P&L, from RayTrack's ledger"}
           sub={<>
             {t.win_rate_pct != null
               ? <span title="closed positions with a known result that made money">
                   won {num(t.won_closed)} of {num(t.graded_closed)} closed · {num(t.win_rate_pct, 1)}%
                 </span>
               : t.realised_usd == null ? "no sale with a known result yet" : null}
             {t.positions_without_cost ? (
               <span className="warn" title="proceeds are real; the profit on them is unknown">
                 {" · "}{num(t.positions_without_cost)} sold at an unknown cost
               </span>
             ) : null}
           </>}>
        <Money v={t.realised_usd} />
      </Fig>
      <Fig label="Open value"
           title={open ? `open positions valued at the newest stored price${
             pricedOf(t.valued_positions, t?.unvalued_positions)
               ? ` — ${pricedOf(t.valued_positions, t?.unvalued_positions)}` : ""}` : undefined}
           sub={!open ? "no open position on record"
             : un && un.v != null
               ? <span title="on every open position, each priced and costed">
                   <Money v={un.v} /> unrealised
                 </span>
             : un?.why ? <BlankWhy why={`no unrealised total · ${un.short ?? un.why}`} partial={un.partial} /> : null}>
        {/* A floor says so in words, quieter than the figure, so the
            figure keeps one line in a narrow tile. */}
        {!open ? <span className="muted">None open</span>
          : t.value_usd == null ? <span className="muted">—</span>
          : unFloor ? <><span className="tw-floor">at least</span>{usd(t.value_usd)}</>
          : usd(t.value_usd)}
      </Fig>
      {/* The accumulated DCA: how many adds and the dollars across the
          priced ones -- "at least" when some add was not priced, and a token
          whose adds were all unpriced says so, never $0. */}
      <Fig label="Last trade"
           title={r.last_activity_ts ? stamp(r.last_activity_ts) : "no recorded trade"}
           sub={<span title={r.dca_tokens.length
             ? r.dca_tokens.map((d) => `${d.symbol ?? short(d.token, 4, 4)} ×${d.adds} · ${
                 d.usd == null ? "unpriced" : atLeast(d.usd, d.usd_floor)}`).join(", ")
             : "DCA add: a buy into a position already open"}>
             {num(r.buys_7d)} {plural(r.buys_7d ?? 0, "buy")} · {num(r.sells_7d)} {plural(r.sells_7d ?? 0, "sell")}
             {r.dca_adds_7d ? <> · {num(r.dca_adds_7d)} DCA {plural(r.dca_adds_7d, "add")}{
               r.dca_usd_7d == null ? "" : ` (${atLeast(r.dca_usd_7d, r.dca_usd_floor_7d)})`}</> : null}
             {" "}in 7d
           </span>}>
        {r.last_activity_ts ? `${ago(r.last_activity_ts)} ago` : <span className="muted">—</span>}
      </Fig>
      <Fig label="30 days" sub={sparkBasis(r.series_30d)}>
        {r.series_30d && r.series_30d.length >= 2 ? spark
          : <span className="muted tw-fig-quiet">Not enough days</span>}
      </Fig>
    </div>
  );
}

/** Current positions as a COMPACT LIST: the card's largest priced bags with
 *  a known cost (the service sends them value-first), each ONE row -- the
 *  token with its size and how long it is held, its value over its cost,
 *  the held bag's return -- and every other bag (no recent price, an
 *  unknown cost, past the card's few or the payload's cut) counted in ONE
 *  line, never a row of dashes. The review (2026-10-15, M2/L5): eight table
 *  rows per card, nine cards over, was the long page the owner rejected,
 *  and a `Table` drew a scrollbar track under rows that never scroll. */
function Positions({ r }: { r: TrackedRowWithHistory }) {
  const chain = chainOf(r);
  const priced = r.positions.filter((p) => p.value_usd != null && p.unrealised_usd != null);
  const unpriced = r.positions.filter((p) => p.value_usd == null);
  const uncosted = r.positions.filter((p) => p.value_usd != null && p.unrealised_usd == null);
  const shown = priced.slice(0, POSITIONS_ON_CARD);
  // Priced bags past the card's few, and bags past the payload's cut.
  const more = (priced.length - shown.length) + (r.positions_more ?? 0);
  const names = (xs: TrackedPosition[]) => xs.map((p) => p.symbol ?? short(p.token, 4, 4)).join(", ");
  const sum = (xs: (number | null)[]) => xs.reduce<number>((a, v) => a + (v ?? 0), 0);
  const rest: React.ReactNode[] = [];
  if (unpriced.length) {
    const costed = unpriced.filter((p) => p.cost_basis_usd);
    rest.push(
      <span key="u" title={`${names(unpriced)}: no stored price under a day old, so no value`}>
        {num(unpriced.length)} without a recent price ({names(unpriced)})
        {costed.length ? ` · cost ${costed.length < unpriced.length ? "at least " : ""}${
          usd(sum(costed.map((p) => p.cost_basis_usd)))}` : ""}
      </span>);
  }
  if (uncosted.length) {
    rest.push(
      <span key="c" title={`${names(uncosted)}: no priced buy of these is in RayTrack's ledger, so the cost is unknown, not zero`}>
        {num(uncosted.length)} at an unknown cost ({names(uncosted)}) · worth {usd(sum(uncosted.map((p) => p.value_usd)))}
      </span>);
  }
  if (more) {
    // Past the payload's cut, counted from the WHOLE book's totals: the cut
    // sorts unpriced bags last, so a bag past it may have no value at all
    // -- "+N smaller" claimed a size the record does not have (the review).
    // The card's own few cut only priced, costed bags, so the breakdown
    // stays the payload cut's.
    const t = r.totals;
    const past = [
      [Math.max(0, (t?.unvalued_positions ?? 0) - unpriced.length), "without a recent price"],
      [Math.max(0, (t?.uncosted_positions ?? 0) - uncosted.length), "at an unknown cost"],
    ].filter(([k]) => k).map(([k, w]) => `${num(k as number)} ${w}`);
    rest.push(
      <Link key="m" to={walletHref(r)}>
        +{num(more)} more on the wallet page{past.length ? ` (${past.join(", ")})` : ""}
      </Link>);
  }
  if (!shown.length && !rest.length) return <p className="tw-none">No open position on record.</p>;
  return (
    <>
      {shown.length > 0 && (
        <ul className="tw-pos">
          {shown.map((p) => (
              <li key={p.token}>
                <span className="tw-pos-tok"
                      title={`held ${held(p.hold_seconds)} · ${num(p.buys)} ${plural(p.buys ?? 0, "buy")}${
                        p.sells ? ` · ${num(p.sells)} ${plural(p.sells, "sell")}` : ""}${
                        p.last_buy_ts ? ` · last buy ${stamp(p.last_buy_ts)}` : ""}`}>
                  <TokenLink chain={chain} token={p.token} symbol={p.symbol} />
                  <span className="muted small">{qty(p.qty)} · held {held(p.hold_seconds)}</span>
                </span>
                {/* Its value at the newest stored price over the cost of the
                    bag held now; the accumulated buy size (every priced buy
                    of the token on record, lifetime, "at least" when some
                    buy was not priced) is on the cost's hover -- the
                    owner's "accumulated buy size", evidence on demand. */}
                <span className="pair tw-pos-val">
                  <b title={`at the newest stored price${
                    p.price_age != null ? `, read ${held(p.price_age)} ago` : ""}`}>{usd(p.value_usd)}</b>
                  <span title={`bought ${atLeast(p.invested_usd, p.invested_floor)} across ${
                    num(p.buys)} ${plural(p.buys ?? 0, "buy")}${
                    p.avg_entry_usd != null ? ` · average entry ${usd(p.avg_entry_usd)}` : ""}${
                    p.invested_floor ? " · some buys were not priced" : ""}`}>
                    cost {usd(p.cost_basis_usd)}
                  </span>
                </span>
                {/* The HELD bag's return -- unrealised over the cost held
                    now -- so cost, value and return read as one row. The
                    whole position's return (realised included) read +70%
                    beside $720 -> $1.1K (the review); it stays one hover
                    away, named as what it is. */}
                <span className={`tw-pnl ${toneOf(heldPct(p))}`}
                      title={`unrealised ${usd(p.unrealised_usd)} on the ${usd(p.cost_basis_usd)} cost held now${
                        p.realised_usd ? ` · realised ${usd(p.realised_usd)} on earlier sales` : ""}${
                        p.roi_pct != null ? ` · whole position ${pct(p.roi_pct)}, realised included` : ""}`}>
                  {pct(heldPct(p))}
                </span>
              </li>
          ))}
        </ul>
      )}
      {rest.length > 0 && (
        <p className="tw-rest muted small">
          {rest.map((x, i) => <span key={i}>{i > 0 && " · "}{x}</span>)}
        </p>
      )}
    </>
  );
}

/** One ledger row in words. A DCA add is a buy into a bag already open on
 *  record (the service's own definition); a sale says the share of the
 *  recorded bag it took, from the quantities -- never a new position, which
 *  RayTrack cannot verify from a record that starts when tracking did.
 *  The review's two rules (2026-10-14): "Sold all" only when the LEDGER
 *  closed the bag (`bag_closed`, its own dust rule; a 99.6% sale is "Sold
 *  99%" while the card still counts the bag open), and a sale's colour is
 *  its money -- green made, red lost, plain unknown -- never red for every
 *  exit; a buy is no money yet, so it is the accent, not green. */
function actOf(x: TrackedTrade): { word: string; tone: "ok" | "bad" | "info" | "muted"; why: string } {
  const b = x.position_before;
  const a = x.position_after;
  if (x.side === "buy") {
    return b != null && b > 0
      ? { word: "DCA add", tone: "info", why: "a buy into a position already open on record" }
      : { word: "Bought", tone: "info", why: "a buy into no open position on record" };
  }
  if (x.side === "sell") {
    const r = x.realised_usd;
    const tone = r === null || r === undefined || r === 0 ? "muted" : r > 0 ? "ok" : "bad";
    const money = r === null || r === undefined ? "realised unknown" : `realised ${usd(r)}`;
    if (x.bag_closed ?? (a === 0)) {
      return { word: "Sold all", tone, why: `the whole bag on record · ${money}` };
    }
    if (b != null && b > 0 && a != null) {
      const share = Math.min(99, Math.max(1, Math.round((100 * (b - a)) / b)));
      return { word: `Sold ${share}%`, tone, why: `that share of the bag on record · ${money}` };
    }
    return { word: "Sold", tone, why: `a sale; the bag before it is not on record · ${money}` };
  }
  return { word: x.side, tone: "muted", why: x.side };
}

/** One timeline line: the dot carries the move's colour (a buy the accent,
 *  a sale its money), the word and token, the size, the bag before and
 *  after, and when. The whole line is one link to that wallet's cards on
 *  that token in Tracked Alerts. */
function TimelineItem({ r, x }: { r: TrackedRowWithHistory; x: TrackedTrade }) {
  const a = actOf(x);
  const name = x.symbol ?? short(x.token, 4, 4);
  return (
    <li className="tw-ev" data-tone={a.tone}>
      <Link className="tw-act" to={trackedAlertsHref(r.chain, r.address, x.token)}
            title={`${a.why}${x.ts ? ` · ${stamp(x.ts)}` : ""} — this wallet's cards on ${name} in Tracked Alerts`}>
        <span className="tw-act-what"><b className="tw-act-word">{a.word}</b> <span className="tw-act-tok">{name}</span></span>
        <span className="tw-act-usd" title={x.usd == null ? (x.usd_basis ?? "unpriced") : undefined}>
          {x.usd == null ? <span className="muted">unpriced</span> : usd(x.usd)}
        </span>
        <span className="tw-act-pos muted small">
          {qty(x.position_before)} → {qty(x.position_after)}
        </span>
        <span className="tw-act-when muted small">{x.ts ? `${ago(x.ts)} ago` : "—"}</span>
      </Link>
    </li>
  );
}

/** The latest few trades as a short timeline, each a link to this wallet's
 *  cards on that token in Tracked Alerts (the thread). */
function Activity({ r }: { r: TrackedRowWithHistory }) {
  const rows = r.recent.slice(0, ACTIVITY_SHOWN);
  if (!rows.length) return <p className="tw-none">No recorded trade.</p>;
  return (
    <>
      <ol className="tw-timeline">
        {rows.map((x, i) => <TimelineItem key={`${x.tx_hash ?? i}:${x.token}:${i}`} r={r} x={x} />)}
      </ol>
      {r.recent.length > ACTIVITY_SHOWN && (
        <p className="tw-rest small"><Link to={walletHref(r)}>Every trade on the wallet page →</Link></p>
      )}
    </>
  );
}

/** The day tracking began, in a person's words ("15 Oct 2026"); the
 *  minute is on its hover. A raw stamp with seconds read like a log line
 *  on every card (the review, L6). */
function day(ts: number): string {
  return new Date(ts * 1000).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
}

/** The anchor the side column's rows jump to. */
const cardId = (r: TrackedRowWithHistory) => `tw-${r.chain}-${r.address}`;

/** Since when its trades are recorded, as one quiet tag with the coverage
 *  note one hover away -- the card's foot said it on a line of its own. */
function Since({ r }: { r: TrackedRowWithHistory }) {
  const from = r.coverage.observed_from;
  return (
    <span className="tw-since muted small">
      {from ? <span title={stamp(from)}>since {day(from)}</span>
        : r.coverage.mode === "not_streamed" ? "trades from history reads only"
        : "start of tracking not on record"}
      {" "}<NoteTip text={`${r.coverage.note}${r.truncated
        ? " Its trade history is longer than one read; the newest trades are cut." : ""} ${ENTRIES_CAVEAT}`} />
    </span>
  );
}

/** ONE LARGE CARD PER WALLET, always open (the redesign, 2026-10-15): the
 *  accordion hid each wallet's positions behind a press, so the page read
 *  as a list of one-line rows. Head: the mark, the name, chain, how it is
 *  recorded, where its alerts go and since when, then Alerts / Open wallet
 *  / Edit tracking. Then the four figure tiles, the largest positions
 *  beside the newest moves, and a foot only when its entries say
 *  something (the review, L6: the foot repeated the same three lines on
 *  every card). */
function WalletCard({ r, onChanged }: { r: TrackedRowWithHistory; onChanged: () => void }) {
  const t = r.totals;
  // No trade in the ledger, whichever family: EVM says so on the row, a
  // Solana wallet answers with an empty book -- both are "nothing recorded
  // yet", never a row of dashes.
  const noTrades = !!r.no_trades || (!!t && !t.trades);
  // Only a ledger that answered has an unrealised figure to show or leave
  // out; a refusal is the card's one refusal line, never a why here.
  const un = t?.open_positions
    ? unrealisedOf(t.unrealised_usd, t.open_positions, t.unvalued_positions, t.uncosted_positions)
    : null;
  const entries = !noTrades && !r.read_error && (!r.entries || r.entries.total > 0);
  return (
    <article className="tw-card" id={cardId(r)} aria-label={nameOf(r)}>
      <header className="tw-card-head">
        <Avatar r={r} />
        <div className="tw-card-who">
          <span className="tw-name">
            {/* The canonical nickname rides on WalletLink (section 38), with
                its pencil; printing it here as well showed every name twice.
                A name that is only in the owner's own list -- never made the
                nickname -- is shown beside it as what it is. */}
            <WalletLink chain={chainOf(r)} address={r.address} from="tracked" />
            {r.nickname_source === "your list" && r.nickname && (
              <em className="muted small" title="the name in your own list">
                tracked as {r.nickname}
              </em>
            )}
          </span>
          <span className="tw-tags">
            {r.chain === "evm" ? <span className="chip">EVM</span> : <Chain chain={r.chain} />}
            {r.family !== "solana" && <Badge tone="muted" title={r.coverage.note}>saved · not streamed</Badge>}
            {r.family === "solana" && (r.tracking
              ? <Badge tone="muted" title={r.coverage.note}>streamed</Badge>
              : <Badge tone="warn" title={r.coverage.note}>tracking off</Badge>)}
            <Rooms r={r} />
            <Since r={r} />
          </span>
        </div>
        {/* On every card, whatever it holds: a link behind an unexpanded
            card was the "couldn't navigate" this page was reported for. */}
        <span className="tw-head-links">
          <Link to={trackedAlertsHref(r.chain, r.address)} className="button-link"
                title="Every card this wallet raised, with its performance over time">
            Alerts →
          </Link>
          <Link to={walletHref(r)} className="button-link">Open wallet</Link>
          <TrackButton chain={chainOf(r)}
                       address={r.address} className="ghost"
                       label="Edit tracking" onTracked={onChanged} />
        </span>
      </header>

      {/* The server's own reason, said as the server's, in ONE line: a read
          that failed is not a finding, so the figures are left out. The
          review (L4): a full bordered block with its own Retry on every
          unread card was eight identical warnings, each Retry the same
          whole-page read -- the summary above says how many were not read,
          and the page reads again on its own clock. */}
      {r.read_error ? (
        <p className="tw-unread" title="A refusal to read is not a finding about the data.">
          <Icon name="alert" size={15} />
          <span>
            <b>Could not read this wallet&apos;s figures.</b>{" "}
            <span className="muted">The server said: {r.read_error}</span>
          </span>
        </p>
      ) : noTrades || !t ? (
        <p className="tw-none">
          RayTrack holds no recorded trade for this wallet yet{r.family === "solana" && r.tracking
            ? ": every swap it makes is recorded from now on." : "."}
        </p>
      ) : (
        <>
          <CardFigures r={r} un={un} />
          <div className="tw-panes">
            <section className="tw-pane" aria-label="Current positions">
              <h4>
                Current positions
                {t.open_positions ? <span className="tw-count">{num(t.open_positions)}</span> : null}
                {t.cost_basis_usd != null && (t.open_positions ?? 0) > 0 && (
                  <span className="tw-pane-note" title="the cost of the bags held now, over their priced share">
                    cost held {usd(t.cost_basis_usd)}
                  </span>
                )}
              </h4>
              <Positions r={r} />
            </section>
            <section className="tw-pane" aria-label="Recent activity">
              <h4>Recent activity</h4>
              <Activity r={r} />
            </section>
          </div>
        </>
      )}
      {entries && (
        <footer className="tw-card-foot small">
          <span className="tw-k">Entries</span> <EntryLine e={r.entries} />
        </footer>
      )}
    </article>
  );
}

// ------------------------------------------------------------- side column --

/** A chain as a person writes it (the row's own `chain`: a saved EVM
 *  wallet is "evm"). */
const CHAIN_WORD: Record<string, string> = {
  solana: "Solana", ethereum: "Ethereum", base: "Base", bnb: "BNB",
  robinhood: "Robinhood", evm: "EVM",
};

/** One wallet as ONE compact row of the side column: the mark, its name and
 *  last trade, its realised P&L over its open value -- the cross-wallet
 *  comparison the cards cannot give side by side. A press jumps to its card
 *  (below the sticky bar: the card's scroll margin reads the measured
 *  `--stuck-top`). Only what the ledger answered: an unread wallet says so,
 *  a wallet with no recorded trade says that, never a $0. */
function IndexRow({ r }: { r: TrackedRowWithHistory }) {
  const nick = useNickname(r.address);
  const t = r.totals;
  const noTrades = !!r.no_trades || (!!t && !t.trades);
  const open = t?.open_positions ?? 0;
  const floor = (t?.unvalued_positions ?? 0) > 0;
  const jump = () => document.getElementById(cardId(r))
    ?.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
  return (
    <li>
      <button type="button" className="tw-index-row" onClick={jump}
              title={`Go to ${nick || nameOf(r)}'s card`}>
        <Avatar r={r} />
        <span className="tw-index-who">
          <b>{nick || nameOf(r)}</b>
          <span className="muted small">
            {CHAIN_WORD[r.chain] ?? r.chain}
            {" · "}{r.last_activity_ts ? `${ago(r.last_activity_ts)} ago` : "no trade yet"}
          </span>
        </span>
        {r.read_error ? (
          <span className="pair tw-index-fig" title={`The server said: ${r.read_error}`}>
            <span className="muted">not read</span>
          </span>
        ) : noTrades || !t ? (
          <span className="pair tw-index-fig"><span className="muted">no trade yet</span></span>
        ) : (
          <span className="pair tw-index-fig">
            <b title="realised P&L, from RayTrack's ledger"><Money v={t.realised_usd} /></b>
            <span title={open ? "open positions at the newest stored price" : undefined}>
              {!open ? "none open"
                : t.value_usd == null ? "open value unpriced"
                : `open ${atLeast(t.value_usd, floor)}`}
            </span>
          </span>
        )}
      </button>
    </li>
  );
}

/** EVERY wallet in view, in the cards' order (newest trade first), as one
 *  compact list: the comparison at a glance, and a jump list into the long
 *  column of cards. Beside the cards it is STICKY under the measured top
 *  bar (the review, M1: the side column ended at y=1570 of a 6,059px page
 *  and left the right third empty for the rest); stacked, it comes first.
 *  The moves across every wallet are Tracked Alerts' feed, one link away
 *  -- a second copy here repeated the first card's lines (L3). */
function WalletIndex({ rows }: { rows: TrackedRowWithHistory[] }) {
  return (
    <section className="card tw-index" aria-label="Wallets in view">
      <div className="card-head">
        <h2 className="card-title">Wallets in view</h2>
        <span className="card-actions muted small">realised · open value</span>
      </div>
      <ul className="tw-index-list">
        {rows.map((r) => <IndexRow key={`${r.chain}:${r.address}`} r={r} />)}
      </ul>
      <p className="tw-index-foot small">
        <Link to="/admin/tracked-alerts">Every move across them in Tracked Alerts →</Link>
      </p>
    </section>
  );
}

/** The sticky top bar's height, MEASURED (never a copied 70px) into
 *  `--stuck-top` on the layout, so the side column sticks just under the
 *  bar and a jump lands a card's head below it (`.tw-card`'s scroll
 *  margin). Re-measured when the bar changes size -- it wraps to two rows
 *  on a phone -- by a ResizeObserver: not a clock. */
function StuckTop({ className, children }: { className: string; children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement | null>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    const bar = document.querySelector<HTMLElement>(".topbar");
    if (!el || !bar) return;
    const fit = () => el.style.setProperty("--stuck-top", `${Math.round(bar.getBoundingClientRect().height)}px`);
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(bar);
    return () => ro.disconnect();
  }, []);
  return <div className={className} ref={ref}>{children}</div>;
}

function TrackByAddress({ onChanged }: { onChanged: () => void }) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const a = text.trim();
  const evm = /^0x[0-9a-fA-F]{40}$/.test(a);
  const sol = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(a);
  return (
    <span className="tw-add">
      <input value={text} placeholder="Paste a wallet to track" aria-label="Wallet address to track"
             onChange={(e) => setText(e.target.value)} />
      <button className="primary" disabled={!evm && !sol} aria-haspopup="dialog"
              title={evm || sol ? undefined : "Paste a Solana or EVM address first"}
              onClick={() => setOpen(true)}>Track</button>
      {open && (
        <TrackWalletModal chain={evm ? "ethereum" : "solana"} address={a}
                          onClose={() => setOpen(false)}
                          onTracked={() => { setText(""); onChanged(); }} />
      )}
    </span>
  );
}

export default function TrackedWallets() {
  const [who, setWho] = useUrlState<string>("who", "mine", WHO.map((w) => w[0]));
  const [chain, setChain] = useUrlState<string>("chain", "all", CHAINS.map((c) => c[0]));
  // One wallet's card, from a link (Tracked Alerts' "Tracked Wallets card").
  const [only, setOnly] = useUrlState<string>("wallet", "");
  const q = `who=${who}${chain !== "all" ? `&chain=${chain}` : ""}`;
  const live = useLive<TrackedPerformance>(`/tracked-wallets?${q}`, { interval: REFRESH.active });
  const s = live.data?.summary;
  // WHY EVM IS "saved · not streamed", in the server's words: the capability
  // map's `track_alerts` cell for the EVM chains (`tracked_wallets.
  // clean_alerts_on` keeps no category there). The segment stays: saved EVM
  // wallets and their stored-trade performance are a real feature.
  const ta = useChainSupport("track_alerts");
  const evmWhy = [...new Set([...ta.hidden, ...ta.unavailable]
    .filter((c) => c.family === "evm")
    .map((c) => ta.cell(c)?.why).filter(Boolean))].join(" ");

  return (
    <>
      {/* The shared header: the title, the count and ONE live pill beside
          it, ONE line of purpose with the method one hover away, and the
          page's primary action -- track a wallet by its address -- last,
          first on a phone. */}
      <PageHeader
        title="Tracked wallets"
        purpose="What each wallet you track made, holds and did lately, from RayTrack's own trade ledger."
        note={live.data?.note || undefined}
        meta={<>
          {s?.wallets != null && (
            <span title={`${num(s.streamed)} streamed · ${num(s.alerting)} alerting`}>
              <HeadCount n={s.wallets}
                         label={`${plural(s.wallets, "wallet")} · ${num(s.alerting)} alerting`} />
            </span>
          )}
          <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                   cause={live.cause} />
        </>}
        primary={<TrackByAddress onChanged={live.reload} />}
      />
      <StaleNote reads={[{ what: "the tracked wallets", ...live }]} />

      {/* The scope as labelled fields (172.jpg), then when the SERVER built
          these figures -- the browser's fetch time (the pill's "updated")
          can be a cached build up to cache_ttl_s old; same read, no second
          clock -- and the export. */}
      <div className="lfields tw-filters">
        <div className="lfield">
          <span>Whose</span>
          <Segmented value={who} onChange={setWho} options={WHO} />
        </div>
        <div className="lfield">
          <span>Chain</span>
          <Segmented value={chain} onChange={setChain} options={CHAINS}
                     title={evmWhy ? `EVM: ${evmWhy}` : undefined} />
        </div>
        <span className="spacer" />
        {live.data && live.data.generated_at ? (
          <span className="tw-asof muted small"
                title={`${stamp(live.data.generated_at)}${live.data.cache_ttl_s
                  ? ` · refreshed at most every ${live.data.cache_ttl_s}s` : ""}`}>
            {/* Said as a reader asks it, never in the cache's words
                ("figures built", the wallet-pages QA, L7); how often it is
                rebuilt is on its hover -- beside the header's live pill it
                read as a second clock (the review, L6). */}
            Figures as of {clock(live.data.generated_at)}
          </span>
        ) : null}
        <ExportMenu label="Export"
                    run={(f) => download(`/tracked-wallets/export?fmt=${f}&${q}`)} />
      </div>

      <Body live={live} rows={6} what="the tracked wallets">
        {(d) => {
          const rows = d.rows as TrackedRowWithHistory[];
          // EVM folds case; a Solana address is case-sensitive and never does.
          const evmish = /^0x/i.test(only);
          const shown = only
            ? rows.filter((r) => (evmish ? r.address.toLowerCase() === only.toLowerCase()
                                         : r.address === only))
            : rows;
          const cards = shown.map((r) => (
            <WalletCard key={`${r.chain}:${r.address}`} r={r} onChanged={live.reload} />
          ));
          const checked = `${who === "mine" ? "your tracked wallets" : "every streamed wallet"}${
            chain !== "all" ? ` on ${chain === "evm" ? "EVM" : "Solana"}` : ""}`;
          return (
            <>
              {/* The summary is the whole list's: over a one-wallet view
                  (`?wallet=`) it would sum wallets the page is not showing,
                  and the card carries that wallet's own figures. */}
              {rows.length > 0 && !only && <SummaryTiles s={d.summary} onRetry={live.reload} />}
              {rows.length > 0 && !only && <PortfolioChart rows={rows} />}
              {only && shown.length > 0 && (
                <div className="tw-built muted small">
                  One wallet.{" "}
                  <button className="ghost tiny" onClick={() => setOnly("")}>Show every wallet</button>
                </div>
              )}
              {only && !shown.length ? (
                // The shared empty block: the conclusion, what was looked
                // at, why, one way back.
                <EmptyBlock
                  title="That wallet is not in this view."
                  checked={checked}
                  why={who === "mine" ? "It may be on somebody else's streamed list: try Every streamed." : undefined}
                  action={<button className="ghost tiny" onClick={() => setOnly("")}>Show every wallet</button>}
                  at={live.updatedAt} />
              ) : only ? (
                <div className="tw-cards">{cards}</div>
              ) : rows.length === 1 ? (
                // One wallet in view (an EVM view of one saved wallet): a
                // list of one row beside its own card says nothing new.
                <div className="tw-cards">{cards}</div>
              ) : rows.length ? (
                // MAIN + SIDE: the wallet cards are the workspace; the side
                // column is every wallet as one row, from the same read (no
                // new clock) -- sticky beside the cards, first above them
                // when the content is narrow (the review, L2: stacked last
                // it sat under nine cards, y=9,900 on a phone). First in
                // the DOM too: a contents list reads before what it lists.
                <StuckTop className="page-grid with-side tw-layout">
                  <aside className="tw-side" aria-label="Every wallet in view">
                    <WalletIndex rows={rows} />
                  </aside>
                  <div className="tw-cards">{cards}</div>
                </StuckTop>
              ) : (
                <EmptyBlock
                  title={`No tracked wallet${who === "mine" ? " of yours" : ""} yet.`}
                  checked={checked}
                  why={<>
                    Paste one above, or press Track on a wallet page, on a row's ••• menu or on a
                    candidate — or /add a wallet in the Home or Godfather group. Each one appears
                    here with its positions and P&L as RayTrack records its trades.
                  </>}
                  at={live.updatedAt} />
              )}
            </>
          );
        }}
      </Body>
    </>
  );
}

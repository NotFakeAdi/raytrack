// TRACKED WALLET PERFORMANCE (owner section 43), a portfolio workspace since
// the 2026-10-14 UX brief (track T: "a 5-tile strip, a paragraph of method
// text, then one flat line per wallet. Make it a usable position workspace").
//
// In the order the brief gives every page: the title and ONE line of
// purpose (the method text one hover away, beside ONE live pill); the
// controls (whose list, which chain, track a wallet, export); the money
// summary, each tile with its basis and a blank with its why where the
// ledger cannot establish a figure; then ONE CARD PER WALLET -- who it is,
// where its alerts go, realised / unrealised, its 30 days and its last
// trade, and opened: its current positions (priced bags in a table, every
// other bag counted in one line) and its recent activity, each line to that
// token's Tracked Alerts thread. Collapsible; the first card is open.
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

import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { download } from "../lib/api";
import { Spark } from "../lib/charts";
import { Icon } from "../lib/icons";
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
  Badge, Body, Chain, Freshly, NoteTip, StaleNote, Table, Tip, TokenLink,
  WalletLink, ago, clock, num, pct, short, stamp, usd,
} from "../lib/ui";
import { HeadCount, PageHeader } from "../components/PageHeader";
import { EmptyBlock, PartialBlock, ReadFailedBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

const WHO: [string, string][] = [["mine", "My tracked"], ["all", "Every streamed"]];
const CHAINS: [string, string][] = [["all", "All"], ["solana", "Solana"], ["evm", "EVM"]];
/** Lines of recent activity on a card; every trade is on the wallet page. */
const ACTIVITY_SHOWN = 5;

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
type Unrealised = { v: number | null; why: string | null; partial: number | null };
function unrealisedOf(v: number | null | undefined, open: number,
                      unvalued: number | null | undefined,
                      uncosted: number | null | undefined): Unrealised {
  if (!open) return { v: null, why: "no open position on record", partial: null };
  const u = unvalued ?? 0;
  const c = uncosted ?? 0;
  if (u || c) {
    const lack = u && c ? "unpriced or of unknown cost" : u ? "unpriced" : "of unknown cost";
    return { v: null, partial: v ?? null,
             why: `${num(u + c)} of ${num(open)} open ${plural(open, "position")} ${lack}, so no total` };
  }
  if (v === null || v === undefined)
    return { v: null, why: "no open position has a recent price", partial: null };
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
      <Spark points={pts} width={96} height={26} tone={tone} />
    </span>
  );
}

/** What became of its entries, in one line. A peak never measured is left
 *  out of "best", and said. */
function EntryLine({ e }: { e: EntrySummary | null | undefined }) {
  if (!e) return <span className="muted">Entries could not be read.</span>;
  // Plain words for the caveat (the wallet-pages QA, L7: "recorded from
  // this release on" is a developer's sentence): older entries were never
  // kept, so none is not "it never entered".
  if (!e.total) return <span className="muted">No entry recorded yet; entries before tracking began were not kept.</span>;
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

/** The list's money, each tile with its basis. A FAILED READ IS NOT A
 *  FINDING (the 2026-10-14 review): a blank says whether the ledger did not
 *  answer (`unread`, said first) or answered with nothing ("no recorded
 *  trade in this view"); while any ledger did not answer, every figure over
 *  the rest says so -- counts are floors or a dash, unrealised has no total
 *  -- and when NONE answered the row is ONE block, not five tiles each
 *  repeating it. The 2026-10-14 UX brief: the tiles are the shared
 *  `SummaryTile`s (the figure, then ONE basis line) in a `SummaryRow` that
 *  balances itself -- five tiles never leave a hole -- and the none-read
 *  case is the shared `PartialBlock`: the list was read, the ledgers were
 *  not. */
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
  const dca = s.dca_adds_7d ?? null;
  return (
    <SummaryRow label="Your tracked wallets at a glance">
      <SummaryTile label="Realised P&L" value={<Money v={s.realised_usd} />}
            basis={s.realised_usd == null
              ? (nothing ? noTrade
                : lead("no sale with a known result among the rest",
                       "no sale with a known result on record yet"))
              : `over the ${num(over)} ${plural(over, "wallet")} with a realised result${unreadNote}`} />
      {/* Both are sums over the PRICED open positions: an unrealised total
          is left out (with its why) unless it covers every open bag of
          every wallet; open value is a floor that says how many it covers. */}
      <SummaryTile label="Unrealised P&L" value={<Money v={un.v} />}
            basis={un.why ? <BlankWhy why={un.why} partial={un.partial} />
              : `on all ${num(open)} open ${plural(open ?? 0, "position")}, priced and costed`} />
      <SummaryTile label="Open value"
            value={atLeast(s.value_usd, (s.unvalued_positions ?? 0) > 0 || unread > 0)}
            basis={open == null ? noTrade
              : !open ? lead("no open position among the rest", "no open position on record")
              : `${pricedOf(s.valued_positions, s.unvalued_positions)
                  ?? `${num(open)} open ${plural(open, "position")}, all priced`}${unreadNote}`} />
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
  );
}

// ------------------------------------------------------------------ cards --

const chainOf = (r: TrackedRowWithHistory) => (r.chain === "evm" ? "ethereum" : r.chain);
const walletHref = (r: TrackedRowWithHistory) =>
  `/admin/wallets/${chainOf(r)}/${r.address}?from=tracked`;

/** One figure: an overline label over its value, with its basis on hover. */
function Fig({ label, title, children, sub }: {
  label: string; title?: string; children: React.ReactNode; sub?: React.ReactNode;
}) {
  return (
    <span className="tw-fig" title={title}>
      <em>{label}</em>
      <b>{children}</b>
      {sub && <small>{sub}</small>}
    </span>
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
          {on.map((l) => l.room_label).join(" · ")}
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

/** The figures inside an open card, each only when the ledger produced it. */
function CardFigures({ r }: { r: TrackedRowWithHistory }) {
  const t = r.totals;
  if (!t) return null;
  const open = t.open_positions ?? 0;
  const unFloor = (t.unvalued_positions ?? 0) > 0;
  const reliable = !open || (!unFloor && !(t.uncosted_positions ?? 0));
  return (
    <div className="tw-figs">
      {open > 0 && (
        <Fig label="Open value" sub={`in ${num(open)} ${plural(open, "position")}`}
             title={`open positions valued at the newest stored price${
               pricedOf(t.valued_positions, t?.unvalued_positions)
                 ? ` — ${pricedOf(t.valued_positions, t?.unvalued_positions)}` : ""}`}>
          {atLeast(t.value_usd, unFloor)}
        </Fig>
      )}
      {reliable && t.total_pnl_usd != null && (
        <Fig label="Total P&L" title="realised plus unrealised, from RayTrack's ledger">
          <Money v={t.total_pnl_usd} />
        </Fig>
      )}
      {t.cost_basis_usd != null && open > 0 && (
        <Fig label="Cost (open)" title="the cost of the bags held now, over their priced share">
          {usd(t.cost_basis_usd)}
        </Fig>
      )}
      {t.win_rate_pct != null && (
        <Fig label="Win rate · closed" sub={`${num(t.won_closed)} of ${num(t.graded_closed)}`}
             title="closed positions with a known result that made money">
          {`${num(t.win_rate_pct, 1)}%`}
        </Fig>
      )}
      <Fig label="Buys · sells 7d">{`${num(r.buys_7d)} · ${num(r.sells_7d)}`}</Fig>
      {/* The accumulated DCA: how many adds and the dollars across the
          priced ones -- "at least" when some add was not priced, and a token
          whose adds were all unpriced says so, never $0. */}
      <Fig label="DCA adds 7d"
           sub={r.dca_usd_7d == null ? undefined : atLeast(r.dca_usd_7d, r.dca_usd_floor_7d)}
           title={r.dca_tokens.length
             ? r.dca_tokens.map((d) => `${d.symbol ?? short(d.token, 4, 4)} ×${d.adds} · ${
                 d.usd == null ? "unpriced" : atLeast(d.usd, d.usd_floor)}`).join(", ")
             : "buys into a position already open, last 7 days"}>
        {num(r.dca_adds_7d)}
      </Fig>
      {t.positions_without_cost ? (
        <Fig label="Sold, cost unknown" title="proceeds are real; the profit on them is unknown">
          <span className="warn">{num(t.positions_without_cost)}</span>
        </Fig>
      ) : null}
    </div>
  );
}

/** Current positions: priced bags with a known cost in the table; every
 *  other bag -- no recent price, an unknown cost, past the payload's cut --
 *  counted in ONE line, never a row of dashes. */
function Positions({ r }: { r: TrackedRowWithHistory }) {
  const chain = chainOf(r);
  const priced = r.positions.filter((p) => p.value_usd != null && p.unrealised_usd != null);
  const unpriced = r.positions.filter((p) => p.value_usd == null);
  const uncosted = r.positions.filter((p) => p.value_usd != null && p.unrealised_usd == null);
  const more = r.positions_more ?? 0;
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
  if (!priced.length && !rest.length) return <p className="empty">No open position on record.</p>;
  return (
    <>
      {priced.length > 0 && (
        <Table
          dense
          stickyFirst={false}
          label="Current positions"
          head={["Token", "Size", "Cost", "Value", "P&L %"]}
          align={[undefined, "right", "right", "right", "right"]}
          rows={priced.map((p) => [
            <span key="t" className="tw-tok"
                  title={`held ${held(p.hold_seconds)} · ${num(p.buys)} ${plural(p.buys ?? 0, "buy")}${
                    p.sells ? ` · ${num(p.sells)} ${plural(p.sells, "sell")}` : ""}${
                    p.last_buy_ts ? ` · last buy ${stamp(p.last_buy_ts)}` : ""}`}>
              <TokenLink chain={chain} token={p.token} symbol={p.symbol} />
              <em className="muted small">{held(p.hold_seconds)}</em>
            </span>,
            qty(p.qty),
            // The cost of the bag held now; the accumulated buy size (every
            // priced buy of the token on record, lifetime, "at least" when
            // some buy was not priced) is on its hover -- the owner's
            // "accumulated buy size", evidence on demand.
            <span key="c" title={`bought ${atLeast(p.invested_usd, p.invested_floor)} across ${
              num(p.buys)} ${plural(p.buys ?? 0, "buy")}${
              p.avg_entry_usd != null ? ` · average entry ${usd(p.avg_entry_usd)}` : ""}${
              p.invested_floor ? " · some buys were not priced" : ""}`}>
              {usd(p.cost_basis_usd)}
            </span>,
            <span key="v" title={`at the newest stored price${
              p.price_age != null ? `, read ${held(p.price_age)} ago` : ""}`}>
              {usd(p.value_usd)}
            </span>,
            // The HELD bag's return -- unrealised over the cost held now --
            // so Cost, Value and P&L % read as one row. The whole position's
            // return (realised included) read +70% beside $720 -> $1.1K (the
            // review); it stays one hover away, named as what it is.
            <span key="r" className={toneOf(heldPct(p))}
                  title={`unrealised ${usd(p.unrealised_usd)} on the ${usd(p.cost_basis_usd)} cost held now${
                    p.realised_usd ? ` · realised ${usd(p.realised_usd)} on earlier sales` : ""}${
                    p.roi_pct != null ? ` · whole position ${pct(p.roi_pct)}, realised included` : ""}`}>
              {pct(heldPct(p))}
            </span>,
          ])}
        />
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

/** The latest few trades, each a link to this wallet's cards on that token
 *  in Tracked Alerts (the thread). */
function Activity({ r }: { r: TrackedRowWithHistory }) {
  const rows = r.recent.slice(0, ACTIVITY_SHOWN);
  if (!rows.length) return <p className="empty">No recorded trade.</p>;
  return (
    <>
      <ul className="tw-acts">
        {rows.map((x, i) => {
          const a = actOf(x);
          const name = x.symbol ?? short(x.token, 4, 4);
          return (
            <li key={`${x.tx_hash ?? i}:${x.token}:${i}`}>
              <Link className="tw-act" to={trackedAlertsHref(r.chain, r.address, x.token)}
                    title={`${a.why}${x.ts ? ` · ${stamp(x.ts)}` : ""} — this wallet's cards on ${name} in Tracked Alerts`}>
                <Badge tone={a.tone}>{a.word}</Badge>
                <b className="tw-act-tok">{name}</b>
                <span className="tw-act-usd" title={x.usd == null ? (x.usd_basis ?? "unpriced") : undefined}>
                  {x.usd == null ? <span className="muted">unpriced</span> : usd(x.usd)}
                </span>
                <span className="tw-act-pos muted small">{qty(x.position_before)} → {qty(x.position_after)}</span>
                <span className="tw-act-when muted small">{x.ts ? `${ago(x.ts)} ago` : "—"}</span>
              </Link>
            </li>
          );
        })}
      </ul>
      {r.recent.length > ACTIVITY_SHOWN && (
        <p className="tw-rest small"><Link to={walletHref(r)}>Every trade on the wallet page →</Link></p>
      )}
    </>
  );
}

function WalletCard({ r, onChanged, focus, first }: {
  r: TrackedRowWithHistory; onChanged: () => void; focus?: boolean; first?: boolean;
}) {
  const t = r.totals;
  // Open state is the card's own from its first render: the list re-sorts
  // by last activity on every 45s build, and a prop-driven `open` would
  // close the card somebody was reading when another wallet traded.
  const [open, setOpen] = useState(!!(focus || first));
  useEffect(() => { if (focus) setOpen(true); }, [focus]);
  // `?wallet=` (a link from Tracked Alerts) opens this card and brings it
  // into view: the page had no per-wallet address, so "the card" could not
  // be linked to at all.
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    if (focus) ref.current?.scrollIntoView({ block: "start" });
  }, [focus]);
  const body = `tw-body-${r.chain}-${r.address}`;
  // No trade in the ledger, whichever family: EVM says so on the row, a
  // Solana wallet answers with an empty book -- both are "nothing recorded
  // yet", never a row of dashes.
  const noTrades = !!r.no_trades || (!!t && !t.trades);
  // Only a ledger that answered has an unrealised figure to show or leave
  // out; a refusal is the head's "could not be read" note, never a why here.
  const un = t?.open_positions
    ? unrealisedOf(t.unrealised_usd, t.open_positions, t.unvalued_positions, t.uncosted_positions)
    : null;
  return (
    <article className="tw-card" ref={ref} data-open={open || undefined}>
      {/* The whole head toggles (a press on a link or button inside it
          belongs to that control); the chevron is the keyboard's way. */}
      <header className="tw-card-head" onClick={(e) => {
        if ((e.target as HTMLElement).closest("a,button,input,select,label")) return;
        setOpen((o) => !o);
      }}>
        <button type="button" className="ghost tiny icon-only tw-toggle" aria-expanded={open}
                aria-controls={body} aria-label={open ? "Collapse this wallet" : "Expand this wallet"}
                onClick={() => setOpen((o) => !o)}>
          <Icon name="chevronRight" size={14} />
        </button>
        <span className="tw-card-who">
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
            {r.chain === "evm" ? <span className="chip">evm</span> : <Chain chain={r.chain} />}
            {r.family !== "solana" && <Badge tone="muted" title={r.coverage.note}>saved · not streamed</Badge>}
            {r.family === "solana" && (r.tracking
              ? <Badge tone="muted" title={r.coverage.note}>streamed</Badge>
              : <Badge tone="warn" title={r.coverage.note}>tracking off</Badge>)}
            <Rooms r={r} />
          </span>
        </span>
        {/* Four fixed slots, so the figures line up down the list: realised,
            unrealised (left out with no open position, a dash with its why
            when not every open bag is priced and costed), 30 days, last
            trade. A wallet with nothing recorded says so once. */}
        <span className="tw-head-figs">
          {r.read_error ? (
            <span className="tw-head-note warn small" title={r.read_error}>its ledger could not be read</span>
          ) : noTrades || !t ? (
            <span className="tw-head-note muted small">no recorded trade yet</span>
          ) : (
            <>
              <Fig label="Realised" title={t.realised_usd == null
                ? "nothing sold with a known result on record yet"
                : "realised P&L, from RayTrack's ledger"}>
                <Money v={t.realised_usd} />
              </Fig>
              {un ? (
                <Fig label="Unrealised" title={un.why ?? "on every open position, each priced and costed"}>
                  <Money v={un.v} />
                </Fig>
              ) : <span />}
              <span className="tw-spark-slot"><PerfSpark days={r.series_30d} /></span>
              <Fig label="Last trade" title={r.last_activity_ts ? stamp(r.last_activity_ts) : "no recorded trade"}>
                {r.last_activity_ts ? `${ago(r.last_activity_ts)} ago` : <span className="muted">—</span>}
              </Fig>
            </>
          )}
        </span>
        {/* On the closed card, not only inside it: a link behind an
            unexpanded card is the "couldn't navigate" this page was
            reported for. */}
        <span className="tw-head-links">
          <Link to={trackedAlertsHref(r.chain, r.address)} className="button-link tiny"
                title="Every card this wallet raised, with its performance over time">
            Alerts →
          </Link>
          <Link to={walletHref(r)} className="button-link tiny">Open wallet</Link>
        </span>
      </header>

      {/* Always in the DOM, hidden while closed, so the toggle's
          aria-controls names an element that exists (it pointed at nothing
          until the card was opened); its CONTENT still mounts only open. */}
      <div className="tw-card-body" id={body} hidden={!open}>
        {open && (<>
          {/* The server's own reason, said as the server's, with a Retry
              (the shared refusal block, the 2026-10-14 UX brief): a read
              that failed is not a finding, so the figures are left out. */}
          {r.read_error && (
            <ReadFailedBlock what="this wallet's figures" refusal={r.read_error}
                             onRetry={onChanged} />
          )}
          {noTrades && !r.read_error && (
            <p className="muted small">
              RayTrack holds no recorded trade for this wallet yet{r.family === "solana" && r.tracking
                ? ": every swap it makes is recorded from now on." : "."}
            </p>
          )}
          {!noTrades && <CardFigures r={r} />}
          {!noTrades && !r.read_error && (
            <div className="tw-panes">
              <section className="tw-pane" aria-label="Current positions">
                <h4>Current positions{t?.open_positions ? ` · ${num(t.open_positions)}` : ""}</h4>
                <Positions r={r} />
              </section>
              <section className="tw-pane" aria-label="Recent activity">
                <h4>Recent activity</h4>
                <Activity r={r} />
              </section>
            </div>
          )}
          <div className="tw-card-foot">
            {!noTrades && !r.read_error && (
              <span className="small"><span className="tw-k">Entries</span> <EntryLine e={r.entries} /></span>
            )}
            {/* What its figures cover, in words: a lone "Coverage" label
                with nothing beside it said nothing (an EVM card). */}
            <span className="muted small">
              {r.coverage.observed_from ? `Tracked since ${stamp(r.coverage.observed_from)}`
                : r.coverage.mode === "not_streamed" ? "Trades from history reads only"
                : "Start of tracking not on record"}
              {" "}<NoteTip text={`${r.coverage.note}${r.truncated
                ? " Its trade history is longer than one read; the newest trades are cut." : ""}`} />
            </span>
            <span className="spacer" />
            <TrackButton chain={chainOf(r)}
                         address={r.address} className="ghost tiny"
                         label="Edit tracking" onTracked={onChanged} />
          </div>
        </>)}
      </div>
    </article>
  );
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
      {/* The shared header (the 2026-10-14 UX brief): the title, the count
          and ONE live pill beside it (the pill was here AND on a panel
          once), ONE line of purpose with the method one hover away, and
          the page's primary action -- track a wallet by its address --
          last, first on a phone. */}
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

      <div className="tw-controls">
        <Segmented label="Whose" value={who} onChange={setWho} options={WHO} />
        <Segmented label="Chain" value={chain} onChange={setChain} options={CHAINS}
                   title={evmWhy ? `EVM: ${evmWhy}` : undefined} />
        <span className="spacer" />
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
          return (
            <>
              {/* The summary is the whole list's: over a one-wallet view
                  (`?wallet=`) it would sum wallets the page is not showing,
                  and the card carries that wallet's own figures. */}
              {rows.length > 0 && !only && <SummaryTiles s={d.summary} onRetry={live.reload} />}
              {/* When the SERVER built these figures: the browser's fetch
                  time (the pill's "updated") can be a cached build up to
                  cache_ttl_s old. Same read, no second clock. In the
                  one-wallet view it shares its row with "One wallet": with
                  the summary gone, a row of its own left a blank band
                  above the card (the 2026-10-14 review). */}
              {rows.length > 0 && (
                <div className="tw-built muted small">
                  {only && shown.length > 0 && (
                    <span>
                      One wallet.{" "}
                      <button className="ghost tiny" onClick={() => setOnly("")}>Show every wallet</button>
                    </span>
                  )}
                  <span className="spacer" />
                  {live.data && live.data.generated_at ? (
                    <span title={stamp(live.data.generated_at)}>
                      {/* Said as a reader asks it, never in the cache's
                          words ("figures built", the wallet-pages QA, L7). */}
                      figures as of {clock(live.data.generated_at)}
                      {live.data.cache_ttl_s ? ` · refreshed at most every ${live.data.cache_ttl_s}s` : ""}
                    </span>
                  ) : null}
                </div>
              )}
              {only && !shown.length ? (
                // The shared empty block (the 2026-10-14 UX brief): the
                // conclusion, what was looked at, why, one way back.
                <EmptyBlock
                  title="That wallet is not in this view."
                  checked={`${who === "mine" ? "your tracked wallets" : "every streamed wallet"}${chain !== "all" ? ` on ${chain === "evm" ? "EVM" : "Solana"}` : ""}`}
                  why={who === "mine" ? "It may be on somebody else's streamed list: try Every streamed." : undefined}
                  action={<button className="ghost tiny" onClick={() => setOnly("")}>Show every wallet</button>}
                  at={live.updatedAt} />
              ) : rows.length ? (
                <div className="tw-cards">
                  {shown.map((r, i) => (
                    <WalletCard key={`${r.chain}:${r.address}`} r={r} onChanged={live.reload}
                                focus={!!only} first={i === 0} />
                  ))}
                </div>
              ) : (
                <EmptyBlock
                  title={`No tracked wallet${who === "mine" ? " of yours" : ""} yet.`}
                  checked={`${who === "mine" ? "your tracked wallets" : "every streamed wallet"}${chain !== "all" ? ` on ${chain === "evm" ? "EVM" : "Solana"}` : ""}`}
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

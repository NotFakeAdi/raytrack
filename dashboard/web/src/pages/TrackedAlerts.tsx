// TRACKED ALERTS: every card a tracked wallet raised, in its category.
//
// Reported with a tracked-wallet BUY card in a group: "I got this alert, now
// I wanna see this tracking alert on dashboard in the respective category
// and it didnt show, or if it did I couldn't navigate." Every alert page read
// the judges' `alerts` table, which a tracked card never reached. This page
// reads `tracked_alerts` (`/tracked-alerts`): one row per card per room, sent
// or not and why, filterable by category, chain, wallet, token and time, with
// every row a way into the wallet. With `?wallet=` it also shows that wallet's
// performance over time (`/tracked-wallets/{chain}/{address}/history`): one
// stored row per day, and what became of each entry it made.
//
// Stored reads only. A blank is a figure nobody measured: an unpriced card's
// size is "unpriced", never $0, and a multiple nobody sampled is a dash.

import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import {
  Breakdown, DeliveryCell, EventList, GoodWord, StatusTiles, WhatTag, WhoCell,
  type Delivery, type Glyph, type Tile, type TileGroup, type Tone,
} from "../components/EventFeed";
import { Lines, type Point } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import { jumpBelowBar } from "../lib/motion";
import type {
  PerfDay, TrackedAlert, TrackedAlertFeed, TrackedChip, TrackedHistory,
} from "../lib/tracked";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Chain, Freshly, Panel, StaleNote, Table, TokenLink,
  WalletLink, ago, explorer, num, stamp, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

const PAGE = 50;
const DAY = 86400;

// The chips, in the server's order: `services/tracked_feed.CHIPS` is the
// source and a test pins this copy to it. The counts always come from the
// server; this list only draws the row before the first answer lands.
const CHIPS: [string, string][] = [
  ["", "All"], ["buys", "Buys"], ["adds", "Adds"], ["sells", "Sells"],
  ["take_profit", "Take profit"], ["exit", "Exits"], ["transfers", "Transfers"],
  ["received", "Received"], ["multiples", "Multiples"], ["confluence", "Confluence"],
  ["notsent", "Not sent"],
];

/** Days, as the `range` key carries them. Empty is all time. */
const RANGES: [string, string][] = [
  ["", "All time"], ["1", "24h"], ["7", "7d"], ["30", "30d"], ["90", "90d"],
];

const FILTER_KEYS = ["kind", "state", "chain", "wallet", "token", "range"] as const;

const TONE: Record<string, "ok" | "bad" | "warn" | "info" | "muted"> = {
  entry: "ok", exit: "bad", transfer: "warn", multiple: "info", confluence: "info",
  received: "info",
};
// WHAT happened, coloured by what it means for the money (Track A,
// 2026-10-14): a take profit is realised profit, never painted as a loss
// beside the exits; a multiple is the price up since the buy.
const KIND_TONE: Record<string, Tone> = { take_profit: "ok", multiple: "ok" };
/** Each category tile's edge, the same meaning as its rows' word. */
const CHIP_TONE: Record<string, Tone> = {
  buys: "ok", adds: "ok", sells: "bad", take_profit: "ok", exit: "bad",
  transfers: "warn", received: "info", multiples: "ok", confluence: "info",
  notsent: "muted",
};

// A token moved out or received is not a trade: the card's figure is a
// VALUE at a stored price (`detail.value_usd`), never proceeds, and a card
// with none is a dash -- never "unpriced", which is a word about a trade.
function ValueCell({ detail }: { detail: Record<string, unknown> | null }) {
  const v = detail?.value_usd;
  return typeof v === "number"
    ? <span title="at a stored price, not proceeds">≈{usd(v)} value</span>
    : <span className="muted" title="no stored price at the card: not a trade, never $0">—</span>;
}

function times(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : `${v.toFixed(v >= 10 ? 0 : 1)}x`;
}

/** A text filter kept local and written to the URL once typing pauses: per
 *  keystroke, every letter of an address was a request (dashboard.md). */
function useTyped(key: string): [string, string, (v: string) => void, (v: string) => void] {
  const [value, setValue] = useUrlState<string>(key, "");
  const [typed, setTyped] = useState(value);
  useEffect(() => setTyped(value), [value]);
  useEffect(() => {
    if (typed.trim() === value) return;
    const t = window.setTimeout(() => setValue(typed.trim()), 350);
    return () => window.clearTimeout(t);
  }, [typed, value, setValue]);
  return [value, typed, setTyped, setValue];
}

/** Each day from the first stored one to the last; a day with no row, or a
 *  field the snapshot could not price, is a gap -- never a zero. */
function daily(series: PerfDay[], key: keyof PerfDay): Point[] {
  if (!series.length) return [];
  const byDay = new Map(series.map((r) => [r.day, r]));
  const out: Point[] = [];
  for (let d = series[0].day; d <= series[series.length - 1].day; d += DAY) {
    const v = byDay.get(d)?.[key];
    out.push({ x: d, y: typeof v === "number" ? v : null });
  }
  return out;
}

function WalletHistory({ chain, wallet }: { chain: string; wallet: string }) {
  // Days, not seconds: a daily snapshot cannot change faster than this.
  const live = useLive<TrackedHistory>(
    `/tracked-wallets/${chain}/${encodeURIComponent(wallet)}/history?days=90`,
    { interval: REFRESH.historical });
  return (
    <Panel title="This wallet, over time" live={live}
           note="One stored row per day from RayTrack's ledger; a blank day is a gap, never $0.">
      <Body live={live} rows={6} what="this wallet's history">
        {(h) => {
          const last = h.series.length ? h.series[h.series.length - 1] : null;
          const s = h.summary;
          // A SUM OVER THE PRICED POSITIONS IS NOT A TOTAL (the 2026-10-15
          // visual QA, D17): "TOTAL P&L $9.8K" over "2 open position(s)
          // unpriced". An unpriced bag's P&L can be a loss, so the partial
          // sum is not even a floor -- no total, the partial one hover away,
          // as on Tracked Wallets. Open value IS a floor (a bag is worth at
          // least nothing): "at least", saying how many it covers.
          const unpriced = last?.unvalued_positions ?? 0;
          const valued = last?.valued_positions ?? null;
          const openN = valued != null ? valued + unpriced : last?.open_positions ?? null;
          const ofOpen = `${num(unpriced)}${openN != null ? ` of ${num(openN)}` : ""} open position${(openN ?? unpriced) === 1 ? "" : "s"}`;
          return (
            <>
              <div className="ta-who">
                <WalletLink chain={h.chain} address={h.wallet} from="tracked" />
                <Chain chain={h.chain} />
                {h.rooms.map((r) => (
                  <Badge key={r.room} tone={r.alerts ? "info" : "muted"}
                         title={r.tracking ? "streamed" : "tracking off"}>
                    {r.room_label}{r.alerts ? " · alerts" : ""}
                  </Badge>
                ))}
                {h.tracked_by_others > 0 && (
                  <Badge tone="muted" title="Other people's lists: counted, never named">
                    +{h.tracked_by_others} other list{h.tracked_by_others === 1 ? "" : "s"}
                  </Badge>
                )}
                <span className="spacer" />
                <Link to={h.links.wallet}>Wallet page →</Link>
                <Link to={h.links.tracked}>Tracked Wallets card →</Link>
              </div>

              {/* The shared tiles (the 2026-10-14 UX brief): the figure,
                  then ONE basis line; six balance as 3 + 3, never a hole. */}
              <SummaryRow label="This wallet at a glance" min={140}>
                <SummaryTile label="Realised P&L" value={usd(last?.realised_usd ?? null)}
                      basis={last ? `on ${new Date(last.day * 1000).toLocaleDateString()}` : "no daily snapshot yet"} />
                <SummaryTile label="Total P&L" value={unpriced ? "—" : usd(last?.total_pnl_usd ?? null)}
                      basis={unpriced
                        ? <span title={last?.total_pnl_usd != null
                            ? `A partial sum would read ${usd(last.total_pnl_usd)}: it covers only the priced open positions, so it is not shown as a total.`
                            : undefined}>
                            {ofOpen} unpriced, so no total
                          </span>
                        : undefined} />
                <SummaryTile label="Open value"
                      value={last?.value_usd == null ? "—"
                        : unpriced ? `at least ${usd(last.value_usd)}` : usd(last.value_usd)}
                      basis={unpriced && valued != null
                        ? (valued
                          ? `on ${num(valued)} of ${num(valued + unpriced)} open positions priced`
                          : `none of the ${num(unpriced)} open position${unpriced === 1 ? "" : "s"} priced`)
                        : undefined} />
                <SummaryTile label="Win rate (closed)"
                      value={last?.win_rate_pct == null ? "—" : `${num(last.win_rate_pct, 1)}%`} />
                {/* ENTRIES ARE THE POSITIONS OPENED WHILE TRACKED (the
                    entry outcomes), not the ledger's open positions: "1
                    open" beside "2 open positions" read as a contradiction
                    (D17). Named for what it counts; "not exited", never the
                    ledger's word "open". */}
                <SummaryTile label="Entries while tracked" value={num(s.total)}
                      basis={s.total ? `${num(s.open)} not exited · ${num(s.hit_2x)} reached 2x` : "none recorded yet"} />
                <SummaryTile label="Best peak" value={times(s.best_peak)}
                      basis={s.unmeasured ? `${num(s.unmeasured)} entr${s.unmeasured === 1 ? "y" : "ies"} never priced after the buy` : undefined} />
              </SummaryRow>

              <Lines
                zeroLine
                format={(v) => usd(v)}
                note={h.series.length
                  ? "One day recorded so far: a line needs two."
                  : "No daily snapshot of this wallet yet. The first is written within a day of tracking."}
                series={[
                  { key: "realised", label: "Realised P&L", tone: "accent",
                    points: daily(h.series, "realised_usd") },
                  // A day with an unpriced position has no total (D17): a
                  // gap, like a day with no row -- never the partial sum.
                  { key: "total", tone: "ok",
                    label: h.series.some((r) => (r.unvalued_positions ?? 0) > 0)
                      ? "Total P&L (fully priced days)" : "Total P&L",
                    points: daily(h.series, "total_pnl_usd").map((p) => {
                      const day = h.series.find((r) => r.day === p.x);
                      return (day?.unvalued_positions ?? 0) > 0 ? { x: p.x, y: null } : p;
                    }) },
                ]} />

              <h4 className="ta-sub">Entries</h4>
              <Table
                dense
                empty="No entry recorded for this wallet yet."
                head={["Token", "Entered", "Entry MC", "Cost", "+1h", "+6h", "+24h", "Now", "Peak",
                       "Milestones", "Wallet", "Realised"]}
                rows={h.entries.map((e) => [
                  <TokenLink key="t" chain={h.chain} token={e.token} symbol={e.symbol} />,
                  <span key="w" title={stamp(e.entry_ts)}>{ago(e.entry_ts)} ago</span>,
                  <span key="m" title={e.entry_market_basis ?? undefined}>{usd(e.entry_mcap_usd)}</span>,
                  usd(e.cost_usd),
                  ...(["x_1h", "x_6h", "x_24h"] as const).map((k) => (
                    <span key={k} title={e.multiple_why ?? (e[k] == null
                      ? "no price sample landed near this time" : "price at this time over the entry")}>
                      {times(e[k] ?? null)}
                    </span>
                  )),
                  <span key="n" title={e.multiple_why ?? (e.last_price_ts ? `read ${ago(e.last_price_ts)} ago` : "not priced since the buy")}>
                    {times(e.multiple_now)}
                  </span>,
                  <span key="p" title={e.multiple_why ?? (e.peak_ts ? `peak ${stamp(e.peak_ts)}` : undefined)}>
                    {times(e.peak_multiple)}
                  </span>,
                  e.milestones.length
                    ? <span key="ms" className="ta-rungs">
                        {e.milestones.map((m) => (
                          <Badge key={m.rung} tone="ok" title={stamp(m.ts)}>{m.rung}</Badge>
                        ))}
                      </span>
                    : <span key="ms" className="muted">—</span>,
                  <Badge key="s" tone={e.state === "HOLDING" ? "info"
                    : e.state === "TRIMMED" || e.state === "TRANSFERRED" ? "warn" : "muted"}>
                    {e.state_label}
                  </Badge>,
                  e.realised_usd === null
                    ? <span key="r" className="muted" title="nothing sold, or the cost was never priced">—</span>
                    : <span key="r" className={e.realised_usd >= 0 ? "ok" : "bad"}>{usd(e.realised_usd)}</span>,
                ])}
              />
              {h.entries_capped && (
                <p className="muted small">The newest {num(h.entries.length)} entries are listed.</p>
              )}
            </>
          );
        }}
      </Body>
    </Panel>
  );
}

/** A row as the feed sends it now (Track A, 2026-10-14): where it went,
 *  said plainly (`tracked_feed.delivery`), and the Good roster's word for
 *  its wallet. Local, so the shared shapes in lib/tracked stay as they are. */
type Row = TrackedAlert & {
  delivery?: Delivery;
  verdict?: { label: string; under_rule: boolean } | null;
};
interface Problem {
  room_label: string; reason: string; action: string | null;
  transient: boolean; n: number; last_at: number | null;
}
type Feed = Omit<TrackedAlertFeed, "rows"> & {
  rows: Row[];
  /** The tiles: categories inside the delivery filter, states inside the
   *  category filter -- each the rows its press would list. */
  kind_counts?: TrackedChip[];
  state_counts?: Record<string, number>;
  problems?: { groups: Problem[]; read: number; capped: boolean } | null;
  problems_error?: boolean;
};

/** The delivery tiles: the `state` filter's values, in the reader's words.
 *  PENDING is "Not settled", the word its rows use once a claim is old
 *  (`tracked_feed.delivery`): "Settling" promised a send in progress over a
 *  card claimed hours ago whose row said the outcome was lost (the
 *  2026-10-15 visual QA, D9). A claim seconds old is not settled either --
 *  its row says "Sending". */
const DELIVERY: [string, string, Tone, string][] = [
  ["SENT", "Delivered", "ok", "Reached the room"],
  ["SUPPRESSED", "Not sent", "muted", "A rule held it back (a bar, a cooldown, a pause)"],
  ["FAILED", "Failed", "bad", "Telegram refused it or did not answer"],
  ["PENDING", "Not settled", "warn",
   "Claimed, and no answer from Telegram is recorded: being sent right now, or, after ten minutes, the outcome was lost (the process stopped before it was written)"],
];
/** Each delivery tile's mark: reached, held back, refused, unanswered. */
const DELIVERY_ICON: Record<string, Glyph> = {
  SENT: "check", SUPPRESSED: "held", FAILED: "cross", PENDING: "clock",
};
/** The Period field's words for each range (172.jpg's labelled fields). */
const RANGE_WORDS: Record<string, string> = {
  "": "All time", "1": "Last 24 hours", "7": "Last 7 days", "30": "Last 30 days",
  "90": "Last 90 days",
};

/** WHY IT MATTERS, in one line: the size (or value), the market, the
 *  multiple, the wallet's Good-roster word, and the card it continues. */
function WhyCell({ r }: { r: Row }) {
  const size = r.kind === "multiple"
    ? null
    : r.group === "received" || r.group === "transfer"
      ? <ValueCell detail={r.detail} />
      : r.usd === null
        ? <span className="muted" title="no USD price at the card: never $0">unpriced</span>
        : <b>{usd(r.usd)}</b>;
  const bits: React.ReactNode[] = [];
  if (r.kind === "multiple" && r.multiple != null)
    bits.push(<b key="x">{times(r.multiple)} since the buy</b>);
  if (size) bits.push(<span key="s">{size}</span>);
  if (r.mcap_usd != null) bits.push(<span key="m">at {usd(r.mcap_usd)} MC</span>);
  if (r.kind !== "multiple" && r.multiple != null)
    bits.push(<span key="mx">{times(r.multiple)} on the position</span>);
  if (r.verdict) bits.push(<GoodWord key="v" roster={r.verdict} />);
  return (
    <span className="ev-why">
      <span className="ev-why-line">
        {bits.length ? bits.map((b, i) => <span key={i}>{i ? " · " : ""}{b}</span>)
          : <span className="muted">—</span>}
      </span>
      {r.replied_to && (
        <span className="ev-thread" title={`message ${r.replied_to.message_id}`}>
          ↳ {r.replied_to.kind_label
            ? `reply to ${r.replied_to.kind_label}${r.replied_to.created_at ? ` · ${ago(r.replied_to.created_at)} ago` : ""}`
            : `reply to message ${r.replied_to.message_id}`}
        </span>
      )}
    </span>
  );
}

/** The failed cards under these filters, one line per room and reason,
 *  with the action that exists -- above the list, so a room the bot was
 *  removed from is not found by reading forty rows. */
function Problems({ d, onShow }: { d: Feed; onShow: (() => void) | null }) {
  if (d.problems_error)
    return (
      <div className="ev-problems" role="status">
        <div className="ev-problems-head">
          <span className="sv-icon" aria-hidden="true">!</span>
          <b className="ev-problems-title">Some cards failed to deliver, and their reasons could not be read.</b>
        </div>
        {onShow && <button className="tiny" onClick={onShow}>Show failed cards</button>}
      </div>
    );
  const groups = d.problems?.groups ?? [];
  if (!groups.length) return null;
  const total = groups.reduce((a, g) => a + g.n, 0);
  return (
    <div className="ev-problems" role="status">
      <div className="ev-problems-head">
        <span className="sv-icon" aria-hidden="true">!</span>
        <b className="ev-problems-title">
          {d.problems?.capped ? "At least " : ""}{num(total)} card{total === 1 ? "" : "s"} could not be delivered
        </b>
        {onShow && <button className="tiny" onClick={onShow}>Show failed cards</button>}
      </div>
      <ul className="ev-problems-list">
        {groups.map((g) => (
          <li key={`${g.room_label}:${g.reason}`}>
            <span className="ev-problems-room">{g.room_label}</span>
            <span>
              {g.reason}
              <span className="muted"> · {num(g.n)} card{g.n === 1 ? "" : "s"}{g.last_at ? `, last ${ago(g.last_at)} ago` : ""}</span>
            </span>
            {g.action
              ? <span className="ev-deliv-act">{g.action}</span>
              : g.transient ? <span className="muted small">Passing: later cards still go out.</span> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function TrackedAlerts() {
  const navigate = useNavigate();
  const [kind, setKind] = useUrlState<string>("kind", "");
  const [state, setState] = useUrlState<string>("state", "");
  const [chain] = useUrlState<string>("chain", "");
  const [range, setRange] = useUrlState<string>("range", "", RANGES.map(([k]) => k));
  const [wallet, walletTyped, setWalletTyped, setWallet] = useTyped("wallet");
  const [token, tokenTyped, setTokenTyped, setToken] = useTyped("token");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  // "Show failed cards" lists them AND takes the reader there: the press lit
  // the Failed tile and changed the URL, but the cards start under the
  // problems card, below the fold at 1440 -- nothing on screen changed and
  // the press read as a no-op (the feeds review, D6).
  const cardsRef = useRef<HTMLDivElement | null>(null);
  const showFailed = () => {
    setState("FAILED");
    jumpBelowBar(cardsRef.current);
  };

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (kind) q.set("kind", kind);
  if (state) q.set("state", state);
  if (chain) q.set("chain", chain);
  if (wallet) q.set("wallet", wallet);
  if (token) q.set("token", token);
  if (range) q.set("range", range);
  if (offset) q.set("offset", String(offset));
  // No `isEmpty`: this page says WHY it is empty (dashboard.md).
  const live = useLive<TrackedAlertFeed>(`/tracked-alerts?${q}`, { interval: REFRESH.active });
  // A refusal (`ok: false`) counts nothing: its tiles are "—", never 0.
  const feed = live.data && live.data.ok !== false ? live.data as Feed : null;

  // The tiles count from the server, under the other filters in force
  // (`kind_counts` / `state_counts`); before the first answer the chips'
  // own order draws the row with nothing counted, never zeros.
  const counts = new Map((feed?.kind_counts ?? feed?.chips ?? []).map((c) => [c.key, c.n]));
  const kindTiles: Tile[] = CHIPS
    .filter(([k]) => k !== "notsent" || kind === "notsent")
    .filter(([k]) => k === "" || k === kind || !feed || (counts.get(k) ?? 0) > 0)
    .map(([k, label]) => ({
      key: k, label: k === "" ? "All cards" : label, n: feed ? (counts.get(k) ?? 0) : null,
      tone: k === "" ? "accent" : CHIP_TONE[k] ?? "muted",
    }));
  const sc = feed?.state_counts;
  // "All cards" in the delivery row is every card under the CATEGORY in
  // force, whatever happened to it: the states it splits into, summed.
  const allStates = sc ? Object.values(sc).reduce((a, b) => a + (b ?? 0), 0) : null;
  const stateTiles: Tile[] = [
    { key: "", label: "All cards", n: allStates, tone: "accent", icon: "all",
      basis: RANGE_WORDS[range] ?? undefined },
    ...DELIVERY
      .filter(([s]) => s !== "PENDING" || (sc?.PENDING ?? 0) > 0 || state === s)
      .map(([s, label, tone, hint]) => ({ key: s, label, n: sc ? (sc[s] ?? 0) : null, tone, hint,
                                          icon: DELIVERY_ICON[s] })),
  ];
  const kindGroup: TileGroup = { label: "What happened", value: kind, onPick: setKind,
    tiles: kindTiles.filter((x) => x.key !== ""), total: feed ? (counts.get("") ?? 0) : null };
  const stateGroup: TileGroup = { label: "Delivery", value: state, onPick: setState, tiles: stateTiles,
    total: allStates,
    note: "Delivered reached the room. Not sent: a rule held it back. Failed: Telegram refused it or did not answer — the reason and what to do are on the row. Not settled: claimed, and Telegram's answer was never recorded." };
  // The wallet's own chain decides its history: a Solana address has one,
  // an EVM address is the same on four chains and needs the tab picked.
  const historyChain = chain || (wallet && !wallet.toLowerCase().startsWith("0x") ? "solana" : "");
  // Half a pasted address is a filter still being typed, not a wallet.
  const whole = /^0x[0-9a-fA-F]{40}$/.test(wallet) || /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(wallet);
  const filtered = !!(kind || state || chain || wallet || token || range);
  // THE PAGER COUNTS CARDS THAT WERE READ (the 2026-10-15 visual QA, D1):
  // before the feed answered, and after it failed or refused, it read
  // "1–50 of more" with Next enabled over the skeleton or the failure. And
  // it is at the foot of the list too (D10): fifty cards are ~4,800px.
  const pager = feed ? (
    <Pager offset={offset} limit={PAGE} total={feed.total ?? null} onOffset={setOffset} />
  ) : null;
  const morePages = !!feed && (offset > 0 || (feed.total != null
    ? feed.total > PAGE : feed.rows.length >= PAGE));
  // A CHAIN TAB IS A CHAIN WHOSE CARDS CAN EXIST (D15): tracked-wallet
  // cards fire only where a tracked wallet is streamed (`track_alerts`,
  // Solana); EVM wallets are saved, not streamed, so ETHEREUM / BASE / BNB
  // / ROBINHOOD tabs could never match a card. With one chain there is no
  // strip at all (ChainTabs). An EVM wallet in the filter is the exception:
  // its history below is per chain, so every chain is offered to pick one.
  const evmWallet = wallet.toLowerCase().startsWith("0x");

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the title with its
          ONE live pill, ONE line of purpose, the feed's own note one hover
          away (it sat as a bare (i) beside the title). */}
      <PageHeader
        purpose="Every card your tracked wallets raised: what happened, where it went, and why any did not."
        note={live.data?.note || undefined}
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />
      <StaleNote reads={[{ what: "the tracked cards", ...live }]} />

      <StatusTiles {...stateGroup} />

      {/* Labelled fields (172.jpg): the word above its control, one band
          that wraps, never scrolls, on a narrow page. */}
      <div className="filters feed-filters">
        <div className="lfields">
          <div className="lfield"><span>Chain</span>
            <ChainTabs feature={evmWallet ? undefined : "track_alerts"} />
          </div>
          <label className="lfield">
            <span>Period</span>
            <select value={range} onChange={(e) => setRange(e.target.value)}>
              {RANGES.map(([k]) => <option key={k} value={k}>{RANGE_WORDS[k]}</option>)}
            </select>
          </label>
          <label className="lfield">
            <span>Category</span>
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {CHIPS.filter(([k]) => k !== "notsent" || kind === "notsent")
                .map(([k, label]) => <option key={k} value={k}>{k ? label : "All categories"}</option>)}
            </select>
          </label>
          <label className="lfield ta-filter">
            <span>Wallet</span>
            <span className="ta-box">
              <input value={walletTyped} placeholder="Any wallet" aria-label="Filter by wallet address"
                     onChange={(e) => setWalletTyped(e.target.value)} />
              {/* The box's own clear, now that no chip repeats its value. */}
              {walletTyped && (
                <button type="button" className="ghost tiny" aria-label="Clear the wallet filter"
                        title="Clear the wallet filter"
                        onClick={() => { setWalletTyped(""); setWallet(""); }}>×</button>
              )}
            </span>
          </label>
          <label className="lfield ta-filter">
            <span>Token</span>
            <span className="ta-box">
              <input value={tokenTyped} placeholder="Any token (CA)" aria-label="Filter by token contract address"
                     onChange={(e) => setTokenTyped(e.target.value)} />
              {tokenTyped && (
                <button type="button" className="ghost tiny" aria-label="Clear the token filter"
                        title="Clear the token filter"
                        onClick={() => { setTokenTyped(""); setToken(""); }}>×</button>
              )}
            </span>
          </label>
          {/* Every filter here shows its value in its own control (a lit
              tile, a field, a filled box), so no chip repeats it (D16):
              only Clear all, once two are set. */}
          <ClearFilters keys={FILTER_KEYS} shown={FILTER_KEYS}
                        labels={{ state: "delivery", kind: "category" }} />
        </div>
      </div>

      {whole && (historyChain
        ? <WalletHistory chain={historyChain} wallet={wallet} />
        : <p className="muted">Pick a chain above to see this EVM wallet's performance over time.</p>)}

      <div className="page-grid with-side ta-grid">
        {/* The work first: what failed and what to do -- at the top of the
            side column beside the list, above the list when stacked. Above
            the list at 1440 it pushed the first card to y=1170, no card on
            the first screen (the feeds review, D2); its rooms and actions
            read the same in the side's width. */}
        {feed && <Problems d={feed} onShow={state === "FAILED" ? null : showFailed} />}

        <div className="ta-main">
      {/* No counts note on the panel: the Delivery tiles above say them,
          each one a filter (Track A, 2026-10-14). */}
      <div ref={cardsRef} className="ta-cards">
      <Panel
        title="Cards"
        actions={pager}
      >
        <Body live={live} rows={8} what="the tracked cards">
          {(raw) => {
            const d = raw as Feed;
            return d.rows.length ? (
            <EventList
              label="Tracked cards"
              aux="overlay"
              rows={d.rows.map((r) => {
                const tx = r.tx_hash ? explorer(r.chain, "tx", r.tx_hash) : null;
                return {
                  key: r.id,
                  onOpen: () => navigate(`/admin/wallets/${r.chain}/${r.wallet}?from=tracked`),
                  when: (
                    <span className="ev-when" title={stamp(r.created_at)}>
                      {ago(r.created_at)} ago
                      {tx && <a className="ev-tx" href={tx} target="_blank" rel="noreferrer">tx</a>}
                    </span>
                  ),
                  what: <WhatTag label={r.kind_label} tone={KIND_TONE[r.kind] ?? TONE[r.group] ?? "muted"}
                                 title={r.categories.length ? `fired: ${r.categories.join(", ")}` : undefined} />,
                  who: <WhoCell chain={r.chain} wallet={r.wallet} token={r.token} symbol={r.symbol} from="tracked" />,
                  why: <WhyCell r={r} />,
                  delivery: r.delivery
                    ? <DeliveryCell d={r.delivery} room={r.room_label} />
                    : <span className="ta-status">{r.status} · {r.room_label}</span>,
                  // "only" is the row's trailing action (the 2026-10-15
                  // visual QA, D8). Inside the wallet cell its hidden
                  // button still took its width: a gap of nothing between
                  // the name and "on TOKEN", the "on" at a different x on
                  // every row, the chain pill pushed under nicknamed
                  // wallets, and at 768 "on TRK0 · SOLANA" floated under
                  // the Delivery header. Alpha, with no button, was tight.
                  aux: wallet !== r.wallet ? (
                    <button className="ghost tiny ev-only" title="Only this wallet's cards"
                            onClick={() => setWallet(r.wallet)}>only</button>
                  ) : null,
                };
              })}
            />
          ) : (
            // The shared empty block (the 2026-10-14 UX brief): what was
            // looked at, and why nothing is there.
            // The why names the CAUSE (the 2026-10-15 visual QA, D15): with
            // filters set, cards ARE stored and the filters are why none
            // show -- the history caveat sent the reader looking for a
            // storage gap that was not there. It stays for an empty store.
            <EmptyBlock
              title={filtered ? "No card matches these filters." : "No tracked-wallet card recorded yet."}
              checked={filtered ? "every stored tracked card, with the filters above"
                : "every stored tracked card, in every room"}
              why={filtered
                ? "The cards were read; none meets every filter above. Clear one to widen the list."
                : "Cards are recorded from this release on; earlier tracked cards were never stored, so they cannot be listed. Each new card a tracked wallet raises appears here in its category, in every room it reached, or with the reason it was not sent."}
              at={live.updatedAt} />
          );
          }}
        </Body>
        {morePages && <div className="table-foot ev-foot">{pager}</div>}
      </Panel>
      </div>
        </div>

        {/* THE SIDE COLUMN: the categories, each a filter, counted inside
            the delivery filter in force -- what each press would list. */}
        <aside className="feed-side">
          <Breakdown title="By category" {...kindGroup}
                     foot={feed ? `Over ${num(counts.get("") ?? 0)} card${(counts.get("") ?? 0) === 1 ? "" : "s"} under the filters above; a card per room it went to.` : undefined} />
        </aside>
      </div>
    </>
  );
}

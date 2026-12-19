// Tokens: every contract the bot has alerted on, as ONE working list.
//
// The owner's visual redesign override (2026-10-15, redesign_brief.md):
// "still looks like the same dense, dark, table-heavy internal dashboard".
// Part 16's page was four counter tiles, a two-row filter band and an
// eleven-column grid of uppercase heads and NO DATA / NOT MEASURED pills.
// It is now read top-down as:
//
//   1. the header and its count (said once -- the old Total tokens tile);
//   2. ONE compact KPI row: watching now, alerting in 24h, stale readings;
//   3. the workspace card: labelled filter fields (172.jpg), then the list
//      as rows-as-cards (175.jpg) -- six decision columns, each row saying
//      LIVE vs STALE (a dot and "Updated 2m ago" / "Stale · 3h"), WATCHING
//      vs NOT, current values vs unavailable (one quiet dash with its
//      reason), and its last alert beside how many fired in the last day.
//      Narrower than the table needs (a phone, a tablet beside the sidebar)
//      every row is a card instead.
//
// Everything is a stored read. Opening this page calls no provider: market
// figures are the newest reading the bot already holds, and each one carries
// its age.

import { useEffect, useLayoutEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useLive } from "../lib/refresh";
import ChainTabs, { chainWord } from "../components/ChainTabs";
import Pager from "../components/Pager";
import { usePeek } from "../components/QuickView";
import { SavedViews } from "../components/Workspace";
import WorkspaceTabs from "../components/WorkspaceTabs";
import { DataTable, type Column } from "../components/DataTable";
import UrlSegmented from "../components/Segmented";
import {
  Badge, Body, Chain, Freshly, Metric, NoteTip, TokenLink,
  ago, num, pct, price, short, usd,
} from "../lib/ui";
import { HeadCount, PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { ENGINE_NOTE } from "../components/WatchKind";

interface T {
  chain: string; token: string; symbol: string | null; name: string | null;
  alerts: number; first_alert: number; last_alert: number; dormant: number;
  freshie: number; whale: number; peak_roi: number | null;
  /** Alerts on this token in the last 24h, over the same grouping as
   *  `alerts`; absent from an older server. */
  alerts_24h?: number | null;
  /** Null when the watch read failed: unknown, never "not watching". */
  drawdown: number | null; best_mcap: number | null; watching: boolean | null;
  /** Which kind of watch (`watch_service`): an engine watch sends no buyer
   *  alert, a seat on BNB / Robinhood cannot alert. */
  watch_kind?: "alerting" | "cannot_alert" | "engine" | null;
  /** True when some of this row's alerts are still filed under a chain the
   *  token cannot be on (an 0x token "on Solana" the chain repair could not
   *  place) and the chain shown is the EVM default, not a reading. */
  chain_guessed?: boolean;
  /** Holders as stored on the token row; null when never read. */
  holder_count: number | null;
  /** LIVE / PARTIAL / STALE / NOT_MEASURED for the market reading. */
  market_freshness: string;
  /** The one market-state contract (services/market_state). */
  market_state?: MarketState;
  name_source?: string | null;
  /** From the newest stored market reading; null when none was ever taken. */
  mcap_usd: number | null; liquidity_usd: number | null;
  /** The same reading's price; null when it carried none. */
  price_usd?: number | null;
  /** The index's own 24h move -- only a reading the bot took itself carries
   *  one (a stored snapshot keeps none). Null is unknown, never 0%. */
  change24h?: number | null;
  /** "fdv" when no market cap was reported and FDV stands in for it. */
  mcap_measure?: "mcap" | "fdv" | null;
  volume24h: number | null; market_ts: number | null;
  last_activity: number | null;
  best_signal?: number | null; wallet_count?: number | null;
}
interface Summary {
  total: number | null; active_24h: number | null;
  /** The ALERTING watches only. The engine's (no buyer alerts) and seats on
   *  chains nothing sweeps are counted apart; null = the read failed. */
  watching: number | null; alerts_24h: number | null;
  watching_engine?: number | null; watching_cannot_alert?: number | null;
  engine_note?: string;
}

const FILTER_KEYS = ["chain", "watch", "activity", "min_alerts", "q"] as const;

/** Column key → the backend `order_by` for each direction it supports. */
const ORDER_OF: Record<string, Partial<Record<"asc" | "desc", string>>> = {
  token: { asc: "symbol", desc: "symbol_desc" },
  chain: { asc: "chain" },
  alerts: { desc: "alerts", asc: "fewest_alerts" },
  last: { desc: "latest", asc: "oldest_activity" },
  holders: { desc: "holders", asc: "holders_asc" },
  first: { desc: "first" },
  peak: { desc: "peak" },
  drawdown: { asc: "drawdown" },
};
function toServer(order: string): { by: string; dir: "asc" | "desc" } {
  for (const [col, dirs] of Object.entries(ORDER_OF)) {
    for (const [dir, key] of Object.entries(dirs)) {
      if (key === order) return { by: col, dir: dir as "asc" | "desc" };
    }
  }
  return { by: "last", dir: "desc" };
}

/** Every order the endpoint has (`TOKEN_ORDERS`), in the reader's words: the
 *  Sort field offers them all, so a header click is never an order the
 *  field cannot name. */
const ORDER_WORDS: [string, string][] = [
  ["latest", "Latest alert"], ["oldest_activity", "Oldest alert"],
  ["alerts", "Most alerts"], ["fewest_alerts", "Fewest alerts"],
  ["first", "Newest first alert"], ["holders", "Most holders"],
  ["holders_asc", "Fewest holders"], ["peak", "Best peak ROI"],
  ["drawdown", "Deepest drawdown"], ["symbol", "Symbol A–Z"],
  ["symbol_desc", "Symbol Z–A"], ["chain", "Chain"],
];

const OPTIONAL = new Set(["volume", "holders", "alerts", "wallets", "signal", "peak", "first"]);
const PAGE = 100;
/** Narrower than this the list is a grid of cards: the table's six columns
 *  need about this much to show without scrolling sideways. Measured on the
 *  workspace card, never the viewport (`main` narrows when the sidebar
 *  opens). */
const CARDS_BELOW = 960;

/** A stored reading, or an honest "not measured" -- never a zero. */
export interface MarketState {
  state: "CURRENT" | "PARTIAL" | "STALE" | "UNAVAILABLE";
  age_s: number | null; source: string | null; missing: string[]; why: string;
}

const FIELD_NAME: Record<string, string> = {
  price_usd: "price", mcap_usd: "market cap", liquidity_usd: "liquidity",
};

/** Age, source and what is missing: the hover of every freshness word. */
function stateTitle(m: MarketState, age: string) {
  return [m.why || (m.state === "CURRENT" ? "current reading" : ""),
    m.source ? `source: ${m.source}` : "",
    age ? `age: ${age}` : "",
    m.missing.length ? `missing: ${m.missing.map((k) => FIELD_NAME[k] ?? k).join(", ")}` : ""]
    .filter(Boolean).join(" · ");
}

/** One compact badge for a market reading: its state, with age, source and
 *  what is missing on hover. The same contract as the watch cards. */
export function MarketBadge({ m }: { m?: MarketState | null }) {
  if (!m) return <span className="muted small">no state</span>;
  const age = m.age_s == null ? "" : m.age_s < 90 ? `${m.age_s}s` : m.age_s < 5400
    ? `${Math.round(m.age_s / 60)}m` : `${Math.round(m.age_s / 3600)}h`;
  const tone = m.state === "CURRENT" ? "ok" : m.state === "UNAVAILABLE" ? "muted" : "warn";
  const label = m.state === "CURRENT" ? "LIVE" : m.state === "UNAVAILABLE" ? "NO DATA"
    : m.state === "STALE" ? `STALE · ${age}` : "PARTIAL";
  return <Badge tone={tone} title={stateTitle(m, age)}>{label}</Badge>;
}

/** A figure nothing measured is ONE quiet dash with its why on hover (the
 *  qa-discovery audit, M9; the redesign override: "a quiet dash with its
 *  reason on hover, never an invented number"). Unknown, never 0. */
export function Unread({ why }: { why: string }) {
  return <span className="muted unread" title={why} aria-label={why}>—</span>;
}

// No reading at all: the state the freshness line names "No reading yet".
const noReading = (t: T) => !t.market_state || t.market_state.state === "UNAVAILABLE";

/** A market figure from the row's newest reading: the value, dimmed when the
 *  reading is stale and its age on hover -- or ONE quiet dash saying which
 *  absence it is (no reading at all, or a reading without this field). */
function Reading({ v, t, what, fmt = usd, none }: {
  v: number | null | undefined; t: T; what: string;
  fmt?: (n: number) => string; none?: boolean;
}) {
  if (v == null && none) return <Unread why={`No market reading for this token yet: ${what} not measured, not zero.`} />;
  if (v == null) return <Unread why={`The newest reading carried no ${what}: not measured, not zero.`} />;
  const stale = t.market_freshness === "STALE";
  return (
    <span title={t.market_ts ? `read ${ago(t.market_ts)} ago${stale ? " — stale" : ""}` : undefined}
          className={stale ? "stale-value" : undefined}>
      {fmt(v)}
    </span>
  );
}

/** The 24h move, green up / red down, from the reading the price came from.
 *  None when nothing was read (the price beside it already says so); a dash
 *  with its why when the reading carried no change. */
function Change({ t }: { t: T }) {
  if (noReading(t)) return null;
  const c = t.change24h;
  if (c == null)
    return (
      <span className="tok-chg" title="The newest reading carries no 24h change (stored readings keep none): not measured, not zero.">
        24h —
      </span>
    );
  const stale = t.market_freshness === "STALE";
  return (
    <span className={`tok-chg ${c > 0 ? "up" : c < 0 ? "down" : ""}${stale ? " stale-value" : ""}`}
          title={`the index's 24h move, at the reading ${t.market_ts ? `${ago(t.market_ts)} ago` : ""}`}>
      {c > 0 ? "▲ " : c < 0 ? "▼ " : ""}{Math.abs(c).toFixed(1)}% <span className="tok-chg-span">24h</span>
    </span>
  );
}

/** Monitoring, active or not: ONE pill. */
function Monitoring({ t }: { t: T }) {
  // Unknown is not "not watching": the watch read failed.
  if (t.watching == null) {
    return <span className="chip tok-watch muted" title="The live watches could not be read">—</span>;
  }
  // An ENGINE watch is not the alerting kind (owner, 2026-10-21): it
  // measures what a tracked wallet's buy did next and sends no buyer alert.
  if (t.watching && t.watch_kind === "engine") {
    return <span className="chip tok-watch" title={`${ENGINE_NOTE}: opened when a tracked wallet bought; never on the webhook, never judged`}>Engine</span>;
  }
  if (t.watching && t.watch_kind === "cannot_alert") {
    return <span className="badge warn tok-watch" title="Watched on a chain nothing sweeps for buys: it tracks price but cannot alert">Watching · no alerts</span>;
  }
  return t.watching
    ? <span className="badge ok tok-watch" title="A live watch is running on this token">Watching</span>
    : <span className="chip tok-watch" title="No live watch on this token">Not watching</span>;
}

/** LIVE vs STALE at a glance: a dot and the reading's age in words. */
function Freshness({ t }: { t: T }) {
  const m = t.market_state;
  const age = t.market_ts ? ago(t.market_ts) : "";
  if (!m || (m.state === "UNAVAILABLE" && m.age_s == null))
    return (
      <span className="tok-fresh" title={m?.why || "No market reading has been stored for this token: nothing is unknown here but the reading."}>
        <i className="dot off" />No reading yet
      </span>
    );
  const [tone, word] =
    m.state === "CURRENT" ? ["ok", `Updated ${age} ago`]
      : m.state === "STALE" ? ["warn", `Stale · ${age}`]
        : m.state === "PARTIAL"
          ? ["warn", `Partial · no ${m.missing.map((k) => FIELD_NAME[k] ?? k).join(", ")}`]
          : ["off", `Empty reading · ${age}`];
  return (
    <span className="tok-fresh" title={stateTitle(m, age)}>
      <i className={`dot ${tone}`} />{word}
    </span>
  );
}

/** The token: its mark, symbol and name, chain and short contract. */
function TokenId({ t }: { t: T }) {
  const initial = (t.symbol || t.token).replace(/^\$/, "").slice(0, 1).toUpperCase();
  return (
    <span className="tok-id">
      <span className={`tok-mark chain-${t.chain}`} aria-hidden="true">{initial}</span>
      <span className="tok-names">
        <span className="tok-line1">
          <TokenLink chain={t.chain} token={t.token} symbol={t.symbol} />
          {t.name
            ? <span className="tok-name" title={t.name_source ? `${t.name} · from ${t.name_source}` : t.name}>{t.name}</span>
            : <span className="tok-name muted" title="No stored or cached reading has named this token.">no name recorded</span>}
        </span>
        <span className="tok-line2">
          <Chain chain={t.chain} />
          {t.chain_guessed && (
            <NoteTip text={`Shown on ${chainWord(t.chain)} by default: some of this token's alerts were filed under the wrong chain and no stored reading says which EVM chain it is on.`} />
          )}
          <span className="mono tok-ca" title={t.token}>{short(t.token, 4, 4)}</span>
        </span>
      </span>
    </span>
  );
}

/** Recent apart from historical: the last alert, then how many fired in the
 *  last day beside the total. */
function LastAlert({ t }: { t: T }) {
  const recent = t.alerts_24h;
  return (
    <span className="pair" title={`dormant ${t.dormant} · fresh ${t.freshie} · whale ${t.whale}`}>
      <b>{t.last_alert ? `${ago(t.last_alert)} ago` : "—"}</b>
      <span>
        {recent == null ? null
          : recent > 0 ? <span className="tok-recent">{num(recent)} in 24h</span>
            : "none in 24h"}
        {recent == null ? "" : " · "}{num(t.alerts)} total
      </span>
    </span>
  );
}

/** Below CARDS_BELOW px the list is cards. The docked Columns panel widens
 *  `main`'s padding while it is open; that change is not a narrower page
 *  (it flipped the table it was choosing columns for into cards). */
function useNarrow(px: number) {
  const [el, setEl] = useState<HTMLElement | null>(null);
  const [narrow, setNarrow] = useState(false);
  useLayoutEffect(() => {
    if (!el) return;
    const fit = () => {
      if (document.documentElement.hasAttribute("data-cols-open")) return;
      setNarrow(el.clientWidth < px);
    };
    fit();
    // Not a clock: it fires when the card's width changes, and only then.
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [el, px]);
  return [setEl, narrow] as const;
}

/** The phone / narrow list: every row a card (the redesign brief: "Phone:
 *  rows become cards"). Same row, same quick view, same links. */
function TokenCards({ rows, onOpen }: { rows: T[]; onOpen: (t: T) => void }) {
  return (
    <ul className="tok-cards" aria-label="Alerted tokens">
      {rows.map((t) => (
        <li key={`${t.chain}:${t.token}`} className="tok-card" tabIndex={0}
            onClick={(e) => {
              // A link inside the card is the link's (the DataTable rule).
              if ((e.target as HTMLElement).closest("a,button,input,select,label,summary")) return;
              onOpen(t);
            }}
            onKeyDown={(e) => {
              if (e.target !== e.currentTarget || (e.key !== "Enter" && e.key !== " ")) return;
              e.preventDefault();
              onOpen(t);
            }}>
          <div className="tok-card-top">
            <TokenId t={t} />
            <Monitoring t={t} />
          </div>
          <dl className="tok-card-figs">
            <div>
              <dt>Price</dt>
              <dd><Reading v={t.price_usd} t={t} what="price" fmt={price} none={noReading(t)} />
                <Change t={t} /></dd>
            </div>
            <div>
              <dt>{t.mcap_measure === "fdv" ? "FDV" : "Market cap"}</dt>
              <dd><Reading v={t.mcap_usd} t={t} what="market cap" none={noReading(t)} /></dd>
            </div>
            <div>
              <dt>Liquidity</dt>
              <dd><Reading v={t.liquidity_usd} t={t} what="liquidity" none={noReading(t)} /></dd>
            </div>
          </dl>
          <div className="tok-card-foot">
            <Freshness t={t} />
            <span className="tok-card-alert">
              Last alert {t.last_alert ? `${ago(t.last_alert)} ago` : "—"}
              {t.alerts_24h ? <> · <span className="tok-recent">{num(t.alerts_24h)} in 24h</span></> : null}
            </span>
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Largest stored moves among the tokens currently listed. */
function TopMovers({ rows }: { rows: T[] }) {
  const moved = rows.filter((t) => t.change24h != null)
    .sort((a, b) => Math.abs(b.change24h!) - Math.abs(a.change24h!)).slice(0, 8);
  return (
    <section className="card tok-chart">
      <div className="card-head"><h2 className="card-title">Biggest 24h moves</h2></div>
      {moved.length ? (
        <ul className="uniform-facts">
          {moved.map((t) => (
            <li key={`${t.chain}:${t.token}`}>
              <TokenId t={t} />
              <Change t={t} />
            </li>
          ))}
        </ul>
      ) : <p className="muted small">No 24h change is stored for the tokens on this page.</p>}
    </section>
  );
}

export default function Tokens() {
  const [, peek] = usePeek();
  // In the URL: a refresh, a copied link and Back reopen the same list.
  const [chain] = useUrlState<string>("chain", "");
  const [watch] = useUrlState<string>("watch", "");
  const [activity, setActivity] = useUrlState<string>("activity", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const [order, setOrder] = useUrlState<string>("sort", "latest");
  const [minAlerts, setMinAlerts] = useUrlState<string>("min_alerts", "1");
  const moreSet = [watch, activity, minAlerts !== "1" ? "x" : ""].filter(Boolean).length;
  const [q, setQ] = useUrlState<string>("q", "");
  // Typed into a local box and written to the URL once typing pauses. Written
  // per keystroke, every letter of a contract address was a new request.
  const [typed, setTyped] = useState(q);
  useEffect(() => setTyped(q), [q]);
  useEffect(() => {
    if (typed === q) return;
    const t = window.setTimeout(() => setQ(typed), 350);
    return () => window.clearTimeout(t);
  }, [typed, q, setQ]);
  const [cardRef, narrow] = useNarrow(CARDS_BELOW);

  const p = new URLSearchParams({ limit: String(PAGE), order_by: order,
                                  min_alerts: minAlerts });
  if (chain) p.set("chain", chain);
  if (watch) p.set("watch", watch);
  if (activity) p.set("activity", activity);
  if (q.trim()) p.set("q", q.trim());
  if (offset) p.set("offset", String(offset));
  const live = useLive<{ tokens: T[]; total: number | null; summary?: Summary;
                         orders?: string[] }>(`/tokens?${p}`, {
    interval: 45,
    isEmpty: (d) => !(d as { tokens: T[] }).tokens?.length,
  });
  const sm = live.data?.summary;
  const rows = live.data?.tokens ?? null;

  // SIX DECISION COLUMNS (the redesign override): the token, its status
  // (watching, and how fresh its reading is), price over its 24h move,
  // market cap, liquidity, the last alert over its 24h count. Volume,
  // holders and the alert-quality columns are one click away in Columns.
  const columns: Column<T>[] = [
    { key: "token", label: "Token", orderKey: "token", sticky: true,
      cell: (t) => <TokenId t={t} /> },
    { key: "status", label: "Status",
      hint: "Monitoring (a live watch or not), then the market reading: Updated (current and complete), Partial, Stale (last-known values, with age) or No reading.",
      cell: (t) => <span className="tok-status"><Monitoring t={t} /><Freshness t={t} /></span> },
    { key: "price", label: "Price · 24h", align: "right", sort: (t) => t.change24h ?? null,
      hint: "The newest reading's price, with the index's 24h move under it when that reading carried one. Sorts this page by the 24h move.",
      cell: (t) => (
        <span className="pair">
          <b><Reading v={t.price_usd} t={t} what="price" fmt={price} none={noReading(t)} /></b>
          <Change t={t} />
        </span>
      ) },
    { key: "mcap", label: "Market cap", align: "right",
      hint: "The newest stored reading; hover for its age. Not sortable in the database: it lives in the snapshot store, not on the alert rows.",
      sort: (t) => t.mcap_usd,
      cell: (t) => (
        <span>
          <Reading v={t.mcap_usd} t={t} what="market cap" none={noReading(t)} />
          {t.mcap_measure === "fdv" && (
            <span className="muted small"
                  title="No market cap was reported for this reading; this is fully diluted value."> FDV</span>
          )}
        </span>
      ) },
    { key: "liquidity", label: "Liquidity", align: "right", sort: (t) => t.liquidity_usd,
      cell: (t) => <Reading v={t.liquidity_usd} t={t} what="liquidity" none={noReading(t)} /> },
    { key: "last", label: "Last alert", orderKey: "last", align: "right",
      hint: "When the newest alert fired, then how many fired in the last 24h beside the token's total.",
      cell: (t) => <LastAlert t={t} /> },
    { key: "actions", label: "", align: "right",
      cell: (t) => (
        <Link className="button-link tiny" to={`/admin/tokens/${t.chain}/${t.token}`}
              title={`Open ${t.symbol ?? "this token"}'s page`}>Open</Link>
      ) },
    // Optional: off until asked for.
    { key: "volume", label: "Volume 24h", align: "right", sort: (t) => t.volume24h,
      cell: (t) => <Reading v={t.volume24h} t={t} what="24h volume" none={noReading(t)} /> },
    { key: "holders", label: "Holders", align: "right", orderKey: "holders",
      cell: (t) => t.holder_count != null ? num(t.holder_count)
        : <Unread why="Holders were never read for this token: not measured, not zero." /> },
    { key: "alerts", label: "Alerts", align: "right", orderKey: "alerts",
      cell: (t) => (
        <b title={`dormant ${t.dormant} · fresh ${t.freshie} · whale ${t.whale}`}>{num(t.alerts)}</b>
      ) },
    { key: "wallets", label: "Wallets", align: "right", sort: (t) => t.wallet_count,
      hint: "Distinct wallets the bot has observed on this token",
      cell: (t) => <Metric value={t.wallet_count} missing="not_measured" /> },
    { key: "signal", label: "Best signal", align: "right", sort: (t) => t.best_signal,
      cell: (t) => <Metric value={t.best_signal} missing="not_measured" format={(v) => v.toFixed(0)} /> },
    { key: "first", label: "First alert", orderKey: "first",
      cell: (t) => `${ago(t.first_alert)} ago` },
    { key: "peak", label: "Peak ROI", align: "right", orderKey: "peak",
      hint: "The highest SAMPLED return after an alert, not a continuous high",
      cell: (t) => t.peak_roi != null ? <span className={t.peak_roi >= 0 ? "ok" : "bad"}>{pct(t.peak_roi)}</span>
        : <span className="muted">pending</span> },
  ];
  const choice = useColumnChoice("tokens-v3", columns,
                                 (c) => !OPTIONAL.has(c.key),
                                 (c) => c.key === "token" || c.key === "actions");
  const server = toServer(order);

  // The tiles wait for the FIRST answer with a skeleton; after a failed
  // first read each says UNKNOWN (the block below says why), never 0.
  const waiting = live.data === null && !live.error;
  // A COUNT IS SAID ONCE (the brief's review, L4). The count beside the
  // title IS the list's count -- there is no Total tokens tile any more --
  // so it is always drawn, and says "found" only when a filter narrows the
  // list (the chain is the list it was counted on).
  const narrowed = !!(watch || activity || q.trim() || minAlerts !== "1");
  const total = live.data?.total ?? null;
  const paged = offset > 0 || total == null || total > PAGE;
  // STALE READINGS ARE COUNTED OVER THE ROWS ON SCREEN, and say so: a count
  // over every alerted token would read every token's newest snapshot on
  // each 45s poll. Measured only -- before the first answer, or after a
  // failed one, there is no count.
  const stale = rows ? rows.filter((t) => t.market_state?.state === "STALE").length : null;
  const unread = rows ? rows.filter((t) => noReading(t)).length : null;
  const where = rows && total != null && rows.length >= total ? "listed" : "on this page";

  return (
    <div className="uniform-page">
      {/* The shared header (the 2026-10-14 UX brief): the purpose is the
          registry's (lib/nav.ts), the method one hover away. */}
      <PageHeader
        title="Tokens"
        purpose="Alerted and watched tokens"
        primary={<Link className="button-link uniform-primary" to={`/admin/live${chain ? `?chain=${chain}` : ""}`}>Open Watchboard</Link>}
        note="Market figures are the newest reading the bot already holds for each token, dimmed when stale and each with its age. Opening this page asks no provider for anything."
        // ONE live pill, here: the list's card draws none.
        meta={<>
          <HeadCount n={total}
                     label={narrowed ? "found" : chain ? `alerted on ${chainWord(chain)}` : "alerted"} />
          <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                   cause={live.cause} />
        </>}
        actions={<SavedViews page="tokens" />}
      />

      {/* EVERY LINK CARRIES THE CHAIN THE NUMBER WAS COUNTED ON. They did
          not, so clicking "Active · 24h" while SOLANA was selected opened
          an every-chain list with a bigger count than the tile -- the one
          thing a drill-down must never do.

          And "Watching now" goes to the Watchboard, not to this list: this
          page is built FROM `alerts`, so a token being watched that has
          never alerted cannot appear in it at all. */}
      <SummaryRow label="Tokens at a glance" min={150}>
        {/* ALERTING ONLY, the rest said apart (owner, 2026-10-21: "it
            feels like the watchlist is rigged"): the engine's watches were
            counted here as watching, and they never send a buyer alert. */}
        <SummaryTile label="Watching now" loading={waiting}
                     href={`/admin/live${chain ? `?chain=${chain}` : ""}`}
                     value={<Metric value={sm?.watching} />}
                     basis={[
                       "alerting",
                       sm?.watching_engine ? `+${num(sm.watching_engine)} ${sm.engine_note || ENGINE_NOTE}` : "",
                       sm?.watching_cannot_alert ? `+${num(sm.watching_cannot_alert)} placed where nothing can alert` : "",
                     ].filter(Boolean).join(" · ")}
                     term="Live /watch seats that can send a buyer alert, whether or not the token ever alerted -- so this can count tokens the list below cannot show. Engine watches (a tracked wallet bought; the engine measures what happened next) are counted apart: they send no buyer alerts." />
        <SummaryTile label="Alerting in 24h" loading={waiting}
                     href={`/admin/tokens?activity=active${chain ? `&chain=${chain}` : ""}`}
                     value={<Metric value={sm?.active_24h} />}
                     basis={sm?.alerts_24h != null
                       ? `tokens · ${num(sm.alerts_24h)} alert${sm.alerts_24h === 1 ? "" : "s"} fired`
                       : "tokens alerted in the last day"} />
        <SummaryTile label="Stale readings" loading={waiting}
                     value={<Metric value={stale} />}
                     tone={stale ? "warn" : undefined}
                     basis={rows ? `of ${num(rows.length)} ${where} · ${num(unread)} never read` : undefined}
                     term="Tokens whose newest market reading is older than the live window, so their figures are last-known values. Counted over the rows the list shows, not every alerted token." />
      </SummaryRow>

      <WorkspaceTabs />

      <div className={rows ? "uniform-layout" : undefined}>
      <section className="card tok-work" ref={cardRef}>
        <div className="card-head">
          <h2 className="card-title">Alerted tokens</h2>
          <NoteTip text="Headers with ⇅ order every matching token in the database; market cap, liquidity and the 24h move order this page only. Hover a figure for its age. A row opens a quick view." />
          <span className="card-actions">
            {/* No pager before the first answer or after a failed one: with
                no list it said "1–100 of more" and offered Next over the
                failure block (seen forcing a 503, the 2026-10-14 UX brief's
                QA); none either for a list that fits on one page. */}
            {live.data && paged
              ? <Pager offset={offset} limit={PAGE}
                       total={live.data.total ?? null} onOffset={setOffset} />
              : null}
            {!narrow && <ColumnChooser choice={choice} />}
          </span>
        </div>

        {/* LABELLED FIELDS (172.jpg): the word above its control. Chain and
            monitoring are pill tabs, the rest dropdowns. */}
        <div className="lfields tok-fields">
          <label className="lfield tok-search">
            <span>Search</span>
            <input placeholder="Symbol or contract address" value={typed} aria-label="Search tokens"
                   onChange={(e) => setTyped(e.target.value)} />
          </label>
          {/* Beside the search: find, then order (and one filter row less
              wherever the fields wrap). */}
          <label className="lfield tok-sort">
            <span>Sort by</span>
            <select value={order} onChange={(e) => setOrder(e.target.value)}>
              {ORDER_WORDS.map(([k, w]) => <option key={k} value={k}>{w}</option>)}
            </select>
          </label>
          {/* §22: every supported chain, read from the backend registry. */}
          <div className="lfield tok-wide">
            <span>Chain</span>
            <ChainTabs />
          </div>
        </div>
        {/* THE SECONDARY FILTERS fold away (owner, 2026-10-24, the
            references: one toolbar -- search, chain, order -- over the
            table). Open by themselves while one is set, never closed by
            code (a set filter is never hidden). */}
        <details className="tok-more" open={moreSet > 0 || undefined}>
          <summary>More filters{moreSet ? ` · ${moreSet} set` : ""}</summary>
          <div className="lfields tok-fields">
          <div className="lfield tok-wide">
              <span>Monitoring</span>
              <UrlSegmented urlKey="watch"
                            options={[["", "All"], ["watching", "Watching"], ["unwatched", "Not watching"]]} />
            </div>
            <label className="lfield" title="All alerted: every token here. Alerted in 24h: its newest alert fired in the last day. New in 24h: its FIRST alert did.">
              <span>Activity</span>
              <select value={activity} onChange={(e) => setActivity(e.target.value)}>
                <option value="">All alerted</option>
                <option value="active">Alerted in 24h</option>
                <option value="new">New in 24h</option>
              </select>
            </label>
            <label className="lfield">
              <span>Alerts</span>
              <select value={minAlerts} onChange={(e) => setMinAlerts(e.target.value)}>
                <option value="1">Any</option>
                <option value="2">2 or more</option>
                <option value="5">5 or more</option>
              </select>
            </label>
          </div>
        </details>
        <ClearFilters keys={FILTER_KEYS}
                      labels={{ min_alerts: "min alerts", q: "search", watch: "monitoring" }} />

        <Body live={live} what="the token list" empty="No token matches these filters."
              checked={chain || watch || activity || q || minAlerts !== "1"
                ? "every alerted token, with the filters above"
                : "every token the bot has alerted on"}>
          {(d) => narrow
            ? <TokenCards rows={d.tokens} onOpen={(t) => peek("token", t.chain, t.token)} />
            : (
              <DataTable
                // The list IS the page's workspace: it scrolls with the
                // page, not inside a box that showed seven of a hundred
                // rows. Six columns fit the card at this width; added
                // ones keep the jumps and the scroll row above the table.
                box={false}
                rows={d.tokens}
                columns={choice.visible}
                rowKey={(t) => `${t.chain}:${t.token}`}
                onRow={(t) => peek("token", t.chain, t.token)}
                serverSort={{
                  by: server.by,
                  dir: server.dir,
                  // A column is database-sorted only in the directions the
                  // endpoint has a key for; the other click is a no-op rather
                  // than a lie.
                  keys: Object.keys(ORDER_OF),
                  set: (by, dir) => {
                    const key = ORDER_OF[by]?.[dir] ?? ORDER_OF[by]?.desc ?? ORDER_OF[by]?.asc;
                    if (key) setOrder(key);
                  },
                }}
              />
            )}
        </Body>
      </section>
      {rows && <aside><TopMovers rows={rows} /></aside>}
      </div>
      {rows && (
        <section className="card uniform-overview">
          <div className="card-head"><h2 className="card-title">Market overview</h2></div>
          <dl>
            <div><dt>Listed tokens</dt><dd>{num(rows.length)} on this page</dd></div>
            <div><dt>Alerted in 24h</dt><dd><Metric value={sm?.active_24h} /></dd></div>
            <div><dt>Stored market readings</dt><dd>{num(rows.length - (unread ?? 0))} on this page</dd></div>
          </dl>
        </section>
      )}
    </div>
  );
}

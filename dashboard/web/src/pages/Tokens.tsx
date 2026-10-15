// Tokens: every contract the bot has alerted on, as market intelligence.
//
// Part 16. The page was an alert tally with a market column bolted on. It is
// now read top-down: four numbers for the chain in view, then the filters an
// operator actually narrows by (chain, watch state, activity),
// then the table -- whose headers order the WHOLE filtered set in the
// database, not the hundred rows on screen.
//
// Everything is a stored read. Opening this page calls no provider: market
// figures are the newest reading the bot already holds, and each one carries
// its age.

import { useEffect, useState } from "react";
import { useLive } from "../lib/refresh";
import ChainTabs from "../components/ChainTabs";
import Pager from "../components/Pager";
import { usePeek } from "../components/QuickView";
import { SavedViews } from "../components/Workspace";
import { DataTable, type Column } from "../components/DataTable";
import UrlSegmented from "../components/Segmented";
import {
  Badge, Body, Chain, DataState, Freshly, Metric, Panel, TokenLink,
  ago, num, pct, usd,
} from "../lib/ui";
import { HeadCount, PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";
import { ColumnChooser, useColumnChoice } from "../lib/columns";

interface T {
  chain: string; token: string; symbol: string | null; name: string | null;
  alerts: number; first_alert: number; last_alert: number; dormant: number;
  freshie: number; whale: number; peak_roi: number | null;
  drawdown: number | null; best_mcap: number | null; watching: boolean;
  /** Holders as stored on the token row; null when never read. */
  holder_count: number | null;
  /** LIVE / PARTIAL / STALE / NOT_MEASURED for the market reading. */
  market_freshness: string;
  /** The one market-state contract (services/market_state). */
  market_state?: MarketState;
  name_source?: string | null;
  /** From the newest stored market reading; null when none was ever taken. */
  mcap_usd: number | null; liquidity_usd: number | null;
  /** "fdv" when no market cap was reported and FDV stands in for it. */
  mcap_measure?: "mcap" | "fdv" | null;
  volume24h: number | null; market_ts: number | null;
  last_activity: number | null;
  best_signal?: number | null; wallet_count?: number | null;
}
interface Summary {
  total: number | null; active_24h: number | null;
  watching: number | null; alerts_24h: number | null;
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

const OPTIONAL = new Set(["wallets", "signal", "peak", "first"]);
const PAGE = 100;

/** A stored reading, or an honest "not measured" -- never a zero. */
export interface MarketState {
  state: "CURRENT" | "PARTIAL" | "STALE" | "UNAVAILABLE";
  age_s: number | null; source: string | null; missing: string[]; why: string;
}

const FIELD_NAME: Record<string, string> = {
  price_usd: "price", mcap_usd: "market cap", liquidity_usd: "liquidity",
};

/** One compact badge for a market reading: its state, with age, source and
 *  what is missing on hover. The same contract as the watch cards. */
export function MarketBadge({ m }: { m?: MarketState | null }) {
  if (!m) return <span className="muted small">no state</span>;
  const age = m.age_s == null ? "" : m.age_s < 90 ? `${m.age_s}s` : m.age_s < 5400
    ? `${Math.round(m.age_s / 60)}m` : `${Math.round(m.age_s / 3600)}h`;
  const tone = m.state === "CURRENT" ? "ok" : m.state === "UNAVAILABLE" ? "muted" : "warn";
  const label = m.state === "CURRENT" ? "LIVE" : m.state === "UNAVAILABLE" ? "NO DATA"
    : m.state === "STALE" ? `STALE · ${age}` : "PARTIAL";
  const title = [m.why || (m.state === "CURRENT" ? "current reading" : ""),
    m.source ? `source: ${m.source}` : "",
    age ? `age: ${age}` : "",
    m.missing.length ? `missing: ${m.missing.map((k) => FIELD_NAME[k] ?? k).join(", ")}` : ""]
    .filter(Boolean).join(" · ");
  return <Badge tone={tone} title={title}>{label}</Badge>;
}

/** A figure the row has no reading for at all is a quiet dash: the Data
 *  column already says NO DATA once for the row, and four uppercase "NOT
 *  MEASURED" pills beside it were a wall of grey as the page's main content
 *  (the qa-discovery audit, M9). A reading that exists but lacks THIS field
 *  still says so -- that is news about the reading. Unknown, never 0. */
export function Unread({ why }: { why: string }) {
  return <span className="muted unread" title={why} aria-label={why}>—</span>;
}

function Reading({ v, ts, fresh, none }: { v: number | null; ts: number | null; fresh?: string;
                                           none?: boolean }) {
  if (v == null && none) return <Unread why="No market reading for this token yet: not measured, not zero." />;
  if (v == null) return <DataState state="not_measured" />;
  return (
    <span title={ts ? `read ${ago(ts)} ago${fresh === "STALE" ? " — stale" : ""}` : undefined}
          className={fresh === "STALE" ? "stale-value" : undefined}>
      {usd(v)}
    </span>
  );
}

export default function Tokens() {
  const [, peek] = usePeek();
  // In the URL: a refresh, a copied link and Back reopen the same list.
  const [chain] = useUrlState<string>("chain", "");
  const [watch] = useUrlState<string>("watch", "");
  const [activity] = useUrlState<string>("activity", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const [order, setOrder] = useUrlState<string>("sort", "latest");
  const [minAlerts, setMinAlerts] = useUrlState<string>("min_alerts", "1");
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

  // No reading at all: the state the Data column names NO DATA (or none).
  const noReading = (t: T) => !t.market_state || t.market_state.state === "UNAVAILABLE";
  const columns: Column<T>[] = [
    { key: "token", label: "Token", orderKey: "token",
      cell: (t) => <TokenLink chain={t.chain} token={t.token} symbol={t.symbol} /> },
    { key: "name", label: "Name",
      cell: (t) => t.name
        ? <span className="dim" title={t.name_source ? `from ${t.name_source}` : undefined}>{t.name}</span>
        : <span className="muted small" title="No stored or cached reading has named this token.">not recorded</span> },
    { key: "data", label: "Data",
      hint: "The market reading's state: LIVE (current and complete), PARTIAL, STALE (last-known values, with age) or NO DATA. Watch status is a separate column.",
      cell: (t) => <MarketBadge m={t.market_state} /> },
    { key: "chain", label: "Chain", orderKey: "chain", cell: (t) => <Chain chain={t.chain} /> },
    { key: "mcap", label: "Current MC", align: "right",
      hint: "The newest stored reading; hover for its age. Not sortable in the database: it lives in the snapshot store, not on the alert rows.",
      sort: (t) => t.mcap_usd,
      cell: (t) => (
        <span>
          <Reading v={t.mcap_usd} ts={t.market_ts} fresh={t.market_freshness} none={noReading(t)} />
          {t.mcap_measure === "fdv" && (
            <span className="muted small"
                  title="No market cap was reported for this reading; this is fully diluted value."> FDV</span>
          )}
        </span>
      ) },
    { key: "liquidity", label: "Liquidity", align: "right", sort: (t) => t.liquidity_usd,
      cell: (t) => <Reading v={t.liquidity_usd} ts={t.market_ts} fresh={t.market_freshness} none={noReading(t)} /> },
    { key: "volume", label: "Volume 24h", align: "right", sort: (t) => t.volume24h,
      cell: (t) => <Reading v={t.volume24h} ts={t.market_ts} fresh={t.market_freshness} none={noReading(t)} /> },
    { key: "holders", label: "Holders", align: "right", orderKey: "holders",
      cell: (t) => t.holder_count != null ? num(t.holder_count)
        : <Unread why="Holders were never read for this token: not measured, not zero." /> },
    { key: "alerts", label: "Alerts", align: "right", orderKey: "alerts",
      cell: (t) => (
        <b title={`dormant ${t.dormant} · fresh ${t.freshie} · whale ${t.whale}`}>{num(t.alerts)}</b>
      ) },
    { key: "watch", label: "Watch",
      cell: (t) => t.watching ? <Badge tone="ok">watching</Badge> : <span className="muted">—</span> },
    { key: "last", label: "Last activity", orderKey: "last",
      cell: (t) => t.last_activity ? `${ago(t.last_activity)} ago` : "—" },
    // Optional: off until asked for.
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
  const choice = useColumnChoice("tokens-v2", columns,
                                 (c) => !OPTIONAL.has(c.key),
                                 (c) => c.key === "token");
  const server = toServer(order);

  // The tiles wait for the FIRST answer with a skeleton; after a failed
  // first read each says UNKNOWN (the block below says why), never 0.
  const waiting = live.data === null && !live.error;
  // A COUNT IS SAID ONCE (the brief's review, L4: "1 found", a Total tokens
  // tile of 1 and "1 row" on the panel). Unfiltered, the Total tokens tile
  // IS the list's count (both are counted on the chain shown), so the
  // header's "found" is drawn only when a filter narrows the list below
  // it; and the pager is drawn only when there is a page to turn to.
  const narrowed = !!(watch || activity || q.trim() || minAlerts !== "1");
  const total = live.data?.total ?? null;
  const paged = offset > 0 || total == null || total > PAGE;

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the purpose is the
          registry's (lib/nav.ts), the method one hover away. */}
      <PageHeader
        title="Tokens"
        note="Market figures are the newest reading the bot already holds for each token, dimmed when stale and each with its age. Opening this page asks no provider for anything."
        // ONE live pill, here: the table's panel drew a second copy of it.
        meta={<>
          <HeadCount n={narrowed ? total : null} label="found" />
          <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                   cause={live.cause} />
        </>}
        actions={<SavedViews page="tokens" />}
      />

      {/* EVERY LINK CARRIES THE CHAIN THE NUMBER WAS COUNTED ON. They did
          not, so clicking "Active · 24h" while SOLANA was selected opened
          an every-chain list with a bigger count than the tile -- the one
          thing a drill-down must never do.

          And "Watching" goes to the Watchboard, not to this list: this
          page is built FROM `alerts`, so a token being watched that has
          never alerted cannot appear in it at all. The tile counted live
          watches and linked somewhere structurally unable to show them. */}
      <SummaryRow label="Tokens at a glance">
        <SummaryTile label="Total tokens" loading={waiting} value={<Metric value={sm?.total} />}
                     basis={chain ? `alerted on ${chain}` : "alerted on every chain"} />
        <SummaryTile label="Active · 24h" loading={waiting}
                     href={`/admin/tokens?activity=active${chain ? `&chain=${chain}` : ""}`}
                     value={<Metric value={sm?.active_24h} />} basis="alerted in the last day" />
        <SummaryTile label="Watching" loading={waiting}
                     href={`/admin/live${chain ? `?chain=${chain}` : ""}`}
                     value={<Metric value={sm?.watching} />}
                     basis="live watches now · opens the Watchboard"
                     term="Live watches the bot is running now, whether or not the token ever alerted -- so this can count tokens the list below cannot show." />
        <SummaryTile label="Alerts · 24h" loading={waiting}
                     href={`/admin/alerts?range=24h${chain ? `&chain=${chain}` : ""}`}
                     value={<Metric value={sm?.alerts_24h} />} basis="fired on these tokens" />
      </SummaryRow>

      <div className="filters">
        <div className="filter-row">
          {/* §22: every supported chain, read from the backend registry. */}
          <ChainTabs />
          <input placeholder="Symbol or contract…" value={typed} aria-label="Search tokens"
                 onChange={(e) => setTyped(e.target.value)} style={{ minWidth: 220 }} />
          <span className="spacer" />
          <ColumnChooser choice={choice} />
        </div>
        <div className="filter-row">
          <UrlSegmented urlKey="watch" label="State"
                        options={[["", "All"], ["watching", "Watching"], ["unwatched", "Unwatched"]]} />
          <UrlSegmented urlKey="activity" label="Activity"
                        title="New: first alerted in the last 24h. Active: alerted in the last 24h. Alerted: every token here."
                        options={[["", "Alerted"], ["new", "New"], ["active", "Active"]]} />
          <span className="filter-group">
            <label>Min alerts</label>
            <select value={minAlerts} onChange={(e) => setMinAlerts(e.target.value)}>
              <option value="1">1+</option>
              <option value="2">2+</option>
              <option value="5">5+</option>
            </select>
          </span>
          <ClearFilters keys={FILTER_KEYS}
                        labels={{ min_alerts: "min alerts", q: "search", watch: "state" }} />
        </div>
      </div>

      <Panel
        title="Alerted contracts"
        // No pager before the first answer or after a failed one: with no
        // list it said "1–100 of more" and offered Next over the failure
        // block (seen forcing a 503, the 2026-10-14 UX brief's QA).
        actions={live.data && paged
          ? <Pager offset={offset} limit={PAGE}
                   total={live.data.total ?? null} onOffset={setOffset} />
          : undefined}
        // Where the figures come from is the page header's note (said once).
        note="Headers with ⇅ order every matching token in the database; MC, liquidity and volume order this page only. Hover a market figure for its age. A row opens a quick view."
      >
        <Body live={live} what="the token list" empty="No token matches these filters."
              checked={chain || watch || activity || q || minAlerts !== "1"
                ? "every alerted token, with the filters above"
                : "every token the bot has alerted on"}>
          {(d) => (
            <DataTable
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
      </Panel>
    </>
  );
}

import { useEffect, useState } from "react";
import { useLive } from "../lib/refresh";
import ChainTabs from "../components/ChainTabs";
import Pager from "../components/Pager";
import { usePeek } from "../components/QuickView";
import { SavedViews } from "../components/Workspace";
import {
  Badge, Body, Chain, DataState, Freshly, Panel, Table, TokenLink, ago, num, pct,
  usd,
} from "../lib/ui";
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
  /** LIVE / STALE / NOT_MEASURED for the market reading. */
  market_freshness: string;
  /** From the newest stored market reading; null when none was ever taken. */
  mcap_usd: number | null; liquidity_usd: number | null;
  /** "fdv" when no market cap was reported and FDV stands in for it. */
  mcap_measure?: "mcap" | "fdv" | null;
  volume24h: number | null; market_ts: number | null;
  last_activity: number | null;
}

const FILTER_KEYS = ["chain", "sort", "min_alerts", "q"] as const;
/** Part 9: the market view's columns, each of which can be hidden. The token
 *  itself is the row's identity and is never hidden. */
const MARKET_COLS = [
  { key: "token", label: "Token" }, { key: "name", label: "Name" },
  { key: "chain", label: "Chain" }, { key: "mcap", label: "MC" },
  { key: "liquidity", label: "Liquidity" }, { key: "volume", label: "Volume 24h" },
  { key: "holders", label: "Holders" }, { key: "alerts", label: "Alerts" },
  { key: "watch", label: "Watch" }, { key: "last", label: "Last activity" },
];
const ALL_ON = () => true;
const TOKEN_LOCKED = (c: { key: string }) => c.key === "token";
const VIEWS = ["market", "outcomes"] as const;

const PAGE = 100;

/** A stored reading, or an honest "not measured" -- never a zero. */
function Reading({ v, ts, fresh }: { v: number | null; ts: number | null; fresh?: string }) {
  if (v == null) return <DataState state="not_measured" />;
  return (
    <span title={ts ? `read ${ago(ts)} ago` : undefined}
          className={fresh === "STALE" ? "stale-value" : undefined}>
      {usd(v)}
    </span>
  );
}

export default function Tokens() {
  const [, peek] = usePeek();
  // In the URL: a refresh, a copied link and Back reopen the same list.
  const [chain] = useUrlState<string>("chain", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const [order, setOrder] = useUrlState<string>("sort", "latest");
  const [minAlerts, setMinAlerts] = useUrlState<string>("min_alerts", "1");
  const [q, setQ] = useUrlState<string>("q", "");
  const [view, setView] = useUrlState<(typeof VIEWS)[number]>("view", "market", VIEWS);
  const marketCols = useColumnChoice("tokens-market", MARKET_COLS, ALL_ON, TOKEN_LOCKED);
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
  if (q.trim()) p.set("q", q.trim());
  if (offset) p.set("offset", String(offset));
  const live = useLive<{ tokens: T[]; total: number | null }>(`/tokens?${p}`, {
    interval: 45,
    isEmpty: (d) => !(d as { tokens: T[] }).tokens?.length,
  });

  return (
    <>
      <div className="page-head">
        <h1>Tokens</h1>
        <span className="sub">every contract this bot has alerted on</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="filters">
        {/* §22: every supported chain, read from the scanner's own registry. */}
        <ChainTabs />
        <label>Sort</label>
        <select value={order} onChange={(e) => setOrder(e.target.value)}>
          <option value="latest">most recent alert</option>
          <option value="alerts">most alerts</option>
          <option value="peak">best peak ROI</option>
          <option value="drawdown">worst drawdown</option>
          <option value="first">first seen</option>
        </select>
        <label>Min alerts</label>
        <select value={minAlerts} onChange={(e) => setMinAlerts(e.target.value)}>
          <option value="1">1</option>
          <option value="2">2</option>
          <option value="5">5</option>
        </select>
        <input placeholder="symbol or contract" value={typed}
               onChange={(e) => setTyped(e.target.value)} />
        <ClearFilters keys={FILTER_KEYS} labels={{ min_alerts: "min alerts", q: "search" }} />
        <span className="spacer" />
        <label>View</label>
        <select value={view}
                onChange={(e) => setView(e.target.value as (typeof VIEWS)[number])}>
          <option value="market">market</option>
          <option value="outcomes">alert outcomes</option>
        </select>
        {view === "market" && <ColumnChooser choice={marketCols} />}
              <span className="spacer" />
        <SavedViews page="tokens" />
      </div>

      <Panel
        title="Alerted contracts"
        actions={<Pager offset={offset} limit={PAGE}
                        total={live.data?.total ?? null} onOffset={setOffset} />}
        note={view === "market"
          ? "Market figures are the newest reading the bot holds for each token (dimmed when stale); hover one for its age. Opening this page fetches nothing. A row opens a quick view."
          : "Peak and drawdown are extremes of what was SAMPLED at the six horizons, not continuous highs."}
      >
        <Body live={live} empty="No token matches these filters.">
          {(d) => (
            <Table
              head={view === "market"
                ? marketCols.visible.map((c) => c.label)
                : ["Token", "Chain", "", "Alerts", "Dormant", "Freshie",
                   "Whale", "First", "Last", "Peak ROI", "Drawdown"]}
              onRow={(i) => peek("token", d.tokens[i].chain, d.tokens[i].token)}
              rows={d.tokens.map((t) => view === "market"
                ? marketCols.visible.map((c) => ({
                    token: <TokenLink chain={t.chain} token={t.token} symbol={t.symbol} />,
                    name: t.name ? <span className="small">{t.name}</span>
                      : <span className="muted">—</span>,
                    chain: <Chain chain={t.chain} />,
                    mcap: <span>
                      <Reading v={t.mcap_usd} ts={t.market_ts} fresh={t.market_freshness} />
                      {t.mcap_measure === "fdv" && (
                        <span className="muted small"
                              title="No market cap was reported for this reading; this is fully diluted value."> FDV</span>
                      )}
                    </span>,
                    liquidity: <Reading v={t.liquidity_usd} ts={t.market_ts} fresh={t.market_freshness} />,
                    volume: <Reading v={t.volume24h} ts={t.market_ts} fresh={t.market_freshness} />,
                    holders: t.holder_count != null ? num(t.holder_count)
                      : <DataState state="not_measured" note="Holders were never read for this token." />,
                    alerts: <b>{num(t.alerts)}</b>,
                    watch: t.watching ? <Badge tone="ok">watching</Badge>
                      : <span className="muted">—</span>,
                    last: t.last_activity ? `${ago(t.last_activity)} ago` : "—",
                  } as Record<string, React.ReactNode>)[c.key])
                : [
                    <TokenLink chain={t.chain} token={t.token} symbol={t.symbol} />,
                    <Chain chain={t.chain} />,
                    t.watching ? <Badge tone="ok">live</Badge> : "",
                    <b>{num(t.alerts)}</b>,
                    num(t.dormant), num(t.freshie), num(t.whale),
                    `${ago(t.first_alert)} ago`,
                    `${ago(t.last_alert)} ago`,
                    t.peak_roi != null ? <span className="ok">{pct(t.peak_roi)}</span>
                      : <span className="muted">pending</span>,
                    t.drawdown != null ? <span className="bad">{pct(t.drawdown)}</span>
                      : <span className="muted">—</span>,
                  ])}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

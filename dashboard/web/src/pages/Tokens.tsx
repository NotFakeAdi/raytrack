import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useLive } from "../lib/refresh";
import { SavedViews } from "../components/Workspace";
import {
  Badge, Body, Chain, DataState, Freshly, Panel, Table, TokenLink, ago, num, pct,
  usd,
} from "../lib/ui";
import { useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";

interface T {
  chain: string; token: string; symbol: string | null; name: string | null;
  alerts: number; first_alert: number; last_alert: number; dormant: number;
  freshie: number; whale: number; peak_roi: number | null;
  drawdown: number | null; best_mcap: number | null; watching: boolean;
  /** From the newest stored market reading; null when none was ever taken. */
  mcap_usd: number | null; liquidity_usd: number | null;
  volume24h: number | null; market_ts: number | null;
  last_activity: number | null;
}

const FILTER_KEYS = ["chain", "sort", "min_alerts", "q"] as const;
const VIEWS = ["market", "outcomes"] as const;

/** A stored reading, or an honest "not measured" -- never a zero. */
function Reading({ v, ts }: { v: number | null; ts: number | null }) {
  if (v == null) return <DataState state="not_measured" />;
  return <span title={ts ? `read ${ago(ts)} ago` : undefined}>{usd(v)}</span>;
}

export default function Tokens() {
  const nav = useNavigate();
  // In the URL: a refresh, a copied link and Back reopen the same list.
  const [chain, setChain] = useUrlState<string>("chain", "");
  const [order, setOrder] = useUrlState<string>("sort", "latest");
  const [minAlerts, setMinAlerts] = useUrlState<string>("min_alerts", "1");
  const [q, setQ] = useUrlState<string>("q", "");
  const [view, setView] = useUrlState<(typeof VIEWS)[number]>("view", "market", VIEWS);
  // Typed into a local box and written to the URL once typing pauses. Written
  // per keystroke, every letter of a contract address was a new request.
  const [typed, setTyped] = useState(q);
  useEffect(() => setTyped(q), [q]);
  useEffect(() => {
    if (typed === q) return;
    const t = window.setTimeout(() => setQ(typed), 350);
    return () => window.clearTimeout(t);
  }, [typed, q, setQ]);

  const p = new URLSearchParams({ limit: "120", order_by: order,
                                  min_alerts: minAlerts });
  if (chain) p.set("chain", chain);
  if (q.trim()) p.set("q", q.trim());
  const vocab = useLive<{ chains: { key: string; name: string }[] }>(
    "/deployments/vocabulary", { interval: 600 });
  const live = useLive<{ tokens: T[] }>(`/tokens?${p}`, {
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
        <label>Chain</label>
        {/* §22: every supported chain, read from the scanner's own registry.
            Three of the five were hardcoded here, so BNB and Robinhood could
            not be filtered to at all -- and an operator reading an empty
            Solana-Base-Ethereum list had no way to tell "no BNB tokens" from
            "BNB is not offered". Missing is not zero. */}
        <select value={chain} onChange={(e) => setChain(e.target.value)}>
          <option value="">all</option>
          {(vocab.data?.chains ?? []).map((c) => (
            <option key={c.key} value={c.key}>{c.key}</option>
          ))}
        </select>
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
        <ClearFilters keys={FILTER_KEYS} />
        <span className="spacer" />
        <label>Columns</label>
        <select value={view}
                onChange={(e) => setView(e.target.value as (typeof VIEWS)[number])}>
          <option value="market">market</option>
          <option value="outcomes">alert outcomes</option>
        </select>
              <span className="spacer" />
        <SavedViews page="tokens" />
      </div>

      <Panel
        title="Alerted contracts"
        note={view === "market"
          ? "Market figures are the newest stored reading for each token; hover one for its age. Opening this page fetches nothing."
          : "Peak and drawdown are extremes of what was SAMPLED at the six horizons, not continuous highs."}
      >
        <Body live={live} empty="No token matches these filters.">
          {(d) => (
            <Table
              head={view === "market"
                ? ["Token", "Name", "Chain", "MC", "Liquidity", "Volume 24h",
                   "Alerts", "Watch", "Last activity"]
                : ["Token", "Chain", "", "Alerts", "Dormant", "Freshie",
                   "Whale", "First", "Last", "Peak ROI", "Drawdown"]}
              onRow={(i) =>
                nav(`/admin/tokens/${d.tokens[i].chain}/${d.tokens[i].token}`)}
              rows={d.tokens.map((t) => view === "market"
                ? [
                    <TokenLink chain={t.chain} token={t.token} symbol={t.symbol} />,
                    t.name ? <span className="small">{t.name}</span>
                      : <span className="muted">—</span>,
                    <Chain chain={t.chain} />,
                    <Reading v={t.mcap_usd} ts={t.market_ts} />,
                    <Reading v={t.liquidity_usd} ts={t.market_ts} />,
                    <Reading v={t.volume24h} ts={t.market_ts} />,
                    <b>{num(t.alerts)}</b>,
                    t.watching ? <Badge tone="ok">watching</Badge>
                      : <span className="muted">—</span>,
                    t.last_activity ? `${ago(t.last_activity)} ago` : "—",
                  ]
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

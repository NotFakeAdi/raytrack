import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, Table, TokenLink, ago, num, pct,
} from "../lib/ui";

interface T {
  chain: string; token: string; symbol: string | null; alerts: number;
  first_alert: number; last_alert: number; dormant: number; freshie: number;
  whale: number; peak_roi: number | null; drawdown: number | null;
  best_mcap: number | null; watching: boolean;
}

export default function Tokens() {
  const nav = useNavigate();
  const [chain, setChain] = useState("");
  const [order, setOrder] = useState("latest");
  const [minAlerts, setMinAlerts] = useState("1");
  const [q, setQ] = useState("");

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
        <input placeholder="symbol or contract" value={q}
               onChange={(e) => setQ(e.target.value)} />
      </div>

      <Panel
        title="Alerted contracts"
        note="Peak and drawdown are extremes of what was SAMPLED at the six horizons, not continuous highs."
      >
        <Body live={live} empty="No token matches these filters.">
          {(d) => (
            <Table
              head={["Token", "Chain", "", "Alerts", "Dormant", "Freshie",
                     "Whale", "First", "Last", "Peak ROI", "Drawdown"]}
              onRow={(i) =>
                nav(`/admin/tokens/${d.tokens[i].chain}/${d.tokens[i].token}`)}
              rows={d.tokens.map((t) => [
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

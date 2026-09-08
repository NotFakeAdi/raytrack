import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useLive } from "../lib/refresh";
import {
  Body, Chain, Freshly, Panel, Table, WalletLink, ago, num, usd,
} from "../lib/ui";

interface W {
  chain: string; address: string; worth_usd: number | null;
  worth_kind: string | null; tx_count: number | null; trade_count: number;
  quality: string | null; last_seen: number | null;
  scores: Record<string, { score: number | null; confidence: string }> | null;
}

function score(w: W, name: string) {
  const s = w.scores?.[name];
  if (!s || s.score == null) {
    // Null means "not enough evidence to judge", never "no". A dash so it
    // cannot be read as a low score.
    return <span className="muted" title="not enough evidence to judge">—</span>;
  }
  return <span className={s.score >= 70 ? "ok" : ""}>{s.score.toFixed(0)}</span>;
}

export default function Wallets() {
  const nav = useNavigate();
  const [chain, setChain] = useState("");
  const [order, setOrder] = useState("worth");
  const p = new URLSearchParams({ limit: "120", order_by: order });
  if (chain) p.set("chain", chain);
  const live = useLive<{ wallets: W[] }>(`/wallets?${p}`, {
    interval: 60,
    isEmpty: (d) => !(d as { wallets: W[] }).wallets?.length,
  });

  return (
    <>
      <div className="page-head">
        <h1>Wallets</h1>
        <span className="sub">what the bot knows about the buyers</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="filters">
        <label>Chain</label>
        <select value={chain} onChange={(e) => setChain(e.target.value)}>
          <option value="">all</option>
          <option value="solana">solana</option>
          <option value="base">base</option>
          <option value="ethereum">ethereum</option>
        </select>
        <label>Sort</label>
        <select value={order} onChange={(e) => setOrder(e.target.value)}>
          <option value="worth">worth</option>
          <option value="recent">most recent</option>
          <option value="trades">most trades</option>
        </select>
      </div>

      <Panel
        title="Wallet intelligence"
        note="A dash means there was not enough evidence to judge — not a score of zero."
      >
        <Body live={live} empty="No wallet recorded yet.">
          {(d) => (
            <Table
              head={["Wallet", "Chain", "Worth", "Basis", "Trades",
                     "Smart money", "Bot", "Trader", "Whale", "KOL-like",
                     "Data", "Seen"]}
              onRow={(i) =>
                nav(`/admin/wallets/${d.wallets[i].chain}/${d.wallets[i].address}`)}
              rows={d.wallets.map((w) => [
                <WalletLink chain={w.chain} address={w.address} />,
                <Chain chain={w.chain} />,
                usd(w.worth_usd),
                w.worth_kind ?? "—",
                num(w.trade_count),
                score(w, "smart_money"), score(w, "bot"), score(w, "trader"),
                score(w, "whale"), score(w, "kol_like"),
                w.quality ?? <span className="muted">no profile</span>,
                w.last_seen ? `${ago(w.last_seen)} ago` : "—",
              ])}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

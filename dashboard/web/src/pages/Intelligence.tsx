// Rankings, and an honest account of which ones cannot be produced yet.
//
// An empty "top smart money" reads as "no wallet is smart". The truth is
// usually "no wallet has enough graded history to score", and the API says
// which -- so the gaps are printed at the top rather than left as empty
// panels for a reader to misinterpret.

import { REFRESH, useLive } from "../lib/refresh";
import {
  Body, Chain, Freshly, Panel, Table, WalletLink, ago, num, usd,
} from "../lib/ui";

interface Scored {
  wallet: string; chain: string; score: number; computed_at: number;
  worth_usd: number | null; worth_kind: string | null; tx_count: number | null;
}
interface Intel {
  ok: boolean;
  smart_money: Scored[]; bots: Scored[]; kol_like: Scored[];
  traders: Scored[]; whales: Scored[];
  profitable: { chain: string; wallet: string; realised: number;
                tokens: number; buys: number; sells: number }[];
  active: { chain: string; wallet: string; trades: number;
            last_trade: number }[];
  clusters: { id: number; chain: string; kind: string; score: number | null;
              confidence: string; size: number; updated_at: number }[];
  relationships: { chain: string; wallet_a: string; wallet_b: string;
                   kind: string; score: number; confidence: string;
                   updated_at: number }[];
  repeat_signals: { chain: string; wallet: string; appearances: number;
                    tokens: number; last_seen: number }[];
  gaps: string[];
  note: string;
}

function ScoreTable({ rows, chain: _c }: { rows: Scored[]; chain?: string }) {
  return (
    <Table
      dense
      head={["Wallet", "Chain", "Score", "Worth", "Txs"]}
      rows={(rows ?? []).map((r) => [
        <WalletLink chain={r.chain} address={r.wallet} />,
        <Chain chain={r.chain} />,
        <b>{r.score.toFixed(0)}</b>,
        usd(r.worth_usd),
        num(r.tx_count),
      ])}
      empty="No wallet has enough graded history to score on this axis yet."
    />
  );
}

export default function Intelligence() {
  const live = useLive<Intel>("/intelligence?limit=15", { interval: REFRESH.slow });

  return (
    <>
      <div className="page-head">
        <h1>Intelligence</h1>
        <span className="sub">who the bot knows, and how well</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live}>
        {(d) => (
          <>
            {d.gaps?.length > 0 && (
              <div className="gap-note">
                Rankings below that cannot be produced yet, and why:
                <ul>{d.gaps.map((g) => <li key={g}>{g}</li>)}</ul>
              </div>
            )}

            <div className="grid two">
              <Panel title="Top smart money" note={d.note}>
                <ScoreTable rows={d.smart_money} />
              </Panel>
              <Panel title="Most profitable"
                     note="Realised only, over positions that could be priced.">
                <Table
                  dense
                  head={["Wallet", "Chain", "Realised", "Tokens", "Sells"]}
                  rows={(d.profitable ?? []).map((r) => [
                    <WalletLink chain={r.chain} address={r.wallet} />,
                    <Chain chain={r.chain} />,
                    <span className={r.realised >= 0 ? "ok" : "bad"}>
                      {usd(r.realised)}
                    </span>,
                    num(r.tokens), num(r.sells),
                  ])}
                  empty="No wallet has a closed, priced position yet."
                />
              </Panel>
            </div>

            <div className="grid two">
              <Panel title="Most active">
                <Table
                  dense
                  head={["Wallet", "Chain", "Trades", "Last"]}
                  rows={(d.active ?? []).map((r) => [
                    <WalletLink chain={r.chain} address={r.wallet} />,
                    <Chain chain={r.chain} />,
                    num(r.trades),
                    `${ago(r.last_trade)} ago`,
                  ])}
                  empty="No trades recorded yet."
                />
              </Panel>
              <Panel title="Repeat signal wallets"
                     note="Wallets that have appeared on more than one alert.">
                <Table
                  dense
                  head={["Wallet", "Chain", "Alerts", "Tokens", "Last"]}
                  rows={(d.repeat_signals ?? []).map((r) => [
                    <WalletLink chain={r.chain} address={r.wallet} />,
                    <Chain chain={r.chain} />,
                    <b>{num(r.appearances)}</b>,
                    num(r.tokens),
                    `${ago(r.last_seen)} ago`,
                  ])}
                  empty="No wallet has appeared on two alerts yet."
                />
              </Panel>
            </div>

            <div className="grid three">
              <Panel title="Likely automated"
                     note="A high bot score is not a bad wallet — it is a wallet whose buy says less about anyone's conviction.">
                <ScoreTable rows={d.bots} />
              </Panel>
              <Panel title="KOL-like"
                     note="Behaviour, never identity. This never names a person.">
                <ScoreTable rows={d.kol_like} />
              </Panel>
              <Panel title="Whales" note="Size, not skill.">
                <ScoreTable rows={d.whales} />
              </Panel>
            </div>

            <div className="grid two">
              <Panel title="Newest relationships"
                     note="possible / likely / strong. Common ownership is never claimed.">
                <Table
                  dense
                  head={["A", "B", "Why", "Strength", "Confidence"]}
                  rows={(d.relationships ?? []).map((r) => [
                    <WalletLink chain={r.chain} address={r.wallet_a} />,
                    <WalletLink chain={r.chain} address={r.wallet_b} />,
                    r.kind.replace(/_/g, " "),
                    r.score.toFixed(2),
                    r.confidence,
                  ])}
                  empty="No relationships derived yet."
                />
              </Panel>
              <Panel title="Clusters">
                <Table
                  dense
                  head={["Chain", "Kind", "Size", "Confidence", "Updated"]}
                  rows={(d.clusters ?? []).map((c) => [
                    <Chain chain={c.chain} />,
                    c.kind, num(c.size), c.confidence,
                    `${ago(c.updated_at)} ago`,
                  ])}
                  empty="No clusters derived yet."
                />
              </Panel>
            </div>
          </>
        )}
      </Body>
    </>
  );
}

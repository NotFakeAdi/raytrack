// One wallet: who it is, how it performs, what it trades, and who it is near.

import { Link, useParams } from "react-router-dom";
import { LineChart, Meter } from "../lib/charts";
import { useLive } from "../lib/refresh";
import {
  Action,
  Badge,
  Body,
  Chain,
  Copy,
  Panel,
  Signal,
  Stat,
  Table,
  TokenLink,
  WalletLink,
  ago,
  explorer,
  num,
  pct,
  short,
  stamp,
  usd,
} from "../lib/ui";

interface Detail {
  ok: boolean; chain: string; wallet: string; reason?: string;
  stored: { worth_usd: number | null; worth_kind: string | null;
            tx_count: number | null; tx_count_exact: number | null;
            first_tx_ts: number | null; last_tx_ts: number | null;
            position_count: number | null; funder: string | null } | null;
  profile: {
    scores: Record<string, { score: number | null; confidence: string;
                             reason?: string }>;
    trading: { trade_count: number; graded_positions: number;
               win_rate: number | null; median_hold_seconds: number | null };
    pnl: { realised_usd: number | null; unrealised_usd: number | null;
           roi_pct: number | null; priced_positions: number;
           positions: number };
    activity: { last_seen: number | null; source: string };
    data_quality: { level: string; gaps?: string[] };
    entry: { early_rate: number | null; samples: number; basis?: string };
  } | null;
  profile_state: string;
  trades: { tx_hash: string; token: string; symbol: string | null;
            side: string; qty: number | null; usd: number | null;
            price_usd: number | null; ts: number }[];
  positions: { token: string; symbol: string | null; qty: number;
               cost_usd: number; realised_usd: number; buys: number;
               sells: number; opened_ts: number | null;
               updated_ts: number | null }[];
  alerts: { id: number; token: string; symbol: string | null;
            alert_type: string; triggered_at: number; labels: string[];
            buy_usd: number | null }[];
  funding: { in: { src: string; usd: number | null; ts: number | null;
                   is_exchange: number }[];
             out: { dst: string; usd: number | null; ts: number | null }[] };
  relationships: { other: string; kind: string; score: number;
                   confidence: string }[];
  labels: { label: string; source: string; confidence: number | null }[];
  pnl_series: { ts: number; cum_usd: number }[];
  activity: { ts: number; kind: string; detail: string; usd?: number | null;
              alert_id?: number }[];
  note: string;
}

const SHOWN = ["smart_money", "trader", "bot", "whale", "kol_like", "sniper",
               "machine", "arbitrage", "investor", "market_maker"];

export default function WalletDetail() {
  const { chain, address } = useParams();
  const live = useLive<Detail>(`/wallets/${chain}/${address}`, { interval: 60 });
  const hist = useLive<{ signals: { id: number; symbol: string | null;
                                    token: string; alert_type: string;
                                    triggered_at: number;
                                    signal_score: number | null;
                                    peak_roi_pct: number | null }[] }>(
    `/signals/recent?chain=${chain}&wallet=${address}&limit=5`,
    { interval: 120 });

  return (
    <Body live={live}>
      {(d) => {
        if (!d.ok) return <p className="error">{d.reason ?? "Not found."}</p>;
        const p = d.profile;
        const t = p?.trading;
        return (
          <>
            <div className="detail-head">
              <div>
                <Link className="back" to="/admin/wallets">← wallets</Link>
                <h1 className="mono">{short(d.wallet, 10, 8)}</h1>
                <div className="addr">
                  <Chain chain={d.chain} />
                  <code>{d.wallet}</code>
                  <Copy value={d.wallet} />
                  {(d.labels ?? []).map((l) => (
                    <Badge key={l.label + l.source} tone="info"
                           title={`asserted by ${l.source}`}>{l.label}</Badge>
                  ))}
                </div>
              </div>
              <div className="detail-actions">
                {explorer(d.chain, "addr", d.wallet) && (
                  <a href={explorer(d.chain, "addr", d.wallet)!} target="_blank"
                     rel="noreferrer"><button>Explorer</button></a>
                )}
                <Action label="Recompute profile"
                        path="/jobs/refresh-profile"
                        body={{ chain: d.chain, wallet: d.wallet }}
                        onDone={live.reload} />
              </div>
            </div>

            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Worth" big value={usd(d.stored?.worth_usd ?? null)}
                    hint={d.stored?.worth_kind ?? "unknown"} />
              <Stat label="Realised PnL" big
                    value={usd(p?.pnl?.realised_usd ?? null)}
                    tone={(p?.pnl?.realised_usd ?? 0) >= 0 ? "ok" : "bad"}
                    hint={p?.pnl ? `over ${p.pnl.priced_positions} of ${p.pnl.positions} positions` : undefined} />
              <Stat label="Win rate"
                    value={t?.win_rate != null ? `${t.win_rate.toFixed(0)}%` : "—"}
                    hint={t ? `${num(t.graded_positions)} closed` : "not enough closed positions"} />
              <Stat label="Trades" value={num(t?.trade_count)} />
              <Stat label="Transactions" value={num(d.stored?.tx_count)}
                    hint={d.stored?.tx_count_exact ? "exact" : "at least"} />
              <Stat label="First seen"
                    value={d.stored?.first_tx_ts ? `${ago(d.stored.first_tx_ts)} ago` : "—"} />
              <Stat label="Last active"
                    value={p?.activity?.last_seen ? `${ago(p.activity.last_seen)} ago` : "—"} />
              <Stat label="Data quality" value={p?.data_quality?.level ?? "—"} />
            </div>

            {p?.data_quality?.gaps?.length ? (
              <div className="gap-note">
                What could not be computed for this wallet:
                <ul>{p.data_quality.gaps.map((g) => <li key={g}>{g}</li>)}</ul>
              </div>
            ) : null}

            <div className="grid side">
              <Panel title="Behaviour scores"
                     note="A dash means there was not enough evidence to judge — never a score of zero.">
                {p?.scores ? SHOWN.map((k) => (
                  <Meter key={k} label={k.replace(/_/g, " ")}
                         value={p.scores[k]?.score ?? null}
                         hint={p.scores[k]?.confidence} />
                )) : (
                  <p className="empty">
                    No profile yet ({d.profile_state}). Scores appear once the
                    wallet has enough recorded history to judge.
                  </p>
                )}
              </Panel>

              <div>
                <Panel title="Realised PnL over time"
                       note="Unpriced trades are skipped, never counted as zero.">
                  <LineChart
                    points={(d.pnl_series ?? []).map((s) => ({ x: s.ts, y: s.cum_usd }))}
                    format={(v) => usd(v)}
                    zeroLine
                    note="No priced trades recorded for this wallet yet."
                  />
                </Panel>
                <Panel title="Last 5 signals"
                       note="Score when called, result after.">
                  <Body live={hist} empty="This wallet has not appeared on an alert.">
                    {(h) => (
                      <Table
                        dense
                        head={["When", "Token", "Type", "Score", "Peak"]}
                        rows={(h.signals ?? []).map((s) => [
                          <Link to={`/admin/alerts/${s.id}`}>{ago(s.triggered_at)} ago</Link>,
                          <TokenLink chain={d.chain} token={s.token} symbol={s.symbol} />,
                          <Signal kind={s.alert_type} />,
                          s.signal_score != null ? s.signal_score.toFixed(0)
                            : <span className="muted">—</span>,
                          s.peak_roi_pct != null ? pct(s.peak_roi_pct)
                            : <span className="muted">pending</span>,
                        ])}
                      />
                    )}
                  </Body>
                </Panel>
              </div>
            </div>

            <div className="grid two">
              <Panel title="Open and closed positions">
                <Table
                  dense
                  head={["Token", "Qty", "Cost", "Realised", "Buys", "Sells", "Updated"]}
                  rows={(d.positions ?? []).map((q) => [
                    <TokenLink chain={d.chain} token={q.token} symbol={q.symbol} />,
                    num(q.qty, 0),
                    usd(q.cost_usd),
                    <span className={q.realised_usd >= 0 ? "ok" : "bad"}>
                      {usd(q.realised_usd)}
                    </span>,
                    num(q.buys), num(q.sells),
                    q.updated_ts ? `${ago(q.updated_ts)} ago` : "—",
                  ])}
                  empty="No positions derived for this wallet."
                />
              </Panel>

              <Panel title="Recent trades">
                <Table
                  dense
                  head={["When", "Token", "Side", "USD", "Price"]}
                  rows={(d.trades ?? []).map((tr) => [
                    `${ago(tr.ts)} ago`,
                    <TokenLink chain={d.chain} token={tr.token} symbol={tr.symbol} />,
                    <span className={tr.side === "buy" ? "ok" : "bad"}>{tr.side}</span>,
                    usd(tr.usd),
                    tr.price_usd != null ? `$${tr.price_usd.toPrecision(3)}` : "—",
                  ])}
                  empty="No trades recorded."
                />
              </Panel>
            </div>

            <div className="grid two">
              <Panel title="Funding"
                     note="A shared exchange funder is not evidence of anything — exchanges fund millions of wallets.">
                <Table
                  dense
                  head={["Direction", "Counterparty", "USD", "When"]}
                  rows={[
                    ...(d.funding?.in ?? []).map((f) => [
                      <Badge tone="info">in</Badge>,
                      <span>
                        <WalletLink chain={d.chain} address={f.src} />
                        {f.is_exchange ? <Badge tone="muted">exchange</Badge> : null}
                      </span>,
                      usd(f.usd),
                      f.ts ? `${ago(f.ts)} ago` : "—",
                    ]),
                    ...(d.funding?.out ?? []).map((f) => [
                      <Badge tone="muted">out</Badge>,
                      <WalletLink chain={d.chain} address={f.dst} />,
                      usd(f.usd),
                      f.ts ? `${ago(f.ts)} ago` : "—",
                    ]),
                  ]}
                  empty="No funding edges recorded for this wallet."
                />
              </Panel>

              <Panel title="Related wallets" note={d.note}>
                <Table
                  dense
                  head={["Wallet", "Why", "Strength", "Confidence"]}
                  rows={(d.relationships ?? []).map((r) => [
                    <WalletLink chain={d.chain} address={r.other} />,
                    r.kind.replace(/_/g, " "),
                    r.score.toFixed(2),
                    <Badge tone={r.confidence === "strong" ? "warn" : "muted"}>
                      {r.confidence}
                    </Badge>,
                  ])}
                  empty="No relationships recorded. Common ownership is never claimed."
                />
              </Panel>
            </div>

            <Panel title="Activity timeline">
              <ul className="timeline">
                {(d.activity ?? []).map((e, i) => (
                  <li key={i} className={e.kind}>
                    <span className="t-when">{stamp(e.ts)}</span>
                    <span>{e.kind.replace(/_/g, " ")}</span>
                    <span className="muted">{e.detail}</span>
                    {e.usd != null && <span>{usd(e.usd)}</span>}
                    {e.alert_id && (
                      <Link to={`/admin/alerts/${e.alert_id}`}>open alert</Link>
                    )}
                  </li>
                ))}
                {!(d.activity ?? []).length && (
                  <li className="empty">Nothing recorded for this wallet yet.</li>
                )}
              </ul>
            </Panel>
          </>
        );
      }}
    </Body>
  );
}

// One token: what it is, why RayTrack watched it, what fired, and what came of it.

import { Link, useParams } from "react-router-dom";
import { LineChart } from "../lib/charts";
import { useLive } from "../lib/refresh";
import {
  Action,
  Badge,
  Body,
  Chain,
  Copy,
  Countdown,
  Field,
  Missing,
  Panel,
  Sample,
  Signal,
  Stat,
  Table,
  WalletLink,
  ago,
  explorer,
  num,
  pct,
  short,
  stamp,
  usd,
} from "../lib/ui";

const HORIZONS = ["5m", "15m", "30m", "1h", "6h", "24h"];

interface Detail {
  ok: boolean; chain: string; token: string; reason?: string;
  identity: { symbol: string | null; name: string | null;
              holder_count: number | null; first_seen: number | null;
              last_seen: number | null; known: boolean };
  contract: { verified: boolean | null; proxy: boolean | null;
              deployer: string | null } | null;
  watch: { symbol: string | null; until: number; rooms: number | null;
           alerts: number; mcap_at_watch: number | null;
           missing_signals: string[]; chats: number[] | null } | null;
  watch_reason: string | null;
  alerts: { id: number; alert_type: string; triggered_at: number;
            trigger_mcap: number | null; wallets_involved: number;
            dormant_count: number; freshie_count: number; whale_count: number;
            peak_roi_pct: number | null; max_drawdown_pct: number | null;
            performance: Record<string, number | null>;
            intel: { signal_score: number | null; buy_significance: number | null;
                     signal_band: string | null } | null }[];
  alert_count: number;
  signal_quality: Record<string, Record<string, {
    samples: number; meaningful: boolean; median_roi?: number;
    positive_rate?: number; x2_rate?: number; x5_rate?: number;
    x10_rate?: number }>>;
  wallets: { wallet: string; labels: string[]; buy_usd: number | null;
             worth_usd: number | null; alert_type: string;
             triggered_at: number; alert_id: number }[];
  trades: { tx_hash: string; wallet: string; side: string; usd: number | null;
            price_usd: number | null; ts: number }[];
  snapshots: { ts: number; price_usd: number | null; mcap_usd: number | null;
               liquidity_usd: number | null }[];
  missing_signals: string[];
  note: string;
}

export default function TokenDetail() {
  const { chain, token } = useParams();
  const live = useLive<Detail>(`/tokens/${chain}/${token}`, { interval: 30 });
  const hist = useLive<{ signals: { id: number; symbol: string | null;
                                    alert_type: string; triggered_at: number;
                                    signal_score: number | null;
                                    peak_roi_pct: number | null }[] }>(
    `/signals/recent?chain=${chain}&token=${token}&limit=5`, { interval: 120 });

  return (
    <Body live={live}>
      {(d) => {
        if (!d.ok) return <p className="error">{d.reason ?? "Not found."}</p>;
        const latest = d.snapshots?.[d.snapshots.length - 1];
        return (
          <>
            <div className="detail-head">
              <div>
                <Link className="back" to="/admin/tokens">← tokens</Link>
                <h1>{d.identity.symbol ?? short(d.token, 8, 6)}</h1>
                <div className="addr">
                  <Chain chain={d.chain} />
                  {d.identity.name && <span>{d.identity.name}</span>}
                  <code>{d.token}</code>
                  <Copy value={d.token} />
                </div>
              </div>
              <div className="detail-actions">
                {d.watch ? (
                  <>
                    <Badge tone="ok">watching</Badge>
                    <Countdown until={d.watch.until} />
                    <Action
                      label="Stop watch"
                      danger
                      path="/watches/stop"
                      body={{ mint: d.token, scope: "all", confirm: true }}
                      confirm={`This ends the watch in ${d.watch.rooms ?? "all"} room(s), including rooms you are not in.`}
                      onDone={live.reload}
                    />
                  </>
                ) : (
                  <Badge tone="muted">{d.watch_reason ?? "not watched"}</Badge>
                )}
                {explorer(d.chain, "token", d.token) && (
                  <a href={explorer(d.chain, "token", d.token)!}
                     target="_blank" rel="noreferrer"><button>Explorer</button></a>
                )}
              </div>
            </div>

            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Alerts" value={num(d.alert_count)} big />
              <Stat label="Market cap" value={usd(latest?.mcap_usd ?? null)}
                    hint={d.watch?.mcap_at_watch
                      ? `${usd(d.watch.mcap_at_watch)} at watch` : undefined} />
              <Stat label="Liquidity" value={usd(latest?.liquidity_usd ?? null)} />
              <Stat label="Holders" value={num(d.identity.holder_count)} />
              <Stat label="First seen"
                    value={d.identity.first_seen ? `${ago(d.identity.first_seen)} ago` : "—"} />
              <Stat label="Wallets seen" value={num(d.wallets?.length)} />
            </div>

            {d.missing_signals?.length > 0 && (
              <div className="gap-note">
                On {d.chain} this bot cannot look for:{" "}
                {d.missing_signals.join(", ")}. Their absence below is a
                question nobody asked, not an answer.
              </div>
            )}

            <div className="grid side">
              <Panel title="Market cap since we started sampling"
                     note={d.note}>
                <LineChart
                  points={(d.snapshots ?? []).map((s) => ({
                    x: s.ts, y: s.mcap_usd,
                  }))}
                  format={(v) => usd(v)}
                  note="No market snapshots stored for this token yet. They are written as alert horizons are measured."
                />
              </Panel>

              <Panel title="Last 5 signals"
                     note="Score when called, result after.">
                <Body live={hist} empty="No signals recorded.">
                  {(h) => (
                    <Table
                      dense
                      head={["When", "Type", "Score", "Peak"]}
                      rows={(h.signals ?? []).map((s) => [
                        <Link to={`/admin/alerts/${s.id}`}>{ago(s.triggered_at)} ago</Link>,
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

            <Panel title="Alert timeline"
                   note="Every alert on this contract, newest first. Click one for its full reasoning.">
              <Table
                head={["When", "Type", "Signal", "Buy sig", "D/F/W", "Entry mc",
                       ...HORIZONS, "Peak"]}
                onRow={(i) => {
                  window.location.href = `/admin/alerts/${d.alerts[i].id}`;
                }}
                rows={(d.alerts ?? []).map((a) => [
                  stamp(a.triggered_at),
                  <Signal kind={a.alert_type} />,
                  a.intel?.signal_score != null
                    ? <b>{a.intel.signal_score.toFixed(0)}</b>
                    : <span className="muted">—</span>,
                  a.intel?.buy_significance != null
                    ? a.intel.buy_significance.toFixed(0)
                    : <span className="muted">—</span>,
                  `${a.dormant_count}/${a.freshie_count}/${a.whale_count}`,
                  usd(a.trigger_mcap),
                  ...HORIZONS.map((h) => {
                    const v = a.performance?.[h];
                    return v == null ? <span className="muted">—</span>
                      : <span className={v >= 0 ? "ok" : "bad"}>{pct(v)}</span>;
                  }),
                  a.peak_roi_pct != null ? pct(a.peak_roi_pct)
                    : <span className="muted">pending</span>,
                ])}
                empty="No alert has fired on this token."
              />
            </Panel>

            <Panel title="Signal quality on this token"
                   note="Rates over MEASURED alerts only. A horizon nobody could read is excluded, not counted as flat.">
              <Table
                head={["Signal", "Horizon", "Sample", "Median", "Positive", "2x", "5x", "10x"]}
                rows={Object.entries(d.signal_quality ?? {}).flatMap(([kind, hz]) =>
                  Object.entries(hz).map(([h, r]) => [
                    <Signal kind={kind} />,
                    h,
                    <Sample n={r.samples} meaningful={r.meaningful} />,
                    r.median_roi != null ? pct(r.median_roi) : "—",
                    r.positive_rate != null ? `${r.positive_rate.toFixed(0)}%` : "—",
                    r.x2_rate != null ? `${r.x2_rate.toFixed(0)}%` : "—",
                    r.x5_rate != null ? `${r.x5_rate.toFixed(0)}%` : "—",
                    r.x10_rate != null ? `${r.x10_rate.toFixed(0)}%` : "—",
                  ]),
                )}
                empty="No alert on this token has been measured at any horizon yet."
              />
            </Panel>

            <div className="grid two">
              <Panel title="Wallets that triggered alerts here">
                <Table
                  dense
                  head={["Wallet", "Signal", "Bought", "Worth", "When"]}
                  rows={(d.wallets ?? []).slice(0, 25).map((w) => [
                    <WalletLink chain={d.chain} address={w.wallet} />,
                    <Signal kind={w.alert_type} />,
                    usd(w.buy_usd),
                    usd(w.worth_usd),
                    `${ago(w.triggered_at)} ago`,
                  ])}
                  empty="No wallet has been recorded on an alert for this token."
                />
              </Panel>

              <Panel title="Recent trades"
                     note="What the watcher actually recorded — not a full chain history.">
                <Table
                  dense
                  head={["When", "Wallet", "Side", "USD"]}
                  rows={(d.trades ?? []).map((t) => [
                    `${ago(t.ts)} ago`,
                    <WalletLink chain={d.chain} address={t.wallet} />,
                    <span className={t.side === "buy" ? "ok" : "bad"}>{t.side}</span>,
                    usd(t.usd),
                  ])}
                  empty="No trades recorded for this token."
                />
              </Panel>
            </div>

            {d.contract && (
              <Panel title="Contract">
                <Field label="Source verified"
                       value={d.contract.verified == null ? "not read"
                         : d.contract.verified ? "yes" : "no"} />
                <Field label="Proxy"
                       value={d.contract.proxy == null ? "not read"
                         : d.contract.proxy ? "yes" : "no"} />
                <Field label="Deployer" value={d.contract.deployer
                  ? short(d.contract.deployer, 8, 6) : "—"} />
              </Panel>
            )}

            {d.watch && <Missing signals={d.watch.missing_signals} />}
          </>
        );
      }}
    </Body>
  );
}

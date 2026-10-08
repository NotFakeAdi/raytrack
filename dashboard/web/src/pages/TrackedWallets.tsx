// TRACKED WALLET PERFORMANCE (owner section 43).
//
// Every wallet the owner tracks, with what it holds and how it is doing:
// nickname, wallet, chain, the room its alerts go to, current positions and
// their performance, recent buys and sells with the position before and
// after, DCA adds, realised and unrealised P&L, holding time and last
// activity. One read (`/tracked-wallets`, the ONE ledger batched once per
// chain, cached 45s on the server) on ONE clock at the `active` tier, so the
// page follows a streamed wallet within half a minute of the trade.
//
// A blank is a figure RayTrack cannot establish -- a wallet with no recorded
// trades has no P&L, not a P&L of $0 -- and every row says how much of the
// wallet's history it is looking at (streamed since tracking began, or
// saved-only for EVM).

import { useState } from "react";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { ExportMenu } from "../components/WalletActions";
import { Segmented } from "../components/Segmented";
import { TrackButton, TrackWalletModal } from "../components/TrackWalletModal";
import type { TrackedPerformance, TrackedRow } from "../lib/tracked";
import {
  Badge, Body, Chain, Panel, Stat, StaleNote, Table, TokenLink,
  WalletLink, ago, num, pct, short, stamp, usd,
} from "../lib/ui";

const WHO: [string, string][] = [["mine", "My tracked"], ["all", "Every streamed"]];
const CHAINS: [string, string][] = [["all", "All"], ["solana", "Solana"], ["evm", "EVM"]];

/** A holding time in words: 3d 4h, 5h 12m, 40m. */
function held(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const m = Math.floor(seconds / 60);
  const h = Math.floor(m / 60);
  const d = Math.floor(h / 24);
  if (d >= 1) return `${d}d ${h % 24}h`;
  if (h >= 1) return `${h}h ${m % 60}m`;
  return `${Math.max(0, m)}m`;
}

function Money({ v }: { v: number | null | undefined }) {
  if (v === null || v === undefined) return <span className="muted">—</span>;
  return <span className={v > 0 ? "ok" : v < 0 ? "bad" : ""}>{usd(v)}</span>;
}

function qty(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  if (a >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return num(v, a < 10 ? 2 : 0);
}

function WalletCard({ r, onChanged }: { r: TrackedRow; onChanged: () => void }) {
  const t = r.totals;
  const lists = r.lists ?? [];
  return (
    <details className="tw-card">
      <summary>
        <span className="tw-card-who">
          {/* The canonical nickname rides on WalletLink (section 38), with
              its pencil; printing it here as well showed every name twice.
              A name that is only in the owner's own list -- never made the
              nickname -- is shown beside it as what it is. */}
          <WalletLink chain={r.chain === "evm" ? "ethereum" : r.chain}
                      address={r.address} from="tracked" />
          {r.nickname_source === "your list" && r.nickname && (
            <em className="muted small" title="the name in your own list">
              tracked as {r.nickname}
            </em>
          )}
          {" "}<Chain chain={r.chain === "evm" ? null : r.chain} />
          {r.family !== "solana" && <Badge tone="muted" title={r.coverage.note}>saved · not streamed</Badge>}
          {r.family === "solana" && (r.tracking
            ? <Badge tone="ok" title={r.coverage.note}>streamed</Badge>
            : <Badge tone="warn" title={r.coverage.note}>tracking off</Badge>)}
          {lists.map((l) => (
            <Badge key={l.room} tone={l.alerts ? "info" : "muted"}
                   title={l.alerts
                     ? `alerts on in ${l.room_label}: ${(l.alerts_on ?? ["buys (legacy list)"]).join(", ")}`
                     : `in ${l.room_label}, alerts off`}>
              {l.room_label}{l.alerts ? " · alerts" : ""}
            </Badge>
          ))}
          {r.tracked_by_others > 0 && (
            <Badge tone="muted" title="Other people's lists: counted, never named">
              +{r.tracked_by_others} other list{r.tracked_by_others === 1 ? "" : "s"}
            </Badge>
          )}
        </span>
        <span className="tw-card-figs">
          <span title="realised P&L, from RayTrack's ledger">
            <em className="muted small">realised </em><Money v={t?.realised_usd} />
          </span>
          <span title="unrealised P&L on the priced share of open positions">
            <em className="muted small">unrealised </em><Money v={t?.unrealised_usd} />
          </span>
          <span title="open positions it holds, valued at the newest stored price">
            <em className="muted small">holds </em>{usd(t?.value_usd ?? null)}
            <em className="muted small"> in {num(t?.open_positions ?? null)}</em>
          </span>
          <span title={r.last_activity_ts ? stamp(r.last_activity_ts) : "no recorded trade"}>
            <em className="muted small">last </em>
            {r.last_activity_ts ? `${ago(r.last_activity_ts)} ago` : "—"}
          </span>
        </span>
      </summary>

      <div className="tw-card-body">
        {r.read_error && <p className="error">Could not read its ledger: {r.read_error}.</p>}
        {r.no_trades && (
          <p className="muted small">RayTrack holds no recorded trade for this wallet yet.</p>
        )}
        <p className="coverage">{r.coverage.note}
          {r.coverage.observed_from ? ` Tracked since ${stamp(r.coverage.observed_from)}.` : ""}
          {r.truncated ? " Its trade history is longer than one read; the newest trades are cut." : ""}
        </p>

        <div className="stats tight">
          <Stat label="Total P&L" value={<Money v={t?.total_pnl_usd} />} />
          <Stat label="Cost basis (open)" value={usd(t?.cost_basis_usd ?? null)} />
          <Stat label="Buys · sells 7d"
                value={`${num(r.buys_7d)} · ${num(r.sells_7d)}`} />
          <Stat label="DCA adds 7d" value={num(r.dca_adds_7d)}
                hint={r.dca_tokens.length
                  ? r.dca_tokens.map((d) => `${d.symbol ?? short(d.token, 4, 4)} ×${d.adds}`).join(", ")
                  : undefined} />
          <Stat label="Closed positions" value={num(t?.closed_positions ?? null)} />
          <Stat label="Win rate (closed)" value={t?.win_rate_pct == null ? "—" : `${num(t.win_rate_pct, 1)}%`}
                hint={t?.graded_closed
                  ? `${num(t.won_closed)} of ${num(t.graded_closed)} with a known result`
                  : "no closed position with a known result yet"} />
          {t?.positions_without_cost ? (
            <Stat label="Sold, cost unknown" value={num(t.positions_without_cost)}
                  hint="proceeds are real; the profit on them is unknown" tone="warn" />
          ) : null}
        </div>

        <h4>Current positions</h4>
        <Table
          dense
          empty="No open position on record."
          head={["Token", "Holding", "Cost", "Value", "Unrealised", "ROI", "Held for", "Buys (DCA)"]}
          rows={r.positions.map((p) => [
            <TokenLink key="t" chain={r.chain === "evm" ? "ethereum" : r.chain}
                       token={p.token} symbol={p.symbol} />,
            qty(p.qty),
            usd(p.cost_basis_usd),
            p.value_usd === null
              ? <span className="muted" title={`price ${p.price_state ?? "not measured"}`}>unpriced</span>
              : usd(p.value_usd),
            <Money key="u" v={p.unrealised_usd} />,
            pct(p.roi_pct),
            held(p.hold_seconds),
            <span key="b" title={p.last_buy_ts ? `last buy ${stamp(p.last_buy_ts)}` : undefined}>
              {num(p.buys)}{p.sells ? <em className="muted small"> · {num(p.sells)} sells</em> : null}
            </span>,
          ])}
        />
        {(r.positions_more ?? 0) > 0 && (
          <p className="muted small">+{r.positions_more} smaller positions on the wallet page.</p>
        )}

        <h4>Recent activity</h4>
        <Table
          dense
          empty="No recorded trade."
          head={["When", "Side", "Token", "Size", "Position"]}
          rows={r.recent.map((x) => [
            <span key="w" title={stamp(x.ts)}>{x.ts ? `${ago(x.ts)} ago` : "—"}</span>,
            <Badge key="s" tone={x.side === "buy" ? "ok" : "bad"}>{x.side}</Badge>,
            <TokenLink key="t" chain={r.chain === "evm" ? "ethereum" : r.chain}
                       token={x.token} symbol={x.symbol} />,
            x.usd === null
              ? <span className="muted" title={x.usd_basis ?? "unpriced"}>unpriced</span>
              : usd(x.usd),
            <span key="p" className="small">
              {qty(x.position_before)} → {qty(x.position_after)}
            </span>,
          ])}
        />

        <div className="tw-actions">
          <TrackButton chain={r.chain === "evm" ? "ethereum" : r.chain}
                       address={r.address} className="ghost tiny"
                       label="Edit tracking" onTracked={onChanged} />
        </div>
      </div>
    </details>
  );
}

function TrackByAddress({ onChanged }: { onChanged: () => void }) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const a = text.trim();
  const evm = /^0x[0-9a-fA-F]{40}$/.test(a);
  const sol = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(a);
  return (
    <span className="tw-add">
      <input value={text} placeholder="paste a wallet to track" aria-label="Wallet address to track"
             onChange={(e) => setText(e.target.value)} />
      <button className="tiny" disabled={!evm && !sol} aria-haspopup="dialog"
              onClick={() => setOpen(true)}>Track</button>
      {open && (
        <TrackWalletModal chain={evm ? "ethereum" : "solana"} address={a}
                          onClose={() => setOpen(false)}
                          onTracked={() => { setText(""); onChanged(); }} />
      )}
    </span>
  );
}

export default function TrackedWallets() {
  const [who, setWho] = useUrlState<string>("who", "mine", WHO.map((w) => w[0]));
  const [chain, setChain] = useUrlState<string>("chain", "all", CHAINS.map((c) => c[0]));
  const q = `who=${who}${chain !== "all" ? `&chain=${chain}` : ""}`;
  const live = useLive<TrackedPerformance>(`/tracked-wallets?${q}`, { interval: REFRESH.active });
  const s = live.data?.summary;

  return (
    <>
      <StaleNote reads={[{ what: "the tracked wallets", ...live }]} />
      <Panel
        title="Tracked Wallet Performance"
        live={live}
        actions={
          <>
            <Segmented value={who} onChange={setWho} options={WHO} />
            <Segmented value={chain} onChange={setChain} options={CHAINS} />
            <ExportMenu label="Export"
                        run={(f) => download(`/tracked-wallets/export?fmt=${f}&${q}`)} />
          </>
        }
      >
        <div className="stats">
          <Stat label="Wallets" value={num(s?.wallets ?? null)}
                hint={s ? `${num(s.streamed)} streamed · ${num(s.alerting)} alerting` : undefined} />
          <Stat label="Realised P&L" value={<Money v={s?.realised_usd} />}
                hint={s ? `over the ${num(s.with_pnl)} with a measured P&L` : undefined} />
          <Stat label="Unrealised P&L" value={<Money v={s?.unrealised_usd} />} />
          <Stat label="Open value" value={usd(s?.value_usd ?? null)}
                hint={s ? `${num(s.open_positions)} open positions` : undefined} />
          <Stat label="Active 24h" value={num(s?.active_24h ?? null)} />
          <Stat label="DCA adds 7d" value={num(s?.dca_adds_7d ?? null)} />
        </div>
        <div className="tw-toolbar">
          <TrackByAddress onChanged={live.reload} />
          {live.data?.note && <span className="muted small">{live.data.note}</span>}
        </div>
      </Panel>

      <Body live={live} rows={6}>
        {(d) => d.rows.length ? (
          <div className="tw-cards">
            {d.rows.map((r) => (
              <WalletCard key={`${r.chain}:${r.address}`} r={r} onChanged={live.reload} />
            ))}
          </div>
        ) : (
          <div className="empty-explained">
            <p className="empty-title">No tracked wallet{who === "mine" ? " of yours" : ""} yet.</p>
            <p className="muted">
              Press Track on a wallet page, on a row's ••• menu or on a candidate --
              or /add a wallet in the Home or Godfather group. Each one appears
              here with its positions and P&L as RayTrack records its trades.
            </p>
          </div>
        )}
      </Body>
    </>
  );
}

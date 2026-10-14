// TRACKED ALERTS: every card a tracked wallet raised, in its category.
//
// Reported with a tracked-wallet BUY card in a group: "I got this alert, now
// I wanna see this tracking alert on dashboard in the respective category
// and it didnt show, or if it did I couldn't navigate." Every alert page read
// the judges' `alerts` table, which a tracked card never reached. This page
// reads `tracked_alerts` (`/tracked-alerts`): one row per card per room, sent
// or not and why, filterable by category, chain, wallet, token and time, with
// every row a way into the wallet. With `?wallet=` it also shows that wallet's
// performance over time (`/tracked-wallets/{chain}/{address}/history`): one
// stored row per day, and what became of each entry it made.
//
// Stored reads only. A blank is a figure nobody measured: an unpriced card's
// size is "unpriced", never $0, and a multiple nobody sampled is a dash.

import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { Segmented } from "../components/Segmented";
import { Lines, type Point } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import type {
  PerfDay, TrackedAlert, TrackedAlertFeed, TrackedHistory,
} from "../lib/tracked";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Chain, Freshly, Panel, Stat, StaleNote, Table, TokenLink,
  WalletLink, ago, explorer, num, stamp, usd,
} from "../lib/ui";

const PAGE = 50;
const DAY = 86400;

// The chips, in the server's order: `services/tracked_feed.CHIPS` is the
// source and a test pins this copy to it. The counts always come from the
// server; this list only draws the row before the first answer lands.
const CHIPS: [string, string][] = [
  ["", "All"], ["buys", "Buys"], ["adds", "Adds"], ["sells", "Sells"],
  ["take_profit", "Take profit"], ["exit", "Exits"], ["transfers", "Transfers"],
  ["received", "Received"], ["multiples", "Multiples"], ["confluence", "Confluence"],
  ["notsent", "Not sent"],
];

/** Days, as the `range` key carries them. Empty is all time. */
const RANGES: [string, string][] = [
  ["", "All time"], ["1", "24h"], ["7", "7d"], ["30", "30d"], ["90", "90d"],
];

const FILTER_KEYS = ["kind", "state", "chain", "wallet", "token", "range"] as const;

const TONE: Record<string, "ok" | "bad" | "warn" | "info" | "muted"> = {
  entry: "ok", exit: "bad", transfer: "warn", multiple: "info", confluence: "info",
  received: "info",
};

// A token moved out or received is not a trade: the card's figure is a
// VALUE at a stored price (`detail.value_usd`), never proceeds, and a card
// with none is a dash -- never "unpriced", which is a word about a trade.
function ValueCell({ detail }: { detail: Record<string, unknown> | null }) {
  const v = detail?.value_usd;
  return typeof v === "number"
    ? <span title="at a stored price, not proceeds">≈{usd(v)} value</span>
    : <span className="muted" title="no stored price at the card: not a trade, never $0">—</span>;
}

function times(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : `${v.toFixed(v >= 10 ? 0 : 1)}x`;
}

/** A text filter kept local and written to the URL once typing pauses: per
 *  keystroke, every letter of an address was a request (dashboard.md). */
function useTyped(key: string): [string, string, (v: string) => void, (v: string) => void] {
  const [value, setValue] = useUrlState<string>(key, "");
  const [typed, setTyped] = useState(value);
  useEffect(() => setTyped(value), [value]);
  useEffect(() => {
    if (typed.trim() === value) return;
    const t = window.setTimeout(() => setValue(typed.trim()), 350);
    return () => window.clearTimeout(t);
  }, [typed, value, setValue]);
  return [value, typed, setTyped, setValue];
}

/** Each day from the first stored one to the last; a day with no row, or a
 *  field the snapshot could not price, is a gap -- never a zero. */
function daily(series: PerfDay[], key: keyof PerfDay): Point[] {
  if (!series.length) return [];
  const byDay = new Map(series.map((r) => [r.day, r]));
  const out: Point[] = [];
  for (let d = series[0].day; d <= series[series.length - 1].day; d += DAY) {
    const v = byDay.get(d)?.[key];
    out.push({ x: d, y: typeof v === "number" ? v : null });
  }
  return out;
}

function WalletHistory({ chain, wallet }: { chain: string; wallet: string }) {
  // Days, not seconds: a daily snapshot cannot change faster than this.
  const live = useLive<TrackedHistory>(
    `/tracked-wallets/${chain}/${encodeURIComponent(wallet)}/history?days=90`,
    { interval: REFRESH.historical });
  return (
    <Panel title="This wallet, over time" live={live}
           note="One stored row per day from RayTrack's ledger; a blank day is a gap, never $0.">
      <Body live={live} rows={6}>
        {(h) => {
          const last = h.series.length ? h.series[h.series.length - 1] : null;
          const s = h.summary;
          return (
            <>
              <div className="ta-who">
                <WalletLink chain={h.chain} address={h.wallet} from="tracked" />
                <Chain chain={h.chain} />
                {h.rooms.map((r) => (
                  <Badge key={r.room} tone={r.alerts ? "info" : "muted"}
                         title={r.tracking ? "streamed" : "tracking off"}>
                    {r.room_label}{r.alerts ? " · alerts" : ""}
                  </Badge>
                ))}
                {h.tracked_by_others > 0 && (
                  <Badge tone="muted" title="Other people's lists: counted, never named">
                    +{h.tracked_by_others} other list{h.tracked_by_others === 1 ? "" : "s"}
                  </Badge>
                )}
                <span className="spacer" />
                <Link to={h.links.wallet}>Wallet page →</Link>
                <Link to={h.links.tracked}>Tracked Wallets card →</Link>
              </div>

              <div className="stats tight">
                <Stat label="Realised P&L" value={usd(last?.realised_usd ?? null)}
                      hint={last ? `on ${new Date(last.day * 1000).toLocaleDateString()}` : "no daily snapshot yet"} />
                <Stat label="Total P&L" value={usd(last?.total_pnl_usd ?? null)}
                      hint={last?.unvalued_positions
                        ? `${num(last.unvalued_positions)} open position(s) unpriced`
                        : undefined} />
                <Stat label="Open value" value={usd(last?.value_usd ?? null)} />
                <Stat label="Win rate (closed)"
                      value={last?.win_rate_pct == null ? "—" : `${num(last.win_rate_pct, 1)}%`} />
                <Stat label="Entries" value={num(s.total)}
                      hint={s.total ? `${num(s.open)} open · ${num(s.hit_2x)} reached 2x` : "none recorded yet"} />
                <Stat label="Best peak" value={times(s.best_peak)}
                      hint={s.unmeasured ? `${num(s.unmeasured)} entr${s.unmeasured === 1 ? "y" : "ies"} never priced after the buy` : undefined} />
              </div>

              <Lines
                zeroLine
                format={(v) => usd(v)}
                note={h.series.length
                  ? "One day recorded so far: a line needs two."
                  : "No daily snapshot of this wallet yet. The first is written within a day of tracking."}
                series={[
                  { key: "realised", label: "Realised P&L", tone: "accent",
                    points: daily(h.series, "realised_usd") },
                  { key: "total", label: "Total P&L", tone: "ok",
                    points: daily(h.series, "total_pnl_usd") },
                ]} />

              <h4 className="ta-sub">Entries</h4>
              <Table
                dense
                empty="No entry recorded for this wallet yet."
                head={["Token", "Entered", "Entry MC", "Cost", "Now", "Peak",
                       "Milestones", "Wallet", "Realised"]}
                rows={h.entries.map((e) => [
                  <TokenLink key="t" chain={h.chain} token={e.token} symbol={e.symbol} />,
                  <span key="w" title={stamp(e.entry_ts)}>{ago(e.entry_ts)} ago</span>,
                  <span key="m" title={e.entry_market_basis ?? undefined}>{usd(e.entry_mcap_usd)}</span>,
                  usd(e.cost_usd),
                  <span key="n" title={e.last_price_ts ? `read ${ago(e.last_price_ts)} ago` : "not priced since the buy"}>
                    {times(e.multiple_now)}
                  </span>,
                  <span key="p" title={e.peak_ts ? `peak ${stamp(e.peak_ts)}` : undefined}>
                    {times(e.peak_multiple)}
                  </span>,
                  e.milestones.length
                    ? <span key="ms" className="ta-rungs">
                        {e.milestones.map((m) => (
                          <Badge key={m.rung} tone="ok" title={stamp(m.ts)}>{m.rung}</Badge>
                        ))}
                      </span>
                    : <span key="ms" className="muted">—</span>,
                  <Badge key="s" tone={e.state === "HOLDING" ? "info"
                    : e.state === "TRIMMED" || e.state === "TRANSFERRED" ? "warn" : "muted"}>
                    {e.state_label}
                  </Badge>,
                  e.realised_usd === null
                    ? <span key="r" className="muted" title="nothing sold, or the cost was never priced">—</span>
                    : <span key="r" className={e.realised_usd >= 0 ? "ok" : "bad"}>{usd(e.realised_usd)}</span>,
                ])}
              />
              {h.entries_capped && (
                <p className="muted small">The newest {num(h.entries.length)} entries are listed.</p>
              )}
            </>
          );
        }}
      </Body>
    </Panel>
  );
}

export default function TrackedAlerts() {
  const navigate = useNavigate();
  const [kind, setKind] = useUrlState<string>("kind", "");
  const [state] = useUrlState<string>("state", "");
  const [chain] = useUrlState<string>("chain", "");
  const [range, setRange] = useUrlState<string>("range", "", RANGES.map(([k]) => k));
  const [wallet, walletTyped, setWalletTyped, setWallet] = useTyped("wallet");
  const [token, tokenTyped, setTokenTyped] = useTyped("token");
  const [offset, setOffset] = useUrlNumber("offset", 0);

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (kind) q.set("kind", kind);
  if (state) q.set("state", state);
  if (chain) q.set("chain", chain);
  if (wallet) q.set("wallet", wallet);
  if (token) q.set("token", token);
  if (range) q.set("range", range);
  if (offset) q.set("offset", String(offset));
  // No `isEmpty`: this page says WHY it is empty (dashboard.md).
  const live = useLive<TrackedAlertFeed>(`/tracked-alerts?${q}`, { interval: REFRESH.active });

  const counts = new Map((live.data?.chips ?? []).map((c) => [c.key, c.n]));
  const chipOptions = CHIPS.map(([k, label]) => {
    const n = counts.get(k);
    return [k, n === undefined ? label : `${label} · ${num(n)}`] as [string, string];
  });
  // The wallet's own chain decides its history: a Solana address has one,
  // an EVM address is the same on four chains and needs the tab picked.
  const historyChain = chain || (wallet && !wallet.toLowerCase().startsWith("0x") ? "solana" : "");
  // Half a pasted address is a filter still being typed, not a wallet.
  const whole = /^0x[0-9a-fA-F]{40}$/.test(wallet) || /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(wallet);
  const bs = live.data?.by_state;
  const filtered = !!(kind || state || chain || wallet || token || range);

  return (
    <>
      <div className="page-head">
        <h1>Tracked Alerts</h1>
        <span className="sub">
          Every card a tracked wallet raised, by category, in each room it reached, or why it did not.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>
      <StaleNote reads={[{ what: "the tracked cards", ...live }]} />

      <div className="filters">
        <div className="filter-row">
          <ChainTabs />
          <span className="spacer" />
          <Segmented label="Time" value={range} onChange={setRange} options={RANGES} />
        </div>
        <div className="filter-row">
          <Segmented label="Category" value={kind} onChange={setKind} options={chipOptions} />
        </div>
        <div className="filter-row">
          <label className="ta-filter">
            <span className="muted small">Wallet</span>
            <input value={walletTyped} placeholder="any wallet" aria-label="Filter by wallet address"
                   onChange={(e) => setWalletTyped(e.target.value)} />
          </label>
          <label className="ta-filter">
            <span className="muted small">Token</span>
            <input value={tokenTyped} placeholder="any token (CA)" aria-label="Filter by token contract address"
                   onChange={(e) => setTokenTyped(e.target.value)} />
          </label>
          <ClearFilters keys={FILTER_KEYS} />
        </div>
      </div>

      {whole && (historyChain
        ? <WalletHistory chain={historyChain} wallet={wallet} />
        : <p className="muted">Pick a chain above to see this EVM wallet's performance over time.</p>)}

      <Panel
        title="Cards"
        note={bs ? `${num(bs.SENT)} sent · ${num((bs.SUPPRESSED ?? 0) + (bs.FAILED ?? 0))} not sent${bs.PENDING ? ` · ${num(bs.PENDING)} unsettled` : ""}` : undefined}
        actions={<Pager offset={offset} limit={PAGE} total={live.data?.total ?? null} onOffset={setOffset} />}
      >
        <Body live={live} rows={8}>
          {(d) => d.rows.length ? (
            <Table
              stickyFirst
              head={["When", "Kind", "Wallet", "Token", "Size", "MC", "Multiple",
                     "Room", "Status", "Replied to"]}
              onRow={(i) => {
                const r = d.rows[i];
                navigate(`/admin/wallets/${r.chain}/${r.wallet}?from=tracked`);
              }}
              rows={d.rows.map((r: TrackedAlert) => {
                const tx = r.tx_hash ? explorer(r.chain, "tx", r.tx_hash) : null;
                return [
                  <span key="w" title={stamp(r.created_at)}>
                    {ago(r.created_at)} ago
                    {tx && <> · <a href={tx} target="_blank" rel="noreferrer">tx</a></>}
                  </span>,
                  <Badge key="k" tone={TONE[r.group] ?? "muted"}
                         title={r.categories.length ? `fired: ${r.categories.join(", ")}` : undefined}>
                    {r.kind_label}
                  </Badge>,
                  <span key="wl" className="ta-wallet">
                    <WalletLink chain={r.chain} address={r.wallet} from="tracked" edit={false} />
                    {wallet !== r.wallet && (
                      <button className="ghost tiny" title="Only this wallet's cards"
                              onClick={() => setWallet(r.wallet)}>only</button>
                    )}
                  </span>,
                  <TokenLink key="t" chain={r.chain} token={r.token} symbol={r.symbol} />,
                  r.kind === "multiple"
                    ? <span key="u" className="muted">—</span>
                    : r.group === "received" || r.group === "transfer"
                      ? <ValueCell key="u" detail={r.detail} />
                      : r.usd === null
                        ? <span key="u" className="muted" title="no USD price at the card: never $0">unpriced</span>
                        : usd(r.usd),
                  usd(r.mcap_usd),
                  times(r.multiple),
                  r.room_label,
                  r.sent
                    ? <Badge key="s" tone="ok">Sent</Badge>
                    : <span key="s" className="ta-status" title={r.status}>
                        <Badge tone={r.state === "FAILED" ? "bad" : "warn"}>
                          {r.state === "FAILED" ? "Failed" : r.state === "PENDING" ? "Unsettled" : "Not sent"}
                        </Badge>{" "}
                        <span className="muted small">{r.why ?? r.status}</span>
                      </span>,
                  r.replied_to
                    ? <span key="r" title={`message ${r.replied_to.message_id}`}>
                        ↳ {r.replied_to.kind_label
                          ? `${r.replied_to.kind_label}${r.replied_to.created_at ? ` · ${ago(r.replied_to.created_at)} ago` : ""}`
                          : `message ${r.replied_to.message_id}`}
                      </span>
                    : <span key="r" className="muted">—</span>,
                ];
              })}
            />
          ) : (
            <div className="empty-explained">
              <p className="empty-title">
                {filtered ? "No card matches these filters." : "No tracked-wallet card recorded yet."}
              </p>
              <p className="muted">
                Cards are recorded from this release on; earlier tracked cards were
                never stored, so they cannot be listed. Each new card a tracked wallet
                raises appears here in its category, in every room it reached, or
                with the reason it was not sent.
              </p>
            </div>
          )}
        </Body>
      </Panel>
    </>
  );
}

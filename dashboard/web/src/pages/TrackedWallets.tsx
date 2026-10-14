// TRACKED WALLET PERFORMANCE (owner section 43).
//
// Every wallet the owner tracks, with what it holds and how it is doing:
// nickname, wallet, chain, the room its alerts go to, current positions and
// their performance, recent buys and sells with the position before and
// after, DCA adds, realised and unrealised P&L, holding time and last
// activity. One read (`/tracked-wallets`, the ONE ledger batched once per
// chain, cached 45s on the server) on ONE clock at the `active` tier, so the
// page follows a streamed wallet within half a minute of the trade. The
// toolbar prints when the server BUILT the figures (`generated_at`), never
// only the browser's fetch time, and every sum over priced positions says
// how much it covers ("at least", "on K of N open positions priced").
//
// A blank is a figure RayTrack cannot establish -- a wallet with no recorded
// trades has no P&L, not a P&L of $0 -- and every row says how much of the
// wallet's history it is looking at (streamed since tracking began, or
// saved-only for EVM).

import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { download } from "../lib/api";
import { Spark } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { ExportMenu } from "../components/WalletActions";
import { Segmented } from "../components/Segmented";
import { useChainSupport } from "../components/ChainTabs";
import { TrackButton, TrackWalletModal } from "../components/TrackWalletModal";
import {
  trackedAlertsHref, type EntrySummary, type PerfDay, type TrackedPerformance,
  type TrackedRowWithHistory,
} from "../lib/tracked";
import {
  Badge, Body, Chain, Freshly, Panel, Stat, StaleNote, Table, TokenLink,
  WalletLink, ago, clock, num, pct, short, stamp, usd,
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

/** A dollar figure that is a floor says so -- "at least $1.2K" -- when
 *  part of what it sums could not be priced. A dash stays a dash. */
function atLeast(v: number | null | undefined, floor: boolean): string {
  if (v === null || v === undefined) return "—";
  return floor ? `at least ${usd(v)}` : usd(v);
}

/** "on 3 of 5 open positions priced" -- or nothing when every open position
 *  has a stored price (or none is open). */
function pricedOf(valued: number | null | undefined,
                  unvalued: number | null | undefined): string | undefined {
  const k = valued ?? 0;
  const u = unvalued ?? 0;
  if (!u) return undefined;
  return `on ${num(k)} of ${num(k + u)} open positions priced`;
}

function qty(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  if (a >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return num(v, a < 10 ? 2 : 0);
}

/** The 30-day line on a card: total P&L per stored day, else realised when
 *  no day could price the open positions. A missing day is a gap. Fewer
 *  than two days draws nothing: not tracked long enough is not flat. */
function PerfSpark({ days }: { days: PerfDay[] | undefined }) {
  const rows = days ?? [];
  if (rows.length < 2) return null;
  const useTotal = rows.some((d) => d.total_pnl_usd !== null);
  const pick = (d: PerfDay) => (useTotal ? d.total_pnl_usd : d.realised_usd);
  const byDay = new Map(rows.map((d) => [d.day, d]));
  const pts: (number | null)[] = [];
  for (let day = rows[0].day; day <= rows[rows.length - 1].day; day += 86400) {
    const d = byDay.get(day);
    pts.push(d ? pick(d) : null);
  }
  const real = pts.filter((v): v is number => v !== null);
  const tone = real.length >= 2 && real[real.length - 1] < real[0] ? "bad" : "ok";
  return (
    <span className="tw-spark"
          title={`${useTotal ? "Total" : "Realised"} P&L per day, last ${rows.length} stored days`}>
      <Spark points={pts} width={90} height={22} tone={tone} />
    </span>
  );
}

/** What became of its entries, in one line. A peak never measured is left
 *  out of "best", and said. */
function EntryLine({ e }: { e: EntrySummary | null | undefined }) {
  if (!e) return <span className="muted">Entries could not be read.</span>;
  if (!e.total) return <span className="muted">No entry recorded yet: entries are recorded from this release on.</span>;
  const best = e.best_peak === null ? null : `${e.best_peak.toFixed(e.best_peak >= 10 ? 0 : 1)}x`;
  return (
    <span>
      {num(e.total)}{e.capped ? "+" : ""} entr{e.total === 1 ? "y" : "ies"}
      {" · "}{num(e.open)} open · {num(e.exited)} exited
      {" · "}{num(e.hit_2x)} reached 2x{e.hit_10x ? ` (${num(e.hit_10x)} 10x)` : ""}
      {best && <> · best peak <b>{best}</b></>}
      {e.unmeasured > 0 && <em className="muted small"> · {num(e.unmeasured)} never priced after the buy</em>}
    </span>
  );
}

function WalletCard({ r, onChanged, focus }: {
  r: TrackedRowWithHistory; onChanged: () => void; focus?: boolean;
}) {
  const t = r.totals;
  const lists = r.lists ?? [];
  const chainKey = r.chain === "evm" ? "ethereum" : r.chain;
  // `?wallet=` (a link from Tracked Alerts) opens this card and brings it
  // into view: the page had no per-wallet address, so "the card" could not
  // be linked to at all.
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (focus) ref.current?.scrollIntoView({ block: "start" });
  }, [focus]);
  return (
    <details className="tw-card" ref={ref} open={focus || undefined}>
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
          <span title={`unrealised P&L on the priced share of open positions${
            pricedOf(t?.valued_positions, t?.unvalued_positions)
              ? `, ${pricedOf(t?.valued_positions, t?.unvalued_positions)}` : ""}`}>
            <em className="muted small">unrealised </em><Money v={t?.unrealised_usd} />
          </span>
          {/* A sum over the PRICED positions only: with any open position
              unpriced it is a floor, and says so. */}
          <span title={`open positions it holds, valued at the newest stored price${
            pricedOf(t?.valued_positions, t?.unvalued_positions)
              ? ` -- ${pricedOf(t?.valued_positions, t?.unvalued_positions)}` : ""}`}>
            <em className="muted small">holds </em>
            {atLeast(t?.value_usd, (t?.unvalued_positions ?? 0) > 0)}
            <em className="muted small"> in {num(t?.open_positions ?? null)}</em>
          </span>
          <span title={r.last_activity_ts ? stamp(r.last_activity_ts) : "no recorded trade"}>
            <em className="muted small">last </em>
            {r.last_activity_ts ? `${ago(r.last_activity_ts)} ago` : "—"}
          </span>
          <PerfSpark days={r.series_30d} />
          {/* On the closed card, not only inside it: a link behind an
              unexpanded card is the "couldn't navigate" this page was
              reported for. */}
          <Link to={trackedAlertsHref(r.chain, r.address)} className="small"
                onClick={(e) => e.stopPropagation()}
                title="Every card this wallet raised, with its performance over time">
            alerts →
          </Link>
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
          {/* The accumulated DCA: how many adds and the dollars across the
              priced ones -- "at least" when some add was not priced, and a
              token whose adds were all unpriced says so, never $0. */}
          <Stat label="DCA adds 7d"
                value={r.dca_usd_7d == null
                  ? num(r.dca_adds_7d)
                  : `${num(r.dca_adds_7d)} · ${atLeast(r.dca_usd_7d, r.dca_usd_floor_7d)}`}
                hint={r.dca_tokens.length
                  ? r.dca_tokens.map((d) => `${d.symbol ?? short(d.token, 4, 4)} ×${d.adds} · ${
                      d.usd == null ? "unpriced" : atLeast(d.usd, d.usd_floor)}`).join(", ")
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

        <h4>Entries</h4>
        <p className="small"><EntryLine e={r.entries} /></p>

        <h4>Current positions</h4>
        <Table
          dense
          empty="No open position on record."
          head={["Token", "Holding", "Cost", "Bought", "Value", "Unrealised", "ROI", "Held for", "Buys (DCA)"]}
          rows={r.positions.map((p) => [
            <TokenLink key="t" chain={r.chain === "evm" ? "ethereum" : r.chain}
                       token={p.token} symbol={p.symbol} />,
            qty(p.qty),
            usd(p.cost_basis_usd),
            // Accumulated buy size: every priced buy of the token on record,
            // lifetime (a bag sold and re-bought counts both), "at least"
            // when some buy was not priced.
            <span key="i" title={`every priced buy of this token on record${
              p.avg_entry_usd != null ? ` · average entry ${usd(p.avg_entry_usd)}` : ""}${
              p.invested_floor ? " · some buys were not priced" : ""}`}>
              {p.invested_usd == null
                ? <span className="muted">unpriced</span>
                : atLeast(p.invested_usd, p.invested_floor)}
            </span>,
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
          <TrackButton chain={chainKey}
                       address={r.address} className="ghost tiny"
                       label="Edit tracking" onTracked={onChanged} />
          <Link to={trackedAlertsHref(r.chain, r.address)}
                title="Every card this wallet raised, with its performance over time">
            Alerts →
          </Link>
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
  // One wallet's card, from a link (Tracked Alerts' "Tracked Wallets card").
  const [only, setOnly] = useUrlState<string>("wallet", "");
  const q = `who=${who}${chain !== "all" ? `&chain=${chain}` : ""}`;
  const live = useLive<TrackedPerformance>(`/tracked-wallets?${q}`, { interval: REFRESH.active });
  const s = live.data?.summary;
  // WHY EVM IS "saved · not streamed", in the server's words: the capability
  // map's `track_alerts` cell for the EVM chains (`tracked_wallets.
  // clean_alerts_on` keeps no category there). The segment stays: saved EVM
  // wallets and their stored-trade performance are a real feature.
  const ta = useChainSupport("track_alerts");
  const evmWhy = [...new Set([...ta.hidden, ...ta.unavailable]
    .filter((c) => c.family === "evm")
    .map((c) => ta.cell(c)?.why).filter(Boolean))].join(" ");

  return (
    <>
      {/* The one list page in the Wallets workspace that opened on a panel
          with no title above it, so it read as part of the page before. */}
      <div className="page-head">
        <h1>Tracked wallets</h1>
        <span className="sub">
          The wallets you track: what they made, what they hold and what they did today.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>
      <StaleNote reads={[{ what: "the tracked wallets", ...live }]} />
      {/* The count is the panel's title, so the strip below is money first:
          a "Wallets" tile led the performance page with a headcount. */}
      <Panel
        title={s?.wallets != null ? `${num(s.wallets)} tracked wallets` : "Tracked wallets"}
        note={s ? `${num(s.streamed)} streamed · ${num(s.alerting)} alerting` : undefined}
        live={live}
        actions={
          <>
            <Segmented value={who} onChange={setWho} options={WHO} />
            <Segmented value={chain} onChange={setChain} options={CHAINS}
                       title={evmWhy ? `EVM: ${evmWhy}` : undefined} />
            <ExportMenu label="Export"
                        run={(f) => download(`/tracked-wallets/export?fmt=${f}&${q}`)} />
          </>
        }
      >
        <div className="stats">
          <Stat label="Realised P&L" value={<Money v={s?.realised_usd} />}
                hint={s ? `over the ${num(s.with_pnl)} with a measured P&L` : undefined} />
          {/* Both are sums over the PRICED open positions: with any open
              position unpriced, the hint says how many it covers and the
              value is a floor. */}
          <Stat label="Unrealised P&L" value={<Money v={s?.unrealised_usd} />}
                hint={s ? pricedOf(s.valued_positions, s.unvalued_positions) : undefined} />
          <Stat label="Open value"
                value={atLeast(s?.value_usd, (s?.unvalued_positions ?? 0) > 0)}
                hint={s ? `${num(s.open_positions)} open positions${
                  s.unvalued_positions ? ` · ${num(s.unvalued_positions)} unpriced` : ""}` : undefined} />
          <Stat label="Active 24h" value={num(s?.active_24h ?? null)} />
          <Stat label="DCA adds 7d" value={num(s?.dca_adds_7d ?? null)}
                hint={s?.dca_usd_7d != null
                  ? `${atLeast(s.dca_usd_7d, s.dca_usd_floor_7d)} across the priced adds`
                  : undefined} />
        </div>
        <div className="tw-toolbar">
          <TrackByAddress onChanged={live.reload} />
          {/* When the SERVER built these figures: the browser's fetch time
              (the panel's "updated") can be a cached build up to
              cache_ttl_s old. Same read, no second clock. */}
          {live.data?.generated_at ? (
            <span className="muted small" title={stamp(live.data.generated_at)}>
              figures built {clock(live.data.generated_at)}
              {live.data.cache_ttl_s ? ` · rebuilt at most every ${live.data.cache_ttl_s}s` : ""}
            </span>
          ) : null}
          {live.data?.note && <span className="muted small">{live.data.note}</span>}
        </div>
      </Panel>

      <Body live={live} rows={6}>
        {(d) => {
          const rows = d.rows as TrackedRowWithHistory[];
          // EVM folds case; a Solana address is case-sensitive and never does.
          const evmish = /^0x/i.test(only);
          const shown = only
            ? rows.filter((r) => (evmish ? r.address.toLowerCase() === only.toLowerCase()
                                         : r.address === only))
            : rows;
          if (only && !shown.length) return (
            <div className="empty-explained">
              <p className="empty-title">That wallet is not in this view.</p>
              <p className="muted">
                {who === "mine" ? "It may be on somebody else's streamed list: try Every streamed. " : ""}
                <button className="ghost tiny" onClick={() => setOnly("")}>Show every wallet</button>
              </p>
            </div>
          );
          return rows.length ? (
          <div className="tw-cards">
            {only && (
              <p className="muted small">
                One wallet.{" "}
                <button className="ghost tiny" onClick={() => setOnly("")}>Show every wallet</button>
              </p>
            )}
            {shown.map((r) => (
              <WalletCard key={`${r.chain}:${r.address}`} r={r} onChanged={live.reload}
                          focus={!!only} />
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
        );
        }}
      </Body>
    </>
  );
}

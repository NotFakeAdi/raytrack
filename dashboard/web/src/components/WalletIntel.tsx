// The wallet intelligence sections: evidence first, labels last.
//
// Every panel here follows one rule, and it is the rule the whole v33 pass
// exists for: **show the transaction, not the adjective.** "Smart money 77"
// is a summary of evidence; "$1,820 into BATON at a $412k cap, 14 minutes ago,
// signature 5xQ…" is the evidence, and only one of those can be checked.
//
// The second rule is inherited from the rest of the dashboard and matters more
// here than anywhere: a missing number renders as its REASON, never as zero.
// A wallet whose sells RayTrack cannot see does not have a realised P&L of $0
// — it has no realised P&L, and the difference is the difference between a
// ledger and a guess.

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import {
  Badge, Copy, DataState, Panel, STATE_WORD, Stat, Table, TokenLink, WalletLink, ago, explorer, num, pct, short, stamp, type State, usd,
} from "../lib/ui";
import { LineChart } from "../lib/charts";
import {
  ACTIVITY_KINDS, HEADLINE_HORIZONS, HORIZONS, stateOf,
  type ActivityRow, type FoundContext, type Holding, type HorizonRow,
  type Intel, type OutcomeCell, type OutcomeRow, type TokenRow, type TradeRow,
} from "../lib/walletintel";

/** Seconds as something a person reads: "3d 4h", "22m". */
export function dur(s: number | null | undefined): string {
  if (s === null || s === undefined || Number.isNaN(s)) return "—";
  const v = Math.max(0, Math.floor(s));
  if (v < 60) return `${v}s`;
  if (v < 3600) return `${Math.floor(v / 60)}m`;
  if (v < 86400) return `${Math.floor(v / 3600)}h ${Math.floor((v % 3600) / 60)}m`;
  return `${Math.floor(v / 86400)}d ${Math.floor((v % 86400) / 3600)}h`;
}

/**
 * How completely something was measured, in the words the API uses.
 *
 * Deliberately NOT `DataState`: that component answers "how fresh is this
 * reading" (LIVE / STALE / UNAVAILABLE …), and rendering LIVE beside "8
 * trades recorded" reads as a claim about freshness where completeness was
 * meant. A missing VALUE still uses DataState — one vocabulary per question.
 */
export function Measured({ state, why }: { state: string; why?: string }) {
  const s = (state ?? "unknown").toLowerCase();
  const tone = s === "measured" ? "ok"
    : s === "partial" ? "warn"
    : s === "stale" ? "warn"
    : s === "insufficient" ? "warn" : "muted";
  // The shared table, not two cases of it. `STATE_WORD` is where §18's
  // words live and this was re-spelling two of them by hand, which is how
  // a sixth spelling gets added without anybody noticing.
  const word = STATE_WORD[s as State] ?? s;
  return <Badge tone={tone} title={why}>{word}</Badge>;
}

/** A price with its age — never a bare number pretending to be current. */
export function PriceAge({ state, age, source }: {
  state: string; age?: number | null; source?: string | null;
}) {
  const s = stateOf(state);
  if (s === "live") {
    return <span className="muted small" title={source ?? undefined}>
      {age == null || age < 30 ? "just read" : `read ${dur(age)} ago`}
    </span>;
  }
  return <DataState state={s} note={
    s === "stale"
      ? `The last stored reading is ${age != null ? dur(age) : "old"} old. Shown with its age rather than as a current price.`
      : "No stored price for this token, so it cannot be valued. This is not a value of zero."
  } />;
}

/** A compact figure: small label, one value (Discovery's figure strip). */
export function Kpi({ label, value, hint, tone }: {
  label: string; value: React.ReactNode; hint?: string; tone?: "ok" | "bad";
}) {
  return (
    <div className="kpi" title={hint}>
      <span className="kpi-label">{label}</span>
      <span className={`kpi-value${tone ? ` ${tone}` : ""}`}>{value}</span>
    </div>
  );
}

/** A dollar figure that knows why it might be missing. */
export function Money({ value, state, missing, tone }: {
  value: number | null | undefined; state?: string;
  missing?: string; tone?: boolean;
}) {
  if (value === null || value === undefined) {
    return <DataState state={stateOf(state ?? "not_measured")} note={missing} />;
  }
  const cls = tone ? (value >= 0 ? "ok" : "bad") : "";
  return <span className={cls}>{usd(value)}</span>;
}

/** A market cap, with the basis it was arrived at one hover away. */
export function Cap({ value, basis, kind }: {
  value: number | null | undefined; basis?: string | null; kind?: string;
}) {
  if (value === null || value === undefined) {
    return <span className="muted" title={basis ?? "no reading stored"}>—</span>;
  }
  // A cap worked out from a trade's price and a supply is marked "~", and
  // its basis says which supply -- it is arithmetic, not a reading.
  const derived = kind === "derived" || (!kind && !!basis?.startsWith("derived"));
  return (
    <span title={basis ?? undefined} className={derived ? "derived" : ""}>
      {usd(value)}
      {derived && <i className="muted"> ~</i>}
    </span>
  );
}

// ------------------------------------------------------------ found because --

export function FoundBecause({ chain, d }: {
  chain: string; d: Intel["discovery_context"];
  onReplay?: (token: string) => void;
}) {
  const f = d.found;
  const from = d.opened_from ?? {};
  const latest = d.latest;
  if (!f) {
    return (
      <Panel title="Found because">
        <div className="empty-explained">
          <span className="empty-title">No sighting is recorded for this wallet</span>
          <p className="muted">
            RayTrack has never seen this wallet on an alert or a scan. It may
            have been reached by address or from a holder list — which is
            why the page below is mostly empty rather than a judgement about
            the wallet.
          </p>
        </div>
      </Panel>
    );
  }
  const same = latest && latest.detected_at === f.detected_at;
  return (
    <div className={!same && latest ? "grid two" : undefined}>
    <Panel title="Found because"
           note="The first sighting, exactly as it was recorded."
           actions={from.label ? (
             <Badge tone="info" title={from.source}>
               opened from {from.label}
             </Badge>
           ) : undefined}>
      <Evidence f={f} chain={chain} />
      {f.portfolio_at_alert && (
        <details className="gap-note">
          <summary>
            What it held when we saw it
            {f.portfolio_at_alert.read_at
              ? ` — read ${ago(f.portfolio_at_alert.read_at)} ago`
              : ""}
          </summary>
          <Table
            dense
            head={["Asset", "Value then"]}
            rows={(f.portfolio_at_alert.holdings ?? []).map((h) => [
              h.token ? <TokenLink chain={chain} token={h.token} symbol={h.symbol} />
                      : (h.symbol ?? "—"),
              usd(h.usd),
            ])}
            empty="The portfolio read was not kept for this sighting."
          />
          <p className="muted small">
            A portfolio read the judge took at the moment of the alert. It is
            what the wallet held then, not now.
          </p>
        </details>
      )}
    </Panel>
    {/* Its own panel: "why we know this wallet" never changes, "what it is
        doing now" does, and side by side they read as one event. */}
    {!same && latest && (
      <Panel title="Most recently seen" note="The latest sighting of this wallet.">
        <Evidence f={latest} chain={chain} />
      </Panel>
    )}
    </div>
  );
}

function Evidence({ f, chain, compact }: {
  f: FoundContext; chain: string; compact?: boolean;
}) {
  const tx = f.tx_hash ? explorer(chain, "tx", f.tx_hash) : null;
  return (
    <div className={compact ? "evidence compact" : "evidence"}>
      <div className="evidence-head">
        {(f.categories ?? []).length
          ? (f.categories ?? []).map((c) => <Badge key={c} tone="warn">{c.replace(/_/g, " ")}</Badge>)
          : <Badge tone="warn">{(f.signal ?? f.found_from_type ?? "sighting")
              .replace(/_/g, " ").toLowerCase()}</Badge>}
        {f.action && <Badge tone="info">{f.action}</Badge>}
        {f.token && <TokenLink chain={chain} token={f.token} symbol={f.symbol} />}
        {f.detected_at && <span className="muted">{ago(f.detected_at)} ago</span>}
        {f.signal_score != null && (
          <span className="ok">signal {f.signal_score.toFixed(0)}</span>
        )}
      </div>
      {/* One line of figures, not a grid of cards: in a half-width panel the
          cards wrapped into three rows and this section alone was a screen. */}
      <div className="fin-line">
        {f.capital_usd == null && f.scan_read?.held_usd != null ? (
          <span className="fin-kv" title="what the holder scan saw it holding — no buy of it is recorded">
            <span className="muted">Held at scan</span> <b>{usd(f.scan_read.held_usd)}</b></span>
        ) : (
          <span className="fin-kv"><span className="muted">Capital</span> <b>{f.capital_usd != null ? usd(f.capital_usd) : <span className="muted">unpriced</span>}</b></span>
        )}
        <span className="fin-kv"><span className="muted">Amount</span> <b>{f.amount != null ? num(f.amount)
          : f.scan_read?.held_qty != null ? num(f.scan_read.held_qty) : <span className="muted">no buy seen</span>}</b></span>
        <span className="fin-kv"><span className="muted">Entry</span> <b>{f.entry_price_usd != null ? `$${f.entry_price_usd.toPrecision(3)}` : <span className="muted">no priced buy</span>}</b></span>
        <span className="fin-kv" title={f.entry_mcap_basis ?? undefined}><span className="muted">Entry MC</span> <b>{f.entry_mcap != null ? usd(f.entry_mcap) : <span className="muted">not read</span>}</b></span>
        <span className="fin-kv"><span className="muted">Liq</span> <b>{f.entry_liquidity != null ? usd(f.entry_liquidity) : <span className="muted">not read</span>}</b></span>
        {f.worth_usd != null && (
          <span className="fin-kv" title={f.worth_kind === "floor" ? "at least — a floor, not a total" : undefined}>
            <span className="muted">Worth then</span> <b>{usd(f.worth_usd)}</b></span>
        )}
      </div>
      {f.position_now && (
        <div className="fin-line">
          <span className="fin-kv"><span className="muted">Now</span> <b>
            {f.position_now.open ? `holds ${num(f.position_now.qty)}` : "position closed"}</b></span>
          {f.position_now.value_usd != null && <span className="fin-kv"><span className="muted">worth</span> <b>{usd(f.position_now.value_usd)}</b></span>}
          {f.position_now.unrealised_usd != null && <span className="fin-kv"><span className="muted">unrealised</span> <b className={f.position_now.unrealised_usd >= 0 ? "ok" : "bad"}>{usd(f.position_now.unrealised_usd)}</b></span>}
          {f.position_now.realised_usd != null && <span className="fin-kv"><span className="muted">realised</span> <b className={f.position_now.realised_usd >= 0 ? "ok" : "bad"}>{usd(f.position_now.realised_usd)}</b></span>}
          <span className="fin-kv"><span className="muted">trades</span> <b>{num(f.position_now.buys)}b / {num(f.position_now.sells)}s</b></span>
        </div>
      )}
      {f.filled_from && <p className="muted small">{f.filled_from}.</p>}
      {f.token && (
        <div className="evidence-links">
          {f.tx_hash && (
            tx ? <a href={tx} target="_blank" rel="noreferrer" className="button-link">
                   Transaction ↗
                 </a>
               : <code className="mono small">{short(f.tx_hash, 8, 6)}</code>
          )}
          {f.tx_hash && <Copy value={f.tx_hash} label="copy tx" />}
          {f.alert_id ? (
            <Link className="button-link" to={`/admin/alerts/${f.alert_id}`}>
              The alert →
            </Link>
          ) : null}
          {f.venue && <span className="muted small">via {f.venue}</span>}
        </div>
      )}
      {!!(f.reasons ?? []).length && (
        <ul className="evidence-reasons">
          {(f.reasons ?? []).map((r) => <li key={r}>{r}</li>)}
        </ul>
      )}
    </div>
  );
}

// ----------------------------------------------------------- the money row --

export function FinancialSnapshot({ f }: { f: Intel["financials"] }) {
  const p = f.portfolio ?? { state: "not_measured" };
  const small = (label: string, v: React.ReactNode, hint?: string) => (
    <span className="fin-kv" title={hint}><span className="muted">{label}</span> <b>{v}</b></span>
  );
  // Four figures a person reads first, big; everything else on one line under
  // them. It was eight equal cards, half of them NOT MEASURED badges, so the
  // numbers that were known were as loud as the ones that were not.
  return (
    <Panel
      title="Financial snapshot"
      note={f.holding_note}
      actions={
        <Badge tone={f.holding_verified ? "ok" : "warn"} title={f.holding_note}>
          {f.holding_verified ? "exits visible" : "buys only"}
        </Badge>
      }
    >
      <div className="fin-hero">
        <div className="fin-big">
          <span className="fin-label">Portfolio</span>
          <span className="fin-value">
            {p.usd_total != null ? usd(p.usd_total)
              : p.floor_usd != null ? `≥ ${usd(p.floor_usd)}`
              : <span className="muted">not read</span>}
          </span>
          <span className="muted small">
            {p.read_at ? `${num(p.position_count ?? null)} holdings · read ${ago(p.read_at)} ago` : "no portfolio read stored"}
          </span>
        </div>
        <div className="fin-big">
          <span className="fin-label">Total P&amp;L</span>
          <span className="fin-value"><Money value={f.total_pnl_usd} tone missing="needs a known cost" /></span>
          <span className="muted small">RayTrack-derived · realised + unrealised, where known</span>
        </div>
        <div className="fin-big">
          <span className="fin-label">Realised</span>
          <span className="fin-value"><Money value={f.realised_usd} tone missing="no sell with a known cost" /></span>
          <span className="muted small">{num(f.sells)} sells recorded</span>
        </div>
        <div className="fin-big">
          <span className="fin-label">{f.unrealised_label ?? "Unrealised"}</span>
          <span className="fin-value"><Money value={f.unrealised_usd} tone missing="no open position with cost and price" /></span>
          <span className="muted small">
            {f.holding_verified ? "against what is left of the cost" : "if still held"}
          </span>
        </div>
      </div>
      {/* Which numbers are whose (hardening brief, Part 23): the four above
          are RayTrack's own arithmetic over the trades it recorded; a
          provider's figures, when shown, are on their own labelled line and
          cover the provider's window, so the two can differ without either
          being wrong. */}
      <p className="small muted" style={{ margin: "4px 0 0" }}>
        RAYTRACK-DERIVED — computed from the {num(f.priced_trades)} priced trades RayTrack recorded for this
        wallet, over all the history it holds. Not a provider's number.
      </p>
      <div className="fin-line">
        {small("Cost basis", f.cost_basis_usd != null ? usd(f.cost_basis_usd) : "cost unknown",
               "what the open positions were bought for")}
        {small("Ledger value", f.value_usd != null ? usd(f.value_usd) : "unpriced",
               `${num(f.valued_positions)} valued · ${num(f.unvalued_positions)} unpriced`)}
        {small(f.holdings?.source === "balances" ? "Held now" : "Open positions",
               num(f.holdings?.source === "balances" ? f.holdings?.counts?.held ?? null : f.open_positions),
               f.holdings?.source === "balances"
                 ? `${num(f.holdings?.counts?.cost_unknown ?? null)} with cost unknown` : undefined)}
        {small("Trades", `${num(f.buys)} buys / ${num(f.sells)} sells`,
               `${num(f.priced_trades)} priced`)}
      </div>
      {f.unbacked_proceeds_usd ? (
        <p className="muted small">
          {usd(f.unbacked_proceeds_usd)} came back from tokens whose cost was
          never known — proceeds, not counted as profit.
        </p>
      ) : null}
      {f.reported && (
        <div className="fin-line reported-line" title={f.reported.note}>
          <span className="muted"><b>Provider-reported</b> by <b>{f.reported.source}</b> · {f.reported.period} · read {ago(f.reported.read_at)} ago:</span>
          {small("realised", <Money value={f.reported.realised_usd} tone />)}
          {small("unrealised", <Money value={f.reported.unrealised_usd} tone />)}
          {small("net", <Money value={f.reported.net_usd} tone />)}
          {small("win rate", f.reported.win_rate != null ? `${f.reported.win_rate.toFixed(0)}%` : "not given",
                 `over ${num(f.reported.tokens)} tokens`)}
          {small("avg hold", dur(f.reported.avg_hold_seconds))}
          <span className="muted small">— the provider's own 30 days, never added to RayTrack's.</span>
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------- performance --

export function Performance({ p, horizon, onHorizon }: {
  p: Intel["performance"]; horizon: string; onHorizon: (h: string) => void;
}) {
  const rows = p.horizons ?? {};
  const cur = rows[horizon];
  return (
    <Panel title="Performance" note={p.note}
           actions={
             <span className="tabs">
               {HORIZONS.map((h) => (
                 <button key={h} className={h === horizon ? "active" : ""}
                         onClick={() => onHorizon(h)}>
                   {h.toUpperCase()}
                 </button>
               ))}
             </span>
           }>
      <div className="headline-pnl">
        {HEADLINE_HORIZONS.map((h) => <HorizonCard key={h} row={rows[h]} label={h.toUpperCase()} />)}
      </div>

      {cur && (
        <>
          {!cur.covers_full_period && cur.why && (
            <p className="rec-note">{cur.why}</p>
          )}
          <div className="stats tight">
            <Stat label="Realised" value={<Money value={cur.realised_usd} tone
                                                 state={cur.realised_state}
                                                 missing="no priced sell in this period" />} />
            <Stat label="Unrealised" value={<Money value={cur.unrealised_usd} tone
                                                   state={cur.unrealised_state}
                                                   missing="no open position this period touched could be valued" />} />
            <Stat label="Total" value={<Money value={cur.total_pnl_usd} tone />} />
            <Stat label="Volume" value={<Money value={cur.volume_usd} />}
                  hint={cur.volume_coverage != null
                    ? `${(cur.volume_coverage * 100).toFixed(0)}% of trades priced` : undefined} />
            <Stat label="Trades" value={`${num(cur.buys)} / ${num(cur.sells)}`}
                  hint="buys / sells" />
            <Stat label="Win rate"
                  value={cur.win_rate != null ? `${cur.win_rate.toFixed(0)}%` : "—"}
                  hint={`${num(cur.winning_trades)}W / ${num(cur.losing_trades)}L of measured exits`} />
            <Stat label="Average exit" value={<Money value={cur.avg_trade_usd} tone />} />
            <Stat label="Median exit" value={<Money value={cur.median_trade_usd} tone />} />
            <Stat label="Best exit"
                  value={cur.best_trade ? <Money value={cur.best_trade.usd} tone /> : "—"}
                  hint={cur.best_trade?.symbol ?? undefined} />
            <Stat label="Worst exit"
                  value={cur.worst_trade ? <Money value={cur.worst_trade.usd} tone /> : "—"}
                  hint={cur.worst_trade?.symbol ?? undefined} />
            <Stat label="Largest cost held" value={<Money value={cur.max_position_cost_usd} />} />
            <Stat label="Turnover" value={<DataState state="not_measured" note={cur.turnover_note} />} />
          </div>
        </>
      )}

      <LineChart
        points={(p.series ?? []).map((s) => ({ x: s.ts, y: s.realised_usd }))}
        format={(v) => usd(v)}
        zeroLine
        note="No priced sell has been recorded, so there is no realised line to draw."
      />

      <Table
        dense
        head={["Period", "State", "Realised", "Unrealised", "Total", "Buys",
               "Sells", "Win rate", "Volume"]}
        rows={HORIZONS.map((h) => {
          const r = rows[h];
          return [
            <b className={h === horizon ? "ok" : ""}>{h.toUpperCase()}</b>,
            r ? <Measured state={r.state} why={r.why || undefined} />
              : <Measured state="not_measured" />,
            <Money value={r?.realised_usd} tone state={r?.realised_state} />,
            <Money value={r?.unrealised_usd} tone state={r?.unrealised_state} />,
            <Money value={r?.total_pnl_usd} tone />,
            num(r?.buys ?? null), num(r?.sells ?? null),
            r?.win_rate != null ? `${r.win_rate.toFixed(0)}%` : "—",
            <Money value={r?.volume_usd} />,
          ];
        })}
      />
    </Panel>
  );
}

function HorizonCard({ row, label }: { row: HorizonRow | undefined; label: string }) {
  if (!row) {
    return (
      <div className="pnl-card">
        <span className="pnl-label">{label}</span>
        <DataState state="not_measured" />
      </div>
    );
  }
  const insufficient = !row.covers_full_period;
  return (
    <div className={`pnl-card ${insufficient ? "thin" : ""}`}>
      <span className="pnl-label">{label} PnL</span>
      {insufficient ? (
        <>
          <DataState state="insufficient" note={row.why} />
          <span className="pnl-why">
            ledger covers {row.days_covered ?? 0} of {row.days_requested ?? 0} days
          </span>
          <span className="pnl-partial">
            {row.days_covered ?? 0}-day figure: <Money value={row.total_pnl_usd} tone />
          </span>
        </>
      ) : (
        <>
          <span className={`pnl-value ${(row.total_pnl_usd ?? 0) >= 0 ? "ok" : "bad"}`}>
            {row.total_pnl_usd != null ? usd(row.total_pnl_usd) : "—"}
          </span>
          <span className="pnl-split">
            realised <Money value={row.realised_usd} tone state={row.realised_state} />
            {" · "}unrealised <Money value={row.unrealised_usd} tone state={row.unrealised_state} />
          </span>
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- holdings --

export function TopHoldings({ chain, h, address, onRefreshed }: {
  chain: string; h: Intel["holdings"]; onReplay?: (t: string) => void;
  address?: string; onRefreshed?: () => void;
}) {
  const [refreshing, setRefreshing] = useState(false);
  const [refreshNote, setRefreshNote] = useState<string | null>(null);
  // A button, because reading a market costs provider calls and only a
  // person asking may spend them. Five tokens, stored, then the page re-reads.
  const refresh = async () => {
    if (!address) return;
    setRefreshing(true); setRefreshNote(null);
    try {
      const r = await api.post<{ refreshed: number; tokens: number; failed: string[] }>(
        `/wallets/${chain}/${address}/holdings/refresh`, {});
      setRefreshNote(`updated ${r.refreshed} of ${r.tokens}${r.failed.length ? ` · ${r.failed.length} had no market` : ""}`);
      onRefreshed?.();
    } catch (e) { setRefreshNote(String(e)); } finally { setRefreshing(false); }
  };
  const refreshBtn = address ? (
    <span className="row">
      {refreshNote && <span className="muted small">{refreshNote}</span>}
      <button disabled={refreshing} onClick={refresh}
              title="Read the current price and market cap for these five tokens">
        {refreshing ? "refreshing…" : "↻ Refresh prices"}
      </button>
    </span>
  ) : undefined;
  if (!h?.rows?.length) {
    return (
      <Panel title="Top 5 holdings">
        <p className="empty">
          No open position in this ledger. RayTrack records a position from the
          trades it has seen — for a wallet it does not track, that is the buys
          it alerted on.
        </p>
      </Panel>
    );
  }
  return (
    <Panel title="Top 5 holdings" note={h.note} actions={refreshBtn}>
      <div className="holding-cards">
        {h.rows.map((r, i) => (
          <div className="holding" key={r.token ?? `native-${i}`}>
            <div className="holding-head">
              <span className="rank">#{i + 1}</span>
              {r.token
                ? <TokenLink chain={chain} token={r.token} symbol={r.symbol} />
                : <b>{r.symbol ?? "native"}</b>}
              {r.portfolio_pct != null && (
                <span className="muted small">{r.portfolio_pct.toFixed(0)}% of valued</span>
              )}
            </div>
            <div className="holding-value">
              <Money value={r.value_usd} missing="no stored price for this token" />
              <PriceAge state={r.price_state} age={r.price_age} source={r.price_source} />
            </div>
            <dl className="holding-figures">
              <div><dt>Unrealised</dt><dd><Money value={r.unrealised_usd} tone
                state={(r.cost_state === "not_applicable" ? "not_applicable"
                        : "not_measured") as State} missing={r.cost_why ?? undefined} />
                {r.unrealised_usd != null && r.cost_coverage != null && r.cost_coverage < 0.95 && (
                  <span className="muted small"> on {Math.max(1, Math.round(r.cost_coverage * 100))}% costed</span>)}
              </dd></div>
              <div><dt>ROI</dt><dd>{r.roi_pct != null ? pct(r.roi_pct) : "—"}</dd></div>
              <div><dt>Cost</dt><dd><Money value={r.cost_basis_usd}
                state={(r.cost_state === "not_applicable" ? "not_applicable"
                        : "not_measured") as State} missing={r.cost_why ?? undefined} /></dd></div>
              <div><dt>Avg entry</dt><dd>
                {r.avg_entry_usd != null ? `$${r.avg_entry_usd.toPrecision(3)}` : "—"}
              </dd></div>
              <div><dt>Price</dt><dd>
                {r.price_usd != null ? `$${r.price_usd.toPrecision(3)}` : "—"}
              </dd></div>
              <div><dt>Entry MC</dt><dd>
                {r.entry_mcap != null ? <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} />
                  : <span className="muted small">{
                      r.cost_state === "not_applicable" ? "not a position the ledger costs"
                      : r.cost_state === "not_measured" ? "no buy seen"
                      : "press refresh"}</span>}
              </dd></div>
              <div><dt>MC now</dt><dd>
                {r.mcap_usd != null ? <Cap value={r.mcap_usd} basis="latest reading" />
                  : <span className="muted small">{
                      r.native || r.cost_state === "not_applicable"
                        ? "not tracked as a position" : "press refresh"}</span>}
              </dd></div>
              <div title={r.age_basis ?? undefined}><dt>Age</dt><dd>
                {r.age_seconds != null ? dur(r.age_seconds)
                  : <span className="muted small">{
                      r.cost_state === "not_applicable"
                        ? "the ledger does not age this" : "no buy seen"}</span>}
              </dd></div>
            </dl>
            {r.cost_why && <p className="muted small">{r.cost_why}</p>}
            {r.discrepancy && (
              <p className="muted small">
                Balance {num(r.discrepancy.balance_qty)} vs ledger{" "}
                {num(r.discrepancy.ledger_qty)}: {r.discrepancy.why}
              </p>
            )}
            {r.token && (
              <div className="holding-actions">
                <Link className="button-link" to={`/admin/tokens/${chain}/${r.token}`}>
                  Token →
                </Link>
              </div>
            )}
          </div>
        ))}
      </div>
    </Panel>
  );
}

/** Where the numbers come from, and why two of them disagree (v36). */
export function ReconciliationNotes({ r }: { r?: Intel["reconciliation"] }) {
  if (!r?.statements?.length) return null;
  return (
    <Panel title="Why these numbers differ"
           note="Each figure's source, age and coverage. Provider-reported figures are never merged into RayTrack's ledger.">
      <ul className="gap-list">
        {r.statements.map((s) => (
          <li key={s.kind}><Measured state={s.state} /> {s.text}</li>
        ))}
      </ul>
    </Panel>
  );
}

export function Positions({ chain, p, onReplay }: {
  chain: string; p: Intel["positions"]; onReplay: (t: string) => void;
}) {
  return (
    <div className="grid two">
      <Panel title={`Open positions · ${num(p.open?.length ?? 0)}`}
             note={p.holding_verified ? undefined
               : "Built from the buys RayTrack saw. It does not prove the wallet still holds."}>
        <Table
          dense
          head={["Token", "Qty", "Cost", "Value", "Unrealised", "Avg entry",
                 "Entry MC", "Price", "Age"]}
          onRow={(i) => { const t = p.open[i].token; if (t) onReplay(t); }}
          rows={(p.open ?? []).map((r: Holding) => [
            r.token ? <TokenLink chain={chain} token={r.token} symbol={r.symbol} />
                    : <b>{r.symbol ?? "native"}</b>,
            num(r.qty, r.qty < 10 ? 4 : 0),
            <Money value={r.cost_basis_usd} />,
            <Money value={r.value_usd} state={r.price_state}
                   missing="no stored price" />,
            <Money value={r.unrealised_usd} tone />,
            r.avg_entry_usd != null ? `$${r.avg_entry_usd.toPrecision(3)}` : "—",
            <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} />,
            <span>
              {r.price_usd != null ? `$${r.price_usd.toPrecision(3)}` : ""}{" "}
              <PriceAge state={r.price_state} age={r.price_age} />
            </span>,
            dur(r.age_seconds),
          ])}
          empty="No open position recorded."
        />
      </Panel>
      <Panel title={`Closed positions · ${num(p.closed?.length ?? 0)}`}
             note="Fully exited, so the result is realised rather than marked.">
        <Table
          dense
          head={["Token", "Capital", "Realised", "ROI", "Held", "Avg entry MC",
                 "Avg exit MC", "Buys", "Sells"]}
          onRow={(i) => onReplay(p.closed[i].token)}
          rows={(p.closed ?? []).map((r) => [
            <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
            <Money value={r.invested_usd} />,
            // Section 31: a bag a TRANSFER emptied was not sold. With no sell
            // there is no result at all -- "sent away", never $0; with sells
            // first, what they realised stands and the rest is marked sent.
            r.closed_by === "transfer" && !r.sells
              ? <span className="muted" title={r.transfer_note ?? undefined}>
                  {r.internal_transfers ? "sent to a linked wallet" : "sent away"}
                </span>
              : r.closed_by === "transfer"
                ? <span title={r.transfer_note ?? undefined}>
                    <Money value={r.realised_usd} tone state={r.realised_state}
                           missing="no sell of this position could be priced" />
                    <span className="muted small"> · rest sent away</span>
                  </span>
                : <Money value={r.realised_usd} tone state={r.realised_state}
                         missing="no sell of this position could be priced" />,
            r.roi_pct != null ? pct(r.roi_pct) : "—",
            dur(r.hold_seconds),
            <Cap value={r.entry_mcap} basis={r.entry_mcap_basis ?? "reading recorded at the buy"} />,
            <Cap value={r.exit_mcap} basis={r.exit_mcap_basis ?? "reading recorded at the sell"} />,
            num(r.buys), num(r.sells),
          ])}
          empty="No position has closed."
        />
      </Panel>
    </div>
  );
}

// ------------------------------------------------------------- the results --

/** Where in the token's move a buy landed (`forward_returns.entry_timing`),
 *  with its basis on hover. Unknown is UNKNOWN, never LATE. */
export function TimingBadge({ timing, basis, why }: {
  timing: string | null | undefined; basis?: string | null; why?: string | null;
}) {
  if (!timing) return <span className="muted" title={why ?? "no forward measurement stored for this buy"}>—</span>;
  const tone = timing === "EARLY" ? "ok" : timing === "LATE" ? "warn"
    : timing === "MID" ? "info" : "muted";
  return <Badge tone={tone} title={basis ?? undefined}>{timing.toLowerCase()}</Badge>;
}

export function Outcomes({ chain, o: stored, order, onOrder, address }: {
  chain: string; o: Intel["outcomes"]; order: string;
  onOrder: (v: string) => void; onReplay?: (t: string) => void; address?: string;
}) {
  // The custom query: since when, a capital floor, how many. Off by default
  // (the page's own list); any choice asks the server for that slice.
  const [period, setPeriod] = useState("all");
  const [minCap, setMinCap] = useState("");
  const [limit, setLimit] = useState("10");
  const [q, setQ] = useState<Intel["outcomes"] | null>(null);
  const custom = period !== "all" || !!minCap || limit !== "10";
  useEffect(() => {
    if (!custom || !address) { setQ(null); return; }
    const days: Record<string, number> = { "7d": 7, "30d": 30, "90d": 90 };
    const p = new URLSearchParams({ order, limit });
    if (days[period]) p.set("since", String(Math.floor(Date.now() / 1000) - days[period] * 86400));
    if (minCap) p.set("min_capital", minCap);
    api.get<Intel["outcomes"]>(`/wallets/${chain}/${address}/outcomes?${p}`)
      .then(setQ).catch(() => setQ(null));
  }, [custom, period, minCap, limit, order, chain, address]);
  const o = (custom && q) ? q : stored;
  // A cell the server filled from snapshots or stored candles
  // (`token_candles.cells`): its value with the basis on hover, "fetching"
  // while its candles are queued for the background pass, else a dash that
  // says why -- never a bare dash (owner, 2026-10-10: "also see empty spaces").
  const fetching = (why?: string | null) => (
    <span className="muted small" title={why ?? "candles queued for the background pass"}>fetching</span>);
  const missing = (c?: OutcomeCell | null, why?: string | null) =>
    c?.state === "fetching" ? fetching(c.why)
      : <span className="muted" title={c?.why ?? why ?? undefined}>—</span>;
  const table = (rows: OutcomeRow[], empty: string) => (
    <Table
      dense
      head={["Token", "Capital", "Realised", "ROI", "Avg entry MC", "Peak MC",
             "Avg exit MC", "Held", "Buys", "Sells", "Entry timing", "MFE 24h",
             "Capture"]}
      rows={rows.map((r) => [
        <span>
          <TokenLink chain={chain} token={r.token} symbol={r.symbol} />
          {r.still_open && (
            <>{" "}<Badge tone="info"
                          title="Part of this position is still open">part open</Badge></>
          )}
        </span>,
        <Money value={r.capital_usd} />,
        <span title={r.realised_state === "partial"
          ? "Part of this position had no recorded cost, so the realised figure covers the priced share only."
          : undefined}>
          <Money value={r.realised_usd} tone />
          {r.realised_state === "partial" && <i className="muted"> ~</i>}
        </span>,
        r.roi_pct != null ? pct(r.roi_pct) : "—",
        // Averages on one supply (cost-/proceeds-weighted): their ratio is
        // the price move behind the ROI beside them.
        <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} kind={r.entry_mcap_kind ?? undefined} />,
        // The highest reading while held, never below a price it traded
        // at; "≥" when that floor is all there is.
        r.peak_mcap != null
          ? <span>{r.peak_mcap_kind === "at_least" && <span className="muted" title={r.peak_mcap_note ?? undefined}>≥ </span>}
              <Cap value={r.peak_mcap} basis={r.peak_mcap_note ?? undefined} /></span>
          : r.candles?.state === "fetching" ? fetching(r.candles.why)
            : <Cap value={null} basis={r.peak_mcap_note ?? undefined} />,
        <Cap value={r.exit_mcap} basis={r.exit_mcap_basis ?? "reading recorded at the sell"} kind={r.exit_mcap_kind ?? undefined} />,
        dur(r.hold_seconds), num(r.buys), num(r.sells),
        // Entry quality: the stored snapshot measurement of the opening buy
        // where there is one, else stored candles -- each says its basis.
        r.timing?.value
          ? <TimingBadge timing={r.timing.value} basis={r.timing.basis} />
          : r.timing ? missing(r.timing, r.entry_why)
            : <TimingBadge timing={r.entry?.entry_timing} basis={r.entry?.timing_basis} why={r.entry_why} />,
        r.mfe_24h?.value != null
          ? <span title={r.mfe_24h.basis ?? undefined}>{pct(r.mfe_24h.value)}</span>
          : missing(r.mfe_24h, r.entry_why),
        r.capture?.value != null
          ? <span title={r.capture.basis ?? undefined}>{`${Math.round(r.capture.value * 100)}%`}</span>
          : missing(r.capture, r.entry_why),
      ])}
      empty={empty}
    />
  );
  return (
    <Panel
      title="Top wins and losses"
      note={o.note}
      actions={
        <span className="row">
          <select value={period} onChange={(e) => setPeriod(e.target.value)} aria-label="Realised since">
            <option value="all">all time</option>
            <option value="7d">last 7d</option>
            <option value="30d">last 30d</option>
            <option value="90d">last 90d</option>
          </select>
          <select value={minCap} onChange={(e) => setMinCap(e.target.value)} aria-label="Minimum capital">
            <option value="">any size</option>
            <option value="100">$100+ in</option>
            <option value="1000">$1K+ in</option>
            <option value="10000">$10K+ in</option>
          </select>
          <select value={limit} onChange={(e) => setLimit(e.target.value)} aria-label="How many">
            <option value="5">top 5</option>
            <option value="10">top 10</option>
            <option value="20">top 20</option>
          </select>
          <span className="tabs">
            {[["pnl", "By PnL"], ["roi", "By ROI"], ["capital", "By capital"]].map(([v, l]) => (
              <button key={v} className={order === v ? "active" : ""}
                      onClick={() => onOrder(v)}>{l}</button>
            ))}
          </span>
        </span>
      }
    >
      <h4 className="ok">Wins</h4>
      {table(o.wins ?? [], "No position has been sold at a profit that could be priced.")}
      <h4 className="bad">Losses</h4>
      {table(o.losses ?? [], "No position has been sold at a loss that could be priced.")}
    </Panel>
  );
}

export function TokenPerformance({ chain, t, onReplay, actions }: {
  chain: string; t: Intel["token_performance"];
  onReplay: (token: string) => void; actions?: React.ReactNode;
}) {
  return (
    <Panel title="Token performance"
           note="Every token this wallet has a recorded trade in."
           actions={actions}>
      <Table
        dense
        head={["Token", "Status", "Buys", "Sells", "Capital", "Realised",
               "Unrealised", "Total", "ROI", "First buy", "Last sell", "Held"]}
        onRow={(i) => onReplay((t.rows ?? [])[i].token)}
        rows={(t.rows ?? []).map((r: TokenRow) => [
          <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
          <Badge tone={r.status === "CLOSED" ? "muted" : r.status === "OPEN" ? "ok" : "info"}>
            {r.status.toLowerCase()}
          </Badge>,
          num(r.buys), num(r.sells),
          <Money value={r.capital_usd} />,
          <Money value={r.realised_usd} tone state={r.realised_state}
                 missing="nothing sold, or no sell could be priced" />,
          r.status === "CLOSED" || r.status === "TRANSFERRED"
            ? <span className="muted" title={r.status === "TRANSFERRED"
                ? "Sent to another wallet, not sold: nothing is held here, so there is nothing to mark"
                : "Nothing is held, so there is nothing to mark"}>—</span>
            : <Money value={r.unrealised_usd} tone state={r.price_state}
                     missing="no stored price for this token" />,
          <Money value={r.total_pnl_usd} tone />,
          r.roi_pct != null ? pct(r.roi_pct) : "—",
          r.first_buy_ts ? `${ago(r.first_buy_ts)} ago` : "—",
          r.last_sell_ts ? `${ago(r.last_sell_ts)} ago` : "—",
          dur(r.hold_seconds),
        ])}
        empty="No recorded trade for this wallet."
      />
    </Panel>
  );
}

// ----------------------------------------------------------------- ledger --

export function TradeLedger({ chain, t, filters, actions }: {
  chain: string; t: Intel["trades"]; filters?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <Panel
      title="Trade activity"
      note="Actual buys and sells, with what the position looked like around each."
      actions={actions}
    >
      {filters}
      <Table
        dense
        head={["When", "Action", "Token", "Amount", "USD", "Price", "MC",
               "Position after", "Realised", "Venue", "Tx"]}
        rows={(t.rows ?? []).map((r: TradeRow) => [
          <span title={stamp(r.ts)}>{ago(r.ts)} ago</span>,
          <Badge tone={r.side === "buy" ? "ok" : "warn"}>{r.action}</Badge>,
          <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
          num(r.qty, r.qty < 10 ? 4 : 0),
          <Money value={r.usd} state="not_measured"
                 missing={r.usd_basis === "unpriced_payment"
                   ? "paid in a token nothing would price — the quantity is exact, the cost is not"
                   : "no price was available for this trade"} />,
          r.price_usd != null ? `$${r.price_usd.toPrecision(3)}` : "—",
          <Cap value={r.mcap_usd} basis={r.mcap_basis} kind={r.mcap_kind} />,
          num(r.position_after, r.position_after < 10 ? 4 : 0),
          r.side === "sell"
            ? <Money value={r.realised_usd} tone
                     missing="this sell could not be valued" />
            : <span className="muted" title="A buy realises nothing — it moves cost, not profit">—</span>,
          r.venue ?? <span className="muted">—</span>,
          r.tx_hash
            ? (explorer(chain, "tx", r.tx_hash)
                ? <a href={explorer(chain, "tx", r.tx_hash)!} target="_blank"
                     rel="noreferrer" className="mono small">{short(r.tx_hash, 4, 4)}</a>
                : <code className="mono small">{short(r.tx_hash, 4, 4)}</code>)
            : "—",
        ])}
        empty="No trade recorded for this wallet."
      />
      {t.truncated && (
        <p className="muted small">
          This wallet has more recorded trades than the ledger reads in one
          pass. The oldest are kept, because the accounting replays forward.
        </p>
      )}
    </Panel>
  );
}


// ------------------------------------------------------- freshie / dormant --

export function FreshieEvidence({ chain, f }: { chain: string; f: Intel["freshie"] }) {
  const g = f as Record<string, any>;
  return (
    <Panel title="Fresh wallet evidence"
           note={String(g.why ?? "")}
           actions={<Badge tone={f.applies ? "warn" : "muted"}>
             {f.applies ? "labelled fresh" : "not labelled fresh"}
           </Badge>}>
      <Table
        dense
        head={["What", "When", "Detail"]}
        rows={[
          ["First observed by RayTrack", g.first_observed ? stamp(g.first_observed) : "—", "the first sighting"],
          ["First transaction", g.first_transaction ? stamp(g.first_transaction) : "—",
           // A basis nobody recorded is UNKNOWN, not "not read" -- the
           // page has no idea whether anybody tried.
           g.first_transaction_basis ?? STATE_WORD.unknown],
          ["First funding", g.first_funding?.ts ? stamp(g.first_funding.ts) : "—",
           g.first_funding ? (
             <span>
               <WalletLink chain={chain} address={g.first_funding.src} />
               {" "}{usd(g.first_funding.usd)}
               {g.first_funding.is_exchange ? <Badge tone="muted">exchange</Badge> : null}
             </span>
           ) : "no funding edge recorded"],
          ["First token interaction",
           g.first_token_interaction?.ts ? stamp(g.first_token_interaction.ts) : "—",
           g.first_token_interaction
             ? <TokenLink chain={chain} token={g.first_token_interaction.token} symbol={null} />
             : "none recorded"],
          ["First buy", g.first_buy?.ts ? stamp(g.first_buy.ts) : "—",
           g.first_buy ? (
             <span>
               <TokenLink chain={chain} token={g.first_buy.token} symbol={g.first_buy.symbol} />
               {" "}{usd(g.first_buy.usd)} · {num(g.first_buy.qty)} tokens
             </span>
           ) : "no buy recorded"],
          ["Wallet age at first buy", dur(g.wallet_age_at_first_buy), "how new it was when it bought"],
          ["Funding → first trade", dur(g.funding_to_first_trade_seconds),
           "how long the money sat before it was used"],
        ]}
      />
      {!!(g.subsequent ?? []).length && (
        <>
          <h4>What it did next</h4>
          <ul className="timeline">
            {(g.subsequent ?? []).map((e: any, i: number) => (
              <li key={i} className={e.side}>
                <span className="t-when">{stamp(e.ts)}</span>
                <span className="t-kind">{e.side}</span>
                <TokenLink chain={chain} token={e.token} symbol={e.symbol} />
                <span>{usd(e.usd)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Panel>
  );
}

export function DormantEvidence({ chain, d }: { chain: string; d: Intel["dormant"] }) {
  const g = d as Record<string, any>;
  if (!d.applies) {
    return (
      <Panel title="Dormancy evidence">
        <p className="empty">{String(g.why ?? "No dormancy assessment recorded.")}</p>
      </Panel>
    );
  }
  return (
    <Panel title="Dormancy evidence" note={String(g.note ?? "")}
           actions={<Badge tone="warn">{String(g.classification ?? "dormant").toLowerCase()}</Badge>}>
      <div className="dormancy-line">
        <span><b>Last active</b><br />{g.last_active ? stamp(g.last_active) : "—"}</span>
        <span className="arrow">↓</span>
        <span><b>Quiet for</b><br />{dur(g.gap_seconds)}</span>
        <span className="arrow">↓</span>
        <span><b>Reactivated</b><br />{g.reactivated_at ? stamp(g.reactivated_at) : "—"}</span>
        <span className="arrow">↓</span>
        <span>
          <b>First buy back</b><br />
          {/* Both dormancy paths: the alert's (token, buy_usd) and the one
              reconstructed from history (first_buy). Only the first was read,
              so a reconstructed wallet always showed "—" here. */}
          {(g.reactivation?.token ?? g.reactivation?.first_buy?.token) ? (
            <>
              <TokenLink chain={chain}
                         token={g.reactivation.token ?? g.reactivation.first_buy.token}
                         symbol={g.reactivation.symbol ?? g.reactivation.first_buy?.symbol} />{" "}
              {usd(g.reactivation.buy_usd ?? g.reactivation.first_buy?.usd ?? null)}
              {g.reactivation?.delay_to_buy_seconds != null && (
                <span className="muted small"> · {g.reactivation.delay_to_buy_seconds < 60
                  ? "bought on waking" : `${dur(g.reactivation.delay_to_buy_seconds)} after waking`}</span>
              )}
            </>
          ) : <span className="muted">no buy recorded after waking</span>}
        </span>
      </div>
      {(() => {
        const o = g.reentry_outcome;
        const mc = g.reactivation?.mcap ?? o?.entry_mcap;
        return (
          <div className="fin-line">
            <span className="fin-kv"><span className="muted">Entry MC</span> <b>
              {mc != null ? usd(mc) : <span className="muted">not recorded</span>}</b></span>
            {o ? (
              <>
                <span className="fin-kv"><span className="muted">Put in</span> <b>{o.invested_usd != null ? usd(o.invested_usd) : "cost unknown"}</b></span>
                <span className="fin-kv"><span className="muted">Realised</span> <b className={(o.realised_usd ?? 0) >= 0 ? "ok" : "bad"}>{o.realised_usd != null ? usd(o.realised_usd) : "unknown"}</b></span>
                <span className="fin-kv"><span className="muted">Unrealised</span> <b className={(o.unrealised_usd ?? 0) >= 0 ? "ok" : "bad"}>{o.unrealised_usd != null ? usd(o.unrealised_usd) : o.open ? "unpriced" : "closed"}</b></span>
                <span className="fin-kv"><span className="muted">Return</span> <b className={(o.roi_pct ?? 0) >= 0 ? "ok" : "bad"}>{o.roi_pct != null ? pct(o.roi_pct) : "not measurable"}</b></span>
                <span className="fin-kv"><span className="muted">{num(o.buys)}b / {num(o.sells)}s · {o.open ? "open" : "closed"}</span></span>
              </>
            ) : (
              <span className="muted small">No position in the re-entry token is in RayTrack's ledger, so its return is not known.</span>
            )}
          </div>
        );
      })()}
      {g.reentry_method && <p className="small muted" style={{ margin: "2px 0 8px" }}>{String(g.reentry_method)}</p>}
      <div className="stats tight">
        <Stat label="Its usual gap" value={dur(g.median_gap_seconds)}
              hint="median between this wallet's own wakings" />
        <Stat label="Its longest gap" value={dur(g.max_gap_seconds)} />
        <Stat label="Ratio" value={g.gap_ratio != null ? `${Number(g.gap_ratio).toFixed(1)}×` : "—"}
              hint="this silence against its own median" />
        <Stat label="Confidence"
              value={g.confidence != null ? `${(Number(g.confidence) * 100).toFixed(0)}%` : "not assessed"} />
        <Stat label="Active days (90d)" value={num(g.active_days_90d)} />
        <Stat label="Trades during the gap" value={num(g.trades_in_gap)}
              hint="trading during the silence disqualifies dormancy" />
      </div>
      <div className="grid two">
        <div>
          <h4>During the quiet period</h4>
          <Table
            dense
            head={["When", "What", "Detail"]}
            rows={[
              /* THE SERVER SAYS WHICH WAY. This compared `f.dst` with
                 `d.address`, and `d` is the DORMANCY object -- it has no
                 address on it -- so the test was false on every row and
                 every funding edge read "out to", with the wallet's own
                 address printed as the counterparty on the inbound ones.
                 Being funded during a quiet period and sending money out
                 during one say opposite things about the silence. */
              ...(g.during_funding ?? []).map((f: any) => [
                stamp(f.ts), "funding",
                <span>
                  {f.direction === "in" ? "in from " : "out to "}
                  <WalletLink chain={chain}
                              address={f.counterparty ?? f.src ?? f.dst} />
                  {" "}{usd(f.usd)}
                </span>,
              ]),
              ...(g.during_transfers ?? []).map((t: any) => [
                stamp(t.ts), t.kind ?? "transfer",
                <TokenLink chain={chain} token={t.token} symbol={null} />,
              ]),
            ]}
            empty="Nothing recorded during the silence — which is what a real dormancy looks like."
          />
        </div>
        <div>
          <h4>After it woke up</h4>
          <Table
            dense
            head={["When", "Side", "Token", "USD"]}
            rows={(g.after ?? []).map((e: any) => [
              stamp(e.ts), e.side,
              <TokenLink chain={chain} token={e.token} symbol={e.symbol} />,
              usd(e.usd),
            ])}
            empty="No trade recorded after the alert."
          />
        </div>
      </div>
    </Panel>
  );
}

// ---------------------------------------------------------------- inflows --

export function Inflows({ chain, i }: { chain: string; i: Intel["inflows"] }) {
  const s = i.summary ?? {};
  return (
    <Panel title="Airdrops, claims and transfers in"
           note={i.note ?? i.why}>
      {i.state === "not_measured" ? (
        <p className="empty">{i.why}</p>
      ) : (
        <>
          <div className="stats tight">
            <Stat label="Free value received"
                  value={<Money value={s.free_value_received_usd as number} />}
                  hint={`${num(s.free_events as number)} airdrops, claims or mints`} />
            <Stat label="Free assets now"
                  value={<Money value={s.free_value_now_usd as number} />}
                  hint={s.free_unpriced_count
                    ? `${num(s.free_unpriced_count as number)} could not be priced` : undefined} />
            <Stat label="Transferred in"
                  value={<Money value={s.transferred_in_usd as number} />}
                  hint="origin not established — not counted as free value" />
            <Stat label="Realised from unbacked"
                  value={<Money value={s.realised_from_unbacked_usd as number} />}
                  hint="proceeds from tokens whose cost was never known" />
          </div>
          <Table
            dense
            head={["When", "Type", "Token", "Amount", "Value then", "Value now",
                   "Counterparty", "Why", "Tx"]}
            rows={(i.rows ?? []).map((r) => [
              <span title={stamp(r.ts)}>{ago(r.ts)} ago</span>,
              <Badge tone={r.kind === "airdrop" ? "info"
                : r.direction === "out" ? "muted" : "warn"}>
                {r.kind.replace(/_/g, " ")}
              </Badge>,
              <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
              num(r.amount, 0),
              <Money value={r.value_at_event_usd} missing="nothing priced it at the time" />,
              <Money value={r.current_value_usd} state={r.price_state}
                     missing="no stored price" />,
              r.counterparty ? <WalletLink chain={chain} address={r.counterparty} /> : "—",
              <span className="muted small">{r.why}</span>,
              r.tx_hash && explorer(chain, "tx", r.tx_hash)
                ? <a href={explorer(chain, "tx", r.tx_hash)!} target="_blank"
                     rel="noreferrer" className="mono small">{short(r.tx_hash, 4, 4)}</a>
                : "—",
            ])}
            empty="No transfer recorded."
          />
          {!!(i as { dust_hidden?: number }).dust_hidden && (
            <p className="muted small" style={{ margin: "6px 0 0" }}>
              {num((i as { dust_hidden?: number }).dust_hidden ?? 0)} transfers under $10 not listed — dust
              and spam airdrops. Their value is still in the totals above.
            </p>
          )}
        </>
      )}
    </Panel>
  );
}

// -------------------------------------------------------------- behaviour --

export function Behaviour({ b }: { b: Intel["behaviour"] }) {
  const e = b.entry, x = b.exit, s = b.size;
  // Size and conviction (metrics): "$100 10x is not $20,000 3x", so how big
  // it buys and sells sits beside how it enters and exits, in these same two
  // panels. An unpriced trade has no size and is counted apart, never as $0.
  const p90 = (d?: { p90: number | null; max: number | null }) =>
    d && (d.p90 != null || d.max != null)
      ? `p90 ${d.p90 != null ? usd(d.p90) : "—"} · max ${d.max != null ? usd(d.max) : "—"}`
      : undefined;
  return (
    <div className="grid two">
      <Panel title="Entry behaviour" note={e.note}>
        <div className="stats tight">
          <Stat label="Median entry MC" value={<Money value={e.median_mcap} />}
                hint={`over ${num(e.measured)} positions with a known cap`} />
          <Stat label="Average entry MC" value={<Money value={e.avg_mcap} />} />
          <Stat label="Median liquidity" value={<Money value={e.median_liquidity} />} />
          <Stat label="Median position" value={<Money value={e.median_position_usd} />} />
          <Stat label="Average position" value={<Money value={e.avg_position_usd} />} />
          {s && (<>
            <Stat label="Median buy" value={<Money value={s.buy_usd.median} />}
                  hint={`avg ${s.buy_usd.avg != null ? usd(s.buy_usd.avg) : "—"} · ${num(s.buy_usd.n)} priced buys${s.unpriced_buys ? `, ${num(s.unpriced_buys)} unpriced` : ""}`} />
            <Stat label="Largest buys" value={p90(s.buy_usd) ?? "—"} />
            <Stat label="Buys per position"
                  value={s.avg_buys_per_position != null ? s.avg_buys_per_position.toFixed(1) : "—"}
                  hint={s.scaled_in_pct != null ? `${s.scaled_in_pct.toFixed(0)}% of ${num(s.positions)} completed positions scaled in` : "scaling in"} />
          </>)}
        </div>
        {s && (
          <Table
            dense
            head={["Position size", "Positions", "Share", "Realised", "Median return"]}
            rows={Object.values(s.bands ?? {}).map((v) => [
              v.ceiling_usd != null ? `${usd(v.floor_usd)}–${usd(v.ceiling_usd)}` : `${usd(v.floor_usd)}+`,
              num(v.count),
              v.pct != null ? `${v.pct.toFixed(0)}%` : "—",
              v.graded ? <Money value={v.realised_usd} tone /> : <span className="muted" title="No completed position in this band has a known result.">—</span>,
              v.median_return_pct != null ? pct(v.median_return_pct) : "—",
            ])}
            empty="No completed position has a known size."
          />
        )}
        <Table
          dense
          head={["Bought below", "Positions", "Share"]}
          rows={Object.entries(e.bands ?? {}).map(([k, v]) => [
            `$${k.toUpperCase()} market cap`,
            num(v.count),
            v.pct != null ? `${v.pct.toFixed(0)}%` : "—",
          ])}
          empty="No entry market cap is recorded."
        />
      </Panel>
      <Panel title="Exit behaviour" note={x.note}>
        <div className="stats tight">
          <Stat label="Median hold" value={dur(x.median_hold_seconds)} />
          <Stat label="Average hold" value={dur(x.avg_hold_seconds)} />
          <Stat label="Median exit MC" value={<Money value={x.median_exit_mcap} />} />
          <Stat label="Typical multiple"
                value={x.typical_multiple != null ? `${x.typical_multiple.toFixed(2)}×` : "—"}
                hint={`over ${num(x.multiples_measured)} priced round trips`} />
          <Stat label="Average sell size"
                value={x.avg_sell_share != null ? `${(x.avg_sell_share * 100).toFixed(0)}%` : "—"}
                hint="share of the position sold each time" />
          <Stat label="Full exits" value={num(x.full_exits)}
                hint={`${num(x.partial_exits)} positions partly sold`} />
          <Stat label="Largest position" value={<Money value={x.largest_position_usd} />} />
          {s && (<>
            <Stat label="Median sell" value={<Money value={s.sell_usd.median} />}
                  hint={`avg ${s.sell_usd.avg != null ? usd(s.sell_usd.avg) : "—"} · ${num(s.sell_usd.n)} priced sells${s.unpriced_sells ? `, ${num(s.unpriced_sells)} unpriced` : ""}`} />
            <Stat label="Largest sells" value={p90(s.sell_usd) ?? "—"} />
            <Stat label="Sells per position"
                  value={s.avg_sells_per_position != null ? s.avg_sells_per_position.toFixed(1) : "—"}
                  hint={s.scaled_out_pct != null ? `${s.scaled_out_pct.toFixed(0)}% scaled out over several sells` : "scaling out"} />
          </>)}
        </div>
        <Table
          dense
          head={["Exited at or above", "Positions"]}
          rows={Object.entries(x.ladder ?? {}).map(([k, v]) => [k, num(v)])}
          empty="No round trip could be priced on both sides."
        />
      </Panel>
    </div>
  );
}

// ------------------------------------------------- funding, relationships --

export function Funding({ chain, f, r }: {
  chain: string; f: Intel["funding"]; r: Intel["relationships"];
}) {
  return (
    <div className="grid two">
      <Panel title="Funding" note={f.note ?? f.why}>
        {f.state === "not_measured" ? (
          <p className="empty">{f.why}</p>
        ) : (
          <Table
            dense
            head={["Direction", "Counterparty", "Transfers", "Amount", "USD",
                   "First", "Last", "What it is"]}
            rows={(f.counterparties ?? []).map((c) => [
              <Badge tone={c.direction === "in" ? "info" : "muted"}>{c.direction}</Badge>,
              <span>
                <WalletLink chain={chain} address={c.wallet} />
                {c.is_exchange && <Badge tone="muted">exchange</Badge>}
                {(c.labels ?? []).map((l) => (
                  <Badge key={l.label} tone="muted" title={`per ${l.source}`}>{l.label}</Badge>
                ))}
              </span>,
              num(c.transfers),
              `${num(c.amount, 2)} ${c.assets.join("/")}`,
              <span title={c.usd_partial ? "Some of these transfers could not be valued" : undefined}>
                <Money value={c.usd} />{c.usd_partial ? <i className="muted"> ~</i> : null}
              </span>,
              `${ago(c.first_seen)} ago`,
              `${ago(c.last_seen)} ago`,
              <span className="muted small">{c.relationship}</span>,
            ])}
            empty="No funding edge recorded."
          />
        )}
      </Panel>
      <Panel title="Relationships" note={r.note}>
        <Table
          dense
          head={["Wallet", "Mechanism", "Strength", "Confidence", "Last seen"]}
          rows={(r.rows ?? []).map((x) => [
            <WalletLink chain={chain} address={x.wallet} />,
            x.kind.replace(/_/g, " "),
            x.score?.toFixed(2) ?? "—",
            <Badge tone={x.confidence === "strong" ? "warn" : "muted"}>{x.confidence}</Badge>,
            x.last_seen ? `${ago(x.last_seen)} ago` : "—",
          ])}
          empty="No observed relationship. Common ownership is never claimed."
        />
        {!!(r.shared_activity ?? []).length && (
          <>
            <h4>Shared activity</h4>
            <Table
              dense
              head={["Wallet", "Tokens in common", "Last seen"]}
              rows={(r.shared_activity ?? []).map((s) => [
                <WalletLink chain={chain} address={s.wallet} />,
                num(s.tokens),
                `${ago(s.last_seen)} ago`,
              ])}
            />
            <p className="muted small">
              Seen on the same tokens. That is shared activity, not ownership —
              a busy launch puts hundreds of unrelated wallets in this table.
            </p>
          </>
        )}
      </Panel>
    </div>
  );
}

// ------------------------------------------------------------------ alerts --

export function AlertHistory({ chain, a, from }: {
  chain: string; a: Intel["alerts"]; from?: string;
}) {
  // The cards it raised as a TRACKED wallet, in this same slot (the layout is
  // the owner's; nothing is added beside it). They live in their own ledger,
  // so this panel told a tracked wallet's page "never been on an alert"
  // while the owner held its BUY card.
  const tr = a.tracked;
  const trRows = tr?.rows ?? [];
  return (
    <Panel
      title="Alert history"
      note={a.note}
      actions={(a.by_type ?? []).map((t) => (
        <Badge key={t.alert_type} tone="muted">{t.alert_type} · {t.n}</Badge>
      ))}
    >
      <h4 className="ta-sub">
        As a tracked wallet{tr ? ` · ${num(tr.total)} card${tr.total === 1 ? "" : "s"}` : ""}
        {tr && tr.total > 0 && <> · <Link to={tr.link}>All in Tracked Alerts →</Link></>}
      </h4>
      {tr === null || tr === undefined
        ? <p className="muted small">Its tracked-wallet cards could not be read.</p>
        : (
          <Table
            dense
            head={["When", "Card", "Token", "Size", "MC", "Room", "Status"]}
            rows={trRows.map((r) => [
              <span title={stamp(r.created_at)}>{ago(r.created_at)} ago</span>,
              <Badge tone={r.group === "entry" ? "ok" : r.group === "exit" ? "bad" : "info"}>
                {r.kind_label}
              </Badge>,
              <TokenLink chain={r.chain} token={r.token} symbol={r.symbol} />,
              r.kind === "multiple" ? <span className="muted">—</span>
                : r.usd === null ? <span className="muted" title="never $0">unpriced</span>
                : usd(r.usd),
              usd(r.mcap_usd),
              r.room_label,
              r.sent ? <Badge tone="ok">Sent</Badge>
                : <span title={r.status}><Badge tone="warn">Not sent</Badge> <span className="muted small">{r.why ?? r.status}</span></span>,
            ])}
            empty="No tracked-wallet card recorded for it. Cards are recorded from this release on."
          />
        )}
      <h4 className="ta-sub">On watched-token alerts</h4>
      <Table
        dense
        head={["When", "Type", "Token", "Bought", "MC at alert", "Signal",
               "Peak", "Outcome"]}
        rows={(a.rows ?? []).map((r) => [
          <Link to={`/admin/alerts/${r.id}${from ? `?from=${encodeURIComponent(from)}` : ""}`}>
            {ago(r.triggered_at)} ago
          </Link>,
          <Badge tone="info">{r.alert_type}</Badge>,
          <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
          <Money value={r.buy_usd} />,
          <Cap value={r.trigger_mcap} basis="the reading taken when the alert fired" />,
          r.signal_score != null ? r.signal_score.toFixed(0) : <span className="muted">—</span>,
          r.peak_roi_pct != null ? pct(r.peak_roi_pct as number) : <span className="muted">not measured</span>,
          r.outcome_pct != null
            ? <span className={(r.outcome_pct as number) >= 0 ? "ok" : "bad"}
                    title={`at ${r.outcome_horizon}`}>{pct(r.outcome_pct as number)}</span>
            : <span className="muted">pending</span>,
        ])}
        empty="No watched-token alert has named this wallet."
      />
    </Panel>
  );
}

// --------------------------------------------------------------- coverage --

// v35. The one control that can spend provider calls from this page, and only
// because a person pressed it: the GETs stay stored reads. The server dedupes,
// so a second press is the same job, not a second backfill.
function BackfillButton({ chain, address }: { chain: string; address: string }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const go = async () => {
    setBusy(true);
    try {
      const r = await api.post<{ state: string; why?: string; requeued?: boolean }>(
        `/wallets/${chain}/${address}/backfill`, {});
      setSaid(r.requeued === false && r.why ? r.why
        : `${r.state.toLowerCase()} — this page fills in as the history arrives`);
    } catch (e) {
      setSaid(`could not queue: ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="muted small">
      <button className="btn small" disabled={busy} onClick={go}
              title="Read this wallet's past from a provider: bounded, one job, priority 1">
        {busy ? "Queueing…" : "Backfill history"}
      </button>{said ? ` ${said}` : ""}
    </span>
  );
}

export function Coverage({ c, chain, address }: {
  c: Intel["coverage"]; chain: string; address: string;
}) {
  return (
    <Panel title="Data coverage" note={c.note}
           actions={<BackfillButton chain={chain} address={address} />}>
      <Table
        dense
        head={["What", "State", "What we actually hold"]}
        rows={Object.entries(c.components ?? {}).map(([k, v]) => [
          <b>{k.replace(/_/g, " ")}</b>,
          <Measured state={v.state} />,
          <span className="muted small">{v.detail}</span>,
        ])}
      />
      <div className="stats tight">
        <Stat label="Last indexed event"
              value={c.last_indexed_event ? `${ago(c.last_indexed_event)} ago` : "—"} />
        <Stat label="Ledger" value={c.ledger_truncated ? "truncated" : "complete"}
              hint={c.ledger_truncated
                ? "this wallet has more trades than one pass reads"
                : "every recorded trade was replayed"} />
        <Stat label="Coverage mode" value={c.coverage_mode.replace(/_/g, " ")} />
      </div>
      {!!(c.gaps ?? []).length && (
        <ul className="gap-list">
          {c.gaps.map((g) => <li key={g}>{g}</li>)}
        </ul>
      )}
    </Panel>
  );
}

// --------------------------------------------------------------- activity --

export function Activity({ chain, a, kind, onKind }: {
  chain: string; a: Intel["activity"]; kind: string; onKind: (k: string) => void;
}) {
  return (
    <Panel
      title="Everything, on one clock"
      note="Trades, transfers, funding and alerts together."
      actions={
        <select value={kind} onChange={(e) => onKind(e.target.value)}
                aria-label="Filter activity">
          <option value="">every kind</option>
          {ACTIVITY_KINDS.map((k) => (
            <option key={k} value={k}>{k.toLowerCase()}</option>
          ))}
        </select>
      }
    >
      <ul className="timeline">
        {(a.rows ?? []).map((e: ActivityRow, i) => (
          <li key={i} className={e.kind.toLowerCase()}>
            <span className="t-when" title={stamp(e.ts)}>{ago(e.ts)} ago</span>
            <span className="t-kind">{e.kind.toLowerCase()}</span>
            {e.token ? (
              <TokenLink chain={chain} token={e.token} symbol={e.symbol} />
            ) : e.symbol ? <span>{e.symbol}</span> : null}
            {e.amount != null && <span className="muted">{num(e.amount, 0)}</span>}
            {e.usd != null && <span>{usd(e.usd)}</span>}
            <span className="muted">{e.detail}</span>
            {e.counterparty && <WalletLink chain={chain} address={e.counterparty} />}
            {e.alert_id ? <Link to={`/admin/alerts/${e.alert_id}`}>open alert</Link> : null}
          </li>
        ))}
        {!(a.rows ?? []).length && (
          <li className="empty">Nothing recorded for this wallet yet.</li>
        )}
      </ul>
    </Panel>
  );
}

function share(l: { value: number | null; why: string; sample: number }) {
  return l.value == null
    ? <span className="muted" title={l.why}>{l.why || "not measured"}</span>
    : <span>{(l.value * 100).toFixed(0)}% <span className="muted">of {l.sample}</span></span>;
}

/** Part 24: how it trades, beside the entry/exit behaviour. No score. */
export function WalletDNAPanel({ d }: { d?: import("../lib/walletintel").WalletDNA }) {
  if (!d) return null;
  return (
    <Panel title="Wallet DNA" note={d.note}>
      <div className="stats tight">
        <Stat label="Builds positions (DCA)" value={share(d.dca_share)}
              hint="share of positions bought in more than one buy" />
        <Stat label="Sells in parts" value={share(d.partial_exit_share)}
              hint="of positions it has sold from, the share still partly held" />
        <Stat label="Re-entries" value={num(d.reentries.value)}
              hint="buys of a token after selling out of it" />
        <Stat label="Concentration"
              value={d.concentration.value == null
                ? <span className="muted">{d.concentration.why}</span>
                : `${(d.concentration.value * 100).toFixed(0)}% in one`}
              hint="largest open position's cost over all open cost" />
        <Stat label="Recent activity"
              value={`${num(d.recent.trades_7d)} / ${num(d.recent.trades_30d)}`}
              hint="trades in the last 7 / 30 days" />
        <Stat label="Chains" value={d.chains.map((c) => `${c.chain} ${c.trades}`).join(" · ") || "—"} />
        <Stat label="Funding"
              value={d.funding.edges
                ? `${num(d.funding.edges)} in · ${num(d.funding.from_exchange)} from exchanges`
                : <span className="muted">no funding recorded</span>} />
        <Stat label="Launchpads" value={<span className="muted">{d.launchpads.why}</span>} />
      </div>
    </Panel>
  );
}

/** Part 25: the latest activity against its own baseline. */
export function BehaviourChangePanel({ b }: { b?: import("../lib/walletintel").BehaviourChange }) {
  if (!b) return null;
  return (
    <Panel title="Behaviour change" note={b.note}>
      {b.changes.length ? (
        <Table
          dense
          head={["What changed", "Baseline", "Now", "Deviation", "Sample", "When"]}
          rows={b.changes.map((c) => [
            c.kind, c.baseline, c.current, <b key="d">{c.deviation}</b>,
            num(c.sample), `${ago(c.ts)} ago`,
          ])}
        />
      ) : (
        <p className="muted">{b.why}</p>
      )}
    </Panel>
  );
}

/** Part 27: repeated timing, labelled as an observed pattern -- nothing more. */
export function LeaderFollowerPanel({ chain, l }: {
  chain: string; l?: import("../lib/walletintel").LeaderFollower;
}) {
  if (!l) return null;
  const rows = [
    ...l.followers.map((r) => ({ ...r, dir: "follows it" })),
    ...l.leaders.map((r) => ({ ...r, dir: "it follows" })),
  ];
  return (
    <Panel title="Leader / follower" note={l.note}>
      <Table
        dense
        head={["Wallet", "Pattern", "Shared tokens", "Median delay", "Consistency"]}
        rows={rows.map((r) => [
          <WalletLink key="w" chain={chain} address={r.wallet} from="Leader/follower" />,
          <span key="p">{r.dir} <span className="muted">· observed</span></span>,
          num(r.shared_tokens), dur(r.median_delay_s),
          r.consistency != null ? `${(r.consistency * 100).toFixed(0)}%` : "—",
        ])}
        empty={`No wallet repeated the timing on ${l.min_shared}+ of the ${l.tokens_examined} tokens examined.`}
      />
    </Panel>
  );
}



/**
 * P&L for a period or a custom range (.171). One summary instead of a grid of
 * cards plus an eight-row table: the known figures are shown, and what the
 * ledger cannot measure is said once, in a sentence.
 */
export function PnlPanel({ chain, address, p, horizon, onHorizon }: {
  chain: string; address: string; p: Intel["performance"];
  horizon: string; onHorizon: (h: string) => void;
}) {
  const [custom, setCustom] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [win, setWin] = useState<import("../lib/walletintel").PnlWindow | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    if (!from) return;
    setBusy(true); setErr(null);
    try {
      const q = new URLSearchParams({ since: String(Math.floor(new Date(from).getTime() / 1000)) });
      if (to) q.set("until", String(Math.floor(new Date(to).getTime() / 1000) + 86399));
      setWin(await api.get(`/wallets/${chain}/${address}/pnl?${q}`));
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const h = p.horizons?.[horizon];
  const view = custom && win ? {
    realised: win.realised_usd, unrealised: win.unrealised_usd, total: win.total_pnl_usd,
    volume: win.volume_usd, buys: win.buys, sells: win.sells, graded: win.graded_sells,
    ungraded: win.ungraded_sells, proceeds: win.proceeds_usd, capital: win.capital_usd,
    winRate: win.win_rate, best: win.best_exit, worst: win.worst_exit,
    unrealisedWhy: win.unrealised_why, state: "measured", why: "",
  } : h ? {
    realised: h.realised_usd, unrealised: h.unrealised_usd, total: h.total_pnl_usd,
    volume: h.volume_usd, buys: h.buys, sells: h.sells, graded: h.graded_sells ?? 0,
    ungraded: (h.sells ?? 0) - (h.graded_sells ?? 0), proceeds: null, capital: null,
    winRate: h.win_rate,
    best: h.best_trade ? { token: h.best_trade.token, symbol: h.best_trade.symbol, usd: h.best_trade.usd, ts: h.best_trade.ts } : null,
    worst: h.worst_trade ? { token: h.worst_trade.token, symbol: h.worst_trade.symbol, usd: h.worst_trade.usd, ts: h.worst_trade.ts } : null,
    unrealisedWhy: "", state: h.state, why: h.why,
  } : null;
  const box = (label: string, v: React.ReactNode, hint?: string) => (
    <div className="fin-big"><span className="fin-label">{label}</span>
      <span className="fin-value">{v}</span>{hint && <span className="muted small">{hint}</span>}</div>
  );
  return (
    <Panel title="P&L" note={p.note}
           actions={
             <span className="tabs">
               {HORIZONS.map((x) => (
                 <button key={x} className={!custom && x === horizon ? "active" : ""}
                         onClick={() => { setCustom(false); onHorizon(x); }}>{x.toUpperCase()}</button>
               ))}
               <button className={custom ? "active" : ""} onClick={() => setCustom(true)}>Custom</button>
             </span>
           }>
      {custom && (
        <div className="filters" style={{ marginBottom: 10 }}>
          <label>From</label>
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
          <label>To</label>
          <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
          <button className="primary" disabled={!from || busy} onClick={run}>
            {busy ? "working…" : "Show P&L"}
          </button>
          <span className="muted small">leave “To” empty for up to now</span>
          {err && <span className="bad small">{err}</span>}
        </div>
      )}
      {!view ? (
        <p className="muted">{custom ? "Pick a date range and press Show P&L." : "No figures for this period."}</p>
      ) : (
        <>
          {/* Every reason the server wrote, not only the refusal (.201).
              `horizons` writes a `why` for three states: the refusal, "no
              recorded trade in this period", and -- the one that answers the
              report "it shows same data for 30d, 90d" -- "the wallet's whole
              history was read, it is N days old, so this period covers all of
              it". The last two were computed, shipped and dropped here, so
              every window looked identically broken with nothing saying why. */}
          {view.why && <div className="gap-note">{view.why}</div>}
          <div className="fin-hero">
            {box("Total P&L", <Money value={view.total} tone missing="needs a known cost" />)}
            {/* A coverage hint needs something to cover: "0 of 0 sells with
                a known cost" beside the words "no sells" reads as a broken
                denominator rather than as nothing having been sold (.201). */}
            {box("Realised", view.realised != null ? <Money value={view.realised} tone />
                   : <span className="muted small">{view.sells ? "cost of the sold tokens unknown" : "no sells"}</span>,
                 view.sells ? `${num(view.graded)} of ${num(view.sells)} sells with a known cost` : undefined)}
            {/* Said on the figure, not only in the panel subtitle: this is
                what the open bags are worth NOW, so it does not move when the
                window does -- half of why two windows look identical. */}
            {box("Unrealised", view.unrealised != null ? <Money value={view.unrealised} tone />
                   : <span className="muted small">{view.unrealisedWhy || "no open position with cost and price"}</span>,
                 view.unrealised != null ? "open bags, valued now" : undefined)}
            {box("Trades", `${num(view.buys)} / ${num(view.sells)}`, "buys / sells")}
          </div>
          <div className="fin-line">
            <span className="fin-kv"><span className="muted">Volume</span> <b>{view.volume != null ? usd(view.volume) : "unpriced"}</b></span>
            {view.capital != null && <span className="fin-kv"><span className="muted">Bought</span> <b>{usd(view.capital)}</b></span>}
            {view.proceeds != null && <span className="fin-kv"><span className="muted">Sold for</span> <b>{usd(view.proceeds)}</b></span>}
            <span className="fin-kv"><span className="muted">Win rate</span> <b>{view.winRate != null ? `${view.winRate.toFixed(0)}%` : view.graded ? "—" : "no graded exits"}</b>
              {view.winRate != null && <span className="muted small"> of {num(view.graded)}</span>}</span>
            {view.best && <span className="fin-kv"><span className="muted">Best exit</span> <b className="ok">{usd(view.best.usd)}</b> {view.best.symbol ?? ""}</span>}
            {view.worst && !(view.best && view.best.token === view.worst.token && view.best.usd === view.worst.usd) && (
              <span className="fin-kv"><span className="muted">Worst exit</span> <b className={(view.worst.usd ?? 0) >= 0 ? "ok" : "bad"}>{usd(view.worst.usd)}</b> {view.worst.symbol ?? ""}</span>)}
          </div>
          {view.ungraded > 0 && (
            <p className="muted small">
              {num(view.ungraded)} sell{view.ungraded === 1 ? "" : "s"} came from tokens whose buy RayTrack never
              saw, so {view.ungraded === 1 ? "its" : "their"} profit is unknown — counted as proceeds, not P&amp;L.
            </p>
          )}
        </>
      )}
    </Panel>
  );
}

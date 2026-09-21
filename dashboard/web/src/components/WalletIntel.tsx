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

import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import {
  Badge, Copy, DataState, Panel, Stat, Table, TokenLink, WalletLink,
  ago, explorer, num, pct, short, stamp, usd,
} from "../lib/ui";
import { LineChart } from "../lib/charts";
import {
  ACTIVITY_KINDS, HEADLINE_HORIZONS, HORIZONS, stateOf,
  type ActivityRow, type FoundContext, type Holding, type HorizonRow,
  type Intel, type OutcomeRow, type ReplayRow, type TokenRow, type TradeRow,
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
  const word = s === "insufficient" ? "insufficient data"
    : s === "not_measured" ? "not measured" : s;
  return <Badge tone={tone} title={why}>{word}</Badge>;
}

/** A price with its age — never a bare number pretending to be current. */
export function PriceAge({ state, age, source }: {
  state: string; age?: number | null; source?: string | null;
}) {
  const s = stateOf(state);
  if (s === "live") {
    return <span className="muted small" title={source ?? undefined}>
      read {age != null ? `${age}s` : "just now"} ago
    </span>;
  }
  return <DataState state={s} note={
    s === "stale"
      ? `The last stored reading is ${age != null ? dur(age) : "old"} old. Shown with its age rather than as a current price.`
      : "No stored price for this token, so it cannot be valued. This is not a value of zero."
  } />;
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
  return (
    <span title={basis ?? undefined} className={kind === "derived" ? "derived" : ""}>
      {usd(value)}
      {kind === "derived" && <i className="muted"> ~</i>}
    </span>
  );
}

// ------------------------------------------------------------ found because --

export function FoundBecause({ chain, d, onReplay }: {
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
            have been reached by address, from a holder list, or from a
            deployment — which is why the page below is mostly empty rather
            than a judgement about the wallet.
          </p>
        </div>
      </Panel>
    );
  }
  const same = latest && latest.detected_at === f.detected_at;
  return (
    <Panel title="Found because"
           note="The first sighting, exactly as it was recorded."
           actions={from.label ? (
             <Badge tone="info" title={from.source}>
               opened from {from.label}
             </Badge>
           ) : undefined}>
      <div className="found-grid">
        <Evidence f={f} chain={chain} onReplay={onReplay} />
        {!same && latest && (
          <div className="found-latest">
            <h4>Most recently seen</h4>
            <Evidence f={latest} chain={chain} compact onReplay={onReplay} />
          </div>
        )}
      </div>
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
  );
}

function Evidence({ f, chain, compact, onReplay }: {
  f: FoundContext; chain: string; compact?: boolean;
  onReplay?: (token: string) => void;
}) {
  const tx = f.tx_hash ? explorer(chain, "tx", f.tx_hash) : null;
  return (
    <div className={compact ? "evidence compact" : "evidence"}>
      <div className="evidence-head">
        <Badge tone="warn">{(f.signal ?? f.found_from_type ?? "sighting")
          .replace(/_/g, " ").toLowerCase()}</Badge>
        {f.action && <Badge tone="info">{f.action}</Badge>}
        {f.token && <TokenLink chain={chain} token={f.token} symbol={f.symbol} />}
        {f.detected_at && <span className="muted">{ago(f.detected_at)} ago</span>}
        {f.signal_score != null && (
          <span className="ok">signal {f.signal_score.toFixed(0)}</span>
        )}
      </div>
      <div className="evidence-figures">
        <Stat label="Capital" value={<Money value={f.capital_usd} missing="the buy could not be priced" />} />
        <Stat label="Amount" value={f.amount != null ? num(f.amount) : "—"}
              hint={f.symbol ? `tokens of ${f.symbol}` : "tokens"} />
        <Stat label="Entry price"
              value={f.entry_price_usd != null
                ? `$${f.entry_price_usd.toPrecision(3)}` : "—"} />
        <Stat label="Entry MC"
              value={<Cap value={f.entry_mcap} basis={f.entry_mcap_basis} />}
              hint={f.entry_mcap_basis ?? undefined} />
        <Stat label="Liquidity" value={<Money value={f.entry_liquidity} missing="not read at the time" />} />
        {f.worth_usd != null && (
          <Stat label="Wallet worth then" value={usd(f.worth_usd)}
                hint={f.worth_kind === "floor" ? "at least — a floor, not a total" : (f.worth_kind ?? undefined)} />
        )}
      </div>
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
          {onReplay && (
            <button className="ghost tiny" onClick={() => onReplay(f.token!)}>
              Replay this position
            </button>
          )}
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
  return (
    <Panel
      title="Financial snapshot"
      note={f.holding_note}
      actions={
        <Badge tone={f.holding_verified ? "ok" : "warn"}
               title={f.holding_note}>
          {f.holding_verified ? "exits visible" : "buys only"}
        </Badge>
      }
    >
      <div className="stats">
        <Stat label="Portfolio (last read)" big
              value={p.usd_total != null ? usd(p.usd_total)
                : p.floor_usd != null ? `at least ${usd(p.floor_usd)}`
                : <DataState state={stateOf(p.state)} note={p.why} />}
              hint={p.read_at ? `read ${ago(p.read_at)} ago · ${num(p.position_count ?? null)} holdings`
                : "no portfolio read stored"} />
        <Stat label="Ledger value" big
              value={<Money value={f.value_usd} state="not_measured"
                            missing="no open position could be valued from a stored price" />}
              hint={`${num(f.valued_positions)} valued · ${num(f.unvalued_positions)} unpriced`} />
        <Stat label="Cost basis (open)" value={<Money value={f.cost_basis_usd} />}
              hint="what the open positions were bought for" />
        <Stat label="Realised PnL" big
              value={<Money value={f.realised_usd} tone
                            missing="no sell of this wallet has been recorded" />}
              hint={`${num(f.sells)} sells recorded`} />
        <Stat label={f.unrealised_label ?? "Unrealised PnL"} big
              value={<Money value={f.unrealised_usd} tone
                            missing="no open position could be valued" />}
              hint={f.holding_verified ? "against what is left of the cost"
                : "if the wallet still holds — sells are not visible"} />
        <Stat label="Total PnL" big
              value={<Money value={f.total_pnl_usd} tone />}
              hint="realised plus unrealised, where both are known" />
        {/* v36: what the wallet HOLDS (its balances) first, and the ledger's
            own count beside it -- a bare "0 open positions" above a list of
            nine real holdings was the disconnect this release fixes. */}
        <Stat label={f.holdings?.source === "balances" ? "Held now" : "Open positions"}
              value={num(f.holdings?.source === "balances"
                ? f.holdings?.counts?.held ?? null : f.open_positions)}
              hint={f.holdings?.source === "balances"
                ? `${num(f.open_positions)} ledger positions · ${num(f.holdings?.counts?.cost_unknown ?? null)} cost unknown`
                : `${num(f.closed_positions)} closed · ${num(f.tokens)} tokens`} />
        <Stat label="Trades" value={num(f.trades)}
              hint={`${num(f.buys)} buys / ${num(f.sells)} sells · ${num(f.priced_trades)} priced`} />
      </div>
      {f.unbacked_proceeds_usd ? (
        <p className="muted small">
          {usd(f.unbacked_proceeds_usd)} came back from tokens whose cost was
          never known — proceeds, deliberately not counted as profit. See
          airdrops and inflows.
        </p>
      ) : null}
      {f.reported && (
        <div className="reported">
          <h4>
            Reported by {f.reported.source}
            <span className="muted small"> · {f.reported.period} · read {ago(f.reported.read_at)} ago</span>
          </h4>
          <div className="stats tight">
            <Stat label="Realised" value={<Money value={f.reported.realised_usd} tone />} />
            <Stat label="Unrealised" value={<Money value={f.reported.unrealised_usd} tone />} />
            <Stat label="Net" value={<Money value={f.reported.net_usd} tone />} />
            <Stat label="Win rate"
                  value={f.reported.win_rate != null ? `${f.reported.win_rate.toFixed(0)}%` : "—"}
                  hint={`over ${num(f.reported.tokens)} tokens`} />
            <Stat label="Avg hold" value={dur(f.reported.avg_hold_seconds)} />
          </div>
          <p className="muted small">{f.reported.note}</p>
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

export function TopHoldings({ chain, h, onReplay }: {
  chain: string; h: Intel["holdings"]; onReplay: (t: string) => void;
}) {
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
    <Panel title="Top 5 holdings" note={h.note}>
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
              <div><dt>Unrealised</dt><dd><Money value={r.unrealised_usd} tone /></dd></div>
              <div><dt>ROI</dt><dd>{r.roi_pct != null ? pct(r.roi_pct) : "—"}</dd></div>
              <div><dt>Cost</dt><dd><Money value={r.cost_basis_usd} /></dd></div>
              <div><dt>Avg entry</dt><dd>
                {r.avg_entry_usd != null ? `$${r.avg_entry_usd.toPrecision(3)}` : "—"}
              </dd></div>
              <div><dt>Price</dt><dd>
                {r.price_usd != null ? `$${r.price_usd.toPrecision(3)}` : "—"}
              </dd></div>
              <div><dt>Entry MC</dt><dd>
                <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} />
              </dd></div>
              <div><dt>MC now</dt><dd><Cap value={r.mcap_usd} basis="latest stored reading" /></dd></div>
              <div><dt>Age</dt><dd>{dur(r.age_seconds)}</dd></div>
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
                <button className="ghost tiny" onClick={() => onReplay(r.token!)}>
                  Replay
                </button>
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
          head={["Token", "Capital", "Realised", "ROI", "Held", "Entry MC",
                 "Exit MC", "Buys", "Sells"]}
          onRow={(i) => onReplay(p.closed[i].token)}
          rows={(p.closed ?? []).map((r) => [
            <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
            <Money value={r.invested_usd} />,
            <Money value={r.realised_usd} tone state={r.realised_state}
                   missing="no sell of this position could be priced" />,
            r.roi_pct != null ? pct(r.roi_pct) : "—",
            dur(r.hold_seconds),
            <Cap value={r.entry_mcap} basis="reading recorded at the buy" />,
            <Cap value={r.exit_mcap} basis="reading recorded at the sell" />,
            num(r.buys), num(r.sells),
          ])}
          empty="No position has closed."
        />
      </Panel>
    </div>
  );
}

// ------------------------------------------------------------- the results --

export function Outcomes({ chain, o, order, onOrder, onReplay }: {
  chain: string; o: Intel["outcomes"]; order: string;
  onOrder: (v: string) => void; onReplay: (t: string) => void;
}) {
  const table = (rows: OutcomeRow[], empty: string) => (
    <Table
      dense
      head={["Token", "Capital", "Realised", "ROI", "Entry MC", "Peak MC",
             "Exit MC", "Held", "Buys", "Sells"]}
      onRow={(i) => onReplay(rows[i].token)}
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
        <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} />,
        <Cap value={r.peak_mcap} basis={r.peak_mcap_note ?? undefined} />,
        <Cap value={r.exit_mcap} basis="reading recorded at the sell" />,
        dur(r.hold_seconds), num(r.buys), num(r.sells),
      ])}
      empty={empty}
    />
  );
  return (
    <Panel
      title="Top wins and losses"
      note={o.note}
      actions={
        <span className="tabs">
          {[["pnl", "By PnL"], ["roi", "By ROI"], ["capital", "By capital"]].map(([v, l]) => (
            <button key={v} className={order === v ? "active" : ""}
                    onClick={() => onOrder(v)}>{l}</button>
          ))}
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
          r.status === "CLOSED"
            ? <span className="muted" title="Nothing is held, so there is nothing to mark">—</span>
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

export function Replay({ chain, r, onClose }: {
  chain: string; r: NonNullable<Intel["replay"]>; onClose: () => void;
}) {
  if (!r.ok) {
    return (
      <Panel title="Trade replay">
        <p className="empty">{r.reason ?? "Nothing recorded for that token."}</p>
      </Panel>
    );
  }
  return (
    <Panel
      title="Trade replay"
      note={r.note}
      actions={<button className="ghost tiny" onClick={onClose}>close</button>}
    >
      <div className="stats tight">
        <Stat label="Token" value={<TokenLink chain={chain} token={r.token} symbol={r.symbol} />} />
        <Stat label="Invested" value={<Money value={r.invested_usd} />} />
        <Stat label="Realised" value={<Money value={r.realised_usd} tone />} />
        <Stat label="Unrealised" value={<Money value={r.unrealised_usd} tone
                                               state={r.price_state} />} />
        <Stat label="Avg entry"
              value={r.avg_entry_usd != null ? `$${r.avg_entry_usd.toPrecision(3)}` : "—"} />
        <Stat label="Avg exit"
              value={r.avg_exit_usd != null ? `$${r.avg_exit_usd.toPrecision(3)}` : "—"} />
        <Stat label="Still open" value={r.open ? "yes" : "no"}
              hint={r.open ? `${num(r.qty)} tokens` : undefined} />
      </div>
      <ol className="replay">
        {(r.rows ?? []).map((e: ReplayRow, i) => (
          <li key={i} className={e.side}>
            <span className="replay-phase">{e.phase}</span>
            <span className="replay-when" title={stamp(e.ts)}>{ago(e.ts)} ago</span>
            <span className="replay-qty">{num(e.qty, e.qty < 10 ? 4 : 0)}</span>
            <span className="replay-usd"><Money value={e.usd} /></span>
            <span className="replay-price">
              {e.price_usd != null ? `$${e.price_usd.toPrecision(3)}` : "—"}
            </span>
            <span className="replay-mc"><Cap value={e.mcap_usd} basis={e.mcap_basis} /></span>
            <span className="replay-left">
              holds {num(e.position_after, e.position_after < 10 ? 4 : 0)}
            </span>
            <span className="replay-inv">invested {usd(e.invested_to_date)}</span>
            {e.realised_here != null && (
              <span className={e.realised_here >= 0 ? "ok" : "bad"}>
                realised {usd(e.realised_here)}
              </span>
            )}
          </li>
        ))}
      </ol>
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
           g.first_transaction_basis ?? "not read"],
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
          {g.reactivation?.token ? (
            <>
              <TokenLink chain={chain} token={g.reactivation.token}
                         symbol={g.reactivation.symbol} />{" "}
              {usd(g.reactivation.buy_usd)}
            </>
          ) : "—"}
        </span>
      </div>
      <div className="stats tight">
        <Stat label="Its usual gap" value={dur(g.median_gap_seconds)}
              hint="median between this wallet's own wakings" />
        <Stat label="Its longest gap" value={dur(g.max_gap_seconds)} />
        <Stat label="Ratio" value={g.gap_ratio != null ? `${Number(g.gap_ratio).toFixed(1)}×` : "—"}
              hint="this silence against its own median" />
        <Stat label="Confidence"
              value={g.confidence != null ? `${(Number(g.confidence) * 100).toFixed(0)}%` : "—"} />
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
              ...(g.during_funding ?? []).map((f: any) => [
                stamp(f.ts), "funding",
                <span>
                  {f.dst === d.address ? "in from " : "out to "}
                  <WalletLink chain={chain} address={f.dst === d.address ? f.src : f.dst} />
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
        </>
      )}
    </Panel>
  );
}

// -------------------------------------------------------------- behaviour --

export function Behaviour({ b }: { b: Intel["behaviour"] }) {
  const e = b.entry, x = b.exit;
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
        </div>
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

// ----------------------------------------------------- deployments, alerts --

export function Deployments({ chain, d }: { chain: string; d: Intel["deployments"] }) {
  return (
    <Panel title="Deployments" note={d.note}>
      <Table
        dense
        head={["Token", "Role", "Launchpad", "Deployed", "Outcome", "Signal",
               "Tradeability", "Risk", "Cards"]}
        rows={(d.rows ?? []).map((r) => [
          <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
          (r.roles ?? []).length
            ? (r.roles ?? []).map((role) => (
                <span key={role}>{" "}<Badge tone="info">{role}</Badge></span>))
            : <span className="muted">—</span>,
          r.protocol ?? <span className="muted">not attributed</span>,
          `${ago((r.deployed_at ?? r.detected_at) as number)} ago`,
          r.disposition ?? <span className="muted">—</span>,
          r.score != null ? r.score.toFixed(0) : <span className="muted">—</span>,
          (r.tradeability ?? "not checked").replace(/_/g, " ").toLowerCase(),
          r.risk_level ?? <span className="muted">not checked</span>,
          num(r.alerts_sent),
        ])}
        empty="The deployment detector has never resolved this wallet as a deployer."
      />
    </Panel>
  );
}

export function AlertHistory({ chain, a, from }: {
  chain: string; a: Intel["alerts"]; from?: string;
}) {
  return (
    <Panel
      title="Alert history"
      note={a.note}
      actions={(a.by_type ?? []).map((t) => (
        <Badge key={t.alert_type} tone="muted">{t.alert_type} · {t.n}</Badge>
      ))}
    >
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
        empty="This wallet has never been on an alert."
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
      note="Trades, transfers, funding, alerts and deployments together."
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

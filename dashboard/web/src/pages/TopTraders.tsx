// Top Traders (master spec section 6): a token's best HISTORICAL traders.
//
// Not the holder list. The wallets that made the most on a token usually
// SOLD, which is exactly what a holder list cannot show. The server walks the
// token's own on-chain history (bounded, and the coverage says how much) and
// ranks every wallet by realised P&L ON THIS TOKEN. The 30 are a candidate
// pool for the wallet pipeline, not 30 good wallets: each one's quality
// columns come from its own ledger, and say nothing until the ledger has it.
//
// The POST starts a walk and returns a run id; this page polls the stored
// run. The GET never calls a provider, so polling costs nothing upstream.

import { useEffect, useState } from "react";
import { Column, DataTable } from "../components/DataTable";
import { ApiError, api, download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Freshly, Panel, StaleNote, Stat, WalletLink, ago, num, pct, price, stamp, usd } from "../lib/ui";
import { useUrlNumber } from "../lib/urlstate";

interface Row {
  rank: number;
  wallet: string;
  realised_usd: number | null;
  return_pct: number | null;
  invested_usd: number | null;
  proceeds_usd: number | null;
  unbacked_proceeds_usd: number | null;
  avg_entry_usd: number | null;
  avg_exit_usd: number | null;
  buys: number;
  sells: number;
  trades: number;
  first_ts: number | null;
  last_ts: number | null;
  hold_seconds: number | null;
  still_holding: boolean;
  status: string;
  best_trade_usd: number | null;
  worst_trade_usd: number | null;
  priced_trades: number;
  confidence: string;
  unbacked_sells: number;
  backfill_state?: string | null;
  in_ledger?: boolean;
  ledger_trades?: number;
  evidence_state?: string | null;
  trader_quality?: string | null;
  concerns?: string[];
  characteristics?: string[];
  behaviour?: string | null;
  signal_quality?: string | null;
  wallet_data_confidence?: string | null;
}

interface Coverage {
  signature_calls: number;
  signature_call_budget: number;
  signatures_seen: number;
  transactions_read: number;
  unread_transactions: number;
  parse_calls: number;
  reached_start: boolean;
  more_history: boolean;
  complete: boolean;
  stopped: string | null;
  newest_ts: number | null;
  oldest_ts: number | null;
  slices: { which: string; signatures: number; from_ts: number | null; to_ts: number | null }[];
  trades?: number;
  unpriced_trades?: number;
  traders?: number;
}

interface Run {
  run_id: number;
  chain: string;
  token: string;
  symbol: string | null;
  status: string;
  state: string | null;
  why: string | null;
  started_at: number | null;
  finished_at: number | null;
  coverage: Coverage | null;
  rows: Row[];
  candidates: number;
  candidate_cap: number;
  measured: number | null;
  unmeasured: number | null;
  excluded_count: number | null;
  queued: number | null;
  note: string;
}

interface RunList {
  runs: { id: number; chain: string; token: string; symbol: string | null;
          status: string; started_at: number; qualified: number;
          analysed: number; error: string | null }[];
  total: number;
}

function hold(s: number | null | undefined): string {
  if (s == null) return "—";
  if (s >= 86400) return `${Math.round(s / 86400)}d`;
  if (s >= 3600) return `${Math.round(s / 3600)}h`;
  return `${Math.max(1, Math.round(s / 60))}m`;
}

function word(v: string | null | undefined): string {
  return v ? v.replace(/_/g, " ").toLowerCase() : "";
}

/** A money cell: green/red, or the reason it is blank. */
function Money({ v, why }: { v: number | null; why: string }) {
  if (v == null) return <span className="muted">{why}</span>;
  return <span className={v >= 0 ? "ok" : "bad"}>{usd(v)}</span>;
}

export default function TopTraders() {
  const [runId, setRunId] = useUrlNumber("run", 0);
  const [ca, setCa] = useState("");
  const [fresh, setFresh] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runs = useLive<RunList>("/toptraders/runs?limit=15", {
    interval: REFRESH.slow,
    // Without this the Body's "No top-traders walk has run yet." could never
    // show: an empty list was drawn as an empty table instead.
    isEmpty: (d) => !(d as RunList).runs?.length,
  });
  // Polls quickly only while the walk is running; a finished run is read once
  // and then on the slow tier (its quality columns move as backfills land).
  const [running, setRunning] = useState(false);
  const live = useLive<Run>(`/toptraders/runs/${runId}`, {
    skip: !runId,
    interval: running ? REFRESH.live : REFRESH.slow,
  });
  const isRunning = live.data?.status === "running";
  useEffect(() => { setRunning(isRunning); }, [isRunning]);
  const [exportError, setExportError] = useState<string | null>(null);
  const exportAs = async (fmt: "xlsx" | "csv") => {
    setExportError(null);
    try {
      await download(`/toptraders/runs/${runId}/export?fmt=${fmt}`);
    } catch (e) {
      setExportError(e instanceof ApiError ? e.message : String(e));
    }
  };

  async function start() {
    const token = ca.trim();
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.post<{ run_id: number }>("/toptraders/runs", { token, fresh });
      setRunId(res.run_id);
      runs.reload?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const d = live.data;
  const chain = d?.chain ?? "solana";
  const columns: Column<Row>[] = [
    { key: "rank", label: "#", align: "right", sort: (r) => r.rank, cell: (r) => r.rank },
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => <WalletLink chain={chain} address={r.wallet} from="Top Traders" /> },
    { key: "realised", label: "Realised on token", align: "right", sort: (r) => r.realised_usd,
      hint: "Realised P&L on this token only, over the priced share of each sale.",
      cell: (r) => <b><Money v={r.realised_usd} why="not measured" /></b> },
    { key: "return", label: "Return", align: "right", sort: (r) => r.return_pct,
      hint: "Realised P&L over the cost the priced sales took out of the bag.",
      cell: (r) => (r.return_pct == null ? <span className="muted">—</span> : pct(r.return_pct)) },
    { key: "trades", label: "Trades", align: "right", sort: (r) => r.trades,
      cell: (r) => <span>{num(r.trades)} <span className="muted">{r.buys}b/{r.sells}s</span></span> },
    { key: "size", label: "Bought", align: "right", sort: (r) => r.invested_usd,
      hint: "Cost of the priced buys on this token.",
      cell: (r) => <Money v={r.invested_usd} why="unpriced" /> },
    { key: "entry", label: "Entry / exit", align: "right",
      cell: (r) => <span className="mono">{r.avg_entry_usd == null ? "—" : price(r.avg_entry_usd)} / {r.avg_exit_usd == null ? "—" : price(r.avg_exit_usd)}</span> },
    { key: "hold", label: "Held", align: "right", sort: (r) => r.hold_seconds,
      cell: (r) => (r.still_holding
        ? <span className="muted">since {r.first_ts ? `${ago(r.first_ts)} ago` : "—"}</span>
        : hold(r.hold_seconds)) },
    { key: "status", label: "Position",
      cell: (r) => (r.still_holding
        ? <Badge tone="warn" title="Within the transactions read">holding</Badge>
        : <Badge tone="ok" title="Within the transactions read">sold out</Badge>) },
    { key: "best", label: "Best / worst sale", align: "right",
      cell: (r) => <span><Money v={r.best_trade_usd} why="—" /> / <Money v={r.worst_trade_usd} why="—" /></span> },
    { key: "conf", label: "Priced", align: "right", sort: (r) => r.priced_trades / Math.max(1, r.trades),
      hint: "How many of its trades on this token carried a price. Unpriced is never counted as $0.",
      cell: (r) => (
        <span title={r.unbacked_sells ? "Sold more than the read window shows it buying: bought earlier, or received by transfer" : undefined}>
          {r.priced_trades}/{r.trades}{r.unbacked_sells ? <sup>*</sup> : null}
        </span>) },
    // The wallet's OWN verdicts, from its ledger -- kept apart from the
    // on-token ranking on purpose. Blank until the ledger has its trades.
    { key: "evidence", label: "Evidence", sort: (r) => r.evidence_state ?? null,
      cell: (r) => (r.in_ledger
        ? word(r.evidence_state)
        : <span className="muted">not in ledger yet</span>) },
    { key: "quality", label: "Quality",
      cell: (r) => (r.in_ledger ? word(r.trader_quality) : <span className="muted">—</span>) },
    { key: "concerns", label: "Concerns",
      cell: (r) => (r.in_ledger && r.concerns?.length
        ? r.concerns.map((c) => <Badge key={c} tone="bad">{word(c)}</Badge>)
        : <span className="muted">—</span>) },
    { key: "behaviour", label: "Behaviour",
      cell: (r) => (r.in_ledger ? word(r.behaviour) : <span className="muted">—</span>) },
    { key: "history", label: "History read",
      hint: "The wallet's own backfill, queued at the discovery priority.",
      cell: (r) => (r.backfill_state ? word(r.backfill_state) : <span className="muted">not queued</span>) },
  ];

  const cov = d?.coverage;
  return (
    <>
      <div className="page-head">
        <h1>Top Traders from Plays</h1>
        <span className="sub">
          A token's best historical traders by realised P&amp;L on it — sold out or still
          holding. Not its holders, and not a verdict on the wallets: each one's own
          evidence comes from its ledger.
        </span>
        <span className="spacer" />
        {runId ? <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} /> : null}
      </div>
      {/* A failed refresh keeps the last good read on screen; this says so
          above it, for the open run and for the list of walks. */}
      <StaleNote reads={[...(runId ? [{ what: "this run", ...live }] : []),
                         { what: "the recent walks", ...runs }]} />

      <Panel
        title="Walk a token"
        note="Solana only: no free source lists a token's past swaps on the EVM chains, so they are refused with that reason rather than answered with a guess."
      >
        <div className="discover-input">
          <input
            value={ca}
            aria-label="Token contract address"
            placeholder="Paste a Solana token address to rank its historical traders"
            onChange={(e) => setCa(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") start(); }}
          />
          <label className="check" title="A token walked in the last 30 minutes is shown from the store unless this is ticked">
            <input type="checkbox" checked={fresh} onChange={(e) => setFresh(e.target.checked)} />
            Walk again
          </label>
          <button
            className="primary"
            onClick={() => start()}
            disabled={busy || !ca.trim()}
            title={busy ? "Starting…" : !ca.trim() ? "Paste a contract address first." : undefined}
          >
            {busy ? "Starting…" : "Find top traders"}
          </button>
        </div>
        {error && <p className="bad small">{error}</p>}
      </Panel>

      {runId ? (
        <Panel
          title={d ? `${d.symbol ?? d.token.slice(0, 8)} — run #${d.run_id}` : `Run #${runId}`}
          note={d?.note}
          actions={d?.rows?.length ? (
            // Two formats, the two the route serves: a button for a format
            // the server would refuse is a control that cannot fire.
            <span className="export-menu">
              <span className="export-label">Export</span>
              <button className="ghost tiny" onClick={() => exportAs("xlsx")}>xlsx</button>
              <button className="ghost tiny" onClick={() => exportAs("csv")}>csv</button>
              {exportError && <span className="action failed">{exportError.slice(0, 40)}</span>}
            </span>
          ) : undefined}
        >
          <Body live={live}>
            {(run) => (
              <>
                {run.status === "running" && (
                  <p className="muted">Reading the token's history… this updates by itself.</p>
                )}
                {run.status === "stalled" && (
                  <p className="bad">This walk stopped without finishing. Start it again.</p>
                )}
                {(run.status === "failed" || (run.state && run.state !== "OK" && run.state !== "RUNNING")) && (
                  <p className="bad">
                    The walk failed: {run.why ?? "no reason was recorded"}. A failed read is
                    not a finding — nothing is said about who traded this token.
                  </p>
                )}
                {cov && (
                  <div className="stats" style={{ marginBottom: 12 }}>
                    <Stat label="Transactions read"
                          value={`${num(cov.transactions_read)} of ${num(cov.signatures_seen)}`}
                          hint={`${cov.signature_calls} signature + ${cov.parse_calls} parse calls`} />
                    <Stat label="Walk" value={cov.complete ? "complete" : "partial"}
                          tone={cov.complete ? "ok" : "warn"}
                          hint={cov.complete ? "reached the first trade; every transaction read"
                            : [cov.more_history ? "older history not reached" : "",
                               cov.unread_transactions ? `${num(cov.unread_transactions)} in between not read` : "",
                               cov.stopped ? `stopped: ${cov.stopped}` : ""].filter(Boolean).join("; ")} />
                    <Stat label="Span"
                          value={cov.oldest_ts && cov.newest_ts ? `${stamp(cov.oldest_ts)} → ${stamp(cov.newest_ts)}` : "—"}
                          hint={cov.slices.map((s) => `${s.which}: ${num(s.signatures)}`).join(" · ")} />
                    <Stat label="Trades" value={num(cov.trades ?? null)}
                          hint={`${num(cov.traders ?? null)} wallets · ${num(cov.unpriced_trades ?? null)} unpriced`} />
                    <Stat label="Candidates" value={`${num(run.candidates)} / ${run.candidate_cap}`}
                          hint={`${num(run.measured)} with a realised result · ${num(run.unmeasured)} without a priced sale · ${num(run.excluded_count)} infrastructure left out · ${num(run.queued)} queued for history`} />
                  </div>
                )}
                {run.status === "done" && (
                  <DataTable
                    rows={run.rows}
                    columns={columns}
                    dense
                    tableId="top-traders-run"
                    rowKey={(r) => r.wallet}
                    empty="No wallet has a realised result on this token in what was read."
                    note="Ranked by realised P&L on this token only. A blank quality column means the wallet's own history has not been read yet — it is queued — not that it is poor."
                  />
                )}
              </>
            )}
          </Body>
        </Panel>
      ) : null}

      <Panel title="Recent walks" note="Every run is also in Scan History, as TOPTRADERS.">
        <Body live={runs} empty="No top-traders walk has run yet.">
          {(l) => (
            <DataTable
              rows={l.runs}
              dense
              rowKey={(r) => String(r.id)}
              onRow={(r) => setRunId(r.id)}
              columns={[
                { key: "id", label: "Run", cell: (r) => `#${r.id}` },
                { key: "token", label: "Token",
                  cell: (r) => <span className="mono">{r.symbol ?? r.token.slice(0, 10)}</span> },
                { key: "status", label: "Status",
                  cell: (r) => (r.status === "done" ? <Badge tone="ok">done</Badge>
                    : r.status === "failed" ? <Badge tone="bad" title={r.error ?? undefined}>failed</Badge>
                    : <Badge tone="warn">{r.status}</Badge>) },
                { key: "qualified", label: "Candidates", align: "right", cell: (r) => num(r.qualified) },
                { key: "started", label: "Started", align: "right",
                  cell: (r) => (r.started_at ? `${ago(r.started_at)} ago` : "—") },
              ]}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

// One wallet, as an intelligence dossier rather than a table (§5).
//
// The page is organised around a distinction that is easy to lose and
// expensive to lose: **three different numbers answer three different
// questions about a wallet, and none of them substitutes for another.**
//
//   Discovery value  how much this wallet has been worth to US
//   Wallet quality   how good a trader it appears to be
//   Trust            how much either of those should be believed
//
// They are shown together, at the top, with their reasoning one hover away —
// because a reader who sees only one of them will read it as all three.
//
// Everything below carries its sample size. §5 is explicit that a wallet must
// not be ranked from a tiny history as though it had a large one, and the only
// version of that rule which survives a redesign is shipping the denominator
// beside every rate.

import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ScoreChip } from "../components/DataTable";
import { Term } from "../lib/glossary";
import { ExportMenu, StatusControl, WatcherControl } from "../components/WalletActions";
import { WalletTrackPanel } from "../components/WalletTrackPanel";
import { LineChart, Meter } from "../lib/charts";
import {
  Dossier,
  Perf,
  TimelineEvent,
  Tracking,
  WINDOWS,
  Window,
  exportWallet,
} from "../lib/intel";
import { useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { useCrumbName } from "../components/Breadcrumbs";
import { Segmented } from "../components/Segmented";
import { PinButton } from "../components/Workspace";
import { useVisit } from "../lib/workspace";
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
  Tabs,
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

interface Legacy {
  ok: boolean;
  reason?: string;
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
           roi_pct: number | null; priced_positions: number; positions: number };
    activity: { last_seen: number | null; source: string };
    data_quality: { level: string; gaps?: string[] };
  } | null;
  profile_state: string;
  trades: { tx_hash: string; token: string; symbol: string | null; side: string;
            usd: number | null; price_usd: number | null; ts: number }[];
  positions: { token: string; symbol: string | null; qty: number;
               cost_usd: number; realised_usd: number; buys: number;
               sells: number; updated_ts: number | null }[];
  funding: { in: { src: string; usd: number | null; ts: number | null;
                   is_exchange: number }[];
             out: { dst: string; usd: number | null; ts: number | null }[] };
  pnl_series: { ts: number; cum_usd: number }[];
  labels: { label: string; source: string }[];
  note: string;
}

/** Where this wallet stands in the lifecycle, from the four stores that say. */
function Stage({ status, watcher, tracked }: {
  status: string; watcher: string | undefined;
  tracked: { tier: string | null } | null | undefined;
}) {
  const steps: [string, boolean][] = [
    ["observed", true],
    ["candidate", ["CANDIDATE", "REVIEWED", "WATCHER"].includes(status)],
    ["approved", ["REVIEWED", "WATCHER"].includes(status)],
    ["watcher", watcher === "active"],
    ["tracked", !!tracked],
  ];
  return (
    <span className="stage-line" title="Observed → candidate → approved → watcher → tracked">
      {steps.map(([label, on], i) => (
        <span key={label} className={on ? "stage on" : "stage"}>
          {i > 0 && <span className="stage-sep">›</span>}
          {label}
          {label === "tracked" && tracked?.tier ? ` (${tracked.tier}-tier)` : ""}
        </span>
      ))}
    </span>
  );
}

const WALLET_TABS: [string, string][] = [
  ["overview", "Overview"], ["performance", "Performance"], ["positions", "Positions"],
  ["activity", "Activity"], ["deployments", "Deployments"], ["alerts", "Alerts"],
  ["funding", "Funding"], ["relationships", "Relationships"],
];

const SHOWN = ["smart_money", "trader", "bot", "whale", "kol_like", "sniper",
               "machine", "arbitrage", "investor", "market_maker"];

const ORIGIN_TONE: Record<string, "ok" | "warn" | "muted"> = {
  VERIFIED: "ok",
  PARTIAL: "warn",
  UNKNOWN: "muted",
};

export default function WalletDetail() {
  const { chain, address } = useParams();
  const base = `/intel/wallets/${chain}/${address}`;
  const d = useLive<Dossier>(base, { interval: 90 });
  const legacy = useLive<Legacy>(`/wallets/${chain}/${address}`, { interval: 120 });
  const track = useLive<Tracking>(`${base}/tracking`, { interval: 60 });
  // §30: remembered the moment the page is open, not when something is clicked.
  useVisit(
    "wallet",
    chain && address ? `/admin/wallets/${chain}/${address}` : null,
    address ? short(address, 6, 4) : null,
    undefined,
    chain,
  );
  // §13 asks for the last five signals as their own row-per-signal table, and
  // it is not the timeline with a filter: the columns a reader wants here are
  // score-when-called against what-happened-after, side by side. The timeline
  // answers "what has this wallet been doing"; this answers "were we right".
  const last5 = useLive<{ signals: { id: number; token: string;
                                     symbol: string | null; alert_type: string;
                                     triggered_at: number;
                                     signal_score: number | null;
                                     buy_significance: number | null;
                                     peak_roi_pct: number | null }[] }>(
    `/signals/recent?chain=${chain}&wallet=${address}&limit=5`,
    { interval: 120 });
  // Per-component coverage (§24). Replaces the single "thin" word, which was
  // one label for six different situations -- and which left every dash on
  // this page looking like a judgement rather than a gap.
  const cov = useLive<{
    components: Record<string, { state: string; detail: string }>;
    score: number; band: string; gaps: string[]; note: string;
  }>(`${base}/coverage`, { interval: 180 });
  const [win, setWin] = useState<Window>("all");
  const [tab, setTab] = useUrlState<string>("tab", "overview", WALLET_TABS.map((t) => t[0]));
  useCrumbName(`/admin/wallets/${chain}/${address}`, address ? short(address, 6, 4) : null);
  const [tlKind, setTlKind] = useState("");

  const reloadAll = () => {
    d.reload();
    track.reload();
  };

  return (
    <Body live={d}>
      {(w) => {
        const p = legacy.data?.profile;
        // Stored scores first, profile document second. They are the same
        // numbers when both exist; when they disagree the stored table is the
        // one the leaderboard sorted on, and a page that contradicts the list
        // it was opened from is worse than one that omits a number.
        const stored = (w as unknown as {
          scores?: Record<string, { score: number | null }>;
        }).scores ?? {};
        const scoreOf = (k: string) =>
          stored[k]?.score ?? p?.scores?.[k]?.score ?? null;
        const perf: Perf | undefined = w.windows?.[win];
        const rec = w.discovery?.recommend;
        const status = w.status?.status ?? "OBSERVED";
        const deployments = ((w as unknown as { deployments?: unknown[] }).deployments ?? []);
        const watcher = w.watcher as { status?: string } | null;

        return (
          <>
            <div className="detail-head">
              <div>
                <h1 className="mono">{short(w.address, 10, 8)}</h1>
                <div className="addr">
                  <Chain chain={w.chain} />
                  <code>{w.address}</code>
                  <Copy value={w.address} />
                  <Badge tone={status === "WATCHER" ? "ok" : "info"}>
                    {status.toLowerCase()}
                  </Badge>
                  <Stage status={status} watcher={watcher?.status}
                         tracked={(w as unknown as { tracked?: { tier: string | null } | null }).tracked} />
                  {w.status?.default && (
                    <em className="muted small">
                      default — nobody has triaged this wallet
                    </em>
                  )}
                  {(w.style?.styles ?? []).map((s) => (
                    <Badge key={s.label} tone="muted" title={s.evidence.join(" · ")}>
                      {s.label} · {s.confidence}
                    </Badge>
                  ))}
                </div>
              </div>
              <div className="detail-actions">
                <StatusControl chain={w.chain} address={w.address}
                               current={status} onDone={reloadAll} compact />
                <span className="status-control" title="Ongoing watcher monitoring">
                  <span className="export-label">monitor</span>
                  <WatcherControl chain={w.chain} address={w.address}
                                  status={watcher?.status} onDone={reloadAll} />
                </span>
                <button onClick={() => {
                  setTab("overview");
                  window.setTimeout(() => document.getElementById("track")
                    ?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
                }}>Track</button>
                <Link className="button-link" to={`/admin/compare?w=${w.chain}:${w.address}`}
                      title="Open Compare with this wallet; add one to four more there">
                  Compare
                </Link>
                <Copy value={w.address} label="copy" />
                <ExportMenu label="Export"
                            run={(f) => exportWallet(w.chain, w.address, f)} />
                {explorer(w.chain, "addr", w.address) && (
                  <a className="button-link" href={explorer(w.chain, "addr", w.address)!}
                     target="_blank" rel="noreferrer">Explorer ↗</a>
                )}
                <Action label="Recompute profile" path="/jobs/refresh-profile"
                        body={{ chain: w.chain, wallet: w.address }}
                        onDone={() => legacy.reload()} />
                <PinButton entity={{
                  kind: "wallet",
                  href: `/admin/wallets/${w.chain}/${w.address}`,
                  label: short(w.address, 6, 4),
                  chain: w.chain,
                }} />
              </div>
            </div>

            {/* ---------------------------------------------- the three axes */}
            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat
                label={<Term name="Wallet Quality" />} big
                value={<ScoreChip value={scoreOf("smart_money")} />}
                hint="how good a trader it looks like"
              />
              <Stat
                label={<Term name="Discovery Value" />} big
                value={
                  <ScoreChip
                    value={w.discovery?.score?.score}
                    lines={[w.discovery?.score?.reason].filter(Boolean) as string[]}
                    cautions={w.discovery?.score?.missing}
                    absent="fewer than 3 sightings — we cannot say"
                  />
                }
                hint={`how much it has been worth to us · ${w.discovery?.score?.confidence ?? "no"} confidence`}
              />
              <Stat
                label={<Term name="Trust" />} big
                value={
                  <ScoreChip value={w.trust?.score} band={w.trust?.band}
                             lines={w.trust?.why} cautions={w.trust?.cautions}
                             absent="too little evidence to rate our own confidence" />
                }
                hint="how much to believe the rest of this page"
              />
              <Stat label="Automation"
                    value={<ScoreChip value={scoreOf("bot")} good={101} poor={-1} />}
                    hint="high is not bad — it means the buy says less about conviction" />
              <Stat label="Wealth" value={usd(legacy.data?.stored?.worth_usd ?? null)}
                    hint={legacy.data?.stored?.worth_kind ?? "unknown basis"} />
              <Stat label="Observed capital"
                    value={usd((w.registry?.observed_capital as number) ?? null)}
                    hint="what we have watched it spend" />
              <Stat label="Signals"
                    value={num((w.registry?.discovery_count as number) ?? null)}
                    hint={`across ${num((w.registry?.unique_tokens as number) ?? null)} tokens`} />
              <Stat label="Data coverage"
                    value={cov.data ? `${cov.data.score.toFixed(0)}%` : "—"}
                    tone={(cov.data?.score ?? 0) >= 60 ? "ok"
                      : (cov.data?.score ?? 0) >= 30 ? "warn" : "bad"}
                    hint={`${(w.registry?.data_quality as string)
                      ?? p?.data_quality?.level ?? "unknown"} — see the panel below`} />
            </div>

            <div className="filters" style={{ padding: "6px 8px" }}>
              <Segmented value={tab} onChange={setTab}
                         options={WALLET_TABS.map(([k, label]) => [k,
                           k === "deployments" ? `${label} · ${num(deployments.length)}`
                             : k === "positions" ? `${label} · ${num(legacy.data?.positions?.length ?? 0)}`
                             : label])} />
            </div>

            {tab === "overview" && (
              <>
            {rec && (
              <div className={rec.recommended ? "rec-note yes" : "rec-note"}>
                <b>
                  {rec.recommended
                    ? "The system suggests promoting this wallet."
                    : "Not suggested for promotion yet."}
                </b>
                <span className="muted"> Nothing is promoted automatically — you approve.</span>
                <div className="rec-cols">
                  <ul>
                    {rec.evidence.map((e) => <li key={e}>{e}</li>)}
                  </ul>
                  <ul className="blockers">
                    {rec.blockers.map((b) => <li key={b}>{b}</li>)}
                  </ul>
                </div>
              </div>
            )}

            <Panel title="Status and watcher"
                   note="Every move is stored with who made it and why.">
              <StatusControl chain={w.chain} address={w.address}
                             current={status} onDone={reloadAll} />
              <div style={{ marginTop: 8 }}>
                <b className="small">Watcher: </b>
                <WatcherControl chain={w.chain} address={w.address}
                                status={watcher?.status} onDone={reloadAll} />
              </div>
              {(w.status_history ?? []).length > 0 && (
                <Table
                  dense
                  head={["When", "Move", "Who", "Why"]}
                  rows={w.status_history.map((h) => [
                    stamp(h.changed_at),
                    h.from_status ? `${h.from_status} → ${h.to_status}` : h.to_status,
                    h.changed_by ?? "—",
                    h.reason ?? <span className="muted">not given</span>,
                  ])}
                />
              )}
            </Panel>

            <div id="track">
              <WalletTrackPanel chain={w.chain} address={w.address}
                                state={track.data} onChanged={reloadAll} />
            </div>

            <div className="grid side">
              <Panel title="Why we know this wallet"
                     note="One row per token that taught us something. This is what survives a token being unwatched.">
                <Table
                  head={["Token", "Found as", "Sightings", "Best signal", "First", "Last"]}
                  rows={(w.trail ?? []).map((t) => [
                    <TokenLink chain={w.chain} token={t.token} symbol={t.symbol} />,
                    <Signal kind={t.alert_type ?? t.source} />,
                    num(t.sightings),
                    <ScoreChip value={t.best_signal} />,
                    `${ago(t.first_seen)} ago`,
                    `${ago(t.last_seen)} ago`,
                  ])}
                  empty="Nothing recorded — this wallet has never been on an alert or a scan."
                />
              </Panel>

              <div>
                <Panel title="Behaviour scores"
                       note="A dash means not enough evidence to judge — never a score of zero.">
                  {p?.scores || Object.keys(stored).length ? (
                    SHOWN.map((k) => (
                      <Meter key={k} label={k.replace(/_/g, " ")}
                             value={scoreOf(k)}
                             hint={p?.scores?.[k]?.confidence
                               ?? (stored[k] ? "stored" : undefined)} />
                    ))
                  ) : (
                    <p className="empty">
                      No profile yet ({legacy.data?.profile_state ?? "unknown"}).
                      Scores appear once there is enough recorded history to judge.
                    </p>
                  )}
                </Panel>

                <Panel title="Trading style" note={w.style?.note}>
                  {(w.style?.styles ?? []).map((s) => (
                    <div key={s.label} className="style-row">
                      <b>{s.label}</b>
                      <Badge tone={s.confidence === "high" ? "ok" : "muted"}>
                        {s.confidence}
                      </Badge>
                      <ul>
                        {s.evidence.map((e) => <li key={e}>{e}</li>)}
                      </ul>
                    </div>
                  ))}
                  {!(w.style?.styles ?? []).length && (
                    <p className="empty">
                      No style could be decided from what is recorded.
                    </p>
                  )}
                  {(w.style?.unavailable ?? []).length > 0 && (
                    <details className="gap-note">
                      <summary>
                        What could not be decided ({w.style.unavailable.length})
                      </summary>
                      <ul>
                        {w.style.unavailable.map((u) => <li key={u}>{u}</li>)}
                      </ul>
                    </details>
                  )}
                </Panel>
              
              </div>
            </div>
            {/* Methodology, one click away rather than the first screen. */}
            <details className="pipeline-detail">
              <summary>Evidence and methodology — what we actually hold about this wallet</summary>
            <Panel
              title="What we actually hold about this wallet"
              note={cov.data?.note}
            >
              <Body live={cov} empty="Coverage could not be read.">
                {(c) => (
                  <>
                    <Table
                      dense
                      head={["Component", "", "What we have"]}
                      rows={Object.entries(c.components).map(([k, v]) => [
                        <b>{k.replace(/_/g, " ")}</b>,
                        <Badge
                          tone={v.state === "VERIFIED" || v.state === "HIGH" ? "ok"
                            : v.state === "PARTIAL" ? "warn" : "muted"}
                        >
                          {v.state.toLowerCase()}
                        </Badge>,
                        <span className="muted small">{v.detail}</span>,
                      ])}
                    />
                    {c.gaps.length > 0 && (
                      <p className="muted small" style={{ marginTop: 8 }}>
                        A component at <b>none</b> means we hold nothing, which
                        is different from having looked and found nothing. Every
                        dash above is explained by one of these.
                      </p>
                    )}
                  </>
                )}
              </Body>
            </Panel>
            </details>

              </>
            )}

            {tab === "performance" && (
              <>
            {/* ------------------------------------------------- performance */}
            <Panel
              title="Performance"
              note="Rates are over MEASURED outcomes only. An ungraded signal is not a loss."
              actions={
                <Tabs value={win} onChange={setWin}
                      options={WINDOWS.map((k) => [k, k.toUpperCase()] as [Window, string])} />
              }
            >
              {perf ? (
                <>
                  <div className="stats">
                    <Stat label="Signals" value={num(perf.signals)}
                          hint={`${num(perf.graded)} graded · ${num(perf.ungraded)} still pending`} />
                    <Stat label="Win rate"
                          value={perf.win_rate != null ? `${perf.win_rate.toFixed(0)}%` : "—"}
                          hint={`${num(perf.wins)}W / ${num(perf.losses)}L of ${num(perf.graded)}`}
                          tone={perf.win_rate != null && perf.win_rate >= 50 ? "ok" : undefined} />
                    <Stat label="Median outcome" value={pct(perf.median_roi)}
                          hint="the typical result, not the best one" />
                    <Stat label="Average outcome" value={pct(perf.avg_roi)} />
                    <Stat label="Median peak" value={pct(perf.median_peak)}
                          hint={`over ${num(perf.graded_peaks)} measured peaks`} />
                    <Stat label="Best peak" value={pct(perf.peak_roi)} />
                    <Stat label="Worst drawdown" value={pct(perf.max_drawdown)}
                          tone="bad" />
                    <Stat label="Realised PnL" value={usd(perf.realised_usd)}
                          tone={(perf.realised_usd ?? 0) >= 0 ? "ok" : "bad"}
                          hint={`${num(perf.closed_positions)} positions closed in window`} />
                    <Stat label="Unrealised PnL" value="unknown"
                          hint={perf.unrealised_note} />
                    <Stat label="2x rate"
                          value={perf.x2_rate != null ? `${perf.x2_rate.toFixed(0)}%` : "—"} />
                    <Stat label="5x rate"
                          value={perf.x5_rate != null ? `${perf.x5_rate.toFixed(0)}%` : "—"} />
                    <Stat label="10x rate"
                          value={perf.x10_rate != null ? `${perf.x10_rate.toFixed(0)}%` : "—"} />
                  </div>
                  <Table
                    dense
                    head={["Window", "Signals", "Graded", "Win", "Median", "Peak",
                           "2x", "5x", "10x", "Realised"]}
                    rows={WINDOWS.map((k) => {
                      const q = w.windows?.[k];
                      return [
                        <b className={k === win ? "ok" : ""}>{k}</b>,
                        num(q?.signals), num(q?.graded),
                        q?.win_rate != null ? `${q.win_rate.toFixed(0)}%` : "—",
                        pct(q?.median_roi), pct(q?.peak_roi),
                        q?.x2_rate != null ? `${q.x2_rate.toFixed(0)}%` : "—",
                        q?.x5_rate != null ? `${q.x5_rate.toFixed(0)}%` : "—",
                        q?.x10_rate != null ? `${q.x10_rate.toFixed(0)}%` : "—",
                        usd(q?.realised_usd ?? null),
                      ];
                    })}
                  />
                </>
              ) : (
                <p className="empty">No performance recorded in this window.</p>
              )}
            </Panel>

            <div className="grid two">
              <Panel
                title="Profit capture"
                note={w.profit_capture?.note}
              >
                <div className="stats tight">
                  <Stat label="Median capture"
                        value={w.profit_capture?.median_capture != null
                          ? `${w.profit_capture.median_capture.toFixed(0)}%` : "—"}
                        hint={`measured on ${num(w.profit_capture?.measured)} position(s)`} />
                  <Stat label="Not measurable"
                        value={num(w.profit_capture?.unmeasurable)}
                        hint="no alert recorded a peak while this wallet was in — excluded, not counted as zero" />
                </div>
                <Table
                  dense
                  head={["Token", "Wallet exit", "Token peak", "Captured"]}
                  rows={(w.profit_capture?.rows ?? []).slice(0, 12).map((r) => [
                    <TokenLink chain={w.chain} token={r.token} symbol={r.symbol} />,
                    <span className={r.exit_roi_pct >= 0 ? "ok" : "bad"}>
                      {pct(r.exit_roi_pct)}
                    </span>,
                    r.token_peak_pct != null ? pct(r.token_peak_pct)
                      : <span className="muted" title={r.why_unmeasured ?? ""}>—</span>,
                    r.capture_pct != null ? `${r.capture_pct.toFixed(0)}%`
                      : <span className="muted">—</span>,
                  ])}
                  empty="No closed position with a recorded cost."
                />
              </Panel>

              <Panel title="Realised PnL over time"
                     note="Unpriced trades are skipped, never counted as zero.">
                <LineChart
                  points={(legacy.data?.pnl_series ?? []).map((s) => ({ x: s.ts, y: s.cum_usd }))}
                  format={(v) => usd(v)}
                  zeroLine
                  note="No priced trades recorded for this wallet yet."
                />
              </Panel>

            </div>
              </>
            )}

            {tab === "positions" && (
              <>
              <Panel title="Positions">
                <Table
                  dense
                  head={["Token", "Cost", "Realised", "Buys", "Sells", "Updated"]}
                  rows={(legacy.data?.positions ?? []).map((q) => [
                    <TokenLink chain={w.chain} token={q.token} symbol={q.symbol} />,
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

              </>
            )}

            {tab === "activity" && (
              <>
            <Panel
              title="Timeline"
              note="Meaningful events only — this is not a transaction log."
              actions={
                <select value={tlKind} onChange={(e) => setTlKind(e.target.value)}>
                  <option value="">every kind</option>
                  {["ALERT", "OBSERVATION", "BUY", "SELL", "POSITION_OPENED",
                    "POSITION_CLOSED", "STATUS", "RELATIONSHIP"].map((k) => (
                    <option key={k} value={k}>{k.toLowerCase().replace(/_/g, " ")}</option>
                  ))}
                </select>
              }
            >
              <ul className="timeline">
                {(w.timeline ?? [])
                  .filter((e: TimelineEvent) => !tlKind || e.kind === tlKind)
                  .slice(0, 60)
                  .map((e, i) => (
                    <li key={i} className={e.kind.toLowerCase()}>
                      <span className="t-when">{stamp(e.ts)}</span>
                      <span className="t-kind">{e.kind.replace(/_/g, " ").toLowerCase()}</span>
                      {e.token && (
                        <TokenLink chain={w.chain} token={e.token} symbol={e.symbol} />
                      )}
                      <span className="muted">{e.detail}</span>
                      {e.signal_score != null && (
                        <span className="ok">signal {e.signal_score.toFixed(0)}</span>
                      )}
                      {e.usd != null && <span>{usd(e.usd)}</span>}
                      {e.alert_id ? (
                        <Link to={`/admin/alerts/${e.alert_id}`}>open alert</Link>
                      ) : null}
                    </li>
                  ))}
                {!(w.timeline ?? []).length && (
                  <li className="empty">Nothing recorded for this wallet yet.</li>
                )}
              </ul>
            </Panel>
              </>
            )}

            {tab === "deployments" && (deployments.length ? (
              <>
            {((w as unknown as { deployments?: unknown[] }).deployments ?? []).length > 0 && (
              <Panel title="Tokens this wallet deployed"
                     note="From the deployment record. Signal, tradeability and risk are separate verdicts.">
                <Table
                  dense
                  head={["Token", "Launchpad", "Deployed", "Outcome", "Signal",
                         "Tradeability", "Risk"]}
                  rows={((w as unknown as { deployments: {
                    token: string; symbol: string | null; protocol: string | null;
                    detected_at: number; deployed_at: number | null;
                    disposition: string | null; score: number | null;
                    tradeability: string | null; risk_level: string | null;
                  }[] }).deployments).map((x) => [
                    <TokenLink chain={w.chain} token={x.token} symbol={x.symbol} />,
                    x.protocol ?? <span className="muted">—</span>,
                    `${ago(x.deployed_at ?? x.detected_at)} ago`,
                    x.disposition ?? <span className="muted">—</span>,
                    x.score != null ? x.score.toFixed(0) : <span className="muted">—</span>,
                    (x.tradeability ?? "not checked").replace(/_/g, " ").toLowerCase(),
                    x.risk_level ?? <span className="muted">not checked</span>,
                  ])}
                />
              </Panel>
            )}

              </>
            ) : (
              <div className="empty-explained">
                <span className="empty-title">No deployments recorded for this wallet</span>
                <p className="muted">The deployment detector has never resolved this wallet as the deployer of a token. That is a statement about what RayTrack saw launch, not a claim that the wallet never deployed anything.</p>
                <p><Link className="button-link" to="/admin/deployments?tab=deployers">Browse deployers</Link></p>
              </div>
            ))}

            {tab === "alerts" && (
              <>
                <Panel title="Last 5 signals"
                       note="Score when we called it, against what the market did after.">
                  <Body live={last5} empty="This wallet has not appeared on an alert.">
                    {(h) => (
                      <Table
                        dense
                        head={["When", "Token", "Type", "Score", "Buy sig", "Peak"]}
                        rows={(h.signals ?? []).map((sig) => [
                          <Link to={`/admin/alerts/${sig.id}`}>
                            {ago(sig.triggered_at)} ago
                          </Link>,
                          <TokenLink chain={w.chain} token={sig.token}
                                     symbol={sig.symbol} />,
                          <Signal kind={sig.alert_type} />,
                          <ScoreChip value={sig.signal_score} />,
                          sig.buy_significance != null
                            ? sig.buy_significance.toFixed(0)
                            : <span className="muted">—</span>,
                          sig.peak_roi_pct != null
                            ? <span className={sig.peak_roi_pct >= 0 ? "ok" : "bad"}>
                                {pct(sig.peak_roi_pct)}
                              </span>
                            : <span className="muted">pending</span>,
                        ])}
                      />
                    )}
                  </Body>
                </Panel>

                <p><button onClick={() => setTab("activity")}>
                  Every alert and sighting is on the Activity tab →</button></p>
              </>
            )}

            {tab === "funding" && (
              <div className="grid two">
              <Panel title="Funding"
                     note="A shared exchange funder is not evidence of anything.">
                <Table
                  dense
                  head={["Direction", "Counterparty", "USD", "When"]}
                  rows={[
                    ...(legacy.data?.funding?.in ?? []).map((x) => [
                      <Badge tone="info">in</Badge>,
                      <span>
                        <WalletLink chain={w.chain} address={x.src} />
                        {x.is_exchange ? <Badge tone="muted">exchange</Badge> : null}
                      </span>,
                      usd(x.usd), x.ts ? `${ago(x.ts)} ago` : "—",
                    ]),
                    ...(legacy.data?.funding?.out ?? []).map((x) => [
                      <Badge tone="muted">out</Badge>,
                      <WalletLink chain={w.chain} address={x.dst} />,
                      usd(x.usd), x.ts ? `${ago(x.ts)} ago` : "—",
                    ]),
                  ]}
                  empty="No funding edges recorded."
                />
              </Panel>
                          <Panel title="Origin"
                     note={w.origin?.note}
                     actions={
                       <Badge tone={ORIGIN_TONE[w.origin?.confidence ?? "UNKNOWN"]}>
                         {w.origin?.confidence ?? "UNKNOWN"}
                       </Badge>
                     }>
                <p className="muted small">{w.origin?.why}</p>
                <Table
                  dense
                  head={["What", "Value"]}
                  rows={[
                    ["First transaction",
                     w.origin?.first_tx_ts ? stamp(w.origin.first_tx_ts) : "unknown"],
                    ["Transactions",
                     w.origin?.tx_count != null
                       ? `${num(w.origin.tx_count)}${w.origin.tx_count_exact ? "" : " (at least)"}`
                       : "unknown"],
                    ["First trade we hold",
                     w.origin?.first_trade
                       ? <span>
                           {w.origin.first_trade.side}{" "}
                           <TokenLink chain={w.chain} token={w.origin.first_trade.token}
                                      symbol={w.origin.first_trade.symbol} />{" "}
                           {usd(w.origin.first_trade.usd)} · {stamp(w.origin.first_trade.ts)}
                         </span>
                       : "unknown"],
                    ["First sighting",
                     w.origin?.first_observation
                       ? <span>
                           <TokenLink chain={w.chain}
                                      token={w.origin.first_observation.token}
                                      symbol={w.origin.first_observation.symbol} />{" "}
                           · {w.origin.first_observation.alert_type
                              ?? w.origin.first_observation.source}
                           · {stamp(w.origin.first_observation.observed_at)}
                         </span>
                       : "unknown"],
                    ["First non-exchange funder",
                     w.origin?.first_non_exchange_funder
                       ? <WalletLink chain={w.chain}
                                     address={w.origin.first_non_exchange_funder.src} />
                       : "unknown"],
                  ]}
                />
              </Panel>
              </div>
            )}

            {tab === "relationships" && (
              <>
              <Panel title="Connections"
                     note="Exchange routes are excluded. A shared exchange relates millions of wallets and is not evidence of anything.">
                <Table
                  dense
                  head={["Wallet", "Why", "Strength", "Confidence", "Last seen"]}
                  rows={(w.relationships ?? []).map((r) => [
                    <WalletLink chain={w.chain} address={r.other} />,
                    r.kind.replace(/_/g, " "),
                    r.score.toFixed(2),
                    <Badge tone={r.confidence === "strong" ? "warn" : "muted"}>
                      {r.confidence}
                    </Badge>,
                    r.last_seen ? `${ago(r.last_seen)} ago` : "—",
                  ])}
                  empty="No non-exchange relationship recorded. Common ownership is never claimed."
                />
              </Panel>
                          </>
            )}
          </>
        );
      }}
    </Body>
  );
}

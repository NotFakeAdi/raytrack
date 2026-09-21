// One wallet, as an investigation terminal.
//
// The page is ordered by the questions somebody actually opens a wallet to
// settle, in the order they ask them:
//
//   1  why am I looking at this wallet          FOUND BECAUSE
//   2  what is it worth                         FINANCIAL SNAPSHOT
//   3  how has it performed, and over what       PERFORMANCE (30D and 60D, both)
//   4  what is it holding now                    TOP 5 · POSITIONS
//   5  what were its best and worst results      WINS / LOSSES
//   6  what did it actually trade                TOKENS · TRADES · REPLAY
//   7  why is it interesting                     FRESHIE / DORMANT evidence
//   8  what arrived for free                     AIRDROPS AND INFLOWS
//   9  how does it enter and exit                BEHAVIOUR
//  10  where did the money come from             FUNDING · RELATIONSHIPS
//  11  what else is it attached to               DEPLOYMENTS · ALERTS
//  12  and what is missing                       COVERAGE
//
// Scores, style and the lifecycle controls are kept — they are useful — but
// they are at the bottom, because a decorative number at the top of a page is
// what an operator reads instead of the evidence underneath it.
//
// **One request builds all of it.** `/wallets/{chain}/{address}/intelligence`
// returns every section from one ledger read; the paged tables call their own
// route only once the operator sorts, filters or pages one of them. Eighteen
// panels each polling for themselves would be eighteen clocks on a page that
// already knows how to be one.

import { useEffect, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom";
import { ScoreChip } from "../components/DataTable";
import { previousPath, useCrumbName } from "../components/Breadcrumbs";
import { ExportMenu, StatusControl, WatcherControl } from "../components/WalletActions";
import { WalletTrackPanel } from "../components/WalletTrackPanel";
import { PinButton } from "../components/Workspace";
import { Meter } from "../lib/charts";
import { Term } from "../lib/glossary";
import { Dossier, Tracking, exportWallet, type Status } from "../lib/intel";
import {
  Activity, AlertHistory, Behaviour, BehaviourChangePanel, Coverage, Deployments, DormantEvidence,
  FinancialSnapshot, FoundBecause, FreshieEvidence, Funding, Inflows, Outcomes,
  Performance, Positions, ReconciliationNotes, Replay, TokenPerformance,
  TopHoldings, TradeLedger, WalletDNAPanel, LeaderFollowerPanel, dur,
} from "../components/WalletIntel";
import { api } from "../lib/api";
import Pager from "../components/Pager";
import { useLive } from "../lib/refresh";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import { useVisit } from "../lib/workspace";
import { inferFrom, intelPath, type Intel } from "../lib/walletintel";
import {
  Action, Badge, Body, Chain, Copy, Panel, Stat, Table, ago, explorer, num,
  short, stamp,
} from "../lib/ui";

const SECTIONS: [string, string][] = [
  ["found", "Found because"],
  ["money", "Financials"],
  ["performance", "Performance"],
  ["holdings", "Holdings"],
  ["results", "Wins & losses"],
  ["trades", "Trades"],
  ["evidence", "Signal evidence"],
  ["inflows", "Inflows"],
  ["behaviour", "Behaviour"],
  ["network", "Funding & network"],
  ["alerts", "Alerts & deploys"],
  ["lifecycle", "Lifecycle"],
  ["coverage", "Coverage"],
];

const SHOWN_SCORES = ["smart_money", "trader", "bot", "whale", "kol_like",
                      "sniper", "machine", "arbitrage", "investor",
                      "market_maker"];

function jump(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

/**
 * The investigation context for this visit.
 *
 * Explicit `?from=` wins; otherwise it is inferred from where this tab was a
 * moment ago and written into the URL, so a refresh, a copied link and the
 * browser's Back button all keep it. Inference is a LABEL only — the server
 * resolves it against the record before anything is printed.
 */
function useFrom(): string | undefined {
  const [params, setParams] = useSearchParams();
  const loc = useLocation();
  const explicit = params.get("from") ?? undefined;
  const guess = explicit ? undefined
    : inferFrom(previousPath(loc.pathname + loc.search)) ?? undefined;
  useEffect(() => {
    if (!guess) return;
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      if (!next.get("from")) next.set("from", guess);
      return next;
    }, { replace: true });
  }, [guess, setParams]);
  return explicit ?? guess;
}

export default function WalletDetail() {
  const { chain = "", address = "" } = useParams();
  const from = useFrom();
  const base = `/wallets/${chain}/${address}/intelligence`;

  const [horizon, setHorizon] = useUrlState<string>("h", "30d");
  const [replayToken, setReplayToken] = useUrlState<string>("replay", "");
  const [side, setSide] = useUrlState<string>("side", "");
  const [q, setQ] = useUrlState<string>("q", "");
  // Typed locally, written to the URL once typing pauses. Per keystroke it is
  // a request per keystroke -- the trap `Tokens.tsx` already carries, and a
  // contract address is forty keystrokes of it.
  const [typedQ, setTypedQ] = useState(q);
  useEffect(() => setTypedQ(q), [q]);
  useEffect(() => {
    if (typedQ === q) return;
    const t = window.setTimeout(() => setQ(typedQ), 350);
    return () => window.clearTimeout(t);
  }, [typedQ, q, setQ]);
  // `offset`, not a page-specific key. `useUrlState` drops `offset` and `page`
  // for every key that is not in KEEPS_PAGE, which is what stops the filter and
  // the offset reset fighting: they used to be two same-tick updates, and both
  // compute from the params of the LAST render -- so setting the side filter
  // and then resetting the offset wrote the stale URL back and the filter never
  // appeared. urlstate.ts documents this exact trap; the fix is to use the key
  // it already clears rather than to add a second write.
  const [tradeOffset, setTradeOffset] = useUrlNumber("offset", 0);
  const [tradeSort, setTradeSort] = useUrlState<string>("tsort", "ts");
  const [tokenSort, setTokenSort] = useUrlState<string>("ksort", "total");
  const [outcomeOrder, setOutcomeOrder] = useUrlState<string>("res", "pnl");
  const [actKind, setActKind] = useUrlState<string>("act", "");

  const d = useLive<Intel>(intelPath(chain, address, from,
                                     { outcome_order: outcomeOrder }),
                           { interval: 90 });
  // The lifecycle half of the page: scores, style, trust, status history and
  // the promotion recommendation. A second route because it is a different
  // record — the permanent one — and because it changes on a different clock.
  const dossier = useLive<Dossier>(`/intel/wallets/${chain}/${address}`,
                                   { interval: 180 });
  // v36: opening a wallet IS an investigation. A wallet whose history was
  // never read gets one bounded backfill queued -- by a POST, once per page,
  // so the GETs stay stored reads and a refresh does not queue it twice. The
  // server dedupes; the page reloads when the read has had time to land.
  const bf = (d.data?.profile as { backfill?: {
    state?: string; tx_seen?: number | null; trades_new?: number | null;
    provider?: string | null; stopped?: string | null; error?: string | null;
  } } | undefined)?.backfill;
  const bfState = bf?.state;
  // While the history read is queued or running, re-read the document every
  // ten seconds so the figures fill in as it lands -- it reloaded once after
  // 20s, which on a busy wallet or a queue was too early, and the page then
  // sat at NOT MEASURED with nothing saying a read was still going.
  const reading = bfState === "QUEUED" || bfState === "RUNNING";
  useEffect(() => {
    if (!reading) return;
    const t = window.setInterval(() => d.reload(), 10000);
    return () => window.clearInterval(t);
  }, [reading, d]);
  const [asked, setAsked] = useState("");
  useEffect(() => {
    const key = `${chain}:${address}`;
    if (bfState !== "NOT_STARTED" || asked === key) return;
    setAsked(key);
    api.post(`/wallets/${chain}/${address}/backfill`, {})
      .then(() => window.setTimeout(() => d.reload(), 20000))
      .catch(() => undefined);
  }, [bfState, chain, address, asked, d]);
  const track = useLive<Tracking>(`/intel/wallets/${chain}/${address}/tracking`,
                                  { interval: 60 });

  // The paged tables ask for themselves only once somebody drives them. Until
  // then the document's own first page is what is on screen, so opening a
  // wallet is one request rather than four.
  const tradesDirty = !!(side || q || tradeOffset || tradeSort !== "ts");
  const tradesLive = useLive<Intel["trades"]>(
    `${base}/trades?limit=50&offset=${tradeOffset}&order_by=${tradeSort}` +
    `${side ? `&side=${side}` : ""}${q ? `&q=${encodeURIComponent(q)}` : ""}`,
    { interval: 0, skip: !tradesDirty });
  const tokensDirty = tokenSort !== "total";
  const tokensLive = useLive<Intel["token_performance"]>(
    `${base}/tokens?limit=50&order_by=${tokenSort}`,
    { interval: 0, skip: !tokensDirty });
  const actDirty = !!actKind;
  const actLive = useLive<Intel["activity"]>(
    `${base}/activity?limit=80${actKind ? `&kinds=${actKind}` : ""}`,
    { interval: 0, skip: !actDirty });
  const replayLive = useLive<NonNullable<Intel["replay"]>>(
    `${base}/replay?token=${replayToken}`,
    { interval: 0, skip: !replayToken });

  useVisit("wallet", chain && address ? `/admin/wallets/${chain}/${address}` : null,
           address ? short(address, 6, 4) : null, undefined, chain);
  useCrumbName(`/admin/wallets/${chain}/${address}`,
               address ? short(address, 6, 4) : null);

  const openReplay = (token: string) => {
    setReplayToken(token);
    window.setTimeout(() => jump("replay"), 60);
  };

  return (
    <Body live={d} rows={10}>
      {(w) => {
        if (!w.ok) {
          return <p className="empty">{w.reason ?? "No wallet record."}</p>;
        }
        const p = w.profile;
        const status = (p.status?.status ?? "OBSERVED") as Status;
        const watcher = (p.watcher ?? {}) as { status?: string };
        const dos = dossier.data;
        const stored = (dos as unknown as {
          scores?: Record<string, { score: number | null }>;
        } | null)?.scores ?? {};
        const scoreOf = (k: string) => stored[k]?.score ?? null;
        const trades = (tradesDirty && tradesLive.data) || w.trades;
        const tokens = (tokensDirty && tokensLive.data) || w.token_performance;
        const acts = (actDirty && actLive.data) || w.activity;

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
                  {p.tracked && (
                    <Badge tone="ok" title="Every swap this wallet makes is streamed to RayTrack">
                      tracked{p.tracked.tier ? ` · ${p.tracked.tier}-tier` : ""}
                    </Badge>
                  )}
                  {watcher.status === "active" && <Badge tone="ok">watcher</Badge>}
                  {(p.labels ?? []).slice(0, 4).map((l) => (
                    <Badge key={`${l.label}:${l.source}`} tone="muted"
                           title={`per ${l.source}`}>{l.label}</Badge>
                  ))}
                  {p.age_seconds != null && (
                    <span className="muted small" title={p.age_basis ?? undefined}>
                      {dur(p.age_seconds)} old
                      {p.tx_count != null
                        ? ` · ${num(p.tx_count)}${p.tx_count_exact ? "" : "+"} txs`
                        : ""}
                    </span>
                  )}
                </div>
              </div>
              <div className="detail-actions">
                <StatusControl chain={w.chain} address={w.address}
                               current={status} onDone={() => { d.reload(); dossier.reload(); }}
                               compact />
                <span className="status-control" title="Ongoing watcher monitoring">
                  <span className="export-label">monitor</span>
                  <WatcherControl chain={w.chain} address={w.address}
                                  status={watcher.status}
                                  onDone={() => { d.reload(); dossier.reload(); }} />
                </span>
                <button onClick={() => jump("lifecycle")}>Track</button>
                <Link className="button-link"
                      to={`/admin/compare?w=${w.chain}:${w.address}`}>Compare</Link>
                <Copy value={w.address} label="copy" />
                <ExportMenu label="Export"
                            run={(f) => exportWallet(w.chain, w.address, f)} />
                {explorer(w.chain, "addr", w.address) && (
                  <a className="button-link" href={explorer(w.chain, "addr", w.address)!}
                     target="_blank" rel="noreferrer">Explorer ↗</a>
                )}
                <PinButton entity={{
                  kind: "wallet",
                  href: `/admin/wallets/${w.chain}/${w.address}`,
                  label: short(w.address, 6, 4), chain: w.chain,
                }} />
              </div>
            </div>

            <nav className="section-jump" aria-label="Sections">
              {SECTIONS.map(([id, label]) => (
                <button key={id} onClick={() => jump(id)}>{label}</button>
              ))}
            </nav>

            <section id="found">
              <FoundBecause chain={w.chain} d={w.discovery_context}
                            onReplay={openReplay} />
            </section>

            <section id="money">
              {/* What the ledger is waiting on, said above the numbers it
                  explains -- NOT MEASURED beside a running read is a
                  different fact from NOT MEASURED with none. */}
              {bf && bfState && bfState !== "COMPLETE" && (
                <div className="gap-note" style={{ marginBottom: 10 }}>
                  {reading ? (
                    <>
                      <b>Reading this wallet's history</b> ({bfState.toLowerCase()}
                      {bf.provider ? ` · ${bf.provider}` : ""}
                      {bf.tx_seen ? ` · ${bf.tx_seen.toLocaleString()} transactions so far` : ""}).
                      The figures below fill in as it lands; this page re-checks every 10s.
                    </>
                  ) : bfState === "PARTIAL" ? (
                    <>
                      <b>History read part-way</b>
                      {bf.tx_seen ? ` — ${bf.tx_seen.toLocaleString()} transactions, ${(bf.trades_new ?? 0).toLocaleString()} trades recorded` : ""}.
                      {bf.stopped ? ` ${bf.stopped}.` : ""} Figures cover what was read.
                    </>
                  ) : bfState === "FAILED" || bfState === "RATE_LIMITED" ? (
                    <><b>History read {bfState === "RATE_LIMITED" ? "rate-limited" : "failed"}</b>
                      {bf.error ? ` — ${bf.error}` : ""}. It retries on its own.</>
                  ) : (
                    <><b>History not read yet.</b> Figures below are what alerts recorded.</>
                  )}
                </div>
              )}
              <FinancialSnapshot f={w.financials} />
              <ReconciliationNotes r={w.reconciliation} />
            </section>

            <section id="performance">
              <Performance p={w.performance} horizon={horizon}
                           onHorizon={setHorizon} />
            </section>

            <section id="holdings">
              <TopHoldings chain={w.chain} h={w.holdings} onReplay={openReplay} />
              <Positions chain={w.chain} p={w.positions} onReplay={openReplay} />
            </section>

            <section id="results">
              <Outcomes chain={w.chain} o={w.outcomes} order={outcomeOrder}
                        onOrder={setOutcomeOrder} onReplay={openReplay} />
            </section>

            <section id="trades">
              <TokenPerformance
                chain={w.chain} t={tokens} onReplay={openReplay}
                actions={
                  <select value={tokenSort} onChange={(e) => setTokenSort(e.target.value)}
                          aria-label="Order tokens by">
                    {(w.token_performance?.sortable ?? []).map((k) => (
                      <option key={k} value={k}>by {k}</option>
                    ))}
                  </select>
                }
              />
              <TradeLedgerWithFilters
                chain={w.chain} t={trades} side={side} setSide={setSide}
                q={typedQ} setQ={setTypedQ} sort={tradeSort} setSort={setTradeSort}
                offset={tradeOffset} setOffset={setTradeOffset}
              />
              {replayToken && replayLive.data && (
                <div id="replay">
                  <Replay chain={w.chain} r={replayLive.data}
                          onClose={() => setReplayToken("")} />
                </div>
              )}
              <Activity chain={w.chain} a={acts} kind={actKind} onKind={setActKind} />
            </section>

            {/* Conditional by design: a wallet that was never called dormant
                should not be shown an empty dormancy panel, and a panel that
                is always present teaches an operator to skip it. */}
            <section id="evidence">
              {w.dormant?.applies && <DormantEvidence chain={w.chain} d={w.dormant} />}
              {w.freshie?.applies && <FreshieEvidence chain={w.chain} f={w.freshie} />}
              {!w.dormant?.applies && !w.freshie?.applies && (
                <Panel title="Signal evidence">
                  <p className="empty">
                    This wallet has not been called dormant or fresh, so there
                    is no dormancy or first-activity evidence to show. What it
                    WAS called is in Found because, above.
                  </p>
                </Panel>
              )}
            </section>

            <section id="inflows">
              <Inflows chain={w.chain} i={w.inflows} />
            </section>

            <section id="behaviour">
              <Behaviour b={w.behaviour} />
              <div className="grid two">
                <WalletDNAPanel d={w.dna} />
                <BehaviourChangePanel b={w.behaviour_change} />
              </div>
            </section>

            <section id="network">
              <Funding chain={w.chain} f={w.funding} r={w.relationships} />
              <LeaderFollowerPanel chain={w.chain} l={w.leader_follower} />
            </section>

            <section id="alerts">
              <AlertHistory chain={w.chain} a={w.alerts} from={from} />
              <Deployments chain={w.chain} d={w.deployments} />
            </section>

            <section id="lifecycle">
              <div className="grid side">
                <div>
                  <Panel title="Status and watcher"
                         note="Every move is stored with who made it and why.">
                    <StatusControl chain={w.chain} address={w.address}
                                   current={status}
                                   onDone={() => { d.reload(); dossier.reload(); }} />
                    <div style={{ marginTop: 8 }}>
                      <b className="small">Watcher: </b>
                      <WatcherControl chain={w.chain} address={w.address}
                                      status={watcher.status}
                                      onDone={() => { d.reload(); dossier.reload(); }} />
                    </div>
                    {!!(dos?.status_history ?? []).length && (
                      <Table
                        dense
                        head={["When", "Move", "Who", "Why"]}
                        rows={(dos?.status_history ?? []).map((h) => [
                          stamp(h.changed_at),
                          h.from_status ? `${h.from_status} → ${h.to_status}` : h.to_status,
                          h.changed_by ?? "—",
                          h.reason ?? <span className="muted">not given</span>,
                        ])}
                      />
                    )}
                  </Panel>
                  <WalletTrackPanel chain={w.chain} address={w.address}
                                    state={track.data}
                                    onChanged={() => { d.reload(); track.reload(); }} />
                </div>
                <div>
                  <Panel title="Scores"
                         note="Secondary to the evidence above. A dash is not enough evidence to judge — never a zero.">
                    <div className="stats tight">
                      <Stat label={<Term name="Discovery Value" />}
                            value={<ScoreChip value={dos?.discovery?.score?.score}
                                              lines={[dos?.discovery?.score?.reason].filter(Boolean) as string[]}
                                              cautions={dos?.discovery?.score?.missing}
                                              absent="fewer than 3 sightings — we cannot say" />}
                            hint="how much it has been worth to us" />
                      <Stat label={<Term name="Trust" />}
                            value={<ScoreChip value={dos?.trust?.score} band={dos?.trust?.band}
                                              lines={dos?.trust?.why}
                                              cautions={dos?.trust?.cautions}
                                              absent="too little evidence to rate our own confidence" />}
                            hint="how much to believe the rest" />
                      <Stat label={<Term name="Wallet Quality" />}
                            value={<ScoreChip value={scoreOf("smart_money")} />}
                            hint="how good a trader it looks like" />
                      <Stat label="Automation"
                            value={<ScoreChip value={scoreOf("bot")} good={101} poor={-1} />}
                            hint="high is not bad — it means the buy says less about conviction" />
                    </div>
                    {SHOWN_SCORES.map((k) => (
                      <Meter key={k} label={k.replace(/_/g, " ")} value={scoreOf(k)} />
                    ))}
                  </Panel>
                  <Panel title="Trading style"
                         note={(dos?.style?.styles ?? []).length
                           ? dos?.style?.note : undefined}>
                    {(dos?.style?.styles ?? []).map((s) => (
                      <div key={s.label} className="style-row">
                        <b>{s.label}</b>
                        <Badge tone={s.confidence === "high" ? "ok" : "muted"}>
                          {s.confidence}
                        </Badge>
                        <ul>{s.evidence.map((e) => <li key={e}>{e}</li>)}</ul>
                      </div>
                    ))}
                    {!(dos?.style?.styles ?? []).length && (
                      <p className="empty">
                        No style could be decided from what is recorded.
                      </p>
                    )}
                  </Panel>
                  <Panel title="Why we know this wallet"
                         note="One row per token that taught us something.">
                    <Table
                      dense
                      head={["Token", "Found as", "Sightings", "Best signal", "Last"]}
                      rows={(w.discovery_context?.trail ?? []).map((t) => [
                        <Link to={`/admin/tokens/${w.chain}/${t.token}`}>
                          {t.symbol || short(t.token, 6, 4)}
                        </Link>,
                        t.alert_type ?? t.source ?? "—",
                        num(t.sightings),
                        <ScoreChip value={t.best_signal} />,
                        `${ago(t.last_seen)} ago`,
                      ])}
                      empty="Nothing recorded."
                    />
                  </Panel>
                  <Action label="Recompute profile" path="/jobs/refresh-profile"
                          body={{ chain: w.chain, wallet: w.address }}
                          onDone={() => dossier.reload()} />
                </div>
              </div>
            </section>

            <section id="coverage">
              <Coverage c={w.coverage} chain={w.chain} address={w.address} />
              <details className="pipeline-detail">
                <summary>How every number on this page is computed</summary>
                <Table
                  dense
                  head={["Rule", "What it means"]}
                  rows={Object.entries(w.methodology ?? {}).map(([k, v]) => [
                    <b>{k.replace(/_/g, " ")}</b>, v,
                  ])}
                />
              </details>
            </section>
          </>
        );
      }}
    </Body>
  );
}

/** The trade ledger with its own filter bar and pager. */
function TradeLedgerWithFilters({
  chain, t, side, setSide, q, setQ, sort, setSort, offset, setOffset,
}: {
  chain: string; t: Intel["trades"];
  side: string; setSide: (v: string) => void;
  q: string; setQ: (v: string) => void;
  sort: string; setSort: (v: string) => void;
  offset: number; setOffset: (v: number) => void;
}) {
  return (
    <TradeLedger
      chain={chain}
      t={t}
      actions={
        <span className="tabs">
          {[["", "All"], ["buy", "Buys"], ["sell", "Sells"]].map(([v, l]) => (
            <button key={v || "all"} className={side === v ? "active" : ""}
                    onClick={() => setSide(v)}>{l}</button>
          ))}
        </span>
      }
      filters={
        <div className="filters">
          <input value={q} placeholder="token, ticker or signature"
                 aria-label="Search trades"
                 onChange={(e) => setQ(e.target.value)} />
          <select value={sort} onChange={(e) => setSort(e.target.value)}
                  aria-label="Order trades by">
            {(t.sortable ?? ["ts"]).map((k) => (
              <option key={k} value={k}>by {k}</option>
            ))}
          </select>
          <Pager offset={offset} limit={t.limit ?? 50} total={t.total}
                 onOffset={setOffset} />
        </div>
      }
    />
  );
}

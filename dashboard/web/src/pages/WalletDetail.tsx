// One wallet, as an investigation terminal.
//
// The page is ordered by the questions somebody actually opens a wallet to
// settle, in the order they ask them:
//
//   1  why am I looking at this wallet          FOUND BECAUSE · MOST RECENTLY SEEN
//   2  what is it worth                         FINANCIAL SNAPSHOT
//   3  how has it performed, and over what       P&L (a period, or a custom range)
//   4  what is it holding now                    TOP 5 HOLDINGS (refreshable)
//   5  what were its best and worst results      WINS / LOSSES (custom query)
//   6  everything else, one section at a time    DETAILS: evidence, inflows,
//                                                behaviour & DNA, network,
//                                                alerts, lifecycle, coverage
//
// .172: short on purpose. The full trade/token tables, the activity feed and
// the trade replay were removed on request; the page is a summary to read
// in one screen, not a ledger to scroll.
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
import { TrackWalletModal } from "../components/TrackWalletModal";
import { QualityPanel, WalletCharts, WalletMetrics } from "../components/WalletQuality";
import { ForwardReturns } from "../components/ForwardReturns";
import { TradeQuality } from "../components/TradeQuality";
import { LinkedWallets } from "../components/LinkedWallets";
import { NicknameEditor } from "../components/NicknameEditor";
import type { OperatorGroup } from "../lib/operators";
import { PinButton } from "../components/Workspace";
import { Meter } from "../lib/charts";
import { Term } from "../lib/glossary";
import { Dossier, Tracking, exportWallet, type Status } from "../lib/intel";
import {
  AlertHistory, Behaviour, BehaviourChangePanel, Coverage, DormantEvidence,
  FinancialSnapshot, FoundBecause, FreshieEvidence, Funding, Inflows, Outcomes,
  PnlPanel, ReconciliationNotes,
  TopHoldings, WalletDNAPanel, LeaderFollowerPanel, dur,
} from "../components/WalletIntel";
import { api } from "../lib/api";
import { useLive } from "../lib/refresh";
import { useNickname } from "../lib/nicknames";
import { scrollBehavior } from "../lib/motion";
import { useUrlState } from "../lib/urlstate";
import { useVisit } from "../lib/workspace";
import { inferFrom, intelPath, type Intel } from "../lib/walletintel";
import {
  Action, Badge, Body, Chain, Copy, Panel, StaleNote, Stat, Table, ago, explorer,
  num, short, stamp,
} from "../lib/ui";

/** "first seen 3d ago · last seen 2h ago" -- section 37's identity: when
 *  RayTrack first and last saw this wallet, from the profile's
 *  `first_observed` / `last_observed`. A side never seen says so rather
 *  than printing a dash that reads like "just now". */
function seenWords(first: number | null | undefined,
                   last: number | null | undefined): string {
  return `first seen ${first ? `${ago(first)} ago` : "not recorded"} · `
    + `last seen ${last ? `${ago(last)} ago` : "not recorded"}`;
}

const SECTIONS: [string, string][] = [
  ["found", "Found because"],
  ["money", "Financials"],
  ["performance", "P&L"],
  ["holdings", "Top holdings"],
  ["results", "Wins & losses"],
  // Added BELOW the owner's sections, never between them: the layout above
  // is pinned (test_the_wallet_page_keeps_the_layout_the_owner_chose).
  ["quality", "Why it matters"],
  ["metrics", "Performance"],
  ["charts", "Charts"],
  // .389, the same rule: added below, never between.
  ["forward", "Followability"],
  // Metrics, the same rule: below Followability, never between.
  ["trade-quality", "Trade quality"],
  ["linked", "Linked wallets"],
  ["details", "Details"],
];

const SHOWN_SCORES = ["smart_money", "trader", "bot", "whale", "kol_like",
                      "sniper", "machine", "arbitrage", "investor",
                      "market_maker"];

// A glide only for a viewer who has not asked for less motion. This was a
// hard-coded "smooth", the one scroll on the dashboard that ignored
// `prefers-reduced-motion`.
function jump(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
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
  // Section 38: the wallet's one nickname, from the session's map (one
  // fetch for the whole app, never a clock). Read here, not inside the
  // Body callback, so the hook runs on every render.
  const nick = useNickname(address);

  const [horizon, setHorizon] = useUrlState<string>("h", "30d");
  // One lower section at a time (.172): signal evidence, inflows, behaviour,
  // network, alerts, lifecycle and coverage were seven stacked panels and most
  // of the page's length. Empty means none open.
  const [detail, setDetail] = useUrlState<string>("more", "");
  const [outcomeOrder, setOutcomeOrder] = useUrlState<string>("res", "pnl");

  const intelUrl = intelPath(chain, address, from,
                             { outcome_order: outcomeOrder });
  const d = useLive<Intel>(intelUrl, { interval: 90 });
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
  // A RAW `setInterval` IS A SECOND CLOCK. It ignored Pause, the speed
  // control, the hidden-tab slowdown and the failure backoff that every
  // other read on this dashboard obeys -- so a wallet page left open in a
  // background tab kept hitting the intel route every ten seconds while
  // the app believed it was paused, and a failing route was retried at
  // full speed for ever. The shared store already has a mechanism for
  // "poll faster while something is in flight": ask it for a shorter
  // interval, and stop asking when the read is done.
  //
  // `useLive` takes the FASTEST interval any reader of a path asked for,
  // so this second subscription speeds up the page's own read rather than
  // making a separate one.
  useLive<unknown>(intelUrl, { interval: 10, skip: !reading });
  const [asked, setAsked] = useState("");
  const [trackOpen, setTrackOpen] = useState(false);
  useEffect(() => {
    const key = `${chain}:${address}`;
    // OPENING A WALLET PROMOTES ITS READ, it does not merely start one.
    //
    // This asked only when the state was NOT_STARTED. A wallet the
    // discovery sweep had already queued in the background was therefore
    // left exactly where it was -- behind 362 other jobs, the oldest of
    // them 24 hours old, measured on production. The page then said
    // "queued" for ever and every figure on it stayed NOT MEASURED,
    // which reads as broken rather than as waiting.
    //
    // `request` keeps the BEST priority on conflict and `_held_back`
    // exempts anything under priority 3, so asking again for a QUEUED
    // wallet moves it to the front of the queue and past the hourly
    // Helius hold-back. Somebody is looking at this one; that is what
    // priority is for.
    if (!(bfState === "NOT_STARTED" || bfState === "QUEUED")
        || asked === key) return;
    setAsked(key);
    api.post(`/wallets/${chain}/${address}/backfill`, {})
      .then(() => window.setTimeout(() => d.reload(), 20000))
      .catch(() => undefined);
  }, [bfState, chain, address, asked, d]);
  const track = useLive<Tracking>(`/intel/wallets/${chain}/${address}/tracking`,
                                  { interval: 60 });


  useVisit("wallet", chain && address ? `/admin/wallets/${chain}/${address}` : null,
           address ? (nick ?? short(address, 6, 4)) : null, undefined, chain);
  useCrumbName(`/admin/wallets/${chain}/${address}`,
               address ? (nick ?? short(address, 6, 4)) : null);


  return (
    <>
    {/* Only when a refresh FAILED. This page has no freshness strip, so a
        wallet document from before the failure looked current. Above the
        page rather than inside it: the layout under it is the owner's. */}
    <StaleNote reads={[
      { what: "the wallet document", ...d },
      { what: "its scores and lifecycle", ...dossier },
      { what: "its tracking settings", ...track },
    ]} />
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
        // The operator group this wallet sits in, from the SAME document (the
        // terminal's quality section) -- a panel with its own read would be
        // a new clock on a page pinned to its reads.
        const group: OperatorGroup | null = w.quality?.operator_group ?? null;

        return (
          <>
            <div className="detail-head">
              <div>
                {/* The title slot names the wallet when it has a name;
                    the full address stays on the line below, so the
                    identity is never hidden behind a label. */}
                <h1 className={nick ? "wallet-title" : "mono"}>
                  {nick ?? short(w.address, 10, 8)}
                  <NicknameEditor address={w.address} showLabel />
                </h1>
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
                           title={l.source === "tracked as"
                             ? "The name somebody saved this wallet under in their own list"
                             : `per ${l.source}`}>
                      {l.source === "tracked as" ? `tracked as ${l.label}` : l.label}
                    </Badge>
                  ))}
                  {p.age_seconds != null && (
                    <span className="muted small" title={p.age_basis ?? undefined}>
                      {dur(p.age_seconds)} old
                      {p.tx_count != null
                        ? ` · ${num(p.tx_count)}${p.tx_count_exact ? "" : "+"} txs`
                        : ""}
                    </span>
                  )}
                  <span className="muted small"
                        title={`RayTrack first saw it ${stamp(p.first_observed)}; last ${stamp(p.last_observed)}`}>
                    {seenWords(p.first_observed, p.last_observed)}
                  </span>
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
                {/* Owner section 39: [Track] opens the small in-page
                    modal and tracks through the ONE service. The scheduled
                    digest stays in the lifecycle view below. */}
                <button aria-haspopup="dialog" onClick={() => setTrackOpen(true)}>Track</button>
                {trackOpen && (
                  <TrackWalletModal chain={w.chain} address={w.address}
                                    onClose={() => setTrackOpen(false)}
                                    onTracked={() => d.reload()} />
                )}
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
                  label: nick ?? short(w.address, 6, 4), chain: w.chain,
                }} />
              </div>
            </div>

            <nav className="section-jump" aria-label="Sections">
              {SECTIONS.filter(([id]) => id !== "linked" || group).map(([id, label]) => (
                <button key={id} onClick={() => jump(id)}>{label}</button>
              ))}
            </nav>

            <section id="found">
              <FoundBecause chain={w.chain} d={w.discovery_context} />
            </section>

            {/* A dormant wallet's evidence leads (hardening brief, Part 22):
                when it slept, when it woke, what it bought, at what cap, and
                what that re-entry returned. It sat behind the Details tabs,
                so a wallet ranked on dormant returns showed no evidence. */}
            {w.dormant?.applies && (
              <section id="dormancy">
                <DormantEvidence chain={w.chain} d={w.dormant} />
              </section>
            )}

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
              <PnlPanel chain={w.chain} address={w.address} p={w.performance}
                        horizon={horizon} onHorizon={setHorizon} />
            </section>

            {/* Top five holdings only: the full open/closed position tables,
                token performance and the trade activity feed were removed on
                request -- the wins and losses below carry the results. */}
            <section id="holdings">
              <TopHoldings chain={w.chain} h={w.holdings}
                           address={w.address} onRefreshed={d.reload} />
            </section>

            <section id="results">
              <Outcomes chain={w.chain} o={w.outcomes} order={outcomeOrder}
                        onOrder={setOutcomeOrder} address={w.address} />
            </section>

            {/* The quality engine (.387), from the SAME request -- the
                terminal's `quality` section and the horizon table the P&L
                panel above reads, so no new clock and no second figure.
                Separate verdicts, never one score; every one opens to its
                evidence and to what the next rung still needs. */}
            <section id="quality">
              <QualityPanel q={w.quality} generatedAt={w.generated_at} />
            </section>

            <section id="metrics">
              <WalletMetrics p={w.performance} q={w.quality} />
            </section>

            <section id="charts">
              <WalletCharts p={w.performance} positions={w.positions} />
            </section>

            {/* What the token did after the wallet's OWN buys, from the
                same request (the terminal's quality section). Sampled, and
                says so; an unknown horizon is UNKNOWN, never 0%. */}
            <section id="forward">
              <ForwardReturns f={w.quality?.forward_returns} />
            </section>

            {/* Entry quality, capture, exit efficiency and size, from the
                same document (no new clock); the per-buy table loads only
                when opened. Added below Followability, never between. */}
            <section id="trade-quality">
              <TradeQuality chain={w.chain} address={w.address}
                            t={w.quality?.trade_quality} />
            </section>

            {/* Only when the wallet is in an operator group: evidence and
                strength (POSSIBLE / LIKELY), never "verified". */}
            {group && (
              <section id="linked">
                <LinkedWallets chain={w.chain} address={w.address} group={group} />
              </section>
            )}

            <section id="details">
              <Panel title="Details"
                     note="Everything else about this wallet, one section at a time."
                     actions={
                       <span className="tabs">
                         <button className={detail === "evidence" ? "active" : ""}
                                 onClick={() => setDetail(detail === "evidence" ? "" : "evidence")}>Signal evidence</button>
                         <button className={detail === "inflows" ? "active" : ""}
                                 onClick={() => setDetail(detail === "inflows" ? "" : "inflows")}>Inflows</button>
                         <button className={detail === "behaviour" ? "active" : ""}
                                 onClick={() => setDetail(detail === "behaviour" ? "" : "behaviour")}>Behaviour & DNA</button>
                         <button className={detail === "network" ? "active" : ""}
                                 onClick={() => setDetail(detail === "network" ? "" : "network")}>Funding & network</button>
                         <button className={detail === "alerts" ? "active" : ""}
                                 onClick={() => setDetail(detail === "alerts" ? "" : "alerts")}>Alerts</button>
                         <button className={detail === "lifecycle" ? "active" : ""}
                                 onClick={() => setDetail(detail === "lifecycle" ? "" : "lifecycle")}>Lifecycle</button>
                         <button className={detail === "coverage" ? "active" : ""}
                                 onClick={() => setDetail(detail === "coverage" ? "" : "coverage")}>Coverage</button>
                       </span>
                     }>
                {!detail && (
                  <p className="muted small">
                    Pick a section above. Nothing loads below until you do.
                  </p>
                )}
              </Panel>
              {detail === "evidence" && (<>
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
            </>)}
              {detail === "inflows" && (<>
              <Inflows chain={w.chain} i={w.inflows} />
            </>)}
              {detail === "behaviour" && (<>
              <Behaviour b={w.behaviour} />
              <div className="grid two">
                <WalletDNAPanel d={w.dna} />
                <BehaviourChangePanel b={w.behaviour_change} />
              </div>
            </>)}
              {detail === "network" && (<>
              <Funding chain={w.chain} f={w.funding} r={w.relationships} />
              <LeaderFollowerPanel chain={w.chain} l={w.leader_follower} />
            </>)}
              {detail === "alerts" && (<>
              <AlertHistory chain={w.chain} a={w.alerts} from={from} />
            </>)}
              {detail === "lifecycle" && (<>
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
            </>)}
              {detail === "coverage" && (<>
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
            </>)}
            </section>
          </>
        );
      }}
    </Body>
    </>
  );
}

/** The trade ledger with its own filter bar and pager. */

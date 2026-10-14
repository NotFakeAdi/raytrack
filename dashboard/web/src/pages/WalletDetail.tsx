// One wallet, on one concise screen.
//
// The owner, 2026-10-14, of the previous page (twelve header buttons, two
// sighting cards with the same content, money cards reading "not read",
// holding cards reading NOT MEASURED / "press refresh", a wins table whose
// three entry columns read "fetching", eleven verdict chips, three panels
// of tiles and two of UNKNOWN): "it's exactly what I need but it's too
// scattered ... you really think I am gonna read this long to see a wallet?
// hell na." So the page is, in order, for EVERY wallet:
//
//   1  ONE header card      name, chain, address, the verdict and follow
//                           words, when it was seen; Track · Run recent
//                           checkup · Copy link · Explorer · ONE ••• menu;
//                           "Found because" as one line under it
//   2  the figure strip     equal tiles, MEASURED figures only, and one
//                           muted line of how much of the record they read;
//                           under it ONE Recent checkup panel, only once a
//                           checkup ran (owner, 2026-10-14, section 9)
//   3  Why · Windows        four reasons and the four verdicts that decide;
//                           measured windows only
//   4  Open positions       priced bags in a table; the rest in ONE line
//   5  Wins & losses        one table, five best and five worst
//   6  Linked wallets       a line and the strongest direct links
//   7  Full analysis        ONE collapsed <details>: every other block, each
//                           LEFT OUT when it has no measured value
//
// A figure the record cannot produce is left out, never drawn as a tile or
// a row that says so -- and never a zero: unknown is not zero.
//
// **One request builds all of it.** `/wallets/{chain}/{address}/intelligence`
// returns every section from one ledger read; the paged tables call their own
// route only once the operator sorts, filters or pages one of them.

import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom";
import { ScoreChip } from "../components/DataTable";
import { previousPath, useCrumbName } from "../components/Breadcrumbs";
import { ExportMenu, StatusControl, WatcherControl } from "../components/WalletActions";
import { WalletTrackPanel } from "../components/WalletTrackPanel";
import { TrackWalletModal } from "../components/TrackWalletModal";
import {
  QUALITY_TONES, QualityPanel, WalletCharts, WalletMetrics, WalletRecency, WalletWhy,
  WalletWindows, followTone, followWord,
} from "../components/WalletQuality";
import { ForwardReturns } from "../components/ForwardReturns";
import { TradeQuality } from "../components/TradeQuality";
import { LinkedWallets, SharedFundersPanel } from "../components/LinkedWallets";
import { NicknameEditor } from "../components/NicknameEditor";
import {
  CheckupButton, CheckupPanel, checkupPath, type CheckupStatus,
} from "../components/RecentCheckup";
import { RosterButton } from "../components/RosterAction";
import type { OperatorGroup } from "../lib/operators";
import { PinButton } from "../components/Workspace";
import { Meter } from "../lib/charts";
import { Term } from "../lib/glossary";
import { Icon } from "../lib/icons";
import { Dossier, Tracking, exportWallet, type Status } from "../lib/intel";
import {
  AlertHistory, Behaviour, BehaviourChangePanel, ConfidenceLine, Coverage,
  DormantEvidence, DormantLine, FoundLine, FreshieEvidence, Funding, Inflows,
  OpenPositions, OutsideLedger, Outcomes, PnlPanel, ReconciliationNotes, WalletDNAPanel,
  WalletKpis, WinsLosses, LeaderFollowerPanel, dur,
} from "../components/WalletIntel";
import { api } from "../lib/api";
import { useLive } from "../lib/refresh";
import { useNickname } from "../lib/nicknames";
import { useUrlState } from "../lib/urlstate";
import { useVisit } from "../lib/workspace";
import { inferFrom, intelPath, type Intel } from "../lib/walletintel";
import {
  Action, Badge, Body, Chain, Copy, Panel, StaleNote, Stat, Table, ago, explorer,
  num, short, stamp, useAnchorPopover,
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

const SHOWN_SCORES = ["smart_money", "trader", "bot", "whale", "kol_like",
                      "sniper", "machine", "arbitrage", "investor",
                      "market_maker"];

const lower = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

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

/**
 * The header's verdict word: the GOOD-ROSTER label when the wallet is on
 * the roster (the word the Good wallets tab prints, from the same table),
 * else its trader quality. Never "not good": a wallet off the roster, or a
 * roster read that failed, shows what the engine measured, nothing more.
 */
function VerdictWord({ q }: { q: Intel["quality"] }) {
  if (q?.roster?.good) {
    // A member whose record no longer meets the rule is still a member
    // (membership is permanent): said beside the word, never instead of it.
    const warn = q.roster.warnings?.[0];
    return (
      <>
        <Badge tone="ok" title={q.roster.reason ?? "on the good-wallet roster"}>
          good · {lower(q.roster.label) || "on the roster"}
        </Badge>
        {warn && (
          <Badge tone="warn"
                 title={`${warn.text}${warn.since ? ` since ${stamp(warn.since)}` : ""}${warn.why ? `: ${warn.why}` : ""}. Still on Good Wallets until removed by hand.`}>
            {warn.kind === "lapsed" ? "under the rule now" : warn.text}
          </Badge>
        )}
      </>
    );
  }
  if (q?.roster?.removed) {
    return (
      <Badge tone="muted"
             title={`Removed from Good Wallets by hand ${ago(q.roster.removed.at)} ago${q.roster.removed.note ? `: ${q.roster.removed.note}` : ""}. Never re-added by itself; Add back is in the ••• menu.`}>
        removed by you
      </Badge>
    );
  }
  if (!q?.trader_quality) return null;
  return (
    <Badge tone={QUALITY_TONES.quality[q.trader_quality] ?? "muted"}
           title="trader quality, from the ledger's own figures">
      {lower(q.trader_quality)}
    </Badge>
  );
}

/**
 * ONE "•••" menu for everything that is not Track, Copy or Explorer: the
 * lifecycle moves, the watcher, compare, the four export formats and pin
 * (they were nine separate controls across the header). Fixed and
 * portalled (`useAnchorPopover`), like the table rows' menu.
 */
function MoreMenu({ chain, address, status, watcher, label, roster, onDone }: {
  chain: string; address: string; status: Status; watcher?: string;
  label: string; roster?: NonNullable<Intel["quality"]>["roster"]; onDone: () => void;
}) {
  const menu = useAnchorPopover();
  // The owner's manual roster action (master prompt 6.2): Remove for a
  // member, Add back for a wallet the owner removed -- each behind its own
  // dialog naming the wallet. Neither for any other wallet (the rule adds
  // those), nor when the roster read failed (nothing is guessed).
  const rosterMode = roster?.good ? "remove" as const
    : roster?.removed ? "restore" as const : null;
  return (
    <>
      <button ref={menu.anchor} className="ghost icon-only" title="More actions"
              aria-label="More actions" aria-haspopup="menu" aria-expanded={menu.open}
              onMouseDown={menu.mark} onClick={menu.toggle}>
        <Icon name="more" size={16} />
      </button>
      {menu.portal(
        <div className="row-menu-pop wd-menu" role="menu" aria-label="Wallet actions"
             style={menu.at ?? undefined} onMouseDown={menu.mark}>
          <div className="wd-menu-row">
            <span className="wd-menu-k">Lifecycle</span>
            <StatusControl chain={chain} address={address} current={status}
                           onDone={onDone} compact />
          </div>
          <div className="wd-menu-row">
            <span className="wd-menu-k">Monitor</span>
            <WatcherControl chain={chain} address={address} status={watcher} onDone={onDone} />
          </div>
          {rosterMode && (
            <div className="wd-menu-row">
              <span className="wd-menu-k">Good wallets</span>
              <RosterButton chain={chain} address={address} mode={rosterMode}
                            className={rosterMode === "remove" ? "tiny ghost danger-text" : "tiny"}
                            label={rosterMode === "remove" ? "Remove from Good Wallets…" : "Add back to Good Wallets…"}
                            onDone={onDone} />
            </div>
          )}
          <div className="wd-menu-row">
            <ExportMenu label="Export" run={(f) => exportWallet(chain, address, f)} />
          </div>
          <div className="wd-menu-row">
            <Link className="button-link tiny" to={`/admin/compare?w=${chain}:${address}`}>
              Compare
            </Link>
            <PinButton entity={{
              kind: "wallet", href: `/admin/wallets/${chain}/${address}`, label, chain,
            }} />
          </div>
        </div>,
      )}
    </>
  );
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
  // network, alerts, lifecycle and coverage. Empty means none open.
  const [detail, setDetail] = useUrlState<string>("more", "");
  const [outcomeOrder, setOutcomeOrder] = useUrlState<string>("res", "pnl");
  // Full analysis renders only while open: a closed <details> still mounts
  // its children, and nine panels nobody opened are nine renders per poll.
  // A Details tab in the URL opens it, so a shared link lands where it was.
  const [full, setFull] = useState(!!detail);

  // No outcome order on the document: Wins & losses says "best ... worst",
  // which only the P&L order makes true, and Full analysis's By ROI / By
  // capital asks its own outcomes route -- re-sorting one table no longer
  // re-reads the whole wallet (the review: "the wins and losses note can
  // be wrong" with `res=roi` set).
  const intelUrl = intelPath(chain, address, from);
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
  // RECENT CHECKUP (owner, 2026-10-14, section 9). Read once -- it changes
  // only when somebody presses the button -- and every 2s while one runs,
  // through the same shared store (a second reader of the same path, like
  // the history read's poll above). When a NEW result lands, the wallet
  // document re-reads: the checkup wrote new trades and a new verdict.
  // Keyed on the result's finish time, never on seeing RUNNING: a checkup
  // with nothing to read finishes before the first poll, and the strip
  // above the panel kept the old figures beside the new result (QA).
  const ckPath = checkupPath(chain, address);
  const ck = useLive<CheckupStatus>(ckPath, { interval: 0 });
  const ckRunning = ck.data?.running === true;
  useLive<unknown>(ckPath, { interval: 2, skip: !ckRunning });
  const ckFin = ck.data ? (ck.data.finished_at ?? 0) : undefined;
  const ckSeen = useRef<{ path: string; fin: number } | null>(null);
  useEffect(() => {
    if (ckFin === undefined) return;
    const seen = ckSeen.current;
    ckSeen.current = { path: ckPath, fin: ckFin };
    if (seen && seen.path === ckPath && ckFin && ckFin !== seen.fin) d.reload();
  }, [ckFin, ckPath, d]);


  useVisit("wallet", chain && address ? `/admin/wallets/${chain}/${address}` : null,
           address ? (nick ?? short(address, 6, 4)) : null, undefined, chain);
  useCrumbName(`/admin/wallets/${chain}/${address}`,
               address ? (nick ?? short(address, 6, 4)) : null);


  return (
    <>
    {/* Only when a refresh FAILED. This page has no freshness strip, so a
        wallet document from before the failure looked current. */}
    <StaleNote reads={[
      { what: "the wallet document", ...d },
      { what: "its scores and lifecycle", ...dossier },
      { what: "its tracking settings", ...track },
      { what: "its recent checkup", ...ck },
    ]} />
    <Body live={d} rows={10}>
      {(w) => {
        if (!w.ok) {
          return <p className="empty">{w.reason ?? "No wallet record."}</p>;
        }
        const p = w.profile;
        const q = w.quality;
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
        const link = explorer(w.chain, "addr", w.address);
        const reload = () => { d.reload(); dossier.reload(); };
        const lastTrade = w.financials?.last_trade_ts;

        return (
          <>
            <div className="detail-head wd-head">
              <div className="wd-id">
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
                  <VerdictWord q={q} />
                  {/* Named as the follow verdict unless it names itself:
                      seen in the browser, an UNPROVEN trader beside an
                      UNPROVEN follow read as one word printed twice. */}
                  {q?.follow?.state && (
                    <Badge tone={followTone(q.follow)} title={(q.follow.why ?? []).join("\n") || undefined}>
                      {/follow/.test(followWord(q.follow))
                        ? followWord(q.follow) : `follow: ${followWord(q.follow)}`}
                    </Badge>
                  )}
                  {status !== "OBSERVED" && (
                    <Badge tone={status === "WATCHER" ? "ok" : "info"}>{status.toLowerCase()}</Badge>
                  )}
                  {p.tracked && (
                    <Badge tone="ok" title="Every swap this wallet makes is streamed to RayTrack">
                      tracked{p.tracked.tier ? ` · ${p.tracked.tier}-tier` : ""}
                    </Badge>
                  )}
                  {watcher.status === "active" && <Badge tone="ok">watcher</Badge>}
                </div>
                <div className="wd-meta"
                     title={`RayTrack first saw it ${stamp(p.first_observed)}; last ${stamp(p.last_observed)}${p.age_basis ? ` · age: ${p.age_basis}` : ""}`}>
                  {seenWords(p.first_observed, p.last_observed)}
                  {lastTrade ? ` · last trade ${ago(lastTrade)} ago` : ""}
                  {p.age_seconds != null ? ` · ${dur(p.age_seconds)} old` : ""}
                  {p.tx_count != null ? ` · ${num(p.tx_count)}${p.tx_count_exact ? "" : "+"} txs` : ""}
                  {(p.labels ?? []).slice(0, 2).map((l) => (
                    <span key={`${l.label}:${l.source}`} className="qchip"
                          title={l.source === "tracked as"
                            ? "The name somebody saved this wallet under in their own list"
                            : `per ${l.source}`}>
                      {l.source === "tracked as" ? `tracked as ${l.label}` : l.label}
                    </span>
                  ))}
                </div>
              </div>
              <div className="detail-actions">
                {/* Owner section 39: [Track] opens the small in-page
                    modal and tracks through the ONE service. */}
                <button className="primary" aria-haspopup="dialog" onClick={() => setTrackOpen(true)}>Track</button>
                {trackOpen && (
                  <TrackWalletModal chain={w.chain} address={w.address}
                                    onClose={() => setTrackOpen(false)}
                                    onTracked={() => d.reload()} />
                )}
                {/* Owner section 9: what changed since the last checkup.
                    Its result is ONE panel under the figure strip. */}
                <CheckupButton chain={w.chain} address={w.address} status={ck.data}
                               onStarted={() => ck.reload()} />
                <Copy value={`${window.location.origin}/admin/wallets/${w.chain}/${w.address}`}
                      label="Copy link" />
                {link && (
                  <a className="button-link" href={link} target="_blank" rel="noreferrer">Explorer ↗</a>
                )}
                <MoreMenu chain={w.chain} address={w.address} status={status}
                          watcher={watcher.status} label={nick ?? short(w.address, 6, 4)}
                          roster={q?.roster} onDone={reload} />
              </div>
              <section id="found" className="wd-found-row">
                <FoundLine chain={w.chain} d={w.discovery_context} />
              </section>
            </div>

            {/* What the ledger is waiting on, said above the numbers it
                explains -- a figure left out beside a running read is a
                different fact from one left out with none. */}
            {bf && bfState && bfState !== "COMPLETE" && (
              <p className="gap-note wd-line">
                {reading ? (
                  <>
                    <b>Reading this wallet's history</b> ({bfState.toLowerCase()}
                    {bf.provider ? ` · ${bf.provider}` : ""}
                    {bf.tx_seen ? ` · ${bf.tx_seen.toLocaleString()} transactions so far` : ""}).
                    The figures fill in as it lands; this page re-checks every 10s.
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
                  <><b>History not read yet.</b> Figures are what alerts recorded.</>
                )}
              </p>
            )}

            {/* A dormant wallet's evidence leads (hardening brief, Part 22),
                in one line; the full panel is in Full analysis. */}
            {w.dormant?.applies && (
              <section id="dormancy">
                <DormantLine chain={w.chain} d={w.dormant} />
              </section>
            )}

            <section id="money">
              <WalletKpis f={w.financials} p={w.performance}
                          mode={w.profile?.coverage_mode ?? q?.coverage_mode} />
              <ConfidenceLine f={w.financials} p={w.performance} q={q} r={w.reconciliation} />
            </section>

            {(ckRunning || ck.data?.result || ck.data?.state === "INTERRUPTED") && (
              <section id="checkup">
                <CheckupPanel chain={w.chain} s={ck.data} />
              </section>
            )}

            <div className="wd-pair">
              <section id="quality">
                <WalletWhy q={q} />
              </section>
              <section id="windows">
                <WalletWindows p={w.performance} />
              </section>
            </div>

            <section id="holdings">
              <OpenPositions chain={w.chain} rows={w.positions?.open ?? w.holdings?.rows}
                             verified={(w.positions?.holding_verified
                                        ?? w.financials?.holding_verified) === true} />
            </section>

            <section id="results">
              <WinsLosses chain={w.chain} o={w.outcomes} />
            </section>

            {/* Only when the wallet is in an operator group: evidence and
                strength (POSSIBLE / LIKELY), never more than that. */}
            {group && (
              <section id="linked">
                <LinkedWallets chain={w.chain} address={w.address} group={group} />
              </section>
            )}
            {(w.quality?.shared_funders?.rows?.length ?? 0) > 0 && (
              <section id="funders">
                <SharedFundersPanel chain={w.chain} f={w.quality!.shared_funders!} />
              </section>
            )}

            <details className="wd-full" open={full}
                     onToggle={(e) => setFull((e.currentTarget as HTMLDetailsElement).open)}>
              <summary>Full analysis</summary>
              {full && (<>
            {w.dormant?.applies && (
              <section id="dormancy-evidence">
                <DormantEvidence chain={w.chain} d={w.dormant} />
              </section>
            )}

            {/* Every verdict with its reasons (.387): separate verdicts,
                never one score. */}
            <section id="verdicts">
              <QualityPanel q={w.quality} generatedAt={w.generated_at} />
            </section>

            <section id="performance">
              <PnlPanel chain={w.chain} address={w.address} p={w.performance}
                        horizon={horizon} onHorizon={setHorizon} />
            </section>

            <section id="metrics">
              <WalletMetrics p={w.performance} q={w.quality} />
            </section>

            {/* Every window the ledger computes (60D, 180D, Last 100 too),
                measured rows only, on the same win-rate records. */}
            <section id="every-window">
              <WalletRecency p={w.performance} />
            </section>

            <section id="charts">
              <WalletCharts p={w.performance} positions={w.positions} />
            </section>

            <section id="outcomes">
              <Outcomes chain={w.chain} o={w.outcomes} order={outcomeOrder}
                        onOrder={setOutcomeOrder} address={w.address} />
            </section>

            {/* What the token did after the wallet's OWN buys, from the
                same request (the terminal's quality section). Drawn only
                when something was measured forward. */}
            {w.quality?.forward_returns?.stats && (
              <section id="forward">
                <ForwardReturns f={w.quality?.forward_returns} />
              </section>
            )}

            {/* Entry quality, capture, exit efficiency and size, from the
                same document (no new clock); the per-buy table loads only
                when opened. Drawn only when a buy was measured. */}
            {w.quality?.trade_quality?.measured && (
              <section id="trade-quality">
                <TradeQuality chain={w.chain} address={w.address}
                              t={w.quality?.trade_quality} />
              </section>
            )}

            {/* Each figure's source, age and coverage, and why two of them
                disagree -- the full statements behind the one line. */}
            <section id="sources">
              <ReconciliationNotes r={w.reconciliation} />
              <OutsideLedger f={w.financials} />
            </section>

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
              </>)}
            </details>
          </>
        );
      }}
    </Body>
    </>
  );
}

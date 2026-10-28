// One wallet, on one concise screen.
//
// The owner, 2026-10-14, of the previous page (twelve header buttons, two
// sighting cards with the same content, money cards reading "not read",
// holding cards reading NOT MEASURED / "press refresh", a wins table whose
// three entry columns read "fetching", eleven verdict chips, three panels
// of tiles and two of UNKNOWN): "it's exactly what I need but it's too
// scattered ... you really think I am gonna read this long to see a wallet?
// hell na." So the page is, for EVERY wallet (the redesign override,
// 2026-10-15: "make visible structural changes to the actual pages" -- a
// hero, then a main + side composition):
//
//   1  THE HERO             (the summary card of the owner's reference
//                           164.png, bigger and with more room) name, chain
//                           · style, address, ONE verdict chip, when it was
//                           seen; the key figures as a row of KPI tiles,
//                           MEASURED only, the rest in one quiet line, one
//                           muted line of how much of the record they read;
//                           "Why it matters" in one sentence beside Track
//                           wallet and Run recent checkup, two equal
//                           actions; Copy link · Explorer · ONE ••• menu
//   2  MAIN                 the evidence: Performance (the realised line
//                           over time and the measured windows), Open
//                           positions (priced bags; the rest in ONE line),
//                           Wins & losses (five best, five worst)
//   3  SIDE                 the decision: ONE Recent checkup card, only once
//                           a checkup ran (owner, 2026-10-14, section 9) --
//                           the press opens it; Why it qualified (the
//                           reasons the hero did not say, the verdicts that
//                           decide); Found because; Linked wallets
//   4  Full analysis        ONE collapsed <details>: every other block, each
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
  MATTERS_LINES, QUALITY_TONES, QualityPanel, WalletCharts, WalletMetrics, WalletRecency,
  WalletWhy, WalletWindows, reasonWords, refusesFollow, whyLines, type Said,
} from "../components/WalletQuality";
import { ForwardReturns } from "../components/ForwardReturns";
import { TradeQuality } from "../components/TradeQuality";
import { LinkedWallets, SharedFundersPanel } from "../components/LinkedWallets";
import { NicknameEditor } from "../components/NicknameEditor";
import {
  CheckupButton, CheckupPanel, checkupPath, type CheckupStatus,
} from "../components/RecentCheckup";
import { RosterButton } from "../components/RosterAction";
import { WalletReplay } from "../components/WalletReplay";
import type { OperatorGroup } from "../lib/operators";
import { PinButton } from "../components/Workspace";
import { Meter } from "../lib/charts";
import { Term } from "../lib/glossary";
import { Icon } from "../lib/icons";
import { scrollBehavior } from "../lib/motion";
import { Dossier, Tracking, exportWallet, type Status } from "../lib/intel";
import {
  AlertHistory, Behaviour, BehaviourChangePanel, ConfidenceLine, Coverage,
  DormantEvidence, DormantLine, FoundBecause, FreshieEvidence, Funding, Inflows,
  OpenPositions, OutsideLedger, Outcomes, PnlPanel, ReconciliationNotes, WalletDNAPanel,
  WalletKpis, RecentPlays, LeaderFollowerPanel, dur,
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
import { EmptyBlock, ReadFailedBlock } from "../components/StateBlock";

/** "first seen 3d ago · last seen 2h ago" -- section 37's identity: when
 *  RayTrack first and last saw this wallet, from the profile's
 *  `first_observed` / `last_observed`. A side never seen says so rather
 *  than printing a dash that reads like "just now". */
function seenWords(first: number | null | undefined,
                   last: number | null | undefined): string {
  // Neither recorded: one phrase, not "first seen not recorded · last seen
  // not recorded" on the calm card (the wallet-pages QA, L8).
  if (!first && !last) return "no sighting recorded";
  return `first seen ${first ? `${ago(first)} ago` : "not recorded"} · `
    + `last seen ${last ? `${ago(last)} ago` : "not recorded"}`;
}

const SHOWN_SCORES = ["smart_money", "trader", "bot", "whale", "kol_like",
                      "sniper", "machine", "arbitrage", "investor",
                      "market_maker"];

const lower = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** The behaviour label (`intel/style.behaviour`) as the summary card's
 *  sub-line says it: "Solana · Swing trader" (the reference). UNKNOWN is
 *  left out -- an undecided label is not a style. */
const STYLE_WORDS: Record<string, string> = {
  SWING: "Swing trader", MOMENTUM: "Momentum trader", POSITION: "Position trader",
  SCALPER: "Scalper", SNIPER: "Sniper", ACCUMULATOR: "Accumulator",
  DISTRIBUTOR: "Distributor", MIXED: "Mixed style",
};

/** Reasons as ONE sentence ("a, b and c."), optionally led by a few words
 *  that say what they are reasons FOR. */
function sentence(lines: string[], lead = ""): string {
  const xs = lines.map((l) => l.trim().replace(/[.;,\s]+$/, "")).filter(Boolean);
  if (!xs.length) return "";
  const body = lead + (xs.length > 1
    ? `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}` : xs[0]);
  return `${body.charAt(0).toUpperCase()}${body.slice(1)}.`;
}

/** A sentence's first letter in capitals. */
const cap = (s: string) => `${s.charAt(0).toUpperCase()}${s.slice(1)}`;

/** The hero's identity mark (172.jpg's portfolio initial): the nickname's
 *  first two words' initials, else the address's first two characters
 *  after any "0x". Decoration only -- it is aria-hidden and claims nothing. */
function initialsOf(nick: string | null | undefined, address: string): string {
  const words = (nick ?? "").trim().split(/\s+/).filter(Boolean);
  if (words.length) {
    return words.slice(0, 2).map((x) => Array.from(x)[0] ?? "").join("").toUpperCase();
  }
  return address.replace(/^0x/i, "").slice(0, 2).toUpperCase();
}

/**
 * WHY IT MATTERS, in one sentence (the UX pass, 2026-10-14, the reference
 * 164.png), worded by where the wallet stands, its conclusion FIRST:
 *   - removed by the owner: that, then the record's first reasons;
 *   - a member under the rule: the lapse and its ONE reason, nothing else
 *     (the review: a 55-word sentence of three promotion reasons, the
 *     lapse, the engine's why and a hint, under "I'm not going to read this
 *     long"; the promotion reasons are the roster chip's hover);
 *   - a DO NOT FOLLOW the record decided (`refusesFollow`): "Do not follow"
 *     and its first reason. The review: a 0%, -$4.8K wallet read "Notable
 *     for 8 closed positions. Concerns: poor ..." under a grey "unproven"
 *     chip -- a conclusion kinder than its record, the deciding verdict
 *     several screens down;
 *   - otherwise the first `MATTERS_LINES` of the page's ONE reason list
 *     (`whyLines`: the roster's reason first, never a bare position count).
 * With no reason proven it says so, with what the next rung needs. The
 * Why block below starts after what this said (`said`): no reason and no
 * concern twice on one screen. A failed engine read draws nothing here:
 * the Why block says it, once.
 */
function mattersOf(q: Intel["quality"]): (Said & { text: string }) | null {
  if (!q?.evidence_state) return null;
  const lines = whyLines(q).slice(0, MATTERS_LINES);
  const r = q.roster;
  if (r?.removed) {
    const said = sentence(lines, "its record: ");
    return {
      text: `Removed from Good wallets by you${r.removed.at ? ` ${ago(r.removed.at)} ago` : ""}`
        + `${r.removed.note ? ` (${r.removed.note})` : ""}; it stays off until you add it back.`
        + (said ? ` ${said}` : ""),
      lines: lines.length, concerns: [] };
  }
  const lapsed = r?.good ? r.warnings?.find((x) => x.kind === "lapsed") : undefined;
  if (lapsed) {
    // A day, not a timestamp to the second: it is a sentence, not a log.
    const since = lapsed.since ? new Date(lapsed.since * 1000).toLocaleDateString(
      [], { month: "short", day: "numeric", year: "numeric" }) : "";
    const why = lapsed.why ? reasonWords(lapsed.why.split(/;\s*/)[0]) : null;
    return {
      text: `${cap(lapsed.text || "no longer meets the rule")}${since ? ` since ${since}` : ""}`
        + `${why ? `: ${why.text.replace(/[.;,\s]+$/, "")}` : ""}. Still on Good wallets until you remove it.`,
      lines: 0, concerns: why?.code ? [why.code] : [] };
  }
  if (refusesFollow(q.follow)) {
    const why = q.follow?.why?.[0] ? reasonWords(q.follow.why[0]) : null;
    return {
      text: `Do not follow${why ? `: ${why.text.replace(/[.;,\s]+$/, "")}` : ""}.`,
      lines: 0, concerns: why?.code ? [why.code] : [] };
  }
  // A member whose record this page cannot show (H3): the roster's reason is
  // said AS the stored record's, and that the trades behind it are not here.
  if (rosterUnmeasured(q)) {
    const stored = sentence(lines, "on Good wallets from its stored record: ");
    return {
      text: `${stored || "On Good wallets from its stored record."} The trades this page reads do not show a completed position behind it yet.`,
      lines: lines.length, concerns: [] };
  }
  // The roster's reason says why it is ON Good wallets; the engine's
  // `why_notable` why it is notable -- each sentence says which it is.
  const said = sentence(lines, r?.good ? "on Good wallets: " : "notable: ");
  if (said) return { text: said, lines: lines.length, concerns: [] };
  const next = q.why_not?.evidence;
  return {
    text: `Nothing notable is proven yet${next?.next
      ? ` — ${lower(next.next)} needs: ${(next.missing ?? []).slice(0, 2).join("; ")}` : ""}.`,
    lines: 0, concerns: [] };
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

/**
 * The summary card's ONE verdict chip, top right: the GOOD-ROSTER label
 * when the wallet is on the roster (the word the Good wallets tab prints,
 * from the same table) with its "under the rule now" warning beside it,
 * else -- when the record decided DO NOT FOLLOW (`refusesFollow`, the one
 * reading "Why it matters" leads with too) -- "do not follow", else its
 * trader quality. Never "not good": a wallet off the roster, or a roster
 * read that failed, shows what the engine measured, nothing more. Any
 * other follow word is the Why block's (the card had two chips reading
 * "unproven" and "follow: unproven" side by side); the UX review,
 * 2026-10-14: a 0%, -$4.8K wallet's only chip was a grey "unproven".
 * The chip carries its verdict's reasons on hover, and the Why block
 * leaves that verdict out (`chipOf` -> `Said.verdict`): said once.
 */
/**
 * A member whose roster word this page cannot show the record behind: on
 * Good wallets from its STORED verdict, while the trades this page reads
 * measure no completed position at all (evidence NEW / INSUFFICIENT). The
 * wallet-pages QA (2026-10-15, H3): the card read "good · proven" beside
 * Evidence "New", "No realised P&L, win rate or completed position is
 * measured" and Follow / Trader / Lifetime all "unproven" -- proven and
 * unproven at once, with no figure behind its own badge. A lapsed member
 * says its lapse instead.
 */
function rosterUnmeasured(q: Intel["quality"]): boolean {
  if (!q?.roster?.good || q.roster.warnings?.some((w) => w.kind === "lapsed")) return false;
  return q.evidence_state === "NEW" || q.evidence_state === "INSUFFICIENT";
}

function chipOf(q: Intel["quality"]): "roster" | "removed" | "follow" | "trader" | null {
  if (q?.roster?.good) return "roster";
  if (q?.roster?.removed) return "removed";
  if (refusesFollow(q?.follow)) return "follow";
  return q?.trader_quality ? "trader" : null;
}

function VerdictWord({ q }: { q: Intel["quality"] }) {
  const kind = chipOf(q);
  if (kind === "roster" && q?.roster) {
    // A member whose record no longer meets the rule is still a member
    // (membership is permanent): said beside the word, never instead of it.
    const warn = q.roster.warnings?.[0];
    // No word the page cannot show the evidence for: "good", and why the
    // figures behind it are not here (H3).
    if (rosterUnmeasured(q)) {
      return (
        <>
          <Badge tone="ok"
                 title={`On Good wallets: it joined as ${lower(q.roster.label) || "a good wallet"} on its stored record${q.roster.reason ? ` (${q.roster.reason})` : ""}.`}>
            good
          </Badge>
          <Badge tone="muted"
                 title="The trades this page reads measure no completed position yet, so it cannot show the record behind the roster's word.">
            record not on this page
          </Badge>
        </>
      );
    }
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
  if (kind === "removed" && q?.roster?.removed) {
    return (
      <Badge tone="muted"
             title={`Removed from Good Wallets by hand ${ago(q.roster.removed.at)} ago${q.roster.removed.note ? `: ${q.roster.removed.note}` : ""}. Never re-added by itself; Add back is in the ••• menu.`}>
        removed by you
      </Badge>
    );
  }
  if (kind === "follow") {
    return (
      <Badge tone="bad" title={["Follow: do not follow", ...(q?.follow?.why ?? [])].join("\n")}>
        do not follow
      </Badge>
    );
  }
  if (kind !== "trader" || !q?.trader_quality) return null;
  const tq = q.quality;
  return (
    <Badge tone={QUALITY_TONES.quality[q.trader_quality] ?? "muted"}
           title={[`Trader quality: ${lower(q.trader_quality)}, from the ledger's own figures`,
                   ...(tq?.why ?? []),
                   tq?.why_not?.length ? `${tq.next ? `for ${lower(tq.next)}` : "missing"}: ${tq.why_not.join("; ")}` : ""]
             .filter(Boolean).join("\n")}>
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
    /** Why no history read can run now (`wallet_backfill.read_blocker`). */
    blocked?: string | null;
  } } | undefined)?.backfill;
  const bfState = bf?.state;
  // While the history read is queued or running, re-read the document every
  // ten seconds so the figures fill in as it lands -- it reloaded once after
  // 20s, which on a busy wallet or a queue was too early, and the page then
  // sat at NOT MEASURED with nothing saying a read was still going.
  // A QUEUED read no provider can run is NOT "reading" (the wallet-pages QA,
  // M2: that promise sat above a checkup saying no provider can read the
  // chain): it says why, once, and asks for no 10s re-check.
  const readBlocked = bfState !== "RUNNING" ? bf?.blocked ?? null : null;
  const reading = bfState === "RUNNING" || (bfState === "QUEUED" && !readBlocked);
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
  // OPENED (owner, 2026-10-27: "new" on a good wallet "should last until
  // those wallets have been opened and checked. after that auto removal").
  // A POST, once per wallet per visit: a GET never writes. The server
  // changes nothing for a wallet off the roster or opened before.
  const openedKey = useRef("");
  useEffect(() => {
    const key = `${chain}:${address}`;
    if (!chain || !address || openedKey.current === key) return;
    openedKey.current = key;
    // Retried: a deploy restarts the bot for minutes, and a call lost to
    // one left the wallet "new" after it was opened (owner, 2026-10-27).
    const tell = (n: number) => {
      api.post(`/wallets/${chain}/${address}/roster/opened`, {})
        .catch(() => { if (n < 5) window.setTimeout(() => tell(n + 1), 15000 * (n + 1)); });
    };
    tell(1);
  }, [chain, address]);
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
  // The press OPENS the panel below the card (the UX pass, 2026-10-14:
  // "the checkup panel opens below / scrolls into view"). Scrolled only
  // when its top is not already in the upper part of the window -- on a
  // phone the card fills the screen and the panel would open unseen; on a
  // desktop it is already in view and the card stays put.
  const ckShown = !!(ckRunning || ck.data?.result || ck.data?.state === "INTERRUPTED");
  const [ckAsked, setCkAsked] = useState(false);
  useEffect(() => {
    if (!ckAsked || !ckShown) return;
    setCkAsked(false);
    const el = document.getElementById("checkup");
    const top = el?.getBoundingClientRect().top;
    // The sticky top bar's bottom edge, MEASURED at the press: it is one
    // row on a desktop and two on a phone, and a height copied into the
    // stylesheet (56px / 104px) would land the panel under the bar again
    // the day the bar changes (the UX review, 2026-10-14). `.wd-ck`'s
    // scroll margin is this plus a space token.
    const bar = Math.max(0, document.querySelector(".topbar")?.getBoundingClientRect().bottom ?? 0);
    if (el && top != null && (top < bar || top > window.innerHeight * 0.6)) {
      el.style.setProperty("--stuck-top", `${Math.round(bar)}px`);
      el.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
    }
  }, [ckAsked, ckShown]);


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
    <Body live={d} rows={10} what="the wallet document">
      {(w) => {
        // A document that did not say ok is the server's refusal, said as
        // the server's with a Retry (the shared block, the 2026-10-14 UX
        // brief) -- never a bare sentence that reads like a finding.
        if (!w.ok) {
          return <ReadFailedBlock what="the wallet document"
                                  refusal={w.reason ?? "no wallet record"} onRetry={d.reload} />;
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
        const style = q?.behaviour ? STYLE_WORDS[q.behaviour] : undefined;
        const matters = mattersOf(q);
        // The verdict the card's chip already says, so the Why block
        // leaves it out (follow or trader quality; the roster words are
        // not one of the Why block's chips).
        const kind = chipOf(q);
        const verdictSaid = kind === "follow" || kind === "trader" ? kind : null;
        // What the wallet IS to us, said quietly on the sub-line beside its
        // chain and style: the card carries ONE verdict chip (the reference),
        // so tracked / watcher / lifecycle are words, not more chips.
        const roles: { k: string; text: string; title?: string }[] = [];
        if (p.tracked) {
          roles.push({ k: "tracked", title: "Every swap this wallet makes is streamed to RayTrack",
                       text: `tracked${p.tracked.tier ? ` · ${p.tracked.tier}-tier` : ""}` });
        }
        if (status !== "OBSERVED") {
          roles.push({ k: "status", text: status.toLowerCase(),
                       title: "Its lifecycle status; moves are in the ••• menu" });
        }
        if (watcher.status === "active" && status !== "WATCHER") {
          roles.push({ k: "watcher", text: "watcher on" });
        }

        return (
          <>
            {/* THE HERO (the redesign override, 2026-10-15: "make visible
                structural changes"; the summary card of the owner's
                reference 164.png, bigger and with more room). Identity and
                ONE verdict chip; the key figures as a ROW of tiles at the
                KPI size, MEASURED only, every other measured figure in one
                quiet line; then "Why it matters" in one sentence beside the
                two equal actions, Track wallet and Run recent checkup. Copy
                link, Explorer and the ••• menu for the rest. The evidence
                is the main column under it, the decision the side. */}
            <section className="card wd-hero">
              <div className="wd-sum-top">
                <span className="wd-avatar" aria-hidden="true">{initialsOf(nick, w.address)}</span>
                <div className="wd-id">
                  <span className="wd-over">Wallet profile</span>
                  {/* The title slot names the wallet when it has a name;
                      the full address stays on the line below, so the
                      identity is never hidden behind a label. */}
                  {/* The editor sits BESIDE the h1, never in it: inside, the
                      page's title and its accessible name read "...✎Add
                      nickname" (the wallet-pages QA, L4). */}
                  <div className="wd-name">
                    <h1 className={nick ? "wallet-title" : "mono"}>
                      {nick ?? short(w.address, 10, 8)}
                    </h1>
                    <NicknameEditor address={w.address} showLabel />
                  </div>
                  <p className="wd-sub">
                    <Chain chain={w.chain} />
                    {style && (
                      <span title={(q?.behaviour_detail?.evidence ?? []).join("\n") || undefined}>
                        {style}
                      </span>
                    )}
                    {roles.map((x) => <span key={x.k} title={x.title}>{x.text}</span>)}
                  </p>
                  <div className="addr">
                    <code>{w.address}</code>
                    <Copy value={w.address} />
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
                <div className="wd-sum-aside">
                  <div className="wd-verdict"><VerdictWord q={q} /></div>
                  <div className="wd-tools">
                    <Copy value={`${window.location.origin}/admin/wallets/${w.chain}/${w.address}`}
                          label="Copy link" />
                    {link && (
                      <a className="button-link ghost tiny" href={link} target="_blank" rel="noreferrer">Explorer ↗</a>
                    )}
                    <MoreMenu chain={w.chain} address={w.address} status={status}
                              watcher={watcher.status} label={nick ?? short(w.address, 6, 4)}
                              roster={q?.roster} onDone={reload} />
                  </div>
                </div>
              </div>

              {/* A dormant wallet's evidence LEADS its figures (hardening
                  brief, Part 22), in one line; the full panel is in Full
                  analysis. Every clause is left out when not recorded. */}
              {w.dormant?.applies && (
                <section id="dormancy" className="wd-sum-line">
                  <DormantLine chain={w.chain} d={w.dormant} />
                </section>
              )}

              <section id="money" className="wd-sum-figs">
                {/* What the ledger is waiting on, said above the numbers
                    it explains -- a figure left out beside a running read
                    is a different fact from one left out with none. */}
                {bf && bfState && bfState !== "COMPLETE" && (
                  <p className="gap-note wd-bf">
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
                      // NOT_STARTED and a QUEUED read that cannot run say
                      // the SAME sentence: opening the page queues the read,
                      // and the banner changed between loads (QA, M2).
                      <><b>History not read yet</b>
                        {readBlocked ? `: ${readBlocked}` : ""}. The figures are what RayTrack had
                        already recorded{readBlocked ? "; the read runs once a provider can" : ""}.</>
                    )}
                  </p>
                )}
                <WalletKpis f={w.financials} p={w.performance} q={q}
                            mode={w.profile?.coverage_mode ?? q?.coverage_mode} />
                <ConfidenceLine f={w.financials} p={w.performance} q={q} r={w.reconciliation} />
              </section>

              {/* The hero's last row: the conclusion in one sentence, and
                  the two things to do about it right beside it. */}
              <div className="wd-hero-foot">
                {matters && (
                  <div className="wd-matters">
                    <h2>Why it matters</h2>
                    <p>{matters.text}</p>
                  </div>
                )}
                {/* Two EQUAL actions (the reference). Track opens the
                    small in-page modal and tracks through the ONE service
                    (owner section 39); Run recent checkup (section 9)
                    opens its ONE card at the top of the side column. */}
                <div className="detail-actions wd-acts">
                  <button className="wd-act" aria-haspopup="dialog" onClick={() => setTrackOpen(true)}>
                    <Icon name="usercheck" size={18} />
                    <span>{p.tracked ? "Tracking settings" : "Track wallet"}</span>
                  </button>
                  <CheckupButton className="wd-act" icon chain={w.chain} address={w.address}
                                 status={ck.data}
                                 onStarted={() => { setCkAsked(true); ck.reload(); }} />
                </div>
                {trackOpen && (
                  <TrackWalletModal chain={w.chain} address={w.address}
                                    onClose={() => setTrackOpen(false)}
                                    onTracked={() => d.reload()} />
                )}
              </div>
            </section>

            {/* MAIN + SIDE (the redesign override, 2026-10-15): the evidence
                is the main column -- performance over time and by window,
                what is still open, the best and worst round trips -- and
                the decision is the side: the checkup just run, why it
                qualified, how it was found, who it is linked to. Stacked,
                main first, when the content column is narrow. */}
            <div className="page-grid with-side wd-layout">
              <div className="wd-main">
                {/* THE REPLAY (the next-level brief, 2026-10-21): the
                    wallet's trades on each token's stored chart and the
                    follow simulator, the main column's lead card. Its own
                    read (built off the loop, cached); left out when the
                    wallet has no recorded trade. */}
                <section id="replay">
                  <WalletReplay chain={w.chain} address={w.address} />
                </section>

                <section id="windows">
                  <WalletWindows p={w.performance} />
                </section>

                <section id="holdings">
                  <OpenPositions chain={w.chain} rows={w.positions?.open ?? w.holdings?.rows}
                                 verified={(w.positions?.holding_verified
                                            ?? w.financials?.holding_verified) === true} />
                </section>

                {/* Recent plays in the place Wins & losses held (owner,
                    2026-10-28: "I want recent trades instead of wins and
                    losses" ... "full play or partial holds, no transaction
                    by transaction history"); every win and loss is still in
                    Full analysis. */}
                <section id="results">
                  <RecentPlays chain={w.chain} p={w.plays}
                               verified={(w.positions?.holding_verified
                                          ?? w.financials?.holding_verified) === true} />
                </section>
              </div>

              <aside className="wd-side" aria-label="Why, provenance and links">
                {/* The press's answer leads the side column, so it lands
                    in view beside the hero that asked for it. */}
                {ckShown && (
                  <section id="checkup" className="wd-ck">
                    <CheckupPanel chain={w.chain} s={ck.data} />
                  </section>
                )}

                <section id="quality">
                  {/* Also left out there: the trader / lifetime chip whose
                      word the roster chip says, and the "low confidence"
                      concern -- the card's confidence line already says the
                      data confidence (the wallet-pages QA, M4). */}
                  <WalletWhy q={q} said={matters && {
                    ...matters, verdict: verdictSaid,
                    roster: kind === "roster" && !rosterUnmeasured(q) ? q?.roster?.label : null,
                    concerns: [...matters.concerns, ...(q?.data_confidence ? ["LOW_CONFIDENCE"] : [])],
                  }} />
                </section>

                {/* Provenance: what RayTrack saw, where and when ("last
                    seen on" only when it differs), as its own short card. */}
                <section id="found">
                  <FoundBecause chain={w.chain} d={w.discovery_context} />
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
              </aside>
            </div>

            <details className="wd-full" open={full}
                     onToggle={(e) => setFull((e.currentTarget as HTMLDetailsElement).open)}>
              <summary>
                <span className="wd-full-title">Full analysis</span>
                <span className="wd-full-what">Every window, every verdict, the charts, trade quality and the details</span>
              </summary>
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
                  <EmptyBlock title="No dormancy or first-activity evidence."
                              why="This wallet has not been called dormant or fresh, so there is none to show. What it WAS called is in Found because, above." />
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
                      <EmptyBlock title="No style could be decided from what is recorded."
                                  checked="the trades RayTrack holds for this wallet" />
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

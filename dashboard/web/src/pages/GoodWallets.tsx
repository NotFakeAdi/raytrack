// Good wallets: the good-wallet roster, the ONE meaning of "good".
//
// The 2026-10-09 brief ("I dont need 100 categories to watch 200 wallets").
// A scan finds wallets (All wallets); their history is read and each is
// judged; the ones that pass the roster's one rule are listed here, with
// Track on every row nobody tracks yet. "Not tracked yet" is the owner's
// shortlist of wallets to add -- the Candidates inbox's job, by the rule
// that already decides good rather than a second one.
//
// Every number is the roster's own: the figures read `/wallets/roster`
// (`good_count()`, the baseline) and the list reads the characteristic
// route with the label GOOD (`wallet_overview.members`, rows joined to
// `wallet_roster`), so the figures, the list's sections and the Home-group
// card cannot disagree. (No quoted path in this note: the route-exists test
// reads quoted paths as calls.)
//
// ROSTER ONLY (the 2026-10-11 spec: "Good Wallets must contain ONLY wallets
// that pass the canonical quality rules ... Do NOT mix unqualified
// candidates or merely promising wallets"). Worth watching is its own
// research page (More -> Worth watching, WorthWatching.tsx), linked from
// the header, and this list is the roster and nothing else.
//
// ONE LIST, DIVIDED BY HOW EACH WALLET WAS FOUND (the 2026-10-14 report):
// Top traders, Notable holders, Other -- the server decides the group and
// counts each over the whole roster in the same read; a wallet found both
// ways is listed once, under Top traders, with "also a holder". The group
// is display only: how a wallet was found never makes it good.
//
// THE WIN-RATE SELECTOR (the master prompt, 2026-10-14, 7.1): 30D / 60D /
// 90D, URL key `horizon` (in KEEPS_PAGE: switching windows keeps the page).
// It goes to the list and the export; the selected window drives the win
// rate's value AND its sort, the other two show small beneath; the server
// says insufficient / not measured with the reason -- never a 0%.
//
// MEMBERSHIP IS PERMANENT (master prompt 6.2): no automated check takes a
// wallet off this list. A member whose record no longer meets the rule
// stays, its warning on its row; the figures count them. Only the owner
// removes one (Remove on its row, or its page's ••• menu, both behind a
// dialog naming it), and "Removed by you" lists those with Add back.
//
// THE STRUCTURAL REDESIGN (the visual redesign override, 2026-10-15,
// redesign_brief.md: "The main pages must look visibly and meaningfully
// different in hierarchy, composition and usability"). In order: the
// header and its purpose; FOUR FIGURES (good wallets, not tracked yet,
// under the rule, the selected window's median win rate -- a KPI row, not a
// sentence); the roster as Definest-style ROW CARDS with the window as pill
// tabs in the card's own labelled fields (WalletSetTable's Good layout);
// then the supporting column -- recent changes as a feed beside the
// wallets you removed. The roster read's ONE live pill is on the changes
// it lists; the list's is on the list.

import { useState } from "react";
import { Link } from "react-router-dom";
import { RosterButton } from "../components/RosterAction";
import { Segmented } from "../components/Segmented";
import { EmptyBlock, ReadFailedBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { type CheckStatus } from "../components/WalletCheck";
import WalletSetTable, { type SetPayload, WalletAvatar } from "../components/WalletSetTable";
import { PageHeader } from "../components/PageHeader";
import { HBars } from "../lib/charts";
import { api } from "../lib/api";
import { REFRESH, type Live, useLive, useRefresh } from "../lib/refresh";
import { toast } from "../lib/toast";
import { Badge, Body, Chain, Panel, StaleNote, WalletLink, ago, num } from "../lib/ui";
import { useUrlState } from "../lib/urlstate";

interface RosterEvent {
  id: number;
  chain: string;
  wallet: string;
  nickname?: string | null;
  change: "ADDED" | "REMOVED";
  at: number;
  before: string | null;
  after: string | null;
  why: string | null;
  silent: boolean;
  /** promoted | manual (the owner's own removal or add-back) -- demoted on
   *  rows from before permanent membership; null on an older row
   *  (`wallet_roster.removed_as`). */
  kind?: string | null;
  /** The owner's own change (`kind` manual), and who made it. */
  manual?: boolean;
  actor?: string | null;
  /** A removal the Home group's card announced as "went quiet" -- only
   *  rows from before the quiet route (`wallet_roster.legacy_quiet`); every
   *  newer removal is a demotion. The page never says "Removed" for it. */
  quiet?: boolean;
  announced_at: number | null;
}

/** A wallet the owner removed (`wallet_roster.removed_manually`). */
interface RemovedRow {
  chain: string;
  wallet: string;
  nickname?: string | null;
  removed_at: number;
  removed_by: string | null;
  removed_note: string | null;
  /** The word it had on the roster when it was removed. */
  label: string | null;
}

interface Roster {
  ok?: boolean;
  reason?: string;
  good: number | null;
  /** Members whose record no longer meets the rule: kept, warned. */
  lapsed?: number | null;
  /** The wallets the owner removed; null when it could not be read. */
  removed_manually?: { rows: RemovedRow[]; total: number } | null;
  /** WAVE (verdicts on older rules), BUILDING (not built on these rules
   *  yet) or LIVE (changes are announced). */
  baseline: string | null;
  baseline_older?: number | null;
  baseline_built_at?: number | null;
  /** Good wallets nobody tracks yet; null when it could not be read. */
  not_tracked?: number | null;
  /** Members never opened since they joined -- "New" on their rows; null
   *  when it could not be read. */
  unopened?: number | null;
  last_digest_at: number | null;
  interval_min: number;
  events: RosterEvent[];
  /** "How wallets get checked": the check route's status, on this read. */
  check?: CheckStatus | null;
}

/** The selector's windows (30D / 60D / 90D) before the payload's own
 *  `horizons` arrive. A test holds this to `wallet_overview.WIN_HORIZONS`.
 *  The list asks for the selected one; the server returns every window per
 *  row from the same cached read, so the other two show beneath it. */
const WIN_HORIZONS = ["30d", "60d", "90d"] as const;

/** The P&L band strip's keys before the first answer (the server's
 *  `wallet_overview.PNL_KEYS`; a test holds this copy to it). The labels and
 *  counts are always the payload's. */
const PNL_KEYS = ["u2k", "2k-5k", "5k-10k", "10k-50k", "50k-100k", "100k+", "unknown"] as const;

/** The Good wallets P&L bands (owner, 2026-10-28: "categorize all good
 *  wallets ... PNL under 2k ... PNL 100k+ ... horizontally, and I can ...
 *  press button to swap to them"): one row of buttons over the roster, each
 *  with its count, pressing one lists that band. Banded on the LIFETIME
 *  realised P&L the row's Realised cell leads with; the bands are the
 *  server's and every known figure is in exactly one. "Unknown" is shown
 *  only while it holds a wallet: an unknown P&L is never put in a band. */
function PnlBands({ d, value, onChange }: {
  d: SetPayload | null; value: string; onChange: (v: string) => void;
}) {
  const bands = d?.pnl_bands;
  const n = (k: number | null | undefined) => (k == null ? null : num(k));
  const all = bands ? bands.reduce((s, b) => s + (b.n ?? 0), 0) + (d?.pnl_unknown ?? 0) : null;
  const opt = (v: string, label: string, count: string | null) =>
    [v, <span className="seg-n-wrap" key={v || "all"}>
      {label}{count != null && <span className="seg-n">{count}</span>}
    </span>] as [string, React.ReactNode];
  const options = [
    opt("", "All", all == null ? null : num(all)),
    ...(bands ?? []).map((b) => opt(b.key, b.label, n(b.n))),
    ...(d?.pnl_unknown || value === "unknown"
      ? [opt("unknown", "P&L unknown", n(d?.pnl_unknown))] : []),
  ];
  // Before the first answer: the strip holds its place, no counts.
  if (!bands) return null;
  return (
    <div className="gw-bands">
      <Segmented label="Realised P&L" value={value} onChange={onChange} options={options}
                 title="Lifetime realised P&L, from the stored verdict: the figure the Realised column leads with. Press a band to list only its wallets." />
    </div>
  );
}

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** The rule, once, in the words `wallet_roster.judge` decides it by. */
const RULE = "A wallet joins when it is a consistent or proven trader, a proven lifetime, or a consistent lifetime gone quiet or dormant — not marked poor, do-not-follow or not a trader, however it was found. Once on, it stays: a record that no longer meets the rule is a warning, and only you remove a wallet.";

/** "Mark all as seen" (owner, 2026-10-27): clears every "New" badge in the
 *  chain the page shows, for a list too long to open one by one. Drawn only
 *  while something is new. */
function MarkAllSeen({ live, chain }: { live: Live<Roster>; chain: string }) {
  const { refreshNow } = useRefresh();
  const [busy, setBusy] = useState(false);
  const n = live.data?.unopened;
  if (!n) return null;
  const q = chain ? `?chain=${encodeURIComponent(chain)}` : "";
  return (
    <button type="button" className="ghost" disabled={busy}
            title="Clear the New badge from every good wallet you have not opened yet"
            onClick={async () => {
              setBusy(true);
              try {
                await api.post(`/wallets/roster/opened-all${q}`, {});
                toast.ok(`${num(n)} new wallet${n === 1 ? "" : "s"} marked as seen`);
                refreshNow();
              } catch (e) {
                toast.err(`Could not mark them as seen: ${(e as Error).message}`);
              } finally {
                setBusy(false);
              }
            }}>
      Mark {num(n)} new as seen
    </button>
  );
}

/** The middle of a sorted list: half the measured wallets win more often. */
function median(xs: number[]): number | null {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

/**
 * THE ROSTER IN FOUR FIGURES (the redesign override, 2026-10-15: "KPI row
 * of 3-4 cards with one big number + a delta or basis line"). It replaced
 * the one-line `gw-summary` sentence. Each figure is a payload's own:
 *   * Good wallets -- the roster's count, the list's sections as its basis;
 *   * Not tracked yet -- the roster's count; unreadable said, never 0;
 *   * Under the rule -- members kept and warned (`lapsed`);
 *   * the SELECTED window's median win rate over the wallets this page of
 *     the list holds that the ledger measured in it, said as "N of M" (and
 *     "on this page" when the roster runs past one page) -- none measured is
 *     a dash with why, never 0%.
 * A refused roster read is the shared block, with the server's reason and a
 * Retry; the rebuild after a rules change is said under the figures.
 */
/** THE LEAD CHART (owner, 2026-10-24, the references lead with a chart):
 *  the selected window's win rate per wallet on this page, on a FIXED 0-100
 *  scale, best first -- MEASURED records only, from the list the page
 *  already read (no new request). Drawn only with two or more measured: one
 *  bar is a figure the row already shows. A wallet not measured is left
 *  out, never drawn as 0%. */
function WinRateChart({ rows, recs, H }: {
  rows: SetPayload["rows"]; recs: (WindowRecordLike | null | undefined)[]; H: string;
}) {
  const bars = rows.map((r, i) => ({ r, rec: recs[i] }))
    .filter((x) => x.rec?.state === "measured" && x.rec.win_rate != null)
    .sort((a, b) => (b.rec!.win_rate! - a.rec!.win_rate!))
    .slice(0, 10)
    .map(({ r, rec }) => ({
      label: r.nickname || `${r.wallet.slice(0, 4)}…${r.wallet.slice(-4)}`,
      value: rec!.win_rate!,
      hint: rec!.graded != null ? `${rec!.winning ?? "?"} of ${rec!.graded}` : undefined,
      // A bar opens its wallet (owner, 2026-10-27), as the row's name does.
      href: `/admin/wallets/${r.chain}/${r.wallet}?from=${encodeURIComponent("Good wallets")}`,
    }));
  if (bars.length < 2) return null;
  return (
    <section className="card gw-chart">
      <div className="card-head">
        <h2 className="card-title">Win rate by wallet · {H}</h2>
        <span className="muted small">measured wallets on this page, best first</span>
      </div>
      <HBars rows={bars} max={100} format={(v) => `${v.toFixed(0)}%`} />
    </section>
  );
}

type WindowRecordLike = { state?: string; win_rate?: number | null; graded?: number | null;
                          winning?: number | null; why?: string | null };

function RosterFigures({ live, list, horizon }: {
  live: Live<Roster>; list: SetPayload | null; horizon: string;
}) {
  const d = live.data;
  if (d && d.ok === false) {
    return <ReadFailedBlock what="the good-wallet roster" refusal={d.reason ?? "the server refused"}
                            onRetry={live.reload} />;
  }
  const H = horizon.toUpperCase();
  const loading = !d;
  // The WHOLE roster's sections: `groups` counts only a P&L band's rows.
  const g = list?.grouped ? (list.groups_all ?? list.groups) : null;
  const groupsLine = [g
    ? [g.top_traders ? `${num(g.top_traders)} top traders` : "",
       g.holders ? `${num(g.holders)} holders` : "",
       g.other ? `${num(g.other)} other` : ""].filter(Boolean).join(" · ")
    : "on the roster until you remove them",
    // Members not opened since they joined: "New" on their rows.
    d?.unopened ? `${num(d.unopened)} new` : ""].filter(Boolean).join(" · ");
  const rows = list?.rows ?? [];
  const recs = rows.map((r) => r.records?.[horizon] ?? (list?.horizon === horizon ? r.record : null));
  const rates = recs.filter((x) => x?.state === "measured" && x.win_rate != null).map((x) => x!.win_rate!);
  const mid = median(rates);
  const whole = !!list && rows.length >= list.total;
  // Why NOTHING is measured, in the server's own words when every row shares
  // one reason (QA, 2026-10-24: the tile said "not enough completed trades"
  // while each record said "seen for 20 days, not 30" -- a different fact).
  const whys = [...new Set(recs.map((x) => x?.why).filter((w): w is string => !!w))];
  const noneWhy = whys.length === 1 ? whys[0]
    : "none has a measured record in this window yet; each row's dash says why";
  const tracked = d && d.good != null && d.not_tracked != null ? d.good - d.not_tracked : null;
  return (
    <>
      {/* Four across a desktop, two by two at 1024 and on a phone (the
          phone's pair is `.gw-figures`' own rule: one per row was a screen
          of figures before any wallet). */}
      <div className="gw-figures">
      <SummaryRow min={170} label="The roster in figures">
        <SummaryTile label="Good wallets" loading={loading}
                     value={num(d?.good ?? null)}
                     basis={groupsLine || "on the roster until you remove them"}
                     term="Counted by the roster itself: the same number the Home group's update reports. How a wallet was found never decides it." />
        {/* A count that could not be read is said, never 0. */}
        <SummaryTile label="Not tracked yet" loading={loading}
                     value={d?.not_tracked == null ? "—" : num(d.not_tracked)}
                     basis={d && d.not_tracked == null ? "The not-tracked count could not be read"
                       : tracked != null ? `${num(tracked)} already tracked` : null}
                     term="Good wallets nobody tracks yet: the shortlist to decide on." />
        {/* Members under the rule today: kept, each warned on its row. */}
        <SummaryTile label="Under the rule" loading={loading}
                     tone={d?.lapsed ? "warn" : undefined}
                     value={d?.lapsed == null ? "—" : num(d.lapsed)}
                     basis={d && d.lapsed == null ? "Could not be read"
                       : d?.lapsed ? "Kept, warned on their rows" : "Every member meets the rule"}
                     term="Membership is permanent: a member whose record no longer meets the rule stays, its warning on its row, until you remove it." />
        <SummaryTile label="Median win rate" loading={!list}
                     value={mid == null ? "—" : `${mid.toFixed(0)}%`}
                     basis={!list ? null
                       : list.record_error ? `The ledger read did not answer: ${list.record_error}`
                       : rates.length
                         ? `${H} · ${num(rates.length)} of ${num(rows.length)} measured${whole ? "" : " on this page"}`
                         : `${H} · ${noneWhy}`}
                     term={`Half the measured wallets won more often than this, over trades that closed in the last ${H}. A wallet with fewer than ${list?.win_rate_min ?? "the minimum"} graded trades in the window is not measured — never counted as 0%.`} />
      </SummaryRow>
      </div>
      <WinRateChart rows={rows} recs={recs} H={H} />
      {d && d.baseline && d.baseline !== "LIVE" && (
        <p className="gw-rebuild muted small">
          The list is being rebuilt after a rules change
          {d.baseline_older ? ` (${num(d.baseline_older)} verdicts still on older rules)` : ""};
          changes are not announced until it finishes.
        </p>
      )}
    </>
  );
}

/** Who a removal by the bot-behaviour rule is recorded as: the server's
 *  `wallet_roster.BY_BOT_RULE` (owner, 2026-11-04). Never "Removed by you". */
const BOT_RULE = "bot rule";
/** Who a removal by the owner's Good-wallet filters is recorded as (small
 *  apes, open losses, an empty wallet): `wallet_roster.BY_FILTER_RULE`
 *  (owner, 2026-11-12). Never "Removed by you" either. */
const FILTER_RULE = "filter rule";

/** A change's state, as the badge the feed leads with. */
function ChangeBadge({ r }: { r: RosterEvent }) {
  if (r.change === "ADDED") {
    return r.manual
      ? <Badge tone="ok" title={`Added back by hand${r.actor ? ` (${r.actor})` : ""}`}>Added back</Badge>
      : <Badge tone="ok">Added</Badge>;
  }
  if (r.manual && r.actor === BOT_RULE) {
    return (
      <Badge tone="bad" title="Removed by the bot-behaviour rule. It keeps its history; Add back brings it back for good.">
        Removed: bot
      </Badge>
    );
  }
  if (r.manual && r.actor === FILTER_RULE) {
    return (
      <Badge tone="bad" title="Removed by the Good-wallet filters (small apes, open losses or an empty wallet). It keeps its history; Add back brings it back for good.">
        Removed: filter
      </Badge>
    );
  }
  if (r.manual) {
    return (
      <Badge tone="bad" title={`Removed by hand${r.actor ? ` (${r.actor})` : ""}. It keeps its history and is never re-added by itself.`}>
        Removed by you
      </Badge>
    );
  }
  if (r.quiet) {
    return (
      <Badge tone="muted"
             title="Announced as gone quiet under the earlier rules. A quiet wallet with a consistent lifetime stays good now. It keeps everything.">
        Went quiet
      </Badge>
    );
  }
  // An automatic removal: only rows from before permanent membership
  // (2026-10-14) -- shown as what they were.
  return <Badge tone="bad" title="Removed by the rules in force before membership became permanent">Removed</Badge>;
}

/**
 * RECENT CHANGES (.399; a feed since the 2026-10-15 redesign, beside the
 * wallets you removed). The latest wallets that entered or left the roster
 * the Home group's "Good wallets update" reports, with the quality word
 * before and after and why. A change made during a re-assessment after a
 * rules change is marked as the silent baseline it was, never as news.
 */
function RosterChanges({ live }: { live: Live<Roster> }) {
  return (
    // The roster read's ONE live pill is here, beside the changes it
    // lists. In the page header it sat directly over the list panel's own
    // identical pill (the adopt review, 2026-10-15).
    <Panel title="Recent changes" live={live}
           note="Promoted, removed or added back by you, newest first. Older rows from before membership became permanent read as they were.">
      <Body live={live} rows={3} what="the roster changes">
        {(d) => (
          <>
            {/* The five newest: the Home group already hears every change. */}
            {d.events.length ? (
              <ul className="gw-feed">
                {d.events.slice(0, 5).map((r) => (
                  <li key={r.id} className="gw-feed-item">
                    <WalletAvatar address={r.wallet} size="sm" />
                    <div className="gw-feed-main">
                      <span className="gw-feed-who">
                        <WalletLink chain={r.chain} address={r.wallet} from="Good wallets" />
                        <Chain chain={r.chain} />
                      </span>
                      <span className="gw-feed-move">
                        <ChangeBadge r={r} />
                        {r.manual ? (
                          <span>
                            {r.change === "ADDED" ? <>off → <b>{word(r.after) || "on the roster"}</b></>
                              : <>{word(r.before) || "good"} → <b>{r.actor === BOT_RULE ? "off, bot behaviour"
                                  : r.actor === FILTER_RULE ? "off, by the filters" : "off, by hand"}</b></>}
                          </span>
                        ) : (
                          <span>
                            {/* No word before an ADDED change is a FIRST verdict
                                (`observe` stores none when no earlier verdict
                                existed): never "not good", a state All wallets
                                keeps apart from "not judged yet" (the
                                wallet-pages QA, M7). Unknown is not "not good". */}
                            {word(r.before) || (r.change === "ADDED"
                              ? <span className="muted" title="Judged for the first time: there was no earlier verdict">first verdict</span>
                              : "good")}
                            {" → "}
                            <b>{word(r.after) || (r.change === "ADDED" ? "good" : "not good")}</b>
                          </span>
                        )}
                      </span>
                      <span className="gw-feed-why"
                            title={r.manual ? (r.why ? `note: ${r.why}` : undefined) : (r.why ?? undefined)}>
                        {r.manual ? (r.why ? <>note: {r.why}</> : <span className="muted">no note</span>)
                          : r.why ?? <span className="muted">no reason recorded</span>}
                        {r.silent && <span className="muted"> · baseline, not announced</span>}
                      </span>
                    </div>
                    <span className="gw-feed-at">{ago(r.at)} ago</span>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyBlock title="No wallet has entered or left the good category yet." />
            )}
            <p className="gw-feed-foot muted small">
              {d.last_digest_at
                ? `Last Home-group update ${ago(d.last_digest_at)} ago.`
                : "No Home-group update has gone out yet."}
            </p>
          </>
        )}
      </Body>
    </Panel>
  );
}

/**
 * "Removed by you": the wallets the owner took off Good Wallets, each with
 * when, the word it had and the note, and Add back (behind its own dialog).
 * They keep their history and are never re-added by the rule. The side
 * column's card since the 2026-10-15 redesign: always drawn, so a list that
 * could not be read says so and an empty one says none -- never a blank.
 */
function RemovedByYou({ d }: { d: Roster | null }) {
  if (!d || d.ok === false) return null;
  const m = d.removed_manually;
  return (
    <Panel title="Removed by you"
           note="Yours, and the bot rule's (marked). Never added back by the rule; history and trades kept.">
      {m === null ? (
        <p className="muted small">The wallets you removed could not be read.</p>
      ) : !m?.rows?.length ? (
        <p className="muted small">None. Remove is on each row, behind a dialog that names the wallet.</p>
      ) : (
        <ul className="gw-removed">
          {m.rows.map((r) => (
            <li key={`${r.chain}:${r.wallet}`} className="gw-removed-item">
              <WalletAvatar address={r.wallet} size="sm" />
              <div className="gw-removed-main">
                <WalletLink chain={r.chain} address={r.wallet} from="Good wallets" />
                <span className="gw-removed-sub">
                  {ago(r.removed_at)} ago · was {word(r.label) || "good"}
                  {r.removed_by === BOT_RULE ? " · by the bot rule"
                    : r.removed_by === FILTER_RULE ? " · by the filters" : ""}
                </span>
                {r.removed_note
                  ? <span className="gw-removed-note" title={r.removed_note}>{r.removed_note}</span>
                  : <span className="gw-removed-note muted">no note</span>}
              </div>
              <RosterButton chain={r.chain} address={r.wallet} mode="restore" label="Add back" />
            </li>
          ))}
        </ul>
      )}
      {m && m.total > m.rows.length && (
        <p className="muted small">The {num(m.rows.length)} most recent of {num(m.total)}.</p>
      )}
    </Panel>
  );
}

export default function GoodWallets() {
  // The chain WalletSetTable's ChainTabs writes, so the figures and the
  // changes count the chain the list is showing.
  const [chain] = useUrlState<string>("chain", "");
  // The win-rate window (master prompt 7.1): the column's value and sort.
  const [horizon, setHorizon] = useUrlState<string>("horizon", WIN_HORIZONS[0], WIN_HORIZONS);
  // The P&L band: a filter, so a switch starts the list at row 1.
  const [pnl, setPnl] = useUrlState<string>("pnl", "", ["", ...PNL_KEYS]);
  const q = chain ? `?chain=${encodeURIComponent(chain)}` : "";
  // ONE read of the roster for the figures, the changes and the Removed by
  // you list.
  const roster = useLive<Roster>(`/wallets/roster${q}`, { interval: REFRESH.slow });
  // Still simple (the owner, 2026-10-14: "minimize everything"): four
  // figures, the 30D / 60D / 90D window, the list, the five newest roster
  // changes and the wallets you removed. No Tracked filter, no Order, no
  // "how wallets get checked" panel and no Run check here (it stays on All
  // wallets).
  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the title, ONE line
          of purpose with the rule one hover away, and Worth watching as the
          secondary way out. No count and no pill (the adopt review,
          2026-10-15): the figures say the count, and each read's pill sits
          on the card it describes. */}
      <PageHeader
        title="Good wallets"
        purpose="Wallets that pass RayTrack's one rule: consistent or proven traders, removed only by you."
        note={RULE}
        actions={
          <>
            <MarkAllSeen live={roster} chain={chain} />
            {/* A real (secondary) button, not a ghost: the page's one way
                out read as a bare link (the wallet-pages QA, L5). */}
            <Link className="button-link" to="/admin/worth-watching"
                  title="The promising wallets that are not good yet">
              Worth watching →
            </Link>
          </>
        }
      />
      <StaleNote reads={[{ what: "the good-wallet roster", ...roster }]} />
      <WalletSetTable
        label="GOOD"
        title="Good wallets"
        layout="good"
        horizon={horizon}
        pnl={pnl}
        bands={(d) => <PnlBands d={d} value={pnl} onChange={setPnl} />}
        from="Good wallets"
        track
        lead={(d) => <RosterFigures live={roster} list={d} horizon={horizon} />}
        controls={(d) => (
          // The window as pill tabs in the card's labelled fields (172.jpg).
          <Segmented label="Win rate" value={horizon} onChange={setHorizon}
                     title="The window the win rate shows and sorts by; the other two are beneath it."
                     options={(d?.horizons?.length ? d.horizons : [...WIN_HORIZONS])
                       .map((h) => [h, h.toUpperCase()] as [string, string])} />
        )}
        empty="No wallet is on the good-wallet roster yet. Wallets are judged as their history is read; the list fills as they pass."
      />
      {/* The supporting column (the redesign brief's main + side): what
          changed on the roster, beside the wallets you took off it. */}
      <div className="page-grid with-side gw-lower">
        <div><RosterChanges live={roster} /></div>
        <aside><RemovedByYou d={roster.data ?? null} /></aside>
      </div>
    </>
  );
}

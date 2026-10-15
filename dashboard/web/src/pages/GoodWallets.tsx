// Good wallets: the good-wallet roster, the ONE meaning of "good".
//
// The 2026-10-09 brief ("I dont need 100 categories to watch 200 wallets").
// A scan finds wallets (All wallets); their history is read and each is
// judged; the ones that pass the roster's one rule are listed here, with
// Track on every row nobody tracks yet. "Not tracked yet" is the owner's
// shortlist of wallets to add -- the Candidates inbox's job, by the rule
// that already decides good rather than a second one.
//
// Every number is the roster's own: the header reads `/wallets/roster`
// (`good_count()`, the baseline) and the list reads the characteristic
// route with the label GOOD (`wallet_overview.members`, rows joined to
// `wallet_roster`), so the header, the list's total and the Home-group card
// cannot disagree. (No quoted path in this note: the route-exists test
// reads quoted paths as calls.) The "recent changes" panel moved here from the old
// Wallets overview, with the page's one read of the roster.
//
// ROSTER ONLY (the 2026-10-11 spec: "Good Wallets must contain ONLY wallets
// that pass the canonical quality rules ... Do NOT mix unqualified
// candidates or merely promising wallets"). The 2026-10-10 report had put
// "Worth watching" beside Good, with both as the default view; it is now its
// own research page (More -> Worth watching, WorthWatching.tsx), linked from
// the header, and this list is the roster and nothing else. Run check now and
// "How wallets get checked" (WalletCheck.tsx) ride the roster read, so the
// page keeps its one clock.
//
// ONE LIST, DIVIDED BY HOW EACH WALLET WAS FOUND (the 2026-10-14 report: "if
// we find 25 top traders ... we might get 2-5 good wallets, from notable
// wallets, might get 2-3 good wallets, I need them all together"): Top
// traders (found among a scanned token's top traders), Notable holders (kept
// by a holder scan), Other (tracked, /watch alerts, winners' early buyers,
// candidates). The server decides the group and counts each over the whole
// roster in the same read (`wallet_overview.found_groups`); a wallet found
// both ways is listed once, under Top traders, with "also a holder". The
// group is display only: how a wallet was found never makes it good.
//
// THE WIN-RATE SELECTOR (the master prompt, 2026-10-14, 7.1 -- back after
// the same day's "no selector"): 30D / 60D / 90D, URL key `horizon` (in
// KEEPS_PAGE: switching windows keeps the page). It goes to the list and the
// export; the selected window drives the win-rate column's value AND its
// sort, the other two show small beneath; the server recalculates each
// row's position win rate from the ledger, and says insufficient / not
// measured with the reason where there is no finding -- never a 0%.
//
// MEMBERSHIP IS PERMANENT (master prompt 6.2): no automated check takes a
// wallet off this list. A member whose record no longer meets the rule
// stays, its warning in the "Why it's good" cell; the header counts them.
// Only the owner removes one (Remove on its row, or its page's ••• menu,
// both behind a dialog naming it), and "Removed by you" lists those with
// Add back. Both actions ride the roster read's refresh (`refreshNow`).

import { Link } from "react-router-dom";
import { Column, DataTable } from "../components/DataTable";
import { RosterButton } from "../components/RosterAction";
import { Segmented } from "../components/Segmented";
import { type CheckStatus } from "../components/WalletCheck";
import WalletSetTable from "../components/WalletSetTable";
import { PageHeader } from "../components/PageHeader";
import { ReadFailedBlock } from "../components/StateBlock";
import { REFRESH, type Live, useLive } from "../lib/refresh";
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

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** The rule, once, in the words `wallet_roster.judge` decides it by. */
const RULE = "A wallet joins when it is a consistent or proven trader, a proven lifetime, or a consistent lifetime gone quiet or dormant — not marked poor, do-not-follow or not a trader, however it was found. Once on, it stays: a record that no longer meets the rule is a warning, and only you remove a wallet.";

/**
 * GOOD WALLETS — RECENT CHANGES (.399). The latest wallets that entered or
 * left the roster the Home group's "Good wallets update" reports, with the
 * quality word before and after and why. A change made during a
 * re-assessment after a rules change is marked as the silent baseline it
 * was, never as news.
 */
function RosterChanges({ live }: { live: Live<Roster> }) {
  const columns: Column<RosterEvent>[] = [
    { key: "at", label: "When", sort: (r) => r.at,
      cell: (r) => <span className="small">{ago(r.at)} ago</span> },
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from="Good wallets" />
          <Chain chain={r.chain} />
        </span>
      ) },
    { key: "change", label: "Change",
      cell: (r) => (
        r.change === "ADDED" ? (
          r.manual ? <Badge tone="ok" title={`Added back by hand${r.actor ? ` (${r.actor})` : ""}`}>Added back</Badge>
            : <Badge tone="ok">Added</Badge>
        ) : r.manual ? (
          <Badge tone="bad" title={`Removed by hand${r.actor ? ` (${r.actor})` : ""}. It keeps its history and is never re-added by itself.`}>
            Removed by you
          </Badge>
        ) : r.quiet ? (
            <Badge tone="muted"
                   title="Announced as gone quiet under the earlier rules. A quiet wallet with a consistent lifetime stays good now. It keeps everything.">
              Went quiet
            </Badge>
          ) : (
            // An automatic removal: only rows from before permanent
            // membership (2026-10-14) -- shown as what they were.
            <Badge tone="bad" title="Removed by the rules in force before membership became permanent">Removed</Badge>
          )
      ) },
    { key: "moved", label: "Before → after",
      cell: (r) => (r.manual ? (
        <span className="small">
          {r.change === "ADDED" ? <>off → <b>{word(r.after) || "on the roster"}</b></>
            : <>{word(r.before) || "good"} → <b>off, by hand</b></>}
        </span>
      ) : (
        <span className="small">
          {/* No word before an ADDED change is a FIRST verdict (`observe`
              stores none when no earlier verdict existed): never "not
              good", a state All wallets keeps apart from "not judged yet"
              (the wallet-pages QA, M7: 36 first verdicts read "not good →
              proven"). Unknown is not "not good". */}
          {word(r.before) || (r.change === "ADDED"
            ? <span className="muted" title="Judged for the first time: there was no earlier verdict">first verdict</span>
            : "good")}
          {" → "}
          <b>{word(r.after) || (r.change === "ADDED" ? "good" : "not good")}</b>
        </span>
      )) },
    { key: "why", label: "Why",
      cell: (r) => (
        <span className="small">
          {r.manual ? (r.why ? <>note: {r.why}</> : <span className="muted">no note</span>)
            : r.why ?? <span className="muted">no reason recorded</span>}
          {r.silent && (
            <span className="muted"> · baseline, not announced</span>
          )}
        </span>
      ) },
  ];
  return (
    // The roster read's ONE live pill is here, beside the changes it
    // lists. In the page header it sat directly over the list panel's own
    // identical pill (the adopt review, 2026-10-15): two "live -- updated"
    // pills one above the other, for two different reads.
    <Panel title="Good wallets — recent changes" live={live}
           note="promoted, removed or added back by you, newest first (older rows from before membership became permanent read as they were)">
      <Body live={live} rows={3} what="the roster changes">
        {(d) => (
          <>
            <p className="muted small">
              {d.last_digest_at
                ? `Last Home-group update ${ago(d.last_digest_at)} ago.`
                : "No Home-group update has gone out yet."}
            </p>
            {/* The five newest: the Home group already hears every change. */}
            <DataTable rows={d.events.slice(0, 5)} columns={columns} dense
                       rowKey={(r) => String(r.id)}
                       empty="No wallet has entered or left the good category yet." />
          </>
        )}
      </Body>
    </Panel>
  );
}

/** The roster in one line, figures first (the 2026-10-14 UX brief: the
 *  conclusion, then the evidence): M not tracked yet, K under the rule now
 *  (kept, warned), and the baseline when changes are not being announced.
 *  The good count is the list panel's title ("6 good wallets"), said ONCE:
 *  a header count beside it repeated it (the adopt review, 2026-10-15). A
 *  count that could not be read says so -- never 0. A refused roster read
 *  is the shared block, with the server's reason and a Retry. */
function Header({ live }: { live: Live<Roster> }) {
  const d = live.data;
  if (!d) return null;
  if (d.ok === false) {
    return <ReadFailedBlock what="the good-wallet roster" refusal={d.reason ?? "the server refused"}
                            onRetry={live.reload} />;
  }
  return (
    <div className="gw-summary">
      {d.not_tracked == null
        ? <span className="muted">The not-tracked count could not be read</span>
        : <span><b>{num(d.not_tracked)}</b> not tracked yet</span>}
      {/* Members under the rule today: kept, each warned on its row. Said
          only when there are some; unreadable says nothing rather than "0". */}
      {d.lapsed ? (
        <span className="warn" title="Membership is permanent: a member whose record no longer meets the rule stays, its warning on its row, until you remove it.">
          <b>{num(d.lapsed)}</b> no longer meeting the rule (kept, warned)
        </span>
      ) : null}
      {d.baseline && d.baseline !== "LIVE" && (
        <span className="gw-summary-note muted small">
          The list is being rebuilt after a rules change
          {d.baseline_older ? ` (${num(d.baseline_older)} verdicts still on older rules)` : ""};
          changes are not announced until it finishes.
        </span>
      )}
    </div>
  );
}

/**
 * "Removed by you": the wallets the owner took off Good Wallets, each with
 * when, the word it had and the note, and Add back (behind its own dialog).
 * They keep their history and are never re-added by the rule. Drawn only
 * when there are some; a list that could not be read says so.
 */
function RemovedByYou({ d }: { d: Roster | null }) {
  if (!d || d.ok === false) return null;
  const m = d.removed_manually;
  if (m === null) {
    return <p className="muted small">The wallets you removed could not be read.</p>;
  }
  if (!m?.rows?.length) return null;
  const columns: Column<RemovedRow>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => <WalletLink chain={r.chain} address={r.wallet} from="Good wallets" /> },
    { key: "chain", label: "Chain", cell: (r) => <Chain chain={r.chain} /> },
    { key: "at", label: "Removed", sort: (r) => r.removed_at,
      cell: (r) => <span className="small">{ago(r.removed_at)} ago</span> },
    { key: "was", label: "Was",
      cell: (r) => <span className="small">{word(r.label) || "good"}</span> },
    { key: "note", label: "Note",
      cell: (r) => (r.removed_note ? <span className="small set-why" title={r.removed_note}>{r.removed_note}</span>
        : <span className="muted small">no note</span>) },
    { key: "actions", label: "",
      cell: (r) => <RosterButton chain={r.chain} address={r.wallet} mode="restore" /> },
  ];
  return (
    <details className="run-more">
      <summary>Removed by you · {num(m.total)}</summary>
      {/* On a panel like every other list here: drawn straight on the page,
          its pinned column read as white blocks on the grid (the
          wallet-pages QA, L11). */}
      <Panel title="Removed by you"
             note="Off Good Wallets by your hand: never added back by the rule, history and trades kept.">
        <DataTable rows={m.rows} columns={columns} dense
                   rowKey={(r) => `${r.chain}:${r.wallet}`} />
      </Panel>
    </details>
  );
}

export default function GoodWallets() {
  // The chain WalletSetTable's ChainTabs writes, so the header and the
  // changes panel count the chain the list is showing.
  const [chain] = useUrlState<string>("chain", "");
  // The win-rate window (master prompt 7.1): the column's value and sort.
  const [horizon, setHorizon] = useUrlState<string>("horizon", WIN_HORIZONS[0], WIN_HORIZONS);
  const q = chain ? `?chain=${encodeURIComponent(chain)}` : "";
  // ONE read of the roster for the header, the changes panel and the
  // Removed by you list.
  const roster = useLive<Roster>(`/wallets/roster${q}`, { interval: REFRESH.slow });
  // Still simple (the owner, 2026-10-14: "minimize everything"): a one-line
  // header, the 30D / 60D / 90D selector, the list, the five newest roster
  // changes and, folded, the wallets you removed. No Tracked filter, no
  // Order, no "how wallets get checked" panel and no Run check here (it
  // stays on All wallets).
  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the title, ONE line
          of purpose with the rule one hover away, and Worth watching as the
          secondary way out. No count and no pill, as on Freshies, Whales
          and Worth watching (the adopt review, 2026-10-15): the list panel
          right under it says "N good wallets" with its own pill, and the
          roster read's pill is on the recent-changes panel it lists. */}
      <PageHeader
        title="Good wallets"
        purpose="Wallets that pass RayTrack's one rule: consistent or proven traders, removed only by you."
        note={RULE}
        actions={
          // A real (secondary) button, not a ghost: the page's one way
          // out read as a bare link, and wrapped under the purpose its
          // padding indented the text off the title's edge (the
          // wallet-pages QA, L5).
          <Link className="button-link" to="/admin/worth-watching"
                title="The promising wallets that are not good yet">
            Worth watching →
          </Link>
        }
      />
      <StaleNote reads={[{ what: "the good-wallet roster", ...roster }]} />
      <Header live={roster} />
      <WalletSetTable
        label="GOOD"
        title="Good wallets"
        layout="good"
        horizon={horizon}
        from="Good wallets"
        track
        controls={(d) => (
          <Segmented label="Win rate" value={horizon} onChange={setHorizon}
                     title="The window the win-rate column shows and sorts by; the other two are beneath it."
                     options={(d?.horizons?.length ? d.horizons : [...WIN_HORIZONS])
                       .map((h) => [h, h.toUpperCase()] as [string, string])} />
        )}
        empty="No wallet is on the good-wallet roster yet. Wallets are judged as their history is read; the list fills as they pass."
      />
      <RosterChanges live={roster} />
      <RemovedByYou d={roster.data ?? null} />
    </>
  );
}

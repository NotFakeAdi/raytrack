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
// THE WIN-RATE SELECTOR (same spec): 30D / 60D / 90D, URL key `horizon`
// (in KEEPS_PAGE: switching windows keeps the page). It goes to the list and
// the export; the server recalculates each row's position win rate from the
// ledger for that window, and says insufficient / not measured with the
// reason where there is no finding -- never a 0%.

import { Link } from "react-router-dom";
import { Column, DataTable } from "../components/DataTable";
import { type CheckStatus } from "../components/WalletCheck";
import WalletSetTable from "../components/WalletSetTable";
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
  /** promoted | demoted, stored when the change was written; null on an
   *  older row (`wallet_roster.removed_as`). */
  kind?: string | null;
  /** A removal the Home group's card announced as "went quiet" -- only
   *  rows from before the quiet route (`wallet_roster.legacy_quiet`); every
   *  newer removal is a demotion. The page never says "Removed" for it. */
  quiet?: boolean;
  announced_at: number | null;
}

interface Roster {
  ok?: boolean;
  reason?: string;
  good: number | null;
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

/** The windows every row shows (30D / 60D / 90D, all at once since the
 *  owner's 2026-10-14 "it's gonna be wallet specific"). A test holds this
 *  to `wallet_overview.WIN_HORIZONS`. The list asks for the first; the
 *  server returns every window per row from the same cached read. */
const WIN_HORIZONS = ["30d", "60d", "90d"] as const;

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** The rule, once, in the words `wallet_roster.judge` decides it by. */
const RULE = "Good means a consistent or proven trader, a proven lifetime, or a consistent lifetime gone quiet or dormant — not marked poor, do-not-follow or not a trader, however it was found.";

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
        r.change === "ADDED" ? <Badge tone="ok">Added</Badge>
          : r.quiet ? (
            <Badge tone="muted"
                   title="Announced as gone quiet under the earlier rules. A quiet wallet with a consistent lifetime stays good now. It keeps everything.">
              Went quiet
            </Badge>
          ) : <Badge tone="bad">Removed</Badge>
      ) },
    { key: "moved", label: "Before → after",
      cell: (r) => (
        <span className="small">
          {word(r.before) || (r.change === "ADDED" ? "not good" : "good")}
          {" → "}
          <b>{word(r.after) || (r.change === "ADDED" ? "good" : "not good")}</b>
        </span>
      ) },
    { key: "why", label: "Why",
      cell: (r) => (
        <span className="small">
          {r.why ?? <span className="muted">no reason recorded</span>}
          {r.silent && (
            <span className="muted"> · baseline, not announced</span>
          )}
        </span>
      ) },
  ];
  return (
    <Panel title="Good wallets — recent changes" live={live}
           note="added to, removed from or gone quiet from the good category, newest first">
      <Body live={live} rows={3}>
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

/** "N good wallets, M not tracked yet", and the baseline when changes are
 *  not being announced. A count that could not be read says so. */
function Header({ d }: { d: Roster | null }) {
  if (!d) return null;
  if (d.ok === false) {
    return <p className="muted small">The good-wallet roster could not be read{d.reason ? `: ${d.reason}` : "."}</p>;
  }
  const good = d.good == null ? "The good-wallet count could not be read"
    : `${num(d.good)} good wallet${d.good === 1 ? "" : "s"}`;
  const open = d.not_tracked == null ? (d.good == null ? "" : ", not-tracked count could not be read")
    : `, ${num(d.not_tracked)} not tracked yet`;
  return (
    <div className="muted small">
      <b title={RULE}>{good}{open}</b>
      {" · "}<Link to="/admin/worth-watching">Worth watching</Link>
      {" lists the promising ones that are not good yet."}
      {d.baseline && d.baseline !== "LIVE" && (
        <div className="small">
          The list is being rebuilt after a rules change
          {d.baseline_older ? ` (${num(d.baseline_older)} verdicts still on older rules)` : ""};
          changes are not announced until it finishes.
        </div>
      )}
    </div>
  );
}

export default function GoodWallets() {
  // The chain WalletSetTable's ChainTabs writes, so the header and the
  // changes panel count the chain the list is showing.
  const [chain] = useUrlState<string>("chain", "");
  const q = chain ? `?chain=${encodeURIComponent(chain)}` : "";
  // ONE read of the roster for the header and the changes panel.
  const roster = useLive<Roster>(`/wallets/roster${q}`, { interval: REFRESH.slow });
  // KEEP IT SIMPLE (the owner, 2026-10-14: "dont add how its checked,
  // minimize everything and fill with information which is usefull ...
  // everything has to be visible when I open the actual wallet category"):
  // a one-line header, the list (every column shown, each row's own 30D /
  // 60D / 90D win rate), and the five newest roster changes. No window
  // selector, no Tracked filter, no Order, no "how wallets get checked"
  // panel and no Run check here (it stays on All wallets).
  return (
    <>
      <div className="page-head">
        <h1>Good wallets</h1>
      </div>
      <StaleNote reads={[{ what: "the good-wallet roster", ...roster }]} />
      <Header d={roster.data ?? null} />
      <WalletSetTable
        label="GOOD"
        title="Good wallets"
        layout="good"
        horizon={WIN_HORIZONS[0]}
        from="Good wallets"
        track
        empty="No wallet is on the good-wallet roster yet. Wallets are judged as their history is read; the list fills as they pass."
      />
      <RosterChanges live={roster} />
    </>
  );
}

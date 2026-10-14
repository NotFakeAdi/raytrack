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
// THE WIN-RATE SELECTOR (same spec): 30D / 60D / 90D, URL key `horizon`
// (in KEEPS_PAGE: switching windows keeps the page). It goes to the list and
// the export; the server recalculates each row's position win rate from the
// ledger for that window, and says insufficient / not measured with the
// reason where there is no finding -- never a 0%.

import { Link } from "react-router-dom";
import { Column, DataTable } from "../components/DataTable";
import { Segmented } from "../components/Segmented";
import { CheckNowButton, type CheckStatus, HowWalletsGetChecked } from "../components/WalletCheck";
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
  /** A removal by SILENCE (`wallet_roster.went_quiet`): the Home group's
   *  card said "went quiet", so the page never says "Removed". */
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

/** The win-rate windows before the first answer (the selector then draws
 *  the server's `horizons`). A test holds this to `wallet_overview.
 *  WIN_HORIZONS`, so the buttons never offer a window the route refuses. */
const WIN_HORIZONS = ["30d", "60d", "90d"] as const;

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** The rule, once, in the words `wallet_roster.judge` decides it by. */
const RULE = "Good means a consistent or proven trader that is not marked poor, do-not-follow or not a trader — however it was found.";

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
                   title="No recent form, or dormant: out of the good category by silence, not by its record. It keeps everything.">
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
            <DataTable rows={d.events} columns={columns} dense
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
    <div className="gap-note">
      <b>{good}{open}</b> {RULE}
      <div className="small">
        Measured, profitable wallets that are not good yet are a research list, never mixed in
        here: <Link to="/admin/worth-watching">More → Worth watching</Link>.
      </div>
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
  // The win-rate window. `horizon` is in KEEPS_PAGE: a window is a view of
  // the same rows, so the list keeps its page.
  const [horizon, setHorizon] = useUrlState<string>("horizon", "30d", WIN_HORIZONS);
  // The Tracked filter: the owner's shortlist is "not tracked yet". One
  // URL write; `useUrlState` drops the list's `offset` itself.
  const [tracked, setTracked] = useUrlState<string>("tracked", "all", ["all", "no"]);
  const q = chain ? `?chain=${encodeURIComponent(chain)}` : "";
  // ONE read of the roster for the header, the changes panel and the
  // "how wallets get checked" panel.
  const roster = useLive<Roster>(`/wallets/roster${q}`, { interval: REFRESH.slow });
  const empty = tracked === "no" && roster.data?.good
    ? "Every good wallet is already tracked."
    : "No wallet is on the good-wallet roster yet. Wallets are judged as their history is read; the roster fills as they pass (Run check now queues the ones never read).";
  return (
    <>
      <div className="page-head">
        <h1>Good wallets</h1>
        <span className="sub">
          Only wallets on the good-wallet roster: their read history passes the one quality rule.
          Each row says why it qualified, its win rate over the window you pick and over its whole
          record, and offers Track. A wallet whose history is not read yet is not here yet — that is
          unknown, never not good (All wallets says why each one is waiting).
        </span>
        <span className="spacer" />
        <CheckNowButton nextAllowedAt={roster.data?.check?.check?.next_allowed_at ?? null}
                        chain={chain} />
      </div>
      <StaleNote reads={[{ what: "the good-wallet roster", ...roster }]} />
      <Header d={roster.data ?? null} />
      <WalletSetTable
        label="GOOD"
        title="Good wallets"
        layout="good"
        horizon={horizon}
        from="Good wallets"
        tracked={tracked}
        track
        blurb="Best evidence first. Quality says why each wallet qualified; win rate, completed positions and realised P&L are for the window you pick, with the lifetime beside them. COLUMNS shows the rest (evidence, trader quality, worth, follow, first transaction, last sighting). Track opens the tracking form; the export is this list under the same filters and window."
        empty={empty}
        tableNote="Only wallets on the good-wallet roster, joined to each wallet's stored verdict; the window figures are the ledger's now. A dash or a reason is unknown, never zero."
        controls={(d) => (
          <>
            {/* The window: the server recalculates each row from the
                ledger. Its options are the server's once it has answered. */}
            <Segmented label="Win rate" value={horizon} onChange={setHorizon}
                       title="Completed positions closed in the window; recalculated on the server from the ledger. A win is a completed position closed at a profit."
                       options={(d?.horizons ?? WIN_HORIZONS).map((h) => [h, h.toUpperCase()] as [string, string])} />
            <Segmented label="Tracked" value={tracked} onChange={setTracked}
                       title="Not tracked yet: the wallets here nobody tracks — the shortlist to add."
                       options={[["all", "All"],
                                 ["no", d?.not_tracked != null
                                   ? `Not tracked yet · ${num(d.not_tracked)}`
                                   : "Not tracked yet"]]} />
          </>
        )}
      />
      <HowWalletsGetChecked check={roster.data?.check} />
      <RosterChanges live={roster} />
    </>
  );
}

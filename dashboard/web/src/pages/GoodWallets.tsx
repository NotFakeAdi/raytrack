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
// TWO TIERS (the 2026-10-10 report: "out of 2.4k wallets from discovery it
// shows only one? earlier it was showing 50 ish"). The roster is strict, and
// .406 had taken away the measured "Who is good" table, so the page fell to
// one row. "Worth watching" (measured, profitable, not vetoed, not good yet;
// never announced) sits beside Good, and All -- both -- is the default. The
// chips count from the LIST's own payload (`tiers`), so a chip and the list
// it opens never disagree; every row says which tier and why. Run check now
// and "How wallets get checked" (WalletCheck.tsx) answer the rest of that
// report; the panel rides the roster read, so the page keeps its one clock.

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

/** The Show filter's tiers -> the list's label (`wallet_overview.members`). */
const TIER_LABEL: Record<string, string> = {
  all: "GOOD_OR_WATCH", good: "GOOD", watch: "WATCH",
};
const TIER_TITLE: Record<string, string> = {
  all: "Good and worth watching", good: "Good wallets", watch: "Worth watching",
};

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** The rule, once, in the words `wallet_roster.judge` decides it by. */
const RULE = "Good means a consistent or proven trader that is not marked poor, do-not-follow or not a trader.";
/** The second tier, in the words `wallet_roster.watch_sql` decides it by. */
const WATCH_RULE = "Worth watching means a measured record with a positive realised P&L, not vetoed, not good yet — never announced.";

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
        <Badge tone={r.change === "ADDED" ? "ok" : "bad"}>
          {r.change === "ADDED" ? "Added" : "Removed"}
        </Badge>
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
           note="added to or removed from the good category, newest first">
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
  const watch = d.check?.counts?.worth_watching;
  return (
    <div className="gap-note">
      {/* All chains: the tier chips below follow the chain tab (review). */}
      <b>{good}{open}</b> <span className="muted">(all chains).</span> {RULE}
      <div className="small">
        <b>{watch == null ? "Worth watching could not be counted" : `${num(watch)} worth watching`}</b> <span className="muted">(all chains).</span> {WATCH_RULE}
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
  // The Show filter: All (both tiers, the default), Good, Worth watching.
  // One URL write each; `useUrlState` drops the list's `offset` itself.
  const [tier, setTier] = useUrlState<string>("tier", "all", ["all", "good", "watch"]);
  // The Tracked filter: the owner's shortlist is "not tracked yet". One
  // URL write; `useUrlState` drops the list's `offset` itself.
  const [tracked, setTracked] = useUrlState<string>("tracked", "all", ["all", "no"]);
  const q = chain ? `?chain=${encodeURIComponent(chain)}` : "";
  // ONE read of the roster for the header, the changes panel and the
  // "how wallets get checked" panel.
  const roster = useLive<Roster>(`/wallets/roster${q}`, { interval: REFRESH.slow });
  const empty = tier === "good"
    ? (tracked === "no" && roster.data?.good
      ? "Every good wallet is already tracked."
      : "No wallet is on the good-wallet roster yet. Wallets are judged as their history is read; the roster fills as they pass.")
    : tier === "watch"
      ? "No wallet is worth watching yet: none has a measured record with a positive realised P&L that is not already good."
      : (tracked === "no"
        ? "Every good or worth-watching wallet is already tracked."
        : "No wallet is good or worth watching yet. Wallets are judged as their history is read; Run check now queues the ones never read.");
  return (
    <>
      <div className="page-head">
        <h1>Good wallets</h1>
        <span className="sub">
          Wallets whose read history passes the one rule (Good), and the measured, profitable ones
          that have not yet (Worth watching), with Track on every row. A wallet whose history is
          not read yet is not here yet — that is unknown, never not good (All wallets says why each
          one is waiting).
        </span>
        <span className="spacer" />
        <CheckNowButton nextAllowedAt={roster.data?.check?.check?.next_allowed_at ?? null} />
      </div>
      <StaleNote reads={[{ what: "the good-wallet roster", ...roster }]} />
      <Header d={roster.data ?? null} />
      <WalletSetTable
        label={TIER_LABEL[tier] ?? "GOOD_OR_WATCH"}
        title={TIER_TITLE[tier] ?? "Good wallets"}
        from="Good wallets"
        tracked={tracked}
        track
        blurb="Good first, then best evidence. Each row says its tier and why. Track opens the tracking form (nickname, alerts, room); the export is this list under the same filters."
        empty={empty}
        tableNote="From the good-wallet roster and the worth-watching rule, joined to each wallet's stored verdict. A dash is unknown, never zero."
        controls={(d) => (
          <>
            {/* The counts are the LIST's own, under its chain and Tracked
                filter: a chip never promises rows its list cannot show. */}
            <Segmented label="Show" value={tier} onChange={setTier}
                       title="Good: on the roster, announced. Worth watching: measured and profitable, not good yet, never announced."
                       options={[["all", d?.tiers ? `All · ${num(d.tiers.all)}` : "All"],
                                 ["good", d?.tiers ? `Good · ${num(d.tiers.good)}` : "Good"],
                                 ["watch", d?.tiers ? `Worth watching · ${num(d.tiers.watch)}` : "Worth watching"]]} />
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

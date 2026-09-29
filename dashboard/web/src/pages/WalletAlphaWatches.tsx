// Live token watches: what the product is watching, and WHY.
//
// §13. The watchlist is a TOKEN list, and the reason a token is on it is
// part of the intelligence rather than metadata -- a token watched because
// three wallets you track bought it is a different object from one you
// typed in, and a list that cannot tell them apart is a list that cannot be
// acted on. So `reason` is a tab, not a column you have to go looking for.
//
// ONE request (`/product/watchlist`), not one per panel. A new `useLive` is
// a new clock, and four clocks render a page assembled from four different
// instants.
//
// Every number here is served, never recomputed: the multiple comes from
// the API because `first_mc` is the baseline the watch recorded when it
// opened, and a second implementation in the browser would drift from the
// one the alerts use.

import { useUrlState } from "../lib/urlstate";
import { useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Countdown, Freshly, Panel, Stat, Table, TokenLink,
  ago, num, usd,
} from "../lib/ui";

interface Watch {
  id: number;
  chain: string;
  token: string;
  symbol: string | null;
  reason: string;
  status: string;
  started_at: number;
  expires_at: number | null;
  last_activity_ts: number | null;
  tracked_wallets: number;
  tracked_capital_usd: number | null;
  first_mc: number | null;
  latest_mc: number | null;
  current_liquidity: number | null;
  holders: number | null;
  milestone: string | null;
  multiple: number | null;
  peak_multiple: number | null;
  first_tracked_wallet: string | null;
}

// The tabs are the REASONS plus the states worth separating. "Why is this
// here" and "how is it doing" are the two questions, and they need
// different filters.
const TABS: { key: string; label: string; status?: string; reason?: string }[] =
  [
    { key: "open", label: "Live", status: "open" },
    { key: "wallet", label: "Wallet-triggered", status: "open",
      reason: "TRACKED_WALLET_BUY" },
    { key: "manual", label: "Manual", status: "open",
      reason: "MANUAL_WATCH" },
    { key: "radar", label: "Radar", status: "open",
      reason: "RADAR_DISCOVERY" },
    { key: "winners", label: "Winners", status: "WINNER" },
    { key: "archived", label: "Archived", status: "ARCHIVED" },
  ];

const REASON_LABEL: Record<string, string> = {
  TRACKED_WALLET_BUY: "tracked wallet",
  MANUAL_WATCH: "manual",
  RADAR_DISCOVERY: "radar",
  SCAN: "scan",
};

function Multiple({ value }: { value: number | null }) {
  // A dash, NEVER "1.0x". A token with no baseline has not failed to move;
  // it has not been measured, and those are different statements.
  if (value == null) return <span className="muted">—</span>;
  const tone = value >= 2 ? "ok" : value < 0.8 ? "bad" : undefined;
  return <span className={tone ? `stat-${tone}` : ""}>{value.toFixed(1)}x</span>;
}

export default function WalletAlphaWatches() {
  const [tab, setTab] = useUrlState<string>("tab", "open");
  const t = TABS.find((x) => x.key === tab) ?? TABS[0];
  const live = useLive<{ ok: boolean; rows: Watch[] }>(
    `/product/watchlist?status=${t.status ?? "open"}` +
      (t.reason ? `&reason=${t.reason}` : "") + "&limit=200",
    { interval: 60, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  const rows = live.data?.rows ?? [];
  const crowd = rows.filter((r) => (r.tracked_wallets ?? 0) >= 2);
  const capital = rows.reduce((n, r) => n + (r.tracked_capital_usd ?? 0), 0);

  return (
    <>
      <div className="page-head">
        <h1>Live Tokens</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                  error={live.error} />
      </div>
      <p className="muted">
        Tokens the product is watching, and why each one is on the list.
      </p>

      <section className="kpis">
        <Stat label="Watching" value={num(rows.length)} />
        <Stat label="Several wallets in" value={num(crowd.length)}
              hint="two or more tracked wallets" />
        <Stat label="Tracked capital" value={usd(capital)} />
        <Stat label="Milestones"
              value={num(rows.filter((r) => r.milestone).length)} />
      </section>

      <nav className="chips" aria-label="Filter">
        {TABS.map((x) => (
          <button key={x.key} className={x.key === tab ? "on" : ""}
                  onClick={() => setTab(x.key)}>{x.label}</button>
        ))}
      </nav>

      <Panel title="TOKEN WATCHES">
        <Body live={live} empty="Nothing is being watched in this view.">
          {(d) => (
            <Table
              head={["Token", "Why", "Wallets", "Capital", "First MC",
                     "Now", "Mult", "Peak", "Liquidity", "Activity",
                     "Time left"]}
              rows={d.rows.map((r) => [
                <>
                  <TokenLink chain={r.chain} token={r.token}
                             symbol={r.symbol} />{" "}
                  <Chain chain={r.chain} />
                </>,
                <>
                  <Badge tone={r.reason === "TRACKED_WALLET_BUY"
                    ? "ok" : undefined}>
                    {REASON_LABEL[r.reason] ?? r.reason.toLowerCase()}
                  </Badge>
                  {r.milestone
                    ? <> <Badge tone="ok">{r.milestone}</Badge></>
                    : null}
                </>,
                r.tracked_wallets ? num(r.tracked_wallets)
                  : <span className="muted">—</span>,
                usd(r.tracked_capital_usd),
                usd(r.first_mc),
                usd(r.latest_mc),
                <Multiple value={r.multiple} />,
                <Multiple value={r.peak_multiple} />,
                usd(r.current_liquidity),
                r.last_activity_ts ? ago(r.last_activity_ts)
                  : <span className="muted">none yet</span>,
                r.expires_at ? <Countdown until={r.expires_at} />
                  : <span className="muted">—</span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

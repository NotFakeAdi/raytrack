// Things an operator should know happened — not an application log (§18).
//
// The complaint this exists for: a rate-limited hour rendered as forty
// identical `HTTPStatusError(...)` rows, which buries every event that
// actually mattered. Repeated provider failures are collapsed into one line
// each with a count and a first/latest, and the raw rows stay in `api_usage`
// for anyone who wants them.

import { useLive } from "../lib/refresh";
import ActivityFeed from "../components/ActivityFeed";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import { useUrlState } from "../lib/urlstate";
import { Badge, Panel, Table, ago, num } from "../lib/ui";

const KINDS: [string, string][] = [
  ["alert", "wallet alerts"], ["signal", "watch signals"],
  ["watch_started,watch_stopped", "watches"], ["scan", "scans"],
  ["command", "commands"], ["provider_error", "provider errors"],
];
const PROVIDERS = ["helius", "rpc", "gmgn", "dexscreener", "geckoterminal",
                   "jupiter", "blockscout", "telegram"];
const HOURS = ["1", "6", "24", "72", "168"];
const FILTER_KEYS = ["chain", "kinds", "provider", "severity", "hours"] as const;

interface Failure {
  source: string;
  category: string;
  count: number;
  rate_limited: number;
  first_ts: number;
  last_ts: number;
  status: string | null;
  headline: string;
  detail: string;
}

// The feed below reads this exact path on this exact clock, and the shared
// store turns two readers of one path into one request. It used to be a
// second request -- `?limit=1` every minute -- for a block the feed's own
// response already carries.
const FEED_LIMIT = 120;
const FEED_EVERY = 6;

export default function Activity() {
  // Part 25: every filter narrows the server's read. The feed and this page
  // pass the same query string, so they are still one request.
  const [chain] = useUrlState<string>("chain", "");
  const [kinds, setKinds] = useUrlState<string>("kinds", "");
  const [provider, setProvider] = useUrlState<string>("provider", "");
  const [severity, setSeverity] = useUrlState<string>("severity", "");
  const [hours, setHours] = useUrlState<string>("hours", "24", HOURS);
  const p = new URLSearchParams();
  if (chain) p.set("chain", chain);
  if (kinds) p.set("kinds", kinds);
  if (provider) p.set("provider", provider);
  if (severity) p.set("severity", severity);
  if (hours !== "24") p.set("hours", hours);
  const query = p.toString() ? `&${p}` : "";
  const live = useLive<{ provider_failures?: Failure[] }>(
    `/activity?limit=${FEED_LIMIT}${query}`,
    { interval: FEED_EVERY },
  );
  const failures = live.data?.provider_failures ?? [];

  return (
    <>
      <div className="page-head">
        <h1>Activity</h1>
        <span className="sub">
          what the bot has done — events worth knowing about, not a log
        </span>
      </div>

      <div className="filters wrap">
        <ChainTabs />
        <label>Event</label>
        <select value={kinds} onChange={(e) => setKinds(e.target.value)}>
          <option value="">everything</option>
          {KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
        <label>Provider</label>
        <select value={provider} onChange={(e) => setProvider(e.target.value)}>
          <option value="">any</option>
          {PROVIDERS.map((v) => <option key={v} value={v}>{v}</option>)}
        </select>
        <label>Severity</label>
        <select value={severity} onChange={(e) => setSeverity(e.target.value)}>
          <option value="">all events</option>
          <option value="problems">problems only</option>
        </select>
        <div className="tabs" role="tablist" aria-label="Time">
          {HOURS.map((h) => (
            <button key={h} className={hours === h ? "active" : ""} onClick={() => setHours(h)}>
              {Number(h) >= 24 ? `${Number(h) / 24}D` : `${h}H`}
            </button>
          ))}
        </div>
        <ClearFilters keys={FILTER_KEYS} />
      </div>

      {failures.length > 0 && (
        <Panel
          title="Provider problems"
          note="Repeated refusals from one provider, grouped. The individual calls are still recorded."
        >
          <Table
            dense
            head={["Provider", "What happened", "Count", "First", "Latest"]}
            rows={failures.map((f) => [
              <b key="s">{f.source}</b>,
              <span key="h">
                <Badge tone={f.rate_limited >= f.count / 2 ? "warn" : "bad"}>
                  {f.rate_limited >= f.count / 2 ? "RATE LIMITED" : "FAILING"}
                </Badge>{" "}
                {f.detail}
              </span>,
              <b key="n">{num(f.count)}</b>,
              ago(f.first_ts),
              ago(f.last_ts),
            ])}
          />
        </Panel>
      )}

      <ActivityFeed limit={FEED_LIMIT} interval={FEED_EVERY} title="Events"
                    query={query} />
    </>
  );
}

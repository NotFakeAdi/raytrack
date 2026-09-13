// Things an operator should know happened — not an application log (§18).
//
// The complaint this exists for: a rate-limited hour rendered as forty
// identical `HTTPStatusError(...)` rows, which buries every event that
// actually mattered. Repeated provider failures are collapsed into one line
// each with a count and a first/latest, and the raw rows stay in `api_usage`
// for anyone who wants them.

import { useLive } from "../lib/refresh";
import ActivityFeed from "../components/ActivityFeed";
import { Badge, Panel, Table, ago, num } from "../lib/ui";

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
  const live = useLive<{ provider_failures?: Failure[] }>(
    `/activity?limit=${FEED_LIMIT}`,
    { interval: FEED_EVERY },
  );
  const failures = live.data?.provider_failures ?? [];

  return (
    <>
      <div className="page-head">
        <h1>Activity</h1>
        <span className="sub">
          what the bot has done in the last 24 hours
        </span>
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

      <ActivityFeed limit={FEED_LIMIT} interval={FEED_EVERY} title="All events" />
    </>
  );
}

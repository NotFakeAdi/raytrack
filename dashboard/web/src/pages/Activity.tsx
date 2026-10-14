// Things an operator should know happened — not an application log (§18).
//
// The complaint this exists for: a rate-limited hour rendered as forty
// identical `HTTPStatusError(...)` rows, which buries every event that
// actually mattered. Repeated provider failures are collapsed into one line
// each with a count and a first/latest, and the raw rows stay in `api_usage`
// for anyone who wants them.

import { REFRESH, useLive } from "../lib/refresh";
import ActivityFeed from "../components/ActivityFeed";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import { useUrlState } from "../lib/urlstate";
import { Segmented } from "../components/Segmented";
import { Badge, Freshly, Panel, StaleNote, Table, ago, num } from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";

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
// §20 NAMES THE CLOCKS SO A PAGE CANNOT QUIETLY OWN THE FASTEST ONE. This
// was a bare `6` -- below `REFRESH.live`, the tier whose own comment says
// "a trading screen", with nothing saying why a log of things that already
// happened deserved to outrun it. Six seconds costs ten requests a minute
// for rows that are already written; ten answers the same question.
const FEED_EVERY = REFRESH.live;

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
  const live = useLive<{
    provider_failures?: Failure[];
    voided?: string[];
    problem_free_kinds?: string[];
  }>(
    `/activity?limit=${FEED_LIMIT}${query}`,
    { interval: FEED_EVERY },
  );
  const failures = live.data?.provider_failures ?? [];

  // WHICH OPTIONS CANNOT MATCH, given the other filters already set.
  //
  // Two of these controls silently void a third. A Provider narrows the
  // feed to provider errors, so Provider + Event "alert" is a valid-looking
  // pair over a list that can never have a row. "Problems only" skips the
  // alert, signal, watch and trade reads entirely, because those tables
  // record no failure of their own -- so those four are empty by
  // construction too.
  //
  // Both rendered "Nothing recorded yet.", which reads as "the period was
  // quiet" and was really "these filters cannot agree". The server names
  // the dead combinations (`problem_free_kinds`); here they are DISABLED
  // with the reason on them, which is the rule a checkbox that cannot fire
  // must not exist.
  const quiet = new Set(live.data?.problem_free_kinds ?? []);
  // SPLIT ON THE COMMA. One option ("watches") sends two kinds as a single
  // comma list, which is how `kinds` reaches the server -- so testing the
  // whole string against the kind set never matched it and that option
  // stayed enabled while the two it stands for were both dead.
  const kindWhy = (k: string): string | undefined => {
    if (!k) return undefined;
    const parts = k.split(",");
    if (provider && parts.some((x) => x !== "provider_error"))
      return "a provider is selected, so only provider errors are listed";
    if (severity === "problems" && parts.every((x) => quiet.has(x)))
      return `${parts.map((x) => x.replace(/_/g, " ")).join(" and ")} record${
        parts.length > 1 ? "" : "s"} no failure of ${
        parts.length > 1 ? "their" : "its"} own`;
    return undefined;
  };
  const voided = live.data?.voided ?? [];

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): one purpose line, the
          pointer to Alpha one hover away, the ONE live pill for the read the
          feed and the provider block share. */}
      <PageHeader
        title="Activity"
        purpose="The operator stream: what the bot did, newest first, with repeated provider errors grouped."
        note="Every filter narrows the server's read. The curated high-value feed is Alpha; this is everything."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      <div className="filters">
       <div className="filter-row">
        <label>Chain</label>
        <ChainTabs />
        <Segmented label="Time" value={hours} onChange={setHours}
                   options={HOURS.map((h) => [h, Number(h) >= 24 ? `${Number(h) / 24}D` : `${h}H`] as [string, string])} />
        <Segmented label="Severity" value={severity} onChange={setSeverity}
                   options={[["", "All events"], ["problems", "Problems only"]]} />
       </div>
       <div className="filter-row">
        <Segmented label="Event" value={kinds} onChange={setKinds}
                   options={[["", "Everything"],
                             ...KINDS.map(([k, l]) =>
                               [k, l, kindWhy(k)] as [string, string, string | undefined])]} />
       </div>
       <div className="filter-row">
        <Segmented label="Provider" value={provider} onChange={setProvider}
                   options={[["", "Any"], ...PROVIDERS.map((v) => [v, v] as [string, string])]} />
        <ClearFilters keys={FILTER_KEYS} />
       </div>
      </div>

      {/* The header's pill says STALE for this read; the provider table,
          the feed and the disabled-filter reasons all come from it, and
          on their own said nothing, so a failed refresh left them looking
          current. */}
      <StaleNote reads={[{ what: "the activity read", ...live }]} />

      {/* And if a combination was already in the URL when the page opened,
          say so rather than showing an empty feed that reads as a quiet
          period. */}
      {voided.length > 0 && (
        <EmptyBlock title="These filters cannot both be satisfied."
                    why={`${voided.join("; ")}. The feed below is empty for that reason, not because the period was quiet.`} />
      )}

      {failures.length > 0 && (
        <Panel
          title="Provider problems"
          note={`Repeated refusals, grouped, over the same ${
            Number(hours) >= 24 ? `${Number(hours) / 24}D` : `${hours}H`
          } window and provider as the feed below. The individual calls are still recorded.`}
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

      {/* `pill={false}`: the header's pill IS this read's (the same path
          and clock, one request). The panel drew a second one, against
          the comment above that called the header's "the ONE live pill"
          (the brief's review, L4). */}
      <ActivityFeed limit={FEED_LIMIT} interval={FEED_EVERY} title="Events"
                    query={query} pill={false} />
    </>
  );
}

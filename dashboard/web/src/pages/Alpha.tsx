// The high-value feed: what actually happened that somebody should look at.
//
// §33, and the sentence that decides the whole design: **do not turn this into
// a raw transaction feed.** So the rows are selected by THRESHOLD, not by
// recency — an event that would not make somebody look does not appear, however
// recent it is. The thresholds are printed at the top rather than hidden in
// the service, because a feed whose bar nobody can see is a feed nobody can
// calibrate against.
//
// The Activity page is still the firehose. This is the opposite of it.

import { useLayoutEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { useLive } from "../lib/refresh";
import {
  Body, Chain, Freshly, Panel, Signal, TokenLink, WalletLink,
  ago, stamp, usd,
} from "../lib/ui";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import { Segmented } from "../components/Segmented";
import { useRefresh } from "../lib/refresh";
import { useObserved, useReviewed } from "../lib/reviewed";
import ClearFilters from "../components/ClearFilters";

interface Event {
  kind: string;
  ts: number;
  why: string;
  also?: string[];
  chain?: string;
  wallet?: string;
  token?: string | null;
  symbol?: string | null;
  alert_id?: number | null;
  alert_type?: string | null;
  signal_score?: number | null;
  buy_usd?: number | null;
  worth_usd?: number | null;
  discovery_value?: number | null;
  status?: string;
  reason?: string | null;
  changed_by?: string | null;
  wallet_b?: string;
  relation?: string;
  confidence?: string;
}

// An event's KIND is a category, so it is a tag, not a status badge: the
// old map painted "high-score signal" green and "whale event" amber, and
// green/amber/red mean ok/degraded/failed and money, nothing else. The one
// kind with a category hue of its own is the whale.
const KIND_CLASS: Record<string, string> = {
  WHALE_EVENT: "cat-whale",
};

const LABEL: Record<string, string> = {
  HIGH_SCORE_SIGNAL: "High-score signal",
  LARGE_POSITION: "Large position",
  WHALE_EVENT: "Whale event",
  NEW_CANDIDATE: "New candidate",
  PROMOTION: "Promotion",
  RELATIONSHIP: "Relationship",
};

const SPANS: [string, number][] = [
  ["24h", 86400],
  ["7d", 604800],
  ["30d", 2592000],
];

const FILTER_KEYS = ["span", "chain", "kind", "min_signal", "min_worth"] as const;

export default function Alpha() {
  const [, peek] = usePeek();
  const [span, setSpan] = useUrlNumber("span", 604800);
  const [chain] = useUrlState<string>("chain", "");
  const [kind, setKind] = useUrlState<string>("kind", "");
  // Part 24: floors that can only RAISE the feed's bar, applied by the
  // database read -- an event with no score or no worth is excluded by a
  // floor, never treated as zero.
  const [minSignal, setMinSignal] = useUrlState<string>("min_signal", "");
  const [minWorth, setMinWorth] = useUrlState<string>("min_worth", "");
  // §20: newest-first is the default because this is a feed, but "biggest
  // buy" and "strongest signal" are the two questions a reader actually
  // brings to it, and scrolling a week of rows to find them is not an answer.
  const [sort, setSort] = useUrlState<"recent" | "signal" | "buy">(
    "sort", "recent", ["recent", "signal", "buy"]);
  const { paused, setPaused } = useRefresh();
  const reviewed = useReviewed("alpha");
  // The fold opens itself whenever a floor or the order is set, and never
  // closes itself: resetting the last one must not snap it shut under the
  // pointer that just pressed it.
  const more = useRef<HTMLDetailsElement>(null);
  const folded = !!(minSignal || minWorth || sort !== "recent");
  useLayoutEffect(() => {
    if (folded && more.current) more.current.open = true;
  }, [folded]);

  // Quantised to five minutes, and that is the whole point.
  //
  // `Date.now()` here is read during RENDER, so `since_ts` moved every
  // second -- and the live store keys its cache on the PATH STRING. Every
  // render therefore minted a new key, a new subscription and a new
  // request, and left the old entry sitting in the map until the five
  // minute eviction. A feed page left open was a slow request leak that
  // looked exactly like polling.
  //
  // Five minutes because that matches the eviction window: the key now
  // changes at most as often as a dead entry is collected, and "the last
  // N hours" is still accurate to within five minutes, which for an alpha
  // feed it comfortably is.
  const BUCKET = 300;
  const since = Math.floor(Date.now() / 1000 / BUCKET) * BUCKET - span;
  const p = new URLSearchParams({ limit: "80", since_ts: String(since) });
  if (chain) p.set("chain", chain);
  if (kind) p.set("kind", kind);
  if (minSignal) p.set("min_signal", minSignal);
  if (minWorth) p.set("min_worth", minWorth);
  // THE SORT GOES TO THE SERVER. Every alpha query ends in a LIMIT, so the
  // order decides which rows exist at all -- sorting here reordered the
  // eighty most RECENT rows and called the top one the biggest buy of the
  // week. The client sort below stays, because the six kinds are merged
  // from six queries and the merge still has to be ordered.
  if (sort !== "recent") p.set("order", sort);
  const live = useLive<{
    rows: Event[];
    thresholds: Record<string, number>;
    excluded_kinds?: Record<string, string>;
  }>(
    `/intel/alpha?${p}`,
    { interval: 45, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  const th = live.data?.thresholds;
  // WHICH TYPES THE FLOORS HAVE RULED OUT. Three of the six events carry
  // no alert-time signal and two carry no wallet worth, so a floor on
  // either excludes them -- correctly, and until now invisibly: the Type
  // filter kept offering all six, so "signal 80+" plus Type "promotion"
  // was two chips over a list that could never have a row, rendering as a
  // quiet week. The server names them; here they are disabled with the
  // reason, which is the rule that a control which cannot fire must not
  // be offered.
  const excluded = live.data?.excluded_kinds ?? {};

  return (
    <>
      <div className="page-head">
        <h1>Alpha</h1>
        <span className="sub">The high-value feed — only the events worth interrupting for. The operator stream is on Activity.</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="filters">
       <div className="filter-row">
        <Segmented label="Time" value={String(span)}
                   onChange={(v) => setSpan(Number(v))}
                   options={SPANS.map(([l, sec]) => [String(sec), l.toUpperCase()] as [string, string])} />
        <label>Chain</label>
        <ChainTabs />
        <span className="spacer" />
        {/* Pausing is the app-wide clock, not a second one for this page:
            a feed that kept polling while the button said paused would be
            the worst of both. */}
        <button className={paused ? "warn" : ""} onClick={() => setPaused(!paused)}
                aria-pressed={paused}>
          {paused ? "▶ Resume live" : "⏸ Pause live"}
        </button>
        <button disabled={!reviewed.unread} onClick={reviewed.markAll}>
          Mark all reviewed{reviewed.unread ? ` · ${reviewed.unread}` : ""}
        </button>
       </div>
       <div className="filter-row">
        <Segmented label="Type" value={kind} onChange={setKind}
                   options={[["", "All"], ...Object.entries(LABEL)
                     .map(([k, l]) =>
                       [k, l, excluded[k]] as [string, string, string | undefined])]} />
        <span className="spacer" />
        {/* Outside the fold, so a floor set inside it still shows as a chip. */}
        <ClearFilters keys={FILTER_KEYS}
                      labels={{ min_signal: "signal ≥", min_worth: "worth ≥" }} />
       </div>
       {/* The floors and the order, folded: open whenever one is set, so a
           filter that is narrowing the feed is never out of sight. */}
       <details className="filter-more" ref={more}>
        <summary>Floors and order</summary>
        <div className="filter-row">
         <Segmented label="Min signal" value={minSignal} onChange={setMinSignal}
                    options={[["", "Feed bar"], ["75", "75+"], ["80", "80+"], ["85", "85+"], ["90", "90+"]]} />
         <Segmented label="Wallet wealth" value={minWorth} onChange={setMinWorth}
                    options={[["", "Any"], ["100000", "$100k+"], ["500000", "$500k+"],
                              ["1000000", "$1m+"], ["10000000", "$10m+"]]} />
         <Segmented label="Sort" value={sort}
                    onChange={(v) => setSort(v as typeof sort)}
                    options={[["recent", "Newest"], ["signal", "Strongest"], ["buy", "Biggest buy"]]} />
        </div>
       </details>
      </div>

      {/* The bar is the feed's own definition, so it sits on the feed as
          its info tip rather than as a fourth row of the filter band. */}
      <Panel title="Feed"
             note={th ? `Bar: signal ≥ ${th.min_signal} · buy ≥ ${usd(th.min_buy_usd)} · ` +
               `wallet worth ≥ ${usd(th.min_worth_usd)}. Anything quieter is on Activity.`
               : undefined}>
        <Body
          live={live}
          empty="Nothing has cleared the bar in this window. That is a quiet market or a quiet watchlist — the Activity page shows whether anything else is moving."
        >
          {(d) => (
            <FeedList
              rows={d.rows}
              sort={sort}
              reviewed={reviewed}
              peek={peek}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

/**
 * The rows themselves.
 *
 * Its own component so the unread watermark can be fed from a hook: `observe`
 * must run against the rows actually on screen, and hooks cannot be called
 * inside the render callback `Body` passes.
 */
function FeedList({ rows, sort, reviewed, peek }: {
  rows: Event[];
  sort: "recent" | "signal" | "buy";
  reviewed: ReturnType<typeof useReviewed>;
  peek: ReturnType<typeof usePeek>[1];
}) {
  useObserved(reviewed, rows.map((e) => e.ts));
  const ordered = [...rows].sort((a, b) => {
    if (sort === "recent") return b.ts - a.ts;
    // Absent sinks in both of the value sorts, the same rule the tables use:
    // "we could not read it" is not a small number.
    const pick = (e: Event) =>
      sort === "signal" ? e.signal_score : e.buy_usd;
    const x = pick(a);
    const y = pick(b);
    if (x == null && y == null) return b.ts - a.ts;
    if (x == null) return 1;
    if (y == null) return -1;
    return y - x;
  });

  return (
            <ul className="feed">
              {ordered
                .map((e, i) => (
                  <li
                    key={i}
                    className={`feed-row ${e.wallet ? "clickable" : ""}`
                      + (reviewed.isNew(e.ts) ? " unread" : "")}
                    // A row opens a quick view and the feed stays put: the
                    // alert when the event IS one, otherwise the wallet.
                    onClick={
                      e.chain && e.alert_id
                        ? (ev) => {
                            if ((ev.target as HTMLElement).closest("a,button")) return;
                            peek("alert", e.chain!, String(e.alert_id));
                          }
                        : e.wallet && e.chain
                          ? (ev) => {
                              if ((ev.target as HTMLElement).closest("a,button")) return;
                              peek("wallet", e.chain!, e.wallet!);
                            }
                          : undefined
                    }
                  >
                    <span className="f-when" title={stamp(e.ts)}>
                      {ago(e.ts)} ago
                    </span>
                    <span className={`chip ${KIND_CLASS[e.kind] ?? ""}`}>
                      {LABEL[e.kind] ?? e.kind}
                    </span>
                    {e.chain && <Chain chain={e.chain} />}
                    {e.wallet && e.chain && (
                      <WalletLink chain={e.chain} address={e.wallet}
                                  from={e.alert_id ? `alert:${e.alert_id}` : "alpha"} />
                    )}
                    {e.token && e.chain && (
                      <TokenLink chain={e.chain} token={e.token} symbol={e.symbol} />
                    )}
                    {e.alert_type && <Signal kind={e.alert_type} />}
                    {e.signal_score != null && (
                      // A number, not a verdict: every row here already cleared
                      // the bar, so a green cut at a typed 70 said nothing.
                      <b className="f-score" title="signal at the alert">
                        {e.signal_score.toFixed(0)}
                      </b>
                    )}
                    <span className="f-why">{e.why}</span>
                    {(e.also ?? []).map((a) => (
                      <span key={a} className="muted small">
                        · {a}
                      </span>
                    ))}
                    {e.alert_id ? (
                      <Link to={`/admin/alerts/${e.alert_id}`} className="f-link"
                            onClick={(ev) => ev.stopPropagation()}>
                        alert →
                      </Link>
                    ) : null}
                  </li>
                ))}
            </ul>
  );
}

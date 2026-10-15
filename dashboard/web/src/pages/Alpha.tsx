// The high-value feed: what actually happened that somebody should look at.
//
// §33, and the sentence that decides the whole design: **do not turn this into
// a raw transaction feed.** So the rows are selected by THRESHOLD, not by
// recency — an event that would not make somebody look does not appear, however
// recent it is. The thresholds are on the page, in their own card, because a
// feed whose bar nobody can see is a feed nobody can calibrate against.
//
// Track A of the owner's UX brief (2026-10-14): each event reads WHAT
// happened, WHO and WHICH TOKEN, WHY IT MATTERS, and DELIVERY (the alert's
// room, or how a sighting that never was a card reached the feed). A failed
// read is said as a failure, never as a quiet week.
//
// THE REDESIGN (owner, 2026-10-15, the SIEM reference 171.jpg): the page
// opens on the KINDS as big tiles -- each kind's count for the window
// (`/intel/alpha` `counts`, the same bars as the rows), its colour carrying
// what it is, every tile a filter. The floors and the order are labelled
// fields in one band (172.jpg), never a fold. The events are cards; beside
// them, delivery as a distribution card (also a filter) and the bar itself.
//
// The Activity page is still the firehose. This is the opposite of it.

import { Link } from "react-router-dom";
import { useLive } from "../lib/refresh";
import { Body, Freshly, Panel, StaleNote, ago, stamp, usd } from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock, ReadFailedBlock, TechDetails } from "../components/StateBlock";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import { useRefresh } from "../lib/refresh";
import { useObserved, useReviewed } from "../lib/reviewed";
import ClearFilters from "../components/ClearFilters";
import {
  Breakdown, DeliveryCell, EventList, GoodWord, StatusTiles, WhatTag, WhoCell,
  type Category, type Delivery, type Glyph, type Tile, type TileGroup, type Tone,
} from "../components/EventFeed";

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
  /** Where it went (`wallet_intel.alpha_delivery`). */
  delivery?: Delivery;
  /** The Good roster's word for the wallet; absent is "not on it". */
  roster?: { label: string; under_rule: boolean } | null;
}

// WHAT happened, as a word and the colour of what it means. A kind is a
// category, so the whale keeps its category hue (text only); a strong
// signal is the accent's second voice, a large buy amber -- size worth a
// look, never green: green and red are RESULTS, and a buy is not one yet
// (the feeds review, D5); the dashboard's own decisions are quiet.
const LABEL: Record<string, string> = {
  HIGH_SCORE_SIGNAL: "Strong signal",
  LARGE_POSITION: "Large buy",
  WHALE_EVENT: "Whale entered",
  NEW_CANDIDATE: "New candidate",
  PROMOTION: "Promoted",
  RELATIONSHIP: "Linked wallets",
};
const KIND_TONE: Record<string, Tone | Category> = {
  HIGH_SCORE_SIGNAL: "info",
  LARGE_POSITION: "warn",
  WHALE_EVENT: "whale",
  NEW_CANDIDATE: "muted",
  PROMOTION: "muted",
  RELATIONSHIP: "muted",
};
/** Each kind tile's mark (the whale keeps its category glyph). */
const KIND_ICON: Record<string, Glyph | undefined> = {
  HIGH_SCORE_SIGNAL: "bolt", LARGE_POSITION: "up", NEW_CANDIDATE: "star",
  PROMOTION: "check", RELATIONSHIP: "link",
};

const SPANS: [string, number][] = [
  ["24h", 86400],
  ["7d", 604800],
  ["30d", 2592000],
];
const SPAN_WORDS: Record<string, string> = {
  "24h": "Last 24 hours", "7d": "Last 7 days", "30d": "Last 30 days",
};

const FILTER_KEYS = ["span", "chain", "kind", "min_signal", "min_worth", "delivery"] as const;

export default function Alpha() {
  const [, peek] = usePeek();
  const [span, setSpan] = useUrlNumber("span", 604800);
  const [chain] = useUrlState<string>("chain", "");
  const [kind, setKind] = useUrlState<string>("kind", "");
  // An alert card vs feed only. A READ filter, sent to the server like the
  // rest: applied to the page's rows here, it left every kind tile counting
  // events the list did not show (the Track A review).
  const [delivery, setDelivery] = useUrlState<string>("delivery", "", ["", "card", "feed"]);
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
  if (delivery) p.set("delivery", delivery);
  // THE SORT GOES TO THE SERVER. Every alpha query ends in a LIMIT, so the
  // order decides which rows exist at all -- sorting here reordered the
  // eighty most RECENT rows and called the top one the biggest buy of the
  // week. The client sort below stays, because the six kinds are merged
  // from six queries and the merge still has to be ordered.
  if (sort !== "recent") p.set("order", sort);
  // No `isEmpty`: the feed says which empty it is -- a quiet window, or a
  // delivery filter that matches none of the events listed.
  const live = useLive<{
    ok?: boolean;
    reason?: string | null;
    /** A refusal's backend detail (an exception's class): collapsed. */
    detail?: string | null;
    rows: Event[];
    counts?: Record<string, number> | null;
    /** Events by delivery, inside the kind filter / without it. */
    events?: { card: number; feed: number } | null;
    events_all?: { card: number; feed: number } | null;
    thresholds: Record<string, number>;
    excluded_kinds?: Record<string, string>;
  }>(`/intel/alpha?${p}`, { interval: 45 });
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
  const counts = live.data?.counts;
  // A refusal counts nothing: its tiles are "—", never 0.
  const refused = !!live.data && live.data.ok === false;
  const rows = live.data?.rows ?? [];
  // Every tile is what pressing it lists, counted by the server inside the
  // OTHER group's filter: a kind under the delivery filter (`counts`), a
  // delivery class under the kind filter (`events`), All under the
  // delivery filter alone (`events_all`). Unknown is "—", never 0.
  const ea = refused ? null : live.data?.events_all;
  const ev = refused ? null : live.data?.events;
  const pick = (e: { card: number; feed: number } | null | undefined) =>
    e ? (delivery === "card" ? e.card : delivery === "feed" ? e.feed : e.card + e.feed) : null;
  const spanKey = SPANS.find(([, sec]) => sec === span)?.[0];

  // The kinds: each one's count over the window, a kind a floor rules out
  // disabled with its reason, a kind with nothing in the window left out
  // unless it is the filter in force.
  const kindTiles: Tile[] = [
    { key: "", label: "All events", n: pick(ea), tone: "accent", icon: "all",
      basis: spanKey ? `In the ${SPAN_WORDS[spanKey].toLowerCase()}` : undefined,
      hint: "One event can clear several bars; it is listed once, carrying its other reasons." },
    ...Object.entries(LABEL)
      .filter(([k]) => k === kind || !!excluded[k] || !counts || (counts[k] ?? 0) > 0)
      .map(([k, label]) => ({
        key: k, label, n: excluded[k] ? null : counts?.[k],
        tone: KIND_TONE[k] === "muted" ? "muted" : KIND_TONE[k],
        icon: KIND_ICON[k],
        disabled: excluded[k],
      } as Tile)),
  ];
  const deliveryTiles: Tile[] = [
    { key: "card", label: "Alert cards", n: ev?.card, tone: "ok",
      hint: "An alert card the judges sent; each row names its room" },
    { key: "feed", label: "Feed only", n: ev?.feed, tone: "muted",
      hint: "Never a Telegram card: a sighting, a candidate, a status change" },
  ];
  // The kinds OVERLAP, and the strip says so (the 2026-10-15 visual QA,
  // D18): 48 events beside kinds summing to 72 read as a miscount.
  const kindGroup: TileGroup = { label: "What happened", value: kind, onPick: setKind, tiles: kindTiles,
    note: "One event can clear several bars (a whale buy is often a large buy and a strong signal too), so it counts under each kind it cleared and the kinds add up to more than All events. The list shows it once, carrying its other reasons.",
    total: pick(ea) };
  const deliveryGroup: TileGroup = { label: "Delivery", value: delivery, onPick: setDelivery, tiles: deliveryTiles,
    note: "An alert card names the room it reached; every other event lives on the dashboard and was never a card. Hover a Feed only badge for where that event came from.",
    total: ev ? ev.card + ev.feed : null };
  const narrowed = !!(kind || delivery || minSignal || minWorth);

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the purpose is the
          registry's line (lib/nav.ts), the live pill the feed's one. The
          feed's two actions are the page's: pausing is the app-wide clock,
          not a second one for this page -- a feed that kept polling while
          the button said paused would be the worst of both. */}
      <PageHeader
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
        actions={
          <button className={paused ? "warn" : undefined} onClick={() => setPaused(!paused)}
                  aria-pressed={paused}>
            {paused ? "▶ Resume live" : "⏸ Pause live"}
          </button>
        }
        primary={
          <button className="primary" disabled={!reviewed.unread} onClick={reviewed.markAll}>
            Mark all reviewed{reviewed.unread ? ` · ${reviewed.unread}` : ""}
          </button>
        }
      />
      {/* A refresh that failed says so above what it kept (stale is not
          live, and not empty either). */}
      <StaleNote reads={[{ what: "the alpha feed", ...live }]} />

      <StatusTiles {...kindGroup} />

      {/* Every filter is a labelled field (172.jpg), the floors and the
          order included: they were a fold that opened itself whenever one
          was set, a filter narrowing the feed half out of sight. */}
      <div className="filters feed-filters">
        <div className="lfields">
          <label className="lfield">
            <span>Period</span>
            <select value={String(span)} onChange={(e) => setSpan(Number(e.target.value))}>
              {SPANS.map(([l, sec]) => <option key={l} value={String(sec)}>{SPAN_WORDS[l]}</option>)}
            </select>
          </label>
          <div className="lfield"><span>Chain</span><ChainTabs /></div>
          <label className="lfield">
            <span>Min signal</span>
            <select value={minSignal} onChange={(e) => setMinSignal(e.target.value)}>
              {[["", "Feed bar"], ["75", "75+"], ["80", "80+"], ["85", "85+"], ["90", "90+"]]
                .map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label className="lfield">
            <span>Wallet wealth</span>
            <select value={minWorth} onChange={(e) => setMinWorth(e.target.value)}>
              {[["", "Any"], ["100000", "$100k+"], ["500000", "$500k+"],
                ["1000000", "$1m+"], ["10000000", "$10m+"]]
                .map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label className="lfield">
            <span>Sort</span>
            <select value={sort} onChange={(e) => setSort(e.target.value as typeof sort)}>
              <option value="recent">Newest first</option>
              <option value="signal">Strongest signal</option>
              <option value="buy">Biggest buy</option>
            </select>
          </label>
          {/* Every filter here is shown by its own control -- the tiles,
              the delivery card and the fields -- so no chip repeats it
              (D16): Clear all, once two are set. */}
          <ClearFilters keys={FILTER_KEYS} shown={FILTER_KEYS}
                        labels={{ min_signal: "signal ≥", min_worth: "worth ≥",
                                  delivery: "delivery" }} />
        </div>
      </div>

      <div className="page-grid with-side">
        <div>
          <Panel title="Feed">
            {refused ? (
              // A failed read is a failure, said first; the backend's detail
              // is collapsed (the review: "the feed could not be read
              // (RuntimeError)" led with the class). The shared refusal
              // block (the 2026-10-14 UX brief): the server's reason as the
              // server's, a Retry, the class folded under Technical details.
              <>
                <ReadFailedBlock what="the alpha feed"
                                 refusal={live.data?.reason ?? "the server refused"}
                                 onRetry={live.reload} />
                <TechDetails text={live.data?.detail} />
              </>
            ) : (
            <Body live={live} what="the alpha feed">
              {() => rows.length ? (
                <FeedList
                  rows={rows}
                  sort={sort}
                  reviewed={reviewed}
                  peek={peek}
                />
              ) : narrowed ? (
                // The shared empty block (the 2026-10-14 UX brief): what was
                // looked at, and why nothing is there -- never a failure.
                <EmptyBlock title="No event in this window matches these filters."
                            checked="the feed over this window, with the filters above"
                            why="The feed was read; the tiles above count what each filter lists."
                            at={live.updatedAt} />
              ) : (
                <EmptyBlock title="Nothing has cleared the bar in this window."
                            checked="every event in this window against the feed's bar"
                            why={<>
                              That is a quiet market or a quiet watchlist, not a failure: the feed
                              was read. The <Link to="/admin/activity">Activity</Link> page shows
                              whether anything else is moving.
                            </>}
                            at={live.updatedAt} />
              )}
            </Body>
            )}
          </Panel>
        </div>

        {/* THE SIDE COLUMN: where each event went (also the Delivery
            filter), and the bar an event must clear -- the feed's own
            definition, on the page rather than behind an (i). */}
        <aside className="feed-side">
          <Breakdown title="Delivery" {...deliveryGroup}
                     foot="An alert card names the room it reached; feed-only events were never a Telegram card." />
          {th && (
            // Which bar each kind clears (`wallet_intel.ALPHA_MIN_*`); a
            // floor above only ever RAISES one (the read takes the larger).
            <section className="card">
              <div className="card-head"><h2 className="card-title">The feed's bar</h2></div>
              <ul className="bar-rules">
                <li><span>{LABEL.HIGH_SCORE_SIGNAL}</span>
                  <b>signal ≥ {Math.max(th.min_signal, Number(minSignal) || 0)}</b></li>
                <li><span>{LABEL.LARGE_POSITION}</span><b>buy ≥ {usd(th.min_buy_usd)}</b></li>
                <li><span>{LABEL.WHALE_EVENT}</span>
                  <b>worth ≥ {usd(Math.max(th.min_worth_usd, Number(minWorth) || 0))}</b></li>
              </ul>
              <p className="bd-foot">
                Candidates, promotions and linked wallets are the dashboard's own decisions.
                Anything quieter is on <Link to="/admin/activity">Activity</Link>.
              </p>
            </section>
          )}
        </aside>
      </div>
    </>
  );
}

/** WHY IT MATTERS, in one line: the event's own reason, the bars it also
 *  cleared, the signal at the alert, and the wallet's Good-roster word. */
function Why({ e }: { e: Event }) {
  return (
    <span className="ev-why-line">
      <b>{e.why}</b>
      {(e.also ?? []).map((a) => <span key={a}> · {a}</span>)}
      {e.signal_score != null && e.kind !== "HIGH_SCORE_SIGNAL" && (
        // A number, not a verdict: every row here already cleared the
        // bar, so a green cut at a typed 70 said nothing.
        <span title="signal at the alert"> · signal {e.signal_score.toFixed(0)}</span>
      )}
      {e.roster && <> · <GoodWord roster={e.roster} /></>}
    </span>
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
    <EventList
      label="Alpha events"
      rows={ordered.map((e, i) => ({
        key: i,
        unread: reviewed.isNew(e.ts),
        // A row opens a quick view and the feed stays put: the alert when
        // the event IS one, otherwise the wallet.
        onOpen: e.chain && e.alert_id
          ? () => peek("alert", e.chain!, String(e.alert_id))
          : e.wallet && e.chain
            ? () => peek("wallet", e.chain!, e.wallet!)
            : undefined,
        when: <span className="ev-when" title={stamp(e.ts)}>{ago(e.ts)} ago</span>,
        what: <WhatTag label={LABEL[e.kind] ?? e.kind} tone={KIND_TONE[e.kind] ?? "muted"} />,
        who: e.chain ? (
          <WhoCell chain={e.chain} wallet={e.wallet} token={e.token} symbol={e.symbol}
                   from={e.alert_id ? `alert:${e.alert_id}` : "alpha"}
                   more={e.wallet_b
                     ? <span className="muted small">↔ {e.wallet_b.slice(0, 4)}…{e.wallet_b.slice(-4)}</span>
                     : null} />
        ) : null,
        why: <Why e={e} />,
        delivery: <DeliveryCell d={e.delivery} />,
        aux: e.alert_id ? (
          <Link to={`/admin/alerts/${e.alert_id}`}>alert →</Link>
        ) : null,
      }))}
    />
  );
}

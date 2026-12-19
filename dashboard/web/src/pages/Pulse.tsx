// THE PULSE (owner, 2026-10-21: "even after doing this I dont think the
// website will look lively ... you are only working on functionality not
// actual visuals"). The landing page after login: a trading-terminal feed
// of what the bot just DID -- a dormant wallet waking, a good wallet
// buying, two or more tracked wallets on one token, a tracked buy crossing
// 2x / 5x, every watch alert -- each card with what the token did since.
//
// One decision list (the feed), ONE compact segmented filter, a slim live
// strip above it, and two small summaries beside it drawn from the same
// read. No toggle walls: sound and desktop alerts are two quiet switches,
// OFF until pressed, remembered in this browser only.
//
// WHERE IT COMES FROM (services/pulse.py): every event is published from a
// path that already ran -- a card Telegram accepted, a rung reply that
// landed -- as an O(1) append to an in-memory ring; nothing on the alert
// path reads or awaits for it. The page reads the ring once and every 30s
// (`/pulse`, built in a worker thread, each event's outcome since folded
// from the newest STORED price in one batched read) and the live stream
// adds what happens in between (`lib/pulse.ts`: fetch + the Bearer header,
// never an EventSource with a token in its URL).
//
// HONEST FIGURES: an outcome is drawn only when both prices are known and
// the stored one is newer than the event ("▲ 3.1x since"); otherwise the
// reason, in words. A peak is "at least". The ring starts at the process's
// boot, replayed from the record of the day before it, so a count that
// cannot cover the whole day says "since 14:02" instead of "today".

import { useCallback, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import "./pulse-layout.css";
import { PageHeader } from "../components/PageHeader";
import { Segmented, type SegOption } from "../components/Segmented";
import { EmptyBlock, PartialBlock } from "../components/StateBlock";
import { Flash, LiveDot, Ticker, type LiveState } from "../components/Live";
import { Body, StaleNote, WalletLink, ago, price, usd } from "../lib/ui";
import { Icon, type IconName } from "../lib/icons";
import { LineChart } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { useArrivals } from "../lib/motion";
import { useSecondTick } from "../lib/ticker";
import {
  NOTIFY_KEY, SOUND_KEY, askNotify, chime, desktop, feed, forgetOtherBoots, inCat,
  pulseKey, remember, usePref, usePulseStream, type PulseEvent, type PulsePage,
} from "../lib/pulse";

/** The segments before the first answer only; the server's `cats` (the ONE
 *  vocabulary, `services/pulse.CATS`) replace them, counts and all. */
const FALLBACK_CATS: [string, string][] = [
  ["all", "All"], ["dormant", "Dormant"], ["good", "Good wallets"],
  ["confluence", "Confluence"], ["win", "Wins"],
];
const CAT_KEYS = FALLBACK_CATS.map(([k]) => k);
const SHOWN_MAX = 150;
const SIDE_ROWS = 5;

const STATE_HEAD: Record<LiveState, string> = {
  live: "Live", connecting: "Connecting", retrying: "Reconnecting",
  busy: "Not live", closed: "Not live",
};
const STATE_WORD: Record<LiveState, string> = {
  live: "stream open",
  connecting: "opening the stream…",
  retrying: "stream dropped, reopening…",
  busy: "every stream slot taken · refreshing every 30s",
  closed: "refreshing every 30s",
};

const GLYPH: Record<PulseEvent["cat"], IconName> = {
  dormant: "moon", good: "trophy", confluence: "users", win: "chart", other: "eye",
};

function glyphOf(e: PulseEvent): IconName {
  if (e.cat !== "other") return GLYPH[e.cat];
  return e.kind === "trade" ? "wallet" : "eye";
}

/** "14:02" in the viewer's clock, 24-hour: the terminal's time gutter
 *  (a 12-hour "04:05 PM" wrapped the gutter onto two lines). */
function hhmm(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString([], {
    hour: "2-digit", minute: "2-digit", hour12: false });
}

/** An outcome as a trader reads it: 3.1x from 2x up, a percentage under. */
function fmtX(x: number): string {
  if (x >= 2) return `${x >= 10 ? x.toFixed(0) : x.toFixed(1)}x`;
  const p = (x - 1) * 100;
  return `${p >= 0 ? "+" : "−"}${Math.abs(p).toFixed(0)}%`;
}

/** The big figure on a card, and the one word under it saying what it is. */
function figureOf(e: PulseEvent): { main: string; sub: string | null; up?: boolean } {
  if (e.kind === "multiple" && e.rung) {
    return { main: `${e.rung}x`, sub: e.mcap ? `MC ${usd(e.mcap)}` : "since the buy", up: true };
  }
  if (e.usd !== undefined && e.usd !== null) {
    const main = `${e.usd_floor ? "≥ " : ""}${usd(e.usd)}`;
    const sub = e.kind === "crowd" ? "combined"
      : e.side === "sell" ? "sold for"
      : e.kind === "watch" || e.side === "buy" ? "bought" : null;
    return { main, sub };
  }
  if (e.value_usd) return { main: `≈${usd(e.value_usd)}`, sub: "value, not proceeds" };
  return { main: "—", sub: e.kind === "trade" || e.kind === "watch" ? "unpriced" : null };
}

function Outcome({ e }: { e: PulseEvent }) {
  const o = e.outcome;
  if (!o) return null;
  if (o.x === null || o.x === undefined) {
    // The server always says why (`services/pulse._fold`); nothing to say,
    // nothing drawn -- never a word of our own for a missing number.
    return o.why ? <span className="pe-out none">{o.why}</span> : null;
  }
  const up = o.x >= 1;
  const tip = `${o.basis ?? ""} · ${price(o.price)} read ${ago(o.at)} ago`;
  return (
    <Flash value={o.x} className={`pe-out ${up ? "up" : "down"}`}>
      <span title={tip}>
        <b aria-hidden="true">{up ? "▲" : "▼"}</b>{" "}
        <Ticker value={o.x} format={fmtX} />{" "}
        {e.ref_basis === "entry" ? "since entry" : "since"}
      </span>
    </Flash>
  );
}

function Who({ e }: { e: PulseEvent }) {
  const chain = e.chain ?? "solana";
  if (e.kind === "crowd" && e.members?.length) {
    // `members` is the first few; `members_n` is how many in all (a floor
    // when `members_floor`), never the length of the list carried.
    const more = (e.members_n ?? e.members.length) - 1;
    return (
      <span className="pe-who">
        <WalletLink chain={chain} address={e.members[0]} edit={false} />
        {more > 0 && (
          <span className="muted"> +{more}{e.members_floor ? " or more" : ""}</span>
        )}
      </span>
    );
  }
  if (!e.wallet) return null;
  return (
    <span className="pe-who">
      <WalletLink chain={chain} address={e.wallet} edit={false} from="pulse" />
    </span>
  );
}

function PulseCard({ e, fresh }: { e: PulseEvent; fresh: boolean }) {
  const fig = figureOf(e);
  const tokenHref = e.token && e.chain ? `/admin/tokens/${e.chain}/${e.token}` : null;
  return (
    <li className="pulse-ev" data-cat={e.cat} data-tier={e.tier}
        data-new={fresh || undefined}>
      <div className="pe-time" title={new Date(e.ts * 1000).toLocaleString()}>
        <b>{hhmm(e.ts)}</b>
        <span>{ago(e.ts)} ago</span>
      </div>
      <span className="pe-glyph" aria-hidden="true">
        <Icon name={glyphOf(e)} size={18} />
      </span>
      <div className="pe-body">
        <div className="pe-title">
          {tokenHref ? <Link to={tokenHref}>{e.title}</Link> : <span>{e.title}</span>}
          {e.tier === "top" && <span className="pe-top">Top</span>}
        </div>
        <div className="pe-meta">
          <Who e={e} />
          {e.chain && <span className={`chip chain-${e.chain}`}>{e.chain}</span>}
        </div>
        {e.subtitle && <span className="pe-sub pe-context">{e.subtitle}</span>}
      </div>
      <div className="pe-fig">
        <span className={`pe-money${fig.up ? " up" : ""}`}>{fig.main}</span>
        {fig.sub && <span className="pe-money-sub">{fig.sub}</span>}
        <Outcome e={e} />
      </div>
    </li>
  );
}

/** The slim live strip: connection, the day's counts, the last event. */
/** The last `HOURS` hours of `events` (those `pick` keeps), one count an
 *  hour, oldest first -- a KPI card's mini bars. An hour with nothing is 0:
 *  the feed was live and nothing of that kind happened. `before`: how many
 *  of the bars are hours wholly before `from` (the viewer's day start), so
 *  the card can tell them apart from today's (owner, 2026-10-25, at 00:29
 *  in Kolkata: "Events today 0" sat over bars of yesterday evening, with
 *  "last 12 hours" under the 0 -- it read as nothing in 12 hours). */
const HOURS = 12;
function hourly(events: PulseEvent[], pick: (e: PulseEvent) => boolean,
                from: number | null): { counts: number[]; before: number; total: number } {
  const now = Math.floor(Date.now() / 1000 / 3600);
  const counts = new Array<number>(HOURS).fill(0);
  let total = 0;
  for (const e of events) {
    if (!pick(e)) continue;
    const back = now - Math.floor(e.ts / 3600);
    if (back >= 0 && back < HOURS) { counts[HOURS - 1 - back] += 1; total += 1; }
  }
  let before = 0;
  if (from != null) {
    for (let i = 0; i < HOURS; i += 1) {
      const hourEnd = (now - (HOURS - 1 - i) + 1) * 3600;
      if (hourEnd <= from) before = i + 1;
    }
  }
  return { counts, before, total };
}

/** The card's own words for its bars: how many in the last 12 hours, and
 *  that the faded ones are before today when some are -- so a "today"
 *  figure of 0 beside tall bars is never a contradiction. */
function barsWord(h: { before: number; total: number }): string {
  return `${h.total.toLocaleString()} in ${HOURS}h${h.before ? " · faded: before today" : ""}`;
}

/** Bars, each its share of the busiest hour; decoration for the figure
 *  above it, so hidden from a screen reader (the figure is the fact). */
function MiniBars({ counts, before = 0, tone }: { counts: number[]; before?: number; tone?: "up" | "accent" }) {
  const max = Math.max(...counts, 1);
  return (
    <span className={`mini-bars${tone ? ` ${tone}` : ""}`} aria-hidden="true">
      {counts.map((c, i) => (
        <i key={i} style={{ height: `${Math.max(6, (c / max) * 100)}%` }}
           data-zero={c === 0 || undefined} data-before={i < before || undefined} />
      ))}
    </span>
  );
}

/** THE KPI ROW (owner, 2026-10-24, the "Pulse" dashboard reference: figure
 *  cards each carrying a small chart). Events, wins and top events with the
 *  last 12 hours as bars -- counted from the events this page holds -- and
 *  the stream's state with the last event. The figures are the server's
 *  day counts (`today`), unchanged. */
function Strip({ state, today, newest, events, from }: {
  state: LiveState;
  today: { label: string; events: number; wins: number; top: number; atLeast: boolean } | null;
  newest: number | null;
  events: PulseEvent[];
  from: number | null;
}) {
  useSecondTick();
  const all = hourly(events, () => true, from);
  const wins = hourly(events, (e) => e.cat === "win", from);
  const top = hourly(events, (e) => e.tier === "top", from);
  const n = (v: number) => Math.round(v).toLocaleString();
  return (
    <div className="pulse-kpis" role="group" aria-label="Live summary">
      <div className="pk-card">
        <span className="pk-label">Events {today?.label ?? "today"}</span>
        <b className="pk-fig">{today?.atLeast ? "≥ " : ""}<Ticker value={today?.events ?? null} format={n} /></b>
        <MiniBars counts={all.counts} before={all.before} tone="accent" />
        <span className="pk-foot">{barsWord(all)}</span>
      </div>
      <div className="pk-card">
        <span className="pk-label">Wins</span>
        <b className="pk-fig up"><Ticker value={today?.wins ?? null} format={n} /></b>
        <MiniBars counts={wins.counts} before={wins.before} tone="up" />
        <span className="pk-foot">{barsWord(wins)}</span>
      </div>
      <div className="pk-card">
        <span className="pk-label">Top events</span>
        <b className="pk-fig"><Ticker value={today?.top ?? null} format={n} /></b>
        <MiniBars counts={top.counts} before={top.before} tone="accent" />
        <span className="pk-foot">{barsWord(top)}</span>
      </div>
      <div className="pk-card pk-state">
        <span className="pk-label"><LiveDot state={state} /> {STATE_HEAD[state]}</span>
        <b className="pk-fig">{newest ? `${ago(newest)} ago` : "—"}</b>
        <span className="pk-foot">last event · {STATE_WORD[state]}</span>
      </div>
    </div>
  );
}

function Leaders({ rows }: { rows: PulseEvent[] }) {
  // Since the ALERT only: a rung's figure is measured from the wallet's
  // entry, a different claim, and it is on its own card.
  // One row per TOKEN, its best card: three cards on one token are one
  // move, and five rows of $ZORP would hide every other token.
  const byToken = new Map<string, PulseEvent>();
  for (const e of rows) {
    if (typeof e.outcome?.x !== "number" || !e.token || e.ref_basis === "entry") continue;
    const k = `${e.chain}:${e.token}`;
    const had = byToken.get(k);
    if (!had || (e.outcome.x as number) > (had.outcome!.x as number)) byToken.set(k, e);
  }
  const best = [...byToken.values()]
    .sort((a, b) => (b.outcome!.x as number) - (a.outcome!.x as number))
    .slice(0, SIDE_ROWS);
  return (
    <section className="card">
      <div className="card-head"><h2 className="card-title">Best since the alert</h2></div>
      {best.length ? (
        <ol className="pl-list">
          {best.map((e) => (
            <li key={pulseKey(e)}>
              <Link to={`/admin/tokens/${e.chain}/${e.token}`} className="pl-sym">
                {e.symbol ? `$${e.symbol}` : "token"}
              </Link>
              <span className="pl-what">{e.title}</span>
              <span className={`pl-x ${(e.outcome!.x as number) >= 1 ? "up" : "down"}`}>
                {(e.outcome!.x as number) >= 1 ? "▲" : "▼"} {fmtX(e.outcome!.x as number)}
              </span>
            </li>
          ))}
        </ol>
      ) : (
        <p className="muted small">No event here has a stored price since it yet.</p>
      )}
      <p className="pl-basis">Newest stored price against the price each card carried.</p>
    </section>
  );
}

/** TODAY, HOUR BY HOUR (owner, 2026-10-24, the DataFlow reference's area
 *  chart): how many events the feed holds in each hour since the day's
 *  start (or since the ring's first event when it cannot cover the day --
 *  `from`, the same start the strip says). Counted from the events this
 *  page HOLDS in the current view; when it holds fewer than the day's
 *  count, the head says "at least". An hour with nothing is 0: the feed was
 *  live and nothing happened -- unlike a gap, which this chart has none of
 *  because the ring covers every hour since `from`. */
function ActivityToday({ events, from, total }: {
  events: PulseEvent[]; from: number; total: number | null;
}) {
  useSecondTick();
  const now = Math.floor(Date.now() / 1000);
  const start = Math.floor(from / 3600) * 3600;
  const counts = new Map<number, number>();
  for (let h = start; h <= now; h += 3600) counts.set(h, 0);
  let held = 0;
  for (const e of events) {
    if (e.ts < from) continue;
    const h = Math.floor(e.ts / 3600) * 3600;
    if (!counts.has(h)) continue;
    counts.set(h, (counts.get(h) ?? 0) + 1);
    held += 1;
  }
  const floor = total !== null && held < total;
  const points = [...counts.entries()].map(([x, y]) => ({ x, y }));
  return (
    <section className="card pulse-activity">
      <div className="card-head">
        <h2 className="card-title">Activity by hour</h2>
        <span className="muted small">{floor ? "at least " : ""}{held} event{held === 1 ? "" : "s"}</span>
      </div>
      <LineChart points={points} height={190} area grid
                 format={(v) => (Number.isInteger(v) ? `${v}` : v.toFixed(1))}
                 xLabel={(x) => new Date(x * 1000).toLocaleString(undefined,
                   { weekday: "short", hour: "2-digit", minute: "2-digit" })}
                 note="Needs two hours of the feed to draw." />
    </section>
  );
}

function Busiest({ rows }: { rows: PulseEvent[] }) {
  const by = new Map<string, { e: PulseEvent; n: number }>();
  for (const e of rows) {
    if (!e.token) continue;
    const k = `${e.chain}:${e.token}`;
    const got = by.get(k);
    if (got) got.n += 1;
    else by.set(k, { e, n: 1 });
  }
  const top = [...by.values()].sort((a, b) => b.n - a.n).slice(0, SIDE_ROWS);
  const max = top[0]?.n ?? 1;
  return (
    <section className="card">
      <div className="card-head"><h2 className="card-title">Busiest tokens</h2></div>
      {top.length ? (
        <ol className="pb-list">
          {top.map(({ e, n }) => (
            <li key={`${e.chain}:${e.token}`}>
              <Link to={`/admin/tokens/${e.chain}/${e.token}`} className="pl-sym">
                {e.symbol ? `$${e.symbol}` : "token"}
              </Link>
              <span className="pb-bar" aria-hidden="true">
                <i style={{ transform: `scaleX(${n / max})` }} />
              </span>
              <b>{n}</b>
            </li>
          ))}
        </ol>
      ) : (
        <p className="muted small">No token in this view yet.</p>
      )}
      <p className="pl-basis">Events per token in the feed shown.</p>
    </section>
  );
}

export default function Pulse() {
  const [cat, setCat] = useUrlState<string>("cat", "all", CAT_KEYS);
  // "Today" is the viewer's day: the offset in minutes east of UTC.
  const tz = -new Date().getTimezoneOffset();
  const live = useLive<PulsePage>(
    `/pulse?cat=${encodeURIComponent(cat)}&limit=100&tz=${tz}`,
    { interval: REFRESH.active });
  const page = live.data;

  // Sound and desktop alerts: OFF until pressed, remembered in this browser.
  const [sound, setSound] = usePref(SOUND_KEY);
  const [notify, setNotify] = usePref(NOTIFY_KEY);
  const soundRef = useRef(sound);
  const notifyRef = useRef(notify);
  soundRef.current = sound;
  notifyRef.current = notify;
  // Keyed (boot, id) like every event here (`pulseKey`): ids restart with
  // every server process.
  const told = useRef<Set<string>>(new Set());

  // What the stream delivered since the page's read, keyed (boot, id); the
  // server's copy replaces a held one whole (`lib/pulsefeed.ts`).
  const [streamed, setStreamed] = useState<Map<string, PulseEvent>>(() => new Map());
  const onEvent = useCallback((e: PulseEvent, fresh: boolean) => {
    setStreamed((m) => remember(m, e));
    const k = pulseKey(e);
    if (fresh && e.tier === "top" && e.source === "live" && !told.current.has(k)) {
      told.current.add(k);
      if (soundRef.current) chime();
      if (notifyRef.current) {
        desktop(e, [e.subtitle, e.symbol ? `$${e.symbol}` : null, e.chain]
          .filter(Boolean).join(" · "));
      }
    }
  }, []);
  // A restart (every push): the old process's ids name other events now,
  // and the page's read is the old process's -- read the new one at once
  // rather than at the next tick.
  const reloadRef = useRef(live.reload);
  reloadRef.current = live.reload;
  const onBoot = useCallback((boot: number) => {
    setStreamed((m) => forgetOtherBoots(m, boot));
    told.current = new Set();
    reloadRef.current();
  }, []);
  const stream = usePulseStream(onEvent, onBoot);

  // The feed, and the live events newer than the read the counts were built
  // from (same process only).
  const { rows, extra } = useMemo(() => feed(page, streamed, cat, SHOWN_MAX),
                                  [page, streamed, cat]);
  const isNew = useArrivals(rows.map(pulseKey), page !== null, cat);

  const today = useMemo(() => {
    if (!page) return null;
    const t = page.today;
    const more = extra.filter((e) => e.ts >= t.from);
    return {
      label: t.complete ? "today" : `since ${hhmm(t.from)}`,
      events: t.events + more.length,
      wins: t.wins + more.filter((e) => e.cat === "win").length,
      top: t.top + more.filter((e) => e.tier === "top").length,
      atLeast: !!page.warm?.truncated,
    };
  }, [page, extra]);
  const newest = useMemo(() => {
    const boot = page?.ring.boot ?? null;
    const all = [...(page?.events ?? []),
                 ...[...streamed.values()].filter((e) => boot === null || (e.boot ?? 0) >= boot)];
    return all.length ? Math.max(...all.map((e) => e.ts)) : null;
  }, [page, streamed]);

  const options: SegOption[] = (page?.cats ?? FALLBACK_CATS.map(([key, label]) =>
    ({ key, label, n: null as number | null }))).map((c) => {
    const n = c.n === null ? null : c.n + extra.filter((e) => inCat(e, c.key)).length;
    return [c.key, <span className="seg-n-wrap" key={c.key}>
      {c.label}{n !== null && <span className="seg-n">{n}</span>}
    </span>];
  });

  const boot = page?.ring.boot ?? null;
  const warmFailed = page && page.warm && page.warm.ok === false;
  // Inside the backoff a reload cannot re-read the record (the server holds
  // it to `retry_at`): no Retry that does nothing. Past it, a press reads it.
  const warmRetryable = !page?.warm.retry_at || Date.now() / 1000 >= page.warm.retry_at;
  // A failed read is said as one, never as a finding: an unread roster is
  // not "Good wallets 0" (the server sends that count as null), and an
  // unread price is not "no price since".
  const rosterFailed = !!page && (!page.good_known || !!page.good_error);
  const pricesFailed = !!page && !!page.outcome_error;
  const failedReads = [
    rosterFailed && (page?.good_known
      ? "the good-wallet roster (its last good read is used)"
      : "the good-wallet roster"),
    pricesFailed && "the stored prices since each card",
  ].filter((x): x is string => !!x);
  const failedWhy = [page?.good_error && `roster: ${page.good_error}`,
                     page?.outcome_error && `prices: ${page.outcome_error}`]
    .filter((x): x is string => !!x).join(" · ") || null;

  return (
    <div className="page pulse-home">
      <PageHeader
        band
        purpose="Live activity across watched tokens"
        note={
          <>
            Each card is something the bot already did: a card it sent, a
            rung it replied with. The outcome is the token&apos;s newest
            stored price against the price the card carried, drawn only when
            both are known. The feed holds what happened since the last
            restart{boot ? ` (${hhmm(boot)})` : ""}, replayed from the record
            of the day before it. Sound and desktop alerts fire for top
            events only, and are off until you switch them on.
          </>
        }
        actions={
          <>
            <button type="button" className={`tiny${sound ? " active" : ""}`}
                    aria-pressed={sound} title="Chime on a top event (this browser only)"
                    onClick={() => {
                      setSound(!sound);
                      if (!sound) chime();
                    }}>
              <Icon name="volume" size={14} /> Sound {sound ? "on" : "off"}
            </button>
            <button type="button" className={`tiny${notify ? " active" : ""}`}
                    aria-pressed={notify}
                    title="A desktop notification on a top event (this browser only)"
                    onClick={async () => {
                      if (notify) {
                        setNotify(false);
                        return;
                      }
                      setNotify(await askNotify());
                    }}>
              <Icon name="bell" size={14} /> Desktop {notify ? "on" : "off"}
            </button>
          </>
        }
      />

      <Strip state={stream.state} today={today} newest={newest}
             events={page ? [...page.events, ...extra] : []}
             from={page?.today.from ?? null} />

      {/* THE LEAD ROW: the day's activity, wide, beside where it went. */}
      {page && (
        <div className="page-grid with-side pulse-lead">
          <ActivityToday
            events={[...page.events, ...extra]}
            from={page.today.from}
            total={cat === "all" ? (today?.events ?? null) : null} />
          <Busiest rows={rows} />
        </div>
      )}

      <div className="pulse-filter">
        <h2 className="card-title">Live feed</h2>
        <Segmented label="Show" value={cat} onChange={setCat} options={options} />
      </div>

      <StaleNote reads={[{ what: "the feed", state: live.state, updatedAt: live.updatedAt,
                           error: live.error, cause: live.cause, reload: live.reload }]} />
      {warmFailed && (
        <PartialBlock title="Only events since the last restart are shown"
                      read={[`events since ${boot ? hhmm(boot) : "the restart"}`]}
                      failed={["the record of the day before it"]}
                      note={page?.warm.retry_at
                        ? `The record is read again on the first refresh after ${hhmm(page.warm.retry_at)}.`
                        : undefined}
                      details={page?.warm.why ?? null}
                      onRetry={warmRetryable ? live.reload : undefined} />
      )}
      {failedReads.length > 0 && (
        <PartialBlock title="Part of the feed could not be read"
                      read={["the events themselves"]}
                      failed={failedReads}
                      note={page && !page.good_known
                        ? "Until the roster reads, no event is called a good wallet's and Good wallets shows no count."
                        : undefined}
                      details={failedWhy} onRetry={live.reload} />
      )}

      <div className="page-grid with-side pulse-grid">
        <div className="pulse-main">
          <Body live={live} what="the feed" rows={8}>
            {() => rows.length ? (
              <ol className="pulse-feed" aria-live="polite" aria-relevant="additions">
                {rows.map((e) => (
                  <PulseCard key={pulseKey(e)} e={e} fresh={isNew(pulseKey(e))} />
                ))}
              </ol>
            ) : (
              <EmptyBlock
                title={cat === "all" ? "Nothing has happened yet." : "Nothing in this view yet."}
                checked={`the live feed since ${boot ? hhmm(boot) : "the last restart"} and the record of the day before it`}
                why="An event appears here the moment the bot sends its card." />
            )}
          </Body>
        </div>
        <aside className="pulse-aside">
          <Leaders rows={rows} />
        </aside>
      </div>
    </div>
  );
}

// The watchboard: every watch that is running, as a card with a countdown.
//
// Cards rather than a table because the question here is not "compare forty
// rows" but "what is happening to this one" -- time left, alerts so far, and
// the two controls that act on it.
//
// THREE KINDS, SHOWN APART (the owner, 2026-10-21: "it feels like the
// watchlist is rigged and not working properly with alerts"). The engine's
// watches -- a tracked wallet bought, the engine measures what happened next
// -- were cards like any other: a countdown, "0 alerts", one "room" and a
// Stop that could not act. They never send a buyer alert, by design. Now the
// ALERTING watches come first (the same count as the top bar's "N
// alerting"), seats on chains that cannot alert next, and the engine's last,
// each saying what it does (`WatchKind.tsx`).

import { useNavigate } from "react-router-dom";
import ActivityFeed from "../components/ActivityFeed";
import { REFRESH, useLive } from "../lib/refresh";
import { MarketBadge, type MarketState } from "./Tokens";
import {
  Action,
  Body,
  Chain,
  Countdown,
  Freshly,
  Missing,
  Panel,
  ago,
  num,
  pct,
  price,
  short,
  usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { AlertsCell, ENGINE_NOTE, WatchKindTag, kindOf, type WatchKind } from "../components/WatchKind";

interface W {
  mint: string; symbol: string | null; name: string | null; chain: string;
  pool: string | null; until: number; seconds_left: number; started: number | null;
  /** Null on an engine watch: it cannot alert, so there is no count (n/a). */
  alerts: number | null; mcap_at_watch: number | null; rooms: number | null;
  chats: number[] | null; missing_signals: string[];
  /** What the watch can do, decided by the server (`watch_service`). */
  kind?: WatchKind;
  source?: "registry" | "engine" | "both";
  reason?: string | null;
  /** The engine row's sentence, from the server. */
  note?: string;
  /** Whether Stop has a seat to end. An engine row has none. */
  stoppable?: boolean;
  /** The last STORED reading, with its age. Null when nothing ever read it —
   *  which is a different fact from a price of zero. No provider is called to
   *  fill this in; the browser must never be able to cause one (§23). */
  market: { ts: number; price_usd: number | null; mcap_usd: number | null;
            liquidity_usd: number | null; volume24h: number | null } | null;
  mcap_change_pct: number | null;
  /** 5m / 1h / 24h price moves from the bot's own last market read, or null. */
  change: { m5: number | null; h1: number | null; h24: number | null } | null;
  freshness: "LIVE" | "PARTIAL" | "STALE" | "NOT_MEASURED";
  reading_age: number | null;
  /** Market state, from the one contract every surface uses. The watch's
   *  own state (active, time left) is a different fact, shown apart. */
  market_state?: MarketState;
  watch_state?: "ACTIVE" | "ENDED";
}

interface Board {
  watches: W[];
  /** Counts by kind, from the server. `engine_only` is null when the
   *  engine's half could not be read (`engine_error` says why). */
  alerting?: number; cannot_alert?: number; engine_only?: number | null;
  engine_error?: string | null; engine_note?: string;
  /** Whether the main Helius webhook took its last push (null: not known). */
  solana_feed?: "synced" | "failed" | null;
}

function Move({ v, why = "the last reading carried no move for this window" }: {
  v: number | null | undefined; why?: string;
}) {
  if (v == null) return <span className="muted" title={why}>—</span>;
  return <span className={v >= 0 ? "ok" : "bad"}>{pct(v)}</span>;
}

/** A figure the card has no reading for. Short, because a third of a card
 *  cannot hold NOT MEASURED -- it was clipped to "NOT MEASUR" -- with the
 *  reason on hover. */
function NoRead({ why }: { why: string }) {
  return <i className="wcard-none" title={why}>no reading</i>;
}

function span(started: number | null, until: number): string {
  if (!started) return "—";
  const h = (until - started) / 3600;
  return h >= 48 ? `${Math.round(h / 24)}d` : `${Math.round(h)}h`;
}

function WatchCard({ w, onStopped }: { w: W; onStopped: () => void }) {
  const nav = useNavigate();
  const kind = kindOf(w);
  const engine = kind === "engine";
  return (
    <div className={`wcard ${w.seconds_left < 600 ? "ending" : ""}`}>
      {/* Two rows: the name and the time left, then the states.
          On one row the symbol was the only thing allowed to
          shrink, and it shrank to nothing -- cards showed "|". */}
      <div className="wcard-top">
        <span className="wcard-sym" title={w.name ?? undefined}>
          {w.symbol || short(w.mint, 6, 4)}
        </span>
        <span style={{ marginLeft: "auto" }}>
          <Countdown until={w.until} />
        </span>
      </div>
      <div className="wcard-meta">
        <Chain chain={w.chain} />
        <WatchKindTag kind={kind} rooms={w.rooms} chain={w.chain} note={w.note} />
        <span className="small muted" title={engine
          ? "The engine's own window: it measures the token until then, whatever the market data says."
          : "The watch itself: it runs until the countdown ends, whatever the market data says."}>
          {span(w.started, w.until)} {engine ? "engine window" : "watch"}
          {w.watch_state === "ENDED" ? " · ended" : ""}
        </span>
        <MarketBadge m={w.market_state} />
        <span className="addr mono small muted" style={{ marginLeft: "auto" }}>
          {short(w.mint, 6, 6)}
        </span>
      </div>

      {/* §10. What a trader looks at, from STORED readings.
          Every figure is dated, because a stored price without
          its age is a stale number wearing a current label. */}
      <div className="wcard-grid">
        <div className="wcard-cell">
          <b>
            {w.market?.mcap_usd != null
              ? usd(w.market.mcap_usd)
              : <NoRead why="no market reading is stored for this token yet" />}
          </b>
          {/* "now" only while it is: a 25-hour-old cap is not. */}
          <span>{w.market && w.freshness !== "LIVE" ? `mc · ${ago(w.market.ts)} ago` : "mc now"}</span>
        </div>
        <div className="wcard-cell">
          <b>{w.mcap_at_watch != null ? usd(w.mcap_at_watch)
            : <NoRead why="no cap was read when the watch started" />}</b>
          <span>mc at watch</span>
        </div>
        <div className="wcard-cell">
          <b className={(w.mcap_change_pct ?? 0) >= 0 ? "ok" : "bad"}>
            {w.mcap_change_pct == null
              ? <NoRead why="needs both a cap at watch and a current cap" />
              : pct(w.mcap_change_pct)}
          </b>
          <span>since watch</span>
        </div>
        <div className="wcard-cell">
          <b>
            {w.market?.liquidity_usd != null
              ? usd(w.market.liquidity_usd)
              : <NoRead why="the last reading carried no liquidity" />}
          </b>
          <span>liquidity</span>
        </div>
        <div className="wcard-cell">
          <b title={w.market?.price_usd != null ? `$${w.market.price_usd}` : undefined}>
            {w.market?.price_usd != null
              ? price(w.market.price_usd)
              : <NoRead why="the last reading carried no price" />}
          </b>
          <span>price</span>
        </div>
        <div className="wcard-cell">
          <b><AlertsCell kind={kind} alerts={w.alerts} /></b>
          <span>alerts</span>
        </div>
        <div className="wcard-cell wcard-moves">
          <b>
            <span><em>5m</em> <Move v={w.change?.m5} /></span>
            <span><em>1h</em> <Move v={w.change?.h1} /></span>
            <span><em>24h</em> <Move v={w.change?.h24} /></span>
          </b>
        </div>
      </div>
      <span className="small muted" title="The bot's last reading. Opening this page does not fetch a new one.">
        {w.market ? `read ${ago(w.market.ts)} ago` : "never read"}
        {" · "}
        {engine ? "no room: nothing is sent"
          : `${num(w.rooms)} room${w.rooms === 1 ? "" : "s"}`}
      </span>

      <Missing signals={w.missing_signals} />

      <div className="wcard-foot">
        <button onClick={() => nav(`/admin/tokens/${w.chain}/${w.mint}`)}>
          Open
        </button>
        {/* No Stop where it cannot act: an engine row holds no seat, and
            the stop ended in "nothing is watching that". */}
        {w.stoppable !== false && !engine && (
          <Action
            label="Stop"
            danger
            path="/watches/stop"
            body={{ mint: w.mint, scope: "all", confirm: true }}
            confirm={`This ends the watch in ${w.rooms ?? "all"} room${
              w.rooms === 1 ? "" : "s"
            }, including rooms you are not in.`}
            onDone={onStopped}
          />
        )}
      </div>
    </div>
  );
}

export default function Live() {
  // THE SAME ROWS AS THE WATCHES PAGE, SO THE SAME CACHE KEY. The route
  // defaults to `scope=active`, so this asked for exactly what
  // `Watches.tsx` asks for -- and spelled the path differently, which is
  // a different entry in the shared store. Walking Watchboard → Watches
  // refetched a list the app was already holding. The interval is named
  // for the same reason the path is shared: a bare 10 here and a bare 15
  // there is two people guessing at one answer.
  // No `isEmpty`: no watch running is this page's own block (where a watch
  // comes from), not Body's generic sentence.
  const live = useLive<Board>("/watches?scope=active", {
    interval: REFRESH.live,
  });

  // UNKNOWN IS NOT ZERO. The tiles summed `live.data?.watches ?? []`, so
  // before the first answer -- and after a failed one -- the board said
  // "0 running". Now they wait (a skeleton), or say nothing they cannot.
  const rows = live.data?.watches ?? null;
  const waiting = live.data === null && !live.error;
  const of = (k: WatchKind) => rows ? rows.filter((w) => kindOf(w) === k) : null;
  const alerting = of("alerting");
  const placed = of("cannot_alert");
  const engine = of("engine");
  // Alerts and rooms belong to the watches that have seats: an engine row's
  // "1 room" was the chat that once asked, and its "0 alerts" a count of
  // something it can never do.
  const seated = rows ? rows.filter((w) => kindOf(w) !== "engine") : null;
  const byChain = (alerting ?? []).reduce<Record<string, number>>((a, w) => {
    a[w.chain] = (a[w.chain] ?? 0) + 1;
    return a;
  }, {});
  const sum = (f: (w: W) => number) => seated ? seated.reduce((a, w) => a + f(w), 0) : null;
  const count = (k: string) => (rows ?? []).filter((w) => w.freshness === k).length;
  const engineNote = live.data?.engine_note || ENGINE_NOTE;
  const engineUnread = !!live.data?.engine_error;
  // A Solana seat counts as alerting by its chain; a failed webhook push is
  // why it may hear nothing, said on the tile that counts it.
  const solanaFeedDown = live.data?.solana_feed === "failed" && (byChain.solana ?? 0) > 0;

  return (
    <>
      <PageHeader
        title="Watchboard"
        purpose="Every watch running right now: time left, the market since the watch began, and its alerts."
        note="Market figures are the bot's last STORED reading, each with its age; opening this page fetches nothing. Alerting watches come first; engine watches measure what a tracked wallet's buy did next and send no buyer alerts. Stop uses the same service function /unwatch calls, and ends the watch in every room that holds it."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      {/* The per-chain counts were a tile each -- a row that grew a tile
          per chain. They are the Alerting tile's basis now: one meaning. */}
      <SummaryRow label="The watchboard at a glance">
        <SummaryTile label="Alerting" loading={waiting} value={alerting ? num(alerting.length) : null}
                     basis={[
                       Object.entries(byChain).map(([c, n]) => `${c} ${n}`).join(" · "),
                       placed?.length ? `+${num(placed.length)} placed where nothing can alert` : "",
                       solanaFeedDown ? "Solana webhook push failed" : "",
                     ].filter(Boolean).join(" · ") || undefined}
                     tone={solanaFeedDown ? "warn" : undefined}
                     term="Live /watch seats on Solana, Ethereum or Base: the only watches that can send a buyer alert. The top bar counts the same." />
        <SummaryTile label="Alerts so far" loading={waiting}
                     value={num(sum((w) => w.alerts ?? 0))}
                     basis="fired on the watches with a room" />
        <SummaryTile label="Rooms" loading={waiting}
                     value={num(sum((w) => w.rooms ?? 0))}
                     basis="summed over the watches with a room" />
        <SummaryTile label="Engine watches" loading={waiting}
                     value={engineUnread ? null : engine ? num(engine.length) : null}
                     basis={engineUnread ? "the engine's watches could not be read" : engineNote}
                     tone={engineUnread ? "warn" : undefined} />
        {/* NOT ONE THING. `freshness !== "LIVE"` is three different
            states -- STALE (older than the window), PARTIAL (young, but a
            core field is missing) and NOT_MEASURED (never read) -- and the
            label called all three "stale readings" under a hint reading
            "older than ten minutes, or none yet", which describes two of
            them and misdescribes the third. §18 keeps these words apart
            precisely because they mean different work. */}
        <SummaryTile label="Not current" loading={waiting}
                     value={rows ? num(rows.filter((w) => w.freshness !== "LIVE").length) : null}
                     tone={(rows ?? []).some((w) => w.freshness === "STALE") ? "warn" : undefined}
                     basis={!rows ? undefined : (() => {
                       const parts = [
                         [count("STALE"), "older than ten minutes"],
                         [count("PARTIAL"), "current but missing a field"],
                         [count("NOT_MEASURED"), "never read"],
                       ].filter(([c]) => (c as number) > 0)
                        .map(([c, w]) => `${c} ${w}`);
                       return parts.length ? parts.join(" · ")
                                           : "every reading is current";
                     })()} />
      </SummaryRow>

      <Panel
        title="Alerting watches"
        note="Live /watch seats on a chain the bot sweeps for buys. Stop uses the same service function /unwatch calls, and ends the watch in every room that holds it."
      >
        <Body live={live} what="the running watches">
          {(d) => !d.watches?.length ? (
            <EmptyBlock title="No watch is running."
                        checked="every room's live watches and the engine's open watches"
                        why="Start one with /watch in Telegram, or from a token page here."
                        at={live.updatedAt} />
          ) : !alerting?.length ? (
            <EmptyBlock title="No watch can alert right now."
                        checked="every room's live /watch seats"
                        why={`${engine?.length ? `The ${num(engine.length)} engine watch${engine.length === 1 ? "" : "es"} below send no buyer alerts. ` : ""}Start one with /watch in Telegram, or from a token page here.`}
                        at={live.updatedAt} />
          ) : (
            <div className="cards">
              {alerting.map((w) => <WatchCard key={`${w.chain}:${w.mint}`} w={w} onStopped={live.reload} />)}
            </div>
          )}
        </Body>
      </Panel>

      {!!placed?.length && (
        <Panel title="Placed, cannot alert"
               note="Seats on BNB or Robinhood. Nothing sweeps those chains for buys, so these track price and stay listed but can never alert on a wallet.">
          <div className="cards">
            {placed.map((w) => <WatchCard key={`${w.chain}:${w.mint}`} w={w} onStopped={live.reload} />)}
          </div>
        </Panel>
      )}

      {(!!engine?.length || engineUnread) && (
        <Panel title={`Engine watches · ${engineNote}`}
               note="Opened when a tracked wallet bought: the engine records what the token did next, for the wallet's record. Never on the webhook and never judged, so no buyer alert by design; it ends on its own clock.">
          {engineUnread ? (
            <EmptyBlock title="The engine's watches could not be read."
                        checked="the engine's open token watches"
                        why={live.data?.engine_error ?? "the read failed"}
                        at={live.updatedAt} />
          ) : (
            <div className="cards">
              {(engine ?? []).map((w) => <WatchCard key={`${w.chain}:${w.mint}`} w={w} onStopped={live.reload} />)}
            </div>
          )}
        </Panel>
      )}

      <ActivityFeed limit={30} interval={8} title="What the watches are seeing" />
    </>
  );
}

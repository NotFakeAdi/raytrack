// The watchboard: every watch that is running, as a card with a countdown.
//
// Cards rather than a table because the question here is not "compare forty
// rows" but "what is happening to this one" -- time left, alerts so far, and
// the two controls that act on it.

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
  Stat,
  ago,
  num,
  pct,
  price,
  short,
  usd,
} from "../lib/ui";

interface W {
  mint: string; symbol: string | null; name: string | null; chain: string;
  pool: string | null; until: number; seconds_left: number; started: number | null;
  alerts: number; mcap_at_watch: number | null; rooms: number | null;
  chats: number[] | null; missing_signals: string[];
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

export default function Live() {
  const nav = useNavigate();
  // THE SAME ROWS AS THE WATCHES PAGE, SO THE SAME CACHE KEY. The route
  // defaults to `scope=active`, so this asked for exactly what
  // `Watches.tsx` asks for -- and spelled the path differently, which is
  // a different entry in the shared store. Walking Watchboard → Watches
  // refetched a list the app was already holding. The interval is named
  // for the same reason the path is shared: a bare 10 here and a bare 15
  // there is two people guessing at one answer.
  const live = useLive<{ watches: W[] }>("/watches?scope=active", {
    interval: REFRESH.live,
    isEmpty: (d) => !(d as { watches: W[] }).watches?.length,
  });

  const rows = live.data?.watches ?? [];
  const byChain = rows.reduce<Record<string, number>>((a, w) => {
    a[w.chain] = (a[w.chain] ?? 0) + 1;
    return a;
  }, {});

  return (
    <>
      <div className="page-head">
        <h1>Watchboard</h1>
        <span className="sub">every watch running right now</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="Running" value={num(rows.length)} big />
        <Stat label="Alerts so far"
              value={num(rows.reduce((a, w) => a + (w.alerts ?? 0), 0))} />
        <Stat label="Rooms"
              value={num(rows.reduce((a, w) => a + (w.rooms ?? 0), 0))} />
        {/* NOT ONE THING. `freshness !== "LIVE"` is three different
            states -- STALE (older than the window), PARTIAL (young, but a
            core field is missing) and NOT_MEASURED (never read) -- and the
            label called all three "stale readings" under a hint reading
            "older than ten minutes, or none yet", which describes two of
            them and misdescribes the third. §18 keeps these words apart
            precisely because they mean different work. */}
        <Stat label="Not current"
              value={num(rows.filter((w) => w.freshness !== "LIVE").length)}
              tone={rows.some((w) => w.freshness === "STALE") ? "warn" : undefined}
              hint={(() => {
                const n = (k: string) =>
                  rows.filter((w) => w.freshness === k).length;
                const parts = [
                  [n("STALE"), "older than ten minutes"],
                  [n("PARTIAL"), "current but missing a field"],
                  [n("NOT_MEASURED"), "never read"],
                ].filter(([c]) => (c as number) > 0)
                 .map(([c, w]) => `${c} ${w}`);
                return parts.length ? parts.join(" · ")
                                    : "every reading is current";
              })()} />
        {Object.entries(byChain).map(([c, n]) => (
          <Stat key={c} label={c} value={num(n)} />
        ))}
      </div>

      <Panel
        title="Active watches"
        note="Stop uses the same service function /unwatch calls. Stopping from here ends the watch in every room that holds it."
        live={{ state: live.state, updatedAt: live.updatedAt, error: live.error }}
      >
        <Body
          live={live}
          empty="No watch is running. Start one with /watch in Telegram, or from a token page here."
        >
          {(d) => (
            <div className="cards">
              {d.watches.map((w) => (
                <div
                  key={w.mint}
                  className={`wcard ${w.seconds_left < 600 ? "ending" : ""}`}
                >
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
                    <span className="small muted" title="The watch itself: it runs until the countdown ends, whatever the market data says.">
                      {span(w.started, w.until)} watch{w.watch_state === "ENDED" ? " · ended" : ""}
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
                      <b>{num(w.alerts)}</b>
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
                    {" · "}{num(w.rooms)} room{w.rooms === 1 ? "" : "s"}
                  </span>

                  <Missing signals={w.missing_signals} />

                  <div className="wcard-foot">
                    <button onClick={() => nav(`/admin/tokens/${w.chain}/${w.mint}`)}>
                      Open
                    </button>
                    <Action
                      label="Stop"
                      danger
                      path="/watches/stop"
                      body={{ mint: w.mint, scope: "all", confirm: true }}
                      confirm={`This ends the watch in ${w.rooms ?? "all"} room${
                        w.rooms === 1 ? "" : "s"
                      }, including rooms you are not in.`}
                      onDone={live.reload}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </Body>
      </Panel>

      <ActivityFeed limit={30} interval={8} title="What the watches are seeing" />
    </>
  );
}

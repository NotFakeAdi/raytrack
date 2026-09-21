// The watchboard: every watch that is running, as a card with a countdown.
//
// Cards rather than a table because the question here is not "compare forty
// rows" but "what is happening to this one" -- time left, alerts so far, and
// the two controls that act on it.

import { useNavigate } from "react-router-dom";
import ActivityFeed from "../components/ActivityFeed";
import { useLive } from "../lib/refresh";
import { MarketBadge, type MarketState } from "./Tokens";
import {
  Action,
  Body,
  Chain,
  Countdown,
  DataState,
  Freshly,
  Missing,
  Panel,
  Stat,
  ago,
  num,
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

function Move({ v }: { v: number | null | undefined }) {
  if (v == null) return <span className="muted">—</span>;
  return <span className={v >= 0 ? "ok" : "bad"}>{v > 0 ? "+" : ""}{v}%</span>;
}

function span(started: number | null, until: number): string {
  if (!started) return "—";
  const h = (until - started) / 3600;
  return h >= 48 ? `${Math.round(h / 24)}d` : `${Math.round(h)}h`;
}

export default function Live() {
  const nav = useNavigate();
  const live = useLive<{ watches: W[] }>("/watches", {
    interval: 10,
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
        <Stat label="Stale readings"
              value={num(rows.filter((w) => w.freshness !== "LIVE").length)}
              tone={rows.some((w) => w.freshness === "STALE") ? "warn" : undefined}
              hint="market data older than ten minutes, or none yet" />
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
                  <div className="wcard-top">
                    <span className="wcard-sym">{w.symbol ?? short(w.mint, 6, 4)}</span>
                    <Chain chain={w.chain} />
                    <span className="small muted" title="The watch itself: it runs until the countdown ends, whatever the market data says.">
                      watch {w.watch_state === "ENDED" ? "ended" : "active"}
                    </span>
                    <span className="small muted">· market</span>
                    <MarketBadge m={w.market_state} />
                    <span style={{ marginLeft: "auto" }}>
                      <Countdown until={w.until} />
                    </span>
                  </div>
                  <div className="addr mono small muted">{short(w.mint, 10, 8)}</div>

                  {/* §10. What a trader looks at, from STORED readings.
                      Every figure is dated, because a stored price without
                      its age is a stale number wearing a current label. */}
                  <div className="wcard-grid">
                    <div className="wcard-cell">
                      <b className="small">
                        {w.market?.mcap_usd != null
                          ? usd(w.market.mcap_usd)
                          : <DataState state="not_measured" />}
                      </b>
                      <span>mc now</span>
                    </div>
                    <div className="wcard-cell">
                      <b className="small">{usd(w.mcap_at_watch)}</b>
                      <span>mc at watch</span>
                    </div>
                    <div className="wcard-cell">
                      <b className={`small ${(w.mcap_change_pct ?? 0) >= 0 ? "ok" : "bad"}`}>
                        {w.mcap_change_pct == null
                          ? <DataState state="not_measured" />
                          : `${w.mcap_change_pct > 0 ? "+" : ""}${w.mcap_change_pct}%`}
                      </b>
                      <span>change</span>
                    </div>
                    <div className="wcard-cell">
                      <b className="small">
                        {w.market?.liquidity_usd != null
                          ? usd(w.market.liquidity_usd)
                          : <DataState state="not_measured" />}
                      </b>
                      <span>liquidity</span>
                    </div>
                    <div className="wcard-cell">
                      <b className="small">
                        {w.market?.price_usd != null
                          ? usd(w.market.price_usd)
                          : <DataState state="not_measured" />}
                      </b>
                      <span>price</span>
                    </div>
                    <div className="wcard-cell">
                      <b className="small"><Move v={w.change?.m5} /></b>
                      <span>5m</span>
                    </div>
                    <div className="wcard-cell">
                      <b className="small"><Move v={w.change?.h1} /></b>
                      <span>1h</span>
                    </div>
                    <div className="wcard-cell">
                      <b className="small"><Move v={w.change?.h24} /></b>
                      <span>24h</span>
                    </div>
                    <div className="wcard-cell">
                      <b>{num(w.alerts)}</b>
                      <span>alerts</span>
                    </div>
                    <div className="wcard-cell">
                      <b className="small">{span(w.started, w.until)}</b>
                      <span>duration</span>
                    </div>
                  </div>
                  {w.market && (
                    <span className="small muted" title="The bot's last reading. Opening this page does not fetch a new one.">
                      read {ago(w.market.ts)} ago · {num(w.rooms)} room{w.rooms === 1 ? "" : "s"}
                    </span>
                  )}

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

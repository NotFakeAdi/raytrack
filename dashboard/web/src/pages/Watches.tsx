import { useNavigate } from "react-router-dom";

import { useUrlState } from "../lib/urlstate";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Action, Body, Chain, Countdown, Freshly, Missing, Panel, Table, TokenLink,
  Tabs, ago, num, stamp, usd,
} from "../lib/ui";
import { HeadCount, PageHeader } from "../components/PageHeader";
import { AlertsCell, WatchKindTag, kindOf, type WatchKind } from "../components/WatchKind";

interface W {
  mint: string; symbol: string | null; chain: string; until: number;
  /** Null on an engine watch (it cannot alert): n/a, never 0. */
  seconds_left: number; alerts: number | null; rooms: number | null;
  chats: number[] | null; mcap_at_watch: number | null;
  missing_signals: string[];
  /** What it can do, the server's word (`watch_service`). */
  kind?: WatchKind; source?: string; note?: string; stoppable?: boolean;
}
interface Hist {
  chain: string; token: string; symbol: string | null; chat_id: number;
  started_ts: number; ends_ts: number | null; ended_ts: number | null;
  active: number;
  /** Whether the registry holds this room's seat NOW. `active` is what was
   *  written, and seats that expired before their end was recorded still
   *  say 1 there. Absent from an older server. */
  live?: boolean;
}

interface Sub {
  id: number; chat_id: number; chain: string; token: string;
  symbol: string | null; status: string; live: boolean; expires_in: number;
  intervals: string[]; events: string[]; checks: number; no_change: number;
  events_fired: number; provider_calls: number;
}

// Watching and tracking are different things, and this page has to say which
// is which. Watching is "tell me when a wallet trips a signal here"; tracking
// is "keep checking and tell me what happens after". A token can be watched
// with tracking off -- that is the normal, quiet, free state -- and the column
// exists so nobody has to guess which work the bot is actually doing.
export default function Watches() {
  const nav = useNavigate();
  // IN THE URL, not in component state. The Command Centre's "Tracking"
  // tile links here, and with the scope held in `useState` it always
  // opened on Active -- a tile whose number was about tracking, landing
  // on a list that was not. A tab nobody can link to is a tab the rest of
  // the app cannot send anyone to.
  const [scope, setScope] = useUrlState<"active" | "history" | "tracking">(
    "scope", "active", ["active", "history", "tracking"]);
  // EACH TAB POLLS WHAT IT RENDERS, and nothing else. Both of these ran
  // on all three tabs: the Tracking tab kept a fifteen-second watch list
  // nothing on screen showed, and the two watch-list tabs kept a
  // subscription poll for a table on the third. The rule the Command
  // Centre already follows -- a poll for a panel that is not on screen is
  // a clock running for nobody.
  // The active scope is the SAME path and the SAME clock the Watchboard
  // reads, so arriving here from there shows the list it already has
  // instead of asking for it again. History is watches that ended; it
  // cannot change faster than the slow tier.
  const live = useLive<{ watches: W[] & Hist[] }>(
    `/watches?scope=${scope === "tracking" ? "active" : scope}`, {
      skip: scope === "tracking",
      interval: scope === "active" ? REFRESH.live : REFRESH.slow,
      isEmpty: (d) => !(d as { watches: unknown[] }).watches?.length,
    });
  // RUNNING NOW READS IT TOO: its Tracking column is drawn from these rows.
  // Skipped there, `subs.data` was always null and every watch said
  // "off" -- a claim made from a read nobody took. History draws no
  // subscription, so it alone skips.
  const subs = useLive<{ tracking: Sub[] }>("/tracking", {
    skip: scope === "history",
    interval: 60,
    isEmpty: (d) => !(d as { tracking: unknown[] }).tracking?.length,
  });

  // The ONE live pill names the read the open tab shows: on Tracking it
  // reported the watch list, a read that tab skips.
  const shown = scope === "tracking" ? subs : live;
  const running = scope === "active" ? (live.data?.watches as W[] | undefined) : undefined;
  // The engine's watches send no buyer alert: counted apart from what is
  // running, never summed into it.
  const count = scope === "tracking" ? subs.data?.tracking?.length
    : running ? running.filter((w) => kindOf(w) !== "engine").length : undefined;
  const engineCount = running ? running.filter((w) => kindOf(w) === "engine").length : undefined;

  return (
    <>
      <PageHeader
        title="Watches"
        purpose="Every token watch: running now, tracking subscriptions, and every watch ever."
        note="Buttons here call the same service functions the Telegram commands do. Watching says when a wallet trips a signal on a token; tracking keeps checking it and reports what happens after."
        meta={<>
          <HeadCount n={count} label={scope === "tracking" ? "subscriptions" : "running"} />
          {!!engineCount && <HeadCount n={engineCount} label="engine · no buyer alerts" />}
          <Freshly state={shown.state} updatedAt={shown.updatedAt} error={shown.error}
                   cause={shown.cause} />
        </>}
      />

      <Tabs value={scope} onChange={setScope}
            options={[["active", "Running now"],
                      ["tracking", "Tracking subscriptions"],
                      ["history", "Every watch ever"]]} />

      {scope === "tracking" && (
        <Panel title="Tracking subscriptions"
               note="The only recurring provider spend in the bot. A subscription with no lookups reads only rows already written and costs nothing.">
          <Body live={subs} what="the tracking subscriptions"
                empty="Nobody is tracking anything. Nothing recurring is being spent."
                checked="every tracking subscription, in every room">
            {(d) => (
              <Table
                head={["Token", "Chain", "Chat", "State", "Ends in", "Every",
                       "Events", "Checks", "Told", "Quiet", "Lookups", ""]}
                rows={d.tracking.map((t) => [
                  <TokenLink chain={t.chain} token={t.token} symbol={t.symbol} />,
                  <Chain chain={t.chain} />,
                  <span className="mono small">{t.chat_id}</span>,
                  t.live ? <span className="ok">active</span>
                    : <span className="muted">{t.status}</span>,
                  t.live ? <Countdown until={Math.floor(Date.now() / 1000) + t.expires_in} />
                    : "—",
                  <span className="small">{t.intervals?.join(" · ") || "—"}</span>,
                  <span className="small">{t.events?.length ?? 0}</span>,
                  num(t.checks),
                  t.events_fired ? <b>{num(t.events_fired)}</b> : "0",
                  <span className="muted">{num(t.no_change)}</span>,
                  // Zero here is the good number, and the one the whole change
                  // was made for.
                  t.provider_calls ? num(t.provider_calls)
                    : <span className="ok">0</span>,
                  <span style={{ display: "flex", gap: 6 }}>
                    <button onClick={(e) => {
                      e.stopPropagation();
                      nav(`/admin/tokens/${t.chain}/${t.token}`);
                    }}>Open</button>
                    {t.live && (
                      <Action label="Pause" path={`/tracking/${t.id}/pause`}
                              body={{}} onDone={subs.reload} />
                    )}
                    <Action label="Stop" danger path={`/tracking/${t.id}/stop`}
                            body={{}} onDone={subs.reload}
                            confirm="This ends the subscription. The watch and its alerts are unaffected." />
                  </span>,
                ])}
              />
            )}
          </Body>
        </Panel>
      )}

      {scope !== "tracking" && (
      <Panel title={scope === "active" ? "Running now" : "Watch history"}>
        <Body live={live}
              what={scope === "active" ? "the running watches" : "the watch history"}
              empty={scope === "active"
                ? "No watch is running."
                : "No watch history stored yet."}
              checked={scope === "active"
                ? "every room's live watches"
                : "every watch the store has recorded, running or ended"}>
          {(d) =>
            scope === "active" ? (
              <Table
                head={["Token", "Chain", "Kind", "Rooms", "Alerts", "MC at watch",
                       "Ends in", "Tracking", "Cannot look for", ""]}
                rows={(d.watches as W[]).map((w) => {
                  const kind = kindOf(w);
                  return [
                  <TokenLink chain={w.chain} token={w.mint} symbol={w.symbol} />,
                  <Chain chain={w.chain} />,
                  // What it does, said: the engine's rows read as alerting
                  // watches with "0 alerts" (owner, 2026-10-21).
                  <WatchKindTag kind={kind} chain={w.chain} note={w.note} />,
                  kind === "engine" ? <span className="muted" title="An engine watch is sent to no room.">—</span>
                    : num(w.rooms),
                  <AlertsCell kind={kind} alerts={w.alerts} />,
                  usd(w.mcap_at_watch),
                  <Countdown until={w.until} />,
                  // Absent means off, and says so. A blank cell would read as
                  // "not applicable" where this has to read as "not happening".
                  // UNTIL THE READ ANSWERS, NEITHER: "off" before the
                  // subscriptions were read is a claim nobody checked.
                  subs.data == null
                    ? <span className="muted" title={subs.error ? "the tracking subscriptions could not be read" : "reading the tracking subscriptions"}>—</span>
                    : (subs.data.tracking ?? []).some(
                        (t) => t.live && t.token === w.mint && t.chain === w.chain)
                      ? <span className="ok">on</span>
                      : <span className="muted">off</span>,
                  <Missing signals={w.missing_signals} />,
                  <span style={{ display: "flex", gap: 6 }}>
                    <button onClick={(e) => {
                      e.stopPropagation();
                      nav(`/admin/tokens/${w.chain}/${w.mint}`);
                    }}>Open</button>
                    {/* No Stop where it cannot act: an engine row holds no
                        seat, and stopping it was "nothing is watching that". */}
                    {w.stoppable !== false && kind !== "engine" && (
                      <Action
                        label="Stop"
                        danger
                        path="/watches/stop"
                        body={{ mint: w.mint, scope: "all", confirm: true }}
                        confirm={`This ends the watch in ${w.rooms ?? "all"} room${w.rooms === 1 ? "" : "s"}, including rooms you are not in.`}
                        onDone={live.reload}
                      />
                    )}
                  </span>,
                  ];
                })}
              />
            ) : (
              <Table
                head={["Token", "Chain", "Chat", "Started", "Ended", "State"]}
                rows={(d.watches as Hist[]).map((h) => [
                  <TokenLink chain={h.chain} token={h.token} symbol={h.symbol} />,
                  <Chain chain={h.chain} />,
                  <span className="mono small">{h.chat_id}</span>,
                  stamp(h.started_ts),
                  h.ended_ts ? stamp(h.ended_ts)
                    : <span className="muted">{h.ends_ts ? `due ${ago(h.ends_ts)}` : "—"}</span>,
                  // `active=1` with no live seat is a watch that ended
                  // before its end was recorded: ended, said so.
                  !h.active ? <span className="muted">ended</span>
                    : h.live === false
                      ? <span className="muted" title="Its time ran out before this bot recorded watch ends; the room's seat is gone.">ended · end not recorded</span>
                      : <span className="ok">active</span>,
                ])}
              />
            )
          }
        </Body>
      </Panel>
      )}
    </>
  );
}

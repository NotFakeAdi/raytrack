import { useNavigate } from "react-router-dom";

import { useUrlState } from "../lib/urlstate";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Action, Body, Chain, Countdown, Freshly, Missing, Panel, Table, TokenLink,
  Tabs, ago, num, stamp, usd,
} from "../lib/ui";
import { HeadCount, PageHeader } from "../components/PageHeader";

interface W {
  mint: string; symbol: string | null; chain: string; until: number;
  seconds_left: number; alerts: number; rooms: number | null;
  chats: number[] | null; mcap_at_watch: number | null;
  missing_signals: string[];
}
interface Hist {
  chain: string; token: string; symbol: string | null; chat_id: number;
  started_ts: number; ends_ts: number | null; ended_ts: number | null;
  active: number;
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
  const subs = useLive<{ tracking: Sub[] }>("/tracking", {
    skip: scope !== "tracking",
    interval: 60,
    isEmpty: (d) => !(d as { tracking: unknown[] }).tracking?.length,
  });

  // The ONE live pill names the read the open tab shows: on Tracking it
  // reported the watch list, a read that tab skips.
  const shown = scope === "tracking" ? subs : live;
  const count = scope === "tracking" ? subs.data?.tracking?.length
    : scope === "active" ? live.data?.watches?.length : undefined;

  return (
    <>
      <PageHeader
        title="Watches"
        purpose="Every token watch: running now, tracking subscriptions, and every watch ever."
        note="Buttons here call the same service functions the Telegram commands do. Watching says when a wallet trips a signal on a token; tracking keeps checking it and reports what happens after."
        meta={<>
          <HeadCount n={count} label={scope === "tracking" ? "subscriptions" : "running"} />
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
                head={["Token", "Chain", "Rooms", "Alerts", "MC at watch",
                       "Ends in", "Tracking", "Cannot look for", ""]}
                rows={(d.watches as W[]).map((w) => [
                  <TokenLink chain={w.chain} token={w.mint} symbol={w.symbol} />,
                  <Chain chain={w.chain} />,
                  num(w.rooms),
                  w.alerts ? <b>{num(w.alerts)}</b> : "0",
                  usd(w.mcap_at_watch),
                  <Countdown until={w.until} />,
                  // Absent means off, and says so. A blank cell would read as
                  // "not applicable" where this has to read as "not happening".
                  (subs.data?.tracking ?? []).some(
                    (t) => t.live && t.token === w.mint && t.chain === w.chain)
                    ? <span className="ok">on</span>
                    : <span className="muted">off</span>,
                  <Missing signals={w.missing_signals} />,
                  <span style={{ display: "flex", gap: 6 }}>
                    <button onClick={(e) => {
                      e.stopPropagation();
                      nav(`/admin/tokens/${w.chain}/${w.mint}`);
                    }}>Open</button>
                    <Action
                      label="Stop"
                      danger
                      path="/watches/stop"
                      body={{ mint: w.mint, scope: "all", confirm: true }}
                      confirm={`This ends the watch in ${w.rooms ?? "all"} room${w.rooms === 1 ? "" : "s"}, including rooms you are not in.`}
                      onDone={live.reload}
                    />
                  </span>,
                ])}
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
                  h.active ? <span className="ok">active</span>
                    : <span className="muted">ended</span>,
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

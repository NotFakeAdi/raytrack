import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useLive } from "../lib/refresh";
import {
  Action, Body, Chain, Countdown, Freshly, Missing, Panel, Table, TokenLink,
  Tabs, ago, num, stamp, usd,
} from "../lib/ui";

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

export default function Watches() {
  const nav = useNavigate();
  const [scope, setScope] = useState<"active" | "history">("active");
  const live = useLive<{ watches: W[] & Hist[] }>(`/watches?scope=${scope}`, {
    interval: scope === "active" ? 15 : 120,
    isEmpty: (d) => !(d as { watches: unknown[] }).watches?.length,
  });

  return (
    <>
      <div className="page-head">
        <h1>Watches</h1>
        <span className="sub">
          buttons here call the same service functions the Telegram commands do
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Tabs value={scope} onChange={setScope}
            options={[["active", "Running now"], ["history", "Every watch ever"]]} />

      <Panel title={scope === "active" ? "Running now" : "Watch history"}>
        <Body live={live}
              empty={scope === "active"
                ? "No watch is running."
                : "No watch history stored yet."}>
          {(d) =>
            scope === "active" ? (
              <Table
                head={["Token", "Chain", "Rooms", "Alerts", "MC at watch",
                       "Ends in", "Cannot look for", ""]}
                rows={(d.watches as W[]).map((w) => [
                  <TokenLink chain={w.chain} token={w.mint} symbol={w.symbol} />,
                  <Chain chain={w.chain} />,
                  num(w.rooms),
                  w.alerts ? <b>{num(w.alerts)}</b> : "0",
                  usd(w.mcap_at_watch),
                  <Countdown until={w.until} />,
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
    </>
  );
}

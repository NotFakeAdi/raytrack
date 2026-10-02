import { useParams } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Body, Chain, Freshly, Panel, Stat, Table, TokenLink, ago, num, stamp,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

interface D {
  ok: boolean; reason?: string;
  user: { telegram_id: number; username: string | null; first_seen: number;
          last_seen: number; command_count: number };
  frequency: { command: string; n: number; failures: number;
               avg_ms: number | null }[];
  recent: { command: string; chain: string | null; entity: string | null;
            ok: number; error: string | null; ts: number }[];
  scans: { chain: string; token: string; holders_read: number | null;
           ok: number; ts: number }[];
  watches: { chain: string; token: string; symbol: string | null;
             started_ts: number; active: number }[];
  activity: { kind: string; detail: string | null; ts: number }[];
  // The real counts over the window. `scans` and `watches` above are
  // capped at 40, so their lengths are a page size, not a measurement.
  scans_total: number;
  watches_total: number;
  chats: number;
  alerts_in_their_chats: number;
}

export default function UserDetail() {
  const { id } = useParams();
  // `skip` because :id can be absent. Without it this asked for
  // `/users/undefined?days=90` on every such render -- a request that
  // could only ever 404, made on the operator's behalf, every poll.
  const live = useLive<D>(`/users/${id}?days=90`,
                          { interval: REFRESH.slow, skip: !id });

  return (
    <Body live={live}>
      {(d) => {
        if (!d.ok) return <p className="error">{d.reason ?? "No such user."}</p>;
        return (
          <>
            <div className="detail-head">
              <div>
                <h1>{d.user.username ? `@${d.user.username}` : d.user.telegram_id}</h1>
                <div className="addr">
                  <span className="mono">{d.user.telegram_id}</span>
                  <span className="muted">first seen {stamp(d.user.first_seen)}</span>
                </div>
              </div>
              <span className="spacer" />
              <Freshly state={live.state} updatedAt={live.updatedAt}
                       error={live.error} />
            </div>

            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Commands" value={num(d.user.command_count)} big />
              <Stat label="Scans" value={num(d.scans_total)} />
              <Stat label="Watches started" value={num(d.watches_total)} />
              <Stat label="Chats used" value={num(d.chats)} />
              <Stat label="Alerts in those chats"
                    value={num(d.alerts_in_their_chats)}
                    hint="sent to rooms this user has typed in — not proof they read them" />
              <Stat label="Last seen" value={`${ago(d.user.last_seen)} ago`} />
            </div>

            <div className="grid two">
              <Panel title="Most used commands">
                <Table
                  dense
                  head={["Command", "Runs", "Failures", "Avg ms"]}
                  rows={(d.frequency ?? []).map((c) => [
                    `/${c.command}`, num(c.n),
                    c.failures ? <span className="bad">{num(c.failures)}</span> : "0",
                    num(c.avg_ms),
                  ])}
                  empty="No commands in this window."
                />
              </Panel>
              <Panel title="Their scans">
                <Table
                  dense
                  head={["When", "Token", "Chain", "Holders", "Result"]}
                  rows={(d.scans ?? []).map((s) => [
                    `${ago(s.ts)} ago`,
                    <TokenLink chain={s.chain} token={s.token} symbol={(s as { symbol?: string | null }).symbol} />,
                    <Chain chain={s.chain} />,
                    num(s.holders_read),
                    s.ok ? <span className="ok">ok</span>
                      : <span className="bad">failed</span>,
                  ])}
                  empty="No scans."
                />
              </Panel>
            </div>

            {/* TWO LEDGERS, BOTH SHOWN, AND NAMED APART. This panel was
                called "Activity timeline" and rendered `recent` -- the
                COMMAND log -- while `activity`, the `user_activity`
                rows the route reads and this file already declares, was
                fetched on every poll and thrown away. They are
                different records: one is what they typed, the other is
                what the system noticed them doing. Merging them into
                one list would invent an ordering between two tables
                with different meanings, so they are two panels. */}
            <Panel title="Commands they ran">
              <ul className="timeline">
                {(d.recent ?? []).slice(0, 50).map((r, i) => (
                  <li key={i}>
                    <span className="t-when">{stamp(r.ts)}</span>
                    <span>/{r.command}</span>
                    <span className="muted mono small">{r.entity ?? ""}</span>
                    {!r.ok && <span className="bad">{r.error ?? "failed"}</span>}
                  </li>
                ))}
                {!(d.recent ?? []).length && (
                  <li className="empty">Nothing recorded.</li>
                )}
              </ul>
            </Panel>

            <Panel title="Activity timeline"
                   note="What the system recorded them doing, which is not the same list as the commands above">
              <ul className="timeline">
                {(d.activity ?? []).slice(0, 60).map((r, i) => (
                  <li key={i}>
                    <span className="t-when">{stamp(r.ts)}</span>
                    <span>{words(r.kind)}</span>
                    <span className="muted small">{r.detail ?? ""}</span>
                  </li>
                ))}
                {!(d.activity ?? []).length && (
                  <li className="empty">
                    Nothing recorded in <code>user_activity</code> for this
                    person — which is different from them having done
                    nothing: the commands above are their own record.
                  </li>
                )}
              </ul>
            </Panel>
          </>
        );
      }}
    </Body>
  );
}

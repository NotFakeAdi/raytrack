import { useNavigate } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import { Body, Freshly, Panel, Table, ago, num, short } from "../lib/ui";

interface U { telegram_id: number; username: string | null; first_seen: number;
              last_seen: number; command_count: number }
interface C { command: string; n: number; failures: number; avg_ms: number | null }
interface R { command: string; telegram_id: number | null; chain: string | null;
              entity: string | null; ok: number; ts: number }

export default function Users() {
  const nav = useNavigate();
  const live = useLive<{ users: U[]; frequency: C[]; recent: R[] }>(
    "/users?days=30", { interval: REFRESH.slow,
      isEmpty: (d) => !(d as { users: U[] }).users?.length });

  return (
    <>
      <div className="page-head">
        <h1>Users</h1>
        <span className="sub">
          telegram id and username only — no message contents are stored
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live} empty="Nobody has used the bot in this window.">
        {(d) => (
          <>
            <Panel title="Active in the last 30 days"
                   note="Click a row for one person's activity.">
              <Table
                head={["Telegram id", "Username", "Commands", "First seen", "Last seen"]}
                onRow={(i) => nav(`/admin/users/${d.users[i].telegram_id}`)}
                rows={(d.users ?? []).map((u) => [
                  <span className="mono">{u.telegram_id}</span>,
                  u.username ? `@${u.username}` : "—",
                  num(u.command_count),
                  `${ago(u.first_seen)} ago`,
                  `${ago(u.last_seen)} ago`,
                ])}
              />
            </Panel>

            <div className="grid two">
              <Panel title="Command frequency">
                <Table
                  dense
                  head={["Command", "Runs", "Failures", "Avg ms"]}
                  rows={(d.frequency ?? []).map((c) => [
                    `/${c.command}`, num(c.n),
                    c.failures ? <span className="bad">{num(c.failures)}</span> : "0",
                    num(c.avg_ms),
                  ])}
                />
              </Panel>
              <Panel title="Recent activity">
                <Table
                  dense
                  head={["When", "User", "Command", "Target", "OK"]}
                  rows={(d.recent ?? []).slice(0, 40).map((r) => [
                    `${ago(r.ts)} ago`,
                    <span className="mono">{r.telegram_id ?? "—"}</span>,
                    `/${r.command}`,
                    r.entity ? <span className="mono small">{short(r.entity, 10, 4)}</span> : "—",
                    r.ok ? <span className="ok">yes</span> : <span className="bad">no</span>,
                  ])}
                />
              </Panel>
            </div>
          </>
        )}
      </Body>
    </>
  );
}

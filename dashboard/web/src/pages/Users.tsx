import { Loading, Panel, Table, ago, num, useApi } from "../lib/ui";

interface U { telegram_id: number; username: string | null; first_seen: number; last_seen: number; command_count: number }
interface C { command: string; n: number; failures: number; avg_ms: number | null }
interface R { command: string; telegram_id: number | null; chain: string | null; entity: string | null; ok: number; ts: number }

export default function Users() {
  const { data, error, loading } = useApi<{ users: U[]; frequency: C[]; recent: R[] }>("/users?days=30");
  if (loading || error || !data) return <Loading error={error} />;
  return (
    <>
      <h1>Users</h1>
      <Panel title="Active in the last 30 days" note="Telegram id and username only — no message contents are stored.">
        <Table
          head={["Telegram id", "Username", "Commands", "First seen", "Last seen"]}
          rows={(data.users ?? []).map((u) => [
            <span className="mono">{u.telegram_id}</span>,
            u.username ? `@${u.username}` : "—",
            num(u.command_count),
            `${ago(u.first_seen)} ago`,
            `${ago(u.last_seen)} ago`,
          ])}
        />
      </Panel>
      <Panel title="Command frequency">
        <Table
          head={["Command", "Runs", "Failures", "Avg ms"]}
          rows={(data.frequency ?? []).map((c) => [
            `/${c.command}`,
            num(c.n),
            c.failures ? <span className="warn">{num(c.failures)}</span> : "0",
            num(c.avg_ms),
          ])}
        />
      </Panel>
      <Panel title="Recent activity">
        <Table
          head={["When", "User", "Command", "Target", "OK"]}
          rows={(data.recent ?? []).slice(0, 40).map((r) => [
            `${ago(r.ts)} ago`,
            <span className="mono">{r.telegram_id ?? "—"}</span>,
            `/${r.command}`,
            r.entity ? <span className="mono small">{r.entity.slice(0, 12)}…</span> : "—",
            r.ok ? "yes" : <span className="warn">no</span>,
          ])}
        />
      </Panel>
    </>
  );
}

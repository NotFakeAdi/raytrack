// Wallets under ongoing watch, and the ones that used to be.
//
// §23: removing a watcher sets a status, it does not delete a row. So this
// page has a status filter that includes `removed` and `expired` — "we watched
// this and stopped" is an answer worth keeping, and hiding it would leave the
// page telling the same story a DELETE would have.

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Column, DataTable } from "../components/DataTable";
import { WatcherControl } from "../components/WalletActions";
import Lifecycle from "../components/Lifecycle";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, Stat, WalletLink, ago, num, stamp,
} from "../lib/ui";

interface Watcher {
  chain: string;
  wallet: string;
  status: string;
  added_at: number;
  added_by: string | null;
  reason: string | null;
  chat_id: number | null;
  last_checked_ts: number | null;
  next_check_ts: number | null;
  enabled: number;
  config: unknown;
}

interface Health {
  active?: number;
  paused?: number;
  removed?: number;
  expired?: number;
  overdue_1h: number;
  provider_calls: number;
  note: string;
}

const STATES = ["active", "paused", "expired", "removed"];

export default function Watchers() {
  const [status, setStatus] = useState("active");
  const nav = useNavigate();
  const live = useLive<{ rows: Watcher[] }>(
    `/intel/watchers?status=${status}`,
    { interval: 60, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  const health = useLive<Health>("/intel/tracking/health", { interval: REFRESH.slow });

  const cfg = (w: Watcher) =>
    (typeof w.config === "string"
      ? (() => {
          try {
            return JSON.parse(w.config);
          } catch {
            return {};
          }
        })()
      : (w.config as Record<string, unknown>)) ?? {};

  const columns: Column<Watcher>[] = [
    {
      key: "wallet",
      label: "Wallet",
      cell: (w) => (
        <span>
          <WalletLink chain={w.chain} address={w.wallet} /> <Chain chain={w.chain} />
        </span>
      ),
      sort: (w) => w.wallet,
    },
    {
      key: "status",
      label: "State",
      cell: (w) => (
        <Badge tone={w.status === "active" ? "ok" : w.status === "paused" ? "warn" : "muted"}>
          {w.status}
        </Badge>
      ),
      sort: (w) => w.status,
    },
    {
      key: "events",
      label: "Watching for",
      cell: (w) => {
        const c = cfg(w);
        const events = (c.events as string[]) ?? [];
        return events.length ? (
          <span className="small">{events.join(", ")}</span>
        ) : (
          <span className="muted">not configured — promoted, not tracked</span>
        );
      },
    },
    {
      key: "cadence",
      label: "Cadence",
      cell: (w) => {
        const c = cfg(w);
        const iv = (c.intervals as string[]) ?? [];
        return iv.length ? iv.join(", ") : <span className="muted">—</span>;
      },
    },
    {
      key: "checks",
      label: "Checks",
      align: "right",
      cell: (w) => {
        const c = cfg(w);
        return (
          <span title="checks · events fired · quiet">
            {num((c.checks as number) ?? 0)}
            <em className="muted small">
              {" "}
              / {num((c.events_fired as number) ?? 0)} fired
            </em>
          </span>
        );
      },
      sort: (w) => (cfg(w).checks as number) ?? 0,
    },
    {
      key: "chat_id",
      label: "Room",
      cell: (w) =>
        w.chat_id ?? <span className="muted">none — checked, not sent</span>,
    },
    {
      key: "last_checked_ts",
      label: "Last check",
      align: "right",
      cell: (w) => (w.last_checked_ts ? `${ago(w.last_checked_ts)} ago` : "never"),
      sort: (w) => w.last_checked_ts,
    },
    {
      key: "added_at",
      label: "Since",
      align: "right",
      cell: (w) => (
        <span title={`${w.added_by ?? "unknown"} — ${w.reason ?? "no reason given"}`}>
          {stamp(w.added_at)}
        </span>
      ),
      sort: (w) => w.added_at,
    },
    {
      key: "actions",
      label: "",
      cell: (w) => (
        <WatcherControl
          chain={w.chain}
          address={w.wallet}
          status={w.status}
          onDone={live.reload}
        />
      ),
    },
  ];

  return (
    <>
      <div className="page-head">
        <h1>Watchers</h1>
        <span className="sub">
          approved monitoring — a wallet is here because a person put it here
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="Active" value={num(health.data?.active ?? 0)} big />
        <Stat label="Paused" value={num(health.data?.paused ?? 0)} />
        <Stat label="Stopped" value={num((health.data?.removed ?? 0) + (health.data?.expired ?? 0))}
              hint="rows kept — removing never deletes history" />
        <Stat label="Overdue > 1h" value={num(health.data?.overdue_1h ?? 0)}
              tone={(health.data?.overdue_1h ?? 0) > 0 ? "warn" : "ok"}
              hint="checks the worker has not got to" />
        <Stat label="Provider calls" value="0"
              tone="ok" hint="wallet checks read stored rows only" />
      </div>

      <Lifecycle here="WATCHER" />

      <div className="filters">
        <label>Show</label>
        {STATES.map((s) => (
          <button key={s} className={status === s ? "active" : ""} onClick={() => setStatus(s)}>
            {s}
          </button>
        ))}
        <span className="note">{health.data?.note}</span>
      </div>

      <Panel title={`Watchers · ${status}`}>
        <Body
          live={live}
          empty={
            status === "active"
              ? "Nothing is being watched. Promote a wallet from its dossier or from the candidate queue."
              : `No watcher is ${status}.`
          }
        >
          {(d) => (
            <DataTable
              rows={d.rows}
              columns={columns}
              dense
              rowKey={(w) => `${w.chain}:${w.wallet}`}
              onRow={(w) => nav(`/admin/wallets/${w.chain}/${w.wallet}`)}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

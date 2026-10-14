// Wallets under ongoing watch, and the ones that used to be.
//
// §23: removing a watcher sets a status, it does not delete a row. So this
// page has a status filter that includes `removed` and `expired` — "we watched
// this and stopped" is an answer worth keeping, and hiding it would leave the
// page telling the same story a DELETE would have.

import { Link } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import { useUrlState } from "../lib/urlstate";
import { Column, DataTable } from "../components/DataTable";
import { ExportMenu, WatcherControl } from "../components/WalletActions";
import { download } from "../lib/api";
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
  // Tab and chain in the URL: Back from a wallet reopens the same list.
  const [status, setStatus] = useUrlState<string>("status", "active", STATES);
  const [chain] = useUrlState<string>("chain", "");
  const [, peek] = usePeek();
  const live = useLive<{ rows: Watcher[] }>(
    `/intel/watchers?status=${status}${chain ? `&chain=${chain}` : ""}`,
    // No isEmpty: an empty list is rendered by the page itself, which says
    // why it is empty and what to do -- Body's generic line would replace it.
    { interval: 60 },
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
      sticky: true,
      cell: (w) => (
        <span>
          <WalletLink chain={w.chain} address={w.wallet} from="watchers" /> <Chain chain={w.chain} />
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
      key: "next_check_ts",
      label: "Next check",
      align: "right",
      cell: (w) =>
        w.status !== "active" ? <span className="muted">—</span>
          : w.next_check_ts
            ? (w.next_check_ts * 1000 < Date.now()
                ? <span className="warn">overdue {ago(w.next_check_ts)}</span>
                : `in ${ago(2 * Math.floor(Date.now() / 1000) - w.next_check_ts)}`)
            : <span className="muted">not scheduled</span>,
      sort: (w) => w.next_check_ts,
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
          Approved monitoring — a wallet is here because a person put it here.
        </span>
        <span className="spacer" />
        {/* §11: this tab had no export. Takes the status and
            chain on screen, so the file is the list being
            looked at. */}
        <ExportMenu label="Export" run={(fmt) => download(
          `/intel/watchers/export?fmt=${fmt}&status=${status}`
          + (chain ? `&chain=${chain}` : ""))} />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="stats" style={{ marginBottom: 12 }}>
        {/* Unknown until the health read arrives: a dash, never a 0 that
            reads as "nothing is being watched". */}
        <Stat label="Active" value={num(health.data ? (health.data.active ?? 0) : null)} big />
        <Stat label="Paused" value={num(health.data ? (health.data.paused ?? 0) : null)} />
        <Stat label="Expired" value={num(health.data ? (health.data.expired ?? 0) : null)} />
        <Stat label="Removed" value={num(health.data ? (health.data.removed ?? 0) : null)}
              hint="rows kept — removing never deletes history" />
        <Stat label="Overdue > 1h" value={num(health.data?.overdue_1h ?? null)}
              tone={(health.data?.overdue_1h ?? 0) > 0 ? "warn" : undefined}
              hint="checks the worker has not got to" />
        {/* From the tracking health rather than printed here. Wallet checks
            read stored rows only, so the service reports 0 by construction --
            said by the backend that knows it, not assumed by the page. */}
        <Stat label="Provider calls" value={num(health.data?.provider_calls ?? null)}
              hint="wallet checks read stored rows only" />
      </div>

      <Lifecycle here="WATCHER" />

      <div className="filters">
        <div className="tabs" role="tablist" aria-label="Watcher state">
          {STATES.map((s) => (
            <button key={s} className={status === s ? "active" : ""} onClick={() => setStatus(s)}>
              {s.toUpperCase()}
            </button>
          ))}
        </div>
        {/* No `feature`: the capability map has no "watcher checks" cell,
            and a guessed one would hide a chain unverified. Every chain, as
            before (hidden page). */}
        <ChainTabs />
        <span className="note">{health.data?.note}</span>
      </div>

      <Panel title={`Watchers · ${status}`}>
        <Body live={live}>
          {(d) => !d.rows.length ? (
            status === "active" ? (
              <div className="empty-explained">
                <span className="empty-title">0 active approved watchers{chain ? ` on ${chain}` : ""}</span>
                <p><b>Nothing is broken.</b> No wallets have been approved for active watcher monitoring.</p>
                <p className="muted">
                  A watcher is a wallet a person approved for recurring checks. Being
                  observed by the scanner, or tracked by the bot's webhook, does not
                  make a wallet a watcher — those are separate lists.
                </p>
                <div className="page-actions">
                  <Link className="button-link primary" to="/admin/candidates">View candidates</Link>
                  <Link className="button-link" to="/admin/candidates?tab=tracked">View tracked</Link>
                  <Link className="button-link" to="/admin/wallets?status=REVIEWED"
                        title="Approved wallets — Add under Monitor on a wallet makes it a watcher">
                    Add watcher
                  </Link>
                </div>
              </div>
            ) : (
              <p className="empty">No watcher is {status}{chain ? ` on ${chain}` : ""}. Nothing was deleted to make this empty — stopping a watcher only changes its state.</p>
            )
          ) : (
            <DataTable
              rows={d.rows}
              columns={columns}
              dense
              tableId="watchers"
              rowKey={(w) => `${w.chain}:${w.wallet}`}
              onRow={(w) => peek("wallet", w.chain, w.wallet)}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

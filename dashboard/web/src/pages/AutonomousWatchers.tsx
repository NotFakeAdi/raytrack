// What the engine watches on its own account.
//
// These are NOT the approved wallet watchers on /admin/watchers, and the two
// lists must never be read as one: that page is "a person put this wallet
// here", this one is "the machine decided to look at this". They are separate
// tables for exactly that reason, and mixing them would let the engine appear
// to have subscribed somebody to something.
//
// A watcher is a cursor over a source, so the columns that matter are the
// operational ones -- when it last answered, when it is next due, what it has
// filed, and what it last failed with. DEGRADED is a state of its own: still
// answering, one source failing. Showing that as ACTIVE hides a hole in the
// data, and showing it as ERROR sends someone to restart a thing that works.

import { Link } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { Segmented } from "../components/Segmented";
import { Column, DataTable } from "../components/DataTable";
import { useLive } from "../lib/refresh";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import {
  Body, Chain, Freshly, Metric, Panel, Stat, ago, num, stamp,
} from "../lib/ui";
import {
  API, AUTO, NextCheck, Rows, Subject, WATCHER_KINDS, WATCHER_STATES,
  WatcherState, options, words, type Counts, type Page, type WatcherRow,
} from "./AutonomousCommon";

const FILTER_KEYS = ["status", "kind", "chain"] as const;
const PAGE = 100;

interface Doc extends Page<WatcherRow> {
  /** By status, over the same filters MINUS status — so a chip can be
   *  clicked back out of. */
  counts: Counts | null;
  kinds: string[];
  statuses: string[];
}

export default function AutonomousWatchers() {
  // Each filter is its own `useUrlState`, which drops `offset` for us. Two
  // writes in one tick both start from the stale URL, so the reset must come
  // from the key itself and never from a second setter.
  const [status, setStatus] = useUrlState<string>("status", "");
  const [kind, setKind] = useUrlState<string>("kind", "");
  const [chain] = useUrlState<string>("chain", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (status) q.set("status", status);
  if (kind) q.set("kind", kind);
  if (chain) q.set("chain", chain);
  if (offset) q.set("offset", String(offset));

  // No `isEmpty`: an empty list is explained by this page, and Body's generic
  // line would replace the explanation with "Nothing recorded yet."
  const live = useLive<Doc>(`${API}/watchers?${q}`, { interval: 60 });
  const d = live.data;

  const columns: Column<WatcherRow>[] = [
    {
      key: "name",
      label: "Watcher",
      cell: (w) => (
        <span title={w.watcher_id}>
          <b>{w.name}</b>
          <em className="muted small"> {words(w.kind)}</em>
        </span>
      ),
      sort: (w) => w.name,
    },
    {
      key: "scope",
      label: "Scope",
      hint: "ALL is chain-wide; anything else names the one subject it follows.",
      cell: (w) =>
        w.scope_type === "ALL" || !w.scope_id ? (
          <span className="muted">{words(w.scope_type, "all")}</span>
        ) : (
          <Subject kind={w.scope_type} id={w.scope_id} chain={w.chain} />
        ),
      sort: (w) => w.scope_type,
    },
    {
      key: "chain",
      label: "Chain",
      cell: (w) =>
        w.chain ? <Chain chain={w.chain} /> : <span className="muted">every chain</span>,
      sort: (w) => w.chain,
    },
    {
      key: "source",
      label: "Source",
      hint: "Where this watcher reads from. A watcher with no source reads nothing.",
      cell: (w) => (
        <span className="small">
          {w.source ?? <span className="muted">not set</span>}
          {w.venue ? <em className="muted"> · {w.venue}</em> : null}
        </span>
      ),
      sort: (w) => w.source,
    },
    {
      key: "event_types",
      label: "Looking for",
      cell: (w) =>
        w.event_types?.length ? (
          <span className="small" title={w.event_types.join(", ")}>
            {w.event_types.slice(0, 3).map((t) => words(t)).join(", ")}
            {w.event_types.length > 3 ? ` +${w.event_types.length - 3}` : ""}
          </span>
        ) : (
          // A watcher that files nothing is a watcher that cannot fire, which
          // is worth saying rather than leaving as an empty cell.
          <span className="muted">no event types — this files nothing</span>
        ),
    },
    {
      key: "status",
      label: "State",
      cell: (w) => <WatcherState status={w.status} />,
      sort: (w) => w.status,
    },
    {
      key: "events_seen",
      label: "Filed",
      align: "right",
      hint: "Events this watcher has filed since it was created.",
      cell: (w) => <Metric value={w.events_seen} missing="not_measured" />,
      sort: (w) => w.events_seen,
    },
    {
      key: "priority",
      label: "Priority",
      align: "right",
      cell: (w) => <Metric value={w.priority} />,
      sort: (w) => w.priority,
    },
    {
      key: "cooldown_s",
      label: "Cooldown",
      align: "right",
      hint: "The minimum gap between two reads of this source.",
      cell: (w) =>
        w.cooldown_s == null ? <Metric value={null} />
          : w.cooldown_s === 0 ? <span className="muted">none</span>
            : <span>{num(w.cooldown_s)}s</span>,
      sort: (w) => w.cooldown_s,
    },
    {
      key: "last_seen_at",
      label: "Last answered",
      align: "right",
      cell: (w) =>
        w.last_seen_at ? (
          <span title={stamp(w.last_seen_at)}>{ago(w.last_seen_at)} ago</span>
        ) : (
          <span className="muted">never</span>
        ),
      sort: (w) => w.last_seen_at,
    },
    {
      key: "next_check",
      label: "Next check",
      align: "right",
      // Only a watcher that is meant to run can be overdue; a DISABLED one
      // with a stale next_check is not a fault to chase.
      cell: (w) => (
        <NextCheck
          at={w.next_check}
          status={w.status === "ACTIVE" || w.status === "DEGRADED"
            ? "QUEUED" : "COMPLETED"}
        />
      ),
      sort: (w) => w.next_check,
    },
    {
      key: "last_error",
      label: "Last error",
      cell: (w) =>
        w.last_error ? (
          <span className="bad small" title={w.last_error}>
            {w.last_error.slice(0, 48)}
          </span>
        ) : (
          <span className="muted">—</span>
        ),
    },
  ];

  return (
    <>
      <div className="page-head">
        <h1>Engine Watchers</h1>
        <span className="sub">
          What the machine looks at of its own accord. Wallets a person
          approved live on <Link to="/admin/watchers">Watchers</Link> — a
          different list, kept apart on purpose.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      {/* No engine-off banner here. The list routes do not report the switch;
          the envelope's own `why` says it in the empty state, in the
          server's words, which is one sentence rather than two that drift. */}
      <div className="stats" style={{ marginBottom: 12 }}>
        {(d?.statuses?.length ? d.statuses : WATCHER_STATES).map((s) => (
          <Stat
            key={s}
            label={words(s)}
            // The counts map is null when the group-by failed: a dash, never a
            // zero that reads as "none are in this state".
            value={<Metric value={d ? (d.counts ? (d.counts[s] ?? 0) : null) : null} />}
            tone={s === "ERROR" && (d?.counts?.ERROR ?? 0) > 0 ? "bad"
              : s === "DEGRADED" && (d?.counts?.DEGRADED ?? 0) > 0 ? "warn"
                : undefined}
            hint={s === "DEGRADED" ? "answering, one source failing"
              : s === "EXPIRED" ? "kept, not deleted" : undefined}
            to={`${AUTO}/watchers?status=${s}${chain ? `&chain=${chain}` : ""}`}
          />
        ))}
      </div>

      <div className="filters">
        <Segmented label="State" value={status} onChange={setStatus}
                   options={options(d?.statuses, WATCHER_STATES)} />
        <Segmented label="Kind" value={kind} onChange={setKind}
                   options={options(d?.kinds, WATCHER_KINDS)} />
        <ChainTabs />
        <span className="spacer" />
        <ClearFilters keys={FILTER_KEYS} />
        <Pager offset={offset} limit={PAGE} total={d?.total} onOffset={setOffset} />
      </div>

      <Panel title="Watchers" note={d?.why ?? undefined}>
        <Body live={live} rows={8}>
          {(doc) => (
            <Rows
              doc={doc}
              empty={
                <div className="empty-explained">
                  <span className="empty-title">
                    No watcher matches{status ? ` ${words(status)}` : ""}
                    {kind ? ` ${words(kind)}` : ""}{chain ? ` on ${chain}` : ""}.
                  </span>
                  <p>
                    <b>Nothing is broken.</b> A watcher is a cursor the engine
                    keeps over one source. With none defined, the engine has
                    nothing to read and will file no events — an empty event
                    list follows from this and is not a second fault.
                  </p>
                  <p className="muted">
                    {doc.why ?? "Watchers are created by the engine itself."}{" "}
                    There is deliberately no create button here: a watcher an
                    operator invented is a watcher nothing maintains.
                  </p>
                  <div className="page-actions">
                    <Link className="button-link primary" to={`${AUTO}/health`}>
                      Engine health
                    </Link>
                    <Link className="button-link" to={AUTO}>
                      Control room
                    </Link>
                  </div>
                </div>
              }
            >
              {(rows) => (
                <DataTable rows={rows} columns={columns} dense
                           rowKey={(w) => w.watcher_id} />
              )}
            </Rows>
          )}
        </Body>
      </Panel>

      <p className="col-note">
        Stopping a watcher sets its state; it never deletes the row, so
        &ldquo;we watched this and stopped&rdquo; stays answerable.
      </p>
    </>
  );
}

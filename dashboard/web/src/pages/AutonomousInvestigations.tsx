// What the engine is working on, and what it concluded about the rest.
//
// One row per SUBJECT, not per trigger. A pool that became interesting
// because of its deployer and then again because a whale bought is one
// investigation holding two pieces of evidence -- so this list is the set of
// things being reasoned about, and its count is meaningfully smaller than the
// count of promoted events. Two rows for one subject would mean the engine
// was starting over instead of accumulating.
//
// INSUFFICIENT_EVIDENCE sits beside EVIDENCE_FOUND and is not toned as a
// problem: an engine that declines to conclude on thin evidence is the engine
// working, and colouring it amber would have someone trying to fix a correct
// answer.

import { useNavigate } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { Segmented } from "../components/Segmented";
import { useLive } from "../lib/refresh";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import {
  Body, Chain, Freshly, Metric, Panel, Stat, Table, ago, num, stamp,
} from "../lib/ui";
import {
  API, AUTO, Cost, Decision, INVESTIGATION_STATES, InvestigationState,
  NextCheck, OPEN_STATES, REASONS, Rows, Subject, words,
  type Counts, type InvestigationRow, type Page,
} from "./AutonomousCommon";

const FILTER_KEYS = ["status", "reason", "chain", "open"] as const;
const FILTER_LABELS = { reason: "why it looked", open: "open only" };
const PAGE = 50;

interface Doc extends Page<InvestigationRow> {
  by_status: Counts | null;
  counts?: Counts | null;
  statuses: string[];
  reasons: string[];
}

/** How many of the by-status counts are in a state that can still change. */
const openOf = (c: Counts | null | undefined): number | null =>
  c ? OPEN_STATES.reduce((n, s) => n + (c[s] ?? 0), 0) : null;

export default function AutonomousInvestigations() {
  const [status, setStatus] = useUrlState<string>("status", "");
  const [reason, setReason] = useUrlState<string>("reason", "");
  const [open, setOpen] = useUrlState<string>("open", "");
  const [chain] = useUrlState<string>("chain", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const nav = useNavigate();

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (status) q.set("status", status);
  if (reason) q.set("reason", reason);
  if (chain) q.set("chain", chain);
  if (open) q.set("open", "1");
  if (offset) q.set("offset", String(offset));

  const live = useLive<Doc>(`${API}/investigations?${q}`, { interval: 30 });
  const d = live.data;
  // `by_status` is what the route emits (events use `by_state`); this read
  // `counts`, so every headline showed UNKNOWN over real numbers.
  const counts = d?.by_status ?? d?.counts;

  return (
    <>
      <div className="page-head">
        <h1>Investigations</h1>
        <span className="sub">
          One per subject, carried across observations. Thin evidence earns
          another look, not a verdict.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="Open" big value={<Metric value={openOf(counts)} />}
              hint="still able to change"
              to={`${AUTO}/investigations?open=1`} />
        <Stat label="Investigating"
              value={<Metric value={counts ? (counts.INVESTIGATING ?? 0) : null} />}
              to={`${AUTO}/investigations?status=INVESTIGATING`} />
        <Stat label="Watching"
              value={<Metric value={counts ? (counts.WATCHING ?? 0) : null} />}
              to={`${AUTO}/investigations?status=WATCHING`}
              hint="evidence found; waiting on what happens next" />
        <Stat label="Insufficient"
              value={<Metric value={counts ? (counts.INSUFFICIENT_EVIDENCE ?? 0) : null} />}
              to={`${AUTO}/investigations?status=INSUFFICIENT_EVIDENCE`}
              hint="declined to conclude — not a failure" />
        <Stat label="Confirmed"
              value={<Metric value={counts ? (counts.CONFIRMED ?? 0) : null} />}
              to={`${AUTO}/signals`} />
        <Stat label="Failed"
              value={<Metric value={counts ? (counts.FAILED ?? 0) : null} />}
              tone={(counts?.FAILED ?? 0) > 0 ? "bad" : undefined}
              to={`${AUTO}/investigations?status=FAILED`}
              hint="stopped with an error; their evidence is partial" />
      </div>

      <div className="filters">
        <span className="filter-group">
          <label htmlFor="inv-status">State</label>
          <select id="inv-status" value={status}
                  onChange={(e) => setStatus(e.target.value)}>
            <option value="">Any state</option>
            {(d?.statuses?.length ? d.statuses : INVESTIGATION_STATES).map((s) => (
              <option key={s} value={s}>
                {words(s)}
                {counts?.[s] != null ? ` (${counts[s]})` : ""}
              </option>
            ))}
          </select>
        </span>
        <span className="filter-group">
          <label htmlFor="inv-reason">Why</label>
          <select id="inv-reason" value={reason}
                  onChange={(e) => setReason(e.target.value)}>
            <option value="">Any reason</option>
            {(d?.reasons?.length ? d.reasons : REASONS).map((r) => (
              <option key={r} value={r}>{words(r)}</option>
            ))}
          </select>
        </span>
        <Segmented
          label="Scope"
          value={open}
          onChange={setOpen}
          options={[["", "EVERYTHING"], ["1", "OPEN ONLY"]]}
          title="Open means a state the engine can still change: it has not finished with these."
        />
        <ChainTabs />
        <span className="spacer" />
        <ClearFilters keys={FILTER_KEYS} labels={FILTER_LABELS} />
        <Pager offset={offset} limit={PAGE} total={d?.total} onOffset={setOffset} />
      </div>

      <Panel title="Investigations">
        <Body live={live} rows={10}>
          {(doc) => (
            <Rows
              doc={doc}
              empty={
                <div className="empty-explained">
                  <span className="empty-title">
                    No investigation matches these filters.
                  </span>
                  <p>
                    <b>Nothing is broken.</b> An investigation opens only when
                    an event survives the cheap filter, and most events are
                    meant to be filtered — that is what keeps the engine from
                    spending a provider call on every transfer it sees.
                  </p>
                  <p className="muted">
                    {doc.why ?? "If the event list is also empty, the gap is upstream of here."}{" "}
                    No watcher answering means nothing could be promoted.
                  </p>
                  <div className="page-actions">
                    <button className="primary"
                            onClick={() => nav(`${AUTO}/events?state=PROMOTED`)}>
                      Promoted events
                    </button>
                    <button onClick={() => nav(`${AUTO}/watchers`)}>Watchers</button>
                  </div>
                </div>
              }
            >
              {(rows) => (
                <Table
                  dense
                  onRow={(i) => nav(`${AUTO}/investigations/${rows[i].id}`)}
                  head={[
                    "Subject", "Chain", "Why it looked", "State", "Looks",
                    "Tries", "Cost", "Priority", "Decision", "Next check", "Opened",
                  ]}
                  rows={rows.map((r) => [
                    <Subject key="s" kind={r.entity_type} id={r.entity_id}
                             chain={r.chain} symbol={r.symbol} />,
                    <Chain key="c" chain={r.chain} />,
                    <span key="r" className="small">{words(r.reason)}</span>,
                    <span key="st">
                      <InvestigationState status={r.status} />
                      {r.error ? (
                        <em className="bad small" title={r.error}>
                          {" "}{r.error.slice(0, 40)}
                        </em>
                      ) : null}
                    </span>,
                    // Observations, not "findings": the count is how many
                    // times this was looked at, and calling it evidence would
                    // promise that each look found something.
                    <span key="o" title="observations recorded against this investigation">
                      {num(r.observations)}
                    </span>,
                    <Metric key="a" value={r.attempt_count} />,
                    <Cost key="cost" spent={r.cost_spent} budget={r.cost_budget} />,
                    <Metric key="p" value={r.priority} />,
                    <Decision key="d" decision={r.decision} />,
                    <NextCheck key="n" at={r.next_check_at} status={r.status} />,
                    <span key="t" title={stamp(r.created_at)}>
                      {ago(r.created_at)} ago
                    </span>,
                  ])}
                />
              )}
            </Rows>
          )}
        </Body>
      </Panel>

      <p className="col-note">
        A row here is a subject the engine is reasoning about. Open one for the
        trigger, the evidence, every change since, and the decision.
      </p>
    </>
  );
}

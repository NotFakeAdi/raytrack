// Whether the engine can be believed right now.
//
// The control room says what the engine HAS done; this page says what it can
// currently do, which is a different question and the one that matters when a
// list looks quiet. An empty event table means "nothing happened" only if
// every source answered — otherwise it means "we did not look", and those two
// are indistinguishable anywhere except here.
//
// So the number this page exists for is the AGE of the newest event. A quiet
// hour and a stopped worker produce the same count and different ages, and
// the backend reports the age rather than judging it, because the threshold
// is a property of the chains being watched and not of this page.
//
// Provider state is configuration and quota, read in this process. Nothing
// here calls a provider: a health check that proved a key worked by using it
// would be spending the budget it exists to report on.

import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Metric, Panel, Stat, Table, ago, num, stamp,
} from "../lib/ui";
import {
  API, AUTO, Capability, DataFlag, EngineOff, Svc, WATCHER_STATES,
  WatcherState, words, type Counts,
} from "./AutonomousCommon";

interface UnhealthyWatcher {
  watcher_id: string;
  name: string;
  kind: string;
  chain: string | null;
  status: string;
  last_error: string | null;
  last_seen_at: number | null;
  next_check: number | null;
}

interface Provider {
  provider: string;
  configured: boolean;
  /** Environment variable NAMES. Never a value — the registry sends names. */
  env: string[];
  state: string;
  integrated?: boolean;
  would_add?: string;
}

interface Doc {
  engine: { enabled: boolean; env: string; state: string; why: string | null };
  /** The worker's own heartbeat. UNKNOWN rather than inferred from the
   *  rows, because a quiet chain and a stopped pass look identical there --
   *  which is this page's entire subject. */
  worker?: {
    status: string; last_pass_at: number | null; last_pass_ms: number | null;
    passes_window: number | null; last_error: string | null;
    why: string | null;
  } | null;
  store: { readable: boolean; backend: string; data_state: string };
  queue: {
    open: number | null;
    due_now: number | null;
    failed: number | null;
    oldest_created_at: number | null;
    data_state: string;
  };
  cost: {
    spent: number | null;
    budget: number | null;
    checkpoint_spend: number | null;
    over_budget: number | null;
    unit: string;
    data_state: string;
  };
  events: {
    last_observed_at: number | null;
    age_seconds: number | null;
    by_source_last_hour: { source: string; n: number }[] | null;
    data_state: string;
    why: string | null;
  };
  watchers: {
    by_status: Counts | null;
    /** Null when the watcher table did not answer -- which `or []` used to
     *  hide, so an unread table read as a healthy one. */
    unhealthy: UnhealthyWatcher[] | null;
    data_state: string;
  };
  providers: {
    providers?: Provider[];
    plan?: Record<string, string[]>;
    note: string;
    data_state: string;
  };
  data_state: string;
}

/** Seconds as a phrase, for the one number this page is really about. */
const age = (s: number | null): string =>
  s == null ? "unknown"
    : s < 60 ? `${s}s`
      : s < 3600 ? `${Math.floor(s / 60)}m`
        : s < 86400 ? `${Math.floor(s / 3600)}h`
          : `${Math.floor(s / 86400)}d`;

export default function AutonomousHealth() {
  const live = useLive<Doc>(`${API}/health`, { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Engine Health</h1>
        <span className="sub">
          Whether the engine can currently see what it claims to be watching.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(x) => (
          <>
            <EngineOff engine={x.engine} />

            {!x.store.readable && (
              <div className="gap-note">
                <b>The durable store did not answer.</b> Every count on this
                page and on the rest of the category is unread rather than
                zero — treat the whole category as unverified until this
                clears.
              </div>
            )}

            <Panel
              title="Checks"
              note="One card per thing that can independently stop working."
            >
              <div className="svc-grid">
                <Svc
                  name="Engine"
                  status={x.engine.enabled ? x.engine.state : "OFF"}
                  why={x.engine.why
                    ?? `On. ${x.engine.env} is the switch, and off is a supported state.`}
                />
                <Svc
                  name="Store"
                  status={x.store.readable ? "HEALTHY" : "BLOCKED"}
                  why={x.store.readable
                    ? `Answering on ${x.store.backend}.`
                    : "Not answering. Nothing below can be relied on."}
                />
                {/* THE WORKER'S OWN HEARTBEAT. The route computes it --
                    `_worker()` asks the already-imported engine module for
                    its state and says UNKNOWN rather than guessing from
                    the rows -- and this page, whose whole thesis is "a
                    quiet chain and a stopped worker look identical from
                    the store", never rendered it. The one card that
                    answers the question was the one left out. */}
                <Svc
                  name="Worker"
                  status={x.worker?.status === "OK" ? "HEALTHY"
                    : x.worker?.last_error ? "DEGRADED"
                    : "NOT_MEASURED"}
                  why={x.worker?.last_pass_at
                    ? `Last pass ${age(Math.floor(Date.now() / 1000)
                        - x.worker.last_pass_at)} ago`
                      + (x.worker.last_pass_ms != null
                          ? `, ${num(x.worker.last_pass_ms)}ms`
                          : "")
                      + (x.worker.last_error
                          ? ` — last error: ${x.worker.last_error}` : "")
                    : (x.worker?.why
                       ?? "The worker is not reporting a heartbeat here.")}
                />
                <Svc
                  name="Events"
                  status={x.events.last_observed_at ? "HEALTHY" : "NOT_MEASURED"}
                  why={x.events.last_observed_at
                    ? `Newest event ${age(x.events.age_seconds)} old. A quiet market and a stopped worker produce the same count — this age is what separates them.`
                    : (x.events.why ?? "Nothing has ever been filed.")}
                  foot={
                    <p className="muted small">
                      <DataFlag state={x.events.data_state} />
                    </p>
                  }
                />
                <Svc
                  name="Queue"
                  status={x.queue.open == null ? "UNAVAILABLE"
                    : x.queue.failed ? "DEGRADED" : "HEALTHY"}
                  why={x.queue.open == null
                    ? "The investigation table did not answer."
                    : `${num(x.queue.open)} open, ${num(x.queue.due_now)} due a check now, ${num(x.queue.failed)} failed.`}
                />
                <Svc
                  name="Cost"
                  status={x.cost.over_budget ? "DEGRADED"
                    : x.cost.spent == null ? "UNAVAILABLE" : "HEALTHY"}
                  why={x.cost.over_budget
                    ? `${num(x.cost.over_budget)} investigations have spent past their budget and will make no further provider calls.`
                    : `${num(x.cost.spent)} ${x.cost.unit} spent against ${num(x.cost.budget)} budgeted.`}
                />
                {/* `data_state`, not `by_status == null`. `_counts`
                    returns an empty OBJECT for a group-by it could not
                    run, which is not null -- so this reported "every
                    watcher is in a working state" about a table that had
                    said nothing. `data_state` is the key that already
                    knows which it was. */}
                <Svc
                  name="Watchers"
                  status={x.watchers.data_state === "UNAVAILABLE" ? "UNAVAILABLE"
                    : (x.watchers.unhealthy ?? []).length ? "DEGRADED" : "HEALTHY"}
                  why={x.watchers.data_state === "UNAVAILABLE"
                    ? "The watcher table did not answer."
                    : (x.watchers.unhealthy ?? []).length
                      ? `${(x.watchers.unhealthy ?? []).length} watchers are degraded, errored or expired. What they cover is unread, not quiet.`
                      : "Every watcher is in a working state."}
                />
              </div>
            </Panel>

            <div className="grid two">
              <Panel
                title="Queue"
                note="Work the engine has not finished. Open means a state it can still change."
              >
                <div className="stats">
                  <Stat label="Open" big value={<Metric value={x.queue.open} />}
                        to={`${AUTO}/investigations?open=1`} />
                  <Stat label="Due now" value={<Metric value={x.queue.due_now} />}
                        tone={(x.queue.due_now ?? 0) > 0 ? "warn" : undefined}
                        hint="scheduled for now or earlier" />
                  <Stat label="Failed" value={<Metric value={x.queue.failed} />}
                        tone={(x.queue.failed ?? 0) > 0 ? "bad" : undefined}
                        to={`${AUTO}/investigations?status=FAILED`}
                        hint="stopped with an error; evidence is partial" />
                  <Stat label="Oldest open"
                        value={x.queue.oldest_created_at
                          ? <span>{ago(x.queue.oldest_created_at)}</span>
                          : <Metric value={null} />}
                        hint={x.queue.oldest_created_at
                          ? stamp(x.queue.oldest_created_at)
                          : "nothing is open"} />
                </div>
                <p className="col-note">
                  An investigation held for more evidence is rescheduled, not
                  abandoned, so an old open row is not by itself a fault.
                </p>
              </Panel>

              <Panel
                title="Cost"
                note="Provider calls, not money. Free tiers only; the budget is an allowance."
              >
                <div className="stats">
                  <Stat label="Spent" big value={<Metric value={x.cost.spent} />}
                        hint={x.cost.unit} />
                  <Stat label="Budgeted" value={<Metric value={x.cost.budget} />}
                        hint="summed across every investigation" />
                  <Stat label="Spent at checkpoints"
                        value={<Metric value={x.cost.checkpoint_spend} />}
                        hint="what the re-looks cost, separately" />
                  <Stat label="Over budget"
                        value={<Metric value={x.cost.over_budget} />}
                        tone={(x.cost.over_budget ?? 0) > 0 ? "warn" : undefined}
                        hint="these stop calling rather than overspend" />
                </div>
              </Panel>
            </div>

            <Panel
              title="Where events came from"
              note="By source, over the last hour. A source that has gone silent is the reason a table looks calm."
            >
              {x.events.by_source_last_hour === null ? (
                <p className="empty">
                  The event table did not answer —{" "}
                  <DataFlag state={x.events.data_state} />. What arrived in the
                  last hour is unknown from here.
                </p>
              ) : (
                <Table
                  dense
                  head={["Source", "Events, last hour"]}
                  empty="No event arrived in the last hour from any source. Whether that is a quiet hour or a stopped worker is answered by the event age in the Checks card above, not by this table."
                  rows={x.events.by_source_last_hour.map((s) => [
                    <span key="s">{words(s.source, "unrecorded")}</span>,
                    num(s.n),
                  ])}
                />
              )}
              <p className="col-note">
                Newest event{" "}
                {x.events.last_observed_at
                  ? `${age(x.events.age_seconds)} old (${stamp(x.events.last_observed_at)})`
                  : `— ${x.events.why ?? "nothing has been filed"}`}
                .
              </p>
            </Panel>

            <div className="grid two">
              <Panel title="Watchers by state"
                     actions={<Link to={`${AUTO}/watchers`}>Watchers →</Link>}>
                <Table
                  dense
                  head={["State", "Watchers"]}
                  empty="No watcher is defined. The engine has nothing to read, which explains an empty event table without anything else being wrong."
                  rows={WATCHER_STATES.map((s) => [
                    <Link key="s" to={`${AUTO}/watchers?status=${s}`}>
                      {words(s)}
                    </Link>,
                    x.watchers.by_status
                      ? num(x.watchers.by_status[s] ?? 0)
                      : <DataFlag key="d" state={x.watchers.data_state} />,
                  ])}
                />
              </Panel>

              <Panel
                title="Watchers needing attention"
                note="Degraded, errored or expired. What these cover is unread, not quiet."
              >
                <Table
                  dense
                  head={["Watcher", "Chain", "State", "Last answered", "Error"]}
                  // Null means the table did not answer, which is not the
                  // same as nothing being wrong -- and that sentence is
                  // the one somebody acts on.
                  empty={x.watchers.unhealthy === null
                    ? "The watcher table did not answer, so this is unread rather than clean."
                    : "No watcher is degraded, errored or expired. Every one of them is in a state it can work from."}
                  rows={(x.watchers.unhealthy ?? []).map((w) => [
                    <span key="n" title={w.watcher_id}>
                      <b>{w.name}</b>
                      <em className="muted small"> {words(w.kind)}</em>
                    </span>,
                    w.chain ? <Chain key="c" chain={w.chain} />
                      : <span key="c" className="muted">every chain</span>,
                    <WatcherState key="s" status={w.status} />,
                    w.last_seen_at
                      ? <span key="l" title={stamp(w.last_seen_at)}>
                          {ago(w.last_seen_at)} ago
                        </span>
                      : <span key="l" className="muted">never</span>,
                    w.last_error
                      ? <span key="e" className="bad small" title={w.last_error}>
                          {w.last_error.slice(0, 60)}
                        </span>
                      : <span key="e" className="muted">no error recorded</span>,
                  ])}
                />
              </Panel>
            </div>

            <Panel
              title="Providers"
              note="Configuration and quota, read in this process. No provider is called to build this page."
            >
              <Table
                dense
                head={["Provider", "Configured", "State", "Environment", "Adds"]}
                empty="The provider registry reported nothing. That is a gap in this page's source, not a finding that no provider is configured."
                rows={(x.providers.providers ?? []).map((p) => [
                  <b key="p">{p.provider}</b>,
                  p.configured
                    ? <Badge key="c" tone="ok">yes</Badge>
                    : <Badge key="c" tone="muted">no</Badge>,
                  <Capability key="s" state={p.state === "ok" ? "SUPPORTED" : p.state} />,
                  // NAMES, never values. The registry sends names for exactly
                  // this reason and a key must never reach a page.
                  <code key="e" className="small">{p.env?.join(", ")}</code>,
                  <span key="w" className="small muted">
                    {p.integrated === false
                      ? (p.would_add ?? "not integrated")
                      : "in use"}
                  </span>,
                ])}
              />
              <p className="col-note">
                {x.providers.note} <DataFlag state={x.providers.data_state} />
              </p>
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}

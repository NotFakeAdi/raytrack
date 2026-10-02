// The autonomous engine's control room: is it running, what is it seeing,
// what is it working on, and what has it concluded.
//
// An operations page, not a database export. The four autonomous tables hold
// tens of thousands of rows between them and a page that opened on a list of
// events would answer the one question nobody arrives with. The questions
// people DO arrive with are, in order: is the engine alive, is it keeping up,
// is it being careful, and has it found anything -- so that is the order of
// the cards, and every one of them is a door to the page that holds the rows.
//
// ONE read. `/autonomous/overview` is a single summary the server composes
// and caches for ten seconds, because a control room built from eight panels
// each with its own `useLive` is eight clocks on one page -- the trap
// `.claude/rules/dashboard.md` names and the Command Centre is pinned against.

import { Link } from "react-router-dom";
import { Segmented } from "../components/Segmented";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Freshly, Metric, Panel, Stat, Table, ago, num, stamp,
} from "../lib/ui";
import {
  API, AUTO, Cost, DataFlag, EVENT_STATES, EngineOff, Unknown, words,
  type Counts, type Overview,
} from "./AutonomousCommon";

/** Windows as hours. The server caps at 720. */
const RANGES: [string, number][] = [["24h", 24], ["7d", 168], ["30d", 720]];

/** A count out of a `by_*` map. The map itself is null when the query failed,
 *  and that is a different answer from a word with no rows -- the API
 *  zero-fills the vocabulary only when the table actually answered. */
const of = (c: Counts | null | undefined, key: string): number | null =>
  c ? (c[key] ?? 0) : null;

/** Every word in a by_* map, biggest first. Keeps a state the frontend has
 *  never heard of visible instead of silently absent. */
const rank = (c: Counts | null | undefined): [string, number][] =>
  Object.entries(c ?? {}).sort((a, b) => b[1] - a[1]);

export default function AutonomousEngine() {
  const [range, setRange] = useUrlState<string>("range", "24h",
                                                RANGES.map(([k]) => k));
  const hours = RANGES.find(([k]) => k === range)?.[1] ?? 24;
  const live = useLive<Overview>(`${API}/overview?hours=${hours}`, {
    interval: REFRESH.active,
  });

  return (
    <>
      <div className="page-head">
        <h1>Autonomous Engine</h1>
        <span className="sub">
          What the bot looked at on its own: what it saw, what it chose to
          investigate, and what it concluded.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(d) => (
          <>
            <EngineOff engine={d.engine} />

            {d.data_state === "UNAVAILABLE" && (
              <div className="gap-note">
                <b>Part of this overview could not be read.</b>{" "}
                {d.why ?? "The durable store did not answer every query."} The
                figures below that show a state word instead of a number are
                unread, not zero.
              </div>
            )}

            <Unknown words={d.events.unknown_states} what="the event state column" />
            <Unknown words={d.watchers.unknown_statuses} what="the watcher status column" />
            <Unknown words={d.investigations.unknown_statuses}
                     what="the investigation status column" />

            <div className="filters">
              <Segmented label="Window" value={range} onChange={setRange}
                         options={RANGES.map(([k]) => [k, k.toUpperCase()] as [string, string])}
                         title="Only the event count is windowed; the other totals are all-time by nature." />
              <span className="spacer" />
              <span className="note">
                Events are counted over the window. Watchers, investigations
                and cost are states, not flows, and are always all-time.
              </span>
            </div>

            <div className="stats">
              <Stat
                label={`Events · ${range}`}
                big
                value={<Metric value={d.events.in_window} />}
                hint={d.events.last_observed_at
                  ? `newest ${ago(d.events.last_observed_at)} ago · ${num(d.events.total)} all time`
                  : `nothing filed yet · ${num(d.events.total)} all time`}
                to={`${AUTO}/events`}
              />
              <Stat
                label="Promoted"
                big
                value={<Metric value={of(d.events.by_state, "PROMOTED")} />}
                hint="events that earned an investigation"
                to={`${AUTO}/events?state=PROMOTED`}
              />
              <Stat
                label="Open investigations"
                big
                value={<Metric value={d.investigations.open} />}
                hint={`of ${num(d.investigations.total)} ever opened`}
                to={`${AUTO}/investigations?open=1`}
              />
              <Stat
                label="Reached a signal"
                big
                value={<Metric value={d.signals.reached_signal} />}
                hint="confirmed, or decided ALERT"
                to={`${AUTO}/signals`}
              />
              <Stat
                label="Handed to the gate"
                value={<Metric value={d.signals.handed_to_the_alert_gate} />}
                hint="this engine never sends; the alert gate does"
                to={`${AUTO}/signals`}
              />
              <Stat
                label="Active watchers"
                value={<Metric value={of(d.watchers.by_status, "ACTIVE")} />}
                hint={`of ${num(d.watchers.total)} defined`}
                to={`${AUTO}/watchers?status=ACTIVE`}
              />
            </div>

            <div className="grid two">
              <Panel
                title="Event flow"
                note="What the cheap filter did with everything the engine has ever seen."
                actions={<Link to={`${AUTO}/events`}>Events →</Link>}
              >
                {d.events.by_state ? (
                  <ol className="pipeline">
                    {EVENT_STATES.map((s) => (
                      <li key={s}>
                        <Badge tone={s === "PROMOTED" ? "ok" : s === "NEW" ? "info" : "muted"}>
                          {num(of(d.events.by_state, s))}
                        </Badge>
                        <b>{words(s)}</b>
                        <span className="muted small">
                          {s === "NEW" ? "normalised and filed, not yet triaged"
                            : s === "FILTERED" ? "the gate said no, with a reason on the row"
                              : "earned an investigation"}
                        </span>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p className="empty">
                    The event table did not answer, so the flow is unread —{" "}
                    <DataFlag state={d.events.data_state} /> — rather than
                    empty.
                  </p>
                )}
                <p className="col-note">
                  Newest event{" "}
                  {d.events.last_observed_at
                    ? `${ago(d.events.last_observed_at)} ago (${stamp(d.events.last_observed_at)})`
                    : "— nothing has been filed"}
                  . A quiet hour and a stopped worker look the same in a count;
                  the age is what tells them apart.
                </p>
              </Panel>

              <Panel
                title="Watchers"
                note="What the engine is looking at, on its own account."
                actions={<Link to={`${AUTO}/watchers`}>Watchers →</Link>}
              >
                <Table
                  dense
                  head={["State", "Watchers"]}
                  empty="No watcher is defined, so nothing is being observed. That is a configuration state, not an outage — and it explains an empty event table without anything else being wrong."
                  rows={rank(d.watchers.by_status).map(([status, n]) => [
                    <Link key="s" to={`${AUTO}/watchers?status=${status}`}>
                      {words(status)}
                    </Link>,
                    num(n),
                  ])}
                />
                {d.watchers.by_status === null && (
                  <p className="empty">
                    The watcher table did not answer —{" "}
                    <DataFlag state={d.watchers.data_state} />. What is defined
                    is unknown from here.
                  </p>
                )}
              </Panel>
            </div>

            <div className="grid two">
              <Panel
                title="Investigations"
                note="One per subject. A second event about the same subject joins the one already open."
                actions={<Link to={`${AUTO}/investigations`}>Investigations →</Link>}
              >
                <Table
                  dense
                  head={["State", "Investigations"]}
                  empty="Nothing has been promoted to an investigation. Every event so far was filtered, which is the cheap gate working rather than the engine idling."
                  rows={rank(d.investigations.by_status).map(([status, n]) => [
                    <Link key="s" to={`${AUTO}/investigations?status=${status}`}>
                      {words(status)}
                    </Link>,
                    num(n),
                  ])}
                />
                {d.investigations.by_status === null && (
                  <p className="empty">
                    The investigation table did not answer —{" "}
                    <DataFlag state={d.investigations.data_state} />.
                  </p>
                )}
                <p className="col-note">
                  Next scheduled check{" "}
                  {d.investigations.next_check_at
                    ? `${stamp(d.investigations.next_check_at)}`
                    : "— none is scheduled"}
                  . {num(d.investigations.checkpoints)} checkpoints recorded: an
                  investigation with thin evidence is rescheduled, never thrown
                  away.
                </p>
              </Panel>

              <Panel
                title="Cost"
                note="Provider calls, not money. This bot runs on free tiers; the budget is an allowance."
                actions={<Link to={`${AUTO}/health`}>Health →</Link>}
              >
                <div className="stats">
                  <Stat label="Spent" big
                        value={<Metric value={d.cost.spent} />}
                        hint={d.cost.unit} />
                  <Stat label="Budgeted"
                        value={<Metric value={d.cost.budget} />}
                        hint="summed across every investigation" />
                  <Stat label="Of budget"
                        value={<Cost spent={d.cost.spent} budget={d.cost.budget} />}
                        hint="an investigation that spends its budget stops calling" />
                </div>
                {/* `cost.note`, not `signals.note` -- which no route
                    sends, so this footnote rendered empty under the one
                    panel whose numbers need a sentence. */}
                <p className="col-note">{d.cost.note}</p>
              </Panel>
            </div>

            <p className="col-note">{d.engine.note}</p>
          </>
        )}
      </Body>
    </>
  );
}

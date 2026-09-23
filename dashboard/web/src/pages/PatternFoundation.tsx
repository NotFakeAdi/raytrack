// Whether the record underneath the intelligence can be trusted.
//
// The Patterns pages answer "what has this bot noticed?". This one answers the
// question that has to come first: is what it noticed it FROM sound? Four
// things were wrong when this page was written, and none of them showed up
// anywhere in the dashboard — which is precisely why they lasted:
//
//   · one flag answered two different questions about a transfer, so every
//     reader that excludes exchange funding was throwing away the wrong half;
//   · `wallet_relationships` read ZERO beside fifty thousand funding edges,
//     while the cluster count rose the whole time and looked like health;
//   · the bot learned only from what it SENT, so the record it mines contains
//     no example of a decision to hold back;
//   · a trade row could not say whether the bot watched it happen or read it
//     out of history months later.
//
// So the page is built around one rule: a number that cannot be read is never
// a zero. Every figure here arrives as a value or as a state word, and the
// panels that can be wrong say what being wrong would look like.
//
// ONE read. `/patterns/foundation` is a single document the server composes —
// `.claude/rules/dashboard.md`: six panels with six live readers is six clocks
// on one page.

import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Freshly, Metric, Panel, Stat, Table, num,
} from "../lib/ui";
import { DataFlag, words, type Counts } from "./AutonomousCommon";

const API = "/patterns";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// ---------------------------------------------------------------- shapes --
//
// Spelled exactly as the API sends them. A name that does not match renders a
// column of state words rather than erroring, which is the dash convention
// doing its job — but it also looks exactly like a genuine unread, so these
// are worth checking against `dashboard/patterns_api.py` when one appears.

interface Graph {
  funding_edges: number | null;
  from_a_named_service: number | null;
  usable_edges: number | null;
  flags_unreconciled: number | null;
  relationships: number | null;
  relationships_by_kind: Counts | null;
  cluster_snapshots: number | null;
  distinct_clustered_wallets: number | null;
  cluster_members: number | null;
  new_edges_24h: number | null;
  new_relationships_24h: number | null;
}

interface Timing {
  trades: number | null;
  observation_time_known: number | null;
  observation_time_unknown: number | null;
  median_lag_s: number | null;
  why: string;
}

interface Outcomes {
  horizons_scheduled: number | null;
  mature: number | null;
  unreadable: number | null;
  not_measured_yet: number | null;
  horizons: string[];
  measured_by_default: string[];
  states: Record<string, string>;
  why: string;
}

interface Queue {
  open: number | null;
  due_now: number | null;
  by_status: Counts | null;
  queue_lag_s: number | null;
  oldest_open_s: number | null;
  leased_stale: number | null;
  over_attempts: number | null;
  state?: string;
  why: string;
}

interface Seen {
  labels: Counts | null;
  total: number | null;
  counted: number | null;
  complete: boolean;
  alerted: number | null;
  filtered: number | null;
  unresolved: number | null;
  meaning: Record<string, string> | null;
  why: string;
  state: string;
}

interface Universe {
  observations: number | null;
  observations_alerted: number | null;
  alert_ledger_graded: number | null;
  ungradeable_observations: number | null;
  filtered: number | null;
  populations: string;
  why: string;
  state: string;
}

interface Doc {
  ok: boolean;
  note: string;
  shadow_note: string;
  window_days: number;
  observations: Seen | null;
  universe: Universe | null;
  graph: Graph | null;
  timing: Timing | null;
  outcomes: Outcomes | null;
  queue: Queue | null;
  labels: string[];
  label_meaning: Record<string, string> | null;
  filtered_labels: string[];
  data_state: string;
}

// --------------------------------------------------------------- helpers --

/** A share of a total, or null when either side is unread. A 0/0 is not 0%. */
function share(part: number | null | undefined,
               whole: number | null | undefined): number | null {
  if (part == null || whole == null || whole <= 0) return null;
  return part / whole;
}

const asPct = (v: number) => `${(v * 100).toFixed(1)}%`;

/** A duration, in the largest unit that keeps it readable. */
function dur(s: number | null | undefined): string {
  if (s == null) return "—";
  const n = Math.abs(s);
  if (n < 90) return `${Math.round(n)}s`;
  if (n < 5400) return `${Math.round(n / 60)}m`;
  if (n < 172800) return `${Math.round(n / 3600)}h`;
  return `${Math.round(n / 86400)}d`;
}

/**
 * A count beside the share it represents.
 *
 * Both, always: a share on its own hides the sample (95% of twenty rows) and
 * a count on its own hides the scale (two thousand out of fifty thousand
 * reads as a lot until you know the denominator).
 */
function WithShare({ n, of }: { n: number | null; of: number | null }) {
  const s = share(n, of);
  return (
    <span>
      <Metric value={n} missing="unavailable" />
      {s != null && <span className="muted"> · {asPct(s)}</span>}
    </span>
  );
}

// ----------------------------------------------------------------- panels --

/**
 * The relationship graph.
 *
 * `relationships` being zero is the headline, because it was zero on
 * production for the whole life of the table and nothing said so. The cluster
 * numbers sit beside it deliberately: clusters are built STRAIGHT from
 * funding and never touch the relationship table, so a rising cluster count
 * was the thing that made an empty graph look like a working one.
 */
function GraphPanel({ g }: { g: Graph | null }) {
  if (!g)
    return (
      <Panel title="Relationship graph">
        <p className="empty">
          The graph could not be read. That is not the same as an empty graph,
          and nothing on this panel may be taken as a count of zero.
        </p>
      </Panel>
    );

  const empty = g.relationships === 0;
  const behind = g.flags_unreconciled ?? 0;

  return (
    <Panel
      title="Relationship graph"
      note="Edges between wallets, and what they were derived from. An empty graph and an unread graph are different answers."
    >
      <div className="stats">
        <Stat
          label="Relationships"
          big
          tone={empty ? "warn" : "ok"}
          value={<Metric value={g.relationships} missing="unavailable" />}
          hint="pairs of wallets linked by evidence"
        />
        <Stat
          label="Funding edges"
          big
          value={<Metric value={g.funding_edges} missing="unavailable" />}
          hint="transfers that could support a link"
        />
        <Stat
          label="Usable for a link"
          value={<WithShare n={g.usable_edges} of={g.funding_edges} />}
          hint="the source is not a named service"
        />
        <Stat
          label="New in 24h"
          value={<Metric value={g.new_relationships_24h} missing="unavailable" />}
          hint="relationships written in the last day"
        />
      </div>

      {empty && (
        <p className="lead-line">
          <b>There are no relationships at all.</b> Not a quiet graph — an
          empty one. Every rule that draws a link is reachable only from code
          that nothing calls, which is how this stayed at zero beside{" "}
          {num(g.funding_edges ?? 0)} funding edges while the cluster count
          below kept rising.
        </p>
      )}

      {behind > 0 && (
        <p className="lead-line">
          <b>{num(behind)} transfers have not been re-examined yet.</b> Each
          one was written when a single flag answered two different questions —
          whether the SOURCE was a known service and whether the RECIPIENT was
          — so until it is re-asked it may still be excluded from this graph
          for the wrong reason. The repair runs a slice at a time in the
          background; this number falls to zero and stays there.
        </p>
      )}

      <Table
        dense
        head={["Derived from", "Relationships"]}
        rows={Object.entries(g.relationships_by_kind ?? {}).map(([k, n]) => [
          <span key="k">{words(k)}</span>,
          <span key="n">{num(n)}</span>,
        ])}
        empty="No relationship of any kind has been written."
      />

      <div className="stats">
        <Stat
          label="Cluster snapshots"
          value={<Metric value={g.cluster_snapshots} missing="unavailable" />}
          hint="rows written, NOT distinct groups"
        />
        <Stat
          label="Wallets in a cluster"
          value={<Metric value={g.distinct_clustered_wallets}
                         missing="unavailable" />}
          hint="counted once each, however many snapshots name them"
        />
      </div>
      <p className="col-note">
        A cluster snapshot is a row, not a group: a funder that gains one child
        writes a brand new one. Both numbers are here because the snapshot
        count rising on its own reads as a graph that is growing, and for most
        of this store's history it was the only thing growing.
      </p>
    </Panel>
  );
}

/**
 * When the bot learned a thing, as against when the thing happened.
 *
 * The distinction exists because a feature measured "as of" chain time on a
 * backfilled row is lookahead wearing a timestamp, and nothing about the row
 * looks wrong.
 */
function TimingPanel({ t }: { t: Timing | null }) {
  if (!t)
    return (
      <Panel title="What was watched, and what was read from history">
        <p className="empty">The trade record could not be read.</p>
      </Panel>
    );
  const known = share(t.observation_time_known, t.trades);
  return (
    <Panel
      title="What was watched, and what was read from history"
      note="A backfilled trade and a trade the bot watched arrive are different evidence, and only one of them was knowable at the time."
    >
      <div className="stats">
        <Stat
          label="Trades"
          big
          value={<Metric value={t.trades} missing="unavailable" />}
        />
        <Stat
          label="Know when we learned it"
          big
          tone={known != null && known > 0.5 ? "ok" : "warn"}
          value={<WithShare n={t.observation_time_known} of={t.trades} />}
          hint="stamped on write"
        />
        <Stat
          label="Cannot say"
          value={<WithShare n={t.observation_time_unknown} of={t.trades} />}
          hint="written before the column existed"
        />
        <Stat
          label="Typical delay"
          value={<span>{dur(t.median_lag_s)}</span>}
          hint="between the chain doing it and this bot storing it"
        />
      </div>
      <p className="col-note">{t.why}</p>
    </Panel>
  );
}

/**
 * The universe: what was seen, and what was decided about it.
 *
 * The labels are decisions, never outcomes, and the panel says so twice —
 * once in prose and once on every row — because conflating the two is the
 * single most attractive mistake available here. "Filtered for thin
 * liquidity" is a rule declining to look. It is not a token that did badly.
 */
function UniversePanel({ seen, u, filtered, meaning }: {
  seen: Seen | null;
  u: Universe | null;
  filtered: string[];
  meaning: Record<string, string> | null;
}) {
  if (!seen)
    return (
      <Panel title="What it saw, and what it decided">
        <p className="empty">The observation record could not be read.</p>
      </Panel>
    );

  const labels = seen.labels ?? {};
  const rows = Object.entries(labels)
    .sort((a, b) => b[1] - a[1])
    .map(([k, n]) => {
      const isFiltered = filtered.includes(k);
      const tone: Tone = k === "ALERTED" ? "ok" : isFiltered ? "muted" : "info";
      return [
        <Badge key="l" tone={tone}
               title={meaning?.[k] ?? "A label this page has not been taught."}>
          {words(k)}
        </Badge>,
        <span key="n">{num(n)}</span>,
        <span key="s" className="muted">
          {share(n, seen.counted) != null ? asPct(share(n, seen.counted)!) : "—"}
        </span>,
        <span key="w" className="col-note">
          {meaning?.[k] ?? "—"}
        </span>,
      ];
    });

  return (
    <Panel
      title="What it saw, and what it decided"
      note="Every label here is a decision this bot made, not a result the market delivered."
    >
      <div className="stats">
        <Stat
          label="Observations"
          big
          value={<Metric value={seen.total} missing="unavailable" />}
          hint="things the engine noticed in the window"
        />
        <Stat
          label="Became an alert"
          value={<WithShare n={seen.alerted} of={seen.counted} />}
          hint="somebody was told"
        />
        <Stat
          label="Held back by a rule"
          value={<WithShare n={seen.filtered} of={seen.counted} />}
          hint="a rule declined to look — not a bad outcome"
        />
        <Stat
          label="Still open"
          value={<WithShare n={seen.unresolved} of={seen.counted} />}
          hint="watching, or short of evidence so far"
        />
      </div>

      {seen.complete === false && (
        <p className="lead-line">
          <b>This is a sample, not a census.</b> {num(seen.counted ?? 0)} of{" "}
          {num(seen.total ?? 0)} observations were labelled — the most recent
          ones. The shares are the sample's; the total is the whole window.
        </p>
      )}

      <Table
        dense
        head={["Decision", "Count", "Share", "What it means"]}
        rows={rows}
        empty="Nothing was observed in this window."
      />

      <p className="col-note">{seen.why}</p>

      {u && (
        <>
          <div className="stats">
            <Stat
              label="Can be joined to a result"
              value={<Metric value={u.observations_alerted}
                             missing="unavailable" />}
              hint="only an alert has an outcome measured against it"
            />
            <Stat
              label="Cannot"
              value={<Metric value={u.ungradeable_observations}
                             missing="unavailable" />}
              hint="seen and decided on, never graded"
            />
            <Stat
              label="Alert ledger graded"
              value={<Metric value={u.alert_ledger_graded}
                             missing="unavailable" />}
              hint="the whole ledger in this window, not just the engine's"
            />
          </div>
          <p className="col-note">{u.populations}</p>
          <p className="col-note">{u.why}</p>
        </>
      )}
    </Panel>
  );
}

/**
 * Outcomes, with immaturity told apart from failure.
 *
 * A 24-hour figure for an alert sent an hour ago is not a poor result. It is
 * not a result. Reporting the first as the second is the most flattering
 * arithmetic available in the other direction, and it had to be named.
 */
function OutcomePanel({ o }: { o: Outcomes | null }) {
  if (!o)
    return (
      <Panel title="Results, and how many are ready to read">
        <p className="empty">The outcome ledger could not be read.</p>
      </Panel>
    );
  return (
    <Panel
      title="Results, and how many are ready to read"
      note="A horizon that has not elapsed has no result — not a flat one, and not a bad one."
    >
      <div className="stats">
        <Stat
          label="Scheduled"
          big
          value={<Metric value={o.horizons_scheduled} missing="unavailable" />}
          hint="alert × horizon pairs in the window"
        />
        <Stat
          label="Ready to read"
          big
          tone="ok"
          value={<WithShare n={o.mature} of={o.horizons_scheduled} />}
          hint="elapsed, quoted, and graded"
        />
        <Stat
          label="Not yet"
          value={<WithShare n={o.not_measured_yet} of={o.horizons_scheduled} />}
          hint="the clock has not run out"
        />
        <Stat
          label="Nothing would quote it"
          value={<WithShare n={o.unreadable} of={o.horizons_scheduled} />}
          hint="unavailable, which is not zero"
        />
      </div>
      <p className="col-note">
        Horizons measured by default: {(o.measured_by_default ?? []).join(", ")
          || "—"}. Defined: {(o.horizons ?? []).join(", ") || "—"}.
      </p>
      <Table
        dense
        head={["State", "What it means"]}
        rows={Object.entries(o.states ?? {}).map(([k, v]) => [
          <Badge key="k" tone="muted">{words(k)}</Badge>,
          <span key="v" className="col-note">{v}</span>,
        ])}
        empty="This layer published no outcome vocabulary."
      />
      <p className="col-note">{o.why}</p>
    </Panel>
  );
}

/**
 * The queue, because a blocked one starves everything above it.
 *
 * `due_now` is the number the promotion gate actually reads — lease included.
 * It and `open` disagreeing is what a backlog looks like from the outside.
 */
function QueuePanel({ q }: { q: Queue | null }) {
  if (!q || q.state === "UNAVAILABLE")
    return (
      <Panel title="Investigation queue">
        <p className="empty">
          {q?.why ?? "The investigation queue could not be read."}
        </p>
      </Panel>
    );
  const stale = (q.leased_stale ?? 0) > 0;
  return (
    <Panel
      title="Investigation queue"
      note="Work the engine has taken on and not finished. A queue that only grows is one that has stopped letting new questions in."
    >
      <div className="stats">
        <Stat
          label="Open"
          big
          value={<Metric value={q.open} missing="unavailable" />}
        />
        <Stat
          label="Due now"
          big
          value={<Metric value={q.due_now} missing="unavailable" />}
          hint="what the gate would hand out this pass"
        />
        <Stat
          label="Oldest"
          value={<span>{dur(q.oldest_open_s)}</span>}
          hint="the longest anything has been waiting"
        />
        <Stat
          label="Held by a dead lease"
          tone={stale ? "warn" : undefined}
          value={<Metric value={q.leased_stale} missing="unavailable" />}
          hint="claimed, never finished, not yet released"
        />
      </div>
      {/*
        * EVERY status, not only the open ones. `metrics()` groups the whole
        * table, so ALERT and the other settled statuses appear here too and
        * the column will not add up to `Open` above. Labelling it "Open"
        * would be a claim the number does not support -- and the discrepancy
        * would read as a counting bug in the queue rather than in this
        * header.
        */}
      <Table
        dense
        head={["Status", "Investigations"]}
        rows={Object.entries(q.by_status ?? {}).map(([k, n]) => [
          <span key="k">{words(k)}</span>,
          <span key="n">{num(n)}</span>,
        ])}
        empty="No investigation has ever been opened."
      />
      <p className="col-note">
        Every investigation ever opened, by the state it is in now — settled
        ones included. It will not add up to <b>Open</b> above, which counts
        only the states the queue still hands out.
      </p>
      <p className="col-note">{q.why}</p>
    </Panel>
  );
}

// ------------------------------------------------------------------- page --

export default function PatternFoundation() {
  const live = useLive<Doc>(`${API}/foundation`, { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Data Foundation</h1>
        <span className="sub">
          Whether the record the intelligence is built on can be trusted — and
          where it still cannot.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(d) => (
          <>
            {d.data_state !== "COMPUTED" && (
              <div className="gap-note">
                <b>This document is not a fresh computation.</b> The layer
                reported <DataFlag state={d.data_state} /> for it, so a figure
                below may be unread rather than zero.
              </div>
            )}

            <div className="gap-note">
              <b>Nothing on this page is a result.</b> These are counts of what
              this bot recorded and what it decided — the inputs the Patterns
              section reads. A page full of healthy numbers here means the
              record is sound, not that the intelligence is right.
            </div>

            <GraphPanel g={d.graph} />
            <UniversePanel
              seen={d.observations}
              u={d.universe}
              filtered={d.filtered_labels ?? []}
              meaning={d.label_meaning}
            />
            <TimingPanel t={d.timing} />
            <OutcomePanel o={d.outcomes} />
            <QueuePanel q={d.queue} />

            <p className="col-note">{d.note}</p>
            <p className="col-note">{d.shadow_note}</p>
            <p className="col-note">
              Window: the last {d.window_days} days.
            </p>
          </>
        )}
      </Body>
    </>
  );
}

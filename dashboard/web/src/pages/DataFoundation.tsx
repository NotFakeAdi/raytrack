// Whether the record underneath wallet intelligence can be trusted.
//
// Three things were wrong when this page was first written, and none of them
// showed up anywhere in the dashboard — which is precisely why they lasted:
//
//   · one flag answered two different questions about a transfer, so every
//     reader that excludes exchange funding was throwing away the wrong half;
//   · `wallet_relationships` read ZERO beside fifty thousand funding edges,
//     while the cluster count rose the whole time and looked like health;
//   · a trade row could not say whether the bot watched it happen or read it
//     out of history months later.
//
// It was a tab of the Patterns workspace (`patterns/foundation`). The pattern
// layer was retired; the graph, the trade timing and the outcome horizons are
// wallet-intelligence facts that outlived it, so the page moved under
// Providers beside Coverage and reads `/intel/foundation`. The two panels that
// described the retired engine (its observation universe and its
// investigation queue) went with it.
//
// One rule: a number that cannot be read is never a zero. Every figure here
// arrives as a value or as "unavailable".
//
// ONE read. `/intel/foundation` is a single document the server composes —
// `.claude/rules/dashboard.md`: three panels with three live readers is three
// clocks on one page.

import { REFRESH, useLive } from "../lib/refresh";
import {
  Body, Freshly, Metric, Panel, Table, num,
} from "../lib/ui";
import { words } from "../lib/words";
import { PageHeader } from "../components/PageHeader";
import { PartialBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

const API = "/intel/foundation";

// ---------------------------------------------------------------- shapes --
//
// Spelled exactly as `services/wallet_intel.py :: foundation` sends them. A
// name that does not match renders a column of "unavailable" rather than
// erroring — which also looks exactly like a genuine unread, so check these
// against the server when one appears.

interface Graph {
  funding_edges: number | null;
  from_a_named_service: number | null;
  usable_edges: number | null;
  flags_unreconciled: number | null;
  relationships: number | null;
  relationships_by_kind: Record<string, number> | null;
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
  /** Read, but no move: the alert's cap could not hold its own buy. Absent
   *  from an older server (then no tile), null when it could not be read. */
  bad_baseline?: number | null;
  horizons: string[];
  why: string;
}

interface Doc {
  ok: boolean;
  window_days: number;
  graph: Graph | null;
  timing: Timing | null;
  outcomes: Outcomes | null;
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
  if (!g || !Object.keys(g).length)
    return (
      <Panel title="Relationship graph">
        <PartialBlock title="The graph could not be read"
                      failed={["the relationship graph"]}
                      note="That is not the same as an empty graph, and nothing on this panel may be taken as a count of zero." />
      </Panel>
    );

  const empty = g.relationships === 0;
  const behind = g.flags_unreconciled ?? 0;

  return (
    <Panel
      title="Relationship graph"
      note="Edges between wallets, and what they were derived from. An empty graph and an unread graph are different answers."
    >
      <SummaryRow label="The relationship graph" min={130}>
        <SummaryTile
          label="Relationships"
          tone={empty ? "warn" : "ok"}
          value={<Metric value={g.relationships} missing="unavailable" />}
          basis="pairs of wallets linked by evidence"
        />
        <SummaryTile
          label="Funding edges"
          value={<Metric value={g.funding_edges} missing="unavailable" />}
          basis="transfers that could support a link"
        />
        <SummaryTile
          label="Usable for a link"
          value={<WithShare n={g.usable_edges} of={g.funding_edges} />}
          basis="the source is not a named service"
        />
        <SummaryTile
          label="New in 24h"
          value={<Metric value={g.new_relationships_24h} missing="unavailable" />}
          basis="relationships written in the last day"
        />
      </SummaryRow>

      {empty && (
        <p className="lead-line">
          <b>There are no relationships at all.</b> Not a quiet graph — an
          empty one, beside {num(g.funding_edges ?? 0)} funding edges. The
          shared-funder pass writes them; if this stays at zero while the
          edges grow, that pass is not running.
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

      <SummaryRow label="Clusters" min={130}>
        <SummaryTile
          label="Cluster snapshots"
          value={<Metric value={g.cluster_snapshots} missing="unavailable" />}
          basis="rows written, NOT distinct groups"
        />
        <SummaryTile
          label="Wallets in a cluster"
          value={<Metric value={g.distinct_clustered_wallets}
                         missing="unavailable" />}
          basis="counted once each, however many snapshots name them"
        />
      </SummaryRow>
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
 * A figure measured "as of" chain time on a backfilled row is lookahead
 * wearing a timestamp, and nothing about the row looks wrong.
 */
function TimingPanel({ t }: { t: Timing | null }) {
  if (!t || !Object.keys(t).length)
    return (
      <Panel title="What was watched, and what was read from history">
        <PartialBlock title="The trade record could not be read"
                      failed={["the trade record"]}
                      note="Nothing on this panel may be taken as a count of zero." />
      </Panel>
    );
  const known = share(t.observation_time_known, t.trades);
  return (
    <Panel
      title="What was watched, and what was read from history"
      note="A backfilled trade and a trade the bot watched arrive are different evidence, and only one of them was knowable at the time."
    >
      <SummaryRow label="Trade timing" min={130}>
        <SummaryTile
          label="Trades"
          value={<Metric value={t.trades} missing="unavailable" />}
        />
        <SummaryTile
          label="Know when we learned it"
          tone={known != null && known > 0.5 ? "ok" : "warn"}
          value={<WithShare n={t.observation_time_known} of={t.trades} />}
          basis="stamped on write"
        />
        <SummaryTile
          label="Cannot say"
          value={<WithShare n={t.observation_time_unknown} of={t.trades} />}
          basis="written before the column existed"
        />
        <SummaryTile
          label="Typical delay"
          value={<span>{dur(t.median_lag_s)}</span>}
          basis="between the chain doing it and this bot storing it"
        />
      </SummaryRow>
      <p className="col-note">{t.why}</p>
    </Panel>
  );
}

/**
 * Outcomes, with immaturity told apart from failure.
 *
 * A 24-hour figure for an alert sent an hour ago is not a poor result. It is
 * not a result.
 */
function OutcomePanel({ o }: { o: Outcomes | null }) {
  if (!o || !Object.keys(o).length)
    return (
      <Panel title="Results, and how many are ready to read">
        <PartialBlock title="The outcome ledger could not be read"
                      failed={["the outcome ledger"]}
                      note="Nothing on this panel may be taken as a count of zero." />
      </Panel>
    );
  return (
    <Panel
      title="Results, and how many are ready to read"
      note="A horizon that has not elapsed has no result — not a flat one, and not a bad one."
    >
      <SummaryRow label="Outcomes" min={130}>
        <SummaryTile
          label="Scheduled"
          value={<Metric value={o.horizons_scheduled} missing="unavailable" />}
          basis="alert × horizon pairs in the window"
        />
        <SummaryTile
          label="Ready to read"
          tone="ok"
          value={<WithShare n={o.mature} of={o.horizons_scheduled} />}
          basis="elapsed, quoted, and graded"
        />
        <SummaryTile
          label="Not yet"
          value={<WithShare n={o.not_measured_yet} of={o.horizons_scheduled} />}
          basis="the clock has not run out"
        />
        <SummaryTile
          label="Nothing would quote it"
          value={<WithShare n={o.unreadable} of={o.horizons_scheduled} />}
          basis="unavailable, which is not zero"
        />
        {o.bad_baseline !== undefined && (
          <SummaryTile
            label="No baseline"
            value={<WithShare n={o.bad_baseline} of={o.horizons_scheduled} />}
            basis="read, but the alert's cap could not hold its buy"
          />
        )}
      </SummaryRow>
      <p className="col-note">
        Horizons a new alert schedules: {(o.horizons ?? []).join(", ") || "—"}.
      </p>
      <p className="col-note">{o.why}</p>
    </Panel>
  );
}

// ------------------------------------------------------------------- page --

export default function DataFoundation() {
  const live = useLive<Doc>(API, { interval: REFRESH.steady });

  return (
    <>
      <PageHeader
        title="Data Foundation"
        purpose="Whether the record wallet intelligence is built on can be trusted, and where it still cannot."
        note="Nothing on this page is a result. These are counts of what this bot recorded: a page full of healthy numbers means the record is sound, not that any conclusion drawn from it is right. A number that cannot be read is never a zero."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt}
                       error={live.error} cause={live.cause} />}
      />

      <Body live={live} rows={8} what="the data foundation report">
        {(d) => (
          <>
            <GraphPanel g={d.graph} />
            <TimingPanel t={d.timing} />
            <OutcomePanel o={d.outcomes} />

            <p className="col-note">
              Window: the last {d.window_days} days.
            </p>
          </>
        )}
      </Body>
    </>
  );
}

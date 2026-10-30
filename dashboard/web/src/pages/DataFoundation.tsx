// Whether the record underneath wallet intelligence can be trusted.
//
// Two things were wrong when this page was first written, and neither
// showed up anywhere in the dashboard — which is precisely why they lasted:
//
//   · `wallet_relationships` read ZERO for the whole life of the table;
//   · a trade row could not say whether the bot watched it happen or read it
//     out of history months later.
//
// The funding edges and clusters it once counted were removed entire with
// the funding tables (owner, 2026-10-30).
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
  relationships: number | null;
  relationships_by_kind: Record<string, number> | null;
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
 * production for the whole life of the table and nothing said so.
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
          label="New in 24h"
          value={<Metric value={g.new_relationships_24h} missing="unavailable" />}
          basis="relationships written in the last day"
        />
      </SummaryRow>

      {empty && (
        <p className="lead-line">
          <b>There are no relationships at all.</b> Not a quiet graph — an
          empty one. The co-trading pass writes them; if this stays at zero
          while trades grow, that pass is not running.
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

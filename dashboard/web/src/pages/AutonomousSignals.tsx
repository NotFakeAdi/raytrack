// What the engine concluded, and what happened afterwards.
//
// A signal here is an investigation that reached CONFIRMED or ALERTED. The
// page keeps two things apart that every previous version of this idea ran
// together.
//
// First: DECIDING and SENDING. Reaching ALERT is this engine's decision;
// sending is the existing gate's, with its own rules about which room asked
// for what. A signal with no alert id is one the gate has not acted on, which
// is a different fact from one it refused, and the table says which.
//
// Second: a signal and a MEASURED signal. Outcomes exist only for the ones
// handed over, and only once a horizon has come due — so they are their own
// panel with their own total, rather than a column of dashes on the first
// table that would read as "these all did nothing".

import { Link } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { useLive } from "../lib/refresh";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Chain, Freshly, Metric, Panel, Stat, Table, ago, num, pct,
  stamp,
} from "../lib/ui";
import {
  API, AUTO, Cost, DataFlag, Decision, InvestigationLink, InvestigationState,
  REASONS, Rows, Subject, words, type Horizon, type Page,
} from "./AutonomousCommon";

const FILTER_KEYS = ["reason", "chain"] as const;
const FILTER_LABELS = { reason: "why it looked" };
const PAGE = 50;
const OUTCOMES = 25;

interface SignalRow {
  id: number;
  investigation_key: string;
  chain: string;
  entity_type: string;
  entity_id: string;
  reason: string;
  status: string;
  priority: number | null;
  observations: number | null;
  cost_spent: number | null;
  created_at: number;
  updated_at: number | null;
  decision: string | null;
  decision_why: string | null;
  decided_at: number | null;
  alert_id: number | null;
  /** From the joined alert row; null when nothing was handed over. */
  token: string | null;
  symbol: string | null;
  alert_type: string | null;
  triggered_at: number | null;
  /** Set by the API only when there is no alert id. */
  delivery?: string;
}

interface OutcomeRow {
  id: number;
  chain: string;
  entity_type: string;
  entity_id: string;
  reason: string;
  decision: string | null;
  decided_at: number | null;
  alert_id: number;
  token: string | null;
  symbol: string | null;
  alert_type: string | null;
  triggered_at: number | null;
  peak_roi_pct: number | null;
  max_drawdown_pct: number | null;
  horizons: Record<string, Horizon> | null;
  horizons_measured?: number;
  horizons_scheduled?: number;
  outcome_state: string;
  outcome_why: string | null;
}

interface SignalDoc extends Page<SignalRow> {
  reasons: string[];
  /** The one horizon every measured signal shares, or null. A median
   *  mixing a 1h move with a 24h move is a number about nothing. */
  horizon?: string | null;
  summary?: {
    confirmed: number | null; alerted: number | null;
    measured: number | null; unmeasured: number | null;
    positive: number | null;
    /** Confirmed with no alert row, counted over the SAME filtered set --
     *  not a difference between two routes' totals. */
    not_handed_over: number | null;
    median_peak_pct: number | null; meaningful: boolean;
  } | null;
}
interface OutcomeDocPage extends Page<OutcomeRow> {
  measured_by: string;
  note: string;
}

/** The best-measured horizon on a row, so the table can show one number
 *  without pretending it is the only one. Null when none is measured. */
function best(h: Record<string, Horizon> | null): [string, Horizon] | null {
  const entries = Object.entries(h ?? {}).filter(([, v]) => v.pct_change != null);
  if (!entries.length) return null;
  return entries.sort((a, b) => (b[1].measured_at ?? 0) - (a[1].measured_at ?? 0))[0];
}

export default function AutonomousSignals() {
  const [reason, setReason] = useUrlState<string>("reason", "");
  const [chain] = useUrlState<string>("chain", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (reason) q.set("reason", reason);
  if (chain) q.set("chain", chain);
  if (offset) q.set("offset", String(offset));

  const oq = new URLSearchParams({ limit: String(OUTCOMES) });
  if (chain) oq.set("chain", chain);

  const live = useLive<SignalDoc>(`${API}/signals?${q}`, { interval: 60 });
  const outs = useLive<OutcomeDocPage>(`${API}/outcomes?${oq}`, { interval: 120 });
  const d = live.data;

  return (
    <>
      <div className="page-head">
        <h1>Engine Signals</h1>
        <span className="sub">
          Investigations that reached a conclusion, and what happened after the
          ones that were handed over.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="Signals" big value={<Metric value={d?.total} />}
              hint={chain ? `confirmed on ${chain}` : "confirmed, or decided ALERT"} />
        <Stat label="With an alert row" big value={<Metric value={outs.data?.total} />}
              hint="handed to the alert gate; only these can have an outcome" />
        {/* Only when the two totals are counting the same set. `/outcomes`
            takes no reason filter, so subtracting across one would be a
            number made of two different questions. */}
        {/* FROM ONE SET, counted by the server. This subtracted the
            `/outcomes` total from the `/signals` total: two routes, two
            WHERE clauses, and only one of them takes the time window, so
            with a window set it was a difference between two different
            periods. It works for a reason filter now, because it is the
            same rows the rest of this page is about. */}
        <Stat label="Not handed over"
              value={<Metric value={d?.summary?.not_handed_over ?? null} />}
              hint="confirmed, but no alert was written. Not a refusal." />
        {/* THE OUTCOME NUMBERS THE ROUTE HAS ALWAYS SENT. Three queries
            a minute computed `measured`, `positive` and the median peak
            and nothing rendered any of them -- the mirror of a panel
            reading a key no route sends, and just as invisible.
            `meaningful` is the server saying the sample is too small to
            read a median from; the number is still shown, with the
            reason, rather than hidden. */}
        <Stat label="Measured"
              value={<Metric value={d?.summary?.measured ?? null} />}
              hint={d?.summary?.unmeasured != null
                ? `${num(d.summary.unmeasured)} not graded yet`
                : "outcomes come from alert_performance"} />
        <Stat label="Positive"
              value={<Metric value={d?.summary?.positive ?? null} />}
              hint="of the measured ones, those that moved up" />
        <Stat label="Median peak"
              value={d?.summary?.meaningful
                ? <Metric value={d?.summary?.median_peak_pct ?? null}
                          format={pct} />
                : <span className="muted small">too few measured</span>}
              hint={d?.horizon
                ? `at ${d.horizon}`
                : "only shown when every measured signal shares one horizon"} />
        <Stat label="Open investigations"
              value={<span className="muted small">see the list</span>}
              to={`${AUTO}/investigations?open=1`}
              hint="what has not concluded yet" />
      </div>

      <div className="filters">
        <span className="filter-group">
          <label htmlFor="sig-reason">Why</label>
          <select id="sig-reason" value={reason}
                  onChange={(e) => setReason(e.target.value)}>
            <option value="">Any reason</option>
            {(d?.reasons?.length ? d.reasons : REASONS).map((r) => (
              <option key={r} value={r}>{words(r)}</option>
            ))}
          </select>
        </span>
        <ChainTabs />
        <span className="spacer" />
        <ClearFilters keys={FILTER_KEYS} labels={FILTER_LABELS} />
        <Pager offset={offset} limit={PAGE} total={d?.total} onOffset={setOffset} />
      </div>

      <Panel
        title="Signals"
        note="Reaching a decision is this engine's job. Sending is the alert gate's."
      >
        <Body live={live} rows={10}>
          {(doc) => (
            <Rows
              doc={doc}
              empty={
                <div className="empty-explained">
                  <span className="empty-title">
                    No confirmed signal{chain ? ` on ${chain}` : ""}
                    {reason ? ` for ${words(reason)}` : ""}.
                  </span>
                  <p>
                    <b>An engine that confirms nothing and an engine that is
                    not running look identical here.</b> The control room says
                    which one this is.
                  </p>
                  <p className="muted">
                    {doc.why ?? "Confirming requires evidence."}{" "}
                    Investigations that found some but not enough are held at
                    INSUFFICIENT EVIDENCE and rechecked — they are not counted
                    as negatives, and they are not lost.
                  </p>
                  <div className="page-actions">
                    <Link className="button-link primary" to={AUTO}>
                      Control room
                    </Link>
                    <Link className="button-link"
                          to={`${AUTO}/investigations?status=INSUFFICIENT_EVIDENCE`}>
                      Held for more evidence
                    </Link>
                  </div>
                </div>
              }
            >
              {(rows) => (
                <Table
                  dense
                  head={[
                    "Decided", "Subject", "Chain", "Why it looked", "State",
                    "Decision", "Looks", "Cost", "Handed over", "",
                  ]}
                  rows={rows.map((r) => [
                    r.decided_at ? (
                      <span key="w" title={stamp(r.decided_at)}>
                        {ago(r.decided_at)} ago
                      </span>
                    ) : (
                      <span key="w" className="muted">not recorded</span>
                    ),
                    <Subject key="s" kind={r.entity_type} id={r.entity_id}
                             chain={r.chain} symbol={r.symbol} />,
                    <Chain key="c" chain={r.chain} />,
                    <span key="r" className="small">{words(r.reason)}</span>,
                    <InvestigationState key="st" status={r.status} />,
                    <Decision key="d" decision={r.decision} />,
                    <span key="o" title={r.decision_why ?? "no reasoning recorded"}>
                      {num(r.observations)}
                    </span>,
                    <Cost key="cost" spent={r.cost_spent} budget={null} />,
                    r.alert_id ? (
                      <Link key="a" to={`/admin/alerts?peek=alert:${r.chain}:${r.alert_id}`}>
                        <Badge tone="ok">alert #{r.alert_id}</Badge>
                      </Link>
                    ) : (
                      <span key="a" className="muted small"
                            title="Deciding and sending are separate. This is not a refusal.">
                        {r.delivery ?? "not handed to the alert gate"}
                      </span>
                    ),
                    <InvestigationLink key="i" id={r.id}>open</InvestigationLink>,
                  ])}
                />
              )}
            </Rows>
          )}
        </Body>
      </Panel>

      <Panel
        title="Outcomes"
        note={outs.data?.note ?? "Only signals handed to the alert gate can have one."}
        live={{ state: outs.state, updatedAt: outs.updatedAt, error: outs.error }}
        actions={<Link to="/admin/performance">Signal Outcomes →</Link>}
      >
        <Body live={outs} rows={6}>
          {(doc) => (
            <Rows
              doc={doc}
              empty={
                <p className="empty">
                  {doc.why
                    ?? "No signal has been handed to the alert gate, so there is nothing whose outcome could be measured."}{" "}
                  An empty outcome table is not a record of poor performance —
                  it is the absence of a record.
                </p>
              }
            >
              {(rows) => (
                <Table
                  dense
                  head={[
                    "Alerted", "Subject", "Chain", "Why it looked", "Latest move",
                    "Peak", "Worst drawdown", "Measured", "",
                  ]}
                  rows={rows.map((r) => {
                    const b = best(r.horizons);
                    return [
                      r.triggered_at ? (
                        <span key="w" title={stamp(r.triggered_at)}>
                          {ago(r.triggered_at)} ago
                        </span>
                      ) : (
                        <span key="w" className="muted">—</span>
                      ),
                      <Subject key="s" kind={r.entity_type} id={r.entity_id}
                               chain={r.chain} symbol={r.symbol} />,
                      <Chain key="c" chain={r.chain} />,
                      <span key="r" className="small">{words(r.reason)}</span>,
                      // A null move is the reason it is null, never a 0%.
                      b && b[1].pct_change != null ? (
                        <span key="m" className={b[1].pct_change >= 0 ? "ok" : "bad"}
                              title={`at ${b[0]}`}>
                          {pct(b[1].pct_change)}{" "}
                          <em className="muted small">@{b[0]}</em>
                        </span>
                      ) : (
                        <DataFlag key="m" state={r.outcome_state}
                                  note={r.outcome_why ?? undefined} />
                      ),
                      r.peak_roi_pct == null
                        ? <DataFlag key="p" state={r.outcome_state}
                                    note={r.outcome_why ?? undefined} />
                        : <span key="p" className={r.peak_roi_pct >= 0 ? "ok" : "bad"}>
                            {pct(r.peak_roi_pct)}
                          </span>,
                      r.max_drawdown_pct == null
                        ? <DataFlag key="dd" state={r.outcome_state}
                                    note={r.outcome_why ?? undefined} />
                        : <span key="dd" className="bad">{pct(r.max_drawdown_pct)}</span>,
                      <span key="n" title={r.outcome_why ?? undefined}>
                        {num(r.horizons_measured)} / {num(r.horizons_scheduled)}
                      </span>,
                      <InvestigationLink key="i" id={r.id}>open</InvestigationLink>,
                    ];
                  })}
                />
              )}
            </Rows>
          )}
        </Body>
        {outs.data?.measured_by && (
          <p className="col-note">
            Measured means <code>{outs.data.measured_by}</code> — the store's
            own definition. A status literal typed here is how five readers
            once reported every measured horizon as ungraded.
          </p>
        )}
      </Panel>
    </>
  );
}
